//! Vector PDF exporter: one compressed Form XObject per visible layer, optional
//! alpha-free vector fills, cubic-Bézier circles/arcs and text drawn with an
//! embedded TrueType font (`/FontFile2`, Type0 / Identity-H, `/ToUnicode`) with
//! Arabic shaping, falling back to `/Helvetica` when no system font is found.

mod font;

use crate::cad::export::{adapt_color, collect_scene, ExportBg};
use crate::cad::model::{CadDocument, CadEntity, ExportOptions, GeomKind, BBox4};
use crate::cad::text_shape::shape_arabic_visual;
use crate::cad::CadError;
use font::FaceInfo;
use std::collections::BTreeMap;
use std::fmt::Write as _;
use std::io::Write as _;

/// Long side of the PDF page in points (A3 landscape width ≈ 1190 pt).
const PDF_LONG_SIDE_PT: f64 = 1190.0;
const BEZIER_KAPPA_LIMIT: f64 = std::f64::consts::FRAC_PI_2;

#[derive(Debug, Clone)]
pub struct PdfOutput {
    pub bytes: Vec<u8>,
    pub width: u32,
    pub height: u32,
}

// ---------------------------------------------------------------------------
// Number formatting helpers
// ---------------------------------------------------------------------------

fn num(v: f64) -> String {
    if !v.is_finite() {
        return "0".to_string();
    }
    let mut r = (v * 1000.0).round() / 1000.0;
    if r == 0.0 {
        r = 0.0;
    }
    let mut s = format!("{r:.3}");
    if s.contains('.') {
        while s.ends_with('0') {
            s.pop();
        }
        if s.ends_with('.') {
            s.pop();
        }
    }
    if s == "-0" {
        s = "0".into();
    }
    s
}

fn color_str(rgb: [u8; 3]) -> String {
    format!(
        "{} {} {}",
        num(rgb[0] as f64 / 255.0),
        num(rgb[1] as f64 / 255.0),
        num(rgb[2] as f64 / 255.0)
    )
}

fn blend_tint(rgb: [u8; 3], bg: [u8; 3], t: f64) -> [u8; 3] {
    [
        (rgb[0] as f64 * t + bg[0] as f64 * (1.0 - t)).round().clamp(0.0, 255.0) as u8,
        (rgb[1] as f64 * t + bg[1] as f64 * (1.0 - t)).round().clamp(0.0, 255.0) as u8,
        (rgb[2] as f64 * t + bg[2] as f64 * (1.0 - t)).round().clamp(0.0, 255.0) as u8,
    ]
}

fn zlib(data: &[u8]) -> Vec<u8> {
    let mut enc = flate2::write::ZlibEncoder::new(Vec::new(), flate2::Compression::default());
    if enc.write_all(data).is_ok() {
        if let Ok(out) = enc.finish() {
            return out;
        }
    }
    data.to_vec()
}

// ---------------------------------------------------------------------------
// PDF object builder
// ---------------------------------------------------------------------------

struct PdfBuilder {
    objects: Vec<Option<Vec<u8>>>,
}

impl PdfBuilder {
    fn new() -> Self {
        Self { objects: Vec::new() }
    }

    fn reserve(&mut self) -> usize {
        self.objects.push(None);
        self.objects.len()
    }

    fn set(&mut self, id: usize, body: Vec<u8>) {
        if let Some(slot) = self.objects.get_mut(id.saturating_sub(1)) {
            *slot = Some(body);
        }
    }

    fn add(&mut self, body: Vec<u8>) -> usize {
        let id = self.reserve();
        self.set(id, body);
        id
    }

    /// Adds a stream object. `dict_entries` are extra dictionary entries (no
    /// surrounding `<< >>`); `/Length` and `/Filter` are appended automatically.
    fn add_stream(&mut self, dict_entries: &str, data: &[u8], compress: bool) -> usize {
        let (payload, filter) = if compress {
            (zlib(data), " /Filter /FlateDecode")
        } else {
            (data.to_vec(), "")
        };
        let mut body = Vec::with_capacity(payload.len() + 96 + dict_entries.len());
        body.extend_from_slice(b"<< ");
        body.extend_from_slice(dict_entries.as_bytes());
        body.extend_from_slice(
            format!(" /Length {}{} >>\nstream\n", payload.len(), filter).as_bytes(),
        );
        body.extend_from_slice(&payload);
        body.extend_from_slice(b"\nendstream");
        self.add(body)
    }

    fn finish(self, root_id: usize) -> Vec<u8> {
        let mut out: Vec<u8> = Vec::with_capacity(4096);
        out.extend_from_slice(b"%PDF-1.4\n%\xE2\xE3\xCF\xD3\n");
        let mut offsets: Vec<usize> = Vec::with_capacity(self.objects.len());
        for (i, obj) in self.objects.iter().enumerate() {
            offsets.push(out.len());
            out.extend_from_slice(format!("{} 0 obj\n", i + 1).as_bytes());
            match obj {
                Some(body) => out.extend_from_slice(body),
                None => out.extend_from_slice(b"null"),
            }
            out.extend_from_slice(b"\nendobj\n");
        }
        let xref_pos = out.len();
        let count = self.objects.len() + 1;
        out.extend_from_slice(format!("xref\n0 {count}\n").as_bytes());
        out.extend_from_slice(b"0000000000 65535 f \n");
        for off in offsets {
            out.extend_from_slice(format!("{off:010} 00000 n \n").as_bytes());
        }
        out.extend_from_slice(
            format!(
                "trailer\n<< /Size {count} /Root {root_id} 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n"
            )
            .as_bytes(),
        );
        out
    }
}

// ---------------------------------------------------------------------------
// World → page point mapping
// ---------------------------------------------------------------------------

struct PageMap {
    ox: f64,
    oy: f64,
    scale: f64,
}

impl PageMap {
    fn new(bounds: BBox4, width: f64, height: f64, cropped: bool) -> Self {
        let bw = (bounds[2] - bounds[0]).max(1e-9);
        let bh = (bounds[3] - bounds[1]).max(1e-9);
        let margin = if cropped {
            0.0
        } else {
            (width.min(height) * 0.03).clamp(6.0, 48.0)
        };
        let avail_w = (width - 2.0 * margin).max(1.0);
        let avail_h = (height - 2.0 * margin).max(1.0);
        let scale = (avail_w / bw).min(avail_h / bh);
        let cx = (bounds[0] + bounds[2]) * 0.5;
        let cy = (bounds[1] + bounds[3]) * 0.5;
        Self {
            ox: width * 0.5 - cx * scale,
            oy: height * 0.5 - cy * scale,
            scale,
        }
    }

    fn pt(&self, p: [f64; 2]) -> (f64, f64) {
        (self.ox + p[0] * self.scale, self.oy + p[1] * self.scale)
    }
}

// ---------------------------------------------------------------------------
// Vector path helpers
// ---------------------------------------------------------------------------

fn append_arc_path(
    out: &mut String,
    cx: f64,
    cy: f64,
    r: f64,
    start: f64,
    sweep: f64,
    closed: bool,
) {
    if !r.is_finite() || r <= 0.0 || !sweep.is_finite() || sweep.abs() < 1e-12 {
        return;
    }
    let segs = ((sweep.abs() / BEZIER_KAPPA_LIMIT).ceil() as usize).clamp(1, 64);
    let delta = sweep / segs as f64;
    let k = 4.0 / 3.0 * (delta / 4.0).tan();
    let mut a0 = start;
    let mut p0 = (cx + r * a0.cos(), cy + r * a0.sin());
    let _ = writeln!(out, "{} {} m", num(p0.0), num(p0.1));
    for _ in 0..segs {
        let a1 = a0 + delta;
        let p1 = (cx + r * a1.cos(), cy + r * a1.sin());
        let c1 = (p0.0 - k * r * a0.sin(), p0.1 + k * r * a0.cos());
        let c2 = (p1.0 + k * r * a1.sin(), p1.1 - k * r * a1.cos());
        let _ = writeln!(
            out,
            "{} {} {} {} {} {} c",
            num(c1.0),
            num(c1.1),
            num(c2.0),
            num(c2.1),
            num(p1.0),
            num(p1.1)
        );
        a0 = a1;
        p0 = p1;
    }
    if closed {
        out.push_str("h\n");
    }
}

/// Builds the content stream of one layer (in page points).
#[allow(clippy::too_many_arguments)]
fn layer_content(
    entities: &[&CadEntity],
    map: &PageMap,
    bg: ExportBg,
    bg_rgb: [u8; 3],
    mono: bool,
    show_text: bool,
    line_width: f64,
    face: Option<&FaceInfo>,
    used: &mut BTreeMap<u16, char>,
) -> Vec<u8> {
    let mut out = String::with_capacity(entities.len() * 64 + 64);
    let _ = writeln!(out, "{} w 1 J 1 j", num(line_width));
    let space_gid = face.map(|f| f.glyph_id(' ')).unwrap_or(0);

    for e in entities {
        let rgb = adapt_color(e.color, bg, mono);
        let rgb_s = color_str(rgb);
        match &e.kind {
            GeomKind::Polyline { pts, closed, filled } => {
                if pts.len() < 2 {
                    continue;
                }
                let mut path = String::with_capacity(pts.len() * 18);
                for (i, p) in pts.iter().enumerate() {
                    let (x, y) = map.pt(*p);
                    if !x.is_finite() || !y.is_finite() {
                        continue;
                    }
                    let op = if i == 0 { 'm' } else { 'l' };
                    let _ = writeln!(path, "{} {} {}", num(x), num(y), op);
                }
                if *closed {
                    path.push_str("h\n");
                }
                if *filled && *closed {
                    let fill_s = color_str(blend_tint(rgb, bg_rgb, 0.28));
                    let _ = writeln!(out, "{fill_s} rg");
                    let _ = writeln!(out, "{rgb_s} RG");
                    out.push_str(&path);
                    out.push_str("B\n");
                } else {
                    let _ = writeln!(out, "{rgb_s} RG");
                    out.push_str(&path);
                    out.push_str("S\n");
                }
            }
            GeomKind::Circle { cx, cy, r } => {
                let (x, y) = map.pt([*cx, *cy]);
                let rp = *r * map.scale;
                let _ = writeln!(out, "{rgb_s} RG");
                append_arc_path(&mut out, x, y, rp, 0.0, std::f64::consts::TAU, true);
                out.push_str("S\n");
            }
            GeomKind::Arc {
                cx,
                cy,
                r,
                start_deg,
                end_deg,
            } => {
                let (x, y) = map.pt([*cx, *cy]);
                let rp = *r * map.scale;
                let start = (*start_deg).to_radians();
                let mut sweep = (*end_deg - *start_deg).rem_euclid(360.0).to_radians();
                if sweep <= 1e-9 {
                    sweep = std::f64::consts::TAU;
                }
                let _ = writeln!(out, "{rgb_s} RG");
                let closed = sweep >= std::f64::consts::TAU - 1e-4;
                append_arc_path(&mut out, x, y, rp, start, sweep, closed);
                out.push_str("S\n");
            }
            GeomKind::Point { x, y } => {
                let (px, py) = map.pt([*x, *y]);
                let pr = (line_width * 1.5).max(0.8);
                let _ = writeln!(out, "{rgb_s} rg");
                append_arc_path(&mut out, px, py, pr, 0.0, std::f64::consts::TAU, true);
                out.push_str("f\n");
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
                if !show_text {
                    continue;
                }
                let size = height * map.scale;
                if !size.is_finite() || size < 0.6 || size > 2400.0 {
                    continue;
                }
                let (tx, ty) = map.pt([*x, *y]);
                let rad = rotation_deg.to_radians();
                let (c, s) = (rad.cos(), rad.sin());
                let lines: Vec<&str> = text.split('\n').collect();
                let n_lines = lines.len().max(1);
                let cap_h = size * 0.72;
                let line_h = size * 1.25;
                // PDF text uses the non-stroking fill color (`rg`), not `RG`.
                let _ = writeln!(out, "{rgb_s} rg");
                for (line_idx, line) in lines.iter().enumerate() {
                    let visual = shape_arabic_visual(line);
                    if visual.is_empty() {
                        continue;
                    }
                    let dy_local = match *v_align {
                        0 => ((n_lines - 1 - line_idx) as f64) * line_h,
                        1 => size * 0.18 + ((n_lines - 1 - line_idx) as f64) * line_h,
                        2 => {
                            -cap_h * 0.5
                                + ((n_lines - 1) as f64 * 0.5 - line_idx as f64) * line_h
                        }
                        3 => -cap_h - (line_idx as f64) * line_h,
                        _ => ((n_lines - 1 - line_idx) as f64) * line_h,
                    };
                    match face {
                        Some(f) => {
                            let mut hex = String::with_capacity(visual.len() * 4);
                            let mut width_1000_sum = 0u64;
                            for &ch in &visual {
                                let mut gid = f.glyph_id(ch);
                                if gid == 0 && ch.is_whitespace() {
                                    gid = space_gid;
                                }
                                if gid != 0 {
                                    used.entry(gid).or_insert(ch);
                                }
                                width_1000_sum += f.width_1000(gid) as u64;
                                let _ = write!(hex, "{gid:04X}");
                            }
                            let line_w = (width_1000_sum as f64 / 1000.0) * size;
                            let dx_local = match *h_align {
                                1 => -line_w * 0.5,
                                2 => -line_w,
                                _ => 0.0,
                            };
                            let px = tx + dx_local * c - dy_local * s;
                            let py = ty + dx_local * s + dy_local * c;
                            let _ = writeln!(
                                out,
                                "BT /F1 {} Tf {} {} {} {} {} {} Tm <{hex}> Tj ET",
                                num(size),
                                num(c),
                                num(s),
                                num(-s),
                                num(c),
                                num(px),
                                num(py)
                            );
                        }
                        None => {
                            let mut lit = String::with_capacity(visual.len() + 4);
                            for &ch in &visual {
                                let b = match ch as u32 {
                                    0x20..=0x7E => ch as u8,
                                    0xA0..=0xFF => ch as u8,
                                    _ => b'?',
                                };
                                match b {
                                    b'(' | b')' | b'\\' => {
                                        lit.push('\\');
                                        lit.push(b as char);
                                    }
                                    _ => lit.push(b as char),
                                }
                            }
                            if lit.trim().is_empty() {
                                continue;
                            }
                            let line_w = visual.len() as f64 * size * 0.56;
                            let dx_local = match *h_align {
                                1 => -line_w * 0.5,
                                2 => -line_w,
                                _ => 0.0,
                            };
                            let px = tx + dx_local * c - dy_local * s;
                            let py = ty + dx_local * s + dy_local * c;
                            let _ = writeln!(
                                out,
                                "BT /F1 {} Tf {} {} {} {} {} {} Tm ({lit}) Tj ET",
                                num(size),
                                num(c),
                                num(s),
                                num(-s),
                                num(c),
                                num(px),
                                num(py)
                            );
                        }
                    }
                }
            }
        }
    }
    out.into_bytes()
}

// ---------------------------------------------------------------------------
// Font object emission
// ---------------------------------------------------------------------------

fn utf16_hex(ch: char) -> String {
    let mut buf = [0u16; 2];
    let units = ch.encode_utf16(&mut buf);
    let mut s = String::with_capacity(units.len() * 4);
    for u in units {
        let _ = write!(s, "{u:04X}");
    }
    s
}

fn build_to_unicode(used: &BTreeMap<u16, char>) -> Vec<u8> {
    let mut out = String::new();
    out.push_str(
        "/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n\
         /CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n\
         /CMapName /Adobe-Identity-UCS def\n/CMapType 2 def\n\
         1 begincodespacerange\n<0000> <FFFF>\nendcodespacerange\n",
    );
    let entries: Vec<(&u16, &char)> = used.iter().collect();
    for chunk in entries.chunks(100) {
        let _ = writeln!(out, "{} beginbfchar", chunk.len());
        for (gid, ch) in chunk {
            let _ = writeln!(out, "<{:04X}> <{}>", gid, utf16_hex(**ch));
        }
        out.push_str("endbfchar\n");
    }
    out.push_str(
        "endcmap\nCMapName currentdict /CMap defineresource pop\nend\nend\n",
    );
    out.into_bytes()
}

fn build_widths(face: &FaceInfo, used: &BTreeMap<u16, char>) -> String {
    let mut s = String::from("[");
    for gid in used.keys() {
        let _ = write!(s, " {} [{}]", gid, face.width_1000(*gid));
    }
    s.push_str(" ]");
    s
}

fn set_embedded_font(
    b: &mut PdfBuilder,
    font_id: usize,
    aux: (usize, usize, usize, usize),
    face: &FaceInfo,
    used: &BTreeMap<u16, char>,
) {
    let (cid_id, descriptor_id, file_id, tounicode_id) = aux;
    let widths = build_widths(face, used);
    let scale_bbox = |v: i16| -> i32 {
        (v as f64 * 1000.0 / face.units_per_em.max(1) as f64).round() as i32
    };
    let ascent = scale_bbox(face.ascent).max(1);
    let descent = scale_bbox(face.descent).min(-1);
    let bbox_s = format!(
        "[{} {} {} {}]",
        scale_bbox(face.bbox[0]),
        scale_bbox(face.bbox[1]),
        scale_bbox(face.bbox[2]),
        scale_bbox(face.bbox[3])
    );
    let cap = (ascent as f64 * 0.72).round() as i32;
    let fd = format!(
        "<< /Type /FontDescriptor /FontName /RASDEmbedded /Flags 4 /FontBBox {bbox_s} \
         /ItalicAngle 0 /Ascent {ascent} /Descent {descent} /CapHeight {} /StemV 80 \
         /FontFile2 {file_id} 0 R >>",
        cap.max(1)
    );
    b.set(descriptor_id, fd.into_bytes());
    // Full font file stream (`/Length1` = uncompressed length).
    b.set(
        file_id,
        stream_object(
            &format!("/Length1 {}", face.bytes.len()),
            &face.bytes,
            true,
        ),
    );
    b.set(
        tounicode_id,
        stream_object("", &build_to_unicode(used), true),
    );
    let cid = format!(
        "<< /Type /Font /Subtype /CIDFontType2 /BaseFont /RASDEmbedded \
         /CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> \
         /FontDescriptor {descriptor_id} 0 R /DW 1000 /W {widths} /CIDToGIDMap /Identity >>"
    );
    b.set(cid_id, cid.into_bytes());
    let type0 = format!(
        "<< /Type /Font /Subtype /Type0 /BaseFont /RASDEmbedded /Encoding /Identity-H \
         /DescendantFonts [{cid_id} 0 R] /ToUnicode {tounicode_id} 0 R >>"
    );
    b.set(font_id, type0.into_bytes());
}

fn stream_object(extra_dict: &str, data: &[u8], compress: bool) -> Vec<u8> {
    let (payload, filter) = if compress {
        (zlib(data), " /Filter /FlateDecode")
    } else {
        (data.to_vec(), "")
    };
    let mut out = Vec::with_capacity(payload.len() + 64 + extra_dict.len());
    out.extend_from_slice(b"<< ");
    if !extra_dict.is_empty() {
        out.extend_from_slice(extra_dict.as_bytes());
    }
    out.extend_from_slice(format!(" /Length {}{} >>\nstream\n", payload.len(), filter).as_bytes());
    out.extend_from_slice(&payload);
    out.extend_from_slice(b"\nendstream");
    out
}

// ---------------------------------------------------------------------------
// Public entry point
// ---------------------------------------------------------------------------

/// Builds a vector PDF for the given export options.
pub fn build_pdf(doc: &CadDocument, opts: &ExportOptions) -> Result<PdfOutput, CadError> {
    let face: Option<FaceInfo> = crate::cad::text_shape::load_font_data()
        .and_then(|bytes| FaceInfo::parse((*bytes).clone()));
    build_pdf_inner(doc, opts, face)
}

fn build_pdf_inner(
    doc: &CadDocument,
    opts: &ExportOptions,
    face: Option<FaceInfo>,
) -> Result<PdfOutput, CadError> {
    let scene = collect_scene(doc, opts);
    let b = scene.bounds;
    let bw = (b[2] - b[0]).max(1e-9);
    let bh = (b[3] - b[1]).max(1e-9);
    let long = PDF_LONG_SIDE_PT;
    let (w_pt, h_pt) = if bw >= bh {
        (long, (long * bh / bw).clamp(36.0, long))
    } else {
        ((long * bw / bh).clamp(36.0, long), long)
    };
    let bg = ExportBg::parse(&opts.background);
    let bg_rgb = bg.rgb();
    let mono = opts.monochrome;
    let map = PageMap::new(b, w_pt, h_pt, scene.is_cropped);
    let line_width = (w_pt.max(h_pt) / 1250.0).clamp(0.35, 1.25);

    let mut builder = PdfBuilder::new();
    let catalog_id = builder.reserve();
    let pages_id = builder.reserve();
    let page_id = builder.reserve();
    let content_id = builder.reserve();
    let font_id = builder.reserve();
    let font_aux: Option<(usize, usize, usize, usize)> = if face.is_some() {
        Some((
            builder.reserve(),
            builder.reserve(),
            builder.reserve(),
            builder.reserve(),
        ))
    } else {
        None
    };

    // Group visible entities per layer.
    let layer_count = doc.geom.layers.len();
    let mut per_layer: Vec<Vec<&CadEntity>> = vec![Vec::new(); layer_count];
    for e in &scene.entities {
        if let Some(list) = per_layer.get_mut(e.layer as usize) {
            list.push(*e);
        }
    }
    let mask = crate::cad::export::resolve_layer_mask(doc, opts.visible_layers.as_ref());
    let mut used: BTreeMap<u16, char> = BTreeMap::new();

    // Embed visible raster images as PDF /XObject /Image beneath vector layer forms.
    let space_idx = opts
        .space
        .as_deref()
        .and_then(|s| doc.space_index(s))
        .unwrap_or(0) as u32;
    let mut image_refs: Vec<String> = Vec::new();
    let mut image_draw_ops = String::new();
    for (img_idx, img) in doc.geom.images.iter().enumerate() {
        if img.space != space_idx || !mask.get(img.layer as usize).copied().unwrap_or(false) {
            continue;
        }
        if img.bbox[2] < b[0] || img.bbox[0] > b[2] || img.bbox[3] < b[1] || img.bbox[1] > b[3] {
            continue;
        }
        let Ok(decoded) = image::load_from_memory(&img.png_bytes) else {
            continue;
        };
        let rgba = decoded.to_rgba8();
        let (iw, ih) = (rgba.width(), rgba.height());
        if iw == 0 || ih == 0 {
            continue;
        }
        let mut rgb_bytes = Vec::with_capacity((iw * ih * 3) as usize);
        let mut alpha_bytes = Vec::with_capacity((iw * ih) as usize);
        let mut has_alpha = false;
        for px in rgba.pixels() {
            rgb_bytes.push(px[0]);
            rgb_bytes.push(px[1]);
            rgb_bytes.push(px[2]);
            alpha_bytes.push(px[3]);
            if px[3] < 255 {
                has_alpha = true;
            }
        }
        let smask_entry = if has_alpha {
            let smask_dict = format!(
                "/Type /XObject /Subtype /Image /Width {iw} /Height {ih} /ColorSpace /DeviceGray /BitsPerComponent 8"
            );
            let smask_id = builder.add_stream(&smask_dict, &alpha_bytes, true);
            format!(" /SMask {smask_id} 0 R")
        } else {
            String::new()
        };
        let img_dict = format!(
            "/Type /XObject /Subtype /Image /Width {iw} /Height {ih} /ColorSpace /DeviceRGB /BitsPerComponent 8{smask_entry}"
        );
        let img_obj_id = builder.add_stream(&img_dict, &rgb_bytes, true);
        let name = format!("/Im{img_idx}");
        image_refs.push(format!("{name} {img_obj_id} 0 R"));

        // Map unit image square [0,1]x[0,1] -> PDF page coords (origin, u_vec, v_vec).
        let p0 = map.pt(img.origin);
        let pu = map.pt([img.origin[0] + img.u_vec[0], img.origin[1] + img.u_vec[1]]);
        let pv = map.pt([img.origin[0] + img.v_vec[0], img.origin[1] + img.v_vec[1]]);
        let _ = writeln!(image_draw_ops, "q");
        if img.clip_pts.len() >= 3 {
            for (ci, cp) in img.clip_pts.iter().enumerate() {
                let pp = map.pt(*cp);
                let op = if ci == 0 { 'm' } else { 'l' };
                let _ = writeln!(image_draw_ops, "{} {} {}", num(pp.0), num(pp.1), op);
            }
            image_draw_ops.push_str("h W n\n");
        }
        let _ = writeln!(
            image_draw_ops,
            "{} {} {} {} {} {} cm {name} Do Q",
            num(pu.0 - p0.0),
            num(pu.1 - p0.1),
            num(pv.0 - p0.0),
            num(pv.1 - p0.1),
            num(p0.0),
            num(p0.1)
        );
    }

    // One Form XObject per visible layer.
    let mut form_refs: Vec<(usize, String)> = Vec::new();
    for (layer_idx, layer_entities) in per_layer.iter().enumerate() {
        if !mask.get(layer_idx).copied().unwrap_or(false) {
            continue;
        }
        let content = layer_content(
            layer_entities,
            &map,
            bg,
            bg_rgb,
            mono,
            opts.show_text,
            line_width,
            face.as_ref(),
            &mut used,
        );
        let dict = format!(
            "/Type /XObject /Subtype /Form /FormType 1 /BBox [0 0 {} {}] \
             /Resources << /Font << /F1 {font_id} 0 R >> >>",
            num(w_pt),
            num(h_pt)
        );
        let id = builder.add_stream(&dict, &content, true);
        form_refs.push((layer_idx, format!("/L{layer_idx} {id} 0 R")));
    }

    // Page content: background fill + (optional exact crop clip) + paint every layer form.
    let mut content = String::new();
    let _ = writeln!(
        content,
        "{} rg 0 0 {} {} re f",
        color_str(bg_rgb),
        num(w_pt),
        num(h_pt)
    );
    if scene.is_cropped {
        let _ = writeln!(content, "q 0 0 {} {} re W n", num(w_pt), num(h_pt));
    }
    if !image_draw_ops.is_empty() {
        content.push_str(&image_draw_ops);
    }
    for (layer_idx, _) in &form_refs {
        let _ = writeln!(content, "/L{layer_idx} Do");
    }
    if scene.is_cropped {
        content.push_str("Q\n");
    }
    builder.set(content_id, stream_object("", content.as_bytes(), true));

    let mut all_xobjects: Vec<&str> = image_refs.iter().map(|r| r.as_str()).collect();
    all_xobjects.extend(form_refs.iter().map(|(_, r)| r.as_str()));
    let xobjects = all_xobjects.join(" ");
    let page = format!(
        "<< /Type /Page /Parent {pages_id} 0 R /MediaBox [0 0 {} {}] \
         /Resources << /XObject << {xobjects} >> /ProcSet [/PDF /Text /ImageC] >> \
         /Contents {content_id} 0 R >>",
        num(w_pt),
        num(h_pt)
    );
    builder.set(page_id, page.into_bytes());
    builder.set(
        pages_id,
        format!("<< /Type /Pages /Kids [{page_id} 0 R] /Count 1 >>").into_bytes(),
    );
    builder.set(
        catalog_id,
        format!("<< /Type /Catalog /Pages {pages_id} 0 R >>").into_bytes(),
    );

    match (&face, font_aux) {
        (Some(f), Some(aux)) => set_embedded_font(&mut builder, font_id, aux, f, &used),
        _ => builder.set(
            font_id,
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
                .to_vec(),
        ),
    }

    let bytes = builder.finish(catalog_id);
    Ok(PdfOutput {
        bytes,
        width: (w_pt.round() as u32).max(1),
        height: (h_pt.round() as u32).max(1),
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::cad::export::test_support::sample_doc;
    use crate::cad::model::ExportOptions;

    /// Inflates every Flate stream in the PDF and returns `(inflated, lossy_raw)`.
    fn inflate_streams(pdf: &[u8]) -> (String, String) {
        use std::io::Read as _;
        let raw = String::from_utf8_lossy(pdf).to_string();
        let mut out = String::new();
        let mut from = 0usize;
        while let Some(rel) = find_bytes(&pdf[from..], b">>\nstream\n") {
            let start = from + rel + 10;
            let Some(end_rel) = find_bytes(&pdf[start..], b"\nendstream") else {
                break;
            };
            let slice = &pdf[start..start + end_rel];
            let mut dec = flate2::read::ZlibDecoder::new(slice);
            let mut s = String::new();
            let _ = dec.read_to_string(&mut s);
            out.push_str(&s);
            out.push('\n');
            from = start + end_rel + 1;
        }
        (out, raw)
    }

    fn visible_face() -> bool {
        crate::cad::text_shape::load_font_data().is_some()
    }

    #[test]
    fn vector_pdf_has_form_xobjects_per_layer_and_valid_structure() {
        let doc = sample_doc();
        let opts = ExportOptions::default();
        let out = build_pdf(&doc, &opts).unwrap();
        assert!(out.bytes.starts_with(b"%PDF-1.4"));
        let raw = String::from_utf8_lossy(&out.bytes);
        assert!(raw.contains("/Subtype /Form"));
        assert_eq!(raw.matches("/Subtype /Form").count(), 2, "one Form XObject per visible layer");
        assert!(raw.contains("/XObject << /L0 "));
        assert!(raw.contains("/L1 "));
        assert!(raw.contains("/Type /Catalog") && raw.contains("/Type /Pages") && raw.contains("/Type /Page"));
        assert!(raw.contains("xref") && raw.trim_end().ends_with("%%EOF"));
        assert!(raw.contains("/MediaBox [0 0 "));
        assert!(out.width >= out.height && out.width > 500 && out.height > 300);

        let (inflated, _) = inflate_streams(&out.bytes);
        assert!(inflated.contains("/L0 Do") && inflated.contains("/L1 Do"));
        assert!(inflated.contains(" re f"), "background rectangle expected");
        assert!(inflated.contains(" c\n"), "circles are cubic Béziers");
        assert!(inflated.contains("S\n"), "stroked polylines expected");
        assert!(inflated.contains("BT /F1") && inflated.contains("Tj ET"));
    }

    #[test]
    fn vector_pdf_embeds_font_and_arabic_shaping_when_font_available() {
        let doc = sample_doc();
        let opts = ExportOptions::default();
        let out = build_pdf(&doc, &opts).unwrap();
        let (inflated, raw) = inflate_streams(&out.bytes);
        if visible_face() {
            assert!(raw.contains("/FontFile2"), "TTF must be embedded as FontFile2");
            assert!(raw.contains("/Subtype /Type0") && raw.contains("/Encoding /Identity-H"));
            assert!(raw.contains("/CIDFontType2") && raw.contains("/ToUnicode"));
            assert!(raw.contains("/Length1 "));
            assert!(inflated.contains("beginbfchar") && inflated.contains("begincodespacerange"));
            // Find the emitted text hex string and ensure it contains real glyph ids
            // (presentation forms for Arabic, digits/latin for the rest).
            let hex_opt = inflated.find("BT /F1").and_then(|i| {
                let tail = &inflated[i..];
                let lt = tail.find('<')?;
                let t = tail[lt..].find("> Tj")?;
                Some(&tail[lt + 1..lt + t])
            });
            if let Some(hex) = hex_opt {
                assert!(!hex.is_empty());
                assert!(hex.chars().all(|c| c.is_ascii_hexdigit()), "bad hex: {hex}");
                assert!(!hex.chars().all(|c| c == '0'), "all glyph ids were .notdef: {hex}");
            } else {
                panic!("no BT /F1 ... <hex> Tj ET text block in embedded-font PDF");
            }
            // The font program in FontFile2 must inflate back to a valid sfnt header.
            let bytes = &out.bytes;
            if let Some(pos) = find_bytes(bytes, b"/Length1 ") {
                let tail = &bytes[pos..];
                let s = find_bytes(tail, b"stream\n").unwrap();
                let e = find_bytes(&tail[s..], b"\nendstream").unwrap();
                let data = &tail[s + 7..s + e];
                let mut sfnt = Vec::new();
                use std::io::Read as _;
                flate2::read::ZlibDecoder::new(data).read_to_end(&mut sfnt).unwrap();
                assert_eq!(&sfnt[0..4], &[0, 1, 0, 0]);
            }
        } else {
            assert!(raw.contains("/BaseFont /Helvetica"));
        }
    }

    fn find_bytes(hay: &[u8], needle: &[u8]) -> Option<usize> {
        hay.windows(needle.len()).position(|w| w == needle)
    }

    #[test]
    fn pdf_falls_back_to_helvetica_without_font() {
        let doc = sample_doc();
        let opts = ExportOptions::default();
        let out = build_pdf_inner(&doc, &opts, None).unwrap();
        let (inflated, raw) = inflate_streams(&out.bytes);
        assert!(raw.contains("/BaseFont /Helvetica") && raw.contains("/WinAnsiEncoding"));
        assert!(!raw.contains("/FontFile2"));
        assert!(inflated.contains("BT /F1"));
        // Non-WinAnsi Arabic characters degrade to '?' instead of breaking the PDF;
        // digits and the reversed visual run stay readable.
        assert!(inflated.contains("(101 ?"), "no degraded text block found");
    }

    #[test]
    fn pdf_respects_hidden_layers_background_monochrome_and_text_toggle() {
        let doc = sample_doc();
        let opts = ExportOptions {
            visible_layers: Some(vec!["A-WALL".into()]),
            background: "light".into(),
            monochrome: true,
            show_text: false,
            ..ExportOptions::default()
        };
        let out = build_pdf(&doc, &opts).unwrap();
        let raw = String::from_utf8_lossy(&out.bytes);
        assert_eq!(raw.matches("/Subtype /Form").count(), 1);
        let (inflated, _) = inflate_streams(&out.bytes);
        assert!(!inflated.contains("BT /F1"), "text must be omitted when show_text=false");
        // Background fill for light theme (248,250,252 => 0.973 0.98 0.988 rg).
        assert!(inflated.contains("0.973 0.98 0.988 rg"), "light background fill missing");
        // Monochrome light strokes are dark slate (15,23,42 => 0.059 0.09 0.165).
        assert!(
            inflated.contains("0.059 0.09 0.165 RG"),
            "monochrome light stroke color missing"
        );

        let hidden_all = ExportOptions {
            visible_layers: Some(vec![]),
            ..ExportOptions::default()
        };
        let out2 = build_pdf(&doc, &hidden_all).unwrap();
        assert_eq!(String::from_utf8_lossy(&out2.bytes).matches("/Subtype /Form").count(), 0);
    }

    #[test]
    fn face_info_parses_system_font_and_maps_arabic() {
        let Some(bytes) = crate::cad::text_shape::load_font_data() else {
            return;
        };
        let face = FaceInfo::parse((*bytes).clone()).expect("valid sfnt");
        assert!(face.units_per_em >= 16);
        assert!(!face.advances.is_empty());
        let gid_a = face.glyph_id('A');
        assert_ne!(gid_a, 0, "latin A should map to a glyph");
        assert!(face.width_1000(gid_a) > 100 && face.width_1000(gid_a) < 2000);
        // Arabic meem isolated presentation form (U+FEE1) used by the shaper.
        let gid_meem = face.glyph_id('\u{FEE1}');
        assert_ne!(gid_meem, 0, "presentation form U+FEE1 should exist in the system font");
    }
}

