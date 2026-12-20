//! Primitive DXF entity → `GeomKind` conversion (with OCS + block transforms).

use super::helpers::*;
use super::*;
use crate::cad::geometry::{arc_points, Affine, Pt};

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
                let rot = get_f64_or(pairs, 50, 0.0);
                let h_align = get_i32_or(pairs, 72, 0);
                let v_align = get_i32_or(pairs, 73, 0);
                let pos = if (h_align != 0 || v_align != 0) && opt_xy(pairs, 11, 21).is_some() {
                    opt_xy(pairs, 11, 21).unwrap()
                } else {
                    [get_f64_or(pairs, 10, 0.0), get_f64_or(pairs, 20, 0.0)]
                };
                let w = comb.apply(pos);
                let scale = xform.uniform_scale().max(1e-9);
                self.push_geom(
                    space,
                    layer,
                    color,
                    GeomKind::Text {
                        x: w[0],
                        y: w[1],
                        height: height * scale,
                        rotation_deg: rot + xform.rotation_deg(),
                        text,
                    },
                );
            }
            "MTEXT" => {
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
                let scale = xform.uniform_scale().max(1e-9);
                self.push_geom(
                    space,
                    layer,
                    color,
                    GeomKind::Text {
                        x: w[0],
                        y: w[1],
                        height: height * scale,
                        rotation_deg: rot + xform.rotation_deg(),
                        text,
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
                let text = clean_text_value(raw_text);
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
                            },
                        );
                    }
                }
            }
            _ => {}
        }
    }
}
