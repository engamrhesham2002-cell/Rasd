//! Frameless window controls for the Omarchy titlebar (`─ / □ / ×`).
//!
//! Closing the main window never kills the process directly: it emits
//! `rasd://close-requested` so the UI can offer "minimize to tray" or "exit".
//! Child CAD windows keep the original behaviour.

use crate::state::AppState;
use std::sync::atomic::Ordering;
use tauri::{AppHandle, Emitter, Manager, WebviewWindow};

fn err(e: tauri::Error) -> String {
    e.to_string()
}

#[tauri::command]
pub async fn window_minimize(window: WebviewWindow) -> Result<(), String> {
    tauri::async_runtime::spawn_blocking(move || window.minimize().map_err(err))
        .await
        .map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn window_toggle_maximize(window: WebviewWindow) -> Result<bool, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let maximized = window.is_maximized().map_err(err)?;
        if maximized {
            window.unmaximize().map_err(err)?;
            Ok(false)
        } else {
            window.maximize().map_err(err)?;
            Ok(true)
        }
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn window_is_maximized(window: WebviewWindow) -> Result<bool, String> {
    tauri::async_runtime::spawn_blocking(move || window.is_maximized().map_err(err))
        .await
        .map_err(|e| e.to_string())?
}

#[tauri::command(async)]
pub fn window_close(window: WebviewWindow, app: AppHandle) -> Result<(), String> {
    if window.label() == "main" {
        let state = app.state::<AppState>();
        if !state.exit_requested.load(Ordering::SeqCst) {
            crate::google_hub::hide_all(&app);
            let busy = state.busy_tasks();
            app.emit(
                "rasd://close-requested",
                serde_json::json!({ "busyTasks": busy }),
            )
            .map_err(|e| e.to_string())?;
            return Ok(());
        }
    } else if window.label().starts_with("cad-") {
        return crate::cad_window::close_viewer(&window);
    }
    if let Err(close_err) = window.close() {
        window
            .destroy()
            .map_err(|destroy_err| format!("{close_err}; destroy failed: {destroy_err}"))?;
    }
    Ok(())
}

/// Hides the main window in the system tray (desktop) without closing it.
#[tauri::command]
pub async fn window_hide_to_tray(app: AppHandle) -> Result<(), String> {
    tauri::async_runtime::spawn_blocking(move || {
        crate::google_hub::hide_all(&app);
        if let Some(window) = app.get_webview_window("main") {
            window.hide().map_err(err)?;
        }
        Ok(())
    })
    .await
    .map_err(|e| e.to_string())?
}

/// Confirmed full exit: stop every background resource off the main thread, then terminate.
#[tauri::command]
pub async fn app_exit(app: AppHandle) -> Result<(), String> {
    crate::shutdown::exit_app(&app);
    Ok(())
}

#[tauri::command]
pub async fn window_start_dragging(window: WebviewWindow) -> Result<(), String> {
    tauri::async_runtime::spawn_blocking(move || window.start_dragging().map_err(err))
        .await
        .map_err(|e| e.to_string())?
}
