//! Primitive DXF entity → `GeomKind` conversion (with OCS + block transforms).

use super::helpers::*;
use super::*;
use crate::cad::geometry::{arc_points, Affine, Pt};
use crate::cad::model::CadRasterImage;
use std::io::Cursor;
use std::path::{Path, PathBuf};

const MAX_RASTER_DIM: u32 = 1024;

/// Decodes raw PNG/JPEG/BMP/GIF/TIFF/WebP bytes via `image` crate, downscaling
/// images larger than `MAX_RASTER_DIM` to keep `.rcad` caches compact and rendering 60fps.
pub(crate) fn decode_and_downscale_to_png(raw: &[u8]) -> Option<(Vec<u8>, u32, u32)> {
    let img = image::load_from_memory(raw).ok()?;
    let (w, h) = (img.width(), img.height());
    if w == 0 || h == 0 {
        return None;
    }
    let scaled = if w > MAX_RASTER_DIM || h > MAX_RASTER_DIM {
        img.resize(
            MAX_RASTER_DIM,
            MAX_RASTER_DIM,
            image::imageops::FilterType::Triangle,
        )
    } else {
        img
    };
    let (sw, sh) = (scaled.width(), scaled.height());
    let mut out = Cursor::new(Vec::new());
    scaled.write_to(&mut out, image::ImageFormat::Png).ok()?;
    Some((out.into_inner(), sw, sh))
}

/// Scans an OLE2FRAME binary payload for embedded PNG, JPEG, BMP, or Windows DIB
/// (`BITMAPINFOHEADER`) images in 100% pure Rust.
pub(crate) fn extract_ole2_image(raw: &[u8]) -> Option<(Vec<u8>, u32, u32)> {
    if raw.len() < 32 {
        return None;
    }
    const PNG_SIG: &[u8] = b"\x89PNG\r\n\x1a\n";
    if let Some(start) = raw.windows(PNG_SIG.len()).position(|w| w == PNG_SIG) {
        let slice = &raw[start..];
        if let Some(iend) = slice.windows(4).position(|w| w == b"IEND") {
            let end = (iend + 8).min(slice.len());
            if let Some(res) = decode_and_downscale_to_png(&slice[..end]) {
                return Some(res);
            }
        }
        if let Some(res) = decode_and_downscale_to_png(slice) {
            return Some(res);
        }
    }
    const JPG_SIG: &[u8] = &[0xFF, 0xD8, 0xFF];
    if let Some(start) = raw.windows(3).position(|w| w == JPG_SIG) {
        let slice = &raw[start..];
        if let Some(res) = decode_and_downscale_to_png(slice) {
            return Some(res);
        }
    }
    for start in 0..raw.len().saturating_sub(54) {
        if raw[start] == b'B' && raw[start + 1] == b'M' {
            let fsize = u32::from_le_bytes([
                raw[start + 2],
                raw[start + 3],
                raw[start + 4],
                raw[start + 5],
            ]) as usize;
            if fsize >= 54 && start + fsize <= raw.len() {
                if let Some(res) = decode_and_downscale_to_png(&raw[start..start + fsize]) {
                    return Some(res);
                }
            }
        }
    }
    for start in 0..raw.len().saturating_sub(44) {
        if raw[start..start + 4] == [40, 0, 0, 0] {
            let w = i32::from_le_bytes([
                raw[start + 4],
                raw[start + 5],
                raw[start + 6],
                raw[start + 7],
            ]);
            let h_raw = i32::from_le_bytes([
                raw[start + 8],
                raw[start + 9],
                raw[start + 10],
                raw[start + 11],
            ]);
            let planes = u16::from_le_bytes([raw[start + 12], raw[start + 13]]);
            let bpp = u16::from_le_bytes([raw[start + 14], raw[start + 15]]);
            let comp = u32::from_le_bytes([
                raw[start + 16],
                raw[start + 17],
                raw[start + 18],
                raw[start + 19],
            ]);
            let h = h_raw.abs();
            if planes == 1
                && (4..=4096).contains(&w)
                && (4..=4096).contains(&h)
                && matches!(bpp, 1 | 4 | 8 | 24 | 32)
                && comp <= 3
            {
                let colors_used = u32::from_le_bytes([
                    raw[start + 32],
                    raw[start + 33],
                    raw[start + 34],
                    raw[start + 35],
                ]);
                let palette_entries = if bpp <= 8 {
                    if colors_used > 0 && colors_used <= 256 {
                        colors_used
                    } else {
                        1u32 << bpp
                    }
                } else {
                    0
                };
                let data_offset = 14u32 + 40 + palette_entries * 4;
                let row_bytes = (w as usize * bpp as usize).div_ceil(32) * 4;
                let pixel_bytes = row_bytes.saturating_mul(h as usize);
                let dib_len = (40 + palette_entries as usize * 4 + pixel_bytes).min(raw.len() - start);
                let total_size = (14 + dib_len) as u32;
                let mut bmp = Vec::with_capacity(14 + dib_len);
                bmp.extend_from_slice(b"BM");
                bmp.extend_from_slice(&total_size.to_le_bytes());
                bmp.extend_from_slice(&0u32.to_le_bytes());
                bmp.extend_from_slice(&data_offset.to_le_bytes());
                bmp.extend_from_slice(&raw[start..start + dib_len]);
                if let Some(res) = decode_and_downscale_to_png(&bmp) {
                    return Some(res);
                }
            }
        }
    }
    None
}

fn resolve_image_file_readonly(raw_path: &str, source_dir: Option<&Path>) -> Option<PathBuf> {
    let trimmed = raw_path.trim().trim_matches('"');
    if trimmed.is_empty() {
        return None;
    }
    let direct = PathBuf::from(trimmed);
    if direct.is_file() {
        return Some(direct);
    }
    let file_name = trimmed
        .rsplit(['/', '\\'])
        .next()
        .filter(|s| !s.is_empty())?;
    let base = source_dir?;
    let candidates = [
        base.join(trimmed),
        base.join(file_name),
        base.join("Images").join(file_name),
        base.join("images").join(file_name),
        base.join("Xrefs").join(file_name),
        base.join("xrefs").join(file_name),
        base.join("Logos").join(file_name),
    ];
    candidates.into_iter().find(|p| p.is_file())
}

fn decode_hex_310(pairs: &[(i32, String)]) -> Vec<u8> {
    let mut out = Vec::new();
    for (code, val) in pairs {
        if *code != 310 {
            continue;
        }
        let s = val.trim();
        let bytes = s.as_bytes();
        let mut i = 0;
        while i + 1 < bytes.len() {
            let hi = (bytes[i] as char).to_digit(16);
            let lo = (bytes[i + 1] as char).to_digit(16);
            if let (Some(h), Some(l)) = (hi, lo) {
                out.push(((h << 4) | l) as u8);
            }
            i += 2;
        }
    }
    out
}

/// Returns the entity pairs before any `101` (Embedded Object, AutoCAD 2018+ MTEXT columns)
/// or `1001` (XDATA) section so embedded group codes never overwrite primary entity properties.
fn slice_before_embedded(pairs: &[(i32, String)]) -> &[(i32, String)] {
    let end = pairs
        .iter()
        .position(|(c, _)| *c == 101 || *c == 1001)
        .unwrap_or(pairs.len());
    &pairs[..end]
}

/// Transforms a text entity's local rotation, height, and alignment through an affine.
fn transform_text_basis(
    xform: &Affine,
    local_rot_deg: f64,
    height: f64,
    mut h_align: u8,
    mut v_align: u8,
) -> (f64, f64, u8, u8) {
    let r = local_rot_deg.to_radians();
    let (sin_r, cos_r) = r.sin_cos();
    let tx = xform.a * cos_r + xform.b * sin_r;
    let ty = xform.d * cos_r + xform.e * sin_r;
    let yx = -xform.a * sin_r + xform.b * cos_r;
    let yy = -xform.d * sin_r + xform.e * cos_r;
    let y_scale = yx.hypot(yy);
    let eff_scale = if y_scale > 1e-12 {
        y_scale
    } else {
        xform.uniform_scale().max(1e-9)
    };
    let mut world_rot_deg = if tx.abs() + ty.abs() > 1e-12 {
        ty.atan2(tx).to_degrees()
    } else {
        local_rot_deg + xform.rotation_deg()
    };
    if xform.determinant() < 0.0 {
        let norm = world_rot_deg.rem_euclid(360.0);
        if norm > 90.0 && norm <= 270.0 {
            world_rot_deg = (norm + 180.0).rem_euclid(360.0);
            h_align = match h_align {
                0 => 2,
                2 => 0,
                other => other,
            };
        } else {
            v_align = match v_align {
                0 | 1 => 3,
                3 => 1,
                other => other,
            };
        }
    }
    (height * eff_scale, world_rot_deg, h_align, v_align)
}

/// True when the affine is a (possibly mirrored) uniform similarity.
fn is_conformal(m: &Affine) -> bool {
    let det = m.determinant();
    if det.abs() < 1e-15 {
        return false;
    }
    let c1 = m.a * m.a + m.d * m.d;
    let c2 = m.b * m.b + m.e * m.e;
    let dot = m.a * m.b + m.d * m.e;
    let scale = c1.max(c2).max(1e-15);
    ((c1 - c2).abs() / scale < 1e-9) && (dot.abs() / scale < 1e-9)
}

fn opt_xy(pairs: &[(i32, String)], xc: i32, yc: i32) -> Option<Pt> {
    match (get_f64(pairs, xc), get_f64(pairs, yc)) {
        (Some(x), Some(y)) => Some([x, y]),
        _ => None,
    }
}

fn lw_vertices(pairs: &[(i32, String)]) -> Vec<(Pt, f64)> {
    let mut verts: Vec<(Pt, f64)> = Vec::new();
    let mut cur_x: Option<f64> = None;
    let mut cur_pt: Option<Pt> = None;
    let mut cur_b = 0.0f64;
    let flush = |verts: &mut Vec<(Pt, f64)>, cur_pt: &mut Option<Pt>, cur_b: &mut f64| {
        if let Some(p) = cur_pt.take() {
            verts.push((p, *cur_b));
        }
        *cur_b = 0.0;
    };
    for (code, val) in pairs {
        match *code {
            10 => {
                flush(&mut verts, &mut cur_pt, &mut cur_b);
                cur_x = val
                    .trim()
                    .parse::<f64>()
                    .ok()
                    .filter(|v| v.is_finite());
            }
            20 => {
                if let Some(x) = cur_x.take() {
                    if let Ok(y) = val.trim().parse::<f64>() {
                        if y.is_finite() {
                            cur_pt = Some([x, y]);
                        }
                    }
                }
            }
            42 => {
                cur_b = val
                    .trim()
                    .parse::<f64>()
                    .ok()
                    .filter(|v| v.is_finite())
                    .unwrap_or(0.0);
            }
            _ => {}
        }
    }
    flush(&mut verts, &mut cur_pt, &mut cur_b);
    verts
}

fn spline_from_pairs(pairs: &[(i32, String)]) -> (usize, Vec<Pt>, Vec<f64>, Vec<Pt>) {
    let degree = get_i32_or(pairs, 71, 3).max(1) as usize;
    let mut knots: Vec<f64> = Vec::new();
    let mut ctrl: Vec<Pt> = Vec::new();
    let mut fit: Vec<Pt> = Vec::new();
    let mut i = 0usize;
    while i < pairs.len() {
        let code = pairs[i].0;
        let val = pairs[i].1.trim();
        match code {
            40 => {
                if let Ok(v) = val.parse::<f64>() {
                    if v.is_finite() {
                        knots.push(v);
                    }
                }
            }
            10 | 11 => {
                if let Ok(x) = val.parse::<f64>() {
                    let yc = code + 10;
                    let y = if i + 1 < pairs.len() && pairs[i + 1].0 == yc {
                        let v = pairs[i + 1].1.trim().parse::<f64>().unwrap_or(0.0);
                        i += 1;
                        v
                    } else {
                        0.0
                    };
                    if x.is_finite() && y.is_finite() {
                        if code == 10 {
                            ctrl.push([x, y]);
                        } else {
                            fit.push([x, y]);
                        }
                    }
                }
            }
            _ => {}
        }
        i += 1;
    }
    (degree, ctrl, knots, fit)
}

fn leader_vertices(pairs: &[(i32, String)]) -> Vec<Pt> {
    let mut verts: Vec<Pt> = Vec::new();
    let mut pending_x: Option<f64> = None;
    for (code, val) in pairs {
        match *code {
            10 => {
                pending_x = val
                    .trim()
                    .parse::<f64>()
                    .ok()
                    .filter(|v| v.is_finite());
            }
            20 => {
                if let Some(x) = pending_x.take() {
                    if let Ok(y) = val.trim().parse::<f64>() {
                        if y.is_finite() {
                            verts.push([x, y]);
                        }
                    }
                }
            }
            _ => {}
        }
    }
    verts
}

impl Parser {
    pub(super) fn process_primitive(
        &mut self,
        r: &RawEntity,
        space: usize,
        ctx: Option<InheritCtx>,
        xform: &Affine,
    ) {
        let pairs = &r.pairs;
        let raw_layer = Self::raw_layer_name(r);
        let layer = self.effective_layer(raw_layer, ctx);
        let color = self.effective_color(pairs, layer, ctx);
        let ext = get_extrusion(pairs);
        let ocs = ocs_affine(ext);
        let comb = xform.compose(&ocs);

        match r.kind.as_str() {
            "LINE" => {
                if let (Some(a), Some(b)) = (opt_xy(pairs, 10, 20), opt_xy(pairs, 11, 21)) {
                    let a = xform.apply(a);
                    let b = xform.apply(b);
                    if (a[0] - b[0]).abs() > 1e-12 || (a[1] - b[1]).abs() > 1e-12 {
                        self.push_geom(
                            space,
                            layer,
                            color,
                            GeomKind::Polyline {
                                pts: vec![a, b],
                                closed: false,
                                filled: false,
                            },
                        );
                    }
                }
            }
            "LWPOLYLINE" => {
                let closed = get_i32_or(pairs, 70, 0) & 1 != 0;
                let verts = lw_vertices(pairs);
                if verts.is_empty() {
                    return;
                }
                let mut pts: Vec<Pt> = Vec::with_capacity(verts.len());
                for p in polyline_with_bulges(&verts, closed) {
                    let wp = comb.apply(p);
                    if let Some(&prev) = pts.last() {
                        if (wp[0] - prev[0]).abs() <= 1e-9 && (wp[1] - prev[1]).abs() <= 1e-9 {
                            continue;
                        }
                    }
                    pts.push(wp);
                }
                if pts.len() >= 2 {
                    self.push_geom(
                        space,
                        layer,
                        color,
                        GeomKind::Polyline {
                            pts,
                            closed,
                            filled: false,
                        },
                    );
                }
            }
            "CIRCLE" => {
                let Some(c) = opt_xy(pairs, 10, 20) else {
                    return;
                };
                let rad = get_f64_or(pairs, 40, 0.0).abs();
                if rad <= 1e-12 {
                    return;
                }
                if is_conformal(&comb) {
                    let cw = comb.apply(c);
                    let rw = rad * comb.uniform_scale();
                    self.push_geom(
                        space,
                        layer,
                        color,
                        GeomKind::Circle {
                            cx: cw[0],
                            cy: cw[1],
                            r: rw,
                        },
                    );
                } else {
                    let mut local = arc_points(c, rad, 0.0, std::f64::consts::TAU, 64);
                    local.pop();
                    let pts: Vec<Pt> = local.iter().map(|p| comb.apply(*p)).collect();
                    self.push_geom(
                        space,
                        layer,
                        color,
                        GeomKind::Polyline {
                            pts,
                            closed: true,
                            filled: false,
                        },
                    );
                }
            }
            "ARC" => {
                let Some(c) = opt_xy(pairs, 10, 20) else {
                    return;
                };
                let rad = get_f64_or(pairs, 40, 0.0).abs();
                if rad <= 1e-12 {
                    return;
                }
                let start = get_f64_or(pairs, 50, 0.0);
                let end = get_f64_or(pairs, 51, 360.0);
                if is_conformal(&comb) {
                    let (cw, rw, s, e) = transform_arc(c, rad, start, end, &comb);
                    self.push_geom(
                        space,
                        layer,
                        color,
                        GeomKind::Arc {
                            cx: cw[0],
                            cy: cw[1],
                            r: rw,
                            start_deg: s,
                            end_deg: e,
                        },
                    );
                } else {
                    let mut sweep = (end - start).rem_euclid(360.0);
                    if sweep <= 1e-9 {
                        sweep = 360.0;
                    }
                    let local = arc_points(c, rad, start.to_radians(), sweep.to_radians(), 128);
                    let pts: Vec<Pt> = local.iter().map(|p| comb.apply(*p)).collect();
                    self.push_geom(
                        space,
                        layer,
                        color,
                        GeomKind::Polyline {
                            pts,
                            closed: sweep >= 359.999,
                            filled: false,
                        },
                    );
                }
            }
            "ELLIPSE" => {
                let Some(c) = opt_xy(pairs, 10, 20) else {
                    return;
                };
                let Some(maj) = opt_xy(pairs, 11, 21) else {
                    return;
                };
                let ratio = get_f64_or(pairs, 40, 1.0).abs().max(1e-6);
                let start = get_f64_or(pairs, 41, 0.0);
                let end = get_f64_or(pairs, 42, std::f64::consts::TAU);
                let (local, full) = ellipse_points(c[0], c[1], maj[0], maj[1], ratio, start, end);
                let pts: Vec<Pt> = local.iter().map(|p| xform.apply(*p)).collect();
                if pts.len() >= 2 {
                    self.push_geom(
                        space,
                        layer,
                        color,
                        GeomKind::Polyline {
                            pts,
                            closed: full,
                            filled: false,
                        },
                    );
                }
            }
            "SPLINE" => {
                let (degree, ctrl, knots, fit) = spline_from_pairs(pairs);
                let local = if ctrl.len() >= 2 {
                    spline_points(degree, &ctrl, &knots, &fit)
                } else {
                    fit
                };
                let pts: Vec<Pt> = local.iter().map(|p| xform.apply(*p)).collect();
                if pts.len() >= 2 {
                    let closed = get_i32_or(pairs, 70, 0) & 1 != 0;
                    self.push_geom(
                        space,
                        layer,
                        color,
                        GeomKind::Polyline {
                            pts,
                            closed,
                            filled: false,
                        },
                    );
                }
            }
            "SOLID" | "TRACE" | "3DFACE" => {
                let p10 = opt_xy(pairs, 10, 20);
                let p11 = opt_xy(pairs, 11, 21);
                let p12 = opt_xy(pairs, 12, 22);
                let p13 = opt_xy(pairs, 13, 23);
                let (Some(p10), Some(p11), Some(p12)) = (p10, p11, p12) else {
                    return;
                };
                let mut local: Vec<Pt> = if r.kind == "3DFACE" {
                    let mut v = vec![p10, p11, p12];
                    if let Some(p13) = p13 {
                        if (p13[0] - p12[0]).abs() > 1e-12 || (p13[1] - p12[1]).abs() > 1e-12 {
                            v.push(p13);
                        }
                    }
                    v
                } else if let Some(p13) = p13 {
                    // SOLID / TRACE vertex order is 1,2,4,3.
                    vec![p10, p11, p13, p12]
                } else {
                    vec![p10, p11, p12]
                };
                let pts: Vec<Pt> = local.drain(..).map(|p| xform.apply(p)).collect();
                self.push_geom(
                    space,
                    layer,
                    color,
                    GeomKind::Polyline {
                        pts,
                        closed: true,
                        filled: r.kind != "3DFACE",
                    },
                );
            }
            "HATCH" => {
                // DXF group 70: 1 = solid fill, 0 = pattern fill (default true if omitted).
                let is_solid = get_i32_or(pairs, 70, 1) != 0;
                for lp in hatch_loops(pairs) {
                    let pts: Vec<Pt> = lp.pts.iter().map(|p| comb.apply(*p)).collect();
                    if pts.len() >= 2 {
                        self.push_geom(
                            space,
                            layer,
                            color,
                            GeomKind::Polyline {
                                pts,
                                closed: lp.closed,
                                filled: is_solid,
                            },
                        );
                    }
                }
            }
            "POINT" => {
                if let Some(p) = opt_xy(pairs, 10, 20) {
                    let w = xform.apply(p);
                    self.push_geom(
                        space,
                        layer,
                        color,
                        GeomKind::Point { x: w[0], y: w[1] },
                    );
                }
            }
            "LEADER" => {
                let verts = leader_vertices(pairs);
                let pts: Vec<Pt> = verts.iter().map(|p| xform.apply(*p)).collect();
                if pts.len() >= 2 {
                    self.push_geom(
                        space,
                        layer,
                        color,
                        GeomKind::Polyline {
                            pts,
                            closed: false,
                            filled: false,
                        },
                    );
                }
            }
            "WIPEOUT" => {
                let Some(p0) = opt_xy(pairs, 10, 20) else {
                    return;
                };
                let u = [get_f64_or(pairs, 11, 0.0), get_f64_or(pairs, 21, 0.0)];
                let v = [get_f64_or(pairs, 12, 0.0), get_f64_or(pairs, 22, 0.0)];
                if (u[0] == 0.0 && u[1] == 0.0) || (v[0] == 0.0 && v[1] == 0.0) {
                    return;
                }
                let local = [
                    p0,
                    [p0[0] + u[0], p0[1] + u[1]],
                    [p0[0] + u[0] + v[0], p0[1] + u[1] + v[1]],
                    [p0[0] + v[0], p0[1] + v[1]],
                ];
                let pts: Vec<Pt> = local.iter().map(|p| comb.apply(*p)).collect();
                self.push_geom(
                    space,
                    layer,
                    color,
                    GeomKind::Polyline {
                        pts,
                        closed: true,
                        filled: false,
                    },
                );
            }
            "TEXT" | "ATTRIB" => {
                let pairs = slice_before_embedded(pairs);
                // Skip invisible ATTRIB entities (DXF group 70 bit 1 = invisible).
                if r.kind == "ATTRIB" && (get_i32_or(pairs, 70, 0) & 1 != 0) {
                    return;
                }
                let Some(raw_text) = get(pairs, 1) else {
                    return;
                };
                let text = clean_text_value(raw_text);
                if text.is_empty() {
                    return;
                }
                let height = get_f64_or(pairs, 40, 2.5).abs().max(1e-6);
                let h_align_raw = get_i32_or(pairs, 72, 0);
                // DXF spec: TEXT uses group 73 for vertical alignment; ATTRIB uses group 74.
                let v_align_raw = if r.kind == "ATTRIB" {
                    get_i32_or(pairs, 74, 0)
                } else {
                    get_i32_or(pairs, 73, 0)
                };
                let p10 = [get_f64_or(pairs, 10, 0.0), get_f64_or(pairs, 20, 0.0)];
                let p11 = opt_xy(pairs, 11, 21);
                let (pos, rot, h_align, v_align) = match h_align_raw {
                    3 | 5 => {
                        if let Some(a11) = p11 {
                            let mid = [(p10[0] + a11[0]) * 0.5, (p10[1] + a11[1]) * 0.5];
                            let ang = if h_align_raw == 3 {
                                (a11[1] - p10[1]).atan2(a11[0] - p10[0]).to_degrees()
                            } else {
                                get_f64_or(pairs, 50, 0.0)
                            };
                            (mid, ang, 1u8, 0u8)
                        } else {
                            (p10, get_f64_or(pairs, 50, 0.0), 0u8, 0u8)
                        }
                    }
                    4 => (
                        p11.unwrap_or(p10),
                        get_f64_or(pairs, 50, 0.0),
                        1u8,
                        2u8,
                    ),
                    _ => {
                        let use_p11 = h_align_raw != 0 || v_align_raw != 0;
                        let pos = if use_p11 { p11.unwrap_or(p10) } else { p10 };
                        let h = match h_align_raw {
                            1 => 1u8,
                            2 => 2u8,
                            _ => 0u8,
                        };
                        let v = match v_align_raw {
                            1 => 1u8,
                            2 => 2u8,
                            3 => 3u8,
                            _ => 0u8,
                        };
                        (pos, get_f64_or(pairs, 50, 0.0), h, v)
                    }
                };
                let w = comb.apply(pos);
                let (world_h, world_rot, eff_h, eff_v) =
                    transform_text_basis(&comb, rot, height, h_align, v_align);
                self.push_geom(
                    space,
                    layer,
                    color,
                    GeomKind::Text {
                        x: w[0],
                        y: w[1],
                        height: world_h,
                        rotation_deg: world_rot,
                        text,
                        h_align: eff_h,
                        v_align: eff_v,
                    },
                );
            }
            "MTEXT" => {
                let pairs = slice_before_embedded(pairs);
                let mut raw_text = String::new();
                for (code, val) in pairs {
                    if *code == 3 || *code == 1 {
                        raw_text.push_str(val);
                    }
                }
                let text = clean_mtext(&raw_text);
                if text.is_empty() {
                    return;
                }
                let height = get_f64_or(pairs, 40, 2.5).abs().max(1e-6);
                let pos = [get_f64_or(pairs, 10, 0.0), get_f64_or(pairs, 20, 0.0)];
                let w = xform.apply(pos);
                let rot = match (get_f64(pairs, 11), get_f64(pairs, 21)) {
                    (Some(dx), Some(dy)) if dx.abs() + dy.abs() > 1e-12 => {
                        dy.atan2(dx).to_degrees()
                    }
                    _ => get_f64_or(pairs, 50, 0.0),
                };
                let (h_align, v_align) = match get_i32_or(pairs, 71, 1) {
                    1 => (0u8, 3u8),
                    2 => (1u8, 3u8),
                    3 => (2u8, 3u8),
                    4 => (0u8, 2u8),
                    5 => (1u8, 2u8),
                    6 => (2u8, 2u8),
                    7 => (0u8, 1u8),
                    8 => (1u8, 1u8),
                    9 => (2u8, 1u8),
                    _ => (0u8, 3u8),
                };
                let (world_h, world_rot, eff_h, eff_v) =
                    transform_text_basis(xform, rot, height, h_align, v_align);
                self.push_geom(
                    space,
                    layer,
                    color,
                    GeomKind::Text {
                        x: w[0],
                        y: w[1],
                        height: world_h,
                        rotation_deg: world_rot,
                        text,
                        h_align: eff_h,
                        v_align: eff_v,
                    },
                );
            }
            "MLEADER" | "MULTILEADER" => {
                let verts = leader_vertices(pairs);
                let wverts: Vec<Pt> = verts.iter().map(|p| xform.apply(*p)).collect();
                if wverts.len() >= 2 {
                    self.push_geom(
                        space,
                        layer,
                        color,
                        GeomKind::Polyline {
                            pts: wverts.clone(),
                            closed: false,
                            filled: false,
                        },
                    );
                }
                let raw_text = get(pairs, 304).unwrap_or("");
                let text = clean_mtext(raw_text);
                if !text.is_empty() {
                    if let Some(&last) = wverts.last() {
                        let scale = xform.uniform_scale().max(1e-9);
                        let height = get_f64_or(pairs, 41, 2.5).abs().max(1e-4) * scale;
                        self.push_geom(
                            space,
                            layer,
                            color,
                            GeomKind::Text {
                                x: last[0],
                                y: last[1],
                                height,
                                rotation_deg: xform.rotation_deg(),
                                text,
                                h_align: 0,
                                v_align: 2,
                            },
                        );
                    }
                }
            }
            "IMAGE" => {
                let pairs = slice_before_embedded(pairs);
                let Some(def_handle) = get(pairs, 340).map(|h| h.trim().to_ascii_uppercase()) else {
                    return;
                };
                let Some(img_path_str) = self.imagedefs.get(&def_handle).cloned() else {
                    return;
                };
                let decoded = if let Some(cached) = self.decoded_image_cache.get(&def_handle) {
                    cached.clone()
                } else {
                    let loaded = resolve_image_file_readonly(&img_path_str, self.source_dir())
                        .and_then(|p| std::fs::read(p).ok())
                        .and_then(|bytes| decode_and_downscale_to_png(&bytes));
                    self.decoded_image_cache.insert(def_handle, loaded.clone());
                    loaded
                };
                let Some((png_bytes, pw, ph)) = decoded else {
                    return;
                };
                let p0 = [get_f64_or(pairs, 10, 0.0), get_f64_or(pairs, 20, 0.0)];
                let u_px = [get_f64_or(pairs, 11, 1.0), get_f64_or(pairs, 21, 0.0)];
                let v_px = [get_f64_or(pairs, 12, 0.0), get_f64_or(pairs, 22, 1.0)];
                let img_w = get_f64_or(pairs, 13, pw as f64).abs().max(1.0);
                let img_h = get_f64_or(pairs, 23, ph as f64).abs().max(1.0);
                let u_full = [u_px[0] * img_w, u_px[1] * img_w];
                let v_full = [v_px[0] * img_h, v_px[1] * img_h];
                let w0 = xform.apply(p0);
                let wu = xform.apply([p0[0] + u_full[0], p0[1] + u_full[1]]);
                let wv = xform.apply([p0[0] + v_full[0], p0[1] + v_full[1]]);
                let wuv = xform.apply([
                    p0[0] + u_full[0] + v_full[0],
                    p0[1] + u_full[1] + v_full[1],
                ]);
                let bbox = [
                    w0[0].min(wu[0]).min(wv[0]).min(wuv[0]),
                    w0[1].min(wu[1]).min(wv[1]).min(wuv[1]),
                    w0[0].max(wu[0]).max(wv[0]).max(wuv[0]),
                    w0[1].max(wu[1]).max(wv[1]).max(wuv[1]),
                ];
                let clip_type = get_i32_or(pairs, 71, 0);
                let mut clip_raw: Vec<Pt> = Vec::new();
                let mut pending_x: Option<f64> = None;
                for (c, val) in pairs {
                    match *c {
                        14 => pending_x = val.trim().parse::<f64>().ok().filter(|v| v.is_finite()),
                        24 => {
                            if let Some(cx) = pending_x.take() {
                                if let Ok(cy) = val.trim().parse::<f64>() {
                                    if cy.is_finite() {
                                        let fx = (cx + 0.5) / img_w;
                                        let fy = 1.0 - (cy + 0.5) / img_h;
                                        let lp = [
                                            p0[0] + u_full[0] * fx + v_full[0] * fy,
                                            p0[1] + u_full[1] * fx + v_full[1] * fy,
                                        ];
                                        clip_raw.push(xform.apply(lp));
                                    }
                                }
                            }
                        }
                        _ => {}
                    }
                }
                let clip_pts = if clip_type == 1 && clip_raw.len() == 2 {
                    let a = clip_raw[0];
                    let b = clip_raw[1];
                    vec![a, [b[0], a[1]], b, [a[0], b[1]]]
                } else if clip_raw.len() >= 3 {
                    clip_raw
                } else {
                    Vec::new()
                };
                self.push_image(CadRasterImage {
                    space: space as u32,
                    layer: layer as u32,
                    origin: w0,
                    u_vec: [wu[0] - w0[0], wu[1] - w0[1]],
                    v_vec: [wv[0] - w0[0], wv[1] - w0[1]],
                    clip_pts,
                    png_bytes,
                    pixel_width: pw,
                    pixel_height: ph,
                    bbox,
                });
            }
            "OLE2FRAME" => {
                let (Some(p10), Some(p11)) = (opt_xy(pairs, 10, 20), opt_xy(pairs, 11, 21)) else {
                    return;
                };
                let raw = decode_hex_310(pairs);
                let Some((png_bytes, pw, ph)) = extract_ole2_image(&raw) else {
                    return;
                };
                let min_x = p10[0].min(p11[0]);
                let max_x = p10[0].max(p11[0]);
                let min_y = p10[1].min(p11[1]);
                let max_y = p10[1].max(p11[1]);
                if (max_x - min_x) <= 1e-9 || (max_y - min_y) <= 1e-9 {
                    return;
                }
                let w0 = xform.apply([min_x, min_y]);
                let wu = xform.apply([max_x, min_y]);
                let wv = xform.apply([min_x, max_y]);
                let wuv = xform.apply([max_x, max_y]);
                let bbox = [
                    w0[0].min(wu[0]).min(wv[0]).min(wuv[0]),
                    w0[1].min(wu[1]).min(wv[1]).min(wuv[1]),
                    w0[0].max(wu[0]).max(wv[0]).max(wuv[0]),
                    w0[1].max(wu[1]).max(wv[1]).max(wuv[1]),
                ];
                self.push_image(CadRasterImage {
                    space: space as u32,
                    layer: layer as u32,
                    origin: w0,
                    u_vec: [wu[0] - w0[0], wu[1] - w0[1]],
                    v_vec: [wv[0] - w0[0], wv[1] - w0[1]],
                    clip_pts: Vec::new(),
                    png_bytes,
                    pixel_width: pw,
                    pixel_height: ph,
                    bbox,
                });
            }
            _ => {}
        }
    }
}
