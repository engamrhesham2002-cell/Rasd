//! Project management core: listing summaries, CRUD, covers (isolated in
//! `APP_DATA_DIR/.project_covers`), hibernation, deep delete with DB cleanup,
//! LOG path change + index rebasing, and rich project workspace data for tabs.

use crate::config::{normalize_path, update_config};
use crate::db::{log_activity, now_stamp, stamp_from_unix};
use crate::{CoreError, CoreResult};
use rusqlite::{params, Connection, OptionalExtension};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::path::{Path, PathBuf};

const IMAGE_EXTS: [&str; 6] = ["png", "jpg", "jpeg", "webp", "gif", "bmp"];
const PROJECT_COVER_DIRNAME: &str = ".project_covers";

// ---------------------------------------------------------------------------
// DTOs
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ProjectSummary {
    pub project: String,
    pub path: String,
    pub file_count: i64,
    pub subfolder_count: i64,
    pub latest_mtime: Option<f64>,
    pub latest_mtime_label: Option<String>,
    pub created_at: Option<f64>,
    pub top_tags: Vec<String>,
    pub favorite: bool,
    pub last_visit: Option<String>,
    /// Absolute cover path (custom copy in `.project_covers` or fallback first image).
    pub cover_path: Option<String>,
    /// `"custom"` | `"fallback"` | `"none"`.
    pub cover_kind: String,
    /// File name inside `.project_covers` for custom covers.
    pub cover_file: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ProjectListResult {
    pub projects: Vec<ProjectSummary>,
    pub total_files: i64,
    pub favorite_count: i64,
    pub log_root: String,
    pub covers_dir: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ProjectCoverResult {
    pub project: String,
    pub cover_path: String,
    pub cover_file: String,
    pub created: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct HibernateResult {
    pub project: String,
    pub from_path: String,
    pub to_path: String,
    pub hidden_name: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct DeleteFailure {
    pub project: String,
    pub error: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct DeleteResult {
    pub deleted: Vec<String>,
    pub failed: Vec<DeleteFailure>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct RebaseReport {
    pub rebased_projects: usize,
    pub updated_files: usize,
    pub updated_tags: usize,
    pub updated_favorites: usize,
    pub updated_links: usize,
    pub updated_history: usize,
    pub skipped_missing_projects: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ChangeLogPathResult {
    pub log_root: String,
    pub custom: bool,
    pub report: RebaseReport,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct DirEntryInfo {
    pub name: String,
    pub rel: String,
    pub is_dir: bool,
    pub size: u64,
    pub mtime: Option<f64>,
    pub ext: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct FavoriteRow {
    pub path: String,
    pub kind: String,
    pub created: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct OpenHistoryRow {
    pub path: String,
    pub opened_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ChangeRow {
    pub path: String,
    pub kind: String,
    pub changed_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ActivityRow {
    pub action: String,
    pub details: String,
    pub path: Option<String>,
    pub occurred_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct RelationTreeInfo {
    pub tree_id: String,
    pub name: String,
    pub description: String,
    pub updated_at: String,
    pub node_count: i64,
    pub edge_count: i64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct FolderTagRow {
    pub path: String,
    pub tag: String,
    pub created: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct TrashRow {
    pub original_path: String,
    pub bin_path: String,
    pub deleted_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ExtensionStat {
    pub ext: String,
    pub count: i64,
    pub size: i64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ProjectWorkspaceData {
    pub summary: ProjectSummary,
    pub folders: Vec<DirEntryInfo>,
    pub favorites: Vec<FavoriteRow>,
    pub recent_opens: Vec<OpenHistoryRow>,
    pub changes: Vec<ChangeRow>,
    pub activity: Vec<ActivityRow>,
    pub relations: Vec<RelationTreeInfo>,
    pub specialties: Vec<String>,
    pub folder_tags: Vec<FolderTagRow>,
    pub trash: Vec<TrashRow>,
    pub extension_stats: Vec<ExtensionStat>,
    pub tags: Vec<String>,
}

// ---------------------------------------------------------------------------
// Small helpers
// ---------------------------------------------------------------------------

fn unix_secs(meta: &std::fs::Metadata) -> Option<f64> {
    meta.modified()
        .ok()
        .and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok())
        .map(|d| d.as_secs_f64())
}

fn created_secs(meta: &std::fs::Metadata) -> Option<f64> {
    meta.created()
        .ok()
        .and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok())
        .map(|d| d.as_secs_f64())
}

fn ext_of(path: &Path) -> String {
    path.extension()
        .and_then(|e| e.to_str())
        .map(|e| format!(".{}", e.to_ascii_lowercase()))
        .unwrap_or_default()
}

fn is_image_file(path: &Path) -> bool {
    path.extension()
        .and_then(|e| e.to_str())
        .map(|e| IMAGE_EXTS.contains(&e.to_ascii_lowercase().as_str()))
        .unwrap_or(false)
}

/// Validates a project folder name (single path segment, not hidden).
pub fn validate_project_name(name: &str) -> CoreResult<String> {
    let trimmed = name.trim();
    if trimmed.is_empty() {
        return Err(CoreError::Other("project name must not be empty".into()));
    }
    if trimmed.starts_with('.') {
        return Err(CoreError::Other(
            "project name must not start with a dot".into(),
        ));
    }
    if trimmed.contains('/') || trimmed.contains('\\') {
        return Err(CoreError::Other(
            "project name must not contain path separators".into(),
        ));
    }
    if trimmed.chars().any(|c| matches!(c, '<' | '>' | ':' | '"' | '|' | '?' | '*') || c.is_control()) {
        return Err(CoreError::Other(
            "project name contains characters not allowed in folder names".into(),
        ));
    }
    if trimmed.chars().count() > 120 {
        return Err(CoreError::Other("project name is too long".into()));
    }
    Ok(trimmed.to_string())
}

fn safe_file_stem(name: &str) -> String {
    let mut out = String::new();
    for ch in name.chars() {
        if ch.is_alphanumeric() || ch == '-' || ch == '_' {
            out.push(ch);
        } else {
            out.push('_');
        }
    }
    let trimmed = out.trim_matches('_');
    if trimmed.is_empty() {
        "project".to_string()
    } else {
        trimmed.chars().take(48).collect()
    }
}

/// Recursively counts files and finds the latest mtime, skipping hidden folders.
fn scan_dir_stats(dir: &Path) -> (i64, Option<f64>) {
    let mut count = 0i64;
    let mut latest: Option<f64> = None;
    let mut stack = vec![dir.to_path_buf()];
    let mut visited = 0usize;
    while let Some(cur) = stack.pop() {
        if visited > 100_000 {
            break;
        }
        let Ok(rd) = std::fs::read_dir(&cur) else {
            continue;
        };
        for entry in rd.flatten() {
            visited += 1;
            let name = entry.file_name().to_string_lossy().to_string();
            if name.starts_with('.') {
                continue;
            }
            let p = entry.path();
            let Ok(ft) = entry.file_type() else { continue };
            if ft.is_dir() {
                stack.push(p);
            } else if ft.is_file() {
                count += 1;
                if let Ok(meta) = entry.metadata() {
                    if let Some(m) = unix_secs(&meta) {
                        latest = Some(match latest {
                            Some(prev) => prev.max(m),
                            None => m,
                        });
                    }
                }
            }
        }
    }
    (count, latest)
}

fn count_direct_subfolders(dir: &Path) -> i64 {
    let Ok(rd) = std::fs::read_dir(dir) else {
        return 0;
    };
    let mut n = 0i64;
    for entry in rd.flatten() {
        let name = entry.file_name().to_string_lossy().to_string();
        if name.starts_with('.') {
            continue;
        }
        if entry.file_type().map(|t| t.is_dir()).unwrap_or(false) {
            n += 1;
        }
    }
    n
}

/// Breadth-first search for the first raster image inside a project folder.
fn find_first_image(project_dir: &Path) -> Option<PathBuf> {
    if !project_dir.is_dir() {
        return None;
    }
    let mut queue: std::collections::VecDeque<PathBuf> = std::collections::VecDeque::new();
    queue.push_back(project_dir.to_path_buf());
    let mut depth = 0usize;
    while let Some(cur) = queue.pop_front() {
        depth += 1;
        if depth > 2000 {
            break;
        }
        let Ok(rd) = std::fs::read_dir(&cur) else {
            continue;
        };
        let mut dirs: Vec<PathBuf> = Vec::new();
        let mut files: Vec<PathBuf> = Vec::new();
        for entry in rd.flatten() {
            let name = entry.file_name().to_string_lossy().to_string();
            if name.starts_with('.') {
                continue;
            }
            let p = entry.path();
            if entry.file_type().map(|t| t.is_dir()).unwrap_or(false) {
                dirs.push(p);
            } else if entry.file_type().map(|t| t.is_file()).unwrap_or(false) && is_image_file(&p) {
                files.push(p);
            }
        }
        files.sort_by(|a, b| {
            a.file_name()
                .unwrap_or_default()
                .to_string_lossy()
                .to_lowercase()
                .cmp(&b.file_name().unwrap_or_default().to_string_lossy().to_lowercase())
        });
        if let Some(first) = files.into_iter().next() {
            return Some(first);
        }
        dirs.sort();
        queue.extend(dirs);
    }
    None
}

/// Resolves the current LOG root from `config.json` (falling back to `default_log`).
pub fn current_log_root(config_file: &Path, default_log: &Path) -> PathBuf {
    crate::config::resolve_log_root(config_file, default_log)
}

// ---------------------------------------------------------------------------
// Summaries
// ---------------------------------------------------------------------------

fn project_file_totals(conn: &Connection, project: &str) -> (i64, Option<f64>) {
    let row: Option<(i64, Option<f64>)> = conn
        .query_row(
            "SELECT COUNT(*), MAX(mtime) FROM files WHERE project=?1",
            params![project],
            |r| Ok((r.get::<_, i64>(0)?, r.get::<_, Option<f64>>(1)?)),
        )
        .optional()
        .ok()
        .flatten();
    row.unwrap_or((0, None))
}

fn project_top_tags(conn: &Connection, project: &str) -> Vec<String> {
    let mut counts: HashMap<String, i64> = HashMap::new();
    if let Ok(mut stmt) = conn.prepare(
        "SELECT t.tag, COUNT(*) FROM tags t JOIN files f ON f.path = t.path \
         WHERE f.project=?1 AND coalesce(t.tag,'')<>'' GROUP BY t.tag",
    ) {
        if let Ok(rows) = stmt.query_map(params![project], |r| {
            Ok((r.get::<_, String>(0)?, r.get::<_, i64>(1)?))
        }) {
            for (tag, c) in rows.flatten() {
                *counts.entry(tag).or_insert(0) += c;
            }
        }
    }
    if let Ok(mut stmt) = conn.prepare(
        "SELECT tag, COUNT(*) FROM folder_tags WHERE project=?1 AND coalesce(tag,'')<>'' GROUP BY tag",
    ) {
        if let Ok(rows) = stmt.query_map(params![project], |r| {
            Ok((r.get::<_, String>(0)?, r.get::<_, i64>(1)?))
        }) {
            for (tag, c) in rows.flatten() {
                *counts.entry(tag).or_insert(0) += c;
            }
        }
    }
    let mut list: Vec<(String, i64)> = counts.into_iter().collect();
    list.sort_by(|a, b| b.1.cmp(&a.1).then_with(|| a.0.cmp(&b.0)));
    list.into_iter().take(3).map(|(t, _)| t).collect()
}

fn project_favorite(conn: &Connection, project: &str) -> bool {
    conn.query_row(
        "SELECT 1 FROM favorites WHERE project=?1 AND kind='project' \
         AND (path=?1 OR path='' OR path IS NULL OR path LIKE '%/' || ?1 OR path LIKE '%\\' || ?1) LIMIT 1",
        params![project],
        |_| Ok(()),
    )
    .optional()
    .ok()
    .flatten()
    .is_some()
}

fn project_last_visit(conn: &Connection, project: &str) -> Option<String> {
    conn.query_row(
        "SELECT last_visit FROM project_visits WHERE project=?1",
        params![project],
        |r| r.get::<_, Option<String>>(0),
    )
    .optional()
    .ok()
    .flatten()
    .flatten()
}

fn project_custom_cover(conn: &Connection, covers_dir: &Path, project: &str) -> Option<(String, String)> {
    let stored: Option<String> = conn
        .query_row(
            "SELECT path FROM project_covers WHERE project=?1",
            params![project],
            |r| r.get::<_, Option<String>>(0),
        )
        .optional()
        .ok()
        .flatten()
        .flatten();
    let stored = stored?;
    if stored.trim().is_empty() {
        return None;
    }
    let p = PathBuf::from(&stored);
    let p = if p.is_absolute() {
        p
    } else {
        covers_dir.join(&p)
    };
    if !p.is_file() {
        return None;
    }
    let file_name = p.file_name()?.to_string_lossy().to_string();
    Some((p.to_string_lossy().to_string(), file_name))
}

fn build_summary(
    conn: &Connection,
    covers_dir: &Path,
    project_dir: &Path,
    project: &str,
) -> ProjectSummary {
    let (db_files, db_mtime) = project_file_totals(conn, project);
    let (file_count, live_mtime) = if db_files > 0 {
        (db_files, None)
    } else {
        scan_dir_stats(project_dir)
    };
    let latest_mtime = db_mtime.or(live_mtime);
    let subfolder_count = count_direct_subfolders(project_dir);
    let meta = std::fs::metadata(project_dir).ok();
    let created_at = meta.as_ref().and_then(created_secs);

    let (cover_path, cover_kind, cover_file) =
        if let Some((custom_path, file)) = project_custom_cover(conn, covers_dir, project) {
            (Some(custom_path), "custom".to_string(), Some(file))
        } else if let Some(fallback) = find_first_image(project_dir) {
            (Some(fallback.to_string_lossy().to_string()), "fallback".to_string(), None)
        } else {
            (None, "none".to_string(), None)
        };

    ProjectSummary {
        project: project.to_string(),
        path: project_dir.to_string_lossy().to_string(),
        file_count,
        subfolder_count,
        latest_mtime,
        latest_mtime_label: latest_mtime.map(|m| stamp_from_unix(m as i64)),
        created_at,
        top_tags: project_top_tags(conn, project),
        favorite: project_favorite(conn, project),
        last_visit: project_last_visit(conn, project),
        cover_path,
        cover_kind,
        cover_file,
    }
}

/// Lists all active (non-hidden, non-hibernated) projects under `log_root`.
pub fn list_projects_summary(
    conn: &Connection,
    log_root: &Path,
    covers_dir: &Path,
) -> CoreResult<ProjectListResult> {
    let mut projects: Vec<ProjectSummary> = Vec::new();
    if log_root.is_dir() {
        let mut dirs: Vec<(String, PathBuf)> = Vec::new();
        if let Ok(rd) = std::fs::read_dir(log_root) {
            for entry in rd.flatten() {
                let name = entry.file_name().to_string_lossy().to_string();
                if name.starts_with('.') {
                    continue;
                }
                if entry.file_type().map(|t| t.is_dir()).unwrap_or(false) {
                    dirs.push((name, entry.path()));
                }
            }
        }
        dirs.sort_by_key(|a| a.0.to_lowercase());
        for (name, dir) in dirs {
            projects.push(build_summary(conn, covers_dir, &dir, &name));
        }
    }
    let total_files: i64 = projects.iter().map(|p| p.file_count).sum();
    let favorite_count = projects.iter().filter(|p| p.favorite).count() as i64;
    Ok(ProjectListResult {
        projects,
        total_files,
        favorite_count,
        log_root: log_root.to_string_lossy().to_string(),
        covers_dir: covers_dir.to_string_lossy().to_string(),
    })
}

/// Returns a fresh summary for one project (or an error when missing).
pub fn get_project_summary(
    conn: &Connection,
    log_root: &Path,
    covers_dir: &Path,
    project: &str,
) -> CoreResult<ProjectSummary> {
    let name = validate_project_name(project)?;
    let dir = log_root.join(&name);
    if !dir.is_dir() {
        return Err(CoreError::Other(format!("project folder not found: {name}")));
    }
    Ok(build_summary(conn, covers_dir, &dir, &name))
}

// ---------------------------------------------------------------------------
// CRUD
// ---------------------------------------------------------------------------

/// Creates a new project folder inside the LOG root.
pub fn create_project(
    conn: &Connection,
    log_root: &Path,
    covers_dir: &Path,
    name: &str,
) -> CoreResult<ProjectSummary> {
    let name = validate_project_name(name)?;
    std::fs::create_dir_all(log_root)?;
    let dir = log_root.join(&name);
    if dir.exists() {
        return Err(CoreError::Other(format!(
            "project already exists: {name}"
        )));
    }
    std::fs::create_dir_all(&dir)?;
    log_activity(
        conn,
        &name,
        "create_project",
        "created project folder",
        Some(&dir.to_string_lossy()),
    )?;
    Ok(build_summary(conn, covers_dir, &dir, &name))
}

/// Copies `source_image` into `APP_DATA_DIR/.project_covers` and stores it as the
/// project's custom cover. The original image is never modified or moved.
pub fn set_project_cover(
    conn: &Connection,
    log_root: &Path,
    covers_dir: &Path,
    project: &str,
    source_image: &Path,
) -> CoreResult<ProjectCoverResult> {
    let name = validate_project_name(project)?;
    let project_dir = log_root.join(&name);
    if !project_dir.is_dir() {
        return Err(CoreError::Other(format!("project folder not found: {name}")));
    }
    if !source_image.is_file() {
        return Err(CoreError::Other(format!(
            "cover image not found: {}",
            source_image.display()
        )));
    }
    if !is_image_file(source_image) {
        return Err(CoreError::Other(
            "cover must be a PNG, JPG, JPEG, WEBP, GIF or BMP image".into(),
        ));
    }
    std::fs::create_dir_all(covers_dir)?;
    let ext = source_image
        .extension()
        .and_then(|e| e.to_str())
        .map(|e| e.to_ascii_lowercase())
        .unwrap_or_else(|| "png".to_string());
    let stamp_ms = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_millis())
        .unwrap_or(0);
    let file_name = format!(
        "{}_{}_{}.{}",
        safe_file_stem(&name),
        stamp_ms,
        std::process::id(),
        ext
    );
    let dest = covers_dir.join(&file_name);
    std::fs::copy(source_image, &dest)?;
    if !dest.is_file() {
        return Err(CoreError::Other("failed to copy cover image".into()));
    }

    // Remove the previous custom cover copy (only ever inside covers_dir).
    if let Some((old_path, _)) = project_custom_cover(conn, covers_dir, &name) {
        let old = PathBuf::from(&old_path);
        if old != dest && is_inside_dir(&old, covers_dir) {
            let _ = std::fs::remove_file(&old);
        }
    }

    let created = now_stamp();
    conn.execute(
        "INSERT INTO project_covers(project, path, created) VALUES(?1, ?2, ?3) \
         ON CONFLICT(project) DO UPDATE SET path=excluded.path, created=excluded.created",
        params![name, dest.to_string_lossy().to_string(), created],
    )?;
    log_activity(
        conn,
        &name,
        "set_cover",
        &format!("custom cover set ({file_name})"),
        Some(&dest.to_string_lossy()),
    )?;
    Ok(ProjectCoverResult {
        project: name,
        cover_path: dest.to_string_lossy().to_string(),
        cover_file: file_name,
        created,
    })
}

fn is_inside_dir(path: &Path, dir: &Path) -> bool {
    let p = normalize_path(path);
    let d = normalize_path(dir);
    p != d && p.starts_with(&d)
}

/// Removes the custom cover and returns `true` when one existed.
pub fn clear_project_cover(
    conn: &Connection,
    covers_dir: &Path,
    project: &str,
) -> CoreResult<bool> {
    let name = validate_project_name(project)?;
    let existing = project_custom_cover(conn, covers_dir, &name);
    let row_exists: bool = conn
        .query_row(
            "SELECT 1 FROM project_covers WHERE project=?1",
            params![name],
            |_| Ok(()),
        )
        .optional()?
        .is_some();
    conn.execute("DELETE FROM project_covers WHERE project=?1", params![name])?;
    if let Some((stored_path, _)) = existing {
        let p = PathBuf::from(&stored_path);
        if is_inside_dir(&p, covers_dir) {
            let _ = std::fs::remove_file(&p);
        }
    }
    if row_exists {
        log_activity(conn, &name, "clear_cover", "custom cover removed", None)?;
    }
    Ok(row_exists)
}

/// Toggles (or explicitly sets) the favorite flag for a project.
pub fn toggle_project_favorite(
    conn: &Connection,
    project: &str,
    favorite: Option<bool>,
) -> CoreResult<bool> {
    let name = validate_project_name(project)?;
    let current: bool = conn
        .query_row(
            "SELECT 1 FROM favorites WHERE project=?1 AND kind='project' AND path=?1 LIMIT 1",
            params![name],
            |_| Ok(()),
        )
        .optional()?
        .is_some();
    let desired = favorite.unwrap_or(!current);
    if desired {
        if !current {
            conn.execute(
                "INSERT OR REPLACE INTO favorites(project, path, kind, created) VALUES(?1, ?1, 'project', ?2)",
                params![name, now_stamp()],
            )?;
            log_activity(conn, &name, "favorite", "project added to favorites", None)?;
        }
    } else {
        conn.execute(
            "DELETE FROM favorites WHERE project=?1 AND kind='project'",
            params![name],
        )?;
        if current {
            log_activity(conn, &name, "unfavorite", "project removed from favorites", None)?;
        }
    }
    Ok(desired)
}

/// Hibernates a project by renaming it to `.<name>` inside the LOG root.
pub fn hibernate_project(
    conn: &Connection,
    log_root: &Path,
    project: &str,
) -> CoreResult<HibernateResult> {
    let name = validate_project_name(project)?;
    let src = log_root.join(&name);
    if !src.is_dir() {
        return Err(CoreError::Other(format!("project folder not found: {name}")));
    }
    let hidden_name = format!(".{name}");
    let dst = log_root.join(&hidden_name);
    if dst.exists() {
        return Err(CoreError::Other(format!(
            "a hibernated copy already exists: {hidden_name}"
        )));
    }
    std::fs::rename(&src, &dst).map_err(|e| {
        CoreError::Other(format!("failed to hibernate project '{name}': {e}"))
    })?;
    log_activity(
        conn,
        &name,
        "hibernate",
        &format!("renamed to {hidden_name}"),
        Some(&dst.to_string_lossy()),
    )?;
    Ok(HibernateResult {
        project: name,
        from_path: src.to_string_lossy().to_string(),
        to_path: dst.to_string_lossy().to_string(),
        hidden_name,
    })
}

/// Deep-deletes projects: each folder is sent to the OS trash/recycle bin through
/// `trash`, then every project-scoped DB row and custom cover copy is cleaned up.
pub fn delete_projects<F>(
    conn: &Connection,
    log_root: &Path,
    covers_dir: &Path,
    projects: &[String],
    mut trash: F,
) -> CoreResult<DeleteResult>
where
    F: FnMut(&Path) -> CoreResult<()>,
{
    let mut result = DeleteResult::default();
    let mut cover_files_to_remove: Vec<PathBuf> = Vec::new();

    for raw in projects {
        let name = match validate_project_name(raw) {
            Ok(n) => n,
            Err(e) => {
                result.failed.push(DeleteFailure {
                    project: raw.clone(),
                    error: e.to_string(),
                });
                continue;
            }
        };
        let dir = log_root.join(&name);
        if dir.exists() {
            if let Err(e) = trash(&dir) {
                result.failed.push(DeleteFailure {
                    project: name,
                    error: format!("could not move folder to trash: {e}"),
                });
                continue;
            }
        }
        if let Some((cover_path, _)) = project_custom_cover(conn, covers_dir, &name) {
            let p = PathBuf::from(cover_path);
            if is_inside_dir(&p, covers_dir) {
                cover_files_to_remove.push(p);
            }
        }
        match cleanup_project_db(conn, &name, &dir) {
            Ok(()) => result.deleted.push(name),
            Err(e) => result.failed.push(DeleteFailure {
                project: name,
                error: e.to_string(),
            }),
        }
    }

    for p in cover_files_to_remove {
        let _ = std::fs::remove_file(p);
    }
    Ok(result)
}

/// Deletes every DB row that belongs to `project`.
pub fn cleanup_project_db(conn: &Connection, project: &str, project_dir: &Path) -> CoreResult<()> {
    let tx = conn.unchecked_transaction()?;
    // Tags reference file paths rather than projects.
    tx.execute(
        "DELETE FROM tags WHERE path IN (SELECT path FROM files WHERE project=?1)",
        params![project],
    )?;
    tx.execute(
        "DELETE FROM relation_edges WHERE tree_id IN (SELECT tree_id FROM relation_trees WHERE project=?1)",
        params![project],
    )?;
    tx.execute(
        "DELETE FROM relation_nodes WHERE tree_id IN (SELECT tree_id FROM relation_trees WHERE project=?1)",
        params![project],
    )?;
    for table in [
        "files",
        "file_tag_catalog",
        "folder_tags",
        "folder_specialty_catalog",
        "search_history",
        "saved_searches",
        "project_search_state",
        "favorites",
        "project_view_state",
        "file_changes",
        "project_visits",
        "file_open_history",
        "project_scan_state",
        "activity_log",
        "workspace_tools",
        "recycle_bin",
        "project_covers",
        "file_links",
        "relation_trees",
    ] {
        tx.execute(&format!("DELETE FROM {} WHERE project=?1", table), params![project])?;
    }
    // Audit trail entry for the deletion itself.
    tx.execute(
        "INSERT INTO activity_log(project, action, details, path, occurred_at) VALUES(?1, 'delete_project', 'moved to OS trash and removed local index', ?2, ?3)",
        params![project, project_dir.to_string_lossy().to_string(), now_stamp()],
    )?;
    tx.commit()?;
    Ok(())
}

// ---------------------------------------------------------------------------
// LOG path change + index rebasing
// ---------------------------------------------------------------------------

fn strip_prefix_ci(path: &str, prefix: &str) -> Option<String> {
    let p = path.trim_end_matches(['/', '\\']);
    let pref = prefix.trim_end_matches(['/', '\\']);
    if p.len() < pref.len() {
        return None;
    }
    let (head, tail) = p.split_at(pref.len());
    let matches = if std::env::consts::OS == "windows" {
        head.eq_ignore_ascii_case(pref)
    } else {
        head == pref
    };
    if !matches {
        return None;
    }
    // Require a separator boundary (or exact match).
    if tail.is_empty() {
        return Some(String::new());
    }
    let first = tail.chars().next()?;
    if first == '/' || first == '\\' {
        Some(tail.trim_start_matches(['/', '\\']).to_string())
    } else {
        None
    }
}

fn join_under(root: &str, rel: &str) -> String {
    let sep = if root.contains('\\') && !root.contains('/') {
        '\\'
    } else {
        std::path::MAIN_SEPARATOR
    };
    if rel.is_empty() {
        return root.to_string();
    }
    let base = root.trim_end_matches(['/', '\\']);
    let rel = rel.trim_start_matches(['/', '\\']);
    let mut out = base.to_string();
    for seg in rel.split(['/', '\\']).filter(|s| !s.is_empty()) {
        out.push(sep);
        out.push_str(seg);
    }
    out
}

/// Rewrites stored absolute paths after the LOG root changes from `old_root` to
/// `new_root`. Projects that do not exist in `new_root` are reported and skipped.
pub fn rebase_project_index(
    conn: &Connection,
    old_root: &Path,
    new_root: &Path,
) -> CoreResult<RebaseReport> {
    let mut report = RebaseReport::default();
    let old_norm = normalize_path(old_root);
    let new_norm = normalize_path(new_root);
    if old_norm == new_norm {
        return Ok(report);
    }
    let old_root_s = old_norm.to_string_lossy().to_string();
    let old_root_raw = old_root.to_string_lossy().to_string();
    let new_root_s = new_norm.to_string_lossy().to_string();

    let mut new_projects: Vec<String> = Vec::new();
    if new_norm.is_dir() {
        if let Ok(rd) = std::fs::read_dir(&new_norm) {
            for entry in rd.flatten() {
                let name = entry.file_name().to_string_lossy().to_string();
                if name.starts_with('.') {
                    continue;
                }
                if entry.file_type().map(|t| t.is_dir()).unwrap_or(false) {
                    new_projects.push(name);
                }
            }
        }
    }

    let tx = conn.unchecked_transaction()?;
    let mut existing_projects: Vec<String> = {
        let mut stmt = tx.prepare("SELECT DISTINCT project FROM files")?;
        let rows = stmt.query_map([], |r| r.get::<_, Option<String>>(0))?;
        rows.flatten().flatten().collect()
    };
    existing_projects.sort();
    for p in &existing_projects {
        if !new_projects.iter().any(|n| n == p) {
            report.skipped_missing_projects.push(p.clone());
        }
    }

    for project in &new_projects {
        let old_prefixes = [
            join_under(&old_root_raw, project),
            join_under(&old_root_s, project),
        ];
        let new_proj_root = join_under(&new_root_s, project);
        let rows: Vec<String> = {
            let mut stmt = tx.prepare("SELECT path FROM files WHERE project=?1")?;
            let mapped = stmt.query_map(params![project], |r| r.get::<_, String>(0))?;
            mapped.flatten().collect()
        };
        let mut moved: Vec<(String, String)> = Vec::new();
        for path in rows {
            let rel = old_prefixes
                .iter()
                .find_map(|prefix| strip_prefix_ci(&path, prefix));
            if let Some(rel) = rel {
                let new_path = join_under(&new_proj_root, &rel);
                if new_path != path {
                    moved.push((path, new_path));
                }
            }
        }
        if moved.is_empty() {
            continue;
        }
        report.rebased_projects += 1;
        for (old_path, new_path) in moved {
            // Only move rows when the file actually exists under the new root.
            let new_fs_path = Path::new(&new_path);
            if !new_fs_path.exists() {
                if std::env::var_os("RASD_DEBUG_REBASE").is_some() {
                    eprintln!("MISSING old={old_path:?} new={new_path:?}");
                }
                continue;
            }
            report.updated_files += tx.execute(
                "UPDATE OR IGNORE files SET path=?1 WHERE path=?2",
                params![new_path, old_path],
            )?;
            report.updated_tags += tx.execute(
                "UPDATE OR IGNORE tags SET path=?1 WHERE path=?2",
                params![new_path, old_path],
            )?;
            report.updated_favorites += tx.execute(
                "UPDATE OR IGNORE favorites SET path=?1 WHERE path=?2",
                params![new_path, old_path],
            )?;
            let l1 = tx.execute(
                "UPDATE OR IGNORE file_links SET path1=?1 WHERE path1=?2",
                params![new_path, old_path],
            )?;
            let l2 = tx.execute(
                "UPDATE OR IGNORE file_links SET path2=?1 WHERE path2=?2",
                params![new_path, old_path],
            )?;
            report.updated_links += l1 + l2;
            let h = tx.execute(
                "UPDATE file_open_history SET path=?1 WHERE path=?2",
                params![new_path, old_path],
            )?;
            let rb = tx.execute(
                "UPDATE recycle_bin SET original_path=?1 WHERE original_path=?2",
                params![new_path, old_path],
            )?;
            let al = tx.execute(
                "UPDATE activity_log SET path=?1 WHERE path=?2",
                params![new_path, old_path],
            )?;
            report.updated_history += h + rb + al;
        }
    }
    tx.commit()?;
    Ok(report)
}

/// Changes the LOG root: creates the folder, updates `config.json` and rebases the index.
pub fn change_log_path(
    conn: &Connection,
    config_file: &Path,
    old_root: &Path,
    new_root: &str,
    default_log_root: &Path,
) -> CoreResult<ChangeLogPathResult> {
    let trimmed = new_root.trim();
    let target = if trimmed.is_empty() {
        default_log_root.to_path_buf()
    } else {
        PathBuf::from(trimmed)
    };
    std::fs::create_dir_all(&target).map_err(|e| {
        CoreError::Other(format!("cannot create LOG folder '{}': {e}", target.display()))
    })?;
    let target_norm = normalize_path(&target);
    let default_norm = normalize_path(default_log_root);
    let is_custom = target_norm != default_norm;

    if is_custom {
        update_config(config_file, |map| {
            map.insert(
                "custom_log_path".to_string(),
                Value::String(target_norm.to_string_lossy().to_string()),
            );
        })?;
    } else {
        update_config(config_file, |map| {
            map.remove("custom_log_path");
        })?;
    }

    let report = if normalize_path(old_root) != target_norm {
        rebase_project_index(conn, old_root, &target_norm)?
    } else {
        RebaseReport::default()
    };

    Ok(ChangeLogPathResult {
        log_root: target_norm.to_string_lossy().to_string(),
        custom: is_custom,
        report,
    })
}

// ---------------------------------------------------------------------------
// Project images (cover picker) & workspace data
// ---------------------------------------------------------------------------

/// Lists raster images inside a project folder (for the cover picker).
pub fn list_project_images(
    log_root: &Path,
    project: &str,
    limit: usize,
) -> CoreResult<Vec<String>> {
    let name = validate_project_name(project)?;
    let project_dir = log_root.join(&name);
    if !project_dir.is_dir() {
        return Err(CoreError::Other(format!("project folder not found: {name}")));
    }
    let mut images: Vec<PathBuf> = Vec::new();
    let mut stack = vec![(project_dir.clone(), 0usize)];
    while let Some((cur, depth)) = stack.pop() {
        if images.len() >= limit || depth > 6 {
            continue;
        }
        let Ok(rd) = std::fs::read_dir(&cur) else {
            continue;
        };
        for entry in rd.flatten() {
            let fname = entry.file_name().to_string_lossy().to_string();
            if fname.starts_with('.') {
                continue;
            }
            let p = entry.path();
            if entry.file_type().map(|t| t.is_dir()).unwrap_or(false) {
                if depth < 6 {
                    stack.push((p, depth + 1));
                }
            } else if entry.file_type().map(|t| t.is_file()).unwrap_or(false) && is_image_file(&p) {
                images.push(p);
                if images.len() >= limit {
                    break;
                }
            }
        }
    }
    images.sort_by(|a, b| {
        let da = a.components().count();
        let db = b.components().count();
        da.cmp(&db).then_with(|| {
            a.to_string_lossy()
                .to_lowercase()
                .cmp(&b.to_string_lossy().to_lowercase())
        })
    });
    images.truncate(limit);
    Ok(images
        .into_iter()
        .map(|p| p.to_string_lossy().to_string())
        .collect())
}

fn list_direct_entries(project_dir: &Path) -> Vec<DirEntryInfo> {
    let mut out: Vec<DirEntryInfo> = Vec::new();
    let Ok(rd) = std::fs::read_dir(project_dir) else {
        return out;
    };
    for entry in rd.flatten() {
        let name = entry.file_name().to_string_lossy().to_string();
        if name.starts_with('.') {
            continue;
        }
        let p = entry.path();
        let Ok(ft) = entry.file_type() else { continue };
        let meta = entry.metadata().ok();
        out.push(DirEntryInfo {
            rel: name.clone(),
            name,
            is_dir: ft.is_dir(),
            size: if ft.is_file() {
                meta.as_ref().map(|m| m.len()).unwrap_or(0)
            } else {
                0
            },
            mtime: meta.as_ref().and_then(unix_secs),
            ext: if ft.is_dir() { String::new() } else { ext_of(&p) },
        });
    }
    out.sort_by(|a, b| {
        b.is_dir
            .cmp(&a.is_dir)
            .then_with(|| a.name.to_lowercase().cmp(&b.name.to_lowercase()))
    });
    out
}

/// Collects everything the Phase-2 project tab & workspace launcher needs.
pub fn get_project_workspace_data(
    conn: &Connection,
    log_root: &Path,
    covers_dir: &Path,
    project: &str,
) -> CoreResult<ProjectWorkspaceData> {
    let name = validate_project_name(project)?;
    let project_dir = log_root.join(&name);
    let summary = if project_dir.is_dir() {
        build_summary(conn, covers_dir, &project_dir, &name)
    } else {
        // Folder missing — return an honest default summary rather than failing.
        ProjectSummary {
            project: name.clone(),
            path: project_dir.to_string_lossy().to_string(),
            file_count: project_file_totals(conn, &name).0,
            subfolder_count: 0,
            latest_mtime: project_file_totals(conn, &name).1,
            latest_mtime_label: project_file_totals(conn, &name)
                .1
                .map(|m| stamp_from_unix(m as i64)),
            created_at: None,
            top_tags: project_top_tags(conn, &name),
            favorite: project_favorite(conn, &name),
            last_visit: project_last_visit(conn, &name),
            cover_path: None,
            cover_kind: "none".to_string(),
            cover_file: None,
        }
    };

    let folders = list_direct_entries(&project_dir);

    let favorites = conn
        .prepare("SELECT path, kind, created FROM favorites WHERE project=?1 ORDER BY created DESC")
        .and_then(|mut stmt| {
            stmt.query_map(params![name], |r| {
                Ok(FavoriteRow {
                    path: r.get::<_, Option<String>>(0)?.unwrap_or_default(),
                    kind: r.get::<_, Option<String>>(1)?.unwrap_or_default(),
                    created: r.get::<_, Option<String>>(2)?.unwrap_or_default(),
                })
            })
            .map(|rows| rows.flatten().collect::<Vec<_>>())
        })
        .unwrap_or_default();

    let recent_opens = conn
        .prepare(
            "SELECT path, opened_at FROM file_open_history WHERE project=?1 ORDER BY opened_at DESC, id DESC LIMIT 60",
        )
        .and_then(|mut stmt| {
            stmt.query_map(params![name], |r| {
                Ok(OpenHistoryRow {
                    path: r.get::<_, String>(0)?,
                    opened_at: r.get::<_, String>(1)?,
                })
            })
            .map(|rows| rows.flatten().collect::<Vec<_>>())
        })
        .unwrap_or_default();

    let changes = conn
        .prepare(
            "SELECT path, kind, changed_at FROM file_changes WHERE project=?1 ORDER BY changed_at DESC, id DESC LIMIT 60",
        )
        .and_then(|mut stmt| {
            stmt.query_map(params![name], |r| {
                Ok(ChangeRow {
                    path: r.get::<_, Option<String>>(0)?.unwrap_or_default(),
                    kind: r.get::<_, Option<String>>(1)?.unwrap_or_default(),
                    changed_at: r.get::<_, Option<String>>(2)?.unwrap_or_default(),
                })
            })
            .map(|rows| rows.flatten().collect::<Vec<_>>())
        })
        .unwrap_or_default();

    let activity = conn
        .prepare(
            "SELECT action, details, path, occurred_at FROM activity_log WHERE project=?1 ORDER BY occurred_at DESC, id DESC LIMIT 60",
        )
        .and_then(|mut stmt| {
            stmt.query_map(params![name], |r| {
                Ok(ActivityRow {
                    action: r.get::<_, String>(0)?,
                    details: r.get::<_, Option<String>>(1)?.unwrap_or_default(),
                    path: r.get::<_, Option<String>>(2)?,
                    occurred_at: r.get::<_, Option<String>>(3)?.unwrap_or_default(),
                })
            })
            .map(|rows| rows.flatten().collect::<Vec<_>>())
        })
        .unwrap_or_default();

    let relations = conn
        .prepare(
            "SELECT t.tree_id, t.name, t.description, t.updated_at, \
                (SELECT COUNT(*) FROM relation_nodes n WHERE n.tree_id = t.tree_id), \
                (SELECT COUNT(*) FROM relation_edges e WHERE e.tree_id = t.tree_id) \
             FROM relation_trees t WHERE t.project=?1 ORDER BY t.updated_at DESC",
        )
        .and_then(|mut stmt| {
            stmt.query_map(params![name], |r| {
                Ok(RelationTreeInfo {
                    tree_id: r.get::<_, String>(0)?,
                    name: r.get::<_, String>(1)?,
                    description: r.get::<_, Option<String>>(2)?.unwrap_or_default(),
                    updated_at: r.get::<_, Option<String>>(3)?.unwrap_or_default(),
                    node_count: r.get::<_, i64>(4)?,
                    edge_count: r.get::<_, i64>(5)?,
                })
            })
            .map(|rows| rows.flatten().collect::<Vec<_>>())
        })
        .unwrap_or_default();

    let specialties = conn
        .prepare("SELECT tag FROM folder_specialty_catalog WHERE project=?1 ORDER BY tag")
        .and_then(|mut stmt| {
            stmt.query_map(params![name], |r| r.get::<_, String>(0))
                .map(|rows| rows.flatten().collect::<Vec<_>>())
        })
        .unwrap_or_default();

    let folder_tags = conn
        .prepare("SELECT path, tag, created FROM folder_tags WHERE project=?1 ORDER BY tag, path")
        .and_then(|mut stmt| {
            stmt.query_map(params![name], |r| {
                Ok(FolderTagRow {
                    path: r.get::<_, Option<String>>(0)?.unwrap_or_default(),
                    tag: r.get::<_, Option<String>>(1)?.unwrap_or_default(),
                    created: r.get::<_, Option<String>>(2)?.unwrap_or_default(),
                })
            })
            .map(|rows| rows.flatten().collect::<Vec<_>>())
        })
        .unwrap_or_default();

    let trash = conn
        .prepare(
            "SELECT coalesce(original_path,''), coalesce(bin_path,''), coalesce(deleted_at,'') FROM recycle_bin WHERE project=?1 ORDER BY deleted_at DESC",
        )
        .and_then(|mut stmt| {
            stmt.query_map(params![name], |r| {
                Ok(TrashRow {
                    original_path: r.get::<_, String>(0)?,
                    bin_path: r.get::<_, String>(1)?,
                    deleted_at: r.get::<_, String>(2)?,
                })
            })
            .map(|rows| rows.flatten().collect::<Vec<_>>())
        })
        .unwrap_or_default();

    let mut extension_stats = conn
        .prepare(
            "SELECT coalesce(ext,''), COUNT(*), coalesce(SUM(size),0) FROM files WHERE project=?1 GROUP BY coalesce(ext,'') ORDER BY COUNT(*) DESC, coalesce(ext,'') ASC LIMIT 14",
        )
        .and_then(|mut stmt| {
            stmt.query_map(params![name], |r| {
                Ok(ExtensionStat {
                    ext: r.get::<_, String>(0)?,
                    count: r.get::<_, i64>(1)?,
                    size: r.get::<_, i64>(2)?,
                })
            })
            .map(|rows| rows.flatten().collect::<Vec<_>>())
        })
        .unwrap_or_default();
    if extension_stats.is_empty() && summary.file_count > 0 {
        // Fall back to a live extension histogram when nothing is indexed yet.
        let mut counts: HashMap<String, (i64, i64)> = HashMap::new();
        let mut stack = vec![project_dir.clone()];
        let mut visited = 0usize;
        while let Some(cur) = stack.pop() {
            if visited > 20_000 {
                break;
            }
            let Ok(rd) = std::fs::read_dir(&cur) else { continue };
            for entry in rd.flatten() {
                visited += 1;
                let fname = entry.file_name().to_string_lossy().to_string();
                if fname.starts_with('.') {
                    continue;
                }
                let p = entry.path();
                if entry.file_type().map(|t| t.is_dir()).unwrap_or(false) {
                    stack.push(p);
                } else if entry.file_type().map(|t| t.is_file()).unwrap_or(false) {
                    let e = ext_of(&p);
                    let size = entry.metadata().map(|m| m.len() as i64).unwrap_or(0);
                    let slot = counts.entry(e).or_insert((0, 0));
                    slot.0 += 1;
                    slot.1 += size;
                }
            }
        }
        let mut list: Vec<ExtensionStat> = counts
            .into_iter()
            .map(|(ext, (count, size))| ExtensionStat { ext, count, size })
            .collect();
        list.sort_by(|a, b| b.count.cmp(&a.count).then_with(|| a.ext.cmp(&b.ext)));
        list.truncate(14);
        extension_stats = list;
    }

    let tags = conn
        .prepare(
            "SELECT DISTINCT t.tag FROM tags t JOIN files f ON f.path=t.path WHERE f.project=?1 AND coalesce(t.tag,'')<>'' ORDER BY t.tag",
        )
        .and_then(|mut stmt| {
            stmt.query_map(params![name], |r| r.get::<_, String>(0))
                .map(|rows| rows.flatten().collect::<Vec<_>>())
        })
        .unwrap_or_default();

    Ok(ProjectWorkspaceData {
        summary,
        folders,
        favorites,
        recent_opens,
        changes,
        activity,
        relations,
        specialties,
        folder_tags,
        trash,
        extension_stats,
        tags,
    })
}

/// Records a folder-independent specialty tag on the project.
pub fn add_project_specialty(conn: &Connection, project: &str, tag: &str) -> CoreResult<()> {
    let name = validate_project_name(project)?;
    let tag = tag.trim();
    if tag.is_empty() {
        return Err(CoreError::Other("specialty must not be empty".into()));
    }
    conn.execute(
        "INSERT OR IGNORE INTO folder_specialty_catalog(project, tag, created) VALUES(?1, ?2, ?3)",
        params![name, tag, now_stamp()],
    )?;
    log_activity(conn, &name, "add_specialty", tag, None)?;
    Ok(())
}

/// Removes a specialty tag from the project.
pub fn remove_project_specialty(conn: &Connection, project: &str, tag: &str) -> CoreResult<bool> {
    let name = validate_project_name(project)?;
    let n = conn.execute(
        "DELETE FROM folder_specialty_catalog WHERE project=?1 AND tag=?2",
        params![name, tag.trim()],
    )?;
    if n > 0 {
        log_activity(conn, &name, "remove_specialty", tag.trim(), None)?;
    }
    Ok(n > 0)
}

/// Clears the recycle-bin history rows for one project and removes any bin copies.
pub fn empty_project_trash(conn: &Connection, project: &str) -> CoreResult<usize> {
    let name = validate_project_name(project)?;
    let rows: Vec<String> = conn
        .prepare("SELECT coalesce(bin_path,'') FROM recycle_bin WHERE project=?1")
        .and_then(|mut stmt| {
            stmt.query_map(params![name], |r| r.get::<_, String>(0))
                .map(|rows| rows.flatten().collect())
        })
        .unwrap_or_default();
    let mut removed_paths = 0usize;
    for p in rows {
        if p.trim().is_empty() {
            continue;
        }
        let path = Path::new(&p);
        if path.exists() && path.components().any(|c| c.as_os_str() == ".recycle_bin") {
            if path.is_dir() {
                let _ = std::fs::remove_dir_all(path);
            } else {
                let _ = std::fs::remove_file(path);
            }
            removed_paths += 1;
        }
    }
    let n = conn.execute("DELETE FROM recycle_bin WHERE project=?1", params![name])?;
    if n > 0 {
        log_activity(conn, &name, "empty_trash", "cleared project trash records", None)?;
    }
    Ok(n + removed_paths)
}

/// Deletes all relation trees/edges/nodes and file links across the whole app.
pub fn clear_all_relations(conn: &Connection) -> CoreResult<usize> {
    let tx = conn.unchecked_transaction()?;
    let edges = tx.execute("DELETE FROM relation_edges", [])?;
    let nodes = tx.execute("DELETE FROM relation_nodes", [])?;
    let trees = tx.execute("DELETE FROM relation_trees", [])?;
    let links = tx.execute("DELETE FROM file_links", [])?;
    tx.commit()?;
    Ok(edges + nodes + trees + links)
}

/// Writes a per-project JSON snapshot into `APP_DATA_DIR/backups/projects/`.
pub fn export_project_backup(
    conn: &Connection,
    log_root: &Path,
    covers_dir: &Path,
    app_data_dir: &Path,
    project: &str,
) -> CoreResult<String> {
    let name = validate_project_name(project)?;
    let data = get_project_workspace_data(conn, log_root, covers_dir, &name)?;
    let payload = json!({
        "format": "rasd-project-backup-v1",
        "appVersion": crate::config::APP_VERSION,
        "exportedAt": now_stamp(),
        "project": name,
        "data": data,
    });
    let dir = app_data_dir.join("backups").join("projects");
    std::fs::create_dir_all(&dir)?;
    let stamp = chrono::Local::now().format("%Y%m%d_%H%M%S").to_string();
    let file = dir.join(format!("{}_{}.json", safe_file_stem(&name), stamp));
    crate::config::write_json_atomic(&file, &payload)?;
    log_activity(
        conn,
        &name,
        "export_backup",
        "project snapshot exported",
        Some(&file.to_string_lossy()),
    )?;
    Ok(file.to_string_lossy().to_string())
}

/// Creates the standard `.project_covers` directory name used by `AppPaths`.
pub fn covers_dirname() -> &'static str {
    PROJECT_COVER_DIRNAME
}

#[allow(dead_code)]
fn _unused_import_guard(_: CoreError) {}
