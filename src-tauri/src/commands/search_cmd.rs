//! Phase-4 instant search commands: native FTS5 search, persisted per-project
//! search state, saved searches and the last-20 history. Thin adapters over
//! `rasd_core::search`.

use crate::state::AppState;
use rasd_core::search::{
    self, ProjectSearchState, SavedSearch, SearchHistoryItem, SearchResponse,
};
use rusqlite::Connection;
use std::sync::MutexGuard;
use tauri::State;

fn lock_db<'a>(state: &'a State<'_, AppState>) -> Result<MutexGuard<'a, Connection>, String> {
    state
        .db
        .lock()
        .map_err(|_| "database lock poisoned".to_string())
}

fn err_str<E: std::fmt::Display>(e: E) -> String {
    e.to_string()
}

#[tauri::command(async)]
pub fn search_files(
    project: String,
    query: String,
    mode: String,
    file_type: String,
    limit: Option<usize>,
    state: State<'_, AppState>,
) -> Result<SearchResponse, String> {
    let conn = lock_db(&state)?;
    let log_root = state.log_root();
    search::search_project(&conn, &log_root, &project, &query, &mode, &file_type, limit)
        .map_err(err_str)
}

#[tauri::command]
pub fn get_search_state(
    project: String,
    state: State<'_, AppState>,
) -> Result<ProjectSearchState, String> {
    let conn = lock_db(&state)?;
    search::load_search_state(&conn, &project).map_err(err_str)
}

#[tauri::command]
pub fn save_search_state(
    project: String,
    query: String,
    mode: String,
    file_type: String,
    state: State<'_, AppState>,
) -> Result<ProjectSearchState, String> {
    let conn = lock_db(&state)?;
    search::save_search_state(&conn, &project, &query, &mode, &file_type).map_err(err_str)
}

#[tauri::command]
pub fn list_saved_searches(
    project: String,
    state: State<'_, AppState>,
) -> Result<Vec<SavedSearch>, String> {
    let conn = lock_db(&state)?;
    search::list_saved_searches(&conn, &project).map_err(err_str)
}

#[tauri::command]
pub fn save_search(
    project: String,
    query: String,
    mode: String,
    state: State<'_, AppState>,
) -> Result<Vec<SavedSearch>, String> {
    let conn = lock_db(&state)?;
    search::save_search(&conn, &project, &query, &mode).map_err(err_str)
}

#[tauri::command]
pub fn delete_saved_search(
    project: String,
    query: String,
    mode: String,
    state: State<'_, AppState>,
) -> Result<Vec<SavedSearch>, String> {
    let conn = lock_db(&state)?;
    search::delete_saved_search(&conn, &project, &query, &mode).map_err(err_str)
}

#[tauri::command]
pub fn list_search_history(
    project: String,
    limit: Option<usize>,
    state: State<'_, AppState>,
) -> Result<Vec<SearchHistoryItem>, String> {
    let conn = lock_db(&state)?;
    search::list_search_history(&conn, &project, limit).map_err(err_str)
}

#[tauri::command]
pub fn record_search_history(
    project: String,
    query: String,
    mode: String,
    state: State<'_, AppState>,
) -> Result<Vec<SearchHistoryItem>, String> {
    let conn = lock_db(&state)?;
    search::record_search_history(&conn, &project, &query, &mode).map_err(err_str)
}

#[tauri::command]
pub fn clear_search_history(project: String, state: State<'_, AppState>) -> Result<usize, String> {
    let conn = lock_db(&state)?;
    search::clear_search_history(&conn, &project).map_err(err_str)
}
