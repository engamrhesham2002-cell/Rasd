//! High-precision `f64` geometry helpers for the RASD CAD engine.

pub type Pt = [f64; 2];
pub type Rgb = [u8; 3];
pub type BBox4 = [f64; 4]; // [min_x, min_y, max_x, max_y]

pub const EPS: f64 = 1e-9;

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Affine {
    /// x' = a*x + b*y + c
    pub a: f64,
    pub b: f64,
    pub c: f64,
    /// y' = d*x + e*y + f
    pub d: f64,
    pub e: f64,
    pub f: f64,
}

impl Affine {
    pub fn identity() -> Self {
        Self {
            a: 1.0,
            b: 0.0,
            c: 0.0,
            d: 0.0,
            e: 1.0,
            f: 0.0,
        }
    }

    pub fn translate(tx: f64, ty: f64) -> Self {
        Self {
            a: 1.0,
            b: 0.0,
            c: tx,
            d: 0.0,
            e: 1.0,
            f: ty,
        }
    }

    pub fn rotate_deg(deg: f64) -> Self {
        let r = deg.to_radians();
        let (s, c) = (r.sin(), r.cos());
        Self {
            a: c,
            b: -s,
            c: 0.0,
            d: s,
            e: c,
            f: 0.0,
        }
    }

    pub fn scale(sx: f64, sy: f64) -> Self {
        Self {
            a: sx,
            b: 0.0,
            c: 0.0,
            d: 0.0,
            e: sy,
            f: 0.0,
        }
    }

    pub fn apply(&self, p: Pt) -> Pt {
        [
            self.a * p[0] + self.b * p[1] + self.c,
            self.d * p[0] + self.e * p[1] + self.f,
        ]
    }

    /// Returns `self ∘ other` (apply `other` first, then `self`).
    pub fn compose(&self, other: &Affine) -> Affine {
        Affine {
            a: self.a * other.a + self.b * other.d,
            b: self.a * other.b + self.b * other.e,
            c: self.a * other.c + self.b * other.f + self.c,
            d: self.d * other.a + self.e * other.d,
            e: self.d * other.b + self.e * other.e,
            f: self.d * other.c + self.e * other.f + self.f,
        }
    }

    pub fn determinant(&self) -> f64 {
        self.a * self.e - self.b * self.d
    }

    /// Uniform scale factor (sqrt(|det|)).
    pub fn uniform_scale(&self) -> f64 {
        self.determinant().abs().sqrt()
    }

    /// True when the transform is a similarity (uniform scale + rotation, no mirror).
    pub fn is_similarity(&self) -> bool {
        let det = self.determinant();
        if det <= 0.0 {
            return false;
        }
        let c1 = self.a * self.a + self.d * self.d;
        let c2 = self.b * self.b + self.e * self.e;
        let dot = self.a * self.b + self.d * self.e;
        let scale = c1.max(c2).max(1e-12);
        ((c1 - c2).abs() / scale < 1e-9) && (dot.abs() / scale < 1e-9)
    }

    /// Rotation angle (degrees) of the transformed local +X axis.
    pub fn rotation_deg(&self) -> f64 {
        self.d.atan2(self.a).to_degrees()
    }
}

pub fn dist(a: Pt, b: Pt) -> f64 {
    (b[0] - a[0]).hypot(b[1] - a[1])
}

pub fn midpoint(a: Pt, b: Pt) -> Pt {
    [(a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5]
}

/// Dominant-cluster extents for CAD drawings. Uses an IQR filter on entity bbox
/// centers plus an explicit guard that drops `(0,0)`-anchored outliers on UTM maps
/// (when the dominant cluster itself sits far away from the coordinate origin).
pub fn dominant_extents(bboxes: &[BBox4]) -> Option<BBox4> {
    let valid: Vec<BBox4> = bboxes
        .iter()
        .copied()
        .filter(|b| b.iter().all(|v| v.is_finite()))
        .collect();
    if valid.is_empty() {
        return None;
    }
    if valid.len() < 4 {
        return valid
            .iter()
            .copied()
            .reduce(|a, b| merge_bbox(&a, &b));
    }

    let mut xs: Vec<f64> = valid.iter().map(|b| (b[0] + b[2]) * 0.5).collect();
    let mut ys: Vec<f64> = valid.iter().map(|b| (b[1] + b[3]) * 0.5).collect();
    xs.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    ys.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    let n = valid.len();
    let q = |v: &[f64], frac: f64| -> f64 {
        let idx = (((v.len() - 1) as f64) * frac).round() as usize;
        v[idx.min(v.len() - 1)]
    };
    let (x1, x3) = (q(&xs, 0.25), q(&xs, 0.75));
    let (y1, y3) = (q(&ys, 0.25), q(&ys, 0.75));
    let (mx, my) = (q(&xs, 0.5), q(&ys, 0.5));
    let ix = x3 - x1;
    let iy = y3 - y1;
    let tx = if ix > 0.0 { ix * 1.5 } else { 1.0 };
    let ty = if iy > 0.0 { iy * 1.5 } else { 1.0 };
    let cluster_mag = mx.hypot(my);
    let far_utm = cluster_mag > 10_000.0;
    let _ = n;

    let mut acc: Option<BBox4> = None;
    for b in &valid {
        let cx = (b[0] + b[2]) * 0.5;
        let cy = (b[1] + b[3]) * 0.5;
        let in_x = cx >= x1 - tx && cx <= x3 + tx;
        let in_y = cy >= y1 - ty && cy <= y3 + ty;
        // Drop entities hugging the world origin when the drawing lives in UTM space.
        let origin_hugger = far_utm && cx.abs() < 1_000.0 && cy.abs() < 1_000.0;
        if in_x && in_y && !origin_hugger {
            acc = Some(match acc {
                Some(a) => merge_bbox(&a, b),
                None => *b,
            });
        }
    }
    acc.or_else(|| valid.iter().copied().reduce(|a, b| merge_bbox(&a, &b)))
}

pub fn merge_bbox(a: &BBox4, b: &BBox4) -> BBox4 {
    [a[0].min(b[0]), a[1].min(b[1]), a[2].max(b[2]), a[3].max(b[3])]
}

pub fn bbox_merge_opt(a: Option<BBox4>, b: Option<BBox4>) -> Option<BBox4> {
    match (a, b) {
        (Some(a), Some(b)) => Some(merge_bbox(&a, &b)),
        (Some(a), None) => Some(a),
        (None, Some(b)) => Some(b),
        (None, None) => None,
    }
}

pub fn bbox_from_points(pts: &[Pt]) -> Option<BBox4> {
    let mut it = pts.iter().filter(|p| p[0].is_finite() && p[1].is_finite());
    let first = *it.next()?;
    let mut b = [first[0], first[1], first[0], first[1]];
    for p in it {
        b[0] = b[0].min(p[0]);
        b[1] = b[1].min(p[1]);
        b[2] = b[2].max(p[0]);
        b[3] = b[3].max(p[1]);
    }
    Some(b)
}

pub fn bbox_diag(b: &BBox4) -> f64 {
    (b[2] - b[0]).hypot(b[3] - b[1])
}

pub fn bbox_center(b: &BBox4) -> Pt {
    [(b[0] + b[2]) * 0.5, (b[1] + b[3]) * 0.5]
}

/// Generates intermediate + end points of a polyline bulge segment.
/// Positive bulge = counter-clockwise arc; returns points after `p1` ending at `p2`.
pub fn bulge_points(p1: Pt, p2: Pt, bulge: f64) -> Vec<Pt> {
    let chord = dist(p1, p2);
    if chord < 1e-12 || bulge.abs() < 1e-12 {
        return vec![p2];
    }
    let theta = 4.0 * bulge.atan(); // signed sweep, positive CCW
    let half = (theta.abs() * 0.5).max(1e-9);
    let r = chord / (2.0 * half.sin()).abs();
    let h = chord * (1.0 - bulge * bulge) / (4.0 * bulge);
    let dx = (p2[0] - p1[0]) / chord;
    let dy = (p2[1] - p1[1]) / chord;
    let mid = midpoint(p1, p2);
    let center = [mid[0] - dy * h, mid[1] + dx * h];
    let a0 = (p1[1] - center[1]).atan2(p1[0] - center[0]);
    let segs = ((theta.abs() / (std::f64::consts::PI / 24.0)).ceil() as usize).clamp(2, 256);
    let mut out = Vec::with_capacity(segs);
    for i in 1..=segs {
        let t = i as f64 / segs as f64;
        let a = a0 + theta * t;
        out.push([center[0] + r * a.cos(), center[1] + r * a.sin()]);
    }
    out
}

/// Samples an arc into points including start and end.
pub fn arc_points(center: Pt, r: f64, start_rad: f64, sweep_rad: f64, max_seg: usize) -> Vec<Pt> {
    let sweep = if sweep_rad.abs() < 1e-12 {
        0.0
    } else {
        sweep_rad
    };
    let segs = ((sweep.abs() / (std::f64::consts::PI / 24.0)).ceil() as usize).clamp(2, max_seg.max(8));
    let mut out = Vec::with_capacity(segs + 1);
    for i in 0..=segs {
        let a = start_rad + sweep * (i as f64 / segs as f64);
        out.push([center[0] + r * a.cos(), center[1] + r * a.sin()]);
    }
    out
}

/// Ramer-Douglas-Peucker polyline simplification.
pub fn simplify_polyline(pts: &[Pt], tolerance: f64) -> Vec<Pt> {
    if pts.len() <= 2 || tolerance <= 0.0 {
        return pts.to_vec();
    }
    let mut keep = vec![false; pts.len()];
    keep[0] = true;
    keep[pts.len() - 1] = true;
    let mut stack = vec![(0usize, pts.len() - 1)];
    while let Some((start, end)) = stack.pop() {
        if end <= start + 1 {
            continue;
        }
        let a = pts[start];
        let b = pts[end];
        let dx = b[0] - a[0];
        let dy = b[1] - a[1];
        let len2 = dx * dx + dy * dy;
        let mut max_d = -1.0;
        let mut max_i = start;
        for (i, p) in pts.iter().enumerate().take(end).skip(start + 1) {
            let d = if len2 < 1e-18 {
                dist(*p, a)
            } else {
                let t = (((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / len2).clamp(0.0, 1.0);
                let proj = [a[0] + t * dx, a[1] + t * dy];
                dist(*p, proj)
            };
            if d > max_d {
                max_d = d;
                max_i = i;
            }
        }
        if max_d > tolerance {
            keep[max_i] = true;
            stack.push((start, max_i));
            stack.push((max_i, end));
        }
    }
    pts.iter()
        .enumerate()
        .filter(|(i, _)| keep[*i])
        .map(|(_, p)| *p)
        .collect()
}

/// Full measurement math shared by the UI and persisted markups.
#[derive(Debug, Clone, Copy, serde::Serialize, serde::Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct DistanceMath {
    pub length: f64,
    pub dx: f64,
    pub dy: f64,
    pub angle_deg: f64,
}

pub fn distance_math(p1: Pt, p2: Pt) -> DistanceMath {
    let dx = p2[0] - p1[0];
    let dy = p2[1] - p1[1];
    DistanceMath {
        length: dx.hypot(dy),
        dx,
        dy,
        angle_deg: dy.atan2(dx).to_degrees(),
    }
}

/// Shoelace area (absolute), supports any polygon with >= 3 vertices.
pub fn polygon_area(points: &[Pt]) -> f64 {
    if points.len() < 3 {
        return 0.0;
    }
    let mut sum = 0.0;
    for i in 0..points.len() {
        let a = points[i];
        let b = points[(i + 1) % points.len()];
        sum += a[0] * b[1] - b[0] * a[1];
    }
    (sum * 0.5).abs()
}

// ---------------------------------------------------------------------------
// AutoCAD Color Index (ACI) approximation
// ---------------------------------------------------------------------------

/// Maps an AutoCAD Color Index (1..=255) to RGB. Index 7 resolves to white
/// (adapts to light backgrounds in the UI/exports).
pub fn aci_to_rgb(index: u8) -> Rgb {
    match index {
        0 => [238, 241, 248],  // ByBlock default
        1 => [239, 68, 68],
        2 => [234, 179, 8],
        3 => [34, 197, 94],
        4 => [6, 182, 212],
        5 => [59, 130, 246],
        6 => [217, 70, 239],
        7 => [238, 241, 248],
        8 => [100, 116, 139],
        9 => [148, 163, 184],
        250 => [52, 62, 76],
        251 => [70, 82, 98],
        252 => [100, 112, 128],
        253 => [142, 154, 170],
        254 => [190, 200, 214],
        255 => [238, 241, 248],
        10..=249 => {
            // AutoCAD color wheel: 24 hue steps x 10 brightness/saturation steps.
            let n = index as usize - 10;
            let hue_idx = n % 24;
            let level = n / 24; // 0..9
            let hue = (hue_idx as f64) * 15.0;
            let (s, v) = match level {
                0 => (1.0, 1.0),
                1 => (1.0, 0.8),
                2 => (1.0, 0.6),
                3 => (1.0, 0.5),
                4 => (0.65, 1.0),
                5 => (0.65, 0.8),
                6 => (0.65, 0.6),
                7 => (0.5, 0.5),
                8 => (0.35, 0.65),
                _ => (0.25, 0.5),
            };
            hsv_to_rgb(hue, s, v)
        }
    }
}

pub fn hsv_to_rgb(h: f64, s: f64, v: f64) -> Rgb {
    let h = h.rem_euclid(360.0) / 60.0;
    let c = v * s;
    let x = c * (1.0 - ((h % 2.0) - 1.0).abs());
    let m = v - c;
    let (r, g, b) = match h as u32 {
        0 => (c, x, 0.0),
        1 => (x, c, 0.0),
        2 => (0.0, c, x),
        3 => (0.0, x, c),
        4 => (x, 0.0, c),
        _ => (c, 0.0, x),
    };
    [
        ((r + m) * 255.0).round().clamp(0.0, 255.0) as u8,
        ((g + m) * 255.0).round().clamp(0.0, 255.0) as u8,
        ((b + m) * 255.0).round().clamp(0.0, 255.0) as u8,
    ]
}

pub fn rgb_to_hex(rgb: Rgb) -> String {
    format!("#{:02X}{:02X}{:02X}", rgb[0], rgb[1], rgb[2])
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn distance_and_area_math() {
        let m = distance_math([0.0, 0.0], [3.0, 4.0]);
        assert!((m.length - 5.0).abs() < 1e-12);
        assert!((m.dx - 3.0).abs() < 1e-12);
        assert!((m.dy - 4.0).abs() < 1e-12);
        assert!((m.angle_deg - 53.13010235415598).abs() < 1e-9);

        assert!((polygon_area(&[[0.0, 0.0], [4.0, 0.0], [4.0, 3.0], [0.0, 3.0]]) - 12.0).abs() < 1e-12);
        // Clockwise winding yields the same absolute area.
        assert!((polygon_area(&[[0.0, 0.0], [0.0, 3.0], [4.0, 3.0], [4.0, 0.0]]) - 12.0).abs() < 1e-12);
        // Degenerate polygons are zero.
        assert_eq!(polygon_area(&[[0.0, 0.0], [1.0, 1.0]]), 0.0);
    }

    #[test]
    fn bulge_arcs_are_exact_and_signed() {
        // 90 deg CCW arc from (1,0) to (0,1) around origin has bulge tan(pi/8).
        let b = (std::f64::consts::PI / 8.0).tan();
        let pts = bulge_points([1.0, 0.0], [0.0, 1.0], b);
        let end = *pts.last().unwrap();
        assert!((end[0] - 0.0).abs() < 1e-6 && (end[1] - 1.0).abs() < 1e-6);
        for p in &pts {
            let r = p[0].hypot(p[1]);
            assert!((r - 1.0).abs() < 1e-6, "point off arc radius: {p:?} r={r}");
        }
        // Mid arc point for CCW quarter arc is at 45 degrees.
        let mid = *pts
            .iter()
            .min_by(|a, b| {
                let da = (a[0] - std::f64::consts::FRAC_1_SQRT_2).abs()
                    + (a[1] - std::f64::consts::FRAC_1_SQRT_2).abs();
                let db = (b[0] - std::f64::consts::FRAC_1_SQRT_2).abs()
                    + (b[1] - std::f64::consts::FRAC_1_SQRT_2).abs();
                da.total_cmp(&db)
            })
            .unwrap();
        assert!((mid[0] - mid[1]).abs() < 0.05 && mid[0] > 0.0);

        // Negative bulge sweeps clockwise: from left to right it arches upward.
        let neg = bulge_points([0.0, 0.0], [10.0, 0.0], -0.5);
        let mid_neg = neg[neg.len() / 2];
        assert!(mid_neg[1] > 0.0, "negative bulge must curve clockwise");
        // Positive bulge sweeps CCW: from left to right it sags below the chord.
        let pos = bulge_points([0.0, 0.0], [10.0, 0.0], 0.5);
        let mid_pos = pos[pos.len() / 2];
        assert!(mid_pos[1] < 0.0, "positive bulge must curve counter-clockwise");

        // Zero bulge degrades to a straight segment.
        assert_eq!(bulge_points([0.0, 0.0], [2.0, 0.0], 0.0), vec![[2.0, 0.0]]);
    }

    #[test]
    fn dominant_extents_ignore_origin_outliers_on_utm_maps() {
        let mut boxes: Vec<BBox4> = (0..30)
            .map(|i| {
                let x = 500_000.0 + (i as f64) * 10.0;
                let y = 3_100_000.0 + (i as f64) * 5.0;
                [x, y, x + 8.0, y + 8.0]
            })
            .collect();
        // Stray survey points parked at the coordinate origin.
        boxes.push([0.0, 0.0, 0.5, 0.5]);
        boxes.push([-1.0, 0.0, 0.0, 1.0]);
        boxes.push([0.0, -2.0, 2.0, 0.0]);

        let ext = dominant_extents(&boxes).expect("extents");
        assert!(ext[0] > 499_000.0, "origin outlier leaked into min_x: {ext:?}");
        assert!(ext[1] > 3_000_000.0, "origin outlier leaked into min_y: {ext:?}");
        assert!((ext[0] - 500_000.0).abs() < 1e-6);
        assert!((ext[3] - (3_100_000.0 + 29.0 * 5.0 + 8.0)).abs() < 1e-6);
    }

    #[test]
    fn simplify_polyline_drops_collinear_points() {
        let pts = vec![[0.0, 0.0], [1.0, 0.0001], [2.0, 0.0], [3.0, 2.0]];
        let s = simplify_polyline(&pts, 0.01);
        assert_eq!(s.len(), 3);
        assert_eq!(s[0], [0.0, 0.0]);
        assert_eq!(s[2], [3.0, 2.0]);
    }

    #[test]
    fn aci_colors_and_affine() {
        assert_eq!(aci_to_rgb(1), [239, 68, 68]);
        assert_eq!(aci_to_rgb(7), [238, 241, 248]);
        let t = Affine::translate(10.0, 5.0)
            .compose(&Affine::rotate_deg(90.0))
            .compose(&Affine::scale(2.0, 2.0));
        let p = t.apply([1.0, 0.0]);
        assert!((p[0] - 10.0).abs() < 1e-9 && (p[1] - 7.0).abs() < 1e-9);
        assert!(t.is_similarity());
        let mirrored = Affine::scale(-1.0, 1.0);
        assert!(!mirrored.is_similarity());
    }
}
