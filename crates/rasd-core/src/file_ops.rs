//! File operations inside a project (`LOG/<project>`):
//! strict path containment, folder creation, adding external files, copy/move,
//! renaming with full SQLite + relation migration, internal recycle bin,
//! favorites, view state and activity-log deletion.

use crate::config::write_json_atomic;
use crate::db::{log_activity, now_stamp};
use crate::projects::validate_project_name;
use crate::{CoreError, CoreResult};
use rand::Rng;
use rusqlite::{params, Connection, OptionalExtension};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::path::{Path, PathBuf};

// ---------------------------------------------------------------------------
// Path helpers
// ---------------------------------------------------------------------------

/// Strips the Windows `\\?\` verbatim prefix produced by `std::fs::canonicalize`.
pub fn strip_verbatim(raw: &str) -> String {
    if let Some(rest) = raw.strip_prefix(r"\\?\UNC\") {
        format!(r"\\{rest}")
    } else if let Some(rest) = raw.strip_prefix(r"\\?\") {
        rest.to_string()
    } else {
        raw.to_string()
    }
}

/// Case/normalization key mirroring Python `os.path.normcase`.
pub fn path_cmp_key(raw: &str) -> String {
    let stripped = strip_verbatim(raw);
    let unixish = if std::path::MAIN_SEPARATOR == '\\' {
        stripped.replace('/', "\\")
    } else {
        stripped
    };
    unixish.to_lowercase()
}

/// Lexical absolute path (no filesystem access).
pub fn lexical_abs(path: &Path) -> PathBuf {
    let joined = if path.is_absolute() {
        path.to_path_buf()
    } else {
        std::env::current_dir()
            .map(|cwd| cwd.join(path))
            .unwrap_or_else(|_| path.to_path_buf())
    };
    let mut out = PathBuf::new();
    for comp in joined.components() {
        use std::path::Component;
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

/// Canonicalizes an existing path and strips the Windows verbatim prefix.
pub fn clean_abs(path: &Path) -> PathBuf {
    match std::fs::canonicalize(path) {
        Ok(canon) => PathBuf::from(strip_verbatim(&canon.to_string_lossy())),
        Err(_) => lexical_abs(path),
    }
}

/// Lossy canonicalization: canonicalizes the deepest existing ancestor and appends the tail.
pub fn clean_abs_lossy(path: &Path) -> PathBuf {
    if let Ok(canon) = std::fs::canonicalize(path) {
        return PathBuf::from(strip_verbatim(&canon.to_string_lossy()));
    }
    let abs = lexical_abs(path);
    let mut tail: Vec<String> = Vec::new();
    let mut cur = abs.as_path();
    while let Some(parent) = cur.parent() {
        if let Some(name) = cur.file_name() {
            tail.push(name.to_string_lossy().to_string());
        }
        if let Ok(canon) = std::fs::canonicalize(parent) {
            let mut base = PathBuf::from(strip_verbatim(&canon.to_string_lossy()));
            for part in tail.iter().rev() {
                base.push(part);
            }
            return base;
        }
        cur = parent;
    }
    abs
}

pub fn is_hidden_name(name: &str) -> bool {
    name.starts_with('.')
}

/// Hidden path: any component after the root starts with a dot.
pub fn is_hidden_path(path: &Path, root: &Path) -> bool {
    let rel = path.strip_prefix(root).unwrap_or(path);
    rel.components().any(|c| {
        let s = c.as_os_str().to_string_lossy();
        s.starts_with('.')
    })
}

/// Python `is_task_internal_artifact`: any path component starts with `مهام `,
/// the file name starts with `مهمة-` and the extension is `.json` or `.md`.
pub fn is_task_internal_artifact(path: &Path) -> bool {
    let mut in_task_folder = false;
    for part in path.components() {
        let s = part.as_os_str().to_string_lossy().to_lowercase();
        if s.starts_with("مهام ") {
            in_task_folder = true;
            break;
        }
    }
    if !in_task_folder {
        return false;
    }
    let Some(name) = path.file_name().map(|n| n.to_string_lossy().to_string()) else {
        return false;
    };
    if !name.starts_with("مهمة-") {
        return false;
    }
    match path.extension().and_then(|e| e.to_str()) {
        Some(ext) => matches!(ext.to_lowercase().as_str(), "json" | "md"),
        None => false,
    }
}

/// Forward-slash relative path from `root` to `path`.
pub fn rel_posix(root: &Path, path: &Path) -> String {
    let rel = path.strip_prefix(root).unwrap_or(path);
    rel.components()
        .map(|c| c.as_os_str().to_string_lossy().to_string())
        .collect::<Vec<_>>()
        .join("/")
}

pub fn is_within(parent: &Path, child: &Path) -> bool {
    let p = path_cmp_key(&parent.to_string_lossy());
    let c = path_cmp_key(&child.to_string_lossy());
    if c == p {
        return true;
    }
    let sep = std::path::MAIN_SEPARATOR;
    c.starts_with(&format!("{p}{sep}")) || (sep != '/' && c.starts_with(&format!("{p}/")))
}

pub fn path_cmp_eq(a: &Path, b: &Path) -> bool {
    path_cmp_key(&a.to_string_lossy()) == path_cmp_key(&b.to_string_lossy())
}

/// Local timestamp with seconds (`%Y-%m-%d %H:%M:%S`) used for `last_open`.
pub fn now_secs_stamp() -> String {
    chrono::Local::now().format("%Y-%m-%d %H:%M:%S").to_string()
}

// ---------------------------------------------------------------------------
// DTOs
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct FileOpOutcome {
    pub completed: usize,
    pub failed: Vec<String>,
    pub paths: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct RenameOutcome {
    pub old_path: String,
    pub new_path: String,
    pub old_rel: String,
    pub new_rel: String,
    pub old_name: String,
    pub new_name: String,
    pub updated_rows: usize,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct FavoriteOutcome {
    pub favorited: bool,
    pub count: usize,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ProjectViewState {
    pub project: String,
    pub current_rel: String,
    pub mode: String,
    pub folder_filter: String,
    pub project_filter: String,
    pub discipline: String,
    pub tag_filter: String,
    pub sort_col: String,
    pub sort_desc: bool,
    pub column_widths: String,
}

impl Default for ProjectViewState {
    fn default() -> Self {
        Self {
            project: String::new(),
            current_rel: String::new(),
            mode: "folder".into(),
            folder_filter: "الكل".into(),
            project_filter: "الكل".into(),
            discipline: "الكل".into(),
            tag_filter: "الكل".into(),
            sort_col: "name".into(),
            sort_desc: false,
            column_widths: "{}".into(),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct ProjectViewStateInput {
    pub project: String,
    #[serde(default)]
    pub current_rel: Option<String>,
    #[serde(default)]
    pub mode: Option<String>,
    #[serde(default)]
    pub folder_filter: Option<String>,
    #[serde(default)]
    pub project_filter: Option<String>,
    #[serde(default)]
    pub discipline: Option<String>,
    #[serde(default)]
    pub tag_filter: Option<String>,
    #[serde(default)]
    pub sort_col: Option<String>,
    #[serde(default)]
    pub sort_desc: Option<bool>,
    #[serde(default)]
    pub column_widths: Option<String>,
}

// ---------------------------------------------------------------------------
// Project containment
// ---------------------------------------------------------------------------

#[derive(Debug, Clone)]
pub struct ProjectScope {
    pub project: String,
    pub root: PathBuf,
    pub root_str: String,
}

pub fn project_scope(project: &str, log_root: &Path) -> CoreResult<ProjectScope> {
    let name = validate_project_name(project)?;
    let root = log_root.join(&name);
    if !root.is_dir() {
        return Err(CoreError::Other(format!("project folder not found: {name}")));
    }
    let root = clean_abs(&root);
    let root_str = root.to_string_lossy().to_string();
    Ok(ProjectScope {
        project: name,
        root,
        root_str,
    })
}

pub fn validate_item_name(raw: &str) -> CoreResult<String> {
    let trimmed = raw.trim().trim_end_matches(['.', ' ']);
    if trimmed.is_empty() || trimmed == "." || trimmed == ".." {
        return Err(CoreError::Other(
            "اكتب اسمًا صالحًا للملف أو المجلد.".into(),
        ));
    }
    if trimmed.chars().any(|c| {
        c.is_control() || matches!(c, '<' | '>' | ':' | '"' | '/' | '\\' | '|' | '?' | '*')
    }) {
        return Err(CoreError::Other(
            "الاسم يحتوي على رموز غير مسموح بها في ويندوز.".into(),
        ));
    }
    Ok(trimmed.to_string())
}

fn join_raw(root: &Path, raw: &str) -> PathBuf {
    let p = Path::new(raw);
    if p.is_absolute() {
        p.to_path_buf()
    } else {
        let cleaned = raw.trim_start_matches(['/', '\\']);
        let mut out = root.to_path_buf();
        for part in cleaned.split(['/', '\\']) {
            if !part.is_empty() {
                out.push(part);
            }
        }
        out
    }
}

/// Resolves an existing file or folder strictly inside `LOG/<project>` (root excluded).
pub fn resolve_existing_in_project(scope: &ProjectScope, raw: &str) -> CoreResult<(PathBuf, String)> {
    let candidate = join_raw(&scope.root, raw);
    let abs = clean_abs(&candidate);
    if !abs.exists() {
        return Err(CoreError::Other(format!("العنصر غير موجود: {raw}")));
    }
    if !is_within(&scope.root, &abs) || path_cmp_eq(&abs, &scope.root) {
        return Err(CoreError::Other(
            "لا يمكن العمل على عناصر خارج مجلد المشروع.".into(),
        ));
    }
    let rel = rel_posix(&scope.root, &abs);
    Ok((abs, rel))
}

/// Resolves a directory relative to the project root (`rel == ""` means the root).
pub fn resolve_rel_dir_in_project(
    scope: &ProjectScope,
    rel: &str,
    allow_root: bool,
) -> CoreResult<(PathBuf, String)> {
    let cleaned = rel.trim().replace('\\', "/");
    let dir = if cleaned.is_empty() || cleaned == "." {
        scope.root.clone()
    } else {
        let mut out = scope.root.clone();
        for part in cleaned.split('/') {
            if part.is_empty() || part == "." {
                continue;
            }
            if part == ".." || part.starts_with('.') {
                return Err(CoreError::Other("مسار مجلد غير صالح.".into()));
            }
            out.push(part);
        }
        clean_abs_lossy(&out)
    };
    if !is_within(&scope.root, &dir) {
        return Err(CoreError::Other(
            "المسار خارج مجلد المشروع.".into(),
        ));
    }
    if path_cmp_eq(&dir, &scope.root) {
        if !allow_root {
            return Err(CoreError::Other("لا يمكن استخدام جذر المشروع هنا.".into()));
        }
        return Ok((dir, String::new()));
    }
    if !dir.is_dir() {
        return Err(CoreError::Other(format!(
            "المجلد غير موجود: {}",
            if cleaned.is_empty() { "." } else { &cleaned }
        )));
    }
    let rel_out = rel_posix(&scope.root, &dir);
    Ok((dir, rel_out))
}

/// Resolves a path for opening (file must exist inside the project; folders allowed).
pub fn resolve_for_open(project: &str, log_root: &Path, raw: &str) -> CoreResult<PathBuf> {
    let scope = project_scope(project, log_root)?;
    let (abs, _) = resolve_existing_in_project(&scope, raw)?;
    Ok(abs)
}

// ---------------------------------------------------------------------------
// Filesystem helpers
// ---------------------------------------------------------------------------

pub fn split_name_ext(name: &str) -> (String, String) {
    match name.rfind('.') {
        Some(idx) if idx > 0 && idx < name.len() - 1 => {
            (name[..idx].to_string(), name[idx..].to_string())
        }
        _ => (name.to_string(), String::new()),
    }
}

fn unique_destination(dir: &Path, name: &str) -> PathBuf {
    let mut target = dir.join(name);
    if !target.exists() {
        return target;
    }
    let (stem, suffix) = split_name_ext(name);
    let mut counter = 1u32;
    loop {
        target = dir.join(format!("{stem}_{counter}{suffix}"));
        if !target.exists() {
            return target;
        }
        counter += 1;
    }
}

fn copy_dir_recursive(src: &Path, dst: &Path) -> std::io::Result<()> {
    std::fs::create_dir_all(dst)?;
    for entry in std::fs::read_dir(src)? {
        let entry = entry?;
        let from = entry.path();
        let to = dst.join(entry.file_name());
        let ft = entry.file_type()?;
        if ft.is_dir() {
            copy_dir_recursive(&from, &to)?;
        } else if ft.is_symlink() {
            if from.is_dir() {
                copy_dir_recursive(&from, &to)?;
            } else {
                std::fs::copy(&from, &to)?;
            }
        } else {
            std::fs::copy(&from, &to)?;
        }
    }
    Ok(())
}

/// Moves a file or folder; falls back to copy+delete across volumes.
pub fn move_path(src: &Path, dst: &Path) -> std::io::Result<()> {
    if let Some(parent) = dst.parent() {
        std::fs::create_dir_all(parent)?;
    }
    if std::fs::rename(src, dst).is_ok() {
        return Ok(());
    }
    if src.is_dir() {
        copy_dir_recursive(src, dst)?;
        std::fs::remove_dir_all(src)?;
    } else {
        std::fs::copy(src, dst)?;
        std::fs::remove_file(src)?;
    }
    Ok(())
}

fn uuid8() -> String {
    format!("{:08x}", rand::thread_rng().gen::<u32>())
}

fn with_tx<T>(conn: &Connection, f: impl FnOnce(&Connection) -> CoreResult<T>) -> CoreResult<T> {
    let tx = conn.unchecked_transaction()?;
    let out = f(&tx)?;
    tx.commit()?;
    Ok(out)
}

// ---------------------------------------------------------------------------
// create folder / add external files / copy-move
// ---------------------------------------------------------------------------

pub fn create_folder(
    _conn: &Connection,
    project: &str,
    log_root: &Path,
    target_rel: &str,
    raw_name: &str,
) -> CoreResult<FileOpOutcome> {
    let scope = project_scope(project, log_root)?;
    let (target_dir, _) = resolve_rel_dir_in_project(&scope, target_rel, true)?;
    let name = validate_item_name(raw_name)?;
    let dest = target_dir.join(&name);
    if dest.exists() {
        return Err(CoreError::Other(
            "يوجد ملف أو مجلد بهذا الاسم بالفعل.".into(),
        ));
    }
    std::fs::create_dir(&dest)?;
    let dest_abs = clean_abs(&dest);
    Ok(FileOpOutcome {
        completed: 1,
        failed: Vec::new(),
        paths: vec![dest_abs.to_string_lossy().to_string()],
    })
}

pub fn add_external_files(
    conn: &Connection,
    project: &str,
    log_root: &Path,
    target_rel: &str,
    sources: &[String],
) -> CoreResult<FileOpOutcome> {
    let scope = project_scope(project, log_root)?;
    let (target_dir, _) = resolve_rel_dir_in_project(&scope, target_rel, true)?;
    let mut completed = 0usize;
    let mut failed = Vec::new();
    let mut paths = Vec::new();
    let now = now_stamp();
    for raw in sources {
        let src = PathBuf::from(raw);
        let src = if src.is_file() {
            clean_abs(&src)
        } else {
            failed.push(format!("{raw}: الملف غير موجود"));
            continue;
        };
        let Some(name) = src.file_name().map(|n| n.to_string_lossy().to_string()) else {
            failed.push(format!("{raw}: اسم غير صالح"));
            continue;
        };
        let dst = unique_destination(&target_dir, &name);
        match std::fs::copy(&src, &dst) {
            Ok(_) => {
                let dst_abs = clean_abs(&dst);
                let dst_str = dst_abs.to_string_lossy().to_string();
                let dst_name = dst
                    .file_name()
                    .map(|n| n.to_string_lossy().to_string())
                    .unwrap_or_else(|| name.clone());
                let details = format!("إلى: {dst_name}");
                conn.execute(
                    "INSERT INTO activity_log(project,action,details,path,occurred_at) VALUES(?1,?2,?3,?4,?5)",
                    params![scope.project, "نسخ ملف", details, dst_str, now],
                )?;
                completed += 1;
                paths.push(dst_str);
            }
            Err(e) => failed.push(format!("{name}: {e}")),
        }
    }
    Ok(FileOpOutcome {
        completed,
        failed,
        paths,
    })
}

pub fn copy_or_move_items(
    conn: &Connection,
    app_data_dir: &Path,
    project: &str,
    log_root: &Path,
    paths_in: &[String],
    target_rel: &str,
    cut: bool,
) -> CoreResult<FileOpOutcome> {
    let scope = project_scope(project, log_root)?;
    let (target_dir, _) = resolve_rel_dir_in_project(&scope, target_rel, true)?;
    let now = now_stamp();

    struct MovedRef {
        old_abs: PathBuf,
        new_abs: PathBuf,
        old_rel: String,
        new_rel: String,
    }
    let mut completed = 0usize;
    let mut failed = Vec::new();
    let mut paths = Vec::new();
    let mut moved: Vec<MovedRef> = Vec::new();
    let mut copied_logs: Vec<(String, String)> = Vec::new();
    let mut moved_logs: Vec<(String, String)> = Vec::new();

    let sep = std::path::MAIN_SEPARATOR.to_string();

    for raw in paths_in {
        let (src, src_rel) = match resolve_existing_in_project(&scope, raw) {
            Ok(v) => v,
            Err(e) => {
                failed.push(format!("{raw}: {e}"));
                continue;
            }
        };
        let Some(name) = src.file_name().map(|n| n.to_string_lossy().to_string()) else {
            failed.push(format!("{raw}: اسم غير صالح"));
            continue;
        };
        if src.is_dir() && is_within(&src, &target_dir) {
            failed.push(format!("{name}: لا يمكن نسخ المجلد إلى داخله"));
            continue;
        }
        let dst = unique_destination(&target_dir, &name);
        let op_result = if cut {
            move_path(&src, &dst)
        } else if src.is_dir() {
            copy_dir_recursive(&src, &dst)
        } else {
            std::fs::copy(&src, &dst).map(|_| ())
        };
        match op_result {
            Ok(_) => {
                let dst_abs = clean_abs(&dst);
                let dst_str = dst_abs.to_string_lossy().to_string();
                let dst_name = dst
                    .file_name()
                    .map(|n| n.to_string_lossy().to_string())
                    .unwrap_or_else(|| name.clone());
                if cut {
                    let dst_rel = rel_posix(&scope.root, &dst_abs);
                    moved_logs.push((dst_str.clone(), format!("إلى: {dst_name}")));
                    moved.push(MovedRef {
                        old_abs: src,
                        new_abs: dst_abs,
                        old_rel: src_rel,
                        new_rel: dst_rel,
                    });
                } else {
                    copied_logs.push((dst_str.clone(), format!("إلى: {dst_name}")));
                }
                completed += 1;
                paths.push(dst_str);
            }
            Err(e) => failed.push(format!("{name}: {e}")),
        }
    }

    let mut updated_rows = 0usize;
    let mut moved_any = false;
    with_tx(conn, |tx| {
        for item in &moved {
            let old_abs = item.old_abs.to_string_lossy().to_string();
            let new_abs = item.new_abs.to_string_lossy().to_string();
            updated_rows += migrate_path_refs(
                tx,
                &scope.project,
                &old_abs,
                &new_abs,
                &item.old_rel,
                &item.new_rel,
                &sep,
            )?;
            moved_any = true;
        }
        if moved_any {
            rebuild_files_fts(tx)?;
        }
        for (p, details) in &copied_logs {
            tx.execute(
                "INSERT INTO activity_log(project,action,details,path,occurred_at) VALUES(?1,?2,?3,?4,?5)",
                params![scope.project, "نسخ ملف", details, p, now],
            )?;
        }
        for (p, details) in &moved_logs {
            tx.execute(
                "INSERT INTO activity_log(project,action,details,path,occurred_at) VALUES(?1,?2,?3,?4,?5)",
                params![scope.project, "نقل ملف", details, p, now],
            )?;
        }
        Ok(())
    })?;

    if moved_any {
        let _ = save_project_relations_snapshot(conn, app_data_dir, &scope.project);
    }
    let _ = updated_rows;

    Ok(FileOpOutcome {
        completed,
        failed,
        paths,
    })
}

// ---------------------------------------------------------------------------
// Open recording
// ---------------------------------------------------------------------------

/// Records a file open (after the OS has opened it): `files.last_open`,
/// `file_open_history` and an activity row. Returns the DB path used.
pub fn record_file_open(
    conn: &Connection,
    project: &str,
    log_root: &Path,
    raw_path: &str,
) -> CoreResult<String> {
    let scope = project_scope(project, log_root)?;
    let (abs, _) = resolve_existing_in_project(&scope, raw_path)?;
    if abs.is_dir() {
        return Err(CoreError::Other("لا يمكن فتح مجلد كملف.".into()));
    }
    let key = abs.to_string_lossy().to_string();
    let opened_at = now_secs_stamp();

    let exact_path: Option<String> = conn
        .query_row(
            "SELECT path FROM files WHERE lower(path)=lower(?1) LIMIT 1",
            params![key],
            |r| r.get(0),
        )
        .optional()?;
    let db_path = exact_path.unwrap_or_else(|| key.clone());

    conn.execute(
        "UPDATE files SET last_open=?1 WHERE path=?2",
        params![opened_at, db_path],
    )?;
    conn.execute(
        "INSERT OR IGNORE INTO file_open_history(project,path,opened_at) VALUES(?1,?2,?3)",
        params![scope.project, db_path, opened_at],
    )?;
    let name = abs
        .file_name()
        .map(|n| n.to_string_lossy().to_string())
        .unwrap_or_default();
    log_activity(
        conn,
        &scope.project,
        "فتح ملف",
        &format!("تم فتح الملف «{name}»"),
        Some(&key),
    )?;
    Ok(db_path)
}

// ---------------------------------------------------------------------------
// Rename + DB migration + relation snapshot
// ---------------------------------------------------------------------------

fn migrate_column(
    conn: &Connection,
    table: &str,
    column: &str,
    old_value: &str,
    new_value: &str,
    separator: &str,
    project: Option<&str>,
) -> CoreResult<usize> {
    let old_len = old_value.chars().count() as i64 + 1;
    let prefix = format!("{old_value}{separator}");
    let sql_scoped = format!(
        "UPDATE {table} SET {column} = ?1 || substr({column}, ?2) \
         WHERE project = ?3 AND ({column} = ?4 OR substr({column}, 1, ?2) = ?5)"
    );
    let sql_unscoped = format!(
        "UPDATE {table} SET {column} = ?1 || substr({column}, ?2) \
         WHERE {column} = ?3 OR substr({column}, 1, ?2) = ?4"
    );
    let n = match project {
        Some(proj) => conn.execute(
            &sql_scoped,
            params![new_value, old_len, proj, old_value, prefix],
        )?,
        None => conn.execute(
            &sql_unscoped,
            params![new_value, old_len, old_value, prefix],
        )?,
    };
    Ok(n)
}

/// Migrates every path reference (scoped + subtree) from `old_abs`/`old_rel`
/// to `new_abs`/`new_rel`. Returns the number of touched rows.
#[allow(clippy::too_many_arguments)]
pub fn migrate_path_refs(
    conn: &Connection,
    project: &str,
    old_abs: &str,
    new_abs: &str,
    old_rel: &str,
    new_rel: &str,
    sep: &str,
) -> CoreResult<usize> {
    let mut updated = 0usize;
    updated += migrate_column(conn, "files", "path", old_abs, new_abs, sep, None)?;
    updated += migrate_column(conn, "files", "rel", old_rel, new_rel, "/", Some(project))?;
    conn.execute(
        "UPDATE files SET name=?1 WHERE path=?2",
        params![
            Path::new(new_abs)
                .file_name()
                .map(|n| n.to_string_lossy().to_string())
                .unwrap_or_default(),
            new_abs
        ],
    )?;

    // Unscoped tags (files and folders all share the tags table).
    updated += migrate_column(conn, "tags", "path", old_abs, new_abs, sep, None)?;
    updated += migrate_column(
        conn,
        "folder_tags",
        "path",
        old_rel,
        new_rel,
        "/",
        Some(project),
    )?;
    updated += migrate_column(
        conn,
        "favorites",
        "path",
        old_abs,
        new_abs,
        sep,
        Some(project),
    )?;
    for col in ["path1", "path2"] {
        updated += migrate_column(conn, "file_links", col, old_abs, new_abs, sep, Some(project))?;
    }
    updated += migrate_column(
        conn,
        "file_open_history",
        "path",
        old_abs,
        new_abs,
        sep,
        Some(project),
    )?;
    updated += migrate_column(
        conn,
        "file_changes",
        "path",
        old_abs,
        new_abs,
        sep,
        Some(project),
    )?;
    for col in ["original_path", "bin_path"] {
        updated += migrate_column(
            conn,
            "recycle_bin",
            col,
            old_abs,
            new_abs,
            sep,
            Some(project),
        )?;
    }
    updated += migrate_column(
        conn,
        "activity_log",
        "path",
        old_abs,
        new_abs,
        sep,
        Some(project),
    )?;
    updated += migrate_column(
        conn,
        "project_view_state",
        "current_rel",
        old_rel,
        new_rel,
        "/",
        Some(project),
    )?;
    updated += migrate_column(
        conn,
        "workspace_tools",
        "path",
        old_abs,
        new_abs,
        sep,
        Some(project),
    )?;

    updated += migrate_relation_nodes(conn, project, old_abs, new_abs, old_rel, new_rel, sep)?;
    Ok(updated)
}

fn migrate_relation_nodes(
    conn: &Connection,
    project: &str,
    old_abs: &str,
    new_abs: &str,
    old_rel: &str,
    new_rel: &str,
    _sep: &str,
) -> CoreResult<usize> {
    let project_key = project.to_lowercase();
    let tree_ids: Vec<String> = conn
        .prepare("SELECT tree_id, project FROM relation_trees")?
        .query_map([], |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)))?
        .flatten()
        .filter(|(_, p)| p.to_lowercase() == project_key)
        .map(|(id, _)| id)
        .collect();
    if tree_ids.is_empty() {
        return Ok(0);
    }
    let old_abs_low = path_cmp_key(old_abs);
    let sep_key: &str = std::path::MAIN_SEPARATOR_STR;
    let old_abs_prefix = format!("{old_abs_low}{sep_key}");
    let old_rel_low = old_rel.to_lowercase();
    let old_rel_prefix = format!("{old_rel_low}/");
    let old_abs_chars = old_abs.chars().count();
    let old_rel_chars = old_rel.chars().count();
    let mut updated = 0usize;

    for tree_id in tree_ids {
        let rows: Vec<(String, String, String)> = conn
            .prepare("SELECT node_id, file_path, rel_path FROM relation_nodes WHERE tree_id=?1")?
            .query_map(params![tree_id], |r| {
                Ok((
                    r.get::<_, String>(0)?,
                    r.get::<_, Option<String>>(1)?.unwrap_or_default(),
                    r.get::<_, Option<String>>(2)?.unwrap_or_default(),
                ))
            })?
            .flatten()
            .collect();
        for (node_id, fp, rp) in rows {
            let mut new_fp = fp.clone();
            let mut new_rp = rp.clone();
            let fp_low = path_cmp_key(&fp);
            if fp_low == old_abs_low {
                new_fp = new_abs.to_string();
            } else if fp_low.starts_with(&old_abs_prefix) {
                let tail: String = fp.chars().skip(old_abs_chars).collect();
                new_fp = format!("{new_abs}{tail}");
            }
            if !old_rel_low.is_empty() {
                let rp_low = rp.to_lowercase();
                if rp_low == old_rel_low {
                    new_rp = new_rel.to_string();
                } else if rp_low.starts_with(&old_rel_prefix) {
                    let tail: String = rp.chars().skip(old_rel_chars).collect();
                    new_rp = format!("{new_rel}{tail}");
                }
            }
            if new_fp != fp || new_rp != rp {
                conn.execute(
                    "UPDATE relation_nodes SET file_path=?1, rel_path=?2 WHERE node_id=?3",
                    params![new_fp, new_rp, node_id],
                )?;
                updated += 1;
            }
        }
    }
    Ok(updated)
}

/// Rebuilds the additive `files_fts` index from `files` + `tags`.
pub fn rebuild_files_fts(conn: &Connection) -> CoreResult<()> {
    conn.execute_batch(
        "DELETE FROM files_fts; \
         INSERT INTO files_fts(rowid, path, name, rel, project, tags) \
         SELECT f.rowid, f.path, coalesce(f.name,''), coalesce(f.rel,''), coalesce(f.project,''), \
                coalesce((SELECT group_concat(t.tag, ' ') FROM tags t WHERE t.path = f.path), '') \
         FROM files f;",
    )?;
    Ok(())
}

/// Exports the project's relation trees in the Python snapshot JSON format.
#[allow(clippy::type_complexity)]
pub fn project_relation_snapshot(conn: &Connection, project: &str) -> CoreResult<Value> {
    let project_key = project.to_lowercase();
    let trees: Vec<(String, String, String, String, Option<String>, String, String, String)> = conn
        .prepare(
            "SELECT tree_id, project, name, description, root_node_id, layout_mode, created_at, updated_at \
             FROM relation_trees ORDER BY updated_at DESC, created_at DESC",
        )?
        .query_map([], |r| {
            Ok((
                r.get::<_, String>(0)?,
                r.get::<_, Option<String>>(1)?.unwrap_or_default(),
                r.get::<_, String>(2)?,
                r.get::<_, Option<String>>(3)?.unwrap_or_default(),
                r.get::<_, Option<String>>(4)?,
                r.get::<_, Option<String>>(5)?.unwrap_or_else(|| "horizontal".into()),
                r.get::<_, Option<String>>(6)?.unwrap_or_default(),
                r.get::<_, Option<String>>(7)?.unwrap_or_default(),
            ))
        })?
        .flatten()
        .filter(|t| t.1.to_lowercase() == project_key)
        .collect();

    let mut out: Vec<Value> = Vec::new();
    for tr in trees {
        let (tree_id, tr_project, name, description, root_node_id, layout_mode, created_at, updated_at) = tr;
        let nodes: Vec<Value> = conn
            .prepare(
                "SELECT node_id, file_path, rel_path, label, note, x, y FROM relation_nodes \
                 WHERE tree_id=?1 ORDER BY created_at, node_id",
            )?
            .query_map(params![tree_id], |r| {
                Ok(json!({
                    "node_id": r.get::<_, String>(0)?,
                    "file_path": r.get::<_, String>(1)?,
                    "rel_path": r.get::<_, Option<String>>(2)?.unwrap_or_default(),
                    "label": r.get::<_, Option<String>>(3)?.unwrap_or_default(),
                    "note": r.get::<_, Option<String>>(4)?.unwrap_or_default(),
                    "x": r.get::<_, Option<f64>>(5)?,
                    "y": r.get::<_, Option<f64>>(6)?,
                }))
            })?
            .flatten()
            .collect();
        let edges: Vec<Value> = conn
            .prepare(
                "SELECT edge_id, source_id, target_id, relation_type, note, color FROM relation_edges \
                 WHERE tree_id=?1 ORDER BY created_at, edge_id",
            )?
            .query_map(params![tree_id], |r| {
                Ok(json!({
                    "edge_id": r.get::<_, String>(0)?,
                    "source_id": r.get::<_, String>(1)?,
                    "target_id": r.get::<_, String>(2)?,
                    "relation_type": r.get::<_, Option<String>>(3)?.unwrap_or_else(|| "مرتبط بـ".into()),
                    "note": r.get::<_, Option<String>>(4)?.unwrap_or_default(),
                    "color": r.get::<_, Option<String>>(5)?,
                }))
            })?
            .flatten()
            .collect();
        out.push(json!({
            "schema_version": 1,
            "tree_id": tree_id,
            "project": tr_project,
            "name": name,
            "description": description,
            "root_node_id": root_node_id,
            "layout_mode": layout_mode,
            "created_at": created_at,
            "updated_at": updated_at,
            "nodes": nodes,
            "edges": edges,
        }));
    }
    Ok(Value::Array(out))
}

pub fn safe_project_filename(project: &str) -> String {
    let cleaned: String = project
        .trim()
        .chars()
        .map(|c| {
            if matches!(c, '<' | '>' | ':' | '"' | '/' | '\\' | '|' | '?' | '*') {
                '_'
            } else {
                c
            }
        })
        .collect();
    let cleaned = cleaned.trim().to_string();
    if cleaned.is_empty() {
        "project".to_string()
    } else {
        cleaned
    }
}

/// Best-effort atomic snapshot into `APP_DATA_DIR/relations_backup/<safe>.json`.
pub fn save_project_relations_snapshot(
    conn: &Connection,
    app_data_dir: &Path,
    project: &str,
) -> CoreResult<PathBuf> {
    let payload = project_relation_snapshot(conn, project)?;
    let dir = app_data_dir.join("relations_backup");
    std::fs::create_dir_all(&dir)?;
    let target = dir.join(format!("{}.json", safe_project_filename(project)));
    write_json_atomic(&target, &payload)?;
    Ok(target)
}

pub fn rename_item(
    conn: &Connection,
    app_data_dir: &Path,
    project: &str,
    log_root: &Path,
    raw_path: &str,
    raw_new_name: &str,
) -> CoreResult<RenameOutcome> {
    let scope = project_scope(project, log_root)?;
    let (src, old_rel) = resolve_existing_in_project(&scope, raw_path)?;
    let new_name = validate_item_name(raw_new_name)?;
    let old_name = src
        .file_name()
        .map(|n| n.to_string_lossy().to_string())
        .unwrap_or_default();
    let old_abs = src.to_string_lossy().to_string();
    if new_name == old_name {
        return Ok(RenameOutcome {
            old_path: old_abs.clone(),
            new_path: old_abs.clone(),
            old_rel: old_rel.clone(),
            new_rel: old_rel,
            old_name: old_name.clone(),
            new_name,
            updated_rows: 0,
        });
    }
    let dest = src.with_file_name(&new_name);
    let same_path = path_cmp_eq(&dest, &src);
    if dest.exists() && !same_path {
        return Err(CoreError::Other(
            "يوجد ملف أو مجلد بهذا الاسم بالفعل.".into(),
        ));
    }
    if let Err(first_err) = std::fs::rename(&src, &dest) {
        if same_path {
            // Case-only rename on case-insensitive filesystems: two-step via temp name.
            let tmp = src.with_file_name(format!("{old_name}.rasd_tmp_{}", uuid8()));
            std::fs::rename(&src, &tmp)
                .and_then(|_| std::fs::rename(&tmp, &dest))
                .map_err(|_| CoreError::Other(format!("تعذر إعادة التسمية:\n{first_err}")))?;
        } else {
            return Err(CoreError::Other(format!(
                "تعذر إعادة التسمية:\n{first_err}"
            )));
        }
    }

    let new_abs = clean_abs(&dest).to_string_lossy().to_string();
    let new_rel = rel_posix(&scope.root, &clean_abs(&dest));
    let sep = std::path::MAIN_SEPARATOR.to_string();

    let mut updated_rows = 0usize;
    with_tx(conn, |tx| {
        updated_rows = migrate_path_refs(
            tx,
            &scope.project,
            &old_abs,
            &new_abs,
            &old_rel,
            &new_rel,
            &sep,
        )?;
        rebuild_files_fts(tx)?;
        let details = format!("{old_name} ← {new_name}");
        tx.execute(
            "INSERT INTO activity_log(project,action,details,path,occurred_at) VALUES(?1,?2,?3,?4,?5)",
            params![scope.project, "إعادة تسمية", details, new_abs, now_stamp()],
        )?;
        Ok(())
    })?;

    let _ = save_project_relations_snapshot(conn, app_data_dir, &scope.project);

    Ok(RenameOutcome {
        old_path: old_abs,
        new_path: new_abs,
        old_rel,
        new_rel,
        old_name,
        new_name,
        updated_rows,
    })
}

// ---------------------------------------------------------------------------
// Favorites
// ---------------------------------------------------------------------------

pub fn toggle_favorite(
    conn: &Connection,
    project: &str,
    log_root: &Path,
    paths_in: &[String],
    force: Option<bool>,
) -> CoreResult<FavoriteOutcome> {
    let scope = project_scope(project, log_root)?;
    if paths_in.is_empty() {
        return Err(CoreError::Other("لم يتم تحديد أي عنصر.".into()));
    }
    let mut resolved: Vec<PathBuf> = Vec::new();
    for raw in paths_in {
        let (abs, _) = resolve_existing_in_project(&scope, raw)?;
        if !resolved.iter().any(|p| path_cmp_eq(p, &abs)) {
            resolved.push(abs);
        }
    }
    if resolved.is_empty() {
        return Ok(FavoriteOutcome {
            favorited: false,
            count: 0,
        });
    }

    let mut flags: Vec<bool> = Vec::new();
    for abs in &resolved {
        let key = abs.to_string_lossy().to_string();
        let exists: Option<i64> = conn
            .query_row(
                "SELECT 1 FROM favorites WHERE project=?1 AND lower(path)=lower(?2) LIMIT 1",
                params![scope.project, key],
                |r| r.get(0),
            )
            .optional()?;
        flags.push(exists.is_some());
    }
    let all_fav = flags.iter().all(|f| *f);
    let desired = force.unwrap_or(!all_fav);
    let name_of = |p: &Path| {
        p.file_name()
            .map(|n| n.to_string_lossy().to_string())
            .unwrap_or_default()
    };
    let mut changed = 0usize;
    let mut names: Vec<String> = Vec::new();
    with_tx(conn, |tx| {
        for (abs, is_fav) in resolved.iter().zip(flags.iter()) {
            let key = abs.to_string_lossy().to_string();
            let kind = if abs.is_dir() { "folder" } else { "file" };
            if desired && !*is_fav {
                tx.execute(
                    "INSERT OR REPLACE INTO favorites(project,path,kind,created) VALUES(?1,?2,?3,?4)",
                    params![scope.project, key, kind, now_stamp()],
                )?;
                changed += 1;
                names.push(name_of(abs));
            } else if !desired && *is_fav {
                tx.execute(
                    "DELETE FROM favorites WHERE project=?1 AND lower(path)=lower(?2)",
                    params![scope.project, key],
                )?;
                changed += 1;
                names.push(name_of(abs));
            }
        }
        Ok(())
    })?;

    if changed > 0 {
        let (action, prefix) = if desired {
            ("إضافة إلى المفضلة", "إضافة")
        } else {
            ("إزالة من المفضلة", "إزالة")
        };
        let details = format!("{prefix}: {}", names.join("، "));
        let single_path = if resolved.len() == 1 {
            Some(resolved[0].to_string_lossy().to_string())
        } else {
            None
        };
        log_activity(conn, &scope.project, action, &details, single_path.as_deref())?;
    }

    Ok(FavoriteOutcome {
        favorited: desired,
        count: changed,
    })
}

// ---------------------------------------------------------------------------
// Internal recycle bin
// ---------------------------------------------------------------------------

fn delete_db_refs_for_path(conn: &Connection, project: &str, abs: &str, sep: &str) -> CoreResult<()> {
    let prefix = format!("{abs}{sep}");
    let abs_chars = abs.chars().count() as i64 + 1;
    let prefix_chars = prefix.chars().count() as i64;
    conn.execute(
        "DELETE FROM tags WHERE path=?1 OR substr(path,1,?2)=?3",
        params![abs, abs_chars, prefix],
    )?;
    conn.execute(
        "DELETE FROM files WHERE path=?1 OR substr(path,1,?2)=?3",
        params![abs, abs_chars, prefix],
    )?;
    conn.execute(
        "DELETE FROM favorites WHERE project=?1 AND (lower(path)=lower(?2) OR substr(lower(path),1,?3)=lower(?4))",
        params![project, abs, prefix_chars, prefix],
    )?;
    for col in ["path1", "path2"] {
        conn.execute(
            &format!(
                "DELETE FROM file_links WHERE project=?1 AND (lower({col})=lower(?2) OR substr(lower({col}),1,?3)=lower(?4))"
            ),
            params![project, abs, prefix_chars, prefix],
        )?;
    }
    Ok(())
}

pub fn soft_delete_items(
    conn: &Connection,
    app_data_dir: &Path,
    project: &str,
    log_root: &Path,
    paths_in: &[String],
) -> CoreResult<FileOpOutcome> {
    let scope = project_scope(project, log_root)?;
    let mut safe: Vec<PathBuf> = Vec::new();
    for raw in paths_in {
        if let Ok((abs, _)) = resolve_existing_in_project(&scope, raw) {
            if !safe.iter().any(|p| path_cmp_eq(p, &abs)) {
                safe.push(abs);
            }
        }
    }
    if safe.is_empty() {
        return Err(CoreError::Other(
            "لا يمكن حذف ملفات خارج مجلد المشروع أو حذف مجلد المشروع نفسه.".into(),
        ));
    }

    let bin_dir = app_data_dir.join(".recycle_bin").join(&scope.project);
    std::fs::create_dir_all(&bin_dir)?;
    let now = now_stamp();
    let sep = std::path::MAIN_SEPARATOR.to_string();

    struct BinRecord {
        orig: String,
        bin: String,
        name: String,
    }
    let mut records: Vec<BinRecord> = Vec::new();
    let mut failed: Vec<String> = Vec::new();
    for src in &safe {
        let Some(name) = src.file_name().map(|n| n.to_string_lossy().to_string()) else {
            failed.push("اسم غير صالح".into());
            continue;
        };
        let bin_path = bin_dir.join(format!("{}_{}", uuid8(), name));
        match move_path(src, &bin_path) {
            Ok(_) => {
                let bin_abs = clean_abs_lossy(&bin_path).to_string_lossy().to_string();
                records.push(BinRecord {
                    orig: src.to_string_lossy().to_string(),
                    bin: bin_abs,
                    name,
                });
            }
            Err(e) => failed.push(format!("{name}: {}", e.to_string().chars().take(50).collect::<String>())),
        }
    }

    if !records.is_empty() {
        with_tx(conn, |tx| {
            for r in &records {
                tx.execute(
                    "INSERT INTO recycle_bin(project,original_path,bin_path,deleted_at) VALUES(?1,?2,?3,?4)",
                    params![scope.project, r.orig, r.bin, now],
                )?;
                delete_db_refs_for_path(tx, &scope.project, &r.orig, &sep)?;
                let details = format!("تم نقل {} إلى السلة.", r.name);
                tx.execute(
                    "INSERT INTO activity_log(project,action,details,path,occurred_at) VALUES(?1,?2,?3,?4,?5)",
                    params![scope.project, "حذف إلى السلة", details, r.orig, now],
                )?;
            }
            Ok(())
        })?;
    }

    Ok(FileOpOutcome {
        completed: records.len(),
        failed,
        paths: records.into_iter().map(|r| r.bin).collect(),
    })
}

pub fn restore_recycled_items(
    conn: &Connection,
    project: &str,
    log_root: &Path,
    bin_paths_in: &[String],
) -> CoreResult<FileOpOutcome> {
    let scope = project_scope(project, log_root)?;
    if bin_paths_in.is_empty() {
        return Ok(FileOpOutcome {
            completed: 0,
            failed: Vec::new(),
            paths: Vec::new(),
        });
    }
    let now = now_stamp();
    let mut completed = 0usize;
    let mut failed: Vec<String> = Vec::new();
    let mut restored_rows: Vec<(i64, String)> = Vec::new();

    for raw in bin_paths_in {
        let row: Option<(i64, String, String)> = conn
            .query_row(
                "SELECT id, original_path, bin_path FROM recycle_bin WHERE project=?1 AND bin_path=?2 LIMIT 1",
                params![scope.project, raw],
                |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
            )
            .optional()?;
        let Some((id, orig, bin)) = row else {
            continue;
        };
        let orig_path = PathBuf::from(&orig);
        let bin_path = PathBuf::from(&bin);
        if bin_path.exists() {
            let move_res = (|| -> std::io::Result<()> {
                if let Some(parent) = orig_path.parent() {
                    std::fs::create_dir_all(parent)?;
                }
                move_path(&bin_path, &orig_path)
            })();
            if let Err(e) = move_res {
                let name = orig_path
                    .file_name()
                    .map(|n| n.to_string_lossy().to_string())
                    .unwrap_or_else(|| orig.clone());
                failed.push(format!("{name}: {}", e.to_string().chars().take(50).collect::<String>()));
                continue;
            }
        }
        restored_rows.push((id, orig));
        completed += 1;
    }

    if !restored_rows.is_empty() {
        with_tx(conn, |tx| {
            for (id, orig) in &restored_rows {
                tx.execute("DELETE FROM recycle_bin WHERE id=?1", params![id])?;
                let name = Path::new(orig)
                    .file_name()
                    .map(|n| n.to_string_lossy().to_string())
                    .unwrap_or_default();
                let details = format!("تم استرجاع {name} لمكانه الأصلي");
                tx.execute(
                    "INSERT INTO activity_log(project,action,details,path,occurred_at) VALUES(?1,?2,?3,?4,?5)",
                    params![scope.project, "استرجاع ملف", details, orig, now],
                )?;
            }
            Ok(())
        })?;
    }

    Ok(FileOpOutcome {
        completed,
        failed,
        paths: restored_rows.into_iter().map(|(_, p)| p).collect(),
    })
}

pub fn empty_recycle_bin(
    conn: &Connection,
    app_data_dir: &Path,
    project: &str,
    specific_bin_paths: Option<&[String]>,
) -> CoreResult<FileOpOutcome> {
    let name = validate_project_name(project)?;
    let now = now_stamp();
    let mut completed = 0usize;
    let mut failed: Vec<String> = Vec::new();

    match specific_bin_paths {
        Some(list) if !list.is_empty() => {
            let mut logs: Vec<(String, String, String, String, String)> = Vec::new();
            for raw in list {
                let p = PathBuf::from(raw);
                let base = p
                    .file_name()
                    .map(|n| n.to_string_lossy().to_string())
                    .unwrap_or_else(|| raw.clone());
                let rm = if p.is_dir() {
                    std::fs::remove_dir_all(&p)
                } else if p.exists() {
                    std::fs::remove_file(&p)
                } else {
                    Ok(())
                };
                if let Err(e) = rm {
                    failed.push(format!("{base}: {e}"));
                    continue;
                }
                logs.push((
                    name.clone(),
                    "تفريغ السلة".into(),
                    format!("تم الحذف النهائي لـ {base}"),
                    raw.clone(),
                    now.clone(),
                ));
                completed += 1;
            }
            with_tx(conn, |tx| {
                for raw in list {
                    tx.execute(
                        "DELETE FROM recycle_bin WHERE project=?1 AND bin_path=?2",
                        params![name, raw],
                    )?;
                }
                for (proj, action, details, path, at) in &logs {
                    tx.execute(
                        "INSERT INTO activity_log(project,action,details,path,occurred_at) VALUES(?1,?2,?3,?4,?5)",
                        params![proj, action, details, path, at],
                    )?;
                }
                Ok(())
            })?;
        }
        _ => {
            let bin_dir = app_data_dir.join(".recycle_bin").join(&name);
            if bin_dir.exists() {
                let _ = std::fs::remove_dir_all(&bin_dir);
            }
            // Count rows that will be removed for the completion report.
            let pending: i64 = conn.query_row(
                "SELECT COUNT(*) FROM recycle_bin WHERE project=?1",
                params![name],
                |r| r.get(0),
            )?;
            completed = pending.max(0) as usize;
            with_tx(conn, |tx| {
                tx.execute("DELETE FROM recycle_bin WHERE project=?1", params![name])?;
                tx.execute(
                    "INSERT INTO activity_log(project,action,details,path,occurred_at) VALUES(?1,?2,?3,?4,?5)",
                    params![
                        name,
                        "تفريغ السلة",
                        "تم تفريغ سلة المهملات بالكامل من المجلد المؤقت",
                        "",
                        now
                    ],
                )?;
                Ok(())
            })?;
        }
    }

    Ok(FileOpOutcome {
        completed,
        failed,
        paths: Vec::new(),
    })
}

// ---------------------------------------------------------------------------
// View state
// ---------------------------------------------------------------------------

pub fn load_view_state(conn: &Connection, project: &str) -> CoreResult<ProjectViewState> {
    let row = conn
        .query_row(
            "SELECT current_rel, mode, folder_filter, project_filter, discipline, tag_filter, \
                    sort_col, sort_desc, column_widths FROM project_view_state WHERE project=?1",
            params![project],
            |r| {
                Ok(ProjectViewState {
                    project: project.to_string(),
                    current_rel: r.get::<_, Option<String>>(0)?.unwrap_or_default(),
                    mode: r
                        .get::<_, Option<String>>(1)?
                        .filter(|s| !s.is_empty())
                        .unwrap_or_else(|| "folder".into()),
                    folder_filter: r
                        .get::<_, Option<String>>(2)?
                        .filter(|s| !s.is_empty())
                        .unwrap_or_else(|| "الكل".into()),
                    project_filter: r
                        .get::<_, Option<String>>(3)?
                        .filter(|s| !s.is_empty())
                        .unwrap_or_else(|| "الكل".into()),
                    discipline: r
                        .get::<_, Option<String>>(4)?
                        .filter(|s| !s.is_empty())
                        .unwrap_or_else(|| "الكل".into()),
                    tag_filter: r
                        .get::<_, Option<String>>(5)?
                        .filter(|s| !s.is_empty())
                        .unwrap_or_else(|| "الكل".into()),
                    sort_col: r
                        .get::<_, Option<String>>(6)?
                        .filter(|s| !s.is_empty())
                        .unwrap_or_else(|| "name".into()),
                    sort_desc: r.get::<_, Option<i64>>(7)?.unwrap_or(0) != 0,
                    column_widths: r
                        .get::<_, Option<String>>(8)?
                        .filter(|s| !s.is_empty())
                        .unwrap_or_else(|| "{}".into()),
                })
            },
        )
        .optional()?;
    Ok(row.unwrap_or_else(|| ProjectViewState {
        project: project.to_string(),
        ..Default::default()
    }))
}

pub fn save_view_state(conn: &Connection, input: &ProjectViewStateInput) -> CoreResult<ProjectViewState> {
    let name = validate_project_name(&input.project)?;
    let existing = load_view_state(conn, &name)?;
    let mut next = existing;
    next.project = name.clone();
    if let Some(v) = &input.current_rel {
        next.current_rel = v.clone();
    }
    if let Some(v) = &input.mode {
        next.mode = v.clone();
    }
    if let Some(v) = &input.folder_filter {
        next.folder_filter = v.clone();
    }
    if let Some(v) = &input.project_filter {
        next.project_filter = v.clone();
    }
    if let Some(v) = &input.discipline {
        next.discipline = v.clone();
    }
    if let Some(v) = &input.tag_filter {
        next.tag_filter = v.clone();
    }
    if let Some(v) = &input.sort_col {
        next.sort_col = v.clone();
    }
    if let Some(v) = input.sort_desc {
        next.sort_desc = v;
    }
    if let Some(v) = &input.column_widths {
        next.column_widths = v.clone();
    }
    conn.execute(
        "INSERT INTO project_view_state(project,current_rel,mode,folder_filter,project_filter,discipline,tag_filter,sort_col,sort_desc,column_widths) \
         VALUES(?1,?2,?3,?4,?5,?6,?7,?8,?9,?10) \
         ON CONFLICT(project) DO UPDATE SET current_rel=excluded.current_rel, mode=excluded.mode, \
         folder_filter=excluded.folder_filter, project_filter=excluded.project_filter, discipline=excluded.discipline, \
         tag_filter=excluded.tag_filter, sort_col=excluded.sort_col, sort_desc=excluded.sort_desc, column_widths=excluded.column_widths",
        params![
            name,
            next.current_rel,
            next.mode,
            next.folder_filter,
            next.project_filter,
            next.discipline,
            next.tag_filter,
            next.sort_col,
            if next.sort_desc { 1i64 } else { 0i64 },
            next.column_widths
        ],
    )?;
    Ok(next)
}

// ---------------------------------------------------------------------------
// Activity log delete (single / multi / clear all)
// ---------------------------------------------------------------------------

pub fn delete_activity_log(
    conn: &Connection,
    project: &str,
    ids: Option<&[i64]>,
    clear_all: bool,
) -> CoreResult<usize> {
    let name = validate_project_name(project)?;
    if clear_all {
        let n = conn.execute("DELETE FROM activity_log WHERE project=?1", params![name])?;
        return Ok(n);
    }
    let Some(ids) = ids else {
        return Ok(0);
    };
    let mut removed = 0usize;
    with_tx(conn, |tx| {
        for id in ids {
            removed += tx.execute(
                "DELETE FROM activity_log WHERE project=?1 AND id=?2",
                params![name, id],
            )?;
        }
        Ok(())
    })?;
    Ok(removed)
}
