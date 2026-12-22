//! Phase-2 project, workspace tool, bookmark, app-setting and backup commands.
//! Every command is a thin adapter over `rasd-core` + `rasd-platform`.

use crate::state::AppState;
use rasd_core::backup::{self, BackupEntry};
use rasd_core::bookmarks::{self, Bookmark};
use rasd_core::cache_ops;
use rasd_core::projects::{
    self, ChangeLogPathResult, DeleteResult, HibernateResult, ProjectCoverResult,
    ProjectListResult, ProjectSummary, ProjectWorkspaceData,
};
use rasd_core::workspace_tools::{self, WorkspaceTool};
use rasd_core::{CoreError, CoreResult};
use rusqlite::Connection;
use serde_json::Value;
use std::path::{Path, PathBuf};
use tauri::State;

fn lock_db<'a>(state: &'a State<'_, AppState>) -> Result<std::sync::MutexGuard<'a, Connection>, String> {
    state.db.lock().map_err(|_| "database lock poisoned".to_string())
}

fn err_str<E: std::fmt::Display>(e: E) -> String {
    e.to_string()
}

// ---------------------------------------------------------------------------
// Projects
// ---------------------------------------------------------------------------

#[tauri::command(async)]
pub fn list_projects(state: State<'_, AppState>) -> Result<ProjectListResult, String> {
    let conn = lock_db(&state)?;
    projects::list_projects_summary(&conn, &state.log_root(), &state.paths.covers_dir).map_err(err_str)
}

#[tauri::command]
pub fn create_project(name: String, state: State<'_, AppState>) -> Result<ProjectSummary, String> {
    let conn = lock_db(&state)?;
    projects::create_project(&conn, &state.log_root(), &state.paths.covers_dir, &name).map_err(err_str)
}

#[tauri::command]
pub fn set_project_cover(
    project: String,
    source_path: String,
    state: State<'_, AppState>,
) -> Result<ProjectCoverResult, String> {
    let conn = lock_db(&state)?;
    projects::set_project_cover(
        &conn,
        &state.log_root(),
        &state.paths.covers_dir,
        &project,
        Path::new(source_path.trim()),
    )
    .map_err(err_str)
}

#[tauri::command]
pub fn clear_project_cover(project: String, state: State<'_, AppState>) -> Result<bool, String> {
    let conn = lock_db(&state)?;
    projects::clear_project_cover(&conn, &state.paths.covers_dir, &project).map_err(err_str)
}

#[tauri::command]
pub fn toggle_project_favorite(
    project: String,
    favorite: Option<bool>,
    state: State<'_, AppState>,
) -> Result<bool, String> {
    let conn = lock_db(&state)?;
    projects::toggle_project_favorite(&conn, &project, favorite).map_err(err_str)
}

#[tauri::command]
pub fn hibernate_project(project: String, state: State<'_, AppState>) -> Result<HibernateResult, String> {
    let log_root = state.log_root();
    let proj_dir = log_root.join(project.trim());
    let pre_snap = proj_dir
        .exists()
        .then(|| cache_ops::snapshot_path_for_cache(&proj_dir));
    let result = {
        let conn = lock_db(&state)?;
        projects::hibernate_project(&conn, &log_root, &project).map_err(err_str)?
    };
    state.stop_watcher(&project);
    cache_ops::cleanup_caches_for_deleted_path(
        &state.paths.app_data_dir,
        &proj_dir,
        Some(&project),
        pre_snap.as_ref(),
    );
    Ok(result)
}

#[tauri::command]
pub fn delete_projects(projects: Vec<String>, state: State<'_, AppState>) -> Result<DeleteResult, String> {
    let log_root = state.log_root();
    let pre_snapshots: Vec<(String, PathBuf, cache_ops::CachedPathSnapshot)> = projects
        .iter()
        .filter_map(|name| {
            let dir = log_root.join(name.trim());
            dir.exists()
                .then(|| (name.clone(), dir.clone(), cache_ops::snapshot_path_for_cache(&dir)))
        })
        .collect();
    // Scope the DB guard so watcher threads (which lock the DB inside their
    // callbacks) can finish before `stop_watcher` joins them.
    let result = {
        let conn = lock_db(&state)?;
        let platform = state.platform.clone();
        let result = projects::delete_projects(
            &conn,
            &log_root,
            &state.paths.covers_dir,
            &projects,
            |path| platform.move_to_trash(path).map_err(|e| CoreError::Other(e.to_string())),
        )
        .map_err(err_str)?;
        for name in &result.deleted {
            let _ = bookmarks::delete_scope_bookmarks(&conn, name);
            let _ = workspace_tools::delete_scope_workspace_tools(&conn, name);
        }
        result
    };
    for name in &result.deleted {
        state.stop_watcher(name);
        if let Some((_, dir, snap)) = pre_snapshots.iter().find(|(n, _, _)| n == name) {
            cache_ops::cleanup_caches_for_deleted_path(
                &state.paths.app_data_dir,
                dir,
                Some(name),
                Some(snap),
            );
        } else {
            cache_ops::cleanup_caches_for_deleted_path(
                &state.paths.app_data_dir,
                &log_root.join(name),
                Some(name),
                None,
            );
        }
    }
    Ok(result)
}

#[tauri::command]
pub fn change_log_path(
    new_path: String,
    state: State<'_, AppState>,
) -> Result<ChangeLogPathResult, String> {
    let old_root = state.log_root();
    let result = {
        let conn = lock_db(&state)?;
        projects::change_log_path(
            &conn,
            &state.paths.config_file,
            &old_root,
            &new_path,
            &state.paths.log_root,
        )
        .map_err(err_str)?
    };
    // Never join watcher threads while holding the DB lock: their callbacks may
    // be waiting on it.
    state.stop_all_watchers();
    state.set_log_root(PathBuf::from(&result.log_root));
    Ok(result)
}

#[tauri::command(async)]
pub fn list_project_images(
    project: String,
    limit: Option<usize>,
    state: State<'_, AppState>,
) -> Result<Vec<String>, String> {
    projects::list_project_images(&state.log_root(), &project, limit.unwrap_or(80).clamp(1, 400))
        .map_err(err_str)
}

#[tauri::command(async)]
pub fn get_project_workspace_data(
    project: String,
    state: State<'_, AppState>,
) -> Result<ProjectWorkspaceData, String> {
    let conn = lock_db(&state)?;
    projects::get_project_workspace_data(&conn, &state.log_root(), &state.paths.covers_dir, &project)
        .map_err(err_str)
}

#[tauri::command]
pub fn add_project_specialty(
    project: String,
    tag: String,
    state: State<'_, AppState>,
) -> Result<(), String> {
    let conn = lock_db(&state)?;
    projects::add_project_specialty(&conn, &project, &tag).map_err(err_str)
}

#[tauri::command]
pub fn remove_project_specialty(
    project: String,
    tag: String,
    state: State<'_, AppState>,
) -> Result<bool, String> {
    let conn = lock_db(&state)?;
    projects::remove_project_specialty(&conn, &project, &tag).map_err(err_str)
}

#[tauri::command]
pub fn empty_project_trash(project: String, state: State<'_, AppState>) -> Result<usize, String> {
    let conn = lock_db(&state)?;
    projects::empty_project_trash(&conn, &project).map_err(err_str)
}

#[tauri::command(async)]
pub fn export_project_backup(project: String, state: State<'_, AppState>) -> Result<String, String> {
    let conn = lock_db(&state)?;
    projects::export_project_backup(
        &conn,
        &state.log_root(),
        &state.paths.covers_dir,
        &state.paths.app_data_dir,
        &project,
    )
    .map_err(err_str)
}

#[tauri::command]
pub fn clear_all_relations(state: State<'_, AppState>) -> Result<usize, String> {
    let conn = lock_db(&state)?;
    projects::clear_all_relations(&conn).map_err(err_str)
}

// ---------------------------------------------------------------------------
// Workspace tools
// ---------------------------------------------------------------------------

#[tauri::command(async)]
pub fn list_workspace_tools(scope: String, state: State<'_, AppState>) -> Result<Vec<WorkspaceTool>, String> {
    let conn = lock_db(&state)?;
    workspace_tools::list_workspace_tools(&conn, &scope).map_err(err_str)
}

#[tauri::command(async)]
pub fn list_merged_workspace_tools(
    project: String,
    state: State<'_, AppState>,
) -> Result<Vec<WorkspaceTool>, String> {
    let conn = lock_db(&state)?;
    workspace_tools::list_merged_workspace_tools(&conn, &project).map_err(err_str)
}

#[tauri::command]
pub fn create_workspace_tool(
    scope: String,
    title: String,
    kind: String,
    path: String,
    state: State<'_, AppState>,
) -> Result<WorkspaceTool, String> {
    let conn = lock_db(&state)?;
    workspace_tools::create_workspace_tool(&conn, &scope, &title, &kind, &path).map_err(err_str)
}

#[tauri::command]
pub fn update_workspace_tool(
    id: i64,
    title: String,
    kind: String,
    path: String,
    state: State<'_, AppState>,
) -> Result<WorkspaceTool, String> {
    let conn = lock_db(&state)?;
    workspace_tools::update_workspace_tool(&conn, id, &title, &kind, &path).map_err(err_str)
}

#[tauri::command]
pub fn delete_workspace_tool(id: i64, state: State<'_, AppState>) -> Result<bool, String> {
    let conn = lock_db(&state)?;
    workspace_tools::delete_workspace_tool(&conn, id).map_err(err_str)
}

#[tauri::command]
pub fn import_workspace_tools(
    from_scope: String,
    to_scope: String,
    state: State<'_, AppState>,
) -> Result<usize, String> {
    let conn = lock_db(&state)?;
    workspace_tools::import_workspace_tools(&conn, &from_scope, &to_scope).map_err(err_str)
}

// ---------------------------------------------------------------------------
// Bookmarks
// ---------------------------------------------------------------------------

#[tauri::command(async)]
pub fn list_bookmarks(scope: String, state: State<'_, AppState>) -> Result<Vec<Bookmark>, String> {
    let conn = lock_db(&state)?;
    bookmarks::ensure_default_bookmarks(&conn).map_err(err_str)?;
    bookmarks::list_bookmarks(&conn, &scope).map_err(err_str)
}

#[tauri::command(async)]
pub fn list_all_bookmarks(state: State<'_, AppState>) -> Result<Vec<Bookmark>, String> {
    let conn = lock_db(&state)?;
    bookmarks::ensure_default_bookmarks(&conn).map_err(err_str)?;
    bookmarks::list_all_bookmarks(&conn).map_err(err_str)
}

#[tauri::command]
pub fn create_bookmark(
    title: String,
    kind: String,
    target: String,
    icon: Option<String>,
    color: Option<String>,
    scope: Option<String>,
    state: State<'_, AppState>,
) -> Result<Bookmark, String> {
    let conn = lock_db(&state)?;
    bookmarks::ensure_default_bookmarks(&conn).map_err(err_str)?;
    bookmarks::create_bookmark(
        &conn,
        &title,
        &kind,
        &target,
        icon.as_deref(),
        color.as_deref(),
        scope.as_deref(),
    )
    .map_err(err_str)
}

#[tauri::command]
#[allow(clippy::too_many_arguments)]
pub fn update_bookmark(
    id: String,
    title: Option<String>,
    kind: Option<String>,
    target: Option<String>,
    icon: Option<String>,
    color: Option<String>,
    scope: Option<String>,
    state: State<'_, AppState>,
) -> Result<Bookmark, String> {
    let conn = lock_db(&state)?;
    bookmarks::update_bookmark(
        &conn,
        &id,
        title.as_deref(),
        kind.as_deref(),
        target.as_deref(),
        icon.as_deref(),
        color.as_deref(),
        scope.as_deref(),
    )
    .map_err(err_str)
}

#[tauri::command]
pub fn delete_bookmark(id: String, state: State<'_, AppState>) -> Result<bool, String> {
    let conn = lock_db(&state)?;
    bookmarks::delete_bookmark(&conn, &id).map_err(err_str)
}

#[tauri::command]
pub fn reorder_bookmarks(
    ordered_ids: Vec<String>,
    state: State<'_, AppState>,
) -> Result<Vec<Bookmark>, String> {
    let conn = lock_db(&state)?;
    bookmarks::reorder_bookmarks(&conn, &ordered_ids).map_err(err_str)
}

/// Finds an executable for an app name/path: existing path, PATH lookup, or (on
/// Windows) a bounded search inside `%ProgramFiles%\Autodesk` (AutoCAD installs).
fn resolve_app_executable(target: &str) -> Option<PathBuf> {
    let raw = target.trim();
    if raw.is_empty() {
        return None;
    }
    let direct = PathBuf::from(raw);
    if direct.is_file() {
        return Some(direct);
    }
    #[cfg(windows)]
    let exe_name = if raw.to_ascii_lowercase().ends_with(".exe") {
        raw.to_string()
    } else {
        format!("{raw}.exe")
    };
    #[cfg(not(windows))]
    let exe_name = raw.to_string();

    if let Some(path_var) = std::env::var_os("PATH") {
        for dir in std::env::split_paths(&path_var) {
            let cand = dir.join(&exe_name);
            if cand.is_file() {
                return Some(cand);
            }
        }
    }
    #[cfg(windows)]
    {
        for env_key in ["ProgramFiles", "ProgramFiles(x86)"] {
            if let Some(pf) = std::env::var_os(env_key) {
                let autodesk = PathBuf::from(pf).join("Autodesk");
                if let Ok(rd) = std::fs::read_dir(&autodesk) {
                    for entry in rd.flatten() {
                        let cand = entry.path().join(&exe_name);
                        if cand.is_file() {
                            return Some(cand);
                        }
                    }
                }
            }
        }
    }
    None
}

/// Resolves the native icon / favicon for a bookmark, caches it on disk and stores the
/// `/icon/<file>` or `/favicon/<file>` route in `bookmarks_v1`. Honest `None` when no
/// icon can be produced (UI falls back to the Material symbol).
#[tauri::command(async)]
pub fn resolve_bookmark_icon(
    id: String,
    state: State<'_, AppState>,
) -> Result<Option<Bookmark>, String> {
    let existing = {
        let conn = lock_db(&state)?;
        bookmarks::list_all_bookmarks(&conn)
            .map_err(err_str)?
            .into_iter()
            .find(|b| b.id == id)
    };
    let Some(bm) = existing else {
        return Ok(None);
    };
    if bm.icon_route.is_some() {
        return Ok(Some(bm));
    }
    let route: Option<String> = match bm.kind.as_str() {
        "app" => resolve_app_executable(&bm.target)
            .and_then(|exe| state.platform.cache_app_icon(&exe, 32).ok())
            .and_then(|cached| cached.file_name().map(|n| format!("/icon/{}", n.to_string_lossy()))),
        "url" => state
            .platform
            .cache_favicon(&bm.target)
            .ok()
            .flatten()
            .and_then(|cached| cached.file_name().map(|n| format!("/favicon/{}", n.to_string_lossy()))),
        _ => None,
    };
    let conn = lock_db(&state)?;
    bookmarks::set_bookmark_icon_route(&conn, &id, route.as_deref()).map_err(err_str)
}

// ---------------------------------------------------------------------------
// Generic app settings (workspace tabs, UI prefs, palette config)
// ---------------------------------------------------------------------------

#[tauri::command(async)]
pub fn get_app_setting(key: String, state: State<'_, AppState>) -> Result<Option<String>, String> {
    let key = key.trim();
    if key.is_empty() || key.len() > 128 {
        return Err("invalid app setting key".into());
    }
    let conn = lock_db(&state)?;
    Ok(rasd_core::db::get_app_setting(&conn, key))
}

#[tauri::command(async)]
pub fn set_app_setting(key: String, value: String, state: State<'_, AppState>) -> Result<bool, String> {
    let key = key.trim();
    if key.is_empty() || key.len() > 128 {
        return Err("invalid app setting key".into());
    }
    let conn = lock_db(&state)?;
    rasd_core::db::set_app_setting(&conn, key, &value).map_err(err_str)?;
    Ok(true)
}

// ---------------------------------------------------------------------------
// Backups (export / list / restore)
// ---------------------------------------------------------------------------

#[tauri::command(async)]
pub fn create_app_backup(state: State<'_, AppState>) -> Result<BackupEntry, String> {
    let conn = lock_db(&state)?;
    backup::create_full_backup(
        &conn,
        &state.paths.app_data_dir,
        &state.paths.config_file,
        &state.log_root(),
    )
    .map_err(err_str)
}

#[tauri::command(async)]
pub fn list_app_backups(state: State<'_, AppState>) -> Result<Vec<BackupEntry>, String> {
    Ok(backup::list_backups(&state.paths.app_data_dir))
}

fn atomic_copy_file(src: &Path, dst: &Path) -> std::io::Result<()> {
    let mut part = dst.as_os_str().to_os_string();
    part.push(format!(".part.{}", std::process::id()));
    let part_path = PathBuf::from(part);
    std::fs::copy(src, &part_path)?;
    if let Err(e) = std::fs::rename(&part_path, dst) {
        let _ = std::fs::remove_file(&part_path);
        return Err(e);
    }
    Ok(())
}

/// Restores a full backup folder over the live database/config/covers.
/// Returns the parsed manifest on success.
#[tauri::command(async)]
pub fn restore_app_backup(path: String, state: State<'_, AppState>) -> Result<Value, String> {
    let dir = PathBuf::from(path.trim());
    let manifest = backup::validate_full_backup(&dir).map_err(err_str)?;

    // Stop project watchers BEFORE locking the DB so watcher callbacks cannot
    // deadlock or run against the temporary in-memory placeholder connection.
    state.stop_all_watchers();

    // Swap out the live connection so the DB file can be replaced safely.
    let mut guard = lock_db(&state)?;
    let placeholder = Connection::open_in_memory().map_err(err_str)?;
    let old = std::mem::replace(&mut *guard, placeholder);
    drop(old);

    let restore_result: CoreResult<()> = (|| {
        let db_file = &state.paths.db_file;
        atomic_copy_file(&dir.join("office_index.db"), db_file)?;
        for suffix in ["-wal", "-shm"] {
            let mut side = db_file.as_os_str().to_os_string();
            side.push(suffix);
            let side_path = PathBuf::from(side);
            if side_path.exists() {
                let _ = std::fs::remove_file(side_path);
            }
        }
        let backup_config = dir.join("config.json");
        if backup_config.is_file() {
            atomic_copy_file(&backup_config, &state.paths.config_file)?;
        }
        let backup_covers = dir.join("project_covers");
        if backup_covers.is_dir() {
            std::fs::create_dir_all(&state.paths.covers_dir)?;
            for entry in std::fs::read_dir(&backup_covers)?.flatten() {
                let p = entry.path();
                if p.is_file() {
                    if let Some(name) = p.file_name() {
                        let _ = std::fs::copy(&p, state.paths.covers_dir.join(name));
                    }
                }
            }
        }
        let reopened = rasd_core::db::open(db_file)?;
        *guard = reopened;
        Ok(())
    })();

    match restore_result {
        Ok(()) => {
            drop(guard);
            // Refresh the in-memory LOG root from the restored config.
            let resolved = rasd_core::config::resolve_log_root(
                &state.paths.config_file,
                &state.paths.log_root,
            );
            state.set_log_root(resolved);
            Ok(manifest)
        }
        Err(e) => {
            // Best-effort recovery: reopen whatever DB file exists now.
            if let Ok(reopened) = rasd_core::db::open(&state.paths.db_file) {
                *guard = reopened;
            }
            Err(format!("restore failed: {e}"))
        }
    }
}
