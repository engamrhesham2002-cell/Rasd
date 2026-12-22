//! `f64` DXF parser: layers, blocks + recursive INSERT/MINSERT expansion,
//! polylines with bulges, OCS extrusions, hatches, splines, text/MTEXT,
//! dimensions, leaders, tables and paper-space VIEWPORTs.

mod helpers;
mod primitives;

use crate::cad::geometry::{aci_to_rgb, dominant_extents, merge_bbox, Affine, Pt, Rgb};
use crate::cad::model::{
    CadBlockDef, CadBlockInstance, CadEntity, CadGeomData, CadLayer, CadRasterImage, CadSpace,
    GeomKind, LodItem, ViewportInfo, BBox4, NO_BLOCK_INST,
};
use crate::cad::CadError;
use helpers::*;
pub use helpers::MAX_ENTITIES;
use std::collections::{HashMap, HashSet};
use std::path::{Path, PathBuf};
use std::sync::Arc;

#[derive(Debug, Clone)]
pub(crate) struct RawEntity {
    pub kind: String,
    pub pairs: Vec<(i32, String)>,
}

#[derive(Debug, Clone, Copy)]
pub(crate) struct InheritCtx {
    pub layer: usize,
    pub color: Rgb,
}

#[derive(Debug, Clone)]
pub(crate) struct LayerDef {
    name: String,
    color: Rgb,
    visible: bool,
    frozen: bool,
    off: bool,
    locked: bool,
    entity_count: u32,
}

struct BlockDef {
    base: [f64; 2],
    entities: Vec<RawEntity>,
}

pub(crate) struct SpaceBuild {
    name: String,
    paper: bool,
    tab_order: i32,
    viewports: Vec<ViewportInfo>,
    entity_count: u32,
    bboxes: Vec<BBox4>,
}

/// Natural alphanumeric comparator for deterministic layout name fallback sorting.
fn natural_cmp(a: &str, b: &str) -> std::cmp::Ordering {
    let mut ai = a.bytes().peekable();
    let mut bi = b.bytes().peekable();
    loop {
        match (ai.peek().copied(), bi.peek().copied()) {
            (None, None) => return a.cmp(b),
            (None, Some(_)) => return std::cmp::Ordering::Less,
            (Some(_), None) => return std::cmp::Ordering::Greater,
            (Some(ac), Some(bc)) if ac.is_ascii_digit() && bc.is_ascii_digit() => {
                let mut an: u64 = 0;
                while let Some(&d) = ai.peek() {
                    if !d.is_ascii_digit() {
                        break;
                    }
                    an = an.saturating_mul(10).saturating_add((d - b'0') as u64);
                    ai.next();
                }
                let mut bn: u64 = 0;
                while let Some(&d) = bi.peek() {
                    if !d.is_ascii_digit() {
                        break;
                    }
                    bn = bn.saturating_mul(10).saturating_add((d - b'0') as u64);
                    bi.next();
                }
                if an != bn {
                    return an.cmp(&bn);
                }
            }
            (Some(ac), Some(bc)) => {
                let ord = ac.to_ascii_lowercase().cmp(&bc.to_ascii_lowercase());
                if ord != std::cmp::Ordering::Equal {
                    return ord;
                }
                ai.next();
                bi.next();
            }
        }
    }
}

fn fallback_paper_layout_name(block_name: &str) -> String {
    let lower = block_name.trim().to_ascii_lowercase();
    if lower == "*paper_space" {
        return "Layout1".to_string();
    }
    if let Some(suffix) = lower.strip_prefix("*paper_space") {
        if let Ok(n) = suffix.parse::<u32>() {
            return format!("Layout{}", n + 2);
        }
    }
    block_name.trim().trim_start_matches('*').to_string()
}

/// Liang-Barsky 2D segment clipping against an axis-aligned rectangle `[x0, y0, x1, y1]`.
fn clip_segment_to_rect(a: Pt, b: Pt, rect: BBox4) -> Option<(Pt, Pt)> {
    let dx = b[0] - a[0];
    let dy = b[1] - a[1];
    let mut t0 = 0.0f64;
    let mut t1 = 1.0f64;
    let checks = [
        (-dx, a[0] - rect[0]),
        (dx, rect[2] - a[0]),
        (-dy, a[1] - rect[1]),
        (dy, rect[3] - a[1]),
    ];
    for (p, q) in checks {
        if p.abs() < 1e-12 {
            if q < 0.0 {
                return None;
            }
        } else {
            let r = q / p;
            if p < 0.0 {
                if r > t1 {
                    return None;
                }
                if r > t0 {
                    t0 = r;
                }
            } else {
                if r < t0 {
                    return None;
                }
                if r < t1 {
                    t1 = r;
                }
            }
        }
    }
    Some(([a[0] + t0 * dx, a[1] + t0 * dy], [a[0] + t1 * dx, a[1] + t1 * dy]))
}

fn point_in_rect(p: Pt, r: BBox4) -> bool {
    p[0] >= r[0] && p[0] <= r[2] && p[1] >= r[1] && p[1] <= r[3]
}

const MAX_VIEWPORT_PROJ_ENTITIES: usize = 25_000;

pub(crate) struct Parser {
    pub(crate) layers: Vec<LayerDef>,
    layer_index: HashMap<String, usize>,
    layer_handles: HashMap<String, String>,
    blocks: HashMap<String, Arc<BlockDef>>,
    block_record_names: HashMap<String, String>,
    layout_handle_to_block: HashMap<String, String>,
    layout_by_block: HashMap<String, (String, i32)>,
    paper_space_blocks: Vec<(String, Vec<RawEntity>)>,
    pub(crate) spaces: Vec<SpaceBuild>,
    space_index: HashMap<String, usize>,
    pub(crate) entities: Vec<CadEntity>,
    pub(crate) block_instance_count: u32,
    block_defs_used: HashSet<String>,
    unit_scale: f64,
    unit_label: String,
    max_entities: usize,
    truncated: bool,
    source_dir: Option<PathBuf>,
    pub(crate) imagedefs: HashMap<String, String>,
    pub(crate) decoded_image_cache: HashMap<String, Option<(Vec<u8>, u32, u32)>>,
    pub(crate) images: Vec<CadRasterImage>,
    pub(crate) block_defs: Vec<CadBlockDef>,
    block_def_index: HashMap<String, u32>,
    pub(crate) block_instances: Vec<CadBlockInstance>,
    active_block_inst: u32,
    capture_preview: Option<Vec<CadEntity>>,
}

pub(crate) fn norm_key(s: &str) -> String {
    s.trim().to_ascii_lowercase()
}

impl Parser {
    fn with_cap(max_entities: usize) -> Self {
        let mut p = Self {
            layers: Vec::new(),
            layer_index: HashMap::new(),
            layer_handles: HashMap::new(),
            blocks: HashMap::new(),
            block_record_names: HashMap::new(),
            layout_handle_to_block: HashMap::new(),
            layout_by_block: HashMap::new(),
            paper_space_blocks: Vec::new(),
            spaces: Vec::new(),
            space_index: HashMap::new(),
            entities: Vec::new(),
            block_instance_count: 0,
            block_defs_used: HashSet::new(),
            unit_scale: 1.0,
            unit_label: String::new(),
            max_entities,
            truncated: false,
            source_dir: None,
            imagedefs: HashMap::new(),
            decoded_image_cache: HashMap::new(),
            images: Vec::new(),
            block_defs: Vec::new(),
            block_def_index: HashMap::new(),
            block_instances: Vec::new(),
            active_block_inst: NO_BLOCK_INST,
            capture_preview: None,
        };
        p.ensure_layer("0");
        p.ensure_space_with_order("Model", false, 0);
        p
    }

    pub(crate) fn ensure_layer(&mut self, name: &str) -> usize {
        let trimmed = name.trim();
        let clean = if trimmed.is_empty() { "0" } else { trimmed };
        let key = norm_key(clean);
        if let Some(&idx) = self.layer_index.get(&key) {
            return idx;
        }
        let idx = self.layers.len();
        self.layers.push(LayerDef {
            name: clean.to_string(),
            color: [238, 241, 248],
            visible: true,
            frozen: false,
            off: false,
            locked: false,
            entity_count: 0,
        });
        self.layer_index.insert(key, idx);
        idx
    }

    fn ensure_space(&mut self, name: &str, paper: bool) -> usize {
        self.ensure_space_with_order(name, paper, i32::MAX)
    }

    fn ensure_space_with_order(&mut self, name: &str, paper: bool, tab_order: i32) -> usize {
        let clean = name.trim();
        let clean = if clean.is_empty() {
            if paper { "Layout1" } else { "Model" }
        } else {
            clean
        };
        let key = norm_key(clean);
        if let Some(&idx) = self.space_index.get(&key) {
            if tab_order != i32::MAX && self.spaces[idx].tab_order == i32::MAX {
                self.spaces[idx].tab_order = tab_order;
            }
            return idx;
        }
        let idx = self.spaces.len();
        self.spaces.push(SpaceBuild {
            name: clean.to_string(),
            paper,
            tab_order,
            viewports: Vec::new(),
            entity_count: 0,
            bboxes: Vec::new(),
        });
        self.space_index.insert(key, idx);
        idx
    }

    pub(crate) fn push_geom(&mut self, space: usize, layer: usize, color: Rgb, kind: GeomKind) {
        if let Some(ref mut preview) = self.capture_preview {
            if preview.len() < 128 {
                let bbox = crate::cad::model::entity_bbox(&kind);
                if bbox.iter().all(|v| v.is_finite()) {
                    preview.push(CadEntity {
                        space: 0,
                        layer: layer as u32,
                        color,
                        kind,
                        bbox,
                        block_inst: NO_BLOCK_INST,
                    });
                }
            }
            return;
        }
        if self.entities.len() >= self.max_entities {
            self.truncated = true;
            return;
        }
        let bbox = crate::cad::model::entity_bbox(&kind);
        if !bbox.iter().all(|v| v.is_finite()) {
            return;
        }
        self.entities.push(CadEntity {
            space: space as u32,
            layer: layer as u32,
            color,
            kind,
            bbox,
            block_inst: self.active_block_inst,
        });
        if let Some(sp) = self.spaces.get_mut(space) {
            sp.entity_count += 1;
            sp.bboxes.push(bbox);
        }
        if let Some(l) = self.layers.get_mut(layer) {
            l.entity_count += 1;
        }
    }

    pub(crate) fn push_image(&mut self, img: CadRasterImage) {
        if self.capture_preview.is_some() {
            return;
        }
        if let Some(sp) = self.spaces.get_mut(img.space as usize) {
            sp.bboxes.push(img.bbox);
        }
        self.images.push(img);
    }

    pub(crate) fn source_dir(&self) -> Option<&Path> {
        self.source_dir.as_deref()
    }

    fn space_for_raw(&mut self, raw: &RawEntity) -> usize {
        let layout = get(&raw.pairs, 410)
            .map(|s| s.trim())
            .filter(|s| !s.is_empty());
        if let Some(name) = layout {
            if name.eq_ignore_ascii_case("Model") {
                return 0;
            }
            return self.ensure_space(name, true);
        }
        if get_i32_or(&raw.pairs, 67, 0) == 1 {
            return self.ensure_space("Layout1", true);
        }
        0
    }

    fn apply_layer_record(&mut self, pairs: &[(i32, String)]) {
        let Some(name) = get(pairs, 2).filter(|s| !s.trim().is_empty()) else {
            return;
        };
        let idx = self.ensure_layer(name);
        let flags = get_i32_or(pairs, 70, 0);
        let frozen = flags & 1 != 0;
        let locked = flags & 4 != 0;
        let color_index = get_i32(pairs, 62).unwrap_or(7);
        let off = color_index < 0;
        let aci = if color_index == 0 {
            7
        } else {
            color_index.unsigned_abs().clamp(1, 255) as u8
        };
        let color = get_truecolor(pairs).unwrap_or_else(|| aci_to_rgb(aci));
        let visible = !frozen && !off && !name.trim().eq_ignore_ascii_case("Defpoints");
        {
            let l = &mut self.layers[idx];
            l.color = color;
            l.frozen = frozen;
            l.off = off;
            l.locked = locked;
            l.visible = visible;
        }
        if let Some(handle) = get(pairs, 5).filter(|h| !h.trim().is_empty()) {
            self.layer_handles
                .insert(handle.trim().to_string(), self.layers[idx].name.clone());
        }
    }

    fn apply_block_record(&mut self, pairs: &[(i32, String)]) {
        let Some(name) = get(pairs, 2).filter(|s| !s.trim().is_empty()) else {
            return;
        };
        if let Some(handle) = get(pairs, 5).filter(|h| !h.trim().is_empty()) {
            self.block_record_names
                .insert(handle.trim().to_ascii_uppercase(), name.trim().to_string());
        }
        if let Some(layout_h) = get(pairs, 340).filter(|h| !h.trim().is_empty()) {
            self.layout_handle_to_block
                .insert(layout_h.trim().to_ascii_uppercase(), name.trim().to_string());
        }
    }

    fn parse_tables(&mut self, tokens: &[(i32, String)]) {
        let mut i = 0usize;
        while i < tokens.len() {
            if tokens[i].0 == 0 && tokens[i].1.eq_ignore_ascii_case("LAYER") {
                let start = i + 1;
                let mut j = start;
                while j < tokens.len() && tokens[j].0 != 0 {
                    j += 1;
                }
                self.apply_layer_record(&tokens[start..j]);
                i = j;
            } else if tokens[i].0 == 0 && tokens[i].1.eq_ignore_ascii_case("BLOCK_RECORD") {
                let start = i + 1;
                let mut j = start;
                while j < tokens.len() && tokens[j].0 != 0 {
                    j += 1;
                }
                self.apply_block_record(&tokens[start..j]);
                i = j;
            } else {
                i += 1;
            }
        }
    }

    fn apply_layout_object(&mut self, pairs: &[(i32, String)]) {
        let mut handle = String::new();
        let mut in_layout_subclass = false;
        let mut layout_name_sub: Option<String> = None;
        let mut layout_name_any: Option<String> = None;
        let mut tab_order_sub: Option<i32> = None;
        let mut tab_order_any: Option<i32> = None;
        let mut owner_block_sub: Option<String> = None;
        let mut owner_block_any: Option<String> = None;

        for (code, val) in pairs {
            let v = val.trim();
            match *code {
                5 if handle.is_empty() && !v.is_empty() => {
                    handle = v.to_ascii_uppercase();
                }
                100 => {
                    in_layout_subclass = v.eq_ignore_ascii_case("AcDbLayout");
                }
                1 if !v.is_empty() => {
                    if in_layout_subclass {
                        layout_name_sub = Some(v.to_string());
                    }
                    layout_name_any = Some(v.to_string());
                }
                71 => {
                    if let Ok(n) = v.parse::<i32>() {
                        if in_layout_subclass {
                            tab_order_sub = Some(n);
                        }
                        tab_order_any = Some(n);
                    }
                }
                330 if !v.is_empty() => {
                    let u = v.to_ascii_uppercase();
                    if in_layout_subclass {
                        owner_block_sub = Some(u.clone());
                    }
                    owner_block_any = Some(u);
                }
                _ => {}
            }
        }

        let Some(layout_name) = layout_name_sub.or(layout_name_any) else {
            return;
        };
        if layout_name.eq_ignore_ascii_case("Model") {
            return;
        }
        let tab_order = tab_order_sub.or(tab_order_any).unwrap_or(i32::MAX);
        let owner_block = owner_block_sub.or(owner_block_any);

        let block_name = owner_block
            .as_deref()
            .and_then(|h| self.block_record_names.get(h))
            .or_else(|| {
                if handle.is_empty() {
                    None
                } else {
                    self.layout_handle_to_block.get(&handle)
                }
            })
            .cloned();

        if let Some(bname) = block_name {
            let bkey = norm_key(&bname);
            if bkey.starts_with("*model_space") {
                return;
            }
            self.layout_by_block
                .insert(bkey, (layout_name.clone(), tab_order));
        }
        self.ensure_space_with_order(&layout_name, true, tab_order);
    }

    fn apply_imagedef_object(&mut self, pairs: &[(i32, String)]) {
        let Some(handle) = get(pairs, 5).filter(|h| !h.trim().is_empty()) else {
            return;
        };
        let Some(path) = get(pairs, 1).filter(|p| !p.trim().is_empty()) else {
            return;
        };
        self.imagedefs
            .insert(handle.trim().to_ascii_uppercase(), path.trim().to_string());
    }

    fn parse_objects(&mut self, tokens: &[(i32, String)]) {
        let mut i = 0usize;
        while i < tokens.len() {
            if tokens[i].0 == 0 && tokens[i].1.eq_ignore_ascii_case("LAYOUT") {
                let start = i + 1;
                let mut j = start;
                while j < tokens.len() && tokens[j].0 != 0 {
                    j += 1;
                }
                self.apply_layout_object(&tokens[start..j]);
                i = j;
            } else if tokens[i].0 == 0 && tokens[i].1.eq_ignore_ascii_case("IMAGEDEF") {
                let start = i + 1;
                let mut j = start;
                while j < tokens.len() && tokens[j].0 != 0 {
                    j += 1;
                }
                self.apply_imagedef_object(&tokens[start..j]);
                i = j;
            } else {
                i += 1;
            }
        }
    }

    fn parse_blocks(&mut self, tokens: &[(i32, String)]) {
        let mut i = 0usize;
        while i < tokens.len() {
            if tokens[i].0 == 0 && tokens[i].1.eq_ignore_ascii_case("BLOCK") {
                let start = i + 1;
                let mut j = start;
                while j < tokens.len() && tokens[j].0 != 0 {
                    j += 1;
                }
                let header = &tokens[start..j];
                let name = get(header, 2).unwrap_or("").trim().to_string();
                let base = [get_f64_or(header, 10, 0.0), get_f64_or(header, 20, 0.0)];
                i = j;
                let mut ents: Vec<RawEntity> = Vec::new();
                while i < tokens.len() {
                    if tokens[i].0 == 0 && tokens[i].1.eq_ignore_ascii_case("ENDBLK") {
                        i += 1;
                        while i < tokens.len() && tokens[i].0 != 0 {
                            i += 1;
                        }
                        break;
                    }
                    if tokens[i].0 == 0 {
                        let kind = tokens[i].1.trim().to_ascii_uppercase();
                        i += 1;
                        let ps = i;
                        while i < tokens.len() && tokens[i].0 != 0 {
                            i += 1;
                        }
                        if !kind.is_empty() {
                            ents.push(RawEntity {
                                kind,
                                pairs: tokens[ps..i].to_vec(),
                            });
                        }
                    } else {
                        i += 1;
                    }
                }
                let key = norm_key(&name);
                if key.starts_with("*paper_space") {
                    self.paper_space_blocks.push((name, ents));
                } else if !name.is_empty() && !key.starts_with("*model_space") {
                    self.blocks.insert(
                        key,
                        Arc::new(BlockDef {
                            base,
                            entities: ents,
                        }),
                    );
                }
            } else {
                i += 1;
            }
        }
    }

    fn raw_layer_name(raw: &RawEntity) -> &str {
        get(&raw.pairs, 8)
            .filter(|s| !s.trim().is_empty())
            .unwrap_or("0")
    }

    pub(crate) fn effective_layer(&mut self, raw_layer: &str, ctx: Option<InheritCtx>) -> usize {
        if let Some(c) = ctx {
            if raw_layer.trim().eq_ignore_ascii_case("0") {
                return c.layer;
            }
        }
        self.ensure_layer(raw_layer)
    }

    pub(crate) fn effective_color(
        &self,
        pairs: &[(i32, String)],
        layer: usize,
        ctx: Option<InheritCtx>,
    ) -> Rgb {
        if let Some(tc) = get_truecolor(pairs) {
            return tc;
        }
        let layer_color = self
            .layers
            .get(layer)
            .map(|l| l.color)
            .unwrap_or([238, 241, 248]);
        match get_i32(pairs, 62) {
            None | Some(256) => layer_color,
            Some(0) => ctx.map(|c| c.color).unwrap_or(layer_color),
            Some(v) => {
                let aci = v.unsigned_abs().clamp(1, 255) as u8;
                aci_to_rgb(aci)
            }
        }
    }

    fn process_entities(
        &mut self,
        raw: &[RawEntity],
        space: usize,
        ctx: Option<InheritCtx>,
        xform: &Affine,
        depth: usize,
    ) {
        self.process_entities_in_space(raw, space, None, ctx, xform, depth);
    }

    fn process_entities_in_space(
        &mut self,
        raw: &[RawEntity],
        space: usize,
        forced_space: Option<usize>,
        ctx: Option<InheritCtx>,
        xform: &Affine,
        depth: usize,
    ) {
        let mut i = 0usize;
        while i < raw.len() {
            if self.entities.len() >= self.max_entities {
                self.truncated = true;
                break;
            }
            let r = &raw[i];
            let sp = if let Some(forced) = forced_space {
                forced
            } else if depth == 0 {
                self.space_for_raw(r)
            } else {
                space
            };
            match r.kind.as_str() {
                "POLYLINE" => {
                    let mut j = i + 1;
                    while j < raw.len() && raw[j].kind == "VERTEX" {
                        j += 1;
                    }
                    let verts = &raw[i + 1..j];
                    if j < raw.len() && raw[j].kind == "SEQEND" {
                        j += 1;
                    }
                    self.process_polyline(r, verts, sp, ctx, xform);
                    i = j;
                    continue;
                }
                "INSERT" | "MINSERT" => {
                    let has_attribs = get_i32_or(&r.pairs, 66, 0) != 0;
                    if has_attribs {
                        let mut j = i + 1;
                        while j < raw.len() && raw[j].kind == "ATTRIB" {
                            j += 1;
                        }
                        let attrib_ents = &raw[i + 1..j];
                        if j < raw.len() && raw[j].kind == "SEQEND" {
                            j += 1;
                        }
                        let inst_id =
                            self.process_insert_with_attribs(r, attrib_ents, sp, ctx, xform, depth);
                        let prev_active = self.active_block_inst;
                        if let Some(id) = inst_id {
                            self.active_block_inst = id;
                        }
                        for att in attrib_ents {
                            self.process_primitive(att, sp, ctx, xform);
                        }
                        self.active_block_inst = prev_active;
                        i = j;
                        continue;
                    }
                    self.process_insert_with_attribs(r, &[], sp, ctx, xform, depth);
                }
                "DIMENSION" => self.process_dimension(r, sp, ctx, xform, depth),
                "ACAD_TABLE" => self.process_acad_table(r, sp, ctx, xform, depth),
                "VIEWPORT" => {
                    if depth == 0 {
                        self.process_viewport(r, sp);
                    }
                }
                "VERTEX" | "SEQEND" | "ATTDEF" | "ENDBLK" | "BLOCK" => {}
                _ => self.process_primitive(r, sp, ctx, xform),
            }
            i += 1;
        }
    }

    fn process_polyline(
        &mut self,
        header: &RawEntity,
        verts: &[RawEntity],
        space: usize,
        ctx: Option<InheritCtx>,
        xform: &Affine,
    ) {
        if verts.is_empty() {
            return;
        }
        let pairs = &header.pairs;
        let raw_layer = Self::raw_layer_name(header);
        let layer = self.effective_layer(raw_layer, ctx);
        let color = self.effective_color(pairs, layer, ctx);
        let flags = get_i32_or(pairs, 70, 0);
        let closed = flags & 1 != 0;
        let is_3d = flags & 8 != 0 || flags & 16 != 0 || flags & 64 != 0;
        let mut local: Vec<(Pt, f64)> = Vec::with_capacity(verts.len());
        for v in verts {
            let x = get_f64(&v.pairs, 10).unwrap_or(0.0);
            let y = get_f64(&v.pairs, 20).unwrap_or(0.0);
            let bulge = if is_3d { 0.0 } else { get_f64_or(&v.pairs, 42, 0.0) };
            local.push(([x, y], bulge));
        }
        let pts: Vec<Pt> = if is_3d {
            local.iter().map(|(p, _)| xform.apply(*p)).collect()
        } else {
            let comb = xform.compose(&ocs_affine(get_extrusion(pairs)));
            polyline_with_bulges(&local, closed)
                .into_iter()
                .map(|p| comb.apply(p))
                .collect()
        };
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

    fn ensure_block_def(&mut self, key: &str, display_name: &str, block: &Arc<BlockDef>) -> u32 {
        if let Some(&idx) = self.block_def_index.get(key) {
            return idx;
        }
        let idx = self.block_defs.len() as u32;
        // Reserve slot first to prevent infinite recursion on nested blocks.
        self.block_def_index.insert(key.to_string(), idx);
        self.block_defs.push(CadBlockDef {
            name: display_name.to_string(),
            preview_prims: Vec::new(),
            local_bbox: None,
            entity_count: block.entities.len() as u32,
        });
        if self.capture_preview.is_none() {
            let prev_active = self.active_block_inst;
            self.active_block_inst = NO_BLOCK_INST;
            self.capture_preview = Some(Vec::new());
            let base_xform = Affine::translate(-block.base[0], -block.base[1]);
            self.process_entities(&block.entities, 0, None, &base_xform, 1);
            let prims = self.capture_preview.take().unwrap_or_default();
            self.active_block_inst = prev_active;
            let mut local_bbox: Option<BBox4> = None;
            for pe in &prims {
                local_bbox = Some(match local_bbox {
                    Some(a) => merge_bbox(&a, &pe.bbox),
                    None => pe.bbox,
                });
            }
            if let Some(slot) = self.block_defs.get_mut(idx as usize) {
                slot.preview_prims = prims;
                slot.local_bbox = local_bbox;
            }
        }
        idx
    }

    fn process_insert_with_attribs(
        &mut self,
        r: &RawEntity,
        attrib_ents: &[RawEntity],
        space: usize,
        ctx: Option<InheritCtx>,
        xform: &Affine,
        depth: usize,
    ) -> Option<u32> {
        if depth >= MAX_BLOCK_DEPTH {
            return None;
        }
        let end = r
            .pairs
            .iter()
            .position(|(c, _)| *c == 101 || *c == 1001)
            .unwrap_or(r.pairs.len());
        let pairs = &r.pairs[..end];
        let block_name = get(pairs, 2).filter(|s| !s.trim().is_empty())?;
        let key = norm_key(block_name);
        if key.starts_with("*paper_space") || key.starts_with("*model_space") {
            return None;
        }
        let block = self.blocks.get(&key).cloned()?;
        // Reserve/grow layers first (borrow of self).
        let raw_layer = Self::raw_layer_name(r);
        let own_layer = self.ensure_layer(raw_layer);
        let eff_layer = match ctx {
            Some(c) if raw_layer.trim().eq_ignore_ascii_case("0") => c.layer,
            _ => own_layer,
        };
        let eff_color = self.effective_color(pairs, eff_layer, ctx);

        let ins = [get_f64_or(pairs, 10, 0.0), get_f64_or(pairs, 20, 0.0)];
        let sx = get_f64_or(pairs, 41, 1.0);
        let sy = get_f64_or(pairs, 42, 1.0);
        let rot = get_f64_or(pairs, 50, 0.0);
        let ocs = ocs_affine(get_extrusion(pairs));
        let (cols, rows) = if r.kind == "MINSERT" {
            (
                get_i32_or(pairs, 70, 1).clamp(1, 512) as usize,
                get_i32_or(pairs, 71, 1).clamp(1, 512) as usize,
            )
        } else {
            (1, 1)
        };
        let col_sp = get_f64_or(pairs, 44, 0.0);
        let row_sp = get_f64_or(pairs, 45, 0.0);
        let local_base = ocs
            .compose(&Affine::translate(ins[0], ins[1]))
            .compose(&Affine::rotate_deg(rot))
            .compose(&Affine::scale(sx, sy))
            .compose(&Affine::translate(-block.base[0], -block.base[1]));
        let child_ctx = InheritCtx {
            layer: eff_layer,
            color: eff_color,
        };

        let track_instance = depth == 0
            && self.capture_preview.is_none()
            && !key.starts_with("*d")
            && !key.starts_with("*t");
        let block_idx = if track_instance {
            Some(self.ensure_block_def(&key, block_name.trim(), &block))
        } else {
            None
        };
        let attribs: Vec<(String, String)> = if track_instance && !attrib_ents.is_empty() {
            attrib_ents
                .iter()
                .filter_map(|att| {
                    let tag = get(&att.pairs, 2).unwrap_or("").trim().to_string();
                    let val = clean_text_value(get(&att.pairs, 1).unwrap_or(""));
                    if tag.is_empty() && val.is_empty() {
                        None
                    } else {
                        Some((tag, val))
                    }
                })
                .collect()
        } else {
            Vec::new()
        };

        let mut first_inst_id: Option<u32> = None;
        for col in 0..cols {
            for row in 0..rows {
                if self.entities.len() >= self.max_entities {
                    self.truncated = true;
                    return first_inst_id;
                }
                let grid = Affine::translate(col as f64 * col_sp, row as f64 * row_sp);
                let local = local_base.compose(&grid);
                let child_xform = xform.compose(&local);
                if self.capture_preview.is_none() {
                    self.block_instance_count = self.block_instance_count.saturating_add(1);
                    self.block_defs_used.insert(key.clone());
                }

                let prev_active = self.active_block_inst;
                let ent_start = self.entities.len();
                let cur_inst_id = if let Some(b_idx) = block_idx {
                    let id = self.block_instances.len() as u32;
                    let w_ins = child_xform.apply(block.base);
                    self.block_instances.push(CadBlockInstance {
                        id,
                        block_idx: b_idx,
                        space: space as u32,
                        layer: eff_layer as u32,
                        insert_pt: w_ins,
                        bbox: [w_ins[0], w_ins[1], w_ins[0], w_ins[1]],
                        scale: [sx, sy],
                        rotation_deg: rot + xform.rotation_deg(),
                        attribs: if col == 0 && row == 0 {
                            attribs.clone()
                        } else {
                            Vec::new()
                        },
                    });
                    self.active_block_inst = id;
                    if first_inst_id.is_none() {
                        first_inst_id = Some(id);
                    }
                    Some(id)
                } else {
                    None
                };

                self.process_entities(
                    &block.entities,
                    space,
                    Some(child_ctx),
                    &child_xform,
                    depth + 1,
                );
                self.active_block_inst = prev_active;

                if let Some(id) = cur_inst_id {
                    let mut acc: Option<BBox4> = None;
                    for e in &self.entities[ent_start..] {
                        acc = Some(match acc {
                            Some(a) => merge_bbox(&a, &e.bbox),
                            None => e.bbox,
                        });
                    }
                    if let Some(b) = acc {
                        if let Some(inst) = self.block_instances.get_mut(id as usize) {
                            inst.bbox = b;
                        }
                    }
                }
            }
        }
        first_inst_id
    }

    /// Expands an `ACAD_TABLE` entity using ONLY the `AcDbBlockReference` subclass for
    /// block name, insertion point, scale, and rotation (preventing `AcDbTable` group 41
    /// cell-margin values from stretching the table horizontally!). Falls back to
    /// synthesizing the table grid + cell text when no anonymous `*T...` block exists.
    fn process_acad_table(
        &mut self,
        r: &RawEntity,
        space: usize,
        ctx: Option<InheritCtx>,
        xform: &Affine,
        depth: usize,
    ) {
        if depth >= MAX_BLOCK_DEPTH {
            return;
        }
        let pairs = &r.pairs;
        let end_all = pairs
            .iter()
            .position(|(c, _)| *c == 101 || *c == 1001)
            .unwrap_or(pairs.len());
        let trimmed = &pairs[..end_all];

        let table_marker = trimmed
            .iter()
            .position(|(c, v)| *c == 100 && v.trim().eq_ignore_ascii_case("AcDbTable"));
        let block_ref_pairs: &[(i32, String)] = if let Some(bref_start) = trimmed
            .iter()
            .position(|(c, v)| *c == 100 && v.trim().eq_ignore_ascii_case("AcDbBlockReference"))
        {
            let start = bref_start + 1;
            let stop = trimmed[start..]
                .iter()
                .position(|(c, _)| *c == 100)
                .map(|off| start + off)
                .unwrap_or(trimmed.len());
            &trimmed[start..stop]
        } else {
            &trimmed[..table_marker.unwrap_or(trimmed.len())]
        };

        let table_pairs: &[(i32, String)] = match table_marker {
            Some(pos) => &trimmed[pos + 1..],
            None => &[],
        };
        let table_hdr_end = table_pairs
            .iter()
            .position(|(c, _)| *c == 171)
            .unwrap_or(table_pairs.len());
        let table_hdr = &table_pairs[..table_hdr_end];

        let raw_layer = Self::raw_layer_name(r);
        let own_layer = self.ensure_layer(raw_layer);
        let eff_layer = match ctx {
            Some(c) if raw_layer.trim().eq_ignore_ascii_case("0") => c.layer,
            _ => own_layer,
        };
        let eff_color = self.effective_color(trimmed, eff_layer, ctx);

        let ins = [
            get_f64_or(block_ref_pairs, 10, 0.0),
            get_f64_or(block_ref_pairs, 20, 0.0),
        ];
        let sx = get_f64_or(block_ref_pairs, 41, 1.0);
        let sy = get_f64_or(block_ref_pairs, 42, 1.0);
        let rot = if let Some(r50) = get_f64(block_ref_pairs, 50) {
            r50
        } else if let (Some(dx), Some(dy)) = (get_f64(table_hdr, 11), get_f64(table_hdr, 21)) {
            if dx.abs() + dy.abs() > 1e-12 {
                dy.atan2(dx).to_degrees()
            } else {
                0.0
            }
        } else {
            0.0
        };
        let ocs = ocs_affine(get_extrusion(block_ref_pairs));
        let base_xform = xform
            .compose(&ocs)
            .compose(&Affine::translate(ins[0], ins[1]))
            .compose(&Affine::rotate_deg(rot))
            .compose(&Affine::scale(sx, sy));

        if let Some(block_name) = get(block_ref_pairs, 2).filter(|s| !s.trim().is_empty()) {
            let key = norm_key(block_name);
            if !key.starts_with("*paper_space") && !key.starts_with("*model_space") {
                if let Some(block) = self.blocks.get(&key).cloned() {
                    let child_xform =
                        base_xform.compose(&Affine::translate(-block.base[0], -block.base[1]));
                    self.block_instance_count = self.block_instance_count.saturating_add(1);
                    self.block_defs_used.insert(key);
                    self.process_entities(
                        &block.entities,
                        space,
                        Some(InheritCtx {
                            layer: eff_layer,
                            color: eff_color,
                        }),
                        &child_xform,
                        depth + 1,
                    );
                    return;
                }
            }
        }

        // Fallback: synthesize table grid + cell text directly from AcDbTable metadata.
        let n_rows = get_i32_or(table_hdr, 91, 0).clamp(0, 512) as usize;
        let n_cols = get_i32_or(table_hdr, 92, 0).clamp(0, 128) as usize;
        if n_rows == 0 || n_cols == 0 {
            return;
        }
        let mut row_heights: Vec<f64> = table_hdr
            .iter()
            .filter(|(c, _)| *c == 141)
            .filter_map(|(_, v)| v.trim().parse::<f64>().ok().filter(|x| x.is_finite() && *x > 0.0))
            .collect();
        let mut col_widths: Vec<f64> = table_hdr
            .iter()
            .filter(|(c, _)| *c == 142)
            .filter_map(|(_, v)| v.trim().parse::<f64>().ok().filter(|x| x.is_finite() && *x > 0.0))
            .collect();
        let def_rh = row_heights.first().copied().unwrap_or(10.0);
        let def_cw = col_widths.first().copied().unwrap_or(30.0);
        row_heights.resize(n_rows, def_rh);
        col_widths.resize(n_cols, def_cw);

        let total_w: f64 = col_widths.iter().sum();
        let total_h: f64 = row_heights.iter().sum();
        // Horizontal grid lines (table grows downward in -Y from insertion point).
        let mut y_acc = 0.0;
        for (r_idx, &rh) in row_heights.iter().enumerate() {
            let a = base_xform.apply([0.0, -y_acc]);
            let b = base_xform.apply([total_w, -y_acc]);
            self.push_geom(
                space,
                eff_layer,
                eff_color,
                GeomKind::Polyline {
                    pts: vec![a, b],
                    closed: false,
                    filled: false,
                },
            );
            y_acc += rh;
            if r_idx + 1 == n_rows {
                let a = base_xform.apply([0.0, -y_acc]);
                let b = base_xform.apply([total_w, -y_acc]);
                self.push_geom(
                    space,
                    eff_layer,
                    eff_color,
                    GeomKind::Polyline {
                        pts: vec![a, b],
                        closed: false,
                        filled: false,
                    },
                );
            }
        }
        // Vertical grid lines.
        let mut x_acc = 0.0;
        for (c_idx, &cw) in col_widths.iter().enumerate() {
            let a = base_xform.apply([x_acc, 0.0]);
            let b = base_xform.apply([x_acc, -total_h]);
            self.push_geom(
                space,
                eff_layer,
                eff_color,
                GeomKind::Polyline {
                    pts: vec![a, b],
                    closed: false,
                    filled: false,
                },
            );
            x_acc += cw;
            if c_idx + 1 == n_cols {
                let a = base_xform.apply([x_acc, 0.0]);
                let b = base_xform.apply([x_acc, -total_h]);
                self.push_geom(
                    space,
                    eff_layer,
                    eff_color,
                    GeomKind::Polyline {
                        pts: vec![a, b],
                        closed: false,
                        filled: false,
                    },
                );
            }
        }
        // Extract cell text records (each starts at group 171).
        let default_th = get_f64_or(table_hdr, 140, def_rh * 0.35).abs().max(1e-4);
        let mut cells: Vec<String> = Vec::new();
        let mut idx = table_hdr_end;
        while idx < table_pairs.len() {
            if table_pairs[idx].0 == 171 {
                idx += 1;
                let mut raw_txt = String::new();
                while idx < table_pairs.len() && table_pairs[idx].0 != 171 {
                    let (code, val) = &table_pairs[idx];
                    if matches!(*code, 1 | 3 | 302 | 303) {
                        raw_txt.push_str(val);
                    }
                    idx += 1;
                }
                cells.push(clean_mtext(&raw_txt));
            } else {
                idx += 1;
            }
        }
        let scale = base_xform.uniform_scale().max(1e-9);
        let world_rot = base_xform.rotation_deg();
        let mut ry = 0.0;
        for (r_idx, &rh) in row_heights.iter().enumerate() {
            let mut cx = 0.0;
            for (c_idx, &cw) in col_widths.iter().enumerate() {
                if let Some(txt) = cells.get(r_idx * n_cols + c_idx) {
                    if !txt.is_empty() {
                        let w = base_xform.apply([cx + cw * 0.5, -(ry + rh * 0.5)]);
                        self.push_geom(
                            space,
                            eff_layer,
                            eff_color,
                            GeomKind::Text {
                                x: w[0],
                                y: w[1],
                                height: default_th * scale,
                                rotation_deg: world_rot,
                                text: txt.clone(),
                                h_align: 1,
                                v_align: 2,
                            },
                        );
                    }
                }
                cx += cw;
            }
            ry += rh;
        }
    }

    fn process_dimension(
        &mut self,
        r: &RawEntity,
        space: usize,
        ctx: Option<InheritCtx>,
        xform: &Affine,
        depth: usize,
    ) {
        if depth >= MAX_BLOCK_DEPTH {
            return;
        }
        let end = r
            .pairs
            .iter()
            .position(|(c, _)| *c == 101 || *c == 1001)
            .unwrap_or(r.pairs.len());
        let pairs = &r.pairs[..end];
        let raw_layer = Self::raw_layer_name(r);
        let own_layer = self.ensure_layer(raw_layer);
        let eff_layer = match ctx {
            Some(c) if raw_layer.trim().eq_ignore_ascii_case("0") => c.layer,
            _ => own_layer,
        };
        let eff_color = self.effective_color(pairs, eff_layer, ctx);

        if let Some(block_name) = get(pairs, 2).filter(|s| !s.trim().is_empty()) {
            let key = norm_key(block_name);
            if let Some(block) = self.blocks.get(&key).cloned() {
                let local = xform.compose(&Affine::translate(-block.base[0], -block.base[1]));
                self.block_instance_count = self.block_instance_count.saturating_add(1);
                self.block_defs_used.insert(key);
                self.process_entities(
                    &block.entities,
                    space,
                    Some(InheritCtx {
                        layer: eff_layer,
                        color: eff_color,
                    }),
                    &local,
                    depth + 1,
                );
                return;
            }
        }
        // Fallback: extension line + measurement text.
        let p13 = match (get_f64(pairs, 13), get_f64(pairs, 23)) {
            (Some(x), Some(y)) => Some([x, y]),
            _ => None,
        };
        let p14 = match (get_f64(pairs, 14), get_f64(pairs, 24)) {
            (Some(x), Some(y)) => Some([x, y]),
            _ => None,
        };
        if let (Some(a), Some(b)) = (p13, p14) {
            self.push_geom(
                space,
                eff_layer,
                eff_color,
                GeomKind::Polyline {
                    pts: vec![xform.apply(a), xform.apply(b)],
                    closed: false,
                    filled: false,
                },
            );
        }
        let override_text = get(pairs, 1).unwrap_or("").trim();
        let measurement = get_f64(pairs, 42);
        let text = if !override_text.is_empty() && override_text != "<>" {
            clean_text_value(override_text)
        } else if let Some(m) = measurement {
            format!("{m:.2}")
        } else {
            String::new()
        };
        if !text.is_empty() {
            let pos = match (get_f64(pairs, 11), get_f64(pairs, 21)) {
                (Some(x), Some(y)) => Some([x, y]),
                _ => match (p13, p14) {
                    (Some(a), Some(b)) => Some([(a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5]),
                    _ => None,
                },
            };
            if let Some(p) = pos {
                let h = get_f64_or(pairs, 140, 2.5).abs().max(1e-4);
                let rot = get_f64_or(pairs, 50, 0.0);
                let w = xform.apply(p);
                let scale = xform.uniform_scale().max(1e-9);
                self.push_geom(
                    space,
                    eff_layer,
                    eff_color,
                    GeomKind::Text {
                        x: w[0],
                        y: w[1],
                        height: h * scale,
                        rotation_deg: rot + xform.rotation_deg(),
                        text,
                        h_align: 1,
                        v_align: 2,
                    },
                );
            }
        }
    }

    fn process_viewport(&mut self, r: &RawEntity, space: usize) {
        let pairs = &r.pairs;
        let id = get_i32_or(pairs, 69, 0);
        let cx = get_f64_or(pairs, 10, 0.0);
        let cy = get_f64_or(pairs, 20, 0.0);
        let w = get_f64(pairs, 40).unwrap_or(0.0).abs();
        let h = get_f64(pairs, 41).unwrap_or(0.0).abs();
        if w <= 1e-9 || h <= 1e-9 {
            return;
        }
        let target = [get_f64_or(pairs, 17, 0.0), get_f64_or(pairs, 27, 0.0)];
        let view_center = [get_f64_or(pairs, 12, cx), get_f64_or(pairs, 22, cy)];
        let twist_deg = get_f64_or(pairs, 51, 0.0);
        let vh = get_f64(pairs, 45).unwrap_or(h).abs();
        let mw = vh * (w / h);
        let status = get_i32_or(pairs, 90, 0);
        let paper_bbox = [cx - w * 0.5, cy - h * 0.5, cx + w * 0.5, cy + h * 0.5];

        // Transform the 4 DCS corners into WCS via inverse twist + target for an exact query AABB.
        let inv_rad = (-twist_deg).to_radians();
        let (sin_t, cos_t) = inv_rad.sin_cos();
        let dcs_corners = [
            [view_center[0] - mw * 0.5, view_center[1] - vh * 0.5],
            [view_center[0] + mw * 0.5, view_center[1] - vh * 0.5],
            [view_center[0] + mw * 0.5, view_center[1] + vh * 0.5],
            [view_center[0] - mw * 0.5, view_center[1] + vh * 0.5],
        ];
        let mut model_bbox = [f64::INFINITY, f64::INFINITY, f64::NEG_INFINITY, f64::NEG_INFINITY];
        for c in dcs_corners {
            let wx = target[0] + c[0] * cos_t - c[1] * sin_t;
            let wy = target[1] + c[0] * sin_t + c[1] * cos_t;
            model_bbox[0] = model_bbox[0].min(wx);
            model_bbox[1] = model_bbox[1].min(wy);
            model_bbox[2] = model_bbox[2].max(wx);
            model_bbox[3] = model_bbox[3].max(wy);
        }

        let mut frozen: Vec<String> = Vec::new();
        for (code, val) in pairs {
            if *code == 331 {
                if let Some(name) = self.layer_handles.get(val.trim()) {
                    if !frozen.iter().any(|f| f.eq_ignore_ascii_case(name)) {
                        frozen.push(name.clone());
                    }
                }
            }
        }
        let Some(sp) = self.spaces.get_mut(space) else {
            return;
        };
        if !sp.paper {
            return;
        }
        // Inactive layouts exported by AutoCAD frequently emit `69 = 0` for BOTH the paper-space
        // sheet frame viewport AND the model viewports, so identify the sheet frame geometrically.
        let is_paper_sheet = id == 1
            || (sp.viewports.is_empty()
                && (view_center[0] - cx).abs() < 1e-3
                && (view_center[1] - cy).abs() < 1e-3
                && (vh - h).abs() < 1e-3
                && target[0].abs() < 1e-3
                && target[1].abs() < 1e-3
                && twist_deg.abs() < 1e-6);
        sp.viewports.push(ViewportInfo {
            id,
            layer: Self::raw_layer_name(r).to_string(),
            paper_bbox,
            model_bbox,
            frozen_layers: frozen,
            status,
            twist_deg,
            target,
            view_center,
            is_paper_sheet,
        });
    }

    fn apply_insunits(&mut self, header: &[(i32, String)]) {
        for i in 0..header.len() {
            if header[i].0 == 9 && header[i].1.trim().eq_ignore_ascii_case("$INSUNITS") {
                for (code, val) in header.iter().skip(i + 1).take(4) {
                    if *code == 70 {
                        if let Ok(unit) = val.trim().parse::<i32>() {
                            let (scale, label) = match unit {
                                1 => (0.0254, "in"),
                                2 => (0.3048, "ft"),
                                3 => (1609.344, "mi"),
                                4 => (0.001, "mm"),
                                5 => (0.01, "cm"),
                                6 => (1.0, "m"),
                                7 => (1000.0, "km"),
                                8 => (2.54e-8, "µin"),
                                9 => (2.54e-5, "mil"),
                                10 => (0.9144, "yd"),
                                11 => (1e-10, "Å"),
                                12 => (1e-9, "nm"),
                                13 => (1e-6, "µm"),
                                14 => (0.1, "dm"),
                                15 => (10.0, "dam"),
                                16 => (100.0, "hm"),
                                17 => (1e9, "Gm"),
                                _ => (1.0, ""),
                            };
                            self.unit_scale = scale;
                            self.unit_label = label.to_string();
                        }
                        break;
                    }
                    if *code == 9 {
                        break;
                    }
                }
                break;
            }
        }
    }

    /// Projects Model Space (`space == 0`) geometry into every active Paper Space
    /// `VIEWPORT`, respecting per-viewport frozen layers, view twist, and clipping
    /// cleanly to each viewport's `paper_bbox`. Uses an R-tree for O(log N + K) queries.
    fn project_paper_space_viewports(&mut self) {
        use crate::cad::model::EntityIndex;
        // Snapshot the list of (space_idx, ViewportInfo) so we can append projected entities cleanly.
        let mut jobs: Vec<(usize, ViewportInfo)> = Vec::new();
        for (sp_idx, sp) in self.spaces.iter().enumerate().skip(1) {
            if !sp.paper {
                continue;
            }
            for vp in &sp.viewports {
                // Skip the paper-space sheet frame itself and explicitly turned-off viewports (0x20000).
                if vp.is_paper_sheet || (vp.status & 0x20000) != 0 {
                    continue;
                }
                let pw = vp.paper_bbox[2] - vp.paper_bbox[0];
                let ph = vp.paper_bbox[3] - vp.paper_bbox[1];
                let mw = vp.model_bbox[2] - vp.model_bbox[0];
                let mh = vp.model_bbox[3] - vp.model_bbox[1];
                if pw > 1e-9 && ph > 1e-9 && mw > 1e-9 && mh > 1e-9 {
                    jobs.push((sp_idx, vp.clone()));
                }
            }
        }
        if jobs.is_empty() {
            return;
        }

        // Build a single temporary R-tree over Model Space (`space == 0`) entities.
        let model_entries: Vec<EntityIndex> = self
            .entities
            .iter()
            .enumerate()
            .filter(|(_, e)| e.space == 0)
            .map(|(i, e)| {
                let b = e.bbox;
                let diag = (b[2] - b[0]).hypot(b[3] - b[1]) as f32;
                EntityIndex {
                    id: i as u32,
                    space: 0,
                    layer: e.layer,
                    diag: if diag.is_finite() { diag } else { 0.0 },
                    bbox: b,
                }
            })
            .collect();
        if model_entries.is_empty() {
            return;
        }
        let rtree = rstar::RTree::bulk_load(model_entries);

        let layer_names_lower: Vec<String> = self
            .layers
            .iter()
            .map(|l| l.name.to_ascii_lowercase())
            .collect();

        for (sp_idx, vp) in jobs {
            if self.entities.len() >= self.max_entities {
                self.truncated = true;
                break;
            }
            let frozen_set: HashSet<String> = vp
                .frozen_layers
                .iter()
                .map(|s| s.to_ascii_lowercase())
                .collect();
            let pb = vp.paper_bbox;
            let mb = vp.model_bbox;
            let pcx = (pb[0] + pb[2]) * 0.5;
            let pcy = (pb[1] + pb[3]) * 0.5;
            let vcx = vp.view_center[0];
            let vcy = vp.view_center[1];
            let tx = vp.target[0];
            let ty = vp.target[1];
            let twist_deg = vp.twist_deg;
            let (sin_t, cos_t) = twist_deg.to_radians().sin_cos();

            // Exact paper/model scale along the un-twisted DCS height/width.
            let pw = pb[2] - pb[0];
            let ph = pb[3] - pb[1];
            // Recover view height from model_bbox when twist is zero; otherwise approximate safely.
            let scale = if twist_deg.abs() < 1e-6 {
                (pw / (mb[2] - mb[0])).min(ph / (mb[3] - mb[1]))
            } else {
                let c = cos_t.abs();
                let s = sin_t.abs();
                let denom = c * c - s * s;
                let mbw = mb[2] - mb[0];
                let mbh = mb[3] - mb[1];
                let vh = if denom.abs() > 1e-3 {
                    ((mbh * c - mbw * s) / denom).abs().max(1e-9)
                } else {
                    (mbh / (c + s * (pw / ph))).max(1e-9)
                };
                ph / vh
            };
            if !scale.is_finite() || scale <= 0.0 {
                continue;
            }
            let map_pt = |p: Pt| -> Pt {
                let dx = p[0] - tx;
                let dy = p[1] - ty;
                let rx = dx * cos_t - dy * sin_t;
                let ry = dx * sin_t + dy * cos_t;
                [pcx + (rx - vcx) * scale, pcy + (ry - vcy) * scale]
            };

            let mut projected_for_vp: Vec<(usize, Rgb, GeomKind)> = Vec::new();

            // Emit viewport border rectangle on its own layer if visible and not Defpoints.
            if !vp.layer.trim().eq_ignore_ascii_case("Defpoints") {
                if let Some(&vp_layer_idx) = self.layer_index.get(&norm_key(&vp.layer)) {
                    let vp_layer = &self.layers[vp_layer_idx];
                    if vp_layer.visible {
                        projected_for_vp.push((
                            vp_layer_idx,
                            vp_layer.color,
                            GeomKind::Polyline {
                                pts: vec![
                                    [pb[0], pb[1]],
                                    [pb[2], pb[1]],
                                    [pb[2], pb[3]],
                                    [pb[0], pb[3]],
                                    [pb[0], pb[1]],
                                ],
                                closed: true,
                                filled: false,
                            },
                        ));
                    }
                }
            }

            let mb_aabb = rstar::AABB::from_corners([mb[0], mb[1]], [mb[2], mb[3]]);
            let mut candidate_ids: Vec<(u32, f32)> = rtree
                .locate_in_envelope_intersecting(&mb_aabb)
                .filter(|item| {
                    layer_names_lower
                        .get(item.layer as usize)
                        .is_none_or(|lname| !frozen_set.contains(lname))
                })
                .map(|item| (item.id, item.diag))
                .collect();
            if candidate_ids.len() > MAX_VIEWPORT_PROJ_ENTITIES {
                candidate_ids.select_nth_unstable_by(MAX_VIEWPORT_PROJ_ENTITIES, |a, b| {
                    b.1.total_cmp(&a.1)
                });
                candidate_ids.truncate(MAX_VIEWPORT_PROJ_ENTITIES);
            }
            candidate_ids.sort_unstable_by_key(|c| c.0);

            for (eid, _diag) in candidate_ids {
                let e = &self.entities[eid as usize];
                let layer_idx = e.layer as usize;
                let color = e.color;
                match &e.kind {
                    GeomKind::Polyline { pts, closed, filled } => {
                        if pts.len() < 2 {
                            continue;
                        }
                        let fully_inside = twist_deg.abs() < 1e-6
                            && e.bbox[0] >= mb[0]
                            && e.bbox[2] <= mb[2]
                            && e.bbox[1] >= mb[1]
                            && e.bbox[3] <= mb[3];
                        if fully_inside {
                            let mapped: Vec<Pt> = pts.iter().map(|&p| map_pt(p)).collect();
                            projected_for_vp.push((
                                layer_idx,
                                color,
                                GeomKind::Polyline {
                                    pts: mapped,
                                    closed: *closed,
                                    filled: *filled,
                                },
                            ));
                        } else {
                            let n = pts.len();
                            let seg_count = if *closed { n } else { n - 1 };
                            let mut chain: Vec<Pt> = Vec::new();
                            for s in 0..seg_count {
                                let a = map_pt(pts[s]);
                                let b = map_pt(pts[(s + 1) % n]);
                                if let Some((ca, cb)) = clip_segment_to_rect(a, b, pb) {
                                    let contiguous = chain.last().is_some_and(|&prev| {
                                        (prev[0] - ca[0]).abs() <= 1e-6
                                            && (prev[1] - ca[1]).abs() <= 1e-6
                                    });
                                    if contiguous {
                                        chain.push(cb);
                                    } else {
                                        if chain.len() >= 2 {
                                            projected_for_vp.push((
                                                layer_idx,
                                                color,
                                                GeomKind::Polyline {
                                                    pts: std::mem::take(&mut chain),
                                                    closed: false,
                                                    filled: false,
                                                },
                                            ));
                                        }
                                        chain.clear();
                                        chain.push(ca);
                                        chain.push(cb);
                                    }
                                } else if chain.len() >= 2 {
                                    projected_for_vp.push((
                                        layer_idx,
                                        color,
                                        GeomKind::Polyline {
                                            pts: std::mem::take(&mut chain),
                                            closed: false,
                                            filled: false,
                                        },
                                    ));
                                    chain.clear();
                                }
                            }
                            if chain.len() >= 2 {
                                projected_for_vp.push((
                                    layer_idx,
                                    color,
                                    GeomKind::Polyline {
                                        pts: chain,
                                        closed: false,
                                        filled: false,
                                    },
                                ));
                            }
                        }
                    }
                    GeomKind::Circle { cx, cy, r } => {
                        let c = map_pt([*cx, *cy]);
                        let rp = *r * scale;
                        if point_in_rect(c, pb) && rp.is_finite() && rp > 1e-9 {
                            projected_for_vp.push((
                                layer_idx,
                                color,
                                GeomKind::Circle {
                                    cx: c[0],
                                    cy: c[1],
                                    r: rp,
                                },
                            ));
                        }
                    }
                    GeomKind::Arc {
                        cx,
                        cy,
                        r,
                        start_deg,
                        end_deg,
                    } => {
                        let c = map_pt([*cx, *cy]);
                        let rp = *r * scale;
                        if point_in_rect(c, pb) && rp.is_finite() && rp > 1e-9 {
                            projected_for_vp.push((
                                layer_idx,
                                color,
                                GeomKind::Arc {
                                    cx: c[0],
                                    cy: c[1],
                                    r: rp,
                                    start_deg: (*start_deg + twist_deg).rem_euclid(360.0),
                                    end_deg: (*end_deg + twist_deg).rem_euclid(360.0),
                                },
                            ));
                        }
                    }
                    GeomKind::Point { x, y } => {
                        let p = map_pt([*x, *y]);
                        if point_in_rect(p, pb) {
                            projected_for_vp.push((
                                layer_idx,
                                color,
                                GeomKind::Point { x: p[0], y: p[1] },
                            ));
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
                        let p = map_pt([*x, *y]);
                        if point_in_rect(p, pb) {
                            projected_for_vp.push((
                                layer_idx,
                                color,
                                GeomKind::Text {
                                    x: p[0],
                                    y: p[1],
                                    height: (*height * scale).max(1e-6),
                                    rotation_deg: *rotation_deg + twist_deg,
                                    text: text.clone(),
                                    h_align: *h_align,
                                    v_align: *v_align,
                                },
                            ));
                        }
                    }
                }
            }

            for (layer_idx, color, kind) in projected_for_vp {
                if self.entities.len() >= self.max_entities {
                    self.truncated = true;
                    break;
                }
                self.push_geom(sp_idx, layer_idx, color, kind);
            }

            // Project Model Space raster images whose bbox intersects this viewport.
            let mut proj_imgs: Vec<CadRasterImage> = Vec::new();
            for img in &self.images {
                if img.space != 0 {
                    continue;
                }
                if layer_names_lower
                    .get(img.layer as usize)
                    .is_some_and(|lname| frozen_set.contains(lname))
                {
                    continue;
                }
                if img.bbox[2] < mb[0]
                    || img.bbox[0] > mb[2]
                    || img.bbox[3] < mb[1]
                    || img.bbox[1] > mb[3]
                {
                    continue;
                }
                let p0 = map_pt(img.origin);
                let pu = map_pt([img.origin[0] + img.u_vec[0], img.origin[1] + img.u_vec[1]]);
                let pv = map_pt([img.origin[0] + img.v_vec[0], img.origin[1] + img.v_vec[1]]);
                let puv = map_pt([
                    img.origin[0] + img.u_vec[0] + img.v_vec[0],
                    img.origin[1] + img.u_vec[1] + img.v_vec[1],
                ]);
                let bbox = [
                    p0[0].min(pu[0]).min(pv[0]).min(puv[0]),
                    p0[1].min(pu[1]).min(pv[1]).min(puv[1]),
                    p0[0].max(pu[0]).max(pv[0]).max(puv[0]),
                    p0[1].max(pu[1]).max(pv[1]).max(puv[1]),
                ];
                // Clip projected image to the viewport's paper rectangle.
                let clip_pts = vec![
                    [pb[0], pb[1]],
                    [pb[2], pb[1]],
                    [pb[2], pb[3]],
                    [pb[0], pb[3]],
                ];
                proj_imgs.push(CadRasterImage {
                    space: sp_idx as u32,
                    layer: img.layer,
                    origin: p0,
                    u_vec: [pu[0] - p0[0], pu[1] - p0[1]],
                    v_vec: [pv[0] - p0[0], pv[1] - p0[1]],
                    clip_pts,
                    png_bytes: img.png_bytes.clone(),
                    pixel_width: img.pixel_width,
                    pixel_height: img.pixel_height,
                    bbox,
                });
            }
            for pi in proj_imgs {
                self.push_image(pi);
            }
        }
    }

    fn finish(mut self, sha1: &str, name: &str, ext: &str) -> CadGeomData {
        // Process all additional Paper Space blocks (`*Paper_Space0`, `*Paper_Space1`, ..., `*Paper_SpaceN`).
        let raw_blocks = std::mem::take(&mut self.paper_space_blocks);
        for (block_name, ents) in raw_blocks {
            if ents.is_empty() {
                continue;
            }
            let bkey = norm_key(&block_name);
            let mapped_layout = self.layout_by_block.get(&bkey).cloned();
            // `*Paper_Space` (without numeric suffix) is AutoCAD's active paper-space mirror
            // whose entities live in ENTITIES (`67=1`). Only materialize it from BLOCKS when
            // OBJECTS/LAYOUT explicitly declares it and ENTITIES didn't already populate it.
            if bkey == "*paper_space" && mapped_layout.is_none() {
                continue;
            }
            let (layout_name, tab_order) = mapped_layout
                .unwrap_or_else(|| (fallback_paper_layout_name(&block_name), i32::MAX));
            let sp_idx = self.ensure_space_with_order(&layout_name, true, tab_order);
            if bkey == "*paper_space"
                && (self.spaces[sp_idx].entity_count > 0 || !self.spaces[sp_idx].viewports.is_empty())
            {
                continue;
            }
            self.process_entities_in_space(
                &ents,
                sp_idx,
                Some(sp_idx),
                None,
                &Affine::identity(),
                0,
            );
        }

        // Project Model Space geometry through every active Paper Space VIEWPORT (id > 1).
        self.project_paper_space_viewports();

        // Sort Paper Space layouts (`spaces[1..]`) by AutoCAD tab_order + natural name; keep Model at index 0.
        if self.spaces.len() > 2 {
            let mut order: Vec<usize> = (0..self.spaces.len()).collect();
            order[1..].sort_by(|&a, &b| {
                let sa = &self.spaces[a];
                let sb = &self.spaces[b];
                sa.tab_order
                    .cmp(&sb.tab_order)
                    .then_with(|| natural_cmp(&sa.name, &sb.name))
            });
            let mut remap = vec![0usize; self.spaces.len()];
            for (new_idx, &old_idx) in order.iter().enumerate() {
                remap[old_idx] = new_idx;
            }
            for e in &mut self.entities {
                if let Some(&mapped) = remap.get(e.space as usize) {
                    e.space = mapped as u32;
                }
            }
            for bi in &mut self.block_instances {
                if let Some(&mapped) = remap.get(bi.space as usize) {
                    bi.space = mapped as u32;
                }
            }
            for img in &mut self.images {
                if let Some(&mapped) = remap.get(img.space as usize) {
                    img.space = mapped as u32;
                }
            }
            let mut old_spaces: Vec<Option<SpaceBuild>> =
                self.spaces.drain(..).map(Some).collect();
            for old_idx in order {
                if let Some(sp) = old_spaces[old_idx].take() {
                    self.spaces.push(sp);
                }
            }
        }

        let layers: Vec<CadLayer> = self
            .layers
            .iter()
            .map(|l| CadLayer {
                name: l.name.clone(),
                color: l.color,
                visible: l.visible,
                frozen: l.frozen,
                off: l.off,
                locked: l.locked,
                entity_count: l.entity_count,
            })
            .collect();
        let spaces: Vec<CadSpace> = self
            .spaces
            .into_iter()
            .map(|s| {
                // For Paper Space layouts, compute extents from the full union of the sheet's
                // paper-space bounding boxes (including all viewports) so dense keyplan viewports
                // never cause IQR outlier filtering to crop off the title block or main viewport.
                let extents = if s.paper {
                    let mut acc: Option<BBox4> = None;
                    for vp in &s.viewports {
                        if vp.is_paper_sheet {
                            continue;
                        }
                        let pb = vp.paper_bbox;
                        if pb.iter().all(|v| v.is_finite()) {
                            acc = Some(match acc {
                                Some(a) => [a[0].min(pb[0]), a[1].min(pb[1]), a[2].max(pb[2]), a[3].max(pb[3])],
                                None => pb,
                            });
                        }
                    }
                    for b in &s.bboxes {
                        if b.iter().all(|v| v.is_finite()) {
                            acc = Some(match acc {
                                Some(a) => [a[0].min(b[0]), a[1].min(b[1]), a[2].max(b[2]), a[3].max(b[3])],
                                None => *b,
                            });
                        }
                    }
                    acc.or_else(|| dominant_extents(&s.bboxes))
                } else {
                    dominant_extents(&s.bboxes)
                };
                CadSpace {
                    extents,
                    name: s.name,
                    paper: s.paper,
                    viewports: s.viewports,
                    entity_count: s.entity_count,
                }
            })
            .collect();
        let extents = spaces
            .first()
            .and_then(|s| s.extents)
            .or_else(|| {
                let all_bboxes: Vec<BBox4> = self.entities.iter().map(|e| e.bbox).collect();
                dominant_extents(&all_bboxes)
            });
        let lod_items: Vec<LodItem> = self
            .entities
            .iter()
            .enumerate()
            .map(|(i, e)| {
                let b = e.bbox;
                LodItem {
                    entity: i as u32,
                    x: (b[0] + b[2]) * 0.5,
                    y: (b[1] + b[3]) * 0.5,
                    size: (b[2] - b[0]).hypot(b[3] - b[1]),
                }
            })
            .collect();
        CadGeomData {
            sha1: sha1.to_string(),
            name: name.to_string(),
            ext: ext.to_string(),
            unit_scale: self.unit_scale,
            unit_label: self.unit_label,
            layers,
            spaces,
            extents,
            entities: self.entities,
            lod_items,
            block_instance_count: self.block_instance_count,
            block_defs_used: self.block_defs_used.len() as u32,
            block_defs: self.block_defs,
            block_instances: self.block_instances,
            images: self.images,
        }
    }
}

fn groups_from_tokens(tokens: &[(i32, String)]) -> Vec<RawEntity> {
    let mut out = Vec::new();
    let mut i = 0usize;
    while i < tokens.len() {
        if tokens[i].0 == 0 {
            let kind = tokens[i].1.trim().to_ascii_uppercase();
            let start = i + 1;
            let mut j = start;
            while j < tokens.len() && tokens[j].0 != 0 {
                j += 1;
            }
            if !kind.is_empty() {
                out.push(RawEntity {
                    kind,
                    pairs: tokens[start..j].to_vec(),
                });
            }
            i = j;
        } else {
            i += 1;
        }
    }
    out
}

/// Parses DXF bytes into the `f64` geometry model.
pub fn parse_dxf_bytes(
    bytes: &[u8],
    name: &str,
    ext: &str,
    sha1: &str,
) -> Result<CadGeomData, CadError> {
    parse_dxf_bytes_with_source(bytes, name, ext, sha1, None)
}

/// Parses DXF bytes with an optional source directory used read-only to resolve
/// relative external `IMAGE` / `IMAGEDEF` raster references.
pub fn parse_dxf_bytes_with_source(
    bytes: &[u8],
    name: &str,
    ext: &str,
    sha1: &str,
    source_dir: Option<&Path>,
) -> Result<CadGeomData, CadError> {
    parse_dxf_bytes_with_cap(bytes, name, ext, sha1, MAX_ENTITIES, source_dir)
}

fn parse_dxf_bytes_with_cap(
    bytes: &[u8],
    name: &str,
    ext: &str,
    sha1: &str,
    max_entities: usize,
    source_dir: Option<&Path>,
) -> Result<CadGeomData, CadError> {
    if bytes.is_empty() {
        return Err(CadError::InvalidInput("empty DXF input".into()));
    }
    let text = decode_dxf_text(bytes).map_err(CadError::Unsupported)?;
    let tokens = tokenize(&text);
    if tokens.is_empty() {
        return Err(CadError::InvalidInput("DXF contains no group codes".into()));
    }
    let mut parser = Parser::with_cap(max_entities);
    parser.source_dir = source_dir.map(|p| p.to_path_buf());

    // Collect section ranges first (HEADER / TABLES / OBJECTS before blocks + entities).
    let mut header_range: Option<(usize, usize)> = None;
    let mut tables_range: Option<(usize, usize)> = None;
    let mut blocks_range: Option<(usize, usize)> = None;
    let mut entities_range: Option<(usize, usize)> = None;
    let mut objects_range: Option<(usize, usize)> = None;
    let mut i = 0usize;
    while i < tokens.len() {
        if tokens[i].0 == 0
            && tokens[i].1.eq_ignore_ascii_case("SECTION")
            && i + 1 < tokens.len()
            && tokens[i + 1].0 == 2
        {
            let sec = tokens[i + 1].1.trim().to_ascii_uppercase();
            let start = i + 2;
            let mut j = start;
            while j < tokens.len()
                && !(tokens[j].0 == 0 && tokens[j].1.eq_ignore_ascii_case("ENDSEC"))
            {
                j += 1;
            }
            match sec.as_str() {
                "HEADER" => header_range = Some((start, j)),
                "TABLES" => tables_range = Some((start, j)),
                "BLOCKS" => blocks_range = Some((start, j)),
                "ENTITIES" => entities_range = Some((start, j)),
                "OBJECTS" => objects_range = Some((start, j)),
                _ => {}
            }
            i = if j < tokens.len() { j + 1 } else { j };
            continue;
        }
        if tokens[i].0 == 0 && tokens[i].1.eq_ignore_ascii_case("EOF") {
            break;
        }
        i += 1;
    }

    if let Some((a, b)) = header_range {
        parser.apply_insunits(&tokens[a..b]);
    }
    if let Some((a, b)) = tables_range {
        parser.parse_tables(&tokens[a..b]);
    }
    if let Some((a, b)) = objects_range {
        parser.parse_objects(&tokens[a..b]);
    }
    if let Some((a, b)) = blocks_range {
        parser.parse_blocks(&tokens[a..b]);
    }
    if let Some((a, b)) = entities_range {
        let raw = groups_from_tokens(&tokens[a..b]);
        parser.process_entities(&raw, 0, None, &Affine::identity(), 0);
    }
    Ok(parser.finish(sha1, name, ext))
}

/// Convenience wrapper for already-decoded DXF text.
pub fn parse_dxf_str(
    text: &str,
    name: &str,
    ext: &str,
    sha1: &str,
) -> Result<CadGeomData, CadError> {
    parse_dxf_bytes(text.as_bytes(), name, ext, sha1)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::cad::geometry::midpoint;

    #[test]
    fn parses_lines_lwpolylines_with_bulge_and_extrusion() {
        let src = r#"0
SECTION
2
HEADER
9
$INSUNITS
70
4
0
ENDSEC
0
SECTION
2
TABLES
0
TABLE
2
LAYER
0
LAYER
5
10
2
A-WALL
70
0
62
3
0
LAYER
5
11
2
Defpoints
70
0
62
7
0
ENDTAB
0
ENDSEC
0
SECTION
2
ENTITIES
0
LINE
8
A-WALL
10
0.0
20
0.0
11
10.0
21
5.0
0
LWPOLYLINE
8
A-WALL
90
2
70
0
10
0
20
0
42
0.4142135623730951
10
5
20
5
0
LWPOLYLINE
8
A-WALL
90
3
70
1
10
0
20
0
10
4
20
0
10
4
20
3
0
CIRCLE
8
A-WALL
10
1
20
2
40
3
210
0
220
0
230
-1
0
ARC
8
A-WALL
10
2
20
3
40
4
50
0
51
90
0
ENDSEC
0
EOF
"#;
        let g = parse_dxf_str(src, "plan.dxf", "dxf", "sha-lwp").unwrap();
        assert_eq!(g.unit_scale, 0.001);
        assert_eq!(g.unit_label, "mm");
        let wall = g.layers.iter().find(|l| l.name == "A-WALL").unwrap();
        assert!(wall.visible);
        assert_eq!(wall.color, aci_to_rgb(3));
        let def = g.layers.iter().find(|l| l.name == "Defpoints").unwrap();
        assert!(!def.visible);
        // LINE + LWPOLYLINE(bulge) + LWPOLYLINE(closed) + CIRCLE + ARC
        assert_eq!(g.entities.len(), 5);
        let line = &g.entities[0];
        assert_eq!(line.color, aci_to_rgb(3));
        match &line.kind {
            GeomKind::Polyline { pts, closed, .. } => {
                assert!(!*closed);
                assert_eq!(pts.len(), 2);
                assert_eq!(pts[1], [10.0, 5.0]);
            }
            _ => panic!("expected line polyline"),
        }
        // Bulge arc: starts (0,0), ends (5,5), passes through the CCW quarter arc.
        match &g.entities[1].kind {
            GeomKind::Polyline { pts, closed, .. } => {
                assert!(!*closed);
                assert!(pts.len() > 4);
                let last = *pts.last().unwrap();
                assert!((last[0] - 5.0).abs() < 1e-6 && (last[1] - 5.0).abs() < 1e-6);
                // Positive bulge = CCW: midpoint lies above-left of chord (0,0)-(5,5) sag direction.
                let midp = pts[pts.len() / 2];
                let chord_mid = midpoint([0.0, 0.0], [5.0, 5.0]);
                assert!(midp[1] > chord_mid[1] || midp[0] < chord_mid[0] || (midp[0] - 0.0).hypot(midp[1]) < 7.0);
            }
            _ => panic!("expected bulge polyline"),
        }
        match &g.entities[2].kind {
            GeomKind::Polyline { pts, closed, .. } => {
                assert!(*closed);
                // Closed polylines repeat the first vertex at the end (closing
                // segment + bulge arcs stay explicit in the point list).
                assert_eq!(pts.len(), 4);
                assert_eq!(pts[0], pts[3]);
            }
            _ => panic!("expected closed polyline"),
        }
        // Circle under extrusion -Z: center (1,2) -> (-1,2), radius stays 3.
        match &g.entities[3].kind {
            GeomKind::Circle { cx, cy, r } => {
                assert!((*cx + 1.0).abs() < 1e-9 && (*cy - 2.0).abs() < 1e-9);
                assert!((*r - 3.0).abs() < 1e-9);
            }
            _ => panic!("expected circle"),
        }
        // Arc identity: 0..90 CCW.
        match &g.entities[4].kind {
            GeomKind::Arc { cx, cy, r, start_deg, end_deg } => {
                assert!((*cx - 2.0).abs() < 1e-9 && (*cy - 3.0).abs() < 1e-9);
                assert!((*r - 4.0).abs() < 1e-9);
                assert!((*start_deg - 0.0).abs() < 1e-9 && (*end_deg - 90.0).abs() < 1e-9);
            }
            _ => panic!("expected arc"),
        }
        // Layer entity counts.
        // Circle under extrusion -Z: center (1,2) -> (-1,2), radius stays 3,
        // so it spans x [-4, 2], y [-1, 5]. The line spans x [0, 10], y [0, 5].
        assert_eq!(wall.entity_count, 5);
        assert_eq!(g.extents.unwrap(), [-4.0, -1.0, 10.0, 5.0]);
    }

    #[test]
    fn expands_blocks_nested_inserts_and_minsert_with_layer_zero_inheritance() {
        let mut s = String::new();
        s.push_str("0\nSECTION\n2\nTABLES\n0\nLAYER\n2\nA-COLS\n70\n0\n62\n1\n0\nLAYER\n2\nB-DOOR\n70\n0\n62\n5\n0\nENDTAB\n0\nENDSEC\n");
        s.push_str("0\nSECTION\n2\nBLOCKS\n");
        // Block UNIT: line on layer 0 (inherits insert layer) + point on layer B-DOOR + ATTDEF skipped.
        s.push_str("0\nBLOCK\n2\nUNIT\n10\n0\n20\n0\n0\nLINE\n8\n0\n62\n0\n10\n0\n20\n0\n11\n2\n21\n0\n0\nPOINT\n8\nB-DOOR\n10\n1\n20\n1\n0\nATTDEF\n1\nTAG\n10\n0\n20\n0\n0\nENDBLK\n");
        // Nested block PAIR: inserts UNIT twice.
        s.push_str("0\nBLOCK\n2\nPAIR\n10\n0\n20\n0\n0\nINSERT\n2\nUNIT\n8\n0\n10\n0\n20\n0\n0\nINSERT\n2\nUNIT\n8\n0\n10\n0\n20\n10\n0\nENDBLK\n");
        // Paper space block must be excluded from instancing.
        s.push_str("0\nBLOCK\n2\n*Paper_Space\n10\n0\n20\n0\n0\nLINE\n8\n0\n10\n0\n20\n0\n11\n1\n21\n1\n0\nENDBLK\n");
        s.push_str("0\nENDSEC\n0\nSECTION\n2\nENTITIES\n");
        s.push_str("0\nINSERT\n8\nA-COLS\n62\n0\n2\nPAIR\n10\n100\n20\n200\n41\n2\n42\n2\n50\n90\n");
        s.push_str("0\nINSERT\n8\nA-COLS\n2\nUNIT\n10\n500\n20\n0\n");
        s.push_str("0\nINSERT\n8\nA-COLS\n2\n*Paper_Space\n10\n0\n20\n0\n");
        s.push_str("0\nATTRIB\n8\nA-COLS\n10\n501\n20\n1\n40\n2.5\n1\nC-1\n");
        s.push_str("0\nMINSERT\n8\nA-COLS\n2\nUNIT\n10\n1000\n20\n0\n70\n2\n71\n2\n44\n10\n45\n10\n");
        s.push_str("0\nENDSEC\n0\nEOF\n");
        let g = parse_dxf_str(&s, "blocks.dxf", "dxf", "sha-blocks").unwrap();
        // Top PAIR(1) + 2 nested UNIT(2) + top UNIT(1) + MINSERT(2x2=4) = 8 placements.
        // (*Paper_Space inserts and top-level ATTRIB text do not count as block placements.)
        assert_eq!(g.block_instance_count, 8);
        assert_eq!(g.block_defs_used, 2); // UNIT + PAIR (paper space excluded)
        // PAIR: 2 inserts x UNIT(2 geom entities line+point) = 4; top UNIT = 2; ATTRIB text = 1; MINSERT 4 x 2 = 8 -> total 15.
        assert_eq!(g.entities.len(), 15);
        let line = g
            .entities
            .iter()
            .find(|e| matches!(&e.kind, GeomKind::Polyline { .. }))
            .unwrap();
        // First UNIT line inherited A-COLS layer (layer 0 inside block) and A-COLS color (ACI 1 red)
        // because the insert color 62=0 (ByBlock) resolves to layer color at top level.
        assert_eq!(g.layers[line.layer as usize].name, "A-COLS");
        assert_eq!(line.color, aci_to_rgb(1));
        // Point inside block on B-DOOR keeps its own layer and ByLayer blue color.
        let pt = g
            .entities
            .iter()
            .find(|e| matches!(e.kind, GeomKind::Point { .. }))
            .unwrap();
        assert_eq!(g.layers[pt.layer as usize].name, "B-DOOR");
        assert_eq!(pt.color, aci_to_rgb(5));
        // First nested UNIT was inserted at (0,0) in PAIR at (100,200) scale 2 rotate 90:
        // local line (2,0) -> scaled (4,0) -> rotated 90 => (0,4) -> translated (100,204).
        let first_line_pts = match &line.kind {
            GeomKind::Polyline { pts, .. } => pts.clone(),
            _ => unreachable!(),
        };
        assert!((first_line_pts[0][0] - 100.0).abs() < 1e-9 && (first_line_pts[0][1] - 200.0).abs() < 1e-9);
        assert!((first_line_pts[1][0] - 100.0).abs() < 1e-9 && (first_line_pts[1][1] - 204.0).abs() < 1e-9);
        // ATTRIB text survives as standalone text.
        let text = g
            .entities
            .iter()
            .find_map(|e| match &e.kind {
                GeomKind::Text { text, .. } => Some(text.clone()),
                _ => None,
            })
            .unwrap();
        assert_eq!(text, "C-1");
    }

    #[test]
    fn parses_mtext_hatch_solid_spline_ellipse_leader_dimension_and_wipeout() {
        let src = r#"0
SECTION
2
BLOCKS
0
BLOCK
2
*D1
10
0
20
0
0
LINE
8
0
10
0
20
0
11
0
21
-3
0
ENDBLK
0
ENDSEC
0
SECTION
2
ENTITIES
0
MTEXT
8
A-ANNO
10
10
20
20
40
2.5
1
{\fArial|b0;Room \P\H1.5x;101}
0
SOLID
8
A-ANNO
10
0
20
0
11
2
21
0
12
2
22
2
13
0
23
2
0
3DFACE
10
0
20
0
11
1
21
0
12
1
22
1
13
0
23
1
0
ELLIPSE
10
5
20
5
11
4
21
0
40
0.5
41
0
42
6.283185307179586
0
SPLINE
70
0
71
3
72
8
73
4
40
0
40
0
40
0
40
0
40
1
40
1
40
1
40
1
10
0
20
0
10
1
20
2
10
2
20
2
10
3
20
0
0
HATCH
8
A-ANNO
2
SOLID
70
1
91
1
92
3
72
0
73
1
93
4
10
0
20
0
10
4
20
0
10
4
20
3
10
0
20
3
0
LEADER
8
A-ANNO
76
3
10
0
20
0
10
1
20
1
10
2
20
1
0
WIPEOUT
8
A-ANNO
10
0
20
0
11
2
21
0
12
0
22
2
0
DIMENSION
8
A-ANNO
2
*D1
10
0
20
0
11
1
21
3
42
5.5
1
<>
0
ENDSEC
0
EOF
"#;
        let g = parse_dxf_str(src, "anno.dxf", "dxf", "sha-anno").unwrap();
        let texts: Vec<String> = g
            .entities
            .iter()
            .filter_map(|e| match &e.kind {
                GeomKind::Text { text, .. } => Some(text.clone()),
                _ => None,
            })
            .collect();
        assert!(texts.iter().any(|t| t == "Room\n101"), "texts={texts:?}");
        let filled = g
            .entities
            .iter()
            .filter(|e| matches!(&e.kind, GeomKind::Polyline { filled: true, .. }))
            .count();
        // SOLID + HATCH loop are filled; 3DFACE is outlined only.
        assert_eq!(filled, 2);
        assert!(g.entities.iter().any(|e| matches!(&e.kind, GeomKind::Polyline { pts, .. } if pts.len() > 8)));
        // Dimension expanded its anonymous block (*D1 line) without a fake text.
        assert!(g.block_defs_used >= 1);
        assert!(g.block_instance_count >= 1);
    }

    #[test]
    fn paper_space_entities_and_viewports_with_frozen_layers() {
        let src = r#"0
SECTION
2
TABLES
0
LAYER
5
A1
2
A-WALL
70
0
62
7
0
LAYER
5
A2
2
A-FURN
70
1
62
3
0
ENDTAB
0
ENDSEC
0
SECTION
2
ENTITIES
0
LINE
8
A-WALL
10
0
20
0
11
100
21
100
67
1
410
Layout1
0
VIEWPORT
8
0
69
2
10
5
20
5
40
10
41
8
12
50
22
50
45
40
90
0
331
A1
331
A2
67
1
410
Layout1
0
ENDSEC
0
EOF
"#;
        let g = parse_dxf_str(src, "sheet.dxf", "dxf", "sha-paper").unwrap();
        assert_eq!(g.spaces.len(), 2);
        assert_eq!(g.spaces[0].name, "Model");
        assert!(g.spaces[0].extents.is_none());
        let layout = &g.spaces[1];
        assert_eq!(layout.name, "Layout1");
        assert!(layout.paper);
        assert_eq!(layout.entity_count, 1);
        assert_eq!(layout.viewports.len(), 1);
        let vp = &layout.viewports[0];
        assert_eq!(vp.id, 2);
        assert_eq!(vp.paper_bbox, [0.0, 1.0, 10.0, 9.0]);
        // aspect = 10/8 = 1.25, view height 40 => model width 50.
        assert_eq!(vp.model_bbox, [25.0, 30.0, 75.0, 70.0]);
        assert_eq!(vp.frozen_layers, vec!["A-WALL".to_string(), "A-FURN".to_string()]);
        assert!(layout.extents.is_some());
    }

    #[test]
    fn utm_dominant_extents_ignore_origin_outliers() {
        let mut s = String::from("0\nSECTION\n2\nENTITIES\n");
        for i in 0..12 {
            let x = 500_000.0 + i as f64 * 10.0;
            let y = 3_100_000.0 + i as f64 * 5.0;
            s.push_str(&format!("0\nLINE\n8\n0\n10\n{x}\n20\n{y}\n11\n{}\n21\n{}\n", x + 5.0, y + 5.0));
        }
        // Stray entities at the coordinate origin.
        s.push_str("0\nPOINT\n8\n0\n10\n0\n20\n0\n0\nPOINT\n8\n0\n10\n0.5\n20\n0.5\n");
        s.push_str("0\nENDSEC\n0\nEOF\n");
        let g = parse_dxf_str(&s, "utm.dxf", "dxf", "sha-utm").unwrap();
        let ext = g.extents.unwrap();
        assert!(ext[0] > 499_000.0, "origin outliers leaked: {ext:?}");
        assert!(ext[1] > 3_000_000.0);
        assert!((ext[0] - 500_000.0).abs() < 1e-6);
        assert!((ext[2] - 500_115.0).abs() < 1e-6);
        assert_eq!(g.spaces[0].extents.unwrap()[0], ext[0]);
        assert_eq!(g.lod_items.len(), g.entities.len());
    }

    #[test]
    fn entity_cap_stops_runaway_insert_expansion() {
        const {
            assert!(MAX_ENTITIES >= 2_500_000, "cap must accommodate massive masterplans");
        }
        let mut s = String::from("0\nSECTION\n2\nBLOCKS\n0\nBLOCK\n2\nDOT\n10\n0\n20\n0\n");
        for i in 0..40 {
            s.push_str(&format!("0\nPOINT\n8\n0\n10\n{i}\n20\n0\n"));
        }
        s.push_str("0\nENDBLK\n0\nENDSEC\n0\nSECTION\n2\nENTITIES\n");
        // Single 50x50 MINSERT of a 40-point block = 100,000 > custom test cap 10,000.
        s.push_str("0\nMINSERT\n8\n0\n2\nDOT\n10\n0\n20\n0\n70\n50\n71\n50\n44\n50\n45\n50\n");
        s.push_str("0\nENDSEC\n0\nEOF\n");
        let started = std::time::Instant::now();
        let g = parse_dxf_bytes_with_cap(s.as_bytes(), "huge.dxf", "dxf", "sha-cap", 10_000, None)
            .unwrap();
        assert_eq!(g.entities.len(), 10_000);
        assert!(started.elapsed().as_secs() < 5);
    }

    #[test]
    fn invisible_attrib_skipped_and_multileader_and_pattern_hatch_parsed() {
        let dxf = concat!(
            "0\nSECTION\n2\nENTITIES\n",
            // Invisible ATTRIB (70 = 1) should be skipped
            "0\nATTRIB\n8\n0\n10\n1\n20\n2\n40\n2.5\n1\nHIDDEN_CODE\n70\n1\n",
            // Visible ATTRIB (70 = 0) should be kept
            "0\nATTRIB\n8\n0\n10\n3\n20\n4\n40\n2.5\n1\nVISIBLE_TAG\n70\n0\n",
            // AutoCAD MULTILEADER
            "0\nMULTILEADER\n8\n0\n10\n0\n20\n0\n10\n10\n20\n10\n41\n2.0\n304\nPLANT_A\n",
            // Pattern HATCH (70 = 0 -> filled = false)
            "0\nHATCH\n8\n0\n70\n0\n91\n1\n92\n2\n72\n0\n73\n1\n93\n3\n",
            "10\n0\n20\n0\n10\n10\n20\n0\n10\n10\n20\n10\n",
            "0\nENDSEC\n0\nEOF\n"
        );
        let g = parse_dxf_str(dxf, "fidelity.dxf", "dxf", "sha-fid").unwrap();
        let texts: Vec<&str> = g
            .entities
            .iter()
            .filter_map(|e| match &e.kind {
                GeomKind::Text { text, .. } => Some(text.as_str()),
                _ => None,
            })
            .collect();
        assert!(!texts.contains(&"HIDDEN_CODE"), "invisible ATTRIB must be skipped");
        assert!(texts.contains(&"VISIBLE_TAG"), "visible ATTRIB must be rendered");
        assert!(texts.contains(&"PLANT_A"), "MULTILEADER text must be rendered");
        let pattern_hatches: Vec<bool> = g
            .entities
            .iter()
            .filter_map(|e| match &e.kind {
                GeomKind::Polyline { closed: true, filled, .. } => Some(*filled),
                _ => None,
            })
            .collect();
        assert_eq!(pattern_hatches, vec![false], "pattern HATCH (70=0) must not solid-fill");
    }

    #[test]
    fn parses_twenty_five_paper_space_layouts_in_tab_order_with_viewport_projection() {
        let mut s = String::new();
        // TABLES: layers (A-ROAD visible, A-FROZEN frozen in viewport) + BLOCK_RECORD handles
        s.push_str("0\nSECTION\n2\nTABLES\n0\nTABLE\n2\nLAYER\n");
        s.push_str("0\nLAYER\n5\nL1\n2\nA-ROAD\n70\n0\n62\n3\n");
        s.push_str("0\nLAYER\n5\nL2\n2\nA-FROZEN\n70\n0\n62\n1\n");
        s.push_str("0\nENDTAB\n0\nTABLE\n2\nBLOCK_RECORD\n");
        s.push_str("0\nBLOCK_RECORD\n5\nB0\n2\n*Model_Space\n340\nLO0\n");
        // 25 Paper Space layouts: *Paper_Space (SH-01) + *Paper_Space0..*Paper_Space23 (SH-02..SH-25)
        for idx in 0..25usize {
            let bname = if idx == 0 {
                "*Paper_Space".to_string()
            } else {
                format!("*Paper_Space{}", idx - 1)
            };
            s.push_str(&format!(
                "0\nBLOCK_RECORD\n5\nBP{idx}\n2\n{bname}\n340\nLP{idx}\n"
            ));
        }
        s.push_str("0\nENDTAB\n0\nENDSEC\n");

        // BLOCKS: *Paper_Space0..*Paper_Space23 (24 additional layouts stored in BLOCKS)
        s.push_str("0\nSECTION\n2\nBLOCKS\n");
        for idx in 1..25usize {
            let bname = format!("*Paper_Space{}", idx - 1);
            s.push_str(&format!("0\nBLOCK\n2\n{bname}\n10\n0\n20\n0\n"));
            // Paper-space title block border (0..420 x 0..297 A3)
            s.push_str("0\nLINE\n8\n0\n10\n0\n20\n0\n11\n420\n21\n0\n");
            s.push_str(&format!(
                "0\nTEXT\n8\n0\n10\n300\n20\n20\n40\n5\n1\nSHEET-{:02}\n",
                idx + 1
            ));
            // Viewport id=1 (overall paper frame — must NOT project model)
            s.push_str("0\nVIEWPORT\n8\n0\n69\n1\n10\n210\n20\n148.5\n40\n420\n41\n297\n12\n210\n22\n148.5\n45\n297\n90\n0\n");
            // Viewport id=2 (active model viewport mapped into [20..220, 40..240] showing Model [0..100, 0..100])
            s.push_str("0\nVIEWPORT\n8\n0\n69\n2\n10\n120\n20\n140\n40\n200\n41\n200\n12\n50\n22\n50\n45\n100\n90\n0\n331\nL2\n");
            s.push_str("0\nENDBLK\n");
        }
        s.push_str("0\nENDSEC\n");

        // ENTITIES: Model Space line crossing the viewport border + frozen layer line + active Paper Space SH-01
        s.push_str("0\nSECTION\n2\nENTITIES\n");
        // Visible Model line from (-50, 50) to (150, 50) -> clipped to [20..220] in paper viewport!
        s.push_str("0\nLINE\n8\nA-ROAD\n10\n-50\n20\n50\n11\n150\n21\n50\n");
        // Frozen Model line on A-FROZEN -> must NOT be projected into viewports that freeze L2!
        s.push_str("0\nLINE\n8\nA-FROZEN\n10\n10\n20\n10\n11\n90\n21\n90\n");
        // Active Paper Space layout SH-01 in ENTITIES (67=1, 410=SH-01)
        s.push_str("0\nLINE\n8\n0\n10\n0\n20\n0\n11\n420\n21\n0\n67\n1\n410\nSH-01\n");
        s.push_str("0\nVIEWPORT\n8\n0\n69\n1\n10\n210\n20\n148.5\n40\n420\n41\n297\n12\n210\n22\n148.5\n45\n297\n90\n0\n67\n1\n410\nSH-01\n");
        s.push_str("0\nVIEWPORT\n8\n0\n69\n2\n10\n120\n20\n140\n40\n200\n41\n200\n12\n50\n22\n50\n45\n100\n90\n0\n331\nL2\n67\n1\n410\nSH-01\n");
        s.push_str("0\nENDSEC\n");

        // OBJECTS: LAYOUT objects emitted in REVERSE order with explicit AcDbPlotSettings + AcDbLayout tab_order
        s.push_str("0\nSECTION\n2\nOBJECTS\n");
        s.push_str("0\nLAYOUT\n5\nLO0\n100\nAcDbPlotSettings\n1\n\n100\nAcDbLayout\n1\nModel\n71\n0\n330\nB0\n");
        for idx in (0..25usize).rev() {
            let name = format!("SH-{:02}", idx + 1);
            let tab = idx + 1;
            s.push_str(&format!(
                "0\nLAYOUT\n5\nLP{idx}\n100\nAcDbPlotSettings\n1\n\n100\nAcDbLayout\n1\n{name}\n71\n{tab}\n330\nBP{idx}\n"
            ));
        }
        s.push_str("0\nENDSEC\n0\nEOF\n");

        let g = parse_dxf_str(&s, "shop_25_sheets.dxf", "dxf", "sha-25").unwrap();
        assert_eq!(g.spaces.len(), 26, "expected Model + 25 Paper Space layouts");
        assert_eq!(g.spaces[0].name, "Model");
        assert!(!g.spaces[0].paper);
        assert_eq!(g.spaces[0].entity_count, 2);

        let frozen_layer_idx = g
            .layers
            .iter()
            .position(|l| l.name == "A-FROZEN")
            .unwrap() as u32;
        let road_layer_idx = g
            .layers
            .iter()
            .position(|l| l.name == "A-ROAD")
            .unwrap() as u32;

        for idx in 0..25usize {
            let sp = &g.spaces[idx + 1];
            assert!(sp.paper, "space {} should be Paper Space", sp.name);
            assert_eq!(
                sp.name,
                format!("SH-{:02}", idx + 1),
                "layouts must be ordered strictly by AutoCAD tab_order"
            );
            assert_eq!(sp.viewports.len(), 2);
            assert!(sp.entity_count >= 2, "layout {} missing title block or projected geometry", sp.name);
            assert!(sp.extents.is_some(), "layout {} must have valid extents", sp.name);

            let sp_entities: Vec<&CadEntity> = g
                .entities
                .iter()
                .filter(|e| e.space == (idx + 1) as u32)
                .collect();
            assert!(
                !sp_entities.iter().any(|e| e.layer == frozen_layer_idx),
                "frozen layer must not be projected into {}",
                sp.name
            );
            let proj_road = sp_entities
                .iter()
                .find(|e| e.layer == road_layer_idx)
                .expect("visible Model road line must be projected into viewport");
            // Clipped strictly to viewport paper_bbox [20..220, 40..240]
            assert!((proj_road.bbox[0] - 20.0).abs() < 1e-6);
            assert!((proj_road.bbox[2] - 220.0).abs() < 1e-6);
            assert!((proj_road.bbox[1] - 140.0).abs() < 1e-6);
        }
    }

    #[test]
    fn projects_inactive_layout_viewports_with_id_zero_and_twist() {
        let mut s = String::new();
        s.push_str("0\nSECTION\n2\nTABLES\n0\nTABLE\n2\nLAYER\n");
        s.push_str("0\nLAYER\n5\nL1\n2\nA-ROAD\n70\n0\n62\n3\n");
        s.push_str("0\nENDTAB\n0\nTABLE\n2\nBLOCK_RECORD\n");
        s.push_str("0\nBLOCK_RECORD\n5\nB0\n2\n*Model_Space\n340\nLO0\n");
        s.push_str("0\nBLOCK_RECORD\n5\nBP0\n2\n*Paper_Space0\n340\nLP0\n");
        s.push_str("0\nENDTAB\n0\nENDSEC\n");

        // Inactive layout with BOTH sheet frame and model viewport carrying group 69 = 0!
        s.push_str("0\nSECTION\n2\nBLOCKS\n");
        s.push_str("0\nBLOCK\n2\n*Paper_Space0\n10\n0\n20\n0\n");
        // Paper sheet frame viewport (69=0, view_center == paper_center, target == 0, vh == h)
        s.push_str("0\nVIEWPORT\n8\n0\n69\n0\n10\n210\n20\n148.5\n40\n420\n41\n297\n12\n210\n22\n148.5\n17\n0\n27\n0\n45\n297\n51\n0\n90\n0\n");
        // Active model viewport with 69=0 and twist=90 deg showing Model around (635000, 3438000)
        s.push_str("0\nVIEWPORT\n8\n0\n69\n0\n10\n200\n20\n150\n40\n100\n41\n100\n12\n0\n22\n0\n17\n635000\n27\n3438000\n45\n100\n51\n90\n90\n0\n");
        s.push_str("0\nENDBLK\n0\nENDSEC\n");

        s.push_str("0\nSECTION\n2\nENTITIES\n");
        s.push_str("0\nLINE\n8\nA-ROAD\n10\n634990\n20\n3438000\n11\n635010\n21\n3438000\n");
        s.push_str("0\nENDSEC\n");

        s.push_str("0\nSECTION\n2\nOBJECTS\n");
        s.push_str("0\nLAYOUT\n5\nLO0\n100\nAcDbLayout\n1\nModel\n71\n0\n330\nB0\n");
        s.push_str("0\nLAYOUT\n5\nLP0\n100\nAcDbLayout\n1\nLayout 02\n71\n1\n330\nBP0\n");
        s.push_str("0\nENDSEC\n0\nEOF\n");

        let g = parse_dxf_str(&s, "inactive_vp_zero.dxf", "dxf", "sha-vp0").unwrap();
        let sp_idx = g.spaces.iter().position(|sp| sp.name == "Layout 02").unwrap();
        let sp = &g.spaces[sp_idx];
        assert!(sp.viewports[0].is_paper_sheet);
        assert!(!sp.viewports[1].is_paper_sheet);
        let road_layer_idx = g.layers.iter().position(|l| l.name == "A-ROAD").unwrap() as u32;
        let proj = g
            .entities
            .iter()
            .find(|e| e.space == sp_idx as u32 && e.layer == road_layer_idx)
            .expect("69=0 viewport must project Model geometry into Layout 02");
        // Under 90° twist, horizontal line (-10,0)->(+10,0) rotates to vertical (200,140)->(200,160).
        match &proj.kind {
            GeomKind::Polyline { pts, .. } => {
                assert!((pts[0][0] - 200.0).abs() < 1e-6);
                assert!((pts[0][1] - 140.0).abs() < 1e-6);
                assert!((pts[1][0] - 200.0).abs() < 1e-6);
                assert!((pts[1][1] - 160.0).abs() < 1e-6);
            }
            other => panic!("expected polyline, got {other:?}"),
        }
    }

    #[test]
    fn mtext_embedded_object_101_does_not_tilt_horizontal_text() {
        // Real AutoCAD 2018+ MTEXT with `101 Embedded Object` that repeats `11/21`
        // as the insertion point (953.95, 385.34) — must stay at 0° rotation, NOT atan2(385, 954) ≈ 22°!
        let dxf = "\
0\nSECTION\n2\nENTITIES\n\
0\nMTEXT\n100\nAcDbEntity\n8\n0\n100\nAcDbMText\n\
10\n953.954\n20\n385.341\n40\n5.5\n41\n101.9\n71\n1\n72\n5\n\
1\n{\\fArial|b0|i0|c0|p34;Project Management Consultant:}\n73\n1\n\
101\nEmbedded Object\n70\n1\n10\n1.0\n20\n0.0\n11\n953.954\n21\n385.341\n40\n101.9\n71\n2\n\
0\nENDSEC\n0\nEOF\n";
        let g = parse_dxf_str(dxf, "mtext_101.dxf", "dxf", "sha-m101").unwrap();
        assert_eq!(g.entities.len(), 1);
        match &g.entities[0].kind {
            GeomKind::Text {
                x,
                y,
                height,
                rotation_deg,
                text,
                h_align,
                v_align,
            } => {
                assert_eq!(text, "Project Management Consultant:");
                assert!((*x - 953.954).abs() < 1e-6);
                assert!((*y - 385.341).abs() < 1e-6);
                assert!((*height - 5.5).abs() < 1e-6);
                assert!(rotation_deg.abs() < 1e-6, "expected 0 deg, got {rotation_deg}");
                assert_eq!(*h_align, 0, "attachment 1 = Top-Left => h_align=0");
                assert_eq!(*v_align, 3, "attachment 1 = Top-Left => v_align=3");
            }
            other => panic!("expected Text, got {other:?}"),
        }
    }

    #[test]
    fn attrib_uses_group_72_and_74_alignment_and_center_point() {
        let dxf = "\
0\nSECTION\n2\nENTITIES\n\
0\nATTRIB\n8\nL-IRR-VALVE\n10\n100.0\n20\n200.0\n40\n1.0\n1\n1.5\"\n\
50\n330.0\n51\n330.0\n72\n1\n11\n102.0\n21\n199.5\n2\nVALVESIZE\n70\n0\n74\n2\n\
0\nENDSEC\n0\nEOF\n";
        let g = parse_dxf_str(dxf, "attrib_align.dxf", "dxf", "sha-att").unwrap();
        assert_eq!(g.entities.len(), 1);
        match &g.entities[0].kind {
            GeomKind::Text {
                x,
                y,
                rotation_deg,
                text,
                h_align,
                v_align,
                ..
            } => {
                assert_eq!(text, "1.5\"");
                assert!((*x - 102.0).abs() < 1e-6);
                assert!((*y - 199.5).abs() < 1e-6);
                assert!((rotation_deg.rem_euclid(360.0) - 330.0).abs() < 1e-6);
                assert_eq!(*h_align, 1, "72=1 => Center");
                assert_eq!(*v_align, 2, "74=2 => Middle");
            }
            other => panic!("expected Text, got {other:?}"),
        }
    }

    #[test]
    fn acad_table_ignores_acdbtable_group_41_margin_as_scale() {
        // Real AutoCAD ACAD_TABLE has `100 AcDbBlockReference` (without 41/42) followed by
        // `100 AcDbTable` with `41 = 11.81` (vertical cell margin!). That 11.81 must NOT
        // stretch the *T1 block 11.81x horizontally!
        let dxf = "\
0\nSECTION\n2\nBLOCKS\n\
0\nBLOCK\n2\n*T1\n10\n0.0\n20\n0.0\n\
0\nMTEXT\n8\nIRR-Legend\n10\n60.0\n20\n-200.0\n40\n35.0\n71\n5\n1\nNo\n\
0\nMTEXT\n8\nIRR-Legend\n10\n1190.0\n20\n-200.0\n40\n35.0\n71\n5\n1\nDescription\n\
0\nENDBLK\n0\nENDSEC\n\
0\nSECTION\n2\nENTITIES\n\
0\nACAD_TABLE\n100\nAcDbEntity\n8\nIRR-Legend\n\
100\nAcDbBlockReference\n2\n*T1\n10\n1000.0\n20\n2000.0\n\
100\nAcDbTable\n11\n1.0\n21\n0.0\n91\n2\n92\n2\n40\n11.81\n41\n11.81\n\
0\nENDSEC\n0\nEOF\n";
        let g = parse_dxf_str(dxf, "table_scale.dxf", "dxf", "sha-tbl").unwrap();
        assert_eq!(g.entities.len(), 2);
        let desc = g
            .entities
            .iter()
            .find_map(|e| match &e.kind {
                GeomKind::Text {
                    x,
                    y,
                    text,
                    h_align,
                    v_align,
                    ..
                } if text == "Description" => Some((*x, *y, *h_align, *v_align)),
                _ => None,
            })
            .expect("Description cell must exist");
        // Unstretched: 1000 + 1190 = 2190 (NOT 1000 + 1190 * 11.81 = 15053.9!).
        assert!((desc.0 - 2190.0).abs() < 1e-6, "table was stretched: x={}", desc.0);
        assert!((desc.1 - 1800.0).abs() < 1e-6, "y={}", desc.1);
        assert_eq!(desc.2, 1, "MTEXT 71=5 => Center");
        assert_eq!(desc.3, 2, "MTEXT 71=5 => Middle");
    }

    #[test]
    fn mirrored_block_keeps_text_readable_and_flips_alignment() {
        let dxf = "\
0\nSECTION\n2\nBLOCKS\n\
0\nBLOCK\n2\nTAG\n10\n0\n20\n0\n\
0\nTEXT\n8\n0\n10\n5\n20\n0\n40\n2.0\n1\nLABEL\n\
0\nENDBLK\n0\nENDSEC\n\
0\nSECTION\n2\nENTITIES\n\
0\nINSERT\n8\n0\n2\nTAG\n10\n0\n20\n0\n41\n-1.0\n42\n1.0\n\
0\nENDSEC\n0\nEOF\n";
        let g = parse_dxf_str(dxf, "mirrored_text.dxf", "dxf", "sha-mir").unwrap();
        assert_eq!(g.entities.len(), 1);
        match &g.entities[0].kind {
            GeomKind::Text {
                x,
                rotation_deg,
                h_align,
                ..
            } => {
                assert!((*x - (-5.0)).abs() < 1e-6);
                assert!(rotation_deg.abs() < 1e-6, "mirrored text should stay upright, got {rotation_deg}");
                assert_eq!(*h_align, 2, "Left-aligned text mirrored in X becomes Right-aligned");
            }
            other => panic!("expected Text, got {other:?}"),
        }
    }

    #[test]
    fn parses_imagedef_image_and_ole2frame_embedded_png() {
        // Generate a tiny valid 8x8 RGBA PNG in memory.
        let mut pix = tiny_skia::Pixmap::new(8, 8).unwrap();
        pix.fill(tiny_skia::Color::from_rgba8(16, 185, 129, 255));
        let png = pix.encode_png().unwrap();
        let hex_png: String = png.iter().map(|b| format!("{b:02X}")).collect();

        // Write PNG to a temp dir to test read-only relative IMAGEDEF resolution.
        let tmp = tempfile::tempdir().unwrap();
        let img_dir = tmp.path().join("Images");
        std::fs::create_dir_all(&img_dir).unwrap();
        std::fs::write(img_dir.join("company_logo.png"), &png).unwrap();

        let dxf = format!(
            "\
0\nSECTION\n2\nOBJECTS\n\
0\nIMAGEDEF\n5\nIMG1\n1\ncompany_logo.png\n\
0\nENDSEC\n\
0\nSECTION\n2\nENTITIES\n\
0\nIMAGE\n8\n0\n340\nIMG1\n10\n10.0\n20\n20.0\n11\n2.0\n21\n0.0\n12\n0.0\n22\n2.0\n13\n8.0\n23\n8.0\n\
0\nOLE2FRAME\n8\n0\n10\n100.0\n20\n200.0\n11\n140.0\n21\n180.0\n310\n0000DEADBEEF{hex_png}0000\n\
0\nENDSEC\n0\nEOF\n"
        );
        let g = parse_dxf_bytes_with_source(
            dxf.as_bytes(),
            "logos.dxf",
            "dxf",
            "sha-logos",
            Some(tmp.path()),
        )
        .unwrap();
        assert_eq!(g.images.len(), 2, "expected both IMAGE and OLE2FRAME extracted");
        // IMAGE: origin (10,20), u_vec (16,0), v_vec (0,16)
        assert!((g.images[0].origin[0] - 10.0).abs() < 1e-6);
        assert!((g.images[0].u_vec[0] - 16.0).abs() < 1e-6);
        assert!((g.images[0].v_vec[1] - 16.0).abs() < 1e-6);
        assert_eq!((g.images[0].pixel_width, g.images[0].pixel_height), (8, 8));
        // OLE2FRAME: min (100,180) to max (140,200) -> origin (100,180), u=(40,0), v=(0,20)
        assert!((g.images[1].origin[0] - 100.0).abs() < 1e-6);
        assert!((g.images[1].origin[1] - 180.0).abs() < 1e-6);
        assert!((g.images[1].u_vec[0] - 40.0).abs() < 1e-6);
        assert!((g.images[1].v_vec[1] - 20.0).abs() < 1e-6);
    }
}
