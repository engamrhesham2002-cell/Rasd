//! Phase 7 — GitHub release auto-updater core: release parsing, version
//! comparison, release-note formatting, SHA-256 verified installer download,
//! pending-update bookkeeping and Windows batch helper generation.
//!
//! 100% OS-agnostic: process spawning lives in the Tauri shell.

use crate::config::write_json_atomic;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::collections::{BTreeMap, HashSet};
use std::fs::File;
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Duration;

pub const GITHUB_LATEST_RELEASE_API: &str =
    "https://api.github.com/repos/engamrhesham2002-cell/Rasd/releases/latest";
pub const GITHUB_RELEASE_DOWNLOAD_PREFIX: &str =
    "https://github.com/engamrhesham2002-cell/Rasd/releases/download/";
pub const SHA256SUMS_FILENAME: &str = "SHA256SUMS.txt";
pub const MAX_INSTALLER_BYTES: u64 = 350 * 1024 * 1024;
pub const MAX_SHA256SUMS_BYTES: u64 = 1024 * 1024;
pub const UPDATES_DIRNAME: &str = "updates";
pub const PENDING_FILENAME: &str = "pending.json";
pub const UPDATE_BAT_FILENAME: &str = "run_update.bat";
pub const UPDATE_FAILURE_FILENAME: &str = "update_failure.txt";
pub const UPDATE_SNOOZE_SECS: i64 = 24 * 60 * 60;

/// Excluded filename substrings (case-insensitive) that are NEVER auto-update installer candidates.
const EXCLUDED_ASSET_TOKENS: [&str; 5] = ["portable", "zip", "msi", "blockmap", "sha256"];

/// Chosen Windows installer asset of a release.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ReleaseAssetInfo {
    pub name: String,
    pub size: u64,
    pub url: String,
    pub digest: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ReleaseInfo {
    pub tag: String,
    pub version: String,
    pub name: String,
    pub body: String,
    pub notes: String,
    pub html_url: String,
    pub published_at: String,
    pub asset: Option<ReleaseAssetInfo>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct PendingUpdate {
    pub installer: String,
    pub mode: String,
    pub tag: String,
    pub target_dir: String,
    pub exe_path: String,
    pub queued_at: String,
    pub sha256: String,
    pub size: u64,
}

#[derive(Debug, Clone)]
pub struct DownloadedInstaller {
    pub path: PathBuf,
    pub sha256: String,
    pub size: u64,
}

// ---------------------------------------------------------------------------
// Version helpers
// ---------------------------------------------------------------------------

/// Extracts the first dotted numeric version from arbitrary text (e.g. `v0.47.0`).
pub fn parse_version_parts(input: &str) -> Option<Vec<u64>> {
    let bytes = input.as_bytes();
    let mut i = bytes.iter().position(|b| b.is_ascii_digit())?;
    let mut parts = Vec::new();
    while parts.len() < 4 && i < bytes.len() {
        let start = i;
        while i < bytes.len() && bytes[i].is_ascii_digit() {
            i += 1;
        }
        let text = std::str::from_utf8(&bytes[start..i]).ok()?;
        parts.push(text.parse::<u64>().ok()?);
        if i < bytes.len() && bytes[i] == b'.' && i + 1 < bytes.len() && bytes[i + 1].is_ascii_digit() {
            i += 1;
            continue;
        }
        break;
    }
    if parts.is_empty() {
        None
    } else {
        Some(parts)
    }
}

/// Compares two version strings numerically (`-1`, `0`, `1`).
pub fn compare_versions(a: &str, b: &str) -> i32 {
    let pa = parse_version_parts(a).unwrap_or_default();
    let pb = parse_version_parts(b).unwrap_or_default();
    let len = pa.len().max(pb.len());
    for idx in 0..len {
        let x = pa.get(idx).copied().unwrap_or(0);
        let y = pb.get(idx).copied().unwrap_or(0);
        if x > y {
            return 1;
        }
        if x < y {
            return -1;
        }
    }
    0
}

/// Normalizes a semver tag (`v0.47.0` / `V0.47.0` / `0.47.0`) into dotted numeric form (`0.47.0`).
pub fn normalize_version_tag(tag: &str) -> Option<String> {
    let trimmed = tag.trim();
    let stripped = trimmed
        .strip_prefix('v')
        .or_else(|| trimmed.strip_prefix('V'))
        .unwrap_or(trimmed);
    let parts = parse_version_parts(stripped)?;
    Some(
        parts
            .iter()
            .map(|n| n.to_string())
            .collect::<Vec<_>>()
            .join("."),
    )
}

pub fn is_newer_version(remote: &str, current: &str) -> bool {
    compare_versions(remote, current) > 0
}

/// Returns true if `s` is strictly 64 hexadecimal characters.
fn valid_hex_sha256(s: &str) -> Option<String> {
    let hex_part = s.trim();
    if hex_part.len() != 64 || !hex_part.chars().all(|c| c.is_ascii_hexdigit()) {
        return None;
    }
    Some(hex_part.to_ascii_lowercase())
}

/// Validates a GitHub asset digest of the form `sha256:<64 hex>` and returns lowercase hex.
pub fn valid_sha256_digest(raw: Option<&str>) -> Option<String> {
    let text = raw?.trim();
    let (algo, hex_part) = text.split_once(':')?;
    if !algo.eq_ignore_ascii_case("sha256") {
        return None;
    }
    valid_hex_sha256(hex_part)
}

/// Parses a standard `SHA256SUMS.txt` manifest into a map of `lowercased_filename -> lowercase_sha256_hex`.
///
/// Supports `hash  filename`, `hash *filename`, and `hash filename`, ignores blank/comment
/// lines, strips UTF-8 BOM and leading `./` or `.\`, and drops any filename that appears
/// with conflicting hashes.
pub fn parse_sha256sums(content: &str) -> BTreeMap<String, String> {
    let cleaned = content.strip_prefix('\u{FEFF}').unwrap_or(content);
    let mut map: BTreeMap<String, String> = BTreeMap::new();
    let mut conflicted: HashSet<String> = HashSet::new();

    for raw_line in cleaned.lines() {
        let line = raw_line.trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        // Split the leading hash token from the filename portion at the first whitespace.
        let Some(ws_pos) = line.find(|c: char| c.is_ascii_whitespace()) else {
            continue;
        };
        let Some(hash) = valid_hex_sha256(&line[..ws_pos]) else {
            continue;
        };
        let rest = line[ws_pos..].trim_start();
        let rest = rest.strip_prefix('*').unwrap_or(rest).trim();
        let rest = rest
            .strip_prefix("./")
            .or_else(|| rest.strip_prefix(".\\"))
            .unwrap_or(rest);
        if rest.is_empty() || rest.contains("..") {
            continue;
        }
        // Use basename if path-qualified, matching GitHub release asset filenames cleanly.
        let file_name = rest
            .rsplit(['/', '\\'])
            .next()
            .unwrap_or(rest)
            .trim();
        if file_name.is_empty() {
            continue;
        }
        let key = file_name.to_ascii_lowercase();
        if conflicted.contains(&key) {
            continue;
        }
        if let Some(existing) = map.get(&key) {
            if existing != &hash {
                map.remove(&key);
                conflicted.insert(key);
            }
        } else {
            map.insert(key, hash);
        }
    }
    map
}

/// Looks up the expected lowercase 64-hex SHA-256 for `filename` (case-insensitive)
/// inside a `SHA256SUMS.txt` payload.
pub fn lookup_sha256sum(content: &str, filename: &str) -> Option<String> {
    let key = filename.trim().to_ascii_lowercase();
    if key.is_empty() {
        return None;
    }
    parse_sha256sums(content).remove(&key)
}

/// Returns deterministic selection priority for a Windows auto-update installer asset:
/// - `Some(2)`: exact match `RasdSetup.exe` (case-insensitive)
/// - `Some(1)`: ends with `Setup.exe` or `-setup.exe` (case-insensitive)
/// - `None`: excluded (`portable`, `zip`, `msi`, `blockmap`, `sha256`, or non-installer `.exe`)
pub fn installer_asset_priority(name: &str) -> Option<u8> {
    let lower = name.trim().to_ascii_lowercase();
    if lower.is_empty() || !lower.ends_with(".exe") {
        return None;
    }
    if EXCLUDED_ASSET_TOKENS.iter().any(|tok| lower.contains(tok)) {
        return None;
    }
    if lower == "rasdsetup.exe" {
        Some(2)
    } else if lower.ends_with("setup.exe") || lower.ends_with("-setup.exe") {
        Some(1)
    } else {
        None
    }
}

fn valid_release_download_url(url: &str, tag: &str) -> bool {
    let expected_prefix = format!("{GITHUB_RELEASE_DOWNLOAD_PREFIX}{tag}/");
    url.starts_with(&expected_prefix)
        && !url.chars().any(|c| c.is_whitespace() || c.is_control())
}

/// Locates the `SHA256SUMS.txt` asset download URL for `tag`, if present and valid.
pub fn find_checksums_asset_url(assets: &[Value], tag: &str) -> Option<String> {
    for asset in assets {
        let name = asset.get("name").and_then(|v| v.as_str()).unwrap_or("").trim();
        if !name.eq_ignore_ascii_case(SHA256SUMS_FILENAME) {
            continue;
        }
        let url = asset
            .get("browser_download_url")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .trim();
        let size = asset.get("size").and_then(|v| v.as_u64()).unwrap_or(0);
        if size > 0 && size <= MAX_SHA256SUMS_BYTES && valid_release_download_url(url, tag) {
            return Some(url.to_string());
        }
    }
    None
}

fn sanitize_file_name(raw: &str) -> String {
    let mut out = String::new();
    for ch in raw.chars() {
        if ch.is_ascii_alphanumeric() || matches!(ch, '.' | '-' | '_' | ' ') {
            out.push(ch);
        } else if !ch.is_control() {
            out.push('_');
        }
    }
    let trimmed = out.trim().trim_matches('.').to_string();
    if trimmed.is_empty() {
        "RasdSetup.exe".to_string()
    } else if !trimmed.to_ascii_lowercase().ends_with(".exe") {
        format!("{trimmed}.exe")
    } else {
        trimmed
    }
}

fn asset_candidate(
    asset: &Value,
    tag: &str,
    checksums: Option<&BTreeMap<String, String>>,
) -> Result<Option<(u8, ReleaseAssetInfo)>, String> {
    let name = asset.get("name").and_then(|v| v.as_str()).unwrap_or("").trim();
    let Some(priority) = installer_asset_priority(name) else {
        return Ok(None);
    };
    let url = asset
        .get("browser_download_url")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .trim();
    if !valid_release_download_url(url, tag) {
        return Ok(None);
    }
    let size = asset.get("size").and_then(|v| v.as_u64()).unwrap_or(0);
    if size == 0 || size > MAX_INSTALLER_BYTES {
        return Ok(None);
    }

    let manifest_hex = checksums.and_then(|m| m.get(&name.to_ascii_lowercase()).cloned());
    let github_hex = valid_sha256_digest(asset.get("digest").and_then(|v| v.as_str()));

    let resolved_hex = match (manifest_hex, github_hex) {
        (Some(from_sums), Some(from_gh)) => {
            if from_sums != from_gh {
                return Err(format!(
                    "تعارض في بصمة SHA-256 لملف {name} بين SHA256SUMS.txt وبيانات GitHub."
                ));
            }
            from_sums
        }
        (Some(from_sums), None) => from_sums,
        (None, Some(from_gh)) => from_gh,
        (None, None) => return Ok(None),
    };

    Ok(Some((
        priority,
        ReleaseAssetInfo {
            name: name.to_string(),
            size,
            url: url.to_string(),
            digest: format!("sha256:{resolved_hex}"),
        },
    )))
}

fn select_release_asset(
    assets: &[Value],
    tag: &str,
    sha256sums_text: Option<&str>,
) -> Result<Option<ReleaseAssetInfo>, String> {
    let checksums = sha256sums_text.map(parse_sha256sums);
    let mut best: Option<(u8, ReleaseAssetInfo)> = None;
    for asset in assets {
        let Some((priority, candidate)) = asset_candidate(asset, tag, checksums.as_ref())? else {
            continue;
        };
        let replace = match &best {
            None => true,
            Some((best_prio, best_asset)) => {
                priority > *best_prio
                    || (priority == *best_prio
                        && candidate.name.to_ascii_lowercase()
                            < best_asset.name.to_ascii_lowercase())
            }
        };
        if replace {
            best = Some((priority, candidate));
        }
    }
    Ok(best.map(|(_, asset)| asset))
}

/// Converts lightweight Markdown release notes into readable plain text.
pub fn format_release_notes(body: &str) -> String {
    let mut lines: Vec<String> = Vec::new();
    let mut in_code = false;
    for raw in body.replace("\r\n", "\n").replace('\r', "\n").split('\n') {
        let trimmed = raw.trim();
        if trimmed.starts_with("```") {
            in_code = !in_code;
            continue;
        }
        let mut line = if in_code {
            raw.trim_end().to_string()
        } else {
            let mut s = trimmed.to_string();
            if let Some(rest) = s.strip_prefix('#') {
                s = rest.trim_start_matches('#').trim().to_string();
            } else if let Some(rest) = s.strip_prefix('>') {
                s = rest.trim().to_string();
            } else if let Some(rest) = s.strip_prefix("- ").or_else(|| s.strip_prefix("* ")).or_else(|| s.strip_prefix("+ ")) {
                s = format!("• {}", rest.trim());
            }
            s
        };
        // Markdown links `[text](url)` → `text (url)`.
        line = replace_markdown_links(&line);
        if !in_code {
            line = line
                .replace("**", "")
                .replace("__", "")
                .replace('`', "");
        }
        lines.push(line.trim_end().to_string());
    }
    // Collapse runs of blank lines and trim leading/trailing blanks.
    let mut out: Vec<String> = Vec::new();
    for line in lines {
        if line.trim().is_empty() {
            if out.last().map(|l| l.trim().is_empty()).unwrap_or(true) {
                continue;
            }
            out.push(String::new());
        } else {
            out.push(line);
        }
    }
    while out.first().map(|l| l.trim().is_empty()).unwrap_or(false) {
        out.remove(0);
    }
    while out.last().map(|l| l.trim().is_empty()).unwrap_or(false) {
        out.pop();
    }
    out.join("\n")
}

fn replace_markdown_links(input: &str) -> String {
    let mut out = String::with_capacity(input.len());
    let mut rest = input;
    while let Some(open) = rest.find('[') {
        out.push_str(&rest[..open]);
        let after_open = &rest[open + 1..];
        let Some(close) = after_open.find(']') else {
            out.push_str(&rest[open..]);
            return out;
        };
        let text = &after_open[..close];
        let after_close = &after_open[close + 1..];
        if let Some(stripped) = after_close.strip_prefix('(') {
            if let Some(end_paren) = stripped.find(')') {
                let url = &stripped[..end_paren];
                if url.starts_with("http://") || url.starts_with("https://") {
                    out.push_str(text);
                    out.push_str(" (");
                    out.push_str(url);
                    out.push(')');
                    rest = &stripped[end_paren + 1..];
                    continue;
                }
            }
        }
        out.push('[');
        out.push_str(text);
        out.push(']');
        rest = after_close;
    }
    out.push_str(rest);
    out
}

/// Parses the GitHub `releases/latest` JSON payload using GitHub asset digests.
/// Rejects drafts and prereleases.
pub fn parse_release(value: &Value) -> Result<ReleaseInfo, String> {
    parse_release_with_options(value, None, false)
}

/// Parses the GitHub `releases/latest` JSON payload with an optional `SHA256SUMS.txt`
/// manifest (matched case-insensitively by selected asset filename, falling back to
/// GitHub's asset `digest` field). Rejects drafts and prereleases.
pub fn parse_release_with_checksums(
    value: &Value,
    sha256sums_text: Option<&str>,
) -> Result<ReleaseInfo, String> {
    parse_release_with_options(value, sha256sums_text, false)
}

/// Full release parser with explicit `allow_prerelease` control and optional `SHA256SUMS.txt`.
pub fn parse_release_with_options(
    value: &Value,
    sha256sums_text: Option<&str>,
    allow_prerelease: bool,
) -> Result<ReleaseInfo, String> {
    if value.get("draft").and_then(|v| v.as_bool()).unwrap_or(false) {
        return Err("أرجع GitHub إصداراً مسودةً (draft) بدلاً من إصدار منشور.".into());
    }
    if !allow_prerelease
        && value
            .get("prerelease")
            .and_then(|v| v.as_bool())
            .unwrap_or(false)
    {
        return Err("أرجع GitHub إصداراً تجريبياً (prerelease) بدلاً من إصدار مستقر.".into());
    }
    let tag = value
        .get("tag_name")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .trim()
        .to_string();
    if tag.is_empty() {
        return Err("اسم وسم الإصدار (tag_name) مفقود أو غير صالح.".into());
    }
    let version = normalize_version_tag(&tag)
        .ok_or_else(|| "رقم إصدار الإصدار (tag) مفقود أو غير صالح.".to_string())?;
    let raw_name = value.get("name").and_then(|v| v.as_str()).unwrap_or("").trim();
    let name = if raw_name.is_empty() {
        tag.clone()
    } else {
        raw_name.to_string()
    };
    let body = value
        .get("body")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .to_string();
    let html_url = value
        .get("html_url")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .to_string();
    let published_at = value
        .get("published_at")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .to_string();
    let assets = value
        .get("assets")
        .and_then(|v| v.as_array())
        .cloned()
        .unwrap_or_default();
    let asset = select_release_asset(&assets, &tag, sha256sums_text)?;
    Ok(ReleaseInfo {
        tag,
        version,
        name,
        notes: format_release_notes(&body),
        body,
        html_url,
        published_at,
        asset,
    })
}

fn fetch_checksums_text(agent: &ureq::Agent, url: &str) -> Option<String> {
    let response = agent
        .get(url)
        .set("User-Agent", "Rasd-Desktop-Updater")
        .set("Accept", "text/plain, */*;q=0.5")
        .call()
        .ok()?;
    let mut text = String::new();
    response
        .into_reader()
        .take(MAX_SHA256SUMS_BYTES)
        .read_to_string(&mut text)
        .ok()?;
    if text.trim().is_empty() {
        None
    } else {
        Some(text)
    }
}

/// Fetches the latest published GitHub release, also loading `SHA256SUMS.txt` when
/// published alongside the release assets.
pub fn fetch_latest_release() -> Result<ReleaseInfo, String> {
    let agent = ureq::AgentBuilder::new()
        .timeout_connect(Duration::from_secs(10))
        .timeout_read(Duration::from_secs(20))
        .timeout(Duration::from_secs(25))
        .build();
    let response = agent
        .get(GITHUB_LATEST_RELEASE_API)
        .set("Accept", "application/vnd.github+json")
        .set("User-Agent", "Rasd-Desktop-Updater")
        .set("X-GitHub-Api-Version", "2022-11-28")
        .call()
        .map_err(|e| crate::quest::describe_ureq_error(e, "تعذر الاتصال بـ GitHub"))?;
    let mut body = String::new();
    response
        .into_reader()
        .take(2_000_000)
        .read_to_string(&mut body)
        .map_err(|e| format!("تعذر قراءة رد GitHub: {e}"))?;
    let value: Value = serde_json::from_str(&body)
        .map_err(|e| format!("رد GitHub ليس JSON صالحاً: {e}"))?;

    let sha256sums = value
        .get("tag_name")
        .and_then(|v| v.as_str())
        .map(str::trim)
        .filter(|t| !t.is_empty())
        .and_then(|tag| {
            let assets = value.get("assets")?.as_array()?;
            let url = find_checksums_asset_url(assets, tag)?;
            fetch_checksums_text(&agent, &url)
        });
    parse_release_with_checksums(&value, sha256sums.as_deref())
}

// ---------------------------------------------------------------------------
// Download + SHA-256 validation
// ---------------------------------------------------------------------------

/// Streams bytes from `reader` into `<dest_dir>/<name>.part.<pid>`, checks exact
/// byte size and SHA-256 digest, then atomically renames into `<dest_dir>/<name>`.
/// Cleans up the `.part` file on any error or cancellation.
pub fn download_installer_from_reader(
    asset: &ReleaseAssetInfo,
    reader: &mut dyn Read,
    dest_dir: &Path,
    cancel: &AtomicBool,
    on_progress: &mut dyn FnMut(u64, u64),
) -> Result<DownloadedInstaller, String> {
    let expected_hex = valid_sha256_digest(Some(&asset.digest))
        .ok_or_else(|| "بصمة SHA-256 لملف التثبيت غير صالحة.".to_string())?;
    if installer_asset_priority(&asset.name).is_none() {
        return Err(format!(
            "الملف المختار ({}) ليس ملف تثبيت Windows صالحاً للتحديث التلقائي.",
            asset.name
        ));
    }
    if asset.size == 0 || asset.size > MAX_INSTALLER_BYTES {
        return Err("حجم ملف التثبيت يتجاوز الحد المسموح (350MB).".into());
    }
    std::fs::create_dir_all(dest_dir).map_err(|e| format!("تعذر تجهيز مجلد التنزيل: {e}"))?;
    let file_name = sanitize_file_name(&asset.name);
    let final_path = dest_dir.join(&file_name);
    let part_path = dest_dir.join(format!("{file_name}.part.{}", std::process::id()));
    let _ = std::fs::remove_file(&part_path);

    let result = (|| -> Result<DownloadedInstaller, String> {
        let mut file =
            File::create(&part_path).map_err(|e| format!("تعذر إنشاء ملف التنزيل: {e}"))?;
        let mut hasher = Sha256::new();
        let mut total: u64 = 0;
        let mut buf = [0u8; 64 * 1024];
        on_progress(0, asset.size);
        loop {
            if cancel.load(Ordering::SeqCst) {
                return Err("تم إلغاء تنزيل التحديث.".into());
            }
            let read = reader
                .read(&mut buf)
                .map_err(|e| format!("انقطع تنزيل التحديث: {e}"))?;
            if read == 0 {
                break;
            }
            total = total.saturating_add(read as u64);
            if total > asset.size || total > MAX_INSTALLER_BYTES {
                return Err("حجم التنزيل أكبر من الحجم المعلن؛ تم إيقاف التنزيل.".into());
            }
            hasher.update(&buf[..read]);
            file.write_all(&buf[..read])
                .map_err(|e| format!("تعذر كتابة ملف التحديث: {e}"))?;
            on_progress(total, asset.size);
        }
        file.flush().map_err(|e| format!("تعذر حفظ ملف التحديث: {e}"))?;
        drop(file);
        if total != asset.size {
            return Err(format!(
                "حجم الملف المنزّل ({total} بايت) لا يطابق الحجم المعلن ({} بايت).",
                asset.size
            ));
        }
        let computed = hex::encode(hasher.finalize());
        if computed != expected_hex {
            return Err(format!(
                "فشل التحقق من بصمة SHA-256 لملف {} (المتوقع {}… والمحسوب {}…). تم حذف الملف المؤقت حفاظاً على الأمان.",
                asset.name,
                &expected_hex[..12],
                &computed[..12]
            ));
        }
        if let Err(err) = std::fs::rename(&part_path, &final_path) {
            if final_path.exists() {
                let _ = std::fs::remove_file(&final_path);
                std::fs::rename(&part_path, &final_path)
                    .map_err(|e| format!("تعذر حفظ ملف التحديث النهائي: {e}"))?;
            } else {
                return Err(format!("تعذر حفظ ملف التحديث النهائي: {err}"));
            }
        }
        Ok(DownloadedInstaller {
            path: final_path.clone(),
            sha256: computed,
            size: total,
        })
    })();

    if result.is_err() {
        let _ = std::fs::remove_file(&part_path);
    }
    result
}

/// Streams the release installer to `<dest_dir>/<name>.part.<pid>`, checks size and
/// SHA-256 digest, then atomically renames it to `<dest_dir>/<name>`.
pub fn download_installer(
    release: &ReleaseInfo,
    dest_dir: &Path,
    cancel: &AtomicBool,
    on_progress: &mut dyn FnMut(u64, u64),
) -> Result<DownloadedInstaller, String> {
    let asset = release
        .asset
        .as_ref()
        .ok_or_else(|| "لا يوجد ملف تثبيت Windows (.exe) موثّق SHA-256 في هذا الإصدار.".to_string())?;
    let _expected_hex = valid_sha256_digest(Some(&asset.digest))
        .ok_or_else(|| "بصمة SHA-256 لملف التثبيت غير صالحة.".to_string())?;
    if installer_asset_priority(&asset.name).is_none() {
        return Err(format!(
            "الملف المختار ({}) ليس ملف تثبيت Windows صالحاً للتحديث التلقائي.",
            asset.name
        ));
    }
    if !valid_release_download_url(&asset.url, &release.tag)
        || !asset.url.to_ascii_lowercase().ends_with(".exe")
    {
        return Err("رابط تنزيل ملف التثبيت غير موثوق.".into());
    }
    if asset.size == 0 || asset.size > MAX_INSTALLER_BYTES {
        return Err("حجم ملف التثبيت يتجاوز الحد المسموح (350MB).".into());
    }
    let agent = ureq::AgentBuilder::new()
        .timeout_connect(Duration::from_secs(20))
        .timeout_read(Duration::from_secs(60))
        .build();
    let response = agent
        .get(&asset.url)
        .set("User-Agent", "Rasd-Desktop-Updater")
        .set("Accept", "application/octet-stream")
        .call()
        .map_err(|e| crate::quest::describe_ureq_error(e, "تعذر تنزيل التحديث"))?;
    let mut reader = response.into_reader();
    download_installer_from_reader(asset, &mut reader, dest_dir, cancel, on_progress)
}

// ---------------------------------------------------------------------------
// Pending update + batch helper
// ---------------------------------------------------------------------------

pub fn updates_dir(app_data_dir: &Path) -> PathBuf {
    app_data_dir.join(UPDATES_DIRNAME)
}

pub fn downloads_dir(app_data_dir: &Path) -> PathBuf {
    updates_dir(app_data_dir).join("downloads")
}

pub fn pending_path(app_data_dir: &Path) -> PathBuf {
    updates_dir(app_data_dir).join(PENDING_FILENAME)
}

pub fn update_bat_path(app_data_dir: &Path) -> PathBuf {
    updates_dir(app_data_dir).join(UPDATE_BAT_FILENAME)
}

pub fn failure_path(app_data_dir: &Path) -> PathBuf {
    updates_dir(app_data_dir).join(UPDATE_FAILURE_FILENAME)
}

pub fn write_update_failure(app_data_dir: &Path, message: &str) {
    let payload = format!(
        "{message}\n{}",
        chrono::Local::now().format("%Y-%m-%d %H:%M:%S")
    );
    let _ = crate::config::write_bytes_atomic(&failure_path(app_data_dir), payload.as_bytes());
}

pub fn load_pending(app_data_dir: &Path) -> Option<PendingUpdate> {
    let text = std::fs::read_to_string(pending_path(app_data_dir)).ok()?;
    serde_json::from_str::<PendingUpdate>(&text).ok()
}

pub fn save_pending(app_data_dir: &Path, pending: &PendingUpdate) -> Result<(), String> {
    let value = serde_json::to_value(pending).map_err(|e| e.to_string())?;
    write_json_atomic(&pending_path(app_data_dir), &value).map_err(|e| {
        let msg = format!("تعذر حفظ بيانات التحديث المجدول: {e}");
        write_update_failure(app_data_dir, &msg);
        msg
    })
}

pub fn clear_pending(app_data_dir: &Path) {
    let _ = std::fs::remove_file(pending_path(app_data_dir));
}

/// Queues a downloaded installer for immediate or next-launch installation.
#[allow(clippy::too_many_arguments)]
pub fn queue_pending_update(
    app_data_dir: &Path,
    installer: &Path,
    mode: &str,
    tag: &str,
    target_dir: &Path,
    exe_path: &Path,
    sha256: &str,
    size: u64,
) -> Result<PendingUpdate, String> {
    if !installer.is_file() {
        return Err("ملف التثبيت المنزّل غير موجود.".into());
    }
    std::fs::create_dir_all(updates_dir(app_data_dir))
        .map_err(|e| format!("تعذر تجهيز مجلد التحديثات: {e}"))?;
    let pending = PendingUpdate {
        installer: installer.to_string_lossy().to_string(),
        mode: if mode.trim().is_empty() {
            "next_launch".to_string()
        } else {
            mode.trim().to_string()
        },
        tag: tag.trim().to_string(),
        target_dir: target_dir.to_string_lossy().to_string(),
        exe_path: exe_path.to_string_lossy().to_string(),
        queued_at: chrono::Local::now().format("%Y-%m-%d %H:%M:%S").to_string(),
        sha256: sha256.trim().to_ascii_lowercase(),
        size,
    };
    save_pending(app_data_dir, &pending)?;
    Ok(pending)
}

fn bat_safe(value: &str) -> String {
    value
        .replace(['\r', '\n', '"'], "")
        .replace('%', "%%")
}

/// Builds the self-contained `run_update.bat` script (waits for the current
/// PID to exit, executes the NSIS installer silently with `/S`, checks for
/// non-zero exit code with fallback, and relaunches Rasd after upgrade).
pub fn build_update_bat(pending: &PendingUpdate, app_data_dir: &Path, pid: u32, relaunch: bool) -> String {
    let installer = bat_safe(&pending.installer);
    let pending_file = bat_safe(&pending_path(app_data_dir).to_string_lossy());
    let failure_file = bat_safe(&failure_path(app_data_dir).to_string_lossy());
    let exe = bat_safe(&pending.exe_path);
    let relaunch_line = if relaunch && !exe.trim().is_empty() {
        format!("start \"\" \"{exe}\"\r\n")
    } else {
        String::new()
    };
    format!(
        "@echo off\r\nchcp 65001 >nul\r\nsetlocal\r\nset \"PID={pid}\"\r\nset \"INSTALLER={installer}\"\r\nset \"PENDING={pending_file}\"\r\nset \"FAILURE={failure_file}\"\r\n\r\n:waitloop\r\ntasklist /FI \"PID eq %PID%\" 2>NUL | find /I \"%PID%\" >NUL\r\nif \"%ERRORLEVEL%\"==\"0\" (\r\n    timeout /t 1 /nobreak >NUL\r\n    goto waitloop\r\n)\r\n\r\ndel /f /q \"%PENDING%\" 2>NUL\r\nstart \"\" /wait \"%INSTALLER%\" /S\r\nset \"INSTALL_RC=%ERRORLEVEL%\"\r\nif not \"%INSTALL_RC%\"==\"0\" (\r\n    echo Update failed with code %INSTALL_RC% > \"%FAILURE%\"\r\n    start \"\" \"%INSTALLER%\"\r\n    endlocal\r\n    exit /b %INSTALL_RC%\r\n)\r\n{relaunch_line}endlocal\r\n"
    )
}

/// Writes `run_update.bat` for `pending` and returns its path.
pub fn write_update_bat(
    app_data_dir: &Path,
    pending: &PendingUpdate,
    pid: u32,
    relaunch: bool,
) -> Result<PathBuf, String> {
    std::fs::create_dir_all(updates_dir(app_data_dir))
        .map_err(|e| format!("تعذر تجهيز مجلد التحديثات: {e}"))?;
    let bat = build_update_bat(pending, app_data_dir, pid, relaunch);
    let path = update_bat_path(app_data_dir);
    crate::config::write_bytes_atomic(&path, bat.as_bytes())
        .map_err(|e| format!("تعذر كتابة سكربت التحديث: {e}"))?;
    Ok(path)
}

/// Decides whether a pending update should still be applied for `current_version`.
pub fn pending_is_applicable(pending: &PendingUpdate, current_version: &str) -> bool {
    let installer = Path::new(&pending.installer);
    if !installer.is_file() {
        return false;
    }
    let current_norm = current_version.trim();
    if !pending.tag.trim().is_empty() {
        // Reject malformed tags and anything not strictly newer than current.
        if parse_version_parts(&pending.tag).is_none() {
            return false;
        }
        if compare_versions(&pending.tag, current_norm) <= 0 {
            return false;
        }
    }
    true
}

/// Startup helper: returns `Some(pending)` when a queued update should run now.
/// Stale/invalid pending files are cleaned up silently.
pub fn prepare_pending_update(
    app_data_dir: &Path,
    current_version: &str,
    pid: u32,
    relaunch: bool,
) -> Result<Option<PendingUpdate>, String> {
    let Some(pending) = load_pending(app_data_dir) else {
        return Ok(None);
    };
    if !pending_is_applicable(&pending, current_version) {
        clear_pending(app_data_dir);
        return Ok(None);
    }
    match write_update_bat(app_data_dir, &pending, pid, relaunch) {
        Ok(_) => Ok(Some(pending)),
        Err(err) => {
            write_update_failure(app_data_dir, &format!("تعذر تجهيز مساعد التحديث: {err}"));
            Err(err)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::AtomicBool;

    fn temp_dir(tag: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "rasd_updater_test_{}_{}_{}",
            tag,
            std::process::id(),
            rand::random::<u32>()
        ));
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn version_parsing_and_comparison() {
        assert_eq!(parse_version_parts("v0.46.5"), Some(vec![0, 46, 5]));
        assert_eq!(parse_version_parts("release-1.2.3-beta"), Some(vec![1, 2, 3]));
        assert_eq!(parse_version_parts("nope"), None);
        assert_eq!(compare_versions("0.47.0", "0.46.5"), 1);
        assert_eq!(compare_versions("v0.46.5", "0.46.5"), 0);
        assert_eq!(compare_versions("0.46.4", "0.46.5"), -1);
        assert_eq!(compare_versions("1.0", "1.0.0"), 0);
        assert!(is_newer_version("v0.47.0", "v0.46.5"));
        assert!(!is_newer_version("v0.46.5", "v0.46.5"));
    }

    #[test]
    fn digest_validation_is_strict() {
        let ok = format!("sha256:{}", "A".repeat(64));
        assert_eq!(valid_sha256_digest(Some(&ok)), Some("a".repeat(64)));
        assert!(valid_sha256_digest(Some(&"a".repeat(64))).is_none());
        assert!(valid_sha256_digest(Some(&format!("sha256:{}", "g".repeat(64)))).is_none());
        assert!(valid_sha256_digest(Some(&format!("sha512:{}", "a".repeat(64)))).is_none());
        assert!(valid_sha256_digest(Some(&format!("sha256:{}", "a".repeat(63)))).is_none());
        assert!(valid_sha256_digest(None).is_none());
    }

    fn release_json(assets: Value) -> Value {
        serde_json::json!({
            "tag_name": "v0.47.0",
            "name": "Rasd v0.47.0",
            "body": "# الجديد\n- **مهام اليوم** مع HUD\n- إصلاح [الرابط](https://example.com/x)\n\n\n---",
            "html_url": "https://github.com/engamrhesham2002-cell/Rasd/releases/tag/v0.47.0",
            "published_at": "2026-12-19T10:00:00Z",
            "draft": false,
            "prerelease": false,
            "assets": assets
        })
    }

    #[test]
    fn release_parsing_prefers_setup_exe_with_valid_digest() {
        let digest = format!("sha256:{}", "b".repeat(64));
        let json = release_json(serde_json::json!([
            {"name": "RasdSetup.exe", "size": 12_345_678u64,
             "browser_download_url": "https://github.com/engamrhesham2002-cell/Rasd/releases/download/v0.47.0/RasdSetup.exe",
             "digest": digest},
            {"name": "rasd-cli.exe", "size": 500,
             "browser_download_url": "https://github.com/engamrhesham2002-cell/Rasd/releases/download/v0.47.0/rasd-cli.exe",
             "digest": format!("sha256:{}", "c".repeat(64))},
            {"name": "RasdSetup.exe.sig", "size": 100,
             "browser_download_url": "https://github.com/engamrhesham2002-cell/Rasd/releases/download/v0.47.0/RasdSetup.exe.sig",
             "digest": digest},
            {"name": "evil.exe", "size": 100,
             "browser_download_url": "https://evil.example/Rasd/releases/download/v0.47.0/evil.exe",
             "digest": digest}
        ]));
        let release = parse_release(&json).unwrap();
        assert_eq!(release.tag, "v0.47.0");
        assert_eq!(release.version, "0.47.0");
        let asset = release.asset.expect("setup asset chosen");
        assert_eq!(asset.name, "RasdSetup.exe");
        assert_eq!(asset.digest, format!("sha256:{}", "b".repeat(64)));
        assert!(release.notes.contains("مهام اليوم"));
        assert!(release.notes.contains("• "));
        assert!(!release.notes.contains("**"));
        assert!(release.notes.contains("الرابط (https://example.com/x)"));
    }

    #[test]
    fn release_without_valid_digest_has_no_asset_and_rejects_drafts() {
        let json = release_json(serde_json::json!([
            {"name": "RasdSetup.exe", "size": 1000,
             "browser_download_url": "https://github.com/engamrhesham2002-cell/Rasd/releases/download/v0.47.0/RasdSetup.exe",
             "digest": "sha256:nothex"}
        ]));
        let release = parse_release(&json).unwrap();
        assert!(release.asset.is_none());

        let mut draft = release_json(serde_json::json!([]));
        draft["draft"] = Value::Bool(true);
        assert!(parse_release(&draft).is_err());
        let mut pre = release_json(serde_json::json!([]));
        pre["prerelease"] = Value::Bool(true);
        assert!(parse_release(&pre).is_err());
        let mut no_tag = release_json(serde_json::json!([]));
        no_tag["tag_name"] = Value::String("".into());
        assert!(parse_release(&no_tag).is_err());
    }

    #[test]
    fn download_rejects_missing_asset_or_bad_url_before_network() {
        let dir = temp_dir("reject");
        let mut release = parse_release(&release_json(serde_json::json!([]))).unwrap();
        release.asset = None;
        let cancel = AtomicBool::new(false);
        let err = download_installer(&release, &dir, &cancel, &mut |_, _| {}).unwrap_err();
        assert!(err.contains("SHA-256") || err.contains("exe"));
        // Invalid URL prefix / non-.exe are rejected even if asset struct is handcrafted.
        release.asset = Some(ReleaseAssetInfo {
            name: "evil.exe".into(),
            size: 10,
            url: "https://evil.example/evil.exe".into(),
            digest: format!("sha256:{}", "a".repeat(64)),
        });
        let err2 = download_installer(&release, &dir, &cancel, &mut |_, _| {}).unwrap_err();
        assert!(err2.contains("غير موثوق") || err2.contains("ليس ملف تثبيت"));
        // Even with a valid setup name, an untrusted download URL is rejected.
        release.asset = Some(ReleaseAssetInfo {
            name: "RasdSetup.exe".into(),
            size: 10,
            url: "https://evil.example/RasdSetup.exe".into(),
            digest: format!("sha256:{}", "a".repeat(64)),
        });
        let err3 = download_installer(&release, &dir, &cancel, &mut |_, _| {}).unwrap_err();
        assert!(err3.contains("غير موثوق"));
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn pending_queue_bat_and_applicability() {
        let dir = temp_dir("pending");
        let installer = dir.join("RasdSetup.exe");
        std::fs::write(&installer, b"MZ").unwrap();
        let pending = queue_pending_update(
            &dir,
            &installer,
            "next_launch",
            "v0.47.0",
            Path::new("C:/Rasd"),
            Path::new("C:/Rasd/Rasd.exe"),
            &"A".repeat(64),
            2,
        )
        .unwrap();
        assert_eq!(pending.mode, "next_launch");
        assert_eq!(pending.sha256, "a".repeat(64));
        assert!(pending_path(&dir).is_file());
        let loaded = load_pending(&dir).unwrap();
        assert_eq!(loaded, pending);
        assert!(pending_is_applicable(&pending, "v0.46.5"));
        assert!(!pending_is_applicable(&pending, "v0.47.0"));
        assert!(!pending_is_applicable(&pending, "v0.47.1"));

        let bat = build_update_bat(&pending, &dir, 4242, true);
        assert!(bat.contains("set \"PID=4242\""));
        assert!(bat.contains("tasklist"));
        assert!(bat.contains("start \"\" /wait \"%INSTALLER%\" /S"));
        assert!(bat.contains("INSTALL_RC"));
        assert!(bat.contains("if not \"%INSTALL_RC%\"==\"0\""));
        assert!(bat.contains("start \"\" \"C:/Rasd/Rasd.exe\""));
        assert!(bat.contains("del /f /q \"%PENDING%\""));

        let prep = prepare_pending_update(&dir, "v0.46.5", 4242, true).unwrap();
        assert!(prep.is_some());
        assert!(update_bat_path(&dir).is_file());
        // Newer current version cleans up stale pending.
        let prep2 = prepare_pending_update(&dir, "v0.47.0", 4242, true).unwrap();
        assert!(prep2.is_none());
        assert!(!pending_path(&dir).exists());
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn stale_pending_with_missing_installer_is_cleared() {
        let dir = temp_dir("stale");
        let installer = dir.join("missing.exe");
        let pending = PendingUpdate {
            installer: installer.to_string_lossy().to_string(),
            mode: "now".into(),
            tag: "v9.9.9".into(),
            target_dir: dir.to_string_lossy().to_string(),
            exe_path: "C:/x/Rasd.exe".into(),
            queued_at: "now".into(),
            sha256: "a".repeat(64),
            size: 1,
        };
        save_pending(&dir, &pending).unwrap();
        assert!(prepare_pending_update(&dir, "v0.46.5", 1, false).unwrap().is_none());
        assert!(!pending_path(&dir).exists());
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn notes_formatting_collapses_blanks() {
        let notes = format_release_notes("## Title\n\n\n\n* one\n* two\n> quote\n`code`");
        assert_eq!(notes, "Title\n\n• one\n• two\nquote\ncode");
        assert_eq!(format_release_notes(""), "");
    }

    #[test]
    fn sanitize_file_name_is_safe() {
        assert_eq!(sanitize_file_name("Rasd Setup 1.0.exe"), "Rasd Setup 1.0.exe");
        assert_eq!(sanitize_file_name("../evil.exe"), "_evil.exe");
        assert_eq!(sanitize_file_name("x"), "x.exe");
        assert_eq!(sanitize_file_name(""), "RasdSetup.exe");
    }

    #[test]
    fn multi_asset_release_deterministically_selects_rasdsetup_with_sha256sums() {
        let h_portable = "1".repeat(64);
        let h_versioned = "2".repeat(64);
        let h_canonical = "3".repeat(64);
        // Deliberately place portable zip, versioned setup, SHA256SUMS.txt BEFORE RasdSetup.exe
        // and omit GitHub's `digest` field to prove SHA256SUMS.txt resolution works standalone.
        let assets = serde_json::json!([
            {
                "name": "Rasd_v0.47.0_portable_x64.zip",
                "size": 15_000_000u64,
                "browser_download_url": "https://github.com/engamrhesham2002-cell/Rasd/releases/download/v0.47.0/Rasd_v0.47.0_portable_x64.zip"
            },
            {
                "name": "Rasd_v0.47.0_x64-setup.exe",
                "size": 12_000_000u64,
                "browser_download_url": "https://github.com/engamrhesham2002-cell/Rasd/releases/download/v0.47.0/Rasd_v0.47.0_x64-setup.exe"
            },
            {
                "name": "Rasd_v0.47.0_x64.msi",
                "size": 13_000_000u64,
                "browser_download_url": "https://github.com/engamrhesham2002-cell/Rasd/releases/download/v0.47.0/Rasd_v0.47.0_x64.msi"
            },
            {
                "name": "SHA256SUMS.txt",
                "size": 320u64,
                "browser_download_url": "https://github.com/engamrhesham2002-cell/Rasd/releases/download/v0.47.0/SHA256SUMS.txt"
            },
            {
                "name": "RasdSetup.exe",
                "size": 12_000_000u64,
                "browser_download_url": "https://github.com/engamrhesham2002-cell/Rasd/releases/download/v0.47.0/RasdSetup.exe"
            }
        ]);
        let sha256sums = format!(
            "\u{FEFF}{h_portable}  Rasd_v0.47.0_portable_x64.zip\r\n\
             {h_versioned} *Rasd_v0.47.0_x64-setup.exe\r\n\
             {} rasdsetup.exe\r\n",
            h_canonical.to_uppercase()
        );
        let json = release_json(assets.clone());
        let rel = parse_release_with_checksums(&json, Some(&sha256sums)).unwrap();
        assert_eq!(rel.version, "0.47.0");
        assert!(is_newer_version(&rel.tag, "v0.46.5"));
        assert!(is_newer_version(&rel.tag, "0.46.5"));
        let chosen = rel.asset.expect("RasdSetup.exe must be chosen");
        assert_eq!(chosen.name, "RasdSetup.exe");
        assert_eq!(chosen.digest, format!("sha256:{h_canonical}"));

        // Checksums asset discovery locates SHA256SUMS.txt cleanly.
        assert_eq!(
            find_checksums_asset_url(assets.as_array().unwrap(), "v0.47.0").as_deref(),
            Some("https://github.com/engamrhesham2002-cell/Rasd/releases/download/v0.47.0/SHA256SUMS.txt")
        );

        // When RasdSetup.exe is absent, versioned `-setup.exe` is chosen deterministically.
        let without_canonical = serde_json::json!([
            {
                "name": "Rasd_v0.47.0_portable_x64.zip",
                "size": 15_000_000u64,
                "browser_download_url": "https://github.com/engamrhesham2002-cell/Rasd/releases/download/v0.47.0/Rasd_v0.47.0_portable_x64.zip"
            },
            {
                "name": "Rasd_v0.47.0_x64-setup.exe",
                "size": 12_000_000u64,
                "browser_download_url": "https://github.com/engamrhesham2002-cell/Rasd/releases/download/v0.47.0/Rasd_v0.47.0_x64-setup.exe"
            }
        ]);
        let rel2 = parse_release_with_checksums(&release_json(without_canonical), Some(&sha256sums))
            .unwrap();
        let chosen2 = rel2.asset.expect("versioned -setup.exe fallback");
        assert_eq!(chosen2.name, "Rasd_v0.47.0_x64-setup.exe");
        assert_eq!(chosen2.digest, format!("sha256:{h_versioned}"));
    }

    #[test]
    fn multi_asset_github_digest_fallback_and_conflict_rejection() {
        let gh_hash = "d".repeat(64);
        let conflicting_hash = "e".repeat(64);
        let assets = serde_json::json!([
            {
                "name": "Rasd_v0.47.0_portable_x64.zip",
                "size": 15_000_000u64,
                "browser_download_url": "https://github.com/engamrhesham2002-cell/Rasd/releases/download/v0.47.0/Rasd_v0.47.0_portable_x64.zip",
                "digest": format!("sha256:{}", "9".repeat(64))
            },
            {
                "name": "RasdSetup.exe",
                "size": 12_000_000u64,
                "browser_download_url": "https://github.com/engamrhesham2002-cell/Rasd/releases/download/v0.47.0/RasdSetup.exe",
                "digest": format!("sha256:{gh_hash}")
            }
        ]);
        // Without SHA256SUMS.txt, falls back cleanly to GitHub's asset digest.
        let rel = parse_release(&release_json(assets.clone())).unwrap();
        assert_eq!(rel.asset.as_ref().unwrap().name, "RasdSetup.exe");
        assert_eq!(rel.asset.as_ref().unwrap().digest, format!("sha256:{gh_hash}"));

        // If SHA256SUMS.txt disagrees with GitHub's asset digest, surface an error.
        let bad_sums = format!("{conflicting_hash}  RasdSetup.exe\n");
        let err = parse_release_with_checksums(&release_json(assets), Some(&bad_sums)).unwrap_err();
        assert!(err.contains("تعارض") && err.contains("SHA-256"), "{err}");
    }

    #[test]
    fn portable_only_and_excluded_assets_are_never_selected() {
        let h = "f".repeat(64);
        let excluded_assets = serde_json::json!([
            {
                "name": "Rasd_v0.47.0_portable_x64.zip",
                "size": 10_000_000u64,
                "browser_download_url": "https://github.com/engamrhesham2002-cell/Rasd/releases/download/v0.47.0/Rasd_v0.47.0_portable_x64.zip",
                "digest": format!("sha256:{h}")
            },
            {
                "name": "RasdPortableSetup.exe",
                "size": 10_000_000u64,
                "browser_download_url": "https://github.com/engamrhesham2002-cell/Rasd/releases/download/v0.47.0/RasdPortableSetup.exe",
                "digest": format!("sha256:{h}")
            },
            {
                "name": "RasdSetup.exe.blockmap",
                "size": 50_000u64,
                "browser_download_url": "https://github.com/engamrhesham2002-cell/Rasd/releases/download/v0.47.0/RasdSetup.exe.blockmap",
                "digest": format!("sha256:{h}")
            },
            {
                "name": "Rasd_v0.47.0_x64.msi",
                "size": 10_000_000u64,
                "browser_download_url": "https://github.com/engamrhesham2002-cell/Rasd/releases/download/v0.47.0/Rasd_v0.47.0_x64.msi",
                "digest": format!("sha256:{h}")
            },
            {
                "name": "RasdSetup.sha256.exe",
                "size": 1000u64,
                "browser_download_url": "https://github.com/engamrhesham2002-cell/Rasd/releases/download/v0.47.0/RasdSetup.sha256.exe",
                "digest": format!("sha256:{h}")
            }
        ]);
        let sums = format!(
            "{h}  Rasd_v0.47.0_portable_x64.zip\n{h}  RasdPortableSetup.exe\n{h}  Rasd_v0.47.0_x64.msi\n"
        );
        let rel = parse_release_with_checksums(&release_json(excluded_assets), Some(&sums)).unwrap();
        assert!(rel.asset.is_none(), "portable/msi/blockmap/sha256 assets must never be chosen");
    }

    #[test]
    fn download_from_reader_verifies_sha256_and_cleans_temp_on_tamper_or_cancel() {
        let dir = temp_dir("stream_verify");
        let payload = b"MZ-RASD-INSTALLER-PAYLOAD-0470";
        let good_hex = hex::encode(Sha256::digest(payload));
        let good_asset = ReleaseAssetInfo {
            name: "RasdSetup.exe".into(),
            size: payload.len() as u64,
            url: "https://github.com/engamrhesham2002-cell/Rasd/releases/download/v0.47.0/RasdSetup.exe".into(),
            digest: format!("sha256:{good_hex}"),
        };

        // 1) Valid payload succeeds, reports progress, and removes .part file.
        let mut ticks = Vec::new();
        let cancel = AtomicBool::new(false);
        let mut cursor = std::io::Cursor::new(payload.as_slice());
        let ok = download_installer_from_reader(
            &good_asset,
            &mut cursor,
            &dir,
            &cancel,
            &mut |got, tot| ticks.push((got, tot)),
        )
        .unwrap();
        assert_eq!(ok.sha256, good_hex);
        assert_eq!(ok.size, payload.len() as u64);
        assert!(ok.path.is_file());
        assert_eq!(ticks.last(), Some(&(payload.len() as u64, payload.len() as u64)));
        let leftover_parts: Vec<_> = std::fs::read_dir(&dir)
            .unwrap()
            .flatten()
            .filter(|e| e.file_name().to_string_lossy().contains(".part"))
            .collect();
        assert!(leftover_parts.is_empty());

        // 2) Tampered payload fails with actionable SHA-256 error and cleans temp file.
        let dir_bad = temp_dir("stream_tamper");
        let tampered = b"MZ-RASD-TAMPERED!-PAYLOAD-0470";
        assert_eq!(tampered.len(), payload.len());
        let mut bad_cursor = std::io::Cursor::new(tampered.as_slice());
        let err = download_installer_from_reader(
            &good_asset,
            &mut bad_cursor,
            &dir_bad,
            &cancel,
            &mut |_, _| {},
        )
        .unwrap_err();
        assert!(err.contains("SHA-256"), "{err}");
        assert!(!dir_bad.join("RasdSetup.exe").exists());
        assert!(std::fs::read_dir(&dir_bad).unwrap().next().is_none());

        // 3) Cancelled download cleans up temp file.
        let dir_cancel = temp_dir("stream_cancel");
        let cancelled = AtomicBool::new(true);
        let mut c_cursor = std::io::Cursor::new(payload.as_slice());
        let err_c = download_installer_from_reader(
            &good_asset,
            &mut c_cursor,
            &dir_cancel,
            &cancelled,
            &mut |_, _| {},
        )
        .unwrap_err();
        assert!(err_c.contains("إلغاء"), "{err_c}");
        assert!(std::fs::read_dir(&dir_cancel).unwrap().next().is_none());

        let _ = std::fs::remove_dir_all(&dir);
        let _ = std::fs::remove_dir_all(&dir_bad);
        let _ = std::fs::remove_dir_all(&dir_cancel);
    }

    #[test]
    fn v_prefix_normalization_and_prerelease_opt_in() {
        assert_eq!(normalize_version_tag("v0.47.0").as_deref(), Some("0.47.0"));
        assert_eq!(normalize_version_tag("V1.2.3").as_deref(), Some("1.2.3"));
        assert_eq!(normalize_version_tag("0.46.5").as_deref(), Some("0.46.5"));
        assert_eq!(compare_versions("v0.47.0", "0.46.5"), 1);
        assert_eq!(compare_versions("V0.46.5", "v0.46.5"), 0);

        let mut pre = release_json(serde_json::json!([]));
        pre["prerelease"] = Value::Bool(true);
        assert!(parse_release(&pre).is_err());
        let allowed = parse_release_with_options(&pre, None, true).unwrap();
        assert_eq!(allowed.version, "0.47.0");
    }

    #[test]
    fn sha256sums_parser_supports_all_formats_and_rejects_conflicts() {
        let h1 = "a".repeat(64);
        let h2 = "b".repeat(64);
        let h3 = "c".repeat(64);
        let manifest = format!(
            "\u{FEFF}# Release checksums\n\
             {h1}  RasdSetup.exe\n\
             {h2} *./Rasd_v0.47.0_x64-setup.exe\n\
             {h3} Rasd_v0.47.0_portable_x64.zip\n\
             {h1}  conflict.exe\n\
             {h2}  CONFLICT.EXE\n"
        );
        assert_eq!(lookup_sha256sum(&manifest, "rasdsetup.exe").as_deref(), Some(h1.as_str()));
        assert_eq!(lookup_sha256sum(&manifest, "Rasd_v0.47.0_x64-setup.exe").as_deref(), Some(h2.as_str()));
        assert_eq!(lookup_sha256sum(&manifest, "Rasd_v0.47.0_portable_x64.zip").as_deref(), Some(h3.as_str()));
        assert_eq!(lookup_sha256sum(&manifest, "conflict.exe"), None);
    }
}
