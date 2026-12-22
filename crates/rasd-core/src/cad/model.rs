//! Core CAD document model shared by the parser, cache, exporters, OSNAP and
//! Tauri DTO layer. All coordinates are `f64` world units.

use crate::cad::geometry::{bbox_from_points, bbox_merge_opt, rgb_to_hex, Rgb};
use rstar::{RTreeObject, AABB};
use serde::{Deserialize, Serialize};
use std::path::PathBuf;

pub type BBox4 = [f64; 4];

/// Sentinel `CadEntity.block_inst` value for entities not belonging to a tracked block instance.
pub const NO_BLOCK_INST: u32 = u32::MAX;

fn default_no_block_inst() -> u32 {
    NO_BLOCK_INST
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CadLayer {
    pub name: String,
    pub color: Rgb,
    /// Effective initial visibility (false for off/frozen layers and `Defpoints`).
    pub visible: bool,
    pub frozen: bool,
    pub off: bool,
    pub locked: bool,
    pub entity_count: u32,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub enum GeomKind {
    Polyline {
        pts: Vec<[f64; 2]>,
        closed: bool,
        filled: bool,
    },
    Circle {
        cx: f64,
        cy: f64,
        r: f64,
    },
    /// Arc in world coordinates: sweeps counter-clockwise from `start_deg` to `end_deg`.
    Arc {
        cx: f64,
        cy: f64,
        r: f64,
        start_deg: f64,
        end_deg: f64,
    },
    Point {
        x: f64,
        y: f64,
    },
    Text {
        x: f64,
        y: f64,
        height: f64,
        rotation_deg: f64,
        text: String,
        /// Horizontal alignment: 0 = Left, 1 = Center, 2 = Right.
        #[serde(default)]
        h_align: u8,
        /// Vertical alignment: 0 = Baseline, 1 = Bottom, 2 = Middle, 3 = Top.
        #[serde(default)]
        v_align: u8,
    },
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CadEntity {
    pub space: u32,
    pub layer: u32,
    pub color: Rgb,
    pub kind: GeomKind,
    pub bbox: BBox4,
    /// Parent top-level `CadBlockInstance` index, or `NO_BLOCK_INST` (`u32::MAX`) for standalone entities.
    #[serde(default = "default_no_block_inst")]
    pub block_inst: u32,
}

/// Reusable AutoCAD block definition captured for QS thumbnails & catalog lookups.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CadBlockDef {
    pub name: String,
    /// Normalized block-local geometry (capped for fast thumbnail rendering).
    pub preview_prims: Vec<CadEntity>,
    pub local_bbox: Option<BBox4>,
    pub entity_count: u32,
}

/// Top-level `INSERT` instance tracked for `Select Similar`, Block QS, and Auto-Legend matching.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CadBlockInstance {
    pub id: u32,
    pub block_idx: u32,
    pub space: u32,
    pub layer: u32,
    pub insert_pt: [f64; 2],
    pub bbox: BBox4,
    pub scale: [f64; 2],
    pub rotation_deg: f64,
    pub attribs: Vec<(String, String)>,
}

/// Embedded (`OLE2FRAME`) or externally referenced (`IMAGE`/`IMAGEDEF`) raster image.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CadRasterImage {
    pub space: u32,
    pub layer: u32,
    /// Bottom-left corner of the image in world coordinates.
    pub origin: [f64; 2],
    /// Full image width vector in world coordinates (bottom-left -> bottom-right).
    pub u_vec: [f64; 2],
    /// Full image height vector in world coordinates (bottom-left -> top-left).
    pub v_vec: [f64; 2],
    /// Optional clip polygon in world coordinates (empty = unclipped rectangle).
    #[serde(default)]
    pub clip_pts: Vec<[f64; 2]>,
    /// Compact PNG bytes (downscaled to <=1024px longest side).
    pub png_bytes: Vec<u8>,
    pub pixel_width: u32,
    pub pixel_height: u32,
    pub bbox: BBox4,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ViewportInfo {
    pub id: i32,
    pub layer: String,
    pub paper_bbox: BBox4,
    pub model_bbox: BBox4,
    pub frozen_layers: Vec<String>,
    pub status: i32,
    #[serde(default)]
    pub twist_deg: f64,
    #[serde(default)]
    pub target: [f64; 2],
    #[serde(default)]
    pub view_center: [f64; 2],
    #[serde(default)]
    pub is_paper_sheet: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CadSpace {
    pub name: String,
    pub paper: bool,
    pub extents: Option<BBox4>,
    pub viewports: Vec<ViewportInfo>,
    pub entity_count: u32,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct LodItem {
    /// Index into `entities`.
    pub entity: u32,
    pub x: f64,
    pub y: f64,
    /// Bounding box diagonal used for LOD size culling.
    pub size: f64,
}

/// Serializable geometry payload stored in the `.rcad` binary cache.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CadGeomData {
    pub sha1: String,
    pub name: String,
    pub ext: String,
    pub unit_scale: f64,
    pub unit_label: String,
    pub layers: Vec<CadLayer>,
    pub spaces: Vec<CadSpace>,
    pub entities: Vec<CadEntity>,
    pub extents: Option<BBox4>,
    pub lod_items: Vec<LodItem>,
    pub block_instance_count: u32,
    pub block_defs_used: u32,
    #[serde(default)]
    pub block_defs: Vec<CadBlockDef>,
    #[serde(default)]
    pub block_instances: Vec<CadBlockInstance>,
    #[serde(default)]
    pub images: Vec<CadRasterImage>,
}

#[derive(Clone, Debug)]
pub struct EntityIndex {
    pub id: u32,
    pub space: u32,
    pub layer: u32,
    /// Precomputed world bounding-box diagonal for O(1) sub-pixel culling & LOD ranking.
    pub diag: f32,
    pub bbox: BBox4,
}

impl RTreeObject for EntityIndex {
    type Envelope = AABB<[f64; 2]>;

    fn envelope(&self) -> Self::Envelope {
        let mut b = self.bbox;
        // rstar accepts degenerate AABBs, but pad tiny epsilon for robust queries.
        if b[2] <= b[0] {
            b[0] -= 1e-9;
            b[2] += 1e-9;
        }
        if b[3] <= b[1] {
            b[1] -= 1e-9;
            b[3] += 1e-9;
        }
        AABB::from_corners([b[0], b[1]], [b[2], b[3]])
    }
}

/// Loaded, indexed CAD document kept in memory only while a viewer window is open.
pub struct CadDocument {
    pub path: PathBuf,
    pub geom: CadGeomData,
    pub index: rstar::RTree<EntityIndex>,
    pub converter_used: Option<String>,
    pub dxf_path: Option<PathBuf>,
    pub from_cache: bool,
}

impl CadDocument {
    pub fn rebuild_index(geom: &CadGeomData) -> rstar::RTree<EntityIndex> {
        let entries: Vec<EntityIndex> = geom
            .entities
            .iter()
            .enumerate()
            .map(|(i, e)| {
                let b = e.bbox;
                let diag = (b[2] - b[0]).hypot(b[3] - b[1]) as f32;
                EntityIndex {
                    id: i as u32,
                    space: e.space,
                    layer: e.layer,
                    diag: if diag.is_finite() { diag } else { 0.0 },
                    bbox: b,
                }
            })
            .collect();
        rstar::RTree::bulk_load(entries)
    }

    pub fn new(
        path: PathBuf,
        geom: CadGeomData,
        converter_used: Option<String>,
        dxf_path: Option<PathBuf>,
        from_cache: bool,
    ) -> Self {
        let index = Self::rebuild_index(&geom);
        Self {
            path,
            geom,
            index,
            converter_used,
            dxf_path,
            from_cache,
        }
    }

    pub fn space_index(&self, name: &str) -> Option<usize> {
        self.geom
            .spaces
            .iter()
            .position(|s| s.name.eq_ignore_ascii_case(name))
    }

    /// Resolves the visible layer index set from layer names. `names` is matched
    /// case-insensitively; unknown names are ignored.
    pub fn visible_layer_mask(&self, names: &[String]) -> Vec<bool> {
        let mut set = vec![false; self.geom.layers.len()];
        for n in names {
            let trimmed = n.trim();
            if let Some(idx) = self
                .geom
                .layers
                .iter()
                .position(|l| l.name.eq_ignore_ascii_case(trimmed))
            {
                set[idx] = true;
            }
        }
        set
    }

    pub fn to_dto(&self) -> CadDocumentDto {
        CadDocumentDto {
            path: self.path.to_string_lossy().to_string(),
            sha1: self.geom.sha1.clone(),
            name: self.geom.name.clone(),
            ext: self.geom.ext.clone(),
            from_cache: self.from_cache,
            converter_used: self.converter_used.clone(),
            layers: self
                .geom
                .layers
                .iter()
                .map(|l| CadLayerDto {
                    name: l.name.clone(),
                    color: l.color,
                    hex: rgb_to_hex(l.color),
                    visible: l.visible,
                    frozen: l.frozen,
                    off: l.off,
                    locked: l.locked,
                    entity_count: l.entity_count,
                })
                .collect(),
            spaces: self
                .geom
                .spaces
                .iter()
                .map(|s| CadSpaceDto {
                    name: s.name.clone(),
                    paper: s.paper,
                    extents: s.extents,
                    entity_count: s.entity_count,
                    viewport_count: s.viewports.len() as u32,
                    viewports: s
                        .viewports
                        .iter()
                        .map(|v| CadViewportDto {
                            id: v.id,
                            layer: v.layer.clone(),
                            paper_bbox: v.paper_bbox,
                            model_bbox: v.model_bbox,
                            frozen_layers: v.frozen_layers.clone(),
                            status: v.status,
                        })
                        .collect(),
                })
                .collect(),
            default_space: self
                .geom
                .spaces
                .first()
                .map(|s| s.name.clone())
                .unwrap_or_else(|| "Model".to_string()),
            extents: self.geom.extents,
            block_instance_count: self.geom.block_instance_count,
            block_defs_used: self.geom.block_defs_used,
            entity_count: self.geom.entities.len() as u32,
            lod_count: self.geom.lod_items.len() as u32,
            unit_scale: self.geom.unit_scale,
            unit_label: self.geom.unit_label.clone(),
        }
    }
}

// ---------------------------------------------------------------------------
// DTOs (camelCase for TypeScript)
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct CadLayerDto {
    pub name: String,
    pub color: Rgb,
    pub hex: String,
    pub visible: bool,
    pub frozen: bool,
    pub off: bool,
    pub locked: bool,
    pub entity_count: u32,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct CadViewportDto {
    pub id: i32,
    pub layer: String,
    pub paper_bbox: BBox4,
    pub model_bbox: BBox4,
    pub frozen_layers: Vec<String>,
    pub status: i32,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct CadSpaceDto {
    pub name: String,
    pub paper: bool,
    pub extents: Option<BBox4>,
    pub viewports: Vec<CadViewportDto>,
    pub entity_count: u32,
    #[serde(default)]
    pub viewport_count: u32,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct CadDocumentDto {
    pub path: String,
    pub sha1: String,
    pub name: String,
    pub ext: String,
    pub from_cache: bool,
    pub converter_used: Option<String>,
    pub layers: Vec<CadLayerDto>,
    pub spaces: Vec<CadSpaceDto>,
    pub default_space: String,
    pub extents: Option<BBox4>,
    pub block_instance_count: u32,
    pub block_defs_used: u32,
    pub entity_count: u32,
    pub lod_count: u32,
    pub unit_scale: f64,
    pub unit_label: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct CadConverterMissingDto {
    pub path: String,
    pub name: String,
    pub size_bytes: u64,
    pub thumbnail_data_url: Option<String>,
    pub configured_path: Option<String>,
    pub detected_path: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(tag = "status", rename_all = "camelCase")]
pub enum CadLoadState {
    #[serde(rename_all = "camelCase")]
    Ready { document: CadDocumentDto },
    #[serde(rename_all = "camelCase")]
    ConverterMissing { missing: CadConverterMissingDto },
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct WorldBounds {
    pub min_x: f64,
    pub min_y: f64,
    pub max_x: f64,
    pub max_y: f64,
}

impl WorldBounds {
    pub fn from_bbox(b: BBox4) -> Self {
        Self {
            min_x: b[0],
            min_y: b[1],
            max_x: b[2],
            max_y: b[3],
        }
    }

    pub fn width(&self) -> f64 {
        (self.max_x - self.min_x).max(0.0)
    }

    pub fn height(&self) -> f64 {
        (self.max_y - self.min_y).max(0.0)
    }

    pub fn center(&self) -> [f64; 2] {
        [
            (self.min_x + self.max_x) * 0.5,
            (self.min_y + self.max_y) * 0.5,
        ]
    }

    pub fn is_valid(&self) -> bool {
        self.min_x.is_finite()
            && self.min_y.is_finite()
            && self.max_x.is_finite()
            && self.max_y.is_finite()
            && self.max_x > self.min_x
            && self.max_y > self.min_y
    }
}

fn default_units_per_px() -> f64 {
    1.0
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ViewportRequest {
    pub space: Option<String>,
    pub bounds: WorldBounds,
    /// `None` uses the document's default layer visibility; `Some(list)` shows only
    /// the listed layers (`Some([])` shows nothing).
    #[serde(default)]
    pub visible_layers: Option<Vec<String>>,
    #[serde(default)]
    pub monochrome: bool,
    #[serde(default)]
    pub show_text: bool,
    #[serde(default)]
    pub lod: bool,
    #[serde(default = "default_units_per_px")]
    pub units_per_px: f64,
    /// Optional viewport canvas width in CSS/device pixels (improves `pixel_world` accuracy).
    #[serde(default)]
    pub viewport_w: Option<f64>,
    /// Optional viewport canvas height in CSS/device pixels.
    #[serde(default)]
    pub viewport_h: Option<f64>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct SnapRequest {
    pub space: Option<String>,
    pub x: f64,
    pub y: f64,
    pub radius: f64,
    /// `None` uses the document's default layer visibility; `Some(list)` restricts
    /// snapping to the listed layers.
    #[serde(default)]
    pub visible_layers: Option<Vec<String>>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SnapResult {
    pub x: f64,
    pub y: f64,
    /// `endpoint` | `midpoint` | `center`
    pub kind: String,
    pub layer: String,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ExportOptions {
    pub space: Option<String>,
    /// `None` uses the document's default layer visibility; `Some(list)` exports
    /// only the listed layers (`Some([])` exports an empty drawing).
    #[serde(default)]
    pub visible_layers: Option<Vec<String>>,
    /// `dark` | `light` | `blueprint`
    #[serde(default = "default_background")]
    pub background: String,
    #[serde(default)]
    pub monochrome: bool,
    #[serde(default = "default_true")]
    pub show_text: bool,
    #[serde(default, alias = "cropWorld", alias = "cropBounds")]
    pub extents: Option<WorldBounds>,
}

fn default_background() -> String {
    "dark".to_string()
}

fn default_true() -> bool {
    true
}

impl Default for ExportOptions {
    fn default() -> Self {
        Self {
            space: None,
            visible_layers: None,
            background: default_background(),
            monochrome: false,
            show_text: true,
            extents: None,
        }
    }
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct CadExportResult {
    pub path: String,
    pub bytes: u64,
    pub width: u32,
    pub height: u32,
    pub engine: String,
}

/// Bounding box of an entity's geometry, forgiving empty/degenerate shapes.
pub fn entity_bbox(kind: &GeomKind) -> BBox4 {
    let b = match kind {
        GeomKind::Polyline { pts, .. } => bbox_from_points(pts).unwrap_or([0.0, 0.0, 0.0, 0.0]),
        GeomKind::Circle { cx, cy, r } => [cx - r, cy - r, cx + r, cy + r],
        GeomKind::Arc {
            cx,
            cy,
            r,
            start_deg,
            end_deg,
        } => {
            let start = start_deg.to_radians();
            let mut sweep = (end_deg - start_deg).rem_euclid(360.0);
            if sweep <= 1e-9 {
                sweep = 360.0;
            }
            let pts = crate::cad::geometry::arc_points(
                [*cx, *cy],
                *r,
                start,
                sweep.to_radians(),
                128,
            );
            bbox_from_points(&pts).unwrap_or([cx - r, cy - r, cx + r, cy + r])
        }
        GeomKind::Point { x, y } => [*x, *y, *x, *y],
        GeomKind::Text {
            x,
            y,
            height,
            rotation_deg,
            text,
            h_align,
            v_align,
        } => {
            let h = height.abs().max(1e-6);
            let mut line_count = 0usize;
            let mut max_chars = 0usize;
            for line in text.split('\n') {
                line_count += 1;
                max_chars = max_chars.max(line.chars().count());
            }
            let line_count = line_count.max(1);
            let w = (max_chars.max(1) as f64 * h * 0.65).max(h * 0.5);
            let line_step = h * 1.35;
            let total_h = h + (line_count - 1) as f64 * line_step;
            let (lx0, lx1) = match h_align {
                1 => (-w * 0.5, w * 0.5),
                2 => (-w, 0.0),
                _ => (0.0, w),
            };
            let (ly0, ly1) = match v_align {
                0 => (-h * 0.25, total_h),
                1 => (0.0, total_h),
                2 => (-total_h * 0.5, total_h * 0.5),
                3 => (-total_h, 0.0),
                _ => (0.0, total_h),
            };
            let rad = rotation_deg.to_radians();
            let (sin_r, cos_r) = rad.sin_cos();
            let corners = [
                [lx0, ly0],
                [lx1, ly0],
                [lx1, ly1],
                [lx0, ly1],
            ];
            let mut min_x = f64::INFINITY;
            let mut min_y = f64::INFINITY;
            let mut max_x = f64::NEG_INFINITY;
            let mut max_y = f64::NEG_INFINITY;
            for [lx, ly] in corners {
                let wx = *x + lx * cos_r - ly * sin_r;
                let wy = *y + lx * sin_r + ly * cos_r;
                min_x = min_x.min(wx);
                min_y = min_y.min(wy);
                max_x = max_x.max(wx);
                max_y = max_y.max(wy);
            }
            [min_x, min_y, max_x, max_y]
        }
    };
    b
}

pub fn union_optional(a: Option<BBox4>, b: Option<BBox4>) -> Option<BBox4> {
    bbox_merge_opt(a, b)
}
