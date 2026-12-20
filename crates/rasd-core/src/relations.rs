//! Related Files Dependency Trees — multi-tree CRUD, merged "All Trees" view,
//! atomic JSON snapshots in `APP_DATA_DIR/relations_backup/` and automatic
//! recovery from snapshots or legacy `file_links`.
//!
//! Schema (already part of the v0.46.5 SQLite database):
//! `relation_trees`, `relation_nodes`, `relation_edges`.

use crate::db::now_stamp;
use crate::file_ops::{safe_project_filename, save_project_relations_snapshot};
use crate::{CoreError, CoreResult};
use rusqlite::{params, Connection, OptionalExtension};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::{BTreeMap, HashMap, HashSet, VecDeque};
use std::path::{Component, Path, PathBuf};

/// Merged virtual tree id (read-only view across every tree in a project).
pub const ALL_TREES_ID: &str = "__all__";
pub const DEFAULT_LAYOUT: &str = "vertical";
pub const DEFAULT_RELATION_TYPE: &str = "مرتبط بـ";

/// The 7 v0.46.5 relation types stored verbatim in `relation_edges.relation_type`.
pub const RELATION_TYPES: [&str; 7] = [
    "مرتبط بـ",
    "يُحدّث",
    "مبني على",
    "مرفق مع",
    "يعتمد على",
    "مراجعة لـ",
    "مستخرج من",
];

/// Presentation metadata for one relation type (stable key + colour + label).
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct RelationTypeMeta {
    pub key: String,
    pub label: String,
    pub color: String,
}

/// Returns stable key / hex colour for a relation label.
pub fn relation_type_meta(label: &str) -> RelationTypeMeta {
    let trimmed = label.trim();
    let (key, color) = match trimmed {
        "يُحدّث" | "يحدث" => ("updates", "#38BDF8"),
        "مبني على" => ("based_on", "#A78BFA"),
        "مرفق مع" => ("attached_with", "#94A3B8"),
        "يعتمد على" => ("depends_on", "#F59E0B"),
        "مراجعة لـ" | "مراجعة ل" => ("review_of", "#F472B6"),
        "مستخرج من" => ("extracted_from", "#10B981"),
        _ => ("related", "#06B6D4"),
    };
    RelationTypeMeta {
        key: key.to_string(),
        label: if trimmed.is_empty() {
            DEFAULT_RELATION_TYPE.to_string()
        } else {
            trimmed.to_string()
        },
        color: color.to_string(),
    }
}

pub fn relation_types_catalog() -> Vec<RelationTypeMeta> {
    RELATION_TYPES.iter().map(|t| relation_type_meta(t)).collect()
}

/// DTO for one node in a relation tree.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct RelationNodeDto {
    pub node_id: String,
    pub tree_id: String,
    pub file_path: String,
    pub rel_path: String,
    pub abs_path: String,
    pub name: String,
    pub ext: String,
    pub kind: String,
    pub label: String,
    pub note: String,
    pub x: Option<f64>,
    pub y: Option<f64>,
    pub level: u32,
    pub missing: bool,
    pub size: Option<u64>,
    pub modified: Option<String>,
    pub in_count: u32,
    pub out_count: u32,
}

/// DTO for one directed relation edge.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct RelationEdgeDto {
    pub edge_id: String,
    pub tree_id: String,
    pub source_id: String,
    pub target_id: String,
    pub relation_type: String,
    pub note: String,
    pub color: Option<String>,
    /// Stable key: related | updates | based_on | attached_with | depends_on | review_of | extracted_from
    pub type_key: String,
    pub type_color: String,
}

/// DTO for a complete relation tree (or the merged `__all__` view).
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct RelationTreeDto {
    pub tree_id: String,
    pub project: String,
    pub name: String,
    pub description: String,
    pub root_node_id: Option<String>,
    pub layout_mode: String,
    pub created_at: String,
    pub updated_at: String,
    pub nodes: Vec<RelationNodeDto>,
    pub edges: Vec<RelationEdgeDto>,
    pub missing_count: u32,
    pub is_merged: bool,
}

/// Full state for the Related Files Tree view.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct RelationsViewDto {
    pub project: String,
    pub trees: Vec<RelationTreeDto>,
    pub merged: RelationTreeDto,
    pub relation_types: Vec<RelationTypeMeta>,
    pub recovered: RecoveryReport,
}

/// Result of an automatic recovery pass.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, Default)]
#[serde(rename_all = "camelCase")]
pub struct RecoveryReport {
    pub restored_trees: u32,
    pub restored_links: u32,
    pub source: String,
}

// ---------------------------------------------------------------------------
// Small helpers
// ---------------------------------------------------------------------------

fn new_id(prefix: &str) -> String {
    format!(
        "{}_{}_{:08x}",
        prefix,
        chrono::Utc::now().timestamp_millis(),
        rand::random::<u32>()
    )
}

fn fnv1a_hex(input: &str) -> String {
    let mut hash: u64 = 0xcbf2_9ce4_8422_2325;
    for b in input.as_bytes() {
        hash ^= *b as u64;
        hash = hash.wrapping_mul(0x0000_0100_0000_01b3);
    }
    format!("{hash:016x}")
}

fn root_for(project: &str, log_root: &Path) -> CoreResult<PathBuf> {
    let name = crate::projects::validate_project_name(project)?;
    // Match `file_ops::project_scope` canonical casing (8.3 short temp paths on
    // Windows resolve to their long form via `clean_abs`).
    Ok(crate::file_ops::clean_abs(&log_root.join(name)))
}

fn clean_abs(path: &Path) -> PathBuf {
    let mut out = PathBuf::new();
    for comp in path.components() {
        match comp {
            Component::CurDir => {}
            Component::ParentDir => {
                out.pop();
            }
            other => out.push(other.as_os_str()),
        }
    }
    out
}

fn to_posix(path: &str) -> String {
    path.replace('\\', "/")
}

fn strip_root_ci(abs: &Path, root: &Path) -> Option<String> {
    let abs_s = to_posix(&clean_abs(abs).to_string_lossy());
    let root_s = to_posix(&clean_abs(root).to_string_lossy());
    let abs_cmp = abs_s.trim_end_matches('/').to_lowercase();
    let root_cmp = root_s.trim_end_matches('/').to_lowercase();
    let prefix = format!("{root_cmp}/");
    if abs_cmp == root_cmp {
        return Some(String::new());
    }
    if abs_cmp.starts_with(&prefix) {
        let cut = root_s.trim_end_matches('/').len() + 1;
        return Some(abs_s[cut..].to_string());
    }
    None
}

/// Resolves a raw path into `(abs_path, rel_path_posix)`, rejecting anything
/// outside the project root.
fn resolve_in_project(root: &Path, raw: &str, must_exist: bool) -> CoreResult<(String, String)> {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return Err(CoreError::Other("File path is empty".into()));
    }
    if trimmed.contains('\0') {
        return Err(CoreError::Other("File path contains NUL".into()));
    }
    let raw_path = Path::new(trimmed);
    let candidate = if raw_path.is_absolute() {
        raw_path.to_path_buf()
    } else {
        root.join(trimmed.replace('/', std::path::MAIN_SEPARATOR_STR))
    };
    if must_exist && !candidate.is_file() {
        return Err(CoreError::Other(format!("File not found: {trimmed}")));
    }
    let abs = crate::file_ops::clean_abs(&candidate);
    let rel = strip_root_ci(&abs, root).ok_or_else(|| {
        CoreError::Other("File must be inside the project folder".to_string())
    })?;
    if rel.is_empty() {
        return Err(CoreError::Other("Path points at the project folder".into()));
    }
    Ok((abs.to_string_lossy().to_string(), rel))
}

fn resolve_node_abs(root: &Path, file_path: &str, rel_path: &str) -> PathBuf {
    let rel = rel_path.trim().replace('\\', "/");
    if !rel.is_empty() {
        return clean_abs(&root.join(rel.replace('/', std::path::MAIN_SEPARATOR_STR)));
    }
    let raw = file_path.trim();
    if raw.is_empty() {
        return PathBuf::new();
    }
    let p = Path::new(raw);
    if p.is_absolute() {
        clean_abs(p)
    } else {
        clean_abs(&root.join(raw.replace('/', std::path::MAIN_SEPARATOR_STR)))
    }
}

/// Maps a file extension to a short kind badge used by node cards.
pub fn file_kind(name: &str) -> String {
    let ext = name
        .rsplit('.')
        .next()
        .filter(|e| !e.eq_ignore_ascii_case(name))
        .unwrap_or("")
        .to_ascii_lowercase();
    let kind = match ext.as_str() {
        "dwg" | "dxf" => "CAD",
        "xlsx" | "xls" | "xlsm" | "xlsb" | "csv" | "ods" => "Excel",
        "pdf" => "PDF",
        "doc" | "docx" | "rtf" | "odt" => "Word",
        "png" | "jpg" | "jpeg" | "gif" | "bmp" | "webp" | "tif" | "tiff" => "Image",
        "txt" | "log" | "md" | "json" | "xml" | "ini" | "yaml" | "yml" => "Text",
        "ppt" | "pptx" | "pps" | "ppsx" => "Slides",
        _ => {
            if ext.is_empty() {
                "File"
            } else {
                return ext.to_ascii_uppercase();
            }
        }
    };
    kind.to_string()
}

fn file_extension(name: &str) -> String {
    name.rsplit('.')
        .next()
        .filter(|e| !e.eq_ignore_ascii_case(name))
        .unwrap_or("")
        .to_ascii_lowercase()
}

fn validate_relation_type(input: &str) -> CoreResult<String> {
    let trimmed = input.trim();
    if trimmed.is_empty() {
        return Ok(DEFAULT_RELATION_TYPE.to_string());
    }
    if RELATION_TYPES.contains(&trimmed) {
        return Ok(trimmed.to_string());
    }
    // Accept "مراجعة ل" without the trailing lam-alef ligature variant.
    for candidate in RELATION_TYPES {
        if candidate.replace('ـ', "").trim_end_matches([' ', 'ل', 'ـ']) == trimmed.trim_end_matches(' ') {
            return Ok(candidate.to_string());
        }
        if candidate.starts_with(trimmed) || trimmed.starts_with(candidate) {
            return Ok(candidate.to_string());
        }
    }
    Err(CoreError::Other(format!(
        "Unknown relation type: {trimmed}"
    )))
}

fn file_metadata(abs: &Path) -> (Option<u64>, Option<String>) {
    match std::fs::metadata(abs) {
        Ok(meta) if meta.is_file() => {
            let modified = meta
                .modified()
                .ok()
                .map(|t| {
                    let dt: chrono::DateTime<chrono::Local> = t.into();
                    dt.format("%Y-%m-%d %H:%M").to_string()
                });
            (Some(meta.len()), modified)
        }
        _ => (None, None),
    }
}

fn assign_levels(nodes: &mut [RelationNodeDto], edges: &[RelationEdgeDto], root: Option<&str>) {
    if nodes.is_empty() {
        return;
    }
    let index: HashMap<String, usize> = nodes
        .iter()
        .enumerate()
        .map(|(i, n)| (n.node_id.clone(), i))
        .collect();
    let mut adj: HashMap<String, Vec<String>> = HashMap::new();
    let mut in_deg: HashMap<String, u32> = nodes
        .iter()
        .map(|n| (n.node_id.clone(), 0u32))
        .collect();
    for e in edges {
        if !index.contains_key(&e.source_id) || !index.contains_key(&e.target_id) {
            continue;
        }
        adj.entry(e.source_id.clone())
            .or_default()
            .push(e.target_id.clone());
        *in_deg.entry(e.target_id.clone()).or_insert(0) += 1;
    }
    let mut levels: HashMap<String, u32> = HashMap::new();
    let root_id = root
        .filter(|r| index.contains_key(*r))
        .map(|s| s.to_string())
        .or_else(|| {
            nodes
                .iter()
                .find(|n| in_deg.get(&n.node_id).copied().unwrap_or(0) == 0)
                .map(|n| n.node_id.clone())
        })
        .or_else(|| nodes.first().map(|n| n.node_id.clone()));

    // BFS from the root: children sit one level below their parent.
    if let Some(rid) = root_id {
        let mut queue: VecDeque<(String, u32)> = VecDeque::new();
        queue.push_back((rid.clone(), 0));
        levels.insert(rid, 0);
        while let Some((cur, lvl)) = queue.pop_front() {
            if let Some(children) = adj.get(&cur) {
                for child in children {
                    if !levels.contains_key(child) {
                        levels.insert(child.clone(), lvl + 1);
                        queue.push_back((child.clone(), lvl + 1));
                    }
                }
            }
        }
    }
    // Unvisited components start at level 0 (their own root).
    for n in nodes.iter() {
        if !levels.contains_key(&n.node_id) {
            let mut queue: VecDeque<(String, u32)> = VecDeque::new();
            queue.push_back((n.node_id.clone(), 0));
            levels.insert(n.node_id.clone(), 0);
            while let Some((cur, lvl)) = queue.pop_front() {
                if let Some(children) = adj.get(&cur) {
                    for child in children {
                        if !levels.contains_key(child) {
                            levels.insert(child.clone(), lvl + 1);
                            queue.push_back((child.clone(), lvl + 1));
                        }
                    }
                }
            }
        }
    }
    for n in nodes.iter_mut() {
        n.level = levels.get(&n.node_id).copied().unwrap_or(0);
    }
}

// ---------------------------------------------------------------------------
// Snapshot save + auto recovery
// ---------------------------------------------------------------------------

/// Saves the atomic relation snapshot into `APP_DATA_DIR/relations_backup/<project>.json`.
pub fn save_snapshot(conn: &Connection, app_data_dir: &Path, project: &str) -> CoreResult<PathBuf> {
    save_project_relations_snapshot(conn, app_data_dir, project)
}

fn snapshot_path(app_data_dir: &Path, project: &str) -> PathBuf {
    app_data_dir
        .join("relations_backup")
        .join(format!("{}.json", safe_project_filename(project)))
}

fn project_has_trees(conn: &Connection, project: &str) -> CoreResult<bool> {
    let count: i64 = conn.query_row(
        "SELECT COUNT(*) FROM relation_trees WHERE lower(project)=lower(?1)",
        params![project],
        |r| r.get(0),
    )?;
    Ok(count > 0)
}

/// Automatic recovery for a project with zero relation trees:
/// 1. restores from `relations_backup/<project>.json` (Python snapshot format),
/// 2. otherwise migrates legacy `file_links` rows into a default tree.
pub fn recover_relations_if_needed(
    conn: &Connection,
    app_data_dir: &Path,
    project: &str,
) -> CoreResult<RecoveryReport> {
    if project_has_trees(conn, project)? {
        return Ok(RecoveryReport::default());
    }
    let path = snapshot_path(app_data_dir, project);
    if path.is_file() {
        if let Ok(text) = std::fs::read_to_string(&path) {
            if let Ok(Value::Array(items)) = serde_json::from_str::<Value>(&text) {
                let mut trees = 0u32;
                let mut links = 0u32;
                for item in &items {
                    let item_project = item
                        .get("project")
                        .and_then(|v| v.as_str())
                        .unwrap_or(project);
                    if !item_project.eq_ignore_ascii_case(project) {
                        continue;
                    }
                    if let Ok((_t, e)) = restore_tree_from_json(conn, project, item) {
                        trees += 1;
                        links += e;
                    }
                }
                if trees > 0 {
                    return Ok(RecoveryReport {
                        restored_trees: trees,
                        restored_links: links,
                        source: "snapshot".to_string(),
                    });
                }
            }
        }
    }
    let migrated = migrate_legacy_file_links(conn, project)?;
    if migrated.0 > 0 {
        return Ok(RecoveryReport {
            restored_trees: migrated.0,
            restored_links: migrated.1,
            source: "file_links".to_string(),
        });
    }
    Ok(RecoveryReport::default())
}

/// Restores one tree JSON object (Python snapshot schema v1). Returns (1, edge_count).
fn restore_tree_from_json(
    conn: &Connection,
    project: &str,
    item: &Value,
) -> CoreResult<(u32, u32)> {
    let tree_id = item
        .get("tree_id")
        .and_then(|v| v.as_str())
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty())
        .unwrap_or_else(|| new_id("tree"));
    let name = item
        .get("name")
        .and_then(|v| v.as_str())
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty())
        .unwrap_or_else(|| format!("شجرة {project}"));
    let description = item
        .get("description")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .to_string();
    let root_node_id = item
        .get("root_node_id")
        .and_then(|v| v.as_str())
        .map(|s| s.to_string());
    let layout_mode = item
        .get("layout_mode")
        .and_then(|v| v.as_str())
        .filter(|s| *s == "vertical" || *s == "horizontal")
        .unwrap_or(DEFAULT_LAYOUT)
        .to_string();
    let now = now_stamp();
    let created_at = item
        .get("created_at")
        .and_then(|v| v.as_str())
        .unwrap_or(&now)
        .to_string();
    let updated_at = item
        .get("updated_at")
        .and_then(|v| v.as_str())
        .unwrap_or(&now)
        .to_string();

    let tx = conn.unchecked_transaction()?;
    let inserted_tree = tx.execute(
        "INSERT OR IGNORE INTO relation_trees(tree_id, project, name, description, root_node_id, layout_mode, created_at, updated_at) \
         VALUES(?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8)",
        params![
            tree_id,
            project,
            name,
            description,
            root_node_id,
            layout_mode,
            created_at,
            updated_at
        ],
    )?;
    if inserted_tree == 0 {
        // Tree already present; nothing restored.
        tx.commit()?;
        return Ok((0, 0));
    }
    let mut node_count = 0u32;
    if let Some(nodes) = item.get("nodes").and_then(|v| v.as_array()) {
        for (i, n) in nodes.iter().enumerate() {
            let node_id = n
                .get("node_id")
                .and_then(|v| v.as_str())
                .map(|s| s.to_string())
                .unwrap_or_else(|| new_id("node"));
            let file_path = n
                .get("file_path")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .to_string();
            let rel_path = n
                .get("rel_path")
                .and_then(|v| v.as_str())
                .map(to_posix)
                .unwrap_or_default();
            if file_path.trim().is_empty() && rel_path.trim().is_empty() {
                continue;
            }
            let label = n.get("label").and_then(|v| v.as_str()).unwrap_or("");
            let note = n.get("note").and_then(|v| v.as_str()).unwrap_or("");
            let x = n.get("x").and_then(|v| v.as_f64());
            let y = n.get("y").and_then(|v| v.as_f64());
            let stored = tx.execute(
                "INSERT OR IGNORE INTO relation_nodes(node_id, tree_id, file_path, rel_path, label, note, x, y, created_at) \
                 VALUES(?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9)",
                params![
                    node_id,
                    tree_id,
                    file_path,
                    rel_path,
                    label,
                    note,
                    x,
                    y,
                    now
                ],
            )?;
            let _ = i;
            node_count += stored as u32;
        }
    }
    let mut edge_count = 0u32;
    if let Some(edges) = item.get("edges").and_then(|v| v.as_array()) {
        for e in edges {
            let edge_id = e
                .get("edge_id")
                .and_then(|v| v.as_str())
                .map(|s| s.to_string())
                .unwrap_or_else(|| new_id("edge"));
            let source_id = e.get("source_id").and_then(|v| v.as_str()).unwrap_or("");
            let target_id = e.get("target_id").and_then(|v| v.as_str()).unwrap_or("");
            if source_id.is_empty() || target_id.is_empty() || source_id == target_id {
                continue;
            }
            let relation_type = e
                .get("relation_type")
                .and_then(|v| v.as_str())
                .map(|s| validate_relation_type(s).unwrap_or_else(|_| DEFAULT_RELATION_TYPE.into()))
                .unwrap_or_else(|| DEFAULT_RELATION_TYPE.to_string());
            let note = e.get("note").and_then(|v| v.as_str()).unwrap_or("");
            let color = e.get("color").and_then(|v| v.as_str());
            let stored = tx.execute(
                "INSERT OR IGNORE INTO relation_edges(edge_id, tree_id, source_id, target_id, relation_type, note, color, created_at) \
                 VALUES(?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8)",
                params![edge_id, tree_id, source_id, target_id, relation_type, note, color, now],
            )?;
            edge_count += stored as u32;
        }
    }
    tx.commit()?;
    let _ = node_count;
    Ok((1, edge_count))
}

/// Migrates legacy `file_links(project, path1, path2)` rows into a real tree.
fn migrate_legacy_file_links(conn: &Connection, project: &str) -> CoreResult<(u32, u32)> {
    let mut stmt = conn.prepare(
        "SELECT path1, path2 FROM file_links WHERE lower(project)=lower(?1) ORDER BY path1, path2",
    )?;
    let rows: Vec<(String, String)> = stmt
        .query_map(params![project], |r| {
            Ok((
                r.get::<_, Option<String>>(0)?.unwrap_or_default(),
                r.get::<_, Option<String>>(1)?.unwrap_or_default(),
            ))
        })?
        .flatten()
        .filter(|(a, b)| !a.trim().is_empty() && !b.trim().is_empty() && a != b)
        .collect();
    if rows.is_empty() {
        return Ok((0, 0));
    }
    let tree_id = new_id("tree");
    let project_key = project.to_lowercase();
    let now = now_stamp();
    let tx = conn.unchecked_transaction()?;
    tx.execute(
        "INSERT INTO relation_trees(tree_id, project, name, description, root_node_id, layout_mode, created_at, updated_at) \
         VALUES(?1, ?2, ?3, ?4, NULL, ?5, ?6, ?7)",
        params![
            tree_id,
            project_key,
            format!("روابط الملفات — {project}"),
            "تم استرجاعها تلقائيًا من روابط الملفات القديمة",
            DEFAULT_LAYOUT,
            now,
            now
        ],
    )?;
    let mut node_ids: HashMap<String, String> = HashMap::new();
    let mut edge_count = 0u32;
    for (a, b) in &rows {
        for raw in [a, b] {
            let key = raw.to_lowercase();
            if let std::collections::hash_map::Entry::Vacant(e) = node_ids.entry(key) {
                let node_id = new_id("node");
                tx.execute(
                    "INSERT INTO relation_nodes(node_id, tree_id, file_path, rel_path, label, note, x, y, created_at) \
                     VALUES(?1, ?2, ?3, '', '', '', NULL, NULL, ?4)",
                    params![node_id, tree_id, raw, now],
                )?;
                e.insert(node_id);
            }
        }
        let src = node_ids[&a.to_lowercase()].clone();
        let dst = node_ids[&b.to_lowercase()].clone();
        if src == dst {
            continue;
        }
        let edge_id = new_id("edge");
        let inserted = tx.execute(
            "INSERT INTO relation_edges(edge_id, tree_id, source_id, target_id, relation_type, note, color, created_at) \
             VALUES(?1, ?2, ?3, ?4, ?5, '', NULL, ?6)",
            params![edge_id, tree_id, src, dst, DEFAULT_RELATION_TYPE, now],
        )?;
        edge_count += inserted as u32;
    }
    tx.commit()?;
    Ok((1, edge_count))
}

// ---------------------------------------------------------------------------
// Loading DTOs
// ---------------------------------------------------------------------------

fn load_edges(conn: &Connection, tree_id: &str) -> CoreResult<Vec<RelationEdgeDto>> {
    let mut stmt = conn.prepare(
        "SELECT edge_id, source_id, target_id, relation_type, note, color \
         FROM relation_edges WHERE tree_id=?1 ORDER BY created_at, edge_id",
    )?;
    let rows = stmt
        .query_map(params![tree_id], |r| {
            let relation_type: String = r
                .get::<_, Option<String>>(3)?
                .unwrap_or_else(|| DEFAULT_RELATION_TYPE.to_string());
            let meta = relation_type_meta(&relation_type);
            Ok(RelationEdgeDto {
                edge_id: r.get(0)?,
                tree_id: tree_id.to_string(),
                source_id: r.get(1)?,
                target_id: r.get(2)?,
                relation_type,
                note: r.get::<_, Option<String>>(4)?.unwrap_or_default(),
                color: r.get(5)?,
                type_key: meta.key,
                type_color: meta.color,
            })
        })?
        .flatten()
        .collect();
    Ok(rows)
}

fn load_nodes(
    conn: &Connection,
    tree_id: &str,
    root: &Path,
    edges: &[RelationEdgeDto],
) -> CoreResult<Vec<RelationNodeDto>> {
    let mut in_map: HashMap<&str, u32> = HashMap::new();
    let mut out_map: HashMap<&str, u32> = HashMap::new();
    for e in edges {
        *out_map.entry(e.source_id.as_str()).or_insert(0) += 1;
        *in_map.entry(e.target_id.as_str()).or_insert(0) += 1;
    }
    let mut stmt = conn.prepare(
        "SELECT node_id, file_path, rel_path, label, note, x, y \
         FROM relation_nodes WHERE tree_id=?1 ORDER BY created_at, node_id",
    )?;
    let mut nodes: Vec<RelationNodeDto> = stmt
        .query_map(params![tree_id], |r| {
            Ok((
                r.get::<_, String>(0)?,
                r.get::<_, Option<String>>(1)?.unwrap_or_default(),
                r.get::<_, Option<String>>(2)?.unwrap_or_default(),
                r.get::<_, Option<String>>(3)?.unwrap_or_default(),
                r.get::<_, Option<String>>(4)?.unwrap_or_default(),
                r.get::<_, Option<f64>>(5)?,
                r.get::<_, Option<f64>>(6)?,
            ))
        })?
        .flatten()
        .map(|(node_id, file_path, rel_path, label, note, x, y)| {
            let abs = resolve_node_abs(root, &file_path, &rel_path);
            let name = abs
                .file_name()
                .map(|n| n.to_string_lossy().to_string())
                .filter(|n| !n.is_empty())
                .unwrap_or_else(|| {
                    if rel_path.trim().is_empty() {
                        file_path.clone()
                    } else {
                        rel_path.clone()
                    }
                });
            let (size, modified) = file_metadata(&abs);
            let missing = !abs.is_file();
            RelationNodeDto {
                node_id: node_id.clone(),
                tree_id: tree_id.to_string(),
                name: name.clone(),
                ext: file_extension(&name),
                kind: file_kind(&name),
                file_path,
                rel_path,
                abs_path: abs.to_string_lossy().to_string(),
                label,
                note,
                x,
                y,
                level: 0,
                missing,
                size,
                modified,
                in_count: in_map.get(node_id.as_str()).copied().unwrap_or(0),
                out_count: out_map.get(node_id.as_str()).copied().unwrap_or(0),
            }
        })
        .collect();
    let root_id = conn
        .query_row(
            "SELECT root_node_id FROM relation_trees WHERE tree_id=?1",
            params![tree_id],
            |r| r.get::<_, Option<String>>(0),
        )
        .optional()?
        .flatten();
    assign_levels(&mut nodes, edges, root_id.as_deref());
    Ok(nodes)
}

fn load_tree(conn: &Connection, root: &Path, tree_id: &str, project: &str) -> CoreResult<RelationTreeDto> {
    let row = conn
        .query_row(
            "SELECT tree_id, project, name, description, root_node_id, layout_mode, created_at, updated_at \
             FROM relation_trees WHERE tree_id=?1",
            params![tree_id],
            |r| {
                Ok((
                    r.get::<_, String>(0)?,
                    r.get::<_, String>(1)?,
                    r.get::<_, String>(2)?,
                    r.get::<_, Option<String>>(3)?.unwrap_or_default(),
                    r.get::<_, Option<String>>(4)?,
                    r.get::<_, Option<String>>(5)?.unwrap_or_else(|| DEFAULT_LAYOUT.into()),
                    r.get::<_, Option<String>>(6)?.unwrap_or_default(),
                    r.get::<_, Option<String>>(7)?.unwrap_or_default(),
                ))
            },
        )
        .optional()?
        .ok_or_else(|| CoreError::Other(format!("Relation tree not found: {tree_id}")))?;
    if !row.1.eq_ignore_ascii_case(project) {
        return Err(CoreError::Other("Relation tree belongs to another project".into()));
    }
    let edges = load_edges(conn, tree_id)?;
    let nodes = load_nodes(conn, tree_id, root, &edges)?;
    let missing_count = nodes.iter().filter(|n| n.missing).count() as u32;
    Ok(RelationTreeDto {
        tree_id: row.0,
        project: row.1,
        name: row.2,
        description: row.3,
        root_node_id: row.4,
        layout_mode: row.5,
        created_at: row.6,
        updated_at: row.7,
        nodes,
        edges,
        missing_count,
        is_merged: false,
    })
}

/// Builds the merged, read-only view across every tree in the project.
fn build_merged_tree(trees: &[RelationTreeDto], project: &str) -> RelationTreeDto {
    let mut node_by_key: BTreeMap<String, RelationNodeDto> = BTreeMap::new();
    let mut key_to_id: HashMap<String, String> = HashMap::new();
    let mut edges: Vec<RelationEdgeDto> = Vec::new();
    let mut seen_edges: HashSet<(String, String, String)> = HashSet::new();
    let now = now_stamp();

    for tree in trees {
        let mut local_map: HashMap<String, String> = HashMap::new();
        for n in &tree.nodes {
            let path_key = if !n.rel_path.trim().is_empty() {
                to_posix(&n.rel_path).to_lowercase()
            } else {
                to_posix(&n.abs_path).to_lowercase()
            };
            let merged_id = match key_to_id.get(&path_key) {
                Some(existing) => existing.clone(),
                None => {
                    let id = format!("m_{}", fnv1a_hex(&format!("{project}|{path_key}")));
                    key_to_id.insert(path_key, id.clone());
                    let mut copy = n.clone();
                    copy.node_id = id.clone();
                    copy.tree_id = ALL_TREES_ID.to_string();
                    node_by_key.insert(id.clone(), copy);
                    id
                }
            };
            local_map.insert(n.node_id.clone(), merged_id);
        }
        for e in &tree.edges {
            let (Some(src), Some(dst)) = (local_map.get(&e.source_id), local_map.get(&e.target_id))
            else {
                continue;
            };
            if src == dst {
                continue;
            }
            let dedupe = (src.clone(), dst.clone(), e.relation_type.clone());
            if !seen_edges.insert(dedupe) {
                continue;
            }
            edges.push(RelationEdgeDto {
                edge_id: format!(
                    "me_{}",
                    fnv1a_hex(&format!("{src}|{dst}|{}", e.relation_type))
                ),
                tree_id: ALL_TREES_ID.to_string(),
                source_id: src.clone(),
                target_id: dst.clone(),
                relation_type: e.relation_type.clone(),
                note: e.note.clone(),
                color: e.color.clone(),
                type_key: e.type_key.clone(),
                type_color: e.type_color.clone(),
            });
        }
    }

    let mut nodes: Vec<RelationNodeDto> = node_by_key.into_values().collect();
    for n in nodes.iter_mut() {
        n.in_count = 0;
        n.out_count = 0;
    }
    let index: HashMap<String, usize> = nodes
        .iter()
        .enumerate()
        .map(|(i, n)| (n.node_id.clone(), i))
        .collect();
    for e in &edges {
        if let Some(&i) = index.get(&e.source_id) {
            nodes[i].out_count += 1;
        }
        if let Some(&i) = index.get(&e.target_id) {
            nodes[i].in_count += 1;
        }
    }
    assign_levels(&mut nodes, &edges, None);
    let missing_count = nodes.iter().filter(|n| n.missing).count() as u32;
    RelationTreeDto {
        tree_id: ALL_TREES_ID.to_string(),
        project: project.to_string(),
        name: ALL_TREES_ID.to_string(),
        description: String::new(),
        root_node_id: None,
        layout_mode: DEFAULT_LAYOUT.to_string(),
        created_at: now.clone(),
        updated_at: now,
        nodes,
        edges,
        missing_count,
        is_merged: true,
    }
}

/// Lists every tree + merged view for a project, running automatic recovery first.
pub fn list_trees(
    conn: &Connection,
    log_root: &Path,
    app_data_dir: &Path,
    project: &str,
) -> CoreResult<RelationsViewDto> {
    let name = crate::projects::validate_project_name(project)?;
    let recovered = recover_relations_if_needed(conn, app_data_dir, &name)?;
    let root = root_for(&name, log_root)?;
    let mut stmt = conn.prepare(
        "SELECT tree_id FROM relation_trees WHERE lower(project)=lower(?1) \
         ORDER BY updated_at DESC, created_at DESC, tree_id",
    )?;
    let ids: Vec<String> = stmt
        .query_map(params![name], |r| r.get::<_, String>(0))?
        .flatten()
        .collect();
    let mut trees = Vec::with_capacity(ids.len());
    for id in ids {
        if let Ok(t) = load_tree(conn, &root, &id, &name) {
            trees.push(t);
        }
    }
    let merged = build_merged_tree(&trees, &name);
    Ok(RelationsViewDto {
        project: name,
        trees,
        merged,
        relation_types: relation_types_catalog(),
        recovered,
    })
}

/// Loads one tree view (or the merged `__all__` view).
pub fn get_tree_view(
    conn: &Connection,
    log_root: &Path,
    app_data_dir: &Path,
    project: &str,
    tree_id: &str,
) -> CoreResult<RelationTreeDto> {
    if tree_id == ALL_TREES_ID {
        return Ok(list_trees(conn, log_root, app_data_dir, project)?.merged);
    }
    let name = crate::projects::validate_project_name(project)?;
    let root = root_for(&name, log_root)?;
    load_tree(conn, &root, tree_id, &name)
}

// ---------------------------------------------------------------------------
// Tree CRUD
// ---------------------------------------------------------------------------

/// Creates a new empty relation tree.
pub fn create_tree(
    conn: &Connection,
    app_data_dir: &Path,
    project: &str,
    name: &str,
    description: &str,
) -> CoreResult<RelationTreeDto> {
    let project = crate::projects::validate_project_name(project)?;
    let name = name.trim();
    if name.is_empty() {
        return Err(CoreError::Other("Tree name is required".into()));
    }
    let tree_id = new_id("tree");
    let now = now_stamp();
    conn.execute(
        "INSERT INTO relation_trees(tree_id, project, name, description, root_node_id, layout_mode, created_at, updated_at) \
         VALUES(?1, ?2, ?3, ?4, NULL, ?5, ?6, ?7)",
        params![
            tree_id,
            project,
            name,
            description.trim(),
            DEFAULT_LAYOUT,
            now,
            now
        ],
    )?;
    let _ = save_snapshot(conn, app_data_dir, &project);
    let root = Path::new("");
    let mut tree = load_tree_meta(conn, &tree_id, &project)?;
    tree.nodes = Vec::new();
    tree.edges = Vec::new();
    let _ = root;
    Ok(tree)
}

fn load_tree_meta(conn: &Connection, tree_id: &str, project: &str) -> CoreResult<RelationTreeDto> {
    let row = conn
        .query_row(
            "SELECT tree_id, project, name, description, root_node_id, layout_mode, created_at, updated_at \
             FROM relation_trees WHERE tree_id=?1",
            params![tree_id],
            |r| {
                Ok(RelationTreeDto {
                    tree_id: r.get(0)?,
                    project: r.get(1)?,
                    name: r.get(2)?,
                    description: r.get::<_, Option<String>>(3)?.unwrap_or_default(),
                    root_node_id: r.get(4)?,
                    layout_mode: r.get::<_, Option<String>>(5)?.unwrap_or_else(|| DEFAULT_LAYOUT.into()),
                    created_at: r.get::<_, Option<String>>(6)?.unwrap_or_default(),
                    updated_at: r.get::<_, Option<String>>(7)?.unwrap_or_default(),
                    nodes: Vec::new(),
                    edges: Vec::new(),
                    missing_count: 0,
                    is_merged: false,
                })
            },
        )
        .optional()?
        .ok_or_else(|| CoreError::Other(format!("Relation tree not found: {tree_id}")))?;
    if !row.project.eq_ignore_ascii_case(project) {
        return Err(CoreError::Other("Relation tree belongs to another project".into()));
    }
    Ok(row)
}

fn touch_tree(conn: &Connection, tree_id: &str) -> CoreResult<()> {
    conn.execute(
        "UPDATE relation_trees SET updated_at=?1 WHERE tree_id=?2",
        params![now_stamp(), tree_id],
    )?;
    Ok(())
}

/// Updates tree metadata (name, description, layout mode, root node).
#[allow(clippy::too_many_arguments)]
pub fn update_tree(
    conn: &Connection,
    app_data_dir: &Path,
    project: &str,
    tree_id: &str,
    name: Option<&str>,
    description: Option<&str>,
    layout_mode: Option<&str>,
    root_node_id: Option<Option<&str>>,
) -> CoreResult<RelationTreeDto> {
    let project = crate::projects::validate_project_name(project)?;
    let current = load_tree_meta(conn, tree_id, &project)?;
    let next_name = match name {
        Some(n) => {
            let trimmed = n.trim();
            if trimmed.is_empty() {
                return Err(CoreError::Other("Tree name is required".into()));
            }
            trimmed.to_string()
        }
        None => current.name.clone(),
    };
    let next_desc = description.map(|d| d.trim().to_string()).unwrap_or(current.description);
    let next_layout = match layout_mode {
        Some("vertical") => "vertical".to_string(),
        Some("horizontal") => "horizontal".to_string(),
        Some(other) => return Err(CoreError::Other(format!("Unsupported layout mode: {other}"))),
        None => current.layout_mode.clone(),
    };
    let next_root = match root_node_id {
        Some(Some(id)) => {
            let belongs: Option<String> = conn
                .query_row(
                    "SELECT node_id FROM relation_nodes WHERE node_id=?1 AND tree_id=?2",
                    params![id, tree_id],
                    |r| r.get(0),
                )
                .optional()?;
            if belongs.is_none() {
                return Err(CoreError::Other("Root node does not belong to this tree".into()));
            }
            Some(id.to_string())
        }
        Some(None) => None,
        None => current.root_node_id.clone(),
    };
    conn.execute(
        "UPDATE relation_trees SET name=?1, description=?2, layout_mode=?3, root_node_id=?4, updated_at=?5 WHERE tree_id=?6",
        params![next_name, next_desc, next_layout, next_root, now_stamp(), tree_id],
    )?;
    let _ = save_snapshot(conn, app_data_dir, &project);
    load_tree_meta(conn, tree_id, &project)
}

/// Deletes a tree and (via FK/cleanup) its nodes and edges.
pub fn delete_tree(
    conn: &Connection,
    app_data_dir: &Path,
    project: &str,
    tree_id: &str,
) -> CoreResult<()> {
    let project = crate::projects::validate_project_name(project)?;
    let current = load_tree_meta(conn, tree_id, &project)?;
    let _ = current;
    let tx = conn.unchecked_transaction()?;
    tx.execute("DELETE FROM relation_edges WHERE tree_id=?1", params![tree_id])?;
    tx.execute("DELETE FROM relation_nodes WHERE tree_id=?1", params![tree_id])?;
    tx.execute("DELETE FROM relation_trees WHERE tree_id=?1", params![tree_id])?;
    tx.commit()?;
    let _ = save_snapshot(conn, app_data_dir, &project);
    Ok(())
}

// ---------------------------------------------------------------------------
// Node CRUD
// ---------------------------------------------------------------------------

fn ensure_tree(conn: &Connection, project: &str, tree_id: &str) -> CoreResult<RelationTreeDto> {
    let tree = load_tree_meta(conn, tree_id, project)?;
    Ok(tree)
}

/// Adds a file node (inside the project root) to a tree. Duplicate files in the
/// same tree return the existing node id as an error-free no-op flag.
pub fn add_node(
    conn: &Connection,
    app_data_dir: &Path,
    project: &str,
    log_root: &Path,
    tree_id: &str,
    raw_path: &str,
    label: &str,
) -> CoreResult<RelationTreeDto> {
    let project = crate::projects::validate_project_name(project)?;
    ensure_tree(conn, &project, tree_id)?;
    let root = root_for(&project, log_root)?;
    let (abs, rel) = resolve_in_project(&root, raw_path, true)?;
    let existing: Option<String> = conn
        .query_row(
            "SELECT node_id FROM relation_nodes WHERE tree_id=?1 AND lower(rel_path)=lower(?2)",
            params![tree_id, rel],
            |r| r.get(0),
        )
        .optional()?;
    if existing.is_some() {
        return load_tree(conn, &root, tree_id, &project);
    }
    let node_id = new_id("node");
    conn.execute(
        "INSERT INTO relation_nodes(node_id, tree_id, file_path, rel_path, label, note, x, y, created_at) \
         VALUES(?1, ?2, ?3, ?4, ?5, '', NULL, NULL, ?6)",
        params![node_id, tree_id, abs, rel, label.trim(), now_stamp()],
    )?;
    let root_node_missing: Option<Option<String>> = conn
        .query_row(
            "SELECT root_node_id FROM relation_trees WHERE tree_id=?1",
            params![tree_id],
            |r| r.get(0),
        )
        .optional()?;
    if matches!(root_node_missing, Some(None)) {
        conn.execute(
            "UPDATE relation_trees SET root_node_id=?1 WHERE tree_id=?2",
            params![node_id, tree_id],
        )?;
    }
    touch_tree(conn, tree_id)?;
    let _ = save_snapshot(conn, app_data_dir, &project);
    load_tree(conn, &root, tree_id, &project)
}

/// Removes a node and every edge connected to it.
pub fn remove_node(
    conn: &Connection,
    app_data_dir: &Path,
    project: &str,
    log_root: &Path,
    tree_id: &str,
    node_id: &str,
) -> CoreResult<RelationTreeDto> {
    let project = crate::projects::validate_project_name(project)?;
    ensure_tree(conn, &project, tree_id)?;
    let root = root_for(&project, log_root)?;
    let tx = conn.unchecked_transaction()?;
    tx.execute(
        "DELETE FROM relation_edges WHERE tree_id=?1 AND (source_id=?2 OR target_id=?2)",
        params![tree_id, node_id],
    )?;
    tx.execute(
        "DELETE FROM relation_nodes WHERE tree_id=?1 AND node_id=?2",
        params![tree_id, node_id],
    )?;
    tx.execute(
        "UPDATE relation_trees SET root_node_id=NULL WHERE tree_id=?1 AND root_node_id=?2",
        params![tree_id, node_id],
    )?;
    tx.commit()?;
    touch_tree(conn, tree_id)?;
    let _ = save_snapshot(conn, app_data_dir, &project);
    load_tree(conn, &root, tree_id, &project)
}

/// Sets the root node of the tree (layout origin).
pub fn set_root_node(
    conn: &Connection,
    app_data_dir: &Path,
    project: &str,
    log_root: &Path,
    tree_id: &str,
    node_id: &str,
) -> CoreResult<RelationTreeDto> {
    let project = crate::projects::validate_project_name(project)?;
    let root = root_for(&project, log_root)?;
    update_tree(
        conn,
        app_data_dir,
        &project,
        tree_id,
        None,
        None,
        None,
        Some(Some(node_id)),
    )?;
    load_tree(conn, &root, tree_id, &project)
}

/// Updates node label/note/position. `None` arguments keep existing values.
#[allow(clippy::too_many_arguments)]
pub fn update_node(
    conn: &Connection,
    app_data_dir: &Path,
    project: &str,
    log_root: &Path,
    tree_id: &str,
    node_id: &str,
    label: Option<&str>,
    note: Option<&str>,
    x: Option<f64>,
    y: Option<f64>,
) -> CoreResult<RelationTreeDto> {
    let project = crate::projects::validate_project_name(project)?;
    ensure_tree(conn, &project, tree_id)?;
    let root = root_for(&project, log_root)?;
    let changed = conn.execute(
        "UPDATE relation_nodes SET label=coalesce(?1, label), note=coalesce(?2, note), x=coalesce(?3, x), y=coalesce(?4, y) \
         WHERE tree_id=?5 AND node_id=?6",
        params![label, note, x, y, tree_id, node_id],
    )?;
    if changed == 0 {
        return Err(CoreError::Other("Node not found in this tree".into()));
    }
    touch_tree(conn, tree_id)?;
    let _ = save_snapshot(conn, app_data_dir, &project);
    load_tree(conn, &root, tree_id, &project)
}

/// Re-points a missing node to a new existing file inside the project.
pub fn relocate_missing_node(
    conn: &Connection,
    app_data_dir: &Path,
    project: &str,
    log_root: &Path,
    tree_id: &str,
    node_id: &str,
    new_raw_path: &str,
) -> CoreResult<RelationTreeDto> {
    let project = crate::projects::validate_project_name(project)?;
    ensure_tree(conn, &project, tree_id)?;
    let root = root_for(&project, log_root)?;
    let (abs, rel) = resolve_in_project(&root, new_raw_path, true)?;
    let changed = conn.execute(
        "UPDATE relation_nodes SET file_path=?1, rel_path=?2 WHERE tree_id=?3 AND node_id=?4",
        params![abs, rel, tree_id, node_id],
    )?;
    if changed == 0 {
        return Err(CoreError::Other("Node not found in this tree".into()));
    }
    touch_tree(conn, tree_id)?;
    let _ = save_snapshot(conn, app_data_dir, &project);
    load_tree(conn, &root, tree_id, &project)
}

/// Inserts a node with an explicit id/path (internal helper used by tests + link_files).
#[allow(clippy::too_many_arguments)]
fn add_node_raw(
    conn: &Connection,
    tree_id: &str,
    file_path: &str,
    rel_path: &str,
    label: &str,
) -> CoreResult<String> {
    if let Some(existing) = conn
        .query_row(
            "SELECT node_id FROM relation_nodes WHERE tree_id=?1 AND (lower(rel_path)=lower(?2) AND ?2 <> '' OR lower(file_path)=lower(?3)) LIMIT 1",
            params![tree_id, rel_path, file_path],
            |r| r.get::<_, String>(0),
        )
        .optional()?
    {
        return Ok(existing);
    }
    let node_id = new_id("node");
    conn.execute(
        "INSERT INTO relation_nodes(node_id, tree_id, file_path, rel_path, label, note, x, y, created_at) \
         VALUES(?1, ?2, ?3, ?4, ?5, '', NULL, NULL, ?6)",
        params![node_id, tree_id, file_path, rel_path, label, now_stamp()],
    )?;
    Ok(node_id)
}

// ---------------------------------------------------------------------------
// Edge CRUD
// ---------------------------------------------------------------------------

/// Creates a directed relation edge between two nodes in the same tree.
#[allow(clippy::too_many_arguments)]
pub fn add_edge(
    conn: &Connection,
    app_data_dir: &Path,
    project: &str,
    log_root: &Path,
    tree_id: &str,
    source_id: &str,
    target_id: &str,
    relation_type: &str,
    note: &str,
    color: Option<&str>,
) -> CoreResult<RelationTreeDto> {
    let project = crate::projects::validate_project_name(project)?;
    ensure_tree(conn, &project, tree_id)?;
    let root = root_for(&project, log_root)?;
    if source_id == target_id {
        return Err(CoreError::Other("A file cannot relate to itself".into()));
    }
    for id in [source_id, target_id] {
        let found: Option<String> = conn
            .query_row(
                "SELECT node_id FROM relation_nodes WHERE tree_id=?1 AND node_id=?2",
                params![tree_id, id],
                |r| r.get(0),
            )
            .optional()?;
        if found.is_none() {
            return Err(CoreError::Other("Both nodes must belong to the same tree".into()));
        }
    }
    let rel_type = validate_relation_type(relation_type)?;
    let duplicate: Option<String> = conn
        .query_row(
            "SELECT edge_id FROM relation_edges WHERE tree_id=?1 AND source_id=?2 AND target_id=?3 AND relation_type=?4",
            params![tree_id, source_id, target_id, rel_type],
            |r| r.get(0),
        )
        .optional()?;
    if duplicate.is_some() {
        return Err(CoreError::Other("These files are already linked with this relation".into()));
    }
    let edge_id = new_id("edge");
    conn.execute(
        "INSERT INTO relation_edges(edge_id, tree_id, source_id, target_id, relation_type, note, color, created_at) \
         VALUES(?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8)",
        params![
            edge_id,
            tree_id,
            source_id,
            target_id,
            rel_type,
            note.trim(),
            color,
            now_stamp()
        ],
    )?;
    touch_tree(conn, tree_id)?;
    let _ = save_snapshot(conn, app_data_dir, &project);
    load_tree(conn, &root, tree_id, &project)
}

/// Updates relation type / note and optionally reverses the arrow direction.
#[allow(clippy::too_many_arguments)]
pub fn update_edge(
    conn: &Connection,
    app_data_dir: &Path,
    project: &str,
    log_root: &Path,
    tree_id: &str,
    edge_id: &str,
    relation_type: &str,
    note: &str,
    reverse: bool,
) -> CoreResult<RelationTreeDto> {
    let project = crate::projects::validate_project_name(project)?;
    ensure_tree(conn, &project, tree_id)?;
    let root = root_for(&project, log_root)?;
    let row: Option<(String, String)> = conn
        .query_row(
            "SELECT source_id, target_id FROM relation_edges WHERE tree_id=?1 AND edge_id=?2",
            params![tree_id, edge_id],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional()?;
    let (source_id, target_id) =
        row.ok_or_else(|| CoreError::Other("Relation link not found".into()))?;
    let rel_type = validate_relation_type(relation_type)?;
    let (next_source, next_target) = if reverse {
        (target_id.clone(), source_id.clone())
    } else {
        (source_id.clone(), target_id.clone())
    };
    let duplicate: Option<String> = conn
        .query_row(
            "SELECT edge_id FROM relation_edges WHERE tree_id=?1 AND source_id=?2 AND target_id=?3 AND relation_type=?4 AND edge_id<>?5",
            params![tree_id, next_source, next_target, rel_type, edge_id],
            |r| r.get(0),
        )
        .optional()?;
    if duplicate.is_some() {
        return Err(CoreError::Other("An identical link already exists".into()));
    }
    conn.execute(
        "UPDATE relation_edges SET source_id=?1, target_id=?2, relation_type=?3, note=?4 WHERE tree_id=?5 AND edge_id=?6",
        params![next_source, next_target, rel_type, note.trim(), tree_id, edge_id],
    )?;
    touch_tree(conn, tree_id)?;
    let _ = save_snapshot(conn, app_data_dir, &project);
    load_tree(conn, &root, tree_id, &project)
}

/// Deletes one edge.
pub fn delete_edge(
    conn: &Connection,
    app_data_dir: &Path,
    project: &str,
    log_root: &Path,
    tree_id: &str,
    edge_id: &str,
) -> CoreResult<RelationTreeDto> {
    let project = crate::projects::validate_project_name(project)?;
    ensure_tree(conn, &project, tree_id)?;
    let root = root_for(&project, log_root)?;
    let changed = conn.execute(
        "DELETE FROM relation_edges WHERE tree_id=?1 AND edge_id=?2",
        params![tree_id, edge_id],
    )?;
    if changed == 0 {
        return Err(CoreError::Other("Relation link not found".into()));
    }
    touch_tree(conn, tree_id)?;
    let _ = save_snapshot(conn, app_data_dir, &project);
    load_tree(conn, &root, tree_id, &project)
}

// ---------------------------------------------------------------------------
// Explorer "Manage File Links" helper
// ---------------------------------------------------------------------------

fn ensure_default_tree(conn: &Connection, project: &str) -> CoreResult<String> {
    let existing: Option<String> = conn
        .query_row(
            "SELECT tree_id FROM relation_trees WHERE lower(project)=lower(?1) ORDER BY updated_at DESC, created_at DESC LIMIT 1",
            params![project],
            |r| r.get(0),
        )
        .optional()?;
    if let Some(id) = existing {
        return Ok(id);
    }
    let tree_id = new_id("tree");
    let now = now_stamp();
    conn.execute(
        "INSERT INTO relation_trees(tree_id, project, name, description, root_node_id, layout_mode, created_at, updated_at) \
         VALUES(?1, ?2, ?3, '', NULL, ?4, ?5, ?6)",
        params![
            tree_id,
            project,
            format!("شجرة روابط {project}"),
            DEFAULT_LAYOUT,
            now,
            now
        ],
    )?;
    Ok(tree_id)
}

/// Links two files (from the Explorer "Manage File Links" dialog). Picks the
/// newest tree containing `path_a` (or creates a default tree), ensures both
/// nodes exist and adds a relation edge. Returns the refreshed tree DTO.
#[allow(clippy::too_many_arguments)]
pub fn link_files(
    conn: &Connection,
    app_data_dir: &Path,
    project: &str,
    log_root: &Path,
    path_a: &str,
    path_b: &str,
    relation_type: &str,
    note: &str,
) -> CoreResult<RelationTreeDto> {
    let project = crate::projects::validate_project_name(project)?;
    recover_relations_if_needed(conn, app_data_dir, &project)?;
    let root = root_for(&project, log_root)?;
    let (abs_a, rel_a) = resolve_in_project(&root, path_a, true)?;
    let (abs_b, rel_b) = resolve_in_project(&root, path_b, true)?;
    if rel_a.eq_ignore_ascii_case(&rel_b) {
        return Err(CoreError::Other("Choose two different files".into()));
    }
    let name_a = Path::new(&abs_a)
        .file_name()
        .map(|n| n.to_string_lossy().to_string())
        .unwrap_or_default();
    let name_b = Path::new(&abs_b)
        .file_name()
        .map(|n| n.to_string_lossy().to_string())
        .unwrap_or_default();

    // Prefer a tree that already contains file A.
    let candidate: Option<String> = conn
        .query_row(
            "SELECT t.tree_id FROM relation_trees t JOIN relation_nodes n ON n.tree_id = t.tree_id \
             WHERE lower(t.project)=lower(?1) AND lower(n.rel_path)=lower(?2) \
             ORDER BY t.updated_at DESC, t.created_at DESC LIMIT 1",
            params![project, rel_a],
            |r| r.get(0),
        )
        .optional()?;
    let tree_id = match candidate {
        Some(id) => id,
        None => ensure_default_tree(conn, &project)?,
    };
    let node_a = add_node_raw(conn, &tree_id, &abs_a, &rel_a, &name_a)?;
    let node_b = add_node_raw(conn, &tree_id, &abs_b, &rel_b, &name_b)?;
    // Default root to the source file when the tree was just created.
    conn.execute(
        "UPDATE relation_trees SET root_node_id=?1 WHERE tree_id=?2 AND root_node_id IS NULL",
        params![node_a, tree_id],
    )?;
    let rel_type = validate_relation_type(relation_type)?;
    let duplicate: Option<String> = conn
        .query_row(
            "SELECT edge_id FROM relation_edges WHERE tree_id=?1 AND source_id=?2 AND target_id=?3 AND relation_type=?4",
            params![tree_id, node_a, node_b, rel_type],
            |r| r.get(0),
        )
        .optional()?;
    if duplicate.is_none() {
        let edge_id = new_id("edge");
        conn.execute(
            "INSERT INTO relation_edges(edge_id, tree_id, source_id, target_id, relation_type, note, color, created_at) \
             VALUES(?1, ?2, ?3, ?4, ?5, ?6, NULL, ?7)",
            params![edge_id, tree_id, node_a, node_b, rel_type, note.trim(), now_stamp()],
        )?;
    }
    touch_tree(conn, &tree_id)?;
    let _ = save_snapshot(conn, app_data_dir, &project);
    load_tree(conn, &root, &tree_id, &project)
}

/// Convenience: lists every file-pair link currently stored for a path (used by
/// Explorer preview badges). Returns (other_abs_path, relation_type, tree_id, note).
pub fn links_for_path(
    conn: &Connection,
    project: &str,
    abs_path: &str,
) -> CoreResult<Vec<(String, String, String, String)>> {
    let mut stmt = conn.prepare(
        "SELECT t.tree_id, e.relation_type, e.note, \
                CASE WHEN lower(n1.file_path)=lower(?2) OR lower(n1.rel_path)=lower(?3) THEN n2.file_path ELSE n1.file_path END AS other_path \
         FROM relation_edges e \
         JOIN relation_trees t ON t.tree_id = e.tree_id \
         JOIN relation_nodes n1 ON n1.node_id = e.source_id AND n1.tree_id = e.tree_id \
         JOIN relation_nodes n2 ON n2.node_id = e.target_id AND n2.tree_id = e.tree_id \
         WHERE lower(t.project)=lower(?1) AND (lower(n1.file_path)=lower(?2) OR lower(n2.file_path)=lower(?2)) \
         ORDER BY t.updated_at DESC",
    )?;
    let rows = stmt
        .query_map(params![project, abs_path, abs_path], |r| {
            Ok((
                r.get::<_, String>(3)?,
                r.get::<_, String>(1)?,
                r.get::<_, String>(0)?,
                r.get::<_, Option<String>>(2)?.unwrap_or_default(),
            ))
        })?
        .flatten()
        .collect();
    Ok(rows)
}

// ---------------------------------------------------------------------------
// Importing snapshot trees (Smart Import metadata)
// ---------------------------------------------------------------------------

/// Imports snapshot trees (Python v1 schema) into `project`, remapping file
/// paths through `rel_path` against the target project root and generating
/// fresh tree/node/edge ids so existing trees are never overwritten.
/// Returns the number of imported trees.
pub fn import_trees_json(
    conn: &Connection,
    app_data_dir: &Path,
    project: &str,
    log_root: &Path,
    trees: &[Value],
) -> CoreResult<u32> {
    let project = crate::projects::validate_project_name(project)?;
    let root = root_for(&project, log_root)?;
    std::fs::create_dir_all(&root)?;
    let now = now_stamp();
    let mut imported = 0u32;
    let tx = conn.unchecked_transaction()?;
    for item in trees {
        let base_name = item
            .get("name")
            .and_then(|v| v.as_str())
            .map(|s| s.trim().to_string())
            .filter(|s| !s.is_empty())
            .unwrap_or_else(|| "شجرة مستوردة".to_string());
        // Dedupe the name against existing trees in this project.
        let mut candidate = base_name.clone();
        let mut suffix = 2u32;
        loop {
            let exists: Option<String> = tx
                .query_row(
                    "SELECT tree_id FROM relation_trees WHERE lower(project)=lower(?1) AND name=?2 LIMIT 1",
                    params![project, candidate],
                    |r| r.get(0),
                )
                .optional()?;
            if exists.is_none() {
                break;
            }
            candidate = format!("{base_name} ({suffix})");
            suffix += 1;
        }
        let new_tree_id = new_id("tree");
        let description = item
            .get("description")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string();
        let layout_mode = item
            .get("layout_mode")
            .and_then(|v| v.as_str())
            .filter(|s| *s == "vertical" || *s == "horizontal")
            .unwrap_or(DEFAULT_LAYOUT)
            .to_string();
        let old_root = item
            .get("root_node_id")
            .and_then(|v| v.as_str())
            .map(|s| s.to_string());

        tx.execute(
            "INSERT INTO relation_trees(tree_id, project, name, description, root_node_id, layout_mode, created_at, updated_at) \
             VALUES(?1, ?2, ?3, ?4, NULL, ?5, ?6, ?7)",
            params![new_tree_id, project, candidate, description, layout_mode, now, now],
        )?;

        let mut id_map: HashMap<String, String> = HashMap::new();
        if let Some(nodes) = item.get("nodes").and_then(|v| v.as_array()) {
            for n in nodes {
                let old_id = n.get("node_id").and_then(|v| v.as_str()).unwrap_or("");
                if old_id.is_empty() {
                    continue;
                }
                let rel = n
                    .get("rel_path")
                    .and_then(|v| v.as_str())
                    .map(|s| to_posix(s.trim()))
                    .unwrap_or_default();
                let raw_file = n.get("file_path").and_then(|v| v.as_str()).unwrap_or("");
                let (abs, rel_final) = if !rel.is_empty() {
                    let abs = clean_abs(&root.join(rel.replace('/', std::path::MAIN_SEPARATOR_STR)));
                    (abs.to_string_lossy().to_string(), rel)
                } else if !raw_file.trim().is_empty() {
                    //
                    let p = Path::new(raw_file);
                    let abs = if p.is_absolute() {
                        clean_abs(p)
                    } else {
                        clean_abs(&root.join(raw_file.replace('/', std::path::MAIN_SEPARATOR_STR)))
                    };
                    let rel2 = strip_root_ci(&abs, &root).unwrap_or_default();
                    (abs.to_string_lossy().to_string(), rel2)
                } else {
                    continue;
                };
                let new_node_id = new_id("node");
                let label = n.get("label").and_then(|v| v.as_str()).unwrap_or("");
                let note = n.get("note").and_then(|v| v.as_str()).unwrap_or("");
                let x = n.get("x").and_then(|v| v.as_f64());
                let y = n.get("y").and_then(|v| v.as_f64());
                tx.execute(
                    "INSERT INTO relation_nodes(node_id, tree_id, file_path, rel_path, label, note, x, y, created_at) \
                     VALUES(?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9)",
                    params![new_node_id, new_tree_id, abs, rel_final, label, note, x, y, now],
                )?;
                id_map.insert(old_id.to_string(), new_node_id);
            }
        }
        if let Some(new_root) = old_root.as_deref().and_then(|r| id_map.get(r)) {
            tx.execute(
                "UPDATE relation_trees SET root_node_id=?1 WHERE tree_id=?2",
                params![new_root, new_tree_id],
            )?;
        }
        if let Some(edges) = item.get("edges").and_then(|v| v.as_array()) {
            for e in edges {
                let old_src = e.get("source_id").and_then(|v| v.as_str()).unwrap_or("");
                let old_dst = e.get("target_id").and_then(|v| v.as_str()).unwrap_or("");
                let (Some(src), Some(dst)) = (id_map.get(old_src), id_map.get(old_dst)) else {
                    continue;
                };
                if src == dst {
                    continue;
                }
                let rel_type = e
                    .get("relation_type")
                    .and_then(|v| v.as_str())
                    .and_then(|s| validate_relation_type(s).ok())
                    .unwrap_or_else(|| DEFAULT_RELATION_TYPE.to_string());
                let note = e.get("note").and_then(|v| v.as_str()).unwrap_or("");
                let color = e.get("color").and_then(|v| v.as_str());
                tx.execute(
                    "INSERT INTO relation_edges(edge_id, tree_id, source_id, target_id, relation_type, note, color, created_at) \
                     VALUES(?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8)",
                    params![new_id("edge"), new_tree_id, src, dst, rel_type, note, color, now],
                )?;
            }
        }
        imported += 1;
    }
    tx.commit()?;
    if imported > 0 {
        let _ = save_snapshot(conn, app_data_dir, &project);
    }
    Ok(imported)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::file_ops::ProjectScope;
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
        let db_path = app_data.join("test.db");
        let conn = crate::db::init(&db_path).unwrap();
        Fixture {
            _tmp: tmp,
            conn,
            log_root,
            app_data,
        }
    }

    fn make_project(fx: &Fixture, project: &str, files: &[&str]) -> ProjectScope {
        fs::create_dir_all(fx.log_root.join(project)).unwrap();
        let scope = crate::file_ops::project_scope(project, &fx.log_root).unwrap();
        for rel in files {
            let p = scope.root.join(rel.replace('/', std::path::MAIN_SEPARATOR_STR));
            if let Some(parent) = p.parent() {
                fs::create_dir_all(parent).unwrap();
            }
            fs::write(&p, format!("content of {rel}")).unwrap();
        }
        scope
    }

    #[test]
    fn tree_crud_and_edge_editing_roundtrip() {
        let fx = fixture();
        let scope = make_project(
            &fx,
            "Palm Tower",
            &["02_Structural/STR-101.dwg", "02_Structural/BOQ.xlsx", "Calc.pdf"],
        );
        let project = scope.project.clone();

        let tree = create_tree(&fx.conn, &fx.app_data, &project, "شجرة إنشائية", "اختبار").unwrap();
        assert!(tree.tree_id.starts_with("tree_"));
        let tree_id = tree.tree_id.clone();

        let p1 = scope.root.join("02_Structural/STR-101.dwg");
        let p2 = scope.root.join("02_Structural/BOQ.xlsx");
        let p3 = scope.root.join("Calc.pdf");
        let tree = add_node(&fx.conn, &fx.app_data, &project, &fx.log_root, &tree_id, &p1.to_string_lossy(), "").unwrap();
        assert_eq!(tree.nodes.len(), 1);
        assert_eq!(tree.root_node_id.as_deref(), Some(tree.nodes[0].node_id.as_str()));
        let n1 = tree.nodes[0].node_id.clone();
        add_node(&fx.conn, &fx.app_data, &project, &fx.log_root, &tree_id, &p2.to_string_lossy(), "").unwrap();
        let tree = add_node(&fx.conn, &fx.app_data, &project, &fx.log_root, &tree_id, &p3.to_string_lossy(), "").unwrap();
        assert_eq!(tree.nodes.len(), 3);
        // Adding the same file again is a no-op.
        let _tree = add_node(&fx.conn, &fx.app_data, &project, &fx.log_root, &tree_id, &p2.to_string_lossy(), "").unwrap();
        assert_eq!(_tree.nodes.len(), 3);
        let n2 = tree.nodes.iter().find(|n| n.rel_path.ends_with("BOQ.xlsx")).unwrap().node_id.clone();
        let n3 = tree.nodes.iter().find(|n| n.rel_path.ends_with("Calc.pdf")).unwrap().node_id.clone();
        assert_eq!(tree.nodes.iter().find(|n| n.node_id == n1).unwrap().kind, "CAD");
        assert_eq!(tree.nodes.iter().find(|n| n.node_id == n2).unwrap().kind, "Excel");

        // Add an edge: n1 -> n2 (depends).
        let tree = add_edge(&fx.conn, &fx.app_data, &project, &fx.log_root, &tree_id, &n1, &n2, "يعتمد على", "حصر حديد", None).unwrap();
        assert_eq!(tree.edges.len(), 1);
        let edge_id = tree.edges[0].edge_id.clone();
        assert_eq!(tree.edges[0].type_key, "depends_on");
        assert_eq!(tree.edges[0].type_color, "#F59E0B");
        // Duplicate edge rejected.
        assert!(add_edge(&fx.conn, &fx.app_data, &project, &fx.log_root, &tree_id, &n1, &n2, "يعتمد على", "", None).is_err());
        // Self-edge rejected.
        assert!(add_edge(&fx.conn, &fx.app_data, &project, &fx.log_root, &tree_id, &n1, &n1, "مرتبط بـ", "", None).is_err());
        // Unknown relation type rejected.
        assert!(add_edge(&fx.conn, &fx.app_data, &project, &fx.log_root, &tree_id, &n1, &n3, "nonsense", "", None).is_err());

        // Levels: n1 root (0) -> n2 (1).
        let tree = add_edge(&fx.conn, &fx.app_data, &project, &fx.log_root, &tree_id, &n1, &n3, "مرتبط بـ", "", None).unwrap();
        let lvl = |id: &str| tree.nodes.iter().find(|n| n.node_id == id).unwrap().level;
        assert_eq!((lvl(&n1), lvl(&n2), lvl(&n3)), (0, 1, 1));
        assert_eq!(tree.edges.len(), 2);

        // Update edge: change type to "مبني على", add note, reverse direction.
        let tree = update_edge(&fx.conn, &fx.app_data, &project, &fx.log_root, &tree_id, &edge_id, "مبني على", "ملاحظة", true).unwrap();
        let e = tree.edges.iter().find(|e| e.edge_id == edge_id).unwrap();
        assert_eq!((e.source_id.as_str(), e.target_id.as_str()), (n2.as_str(), n1.as_str()));
        assert_eq!(e.relation_type, "مبني على");
        assert_eq!(e.note, "ملاحظة");

        // Node metadata update.
        let tree = update_node(&fx.conn, &fx.app_data, &project, &fx.log_root, &tree_id, &n1, Some("محور"), Some("ملاحظة عقدة"), Some(10.0), Some(20.0)).unwrap();
        let node = tree.nodes.iter().find(|n| n.node_id == n1).unwrap();
        assert_eq!(node.label, "محور");
        assert_eq!(node.x, Some(10.0));

        // Set root to n2 -> n2 level 0, n1 level 1.
        let tree = set_root_node(&fx.conn, &fx.app_data, &project, &fx.log_root, &tree_id, &n2).unwrap();
        let lvl = |id: &str| tree.nodes.iter().find(|n| n.node_id == id).unwrap().level;
        assert_eq!(tree.root_node_id.as_deref(), Some(n2.as_str()));
        assert_eq!((lvl(&n2), lvl(&n1)), (0, 1));

        // Delete edge.
        let tree = delete_edge(&fx.conn, &fx.app_data, &project, &fx.log_root, &tree_id, &edge_id).unwrap();
        assert_eq!(tree.edges.len(), 1);

        // Remove node removes its edges too.
        let tree = remove_node(&fx.conn, &fx.app_data, &project, &fx.log_root, &tree_id, &n1).unwrap();
        assert_eq!(tree.nodes.len(), 2);
        assert_eq!(tree.edges.len(), 0);

        // Delete tree.
        delete_tree(&fx.conn, &fx.app_data, &project, &tree_id).unwrap();
        let view = list_trees(&fx.conn, &fx.log_root, &fx.app_data, &project).unwrap();
        assert!(view.trees.is_empty());
    }

    #[test]
    fn missing_file_is_flagged_and_relocatable() {
        let fx = fixture();
        let scope = make_project(&fx, "P1", &["a/one.dwg", "b/two.pdf"]);
        let project = scope.project.clone();
        let tree = create_tree(&fx.conn, &fx.app_data, &project, "T", "").unwrap();
        let one = scope.root.join("a/one.dwg");
        let tree = add_node(&fx.conn, &fx.app_data, &project, &fx.log_root, &tree.tree_id, &one.to_string_lossy(), "").unwrap();
        let node_id = tree.nodes[0].node_id.clone();
        fs::remove_file(&one).unwrap();
        let tree = get_tree_view(&fx.conn, &fx.log_root, &fx.app_data, &project, &tree.tree_id).unwrap();
        assert!(tree.nodes[0].missing);
        assert_eq!(tree.missing_count, 1);

        let two = scope.root.join("b/two.pdf");
        let tree = relocate_missing_node(&fx.conn, &fx.app_data, &project, &fx.log_root, &tree.tree_id, &node_id, &two.to_string_lossy()).unwrap();
        assert!(!tree.nodes[0].missing);
        assert_eq!(tree.nodes[0].rel_path, "b/two.pdf");

        // Paths outside the project root are rejected.
        let outside = fx.log_root.join("outside.txt");
        fs::write(&outside, "x").unwrap();
        assert!(relocate_missing_node(&fx.conn, &fx.app_data, &project, &fx.log_root, &tree.tree_id, &node_id, &outside.to_string_lossy()).is_err());
    }

    #[test]
    fn snapshot_recovery_after_database_wipe() {
        let fx = fixture();
        let scope = make_project(&fx, "Palm Tower", &["STR-101.dwg", "BOQ.xlsx"]);
        let project = scope.project.clone();
        let tree = create_tree(&fx.conn, &fx.app_data, &project, "شجرة", "").unwrap();
        let p1 = scope.root.join("STR-101.dwg");
        let p2 = scope.root.join("BOQ.xlsx");
        let tree = add_node(&fx.conn, &fx.app_data, &project, &fx.log_root, &tree.tree_id, &p1.to_string_lossy(), "").unwrap();
        let n1 = tree.nodes[0].node_id.clone();
        let tree = add_node(&fx.conn, &fx.app_data, &project, &fx.log_root, &tree.tree_id, &p2.to_string_lossy(), "").unwrap();
        let n2 = tree.nodes.iter().find(|n| n.node_id != n1).unwrap().node_id.clone();
        add_edge(&fx.conn, &fx.app_data, &project, &fx.log_root, &tree.tree_id, &n1, &n2, "يعتمد على", "snap", None).unwrap();

        // Snapshot JSON must exist in relations_backup/.
        let snap = fx.app_data.join("relations_backup").join("Palm Tower.json");
        assert!(snap.is_file());
        let parsed: Value = serde_json::from_str(&fs::read_to_string(&snap).unwrap()).unwrap();
        assert_eq!(parsed.as_array().unwrap().len(), 1);
        assert_eq!(parsed[0]["schema_version"], 1);
        assert_eq!(parsed[0]["nodes"].as_array().unwrap().len(), 2);

        // Simulate database loss of all relation rows.
        fx.conn.execute("DELETE FROM relation_edges", []).unwrap();
        fx.conn.execute("DELETE FROM relation_nodes", []).unwrap();
        fx.conn.execute("DELETE FROM relation_trees", []).unwrap();

        let view = list_trees(&fx.conn, &fx.log_root, &fx.app_data, &project).unwrap();
        assert_eq!(view.recovered.source, "snapshot");
        assert_eq!(view.recovered.restored_trees, 1);
        assert_eq!(view.recovered.restored_links, 1);
        assert_eq!(view.trees.len(), 1);
        assert_eq!(view.trees[0].nodes.len(), 2);
        assert_eq!(view.trees[0].edges.len(), 1);
        assert_eq!(view.trees[0].name, "شجرة");
        assert_eq!(view.trees[0].edges[0].relation_type, "يعتمد على");
    }

    #[test]
    fn legacy_file_links_are_migrated_when_no_snapshot_exists() {
        let fx = fixture();
        let scope = make_project(&fx, "Legacy", &["x.dwg", "y.xlsx"]);
        let project = scope.project.clone();
        let p1 = scope.root.join("x.dwg");
        let p2 = scope.root.join("y.xlsx");
        fx.conn
            .execute(
                "INSERT INTO file_links(project, path1, path2) VALUES(?1, ?2, ?3)",
                params![project, p1.to_string_lossy(), p2.to_string_lossy()],
            )
            .unwrap();
        let view = list_trees(&fx.conn, &fx.log_root, &fx.app_data, &project).unwrap();
        assert_eq!(view.recovered.source, "file_links");
        assert_eq!(view.recovered.restored_trees, 1);
        assert_eq!(view.recovered.restored_links, 1);
        assert_eq!(view.trees[0].nodes.len(), 2);
        assert_eq!(view.trees[0].edges.len(), 1);
        assert_eq!(view.trees[0].edges[0].relation_type, "مرتبط بـ");
    }

    #[test]
    fn merged_view_dedupes_files_and_edges_across_trees() {
        let fx = fixture();
        let scope = make_project(&fx, "P", &["a.dwg", "b.xlsx", "c.pdf"]);
        let project = scope.project.clone();
        let a = scope.root.join("a.dwg");
        let b = scope.root.join("b.xlsx");
        let c = scope.root.join("c.pdf");

        let t1 = create_tree(&fx.conn, &fx.app_data, &project, "T1", "").unwrap();
        let tree = add_node(&fx.conn, &fx.app_data, &project, &fx.log_root, &t1.tree_id, &a.to_string_lossy(), "").unwrap();
        let na = tree.nodes[0].node_id.clone();
        let tree = add_node(&fx.conn, &fx.app_data, &project, &fx.log_root, &t1.tree_id, &b.to_string_lossy(), "").unwrap();
        let nb = tree.nodes.iter().find(|n| n.node_id != na).unwrap().node_id.clone();
        add_edge(&fx.conn, &fx.app_data, &project, &fx.log_root, &t1.tree_id, &na, &nb, "مرتبط بـ", "", None).unwrap();

        let t2 = create_tree(&fx.conn, &fx.app_data, &project, "T2", "").unwrap();
        let tree = add_node(&fx.conn, &fx.app_data, &project, &fx.log_root, &t2.tree_id, &a.to_string_lossy(), "").unwrap();
        let ma = tree.nodes[0].node_id.clone();
        let tree = add_node(&fx.conn, &fx.app_data, &project, &fx.log_root, &t2.tree_id, &b.to_string_lossy(), "").unwrap();
        let mb = tree.nodes.iter().find(|n| n.node_id != ma).unwrap().node_id.clone();
        let tree = add_node(&fx.conn, &fx.app_data, &project, &fx.log_root, &t2.tree_id, &c.to_string_lossy(), "").unwrap();
        let mc = tree.nodes.iter().find(|n| n.node_id != ma && n.node_id != mb).unwrap().node_id.clone();
        add_edge(&fx.conn, &fx.app_data, &project, &fx.log_root, &t2.tree_id, &ma, &mb, "مرتبط بـ", "", None).unwrap();
        add_edge(&fx.conn, &fx.app_data, &project, &fx.log_root, &t2.tree_id, &mb, &mc, "يعتمد على", "", None).unwrap();

        let view = list_trees(&fx.conn, &fx.log_root, &fx.app_data, &project).unwrap();
        assert_eq!(view.trees.len(), 2);
        assert!(view.merged.is_merged);
        assert_eq!(view.merged.tree_id, ALL_TREES_ID);
        assert_eq!(view.merged.nodes.len(), 3, "shared file appears once");
        assert_eq!(view.merged.edges.len(), 2, "duplicate link merged");
        assert_eq!(view.relation_types.len(), 7);

        let merged = get_tree_view(&fx.conn, &fx.log_root, &fx.app_data, &project, ALL_TREES_ID).unwrap();
        assert_eq!(merged.nodes.len(), 3);
    }

    #[test]
    fn explorer_link_files_creates_or_reuses_tree() {
        let fx = fixture();
        let scope = make_project(&fx, "P2", &["spec.docx", "calc.xlsx"]);
        let project = scope.project.clone();
        let a = scope.root.join("spec.docx");
        let b = scope.root.join("calc.xlsx");
        let tree = link_files(&fx.conn, &fx.app_data, &project, &fx.log_root, &a.to_string_lossy(), &b.to_string_lossy(), "مبني على", "حصر").unwrap();
        assert_eq!(tree.nodes.len(), 2);
        assert_eq!(tree.edges.len(), 1);
        assert_eq!(tree.edges[0].relation_type, "مبني على");
        // Linking again reuses the tree; duplicate relation is not duplicated.
        let tree2 = link_files(&fx.conn, &fx.app_data, &project, &fx.log_root, &a.to_string_lossy(), &b.to_string_lossy(), "مبني على", "حصر").unwrap();
        assert_eq!(tree2.tree_id, tree.tree_id);
        assert_eq!(tree2.edges.len(), 1);
        let links = links_for_path(&fx.conn, &project, &a.to_string_lossy()).unwrap();
        assert_eq!(links.len(), 1);
        assert_eq!(links[0].1, "مبني على");
    }

    #[test]
    fn relation_type_catalog_has_seven_types() {
        assert_eq!(RELATION_TYPES.len(), 7);
        let cat = relation_types_catalog();
        assert_eq!(cat.len(), 7);
        assert!(cat[0].color.starts_with('#'));
        assert_eq!(relation_type_meta("مرتبط بـ").key, "related");
        assert_eq!(relation_type_meta("مستخرج من").color, "#10B981");
        assert_eq!(validate_relation_type("يعتمد على").unwrap(), "يعتمد على");
        assert!(validate_relation_type("completely unknown").is_err());
    }
}
