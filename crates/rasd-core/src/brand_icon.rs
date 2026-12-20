//! Dynamic theme-matching pixel-block `RASD` icon generator (100% OS-agnostic).
//!
//! Renders the exact 4-path 2-color pixel-block `RASD` wordmark (`viewBox 0 0 260 72`,
//! `R` & `S` in `c1`, `A` & `D` in `c2`) centered on a sleek rounded square tile (`bg`)
//! into RGBA, PNG, and multi-resolution Windows `.ico` (16/24/32/48/64/128/256 px).

use crate::config::write_bytes_atomic;
use crate::{CoreError, CoreResult};
use std::path::{Path, PathBuf};
use tiny_skia::{
    Color, FillRule, GradientStop, LinearGradient, Paint, Path as SkiaPath, PathBuilder, Pixmap,
    Point, SpreadMode, Stroke, Transform,
};

/// Standard multi-resolution ICO layers (16..256 px).
pub const ICO_SIZES: [u32; 7] = [16, 24, 32, 48, 64, 128, 256];

const WORDMARK_W: f32 = 260.0;
const WORDMARK_H: f32 = 72.0;

fn parse_hex_rgb(raw: &str, fallback: [u8; 3]) -> [u8; 3] {
    let s = raw.trim().trim_start_matches('#');
    if s.len() == 3 {
        let b = s.as_bytes();
        let hex1 = |c: u8| -> Option<u8> {
            let v = match c {
                b'0'..=b'9' => c - b'0',
                b'a'..=b'f' => c - b'a' + 10,
                b'A'..=b'F' => c - b'A' + 10,
                _ => return None,
            };
            Some(v * 17)
        };
        if let (Some(r), Some(g), Some(bl)) = (hex1(b[0]), hex1(b[1]), hex1(b[2])) {
            return [r, g, bl];
        }
    } else if s.len() >= 6 {
        if let (Ok(r), Ok(g), Ok(b)) = (
            u8::from_str_radix(&s[0..2], 16),
            u8::from_str_radix(&s[2..4], 16),
            u8::from_str_radix(&s[4..6], 16),
        ) {
            return [r, g, b];
        }
    }
    fallback
}

/// Builds a closed polygon subpath from `(x, y)` points.
fn push_poly(pb: &mut PathBuilder, pts: &[(f32, f32)]) {
    if pts.is_empty() {
        return;
    }
    pb.move_to(pts[0].0, pts[0].1);
    for &(x, y) in &pts[1..] {
        pb.line_to(x, y);
    }
    pb.close();
}

/// Builds a rounded rectangle path `(x, y, w, h)` with corner radius `r`.
fn rounded_rect_path(x: f32, y: f32, w: f32, h: f32, r: f32) -> Option<SkiaPath> {
    let r = r.clamp(0.0, (w * 0.5).min(h * 0.5));
    let k = r * 0.552_284_8;
    let mut pb = PathBuilder::new();
    pb.move_to(x + r, y);
    pb.line_to(x + w - r, y);
    pb.cubic_to(x + w - r + k, y, x + w, y + r - k, x + w, y + r);
    pb.line_to(x + w, y + h - r);
    pb.cubic_to(x + w, y + h - r + k, x + w - r + k, y + h, x + w - r, y + h);
    pb.line_to(x + r, y + h);
    pb.cubic_to(x + r - k, y + h, x, y + h - r + k, x, y + h - r);
    pb.line_to(x, y + r);
    pb.cubic_to(x, y + r - k, x + r - k, y, x + r, y);
    pb.close();
    pb.finish()
}

/// Exact `R` + `S` pixel-block path in `0..260 x 0..72` wordmark space.
fn path_r_and_s() -> Option<SkiaPath> {
    let mut pb = PathBuilder::new();
    // R: M8 8 H48 V20 H56 V36 H48 V42 H56 V64 H42 V44 H22 V64 H8 Z
    push_poly(
        &mut pb,
        &[
            (8.0, 8.0),
            (48.0, 8.0),
            (48.0, 20.0),
            (56.0, 20.0),
            (56.0, 36.0),
            (48.0, 36.0),
            (48.0, 42.0),
            (56.0, 42.0),
            (56.0, 64.0),
            (42.0, 64.0),
            (42.0, 44.0),
            (22.0, 44.0),
            (22.0, 64.0),
            (8.0, 64.0),
        ],
    );
    // R counter: M22 20 V32 H42 V20 Z
    push_poly(&mut pb, &[(22.0, 20.0), (22.0, 32.0), (42.0, 32.0), (42.0, 20.0)]);
    // S: M132 16 H140 V8 H176 V20 H146 V30 H172 V38 H180 V56 H172 V64 H132 V52 H164 V42 H138 V34 H132 Z
    push_poly(
        &mut pb,
        &[
            (132.0, 16.0),
            (140.0, 16.0),
            (140.0, 8.0),
            (176.0, 8.0),
            (176.0, 20.0),
            (146.0, 20.0),
            (146.0, 30.0),
            (172.0, 30.0),
            (172.0, 38.0),
            (180.0, 38.0),
            (180.0, 56.0),
            (172.0, 56.0),
            (172.0, 64.0),
            (132.0, 64.0),
            (132.0, 52.0),
            (164.0, 52.0),
            (164.0, 42.0),
            (138.0, 42.0),
            (138.0, 34.0),
            (132.0, 34.0),
        ],
    );
    pb.finish()
}

/// Exact `A` + `D` pixel-block path in `0..260 x 0..72` wordmark space.
fn path_a_and_d() -> Option<SkiaPath> {
    let mut pb = PathBuilder::new();
    // A: M72 16 H80 V8 H108 V16 H116 V64 H102 V44 H86 V64 H72 Z
    push_poly(
        &mut pb,
        &[
            (72.0, 16.0),
            (80.0, 16.0),
            (80.0, 8.0),
            (108.0, 8.0),
            (108.0, 16.0),
            (116.0, 16.0),
            (116.0, 64.0),
            (102.0, 64.0),
            (102.0, 44.0),
            (86.0, 44.0),
            (86.0, 64.0),
            (72.0, 64.0),
        ],
    );
    // A counter: M86 20 V32 H102 V20 Z
    push_poly(&mut pb, &[(86.0, 20.0), (86.0, 32.0), (102.0, 32.0), (102.0, 20.0)]);
    // D: M196 8 H236 V16 H244 V56 H236 V64 H196 Z
    push_poly(
        &mut pb,
        &[
            (196.0, 8.0),
            (236.0, 8.0),
            (236.0, 16.0),
            (244.0, 16.0),
            (244.0, 56.0),
            (236.0, 56.0),
            (236.0, 64.0),
            (196.0, 64.0),
        ],
    );
    // D counter: M210 20 V52 H230 V20 Z
    push_poly(&mut pb, &[(210.0, 20.0), (210.0, 52.0), (230.0, 52.0), (230.0, 20.0)]);
    pb.finish()
}

fn render_pixmap(size: u32, c1_hex: &str, c2_hex: &str, bg_hex: &str) -> CoreResult<Pixmap> {
    let size = size.clamp(16, 1024);
    let mut pixmap = Pixmap::new(size, size)
        .ok_or_else(|| CoreError::Other("failed to allocate icon pixmap".into()))?;
    let c1 = parse_hex_rgb(c1_hex, [6, 182, 212]);
    let c2 = parse_hex_rgb(c2_hex, [16, 185, 129]);
    let bg = parse_hex_rgb(bg_hex, [11, 15, 20]);

    let s = size as f32;
    let pad = (s * 0.04).max(1.0);
    let tile_w = (s - 2.0 * pad).max(4.0);
    let radius = tile_w * 0.22;

    if let Some(tile) = rounded_rect_path(pad, pad, tile_w, tile_w, radius) {
        // Base rounded tile background.
        let mut bg_paint = Paint {
            anti_alias: true,
            ..Default::default()
        };
        bg_paint.set_color_rgba8(bg[0], bg[1], bg[2], 255);
        pixmap.fill_path(&tile, &bg_paint, FillRule::Winding, Transform::identity(), None);

        // Subtle themed corner sheen inside tile.
        if let Some(grad) = LinearGradient::new(
            Point::from_xy(pad, pad),
            Point::from_xy(pad + tile_w, pad + tile_w),
            vec![
                GradientStop::new(0.0, Color::from_rgba8(c1[0], c1[1], c1[2], 32)),
                GradientStop::new(0.5, Color::from_rgba8(bg[0], bg[1], bg[2], 0)),
                GradientStop::new(1.0, Color::from_rgba8(c2[0], c2[1], c2[2], 32)),
            ],
            SpreadMode::Pad,
            Transform::identity(),
        ) {
            let sheen_paint = Paint {
                shader: grad,
                anti_alias: true,
                ..Default::default()
            };
            pixmap.fill_path(&tile, &sheen_paint, FillRule::Winding, Transform::identity(), None);
        }

        // Crisp subtle c1 -> c2 gradient border.
        let stroke_w = (s * 0.036).clamp(1.0, 8.0);
        let inset = pad + stroke_w * 0.5;
        let inner_w = (s - 2.0 * inset).max(2.0);
        if let Some(border_path) = rounded_rect_path(inset, inset, inner_w, inner_w, (radius - stroke_w * 0.4).max(1.0)) {
            let mut border_paint = Paint {
                anti_alias: true,
                ..Default::default()
            };
            if let Some(grad) = LinearGradient::new(
                Point::from_xy(inset, inset),
                Point::from_xy(inset + inner_w, inset + inner_w),
                vec![
                    GradientStop::new(0.0, Color::from_rgba8(c1[0], c1[1], c1[2], 190)),
                    GradientStop::new(1.0, Color::from_rgba8(c2[0], c2[1], c2[2], 190)),
                ],
                SpreadMode::Pad,
                Transform::identity(),
            ) {
                border_paint.shader = grad;
            } else {
                border_paint.set_color_rgba8(c1[0], c1[1], c1[2], 190);
            }
            let stroke = Stroke {
                width: stroke_w,
                ..Default::default()
            };
            pixmap.stroke_path(
                &border_path,
                &border_paint,
                &stroke,
                Transform::identity(),
                None,
            );
        }
    }

    // Center the 260x72 pixel-block RASD wordmark cleanly inside the tile.
    let target_w = tile_w * 0.84;
    let scale = target_w / WORDMARK_W;
    let drawn_h = WORDMARK_H * scale;
    let tx = (s - target_w) * 0.5;
    let ty = (s - drawn_h) * 0.5;
    let xform = Transform::from_scale(scale, scale).post_translate(tx, ty);

    // Slight crisp accent bar above/below wordmark on larger sizes (>= 48px) for balanced square aspect.
    if size >= 48 {
        let bar_h = (s * 0.025).clamp(1.5, 6.0);
        let bar_w = tile_w * 0.52;
        let bx = (s - bar_w) * 0.5;
        let by = ty + drawn_h + (s * 0.065);
        if by + bar_h < pad + tile_w - s * 0.06 {
            if let Some(bar_path) = rounded_rect_path(bx, by, bar_w, bar_h, bar_h * 0.5) {
                let mut bar_paint = Paint {
                    anti_alias: true,
                    ..Default::default()
                };
                if let Some(grad) = LinearGradient::new(
                    Point::from_xy(bx, by),
                    Point::from_xy(bx + bar_w, by),
                    vec![
                        GradientStop::new(0.0, Color::from_rgba8(c1[0], c1[1], c1[2], 160)),
                        GradientStop::new(1.0, Color::from_rgba8(c2[0], c2[1], c2[2], 160)),
                    ],
                    SpreadMode::Pad,
                    Transform::identity(),
                ) {
                    bar_paint.shader = grad;
                } else {
                    bar_paint.set_color_rgba8(c1[0], c1[1], c1[2], 160);
                }
                pixmap.fill_path(&bar_path, &bar_paint, FillRule::Winding, Transform::identity(), None);
            }
        }
    }

    if let Some(rs) = path_r_and_s() {
        let mut paint = Paint {
            anti_alias: true,
            ..Default::default()
        };
        paint.set_color_rgba8(c1[0], c1[1], c1[2], 255);
        pixmap.fill_path(&rs, &paint, FillRule::EvenOdd, xform, None);
    }
    if let Some(ad) = path_a_and_d() {
        let mut paint = Paint {
            anti_alias: true,
            ..Default::default()
        };
        paint.set_color_rgba8(c2[0], c2[1], c2[2], 255);
        pixmap.fill_path(&ad, &paint, FillRule::EvenOdd, xform, None);
    }

    Ok(pixmap)
}

/// Renders the pixel-block `RASD` icon into straight (unpremultiplied) RGBA bytes (`size * size * 4`).
pub fn render_rasd_icon_rgba(
    size: u32,
    c1_hex: &str,
    c2_hex: &str,
    bg_hex: &str,
) -> CoreResult<Vec<u8>> {
    let pixmap = render_pixmap(size, c1_hex, c2_hex, bg_hex)?;
    let src = pixmap.data();
    let mut out = Vec::with_capacity(src.len());
    for px in src.as_chunks::<4>().0 {
        let a = px[3];
        if a == 0 {
            out.extend_from_slice(&[0, 0, 0, 0]);
        } else if a == 255 {
            out.extend_from_slice(px);
        } else {
            let af = a as u16;
            let r = (((px[0] as u16) * 255 + af / 2) / af).min(255) as u8;
            let g = (((px[1] as u16) * 255 + af / 2) / af).min(255) as u8;
            let b = (((px[2] as u16) * 255 + af / 2) / af).min(255) as u8;
            out.extend_from_slice(&[r, g, b, a]);
        }
    }
    Ok(out)
}

/// Renders the pixel-block `RASD` icon into PNG bytes at `size x size`.
pub fn render_rasd_icon_png(
    size: u32,
    c1_hex: &str,
    c2_hex: &str,
    bg_hex: &str,
) -> CoreResult<Vec<u8>> {
    let pixmap = render_pixmap(size, c1_hex, c2_hex, bg_hex)?;
    pixmap
        .encode_png()
        .map_err(|e| CoreError::Other(format!("brand icon PNG encode failed: {e}")))
}

/// Renders a multi-resolution PNG-encoded Windows `.ico` containing all 7 layers
/// (`16, 24, 32, 48, 64, 128, 256` px).
pub fn render_rasd_icon_ico(c1_hex: &str, c2_hex: &str, bg_hex: &str) -> CoreResult<Vec<u8>> {
    let mut layers: Vec<(u32, Vec<u8>)> = Vec::with_capacity(ICO_SIZES.len());
    for &sz in &ICO_SIZES {
        let png = render_rasd_icon_png(sz, c1_hex, c2_hex, bg_hex)?;
        layers.push((sz, png));
    }

    let count = layers.len() as u16;
    let header_bytes = 6usize + layers.len() * 16;
    let total_payload: usize = layers.iter().map(|(_, p)| p.len()).sum();
    let mut ico = Vec::with_capacity(header_bytes + total_payload);

    // ICONDIR header: reserved=0, type=1 (ICO), count=7
    ico.extend_from_slice(&0u16.to_le_bytes());
    ico.extend_from_slice(&1u16.to_le_bytes());
    ico.extend_from_slice(&count.to_le_bytes());

    let mut offset = header_bytes as u32;
    for (sz, png) in &layers {
        let dim = if *sz >= 256 { 0u8 } else { *sz as u8 };
        ico.push(dim); // bWidth
        ico.push(dim); // bHeight
        ico.push(0); // bColorCount
        ico.push(0); // bReserved
        ico.extend_from_slice(&1u16.to_le_bytes()); // wPlanes
        ico.extend_from_slice(&32u16.to_le_bytes()); // wBitCount
        ico.extend_from_slice(&(png.len() as u32).to_le_bytes()); // dwBytesInRes
        ico.extend_from_slice(&offset.to_le_bytes()); // dwImageOffset
        offset = offset.saturating_add(png.len() as u32);
    }

    for (_, png) in layers {
        ico.extend_from_slice(&png);
    }
    Ok(ico)
}

fn sanitize_theme_key(raw: &str) -> String {
    let cleaned: String = raw
        .trim()
        .chars()
        .map(|c| {
            if c.is_ascii_alphanumeric() || c == '-' || c == '_' {
                c.to_ascii_lowercase()
            } else {
                '_'
            }
        })
        .take(48)
        .collect();
    if cleaned.is_empty() {
        "default".to_string()
    } else {
        cleaned
    }
}

/// Renders and atomically writes the multi-resolution themed `.ico` to
/// `APP_DATA_DIR/icons/rasd_<sanitized_key>.ico` (never inside `Log/`).
pub fn write_theme_icon_cache(
    app_data_dir: &Path,
    theme_key: &str,
    c1_hex: &str,
    c2_hex: &str,
    bg_hex: &str,
) -> CoreResult<PathBuf> {
    let key = sanitize_theme_key(theme_key);
    let icons_dir = app_data_dir.join("icons");
    std::fs::create_dir_all(&icons_dir)?;
    let path = icons_dir.join(format!("rasd_{key}.ico"));
    let bytes = render_rasd_icon_ico(c1_hex, c2_hex, bg_hex)?;
    write_bytes_atomic(&path, &bytes)?;
    Ok(path)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn renders_valid_png_rgba_and_7_layer_ico_with_themed_pixels() {
        let rgba = render_rasd_icon_rgba(64, "#06B6D4", "#10B981", "#0B0F14").unwrap();
        assert_eq!(rgba.len(), 64 * 64 * 4);
        // Must contain cyan (R/S), emerald (A/D), and dark tile pixels.
        let has_cyan = rgba
            .as_chunks::<4>()
            .0
            .iter()
            .any(|p| p[3] > 200 && p[0] < 40 && p[1] > 150 && p[2] > 180);
        let has_emerald = rgba
            .as_chunks::<4>()
            .0
            .iter()
            .any(|p| p[3] > 200 && p[0] < 40 && p[1] > 150 && p[2] > 100 && p[2] < 160);
        let has_bg = rgba
            .as_chunks::<4>()
            .0
            .iter()
            .any(|p| p[3] > 200 && p[0] < 30 && p[1] < 30 && p[2] < 40);
        assert!(has_cyan, "expected c1 cyan wordmark pixels");
        assert!(has_emerald, "expected c2 emerald wordmark pixels");
        assert!(has_bg, "expected dark background tile pixels");

        let png = render_rasd_icon_png(128, "#F59E0B", "#EF4444", "#111827").unwrap();
        assert!(png.starts_with(b"\x89PNG\r\n\x1a\n"));
        assert!(png.len() > 512);

        let ico = render_rasd_icon_ico("#06B6D4", "#10B981", "#0B0F14").unwrap();
        assert!(ico.len() > 6 + 7 * 16);
        assert_eq!(u16::from_le_bytes([ico[0], ico[1]]), 0);
        assert_eq!(u16::from_le_bytes([ico[2], ico[3]]), 1);
        assert_eq!(u16::from_le_bytes([ico[4], ico[5]]), 7);
        // Verify every layer entry points to a valid PNG signature.
        for i in 0..7usize {
            let entry = &ico[6 + i * 16..6 + (i + 1) * 16];
            let sz = u32::from_le_bytes([entry[8], entry[9], entry[10], entry[11]]) as usize;
            let off = u32::from_le_bytes([entry[12], entry[13], entry[14], entry[15]]) as usize;
            assert!(off + sz <= ico.len());
            assert_eq!(&ico[off..off + 8], b"\x89PNG\r\n\x1a\n");
        }
    }

    #[test]
    fn write_theme_icon_cache_stays_inside_app_data() {
        let dir = tempfile::tempdir().unwrap();
        let app_data = dir.path().join(".rasd_data");
        let path = write_theme_icon_cache(&app_data, "Tokyo Night / Dark!", "#7AA2F7", "#9ECE6A", "#1A1B26")
            .unwrap();
        assert!(path.is_file());
        assert!(path.starts_with(app_data.join("icons")));
        assert_eq!(
            path.file_name().unwrap().to_string_lossy(),
            "rasd_tokyo_night___dark_.ico"
        );
        assert!(!dir.path().join("Log").exists());
    }
}
