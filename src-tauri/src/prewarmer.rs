//! Adaptive RAM / CPU / battery-aware background CAD prewarmer.
//!
//! A single low-priority thread walks the active LOG root for DWG/DXF drawings
//! and warms the cached vector geometry (or the fast preview for oversized
//! drawings). Every batch and every drawing re-evaluates the shared resource
//! policy: available RAM < 2.2 GB, RAM load >= 84 %, CPU >= 72 %, battery saver
//! or battery <= 20 %, an active user (idle < 45 s) or an open CAD viewer window
//! all pause the prewarmer. Closing the viewer or changing the mode wakes it.

use crate::state::AppState;
use rasd_core::cad::preview::{fast_preview, FAST_PREVIEW_THRESHOLD_BYTES};
use rasd_core::cad::{warm_document, CadError};
use rasd_core::config::{read_config_map, write_config_key, AppPaths};
use rasd_core::log_map;
use rasd_core::resource_policy::{
    evaluate_adaptive_policy_with_override, AdaptiveResourcePolicy, AdaptiveTelemetry,
    PrewarmContext, ResourceMode,
};
use rasd_platform::PlatformServices;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::HashSet;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, UNIX_EPOCH};
use tauri::{AppHandle, Manager};
use walkdir::{DirEntry, WalkDir};

pub const CONFIG_PREWARM_ENABLED: &str = "cad_prewarm_enabled";
pub const CONFIG_RESOURCE_MODE: &str = "cad_resource_mode";
const MAX_CANDIDATES: usize = 600;
const PAUSED_POLL_MS: u64 = 5_000;
const SLEEP_SLICE_MS: u64 = 250;

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct PrewarmStatus {
    pub enabled: bool,
    pub running: bool,
    /// Selected effective mode: `eco` | `balanced` | `performance`.
    pub mode: String,
    /// User setting: `auto` | `eco` | `balanced` | `performance`.
    pub mode_override: String,
    pub prewarm_allowed: bool,
    pub pause_reasons: Vec<String>,
    pub viewer_open: bool,
    pub interval_ms: u64,
    pub batch_size: usize,
    pub max_concurrent: usize,
    pub low_impact: bool,
    pub candidate_count: usize,
    pub warmed_count: u32,
    pub failed_count: u32,
    pub current_file: Option<String>,
    pub last_warmed: Option<String>,
    pub last_error: Option<String>,
    pub last_checked_at: String,
}

impl Default for PrewarmStatus {
    fn default() -> Self {
        Self {
            enabled: true,
            running: false,
            mode: ResourceMode::Balanced.as_str().to_string(),
            mode_override: "auto".to_string(),
            prewarm_allowed: false,
            pause_reasons: vec!["starting".to_string()],
            viewer_open: false,
            interval_ms: 60_000,
            batch_size: 2,
            max_concurrent: 1,
            low_impact: false,
            candidate_count: 0,
            warmed_count: 0,
            failed_count: 0,
            current_file: None,
            last_warmed: None,
            last_error: None,
            last_checked_at: String::new(),
        }
    }
}

fn now_string() -> String {
    chrono::Local::now().format("%Y-%m-%d %H:%M:%S").to_string()
}

/// Spawns the background prewarmer thread (idempotent per app run).
pub fn spawn(app: AppHandle) {
    let Some(state) = app.try_state::<AppState>() else {
        return;
    };
    let paths = state.paths.clone();
    let platform = state.platform.clone();
    let log_root = state.log_root.clone();
    let viewers = state.cad_viewers_open.clone();
    let status = state.cad_prewarm_status.clone();
    let stop = state.cad_prewarm_stop.clone();
    let wake = state.cad_prewarm_wake.clone();

    let spawn_result = thread::Builder::new()
        .name("rasd-cad-prewarmer".into())
        .spawn(move || {
            run_loop(
                paths, platform, log_root, viewers, status, stop, wake,
            );
        });
    if spawn_result.is_err() {
        // Thread creation failure is non-fatal: the viewer still works with no prewarm.
    }
}

fn map_telemetry(snapshot: &rasd_platform::SystemSnapshot) -> AdaptiveTelemetry {
    AdaptiveTelemetry {
        cpu_cores: snapshot.cpu_cores,
        total_memory_bytes: snapshot.total_memory_bytes,
        available_memory_bytes: snapshot.available_memory_bytes,
        memory_percent: snapshot.memory_percent,
        on_battery: snapshot.on_battery,
        battery_percent: snapshot.battery_percent,
        cpu_percent: snapshot.cpu_percent,
        battery_saver: snapshot.battery_saver,
        idle_seconds: snapshot.idle_seconds,
    }
}

fn read_settings(paths: &AppPaths) -> (bool, String, Option<ResourceMode>) {
    let cfg = read_config_map(&paths.config_file);
    let enabled = cfg
        .get(CONFIG_PREWARM_ENABLED)
        .and_then(|v| v.as_bool())
        .unwrap_or(true);
    let raw = cfg
        .get(CONFIG_RESOURCE_MODE)
        .and_then(|v| v.as_str())
        .unwrap_or("auto")
        .trim()
        .to_ascii_lowercase();
    let normalized = match raw.as_str() {
        "eco" | "balanced" | "performance" => raw.clone(),
        _ => "auto".to_string(),
    };
    let mode_override = ResourceMode::parse(&normalized);
    (enabled, normalized, mode_override)
}

fn evaluate(
    platform: &Arc<dyn PlatformServices>,
    viewers: &Arc<AtomicUsize>,
    mode_override: Option<ResourceMode>,
) -> (AdaptiveTelemetry, PrewarmContext, AdaptiveResourcePolicy) {
    let snapshot = platform.system_snapshot();
    let telemetry = map_telemetry(&snapshot);
    let viewer_open = viewers.load(Ordering::SeqCst) > 0;
    let ctx = PrewarmContext {
        viewer_open,
        user_forced_active: false,
    };
    let policy = evaluate_adaptive_policy_with_override(&telemetry, &ctx, mode_override);
    (telemetry, ctx, policy)
}

fn publish(
    status: &Arc<Mutex<PrewarmStatus>>,
    enabled: bool,
    mode_override: &str,
    ctx: &PrewarmContext,
    policy: &AdaptiveResourcePolicy,
    extra_reason: Option<&str>,
) -> bool {
    let allowed = enabled && extra_reason.is_none() && policy.prewarm_allowed;
    let mut pause_reasons = policy.pause_reasons.clone();
    if !enabled {
        pause_reasons.insert(0, "disabled".to_string());
    }
    if let Some(extra) = extra_reason {
        if !pause_reasons.iter().any(|r| r == extra) {
            pause_reasons.insert(0, extra.to_string());
        }
    }
    if let Ok(mut guard) = status.lock() {
        guard.enabled = enabled;
        guard.running = true;
        guard.mode = policy.mode.as_str().to_string();
        guard.mode_override = mode_override.to_string();
        guard.prewarm_allowed = allowed;
        guard.pause_reasons = pause_reasons;
        guard.viewer_open = ctx.viewer_open;
        guard.interval_ms = policy.prewarm_interval_ms;
        guard.batch_size = policy.prewarm_batch_size;
        guard.max_concurrent = policy.max_concurrent_prewarms;
        guard.low_impact = policy.low_impact;
        guard.last_checked_at = now_string();
    }
    allowed
}

fn update_status(status: &Arc<Mutex<PrewarmStatus>>, f: impl FnOnce(&mut PrewarmStatus)) {
    if let Ok(mut guard) = status.lock() {
        f(&mut guard);
    }
}

/// Sleeps in short slices; returns early when stop or wake fires.
fn sleep_interruptible(ms: u64, stop: &Arc<AtomicBool>, wake: &Arc<AtomicBool>) {
    let mut remaining = ms;
    while remaining > 0 {
        if stop.load(Ordering::SeqCst) || wake.load(Ordering::SeqCst) {
            return;
        }
        let slice = remaining.min(SLEEP_SLICE_MS);
        thread::sleep(Duration::from_millis(slice));
        remaining = remaining.saturating_sub(slice);
    }
}

fn set_running(status: &Arc<Mutex<PrewarmStatus>>, running: bool) {
    update_status(status, |s| {
        s.running = running;
        s.current_file = None;
        s.last_checked_at = now_string();
    });
}

#[allow(clippy::too_many_arguments)]
fn run_loop(
    paths: AppPaths,
    platform: Arc<dyn PlatformServices>,
    log_root: Arc<Mutex<PathBuf>>,
    viewers: Arc<AtomicUsize>,
    status: Arc<Mutex<PrewarmStatus>>,
    stop: Arc<AtomicBool>,
    wake: Arc<AtomicBool>,
) {
    set_running(&status, true);
    // key = path + size + mtime seconds; avoids re-processing unchanged files.
    let mut tried: HashSet<String> = HashSet::new();
    let mut warmed_maps: HashSet<String> = HashSet::new();
    let mut warmed_count: u32 = 0;
    let mut failed_count: u32 = 0;

    while !stop.load(Ordering::SeqCst) {
        wake.store(false, Ordering::SeqCst);
        let (enabled, mode_override_raw, mode_override) = read_settings(&paths);
        let (_, ctx, policy) = evaluate(&platform, &viewers, mode_override);
        let allowed = publish(&status, enabled, &mode_override_raw, &ctx, &policy, None);

        if !allowed || stop.load(Ordering::SeqCst) {
            sleep_interruptible(PAUSED_POLL_MS, &stop, &wake);
            continue;
        }

        let root = log_root
            .lock()
            .map(|g| g.clone())
            .unwrap_or_else(|_| paths.log_root.clone());

        // Low-resource background Spatial Log Map cache warming (pure Rust,
        // read-only SQLite WAL + compact cache in APP_DATA_DIR, zero Log/ writes).
        warm_log_maps_batch(
            &root,
            &paths,
            policy.prewarm_batch_size.max(1),
            &mut warmed_maps,
            &stop,
            &wake,
            &viewers,
        );
        if stop.load(Ordering::SeqCst) || wake.load(Ordering::SeqCst) || viewers.load(Ordering::SeqCst) > 0 {
            continue;
        }

        let candidates = scan_candidates(&root, MAX_CANDIDATES);
        update_status(&status, |s| s.candidate_count = candidates.len());
        if candidates.is_empty() {
            sleep_interruptible(policy.prewarm_interval_ms.max(1_000), &stop, &wake);
            continue;
        }

        let batch = policy.prewarm_batch_size.max(1);
        let mut stop_cycle = false;
        let pending: Vec<Candidate> = candidates
            .into_iter()
            .filter(|c| !tried.contains(&c.key))
            .take(batch)
            .collect();
        if pending.is_empty() {
            tried.clear();
            warmed_maps.clear();
            sleep_interruptible(policy.prewarm_interval_ms.max(1_000), &stop, &wake);
            continue;
        }

        for cand in pending {
            if stop.load(Ordering::SeqCst) || wake.load(Ordering::SeqCst) {
                stop_cycle = true;
                break;
            }
            // Re-evaluate before each drawing so a viewer opening, CPU/RAM spike
            // or battery drop pauses immediately.
            let (_, ctx_now, policy_now) = evaluate(&platform, &viewers, mode_override);
            let still_allowed =
                publish(&status, enabled, &mode_override_raw, &ctx_now, &policy_now, None);
            if !still_allowed {
                stop_cycle = true;
                break;
            }
            tried.insert(cand.key.clone());
            let display_name = cand
                .path
                .file_name()
                .map(|n| n.to_string_lossy().to_string())
                .unwrap_or_else(|| cand.path.to_string_lossy().to_string());
            update_status(&status, |s| s.current_file = Some(display_name.clone()));

            let outcome = warm_one(&cand, &paths, &platform);
            match outcome {
                WarmOutcome::Warmed => {
                    warmed_count = warmed_count.saturating_add(1);
                    update_status(&status, |s| {
                        s.warmed_count = warmed_count;
                        s.last_warmed = Some(cand.path.to_string_lossy().to_string());
                        s.last_error = None;
                    });
                }
                WarmOutcome::SkippedCancelled => {}
                WarmOutcome::Failed(message) => {
                    failed_count = failed_count.saturating_add(1);
                    update_status(&status, |s| {
                        s.failed_count = failed_count;
                        s.last_error = Some(format!("{display_name}: {message}"));
                    });
                }
            }
            update_status(&status, |s| s.current_file = None);

            if wake.load(Ordering::SeqCst) || stop.load(Ordering::SeqCst) || viewers.load(Ordering::SeqCst) > 0 {
                stop_cycle = true;
                break;
            }
        }
        if !stop_cycle {
            sleep_interruptible(policy.prewarm_interval_ms.max(1_000), &stop, &wake);
        }
    }
    set_running(&status, false);
}

/// Warms the global and per-project Spatial Log Map disk caches in small,
/// interruptible batches under the active resource policy (never writes to LOG).
fn warm_log_maps_batch(
    log_root: &Path,
    paths: &AppPaths,
    max_projects: usize,
    warmed_maps: &mut HashSet<String>,
    stop: &Arc<AtomicBool>,
    wake: &Arc<AtomicBool>,
    viewers: &Arc<AtomicUsize>,
) {
    if !log_root.is_dir() {
        return;
    }
    let root_tag = log_root.to_string_lossy().to_lowercase();
    let global_key = format!("global|{root_tag}");
    if !warmed_maps.contains(&global_key) {
        if stop.load(Ordering::SeqCst)
            || wake.load(Ordering::SeqCst)
            || viewers.load(Ordering::SeqCst) > 0
        {
            return;
        }
        let _ = log_map::build_log_map(log_root, &paths.app_data_dir, "global", None);
        warmed_maps.insert(global_key);
    }

    let Ok(rd) = std::fs::read_dir(log_root) else {
        return;
    };
    let mut warmed_now = 0usize;
    for entry in rd.flatten() {
        if warmed_now >= max_projects {
            break;
        }
        if stop.load(Ordering::SeqCst)
            || wake.load(Ordering::SeqCst)
            || viewers.load(Ordering::SeqCst) > 0
        {
            return;
        }
        let path = entry.path();
        if !path.is_dir() {
            continue;
        }
        let name = entry.file_name().to_string_lossy().to_string();
        if name.starts_with('.') || name.eq_ignore_ascii_case(".rasd_data") {
            continue;
        }
        let key = format!("project|{root_tag}|{}", name.to_lowercase());
        if warmed_maps.contains(&key) {
            continue;
        }
        let _ = log_map::build_log_map(log_root, &paths.app_data_dir, "project", Some(&name));
        warmed_maps.insert(key);
        warmed_now += 1;
    }
}

enum WarmOutcome {
    Warmed,
    SkippedCancelled,
    Failed(String),
}

fn warm_one(cand: &Candidate, paths: &AppPaths, platform: &Arc<dyn PlatformServices>) -> WarmOutcome {
    let detected = platform.find_dwg_converter();
    if cand.size_bytes > FAST_PREVIEW_THRESHOLD_BYTES {
        // Oversized drawings use the bounded head/tail embedded scan or shell
        // thumbnail (never a full conversion in the background).
        let plat = platform.clone();
        let shell = move |p: &Path| plat.shell_thumbnail_png(p, 512).ok();
        let fp = fast_preview(&cand.path, paths, detected, &shell);
        if fp.data_url.is_some() {
            WarmOutcome::Warmed
        } else {
            WarmOutcome::Failed("no fast preview available".to_string())
        }
    } else {
        match warm_document(&cand.path, paths, detected) {
            Ok(_) => WarmOutcome::Warmed,
            Err(CadError::Cancelled) => WarmOutcome::SkippedCancelled,
            Err(e) => WarmOutcome::Failed(e.to_string()),
        }
    }
}

struct Candidate {
    path: PathBuf,
    key: String,
    size_bytes: u64,
    modified: u64,
}

fn is_skipped_dir(entry: &DirEntry) -> bool {
    if !entry.file_type().is_dir() {
        return false;
    }
    if entry.depth() == 0 {
        return false;
    }
    let name = entry.file_name().to_string_lossy();
    name.starts_with('.') || name.eq_ignore_ascii_case(".rasd_data")
}

fn scan_candidates(root: &Path, limit: usize) -> Vec<Candidate> {
    if !root.is_dir() {
        return Vec::new();
    }
    let mut out: Vec<Candidate> = Vec::new();
    let walker = WalkDir::new(root)
        .max_depth(10)
        .follow_links(false)
        .into_iter()
        .filter_entry(|e| !is_skipped_dir(e));
    for entry in walker.flatten() {
        if out.len() >= limit {
            break;
        }
        if !entry.file_type().is_file() {
            continue;
        }
        let path = entry.path();
        let ext = path
            .extension()
            .map(|e| e.to_string_lossy().to_ascii_lowercase())
            .unwrap_or_default();
        if ext != "dwg" && ext != "dxf" {
            continue;
        }
        let Ok(meta) = entry.metadata() else {
            continue;
        };
        let modified = meta
            .modified()
            .ok()
            .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
            .map(|d| d.as_secs())
            .unwrap_or(0);
        let path_string = path.to_string_lossy().to_string();
        let key = format!("{}|{}|{}", path_string.to_lowercase(), meta.len(), modified);
        out.push(Candidate {
            path: path.to_path_buf(),
            key,
            size_bytes: meta.len(),
            modified,
        });
    }
    // Most recently modified drawings are prewarmed first.
    out.sort_by(|a, b| b.modified.cmp(&a.modified).then_with(|| a.path.cmp(&b.path)));
    out
}

/// Persists `cad_resource_mode` and wakes the prewarmer immediately.
pub fn set_resource_mode(
    paths: &AppPaths,
    status: &Arc<Mutex<PrewarmStatus>>,
    wake: &Arc<AtomicBool>,
    mode: &str,
) -> Result<PrewarmStatus, String> {
    let raw = mode.trim().to_ascii_lowercase();
    let normalized = match raw.as_str() {
        "" | "auto" => "auto",
        "eco" | "balanced" | "performance" => raw.as_str(),
        _ => return Err("mode must be auto, eco, balanced or performance".to_string()),
    };
    write_config_key(
        &paths.config_file,
        CONFIG_RESOURCE_MODE,
        Value::String(normalized.to_string()),
    )
    .map_err(|e| e.to_string())?;
    update_status(status, |s| s.mode_override = normalized.to_string());
    wake.store(true, Ordering::SeqCst);
    let snapshot = status
        .lock()
        .map(|g| g.clone())
        .map_err(|_| "prewarm status lock poisoned".to_string())?;
    Ok(snapshot)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn status_serializes_camel_case() {
        let s = PrewarmStatus::default();
        let v = serde_json::to_value(&s).unwrap();
        assert!(v.get("prewarmAllowed").is_some());
        assert!(v.get("pauseReasons").is_some());
        assert!(v.get("viewerOpen").is_some());
        assert!(v.get("lastCheckedAt").is_some());
    }

    #[test]
    fn scan_candidates_finds_cad_only_and_skips_hidden() {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path();
        std::fs::create_dir_all(root.join("Proj").join(".hidden")).unwrap();
        std::fs::write(root.join("Proj").join("a.dwg"), b"x").unwrap();
        std::fs::write(root.join("Proj").join("b.DXF"), b"xx").unwrap();
        std::fs::write(root.join("Proj").join("c.txt"), b"x").unwrap();
        std::fs::write(root.join("Proj").join(".hidden").join("d.dwg"), b"x").unwrap();
        let found = scan_candidates(root, 50);
        assert_eq!(found.len(), 2);
        assert!(found.iter().all(|c| c.path.extension().is_some()));
        assert!(found.iter().any(|c| c.path.ends_with("a.dwg")));
        assert!(found.iter().any(|c| c.path.ends_with("b.DXF")));
    }
}
