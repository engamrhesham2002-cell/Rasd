//! Cache lifecycle management for deleted and moved/renamed workspace items.
//!
//! All RASD internal caches live strictly inside `APP_DATA_DIR/.preview_cache/`
//! (never inside the user's `Log/` directory):
//! - `office_pdf/<sha256("{sig}|office")>.pdf`
//! - `video_posters/<sha256("{sig}|poster_v1")>.jpg`
//! - `archive_temp/<archive_stem>-<sha256("{sig}|extract_v1|{wanted}")[..16]>/`
//! - `cad_dxf/<sha1>.dxf`, `cad_geom/<sha1>.rcad`, `cad_fastview/<sha1>.png`
//! - `log_map/global.json`, `log_map/project_<hash>.json`
//!
//! Content-addressed CAD caches & `cad_markups/<sha1>.json` are keyed by file
//! content SHA-1, so move/rename operations preserve them untouched.

use crate::cad::converter::sha1_file;
use crate::file_ops::clean_abs;
use crate::log_map::invalidate_log_map_cache;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::path::{Path, PathBuf};
use std::time::UNIX_EPOCH;
use walkdir::WalkDir;

/// Maximum files captured when snapshotting a directory before delete/move.
const MAX_SNAPSHOT_FILES: usize = 5_000;
/// Maximum CAD files hashed during a directory snapshot so large folder deletes stay fast.
const MAX_DIR_CAD_HASHES: usize = 64;
/// Upper bound on CAD file size hashed for cache cleanup (200 MiB).
const MAX_CAD_HASH_BYTES: u64 = 200 * 1024 * 1024;

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct CacheCleanupReport {
    pub removed_files: usize,
    pub removed_dirs: usize,
    pub migrated_files: usize,
    pub invalidated_maps: usize,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct CachedFileSnapshot {
    pub path: PathBuf,
    pub size: Option<u64>,
    pub mtime_nanos: Option<u128>,
    pub cad_sha1: Option<String>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct CachedPathSnapshot {
    pub root: PathBuf,
    pub is_dir: bool,
    pub files: Vec<CachedFileSnapshot>,
}

fn sha256_hex(input: &[u8]) -> String {
    let mut hasher = Sha256::new();
    hasher.update(input);
    hex::encode(hasher.finalize())
}

fn ext_lower(path: &Path) -> String {
    path.extension()
        .and_then(|e| e.to_str())
        .map(|e| e.to_ascii_lowercase())
        .unwrap_or_default()
}

fn is_cad_ext(ext: &str) -> bool {
    matches!(ext, "dwg" | "dxf")
}

fn is_archive_ext(ext: &str) -> bool {
    matches!(ext, "zip" | "rar" | "7z" | "tar" | "gz" | "bz2" | "xz" | "tgz")
}

fn archive_stem(path: &Path) -> String {
    let raw = path
        .file_stem()
        .map(|n| n.to_string_lossy().to_string())
        .unwrap_or_default();
    let cleaned: String = raw
        .chars()
        .map(|c| {
            if c.is_ascii_alphanumeric() || c == '-' || c == '_' {
                c
            } else {
                '_'
            }
        })
        .take(32)
        .collect();
    if cleaned.is_empty() {
        "archive".to_string()
    } else {
        cleaned
    }
}

fn metadata_size_mtime(path: &Path) -> (Option<u64>, Option<u128>) {
    let Ok(meta) = std::fs::metadata(path) else {
        return (None, None);
    };
    let size = Some(meta.len());
    let mtime = meta
        .modified()
        .ok()
        .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
        .map(|d| d.as_nanos());
    (size, mtime)
}

/// Computes the exact preview cache signature used by `preview_cmd.rs`:
/// `"{clean_abs_lowercase}|{size}|{mtime_nanos}"`.
pub fn preview_file_signature(path: &Path, size: u64, mtime_nanos: u128) -> String {
    let abs = clean_abs(path);
    format!("{}|{size}|{mtime_nanos}", abs.to_string_lossy().to_lowercase())
}

fn office_pdf_cache_path(app_data_dir: &Path, sig: &str) -> PathBuf {
    let key = sha256_hex(format!("{sig}|office").as_bytes());
    app_data_dir
        .join(".preview_cache")
        .join("office_pdf")
        .join(format!("{key}.pdf"))
}

fn video_poster_cache_path(app_data_dir: &Path, sig: &str) -> PathBuf {
    let key = sha256_hex(format!("{sig}|poster_v1").as_bytes());
    app_data_dir
        .join(".preview_cache")
        .join("video_posters")
        .join(format!("{key}.jpg"))
}

fn archive_extract_cache_dir(app_data_dir: &Path, path: &Path, sig: &str) -> PathBuf {
    let key = sha256_hex(format!("{sig}|extract_v1|").as_bytes());
    let stem = archive_stem(path);
    app_data_dir
        .join(".preview_cache")
        .join("archive_temp")
        .join(format!("{stem}-{}", &key[..16]))
}

fn is_16_hex(s: &str) -> bool {
    s.len() == 16 && s.bytes().all(|b| b.is_ascii_hexdigit())
}

fn cleanup_archive_temp_for_file(
    app_data_dir: &Path,
    path: &Path,
    sig: Option<&str>,
) -> usize {
    let mut removed_dirs = 0usize;
    if let Some(s) = sig {
        let exact = archive_extract_cache_dir(app_data_dir, path, s);
        if exact.is_dir() && std::fs::remove_dir_all(&exact).is_ok() {
            removed_dirs += 1;
        }
    }

    let ext = ext_lower(path);
    if !is_archive_ext(&ext) {
        return removed_dirs;
    }

    let temp_root = app_data_dir.join(".preview_cache").join("archive_temp");
    let Ok(entries) = std::fs::read_dir(&temp_root) else {
        return removed_dirs;
    };
    let prefix = format!("{}-", archive_stem(path));
    for entry in entries.flatten() {
        let p = entry.path();
        if !p.is_dir() {
            continue;
        }
        let name = entry.file_name().to_string_lossy().to_string();
        if let Some(rest) = name.strip_prefix(&prefix) {
            if is_16_hex(rest) && std::fs::remove_dir_all(&p).is_ok() {
                removed_dirs += 1;
            }
        }
    }
    removed_dirs
}

fn remove_cad_preview_caches(app_data_dir: &Path, sha1: &str) -> usize {
    let preview_root = app_data_dir.join(".preview_cache");
    let candidates = [
        preview_root.join("cad_dxf").join(format!("{sha1}.dxf")),
        preview_root.join("cad_geom").join(format!("{sha1}.rcad")),
        preview_root.join("cad_fastview").join(format!("{sha1}.png")),
    ];
    let mut removed = 0usize;
    for path in candidates {
        if path.is_file() && std::fs::remove_file(&path).is_ok() {
            removed += 1;
        }
    }
    removed
}

/// Captures file metadata (and CAD content SHA-1 when applicable) BEFORE a
/// delete or move/rename operation so orphaned caches can be cleanly removed or
/// migrated afterward without touching the user's `Log/` folder.
pub fn snapshot_path_for_cache(path: &Path) -> CachedPathSnapshot {
    let root = clean_abs(path);
    let is_dir = root.is_dir();
    let mut files = Vec::new();

    if is_dir {
        let mut cad_hashed = 0usize;
        for entry in WalkDir::new(&root)
            .follow_links(false)
            .into_iter()
            .filter_map(|e| e.ok())
        {
            if files.len() >= MAX_SNAPSHOT_FILES {
                break;
            }
            if !entry.file_type().is_file() {
                continue;
            }
            let p = clean_abs(entry.path());
            let (size, mtime_nanos) = metadata_size_mtime(&p);
            let cad_sha1 = if cad_hashed < MAX_DIR_CAD_HASHES
                && is_cad_ext(&ext_lower(&p))
                && size.unwrap_or(u64::MAX) <= MAX_CAD_HASH_BYTES
            {
                cad_hashed += 1;
                sha1_file(&p).ok()
            } else {
                None
            };
            files.push(CachedFileSnapshot {
                path: p,
                size,
                mtime_nanos,
                cad_sha1,
            });
        }
    } else {
        let (size, mtime_nanos) = metadata_size_mtime(&root);
        let cad_sha1 = if is_cad_ext(&ext_lower(&root))
            && size.unwrap_or(u64::MAX) <= MAX_CAD_HASH_BYTES
        {
            sha1_file(&root).ok()
        } else {
            None
        };
        files.push(CachedFileSnapshot {
            path: root.clone(),
            size,
            mtime_nanos,
            cad_sha1,
        });
    }

    CachedPathSnapshot {
        root,
        is_dir,
        files,
    }
}

/// Removes orphaned internal preview caches (Office PDF, video posters, archive
/// temp extractions, CAD DXF/geometry/fastview caches) and invalidates cached
/// Spatial Log Map layouts after a file or directory is deleted.
///
/// Pass `snapshot` captured via [`snapshot_path_for_cache`] before deletion for
/// exact key matching; if `None`, falls back to best-effort lookup on `deleted_path`.
/// Never touches user files or writes inside `Log/`.
pub fn cleanup_caches_for_deleted_path(
    app_data_dir: &Path,
    deleted_path: &Path,
    project: Option<&str>,
    snapshot: Option<&CachedPathSnapshot>,
) -> CacheCleanupReport {
    let mut report = CacheCleanupReport::default();

    let fallback_entries;
    let entries: &[CachedFileSnapshot] = if let Some(snap) = snapshot {
        &snap.files
    } else {
        let abs = clean_abs(deleted_path);
        let (size, mtime_nanos) = metadata_size_mtime(&abs);
        let cad_sha1 = if is_cad_ext(&ext_lower(&abs))
            && size.unwrap_or(u64::MAX) <= MAX_CAD_HASH_BYTES
        {
            sha1_file(&abs).ok()
        } else {
            None
        };
        fallback_entries = vec![CachedFileSnapshot {
            path: abs,
            size,
            mtime_nanos,
            cad_sha1,
        }];
        &fallback_entries
    };

    for entry in entries {
        let sig = match (entry.size, entry.mtime_nanos) {
            (Some(sz), Some(mt)) => Some(preview_file_signature(&entry.path, sz, mt)),
            _ => None,
        };

        if let Some(ref s) = sig {
            let pdf_cache = office_pdf_cache_path(app_data_dir, s);
            if pdf_cache.is_file() && std::fs::remove_file(&pdf_cache).is_ok() {
                report.removed_files += 1;
            }
            let poster_cache = video_poster_cache_path(app_data_dir, s);
            if poster_cache.is_file() && std::fs::remove_file(&poster_cache).is_ok() {
                report.removed_files += 1;
            }
        }

        report.removed_dirs +=
            cleanup_archive_temp_for_file(app_data_dir, &entry.path, sig.as_deref());

        if let Some(ref sha1) = entry.cad_sha1 {
            report.removed_files += remove_cad_preview_caches(app_data_dir, sha1);
        }
    }

    report.invalidated_maps = invalidate_log_map_cache(app_data_dir, project);
    report
}

fn migrate_single_file_cache(
    app_data_dir: &Path,
    old_path: &Path,
    new_path: &Path,
    size_hint: Option<u64>,
    mtime_hint: Option<u128>,
    report: &mut CacheCleanupReport,
) {
    let (new_size, new_mtime) = metadata_size_mtime(new_path);
    let old_size = size_hint.or(new_size);
    let old_mtime = mtime_hint.or(new_mtime);
    let dst_size = new_size.or(size_hint);
    let dst_mtime = new_mtime.or(mtime_hint);

    let old_sig = match (old_size, old_mtime) {
        (Some(sz), Some(mt)) => Some(preview_file_signature(old_path, sz, mt)),
        _ => None,
    };
    let new_sig = match (dst_size, dst_mtime) {
        (Some(sz), Some(mt)) => Some(preview_file_signature(new_path, sz, mt)),
        _ => None,
    };

    if let (Some(ref os), Some(ref ns)) = (&old_sig, &new_sig) {
        if os != ns {
            // Migrate Office PDF cache
            let old_pdf = office_pdf_cache_path(app_data_dir, os);
            let new_pdf = office_pdf_cache_path(app_data_dir, ns);
            if old_pdf.is_file() {
                let _ = std::fs::remove_file(&new_pdf);
                if std::fs::rename(&old_pdf, &new_pdf).is_ok() {
                    report.migrated_files += 1;
                } else if std::fs::remove_file(&old_pdf).is_ok() {
                    report.removed_files += 1;
                }
            }

            // Migrate video poster cache
            let old_poster = video_poster_cache_path(app_data_dir, os);
            let new_poster = video_poster_cache_path(app_data_dir, ns);
            if old_poster.is_file() {
                let _ = std::fs::remove_file(&new_poster);
                if std::fs::rename(&old_poster, &new_poster).is_ok() {
                    report.migrated_files += 1;
                } else if std::fs::remove_file(&old_poster).is_ok() {
                    report.removed_files += 1;
                }
            }
        }
    }

    // Archive temp extractions are keyed by path + stem; clean stale old-path extractions.
    report.removed_dirs +=
        cleanup_archive_temp_for_file(app_data_dir, old_path, old_sig.as_deref());
}

/// Re-keys path-keyed caches (Office PDF, video posters) and cleans stale archive
/// temp directories after a file or directory is moved or renamed.
///
/// Content-addressed SHA-1 CAD caches (`cad_dxf`, `cad_geom`, `cad_fastview`)
/// and `cad_markups/<sha1>.json` are automatically preserved.
/// Invalidates Spatial Log Map caches for both `old_project` and `new_project`.
pub fn migrate_caches_for_moved_path(
    app_data_dir: &Path,
    old_path: &Path,
    new_path: &Path,
    old_project: Option<&str>,
    new_project: Option<&str>,
    old_snapshot: Option<&CachedPathSnapshot>,
) -> CacheCleanupReport {
    let mut report = CacheCleanupReport::default();
    let old_root = clean_abs(old_path);
    let new_root = clean_abs(new_path);

    if let Some(snap) = old_snapshot {
        for entry in &snap.files {
            let mapped_new = if snap.is_dir {
                match entry.path.strip_prefix(&snap.root) {
                    Ok(rel) => new_root.join(rel),
                    Err(_) => continue,
                }
            } else {
                new_root.clone()
            };
            migrate_single_file_cache(
                app_data_dir,
                &entry.path,
                &mapped_new,
                entry.size,
                entry.mtime_nanos,
                &mut report,
            );
        }
    } else if new_root.is_dir() {
        let mut count = 0usize;
        for entry in WalkDir::new(&new_root)
            .follow_links(false)
            .into_iter()
            .filter_map(|e| e.ok())
        {
            if count >= MAX_SNAPSHOT_FILES {
                break;
            }
            if !entry.file_type().is_file() {
                continue;
            }
            count += 1;
            let dst = clean_abs(entry.path());
            let Ok(rel) = dst.strip_prefix(&new_root) else {
                continue;
            };
            let src = old_root.join(rel);
            migrate_single_file_cache(app_data_dir, &src, &dst, None, None, &mut report);
        }
    } else {
        migrate_single_file_cache(app_data_dir, &old_root, &new_root, None, None, &mut report);
    }

    report.invalidated_maps += invalidate_log_map_cache(app_data_dir, old_project);
    let different_project = match (old_project, new_project) {
        (Some(a), Some(b)) => !a.eq_ignore_ascii_case(b),
        (None, Some(_)) => true,
        _ => false,
    };
    if different_project {
        report.invalidated_maps += invalidate_log_map_cache(app_data_dir, new_project);
    }

    report
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::cad::converter::sha1_file;
    use tempfile::tempdir;

    #[test]
    fn cleanup_on_delete_removes_orphaned_caches_and_invalidates_log_map() {
        let tmp = tempdir().unwrap();
        let app_data = tmp.path().join(".rasd_data");
        let log_root = tmp.path().join("Log");
        let project_dir = log_root.join("Alpha");
        std::fs::create_dir_all(&project_dir).unwrap();

        // Create a CAD file, an Office file, and an archive
        let dwg = project_dir.join("plan.dwg");
        std::fs::write(&dwg, b"AC1032-dummy-dwg-bytes").unwrap();
        let doc = project_dir.join("spec.docx");
        std::fs::write(&doc, b"dummy docx content").unwrap();
        let zip_file = project_dir.join("bundle.zip");
        std::fs::write(&zip_file, b"PK\x03\x04dummy").unwrap();

        // Snapshot before deletion
        let snap_dwg = snapshot_path_for_cache(&dwg);
        let snap_doc = snapshot_path_for_cache(&doc);
        let snap_zip = snapshot_path_for_cache(&zip_file);

        // Populate matching caches inside APP_DATA_DIR/.preview_cache
        let sha1 = sha1_file(&dwg).unwrap();
        let preview_root = app_data.join(".preview_cache");
        for (dir, name) in [
            ("cad_dxf", format!("{sha1}.dxf")),
            ("cad_geom", format!("{sha1}.rcad")),
            ("cad_fastview", format!("{sha1}.png")),
        ] {
            let p = preview_root.join(dir).join(name);
            std::fs::create_dir_all(p.parent().unwrap()).unwrap();
            std::fs::write(&p, b"cached").unwrap();
        }
        // Markups live outside .preview_cache and should be preserved for recycle-bin restores
        let markup_path = app_data.join("cad_markups").join(format!("{sha1}.json"));
        std::fs::create_dir_all(markup_path.parent().unwrap()).unwrap();
        std::fs::write(&markup_path, b"[]").unwrap();

        let doc_entry = &snap_doc.files[0];
        let doc_sig = preview_file_signature(
            &doc_entry.path,
            doc_entry.size.unwrap(),
            doc_entry.mtime_nanos.unwrap(),
        );
        let pdf_cache = office_pdf_cache_path(&app_data, &doc_sig);
        std::fs::create_dir_all(pdf_cache.parent().unwrap()).unwrap();
        std::fs::write(&pdf_cache, b"%PDF-1.4 cached").unwrap();

        let zip_entry = &snap_zip.files[0];
        let zip_sig = preview_file_signature(
            &zip_entry.path,
            zip_entry.size.unwrap(),
            zip_entry.mtime_nanos.unwrap(),
        );
        let zip_cache_dir = archive_extract_cache_dir(&app_data, &zip_entry.path, &zip_sig);
        std::fs::create_dir_all(&zip_cache_dir).unwrap();
        std::fs::write(zip_cache_dir.join("inside.txt"), b"hello").unwrap();

        let map_global = preview_root.join("log_map").join("global.json");
        std::fs::create_dir_all(map_global.parent().unwrap()).unwrap();
        std::fs::write(&map_global, b"{}").unwrap();

        // Simulate file deletions
        std::fs::remove_file(&dwg).unwrap();
        std::fs::remove_file(&doc).unwrap();
        std::fs::remove_file(&zip_file).unwrap();

        let r1 = cleanup_caches_for_deleted_path(&app_data, &dwg, Some("Alpha"), Some(&snap_dwg));
        assert_eq!(r1.removed_files, 3);
        assert!(r1.invalidated_maps >= 1);
        assert!(markup_path.is_file(), "cad_markups must be preserved");
        assert!(!map_global.exists(), "global log map cache must be invalidated");

        let r2 = cleanup_caches_for_deleted_path(&app_data, &doc, Some("Alpha"), Some(&snap_doc));
        assert_eq!(r2.removed_files, 1);
        assert!(!pdf_cache.exists());

        let r3 =
            cleanup_caches_for_deleted_path(&app_data, &zip_file, Some("Alpha"), Some(&snap_zip));
        assert_eq!(r3.removed_dirs, 1);
        assert!(!zip_cache_dir.exists());
    }

    #[test]
    fn migrate_on_move_rekeys_path_caches_and_preserves_cad_caches() {
        let tmp = tempdir().unwrap();
        let app_data = tmp.path().join(".rasd_data");
        let log_root = tmp.path().join("Log");
        let proj_a = log_root.join("Alpha");
        let proj_b = log_root.join("Beta");
        std::fs::create_dir_all(&proj_a).unwrap();
        std::fs::create_dir_all(&proj_b).unwrap();

        let old_doc = proj_a.join("report.docx");
        std::fs::write(&old_doc, b"report bytes").unwrap();
        let old_dwg = proj_a.join("site.dwg");
        std::fs::write(&old_dwg, b"dwg bytes").unwrap();

        let snap_doc = snapshot_path_for_cache(&old_doc);
        let old_entry = &snap_doc.files[0];
        let old_sig = preview_file_signature(
            &old_entry.path,
            old_entry.size.unwrap(),
            old_entry.mtime_nanos.unwrap(),
        );
        let old_pdf = office_pdf_cache_path(&app_data, &old_sig);
        let old_poster = video_poster_cache_path(&app_data, &old_sig);
        std::fs::create_dir_all(old_pdf.parent().unwrap()).unwrap();
        std::fs::create_dir_all(old_poster.parent().unwrap()).unwrap();
        std::fs::write(&old_pdf, b"%PDF-1.7 migrated").unwrap();
        std::fs::write(&old_poster, b"\xff\xd8\xff\xe0poster").unwrap();

        let dwg_sha1 = sha1_file(&old_dwg).unwrap();
        let cad_geom = app_data
            .join(".preview_cache")
            .join("cad_geom")
            .join(format!("{dwg_sha1}.rcad"));
        std::fs::create_dir_all(cad_geom.parent().unwrap()).unwrap();
        std::fs::write(&cad_geom, b"RCAD").unwrap();

        // Move both files to Beta
        let new_doc = proj_b.join("report_final.docx");
        std::fs::rename(&old_doc, &new_doc).unwrap();
        let new_dwg = proj_b.join("site_v2.dwg");
        std::fs::rename(&old_dwg, &new_dwg).unwrap();

        let report_doc = migrate_caches_for_moved_path(
            &app_data,
            &old_doc,
            &new_doc,
            Some("Alpha"),
            Some("Beta"),
            Some(&snap_doc),
        );
        assert_eq!(report_doc.migrated_files, 2);
        assert!(!old_pdf.exists());
        assert!(!old_poster.exists());

        let (sz, mt) = metadata_size_mtime(&new_doc);
        let new_sig = preview_file_signature(&new_doc, sz.unwrap(), mt.unwrap());
        assert!(office_pdf_cache_path(&app_data, &new_sig).is_file());
        assert!(video_poster_cache_path(&app_data, &new_sig).is_file());

        // CAD content-addressed cache stays intact on rename/move
        let report_dwg = migrate_caches_for_moved_path(
            &app_data,
            &old_dwg,
            &new_dwg,
            Some("Alpha"),
            Some("Beta"),
            None,
        );
        assert_eq!(report_dwg.removed_files, 0);
        assert!(cad_geom.is_file(), "SHA-1 CAD cache must remain intact on move");
    }
}
