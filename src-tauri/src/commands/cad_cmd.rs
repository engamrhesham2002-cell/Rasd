//! Phase-5 CAD engine commands: standalone viewer lifecycle, binary viewport
//! streaming, OSNAP, persistent markups, Vector PDF / Ultra-HD PNG export,
//! printing, converter discovery/picker and adaptive prewarm status.
//!
//! All heavy work runs on Tauri's thread pool (`#[tauri::command(async)]`) so
//! conversions and large exports never block the UI thread.

use crate::cad_window::{
    self, CadOpenViewerResult, CadWindowContext,
};
use crate::prewarmer::{self, PrewarmStatus};
use crate::state::AppState;
use rasd_core::cad::converter::{
    converter_status, set_converter_path, sha1_file, ConverterStatus,
};
use rasd_core::cad::export::{export_pdf, export_png};
use rasd_core::cad::markups::{clear_markups, load_markups, save_markups, CadMarkup};
use rasd_core::cad::model::{
    CadConverterMissingDto, CadExportResult, CadLoadState, ExportOptions, SnapRequest, SnapResult,
    ViewportRequest, WorldBounds,
};
use rasd_core::cad::osnap::osnap_nearest_point;
use rasd_core::cad::preview::{describe_load_error, fast_preview, FastPreview};
use rasd_core::cad::qs::{
    build_block_schedule, export_qs_schedule, match_drawing_legend, pick_block, select_similar,
    space_images_dto, BlockScheduleRequest, BlockScheduleResult, CadSpaceImageDto,
    LegendMatchResult, PickBlockRequest, PickedBlockDto, QsExportRequest, SelectSimilarRequest,
    SelectSimilarResult,
};
use rasd_core::cad::{clear_document_cache, load_document, viewport_buffer, CadError};
use std::path::Path;
use std::sync::Arc;
use tauri::ipc::Response;
use tauri::State;

fn err_str<E: std::fmt::Display>(e: E) -> String {
    e.to_string()
}

// ---------------------------------------------------------------------------
// Window lifecycle
// ---------------------------------------------------------------------------

#[tauri::command]
pub fn cad_window_context(
    window: tauri::WebviewWindow,
    state: State<'_, AppState>,
) -> Option<CadWindowContext> {
    cad_window::context_for(&window, &state)
}

#[tauri::command]
pub async fn cad_open_viewer(
    app: tauri::AppHandle,
    path: String,
) -> Result<CadOpenViewerResult, String> {
    use tauri::Manager;
    // IMPORTANT (Tauri v2 Windows): WebviewWindowBuilder::build() MUST NOT run
    // on the main Win32 UI thread or WebView2 initialization deadlocks into a
    // blank white window.
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<AppState>();
        cad_window::open_viewer(&app, &state, &path)
    })
    .await
    .map_err(|e| format!("failed to spawn CAD viewer window: {e}"))?
}

#[tauri::command(async)]
pub fn cad_close_viewer(window: tauri::WebviewWindow) -> Result<(), String> {
    cad_window::close_viewer(&window)
}

// ---------------------------------------------------------------------------
// Load / cache
// ---------------------------------------------------------------------------

fn missing_converter_dto(
    canonical: &Path,
    state: &AppState,
    detected: Option<std::path::PathBuf>,
) -> CadConverterMissingDto {
    let name = canonical
        .file_name()
        .map(|n| n.to_string_lossy().to_string())
        .unwrap_or_else(|| "drawing".to_string());
    let size_bytes = std::fs::metadata(canonical).map(|m| m.len()).unwrap_or(0);
    let platform = state.platform.clone();
    let thumb = fast_preview(canonical, &state.paths, detected.clone(), &|p| {
        platform.shell_thumbnail_png(p, 512).ok()
    });
    let status = converter_status(&state.paths, detected);
    CadConverterMissingDto {
        path: cad_window::display_path(canonical),
        name,
        size_bytes,
        thumbnail_data_url: thumb.data_url,
        configured_path: status.configured_path,
        detected_path: status.detected_path,
    }
}

fn load_state_inner(
    raw_path: &str,
    state: &AppState,
    window_label: &str,
    force_reload: bool,
) -> Result<CadLoadState, String> {
    cad_window::purge_stale_cad_tmp(&state.paths.preview_cache_dir);
    let canonical = cad_window::normalize_input(raw_path)?;
    let detected = state.platform.find_dwg_converter();
    match load_document(&canonical, &state.paths, detected.clone(), force_reload) {
        Ok(doc) => {
            let mut dto = doc.to_dto();
            dto.path = cad_window::display_path(&doc.path);
            let arc = Arc::new(doc);
            cad_window::store_loaded_doc(state, window_label, arc)?;
            Ok(CadLoadState::Ready { document: dto })
        }
        Err(CadError::MissingConverter) => {
            cad_window::clear_window_sha(state, window_label);
            Ok(CadLoadState::ConverterMissing {
                missing: missing_converter_dto(&canonical, state, detected),
            })
        }
        Err(e) => {
            cad_window::clear_window_sha(state, window_label);
            Err(describe_load_error(&e))
        }
    }
}

#[tauri::command(async)]
pub fn cad_load_document(
    window: tauri::WebviewWindow,
    state: State<'_, AppState>,
    path: String,
    force_reload: Option<bool>,
) -> Result<CadLoadState, String> {
    load_state_inner(
        &path,
        &state,
        window.label(),
        force_reload.unwrap_or(false),
    )
}

#[tauri::command(async)]
pub fn cad_clear_cache_reload(
    window: tauri::WebviewWindow,
    state: State<'_, AppState>,
    path: String,
) -> Result<CadLoadState, String> {
    let canonical = cad_window::normalize_input(&path)?;
    let sha = sha1_file(&canonical).map_err(err_str)?;
    cad_window::clear_window_sha(&state, window.label());
    cad_window::drop_doc_by_sha(&state, &sha);
    let _ = clear_document_cache(&state.paths, &sha);
    load_state_inner(&path, &state, window.label(), true)
}

// ---------------------------------------------------------------------------
// Viewport stream + OSNAP
// ---------------------------------------------------------------------------

#[tauri::command(async)]
pub fn cad_viewport_buffer(
    state: State<'_, AppState>,
    sha1: String,
    req: ViewportRequest,
) -> Result<Response, String> {
    let doc = cad_window::get_doc(&state, &sha1)?;
    let bytes = viewport_buffer(&doc, &req);
    Ok(Response::new(bytes))
}

#[tauri::command(async)]
pub fn cad_osnap(
    state: State<'_, AppState>,
    sha1: String,
    req: SnapRequest,
) -> Result<Option<SnapResult>, String> {
    let doc = cad_window::get_doc(&state, &sha1)?;
    Ok(osnap_nearest_point(&doc, &req))
}

// ---------------------------------------------------------------------------
// Block QS, Select Similar, Auto-Legend & Space Raster Images
// ---------------------------------------------------------------------------

#[tauri::command(async)]
pub fn cad_pick_block(
    state: State<'_, AppState>,
    sha1: String,
    req: PickBlockRequest,
) -> Result<Option<PickedBlockDto>, String> {
    let doc = cad_window::get_doc(&state, &sha1)?;
    Ok(pick_block(&doc, &req))
}

#[tauri::command(async)]
pub fn cad_select_similar(
    state: State<'_, AppState>,
    sha1: String,
    req: SelectSimilarRequest,
) -> Result<SelectSimilarResult, String> {
    let doc = cad_window::get_doc(&state, &sha1)?;
    Ok(select_similar(&doc, &req))
}

#[tauri::command(async)]
pub fn cad_block_schedule(
    state: State<'_, AppState>,
    sha1: String,
    req: BlockScheduleRequest,
) -> Result<BlockScheduleResult, String> {
    let doc = cad_window::get_doc(&state, &sha1)?;
    Ok(build_block_schedule(&doc, &req))
}

#[tauri::command(async)]
pub fn cad_match_legend(
    state: State<'_, AppState>,
    sha1: String,
    visible_layers: Option<Vec<String>>,
) -> Result<LegendMatchResult, String> {
    let doc = cad_window::get_doc(&state, &sha1)?;
    Ok(match_drawing_legend(&doc, visible_layers.as_ref()))
}

#[tauri::command(async)]
pub fn cad_export_qs_schedule(
    state: State<'_, AppState>,
    sha1: String,
    req: QsExportRequest,
) -> Result<CadExportResult, String> {
    let doc = cad_window::get_doc(&state, &sha1)?;
    let mut result = export_qs_schedule(&doc, &req, &state.paths).map_err(err_str)?;
    result.path = cad_window::display_path(Path::new(&result.path));
    Ok(result)
}

#[tauri::command(async)]
pub fn cad_space_images(
    state: State<'_, AppState>,
    sha1: String,
    space: Option<String>,
    visible_layers: Option<Vec<String>>,
) -> Result<Vec<CadSpaceImageDto>, String> {
    let doc = cad_window::get_doc(&state, &sha1)?;
    Ok(space_images_dto(&doc, space.as_deref(), visible_layers.as_ref()))
}

// ---------------------------------------------------------------------------
// Persistent markups
// ---------------------------------------------------------------------------

#[tauri::command(async)]
pub fn cad_load_markups(
    state: State<'_, AppState>,
    sha1: String,
) -> Result<Vec<CadMarkup>, String> {
    load_markups(&state.paths, &sha1).map_err(err_str)
}

#[tauri::command(async)]
pub fn cad_save_markups(
    state: State<'_, AppState>,
    sha1: String,
    default_space: String,
    markups: Vec<CadMarkup>,
) -> Result<Vec<CadMarkup>, String> {
    let space = if default_space.trim().is_empty() {
        "Model".to_string()
    } else {
        default_space
    };
    save_markups(&state.paths, &sha1, &space, markups).map_err(err_str)
}

#[tauri::command(async)]
pub fn cad_clear_markups(state: State<'_, AppState>, sha1: String) -> Result<bool, String> {
    clear_markups(&state.paths, &sha1).map_err(err_str)
}

// ---------------------------------------------------------------------------
// Exports / print / open in AutoCAD
// ---------------------------------------------------------------------------

/// Normalizes explicit Window-Crop `extents` (swapping reversed drag corners
/// `min > max`) and rejects non-finite or zero-area crop windows explicitly.
fn normalize_export_options(mut options: ExportOptions) -> Result<ExportOptions, String> {
    if let Some(ext) = options.extents.take() {
        if !(ext.min_x.is_finite()
            && ext.min_y.is_finite()
            && ext.max_x.is_finite()
            && ext.max_y.is_finite())
        {
            return Err("Invalid crop window bounds (non-finite coordinates).".to_string());
        }
        let min_x = ext.min_x.min(ext.max_x);
        let max_x = ext.min_x.max(ext.max_x);
        let min_y = ext.min_y.min(ext.max_y);
        let max_y = ext.min_y.max(ext.max_y);
        if (max_x - min_x) <= 1e-9 || (max_y - min_y) <= 1e-9 {
            return Err("Crop window is too small; drag a wider area to export.".to_string());
        }
        options.extents = Some(WorldBounds {
            min_x,
            min_y,
            max_x,
            max_y,
        });
    }
    Ok(options)
}

#[tauri::command(async)]
pub fn cad_export_pdf(
    state: State<'_, AppState>,
    sha1: String,
    options: ExportOptions,
) -> Result<CadExportResult, String> {
    let options = normalize_export_options(options)?;
    let doc = cad_window::get_doc(&state, &sha1)?;
    let mut result = export_pdf(&doc, &options, &state.paths).map_err(err_str)?;
    result.path = cad_window::display_path(Path::new(&result.path));
    Ok(result)
}

#[tauri::command(async)]
pub fn cad_export_png(
    state: State<'_, AppState>,
    sha1: String,
    options: ExportOptions,
) -> Result<CadExportResult, String> {
    let options = normalize_export_options(options)?;
    let doc = cad_window::get_doc(&state, &sha1)?;
    let mut result = export_png(&doc, &options, &state.paths).map_err(err_str)?;
    result.path = cad_window::display_path(Path::new(&result.path));
    Ok(result)
}

#[tauri::command(async)]
pub fn cad_print(
    state: State<'_, AppState>,
    sha1: String,
    options: ExportOptions,
) -> Result<CadExportResult, String> {
    let _busy = crate::state::BusyGuard::enter(&state.active_prints);
    let options = normalize_export_options(options)?;
    let doc = cad_window::get_doc(&state, &sha1)?;
    let mut result = export_pdf(&doc, &options, &state.paths).map_err(err_str)?;
    state
        .platform
        .print_file(Path::new(&result.path))
        .map_err(err_str)?;
    result.path = cad_window::display_path(Path::new(&result.path));
    Ok(result)
}

#[tauri::command(async)]
pub fn cad_open_in_autocad(state: State<'_, AppState>, path: String) -> Result<(), String> {
    let canonical = cad_window::normalize_input(&path)?;
    state
        .platform
        .open_external(&cad_window::display_path(&canonical))
        .map_err(err_str)
}

// ---------------------------------------------------------------------------
// Converter discovery / picker
// ---------------------------------------------------------------------------

#[tauri::command(async)]
pub fn cad_converter_status(state: State<'_, AppState>) -> ConverterStatus {
    let detected = state.platform.find_dwg_converter();
    converter_status(&state.paths, detected)
}

#[tauri::command(async)]
pub fn cad_set_converter_path(
    state: State<'_, AppState>,
    path: String,
) -> Result<ConverterStatus, String> {
    set_converter_path(&state.paths, &path).map_err(err_str)?;
    state
        .cad_prewarm_wake
        .store(true, std::sync::atomic::Ordering::SeqCst);
    let detected = state.platform.find_dwg_converter();
    Ok(converter_status(&state.paths, detected))
}

#[tauri::command(async)]
pub fn cad_fast_preview(
    state: State<'_, AppState>,
    path: String,
) -> Result<FastPreview, String> {
    let canonical = cad_window::normalize_input(&path)?;
    let detected = state.platform.find_dwg_converter();
    let platform = state.platform.clone();
    let preview = fast_preview(&canonical, &state.paths, detected, &|p| {
        platform.shell_thumbnail_png(p, 512).ok()
    });
    Ok(preview)
}

// ---------------------------------------------------------------------------
// Adaptive prewarmer status / mode
// ---------------------------------------------------------------------------

#[tauri::command]
pub fn cad_prewarm_status(state: State<'_, AppState>) -> PrewarmStatus {
    state
        .cad_prewarm_status
        .lock()
        .map(|g| g.clone())
        .unwrap_or_default()
}

#[tauri::command]
pub fn cad_set_resource_mode(
    state: State<'_, AppState>,
    mode: String,
) -> Result<PrewarmStatus, String> {
    prewarmer::set_resource_mode(
        &state.paths,
        &state.cad_prewarm_status,
        &state.cad_prewarm_wake,
        &mode,
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn normalize_export_options_handles_reversed_and_invalid_crop_windows() {
        // Reversed right-to-left / top-to-bottom drag bounds are normalized.
        let opts = ExportOptions {
            extents: Some(WorldBounds {
                min_x: 250.0,
                min_y: 120.0,
                max_x: 50.0,
                max_y: 20.0,
            }),
            ..Default::default()
        };
        let norm = normalize_export_options(opts).unwrap();
        let ext = norm.extents.unwrap();
        assert_eq!(ext.min_x, 50.0);
        assert_eq!(ext.max_x, 250.0);
        assert_eq!(ext.min_y, 20.0);
        assert_eq!(ext.max_y, 120.0);

        // Zero-area crop window is rejected cleanly.
        let zero = ExportOptions {
            extents: Some(WorldBounds {
                min_x: 10.0,
                min_y: 10.0,
                max_x: 10.0,
                max_y: 20.0,
            }),
            ..Default::default()
        };
        assert!(normalize_export_options(zero).is_err());

        // Non-finite crop window is rejected cleanly.
        let nan = ExportOptions {
            extents: Some(WorldBounds {
                min_x: f64::NAN,
                min_y: 0.0,
                max_x: 10.0,
                max_y: 10.0,
            }),
            ..Default::default()
        };
        assert!(normalize_export_options(nan).is_err());

        // None (full drawing) passes through untouched.
        assert!(normalize_export_options(ExportOptions::default())
            .unwrap()
            .extents
            .is_none());
    }
}
