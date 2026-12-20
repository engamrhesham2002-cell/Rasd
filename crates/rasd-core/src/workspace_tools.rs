//! Workspace tools CRUD (`__GLOBAL__` or per-project scope) + import from another scope.

use crate::db::{log_activity, now_stamp};
use crate::{CoreError, CoreResult};
use rusqlite::{params, Connection, OptionalExtension};
use serde::{Deserialize, Serialize};

/// Scope identifier for tools/bookmarks visible across every project workspace.
pub const GLOBAL_SCOPE: &str = "__GLOBAL__";

/// Allowed tool kinds (UI uses them to pick an icon / launch action).
pub const TOOL_KINDS: [&str; 5] = ["folder", "url", "app", "file", "command"];

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct WorkspaceTool {
    pub id: i64,
    pub project: String,
    pub title: String,
    pub kind: String,
    pub path: String,
}

pub fn normalize_scope(scope: &str) -> String {
    let trimmed = scope.trim();
    if trimmed.is_empty() {
        GLOBAL_SCOPE.to_string()
    } else {
        trimmed.to_string()
    }
}

fn validate_kind(kind: &str) -> CoreResult<String> {
    let k = kind.trim().to_ascii_lowercase();
    if TOOL_KINDS.contains(&k.as_str()) {
        Ok(k)
    } else {
        Err(CoreError::Other(format!(
            "unsupported workspace tool kind: {} (expected one of {})",
            kind,
            TOOL_KINDS.join(", ")
        )))
    }
}

fn row_to_tool(row: &rusqlite::Row<'_>) -> rusqlite::Result<WorkspaceTool> {
    Ok(WorkspaceTool {
        id: row.get(0)?,
        project: row.get::<_, Option<String>>(1)?.unwrap_or_default(),
        title: row.get::<_, Option<String>>(2)?.unwrap_or_default(),
        kind: row.get::<_, Option<String>>(3)?.unwrap_or_default(),
        path: row.get::<_, Option<String>>(4)?.unwrap_or_default(),
    })
}

/// Lists tools for exactly one scope (`""` / `"__GLOBAL__"` for the global scope).
pub fn list_workspace_tools(conn: &Connection, scope: &str) -> CoreResult<Vec<WorkspaceTool>> {
    let scope = normalize_scope(scope);
    let mut stmt = conn.prepare(
        "SELECT id, project, title, kind, path FROM workspace_tools WHERE project=?1 ORDER BY id",
    )?;
    let rows = stmt.query_map(params![scope], row_to_tool)?;
    Ok(rows.flatten().collect())
}

/// Lists the effective tools of a project workspace: global tools first, then project tools.
pub fn list_merged_workspace_tools(conn: &Connection, project: &str) -> CoreResult<Vec<WorkspaceTool>> {
    let scope = normalize_scope(project);
    let mut tools = list_workspace_tools(conn, GLOBAL_SCOPE)?;
    if scope != GLOBAL_SCOPE {
        tools.extend(list_workspace_tools(conn, &scope)?);
    }
    Ok(tools)
}

/// Creates a tool in the given scope.
pub fn create_workspace_tool(
    conn: &Connection,
    scope: &str,
    title: &str,
    kind: &str,
    path: &str,
) -> CoreResult<WorkspaceTool> {
    let scope = normalize_scope(scope);
    let title = title.trim();
    let path = path.trim();
    if title.is_empty() {
        return Err(CoreError::Other("tool title must not be empty".into()));
    }
    if path.is_empty() {
        return Err(CoreError::Other("tool path must not be empty".into()));
    }
    let kind = validate_kind(kind)?;
    conn.execute(
        "INSERT INTO workspace_tools(project, title, kind, path) VALUES(?1, ?2, ?3, ?4)",
        params![scope, title, kind, path],
    )?;
    let id = conn.last_insert_rowid();
    if scope != GLOBAL_SCOPE {
        log_activity(conn, &scope, "tool_created", title, Some(path))?;
    }
    Ok(WorkspaceTool {
        id,
        project: scope,
        title: title.to_string(),
        kind,
        path: path.to_string(),
    })
}

/// Updates title/kind/path of an existing tool.
pub fn update_workspace_tool(
    conn: &Connection,
    id: i64,
    title: &str,
    kind: &str,
    path: &str,
) -> CoreResult<WorkspaceTool> {
    let title = title.trim();
    let path = path.trim();
    if title.is_empty() {
        return Err(CoreError::Other("tool title must not be empty".into()));
    }
    if path.is_empty() {
        return Err(CoreError::Other("tool path must not be empty".into()));
    }
    let kind = validate_kind(kind)?;
    let n = conn.execute(
        "UPDATE workspace_tools SET title=?1, kind=?2, path=?3 WHERE id=?4",
        params![title, kind, path, id],
    )?;
    if n == 0 {
        return Err(CoreError::Other(format!("workspace tool not found: {id}")));
    }
    let tool = conn
        .query_row(
            "SELECT id, project, title, kind, path FROM workspace_tools WHERE id=?1",
            params![id],
            row_to_tool,
        )
        .optional()?
        .ok_or_else(|| CoreError::Other(format!("workspace tool not found: {id}")))?;
    Ok(tool)
}

/// Deletes a tool by id. Returns `true` when a row was removed.
pub fn delete_workspace_tool(conn: &Connection, id: i64) -> CoreResult<bool> {
    let n = conn.execute("DELETE FROM workspace_tools WHERE id=?1", params![id])?;
    Ok(n > 0)
}

/// Imports (copies) all tools from `from_scope` into `to_scope`, skipping duplicates
/// (same title + kind + path). Returns the number of inserted rows.
pub fn import_workspace_tools(
    conn: &Connection,
    from_scope: &str,
    to_scope: &str,
) -> CoreResult<usize> {
    let from_scope = normalize_scope(from_scope);
    let to_scope = normalize_scope(to_scope);
    if from_scope == to_scope {
        return Err(CoreError::Other(
            "source and destination scopes must differ".into(),
        ));
    }
    let source = list_workspace_tools(conn, &from_scope)?;
    let target = list_workspace_tools(conn, &to_scope)?;
    let tx = conn.unchecked_transaction()?;
    let mut inserted = 0usize;
    for tool in source {
        let exists = target.iter().any(|t| {
            t.title.eq_ignore_ascii_case(&tool.title)
                && t.kind.eq_ignore_ascii_case(&tool.kind)
                && t.path.eq_ignore_ascii_case(&tool.path)
        });
        if exists {
            continue;
        }
        tx.execute(
            "INSERT INTO workspace_tools(project, title, kind, path) VALUES(?1, ?2, ?3, ?4)",
            params![to_scope, tool.title, tool.kind, tool.path],
        )?;
        inserted += 1;
    }
    tx.commit()?;
    if inserted > 0 && to_scope != GLOBAL_SCOPE {
        log_activity(
            conn,
            &to_scope,
            "tools_imported",
            &format!("imported {inserted} tool(s) from {from_scope}"),
            None,
        )?;
    }
    Ok(inserted)
}

/// Removes every tool in a scope (used when a project is deep-deleted).
pub fn delete_scope_workspace_tools(conn: &Connection, scope: &str) -> CoreResult<usize> {
    let scope = normalize_scope(scope);
    let n = conn.execute("DELETE FROM workspace_tools WHERE project=?1", params![scope])?;
    Ok(n)
}

/// Default timestamped tool creation helper used by tests/tools.
#[allow(dead_code)]
pub fn tool_stamp() -> String {
    now_stamp()
}
