//! OS platform commands (telemetry, keyboard indicators, shell, printers).
//! Every OS call is delegated to `rasd_platform::PlatformServices`.

use crate::state::AppState;
use rasd_platform::{PrinterInfo, SystemSnapshot};
use serde::Serialize;
use tauri::State;

#[derive(Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct KeyboardIndicators {
    pub language: String,
    pub caps_lock: bool,
}

#[tauri::command]
pub fn get_system_snapshot(state: State<'_, AppState>) -> SystemSnapshot {
    state.platform.system_snapshot()
}

#[tauri::command]
pub fn read_keyboard_indicators(state: State<'_, AppState>) -> KeyboardIndicators {
    let (language, caps_lock) = state.platform.read_keyboard_indicators();
    KeyboardIndicators {
        language,
        caps_lock,
    }
}

#[tauri::command]
pub fn open_external(target: String, state: State<'_, AppState>) -> Result<(), String> {
    if target.trim().is_empty() {
        return Err("target must not be empty".into());
    }
    state.platform.open_external(&target).map_err(|e| e.to_string())
}

#[tauri::command]
pub fn reveal_in_file_manager(path: String, state: State<'_, AppState>) -> Result<(), String> {
    if path.trim().is_empty() {
        return Err("path must not be empty".into());
    }
    state
        .platform
        .reveal_in_file_manager(std::path::Path::new(&path))
        .map_err(|e| e.to_string())
}

#[tauri::command]
pub fn list_printers(state: State<'_, AppState>) -> Result<Vec<PrinterInfo>, String> {
    state.platform.list_printers().map_err(|e| e.to_string())
}

#[tauri::command]
pub fn open_printer_properties(printer: String, state: State<'_, AppState>) -> Result<(), String> {
    state
        .platform
        .open_printer_properties(&printer)
        .map_err(|e| e.to_string())
}

#[tauri::command]
pub async fn pick_file(
    app: tauri::AppHandle,
    title: String,
    filter_name: String,
    filter_ext: String,
) -> Result<Option<String>, String> {
    use tauri::Manager;
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<AppState>();
        state
            .platform
            .pick_file(&title, &filter_name, &filter_ext)
            .map_err(|e| e.to_string())
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn pick_folder(
    title: String,
    initial_dir: Option<String>,
) -> Result<Option<String>, String> {
    #[cfg(target_os = "windows")]
    {
        tauri::async_runtime::spawn_blocking(move || {
            rasd_platform::windows::pick_folder(&title, initial_dir.as_deref())
                .map_err(|e| e.to_string())
        })
        .await
        .map_err(|e| e.to_string())?
    }
    #[cfg(not(target_os = "windows"))]
    {
        let _ = (title, initial_dir);
        Err("Native folder picker is currently supported on Windows desktop.".into())
    }
}

/// Applies the rendered RGBA + multi-res `.ico` icon to every open Tauri window
/// (including Win32 `WM_SETICON` `ICON_BIG` + `ICON_SMALL` for the Windows Taskbar)
/// and the system tray.
pub fn apply_window_icons(app: &tauri::AppHandle, ico_path: &std::path::Path, rgba: &[u8]) {
    use tauri::Manager;
    for (_, win) in app.webview_windows() {
        let _ = win.set_icon(tauri::image::Image::new_owned(rgba.to_vec(), 64, 64));
        #[cfg(target_os = "windows")]
        if let Ok(hwnd) = win.hwnd() {
            let _ = rasd_platform::windows::apply_window_taskbar_icon(hwnd.0 as isize, ico_path);
        }
    }
    #[cfg(desktop)]
    if let Some(tray) = app.tray_by_id(crate::tray::TRAY_ID) {
        let _ = tray.set_icon(Some(tauri::image::Image::new_owned(rgba.to_vec(), 64, 64)));
    }
}

/// Applies the default RASD pixel-block icon to the main window & taskbar immediately
/// at startup before the React theme engine finishes hydrating.
pub fn apply_startup_app_icon(app: &tauri::AppHandle) {
    use tauri::Manager;
    let Some(state) = app.try_state::<AppState>() else {
        return;
    };
    let (c1, c2, bg) = ("#06B6D4", "#10B981", "#0B0F14");
    let Ok(ico_path) = rasd_core::brand_icon::write_theme_icon_cache(
        &state.paths.app_data_dir,
        "rasd-cyber_dark_startup",
        c1,
        c2,
        bg,
    ) else {
        return;
    };
    let Ok(rgba) = rasd_core::brand_icon::render_rasd_icon_rgba(64, c1, c2, bg) else {
        return;
    };
    if let Ok(mut slot) = state.current_theme_icon.lock() {
        *slot = Some(rgba.clone());
    }
    apply_window_icons(app, &ico_path, &rgba);
}

/// Renders the dynamic theme-matching pixel-block `RASD` icon, caches the multi-res
/// `.ico` inside `APP_DATA_DIR/icons/`, updates every open Tauri window + Taskbar +
/// System Tray, and refreshes Windows Desktop / Start Menu shortcuts (never touches `Log/`).
#[tauri::command]
pub async fn set_theme_app_icon(
    app: tauri::AppHandle,
    theme_key: String,
    c1: String,
    c2: String,
    bg: String,
) -> Result<String, String> {
    use tauri::Manager;
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<AppState>();
        let ico_path = rasd_core::brand_icon::write_theme_icon_cache(
            &state.paths.app_data_dir,
            &theme_key,
            &c1,
            &c2,
            &bg,
        )
        .map_err(|e| format!("failed to write theme icon cache: {e}"))?;

        let rgba = rasd_core::brand_icon::render_rasd_icon_rgba(64, &c1, &c2, &bg)
            .map_err(|e| format!("failed to render theme icon rgba: {e}"))?;

        if let Ok(mut slot) = state.current_theme_icon.lock() {
            *slot = Some(rgba.clone());
        }

        apply_window_icons(&app, &ico_path, &rgba);

        // Best-effort OS shortcut refresh (Desktop / Start Menu / writable exe dir).
        let _ = state.platform.apply_app_icon_shortcuts(&ico_path);

        Ok(crate::cad_window::display_path(&ico_path))
    })
    .await
    .map_err(|e| e.to_string())?
}
