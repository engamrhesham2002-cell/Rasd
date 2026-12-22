//! High-precision `f64` CAD engine for RASD.
//!
//! The engine is 100% OS-agnostic: platform specifics (DWG converter discovery,
//! shell thumbnails, printing, opening in AutoCAD) are passed in by the caller
//! or live in `src-tauri`. All caches/markups/exports stay inside `APP_DATA_DIR`.

pub mod cache;
pub mod converter;
pub mod export;
pub mod geometry;
pub mod markups;
pub mod model;
pub mod osnap;
pub mod parser;
pub mod pdf;
pub mod preview;
pub mod qs;
pub mod text_shape;

use crate::cad::cache::{
    clear_file_cache, dxf_cache_path, geom_cache_path, prune_cad_cache, read_geom_cache,
    write_bytes_atomic, write_geom_cache,
};
use crate::cad::converter::{
    convert_dwg_to_dxf, find_converter, sha1_file, ConverterKind,
};
use crate::cad::geometry::{simplify_polyline, Pt};
use crate::cad::model::{CadDocument, GeomKind, ViewportRequest};
use crate::cad::parser::parse_dxf_bytes_with_source;
use crate::config::{read_config_string, AppPaths};
use std::path::{Path, PathBuf};
use thiserror::Error;

pub const CAD_VIEWPORT_MAGIC: &[u8; 4] = b"RASD";
pub const CAD_VIEWPORT_VERSION: u32 = 2;
pub const CAD_BUFFER_HEADER_BYTES: usize = 40;
/// Visual-importance primitive cap per interactive LOD frame (zoomed-in views stay 100% full detail).
pub const VIEWPORT_LOD_MAX_PRIMITIVES: usize = 40_000;
pub const DEFAULT_CAD_CACHE_MAX_BYTES: u64 = 512 * 1024 * 1024;
pub const CONFIG_CAD_CACHE_MAX_BYTES: &str = "cad_cache_max_bytes";
/// Monochrome viewport color packed as `0x00RRGGBB` (`#E6EDF7`).
pub const MONOCHROME_RGB: u32 = 0x00E6EDF7;

#[derive(Debug, Error)]
pub enum CadError {
    #[error("No DWG converter is configured or detected.")]
    MissingConverter,
    #[error("Unsupported CAD input: {0}")]
    Unsupported(String),
    #[error("CAD operation cancelled.")]
    Cancelled,
    #[error("CAD conversion timed out after {0}s.")]
    Timeout(u64),
    #[error("CAD conversion failed: {0}")]
    ConversionFailed(String),
    #[error("Invalid CAD input: {0}")]
    InvalidInput(String),
    #[error("CAD I/O error: {0}")]
    Io(String),
}

impl From<std::io::Error> for CadError {
    fn from(e: std::io::Error) -> Self {
        CadError::Io(e.to_string())
    }
}

impl From<crate::CoreError> for CadError {
    fn from(e: crate::CoreError) -> Self {
        CadError::Io(e.to_string())
    }
}

fn cad_cache_max_bytes(paths: &AppPaths) -> u64 {
    read_config_string(&paths.config_file, CONFIG_CAD_CACHE_MAX_BYTES)
        .and_then(|s| s.trim().parse::<u64>().ok())
        .filter(|n| *n >= 4 * 1024 * 1024)
        .unwrap_or(DEFAULT_CAD_CACHE_MAX_BYTES)
}

/// Loads a DXF/DWG drawing into the `f64` model.
///
/// * Geometry cache hit (`.preview_cache/cad_geom/<sha1>.rcad`) returns instantly
///   unless `force_reload` is set.
/// * DXF: reads the source, snapshots it into `.preview_cache/cad_dxf/<sha1>.dxf`,
///   parses and stores the binary geometry cache.
/// * DWG: converts through a temporary copy with the configured/detected
///   converter, parses the cached DXF and stores the geometry cache.
/// * The cache is pruned to `cad_cache_max_bytes` (default 512 MiB) afterwards.
pub fn load_document(
    path: &Path,
    paths: &AppPaths,
    detected: Option<PathBuf>,
    force_reload: bool,
) -> Result<CadDocument, CadError> {
    if !path.is_file() {
        return Err(CadError::Io(format!(
            "drawing not found: {}",
            path.display()
        )));
    }
    let canonical = std::fs::canonicalize(path).unwrap_or_else(|_| path.to_path_buf());
    let ext = canonical
        .extension()
        .map(|e| e.to_string_lossy().to_ascii_lowercase())
        .unwrap_or_default();
    if ext != "dxf" && ext != "dwg" {
        return Err(CadError::Unsupported(format!(
            "unsupported CAD format: .{ext}"
        )));
    }
    let name = canonical
        .file_name()
        .map(|n| n.to_string_lossy().to_string())
        .unwrap_or_else(|| "drawing".to_string());
    let sha = sha1_file(&canonical)?;

    if !force_reload {
        if let Some(geom) = read_geom_cache(paths, &sha) {
            let dxf = Some(dxf_cache_path(paths, &sha));
            return Ok(CadDocument::new(canonical, geom, None, dxf, true));
        }
    }

    let (geom, converter_used, dxf_path) = if ext == "dxf" {
        let bytes = std::fs::read(&canonical)
            .map_err(|e| CadError::Io(format!("cannot read DXF: {e}")))?;
        let dxf_cache = dxf_cache_path(paths, &sha);
        if let Some(parent) = dxf_cache.parent() {
            let _ = std::fs::create_dir_all(parent);
        }
        let _ = write_bytes_atomic(&dxf_cache, &bytes);
        let geom = parse_dxf_bytes_with_source(&bytes, &name, "dxf", &sha, canonical.parent())?;
        (geom, None, Some(dxf_cache))
    } else {
        let converter_label = find_converter(paths, detected.clone())
            .map(|p| ConverterKind::detect(&p).label().to_string());
        let dxf = convert_dwg_to_dxf(&canonical, paths, detected)?;
        let bytes = std::fs::read(&dxf)
            .map_err(|e| CadError::Io(format!("cannot read converted DXF: {e}")))?;
        let geom = parse_dxf_bytes_with_source(&bytes, &name, "dwg", &sha, canonical.parent())?;
        (geom, converter_label, Some(dxf))
    };

    let _ = write_geom_cache(paths, &geom);
    prune_cad_cache(paths, cad_cache_max_bytes(paths));
    Ok(CadDocument::new(canonical, geom, converter_used, dxf_path, false))
}

/// Pre-warms the geometry cache for a drawing without keeping it in memory.
/// Returns the parsed entity count.
pub fn warm_document(
    path: &Path,
    paths: &AppPaths,
    detected: Option<PathBuf>,
) -> Result<u32, CadError> {
    let doc = load_document(path, paths, detected, false)?;
    Ok(doc.geom.entities.len() as u32)
}

/// Removes cached conversion/geometry bytes for a source file ("Clear Cache &
/// Reload"). The caller reloads with `force_reload = true`.
pub fn clear_document_cache(paths: &AppPaths, sha1: &str) -> usize {
    let removed = clear_file_cache(paths, sha1);
    let fast = preview::fast_view_cache_path(paths, sha1);
    let mut count = removed;
    if std::fs::remove_file(fast).is_ok() {
        count += 1;
    }
    count
}

/// Returns the cached geometry file path for `sha1` (used by diagnostics/tests).
pub fn geometry_cache_file(paths: &AppPaths, sha1: &str) -> PathBuf {
    geom_cache_path(paths, sha1)
}

// ---------------------------------------------------------------------------
// Viewport binary buffer (FLAT, little-endian, origin-shifted)
// ---------------------------------------------------------------------------

fn pack_color(rgb: [u8; 3], monochrome: bool) -> u32 {
    if monochrome {
        return MONOCHROME_RGB;
    }
    ((rgb[0] as u32) << 16) | ((rgb[1] as u32) << 8) | (rgb[2] as u32)
}

fn empty_viewport_buffer(origin_x: f64, origin_y: f64) -> Vec<u8> {
    let mut out = Vec::with_capacity(CAD_BUFFER_HEADER_BYTES);
    out.extend_from_slice(CAD_VIEWPORT_MAGIC);
    out.extend_from_slice(&CAD_VIEWPORT_VERSION.to_le_bytes());
    out.extend_from_slice(&origin_x.to_le_bytes());
    out.extend_from_slice(&origin_y.to_le_bytes());
    for _ in 0..4 {
        out.extend_from_slice(&0u32.to_le_bytes());
    }
    out
}

/// Single-pass O(N) screen-space radial vertex decimator.
/// Reuses `out` across polylines to avoid per-entity heap allocations while
/// collapsing vertices closer than `min_step` world units (~0.9 px).
fn decimate_screen_polyline(pts: &[Pt], closed: bool, min_step: f64, out: &mut Vec<Pt>) {
    out.clear();
    if pts.len() <= 2 || !min_step.is_finite() || min_step <= 0.0 {
        out.extend_from_slice(pts);
        return;
    }
    let min_sq = min_step * min_step;
    let mut last = pts[0];
    out.push(last);
    let end = pts.len() - 1;
    for &p in &pts[1..end] {
        let dx = p[0] - last[0];
        let dy = p[1] - last[1];
        if dx * dx + dy * dy >= min_sq {
            out.push(p);
            last = p;
        }
    }
    let tail = pts[end];
    if !closed || out.len() < 2 {
        out.push(tail);
    } else {
        let dx = tail[0] - last[0];
        let dy = tail[1] - last[1];
        if dx * dx + dy * dy >= min_sq || out.len() < 3 {
            out.push(tail);
        }
    }
}

/// Builds the flat binary buffer consumed by the 60 fps viewer canvas.
///
/// Layout (little-endian):
/// ```text
/// "RASD" | u32 version=2 | f64 origin_x | f64 origin_y
/// | u32 polyline_count | u32 shape_count | u32 point_count | u32 text_count
/// polylines: [u32 flags(bit0 closed, bit1 filled) | u32 0x00RRGGBB | u32 npts
///             | npts * (f32 x, f32 y)]
/// shapes:    [u32 color | f32 cx | f32 cy | f32 r | f32 start_rad | f32 sweep_rad]
/// points:    [u32 color | f32 x | f32 y]
/// texts:     [u32 color | f32 x | f32 y | f32 height | f32 rotation_rad
///             | u32 align (bits 0..8 h_align, bits 8..16 v_align)
///             | u32 byte_len | UTF-8 bytes]
/// ```
/// All coordinates are relative to the viewport center (`origin_x`, `origin_y`).
pub fn viewport_buffer(doc: &CadDocument, req: &ViewportRequest) -> Vec<u8> {
    let b = &req.bounds;
    let min_x = b.min_x.min(b.max_x);
    let max_x = b.max_x.max(b.min_x);
    let min_y = b.min_y.min(b.max_y);
    let max_y = b.max_y.max(b.min_y);
    if !(min_x.is_finite() && min_y.is_finite() && max_x.is_finite() && max_y.is_finite())
        || max_x <= min_x
        || max_y <= min_y
    {
        return empty_viewport_buffer(0.0, 0.0);
    }
    let origin_x = (min_x + max_x) * 0.5;
    let origin_y = (min_y + max_y) * 0.5;
    let space_idx = req
        .space
        .as_deref()
        .and_then(|s| doc.space_index(s))
        .unwrap_or(0);
    let mask: Vec<bool> = match &req.visible_layers {
        None => doc.geom.layers.iter().map(|l| l.visible).collect(),
        Some(names) => doc.visible_layer_mask(names),
    };
    if !mask.iter().any(|v| *v) {
        return empty_viewport_buffer(origin_x, origin_y);
    }

    let pixel_world = match (req.viewport_w, req.viewport_h) {
        (Some(vw), Some(vh)) if vw.is_finite() && vh.is_finite() && vw > 1.0 && vh > 1.0 => {
            ((max_x - min_x) / vw).max((max_y - min_y) / vh)
        }
        _ if req.units_per_px.is_finite() && req.units_per_px > 0.0 => req.units_per_px,
        _ => ((max_x - min_x) / 1400.0).max((max_y - min_y) / 900.0),
    };
    let min_diag = if req.lod {
        (pixel_world * 0.75) as f32
    } else {
        0.0
    };
    let decimate_step = if req.lod { pixel_world * 0.9 } else { 0.0 };
    let rdp_tol = if req.lod { pixel_world * 0.75 } else { 0.0 };

    let aabb = rstar::AABB::from_corners([min_x, min_y], [max_x, max_y]);
    let mut candidates: Vec<(u32, f32)> = doc
        .index
        .locate_in_envelope_intersecting(&aabb)
        .filter(|item| item.space == space_idx as u32)
        .filter(|item| mask.get(item.layer as usize).copied().unwrap_or(false))
        .filter(|item| !req.lod || item.diag >= min_diag)
        .map(|item| (item.id, item.diag))
        .collect();

    if req.lod && candidates.len() > VIEWPORT_LOD_MAX_PRIMITIVES {
        // O(N) partial selection keeping the largest / most visually significant geometry.
        candidates.select_nth_unstable_by(VIEWPORT_LOD_MAX_PRIMITIVES, |a, b| {
            b.1.total_cmp(&a.1)
        });
        candidates.truncate(VIEWPORT_LOD_MAX_PRIMITIVES);
    }
    candidates.sort_unstable_by_key(|c| c.0);

    let est = candidates.len();
    let mut polylines: Vec<u8> = Vec::with_capacity(est.saturating_mul(28));
    let mut shapes: Vec<u8> = Vec::with_capacity(est.min(4096) * 24);
    let mut points: Vec<u8> = Vec::new();
    let mut texts: Vec<u8> = Vec::new();
    let mut scratch_pts: Vec<Pt> = Vec::with_capacity(64);
    let (mut n_poly, mut n_shape, mut n_point, mut n_text) = (0u32, 0u32, 0u32, 0u32);

    for (id, _diag) in candidates {
        let Some(e) = doc.geom.entities.get(id as usize) else {
            continue;
        };
        let color = pack_color(e.color, req.monochrome);
        match &e.kind {
            GeomKind::Polyline { pts, closed, filled } => {
                if pts.len() < 2 {
                    continue;
                }
                let simplified: Vec<Pt>;
                let use_pts: &[Pt] = if req.lod && pts.len() > 2 {
                    decimate_screen_polyline(pts, *closed, decimate_step, &mut scratch_pts);
                    if scratch_pts.len() > 2 && scratch_pts.len() <= 4096 {
                        simplified = simplify_polyline(&scratch_pts, rdp_tol);
                        if simplified.len() >= 2 {
                            &simplified
                        } else {
                            &scratch_pts
                        }
                    } else {
                        &scratch_pts
                    }
                } else {
                    pts.as_slice()
                };
                if use_pts.len() < 2 {
                    continue;
                }
                let flags = (if *closed { 1u32 } else { 0 }) | (if *filled { 2u32 } else { 0 });
                n_poly += 1;
                polylines.extend_from_slice(&flags.to_le_bytes());
                polylines.extend_from_slice(&color.to_le_bytes());
                polylines.extend_from_slice(&(use_pts.len() as u32).to_le_bytes());
                for p in use_pts {
                    polylines.extend_from_slice(&((p[0] - origin_x) as f32).to_le_bytes());
                    polylines.extend_from_slice(&((p[1] - origin_y) as f32).to_le_bytes());
                }
            }
            GeomKind::Circle { cx, cy, r } => {
                if !r.is_finite() || *r <= 0.0 {
                    continue;
                }
                n_shape += 1;
                shapes.extend_from_slice(&color.to_le_bytes());
                shapes.extend_from_slice(&((*cx - origin_x) as f32).to_le_bytes());
                shapes.extend_from_slice(&((*cy - origin_y) as f32).to_le_bytes());
                shapes.extend_from_slice(&(*r as f32).to_le_bytes());
                shapes.extend_from_slice(&0.0f32.to_le_bytes());
                shapes.extend_from_slice(&std::f32::consts::TAU.to_le_bytes());
            }
            GeomKind::Arc {
                cx,
                cy,
                r,
                start_deg,
                end_deg,
            } => {
                if !r.is_finite() || *r <= 0.0 {
                    continue;
                }
                let mut sweep = (*end_deg - *start_deg).rem_euclid(360.0).to_radians() as f32;
                if sweep <= 1e-7 {
                    sweep = std::f32::consts::TAU;
                }
                n_shape += 1;
                shapes.extend_from_slice(&color.to_le_bytes());
                shapes.extend_from_slice(&((*cx - origin_x) as f32).to_le_bytes());
                shapes.extend_from_slice(&((*cy - origin_y) as f32).to_le_bytes());
                shapes.extend_from_slice(&(*r as f32).to_le_bytes());
                shapes.extend_from_slice(&(start_deg.to_radians() as f32).to_le_bytes());
                shapes.extend_from_slice(&sweep.to_le_bytes());
            }
            GeomKind::Point { x, y } => {
                n_point += 1;
                points.extend_from_slice(&color.to_le_bytes());
                points.extend_from_slice(&((*x - origin_x) as f32).to_le_bytes());
                points.extend_from_slice(&((*y - origin_y) as f32).to_le_bytes());
            }
            GeomKind::Text {
                x,
                y,
                height,
                rotation_deg,
                text,
                h_align,
                v_align,
            } => {
                if !req.show_text {
                    continue;
                }
                if req.lod && (*height / pixel_world) < 4.0 {
                    continue;
                }
                // Bound the payload to 4 KiB on a UTF-8 char boundary.
                let mut slice = text.as_str();
                if slice.len() > 4096 {
                    let mut cut = 4096;
                    while cut > 0 && !slice.is_char_boundary(cut) {
                        cut -= 1;
                    }
                    slice = &slice[..cut];
                }
                if slice.is_empty() {
                    continue;
                }
                let align: u32 = (*h_align as u32) | ((*v_align as u32) << 8);
                n_text += 1;
                texts.extend_from_slice(&color.to_le_bytes());
                texts.extend_from_slice(&((*x - origin_x) as f32).to_le_bytes());
                texts.extend_from_slice(&((*y - origin_y) as f32).to_le_bytes());
                texts.extend_from_slice(&(*height as f32).to_le_bytes());
                texts.extend_from_slice(&(rotation_deg.to_radians() as f32).to_le_bytes());
                texts.extend_from_slice(&align.to_le_bytes());
                texts.extend_from_slice(&(slice.len() as u32).to_le_bytes());
                texts.extend_from_slice(slice.as_bytes());
            }
        }
    }

    let mut out = Vec::with_capacity(
        CAD_BUFFER_HEADER_BYTES + polylines.len() + shapes.len() + points.len() + texts.len(),
    );
    out.extend_from_slice(CAD_VIEWPORT_MAGIC);
    out.extend_from_slice(&CAD_VIEWPORT_VERSION.to_le_bytes());
    out.extend_from_slice(&origin_x.to_le_bytes());
    out.extend_from_slice(&origin_y.to_le_bytes());
    out.extend_from_slice(&n_poly.to_le_bytes());
    out.extend_from_slice(&n_shape.to_le_bytes());
    out.extend_from_slice(&n_point.to_le_bytes());
    out.extend_from_slice(&n_text.to_le_bytes());
    out.extend_from_slice(&polylines);
    out.extend_from_slice(&shapes);
    out.extend_from_slice(&points);
    out.extend_from_slice(&texts);
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::cad::cache::read_geom_cache;
    use crate::cad::geometry::aci_to_rgb;
    use crate::cad::model::WorldBounds;
    use crate::cad::parser::parse_dxf_str;
    use crate::config::AppPaths;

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

    const SAMPLE_DXF: &str = "0\nSECTION\n2\nTABLES\n0\nLAYER\n2\nA-WALL\n70\n0\n62\n3\n0\nLAYER\n2\nA-ANNO\n70\n0\n62\n1\n0\nENDTAB\n0\nENDSEC\n0\nSECTION\n2\nENTITIES\n0\nLINE\n8\nA-WALL\n10\n0\n20\n0\n11\n10\n21\n0\n0\nCIRCLE\n8\nA-ANNO\n10\n100\n20\n100\n40\n5\n0\nTEXT\n8\nA-ANNO\n10\n200\n20\n200\n40\n2.5\n1\nGF-101\n0\nENDSEC\n0\nEOF\n";

    fn sample_doc() -> CadDocument {
        let geom = parse_dxf_str(SAMPLE_DXF, "sample.dxf", "dxf", "sha-viewport").unwrap();
        CadDocument::new(
            PathBuf::from("C:/tmp/sample.dxf"),
            geom,
            None,
            None,
            false,
        )
    }

    fn rd_u32(buf: &[u8], off: usize) -> u32 {
        u32::from_le_bytes([buf[off], buf[off + 1], buf[off + 2], buf[off + 3]])
    }
    fn rd_f32(buf: &[u8], off: usize) -> f32 {
        f32::from_le_bytes([buf[off], buf[off + 1], buf[off + 2], buf[off + 3]])
    }
    fn rd_f64(buf: &[u8], off: usize) -> f64 {
        let mut a = [0u8; 8];
        a.copy_from_slice(&buf[off..off + 8]);
        f64::from_le_bytes(a)
    }
    fn pack(rgb: [u8; 3]) -> u32 {
        ((rgb[0] as u32) << 16) | ((rgb[1] as u32) << 8) | rgb[2] as u32
    }

    fn req(min_x: f64, min_y: f64, max_x: f64, max_y: f64) -> ViewportRequest {
        ViewportRequest {
            space: Some("Model".into()),
            bounds: WorldBounds {
                min_x,
                min_y,
                max_x,
                max_y,
            },
            visible_layers: None,
            monochrome: false,
            show_text: true,
            lod: false,
            units_per_px: 1.0,
            viewport_w: None,
            viewport_h: None,
        }
    }

    #[test]
    fn viewport_buffer_header_origin_relative_coords_and_colors() {
        let doc = sample_doc();
        // Use explicit visible list including both layers (A-WALL + A-ANNO are on by default).
        let buffer = viewport_buffer(&doc, &req(-10.0, -10.0, 300.0, 300.0));
        assert_eq!(&buffer[0..4], b"RASD");
        assert_eq!(rd_u32(&buffer, 4), CAD_VIEWPORT_VERSION);
        assert_eq!(rd_f64(&buffer, 8), 145.0);
        assert_eq!(rd_f64(&buffer, 16), 145.0);
        let counts: Vec<u32> = (0..4).map(|i| rd_u32(&buffer, 24 + i * 4)).collect();
        assert_eq!(counts, vec![1, 1, 0, 1], "polyline, circle, no points, text");

        // Polyline: flags, color, npts, relative endpoints.
        let mut off = CAD_BUFFER_HEADER_BYTES;
        assert_eq!(rd_u32(&buffer, off), 0); // open, not filled
        assert_eq!(rd_u32(&buffer, off + 4), pack(aci_to_rgb(3)));
        assert_eq!(rd_u32(&buffer, off + 8), 2);
        assert!((rd_f32(&buffer, off + 12) - (-145.0)).abs() < 1e-3);
        assert!((rd_f32(&buffer, off + 16) - (-145.0)).abs() < 1e-3);
        assert!((rd_f32(&buffer, off + 20) - (-135.0)).abs() < 1e-3);
        assert!((rd_f32(&buffer, off + 24) - (-145.0)).abs() < 1e-3);
        off += 12 + 2 * 8;

        // Circle: color, center, radius, start, sweep.
        assert_eq!(rd_u32(&buffer, off), pack(aci_to_rgb(1)));
        assert!((rd_f32(&buffer, off + 4) - (100.0 - 145.0)).abs() < 1e-3);
        assert!((rd_f32(&buffer, off + 8) - (100.0 - 145.0)).abs() < 1e-3);
        assert!((rd_f32(&buffer, off + 12) - 5.0).abs() < 1e-3);
        assert_eq!(rd_f32(&buffer, off + 16), 0.0);
        assert!((rd_f32(&buffer, off + 20) - std::f32::consts::TAU).abs() < 1e-5);
        off += 24;

        // Text: color, position, height, rotation, align, byte len, UTF-8 bytes.
        assert_eq!(rd_u32(&buffer, off), pack(aci_to_rgb(1)));
        assert!((rd_f32(&buffer, off + 4) - (200.0 - 145.0)).abs() < 1e-3);
        assert!((rd_f32(&buffer, off + 8) - (200.0 - 145.0)).abs() < 1e-3);
        assert!((rd_f32(&buffer, off + 12) - 2.5).abs() < 1e-4);
        assert_eq!(rd_f32(&buffer, off + 16), 0.0);
        assert_eq!(rd_u32(&buffer, off + 20), 0); // Left + Baseline
        let len = rd_u32(&buffer, off + 24) as usize;
        assert_eq!(&buffer[off + 28..off + 28 + len], b"GF-101");
        assert_eq!(off + 28 + len, buffer.len());
    }

    #[test]
    fn viewport_culling_visibility_toggles_and_monochrome() {
        let doc = sample_doc();
        // Culling: only the LINE overlaps this viewport.
        let left = viewport_buffer(&doc, &req(-5.0, -5.0, 50.0, 50.0));
        let c_left: Vec<u32> = (0..4).map(|i| rd_u32(&left, 24 + i * 4)).collect();
        assert_eq!(c_left, vec![1, 0, 0, 0]);
        assert_eq!(rd_f64(&left, 8), 22.5);
        // Culling: only circle + text overlap this one.
        let right = viewport_buffer(&doc, &req(90.0, 90.0, 210.0, 210.0));
        let c_right: Vec<u32> = (0..4).map(|i| rd_u32(&right, 24 + i * 4)).collect();
        assert_eq!(c_right, vec![0, 1, 0, 1]);

        // Monochrome packs the fixed viewport mono color for every entity.
        let mut mono_req = req(-10.0, -10.0, 300.0, 300.0);
        mono_req.monochrome = true;
        let mono = viewport_buffer(&doc, &mono_req);
        assert_eq!(rd_u32(&mono, CAD_BUFFER_HEADER_BYTES + 4), MONOCHROME_RGB);
        assert_eq!(MONOCHROME_RGB, 0x00E6EDF7);
        let shape_off = CAD_BUFFER_HEADER_BYTES + 12 + 2 * 8;
        assert_eq!(rd_u32(&mono, shape_off), MONOCHROME_RGB);

        // show_text = false drops texts.
        let mut no_text = req(-10.0, -10.0, 300.0, 300.0);
        no_text.show_text = false;
        let buf = viewport_buffer(&doc, &no_text);
        assert_eq!(rd_u32(&buf, 36), 0);
        assert_eq!(rd_u32(&buf, 24), 1);

        // Explicit visible list: only A-ANNO => circle + text but no line.
        let mut anno_only = req(-10.0, -10.0, 300.0, 300.0);
        anno_only.visible_layers = Some(vec!["a-anno".into()]);
        let buf = viewport_buffer(&doc, &anno_only);
        let counts: Vec<u32> = (0..4).map(|i| rd_u32(&buf, 24 + i * 4)).collect();
        assert_eq!(counts, vec![0, 1, 0, 1], "layer names are case-insensitive");

        // Empty visible list means nothing is drawn (hide-all), but origin is kept.
        let mut hide_all = req(-10.0, -10.0, 300.0, 300.0);
        hide_all.visible_layers = Some(vec![]);
        let buf = viewport_buffer(&doc, &hide_all);
        assert_eq!(buf.len(), CAD_BUFFER_HEADER_BYTES);
        assert_eq!(rd_f64(&buf, 8), 145.0);
        assert_eq!(&buf[0..4], b"RASD");

        // Swapped bounds are normalized (min/max swap) rather than dropped; NaN yields empty.
        let swapped = viewport_buffer(&doc, &req(10.0, 10.0, -10.0, -10.0));
        assert_eq!(rd_u32(&swapped, 24), 1, "LINE overlaps normalized [-10,10] bounds");
        let bad = viewport_buffer(&doc, &req(f64::NAN, 0.0, 10.0, 10.0));
        assert_eq!(bad.len(), CAD_BUFFER_HEADER_BYTES);
        assert_eq!(rd_u32(&bad, 24), 0);
    }

    #[test]
    fn viewport_lod_simplifies_dense_polylines() {
        // 9 vertices with sub-pixel zig-zag jitter (amplitude 0.1 units).
        let mut s = String::from("0\nSECTION\n2\nENTITIES\n0\nLWPOLYLINE\n8\n0\n90\n9\n70\n0\n");
        for i in 0..9 {
            let x = i as f64 * 10.0;
            let y = if i % 2 == 0 { 0.0 } else { 0.1 };
            s.push_str(&format!("10\n{x}\n20\n{y}\n"));
        }
        s.push_str("0\nENDSEC\n0\nEOF\n");
        let geom = parse_dxf_str(&s, "lod.dxf", "dxf", "sha-lod").unwrap();
        let doc = CadDocument::new(PathBuf::from("C:/tmp/lod.dxf"), geom, None, None, false);

        let mut full = req(-5.0, -5.0, 100.0, 20.0);
        full.lod = false;
        let buf = viewport_buffer(&doc, &full);
        assert_eq!(rd_u32(&buf, 24), 1);
        assert_eq!(rd_u32(&buf, CAD_BUFFER_HEADER_BYTES + 8), 9);

        let mut lod = req(-5.0, -5.0, 100.0, 20.0);
        lod.lod = true;
        lod.units_per_px = 1.0; // tolerance 0.75 units > 0.1 jitter => collapse to 2 endpoints
        let buf = viewport_buffer(&doc, &lod);
        assert_eq!(rd_u32(&buf, 24), 1);
        let npts = rd_u32(&buf, CAD_BUFFER_HEADER_BYTES + 8);
        assert_eq!(npts, 2, "simplified polyline should keep only both endpoints");
        // Bounds are x -5..100 / y -5..20 => origin (47.5, 7.5); endpoints are (0,0) and (80,0).
        assert!((rd_f64(&buf, 8) - 47.5).abs() < 1e-9 && (rd_f64(&buf, 16) - 7.5).abs() < 1e-9);
        assert!((rd_f32(&buf, CAD_BUFFER_HEADER_BYTES + 12) - (-47.5)).abs() < 1e-3);
        assert!((rd_f32(&buf, CAD_BUFFER_HEADER_BYTES + 16) - (-7.5)).abs() < 1e-3);
        assert!((rd_f32(&buf, CAD_BUFFER_HEADER_BYTES + 20) - 32.5).abs() < 1e-3);
        assert!((rd_f32(&buf, CAD_BUFFER_HEADER_BYTES + 24) - (-7.5)).abs() < 1e-3);
    }

    #[test]
    fn load_document_parses_dxf_caches_geometry_and_force_reloads() {
        let (tmp, paths) = temp_paths();
        let dxf = tmp.path().join("sample.dxf");
        std::fs::write(&dxf, SAMPLE_DXF).unwrap();

        let doc = load_document(&dxf, &paths, None, false).unwrap();
        assert!(!doc.from_cache);
        assert_eq!(doc.geom.entities.len(), 3);
        // Layers: implicit "0" (always present) + A-WALL + A-ANNO.
        assert_eq!(doc.geom.layers.len(), 3);
        assert!(doc.geom.layers.iter().any(|l| l.name == "0"));
        assert!(doc.path.is_absolute());
        let sha = doc.geom.sha1.clone();
        assert!(geometry_cache_file(&paths, &sha).starts_with(&paths.preview_cache_dir));
        assert!(geometry_cache_file(&paths, &sha).is_file());
        assert!(dxf_cache_path(&paths, &sha).is_file());
        assert_eq!(warm_document(&dxf, &paths, None).unwrap(), 3);

        let cached = load_document(&dxf, &paths, None, false).unwrap();
        assert!(cached.from_cache);
        assert_eq!(cached.geom.entities.len(), 3);
        assert_eq!(cached.to_dto().entity_count, 3);

        let fresh = load_document(&dxf, &paths, None, true).unwrap();
        assert!(!fresh.from_cache);
        assert_eq!(fresh.geom.entities.len(), 3);

        // Clear cache & reload: geometry + dxf cache files are removed.
        assert!(clear_document_cache(&paths, &sha) >= 2);
        assert!(!geometry_cache_file(&paths, &sha).is_file());
        assert!(read_geom_cache(&paths, &sha).is_none());
        assert!(!load_document(&dxf, &paths, None, false).unwrap().from_cache);

        // Unsupported / missing inputs fail honestly.
        let txt = tmp.path().join("notes.txt");
        std::fs::write(&txt, "hello").unwrap();
        assert!(matches!(
            load_document(&txt, &paths, None, false),
            Err(CadError::Unsupported(_))
        ));
        assert!(matches!(
            load_document(&tmp.path().join("missing.dxf"), &paths, None, false),
            Err(CadError::Io(_))
        ));
        // Nothing is ever written into the user's LOG tree.
        assert!(!tmp.path().join("Log").exists());
    }

    #[test]
    fn viewport_buffer_preserves_submillimeter_precision_on_utm_coordinates() {
        let dxf = "0\nSECTION\n2\nENTITIES\n0\nLINE\n8\n0\n10\n500000.1234\n20\n3100000.4567\n11\n500000.6234\n21\n3100000.9567\n0\nENDSEC\n0\nEOF\n";
        let geom = parse_dxf_str(dxf, "utm.dxf", "dxf", "utm-sha1").unwrap();
        let doc = CadDocument::new(PathBuf::from("utm.dxf"), geom, None, None, false);
        let req = ViewportRequest {
            space: Some("Model".into()),
            bounds: WorldBounds {
                min_x: 500_000.0,
                min_y: 3_100_000.0,
                max_x: 500_001.0,
                max_y: 3_100_001.0,
            },
            visible_layers: None,
            monochrome: false,
            show_text: false,
            lod: false,
            units_per_px: 0.001,
            viewport_w: None,
            viewport_h: None,
        };
        let buf = viewport_buffer(&doc, &req);
        // Header is 40 bytes; first polyline starts with flags(4) + color(4) + npts(4) = 12 bytes.
        let x0 = f32::from_le_bytes(buf[52..56].try_into().unwrap());
        let y0 = f32::from_le_bytes(buf[56..60].try_into().unwrap());
        // origin = (500000.5, 3100000.5) => expected dx = -0.3766, dy = -0.0433
        assert!((x0 - (-0.3766_f32)).abs() < 1e-4, "UTM x precision lost: {x0}");
        assert!((y0 - (-0.0433_f32)).abs() < 1e-4, "UTM y precision lost: {y0}");
    }

    #[test]
    fn viewport_lod_culls_subpixel_decimates_and_caps_budget_fast() {
        use crate::cad::model::{CadEntity, CadGeomData, CadLayer, CadSpace};

        // 1) Sub-pixel culling + dense 500-vertex curve decimation + visual-importance budget.
        let mut entities = Vec::with_capacity(60_000);
        // 50,000 tiny sub-pixel entities (0.2 x 0.2 units) inside a 10,000 x 10,000 world
        for i in 0..50_000usize {
            let x = (i % 500) as f64 * 20.0;
            let y = (i / 500) as f64 * 20.0;
            entities.push(CadEntity {
                space: 0,
                layer: 0,
                color: [16, 185, 129],
                kind: GeomKind::Polyline {
                    pts: vec![[x, y], [x + 0.2, y + 0.2]],
                    closed: false,
                    filled: false,
                },
                bbox: [x, y, x + 0.2, y + 0.2],
                block_inst: crate::cad::model::NO_BLOCK_INST,
            });
        }
        // 2,000 major road lines (200 units long)
        for i in 0..2_000usize {
            let y = i as f64 * 5.0;
            entities.push(CadEntity {
                space: 0,
                layer: 0,
                color: [56, 189, 248],
                kind: GeomKind::Polyline {
                    pts: vec![[0.0, y], [200.0, y]],
                    closed: false,
                    filled: false,
                },
                bbox: [0.0, y, 200.0, y],
                block_inst: crate::cad::model::NO_BLOCK_INST,
            });
        }
        // 1 dense 500-vertex curve spanning 80 units (~8 px at 10 units/px)
        let dense_pts: Vec<Pt> = (0..500)
            .map(|i| {
                let t = i as f64 / 499.0;
                [t * 80.0, (t * std::f64::consts::PI).sin() * 20.0]
            })
            .collect();
        entities.push(CadEntity {
            space: 0,
            layer: 0,
            color: [250, 204, 21],
            kind: GeomKind::Polyline {
                pts: dense_pts,
                closed: false,
                filled: false,
            },
            bbox: [0.0, 0.0, 80.0, 20.0],
            block_inst: crate::cad::model::NO_BLOCK_INST,
        });

        let total = entities.len() as u32;
        let geom = CadGeomData {
            sha1: "lod-perf".into(),
            name: "masterplan.dwg".into(),
            ext: "dwg".into(),
            unit_scale: 1.0,
            unit_label: "m".into(),
            layers: vec![CadLayer {
                name: "0".into(),
                color: [238, 241, 248],
                visible: true,
                frozen: false,
                off: false,
                locked: false,
                entity_count: total,
            }],
            spaces: vec![CadSpace {
                name: "Model".into(),
                paper: false,
                extents: Some([0.0, 0.0, 10_000.0, 10_000.0]),
                viewports: vec![],
                entity_count: total,
            }],
            entities,
            extents: Some([0.0, 0.0, 10_000.0, 10_000.0]),
            lod_items: vec![],
            block_instance_count: 0,
            block_defs_used: 0,
            block_defs: vec![],
            block_instances: vec![],
            images: vec![],
        };
        let doc = CadDocument::new(PathBuf::from("masterplan.dwg"), geom, None, None, false);

        let overview_req = ViewportRequest {
            space: Some("Model".into()),
            bounds: WorldBounds {
                min_x: 0.0,
                min_y: 0.0,
                max_x: 10_000.0,
                max_y: 10_000.0,
            },
            visible_layers: None,
            monochrome: false,
            show_text: true,
            lod: true,
            units_per_px: 10.0,
            viewport_w: Some(1400.0),
            viewport_h: Some(900.0),
        };
        let t0 = std::time::Instant::now();
        let buf = viewport_buffer(&doc, &overview_req);
        let elapsed_ms = t0.elapsed().as_millis();
        let poly_count = rd_u32(&buf, 24) as usize;
        // All 50,000 tiny 0.2-unit entities must be culled (diag 0.28 < pixel_world*0.75 ~= 8.33),
        // leaving only the 2,000 major lines + 1 decimated curve.
        assert_eq!(poly_count, 2_001, "expected sub-pixel entities culled, got {poly_count}");
        assert!(poly_count <= VIEWPORT_LOD_MAX_PRIMITIVES);
        // Check dense curve (last polyline in buffer) was decimated far below 500 vertices.
        let mut off = CAD_BUFFER_HEADER_BYTES;
        let mut last_npts = 0u32;
        for _ in 0..poly_count {
            last_npts = rd_u32(&buf, off + 8);
            off += 12 + (last_npts as usize) * 8;
        }
        assert!(
            last_npts < 30,
            "expected dense 500-vertex curve to decimate to <30 verts at overview zoom, got {last_npts}"
        );
        let limit_ms: u128 = if cfg!(debug_assertions) { 150 } else { 50 };
        assert!(
            elapsed_ms < limit_ms,
            "viewport_buffer overview took {elapsed_ms}ms (limit {limit_ms}ms)"
        );
    }
}

