//! OSNAP (object snap) engine: nearest endpoint / midpoint / circle-arc center
//! within a snap radius, accelerated by the document's `rstar` R-tree.

use crate::cad::geometry::{dist, midpoint, Pt};
use crate::cad::model::{CadDocument, GeomKind, SnapRequest, SnapResult};
use rstar::AABB;

const PRIO_ENDPOINT: u8 = 0;
const PRIO_MIDPOINT: u8 = 1;
const PRIO_CENTER: u8 = 2;

fn kind_name(prio: u8) -> &'static str {
    match prio {
        PRIO_ENDPOINT => "endpoint",
        PRIO_MIDPOINT => "midpoint",
        _ => "center",
    }
}

/// Finds the best snap candidate for `req`. Endpoints win over midpoints, which
/// win over centers; ties (same priority) resolve to the nearest candidate.
pub fn osnap_nearest_point(doc: &CadDocument, req: &SnapRequest) -> Option<SnapResult> {
    if !req.x.is_finite() || !req.y.is_finite() {
        return None;
    }
    let radius = req.radius.abs();
    if !radius.is_finite() || radius <= 0.0 {
        return None;
    }
    let space_idx = req
        .space
        .as_deref()
        .and_then(|s| doc.space_index(s))
        .unwrap_or(0);
    let mask: Vec<bool> = match &req.visible_layers {
        None => doc.geom.layers.iter().map(|l| l.visible).collect(),
        Some(names) => doc.visible_layer_mask(names),
    };

    let query = [req.x - radius, req.y - radius, req.x + radius, req.y + radius];
    let aabb = AABB::from_corners([query[0], query[1]], [query[2], query[3]]);
    let target: Pt = [req.x, req.y];

    // (priority, distance, point, layer index)
    let mut best: Option<(u8, f64, Pt, u32)> = None;
    let consider = |prio: u8, p: Pt, layer: u32, best: &mut Option<(u8, f64, Pt, u32)>| {
        if !p[0].is_finite() || !p[1].is_finite() {
            return;
        }
        let d = dist(target, p);
        if d > radius {
            return;
        }
        let better = match best {
            None => true,
            Some((bp, bd, _, _)) => prio < *bp || (prio == *bp && d < *bd),
        };
        if better {
            *best = Some((prio, d, p, layer));
        }
    };

    for item in doc.index.locate_in_envelope_intersecting(&aabb) {
        if item.space != space_idx as u32 {
            continue;
        }
        let layer_idx = item.layer as usize;
        if layer_idx >= doc.geom.layers.len() || !mask[layer_idx] {
            continue;
        }
        let Some(entity) = doc.geom.entities.get(item.id as usize) else {
            continue;
        };
        match &entity.kind {
            GeomKind::Polyline { pts, closed, .. } => {
                if pts.is_empty() {
                    continue;
                }
                for p in pts {
                    consider(PRIO_ENDPOINT, *p, item.layer, &mut best);
                }
                let seg_count = if *closed { pts.len() } else { pts.len().saturating_sub(1) };
                for i in 0..seg_count {
                    let a = pts[i];
                    let b = pts[(i + 1) % pts.len()];
                    if dist(a, b) > 1e-12 {
                        consider(PRIO_MIDPOINT, midpoint(a, b), item.layer, &mut best);
                    }
                }
            }
            GeomKind::Circle { cx, cy, .. } => {
                consider(PRIO_CENTER, [*cx, *cy], item.layer, &mut best);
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
                let sweep_rad = sweep.to_radians();
                let p0 = [cx + r * start.cos(), cy + r * start.sin()];
                let p1 = [
                    cx + r * (start + sweep_rad).cos(),
                    cy + r * (start + sweep_rad).sin(),
                ];
                let pm = [
                    cx + r * (start + sweep_rad * 0.5).cos(),
                    cy + r * (start + sweep_rad * 0.5).sin(),
                ];
                consider(PRIO_ENDPOINT, p0, item.layer, &mut best);
                consider(PRIO_ENDPOINT, p1, item.layer, &mut best);
                consider(PRIO_MIDPOINT, pm, item.layer, &mut best);
                consider(PRIO_CENTER, [*cx, *cy], item.layer, &mut best);
            }
            GeomKind::Point { x, y } => {
                consider(PRIO_ENDPOINT, [*x, *y], item.layer, &mut best);
            }
            GeomKind::Text { x, y, .. } => {
                consider(PRIO_ENDPOINT, [*x, *y], item.layer, &mut best);
            }
        }
    }

    let (prio, _, p, layer) = best?;
    let layer_name = doc
        .geom
        .layers
        .get(layer as usize)
        .map(|l| l.name.clone())
        .unwrap_or_else(|| "0".to_string());
    Some(SnapResult {
        x: p[0],
        y: p[1],
        kind: kind_name(prio).to_string(),
        layer: layer_name,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::cad::geometry::aci_to_rgb;
    use crate::cad::model::{CadEntity, CadGeomData, CadLayer, CadSpace};

    fn doc_with(entities: Vec<CadEntity>) -> CadDocument {
        let geom = CadGeomData {
            sha1: "osnap-test".into(),
            name: "snap.dxf".into(),
            ext: "dxf".into(),
            unit_scale: 1.0,
            unit_label: "m".into(),
            layers: vec![
                CadLayer {
                    name: "A-WALL".into(),
                    color: aci_to_rgb(7),
                    visible: true,
                    frozen: false,
                    off: false,
                    locked: false,
                    entity_count: entities.len() as u32,
                },
                CadLayer {
                    name: "A-HIDDEN".into(),
                    color: aci_to_rgb(8),
                    visible: false,
                    frozen: false,
                    off: true,
                    locked: false,
                    entity_count: 0,
                },
            ],
            spaces: vec![CadSpace {
                name: "Model".into(),
                paper: false,
                extents: Some([0.0, 0.0, 100.0, 100.0]),
                viewports: vec![],
                entity_count: entities.len() as u32,
            }],
            entities,
            extents: Some([0.0, 0.0, 100.0, 100.0]),
            lod_items: vec![],
            block_instance_count: 0,
            block_defs_used: 0,
            block_defs: vec![],
            block_instances: vec![],
            images: vec![],
        };
        CadDocument::new(std::path::PathBuf::from("C:/tmp/snap.dxf"), geom, None, None, false)
    }

    fn entity(kind: GeomKind, layer: u32, bbox: [f64; 4]) -> CadEntity {
        CadEntity {
            space: 0,
            layer,
            color: [238, 241, 248],
            kind,
            bbox,
            block_inst: crate::cad::model::NO_BLOCK_INST,
        }
    }

    fn req(x: f64, y: f64, radius: f64) -> SnapRequest {
        SnapRequest {
            space: Some("Model".into()),
            x,
            y,
            radius,
            visible_layers: Some(vec!["A-WALL".into()]),
        }
    }

    #[test]
    fn snaps_to_nearest_vertex_within_radius() {
        let doc = doc_with(vec![entity(
            GeomKind::Polyline {
                pts: vec![[0.0, 0.0], [10.0, 0.0], [10.0, 5.0]],
                closed: false,
                filled: false,
            },
            0,
            [0.0, 0.0, 10.0, 5.0],
        )]);
        // Near vertex (10, 0) -> endpoint wins even though midpoint (5,0) is within radius.
        let hit = osnap_nearest_point(&doc, &req(9.3, 0.4, 2.0)).unwrap();
        assert_eq!(hit.kind, "endpoint");
        assert!((hit.x - 10.0).abs() < 1e-12 && (hit.y - 0.0).abs() < 1e-12);
        assert_eq!(hit.layer, "A-WALL");

        // Near midpoint (5,0) with no endpoint within radius -> midpoint.
        let hit = osnap_nearest_point(&doc, &req(5.2, 0.3, 1.0)).unwrap();
        assert_eq!(hit.kind, "midpoint");
        assert!((hit.x - 5.0).abs() < 1e-12 && (hit.y - 0.0).abs() < 1e-12);

        // Outside radius -> no snap.
        assert!(osnap_nearest_point(&doc, &req(50.0, 50.0, 1.0)).is_none());
    }

    #[test]
    fn circle_center_has_lower_priority_than_endpoints_and_hidden_layers_are_ignored() {
        let doc = doc_with(vec![
            entity(
                GeomKind::Circle {
                    cx: 0.0,
                    cy: 0.0,
                    r: 2.0,
                },
                0,
                [-2.0, -2.0, 2.0, 2.0],
            ),
            entity(
                GeomKind::Point { x: 0.5, y: 0.0 },
                0,
                [0.5, 0.0, 0.5, 0.0],
            ),
            entity(
                GeomKind::Point { x: 0.0, y: 0.0 },
                1, // hidden layer
                [0.0, 0.0, 0.0, 0.0],
            ),
        ]);
        // With the point nearby, endpoint (point) beats the circle center.
        let hit = osnap_nearest_point(&doc, &req(0.4, 0.1, 2.0)).unwrap();
        assert_eq!(hit.kind, "endpoint");
        assert!((hit.x - 0.5).abs() < 1e-12);

        // Requesting only the hidden layer excludes the A-WALL point at (0.5, 0):
        // the only snapping candidate left is the circle center on the hidden layer? No:
        // A-HIDDEN is listed explicitly, so it becomes the only snappable layer.
        let req_hidden = SnapRequest {
            space: Some("Model".into()),
            x: 0.0,
            y: 0.0,
            radius: 0.2,
            visible_layers: Some(vec!["A-HIDDEN".into()]),
        };
        // A-HIDDEN is the only requested layer, so its point snaps.
        let hit = osnap_nearest_point(&doc, &req_hidden).unwrap();
        assert_eq!(hit.layer, "A-HIDDEN");

        // No layers visible -> nothing snaps at all.
        let req_none = SnapRequest {
            space: Some("Model".into()),
            x: 0.0,
            y: 0.0,
            radius: 5.0,
            visible_layers: Some(vec![]),
        };
        assert!(osnap_nearest_point(&doc, &req_none).is_none());
        // None -> document defaults (A-WALL visible, A-HIDDEN off): at radius 0.2
        // around the origin the hidden point is ignored, but the visible A-WALL
        // circle center at (0,0) still snaps as a low-priority center.
        let req_default = SnapRequest {
            space: Some("Model".into()),
            x: 0.0,
            y: 0.0,
            radius: 0.2,
            visible_layers: None,
        };
        let center = osnap_nearest_point(&doc, &req_default).unwrap();
        assert_eq!(center.kind, "center");
        assert_eq!(center.layer, "A-WALL");
    }

    #[test]
    fn arc_exposes_endpoints_midpoint_and_center() {
        let doc = doc_with(vec![entity(
            GeomKind::Arc {
                cx: 0.0,
                cy: 0.0,
                r: 10.0,
                start_deg: 0.0,
                end_deg: 90.0,
            },
            0,
            [0.0, 0.0, 10.0, 10.0],
        )]);
        let end = osnap_nearest_point(&doc, &req(0.1, 9.8, 1.0)).unwrap();
        assert_eq!(end.kind, "endpoint");
        assert!((end.x).abs() < 1e-9 && (end.y - 10.0).abs() < 1e-9);

        let mid = osnap_nearest_point(&doc, &req(7.0, 7.2, 1.0)).unwrap();
        assert_eq!(mid.kind, "midpoint");
        assert!((mid.x - 7.0710678).abs() < 1e-4 && (mid.y - 7.0710678).abs() < 1e-4);

        let center = osnap_nearest_point(&doc, &req(0.0, 0.0, 1.0)).unwrap();
        assert_eq!(center.kind, "center");
    }
}
