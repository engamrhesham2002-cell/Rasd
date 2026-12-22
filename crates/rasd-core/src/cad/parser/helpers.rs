//! DXF tokenizer + text/geometry helper routines used by the parser.

use crate::cad::geometry::{bulge_points, Pt, Rgb, EPS};
use crate::cad::geometry::Affine;

pub const MAX_ENTITIES: usize = 2_500_000;
pub const MAX_BLOCK_DEPTH: usize = 16;

pub fn decode_dxf_text(bytes: &[u8]) -> Result<String, String> {
    if bytes.starts_with(b"AutoCAD Binary DXF") {
        return Err("binary DXF is not supported; convert to ASCII DXF".into());
    }
    match std::str::from_utf8(bytes) {
        Ok(s) => Ok(s.to_string()),
        Err(_) => {
            let (cow, _, _) = encoding_rs::WINDOWS_1252.decode(bytes);
            Ok(cow.into_owned())
        }
    }
}

/// Converts DXF `(group code, value)` line pairs into a token vector.
pub fn tokenize(text: &str) -> Vec<(i32, String)> {
    let lines: Vec<&str> = text
        .split('\n')
        .map(|l| l.trim_end_matches('\r'))
        .collect();
    let mut out = Vec::with_capacity(lines.len() / 2 + 4);
    let mut i = 0usize;
    while i + 1 < lines.len() {
        let code_line = lines[i].trim();
        if code_line.is_empty() {
            i += 1;
            continue;
        }
        let Ok(code) = code_line.parse::<i32>() else {
            i += 1;
            continue;
        };
        let value = lines[i + 1].trim().to_string();
        out.push((code, value));
        i += 2;
    }
    out
}

pub fn get(pairs: &[(i32, String)], code: i32) -> Option<&str> {
    pairs
        .iter()
        .find(|(c, _)| *c == code)
        .map(|(_, v)| v.trim())
}

pub fn get_f64(pairs: &[(i32, String)], code: i32) -> Option<f64> {
    get(pairs, code).and_then(|v| v.parse::<f64>().ok()).filter(|v| v.is_finite())
}

pub fn get_f64_or(pairs: &[(i32, String)], code: i32, default: f64) -> f64 {
    get_f64(pairs, code).unwrap_or(default)
}

pub fn get_i32(pairs: &[(i32, String)], code: i32) -> Option<i32> {
    get(pairs, code).and_then(|v| v.parse::<i32>().ok())
}

pub fn get_i32_or(pairs: &[(i32, String)], code: i32, default: i32) -> i32 {
    get_i32(pairs, code).unwrap_or(default)
}

pub fn rgb_from_truecolor(v: i64) -> Rgb {
    [
        ((v >> 16) & 0xFF) as u8,
        ((v >> 8) & 0xFF) as u8,
        (v & 0xFF) as u8,
    ]
}

pub fn get_truecolor(pairs: &[(i32, String)]) -> Option<Rgb> {
    get_i32(pairs, 420)
        .filter(|v| *v >= 0)
        .map(|v| rgb_from_truecolor(v as i64))
}

/// Reads 210/220/230 extrusion direction (defaults to +Z).
pub fn get_extrusion(pairs: &[(i32, String)]) -> [f64; 3] {
    let x = get_f64_or(pairs, 210, 0.0);
    let y = get_f64_or(pairs, 220, 0.0);
    let z = get_f64_or(pairs, 230, 1.0);
    if x.abs() + y.abs() + z.abs() < 1e-12 {
        [0.0, 0.0, 1.0]
    } else {
        [x, y, z]
    }
}

fn cross(a: [f64; 3], b: [f64; 3]) -> [f64; 3] {
    [
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    ]
}

fn normalize(v: [f64; 3]) -> [f64; 3] {
    let len = (v[0] * v[0] + v[1] * v[1] + v[2] * v[2]).sqrt();
    if len < 1e-15 {
        [0.0, 0.0, 0.0]
    } else {
        [v[0] / len, v[1] / len, v[2] / len]
    }
}

/// AutoCAD arbitrary-axis algorithm: OCS (extrusion) XY plane → WCS 2D affine.
pub fn ocs_affine(extrusion: [f64; 3]) -> Affine {
    let n = normalize(extrusion);
    if n[2] > 0.0 && n[0].abs() < 1e-12 && n[1].abs() < 1e-12 {
        return Affine::identity();
    }
    let ax = if n[0].abs() < 1.0 / 64.0 && n[1].abs() < 1.0 / 64.0 {
        normalize(cross([0.0, 1.0, 0.0], n))
    } else {
        normalize(cross([0.0, 0.0, 1.0], n))
    };
    let ay = normalize(cross(n, ax));
    Affine {
        a: ax[0],
        b: ay[0],
        c: 0.0,
        d: ax[1],
        e: ay[1],
        f: 0.0,
    }
}

/// Converts a 2D OCS point to WCS using `ocs_affine`.
#[cfg(test)]
pub fn ocs_to_wcs(extrusion: [f64; 3], p: Pt) -> Pt {
    if (extrusion[0]).abs() < 1e-12 && (extrusion[1]).abs() < 1e-12 && extrusion[2] > 0.0 {
        return p;
    }
    if (extrusion[0]).abs() < 1e-12 && (extrusion[1]).abs() < 1e-12 && extrusion[2] < 0.0 {
        return [-p[0], p[1]];
    }
    ocs_affine(extrusion).apply(p)
}

/// Expands `(vertex, bulge)` tuples into a sampled polyline. The returned point
/// list starts at the first vertex; for closed shapes the first vertex is
/// appended again at the end (canvas closes it with `closed` otherwise).
pub fn polyline_with_bulges(verts: &[(Pt, f64)], closed: bool) -> Vec<Pt> {
    if verts.is_empty() {
        return Vec::new();
    }
    if verts.len() == 1 {
        return vec![verts[0].0];
    }
    let n = verts.len();
    let seg_count = if closed { n } else { n - 1 };
    let mut out: Vec<Pt> = Vec::with_capacity(n + 4);
    for i in 0..seg_count {
        let (a, bulge) = verts[i];
        let b = verts[(i + 1) % n].0;
        out.push(a);
        if bulge.abs() > 1e-12 {
            let mut extra = bulge_points(a, b, bulge);
            // `bulge_points` ends at `b`, which the next iteration (or closure) adds.
            if extra.last().map(|p| (p[0] - b[0]).abs() < 1e-12 && (p[1] - b[1]).abs() < 1e-12).unwrap_or(false) {
                extra.pop();
            }
            out.extend(extra);
        }
    }
    if closed {
        out.push(verts[0].0);
    } else {
        out.push(verts[n - 1].0);
    }
    out
}

/// Replaces DXF control codes in TEXT / ATTRIB strings.
pub fn clean_text_value(raw: &str) -> String {
    let mut out = raw.to_string();
    if out.contains("%%") {
        out = out.replace("%%d", "°").replace("%%D", "°");
        out = out.replace("%%c", "Ø").replace("%%C", "Ø");
        out = out.replace("%%p", "±").replace("%%P", "±");
        out = out.replace("%%u", "").replace("%%U", "");
        out = out.replace("%%o", "").replace("%%O", "");
        out = out.replace("%%k", "").replace("%%K", "");
        out = out.replace("%%%", "%");
    }
    out.trim().to_string()
}

/// Strips MTEXT inline formatting codes and returns plain text.
pub fn clean_mtext(raw: &str) -> String {
    let chars: Vec<char> = raw.chars().collect();
    let mut out = String::with_capacity(raw.len());
    let mut i = 0usize;
    while i < chars.len() {
        let c = chars[i];
        match c {
            '{' | '}' => i += 1,
            '\\' => {
                i += 1;
                if i >= chars.len() {
                    break;
                }
                let cmd = chars[i];
                match cmd {
                    'P' | 'X' => {
                        out.push('\n');
                        i += 1;
                    }
                    '~' => {
                        out.push(' ');
                        i += 1;
                    }
                    '\\' | '{' | '}' => {
                        out.push(cmd);
                        i += 1;
                    }
                    'U' => {
                        if i + 1 < chars.len() && chars[i + 1] == '+' {
                            let mut j = i + 2;
                            let mut hex = String::new();
                            while j < chars.len() && hex.len() < 4 && chars[j].is_ascii_hexdigit() {
                                hex.push(chars[j]);
                                j += 1;
                            }
                            if hex.len() == 4 {
                                if let Ok(v) = u32::from_str_radix(&hex, 16) {
                                    if let Some(ch) = char::from_u32(v) {
                                        out.push(ch);
                                    }
                                }
                                i = j;
                                continue;
                            }
                        }
                        i += 1;
                    }
                    'S' => {
                        i += 1;
                        let mut inner = String::new();
                        while i < chars.len() && chars[i] != ';' {
                            let ch = chars[i];
                            inner.push(if ch == '^' || ch == '#' { '/' } else { ch });
                            i += 1;
                        }
                        if i < chars.len() {
                            i += 1;
                        }
                        out.push_str(inner.trim());
                    }
                    'f' | 'F' | 'H' | 'C' | 'c' | 'Q' | 'W' | 'w' | 'A' | 'p' | 'T' | 't'
                    | 'R' | 'r' | 'h' | 'q' | 'j' | 'J' | 'E' => {
                        i += 1;
                        while i < chars.len() && chars[i] != ';' {
                            i += 1;
                        }
                        if i < chars.len() {
                            i += 1;
                        }
                    }
                    'L' | 'l' | 'O' | 'o' | 'K' | 'k' | 'N' => i += 1,
                    _ => i += 1,
                }
            }
            _ => {
                out.push(c);
                i += 1;
            }
        }
    }
    let cleaned = out
        .lines()
        .map(|l| {
            l.split_whitespace()
                .collect::<Vec<_>>()
                .join(" ")
        })
        .filter(|l| !l.is_empty())
        .collect::<Vec<_>>()
        .join("\n");
    clean_text_value(&cleaned)
}

/// Samples an ellipse arc. `mx,my` is the major-axis endpoint relative to center.
/// Returns `(points, closed)`; full ellipses drop the duplicate closing point.
pub fn ellipse_points(
    cx: f64,
    cy: f64,
    mx: f64,
    my: f64,
    ratio: f64,
    start: f64,
    end: f64,
) -> (Vec<Pt>, bool) {
    if mx.hypot(my) < 1e-12 {
        return (Vec::new(), false);
    }
    let bx = -my * ratio;
    let by = mx * ratio;
    let mut sweep = end - start;
    let tau = std::f64::consts::TAU;
    if sweep.abs() < 1e-9 {
        sweep = tau;
    }
    let full = (sweep.abs() - tau).abs() < 1e-4 || sweep.abs() > tau - 1e-4;
    let segs = ((sweep.abs() / (std::f64::consts::PI / 24.0)).ceil() as usize).clamp(8, 256);
    let mut pts = Vec::with_capacity(segs + 1);
    for i in 0..=segs {
        let t = start + sweep * (i as f64 / segs as f64);
        pts.push([
            cx + mx * t.cos() + bx * t.sin(),
            cy + my * t.cos() + by * t.sin(),
        ]);
    }
    if full {
        pts.pop();
    }
    (pts, full)
}

/// Samples a NURBS/B-spline curve (non-rational, uniform clamped fallback).
pub fn spline_points(degree: usize, ctrl: &[Pt], knots: &[f64], fit: &[Pt]) -> Vec<Pt> {
    if ctrl.len() < 2 {
        return fit.to_vec();
    }
    if ctrl.len() == 2 {
        return vec![ctrl[0], ctrl[1]];
    }
    let p = degree.clamp(1, ctrl.len() - 1);
    let n = ctrl.len();
    let needed = n + p + 1;
    let k: Vec<f64> = if knots.len() == needed {
        knots.to_vec()
    } else {
        (0..needed)
            .map(|i| {
                if i <= p {
                    0.0
                } else if i >= n {
                    1.0
                } else {
                    (i - p) as f64 / (n - p) as f64
                }
            })
            .collect()
    };
    let t0 = k[p];
    let t1 = k[n];
    if !t0.is_finite() || !t1.is_finite() || t1 <= t0 {
        return ctrl.to_vec();
    }
    let steps = ((n - p) * 12).clamp(24, 512);
    let mut out = Vec::with_capacity(steps + 1);
    for s in 0..=steps {
        let t = t0 + (t1 - t0) * (s as f64 / steps as f64);
        let mut span = p;
        for i in p..n {
            if t >= k[i] && (t < k[i + 1] || i + 1 == n) {
                span = i;
                break;
            }
        }
        let mut d: Vec<Pt> = (0..=p).map(|j| ctrl[span - p + j]).collect();
        for r in 1..=p {
            for j in (r..=p).rev() {
                let idx = span - p + j;
                let denom = k[idx + p + 1 - r] - k[idx];
                let alpha = if denom.abs() < 1e-15 {
                    0.0
                } else {
                    ((t - k[idx]) / denom).clamp(0.0, 1.0)
                };
                d[j] = [
                    d[j - 1][0] * (1.0 - alpha) + d[j][0] * alpha,
                    d[j - 1][1] * (1.0 - alpha) + d[j][1] * alpha,
                ];
            }
        }
        out.push(d[p]);
    }
    out
}

#[derive(Debug, Clone)]
pub struct HatchLoop {
    /// Sampled loop points in OCS; closed loops repeat or rely on `closed`.
    pub pts: Vec<Pt>,
    pub closed: bool,
}

fn flush_vertex(
    verts: &mut Vec<(Pt, f64)>,
    cur_x: &mut Option<f64>,
    cur_pt: &mut Option<Pt>,
    cur_b: &mut f64,
) {
    let _ = cur_x.take();
    if let Some(p) = cur_pt.take() {
        verts.push((p, *cur_b));
    }
    *cur_b = 0.0;
}

/// Extracts every boundary loop of a HATCH entity (polyline + edge paths).
pub fn hatch_loops(pairs: &[(i32, String)]) -> Vec<HatchLoop> {
    let mut out = Vec::new();
    let Some(pos91) = pairs.iter().position(|(c, _)| *c == 91) else {
        return out;
    };
    let path_count = pairs[pos91].1.trim().parse::<usize>().unwrap_or(0).min(512);
    let mut i = pos91 + 1;
    for _ in 0..path_count {
        while i < pairs.len() && pairs[i].0 != 92 {
            i += 1;
        }
        if i >= pairs.len() {
            break;
        }
        let path_flags = pairs[i].1.trim().parse::<i32>().unwrap_or(0);
        i += 1; // flags
        let is_polyline = (path_flags & 2) != 0
            || (i < pairs.len()
                && pairs[i].0 == 72
                && pairs.get(i + 1).is_some_and(|p| p.0 == 73));
        if is_polyline {
            // Polyline boundary path: optional 72 (has bulge) + optional 73 (is closed) + 93 (count).
            if i < pairs.len() && pairs[i].0 == 72 {
                i += 1;
            }
            let mut closed = true;
            if i < pairs.len() && pairs[i].0 == 73 {
                closed = pairs[i].1.trim() != "0";
                i += 1;
            }
            let mut nverts = 0usize;
            if i < pairs.len() && pairs[i].0 == 93 {
                nverts = pairs[i].1.trim().parse::<usize>().unwrap_or(0);
                i += 1;
            }
            let mut verts: Vec<(Pt, f64)> = Vec::new();
            let mut cur_x: Option<f64> = None;
            let mut cur_pt: Option<Pt> = None;
            let mut cur_b = 0.0f64;
            while i < pairs.len() && pairs[i].0 != 92 {
                let code = pairs[i].0;
                let val = pairs[i].1.trim();
                match code {
                    10 => {
                        flush_vertex(&mut verts, &mut cur_x, &mut cur_pt, &mut cur_b);
                        cur_x = Some(val.parse::<f64>().unwrap_or(0.0));
                    }
                    20 => {
                        if let Some(x) = cur_x.take() {
                            cur_pt = Some([x, val.parse::<f64>().unwrap_or(0.0)]);
                        }
                    }
                    42 => {
                        cur_b = val.parse::<f64>().unwrap_or(0.0);
                    }
                    75 | 76 | 98 | 97 | 47 => break,
                    _ => {}
                }
                i += 1;
            }
            flush_vertex(&mut verts, &mut cur_x, &mut cur_pt, &mut cur_b);
            if nverts > 0 && verts.len() > nverts {
                verts.truncate(nverts);
            }
            if !verts.is_empty() {
                let pts = polyline_with_bulges(&verts, closed);
                if pts.len() >= 2 {
                    out.push(HatchLoop { pts, closed });
                }
            }
        } else {
            // Edge boundary path
            let mut n_edges = 0usize;
            if i < pairs.len() && pairs[i].0 == 93 {
                n_edges = pairs[i].1.trim().parse::<usize>().unwrap_or(0).min(4096);
                i += 1;
            }
            let mut pts: Vec<Pt> = Vec::new();
            let mut edges_done = 0usize;
            while i < pairs.len() && edges_done < n_edges {
                if pairs[i].0 != 72 {
                    i += 1;
                    continue;
                }
                let edge_type = pairs[i].1.trim().parse::<i32>().unwrap_or(0);
                i += 1;
                let start = i;
                while i < pairs.len()
                    && !matches!(pairs[i].0, 72 | 92 | 97 | 75 | 76 | 98)
                {
                    i += 1;
                }
                let slice = &pairs[start..i];
                let push_distinct = |p: Pt, pts: &mut Vec<Pt>| {
                    if pts
                        .last()
                        .map(|q| (q[0] - p[0]).abs() > 1e-9 || (q[1] - p[1]).abs() > 1e-9)
                        .unwrap_or(true)
                    {
                        pts.push(p);
                    }
                };
                match edge_type {
                    1 => {
                        let a = [get_f64_or(slice, 10, 0.0), get_f64_or(slice, 20, 0.0)];
                        let b = [get_f64_or(slice, 11, 0.0), get_f64_or(slice, 21, 0.0)];
                        push_distinct(a, &mut pts);
                        push_distinct(b, &mut pts);
                    }
                    2 => {
                        let c = [get_f64_or(slice, 10, 0.0), get_f64_or(slice, 20, 0.0)];
                        let r = get_f64_or(slice, 40, 0.0);
                        let a0 = get_f64_or(slice, 50, 0.0).to_radians();
                        let a1 = get_f64_or(slice, 51, 360.0).to_radians();
                        let ccw = get_i32_or(slice, 73, 1) != 0;
                        let tau = std::f64::consts::TAU;
                        let (start_angle, sweep) = if ccw {
                            let mut s = (a1 - a0).rem_euclid(tau);
                            if s < 1e-9 {
                                s = tau;
                            }
                            (a0, s)
                        } else {
                            // AutoCAD DXF stores CW hatch arc angles complemented (360° - angle).
                            let s0 = (tau - a0).rem_euclid(tau);
                            let s1 = (tau - a1).rem_euclid(tau);
                            let mut sw = -((s0 - s1).rem_euclid(tau));
                            if sw.abs() < 1e-9 {
                                sw = -tau;
                            }
                            (s0, sw)
                        };
                        for p in crate::cad::geometry::arc_points(c, r, start_angle, sweep, 64) {
                            push_distinct(p, &mut pts);
                        }
                    }
                    3 => {
                        let c = [get_f64_or(slice, 10, 0.0), get_f64_or(slice, 20, 0.0)];
                        let maj = [get_f64_or(slice, 11, 1.0), get_f64_or(slice, 21, 0.0)];
                        let ratio = get_f64_or(slice, 40, 1.0);
                        let a0 = get_f64_or(slice, 50, 0.0).to_radians();
                        let a1 = get_f64_or(slice, 51, 360.0).to_radians();
                        let ccw = get_i32_or(slice, 73, 1) != 0;
                        let tau = std::f64::consts::TAU;
                        let (ep, _) = if ccw {
                            ellipse_points(c[0], c[1], maj[0], maj[1], ratio, a0, a1)
                        } else {
                            let s0 = (tau - a0).rem_euclid(tau);
                            let s1 = (tau - a1).rem_euclid(tau);
                            let mut sw = -((s0 - s1).rem_euclid(tau));
                            if sw.abs() < 1e-9 {
                                sw = -tau;
                            }
                            ellipse_points(c[0], c[1], maj[0], maj[1], ratio, s0, s0 + sw)
                        };
                        for p in ep {
                            push_distinct(p, &mut pts);
                        }
                    }
                    4 => {
                        // Spline edge: 94 degree, 40 knots, 10/20 control points, 11/21 fit points.
                        let degree = get_i32_or(slice, 94, 3).max(1) as usize;
                        let mut knots = Vec::new();
                        let mut ctrl: Vec<Pt> = Vec::new();
                        let mut fit: Vec<Pt> = Vec::new();
                        let mut k = 0usize;
                        while k < slice.len() {
                            let (code, val) = (&slice[k].0, slice[k].1.trim());
                            match *code {
                                40 => knots.push(val.parse::<f64>().unwrap_or(0.0)),
                                10 => {
                                    let x = val.parse::<f64>().unwrap_or(0.0);
                                    let y = if k + 1 < slice.len() && slice[k + 1].0 == 20 {
                                        slice[k + 1].1.trim().parse::<f64>().unwrap_or(0.0)
                                    } else {
                                        0.0
                                    };
                                    ctrl.push([x, y]);
                                }
                                11 => {
                                    let x = val.parse::<f64>().unwrap_or(0.0);
                                    let y = if k + 1 < slice.len() && slice[k + 1].0 == 21 {
                                        slice[k + 1].1.trim().parse::<f64>().unwrap_or(0.0)
                                    } else {
                                        0.0
                                    };
                                    fit.push([x, y]);
                                }
                                _ => {}
                            }
                            k += 1;
                        }
                        for p in spline_points(degree, &ctrl, &knots, &fit) {
                            push_distinct(p, &mut pts);
                        }
                    }
                    _ => {}
                }
                edges_done += 1;
            }
            if pts.len() >= 2 {
                out.push(HatchLoop { pts, closed: true });
            }
        }
    }
    out
}

/// Transforms an arc center/radius/angles through an affine (for OCS extrusions).
/// Returns `(center, radius, start_deg, end_deg)` where the WCS arc always sweeps
/// counter-clockwise from start to end.
pub fn transform_arc(
    center: Pt,
    r: f64,
    start_deg: f64,
    end_deg: f64,
    affine: &Affine,
) -> (Pt, f64, f64, f64) {
    let mut sweep = (end_deg - start_deg).rem_euclid(360.0);
    if sweep <= 1e-9 {
        sweep = 360.0;
    }
    let a0 = start_deg.to_radians();
    let a1 = a0 + sweep.to_radians();
    let scale = affine.uniform_scale().max(1e-12);
    let cw = affine.apply(center);
    let rot = |a: f64| -> f64 {
        let x = r * a.cos();
        let y = r * a.sin();
        let tx = affine.a * x + affine.b * y;
        let ty = affine.d * x + affine.e * y;
        ty.atan2(tx).to_degrees().rem_euclid(360.0)
    };
    let det = affine.determinant();
    let (rs, re) = if det < 0.0 {
        (rot(a1), rot(a0))
    } else {
        (rot(a0), rot(a1))
    };
    (cw, r * scale, rs, re)
}

pub const _EPS_REF: f64 = EPS;

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn mtext_formatting_codes_are_cleaned() {
        let raw = r"{\fArial|b1|i0;Hello \H2.5x;\PWorld} %%d \S1^2; \U+00B0";
        let cleaned = clean_mtext(raw);
        assert_eq!(cleaned, "Hello\nWorld ° 1/2 °");
        assert_eq!(clean_mtext(r"{\C1;Red} \~ text"), "Red text");
        assert_eq!(clean_text_value("%%c100 %%p5 %%ULEGEND:"), "Ø100 ±5 LEGEND:");
    }

    #[test]
    fn ocs_extrusion_arbitrary_axis() {
        // Default +Z is identity.
        assert_eq!(ocs_to_wcs([0.0, 0.0, 1.0], [3.0, 4.0]), [3.0, 4.0]);
        // -Z mirrors X.
        assert_eq!(ocs_to_wcs([0.0, 0.0, -1.0], [3.0, 4.0]), [-3.0, 4.0]);
        // +X extrusion: OCS X -> WCS -Y? ax = Az x N = (0,0,1)x(1,0,0) = (0,1,0),
        // ay = N x ax = (1,0,0)x(0,1,0) = (0,0,1) -> 2D y component 0.
        let p = ocs_to_wcs([1.0, 0.0, 0.0], [3.0, 4.0]);
        assert!((p[0] - 0.0).abs() < 1e-9 && (p[1] - 3.0).abs() < 1e-9);
    }

    #[test]
    fn bulge_polyline_expansion_closes_cleanly() {
        let verts = vec![([0.0, 0.0], 0.0), ([10.0, 0.0], 0.0), ([10.0, 10.0], 0.0), ([0.0, 10.0], 0.0)];
        let pts = polyline_with_bulges(&verts, true);
        assert_eq!(pts.len(), 5);
        assert_eq!(pts[0], pts[4]);
        // Arc segment adds interior points, no duplicated joints.
        let arc_verts = vec![([1.0, 0.0], 0.41421356237), ([0.0, 1.0], 0.0)];
        let arc = polyline_with_bulges(&arc_verts, false);
        assert!(arc.len() > 3);
        let last = *arc.last().unwrap();
        assert!((last[0]).abs() < 1e-6 && (last[1] - 1.0).abs() < 1e-6);
        for pair in arc.windows(2) {
            assert!((pair[0][0] - pair[1][0]).abs() + (pair[0][1] - pair[1][1]).abs() > 1e-9);
        }
    }

    #[test]
    fn spline_and_ellipse_sampling_are_finite() {
        let ctrl = vec![[0.0, 0.0], [5.0, 10.0], [10.0, 10.0], [15.0, 0.0]];
        let pts = spline_points(3, &ctrl, &[], &[]);
        assert!(pts.len() >= 24);
        assert!(pts.iter().all(|p| p[0].is_finite() && p[1].is_finite()));
        assert!((pts[0][0]).abs() < 1e-9);
        assert!((pts.last().unwrap()[0] - 15.0).abs() < 1e-9);

        let (ell, closed) = ellipse_points(0.0, 0.0, 10.0, 0.0, 0.5, 0.0, std::f64::consts::TAU);
        assert!(closed);
        assert!(ell.len() >= 32);
        // Extreme X = 10, extreme Y = 5.
        assert!((ell.iter().map(|p| p[0]).fold(f64::MIN, f64::max) - 10.0).abs() < 1e-6);
        assert!((ell.iter().map(|p| p[1]).fold(f64::MIN, f64::max) - 5.0).abs() < 1e-6);
    }

    #[test]
    fn arc_transform_flips_for_mirrored_ocs() {
        let id = Affine::identity();
        let (c, r, s, e) = transform_arc([2.0, 3.0], 5.0, 0.0, 90.0, &id);
        assert!((c[0] - 2.0).abs() < 1e-9 && (c[1] - 3.0).abs() < 1e-9);
        assert!((r - 5.0).abs() < 1e-9);
        assert!((s - 0.0).abs() < 1e-9 && (e - 90.0).abs() < 1e-9);
        let mirror = Affine { a: -1.0, b: 0.0, c: 0.0, d: 0.0, e: 1.0, f: 0.0 };
        let (_, _, s2, e2) = transform_arc([2.0, 3.0], 5.0, 0.0, 90.0, &mirror);
        assert!((s2 - 90.0).abs() < 1e-9 && (e2 - 180.0).abs() < 1e-9);
    }

    #[test]
    fn hatch_cw_circular_arc_uses_complemented_angles() {
        let pairs: Vec<(i32, String)> = vec![
            (91, "1".into()),
            (92, "1".into()),
            (93, "1".into()),
            (72, "2".into()),
            (10, "0.0".into()),
            (20, "0.0".into()),
            (40, "10.0".into()),
            (50, "314.74".into()),
            (51, "315.80".into()),
            (73, "0".into()),
        ];
        let loops = hatch_loops(&pairs);
        assert_eq!(loops.len(), 1);
        let pts = &loops[0].pts;
        // Start angle is 360 - 314.74 = 45.26 deg; end angle is 360 - 315.80 = 44.20 deg.
        // Sweep is -1.06 deg (short chord ~0.185), NOT -358.94 deg wrapping around the entire circle!
        let a_start = pts[0][1].atan2(pts[0][0]).to_degrees();
        let a_end = pts.last().unwrap()[1].atan2(pts.last().unwrap()[0]).to_degrees();
        assert!((a_start - 45.26).abs() < 0.05, "start={a_start}");
        assert!((a_end - 44.20).abs() < 0.05, "end={a_end}");
        let chord = (pts.last().unwrap()[0] - pts[0][0]).hypot(pts.last().unwrap()[1] - pts[0][1]);
        assert!(chord < 0.5, "expected tiny CW arc chord, got {chord}");
        // All points stay in the first quadrant near 44..46 deg.
        for p in pts {
            assert!(p[0] > 0.0 && p[1] > 0.0, "unexpected stray point: {p:?}");
        }
    }
}
