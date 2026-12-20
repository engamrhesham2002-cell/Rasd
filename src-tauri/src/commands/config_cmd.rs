//! `config.json` read/write commands (preserve unknown keys, atomic writes).

use crate::state::AppState;
use serde_json::{Map, Value};
use std::path::PathBuf;
use std::sync::atomic::Ordering;
use tauri::{AppHandle, State};

#[tauri::command]
pub fn get_config(state: State<'_, AppState>) -> Map<String, Value> {
    rasd_core::config::read_config_map(&state.paths.config_file)
}

#[tauri::command]
pub fn set_config_key(
    key: String,
    value: Value,
    app: AppHandle,
    state: State<'_, AppState>,
) -> Result<Map<String, Value>, String> {
    let key = key.trim().to_string();
    if key.is_empty() {
        return Err("config key must not be empty".into());
    }
    if key.eq_ignore_ascii_case("custom_log_path") {
        // Changing the LOG root rebases the index and updates the in-memory root.
        let old_root = state.log_root();
        let new_value = value.as_str().unwrap_or("").trim().to_string();
        let conn = state.db.lock().map_err(|_| "database lock poisoned".to_string())?;
        let result = rasd_core::projects::change_log_path(
            &conn,
            &state.paths.config_file,
            &old_root,
            &new_value,
            &state.paths.log_root,
        )
        .map_err(|e| e.to_string())?;
        drop(conn);
        // Never join watcher threads while holding the DB lock.
        state.stop_all_watchers();
        state.set_log_root(PathBuf::from(result.log_root));
        return Ok(rasd_core::config::read_config_map(&state.paths.config_file));
    }
    rasd_core::config::write_config_key(&state.paths.config_file, &key, value)
        .map_err(|e| e.to_string())?;
    if matches!(
        key.as_str(),
        "cad_prewarm_enabled" | "cad_resource_mode" | "cad_converter_path"
    ) {
        state.cad_prewarm_wake.store(true, Ordering::SeqCst);
    }
    if matches!(key.as_str(), "sync_mode" | "ics_url") {
        crate::quest_service::emit_quest_state(&app, &state);
    }
    Ok(rasd_core::config::read_config_map(&state.paths.config_file))
}
