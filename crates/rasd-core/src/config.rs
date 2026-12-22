//! Configuration, path resolution and safe one-time legacy migration.
//!
//! 100% compatible with Python Rasd v0.46.5:
//! - `APP_DATA_DIR`: `%LOCALAPPDATA%\Rasd\.rasd_data` (Windows, honoring `RASD_TEST_HOME`),
//!   `$XDG_DATA_HOME/Rasd/.rasd_data` (Linux), `~/Library/Application Support/Rasd/.rasd_data` (macOS),
//!   `/data/data/com.rasd.app/files/.rasd_data` (Android).
//! - `LOG` root: `config.json["custom_log_path"]` or `<base>/Rasd/Log`.
//! - `config.json` read/write preserves unknown keys (atomic `.part.<pid>` -> rename).
//!
//! This module uses ONLY `std` + `serde_json` (zero Windows imports).

use crate::CoreResult;
use serde_json::{Map, Value};
use std::ffi::OsString;
use std::path::{Component, Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, OnceLock, RwLock};
use std::time::{SystemTime, UNIX_EPOCH};

static ATOMIC_WRITE_SEQ: AtomicU64 = AtomicU64::new(1);

/// Platform-provided hook that configures a child `Command` to run without a
/// visible console window (e.g. `CREATE_NO_WINDOW` on Windows; no-op on Unix/Android).
pub type HiddenCommandHook = Arc<dyn Fn(&mut std::process::Command) + Send + Sync>;

static HIDDEN_COMMAND_HOOK: OnceLock<RwLock<Option<HiddenCommandHook>>> = OnceLock::new();

fn hidden_command_slot() -> &'static RwLock<Option<HiddenCommandHook>> {
    HIDDEN_COMMAND_HOOK.get_or_init(|| RwLock::new(None))
}

/// Registers the OS-specific hidden-window command configurator from `rasd-platform`.
pub fn register_hidden_command_hook(hook: HiddenCommandHook) {
    if let Ok(mut guard) = hidden_command_slot().write() {
        *guard = Some(hook);
    }
}

/// Applies the registered hidden-window command hook (if any) to `cmd`.
pub fn configure_hidden_command(cmd: &mut std::process::Command) {
    let hook = hidden_command_slot().read().ok().and_then(|g| g.clone());
    if let Some(apply) = hook {
        apply(cmd);
    }
}

/// Application release version string (shown in the titlebar as `RASD_v1.1.0`).
/// Data format remains 100% backwards-compatible with Python Rasd v0.46.5.
pub const APP_VERSION: &str = "v1.1.0";

pub const APP_DATA_DIRNAME: &str = ".rasd_data";
pub const CONFIG_FILENAME: &str = "config.json";
pub const DB_FILENAME: &str = ".office_index.db";

const ANDROID_FILES_DIR: &str = "/data/data/com.rasd.app/files";

/// Raw environment inputs, separated for deterministic unit testing.
#[derive(Debug, Clone)]
pub struct PathInputs {
    pub os: &'static str,
    pub test_home: Option<PathBuf>,
    pub local_app_data: Option<PathBuf>,
    pub xdg_data_home: Option<PathBuf>,
    pub home: Option<PathBuf>,
    pub cwd: PathBuf,
}

impl PathInputs {
    pub fn from_env() -> Self {
        Self {
            os: std::env::consts::OS,
            test_home: std::env::var_os("RASD_TEST_HOME")
                .filter(|v| !v.is_empty())
                .map(PathBuf::from),
            local_app_data: std::env::var_os("LOCALAPPDATA")
                .filter(|v| !v.is_empty())
                .map(PathBuf::from),
            xdg_data_home: std::env::var_os("XDG_DATA_HOME")
                .filter(|v| !v.is_empty())
                .map(PathBuf::from),
            home: std::env::var_os("HOME")
                .filter(|v| !v.is_empty())
                .map(PathBuf::from),
            cwd: std::env::current_dir().unwrap_or_else(|_| PathBuf::from(".")),
        }
    }

    /// Base directory for `Rasd/Log` and legacy lookups.
    pub fn base_dir(&self) -> PathBuf {
        match self.os {
            "windows" => self
                .local_app_data
                .clone()
                .or_else(|| self.test_home.clone())
                .unwrap_or_else(|| self.cwd.clone()),
            "android" => PathBuf::from(ANDROID_FILES_DIR),
            "macos" => self
                .home
                .clone()
                .map(|h| h.join("Library").join("Application Support"))
                .unwrap_or_else(|| self.cwd.clone()),
            // Linux / other unix: XDG base dir spec
            _ => self
                .xdg_data_home
                .clone()
                .or_else(|| self.home.clone().map(|h| h.join(".local").join("share")))
                .unwrap_or_else(|| self.cwd.clone()),
        }
    }
}

/// `<base>/Rasd`
pub fn app_root_for(inputs: &PathInputs) -> PathBuf {
    inputs.base_dir().join("Rasd")
}

/// `%LOCALAPPDATA%\Rasd\.rasd_data` etc. (does NOT create the directory).
pub fn app_data_dir_for(inputs: &PathInputs) -> PathBuf {
    match inputs.os {
        "android" => PathBuf::from(ANDROID_FILES_DIR).join(APP_DATA_DIRNAME),
        _ => app_root_for(inputs).join(APP_DATA_DIRNAME),
    }
}

/// Default LOG folder (`<base>/Rasd/Log`) when no `custom_log_path` is configured.
pub fn default_log_dir_for(inputs: &PathInputs) -> PathBuf {
    app_root_for(inputs).join("Log")
}

/// Legacy config location (`%LOCALAPPDATA%\Rasd\config.json`).
pub fn legacy_config_file_for(inputs: &PathInputs) -> PathBuf {
    app_root_for(inputs).join(CONFIG_FILENAME)
}

/// Resolves the permanent internal app data directory, creating it if needed.
pub fn resolve_app_data_dir() -> PathBuf {
    resolve_app_data_dir_with(&PathInputs::from_env())
}

pub fn resolve_app_data_dir_with(inputs: &PathInputs) -> PathBuf {
    let target = app_data_dir_for(inputs);
    if std::fs::create_dir_all(&target).is_ok() {
        return target;
    }
    // Fallback next to the base directory (mirrors Python storage.resolve_app_data_dir).
    let fallback = inputs.base_dir().join(APP_DATA_DIRNAME);
    let _ = std::fs::create_dir_all(&fallback);
    fallback
}

/// Default LOG directory (Python `resolve_project_root` default branch).
pub fn default_log_dir() -> PathBuf {
    default_log_dir_for(&PathInputs::from_env())
}

/// All resolved data paths for the running app.
#[derive(Debug, Clone)]
pub struct AppPaths {
    pub app_data_dir: PathBuf,
    pub config_file: PathBuf,
    pub db_file: PathBuf,
    pub log_root: PathBuf,
    pub covers_dir: PathBuf,
    pub recycle_bin_dir: PathBuf,
    pub preview_cache_dir: PathBuf,
    pub relations_backup_dir: PathBuf,
    pub cad_markups_dir: PathBuf,
}

impl AppPaths {
    /// Resolves paths from the real process environment and makes sure directories exist.
    pub fn resolve() -> Self {
        Self::resolve_from(&PathInputs::from_env())
    }

    /// Deterministic variant used by tests.
    pub fn resolve_from(inputs: &PathInputs) -> Self {
        let app_data_dir = resolve_app_data_dir_with(inputs);
        let config_file = app_data_dir.join(CONFIG_FILENAME);
        let legacy_config = legacy_config_file_for(inputs);

        // Copy legacy config one time (never overwrite an existing config).
        if !config_file.is_file() && legacy_config.is_file() {
            let _ = std::fs::copy(&legacy_config, &config_file);
        }

        let default_log = default_log_dir_for(inputs);
        let mut log_root = resolve_log_root(&config_file, &default_log);
        if std::fs::create_dir_all(&log_root).is_err() {
            log_root = default_log;
            let _ = std::fs::create_dir_all(&log_root);
        }

        Self {
            db_file: app_data_dir.join(DB_FILENAME),
            covers_dir: app_data_dir.join(".project_covers"),
            recycle_bin_dir: app_data_dir.join(".recycle_bin"),
            preview_cache_dir: app_data_dir.join(".preview_cache"),
            relations_backup_dir: app_data_dir.join("relations_backup"),
            cad_markups_dir: app_data_dir.join("cad_markups"),
            config_file,
            log_root,
            app_data_dir,
        }
    }
}

/// Normalizes a path lexically (`.` / `..`) without touching the filesystem.
pub fn normalize_path(path: &Path) -> PathBuf {
    if let Ok(canon) = std::fs::canonicalize(path) {
        return canon;
    }
    let abs = if path.is_absolute() {
        path.to_path_buf()
    } else {
        std::env::current_dir()
            .unwrap_or_else(|_| PathBuf::from("."))
            .join(path)
    };
    let mut out = PathBuf::new();
    for comp in abs.components() {
        match comp {
            Component::CurDir => {}
            Component::ParentDir => {
                out.pop();
            }
            other => out.push(other.as_os_str()),
        }
    }
    out
}

/// Resolves the LOG project root:
/// `config.json["custom_log_path"]` (if set) or `default_log`.
pub fn resolve_log_root(config_file: &Path, default_log: &Path) -> PathBuf {
    if let Some(custom) = read_config_string(config_file, "custom_log_path") {
        let trimmed = custom.trim();
        if !trimmed.is_empty() {
            return normalize_path(Path::new(trimmed));
        }
    }
    default_log.to_path_buf()
}

/// `true` when `path` is strictly inside the LOG root (never the root itself).
pub fn is_project_path(path: &Path, log_root: &Path) -> bool {
    let p = normalize_path(path);
    let root = normalize_path(log_root);
    p != root && p.starts_with(&root)
}

/// Creates a named cache/data subdirectory inside `APP_DATA_DIR`.
pub fn app_cache_dir(app_data_dir: &Path, name: &str) -> PathBuf {
    let dir = app_data_dir.join(name);
    let _ = std::fs::create_dir_all(&dir);
    dir
}

// ---------------------------------------------------------------------------
// config.json (preserves unknown keys, atomic write)
// ---------------------------------------------------------------------------

/// Reads `config.json` as an object map. Missing/corrupt files yield an empty map.
pub fn read_config_map(config_file: &Path) -> Map<String, Value> {
    match std::fs::read_to_string(config_file)
        .ok()
        .and_then(|s| serde_json::from_str::<Value>(&s).ok())
    {
        Some(Value::Object(map)) => map,
        _ => Map::new(),
    }
}

/// Reads a top-level string value from `config.json`.
pub fn read_config_string(config_file: &Path, key: &str) -> Option<String> {
    read_config_map(config_file)
        .get(key)
        .and_then(|v| v.as_str())
        .map(|s| s.to_string())
}

/// Writes raw bytes atomically via a unique `<name>.part.<pid>.<nanos>.<seq>.tmp`
/// file in the same directory, then renames into place.
///
/// Safe under concurrent writers and handles existing targets reliably across OSes
/// without deleting the temporary payload before a retry.
pub fn write_bytes_atomic(path: &Path, bytes: &[u8]) -> std::io::Result<()> {
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent)?;
    }
    let file_name = path
        .file_name()
        .map(|n| n.to_string_lossy().to_string())
        .unwrap_or_else(|| "data.bin".to_string());
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    let seq = ATOMIC_WRITE_SEQ.fetch_add(1, Ordering::Relaxed);
    let tmp = path.with_file_name(format!(
        "{file_name}.part.{}.{nanos}.{seq}.tmp",
        std::process::id()
    ));
    std::fs::write(&tmp, bytes)?;
    if let Err(err) = std::fs::rename(&tmp, path) {
        if path.exists() {
            let _ = std::fs::remove_file(path);
            if std::fs::rename(&tmp, path).is_ok() {
                return Ok(());
            }
        }
        let _ = std::fs::remove_file(&tmp);
        return Err(err);
    }
    Ok(())
}

/// Writes JSON atomically (`<name>.part.<pid>.<nanos>.<seq>.tmp` -> rename), creating parents.
pub fn write_json_atomic(path: &Path, value: &Value) -> CoreResult<()> {
    let payload = serde_json::to_string_pretty(value)?;
    write_bytes_atomic(path, payload.as_bytes())?;
    Ok(())
}

/// Reads `config.json`, mutates its object map, and writes it back atomically.
/// Unknown keys already present in the file are preserved.
pub fn update_config<F>(config_file: &Path, mutate: F) -> CoreResult<Value>
where
    F: FnOnce(&mut Map<String, Value>),
{
    let mut map = read_config_map(config_file);
    mutate(&mut map);
    let value = Value::Object(map);
    write_json_atomic(config_file, &value)?;
    Ok(value)
}

/// Sets (or inserts) a single top-level key in `config.json`, preserving all others.
pub fn write_config_key(config_file: &Path, key: &str, value: Value) -> CoreResult<Value> {
    update_config(config_file, |map| {
        map.insert(key.to_string(), value);
    })
}

// ---------------------------------------------------------------------------
// Legacy migration (one-time, safe, never writes inside LOG)
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Default)]
pub struct MigrationReport {
    pub migrated_db: bool,
    pub source: Option<PathBuf>,
    pub copied_dirs: Vec<String>,
}

/// Copies legacy `%LOCALAPPDATA%\Rasd\config.json` into `APP_DATA_DIR` when missing.
pub fn migrate_legacy_config(app_data_dir: &Path) -> CoreResult<bool> {
    migrate_legacy_config_from(app_data_dir, &PathInputs::from_env())
}

pub fn migrate_legacy_config_from(app_data_dir: &Path, inputs: &PathInputs) -> CoreResult<bool> {
    let config_file = app_data_dir.join(CONFIG_FILENAME);
    let legacy = legacy_config_file_for(inputs);
    if !config_file.exists() && legacy.is_file() {
        std::fs::create_dir_all(app_data_dir)?;
        match std::fs::copy(&legacy, &config_file) {
            Ok(_) => return Ok(true),
            Err(_) => return Ok(false),
        }
    }
    Ok(false)
}

/// Moves legacy `rasd.log*` files out of LOG into `APP_DATA_DIR` (Log folder purity).
pub fn migrate_legacy_log_files(log_root: &Path, app_data_dir: &Path) {
    let Ok(entries) = std::fs::read_dir(log_root) else {
        return;
    };
    let log_norm = normalize_path(log_root);
    let data_norm = normalize_path(app_data_dir);
    if log_norm == data_norm {
        return;
    }
    let _ = std::fs::create_dir_all(app_data_dir);
    for entry in entries.flatten() {
        let src = entry.path();
        let name = entry.file_name().to_string_lossy().to_string();
        if !name.starts_with("rasd.log") || !src.is_file() {
            continue;
        }
        let dst = app_data_dir.join(&name);
        let _ = if !dst.exists() {
            std::fs::copy(&src, &dst).map(|_| ())
        } else {
            Ok(())
        };
        // Only remove the legacy artifact after a safe copy exists in APP_DATA_DIR.
        if dst.exists() {
            let _ = std::fs::remove_file(&src);
        }
    }
}

fn copy_dir_recursive(src: &Path, dst: &Path) -> std::io::Result<()> {
    std::fs::create_dir_all(dst)?;
    for entry in std::fs::read_dir(src)? {
        let entry = entry?;
        let sp = entry.path();
        let dp = dst.join(entry.file_name());
        if sp.is_dir() {
            copy_dir_recursive(&sp, &dp)?;
        } else if sp.is_file() {
            let _ = std::fs::copy(&sp, &dp)?;
        }
    }
    Ok(())
}

/// Safe one-time migration of legacy app data into `APP_DATA_DIR`.
///
/// Mirrors Python `storage._migrate_legacy_app_data`: searches legacy database copies in
/// (LOG, `%LOCALAPPDATA%\Rasd`, `<base>\.rasd_data`), copies DB + `-wal` + `-shm` and known
/// cache directories, and rewrites `project_covers.path` / `recycle_bin.bin_path`.
/// When the source is LOG, migrated legacy internal artifacts are removed from LOG to keep
/// the user's Log folder clean. Nothing is ever written into LOG.
pub fn migrate_legacy_app_data(app_data_dir: &Path, log_root: &Path) -> CoreResult<MigrationReport> {
    migrate_legacy_app_data_from(app_data_dir, log_root, &PathInputs::from_env())
}

pub fn migrate_legacy_app_data_from(
    app_data_dir: &Path,
    log_root: &Path,
    inputs: &PathInputs,
) -> CoreResult<MigrationReport> {
    let mut report = MigrationReport::default();
    if app_data_dir.join(DB_FILENAME).exists() {
        return Ok(report);
    }
    let _ = std::fs::create_dir_all(app_data_dir);

    let base = inputs.base_dir();
    let candidates: Vec<(PathBuf, bool)> = if inputs.test_home.is_some() {
        vec![(log_root.to_path_buf(), true)]
    } else {
        vec![
            (log_root.to_path_buf(), true),
            (base.join("Rasd"), false),
            (base.join(APP_DATA_DIRNAME), false),
        ]
    };

    let target_norm = normalize_path(app_data_dir);
    let mut chosen: Option<(PathBuf, bool)> = None;
    for (cand_dir, clean) in candidates {
        if normalize_path(&cand_dir) == target_norm {
            continue;
        }
        if cand_dir.join(DB_FILENAME).is_file() {
            chosen = Some((cand_dir, clean));
            break;
        }
    }
    let Some((src_root, clean_source)) = chosen else {
        return Ok(report);
    };

    for suffix in ["", "-wal", "-shm"] {
        let src = src_root.join(format!("{}{}", DB_FILENAME, suffix));
        let dst = app_data_dir.join(format!("{}{}", DB_FILENAME, suffix));
        if src.is_file() && !dst.exists() && std::fs::copy(&src, &dst).is_ok() {
            if suffix.is_empty() {
                report.migrated_db = true;
            }
            if clean_source {
                let _ = std::fs::remove_file(&src);
            }
        }
    }

    let dir_map: [(&str, &str); 9] = [
        (".preview_cache", ".preview_cache"),
        (".everything_data", ".everything_data"),
        (".recycle_bin", ".recycle_bin"),
        (".project_covers", ".project_covers"),
        (".covers", ".project_covers"),
        (".workspace_icons", ".workspace_icons"),
        ("bookmark_icons", "bookmark_icons"),
        ("everything_data", "everything_data"),
        ("relations_backup", "relations_backup"),
    ];
    for (src_name, dst_name) in dir_map {
        let src_dir = src_root.join(src_name);
        let dst_dir = app_data_dir.join(dst_name);
        if src_dir.is_dir() && copy_dir_recursive(&src_dir, &dst_dir).is_ok() {
            report.copied_dirs.push(dst_name.to_string());
            if clean_source {
                let _ = std::fs::remove_dir_all(&src_dir);
            }
        }
    }

    if report.migrated_db {
        rewrite_migrated_paths(app_data_dir, &src_root, log_root);
        report.source = Some(src_root);
    }

    // When migrating out of the user's LOG folder, also move legacy internal
    // `rasd.log*` artifacts into APP_DATA_DIR so LOG stays 100% clean.
    if clean_source {
        migrate_legacy_log_files(log_root, app_data_dir);
    }

    Ok(report)
}

/// Rewrites stored cover paths + recycle-bin paths after migration (best-effort).
fn rewrite_migrated_paths(app_data_dir: &Path, src_root: &Path, log_root: &Path) {
    let db_path = app_data_dir.join(DB_FILENAME);
    let Ok(conn) = rusqlite::Connection::open(&db_path) else {
        return;
    };
    let _ = conn.busy_timeout(std::time::Duration::from_millis(30_000));

    // project_covers.path
    if let Ok(mut stmt) = conn.prepare("SELECT rowid, path FROM project_covers") {
        let rows: Vec<(i64, String)> = stmt
            .query_map([], |r| Ok((r.get::<_, i64>(0)?, r.get::<_, Option<String>>(1)?.unwrap_or_default())))
            .map(|it| it.flatten().collect())
            .unwrap_or_default();
        for (rid, old_val) in rows {
            if old_val.is_empty() {
                continue;
            }
            let p = Path::new(&old_val);
            if let Some(name) = p.file_name() {
                let cand = app_data_dir.join(".project_covers").join(name);
                if cand.is_file() {
                    let new_val = cand.to_string_lossy().to_string();
                    if new_val != old_val {
                        let _ = conn.execute(
                            "UPDATE project_covers SET path=?1 WHERE rowid=?2",
                            rusqlite::params![new_val, rid],
                        );
                    }
                }
            }
        }
    };

    // recycle_bin.bin_path
    if let Ok(mut stmt) = conn.prepare("SELECT rowid, bin_path FROM recycle_bin") {
        let rows: Vec<(i64, String)> = stmt
            .query_map([], |r| Ok((r.get::<_, i64>(0)?, r.get::<_, Option<String>>(1)?.unwrap_or_default())))
            .map(|it| it.flatten().collect())
            .unwrap_or_default();
        for (rid, old_val) in rows {
            if old_val.is_empty() {
                continue;
            }
            let p = Path::new(&old_val);
            for old_bin in [
                src_root.join(".recycle_bin"),
                log_root.join(".recycle_bin"),
            ] {
                if let Ok(rel) = p.strip_prefix(&old_bin) {
                    let new_val = app_data_dir.join(".recycle_bin").join(rel);
                    let new_str = new_val.to_string_lossy().to_string();
                    if new_str != old_val {
                        let _ = conn.execute(
                            "UPDATE recycle_bin SET bin_path=?1 WHERE rowid=?2",
                            rusqlite::params![new_str, rid],
                        );
                    }
                    break;
                }
            }
        }
    };
}

/// Helper for tests / callers that need to build `PathInputs` quickly.
#[allow(dead_code)]
pub fn inputs_with_os(os: &'static str, base: &Path) -> PathInputs {
    let mut local_app_data: Option<OsString> = None;
    let _ = &mut local_app_data;
    PathInputs {
        os,
        test_home: None,
        local_app_data: if os == "windows" {
            Some(base.to_path_buf())
        } else {
            None
        },
        xdg_data_home: if os == "linux" {
            Some(base.to_path_buf())
        } else {
            None
        },
        home: Some(base.to_path_buf()),
        cwd: base.to_path_buf(),
    }
}

#[cfg(test)]
mod hidden_hook_tests {
    use super::*;
    use std::sync::atomic::{AtomicUsize, Ordering};
    use std::sync::Arc;

    #[test]
    fn hidden_command_hook_is_invoked() {
        let calls = Arc::new(AtomicUsize::new(0));
        let c2 = calls.clone();
        register_hidden_command_hook(Arc::new(move |_cmd| {
            c2.fetch_add(1, Ordering::SeqCst);
        }));
        let mut cmd = std::process::Command::new("echo");
        configure_hidden_command(&mut cmd);
        assert!(calls.load(Ordering::SeqCst) >= 1);
    }
}
