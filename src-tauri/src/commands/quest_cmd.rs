//! Phase 7 — user profile/onboarding and Daily Quest commands.
//!
//! All file/network work runs on blocking workers; `rasd://quest-updated` is
//! emitted after every mutation so the HUD, drawer and settings stay in sync.

use crate::quest_service::{
    build_quest_state, config_sync_mode, emit_quest_state, ensure_access_token,
    refresh_ics_now, rollover_store_locked, save_store_locked, sync_google_now, tokens_connected,
    QuestStateDto,
};
use crate::state::AppState;
use rasd_core::config::{read_config_map, update_config};
use rasd_core::db;
use rasd_core::google_sync::{
    create_google_task, delete_google_task, fetch_primary_task_list, toggle_google_task,
};
use rasd_core::quest::{
    now_iso, today_string, QuestTask, GENERAL_PROJECT,
};
use serde::Serialize;
use serde_json::Value;
use tauri::{AppHandle, Manager, State};

pub const CONFIG_USER_NAME: &str = "user_name";
pub const CONFIG_USER_ONBOARDED: &str = "user_name_onboarded";

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ProfileDto {
    pub name: Option<String>,
    pub onboarded: bool,
}

fn truthy(value: Option<&Value>) -> bool {
    match value {
        Some(Value::Bool(b)) => *b,
        Some(Value::Number(n)) => n.as_i64().map(|x| x != 0).unwrap_or(false),
        Some(Value::String(s)) => matches!(
            s.trim().to_ascii_lowercase().as_str(),
            "true" | "1" | "yes" | "on"
        ),
        _ => false,
    }
}

fn test_home_active() -> bool {
    std::env::var_os("RASD_TEST_HOME")
        .map(|v| !v.is_empty())
        .unwrap_or(false)
}

fn read_profile(state: &AppState) -> ProfileDto {
    let map = read_config_map(&state.paths.config_file);
    let cfg_name = map
        .get(CONFIG_USER_NAME)
        .and_then(|v| v.as_str())
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty());
    let cfg_onboarded = truthy(map.get(CONFIG_USER_ONBOARDED));

    let (db_name, db_onboarded) = match state.db.lock() {
        Ok(conn) => (
            db::get_app_setting(&conn, CONFIG_USER_NAME)
                .map(|s| s.trim().to_string())
                .filter(|s| !s.is_empty()),
            db::get_app_setting(&conn, CONFIG_USER_ONBOARDED)
                .map(|s| truthy(Some(&Value::String(s))))
                .unwrap_or(false),
        ),
        Err(_) => (None, false),
    };

    let name = cfg_name.or(db_name);
    let onboarded = if test_home_active() {
        true
    } else {
        cfg_onboarded || db_onboarded
    };
    ProfileDto { name, onboarded }
}

#[tauri::command]
pub fn profile_get(state: State<'_, AppState>) -> ProfileDto {
    read_profile(&state)
}

#[tauri::command]
pub fn profile_set(state: State<'_, AppState>, name: String) -> Result<ProfileDto, String> {
    let trimmed = name.trim().to_string();
    if trimmed.is_empty() {
        return Err("اكتب اسمك أولاً.".into());
    }
    if trimmed.chars().count() > 60 {
        return Err("الاسم طويل جداً (60 حرفاً كحد أقصى).".into());
    }
    update_config(&state.paths.config_file, |map| {
        map.insert(CONFIG_USER_NAME.to_string(), Value::String(trimmed.clone()));
        map.insert(CONFIG_USER_ONBOARDED.to_string(), Value::Bool(true));
    })
    .map_err(|e| format!("تعذر حفظ الاسم في الإعدادات: {e}"))?;
    {
        let conn = state
            .db
            .lock()
            .map_err(|_| "database lock poisoned".to_string())?;
        db::set_app_setting(&conn, CONFIG_USER_NAME, &trimmed)
            .map_err(|e| format!("تعذر حفظ الاسم في قاعدة البيانات: {e}"))?;
        db::set_app_setting(&conn, CONFIG_USER_ONBOARDED, "true")
            .map_err(|e| format!("تعذر حفظ حالة الإعداد: {e}"))?;
    }
    Ok(ProfileDto {
        name: Some(trimmed),
        onboarded: true,
    })
}

/// Returns the current quest snapshot, applying next-day rollover first.
#[tauri::command]
pub fn quest_get_state(state: State<'_, AppState>) -> QuestStateDto {
    if let Ok(_guard) = state.quest_lock.lock() {
        let _ = rollover_store_locked(&state);
    }
    build_quest_state(&state)
}

fn record_google_error(state: &AppState, message: &str) {
    if let Ok(mut err) = state.google_last_error.lock() {
        *err = Some(message.to_string());
    }
}

fn clear_google_error(state: &AppState) {
    if let Ok(mut err) = state.google_last_error.lock() {
        *err = None;
    }
}

fn find_task(state: &AppState, id: &str) -> Result<Option<QuestTask>, String> {
    let _guard = state
        .quest_lock
        .lock()
        .map_err(|_| "quest lock poisoned".to_string())?;
    let store = rollover_store_locked(state);
    Ok(store.tasks.into_iter().find(|t| t.id == id))
}

fn add_task_blocking(
    state: &AppState,
    title: String,
    project: String,
    urgent: bool,
) -> Result<(), String> {
    let title = title.trim().to_string();
    if title.is_empty() {
        return Err("عنوان المهمة مطلوب.".into());
    }
    if title.chars().count() > 200 {
        return Err("عنوان المهمة طويل جداً (200 حرف كحد أقصى).".into());
    }
    let project = if project.trim().is_empty() {
        GENERAL_PROJECT.to_string()
    } else {
        project.trim().to_string()
    };
    let mode = config_sync_mode(state);
    let use_google = mode == "google_oauth" && tokens_connected(state).is_some();

    let mut remote: Option<(String, String)> = None;
    if use_google {
        let res = (|| -> Result<(String, String), String> {
            let _gs = state
                .google_sync_lock
                .lock()
                .map_err(|_| "google sync lock poisoned".to_string())?;
            let tokens = ensure_access_token(state)?;
            let list_id = fetch_primary_task_list(&tokens.access_token)?
                .ok_or_else(|| "لم يتم العثور على قائمة مهام في حساب Google.".to_string())?;
            let today = today_string();
            let due = format!("{today}T00:00:00.000Z");
            let notes = format!("راصد — المشروع: {project}");
            let created =
                create_google_task(&tokens.access_token, &list_id, &title, &notes, Some(&due))?;
            if created.id.trim().is_empty() {
                return Err("لم يُرجع Google Tasks معرّف المهمة الجديدة.".into());
            }
            Ok((created.id, list_id))
        })();
        match res {
            Ok(info) => {
                clear_google_error(state);
                remote = Some(info);
            }
            Err(e) => {
                record_google_error(state, &e);
                return Err(e);
            }
        }
    }

    let today = today_string();
    let mut task = QuestTask::new_local(title, project, urgent, &today);
    if let Some((remote_id, list_id)) = remote {
        task.id = format!("g_{remote_id}");
        task.source = "google".to_string();
        task.remote_id = Some(remote_id);
        task.remote_list_id = Some(list_id);
    }
    let _guard = state
        .quest_lock
        .lock()
        .map_err(|_| "quest lock poisoned".to_string())?;
    let mut store = rollover_store_locked(state);
    store.tasks.push(task);
    store.updated_at = now_iso();
    save_store_locked(state, &store)
}

#[tauri::command]
pub async fn quest_add_task(
    app: AppHandle,
    title: String,
    project: String,
    urgent: bool,
) -> Result<QuestStateDto, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<AppState>();
        let result = add_task_blocking(&state, title, project, urgent);
        emit_quest_state(&app, &state);
        result?;
        Ok(build_quest_state(&state))
    })
    .await
    .map_err(|e| e.to_string())?
}

fn toggle_task_blocking(state: &AppState, id: &str) -> Result<(), String> {
    let Some(task) = find_task(state, id)? else {
        return Err("المهمة غير موجودة.".into());
    };
    let new_done = !task.done;
    if let Some(remote_id) = task.remote_id.clone().filter(|r| !r.trim().is_empty()) {
        let res = (|| -> Result<(), String> {
            let _gs = state
                .google_sync_lock
                .lock()
                .map_err(|_| "google sync lock poisoned".to_string())?;
            let tokens = ensure_access_token(state)?;
            let list_id = match task.remote_list_id.clone().filter(|l| !l.trim().is_empty()) {
                Some(l) => l,
                None => fetch_primary_task_list(&tokens.access_token)?
                    .ok_or_else(|| "لم يتم العثور على قائمة مهام في حساب Google.".to_string())?,
            };
            toggle_google_task(&tokens.access_token, &list_id, &remote_id, new_done)
                .map(|_| ())
        })();
        match res {
            Ok(()) => clear_google_error(state),
            Err(e) => {
                record_google_error(state, &e);
                return Err(e);
            }
        }
    }
    let _guard = state
        .quest_lock
        .lock()
        .map_err(|_| "quest lock poisoned".to_string())?;
    let mut store = rollover_store_locked(state);
    let Some(target) = store.tasks.iter_mut().find(|t| t.id == id) else {
        return Err("المهمة غير موجودة.".into());
    };
    target.done = new_done;
    target.completed_at = if new_done { Some(now_iso()) } else { None };
    store.updated_at = now_iso();
    save_store_locked(state, &store)
}

#[tauri::command]
pub async fn quest_toggle_task(app: AppHandle, id: String) -> Result<QuestStateDto, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<AppState>();
        let result = toggle_task_blocking(&state, &id);
        emit_quest_state(&app, &state);
        result?;
        Ok(build_quest_state(&state))
    })
    .await
    .map_err(|e| e.to_string())?
}

fn delete_task_blocking(state: &AppState, id: &str) -> Result<(), String> {
    let Some(task) = find_task(state, id)? else {
        return Err("المهمة غير موجودة.".into());
    };
    if let Some(remote_id) = task.remote_id.clone().filter(|r| !r.trim().is_empty()) {
        let res = (|| -> Result<(), String> {
            let _gs = state
                .google_sync_lock
                .lock()
                .map_err(|_| "google sync lock poisoned".to_string())?;
            let tokens = ensure_access_token(state)?;
            let list_id = match task.remote_list_id.clone().filter(|l| !l.trim().is_empty()) {
                Some(l) => l,
                None => fetch_primary_task_list(&tokens.access_token)?
                    .ok_or_else(|| "لم يتم العثور على قائمة مهام في حساب Google.".to_string())?,
            };
            delete_google_task(&tokens.access_token, &list_id, &remote_id)
        })();
        match res {
            Ok(()) => clear_google_error(state),
            Err(e) => {
                record_google_error(state, &e);
                return Err(e);
            }
        }
    }
    let _guard = state
        .quest_lock
        .lock()
        .map_err(|_| "quest lock poisoned".to_string())?;
    let mut store = rollover_store_locked(state);
    let before = store.tasks.len();
    store.tasks.retain(|t| t.id != id);
    if store.tasks.len() != before {
        store.updated_at = now_iso();
        save_store_locked(state, &store)?;
    }
    Ok(())
}

#[tauri::command]
pub async fn quest_delete_task(app: AppHandle, id: String) -> Result<QuestStateDto, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<AppState>();
        let result = delete_task_blocking(&state, &id);
        emit_quest_state(&app, &state);
        result?;
        Ok(build_quest_state(&state))
    })
    .await
    .map_err(|e| e.to_string())?
}

fn clear_completed_blocking(state: &AppState) -> Result<(), String> {
    let done_linked: Vec<(String, Option<String>)> = {
        let _guard = state
            .quest_lock
            .lock()
            .map_err(|_| "quest lock poisoned".to_string())?;
        let store = rollover_store_locked(state);
        store
            .tasks
            .iter()
            .filter(|t| t.done && t.remote_id.as_deref().map(|r| !r.trim().is_empty()).unwrap_or(false))
            .map(|t| (t.remote_id.clone().unwrap_or_default(), t.remote_list_id.clone()))
            .collect()
    };

    if !done_linked.is_empty() {
        let res = (|| -> Result<(), String> {
            let _gs = state
                .google_sync_lock
                .lock()
                .map_err(|_| "google sync lock poisoned".to_string())?;
            let tokens = ensure_access_token(state)?;
            for (remote_id, remote_list) in &done_linked {
                let list_id = match remote_list.clone().filter(|l| !l.trim().is_empty()) {
                    Some(l) => l,
                    None => fetch_primary_task_list(&tokens.access_token)?.ok_or_else(|| {
                        "لم يتم العثور على قائمة مهام في حساب Google.".to_string()
                    })?,
                };
                delete_google_task(&tokens.access_token, &list_id, remote_id)?;
            }
            Ok(())
        })();
        match res {
            Ok(()) => clear_google_error(state),
            Err(e) => {
                record_google_error(state, &e);
                return Err(e);
            }
        }
    }

    let _guard = state
        .quest_lock
        .lock()
        .map_err(|_| "quest lock poisoned".to_string())?;
    let mut store = rollover_store_locked(state);
    let before = store.tasks.len();
    store.tasks.retain(|t| !t.done);
    if store.tasks.len() != before {
        store.updated_at = now_iso();
        save_store_locked(state, &store)?;
    }
    Ok(())
}

#[tauri::command]
pub async fn quest_clear_completed(app: AppHandle) -> Result<QuestStateDto, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<AppState>();
        let result = clear_completed_blocking(&state);
        emit_quest_state(&app, &state);
        result?;
        Ok(build_quest_state(&state))
    })
    .await
    .map_err(|e| e.to_string())?
}

/// Manual calendar refresh: re-fetches ICS or runs a Google sync for the active mode.
#[tauri::command]
pub async fn quest_refresh_calendar(app: AppHandle) -> Result<QuestStateDto, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<AppState>();
        let mode = config_sync_mode(&state);
        let result: Result<(), String> = match mode.as_str() {
            "ics" => refresh_ics_now(&state).map(|_| ()),
            "google_oauth" => {
                if tokens_connected(&state).is_none() {
                    Err("حساب Google غير متصل. اتصل من الإعدادات أولاً.".into())
                } else {
                    sync_google_now(&state).map(|_| ())
                }
            }
            _ => Ok(()),
        };
        emit_quest_state(&app, &state);
        result?;
        Ok(build_quest_state(&state))
    })
    .await
    .map_err(|e| e.to_string())?
}

/// Keeps the `json!` import used by tests/helpers compact without warnings.
#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn truthy_accepts_bool_numbers_and_strings() {
        assert!(truthy(Some(&Value::Bool(true))));
        assert!(!truthy(Some(&Value::Bool(false))));
        assert!(truthy(Some(&json!("TRUE"))));
        assert!(truthy(Some(&json!("1"))));
        assert!(truthy(Some(&json!("yes"))));
        assert!(truthy(Some(&json!(2))));
        assert!(!truthy(Some(&json!("no"))));
        assert!(!truthy(None));
    }
}
