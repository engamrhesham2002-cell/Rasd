//! CAD exporters: Ultra-HD anti-aliased PNG (tiny-skia + fontdue) and Vector PDF
//! (custom writer in `pdf.rs` with per-layer Form XObjects + embedded font).

use crate::cad::cache::write_bytes_atomic;
use crate::cad::geometry::{arc_points, merge_bbox, Pt, Rgb};
use crate::cad::model::{CadDocument, CadEntity, ExportOptions, CadExportResult, GeomKind, BBox4};
use crate::cad::text_shape;
use crate::cad::CadError;
use crate::config::AppPaths;
use std::path::{Path, PathBuf};
use std::sync::OnceLock;
use tiny_skia::{Color, FillRule, LineCap, LineJoin, Paint, PathBuilder, Pixmap, Stroke, Transform};

pub const ULTRA_HD_LONG_SIDE: u32 = 5200;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ExportBg {
    Dark,
    Light,
    Blueprint,
}

impl ExportBg {
    pub fn parse(raw: &str) -> Self {
        match raw.trim().to_ascii_lowercase().as_str() {
            "light" | "white" => Self::Light,
            "blueprint" | "blue" => Self::Blueprint,
            _ => Self::Dark,
        }
    }

    pub fn rgb(self) -> Rgb {
        match self {
            Self::Dark => [11, 15, 20],
            Self::Light => [248, 250, 252],
            Self::Blueprint => [10, 36, 66],
        }
    }
}

/// Adapts a CAD color to the export background and monochrome switch.
pub fn adapt_color(rgb: Rgb, bg: ExportBg, monochrome: bool) -> Rgb {
    if monochrome {
        return match bg {
            ExportBg::Light => [15, 23, 42],
            _ => [238, 241, 248],
        };
    }
    let lum = (0.2126 * rgb[0] as f64 + 0.7152 * rgb[1] as f64 + 0.0722 * rgb[2] as f64) / 255.0;
    match bg {
        ExportBg::Light => {
            if lum > 0.80 {
                [30, 41, 59]
            } else {
                rgb
            }
        }
        ExportBg::Blueprint => {
            if lum < 0.08 {
                [238, 241, 248]
            } else {
                rgb
            }
        }
        ExportBg::Dark => {
            if lum < 0.08 {
                [238, 241, 248]
            } else {
                rgb
            }
        }
    }
}

/// Visible entities + fitted bounds for a space/layer/options selection.
pub(crate) struct ExportScene<'a> {
    pub entities: Vec<&'a CadEntity>,
    pub bounds: BBox4,
    pub is_cropped: bool,
}

pub(crate) fn resolve_layer_mask(
    doc: &CadDocument,
    visible_names: Option<&Vec<String>>,
) -> Vec<bool> {
    match visible_names {
        None => doc.geom.layers.iter().map(|l| l.visible).collect(),
        Some(names) => doc.visible_layer_mask(names),
    }
}

pub(crate) fn collect_scene<'a>(doc: &'a CadDocument, opts: &ExportOptions) -> ExportScene<'a> {
    let space_idx = opts
        .space
        .as_deref()
        .and_then(|s| doc.space_index(s))
        .unwrap_or(0);
    let mask = resolve_layer_mask(doc, opts.visible_layers.as_ref());

    let mut bounds: Option<BBox4> = None;
    let mut is_cropped = false;
    if let Some(ref ext) = opts.extents {
        if ext.min_x.is_finite()
            && ext.min_y.is_finite()
            && ext.max_x.is_finite()
            && ext.max_y.is_finite()
        {
            let x0 = ext.min_x.min(ext.max_x);
            let y0 = ext.min_y.min(ext.max_y);
            let x1 = ext.min_x.max(ext.max_x);
            let y1 = ext.min_y.max(ext.max_y);
            if x1 > x0 && y1 > y0 {
                bounds = Some([x0, y0, x1, y1]);
                is_cropped = true;
            }
        }
    }

    let entities: Vec<&CadEntity> = if let Some(crop) = bounds {
        let env = rstar::AABB::from_corners([crop[0], crop[1]], [crop[2], crop[3]]);
        let mut ids: Vec<usize> = doc
            .index
            .locate_in_envelope_intersecting(&env)
            .filter(|item| {
                item.space as usize == space_idx
                    && mask.get(item.layer as usize).copied().unwrap_or(false)
            })
            .map(|item| item.id as usize)
            .collect();
        // Preserve deterministic drawing draw-order.
        ids.sort_unstable();
        ids.into_iter()
            .filter_map(|id| doc.geom.entities.get(id))
            .collect()
    } else {
        doc.geom
            .entities
            .iter()
            .filter(|e| {
                e.space as usize == space_idx
                    && mask.get(e.layer as usize).copied().unwrap_or(false)
            })
            .collect()
    };

    if bounds.is_none() {
        if let Some(sp) = doc.geom.spaces.get(space_idx) {
            if let Some(ext) = sp.extents {
                if ext[2] > ext[0] && ext[3] > ext[1] && ext.iter().all(|v| v.is_finite()) {
                    bounds = Some(ext);
                }
            }
        }
    }
    if bounds.is_none() {
        let mut acc: Option<BBox4> = None;
        for e in &entities {
            acc = Some(match acc {
                Some(a) => merge_bbox(&a, &e.bbox),
                None => e.bbox,
            });
        }
        bounds = acc;
    }
    let mut b = bounds.unwrap_or([0.0, 0.0, 1000.0, 1000.0]);
    if b[2] - b[0] < 1e-9 {
        b[0] -= 0.5;
        b[2] += 0.5;
    }
    if b[3] - b[1] < 1e-9 {
        b[1] -= 0.5;
        b[3] += 0.5;
    }
    ExportScene {
        entities,
        bounds: b,
        is_cropped,
    }
}

/// Fits world bounds into a pixel canvas with Y flipped (image coordinates).
struct FitMap {
    cx: f64,
    cy: f64,
    scale: f64,
    width: f64,
    height: f64,
}

impl FitMap {
    fn new(bounds: BBox4, width: f64, height: f64, margin: f64) -> Self {
        let bw = (bounds[2] - bounds[0]).max(1e-9);
        let bh = (bounds[3] - bounds[1]).max(1e-9);
        let sx = width * (1.0 - 2.0 * margin) / bw;
        let sy = height * (1.0 - 2.0 * margin) / bh;
        Self {
            cx: (bounds[0] + bounds[2]) * 0.5,
            cy: (bounds[1] + bounds[3]) * 0.5,
            scale: sx.min(sy),
            width,
            height,
        }
    }

    fn to_px(&self, p: Pt) -> (f32, f32) {
        let x = self.width * 0.5 + (p[0] - self.cx) * self.scale;
        let y = self.height * 0.5 - (p[1] - self.cy) * self.scale;
        (x as f32, y as f32)
    }
}

fn load_render_font() -> Option<&'static fontdue::Font> {
    static FONT: OnceLock<Option<fontdue::Font>> = OnceLock::new();
    FONT.get_or_init(|| {
        let bytes = text_shape::load_font_data()?;
        fontdue::Font::from_bytes(bytes.as_slice(), fontdue::FontSettings::default()).ok()
    })
    .as_ref()
}

#[allow(clippy::too_many_arguments)]
fn draw_polyline_png(
    pixmap: &mut Pixmap,
    map: &FitMap,
    pts: &[Pt],
    closed: bool,
    rgb: Rgb,
    alpha: u8,
    stroke_w: f32,
    filled: bool,
) {
    if pts.len() < 2 {
        return;
    }
    let mut pb = PathBuilder::new();
    let mut first = true;
    for p in pts {
        let (x, y) = map.to_px(*p);
        if !x.is_finite() || !y.is_finite() {
            continue;
        }
        if first {
            pb.move_to(x, y);
            first = false;
        } else {
            pb.line_to(x, y);
        }
    }
    if closed {
        pb.close();
    }
    let Some(path) = pb.finish() else {
        return;
    };
    let mut paint = Paint {
        anti_alias: true,
        ..Default::default()
    };
    if filled && closed {
        let fa = (alpha as u32 * 70 / 255).max(28) as u8;
        paint.set_color_rgba8(rgb[0], rgb[1], rgb[2], fa);
        pixmap.fill_path(&path, &paint, FillRule::Winding, Transform::identity(), None);
    }
    paint.set_color_rgba8(rgb[0], rgb[1], rgb[2], alpha);
    let stroke = Stroke {
        width: stroke_w,
        line_cap: LineCap::Round,
        line_join: LineJoin::Round,
        ..Default::default()
    };
    pixmap.stroke_path(&path, &paint, &stroke, Transform::identity(), None);
}

#[allow(clippy::too_many_arguments)]
fn draw_text_png(
    pixmap: &mut Pixmap,
    map: &FitMap,
    x: f64,
    y: f64,
    height_world: f64,
    rotation_deg: f64,
    h_align: u8,
    v_align: u8,
    rgb: Rgb,
    text: &str,
    font: &fontdue::Font,
) {
    let px = (height_world * map.scale * 1.35) as f32;
    if !px.is_finite() || px < 4.0 || px > 600.0 {
        return;
    }
    let (x0, y0) = map.to_px([x, y]);
    let w = pixmap.width() as i32;
    let h = pixmap.height() as i32;
    let data = pixmap.data_mut();
    let rad = rotation_deg.to_radians() as f32;
    let rotated = rotation_deg.rem_euclid(360.0).abs() > 0.25
        && (360.0 - rotation_deg.rem_euclid(360.0)).abs() > 0.25;
    // Screen Y points down while CAD world Y points up, so CCW CAD rotation is -rad in screen space.
    let (cos_a, sin_a) = (rad.cos(), -rad.sin());
    let lines: Vec<&str> = text.split('\n').collect();
    let n_lines = lines.len().max(1);
    let cap_h = px * 0.72;
    let line_h = px * 1.25;

    for (line_idx, line) in lines.iter().enumerate() {
        let visual = text_shape::shape_arabic_visual(line);
        if visual.is_empty() {
            continue;
        }
        let line_w: f32 = if h_align == 0 {
            0.0
        } else {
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
        };
        let x_off = match h_align {
            1 => -line_w * 0.5,
            2 => -line_w,
            _ => 0.0,
        };
        let y_off = match v_align {
            0 => (line_idx as f32 - (n_lines - 1) as f32) * line_h,
            1 => -px * 0.20 + (line_idx as f32 - (n_lines - 1) as f32) * line_h,
            2 => cap_h * 0.5 + (line_idx as f32 - (n_lines - 1) as f32 * 0.5) * line_h,
            3 => cap_h + (line_idx as f32) * line_h,
            _ => (line_idx as f32 - (n_lines - 1) as f32) * line_h,
        };
        let mut pen_x = x_off;
        for ch in visual {
            if ch == ' ' {
                pen_x += px * 0.32;
                continue;
            }
            let (metrics, bitmap) = font.rasterize(ch, px);
            let lx0 = pen_x + metrics.xmin as f32;
            let ly0 = y_off - (metrics.ymin + metrics.height as i32) as f32;
            for row in 0..metrics.height {
                for col in 0..metrics.width {
                    let cov = bitmap[row * metrics.width + col];
                    if cov == 0 {
                        continue;
                    }
                    let lx = lx0 + col as f32;
                    let ly = ly0 + row as f32;
                    let (px_i, py) = if rotated {
                        (
                            (x0 + lx * cos_a - ly * sin_a).round() as i32,
                            (y0 + lx * sin_a + ly * cos_a).round() as i32,
                        )
                    } else {
                        ((x0 + lx).round() as i32, (y0 + ly).round() as i32)
                    };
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
}

/// Renders the document to an anti-aliased PNG with `long_side` on its longest edge.
pub fn render_png_bytes(
    doc: &CadDocument,
    opts: &ExportOptions,
    long_side: u32,
) -> Result<(Vec<u8>, u32, u32), CadError> {
    let scene = collect_scene(doc, opts);
    let b = scene.bounds;
    let bw = (b[2] - b[0]).max(1e-9);
    let bh = (b[3] - b[1]).max(1e-9);
    let long = long_side.max(32);
    let (w, h) = if bw >= bh {
        (long, ((long as f64 * bh / bw).round() as u32).max(1))
    } else {
        (((long as f64 * bw / bh).round() as u32).max(1), long)
    };
    let mut pixmap = Pixmap::new(w, h).ok_or_else(|| CadError::InvalidInput("cannot allocate PNG pixmap".into()))?;
    let bg = ExportBg::parse(&opts.background);
    let bg_rgb = bg.rgb();
    pixmap.fill(Color::from_rgba8(bg_rgb[0], bg_rgb[1], bg_rgb[2], 255));
    let margin = if scene.is_cropped { 0.0 } else { 0.035 };
    let map = FitMap::new(b, w as f64, h as f64, margin);
    let stroke_w = ((w.max(h) as f32) / 1800.0).clamp(1.0, 3.2);
    let mono = opts.monochrome;
    let font = if opts.show_text { load_render_font() } else { None };

    // Draw visible raster images (company logos, stamps, aerials) beneath vector linework.
    let space_idx = opts
        .space
        .as_deref()
        .and_then(|s| doc.space_index(s))
        .unwrap_or(0) as u32;
    let mask = resolve_layer_mask(doc, opts.visible_layers.as_ref());
    for img in &doc.geom.images {
        if img.space != space_idx || !mask.get(img.layer as usize).copied().unwrap_or(false) {
            continue;
        }
        if img.bbox[2] < b[0] || img.bbox[0] > b[2] || img.bbox[3] < b[1] || img.bbox[1] > b[3] {
            continue;
        }
        let Ok(src) = Pixmap::decode_png(&img.png_bytes) else {
            continue;
        };
        let sw = src.width().max(1) as f32;
        let sh = src.height().max(1) as f32;
        // Image pixel (0,0) = top-left = origin + v_vec; (sw,0) = origin + u_vec + v_vec; (0,sh) = origin.
        let tl = map.to_px([img.origin[0] + img.v_vec[0], img.origin[1] + img.v_vec[1]]);
        let tr = map.to_px([
            img.origin[0] + img.u_vec[0] + img.v_vec[0],
            img.origin[1] + img.u_vec[1] + img.v_vec[1],
        ]);
        let bl = map.to_px(img.origin);
        let xform = Transform::from_row(
            (tr.0 - tl.0) / sw,
            (tr.1 - tl.1) / sw,
            (bl.0 - tl.0) / sh,
            (bl.1 - tl.1) / sh,
            tl.0,
            tl.1,
        );
        let mut clip_mask = None;
        if img.clip_pts.len() >= 3 {
            let mut pb = PathBuilder::new();
            let p0 = map.to_px(img.clip_pts[0]);
            pb.move_to(p0.0, p0.1);
            for &cp in img.clip_pts.iter().skip(1) {
                let pp = map.to_px(cp);
                pb.line_to(pp.0, pp.1);
            }
            pb.close();
            if let Some(path) = pb.finish() {
                if let Some(mut cm) = tiny_skia::Mask::new(w, h) {
                    cm.fill_path(&path, FillRule::Winding, true, Transform::identity());
                    clip_mask = Some(cm);
                }
            }
        }
        let paint = tiny_skia::PixmapPaint {
            quality: tiny_skia::FilterQuality::Bilinear,
            ..Default::default()
        };
        pixmap.draw_pixmap(0, 0, src.as_ref(), &paint, xform, clip_mask.as_ref());
    }

    for e in &scene.entities {
        let rgb = adapt_color(e.color, bg, mono);
        match &e.kind {
            GeomKind::Polyline { pts, closed, filled } => {
                draw_polyline_png(&mut pixmap, &map, pts, *closed, rgb, 255, stroke_w, *filled);
            }
            GeomKind::Circle { cx, cy, r } => {
                let mut pts = arc_points([*cx, *cy], *r, 0.0, std::f64::consts::TAU, 96);
                pts.pop();
                draw_polyline_png(&mut pixmap, &map, &pts, true, rgb, 255, stroke_w, false);
            }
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
                let pts = arc_points([*cx, *cy], *r, start, sweep.to_radians(), 160);
                draw_polyline_png(&mut pixmap, &map, &pts, sweep >= 359.999, rgb, 255, stroke_w, false);
            }
            GeomKind::Point { x, y } => {
                let (px, py) = map.to_px([*x, *y]);
                let rad = (stroke_w * 1.5).max(1.6);
                let mut pts = Vec::with_capacity(8);
                for i in 0..8 {
                    let a = i as f32 * std::f32::consts::TAU / 8.0;
                    pts.push([px + rad * a.cos(), py + rad * a.sin()]);
                }
                // Draw a filled dot directly.
                let mut pb = PathBuilder::new();
                pb.move_to(pts[0][0], pts[0][1]);
                for p in pts.iter().skip(1) {
                    pb.line_to(p[0], p[1]);
                }
                pb.close();
                if let Some(path) = pb.finish() {
                    let mut paint = Paint {
                        anti_alias: true,
                        ..Default::default()
                    };
                    paint.set_color_rgba8(rgb[0], rgb[1], rgb[2], 255);
                    pixmap.fill_path(&path, &paint, FillRule::Winding, Transform::identity(), None);
                }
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
                if let Some(f) = font {
                    draw_text_png(
                        &mut pixmap,
                        &map,
                        *x,
                        *y,
                        *height,
                        *rotation_deg,
                        *h_align,
                        *v_align,
                        rgb,
                        text,
                        f,
                    );
                }
            }
        }
    }

    let bytes = pixmap
        .encode_png()
        .map_err(|e| CadError::InvalidInput(format!("PNG encode failed: {e}")))?;
    Ok((bytes, w, h))
}

pub(crate) fn export_output_path(paths: &AppPaths, source_name: &str, ext: &str) -> PathBuf {
    let dir = paths.app_data_dir.join("exports");
    let _ = std::fs::create_dir_all(&dir);
    let stem_src = Path::new(source_name)
        .file_stem()
        .and_then(|s| s.to_str())
        .unwrap_or("drawing");
    let stem: String = stem_src
        .chars()
        .map(|c| if c.is_ascii_alphanumeric() || c == '-' || c == '_' { c } else { '-' })
        .collect();
    let stem = if stem.is_empty() {
        "drawing".to_string()
    } else {
        stem
    };
    let ts = chrono::Local::now().format("%Y%m%d-%H%M%S");
    let mut candidate = dir.join(format!("{stem}-{ts}.{ext}"));
    let mut counter = 1;
    while candidate.exists() {
        candidate = dir.join(format!("{stem}-{ts}-{counter}.{ext}"));
        counter += 1;
    }
    candidate
}

/// Ultra-HD 5200px PNG export saved inside `APP_DATA_DIR/exports/`.
pub fn export_png(
    doc: &CadDocument,
    opts: &ExportOptions,
    paths: &AppPaths,
) -> Result<CadExportResult, CadError> {
    let (bytes, w, h) = render_png_bytes(doc, opts, ULTRA_HD_LONG_SIDE)?;
    let path = export_output_path(paths, &doc.geom.name, "png");
    write_bytes_atomic(&path, &bytes)?;
    Ok(CadExportResult {
        path: path.to_string_lossy().to_string(),
        bytes: bytes.len() as u64,
        width: w,
        height: h,
        engine: "tiny-skia-png-5200".to_string(),
    })
}

/// Vector PDF export (per-layer Form XObjects + embedded font) saved in `exports/`.
pub fn export_pdf(
    doc: &CadDocument,
    opts: &ExportOptions,
    paths: &AppPaths,
) -> Result<CadExportResult, CadError> {
    let out = crate::cad::pdf::build_pdf(doc, opts)?;
    let path = export_output_path(paths, &doc.geom.name, "pdf");
    write_bytes_atomic(&path, &out.bytes)?;
    Ok(CadExportResult {
        path: path.to_string_lossy().to_string(),
        bytes: out.bytes.len() as u64,
        width: out.width.max(1),
        height: out.height.max(1),
        engine: "rasd-vector-pdf".to_string(),
    })
}

#[cfg(test)]
pub(crate) mod test_support {
    use crate::cad::geometry::aci_to_rgb;
    use crate::cad::model::{CadEntity, CadDocument, CadEntity as _CadEntity, CadGeomData, CadLayer, CadSpace, GeomKind};
    use std::path::PathBuf;

    pub fn png_dimensions(bytes: &[u8]) -> (u32, u32) {
        assert_eq!(&bytes[0..8], &[0x89, b'P', b'N', b'G', 0x0D, 0x0A, 0x1A, 0x0A]);
        let w = u32::from_be_bytes([bytes[16], bytes[17], bytes[18], bytes[19]]);
        let h = u32::from_be_bytes([bytes[20], bytes[21], bytes[22], bytes[23]]);
        (w, h)
    }

    pub fn sample_doc() -> CadDocument {
        let entities = vec![
            CadEntity {
                space: 0,
                layer: 0,
                color: aci_to_rgb(2),
                kind: GeomKind::Polyline {
                    pts: vec![[0.0, 0.0], [100.0, 0.0], [100.0, 60.0], [0.0, 60.0]],
                    closed: true,
                    filled: false,
                },
                bbox: [0.0, 0.0, 100.0, 60.0],
                block_inst: crate::cad::model::NO_BLOCK_INST,
            },
            CadEntity {
                space: 0,
                layer: 1,
                color: aci_to_rgb(1),
                kind: GeomKind::Circle {
                    cx: 50.0,
                    cy: 30.0,
                    r: 15.0,
                },
                bbox: [35.0, 15.0, 65.0, 45.0],
                block_inst: crate::cad::model::NO_BLOCK_INST,
            },
            CadEntity {
                space: 0,
                layer: 1,
                color: aci_to_rgb(5),
                kind: GeomKind::Text {
                    x: 10.0,
                    y: 40.0,
                    height: 6.0,
                    rotation_deg: 0.0,
                    text: "غرفة 101".into(),
                    h_align: 0,
                    v_align: 0,
                },
                bbox: [10.0, 40.0, 50.0, 46.0],
                block_inst: crate::cad::model::NO_BLOCK_INST,
            },
        ];
        let geom = CadGeomData {
            sha1: "export-test".into(),
            name: "plan.dxf".into(),
            ext: "dxf".into(),
            unit_scale: 1.0,
            unit_label: "m".into(),
            layers: vec![
                CadLayer {
                    name: "A-WALL".into(),
                    color: aci_to_rgb(2),
                    visible: true,
                    frozen: false,
                    off: false,
                    locked: false,
                    entity_count: 1,
                },
                CadLayer {
                    name: "A-ANNO".into(),
                    color: aci_to_rgb(1),
                    visible: true,
                    frozen: false,
                    off: false,
                    locked: false,
                    entity_count: 2,
                },
            ],
            spaces: vec![CadSpace {
                name: "Model".into(),
                paper: false,
                extents: Some([0.0, 0.0, 100.0, 60.0]),
                viewports: vec![],
                entity_count: 3,
            }],
            entities,
            extents: Some([0.0, 0.0, 100.0, 60.0]),
            lod_items: vec![],
            block_instance_count: 0,
            block_defs_used: 0,
            block_defs: vec![],
            block_instances: vec![],
            images: vec![],
        };
        let _ = std::any::type_name::<_CadEntity>();
        CadDocument::new(PathBuf::from("C:/tmp/plan.dxf"), geom, None, None, false)
    }
}

#[cfg(test)]
mod tests {
    use super::test_support::{png_dimensions, sample_doc};
    use super::*;

    #[test]
    fn ultra_hd_png_is_5200px_on_longest_side_and_not_blank() {
        let doc = sample_doc();
        let opts = ExportOptions::default();
        let (bytes, w, h) = render_png_bytes(&doc, &opts, ULTRA_HD_LONG_SIDE).unwrap();
        assert_eq!(w, 5200);
        assert_eq!(h, 3120);
        assert_eq!(png_dimensions(&bytes), (5200, 3120));
        let img = image::load_from_memory(&bytes).unwrap().to_rgba8();
        let bg = ExportBg::Dark.rgb();
        let mut differing = 0usize;
        for px in img.pixels() {
            if px[0] != bg[0] || px[1] != bg[1] || px[2] != bg[2] {
                differing += 1;
            }
        }
        assert!(differing > 2000, "PNG looks blank (differing={differing})");
    }

    #[test]
    fn png_respects_light_blueprint_monochrome_text_and_layer_filters() {
        let doc = sample_doc();
        let mut opts = ExportOptions {
            background: "light".into(),
            monochrome: true,
            show_text: false,
            ..ExportOptions::default()
        };
        let (bytes, w, h) = render_png_bytes(&doc, &opts, 640).unwrap();
        assert_eq!(w, 640);
        assert!(h > 300 && h < 420);
        let img = image::load_from_memory(&bytes).unwrap().to_rgba8();
        // Background is light.
        let c = img.get_pixel(2, 2);
        assert_eq!((c[0], c[1], c[2]), (248, 250, 252));
        // Monochrome geometry is dark.
        let dark = img.pixels().filter(|p| p[0] < 60 && p[1] < 60 && p[2] < 80).count();
        assert!(dark > 100, "expected dark monochrome pixels, got {dark}");

        // Hiding A-ANNO removes the circle; hiding all layers exports nothing.
        opts.visible_layers = Some(vec!["A-WALL".into()]);
        opts.background = "blueprint".into();
        opts.monochrome = false;
        opts.show_text = true;
        let only_wall = collect_scene(&doc, &opts);
        assert_eq!(only_wall.entities.len(), 1);
        assert_eq!(only_wall.entities[0].layer, 0);
        assert_eq!(resolve_layer_mask(&doc, opts.visible_layers.as_ref()), vec![true, false]);
        let _ = render_png_bytes(&doc, &opts, 320).unwrap();
        let none = ExportOptions {
            visible_layers: Some(vec![]),
            ..ExportOptions::default()
        };
        assert!(collect_scene(&doc, &none).entities.is_empty());
        let _ = render_png_bytes(&doc, &none, 320).unwrap();
    }

    #[test]
    fn export_png_and_pdf_write_into_app_data_exports() {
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
            app_data_dir: app_data_dir.clone(),
        };
        let doc = sample_doc();
        let opts = ExportOptions::default();
        let pdf = export_pdf(&doc, &opts, &paths).unwrap();
        let pdf_path = PathBuf::from(&pdf.path);
        assert!(pdf_path.is_file());
        assert!(pdf_path.starts_with(app_data_dir.join("exports")));
        let bytes = std::fs::read(&pdf_path).unwrap();
        assert!(bytes.starts_with(b"%PDF-1.4"));
        assert_eq!(pdf.engine, "rasd-vector-pdf");
        let png = export_png(&doc, &opts, &paths).unwrap();
        assert_eq!(png.width.max(png.height), 5200);
        assert!(PathBuf::from(&png.path).is_file());
        // Source/LOG tree untouched.
        assert!(!root.join("Log").exists());
    }

    #[test]
    fn window_crop_png_and_pdf_cull_and_clip_exact_bounds() {
        let doc = sample_doc();
        // Crop tightly around the circle (35..65, 15..45), using reversed bounds to test normalization.
        let opts = ExportOptions {
            extents: Some(crate::cad::model::WorldBounds {
                min_x: 65.0,
                min_y: 45.0,
                max_x: 35.0,
                max_y: 15.0,
            }),
            background: "dark".into(),
            ..ExportOptions::default()
        };
        let scene = collect_scene(&doc, &opts);
        assert!(scene.is_cropped);
        assert_eq!(scene.bounds, [35.0, 15.0, 65.0, 45.0]);
        // Square crop -> square PNG dimensions.
        let (png, w, h) = render_png_bytes(&doc, &opts, 400).unwrap();
        assert_eq!((w, h), (400, 400));
        assert!(png.len() > 256);

        // Vector PDF emits exact square page and clip operator.
        let pdf = crate::cad::pdf::build_pdf(&doc, &opts).unwrap();
        assert_eq!(pdf.width, pdf.height);
        assert!(pdf.bytes.starts_with(b"%PDF-1.4"));

        // Near-black color adapts to white on dark background.
        assert_eq!(adapt_color([0, 0, 0], ExportBg::Dark, false), [238, 241, 248]);
    }

    #[test]
    #[ignore]
    fn render_verify_dxf_crops() {
        let dxf_path = std::env::var("RASD_VERIFY_DXF").expect("RASD_VERIFY_DXF");
        let out_dir = PathBuf::from(std::env::var("RASD_VERIFY_OUT").expect("RASD_VERIFY_OUT"));
        std::fs::create_dir_all(&out_dir).unwrap();
        let bytes = std::fs::read(&dxf_path).unwrap();
        let geom = crate::cad::parser::parse_dxf_bytes(&bytes, "verify.dxf", "dxf", "verify-sha").unwrap();
        let doc = CadDocument::new(PathBuf::from(&dxf_path), geom, None, None, false);
        eprintln!("Spaces ({}): {:?}", doc.geom.spaces.len(), doc.geom.spaces.iter().map(|s| &s.name).collect::<Vec<_>>());

        // 1. Model overview
        let (png1, _, _) = render_png_bytes(&doc, &ExportOptions {
            space: Some("Model".into()),
            background: "dark".into(),
            show_text: true,
            ..ExportOptions::default()
        }, 1600).unwrap();
        std::fs::write(out_dir.join("verify_model_overview.png"), png1).unwrap();

        // 2. Model valve callout crop around first "10.6" text
        if let Some((vx, vy)) = doc.geom.entities.iter().find_map(|e| {
            if e.space != 0 { return None; }
            match &e.kind {
                GeomKind::Text { x, y, text, .. } if text == "10.6" => Some((*x, *y)),
                _ => None,
            }
        }) {
            let (png2, _, _) = render_png_bytes(&doc, &ExportOptions {
                space: Some("Model".into()),
                background: "dark".into(),
                show_text: true,
                extents: Some(crate::cad::model::WorldBounds {
                    min_x: vx - 12.0,
                    min_y: vy - 9.0,
                    max_x: vx + 8.0,
                    max_y: vy + 11.0,
                }),
                ..ExportOptions::default()
            }, 900).unwrap();
            std::fs::write(out_dir.join("verify_model_valve.png"), png2).unwrap();
        }

        // 3. First Paper Space layout title block + Legend table crop
        if let Some(ps) = doc.geom.spaces.iter().find(|s| s.paper && s.entity_count > 10) {
            eprintln!("Rendering paper space: {} (entities={})", ps.name, ps.entity_count);
            let (png3, _, _) = render_png_bytes(&doc, &ExportOptions {
                space: Some(ps.name.clone()),
                background: "dark".into(),
                show_text: true,
                extents: Some(crate::cad::model::WorldBounds {
                    min_x: 935.0,
                    min_y: 245.0,
                    max_x: 1165.0,
                    max_y: 625.0,
                }),
                ..ExportOptions::default()
            }, 1400).unwrap();
            std::fs::write(out_dir.join("verify_layout_legend_title.png"), png3).unwrap();
        }
    }
}
