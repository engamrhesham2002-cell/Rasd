//! Phase 7 — shared quest state DTO builder, Google two-way sync engine and
//! background sync loop (ICS cache refresh every 5 minutes, Google every 60s,
//! automatic daily rollover).

use crate::state::AppState;
use chrono::{Local, TimeZone};
use rasd_core::config::{read_config_string, write_config_key};
use rasd_core::google_sync::{
    fetch_google_events, fetch_google_tasks, fetch_primary_task_list, load_client, load_tokens,
    refresh_access_token, save_tokens, tokens_need_refresh, GoogleOAuthTokens,
};
use rasd_core::quest::{
    fetch_ics_body, ics_cache_is_fresh, load_ics_cache, load_quest_store, local_day_window,
    merge_google_tasks, normalize_sync_mode, now_epoch, now_iso, parse_google_events,
    parse_ics_events, quest_progress, rollover_quest_store, save_ics_cache, save_quest_store,
    CalendarIcsCache, QuestCalendarEvent, QuestStore, QuestTask, CALENDAR_ICS_CACHE_FILE,
    DAILY_QUESTS_FILE, ICS_CACHE_MAX_AGE_SECS,
};
use serde::Serialize;
use serde_json::json;
use std::path::PathBuf;
use std::sync::atomic::Ordering;
use std::time::Duration;
use tauri::{AppHandle, Emitter, Manager};

/// Shared state snapshot sent to the HUD/drawer/settings and emitted on `rasd://quest-updated`.
#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct QuestStateDto {
    pub date: String,
    pub tasks: Vec<QuestTask>,
    pub updated_at: String,
    pub done_count: usize,
    pub total_count: usize,
    pub xp: i64,
    pub xp_goal: i64,
    pub sync_mode: String,
    pub calendar: Vec<QuestCalendarEvent>,
    pub calendar_source: String,
    pub calendar_updated_at: Option<String>,
    pub calendar_error: Option<String>,
    pub google_connected: bool,
    pub google_email: Option<String>,
    pub google_last_sync_at: Option<String>,
    pub google_last_error: Option<String>,
    pub ics_configured: bool,
    pub ics_url: Option<String>,
    pub ics_cache_updated_at: Option<String>,
}

pub const CONFIG_SYNC_MODE: &str = "sync_mode";
pub const CONFIG_ICS_URL: &str = "ics_url";

pub fn quests_path(state: &AppState) -> PathBuf {
    state.paths.app_data_dir.join(DAILY_QUESTS_FILE)
}

pub fn ics_cache_path(state: &AppState) -> PathBuf {
    state.paths.app_data_dir.join(CALENDAR_ICS_CACHE_FILE)
}

pub fn config_sync_mode(state: &AppState) -> String {
    let raw = read_config_string(&state.paths.config_file, CONFIG_SYNC_MODE);
    normalize_sync_mode(raw.as_deref()).to_string()
}

pub fn config_ics_url(state: &AppState) -> String {
    read_config_string(&state.paths.config_file, CONFIG_ICS_URL)
        .unwrap_or_default()
        .trim()
        .to_string()
}

pub fn set_sync_mode_config(state: &AppState, mode: &str) -> Result<(), String> {
    let normalized = normalize_sync_mode(Some(mode));
    write_config_key(&state.paths.config_file, CONFIG_SYNC_MODE, json!(normalized))
        .map(|_| ())
        .map_err(|e| format!("تعذر حفظ وضع المزامنة: {e}"))
}

pub fn tokens_connected(state: &AppState) -> Option<GoogleOAuthTokens> {
    load_tokens(&state.paths.app_data_dir)
}

/// Loads + applies daily rollover (caller must hold `quest_lock`).
pub fn rollover_store_locked(state: &AppState) -> QuestStore {
    let (store, _) = rollover_quest_store(&quests_path(state));
    store
}

pub fn save_store_locked(state: &AppState, store: &QuestStore) -> Result<(), String> {
    save_quest_store(&quests_path(state), store).map_err(|e| format!("تعذر حفظ مهام اليوم: {e}"))
}

/// Returns a valid access token, refreshing it transparently when near expiry.
pub fn ensure_access_token(state: &AppState) -> Result<GoogleOAuthTokens, String> {
    let dir = &state.paths.app_data_dir;
    let client = load_client(dir).ok_or_else(|| "أضف بيانات Google Cloud OAuth أولاً.".to_string())?;
    let mut tokens = load_tokens(dir).ok_or_else(|| "حساب Google غير متصل.".to_string())?;
    if tokens_need_refresh(&tokens, now_epoch()) {
        tokens = refresh_access_token(&client, &tokens)?;
        save_tokens(dir, &tokens)?;
    }
    Ok(tokens)
}

pub fn format_epoch_local(epoch: i64) -> Option<String> {
    Local
        .timestamp_opt(epoch, 0)
        .single()
        .map(|dt| dt.format("%Y-%m-%d %H:%M").to_string())
}

fn status_for_now(ev: &QuestCalendarEvent, now: i64) -> &'static str {
    if ev.starts_at <= now && now < ev.ends_at {
        "now"
    } else if ev.starts_at > now {
        "upcoming"
    } else {
        "done"
    }
}

/// Builds the shared quest/sync/calendar DTO from persisted state.
pub fn build_quest_state(state: &AppState) -> QuestStateDto {
    let store = load_quest_store(&quests_path(state));
    let (done_count, total_count, xp, xp_goal) = quest_progress(&store.tasks);
    let sync_mode = config_sync_mode(state);
    let ics_url_raw = config_ics_url(state);
    let ics_configured = !ics_url_raw.is_empty();
    let ics_url = if ics_configured {
        Some(ics_url_raw.clone())
    } else {
        None
    };

    let cache = load_ics_cache(&ics_cache_path(state));
    let cache_matches = cache
        .as_ref()
        .map(|c| !ics_url_raw.is_empty() && c.url == ics_url_raw)
        .unwrap_or(false);
    let ics_cache_updated_at = if cache_matches {
        cache.as_ref().map(|c| c.fetched_at.clone())
    } else {
        None
    };

    let now = now_epoch();
    let today = rasd_core::quest::today_string();
    let (window_start, window_end) = local_day_window(&today);

    let tokens = tokens_connected(state);
    let google_connected = tokens.is_some();
    let google_email = tokens
        .as_ref()
        .map(|t| t.email.trim().to_string())
        .filter(|e| !e.is_empty());
    let google_last_sync = state.google_last_sync.lock().ok().and_then(|g| *g);
    let google_last_sync_at = google_last_sync.and_then(format_epoch_local);
    let google_last_error = state.google_last_error.lock().ok().and_then(|g| g.clone());
    let calendar_error = state.quest_calendar_error.lock().ok().and_then(|g| g.clone());

    let mut calendar: Vec<QuestCalendarEvent> = Vec::new();
    let mut calendar_source = "none".to_string();
    let mut calendar_updated_at: Option<String> = None;
    let mut calendar_error_out: Option<String> = None;

    match sync_mode.as_str() {
        "ics" if ics_configured => {
            calendar_source = "ics".to_string();
            calendar_error_out = calendar_error;
            if cache_matches {
                if let Some(c) = &cache {
                    calendar_updated_at = Some(c.fetched_at.clone());
                    calendar = parse_ics_events(&c.body, window_start, window_end, now);
                }
            }
        }
        "google_oauth" => {
            calendar_source = "google".to_string();
            calendar_updated_at = google_last_sync_at.clone();
            calendar_error_out = google_last_error.clone();
            if let Ok(cache) = state.google_event_cache.lock() {
                calendar = cache
                    .iter()
                    .filter(|e| e.starts_at < window_end && e.ends_at > window_start)
                    .cloned()
                    .map(|mut e| {
                        e.status = status_for_now(&e, now).to_string();
                        e
                    })
                    .collect();
            }
            calendar.sort_by(|a, b| {
                a.starts_at
                    .cmp(&b.starts_at)
                    .then_with(|| a.title.cmp(&b.title))
            });
        }
        _ => {}
    }

    QuestStateDto {
        date: store.date,
        tasks: store.tasks,
        updated_at: store.updated_at,
        done_count,
        total_count,
        xp,
        xp_goal,
        sync_mode,
        calendar,
        calendar_source,
        calendar_updated_at,
        calendar_error: calendar_error_out,
        google_connected,
        google_email,
        google_last_sync_at,
        google_last_error,
        ics_configured,
        ics_url,
        ics_cache_updated_at,
    }
}

pub fn emit_quest_state(app: &AppHandle, state: &AppState) {
    let dto = build_quest_state(state);
    let _ = app.emit("rasd://quest-updated", dto);
}

fn sync_google_locked(state: &AppState) -> Result<bool, String> {
    let outcome = (|| -> Result<bool, String> {
        let tokens = ensure_access_token(state)?;
        let mut changed = false;

        // 1) Google Tasks -> local daily quests
        if let Some(list_id) = fetch_primary_task_list(&tokens.access_token)? {
            let remote = fetch_google_tasks(&tokens.access_token, &list_id)?;
            let today = rasd_core::quest::today_string();
            let _quest_guard = state
                .quest_lock
                .lock()
                .map_err(|_| "quest lock poisoned".to_string())?;
            let mut store = rollover_store_locked(state);
            if merge_google_tasks(&mut store, &remote, &today) {
                save_store_locked(state, &store)?;
                changed = true;
            }
        }

        // 2) Google Calendar -> today's event cache
        let today = rasd_core::quest::today_string();
        let (window_start, window_end) = local_day_window(&today);
        let items = fetch_google_events(&tokens.access_token, window_start, window_end)?;
        let events = parse_google_events(&items, window_start, window_end, now_epoch());
        if let Ok(mut cache) = state.google_event_cache.lock() {
            *cache = events;
        }
        Ok(changed)
    })();

    match outcome {
        Ok(changed) => {
            if let Ok(mut last) = state.google_last_sync.lock() {
                *last = Some(now_epoch());
            }
            if let Ok(mut err) = state.google_last_error.lock() {
                *err = None;
            }
            Ok(changed)
        }
        Err(e) => {
            if let Ok(mut err) = state.google_last_error.lock() {
                *err = Some(e.clone());
            }
            Err(e)
        }
    }
}

/// Runs a full two-way Google sync (Tasks + Calendar) under the Google sync lock.
pub fn sync_google_now(state: &AppState) -> Result<bool, String> {
    let _guard = state
        .google_sync_lock
        .lock()
        .map_err(|_| "google sync lock poisoned".to_string())?;
    sync_google_locked(state)
}

/// Non-blocking variant for the background thread: skips when a sync is already running.
pub fn try_sync_google_now(state: &AppState) -> Option<Result<bool, String>> {
    let guard = state.google_sync_lock.try_lock().ok()?;
    let result = sync_google_locked(state);
    drop(guard);
    Some(result)
}

/// Fetches the configured ICS feed and stores it in `calendar_ics_cache.json`.
pub fn refresh_ics_now(state: &AppState) -> Result<QuestStateDto, String> {
    let url = config_ics_url(state);
    if url.is_empty() {
        return Err("أضف رابط تقويم ICS أولاً في الإعدادات.".into());
    }
    let fetched = fetch_ics_body(&url);
    match fetched {
        Ok(body) => {
            let cache = CalendarIcsCache {
                url: url.clone(),
                fetched_at: now_iso(),
                fetched_epoch: now_epoch(),
                body,
            };
            {
                let _guard = state
                    .quest_lock
                    .lock()
                    .map_err(|_| "quest lock poisoned".to_string())?;
                save_ics_cache(&ics_cache_path(state), &cache)
                    .map_err(|e| format!("تعذر حفظ كاش تقويم ICS: {e}"))?;
            }
            if let Ok(mut err) = state.quest_calendar_error.lock() {
                *err = None;
            }
            Ok(build_quest_state(state))
        }
        Err(e) => {
            if let Ok(mut err) = state.quest_calendar_error.lock() {
                *err = Some(e.clone());
            }
            Err(e)
        }
    }
}

/// Background loop: daily rollover, ICS cache refresh (5 min) and Google sync (60 s).
pub fn spawn_background(app: AppHandle) {
    let Some(state) = app.try_state::<AppState>() else {
        return;
    };
    let stop = state.bg_stop.clone();
    let _ = std::thread::Builder::new()
        .name("rasd-quest-sync".to_string())
        .spawn(move || {
            let mut last_google_attempt: i64 = 0;
            let mut last_ics_attempt: i64 = 0;
            while !stop.load(Ordering::SeqCst) {
                for _ in 0..10 {
                    if stop.load(Ordering::SeqCst) {
                        return;
                    }
                    std::thread::sleep(Duration::from_millis(500));
                }
                if stop.load(Ordering::SeqCst) {
                    return;
                }
                let Some(state) = app.try_state::<AppState>() else {
                    return;
                };
                let mut emit = false;

                // Automatic daily rollover.
                if let Ok(_guard) = state.quest_lock.lock() {
                    let (_, changed) = rollover_quest_store(&quests_path(&state));
                    if changed {
                        emit = true;
                    }
                }

                let mode = config_sync_mode(&state);
                let now = now_epoch();
                match mode.as_str() {
                    "ics" => {
                        let url = config_ics_url(&state);
                        if !url.is_empty() {
                            let cache = load_ics_cache(&ics_cache_path(&state));
                            let fresh = cache
                                .as_ref()
                                .map(|c| {
                                    ics_cache_is_fresh(c, &url, now, ICS_CACHE_MAX_AGE_SECS)
                                })
                                .unwrap_or(false);
                            if !fresh && now.saturating_sub(last_ics_attempt) >= 60 {
                                last_ics_attempt = now;
                                match fetch_ics_body(&url) {
                                    Ok(body) => {
                                        let cache = CalendarIcsCache {
                                            url: url.clone(),
                                            fetched_at: now_iso(),
                                            fetched_epoch: now_epoch(),
                                            body,
                                        };
                                        let saved = match state.quest_lock.lock() {
                                            Ok(_guard) => save_ics_cache(
                                                &ics_cache_path(&state),
                                                &cache,
                                            )
                                            .map_err(|e| e.to_string()),
                                            Err(_) => Err("quest lock poisoned".to_string()),
                                        };
                                        if let Ok(mut err) = state.quest_calendar_error.lock() {
                                            *err = saved.err();
                                        }
                                        emit = true;
                                    }
                                    Err(e) => {
                                        let changed = match state.quest_calendar_error.lock() {
                                            Ok(mut guard) => {
                                                let differs = guard.as_deref() != Some(e.as_str());
                                                *guard = Some(e);
                                                differs
                                            }
                                            Err(_) => false,
                                        };
                                        if changed {
                                            emit = true;
                                        }
                                    }
                                }
                            }
                        }
                    }
                    "google_oauth"
                        if now.saturating_sub(last_google_attempt) >= 60
                            && tokens_connected(&state).is_some() =>
                    {
                        last_google_attempt = now;
                        if try_sync_google_now(&state).is_some() {
                            emit = true;
                        }
                    }
                    _ => {}
                }

                if emit {
                    emit_quest_state(&app, &state);
                }
            }
        });
}
