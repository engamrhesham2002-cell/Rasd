//! 4-Tier Nested Spatial Log Map engine (Districts -> Sectors -> Blocks ->
//! Sub-Blocks -> File Buildings).
//!
//! Pure, deterministic, OS-agnostic layout over the real LOG tree:
//! - **Global scope**: every project folder in `LOG` is a City District.
//! - **Project scope**: the active project is one District; its top-level
//!   folders are Sectors, second-level folders Blocks, third-level folders
//!   Sub-Blocks, and individual files are color-coded File Buildings.
//!
//! Layout JSON is cached under `APP_DATA_DIR/.preview_cache/log_map/` and is
//! NEVER written inside the user's `LOG` folder.

use crate::{CoreError, CoreResult};
use rusqlite::{Connection, OpenFlags};
use serde::{Deserialize, Serialize};
use std::collections::{HashMap, HashSet};
use std::path::{Path, PathBuf};
use walkdir::WalkDir;

pub const MAP_VERSION: u32 = 1;
pub const WORLD_W: f64 = 5200.0;
pub const WORLD_H: f64 = 3600.0;
pub const ROOT_BUCKET: &str = "Root";
pub const FILES_BUCKET: &str = "Files";

/// District accent palette (deterministic by district index).
pub const DISTRICT_COLORS: [&str; 6] = [
    "#06B6D4", "#10B981", "#F59E0B", "#A78BFA", "#F472B6", "#38BDF8",
];

/// File-building colour coding (v0.46.5 palette).
pub const COLOR_CAD: &str = "#06B6D4";
pub const COLOR_EXCEL: &str = "#10B981";
pub const COLOR_PDF: &str = "#F59E0B";
pub const COLOR_WORD: &str = "#38BDF8";
pub const COLOR_IMAGE: &str = "#A78BFA";
pub const COLOR_OTHER: &str = "#94A3B8";

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct MapDistrict {
    pub id: String,
    pub name: String,
    /// Project folder name this district represents (used for scope filtering/labels).
    pub project: String,
    pub x: f64,
    pub y: f64,
    pub w: f64,
    pub h: f64,
    pub color: String,
    pub sector_count: u32,
    pub block_count: u32,
    pub sub_block_count: u32,
    pub file_count: u32,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct MapSector {
    pub id: String,
    pub district_id: String,
    pub project: String,
    pub name: String,
    pub x: f64,
    pub y: f64,
    pub w: f64,
    pub h: f64,
    pub color: String,
    pub file_count: u32,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct MapBlock {
    pub id: String,
    pub district_id: String,
    pub sector_id: String,
    pub project: String,
    pub name: String,
    pub x: f64,
    pub y: f64,
    pub w: f64,
    pub h: f64,
    pub file_count: u32,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct MapSubBlock {
    pub id: String,
    pub district_id: String,
    pub sector_id: String,
    pub block_id: String,
    pub project: String,
    pub name: String,
    pub x: f64,
    pub y: f64,
    pub w: f64,
    pub h: f64,
    pub file_count: u32,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct MapBuilding {
    pub id: String,
    pub name: String,
    pub ext: String,
    /// Short badge: CAD | Excel | PDF | Word | Image | Other
    pub kind: String,
    pub color: String,
    pub fill: String,
    pub project: String,
    pub district_id: String,
    pub district_name: String,
    pub sector_id: String,
    pub sector_name: String,
    pub block_id: String,
    pub block_name: String,
    pub sub_block_id: String,
    pub sub_block_name: String,
    /// Absolute path on disk.
    pub path: String,
    /// POSIX path relative to the project root.
    pub rel_path: String,
    pub size: u64,
    /// Modification timestamp `YYYY-MM-DD HH:MM`.
    pub modified: String,
    pub x: f64,
    pub y: f64,
    pub w: f64,
    pub h: f64,
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq, Default)]
#[serde(rename_all = "camelCase")]
pub struct MapCounts {
    pub districts: u32,
    pub sectors: u32,
    pub blocks: u32,
    pub sub_blocks: u32,
    pub files: u32,
}

/// Complete cached layout for one scope.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct MapLayout {
    pub version: u32,
    /// `global` | `project`
    pub scope: String,
    pub project: Option<String>,
    pub world_w: f64,
    pub world_h: f64,
    pub districts: Vec<MapDistrict>,
    pub sectors: Vec<MapSector>,
    pub blocks: Vec<MapBlock>,
    pub sub_blocks: Vec<MapSubBlock>,
    pub buildings: Vec<MapBuilding>,
    pub counts: MapCounts,
    pub generated_at: String,
    /// Lightweight content signature used to reuse the disk cache in O(1) when unchanged.
    #[serde(default)]
    pub signature: String,
}

fn building_style_for_ext(
    ext: &str,
) -> (&'static str, &'static str, &'static str, &'static str) {
    match ext {
        "dwg" | "dxf" | "dgn" => ("CAD", "CAD", COLOR_CAD, "#003640"),
        "xlsx" | "xls" | "xlsm" | "xlsb" | "csv" | "ods" => ("Excel", "Excel", COLOR_EXCEL, "#003824"),
        "pdf" => ("PDF", "PDF", COLOR_PDF, "#2B2004"),
        "doc" | "docx" | "rtf" | "odt" => ("Word", "Word", COLOR_WORD, "#062B3B"),
        "png" | "jpg" | "jpeg" | "gif" | "bmp" | "webp" | "tif" | "tiff" | "svg" => {
            ("Image", "Image", COLOR_IMAGE, "#221A3D")
        }
        _ => ("Other", "Other", COLOR_OTHER, "#1A2230"),
    }
}

/// Colour coding for a file kind based on its extension.
/// Returns (badge, kind, color, fill).
pub fn building_style(file_name: &str) -> (&'static str, &'static str, &'static str, &'static str) {
    let ext = ext_of(file_name);
    building_style_for_ext(&ext)
}

#[inline]
fn fnv1a_u64(input: &str) -> u64 {
    let mut hash: u64 = 0xcbf2_9ce4_8422_2325;
    for &b in input.as_bytes() {
        hash ^= b as u64;
        hash = hash.wrapping_mul(0x0000_0100_0000_01b3);
    }
    hash
}

#[inline]
fn fnv1a_pair_u64(a: &str, b: &str) -> u64 {
    let mut hash: u64 = 0xcbf2_9ce4_8422_2325;
    for &byte in a.as_bytes() {
        hash ^= byte as u64;
        hash = hash.wrapping_mul(0x0000_0100_0000_01b3);
    }
    hash ^= b'|' as u64;
    hash = hash.wrapping_mul(0x0000_0100_0000_01b3);
    for &byte in b.as_bytes() {
        hash ^= byte as u64;
        hash = hash.wrapping_mul(0x0000_0100_0000_01b3);
    }
    hash
}

fn fnv1a_hex(input: &str) -> String {
    format!("{:016x}", fnv1a_u64(input))
}

#[inline]
fn format_id12(prefix: &str, a: &str, b: &str) -> String {
    let h = fnv1a_pair_u64(a, b);
    // Top 48 bits = first 12 lowercase hex chars of the 16-char hex digest.
    format!("{prefix}_{:012x}", h >> 16)
}

#[inline]
fn format_id16(prefix: &str, a: &str, b: &str) -> String {
    let h = fnv1a_pair_u64(a, b);
    format!("{prefix}_{h:016x}")
}

fn ext_of(name: &str) -> String {
    name.rsplit('.')
        .next()
        .filter(|e| !e.eq_ignore_ascii_case(name))
        .unwrap_or("")
        .to_ascii_lowercase()
}

/// Zero-allocation case-insensitive comparison matching `(a.to_lowercase(), a)`
/// for ASCII paths (99%+ of paths) with exact Unicode fallback for non-ASCII.
fn cmp_rel_ci(a: &str, b: &str) -> std::cmp::Ordering {
    if a.is_ascii() && b.is_ascii() {
        for (&ab, &bb) in a.as_bytes().iter().zip(b.as_bytes().iter()) {
            let ord = ab.to_ascii_lowercase().cmp(&bb.to_ascii_lowercase());
            if ord != std::cmp::Ordering::Equal {
                return ord;
            }
        }
        a.len().cmp(&b.len()).then_with(|| a.cmp(b))
    } else {
        a.to_lowercase()
            .cmp(&b.to_lowercase())
            .then_with(|| a.cmp(b))
    }
}

/// Sanitises the cache key for a project name.
pub fn cache_file_name(scope: &str, project: Option<&str>) -> String {
    if scope == "global" {
        return "global.json".to_string();
    }
    let key = project.unwrap_or("project").to_lowercase();
    format!("project_{}.json", fnv1a_hex(&key))
}

/// Cache directory under `APP_DATA_DIR/.preview_cache/log_map/`.
pub fn map_cache_dir(app_data_dir: &Path) -> PathBuf {
    app_data_dir.join(".preview_cache").join("log_map")
}

#[derive(Debug, Clone, Default)]
struct FileEntry {
    rel: String,
    abs: String,
    name: String,
    size: u64,
    modified: String,
}

fn is_ignored_name(name: &str) -> bool {
    // `.rasd_meta`, `.tasks`, `.git` and other hidden internals are never mapped.
    name.starts_with('.')
}

fn format_mtime_cached(unix_secs: i64, cache: &mut HashMap<i64, String>) -> String {
    if unix_secs <= 0 {
        return String::new();
    }
    let minute_bucket = unix_secs / 60;
    if let Some(s) = cache.get(&minute_bucket) {
        return s.clone();
    }
    let formatted = crate::db::stamp_from_unix(minute_bucket * 60);
    cache.insert(minute_bucket, formatted.clone());
    formatted
}

fn scan_project_files(project_dir: &Path, ts_cache: &mut HashMap<i64, String>) -> Vec<FileEntry> {
    let mut out: Vec<FileEntry> = Vec::new();
    if !project_dir.is_dir() {
        return out;
    }
    let walker = WalkDir::new(project_dir)
        .min_depth(1)
        .follow_links(false)
        .into_iter()
        .filter_entry(|e| {
            let name = e.file_name().to_string_lossy();
            !is_ignored_name(&name)
        });
    for entry in walker.flatten() {
        if !entry.file_type().is_file() {
            continue;
        }
        let path = entry.path();
        let Ok(rel_path) = path.strip_prefix(project_dir) else {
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
        let meta = entry.metadata().ok();
        let size = meta.as_ref().map(|m| m.len()).unwrap_or(0);
        let modified = meta
            .as_ref()
            .and_then(|m| m.modified().ok())
            .and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok())
            .map(|d| format_mtime_cached(d.as_secs() as i64, ts_cache))
            .unwrap_or_default();
        let name = path
            .file_name()
            .map(|n| n.to_string_lossy().to_string())
            .unwrap_or_default();
        out.push(FileEntry {
            rel,
            abs: path.to_string_lossy().into_owned(),
            name,
            size,
            modified,
        });
    }
    out.sort_by(|a, b| cmp_rel_ci(&a.rel, &b.rel));
    out
}

fn open_readonly_index(app_data_dir: &Path) -> Option<Connection> {
    let db_path = app_data_dir.join(crate::config::DB_FILENAME);
    if !db_path.is_file() {
        return None;
    }
    let flags = OpenFlags::SQLITE_OPEN_READ_ONLY | OpenFlags::SQLITE_OPEN_NO_MUTEX;
    let conn = Connection::open_with_flags(&db_path, flags).ok()?;
    let _ = conn.busy_timeout(std::time::Duration::from_millis(2_000));
    Some(conn)
}

fn indexed_projects_set(conn: &Connection) -> HashSet<String> {
    let mut set = HashSet::new();
    let Ok(mut stmt) = conn.prepare(
        "SELECT project FROM project_scan_state WHERE initial_scan_done = 1",
    ) else {
        return set;
    };
    if let Ok(rows) = stmt.query_map([], |r| r.get::<_, String>(0)) {
        for p in rows.flatten() {
            set.insert(p.to_lowercase());
        }
    }
    set
}

fn db_signature_for_projects(
    conn: &Connection,
    scope: &str,
    project_names: &[String],
) -> Option<String> {
    let mut stmt = conn
        .prepare(
            "SELECT project, COUNT(*), COALESCE(SUM(size), 0), COALESCE(MAX(mtime), 0), \
             COALESCE(MAX(indexed), '') FROM files GROUP BY project",
        )
        .ok()?;
    let mut stats: HashMap<String, (i64, i64, i64, String)> = HashMap::new();
    let rows = stmt
        .query_map([], |r| {
            Ok((
                r.get::<_, String>(0)?,
                r.get::<_, i64>(1)?,
                r.get::<_, i64>(2)?,
                r.get::<_, f64>(3).unwrap_or(0.0) as i64,
                r.get::<_, String>(4).unwrap_or_default(),
            ))
        })
        .ok()?;
    for row in rows.flatten() {
        stats.insert(row.0.to_lowercase(), (row.1, row.2, row.3, row.4));
    }
    let mut sig_input = format!("v{MAP_VERSION}|{scope}");
    for name in project_names {
        let key = name.to_lowercase();
        let (cnt, sum_sz, max_mt, max_idx) = stats
            .get(&key)
            .cloned()
            .unwrap_or((0, 0, 0, String::new()));
        sig_input.push('|');
        sig_input.push_str(name);
        sig_input.push(':');
        sig_input.push_str(&cnt.to_string());
        sig_input.push(':');
        sig_input.push_str(&sum_sz.to_string());
        sig_input.push(':');
        sig_input.push_str(&max_mt.to_string());
        sig_input.push(':');
        sig_input.push_str(&max_idx);
    }
    Some(fnv1a_hex(&sig_input))
}

fn load_files_from_db(
    conn: &Connection,
    wanted_projects: &HashMap<String, usize>,
    project_count: usize,
    ts_cache: &mut HashMap<i64, String>,
) -> Vec<Vec<FileEntry>> {
    let mut by_project: Vec<Vec<FileEntry>> = (0..project_count).map(|_| Vec::new()).collect();
    if wanted_projects.is_empty() {
        return by_project;
    }
    let sql = if wanted_projects.len() == 1 {
        "SELECT project, path, rel, name, COALESCE(size, 0), COALESCE(mtime, 0) \
         FROM files WHERE lower(project) = ?1"
    } else {
        "SELECT project, path, rel, name, COALESCE(size, 0), COALESCE(mtime, 0) FROM files"
    };
    let Ok(mut stmt) = conn.prepare(sql) else {
        return by_project;
    };

    let mut last_proj_raw = String::new();
    let mut last_proj_idx: Option<usize> = None;

    let mut process_rows = |mut rows: rusqlite::Rows<'_>| {
        while let Ok(Some(r)) = rows.next() {
            let Some(proj_ref) = r.get_ref(0).ok().and_then(|v| v.as_str().ok()) else {
                continue;
            };
            let proj_idx = if !last_proj_raw.is_empty() && proj_ref == last_proj_raw {
                last_proj_idx
            } else {
                last_proj_raw.clear();
                last_proj_raw.push_str(proj_ref);
                let found = wanted_projects.get(&proj_ref.to_lowercase()).copied();
                last_proj_idx = found;
                found
            };
            let Some(pidx) = proj_idx else {
                continue;
            };
            let Some(rel_ref) = r.get_ref(2).ok().and_then(|v| v.as_str().ok()) else {
                continue;
            };
            let rel_norm = if rel_ref.contains('\\') {
                rel_ref.replace('\\', "/")
            } else {
                rel_ref.to_string()
            };
            if rel_norm.is_empty() || rel_norm.split('/').any(is_ignored_name) {
                continue;
            }
            let Ok(path) = r.get::<_, String>(1) else {
                continue;
            };
            let name = r.get::<_, String>(3).unwrap_or_default();
            let size = r.get::<_, i64>(4).unwrap_or(0);
            let mtime = r.get::<_, f64>(5).unwrap_or(0.0);
            let modified = format_mtime_cached(mtime as i64, ts_cache);
            let entry_name = if name.is_empty() {
                rel_norm
                    .rsplit('/')
                    .next()
                    .unwrap_or(&rel_norm)
                    .to_string()
            } else {
                name
            };
            by_project[pidx].push(FileEntry {
                rel: rel_norm,
                abs: path,
                name: entry_name,
                size: size.max(0) as u64,
                modified,
            });
        }
    };

    if wanted_projects.len() == 1 {
        let only = wanted_projects.keys().next().cloned().unwrap_or_default();
        if let Ok(rows) = stmt.query(rusqlite::params![only]) {
            process_rows(rows);
        }
    } else if let Ok(rows) = stmt.query([]) {
        process_rows(rows);
    }

    for list in &mut by_project {
        list.sort_by(|a, b| cmp_rel_ci(&a.rel, &b.rel));
    }
    by_project
}

/// Grid dimensions `(cols, rows)` for `n` items within `max_cols`.
fn grid(n: usize, max_cols: usize) -> (usize, usize) {
    if n == 0 {
        return (1, 1);
    }
    let cols = ((n as f64).sqrt().ceil() as usize).clamp(1, max_cols.max(1)).min(n);
    let rows = n.div_ceil(cols);
    (cols, rows)
}

struct DistrictSpec {
    project: String,
    files: Vec<FileEntry>,
}

/// Extracts `(sector, block, sub_block)` folder names from a slash-separated relative path
/// in a single zero-allocation pass.
#[inline]
fn rel_tiers(rel: &str) -> (&str, &str, &str) {
    let mut dirs = [ROOT_BUCKET, FILES_BUCKET, FILES_BUCKET];
    let mut dir_count = 0usize;
    let mut prev: Option<&str> = None;
    for part in rel.split('/').filter(|p| !p.is_empty()) {
        if let Some(d) = prev {
            if dir_count < 3 {
                dirs[dir_count] = d;
                dir_count += 1;
            } else {
                break;
            }
        }
        prev = Some(part);
    }
    (dirs[0], dirs[1], dirs[2])
}

/// Builds the deterministic 4-tier layout for the requested scope.
///
/// Automatically leverages the indexed SQLite WAL database in `APP_DATA_DIR/.office_index.db`
/// (read-only, zero write-lock contention) and signature-validated disk caching under
/// `APP_DATA_DIR/.preview_cache/log_map/`, falling back to a direct filesystem walk for
/// unindexed projects.
///
/// `scope` must be `"global"` or `"project"`; `project` is required for
/// project scope.
pub fn build_log_map(
    log_root: &Path,
    app_data_dir: &Path,
    scope: &str,
    project: Option<&str>,
) -> CoreResult<MapLayout> {
    let ro_conn = open_readonly_index(app_data_dir);
    build_log_map_with_db(ro_conn.as_ref(), log_root, app_data_dir, scope, project)
}

/// Builds the 4-tier Spatial Log Map using an optional caller-supplied SQLite connection.
///
/// Reads indexed projects directly from SQLite `files` in a single query and performs
/// strictly O(N) nested layout packing, completing 10,000+ files well under 500 ms.
pub fn build_log_map_with_db(
    conn: Option<&Connection>,
    log_root: &Path,
    app_data_dir: &Path,
    scope: &str,
    project: Option<&str>,
) -> CoreResult<MapLayout> {
    let (is_global, project_label, project_names): (bool, Option<String>, Vec<String>) = match scope
    {
        "global" => {
            let mut names: Vec<String> = Vec::new();
            if let Ok(entries) = std::fs::read_dir(log_root) {
                for entry in entries.flatten() {
                    let path = entry.path();
                    if !path.is_dir() {
                        continue;
                    }
                    let name = entry.file_name().to_string_lossy().to_string();
                    if name.trim().is_empty() || is_ignored_name(&name) {
                        continue;
                    }
                    names.push(name);
                }
            }
            names.sort_by_cached_key(|a| (a.to_lowercase(), a.clone()));
            (true, None, names)
        }
        "project" => {
            let raw = project.ok_or_else(|| CoreError::Other("Project name is required".into()))?;
            let name = crate::projects::validate_project_name(raw)?;
            let dir = log_root.join(&name);
            if !dir.is_dir() {
                return Err(CoreError::Other(format!("project folder not found: {name}")));
            }
            (false, Some(name.clone()), vec![name])
        }
        other => {
            return Err(CoreError::Other(format!(
                "Unsupported map scope: {other}"
            )))
        }
    };

    // Fast path: if every requested project is already indexed in SQLite, check
    // the cheap aggregate signature against our persistent disk cache first.
    let indexed_set = conn.map(indexed_projects_set).unwrap_or_default();
    let all_indexed = !project_names.is_empty()
        && project_names
            .iter()
            .all(|n| indexed_set.contains(&n.to_lowercase()));
    let db_sig = if all_indexed {
        conn.and_then(|c| db_signature_for_projects(c, scope, &project_names))
    } else {
        None
    };

    if let Some(ref sig) = db_sig {
        if let Some(cached) = read_cached_log_map(app_data_dir, scope, project) {
            if !cached.signature.is_empty() && cached.signature == *sig {
                return Ok(cached);
            }
        }
    }

    let mut ts_cache: HashMap<i64, String> = HashMap::new();
    let wanted_from_db: HashMap<String, usize> = project_names
        .iter()
        .enumerate()
        .filter_map(|(idx, n)| {
            let k = n.to_lowercase();
            indexed_set.contains(&k).then_some((k, idx))
        })
        .collect();
    let mut db_files = match conn {
        Some(c) if !wanted_from_db.is_empty() => {
            load_files_from_db(c, &wanted_from_db, project_names.len(), &mut ts_cache)
        }
        _ => (0..project_names.len()).map(|_| Vec::new()).collect(),
    };

    let mut specs: Vec<DistrictSpec> = project_names
        .into_iter()
        .enumerate()
        .map(|(idx, name)| {
            let key = name.to_lowercase();
            let files = if indexed_set.contains(&key) {
                std::mem::take(&mut db_files[idx])
            } else {
                scan_project_files(&log_root.join(&name), &mut ts_cache)
            };
            DistrictSpec {
                project: name,
                files,
            }
        })
        .collect();

    let total_files_hint: usize = specs.iter().map(|s| s.files.len()).sum();
    let mut layout = MapLayout {
        version: MAP_VERSION,
        scope: scope.to_string(),
        project: project_label,
        world_w: WORLD_W,
        world_h: WORLD_H,
        districts: Vec::with_capacity(specs.len()),
        sectors: Vec::new(),
        blocks: Vec::new(),
        sub_blocks: Vec::new(),
        buildings: Vec::with_capacity(total_files_hint),
        counts: MapCounts::default(),
        generated_at: crate::db::now_stamp(),
        signature: db_sig.unwrap_or_default(),
    };

    let n_districts = specs.len();
    // District grid placement.
    let d_margin = 140.0;
    let d_gap = 120.0;
    let (d_cols, d_rows) = if is_global {
        let cols = if n_districts <= 1 {
            1
        } else if n_districts <= 4 {
            2
        } else {
            3
        };
        (cols, n_districts.max(1).div_ceil(cols))
    } else {
        (1, 1)
    };

    let district_rect = |idx: usize| -> (f64, f64, f64, f64) {
        if !is_global {
            // Focused single-project world centered around the default project camera.
            return (1700.0, 1180.0, 1800.0, 1400.0);
        }
        let cell_w = (WORLD_W - 2.0 * d_margin - (d_cols as f64 - 1.0) * d_gap) / d_cols as f64;
        let cell_h = (WORLD_H - 2.0 * d_margin - (d_rows as f64 - 1.0) * d_gap) / d_rows as f64;
        let col = idx % d_cols;
        let row = idx / d_cols;
        (
            d_margin + col as f64 * (cell_w + d_gap),
            d_margin + row as f64 * (cell_h + d_gap),
            cell_w,
            cell_h,
        )
    };

    struct SubBlockNode {
        name: String,
        files: Vec<usize>,
    }
    struct BlockNode {
        name: String,
        file_count: u32,
        sub_blocks: Vec<SubBlockNode>,
        sub_map: HashMap<String, usize>,
    }
    struct SectorNode {
        name: String,
        file_count: u32,
        blocks: Vec<BlockNode>,
        block_map: HashMap<String, usize>,
    }

    for (d_idx, spec) in specs.iter_mut().enumerate() {
        let (dx, dy, dw, dh) = district_rect(d_idx);
        let d_color = DISTRICT_COLORS[d_idx % DISTRICT_COLORS.len()].to_string();
        let district_id = format_id12("d", scope, &spec.project);
        let d_pad = 28.0;
        let d_top = 52.0;
        let s_gap = 20.0;

        // Strictly O(N) 3-tier hierarchy indexing preserving deterministic first-appearance order.
        let mut sectors_tree: Vec<SectorNode> = Vec::new();
        let mut sector_map: HashMap<String, usize> = HashMap::new();
        for (f_idx, f) in spec.files.iter().enumerate() {
            let (sec_name, blk_name, sub_name) = rel_tiers(&f.rel);

            let si = match sector_map.get(sec_name) {
                Some(&i) => i,
                None => {
                    let i = sectors_tree.len();
                    let owned = sec_name.to_string();
                    sector_map.insert(owned.clone(), i);
                    sectors_tree.push(SectorNode {
                        name: owned,
                        file_count: 0,
                        blocks: Vec::new(),
                        block_map: HashMap::new(),
                    });
                    i
                }
            };
            let sec_node = &mut sectors_tree[si];
            sec_node.file_count += 1;

            let bi = match sec_node.block_map.get(blk_name) {
                Some(&i) => i,
                None => {
                    let i = sec_node.blocks.len();
                    let owned = blk_name.to_string();
                    sec_node.block_map.insert(owned.clone(), i);
                    sec_node.blocks.push(BlockNode {
                        name: owned,
                        file_count: 0,
                        sub_blocks: Vec::new(),
                        sub_map: HashMap::new(),
                    });
                    i
                }
            };
            let blk_node = &mut sec_node.blocks[bi];
            blk_node.file_count += 1;

            let ki = match blk_node.sub_map.get(sub_name) {
                Some(&i) => i,
                None => {
                    let i = blk_node.sub_blocks.len();
                    let owned = sub_name.to_string();
                    blk_node.sub_map.insert(owned.clone(), i);
                    blk_node.sub_blocks.push(SubBlockNode {
                        name: owned,
                        files: Vec::new(),
                    });
                    i
                }
            };
            blk_node.sub_blocks[ki].files.push(f_idx);
        }

        let n_sectors = sectors_tree.len();
        let (s_cols, s_rows) = grid(n_sectors, if n_sectors <= 4 { 2 } else { 3 });
        let sec_w = (dw - 2.0 * d_pad - (s_cols as f64 - 1.0) * s_gap) / s_cols as f64;
        let sec_h = (dh - d_top - d_pad - (s_rows as f64 - 1.0) * s_gap) / s_rows as f64;
        let sec_pad = 14.0;
        let sec_top = 28.0;
        let b_gap = 12.0;

        let mut sec_records: Vec<MapSector> = Vec::with_capacity(n_sectors);
        let mut blk_records: Vec<MapBlock> = Vec::new();
        let mut sub_records: Vec<MapSubBlock> = Vec::new();
        let mut bld_records: Vec<MapBuilding> = Vec::with_capacity(spec.files.len());

        for (s_idx, sec_node) in sectors_tree.iter().enumerate() {
            let s_col = s_idx % s_cols;
            let s_row = s_idx / s_cols;
            let sx = dx + d_pad + s_col as f64 * (sec_w + s_gap);
            let sy = dy + d_top + s_row as f64 * (sec_h + s_gap);
            let sector_id = format_id12("s", &district_id, &sec_node.name);

            let n_blocks = sec_node.blocks.len();
            let (b_cols, b_rows) = grid(n_blocks, if n_blocks <= 4 { 2 } else { 3 });
            let blk_w = (sec_w - 2.0 * sec_pad - (b_cols as f64 - 1.0) * b_gap) / b_cols as f64;
            let blk_h = (sec_h - sec_top - sec_pad - (b_rows as f64 - 1.0) * b_gap) / b_rows as f64;
            let k_pad = 8.0;
            let k_top = 20.0;
            let k_gap = 6.0;

            for (b_idx, blk_node) in sec_node.blocks.iter().enumerate() {
                let b_col = b_idx % b_cols;
                let b_row = b_idx / b_cols;
                let bx = sx + sec_pad + b_col as f64 * (blk_w + b_gap);
                let by = sy + sec_top + b_row as f64 * (blk_h + b_gap);
                let block_id = format_id12("b", &sector_id, &blk_node.name);

                let n_subs = blk_node.sub_blocks.len();
                let sub_cols = n_subs.clamp(1, 3);
                let sub_rows = n_subs.div_ceil(sub_cols).max(1);
                let sub_w =
                    (blk_w - 2.0 * k_pad - (sub_cols as f64 - 1.0) * k_gap) / sub_cols as f64;
                let sub_h =
                    (blk_h - k_top - k_pad - (sub_rows as f64 - 1.0) * k_gap) / sub_rows as f64;
                let f_pad = 5.0;
                let f_top = 16.0;
                let f_gap = 4.0;

                for (k_idx, sub_node) in blk_node.sub_blocks.iter().enumerate() {
                    let k_col = k_idx % sub_cols;
                    let k_row = k_idx / sub_cols;
                    let kx = bx + k_pad + k_col as f64 * (sub_w + k_gap);
                    let ky = by + k_top + k_row as f64 * (sub_h + k_gap);
                    let sub_id = format_id12("k", &block_id, &sub_node.name);
                    let nf = sub_node.files.len();
                    sub_records.push(MapSubBlock {
                        id: sub_id.clone(),
                        district_id: district_id.clone(),
                        sector_id: sector_id.clone(),
                        block_id: block_id.clone(),
                        project: spec.project.clone(),
                        name: sub_node.name.clone(),
                        x: kx,
                        y: ky,
                        w: sub_w,
                        h: sub_h,
                        file_count: nf as u32,
                    });

                    // File buildings stacked inside the sub-block. With many files
                    // the stack wraps into a deterministic inner grid.
                    if nf > 0 {
                        let f_cols = if nf <= 5 {
                            1
                        } else {
                            ((nf as f64 / 5.0).sqrt().ceil() as usize).clamp(2, 6)
                        };
                        let f_rows = nf.div_ceil(f_cols).max(1);
                        let fw =
                            (sub_w - 2.0 * f_pad - (f_cols as f64 - 1.0) * f_gap) / f_cols as f64;
                        let fh =
                            (sub_h - f_top - f_pad - (f_rows as f64 - 1.0) * f_gap) / f_rows as f64;
                        for (slot, &f_idx) in sub_node.files.iter().enumerate() {
                            let f = std::mem::take(&mut spec.files[f_idx]);
                            let fc = slot % f_cols;
                            let fr = slot / f_cols;
                            let ext = ext_of(&f.name);
                            let (_badge, kind, color, fill) = building_style_for_ext(&ext);
                            let id = format_id16("f", &spec.project, &f.rel);
                            bld_records.push(MapBuilding {
                                id,
                                name: f.name,
                                ext,
                                kind: kind.to_string(),
                                color: color.to_string(),
                                fill: fill.to_string(),
                                project: spec.project.clone(),
                                district_id: district_id.clone(),
                                district_name: spec.project.clone(),
                                sector_id: sector_id.clone(),
                                sector_name: sec_node.name.clone(),
                                block_id: block_id.clone(),
                                block_name: blk_node.name.clone(),
                                sub_block_id: sub_id.clone(),
                                sub_block_name: sub_node.name.clone(),
                                path: f.abs,
                                rel_path: f.rel,
                                size: f.size,
                                modified: f.modified,
                                x: kx + f_pad + fc as f64 * (fw + f_gap),
                                y: ky + f_top + fr as f64 * (fh + f_gap),
                                w: fw,
                                h: fh,
                            });
                        }
                    }
                }

                blk_records.push(MapBlock {
                    id: block_id,
                    district_id: district_id.clone(),
                    sector_id: sector_id.clone(),
                    project: spec.project.clone(),
                    name: blk_node.name.clone(),
                    x: bx,
                    y: by,
                    w: blk_w,
                    h: blk_h,
                    file_count: blk_node.file_count,
                });
            }

            sec_records.push(MapSector {
                id: sector_id,
                district_id: district_id.clone(),
                project: spec.project.clone(),
                name: sec_node.name.clone(),
                x: sx,
                y: sy,
                w: sec_w,
                h: sec_h,
                color: d_color.clone(),
                file_count: sec_node.file_count,
            });
        }

        layout.districts.push(MapDistrict {
            id: district_id,
            name: spec.project.clone(),
            project: spec.project.clone(),
            x: dx,
            y: dy,
            w: dw,
            h: dh,
            color: d_color,
            sector_count: sec_records.len() as u32,
            block_count: blk_records.len() as u32,
            sub_block_count: sub_records.len() as u32,
            file_count: spec.files.len() as u32,
        });
        layout.sectors.extend(sec_records);
        layout.blocks.extend(blk_records);
        layout.sub_blocks.extend(sub_records);
        layout.buildings.extend(bld_records);
    }

    layout.counts = MapCounts {
        districts: layout.districts.len() as u32,
        sectors: layout.sectors.len() as u32,
        blocks: layout.blocks.len() as u32,
        sub_blocks: layout.sub_blocks.len() as u32,
        files: layout.buildings.len() as u32,
    };

    // Persist compact JSON cache atomically under APP_DATA_DIR (never inside LOG).
    let cache_dir = map_cache_dir(app_data_dir);
    std::fs::create_dir_all(&cache_dir)?;
    let cache_path = cache_dir.join(cache_file_name(scope, project));
    let mut cache_bytes = Vec::with_capacity(layout.buildings.len() * 440 + 4096);
    serde_json::to_writer(&mut cache_bytes, &layout)?;
    write_cache_atomic_fast(&cache_path, &cache_bytes)?;

    Ok(layout)
}

/// Atomic temp-file + rename write for the rebuildable Spatial Log Map cache.
/// Avoids blocking on disk `FlushFileBuffers` (`sync_all`) while still guaranteeing
/// readers never observe a partially written JSON file.
fn write_cache_atomic_fast(path: &Path, bytes: &[u8]) -> CoreResult<()> {
    use std::sync::atomic::{AtomicU64, Ordering};
    static SEQ: AtomicU64 = AtomicU64::new(1);
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent)?;
    }
    let stem = path
        .file_name()
        .map(|s| s.to_string_lossy().to_string())
        .unwrap_or_else(|| "map.json".to_string());
    let seq = SEQ.fetch_add(1, Ordering::Relaxed);
    let tmp = path.with_file_name(format!(".{stem}.{}.{seq}.tmp", std::process::id()));
    if let Err(e) = std::fs::write(&tmp, bytes) {
        let _ = std::fs::remove_file(&tmp);
        return Err(e.into());
    }
    if std::fs::rename(&tmp, path).is_err() {
        let _ = std::fs::remove_file(path);
        if let Err(e) = std::fs::rename(&tmp, path) {
            let _ = std::fs::remove_file(&tmp);
            return Err(e.into());
        }
    }
    Ok(())
}

/// Reads a previously cached layout, if present and valid.
pub fn read_cached_log_map(
    app_data_dir: &Path,
    scope: &str,
    project: Option<&str>,
) -> Option<MapLayout> {
    let path = map_cache_dir(app_data_dir).join(cache_file_name(scope, project));
    let bytes = std::fs::read(path).ok()?;
    let layout: MapLayout = serde_json::from_slice(&bytes).ok()?;
    (layout.version == MAP_VERSION).then_some(layout)
}

/// Invalidates cached Spatial Log Map JSON files for `project` (if provided) and `global`.
/// Returns the number of cache files removed.
pub fn invalidate_log_map_cache(app_data_dir: &Path, project: Option<&str>) -> usize {
    let dir = map_cache_dir(app_data_dir);
    let mut removed = 0usize;
    let global_path = dir.join(cache_file_name("global", None));
    if std::fs::remove_file(&global_path).is_ok() {
        removed += 1;
    }
    if let Some(proj) = project.map(str::trim).filter(|p| !p.is_empty()) {
        let proj_path = dir.join(cache_file_name("project", Some(proj)));
        if std::fs::remove_file(&proj_path).is_ok() {
            removed += 1;
        }
    }
    removed
}

/// Removes the whole log-map cache directory (used on LOG root change/tests).
pub fn clear_log_map_cache(app_data_dir: &Path) -> CoreResult<()> {
    let dir = map_cache_dir(app_data_dir);
    if dir.is_dir() {
        std::fs::remove_dir_all(dir)?;
    }
    Ok(())
}

/// Counts buildings that match a search query (case-insensitive substring on
/// file name, relative path or sector name).
pub fn search_buildings<'a>(layout: &'a MapLayout, query: &str) -> Vec<&'a MapBuilding> {
    let q = query.trim().to_lowercase();
    if q.is_empty() {
        return Vec::new();
    }
    layout
        .buildings
        .iter()
        .filter(|b| {
            b.name.to_lowercase().contains(&q)
                || b.rel_path.to_lowercase().contains(&q)
                || b.sector_name.to_lowercase().contains(&q)
        })
        .collect()
}

/// Returns `true` when the rect (x..x+w, y..y+h) intersects the viewport.
pub fn rect_in_view(x: f64, y: f64, w: f64, h: f64, view: (f64, f64, f64, f64)) -> bool {
    let (left, top, right, bottom) = view;
    x + w >= left && x <= right && y + h >= top && y <= bottom
}

/// Dedicated `notify` watcher for the Spatial Log Map with a fixed 400 ms
/// debounce. Only active while a map view is visible (started/stopped by the
/// Tauri shell); hidden internal paths (dot-prefixed) are ignored.
pub struct LogMapWatcher {
    stop: std::sync::Arc<std::sync::atomic::AtomicBool>,
    handle: Option<std::thread::JoinHandle<()>>,
}

impl LogMapWatcher {
    pub const DEBOUNCE_MS: u64 = 400;

    pub fn start<F>(
        root: &Path,
        scope: &str,
        on_change: F,
    ) -> CoreResult<Self>
    where
        F: Fn(Vec<String>) + Send + 'static,
    {
        use notify::{recommended_watcher, Event, EventKind, RecursiveMode, Watcher};
        use std::sync::atomic::{AtomicBool, Ordering};
        use std::sync::mpsc::RecvTimeoutError;
        use std::time::{Duration, Instant};

        if !root.is_dir() {
            return Err(CoreError::Other(format!(
                "map watch root is not a directory: {}",
                root.display()
            )));
        }
        let root_abs = crate::file_ops::clean_abs(root);
        let (tx, rx) = std::sync::mpsc::channel::<notify::Result<Event>>();
        let mut watcher = recommended_watcher(move |res: notify::Result<Event>| {
            let _ = tx.send(res);
        })
        .map_err(|e| CoreError::Other(format!("map watcher init failed: {e}")))?;
        watcher
            .watch(&root_abs, RecursiveMode::Recursive)
            .map_err(|e| CoreError::Other(format!("map watcher watch failed: {e}")))?;

        let stop = std::sync::Arc::new(AtomicBool::new(false));
        let stop_thread = stop.clone();
        let scope_owned = scope.to_string();
        let handle = std::thread::Builder::new()
            .name(format!("rasd-map-watch-{scope_owned}"))
            .spawn(move || {
                let _watcher = watcher;
                let mut pending: std::collections::BTreeSet<String> =
                    std::collections::BTreeSet::new();
                let mut last_event: Option<Instant> = None;
                let debounce = Duration::from_millis(LogMapWatcher::DEBOUNCE_MS);
                while !stop_thread.load(Ordering::Relaxed) {
                    match rx.recv_timeout(Duration::from_millis(40)) {
                        Ok(Ok(event)) => {
                            if matches!(event.kind, EventKind::Access(_)) {
                                continue;
                            }
                            if event.need_rescan() || event.paths.is_empty() {
                                last_event = Some(Instant::now());
                            }
                            for p in &event.paths {
                                let hidden = p
                                    .components()
                                    .any(|c| c.as_os_str().to_string_lossy().starts_with('.'));
                                if hidden {
                                    continue;
                                }
                                pending.insert(p.to_string_lossy().to_string());
                                last_event = Some(Instant::now());
                            }
                        }
                        Ok(Err(_)) => {
                            last_event = Some(Instant::now());
                        }
                        Err(RecvTimeoutError::Timeout) => {}
                        Err(RecvTimeoutError::Disconnected) => break,
                    }
                    if let Some(last) = last_event {
                        if last.elapsed() >= debounce {
                            let paths: Vec<String> = pending.iter().cloned().collect();
                            pending.clear();
                            last_event = None;
                            on_change(paths);
                        }
                    }
                }
            })
            .map_err(|e| CoreError::Other(format!("map watcher thread failed: {e}")))?;
        Ok(Self {
            stop,
            handle: Some(handle),
        })
    }
}

impl Drop for LogMapWatcher {
    fn drop(&mut self) {
        self.stop
            .store(true, std::sync::atomic::Ordering::Relaxed);
        if let Some(handle) = self.handle.take() {
            let _ = handle.join();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;

    fn write_file(root: &Path, rel: &str, content: &str) {
        let p = root.join(rel.replace('/', std::path::MAIN_SEPARATOR_STR));
        fs::create_dir_all(p.parent().unwrap()).unwrap();
        fs::write(p, content).unwrap();
    }

    fn sample_log(tmp: &Path) -> (PathBuf, PathBuf) {
        let log_root = tmp.join("Log");
        let app_data = tmp.join("app_data");
        fs::create_dir_all(&log_root).unwrap();
        fs::create_dir_all(&app_data).unwrap();
        let palm = log_root.join("Palm Tower");
        write_file(&palm, "STR-101_Axes.dwg", "cad");
        write_file(&palm, "readme.txt", "txt");
        write_file(&palm, "02_Structural/BOQ.xlsx", "xls");
        write_file(&palm, "02_Structural/Raft_Calc.pdf", "pdf");
        write_file(&palm, "02_Structural/Rebar/Shop_Rev02.dwg", "cad");
        write_file(&palm, "02_Structural/Rebar/ZoneA/Notes.docx", "doc");
        write_file(&palm, "02_Structural/Rebar/ZoneA/Photo.jpg", "img");
        write_file(&palm, "02_Structural/Rebar/ZoneA/Deep/A/B/very_deep.dwg", "cad");
        // Hidden/internal folders must never appear as map content.
        write_file(&palm, ".rasd_meta/project_meta.json", "{}");
        write_file(&palm, ".tasks/task.json", "{}");

        let coast = log_root.join("North Coast");
        write_file(&coast, "Irrigation/Layouts/IRR-01.dwg", "cad");
        write_file(&coast, "Irrigation/BOQ/IRR-Quantities.xlsx", "xls");
        (log_root, app_data)
    }

    #[test]
    fn global_scope_builds_four_tiers_for_all_projects() {
        let tmp = tempfile::tempdir().unwrap();
        let (log_root, app_data) = sample_log(tmp.path());
        let layout = build_log_map(&log_root, &app_data, "global", None).unwrap();

        assert_eq!(layout.scope, "global");
        assert_eq!(layout.project, None);
        assert_eq!(layout.world_w, WORLD_W);
        assert_eq!(layout.world_h, WORLD_H);
        assert_eq!(layout.districts.len(), 2);
        assert_eq!(
            layout.districts.iter().map(|d| d.name.as_str()).collect::<Vec<_>>(),
            vec!["North Coast", "Palm Tower"]
        );
        assert_eq!(layout.buildings.len(), 10, "8 Palm + 2 Coast, hidden dirs excluded");
        assert!(!layout.buildings.iter().any(|b| b.name == "project_meta.json"));
        assert_eq!(layout.counts.files, 10);
        assert_eq!(layout.counts.districts, 2);
        // Every file belongs to a full 4-tier chain that exists in the layout.
        for b in &layout.buildings {
            assert!(layout.districts.iter().any(|d| d.id == b.district_id));
            assert!(layout.sectors.iter().any(|s| s.id == b.sector_id && s.district_id == b.district_id));
            assert!(layout.blocks.iter().any(|k| k.id == b.block_id && k.sector_id == b.sector_id));
            assert!(layout.sub_blocks.iter().any(|s| s.id == b.sub_block_id && s.block_id == b.block_id));
            assert!(!b.rel_path.is_empty());
            assert!(Path::new(&b.path).is_file());
        }
        assert_eq!(layout.counts.sectors, layout.sectors.len() as u32);
        assert_eq!(layout.counts.blocks, layout.blocks.len() as u32);
        assert_eq!(layout.counts.sub_blocks, layout.sub_blocks.len() as u32);

        // Deep files land in the level-3 folder of their chain.
        let deep = layout.buildings.iter().find(|b| b.name == "very_deep.dwg").unwrap();
        assert_eq!(deep.sector_name, "02_Structural");
        assert_eq!(deep.block_name, "Rebar");
        assert_eq!(deep.sub_block_name, "ZoneA");

        // Root-level files land in the Root / Files buckets.
        let root_file = layout.buildings.iter().find(|b| b.name == "readme.txt").unwrap();
        assert_eq!(root_file.sector_name, ROOT_BUCKET);
        assert_eq!(root_file.block_name, FILES_BUCKET);
        assert_eq!(root_file.sub_block_name, FILES_BUCKET);

        // Geometry: every child rect stays strictly inside its parent rect.
        for b in &layout.buildings {
            let sub = layout.sub_blocks.iter().find(|s| s.id == b.sub_block_id).unwrap();
            assert!(b.x >= sub.x - 1e-6 && b.y >= sub.y - 1e-6, "{} outside sub-block", b.name);
            assert!(b.x + b.w <= sub.x + sub.w + 1e-6);
            assert!(b.y + b.h <= sub.y + sub.h + 1e-6);
        }
        for sub in &layout.sub_blocks {
            let blk = layout.blocks.iter().find(|k| k.id == sub.block_id).unwrap();
            assert!(sub.x >= blk.x - 1e-6 && sub.y >= blk.y - 1e-6);
            assert!(sub.x + sub.w <= blk.x + blk.w + 1e-6);
            assert!(sub.y + sub.h <= blk.y + blk.h + 1e-6);
        }
        for blk in &layout.blocks {
            let sec = layout.sectors.iter().find(|s| s.id == blk.sector_id).unwrap();
            assert!(blk.x >= sec.x - 1e-6 && blk.y >= sec.y - 1e-6);
            assert!(blk.x + blk.w <= sec.x + sec.w + 1e-6);
            assert!(blk.y + blk.h <= sec.y + sec.h + 1e-6);
        }
        for sec in &layout.sectors {
            let dist = layout.districts.iter().find(|d| d.id == sec.district_id).unwrap();
            assert!(sec.x >= dist.x - 1e-6 && sec.y >= dist.y - 1e-6);
            assert!(sec.x + sec.w <= dist.x + dist.w + 1e-6);
            assert!(sec.y + sec.h <= dist.y + dist.h + 1e-6);
        }
        for d in &layout.districts {
            assert!(d.x >= 0.0 && d.y >= 0.0);
            assert!(d.x + d.w <= WORLD_W + 1e-6 && d.y + d.h <= WORLD_H + 1e-6);
        }
    }

    #[test]
    fn layout_is_deterministic_and_cached_outside_log() {
        let tmp = tempfile::tempdir().unwrap();
        let (log_root, app_data) = sample_log(tmp.path());
        let a = build_log_map(&log_root, &app_data, "global", None).unwrap();
        let b = build_log_map(&log_root, &app_data, "global", None).unwrap();
        assert_eq!(a.districts, b.districts);
        assert_eq!(a.sectors, b.sectors);
        assert_eq!(a.blocks, b.blocks);
        assert_eq!(a.sub_blocks, b.sub_blocks);
        assert_eq!(a.buildings, b.buildings);
        assert_eq!(a.counts, b.counts);

        // Cache lives under APP_DATA_DIR/.preview_cache/log_map.
        let cache = map_cache_dir(&app_data).join("global.json");
        assert!(cache.is_file());
        let cached = read_cached_log_map(&app_data, "global", None).unwrap();
        assert_eq!(cached.buildings, a.buildings);
        // Nothing internal was written inside LOG.
        assert!(!log_root.join(".preview_cache").exists());
        assert!(!log_root.join("Palm Tower").join(".preview_cache").exists());
    }

    #[test]
    fn project_scope_only_contains_the_active_project() {
        let tmp = tempfile::tempdir().unwrap();
        let (log_root, app_data) = sample_log(tmp.path());
        let layout = build_log_map(&log_root, &app_data, "project", Some("Palm Tower")).unwrap();
        assert_eq!(layout.scope, "project");
        assert_eq!(layout.project.as_deref(), Some("Palm Tower"));
        assert_eq!(layout.districts.len(), 1);
        assert_eq!(layout.districts[0].name, "Palm Tower");
        assert_eq!(layout.buildings.len(), 8);
        assert!(layout.buildings.iter().all(|b| b.project == "Palm Tower"));
        // Focused world camera view (2600, 1740 @ 0.72) is inside the district.
        let d = &layout.districts[0];
        assert!(2600.0 > d.x && 2600.0 < d.x + d.w);
        assert!(1740.0 > d.y && 1740.0 < d.y + d.h);
        // Project cache uses a hashed filename and is separate from global.
        assert!(map_cache_dir(&app_data).join(cache_file_name("project", Some("Palm Tower"))).is_file());
        assert!(read_cached_log_map(&app_data, "project", Some("Palm Tower")).is_some());

        assert!(build_log_map(&log_root, &app_data, "project", Some("Missing")).is_err());
        assert!(build_log_map(&log_root, &app_data, "project", None).is_err());
        assert!(build_log_map(&log_root, &app_data, "weird", None).is_err());
    }

    #[test]
    fn file_kinds_use_the_v0465_color_palette() {
        assert_eq!(building_style("plan.dwg"), ("CAD", "CAD", "#06B6D4", "#003640"));
        assert_eq!(building_style("boq.XLSX"), ("Excel", "Excel", "#10B981", "#003824"));
        assert_eq!(building_style("calc.pdf"), ("PDF", "PDF", "#F59E0B", "#2B2004"));
        assert_eq!(building_style("spec.docx"), ("Word", "Word", "#38BDF8", "#062B3B"));
        assert_eq!(building_style("photo.png"), ("Image", "Image", "#A78BFA", "#221A3D"));
        assert_eq!(building_style("notes.txt").2, COLOR_OTHER);
        assert_eq!(building_style("archive.zip").1, "Other");
    }

    #[test]
    fn search_finds_files_by_name_and_sector() {
        let tmp = tempfile::tempdir().unwrap();
        let (log_root, app_data) = sample_log(tmp.path());
        let layout = build_log_map(&log_root, &app_data, "global", None).unwrap();
        let by_name = search_buildings(&layout, "raft");
        assert_eq!(by_name.len(), 1);
        assert_eq!(by_name[0].name, "Raft_Calc.pdf");
        let by_sector = search_buildings(&layout, "irrigation");
        assert_eq!(by_sector.len(), 2);
        assert!(search_buildings(&layout, "   ").is_empty());
        assert!(search_buildings(&layout, "no-such-file").is_empty());
        // Frustum culling helper.
        assert!(rect_in_view(100.0, 100.0, 50.0, 50.0, (0.0, 0.0, 200.0, 200.0)));
        assert!(!rect_in_view(500.0, 500.0, 50.0, 50.0, (0.0, 0.0, 200.0, 200.0)));
    }

    #[test]
    fn many_files_in_one_sub_block_form_an_inner_grid() {
        let tmp = tempfile::tempdir().unwrap();
        let log_root = tmp.path().join("Log");
        let app_data = tmp.path().join("app_data");
        let proj = log_root.join("Dense");
        for i in 0..23 {
            write_file(&proj, &format!("Sheets/Floor_{i:02}.dwg"), "x");
        }
        let layout = build_log_map(&log_root, &app_data, "project", Some("Dense")).unwrap();
        assert_eq!(layout.buildings.len(), 23);
        let sub = &layout.sub_blocks[0];
        assert_eq!(sub.file_count, 23);
        for b in &layout.buildings {
            assert!(b.x >= sub.x - 1e-6 && b.x + b.w <= sub.x + sub.w + 1e-6);
            assert!(b.y >= sub.y - 1e-6 && b.y + b.h <= sub.y + sub.h + 1e-6);
            assert!(b.w > 0.0 && b.h > 0.0);
        }
    }

    #[test]
    fn clear_cache_removes_layout_files() {
        let tmp = tempfile::tempdir().unwrap();
        let (log_root, app_data) = sample_log(tmp.path());
        build_log_map(&log_root, &app_data, "global", None).unwrap();
        assert!(read_cached_log_map(&app_data, "global", None).is_some());
        clear_log_map_cache(&app_data).unwrap();
        assert!(read_cached_log_map(&app_data, "global", None).is_none());
    }

    #[test]
    fn ten_thousand_indexed_files_build_under_500ms_and_hit_signature_cache() {
        let tmp = tempfile::tempdir().unwrap();
        let log_root = tmp.path().join("Log");
        let app_data = tmp.path().join("app_data");
        fs::create_dir_all(&log_root).unwrap();
        fs::create_dir_all(&app_data).unwrap();
        let db_path = app_data.join(crate::config::DB_FILENAME);
        let conn = crate::db::init(&db_path).unwrap();

        let projects = ["Alpha", "Beta", "Gamma", "Delta", "Epsilon"];
        for p in &projects {
            fs::create_dir_all(log_root.join(p)).unwrap();
        }
        {
            let tx = conn.unchecked_transaction().unwrap();
            for p in &projects {
                tx.execute(
                    "INSERT OR REPLACE INTO project_scan_state(project, initial_scan_done) VALUES(?1, 1)",
                    rusqlite::params![p],
                )
                .unwrap();
            }
            // Drop files_fts triggers temporarily only for fast synthetic test seeding?
            // No — keep standard schema; insert 10,000 rows in one transaction.
            let mut stmt = tx
                .prepare(
                    "INSERT INTO files(path, project, rel, name, ext, size, mtime, indexed) \
                     VALUES(?1, ?2, ?3, ?4, ?5, ?6, ?7, '2026-12-20 10:00')",
                )
                .unwrap();
            let exts = [".dwg", ".pdf", ".xlsx", ".docx", ".png"];
            for i in 0..10_000usize {
                let p = projects[i % projects.len()];
                let sec = format!("Sec_{:02}", (i / 5) % 10);
                let blk = format!("Blk_{:02}", (i / 50) % 6);
                let sub = format!("Sub_{:02}", (i / 300) % 4);
                let ext = exts[i % exts.len()];
                let name = format!("Sheet_{i:05}{ext}");
                let rel = format!("{sec}/{blk}/{sub}/{name}");
                let abs = log_root.join(p).join(&rel).to_string_lossy().to_string();
                stmt.execute(rusqlite::params![
                    abs,
                    p,
                    rel,
                    name,
                    ext,
                    (i as i64 + 1) * 512,
                    1_766_000_000.0 + ((i % 120) * 60) as f64
                ])
                .unwrap();
            }
            drop(stmt);
            tx.commit().unwrap();
        }

        // Cold build from SQLite index: < 500ms in release (and < 1000ms under unoptimized parallel debug load).
        let cold_limit_ms: u128 = if cfg!(debug_assertions) { 1_000 } else { 500 };
        let t0 = std::time::Instant::now();
        let layout = build_log_map(&log_root, &app_data, "global", None).unwrap();
        let cold_ms = t0.elapsed().as_millis();
        assert_eq!(layout.counts.files, 10_000);
        assert_eq!(layout.counts.districts, 5);
        assert!(!layout.signature.is_empty());
        assert!(
            cold_ms < cold_limit_ms,
            "10,000-file Spatial Log Map cold build took {cold_ms}ms (limit {cold_limit_ms}ms)"
        );

        // Warm call hits the signature cache without rebuilding.
        let warm_limit_ms: u128 = if cfg!(debug_assertions) { 500 } else { 250 };
        let t1 = std::time::Instant::now();
        let cached = build_log_map(&log_root, &app_data, "global", None).unwrap();
        let warm_ms = t1.elapsed().as_millis();
        assert_eq!(cached.counts.files, 10_000);
        assert_eq!(cached.signature, layout.signature);
        assert!(
            warm_ms < warm_limit_ms,
            "10,000-file Spatial Log Map warm cache hit took {warm_ms}ms (limit {warm_limit_ms}ms)"
        );

        // Invalidation removes global + affected project cache only.
        build_log_map(&log_root, &app_data, "project", Some("Alpha")).unwrap();
        build_log_map(&log_root, &app_data, "project", Some("Beta")).unwrap();
        let removed = invalidate_log_map_cache(&app_data, Some("Alpha"));
        assert_eq!(removed, 2);
        assert!(read_cached_log_map(&app_data, "global", None).is_none());
        assert!(read_cached_log_map(&app_data, "project", Some("Alpha")).is_none());
        assert!(read_cached_log_map(&app_data, "project", Some("Beta")).is_some());
    }
}
