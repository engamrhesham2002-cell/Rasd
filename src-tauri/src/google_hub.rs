//! Phase 7 — Google Workspace Hub: embedded child webviews for Google Calendar
//! and Google Keep with a persistent isolated profile, synced bounds, hide-not-
//! destroy switching and graceful fallback on non-desktop targets.

use crate::state::AppState;
use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Manager};
#[cfg(desktop)]
use tauri::{webview::PageLoadEvent, LogicalPosition, LogicalSize, WebviewBuilder, WebviewUrl};

pub const HUB_CALENDAR_URL: &str = "https://calendar.google.com/calendar/u/0/r";
pub const HUB_KEEP_URL: &str = "https://keep.google.com/";
pub const HUB_CALENDAR_LABEL: &str = "hub-calendar";
pub const HUB_KEEP_LABEL: &str = "hub-keep";
pub const HUB_PROFILE_DIRNAME: &str = "google_web_profile";

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct HubBounds {
    pub x: f64,
    pub y: f64,
    pub width: f64,
    pub height: f64,
}

impl HubBounds {
    fn sanitized(self) -> Self {
        Self {
            x: if self.x.is_finite() { self.x.max(0.0) } else { 0.0 },
            y: if self.y.is_finite() { self.y.max(0.0) } else { 0.0 },
            width: if self.width.is_finite() { self.width.max(1.0) } else { 1.0 },
            height: if self.height.is_finite() { self.height.max(1.0) } else { 1.0 },
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct GoogleHubStatus {
    pub desktop: bool,
    pub visible_kind: Option<String>,
    pub created: Vec<String>,
    pub profile_dir: Option<String>,
}

fn normalize_kind(kind: &str) -> Result<&'static str, String> {
    match kind.trim().to_ascii_lowercase().as_str() {
        "calendar" => Ok("calendar"),
        "keep" => Ok("keep"),
        other => Err(format!("نوع تبويب Google غير معروف: {other}")),
    }
}

fn label_for(kind: &str) -> &'static str {
    if kind == "keep" {
        HUB_KEEP_LABEL
    } else {
        HUB_CALENDAR_LABEL
    }
}

fn hub_url(kind: &str) -> &'static str {
    if kind == "keep" {
        HUB_KEEP_URL
    } else {
        HUB_CALENDAR_URL
    }
}

/// Persistent isolated WebView2 profile directory next to APP_DATA_DIR
/// (`%LOCALAPPDATA%\Rasd\google_web_profile` on Windows, XDG equivalent on Linux).
pub fn hub_profile_dir(app_data_dir: &std::path::Path) -> std::path::PathBuf {
    match app_data_dir.parent() {
        Some(parent) => parent.join(HUB_PROFILE_DIRNAME),
        None => app_data_dir.join(HUB_PROFILE_DIRNAME),
    }
}

fn profile_dir_from_state(app: &AppHandle) -> Option<String> {
    app.try_state::<AppState>()
        .map(|state| hub_profile_dir(&state.paths.app_data_dir).to_string_lossy().to_string())
}

pub fn status_for(app: &AppHandle) -> GoogleHubStatus {
    let visible_kind = app
        .try_state::<AppState>()
        .and_then(|s| s.hub_visible_kind.lock().ok().and_then(|g| g.clone()));
    let mut created = Vec::new();
    #[cfg(desktop)]
    {
        if app.get_webview(HUB_CALENDAR_LABEL).is_some() {
            created.push("calendar".to_string());
        }
        if app.get_webview(HUB_KEEP_LABEL).is_some() {
            created.push("keep".to_string());
        }
    }
    GoogleHubStatus {
        desktop: cfg!(desktop),
        visible_kind,
        created,
        profile_dir: profile_dir_from_state(app),
    }
}

#[cfg(desktop)]
fn apply_bounds(webview: &tauri::Webview, bounds: HubBounds) {
    let b = bounds.sanitized();
    let _ = webview.set_position(tauri::Position::Logical(LogicalPosition::new(b.x, b.y)));
    let _ = webview.set_size(tauri::Size::Logical(LogicalSize::new(b.width, b.height)));
}

#[cfg(desktop)]
fn hide_other(app: &AppHandle, active_label: &str) {
    for label in [HUB_CALENDAR_LABEL, HUB_KEEP_LABEL] {
        if label == active_label {
            continue;
        }
        if let Some(wv) = app.get_webview(label) {
            let _ = wv.hide();
        }
    }
}

#[cfg(desktop)]
fn open_blocking(app: &AppHandle, kind: &str, bounds: HubBounds) -> Result<GoogleHubStatus, String> {
    let kind = normalize_kind(kind)?;
    let label = label_for(kind);
    let bounds = bounds.sanitized();
    let state = app.state::<AppState>();
    let _open_guard = state
        .hub_open_lock
        .lock()
        .map_err(|_| "hub lock poisoned".to_string())?;
    {
        let mut vis = state
            .hub_visible_kind
            .lock()
            .map_err(|_| "hub state lock poisoned".to_string())?;
        *vis = Some(kind.to_string());
    }
    if let Ok(mut b) = state.hub_bounds.lock() {
        *b = Some(bounds);
    }
    hide_other(app, label);

    if let Some(wv) = app.get_webview(label) {
        apply_bounds(&wv, bounds);
        let _ = wv.show();
        let _ = wv.set_focus();
        return Ok(status_for(app));
    }

    let window = app
        .get_window("main")
        .ok_or_else(|| "النافذة الرئيسية لراصد غير متاحة.".to_string())?;
    let profile_dir = hub_profile_dir(&state.paths.app_data_dir);
    std::fs::create_dir_all(&profile_dir)
        .map_err(|e| format!("تعذر تجهيز مجلد ملف تعريف Google: {e}"))?;
    let url = tauri::Url::parse(hub_url(kind))
        .map_err(|e| format!("رابط Google غير صالح: {e}"))?;
    let builder = WebviewBuilder::new(label, WebviewUrl::External(url))
        .data_directory(profile_dir)
        .on_navigation(|u| matches!(u.scheme(), "https" | "http"))
        .on_page_load(|webview, payload| {
            if payload.event() == PageLoadEvent::Finished {
                // Ensure keyboard input (Arabic/English) reaches the child webview once loaded.
                let _ = webview.set_focus();
            }
        });
    // Tauri docs: on Windows `add_child` must not run on the main thread.
    // Create tiny + hidden, then place at the requested bounds and show.
    let webview = window
        .add_child(
            builder,
            LogicalPosition::new(0.0, 0.0),
            LogicalSize::new(1.0, 1.0),
        )
        .map_err(|e| format!("تعذر فتح Google Workspace Hub: {e}"))?;
    let _ = webview.hide();
    let still_visible = state
        .hub_visible_kind
        .lock()
        .map(|g| g.as_deref() == Some(kind))
        .unwrap_or(false);
    if still_visible {
        apply_bounds(&webview, bounds);
        let _ = webview.show();
        let _ = webview.set_focus();
    }
    Ok(status_for(app))
}

#[tauri::command]
pub async fn google_hub_open(
    app: AppHandle,
    kind: String,
    x: f64,
    y: f64,
    width: f64,
    height: f64,
) -> Result<GoogleHubStatus, String> {
    #[cfg(desktop)]
    {
        let bounds = HubBounds { x, y, width, height };
        tauri::async_runtime::spawn_blocking(move || open_blocking(&app, &kind, bounds))
            .await
            .map_err(|e| format!("تعذر تشغيل Google Workspace Hub: {e}"))?
    }
    #[cfg(not(desktop))]
    {
        let _ = (&app, &kind, x, y, width, height);
        Err("Google Workspace Hub requires the Rasd desktop runtime.".into())
    }
}

#[tauri::command]
pub fn google_hub_sync_bounds(
    app: AppHandle,
    kind: String,
    x: f64,
    y: f64,
    width: f64,
    height: f64,
) -> Result<GoogleHubStatus, String> {
    let kind = normalize_kind(&kind)?;
    let bounds = HubBounds { x, y, width, height }.sanitized();
    let Some(state) = app.try_state::<AppState>() else {
        return Ok(status_for(&app));
    };
    if let Ok(mut b) = state.hub_bounds.lock() {
        *b = Some(bounds);
    }
    #[cfg(desktop)]
    {
        let visible = state
            .hub_visible_kind
            .lock()
            .map(|g| g.as_deref() == Some(kind))
            .unwrap_or(false);
        if let Some(wv) = app.get_webview(label_for(kind)) {
            if visible {
                apply_bounds(&wv, bounds);
                let _ = wv.show();
            } else {
                let _ = wv.hide();
            }
        }
    }
    Ok(status_for(&app))
}

#[tauri::command]
pub fn google_hub_hide(app: AppHandle, kind: Option<String>) -> Result<GoogleHubStatus, String> {
    let requested = match kind.as_deref() {
        Some(k) if !k.trim().is_empty() => Some(normalize_kind(k)?),
        _ => None,
    };
    if let Some(state) = app.try_state::<AppState>() {
        let should_clear = match requested {
            None => true,
            Some(k) => state
                .hub_visible_kind
                .lock()
                .map(|g| g.as_deref() == Some(k))
                .unwrap_or(false),
        };
        if should_clear {
            if let Ok(mut vis) = state.hub_visible_kind.lock() {
                *vis = None;
            }
        }
    }
    #[cfg(desktop)]
    {
        let labels: Vec<&str> = match requested {
            Some(k) => vec![label_for(k)],
            None => vec![HUB_CALENDAR_LABEL, HUB_KEEP_LABEL],
        };
        for label in labels {
            if let Some(wv) = app.get_webview(label) {
                let _ = wv.hide();
            }
        }
    }
    let _ = requested;
    Ok(status_for(&app))
}

#[cfg(desktop)]
fn with_webview(
    app: &AppHandle,
    kind: &str,
    action: impl FnOnce(&tauri::Webview) -> Result<(), String>,
) -> Result<(), String> {
    let kind = normalize_kind(kind)?;
    let wv = app
        .get_webview(label_for(kind))
        .ok_or_else(|| "لم يتم إنشاء نافذة Google Workspace Hub بعد.".to_string())?;
    action(&wv)
}

#[tauri::command]
pub fn google_hub_back(app: AppHandle, kind: String) -> Result<(), String> {
    #[cfg(desktop)]
    {
        with_webview(&app, &kind, |wv| {
            wv.eval("window.history.back();")
                .map_err(|e| format!("تعذر الرجوع للخلف: {e}"))
        })
    }
    #[cfg(not(desktop))]
    {
        let _ = (&app, &kind);
        Err("Google Workspace Hub requires the Rasd desktop runtime.".into())
    }
}

#[tauri::command]
pub fn google_hub_reload(app: AppHandle, kind: String) -> Result<(), String> {
    #[cfg(desktop)]
    {
        with_webview(&app, &kind, |wv| {
            wv.reload().map_err(|e| format!("تعذر إعادة تحميل الصفحة: {e}"))
        })
    }
    #[cfg(not(desktop))]
    {
        let _ = (&app, &kind);
        Err("Google Workspace Hub requires the Rasd desktop runtime.".into())
    }
}

#[tauri::command]
pub fn google_hub_focus(app: AppHandle, kind: String) -> Result<(), String> {
    #[cfg(desktop)]
    {
        let kind = normalize_kind(&kind)?;
        let label = label_for(kind);
        with_webview(&app, kind, |wv| {
            hide_other(&app, label);
            if let Some(state) = app.try_state::<AppState>() {
                if let Ok(mut vis) = state.hub_visible_kind.lock() {
                    *vis = Some(kind.to_string());
                }
                if let Some(bounds) = state.hub_bounds.lock().ok().and_then(|g| *g) {
                    apply_bounds(wv, bounds);
                }
            }
            let _ = wv.show();
            wv.set_focus().map_err(|e| format!("تعذر تركيز Google Workspace Hub: {e}"))
        })
    }
    #[cfg(not(desktop))]
    {
        let _ = (&app, &kind);
        Err("Google Workspace Hub requires the Rasd desktop runtime.".into())
    }
}

#[tauri::command]
pub fn google_hub_status(app: AppHandle) -> GoogleHubStatus {
    status_for(&app)
}

/// Hides every hub webview without destroying it (used when overlays open).
pub fn hide_all(app: &AppHandle) {
    if let Some(state) = app.try_state::<AppState>() {
        if let Ok(mut vis) = state.hub_visible_kind.lock() {
            *vis = None;
        }
    }
    #[cfg(desktop)]
    {
        for label in [HUB_CALENDAR_LABEL, HUB_KEEP_LABEL] {
            if let Some(wv) = app.get_webview(label) {
                let _ = wv.hide();
            }
        }
    }
}

/// Closes every hub webview (used during full application teardown).
pub fn teardown(app: &AppHandle) {
    if let Some(state) = app.try_state::<AppState>() {
        if let Ok(mut vis) = state.hub_visible_kind.lock() {
            *vis = None;
        }
    }
    #[cfg(desktop)]
    {
        for label in [HUB_CALENDAR_LABEL, HUB_KEEP_LABEL] {
            if let Some(wv) = app.get_webview(label) {
                let _ = wv.close();
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hub_labels_urls_and_profile_dir() {
        assert_eq!(label_for("calendar"), "hub-calendar");
        assert_eq!(label_for("keep"), "hub-keep");
        assert!(hub_url("calendar").starts_with("https://calendar.google.com/"));
        assert_eq!(hub_url("keep"), "https://keep.google.com/");
        assert_eq!(normalize_kind(" Calendar ").unwrap(), "calendar");
        assert!(normalize_kind("docs").is_err());
        let profile = hub_profile_dir(std::path::Path::new("/tmp/Rasd/.rasd_data"));
        assert_eq!(profile, std::path::Path::new("/tmp/Rasd/google_web_profile"));
    }

    #[test]
    fn hub_bounds_sanitized() {
        let b = HubBounds { x: -5.0, y: f64::NAN, width: 0.0, height: 700.0 }.sanitized();
        assert_eq!(b.x, 0.0);
        assert_eq!(b.y, 0.0);
        assert_eq!(b.width, 1.0);
        assert_eq!(b.height, 700.0);
    }
}
