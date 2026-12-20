//! Phase 7 — Google OAuth connect/disconnect, credentials import and manual sync
//! commands. Network work runs on blocking workers; `rasd://quest-updated` is
//! emitted after every state change.

use crate::quest_service::{
    build_quest_state, emit_quest_state, rollover_store_locked, save_store_locked,
    set_sync_mode_config, sync_google_now, tokens_connected, QuestStateDto,
};
use crate::state::AppState;
use rasd_core::google_sync::{
    delete_tokens, load_client, load_tokens, manual_client, parse_credentials_json,
    revoke_token_best_effort, save_client, save_tokens, OAuthSession,
};
use rasd_core::quest::{now_iso, unlink_google_tasks};
use serde::Serialize;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::Duration;
use tauri::{AppHandle, Manager, State};

const MAX_CREDENTIALS_BYTES: u64 = 1024 * 1024;
const OAUTH_WAIT_SECS: u64 = 300;

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct GoogleClientStatusDto {
    pub configured: bool,
    pub client_id: Option<String>,
    pub source: Option<String>,
    pub saved_at: Option<String>,
    pub connected: bool,
    pub email: Option<String>,
    pub connecting: bool,
    pub sync_mode: String,
}

fn client_status(state: &AppState) -> GoogleClientStatusDto {
    let client = load_client(&state.paths.app_data_dir);
    let tokens = load_tokens(&state.paths.app_data_dir);
    let (connecting, sync_mode) = {
        let connecting = state
            .google_auth
            .lock()
            .map(|auth| auth.connecting)
            .unwrap_or(false);
        let mode = crate::quest_service::config_sync_mode(state);
        (connecting, mode)
    };
    GoogleClientStatusDto {
        configured: client.is_some(),
        client_id: client.as_ref().map(|c| c.client_id.clone()),
        source: client.as_ref().map(|c| c.source.clone()),
        saved_at: client.as_ref().map(|c| c.saved_at.clone()),
        connected: tokens.is_some(),
        email: tokens
            .as_ref()
            .map(|t| t.email.trim().to_string())
            .filter(|e| !e.is_empty()),
        connecting,
        sync_mode,
    }
}

#[tauri::command]
pub fn google_client_status(state: State<'_, AppState>) -> GoogleClientStatusDto {
    client_status(&state)
}

#[tauri::command]
pub fn google_save_client(
    state: State<'_, AppState>,
    client_id: String,
    client_secret: String,
) -> Result<GoogleClientStatusDto, String> {
    let client = manual_client(&client_id, &client_secret)?;
    save_client(&state.paths.app_data_dir, &client)?;
    Ok(client_status(&state))
}

#[tauri::command]
pub fn google_import_credentials_text(
    state: State<'_, AppState>,
    text: String,
) -> Result<GoogleClientStatusDto, String> {
    if text.len() as u64 > MAX_CREDENTIALS_BYTES {
        return Err("ملف بيانات Google أكبر من الحد المسموح (1MB).".into());
    }
    let client = parse_credentials_json(&text, "credentials_json")?;
    save_client(&state.paths.app_data_dir, &client)?;
    Ok(client_status(&state))
}

#[tauri::command]
pub fn google_import_credentials_file(
    state: State<'_, AppState>,
    path: String,
) -> Result<GoogleClientStatusDto, String> {
    let trimmed = path.trim();
    if trimmed.is_empty() {
        return Err("اختر ملف credentials.json أولاً.".into());
    }
    let file = std::path::Path::new(trimmed);
    if !file.is_file() {
        return Err("ملف credentials.json غير موجود.".into());
    }
    let meta = std::fs::metadata(file)
        .map_err(|e| format!("تعذر قراءة بيانات الملف: {e}"))?;
    if meta.len() > MAX_CREDENTIALS_BYTES {
        return Err("ملف بيانات Google أكبر من الحد المسموح (1MB).".into());
    }
    let text = std::fs::read_to_string(file)
        .map_err(|e| format!("تعذر قراءة ملف credentials.json: {e}"))?;
    let client = parse_credentials_json(&text, "credentials_file")?;
    save_client(&state.paths.app_data_dir, &client)?;
    Ok(client_status(&state))
}

struct AuthSessionGuard<'a>(&'a AppState);

impl Drop for AuthSessionGuard<'_> {
    fn drop(&mut self) {
        if let Ok(mut auth) = self.0.google_auth.lock() {
            auth.connecting = false;
            auth.cancel = None;
        }
    }
}

#[tauri::command]
pub async fn google_connect(app: AppHandle) -> Result<QuestStateDto, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<AppState>();
        let cancel = Arc::new(AtomicBool::new(false));
        {
            let mut auth = state
                .google_auth
                .lock()
                .map_err(|_| "google auth lock poisoned".to_string())?;
            if auth.connecting {
                return Err("الاتصال بحساب Google قيد التنفيذ بالفعل.".into());
            }
            auth.connecting = true;
            auth.cancel = Some(cancel.clone());
        }
        let _auth_guard = AuthSessionGuard(&state);
        if load_client(&state.paths.app_data_dir).is_none() {
            return Err(
                "أضف بيانات Google Cloud OAuth أولاً (Client ID/Secret أو credentials.json)."
                    .into(),
            );
        }

        let outcome = (|| -> Result<(), String> {
            let client = load_client(&state.paths.app_data_dir)
                .ok_or_else(|| "بيانات Google Cloud OAuth غير موجودة.".to_string())?;
            let session = OAuthSession::start(client)?;
            state
                .platform
                .open_external(&session.auth_url)
                .map_err(|e| format!("تعذر فتح صفحة تسجيل الدخول في المتصفح: {e}"))?;
            let code = session.wait_for_code(
                cancel.as_ref(),
                Duration::from_secs(OAUTH_WAIT_SECS),
            )?;
            let tokens = session.exchange_code(&code)?;
            save_tokens(&state.paths.app_data_dir, &tokens)?;
            set_sync_mode_config(&state, "google_oauth")?;
            Ok(())
        })();

        drop(_auth_guard);
        match outcome {
            Ok(()) => {
                // First sync failure keeps the connection and is surfaced via `googleLastError`.
                let _ = sync_google_now(&state);
                emit_quest_state(&app, &state);
                Ok(build_quest_state(&state))
            }
            Err(e) => {
                emit_quest_state(&app, &state);
                Err(e)
            }
        }
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
pub fn google_cancel_connect(state: State<'_, AppState>) -> Result<bool, String> {
    let auth = state
        .google_auth
        .lock()
        .map_err(|_| "google auth lock poisoned".to_string())?;
    match auth.cancel.as_ref() {
        Some(flag) => {
            flag.store(true, Ordering::SeqCst);
            Ok(true)
        }
        None => Ok(false),
    }
}

#[tauri::command]
pub async fn google_disconnect(app: AppHandle) -> Result<QuestStateDto, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<AppState>();
        let outcome = (|| -> Result<(), String> {
            let _gs = state
                .google_sync_lock
                .lock()
                .map_err(|_| "google sync lock poisoned".to_string())?;
            if let Some(tokens) = load_tokens(&state.paths.app_data_dir) {
                let token = if !tokens.refresh_token.trim().is_empty() {
                    tokens.refresh_token.clone()
                } else {
                    tokens.access_token.clone()
                };
                revoke_token_best_effort(&token);
            }
            delete_tokens(&state.paths.app_data_dir)?;
            if let Ok(mut cache) = state.google_event_cache.lock() {
                cache.clear();
            }
            if let Ok(mut last) = state.google_last_sync.lock() {
                *last = None;
            }
            if let Ok(mut err) = state.google_last_error.lock() {
                *err = None;
            }
            {
                let _guard = state
                    .quest_lock
                    .lock()
                    .map_err(|_| "quest lock poisoned".to_string())?;
                let mut store = rollover_store_locked(&state);
                if unlink_google_tasks(&mut store) {
                    store.updated_at = now_iso();
                    save_store_locked(&state, &store)?;
                }
            }
            set_sync_mode_config(&state, "local")?;
            Ok(())
        })();
        emit_quest_state(&app, &state);
        outcome?;
        Ok(build_quest_state(&state))
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn google_sync_now(app: AppHandle) -> Result<QuestStateDto, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<AppState>();
        if tokens_connected(&state).is_none() {
            return Err("حساب Google غير متصل. اتصل من الإعدادات أولاً.".into());
        }
        let result = sync_google_now(&state);
        emit_quest_state(&app, &state);
        result?;
        Ok(build_quest_state(&state))
    })
    .await
    .map_err(|e| e.to_string())?
}
