//! Multi-tags for files and folders + folder specialties matrix.
//!
//! Tags are stored in the `tags(path, tag)` table (absolute resolved paths for both
//! files and folders), the project catalog in `file_tag_catalog`, and folder
//! specialties in `folder_tags` + `folder_specialty_catalog`.
//!
//! Legacy databases may contain tags written with a leading `#` (Python v0.46.5).
//! `tag_eq` compares tags ignoring the leading `#`, surrounding spaces and case;
//! `resolve_tag_variant` reuses an existing spelling when one already exists.

use crate::db::{log_activity, now_stamp};
use crate::file_ops::{
    clean_abs, path_cmp_key, project_scope, resolve_existing_in_project,
    resolve_rel_dir_in_project,
};
use crate::{CoreError, CoreResult};
use rusqlite::{params, Connection};
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet};

// ---------------------------------------------------------------------------
// Tag normalization
// ---------------------------------------------------------------------------

/// Strips leading `#` / whitespace from a raw tag.
pub fn strip_tag_decor(raw: &str) -> &str {
    raw.trim().trim_start_matches('#').trim()
}

/// Returns the plain canonical tag name, or `None` when invalid.
pub fn normalize_tag(raw: &str) -> Option<String> {
    let t = strip_tag_decor(raw);
    if t.is_empty() {
        return None;
    }
    if t.chars().any(|c| c.is_whitespace() || c.is_control()) {
        return None;
    }
    Some(t.to_string())
}

/// Splits user input on whitespace / ASCII & Arabic commas into normalized tags.
pub fn parse_tag_input(raw: &str) -> Vec<String> {
    let mut out: Vec<String> = Vec::new();
    for piece in raw.split(|c: char| c.is_whitespace() || c == ',' || c == '،') {
        if let Some(t) = normalize_tag(piece) {
            if !out.iter().any(|x| tag_eq(x, &t)) {
                out.push(t);
            }
        }
    }
    out
}

/// Compares two tags ignoring `#`, surrounding spaces and case.
pub fn tag_eq(a: &str, b: &str) -> bool {
    let na = strip_tag_decor(a).to_lowercase();
    let nb = strip_tag_decor(b).to_lowercase();
    !na.is_empty() && na == nb
}

/// Finds an existing spelling of `raw` within the project's known tags.
fn resolve_tag_variant(conn: &Connection, project: &str, raw: &str) -> CoreResult<Option<String>> {
    let Some(base) = normalize_tag(raw) else {
        return Ok(None);
    };
    let candidates: Vec<String> = conn
        .prepare(
            "SELECT tag FROM file_tag_catalog WHERE project=?1 \
             UNION SELECT t.tag FROM tags t JOIN files f ON lower(f.path)=lower(t.path) WHERE f.project=?1",
        )?
        .query_map(params![project], |r| r.get::<_, String>(0))?
        .flatten()
        .collect();
    for c in candidates {
        if tag_eq(&c, &base) {
            return Ok(Some(c.trim().to_string()));
        }
    }
    Ok(Some(base))
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct TagStat {
    pub tag: String,
    pub count: i64,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct FolderEntry {
    pub rel: String,
    pub name: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct FolderSpecialty {
    pub rel: String,
    pub name: String,
    pub tags: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct FolderSpecialtiesMatrix {
    pub project: String,
    pub specialties: Vec<TagStat>,
    pub folders: Vec<FolderSpecialty>,
}

fn root_like_prefix(scope_root: &std::path::Path) -> String {
    let raw = path_cmp_key(&scope_root.to_string_lossy());
    let trimmed = raw.trim_end_matches(['/', '\\']).to_string();
    let sep = std::path::MAIN_SEPARATOR_STR;
    format!("{trimmed}{sep}")
}

fn prefix_upper_bound(prefix: &str) -> String {
    format!("{prefix}\u{10FFFF}")
}

// ---------------------------------------------------------------------------
// Project tag stats
// ---------------------------------------------------------------------------

pub fn project_tag_stats(
    conn: &Connection,
    project: &str,
    log_root: &std::path::Path,
) -> CoreResult<Vec<TagStat>> {
    let scope = project_scope(project, log_root)?;
    let mut counts: BTreeMap<String, i64> = BTreeMap::new();

    // 1) Catalog entries start at 0.
    let cat_rows: Vec<String> = conn
        .prepare("SELECT tag FROM file_tag_catalog WHERE project=?1")?
        .query_map(params![scope.project], |r| r.get::<_, String>(0))?
        .flatten()
        .collect();
    for t in cat_rows {
        counts.entry(t).or_insert(0);
    }

    // 2) Tags attached to indexed files of this project.
    {
        let mut stmt = conn.prepare(
            "SELECT t.tag, COUNT(DISTINCT t.path) FROM tags t \
             JOIN files f ON lower(f.path)=lower(t.path) WHERE f.project=?1 GROUP BY t.tag",
        )?;
        let rows = stmt.query_map(params![scope.project], |r| {
            Ok((r.get::<_, String>(0)?, r.get::<_, i64>(1)?))
        })?;
        for row in rows.flatten() {
            *counts.entry(row.0).or_insert(0) += row.1;
        }
    }

    // 3) Folder tags: `tags` rows under the project root that are not indexed files.
    let prefix = root_like_prefix(&scope.root);
    let prefix_hi = prefix_upper_bound(&prefix);
    {
        let mut stmt = conn.prepare(
            "SELECT t.tag, COUNT(DISTINCT t.path) FROM tags t \
             LEFT JOIN files f ON lower(f.path)=lower(t.path) \
             WHERE f.path IS NULL AND lower(t.path) >= ?1 AND lower(t.path) < ?2 GROUP BY t.tag",
        )?;
        let rows = stmt.query_map(params![prefix, prefix_hi], |r| {
            Ok((r.get::<_, String>(0)?, r.get::<_, i64>(1)?))
        })?;
        for row in rows.flatten() {
            *counts.entry(row.0).or_insert(0) += row.1;
        }
    }

    let mut out: Vec<TagStat> = counts
        .into_iter()
        .map(|(tag, count)| TagStat { tag, count })
        .collect();
    out.sort_by_key(|a| a.tag.to_lowercase());
    Ok(out)
}

// ---------------------------------------------------------------------------
// Apply tags to selected files / folders
// ---------------------------------------------------------------------------

pub fn apply_tags_to_paths(
    conn: &Connection,
    project: &str,
    log_root: &std::path::Path,
    paths_in: &[String],
    tags_in: &[String],
) -> CoreResult<usize> {
    let scope = project_scope(project, log_root)?;
    if paths_in.is_empty() {
        return Err(CoreError::Other(
            "حدد ملفًا أو مجلدًا واحدًا على الأقل.".into(),
        ));
    }

    // Build the desired tag set using existing catalog spellings when available.
    let mut selected: Vec<String> = Vec::new();
    for raw in tags_in {
        // Allow a single input string to contain several separated tags too.
        for piece in parse_tag_input(raw) {
            if let Some(variant) = resolve_tag_variant(conn, &scope.project, &piece)? {
                if !selected.iter().any(|t| tag_eq(t, &variant)) {
                    selected.push(variant);
                }
            }
        }
    }

    let mut resolved: Vec<(std::path::PathBuf, String, String)> = Vec::new();
    for raw in paths_in {
        let (abs, _) = resolve_existing_in_project(&scope, raw)?;
        let key = abs.to_string_lossy().to_string();
        if resolved.iter().any(|(p, _, _)| path_cmp_key(&p.to_string_lossy()) == path_cmp_key(&key)) {
            continue;
        }
        let name = abs
            .file_name()
            .map(|n| n.to_string_lossy().to_string())
            .unwrap_or_default();
        resolved.push((abs, key, name));
    }

    let now = now_stamp();
    let tx = conn.unchecked_transaction()?;
    for (_, key, name) in &resolved {
        let previous: BTreeSet<String> = tx
            .prepare("SELECT tag FROM tags WHERE lower(path)=lower(?1)")?
            .query_map(params![key], |r| r.get::<_, String>(0))?
            .flatten()
            .collect();
        tx.execute("DELETE FROM tags WHERE lower(path)=lower(?1)", params![key])?;
        for t in &selected {
            tx.execute(
                "INSERT OR IGNORE INTO tags(path,tag) VALUES(?1,?2)",
                params![key, t],
            )?;
            tx.execute(
                "INSERT OR IGNORE INTO file_tag_catalog(project,tag,created) VALUES(?1,?2,?3)",
                params![scope.project, t, now],
            )?;
        }
        let selected_set: BTreeSet<String> = selected.iter().cloned().collect();
        let added: Vec<String> = selected_set.difference(&previous).cloned().collect();
        let removed: Vec<String> = previous.difference(&selected_set).cloned().collect();
        if !added.is_empty() || !removed.is_empty() {
            let mut details = format!("«{name}»");
            if !added.is_empty() {
                let mut sorted = added.clone();
                sorted.sort();
                details.push_str(&format!(" · إضافة: {}", sorted.join(", ")));
            }
            if !removed.is_empty() {
                let mut sorted = removed.clone();
                sorted.sort();
                details.push_str(&format!(" · إزالة: {}", sorted.join(", ")));
            }
            tx.execute(
                "INSERT INTO activity_log(project,action,details,path,occurred_at) VALUES(?1,?2,?3,?4,?5)",
                params![scope.project, "تعديل هاشتاجات الملف", details, key, now],
            )?;
        }
    }
    tx.commit()?;
    Ok(resolved.len())
}

// ---------------------------------------------------------------------------
// Project tags catalog management
// ---------------------------------------------------------------------------

/// Saves the project's tag catalog. Removed tags are deleted from every file
/// and folder of the project; newly added tags are inserted into the catalog.
pub fn set_project_tags(
    conn: &Connection,
    project: &str,
    log_root: &std::path::Path,
    tags_in: &[String],
) -> CoreResult<Vec<String>> {
    let scope = project_scope(project, log_root)?;
    let current: Vec<String> = conn
        .prepare("SELECT tag FROM file_tag_catalog WHERE project=?1")?
        .query_map(params![scope.project], |r| r.get::<_, String>(0))?
        .flatten()
        .collect();

    let mut working: Vec<String> = Vec::new();
    for raw in tags_in {
        for piece in parse_tag_input(raw) {
            if let Some(variant) = resolve_tag_variant(conn, &scope.project, &piece)? {
                if !working.iter().any(|t| tag_eq(t, &variant)) && !working.contains(&variant) {
                    working.push(variant);
                }
            }
        }
    }
    let working_set: BTreeSet<String> = working.iter().cloned().collect();
    let current_set: BTreeSet<String> = current.iter().cloned().collect();
    let removed: Vec<String> = current_set.difference(&working_set).cloned().collect();
    let added: Vec<String> = working_set.difference(&current_set).cloned().collect();

    let prefix = root_like_prefix(&scope.root);
    let prefix_hi = prefix_upper_bound(&prefix);
    let now = now_stamp();
    let tx = conn.unchecked_transaction()?;
    for tag in &removed {
        tx.execute(
            "DELETE FROM file_tag_catalog WHERE project=?1 AND tag=?2",
            params![scope.project, tag],
        )?;
        tx.execute(
            "DELETE FROM tags WHERE tag=?1 AND path IN (SELECT path FROM files WHERE project=?2)",
            params![tag, scope.project],
        )?;
        tx.execute(
            "DELETE FROM tags WHERE tag=?1 AND lower(path) >= ?2 AND lower(path) < ?3",
            params![tag, prefix, prefix_hi],
        )?;
    }
    for tag in &working {
        tx.execute(
            "INSERT OR IGNORE INTO file_tag_catalog(project,tag,created) VALUES(?1,?2,?3)",
            params![scope.project, tag, now],
        )?;
    }
    if !added.is_empty() {
        let mut sorted = added.clone();
        sorted.sort();
        log_activity(
            &tx,
            &scope.project,
            "إضافة هاشتاجات محفوظة",
            &format!("إضافة إلى كتالوج المشروع: {}", sorted.join(", ")),
            None,
        )?;
    }
    if !removed.is_empty() {
        let mut sorted = removed.clone();
        sorted.sort();
        log_activity(
            &tx,
            &scope.project,
            "حذف هاشتاجات محفوظة",
            &format!("حذف من كتالوج المشروع والعناصر المرتبطة: {}", sorted.join(", ")),
            None,
        )?;
    }
    tx.commit()?;
    Ok(working)
}

// ---------------------------------------------------------------------------
// Folder collector + specialties
// ---------------------------------------------------------------------------

/// Fast folder collector: top-level dirs from a single `read_dir(root)`,
/// all ancestor prefixes of indexed files from SQLite, and `folder_tags.path` rows
/// (avoiding nested `read_dir` and per-row disk `is_dir()` stats on hot paths).
pub fn collect_project_folders_fast(
    conn: &Connection,
    project: &str,
    log_root: &std::path::Path,
) -> CoreResult<Vec<FolderEntry>> {
    let scope = project_scope(project, log_root)?;
    let root = &scope.root;
    let mut found: BTreeMap<String, String> = BTreeMap::new();

    // Single top-level read_dir so empty root folders appear immediately.
    if let Ok(rd) = std::fs::read_dir(root) {
        for entry in rd.flatten() {
            let name = entry.file_name().to_string_lossy().to_string();
            if name.starts_with('.') || !entry.file_type().map(|t| t.is_dir()).unwrap_or(false) {
                continue;
            }
            found.insert(name.clone(), name);
        }
    }

    // Ancestors of indexed files (all depths, pure SQLite read).
    let rels: Vec<String> = conn
        .prepare("SELECT DISTINCT rel FROM files WHERE project=?1")?
        .query_map(params![scope.project], |r| r.get::<_, Option<String>>(0))?
        .flatten()
        .flatten()
        .collect();
    for rel in rels {
        let parts: Vec<&str> = rel.split('/').collect();
        if parts.len() < 2 {
            continue;
        }
        let mut prefix = String::new();
        for part in &parts[..parts.len() - 1] {
            if part.is_empty() {
                continue;
            }
            if part.starts_with('.') {
                break;
            }
            if prefix.is_empty() {
                prefix = (*part).to_string();
            } else {
                prefix = format!("{prefix}/{part}");
            }
            found
                .entry(prefix.clone())
                .or_insert_with(|| (*part).to_string());
        }
    }

    // Folder_tags paths (pure SQLite — avoids per-row disk stat).
    let ft_paths: Vec<String> = conn
        .prepare("SELECT DISTINCT path FROM folder_tags WHERE project=?1")?
        .query_map(params![scope.project], |r| r.get::<_, Option<String>>(0))?
        .flatten()
        .flatten()
        .collect();
    for rel in ft_paths {
        let clean = rel.trim_matches('/').to_string();
        if clean.is_empty() || clean == "." || clean.contains("..") {
            continue;
        }
        let name = clean.rsplit('/').next().unwrap_or(&clean).to_string();
        found.entry(clean).or_insert(name);
    }

    let mut out: Vec<FolderEntry> = found
        .into_iter()
        .map(|(rel, name)| FolderEntry { rel, name })
        .collect();
    out.sort_by_key(|a| a.rel.to_lowercase());
    Ok(out)
}

/// Computes specialty tag counts directly from SQLite without enumerating folders
/// or taking a write lock when the catalog is already in sync.
pub fn project_specialty_stats(conn: &Connection, project: &str) -> CoreResult<Vec<TagStat>> {
    let mut catalog: BTreeSet<String> = conn
        .prepare("SELECT tag FROM folder_specialty_catalog WHERE project=?1")?
        .query_map(params![project], |r| r.get::<_, String>(0))?
        .flatten()
        .collect();

    let mut counts: BTreeMap<String, i64> = BTreeMap::new();
    let mut missing_in_catalog = false;
    {
        let mut stmt = conn.prepare(
            "SELECT tag, COUNT(DISTINCT path) FROM folder_tags WHERE project=?1 GROUP BY tag",
        )?;
        let rows = stmt.query_map(params![project], |r| {
            Ok((r.get::<_, String>(0)?, r.get::<_, i64>(1)?))
        })?;
        for row in rows.flatten() {
            if !catalog.contains(&row.0) {
                missing_in_catalog = true;
                catalog.insert(row.0.clone());
            }
            counts.insert(row.0, row.1);
        }
    }

    if missing_in_catalog {
        let _ = conn.execute(
            "INSERT OR IGNORE INTO folder_specialty_catalog(project, tag, created) \
             SELECT DISTINCT project, tag, created FROM folder_tags WHERE project=?1",
            params![project],
        );
    }

    let mut known: Vec<String> = catalog.into_iter().collect();
    known.sort_by_key(|a| a.to_lowercase());
    Ok(known
        .iter()
        .map(|t| TagStat {
            tag: t.clone(),
            count: *counts.get(t).unwrap_or(&0),
        })
        .collect())
}

pub fn folder_specialties_matrix(
    conn: &Connection,
    project: &str,
    log_root: &std::path::Path,
) -> CoreResult<FolderSpecialtiesMatrix> {
    let scope = project_scope(project, log_root)?;
    conn.execute(
        "INSERT OR IGNORE INTO folder_specialty_catalog(project, tag, created) \
         SELECT DISTINCT project, tag, created FROM folder_tags WHERE project=?1",
        params![scope.project],
    )?;

    let mut known: Vec<String> = conn
        .prepare(
            "SELECT tag FROM folder_specialty_catalog WHERE project=?1 \
             UNION SELECT DISTINCT tag FROM folder_tags WHERE project=?1",
        )?
        .query_map(params![scope.project], |r| r.get::<_, String>(0))?
        .flatten()
        .collect();
    known.sort_by_key(|a| a.to_lowercase());
    known.dedup();

    let mut counts: BTreeMap<String, i64> = BTreeMap::new();
    {
        let mut stmt = conn.prepare(
            "SELECT tag, COUNT(DISTINCT path) FROM folder_tags WHERE project=?1 GROUP BY tag",
        )?;
        let rows = stmt.query_map(params![scope.project], |r| {
            Ok((r.get::<_, String>(0)?, r.get::<_, i64>(1)?))
        })?;
        for row in rows.flatten() {
            counts.insert(row.0, row.1);
        }
    }
    let specialties: Vec<TagStat> = known
        .iter()
        .map(|t| TagStat {
            tag: t.clone(),
            count: *counts.get(t).unwrap_or(&0),
        })
        .collect();

    let folders_base = collect_project_folders_fast(conn, &scope.project, log_root)?;
    let mut assignments: BTreeMap<String, Vec<String>> = BTreeMap::new();
    {
        let mut stmt = conn.prepare(
            "SELECT path, tag FROM folder_tags WHERE project=?1 ORDER BY created, tag",
        )?;
        let rows = stmt.query_map(params![scope.project], |r| {
            Ok((
                r.get::<_, Option<String>>(0)?.unwrap_or_default(),
                r.get::<_, String>(1)?,
            ))
        })?;
        for row in rows.flatten() {
            assignments.entry(row.0).or_default().push(row.1);
        }
    }
    let mut folders: Vec<FolderSpecialty> = Vec::new();
    let mut seen: BTreeSet<String> = BTreeSet::new();
    for f in &folders_base {
        let mut tags: Vec<String> = assignments.get(&f.rel).cloned().unwrap_or_default();
        tags.sort_by_key(|a| a.to_lowercase());
        tags.dedup();
        seen.insert(f.rel.clone());
        folders.push(FolderSpecialty {
            rel: f.rel.clone(),
            name: f.name.clone(),
            tags,
        });
    }
    // Any folder_tags rows whose folder is not in the fast list (should be rare).
    for (rel, entries) in assignments {
        if rel.is_empty() || rel == "." || seen.contains(&rel) {
            continue;
        }
        let full = scope.root.join(rel.replace('/', std::path::MAIN_SEPARATOR_STR));
        if !full.is_dir() {
            continue;
        }
        let mut tags: Vec<String> = entries;
        tags.sort_by_key(|a| a.to_lowercase());
        tags.dedup();
        let name = full
            .file_name()
            .map(|n| n.to_string_lossy().to_string())
            .unwrap_or_else(|| rel.clone());
        folders.push(FolderSpecialty { rel, name, tags });
    }
    folders.sort_by_key(|a| a.rel.to_lowercase());

    Ok(FolderSpecialtiesMatrix {
        project: scope.project,
        specialties,
        folders,
    })
}

/// Adds a specialty to the project catalog (without assigning it to folders yet).
pub fn add_folder_specialty(conn: &Connection, project: &str, raw: &str) -> CoreResult<String> {
    let Some(tag) = normalize_tag(raw) else {
        return Err(CoreError::Other("اسم التخصص غير صالح.".into()));
    };
    let variant = resolve_folder_specialty_variant(conn, project, &tag)?;
    conn.execute(
        "INSERT OR IGNORE INTO folder_specialty_catalog(project, tag, created) VALUES(?1,?2,?3)",
        params![project, variant, now_stamp()],
    )?;
    Ok(variant)
}

fn resolve_folder_specialty_variant(conn: &Connection, project: &str, base: &str) -> CoreResult<String> {
    let candidates: Vec<String> = conn
        .prepare(
            "SELECT tag FROM folder_specialty_catalog WHERE project=?1 \
             UNION SELECT DISTINCT tag FROM folder_tags WHERE project=?1",
        )?
        .query_map(params![project], |r| r.get::<_, String>(0))?
        .flatten()
        .collect();
    for c in candidates {
        if tag_eq(&c, base) {
            return Ok(c.trim().to_string());
        }
    }
    Ok(base.to_string())
}

/// Assigns the chosen specialty set to one or more folders, logging the diff.
pub fn set_folder_specialties(
    conn: &Connection,
    project: &str,
    log_root: &std::path::Path,
    rel_paths: &[String],
    tags_in: &[String],
) -> CoreResult<usize> {
    let scope = project_scope(project, log_root)?;
    let mut folders: Vec<(std::path::PathBuf, String, String)> = Vec::new();
    for raw in rel_paths {
        let (dir, rel) = resolve_rel_dir_in_project(&scope, raw, false)?;
        if rel.is_empty() || folders.iter().any(|(_, r, _)| r == &rel) {
            continue;
        }
        let name = dir
            .file_name()
            .map(|n| n.to_string_lossy().to_string())
            .unwrap_or_else(|| rel.clone());
        folders.push((dir, rel, name));
    }
    if folders.is_empty() {
        return Err(CoreError::Other("لم يتم تحديد أي مجلد.".into()));
    }

    let mut chosen: Vec<String> = Vec::new();
    for raw in tags_in {
        for piece in parse_tag_input(raw) {
            let variant = resolve_folder_specialty_variant(conn, &scope.project, &piece)?;
            if !chosen.iter().any(|t| tag_eq(t, &variant)) {
                chosen.push(variant);
            }
        }
    }
    let chosen_set: BTreeSet<String> = chosen.iter().cloned().collect();
    let now = now_stamp();
    let tx = conn.unchecked_transaction()?;
    for tag in &chosen {
        tx.execute(
            "INSERT OR IGNORE INTO folder_specialty_catalog(project, tag, created) VALUES(?1,?2,?3)",
            params![scope.project, tag, now],
        )?;
    }
    let mut logged = 0usize;
    for (dir, rel, name) in &folders {
        let prev: BTreeSet<String> = tx
            .prepare("SELECT tag FROM folder_tags WHERE project=?1 AND path=?2")?
            .query_map(params![scope.project, rel], |r| r.get::<_, String>(0))?
            .flatten()
            .collect();
        tx.execute(
            "DELETE FROM folder_tags WHERE project=?1 AND path=?2",
            params![scope.project, rel],
        )?;
        for tag in &chosen {
            tx.execute(
                "INSERT OR IGNORE INTO folder_tags(project,path,tag,created) VALUES(?1,?2,?3,?4)",
                params![scope.project, rel, tag, now],
            )?;
        }
        let added: Vec<String> = chosen_set.difference(&prev).cloned().collect();
        let removed: Vec<String> = prev.difference(&chosen_set).cloned().collect();
        let path_str = clean_abs(dir).to_string_lossy().to_string();
        if !added.is_empty() {
            let mut sorted = added;
            sorted.sort();
            let details = format!("إضافة تخصصات للمجلد «{name}»: {}", sorted.join(", "));
            log_activity(&tx, &scope.project, "تخصيص المجلد", &details, Some(&path_str))?;
            logged += 1;
        }
        if !removed.is_empty() {
            let mut sorted = removed;
            sorted.sort();
            let details = format!("إزالة تخصصات من المجلد «{name}»: {}", sorted.join(", "));
            log_activity(&tx, &scope.project, "تخصيص المجلد", &details, Some(&path_str))?;
            logged += 1;
        }
    }
    tx.commit()?;
    Ok(logged)
}

/// Permanently removes a specialty from the project catalog and every folder.
pub fn remove_folder_specialty(conn: &Connection, project: &str, raw_tag: &str) -> CoreResult<bool> {
    let Some(tag) = normalize_tag(raw_tag) else {
        return Err(CoreError::Other("اسم التخصص غير صالح.".into()));
    };
    let variant = resolve_folder_specialty_variant(conn, project, &tag)?;
    let tx = conn.unchecked_transaction()?;
    let a = tx.execute(
        "DELETE FROM folder_specialty_catalog WHERE project=?1 AND tag=?2",
        params![project, variant],
    )?;
    let b = tx.execute(
        "DELETE FROM folder_tags WHERE project=?1 AND tag=?2",
        params![project, variant],
    )?;
    if a > 0 || b > 0 {
        let details = format!("حذف التخصص {variant} من المشروع");
        log_activity(&tx, project, "حذف تخصص", &details, None)?;
    }
    tx.commit()?;
    Ok(a > 0 || b > 0)
}
