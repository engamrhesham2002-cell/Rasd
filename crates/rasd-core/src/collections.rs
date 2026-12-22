//! Explorer collections, preview details, project map and overview.
//!
//! All queries read real filesystem metadata + SQLite rows. Nothing is mocked:
//! a collection with no matching rows returns an empty list.

use crate::file_ops::{
    clean_abs, clean_abs_lossy, is_within, load_view_state, path_cmp_key, project_scope,
    resolve_existing_in_project, resolve_rel_dir_in_project, ProjectScope, ProjectViewState,
};
use crate::tags::{
    collect_project_folders_fast, folder_specialties_matrix, project_specialty_stats,
    project_tag_stats, FolderEntry, TagStat,
};
use crate::{CoreError, CoreResult};
use rusqlite::{params, Connection, OptionalExtension};
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::path::{Path, PathBuf};
use std::time::UNIX_EPOCH;

// ---------------------------------------------------------------------------
// DTOs
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ExplorerItem {
    pub id: String,
    pub path: String,
    pub rel: String,
    pub name: String,
    pub kind: String,
    pub is_dir: bool,
    pub ext: String,
    pub size: u64,
    pub mtime: Option<f64>,
    pub last_open: Option<String>,
    pub tags: Vec<String>,
    pub specialties: Vec<String>,
    pub favorite: bool,
    pub indexed: bool,
    pub children_count: u32,
    pub is_linked: bool,
    pub folder_path: String,
    pub activity_id: Option<i64>,
    pub action: Option<String>,
    pub details: Option<String>,
    pub occurred_at: Option<String>,
    pub original_path: Option<String>,
    pub deleted_at: Option<String>,
    pub added_at: Option<String>,
}

impl ExplorerItem {
    fn blank(path: String, rel: String, name: String, kind: &str, is_dir: bool) -> Self {
        Self {
            id: path.clone(),
            path,
            rel,
            name,
            kind: kind.to_string(),
            is_dir,
            ext: String::new(),
            size: 0,
            mtime: None,
            last_open: None,
            tags: Vec::new(),
            specialties: Vec::new(),
            favorite: false,
            indexed: false,
            children_count: 0,
            is_linked: false,
            folder_path: String::new(),
            activity_id: None,
            action: None,
            details: None,
            occurred_at: None,
            original_path: None,
            deleted_at: None,
            added_at: None,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Default)]
#[serde(rename_all = "camelCase")]
pub struct RelatedCounts {
    pub incoming: usize,
    pub outgoing: usize,
    pub total: usize,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct RelatedFile {
    pub path: String,
    pub name: String,
    pub rel: String,
    pub relation_type: String,
    pub tree_id: String,
    pub tree_name: String,
    pub direction: String,
    pub exists: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct RelatedTreeRef {
    pub tree_id: String,
    pub tree_name: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ActivityRow {
    pub id: i64,
    pub action: String,
    pub details: String,
    pub path: String,
    pub occurred_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct PreviewDetails {
    pub item: ExplorerItem,
    pub related_counts: RelatedCounts,
    pub related_files: Vec<RelatedFile>,
    pub linked_trees: Vec<RelatedTreeRef>,
    pub activity_history: Vec<ActivityRow>,
    pub open_count: i64,
    pub last_opened: Option<String>,
    pub is_cad: bool,
    pub printable: bool,
    pub exists: bool,
    pub inside_project: bool,
    pub can_preview_image: bool,
    pub can_preview_pdf: bool,
    pub can_preview_text: bool,
    pub can_preview_excel: bool,
    pub can_preview_word: bool,
    pub can_preview_video: bool,
    /// `true` for `.mp4/.webm/.mov/.m4v` (streamed via `rasd-media://`);
    /// `false` for `.mkv/.avi/...` which open through the external player.
    pub video_streamable: bool,
    pub can_preview_archive: bool,
    pub folder_children: usize,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ProjectMapNode {
    pub rel: String,
    pub name: String,
    pub depth: usize,
    pub file_count: i64,
    pub folder_count: i64,
    pub total_size: i64,
    pub direct_files: i64,
    pub tags: Vec<String>,
    pub specialties: Vec<String>,
    pub linked_count: i64,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ProjectMap {
    pub project: String,
    pub root: String,
    pub total_files: i64,
    pub total_folders: i64,
    pub total_size: i64,
    pub nodes: Vec<ProjectMapNode>,
    pub tags: Vec<TagStat>,
    pub specialties: Vec<TagStat>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ExplorerOverview {
    pub project: String,
    pub root: String,
    pub indexed_files: i64,
    pub total_size: i64,
    pub folder_count: i64,
    pub tags: Vec<TagStat>,
    pub specialties: Vec<TagStat>,
    pub folders: Vec<FolderEntry>,
    pub scan_done: bool,
    pub relation_tree_count: i64,
    pub view_state: ProjectViewState,
}

// ---------------------------------------------------------------------------
// Shared helpers
// ---------------------------------------------------------------------------

fn ext_with_dot(path: &Path) -> String {
    path.extension()
        .and_then(|e| e.to_str())
        .map(|e| format!(".{}", e.to_lowercase()))
        .unwrap_or_default()
}

fn unix_mtime(meta: &std::fs::Metadata) -> Option<f64> {
    meta.modified()
        .ok()
        .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
        .map(|d| d.as_secs_f64())
}

fn parent_rel(rel: &str) -> String {
    match rel.rfind('/') {
        Some(idx) => rel[..idx].to_string(),
        None => String::new(),
    }
}

fn full_ext(ext: &str) -> String {
    let e = ext.trim().to_lowercase();
    if e.is_empty() || e.starts_with('.') {
        e
    } else {
        format!(".{e}")
    }
}

fn dir_children_count(dir: &Path) -> u32 {
    std::fs::read_dir(dir)
        .map(|rd| {
            rd.flatten()
                .filter(|e| !e.file_name().to_string_lossy().starts_with('.'))
                .count() as u32
        })
        .unwrap_or(0)
}

struct ProjectContext {
    scope: ProjectScope,
    tags: HashMap<String, Vec<String>>,
    folder_tags: HashMap<String, Vec<String>>,
    favorites: HashSet<String>,
    linked: HashSet<String>,
}

fn root_like_prefix(scope_root: &Path) -> String {
    let raw = path_cmp_key(&scope_root.to_string_lossy());
    let trimmed = raw.trim_end_matches(['/', '\\']).to_string();
    let sep = std::path::MAIN_SEPARATOR_STR;
    format!("{trimmed}{sep}")
}

fn prefix_upper_bound(prefix: &str) -> String {
    format!("{prefix}\u{10FFFF}")
}

fn push_unique(list: &mut Vec<String>, value: String) {
    if !list.contains(&value) {
        list.push(value);
    }
}

fn load_context(conn: &Connection, project: &str, log_root: &Path) -> CoreResult<ProjectContext> {
    let scope = project_scope(project, log_root)?;
    let mut tags: HashMap<String, Vec<String>> = HashMap::new();

    // Tags on indexed files of this project.
    {
        let mut stmt = conn.prepare(
            "SELECT lower(t.path), t.tag FROM tags t \
             JOIN files f ON lower(f.path)=lower(t.path) WHERE f.project=?1 ORDER BY t.tag",
        )?;
        let rows = stmt.query_map(params![scope.project], |r| {
            Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?))
        })?;
        for row in rows.flatten() {
            push_unique(tags.entry(row.0).or_default(), row.1);
        }
    }
    // Folder tags stored in `tags` under the project root (indexed range scan).
    {
        let prefix = root_like_prefix(&scope.root);
        let prefix_hi = prefix_upper_bound(&prefix);
        let mut stmt = conn.prepare(
            "SELECT lower(path), tag FROM tags WHERE lower(path) >= ?1 AND lower(path) < ?2 ORDER BY tag",
        )?;
        let rows = stmt.query_map(params![prefix, prefix_hi], |r| {
            Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?))
        })?;
        for row in rows.flatten() {
            push_unique(tags.entry(row.0).or_default(), row.1);
        }
    }

    let mut folder_tags: HashMap<String, Vec<String>> = HashMap::new();
    {
        let mut stmt = conn.prepare(
            "SELECT path, tag FROM folder_tags WHERE project=?1 ORDER BY tag",
        )?;
        let rows = stmt.query_map(params![scope.project], |r| {
            Ok((
                r.get::<_, Option<String>>(0)?.unwrap_or_default(),
                r.get::<_, String>(1)?,
            ))
        })?;
        for row in rows.flatten() {
            push_unique(folder_tags.entry(row.0).or_default(), row.1);
        }
    }

    let mut favorites: HashSet<String> = HashSet::new();
    {
        let mut stmt = conn.prepare(
            "SELECT lower(path) FROM favorites WHERE project=?1 AND kind IN ('file','folder')",
        )?;
        let rows = stmt.query_map(params![scope.project], |r| r.get::<_, Option<String>>(0))?;
        for row in rows.flatten().flatten() {
            favorites.insert(row);
        }
    }

    // Linked file paths from every relation tree of the project (SQL-filtered, zero disk I/O).
    let mut linked: HashSet<String> = HashSet::new();
    let project_key = scope.project.to_lowercase();
    {
        let mut stmt = conn.prepare(
            "SELECT n.file_path, n.rel_path FROM relation_nodes n \
             JOIN relation_trees t ON t.tree_id = n.tree_id \
             WHERE lower(t.project) = ?1",
        )?;
        let rows = stmt.query_map(params![project_key], |r| {
            Ok((
                r.get::<_, Option<String>>(0)?.unwrap_or_default(),
                r.get::<_, Option<String>>(1)?.unwrap_or_default(),
            ))
        })?;
        for row in rows.flatten() {
            let resolved = resolve_node_path_fast(&scope.root, &row.0, &row.1);
            if !resolved.as_os_str().is_empty() {
                linked.insert(path_cmp_key(&resolved.to_string_lossy()));
            }
        }
    }

    Ok(ProjectContext {
        scope,
        tags,
        folder_tags,
        favorites,
        linked,
    })
}

/// Pure in-memory node path resolver (zero disk stats) used by `load_context`.
fn resolve_node_path_fast(root: &Path, file_path: &str, rel_path: &str) -> PathBuf {
    let rel = rel_path.trim().replace('\\', "/");
    if !rel.is_empty() {
        return clean_abs_lossy(&root.join(rel.replace('/', std::path::MAIN_SEPARATOR_STR)));
    }
    let raw = file_path.trim();
    if raw.is_empty() {
        return PathBuf::new();
    }
    let p = Path::new(raw);
    let cand = if p.is_absolute() {
        p.to_path_buf()
    } else {
        root.join(raw.replace('/', std::path::MAIN_SEPARATOR_STR))
    };
    clean_abs_lossy(&cand)
}

fn resolve_node_path(root: &Path, file_path: &str, rel_path: &str) -> PathBuf {
    let rel = rel_path.trim().replace('\\', "/");
    if !rel.is_empty() {
        let cand = root.join(rel.replace('/', std::path::MAIN_SEPARATOR_STR));
        if cand.exists() {
            return clean_abs(&cand);
        }
    }
    let raw = file_path.trim();
    if raw.is_empty() {
        return PathBuf::new();
    }
    let p = Path::new(raw);
    let cand = if p.is_absolute() {
        p.to_path_buf()
    } else {
        root.join(raw.replace('/', std::path::MAIN_SEPARATOR_STR))
    };
    clean_abs_lossy(&cand)
}

fn enrich_item(
    ctx: &ProjectContext,
    item: &mut ExplorerItem,
    is_folder: bool,
    meta: Option<&std::fs::Metadata>,
) {
    let key_low = item.path.to_lowercase();
    if let Some(tags) = ctx.tags.get(&key_low) {
        item.tags = tags.clone();
    }
    if is_folder {
        if let Some(specs) = ctx.folder_tags.get(&item.rel) {
            item.specialties = specs.clone();
        }
        item.indexed = false;
    }
    item.favorite = ctx.favorites.contains(&key_low);
    item.is_linked = !is_folder && ctx.linked.contains(&path_cmp_key(&item.path));
    if let Some(m) = meta {
        item.mtime = unix_mtime(m);
        if !is_folder {
            item.size = m.len();
        }
    }
}

#[allow(clippy::type_complexity)]
fn lookup_file_row(
    conn: &Connection,
    path: &str,
) -> CoreResult<Option<(String, String, String, String, i64, f64, Option<String>)>> {
    conn.query_row(
        "SELECT rel, name, ext, coalesce(ext,''), size, mtime, last_open FROM files WHERE path=?1",
        params![path],
        |r| {
            Ok((
                r.get::<_, Option<String>>(0)?.unwrap_or_default(),
                r.get::<_, Option<String>>(1)?.unwrap_or_default(),
                r.get::<_, Option<String>>(2)?.unwrap_or_default(),
                r.get::<_, Option<String>>(3)?.unwrap_or_default(),
                r.get::<_, Option<i64>>(4)?.unwrap_or(0),
                r.get::<_, Option<f64>>(5)?.unwrap_or(0.0),
                r.get::<_, Option<String>>(6)?,
            ))
        },
    )
    .optional()
    .map_err(CoreError::from)
}

/// Builds a single `ExplorerItem` for an existing path (used by preview + listings).
fn build_item_for_path(
    conn: &Connection,
    ctx: &ProjectContext,
    abs: &Path,
) -> CoreResult<ExplorerItem> {
    let abs_str = abs.to_string_lossy().to_string();
    let name = abs
        .file_name()
        .map(|n| n.to_string_lossy().to_string())
        .unwrap_or_default();
    let inside = is_within(&ctx.scope.root, abs) && !path_cmp_key(&ctx.scope.root.to_string_lossy()).eq(&path_cmp_key(&abs_str));
    let rel = if inside {
        crate::file_ops::rel_posix(&ctx.scope.root, abs)
    } else {
        String::new()
    };
    let meta = std::fs::metadata(abs).ok();
    let is_dir = meta.as_ref().map(|m| m.is_dir()).unwrap_or(false);
    let mut item = ExplorerItem::blank(
        abs_str.clone(),
        rel.clone(),
        name,
        if is_dir { "folder" } else { "file" },
        is_dir,
    );
    item.folder_path = parent_rel(&rel);
    item.ext = if is_dir { String::new() } else { ext_with_dot(abs) };
    if !is_dir {
        if let Some((db_rel, _db_name, db_ext, _e4, size, mtime, last_open)) =
            lookup_file_row(conn, &abs_str)?
        {
            item.indexed = true;
            if item.rel.is_empty() {
                item.rel = db_rel;
                item.folder_path = parent_rel(&item.rel);
            }
            if item.ext.is_empty() && !db_ext.is_empty() {
                item.ext = full_ext(&db_ext);
            }
            item.size = size.max(0) as u64;
            item.mtime = Some(mtime);
            item.last_open = last_open;
        }
    } else {
        item.children_count = dir_children_count(abs);
    }
    if let Some(m) = meta.as_ref() {
        if !is_dir {
            item.size = m.len();
        }
        item.mtime = unix_mtime(m).or(item.mtime);
    }
    enrich_item(ctx, &mut item, is_dir, meta.as_ref());
    Ok(item)
}

// ---------------------------------------------------------------------------
// Directory listings + collections
// ---------------------------------------------------------------------------

pub fn list_directory(
    conn: &Connection,
    log_root: &Path,
    project: &str,
    current_rel: &str,
    sort_col: &str,
    sort_desc: bool,
) -> CoreResult<Vec<ExplorerItem>> {
    let ctx = load_context(conn, project, log_root)?;
    let (dir, norm_rel) = resolve_rel_dir_in_project(&ctx.scope, current_rel, true)?;
    // Batch-load indexed file rows for this single directory AND immediate subfolder
    // child counts in 1 indexed SQLite range query (zero per-subfolder `read_dir`).
    let mut indexed_by_path: HashMap<String, (String, i64, f64, Option<String>)> = HashMap::new();
    let mut subfolder_children: HashMap<String, HashSet<String>> = HashMap::new();
    {
        let rel_prefix = if norm_rel.is_empty() {
            String::new()
        } else {
            format!("{norm_rel}/")
        };
        let rel_prefix_hi = prefix_upper_bound(&rel_prefix);
        let sql = if norm_rel.is_empty() {
            "SELECT path, rel, coalesce(ext,''), size, mtime, last_open FROM files \
             WHERE project=?1"
        } else {
            "SELECT path, rel, coalesce(ext,''), size, mtime, last_open FROM files \
             WHERE project=?1 AND rel >= ?2 AND rel < ?3"
        };
        if let Ok(mut stmt) = conn.prepare(sql) {
            type DirFileRow = (String, String, String, i64, f64, Option<String>);
            let map_row = |r: &rusqlite::Row<'_>| -> rusqlite::Result<DirFileRow> {
                Ok((
                    r.get::<_, String>(0)?,
                    r.get::<_, Option<String>>(1)?.unwrap_or_default(),
                    r.get::<_, Option<String>>(2)?.unwrap_or_default(),
                    r.get::<_, Option<i64>>(3)?.unwrap_or(0),
                    r.get::<_, Option<f64>>(4)?.unwrap_or(0.0),
                    r.get::<_, Option<String>>(5)?,
                ))
            };
            let rows_res = if norm_rel.is_empty() {
                stmt.query_map(params![ctx.scope.project], map_row)
            } else {
                stmt.query_map(params![ctx.scope.project, rel_prefix, rel_prefix_hi], map_row)
            };
            if let Ok(rows) = rows_res {
                for (p, rel, ext, size, mtime, last_open) in rows.flatten() {
                    let rest = if rel_prefix.is_empty() {
                        rel.as_str()
                    } else {
                        match rel.strip_prefix(&rel_prefix) {
                            Some(r) => r,
                            None => continue,
                        }
                    };
                    if let Some((sub_dir, after_sub)) = rest.split_once('/') {
                        if !sub_dir.starts_with('.') {
                            let direct_child = after_sub.split('/').next().unwrap_or("");
                            if !direct_child.is_empty() && !direct_child.starts_with('.') {
                                subfolder_children
                                    .entry(sub_dir.to_lowercase())
                                    .or_default()
                                    .insert(direct_child.to_lowercase());
                            }
                        }
                    } else {
                        indexed_by_path.insert(path_cmp_key(&p), (ext, size, mtime, last_open));
                    }
                }
            }
        }
    }
    let mut items: Vec<ExplorerItem> = Vec::new();
    let rd = std::fs::read_dir(&dir)?;
    for entry in rd.flatten() {
        let name = entry.file_name().to_string_lossy().to_string();
        if name.starts_with('.') {
            continue;
        }
        let ft = match entry.file_type() {
            Ok(ft) => ft,
            Err(_) => continue,
        };
        // `dir` is already canonical from `resolve_rel_dir_in_project`; avoid per-entry `canonicalize`.
        let abs = dir.join(entry.file_name());
        let abs_str = abs.to_string_lossy().to_string();
        let rel = if norm_rel.is_empty() {
            name.clone()
        } else {
            format!("{norm_rel}/{name}")
        };
        let meta = entry.metadata().ok();
        let is_dir = ft.is_dir();
        let mut item = ExplorerItem::blank(
            abs_str.clone(),
            rel.clone(),
            name.clone(),
            if is_dir { "folder" } else { "file" },
            is_dir,
        );
        item.folder_path = norm_rel.clone();
        if is_dir {
            item.children_count = subfolder_children
                .get(&name.to_lowercase())
                .map(|s| s.len() as u32)
                .unwrap_or(0);
        } else if let Some((db_ext, size, mtime, last_open)) =
            indexed_by_path.get(&path_cmp_key(&abs_str))
        {
            item.indexed = true;
            item.ext = if db_ext.is_empty() {
                ext_with_dot(&abs)
            } else {
                full_ext(db_ext)
            };
            item.size = (*size).max(0) as u64;
            item.mtime = Some(*mtime);
            item.last_open = last_open.clone();
        } else {
            item.ext = ext_with_dot(&abs);
        }
        enrich_item(&ctx, &mut item, is_dir, meta.as_ref());
        items.push(item);
    }
    sort_items(&mut items, sort_col, sort_desc);
    Ok(items)
}

fn sort_items(items: &mut [ExplorerItem], sort_col: &str, sort_desc: bool) {
    items.sort_by(|a, b| {
        // Folders always first.
        if a.is_dir != b.is_dir {
            return if a.is_dir {
                std::cmp::Ordering::Less
            } else {
                std::cmp::Ordering::Greater
            };
        }
        let ord = match sort_col {
            "size" => a.size.cmp(&b.size),
            "mtime" | "modified" => {
                let am = a.mtime.unwrap_or(0.0);
                let bm = b.mtime.unwrap_or(0.0);
                am.partial_cmp(&bm).unwrap_or(std::cmp::Ordering::Equal)
            }
            "opened" | "lastOpen" => a
                .last_open
                .clone()
                .unwrap_or_default()
                .cmp(&b.last_open.clone().unwrap_or_default()),
            "type" | "ext" => a.ext.cmp(&b.ext),
            "relativePath" | "rel" => a.rel.to_lowercase().cmp(&b.rel.to_lowercase()),
            _ => a.name.to_lowercase().cmp(&b.name.to_lowercase()),
        };
        let ord = if sort_desc { ord.reverse() } else { ord };
        if ord == std::cmp::Ordering::Equal {
            a.name
                .to_lowercase()
                .cmp(&b.name.to_lowercase())
                .then_with(|| a.path.cmp(&b.path))
        } else {
            ord
        }
    });
}

fn list_project_files(
    conn: &Connection,
    ctx: &ProjectContext,
    limit: usize,
) -> CoreResult<Vec<ExplorerItem>> {
    let mut stmt = conn.prepare(
        "SELECT path, rel, name, ext, size, mtime, last_open FROM files WHERE project=?1 \
         ORDER BY lower(rel), path LIMIT ?2",
    )?;
    type Row = (
        String,
        String,
        String,
        String,
        i64,
        f64,
        Option<String>,
    );
    let rows: Vec<Row> = stmt
        .query_map(params![ctx.scope.project, limit as i64], |r| {
            Ok((
                r.get::<_, String>(0)?,
                r.get::<_, Option<String>>(1)?.unwrap_or_default(),
                r.get::<_, Option<String>>(2)?.unwrap_or_default(),
                r.get::<_, Option<String>>(3)?.unwrap_or_default(),
                r.get::<_, Option<i64>>(4)?.unwrap_or(0),
                r.get::<_, Option<f64>>(5)?.unwrap_or(0.0),
                r.get::<_, Option<String>>(6)?,
            ))
        })?
        .flatten()
        .collect();
    let mut items = Vec::with_capacity(rows.len());
    for (path, rel, name, ext, size, mtime, last_open) in rows {
        let mut item = ExplorerItem::blank(path.clone(), rel.clone(), name, "file", false);
        item.folder_path = parent_rel(&rel);
        item.ext = full_ext(&ext);
        item.size = size.max(0) as u64;
        item.mtime = Some(mtime);
        item.last_open = last_open;
        item.indexed = true;
        enrich_item(ctx, &mut item, false, None);
        items.push(item);
    }
    Ok(items)
}

fn list_favorites(
    conn: &Connection,
    ctx: &ProjectContext,
) -> CoreResult<Vec<ExplorerItem>> {
    let mut stmt = conn.prepare(
        "SELECT v.path, v.kind FROM favorites v WHERE v.project=?1 AND v.kind IN ('file','folder') \
         ORDER BY v.created DESC, v.rowid DESC",
    )?;
    let rows: Vec<(String, String)> = stmt
        .query_map(params![ctx.scope.project], |r| {
            Ok((
                r.get::<_, String>(0)?,
                r.get::<_, Option<String>>(1)?.unwrap_or_default(),
            ))
        })?
        .flatten()
        .collect();
    let mut items = Vec::new();
    for (path, kind) in rows {
        if path.trim().is_empty() {
            continue;
        }
        let abs = clean_abs_lossy(Path::new(&path));
        let abs_str = abs.to_string_lossy().to_string();
        let inside = is_within(&ctx.scope.root, &abs);
        let rel = if inside {
            crate::file_ops::rel_posix(&ctx.scope.root, &abs)
        } else {
            String::new()
        };
        let name = abs
            .file_name()
            .map(|n| n.to_string_lossy().to_string())
            .unwrap_or_else(|| path.clone());
        let meta = std::fs::metadata(&abs).ok();
        let is_dir = kind == "folder" || meta.as_ref().map(|m| m.is_dir()).unwrap_or(false);
        let mut item = ExplorerItem::blank(
            abs_str.clone(),
            rel.clone(),
            name,
            if is_dir { "folder" } else { "file" },
            is_dir,
        );
        item.folder_path = parent_rel(&rel);
        if is_dir {
            item.children_count = dir_children_count(&abs);
        } else {
            item.ext = ext_with_dot(&abs);
            if let Some((_r, _n, db_ext, _e4, size, mtime, last_open)) =
                lookup_file_row(conn, &abs_str)?
            {
                item.indexed = true;
                if !db_ext.is_empty() {
                    item.ext = full_ext(&db_ext);
                }
                item.size = size.max(0) as u64;
                item.mtime = Some(mtime);
                item.last_open = last_open;
            }
        }
        enrich_item(ctx, &mut item, is_dir, meta.as_ref());
        item.favorite = true;
        items.push(item);
    }
    Ok(items)
}

fn list_opened(
    conn: &Connection,
    ctx: &ProjectContext,
) -> CoreResult<Vec<ExplorerItem>> {
    let mut stmt = conn.prepare(
        "SELECT f.path, f.rel, f.name, f.ext, f.size, f.mtime, f.last_open, \
                MAX(h.opened_at) AS last_op, MAX(h.id) AS last_id \
         FROM file_open_history h \
         JOIN files f ON f.path=h.path AND f.project=h.project \
         WHERE h.project=?1 \
         GROUP BY f.path \
         ORDER BY MAX(h.opened_at) DESC, MAX(h.id) DESC LIMIT 500",
    )?;
    type Row = (
        String,
        String,
        String,
        String,
        i64,
        f64,
        Option<String>,
        Option<String>,
    );
    let rows: Vec<Row> = stmt
        .query_map(params![ctx.scope.project], |r| {
            Ok((
                r.get::<_, String>(0)?,
                r.get::<_, Option<String>>(1)?.unwrap_or_default(),
                r.get::<_, Option<String>>(2)?.unwrap_or_default(),
                r.get::<_, Option<String>>(3)?.unwrap_or_default(),
                r.get::<_, Option<i64>>(4)?.unwrap_or(0),
                r.get::<_, Option<f64>>(5)?.unwrap_or(0.0),
                r.get::<_, Option<String>>(6)?,
                r.get::<_, Option<String>>(7)?,
            ))
        })?
        .flatten()
        .collect();
    let mut items = Vec::with_capacity(rows.len());
    for (path, rel, name, ext, size, mtime, last_open, last_op) in rows {
        let mut item = ExplorerItem::blank(path.clone(), rel.clone(), name, "file", false);
        item.folder_path = parent_rel(&rel);
        item.ext = full_ext(&ext);
        item.size = size.max(0) as u64;
        item.mtime = Some(mtime);
        item.last_open = last_op.or(last_open);
        item.indexed = true;
        enrich_item(ctx, &mut item, false, None);
        items.push(item);
    }
    Ok(items)
}

fn list_added(
    conn: &Connection,
    ctx: &ProjectContext,
) -> CoreResult<Vec<ExplorerItem>> {
    let cutoff = crate::db::stamp_from_unix((chrono::Local::now().timestamp() - 30 * 86_400).max(0));
    let mut stmt = conn.prepare(
        "SELECT f.path, f.rel, f.name, f.ext, f.size, f.mtime, MAX(a.occurred_at) AS added_at, MAX(a.id) AS max_id \
         FROM activity_log a JOIN files f ON f.path=a.path AND f.project=a.project \
         WHERE a.project=?1 AND a.action='إضافة ملف' AND a.occurred_at>=?2 \
         GROUP BY f.path ORDER BY MAX(a.id) DESC LIMIT 500",
    )?;
    type Row = (
        String,
        String,
        String,
        String,
        i64,
        f64,
        Option<String>,
    );
    let rows: Vec<Row> = stmt
        .query_map(params![ctx.scope.project, cutoff], |r| {
            Ok((
                r.get::<_, String>(0)?,
                r.get::<_, Option<String>>(1)?.unwrap_or_default(),
                r.get::<_, Option<String>>(2)?.unwrap_or_default(),
                r.get::<_, Option<String>>(3)?.unwrap_or_default(),
                r.get::<_, Option<i64>>(4)?.unwrap_or(0),
                r.get::<_, Option<f64>>(5)?.unwrap_or(0.0),
                r.get::<_, Option<String>>(6)?,
            ))
        })?
        .flatten()
        .collect();
    let mut items = Vec::with_capacity(rows.len());
    for (path, rel, name, ext, size, mtime, added_at) in rows {
        let mut item = ExplorerItem::blank(path.clone(), rel.clone(), name, "file", false);
        item.folder_path = parent_rel(&rel);
        item.ext = full_ext(&ext);
        item.size = size.max(0) as u64;
        item.mtime = Some(mtime);
        item.indexed = true;
        item.added_at = added_at;
        enrich_item(ctx, &mut item, false, None);
        items.push(item);
    }
    Ok(items)
}

fn list_changes(
    conn: &Connection,
    ctx: &ProjectContext,
    date: Option<&str>,
) -> CoreResult<Vec<ExplorerItem>> {
    let date = date.map(|d| d.trim().to_string()).filter(|d| !d.is_empty());
    let mut items = Vec::new();
    let mut push_row = |id: i64, action: String, details: String, path: Option<String>, occurred_at: String| {
        let p = path.unwrap_or_default();
        let name = action.clone();
        let mut item = ExplorerItem::blank(String::new(), String::new(), name, "activity", false);
        item.id = format!("activity:{id}");
        item.path = p.clone();
        item.activity_id = Some(id);
        item.action = Some(action);
        item.details = Some(details);
        item.occurred_at = Some(occurred_at.clone());
        item.last_open = Some(occurred_at);
        if !p.is_empty() {
            let parent = Path::new(&p)
                .parent()
                .map(|d| d.to_string_lossy().to_string())
                .unwrap_or_default();
            item.folder_path = parent;
        }
        items.push(item);
    };
    if let Some(d) = date {
        let mut stmt = conn.prepare(
            "SELECT id, action, details, path, occurred_at FROM activity_log \
             WHERE project=?1 AND substr(occurred_at,1,10)=?2 ORDER BY id DESC LIMIT 2000",
        )?;
        let rows = stmt.query_map(params![ctx.scope.project, d], |r| {
            Ok((
                r.get::<_, i64>(0)?,
                r.get::<_, String>(1)?,
                r.get::<_, String>(2)?,
                r.get::<_, Option<String>>(3)?,
                r.get::<_, String>(4)?,
            ))
        })?;
        for row in rows.flatten() {
            push_row(row.0, row.1, row.2, row.3, row.4);
        }
    } else {
        let mut stmt = conn.prepare(
            "SELECT id, action, details, path, occurred_at FROM activity_log \
             WHERE project=?1 ORDER BY id DESC LIMIT 2000",
        )?;
        let rows = stmt.query_map(params![ctx.scope.project], |r| {
            Ok((
                r.get::<_, i64>(0)?,
                r.get::<_, String>(1)?,
                r.get::<_, String>(2)?,
                r.get::<_, Option<String>>(3)?,
                r.get::<_, String>(4)?,
            ))
        })?;
        for row in rows.flatten() {
            push_row(row.0, row.1, row.2, row.3, row.4);
        }
    }
    Ok(items)
}

fn list_recycle_bin(
    conn: &Connection,
    ctx: &ProjectContext,
) -> CoreResult<Vec<ExplorerItem>> {
    let mut stmt = conn.prepare(
        "SELECT original_path, bin_path, deleted_at FROM recycle_bin WHERE project=?1 \
         ORDER BY deleted_at DESC, id DESC",
    )?;
    let rows: Vec<(String, String, String)> = stmt
        .query_map(params![ctx.scope.project], |r| {
            Ok((
                r.get::<_, Option<String>>(0)?.unwrap_or_default(),
                r.get::<_, Option<String>>(1)?.unwrap_or_default(),
                r.get::<_, Option<String>>(2)?.unwrap_or_default(),
            ))
        })?
        .flatten()
        .collect();
    let mut items = Vec::new();
    for (orig, bin, deleted_at) in rows {
        if bin.trim().is_empty() {
            continue;
        }
        let bin_path = PathBuf::from(&bin);
        if !bin_path.exists() {
            continue;
        }
        let meta = match std::fs::metadata(&bin_path) {
            Ok(m) => m,
            Err(_) => continue,
        };
        let is_dir = meta.is_dir();
        let orig_path = PathBuf::from(&orig);
        let name = orig_path
            .file_name()
            .map(|n| n.to_string_lossy().to_string())
            .unwrap_or_else(|| orig.clone());
        let ext = if is_dir { String::new() } else { ext_with_dot(&orig_path) };
        let mut item = ExplorerItem::blank(
            bin.clone(),
            name.clone(),
            name,
            "recycle_item",
            is_dir,
        );
        item.ext = ext;
        item.size = if is_dir { 0 } else { meta.len() };
        item.mtime = unix_mtime(&meta);
        item.last_open = Some(deleted_at.clone());
        item.deleted_at = Some(deleted_at);
        item.original_path = Some(orig.clone());
        item.folder_path = orig_path
            .parent()
            .map(|d| d.to_string_lossy().to_string())
            .unwrap_or_default();
        if is_dir {
            item.children_count = dir_children_count(&bin_path);
        }
        items.push(item);
    }
    Ok(items)
}

fn list_specialty(
    conn: &Connection,
    ctx: &ProjectContext,
    tag: &str,
) -> CoreResult<Vec<ExplorerItem>> {
    let mut rels: BTreeSet<String> = BTreeSet::new();
    {
        let mut stmt = conn.prepare(
            "SELECT DISTINCT path FROM folder_tags WHERE project=?1 AND tag=?2 ORDER BY path",
        )?;
        let rows = stmt.query_map(params![ctx.scope.project, tag], |r| {
            r.get::<_, Option<String>>(0)
        })?;
        for row in rows.flatten().flatten() {
            rels.insert(row);
        }
    }
    let mut items = Vec::new();
    for rel in rels {
        let full = if rel.is_empty() || rel == "." {
            ctx.scope.root.clone()
        } else {
            let cand = ctx
                .scope
                .root
                .join(rel.replace('/', std::path::MAIN_SEPARATOR_STR));
            let clean = clean_abs_lossy(&cand);
            if !is_within(&ctx.scope.root, &clean) {
                continue;
            }
            clean
        };
        if !full.is_dir() {
            continue;
        }
        let meta = std::fs::metadata(&full).ok();
        let rel_out = if rel == "." { String::new() } else { rel };
        let name = full
            .file_name()
            .map(|n| n.to_string_lossy().to_string())
            .unwrap_or_else(|| ctx.scope.project.clone());
        let mut item = ExplorerItem::blank(
            full.to_string_lossy().to_string(),
            rel_out.clone(),
            name,
            "folder",
            true,
        );
        item.folder_path = parent_rel(&rel_out);
        item.children_count = dir_children_count(&full);
        let all_tags: Vec<String> = ctx.folder_tags.get(&rel_out).cloned().unwrap_or_default();
        item.tags = all_tags.clone();
        item.specialties = all_tags;
        if let Some(m) = meta.as_ref() {
            item.mtime = unix_mtime(m);
        }
        item.favorite = ctx.favorites.contains(&item.path.to_lowercase());
        items.push(item);
    }
    Ok(items)
}

/// Unified collection query used by the explorer.
/// `collection`: `files` | `favorites` | `opened` | `added` | `changes` |
/// `recycle_bin` | `specialty:<tag>`.
/// For `files`, `scope` is `folder` (default) or `project`.
#[allow(clippy::too_many_arguments)]
pub fn list_collection_items(
    conn: &Connection,
    log_root: &Path,
    project: &str,
    collection: &str,
    current_rel: Option<&str>,
    scope: Option<&str>,
    date: Option<&str>,
    limit: Option<usize>,
) -> CoreResult<Vec<ExplorerItem>> {
    let coll = collection.trim();
    if coll == "files" {
        let sc = scope.unwrap_or("folder");
        if sc.eq_ignore_ascii_case("project") {
            let ctx = load_context(conn, project, log_root)?;
            return list_project_files(conn, &ctx, limit.unwrap_or(20_000).clamp(1, 100_000));
        }
        return list_directory(
            conn,
            log_root,
            project,
            current_rel.unwrap_or(""),
            "name",
            false,
        );
    }
    let ctx = load_context(conn, project, log_root)?;
    match coll {
        "favorites" => list_favorites(conn, &ctx),
        "opened" => list_opened(conn, &ctx),
        "added" => list_added(conn, &ctx),
        "changes" => list_changes(conn, &ctx, date),
        "recycle_bin" => list_recycle_bin(conn, &ctx),
        other if other.starts_with("specialty:") => {
            let tag = other["specialty:".len()..].trim();
            if tag.is_empty() {
                return Ok(Vec::new());
            }
            list_specialty(conn, &ctx, tag)
        }
        _ => Ok(Vec::new()),
    }
}

// ---------------------------------------------------------------------------
// Linked files + preview details
// ---------------------------------------------------------------------------

struct LinkedComputation {
    files: Vec<RelatedFile>,
    counts: RelatedCounts,
    trees: Vec<RelatedTreeRef>,
}

fn compute_linked(
    conn: &Connection,
    root: &Path,
    project: &str,
    target_abs: &Path,
    target_rel: &str,
) -> CoreResult<LinkedComputation> {
    let project_key = project.to_lowercase();
    let tree_rows: Vec<(String, String)> = conn
        .prepare("SELECT tree_id, name FROM relation_trees WHERE lower(project)=?1 ORDER BY updated_at DESC, created_at DESC")?
        .query_map(params![project_key], |r| {
            Ok((
                r.get::<_, String>(0)?,
                r.get::<_, Option<String>>(1)?.unwrap_or_default(),
            ))
        })?
        .flatten()
        .collect();
    if tree_rows.is_empty() {
        return Ok(LinkedComputation {
            files: Vec::new(),
            counts: RelatedCounts::default(),
            trees: Vec::new(),
        });
    }
    let tree_names: HashMap<String, String> = tree_rows.iter().cloned().collect();
    let tree_ids: Vec<String> = tree_rows.iter().map(|(id, _)| id.clone()).collect();

    struct NodeInfo {
        resolved: PathBuf,
        rel_path: String,
    }
    let mut nodes: HashMap<String, NodeInfo> = HashMap::new();
    let mut matching: HashSet<String> = HashSet::new();
    let target_key = path_cmp_key(&target_abs.to_string_lossy());
    let target_rel_low = target_rel.to_lowercase();

    for tid in &tree_ids {
        let mut stmt = conn.prepare(
            "SELECT node_id, file_path, rel_path FROM relation_nodes WHERE tree_id=?1",
        )?;
        let rows = stmt.query_map(params![tid], |r| {
            Ok((
                r.get::<_, String>(0)?,
                r.get::<_, Option<String>>(1)?.unwrap_or_default(),
                r.get::<_, Option<String>>(2)?.unwrap_or_default(),
            ))
        })?;
        for row in rows.flatten() {
            let resolved = resolve_node_path(root, &row.1, &row.2);
            let n_key = path_cmp_key(&resolved.to_string_lossy());
            let n_rel_low = row.2.to_lowercase();
            if n_key == target_key || (!target_rel_low.is_empty() && n_rel_low == target_rel_low) {
                matching.insert(row.0.clone());
            }
            nodes.insert(
                row.0.clone(),
                NodeInfo {
                    resolved,
                    rel_path: row.2.clone(),
                },
            );
        }
    }
    if matching.is_empty() {
        return Ok(LinkedComputation {
            files: Vec::new(),
            counts: RelatedCounts::default(),
            trees: Vec::new(),
        });
    }

    struct EdgeRow {
        tree_id: String,
        source_id: String,
        target_id: String,
        relation_type: String,
    }
    let mut edges: Vec<EdgeRow> = Vec::new();
    for tid in &tree_ids {
        let mut stmt = conn.prepare(
            "SELECT source_id, target_id, relation_type FROM relation_edges WHERE tree_id=?1",
        )?;
        let rows = stmt.query_map(params![tid], |r| {
            Ok(EdgeRow {
                tree_id: tid.clone(),
                source_id: r.get::<_, String>(0)?,
                target_id: r.get::<_, String>(1)?,
                relation_type: r
                    .get::<_, Option<String>>(2)?
                    .filter(|s| !s.is_empty())
                    .unwrap_or_else(|| "مرتبط بـ".into()),
            })
        })?;
        edges.extend(rows.flatten());
    }

    let mut seen_paths: HashSet<String> = HashSet::new();
    seen_paths.insert(target_key);
    let mut files: Vec<RelatedFile> = Vec::new();
    let mut tree_refs: BTreeMap<String, String> = BTreeMap::new();
    let mut incoming = 0usize;
    let mut outgoing = 0usize;

    for edge in &edges {
        let src_match = matching.contains(&edge.source_id);
        let dst_match = matching.contains(&edge.target_id);
        if !src_match && !dst_match {
            continue;
        }
        let (other_id, direction) = if src_match {
            (&edge.target_id, "outgoing")
        } else {
            (&edge.source_id, "incoming")
        };
        let Some(other) = nodes.get(other_id) else {
            continue;
        };
        if !other.resolved.is_file() && !other.resolved.is_dir() {
            continue;
        }
        let other_key = path_cmp_key(&other.resolved.to_string_lossy());
        if seen_paths.contains(&other_key) {
            // Still keep tree reference for the related tree jump box.
            tree_refs
                .entry(edge.tree_id.clone())
                .or_insert_with(|| tree_names.get(&edge.tree_id).cloned().unwrap_or_default());
            continue;
        }
        seen_paths.insert(other_key);
        if direction == "incoming" {
            incoming += 1;
        } else {
            outgoing += 1;
        }
        let rel = if is_within(root, &other.resolved) {
            crate::file_ops::rel_posix(root, &other.resolved)
        } else {
            other.rel_path.clone()
        };
        let name = other
            .resolved
            .file_name()
            .map(|n| n.to_string_lossy().to_string())
            .unwrap_or_default();
        files.push(RelatedFile {
            path: other.resolved.to_string_lossy().to_string(),
            name,
            rel,
            relation_type: edge.relation_type.clone(),
            tree_id: edge.tree_id.clone(),
            tree_name: tree_names.get(&edge.tree_id).cloned().unwrap_or_default(),
            direction: direction.to_string(),
            exists: true,
        });
        tree_refs
            .entry(edge.tree_id.clone())
            .or_insert_with(|| tree_names.get(&edge.tree_id).cloned().unwrap_or_default());
    }

    let trees: Vec<RelatedTreeRef> = tree_refs
        .into_iter()
        .map(|(tree_id, tree_name)| RelatedTreeRef { tree_id, tree_name })
        .collect();
    Ok(LinkedComputation {
        counts: RelatedCounts {
            incoming,
            outgoing,
            total: files.len(),
        },
        files,
        trees,
    })
}

fn printable_ext(ext: &str) -> bool {
    matches!(
        ext,
        ".pdf"
            | ".png"
            | ".jpg"
            | ".jpeg"
            | ".bmp"
            | ".gif"
            | ".tif"
            | ".tiff"
            | ".txt"
            | ".md"
            | ".csv"
            | ".doc"
            | ".docx"
            | ".xls"
            | ".xlsx"
            | ".dwg"
            | ".dxf"
    )
}

fn image_ext(ext: &str) -> bool {
    matches!(
        ext,
        ".png" | ".jpg" | ".jpeg" | ".bmp" | ".gif" | ".webp" | ".tif" | ".tiff"
    )
}

fn text_ext(ext: &str) -> bool {
    matches!(
        ext,
        ".txt"
            | ".md"
            | ".markdown"
            | ".json"
            | ".log"
            | ".xml"
            | ".yml"
            | ".yaml"
            | ".ini"
            | ".cfg"
            | ".conf"
            | ".toml"
            | ".rs"
            | ".ts"
            | ".tsx"
            | ".js"
            | ".jsx"
            | ".mjs"
            | ".cjs"
            | ".py"
            | ".css"
            | ".scss"
            | ".less"
            | ".html"
            | ".htm"
            | ".sql"
            | ".bat"
            | ".cmd"
            | ".ps1"
            | ".sh"
            | ".c"
            | ".cpp"
            | ".h"
            | ".hpp"
            | ".cs"
            | ".java"
            | ".go"
            | ".rb"
            | ".php"
    )
}

fn excel_ext(ext: &str) -> bool {
    matches!(
        ext,
        ".xlsx" | ".xlsm" | ".xls" | ".xlsb" | ".ods" | ".csv" | ".tsv"
    )
}

fn word_ext(ext: &str) -> bool {
    matches!(ext, ".docx" | ".doc" | ".rtf" | ".odt")
}

fn video_ext(ext: &str) -> bool {
    matches!(
        ext,
        ".mp4"
            | ".webm"
            | ".mov"
            | ".m4v"
            | ".mkv"
            | ".avi"
            | ".wmv"
            | ".flv"
            | ".ts"
            | ".mpg"
            | ".mpeg"
            | ".3gp"
    )
}

fn streamable_video_ext(ext: &str) -> bool {
    matches!(ext, ".mp4" | ".webm" | ".mov" | ".m4v")
}

fn archive_ext(ext: &str) -> bool {
    matches!(
        ext,
        ".zip" | ".rar" | ".7z" | ".tar" | ".gz" | ".tgz" | ".bz2" | ".xz" | ".tbz2" | ".txz" | ".jar" | ".apk" | ".epub"
    ) || ext.ends_with(".tar.gz")
}

pub fn get_item_preview(
    conn: &Connection,
    log_root: &Path,
    project: &str,
    raw_path: &str,
) -> CoreResult<PreviewDetails> {
    let scope = project_scope(project, log_root)?;
    let candidate = if Path::new(raw_path).is_absolute() {
        PathBuf::from(raw_path)
    } else {
        scope.root.join(raw_path.trim_start_matches(['/', '\\']).replace('/', std::path::MAIN_SEPARATOR_STR))
    };
    if !candidate.exists() {
        return Err(CoreError::Other(format!("العنصر غير موجود: {raw_path}")));
    }
    let abs = clean_abs(&candidate);
    let inside_project = is_within(&scope.root, &abs)
        && path_cmp_key(&abs.to_string_lossy()) != path_cmp_key(&scope.root.to_string_lossy());

    let ctx = load_context(conn, project, log_root)?;
    let mut item = build_item_for_path(conn, &ctx, &abs)?;
    if !inside_project {
        item.kind = "recycle_item".into();
    }
    let meta = std::fs::metadata(&abs).ok();
    let is_dir = meta.as_ref().map(|m| m.is_dir()).unwrap_or(false);
    let ext = item.ext.to_lowercase();
    let abs_str = abs.to_string_lossy().to_string();

    let linked = if inside_project {
        compute_linked(conn, &scope.root, &scope.project, &abs, &item.rel)?
    } else {
        LinkedComputation {
            files: Vec::new(),
            counts: RelatedCounts::default(),
            trees: Vec::new(),
        }
    };

    let mut activity_history: Vec<ActivityRow> = Vec::new();
    {
        let mut stmt = conn.prepare(
            "SELECT id, action, details, coalesce(path,''), occurred_at FROM activity_log \
             WHERE project=?1 AND lower(coalesce(path,''))=lower(?2) ORDER BY id DESC LIMIT 12",
        )?;
        let rows = stmt.query_map(params![scope.project, abs_str], |r| {
            Ok(ActivityRow {
                id: r.get(0)?,
                action: r.get::<_, Option<String>>(1)?.unwrap_or_default(),
                details: r.get::<_, Option<String>>(2)?.unwrap_or_default(),
                path: r.get::<_, Option<String>>(3)?.unwrap_or_default(),
                occurred_at: r.get::<_, Option<String>>(4)?.unwrap_or_default(),
            })
        })?;
        activity_history.extend(rows.flatten());
    }

    let open_count: i64 = conn
        .query_row(
            "SELECT COUNT(*) FROM file_open_history WHERE project=?1 AND lower(path)=lower(?2)",
            params![scope.project, abs_str],
            |r| r.get(0),
        )
        .unwrap_or(0);
    let last_opened: Option<String> = conn
        .query_row(
            "SELECT MAX(opened_at) FROM file_open_history WHERE project=?1 AND lower(path)=lower(?2)",
            params![scope.project, abs_str],
            |r| r.get::<_, Option<String>>(0),
        )
        .optional()?
        .flatten()
        .or_else(|| item.last_open.clone());

    let folder_children = if is_dir {
        dir_children_count(&abs) as usize
    } else {
        0
    };

    Ok(PreviewDetails {
        is_cad: matches!(ext.as_str(), ".dwg" | ".dxf"),
        printable: printable_ext(&ext),
        can_preview_image: image_ext(&ext),
        can_preview_pdf: ext == ".pdf",
        can_preview_text: text_ext(&ext),
        can_preview_excel: excel_ext(&ext),
        can_preview_word: word_ext(&ext),
        can_preview_video: video_ext(&ext),
        video_streamable: streamable_video_ext(&ext),
        can_preview_archive: archive_ext(&ext),
        exists: true,
        inside_project,
        open_count,
        last_opened,
        folder_children,
        related_counts: linked.counts,
        related_files: linked.files,
        linked_trees: linked.trees,
        activity_history,
        item,
    })
}

// ---------------------------------------------------------------------------
// Project map
// ---------------------------------------------------------------------------

pub fn get_project_map(
    conn: &Connection,
    log_root: &Path,
    project: &str,
) -> CoreResult<ProjectMap> {
    let ctx = load_context(conn, project, log_root)?;
    let scope = &ctx.scope;

    struct FileFact {
        rel: String,
        size: i64,
        linked: bool,
    }
    let mut facts: Vec<FileFact> = Vec::new();
    {
        let mut stmt = conn.prepare(
            "SELECT path, rel, size FROM files WHERE project=?1",
        )?;
        let rows = stmt.query_map(params![scope.project], |r| {
            Ok((
                r.get::<_, String>(0)?,
                r.get::<_, Option<String>>(1)?.unwrap_or_default(),
                r.get::<_, Option<i64>>(2)?.unwrap_or(0),
            ))
        })?;
        for row in rows.flatten() {
            let linked = ctx.linked.contains(&path_cmp_key(&row.0));
            facts.push(FileFact {
                rel: row.1,
                size: row.2.max(0),
                linked,
            });
        }
    }

    let mut folder_rels: BTreeSet<String> = BTreeSet::new();
    for f in &facts {
        let parts: Vec<&str> = f.rel.split('/').collect();
        if parts.len() < 2 {
            continue;
        }
        let mut prefix = String::new();
        for part in &parts[..parts.len() - 1] {
            if part.is_empty() {
                continue;
            }
            if prefix.is_empty() {
                prefix = (*part).to_string();
            } else {
                prefix = format!("{prefix}/{part}");
            }
            folder_rels.insert(prefix.clone());
        }
    }
    for f in collect_project_folders_fast(conn, &scope.project, log_root)? {
        folder_rels.insert(f.rel);
    }

    #[derive(Default)]
    struct Agg {
        direct_files: i64,
        direct_size: i64,
        direct_linked: i64,
        file_count: i64,
        folder_count: i64,
        total_size: i64,
        linked_count: i64,
    }
    let mut aggs: HashMap<String, Agg> = HashMap::new();
    aggs.entry(String::new()).or_default();
    for rel in &folder_rels {
        aggs.entry(rel.clone()).or_default();
    }
    let mut total_size: i64 = 0;
    for f in &facts {
        total_size += f.size;
        {
            let root_agg = aggs.entry(String::new()).or_default();
            root_agg.file_count += 1;
            root_agg.total_size += f.size;
            if f.linked {
                root_agg.linked_count += 1;
            }
        }
        let parts: Vec<&str> = f.rel.split('/').collect();
        if parts.len() < 2 {
            let a = aggs.entry(String::new()).or_default();
            a.direct_files += 1;
            a.direct_size += f.size;
            if f.linked {
                a.direct_linked += 1;
            }
            continue;
        }
        let mut prefix = String::new();
        for (i, part) in parts[..parts.len() - 1].iter().enumerate() {
            if prefix.is_empty() {
                prefix = (*part).to_string();
            } else {
                prefix = format!("{prefix}/{part}");
            }
            let a = aggs.entry(prefix.clone()).or_default();
            a.file_count += 1;
            a.total_size += f.size;
            if f.linked {
                a.linked_count += 1;
            }
            if i == parts.len() - 2 {
                a.direct_files += 1;
                a.direct_size += f.size;
                if f.linked {
                    a.direct_linked += 1;
                }
            }
        }
    }
    // Folder counts: each folder counts descendants.
    for rel in &folder_rels {
        let prefix = format!("{rel}/");
        let descendants = folder_rels
            .iter()
            .filter(|other| other.starts_with(&prefix))
            .count() as i64;
        if let Some(a) = aggs.get_mut(rel) {
            a.folder_count = descendants;
        }
        let top = rel.split('/').next().unwrap_or("").to_string();
        if !top.is_empty() && top != *rel {
            if let Some(parent) = aggs.get_mut(&top) {
                parent.folder_count += 1;
            }
        } else if let Some(parent) = aggs.get_mut("") {
            parent.folder_count += 1;
        }
    }

    let mut nodes: Vec<ProjectMapNode> = Vec::new();
    let mut all_rels: Vec<String> = vec![String::new()];
    all_rels.extend(folder_rels.iter().cloned());
    for rel in all_rels {
        let agg = aggs.remove(&rel).unwrap_or_default();
        let name = if rel.is_empty() {
            scope.project.clone()
        } else {
            rel.rsplit('/').next().unwrap_or(&rel).to_string()
        };
        let depth = if rel.is_empty() {
            0
        } else {
            rel.split('/').count()
        };
        let tags = if rel.is_empty() {
            Vec::new()
        } else {
            let abs = clean_abs_lossy(&scope.root.join(rel.replace('/', std::path::MAIN_SEPARATOR_STR)));
            ctx.tags
                .get(&abs.to_string_lossy().to_lowercase())
                .cloned()
                .unwrap_or_default()
        };
        let specialties = ctx.folder_tags.get(&rel).cloned().unwrap_or_default();
        nodes.push(ProjectMapNode {
            rel,
            name,
            depth,
            file_count: agg.file_count,
            folder_count: agg.folder_count,
            total_size: agg.total_size,
            direct_files: agg.direct_files,
            tags,
            specialties,
            linked_count: agg.linked_count,
        });
    }
    nodes.sort_by(|a, b| {
        if a.rel.is_empty() {
            return std::cmp::Ordering::Less;
        }
        if b.rel.is_empty() {
            return std::cmp::Ordering::Greater;
        }
        a.rel.to_lowercase().cmp(&b.rel.to_lowercase())
    });

    let tags = project_tag_stats(conn, &scope.project, log_root)?;
    let specialties = folder_specialties_matrix(conn, &scope.project, log_root)?.specialties;

    Ok(ProjectMap {
        project: scope.project.clone(),
        root: scope.root_str.clone(),
        total_files: facts.len() as i64,
        total_folders: folder_rels.len() as i64,
        total_size,
        nodes,
        tags,
        specialties,
    })
}

// ---------------------------------------------------------------------------
// Explorer overview
// ---------------------------------------------------------------------------

pub fn get_explorer_overview(
    conn: &Connection,
    log_root: &Path,
    project: &str,
) -> CoreResult<ExplorerOverview> {
    let scope = project_scope(project, log_root)?;
    let (indexed_files, total_size_raw): (i64, i64) = conn.query_row(
        "SELECT COUNT(*), coalesce(SUM(size),0) FROM files WHERE project=?1",
        params![scope.project],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    let scan_done: bool = conn
        .query_row(
            "SELECT initial_scan_done FROM project_scan_state WHERE project=?1",
            params![scope.project],
            |r| r.get::<_, Option<i64>>(0),
        )
        .optional()?
        .flatten()
        .map(|v| v != 0)
        .unwrap_or(false);
    let relation_tree_count: i64 = conn
        .query_row(
            "SELECT COUNT(*) FROM relation_trees WHERE lower(project)=?1",
            params![scope.project.to_lowercase()],
            |r| r.get(0),
        )
        .unwrap_or(0);
    let folders = collect_project_folders_fast(conn, &scope.project, log_root)?;
    let tags = project_tag_stats(conn, &scope.project, log_root)?;
    let specialties = project_specialty_stats(conn, &scope.project)?;
    let view_state = load_view_state(conn, &scope.project)?;

    Ok(ExplorerOverview {
        project: scope.project,
        root: scope.root_str,
        indexed_files,
        total_size: total_size_raw.max(0),
        folder_count: folders.len() as i64,
        tags,
        specialties,
        folders,
        scan_done,
        relation_tree_count,
        view_state,
    })
}

// Re-export helper so the Tauri layer can validate paths consistently.
pub fn resolve_item(project: &str, log_root: &Path, raw: &str) -> CoreResult<(PathBuf, String)> {
    let scope = project_scope(project, log_root)?;
    resolve_existing_in_project(&scope, raw)
}
