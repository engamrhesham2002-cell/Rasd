//! Atomic binary geometry cache (`.rcad`) and cache pruning for the CAD engine.

use crate::cad::model::{
    CadBlockDef, CadBlockInstance, CadEntity, CadGeomData, CadLayer, CadRasterImage, CadSpace,
    GeomKind, LodItem, ViewportInfo, BBox4,
};
use crate::config::AppPaths;
use std::io;
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

const MAGIC: &[u8; 4] = b"RCAD";
/// Cache format version (v6 adds block catalog/instances for QS + Select Similar,
/// entity `block_inst` linkage, and embedded/referenced raster images).
const VERSION: u32 = 6;

pub fn dxf_cache_dir(paths: &AppPaths) -> PathBuf {
    paths.preview_cache_dir.join("cad_dxf")
}

pub fn geom_cache_dir(paths: &AppPaths) -> PathBuf {
    paths.preview_cache_dir.join("cad_geom")
}

pub fn dxf_cache_path(paths: &AppPaths, sha1: &str) -> PathBuf {
    dxf_cache_dir(paths).join(format!("{sha1}.dxf"))
}

pub fn geom_cache_path(paths: &AppPaths, sha1: &str) -> PathBuf {
    geom_cache_dir(paths).join(format!("{sha1}.rcad"))
}

/// Writes bytes atomically via a unique `.part.<pid>.<nanos>.<seq>.tmp` file in the same dir.
pub fn write_bytes_atomic(path: &Path, bytes: &[u8]) -> io::Result<()> {
    crate::config::write_bytes_atomic(path, bytes)
}

// ---------------------------------------------------------------------------
// Binary encoding
// ---------------------------------------------------------------------------

struct W {
    buf: Vec<u8>,
}

impl W {
    fn with_capacity(cap: usize) -> Self {
        Self {
            buf: Vec::with_capacity(cap),
        }
    }
    fn u8(&mut self, v: u8) {
        self.buf.push(v);
    }
    fn u32(&mut self, v: u32) {
        self.buf.extend_from_slice(&v.to_le_bytes());
    }
    fn i32(&mut self, v: i32) {
        self.buf.extend_from_slice(&v.to_le_bytes());
    }
    fn f64(&mut self, v: f64) {
        self.buf.extend_from_slice(&v.to_le_bytes());
    }
    fn str(&mut self, s: &str) {
        self.u32(s.len() as u32);
        self.buf.extend_from_slice(s.as_bytes());
    }
    fn bbox(&mut self, b: &BBox4) {
        for v in b {
            self.f64(*v);
        }
    }
    fn opt_bbox(&mut self, b: &Option<BBox4>) {
        match b {
            Some(v) => {
                self.u8(1);
                self.bbox(v);
            }
            None => self.u8(0),
        }
    }
    fn rgb(&mut self, c: [u8; 3]) {
        self.buf.extend_from_slice(&c);
    }
}

struct R<'a> {
    buf: &'a [u8],
    pos: usize,
}

type RResult<T> = Result<T, String>;

impl<'a> R<'a> {
    fn new(buf: &'a [u8]) -> Self {
        Self { buf, pos: 0 }
    }
    fn take(&mut self, n: usize) -> RResult<&'a [u8]> {
        if self.pos + n > self.buf.len() {
            return Err("unexpected end of rcad cache".into());
        }
        let s = &self.buf[self.pos..self.pos + n];
        self.pos += n;
        Ok(s)
    }
    fn u8(&mut self) -> RResult<u8> {
        Ok(self.take(1)?[0])
    }
    fn u32(&mut self) -> RResult<u32> {
        let b = self.take(4)?;
        Ok(u32::from_le_bytes([b[0], b[1], b[2], b[3]]))
    }
    fn i32(&mut self) -> RResult<i32> {
        let b = self.take(4)?;
        Ok(i32::from_le_bytes([b[0], b[1], b[2], b[3]]))
    }
    fn f64(&mut self) -> RResult<f64> {
        let b = self.take(8)?;
        let mut arr = [0u8; 8];
        arr.copy_from_slice(b);
        Ok(f64::from_le_bytes(arr))
    }
    fn string(&mut self) -> RResult<String> {
        let len = self.u32()? as usize;
        if len > 64 * 1024 * 1024 {
            return Err("corrupt string length in rcad cache".into());
        }
        let b = self.take(len)?;
        String::from_utf8(b.to_vec()).map_err(|_| "invalid utf-8 in rcad cache".into())
    }
    fn bbox(&mut self) -> RResult<BBox4> {
        Ok([self.f64()?, self.f64()?, self.f64()?, self.f64()?])
    }
    fn opt_bbox(&mut self) -> RResult<Option<BBox4>> {
        match self.u8()? {
            1 => Ok(Some(self.bbox()?)),
            _ => Ok(None),
        }
    }
    fn rgb(&mut self) -> RResult<[u8; 3]> {
        let b = self.take(3)?;
        Ok([b[0], b[1], b[2]])
    }
}

fn encode_entity(w: &mut W, e: &CadEntity) {
    w.u32(e.space);
    w.u32(e.layer);
    w.rgb(e.color);
    w.u32(e.block_inst);
    match &e.kind {
        GeomKind::Polyline { pts, closed, filled } => {
            w.u8(0);
            w.u8(*closed as u8);
            w.u8(*filled as u8);
            w.u32(pts.len() as u32);
            for p in pts {
                w.f64(p[0]);
                w.f64(p[1]);
            }
        }
        GeomKind::Circle { cx, cy, r } => {
            w.u8(1);
            w.f64(*cx);
            w.f64(*cy);
            w.f64(*r);
        }
        GeomKind::Arc {
            cx,
            cy,
            r,
            start_deg,
            end_deg,
        } => {
            w.u8(2);
            w.f64(*cx);
            w.f64(*cy);
            w.f64(*r);
            w.f64(*start_deg);
            w.f64(*end_deg);
        }
        GeomKind::Point { x, y } => {
            w.u8(3);
            w.f64(*x);
            w.f64(*y);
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
            w.u8(4);
            w.f64(*x);
            w.f64(*y);
            w.f64(*height);
            w.f64(*rotation_deg);
            w.str(text);
            w.u8(*h_align);
            w.u8(*v_align);
        }
    }
    w.bbox(&e.bbox);
}

fn decode_entity(r: &mut R<'_>) -> RResult<CadEntity> {
    let space = r.u32()?;
    let layer = r.u32()?;
    let color = r.rgb()?;
    let block_inst = r.u32()?;
    let tag = r.u8()?;
    let kind = match tag {
        0 => {
            let closed = r.u8()? != 0;
            let filled = r.u8()? != 0;
            let n = r.u32()? as usize;
            if n > 2_000_000 {
                return Err("corrupt polyline point count".into());
            }
            let mut pts = Vec::with_capacity(n);
            for _ in 0..n {
                pts.push([r.f64()?, r.f64()?]);
            }
            GeomKind::Polyline { pts, closed, filled }
        }
        1 => GeomKind::Circle {
            cx: r.f64()?,
            cy: r.f64()?,
            r: r.f64()?,
        },
        2 => GeomKind::Arc {
            cx: r.f64()?,
            cy: r.f64()?,
            r: r.f64()?,
            start_deg: r.f64()?,
            end_deg: r.f64()?,
        },
        3 => GeomKind::Point {
            x: r.f64()?,
            y: r.f64()?,
        },
        4 => GeomKind::Text {
            x: r.f64()?,
            y: r.f64()?,
            height: r.f64()?,
            rotation_deg: r.f64()?,
            text: r.string()?,
            h_align: r.u8()?,
            v_align: r.u8()?,
        },
        other => return Err(format!("unknown entity tag {other} in rcad cache")),
    };
    let bbox = r.bbox()?;
    Ok(CadEntity {
        space,
        layer,
        color,
        kind,
        bbox,
        block_inst,
    })
}

pub fn encode_geom(g: &CadGeomData) -> Vec<u8> {
    let mut w = W::with_capacity(g.entities.len().saturating_mul(64) + 65_536);
    w.buf.extend_from_slice(MAGIC);
    w.u32(VERSION);
    w.str(&g.sha1);
    w.str(&g.name);
    w.str(&g.ext);
    w.f64(g.unit_scale);
    w.str(&g.unit_label);
    w.opt_bbox(&g.extents);
    w.u32(g.block_instance_count);
    w.u32(g.block_defs_used);

    w.u32(g.layers.len() as u32);
    for l in &g.layers {
        w.str(&l.name);
        w.rgb(l.color);
        w.u8(l.visible as u8);
        w.u8(l.frozen as u8);
        w.u8(l.off as u8);
        w.u8(l.locked as u8);
        w.u32(l.entity_count);
    }

    w.u32(g.spaces.len() as u32);
    for s in &g.spaces {
        w.str(&s.name);
        w.u8(s.paper as u8);
        w.opt_bbox(&s.extents);
        w.u32(s.entity_count);
        w.u32(s.viewports.len() as u32);
        for v in &s.viewports {
            w.i32(v.id);
            w.str(&v.layer);
            w.bbox(&v.paper_bbox);
            w.bbox(&v.model_bbox);
            w.u32(v.frozen_layers.len() as u32);
            for f in &v.frozen_layers {
                w.str(f);
            }
            w.i32(v.status);
            w.f64(v.twist_deg);
            w.f64(v.target[0]);
            w.f64(v.target[1]);
            w.f64(v.view_center[0]);
            w.f64(v.view_center[1]);
            w.u8(v.is_paper_sheet as u8);
        }
    }

    w.u32(g.entities.len() as u32);
    for e in &g.entities {
        encode_entity(&mut w, e);
    }

    w.u32(g.lod_items.len() as u32);
    for item in &g.lod_items {
        w.u32(item.entity);
        w.f64(item.x);
        w.f64(item.y);
        w.f64(item.size);
    }

    w.u32(g.block_defs.len() as u32);
    for bd in &g.block_defs {
        w.str(&bd.name);
        w.opt_bbox(&bd.local_bbox);
        w.u32(bd.entity_count);
        w.u32(bd.preview_prims.len() as u32);
        for pe in &bd.preview_prims {
            encode_entity(&mut w, pe);
        }
    }

    w.u32(g.block_instances.len() as u32);
    for bi in &g.block_instances {
        w.u32(bi.id);
        w.u32(bi.block_idx);
        w.u32(bi.space);
        w.u32(bi.layer);
        w.f64(bi.insert_pt[0]);
        w.f64(bi.insert_pt[1]);
        w.bbox(&bi.bbox);
        w.f64(bi.scale[0]);
        w.f64(bi.scale[1]);
        w.f64(bi.rotation_deg);
        w.u32(bi.attribs.len() as u32);
        for (k, v) in &bi.attribs {
            w.str(k);
            w.str(v);
        }
    }

    w.u32(g.images.len() as u32);
    for img in &g.images {
        w.u32(img.space);
        w.u32(img.layer);
        w.f64(img.origin[0]);
        w.f64(img.origin[1]);
        w.f64(img.u_vec[0]);
        w.f64(img.u_vec[1]);
        w.f64(img.v_vec[0]);
        w.f64(img.v_vec[1]);
        w.u32(img.clip_pts.len() as u32);
        for p in &img.clip_pts {
            w.f64(p[0]);
            w.f64(p[1]);
        }
        w.u32(img.png_bytes.len() as u32);
        w.buf.extend_from_slice(&img.png_bytes);
        w.u32(img.pixel_width);
        w.u32(img.pixel_height);
        w.bbox(&img.bbox);
    }
    w.buf
}

pub fn decode_geom(bytes: &[u8]) -> RResult<CadGeomData> {
    let mut r = R::new(bytes);
    if r.take(4)? != MAGIC {
        return Err("bad rcad magic".into());
    }
    let version = r.u32()?;
    if version != VERSION {
        return Err(format!("unsupported rcad version {version}"));
    }
    let sha1 = r.string()?;
    let name = r.string()?;
    let ext = r.string()?;
    let unit_scale = r.f64()?;
    let unit_label = r.string()?;
    let extents = r.opt_bbox()?;
    let block_instance_count = r.u32()?;
    let block_defs_used = r.u32()?;

    let layer_count = r.u32()? as usize;
    if layer_count > 1_000_000 {
        return Err("corrupt layer count".into());
    }
    let mut layers = Vec::with_capacity(layer_count);
    for _ in 0..layer_count {
        layers.push(CadLayer {
            name: r.string()?,
            color: r.rgb()?,
            visible: r.u8()? != 0,
            frozen: r.u8()? != 0,
            off: r.u8()? != 0,
            locked: r.u8()? != 0,
            entity_count: r.u32()?,
        });
    }

    let space_count = r.u32()? as usize;
    if space_count > 100_000 {
        return Err("corrupt space count".into());
    }
    let mut spaces = Vec::with_capacity(space_count);
    for _ in 0..space_count {
        let name = r.string()?;
        let paper = r.u8()? != 0;
        let extents = r.opt_bbox()?;
        let entity_count = r.u32()?;
        let vp_count = r.u32()? as usize;
        if vp_count > 100_000 {
            return Err("corrupt viewport count".into());
        }
        let mut viewports = Vec::with_capacity(vp_count);
        for _ in 0..vp_count {
            let id = r.i32()?;
            let layer = r.string()?;
            let paper_bbox = r.bbox()?;
            let model_bbox = r.bbox()?;
            let fcount = r.u32()? as usize;
            if fcount > 100_000 {
                return Err("corrupt frozen layer count".into());
            }
            let mut frozen_layers = Vec::with_capacity(fcount);
            for _ in 0..fcount {
                frozen_layers.push(r.string()?);
            }
            let status = r.i32()?;
            let twist_deg = r.f64()?;
            let target = [r.f64()?, r.f64()?];
            let view_center = [r.f64()?, r.f64()?];
            let is_paper_sheet = r.u8()? != 0;
            viewports.push(ViewportInfo {
                id,
                layer,
                paper_bbox,
                model_bbox,
                frozen_layers,
                status,
                twist_deg,
                target,
                view_center,
                is_paper_sheet,
            });
        }
        spaces.push(CadSpace {
            name,
            paper,
            extents,
            viewports,
            entity_count,
        });
    }

    let entity_count = r.u32()? as usize;
    if entity_count > 5_000_000 {
        return Err("corrupt entity count".into());
    }
    let mut entities = Vec::with_capacity(entity_count);
    for _ in 0..entity_count {
        entities.push(decode_entity(&mut r)?);
    }

    let lod_count = r.u32()? as usize;
    if lod_count > 5_000_000 {
        return Err("corrupt lod count".into());
    }
    let mut lod_items = Vec::with_capacity(lod_count);
    for _ in 0..lod_count {
        lod_items.push(LodItem {
            entity: r.u32()?,
            x: r.f64()?,
            y: r.f64()?,
            size: r.f64()?,
        });
    }

    let bdef_count = r.u32()? as usize;
    if bdef_count > 500_000 {
        return Err("corrupt block def count".into());
    }
    let mut block_defs = Vec::with_capacity(bdef_count);
    for _ in 0..bdef_count {
        let name = r.string()?;
        let local_bbox = r.opt_bbox()?;
        let entity_count = r.u32()?;
        let pcount = r.u32()? as usize;
        if pcount > 10_000 {
            return Err("corrupt block preview prim count".into());
        }
        let mut preview_prims = Vec::with_capacity(pcount);
        for _ in 0..pcount {
            preview_prims.push(decode_entity(&mut r)?);
        }
        block_defs.push(CadBlockDef {
            name,
            preview_prims,
            local_bbox,
            entity_count,
        });
    }

    let binst_count = r.u32()? as usize;
    if binst_count > 2_000_000 {
        return Err("corrupt block instance count".into());
    }
    let mut block_instances = Vec::with_capacity(binst_count);
    for _ in 0..binst_count {
        let id = r.u32()?;
        let block_idx = r.u32()?;
        let space = r.u32()?;
        let layer = r.u32()?;
        let insert_pt = [r.f64()?, r.f64()?];
        let bbox = r.bbox()?;
        let scale = [r.f64()?, r.f64()?];
        let rotation_deg = r.f64()?;
        let acount = r.u32()? as usize;
        if acount > 10_000 {
            return Err("corrupt attrib count".into());
        }
        let mut attribs = Vec::with_capacity(acount);
        for _ in 0..acount {
            attribs.push((r.string()?, r.string()?));
        }
        block_instances.push(CadBlockInstance {
            id,
            block_idx,
            space,
            layer,
            insert_pt,
            bbox,
            scale,
            rotation_deg,
            attribs,
        });
    }

    let img_count = r.u32()? as usize;
    if img_count > 50_000 {
        return Err("corrupt image count".into());
    }
    let mut images = Vec::with_capacity(img_count);
    for _ in 0..img_count {
        let space = r.u32()?;
        let layer = r.u32()?;
        let origin = [r.f64()?, r.f64()?];
        let u_vec = [r.f64()?, r.f64()?];
        let v_vec = [r.f64()?, r.f64()?];
        let ccount = r.u32()? as usize;
        if ccount > 100_000 {
            return Err("corrupt image clip count".into());
        }
        let mut clip_pts = Vec::with_capacity(ccount);
        for _ in 0..ccount {
            clip_pts.push([r.f64()?, r.f64()?]);
        }
        let blen = r.u32()? as usize;
        if blen > 64 * 1024 * 1024 {
            return Err("corrupt image byte len".into());
        }
        let png_bytes = r.take(blen)?.to_vec();
        let pixel_width = r.u32()?;
        let pixel_height = r.u32()?;
        let bbox = r.bbox()?;
        images.push(CadRasterImage {
            space,
            layer,
            origin,
            u_vec,
            v_vec,
            clip_pts,
            png_bytes,
            pixel_width,
            pixel_height,
            bbox,
        });
    }

    Ok(CadGeomData {
        sha1,
        name,
        ext,
        unit_scale,
        unit_label,
        layers,
        spaces,
        entities,
        extents,
        lod_items,
        block_instance_count,
        block_defs_used,
        block_defs,
        block_instances,
        images,
    })
}

pub fn write_geom_cache(paths: &AppPaths, geom: &CadGeomData) -> io::Result<PathBuf> {
    let path = geom_cache_path(paths, &geom.sha1);
    let bytes = encode_geom(geom);
    write_bytes_atomic(&path, &bytes)?;
    Ok(path)
}

pub fn read_geom_cache(paths: &AppPaths, sha1: &str) -> Option<CadGeomData> {
    let path = geom_cache_path(paths, sha1);
    let bytes = std::fs::read(path).ok()?;
    let geom = decode_geom(&bytes).ok()?;
    if geom.sha1 != sha1 {
        return None;
    }
    Some(geom)
}

// ---------------------------------------------------------------------------
// Pruning & clearing
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, serde::Serialize, Default, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct CachePruneReport {
    pub removed_files: usize,
    pub freed_bytes: u64,
    pub remaining_bytes: u64,
}

fn cache_entries(paths: &AppPaths) -> Vec<(PathBuf, u64, SystemTime)> {
    let mut out = Vec::new();
    for dir in [dxf_cache_dir(paths), geom_cache_dir(paths)] {
        let Ok(rd) = std::fs::read_dir(&dir) else {
            continue;
        };
        for entry in rd.flatten() {
            let path = entry.path();
            let name = entry.file_name().to_string_lossy().to_string();
            if name.contains(".part.") || !entry.file_type().map(|t| t.is_file()).unwrap_or(false) {
                continue;
            }
            let lower = name.to_ascii_lowercase();
            if !(lower.ends_with(".dxf") || lower.ends_with(".rcad")) {
                continue;
            }
            let meta = entry.metadata().ok();
            let size = meta.as_ref().map(|m| m.len()).unwrap_or(0);
            let modified = meta
                .and_then(|m| m.modified().ok())
                .unwrap_or(UNIX_EPOCH);
            out.push((path, size, modified));
        }
    }
    out
}

/// Removes oldest cached CAD conversions/geometry until total cache size is
/// under `max_bytes`. Returns what was pruned.
pub fn prune_cad_cache(paths: &AppPaths, max_bytes: u64) -> CachePruneReport {
    let mut entries = cache_entries(paths);
    let mut total: u64 = entries.iter().map(|e| e.1).sum();
    entries.sort_by_key(|e| e.2);
    let mut removed_files = 0usize;
    let mut freed_bytes = 0u64;
    for (path, size, _) in entries {
        if total <= max_bytes {
            break;
        }
        if std::fs::remove_file(&path).is_ok() {
            total = total.saturating_sub(size);
            freed_bytes += size;
            removed_files += 1;
        }
    }
    CachePruneReport {
        removed_files,
        freed_bytes,
        remaining_bytes: total,
    }
}

/// Deletes cached DXF + geometry for one source file hash ("Clear Cache & Reload").
pub fn clear_file_cache(paths: &AppPaths, sha1: &str) -> usize {
    let mut removed = 0;
    for path in [dxf_cache_path(paths, sha1), geom_cache_path(paths, sha1)] {
        if std::fs::remove_file(&path).is_ok() {
            removed += 1;
        }
    }
    removed
}

pub fn total_cache_bytes(paths: &AppPaths) -> u64 {
    cache_entries(paths).iter().map(|e| e.1).sum()
}

#[cfg(test)]
mod tests {
    use super::*;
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

    fn sample_geom(sha1: &str) -> CadGeomData {
        CadGeomData {
            sha1: sha1.into(),
            name: "plan.dxf".into(),
            ext: "dxf".into(),
            unit_scale: 1.0,
            unit_label: "m".into(),
            layers: vec![CadLayer {
                name: "A-WALL".into(),
                color: [16, 185, 129],
                visible: true,
                frozen: false,
                off: false,
                locked: false,
                entity_count: 1,
            }],
            spaces: vec![CadSpace {
                name: "Model".into(),
                paper: false,
                extents: Some([0.0, 0.0, 10.0, 10.0]),
                viewports: vec![],
                entity_count: 1,
            }],
            entities: vec![CadEntity {
                space: 0,
                layer: 0,
                color: [16, 185, 129],
                kind: GeomKind::Polyline {
                    pts: vec![[0.0, 0.0], [10.0, 0.0], [10.0, 10.0]],
                    closed: true,
                    filled: false,
                },
                bbox: [0.0, 0.0, 10.0, 10.0],
                block_inst: crate::cad::model::NO_BLOCK_INST,
            }],
            extents: Some([0.0, 0.0, 10.0, 10.0]),
            lod_items: vec![LodItem {
                entity: 0,
                x: 5.0,
                y: 5.0,
                size: 14.14,
            }],
            block_instance_count: 0,
            block_defs_used: 0,
            block_defs: vec![],
            block_instances: vec![],
            images: vec![],
        }
    }

    #[test]
    fn rcad_binary_cache_roundtrip_and_atomic_write() {
        let (_tmp, paths) = temp_paths();
        let geom = sample_geom("abc123");
        let cache_path = write_geom_cache(&paths, &geom).unwrap();
        assert!(cache_path.ends_with("cad_geom\\abc123.rcad") || cache_path.ends_with("cad_geom/abc123.rcad"));
        // No leftover .part temp files after the atomic rename.
        let leftovers: Vec<_> = std::fs::read_dir(geom_cache_dir(&paths))
            .unwrap()
            .flatten()
            .filter(|e| e.file_name().to_string_lossy().contains(".part."))
            .collect();
        assert!(leftovers.is_empty());

        let loaded = read_geom_cache(&paths, "abc123").unwrap();
        assert_eq!(loaded.entities.len(), 1);
        assert_eq!(loaded.layers[0].name, "A-WALL");
        match &loaded.entities[0].kind {
            GeomKind::Polyline { pts, closed, .. } => {
                assert_eq!(pts.len(), 3);
                assert!(*closed);
            }
            _ => panic!("wrong entity kind"),
        }
        // Hash mismatch is rejected.
        assert!(read_geom_cache(&paths, "other").is_none());
    }

    #[test]
    fn prune_cad_cache_removes_oldest_files_first() {
        let (_tmp, paths) = temp_paths();
        let dir = geom_cache_dir(&paths);
        std::fs::create_dir_all(&dir).unwrap();
        let mut items = Vec::new();
        for (i, sha) in ["old1", "old2", "new1"].iter().enumerate() {
            let geom = sample_geom(sha);
            let p = write_geom_cache(&paths, &geom).unwrap();
            // Explicitly stagger mtimes by rewriting with set_modified when available.
            let time = UNIX_EPOCH + std::time::Duration::from_secs(1_700_000_000 + i as u64 * 60);
            let _ = filetime_set(&p, time);
            items.push(p);
        }
        let total_before = total_cache_bytes(&paths);
        assert!(total_before > 0);
        // Allow keeping only one file's worth of bytes.
        let keep_budget = std::fs::metadata(&items[2]).unwrap().len();
        let report = prune_cad_cache(&paths, keep_budget);
        assert!(report.removed_files >= 1);
        assert!(report.remaining_bytes <= keep_budget);
        assert!(items[2].exists(), "newest cache entry must survive pruning");
    }

    /// Sets mtime via std `File::set_modified` (stable since Rust 1.75).
    fn filetime_set(path: &Path, time: SystemTime) -> io::Result<()> {
        let f = std::fs::OpenOptions::new().write(true).open(path)?;
        f.set_modified(time)
    }

    #[test]
    fn clear_file_cache_removes_dxf_and_rcad_but_not_other_hashes() {
        let (_tmp, paths) = temp_paths();
        std::fs::create_dir_all(dxf_cache_dir(&paths)).unwrap();
        std::fs::create_dir_all(geom_cache_dir(&paths)).unwrap();
        write_bytes_atomic(&dxf_cache_path(&paths, "h1"), b"DXF").unwrap();
        write_geom_cache(&paths, &sample_geom("h1")).unwrap();
        write_geom_cache(&paths, &sample_geom("h2")).unwrap();
        let removed = clear_file_cache(&paths, "h1");
        assert_eq!(removed, 2);
        assert!(!dxf_cache_path(&paths, "h1").exists());
        assert!(!geom_cache_path(&paths, "h1").exists());
        assert!(geom_cache_path(&paths, "h2").exists());
    }
}
