//! Phase-3 explorer commands: parallel indexing, debounced watcher, file operations,
//! recycle bin, multi-tags, folder specialties, collections, preview and project map.
//! Thin adapters over `rasd-core` + `rasd-platform`.

use crate::state::AppState;
use rasd_core::cache_ops::{self, CachedPathSnapshot};
use rasd_core::collections::{
    self, ExplorerItem, ExplorerOverview, PreviewDetails, ProjectMap,
};
use rasd_core::file_ops::{
    self, FavoriteOutcome, FileOpOutcome, ProjectViewState, ProjectViewStateInput, RenameOutcome,
};
use rasd_core::indexer::{self, ProjectWatcher, ScanProgress, ScanReport};
use rasd_core::log_map;
use rasd_core::resource_policy::compute_resource_policy;
use rasd_core::tags::{self, FolderSpecialtiesMatrix, TagStat};
use rusqlite::Connection;
use serde::Serialize;
use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Condvar, Mutex, MutexGuard, OnceLock};
use tauri::{AppHandle, Emitter, Manager, State};

struct InFlightScan {
    result: Mutex<Option<Result<ScanReport, String>>>,
    cvar: Condvar,
}

static IN_FLIGHT_SCANS: OnceLock<Mutex<HashMap<String, Arc<InFlightScan>>>> = OnceLock::new();

fn in_flight_scans() -> &'static Mutex<HashMap<String, Arc<InFlightScan>>> {
    IN_FLIGHT_SCANS.get_or_init(|| Mutex::new(HashMap::new()))
}

struct InFlightScanGuard {
    key: String,
    slot: Arc<InFlightScan>,
    completed: bool,
}

impl InFlightScanGuard {
    fn finish(mut self, res: Result<ScanReport, String>) -> Result<ScanReport, String> {
        if let Ok(mut map) = in_flight_scans().lock() {
            map.remove(&self.key);
        }
        if let Ok(mut guard) = self.slot.result.lock() {
            *guard = Some(res.clone());
        }
        self.slot.cvar.notify_all();
        self.completed = true;
        res
    }
}

impl Drop for InFlightScanGuard {
    fn drop(&mut self) {
        if !self.completed {
            if let Ok(mut map) = in_flight_scans().lock() {
                map.remove(&self.key);
            }
            if let Ok(mut guard) = self.slot.result.lock() {
                if guard.is_none() {
                    *guard = Some(Err("scan cancelled".to_string()));
                }
            }
            self.slot.cvar.notify_all();
        }
    }
}

fn lock_db<'a>(state: &'a State<'_, AppState>) -> Result<MutexGuard<'a, Connection>, String> {
    state.db.lock().map_err(|_| "database lock poisoned".to_string())
}

fn err_str<E: std::fmt::Display>(e: E) -> String {
    e.to_string()
}

/// Payload emitted on `rasd://project-files-changed` after a watch-triggered or manual scan.
#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
struct FilesChangedPayload {
    project: String,
    kind: &'static str,
    report: Option<ScanReport>,
    paths: Vec<String>,
    at: String,
    error: Option<String>,
}

/// Payload emitted on `rasd://scan-progress` while indexing.
#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
struct ScanProgressPayload {
    project: String,
    root: String,
    scanned: usize,
}

// ---------------------------------------------------------------------------
// Indexing + watcher
// ---------------------------------------------------------------------------

#[tauri::command]
pub async fn scan_project_files(app: AppHandle, project: String) -> Result<ScanReport, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<AppState>();
        let log_root = state.log_root();
        let scope = file_ops::project_scope(&project, &log_root).map_err(err_str)?;
        let scan_key = scope.project.to_lowercase();

        // Deduplicate concurrent scans for the same project (e.g. multiple tabs at startup).
        let (existing_waiter, own_slot) = {
            let mut map = in_flight_scans()
                .lock()
                .map_err(|_| "scan registry poisoned".to_string())?;
            if let Some(slot) = map.get(&scan_key) {
                (Some(Arc::clone(slot)), None)
            } else {
                let slot = Arc::new(InFlightScan {
                    result: Mutex::new(None),
                    cvar: Condvar::new(),
                });
                map.insert(scan_key.clone(), Arc::clone(&slot));
                (None, Some(slot))
            }
        };

        if let Some(waiter) = existing_waiter {
            let mut guard = waiter
                .result
                .lock()
                .map_err(|_| "scan waiter poisoned".to_string())?;
            while guard.is_none() {
                guard = waiter
                    .cvar
                    .wait(guard)
                    .map_err(|_| "scan waiter poisoned".to_string())?;
            }
            return guard
                .clone()
                .unwrap_or_else(|| Err("scan result missing".to_string()));
        }

        let guard = InFlightScanGuard {
            key: scan_key,
            slot: own_slot.expect("own_slot present when no existing waiter"),
            completed: false,
        };

        let _scan_busy = crate::state::BusyGuard::enter(&state.active_scans);
        let policy = compute_resource_policy();
        let progress_handle = app.clone();
        let progress_project = scope.project.clone();
        let progress_root = scope.root_str.clone();
        let on_progress = move |p: ScanProgress| {
            let _ = progress_handle.emit(
                "rasd://scan-progress",
                ScanProgressPayload {
                    project: progress_project.clone(),
                    root: progress_root.clone(),
                    scanned: p.scanned,
                },
            );
        };
        let outcome: Result<ScanReport, String> = (|| {
            let walked =
                indexer::walk_project_files(&scope.project, &scope.root, &policy, Some(&on_progress))
                    .map_err(err_str)?;
            let report = {
                let conn = state
                    .db
                    .lock()
                    .map_err(|_| "database lock poisoned".to_string())?;
                indexer::apply_walked_project(&conn, walked).map_err(err_str)?
            };
            let _ = app.emit(
                "rasd://project-files-changed",
                FilesChangedPayload {
                    project: scope.project.clone(),
                    kind: "scan",
                    report: Some(report.clone()),
                    paths: Vec::new(),
                    at: file_ops::now_secs_stamp(),
                    error: None,
                },
            );
            Ok(report)
        })();
        guard.finish(outcome)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn start_project_watch(app: AppHandle, project: String) -> Result<(), String> {
    let state = app.state::<AppState>();
    let log_root = state.log_root();
    let scope = file_ops::project_scope(&project, &log_root).map_err(err_str)?;
    let policy = compute_resource_policy();
    let project_name = scope.project.clone();
    let root = scope.root.clone();

    // Replace any existing watcher for the same project.
    state.stop_watcher(&project_name);

    let callback_app = app.clone();
    let callback_project = project_name.clone();
    let callback_policy = policy.clone();
    let watcher = ProjectWatcher::start(&project_name, &root, &policy, move |batch| {
        let state = callback_app.state::<AppState>();
        let log_root = state.log_root();
        let root_now = match file_ops::project_scope(&callback_project, &log_root) {
            Ok(sc) => sc.root,
            Err(e) => {
                let _ = callback_app.emit(
                    "rasd://project-files-changed",
                    FilesChangedPayload {
                        project: callback_project.clone(),
                        kind: "watch",
                        report: None,
                        paths: batch.paths,
                        at: batch.at,
                        error: Some(e.to_string()),
                    },
                );
                return;
            }
        };
        let scan_result = indexer::walk_project_files(&callback_project, &root_now, &callback_policy, None)
            .and_then(|walked| {
                let conn = state
                    .db
                    .lock()
                    .map_err(|_| rasd_core::CoreError::Other("database lock poisoned".into()))?;
                indexer::apply_walked_project(&conn, walked)
            });
        match scan_result {
            Ok(report) => {
                let _ = callback_app.emit(
                    "rasd://project-files-changed",
                    FilesChangedPayload {
                        project: callback_project.clone(),
                        kind: "watch",
                        report: Some(report),
                        paths: batch.paths,
                        at: batch.at,
                        error: None,
                    },
                );
            }
            Err(e) => {
                let _ = callback_app.emit(
                    "rasd://project-files-changed",
                    FilesChangedPayload {
                        project: callback_project.clone(),
                        kind: "watch",
                        report: None,
                        paths: batch.paths,
                        at: batch.at,
                        error: Some(e.to_string()),
                    },
                );
            }
        }
    })
    .map_err(err_str)?;

    let state = app.state::<AppState>();
    if let Ok(mut guard) = state.watchers.lock() {
        if let Some(previous) = guard.insert(project_name, watcher) {
            drop(previous);
        }
    }
    Ok(())
}

#[tauri::command]
pub fn stop_project_watch(project: String, state: State<'_, AppState>) -> Result<(), String> {
    let trimmed = project.trim().to_string();
    state.stop_watcher(&trimmed);
    if trimmed != project {
        state.stop_watcher(&project);
    }
    Ok(())
}

// ---------------------------------------------------------------------------
// Collections + preview + map
// ---------------------------------------------------------------------------

#[tauri::command(async)]
pub fn list_explorer_items(
    project: String,
    collection: String,
    current_rel: Option<String>,
    scope: Option<String>,
    date: Option<String>,
    limit: Option<usize>,
    state: State<'_, AppState>,
) -> Result<Vec<ExplorerItem>, String> {
    let conn = lock_db(&state)?;
    collections::list_collection_items(
        &conn,
        &state.log_root(),
        &project,
        &collection,
        current_rel.as_deref(),
        scope.as_deref(),
        date.as_deref(),
        limit,
    )
    .map_err(err_str)
}

#[tauri::command(async)]
pub fn get_item_preview(
    project: String,
    path: String,
    state: State<'_, AppState>,
) -> Result<PreviewDetails, String> {
    let conn = lock_db(&state)?;
    collections::get_item_preview(&conn, &state.log_root(), &project, &path).map_err(err_str)
}

#[tauri::command(async)]
pub fn get_explorer_overview(
    project: String,
    state: State<'_, AppState>,
) -> Result<ExplorerOverview, String> {
    let conn = lock_db(&state)?;
    collections::get_explorer_overview(&conn, &state.log_root(), &project).map_err(err_str)
}

#[tauri::command(async)]
pub fn get_project_map(project: String, state: State<'_, AppState>) -> Result<ProjectMap, String> {
    let conn = lock_db(&state)?;
    collections::get_project_map(&conn, &state.log_root(), &project).map_err(err_str)
}

// ---------------------------------------------------------------------------
// Tags + folder specialties
// ---------------------------------------------------------------------------

#[tauri::command(async)]
pub fn get_project_tags(project: String, state: State<'_, AppState>) -> Result<Vec<TagStat>, String> {
    let conn = lock_db(&state)?;
    tags::project_tag_stats(&conn, &project, &state.log_root()).map_err(err_str)
}

#[tauri::command(async)]
pub fn apply_tags_to_paths(
    project: String,
    paths: Vec<String>,
    tags_in: Vec<String>,
    state: State<'_, AppState>,
) -> Result<usize, String> {
    let conn = lock_db(&state)?;
    tags::apply_tags_to_paths(&conn, &project, &state.log_root(), &paths, &tags_in).map_err(err_str)
}

#[tauri::command(async)]
pub fn set_project_tags(
    project: String,
    tags_in: Vec<String>,
    state: State<'_, AppState>,
) -> Result<Vec<String>, String> {
    let conn = lock_db(&state)?;
    tags::set_project_tags(&conn, &project, &state.log_root(), &tags_in).map_err(err_str)
}

#[tauri::command(async)]
pub fn get_folder_specialties_matrix(
    project: String,
    state: State<'_, AppState>,
) -> Result<FolderSpecialtiesMatrix, String> {
    let conn = lock_db(&state)?;
    tags::folder_specialties_matrix(&conn, &project, &state.log_root()).map_err(err_str)
}

#[tauri::command(async)]
pub fn add_folder_specialty(
    project: String,
    tag: String,
    state: State<'_, AppState>,
) -> Result<String, String> {
    let conn = lock_db(&state)?;
    tags::add_folder_specialty(&conn, &project, &tag).map_err(err_str)
}

#[tauri::command(async)]
pub fn set_folder_specialties(
    project: String,
    rel_paths: Vec<String>,
    tags_in: Vec<String>,
    state: State<'_, AppState>,
) -> Result<usize, String> {
    let conn = lock_db(&state)?;
    tags::set_folder_specialties(&conn, &project, &state.log_root(), &rel_paths, &tags_in)
        .map_err(err_str)
}

#[tauri::command(async)]
pub fn remove_folder_specialty(
    project: String,
    tag: String,
    state: State<'_, AppState>,
) -> Result<bool, String> {
    let conn = lock_db(&state)?;
    tags::remove_folder_specialty(&conn, &project, &tag).map_err(err_str)
}

// ---------------------------------------------------------------------------
// File operations + recycle bin + favorites
// ---------------------------------------------------------------------------

#[tauri::command(async)]
pub fn toggle_item_favorite(
    project: String,
    paths: Vec<String>,
    favorite: Option<bool>,
    state: State<'_, AppState>,
) -> Result<FavoriteOutcome, String> {
    let conn = lock_db(&state)?;
    file_ops::toggle_favorite(&conn, &project, &state.log_root(), &paths, favorite).map_err(err_str)
}

#[tauri::command(async)]
pub fn create_folder(
    project: String,
    target_rel: String,
    name: String,
    state: State<'_, AppState>,
) -> Result<FileOpOutcome, String> {
    let outcome = {
        let conn = lock_db(&state)?;
        file_ops::create_folder(&conn, &project, &state.log_root(), &target_rel, &name)
            .map_err(err_str)?
    };
    if outcome.completed > 0 {
        log_map::invalidate_log_map_cache(&state.paths.app_data_dir, Some(&project));
    }
    Ok(outcome)
}

#[tauri::command(async)]
pub fn add_external_files(
    project: String,
    target_rel: String,
    sources: Vec<String>,
    state: State<'_, AppState>,
) -> Result<FileOpOutcome, String> {
    let outcome = {
        let conn = lock_db(&state)?;
        file_ops::add_external_files(&conn, &project, &state.log_root(), &target_rel, &sources)
            .map_err(err_str)?
    };
    if outcome.completed > 0 {
        log_map::invalidate_log_map_cache(&state.paths.app_data_dir, Some(&project));
    }
    Ok(outcome)
}

#[tauri::command(async)]
pub fn copy_move_items(
    project: String,
    paths: Vec<String>,
    target_rel: String,
    cut: bool,
    state: State<'_, AppState>,
) -> Result<FileOpOutcome, String> {
    let log_root = state.log_root();
    let app_data = state.paths.app_data_dir.clone();
    // Snapshot source paths before moving so path-keyed caches can be migrated.
    let pre_snapshots: Vec<(PathBuf, CachedPathSnapshot)> = if cut {
        file_ops::project_scope(&project, &log_root)
            .ok()
            .map(|scope| {
                paths
                    .iter()
                    .filter_map(|p| file_ops::resolve_existing_in_project(&scope, p).ok())
                    .map(|(abs, _)| {
                        let snap = cache_ops::snapshot_path_for_cache(&abs);
                        (abs, snap)
                    })
                    .collect()
            })
            .unwrap_or_default()
    } else {
        Vec::new()
    };

    let outcome = {
        let conn = lock_db(&state)?;
        file_ops::copy_or_move_items(
            &conn,
            &app_data,
            &project,
            &log_root,
            &paths,
            &target_rel,
            cut,
        )
        .map_err(err_str)?
    };

    if outcome.completed > 0 {
        if cut && !pre_snapshots.is_empty() {
            for (old_abs, snap) in &pre_snapshots {
                if old_abs.exists() {
                    continue; // source was skipped/failed to move
                }
                let matched_new = outcome.paths.iter().find(|new_p| {
                    Path::new(new_p).file_name() == old_abs.file_name()
                });
                if let Some(new_p) = matched_new {
                    cache_ops::migrate_caches_for_moved_path(
                        &app_data,
                        old_abs,
                        Path::new(new_p),
                        Some(&project),
                        Some(&project),
                        Some(snap),
                    );
                } else {
                    cache_ops::cleanup_caches_for_deleted_path(
                        &app_data,
                        old_abs,
                        Some(&project),
                        Some(snap),
                    );
                }
            }
        }
        log_map::invalidate_log_map_cache(&app_data, Some(&project));
    }
    Ok(outcome)
}

#[tauri::command(async)]
pub fn rename_item(
    project: String,
    path: String,
    new_name: String,
    state: State<'_, AppState>,
) -> Result<RenameOutcome, String> {
    let log_root = state.log_root();
    let app_data = state.paths.app_data_dir.clone();
    let pre_snap = file_ops::project_scope(&project, &log_root)
        .ok()
        .and_then(|scope| file_ops::resolve_existing_in_project(&scope, &path).ok())
        .map(|(abs, _)| cache_ops::snapshot_path_for_cache(&abs));

    let outcome = {
        let conn = lock_db(&state)?;
        file_ops::rename_item(
            &conn,
            &app_data,
            &project,
            &log_root,
            &path,
            &new_name,
        )
        .map_err(err_str)?
    };

    cache_ops::migrate_caches_for_moved_path(
        &app_data,
        Path::new(&outcome.old_path),
        Path::new(&outcome.new_path),
        Some(&project),
        Some(&project),
        pre_snap.as_ref(),
    );
    Ok(outcome)
}

#[tauri::command(async)]
pub fn soft_delete_items(
    project: String,
    paths: Vec<String>,
    state: State<'_, AppState>,
) -> Result<FileOpOutcome, String> {
    let log_root = state.log_root();
    let app_data = state.paths.app_data_dir.clone();
    let pre_snapshots: Vec<(PathBuf, CachedPathSnapshot)> =
        file_ops::project_scope(&project, &log_root)
            .ok()
            .map(|scope| {
                paths
                    .iter()
                    .filter_map(|p| file_ops::resolve_existing_in_project(&scope, p).ok())
                    .map(|(abs, _)| {
                        let snap = cache_ops::snapshot_path_for_cache(&abs);
                        (abs, snap)
                    })
                    .collect()
            })
            .unwrap_or_default();

    let outcome = {
        let conn = lock_db(&state)?;
        file_ops::soft_delete_items(
            &conn,
            &app_data,
            &project,
            &log_root,
            &paths,
        )
        .map_err(err_str)?
    };

    if outcome.completed > 0 {
        for (old_abs, snap) in &pre_snapshots {
            if !old_abs.exists() {
                cache_ops::cleanup_caches_for_deleted_path(
                    &app_data,
                    old_abs,
                    Some(&project),
                    Some(snap),
                );
            }
        }
        log_map::invalidate_log_map_cache(&app_data, Some(&project));
    }
    Ok(outcome)
}

#[tauri::command(async)]
pub fn restore_recycled_items(
    project: String,
    bin_paths: Vec<String>,
    state: State<'_, AppState>,
) -> Result<FileOpOutcome, String> {
    let outcome = {
        let conn = lock_db(&state)?;
        file_ops::restore_recycled_items(&conn, &project, &state.log_root(), &bin_paths)
            .map_err(err_str)?
    };
    if outcome.completed > 0 {
        log_map::invalidate_log_map_cache(&state.paths.app_data_dir, Some(&project));
    }
    Ok(outcome)
}

#[tauri::command(async)]
pub fn empty_recycle_bin_items(
    project: String,
    bin_paths: Option<Vec<String>>,
    state: State<'_, AppState>,
) -> Result<FileOpOutcome, String> {
    let app_data = state.paths.app_data_dir.clone();
    let pre_snapshots: Vec<(PathBuf, CachedPathSnapshot)> = bin_paths
        .as_deref()
        .unwrap_or(&[])
        .iter()
        .map(PathBuf::from)
        .filter(|p| p.exists())
        .map(|p| {
            let snap = cache_ops::snapshot_path_for_cache(&p);
            (p, snap)
        })
        .collect();

    let outcome = {
        let conn = lock_db(&state)?;
        file_ops::empty_recycle_bin(
            &conn,
            &app_data,
            &project,
            bin_paths.as_deref(),
        )
        .map_err(err_str)?
    };

    if outcome.completed > 0 {
        for (bin_path, snap) in &pre_snapshots {
            if !bin_path.exists() {
                cache_ops::cleanup_caches_for_deleted_path(
                    &app_data,
                    bin_path,
                    Some(&project),
                    Some(snap),
                );
            }
        }
        log_map::invalidate_log_map_cache(&app_data, Some(&project));
    }
    Ok(outcome)
}

/// Opens a project file/folder through the OS (or reveals it), then records the
/// open in SQLite only after the OS call succeeded and only for regular files.
#[tauri::command(async)]
pub fn open_file_record(
    project: String,
    path: String,
    action: Option<String>,
    state: State<'_, AppState>,
) -> Result<Option<String>, String> {
    let log_root = state.log_root();
    let scope = file_ops::project_scope(&project, &log_root).map_err(err_str)?;
    let (abs, _) = file_ops::resolve_existing_in_project(&scope, &path).map_err(err_str)?;
    let act = action.unwrap_or_else(|| "open".to_string());
    let abs_str = abs.to_string_lossy().to_string();
    if act.eq_ignore_ascii_case("reveal") {
        state
            .platform
            .reveal_in_file_manager(&abs)
            .map_err(|e| e.to_string())?;
        return Ok(None);
    }
    state
        .platform
        .open_external(&abs_str)
        .map_err(|e| e.to_string())?;
    if abs.is_dir() {
        return Ok(None);
    }
    let conn = lock_db(&state)?;
    let recorded =
        file_ops::record_file_open(&conn, &scope.project, &log_root, &path).map_err(err_str)?;
    Ok(Some(recorded))
}

/// Sends a project file to the OS default printer through the platform "print" verb.
#[tauri::command(async)]
pub fn print_explorer_item(
    project: String,
    path: String,
    state: State<'_, AppState>,
) -> Result<bool, String> {
    let log_root = state.log_root();
    let scope = file_ops::project_scope(&project, &log_root).map_err(err_str)?;
    let (abs, _) = file_ops::resolve_existing_in_project(&scope, &path).map_err(err_str)?;
    if abs.is_dir() {
        return Err("لا يمكن طباعة مجلد.".to_string());
    }
    state
        .platform
        .print_file(&abs)
        .map_err(|e| e.to_string())?;
    Ok(true)
}

#[tauri::command(async)]
pub fn delete_activity_log(
    project: String,
    ids: Option<Vec<i64>>,
    clear_all: Option<bool>,
    state: State<'_, AppState>,
) -> Result<usize, String> {
    let conn = lock_db(&state)?;
    file_ops::delete_activity_log(
        &conn,
        &project,
        ids.as_deref(),
        clear_all.unwrap_or(false),
    )
    .map_err(err_str)
}

// ---------------------------------------------------------------------------
// Persisted view state
// ---------------------------------------------------------------------------

#[tauri::command(async)]
pub fn get_view_state(
    project: String,
    state: State<'_, AppState>,
) -> Result<ProjectViewState, String> {
    let conn = lock_db(&state)?;
    file_ops::load_view_state(&conn, &project).map_err(err_str)
}

#[tauri::command(async)]
pub fn save_view_state(
    input: ProjectViewStateInput,
    state: State<'_, AppState>,
) -> Result<ProjectViewState, String> {
    let conn = lock_db(&state)?;
    file_ops::save_view_state(&conn, &input).map_err(err_str)
}
