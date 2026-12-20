//! Phase-6 Related Files Dependency Tree commands.
//! Thin adapters over `rasd_core::relations` + snapshot JSON import/export.

use crate::state::AppState;
use rasd_core::file_ops;
use rasd_core::relations::{self, RelationTreeDto, RelationsViewDto};
use rasd_core::sync_ops;
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use tauri::State;

fn err_str<E: std::fmt::Display>(e: E) -> String {
    e.to_string()
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ProjectFileEntry {
    pub rel: String,
    pub name: String,
    pub size: u64,
    pub kind: String,
}

#[tauri::command]
pub fn relations_list(
    state: State<'_, AppState>,
    project: String,
) -> Result<RelationsViewDto, String> {
    let log_root = state.log_root();
    let conn = state
        .db
        .lock()
        .map_err(|_| "database lock poisoned".to_string())?;
    relations::list_trees(&conn, &log_root, &state.paths.app_data_dir, &project).map_err(err_str)
}

#[tauri::command]
pub fn relations_get(
    state: State<'_, AppState>,
    project: String,
    tree_id: String,
) -> Result<RelationTreeDto, String> {
    let log_root = state.log_root();
    let conn = state
        .db
        .lock()
        .map_err(|_| "database lock poisoned".to_string())?;
    relations::get_tree_view(
        &conn,
        &log_root,
        &state.paths.app_data_dir,
        &project,
        &tree_id,
    )
    .map_err(err_str)
}

/// Flat list of project files (hidden/internal paths excluded) used by the
/// Add File / Connect to Existing / Relocate Missing pickers.
#[tauri::command]
pub fn relations_project_files(
    state: State<'_, AppState>,
    project: String,
) -> Result<Vec<ProjectFileEntry>, String> {
    let log_root = state.log_root();
    let conn = state
        .db
        .lock()
        .map_err(|_| "database lock poisoned".to_string())?;
    let tree = sync_ops::build_export_tree(&conn, &log_root, Some(&project)).map_err(err_str)?;
    let Some(p) = tree.projects.into_iter().next() else {
        return Ok(Vec::new());
    };
    Ok(p.files
        .into_iter()
        .map(|f| ProjectFileEntry {
            rel: f.rel,
            kind: relations::file_kind(&f.name),
            name: f.name,
            size: f.size,
        })
        .collect())
}

#[tauri::command]
pub fn relations_create_tree(
    state: State<'_, AppState>,
    project: String,
    name: String,
    description: Option<String>,
) -> Result<RelationTreeDto, String> {
    let conn = state
        .db
        .lock()
        .map_err(|_| "database lock poisoned".to_string())?;
    relations::create_tree(
        &conn,
        &state.paths.app_data_dir,
        &project,
        &name,
        description.as_deref().unwrap_or(""),
    )
    .map_err(err_str)
}

#[tauri::command]
#[allow(clippy::too_many_arguments)]
pub fn relations_update_tree(
    state: State<'_, AppState>,
    project: String,
    tree_id: String,
    name: Option<String>,
    description: Option<String>,
    layout_mode: Option<String>,
) -> Result<RelationTreeDto, String> {
    let conn = state
        .db
        .lock()
        .map_err(|_| "database lock poisoned".to_string())?;
    relations::update_tree(
        &conn,
        &state.paths.app_data_dir,
        &project,
        &tree_id,
        name.as_deref(),
        description.as_deref(),
        layout_mode.as_deref(),
        None,
    )
    .map_err(err_str)
}

#[tauri::command]
pub fn relations_delete_tree(
    state: State<'_, AppState>,
    project: String,
    tree_id: String,
) -> Result<(), String> {
    let conn = state
        .db
        .lock()
        .map_err(|_| "database lock poisoned".to_string())?;
    relations::delete_tree(&conn, &state.paths.app_data_dir, &project, &tree_id).map_err(err_str)
}

#[tauri::command]
pub fn relations_add_node(
    state: State<'_, AppState>,
    project: String,
    tree_id: String,
    path: String,
    label: Option<String>,
) -> Result<RelationTreeDto, String> {
    let log_root = state.log_root();
    let conn = state
        .db
        .lock()
        .map_err(|_| "database lock poisoned".to_string())?;
    relations::add_node(
        &conn,
        &state.paths.app_data_dir,
        &project,
        &log_root,
        &tree_id,
        &path,
        label.as_deref().unwrap_or(""),
    )
    .map_err(err_str)
}

#[tauri::command]
pub fn relations_remove_node(
    state: State<'_, AppState>,
    project: String,
    tree_id: String,
    node_id: String,
) -> Result<RelationTreeDto, String> {
    let log_root = state.log_root();
    let conn = state
        .db
        .lock()
        .map_err(|_| "database lock poisoned".to_string())?;
    relations::remove_node(
        &conn,
        &state.paths.app_data_dir,
        &project,
        &log_root,
        &tree_id,
        &node_id,
    )
    .map_err(err_str)
}

#[tauri::command]
pub fn relations_set_root(
    state: State<'_, AppState>,
    project: String,
    tree_id: String,
    node_id: String,
) -> Result<RelationTreeDto, String> {
    let log_root = state.log_root();
    let conn = state
        .db
        .lock()
        .map_err(|_| "database lock poisoned".to_string())?;
    relations::set_root_node(
        &conn,
        &state.paths.app_data_dir,
        &project,
        &log_root,
        &tree_id,
        &node_id,
    )
    .map_err(err_str)
}

#[tauri::command]
#[allow(clippy::too_many_arguments)]
pub fn relations_update_node(
    state: State<'_, AppState>,
    project: String,
    tree_id: String,
    node_id: String,
    label: Option<String>,
    note: Option<String>,
    x: Option<f64>,
    y: Option<f64>,
) -> Result<RelationTreeDto, String> {
    let log_root = state.log_root();
    let conn = state
        .db
        .lock()
        .map_err(|_| "database lock poisoned".to_string())?;
    relations::update_node(
        &conn,
        &state.paths.app_data_dir,
        &project,
        &log_root,
        &tree_id,
        &node_id,
        label.as_deref(),
        note.as_deref(),
        x,
        y,
    )
    .map_err(err_str)
}

#[tauri::command]
pub fn relations_relocate_node(
    state: State<'_, AppState>,
    project: String,
    tree_id: String,
    node_id: String,
    new_path: String,
) -> Result<RelationTreeDto, String> {
    let log_root = state.log_root();
    let conn = state
        .db
        .lock()
        .map_err(|_| "database lock poisoned".to_string())?;
    relations::relocate_missing_node(
        &conn,
        &state.paths.app_data_dir,
        &project,
        &log_root,
        &tree_id,
        &node_id,
        &new_path,
    )
    .map_err(err_str)
}

#[tauri::command]
#[allow(clippy::too_many_arguments)]
pub fn relations_add_edge(
    state: State<'_, AppState>,
    project: String,
    tree_id: String,
    source_id: String,
    target_id: String,
    relation_type: String,
    note: Option<String>,
) -> Result<RelationTreeDto, String> {
    let log_root = state.log_root();
    let conn = state
        .db
        .lock()
        .map_err(|_| "database lock poisoned".to_string())?;
    relations::add_edge(
        &conn,
        &state.paths.app_data_dir,
        &project,
        &log_root,
        &tree_id,
        &source_id,
        &target_id,
        &relation_type,
        note.as_deref().unwrap_or(""),
        None,
    )
    .map_err(err_str)
}

#[tauri::command]
#[allow(clippy::too_many_arguments)]
pub fn relations_update_edge(
    state: State<'_, AppState>,
    project: String,
    tree_id: String,
    edge_id: String,
    relation_type: String,
    note: Option<String>,
    reverse: bool,
) -> Result<RelationTreeDto, String> {
    let log_root = state.log_root();
    let conn = state
        .db
        .lock()
        .map_err(|_| "database lock poisoned".to_string())?;
    relations::update_edge(
        &conn,
        &state.paths.app_data_dir,
        &project,
        &log_root,
        &tree_id,
        &edge_id,
        &relation_type,
        note.as_deref().unwrap_or(""),
        reverse,
    )
    .map_err(err_str)
}

#[tauri::command]
pub fn relations_delete_edge(
    state: State<'_, AppState>,
    project: String,
    tree_id: String,
    edge_id: String,
) -> Result<RelationTreeDto, String> {
    let log_root = state.log_root();
    let conn = state
        .db
        .lock()
        .map_err(|_| "database lock poisoned".to_string())?;
    relations::delete_edge(
        &conn,
        &state.paths.app_data_dir,
        &project,
        &log_root,
        &tree_id,
        &edge_id,
    )
    .map_err(err_str)
}

/// Explorer "Manage File Links" entry point: creates/reuses a default tree and
/// links two files with the chosen relation type.
#[tauri::command]
pub fn relations_link_files(
    state: State<'_, AppState>,
    project: String,
    path_a: String,
    path_b: String,
    relation_type: Option<String>,
    note: Option<String>,
) -> Result<RelationTreeDto, String> {
    let log_root = state.log_root();
    let conn = state
        .db
        .lock()
        .map_err(|_| "database lock poisoned".to_string())?;
    relations::link_files(
        &conn,
        &state.paths.app_data_dir,
        &project,
        &log_root,
        &path_a,
        &path_b,
        relation_type
            .as_deref()
            .unwrap_or(relations::DEFAULT_RELATION_TYPE),
        note.as_deref().unwrap_or(""),
    )
    .map_err(err_str)
}

/// Exports the project's relation trees (or one tree) as pretty JSON in the
/// Python-compatible snapshot layout understood by `relations_import_json`.
#[tauri::command]
pub fn relations_export_json(
    state: State<'_, AppState>,
    project: String,
    tree_id: Option<String>,
) -> Result<String, String> {
    let conn = state
        .db
        .lock()
        .map_err(|_| "database lock poisoned".to_string())?;
    let snapshot = file_ops::project_relation_snapshot(&conn, &project).map_err(err_str)?;
    let out = match tree_id.as_deref().map(str::trim).filter(|s| !s.is_empty()) {
        Some(tid) if tid != relations::ALL_TREES_ID => {
            let items: Vec<Value> = snapshot
                .as_array()
                .cloned()
                .unwrap_or_default()
                .into_iter()
                .filter(|t| t.get("tree_id").and_then(|v| v.as_str()) == Some(tid))
                .collect();
            if items.is_empty() {
                return Err("Tree not found in project snapshot".into());
            }
            Value::Array(items)
        }
        _ => snapshot,
    };
    serde_json::to_string_pretty(&out).map_err(err_str)
}

fn camel_to_snake_key(key: &str) -> String {
    let mut out = String::with_capacity(key.len() + 4);
    for ch in key.chars() {
        if ch.is_ascii_uppercase() {
            out.push('_');
            out.push(ch.to_ascii_lowercase());
        } else {
            out.push(ch);
        }
    }
    out
}

fn normalize_tree_json(value: &Value) -> Value {
    let Some(obj) = value.as_object() else {
        return value.clone();
    };
    let mut renamed: Map<String, Value> = Map::new();
    for (k, v) in obj {
        let snake = camel_to_snake_key(k);
        // Keep existing snake_case keys authoritative.
        if obj.contains_key(&snake) && snake != *k {
            continue;
        }
        let mapped = match snake.as_str() {
            "nodes" | "edges" => match v.as_array() {
                Some(items) => Value::Array(
                    items
                        .iter()
                        .map(|item| {
                            let Some(io) = item.as_object() else {
                                return item.clone();
                            };
                            let mut m: Map<String, Value> = Map::new();
                            for (ik, iv) in io {
                                let snake_i = camel_to_snake_key(ik);
                                if io.contains_key(&snake_i) && snake_i != *ik {
                                    continue;
                                }
                                m.insert(snake_i, iv.clone());
                            }
                            Value::Object(m)
                        })
                        .collect(),
                ),
                None => v.clone(),
            },
            _ => v.clone(),
        };
        renamed.insert(snake, mapped);
    }
    Value::Object(renamed)
}

/// Imports relation trees from a JSON array (or `{ "trees": [...] }` / single
/// tree object). Unknown relation types are rejected by the core validator.
#[tauri::command]
pub fn relations_import_json(
    state: State<'_, AppState>,
    project: String,
    json_text: String,
) -> Result<RelationsViewDto, String> {
    let parsed: Value = serde_json::from_str(&json_text)
        .map_err(|e| format!("Invalid relation JSON: {e}"))?;
    let raw_items: Vec<Value> = match &parsed {
        Value::Array(items) => items.clone(),
        Value::Object(obj) => {
            if let Some(trees) = obj.get("trees").and_then(|v| v.as_array()) {
                trees.clone()
            } else if obj.contains_key("nodes") || obj.contains_key("name") {
                vec![parsed.clone()]
            } else {
                return Err(
                    "Relation JSON must be an array of trees, a single tree, or { \"trees\": [...] }."
                        .into(),
                );
            }
        }
        _ => return Err("Relation JSON must be an array of trees or a tree object.".into()),
    };
    if raw_items.is_empty() {
        return Err("No relation trees found in the JSON file.".into());
    }
    let trees: Vec<Value> = raw_items.iter().map(normalize_tree_json).collect();
    let log_root = state.log_root();
    let conn = state
        .db
        .lock()
        .map_err(|_| "database lock poisoned".to_string())?;
    let imported = relations::import_trees_json(
        &conn,
        &state.paths.app_data_dir,
        &project,
        &log_root,
        &trees,
    )
    .map_err(err_str)?;
    if imported == 0 {
        return Err("No valid relation trees were found in the JSON.".into());
    }
    relations::list_trees(&conn, &log_root, &state.paths.app_data_dir, &project).map_err(err_str)
}
