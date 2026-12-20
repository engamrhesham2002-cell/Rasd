//! Persistent CAD markups (measurements, notes, revision clouds) stored per
//! source file SHA-1 in `APP_DATA_DIR/cad_markups/<sha1>.json`.
//!
//! Markups never touch the original DWG/DXF or the user LOG tree. Values are
//! recomputed on save so a forged or stale payload cannot persist bogus math.

use crate::cad::geometry::{distance_math, polygon_area, Pt};
use crate::cad::CadError;
use crate::config::{write_json_atomic, AppPaths};
use serde::{Deserialize, Serialize};
use std::path::PathBuf;

pub const MARKUP_VERSION: u32 = 1;
pub const MAX_MARKUPS_PER_FILE: usize = 2_000;
pub const MAX_POINTS_PER_MARKUP: usize = 10_000;

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct CadMarkup {
    pub id: String,
    /// `distance` | `area` | `polygon` | `cloud` | `note`
    pub kind: String,
    #[serde(default)]
    pub space: String,
    #[serde(default)]
    pub points: Vec<Pt>,
    /// Recomputed length (distance) or area (area/polygon) in drawing units.
    #[serde(default)]
    pub value: Option<f64>,
    #[serde(default)]
    pub label: String,
    #[serde(default)]
    pub layer: Option<String>,
    #[serde(default)]
    pub created_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct CadMarkupFile {
    #[serde(default)]
    pub version: u32,
    #[serde(default)]
    pub sha1: String,
    #[serde(default)]
    pub updated_at: String,
    #[serde(default)]
    pub markups: Vec<CadMarkup>,
}

/// SHA-1 keys are restricted to filename-safe characters (no traversal).
pub fn is_safe_sha1(sha1: &str) -> bool {
    !sha1.is_empty()
        && sha1.len() <= 128
        && sha1
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '-' || c == '_')
}

pub fn markups_dir(paths: &AppPaths) -> PathBuf {
    paths.cad_markups_dir.clone()
}

pub fn markups_path(paths: &AppPaths, sha1: &str) -> Result<PathBuf, CadError> {
    if !is_safe_sha1(sha1) {
        return Err(CadError::InvalidInput("invalid file hash".into()));
    }
    Ok(paths.cad_markups_dir.join(format!("{sha1}.json")))
}

fn now_string() -> String {
    chrono::Local::now().format("%Y-%m-%d %H:%M:%S").to_string()
}

/// Validates and normalizes one markup, recomputing measurement values.
pub fn normalize_markup(
    mut m: CadMarkup,
    fallback_id: usize,
    fallback_space: &str,
) -> Result<CadMarkup, CadError> {
    m.kind = m.kind.trim().to_ascii_lowercase();
    if m.kind.is_empty() || m.kind.len() > 32 {
        return Err(CadError::InvalidInput("markup kind is invalid".into()));
    }
    m.id = m.id.trim().to_string();
    if m.id.is_empty() {
        m.id = format!("m-{}-{fallback_id}", chrono::Utc::now().timestamp_millis());
    }
    if m.id.len() > 96 {
        m.id.truncate(96);
    }
    if m.space.trim().is_empty() {
        m.space = fallback_space.to_string();
    }
    m.points.retain(|p| p[0].is_finite() && p[1].is_finite());
    if m.points.len() > MAX_POINTS_PER_MARKUP {
        m.points.truncate(MAX_POINTS_PER_MARKUP);
    }
    if m.label.chars().count() > 4000 {
        m.label = m.label.chars().take(4000).collect();
    }
    if m.created_at.trim().is_empty() {
        m.created_at = now_string();
    }
    match m.kind.as_str() {
        "distance" => {
            m.value = if m.points.len() >= 2 {
                Some(distance_math(m.points[0], m.points[1]).length)
            } else {
                None
            };
        }
        "area" | "polygon" => {
            m.value = if m.points.len() >= 3 {
                Some(polygon_area(&m.points))
            } else {
                None
            };
        }
        "cloud" | "revision_cloud" => {
            m.kind = "cloud".to_string();
            m.value = None;
        }
        "note" => {
            m.value = None;
        }
        _ => {
            m.value = None;
        }
    }
    Ok(m)
}

/// Loads the persisted markups for a file hash. Missing files return an empty list.
pub fn load_markups(paths: &AppPaths, sha1: &str) -> Result<Vec<CadMarkup>, CadError> {
    let path = markups_path(paths, sha1)?;
    if !path.is_file() {
        return Ok(Vec::new());
    }
    let raw = std::fs::read_to_string(&path).map_err(CadError::from)?;
    let parsed: CadMarkupFile = serde_json::from_str(&raw)
        .map_err(|e| CadError::InvalidInput(format!("corrupt markups file: {e}")))?;
    if !parsed.sha1.is_empty() && parsed.sha1 != sha1 {
        return Ok(Vec::new());
    }
    Ok(parsed.markups)
}

/// Normalizes, recomputes values and atomically writes the markup list.
pub fn save_markups(
    paths: &AppPaths,
    sha1: &str,
    default_space: &str,
    markups: Vec<CadMarkup>,
) -> Result<Vec<CadMarkup>, CadError> {
    let path = markups_path(paths, sha1)?;
    std::fs::create_dir_all(&paths.cad_markups_dir)?;
    let mut normalized = Vec::with_capacity(markups.len().min(MAX_MARKUPS_PER_FILE));
    for (i, m) in markups.into_iter().enumerate() {
        if normalized.len() >= MAX_MARKUPS_PER_FILE {
            break;
        }
        normalized.push(normalize_markup(m, i, default_space)?);
    }
    let file = CadMarkupFile {
        version: MARKUP_VERSION,
        sha1: sha1.to_string(),
        updated_at: now_string(),
        markups: normalized.clone(),
    };
    let value = serde_json::to_value(&file)
        .map_err(|e| CadError::InvalidInput(format!("cannot serialize markups: {e}")))?;
    write_json_atomic(&path, &value)?;
    Ok(normalized)
}

/// Removes the persisted markups for one file hash.
pub fn clear_markups(paths: &AppPaths, sha1: &str) -> Result<bool, CadError> {
    let path = markups_path(paths, sha1)?;
    match std::fs::remove_file(&path) {
        Ok(()) => Ok(true),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(false),
        Err(e) => Err(CadError::from(e)),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_paths() -> (tempfile::TempDir, AppPaths) {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path().to_path_buf();
        let app_data_dir = root.join(".rasd_data");
        std::fs::create_dir_all(&app_data_dir).unwrap();
        let paths = AppPaths {
            config_file: app_data_dir.join("config.json"),
            db_file: app_data_dir.join(".office_index.db"),
            log_root: root.join("Log"),
            covers_dir: app_data_dir.join(".project_covers"),
            recycle_bin_dir: app_data_dir.join(".recycle_bin"),
            preview_cache_dir: app_data_dir.join(".preview_cache"),
            relations_backup_dir: app_data_dir.join("relations_backup"),
            cad_markups_dir: app_data_dir.join("cad_markups"),
            app_data_dir,
        };
        (dir, paths)
    }

    #[test]
    fn markup_values_are_recomputed_and_persisted_atomically() {
        let (_tmp, paths) = temp_paths();
        let sha = "abcdef0123456789abcdef0123456789abcdef01";
        let markups = vec![
            CadMarkup {
                id: "d1".into(),
                kind: "distance".into(),
                space: "Model".into(),
                points: vec![[0.0, 0.0], [3.0, 4.0]],
                value: Some(999.0), // forged value must be replaced
                label: "Grid A-B".into(),
                layer: Some("A-DIM".into()),
                created_at: String::new(),
            },
            CadMarkup {
                id: "a1".into(),
                kind: "area".into(),
                space: "Model".into(),
                points: vec![[0.0, 0.0], [4.0, 0.0], [4.0, 3.0], [0.0, 3.0]],
                value: Some(-5.0),
                label: "Slab".into(),
                layer: None,
                created_at: String::new(),
            },
            CadMarkup {
                id: String::new(),
                kind: "cloud".into(),
                space: String::new(),
                points: vec![[0.0, 0.0], [2.0, 1.0], [3.0, 3.0]],
                value: Some(1.0),
                label: "rev".into(),
                layer: None,
                created_at: String::new(),
            },
        ];
        let saved = save_markups(&paths, sha, "Model", markups).unwrap();
        assert_eq!(saved.len(), 3);
        assert!((saved[0].value.unwrap() - 5.0).abs() < 1e-12);
        assert!((saved[1].value.unwrap() - 12.0).abs() < 1e-12);
        assert_eq!(saved[2].kind, "cloud");
        assert_eq!(saved[2].value, None);
        assert_eq!(saved[2].space, "Model");
        assert!(!saved[2].id.is_empty());
        assert!(!saved[0].created_at.is_empty());

        // Persisted JSON file exists inside cad_markups and round-trips.
        let file = markups_path(&paths, sha).unwrap();
        assert!(file.is_file());
        assert!(file.starts_with(&paths.app_data_dir));
        let loaded = load_markups(&paths, sha).unwrap();
        assert_eq!(loaded, saved);
        // No leftover .part temp files.
        let leftovers: Vec<_> = std::fs::read_dir(&paths.cad_markups_dir)
            .unwrap()
            .flatten()
            .filter(|e| e.file_name().to_string_lossy().contains(".part."))
            .collect();
        assert!(leftovers.is_empty());

        // Unknown hashes load as empty, clear removes only the target.
        assert!(load_markups(&paths, "ffffffffffffffffffffffffffffffffffffffff")
            .unwrap()
            .is_empty());
        assert!(clear_markups(&paths, sha).unwrap());
        assert!(!file.exists());
        assert!(load_markups(&paths, sha).unwrap().is_empty());
    }

    #[test]
    fn unsafe_hash_is_rejected() {
        let (_tmp, paths) = temp_paths();
        assert!(!is_safe_sha1("../../evil"));
        assert!(!is_safe_sha1("a/b"));
        assert!(!is_safe_sha1(""));
        assert!(markups_path(&paths, "../x").is_err());
        assert!(load_markups(&paths, "..\\x").is_err());
    }

    #[test]
    fn revision_cloud_alias_and_non_finite_points_are_normalized() {
        let (_tmp, paths) = temp_paths();
        let sha = "1234567890abcdef1234567890abcdef12345678";
        let m = CadMarkup {
            id: "rc1".into(),
            kind: "REVISION_CLOUD".into(),
            space: "Model".into(),
            points: vec![[0.0, 0.0], [f64::NAN, 1.0], [10.0, 5.0]],
            value: Some(42.0),
            label: "Rev A".into(),
            layer: Some("REV".into()),
            created_at: String::new(),
        };
        let saved = save_markups(&paths, sha, "Model", vec![m]).unwrap();
        assert_eq!(saved.len(), 1);
        assert_eq!(saved[0].kind, "cloud");
        assert_eq!(saved[0].points, vec![[0.0, 0.0], [10.0, 5.0]]);
        assert_eq!(saved[0].value, None);
        assert_eq!(load_markups(&paths, sha).unwrap(), saved);
    }
}
