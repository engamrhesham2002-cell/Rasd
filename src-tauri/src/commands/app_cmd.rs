//! Application info, database diagnostics and workspace shortcut hook commands.

use crate::state::{default_shortcut_spec, format_shortcut, AppState};
use rasd_core::db;
use rasd_core::security;
use rasd_platform::{ShortcutCallback, ShortcutSpec};
use serde::Serialize;
use std::sync::Arc;
use tauri::{AppHandle, Emitter, State};

#[derive(Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct AppInfo {
    pub name: String,
    pub version: String,
    pub app_data_dir: String,
    pub log_root: String,
    pub config_file: String,
    pub db_file: String,
    pub os: String,
    pub arch: String,
    pub custom_log_path: Option<String>,
    pub tauri: bool,
}

#[tauri::command]
pub fn get_app_info(state: State<'_, AppState>) -> AppInfo {
    let custom_log_path = rasd_core::config::read_config_string(&state.paths.config_file, "custom_log_path")
        .filter(|s| !s.trim().is_empty());
    AppInfo {
        name: "RASD".to_string(),
        version: format!("v{}", env!("CARGO_PKG_VERSION")),
        app_data_dir: state.paths.app_data_dir.to_string_lossy().to_string(),
        log_root: state.log_root().to_string_lossy().to_string(),
        config_file: state.paths.config_file.to_string_lossy().to_string(),
        db_file: state.paths.db_file.to_string_lossy().to_string(),
        os: std::env::consts::OS.to_string(),
        arch: std::env::consts::ARCH.to_string(),
        custom_log_path,
        tauri: true,
    }
}

#[derive(Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct DbStatus {
    pub db_path: String,
    pub tables: Vec<String>,
    pub table_count: usize,
    pub journal_mode: String,
    pub synchronous: i64,
    pub busy_timeout: i64,
    pub has_files_fts: bool,
    pub has_task_fts: bool,
    pub password_enabled: bool,
}

#[tauri::command]
pub fn get_db_status(state: State<'_, AppState>) -> Result<DbStatus, String> {
    let conn = state.db.lock().map_err(|_| "database lock poisoned".to_string())?;
    let tables = db::list_tables(&conn).map_err(|e| e.to_string())?;
    let journal_mode: String = conn
        .query_row("PRAGMA journal_mode", [], |r| r.get(0))
        .unwrap_or_default();
    let synchronous: i64 = conn
        .query_row("PRAGMA synchronous", [], |r| r.get(0))
        .unwrap_or(0);
    let busy_timeout: i64 = conn
        .query_row("PRAGMA busy_timeout", [], |r| r.get(0))
        .unwrap_or(0);
    let has_files_fts = tables.iter().any(|t| t == "files_fts");
    let has_task_fts = tables.iter().any(|t| t == "task_fts");
    Ok(DbStatus {
        db_path: state.paths.db_file.to_string_lossy().to_string(),
        table_count: tables.len(),
        tables,
        journal_mode,
        synchronous,
        busy_timeout,
        has_files_fts,
        has_task_fts,
        password_enabled: security::password_enabled(&conn),
    })
}

#[derive(Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ShortcutStatus {
    pub shortcut: String,
    pub active: bool,
    pub error: Option<String>,
}

fn install_hook(
    state: &AppState,
    app: &AppHandle,
    spec: &ShortcutSpec,
) -> ShortcutStatus {
    let formatted = format_shortcut(spec);
    // Release the previous hook (already dropped by the caller under the lock).
    let handle = app.clone();
    let callback: ShortcutCallback = Arc::new(move || {
        let _ = handle.emit("rasd://toggle-palette", ());
    });
    match state.platform.install_win_shortcut_hook(spec, callback) {
        Ok(h) => {
            if let Ok(mut guard) = state.hotkey.lock() {
                *guard = Some(h);
            }
            ShortcutStatus {
                shortcut: formatted,
                active: true,
                error: None,
            }
        }
        Err(e) => ShortcutStatus {
            shortcut: formatted,
            active: false,
            error: Some(e.to_string()),
        },
    }
}

#[tauri::command]
pub fn set_workspace_shortcut(
    spec: ShortcutSpec,
    app: AppHandle,
    state: State<'_, AppState>,
) -> ShortcutStatus {
    // Drop the previous hook before installing the new one.
    if let Ok(mut guard) = state.hotkey.lock() {
        *guard = None;
    }
    let normalized = normalize_shortcut_spec(spec);
    if let Ok(mut guard) = state.shortcut_spec.lock() {
        *guard = normalized.clone();
    }
    install_hook(&state, &app, &normalized)
}

/// Fills the explicit modifier flags from a combo string like `Win+Space` so the
/// platform parser and the stored spec stay consistent.
fn normalize_shortcut_spec(mut spec: ShortcutSpec) -> ShortcutSpec {
    let key = spec.key.trim().to_string();
    if key.contains('+') {
        let parts: Vec<&str> = key.split('+').map(|p| p.trim()).filter(|p| !p.is_empty()).collect();
        if let Some((last, mods)) = parts.split_last() {
            for m in mods {
                match m.to_ascii_lowercase().as_str() {
                    "win" | "windows" | "super" | "meta" => spec.win = true,
                    "ctrl" | "control" => spec.ctrl = true,
                    "alt" => spec.alt = true,
                    "shift" => spec.shift = true,
                    _ => {}
                }
            }
            let mut parts_out: Vec<&str> = Vec::new();
            if spec.win {
                parts_out.push("Win");
            }
            if spec.ctrl {
                parts_out.push("Ctrl");
            }
            if spec.alt {
                parts_out.push("Alt");
            }
            if spec.shift {
                parts_out.push("Shift");
            }
            parts_out.push(last);
            spec.key = parts_out.join("+");
        }
    } else {
        spec.key = key;
    }
    spec
}

#[tauri::command]
pub fn get_workspace_shortcut(state: State<'_, AppState>) -> ShortcutStatus {
    let spec = state
        .shortcut_spec
        .lock()
        .map(|g| g.clone())
        .unwrap_or_else(|_| default_shortcut_spec());
    let active = state
        .hotkey
        .lock()
        .map(|g| g.as_ref().map(|h| h.is_active()).unwrap_or(false))
        .unwrap_or(false);
    ShortcutStatus {
        shortcut: format_shortcut(&spec),
        active,
        error: None,
    }
}
