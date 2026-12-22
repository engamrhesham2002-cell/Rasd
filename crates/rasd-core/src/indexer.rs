//! Parallel differential project indexer + debounced filesystem watcher.
//!
//! `scan_project` walks `LOG/<project>` using top-level subdirectories as parallel
//! work units (`walkdir` + `std::thread::scope`), compares `(size, mtime)` against
//! the indexed rows and applies the exact Python v0.46.5 differential semantics:
//! - hidden folders (dot-prefixed) and task internal artifacts are skipped;
//! - new rows are inserted / changed rows updated without touching unchanged rows;
//! - `added` change rows are suppressed during the first scan of a project;
//! - missing rows are only removed when the scan finished with zero errors;
//! - `file_changes`, `activity_log` and `project_scan_state` are updated.
//!
//! `ProjectWatcher` wraps `notify` with an adaptive debounce window coming from
//! `ResourcePolicy`; it coalesces filesystem events and invokes a batch callback.

use crate::db::now_stamp;
use crate::file_ops::{
    clean_abs, clean_abs_lossy, is_hidden_path, is_task_internal_artifact, is_within, now_secs_stamp,
    rel_posix,
};
use crate::resource_policy::ResourcePolicy;
use crate::{CoreError, CoreResult};
use rusqlite::{params, Connection};
use serde::{Deserialize, Serialize};
use std::collections::{BTreeSet, HashMap, HashSet};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::mpsc::{self, RecvTimeoutError};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant, UNIX_EPOCH};
use walkdir::WalkDir;

const ACTION_ADDED: &str = "إضافة ملف";
const ACTION_MODIFIED: &str = "تعديل ملف";
const ACTION_REMOVED: &str = "إزالة ملف من مجلد المشروع";

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ScanReport {
    pub project: String,
    pub root: String,
    pub scanned: usize,
    pub added: usize,
    pub modified: usize,
    pub removed: usize,
    pub errors: usize,
    pub first_scan: bool,
    pub duration_ms: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ScanProgress {
    pub project: String,
    pub root: String,
    pub scanned: usize,
}

#[derive(Debug, Clone)]
struct FileRow {
    path: String,
    rel: String,
    name: String,
    ext: String,
    size: i64,
    mtime: f64,
}

fn ext_with_dot(path: &Path) -> String {
    path.extension()
        .and_then(|e| e.to_str())
        .map(|e| format!(".{}", e.to_lowercase()))
        .unwrap_or_default()
}

fn unix_mtime(meta: &std::fs::Metadata) -> f64 {
    meta.modified()
        .ok()
        .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0)
}

struct ScanShared<'a> {
    project: &'a str,
    root_str: &'a str,
    progress: Option<&'a (dyn Fn(ScanProgress) + Sync)>,
    progress_every: usize,
}

#[allow(clippy::too_many_arguments)]
/// Prepared filesystem walk results so callers can run parallel disk I/O
/// WITHOUT holding the SQLite connection lock.
pub struct WalkedProject {
    project: String,
    root_str: String,
    rows: Vec<FileRow>,
    scanned: usize,
    errors: usize,
    started: Instant,
}

#[allow(clippy::too_many_arguments)]
fn record_file_row(
    path: &Path,
    cached_meta: Option<std::fs::Metadata>,
    root_abs: &Path,
    local_rows: &mut Vec<FileRow>,
    scanned: &AtomicUsize,
    errors: &AtomicUsize,
    limit: usize,
    shared: &ScanShared<'_>,
) {
    if is_task_internal_artifact(path) {
        return;
    }
    let meta = match cached_meta.or_else(|| std::fs::metadata(path).ok()) {
        Some(m) => m,
        None => {
            errors.fetch_add(1, Ordering::Relaxed);
            return;
        }
    };
    if !meta.is_file() {
        return;
    }
    let prev = scanned.fetch_add(1, Ordering::Relaxed);
    if prev >= limit {
        scanned.fetch_sub(1, Ordering::Relaxed);
        return;
    }
    // `root_abs` is already canonical and `WalkDir` does not follow symlinks,
    // so stripping verbatim prefix avoids a costly per-file `canonicalize` syscall.
    let abs_str = crate::file_ops::strip_verbatim(&path.to_string_lossy());
    let abs = Path::new(&abs_str);
    let rel = rel_posix(root_abs, abs);
    let name = path
        .file_name()
        .map(|n| n.to_string_lossy().to_string())
        .unwrap_or_default();
    let ext = ext_with_dot(path);
    local_rows.push(FileRow {
        path: abs_str,
        rel,
        name,
        ext,
        size: meta.len() as i64,
        mtime: unix_mtime(&meta),
    });
    let count = prev + 1;
    if count.is_multiple_of(shared.progress_every) {
        if let Some(cb) = shared.progress {
            cb(ScanProgress {
                project: shared.project.to_string(),
                root: shared.root_str.to_string(),
                scanned: count,
            });
        }
    }
}

#[allow(clippy::too_many_arguments)]
fn walk_subtree(
    start: &Path,
    root_abs: &Path,
    local_rows: &mut Vec<FileRow>,
    scanned: &AtomicUsize,
    errors: &AtomicUsize,
    limit: usize,
    shared: &ScanShared<'_>,
) {
    let walker = WalkDir::new(start)
        .follow_links(false)
        .into_iter()
        .filter_entry(|e| {
            if e.depth() == 0 {
                return true;
            }
            if e.file_type().is_dir() {
                let name = e.file_name().to_string_lossy();
                return !name.starts_with('.');
            }
            true
        });
    for entry in walker {
        if scanned.load(Ordering::Relaxed) >= limit {
            break;
        }
        match entry {
            Ok(ent) => {
                if ent.file_type().is_dir() {
                    continue;
                }
                let meta = ent.metadata().ok();
                record_file_row(ent.path(), meta, root_abs, local_rows, scanned, errors, limit, shared);
            }
            Err(_) => {
                errors.fetch_add(1, Ordering::Relaxed);
            }
        }
    }
}

fn walk_root_files(
    root_abs: &Path,
    local_rows: &mut Vec<FileRow>,
    scanned: &AtomicUsize,
    errors: &AtomicUsize,
    limit: usize,
    shared: &ScanShared<'_>,
) {
    let rd = match std::fs::read_dir(root_abs) {
        Ok(rd) => rd,
        Err(_) => {
            errors.fetch_add(1, Ordering::Relaxed);
            return;
        }
    };
    for entry in rd {
        let entry = match entry {
            Ok(e) => e,
            Err(_) => {
                errors.fetch_add(1, Ordering::Relaxed);
                continue;
            }
        };
        let ft = match entry.file_type() {
            Ok(ft) => ft,
            Err(_) => {
                errors.fetch_add(1, Ordering::Relaxed);
                continue;
            }
        };
        if ft.is_dir() {
            continue;
        }
        let meta = entry.metadata().ok();
        record_file_row(&entry.path(), meta, root_abs, local_rows, scanned, errors, limit, shared);
    }
}

/// Walks `root` in parallel WITHOUT touching SQLite so callers can avoid
/// holding a database lock during filesystem I/O.
pub fn walk_project_files(
    project: &str,
    root: &Path,
    policy: &ResourcePolicy,
    progress: Option<&(dyn Fn(ScanProgress) + Sync)>,
) -> CoreResult<WalkedProject> {
    let started = Instant::now();
    if !root.is_dir() {
        return Err(CoreError::Other(format!(
            "project folder not found: {}",
            root.display()
        )));
    }
    let root_canon = clean_abs(root);
    let root_abs = root_canon.clone();
    let root_str = root_abs.to_string_lossy().to_string();
    let limit = policy.scan_limit.max(1);
    let progress_every = policy.progress_every.max(1);

    // Gather top-level directories (non-hidden) as parallel work units.
    let mut dirs: Vec<PathBuf> = Vec::new();
    match std::fs::read_dir(&root_abs) {
        Ok(rd) => {
            for entry in rd.flatten() {
                let name = entry.file_name().to_string_lossy().to_string();
                if name.starts_with('.') {
                    continue;
                }
                if entry.file_type().map(|t| t.is_dir()).unwrap_or(false) {
                    dirs.push(entry.path());
                }
            }
        }
        Err(_) => {
            // Root unreadable: still record an error and return an empty diff.
        }
    }
    dirs.sort();

    let rows: Mutex<Vec<FileRow>> = Mutex::new(Vec::new());
    let scanned = AtomicUsize::new(0);
    let errors = AtomicUsize::new(0);
    let workers = policy.scan_workers.clamp(1, 8).min(dirs.len().max(1));
    let chunk_size = if dirs.is_empty() {
        1
    } else {
        dirs.len().div_ceil(workers)
    };

    let shared = ScanShared {
        project,
        root_str: &root_str,
        progress,
        progress_every,
    };
    std::thread::scope(|scope| {
        // Main thread handles root-level files in a local buffer.
        let mut root_local: Vec<FileRow> = Vec::new();
        walk_root_files(&root_abs, &mut root_local, &scanned, &errors, limit, &shared);
        if !root_local.is_empty() {
            if let Ok(mut guard) = rows.lock() {
                guard.extend(root_local);
            }
        }

        for chunk in dirs.chunks(chunk_size) {
            let rows_ref = &rows;
            let scanned_ref = &scanned;
            let errors_ref = &errors;
            let root_ref = &root_abs;
            let shared_ref = &shared;
            scope.spawn(move || {
                let mut local_rows: Vec<FileRow> = Vec::new();
                for dir in chunk {
                    if scanned_ref.load(Ordering::Relaxed) >= limit {
                        break;
                    }
                    walk_subtree(dir, root_ref, &mut local_rows, scanned_ref, errors_ref, limit, shared_ref);
                }
                if !local_rows.is_empty() {
                    if let Ok(mut guard) = rows_ref.lock() {
                        guard.extend(local_rows);
                    }
                }
            });
        }
    });

    let mut rows = rows.into_inner().map_err(|_| CoreError::Other("scan rows poisoned".into()))?;
    let scanned_count = scanned.load(Ordering::Relaxed);
    let error_count = errors.load(Ordering::Relaxed);
    rows.sort_by(|a, b| a.path.cmp(&b.path));
    rows.dedup_by(|a, b| a.path == b.path);

    Ok(WalkedProject {
        project: project.to_string(),
        root_str,
        rows,
        scanned: scanned_count,
        errors: error_count,
        started,
    })
}

/// Applies the differential results of [`walk_project_files`] atomically to SQLite.
pub fn apply_walked_project(conn: &Connection, walked: WalkedProject) -> CoreResult<ScanReport> {
    let WalkedProject {
        project,
        root_str,
        rows,
        scanned: scanned_count,
        errors: error_count,
        started,
    } = walked;
    let project = project.as_str();
    let now = now_stamp();

    // Load previous index rows.
    let mut old_by_path: HashMap<String, (i64, f64)> = HashMap::new();
    {
        let mut stmt = conn.prepare("SELECT path, size, mtime FROM files WHERE project=?1")?;
        let mapped = stmt.query_map(params![project], |r| {
            Ok((
                r.get::<_, String>(0)?,
                r.get::<_, Option<i64>>(1)?.unwrap_or(0),
                r.get::<_, Option<f64>>(2)?.unwrap_or(0.0),
            ))
        })?;
        for row in mapped.flatten() {
            old_by_path.insert(row.0, (row.1, row.2));
        }
    }
    let scan_state: Option<i64> = conn
        .query_row(
            "SELECT initial_scan_done FROM project_scan_state WHERE project=?1",
            params![project],
            |r| r.get(0),
        )
        .ok();
    let first_scan = (scan_state.is_none() && old_by_path.is_empty())
        || scan_state.map(|done| done == 0).unwrap_or(false);

    let mut seen: HashSet<String> = HashSet::with_capacity(rows.len());
    let mut write_rows: Vec<FileRow> = Vec::new();
    let mut changes: Vec<(String, &'static str)> = Vec::new();
    for row in rows {
        seen.insert(row.path.clone());
        match old_by_path.get(&row.path) {
            None => {
                if !first_scan {
                    changes.push((row.path.clone(), "added"));
                }
                write_rows.push(row);
            }
            Some((old_size, old_mtime)) => {
                if *old_size != row.size || (*old_mtime - row.mtime).abs() > 1e-6 {
                    changes.push((row.path.clone(), "modified"));
                    write_rows.push(row);
                }
            }
        }
    }

    let mut internal: Vec<String> = Vec::new();
    let mut missing: Vec<String> = Vec::new();
    for p in old_by_path.keys() {
        if is_task_internal_artifact(Path::new(p)) {
            internal.push(p.clone());
        } else if !seen.contains(p) {
            missing.push(p.clone());
        }
    }
    let removed: Vec<String> = if error_count == 0 {
        missing
    } else {
        Vec::new()
    };

    let added_count = changes.iter().filter(|(_, k)| *k == "added").count();
    let modified_count = changes.iter().filter(|(_, k)| *k == "modified").count();
    let removed_count = removed.len();

    // Fast path: nothing changed and initial_scan_done is already recorded — skip write transaction.
    if write_rows.is_empty()
        && changes.is_empty()
        && removed.is_empty()
        && internal.is_empty()
        && scan_state == Some(1)
    {
        return Ok(ScanReport {
            project: project.to_string(),
            root: root_str,
            scanned: scanned_count,
            added: 0,
            modified: 0,
            removed: 0,
            errors: error_count,
            first_scan,
            duration_ms: started.elapsed().as_millis() as u64,
        });
    }

    // Apply the diff atomically.
    let tx = conn.unchecked_transaction()?;
    if !write_rows.is_empty() {
        let mut stmt = tx.prepare(
            "INSERT INTO files(path,project,rel,name,ext,size,mtime,last_open,indexed) \
             VALUES(?1,?2,?3,?4,?5,?6,?7,NULL,?8) \
             ON CONFLICT(path) DO UPDATE SET project=excluded.project, rel=excluded.rel, \
             name=excluded.name, ext=excluded.ext, size=excluded.size, mtime=excluded.mtime, indexed=excluded.indexed",
        )?;
        for row in &write_rows {
            stmt.execute(params![
                row.path, project, row.rel, row.name, row.ext, row.size, row.mtime, now
            ])?;
        }
    }
    {
        let mut change_stmt = tx.prepare(
            "INSERT INTO file_changes(project,path,kind,changed_at) VALUES(?1,?2,?3,?4)",
        )?;
        for (path, kind) in &changes {
            change_stmt.execute(params![project, path, kind, now])?;
        }
        for path in &removed {
            change_stmt.execute(params![project, path, "removed", now])?;
        }
    }
    {
        let mut act_stmt = tx.prepare(
            "INSERT INTO activity_log(project,action,details,path,occurred_at) VALUES(?1,?2,?3,?4,?5)",
        )?;
        for (path, kind) in &changes {
            let action = match *kind {
                "added" => ACTION_ADDED,
                "modified" => ACTION_MODIFIED,
                _ => ACTION_REMOVED,
            };
            let name = Path::new(path)
                .file_name()
                .map(|n| n.to_string_lossy().to_string())
                .unwrap_or_default();
            let details = format!("{action}: {name}");
            act_stmt.execute(params![project, action, details, path, now])?;
        }
        if error_count == 0 {
            for path in &removed {
                let name = Path::new(path)
                    .file_name()
                    .map(|n| n.to_string_lossy().to_string())
                    .unwrap_or_default();
                let details = format!("{ACTION_REMOVED}: {name}");
                act_stmt.execute(params![project, ACTION_REMOVED, details, path, now])?;
            }
        }
    }
    tx.execute(
        "INSERT INTO project_scan_state(project,initial_scan_done) VALUES(?1,1) \
         ON CONFLICT(project) DO UPDATE SET initial_scan_done=1",
        params![project],
    )?;
    {
        let mut del_tags = tx.prepare("DELETE FROM tags WHERE path=?1")?;
        let mut del_files = tx.prepare("DELETE FROM files WHERE path=?1")?;
        for path in removed.iter().chain(internal.iter()) {
            del_tags.execute(params![path])?;
            del_files.execute(params![path])?;
        }
    }
    tx.commit()?;

    Ok(ScanReport {
        project: project.to_string(),
        root: root_str,
        scanned: scanned_count,
        added: added_count,
        modified: modified_count,
        removed: removed_count,
        errors: error_count,
        first_scan,
        duration_ms: started.elapsed().as_millis() as u64,
    })
}

/// Runs a parallel differential scan of `root` (normally `LOG/<project>`).
pub fn scan_project(
    conn: &Connection,
    project: &str,
    root: &Path,
    policy: &ResourcePolicy,
    progress: Option<&(dyn Fn(ScanProgress) + Sync)>,
) -> CoreResult<ScanReport> {
    let walked = walk_project_files(project, root, policy, progress)?;
    apply_walked_project(conn, walked)
}

// ---------------------------------------------------------------------------
// Debounced watcher
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct WatchBatch {
    pub project: String,
    pub root: String,
    pub paths: Vec<String>,
    pub overflow: bool,
    pub at: String,
}

pub struct ProjectWatcher {
    stop: Arc<AtomicBool>,
    handle: Option<std::thread::JoinHandle<()>>,
}

impl ProjectWatcher {
    /// Creates and starts watching `root` recursively. The initial watch is
    /// registered synchronously (errors are returned); events are debounced and
    /// delivered to `on_batch` from a background thread.
    pub fn start<F>(
        project: &str,
        root: &Path,
        policy: &ResourcePolicy,
        on_batch: F,
    ) -> CoreResult<Self>
    where
        F: Fn(WatchBatch) + Send + 'static,
    {
        use notify::{recommended_watcher, Event, EventKind, RecursiveMode, Watcher};

        if !root.is_dir() {
            return Err(CoreError::Other(format!(
                "watch root is not a directory: {}",
                root.display()
            )));
        }
        let root_abs = clean_abs(root);
        let root_str = root_abs.to_string_lossy().to_string();
        let project_owned = project.to_string();
        let (tx, rx) = mpsc::channel::<notify::Result<Event>>();
        let mut watcher = recommended_watcher(move |res: notify::Result<Event>| {
            let _ = tx.send(res);
        })
        .map_err(|e| CoreError::Other(format!("watcher init failed: {e}")))?;
        watcher
            .watch(&root_abs, RecursiveMode::Recursive)
            .map_err(|e| CoreError::Other(format!("watcher watch failed: {e}")))?;

        let stop = Arc::new(AtomicBool::new(false));
        let stop_thread = stop.clone();
        let debounce = Duration::from_millis(policy.watcher_debounce_ms.max(40));
        let max_wait = Duration::from_millis(
            policy
                .watcher_max_wait_ms
                .max(policy.watcher_debounce_ms)
                .max(40),
        );

        let handle = std::thread::Builder::new()
            .name(format!("rasd-watch-{project_owned}"))
            .spawn(move || {
                let _watcher = watcher; // keep the OS watcher alive for the thread lifetime
                let mut pending: BTreeSet<String> = BTreeSet::new();
                let mut overflow = false;
                let mut first_at: Option<Instant> = None;
                let mut last_at: Option<Instant> = None;

                while !stop_thread.load(Ordering::Relaxed) {
                    match rx.recv_timeout(Duration::from_millis(50)) {
                        Ok(Ok(event)) => {
                            if matches!(event.kind, EventKind::Access(_)) {
                                continue;
                            }
                            let mut any = false;
                            if event.need_rescan() {
                                overflow = true;
                                any = true;
                            }
                            for p in &event.paths {
                                if !is_within(&root_abs, p) {
                                    continue;
                                }
                                if is_hidden_path(p, &root_abs) || is_task_internal_artifact(p) {
                                    continue;
                                }
                                let clean = clean_abs_lossy(p).to_string_lossy().to_string();
                                pending.insert(clean);
                                any = true;
                            }
                            if event.paths.is_empty() {
                                overflow = true;
                                any = true;
                            }
                            if any {
                                let now = Instant::now();
                                if first_at.is_none() {
                                    first_at = Some(now);
                                }
                                last_at = Some(now);
                            }
                        }
                        Ok(Err(_)) => {
                            overflow = true;
                            let now = Instant::now();
                            if first_at.is_none() {
                                first_at = Some(now);
                            }
                            last_at = Some(now);
                        }
                        Err(RecvTimeoutError::Timeout) => {}
                        Err(RecvTimeoutError::Disconnected) => break,
                    }

                    if let (Some(first), Some(last)) = (first_at, last_at) {
                        let now = Instant::now();
                        let quiet = now.duration_since(last) >= debounce;
                        let capped = now.duration_since(first) >= max_wait;
                        if (quiet || capped) && (!pending.is_empty() || overflow) {
                            let batch = WatchBatch {
                                project: project_owned.clone(),
                                root: root_str.clone(),
                                paths: pending.iter().cloned().collect(),
                                overflow,
                                at: now_secs_stamp(),
                            };
                            pending.clear();
                            overflow = false;
                            first_at = None;
                            last_at = None;
                            on_batch(batch);
                        }
                    }
                }
            })
            .map_err(|e| CoreError::Other(format!("watcher thread failed: {e}")))?;

        Ok(Self {
            stop,
            handle: Some(handle),
        })
    }

    /// Requests the watcher thread to stop and returns immediately.
    pub fn signal_stop(&self) {
        self.stop.store(true, Ordering::Relaxed);
    }
}

impl Drop for ProjectWatcher {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::Relaxed);
        if let Some(handle) = self.handle.take() {
            let _ = handle.join();
        }
    }
}
