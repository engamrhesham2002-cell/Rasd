//! Standalone CAD viewer windows (one per canonical drawing path).
//!
//! Each window is a Tauri webview loading the same React bundle; `main.tsx`
//! detects the CAD context through `cad_window_context` and mounts the viewer.
//! Opening an already-open drawing focuses its existing window instead of
//! creating a second copy. Closing the window drops the loaded
//! [`CadDocument`](rasd_core::cad::model::CadDocument) immediately and pauses the
//! prewarmer; the last viewer close also cancels any in-flight DWG conversions.

use crate::state::{AppState, CadWindowEntry};
use rasd_core::cad::converter::{cancel_all_conversions, sha1_bytes};
use rasd_core::cad::model::CadDocument;
use serde::Serialize;
use std::path::{Path, PathBuf};
use std::sync::atomic::Ordering;
use std::sync::Arc;
use tauri::{AppHandle, Manager, WebviewUrl, WebviewWindow, WebviewWindowBuilder};

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct CadWindowContext {
    pub label: String,
    pub path: String,
    pub sha1: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct CadOpenViewerResult {
    pub label: String,
    pub path: String,
    pub focused: bool,
}

/// Removes a Windows verbatim prefix (`\\?\`) for user-facing paths and
/// ShellExecute calls. UNC verbatim paths (`\\?\UNC\server\share`) are restored.
pub fn display_path(path: &Path) -> String {
    let raw = path.to_string_lossy();
    if let Some(rest) = raw.strip_prefix(r"\\?\UNC\") {
        format!(r"\\{rest}")
    } else if let Some(rest) = raw.strip_prefix(r"\\?\") {
        rest.to_string()
    } else {
        raw.to_string()
    }
}

/// Validates and canonicalizes a user-supplied drawing path.
pub fn normalize_input(raw: &str) -> Result<PathBuf, String> {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return Err("path must not be empty".to_string());
    }
    let p = PathBuf::from(trimmed);
    if !p.exists() {
        return Err(format!("drawing not found: {trimmed}"));
    }
    if !p.is_file() {
        return Err(format!("not a file: {trimmed}"));
    }
    std::fs::canonicalize(&p).map_err(|e| format!("cannot resolve path: {e}"))
}

fn canonical_key(path: &Path) -> String {
    let text = display_path(path);
    #[cfg(windows)]
    {
        text.replace('/', "\\").to_lowercase()
    }
    #[cfg(not(windows))]
    {
        text
    }
}

/// Deterministic window label (`cad-<sha1 prefix 12>`) from the canonical path.
pub fn window_label_for(canonical: &Path) -> String {
    let hash = sha1_bytes(canonical_key(canonical).as_bytes());
    format!("cad-{}", &hash[..12])
}

/// Opens (or focuses) the standalone CAD viewer window for a drawing.
pub fn open_viewer(
    app: &AppHandle,
    state: &AppState,
    raw_path: &str,
) -> Result<CadOpenViewerResult, String> {
    let canonical = normalize_input(raw_path)?;
    let display = display_path(&canonical);
    let label = window_label_for(&canonical);

    // Dedupe: focus an existing window for the same canonical path.
    let existing_mapped = state
        .cad_windows
        .lock()
        .map(|m| m.contains_key(&label))
        .unwrap_or(false);
    if existing_mapped {
        if let Some(win) = app.get_webview_window(&label) {
            let _ = win.unminimize();
            let _ = win.show();
            let _ = win.set_focus();
            return Ok(CadOpenViewerResult {
                label,
                path: display,
                focused: true,
            });
        }
        // Stale mapping: remove it before creating a fresh window.
        let stale = state
            .cad_windows
            .lock()
            .ok()
            .and_then(|mut m| m.remove(&label));
        if let Some(entry) = stale {
            decrement_viewers(state, entry.sha1);
        }
    }

    // Pre-register the window context BEFORE building the WebView so the first
    // `cad_window_context` call from `index.html` never races and returns None.
    {
        let mut windows = state
            .cad_windows
            .lock()
            .map_err(|_| "CAD window registry is unavailable".to_string())?;
        windows.insert(
            label.clone(),
            CadWindowEntry {
                path: display.clone(),
                sha1: None,
            },
        );
    }
    state.cad_viewers_open.fetch_add(1, Ordering::SeqCst);
    state.cad_prewarm_wake.store(true, Ordering::SeqCst);

    let name = canonical
        .file_name()
        .map(|n| n.to_string_lossy().to_string())
        .unwrap_or_else(|| "Drawing".to_string());
    let title = format!("RASD CAD Viewer - {name}");
    // Dark Rasd surface (#0B0F14) prevents any white flash while WebView2 boots.
    let build_result = WebviewWindowBuilder::new(app, &label, WebviewUrl::App("index.html".into()))
        .title(title)
        .background_color(tauri::window::Color(11, 15, 20, 255))
        .inner_size(1440.0, 900.0)
        .min_inner_size(960.0, 600.0)
        .center()
        .build();

    let window = match build_result {
        Ok(win) => win,
        Err(e) => {
            // Roll back the pre-registered entry on build failure.
            let removed = state
                .cad_windows
                .lock()
                .ok()
                .and_then(|mut m| m.remove(&label));
            if removed.is_some() {
                decrement_viewers(state, None);
            }
            return Err(format!("failed to open CAD viewer window: {e}"));
        }
    };

    // Match the active theme icon on newly created CAD windows.
    if let Some(rgba) = state
        .current_theme_icon
        .lock()
        .ok()
        .and_then(|g| g.clone())
    {
        let _ = window.set_icon(tauri::image::Image::new_owned(rgba, 64, 64));
    }

    // Pause background prewarmer conversions off-thread; interactive viewer has priority.
    let _ = std::thread::Builder::new()
        .name("rasd-cad-cancel".into())
        .spawn(|| {
            let _ = cancel_all_conversions();
        });

    Ok(CadOpenViewerResult {
        label,
        path: display,
        focused: false,
    })
}

/// Closes a viewer window, dropping its CAD memory and cancelling conversions
/// eagerly before closing the OS window (cleanup on OS close is idempotent).
pub fn close_viewer(window: &WebviewWindow) -> Result<(), String> {
    handle_window_closed(window.app_handle(), window.label());
    if let Err(close_err) = window.close() {
        window
            .destroy()
            .map_err(|destroy_err| format!("{close_err}; destroy failed: {destroy_err}"))?;
    }
    Ok(())
}

/// Resolves the drawing mapped to an existing CAD viewer window.
pub fn context_for(window: &WebviewWindow, state: &AppState) -> Option<CadWindowContext> {
    let label = window.label().to_string();
    let map = state.cad_windows.lock().ok()?;
    let entry = map.get(&label)?;
    Some(CadWindowContext {
        label,
        path: entry.path.clone(),
        sha1: entry.sha1.clone(),
    })
}

/// Stores a freshly loaded document and associates it with the viewer window.
/// Refuses to store if the window closed while loading (prevents leaks).
pub fn store_loaded_doc(
    state: &AppState,
    label: &str,
    doc: Arc<CadDocument>,
) -> Result<String, String> {
    let sha = doc.geom.sha1.clone();
    let (old_sha, old_still_referenced): (Option<String>, bool) = {
        let mut windows = state
            .cad_windows
            .lock()
            .map_err(|_| "CAD window registry lock poisoned".to_string())?;
        let Some(entry) = windows.get_mut(label) else {
            drop(windows);
            drop(doc);
            return Err("The CAD viewer window was closed while loading.".to_string());
        };
        let old = entry.sha1.replace(sha.clone());
        let still_ref = old
            .as_deref()
            .map(|o| o != sha && windows.values().any(|w| w.sha1.as_deref() == Some(o)))
            .unwrap_or(false);
        (old, still_ref)
    };
    let evicted = {
        let mut docs = state
            .cad_docs
            .lock()
            .map_err(|_| "CAD document store lock poisoned".to_string())?;
        docs.insert(sha.clone(), doc);
        if let Some(old) = old_sha {
            if old != sha && !old_still_referenced {
                docs.remove(&old)
            } else {
                None
            }
        } else {
            None
        }
    };
    drop(evicted);
    Ok(sha)
}

/// Returns the loaded in-memory document for a SHA-1.
pub fn get_doc(state: &AppState, sha1: &str) -> Result<Arc<CadDocument>, String> {
    state
        .cad_docs
        .lock()
        .ok()
        .and_then(|m| m.get(sha1).cloned())
        .ok_or_else(|| "The CAD document is not loaded. Clear cache & reload or reopen the drawing.".to_string())
}

/// Detaches the document with the given SHA-1 (used before a forced reload).
pub fn drop_doc_by_sha(state: &AppState, sha1: &str) {
    let removed = state
        .cad_docs
        .lock()
        .ok()
        .and_then(|mut m| m.remove(sha1));
    drop(removed);
}

/// Clears the tracked SHA-1 on a viewer window entry (used before forced reload
/// or on load failure so no stale SHA-1 remains attached to the window).
pub fn clear_window_sha(state: &AppState, label: &str) {
    if let Ok(mut windows) = state.cad_windows.lock() {
        if let Some(entry) = windows.get_mut(label) {
            entry.sha1 = None;
        }
    }
}

/// Best-effort cleanup of orphaned conversion temp directories inside
/// `APP_DATA_DIR/.preview_cache/cad_tmp` older than 1 hour (never touches `Log/`).
pub fn purge_stale_cad_tmp(preview_cache_dir: &Path) {
    let tmp_root = preview_cache_dir.join("cad_tmp");
    let Ok(rd) = std::fs::read_dir(&tmp_root) else {
        return;
    };
    const MAX_AGE_SECS: u64 = 60 * 60;
    for entry in rd.flatten() {
        let path = entry.path();
        if !path.is_dir() {
            continue;
        }
        let stale = entry
            .metadata()
            .and_then(|m| m.modified())
            .ok()
            .and_then(|t| t.elapsed().ok())
            .map(|age| age.as_secs() > MAX_AGE_SECS)
            .unwrap_or(false);
        if stale {
            let _ = std::fs::remove_dir_all(&path);
        }
    }
}

/// Drops a loaded `CadDocument` from `cad_docs` only if no remaining open CAD
/// window still references its SHA-1 (drops the `Arc` outside the mutex lock).
fn drop_doc_if_unreferenced(state: &AppState, sha1: &str) {
    let still_referenced = state
        .cad_windows
        .lock()
        .ok()
        .map(|windows| windows.values().any(|w| w.sha1.as_deref() == Some(sha1)))
        .unwrap_or(false);
    if !still_referenced {
        drop_doc_by_sha(state, sha1);
    }
}

fn decrement_viewers(state: &AppState, sha1: Option<String>) {
    let was_loading = sha1.is_none();
    if let Some(sha) = sha1 {
        drop_doc_if_unreferenced(state, &sha);
    }
    let mut prev = state.cad_viewers_open.load(Ordering::SeqCst);
    loop {
        let next = prev.saturating_sub(1);
        match state.cad_viewers_open.compare_exchange_weak(
            prev,
            next,
            Ordering::SeqCst,
            Ordering::SeqCst,
        ) {
            Ok(_) => break prev,
            Err(actual) => prev = actual,
        }
    };
    state.cad_prewarm_wake.store(true, Ordering::SeqCst);
    if prev <= 1 || was_loading {
        // Last interactive CAD viewer closed or a loading viewer was cancelled:
        // kill any in-flight conversion process trees on a worker thread so
        // `WindowEvent::CloseRequested` never stalls the Win32 main UI thread.
        let _ = std::thread::Builder::new()
            .name("rasd-cad-cancel".into())
            .spawn(|| {
                let _ = cancel_all_conversions();
            });
    }
}

/// Called from the global window-event hook on close/destroy. Idempotent.
pub fn handle_window_closed(app: &AppHandle, label: &str) {
    if !label.starts_with("cad-") {
        return;
    }
    let Some(state) = app.try_state::<AppState>() else {
        return;
    };
    let removed = state
        .cad_windows
        .lock()
        .ok()
        .and_then(|mut m| m.remove(label));
    let Some(entry) = removed else {
        return; // already handled (CloseRequested + Destroyed)
    };
    // Drop Arc outside the map lock so the geometry is freed immediately.
    decrement_viewers(&state, entry.sha1);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn display_path_strips_verbatim_and_restores_unc() {
        assert_eq!(display_path(Path::new(r"\\?\C:\Projects\plan.dwg")), r"C:\Projects\plan.dwg");
        assert_eq!(
            display_path(Path::new(r"\\?\UNC\server\share\plan.dwg")),
            r"\\server\share\plan.dwg"
        );
        assert_eq!(display_path(Path::new("/tmp/plan.dxf")), "/tmp/plan.dxf");
    }

    #[test]
    fn window_label_is_deterministic_and_prefixed() {
        let a = window_label_for(Path::new(r"C:\Projects\Plan.DWG"));
        assert!(a.starts_with("cad-"));
        assert_eq!(a.len(), 16);
        #[cfg(windows)]
        {
            let b = window_label_for(Path::new("c:/projects/plan.dwg"));
            assert_eq!(a, b);
        }
    }
}
