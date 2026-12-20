//! Selective Backup (3-state ZIP export) & Smart Import (4 modes).
//!
//! * **Selective Export** streams chosen project files + an optional
//!   `.rasd_meta/project_meta.json` (tags, favorites, folder specialties and
//!   relation trees) into `<APP_DATA_DIR>/exports/rasd-sync-<stamp>.zip`.
//!   The user's `LOG` folder is only ever read, never written to.
//! * **Smart Import** inspects a ZIP with a strict Zip-Slip guard, computes
//!   per-file conflict status, applies metadata to SQLite, and supports the
//!   four modes `smart_merge`, `merge`, `overwrite` and `into_existing`.
//!   `.rasd_meta` payloads are consumed into the database and never extracted
//!   into `LOG`.

use crate::archive::{sanitize_entry_path, verify_within_root, zip_entry_is_symlink};
use crate::config::APP_VERSION;
use crate::db::now_stamp;
use crate::{CoreError, CoreResult};
use rusqlite::{params, Connection};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::fs::File;
use std::io::{Read, Write};
use std::path::{Component, Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use walkdir::WalkDir;

pub const SYNC_FORMAT: &str = "rasd-sync-v1";
pub const MANIFEST_NAME: &str = "rasd_sync_manifest.json";
pub const META_DIR: &str = ".rasd_meta";
pub const META_FILE: &str = "project_meta.json";
pub const IMPORT_MODES: [&str; 4] = ["smart_merge", "merge", "overwrite", "into_existing"];

/// Options controlling which metadata sections are bundled into the export.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase", default)]
pub struct SyncExportOptions {
    pub include_tags: bool,
    pub include_favorites: bool,
    pub include_specialties: bool,
    pub include_relations: bool,
}

impl Default for SyncExportOptions {
    fn default() -> Self {
        Self {
            include_tags: true,
            include_favorites: true,
            include_specialties: true,
            include_relations: true,
        }
    }
}

impl SyncExportOptions {
    pub fn any(&self) -> bool {
        self.include_tags || self.include_favorites || self.include_specialties || self.include_relations
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct ExportTreeFile {
    pub rel: String,
    pub name: String,
    pub size: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct ExportTreeProject {
    pub project: String,
    pub path: String,
    pub files: Vec<ExportTreeFile>,
    pub file_count: u32,
    pub total_size: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct ExportTree {
    pub projects: Vec<ExportTreeProject>,
    pub total_files: u32,
    pub total_size: u64,
    pub locked: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct ProjectSelection {
    pub project: String,
    /// Selected file paths relative to the project root (POSIX separators).
    #[serde(default)]
    pub files: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, Default)]
#[serde(rename_all = "camelCase")]
pub struct ExportSelection {
    #[serde(default)]
    pub projects: Vec<ProjectSelection>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct SyncProgress {
    pub phase: String,
    pub project: String,
    pub current: u32,
    pub total: u32,
    pub file: String,
    pub percent: u32,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct ExportResult {
    pub path: String,
    pub file_count: u32,
    pub project_count: u32,
    pub total_bytes: u64,
    pub has_metadata: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, Default)]
#[serde(rename_all = "camelCase")]
pub struct MetaSummary {
    pub tags: u32,
    pub favorites: u32,
    pub specialties: u32,
    pub relations: u32,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct ImportFileInfo {
    pub rel: String,
    pub size: u64,
    pub modified: String,
    /// `new` | `identical` | `different` | `newer_archive` | `newer_local`
    pub status: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct ImportProjectInfo {
    pub project: String,
    pub target_exists: bool,
    pub file_count: u32,
    pub total_bytes: u64,
    pub has_metadata: bool,
    pub meta: MetaSummary,
    pub files: Vec<ImportFileInfo>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct ImportInspection {
    pub zip_path: String,
    pub format: String,
    pub exported_at: String,
    pub projects: Vec<ImportProjectInfo>,
    pub total_files: u32,
    pub total_bytes: u64,
    pub ignored_entries: u32,
}

/// `mode` is one of `smart_merge` | `merge` | `overwrite` | `into_existing`.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, Default)]
#[serde(rename_all = "camelCase", default)]
pub struct ImportOptions {
    pub mode: String,
    pub target_project: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct ImportProjectSelection {
    pub project: String,
    #[serde(default)]
    pub files: Vec<String>,
    #[serde(default)]
    pub include_metadata: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, Default)]
#[serde(rename_all = "camelCase")]
pub struct ImportSelection {
    #[serde(default)]
    pub projects: Vec<ImportProjectSelection>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, Default)]
#[serde(rename_all = "camelCase")]
pub struct ImportResult {
    pub projects: Vec<String>,
    pub imported: u32,
    pub updated: u32,
    pub skipped: u32,
    pub metadata_applied: u32,
    pub relation_trees_imported: u32,
}

// ---------------------------------------------------------------------------
// Filesystem scanning helpers (read-only on LOG)
// ---------------------------------------------------------------------------

fn scan_rel_files(root: &Path) -> Vec<(String, u64)> {
    let mut out = Vec::new();
    if !root.is_dir() {
        return out;
    }
    let walker = WalkDir::new(root)
        .min_depth(1)
        .follow_links(false)
        .into_iter()
        .filter_entry(|e| {
            let n = e.file_name().to_string_lossy();
            !n.starts_with('.')
        });
    for entry in walker.flatten() {
        if !entry.file_type().is_file() {
            continue;
        }
        let Ok(rel_path) = entry.path().strip_prefix(root) else {
            continue;
        };
        let rel = rel_path
            .components()
            .map(|c| c.as_os_str().to_string_lossy().to_string())
            .collect::<Vec<_>>()
            .join("/");
        if rel.is_empty() {
            continue;
        }
        let size = entry.metadata().map(|m| m.len()).unwrap_or(0);
        out.push((rel, size));
    }
    out.sort_by(|a, b| a.0.to_lowercase().cmp(&b.0.to_lowercase()).then_with(|| a.0.cmp(&b.0)));
    out
}

fn list_project_names(conn: &Connection, log_root: &Path) -> Vec<String> {
    let mut names: Vec<String> = Vec::new();
    if let Ok(entries) = std::fs::read_dir(log_root) {
        for entry in entries.flatten() {
            if !entry.path().is_dir() {
                continue;
            }
            let name = entry.file_name().to_string_lossy().to_string();
            if name.trim().is_empty() || name.starts_with('.') {
                continue;
            }
            names.push(name);
        }
    }
    // Include DB projects whose folder exists on disk only (LOG is source of truth).
    let _ = conn;
    names.sort_by(|a, b| a.to_lowercase().cmp(&b.to_lowercase()).then_with(|| a.cmp(b)));
    names.dedup_by(|a, b| a.eq_ignore_ascii_case(b));
    names
}

/// Builds the export selection tree (all projects or one focused project).
pub fn build_export_tree(
    conn: &Connection,
    log_root: &Path,
    project: Option<&str>,
) -> CoreResult<ExportTree> {
    let names: Vec<String> = match project {
        Some(p) => {
            let name = crate::projects::validate_project_name(p)?;
            let dir = log_root.join(&name);
            if !dir.is_dir() {
                return Err(CoreError::Other(format!("project folder not found: {name}")));
            }
            vec![name]
        }
        None => list_project_names(conn, log_root),
    };
    let mut projects = Vec::new();
    let mut total_files = 0u32;
    let mut total_size = 0u64;
    for name in names {
        let dir = log_root.join(&name);
        let files: Vec<ExportTreeFile> = scan_rel_files(&dir)
            .into_iter()
            .map(|(rel, size)| ExportTreeFile {
                name: rel.rsplit('/').next().unwrap_or(&rel).to_string(),
                rel,
                size,
            })
            .collect();
        let project_size: u64 = files.iter().map(|f| f.size).sum();
        total_files += files.len() as u32;
        total_size += project_size;
        projects.push(ExportTreeProject {
            project: name,
            path: dir.to_string_lossy().to_string(),
            file_count: files.len() as u32,
            total_size: project_size,
            files,
        });
    }
    Ok(ExportTree {
        projects,
        total_files,
        total_size,
        locked: crate::security::password_enabled(conn),
    })
}

// ---------------------------------------------------------------------------
// Metadata (project_meta.json)
// ---------------------------------------------------------------------------

fn strip_project_prefix(raw: &str, root: &Path) -> Option<String> {
    let abs_s = raw.replace('\\', "/");
    let root_s = root.to_string_lossy().replace('\\', "/");
    let abs_low = abs_s.trim_end_matches('/').to_lowercase();
    let root_low = root_s.trim_end_matches('/').to_lowercase();
    let prefix = format!("{root_low}/");
    if abs_low.starts_with(&prefix) {
        let cut = root_s.trim_end_matches('/').len() + 1;
        return Some(abs_s[cut..].to_string());
    }
    None
}

fn build_project_meta(
    conn: &Connection,
    log_root: &Path,
    project: &str,
    options: &SyncExportOptions,
) -> CoreResult<Value> {
    let root = log_root.join(project);
    let mut meta = json!({
        "schemaVersion": 1,
        "project": project,
        "exportedAt": now_stamp(),
        "appVersion": APP_VERSION,
    });
    if options.include_tags {
        let mut tags: Vec<Value> = Vec::new();
        let mut stmt = conn.prepare("SELECT path, tag FROM tags ORDER BY path, tag")?;
        let rows = stmt.query_map([], |r| {
            Ok((
                r.get::<_, Option<String>>(0)?.unwrap_or_default(),
                r.get::<_, String>(1)?,
            ))
        })?;
        for (path, tag) in rows.flatten() {
            if let Some(rel) = strip_project_prefix(&path, &root) {
                if !rel.is_empty() {
                    tags.push(json!({ "rel": rel, "tag": tag }));
                }
            }
        }
        meta["tags"] = Value::Array(tags);
    }
    if options.include_favorites {
        let mut favs: Vec<Value> = Vec::new();
        let mut stmt = conn.prepare(
            "SELECT path, kind FROM favorites WHERE lower(project)=lower(?1) \
             AND kind IN ('file','folder') ORDER BY path",
        )?;
        let rows = stmt.query_map(params![project], |r| {
            Ok((
                r.get::<_, Option<String>>(0)?.unwrap_or_default(),
                r.get::<_, Option<String>>(1)?.unwrap_or_else(|| "file".into()),
            ))
        })?;
        for (path, kind) in rows.flatten() {
            if let Some(rel) = strip_project_prefix(&path, &root) {
                if !rel.is_empty() {
                    favs.push(json!({ "rel": rel, "kind": kind }));
                }
            }
        }
        meta["favorites"] = Value::Array(favs);
    }
    if options.include_specialties {
        let mut specs: Vec<Value> = Vec::new();
        let mut stmt = conn.prepare(
            "SELECT path, tag FROM folder_tags WHERE lower(project)=lower(?1) ORDER BY path, tag",
        )?;
        let rows = stmt.query_map(params![project], |r| {
            Ok((
                r.get::<_, Option<String>>(0)?.unwrap_or_default(),
                r.get::<_, String>(1)?,
            ))
        })?;
        for (path, tag) in rows.flatten() {
            specs.push(json!({ "path": path, "tag": tag }));
        }
        meta["specialties"] = Value::Array(specs);
    }
    if options.include_relations {
        meta["relations"] = crate::file_ops::project_relation_snapshot(conn, project)?;
    }
    Ok(meta)
}

/// Applies parsed `project_meta.json` to SQLite for `target_project`.
/// Returns `(applied_items, imported_relation_trees)`.
pub fn apply_project_meta(
    conn: &Connection,
    app_data_dir: &Path,
    log_root: &Path,
    target_project: &str,
    meta: &Value,
) -> CoreResult<(u32, u32)> {
    let project = crate::projects::validate_project_name(target_project)?;
    let root = log_root.join(&project);
    std::fs::create_dir_all(&root)?;
    let now = now_stamp();
    let mut applied = 0u32;

    if let Some(tags) = meta.get("tags").and_then(|v| v.as_array()) {
        for t in tags {
            let Some(rel) = t.get("rel").and_then(|v| v.as_str()) else { continue };
            let Some(tag) = t.get("tag").and_then(|v| v.as_str()) else { continue };
            let Ok(safe) = sanitize_entry_path(rel) else { continue };
            let tag = tag.trim();
            if tag.is_empty() {
                continue;
            }
            let abs = root.join(&safe);
            conn.execute(
                "INSERT OR IGNORE INTO tags(path, tag) VALUES(?1, ?2)",
                params![abs.to_string_lossy().to_string(), tag],
            )?;
            conn.execute(
                "INSERT OR IGNORE INTO file_tag_catalog(project, tag, created) VALUES(?1, ?2, ?3)",
                params![project, tag, now],
            )?;
            applied += 1;
        }
    }
    if let Some(favs) = meta.get("favorites").and_then(|v| v.as_array()) {
        for f in favs {
            let Some(rel) = f.get("rel").and_then(|v| v.as_str()) else { continue };
            let kind = f
                .get("kind")
                .and_then(|v| v.as_str())
                .filter(|k| *k == "file" || *k == "folder")
                .unwrap_or("file");
            let Ok(safe) = sanitize_entry_path(rel) else { continue };
            let abs = root.join(&safe).to_string_lossy().to_lowercase();
            let inserted = conn.execute(
                "INSERT OR IGNORE INTO favorites(project, path, kind, created) VALUES(?1, ?2, ?3, ?4)",
                params![project, abs, kind, now],
            )?;
            applied += inserted as u32;
        }
    }
    if let Some(specs) = meta.get("specialties").and_then(|v| v.as_array()) {
        for s in specs {
            let Some(path) = s.get("path").and_then(|v| v.as_str()) else { continue };
            let Some(tag) = s.get("tag").and_then(|v| v.as_str()) else { continue };
            let tag = tag.trim();
            if tag.is_empty() {
                continue;
            }
            let rel_folder = {
                let trimmed = path.trim().replace('\\', "/");
                if trimmed.is_empty() || trimmed == "/" {
                    String::new()
                } else {
                    match sanitize_entry_path(&trimmed) {
                        Ok(p) => p
                            .components()
                            .filter_map(|c| match c {
                                Component::Normal(s) => Some(s.to_string_lossy().to_string()),
                                _ => None,
                            })
                            .collect::<Vec<_>>()
                            .join("/"),
                        Err(_) => continue,
                    }
                }
            };
            conn.execute(
                "INSERT OR IGNORE INTO folder_tags(project, path, tag, created) VALUES(?1, ?2, ?3, ?4)",
                params![project, rel_folder, tag, now],
            )?;
            conn.execute(
                "INSERT OR IGNORE INTO folder_specialty_catalog(project, tag, created) VALUES(?1, ?2, ?3)",
                params![project, tag, now],
            )?;
            applied += 1;
        }
    }
    let mut trees_imported = 0u32;
    if let Some(trees) = meta.get("relations").and_then(|v| v.as_array()) {
        trees_imported = crate::relations::import_trees_json(conn, app_data_dir, &project, log_root, trees)?;
        applied += trees_imported;
    }
    Ok((applied, trees_imported))
}

// ---------------------------------------------------------------------------
// Zip helpers
// ---------------------------------------------------------------------------

fn zip_datetime_from_system(time: std::time::SystemTime) -> Option<zip::DateTime> {
    let dt: chrono::DateTime<chrono::Local> = time.into();
    use chrono::{Datelike, Timelike};
    zip::DateTime::from_date_and_time(
        dt.year().clamp(1980, 2107) as u16,
        dt.month() as u8,
        dt.day() as u8,
        dt.hour() as u8,
        dt.minute() as u8,
        (dt.second() / 2 * 2) as u8,
    )
    .ok()
}

fn zip_entry_modified_str(dt: Option<zip::DateTime>) -> String {
    match dt {
        Some(d) => format!(
            "{:04}-{:02}-{:02} {:02}:{:02}",
            d.year(),
            d.month(),
            d.day(),
            d.hour(),
            d.minute()
        ),
        None => String::new(),
    }
}

fn zip_entry_unix(dt: Option<zip::DateTime>) -> i64 {
    match dt {
        Some(d) => {
            let y = d.year() as i32;
            let m = d.month() as u32;
            let day = d.day() as u32;
            let naive = chrono::NaiveDate::from_ymd_opt(y, m, day)
                .and_then(|nd| nd.and_hms_opt(d.hour() as u32, d.minute() as u32, 0));
            match naive {
                Some(n) => chrono::TimeZone::from_local_datetime(&chrono::Local, &n)
                    .single()
                    .map(|dt| dt.timestamp())
                    .unwrap_or(0),
                None => 0,
            }
        }
        None => 0,
    }
}

fn local_unix_secs(meta: &std::fs::Metadata) -> i64 {
    meta.modified()
        .ok()
        .and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok())
        .map(|d| d.as_secs() as i64)
        .unwrap_or(0)
}

fn write_atomic_bytes(path: &Path, bytes: &[u8]) -> CoreResult<()> {
    crate::config::write_bytes_atomic(path, bytes)?;
    Ok(())
}

fn exports_dir(app_data_dir: &Path) -> PathBuf {
    app_data_dir.join("exports")
}

enum ZipEntryKind {
    Manifest,
    Meta { project: String },
    File { project: String, rel: String },
    Ignored,
}

fn classify_entry(safe: &Path) -> CoreResult<ZipEntryKind> {
    let parts: Vec<String> = safe
        .components()
        .filter_map(|c| match c {
            Component::Normal(s) => Some(s.to_string_lossy().to_string()),
            _ => None,
        })
        .collect();
    if parts.is_empty() {
        return Ok(ZipEntryKind::Ignored);
    }
    if parts.len() == 1 && parts[0] == MANIFEST_NAME {
        return Ok(ZipEntryKind::Manifest);
    }
    if parts[0] != "projects" || parts.len() < 3 {
        return Ok(ZipEntryKind::Ignored);
    }
    let project = parts[1].clone();
    crate::projects::validate_project_name(&project)
        .map_err(|_| CoreError::Other(format!("unsafe project name in archive: {project}")))?;
    let rest = &parts[2..];
    if rest.len() == 2 && rest[0] == META_DIR && rest[1] == META_FILE {
        return Ok(ZipEntryKind::Meta { project });
    }
    if rest.iter().any(|p| p.starts_with('.')) {
        return Ok(ZipEntryKind::Ignored);
    }
    Ok(ZipEntryKind::File {
        project,
        rel: rest.join("/"),
    })
}

// ---------------------------------------------------------------------------
// Selective Export
// ---------------------------------------------------------------------------

/// Exports the selected files + optional metadata to a ZIP inside
/// `APP_DATA_DIR/exports/`. When the app is password-locked the supplied
/// password must verify (PBKDF2) before anything is written.
#[allow(clippy::too_many_arguments)]
pub fn export_selective(
    conn: &Connection,
    log_root: &Path,
    app_data_dir: &Path,
    selection: &ExportSelection,
    options: &SyncExportOptions,
    password: Option<&str>,
    progress: Option<&(dyn Fn(SyncProgress) + Sync)>,
    cancel: Option<&AtomicBool>,
) -> CoreResult<ExportResult> {
    if crate::security::password_enabled(conn) {
        let supplied = password.unwrap_or("");
        if supplied.is_empty() {
            return Err(CoreError::Other("Password is required to export".into()));
        }
        if !crate::security::verify_password(conn, supplied) {
            return Err(CoreError::Other("Incorrect password".into()));
        }
    }
    if selection.projects.is_empty() {
        return Err(CoreError::Other("Select at least one project to export".into()));
    }

    // Validate + normalise the plan before opening the zip.
    struct PlannedProject {
        project: String,
        files: Vec<(String, String, PathBuf)>, // (abs posix zip path, rel, source path)
    }
    let mut planned: Vec<PlannedProject> = Vec::new();
    let mut total_items = 0u32;
    for sel in &selection.projects {
        let project = crate::projects::validate_project_name(&sel.project)?;
        let root = log_root.join(&project);
        if !root.is_dir() {
            return Err(CoreError::Other(format!("project folder not found: {project}")));
        }
        let mut rels: Vec<String> = sel.files.clone();
        rels.sort_by(|a, b| a.to_lowercase().cmp(&b.to_lowercase()).then_with(|| a.cmp(b)));
        rels.dedup();
        let mut files = Vec::new();
        for raw_rel in rels {
            let safe = sanitize_entry_path(&raw_rel)?;
            let rel = safe
                .components()
                .filter_map(|c| match c {
                    Component::Normal(s) => Some(s.to_string_lossy().to_string()),
                    _ => None,
                })
                .collect::<Vec<_>>()
                .join("/");
            let src = root.join(&safe);
            if !src.is_file() {
                return Err(CoreError::Other(format!(
                    "selected file no longer exists: {project}/{rel}"
                )));
            }
            files.push((format!("projects/{project}/{rel}"), rel, src));
        }
        total_items += files.len() as u32;
        if options.any() {
            total_items += 1;
        }
        planned.push(PlannedProject {
            project,
            files,
        });
    }
    if planned.is_empty() {
        return Err(CoreError::Other("Nothing selected to export".into()));
    }

    let dir = exports_dir(app_data_dir);
    std::fs::create_dir_all(&dir)?;
    let stamp = chrono::Local::now().format("%Y%m%d-%H%M%S").to_string();
    let mut final_path = dir.join(format!("rasd-sync-{stamp}.zip"));
    let mut suffix = 2;
    while final_path.exists() {
        final_path = dir.join(format!("rasd-sync-{stamp}-{suffix}.zip"));
        suffix += 1;
    }
    let stage_path = dir.join(format!(
        ".stage-{}-{:06}.zip",
        std::process::id(),
        rand::random::<u32>() % 1_000_000
    ));

    let result = (|| -> CoreResult<ExportResult> {
        let file = File::create(&stage_path)?;
        let mut zip = zip::ZipWriter::new(file);
        let zip_opts = zip::write::SimpleFileOptions::default()
            .compression_method(zip::CompressionMethod::Deflated);

        // Manifest first.
        let manifest_projects: Vec<Value> = planned
            .iter()
            .map(|p| {
                json!({
                    "project": p.project,
                    "fileCount": p.files.len(),
                    "hasMetadata": options.any(),
                })
            })
            .collect();
        let manifest = json!({
            "format": SYNC_FORMAT,
            "appVersion": APP_VERSION,
            "exportedAt": now_stamp(),
            "projects": manifest_projects,
        });
        zip.start_file(MANIFEST_NAME, zip_opts)?;
        zip.write_all(serde_json::to_string_pretty(&manifest)?.as_bytes())?;

        let mut file_count = 0u32;
        let mut bytes_written = 0u64;
        let mut done = 0u32;
        let report = |phase: &str, project: &str, current: u32, file: &str, progress: Option<&(dyn Fn(SyncProgress) + Sync)>| {
            if let Some(cb) = progress {
                let percent = if total_items == 0 {
                    100
                } else {
                    ((current as f64 / total_items as f64) * 100.0).round().min(100.0) as u32
                };
                cb(SyncProgress {
                    phase: phase.to_string(),
                    project: project.to_string(),
                    current,
                    total: total_items,
                    file: file.to_string(),
                    percent,
                });
            }
        };

        for p in &planned {
            for (zip_name, rel, src) in &p.files {
                if cancel.map(|c| c.load(Ordering::SeqCst)).unwrap_or(false) {
                    return Err(CoreError::Other("Export cancelled".into()));
                }
                let bytes = std::fs::read(src)?;
                let meta = std::fs::metadata(src).ok();
                let mut entry_opts = zip_opts;
                if let Some(m) = meta.as_ref().and_then(|m| m.modified().ok()) {
                    if let Some(dt) = zip_datetime_from_system(m) {
                        entry_opts = entry_opts.last_modified_time(dt);
                    }
                }
                zip.start_file(zip_name.clone(), entry_opts)?;
                zip.write_all(&bytes)?;
                bytes_written += bytes.len() as u64;
                file_count += 1;
                done += 1;
                report("files", &p.project, done, rel, progress);
            }
            if options.any() {
                if cancel.map(|c| c.load(Ordering::SeqCst)).unwrap_or(false) {
                    return Err(CoreError::Other("Export cancelled".into()));
                }
                let meta_value = build_project_meta(conn, log_root, &p.project, options)?;
                let meta_json = serde_json::to_string_pretty(&meta_value)?;
                zip.start_file(
                    format!("projects/{}/{META_DIR}/{META_FILE}", p.project),
                    zip_opts,
                )?;
                zip.write_all(meta_json.as_bytes())?;
                bytes_written += meta_json.len() as u64;
                done += 1;
                report("metadata", &p.project, done, META_FILE, progress);
            }
        }
        zip.finish()?;
        std::fs::rename(&stage_path, &final_path)?;
        report("done", "", total_items, "", progress);
        Ok(ExportResult {
            path: final_path.to_string_lossy().to_string(),
            file_count,
            project_count: planned.len() as u32,
            total_bytes: bytes_written,
            has_metadata: options.any(),
        })
    })();

    if result.is_err() {
        let _ = std::fs::remove_file(&stage_path);
    }
    result
}

// ---------------------------------------------------------------------------
// Smart Import — inspection
// ---------------------------------------------------------------------------

/// Inspects an export ZIP: validates every entry against Zip-Slip, parses the
/// manifest + `.rasd_meta/project_meta.json`, and computes per-file conflict
/// status against the current LOG.
pub fn inspect_import_zip(
    conn: &Connection,
    log_root: &Path,
    zip_path: &Path,
) -> CoreResult<ImportInspection> {
    let _ = conn;
    let file = File::open(zip_path)
        .map_err(|e| CoreError::Other(format!("cannot open archive: {e}")))?;
    let mut archive = zip::ZipArchive::new(file)
        .map_err(|e| CoreError::Other(format!("invalid ZIP archive: {e}")))?;

    let mut format = SYNC_FORMAT.to_string();
    let mut exported_at = String::new();
    let mut projects: Vec<ImportProjectInfo> = Vec::new();
    let mut ignored_entries = 0u32;
    let mut total_files = 0u32;
    let mut total_bytes = 0u64;

    for i in 0..archive.len() {
        let mut entry = archive
            .by_index(i)
            .map_err(|e| CoreError::Other(format!("cannot read archive entry: {e}")))?;
        let raw_name = entry.name().to_string();
        if zip_entry_is_symlink(entry.unix_mode(), entry.is_symlink()) {
            return Err(CoreError::Other(format!(
                "unsafe archive entry (symlink): {raw_name}"
            )));
        }
        // Zip-Slip guard: rejects absolute paths, drive letters and `..`.
        let safe = sanitize_entry_path(&raw_name)?;
        if entry.is_dir() || raw_name.ends_with('/') {
            continue;
        }
        let kind = classify_entry(&safe)?;
        match kind {
            ZipEntryKind::Manifest => {
                let mut text = String::new();
                let _ = entry.read_to_string(&mut text);
                if let Ok(v) = serde_json::from_str::<Value>(&text) {
                    if let Some(f) = v.get("format").and_then(|x| x.as_str()) {
                        format = f.to_string();
                    }
                    if let Some(e) = v.get("exportedAt").and_then(|x| x.as_str()) {
                        exported_at = e.to_string();
                    }
                }
            }
            ZipEntryKind::Meta { project } => {
                let mut text = String::new();
                let _ = entry.read_to_string(&mut text);
                let meta_value: Value = serde_json::from_str(&text).unwrap_or(Value::Null);
                let summary = meta_summary(&meta_value);
                let info = ensure_project_info(&mut projects, &project, log_root);
                info.has_metadata = true;
                info.meta = summary;
            }
            ZipEntryKind::File { project, rel } => {
                let size = entry.size();
                let modified_dt = entry.last_modified();
                let modified = zip_entry_modified_str(modified_dt);
                let archive_unix = zip_entry_unix(modified_dt);
                // Compare against the local file (conflict detection).
                let status = local_status(log_root, &project, &rel, archive_unix, &mut entry)?;
                let info = ensure_project_info(&mut projects, &project, log_root);
                info.file_count += 1;
                info.total_bytes += size;
                info.files.push(ImportFileInfo {
                    rel,
                    size,
                    modified,
                    status,
                });
                total_files += 1;
                total_bytes += size;
            }
            ZipEntryKind::Ignored => ignored_entries += 1,
        }
    }
    projects.sort_by_key(|a| a.project.to_lowercase());
    for p in projects.iter_mut() {
        p.files.sort_by_key(|a| a.rel.to_lowercase());
    }
    Ok(ImportInspection {
        zip_path: zip_path.to_string_lossy().to_string(),
        format,
        exported_at,
        projects,
        total_files,
        total_bytes,
        ignored_entries,
    })
}

fn meta_summary(meta: &Value) -> MetaSummary {
    let count = |key: &str| -> u32 {
        meta.get(key)
            .and_then(|v| v.as_array())
            .map(|a| a.len() as u32)
            .unwrap_or(0)
    };
    MetaSummary {
        tags: count("tags"),
        favorites: count("favorites"),
        specialties: count("specialties"),
        relations: count("relations"),
    }
}

fn ensure_project_info<'a>(
    projects: &'a mut Vec<ImportProjectInfo>,
    project: &str,
    log_root: &Path,
) -> &'a mut ImportProjectInfo {
    if let Some(pos) = projects.iter().position(|p| p.project == project) {
        return &mut projects[pos];
    }
    projects.push(ImportProjectInfo {
        project: project.to_string(),
        target_exists: log_root.join(project).is_dir(),
        file_count: 0,
        total_bytes: 0,
        has_metadata: false,
        meta: MetaSummary::default(),
        files: Vec::new(),
    });
    projects.last_mut().unwrap()
}

fn local_status<R: Read>(
    log_root: &Path,
    project: &str,
    rel: &str,
    archive_unix: i64,
    entry: &mut R,
) -> CoreResult<String> {
    let dest = log_root
        .join(project)
        .join(rel.replace('/', std::path::MAIN_SEPARATOR_STR));
    if !dest.is_file() {
        return Ok("new".to_string());
    }
    let local_meta = std::fs::metadata(&dest);
    let local_bytes = std::fs::read(&dest).unwrap_or_default();
    let mut archive_bytes = Vec::new();
    let _ = entry.read_to_end(&mut archive_bytes);
    if files_equal_bytes(&local_bytes, &archive_bytes) {
        return Ok("identical".to_string());
    }
    let local_unix = local_meta
        .map(|m| local_unix_secs(&m))
        .unwrap_or(0);
    if archive_unix > local_unix + 2 {
        Ok("newer_archive".to_string())
    } else if archive_unix > 0 && archive_unix + 2 < local_unix {
        Ok("newer_local".to_string())
    } else {
        Ok("different".to_string())
    }
}

// ---------------------------------------------------------------------------
// Smart Import — execution
// ---------------------------------------------------------------------------

fn files_equal_bytes(a: &[u8], b: &[u8]) -> bool {
    a.len() == b.len() && a == b
}

fn mode_key(mode: &str) -> CoreResult<&'static str> {
    match mode {
        "smart_merge" => Ok("smart_merge"),
        "merge" => Ok("merge"),
        "overwrite" => Ok("overwrite"),
        "into_existing" => Ok("into_existing"),
        _ => Err(CoreError::Other(format!("Unsupported import mode: {mode}"))),
    }
}

/// Imports the selected entries of an export ZIP using one of the four modes:
/// - `smart_merge`: add missing files, overwrite only when the archive copy is newer;
/// - `merge`: write every selected file, keep existing extra files;
/// - `overwrite`: replace the target project content with the archive selection;
/// - `into_existing`: merge the selection into `options.target_project`.
///
/// Progress is reported through `progress`; cancelling `cancel` aborts between
/// files and removes the partially-written staging artifacts of the current file.
#[allow(clippy::too_many_arguments)]
pub fn import_selective_zip(
    conn: &Connection,
    log_root: &Path,
    app_data_dir: &Path,
    zip_path: &Path,
    selection: &ImportSelection,
    options: &ImportOptions,
    progress: Option<&(dyn Fn(SyncProgress) + Sync)>,
    cancel: Option<&AtomicBool>,
) -> CoreResult<ImportResult> {
    let mode = mode_key(&options.mode)?;
    if selection.projects.is_empty() {
        return Err(CoreError::Other("Select at least one project to import".into()));
    }
    let into_target = if mode == "into_existing" {
        let raw = options
            .target_project
            .as_deref()
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .ok_or_else(|| CoreError::Other("Choose a target project for into_existing".into()))?;
        let target = crate::projects::validate_project_name(raw)?;
        if !log_root.join(&target).is_dir() {
            return Err(CoreError::Other(format!("Target project folder not found: {target}")));
        }
        Some(target)
    } else {
        None
    };

    let file = File::open(zip_path)
        .map_err(|e| CoreError::Other(format!("cannot open archive: {e}")))?;
    // Pass 1: validate the archive fully (Zip-Slip / project names) and compute the
    // planned work list. Nothing is written if any entry is unsafe.
    struct WorkFile {
        project: String,
        rel: String,
        idx: usize,
    }
    struct WorkMeta {
        project: String,
        idx: usize,
    }
    let mut archive = zip::ZipArchive::new(file)
        .map_err(|e| CoreError::Other(format!("invalid ZIP archive: {e}")))?;
    let sel_lookup = |project: &str| -> Option<&ImportProjectSelection> {
        selection
            .projects
            .iter()
            .find(|p| p.project == project)
            .or_else(|| selection.projects.iter().find(|p| p.project.eq_ignore_ascii_case(project)))
    };
    let mut work_files: Vec<WorkFile> = Vec::new();
    let mut work_meta: Vec<WorkMeta> = Vec::new();
    for i in 0..archive.len() {
        let entry = archive
            .by_index(i)
            .map_err(|e| CoreError::Other(format!("cannot read archive entry: {e}")))?;
        let raw_name = entry.name().to_string();
        if zip_entry_is_symlink(entry.unix_mode(), entry.is_symlink()) {
            return Err(CoreError::Other(format!(
                "unsafe archive entry (symlink): {raw_name}"
            )));
        }
        let safe = sanitize_entry_path(&raw_name)?;
        if entry.is_dir() || raw_name.ends_with('/') {
            continue;
        }
        match classify_entry(&safe)? {
            ZipEntryKind::File { project, rel } => {
                let Some(sel) = sel_lookup(&project) else { continue };
                let wanted = sel.files.iter().any(|f| f.replace('\\', "/") == rel);
                if !wanted {
                    continue;
                }
                work_files.push(WorkFile { project, rel, idx: i });
            }
            ZipEntryKind::Meta { project } => {
                let Some(sel) = sel_lookup(&project) else { continue };
                if sel.include_metadata {
                    work_meta.push(WorkMeta { project, idx: i });
                }
            }
            ZipEntryKind::Manifest | ZipEntryKind::Ignored => {}
        }
    }
    drop(archive);

    let total = (work_files.len() + work_meta.len()) as u32;
    let report = |phase: &str, project: &str, current: u32, file: &str| {
        if let Some(cb) = progress {
            let percent = if total == 0 {
                100
            } else {
                ((current as f64 / total as f64) * 100.0).round().min(100.0) as u32
            };
            cb(SyncProgress {
                phase: phase.to_string(),
                project: project.to_string(),
                current,
                total,
                file: file.to_string(),
                percent,
            });
        }
    };

    let mut result = ImportResult::default();
    let mut done = 0u32;
    let mut cleared_targets: Vec<PathBuf> = Vec::new();

    let file = File::open(zip_path)
        .map_err(|e| CoreError::Other(format!("cannot open archive: {e}")))?;
    let mut archive = zip::ZipArchive::new(file)
        .map_err(|e| CoreError::Other(format!("invalid ZIP archive: {e}")))?;

    for wf in &work_files {
        if cancel.map(|c| c.load(Ordering::SeqCst)).unwrap_or(false) {
            return Err(CoreError::Other("Import cancelled".into()));
        }
        let target_project = into_target.clone().unwrap_or_else(|| wf.project.clone());
        let target_name = crate::projects::validate_project_name(&target_project)?;
        let target_root = log_root.join(&target_name);
        let safe_rel = sanitize_entry_path(&wf.rel)?;
        // Defense in depth: every component must be Normal so join stays inside root.
        if !safe_rel.components().all(|c| matches!(c, Component::Normal(_))) {
            return Err(CoreError::Other(format!("unsafe archive path: {}", wf.rel)));
        }
        if mode == "overwrite" && !cleared_targets.contains(&target_root) {
            // Replace the project folder content. `target_name` is validated to be a
            // single safe path component under `log_root`.
            if target_root.exists() {
                std::fs::remove_dir_all(&target_root)?;
            }
            std::fs::create_dir_all(&target_root)?;
            cleared_targets.push(target_root.clone());
        } else {
            std::fs::create_dir_all(&target_root)?;
        }
        let dest = verify_within_root(&target_root, &safe_rel)?;

        let mut entry = archive
            .by_index(wf.idx)
            .map_err(|e| CoreError::Other(format!("cannot read archive entry: {e}")))?;
        let mut bytes = Vec::with_capacity(entry.size() as usize);
        entry.read_to_end(&mut bytes)?;
        let archive_unix = zip_entry_unix(entry.last_modified());
        drop(entry);

        let existed = dest.is_file();
        match mode {
            "smart_merge" => {
                if !existed {
                    write_atomic_bytes(&dest, &bytes)?;
                    result.imported += 1;
                } else {
                    let local = std::fs::read(&dest)?;
                    if files_equal_bytes(&local, &bytes) {
                        result.skipped += 1;
                    } else {
                        let local_unix = std::fs::metadata(&dest)
                            .map(|m| local_unix_secs(&m))
                            .unwrap_or(0);
                        if archive_unix > local_unix {
                            write_atomic_bytes(&dest, &bytes)?;
                            result.updated += 1;
                        } else {
                            result.skipped += 1;
                        }
                    }
                }
            }
            "merge" | "into_existing" => {
                write_atomic_bytes(&dest, &bytes)?;
                if existed {
                    result.updated += 1;
                } else {
                    result.imported += 1;
                }
            }
            "overwrite" => {
                write_atomic_bytes(&dest, &bytes)?;
                result.imported += 1;
            }
            _ => unreachable!(),
        }
        if !result.projects.contains(&target_name) {
            result.projects.push(target_name.clone());
        }
        done += 1;
        report("extract", &target_name, done, &wf.rel);
    }

    for wm in &work_meta {
        if cancel.map(|c| c.load(Ordering::SeqCst)).unwrap_or(false) {
            return Err(CoreError::Other("Import cancelled".into()));
        }
        let target_project = into_target.clone().unwrap_or_else(|| wm.project.clone());
        let target_name = crate::projects::validate_project_name(&target_project)?;
        let mut entry = archive
            .by_index(wm.idx)
            .map_err(|e| CoreError::Other(format!("cannot read archive metadata: {e}")))?;
        let mut text = String::new();
        entry.read_to_string(&mut text)?;
        drop(entry);
        if let Ok(meta_value) = serde_json::from_str::<Value>(&text) {
            let (applied, trees) = apply_project_meta(conn, app_data_dir, log_root, &target_name, &meta_value)?;
            result.metadata_applied += applied;
            result.relation_trees_imported += trees;
            if !result.projects.contains(&target_name) {
                result.projects.push(target_name.clone());
            }
        }
        done += 1;
        report("metadata", &target_name, done, META_FILE);
    }

    if mode == "overwrite" {
        // Projects selected for overwrite but with zero selected files should still
        // be cleared/recreated so the result matches the selection exactly.
        for sel in &selection.projects {
            let target_name = into_target.clone().unwrap_or_else(|| sel.project.clone());
            let target_name = crate::projects::validate_project_name(&target_name)?;
            if sel.files.is_empty() && !work_meta.iter().any(|m| m.project == sel.project) {
                let target_root = log_root.join(&target_name);
                if !cleared_targets.contains(&target_root) {
                    if target_root.exists() {
                        std::fs::remove_dir_all(&target_root)?;
                    }
                    std::fs::create_dir_all(&target_root)?;
                    cleared_targets.push(target_root);
                }
            }
        }
    }

    report("done", "", total, "");
    result.projects.sort();
    result.projects.dedup();
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;

    struct Fixture {
        _tmp: tempfile::TempDir,
        conn: Connection,
        log_root: PathBuf,
        app_data: PathBuf,
    }

    fn fixture() -> Fixture {
        let tmp = tempfile::tempdir().unwrap();
        let log_root = tmp.path().join("Log");
        let app_data = tmp.path().join("app_data");
        fs::create_dir_all(&log_root).unwrap();
        fs::create_dir_all(&app_data).unwrap();
        let conn = crate::db::init(&app_data.join("test.db")).unwrap();
        Fixture {
            _tmp: tmp,
            conn,
            log_root,
            app_data,
        }
    }

    fn write(root: &Path, rel: &str, content: &str) {
        let p = root.join(rel.replace('/', std::path::MAIN_SEPARATOR_STR));
        fs::create_dir_all(p.parent().unwrap()).unwrap();
        fs::write(p, content).unwrap();
    }

    fn zip_entries(path: &Path) -> Vec<String> {
        let file = File::open(path).unwrap();
        let mut zip = zip::ZipArchive::new(file).unwrap();
        let mut names: Vec<String> = (0..zip.len())
            .map(|i| zip.by_index(i).unwrap().name().to_string())
            .collect();
        names.sort();
        names
    }

    fn read_zip_entry(path: &Path, name: &str) -> String {
        let file = File::open(path).unwrap();
        let mut zip = zip::ZipArchive::new(file).unwrap();
        let mut entry = zip.by_name(name).unwrap();
        let mut out = String::new();
        entry.read_to_string(&mut out).unwrap();
        out
    }

    fn seed_source(fx: &Fixture) -> PathBuf {
        let src = fx.log_root.join("Palm Tower");
        write(&src, "STR-101.dwg", "cad-v1");
        write(&src, "BOQ.xlsx", "boq-v1");
        write(&src, "Sheets/Calc.pdf", "pdf-v1");
        // Tags + favorites + specialties + a relation tree.
        let dwg = src.join("STR-101.dwg");
        let boq = src.join("BOQ.xlsx");
        fx.conn
            .execute(
                "INSERT INTO tags(path, tag) VALUES(?1, 'إنشائي')",
                params![dwg.to_string_lossy()],
            )
            .unwrap();
        fx.conn
            .execute(
                "INSERT OR IGNORE INTO favorites(project, path, kind, created) VALUES('Palm Tower', ?1, 'file', '2026-01-01 10:00')",
                params![dwg.to_string_lossy().to_lowercase()],
            )
            .unwrap();
        fx.conn
            .execute(
                "INSERT INTO folder_tags(project, path, tag, created) VALUES('Palm Tower', 'Sheets', 'معماري', '2026-01-01 10:00')",
                [],
            )
            .unwrap();
        let scope = crate::file_ops::project_scope("Palm Tower", &fx.log_root).unwrap();
        let tree = crate::relations::create_tree(&fx.conn, &fx.app_data, "Palm Tower", "شجرة المحاور", "").unwrap();
        let tree = crate::relations::add_node(&fx.conn, &fx.app_data, &scope.project, &fx.log_root, &tree.tree_id, &dwg.to_string_lossy(), "").unwrap();
        let n1 = tree.nodes[0].node_id.clone();
        let tree = crate::relations::add_node(&fx.conn, &fx.app_data, &scope.project, &fx.log_root, &tree.tree_id, &boq.to_string_lossy(), "").unwrap();
        let n2 = tree.nodes.iter().find(|n| n.node_id != n1).unwrap().node_id.clone();
        crate::relations::add_edge(&fx.conn, &fx.app_data, &scope.project, &fx.log_root, &tree.tree_id, &n1, &n2, "يعتمد على", "حصر", None).unwrap();
        src
    }

    fn export_fixture(fx: &Fixture, files: &[&str]) -> PathBuf {
        seed_source(fx);
        let selection = ExportSelection {
            projects: vec![ProjectSelection {
                project: "Palm Tower".into(),
                files: files.iter().map(|s| s.to_string()).collect(),
            }],
        };
        let res = export_selective(
            &fx.conn,
            &fx.log_root,
            &fx.app_data,
            &selection,
            &SyncExportOptions::default(),
            None,
            None,
            None,
        )
        .unwrap();
        PathBuf::from(res.path)
    }

    #[test]
    fn export_tree_lists_projects_and_locks() {
        let fx = fixture();
        seed_source(&fx);
        write(&fx.log_root.join("North Coast"), "Irrigation/IRR.dwg", "cad");
        let tree = build_export_tree(&fx.conn, &fx.log_root, None).unwrap();
        assert_eq!(tree.projects.len(), 2);
        assert_eq!(tree.total_files, 4);
        assert!(!tree.locked);
        let palm = tree.projects.iter().find(|p| p.project == "Palm Tower").unwrap();
        assert_eq!(palm.file_count, 3);
        assert!(palm.files.iter().any(|f| f.rel == "Sheets/Calc.pdf"));
        assert_eq!(palm.files.iter().map(|f| f.size).sum::<u64>(), palm.total_size);

        let focused = build_export_tree(&fx.conn, &fx.log_root, Some("North Coast")).unwrap();
        assert_eq!(focused.projects.len(), 1);
        assert_eq!(focused.projects[0].project, "North Coast");
        assert!(build_export_tree(&fx.conn, &fx.log_root, Some("Nope")).is_err());
    }

    #[test]
    fn selective_export_writes_zip_with_manifest_and_metadata_outside_log() {
        let fx = fixture();
        let zip_path = export_fixture(&fx, &["STR-101.dwg", "BOQ.xlsx"]);
        assert!(zip_path.is_file());
        assert!(zip_path.starts_with(fx.app_data.join("exports")));
        let names = zip_entries(&zip_path);
        assert!(names.contains(&"rasd_sync_manifest.json".to_string()));
        assert!(names.contains(&"projects/Palm Tower/STR-101.dwg".to_string()));
        assert!(names.contains(&"projects/Palm Tower/BOQ.xlsx".to_string()));
        assert!(names.contains(&"projects/Palm Tower/.rasd_meta/project_meta.json".to_string()));
        // Unselected file excluded.
        assert!(!names.iter().any(|n| n.ends_with("Calc.pdf")));
        let manifest: Value = serde_json::from_str(&read_zip_entry(&zip_path, "rasd_sync_manifest.json")).unwrap();
        assert_eq!(manifest["format"], SYNC_FORMAT);
        assert_eq!(manifest["projects"][0]["fileCount"], 2);
        let meta: Value = serde_json::from_str(&read_zip_entry(&zip_path, "projects/Palm Tower/.rasd_meta/project_meta.json")).unwrap();
        assert_eq!(meta["tags"].as_array().unwrap().len(), 1);
        assert_eq!(meta["favorites"].as_array().unwrap().len(), 1);
        assert_eq!(meta["specialties"].as_array().unwrap().len(), 1);
        assert_eq!(meta["relations"].as_array().unwrap().len(), 1);
        let rels: Vec<&str> = meta["relations"][0]["nodes"].as_array().unwrap().iter().map(|n| n["rel_path"].as_str().unwrap()).collect();
        assert!(rels.contains(&"STR-101.dwg"));
        // LOG purity: only fixture files, no exports or .rasd_meta written there.
        assert!(!fx.log_root.join("exports").exists());
        assert!(!fx.log_root.join("Palm Tower").join(".rasd_meta").exists());

        // Inspection reports both files as new + metadata summary.
        fs::remove_dir_all(fx.log_root.join("Palm Tower")).unwrap();
        let inspection = inspect_import_zip(&fx.conn, &fx.log_root, &zip_path).unwrap();
        assert_eq!(inspection.format, SYNC_FORMAT);
        assert_eq!(inspection.projects.len(), 1);
        let p = &inspection.projects[0];
        assert_eq!(p.project, "Palm Tower");
        assert!(!p.target_exists);
        assert_eq!(p.file_count, 2);
        assert!(p.has_metadata);
        assert_eq!(p.meta.tags, 1);
        assert_eq!(p.meta.relations, 1);
        assert!(p.files.iter().all(|f| f.status == "new"));
    }

    #[test]
    fn export_requires_valid_password_when_locked() {
        let fx = fixture();
        write(&fx.log_root.join("Locked"), "a.txt", "a");
        crate::security::store_password(&fx.conn, "secret123").unwrap();
        let selection = ExportSelection {
            projects: vec![ProjectSelection {
                project: "Locked".into(),
                files: vec!["a.txt".into()],
            }],
        };
        let opts = SyncExportOptions::default();
        let err = export_selective(&fx.conn, &fx.log_root, &fx.app_data, &selection, &opts, None, None, None).unwrap_err();
        assert!(err.to_string().contains("Password"));
        let err = export_selective(&fx.conn, &fx.log_root, &fx.app_data, &selection, &opts, Some("wrong"), None, None).unwrap_err();
        assert!(err.to_string().contains("Incorrect"));
        let ok = export_selective(&fx.conn, &fx.log_root, &fx.app_data, &selection, &opts, Some("secret123"), None, None).unwrap();
        assert!(Path::new(&ok.path).is_file());
    }

    #[test]
    fn export_rejects_unsafe_selection_paths() {
        let fx = fixture();
        seed_source(&fx);
        let selection = ExportSelection {
            projects: vec![ProjectSelection {
                project: "Palm Tower".into(),
                files: vec!["../../outside.txt".into()],
            }],
        };
        let err = export_selective(&fx.conn, &fx.log_root, &fx.app_data, &selection, &SyncExportOptions::default(), None, None, None).unwrap_err();
        assert!(err.to_string().contains("zip-slip") || err.to_string().contains("unsafe"));
    }

    #[test]
    fn smart_merge_adds_new_files_and_keeps_existing_conflicts() {
        let fx = fixture();
        let zip_path = export_fixture(&fx, &["STR-101.dwg", "BOQ.xlsx"]);
        // Remove source; recreate the target with a local conflict + extra file.
        fs::remove_dir_all(fx.log_root.join("Palm Tower")).unwrap();
        let dest = fx.log_root.join("Palm Tower");
        write(&dest, "STR-101.dwg", "LOCAL CUSTOM CONTENT");
        write(&dest, "local_only.txt", "keep me");

        let inspection = inspect_import_zip(&fx.conn, &fx.log_root, &zip_path).unwrap();
        let p = &inspection.projects[0];
        let st = |rel: &str| p.files.iter().find(|f| f.rel == rel).unwrap().status.clone();
        assert!(st("BOQ.xlsx") == "new");
        // The local file was written after the archive, so archive is not newer.
        assert!(matches!(st("STR-101.dwg").as_str(), "different" | "newer_local" | "identical"));

        let selection = ImportSelection {
            projects: vec![ImportProjectSelection {
                project: "Palm Tower".into(),
                files: vec!["STR-101.dwg".into(), "BOQ.xlsx".into()],
                include_metadata: true,
            }],
        };
        let opts = ImportOptions { mode: "smart_merge".into(), target_project: None };
        // Simulate a fresh database on the importing machine for relations.
        fx.conn.execute("DELETE FROM relation_edges", []).unwrap();
        fx.conn.execute("DELETE FROM relation_nodes", []).unwrap();
        fx.conn.execute("DELETE FROM relation_trees", []).unwrap();
        let res = import_selective_zip(&fx.conn, &fx.log_root, &fx.app_data, &zip_path, &selection, &opts, None, None).unwrap();
        assert_eq!(res.imported, 1, "BOQ.xlsx added");
        assert_eq!(res.updated, 0, "local conflict kept (archive not newer)");
        assert!(res.skipped >= 1);
        assert_eq!(fs::read_to_string(dest.join("BOQ.xlsx")).unwrap(), "boq-v1");
        assert_eq!(fs::read_to_string(dest.join("STR-101.dwg")).unwrap(), "LOCAL CUSTOM CONTENT");
        assert_eq!(fs::read_to_string(dest.join("local_only.txt")).unwrap(), "keep me");
        assert!(!dest.join(".rasd_meta").exists(), "metadata is never extracted into LOG");

        // Metadata applied to SQLite with rebased absolute paths.
        assert_eq!(res.relation_trees_imported, 1);
        assert!(res.metadata_applied >= 3);
        let tags: Vec<(String, String)> = fx
            .conn
            .prepare("SELECT path, tag FROM tags")
            .unwrap()
            .query_map([], |r| Ok((r.get(0)?, r.get(1)?)))
            .unwrap()
            .flatten()
            .collect();
        assert!(tags.iter().any(|(p, t)| p.ends_with("STR-101.dwg") && t == "إنشائي"));
        let tree_count: i64 = fx.conn.query_row("SELECT COUNT(*) FROM relation_trees", [], |r| r.get(0)).unwrap();
        assert_eq!(tree_count, 1, "tree imported once");
        let edge_note: String = fx.conn.query_row("SELECT note FROM relation_edges LIMIT 1", [], |r| r.get(0)).unwrap();
        assert_eq!(edge_note, "حصر");
    }

    #[test]
    fn merge_mode_overwrites_selected_and_keeps_extras() {
        let fx = fixture();
        let zip_path = export_fixture(&fx, &["STR-101.dwg", "BOQ.xlsx"]);
        let dest = fx.log_root.join("Palm Tower");
        write(&dest, "STR-101.dwg", "OLD LOCAL");
        write(&dest, "extra.txt", "keep");

        let selection = ImportSelection {
            projects: vec![ImportProjectSelection {
                project: "Palm Tower".into(),
                files: vec!["STR-101.dwg".into()],
                include_metadata: false,
            }],
        };
        let opts = ImportOptions { mode: "merge".into(), target_project: None };
        let res = import_selective_zip(&fx.conn, &fx.log_root, &fx.app_data, &zip_path, &selection, &opts, None, None).unwrap();
        assert_eq!(res.updated, 1);
        assert_eq!(fs::read_to_string(dest.join("STR-101.dwg")).unwrap(), "cad-v1");
        assert_eq!(fs::read_to_string(dest.join("extra.txt")).unwrap(), "keep");
        assert_eq!(fs::read_to_string(dest.join("BOQ.xlsx")).unwrap(), "boq-v1");
        assert_eq!(fs::read_to_string(dest.join("Sheets/Calc.pdf")).unwrap(), "pdf-v1");
    }

    #[test]
    fn overwrite_mode_replaces_target_project_content() {
        let fx = fixture();
        let zip_path = export_fixture(&fx, &["STR-101.dwg"]);
        let dest = fx.log_root.join("Palm Tower");
        write(&dest, "obsolete.txt", "should vanish");
        write(&dest, "Sheets/Old.pdf", "old");
        write(&dest, "STR-101.dwg", "OLD");

        let selection = ImportSelection {
            projects: vec![ImportProjectSelection {
                project: "Palm Tower".into(),
                files: vec!["STR-101.dwg".into()],
                include_metadata: false,
            }],
        };
        let opts = ImportOptions { mode: "overwrite".into(), target_project: None };
        let res = import_selective_zip(&fx.conn, &fx.log_root, &fx.app_data, &zip_path, &selection, &opts, None, None).unwrap();
        assert_eq!(res.imported, 1);
        assert_eq!(fs::read_to_string(dest.join("STR-101.dwg")).unwrap(), "cad-v1");
        assert!(!dest.join("obsolete.txt").exists());
        assert!(!dest.join("Sheets/Old.pdf").exists());
        assert!(!dest.join("BOQ.xlsx").exists(), "only selected files were extracted");
        assert!(!dest.join(".rasd_meta").exists());
    }

    #[test]
    fn into_existing_mode_merges_into_chosen_project() {
        let fx = fixture();
        let zip_path = export_fixture(&fx, &["STR-101.dwg", "BOQ.xlsx"]);
        // Fresh archive source removal is not needed; create target "Archive".
        let dest = fx.log_root.join("Archive");
        write(&dest, "existing.txt", "stay");
        let selection = ImportSelection {
            projects: vec![ImportProjectSelection {
                project: "Palm Tower".into(),
                files: vec!["STR-101.dwg".into(), "BOQ.xlsx".into()],
                include_metadata: true,
            }],
        };
        let opts = ImportOptions {
            mode: "into_existing".into(),
            target_project: Some("Archive".into()),
        };
        let res = import_selective_zip(&fx.conn, &fx.log_root, &fx.app_data, &zip_path, &selection, &opts, None, None).unwrap();
        assert_eq!(res.projects, vec!["Archive".to_string()]);
        assert_eq!(res.imported, 2);
        assert_eq!(fs::read_to_string(dest.join("STR-101.dwg")).unwrap(), "cad-v1");
        assert_eq!(fs::read_to_string(dest.join("existing.txt")).unwrap(), "stay");
        // Metadata is rebased to the target project root.
        let tag_path: String = fx
            .conn
            .query_row(
                "SELECT path FROM tags WHERE tag='إنشائي' AND lower(path) LIKE '%archive%'",
                [],
                |r| r.get(0),
            )
            .unwrap();
        assert!(tag_path.ends_with("Archive\\STR-101.dwg") || tag_path.ends_with("Archive/STR-101.dwg"), "{tag_path}");
        let tree_project: String = fx
            .conn
            .query_row(
                "SELECT project FROM relation_trees WHERE project='Archive' AND name LIKE 'شجرة المحاور%' LIMIT 1",
                [],
                |r| r.get(0),
            )
            .unwrap();
        assert_eq!(tree_project, "Archive");
        let fav_path: String = fx.conn.query_row("SELECT path FROM favorites WHERE project='Archive'", [], |r| r.get(0)).unwrap();
        assert!(fav_path.contains("archive"));

        // into_existing without target project is rejected.
        let bad = ImportOptions { mode: "into_existing".into(), target_project: None };
        assert!(import_selective_zip(&fx.conn, &fx.log_root, &fx.app_data, &zip_path, &selection, &bad, None, None).is_err());
    }

    #[test]
    fn zip_slip_entries_are_rejected_on_inspect_and_import() {
        let fx = fixture();
        let bad_zip = fx.app_data.join("evil.zip");
        {
            let file = File::create(&bad_zip).unwrap();
            let mut zip = zip::ZipWriter::new(file);
            let opts = zip::write::SimpleFileOptions::default();
            zip.start_file("../../evil.txt", opts).unwrap();
            zip.write_all(b"pwned").unwrap();
            zip.start_file("projects/Victim/ok.txt", opts).unwrap();
            zip.write_all(b"ok").unwrap();
            zip.finish().unwrap();
        }
        let err = inspect_import_zip(&fx.conn, &fx.log_root, &bad_zip).unwrap_err();
        assert!(err.to_string().contains("zip-slip"), "{err}");

        let selection = ImportSelection {
            projects: vec![ImportProjectSelection {
                project: "Victim".into(),
                files: vec!["ok.txt".into()],
                include_metadata: false,
            }],
        };
        let opts = ImportOptions { mode: "smart_merge".into(), target_project: None };
        let err = import_selective_zip(&fx.conn, &fx.log_root, &fx.app_data, &bad_zip, &selection, &opts, None, None).unwrap_err();
        assert!(err.to_string().contains("zip-slip") || err.to_string().contains("unsafe"), "{err}");
        assert!(!fx._tmp.path().join("evil.txt").exists());
        assert!(!fx.log_root.join("Victim").exists(), "nothing extracted when archive is unsafe");
        assert!(!fx._tmp.path().join("projects").exists());
    }

    #[test]
    fn import_can_be_cancelled_and_reports_progress() {
        let fx = fixture();
        let zip_path = export_fixture(&fx, &["STR-101.dwg", "BOQ.xlsx", "Sheets/Calc.pdf"]);
        fs::remove_dir_all(fx.log_root.join("Palm Tower")).unwrap();
        let selection = ImportSelection {
            projects: vec![ImportProjectSelection {
                project: "Palm Tower".into(),
                files: vec!["STR-101.dwg".into(), "BOQ.xlsx".into(), "Sheets/Calc.pdf".into()],
                include_metadata: false,
            }],
        };
        let cancel = AtomicBool::new(true);
        let opts = ImportOptions { mode: "merge".into(), target_project: None };
        let err = import_selective_zip(&fx.conn, &fx.log_root, &fx.app_data, &zip_path, &selection, &opts, None, Some(&cancel)).unwrap_err();
        assert!(err.to_string().contains("cancelled"));

        let cancel = AtomicBool::new(false);
        let seen = std::sync::Mutex::new(Vec::<String>::new());
        let cb = |p: SyncProgress| seen.lock().unwrap().push(format!("{}:{}", p.phase, p.percent));
        let res = import_selective_zip(&fx.conn, &fx.log_root, &fx.app_data, &zip_path, &selection, &opts, Some(&cb), Some(&cancel)).unwrap();
        assert_eq!(res.imported, 3);
        let phases = seen.lock().unwrap().clone();
        assert!(phases.iter().any(|s| s.starts_with("extract:")));
        assert!(phases.iter().any(|s| s == "done:100"));
    }

    #[test]
    fn zip_slip_drive_unc_absolute_and_symlink_entries_rejected() {
        let fx = fixture();
        for (idx, bad_name) in [
            "/etc/passwd",
            "C:\\Windows\\evil.dll",
            "\\\\server\\share\\evil.txt",
        ]
        .iter()
        .enumerate()
        {
            let zip_path = fx.app_data.join(format!("bad_{idx}.zip"));
            {
                let file = File::create(&zip_path).unwrap();
                let mut zip = zip::ZipWriter::new(file);
                let opts = zip::write::SimpleFileOptions::default();
                zip.start_file(*bad_name, opts).unwrap();
                zip.write_all(b"x").unwrap();
                zip.finish().unwrap();
            }
            assert!(
                inspect_import_zip(&fx.conn, &fx.log_root, &zip_path).is_err(),
                "expected inspect rejection for {bad_name}"
            );
        }

        // Symlink entry inside a sync archive must also be rejected.
        let sym_zip = fx.app_data.join("bad_symlink.zip");
        {
            let file = File::create(&sym_zip).unwrap();
            let mut zip = zip::ZipWriter::new(file);
            let sym_opts = zip::write::SimpleFileOptions::default();
            zip.add_symlink("projects/Victim/link.txt", "../../outside", sym_opts).unwrap();
            zip.finish().unwrap();
        }
        let err = inspect_import_zip(&fx.conn, &fx.log_root, &sym_zip).unwrap_err();
        assert!(err.to_string().contains("symlink"), "{err}");
    }
}
