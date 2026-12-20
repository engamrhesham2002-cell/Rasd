//! Phase-6 Spatial Log Map commands: 4-tier layout engine, cached layout read,
//! and the 400 ms-debounced `notify` watcher that refreshes the map while visible.

use crate::state::AppState;
use rasd_core::file_ops;
use rasd_core::log_map::{self, LogMapWatcher, MapLayout};
use serde::Serialize;
use tauri::{AppHandle, Emitter, Manager, State};

fn clean_project(project: Option<String>) -> Option<String> {
    project
        .map(|p| p.trim().to_string())
        .filter(|p| !p.is_empty())
}

fn watcher_key(scope: &str, project: Option<&str>) -> String {
    format!("{}:{}", scope.trim(), project.unwrap_or("").to_lowercase())
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
struct LogMapChangedPayload {
    scope: String,
    project: Option<String>,
    paths: Vec<String>,
    at: String,
}

/// Builds (or refreshes) the 4-tier spatial layout off the main thread and
/// updates the JSON cache under `APP_DATA_DIR/.preview_cache/log_map/`.
#[tauri::command]
pub async fn log_map_layout(
    app: AppHandle,
    scope: String,
    project: Option<String>,
) -> Result<MapLayout, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<AppState>();
        let log_root = state.log_root();
        let project = clean_project(project);
        log_map::build_log_map(
            &log_root,
            &state.paths.app_data_dir,
            scope.trim(),
            project.as_deref(),
        )
        .map_err(|e| e.to_string())
    })
    .await
    .map_err(|e| e.to_string())?
}

/// Returns the last cached layout (if any) so the map can paint instantly while
/// the fresh layout is computed in the background.
#[tauri::command(async)]
pub fn log_map_cached(
    state: State<'_, AppState>,
    scope: String,
    project: Option<String>,
) -> Option<MapLayout> {
    let project = clean_project(project);
    log_map::read_cached_log_map(
        &state.paths.app_data_dir,
        scope.trim(),
        project.as_deref(),
    )
}

/// Starts (or replaces) the log-map watcher for the given scope. Emits
/// `rasd://log-map-changed` after a 400 ms quiet period; the frontend refreshes
/// asynchronously only while the map view is visible.
#[tauri::command(async)]
pub fn log_map_watch(
    app: AppHandle,
    scope: String,
    project: Option<String>,
) -> Result<String, String> {
    let state = app.state::<AppState>();
    let log_root = state.log_root();
    let scope = scope.trim().to_string();
    let project = clean_project(project);
    let root = match scope.as_str() {
        "global" => log_root.clone(),
        "project" => {
            let name = project
                .clone()
                .ok_or_else(|| "Project is required for project-scope map watch".to_string())?;
            file_ops::project_scope(&name, &log_root)
                .map_err(|e| e.to_string())?
                .root
        }
        other => return Err(format!("Unknown map scope: {other}")),
    };
    let key = watcher_key(&scope, project.as_deref());
    // Drop any previous watcher for the same key before starting a new one.
    let previous = state
        .map_watchers
        .lock()
        .ok()
        .and_then(|mut map| map.remove(&key));
    drop(previous);

    let callback_app = app.clone();
    let callback_scope = scope.clone();
    let callback_project = project.clone();
    let watcher = LogMapWatcher::start(&root, &scope, move |paths| {
        let _ = callback_app.emit(
            "rasd://log-map-changed",
            LogMapChangedPayload {
                scope: callback_scope.clone(),
                project: callback_project.clone(),
                paths,
                at: file_ops::now_secs_stamp(),
            },
        );
    })
    .map_err(|e| e.to_string())?;

    if let Ok(mut map) = state.map_watchers.lock() {
        if let Some(old) = map.insert(key.clone(), watcher) {
            drop(old);
        }
    }
    Ok(key)
}

/// Stops the log-map watcher for a scope (called when the map view hides).
#[tauri::command(async)]
pub fn log_map_unwatch(
    state: State<'_, AppState>,
    scope: String,
    project: Option<String>,
) -> Result<(), String> {
    let project = clean_project(project);
    let key = watcher_key(&scope, project.as_deref());
    let removed = state
        .map_watchers
        .lock()
        .ok()
        .and_then(|mut map| map.remove(&key));
    drop(removed);
    Ok(())
}
