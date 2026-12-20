//! Password protection commands (PBKDF2-HMAC-SHA256, Python v0.46.5 compatible).

use crate::state::AppState;
use rasd_core::security;
use tauri::State;

#[tauri::command]
pub fn password_enabled(state: State<'_, AppState>) -> Result<bool, String> {
    let conn = state.db.lock().map_err(|_| "database lock poisoned".to_string())?;
    Ok(security::password_enabled(&conn))
}

#[tauri::command]
pub fn verify_password(password: String, state: State<'_, AppState>) -> Result<bool, String> {
    let conn = state.db.lock().map_err(|_| "database lock poisoned".to_string())?;
    Ok(security::verify_password(&conn, &password))
}

#[tauri::command]
pub fn store_password(password: String, state: State<'_, AppState>) -> Result<bool, String> {
    if password.chars().count() < 4 {
        return Err("password must be at least 4 characters".into());
    }
    let conn = state.db.lock().map_err(|_| "database lock poisoned".to_string())?;
    security::store_password(&conn, &password).map_err(|e| e.to_string())?;
    Ok(true)
}

#[tauri::command]
pub fn clear_password(state: State<'_, AppState>) -> Result<bool, String> {
    let conn = state.db.lock().map_err(|_| "database lock poisoned".to_string())?;
    security::clear_password(&conn).map_err(|e| e.to_string())?;
    Ok(true)
}
