//! Phase 7 — desktop system tray icon with an Arabic/English menu.
#![cfg(desktop)]

use tauri::menu::{Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Manager};

pub const TRAY_ID: &str = "rasd-tray";
pub const TRAY_TOOLTIP: &str = "Rasd — رصد (يعمل في الخلفية)";
pub const MENU_OPEN_ID: &str = "tray-open";
pub const MENU_EXIT_ID: &str = "tray-exit";
pub const MENU_OPEN_LABEL: &str = "فتح راصد — Open Rasd";
pub const MENU_EXIT_LABEL: &str = "إغلاق تام — Exit";

/// Shows, restores and focuses the main window.
pub fn show_main_window(app: &AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.show();
        let _ = window.unminimize();
        let _ = window.set_focus();
    }
}

/// Registers the Rasd tray icon. Returns an error string so the caller can log
/// and continue on desktop environments without a system tray.
pub fn setup(app: &AppHandle) -> Result<(), String> {
    let open_item = MenuItem::with_id(app, MENU_OPEN_ID, MENU_OPEN_LABEL, true, None::<&str>)
        .map_err(|e| format!("tray open item: {e}"))?;
    let separator =
        PredefinedMenuItem::separator(app).map_err(|e| format!("tray separator: {e}"))?;
    let exit_item = MenuItem::with_id(app, MENU_EXIT_ID, MENU_EXIT_LABEL, true, None::<&str>)
        .map_err(|e| format!("tray exit item: {e}"))?;
    let menu = Menu::with_items(app, &[&open_item, &separator, &exit_item])
        .map_err(|e| format!("tray menu: {e}"))?;

    let mut builder = TrayIconBuilder::with_id(TRAY_ID)
        .tooltip(TRAY_TOOLTIP)
        .menu(&menu)
        .show_menu_on_left_click(false)
        .on_menu_event(|app, event| match event.id().as_ref() {
            MENU_OPEN_ID => show_main_window(app),
            MENU_EXIT_ID => crate::shutdown::exit_app(app),
            _ => {}
        })
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                show_main_window(tray.app_handle());
            }
        });
    let theme_rgba = app
        .try_state::<crate::state::AppState>()
        .and_then(|s| s.current_theme_icon.lock().ok().and_then(|g| g.clone()));
    if let Some(rgba) = theme_rgba {
        builder = builder.icon(tauri::image::Image::new_owned(rgba, 64, 64));
    } else if let Some(icon) = app.default_window_icon().cloned() {
        builder = builder.icon(icon);
    }
    builder
        .build(app)
        .map_err(|e| format!("tray icon build: {e}"))?;
    Ok(())
}
