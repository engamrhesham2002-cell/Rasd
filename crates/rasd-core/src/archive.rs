//! Archive Browser backend.
//!
//! - Native Rust: `.zip` (ZipCrypto + AES via `zip`), `.tar` / `.tar.gz` /
//!   `.tgz` / `.tar.bz2` / `.tar.xz` (`tar` + `flate2` + `bzip2` + `lzma-rs`),
//!   single-stream `.gz` / `.bz2` / `.xz`, and `.7z` (`sevenz-rust`).
//! - Platform CLI fallback (`7z` / `7za` / `unrar` / `bsdtar`) for `.rar` and
//!   archive variants the native decoders cannot handle.
//! - Every extraction entry passes [`sanitize_entry_path`] (Zip-Slip guard):
//!   absolute paths, drive prefixes and any `..` segment are rejected.
//! - Extracted files are always written below a caller-provided temp directory
//!   under `APP_DATA_DIR/.preview_cache/archive_temp` — never inside LOG.

use crate::{CoreError, CoreResult};
use serde::{Deserialize, Serialize};
use std::fs::File;
use std::io::{BufReader, Cursor, Read, Seek, SeekFrom, Write};
use std::path::{Component, Path, PathBuf};
use std::process::{Command, Stdio};

pub const PASSWORD_REQUIRED_MSG: &str = "Password required — هذا الأرشيف محمي بكلمة مرور";
pub const PASSWORD_WRONG_MSG: &str = "Wrong password — كلمة المرور غير صحيحة";

// ---------------------------------------------------------------------------
// DTOs
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ArchiveEntry {
    pub index: usize,
    /// Normalized archive path (`/` separators, no leading slash).
    pub path: String,
    pub name: String,
    /// Parent directory path (`""` at archive root).
    pub parent: String,
    pub is_dir: bool,
    pub size: u64,
    pub compressed_size: u64,
    pub encrypted: bool,
    pub modified: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ArchiveListing {
    pub path: String,
    pub file_name: String,
    /// `zip` | `tar` | `tar.gz` | `tar.bz2` | `tar.xz` | `gz` | `bz2` | `xz` | `7z` | `rar`
    pub format: String,
    pub entries: Vec<ArchiveEntry>,
    pub encrypted: bool,
    pub total_uncompressed: u64,
    pub using_cli: bool,
    pub tool: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ArchiveExtractResult {
    pub extracted: usize,
    /// Number of entries rejected by the Zip-Slip guard or skipped (symlinks…).
    pub skipped: usize,
    pub dest_dir: String,
    /// Extracted relative paths (`/` separated).
    pub files: Vec<String>,
}

// ---------------------------------------------------------------------------
// Zip-Slip guard
// ---------------------------------------------------------------------------

/// Normalizes an archive-internal path for display / matching (never used to
/// build a filesystem path).
pub fn display_entry_path(raw: &str) -> String {
    let mut s = raw.replace('\\', "/");
    while let Some(stripped) = s.strip_prefix("./") {
        s = stripped.to_string();
    }
    while let Some(stripped) = s.strip_prefix('/') {
        s = stripped.to_string();
    }
    while s.ends_with('/') && s.len() > 1 {
        s.pop();
    }
    if s == "/" || s == "." {
        return String::new();
    }
    s
}

/// **Zip-Slip guard**: converts an archive entry name into a strictly relative
/// path built only from normal components.
///
/// Rejects:
/// - empty names and NUL bytes,
/// - absolute paths (`/etc/passwd`, `\\server\share`),
/// - Windows drive prefixes (`C:\evil`),
/// - any `..` (parent directory) segment, including `../../evil`, `a/../../b`.
pub fn sanitize_entry_path(raw: &str) -> CoreResult<PathBuf> {
    if raw.contains('\0') {
        return Err(CoreError::Other(format!("unsafe archive entry (NUL): {raw}")));
    }
    let unified = raw.replace('\\', "/");
    if unified.starts_with('/') {
        return Err(CoreError::Other(format!("unsafe archive entry (absolute): {raw}")));
    }
    // Drive prefix check (e.g. `C:foo`, `C:/foo`).
    {
        let bytes = unified.as_bytes();
        if bytes.len() >= 2 && bytes[0].is_ascii_alphabetic() && bytes[1] == b':' {
            return Err(CoreError::Other(format!("unsafe archive entry (drive): {raw}")));
        }
    }
    let mut out = PathBuf::new();
    for part in unified.split('/') {
        if part.is_empty() || part == "." {
            continue;
        }
        if part == ".." {
            return Err(CoreError::Other(format!(
                "zip-slip traversal rejected: {raw}"
            )));
        }
        if part.contains(':') {
            return Err(CoreError::Other(format!(
                "unsafe archive entry (colon): {raw}"
            )));
        }
        out.push(part);
    }
    if out.as_os_str().is_empty() {
        return Err(CoreError::Other(format!("empty archive entry: {raw}")));
    }
    // Defense in depth: every component must be Normal.
    if !out.components().all(|c| matches!(c, Component::Normal(_))) {
        return Err(CoreError::Other(format!("unsafe archive entry: {raw}")));
    }
    Ok(out)
}

/// **Symlink-escape guard**: verifies that resolving `safe_rel` under `root`
/// neither traverses any existing symlink component nor escapes `root` after
/// canonicalization. Returns the validated destination path.
pub fn verify_within_root(root: &Path, safe_rel: &Path) -> CoreResult<PathBuf> {
    if !safe_rel
        .components()
        .all(|c| matches!(c, Component::Normal(_)))
    {
        return Err(CoreError::Other(format!(
            "unsafe relative path: {}",
            safe_rel.display()
        )));
    }
    let canon_root = std::fs::canonicalize(root)?;
    let mut cur = root.to_path_buf();
    for comp in safe_rel.components() {
        cur.push(comp.as_os_str());
        if let Ok(meta) = std::fs::symlink_metadata(&cur) {
            if meta.file_type().is_symlink() {
                return Err(CoreError::Other(format!(
                    "symlink escape rejected: {}",
                    safe_rel.display()
                )));
            }
            if let Ok(canon_cur) = std::fs::canonicalize(&cur) {
                if !canon_cur.starts_with(&canon_root) {
                    return Err(CoreError::Other(format!(
                        "symlink escape rejected: {}",
                        safe_rel.display()
                    )));
                }
            }
        }
    }
    Ok(cur)
}

/// Returns `true` when a ZIP entry represents a Unix symlink (`S_IFLNK`).
pub fn zip_entry_is_symlink(unix_mode: Option<u32>, is_symlink_flag: bool) -> bool {
    is_symlink_flag || unix_mode.map(|m| (m & 0o170000) == 0o120000).unwrap_or(false)
}

fn rel_string(path: &Path) -> String {
    path.components()
        .filter_map(|c| match c {
            Component::Normal(s) => Some(s.to_string_lossy().to_string()),
            _ => None,
        })
        .collect::<Vec<_>>()
        .join("/")
}

fn normalize_wanted(wanted: &[String]) -> Vec<String> {
    wanted
        .iter()
        .map(|w| display_entry_path(w))
        .filter(|w| !w.is_empty())
        .collect()
}

fn matches_wanted(norm_path: &str, wanted: &[String]) -> bool {
    if wanted.is_empty() {
        return true;
    }
    let p = norm_path.trim_end_matches('/');
    wanted.iter().any(|w| {
        let w = w.trim_end_matches('/');
        p == w || p.starts_with(&format!("{w}/"))
    })
}

fn entry_from_parts(
    index: usize,
    raw_name: &str,
    is_dir: bool,
    size: u64,
    compressed_size: u64,
    encrypted: bool,
    modified: Option<String>,
) -> ArchiveEntry {
    let path = display_entry_path(raw_name);
    let clean = path.trim_end_matches('/');
    let (parent, name) = match clean.rsplit_once('/') {
        Some((p, n)) => (p.to_string(), n.to_string()),
        None => (String::new(), clean.to_string()),
    };
    ArchiveEntry {
        index,
        path,
        name,
        parent,
        is_dir,
        size: if is_dir { 0 } else { size },
        compressed_size: if is_dir { 0 } else { compressed_size },
        encrypted,
        modified,
    }
}

/// Detects the archive format from the file name.
pub fn detect_format(path: &Path) -> CoreResult<String> {
    let name = path
        .file_name()
        .map(|n| n.to_string_lossy().to_lowercase())
        .unwrap_or_default();
    if name.ends_with(".tar.gz") || name.ends_with(".tgz") {
        return Ok("tar.gz".to_string());
    }
    if name.ends_with(".tar.bz2") || name.ends_with(".tbz2") || name.ends_with(".tbz") {
        return Ok("tar.bz2".to_string());
    }
    if name.ends_with(".tar.xz") || name.ends_with(".txz") {
        return Ok("tar.xz".to_string());
    }
    let ext = path
        .extension()
        .and_then(|e| e.to_str())
        .map(|e| e.to_lowercase())
        .unwrap_or_default();
    match ext.as_str() {
        "zip" | "jar" | "apk" | "epub" => Ok("zip".to_string()),
        "tar" => Ok("tar".to_string()),
        "gz" => Ok("gz".to_string()),
        "bz2" => Ok("bz2".to_string()),
        "xz" => Ok("xz".to_string()),
        "7z" => Ok("7z".to_string()),
        "rar" => Ok("rar".to_string()),
        _ => Err(CoreError::Other(format!(
            "صيغة أرشيف غير مدعومة: {}",
            path.file_name()
                .map(|n| n.to_string_lossy().to_string())
                .unwrap_or_default()
        ))),
    }
}

fn file_name_of(path: &Path) -> String {
    path.file_name()
        .map(|n| n.to_string_lossy().to_string())
        .unwrap_or_default()
}

// ---------------------------------------------------------------------------
// Public API — listing
// ---------------------------------------------------------------------------

pub fn list_archive(path: &Path, password: Option<&str>) -> CoreResult<ArchiveListing> {
    if !path.is_file() {
        return Err(CoreError::Other(format!(
            "الأرشيف غير موجود: {}",
            path.display()
        )));
    }
    let fmt = detect_format(path)?;
    let password = password.filter(|p| !p.is_empty());
    match fmt.as_str() {
        "zip" => list_zip(path, password),
        "tar" | "tar.gz" | "tar.bz2" | "tar.xz" => list_tar(path, &fmt),
        "gz" | "bz2" | "xz" => list_single_stream(path, &fmt),
        "7z" => list_7z(path, password),
        "rar" => cli_list(path, &fmt, password),
        other => Err(CoreError::Other(format!("صيغة أرشيف غير مدعومة: {other}"))),
    }
}

pub fn extract_all(
    path: &Path,
    dest_dir: &Path,
    password: Option<&str>,
) -> CoreResult<ArchiveExtractResult> {
    extract_entries(path, dest_dir, &[], password)
}

/// Extracts every entry (or only `wanted` entries / subtrees) below `dest_dir`.
pub fn extract_entries(
    path: &Path,
    dest_dir: &Path,
    wanted: &[String],
    password: Option<&str>,
) -> CoreResult<ArchiveExtractResult> {
    if !path.is_file() {
        return Err(CoreError::Other(format!(
            "الأرشيف غير موجود: {}",
            path.display()
        )));
    }
    std::fs::create_dir_all(dest_dir)?;
    let fmt = detect_format(path)?;
    let password = password.filter(|p| !p.is_empty());
    let wanted_norm = normalize_wanted(wanted);
    let mut result = match fmt.as_str() {
        "zip" => extract_zip(path, dest_dir, &wanted_norm, password)?,
        "tar" | "tar.gz" | "tar.bz2" | "tar.xz" => {
            extract_tar(path, &fmt, dest_dir, &wanted_norm)?
        }
        "gz" | "bz2" | "xz" => extract_single_stream(path, &fmt, dest_dir, &wanted_norm)?,
        "7z" => extract_7z(path, dest_dir, &wanted_norm, password)?,
        "rar" => cli_extract(path, &fmt, dest_dir, &wanted_norm, password)?,
        other => return Err(CoreError::Other(format!("صيغة أرشيف غير مدعومة: {other}"))),
    };
    result.dest_dir = dest_dir.to_string_lossy().to_string();
    Ok(result)
}

// ---------------------------------------------------------------------------
// ZIP (native)
// ---------------------------------------------------------------------------

fn list_zip(path: &Path, _password: Option<&str>) -> CoreResult<ArchiveListing> {
    let file = File::open(path)?;
    let mut archive = zip::ZipArchive::new(file)
        .map_err(|e| CoreError::Other(format!("ZIP open failed: {e}")))?;
    let mut entries = Vec::new();
    let mut total = 0u64;
    let mut any_encrypted = false;
    for i in 0..archive.len() {
        let f = archive
            .by_index_raw(i)
            .map_err(|e| CoreError::Other(format!("ZIP read failed: {e}")))?;
        let is_dir = f.is_dir() || f.name().ends_with('/');
        let encrypted = f.encrypted();
        let modified = f.last_modified().map(|d| {
            format!(
                "{:04}-{:02}-{:02} {:02}:{:02}",
                d.year(),
                d.month(),
                d.day(),
                d.hour(),
                d.minute()
            )
        });
        let size = f.size();
        let compressed = f.compressed_size();
        if encrypted {
            any_encrypted = true;
        }
        if !is_dir {
            total = total.saturating_add(size);
        }
        entries.push(entry_from_parts(
            entries.len(),
            f.name(),
            is_dir,
            size,
            compressed,
            encrypted,
            modified,
        ));
    }
    Ok(ArchiveListing {
        path: path.to_string_lossy().to_string(),
        file_name: file_name_of(path),
        format: "zip".to_string(),
        entries,
        encrypted: any_encrypted,
        total_uncompressed: total,
        using_cli: false,
        tool: None,
    })
}

fn map_zip_error(e: zip::result::ZipError) -> CoreError {
    let text = e.to_string();
    if text.to_lowercase().contains("password") || text.to_lowercase().contains("decrypt") {
        CoreError::Other(PASSWORD_WRONG_MSG.to_string())
    } else {
        CoreError::Other(format!("ZIP error: {text}"))
    }
}

fn extract_zip(
    path: &Path,
    dest: &Path,
    wanted: &[String],
    password: Option<&str>,
) -> CoreResult<ArchiveExtractResult> {
    let file = File::open(path)?;
    let mut archive = zip::ZipArchive::new(file)
        .map_err(|e| CoreError::Other(format!("ZIP open failed: {e}")))?;
    let mut extracted = 0usize;
    let mut skipped = 0usize;
    let mut files = Vec::new();
    let mut dirs_created: std::collections::HashSet<PathBuf> = std::collections::HashSet::new();

    for i in 0..archive.len() {
        let (raw_name, encrypted, is_dir, is_symlink) = {
            let f = archive
                .by_index_raw(i)
                .map_err(|e| CoreError::Other(format!("ZIP read failed: {e}")))?;
            (
                f.name().to_string(),
                f.encrypted(),
                f.is_dir() || f.name().ends_with('/'),
                zip_entry_is_symlink(f.unix_mode(), f.is_symlink()),
            )
        };
        let norm = display_entry_path(&raw_name);
        if !matches_wanted(&norm, wanted) {
            continue;
        }
        if is_symlink {
            skipped += 1;
            continue;
        }
        let safe = match sanitize_entry_path(&raw_name) {
            Ok(p) => p,
            Err(_) => {
                skipped += 1;
                continue;
            }
        };
        let out_path = match verify_within_root(dest, &safe) {
            Ok(p) => p,
            Err(_) => {
                skipped += 1;
                continue;
            }
        };
        if is_dir {
            if dirs_created.insert(out_path.clone()) {
                std::fs::create_dir_all(&out_path)?;
            }
            continue;
        }
        let mut f = if encrypted {
            let pwd = password.ok_or_else(|| CoreError::Other(PASSWORD_REQUIRED_MSG.to_string()))?;
            archive
                .by_index_decrypt(i, pwd.as_bytes())
                .map_err(map_zip_error)?
        } else {
            archive
                .by_index(i)
                .map_err(|e| CoreError::Other(format!("ZIP read failed: {e}")))?
        };
        if let Some(parent) = out_path.parent() {
            std::fs::create_dir_all(parent)?;
        }
        verify_within_root(dest, &safe)?;
        let mut out = File::create(&out_path)?;
        std::io::copy(&mut f, &mut out)?;
        out.flush()?;
        extracted += 1;
        files.push(rel_string(&safe));
    }
    Ok(ArchiveExtractResult {
        extracted,
        skipped,
        dest_dir: dest.to_string_lossy().to_string(),
        files,
    })
}

// ---------------------------------------------------------------------------
// TAR family (native)
// ---------------------------------------------------------------------------

fn open_tar_stream(path: &Path, fmt: &str) -> CoreResult<Box<dyn Read>> {
    let file = File::open(path)?;
    match fmt {
        "tar" => Ok(Box::new(file)),
        "tar.gz" => Ok(Box::new(flate2::read::GzDecoder::new(file))),
        "tar.bz2" => Ok(Box::new(bzip2::read::BzDecoder::new(file))),
        "tar.xz" => {
            let mut buf = Vec::new();
            lzma_rs::xz_decompress(&mut BufReader::new(file), &mut buf)
                .map_err(|e| CoreError::Other(format!("XZ decode failed: {e}")))?;
            Ok(Box::new(Cursor::new(buf)))
        }
        _ => Err(CoreError::Other(format!("unsupported tar format: {fmt}"))),
    }
}

fn list_tar(path: &Path, fmt: &str) -> CoreResult<ArchiveListing> {
    let reader = open_tar_stream(path, fmt)?;
    let mut archive = tar::Archive::new(reader);
    let mut entries: Vec<ArchiveEntry> = Vec::new();
    let mut total = 0u64;
    let iter = archive
        .entries()
        .map_err(|e| CoreError::Other(format!("TAR read failed: {e}")))?;
    for item in iter {
        let Ok(entry) = item else { break };
        let etype = entry.header().entry_type();
        let is_dir = etype.is_dir();
        if !is_dir && !etype.is_file() {
            // Skip symlinks / hardlinks / devices / pax headers.
            continue;
        }
        let raw_name = String::from_utf8_lossy(&entry.path_bytes()).to_string();
        let norm = display_entry_path(&raw_name);
        if norm.is_empty() {
            continue;
        }
        let size = if is_dir { 0 } else { entry.size() };
        let modified = entry
            .header()
            .mtime()
            .ok()
            .map(|s| crate::db::stamp_from_unix(s as i64));
        total = total.saturating_add(size);
        entries.push(entry_from_parts(
            entries.len(),
            &norm,
            is_dir,
            size,
            0,
            false,
            modified,
        ));
    }
    Ok(ArchiveListing {
        path: path.to_string_lossy().to_string(),
        file_name: file_name_of(path),
        format: fmt.to_string(),
        entries,
        encrypted: false,
        total_uncompressed: total,
        using_cli: false,
        tool: None,
    })
}

fn extract_tar(
    path: &Path,
    fmt: &str,
    dest: &Path,
    wanted: &[String],
) -> CoreResult<ArchiveExtractResult> {
    let reader = open_tar_stream(path, fmt)?;
    let mut archive = tar::Archive::new(reader);
    let mut extracted = 0usize;
    let mut skipped = 0usize;
    let mut files = Vec::new();
    let entries = archive
        .entries()
        .map_err(|e| CoreError::Other(format!("TAR read failed: {e}")))?;
    for item in entries {
        let mut entry = match item {
            Ok(e) => e,
            Err(e) => {
                skipped += 1;
                let _ = e;
                continue;
            }
        };
        let etype = entry.header().entry_type();
        let is_dir = etype.is_dir();
        if !is_dir && !etype.is_file() {
            skipped += 1;
            continue;
        }
        let raw_name = String::from_utf8_lossy(&entry.path_bytes()).to_string();
        let norm = display_entry_path(&raw_name);
        if !matches_wanted(&norm, wanted) {
            continue;
        }
        let safe = match sanitize_entry_path(&raw_name) {
            Ok(p) => p,
            Err(_) => {
                skipped += 1;
                continue;
            }
        };
        let out_path = match verify_within_root(dest, &safe) {
            Ok(p) => p,
            Err(_) => {
                skipped += 1;
                continue;
            }
        };
        if is_dir {
            std::fs::create_dir_all(&out_path)?;
            continue;
        }
        if let Some(parent) = out_path.parent() {
            std::fs::create_dir_all(parent)?;
        }
        verify_within_root(dest, &safe)?;
        let mut out = File::create(&out_path)?;
        std::io::copy(&mut entry, &mut out)?;
        out.flush()?;
        extracted += 1;
        files.push(rel_string(&safe));
    }
    Ok(ArchiveExtractResult {
        extracted,
        skipped,
        dest_dir: dest.to_string_lossy().to_string(),
        files,
    })
}

// ---------------------------------------------------------------------------
// Single-stream gz / bz2 / xz (native)
// ---------------------------------------------------------------------------

fn single_entry_name(path: &Path, fmt: &str) -> String {
    let name = file_name_of(path);
    let lower = name.to_lowercase();
    let suffixes: &[&str] = match fmt {
        "gz" => &[".gz", ".gzip"],
        "bz2" => &[".bz2", ".bzip2"],
        "xz" => &[".xz"],
        _ => &[],
    };
    for suf in suffixes {
        if lower.ends_with(suf) && name.len() > suf.len() {
            return name[..name.len() - suf.len()].to_string();
        }
    }
    format!("{name}.out")
}

fn gzip_isize(path: &Path) -> Option<u64> {
    let mut f = File::open(path).ok()?;
    let len = f.metadata().ok()?.len();
    if len < 4 {
        return None;
    }
    f.seek(SeekFrom::End(-4)).ok()?;
    let mut buf = [0u8; 4];
    f.read_exact(&mut buf).ok()?;
    Some(u32::from_le_bytes(buf) as u64)
}

fn list_single_stream(path: &Path, fmt: &str) -> CoreResult<ArchiveListing> {
    let name = single_entry_name(path, fmt);
    let size = if fmt == "gz" {
        gzip_isize(path).unwrap_or(0)
    } else {
        0
    };
    let modified = std::fs::metadata(path)
        .ok()
        .and_then(|m| m.modified().ok())
        .and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok())
        .map(|d| crate::db::stamp_from_unix(d.as_secs() as i64));
    let entry = ArchiveEntry {
        index: 0,
        path: name.clone(),
        name: name.clone(),
        parent: String::new(),
        is_dir: false,
        size,
        compressed_size: std::fs::metadata(path).map(|m| m.len()).unwrap_or(0),
        encrypted: false,
        modified,
    };
    Ok(ArchiveListing {
        path: path.to_string_lossy().to_string(),
        file_name: file_name_of(path),
        format: fmt.to_string(),
        entries: vec![entry],
        encrypted: false,
        total_uncompressed: size,
        using_cli: false,
        tool: None,
    })
}

fn extract_single_stream(
    path: &Path,
    fmt: &str,
    dest: &Path,
    wanted: &[String],
) -> CoreResult<ArchiveExtractResult> {
    let name = single_entry_name(path, fmt);
    let norm = display_entry_path(&name);
    if !matches_wanted(&norm, wanted) {
        return Ok(ArchiveExtractResult {
            extracted: 0,
            skipped: 0,
            dest_dir: dest.to_string_lossy().to_string(),
            files: Vec::new(),
        });
    }
    let safe = sanitize_entry_path(&name)?;
    let out_path = verify_within_root(dest, &safe)?;
    if let Some(parent) = out_path.parent() {
        std::fs::create_dir_all(parent)?;
    }
    verify_within_root(dest, &safe)?;
    let mut out = File::create(&out_path)?;
    let file = File::open(path)?;
    match fmt {
        "gz" => {
            let mut dec = flate2::read::GzDecoder::new(file);
            std::io::copy(&mut dec, &mut out)?;
        }
        "bz2" => {
            let mut dec = bzip2::read::BzDecoder::new(file);
            std::io::copy(&mut dec, &mut out)?;
        }
        "xz" => {
            lzma_rs::xz_decompress(&mut BufReader::new(file), &mut out)
                .map_err(|e| CoreError::Other(format!("XZ decode failed: {e}")))?;
        }
        _ => return Err(CoreError::Other(format!("unsupported stream format: {fmt}"))),
    }
    out.flush()?;
    Ok(ArchiveExtractResult {
        extracted: 1,
        skipped: 0,
        dest_dir: dest.to_string_lossy().to_string(),
        files: vec![norm],
    })
}

// ---------------------------------------------------------------------------
// 7z (native via sevenz-rust)
// ---------------------------------------------------------------------------

fn map_7z_error(e: sevenz_rust::Error, had_password: bool) -> CoreError {
    let text = e.to_string();
    match &e {
        sevenz_rust::Error::PasswordRequired => {
            CoreError::Other(PASSWORD_REQUIRED_MSG.to_string())
        }
        sevenz_rust::Error::MaybeBadPassword(_) => {
            CoreError::Other(PASSWORD_WRONG_MSG.to_string())
        }
        sevenz_rust::Error::ChecksumVerificationFailed if had_password => {
            CoreError::Other(PASSWORD_WRONG_MSG.to_string())
        }
        _ => {
            let lower = text.to_lowercase();
            if lower.contains("password") {
                CoreError::Other(if had_password {
                    PASSWORD_WRONG_MSG.to_string()
                } else {
                    PASSWORD_REQUIRED_MSG.to_string()
                })
            } else {
                CoreError::Other(format!("7z error: {text}"))
            }
        }
    }
}

fn sevenz_password(password: Option<&str>) -> sevenz_rust::Password {
    match password {
        Some(p) if !p.is_empty() => sevenz_rust::Password::from(p),
        _ => sevenz_rust::Password::empty(),
    }
}

fn list_7z(path: &Path, password: Option<&str>) -> CoreResult<ArchiveListing> {
    let reader = sevenz_rust::SevenZReader::open(path, sevenz_password(password))
        .map_err(|e| map_7z_error(e, password.is_some()))?;
    let archive = reader.archive();
    let mut entries = Vec::new();
    let mut total = 0u64;
    for f in &archive.files {
        let is_dir = f.is_directory();
        let size = f.size();
        let compressed = f.compressed_size;
        if !is_dir {
            total = total.saturating_add(size);
        }
        let mut entry = entry_from_parts(
            entries.len(),
            &f.name,
            is_dir,
            size,
            compressed,
            password.is_some(),
            None,
        );
        // 7z stores Windows attributes; a directory flag is already captured by is_directory().
        if is_dir {
            entry.size = 0;
            entry.compressed_size = 0;
        }
        entries.push(entry);
    }
    Ok(ArchiveListing {
        path: path.to_string_lossy().to_string(),
        file_name: file_name_of(path),
        format: "7z".to_string(),
        entries,
        encrypted: password.is_some(),
        total_uncompressed: total,
        using_cli: false,
        tool: None,
    })
}

fn extract_7z(
    path: &Path,
    dest: &Path,
    wanted: &[String],
    password: Option<&str>,
) -> CoreResult<ArchiveExtractResult> {
    let mut reader = sevenz_rust::SevenZReader::open(path, sevenz_password(password))
        .map_err(|e| map_7z_error(e, password.is_some()))?;
    let has_password = password.is_some();
    let mut extracted = 0usize;
    let mut skipped = 0usize;
    let mut files = Vec::new();
    let mut error: Option<CoreError> = None;

    let result = reader.for_each_entries(&mut |entry: &sevenz_rust::SevenZArchiveEntry,
                                              reader: &mut dyn Read|
     -> Result<bool, sevenz_rust::Error> {
        let raw_name = entry.name.clone();
        let norm = display_entry_path(&raw_name);
        let is_dir = entry.is_directory();
        if !matches_wanted(&norm, wanted) {
            // Drain the stream so the solid block stays aligned for later entries.
            let _ = std::io::copy(reader, &mut std::io::sink());
            return Ok(true);
        }
        match sanitize_entry_path(&raw_name) {
            Err(_) => {
                skipped += 1;
                let _ = std::io::copy(reader, &mut std::io::sink());
                Ok(true)
            }
            Ok(safe) => {
                let out_path = match verify_within_root(dest, &safe) {
                    Ok(p) => p,
                    Err(_) => {
                        skipped += 1;
                        let _ = std::io::copy(reader, &mut std::io::sink());
                        return Ok(true);
                    }
                };
                if is_dir {
                    if let Err(e) = std::fs::create_dir_all(&out_path) {
                        error = Some(CoreError::from(e));
                        return Ok(false);
                    }
                    let _ = std::io::copy(reader, &mut std::io::sink());
                    return Ok(true);
                }
                if let Some(parent) = out_path.parent() {
                    if let Err(e) = std::fs::create_dir_all(parent) {
                        error = Some(CoreError::from(e));
                        return Ok(false);
                    }
                }
                if let Err(e) = verify_within_root(dest, &safe) {
                    error = Some(e);
                    return Ok(false);
                }
                let mut out = match File::create(&out_path) {
                    Ok(f) => f,
                    Err(e) => {
                        error = Some(CoreError::from(e));
                        return Ok(false);
                    }
                };
                if let Err(e) = std::io::copy(reader, &mut out) {
                    error = Some(CoreError::Other(format!("7z extract failed: {e}")));
                    let _ = has_password;
                    return Ok(false);
                }
                extracted += 1;
                files.push(rel_string(&safe));
                Ok(true)
            }
        }
    });
    if let Some(err) = error {
        return Err(err);
    }
    result.map_err(|e| map_7z_error(e, has_password))?;
    Ok(ArchiveExtractResult {
        extracted,
        skipped,
        dest_dir: dest.to_string_lossy().to_string(),
        files,
    })
}

// ---------------------------------------------------------------------------
// CLI helpers and fallbacks (rar / unsupported native variants)
// ---------------------------------------------------------------------------

fn path_lookup(name: &str) -> Option<PathBuf> {
    let candidate = Path::new(name);
    if candidate.is_absolute() || name.contains('/') || name.contains('\\') {
        return candidate.is_file().then(|| candidate.to_path_buf());
    }
    let path_var = std::env::var_os("PATH")?;
    let exts: Vec<String> = if std::env::consts::OS == "windows" {
        std::env::var("PATHEXT")
            .unwrap_or_else(|_| ".COM;.EXE;.BAT;.CMD".to_string())
            .split(';')
            .filter(|s| !s.is_empty())
            .map(|s| s.to_lowercase())
            .collect()
    } else {
        vec![String::new()]
    };
    for dir in std::env::split_paths(&path_var) {
        if name.contains('.') {
            let direct = dir.join(name);
            if direct.is_file() {
                return Some(direct);
            }
        }
        for ext in &exts {
            let file = if ext.is_empty() || name.to_lowercase().ends_with(ext.as_str()) {
                dir.join(name)
            } else {
                dir.join(format!("{name}{ext}"))
            };
            if file.is_file() {
                return Some(file);
            }
        }
    }
    None
}

fn find_7z() -> Option<PathBuf> {
    if let Ok(p) = std::env::var("RASD_7Z_PATH") {
        let pb = PathBuf::from(p);
        if pb.is_file() {
            return Some(pb);
        }
    }
    for name in ["7z", "7za", "7zz", "7z.exe"] {
        if let Some(p) = path_lookup(name) {
            return Some(p);
        }
    }
    let absolutes = [
        r"C:\Program Files\7-Zip\7z.exe",
        r"C:\Program Files (x86)\7-Zip\7z.exe",
        "/usr/bin/7z",
        "/usr/bin/7zz",
        "/usr/bin/7za",
        "/opt/homebrew/bin/7z",
        "/usr/local/bin/7z",
    ];
    for a in absolutes {
        let p = PathBuf::from(a);
        if p.is_file() {
            return Some(p);
        }
    }
    None
}

fn find_unrar() -> Option<PathBuf> {
    for name in ["unrar", "unrar.exe", "UnRAR.exe"] {
        if let Some(p) = path_lookup(name) {
            return Some(p);
        }
    }
    for a in [
        r"C:\Program Files\WinRAR\UnRAR.exe",
        r"C:\Program Files\WinRAR\unrar.exe",
        r"C:\Program Files (x86)\WinRAR\UnRAR.exe",
        "/usr/bin/unrar",
        "/usr/local/bin/unrar",
        "/opt/homebrew/bin/unrar",
    ] {
        let p = PathBuf::from(a);
        if p.is_file() {
            return Some(p);
        }
    }
    None
}

fn find_bsdtar() -> Option<PathBuf> {
    for name in ["bsdtar", "bsdtar.exe", "tar"] {
        if let Some(p) = path_lookup(name) {
            return Some(p);
        }
    }
    None
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum CliTool {
    SevenZip,
    Unrar,
    Bsdtar,
}

impl CliTool {
    fn name(self) -> &'static str {
        match self {
            CliTool::SevenZip => "7z",
            CliTool::Unrar => "unrar",
            CliTool::Bsdtar => "bsdtar",
        }
    }
}

fn pick_cli(prefer_unrar_for_rar: bool) -> Option<(CliTool, PathBuf)> {
    if let Some(p) = find_7z() {
        return Some((CliTool::SevenZip, p));
    }
    if prefer_unrar_for_rar {
        if let Some(p) = find_unrar() {
            return Some((CliTool::Unrar, p));
        }
    }
    if let Some(p) = find_bsdtar() {
        return Some((CliTool::Bsdtar, p));
    }
    if !prefer_unrar_for_rar {
        if let Some(p) = find_unrar() {
            return Some((CliTool::Unrar, p));
        }
    }
    None
}

fn no_tool_error(fmt: &str) -> CoreError {
    CoreError::Other(format!(
        "لا يوجد أداة استخراج لهذا الأرشيف ({fmt}). ثبّت 7-Zip أو WinRAR (unrar) أو bsdtar ثم أعد المحاولة."
    ))
}

fn classify_cli_failure(stdout: &str, stderr: &str, had_password: bool) -> CoreError {
    let combined = format!("{stdout}\n{stderr}");
    let lower = combined.to_lowercase();
    let pwd_related = lower.contains("wrong password")
        || lower.contains("password is incorrect")
        || lower.contains("incorrect password")
        || lower.contains("enter password")
        || lower.contains("can not open encrypted archive")
        || lower.contains("encrypted file is bad")
        || combined.contains("كلمة المرور");
    if pwd_related {
        CoreError::Other(if had_password {
            PASSWORD_WRONG_MSG.to_string()
        } else {
            PASSWORD_REQUIRED_MSG.to_string()
        })
    } else {
        let msg = combined.trim();
        let tail: String = msg.chars().rev().take(500).collect::<String>().chars().rev().collect();
        CoreError::Other(format!("فشل استخراج الأرشيف: {tail}"))
    }
}

fn run_cli(cmd: &mut Command) -> Result<std::process::Output, CoreError> {
    crate::config::configure_hidden_command(cmd);
    cmd.stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .output()
        .map_err(|e| CoreError::Other(format!("failed to launch extractor: {e}")))
}

fn cli_list(path: &Path, fmt: &str, password: Option<&str>) -> CoreResult<ArchiveListing> {
    let (tool, exe) = pick_cli(fmt == "rar").ok_or_else(|| no_tool_error(fmt))?;
    let mut cmd = Command::new(&exe);
    match tool {
        CliTool::SevenZip => {
            cmd.arg("l").arg("-slt").arg("-ba").arg("-bd");
            if let Some(pwd) = password {
                cmd.arg(format!("-p{pwd}"));
            }
            cmd.arg(path);
        }
        CliTool::Unrar => {
            cmd.arg("lb").arg("-c-");
            cmd.arg(match password {
                Some(pwd) => format!("-p{pwd}"),
                None => "-p-".to_string(),
            });
            cmd.arg(path);
        }
        CliTool::Bsdtar => {
            cmd.arg("-tf").arg(path);
        }
    }
    let out = run_cli(&mut cmd)?;
    let stdout = String::from_utf8_lossy(&out.stdout).to_string();
    let stderr = String::from_utf8_lossy(&out.stderr).to_string();
    if !out.status.success() {
        return Err(classify_cli_failure(&stdout, &stderr, password.is_some()));
    }
    let mut entries: Vec<ArchiveEntry> = Vec::new();
    let mut any_encrypted = false;
    let mut total = 0u64;
    match tool {
        CliTool::SevenZip => {
            // Parse `7z l -slt -ba` blocks (`Key = Value`, blank line separated).
            let mut cur: Option<(String, u64, u64, String, bool, bool, bool)> = None;
            // (path, size, packed, modified, is_dir, encrypted, folder)
            let flush = |cur: &mut Option<(String, u64, u64, String, bool, bool, bool)>,
                             entries: &mut Vec<ArchiveEntry>,
                             total: &mut u64,
                             any_encrypted: &mut bool| {
                if let Some((p, size, packed, modified, is_dir, encrypted, _folder)) = cur.take() {
                    if p.trim().is_empty() {
                        return;
                    }
                    let norm = display_entry_path(&p);
                    if norm.is_empty() {
                        return;
                    }
                    if encrypted {
                        *any_encrypted = true;
                    }
                    if !is_dir {
                        *total = total.saturating_add(size);
                    }
                    let modified = if modified.trim().is_empty() {
                        None
                    } else {
                        Some(trim_seconds(&modified))
                    };
                    entries.push(entry_from_parts(
                        entries.len(),
                        &norm,
                        is_dir,
                        size,
                        packed,
                        encrypted,
                        modified,
                    ));
                }
            };
            for line in stdout.lines() {
                let line = line.trim_end_matches('\r');
                if line.trim().is_empty() {
                    flush(&mut cur, &mut entries, &mut total, &mut any_encrypted);
                    continue;
                }
                let Some((key, value)) = line.split_once(" = ") else {
                    if line.starts_with("Path =") {
                        // "Path = " with empty value or trailing spaces.
                        flush(&mut cur, &mut entries, &mut total, &mut any_encrypted);
                        cur = Some((String::new(), 0, 0, String::new(), false, false, false));
                    }
                    continue;
                };
                let key = key.trim();
                let value = value.trim();
                match key {
                    "Path" => {
                        flush(&mut cur, &mut entries, &mut total, &mut any_encrypted);
                        cur = Some((value.to_string(), 0, 0, String::new(), false, false, false));
                    }
                    "Size" => {
                        if let Some(c) = cur.as_mut() {
                            c.1 = value.parse().unwrap_or(0);
                        }
                    }
                    "Packed Size" => {
                        if let Some(c) = cur.as_mut() {
                            c.2 = value.parse().unwrap_or(0);
                        }
                    }
                    "Modified" => {
                        if let Some(c) = cur.as_mut() {
                            c.3 = value.to_string();
                        }
                    }
                    "Folder" => {
                        if let Some(c) = cur.as_mut() {
                            c.6 = value == "+";
                        }
                    }
                    "Attributes" => {
                        if let Some(c) = cur.as_mut() {
                            let attr = value.split_whitespace().next().unwrap_or("");
                            if attr.starts_with('D') || attr.starts_with('d') {
                                c.4 = true;
                            }
                        }
                    }
                    "Encrypted" => {
                        if let Some(c) = cur.as_mut() {
                            c.5 = value == "+";
                        }
                    }
                    _ => {}
                }
            }
            flush(&mut cur, &mut entries, &mut total, &mut any_encrypted);
            // `Folder = +` may have been parsed before/after Attributes.
            for e in entries.iter_mut() {
                if e.path.ends_with('/') && !e.is_dir {
                    e.is_dir = true;
                    e.size = 0;
                }
            }
            // Mark directory entries from the `Folder = +` flag we stored temporarily.
            // (Handled by re-scanning the raw output below for robustness.)
            let mut folder_paths: std::collections::HashSet<String> = std::collections::HashSet::new();
            let mut last_path: Option<String> = None;
            for line in stdout.lines() {
                let line = line.trim_end_matches('\r').trim();
                if let Some(rest) = line.strip_prefix("Path = ") {
                    last_path = Some(display_entry_path(rest));
                } else if line == "Folder = +" {
                    if let Some(p) = &last_path {
                        folder_paths.insert(p.clone());
                    }
                }
            }
            for e in entries.iter_mut() {
                if folder_paths.contains(e.path.trim_end_matches('/')) {
                    e.is_dir = true;
                    e.size = 0;
                }
            }
        }
        CliTool::Unrar | CliTool::Bsdtar => {
            for line in stdout.lines() {
                let raw = line.trim_end_matches('\r').trim();
                if raw.is_empty() {
                    continue;
                }
                let is_dir = raw.ends_with('/') || raw.ends_with('\\');
                let entry = entry_from_parts(entries.len(), raw, is_dir, 0, 0, false, None);
                if entry.path.is_empty() {
                    continue;
                }
                entries.push(entry);
            }
        }
    }
    Ok(ArchiveListing {
        path: path.to_string_lossy().to_string(),
        file_name: file_name_of(path),
        format: fmt.to_string(),
        entries,
        encrypted: any_encrypted || password.is_some(),
        total_uncompressed: total,
        using_cli: true,
        tool: Some(tool.name().to_string()),
    })
}

fn trim_seconds(stamp: &str) -> String {
    let s = stamp.trim();
    if s.len() >= 16 {
        s[..16].to_string()
    } else {
        s.to_string()
    }
}

fn walk_extracted(dest: &Path) -> (usize, Vec<String>) {
    let mut count = 0usize;
    let mut files = Vec::new();
    for entry in walkdir::WalkDir::new(dest).into_iter().flatten() {
        if entry.file_type().is_file() {
            count += 1;
            if let Ok(rel) = entry.path().strip_prefix(dest) {
                files.push(rel_string(rel));
            }
        }
    }
    files.sort();
    (count, files)
}

fn cli_extract(
    path: &Path,
    fmt: &str,
    dest: &Path,
    wanted: &[String],
    password: Option<&str>,
) -> CoreResult<ArchiveExtractResult> {
    for w in wanted {
        sanitize_entry_path(w)?;
    }
    let (tool, exe) = pick_cli(fmt == "rar").ok_or_else(|| no_tool_error(fmt))?;
    let mut cmd = Command::new(&exe);
    match tool {
        CliTool::SevenZip => {
            cmd.arg("x").arg("-y").arg("-bd").arg("-bso0").arg("-bsp0").arg("-spd");
            cmd.arg(format!("-o{}", dest.to_string_lossy()));
            if let Some(pwd) = password {
                cmd.arg(format!("-p{pwd}"));
            }
            cmd.arg("--").arg(path);
            for w in wanted {
                cmd.arg(w);
            }
        }
        CliTool::Unrar => {
            cmd.arg("x").arg("-o+").arg("-inul").arg("-y");
            cmd.arg(match password {
                Some(pwd) => format!("-p{pwd}"),
                None => "-p-".to_string(),
            });
            cmd.arg(path);
            for w in wanted {
                cmd.arg(w);
            }
            // Destination directory must end with a separator for unrar.
            let mut d = dest.to_string_lossy().to_string();
            if !d.ends_with(std::path::MAIN_SEPARATOR) {
                d.push(std::path::MAIN_SEPARATOR);
            }
            cmd.arg(d);
        }
        CliTool::Bsdtar => {
            cmd.arg("-xf").arg(path).arg("-C").arg(dest);
            for w in wanted {
                cmd.arg(w);
            }
        }
    }
    let out = run_cli(&mut cmd)?;
    let stdout = String::from_utf8_lossy(&out.stdout).to_string();
    let stderr = String::from_utf8_lossy(&out.stderr).to_string();
    if !out.status.success() {
        return Err(classify_cli_failure(&stdout, &stderr, password.is_some()));
    }
    let (count, files) = walk_extracted(dest);
    Ok(ArchiveExtractResult {
        extracted: count,
        skipped: 0,
        dest_dir: dest.to_string_lossy().to_string(),
        files,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use tempfile::TempDir;

    fn zip_add(zip: &mut zip::ZipWriter<File>, name: &str, content: &[u8]) {
        let opts = zip::write::SimpleFileOptions::default()
            .compression_method(zip::CompressionMethod::Deflated);
        zip.start_file(name, opts).unwrap();
        zip.write_all(content).unwrap();
    }

    #[test]
    fn sanitize_rejects_zip_slip_and_unsafe_paths() {
        // Classic Zip-Slip traversal must be rejected.
        assert!(sanitize_entry_path("../../evil").is_err());
        assert!(sanitize_entry_path("../../evil.txt").is_err());
        assert!(sanitize_entry_path("a/../../b.txt").is_err());
        assert!(sanitize_entry_path("..\\..\\evil.txt").is_err());
        assert!(sanitize_entry_path("..").is_err());
        // Absolute paths, drive prefixes, UNC paths and NUL bytes.
        assert!(sanitize_entry_path("/etc/passwd").is_err());
        assert!(sanitize_entry_path("\\\\server\\share\\x").is_err());
        assert!(sanitize_entry_path("C:\\Windows\\evil.dll").is_err());
        assert!(sanitize_entry_path("C:evil.txt").is_err());
        assert!(sanitize_entry_path("dir/file\0.txt").is_err());
        // Normal nested entries are accepted and normalized.
        assert_eq!(
            sanitize_entry_path("folder/sub/file.txt").unwrap(),
            PathBuf::from("folder").join("sub").join("file.txt")
        );
        assert_eq!(
            sanitize_entry_path("./folder//file.txt").unwrap(),
            PathBuf::from("folder").join("file.txt")
        );
        assert_eq!(sanitize_entry_path("folder\\file.txt").unwrap(), PathBuf::from("folder").join("file.txt"));
    }

    #[test]
    fn zip_slip_entry_is_skipped_during_extraction() {
        let tmp = TempDir::new().unwrap();
        let archive_path = tmp.path().join("evil.zip");
        {
            let file = File::create(&archive_path).unwrap();
            let mut zip = zip::ZipWriter::new(file);
            zip_add(&mut zip, "../../evil.txt", b"pwned");
            zip_add(&mut zip, "nested/../../escape.txt", b"pwned2");
            zip_add(&mut zip, "/absolute.txt", b"pwned3");
            zip_add(&mut zip, "good/ok.txt", b"safe content");
            zip.finish().unwrap();
        }

        let listing = list_archive(&archive_path, None).unwrap();
        assert_eq!(listing.format, "zip");
        assert!(!listing.using_cli);
        assert_eq!(listing.entries.len(), 4);
        let ok = listing.entries.iter().find(|e| e.name == "ok.txt").unwrap();
        assert_eq!(ok.parent, "good");
        assert_eq!(ok.size, 12);
        assert!(!ok.encrypted);

        let dest = tmp.path().join("out").join("deep").join("dir");
        let result = extract_all(&archive_path, &dest, None).unwrap();
        assert_eq!(result.extracted, 1);
        assert_eq!(result.skipped, 3, "three malicious entries must be skipped");
        assert_eq!(result.files, vec!["good/ok.txt".to_string()]);
        assert_eq!(std::fs::read(dest.join("good").join("ok.txt")).unwrap(), b"safe content");
        // Nothing escaped anywhere above the destination directory.
        assert!(!tmp.path().join("evil.txt").exists());
        assert!(!tmp.path().join("out").join("evil.txt").exists());
        assert!(!tmp.path().join("out").join("escape.txt").exists());
        assert!(!dest.join("escape.txt").exists());
        // Walk the whole temp tree: only the archive and the single safe file exist.
        let mut others = Vec::new();
        for entry in walkdir::WalkDir::new(tmp.path()).into_iter().flatten() {
            if entry.file_type().is_file() {
                let name = entry.file_name().to_string_lossy().to_string();
                if name != "evil.zip" && name != "ok.txt" {
                    others.push(entry.path().to_path_buf());
                }
            }
        }
        assert!(others.is_empty(), "unexpected files extracted: {others:?}");
    }

    #[test]
    fn zip_roundtrip_listing_hierarchy_and_selective_extract() {
        let tmp = TempDir::new().unwrap();
        let archive_path = tmp.path().join("project.zip");
        {
            let file = File::create(&archive_path).unwrap();
            let mut zip = zip::ZipWriter::new(file);
            let dir_opts = zip::write::SimpleFileOptions::default();
            zip.add_directory("folder/", dir_opts).unwrap();
            zip_add(&mut zip, "folder/a.txt", b"alpha");
            zip_add(&mut zip, "folder/sub/b.txt", b"bravo");
            zip_add(&mut zip, "root.txt", b"root");
            zip.finish().unwrap();
        }
        let listing = list_archive(&archive_path, None).unwrap();
        assert_eq!(listing.file_name, "project.zip");
        assert_eq!(listing.format, "zip");
        assert!(listing.entries.iter().any(|e| e.is_dir && e.name == "folder"));
        let b = listing.entries.iter().find(|e| e.path == "folder/sub/b.txt").unwrap();
        assert_eq!(b.parent, "folder/sub");
        assert_eq!(b.name, "b.txt");
        assert_eq!(listing.total_uncompressed, 14); // folder dir entries carry no data

        // Extract only the `folder/sub` subtree.
        let dest = tmp.path().join("selected");
        let selected = extract_entries(&archive_path, &dest, &["folder/sub".to_string()], None).unwrap();
        assert_eq!(selected.extracted, 1);
        assert!(dest.join("folder").join("sub").join("b.txt").is_file());
        assert!(!dest.join("folder").join("a.txt").exists());
        assert!(!dest.join("root.txt").exists());

        // Extract everything.
        let dest_all = tmp.path().join("all");
        let all = extract_all(&archive_path, &dest_all, None).unwrap();
        assert_eq!(all.extracted, 3);
        assert_eq!(all.skipped, 0);
        assert_eq!(std::fs::read(dest_all.join("root.txt")).unwrap(), b"root");
        assert_eq!(
            std::fs::read(dest_all.join("folder").join("sub").join("b.txt")).unwrap(),
            b"bravo"
        );
    }

    fn tar_bytes(files: &[(&str, &[u8])]) -> Vec<u8> {
        let mut builder = tar::Builder::new(Vec::new());
        for (name, data) in files {
            let mut header = tar::Header::new_gnu();
            header.set_size(data.len() as u64);
            header.set_mode(0o644);
            header.set_cksum();
            builder.append_data(&mut header, *name, *data).unwrap();
        }
        builder.into_inner().unwrap()
    }

    #[test]
    fn tar_gz_and_single_stream_archives_roundtrip() {
        let tmp = TempDir::new().unwrap();
        let files: [(&str, &[u8]); 2] = [("docs/readme.txt", b"hello tar"), ("top.bin", b"\x00\x01\x02")];

        // Plain .tar
        let tar_path = tmp.path().join("bundle.tar");
        std::fs::write(&tar_path, tar_bytes(&files)).unwrap();
        let listing = list_archive(&tar_path, None).unwrap();
        assert_eq!(listing.format, "tar");
        assert_eq!(listing.entries.len(), 2);
        assert_eq!(listing.total_uncompressed, 9 + 3);
        let dest = tmp.path().join("tar_out");
        let res = extract_all(&tar_path, &dest, None).unwrap();
        assert_eq!(res.extracted, 2);
        assert_eq!(std::fs::read(dest.join("docs").join("readme.txt")).unwrap(), b"hello tar");

        // .tar.gz
        let tgz_path = tmp.path().join("bundle.tar.gz");
        {
            let mut enc = flate2::write::GzEncoder::new(File::create(&tgz_path).unwrap(), flate2::Compression::default());
            enc.write_all(&tar_bytes(&files)).unwrap();
            enc.finish().unwrap();
        }
        let listing = list_archive(&tgz_path, None).unwrap();
        assert_eq!(listing.format, "tar.gz");
        assert_eq!(listing.entries.len(), 2);
        let dest = tmp.path().join("tgz_out");
        let res = extract_entries(&tgz_path, &dest, &["top.bin".to_string()], None).unwrap();
        assert_eq!(res.extracted, 1);
        assert_eq!(std::fs::read(dest.join("top.bin")).unwrap(), b"\x00\x01\x02");
        assert!(!dest.join("docs").exists());

        // Single-stream .gz
        let gz_path = tmp.path().join("note.txt.gz");
        {
            let mut enc = flate2::write::GzEncoder::new(File::create(&gz_path).unwrap(), flate2::Compression::default());
            enc.write_all(b"compressed note").unwrap();
            enc.finish().unwrap();
        }
        let listing = list_archive(&gz_path, None).unwrap();
        assert_eq!(listing.format, "gz");
        assert_eq!(listing.entries.len(), 1);
        assert_eq!(listing.entries[0].name, "note.txt");
        assert_eq!(listing.entries[0].size, 15);
        let dest = tmp.path().join("gz_out");
        let res = extract_all(&gz_path, &dest, None).unwrap();
        assert_eq!(res.extracted, 1);
        assert_eq!(std::fs::read(dest.join("note.txt")).unwrap(), b"compressed note");

        // Single-stream .bz2
        let bz_path = tmp.path().join("data.bin.bz2");
        {
            let mut enc = bzip2::write::BzEncoder::new(File::create(&bz_path).unwrap(), bzip2::Compression::default());
            enc.write_all(b"bzip payload").unwrap();
            enc.finish().unwrap();
        }
        let listing = list_archive(&bz_path, None).unwrap();
        assert_eq!(listing.format, "bz2");
        assert_eq!(listing.entries[0].name, "data.bin");
        let dest = tmp.path().join("bz_out");
        extract_all(&bz_path, &dest, None).unwrap();
        assert_eq!(std::fs::read(dest.join("data.bin")).unwrap(), b"bzip payload");

        // Single-stream .xz
        let xz_path = tmp.path().join("log.txt.xz");
        {
            let mut out = Vec::new();
            lzma_rs::xz_compress(&mut Cursor::new(b"xz payload".to_vec()), &mut out).unwrap();
            std::fs::write(&xz_path, out).unwrap();
        }
        let listing = list_archive(&xz_path, None).unwrap();
        assert_eq!(listing.format, "xz");
        assert_eq!(listing.entries[0].name, "log.txt");
        let dest = tmp.path().join("xz_out");
        extract_all(&xz_path, &dest, None).unwrap();
        assert_eq!(std::fs::read(dest.join("log.txt")).unwrap(), b"xz payload");
    }

    #[test]
    fn sevenz_roundtrip_list_and_extract() {
        let tmp = TempDir::new().unwrap();
        let src = tmp.path().join("src");
        std::fs::create_dir_all(src.join("inner")).unwrap();
        std::fs::write(src.join("alpha.txt"), b"alpha-7z").unwrap();
        std::fs::write(src.join("inner").join("beta.txt"), b"beta-7z-data").unwrap();

        let archive_path = tmp.path().join("bundle.7z");
        {
            let mut sz = sevenz_rust::SevenZWriter::create(&archive_path).unwrap();
            for (disk, name) in [("alpha.txt", "alpha.txt"), ("inner/beta.txt", "inner/beta.txt")] {
                let p = src.join(disk.replace('/', std::path::MAIN_SEPARATOR_STR));
                let entry = sevenz_rust::SevenZArchiveEntry::from_path(&p, name.to_string());
                sz.push_archive_entry(entry, Some(File::open(&p).unwrap())).unwrap();
            }
            sz.finish().unwrap();
        }

        let listing = list_archive(&archive_path, None).unwrap();
        assert_eq!(listing.format, "7z");
        assert!(!listing.using_cli);
        assert!(!listing.encrypted);
        assert_eq!(listing.entries.len(), 2);
        assert_eq!(listing.total_uncompressed, 8 + 12);
        let beta = listing.entries.iter().find(|e| e.name == "beta.txt").unwrap();
        assert_eq!(beta.parent, "inner");

        let dest = tmp.path().join("out7z");
        let res = extract_all(&archive_path, &dest, None).unwrap();
        assert_eq!(res.extracted, 2);
        assert_eq!(res.skipped, 0);
        assert_eq!(std::fs::read(dest.join("alpha.txt")).unwrap(), b"alpha-7z");
        assert_eq!(
            std::fs::read(dest.join("inner").join("beta.txt")).unwrap(),
            b"beta-7z-data"
        );

        // Selective extraction from 7z.
        let dest2 = tmp.path().join("out7z_sel");
        let res2 = extract_entries(&archive_path, &dest2, &["inner".to_string()], None).unwrap();
        assert_eq!(res2.extracted, 1);
        assert!(dest2.join("inner").join("beta.txt").is_file());
        assert!(!dest2.join("alpha.txt").exists());
    }

    #[test]
    fn detect_format_and_missing_archive_errors() {
        assert_eq!(detect_format(Path::new("a.TAR.GZ")).unwrap(), "tar.gz");
        assert_eq!(detect_format(Path::new("a.tgz")).unwrap(), "tar.gz");
        assert_eq!(detect_format(Path::new("a.tar.bz2")).unwrap(), "tar.bz2");
        assert_eq!(detect_format(Path::new("a.txz")).unwrap(), "tar.xz");
        assert_eq!(detect_format(Path::new("a.ZIP")).unwrap(), "zip");
        assert_eq!(detect_format(Path::new("a.7z")).unwrap(), "7z");
        assert_eq!(detect_format(Path::new("a.rar")).unwrap(), "rar");
        assert!(detect_format(Path::new("a.docx")).is_err());
        let tmp = TempDir::new().unwrap();
        assert!(list_archive(&tmp.path().join("missing.zip"), None).is_err());
        assert!(extract_all(&tmp.path().join("missing.zip"), &tmp.path().join("o"), None).is_err());
    }

    #[test]
    fn zip_symlink_entries_are_skipped_and_never_extracted() {
        let tmp = TempDir::new().unwrap();
        let archive_path = tmp.path().join("symlink.zip");
        {
            let file = File::create(&archive_path).unwrap();
            let mut zip = zip::ZipWriter::new(file);
            let sym_opts = zip::write::SimpleFileOptions::default();
            zip.add_symlink("escape_link", "../../outside", sym_opts).unwrap();
            zip_add(&mut zip, "safe/doc.txt", b"safe");
            zip.finish().unwrap();
        }
        let dest = tmp.path().join("extract");
        let res = extract_all(&archive_path, &dest, None).unwrap();
        assert_eq!(res.extracted, 1);
        assert_eq!(res.skipped, 1, "symlink entry must be skipped");
        assert!(!dest.join("escape_link").exists());
        assert_eq!(std::fs::read(dest.join("safe").join("doc.txt")).unwrap(), b"safe");
    }

    #[test]
    fn tar_symlink_entries_are_skipped_during_extraction() {
        let tmp = TempDir::new().unwrap();
        let tar_path = tmp.path().join("symlink.tar");
        {
            let mut builder = tar::Builder::new(Vec::new());
            let mut sym = tar::Header::new_gnu();
            sym.set_entry_type(tar::EntryType::Symlink);
            sym.set_size(0);
            sym.set_mode(0o777);
            sym.set_cksum();
            builder.append_link(&mut sym, "bad_link", "../../outside").unwrap();

            let mut file_hdr = tar::Header::new_gnu();
            file_hdr.set_size(4);
            file_hdr.set_mode(0o644);
            file_hdr.set_cksum();
            builder.append_data(&mut file_hdr, "good.txt", &b"safe"[..]).unwrap();

            std::fs::write(&tar_path, builder.into_inner().unwrap()).unwrap();
        }
        let dest = tmp.path().join("tar_extract");
        let res = extract_all(&tar_path, &dest, None).unwrap();
        assert_eq!(res.extracted, 1);
        assert_eq!(res.skipped, 1, "tar symlink must be skipped");
        assert!(!dest.join("bad_link").exists());
        assert_eq!(std::fs::read(dest.join("good.txt")).unwrap(), b"safe");
    }
}
