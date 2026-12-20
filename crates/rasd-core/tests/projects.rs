//! Phase-2 core integration tests: projects, covers, hibernation, deep delete,
//! LOG path change + rebase, workspace tools, bookmarks, workspace data and backups.

use rasd_core::bookmarks::{
    self, create_bookmark, delete_bookmark, delete_scope_bookmarks, ensure_default_bookmarks,
    list_all_bookmarks, list_bookmarks, list_scope_bookmarks, reorder_bookmarks, update_bookmark,
};
use rasd_core::config::{read_config_string, update_config};
use rasd_core::db;
use rasd_core::projects::{
    add_project_specialty, change_log_path, clear_all_relations, clear_project_cover,
    create_project, delete_projects, empty_project_trash, export_project_backup,
    get_project_summary, get_project_workspace_data, hibernate_project, list_project_images,
    list_projects_summary, rebase_project_index, remove_project_specialty, set_project_cover,
    toggle_project_favorite,
};
use rasd_core::workspace_tools::{
    create_workspace_tool, delete_workspace_tool, import_workspace_tools, list_merged_workspace_tools,
    list_workspace_tools, update_workspace_tool, GLOBAL_SCOPE,
};
use serde_json::Value;
use std::fs;
use std::path::{Path, PathBuf};
use tempfile::TempDir;

/// Minimal PNG header + padding so the file is recognized as an image.
fn tiny_png() -> Vec<u8> {
    let mut bytes = vec![0x89, b'P', b'N', b'G', 0x0D, 0x0A, 0x1A, 0x0A];
    bytes.extend_from_slice(&[0u8; 32]);
    bytes
}

struct Env {
    _dir: TempDir,
    base: PathBuf,
    log_root: PathBuf,
    covers_dir: PathBuf,
    app_data_dir: PathBuf,
    config_file: PathBuf,
    conn: rusqlite::Connection,
}

fn setup() -> Env {
    let dir = TempDir::new().unwrap();
    let base = dir.path().to_path_buf();
    let log_root = base.join("Log");
    let app_data_dir = base.join(".rasd_data");
    let covers_dir = app_data_dir.join(".project_covers");
    let config_file = app_data_dir.join("config.json");
    fs::create_dir_all(&log_root).unwrap();
    fs::create_dir_all(&app_data_dir).unwrap();
    let conn = db::init(&app_data_dir.join(".office_index.db")).unwrap();
    Env {
        _dir: dir,
        base,
        log_root,
        covers_dir,
        app_data_dir,
        config_file,
        conn,
    }
}

fn make_project(env: &Env, name: &str) -> PathBuf {
    let dir = env.log_root.join(name);
    fs::create_dir_all(dir.join("DWG")).unwrap();
    fs::create_dir_all(dir.join("PDF")).unwrap();
    fs::write(dir.join("DWG/plan.dwg"), b"dwg-bytes").unwrap();
    fs::write(dir.join("PDF/report.pdf"), b"pdf-bytes").unwrap();
    dir
}

fn insert_file(conn: &rusqlite::Connection, project: &str, path: &str, ext: &str) {
    conn.execute(
        "INSERT INTO files(path,project,rel,name,ext,size,mtime,indexed) VALUES(?1,?2,?3,?4,?5,10,100.0,'x')",
        rusqlite::params![path, project, path, Path::new(path).file_name().unwrap().to_string_lossy(), ext],
    )
    .unwrap();
}

fn count(conn: &rusqlite::Connection, sql: &str, project: &str) -> i64 {
    conn.query_row(sql, rusqlite::params![project], |r| r.get(0)).unwrap()
}

// ---------------------------------------------------------------------------
// Projects
// ---------------------------------------------------------------------------

#[test]
fn project_create_summary_favorite_tags_and_fallback_cover() {
    let env = setup();
    let cached = make_project(&env, "Cached_Tower");
    insert_file(&env.conn, "Cached_Tower", &format!("{}\\DWG\\plan.dwg", cached.display()), ".dwg");
    env.conn
        .execute(
            "INSERT OR IGNORE INTO tags(path,tag) VALUES(?1,'إنشائي'),(?1,'معتمد')",
            rusqlite::params![format!("{}\\DWG\\plan.dwg", cached.display())],
        )
        .unwrap();
    env.conn
        .execute(
            "INSERT INTO folder_tags(project,path,tag,created) VALUES('Cached_Tower','DWG','إنشائي','2026-01-01 10:00')",
            [],
        )
        .unwrap();
    env.conn
        .execute(
            "INSERT INTO project_visits(project,last_visit) VALUES('Cached_Tower','2026-02-02 12:30')",
            [],
        )
        .unwrap();
    env.conn
        .execute(
            "INSERT INTO favorites(project,path,kind,created) VALUES('Cached_Tower','Cached_Tower','project','2026-01-01 10:00')",
            [],
        )
        .unwrap();

    // Live-scanned project with an image fallback cover.
    let live = make_project(&env, "Live_Villa");
    fs::create_dir_all(live.join("DWG/renders")).unwrap();
    fs::write(live.join("DWG/renders/hero.png"), tiny_png()).unwrap();
    fs::write(live.join("notes.txt"), b"text").unwrap();

    let created = create_project(&env.conn, &env.log_root, &env.covers_dir, "New_Project").unwrap();
    assert_eq!(created.project, "New_Project");
    assert!(env.log_root.join("New_Project").is_dir());
    assert_eq!(created.file_count, 0);
    // Duplicate creation fails.
    assert!(create_project(&env.conn, &env.log_root, &env.covers_dir, "New_Project").is_err());
    // Path separators / hidden names rejected.
    assert!(create_project(&env.conn, &env.log_root, &env.covers_dir, "../escape").is_err());
    assert!(create_project(&env.conn, &env.log_root, &env.covers_dir, ".hidden").is_err());

    assert!(toggle_project_favorite(&env.conn, "New_Project", None).unwrap());
    assert!(!toggle_project_favorite(&env.conn, "New_Project", None).unwrap());

    let listed = list_projects_summary(&env.conn, &env.log_root, &env.covers_dir).unwrap();
    let names: Vec<&str> = listed.projects.iter().map(|p| p.project.as_str()).collect();
    assert_eq!(names, vec!["Cached_Tower", "Live_Villa", "New_Project"]);
    assert_eq!(listed.log_root, env.log_root.to_string_lossy());
    assert_eq!(listed.covers_dir, env.covers_dir.to_string_lossy());

    let cached_summary = listed.projects.iter().find(|p| p.project == "Cached_Tower").unwrap();
    assert_eq!(cached_summary.file_count, 1);
    assert_eq!(cached_summary.subfolder_count, 2);
    assert!(cached_summary.favorite);
    assert_eq!(cached_summary.last_visit.as_deref(), Some("2026-02-02 12:30"));
    assert_eq!(cached_summary.top_tags.len(), 2);
    assert_eq!(cached_summary.top_tags[0], "إنشائي");
    assert_eq!(cached_summary.cover_kind, "none");
    assert!(cached_summary.cover_path.is_none());

    let live_summary = listed.projects.iter().find(|p| p.project == "Live_Villa").unwrap();
    assert_eq!(live_summary.file_count, 4, "two fixture files + hero.png + notes.txt");
    assert_eq!(live_summary.subfolder_count, 2);
    assert_eq!(live_summary.cover_kind, "fallback");
    assert!(live_summary
        .cover_path
        .as_deref()
        .unwrap()
        .ends_with("hero.png"));
    assert!(!live_summary.favorite);

    let single = get_project_summary(&env.conn, &env.log_root, &env.covers_dir, "Cached_Tower").unwrap();
    assert_eq!(single.file_count, 1);
    assert!(get_project_summary(&env.conn, &env.log_root, &env.covers_dir, "Missing").is_err());

    // Explicit favorite set.
    assert!(toggle_project_favorite(&env.conn, "Live_Villa", Some(true)).unwrap());
    let fav_count = list_projects_summary(&env.conn, &env.log_root, &env.covers_dir)
        .unwrap()
        .favorite_count;
    assert_eq!(fav_count, 2);
}

#[test]
fn custom_cover_is_isolated_in_app_data_and_never_touches_source() {
    let env = setup();
    let project_dir = make_project(&env, "Cover_Proj");
    let src_a = project_dir.join("DWG/a.png");
    let src_b = project_dir.join("DWG/b.jpg");
    let bytes_a = tiny_png();
    let mut bytes_b = tiny_png();
    bytes_b.push(0xAA);
    fs::write(&src_a, &bytes_a).unwrap();
    fs::write(&src_b, &bytes_b).unwrap();

    let saved_a = set_project_cover(&env.conn, &env.log_root, &env.covers_dir, "Cover_Proj", &src_a).unwrap();
    let copied_a = PathBuf::from(&saved_a.cover_path);
    assert!(copied_a.starts_with(&env.covers_dir), "cover copy must live in APP_DATA_DIR/.project_covers");
    assert!(copied_a.is_file());
    assert_eq!(fs::read(&copied_a).unwrap(), bytes_a);
    assert_eq!(fs::read(&src_a).unwrap(), bytes_a, "source image must stay untouched");
    assert_eq!(saved_a.cover_file, copied_a.file_name().unwrap().to_string_lossy());
    // Never written inside LOG root.
    assert!(!project_dir.join(&saved_a.cover_file).exists());

    let summary = get_project_summary(&env.conn, &env.log_root, &env.covers_dir, "Cover_Proj").unwrap();
    assert_eq!(summary.cover_kind, "custom");
    assert_eq!(summary.cover_file.as_deref(), Some(saved_a.cover_file.as_str()));
    assert_eq!(summary.cover_path.as_deref(), Some(saved_a.cover_path.as_str()));

    // Setting a new cover removes the old copy but leaves the new + both sources.
    let saved_b = set_project_cover(&env.conn, &env.log_root, &env.covers_dir, "Cover_Proj", &src_b).unwrap();
    assert_ne!(saved_a.cover_path, saved_b.cover_path);
    assert!(!copied_a.exists(), "previous cover copy must be deleted");
    assert!(Path::new(&saved_b.cover_path).is_file());
    assert!(src_a.is_file() && src_b.is_file());

    // Non-image files are rejected.
    let txt = project_dir.join("notes.txt");
    fs::write(&txt, b"hello").unwrap();
    assert!(set_project_cover(&env.conn, &env.log_root, &env.covers_dir, "Cover_Proj", &txt).is_err());

    // Clearing removes the copy + DB row, and falls back to the first project image.
    assert!(clear_project_cover(&env.conn, &env.covers_dir, "Cover_Proj").unwrap());
    assert!(!Path::new(&saved_b.cover_path).exists());
    assert!(src_a.is_file() && src_b.is_file());
    let after = get_project_summary(&env.conn, &env.log_root, &env.covers_dir, "Cover_Proj").unwrap();
    assert_eq!(after.cover_kind, "fallback");
    assert!(!clear_project_cover(&env.conn, &env.covers_dir, "Cover_Proj").unwrap());

    let images = list_project_images(&env.log_root, "Cover_Proj", 10).unwrap();
    assert_eq!(images.len(), 2);
}

#[test]
fn hibernation_renames_to_dot_name_and_hides_project() {
    let env = setup();
    make_project(&env, "Sleepy");
    make_project(&env, "Awake");

    let res = hibernate_project(&env.conn, &env.log_root, "Sleepy").unwrap();
    assert_eq!(res.hidden_name, ".Sleepy");
    assert!(!env.log_root.join("Sleepy").exists());
    assert!(env.log_root.join(".Sleepy").is_dir());
    assert!(env.log_root.join(".Sleepy/DWG/plan.dwg").is_file());

    let listed = list_projects_summary(&env.conn, &env.log_root, &env.covers_dir).unwrap();
    let names: Vec<&str> = listed.projects.iter().map(|p| p.project.as_str()).collect();
    assert_eq!(names, vec!["Awake"]);
    assert!(hibernate_project(&env.conn, &env.log_root, "Sleepy").is_err());
    // Restoring is a simple rename back.
    fs::rename(env.log_root.join(".Sleepy"), env.log_root.join("Sleepy")).unwrap();
    let restored = list_projects_summary(&env.conn, &env.log_root, &env.covers_dir).unwrap();
    assert!(restored.projects.iter().any(|p| p.project == "Sleepy"));
}

#[test]
fn deep_delete_uses_trash_and_cleans_every_project_table() {
    let env = setup();
    let p1 = make_project(&env, "Doomed");
    make_project(&env, "Survivor");

    // Seed one row in every project-scoped table for "Doomed" and some rows for "Survivor".
    for project in ["Doomed", "Survivor"] {
        let dir = env.log_root.join(project);
        let f = format!("{}\\DWG\\plan.dwg", dir.display());
        insert_file(&env.conn, project, &f, ".dwg");
        env.conn.execute("INSERT INTO tags(path,tag) VALUES(?1,'tag')", rusqlite::params![f]).unwrap();
        env.conn.execute("INSERT INTO file_tag_catalog(project,tag,created) VALUES(?1,'tag','2026')", rusqlite::params![project]).unwrap();
        env.conn.execute("INSERT INTO folder_tags(project,path,tag,created) VALUES(?1,'DWG','tag','2026')", rusqlite::params![project]).unwrap();
        env.conn.execute("INSERT INTO folder_specialty_catalog(project,tag,created) VALUES(?1,'إنشائي','2026')", rusqlite::params![project]).unwrap();
        env.conn.execute("INSERT INTO search_history(project,query,mode,searched_at) VALUES(?1,'q','name','2026')", rusqlite::params![project]).unwrap();
        env.conn.execute("INSERT INTO saved_searches(project,query,mode,created) VALUES(?1,'q','name','2026')", rusqlite::params![project]).unwrap();
        env.conn.execute("INSERT INTO project_search_state(project,query,mode,file_type) VALUES(?1,'q','name','')", rusqlite::params![project]).unwrap();
        env.conn.execute("INSERT INTO favorites(project,path,kind,created) VALUES(?1,'x','file','2026')", rusqlite::params![project]).unwrap();
        env.conn.execute("INSERT INTO project_view_state(project,current_rel) VALUES(?1,'')", rusqlite::params![project]).unwrap();
        env.conn.execute("INSERT INTO file_changes(project,path,kind,changed_at) VALUES(?1,'x','add','2026')", rusqlite::params![project]).unwrap();
        env.conn.execute("INSERT INTO project_visits(project,last_visit) VALUES(?1,'2026')", rusqlite::params![project]).unwrap();
        env.conn.execute("INSERT INTO file_open_history(project,path,opened_at) VALUES(?1,'x','2026')", rusqlite::params![project]).unwrap();
        env.conn.execute("INSERT INTO project_scan_state(project,initial_scan_done) VALUES(?1,1)", rusqlite::params![project]).unwrap();
        env.conn.execute("INSERT INTO activity_log(project,action,details,occurred_at) VALUES(?1,'a','d','2026')", rusqlite::params![project]).unwrap();
        env.conn.execute("INSERT INTO workspace_tools(project,title,kind,path) VALUES(?1,'t','folder','C:/')", rusqlite::params![project]).unwrap();
        env.conn.execute("INSERT INTO recycle_bin(project,original_path,bin_path,deleted_at) VALUES(?1,'o','b','2026')", rusqlite::params![project]).unwrap();
        env.conn.execute("INSERT INTO file_links(project,path1,path2) VALUES(?1,?2,?3)", rusqlite::params![project, format!("{project}/a"), format!("{project}/b")]).unwrap();
        env.conn.execute("INSERT INTO relation_trees(tree_id,project,name,created_at,updated_at) VALUES(?1,?2,'tree','2026','2026')", rusqlite::params![format!("tree_{project}"), project]).unwrap();
        env.conn.execute("INSERT INTO relation_nodes(node_id,tree_id,file_path,created_at) VALUES(?1,?2,'f','2026')", rusqlite::params![format!("node_{project}"), format!("tree_{project}")]).unwrap();
        env.conn.execute("INSERT INTO relation_edges(edge_id,tree_id,source_id,target_id,created_at) VALUES(?1,?2,'s','t','2026')", rusqlite::params![format!("edge_{project}"), format!("tree_{project}")]).unwrap();
    }
    // Cover for Doomed (copy in .project_covers).
    let png = p1.join("DWG/cover.png");
    fs::write(&png, tiny_png()).unwrap();
    let cover = set_project_cover(&env.conn, &env.log_root, &env.covers_dir, "Doomed", &png).unwrap();
    assert!(Path::new(&cover.cover_path).is_file());

    let mut trashed: Vec<PathBuf> = Vec::new();
    let res = delete_projects(
        &env.conn,
        &env.log_root,
        &env.covers_dir,
        &["Doomed".to_string(), "".to_string(), "Survivor".to_string()],
        |path| {
            trashed.push(path.to_path_buf());
            fs::remove_dir_all(path).map_err(rasd_core::CoreError::Io)
        },
    );
    // Empty project name fails validation and does not block the others.
    let res = match res {
        Ok(r) => r,
        Err(e) => panic!("delete failed: {e}"),
    };
    assert_eq!(res.deleted, vec!["Doomed".to_string(), "Survivor".to_string()]);
    assert_eq!(res.failed.len(), 1);
    assert!(!env.log_root.join("Doomed").exists());
    assert!(!env.log_root.join("Survivor").exists());
    assert!(trashed.contains(&env.log_root.join("Doomed")));
    assert!(!Path::new(&cover.cover_path).exists(), "cover copy removed on delete");

    for table in [
        "files", "file_tag_catalog", "folder_tags", "folder_specialty_catalog", "search_history",
        "saved_searches", "project_search_state", "favorites", "project_view_state", "file_changes",
        "project_visits", "file_open_history", "project_scan_state", "workspace_tools", "recycle_bin",
        "project_covers", "file_links", "relation_trees",
    ] {
        let n = count(&env.conn, &format!("SELECT COUNT(*) FROM {} WHERE project=?1", table), "Doomed");
        assert_eq!(n, 0, "table {table} still has rows for deleted project");
    }
    let nodes = count(&env.conn, "SELECT COUNT(*) FROM relation_nodes WHERE tree_id=?1", "tree_Doomed");
    let edges = count(&env.conn, "SELECT COUNT(*) FROM relation_edges WHERE tree_id=?1", "tree_Doomed");
    let tags = count(&env.conn, "SELECT COUNT(*) FROM tags WHERE path LIKE ?1", "%Doomed%");
    assert_eq!(nodes + edges + tags, 0);

    // Audit entry remains for the deletion.
    let audit = count(&env.conn, "SELECT COUNT(*) FROM activity_log WHERE project=?1 AND action='delete_project'", "Doomed");
    assert_eq!(audit, 1);

    // A failed trash move keeps the project and its DB rows untouched.
    make_project(&env, "Locked");
    let res = delete_projects(
        &env.conn,
        &env.log_root,
        &env.covers_dir,
        &["Locked".to_string()],
        |_| Err(rasd_core::CoreError::Other("trash unavailable".into())),
    )
    .unwrap();
    assert!(res.deleted.is_empty());
    assert_eq!(res.failed.len(), 1);
    assert!(env.log_root.join("Locked").is_dir());
}

#[test]
fn change_log_path_updates_config_and_rebases_index() {
    let mut env = setup();
    let default_root = env.log_root.clone();

    // Project A moved to the new LOG root; Project B left behind.
    let old_a = env.log_root.join("Alpha");
    fs::create_dir_all(old_a.join("sub")).unwrap();
    let old_a_file = old_a.join("sub/a.dwg");
    fs::write(&old_a_file, b"x").unwrap();
    let old_b_file = env.log_root.join("Beta/b.dwg");
    fs::create_dir_all(old_b_file.parent().unwrap()).unwrap();
    fs::write(&old_b_file, b"y").unwrap();

    insert_file(&env.conn, "Alpha", &old_a_file.to_string_lossy(), ".dwg");
    insert_file(&env.conn, "Beta", &old_b_file.to_string_lossy(), ".dwg");
    env.conn.execute("INSERT INTO tags(path,tag) VALUES(?1,'معتمد')", rusqlite::params![old_a_file.to_string_lossy()]).unwrap();
    env.conn.execute("INSERT INTO favorites(project,path,kind,created) VALUES('Alpha',?1,'file','2026')", rusqlite::params![old_a_file.to_string_lossy()]).unwrap();
    let other = old_a.join("sub/b.dwg");
    fs::write(&other, b"z").unwrap();
    insert_file(&env.conn, "Alpha", &other.to_string_lossy(), ".dwg");
    env.conn.execute("INSERT INTO file_links(project,path1,path2) VALUES('Alpha',?1,?2)", rusqlite::params![old_a_file.to_string_lossy(), other.to_string_lossy()]).unwrap();
    env.conn.execute("INSERT INTO file_open_history(project,path,opened_at) VALUES('Alpha',?1,'2026-01-01 10:00')", rusqlite::params![old_a_file.to_string_lossy()]).unwrap();
    env.conn.execute("INSERT INTO recycle_bin(project,original_path,bin_path,deleted_at) VALUES('Alpha',?1,'bin','2026')", rusqlite::params![old_a_file.to_string_lossy()]).unwrap();
    env.conn.execute("INSERT INTO activity_log(project,action,details,path,occurred_at) VALUES('Alpha','a','d',?1,'2026')", rusqlite::params![old_a_file.to_string_lossy()]).unwrap();
    // A row for a file that does not exist under the new root must NOT be rewritten.
    let ghost = old_a.join("sub/ghost.dwg");
    insert_file(&env.conn, "Alpha", &ghost.to_string_lossy(), ".dwg");
    env.conn.execute("INSERT INTO tags(path,tag) VALUES(?1,'شبح')", rusqlite::params![ghost.to_string_lossy()]).unwrap();

    // Config keeps unknown keys.
    update_config(&env.config_file, |map| {
        map.insert("unknown_key".into(), Value::String("keep".into()));
    })
    .unwrap();

    let new_root = env.base.join("NewLog");
    // Move Alpha to the new root on disk.
    fs::create_dir_all(&new_root).unwrap();
    fs::rename(old_a, new_root.join("Alpha")).unwrap();

    let result = change_log_path(
        &env.conn,
        &env.config_file,
        &env.log_root,
        &new_root.to_string_lossy(),
        &default_root,
    )
    .unwrap();
    let norm_new = rasd_core::config::normalize_path(&new_root).to_string_lossy().to_string();
    assert!(result.custom);
    assert_eq!(result.log_root, norm_new);
    assert_eq!(
        read_config_string(&env.config_file, "custom_log_path").as_deref(),
        Some(norm_new.as_str())
    );
    assert_eq!(read_config_string(&env.config_file, "unknown_key").as_deref(), Some("keep"));
    assert_eq!(result.report.rebased_projects, 1);
    assert_eq!(result.report.skipped_missing_projects, vec!["Beta".to_string()]);
    assert!(result.report.updated_files >= 2, "a.dwg and b.dwg both moved: {:?}", result.report);
    assert_eq!(result.report.updated_tags, 1);
    assert_eq!(result.report.updated_favorites, 1);
    assert_eq!(result.report.updated_links, 2);
    assert_eq!(result.report.updated_history, 3);

    let new_a_file = rasd_core::config::normalize_path(&new_root.join("Alpha").join("sub").join("a.dwg"))
        .to_string_lossy()
        .to_string();
    let new_other = rasd_core::config::normalize_path(&new_root.join("Alpha").join("sub").join("b.dwg"))
        .to_string_lossy()
        .to_string();
    let stored_paths: Vec<String> = env
        .conn
        .prepare("SELECT path FROM files WHERE project='Alpha' ORDER BY path")
        .unwrap()
        .query_map([], |r| r.get(0))
        .unwrap()
        .flatten()
        .collect();
    assert!(stored_paths.contains(&new_a_file));
    assert!(stored_paths.contains(&new_other));
    assert!(stored_paths.contains(&ghost.to_string_lossy().to_string()), "missing file row stays put");
    let tag_path: String = env
        .conn
        .query_row("SELECT path FROM tags WHERE tag='معتمد'", [], |r| r.get(0))
        .unwrap();
    assert_eq!(tag_path, new_a_file);
    let fav_path: String = env
        .conn
        .query_row("SELECT path FROM favorites WHERE kind='file'", [], |r| r.get(0))
        .unwrap();
    assert_eq!(fav_path, new_a_file);
    let (l1, l2): (String, String) = env
        .conn
        .query_row("SELECT path1, path2 FROM file_links LIMIT 1", [], |r| Ok((r.get(0)?, r.get(1)?)))
        .unwrap();
    assert_eq!(l1, new_a_file);
    assert_eq!(l2, new_other);
    let hist: String = env.conn.query_row("SELECT path FROM file_open_history", [], |r| r.get(0)).unwrap();
    assert_eq!(hist, new_a_file);
    let rb: String = env.conn.query_row("SELECT original_path FROM recycle_bin", [], |r| r.get(0)).unwrap();
    assert_eq!(rb, new_a_file);
    // Beta's file row was left untouched (missing from new root).
    let beta_path: String = env.conn.query_row("SELECT path FROM files WHERE project='Beta'", [], |r| r.get(0)).unwrap();
    assert_eq!(beta_path, old_b_file.to_string_lossy());

    // Rebase report when nothing moved.
    let again = rebase_project_index(&env.conn, &new_root, &new_root).unwrap();
    assert_eq!(again.rebased_projects, 0);
    assert_eq!(again.updated_files, 0);

    // Switching back to the default root removes `custom_log_path` and keeps other keys.
    env.log_root = new_root.clone();
    let back = change_log_path(
        &env.conn,
        &env.config_file,
        &env.log_root,
        "",
        &default_root,
    )
    .unwrap();
    assert!(!back.custom);
    assert_eq!(
        back.log_root,
        rasd_core::config::normalize_path(&default_root).to_string_lossy()
    );
    assert_eq!(read_config_string(&env.config_file, "custom_log_path"), None);
    assert_eq!(read_config_string(&env.config_file, "unknown_key").as_deref(), Some("keep"));
}

// ---------------------------------------------------------------------------
// Workspace tools
// ---------------------------------------------------------------------------

#[test]
fn workspace_tools_crud_scoping_and_import() {
    let env = setup();
    let g = create_workspace_tool(&env.conn, GLOBAL_SCOPE, "Shared Folder", "folder", "C:/Shared").unwrap();
    assert_eq!(g.project, GLOBAL_SCOPE);
    assert_eq!(g.kind, "folder");
    assert!(create_workspace_tool(&env.conn, GLOBAL_SCOPE, "Bad", "nope", "C:/x").is_err());
    assert!(create_workspace_tool(&env.conn, GLOBAL_SCOPE, "  ", "url", "https://x").is_err());
    assert!(create_workspace_tool(&env.conn, GLOBAL_SCOPE, "NoPath", "url", "  ").is_err());

    let a = create_workspace_tool(&env.conn, "", "Proj A Tool", "url", "https://example.com").unwrap();
    assert_eq!(a.project, GLOBAL_SCOPE, "empty scope normalizes to global");
    let b = create_workspace_tool(&env.conn, "ProjectA", "CAD Folder", "folder", "F:/CAD").unwrap();
    let _c = create_workspace_tool(&env.conn, "ProjectB", "Other", "app", "acad.exe").unwrap();

    assert_eq!(list_workspace_tools(&env.conn, GLOBAL_SCOPE).unwrap().len(), 2);
    assert_eq!(list_workspace_tools(&env.conn, "ProjectA").unwrap().len(), 1);
    // Merged list: global + project scope only (never another project's tools).
    let merged_a = list_merged_workspace_tools(&env.conn, "ProjectA").unwrap();
    let titles: Vec<&str> = merged_a.iter().map(|t| t.title.as_str()).collect();
    assert_eq!(titles, vec!["Shared Folder", "Proj A Tool", "CAD Folder"]);
    let merged_global = list_merged_workspace_tools(&env.conn, GLOBAL_SCOPE).unwrap();
    assert_eq!(merged_global.len(), 2);

    let updated = update_workspace_tool(&env.conn, b.id, "CAD Folder (new)", "folder", "F:/CAD2").unwrap();
    assert_eq!(updated.title, "CAD Folder (new)");
    assert_eq!(updated.path, "F:/CAD2");
    assert!(update_workspace_tool(&env.conn, 99_999, "x", "url", "y").is_err());

    // Import ProjectA tools into ProjectB (skips duplicates).
    assert_eq!(import_workspace_tools(&env.conn, "ProjectA", "ProjectB").unwrap(), 1);
    assert_eq!(import_workspace_tools(&env.conn, "ProjectA", "ProjectB").unwrap(), 0);
    assert!(import_workspace_tools(&env.conn, "ProjectA", "ProjectA").is_err());
    let tools_b = list_workspace_tools(&env.conn, "ProjectB").unwrap();
    assert_eq!(tools_b.len(), 2);
    assert!(tools_b.iter().any(|t| t.title == "CAD Folder (new)"));

    assert!(delete_workspace_tool(&env.conn, a.id).unwrap());
    assert!(!delete_workspace_tool(&env.conn, a.id).unwrap());
    assert_eq!(list_workspace_tools(&env.conn, GLOBAL_SCOPE).unwrap().len(), 1);
}

// ---------------------------------------------------------------------------
// Bookmarks
// ---------------------------------------------------------------------------

#[test]
fn bookmarks_defaults_crud_reorder_and_scope_isolation() {
    let env = setup();
    assert!(ensure_default_bookmarks(&env.conn).unwrap());
    assert!(!ensure_default_bookmarks(&env.conn).unwrap(), "second seed is a no-op");
    let all = list_all_bookmarks(&env.conn).unwrap();
    assert_eq!(all.len(), 5);
    let titles: Vec<&str> = all.iter().map(|b| b.title.as_str()).collect();
    assert_eq!(
        titles,
        vec!["Google Calendar", "Google Keep", "AutoCAD", "Gemini", "WhatsApp Web"]
    );
    assert!(all.iter().all(|b| b.scope == GLOBAL_SCOPE));
    assert!(all.iter().any(|b| b.kind == "app" && b.target == "acad.exe"));

    let cal = create_bookmark(&env.conn, "Alpha Site", "url", "https://alpha.example", None, None, Some("Alpha")).unwrap();
    assert_eq!(cal.scope, "Alpha");
    assert_eq!(cal.kind, "url");
    let beta = create_bookmark(&env.conn, "Beta Folder", "folder", "F:/Beta", Some("folder_open"), Some("warning"), Some("Beta")).unwrap();
    assert_eq!(beta.scope, "Beta");
    assert!(create_bookmark(&env.conn, "", "url", "https://x", None, None, None).is_err());
    assert!(create_bookmark(&env.conn, "x", "bogus", "https://x", None, None, None).is_err());
    assert!(create_bookmark(&env.conn, "x", "url", "  ", None, None, None).is_err());

    // Global scope sees only globals; each project sees globals + its own only.
    assert_eq!(list_bookmarks(&env.conn, GLOBAL_SCOPE).unwrap().len(), 5);
    let alpha_list = list_bookmarks(&env.conn, "Alpha").unwrap();
    assert_eq!(alpha_list.len(), 6);
    assert!(alpha_list.iter().any(|b| b.title == "Alpha Site"));
    assert!(!alpha_list.iter().any(|b| b.title == "Beta Folder"));
    let alpha_only = list_scope_bookmarks(&env.conn, "Alpha").unwrap();
    assert_eq!(alpha_only.len(), 1);
    assert_eq!(alpha_only[0].title, "Alpha Site");
    let beta_list = list_bookmarks(&env.conn, "Beta").unwrap();
    assert_eq!(beta_list.len(), 6);
    assert!(beta_list.iter().any(|b| b.title == "Beta Folder"));
    // Unknown project sees globals only.
    assert_eq!(list_bookmarks(&env.conn, "Gamma").unwrap().len(), 5);

    // Update + cache icon route + invalidate on target change.
    let upd = update_bookmark(&env.conn, &cal.id, Some("Alpha Site v2"), None, None, None, None, None).unwrap();
    assert_eq!(upd.title, "Alpha Site v2");
    assert!(update_bookmark(&env.conn, "missing", Some("x"), None, None, None, None, None).is_err());
    let with_icon = bookmarks::set_bookmark_icon_route(&env.conn, &cal.id, Some("/favicon/alpha.example")).unwrap().unwrap();
    assert_eq!(with_icon.icon_route.as_deref(), Some("/favicon/alpha.example"));
    let retarget = update_bookmark(&env.conn, &cal.id, None, None, Some("https://alpha2.example"), None, None, None).unwrap();
    assert_eq!(retarget.icon_route, None);

    // Reorder globals + alpha bookmark: place Beta first, then the rest follows.
    let ordered = reorder_bookmarks(&env.conn, &[beta.id.clone(), "bm_default_whatsapp".to_string()]).unwrap();
    assert_eq!(ordered[0].id, beta.id);
    assert_eq!(ordered[1].id, "bm_default_whatsapp");
    assert_eq!(ordered.len(), 7);

    // Delete one bookmark and all bookmarks of a scope.
    assert!(delete_bookmark(&env.conn, &cal.id).unwrap());
    assert!(!delete_bookmark(&env.conn, &cal.id).unwrap());
    assert_eq!(list_scope_bookmarks(&env.conn, "Alpha").unwrap().len(), 0);
    assert_eq!(delete_scope_bookmarks(&env.conn, "Beta").unwrap(), 1);
    assert_eq!(list_bookmarks(&env.conn, "Beta").unwrap().len(), 5);

    // Persisted as JSON under app_settings['bookmarks_v1'].
    let raw = db::get_app_setting(&env.conn, bookmarks::BOOKMARKS_KEY).unwrap();
    let parsed: Vec<Value> = serde_json::from_str(&raw).unwrap();
    assert_eq!(parsed.len(), 5);
}

// ---------------------------------------------------------------------------
// Workspace data, specialties, trash, relations, backups
// ---------------------------------------------------------------------------

#[test]
fn project_workspace_data_specialties_trash_relations_and_backup() {
    let env = setup();
    let dir = make_project(&env, "Data_Proj");
    let file = dir.join("DWG/plan.dwg");
    let f = file.to_string_lossy().to_string();
    insert_file(&env.conn, "Data_Proj", &f, ".dwg");
    env.conn.execute("INSERT INTO favorites(project,path,kind,created) VALUES('Data_Proj',?1,'file','2026-01-01 10:00')", rusqlite::params![f]).unwrap();
    env.conn.execute("INSERT INTO file_open_history(project,path,opened_at) VALUES('Data_Proj',?1,'2026-01-02 10:00')", rusqlite::params![f]).unwrap();
    env.conn.execute("INSERT INTO file_changes(project,path,kind,changed_at) VALUES('Data_Proj',?1,'add','2026-01-03 10:00')", rusqlite::params![f]).unwrap();
    env.conn.execute("INSERT INTO relation_trees(tree_id,project,name,description,created_at,updated_at) VALUES('t1','Data_Proj','Tree One','desc','2026','2026-01-05 10:00')", []).unwrap();
    env.conn.execute("INSERT INTO relation_nodes(node_id,tree_id,file_path,created_at) VALUES('n1','t1',?1,'2026')", rusqlite::params![f]).unwrap();
    env.conn.execute("INSERT INTO relation_edges(edge_id,tree_id,source_id,target_id,created_at) VALUES('e1','t1','n1','n1','2026')", []).unwrap();
    // Trash row pointing to a copy inside `.recycle_bin` (should be removed by empty trash).
    let bin_dir = env.app_data_dir.join(".recycle_bin/Data_Proj");
    fs::create_dir_all(&bin_dir).unwrap();
    fs::write(bin_dir.join("old.dwg"), b"old").unwrap();
    env.conn
        .execute(
            "INSERT INTO recycle_bin(project,original_path,bin_path,deleted_at) VALUES('Data_Proj',?1,?2,'2026-01-04 10:00')",
            rusqlite::params![env.log_root.join("Data_Proj/old.dwg").to_string_lossy(), bin_dir.join("old.dwg").to_string_lossy()],
        )
        .unwrap();

    add_project_specialty(&env.conn, "Data_Proj", "إنشائي").unwrap();
    add_project_specialty(&env.conn, "Data_Proj", "معماري").unwrap();
    assert!(add_project_specialty(&env.conn, "Data_Proj", "  ").is_err());

    let data = get_project_workspace_data(&env.conn, &env.log_root, &env.covers_dir, "Data_Proj").unwrap();
    assert_eq!(data.summary.project, "Data_Proj");
    assert_eq!(data.folders.len(), 2);
    assert!(data.folders[0].is_dir);
    let folder_names: Vec<&str> = data.folders.iter().map(|f| f.name.as_str()).collect();
    assert_eq!(folder_names, vec!["DWG", "PDF"]);
    assert_eq!(data.favorites.len(), 1);
    assert_eq!(data.recent_opens.len(), 1);
    assert_eq!(data.changes.len(), 1);
    assert!(data.activity.iter().any(|a| a.action == "add_specialty"));
    assert_eq!(data.relations.len(), 1);
    assert_eq!(data.relations[0].node_count, 1);
    assert_eq!(data.relations[0].edge_count, 1);
    assert_eq!(data.specialties, vec!["إنشائي".to_string(), "معماري".to_string()]);
    assert_eq!(data.trash.len(), 1);
    assert_eq!(data.extension_stats.len(), 1);
    assert_eq!(data.extension_stats[0].ext, ".dwg");

    assert!(remove_project_specialty(&env.conn, "Data_Proj", "معماري").unwrap());
    assert!(!remove_project_specialty(&env.conn, "Data_Proj", "معماري").unwrap());
    let data2 = get_project_workspace_data(&env.conn, &env.log_root, &env.covers_dir, "Data_Proj").unwrap();
    assert_eq!(data2.specialties, vec!["إنشائي".to_string()]);

    let removed = empty_project_trash(&env.conn, "Data_Proj").unwrap();
    assert!(removed >= 1);
    assert!(!bin_dir.join("old.dwg").exists());
    let data3 = get_project_workspace_data(&env.conn, &env.log_root, &env.covers_dir, "Data_Proj").unwrap();
    assert!(data3.trash.is_empty());

    // Backup export writes a JSON snapshot under APP_DATA_DIR/backups/projects.
    let backup = export_project_backup(&env.conn, &env.log_root, &env.covers_dir, &env.app_data_dir, "Data_Proj").unwrap();
    let backup_path = PathBuf::from(&backup);
    assert!(backup_path.starts_with(env.app_data_dir.join("backups").join("projects")));
    let payload: Value = serde_json::from_str(&fs::read_to_string(&backup_path).unwrap()).unwrap();
    assert_eq!(payload["format"], "rasd-project-backup-v1");
    assert_eq!(payload["project"], "Data_Proj");
    assert_eq!(payload["data"]["summary"]["project"], "Data_Proj");

    // clear_all_relations removes trees, nodes, edges and file links across projects.
    env.conn.execute("INSERT INTO file_links(project,path1,path2) VALUES('Data_Proj','a','b')", []).unwrap();
    let n = clear_all_relations(&env.conn).unwrap();
    assert_eq!(n, 4);
    for table in ["relation_trees", "relation_nodes", "relation_edges", "file_links"] {
        let left: i64 = env.conn.query_row(&format!("SELECT COUNT(*) FROM {table}"), [], |r| r.get(0)).unwrap();
        assert_eq!(left, 0, "{table} should be empty");
    }
    // Backup export for a missing project still produces a snapshot (honest empty summary).
    assert!(export_project_backup(&env.conn, &env.log_root, &env.covers_dir, &env.app_data_dir, "Ghost").is_ok());
    let _ = Path::new("");
}

#[test]
fn full_backup_creates_listable_snapshot_with_manifest_and_db() {
    let env = setup();
    make_project(&env, "Back_Proj");
    env.conn
        .execute("INSERT INTO app_settings(key,value) VALUES('backup_probe','ok')", [])
        .unwrap();
    let entry = rasd_core::backup::create_full_backup(
        &env.conn,
        &env.app_data_dir,
        &env.config_file,
        &env.log_root,
    )
    .unwrap();
    assert_eq!(entry.kind, "full");
    let dir = PathBuf::from(&entry.path);
    assert!(dir.starts_with(env.app_data_dir.join("backups").join("full")));
    assert!(dir.join("office_index.db").is_file());
    assert!(dir.join("manifest.json").is_file());
    assert!(entry.size > 0);
    let manifest = rasd_core::backup::validate_full_backup(&dir).unwrap();
    assert_eq!(manifest["format"], "rasd-full-backup-v1");
    assert_eq!(manifest["projectCount"], 1);

    // The snapshot DB opens and contains the copied rows.
    let snap = rusqlite::Connection::open(dir.join("office_index.db")).unwrap();
    let probe: String = snap
        .query_row("SELECT value FROM app_settings WHERE key='backup_probe'", [], |r| r.get(0))
        .unwrap();
    assert_eq!(probe, "ok");
    let tables = db::list_tables(&snap).unwrap();
    assert!(tables.contains(&"files".to_string()));

    // Invalid folders are rejected.
    assert!(rasd_core::backup::validate_full_backup(&env.app_data_dir).is_err());

    // Listing includes the full backup and the project JSON snapshot.
    let _ = export_project_backup(&env.conn, &env.log_root, &env.covers_dir, &env.app_data_dir, "Back_Proj").unwrap();
    let listed = rasd_core::backup::list_backups(&env.app_data_dir);
    assert!(listed.iter().any(|b| b.kind == "full" && b.path == entry.path));
    assert!(listed
        .iter()
        .any(|b| b.kind == "project" && b.project.as_deref() == Some("Back_Proj")));
}
