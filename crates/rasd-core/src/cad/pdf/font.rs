//! Minimal TrueType (sfnt) reader used by the vector PDF exporter: metrics
//! (`head` / `hhea` / `hmtx` / `maxp`) and Unicode → glyph mapping (`cmap`
//! formats 4 and 12). The full font file is embedded as `/FontFile2` so PDF
//! viewers can shape and extract Arabic text without system fonts.

use std::collections::BTreeMap;

fn be_u16(d: &[u8], off: usize) -> Option<u16> {
    d.get(off..off + 2).map(|b| u16::from_be_bytes([b[0], b[1]]))
}

fn be_i16(d: &[u8], off: usize) -> Option<i16> {
    be_u16(d, off).map(|v| v as i16)
}

fn be_u32(d: &[u8], off: usize) -> Option<u32> {
    d.get(off..off + 4)
        .map(|b| u32::from_be_bytes([b[0], b[1], b[2], b[3]]))
}

#[derive(Clone)]
enum Cmap {
    Format4 {
        seg_count: usize,
        end_codes: Vec<u16>,
        start_codes: Vec<u16>,
        id_deltas: Vec<i16>,
        id_range_offsets: Vec<u16>,
        /// Byte offset of the `idRangeOffset` array inside the full cmap bytes.
        range_base: usize,
    },
    Format12 {
        groups: Vec<(u32, u32, u32)>,
    },
    None,
}

pub struct FaceInfo {
    pub bytes: Vec<u8>,
    pub units_per_em: u16,
    pub bbox: [i16; 4],
    pub ascent: i16,
    pub descent: i16,
    pub advances: Vec<u16>,
    cmap: Cmap,
}

impl FaceInfo {
    /// Parses TrueType/OpenType bytes. Returns `None` when required tables are missing.
    pub fn parse(bytes: Vec<u8>) -> Option<Self> {
        if bytes.len() < 12 {
            return None;
        }
        let version = be_u32(&bytes, 0)?;
        // 0x00010000 = TrueType, 'true', 'OTTO' (CFF outlines are not embeddable as FontFile2).
        if version != 0x0001_0000 && version != u32::from_be_bytes(*b"true") {
            return None;
        }
        let num_tables = be_u16(&bytes, 4)? as usize;
        let mut tables: BTreeMap<[u8; 4], (usize, usize)> = BTreeMap::new();
        for i in 0..num_tables.min(512) {
            let rec = 12 + i * 16;
            let tag_slice = bytes.get(rec..rec + 4)?;
            let tag = [tag_slice[0], tag_slice[1], tag_slice[2], tag_slice[3]];
            let off = be_u32(&bytes, rec + 8)? as usize;
            let len = be_u32(&bytes, rec + 12)? as usize;
            tables.insert(tag, (off, len));
        }
        let table = |tag: &[u8; 4]| -> Option<&[u8]> {
            let (off, len) = *tables.get(tag)?;
            let end = off.checked_add(len)?;
            bytes.get(off..end)
        };

        let head = table(b"head")?;
        let units_per_em = be_u16(head, 18).filter(|v| *v >= 16).unwrap_or(1000);
        let bbox = [
            be_i16(head, 36).unwrap_or(0),
            be_i16(head, 38).unwrap_or(-200),
            be_i16(head, 40).unwrap_or(1000),
            be_i16(head, 42).unwrap_or(1000),
        ];
        let hhea = table(b"hhea")?;
        let ascent = be_i16(hhea, 4).unwrap_or(800);
        let descent = be_i16(hhea, 6).unwrap_or(-200);
        let num_h_metrics = be_u16(hhea, 34)? as usize;
        let maxp = table(b"maxp")?;
        let num_glyphs = be_u16(maxp, 4)?;
        let hmtx = table(b"hmtx")?;
        let nhm = num_h_metrics.min(num_glyphs as usize).max(1);
        let mut advances: Vec<u16> = Vec::with_capacity(num_glyphs as usize);
        let mut last_adv = units_per_em / 2;
        for gid in 0..num_glyphs as usize {
            let rec = if gid < nhm { gid * 4 } else { (nhm - 1) * 4 };
            if let Some(adv) = be_u16(hmtx, rec) {
                last_adv = adv;
            }
            advances.push(last_adv);
        }
        let cmap = table(b"cmap").map(|c| parse_cmap(c).unwrap_or(Cmap::None)).unwrap_or(Cmap::None);

        Some(FaceInfo {
            bytes,
            units_per_em,
            bbox,
            ascent,
            descent,
            advances,
            cmap,
        })
    }

    /// Glyph id for a Unicode scalar (0 = `.notdef` when unmapped).
    pub fn glyph_id(&self, c: char) -> u16 {
        let cp = c as u32;
        let gid = match &self.cmap {
            Cmap::Format4 {
                seg_count,
                end_codes,
                start_codes,
                id_deltas,
                id_range_offsets,
                range_base,
            } => {
                if cp > 0xFFFF {
                    0
                } else {
                    let c16 = cp as u16;
                    let mut result = 0u16;
                    for i in 0..*seg_count {
                        if end_codes[i] >= c16 {
                            if start_codes[i] > c16 {
                                break;
                            }
                            let ro = id_range_offsets[i];
                            if ro == 0 {
                                result = c16.wrapping_add(id_deltas[i] as u16);
                            } else {
                                // Byte address of the glyph index = address of
                                // idRangeOffset[i] + idRangeOffset[i] + 2*(c - start).
                                let byte_off = *range_base
                                    + i * 2
                                    + ro as usize
                                    + 2 * (c16 - start_codes[i]) as usize;
                                if let Some(g) = be_u16(&self.bytes, byte_off) {
                                    if g != 0 {
                                        result = g.wrapping_add(id_deltas[i] as u16);
                                    }
                                }
                            }
                            break;
                        }
                    }
                    result
                }
            }
            Cmap::Format12 { groups } => {
                let mut found = 0u32;
                for &(start, end, start_gid) in groups {
                    if cp >= start && cp <= end {
                        found = start_gid.saturating_add(cp - start);
                        break;
                    }
                }
                found.min(u16::MAX as u32) as u16
            }
            Cmap::None => 0,
        };
        if (gid as usize) < self.advances.len() {
            gid
        } else {
            0
        }
    }

    /// Advance width scaled to PDF glyph space (1/1000 em).
    pub fn width_1000(&self, gid: u16) -> u32 {
        let adv = self.advances.get(gid as usize).copied().unwrap_or(0) as u32;
        ((adv * 1000 + (self.units_per_em as u32) / 2) / self.units_per_em.max(1) as u32).max(1)
    }
}

fn parse_cmap(data: &[u8]) -> Option<Cmap> {
    let num = be_u16(data, 2)? as usize;
    let mut best: Option<(u8, Cmap)> = None; // higher score wins
    for i in 0..num.min(64) {
        let rec = 4 + i * 8;
        let platform = be_u16(data, rec)?;
        let encoding = be_u16(data, rec + 2)?;
        let off = be_u32(data, rec + 4)? as usize;
        if off + 4 > data.len() {
            continue;
        }
        let format = be_u16(data, off)?;
        let score = match (platform, encoding, format) {
            (3, 10, 12) | (0, 4, 12) | (0, 6, 12) => 5u8,
            (3, 1, 4) | (0, 3, 4) | (0, 1, 4) | (0, 0, 4) => 4u8,
            (3, 0, 4) => 2u8, // symbol
            _ => continue,
        };
        if best.as_ref().map(|(s, _)| score <= *s).unwrap_or(false) {
            continue;
        }
        let parsed = match format {
            4 => parse_format4(data, off),
            12 => parse_format12(data, off),
            _ => None,
        };
        if let Some(c) = parsed {
            best = Some((score, c));
        }
    }
    best.map(|(_, c)| c)
}

fn parse_format4(data: &[u8], off: usize) -> Option<Cmap> {
    let seg_count_x2 = be_u16(data, off + 6)? as usize;
    let seg_count = seg_count_x2 / 2;
    if seg_count == 0 || seg_count > 8192 {
        return None;
    }
    let end_base = off + 14;
    let start_base = end_base + seg_count * 2 + 2;
    let delta_base = start_base + seg_count * 2;
    let range_base = delta_base + seg_count * 2;
    let mut end_codes = Vec::with_capacity(seg_count);
    let mut start_codes = Vec::with_capacity(seg_count);
    let mut id_deltas = Vec::with_capacity(seg_count);
    let mut id_range_offsets = Vec::with_capacity(seg_count);
    for i in 0..seg_count {
        end_codes.push(be_u16(data, end_base + i * 2)?);
        start_codes.push(be_u16(data, start_base + i * 2)?);
        id_deltas.push(be_i16(data, delta_base + i * 2)?);
        id_range_offsets.push(be_u16(data, range_base + i * 2)?);
    }
    Some(Cmap::Format4 {
        seg_count,
        end_codes,
        start_codes,
        id_deltas,
        id_range_offsets,
        range_base,
    })
}

fn parse_format12(data: &[u8], off: usize) -> Option<Cmap> {
    let n_groups = be_u32(data, off + 12)? as usize;
    if n_groups > 200_000 {
        return None;
    }
    let mut groups = Vec::with_capacity(n_groups.min(65_536));
    for i in 0..n_groups {
        let g = off + 16 + i * 12;
        let start = be_u32(data, g)?;
        let end = be_u32(data, g + 4)?;
        let gid = be_u32(data, g + 8)?;
        if end < start || groups.len() >= 65_536 {
            continue;
        }
        groups.push((start, end, gid));
    }
    Some(Cmap::Format12 { groups })
}
