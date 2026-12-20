//! `rasd-core` — 100% OS-agnostic business core for RASD (رصد).
//!
//! This crate MUST NOT import `windows`, `winapi`, or `std::os::windows`.
//! All OS-specific behaviour lives behind traits in `rasd-platform`.

pub mod archive;
pub mod backup;
pub mod bookmarks;
pub mod brand_icon;
pub mod cache_ops;
pub mod cad;
pub mod collections;
pub mod config;
pub mod db;
pub mod docx;
pub mod excel;
pub mod file_ops;
pub mod indexer;
pub mod log_map;
pub mod media;
pub mod miller_layout;
pub mod print_core;
pub mod projects;
pub mod relations;
pub mod resource_policy;
pub mod search;
pub mod security;
pub mod sync_ops;
pub mod tags;
pub mod workspace_tools;
// Phase 7 — daily quests, Google sync & auto-updater
pub mod google_sync;
pub mod quest;
pub mod updater;

pub use config::{
    app_cache_dir, configure_hidden_command, default_log_dir, is_project_path,
    migrate_legacy_app_data, read_config_map, read_config_string, register_hidden_command_hook,
    resolve_app_data_dir, resolve_log_root, update_config, write_bytes_atomic, write_config_key,
    write_json_atomic, AppPaths, MigrationReport, APP_VERSION,
};

use thiserror::Error;

/// Unified error type for the RASD core.
#[derive(Debug, Error)]
pub enum CoreError {
    #[error("sqlite error: {0}")]
    Sqlite(#[from] rusqlite::Error),
    #[error("io error: {0}")]
    Io(#[from] std::io::Error),
    #[error("json error: {0}")]
    Json(#[from] serde_json::Error),
    #[error("zip error: {0}")]
    Zip(#[from] zip::result::ZipError),
    #[error("{0}")]
    Other(String),
}

pub type CoreResult<T> = Result<T, CoreError>;

/// Bootstraps the data directory, legacy migration, and the SQLite schema.
///
/// Guarantees that no internal file is ever written inside the user's `Log` folder.
pub fn init_app(paths: &AppPaths) -> CoreResult<()> {
    std::fs::create_dir_all(&paths.app_data_dir)?;

    // 1) One-time legacy config copy (%LOCALAPPDATA%\Rasd\config.json -> APP_DATA_DIR\config.json)
    config::migrate_legacy_config(&paths.app_data_dir)?;

    // 2) One-time periodic cleanup of stale internal logs (rasd.log*) left in LOG
    config::migrate_legacy_log_files(&paths.log_root, &paths.app_data_dir);

    // 3) One-time legacy data migration (.office_index.db + caches) into APP_DATA_DIR
    migrate_legacy_app_data(&paths.app_data_dir, &paths.log_root)?;

    // 4) Re-resolve LOG root now that config may have been migrated
    std::fs::create_dir_all(&paths.log_root)?;

    // 5) Open + migrate SQLite schema (WAL, pragmas, 25 v0.46.5 tables + FTS tables)
    db::init(&paths.db_file)?;

    Ok(())
}

#[cfg(test)]
mod hygiene_tests {
    /// STRICT RULE: rasd-core must remain 100% OS-agnostic.
    #[test]
    fn core_has_zero_windows_imports() {
        let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("src");
        let mut stack = vec![root];
        let mut offenders = Vec::new();
        while let Some(dir) = stack.pop() {
            for entry in std::fs::read_dir(&dir).unwrap() {
                let p = entry.unwrap().path();
                if p.is_dir() {
                    stack.push(p);
                    continue;
                }
                if p.extension().and_then(|e| e.to_str()) != Some("rs") {
                    continue;
                }
                let text = std::fs::read_to_string(&p).unwrap();
                for (i, line) in text.lines().enumerate() {
                    let l = line.trim();
                    if l.starts_with("//") {
                        continue;
                    }
                    // Built from segments so this test never flags its own literals.
                    let forbidden = [
                        ["use ", "windows::"].concat(),
                        ["use ", "winapi::"].concat(),
                        ["std::os::", "windows"].concat(),
                        ["windows", "_sys::"].concat(),
                        ["extern crate ", "windows"].concat(),
                        ["extern crate ", "winapi"].concat(),
                        ["target_os = \"", "windows\""].concat(),
                        ["target_os = \"", "macos\""].concat(),
                        ["cfg!(", "windows)"].concat(),
                        ["\"", "taskkill\""].concat(),
                        ["\"power", "shell"].concat(),
                        ["\"cmd", ".exe\""].concat(),
                    ];
                    if forbidden.iter().any(|f| l.contains(f)) {
                        offenders.push(format!("{}:{}: {}", p.display(), i + 1, l));
                    }
                }
            }
        }
        assert!(
            offenders.is_empty(),
            "forbidden Windows imports found in rasd-core:\n{}",
            offenders.join("\n")
        );
    }
}
