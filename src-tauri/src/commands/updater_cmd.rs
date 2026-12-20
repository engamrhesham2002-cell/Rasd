//! Phase 7 — GitHub release updater commands: check, state, snooze and
//! SHA-256 verified installer download with immediate / next-launch install.
//!
//! Process spawning is Windows-only and stays in this Tauri shell; the core
//! updater module remains 100% OS-agnostic.

use crate::state::AppState;
use rasd_core::config::APP_VERSION;
use rasd_core::db;
use rasd_core::updater::{
    download_installer, downloads_dir, fetch_latest_release, is_newer_version,
    prepare_pending_update, queue_pending_update, update_bat_path, write_update_bat,
    write_update_failure, PendingUpdate, ReleaseInfo,
};
use serde::Serialize;
use serde_json::json;
use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use tauri::{AppHandle, Emitter, Manager, State};

pub const SNOOZE_SETTING_KEY: &str = "updates_snooze_until";
pub const DEFAULT_SNOOZE_HOURS: u32 = 24;
pub const MAX_SNOOZE_HOURS: u32 = 168;

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct UpdateCheckDto {
    pub current_version: String,
    pub available: bool,
    pub release: Option<ReleaseInfo>,
    pub snoozed: bool,
    pub snoozed_until: Option<i64>,
    pub checked_at: i64,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct UpdaterStateDto {
    pub current_version: String,
    pub release: Option<ReleaseInfo>,
    pub snoozed_until: Option<i64>,
    pub snooze_active: bool,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct UpdateDownloadDto {
    pub release: ReleaseInfo,
    pub pending: PendingUpdate,
    pub mode: String,
}

fn now_epoch() -> i64 {
    chrono::Utc::now().timestamp()
}

fn snooze_until(state: &AppState) -> Option<i64> {
    let conn = state.db.lock().ok()?;
    db::get_app_setting(&conn, SNOOZE_SETTING_KEY)
        .and_then(|raw| raw.trim().parse::<i64>().ok())
        .filter(|v| *v > 0)
}

fn snooze_active(until: Option<i64>, now: i64) -> bool {
    until.map(|u| u > now).unwrap_or(false)
}

fn cached_release(state: &AppState) -> Option<ReleaseInfo> {
    state.updater_release.lock().ok().and_then(|g| g.clone())
}

#[tauri::command]
pub fn updater_state(state: State<'_, AppState>) -> UpdaterStateDto {
    let now = now_epoch();
    let until = snooze_until(&state);
    UpdaterStateDto {
        current_version: APP_VERSION.to_string(),
        release: cached_release(&state),
        snoozed_until: until,
        snooze_active: snooze_active(until, now),
    }
}

/// RAII reset of the "check running" flag, including early returns/errors.
struct CheckGuard<'a>(&'a AtomicBool);

impl Drop for CheckGuard<'_> {
    fn drop(&mut self) {
        self.0.store(false, Ordering::SeqCst);
    }
}

#[tauri::command]
pub async fn updater_check(app: AppHandle, force: bool) -> Result<UpdateCheckDto, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<AppState>();
        if state.updater_check_running.swap(true, Ordering::SeqCst) {
            return Err("فحص التحديثات قيد التنفيذ بالفعل.".into());
        }
        let _guard = CheckGuard(&state.updater_check_running);

        let now = now_epoch();
        let until = snooze_until(&state);
        let active = snooze_active(until, now);

        // Automatic (non-forced) checks honour an active snooze using the cached release.
        if !force && active {
            if let Some(release) = cached_release(&state) {
                let available = is_newer_version(&release.tag, APP_VERSION);
                return Ok(UpdateCheckDto {
                    current_version: APP_VERSION.to_string(),
                    available,
                    release: Some(release),
                    snoozed: true,
                    snoozed_until: until,
                    checked_at: now,
                });
            }
        }

        let release = fetch_latest_release()?;
        let available = is_newer_version(&release.tag, APP_VERSION);
        if let Ok(mut cached) = state.updater_release.lock() {
            *cached = Some(release.clone());
        }
        Ok(UpdateCheckDto {
            current_version: APP_VERSION.to_string(),
            available,
            release: Some(release),
            snoozed: !force && active,
            snoozed_until: until,
            checked_at: now,
        })
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
pub fn updater_snooze(
    state: State<'_, AppState>,
    hours: Option<u32>,
) -> Result<UpdaterStateDto, String> {
    let hours = hours
        .unwrap_or(DEFAULT_SNOOZE_HOURS)
        .clamp(1, MAX_SNOOZE_HOURS);
    let until = now_epoch() + (hours as i64) * 3600;
    {
        let conn = state
            .db
            .lock()
            .map_err(|_| "database lock poisoned".to_string())?;
        db::set_app_setting(&conn, SNOOZE_SETTING_KEY, &until.to_string())
            .map_err(|e| format!("تعذر حفظ تأجيل التحديث: {e}"))?;
    }
    Ok(UpdaterStateDto {
        current_version: APP_VERSION.to_string(),
        release: cached_release(&state),
        snoozed_until: Some(until),
        snooze_active: true,
    })
}

/// Clears the download cancel slot when the command returns (success or error).
struct DownloadSlotGuard<'a>(&'a AppState);

impl Drop for DownloadSlotGuard<'_> {
    fn drop(&mut self) {
        if let Ok(mut slot) = self.0.updater_download_cancel.lock() {
            *slot = None;
        }
    }
}

#[cfg(windows)]
fn spawn_update_bat(bat: &Path) -> Result<(), String> {
    use std::os::windows::process::CommandExt;
    use std::process::{Command, Stdio};
    const CREATE_NO_WINDOW: u32 = 0x0800_0000;
    const DETACHED_PROCESS: u32 = 0x0000_0008;
    Command::new("cmd.exe")
        .arg("/C")
        .arg(bat)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .creation_flags(CREATE_NO_WINDOW | DETACHED_PROCESS)
        .spawn()
        .map(|_| ())
        .map_err(|e| format!("تعذر تشغيل مساعد التحديث: {e}"))
}

#[cfg(not(windows))]
fn spawn_update_bat(_bat: &Path) -> Result<(), String> {
    Err("التثبيت التلقائي للتحديثات متاح على Windows فقط حالياً.".into())
}

#[tauri::command]
pub async fn updater_download(
    app: AppHandle,
    mode: String,
) -> Result<UpdateDownloadDto, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let mode = mode.trim().to_string();
        if mode != "now" && mode != "next_launch" {
            return Err("وضع تثبيت التحديث غير معروف.".into());
        }
        if !cfg!(windows) {
            return Err("التثبيت التلقائي للتحديثات متاح على Windows فقط حالياً.".into());
        }
        let state = app.state::<AppState>();
        let _busy = crate::state::BusyGuard::enter(&state.active_updates);

        let release = cached_release(&state).ok_or_else(|| {
            "افحص التحديثات أولاً ثم حاول التنزيل مرة أخرى.".to_string()
        })?;
        if !is_newer_version(&release.tag, APP_VERSION) {
            return Err("لا يوجد تحديث أحدث متاح للتنزيل.".into());
        }
        if release.asset.is_none() {
            return Err(
                "هذا الإصدار لا يحتوي على ملف تثبيت Windows (.exe) موثّق SHA-256.".into(),
            );
        }

        let cancel = Arc::new(AtomicBool::new(false));
        {
            let mut slot = state
                .updater_download_cancel
                .lock()
                .map_err(|_| "update lock poisoned".to_string())?;
            if slot.is_some() {
                return Err("يوجد تنزيل تحديث قيد التنفيذ بالفعل.".into());
            }
            *slot = Some(cancel.clone());
        }
        let _slot_guard = DownloadSlotGuard(&state);

        let app_data = state.paths.app_data_dir.clone();
        let dest = downloads_dir(&app_data);
        let progress_app = app.clone();
        let tag = release.tag.clone();
        let mut last_percent = u32::MAX;
        let mut on_progress = |downloaded: u64, total: u64| {
            let percent = if total > 0 {
                ((downloaded as f64 / total as f64) * 100.0).clamp(0.0, 100.0)
            } else {
                0.0
            };
            let rounded = percent.round() as u32;
            if rounded == last_percent && downloaded != total {
                return;
            }
            last_percent = rounded;
            let _ = progress_app.emit(
                "rasd://update-progress",
                json!({
                    "tag": tag,
                    "downloaded": downloaded,
                    "total": total,
                    "percent": percent,
                }),
            );
        };

        let downloaded = download_installer(&release, &dest, cancel.as_ref(), &mut on_progress)
            .inspect_err(|e| {
                write_update_failure(&app_data, e);
            })?;

        let exe_path = std::env::current_exe()
            .map_err(|e| format!("تعذر تحديد مسار برنامج راصد الحالي: {e}"))?;
        let target_dir = exe_path
            .parent()
            .map(|p| p.to_path_buf())
            .unwrap_or_else(|| app_data.clone());
        let pending = queue_pending_update(
            &app_data,
            &downloaded.path,
            &mode,
            &release.tag,
            &target_dir,
            &exe_path,
            &downloaded.sha256,
            downloaded.size,
        )?;

        if mode == "now" {
            let bat = write_update_bat(&app_data, &pending, std::process::id(), true)?;
            if let Err(e) = spawn_update_bat(&bat) {
                write_update_failure(&app_data, &e);
                return Err(format!(
                    "{e} — حُفظ التحديث وسيُطبَّق عند إعادة تشغيل راصد."
                ));
            }
        }

        Ok(UpdateDownloadDto {
            release,
            pending,
            mode,
        })
    })
    .await
    .map_err(|e| e.to_string())?
}

/// Applies a queued update before the main UI starts (Windows only).
/// Returns `true` when the caller must tear down and exit immediately.
#[cfg(windows)]
pub fn apply_pending_update_on_startup(app: &AppHandle) -> bool {
    let Some(state) = app.try_state::<AppState>() else {
        return false;
    };
    let app_data = state.paths.app_data_dir.clone();
    let pid = std::process::id();
    match prepare_pending_update(&app_data, APP_VERSION, pid, true) {
        Ok(Some(_pending)) => {
            let bat = update_bat_path(&app_data);
            match spawn_update_bat(&bat) {
                Ok(()) => true,
                Err(e) => {
                    write_update_failure(&app_data, &e);
                    false
                }
            }
        }
        Ok(None) => false,
        Err(e) => {
            write_update_failure(&app_data, &e);
            false
        }
    }
}

#[cfg(not(windows))]
pub fn apply_pending_update_on_startup(_app: &AppHandle) -> bool {
    false
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn crate_version_matches_core_app_version() {
        assert_eq!(APP_VERSION, format!("v{}", env!("CARGO_PKG_VERSION")));
    }
}
