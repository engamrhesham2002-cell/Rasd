//! Interactive CAD Block Quantity Surveying (QS / حصر كميات), `Select Similar`,
//! Auto-Legend matching, block thumbnail rendering, Space Raster Image DTOs,
//! and multi-format schedule export (Excel `.xlsx` via `rust_xlsxwriter`,
//! Vector PDF, and High-Res PNG).
//!
//! 100% OS-agnostic pure Rust (zero Windows imports, zero writes to user LOG).

use crate::cad::cache::write_bytes_atomic;
use crate::cad::export::{adapt_color, export_output_path, ExportBg};
use crate::cad::geometry::{arc_points, rgb_to_hex, Pt, Rgb};
use crate::cad::model::{
    CadBlockDef, CadDocument, CadExportResult, GeomKind, WorldBounds, BBox4, NO_BLOCK_INST,
};
use crate::cad::text_shape;
use crate::cad::CadError;
use crate::config::AppPaths;
use base64::Engine as _;
use rstar::AABB;
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, HashMap};
use std::fmt::Write as _;
use std::io::Write as _;
use std::path::{Path, PathBuf};
use std::sync::OnceLock;
use tiny_skia::{Color, FillRule, LineCap, LineJoin, Paint, PathBuilder, Pixmap, Stroke, Transform};

// ---------------------------------------------------------------------------
// DTOs (camelCase for TypeScript)
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct PickBlockRequest {
    pub space: Option<String>,
    pub x: f64,
    pub y: f64,
    pub tolerance: f64,
    #[serde(default)]
    pub visible_layers: Option<Vec<String>>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PickedBlockDto {
    pub id: u32,
    pub block_name: String,
    pub layer: String,
    pub layer_color: String,
    pub insert_pt: [f64; 2],
    pub bbox: BBox4,
    pub scale: [f64; 2],
    pub rotation_deg: f64,
    pub attribs: Vec<(String, String)>,
    pub total_in_space: u32,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct SelectSimilarRequest {
    pub space: Option<String>,
    pub block_name: String,
    #[serde(default)]
    pub layer_filter: Option<String>,
    #[serde(default)]
    pub bounds: Option<WorldBounds>,
    #[serde(default)]
    pub visible_layers: Option<Vec<String>>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct BlockInstanceHighlightDto {
    pub id: u32,
    pub insert_pt: [f64; 2],
    pub bbox: BBox4,
    pub layer: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SelectSimilarResult {
    pub block_name: String,
    pub layer_filter: Option<String>,
    pub count: u32,
    pub instances: Vec<BlockInstanceHighlightDto>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct BlockScheduleRequest {
    pub space: Option<String>,
    #[serde(default = "default_true")]
    pub group_by_layer: bool,
    #[serde(default)]
    pub bounds: Option<WorldBounds>,
    #[serde(default)]
    pub visible_layers: Option<Vec<String>>,
}

fn default_true() -> bool {
    true
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct BlockScheduleRowDto {
    pub key: String,
    pub block_name: String,
    pub custom_name: String,
    pub layer: String,
    pub layer_color: String,
    pub qty: u32,
    pub thumbnail_data_url: Option<String>,
    pub legend_matched: bool,
    pub sample_attribs: Vec<(String, String)>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct BlockScheduleResult {
    pub space: String,
    pub total_blocks: u32,
    pub total_instances: u32,
    pub rows: Vec<BlockScheduleRowDto>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct LegendMatchDto {
    pub block_name: String,
    pub description: String,
    pub model_qty: u32,
    pub source_space: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct LegendMatchResult {
    pub matched_count: u32,
    pub matches: Vec<LegendMatchDto>,
    pub unmatched_blocks: Vec<String>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct QsExportRow {
    pub block_name: String,
    pub custom_name: String,
    pub layer: String,
    pub qty: u32,
    #[serde(default = "default_true")]
    pub include: bool,
    #[serde(default)]
    pub thumbnail_data_url: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct QsExportRequest {
    /// `"xlsx"` | `"pdf"` | `"png"`
    pub format: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub lang: String,
    pub rows: Vec<QsExportRow>,
    #[serde(default)]
    pub output_path: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct CadSpaceImageDto {
    pub origin: [f64; 2],
    pub u_vec: [f64; 2],
    pub v_vec: [f64; 2],
    pub clip_pts: Vec<[f64; 2]>,
    pub data_url: String,
    pub pixel_width: u32,
    pub pixel_height: u32,
    pub bbox: BBox4,
    pub layer: String,
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

fn layer_mask(doc: &CadDocument, visible_layers: Option<&Vec<String>>) -> Vec<bool> {
    match visible_layers {
        None => doc.geom.layers.iter().map(|l| l.visible).collect(),
        Some(names) => doc.visible_layer_mask(names),
    }
}

fn normalized_bounds(bounds: Option<&WorldBounds>) -> Option<BBox4> {
    let b = bounds?;
    if !(b.min_x.is_finite() && b.min_y.is_finite() && b.max_x.is_finite() && b.max_y.is_finite()) {
        return None;
    }
    let x0 = b.min_x.min(b.max_x);
    let x1 = b.min_x.max(b.max_x);
    let y0 = b.min_y.min(b.max_y);
    let y1 = b.min_y.max(b.max_y);
    if (x1 - x0) <= 1e-9 || (y1 - y0) <= 1e-9 {
        return None;
    }
    Some([x0, y0, x1, y1])
}

fn bbox_intersects(a: BBox4, b: BBox4) -> bool {
    a[2] >= b[0] && a[0] <= b[2] && a[3] >= b[1] && a[1] <= b[3]
}

fn point_in_padded_bbox(x: f64, y: f64, b: BBox4, pad: f64) -> bool {
    x >= b[0] - pad && x <= b[2] + pad && y >= b[1] - pad && y <= b[3] + pad
}

fn load_qs_font() -> Option<&'static fontdue::Font> {
    static FONT: OnceLock<Option<fontdue::Font>> = OnceLock::new();
    FONT.get_or_init(|| {
        let bytes = text_shape::load_font_data()?;
        fontdue::Font::from_bytes(bytes.as_slice(), fontdue::FontSettings::default()).ok()
    })
    .as_ref()
}

/// Renders a crisp `size x size` PNG thumbnail of a `CadBlockDef` using `tiny-skia`.
pub fn render_block_thumbnail_png(def: &CadBlockDef, size: u32) -> Option<Vec<u8>> {
    let size = size.clamp(24, 256);
    let mut pixmap = Pixmap::new(size, size)?;
    pixmap.fill(Color::from_rgba8(15, 23, 36, 255));
    let Some(b) = def.local_bbox else {
        return pixmap.encode_png().ok();
    };
    let bw = (b[2] - b[0]).max(1e-6);
    let bh = (b[3] - b[1]).max(1e-6);
    let margin = size as f64 * 0.14;
    let avail = (size as f64 - 2.0 * margin).max(4.0);
    let scale = (avail / bw).min(avail / bh);
    let cx = (b[0] + b[2]) * 0.5;
    let cy = (b[1] + b[3]) * 0.5;
    let half = size as f64 * 0.5;
    let to_px = |p: Pt| -> (f32, f32) {
        (
            (half + (p[0] - cx) * scale) as f32,
            (half - (p[1] - cy) * scale) as f32,
        )
    };
    let stroke = Stroke {
        width: (size as f32 / 36.0).clamp(1.2, 2.5),
        line_cap: LineCap::Round,
        line_join: LineJoin::Round,
        ..Default::default()
    };

    for e in &def.preview_prims {
        let rgb = adapt_color(e.color, ExportBg::Dark, false);
        let mut paint = Paint {
            anti_alias: true,
            ..Default::default()
        };
        match &e.kind {
            GeomKind::Polyline { pts, closed, filled } => {
                if pts.len() < 2 {
                    continue;
                }
                let mut pb = PathBuilder::new();
                let (x0, y0) = to_px(pts[0]);
                pb.move_to(x0, y0);
                for &p in pts.iter().skip(1) {
                    let (px, py) = to_px(p);
                    pb.line_to(px, py);
                }
                if *closed {
                    pb.close();
                }
                if let Some(path) = pb.finish() {
                    if *filled && *closed {
                        paint.set_color_rgba8(rgb[0], rgb[1], rgb[2], 90);
                        pixmap.fill_path(&path, &paint, FillRule::Winding, Transform::identity(), None);
                    }
                    paint.set_color_rgba8(rgb[0], rgb[1], rgb[2], 255);
                    pixmap.stroke_path(&path, &paint, &stroke, Transform::identity(), None);
                }
            }
            GeomKind::Circle { cx: ccx, cy: ccy, r } => {
                let mut pts = arc_points([*ccx, *ccy], *r, 0.0, std::f64::consts::TAU, 48);
                pts.pop();
                if pts.len() >= 3 {
                    let mut pb = PathBuilder::new();
                    let (x0, y0) = to_px(pts[0]);
                    pb.move_to(x0, y0);
                    for &p in pts.iter().skip(1) {
                        let (px, py) = to_px(p);
                        pb.line_to(px, py);
                    }
                    pb.close();
                    if let Some(path) = pb.finish() {
                        paint.set_color_rgba8(rgb[0], rgb[1], rgb[2], 255);
                        pixmap.stroke_path(&path, &paint, &stroke, Transform::identity(), None);
                    }
                }
            }
            GeomKind::Arc {
                cx: acx,
                cy: acy,
                r,
                start_deg,
                end_deg,
            } => {
                let mut sweep = (end_deg - start_deg).rem_euclid(360.0);
                if sweep <= 1e-9 {
                    sweep = 360.0;
                }
                let pts = arc_points([*acx, *acy], *r, start_deg.to_radians(), sweep.to_radians(), 48);
                if pts.len() >= 2 {
                    let mut pb = PathBuilder::new();
                    let (x0, y0) = to_px(pts[0]);
                    pb.move_to(x0, y0);
                    for &p in pts.iter().skip(1) {
                        let (px, py) = to_px(p);
                        pb.line_to(px, py);
                    }
                    if let Some(path) = pb.finish() {
                        paint.set_color_rgba8(rgb[0], rgb[1], rgb[2], 255);
                        pixmap.stroke_path(&path, &paint, &stroke, Transform::identity(), None);
                    }
                }
            }
            GeomKind::Point { x, y } => {
                let (px, py) = to_px([*x, *y]);
                let mut pb = PathBuilder::new();
                pb.move_to(px - 2.0, py);
                pb.line_to(px + 2.0, py);
                pb.move_to(px, py - 2.0);
                pb.line_to(px, py + 2.0);
                if let Some(path) = pb.finish() {
                    paint.set_color_rgba8(rgb[0], rgb[1], rgb[2], 255);
                    pixmap.stroke_path(&path, &paint, &stroke, Transform::identity(), None);
                }
            }
            GeomKind::Text { .. } => {}
        }
    }
    pixmap.encode_png().ok()
}

pub fn render_block_thumbnail_data_url(def: &CadBlockDef, size: u32) -> Option<String> {
    let png = render_block_thumbnail_png(def, size)?;
    let b64 = base64::engine::general_purpose::STANDARD.encode(png);
    Some(format!("data:image/png;base64,{b64}"))
}

// ---------------------------------------------------------------------------
// 1. Hit-test (`cad_pick_block`) & `Select Similar` (`cad_select_similar`)
// ---------------------------------------------------------------------------

pub fn pick_block(doc: &CadDocument, req: &PickBlockRequest) -> Option<PickedBlockDto> {
    if !req.x.is_finite() || !req.y.is_finite() {
        return None;
    }
    let space_idx = req
        .space
        .as_deref()
        .and_then(|s| doc.space_index(s))
        .unwrap_or(0) as u32;
    let mask = layer_mask(doc, req.visible_layers.as_ref());
    let tol = req.tolerance.abs().max(1e-4);

    // 1. Fast R-tree hit-test on entities carrying a valid `block_inst` id.
    let env = AABB::from_corners([req.x - tol, req.y - tol], [req.x + tol, req.y + tol]);
    let mut best_inst: Option<(u32, f64)> = None;
    for item in doc.index.locate_in_envelope_intersecting(&env) {
        if item.space != space_idx {
            continue;
        }
        if !mask.get(item.layer as usize).copied().unwrap_or(false) {
            continue;
        }
        let Some(ent) = doc.geom.entities.get(item.id as usize) else {
            continue;
        };
        if ent.block_inst == NO_BLOCK_INST {
            continue;
        }
        let Some(inst) = doc.geom.block_instances.get(ent.block_inst as usize) else {
            continue;
        };
        if !mask.get(inst.layer as usize).copied().unwrap_or(false) {
            continue;
        }
        let cx = (inst.bbox[0] + inst.bbox[2]) * 0.5;
        let cy = (inst.bbox[1] + inst.bbox[3]) * 0.5;
        let d = (req.x - cx).hypot(req.y - cy);
        if best_inst.is_none_or(|(_, bd)| d < bd) {
            best_inst = Some((ent.block_inst, d));
        }
    }

    // 2. Fallback: smallest block instance bbox containing `(req.x, req.y)` within `tol`.
    let inst_id = best_inst.map(|(id, _)| id).or_else(|| {
        doc.geom
            .block_instances
            .iter()
            .filter(|bi| {
                bi.space == space_idx
                    && mask.get(bi.layer as usize).copied().unwrap_or(false)
                    && point_in_padded_bbox(req.x, req.y, bi.bbox, tol)
            })
            .min_by(|a, b| {
                let area_a = (a.bbox[2] - a.bbox[0]).abs() * (a.bbox[3] - a.bbox[1]).abs();
                let area_b = (b.bbox[2] - b.bbox[0]).abs() * (b.bbox[3] - b.bbox[1]).abs();
                area_a.total_cmp(&area_b)
            })
            .map(|bi| bi.id)
    })?;

    let inst = doc.geom.block_instances.get(inst_id as usize)?;
    let bdef = doc.geom.block_defs.get(inst.block_idx as usize)?;
    let layer_info = doc.geom.layers.get(inst.layer as usize);
    let layer_name = layer_info
        .map(|l| l.name.clone())
        .unwrap_or_else(|| "0".to_string());
    let layer_color = layer_info
        .map(|l| rgb_to_hex(l.color))
        .unwrap_or_else(|| "#EEF1F8".to_string());
    let total_in_space = doc
        .geom
        .block_instances
        .iter()
        .filter(|bi| {
            bi.space == space_idx
                && bi.block_idx == inst.block_idx
                && mask.get(bi.layer as usize).copied().unwrap_or(false)
        })
        .count() as u32;

    Some(PickedBlockDto {
        id: inst.id,
        block_name: bdef.name.clone(),
        layer: layer_name,
        layer_color,
        insert_pt: inst.insert_pt,
        bbox: inst.bbox,
        scale: inst.scale,
        rotation_deg: inst.rotation_deg,
        attribs: inst.attribs.clone(),
        total_in_space,
    })
}

pub fn select_similar(doc: &CadDocument, req: &SelectSimilarRequest) -> SelectSimilarResult {
    let space_idx = req
        .space
        .as_deref()
        .and_then(|s| doc.space_index(s))
        .unwrap_or(0) as u32;
    let mask = layer_mask(doc, req.visible_layers.as_ref());
    let target_name = req.block_name.trim().to_ascii_lowercase();
    let target_layer = req
        .layer_filter
        .as_deref()
        .map(|s| s.trim().to_ascii_lowercase())
        .filter(|s| !s.is_empty());
    let crop = normalized_bounds(req.bounds.as_ref());

    let mut instances = Vec::new();
    for bi in &doc.geom.block_instances {
        if bi.space != space_idx {
            continue;
        }
        if !mask.get(bi.layer as usize).copied().unwrap_or(false) {
            continue;
        }
        let Some(bdef) = doc.geom.block_defs.get(bi.block_idx as usize) else {
            continue;
        };
        if bdef.name.trim().to_ascii_lowercase() != target_name {
            continue;
        }
        let lname = doc
            .geom
            .layers
            .get(bi.layer as usize)
            .map(|l| l.name.as_str())
            .unwrap_or("0");
        if let Some(ref lf) = target_layer {
            if lname.trim().to_ascii_lowercase() != *lf {
                continue;
            }
        }
        if let Some(cb) = crop {
            if !bbox_intersects(bi.bbox, cb) {
                continue;
            }
        }
        instances.push(BlockInstanceHighlightDto {
            id: bi.id,
            insert_pt: bi.insert_pt,
            bbox: bi.bbox,
            layer: lname.to_string(),
        });
    }
    SelectSimilarResult {
        block_name: req.block_name.clone(),
        layer_filter: req.layer_filter.clone(),
        count: instances.len() as u32,
        instances,
    }
}

// ---------------------------------------------------------------------------
// 2. Block Quantity Schedule (`cad_block_schedule`)
// ---------------------------------------------------------------------------

pub fn build_block_schedule(doc: &CadDocument, req: &BlockScheduleRequest) -> BlockScheduleResult {
    let space_idx = req
        .space
        .as_deref()
        .and_then(|s| doc.space_index(s))
        .unwrap_or(0);
    let space_name = doc
        .geom
        .spaces
        .get(space_idx)
        .map(|s| s.name.clone())
        .unwrap_or_else(|| "Model".to_string());
    let mask = layer_mask(doc, req.visible_layers.as_ref());
    let crop = normalized_bounds(req.bounds.as_ref());

    type GroupVal = (u32, Vec<(String, String)>);
    // Group key -> (qty, sample_attribs)
    let mut groups: HashMap<(u32, u32), GroupVal> = HashMap::new();
    let mut total_instances = 0u32;

    for bi in &doc.geom.block_instances {
        if bi.space != space_idx as u32 {
            continue;
        }
        if !mask.get(bi.layer as usize).copied().unwrap_or(false) {
            continue;
        }
        if let Some(cb) = crop {
            if !bbox_intersects(bi.bbox, cb) {
                continue;
            }
        }
        total_instances += 1;
        let g_layer = if req.group_by_layer { bi.layer } else { u32::MAX };
        let entry = groups
            .entry((bi.block_idx, g_layer))
            .or_insert_with(|| (0, Vec::new()));
        entry.0 += 1;
        if entry.1.is_empty() && !bi.attribs.is_empty() {
            entry.1 = bi.attribs.clone();
        }
    }

    let mut thumb_cache: HashMap<u32, Option<String>> = HashMap::new();
    let mut rows: Vec<BlockScheduleRowDto> = Vec::with_capacity(groups.len());
    for ((block_idx, layer_idx), (qty, sample_attribs)) in groups {
        let Some(bdef) = doc.geom.block_defs.get(block_idx as usize) else {
            continue;
        };
        let (layer_name, layer_color) = if layer_idx == u32::MAX {
            ("All Layers".to_string(), "#94A3B8".to_string())
        } else if let Some(l) = doc.geom.layers.get(layer_idx as usize) {
            (l.name.clone(), rgb_to_hex(l.color))
        } else {
            ("0".to_string(), "#EEF1F8".to_string())
        };
        let thumb = thumb_cache
            .entry(block_idx)
            .or_insert_with(|| render_block_thumbnail_data_url(bdef, 64))
            .clone();
        let key = if req.group_by_layer {
            format!("{}::{}", bdef.name, layer_name)
        } else {
            bdef.name.clone()
        };
        rows.push(BlockScheduleRowDto {
            key,
            block_name: bdef.name.clone(),
            custom_name: bdef.name.clone(),
            layer: layer_name,
            layer_color,
            qty,
            thumbnail_data_url: thumb,
            legend_matched: false,
            sample_attribs,
        });
    }

    rows.sort_by(|a, b| {
        b.qty
            .cmp(&a.qty)
            .then_with(|| a.block_name.to_lowercase().cmp(&b.block_name.to_lowercase()))
    });

    BlockScheduleResult {
        space: space_name,
        total_blocks: rows.len() as u32,
        total_instances,
        rows,
    }
}

// ---------------------------------------------------------------------------
// 3. Smart Auto-Legend Detection (`cad_match_legend`)
// ---------------------------------------------------------------------------

pub fn match_drawing_legend(
    doc: &CadDocument,
    visible_layers: Option<&Vec<String>>,
) -> LegendMatchResult {
    let mask = layer_mask(doc, visible_layers);

    // Count visible Model Space (space == 0) quantities per block_idx.
    let mut model_counts: HashMap<u32, u32> = HashMap::new();
    for bi in &doc.geom.block_instances {
        if bi.space == 0 && mask.get(bi.layer as usize).copied().unwrap_or(false) {
            *model_counts.entry(bi.block_idx).or_insert(0) += 1;
        }
    }

    type SpaceTextEntry<'a> = ([f64; 2], f64, &'a str);
    // Collect text entities per space for horizontal adjacency matching.
    let mut texts_by_space: HashMap<u32, Vec<SpaceTextEntry<'_>>> = HashMap::new();
    for e in &doc.geom.entities {
        if !mask.get(e.layer as usize).copied().unwrap_or(false) {
            continue;
        }
        if let GeomKind::Text { x, y, height, text, .. } = &e.kind {
            let trimmed = text.trim();
            if trimmed.len() >= 2 {
                texts_by_space
                    .entry(e.space)
                    .or_default()
                    .push(([*x, *y], *height, trimmed));
            }
        }
    }

    // Identify legend anchor points in each space (texts containing LEGEND / KEY / SCHEDULE / جدول / مفتاح).
    let mut legend_zones_by_space: HashMap<u32, Vec<([f64; 2], f64)>> = HashMap::new();
    for (&sp, list) in &texts_by_space {
        for &(pt, h, txt) in list {
            let up = txt.to_ascii_uppercase();
            if up.contains("LEGEND")
                || up.contains("KEY")
                || up.contains("SCHEDULE")
                || txt.contains("جدول")
                || txt.contains("مفتاح")
            {
                legend_zones_by_space.entry(sp).or_default().push((pt, h.max(1.0)));
            }
        }
    }

    let mut matched: BTreeMap<String, LegendMatchDto> = BTreeMap::new();

    // Scan Paper Space layouts first (high confidence), then Model Space legend zones.
    for bi in &doc.geom.block_instances {
        if !mask.get(bi.layer as usize).copied().unwrap_or(false) {
            continue;
        }
        let Some(bdef) = doc.geom.block_defs.get(bi.block_idx as usize) else {
            continue;
        };
        let is_paper = doc
            .geom
            .spaces
            .get(bi.space as usize)
            .map(|s| s.paper)
            .unwrap_or(false);
        let cx = (bi.bbox[0] + bi.bbox[2]) * 0.5;
        let cy = (bi.bbox[1] + bi.bbox[3]) * 0.5;
        let bw = (bi.bbox[2] - bi.bbox[0]).abs().max(1.0);
        let bh = (bi.bbox[3] - bi.bbox[1]).abs().max(1.0);

        // In Model Space, only consider instances near a detected LEGEND/KEY/SCHEDULE header.
        if !is_paper {
            let Some(zones) = legend_zones_by_space.get(&bi.space) else {
                continue;
            };
            let near_legend = zones.iter().any(|(zp, zh)| {
                let rad = (zh * 80.0).max(bw * 25.0);
                (cx - zp[0]).abs() <= rad && (cy - zp[1]).abs() <= rad
            });
            if !near_legend {
                continue;
            }
        }

        let Some(sp_texts) = texts_by_space.get(&bi.space) else {
            continue;
        };
        // Find closest horizontally-aligned description text to the right (or left in RTL).
        let y_tol = (bh * 1.1).max(2.0);
        let max_dx = (bw * 22.0).max(60.0);
        let mut best_text: Option<(f64, &str)> = None;
        for &(tpt, th, txt) in sp_texts {
            // Skip pure numbers (row indices) and legend headers.
            if txt.chars().all(|c| c.is_ascii_digit() || c == '.' || c == '-') {
                continue;
            }
            let dy = (tpt[1] - cy).abs();
            if dy > y_tol.max(th * 1.8) {
                continue;
            }
            let dx = tpt[0] - cx;
            if dx.abs() < bw * 0.25 || dx.abs() > max_dx {
                continue;
            }
            // Prefer text to the right of the symbol (standard LTR legend).
            let penalty = if dx > 0.0 { 1.0 } else { 1.6 };
            let score = (dx.abs() + dy * 3.0) * penalty;
            if best_text.is_none_or(|(bs, _)| score < bs) {
                best_text = Some((score, txt));
            }
        }
        if let Some((_, desc)) = best_text {
            let key = bdef.name.to_ascii_lowercase();
            let qty = model_counts.get(&bi.block_idx).copied().unwrap_or(0);
            let sp_name = doc
                .geom
                .spaces
                .get(bi.space as usize)
                .map(|s| s.name.clone())
                .unwrap_or_else(|| "Model".to_string());
            matched.entry(key).or_insert(LegendMatchDto {
                block_name: bdef.name.clone(),
                description: desc.replace('\n', " ").trim().to_string(),
                model_qty: qty,
                source_space: sp_name,
            });
        }
    }

    let mut unmatched_blocks: Vec<String> = Vec::new();
    for (&b_idx, &qty) in &model_counts {
        if qty == 0 {
            continue;
        }
        if let Some(bdef) = doc.geom.block_defs.get(b_idx as usize) {
            if !matched.contains_key(&bdef.name.to_ascii_lowercase()) {
                unmatched_blocks.push(bdef.name.clone());
            }
        }
    }
    unmatched_blocks.sort_by_key(|a| a.to_lowercase());

    let matches: Vec<LegendMatchDto> = matched.into_values().collect();
    LegendMatchResult {
        matched_count: matches.len() as u32,
        matches,
        unmatched_blocks,
    }
}

// ---------------------------------------------------------------------------
// 4. Space Raster Images DTO (`cad_space_images`)
// ---------------------------------------------------------------------------

pub fn space_images_dto(
    doc: &CadDocument,
    space: Option<&str>,
    visible_layers: Option<&Vec<String>>,
) -> Vec<CadSpaceImageDto> {
    let space_idx = space
        .and_then(|s| doc.space_index(s))
        .unwrap_or(0) as u32;
    let mask = layer_mask(doc, visible_layers);
    doc.geom
        .images
        .iter()
        .filter(|img| {
            img.space == space_idx && mask.get(img.layer as usize).copied().unwrap_or(false)
        })
        .map(|img| {
            let b64 = base64::engine::general_purpose::STANDARD.encode(&img.png_bytes);
            let layer_name = doc
                .geom
                .layers
                .get(img.layer as usize)
                .map(|l| l.name.clone())
                .unwrap_or_else(|| "0".to_string());
            CadSpaceImageDto {
                origin: img.origin,
                u_vec: img.u_vec,
                v_vec: img.v_vec,
                clip_pts: img.clip_pts.clone(),
                data_url: format!("data:image/png;base64,{b64}"),
                pixel_width: img.pixel_width,
                pixel_height: img.pixel_height,
                bbox: img.bbox,
                layer: layer_name,
            }
        })
        .collect()
}

// ---------------------------------------------------------------------------
// 5. Multi-Format Schedule Export: Excel (.xlsx), Vector PDF, High-Res PNG
// ---------------------------------------------------------------------------

fn decode_data_url_png(url: &str) -> Option<Vec<u8>> {
    let rest = url.strip_prefix("data:image/png;base64,")?;
    base64::engine::general_purpose::STANDARD.decode(rest.trim()).ok()
}

fn resolve_qs_output_path(paths: &AppPaths, doc_name: &str, ext: &str, explicit: Option<&str>) -> PathBuf {
    if let Some(raw) = explicit.map(|s| s.trim()).filter(|s| !s.is_empty()) {
        let p = PathBuf::from(raw);
        if p.extension().is_none() {
            return p.with_extension(ext);
        }
        return p;
    }
    export_output_path(paths, &format!("{doc_name}-qs-schedule"), ext)
}

pub fn export_qs_schedule(
    doc: &CadDocument,
    req: &QsExportRequest,
    paths: &AppPaths,
) -> Result<CadExportResult, CadError> {
    let active_rows: Vec<&QsExportRow> = req.rows.iter().filter(|r| r.include).collect();
    if active_rows.is_empty() {
        return Err(CadError::InvalidInput(
            "No schedule rows selected for export.".into(),
        ));
    }
    let fmt = req.format.trim().to_ascii_lowercase();
    let is_ar = req.lang.trim().eq_ignore_ascii_case("ar");
    let title = if req.title.trim().is_empty() {
        if is_ar {
            format!("جدول حصر البلوكات — {}", doc.geom.name)
        } else {
            format!("Block Quantity Schedule — {}", doc.geom.name)
        }
    } else {
        req.title.trim().to_string()
    };

    match fmt.as_str() {
        "xlsx" | "excel" => export_qs_xlsx(doc, &title, is_ar, &active_rows, req.output_path.as_deref(), paths),
        "pdf" => export_qs_pdf(doc, &title, is_ar, &active_rows, req.output_path.as_deref(), paths),
        "png" => export_qs_png(doc, &title, is_ar, &active_rows, req.output_path.as_deref(), paths),
        other => Err(CadError::Unsupported(format!(
            "Unsupported QS schedule export format: {other}"
        ))),
    }
}

fn export_qs_xlsx(
    doc: &CadDocument,
    title: &str,
    is_ar: bool,
    rows: &[&QsExportRow],
    output_path: Option<&str>,
    paths: &AppPaths,
) -> Result<CadExportResult, CadError> {
    use rust_xlsxwriter::{Color as XColor, Format, FormatAlign, FormatBorder, Image, Workbook};

    let mut wb = Workbook::new();
    let ws = wb.add_worksheet();
    let sheet_name = if is_ar { "جدول الحصر" } else { "Quantity Schedule" };
    ws.set_name(sheet_name)
        .map_err(|e| CadError::Io(e.to_string()))?;
    if is_ar {
        ws.set_right_to_left(true);
    }

    let title_fmt = Format::new()
        .set_bold()
        .set_font_size(14.0)
        .set_font_color(XColor::White)
        .set_background_color(XColor::RGB(0x0F172A))
        .set_align(FormatAlign::Center)
        .set_align(FormatAlign::VerticalCenter);
    let hdr_fmt = Format::new()
        .set_bold()
        .set_font_size(11.0)
        .set_font_color(XColor::White)
        .set_background_color(XColor::RGB(0x0369A1))
        .set_border(FormatBorder::Thin)
        .set_align(FormatAlign::Center)
        .set_align(FormatAlign::VerticalCenter);
    let cell_fmt = Format::new()
        .set_border(FormatBorder::Thin)
        .set_align(FormatAlign::VerticalCenter);
    let qty_fmt = Format::new()
        .set_border(FormatBorder::Thin)
        .set_align(FormatAlign::Center)
        .set_align(FormatAlign::VerticalCenter)
        .set_num_format("#,##0");
    let total_fmt = Format::new()
        .set_bold()
        .set_font_size(11.0)
        .set_background_color(XColor::RGB(0xE2E8F0))
        .set_border(FormatBorder::Medium)
        .set_align(FormatAlign::Center)
        .set_align(FormatAlign::VerticalCenter)
        .set_num_format("#,##0");

    ws.set_column_width(0, 12.0).map_err(|e| CadError::Io(e.to_string()))?;
    ws.set_column_width(1, 44.0).map_err(|e| CadError::Io(e.to_string()))?;
    ws.set_column_width(2, 26.0).map_err(|e| CadError::Io(e.to_string()))?;
    ws.set_column_width(3, 14.0).map_err(|e| CadError::Io(e.to_string()))?;

    ws.merge_range(0, 0, 0, 3, title, &title_fmt)
        .map_err(|e| CadError::Io(e.to_string()))?;
    ws.set_row_height(0, 28.0).map_err(|e| CadError::Io(e.to_string()))?;

    let headers = if is_ar {
        ["الرمز", "اسم البلوك / الوصف", "الطبقة", "الكمية"]
    } else {
        ["Symbol", "Block Name / Description", "Layer", "Quantity"]
    };
    for (col, h) in headers.iter().enumerate() {
        ws.write_string_with_format(1, col as u16, *h, &hdr_fmt)
            .map_err(|e| CadError::Io(e.to_string()))?;
    }
    ws.set_row_height(1, 22.0).map_err(|e| CadError::Io(e.to_string()))?;

    for (idx, row) in rows.iter().enumerate() {
        let r = (idx + 2) as u32;
        ws.set_row_height(r, 44.0).map_err(|e| CadError::Io(e.to_string()))?;
        ws.write_blank(r, 0, &cell_fmt).map_err(|e| CadError::Io(e.to_string()))?;
        if let Some(ref url) = row.thumbnail_data_url {
            if let Some(png_bytes) = decode_data_url_png(url) {
                if let Ok(img) = Image::new_from_buffer(&png_bytes) {
                    let img = img.set_scale_width(0.72).set_scale_height(0.72);
                    let _ = ws.insert_image_with_offset(r, 0, &img, 10, 4);
                }
            }
        }
        let label = if row.custom_name.trim().is_empty() {
            row.block_name.as_str()
        } else {
            row.custom_name.as_str()
        };
        ws.write_string_with_format(r, 1, label, &cell_fmt)
            .map_err(|e| CadError::Io(e.to_string()))?;
        ws.write_string_with_format(r, 2, &row.layer, &cell_fmt)
            .map_err(|e| CadError::Io(e.to_string()))?;
        ws.write_number_with_format(r, 3, row.qty as f64, &qty_fmt)
            .map_err(|e| CadError::Io(e.to_string()))?;
    }

    let total_row = (rows.len() + 2) as u32;
    ws.set_row_height(total_row, 24.0).map_err(|e| CadError::Io(e.to_string()))?;
    let total_label = if is_ar { "الإجمالي" } else { "Total" };
    ws.merge_range(total_row, 0, total_row, 2, total_label, &total_fmt)
        .map_err(|e| CadError::Io(e.to_string()))?;
    let formula = format!("=SUM(D3:D{total_row})");
    ws.write_formula_with_format(total_row, 3, formula.as_str(), &total_fmt)
        .map_err(|e| CadError::Io(e.to_string()))?;

    let bytes = wb
        .save_to_buffer()
        .map_err(|e| CadError::Io(format!("xlsx encode failed: {e}")))?;
    let dest = resolve_qs_output_path(paths, &doc.geom.name, "xlsx", output_path);
    if let Some(parent) = dest.parent() {
        let _ = std::fs::create_dir_all(parent);
    }
    write_bytes_atomic(&dest, &bytes)?;
    Ok(CadExportResult {
        path: dest.to_string_lossy().to_string(),
        bytes: bytes.len() as u64,
        width: 0,
        height: 0,
        engine: "rasd-qs-xlsx".into(),
    })
}

#[allow(clippy::too_many_arguments)]
fn draw_text_line_pixmap(
    pixmap: &mut Pixmap,
    x0: f32,
    y_baseline: f32,
    px: f32,
    rgb: Rgb,
    text: &str,
    font: &fontdue::Font,
    center: bool,
) {
    let visual = text_shape::shape_arabic_visual(text);
    if visual.is_empty() {
        return;
    }
    let total_w: f32 = if center {
        visual
            .iter()
            .map(|&ch| {
                if ch == ' ' {
                    px * 0.32
                } else {
                    font.metrics(ch, px).advance_width
                }
            })
            .sum()
    } else {
        0.0
    };
    let mut pen_x = if center { x0 - total_w * 0.5 } else { x0 };
    let w = pixmap.width() as i32;
    let h = pixmap.height() as i32;
    let data = pixmap.data_mut();
    for ch in visual {
        if ch == ' ' {
            pen_x += px * 0.32;
            continue;
        }
        let (metrics, bitmap) = font.rasterize(ch, px);
        let lx0 = pen_x + metrics.xmin as f32;
        let ly0 = y_baseline - (metrics.ymin + metrics.height as i32) as f32;
        for row in 0..metrics.height {
            for col in 0..metrics.width {
                let cov = bitmap[row * metrics.width + col];
                if cov == 0 {
                    continue;
                }
                let px_i = (lx0 + col as f32).round() as i32;
                let py = (ly0 + row as f32).round() as i32;
                if px_i < 0 || px_i >= w || py < 0 || py >= h {
                    continue;
                }
                let a = cov as f32 / 255.0;
                let idx = (py as usize * w as usize + px_i as usize) * 4;
                for c in 0..3 {
                    data[idx + c] =
                        (rgb[c] as f32 * a + data[idx + c] as f32 * (1.0 - a)).round() as u8;
                }
                data[idx + 3] = 255;
            }
        }
        pen_x += metrics.advance_width;
    }
}

fn fill_rect(pixmap: &mut Pixmap, x: f32, y: f32, w: f32, h: f32, rgb: Rgb) {
    if let Some(rect) = tiny_skia::Rect::from_xywh(x, y, w, h) {
        let mut paint = Paint::default();
        paint.set_color_rgba8(rgb[0], rgb[1], rgb[2], 255);
        pixmap.fill_rect(rect, &paint, Transform::identity(), None);
    }
}

fn export_qs_png(
    doc: &CadDocument,
    title: &str,
    is_ar: bool,
    rows: &[&QsExportRow],
    output_path: Option<&str>,
    paths: &AppPaths,
) -> Result<CadExportResult, CadError> {
    let pad = 32u32;
    let title_h = 56u32;
    let hdr_h = 40u32;
    let row_h = 56u32;
    let total_h = 48u32;
    let w = 1120u32;
    let h = (pad * 2 + title_h + hdr_h + (rows.len() as u32).min(200) * row_h + total_h).min(12_000);
    let mut pixmap = Pixmap::new(w, h)
        .ok_or_else(|| CadError::InvalidInput("cannot allocate QS PNG pixmap".into()))?;
    pixmap.fill(Color::from_rgba8(11, 15, 20, 255));

    let font = load_qs_font();
    let x0 = pad as f32;
    let tw = (w - pad * 2) as f32;
    let mut y = pad as f32;

    // Title banner
    fill_rect(&mut pixmap, x0, y, tw, title_h as f32, [15, 23, 42]);
    if let Some(f) = font {
        draw_text_line_pixmap(&mut pixmap, x0 + tw * 0.5, y + 36.0, 22.0, [248, 250, 252], title, f, true);
    }
    y += title_h as f32;

    // Column headers
    let col_x = [x0, x0 + 96.0, x0 + 620.0, x0 + 910.0, x0 + tw];
    fill_rect(&mut pixmap, x0, y, tw, hdr_h as f32, [3, 105, 161]);
    let hdrs = if is_ar {
        ["الرمز", "اسم البلوك / الوصف", "الطبقة", "الكمية"]
    } else {
        ["Symbol", "Block Name / Description", "Layer", "Qty"]
    };
    if let Some(f) = font {
        for (i, label) in hdrs.iter().enumerate() {
            let cx = (col_x[i] + col_x[i + 1]) * 0.5;
            draw_text_line_pixmap(&mut pixmap, cx, y + 26.0, 16.0, [255, 255, 255], label, f, true);
        }
    }
    y += hdr_h as f32;

    let mut sum_qty = 0u64;
    for (idx, row) in rows.iter().take(200).enumerate() {
        sum_qty += row.qty as u64;
        let bg = if idx % 2 == 0 { [18, 25, 36] } else { [24, 33, 47] };
        fill_rect(&mut pixmap, x0, y, tw, row_h as f32, bg);
        // Divider line
        fill_rect(&mut pixmap, x0, y + row_h as f32 - 1.0, tw, 1.0, [51, 65, 85]);

        if let Some(ref url) = row.thumbnail_data_url {
            if let Some(png_bytes) = decode_data_url_png(url) {
                if let Ok(thumb) = Pixmap::decode_png(&png_bytes) {
                    let s = 44.0 / (thumb.width().max(thumb.height()).max(1) as f32);
                    let tx = x0 + (96.0 - thumb.width() as f32 * s) * 0.5;
                    let ty = y + (row_h as f32 - thumb.height() as f32 * s) * 0.5;
                    let xform = Transform::from_scale(s, s).post_translate(tx, ty);
                    pixmap.draw_pixmap(
                        0,
                        0,
                        thumb.as_ref(),
                        &tiny_skia::PixmapPaint::default(),
                        xform,
                        None,
                    );
                }
            }
        }
        if let Some(f) = font {
            let label = if row.custom_name.trim().is_empty() {
                row.block_name.as_str()
            } else {
                row.custom_name.as_str()
            };
            draw_text_line_pixmap(&mut pixmap, col_x[1] + 14.0, y + 34.0, 16.0, [241, 245, 249], label, f, false);
            draw_text_line_pixmap(&mut pixmap, col_x[2] + 14.0, y + 34.0, 15.0, [148, 163, 184], &row.layer, f, false);
            let q_s = row.qty.to_string();
            let q_cx = (col_x[3] + col_x[4]) * 0.5;
            draw_text_line_pixmap(&mut pixmap, q_cx, y + 34.0, 17.0, [56, 189, 248], &q_s, f, true);
        }
        y += row_h as f32;
    }

    // Total footer
    fill_rect(&mut pixmap, x0, y, tw, total_h as f32, [30, 41, 59]);
    if let Some(f) = font {
        let total_label = if is_ar { "الإجمالي" } else { "Total Quantity" };
        draw_text_line_pixmap(&mut pixmap, col_x[1] + 14.0, y + 30.0, 17.0, [248, 250, 252], total_label, f, false);
        let q_cx = (col_x[3] + col_x[4]) * 0.5;
        draw_text_line_pixmap(&mut pixmap, q_cx, y + 30.0, 18.0, [52, 211, 153], &sum_qty.to_string(), f, true);
    }

    let bytes = pixmap
        .encode_png()
        .map_err(|e| CadError::InvalidInput(format!("QS PNG encode failed: {e}")))?;
    let dest = resolve_qs_output_path(paths, &doc.geom.name, "png", output_path);
    if let Some(parent) = dest.parent() {
        let _ = std::fs::create_dir_all(parent);
    }
    write_bytes_atomic(&dest, &bytes)?;
    Ok(CadExportResult {
        path: dest.to_string_lossy().to_string(),
        bytes: bytes.len() as u64,
        width: w,
        height: h,
        engine: "rasd-qs-png".into(),
    })
}

fn export_qs_pdf(
    doc: &CadDocument,
    title: &str,
    is_ar: bool,
    rows: &[&QsExportRow],
    output_path: Option<&str>,
    paths: &AppPaths,
) -> Result<CadExportResult, CadError> {
    // Render crisp A4 landscape vector PDF table (standard Helvetica fallback for ASCII + clean vector grid).
    let page_w = 842.0f64;
    let page_h = 595.0f64;
    let margin = 36.0f64;
    let row_h = 26.0f64;
    let rows_per_page = 17usize;

    let esc = |s: &str| -> String {
        let mut out = String::with_capacity(s.len() + 4);
        for ch in s.chars() {
            let b = match ch as u32 {
                0x20..=0x7E => ch as u8,
                _ => b' ',
            };
            match b {
                b'(' | b')' | b'\\' => {
                    out.push('\\');
                    out.push(b as char);
                }
                _ => out.push(b as char),
            }
        }
        out
    };

    let mut pages_streams: Vec<Vec<u8>> = Vec::new();
    let total_qty: u64 = rows.iter().map(|r| r.qty as u64).sum();
    let chunks: Vec<&[&QsExportRow]> = rows.chunks(rows_per_page).collect();
    let num_pages = chunks.len().max(1);

    for (p_idx, chunk) in chunks.iter().enumerate() {
        let mut s = String::with_capacity(4096);
        let tw = page_w - 2.0 * margin;
        let mut y = page_h - margin;
        // Title bar
        let _ = writeln!(s, "0.059 0.090 0.165 rg {margin} {} {tw} 32 re f", y - 32.0);
        let hdr_title = if is_ar {
            format!("Block Quantity Schedule - {} (Page {}/{})", doc.geom.name, p_idx + 1, num_pages)
        } else {
            format!("{title} (Page {}/{})", p_idx + 1, num_pages)
        };
        let _ = writeln!(
            s,
            "1 1 1 rg BT /F1 13 Tf {} {} Td ({}) Tj ET",
            margin + 12.0,
            y - 21.0,
            esc(&hdr_title)
        );
        y -= 38.0;

        // Table header
        let _ = writeln!(s, "0.012 0.412 0.631 rg {margin} {} {tw} 24 re f", y - 24.0);
        let col_x = [margin, margin + 220.0, margin + 520.0, margin + 690.0];
        let cols = ["Block Name", "Description", "Layer", "Quantity"];
        for (i, c) in cols.iter().enumerate() {
            let _ = writeln!(
                s,
                "1 1 1 rg BT /F1 10 Tf {} {} Td ({}) Tj ET",
                col_x[i] + 8.0,
                y - 16.0,
                c
            );
        }
        y -= 24.0;

        for (r_i, row) in chunk.iter().enumerate() {
            if r_i % 2 == 1 {
                let _ = writeln!(s, "0.945 0.961 0.976 rg {margin} {} {tw} {row_h} re f", y - row_h);
            }
            let _ = writeln!(
                s,
                "0.78 0.82 0.86 RG 0.5 w {margin} {} {tw} {row_h} re S",
                y - row_h
            );
            let desc = if row.custom_name.trim().is_empty() {
                row.block_name.as_str()
            } else {
                row.custom_name.as_str()
            };
            let ty = y - 17.0;
            let _ = writeln!(
                s,
                "0.06 0.09 0.16 rg BT /F1 9.5 Tf {} {ty} Td ({}) Tj ET",
                col_x[0] + 8.0,
                esc(&row.block_name)
            );
            let _ = writeln!(
                s,
                "0.06 0.09 0.16 rg BT /F1 9.5 Tf {} {ty} Td ({}) Tj ET",
                col_x[1] + 8.0,
                esc(desc)
            );
            let _ = writeln!(
                s,
                "0.28 0.34 0.42 rg BT /F1 9 Tf {} {ty} Td ({}) Tj ET",
                col_x[2] + 8.0,
                esc(&row.layer)
            );
            let _ = writeln!(
                s,
                "0.01 0.41 0.63 rg BT /F1 10 Tf {} {ty} Td ({}) Tj ET",
                col_x[3] + 12.0,
                row.qty
            );
            y -= row_h;
        }

        if p_idx + 1 == num_pages {
            let _ = writeln!(s, "0.886 0.910 0.941 rg {margin} {} {tw} 26 re f", y - 26.0);
            let _ = writeln!(
                s,
                "0.06 0.09 0.16 rg BT /F1 11 Tf {} {} Td (Total Quantity) Tj ET",
                col_x[0] + 8.0,
                y - 17.0
            );
            let _ = writeln!(
                s,
                "0.01 0.41 0.63 rg BT /F1 11 Tf {} {} Td ({total_qty}) Tj ET",
                col_x[3] + 12.0,
                y - 17.0
            );
        }
        pages_streams.push(s.into_bytes());
    }

    // Assemble minimal valid PDF 1.4 with FlateDecode streams.
    let mut objects: Vec<Vec<u8>> = Vec::new();
    let font_id = 3usize;
    let mut page_ids = Vec::new();
    // Placeholder 1=Catalog, 2=Pages, 3=Font
    objects.push(Vec::new());
    objects.push(Vec::new());
    objects.push(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>".to_vec());

    for stream in pages_streams {
        let mut enc = flate2::write::ZlibEncoder::new(Vec::new(), flate2::Compression::default());
        let compressed = if enc.write_all(&stream).is_ok() {
            enc.finish().unwrap_or(stream)
        } else {
            stream
        };
        let content_id = objects.len() + 1;
        let mut cobj = Vec::new();
        cobj.extend_from_slice(
            format!("<< /Length {} /Filter /FlateDecode >>\nstream\n", compressed.len()).as_bytes(),
        );
        cobj.extend_from_slice(&compressed);
        cobj.extend_from_slice(b"\nendstream");
        objects.push(cobj);

        let page_id = objects.len() + 1;
        page_ids.push(page_id);
        objects.push(
            format!(
                "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {} {}] /Resources << /Font << /F1 {} 0 R >> >> /Contents {} 0 R >>",
                page_w as u32, page_h as u32, font_id, content_id
            )
            .into_bytes(),
        );
    }

    let kids: String = page_ids
        .iter()
        .map(|id| format!("{id} 0 R"))
        .collect::<Vec<_>>()
        .join(" ");
    objects[0] = b"<< /Type /Catalog /Pages 2 0 R >>".to_vec();
    objects[1] = format!("<< /Type /Pages /Kids [{kids}] /Count {} >>", page_ids.len()).into_bytes();

    let mut pdf = Vec::with_capacity(4096);
    pdf.extend_from_slice(b"%PDF-1.4\n%\xE2\xE3\xCF\xD3\n");
    let mut offsets = Vec::with_capacity(objects.len());
    for (i, body) in objects.iter().enumerate() {
        offsets.push(pdf.len());
        pdf.extend_from_slice(format!("{} 0 obj\n", i + 1).as_bytes());
        pdf.extend_from_slice(body);
        pdf.extend_from_slice(b"\nendobj\n");
    }
    let xref_pos = pdf.len();
    let count = objects.len() + 1;
    pdf.extend_from_slice(format!("xref\n0 {count}\n0000000000 65535 f \n").as_bytes());
    for off in offsets {
        pdf.extend_from_slice(format!("{off:010} 00000 n \n").as_bytes());
    }
    pdf.extend_from_slice(
        format!("trailer\n<< /Size {count} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n")
            .as_bytes(),
    );

    let dest = resolve_qs_output_path(paths, &doc.geom.name, "pdf", output_path);
    if let Some(parent) = dest.parent() {
        let _ = std::fs::create_dir_all(parent);
    }
    write_bytes_atomic(&dest, &pdf)?;
    Ok(CadExportResult {
        path: dest.to_string_lossy().to_string(),
        bytes: pdf.len() as u64,
        width: page_w as u32,
        height: page_h as u32,
        engine: "rasd-qs-pdf".into(),
    })
}

#[allow(dead_code)]
fn _path_ref(_p: &Path) {}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::cad::parser::parse_dxf_str;

    fn sample_qs_doc() -> CadDocument {
        let dxf = "\
0\nSECTION\n2\nTABLES\n0\nTABLE\n2\nLAYER\n\
0\nLAYER\n2\nL-PLNT\n70\n0\n62\n3\n\
0\nLAYER\n2\nL-IRR\n70\n0\n62\n5\n\
0\nENDTAB\n0\nENDSEC\n\
0\nSECTION\n2\nBLOCKS\n\
0\nBLOCK\n2\nPALM_TREE\n10\n0\n20\n0\n\
0\nCIRCLE\n8\n0\n10\n0\n20\n0\n40\n2.0\n\
0\nLINE\n8\n0\n10\n-2\n20\n0\n11\n2\n21\n0\n\
0\nENDBLK\n\
0\nBLOCK\n2\nDRIP_VALVE\n10\n0\n20\n0\n\
0\nCIRCLE\n8\n0\n10\n0\n20\n0\n40\n1.0\n\
0\nENDBLK\n\
0\nENDSEC\n\
0\nSECTION\n2\nENTITIES\n\
0\nINSERT\n8\nL-PLNT\n2\nPALM_TREE\n10\n10\n20\n10\n66\n1\n\
0\nATTRIB\n8\nL-PLNT\n10\n10\n20\n10\n40\n1.0\n2\nSPECIES\n1\nPhoenix\n\
0\nSEQEND\n\
0\nINSERT\n8\nL-PLNT\n2\nPALM_TREE\n10\n30\n20\n10\n\
0\nINSERT\n8\nL-IRR\n2\nDRIP_VALVE\n10\n50\n20\n50\n\
0\nINSERT\n8\nL-PLNT\n2\nPALM_TREE\n10\n10\n20\n100\n67\n1\n410\nLayout1\n\
0\nTEXT\n8\nL-PLNT\n10\n20\n20\n100\n40\n2.0\n1\nDate Palm Tree (Phoenix dactylifera)\n67\n1\n410\nLayout1\n\
0\nENDSEC\n0\nEOF\n";
        let geom = parse_dxf_str(dxf, "softscape.dxf", "dxf", "sha-qs").unwrap();
        CadDocument::new(PathBuf::from("softscape.dxf"), geom, None, None, false)
    }

    #[test]
    fn pick_block_select_similar_schedule_and_legend_matching() {
        let doc = sample_qs_doc();
        assert_eq!(doc.geom.block_defs.len(), 2);
        assert_eq!(doc.geom.block_instances.len(), 4);

        let picked = pick_block(
            &doc,
            &PickBlockRequest {
                space: Some("Model".into()),
                x: 10.5,
                y: 10.0,
                tolerance: 3.0,
                visible_layers: None,
            },
        )
        .expect("should hit PALM_TREE");
        assert_eq!(picked.block_name, "PALM_TREE");
        assert_eq!(picked.layer, "L-PLNT");
        assert_eq!(picked.total_in_space, 2);
        assert_eq!(picked.attribs, vec![("SPECIES".into(), "Phoenix".into())]);

        let sim = select_similar(
            &doc,
            &SelectSimilarRequest {
                space: Some("Model".into()),
                block_name: "PALM_TREE".into(),
                layer_filter: Some("L-PLNT".into()),
                bounds: None,
                visible_layers: None,
            },
        );
        assert_eq!(sim.count, 2);

        let sched = build_block_schedule(
            &doc,
            &BlockScheduleRequest {
                space: Some("Model".into()),
                group_by_layer: true,
                bounds: None,
                visible_layers: None,
            },
        );
        assert_eq!(sched.total_instances, 3);
        assert_eq!(sched.rows.len(), 2);
        assert_eq!(sched.rows[0].block_name, "PALM_TREE");
        assert_eq!(sched.rows[0].qty, 2);
        assert!(sched.rows[0]
            .thumbnail_data_url
            .as_deref()
            .unwrap_or("")
            .starts_with("data:image/png;base64,"));

        let legend = match_drawing_legend(&doc, None);
        assert_eq!(legend.matched_count, 1);
        assert_eq!(legend.matches[0].block_name, "PALM_TREE");
        assert_eq!(
            legend.matches[0].description,
            "Date Palm Tree (Phoenix dactylifera)"
        );
        assert_eq!(legend.matches[0].model_qty, 2);
        assert_eq!(legend.unmatched_blocks, vec!["DRIP_VALVE".to_string()]);
    }

    #[test]
    fn qs_schedule_exports_valid_xlsx_pdf_and_png() {
        let doc = sample_qs_doc();
        let sched = build_block_schedule(
            &doc,
            &BlockScheduleRequest {
                space: Some("Model".into()),
                group_by_layer: true,
                bounds: None,
                visible_layers: None,
            },
        );
        let rows: Vec<QsExportRow> = sched
            .rows
            .iter()
            .map(|r| QsExportRow {
                block_name: r.block_name.clone(),
                custom_name: format!("{} (Custom)", r.block_name),
                layer: r.layer.clone(),
                qty: r.qty,
                include: true,
                thumbnail_data_url: r.thumbnail_data_url.clone(),
            })
            .collect();

        let dir = tempfile::tempdir().unwrap();
        let app_data_dir = dir.path().join(".rasd_data");
        std::fs::create_dir_all(&app_data_dir).unwrap();
        let paths = AppPaths {
            config_file: app_data_dir.join("config.json"),
            db_file: app_data_dir.join(".office_index.db"),
            log_root: dir.path().join("Log"),
            covers_dir: app_data_dir.join(".project_covers"),
            recycle_bin_dir: app_data_dir.join(".recycle_bin"),
            preview_cache_dir: app_data_dir.join(".preview_cache"),
            relations_backup_dir: app_data_dir.join("relations_backup"),
            cad_markups_dir: app_data_dir.join("cad_markups"),
            app_data_dir,
        };

        for (fmt, magic) in [
            ("xlsx", &b"PK\x03\x04"[..]),
            ("pdf", &b"%PDF-1.4"[..]),
            ("png", &b"\x89PNG\r\n\x1a\n"[..]),
        ] {
            let res = export_qs_schedule(
                &doc,
                &QsExportRequest {
                    format: fmt.into(),
                    title: "Landscape QS".into(),
                    lang: "en".into(),
                    rows: rows.clone(),
                    output_path: None,
                },
                &paths,
            )
            .unwrap();
            let bytes = std::fs::read(&res.path).unwrap();
            assert!(bytes.starts_with(magic), "format {fmt} bad magic");
        }
        assert!(!dir.path().join("Log").exists());
    }
}
