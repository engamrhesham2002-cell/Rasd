//! Integration tests verifying Python Rasd v0.46.5 data compatibility.

use rasd_core::config::{
    is_project_path, migrate_legacy_app_data_from, read_config_map, read_config_string,
    resolve_log_root, update_config, AppPaths, PathInputs,
};
use serde_json::json;
use std::fs;
use tempfile::TempDir;

fn windows_inputs(base: &std::path::Path) -> PathInputs {
    PathInputs {
        os: "windows",
        test_home: None,
        local_app_data: Some(base.to_path_buf()),
        xdg_data_home: None,
        home: Some(base.to_path_buf()),
        cwd: base.to_path_buf(),
    }
}

#[test]
fn windows_app_paths_match_python_v0465() {
    let dir = TempDir::new().unwrap();
    let base = dir.path();
    let paths = AppPaths::resolve_from(&windows_inputs(base));

    assert_eq!(paths.app_data_dir, base.join("Rasd").join(".rasd_data"));
    assert_eq!(paths.db_file, paths.app_data_dir.join(".office_index.db"));
    assert_eq!(paths.config_file, paths.app_data_dir.join("config.json"));
    assert_eq!(paths.log_root, base.join("Rasd").join("Log"));
    assert!(paths.app_data_dir.is_dir());
    assert!(paths.log_root.is_dir());
}

#[test]
fn test_home_is_honored() {
    let dir = TempDir::new().unwrap();
    let base = dir.path();
    // With LOCALAPPDATA present, Python uses LOCALAPPDATA (not RASD_TEST_HOME) as base.
    let mut inputs = windows_inputs(base);
    inputs.test_home = Some(base.join("elsewhere"));
    let p = AppPaths::resolve_from(&inputs);
    assert_eq!(p.app_data_dir, base.join("Rasd").join(".rasd_data"));

    // Without LOCALAPPDATA, RASD_TEST_HOME becomes the base.
    let mut inputs2 = windows_inputs(base);
    inputs2.local_app_data = None;
    inputs2.test_home = Some(base.join("testhome"));
    let p2 = AppPaths::resolve_from(&inputs2);
    assert_eq!(
        p2.app_data_dir,
        base.join("testhome").join("Rasd").join(".rasd_data")
    );
}

#[test]
fn config_roundtrip_preserves_unknown_keys_and_custom_log_path() {
    let dir = TempDir::new().unwrap();
    let base = dir.path();
    let data = base.join("Rasd").join(".rasd_data");
    fs::create_dir_all(&data).unwrap();
    let config_file = data.join("config.json");
    // Existing Python v0.46.5 config keys (from a real user machine).
    fs::write(
        &config_file,
        r#"{
            "custom_log_path": "BASE/custom log",
            "miller_preview_reserved": true,
            "explorer_style": "modern",
            "user_display_name": "THE ADMIN",
            "quest_sync_mode": "google_oauth",
            "unknown_future_key": {"keep": [1, 2, 3]}
        }"#
        .replace("BASE", &base.to_string_lossy().replace('\\', "/")),
    )
    .unwrap();

    let map = read_config_map(&config_file);
    assert_eq!(map.len(), 6);
    assert_eq!(read_config_string(&config_file, "explorer_style").as_deref(), Some("modern"));

    let updated = update_config(&config_file, |m| {
        m.insert("quest_sync_mode".into(), json!("local"));
    })
    .unwrap();
    // Unknown keys preserved.
    assert_eq!(updated["unknown_future_key"]["keep"], json!([1, 2, 3]));
    assert_eq!(updated["miller_preview_reserved"], json!(true));
    assert_eq!(updated["quest_sync_mode"], json!("local"));

    let paths = AppPaths::resolve_from(&windows_inputs(base));
    assert_eq!(paths.log_root, base.join("custom log"));
    assert!(paths.log_root.is_dir());
}

#[test]
fn log_root_resolution_and_project_path_guard() {
    let dir = TempDir::new().unwrap();
    let default_log = dir.path().join("default");
    let cfg = dir.path().join("config.json");
    assert_eq!(resolve_log_root(&cfg, &default_log), default_log);

    fs::write(&cfg, r#"{"custom_log_path": ""}"#).unwrap();
    assert_eq!(resolve_log_root(&cfg, &default_log), default_log);

    let custom = dir.path().join("my log");
    fs::write(&cfg, serde_json::json!({"custom_log_path": custom}).to_string()).unwrap();
    let resolved = resolve_log_root(&cfg, &default_log);
    assert_eq!(resolved, custom);

    assert!(!is_project_path(&custom, &custom));
    assert!(is_project_path(&custom.join("Tower Project"), &custom));
    assert!(!is_project_path(&default_log.join("Other"), &custom));
}

#[test]
fn legacy_migration_copies_db_and_dirs_and_cleans_log() {
    let dir = TempDir::new().unwrap();
    let base = dir.path();
    let inputs = windows_inputs(base);
    let rasd_dir = base.join("Rasd");
    let log_dir = rasd_dir.join("Log");
    let app_data = rasd_dir.join(".rasd_data");
    fs::create_dir_all(log_dir.join(".project_covers")).unwrap();
    fs::create_dir_all(log_dir.join(".preview_cache")).unwrap();
    fs::create_dir_all(log_dir.join(".recycle_bin").join("Tower")).unwrap();
    fs::write(log_dir.join(".project_covers").join("Tower.png"), b"PNG").unwrap();
    fs::write(log_dir.join(".preview_cache").join("cache.bin"), b"CACHE").unwrap();
    fs::write(log_dir.join(".recycle_bin").join("Tower").join("old.dwg"), b"DWG").unwrap();
    fs::write(log_dir.join("rasd.log"), b"log").unwrap();

    // Legacy SQLite DB with pre-existing covers + recycle_bin paths pointing inside LOG.
    {
        let conn = rusqlite::Connection::open(log_dir.join(".office_index.db")).unwrap();
        conn.execute_batch(
            "CREATE TABLE project_covers(project TEXT PRIMARY KEY, path TEXT NOT NULL, created TEXT);\
             CREATE TABLE recycle_bin(id INTEGER PRIMARY KEY AUTOINCREMENT, project TEXT, original_path TEXT, bin_path TEXT, deleted_at TEXT);",
        )
        .unwrap();
        let cover_old = log_dir.join(".project_covers").join("Tower.png");
        conn.execute(
            "INSERT INTO project_covers(project,path,created) VALUES('Tower',?1,'2026')",
            [cover_old.to_string_lossy().to_string()],
        )
        .unwrap();
        let bin_old = log_dir.join(".recycle_bin").join("Tower").join("old.dwg");
        conn.execute(
            "INSERT INTO recycle_bin(project,original_path,bin_path,deleted_at) VALUES('Tower','orig',?1,'2026')",
            [bin_old.to_string_lossy().to_string()],
        )
        .unwrap();
    }

    let report = migrate_legacy_app_data_from(&app_data, &log_dir, &inputs).unwrap();
    assert!(report.migrated_db);
    assert_eq!(report.source.as_deref(), Some(log_dir.as_path()));
    assert!(report.copied_dirs.contains(&".project_covers".to_string()));
    assert!(report.copied_dirs.contains(&".preview_cache".to_string()));

    // DB + assets copied into APP_DATA_DIR.
    assert!(app_data.join(".office_index.db").is_file());
    assert!(app_data.join(".project_covers").join("Tower.png").is_file());
    assert!(app_data.join(".preview_cache").join("cache.bin").is_file());
    assert!(app_data.join(".recycle_bin").join("Tower").join("old.dwg").is_file());

    // Paths rewritten inside DB.
    let conn = rusqlite::Connection::open(app_data.join(".office_index.db")).unwrap();
    let cover: String = conn
        .query_row("SELECT path FROM project_covers WHERE project='Tower'", [], |r| r.get(0))
        .unwrap();
    assert_eq!(
        std::path::PathBuf::from(cover),
        app_data.join(".project_covers").join("Tower.png")
    );
    let bin: String = conn
        .query_row("SELECT bin_path FROM recycle_bin WHERE project='Tower'", [], |r| r.get(0))
        .unwrap();
    assert_eq!(
        std::path::PathBuf::from(bin),
        app_data.join(".recycle_bin").join("Tower").join("old.dwg")
    );

    // Legacy internal artifacts removed from LOG; no new files written into LOG.
    assert!(!log_dir.join(".office_index.db").exists());
    assert!(!log_dir.join(".project_covers").exists());
    assert!(!log_dir.join(".preview_cache").exists());
    let remaining_log: Vec<_> = walk_files(&log_dir);
    assert!(
        remaining_log.is_empty(),
        "LOG must stay clean after migration, found: {:?}",
        remaining_log
    );

    // Second run is a safe no-op.
    let report2 = migrate_legacy_app_data_from(&app_data, &log_dir, &inputs).unwrap();
    assert!(!report2.migrated_db);
}

#[test]
fn legacy_config_is_copied_once() {
    let dir = TempDir::new().unwrap();
    let base = dir.path();
    fs::create_dir_all(base.join("Rasd")).unwrap();
    fs::write(base.join("Rasd").join("config.json"), r#"{"user_display_name":"X"}"#).unwrap();
    let paths = AppPaths::resolve_from(&windows_inputs(base));
    assert!(paths.config_file.is_file());
    assert_eq!(
        read_config_string(&paths.config_file, "user_display_name").as_deref(),
        Some("X")
    );
}

fn walk_files(dir: &std::path::Path) -> Vec<std::path::PathBuf> {
    let mut out = Vec::new();
    if let Ok(rd) = fs::read_dir(dir) {
        for e in rd.flatten() {
            let p = e.path();
            if p.is_dir() {
                out.extend(walk_files(&p));
            } else {
                out.push(p);
            }
        }
    }
    out
}
