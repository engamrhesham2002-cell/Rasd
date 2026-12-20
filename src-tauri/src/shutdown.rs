//! Phase 7 — clean full-exit teardown shared by the tray "Exit" action, the
//! close-requested modal (`app_exit`) and the startup pending-update handoff.
//!
//! Stops background workers, drops watchers and keyboard hooks, cancels running
//! jobs, closes hub/child webviews and clears cached CAD documents before the
//! process exits.

use crate::google_hub;
use crate::state::AppState;
use std::sync::atomic::Ordering;
use tauri::{AppHandle, Manager};

/// Performs an idempotent teardown of every background resource owned by Rasd.
pub fn perform_teardown(app: &AppHandle) {
    let Some(state) = app.try_state::<AppState>() else {
        return;
    };
    // Suppress the close-requested modal and stop background loops first.
    state.exit_requested.store(true, Ordering::SeqCst);
    state.bg_stop.store(true, Ordering::SeqCst);
    state.cad_prewarm_stop.store(true, Ordering::SeqCst);
    state.cad_prewarm_wake.store(true, Ordering::SeqCst);
    // Kill any in-flight DWG converter process trees immediately.
    rasd_core::cad::converter::cancel_all_conversions();

    // Release the global keyboard hook.
    if let Ok(mut guard) = state.hotkey.lock() {
        *guard = None;
    }
    state.stop_all_watchers();
    if let Ok(mut map) = state.map_watchers.lock() {
        let drained: Vec<_> = map.drain().map(|(_, w)| w).collect();
        drop(drained);
    }
    // Cancel and reject any running export/import jobs.
    if let Ok(mut jobs) = state.sync_jobs.lock() {
        let drained: Vec<_> = jobs.drain().map(|(_, flag)| flag).collect();
        for flag in &drained {
            flag.store(true, Ordering::SeqCst);
        }
        drop(drained);
    }
    if let Ok(mut kinds) = state.sync_job_kinds.lock() {
        kinds.clear();
    }
    // Cancel an in-flight Google OAuth loopback flow.
    if let Ok(mut auth) = state.google_auth.lock() {
        if let Some(flag) = auth.cancel.take() {
            flag.store(true, Ordering::SeqCst);
        }
        auth.connecting = false;
    }
    // Cancel an in-flight updater download.
    if let Ok(mut cancel) = state.updater_download_cancel.lock() {
        if let Some(flag) = cancel.take() {
            flag.store(true, Ordering::SeqCst);
        }
    }
    // Close hub child webviews and cached CAD documents.
    google_hub::teardown(app);
    for (label, window) in app.webview_windows() {
        if label != "main" {
            let _ = window.destroy();
        }
    }
    let drained_docs: Vec<_> = state
        .cad_docs
        .lock()
        .map(|mut docs| docs.drain().map(|(_, doc)| doc).collect())
        .unwrap_or_default();
    drop(drained_docs);
    if let Ok(mut windows) = state.cad_windows.lock() {
        windows.clear();
    }
    state.cad_viewers_open.store(0, Ordering::SeqCst);
}

/// Full application exit: teardown on a worker thread with a bounded failsafe
/// timeout so a busy watcher/converter can never hang exit, then terminate.
pub fn exit_app(app: &AppHandle) {
    if let Some(state) = app.try_state::<AppState>() {
        state.exit_requested.store(true, Ordering::SeqCst);
        state.bg_stop.store(true, Ordering::SeqCst);
        state.cad_prewarm_stop.store(true, Ordering::SeqCst);
        state.cad_prewarm_wake.store(true, Ordering::SeqCst);
    }
    let handle = app.clone();
    let _ = std::thread::Builder::new()
        .name("rasd-shutdown".into())
        .spawn(move || {
            let inner = handle.clone();
            let (tx, rx) = std::sync::mpsc::channel();
            let _ = std::thread::Builder::new()
                .name("rasd-teardown".into())
                .spawn(move || {
                    perform_teardown(&inner);
                    let _ = tx.send(());
                });
            let _ = rx.recv_timeout(std::time::Duration::from_millis(2500));
            handle.exit(0);
        });
}
