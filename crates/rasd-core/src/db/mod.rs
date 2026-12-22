//! SQLite database layer — exact Python Rasd v0.46.5 compatibility.
//!
//! - WAL journal mode, `PRAGMA synchronous=NORMAL`, `busy_timeout=30000`.
//! - All 24 contract tables + `tasks` (25 core tables) with the exact column layout.
//! - `.tasks` ignore triggers (never index internal task artifacts).
//! - `task_fts` FTS5 external-content index (same triggers as Python).
//! - Additive `files_fts` FTS5 index (path UNINDEXED, name, rel, project UNINDEXED, tags)
//!   kept in sync by triggers on `files` and `tags`.

use crate::{CoreError, CoreResult};
use chrono::{Local, TimeZone};
use rusqlite::{params, Connection, OptionalExtension};
use std::path::Path;
use std::time::Duration;

/// The 24 tables listed in the v0.46.5 data compatibility contract.
pub const CONTRACT_TABLES: [&str; 24] = [
    "files",
    "tags",
    "file_tag_catalog",
    "folder_tags",
    "folder_specialty_catalog",
    "extension_colors",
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
    "app_settings",
    "recycle_bin",
    "project_covers",
    "file_links",
    "relation_trees",
    "relation_nodes",
    "relation_edges",
];

/// `tasks` is also a v0.46.5 base table (defined in Python `storage.py`).
pub const EXTRA_CORE_TABLES: [&str; 1] = ["tasks"];

/// Virtual FTS5 tables maintained additively.
pub const FTS_TABLES: [&str; 2] = ["task_fts", "files_fts"];

pub const HISTORY_RETENTION_DAYS: i64 = 365;
pub const HISTORY_MAX_ROWS: [(&str, i64); 3] = [
    ("file_changes", 200_000),
    ("activity_log", 200_000),
    ("file_open_history", 200_000),
];

/// Base schema — mirrors Python `storage.py` byte-for-byte in structure.
const BASE_SCHEMA_SQL: &str = r#"
CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY,project TEXT,rel TEXT,name TEXT,ext TEXT,size INTEGER,mtime REAL,last_open TEXT,indexed TEXT);
CREATE TABLE IF NOT EXISTS tags(path TEXT,tag TEXT,PRIMARY KEY(path,tag));
CREATE TABLE IF NOT EXISTS file_tag_catalog(project TEXT,tag TEXT,created TEXT,PRIMARY KEY(project,tag));
CREATE TABLE IF NOT EXISTS folder_tags(project TEXT,path TEXT,tag TEXT,created TEXT,PRIMARY KEY(project,path,tag));
CREATE TABLE IF NOT EXISTS folder_specialty_catalog(project TEXT, tag TEXT, created TEXT, PRIMARY KEY(project, tag));
CREATE TABLE IF NOT EXISTS extension_colors(ext TEXT PRIMARY KEY,accent TEXT UNIQUE,soft TEXT);
CREATE TABLE IF NOT EXISTS search_history(project TEXT,query TEXT,mode TEXT,searched_at TEXT,PRIMARY KEY(project,query,mode));
CREATE TABLE IF NOT EXISTS saved_searches(project TEXT,query TEXT,mode TEXT,created TEXT,PRIMARY KEY(project,query,mode));
CREATE TABLE IF NOT EXISTS project_search_state(project TEXT PRIMARY KEY,query TEXT,mode TEXT,file_type TEXT);
CREATE TABLE IF NOT EXISTS favorites(project TEXT,path TEXT,kind TEXT,created TEXT,PRIMARY KEY(project,path));
CREATE TABLE IF NOT EXISTS project_view_state(project TEXT PRIMARY KEY,current_rel TEXT,mode TEXT,folder_filter TEXT,project_filter TEXT,discipline TEXT,sort_col TEXT,sort_desc INTEGER,column_widths TEXT,tag_filter TEXT);
CREATE TABLE IF NOT EXISTS file_changes(id INTEGER PRIMARY KEY AUTOINCREMENT,project TEXT,path TEXT,kind TEXT,changed_at TEXT);
CREATE INDEX IF NOT EXISTS idx_changes_project ON file_changes(project,changed_at);
CREATE TABLE IF NOT EXISTS project_visits(project TEXT PRIMARY KEY,last_visit TEXT);
CREATE TABLE IF NOT EXISTS file_open_history(id INTEGER PRIMARY KEY AUTOINCREMENT,project TEXT NOT NULL,path TEXT NOT NULL,opened_at TEXT NOT NULL,UNIQUE(project,path,opened_at));
CREATE INDEX IF NOT EXISTS idx_open_history_project ON file_open_history(project,opened_at);
CREATE TABLE IF NOT EXISTS project_scan_state(project TEXT PRIMARY KEY,initial_scan_done INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS activity_log(id INTEGER PRIMARY KEY AUTOINCREMENT,project TEXT NOT NULL,action TEXT NOT NULL,details TEXT NOT NULL,path TEXT,occurred_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tasks(id INTEGER PRIMARY KEY AUTOINCREMENT,title TEXT NOT NULL,description TEXT NOT NULL DEFAULT '',project TEXT NOT NULL DEFAULT '',due_date TEXT,start_time TEXT,end_time TEXT,priority INTEGER NOT NULL DEFAULT 2,tags TEXT NOT NULL DEFAULT '',created_at TEXT NOT NULL,updated_at TEXT NOT NULL,completed_at TEXT,attachments TEXT NOT NULL DEFAULT '[]',document_rel TEXT,rich_text TEXT,document_mtime TEXT,subtasks TEXT,recurrence TEXT);
CREATE INDEX IF NOT EXISTS idx_tasks_project_due ON tasks(project,due_date,completed_at);
CREATE INDEX IF NOT EXISTS idx_tasks_completed ON tasks(completed_at,updated_at);
CREATE TABLE IF NOT EXISTS workspace_tools(id INTEGER PRIMARY KEY AUTOINCREMENT, project TEXT NOT NULL, title TEXT NOT NULL, kind TEXT NOT NULL, path TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS app_settings(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS recycle_bin(id INTEGER PRIMARY KEY AUTOINCREMENT, project TEXT, original_path TEXT, bin_path TEXT, deleted_at TEXT);
CREATE TABLE IF NOT EXISTS project_covers(project TEXT PRIMARY KEY, path TEXT NOT NULL, created TEXT);
CREATE TABLE IF NOT EXISTS file_links(project TEXT, path1 TEXT, path2 TEXT, PRIMARY KEY(path1, path2));
CREATE TABLE IF NOT EXISTS relation_trees(
    tree_id TEXT PRIMARY KEY,
    project TEXT NOT NULL,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    root_node_id TEXT,
    layout_mode TEXT NOT NULL DEFAULT 'horizontal',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS relation_nodes(
    node_id TEXT PRIMARY KEY,
    tree_id TEXT NOT NULL,
    file_path TEXT NOT NULL,
    rel_path TEXT NOT NULL DEFAULT '',
    label TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    x REAL,
    y REAL,
    created_at TEXT NOT NULL,
    FOREIGN KEY(tree_id) REFERENCES relation_trees(tree_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS relation_edges(
    edge_id TEXT PRIMARY KEY,
    tree_id TEXT NOT NULL,
    source_id TEXT NOT NULL,
    target_id TEXT NOT NULL,
    relation_type TEXT NOT NULL DEFAULT 'مرتبط بـ',
    note TEXT NOT NULL DEFAULT '',
    color TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY(tree_id) REFERENCES relation_trees(tree_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_relation_trees_project ON relation_trees(project, updated_at);
CREATE INDEX IF NOT EXISTS idx_relation_trees_lower_project ON relation_trees(lower(project));
CREATE INDEX IF NOT EXISTS idx_relation_nodes_tree ON relation_nodes(tree_id);
CREATE INDEX IF NOT EXISTS idx_relation_edges_tree ON relation_edges(tree_id);
CREATE INDEX IF NOT EXISTS idx_files_project_rel ON files(project, rel);
CREATE INDEX IF NOT EXISTS idx_files_lower_path ON files(lower(path));
CREATE INDEX IF NOT EXISTS idx_files_project_lower_path ON files(project, lower(path));
CREATE INDEX IF NOT EXISTS idx_tags_lower_path ON tags(lower(path));
CREATE INDEX IF NOT EXISTS idx_folder_tags_project_tag ON folder_tags(project, tag);
CREATE INDEX IF NOT EXISTS idx_favorites_project_kind ON favorites(project, kind);
CREATE INDEX IF NOT EXISTS idx_activity_project_time ON activity_log(project, occurred_at);
CREATE INDEX IF NOT EXISTS idx_activity_project_lower_path ON activity_log(project, lower(path));
CREATE INDEX IF NOT EXISTS idx_activity_project_action_time ON activity_log(project, action, occurred_at);
CREATE INDEX IF NOT EXISTS idx_open_history_project_lower_path ON file_open_history(project, lower(path));
CREATE INDEX IF NOT EXISTS idx_recycle_bin_project_deleted ON recycle_bin(project, deleted_at);
"#;

const DOT_TASKS_TRIGGERS_SQL: &str = r#"
CREATE TRIGGER IF NOT EXISTS ignore_dot_tasks_insert
BEFORE INSERT ON files
WHEN NEW.rel = '.tasks' OR NEW.rel LIKE '.tasks/%' OR NEW.rel LIKE '%/.tasks/%' OR NEW.rel LIKE '%/.tasks'
BEGIN
    SELECT RAISE(IGNORE);
END;
CREATE TRIGGER IF NOT EXISTS ignore_dot_tasks_update
BEFORE UPDATE ON files
WHEN NEW.rel = '.tasks' OR NEW.rel LIKE '.tasks/%' OR NEW.rel LIKE '%/.tasks/%' OR NEW.rel LIKE '%/.tasks'
BEGIN
    SELECT RAISE(IGNORE);
END;
"#;

const TASK_FTS_SQL: &str = r#"
CREATE VIRTUAL TABLE IF NOT EXISTS task_fts USING fts5(title,description,project,tags,content='tasks',content_rowid='id');
CREATE TRIGGER IF NOT EXISTS task_fts_ai AFTER INSERT ON tasks BEGIN
    INSERT INTO task_fts(rowid,title,description,project,tags) VALUES(new.id,new.title,new.description,new.project,new.tags);
END;
CREATE TRIGGER IF NOT EXISTS task_fts_ad AFTER DELETE ON tasks BEGIN
    INSERT INTO task_fts(task_fts,rowid,title,description,project,tags) VALUES('delete',old.id,old.title,old.description,old.project,old.tags);
END;
CREATE TRIGGER IF NOT EXISTS task_fts_au AFTER UPDATE OF title,description,project,tags ON tasks BEGIN
    INSERT INTO task_fts(task_fts,rowid,title,description,project,tags) VALUES('delete',old.id,old.title,old.description,old.project,old.tags);
    INSERT INTO task_fts(rowid,title,description,project,tags) VALUES(new.id,new.title,new.description,new.project,new.tags);
END;
"#;

/// Additive files_fts index (standalone FTS5 table synchronised by triggers).
const FILES_FTS_SQL: &str = r#"
CREATE VIRTUAL TABLE IF NOT EXISTS files_fts USING fts5(
    path UNINDEXED,
    name,
    rel,
    project UNINDEXED,
    tags,
    tokenize='unicode61 remove_diacritics 2'
);
CREATE TRIGGER IF NOT EXISTS files_fts_ai AFTER INSERT ON files BEGIN
    INSERT INTO files_fts(rowid, path, name, rel, project, tags)
    VALUES (
        new.rowid,
        new.path,
        coalesce(new.name, ''),
        coalesce(new.rel, ''),
        coalesce(new.project, ''),
        coalesce((SELECT group_concat(tag, ' ') FROM tags WHERE tags.path = new.path), '')
    );
END;
CREATE TRIGGER IF NOT EXISTS files_fts_ad AFTER DELETE ON files BEGIN
    DELETE FROM files_fts WHERE rowid = old.rowid;
END;
CREATE TRIGGER IF NOT EXISTS files_fts_au AFTER UPDATE OF path, name, rel, project ON files BEGIN
    DELETE FROM files_fts WHERE rowid = old.rowid;
    INSERT INTO files_fts(rowid, path, name, rel, project, tags)
    VALUES (
        new.rowid,
        new.path,
        coalesce(new.name, ''),
        coalesce(new.rel, ''),
        coalesce(new.project, ''),
        coalesce((SELECT group_concat(tag, ' ') FROM tags WHERE tags.path = new.path), '')
    );
END;
CREATE TRIGGER IF NOT EXISTS files_fts_tag_ai AFTER INSERT ON tags BEGIN
    DELETE FROM files_fts WHERE rowid = (SELECT rowid FROM files WHERE path = new.path);
    INSERT INTO files_fts(rowid, path, name, rel, project, tags)
    SELECT rowid, path, coalesce(name, ''), coalesce(rel, ''), coalesce(project, ''),
           (SELECT coalesce(group_concat(tag, ' '), '') FROM tags WHERE path = new.path)
    FROM files WHERE path = new.path;
END;
CREATE TRIGGER IF NOT EXISTS files_fts_tag_ad AFTER DELETE ON tags BEGIN
    DELETE FROM files_fts WHERE rowid = (SELECT rowid FROM files WHERE path = old.path);
    INSERT INTO files_fts(rowid, path, name, rel, project, tags)
    SELECT rowid, path, coalesce(name, ''), coalesce(rel, ''), coalesce(project, ''),
           (SELECT coalesce(group_concat(tag, ' '), '') FROM tags WHERE path = old.path)
    FROM files WHERE path = old.path;
END;
"#;

// ---------------------------------------------------------------------------
// Timestamp helpers (Python `stamp`: local time "%Y-%m-%d %H:%M")
// ---------------------------------------------------------------------------

pub fn stamp_from_unix(unix_secs: i64) -> String {
    match Local.timestamp_opt(unix_secs, 0).single() {
        Some(dt) => dt.format("%Y-%m-%d %H:%M").to_string(),
        None => "—".to_string(),
    }
}

pub fn now_stamp() -> String {
    Local::now().format("%Y-%m-%d %H:%M").to_string()
}

pub fn today_date() -> String {
    Local::now().format("%Y-%m-%d").to_string()
}

// ---------------------------------------------------------------------------
// Connection + schema initialisation
// ---------------------------------------------------------------------------

/// Opens a connection with the exact Python v0.46.5 pragmas.
pub fn open(db_path: &Path) -> CoreResult<Connection> {
    if let Some(parent) = db_path.parent() {
        std::fs::create_dir_all(parent)?;
    }
    let conn = Connection::open(db_path)?;
    conn.busy_timeout(Duration::from_millis(30_000))?;
    conn.pragma_update(None, "synchronous", "NORMAL")?;
    // Enable WAL (persistent per database file). Ignore failures on read-only media.
    let _: String = conn
        .query_row("PRAGMA journal_mode=WAL", [], |r| r.get(0))
        .unwrap_or_default();
    Ok(conn)
}

/// Opens the DB and applies the complete v0.46.5 + additive schema.
pub fn init(db_path: &Path) -> CoreResult<Connection> {
    let conn = open(db_path)?;
    initialize(&conn)?;
    Ok(conn)
}

fn column_names(conn: &Connection, table: &str) -> Vec<String> {
    let sql = format!("PRAGMA table_info({})", table);
    let mut out = Vec::new();
    if let Ok(mut stmt) = conn.prepare(&sql) {
        if let Ok(rows) = stmt.query_map([], |r| r.get::<_, String>(1)) {
            out.extend(rows.flatten());
        }
    }
    out
}

fn run_once(conn: &Connection, key: &str, sql: &str) -> CoreResult<()> {
    if get_app_setting(conn, key).is_some() {
        return Ok(());
    }
    conn.execute_batch(sql)?;
    set_app_setting(conn, key, "1")?;
    Ok(())
}

/// Applies schema, additive column upgrades, triggers, FTS tables and one-time migrations.
pub fn initialize(conn: &Connection) -> CoreResult<()> {
    // 1) Base tables, indexes, triggers.
    conn.execute_batch(BASE_SCHEMA_SQL)?;
    conn.execute_batch(DOT_TASKS_TRIGGERS_SQL)?;

    // 2) Legacy recycle_bin repair (old schema without `bin_path`).
    if conn
        .query_row("SELECT bin_path FROM recycle_bin LIMIT 1", [], |_| Ok(()))
        .is_err()
    {
        conn.execute_batch(
            "DROP TABLE IF EXISTS recycle_bin; \
             CREATE TABLE recycle_bin(id INTEGER PRIMARY KEY AUTOINCREMENT, project TEXT, original_path TEXT, bin_path TEXT, deleted_at TEXT);",
        )?;
    }

    // 3) Additive columns for pre-v0.46.5 databases.
    let task_cols = column_names(conn, "tasks");
    for col in [
        "start_time",
        "end_time",
        "rich_text",
        "attachments",
        "document_rel",
        "document_mtime",
        "subtasks",
        "recurrence",
    ] {
        if !task_cols.iter().any(|c| c == col) {
            conn.execute_batch(&format!("ALTER TABLE tasks ADD COLUMN {} TEXT", col))?;
        }
    }
    conn.execute_batch(
        "CREATE INDEX IF NOT EXISTS idx_tasks_status_due_project ON tasks(completed_at,due_date,project,priority,start_time);\
         CREATE INDEX IF NOT EXISTS idx_tasks_project_status_due ON tasks(project,completed_at,due_date,priority,start_time);",
    )?;

    let view_cols = column_names(conn, "project_view_state");
    if !view_cols.iter().any(|c| c == "tag_filter") {
        conn.execute_batch("ALTER TABLE project_view_state ADD COLUMN tag_filter TEXT")?;
    }

    // 4) One-time data migrations (same keys as Python).
    run_once(
        conn,
        "migration_cleanup_dot_tasks_v1",
        "DELETE FROM files WHERE rel = '.tasks' OR rel LIKE '.tasks/%' OR rel LIKE '%/.tasks/%' OR rel LIKE '%/.tasks'",
    )?;
    run_once(
        conn,
        "migration_open_history_backfill_v1",
        "INSERT OR IGNORE INTO file_open_history(project,path,opened_at) \
         SELECT project,path,last_open FROM files WHERE coalesce(last_open,'') <> ''",
    )?;

    // 5) task_fts (external content FTS5, identical to Python; failure is non-fatal).
    if conn.execute_batch(TASK_FTS_SQL).is_ok() && get_app_setting(conn, "task_fts_initialized").is_none() {
        let _ = conn.execute_batch("INSERT INTO task_fts(task_fts) VALUES('rebuild');");
        let _ = set_app_setting(conn, "task_fts_initialized", "1");
    }

    // 6) Additive files_fts index.
    conn.execute_batch(FILES_FTS_SQL)?;
    if get_app_setting(conn, "files_fts_initialized").is_none() {
        conn.execute_batch(
            "INSERT INTO files_fts(rowid, path, name, rel, project, tags) \
             SELECT f.rowid, f.path, coalesce(f.name,''), coalesce(f.rel,''), coalesce(f.project,''), \
                    coalesce((SELECT group_concat(t.tag, ' ') FROM tags t WHERE t.path = f.path), '') \
             FROM files f;",
        )?;
        set_app_setting(conn, "files_fts_initialized", "1")?;
    }

    Ok(())
}

// ---------------------------------------------------------------------------
// app_settings
// ---------------------------------------------------------------------------

/// Reads a value from `app_settings` (Python `get_app_setting`).
pub fn get_app_setting(conn: &Connection, key: &str) -> Option<String> {
    conn.query_row(
        "SELECT value FROM app_settings WHERE key=?1",
        params![key],
        |r| r.get::<_, String>(0),
    )
    .optional()
    .ok()
    .flatten()
}

/// Upserts a value into `app_settings` (Python `set_app_setting`).
pub fn set_app_setting(conn: &Connection, key: &str, value: &str) -> CoreResult<()> {
    conn.execute(
        "INSERT OR REPLACE INTO app_settings(key,value) VALUES(?1,?2)",
        params![key, value],
    )?;
    Ok(())
}

/// Lists every table/virtual table in the main schema (diagnostics + tests).
pub fn list_tables(conn: &Connection) -> CoreResult<Vec<String>> {
    let mut stmt = conn.prepare(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name",
    )?;
    let rows = stmt.query_map([], |r| r.get::<_, String>(0))?;
    Ok(rows.flatten().collect())
}

// ---------------------------------------------------------------------------
// Activity log
// ---------------------------------------------------------------------------

/// Inserts an activity_log row stamped with local `YYYY-MM-DD HH:MM`.
pub fn log_activity(
    conn: &Connection,
    project: &str,
    action: &str,
    details: &str,
    path: Option<&str>,
) -> CoreResult<i64> {
    conn.execute(
        "INSERT INTO activity_log(project, action, details, path, occurred_at) VALUES(?1,?2,?3,?4,?5)",
        params![project, action, details, path, now_stamp()],
    )?;
    Ok(conn.last_insert_rowid())
}

// ---------------------------------------------------------------------------
// History / orphan cleanup (mirrors Python storage.py)
// ---------------------------------------------------------------------------

/// Deletes stale rows older than `days` and trims tables above their row caps.
/// Runs once per local day unless `force` is true. Returns removed row count.
pub fn cleanup_history(conn: &Connection, days: i64, force: bool) -> CoreResult<usize> {
    let today = today_date();
    if !force && get_app_setting(conn, "last_history_cleanup").as_deref() == Some(today.as_str()) {
        return Ok(0);
    }
    let cutoff = stamp_from_unix(Local::now().timestamp() - days * 86_400);
    let mut removed = 0usize;

    for (table, column) in [
        ("file_changes", "changed_at"),
        ("activity_log", "occurred_at"),
        ("file_open_history", "opened_at"),
        ("search_history", "searched_at"),
    ] {
        let sql = format!("DELETE FROM {} WHERE {} < ?1", table, column);
        if let Ok(n) = conn.execute(&sql, params![cutoff]) {
            removed += n;
        }
    }
    for (table, limit) in HISTORY_MAX_ROWS {
        let sql = format!(
            "DELETE FROM {0} WHERE id <= (SELECT id FROM {0} ORDER BY id DESC LIMIT 1 OFFSET ?1)",
            table
        );
        if let Ok(n) = conn.execute(&sql, params![limit - 1]) {
            removed += n;
        }
    }
    set_app_setting(conn, "last_history_cleanup", &today)?;
    Ok(removed)
}

/// Removes orphan links/favorites/folder-tags for fully scanned projects.
/// Runs once per local day unless `force` is true. Returns removed row count.
pub fn cleanup_orphans(conn: &Connection, log_root: &Path, force: bool) -> CoreResult<usize> {
    let today = today_date();
    if !force && get_app_setting(conn, "last_orphan_cleanup").as_deref() == Some(today.as_str()) {
        return Ok(0);
    }
    let mut removed = 0usize;

    let projects: Vec<String> = {
        let mut stmt =
            conn.prepare("SELECT project FROM project_scan_state WHERE initial_scan_done=1")?;
        let rows = stmt.query_map([], |r| r.get::<_, String>(0))?;
        rows.flatten().collect()
    };

    for project in projects {
        let root = log_root.join(&project);
        if !root.is_dir() {
            continue;
        }
        if let Ok(n) = conn.execute(
            "DELETE FROM file_links WHERE project=?1 AND (\
                lower(path1) NOT IN (SELECT lower(path) FROM files WHERE project=?1) OR \
                lower(path2) NOT IN (SELECT lower(path) FROM files WHERE project=?1))",
            params![project],
        ) {
            removed += n;
        }
        if let Ok(n) = conn.execute(
            "DELETE FROM favorites WHERE project=?1 AND kind='file' AND \
             lower(path) NOT IN (SELECT lower(path) FROM files WHERE project=?1)",
            params![project],
        ) {
            removed += n;
        }
        let folder_paths: Vec<String> = conn
            .prepare("SELECT path FROM folder_tags WHERE project=?1 GROUP BY path")
            .and_then(|mut stmt| {
                stmt.query_map(params![project], |r| r.get::<_, Option<String>>(0))
                    .map(|rows| rows.flatten().flatten().collect())
            })
            .unwrap_or_default();
        for p in folder_paths {
            if !root.join(&p).is_dir() {
                if let Ok(n) = conn.execute(
                    "DELETE FROM folder_tags WHERE project=?1 AND path=?2",
                    params![project, p],
                ) {
                    removed += n;
                }
            }
        }
    }

    set_app_setting(conn, "last_orphan_cleanup", &today)?;
    Ok(removed)
}

/// Maps low-level errors for callers that need the `CoreError` alias.
#[allow(dead_code)]
pub fn as_core_error<E: Into<rusqlite::Error>>(e: E) -> CoreError {
    CoreError::Sqlite(e.into())
}

#[cfg(test)]
mod tests {
    use super::*;
    use tempfile::TempDir;

    fn temp_db() -> (TempDir, Connection) {
        let dir = TempDir::new().unwrap();
        let conn = init(&dir.path().join(".office_index.db")).unwrap();
        (dir, conn)
    }

    #[test]
    fn creates_all_v0465_tables_and_fts_indexes() {
        let (_dir, conn) = temp_db();
        let tables = list_tables(&conn).unwrap();
        for t in CONTRACT_TABLES.iter().chain(EXTRA_CORE_TABLES.iter()) {
            assert!(tables.contains(&t.to_string()), "missing table: {}", t);
        }
        for t in FTS_TABLES {
            assert!(tables.contains(&t.to_string()), "missing FTS table: {}", t);
        }
        // Ensure no contract table was forgotten.
        assert_eq!(CONTRACT_TABLES.len(), 24);
        assert_eq!(CONTRACT_TABLES.len() + EXTRA_CORE_TABLES.len(), 25);

        // Triggers.
        let triggers: Vec<String> = conn
            .prepare("SELECT name FROM sqlite_master WHERE type='trigger'")
            .unwrap()
            .query_map([], |r| r.get(0))
            .unwrap()
            .flatten()
            .collect();
        for trig in [
            "ignore_dot_tasks_insert",
            "ignore_dot_tasks_update",
            "task_fts_ai",
            "task_fts_ad",
            "task_fts_au",
            "files_fts_ai",
            "files_fts_ad",
            "files_fts_au",
            "files_fts_tag_ai",
            "files_fts_tag_ad",
        ] {
            assert!(triggers.contains(&trig.to_string()), "missing trigger: {}", trig);
        }
    }

    #[test]
    fn pragmas_match_python() {
        let (_dir, conn) = temp_db();
        let journal: String = conn
            .query_row("PRAGMA journal_mode", [], |r| r.get(0))
            .unwrap();
        assert_eq!(journal.to_lowercase(), "wal");
        let sync: i64 = conn
            .query_row("PRAGMA synchronous", [], |r| r.get(0))
            .unwrap();
        assert_eq!(sync, 1, "NORMAL");
        let timeout: i64 = conn
            .query_row("PRAGMA busy_timeout", [], |r| r.get(0))
            .unwrap();
        assert_eq!(timeout, 30_000);
    }

    #[test]
    fn dot_tasks_rows_are_ignored_by_triggers() {
        let (_dir, conn) = temp_db();
        conn.execute(
            "INSERT INTO files(path,project,rel,name,ext,size,mtime,indexed) VALUES('P/.tasks/a.json','P','.tasks/a.json','a.json','.json',1,1.0,'x')",
            [],
        )
        .unwrap();
        conn.execute(
            "INSERT INTO files(path,project,rel,name,ext,size,mtime,indexed) VALUES('P/sub/.tasks','P','sub/.tasks','.tasks','',1,1.0,'x')",
            [],
        )
        .unwrap();
        let count: i64 = conn
            .query_row("SELECT COUNT(*) FROM files", [], |r| r.get(0))
            .unwrap();
        assert_eq!(count, 0, ".tasks rows must be ignored on INSERT");

        conn.execute(
            "INSERT INTO files(path,project,rel,name,ext,size,mtime,indexed) VALUES('P/plan.dwg','P','plan.dwg','plan.dwg','.dwg',10,1.0,'x')",
            [],
        )
        .unwrap();
        conn.execute(
            "UPDATE files SET rel='.tasks/plan.dwg' WHERE path='P/plan.dwg'",
            [],
        )
        .unwrap();
        let rel: String = conn
            .query_row("SELECT rel FROM files WHERE path='P/plan.dwg'", [], |r| r.get(0))
            .unwrap();
        assert_eq!(rel, "plan.dwg", ".tasks UPDATE must be ignored");
    }

    #[test]
    fn files_fts_tracks_files_and_tags() {
        let (_dir, conn) = temp_db();
        conn.execute(
            "INSERT INTO files(path,project,rel,name,ext,size,mtime,indexed) VALUES('P/plan.dwg','P','plan.dwg','General Plan','.dwg',10,1.0,'x')",
            [],
        )
        .unwrap();
        let hits: i64 = conn
            .query_row(
                "SELECT COUNT(*) FROM files_fts WHERE files_fts MATCH 'General'",
                [],
                |r| r.get(0),
            )
            .unwrap();
        assert_eq!(hits, 1);

        conn.execute(
            "INSERT INTO tags(path,tag) VALUES('P/plan.dwg','معتمد')",
            [],
        )
        .unwrap();
        // Tag update is reflected after delete+reinsert.
        conn.execute("DELETE FROM tags WHERE path='P/plan.dwg' AND tag='معتمد'", [])
            .unwrap();
        let after: i64 = conn
            .query_row(
                "SELECT COUNT(*) FROM files_fts WHERE files_fts MATCH 'معتمد'",
                [],
                |r| r.get(0),
            )
            .unwrap();
        assert_eq!(after, 0);

        conn.execute("DELETE FROM files WHERE path='P/plan.dwg'", [])
            .unwrap();
        let remaining: i64 = conn
            .query_row("SELECT COUNT(*) FROM files_fts", [], |r| r.get(0))
            .unwrap();
        assert_eq!(remaining, 0);
    }

    #[test]
    fn task_fts_triggers_are_live() {
        let (_dir, conn) = temp_db();
        conn.execute(
            "INSERT INTO tasks(title,description,project,tags,created_at,updated_at) \
             VALUES('Review DWG','Check axes','Tower','CAD',datetime('now'),datetime('now'))",
            [],
        )
        .unwrap();
        let hits: i64 = conn
            .query_row(
                "SELECT COUNT(*) FROM task_fts WHERE task_fts MATCH 'Review'",
                [],
                |r| r.get(0),
            )
            .unwrap();
        assert_eq!(hits, 1);
    }

    #[test]
    fn app_settings_activity_and_legacy_columns_upgrade() {
        let dir = TempDir::new().unwrap();
        let db_path = dir.path().join("legacy.db");
        // Simulate a pre-v0.46.5 database (old tasks/view_state/recycle_bin layouts).
        {
            let raw = Connection::open(&db_path).unwrap();
            raw.execute_batch(
                "CREATE TABLE tasks(id INTEGER PRIMARY KEY AUTOINCREMENT,title TEXT NOT NULL,description TEXT NOT NULL DEFAULT '',project TEXT NOT NULL DEFAULT '',due_date TEXT,priority INTEGER NOT NULL DEFAULT 2,tags TEXT NOT NULL DEFAULT '',created_at TEXT NOT NULL,updated_at TEXT NOT NULL,completed_at TEXT,attachments TEXT NOT NULL DEFAULT '[]',document_rel TEXT);\
                 CREATE TABLE project_view_state(project TEXT PRIMARY KEY,current_rel TEXT);\
                 CREATE TABLE recycle_bin(id INTEGER PRIMARY KEY AUTOINCREMENT, project TEXT, original_path TEXT, deleted_at TEXT);",
            )
            .unwrap();
        }
        let conn = init(&db_path).unwrap();
        let task_cols = column_names(&conn, "tasks");
        for col in ["start_time", "end_time", "rich_text", "subtasks", "recurrence", "document_mtime"] {
            assert!(task_cols.contains(&col.to_string()), "upgrade missed tasks.{}", col);
        }
        assert!(column_names(&conn, "project_view_state").contains(&"tag_filter".to_string()));
        assert!(column_names(&conn, "recycle_bin").contains(&"bin_path".to_string()));

        assert_eq!(get_app_setting(&conn, "nope"), None);
        set_app_setting(&conn, "k", "v").unwrap();
        assert_eq!(get_app_setting(&conn, "k").as_deref(), Some("v"));

        let id = log_activity(&conn, "P", "scan", "indexed 3", Some("P/a.dwg")).unwrap();
        assert!(id > 0);
        let details: String = conn
            .query_row("SELECT details FROM activity_log WHERE id=?1", params![id], |r| r.get(0))
            .unwrap();
        assert_eq!(details, "indexed 3");
    }

    #[test]
    fn history_and_orphan_cleanup_run_once_per_day() {
        let dir = TempDir::new().unwrap();
        let db_path = dir.path().join(".office_index.db");
        let conn = init(&db_path).unwrap();

        conn.execute(
            "INSERT INTO file_changes(project,path,kind,changed_at) VALUES('P','P/a.dwg','add','2000-01-01 00:00')",
            [],
        )
        .unwrap();
        let removed = cleanup_history(&conn, HISTORY_RETENTION_DAYS, false).unwrap();
        assert_eq!(removed, 1);
        // Second run same day is a no-op unless forced.
        assert_eq!(cleanup_history(&conn, HISTORY_RETENTION_DAYS, false).unwrap(), 0);

        let log_root = dir.path().join("Log");
        std::fs::create_dir_all(log_root.join("P/real_dir")).unwrap();
        conn.execute(
            "INSERT INTO project_scan_state(project,initial_scan_done) VALUES('P',1)",
            [],
        )
        .unwrap();
        conn.execute(
            "INSERT INTO files(path,project,rel,name,ext,size,mtime,indexed) VALUES('P/a.dwg','P','a.dwg','a.dwg','.dwg',1,1.0,'x')",
            [],
        )
        .unwrap();
        conn.execute(
            "INSERT INTO file_links(project,path1,path2) VALUES('P','P/a.dwg','P/missing.dwg')",
            [],
        )
        .unwrap();
        conn.execute(
            "INSERT INTO favorites(project,path,kind,created) VALUES('P','P/missing.dwg','file','2024')",
            [],
        )
        .unwrap();
        conn.execute(
            "INSERT INTO folder_tags(project,path,tag,created) VALUES('P','real_dir','tag','2024'),('P','gone_dir','tag','2024')",
            [],
        )
        .unwrap();
        let removed = cleanup_orphans(&conn, &log_root, true).unwrap();
        assert_eq!(removed, 3);
        let left_links: i64 = conn
            .query_row("SELECT COUNT(*) FROM file_links", [], |r| r.get(0))
            .unwrap();
        let left_tags: i64 = conn
            .query_row("SELECT COUNT(*) FROM folder_tags", [], |r| r.get(0))
            .unwrap();
        assert_eq!(left_links, 0);
        assert_eq!(left_tags, 1);
    }
}
