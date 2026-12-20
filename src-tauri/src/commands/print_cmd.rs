//! Phase-6 Full Quick Print commands.
//!
//! `print_files_plan` builds the exact sheet preview plan (pure
//! `rasd_core::print_core`) and `print_files_job` executes it:
//! - images -> native GDI/CUPS print via `print_images_native` (N-up, duplex,
//!   margins, fit/fill/actual/custom scale, grayscale, copies);
//! - PDFs / Office (exported to PDF first) -> pdfium-rendered pages fed into
//!   `print_images_native` for identical layout honours; when pdfium is not
//!   bundled a single PDF falls back to `print_pdf_native` (SumatraPDF / shell);
//! - text/other -> OS print verb via `print_file`;
//! - CAD -> honest note pointing to the CAD Viewer plot pipeline.

use crate::commands::preview_cmd;
use crate::state::AppState;
use rasd_core::file_ops;
use rasd_core::print_core::{self, PrintFileInfo, PrintOptions, PrintPlan};
use serde::Serialize;
use std::path::{Path, PathBuf};
use tauri::{AppHandle, Manager};

fn err_str<E: std::fmt::Display>(e: E) -> String {
    e.to_string()
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PrintJobResult {
    /// `images` | `rendered_pdf` | `pdf_native` | `shell` | `cad` | `mixed`
    pub mode: String,
    pub file_count: u32,
    pub plan: PrintPlan,
    pub notes: Vec<String>,
}

fn norm_root_key(path: &Path) -> PathBuf {
    let clean = file_ops::clean_abs(path);
    let text = clean.to_string_lossy();
    let stripped = file_ops::strip_verbatim(&text);
    #[cfg(windows)]
    {
        PathBuf::from(stripped.to_lowercase())
    }
    #[cfg(not(windows))]
    {
        PathBuf::from(stripped)
    }
}

fn resolve_input(
    project: Option<&str>,
    raw: &str,
    log_root: &Path,
    app_data: &Path,
) -> Result<PathBuf, String> {
    let raw = raw.trim();
    if raw.is_empty() {
        return Err("Empty file path".into());
    }
    let project = project.map(str::trim).filter(|p| !p.is_empty());
    if let Some(proj) = project {
        let scope = file_ops::project_scope(proj, log_root).map_err(err_str)?;
        let (abs, _) = file_ops::resolve_existing_in_project(&scope, raw).map_err(err_str)?;
        if abs.is_dir() {
            return Err(format!("Cannot print a folder: {}", abs.display()));
        }
        return Ok(abs);
    }
    let path = PathBuf::from(raw);
    let abs = if path.is_absolute() {
        path
    } else {
        log_root.join(path)
    };
    if !abs.is_file() {
        return Err(format!("File not found: {}", abs.display()));
    }
    let clean = file_ops::clean_abs(&abs);
    let preview_cache = app_data.join(".preview_cache");
    let clean_key = norm_root_key(&clean);
    if !clean_key.starts_with(norm_root_key(log_root))
        && !clean_key.starts_with(norm_root_key(&preview_cache))
    {
        return Err("Path outside allowed Rasd roots.".into());
    }
    Ok(clean)
}

fn file_name_of(path: &Path) -> String {
    path.file_name()
        .map(|n| n.to_string_lossy().to_string())
        .unwrap_or_else(|| path.to_string_lossy().to_string())
}

fn describe_files(app_data: &Path, files: &[PathBuf]) -> Vec<PrintFileInfo> {
    files
        .iter()
        .map(|p| {
            let name = file_name_of(p);
            let kind = print_core::classify_print_file(&name).to_string();
            let pages = match kind.as_str() {
                "image" => Some(1),
                "pdf" => preview_cmd::pdf_page_count(app_data, p).ok(),
                _ => None,
            };
            PrintFileInfo { name, kind, pages }
        })
        .collect()
}

fn ext_lower(path: &Path) -> String {
    path.extension()
        .map(|e| e.to_string_lossy().to_ascii_lowercase())
        .unwrap_or_default()
}

fn batch_sanitize(opts: &PrintOptions, multi_file: bool) -> PrintOptions {
    let mut out = opts.clone();
    if multi_file {
        // Batch plans always print every page of every file.
        out.page_range_mode = "all".into();
        out.subset = "all".into();
        out.current_page = 1;
    }
    out
}

/// Computes the live preview `PrintPlan` for the selected files without
/// touching any printer (PDF page counts come from pdfium when available;
/// Office/text/other files are honestly marked estimated).
#[tauri::command]
pub async fn print_files_plan(
    app: AppHandle,
    project: Option<String>,
    paths: Vec<String>,
    opts: PrintOptions,
) -> Result<PrintPlan, String> {
    tauri::async_runtime::spawn_blocking(move || {
        if paths.is_empty() {
            return Err("No files selected for printing.".into());
        }
        let state = app.state::<AppState>();
        let log_root = state.log_root();
        let app_data = state.paths.app_data_dir.clone();
        let mut resolved = Vec::with_capacity(paths.len());
        for raw in &paths {
            resolved.push(resolve_input(project.as_deref(), raw, &log_root, &app_data)?);
        }
        let infos = describe_files(&app_data, &resolved);
        print_core::plan_print_job(&infos, &opts).map_err(err_str)
    })
    .await
    .map_err(|e| e.to_string())?
}

fn purge_old_spools(spool_root: &Path) {
    let Ok(rd) = std::fs::read_dir(spool_root) else {
        return;
    };
    for entry in rd.flatten() {
        let path = entry.path();
        if !path.is_dir() {
            continue;
        }
        let old = entry
            .metadata()
            .and_then(|m| m.modified())
            .ok()
            .and_then(|t| t.elapsed().ok())
            .map(|d| d.as_secs() > 24 * 60 * 60)
            .unwrap_or(false);
        if old {
            let _ = std::fs::remove_dir_all(&path);
        }
    }
}

/// Executes the Quick Print job honouring the full option set.
#[tauri::command]
pub async fn print_files_job(
    app: AppHandle,
    project: Option<String>,
    paths: Vec<String>,
    opts: PrintOptions,
) -> Result<PrintJobResult, String> {
    tauri::async_runtime::spawn_blocking(move || {
        if paths.is_empty() {
            return Err("No files selected for printing.".into());
        }
        let state = app.state::<AppState>();
        let _busy = crate::state::BusyGuard::enter(&state.active_prints);
        let log_root = state.log_root();
        let app_data = state.paths.app_data_dir.clone();
        let platform = state.platform.clone();
        let printer = opts.printer.as_deref();

        let mut resolved = Vec::with_capacity(paths.len());
        for raw in &paths {
            resolved.push(resolve_input(project.as_deref(), raw, &log_root, &app_data)?);
        }
        let infos = describe_files(&app_data, &resolved);
        let plan = print_core::plan_print_job(&infos, &opts).map_err(err_str)?;
        print_core::validate_options(&opts).map_err(err_str)?;

        let mut images: Vec<PathBuf> = Vec::new();
        let mut pdfs: Vec<PathBuf> = Vec::new();
        let mut offices: Vec<PathBuf> = Vec::new();
        let mut texts: Vec<PathBuf> = Vec::new();
        let mut cads: Vec<PathBuf> = Vec::new();
        for (p, info) in resolved.iter().zip(infos.iter()) {
            match info.kind.as_str() {
                "image" => images.push(p.clone()),
                "pdf" => pdfs.push(p.clone()),
                "office" => offices.push(p.clone()),
                "text" | "other" => texts.push(p.clone()),
                "cad" => cads.push(p.clone()),
                _ => texts.push(p.clone()),
            }
        }

        let mut notes: Vec<String> = Vec::new();
        let mut modes: Vec<&'static str> = Vec::new();
        let multi_file = resolved.len() > 1;

        // Per-job spool under APP_DATA_DIR/print_spool (never inside LOG).
        let spool_root = app_data.join("print_spool");
        purge_old_spools(&spool_root);
        let spool_dir = spool_root.join(format!(
            "{}_{}",
            chrono::Utc::now().format("%Y%m%d_%H%M%S%3f"),
            std::process::id()
        ));
        let mut spool_ready = false;
        let ensure_spool = |dir: &Path, ready: &mut bool| -> Result<(), String> {
            if !*ready {
                std::fs::create_dir_all(dir).map_err(err_str)?;
                *ready = true;
            }
            Ok(())
        };

        // 1) Images -> native print (plan applies N-up/margins/fit/copies itself).
        if !images.is_empty() {
            let img_opts = batch_sanitize(&opts, multi_file);
            platform
                .print_images_native(printer, &images, &img_opts)
                .map_err(|e| format!("Printing images failed: {e}"))?;
            modes.push("images");
        }

        // 2) Office -> PDF into the spool directory.
        if !offices.is_empty() {
            ensure_spool(&spool_dir, &mut spool_ready)?;
            let mut needs_excel_note = false;
            for (i, src) in offices.iter().enumerate() {
                let name = file_name_of(src);
                let ext = ext_lower(src);
                let is_excel = matches!(ext.as_str(), "xls" | "xlsx" | "xlsm" | "xlsb" | "ods" | "csv");
                if is_excel
                    && (opts.excel_sheets != "active"
                        || opts.excel_sheet.as_deref().map(|s| !s.trim().is_empty()).unwrap_or(false)
                        || opts.excel_scaling != "fit_sheet"
                        || !opts.print_gridlines
                        || opts.ignore_print_area)
                {
                    needs_excel_note = true;
                }
                let out_pdf = spool_dir.join(format!("office_{i:03}.pdf"));
                match platform.export_office_to_pdf(src, &out_pdf) {
                    Ok(()) if out_pdf.is_file() => {
                        pdfs.push(out_pdf);
                        notes.push(format!(
                            "Converted Office document to PDF: {name}"
                        ));
                    }
                    Ok(()) => {
                        notes.push(format!(
                            "Office conversion produced no PDF for {name}; skipped."
                        ));
                    }
                    Err(e) => {
                        notes.push(format!(
                            "Could not convert {name} to PDF ({e}); skipped."
                        ));
                    }
                }
            }
            if needs_excel_note {
                notes.push(
                    "Excel per-sheet selection, scaling, gridlines and print-area options are workbook print settings; Quick Print exports the workbook to PDF with Excel's default sheet setup."
                        .into(),
                );
            }
        }

        // 3) PDFs (original + converted) -> pdfium render to PNG pages -> native print.
        if !pdfs.is_empty() {
            let counts: Vec<Option<u32>> = pdfs
                .iter()
                .map(|p| preview_cmd::pdf_page_count(&app_data, p).ok())
                .collect();
            let all_known = counts.iter().all(|c| c.is_some());
            if all_known {
                let real_infos: Vec<PrintFileInfo> = pdfs
                    .iter()
                    .zip(counts.iter())
                    .map(|(p, c)| PrintFileInfo {
                        name: file_name_of(p),
                        kind: "pdf".into(),
                        pages: *c,
                    })
                    .collect();
                let real_plan =
                    print_core::plan_print_job(&real_infos, &opts).map_err(err_str)?;
                ensure_spool(&spool_dir, &mut spool_ready)?;
                let mut cumulative: Vec<u32> = Vec::with_capacity(real_infos.len());
                let mut running = 0u32;
                for info in &real_infos {
                    running += info.pages.unwrap_or(1);
                    cumulative.push(running);
                }
                let mut rendered_paths: Vec<PathBuf> = Vec::new();
                for (order, global_page) in real_plan.selected_pages.iter().enumerate() {
                    let file_idx = cumulative
                        .iter()
                        .position(|c| global_page <= c)
                        .unwrap_or(cumulative.len().saturating_sub(1));
                    let prev = if file_idx == 0 {
                        0
                    } else {
                        cumulative[file_idx - 1]
                    };
                    let local_page = global_page.saturating_sub(prev).max(1);
                    let (_, png) = preview_cmd::pdf_page_png(
                        &app_data,
                        &pdfs[file_idx],
                        local_page,
                        Some(2200),
                    )
                    .map_err(|e| format!("Rendering PDF page {local_page} failed: {e}"))?;
                    let png_path = spool_dir.join(format!("page_{order:04}.png"));
                    std::fs::write(&png_path, &png).map_err(err_str)?;
                    rendered_paths.push(png_path);
                }
                // Pages are already in final selected/reversed order; copies,
                // N-up, duplex, paper, orientation, margins, fit/scale, colour
                // and centering are executed by the native image planner.
                let mut render_opts = opts.clone();
                render_opts.page_range_mode = "all".into();
                render_opts.subset = "all".into();
                render_opts.reverse_order = false;
                render_opts.current_page = 1;
                platform
                    .print_images_native(printer, &rendered_paths, &render_opts)
                    .map_err(|e| format!("Printing rendered PDF pages failed: {e}"))?;
                modes.push("rendered_pdf");
            } else if pdfs.len() == 1 {
                let native_opts = batch_sanitize(&opts, multi_file);
                platform
                    .print_pdf_native(printer, &pdfs[0], &native_opts)
                    .map_err(|e| format!("Native PDF print failed: {e}"))?;
                notes.push(
                    "PDF printed through the native PDF handler; bundle pdfium to honour N-up, margins, custom scale, cut-stack and exact page range options."
                        .into(),
                );
                modes.push("pdf_native");
            } else {
                let native_opts = batch_sanitize(&opts, true);
                let mut printed = 0u32;
                for pdf in &pdfs {
                    match platform.print_pdf_native(printer, pdf, &native_opts) {
                        Ok(()) => printed += 1,
                        Err(e) => notes.push(format!("PDF {} failed: {e}", file_name_of(pdf))),
                    }
                }
                if printed > 0 {
                    notes.push(
                        "Multiple PDF/Office files were printed individually via the native PDF handler; bundle pdfium for a single batched N-up/duplex job."
                            .into(),
                    );
                    modes.push("pdf_native");
                }
            }
        }

        // 4) Text/other -> OS print verb.
        if !texts.is_empty() {
            let mut printed = 0u32;
            for p in &texts {
                match platform.print_file(p) {
                    Ok(()) => printed += 1,
                    Err(e) => notes.push(format!("{}: {e}", file_name_of(p))),
                }
            }
            if printed > 0 {
                notes.push(format!(
                    "Sent {printed} text/other file(s) to the system default print handler (layout options are controlled by that handler)."
                ));
                modes.push("shell");
            }
        }

        // 5) CAD -> direct to CAD Viewer plot/export.
        if !cads.is_empty() {
            for p in &cads {
                notes.push(format!(
                    "{}: CAD drawing — open it in the CAD Viewer to plot/export with full lineweight and paper control.",
                    file_name_of(p)
                ));
            }
            modes.push("cad");
        }

        let mode = match modes.len() {
            0 => "none",
            1 => modes[0],
            _ => "mixed",
        };
        Ok(PrintJobResult {
            mode: mode.to_string(),
            file_count: resolved.len() as u32,
            plan,
            notes,
        })
    })
    .await
    .map_err(|e| e.to_string())?
}
