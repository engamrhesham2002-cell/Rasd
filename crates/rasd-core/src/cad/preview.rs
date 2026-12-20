//! Fast preview pipeline for the CAD engine.
//!
//! * DWG files **larger than 35 MiB** never block on conversion/parsing: the
//!   preview is an embedded PNG/JPEG/BMP sentinel scan (bounded to 4 MiB at the
//!   head and tail of the file) or a platform shell thumbnail, whichever hits
//!   first — typically well under 150 ms.
//! * Drawings **≤ 35 MiB** are rendered from parsed vector geometry at 512 px
//!   and cached atomically in `APP_DATA_DIR/.preview_cache/cad_fastview/`.
//!   When a DWG has no converter available, the embedded/shell fallback is used.

use crate::cad::cache::write_bytes_atomic;
use crate::cad::converter::sha1_file;
use crate::cad::export::render_png_bytes;
use crate::cad::model::ExportOptions;
use crate::cad::{load_document, CadError};
use crate::config::AppPaths;
use base64::Engine as _;
use serde::Serialize;
use std::io::{Cursor, Read, Seek, SeekFrom};
use std::path::{Path, PathBuf};
use std::time::Instant;

pub const FAST_PREVIEW_THRESHOLD_BYTES: u64 = 35 * 1024 * 1024;
pub const EMBEDDED_SCAN_WINDOW_BYTES: usize = 4 * 1024 * 1024;
pub const FAST_PREVIEW_LONG_SIDE: u32 = 512;
const MAX_EMBEDDED_DECODE_SIDE: u32 = 1024;
const MAX_IMAGE_PIXELS: u64 = 64 * 1024 * 1024;
const PNG_SIG: [u8; 8] = [0x89, b'P', b'N', b'G', 0x0D, 0x0A, 0x1A, 0x0A];

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct FastPreview {
    pub path: String,
    pub name: String,
    pub size_bytes: u64,
    /// `data:image/png;base64,...` when an image preview is available.
    pub data_url: Option<String>,
    /// `vector` | `vector-cache` | `embedded` | `shell` | `none`
    pub source: String,
    /// True when the PNG was rendered from parsed CAD vector geometry.
    pub vector: bool,
    pub elapsed_ms: u64,
}

pub fn fast_view_cache_path(paths: &AppPaths, sha1: &str) -> PathBuf {
    paths
        .preview_cache_dir
        .join("cad_fastview")
        .join(format!("{sha1}.png"))
}

pub fn png_data_url(png: &[u8]) -> String {
    format!(
        "data:image/png;base64,{}",
        base64::engine::general_purpose::STANDARD.encode(png)
    )
}

// ---------------------------------------------------------------------------
// Image normalization
// ---------------------------------------------------------------------------

fn normalize_image_bytes(raw: &[u8], max_side: u32) -> Option<Vec<u8>> {
    if raw.len() < 32 {
        return None;
    }
    let reader = image::ImageReader::new(Cursor::new(raw))
        .with_guessed_format()
        .ok()?;
    let (w, h) = reader.into_dimensions().ok()?;
    if w < 4 || h < 4 || w > 16_384 || h > 16_384 || (w as u64) * (h as u64) > MAX_IMAGE_PIXELS {
        return None;
    }
    let img = image::load_from_memory(raw).ok()?;
    let thumb = if w > max_side || h > max_side {
        img.thumbnail(max_side, max_side)
    } else {
        img
    };
    let mut out = Vec::new();
    thumb
        .write_to(&mut Cursor::new(&mut out), image::ImageFormat::Png)
        .ok()?;
    if out.len() < 32 || !out.starts_with(&PNG_SIG) {
        return None;
    }
    Some(out)
}

// ---------------------------------------------------------------------------
// Embedded preview extraction (PNG / JPEG / BMP sentinel scan)
// ---------------------------------------------------------------------------

fn find_sub(hay: &[u8], needle: &[u8]) -> Option<usize> {
    if needle.is_empty() || hay.len() < needle.len() {
        return None;
    }
    let first = needle[0];
    let last_start = hay.len() - needle.len();
    let mut i = 0usize;
    while i <= last_start {
        let rel = hay[i..=last_start].iter().position(|&b| b == first)?;
        let idx = i + rel;
        if &hay[idx..idx + needle.len()] == needle {
            return Some(idx);
        }
        i = idx + 1;
    }
    None
}

fn png_end(data: &[u8], start: usize) -> Option<usize> {
    let mut i = start.checked_add(8)?;
    loop {
        if i + 8 > data.len() {
            return None;
        }
        let len = u32::from_be_bytes([data[i], data[i + 1], data[i + 2], data[i + 3]]) as usize;
        if len > 32 * 1024 * 1024 {
            return None;
        }
        let end = i.checked_add(12)?.checked_add(len)?;
        if end > data.len() {
            return None;
        }
        if &data[i + 4..i + 8] == b"IEND" {
            return Some(end);
        }
        i = end;
    }
}

fn jpeg_end(data: &[u8], start: usize) -> Option<usize> {
    let mut i = start + 2;
    while i + 1 < data.len() {
        if data[i] != 0xFF {
            i += 1;
            continue;
        }
        let mut j = i + 1;
        while j < data.len() && data[j] == 0xFF {
            j += 1;
        }
        if j >= data.len() {
            return None;
        }
        let marker = data[j];
        if marker == 0x00 {
            i = j + 1;
            continue;
        }
        if marker == 0xD9 {
            return Some(j + 1);
        }
        if marker == 0xDA {
            let mut k = j + 1;
            while k + 1 < data.len() {
                if data[k] == 0xFF && data[k + 1] == 0xD9 {
                    return Some(k + 2);
                }
                k += 1;
            }
            return None;
        }
        if (0xD0..=0xD7).contains(&marker) || marker == 0x01 {
            i = j + 1;
            continue;
        }
        if j + 2 >= data.len() {
            return None;
        }
        let len = u16::from_be_bytes([data[j + 1], data[j + 2]]) as usize;
        if len < 2 {
            return None;
        }
        i = j + 1 + len;
    }
    None
}

/// Scans one bounded window of bytes for an embedded preview image and returns
/// a normalized PNG (≤ 1024 px). Signature candidates are limited and validated
/// through the image decoder so random junk cannot trigger huge allocations.
pub fn scan_embedded_window(data: &[u8]) -> Option<Vec<u8>> {
    // PNG
    let mut from = 0usize;
    for _ in 0..12 {
        let Some(rel) = find_sub(&data[from..], &PNG_SIG) else {
            break;
        };
        let start = rel + from;
        if let Some(end) = png_end(data, start) {
            if let Some(png) = normalize_image_bytes(&data[start..end], MAX_EMBEDDED_DECODE_SIDE) {
                return Some(png);
            }
        }
        from = start + 1;
        if from + 8 >= data.len() {
            break;
        }
    }
    // JPEG
    let mut from = 0usize;
    for _ in 0..12 {
        let Some(rel) = find_sub(&data[from..], &[0xFF, 0xD8, 0xFF]) else {
            break;
        };
        let start = rel + from;
        if let Some(end) = jpeg_end(data, start) {
            if let Some(png) = normalize_image_bytes(&data[start..end], MAX_EMBEDDED_DECODE_SIDE) {
                return Some(png);
            }
        }
        from = start + 3;
        if from + 3 >= data.len() {
            break;
        }
    }
    // BMP
    let mut from = 0usize;
    for _ in 0..8 {
        let Some(rel) = find_sub(&data[from..], b"BM") else {
            break;
        };
        let start = rel + from;
        if start + 26 <= data.len() {
            let file_size = u32::from_le_bytes([
                data[start + 2],
                data[start + 3],
                data[start + 4],
                data[start + 5],
            ]) as usize;
            let dib = u32::from_le_bytes([
                data[start + 14],
                data[start + 15],
                data[start + 16],
                data[start + 17],
            ]);
            if matches!(dib, 12 | 40 | 52 | 56 | 108 | 124) {
                let end = if file_size >= 26 && start + file_size <= data.len() {
                    start + file_size
                } else {
                    data.len()
                };
                if let Some(png) = normalize_image_bytes(&data[start..end], MAX_EMBEDDED_DECODE_SIDE) {
                    return Some(png);
                }
            }
        }
        from = start + 2;
        if from + 2 >= data.len() {
            break;
        }
    }
    None
}

/// Extracts an embedded preview from an in-memory file image by scanning only
/// the first and last 4 MiB.
pub fn embedded_preview_png(data: &[u8]) -> Option<Vec<u8>> {
    if data.len() <= EMBEDDED_SCAN_WINDOW_BYTES * 2 {
        return scan_embedded_window(data);
    }
    if let Some(png) = scan_embedded_window(&data[..EMBEDDED_SCAN_WINDOW_BYTES]) {
        return Some(png);
    }
    scan_embedded_window(&data[data.len() - EMBEDDED_SCAN_WINDOW_BYTES..])
}

fn embedded_preview_file(path: &Path) -> Option<Vec<u8>> {
    let mut file = std::fs::File::open(path).ok()?;
    let len = file.metadata().ok()?.len();
    let win = EMBEDDED_SCAN_WINDOW_BYTES;
    if len <= (win as u64) * 2 {
        let mut buf = Vec::with_capacity(len as usize);
        file.read_to_end(&mut buf).ok()?;
        return scan_embedded_window(&buf);
    }
    let mut head = vec![0u8; win];
    file.read_exact(&mut head).ok()?;
    if let Some(png) = scan_embedded_window(&head) {
        return Some(png);
    }
    file.seek(SeekFrom::End(-(win as i64))).ok()?;
    let mut tail = vec![0u8; win];
    file.read_exact(&mut tail).ok()?;
    scan_embedded_window(&tail)
}

// ---------------------------------------------------------------------------
// Fast preview orchestration
// ---------------------------------------------------------------------------

/// Produces a fast PNG preview for any CAD file. `shell_thumb` is the platform
/// shell-thumbnail provider (`PlatformServices::shell_thumbnail_png`); it is
/// only invoked for large drawings or when vector rendering is unavailable.
pub fn fast_preview(
    path: &Path,
    paths: &AppPaths,
    detected: Option<PathBuf>,
    shell_thumb: &dyn Fn(&Path) -> Option<Vec<u8>>,
) -> FastPreview {
    let started = Instant::now();
    let meta = std::fs::metadata(path).ok();
    let size_bytes = meta.as_ref().map(|m| m.len()).unwrap_or(0);
    let name = path
        .file_name()
        .map(|n| n.to_string_lossy().to_string())
        .unwrap_or_default();
    let canonical = std::fs::canonicalize(path).unwrap_or_else(|_| path.to_path_buf());
    let ext = path
        .extension()
        .map(|e| e.to_string_lossy().to_ascii_lowercase())
        .unwrap_or_default();

    let mut preview = FastPreview {
        path: canonical.to_string_lossy().to_string(),
        name,
        size_bytes,
        data_url: None,
        source: "none".into(),
        vector: false,
        elapsed_ms: 0,
    };
    let finish = |mut p: FastPreview| -> FastPreview {
        p.elapsed_ms = started.elapsed().as_millis() as u64;
        p
    };

    if meta.is_none() {
        return finish(preview);
    }

    let large = size_bytes > FAST_PREVIEW_THRESHOLD_BYTES;
    let is_cad = ext == "dwg" || ext == "dxf";

    if is_cad && !large {
        // Vector preview path: reuse the fast-view cache keyed by file SHA-1.
        if let Ok(sha) = sha1_file(&canonical) {
            let cache = fast_view_cache_path(paths, &sha);
            if let Ok(png) = std::fs::read(&cache) {
                if png.len() > 32 && png.starts_with(&PNG_SIG) {
                    preview.data_url = Some(png_data_url(&png));
                    preview.source = "vector-cache".into();
                    preview.vector = true;
                    return finish(preview);
                }
            }
            if let Ok(doc) = load_document(&canonical, paths, detected.clone(), false) {
                let opts = ExportOptions {
                    background: "dark".into(),
                    show_text: true,
                    ..ExportOptions::default()
                };
                if let Ok((png, _, _)) = render_png_bytes(&doc, &opts, FAST_PREVIEW_LONG_SIDE) {
                    if let Some(parent) = cache.parent() {
                        let _ = std::fs::create_dir_all(parent);
                    }
                    let _ = write_bytes_atomic(&cache, &png);
                    preview.data_url = Some(png_data_url(&png));
                    preview.source = "vector".into();
                    preview.vector = true;
                    return finish(preview);
                }
            }
        }
    }

    // Fallback 1: embedded PNG/JPEG/BMP preview (bounded sentinel scan).
    if let Some(png) = embedded_preview_file(&canonical) {
        preview.data_url = Some(png_data_url(&png));
        preview.source = "embedded".into();
        preview.vector = false;
        return finish(preview);
    }

    // Fallback 2: platform shell thumbnail (thumbnail or icon).
    if is_cad || large {
        if let Some(raw) = shell_thumb(&canonical) {
            let png = if raw.len() > 32 && raw.starts_with(&PNG_SIG) {
                Some(raw)
            } else {
                normalize_image_bytes(&raw, FAST_PREVIEW_LONG_SIDE)
            };
            if let Some(png) = png {
                preview.data_url = Some(png_data_url(&png));
                preview.source = "shell".into();
                preview.vector = false;
                return finish(preview);
            }
        }
    }

    finish(preview)
}

/// Serializes a load error for the UI without leaking internal details.
pub fn describe_load_error(err: &CadError) -> String {
    match err {
        CadError::MissingConverter => "No DWG converter is configured or detected.".into(),
        CadError::Cancelled => "Loading was cancelled.".into(),
        CadError::Timeout(secs) => format!("DWG conversion timed out after {secs}s."),
        other => other.to_string(),
    }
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

    fn sample_png(w: u32, h: u32) -> Vec<u8> {
        let mut pm = tiny_skia::Pixmap::new(w, h).unwrap();
        pm.fill(tiny_skia::Color::from_rgba8(20, 60, 110, 255));
        let mut paint = tiny_skia::Paint::default();
        paint.set_color_rgba8(240, 200, 40, 255);
        let rect = tiny_skia::Rect::from_xywh(3.0, 3.0, (w / 2) as f32, (h / 2) as f32).unwrap();
        pm.fill_rect(rect, &paint, tiny_skia::Transform::identity(), None);
        pm.encode_png().unwrap()
    }

    const SAMPLE_DXF: &str = "0\nSECTION\n2\nENTITIES\n0\nLINE\n8\n0\n10\n0\n20\n0\n11\n100\n21\n0\n0\nCIRCLE\n8\n0\n10\n40\n20\n30\n40\n15\n0\nTEXT\n8\n0\n10\n10\n20\n10\n40\n4\n1\nROOM 101\n0\nENDSEC\n0\nEOF\n";

    fn decode_dims(png: &[u8]) -> (u32, u32) {
        image::ImageReader::new(Cursor::new(png))
            .with_guessed_format()
            .unwrap()
            .into_dimensions()
            .unwrap()
    }

    #[test]
    fn embedded_scan_extracts_png_and_bmp_hidden_in_junk() {
        let png = sample_png(64, 48);
        let mut junk = vec![0xABu8; 180_000];
        junk.extend_from_slice(&png);
        junk.extend_from_slice(&[0x11u8; 4096]);
        let found = embedded_preview_png(&junk).expect("embedded PNG not detected");
        assert!(found.starts_with(&PNG_SIG));
        let (w, h) = decode_dims(&found);
        assert!(w >= 32 && h >= 24 && w <= MAX_EMBEDDED_DECODE_SIDE);

        let img = image::RgbaImage::from_pixel(40, 30, image::Rgba([10, 200, 100, 255]));
        let mut bmp = Vec::new();
        image::DynamicImage::ImageRgba8(img)
            .write_to(&mut Cursor::new(&mut bmp), image::ImageFormat::Bmp)
            .unwrap();
        assert!(bmp.starts_with(b"BM"));
        let mut junk2 = vec![0u8; 5000];
        junk2.extend_from_slice(&bmp);
        junk2.extend_from_slice(&[0u8; 500]);
        let found_bmp = embedded_preview_png(&junk2).expect("embedded BMP not detected");
        assert!(found_bmp.starts_with(&PNG_SIG));

        // Pure junk (and truncated PNG) yields nothing.
        assert!(embedded_preview_png(&vec![0x5Au8; 100_000]).is_none());
        assert!(embedded_preview_png(&png[..20]).is_none());
    }

    #[test]
    fn large_dwg_uses_embedded_scan_without_converter_and_stays_fast() {
        let (tmp, paths) = temp_paths();
        let big = tmp.path().join("site-plan.dwg");
        let size = 36 * 1024 * 1024usize;
        let mut data = vec![0u8; size];
        let png = sample_png(160, 100);
        let at = size - 2 * 1024 * 1024;
        data[at..at + png.len()].copy_from_slice(&png);
        std::fs::write(&big, &data).unwrap();

        let shell_called = std::cell::Cell::new(false);
        let started = Instant::now();
        let preview = fast_preview(&big, &paths, None, &|_p| {
            shell_called.set(true);
            None
        });
        let wall_ms = started.elapsed().as_millis() as u64;
        assert_eq!(preview.source, "embedded", "vector path must be skipped for >35MiB DWG");
        assert!(!preview.vector);
        assert!(!shell_called.get());
        assert!(preview.size_bytes == size as u64);
        assert!(preview
            .data_url
            .as_deref()
            .map(|u| u.starts_with("data:image/png;base64,"))
            .unwrap_or(false));
        let limit_ms: u64 = if cfg!(debug_assertions) { 500 } else { 150 };
        assert!(
            wall_ms < limit_ms,
            "large DWG fast preview took {wall_ms}ms (reported {}ms, limit {limit_ms}ms)",
            preview.elapsed_ms
        );
        // No conversion/vector cache files were produced for the large DWG.
        assert!(!paths.preview_cache_dir.join("cad_dxf").exists());
        assert!(!paths.preview_cache_dir.join("cad_geom").exists());
    }

    #[test]
    fn small_dxf_gets_cached_vector_preview_and_dwg_missing_converter_falls_back() {
        let (tmp, paths) = temp_paths();
        let dxf = tmp.path().join("plan.dxf");
        std::fs::write(&dxf, SAMPLE_DXF).unwrap();
        let no_shell = |_p: &Path| -> Option<Vec<u8>> { None };

        let first = fast_preview(&dxf, &paths, None, &no_shell);
        assert_eq!(first.source, "vector");
        assert!(first.vector);
        let url = first.data_url.expect("vector preview data URL");
        assert!(url.starts_with("data:image/png;base64,"));
        let png = base64::engine::general_purpose::STANDARD
            .decode(url.trim_start_matches("data:image/png;base64,"))
            .unwrap();
        let (w, h) = decode_dims(&png);
        assert!(w.max(h) <= FAST_PREVIEW_LONG_SIDE);
        let sha = sha1_file(&dxf).unwrap();
        assert!(fast_view_cache_path(&paths, &sha).is_file());

        let second = fast_preview(&dxf, &paths, None, &no_shell);
        assert_eq!(second.source, "vector-cache");
        assert!(second.vector);
        assert!(second.data_url.is_some());

        // Small DWG without converter -> shell thumbnail fallback, then none.
        let dwg = tmp.path().join("small.dwg");
        std::fs::write(&dwg, b"AC1027-not-a-real-dwg").unwrap();
        let shell_png = sample_png(96, 72);
        let with_shell = fast_preview(&dwg, &paths, None, &|_p| Some(shell_png.clone()));
        assert_eq!(with_shell.source, "shell");
        assert!(!with_shell.vector);
        assert!(with_shell.data_url.is_some());
        let without_shell = fast_preview(&dwg, &paths, None, &no_shell);
        assert_eq!(without_shell.source, "none");
        assert!(without_shell.data_url.is_none());
        assert!(describe_load_error(&CadError::MissingConverter).contains("converter"));
    }
}

