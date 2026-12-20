//! Phase-4 preview & media engines: PDFium paging (strict pixel guard), EXIF
//! image preview (40 MP guard), lossy text snippets, Word fast text, cached
//! Office→PDF export, Excel Fast View paging, video metadata + ffmpeg posters
//! and Archive Browser commands. Thin adapters over `rasd-core`.

use crate::state::AppState;
use base64::Engine as _;
use image::{DynamicImage, ImageDecoder as _, ImageReader};
use pdfium_render::prelude::*;
use rasd_core::archive::{self, ArchiveExtractResult, ArchiveListing};
use rasd_core::docx::{self, WordText};
use rasd_core::excel::{self, ExcelPage};
use rasd_core::file_ops::clean_abs;
use rasd_core::media;
use serde::Serialize;
use sha2::{Digest, Sha256};
use std::io::{Cursor, Read};
use std::path::{Path, PathBuf};
use std::sync::OnceLock;
use std::time::{Duration, Instant};
use tauri::{AppHandle, Manager};

const MAX_IMAGE_PIXELS: u64 = 40_000_000;
const IMAGE_MAX_SIDE: u32 = 1600;
const PDF_MAX_PIXELS: f32 = 4_000_000.0;
const PDF_MAX_SIDE_LIMIT: u32 = 1800;
const PDF_INITIAL_MAX_SIDE: u32 = 1600;

fn err_str<E: std::fmt::Display>(e: E) -> String {
    e.to_string()
}

// ---------------------------------------------------------------------------
// Allowed-path resolution (LOG root or APP_DATA_DIR/.preview_cache only)
// ---------------------------------------------------------------------------

fn preview_cache_dir(app_data: &Path) -> PathBuf {
    app_data.join(".preview_cache")
}

fn allowed_roots(app_data: &Path, log_root: &Path) -> (PathBuf, PathBuf) {
    let cache = preview_cache_dir(app_data);
    let _ = std::fs::create_dir_all(&cache);
    let canon = |p: &Path| -> PathBuf {
        let c = std::fs::canonicalize(p).unwrap_or_else(|_| p.to_path_buf());
        let s = c.to_string_lossy().to_string();
        PathBuf::from(rasd_core::file_ops::strip_verbatim(&s))
    };
    (canon(log_root), canon(&cache))
}

fn norm_for_prefix(path: &Path) -> PathBuf {
    let text = path.to_string_lossy();
    let stripped = rasd_core::file_ops::strip_verbatim(&text);
    #[cfg(windows)]
    {
        PathBuf::from(stripped.to_lowercase())
    }
    #[cfg(not(windows))]
    {
        PathBuf::from(stripped)
    }
}

fn path_within(path: &Path, root: &Path) -> bool {
    norm_for_prefix(path).starts_with(norm_for_prefix(root))
}

/// Resolves an absolute (or LOG-relative) path and verifies it lies strictly
/// inside the LOG root or `APP_DATA_DIR/.preview_cache`.
fn resolve_allowed(raw: &str, log_root: &Path, app_data: &Path, must_exist: bool) -> Result<PathBuf, String> {
    let raw = raw.trim();
    if raw.is_empty() {
        return Err("مسار الملف فارغ — empty file path".to_string());
    }
    let candidate = if Path::new(raw).is_absolute() {
        PathBuf::from(raw)
    } else {
        log_root.join(raw)
    };
    if !candidate.exists() {
        if must_exist {
            return Err(format!("الملف غير موجود: {raw}"));
        }
        // For a not-yet-created cache output the caller must pass an existing parent.
        let abs = clean_abs(&candidate);
        let (allowed_log, allowed_cache) = allowed_roots(app_data, log_root);
        if path_within(&abs, &allowed_log) || path_within(&abs, &allowed_cache) {
            return Ok(abs);
        }
        return Err("المسار خارج المجلدات المسموحة — path outside allowed roots".to_string());
    }
    let abs = clean_abs(&candidate);
    let (allowed_log, allowed_cache) = allowed_roots(app_data, log_root);
    if !path_within(&abs, &allowed_log) && !path_within(&abs, &allowed_cache) {
        return Err("المسار خارج المجلدات المسموحة — path outside allowed roots".to_string());
    }
    if must_exist && !abs.is_file() {
        return Err(format!("ليس ملفاً: {raw}"));
    }
    Ok(abs)
}

fn sha256_hex(input: &[u8]) -> String {
    let mut hasher = Sha256::new();
    hasher.update(input);
    hex::encode(hasher.finalize())
}

fn file_signature(path: &Path) -> String {
    let meta = std::fs::metadata(path).ok();
    let size = meta.as_ref().map(|m| m.len()).unwrap_or(0);
    let mtime = meta
        .as_ref()
        .and_then(|m| m.modified().ok())
        .and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok())
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    format!("{}|{size}|{mtime}", path.to_string_lossy().to_lowercase())
}

fn ext_lower(path: &Path) -> String {
    path.extension()
        .and_then(|e| e.to_str())
        .map(|e| e.to_ascii_lowercase())
        .unwrap_or_default()
}

// ---------------------------------------------------------------------------
// DTOs
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PdfPageRender {
    /// 0-based page index actually rendered.
    pub page: u32,
    pub page_count: u32,
    pub width: u32,
    pub height: u32,
    pub data_url: String,
    pub max_side: u32,
    pub engine: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ImagePreview {
    pub width: u32,
    pub height: u32,
    pub original_width: u32,
    pub original_height: u32,
    pub data_url: String,
    pub file_name: String,
    pub format: String,
    pub bytes: usize,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct TextPreview {
    pub content: String,
    pub truncated: bool,
    pub size: u64,
    pub encoding: String,
    pub lines: usize,
    pub file_name: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct OfficePdfResult {
    pub pdf_path: String,
    pub cache_key: String,
    pub reused: bool,
    pub bytes: u64,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct VideoInfo {
    pub path: String,
    pub file_name: String,
    pub ext: String,
    pub size: u64,
    pub mime: String,
    pub streamable: bool,
}

// ---------------------------------------------------------------------------
// PDF — pdfium-render with strict pixel guard
// ---------------------------------------------------------------------------

/// `pdfium-render`'s `Pdfium` wraps `Box<dyn PdfiumLibraryBindings>` which does
/// not declare `Send + Sync` even with the `thread_safe` feature enabled. The
/// `thread_safe` bindings serialize every FFI call behind an internal mutex, so
/// sharing one instance across `spawn_blocking` workers is sound.
struct PdfiumCell(Pdfium);
unsafe impl Send for PdfiumCell {}
unsafe impl Sync for PdfiumCell {}

static PDFIUM: OnceLock<Result<PdfiumCell, String>> = OnceLock::new();

fn init_pdfium(app_data: &Path) -> Result<Pdfium, String> {
    let lib_name = if cfg!(target_os = "windows") {
        "pdfium.dll"
    } else if cfg!(target_os = "macos") {
        "libpdfium.dylib"
    } else {
        "libpdfium.so"
    };
    let mut candidates: Vec<PathBuf> = Vec::new();
    if let Ok(env_path) = std::env::var("RASD_PDFIUM_PATH") {
        let pb = PathBuf::from(env_path);
        if pb.is_dir() {
            candidates.push(pb.join(lib_name));
        } else {
            candidates.push(pb);
        }
    }
    candidates.push(app_data.join(lib_name));
    candidates.push(app_data.join("pdfium").join(lib_name));
    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            candidates.push(dir.join(lib_name));
            candidates.push(dir.join("resources").join(lib_name));
            candidates.push(dir.join("pdfium").join(lib_name));
        }
    }
    for cand in &candidates {
        if cand.is_file() {
            match Pdfium::bind_to_library(cand) {
                Ok(bindings) => return Ok(Pdfium::new(bindings)),
                Err(_) => continue,
            }
        }
    }
    if let Ok(bindings) = Pdfium::bind_to_system_library() {
        return Ok(Pdfium::new(bindings));
    }
    Err(
        "محرك PDF (pdfium) غير متوفر. ضع pdfium.dll بجانب التطبيق أو في مجلد بيانات راصد أو اضبط RASD_PDFIUM_PATH."
            .to_string(),
    )
}

fn pdfium_instance(app_data: &Path) -> Result<&'static Pdfium, String> {
    let slot = PDFIUM.get_or_init(|| init_pdfium(app_data).map(PdfiumCell));
    match slot {
        Ok(p) => Ok(&p.0),
        Err(e) => Err(e.clone()),
    }
}

fn render_pdf_page_inner(
    app_data: &Path,
    path: &Path,
    page: u32,
    max_side: Option<u32>,
) -> Result<PdfPageRender, String> {
    let side = max_side
        .unwrap_or(PDF_INITIAL_MAX_SIDE)
        .clamp(200, PDF_MAX_SIDE_LIMIT);
    let pdfium = pdfium_instance(app_data)?;
    let doc = pdfium
        .load_pdf_from_file(path, None)
        .map_err(|e| format!("تعذر فتح ملف PDF: {e}"))?;
    let pages = doc.pages();
    let count = pages.len();
    if count == 0 {
        return Err("ملف PDF لا يحتوي على صفحات.".to_string());
    }
    let index = (page.min(u16::MAX as u32) as u16).min(count.saturating_sub(1));
    let pdf_page = pages
        .get(index)
        .map_err(|e| format!("تعذر قراءة الصفحة: {e}"))?;
    let w = pdf_page.width().value;
    let h = pdf_page.height().value;
    if !(w.is_finite() && h.is_finite()) || w <= 0.0 || h <= 0.0 {
        return Err("أبعاد صفحة PDF غير صالحة.".to_string());
    }
    // Fit the longest side to `side`, then enforce the 4 MP total-pixel guard.
    let scale = (side as f32) / w.max(h);
    let mut tw = (w * scale).round().max(1.0);
    let mut th = (h * scale).round().max(1.0);
    if tw * th > PDF_MAX_PIXELS {
        let f = (PDF_MAX_PIXELS / (tw * th)).sqrt();
        tw = (tw * f).floor().max(1.0);
        th = (th * f).floor().max(1.0);
    }
    let cfg = PdfRenderConfig::new().set_target_size(tw as Pixels, th as Pixels);
    let bitmap = pdf_page
        .render_with_config(&cfg)
        .map_err(|e| format!("تعذر عرض الصفحة: {e}"))?;
    let bw = bitmap.width();
    let bh = bitmap.height();
    if bw == 0 || bh == 0 {
        return Err("فشل عرض الصفحة (أبعاد فارغة).".to_string());
    }
    if bw as u64 * bh as u64 > MAX_IMAGE_PIXELS {
        return Err("تم رفض العرض: حجم الصورة الناتجة يتجاوز الحد الآمن.".to_string());
    }
    let rgba = bitmap.as_rgba_bytes();
    let img = image::RgbaImage::from_raw(bw as u32, bh as u32, rgba)
        .ok_or_else(|| "فشل تجهيز بيانات الصورة.".to_string())?;
    let mut png: Vec<u8> = Vec::new();
    DynamicImage::ImageRgba8(img)
        .write_to(&mut Cursor::new(&mut png), image::ImageFormat::Png)
        .map_err(|e| format!("تعذر ترميز الصفحة: {e}"))?;
    let data_url = format!(
        "data:image/png;base64,{}",
        base64::engine::general_purpose::STANDARD.encode(&png)
    );
    Ok(PdfPageRender {
        page: index as u32,
        page_count: count as u32,
        width: bw as u32,
        height: bh as u32,
        data_url,
        max_side: side,
        engine: "pdfium".to_string(),
    })
}

/// Returns the real PDF page count via pdfium (`Err` when pdfium is unavailable
/// or the PDF cannot be opened).
pub(crate) fn pdf_page_count(app_data: &Path, path: &Path) -> Result<u32, String> {
    let pdfium = pdfium_instance(app_data)?;
    let doc = pdfium
        .load_pdf_from_file(path, None)
        .map_err(|e| format!("Cannot open PDF: {e}"))?;
    let count = doc.pages().len();
    if count == 0 {
        return Err("PDF has no pages".into());
    }
    Ok(count as u32)
}

/// Renders a 1-based PDF page to PNG bytes at up to `max_side` pixels.
/// Returns `(page_count, png_bytes)`.
pub(crate) fn pdf_page_png(
    app_data: &Path,
    path: &Path,
    page: u32,
    max_side: Option<u32>,
) -> Result<(u32, Vec<u8>), String> {
    let rendered = render_pdf_page_inner(app_data, path, page.saturating_sub(1), max_side)?;
    let encoded = rendered.data_url.rsplit(',').next().unwrap_or("");
    let png = base64::engine::general_purpose::STANDARD
        .decode(encoded)
        .map_err(|e| format!("decode rendered PNG: {e}"))?;
    Ok((rendered.page_count, png))
}

#[tauri::command]
pub async fn preview_pdf_page(
    app: AppHandle,
    path: String,
    page: u32,
    max_side: Option<u32>,
) -> Result<PdfPageRender, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<AppState>();
        let log_root = state.log_root();
        let app_data = state.paths.app_data_dir.clone();
        let abs = resolve_allowed(&path, &log_root, &app_data, true)?;
        render_pdf_page_inner(&app_data, &abs, page, max_side)
    })
    .await
    .map_err(err_str)?
}

// ---------------------------------------------------------------------------
// Images — EXIF auto-orient, 40 MP guard, 1600 px downscale
// ---------------------------------------------------------------------------

fn encode_data_url(bytes: &[u8], mime: &str) -> String {
    format!(
        "data:{mime};base64,{}",
        base64::engine::general_purpose::STANDARD.encode(bytes)
    )
}

fn preview_image_inner(path: &Path) -> Result<ImagePreview, String> {
    let ext = ext_lower(path);
    let file_name = path
        .file_name()
        .map(|n| n.to_string_lossy().to_string())
        .unwrap_or_default();
    let raw_len = std::fs::metadata(path).map(|m| m.len()).unwrap_or(0);

    // SVG (vector) — served as a data URL directly.
    if ext == "svg" {
        if raw_len > 8 * 1024 * 1024 {
            return Err("ملف SVG أكبر من الحد المسموح (8MB).".to_string());
        }
        let bytes = std::fs::read(path).map_err(err_str)?;
        let data_url = encode_data_url(&bytes, "image/svg+xml");
        return Ok(ImagePreview {
            width: 0,
            height: 0,
            original_width: 0,
            original_height: 0,
            data_url,
            file_name,
            format: "svg".to_string(),
            bytes: bytes.len(),
        });
    }
    // ICO — raw data URL (image crate is built without the ico feature).
    if ext == "ico" {
        if raw_len > 4 * 1024 * 1024 {
            return Err("ملف الأيقونة أكبر من الحد المسموح.".to_string());
        }
        let bytes = std::fs::read(path).map_err(err_str)?;
        let data_url = encode_data_url(&bytes, "image/x-icon");
        return Ok(ImagePreview {
            width: 0,
            height: 0,
            original_width: 0,
            original_height: 0,
            data_url,
            file_name,
            format: "ico".to_string(),
            bytes: bytes.len(),
        });
    }

    let (ow, oh) = image::image_dimensions(path).map_err(|e| format!("تعذر قراءة الصورة: {e}"))?;
    if ow == 0 || oh == 0 {
        return Err("أبعاد الصورة غير صالحة.".to_string());
    }
    if ow as u64 * oh as u64 > MAX_IMAGE_PIXELS {
        return Err(format!(
            "الصورة كبيرة جداً ({ow}×{oh} = {:.1} ميجابكسل). الحد الآمن 40 ميجابكسل.",
            (ow as f64 * oh as f64) / 1_000_000.0
        ));
    }
    let reader = ImageReader::open(path)
        .map_err(|e| format!("تعذر فتح الصورة: {e}"))?
        .with_guessed_format()
        .map_err(|e| format!("تعذر تحديد صيغة الصورة: {e}"))?;
    let fmt_name = reader
        .format()
        .and_then(|f| f.extensions_str().first().copied())
        .unwrap_or(ext.as_str())
        .to_lowercase();
    let mut decoder = reader
        .into_decoder()
        .map_err(|e| format!("تعذر فك ترميز الصورة: {e}"))?;
    let orientation = decoder.orientation().unwrap_or(image::metadata::Orientation::NoTransforms);
    let mut img = DynamicImage::from_decoder(decoder)
        .map_err(|e| format!("تعذر فك ترميز الصورة: {e}"))?;
    img.apply_orientation(orientation);
    let (ow2, oh2) = (img.width(), img.height());
    if ow2 == 0 || oh2 == 0 {
        return Err("الصورة فارغة.".to_string());
    }
    if ow2.max(oh2) > IMAGE_MAX_SIDE {
        img = img.resize(IMAGE_MAX_SIDE, IMAGE_MAX_SIDE, image::imageops::FilterType::Lanczos3);
    }
    let (w, h) = (img.width(), img.height());
    let mut out: Vec<u8> = Vec::new();
    let is_jpeg_src = matches!(ext.as_str(), "jpg" | "jpeg");
    let out_mime = if is_jpeg_src {
        let mut enc = image::codecs::jpeg::JpegEncoder::new_with_quality(&mut out, 86);
        enc.encode_image(&img)
            .map_err(|e| format!("تعذر ترميز الصورة: {e}"))?;
        "image/jpeg"
    } else {
        img.write_to(&mut Cursor::new(&mut out), image::ImageFormat::Png)
            .map_err(|e| format!("تعذر ترميز الصورة: {e}"))?;
        "image/png"
    };
    let data_url = encode_data_url(&out, out_mime);
    Ok(ImagePreview {
        width: w,
        height: h,
        original_width: ow,
        original_height: oh,
        data_url,
        file_name,
        format: fmt_name,
        bytes: out.len(),
    })
}

#[tauri::command]
pub async fn preview_image(app: AppHandle, path: String) -> Result<ImagePreview, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<AppState>();
        let log_root = state.log_root();
        let app_data = state.paths.app_data_dir.clone();
        let abs = resolve_allowed(&path, &log_root, &app_data, true)?;
        preview_image_inner(&abs)
    })
    .await
    .map_err(err_str)?
}

// ---------------------------------------------------------------------------
// Text / Code snippets — lossy decode with a byte cap
// ---------------------------------------------------------------------------

const TEXT_DEFAULT_CAP: usize = 700_000;

fn preview_text_inner(path: &Path, cap: usize) -> Result<TextPreview, String> {
    let cap = cap.clamp(1024, 2_000_000);
    let size = std::fs::metadata(path).map(|m| m.len()).unwrap_or(0);
    if size == 0 {
        return Ok(TextPreview {
            content: String::new(),
            truncated: false,
            size: 0,
            encoding: "utf-8".to_string(),
            lines: 0,
            file_name: path.file_name().map(|n| n.to_string_lossy().to_string()).unwrap_or_default(),
        });
    }
    let file = std::fs::File::open(path).map_err(|e| format!("تعذر فتح الملف: {e}"))?;
    let mut buf: Vec<u8> = Vec::with_capacity(cap.min(size as usize) + 1);
    file.take(cap as u64 + 1)
        .read_to_end(&mut buf)
        .map_err(|e| format!("تعذر قراءة الملف: {e}"))?;
    let truncated = buf.len() > cap;
    if truncated {
        buf.truncate(cap);
    }
    let (content, encoding) = if buf.starts_with(&[0xFF, 0xFE]) {
        let (s, _, _) = encoding_rs::UTF_16LE.decode(&buf[2..]);
        (s.into_owned(), "utf-16le")
    } else if buf.starts_with(&[0xFE, 0xFF]) {
        let (s, _, _) = encoding_rs::UTF_16BE.decode(&buf[2..]);
        (s.into_owned(), "utf-16be")
    } else if buf.starts_with(&[0xEF, 0xBB, 0xBF]) {
        (String::from_utf8_lossy(&buf[3..]).into_owned(), "utf-8-bom")
    } else if let Ok(s) = std::str::from_utf8(&buf) {
        (s.to_string(), "utf-8")
    } else {
        (String::from_utf8_lossy(&buf).into_owned(), "utf-8-lossy")
    };
    let lines = content.lines().count();
    Ok(TextPreview {
        content,
        truncated,
        size,
        encoding: encoding.to_string(),
        lines,
        file_name: path
            .file_name()
            .map(|n| n.to_string_lossy().to_string())
            .unwrap_or_default(),
    })
}

#[tauri::command]
pub async fn preview_text(
    app: AppHandle,
    path: String,
    max_bytes: Option<u64>,
) -> Result<TextPreview, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<AppState>();
        let log_root = state.log_root();
        let app_data = state.paths.app_data_dir.clone();
        let abs = resolve_allowed(&path, &log_root, &app_data, true)?;
        let cap = max_bytes
            .map(|v| v as usize)
            .unwrap_or(TEXT_DEFAULT_CAP);
        preview_text_inner(&abs, cap)
    })
    .await
    .map_err(err_str)?
}

// ---------------------------------------------------------------------------
// Word — Fast Text Mode (docx / rtf); `.doc` needs Native Visual Mode
// ---------------------------------------------------------------------------

#[tauri::command]
pub async fn preview_word_text(app: AppHandle, path: String) -> Result<WordText, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<AppState>();
        let log_root = state.log_root();
        let app_data = state.paths.app_data_dir.clone();
        let abs = resolve_allowed(&path, &log_root, &app_data, true)?;
        let ext = ext_lower(&abs);
        match ext.as_str() {
            "docx" => docx::read_docx_text(&abs).map_err(err_str),
            "rtf" => docx::read_rtf_text(&abs).map_err(err_str),
            "doc" | "odt" => Err(
                "صيغة .doc القديمة لا تدعم النص السريع — استخدم العرض المرئي (Word/Office)."
                    .to_string(),
            ),
            other => Err(format!("صيغة Word غير مدعومة للنص السريع: .{other}")),
        }
    })
    .await
    .map_err(err_str)?
}

// ---------------------------------------------------------------------------
// Office → PDF (Native Visual Mode) with persistent cache
// ---------------------------------------------------------------------------

#[tauri::command]
pub async fn export_office_pdf(app: AppHandle, path: String) -> Result<OfficePdfResult, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<AppState>();
        let log_root = state.log_root();
        let app_data = state.paths.app_data_dir.clone();
        let abs = resolve_allowed(&path, &log_root, &app_data, true)?;
        let key = sha256_hex(format!("{}|office", file_signature(&abs)).as_bytes());
        let dir = preview_cache_dir(&app_data).join("office_pdf");
        std::fs::create_dir_all(&dir).map_err(err_str)?;
        let cache_path = dir.join(format!("{key}.pdf"));
        if let Ok(meta) = std::fs::metadata(&cache_path) {
            if meta.is_file() && meta.len() > 64 {
                return Ok(OfficePdfResult {
                    pdf_path: cache_path.to_string_lossy().to_string(),
                    cache_key: key,
                    reused: true,
                    bytes: meta.len(),
                });
            }
        }
        let tmp = dir.join(format!("{key}.{}.tmp.pdf", std::process::id()));
        let _ = std::fs::remove_file(&tmp);
        state
            .platform
            .export_office_to_pdf(&abs, &tmp)
            .map_err(|e| format!("تعذر التحويل إلى PDF عبر Office/LibreOffice: {e}"))?;
        let len = std::fs::metadata(&tmp)
            .map(|m| m.len())
            .map_err(|_| "لم يُنتج Office/LibreOffice ملف PDF.".to_string())?;
        if len <= 64 {
            let _ = std::fs::remove_file(&tmp);
            return Err("ملف PDF الناتج فارغ أو غير صالح.".to_string());
        }
        let _ = std::fs::remove_file(&cache_path);
        std::fs::rename(&tmp, &cache_path).map_err(|e| {
            let _ = std::fs::remove_file(&tmp);
            format!("تعذر حفظ PDF في الذاكرة المؤقتة: {e}")
        })?;
        Ok(OfficePdfResult {
            pdf_path: cache_path.to_string_lossy().to_string(),
            cache_key: key,
            reused: false,
            bytes: len,
        })
    })
    .await
    .map_err(err_str)?
}

// ---------------------------------------------------------------------------
// Excel Fast View paging
// ---------------------------------------------------------------------------

#[tauri::command]
pub async fn excel_page(
    app: AppHandle,
    path: String,
    sheet: Option<String>,
    start_row: u32,
    row_count: u32,
) -> Result<ExcelPage, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<AppState>();
        let log_root = state.log_root();
        let app_data = state.paths.app_data_dir.clone();
        let abs = resolve_allowed(&path, &log_root, &app_data, true)?;
        excel::read_excel_page(&abs, sheet.as_deref(), start_row, row_count).map_err(err_str)
    })
    .await
    .map_err(err_str)?
}

// ---------------------------------------------------------------------------
// Video metadata + ffmpeg poster extraction
// ---------------------------------------------------------------------------

#[tauri::command]
pub fn video_info(app: AppHandle, path: String) -> Result<VideoInfo, String> {
    let state = app.state::<AppState>();
    let log_root = state.log_root();
    let app_data = state.paths.app_data_dir.clone();
    let abs = resolve_allowed(&path, &log_root, &app_data, true)?;
    let meta = std::fs::metadata(&abs).map_err(err_str)?;
    let ext = ext_lower(&abs);
    Ok(VideoInfo {
        file_name: abs
            .file_name()
            .map(|n| n.to_string_lossy().to_string())
            .unwrap_or_default(),
        mime: media::media_mime_for(&abs).to_string(),
        streamable: media::is_streamable_video(&abs),
        size: meta.len(),
        ext,
        path: abs.to_string_lossy().to_string(),
    })
}

fn find_ffmpeg() -> Option<PathBuf> {
    if let Ok(p) = std::env::var("RASD_FFMPEG_PATH") {
        let pb = PathBuf::from(p);
        if pb.is_file() {
            return Some(pb);
        }
    }
    let names: Vec<&str> = if cfg!(windows) {
        vec!["ffmpeg.exe", "ffmpeg"]
    } else {
        vec!["ffmpeg"]
    };
    let path_var = std::env::var_os("PATH")?;
    for dir in std::env::split_paths(&path_var) {
        for name in &names {
            let cand = dir.join(name);
            if cand.is_file() {
                return Some(cand);
            }
        }
    }
    None
}

fn run_ffmpeg_frame(ffmpeg: &Path, input: &Path, output: &Path, seek: Option<&str>) -> bool {
    let mut cmd = std::process::Command::new(ffmpeg);
    cmd.arg("-hide_banner").arg("-loglevel").arg("error").arg("-y");
    if let Some(s) = seek {
        cmd.arg("-ss").arg(s);
    }
    cmd.arg("-i")
        .arg(input)
        .arg("-frames:v")
        .arg("1")
        .arg("-vf")
        .arg("scale=640:-2:force_original_aspect_ratio=decrease")
        .arg("-q:v")
        .arg("4")
        .arg(output)
        .stdin(std::process::Stdio::null())
        .stdout(std::process::Stdio::null())
        .stderr(std::process::Stdio::null());
    rasd_core::configure_hidden_command(&mut cmd);
    let Ok(mut child) = cmd.spawn() else {
        return false;
    };
    let started = Instant::now();
    loop {
        match child.try_wait() {
            Ok(Some(status)) => {
                return status.success()
                    && std::fs::metadata(output).map(|m| m.len() > 0).unwrap_or(false);
            }
            Ok(None) => {
                if started.elapsed() > Duration::from_secs(20) {
                    let _ = child.kill();
                    let _ = child.wait();
                    return false;
                }
                std::thread::sleep(Duration::from_millis(80));
            }
            Err(_) => {
                let _ = child.kill();
                let _ = child.wait();
                return false;
            }
        }
    }
}

/// Extracts a cached video poster via `ffmpeg` (if installed) and returns the
/// cached file name (served at `rasd-media:///poster/<file>`), or `None` when
/// ffmpeg is unavailable or extraction fails.
#[tauri::command]
pub async fn extract_video_poster(app: AppHandle, path: String) -> Result<Option<String>, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<AppState>();
        let log_root = state.log_root();
        let app_data = state.paths.app_data_dir.clone();
        let abs = resolve_allowed(&path, &log_root, &app_data, true)?;
        let dir = preview_cache_dir(&app_data).join("video_posters");
        std::fs::create_dir_all(&dir).map_err(err_str)?;
        let key = sha256_hex(format!("{}|poster_v1", file_signature(&abs)).as_bytes());
        let out = dir.join(format!("{key}.jpg"));
        if std::fs::metadata(&out).map(|m| m.len() > 0).unwrap_or(false) {
            return Ok(Some(format!("{key}.jpg")));
        }
        let Some(ffmpeg) = find_ffmpeg() else {
            return Ok(None);
        };
        let tmp = dir.join(format!("{key}.{}.tmp.jpg", std::process::id()));
        let _ = std::fs::remove_file(&tmp);
        let ok = run_ffmpeg_frame(&ffmpeg, &abs, &tmp, Some("1")) || {
            let _ = std::fs::remove_file(&tmp);
            run_ffmpeg_frame(&ffmpeg, &abs, &tmp, None)
        };
        if !ok {
            let _ = std::fs::remove_file(&tmp);
            return Ok(None);
        }
        let _ = std::fs::remove_file(&out);
        if std::fs::rename(&tmp, &out).is_err() {
            let _ = std::fs::remove_file(&tmp);
            return Ok(None);
        }
        Ok(Some(format!("{key}.jpg")))
    })
    .await
    .map_err(err_str)?
}

// ---------------------------------------------------------------------------
// Archive Browser — list + extract into APP_DATA_DIR/.preview_cache/archive_temp
// ---------------------------------------------------------------------------

fn archive_stem(path: &Path) -> String {
    let raw = path
        .file_stem()
        .map(|n| n.to_string_lossy().to_string())
        .unwrap_or_default();
    let cleaned: String = raw
        .chars()
        .map(|c| if c.is_ascii_alphanumeric() || c == '-' || c == '_' { c } else { '_' })
        .take(32)
        .collect();
    if cleaned.is_empty() {
        "archive".to_string()
    } else {
        cleaned
    }
}

#[tauri::command]
pub async fn archive_list(
    app: AppHandle,
    path: String,
    password: Option<String>,
) -> Result<ArchiveListing, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<AppState>();
        let log_root = state.log_root();
        let app_data = state.paths.app_data_dir.clone();
        let abs = resolve_allowed(&path, &log_root, &app_data, true)?;
        archive::list_archive(&abs, password.as_deref()).map_err(err_str)
    })
    .await
    .map_err(err_str)?
}

/// Extracts `entries` (or the whole archive when `None` / empty) into a
/// deterministic temp directory below `.preview_cache/archive_temp` (never in LOG).
/// Every entry passes the core Zip-Slip guard.
#[tauri::command]
pub async fn archive_extract(
    app: AppHandle,
    path: String,
    entries: Option<Vec<String>>,
    password: Option<String>,
) -> Result<ArchiveExtractResult, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<AppState>();
        let log_root = state.log_root();
        let app_data = state.paths.app_data_dir.clone();
        let abs = resolve_allowed(&path, &log_root, &app_data, true)?;
        let wanted: Vec<String> = entries.unwrap_or_default();
        let key_material = format!(
            "{}|extract_v1|{}",
            file_signature(&abs),
            wanted.join("\n")
        );
        let hash = sha256_hex(key_material.as_bytes());
        let (_, allowed_cache) = allowed_roots(&app_data, &log_root);
        let cache_root = allowed_cache.join("archive_temp");
        let dest = cache_root.join(format!("{}-{}", archive_stem(&abs), &hash[..16]));
        // Defense in depth: the destination itself must stay inside the cache root.
        if !path_within(&dest, &cache_root) {
            return Err("مسار استخراج غير آمن.".to_string());
        }
        if dest.exists() {
            std::fs::remove_dir_all(&dest)
                .map_err(|e| format!("تعذر تهيئة مجلد الاستخراج المؤقت: {e}"))?;
        }
        std::fs::create_dir_all(&dest).map_err(err_str)?;
        archive::extract_entries(&abs, &dest, &wanted, password.as_deref()).map_err(err_str)
    })
    .await
    .map_err(err_str)?
}
