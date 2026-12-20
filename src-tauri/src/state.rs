//! Shared application state managed by Tauri.

use crate::google_hub::HubBounds;
use crate::prewarmer::PrewarmStatus;
use rasd_core::cad::model::CadDocument;
use rasd_core::config::AppPaths;
use rasd_core::indexer::ProjectWatcher;
use rasd_core::quest::QuestCalendarEvent;
use rasd_core::updater::ReleaseInfo;
use rasd_platform::{current_platform, HotkeyHandle, PlatformServices, ShortcutSpec};
use rusqlite::Connection;
use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};

/// Google OAuth loopback auth session state (shared with cancel/teardown).
#[derive(Default)]
pub struct GoogleAuthState {
    pub connecting: bool,
    pub cancel: Option<Arc<AtomicBool>>,
}

/// A standalone CAD viewer window: display path + last loaded document SHA-1.
#[derive(Debug, Clone)]
pub struct CadWindowEntry {
    pub path: String,
    pub sha1: Option<String>,
}

/// Global state: resolved data paths, the SQLite connection, platform services and
/// the active global shortcut hook.
pub struct AppState {
    pub paths: AppPaths,
    /// Active LOG root (mutable after `change_log_path`, shared with the prewarmer).
    pub log_root: Arc<Mutex<PathBuf>>,
    pub db: Mutex<Connection>,
    pub platform: Arc<dyn PlatformServices>,
    pub hotkey: Mutex<Option<HotkeyHandle>>,
    pub shortcut_spec: Mutex<ShortcutSpec>,
    /// Active per-project debounced filesystem watchers.
    pub watchers: Mutex<HashMap<String, ProjectWatcher>>,
    /// Active Spatial Log Map watchers keyed by `<scope>:<project>`.
    pub map_watchers: Mutex<HashMap<String, rasd_core::log_map::LogMapWatcher>>,
    /// Cancel flags for running selective export / smart import jobs.
    pub sync_jobs: Mutex<HashMap<String, Arc<AtomicBool>>>,
    /// Loaded CAD documents (one per source SHA-1) kept only while a viewer owns them.
    pub cad_docs: Mutex<HashMap<String, Arc<CadDocument>>>,
    /// Window label -> canonical CAD path mapping (dedupes viewer windows).
    pub cad_windows: Mutex<HashMap<String, CadWindowEntry>>,
    /// Number of open interactive CAD viewer windows (pauses the prewarmer).
    pub cad_viewers_open: Arc<AtomicUsize>,
    /// Adaptive background prewarmer status snapshot.
    pub cad_prewarm_status: Arc<Mutex<PrewarmStatus>>,
    /// Stop flag for the prewarmer thread.
    pub cad_prewarm_stop: Arc<AtomicBool>,
    /// Wake flag interrupting the prewarmer sleep (viewer opened/closed, mode changed).
    pub cad_prewarm_wake: Arc<AtomicBool>,
    // -----------------------------------------------------------------------
    // Phase 7 — daily quests, Google sync, updater, close flow & hub
    // -----------------------------------------------------------------------
    /// Serializes `daily_quests.json` / `calendar_ics_cache.json` mutations.
    pub quest_lock: Mutex<()>,
    /// Serializes Google token refreshes and Calendar/Tasks API sync.
    pub google_sync_lock: Mutex<()>,
    /// OAuth loopback auth state.
    pub google_auth: Mutex<GoogleAuthState>,
    /// Last successful Google sync (epoch seconds).
    pub google_last_sync: Mutex<Option<i64>>,
    /// Last Google sync / API error (cleared on success).
    pub google_last_error: Mutex<Option<String>>,
    /// Cached events for today parsed from Google Calendar.
    pub google_event_cache: Mutex<Vec<QuestCalendarEvent>>,
    /// Last ICS refresh error (cleared on success).
    pub quest_calendar_error: Mutex<Option<String>>,
    /// Latest fetched GitHub release (cached for `updater_download`).
    pub updater_release: Mutex<Option<ReleaseInfo>>,
    /// True while a release check is in flight.
    pub updater_check_running: AtomicBool,
    /// Cancel flag for an in-flight installer download.
    pub updater_download_cancel: Mutex<Option<Arc<AtomicBool>>>,
    /// Stop flag for background quest/Google sync thread.
    pub bg_stop: Arc<AtomicBool>,
    /// Set once the user confirmed a full exit (suppresses close interception).
    pub exit_requested: Arc<AtomicBool>,
    /// Busy counters used by the close modal warning.
    pub active_prints: AtomicUsize,
    pub active_scans: AtomicUsize,
    pub active_updates: AtomicUsize,
    /// `job_id -> "export" | "import"` for running sync jobs.
    pub sync_job_kinds: Mutex<HashMap<String, String>>,
    /// Visible Google Workspace Hub child webview kind (`calendar` | `keep`).
    pub hub_visible_kind: Mutex<Option<String>>,
    /// Last hub container bounds in logical window coordinates.
    pub hub_bounds: Mutex<Option<HubBounds>>,
    /// Serializes creation of hub child webviews.
    pub hub_open_lock: Mutex<()>,
    /// Cached 64x64 RGBA bytes of the active theme's pixel-block RASD icon (for new CAD windows).
    pub current_theme_icon: Mutex<Option<Vec<u8>>>,
}

pub const LAUNCHER_SHORTCUT_ID: &str = "launcher";

/// RAII guard incrementing a busy counter for the duration of a long task
/// (printing, scanning, updating). Decrements on drop, including early errors.
pub struct BusyGuard<'a>(&'a AtomicUsize);

impl<'a> BusyGuard<'a> {
    pub fn enter(counter: &'a AtomicUsize) -> Self {
        counter.fetch_add(1, Ordering::SeqCst);
        Self(counter)
    }
}

impl Drop for BusyGuard<'_> {
    fn drop(&mut self) {
        self.0.fetch_sub(1, Ordering::SeqCst);
    }
}

pub fn default_shortcut_spec() -> ShortcutSpec {
    ShortcutSpec {
        id: LAUNCHER_SHORTCUT_ID.to_string(),
        ctrl: false,
        alt: false,
        shift: false,
        win: false,
        key: "Win+Space".to_string(),
    }
}

pub fn format_shortcut(spec: &ShortcutSpec) -> String {
    let key = spec.key.trim();
    if key.contains('+') {
        return key.to_string();
    }
    let mut parts: Vec<&str> = Vec::new();
    if spec.win {
        parts.push("Win");
    }
    if spec.ctrl {
        parts.push("Ctrl");
    }
    if spec.alt {
        parts.push("Alt");
    }
    if spec.shift {
        parts.push("Shift");
    }
    parts.push(key);
    parts.join("+")
}

impl AppState {
    /// Resolves paths, boots the core (config migration + DB schema) and opens the DB.
    pub fn bootstrap() -> Result<Self, String> {
        let paths = AppPaths::resolve();
        rasd_core::init_app(&paths).map_err(|e| format!("core init failed: {e}"))?;
        let conn = rasd_core::db::open(&paths.db_file)
            .map_err(|e| format!("failed to open database: {e}"))?;
        let log_root = paths.log_root.clone();
        Ok(Self {
            paths,
            log_root: Arc::new(Mutex::new(log_root)),
            db: Mutex::new(conn),
            platform: current_platform(),
            hotkey: Mutex::new(None),
            shortcut_spec: Mutex::new(default_shortcut_spec()),
            watchers: Mutex::new(HashMap::new()),
            map_watchers: Mutex::new(HashMap::new()),
            sync_jobs: Mutex::new(HashMap::new()),
            cad_docs: Mutex::new(HashMap::new()),
            cad_windows: Mutex::new(HashMap::new()),
            cad_viewers_open: Arc::new(AtomicUsize::new(0)),
            cad_prewarm_status: Arc::new(Mutex::new(PrewarmStatus::default())),
            cad_prewarm_stop: Arc::new(AtomicBool::new(false)),
            cad_prewarm_wake: Arc::new(AtomicBool::new(false)),
            quest_lock: Mutex::new(()),
            google_sync_lock: Mutex::new(()),
            google_auth: Mutex::new(GoogleAuthState::default()),
            google_last_sync: Mutex::new(None),
            google_last_error: Mutex::new(None),
            google_event_cache: Mutex::new(Vec::new()),
            quest_calendar_error: Mutex::new(None),
            updater_release: Mutex::new(None),
            updater_check_running: AtomicBool::new(false),
            updater_download_cancel: Mutex::new(None),
            bg_stop: Arc::new(AtomicBool::new(false)),
            exit_requested: Arc::new(AtomicBool::new(false)),
            active_prints: AtomicUsize::new(0),
            active_scans: AtomicUsize::new(0),
            active_updates: AtomicUsize::new(0),
            sync_job_kinds: Mutex::new(HashMap::new()),
            hub_visible_kind: Mutex::new(None),
            hub_bounds: Mutex::new(None),
            hub_open_lock: Mutex::new(()),
            current_theme_icon: Mutex::new(None),
        })
    }

    /// Busy task keys (`export`, `import`, `print`, `scan`, `update`) for the close modal.
    pub fn busy_tasks(&self) -> Vec<String> {
        let mut out = Vec::new();
        if self.active_prints.load(Ordering::SeqCst) > 0 {
            out.push("print".to_string());
        }
        if self.active_scans.load(Ordering::SeqCst) > 0 {
            out.push("scan".to_string());
        }
        if self.active_updates.load(Ordering::SeqCst) > 0 {
            out.push("update".to_string());
        }
        if let Ok(map) = self.sync_job_kinds.lock() {
            if map.values().any(|k| k == "export") {
                out.push("export".to_string());
            }
            if map.values().any(|k| k == "import") {
                out.push("import".to_string());
            }
        }
        out
    }

    /// Stops and removes the watcher of one project (drops outside the lock).
    pub fn stop_watcher(&self, project: &str) {
        let removed = self
            .watchers
            .lock()
            .ok()
            .and_then(|mut map| map.remove(project));
        drop(removed);
    }

    /// Stops every active project watcher (used when the LOG root changes).
    pub fn stop_all_watchers(&self) {
        let removed: Vec<ProjectWatcher> = self
            .watchers
            .lock()
            .map(|mut map| map.drain().map(|(_, w)| w).collect())
            .unwrap_or_default();
        drop(removed);
    }

    /// Returns the currently active LOG root (falls back to the bootstrap value).
    pub fn log_root(&self) -> PathBuf {
        self.log_root
            .lock()
            .map(|g| g.clone())
            .unwrap_or_else(|_| self.paths.log_root.clone())
    }

    /// Replaces the active LOG root after a successful `change_log_path`.
    pub fn set_log_root(&self, new_root: PathBuf) {
        if let Ok(mut guard) = self.log_root.lock() {
            *guard = new_root;
            self.cad_prewarm_wake
                .store(true, std::sync::atomic::Ordering::SeqCst);
        }
        // Drop any Spatial Log Map watchers bound to the previous LOG root.
        let stale: Vec<rasd_core::log_map::LogMapWatcher> = self
            .map_watchers
            .lock()
            .map(|mut map| map.drain().map(|(_, w)| w).collect())
            .unwrap_or_default();
        drop(stale);
    }
}
