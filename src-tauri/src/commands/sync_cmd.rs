//! Phase-6 Selective Backup & Smart Import commands with live progress events,
//! safe cancellation and automatic background rescan of imported projects.

use crate::state::AppState;
use rasd_core::file_ops;
use rasd_core::indexer;
use rasd_core::resource_policy::compute_resource_policy;
use rasd_core::sync_ops::{
    self, ExportResult, ExportSelection, ExportTree, ImportInspection, ImportOptions, ImportResult,
    ImportSelection, SyncExportOptions, SyncProgress,
};
use serde::Serialize;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use tauri::{AppHandle, Emitter, Manager, State};

fn err_str<E: std::fmt::Display>(e: E) -> String {
    e.to_string()
}

/// Cleans up a running sync job's cancel flag and kind on every exit path.
struct SyncJobGuard<'a> {
    state: &'a AppState,
    job_id: String,
}

impl Drop for SyncJobGuard<'_> {
    fn drop(&mut self) {
        if let Ok(mut jobs) = self.state.sync_jobs.lock() {
            jobs.remove(&self.job_id);
        }
        if let Ok(mut kinds) = self.state.sync_job_kinds.lock() {
            kinds.remove(&self.job_id);
        }
    }
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
struct SyncProgressPayload {
    job_id: String,
    #[serde(flatten)]
    progress: SyncProgress,
}

fn resolve_zip_path(app_data: &Path, raw: &str) -> Result<PathBuf, String> {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return Err("ZIP path must not be empty.".into());
    }
    let p = PathBuf::from(trimmed);
    if p.is_absolute() {
        return Ok(p);
    }
    if p.components()
        .any(|c| matches!(c, std::path::Component::ParentDir))
    {
        return Err("Relative ZIP path must not contain '..'.".into());
    }
    let from_exports = app_data.join("exports").join(&p);
    if from_exports.is_file() {
        Ok(from_exports)
    } else {
        Ok(p)
    }
}

/// Lists project/file tree available for selective export.
#[tauri::command]
pub fn sync_export_tree(
    state: State<'_, AppState>,
    project: Option<String>,
) -> Result<ExportTree, String> {
    let log_root = state.log_root();
    let project = project
        .map(|p| p.trim().to_string())
        .filter(|p| !p.is_empty());
    let conn = state
        .db
        .lock()
        .map_err(|_| "database lock poisoned".to_string())?;
    sync_ops::build_export_tree(&conn, &log_root, project.as_deref()).map_err(err_str)
}

/// Lists previously produced export archives in `APP_DATA_DIR/exports/`
/// (newest first) so the Smart Import tab can offer them directly.
#[tauri::command]
pub fn sync_list_exports(state: State<'_, AppState>) -> Vec<String> {
    let dir = state.paths.app_data_dir.join("exports");
    let mut entries: Vec<(std::time::SystemTime, String)> = Vec::new();
    if let Ok(rd) = std::fs::read_dir(&dir) {
        for entry in rd.flatten() {
            let path = entry.path();
            if !path.is_file() {
                continue;
            }
            let is_zip = path
                .extension()
                .map(|e| e.to_string_lossy().eq_ignore_ascii_case("zip"))
                .unwrap_or(false);
            if !is_zip {
                continue;
            }
            let modified = entry
                .metadata()
                .and_then(|m| m.modified())
                .unwrap_or(std::time::SystemTime::UNIX_EPOCH);
            entries.push((modified, path.to_string_lossy().to_string()));
        }
    }
    entries.sort_by(|a, b| b.0.cmp(&a.0).then_with(|| a.1.cmp(&b.1)));
    entries.into_iter().map(|(_, p)| p).collect()
}

/// Cancels a running export/import job (safe: archives are written to a
/// staging file and partial output is discarded).
#[tauri::command]
pub fn sync_cancel(state: State<'_, AppState>, job_id: String) -> Result<bool, String> {
    let flag = state
        .sync_jobs
        .lock()
        .map_err(|_| "job lock poisoned".to_string())?
        .get(&job_id)
        .cloned();
    if let Some(flag) = flag {
        flag.store(true, Ordering::SeqCst);
        Ok(true)
    } else {
        Ok(false)
    }
}

/// Runs Selective Export on a blocking worker, emitting `rasd://sync-progress`.
#[tauri::command]
pub async fn sync_export(
    app: AppHandle,
    job_id: String,
    selection: ExportSelection,
    options: SyncExportOptions,
    password: Option<String>,
) -> Result<ExportResult, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<AppState>();
        let log_root = state.log_root();
        let app_data = state.paths.app_data_dir.clone();
        let cancel = Arc::new(AtomicBool::new(false));
        {
            let mut jobs = state
                .sync_jobs
                .lock()
                .map_err(|_| "job lock poisoned".to_string())?;
            jobs.insert(job_id.clone(), cancel.clone());
        }
        if let Ok(mut kinds) = state.sync_job_kinds.lock() {
            kinds.insert(job_id.clone(), "export".to_string());
        }
        let _job_guard = SyncJobGuard {
            state: &state,
            job_id: job_id.clone(),
        };

        let progress_app = app.clone();
        let progress_job = job_id.clone();
        let on_progress = move |p: SyncProgress| {
            let _ = progress_app.emit(
                "rasd://sync-progress",
                SyncProgressPayload {
                    job_id: progress_job.clone(),
                    progress: p,
                },
            );
        };

        let result = {
            let conn = state
                .db
                .lock()
                .map_err(|_| "database lock poisoned".to_string())?;
            sync_ops::export_selective(
                &conn,
                &log_root,
                &app_data,
                &selection,
                &options,
                password.as_deref(),
                Some(&on_progress),
                Some(cancel.as_ref()),
            )
            .map_err(err_str)
        };

        result
    })
    .await
    .map_err(|e| e.to_string())?
}

/// Inspects a RASD sync ZIP before import (Zip-Slip guarded, conflict statuses,
/// metadata summary). Relative names resolve inside `APP_DATA_DIR/exports/`.
#[tauri::command]
pub fn sync_inspect_zip(
    state: State<'_, AppState>,
    zip_path: String,
) -> Result<ImportInspection, String> {
    let log_root = state.log_root();
    let zip = resolve_zip_path(&state.paths.app_data_dir, &zip_path)?;
    if !zip.is_file() {
        return Err(format!("ZIP archive not found: {}", zip.display()));
    }
    let conn = state
        .db
        .lock()
        .map_err(|_| "database lock poisoned".to_string())?;
    sync_ops::inspect_import_zip(&conn, &log_root, &zip).map_err(err_str)
}

/// Runs Smart Import on a blocking worker, emitting `rasd://sync-progress`,
/// then rescans imported projects on a background thread.
#[tauri::command]
pub async fn sync_import(
    app: AppHandle,
    job_id: String,
    zip_path: String,
    selection: ImportSelection,
    options: ImportOptions,
) -> Result<ImportResult, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<AppState>();
        let log_root = state.log_root();
        let app_data = state.paths.app_data_dir.clone();
        let zip = resolve_zip_path(&app_data, &zip_path)?;
        if !zip.is_file() {
            return Err(format!("ZIP archive not found: {}", zip.display()));
        }
        let cancel = Arc::new(AtomicBool::new(false));
        {
            let mut jobs = state
                .sync_jobs
                .lock()
                .map_err(|_| "job lock poisoned".to_string())?;
            jobs.insert(job_id.clone(), cancel.clone());
        }
        if let Ok(mut kinds) = state.sync_job_kinds.lock() {
            kinds.insert(job_id.clone(), "import".to_string());
        }
        let _job_guard = SyncJobGuard {
            state: &state,
            job_id: job_id.clone(),
        };

        let progress_app = app.clone();
        let progress_job = job_id.clone();
        let on_progress = move |p: SyncProgress| {
            let _ = progress_app.emit(
                "rasd://sync-progress",
                SyncProgressPayload {
                    job_id: progress_job.clone(),
                    progress: p,
                },
            );
        };

        let result = {
            let conn = state
                .db
                .lock()
                .map_err(|_| "database lock poisoned".to_string())?;
            sync_ops::import_selective_zip(
                &conn,
                &log_root,
                &app_data,
                &zip,
                &selection,
                &options,
                Some(&on_progress),
                Some(cancel.as_ref()),
            )
            .map_err(err_str)
        };

        if let Ok(res) = &result {
            // 3) Automatic background rescan of imported projects.
            let rescan_app = app.clone();
            let projects = res.projects.clone();
            let _ = std::thread::Builder::new()
                .name("rasd-sync-rescan".into())
                .spawn(move || {
                    let state = rescan_app.state::<AppState>();
                    let _scan_busy = crate::state::BusyGuard::enter(&state.active_scans);
                    let log_root = state.log_root();
                    let policy = compute_resource_policy();
                    for project in &projects {
                        if state.bg_stop.load(Ordering::SeqCst) {
                            break;
                        }
                        let scope = match file_ops::project_scope(project, &log_root) {
                            Ok(sc) => sc,
                            Err(e) => {
                                let _ = rescan_app.emit(
                                    "rasd://project-files-changed",
                                    serde_json::json!({
                                        "project": project,
                                        "kind": "sync-import",
                                        "report": null,
                                        "paths": [],
                                        "at": file_ops::now_secs_stamp(),
                                        "error": e.to_string(),
                                    }),
                                );
                                continue;
                            }
                        };
                        let scan_result = match state.db.lock() {
                            Ok(conn) => indexer::scan_project(
                                &conn,
                                &scope.project,
                                &scope.root,
                                &policy,
                                None,
                            ),
                            Err(_) => Err(rasd_core::CoreError::Other(
                                "database lock poisoned".into(),
                            )),
                        };
                        match scan_result {
                            Ok(report) => {
                                let _ = rescan_app.emit(
                                    "rasd://project-files-changed",
                                    serde_json::json!({
                                        "project": scope.project,
                                        "kind": "sync-import",
                                        "report": report,
                                        "paths": [],
                                        "at": file_ops::now_secs_stamp(),
                                        "error": null,
                                    }),
                                );
                            }
                            Err(e) => {
                                let _ = rescan_app.emit(
                                    "rasd://project-files-changed",
                                    serde_json::json!({
                                        "project": scope.project,
                                        "kind": "sync-import",
                                        "report": null,
                                        "paths": [],
                                        "at": file_ops::now_secs_stamp(),
                                        "error": e.to_string(),
                                    }),
                                );
                            }
                        }
                    }
                    let _ = rescan_app.emit(
                        "rasd://sync-rescan-done",
                        serde_json::json!({ "projects": projects }),
                    );
                });
        }
        result
    })
    .await
    .map_err(|e| e.to_string())?
}
