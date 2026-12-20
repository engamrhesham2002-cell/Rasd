//! Phase-3 integration tests: differential indexer, debounced watcher, rename
//! migration across every SQLite table + relation nodes + snapshot, recycle bin,
//! multi-tags, folder specialties, collections, preview and project map.
//!
//! Every test runs in its own `TempDir`; the real user LOG / APP_DATA are never touched.

use rasd_core::collections;
use rasd_core::db;
use rasd_core::file_ops::{self, ProjectViewStateInput};
use rasd_core::indexer::{scan_project, ProjectWatcher, WatchBatch};
use rasd_core::resource_policy::ResourcePolicy;
use rasd_core::tags;
use rusqlite::{params, Connection};
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::mpsc;
use std::time::Duration;
use tempfile::TempDir;

struct Env {
    _dir: TempDir,
    log_root: PathBuf,
    app_data_dir: PathBuf,
    conn: Connection,
}

fn setup() -> Env {
    let dir = TempDir::new().unwrap();
    let base = dir.path().to_path_buf();
    let log_root = base.join("Log");
    let app_data_dir = base.join(".rasd_data");
    fs::create_dir_all(&log_root).unwrap();
    fs::create_dir_all(&app_data_dir).unwrap();
    let conn = db::init(&app_data_dir.join(".office_index.db")).unwrap();
    Env {
        _dir: dir,
        log_root,
        app_data_dir,
        conn,
    }
}

fn policy() -> ResourcePolicy {
    ResourcePolicy {
        watcher_debounce_ms: 80,
        watcher_max_wait_ms: 400,
        scan_workers: 3,
        progress_every: 250,
        scan_limit: 10_000,
    }
}

fn clean(p: &Path) -> PathBuf {
    fs::canonicalize(p).unwrap()
}

fn clean_str(p: &Path) -> String {
    let s = clean(p).to_string_lossy().to_string();
    file_ops::strip_verbatim(&s)
}

fn make_project(env: &Env, name: &str) -> PathBuf {
    let dir = env.log_root.join(name);
    fs::create_dir_all(&dir).unwrap();
    dir
}

fn count(conn: &Connection, sql: &str, args: &[&dyn rusqlite::ToSql]) -> i64 {
    conn.query_row(sql, args, |r| r.get::<_, i64>(0)).unwrap()
}

// ---------------------------------------------------------------------------
// 1. Differential scan
// ---------------------------------------------------------------------------

#[test]
fn differential_scan_first_scan_add_modify_remove_and_first_scan_suppression() {
    let env = setup();
    let root = make_project(&env, "Alpha");
    fs::create_dir_all(root.join("DWG")).unwrap();
    fs::create_dir_all(root.join("PDF")).unwrap();
    fs::create_dir_all(root.join(".hidden")).unwrap();
    fs::create_dir_all(root.join("مهام المشروع")).unwrap();
    fs::write(root.join("DWG/plan.dwg"), b"dwg-one").unwrap();
    fs::write(root.join("PDF/report.pdf"), b"pdf-one").unwrap();
    fs::write(root.join("root.txt"), b"root").unwrap();
    fs::write(root.join(".hidden/secret.txt"), b"secret").unwrap();
    fs::write(root.join("مهام المشروع/مهمة-اختبار.json"), b"{}").unwrap();
    fs::write(root.join("مهام المشروع/عادي.txt"), b"keep").unwrap();

    // --- First scan: no added change rows, no activity rows, state marked done.
    let first = scan_project(&env.conn, "Alpha", &root, &policy(), None).unwrap();
    assert!(first.first_scan);
    assert_eq!(first.scanned, 4, "root.txt + DWG + PDF + non-task file in task folder; hidden dir and task artifact skipped");
    assert_eq!(first.added, 0);
    assert_eq!(first.modified, 0);
    assert_eq!(first.removed, 0);
    assert_eq!(first.errors, 0);
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM files WHERE project='Alpha'", &[]), 4);
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM file_changes WHERE project='Alpha'", &[]), 0);
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM activity_log WHERE project='Alpha'", &[]), 0);
    assert_eq!(
        count(&env.conn, "SELECT COUNT(*) FROM files WHERE name='secret.txt'", &[]),
        0
    );
    assert_eq!(
        count(&env.conn, "SELECT COUNT(*) FROM files WHERE name='مهمة-اختبار.json'", &[]),
        0
    );
    assert_eq!(
        count(&env.conn, "SELECT initial_scan_done FROM project_scan_state WHERE project='Alpha'", &[]),
        1
    );

    // --- Second scan with no changes: nothing to write.
    let second = scan_project(&env.conn, "Alpha", &root, &policy(), None).unwrap();
    assert!(!second.first_scan);
    assert_eq!((second.added, second.modified, second.removed), (0, 0, 0));
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM file_changes WHERE project='Alpha'", &[]), 0);
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM activity_log WHERE project='Alpha'", &[]), 0);

    // --- Add + modify + remove.
    fs::write(root.join("DWG/new.dwg"), b"new-plan").unwrap();
    fs::write(root.join("PDF/report.pdf"), b"pdf-changed-with-more-bytes").unwrap();
    fs::remove_file(root.join("root.txt")).unwrap();

    let progress_hits = std::sync::Mutex::new(Vec::<usize>::new());
    let cb = |p: rasd_core::indexer::ScanProgress| {
        progress_hits.lock().unwrap().push(p.scanned);
    };
    let third = scan_project(&env.conn, "Alpha", &root, &policy(), Some(&cb)).unwrap();
    assert!(!third.first_scan);
    assert_eq!(third.scanned, 4);
    assert_eq!(third.added, 1);
    assert_eq!(third.modified, 1);
    assert_eq!(third.removed, 1);

    // file_changes rows
    let mut kinds: Vec<(String, String)> = env
        .conn
        .prepare("SELECT kind, name FROM file_changes c JOIN files f ON f.path=c.path WHERE c.project='Alpha'")
        .unwrap()
        .query_map([], |r| Ok((r.get(0)?, r.get(1)?)))
        .unwrap()
        .flatten()
        .collect();
    kinds.sort();
    assert_eq!(
        kinds,
        vec![
            ("added".to_string(), "new.dwg".to_string()),
            ("modified".to_string(), "report.pdf".to_string()),
        ]
    );
    // removed row has no matching files row, so it wasn't in the join above.
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM file_changes WHERE project='Alpha' AND kind='removed'", &[]), 1);

    // activity_log labels (exact Python parity)
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM activity_log WHERE project='Alpha' AND action='إضافة ملف'", &[]), 1);
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM activity_log WHERE project='Alpha' AND action='تعديل ملف'", &[]), 1);
    assert_eq!(
        count(&env.conn, "SELECT COUNT(*) FROM activity_log WHERE project='Alpha' AND action='إزالة ملف من مجلد المشروع'", &[]),
        1
    );
    assert_eq!(
        count(&env.conn, "SELECT COUNT(*) FROM activity_log WHERE project='Alpha' AND details='إضافة ملف: new.dwg'", &[]),
        1
    );

    // files table updated; removed row is gone.
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM files WHERE project='Alpha' AND name='root.txt'", &[]), 0);
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM files WHERE project='Alpha' AND name='new.dwg'", &[]), 1);
    let report_size: i64 = env
        .conn
        .query_row("SELECT size FROM files WHERE name='report.pdf'", [], |r| r.get(0))
        .unwrap();
    assert_eq!(report_size, b"pdf-changed-with-more-bytes".len() as i64);

    // FTS reflects the new file (trigger-maintained).
    let fts_hits: i64 = env
        .conn
        .query_row(
            "SELECT COUNT(*) FROM files_fts WHERE files_fts MATCH 'new'",
            [],
            |r| r.get(0),
        )
        .unwrap();
    assert!(fts_hits >= 1);

    // Progress callback fired on the 250-file boundary only when >= 250 files are scanned;
    // our callback must never observe a non-multiple of `progress_every`.
    for hit in progress_hits.lock().unwrap().iter() {
        assert_eq!(*hit % 250, 0);
    }
}

// ---------------------------------------------------------------------------
// 2. Rename file: migration across every table + relation nodes + snapshot + FTS
// ---------------------------------------------------------------------------

fn seed_references(env: &Env, project: &str, old_abs: &str, old_rel: &str) {
    let now = "2026-01-01 10:00:00";
    // tags
    env.conn
        .execute("INSERT INTO tags(path, tag) VALUES(?1, '#MEP')", params![old_abs])
        .unwrap();
    env.conn
        .execute(
            "INSERT OR IGNORE INTO file_tag_catalog(project, tag, created) VALUES(?1,'MEP',?2)",
            params![project, now],
        )
        .unwrap();
    // favorites
    env.conn
        .execute(
            "INSERT INTO favorites(project, path, kind, created) VALUES(?1, ?2, 'file', ?3)",
            params![project, old_abs, now],
        )
        .unwrap();
    // file_links (both columns)
    env.conn
        .execute(
            "INSERT INTO file_links(project, path1, path2) VALUES(?1, ?2, 'X:/other.pdf')",
            params![project, old_abs],
        )
        .unwrap();
    env.conn
        .execute(
            "INSERT INTO file_links(project, path1, path2) VALUES(?1, 'X:/other2.pdf', ?2)",
            params![project, old_abs],
        )
        .unwrap();
    // file_open_history
    env.conn
        .execute(
            "INSERT INTO file_open_history(project, path, opened_at) VALUES(?1, ?2, ?3)",
            params![project, old_abs, now],
        )
        .unwrap();
    // file_changes
    env.conn
        .execute(
            "INSERT INTO file_changes(project, path, kind, changed_at) VALUES(?1, ?2, 'modified', ?3)",
            params![project, old_abs, now],
        )
        .unwrap();
    // recycle_bin (row pointing to the *original* path; bin path lives elsewhere)
    env.conn
        .execute(
            "INSERT INTO recycle_bin(project, original_path, bin_path, deleted_at) VALUES(?1, ?2, 'Z:/bin/deadbeef_x', ?3)",
            params![project, old_abs, now],
        )
        .unwrap();
    // activity_log
    env.conn
        .execute(
            "INSERT INTO activity_log(project, action, details, path, occurred_at) VALUES(?1, 'فتح ملف', 'd', ?2, ?3)",
            params![project, old_abs, now],
        )
        .unwrap();
    // workspace_tools
    env.conn
        .execute(
            "INSERT INTO workspace_tools(project, title, kind, path) VALUES(?1, 'tool', 'file', ?2)",
            params![project, old_abs],
        )
        .unwrap();
    // project_view_state current_rel under the file's folder
    env.conn
        .execute(
            "INSERT INTO project_view_state(project, current_rel, mode, folder_filter, project_filter, discipline, tag_filter, sort_col, sort_desc, column_widths) \
             VALUES(?1, 'DWG', 'folder', 'الكل', 'الكل', 'الكل', 'الكل', 'name', 0, '{}')",
            params![project],
        )
        .unwrap();
    // relation tree + nodes + edge
    env.conn
        .execute(
            "INSERT INTO relation_trees(tree_id, project, name, description, root_node_id, layout_mode, created_at, updated_at) \
             VALUES('tree-1', ?1, 'Main', '', NULL, 'horizontal', ?2, ?2)",
            params![project, now],
        )
        .unwrap();
    env.conn
        .execute(
            "INSERT INTO relation_nodes(node_id, tree_id, file_path, rel_path, label, note, x, y, created_at) \
             VALUES('node-a', 'tree-1', ?1, ?2, 'A', '', 0, 0, ?3)",
            params![old_abs, old_rel, now],
        )
        .unwrap();
    env.conn
        .execute(
            "INSERT INTO relation_nodes(node_id, tree_id, file_path, rel_path, label, note, x, y, created_at) \
             VALUES('node-b', 'tree-1', 'X:/elsewhere.pdf', '', 'B', '', 0, 0, ?1)",
            params![now],
        )
        .unwrap();
    env.conn
        .execute(
            "INSERT INTO relation_edges(edge_id, tree_id, source_id, target_id, relation_type, note, color, created_at) \
             VALUES('edge-1', 'tree-1', 'node-a', 'node-b', 'مرتبط بـ', '', NULL, ?1)",
            params![now],
        )
        .unwrap();
}

#[test]
fn miller_and_rename_file_migrates_all_tables_relations_snapshot_and_fts() {
    let env = setup();
    let root = make_project(&env, "Alpha");
    fs::create_dir_all(root.join("DWG")).unwrap();
    fs::write(root.join("DWG/plan.dwg"), b"dwg").unwrap();
    fs::write(root.join("DWG/plan2.dwg"), b"dwg2").unwrap();

    scan_project(&env.conn, "Alpha", &root, &policy(), None).unwrap();
    let old_abs = clean_str(&root.join("DWG/plan.dwg"));
    let old_rel = "DWG/plan.dwg".to_string();
    seed_references(&env, "Alpha", &old_abs, &old_rel);

    let out = file_ops::rename_item(
        &env.conn,
        &env.app_data_dir,
        "Alpha",
        &env.log_root,
        &old_abs,
        "renamed.dwg",
    )
    .unwrap();

    let new_abs = clean_str(&root.join("DWG/renamed.dwg"));
    assert_eq!(out.new_name, "renamed.dwg");
    assert_eq!(out.old_name, "plan.dwg");
    assert_eq!(out.new_rel, "DWG/renamed.dwg");
    assert!(out.updated_rows > 0);
    assert!(Path::new(&new_abs).is_file());
    assert!(!Path::new(&old_abs).exists());

    // files
    let row: (String, String, String) = env
        .conn
        .query_row(
            "SELECT rel, name, path FROM files WHERE path=?1",
            params![new_abs],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
        )
        .unwrap();
    assert_eq!(row.1, "renamed.dwg");
    assert_eq!(row.0, "DWG/renamed.dwg");
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM files WHERE path=?1", &[&old_abs]), 0);
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM files WHERE name='plan.dwg'", &[]), 0);

    // tags / favorites / links / history / changes / activity / tools
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM tags WHERE path=?1", &[&new_abs]), 1);
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM favorites WHERE path=?1", &[&new_abs]), 1);
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM file_links WHERE path1=?1", &[&new_abs]), 1);
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM file_links WHERE path2=?1", &[&new_abs]), 1);
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM file_open_history WHERE path=?1", &[&new_abs]), 1);
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM file_changes WHERE path=?1", &[&new_abs]), 1);
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM activity_log WHERE path=?1 AND action='فتح ملف'", &[&new_abs]), 1);
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM activity_log WHERE path=?1 AND action='إعادة تسمية'", &[&new_abs]), 1);
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM workspace_tools WHERE path=?1", &[&new_abs]), 1);
    // recycle_bin.original_path migrated; bin_path untouched.
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM recycle_bin WHERE original_path=?1", &[&new_abs]), 1);
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM recycle_bin WHERE bin_path='Z:/bin/deadbeef_x'", &[]), 1);
    // project_view_state.current_rel (the containing folder) is untouched by a file rename.
    let view_rel: String = env
        .conn
        .query_row("SELECT current_rel FROM project_view_state WHERE project='Alpha'", [], |r| r.get(0))
        .unwrap();
    assert_eq!(view_rel, "DWG");
    // No old path remaining anywhere we seeded.
    for table in ["tags", "files", "favorites", "file_open_history", "file_changes", "workspace_tools"] {
        assert_eq!(
            count(&env.conn, &format!("SELECT COUNT(*) FROM {table} WHERE path=?1"), &[&old_abs]),
            0,
            "{table} still references the old path"
        );
    }

    // relation nodes migrated (both file_path and rel_path), snapshot JSON written.
    let (fp, rp): (String, String) = env
        .conn
        .query_row(
            "SELECT file_path, rel_path FROM relation_nodes WHERE node_id='node-a'",
            [],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .unwrap();
    assert_eq!(fp, new_abs);
    assert_eq!(rp, "DWG/renamed.dwg");
    let snap_path = env.app_data_dir.join("relations_backup").join("Alpha.json");
    assert!(snap_path.is_file(), "relation snapshot must be written atomically");
    let snap_text = fs::read_to_string(&snap_path).unwrap();
    assert!(snap_text.contains("DWG/renamed.dwg"));
    assert!(snap_text.contains("node-a"));
    assert!(!snap_text.contains("DWG/plan.dwg"));

    // files_fts rebuilt: matches the new name, not the old one.
    let new_hits: i64 = env
        .conn
        .query_row(
            "SELECT COUNT(*) FROM files_fts WHERE files_fts MATCH 'renamed'",
            [],
            |r| r.get(0),
        )
        .unwrap();
    assert_eq!(new_hits, 1);
    let old_hits: i64 = env
        .conn
        .query_row(
            "SELECT COUNT(*) FROM files_fts WHERE files_fts MATCH 'name:plan'",
            [],
            |r| r.get(0),
        )
        .unwrap_or(0);
    assert_eq!(old_hits, 0);
}

#[test]
fn rename_folder_migrates_entire_subtree() {
    let env = setup();
    let root = make_project(&env, "Beta");
    fs::create_dir_all(root.join("DWG/sub")).unwrap();
    fs::write(root.join("DWG/plan.dwg"), b"a").unwrap();
    fs::write(root.join("DWG/sub/detail.dwg"), b"b").unwrap();
    scan_project(&env.conn, "Beta", &root, &policy(), None).unwrap();

    let old_dir = clean_str(&root.join("DWG"));
    let file1 = clean_str(&root.join("DWG/plan.dwg"));
    let file2 = clean_str(&root.join("DWG/sub/detail.dwg"));
    let now = "2026-01-01 10:00:00";

    env.conn
        .execute("INSERT INTO tags(path, tag) VALUES(?1, 'Struct')", params![file1])
        .unwrap();
    env.conn
        .execute(
            "INSERT INTO folder_tags(project, path, tag, created) VALUES('Beta', 'DWG', 'MEP', ?1)",
            params![now],
        )
        .unwrap();
    env.conn
        .execute(
            "INSERT INTO favorites(project, path, kind, created) VALUES('Beta', ?1, 'folder', ?2)",
            params![old_dir, now],
        )
        .unwrap();
    env.conn
        .execute(
            "INSERT INTO project_view_state(project, current_rel, mode, folder_filter, project_filter, discipline, tag_filter, sort_col, sort_desc, column_widths) \
             VALUES('Beta', 'DWG/sub', 'folder', 'الكل', 'الكل', 'الكل', 'الكل', 'name', 0, '{}')",
            [],
        )
        .unwrap();
    env.conn
        .execute(
            "INSERT INTO relation_trees(tree_id, project, name, description, root_node_id, layout_mode, created_at, updated_at) \
             VALUES('tree-b', 'Beta', 'T', '', NULL, 'horizontal', ?1, ?1)",
            params![now],
        )
        .unwrap();
    env.conn
        .execute(
            "INSERT INTO relation_nodes(node_id, tree_id, file_path, rel_path, label, note, x, y, created_at) \
             VALUES('nb1', 'tree-b', ?1, 'DWG/plan.dwg', 'P', '', 0, 0, ?2)",
            params![file1, now],
        )
        .unwrap();
    env.conn
        .execute(
            "INSERT INTO relation_nodes(node_id, tree_id, file_path, rel_path, label, note, x, y, created_at) \
             VALUES('nb2', 'tree-b', ?1, 'DWG/sub/detail.dwg', 'D', '', 0, 0, ?2)",
            params![file2, now],
        )
        .unwrap();

    let out = file_ops::rename_item(&env.conn, &env.app_data_dir, "Beta", &env.log_root, &old_dir, "Drawings").unwrap();
    assert_eq!(out.new_rel, "Drawings");
    assert_eq!(out.new_name, "Drawings");

    let new_file1 = clean_str(&root.join("Drawings/plan.dwg"));
    let new_file2 = clean_str(&root.join("Drawings/sub/detail.dwg"));
    let new_dir = clean_str(&root.join("Drawings"));

    let mut files: Vec<(String, String)> = env
        .conn
        .prepare("SELECT path, rel FROM files WHERE project='Beta' ORDER BY rel")
        .unwrap()
        .query_map([], |r| Ok((r.get(0)?, r.get(1)?)))
        .unwrap()
        .flatten()
        .collect();
    files.sort_by(|a, b| a.1.cmp(&b.1));
    assert_eq!(
        files,
        vec![
            (new_file1.clone(), "Drawings/plan.dwg".to_string()),
            (new_file2.clone(), "Drawings/sub/detail.dwg".to_string()),
        ]
    );

    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM tags WHERE path=?1 AND tag='Struct'", &[&new_file1]), 1);
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM folder_tags WHERE project='Beta' AND path='Drawings' AND tag='MEP'", &[]), 1);
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM favorites WHERE project='Beta' AND path=?1 AND kind='folder'", &[&new_dir]), 1);
    let view_rel: String = env
        .conn
        .query_row("SELECT current_rel FROM project_view_state WHERE project='Beta'", [], |r| r.get(0))
        .unwrap();
    assert_eq!(view_rel, "Drawings/sub");
    let node1: (String, String) = env
        .conn
        .query_row("SELECT file_path, rel_path FROM relation_nodes WHERE node_id='nb1'", [], |r| Ok((r.get(0)?, r.get(1)?)))
        .unwrap();
    assert_eq!(node1, (new_file1.clone(), "Drawings/plan.dwg".to_string()));
    let node2: (String, String) = env
        .conn
        .query_row("SELECT file_path, rel_path FROM relation_nodes WHERE node_id='nb2'", [], |r| Ok((r.get(0)?, r.get(1)?)))
        .unwrap();
    assert_eq!(node2, (new_file2.clone(), "Drawings/sub/detail.dwg".to_string()));

    // FTS rebuilt with the new rel path.
    let hits: i64 = env
        .conn
        .query_row("SELECT COUNT(*) FROM files_fts WHERE files_fts MATCH 'Drawings'", [], |r| r.get(0))
        .unwrap();
    assert!(hits >= 2);
}

// ---------------------------------------------------------------------------
// 3. Internal recycle bin (soft delete -> restore -> empty) + containment
// ---------------------------------------------------------------------------

#[test]
fn recycle_bin_lives_in_app_data_and_restores_and_empties() {
    let env = setup();
    let root = make_project(&env, "Gamma");
    fs::create_dir_all(root.join("DWG")).unwrap();
    let file = root.join("DWG/plan.dwg");
    fs::write(&file, b"plan-bytes").unwrap();
    scan_project(&env.conn, "Gamma", &root, &policy(), None).unwrap();
    let abs = clean_str(&file);

    tags::apply_tags_to_paths(&env.conn, "Gamma", &env.log_root, std::slice::from_ref(&abs), &["MEP".into()]).unwrap();
    let fav = file_ops::toggle_favorite(&env.conn, "Gamma", &env.log_root, std::slice::from_ref(&abs), None).unwrap();
    assert!(fav.favorited);
    assert_eq!(fav.count, 1);

    // Strict containment: paths outside the project are rejected.
    let outside = clean_str(&env.log_root);
    let err = file_ops::rename_item(&env.conn, &env.app_data_dir, "Gamma", &env.log_root, &outside, "hack").unwrap_err();
    assert!(err.to_string().contains("خارج مجلد المشروع") || err.to_string().contains("العنصر"));
    let escape = root.join("..").join("escape.txt");
    fs::write(&escape, b"x").unwrap();
    let del_err = file_ops::soft_delete_items(&env.conn, &env.app_data_dir, "Gamma", &env.log_root, &[escape.to_string_lossy().to_string()]).unwrap_err();
    assert!(del_err.to_string().contains("خارج مجلد المشروع"));
    fs::write(&escape, b"y").unwrap();
    let _ = fs::remove_file(&escape);

    // Soft delete -> file lands in APP_DATA_DIR/.recycle_bin/Gamma/...
    let del = file_ops::soft_delete_items(&env.conn, &env.app_data_dir, "Gamma", &env.log_root, std::slice::from_ref(&abs)).unwrap();
    assert_eq!(del.completed, 1);
    assert!(!file.exists());
    let (orig, bin): (String, String) = env
        .conn
        .query_row("SELECT original_path, bin_path FROM recycle_bin WHERE project='Gamma'", [], |r| Ok((r.get(0)?, r.get(1)?)))
        .unwrap();
    assert_eq!(orig, abs);
    assert!(Path::new(&bin).is_file());
    let expected_bin_root = clean(&env.app_data_dir.join(".recycle_bin").join("Gamma"));
    assert!(clean(Path::new(&bin)).starts_with(&expected_bin_root));
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM files WHERE path=?1", &[&abs]), 0);
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM tags WHERE path=?1", &[&abs]), 0);
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM favorites WHERE path=?1", &[&abs]), 0);
    assert_eq!(
        count(&env.conn, "SELECT COUNT(*) FROM activity_log WHERE project='Gamma' AND action='حذف إلى السلة'", &[]),
        1
    );

    // Recycle-bin collection reflects the item while it lives in APP_DATA.
    let items = collections::list_collection_items(&env.conn, &env.log_root, "Gamma", "recycle_bin", None, None, None, None).unwrap();
    assert_eq!(items.len(), 1);
    assert_eq!(items[0].kind, "recycle_item");
    assert_eq!(items[0].name, "plan.dwg");
    assert_eq!(items[0].original_path.as_deref(), Some(abs.as_str()));
    assert!(items[0].deleted_at.is_some());

    // Restore -> back at original path, bin row gone, folder recreated if needed.
    fs::remove_dir_all(root.join("DWG")).unwrap();
    let restored = file_ops::restore_recycled_items(&env.conn, "Gamma", &env.log_root, std::slice::from_ref(&bin)).unwrap();
    assert_eq!(restored.completed, 1);
    assert_eq!(restored.failed.len(), 0);
    assert!(file.is_file());
    assert!(!Path::new(&bin).exists());
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM recycle_bin WHERE project='Gamma'", &[]), 0);
    assert_eq!(
        count(&env.conn, "SELECT COUNT(*) FROM activity_log WHERE project='Gamma' AND action='استرجاع ملف'", &[]),
        1
    );

    // Soft delete again then empty the whole recycle bin.
    let del2 = file_ops::soft_delete_items(&env.conn, &env.app_data_dir, "Gamma", &env.log_root, std::slice::from_ref(&abs)).unwrap();
    assert_eq!(del2.completed, 1);
    let emptied = file_ops::empty_recycle_bin(&env.conn, &env.app_data_dir, "Gamma", None).unwrap();
    assert_eq!(emptied.completed, 1);
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM recycle_bin WHERE project='Gamma'", &[]), 0);
    let bin_root = env.app_data_dir.join(".recycle_bin").join("Gamma");
    assert!(!bin_root.exists());
    assert_eq!(
        count(&env.conn, "SELECT COUNT(*) FROM activity_log WHERE project='Gamma' AND action='تفريغ السلة'", &[]),
        1
    );
    // Nothing was ever written inside the LOG project folder by Rasd internals.
    let mut entries: Vec<String> = fs::read_dir(&root)
        .unwrap()
        .flatten()
        .map(|e| e.file_name().to_string_lossy().to_string())
        .collect();
    entries.sort();
    assert_eq!(entries, vec!["DWG".to_string()]);
}

// ---------------------------------------------------------------------------
// 4. Tags + folder specialties
// ---------------------------------------------------------------------------

#[test]
fn tags_and_folder_specialties_matrix_and_collections() {
    let env = setup();
    let root = make_project(&env, "Delta");
    fs::create_dir_all(root.join("DWG")).unwrap();
    fs::create_dir_all(root.join("PDF")).unwrap();
    fs::write(root.join("DWG/plan.dwg"), b"x").unwrap();
    fs::write(root.join("PDF/report.pdf"), b"yy").unwrap();
    scan_project(&env.conn, "Delta", &root, &policy(), None).unwrap();
    let plan = clean_str(&root.join("DWG/plan.dwg"));
    let dwg_dir = clean_str(&root.join("DWG"));

    // Multi-tags on a file and on a folder.
    let n = tags::apply_tags_to_paths(
        &env.conn,
        "Delta",
        &env.log_root,
        std::slice::from_ref(&plan),
        &["#MEP, Arch".into(), "عاجل".into()],
    )
    .unwrap();
    assert_eq!(n, 1);
    let plan_tags: Vec<String> = env
        .conn
        .prepare("SELECT tag FROM tags WHERE lower(path)=lower(?1) ORDER BY tag")
        .unwrap()
        .query_map(params![plan], |r| r.get(0))
        .unwrap()
        .flatten()
        .collect();
    assert_eq!(plan_tags.len(), 3);
    assert!(plan_tags.contains(&"MEP".to_string()));
    assert!(!plan_tags.iter().any(|t| t.starts_with('#')));

    tags::apply_tags_to_paths(&env.conn, "Delta", &env.log_root, std::slice::from_ref(&dwg_dir), &["MEP".into()]).unwrap();

    let stats = tags::project_tag_stats(&env.conn, "Delta", &env.log_root).unwrap();
    let mep = stats.iter().find(|s| s.tag == "MEP").unwrap();
    assert_eq!(mep.count, 2, "file + folder tagged MEP");

    // Replacing a file's tags cascades removals.
    tags::apply_tags_to_paths(&env.conn, "Delta", &env.log_root, std::slice::from_ref(&plan), &["MEP".into()]).unwrap();
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM tags WHERE lower(path)=lower(?1)", &[&plan]), 1);

    // Project catalog: adding and removing (removal deletes from every item).
    let saved = tags::set_project_tags(&env.conn, "Delta", &env.log_root, &["MEP".into(), "Arch".into(), "Civil".into()]).unwrap();
    assert_eq!(saved.len(), 3);
    let saved2 = tags::set_project_tags(&env.conn, "Delta", &env.log_root, &["MEP".into(), "Civil".into()]).unwrap();
    assert_eq!(saved2, vec!["MEP".to_string(), "Civil".to_string()]);
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM file_tag_catalog WHERE project='Delta' AND tag='Arch'", &[]), 0);
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM tags WHERE tag='Arch'", &[]), 0);

    // Folder specialties.
    let added = tags::add_folder_specialty(&env.conn, "Delta", "#MEP").unwrap();
    assert_eq!(added, "MEP");
    tags::add_folder_specialty(&env.conn, "Delta", "Arch").unwrap();
    let logged = tags::set_folder_specialties(
        &env.conn,
        "Delta",
        &env.log_root,
        &["DWG".into()],
        &["MEP".into(), "Arch".into()],
    )
    .unwrap();
    assert!(logged >= 1);
    let matrix = tags::folder_specialties_matrix(&env.conn, "Delta", &env.log_root).unwrap();
    assert_eq!(matrix.project, "Delta");
    let dwg_folder = matrix.folders.iter().find(|f| f.rel == "DWG").unwrap();
    assert_eq!(dwg_folder.tags, vec!["Arch".to_string(), "MEP".to_string()]);
    let mep_spec = matrix.specialties.iter().find(|s| s.tag == "MEP").unwrap();
    assert_eq!(mep_spec.count, 1);

    // specialty:<tag> collection returns the matching folder.
    let spec_items = collections::list_collection_items(
        &env.conn,
        &env.log_root,
        "Delta",
        "specialty:MEP",
        None,
        None,
        None,
        None,
    )
    .unwrap();
    assert_eq!(spec_items.len(), 1);
    assert_eq!(spec_items[0].rel, "DWG");
    assert!(spec_items[0].is_dir);
    assert_eq!(spec_items[0].specialties, vec!["Arch".to_string(), "MEP".to_string()]);

    // Removing a specialty cascades to the catalog + folder_tags.
    let removed = tags::remove_folder_specialty(&env.conn, "Delta", "Arch").unwrap();
    assert!(removed);
    let matrix2 = tags::folder_specialties_matrix(&env.conn, "Delta", &env.log_root).unwrap();
    assert!(!matrix2.specialties.iter().any(|s| s.tag == "Arch"));
    let dwg2 = matrix2.folders.iter().find(|f| f.rel == "DWG").unwrap();
    assert_eq!(dwg2.tags, vec!["MEP".to_string()]);
}

// ---------------------------------------------------------------------------
// 5. Collections, open recording, preview, map, overview, view state, activity delete
// ---------------------------------------------------------------------------

#[test]
fn collections_preview_map_overview_view_state_and_activity_delete() {
    let env = setup();
    let root = make_project(&env, "Epsilon");
    fs::create_dir_all(root.join("DWG/sub")).unwrap();
    fs::write(root.join("DWG/plan.dwg"), b"plan-bytes").unwrap();
    fs::write(root.join("DWG/sub/detail.dwg"), b"detail").unwrap();
    fs::write(root.join("notes.txt"), b"hello").unwrap();

    let rep = scan_project(&env.conn, "Epsilon", &root, &policy(), None).unwrap();
    assert_eq!(rep.scanned, 3);

    // Add a file after the first scan so `activity_log` gets an `إضافة ملف` row.
    fs::write(root.join("DWG/new-plan.dwg"), b"new").unwrap();
    let rep2 = scan_project(&env.conn, "Epsilon", &root, &policy(), None).unwrap();
    assert_eq!(rep2.added, 1);

    let plan = clean_str(&root.join("DWG/plan.dwg"));
    let detail = clean_str(&root.join("DWG/sub/detail.dwg"));

    // record_file_open updates files.last_open + history + activity.
    let recorded = file_ops::record_file_open(&env.conn, "Epsilon", &env.log_root, &plan).unwrap();
    assert_eq!(recorded, plan);
    let last_open: Option<String> = env
        .conn
        .query_row("SELECT last_open FROM files WHERE path=?1", params![plan], |r| r.get(0))
        .unwrap();
    assert!(last_open.is_some());
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM file_open_history WHERE project='Epsilon' AND path=?1", &[&plan]), 1);
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM activity_log WHERE project='Epsilon' AND action='فتح ملف'", &[]), 1);

    // Relation tree linking plan.dwg -> detail.dwg (outgoing) and back to plan (incoming from another edge).
    let now = "2026-01-01 10:00:00";
    env.conn
        .execute(
            "INSERT INTO relation_trees(tree_id, project, name, description, root_node_id, layout_mode, created_at, updated_at) \
             VALUES('t1', 'Epsilon', 'Structural', '', NULL, 'horizontal', ?1, ?1)",
            params![now],
        )
        .unwrap();
    env.conn
        .execute(
            "INSERT INTO relation_nodes(node_id, tree_id, file_path, rel_path, label, note, x, y, created_at) VALUES \
             ('n-plan', 't1', ?1, 'DWG/plan.dwg', 'Plan', '', 0, 0, ?3), \
             ('n-detail', 't1', ?2, 'DWG/sub/detail.dwg', 'Detail', '', 0, 0, ?3)",
            params![plan, detail, now],
        )
        .unwrap();
    env.conn
        .execute(
            "INSERT INTO relation_edges(edge_id, tree_id, source_id, target_id, relation_type, note, color, created_at) \
             VALUES('e1', 't1', 'n-plan', 'n-detail', 'يشرح', '', NULL, ?1)",
            params![now],
        )
        .unwrap();

    // Favorites.
    let fav = file_ops::toggle_favorite(&env.conn, "Epsilon", &env.log_root, std::slice::from_ref(&detail), Some(true)).unwrap();
    assert!(fav.favorited);
    assert_eq!(fav.count, 1);

    // Collections: files (folder scope), files (project scope), favorites, opened, added, changes.
    let folder_items = collections::list_collection_items(
        &env.conn,
        &env.log_root,
        "Epsilon",
        "files",
        Some("DWG"),
        Some("folder"),
        None,
        None,
    )
    .unwrap();
    let names: Vec<&str> = folder_items.iter().map(|i| i.name.as_str()).collect();
    assert!(names.contains(&"sub"));
    assert!(names.contains(&"plan.dwg"));
    assert!(names.contains(&"new-plan.dwg"));
    let sub = folder_items.iter().find(|i| i.name == "sub").unwrap();
    assert!(sub.is_dir);
    assert_eq!(sub.children_count, 1);

    let project_items = collections::list_collection_items(
        &env.conn,
        &env.log_root,
        "Epsilon",
        "files",
        None,
        Some("project"),
        None,
        None,
    )
    .unwrap();
    assert_eq!(project_items.len(), 4);

    let favs = collections::list_collection_items(&env.conn, &env.log_root, "Epsilon", "favorites", None, None, None, None).unwrap();
    assert_eq!(favs.len(), 1);
    assert_eq!(favs[0].path, detail);
    assert!(favs[0].favorite);

    let opened = collections::list_collection_items(&env.conn, &env.log_root, "Epsilon", "opened", None, None, None, None).unwrap();
    assert_eq!(opened.len(), 1);
    assert_eq!(opened[0].path, plan);

    let added = collections::list_collection_items(&env.conn, &env.log_root, "Epsilon", "added", None, None, None, None).unwrap();
    assert_eq!(added.len(), 1);
    assert_eq!(added[0].name, "new-plan.dwg");

    let changes = collections::list_collection_items(&env.conn, &env.log_root, "Epsilon", "changes", None, None, None, None).unwrap();
    assert!(!changes.is_empty());
    assert!(changes.iter().all(|c| c.kind == "activity" && c.activity_id.is_some()));

    // Preview details for plan.dwg
    let preview = collections::get_item_preview(&env.conn, &env.log_root, "Epsilon", &plan).unwrap();
    assert!(preview.exists);
    assert!(preview.inside_project);
    assert!(preview.is_cad);
    assert!(preview.printable);
    assert!(!preview.can_preview_image);
    assert_eq!(preview.open_count, 1);
    assert!(preview.last_opened.is_some());
    assert_eq!(preview.related_counts.total, 1);
    assert_eq!(preview.related_counts.outgoing, 1);
    assert_eq!(preview.related_files.len(), 1);
    assert_eq!(preview.related_files[0].path, detail);
    assert_eq!(preview.related_files[0].relation_type, "يشرح");
    assert_eq!(preview.linked_trees.len(), 1);
    assert_eq!(preview.linked_trees[0].tree_name, "Structural");
    assert!(!preview.activity_history.is_empty());
    assert!(preview.item.is_linked);
    assert!(preview.item.tags.is_empty());

    // Preview of a folder
    let folder_preview = collections::get_item_preview(&env.conn, &env.log_root, "Epsilon", &clean_str(&root.join("DWG"))).unwrap();
    assert!(folder_preview.item.is_dir);
    assert_eq!(folder_preview.folder_children, 3);

    // Project map
    let map = collections::get_project_map(&env.conn, &env.log_root, "Epsilon").unwrap();
    assert_eq!(map.total_files, 4);
    assert!(map.total_folders >= 2);
    let dwg_node = map.nodes.iter().find(|n| n.rel == "DWG").unwrap();
    assert_eq!(dwg_node.file_count, 3);
    assert_eq!(dwg_node.linked_count, 2, "both plan.dwg and detail.dwg appear in relation_nodes");
    let sub_node = map.nodes.iter().find(|n| n.rel == "DWG/sub").unwrap();
    assert_eq!(sub_node.file_count, 1);
    assert_eq!(sub_node.depth, 2);
    let root_node = map.nodes.iter().find(|n| n.rel.is_empty()).unwrap();
    assert_eq!(root_node.file_count, 4);

    // Overview + view state
    let overview = collections::get_explorer_overview(&env.conn, &env.log_root, "Epsilon").unwrap();
    assert_eq!(overview.indexed_files, 4);
    assert!(overview.scan_done);
    assert_eq!(overview.relation_tree_count, 1);
    assert!(overview.total_size > 0);

    let saved = file_ops::save_view_state(
        &env.conn,
        &ProjectViewStateInput {
            project: "Epsilon".into(),
            current_rel: Some("DWG".into()),
            sort_col: Some("size".into()),
            sort_desc: Some(true),
            ..Default::default()
        },
    )
    .unwrap();
    assert_eq!(saved.current_rel, "DWG");
    assert!(saved.sort_desc);
    let loaded = file_ops::load_view_state(&env.conn, "Epsilon").unwrap();
    assert_eq!(loaded.sort_col, "size");
    assert_eq!(loaded.mode, "folder", "unspecified fields keep their defaults");

    // Activity log delete: single + clear all.
    let ids: Vec<i64> = env
        .conn
        .prepare("SELECT id FROM activity_log WHERE project='Epsilon' ORDER BY id")
        .unwrap()
        .query_map([], |r| r.get(0))
        .unwrap()
        .flatten()
        .collect();
    let total_before = ids.len() as i64;
    assert!(total_before >= 3);
    let removed_one = file_ops::delete_activity_log(&env.conn, "Epsilon", Some(&ids[..1]), false).unwrap();
    assert_eq!(removed_one, 1);
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM activity_log WHERE project='Epsilon'", &[]), total_before - 1);
    let cleared = file_ops::delete_activity_log(&env.conn, "Epsilon", None, true).unwrap();
    assert_eq!(cleared as i64, total_before - 1);
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM activity_log WHERE project='Epsilon'", &[]), 0);
}

// ---------------------------------------------------------------------------
// 6. File operations: create folder / add external / copy + move
// ---------------------------------------------------------------------------

#[test]
fn create_folder_add_external_and_copy_move() {
    let env = setup();
    let root = make_project(&env, "Zeta");
    let staging = env._dir.path().join("staging");
    fs::create_dir_all(&staging).unwrap();
    fs::write(staging.join("external.pdf"), b"ext-pdf").unwrap();
    fs::write(staging.join("external2.pdf"), b"ext-pdf-2").unwrap();

    // Create folder inside project.
    let made = file_ops::create_folder(&env.conn, "Zeta", &env.log_root, "", "Docs").unwrap();
    assert_eq!(made.completed, 1);
    assert!(root.join("Docs").is_dir());
    // Duplicate name fails.
    assert!(file_ops::create_folder(&env.conn, "Zeta", &env.log_root, "", "Docs").is_err());
    // Invalid containment target fails.
    assert!(file_ops::create_folder(&env.conn, "Zeta", &env.log_root, "..", "Hack").is_err());

    // Add external files (outside project -> copied in).
    let ext1 = staging.join("external.pdf").to_string_lossy().to_string();
    let ext2 = staging.join("external2.pdf").to_string_lossy().to_string();
    let added = file_ops::add_external_files(&env.conn, "Zeta", &env.log_root, "Docs", &[ext1.clone(), ext2.clone()]).unwrap();
    assert_eq!(added.completed, 2);
    assert!(root.join("Docs/external.pdf").is_file());
    assert!(staging.join("external.pdf").is_file(), "external source stays in place");
    // Adding again creates a unique name instead of overwriting.
    let again = file_ops::add_external_files(&env.conn, "Zeta", &env.log_root, "Docs", std::slice::from_ref(&ext1)).unwrap();
    assert_eq!(again.completed, 1);
    assert!(root.join("Docs/external_1.pdf").is_file());

    scan_project(&env.conn, "Zeta", &root, &policy(), None).unwrap();

    // Copy external.pdf to root (copy, origin stays).
    let src = clean_str(&root.join("Docs/external.pdf"));
    let copied = file_ops::copy_or_move_items(&env.conn, &env.app_data_dir, "Zeta", &env.log_root, std::slice::from_ref(&src), "", false).unwrap();
    assert_eq!(copied.completed, 1);
    assert!(root.join("external.pdf").is_file());
    assert!(root.join("Docs/external.pdf").is_file());

    // Move external2.pdf from Docs to root (cut) -> DB refs follow the file.
    tags::apply_tags_to_paths(&env.conn, "Zeta", &env.log_root, &[clean_str(&root.join("Docs/external2.pdf"))], &["MEP".into()]).unwrap();
    let src2 = clean_str(&root.join("Docs/external2.pdf"));
    let moved = file_ops::copy_or_move_items(&env.conn, &env.app_data_dir, "Zeta", &env.log_root, std::slice::from_ref(&src2), "", true).unwrap();
    assert_eq!(moved.completed, 1);
    assert!(!root.join("Docs/external2.pdf").exists());
    let new2 = clean_str(&root.join("external2.pdf"));
    assert!(Path::new(&new2).is_file());
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM files WHERE path=?1 AND rel='external2.pdf'", &[&new2]), 1);
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM tags WHERE path=?1 AND tag='MEP'", &[&new2]), 1);
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM tags WHERE path=?1", &[&src2]), 0);
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM activity_log WHERE project='Zeta' AND action='نقل ملف'", &[]), 1);
    assert_eq!(count(&env.conn, "SELECT COUNT(*) FROM activity_log WHERE project='Zeta' AND action='نسخ ملف'", &[]), 4);

    // Moving a folder into itself is rejected.
    fs::create_dir_all(root.join("Docs/Inner")).unwrap();
    let docs = clean_str(&root.join("Docs"));
    let bad = file_ops::copy_or_move_items(&env.conn, &env.app_data_dir, "Zeta", &env.log_root, &[docs], "Docs/Inner", true).unwrap();
    assert_eq!(bad.completed, 0);
    assert_eq!(bad.failed.len(), 1);
}

// ---------------------------------------------------------------------------
// 7. Debounced watcher emits one coalesced batch and skips hidden paths
// ---------------------------------------------------------------------------

#[test]
fn watcher_debounces_and_skips_hidden_paths() {
    let env = setup();
    let root = make_project(&env, "Eta");
    let (tx, rx) = mpsc::channel::<WatchBatch>();
    let watcher = ProjectWatcher::start("Eta", &root, &policy(), move |batch| {
        let _ = tx.send(batch);
    })
    .unwrap();

    // Short pause so the OS watch is definitely armed before writing.
    std::thread::sleep(Duration::from_millis(120));

    let target = root.join("watched.txt");
    fs::write(&target, b"one").unwrap();
    fs::write(&target, b"one-two").unwrap();

    let mut got_target = false;
    let deadline = std::time::Instant::now() + Duration::from_secs(6);
    while std::time::Instant::now() < deadline {
        match rx.recv_timeout(Duration::from_millis(200)) {
            Ok(batch) => {
                assert_eq!(batch.project, "Eta");
                assert!(batch.paths.iter().all(|p| !p.contains(".hidden")));
                if batch.paths.iter().any(|p| p.to_lowercase().ends_with("watched.txt")) {
                    got_target = true;
                    break;
                }
            }
            Err(mpsc::RecvTimeoutError::Timeout) => continue,
            Err(_) => break,
        }
    }
    assert!(got_target, "watcher must deliver a debounced batch for watched.txt");

    // Hidden folder events must never be delivered.
    fs::create_dir_all(root.join(".hidden")).unwrap();
    fs::write(root.join(".hidden/inner.txt"), b"secret").unwrap();
    let hidden_deadline = std::time::Instant::now() + Duration::from_millis(700);
    while std::time::Instant::now() < hidden_deadline {
        match rx.recv_timeout(Duration::from_millis(100)) {
            Ok(batch) => {
                for p in &batch.paths {
                    assert!(!p.contains(".hidden"), "hidden path leaked into batch: {p}");
                }
            }
            Err(mpsc::RecvTimeoutError::Timeout) => continue,
            Err(_) => break,
        }
    }

    drop(watcher);
}
