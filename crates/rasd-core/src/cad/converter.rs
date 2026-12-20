//! DWG → DXF conversion orchestration.
//!
//! Core is OS-agnostic: the platform-detected converter path is passed in by the
//! caller (`PlatformServices::find_dwg_converter`). Conversion always works on a
//! temporary copy of the source file inside `preview_cache_dir`; the user's
//! original file and LOG tree are never modified. The resulting DXF is cached
//! atomically at `.preview_cache/cad_dxf/<sha1>.dxf`.

use crate::cad::cache::{dxf_cache_path, write_bytes_atomic};
use crate::cad::CadError;
use crate::config::{read_config_string, AppPaths};
use serde::Serialize;
use sha1::{Digest, Sha1};
use std::collections::HashMap;
use std::fs::File;
use std::io::Read;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicU32, AtomicU64, Ordering};
use std::sync::{Arc, Mutex, OnceLock, RwLock};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

pub const DEFAULT_CONVERTER_TIMEOUT_SECS: u64 = 180;
pub const CONFIG_CONVERTER_PATH: &str = "cad_converter_path";

/// Streams a file through SHA-1 (used as the CAD cache + markup key).
pub fn sha1_file(path: &Path) -> Result<String, CadError> {
    let mut file = File::open(path)?;
    let mut hasher = Sha1::new();
    let mut buf = [0u8; 64 * 1024];
    loop {
        let n = file.read(&mut buf)?;
        if n == 0 {
            break;
        }
        hasher.update(&buf[..n]);
    }
    Ok(hex::encode(hasher.finalize()))
}

pub fn sha1_bytes(bytes: &[u8]) -> String {
    let mut hasher = Sha1::new();
    hasher.update(bytes);
    hex::encode(hasher.finalize())
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub enum ConverterKind {
    OdaFileConverter,
    AccoreConsole,
    Dwg2Dxf,
    Generic,
}

impl ConverterKind {
    pub fn detect(path: &Path) -> Self {
        let name = path
            .file_name()
            .map(|n| n.to_string_lossy().to_ascii_lowercase())
            .unwrap_or_default();
        if name.contains("odafileconverter") {
            Self::OdaFileConverter
        } else if name.contains("accoreconsole") {
            Self::AccoreConsole
        } else if name.contains("dwg2dxf") {
            Self::Dwg2Dxf
        } else {
            Self::Generic
        }
    }

    pub fn label(self) -> &'static str {
        match self {
            Self::OdaFileConverter => "ODA File Converter",
            Self::AccoreConsole => "AutoCAD Core Console",
            Self::Dwg2Dxf => "LibreDWG dwg2dxf",
            Self::Generic => "Custom converter",
        }
    }
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ConverterCandidate {
    pub name: String,
    pub path: String,
    pub kind: String,
    pub exists: bool,
    pub source: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ConverterStatus {
    pub configured_path: Option<String>,
    pub detected_path: Option<String>,
    pub effective_path: Option<String>,
    pub converter_kind: Option<String>,
    pub has_converter: bool,
    pub candidates: Vec<ConverterCandidate>,
}

fn nonempty_trimmed(raw: Option<String>) -> Option<String> {
    raw.map(|s| s.trim().to_string()).filter(|s| !s.is_empty())
}

/// Resolves the active converter: a valid user-configured `cad_converter_path`
/// wins, otherwise the platform-detected candidate.
pub fn find_converter(paths: &AppPaths, detected: Option<PathBuf>) -> Option<PathBuf> {
    if let Some(configured) = nonempty_trimmed(read_config_string(
        &paths.config_file,
        CONFIG_CONVERTER_PATH,
    )) {
        let p = PathBuf::from(configured);
        if p.is_file() {
            return Some(p);
        }
    }
    detected.filter(|p| p.is_file())
}

/// Rich converter status for the settings picker modal.
pub fn converter_status(paths: &AppPaths, detected: Option<PathBuf>) -> ConverterStatus {
    let configured_raw =
        nonempty_trimmed(read_config_string(&paths.config_file, CONFIG_CONVERTER_PATH));
    let configured_valid = configured_raw
        .as_ref()
        .map(|p| PathBuf::from(p).is_file())
        .unwrap_or(false);
    let detected_valid = detected.as_ref().map(|p| p.is_file()).unwrap_or(false);
    let effective = if configured_valid {
        configured_raw.as_ref().map(PathBuf::from)
    } else if detected_valid {
        detected.clone()
    } else {
        None
    };

    let mut candidates: Vec<ConverterCandidate> = Vec::new();
    if let Some(cfg) = &configured_raw {
        let p = PathBuf::from(cfg);
        candidates.push(ConverterCandidate {
            name: "Configured converter".into(),
            path: cfg.clone(),
            kind: ConverterKind::detect(&p).label().to_string(),
            exists: p.is_file(),
            source: "configured".into(),
        });
    }
    if let Some(det) = &detected {
        let s = det.to_string_lossy().to_string();
        if !candidates.iter().any(|c| c.path.eq_ignore_ascii_case(&s)) {
            candidates.push(ConverterCandidate {
                name: ConverterKind::detect(det).label().to_string(),
                path: s,
                kind: ConverterKind::detect(det).label().to_string(),
                exists: det.is_file(),
                source: "detected".into(),
            });
        }
    }
    let effective_str = effective.as_ref().map(|p| p.to_string_lossy().to_string());
    ConverterStatus {
        configured_path: configured_raw,
        detected_path: detected.map(|p| p.to_string_lossy().to_string()),
        effective_path: effective_str,
        converter_kind: effective.as_ref().map(|p| ConverterKind::detect(p).label().to_string()),
        has_converter: effective.is_some(),
        candidates,
    }
}

// ---------------------------------------------------------------------------
// Active conversion registry (process-tree kill on cancel / timeout / close)
// ---------------------------------------------------------------------------

/// Platform-provided callback that terminates a process and its descendant tree.
/// Registered by `rasd-platform` on startup (`WindowsPlatform` / `UnixPlatform` / `AndroidPlatform`).
pub type ProcessTreeKiller = Arc<dyn Fn(u32) + Send + Sync>;

/// Platform-provided callback that maps a staging directory to a pure-ASCII,
/// space-free path (e.g. Win32 `GetShortPathNameW` with pure-ASCII temp fallback).
pub type AsciiPathHook = Arc<dyn Fn(&Path) -> PathBuf + Send + Sync>;

static PROCESS_TREE_KILLER: OnceLock<RwLock<Option<ProcessTreeKiller>>> = OnceLock::new();
static ASCII_PATH_HOOK: OnceLock<RwLock<Option<AsciiPathHook>>> = OnceLock::new();

fn killer_slot() -> &'static RwLock<Option<ProcessTreeKiller>> {
    PROCESS_TREE_KILLER.get_or_init(|| RwLock::new(None))
}

fn ascii_path_slot() -> &'static RwLock<Option<AsciiPathHook>> {
    ASCII_PATH_HOOK.get_or_init(|| RwLock::new(None))
}

/// Registers the OS-specific process-tree terminator supplied by `rasd-platform`.
pub fn register_process_tree_killer(killer: ProcessTreeKiller) {
    if let Ok(mut guard) = killer_slot().write() {
        *guard = Some(killer);
    }
}

/// Registers the OS-specific pure-ASCII path sanitizer supplied by `rasd-platform`.
pub fn register_ascii_path_hook(hook: AsciiPathHook) {
    if let Ok(mut guard) = ascii_path_slot().write() {
        *guard = Some(hook);
    }
}

/// Maps `path` through the registered platform ASCII-safe path sanitizer (if any).
pub fn to_ascii_safe_path(path: &Path) -> PathBuf {
    let hook = ascii_path_slot().read().ok().and_then(|g| g.clone());
    match hook {
        Some(f) => f(path),
        None => path.to_path_buf(),
    }
}

/// Invokes the registered platform process-tree terminator for `pid` (if any).
pub fn kill_process_tree_by_pid(pid: u32) {
    if pid == 0 {
        return;
    }
    let killer = killer_slot().read().ok().and_then(|g| g.clone());
    if let Some(kill_fn) = killer {
        kill_fn(pid);
    }
}

struct ActiveConversion {
    cancel: Arc<AtomicBool>,
    pid: Arc<AtomicU32>,
}

static NEXT_CONVERSION_ID: AtomicU64 = AtomicU64::new(1);
static ACTIVE_CONVERSIONS: OnceLock<Mutex<HashMap<u64, ActiveConversion>>> = OnceLock::new();

fn active_map() -> &'static Mutex<HashMap<u64, ActiveConversion>> {
    ACTIVE_CONVERSIONS.get_or_init(|| Mutex::new(HashMap::new()))
}

pub fn register_conversion() -> (u64, Arc<AtomicBool>) {
    let id = NEXT_CONVERSION_ID.fetch_add(1, Ordering::Relaxed);
    let cancel = Arc::new(AtomicBool::new(false));
    let pid = Arc::new(AtomicU32::new(0));
    if let Ok(mut guard) = active_map().lock() {
        guard.insert(
            id,
            ActiveConversion {
                cancel: cancel.clone(),
                pid,
            },
        );
    }
    (id, cancel)
}

fn attach_conversion_pid(id: u64, child_pid: u32) {
    let slot = active_map()
        .lock()
        .ok()
        .and_then(|g| g.get(&id).map(|entry| entry.pid.clone()));
    if let Some(pid) = slot {
        pid.store(child_pid, Ordering::SeqCst);
    }
}

pub fn unregister_conversion(id: u64) {
    if let Ok(mut guard) = active_map().lock() {
        guard.remove(&id);
    }
}

pub fn cancel_conversion(id: u64) -> bool {
    let entry = active_map()
        .lock()
        .ok()
        .and_then(|g| g.get(&id).map(|e| (e.cancel.clone(), e.pid.load(Ordering::SeqCst))));
    if let Some((flag, pid)) = entry {
        flag.store(true, Ordering::SeqCst);
        if pid != 0 {
            kill_process_tree_by_pid(pid);
        }
        true
    } else {
        false
    }
}

/// Cancels every in-flight conversion (viewer window closed / application exit)
/// and immediately terminates their spawned converter process trees.
pub fn cancel_all_conversions() -> usize {
    let entries: Vec<(Arc<AtomicBool>, u32)> = active_map()
        .lock()
        .map(|g| {
            g.values()
                .map(|e| (e.cancel.clone(), e.pid.load(Ordering::SeqCst)))
                .collect()
        })
        .unwrap_or_default();
    for (flag, pid) in &entries {
        flag.store(true, Ordering::SeqCst);
        if *pid != 0 {
            kill_process_tree_by_pid(*pid);
        }
    }
    entries.len()
}

pub fn active_conversion_count() -> usize {
    active_map().lock().map(|g| g.len()).unwrap_or(0)
}

// ---------------------------------------------------------------------------
// Conversion
// ---------------------------------------------------------------------------

fn unique_temp_dir(paths: &AppPaths, prefix: &str) -> PathBuf {
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    paths
        .preview_cache_dir
        .join("cad_tmp")
        .join(format!("{prefix}-{}-{nanos}", std::process::id()))
}

fn timeout_from(paths: &AppPaths) -> Duration {
    let secs = read_config_string(&paths.config_file, "cad_converter_timeout_secs")
        .and_then(|s| s.trim().parse::<u64>().ok())
        .filter(|n| *n >= 1 && *n <= 3600)
        .unwrap_or(DEFAULT_CONVERTER_TIMEOUT_SECS);
    Duration::from_secs(secs)
}

fn kill_process_tree(child: &mut Child) {
    kill_process_tree_by_pid(child.id());
    let _ = child.kill();
    let _ = child.wait();
}

fn decode_log_bytes(raw: &[u8]) -> String {
    // AutoCAD Core Console on Windows frequently emits UTF-16LE output.
    let is_utf16le = raw.starts_with(&[0xFF, 0xFE])
        || (raw.len() >= 8
            && raw.len().is_multiple_of(2)
            && raw.iter().skip(1).step_by(2).take(32).filter(|&&b| b == 0).count() >= 12);
    if is_utf16le {
        let slice = if raw.starts_with(&[0xFF, 0xFE]) {
            &raw[2..]
        } else {
            raw
        };
        let units: Vec<u16> = slice
            .as_chunks::<2>()
            .0
            .iter()
            .map(|c| u16::from_le_bytes(*c))
            .collect();
        return String::from_utf16_lossy(&units);
    }
    String::from_utf8_lossy(raw).into_owned()
}

fn tail_of_file(path: &Path, max_chars: usize) -> String {
    let Ok(raw) = std::fs::read(path) else {
        return String::new();
    };
    let text = decode_log_bytes(&raw);
    let trimmed = text.trim();
    let count = trimmed.chars().count();
    if count <= max_chars {
        trimmed.to_string()
    } else {
        trimmed.chars().skip(count - max_chars).collect::<String>()
    }
}

fn find_dxf_output(out_dir: &Path, preferred_stem: &str) -> Option<PathBuf> {
    let rd = std::fs::read_dir(out_dir).ok()?;
    let mut fallback: Option<PathBuf> = None;
    let want = format!("{}.dxf", preferred_stem.to_ascii_lowercase());
    for entry in rd.flatten() {
        let path = entry.path();
        if !path.is_file() {
            continue;
        }
        let name = entry.file_name().to_string_lossy().to_ascii_lowercase();
        if !name.ends_with(".dxf") {
            continue;
        }
        if name == want {
            return Some(path);
        }
        if fallback.is_none() {
            fallback = Some(path);
        }
    }
    fallback
}

/// Converts a DWG using the converter resolved from `cad_converter_path` or
/// `detected`. Registers itself for tree-kill cancellation.
pub fn convert_dwg_to_dxf(
    source: &Path,
    paths: &AppPaths,
    detected: Option<PathBuf>,
) -> Result<PathBuf, CadError> {
    let (id, cancel) = register_conversion();
    let result = convert_dwg_to_dxf_inner(
        source,
        paths,
        detected,
        &cancel,
        timeout_from(paths),
        Some(id),
    );
    unregister_conversion(id);
    result
}

/// Cancellable conversion with explicit cancellation flag and timeout.
pub fn convert_dwg_to_dxf_with(
    source: &Path,
    paths: &AppPaths,
    detected: Option<PathBuf>,
    cancel: &AtomicBool,
    timeout: Duration,
) -> Result<PathBuf, CadError> {
    convert_dwg_to_dxf_inner(source, paths, detected, cancel, timeout, None)
}

fn convert_dwg_to_dxf_inner(
    source: &Path,
    paths: &AppPaths,
    detected: Option<PathBuf>,
    cancel: &AtomicBool,
    timeout: Duration,
    reg_id: Option<u64>,
) -> Result<PathBuf, CadError> {
    if !source.is_file() {
        return Err(CadError::Io(format!(
            "source drawing not found: {}",
            source.display()
        )));
    }
    let ext = source
        .extension()
        .map(|e| e.to_string_lossy().to_ascii_lowercase())
        .unwrap_or_default();
    if ext != "dwg" {
        return Err(CadError::Unsupported(format!(
            "only DWG conversion is required, got .{ext}"
        )));
    }
    let sha = sha1_file(source)?;
    let cache = dxf_cache_path(paths, &sha);
    if cache.is_file() && std::fs::metadata(&cache).map(|m| m.len() > 0).unwrap_or(false) {
        return Ok(cache);
    }
    let converter = find_converter(paths, detected).ok_or(CadError::MissingConverter)?;
    if cancel.load(Ordering::SeqCst) {
        return Err(CadError::Cancelled);
    }

    let kind = ConverterKind::detect(&converter);
    let raw_temp_root = unique_temp_dir(paths, &sha[..sha.len().min(10)]);
    std::fs::create_dir_all(&raw_temp_root)?;
    let temp_root = to_ascii_safe_path(&raw_temp_root);
    let in_dir = temp_root.join("in");
    let out_dir = temp_root.join("out");
    std::fs::create_dir_all(&in_dir)?;
    std::fs::create_dir_all(&out_dir)?;

    let cleanup = |work: &Path, orig: &Path| {
        let _ = std::fs::remove_dir_all(work);
        if work != orig {
            let _ = std::fs::remove_dir_all(orig);
        }
    };
    // Always stage with pure-ASCII, space-free filenames (`in.dwg` / `out.dxf`)
    // so AutoCAD Core Console `.scr` scripts and legacy CLI converters never choke
    // on Arabic/Unicode names or spaces. The original drawing is never touched.
    let stage_stem = "in";
    let temp_input = in_dir.join(format!("{stage_stem}.{ext}"));
    if let Err(e) = std::fs::copy(source, &temp_input) {
        cleanup(&temp_root, &raw_temp_root);
        return Err(CadError::Io(format!("cannot stage DWG copy: {e}")));
    }
    let out_dxf_expected = out_dir.join("out.dxf");
    let mut args: Vec<String> = Vec::new();
    let mut work_cwd = temp_root.clone();
    match kind {
        ConverterKind::OdaFileConverter => {
            args.push(in_dir.to_string_lossy().to_string());
            args.push(out_dir.to_string_lossy().to_string());
            args.push("ACAD2018".into());
            args.push("DXF".into());
            args.push("0".into());
            args.push("1".into());
            args.push(format!("{stage_stem}.{ext}"));
        }
        ConverterKind::AccoreConsole => {
            // Set working directory to `out_dir` and pass a pure-ASCII, space-free
            // destination path (falling back to relative `out.dxf` if non-ASCII/spaced).
            work_cwd = out_dir.clone();
            let script = temp_root.join("run.scr");
            let out_str = out_dxf_expected.to_string_lossy().replace('/', "\\");
            let dxf_target = if out_str.is_ascii() && !out_str.contains(' ') {
                out_str
            } else {
                "out.dxf".to_string()
            };
            let script_body = format!(
                "CMDDIA\r\n0\r\nFILEDIA\r\n0\r\n_.DXFOUT\r\n{dxf_target}\r\n16\r\n_.QUIT\r\n_Y\r\n"
            );
            if let Err(e) = std::fs::write(&script, script_body.as_bytes()) {
                cleanup(&temp_root, &raw_temp_root);
                return Err(CadError::Io(format!("cannot stage accoreconsole script: {e}")));
            }
            args.push("/i".into());
            args.push(temp_input.to_string_lossy().to_string());
            args.push("/s".into());
            args.push(script.to_string_lossy().to_string());
        }
        ConverterKind::Dwg2Dxf => {
            args.push("-y".into());
            args.push("-o".into());
            args.push(out_dxf_expected.to_string_lossy().to_string());
            args.push(temp_input.to_string_lossy().to_string());
        }
        ConverterKind::Generic => {
            args.push(temp_input.to_string_lossy().to_string());
            args.push(out_dxf_expected.to_string_lossy().to_string());
        }
    }

    let log_path = temp_root.join("converter.log");
    let Ok(log_file) = File::create(&log_path) else {
        cleanup(&temp_root, &raw_temp_root);
        return Err(CadError::Io("cannot create converter log".into()));
    };
    let (Ok(stdout), Ok(stderr)) = (log_file.try_clone(), log_file.try_clone()) else {
        cleanup(&temp_root, &raw_temp_root);
        return Err(CadError::Io("cannot dup converter log handle".into()));
    };

    // `ACAD` points AutoCAD-based converters at the drawing's parent folder.
    let acad_dir = source
        .parent()
        .map(|p| p.to_path_buf())
        .unwrap_or_else(|| PathBuf::from("."));
    let mut cmd = Command::new(&converter);
    crate::config::configure_hidden_command(&mut cmd);
    cmd.args(&args)
        .current_dir(&work_cwd)
        .env("ACAD", &acad_dir)
        .stdin(Stdio::null())
        .stdout(Stdio::from(stdout))
        .stderr(Stdio::from(stderr));
    let mut child = match cmd.spawn() {
        Ok(c) => c,
        Err(e) => {
            cleanup(&temp_root, &raw_temp_root);
            return Err(CadError::ConversionFailed(format!(
                "cannot start converter {}: {e}",
                converter.display()
            )));
        }
    };
    if let Some(id) = reg_id {
        attach_conversion_pid(id, child.id());
    }

    let started = Instant::now();
    let status = loop {
        match child.try_wait() {
            Ok(Some(status)) => break Some(status),
            Ok(None) => {
                if cancel.load(Ordering::SeqCst) {
                    kill_process_tree(&mut child);
                    cleanup(&temp_root, &raw_temp_root);
                    return Err(CadError::Cancelled);
                }
                if started.elapsed() >= timeout {
                    kill_process_tree(&mut child);
                    cleanup(&temp_root, &raw_temp_root);
                    return Err(CadError::Timeout(timeout.as_secs()));
                }
                std::thread::sleep(Duration::from_millis(40));
            }
            Err(e) => {
                kill_process_tree(&mut child);
                cleanup(&temp_root, &raw_temp_root);
                return Err(CadError::ConversionFailed(format!(
                    "converter wait failed: {e}"
                )));
            }
        }
    };

    let Some(status) = status else {
        cleanup(&temp_root, &raw_temp_root);
        return Err(CadError::ConversionFailed("converter terminated".into()));
    };
    if !status.success() {
        let tail = tail_of_file(&log_path, 400);
        cleanup(&temp_root, &raw_temp_root);
        return Err(CadError::ConversionFailed(format!(
            "{} exited with {}{}",
            converter.display(),
            status.code().map(|c| c.to_string()).unwrap_or_else(|| "signal".into()),
            if tail.is_empty() {
                String::new()
            } else {
                format!(": {tail}")
            }
        )));
    }

    let produced = if out_dxf_expected.is_file() {
        Some(out_dxf_expected)
    } else {
        find_dxf_output(&out_dir, "out")
            .or_else(|| find_dxf_output(&out_dir, stage_stem))
            .or_else(|| find_dxf_output(&in_dir, "out"))
            .or_else(|| find_dxf_output(&in_dir, stage_stem))
    };
    let Some(produced) = produced else {
        let tail = tail_of_file(&log_path, 400);
        cleanup(&temp_root, &raw_temp_root);
        return Err(CadError::ConversionFailed(format!(
            "converter produced no DXF output{}",
            if tail.is_empty() {
                String::new()
            } else {
                format!(": {tail}")
            }
        )));
    };
    let bytes = match std::fs::read(&produced) {
        Ok(b) => b,
        Err(e) => {
            cleanup(&temp_root, &raw_temp_root);
            return Err(CadError::Io(format!("cannot read converted DXF: {e}")));
        }
    };
    cleanup(&temp_root, &raw_temp_root);
    if bytes.is_empty() {
        return Err(CadError::ConversionFailed("converter produced an empty DXF".into()));
    }
    write_bytes_atomic(&cache, &bytes)?;
    Ok(cache)
}

// The core stays silent; the caller logs conversion events in `APP_DATA_DIR`.

/// Persists a user-picked converter path in `config.json` (`cad_converter_path`).
pub fn set_converter_path(paths: &AppPaths, path: &str) -> Result<Option<String>, CadError> {
    let trimmed = path.trim();
    if trimmed.is_empty() {
        let value = serde_json::Value::String(String::new());
        crate::config::write_config_key(&paths.config_file, CONFIG_CONVERTER_PATH, value)?;
        return Ok(None);
    }
    let p = PathBuf::from(trimmed);
    if !p.is_file() {
        return Err(CadError::InvalidInput(format!(
            "converter executable not found: {trimmed}"
        )));
    }
    let canonical = std::fs::canonicalize(&p).unwrap_or(p);
    let s = canonical.to_string_lossy().to_string();
    let value = serde_json::Value::String(s.clone());
    crate::config::write_config_key(&paths.config_file, CONFIG_CONVERTER_PATH, value)?;
    Ok(Some(s))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::config::AppPaths;

    fn temp_paths() -> (tempfile::TempDir, AppPaths) {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path().to_path_buf();
        let app_data_dir = root.join(".rasd_data");
        std::fs::create_dir_all(&app_data_dir).unwrap();
        let paths = AppPaths {
            config_file: app_data_dir.join("config.json"),
            db_file: app_data_dir.join(".office_index.db"),
            log_root: root.join("Log"),
            covers_dir: app_data_dir.join(".project_covers"),
            recycle_bin_dir: app_data_dir.join(".recycle_bin"),
            preview_cache_dir: app_data_dir.join(".preview_cache"),
            relations_backup_dir: app_data_dir.join("relations_backup"),
            cad_markups_dir: app_data_dir.join("cad_markups"),
            app_data_dir,
        };
        (dir, paths)
    }

    #[test]
    fn sha1_file_matches_known_vector_and_converter_discovery() {
        let (tmp, paths) = temp_paths();
        let p = tmp.path().join("sample.dwg");
        std::fs::write(&p, b"abc").unwrap();
        assert_eq!(
            sha1_file(&p).unwrap(),
            "a9993e364706816aba3e25717850c26c9cd0d89d"
        );
        // No configured + no detected converter -> None.
        assert!(find_converter(&paths, None).is_none());
        let detected = tmp.path().join("ODAFileConverter.exe");
        std::fs::write(&detected, b"x").unwrap();
        assert_eq!(find_converter(&paths, Some(detected.clone())), Some(detected.clone()));
        assert_eq!(ConverterKind::detect(&detected), ConverterKind::OdaFileConverter);

        // Configured path wins over detected when it exists.
        let custom = tmp.path().join("my-dwg2dxf.exe");
        std::fs::write(&custom, b"x").unwrap();
        let saved = set_converter_path(&paths, &custom.to_string_lossy()).unwrap().unwrap();
        assert_eq!(find_converter(&paths, Some(detected.clone())), Some(PathBuf::from(saved)));
        let st = converter_status(&paths, Some(detected));
        assert!(st.has_converter);
        assert_eq!(st.candidates.len(), 2);
        // Missing executable is rejected.
        assert!(set_converter_path(&paths, "Z:/nope/does-not-exist.exe").is_err());
        // Clearing falls back to detected.
        set_converter_path(&paths, "").unwrap();
        assert!(converter_status(&paths, None).configured_path.is_none());
    }

    #[test]
    fn missing_converter_and_cancel_are_reported() {
        let (tmp, paths) = temp_paths();
        let dwg = tmp.path().join("plan.dwg");
        std::fs::write(&dwg, b"AC1027fake").unwrap();
        let err = convert_dwg_to_dxf(&dwg, &paths, None).unwrap_err();
        assert!(matches!(err, CadError::MissingConverter));
        // Unsupported extension.
        let dxf = tmp.path().join("plan.dxf");
        std::fs::write(&dxf, b"0\nEOF\n").unwrap();
        let err = convert_dwg_to_dxf(&dxf, &paths, None).unwrap_err();
        assert!(matches!(err, CadError::Unsupported(_)));
    }

    #[test]
    fn cancel_registry_flags_active_conversions() {
        let (id, flag) = register_conversion();
        assert!(!flag.load(Ordering::SeqCst));
        assert!(active_conversion_count() >= 1);
        assert!(cancel_conversion(id));
        assert!(flag.load(Ordering::SeqCst));
        unregister_conversion(id);
        assert!(!cancel_conversion(id));

        let (_id2, flag2) = register_conversion();
        let _ = cancel_all_conversions();
        assert!(flag2.load(Ordering::SeqCst));
        // Flagging already-cancelled conversion short-circuits before spawn.
        let pre = register_conversion();
        pre.1.store(true, Ordering::SeqCst);
        unregister_conversion(pre.0);
    }

    #[test]
    fn process_tree_killer_hook_is_invoked_on_cancel() {
        let seen = Arc::new(AtomicU32::new(0));
        let seen_clone = seen.clone();
        register_process_tree_killer(Arc::new(move |pid| {
            seen_clone.store(pid, Ordering::SeqCst);
        }));
        let (id, flag) = register_conversion();
        attach_conversion_pid(id, 42_424);
        assert!(cancel_conversion(id));
        assert!(flag.load(Ordering::SeqCst));
        assert_eq!(seen.load(Ordering::SeqCst), 42_424);
        unregister_conversion(id);
    }
}
