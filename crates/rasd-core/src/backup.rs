//! Application backup helpers: full SQLite snapshots (`VACUUM INTO`) plus config and
//! cover copies under `APP_DATA_DIR/backups/full/`, and discovery of per-project JSON
//! snapshots under `APP_DATA_DIR/backups/projects/`.

use crate::db::now_stamp;
use crate::{CoreError, CoreResult};
use rusqlite::Connection;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::path::{Path, PathBuf};

pub const FULL_BACKUP_FORMAT: &str = "rasd-full-backup-v1";
pub const BACKUP_INDEX_NAME: &str = "backups_index_v1";

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct BackupEntry {
    pub name: String,
    pub path: String,
    /// `"full"` (SQLite snapshot folder) or `"project"` (single-project JSON).
    pub kind: String,
    pub created: String,
    pub size: u64,
    pub project: Option<String>,
}

fn copy_dir_flat(src: &Path, dest: &Path) -> CoreResult<usize> {
    if !src.is_dir() {
        return Ok(0);
    }
    std::fs::create_dir_all(dest)?;
    let mut copied = 0usize;
    for entry in std::fs::read_dir(src)?.flatten() {
        let p = entry.path();
        if !p.is_file() {
            continue;
        }
        let Some(name) = p.file_name() else { continue };
        std::fs::copy(&p, dest.join(name))?;
        copied += 1;
    }
    Ok(copied)
}

fn dir_size(path: &Path) -> u64 {
    let mut total = 0u64;
    let Ok(rd) = std::fs::read_dir(path) else {
        return 0;
    };
    for entry in rd.flatten() {
        let p = entry.path();
        if p.is_dir() {
            total += dir_size(&p);
        } else if let Ok(meta) = entry.metadata() {
            total += meta.len();
        }
    }
    total
}

fn count_visible_projects(log_root: &Path) -> usize {
    let Ok(rd) = std::fs::read_dir(log_root) else {
        return 0;
    };
    rd.flatten()
        .filter(|e| {
            let name = e.file_name().to_string_lossy().to_string();
            !name.starts_with('.') && e.file_type().map(|t| t.is_dir()).unwrap_or(false)
        })
        .count()
}

/// Creates a full backup folder containing `office_index.db`, `config.json`,
/// `.project_covers` copies and a `manifest.json`. Returns the new entry.
pub fn create_full_backup(
    conn: &Connection,
    app_data_dir: &Path,
    config_file: &Path,
    log_root: &Path,
) -> CoreResult<BackupEntry> {
    let root = app_data_dir.join("backups").join("full");
    std::fs::create_dir_all(&root)?;
    let stamp = chrono::Local::now().format("%Y%m%d_%H%M%S").to_string();
    let mut name = format!("rasd-backup-{stamp}");
    let mut dir: PathBuf = root.join(&name);
    let mut suffix = 1;
    while dir.exists() {
        name = format!("rasd-backup-{stamp}-{suffix}");
        dir = root.join(&name);
        suffix += 1;
    }
    std::fs::create_dir_all(&dir)?;

    let db_dest = dir.join("office_index.db");
    let dest_sql = db_dest.to_string_lossy().replace('\'', "''");
    conn.execute_batch(&format!("VACUUM INTO '{}'", dest_sql))?;

    let has_config = config_file.is_file();
    if has_config {
        std::fs::copy(config_file, dir.join("config.json"))?;
    }
    let covers_copied = copy_dir_flat(
        &app_data_dir.join(".project_covers"),
        &dir.join("project_covers"),
    )?;

    let project_count = count_visible_projects(log_root);
    let manifest = json!({
        "format": FULL_BACKUP_FORMAT,
        "appVersion": crate::config::APP_VERSION,
        "createdAt": now_stamp(),
        "projectCount": project_count,
        "logRoot": log_root.to_string_lossy(),
        "hasConfig": has_config,
        "coversCopied": covers_copied,
    });
    crate::config::write_json_atomic(&dir.join("manifest.json"), &manifest)?;

    let size = dir_size(&dir);
    Ok(BackupEntry {
        name,
        path: dir.to_string_lossy().to_string(),
        kind: "full".to_string(),
        created: now_stamp(),
        size,
        project: None,
    })
}

/// Validates a full-backup folder and returns its parsed manifest.
pub fn validate_full_backup(dir: &Path) -> CoreResult<Value> {
    if !dir.is_dir() {
        return Err(CoreError::Other(format!(
            "backup folder not found: {}",
            dir.display()
        )));
    }
    let manifest_path = dir.join("manifest.json");
    if !manifest_path.is_file() {
        return Err(CoreError::Other(
            "backup manifest.json not found".into(),
        ));
    }
    let manifest: Value = serde_json::from_str(&std::fs::read_to_string(&manifest_path)?)?;
    if manifest.get("format").and_then(|v| v.as_str()) != Some(FULL_BACKUP_FORMAT) {
        return Err(CoreError::Other(
            "unsupported backup format (expected rasd-full-backup-v1)".into(),
        ));
    }
    if !dir.join("office_index.db").is_file() {
        return Err(CoreError::Other("backup database is missing".into()));
    }
    Ok(manifest)
}

/// Lists full backups (newest first) and per-project JSON snapshots.
pub fn list_backups(app_data_dir: &Path) -> Vec<BackupEntry> {
    let mut out: Vec<BackupEntry> = Vec::new();

    let full_root = app_data_dir.join("backups").join("full");
    if let Ok(rd) = std::fs::read_dir(&full_root) {
        for entry in rd.flatten() {
            let p = entry.path();
            if !p.is_dir() {
                continue;
            }
            let manifest_path = p.join("manifest.json");
            let Ok(text) = std::fs::read_to_string(&manifest_path) else {
                continue;
            };
            let Ok(manifest) = serde_json::from_str::<Value>(&text) else {
                continue;
            };
            if manifest.get("format").and_then(|v| v.as_str()) != Some(FULL_BACKUP_FORMAT) {
                continue;
            }
            if !p.join("office_index.db").is_file() {
                continue;
            }
            let name = entry.file_name().to_string_lossy().to_string();
            out.push(BackupEntry {
                name,
                path: p.to_string_lossy().to_string(),
                kind: "full".to_string(),
                created: manifest
                    .get("createdAt")
                    .and_then(|v| v.as_str())
                    .unwrap_or("")
                    .to_string(),
                size: dir_size(&p),
                project: None,
            });
        }
    }

    let project_root = app_data_dir.join("backups").join("projects");
    if let Ok(rd) = std::fs::read_dir(&project_root) {
        for entry in rd.flatten() {
            let p = entry.path();
            if !p.is_file() || p.extension().and_then(|e| e.to_str()) != Some("json") {
                continue;
            }
            let Ok(text) = std::fs::read_to_string(&p) else {
                continue;
            };
            let Ok(payload) = serde_json::from_str::<Value>(&text) else {
                continue;
            };
            if payload.get("format").and_then(|v| v.as_str()) != Some("rasd-project-backup-v1") {
                continue;
            }
            let name = entry.file_name().to_string_lossy().to_string();
            out.push(BackupEntry {
                name,
                path: p.to_string_lossy().to_string(),
                kind: "project".to_string(),
                created: payload
                    .get("exportedAt")
                    .and_then(|v| v.as_str())
                    .unwrap_or("")
                    .to_string(),
                size: p.metadata().map(|m| m.len()).unwrap_or(0),
                project: payload
                    .get("project")
                    .and_then(|v| v.as_str())
                    .map(|s| s.to_string()),
            });
        }
    }

    out.sort_by(|a, b| b.created.cmp(&a.created).then_with(|| b.name.cmp(&a.name)));
    out
}
