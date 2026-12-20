//! Native Rust instant search engine — replaces `Everything.exe`.
//!
//! Five modes (`all`, `name`, `path`, `ext`, `tag`) over the additive SQLite
//! `files_fts` FTS5 index (name / rel / tags) joined with a tags lookup, a
//! favorite lookup and relation-tree link lookup. Quoted phrases and
//! multi-token AND matching are supported. Result rows carry the `★` favorite
//! and `<->` relation flags. Search state / saved searches / history are
//! persisted in the v0.46.5-compatible tables.

use crate::collections::get_item_preview;
use crate::file_ops::{clean_abs_lossy, path_cmp_key, project_scope};
use crate::{CoreError, CoreResult};
use rusqlite::{params, Connection};
use serde::{Deserialize, Serialize};
use std::collections::{HashMap, HashSet};
use std::path::Path;
use std::time::Instant;

// ---------------------------------------------------------------------------
// DTOs
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct SearchResult {
    pub path: String,
    pub rel: String,
    pub name: String,
    pub ext: String,
    pub size: i64,
    pub mtime: Option<f64>,
    pub favorite: bool,
    pub is_linked: bool,
    pub tags: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct SearchResponse {
    pub query: String,
    pub mode: String,
    pub file_type: String,
    pub results: Vec<SearchResult>,
    pub total: usize,
    pub truncated: bool,
    pub elapsed_ms: f64,
    pub tokens: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ProjectSearchState {
    pub project: String,
    pub query: String,
    pub mode: String,
    pub file_type: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct SavedSearch {
    pub query: String,
    pub mode: String,
    pub created: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct SearchHistoryItem {
    pub query: String,
    pub mode: String,
    pub searched_at: String,
}

// ---------------------------------------------------------------------------
// Extension categories (shared by search file-type pills and preview routing)
// ---------------------------------------------------------------------------

pub const EXT_PDF: [&str; 1] = [".pdf"];
pub const EXT_CAD: [&str; 2] = [".dwg", ".dxf"];
pub const EXT_EXCEL: [&str; 7] = [".xlsx", ".xlsm", ".xls", ".xlsb", ".csv", ".tsv", ".ods"];
pub const EXT_WORD: [&str; 4] = [".docx", ".doc", ".rtf", ".odt"];
pub const EXT_IMAGE: [&str; 10] = [
    ".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".svg", ".ico",
];
pub const EXT_VIDEO: [&str; 12] = [
    ".mp4", ".webm", ".mov", ".m4v", ".mkv", ".avi", ".wmv", ".flv", ".ts", ".mpg", ".mpeg", ".3gp",
];
pub const EXT_AUDIO: [&str; 7] = [".mp3", ".wav", ".ogg", ".m4a", ".flac", ".aac", ".wma"];
pub const EXT_ARCHIVE: [&str; 11] = [
    ".zip", ".rar", ".7z", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".tbz2", ".txz", ".tar.gz",
];
pub const EXT_TEXT: [&str; 30] = [
    ".txt", ".md", ".markdown", ".json", ".log", ".xml", ".yml", ".yaml", ".ini", ".cfg", ".conf",
    ".toml", ".rs", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".py", ".css", ".scss", ".less",
    ".html", ".htm", ".sql", ".bat", ".cmd", ".ps1", ".sh",
];

/// All extensions claimed by a named category.
pub fn category_exts(category: &str) -> Vec<&'static str> {
    match category {
        "pdf" => EXT_PDF.to_vec(),
        "cad" => EXT_CAD.to_vec(),
        "excel" => EXT_EXCEL.to_vec(),
        "word" => EXT_WORD.to_vec(),
        "image" => EXT_IMAGE.to_vec(),
        "video" => EXT_VIDEO.to_vec(),
        "audio" => EXT_AUDIO.to_vec(),
        "archive" => EXT_ARCHIVE.to_vec(),
        "text" => EXT_TEXT.to_vec(),
        _ => Vec::new(),
    }
}

/// Returns the category id for an extension (`".pdf"` etc.).
pub fn category_for_ext(ext: &str) -> &'static str {
    let e = ext.to_lowercase();
    for (name, list) in [
        ("pdf", &EXT_PDF[..]),
        ("cad", &EXT_CAD[..]),
        ("excel", &EXT_EXCEL[..]),
        ("word", &EXT_WORD[..]),
        ("image", &EXT_IMAGE[..]),
        ("video", &EXT_VIDEO[..]),
        ("audio", &EXT_AUDIO[..]),
        ("archive", &EXT_ARCHIVE[..]),
        ("text", &EXT_TEXT[..]),
    ] {
        if list.contains(&e.as_str()) {
            return name;
        }
    }
    "other"
}

fn known_exts() -> Vec<&'static str> {
    let mut all = Vec::new();
    for c in ["pdf", "cad", "excel", "word", "image", "video", "audio", "archive", "text"] {
        all.extend(category_exts(c));
    }
    all
}

// ---------------------------------------------------------------------------
// Query parsing
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, PartialEq)]
enum Token {
    Word(String),
    Phrase(String),
}

/// Splits a query into words and quoted phrases, preserving token order.
/// Empty quotes and punctuation-only tokens are ignored. The returned display
/// tokens are also used by the UI to highlight matches.
fn parse_tokens(query: &str) -> Vec<Token> {
    let mut tokens = Vec::new();
    let mut chars = query.chars().peekable();
    let mut current = String::new();
    let flush_word = |buf: &mut String, out: &mut Vec<Token>| {
        let t = buf.trim().to_string();
        buf.clear();
        if !t.is_empty() && t.chars().any(|c| c.is_alphanumeric()) {
            out.push(Token::Word(t));
        }
    };
    while let Some(ch) = chars.next() {
        match ch {
            '"' | '“' | '”' | '«' | '»' => {
                flush_word(&mut current, &mut tokens);
                let mut phrase = String::new();
                let mut closed = false;
                for c2 in chars.by_ref() {
                    if matches!(c2, '"' | '“' | '”' | '«' | '»') {
                        closed = true;
                        break;
                    }
                    phrase.push(c2);
                }
                let p = phrase.trim().to_string();
                if p.chars().any(|c| c.is_alphanumeric()) {
                    let _ = closed;
                    tokens.push(Token::Phrase(p));
                }
            }
            c if c.is_whitespace() => flush_word(&mut current, &mut tokens),
            _ => current.push(ch),
        }
    }
    flush_word(&mut current, &mut tokens);
    tokens
}

fn fts_escape(text: &str) -> String {
    text.replace('"', "\"\"")
}

fn fts_query_for(mode: &str, tokens: &[Token]) -> String {
    let column = match mode {
        "name" => "{name} : ",
        "path" => "{rel} : ",
        "tag" => "{tags} : ",
        _ => "{name rel tags} : ",
    };
    let parts: Vec<String> = tokens
        .iter()
        .map(|t| match t {
            Token::Word(w) => format!("\"{}\"*", fts_escape(w)),
            Token::Phrase(p) => format!("\"{}\"", fts_escape(p)),
        })
        .collect();
    format!("{column}({})", parts.join(" "))
}

fn normalize_mode(mode: &str) -> &'static str {
    match mode.trim().to_lowercase().as_str() {
        "name" => "name",
        "path" => "path",
        "ext" => "ext",
        "tag" => "tag",
        _ => "all",
    }
}

fn normalize_file_type(file_type: &str) -> String {
    let t = file_type.trim().to_lowercase();
    if t.is_empty() {
        "all".to_string()
    } else {
        t
    }
}

fn display_tokens(tokens: &[Token]) -> Vec<String> {
    tokens
        .iter()
        .map(|t| match t {
            Token::Word(w) | Token::Phrase(w) => w.clone(),
        })
        .collect()
}

// ---------------------------------------------------------------------------
// Context sets: favorites, linked paths, tags
// ---------------------------------------------------------------------------

fn load_favorites(conn: &Connection, project: &str) -> CoreResult<HashSet<String>> {
    let mut stmt = conn.prepare(
        "SELECT lower(path) FROM favorites WHERE project=?1 AND kind IN ('file','folder')",
    )?;
    let rows = stmt.query_map(params![project], |r| r.get::<_, Option<String>>(0))?;
    let mut set = HashSet::new();
    for row in rows.flatten().flatten() {
        set.insert(row);
    }
    Ok(set)
}

fn load_linked(conn: &Connection, project: &str, root: &Path) -> CoreResult<HashSet<String>> {
    let mut set = HashSet::new();
    let project_key = project.to_lowercase();
    let mut stmt = conn.prepare(
        "SELECT t.project, n.file_path, n.rel_path FROM relation_nodes n \
         JOIN relation_trees t ON t.tree_id = n.tree_id",
    )?;
    let rows = stmt.query_map([], |r| {
        Ok((
            r.get::<_, Option<String>>(0)?.unwrap_or_default(),
            r.get::<_, Option<String>>(1)?.unwrap_or_default(),
            r.get::<_, Option<String>>(2)?.unwrap_or_default(),
        ))
    })?;
    for row in rows.flatten() {
        if row.0.to_lowercase() != project_key {
            continue;
        }
        let rel = row.2.trim().replace('\\', "/");
        let resolved = if !rel.is_empty() {
            let cand = root.join(rel.replace('/', std::path::MAIN_SEPARATOR_STR));
            if cand.exists() {
                clean_abs_lossy(&cand)
            } else {
                resolve_fallback(root, &row.1)
            }
        } else {
            resolve_fallback(root, &row.1)
        };
        if !resolved.as_os_str().is_empty() {
            set.insert(path_cmp_key(&resolved.to_string_lossy()));
        }
    }
    Ok(set)
}

fn resolve_fallback(root: &Path, raw: &str) -> std::path::PathBuf {
    let raw = raw.trim();
    if raw.is_empty() {
        return std::path::PathBuf::new();
    }
    let p = Path::new(raw);
    let cand = if p.is_absolute() {
        p.to_path_buf()
    } else {
        root.join(raw.replace('/', std::path::MAIN_SEPARATOR_STR))
    };
    clean_abs_lossy(&cand)
}

fn load_tags_map(conn: &Connection, project: &str) -> CoreResult<HashMap<String, Vec<String>>> {
    let mut map: HashMap<String, Vec<String>> = HashMap::new();
    let mut stmt = conn.prepare(
        "SELECT lower(f.path), t.tag FROM tags t JOIN files f ON lower(f.path)=lower(t.path) \
         WHERE f.project=?1 ORDER BY t.tag",
    )?;
    let rows = stmt.query_map(params![project], |r| {
        Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?))
    })?;
    for row in rows.flatten() {
        let list = map.entry(row.0).or_default();
        if !list.contains(&row.1) {
            list.push(row.1);
        }
    }
    Ok(map)
}

// ---------------------------------------------------------------------------
// Search
// ---------------------------------------------------------------------------

/// Runs an instant search for `query` under the given mode / file-type filter.
pub fn search_project(
    conn: &Connection,
    log_root: &Path,
    project: &str,
    query: &str,
    mode: &str,
    file_type: &str,
    limit: Option<usize>,
) -> CoreResult<SearchResponse> {
    let started = Instant::now();
    let scope = project_scope(project, log_root)?;
    let mode = normalize_mode(mode);
    let file_type = normalize_file_type(file_type);
    let limit = limit.unwrap_or(10_000).clamp(1, 10_000);
    let raw_query = query.trim().to_string();
    let tokens = parse_tokens(&raw_query);

    // Build the SQL with optional WHERE fragments and positional params.
    let mut where_parts: Vec<String> = vec!["f.project = ?1".to_string()];
    let mut bind: Vec<String> = vec![scope.project.clone()];
    let mut from = "FROM files f".to_string();

    if mode == "ext" {
        // Extension mode: each whitespace/comma separated token is an extension
        // filter (OR across extension tokens, e.g. "pdf, dwg").
        let exts: Vec<String> = raw_query
            .split(|c: char| c.is_whitespace() || c == ',' || c == ';' || c == '"')
            .map(|s| s.trim().trim_start_matches('.').to_lowercase())
            .filter(|s| !s.is_empty() && s.chars().any(|c| c.is_alphanumeric()))
            .map(|s| format!(".{s}"))
            .collect();
        if !exts.is_empty() {
            let placeholders: Vec<String> = (0..exts.len()).map(|i| format!("?{}", i + 2)).collect();
            where_parts.push(format!("lower(coalesce(f.ext,'')) IN ({})", placeholders.join(",")));
            bind.extend(exts);
        }
    } else if !tokens.is_empty() {
        from = "FROM files_fts JOIN files f ON f.rowid = files_fts.rowid".to_string();
        let fts = fts_query_for(mode, &tokens);
        bind.push(fts);
        where_parts.insert(0, format!("files_fts MATCH ?{}", bind.len()));
    } else if mode == "tag" {
        where_parts.push(
            "EXISTS (SELECT 1 FROM tags t WHERE lower(t.path)=lower(f.path) AND trim(coalesce(t.tag,''))<>'')"
                .to_string(),
        );
    }

    // File-type category filter.
    if file_type != "all" {
        if file_type == "other" {
            let known = known_exts();
            let placeholders: Vec<String> = (0..known.len())
                .map(|i| format!("?{}", bind.len() + i + 1))
                .collect();
            where_parts.push(format!(
                "lower(coalesce(f.ext,'')) NOT IN ({})",
                placeholders.join(",")
            ));
            bind.extend(known.iter().map(|s| s.to_string()));
        } else {
            let exts = category_exts(&file_type);
            if !exts.is_empty() {
                let placeholders: Vec<String> = (0..exts.len())
                    .map(|i| format!("?{}", bind.len() + i + 1))
                    .collect();
                where_parts.push(format!(
                    "lower(coalesce(f.ext,'')) IN ({})",
                    placeholders.join(",")
                ));
                bind.extend(exts.iter().map(|s| s.to_string()));
            } else {
                // Unknown category → no matches, honestly.
                where_parts.push("1 = 0".to_string());
            }
        }
    }

    let limit_idx = bind.len() + 1;
    let sql = format!(
        "SELECT f.path, coalesce(f.rel,''), coalesce(f.name,''), coalesce(f.ext,''), \
                coalesce(f.size,0), f.mtime \
         {from} WHERE {} ORDER BY coalesce(f.mtime,0) DESC, coalesce(f.name,'') COLLATE NOCASE ASC \
         LIMIT ?{limit_idx}",
        where_parts.join(" AND ")
    );
    bind.push((limit + 1).to_string());

    let mut stmt = conn.prepare(&sql)?;
    let params_refs: Vec<&dyn rusqlite::ToSql> = bind
        .iter()
        .map(|s| s as &dyn rusqlite::ToSql)
        .collect();
    let rows = stmt.query_map(params_refs.as_slice(), |r| {
        Ok((
            r.get::<_, String>(0)?,
            r.get::<_, String>(1)?,
            r.get::<_, String>(2)?,
            r.get::<_, String>(3)?,
            r.get::<_, i64>(4)?,
            r.get::<_, Option<f64>>(5)?,
        ))
    })?;
    let mut raw_rows = Vec::with_capacity(limit.min(4096));
    for row in rows {
        raw_rows.push(row?);
    }
    let truncated = raw_rows.len() > limit;
    if raw_rows.len() > limit {
        raw_rows.truncate(limit);
    }

    let favorites = load_favorites(conn, &scope.project)?;
    let linked = load_linked(conn, &scope.project, &scope.root)?;
    let tags = load_tags_map(conn, &scope.project)?;

    let results: Vec<SearchResult> = raw_rows
        .into_iter()
        .map(|(path, rel, name, ext, size, mtime)| {
            let key_low = path.to_lowercase();
            let key_cmp = path_cmp_key(&path);
            SearchResult {
                favorite: favorites.contains(&key_low),
                is_linked: linked.contains(&key_cmp),
                tags: tags.get(&key_low).cloned().unwrap_or_default(),
                path,
                rel,
                name,
                ext,
                size,
                mtime,
            }
        })
        .collect();

    let elapsed_ms = started.elapsed().as_secs_f64() * 1000.0;
    let response_tokens = if mode == "ext" {
        raw_tokens(raw_query.as_str())
    } else {
        display_tokens(&tokens)
    };
    Ok(SearchResponse {
        query: raw_query,
        mode: mode.to_string(),
        file_type,
        total: results.len(),
        truncated,
        elapsed_ms,
        tokens: response_tokens,
        results,
    })
}

fn raw_tokens(query: &str) -> Vec<String> {
    query
        .split(|c: char| c.is_whitespace() || c == ',' || c == ';' || c == '"')
        .map(|s| s.trim().trim_start_matches('.').to_string())
        .filter(|s| !s.is_empty())
        .collect()
}

/// Returns full preview details for a search result (delegates to collections).
pub fn preview_for_result(
    conn: &Connection,
    log_root: &Path,
    project: &str,
    path: &str,
) -> CoreResult<crate::collections::PreviewDetails> {
    get_item_preview(conn, log_root, project, path)
}

// ---------------------------------------------------------------------------
// Persisted search state / saved searches / history
// ---------------------------------------------------------------------------

pub fn load_search_state(
    conn: &Connection,
    project: &str,
) -> CoreResult<ProjectSearchState> {
    let scope_project = project.trim().to_string();
    let row = conn
        .query_row(
            "SELECT coalesce(query,''), coalesce(mode,'all'), coalesce(file_type,'all') \
             FROM project_search_state WHERE project=?1",
            params![scope_project],
            |r| {
                Ok((
                    r.get::<_, String>(0)?,
                    r.get::<_, String>(1)?,
                    r.get::<_, String>(2)?,
                ))
            },
        )
        .ok();
    let (query, mode, file_type) = row.unwrap_or_default();
    Ok(ProjectSearchState {
        project: project.to_string(),
        query,
        mode: if mode.is_empty() { "all".to_string() } else { mode },
        file_type: if file_type.is_empty() {
            "all".to_string()
        } else {
            file_type
        },
    })
}

pub fn save_search_state(
    conn: &Connection,
    project: &str,
    query: &str,
    mode: &str,
    file_type: &str,
) -> CoreResult<ProjectSearchState> {
    let mode = normalize_mode(mode);
    let file_type = normalize_file_type(file_type);
    conn.execute(
        "INSERT INTO project_search_state(project,query,mode,file_type) VALUES(?1,?2,?3,?4) \
         ON CONFLICT(project) DO UPDATE SET query=excluded.query, mode=excluded.mode, \
         file_type=excluded.file_type",
        params![project, query, mode, file_type],
    )?;
    Ok(ProjectSearchState {
        project: project.to_string(),
        query: query.to_string(),
        mode: mode.to_string(),
        file_type,
    })
}

pub fn list_saved_searches(conn: &Connection, project: &str) -> CoreResult<Vec<SavedSearch>> {
    let mut stmt = conn.prepare(
        "SELECT query, mode, coalesce(created,'') FROM saved_searches WHERE project=?1 \
         ORDER BY created DESC, query COLLATE NOCASE ASC",
    )?;
    let rows = stmt.query_map(params![project], |r| {
        Ok(SavedSearch {
            query: r.get(0)?,
            mode: r.get(1)?,
            created: r.get(2)?,
        })
    })?;
    Ok(rows.flatten().collect())
}

pub fn save_search(
    conn: &Connection,
    project: &str,
    query: &str,
    mode: &str,
) -> CoreResult<Vec<SavedSearch>> {
    let q = query.trim();
    if q.is_empty() {
        return Err(CoreError::Other("لا يمكن حفظ بحث فارغ.".to_string()));
    }
    let mode = normalize_mode(mode);
    conn.execute(
        "INSERT INTO saved_searches(project,query,mode,created) VALUES(?1,?2,?3,?4) \
         ON CONFLICT(project,query,mode) DO UPDATE SET created=excluded.created",
        params![project, q, mode, crate::db::now_stamp()],
    )?;
    list_saved_searches(conn, project)
}

pub fn delete_saved_search(
    conn: &Connection,
    project: &str,
    query: &str,
    mode: &str,
) -> CoreResult<Vec<SavedSearch>> {
    let mode = normalize_mode(mode);
    conn.execute(
        "DELETE FROM saved_searches WHERE project=?1 AND query=?2 AND mode=?3",
        params![project, query, mode],
    )?;
    list_saved_searches(conn, project)
}

pub fn list_search_history(
    conn: &Connection,
    project: &str,
    limit: Option<usize>,
) -> CoreResult<Vec<SearchHistoryItem>> {
    let limit = limit.unwrap_or(20).clamp(1, 20) as i64;
    let mut stmt = conn.prepare(
        "SELECT query, mode, coalesce(searched_at,'') FROM search_history WHERE project=?1 \
         ORDER BY searched_at DESC, rowid DESC LIMIT ?2",
    )?;
    let rows = stmt.query_map(params![project, limit], |r| {
        Ok(SearchHistoryItem {
            query: r.get(0)?,
            mode: r.get(1)?,
            searched_at: r.get(2)?,
        })
    })?;
    Ok(rows.flatten().collect())
}

/// Records a search entry and trims the project history to the last 20 entries.
pub fn record_search_history(
    conn: &Connection,
    project: &str,
    query: &str,
    mode: &str,
) -> CoreResult<Vec<SearchHistoryItem>> {
    let q = query.trim();
    if q.is_empty() {
        return list_search_history(conn, project, None);
    }
    let mode = normalize_mode(mode);
    let now = crate::db::now_stamp();
    conn.execute(
        "INSERT INTO search_history(project,query,mode,searched_at) VALUES(?1,?2,?3,?4) \
         ON CONFLICT(project,query,mode) DO UPDATE SET searched_at=excluded.searched_at",
        params![project, q, mode, now],
    )?;
    conn.execute(
        "DELETE FROM search_history WHERE project=?1 AND rowid NOT IN ( \
            SELECT rowid FROM search_history WHERE project=?1 \
            ORDER BY searched_at DESC, rowid DESC LIMIT 20)",
        params![project],
    )?;
    list_search_history(conn, project, None)
}

pub fn clear_search_history(conn: &Connection, project: &str) -> CoreResult<usize> {
    let n = conn.execute(
        "DELETE FROM search_history WHERE project=?1",
        params![project],
    )?;
    Ok(n)
}

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------

#[cfg(test)]
mod tests {
    use super::*;
    use crate::db;
    use std::fs;
    use tempfile::TempDir;

    fn setup() -> (TempDir, Connection, std::path::PathBuf) {
        let tmp = TempDir::new().unwrap();
        let app_data = tmp.path().join("app_data");
        fs::create_dir_all(&app_data).unwrap();
        let conn = db::init(&app_data.join("test.db")).unwrap();
        let log_root = tmp.path().join("LOG");
        let project_dir = log_root.join("Proj");
        for rel in [
            "docs/fire alarm plan.pdf",
            "drawings/plan-A.dwg",
            "sheets/boq.xlsx",
            "docs/safety notes.txt",
        ] {
            let p = project_dir.join(rel.replace('/', std::path::MAIN_SEPARATOR_STR));
            fs::create_dir_all(p.parent().unwrap()).unwrap();
            fs::write(&p, b"x").unwrap();
        }
        (tmp, conn, log_root)
    }

    #[allow(clippy::too_many_arguments)]
    fn insert_file(
        conn: &Connection,
        log_root: &Path,
        project: &str,
        rel: &str,
        ext: &str,
        size: i64,
        mtime: f64,
        tags: &[&str],
    ) -> String {
        let abs = log_root
            .join(project)
            .join(rel.replace('/', std::path::MAIN_SEPARATOR_STR));
        let abs = crate::file_ops::clean_abs(&abs);
        let path = abs.to_string_lossy().to_string();
        let name = abs
            .file_name()
            .map(|n| n.to_string_lossy().to_string())
            .unwrap_or_default();
        conn.execute(
            "INSERT INTO files(path,project,rel,name,ext,size,mtime,last_open,indexed) \
             VALUES(?1,?2,?3,?4,?5,?6,?7,NULL,'2026-01-01 10:00')",
            params![path, project, rel, name, ext, size, mtime],
        )
        .unwrap();
        for t in tags {
            conn.execute(
                "INSERT OR IGNORE INTO tags(path,tag) VALUES(?1,?2)",
                params![path, t],
            )
            .unwrap();
        }
        path
    }

    fn seed(conn: &Connection, log_root: &Path) {
        insert_file(
            conn,
            log_root,
            "Proj",
            "docs/fire alarm plan.pdf",
            ".pdf",
            1200,
            100.0,
            &["معتمد", "safety"],
        );
        let dwg = insert_file(
            conn,
            log_root,
            "Proj",
            "drawings/plan-A.dwg",
            ".dwg",
            4200,
            200.0,
            &["safety"],
        );
        insert_file(
            conn,
            log_root,
            "Proj",
            "sheets/boq.xlsx",
            ".xlsx",
            900,
            300.0,
            &["معتمد"],
        );
        insert_file(
            conn,
            log_root,
            "Proj",
            "docs/safety notes.txt",
            ".txt",
            50,
            400.0,
            &[],
        );
        // Favorite + relation tree link flags for the DWG.
        conn.execute(
            "INSERT INTO favorites(project,path,kind,created) VALUES('Proj',?1,'file','2026-01-01 10:00')",
            params![dwg.to_lowercase()],
        )
        .unwrap();
        conn.execute(
            "INSERT INTO relation_trees(tree_id,project,name,description,created_at,updated_at) \
             VALUES('t1','Proj','Fire System','', '2026-01-01', '2026-01-01')",
            [],
        )
        .unwrap();
        conn.execute(
            "INSERT INTO relation_nodes(node_id,tree_id,file_path,rel_path,label,created_at) \
             VALUES('n1','t1',?1,'drawings/plan-A.dwg','main','2026-01-01')",
            params![dwg],
        )
        .unwrap();
    }

    fn names(resp: &SearchResponse) -> Vec<String> {
        let mut v: Vec<String> = resp.results.iter().map(|r| r.name.clone()).collect();
        v.sort();
        v
    }

    #[test]
    fn search_supports_all_five_modes_and_flags() {
        let (_tmp, conn, log_root) = setup();
        seed(&conn, &log_root);

        // 1) all — multi-token AND across name / rel / tags.
        let all = search_project(&conn, &log_root, "Proj", "fire plan", "all", "all", None).unwrap();
        assert_eq!(names(&all), vec!["fire alarm plan.pdf".to_string()]);
        assert_eq!(all.mode, "all");

        // all matches tags too: the PDF carries the tag "safety", the DWG and
        // the notes match through tag / file name.
        let by_tag = search_project(&conn, &log_root, "Proj", "safety", "all", "all", None).unwrap();
        assert_eq!(
            names(&by_tag),
            vec![
                "fire alarm plan.pdf".to_string(),
                "plan-A.dwg".to_string(),
                "safety notes.txt".to_string()
            ]
        );

        // 2) name — only file name.
        let name = search_project(&conn, &log_root, "Proj", "boq", "name", "all", None).unwrap();
        assert_eq!(names(&name), vec!["boq.xlsx".to_string()]);
        assert!(search_project(&conn, &log_root, "Proj", "drawings", "name", "all", None)
            .unwrap()
            .results
            .is_empty());

        // 3) path — relative path only (does not match file name tokens that are not in rel… rel includes name,
        //    so match a folder token instead).
        let path = search_project(&conn, &log_root, "Proj", "drawings", "path", "all", None).unwrap();
        assert_eq!(names(&path), vec!["plan-A.dwg".to_string()]);
        // Tags must not match in path mode ("معتمد" only exists as a tag).
        let path_tag = search_project(&conn, &log_root, "Proj", "معتمد", "path", "all", None).unwrap();
        assert!(path_tag.results.is_empty());

        // 4) ext — extension filter.
        let ext = search_project(&conn, &log_root, "Proj", "dwg", "ext", "all", None).unwrap();
        assert_eq!(names(&ext), vec!["plan-A.dwg".to_string()]);
        let ext_dot = search_project(&conn, &log_root, "Proj", ".XLSX", "ext", "all", None).unwrap();
        assert_eq!(names(&ext_dot), vec!["boq.xlsx".to_string()]);
        let ext_multi = search_project(&conn, &log_root, "Proj", "pdf, txt", "ext", "all", None).unwrap();
        assert_eq!(ext_multi.total, 2);

        // 5) tag — tags only.
        let tag = search_project(&conn, &log_root, "Proj", "معتمد", "tag", "all", None).unwrap();
        assert_eq!(
            names(&tag),
            vec!["boq.xlsx".to_string(), "fire alarm plan.pdf".to_string()]
        );
        assert!(search_project(&conn, &log_root, "Proj", "fire", "tag", "all", None)
            .unwrap()
            .results
            .is_empty());

        // Quoted phrases vs. reversed words.
        let phrase = search_project(&conn, &log_root, "Proj", "\"alarm plan\"", "all", "all", None).unwrap();
        assert_eq!(names(&phrase), vec!["fire alarm plan.pdf".to_string()]);
        let phrase_rev = search_project(&conn, &log_root, "Proj", "\"plan alarm\"", "all", "all", None).unwrap();
        assert!(phrase_rev.results.is_empty());
        let phrase_and = search_project(&conn, &log_root, "Proj", "\"fire alarm\" pdf", "all", "all", None).unwrap();
        assert_eq!(phrase_and.total, 1);

        // Favorite star flag.
        let fav = search_project(&conn, &log_root, "Proj", "plan-A", "name", "all", None).unwrap();
        assert_eq!(fav.results.len(), 1);
        assert!(fav.results[0].favorite, "favorite flag must be set");
        assert!(fav.results[0].is_linked, "relation flag must be set");
        assert_eq!(fav.results[0].tags, vec!["safety".to_string()]);
        let not_fav = search_project(&conn, &log_root, "Proj", "boq", "name", "all", None).unwrap();
        assert!(!not_fav.results[0].favorite);
        assert!(!not_fav.results[0].is_linked);

        // File-type pills.
        let pdf_only = search_project(&conn, &log_root, "Proj", "", "all", "pdf", None).unwrap();
        assert_eq!(names(&pdf_only), vec!["fire alarm plan.pdf".to_string()]);
        let cad_only = search_project(&conn, &log_root, "Proj", "plan", "all", "cad", None).unwrap();
        assert_eq!(names(&cad_only), vec!["plan-A.dwg".to_string()]);
        let other = search_project(&conn, &log_root, "Proj", "", "all", "other", None).unwrap();
        assert!(other.results.iter().all(|r| !r.ext.is_empty()));
        assert_eq!(other.total, 0, "all seeded extensions are known categories");
        let text_only = search_project(&conn, &log_root, "Proj", "", "all", "text", None).unwrap();
        assert_eq!(names(&text_only), vec!["safety notes.txt".to_string()]);

        // Empty query in tag mode returns only tagged files.
        let tagged = search_project(&conn, &log_root, "Proj", "", "tag", "all", None).unwrap();
        assert_eq!(tagged.total, 3);

        // Unknown project fails honestly.
        assert!(search_project(&conn, &log_root, "Nope", "x", "all", "all", None).is_err());
    }

    #[test]
    fn search_state_saved_and_history_persist() {
        let (_tmp, conn, log_root) = setup();
        seed(&conn, &log_root);

        let st = save_search_state(&conn, "Proj", "plan", "name", "cad").unwrap();
        assert_eq!(st.mode, "name");
        let loaded = load_search_state(&conn, "Proj").unwrap();
        assert_eq!(loaded.query, "plan");
        assert_eq!(loaded.mode, "name");
        assert_eq!(loaded.file_type, "cad");
        // Missing state falls back to defaults.
        let other = load_search_state(&conn, "Other").unwrap();
        assert_eq!(other.query, "");
        assert_eq!(other.mode, "all");
        assert_eq!(other.file_type, "all");

        let saved = save_search(&conn, "Proj", "fire alarm", "all").unwrap();
        assert_eq!(saved.len(), 1);
        assert_eq!(saved[0].query, "fire alarm");
        assert!(save_search(&conn, "Proj", "   ", "all").is_err());
        save_search(&conn, "Proj", "boq", "name").unwrap();
        let listed = list_saved_searches(&conn, "Proj").unwrap();
        assert_eq!(listed.len(), 2);
        let after_delete = delete_saved_search(&conn, "Proj", "boq", "name").unwrap();
        assert_eq!(after_delete.len(), 1);
        assert_eq!(after_delete[0].query, "fire alarm");

        // History trims to the last 20 entries.
        for i in 0..25 {
            record_search_history(&conn, "Proj", &format!("query-{i:02}"), "all").unwrap();
        }
        let history = list_search_history(&conn, "Proj", None).unwrap();
        assert_eq!(history.len(), 20);
        assert!(history.iter().any(|h| h.query == "query-24"));
        assert!(history.iter().any(|h| h.query == "query-05"));
        assert!(!history.iter().any(|h| h.query == "query-04"));
        // Empty queries are not recorded.
        let before = history.len();
        record_search_history(&conn, "Proj", "   ", "all").unwrap();
        assert_eq!(list_search_history(&conn, "Proj", None).unwrap().len(), before);
        // Clearing removes the project history only.
        record_search_history(&conn, "Other", "keep", "all").unwrap();
        clear_search_history(&conn, "Proj").unwrap();
        assert!(list_search_history(&conn, "Proj", None).unwrap().is_empty());
        assert_eq!(list_search_history(&conn, "Other", None).unwrap().len(), 1);
    }

    #[test]
    fn search_scales_to_ten_thousand_results() {
        let (_tmp, conn, log_root) = setup();
        let project_dir = log_root.join("Proj");
        fs::create_dir_all(&project_dir).unwrap();
        {
            let tx = conn.unchecked_transaction().unwrap();
            let base = project_dir.to_string_lossy().to_string();
            for i in 0..10_000u32 {
                let rel = format!("bulk/file_{i:05}.dwg");
                let path = format!("{base}{}bulk{}file_{i:05}.dwg", std::path::MAIN_SEPARATOR, std::path::MAIN_SEPARATOR);
                tx.execute(
                    "INSERT INTO files(path,project,rel,name,ext,size,mtime,last_open,indexed) \
                     VALUES(?1,'Proj',?2,?3,'.dwg',10,?4,NULL,'2026-01-01')",
                    params![path, rel, format!("file_{i:05}.dwg"), 1000.0 + i as f64],
                )
                .unwrap();
            }
            tx.commit().unwrap();
        }

        let t = Instant::now();
        let resp = search_project(&conn, &log_root, "Proj", "file_0", "all", "all", Some(10_000)).unwrap();
        let elapsed = t.elapsed();
        assert_eq!(resp.results.len(), 10_000);
        assert!(!resp.truncated);
        assert!(
            elapsed.as_millis() < 1000,
            "10k search took too long: {elapsed:?}"
        );

        // Limit + truncated flag.
        let limited = search_project(&conn, &log_root, "Proj", "file_09", "name", "all", Some(25)).unwrap();
        assert_eq!(limited.results.len(), 25);
        assert!(limited.truncated);

        // 10k limit cap.
        assert_eq!(search_project(&conn, &log_root, "Proj", "", "all", "all", Some(50_000)).unwrap().results.len(), 10_000);
    }

    #[test]
    fn parse_tokens_handles_phrases_and_punctuation() {
        let toks = parse_tokens("  \"fire alarm\"  plan \"\" --- pdf ");
        assert_eq!(
            toks,
            vec![
                Token::Phrase("fire alarm".to_string()),
                Token::Word("plan".to_string()),
                Token::Word("pdf".to_string()),
            ]
        );
        assert_eq!(
            fts_query_for("all", &toks),
            "{name rel tags} : (\"fire alarm\" \"plan\"* \"pdf\"*)"
        );
        assert_eq!(
            fts_query_for("tag", &[Token::Word("a\"b".to_string())]),
            "{tags} : (\"a\"\"b\"*)"
        );
        assert_eq!(category_for_ext(".XLSX"), "excel");
        assert_eq!(category_for_ext(".dwg"), "cad");
        assert_eq!(category_for_ext(".exe"), "other");
    }
}
