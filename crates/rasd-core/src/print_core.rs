//! Full Quick Print engine (v0.46.5 parity) — pure, OS-agnostic print planning.
//!
//! All page-range parsing (Arabic-Indic / Extended Arabic-Indic / Latin digits),
//! subset filtering, N-up grid math, duplex sheet math, margins, paper sizes and
//! option validation live here so `rasd-platform` only executes a validated plan.

use crate::{CoreError, CoreResult};
use serde::{Deserialize, Serialize};

pub const MIN_COPIES: u32 = 1;
pub const MAX_COPIES: u32 = 99;
pub const NUP_CHOICES: [u32; 4] = [1, 2, 4, 6];
pub const MIN_SCALE: u32 = 10;
pub const MAX_SCALE: u32 = 400;
pub const MAX_MARGIN_MM: f32 = 50.0;

pub const PAGE_RANGE_MODES: [&str; 3] = ["all", "current", "custom"];
pub const SUBSETS: [&str; 3] = ["all", "odd", "even"];
pub const DUPLEX_MODES: [&str; 3] = ["simplex", "long_edge", "short_edge"];
pub const PAPER_SIZES: [&str; 6] = ["default", "A4", "A3", "A5", "Letter", "Legal"];
pub const ORIENTATIONS: [&str; 2] = ["portrait", "landscape"];
pub const COLOR_MODES: [&str; 2] = ["color", "grayscale"];
pub const FIT_MODES: [&str; 4] = ["fit", "fill", "actual", "custom_scale"];
pub const MARGIN_PRESETS: [&str; 6] = ["default", "normal", "narrow", "wide", "none", "custom"];
pub const EXCEL_SHEET_MODES: [&str; 2] = ["active", "all"];
pub const EXCEL_SCALING_MODES: [&str; 4] = ["fit_sheet", "fit_all_cols", "fit_all_rows", "actual"];

/// Custom margins in millimetres.
#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase", default)]
pub struct CustomMargins {
    pub top: f32,
    pub right: f32,
    pub bottom: f32,
    pub left: f32,
}

impl Default for CustomMargins {
    fn default() -> Self {
        Self {
            top: 12.7,
            right: 12.7,
            bottom: 12.7,
            left: 12.7,
        }
    }
}

/// Complete Quick Print job options shared by the Tauri shell, the platform
/// print adapters and the React preview modal.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase", default)]
pub struct PrintOptions {
    /// `None` = system default printer.
    pub printer: Option<String>,
    pub copies: u32,
    pub collate: bool,
    /// `all` | `current` | `custom`
    pub page_range_mode: String,
    pub current_page: u32,
    /// Free-form page range using Latin or Arabic-Indic digits, e.g. `١-٣، ٥`.
    pub page_range_custom: String,
    /// `all` | `odd` | `even`
    pub subset: String,
    pub reverse_order: bool,
    /// `simplex` | `long_edge` | `short_edge`
    pub duplex: String,
    /// 1 | 2 | 4 | 6 pages per sheet side.
    pub n_up: u32,
    /// `default` (printer default) | A4 | A3 | A5 | Letter | Legal.
    pub paper_size: String,
    /// `portrait` | `landscape`.
    pub orientation: String,
    /// `color` | `grayscale`.
    pub color_mode: String,
    /// `fit` | `fill` | `actual` | `custom_scale`.
    pub fit_mode: String,
    /// Percentage (10..=400) used when `fit_mode == "custom_scale"`.
    pub custom_scale: u32,
    /// `default` | `normal` | `narrow` | `wide` | `none` | `custom`.
    pub margins: String,
    pub custom_margins: CustomMargins,
    pub center_h: bool,
    pub center_v: bool,
    /// Excel: `active` | `all`.
    pub excel_sheets: String,
    /// Optional explicit sheet name when `excel_sheets == "active"`.
    pub excel_sheet: Option<String>,
    /// Excel: `fit_sheet` | `fit_all_cols` | `fit_all_rows` | `actual`.
    pub excel_scaling: String,
    pub print_gridlines: bool,
    pub ignore_print_area: bool,
}

impl Default for PrintOptions {
    fn default() -> Self {
        Self {
            printer: None,
            copies: 1,
            collate: true,
            page_range_mode: "all".into(),
            current_page: 1,
            page_range_custom: String::new(),
            subset: "all".into(),
            reverse_order: false,
            duplex: "simplex".into(),
            n_up: 1,
            paper_size: "default".into(),
            orientation: "portrait".into(),
            color_mode: "color".into(),
            fit_mode: "fit".into(),
            custom_scale: 100,
            margins: "default".into(),
            custom_margins: CustomMargins::default(),
            center_h: false,
            center_v: false,
            excel_sheets: "active".into(),
            excel_sheet: None,
            excel_scaling: "fit_sheet".into(),
            print_gridlines: true,
            ignore_print_area: false,
        }
    }
}

/// Converts Arabic-Indic (`٠..٩`), Extended Arabic-Indic (`۰..۹`) and full-width
/// digits to ASCII digits. Other characters pass through unchanged.
pub fn normalize_digits(input: &str) -> String {
    input
        .chars()
        .map(|c| match c {
            '\u{0660}'..='\u{0669}' => char::from(b'0' + (c as u32 - 0x0660) as u8),
            '\u{06F0}'..='\u{06F9}' => char::from(b'0' + (c as u32 - 0x06F0) as u8),
            '\u{FF10}'..='\u{FF19}' => char::from(b'0' + (c as u32 - 0xFF10) as u8),
            _ => c,
        })
        .collect()
}

fn parse_page_number(token: &str, total_pages: u32) -> CoreResult<u32> {
    let t = token.trim();
    if t.is_empty() {
        return Err(CoreError::Other("Empty page number in range".into()));
    }
    if !t.chars().all(|c| c.is_ascii_digit()) {
        return Err(CoreError::Other(format!("Invalid page number: {t}")));
    }
    let n: u32 = t
        .parse()
        .map_err(|_| CoreError::Other(format!("Invalid page number: {t}")))?;
    if n == 0 {
        return Err(CoreError::Other("Page numbers start at 1".into()));
    }
    if n > total_pages {
        return Err(CoreError::Other(format!(
            "Page {n} exceeds total pages ({total_pages})"
        )));
    }
    Ok(n)
}

/// Parses a printer page range such as `1-3, 5` or `١-٣، ٥` into a sorted,
/// deduplicated list of 1-based page numbers validated against `total_pages`.
pub fn parse_page_range(raw: &str, total_pages: u32) -> CoreResult<Vec<u32>> {
    if total_pages == 0 {
        return Err(CoreError::Other("Document has no pages".into()));
    }
    let normalized = normalize_digits(raw);
    // Arabic comma / semicolon and common dash variants are separators/ranges.
    let cleaned: String = normalized
        .chars()
        .map(|c| match c {
            '،' | '؛' | ';' | '\u{2013}' | '\u{2014}' | '\u{2212}' | '\u{0640}' => {
                if c == '\u{2013}' || c == '\u{2014}' || c == '\u{2212}' {
                    '-'
                } else {
                    ','
                }
            }
            _ => c,
        })
        .collect();
    let mut pages = std::collections::BTreeSet::new();
    let mut saw_token = false;
    for token in cleaned.split(|c: char| c == ',' || c.is_whitespace()) {
        let token = token.trim();
        if token.is_empty() {
            continue;
        }
        saw_token = true;
        if let Some((a, b)) = token.split_once('-') {
            if b.contains('-') {
                return Err(CoreError::Other(format!("Invalid page range: {token}")));
            }
            let start = parse_page_number(a, total_pages)?;
            let end = parse_page_number(b, total_pages)?;
            if start > end {
                return Err(CoreError::Other(format!(
                    "Range start {start} is after range end {end}"
                )));
            }
            for p in start..=end {
                pages.insert(p);
            }
        } else {
            pages.insert(parse_page_number(token, total_pages)?);
        }
    }
    if !saw_token {
        return Err(CoreError::Other("Page range is empty".into()));
    }
    Ok(pages.into_iter().collect())
}

/// Resolves the effective print order: page-range mode, odd/even subset and
/// optional reverse order.
pub fn resolve_pages(opts: &PrintOptions, total_pages: u32) -> CoreResult<Vec<u32>> {
    if total_pages == 0 {
        return Err(CoreError::Other("Document has no pages".into()));
    }
    validate_options(opts)?;
    let mut pages: Vec<u32> = match opts.page_range_mode.as_str() {
        "all" => (1..=total_pages).collect(),
        "current" => vec![opts.current_page.clamp(1, total_pages)],
        "custom" => parse_page_range(&opts.page_range_custom, total_pages)?,
        other => {
            return Err(CoreError::Other(format!(
                "Unsupported page range mode: {other}"
            )))
        }
    };
    match opts.subset.as_str() {
        "all" => {}
        "odd" => pages.retain(|p| p % 2 == 1),
        "even" => pages.retain(|p| p % 2 == 0),
        other => return Err(CoreError::Other(format!("Unsupported subset: {other}"))),
    }
    if opts.reverse_order {
        pages.reverse();
    }
    if pages.is_empty() {
        return Err(CoreError::Other("No pages selected for printing".into()));
    }
    Ok(pages)
}

/// Columns × rows for an N-up value.
pub fn nup_grid(n_up: u32) -> CoreResult<(u32, u32)> {
    match n_up {
        1 => Ok((1, 1)),
        2 => Ok((2, 1)),
        4 => Ok((2, 2)),
        6 => Ok((3, 2)),
        other => Err(CoreError::Other(format!("Unsupported N-up value: {other}"))),
    }
}

/// Number of printable sides per physical sheet (1 simplex, 2 duplex).
pub fn duplex_sides(duplex: &str) -> CoreResult<u32> {
    match duplex {
        "simplex" => Ok(1),
        "long_edge" | "short_edge" => Ok(2),
        other => Err(CoreError::Other(format!("Unsupported duplex mode: {other}"))),
    }
}

/// Physical sheets used by one copy for `page_count` pages.
pub fn sheets_per_copy(page_count: u32, n_up: u32, duplex: &str) -> CoreResult<u32> {
    let (cols, rows) = nup_grid(n_up)?;
    let sides = duplex_sides(duplex)?;
    let capacity = cols * rows * sides;
    if capacity == 0 {
        return Err(CoreError::Other("Invalid sheet capacity".into()));
    }
    Ok(page_count.div_ceil(capacity))
}

/// Total physical sheets across all copies.
pub fn total_sheets(page_count: u32, n_up: u32, duplex: &str, copies: u32) -> CoreResult<u32> {
    let copies = copies.clamp(MIN_COPIES, MAX_COPIES);
    Ok(sheets_per_copy(page_count, n_up, duplex)? * copies)
}

/// One page placement on a sheet side; unused slots carry `page: None`.
#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct PagePlacement {
    pub sheet: u32,
    pub side: u32,
    pub slot: u32,
    pub page: Option<u32>,
    pub row: u32,
    pub col: u32,
}

/// Lays out the resolved page order onto physical sheets.
///
/// For duplex jobs, odd sheet indices are front sides and `side == 1` are backs,
/// so a sheet's second side is filled before the next sheet starts.
pub fn plan_sheet_placements(
    pages: &[u32],
    n_up: u32,
    duplex: &str,
) -> CoreResult<Vec<PagePlacement>> {
    let (cols, rows) = nup_grid(n_up)?;
    let sides = duplex_sides(duplex)?;
    let per_side = cols * rows;
    let capacity = per_side * sides;
    let total_sheets = if pages.is_empty() {
        0
    } else {
        pages.len().div_ceil(capacity as usize) as u32
    };
    let mut out = Vec::with_capacity(total_sheets as usize * capacity as usize);
    let mut cursor = 0usize;
    for sheet in 0..total_sheets {
        for side in 0..sides {
            for slot in 0..per_side {
                let page = pages.get(cursor).copied();
                if page.is_some() {
                    cursor += 1;
                }
                out.push(PagePlacement {
                    sheet,
                    side,
                    slot,
                    page,
                    row: slot / cols,
                    col: slot % cols,
                });
            }
        }
    }
    Ok(out)
}

/// Resolved margins in millimetres.
#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct MarginsMm {
    pub top: f32,
    pub right: f32,
    pub bottom: f32,
    pub left: f32,
}

/// Converts a margin preset (or custom margins) into millimetres.
pub fn margins_mm(opts: &PrintOptions) -> CoreResult<MarginsMm> {
    let m = |v: f32| MarginsMm {
        top: v,
        right: v,
        bottom: v,
        left: v,
    };
    match opts.margins.as_str() {
        "default" | "normal" => Ok(m(19.05)),
        "narrow" => Ok(m(12.7)),
        "wide" => Ok(m(25.4)),
        "none" => Ok(m(0.0)),
        "custom" => {
            let c = opts.custom_margins;
            for (name, v) in [
                ("top", c.top),
                ("right", c.right),
                ("bottom", c.bottom),
                ("left", c.left),
            ] {
                if !v.is_finite() || v < 0.0 || v > MAX_MARGIN_MM {
                    return Err(CoreError::Other(format!(
                        "Margin '{name}' must be between 0 and {MAX_MARGIN_MM} mm"
                    )));
                }
            }
            Ok(MarginsMm {
                top: c.top,
                right: c.right,
                bottom: c.bottom,
                left: c.left,
            })
        }
        other => Err(CoreError::Other(format!(
            "Unsupported margin preset: {other}"
        ))),
    }
}

/// Portrait dimensions (width, height) in millimetres for a paper size.
pub fn paper_size_mm(paper: &str) -> CoreResult<(f32, f32)> {
    match paper.to_ascii_lowercase().as_str() {
        "default" | "a4" => Ok((210.0, 297.0)),
        "a3" => Ok((297.0, 420.0)),
        "a5" => Ok((148.0, 210.0)),
        "letter" => Ok((215.9, 279.4)),
        "legal" => Ok((215.9, 355.6)),
        other => Err(CoreError::Other(format!(
            "Unsupported paper size: {other}"
        ))),
    }
}

/// Canonical paper key (`default` resolves to `A4` for previews).
pub fn canonical_paper(paper: &str) -> CoreResult<&'static str> {
    match paper.to_ascii_lowercase().as_str() {
        "default" => Ok("default"),
        "a4" => Ok("A4"),
        "a3" => Ok("A3"),
        "a5" => Ok("A5"),
        "letter" => Ok("Letter"),
        "legal" => Ok("Legal"),
        _ => Err(CoreError::Other(format!("Unsupported paper size: {paper}"))),
    }
}

/// Canonical paper key for preview display (default -> A4).
pub fn preview_paper_key(paper: &str) -> CoreResult<&'static str> {
    match paper.to_ascii_lowercase().as_str() {
        "default" | "a4" => Ok("A4"),
        "a3" => Ok("A3"),
        "a5" => Ok("A5"),
        "letter" => Ok("Letter"),
        "legal" => Ok("Legal"),
        _ => Err(CoreError::Other(format!("Unsupported paper size: {paper}"))),
    }
}

/// Effective sheet size (width, height) in mm after applying orientation.
pub fn effective_sheet_mm(opts: &PrintOptions) -> CoreResult<(f32, f32)> {
    let (w, h) = paper_size_mm(&opts.paper_size)?;
    match opts.orientation.as_str() {
        "portrait" => Ok((w, h)),
        "landscape" => Ok((h, w)),
        other => Err(CoreError::Other(format!(
            "Unsupported orientation: {other}"
        ))),
    }
}

/// Validates every field of a print job and returns `Ok(())` when printable.
pub fn validate_options(opts: &PrintOptions) -> CoreResult<()> {
    if opts.copies < MIN_COPIES || opts.copies > MAX_COPIES {
        return Err(CoreError::Other(format!(
            "Copies must be between {MIN_COPIES} and {MAX_COPIES}"
        )));
    }
    if !PAGE_RANGE_MODES.contains(&opts.page_range_mode.as_str()) {
        return Err(CoreError::Other(format!(
            "Unsupported page range mode: {}",
            opts.page_range_mode
        )));
    }
    if !SUBSETS.contains(&opts.subset.as_str()) {
        return Err(CoreError::Other(format!(
            "Unsupported page subset: {}",
            opts.subset
        )));
    }
    duplex_sides(&opts.duplex)?;
    nup_grid(opts.n_up)?;
    canonical_paper(&opts.paper_size)?;
    if !ORIENTATIONS.contains(&opts.orientation.as_str()) {
        return Err(CoreError::Other(format!(
            "Unsupported orientation: {}",
            opts.orientation
        )));
    }
    if !COLOR_MODES.contains(&opts.color_mode.as_str()) {
        return Err(CoreError::Other(format!(
            "Unsupported color mode: {}",
            opts.color_mode
        )));
    }
    if !FIT_MODES.contains(&opts.fit_mode.as_str()) {
        return Err(CoreError::Other(format!(
            "Unsupported fit mode: {}",
            opts.fit_mode
        )));
    }
    if opts.fit_mode == "custom_scale"
        && (opts.custom_scale < MIN_SCALE || opts.custom_scale > MAX_SCALE)
    {
        return Err(CoreError::Other(format!(
            "Custom scale must be between {MIN_SCALE}% and {MAX_SCALE}%"
        )));
    }
    margins_mm(opts)?;
    if !EXCEL_SHEET_MODES.contains(&opts.excel_sheets.as_str()) {
        return Err(CoreError::Other(format!(
            "Unsupported Excel sheet mode: {}",
            opts.excel_sheets
        )));
    }
    if !EXCEL_SCALING_MODES.contains(&opts.excel_scaling.as_str()) {
        return Err(CoreError::Other(format!(
            "Unsupported Excel scaling mode: {}",
            opts.excel_scaling
        )));
    }
    Ok(())
}

/// Input descriptor used by the pure preview planner.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct PrintFileInfo {
    pub name: String,
    /// `image` | `pdf` | `office` | `text` | `cad` | `other`
    pub kind: String,
    /// Known page count when available (PDFs, Excel sheets, CAD layouts).
    pub pages: Option<u32>,
}

/// Full summary of what a print job will do (drives the live preview panel).
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct PrintPlan {
    pub file_count: u32,
    pub total_pages: u32,
    pub selected_pages: Vec<u32>,
    pub estimated_pages: bool,
    pub nup_cols: u32,
    pub nup_rows: u32,
    pub duplex_sides: u32,
    pub sheets_per_copy: u32,
    pub copies: u32,
    pub total_sheets: u32,
    pub paper_key: String,
    pub paper_w_mm: f32,
    pub paper_h_mm: f32,
    pub landscape: bool,
    pub margins: MarginsMm,
    pub grayscale: bool,
    pub fit_mode: String,
    pub scale_percent: u32,
    pub collate: bool,
    pub placements: Vec<PagePlacement>,
}

/// Plans a print job from file descriptors and options without touching any OS.
///
/// Page-range rules apply when a single document's page count is known; batch
/// jobs always print every page of every file. Unknown page counts default to
/// one page and mark the plan as estimated.
pub fn plan_print_job(files: &[PrintFileInfo], opts: &PrintOptions) -> CoreResult<PrintPlan> {
    validate_options(opts)?;
    if files.is_empty() {
        return Err(CoreError::Other("No files selected for printing".into()));
    }
    let (cols, rows) = nup_grid(opts.n_up)?;
    let sides = duplex_sides(&opts.duplex)?;
    let margins = margins_mm(opts)?;
    let (paper_w_mm, paper_h_mm) = effective_sheet_mm(opts)?;
    let paper_key = preview_paper_key(&opts.paper_size)?.to_string();

    let mut estimated = false;
    let mut per_file: Vec<u32> = Vec::with_capacity(files.len());
    for f in files {
        let pages = match f.pages {
            Some(p) if p > 0 => p,
            _ => {
                estimated = true;
                1
            }
        };
        per_file.push(pages);
    }
    let total_pages: u32 = per_file.iter().sum();

    let selected_pages: Vec<u32> = if files.len() == 1 {
        resolve_pages(opts, per_file[0])?
    } else {
        let mut all: Vec<u32> = (1..=total_pages).collect();
        if opts.reverse_order {
            all.reverse();
        }
        all
    };

    let placements = plan_sheet_placements(&selected_pages, opts.n_up, &opts.duplex)?;
    let sheets_per_copy = sheets_per_copy(selected_pages.len() as u32, opts.n_up, &opts.duplex)?;
    let copies = opts.copies;
    let total_sheets = sheets_per_copy * copies;

    let scale_percent = match opts.fit_mode.as_str() {
        "custom_scale" => opts.custom_scale,
        _ => 100,
    };

    Ok(PrintPlan {
        file_count: files.len() as u32,
        total_pages,
        selected_pages,
        estimated_pages: estimated,
        nup_cols: cols,
        nup_rows: rows,
        duplex_sides: sides,
        sheets_per_copy,
        copies,
        total_sheets,
        paper_key,
        paper_w_mm,
        paper_h_mm,
        landscape: opts.orientation == "landscape",
        margins,
        grayscale: opts.color_mode == "grayscale",
        fit_mode: opts.fit_mode.clone(),
        scale_percent,
        collate: opts.collate,
        placements,
    })
}

/// Classifies a file extension into a print kind.
pub fn classify_print_file(name: &str) -> &'static str {
    let ext = name
        .rsplit('.')
        .next()
        .unwrap_or("")
        .to_ascii_lowercase();
    match ext.as_str() {
        "png" | "jpg" | "jpeg" | "bmp" | "gif" | "tif" | "tiff" | "webp" => "image",
        "pdf" => "pdf",
        "doc" | "docx" | "rtf" | "odt" | "xls" | "xlsx" | "xlsm" | "xlsb" | "ods"
        | "ppt" | "pptx" | "pps" | "ppsx" | "odp" | "csv" => "office",
        "txt" | "log" | "md" | "ini" | "json" | "xml" | "yaml" | "yml" => "text",
        "dwg" | "dxf" => "cad",
        _ => "other",
    }
}

/// Arabic-Indic digit formatting used by the preview HUD (e.g. `١٢`).
pub fn to_arabic_digits(input: &str) -> String {
    input
        .chars()
        .map(|c| match c {
            '0'..='9' => char::from_u32(0x0660 + (c as u32 - '0' as u32)).unwrap_or(c),
            _ => c,
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn arabic_indic_page_range_is_parsed() {
        assert_eq!(parse_page_range("١-٣، ٥", 10).unwrap(), vec![1, 2, 3, 5]);
        assert_eq!(parse_page_range("١٠", 10).unwrap(), vec![10]);
        assert_eq!(
            parse_page_range("3-5, 2; 4", 10).unwrap(),
            vec![2, 3, 4, 5],
            "sorted + deduplicated across Latin/Arabic separators"
        );
        // Extended Arabic-Indic digits.
        assert_eq!(parse_page_range("۲-۴", 10).unwrap(), vec![2, 3, 4]);
    }

    #[test]
    fn invalid_page_ranges_are_rejected() {
        assert!(parse_page_range("", 10).is_err());
        assert!(parse_page_range("0", 10).is_err());
        assert!(parse_page_range("11", 10).is_err());
        assert!(parse_page_range("5-3", 10).is_err());
        assert!(parse_page_range("abc", 10).is_err());
        assert!(parse_page_range("1-3", 0).is_err());
    }

    #[test]
    fn page_resolution_handles_subsets_and_reverse() {
        let mut opts = PrintOptions {
            page_range_mode: "custom".into(),
            page_range_custom: "١-٦".into(),
            ..PrintOptions::default()
        };
        assert_eq!(resolve_pages(&opts, 10).unwrap(), vec![1, 2, 3, 4, 5, 6]);

        opts.subset = "odd".into();
        assert_eq!(resolve_pages(&opts, 10).unwrap(), vec![1, 3, 5]);

        opts.subset = "even".into();
        opts.reverse_order = true;
        assert_eq!(resolve_pages(&opts, 10).unwrap(), vec![6, 4, 2]);

        opts.page_range_mode = "current".into();
        opts.current_page = 9;
        opts.subset = "all".into();
        opts.reverse_order = false;
        assert_eq!(resolve_pages(&opts, 10).unwrap(), vec![9]);

        opts.page_range_mode = "all".into();
        assert_eq!(resolve_pages(&opts, 3).unwrap(), vec![1, 2, 3]);
    }

    #[test]
    fn empty_subset_selection_is_rejected() {
        let opts = PrintOptions {
            page_range_mode: "custom".into(),
            page_range_custom: "2,4".into(),
            subset: "odd".into(),
            ..PrintOptions::default()
        };
        assert!(resolve_pages(&opts, 10).is_err());
    }

    #[test]
    fn nup_grid_and_sheet_math() {
        assert_eq!(nup_grid(1).unwrap(), (1, 1));
        assert_eq!(nup_grid(2).unwrap(), (2, 1));
        assert_eq!(nup_grid(4).unwrap(), (2, 2));
        assert_eq!(nup_grid(6).unwrap(), (3, 2));
        assert!(nup_grid(3).is_err());

        assert_eq!(sheets_per_copy(1, 1, "simplex").unwrap(), 1);
        assert_eq!(sheets_per_copy(10, 1, "simplex").unwrap(), 10);
        assert_eq!(sheets_per_copy(10, 1, "long_edge").unwrap(), 5);
        assert_eq!(sheets_per_copy(10, 2, "simplex").unwrap(), 5);
        assert_eq!(sheets_per_copy(10, 2, "long_edge").unwrap(), 3);
        assert_eq!(sheets_per_copy(12, 4, "simplex").unwrap(), 3);
        assert_eq!(sheets_per_copy(12, 4, "long_edge").unwrap(), 2);
        assert_eq!(sheets_per_copy(24, 6, "long_edge").unwrap(), 2);
        assert_eq!(total_sheets(10, 1, "simplex", 3).unwrap(), 30);
        assert_eq!(total_sheets(10, 2, "long_edge", 3).unwrap(), 9);
    }

    #[test]
    fn placements_fill_front_and_back_sides() {
        let pages = vec![1, 2, 3, 4, 5];
        let single = plan_sheet_placements(&pages, 1, "simplex").unwrap();
        assert_eq!(single.len(), 5);
        assert_eq!(single[4].page, Some(5));
        assert_eq!(single[4].sheet, 4);

        let duplex = plan_sheet_placements(&pages, 1, "long_edge").unwrap();
        assert_eq!(duplex.len(), 6);
        assert_eq!(duplex[0].page, Some(1));
        assert_eq!(duplex[0].side, 0);
        assert_eq!(duplex[1].page, Some(2));
        assert_eq!(duplex[1].side, 1);
        assert_eq!(duplex[2].page, Some(3));
        assert_eq!(duplex[2].sheet, 1);
        assert_eq!(duplex[5].page, None, "unused back side slot");

        let nup4 = plan_sheet_placements(&pages, 4, "simplex").unwrap();
        assert_eq!(nup4.len(), 8, "two sheets of 4 slots");
        let filled: Vec<u32> = nup4.iter().filter_map(|p| p.page).collect();
        assert_eq!(filled, pages);
        let last = nup4.iter().rev().find(|p| p.page == Some(5)).unwrap();
        assert_eq!((last.sheet, last.row, last.col), (1, 0, 0));
    }

    #[test]
    fn margins_and_paper_sizes() {
        let mut opts = PrintOptions::default();
        assert_eq!(margins_mm(&opts).unwrap().top, 19.05);
        opts.margins = "narrow".into();
        assert_eq!(margins_mm(&opts).unwrap().left, 12.7);
        opts.margins = "wide".into();
        assert_eq!(margins_mm(&opts).unwrap().bottom, 25.4);
        opts.margins = "none".into();
        assert_eq!(margins_mm(&opts).unwrap().right, 0.0);
        opts.margins = "custom".into();
        opts.custom_margins = CustomMargins {
            top: 5.0,
            right: 6.0,
            bottom: 7.0,
            left: 8.0,
        };
        let m = margins_mm(&opts).unwrap();
        assert_eq!((m.top, m.right, m.bottom, m.left), (5.0, 6.0, 7.0, 8.0));
        opts.custom_margins.left = 80.0;
        assert!(margins_mm(&opts).is_err());

        assert_eq!(paper_size_mm("default").unwrap(), (210.0, 297.0));
        assert_eq!(paper_size_mm("A3").unwrap(), (297.0, 420.0));
        assert_eq!(paper_size_mm("a5").unwrap(), (148.0, 210.0));
        assert_eq!(paper_size_mm("Letter").unwrap(), (215.9, 279.4));
        assert_eq!(paper_size_mm("Legal").unwrap(), (215.9, 355.6));
        assert!(paper_size_mm("B5").is_err());
    }

    #[test]
    fn options_validation_catches_bad_values() {
        let mut opts = PrintOptions::default();
        assert!(validate_options(&opts).is_ok());
        opts.copies = 0;
        assert!(validate_options(&opts).is_err());
        opts.copies = 100;
        assert!(validate_options(&opts).is_err());
        opts.copies = 99;
        opts.n_up = 3;
        assert!(validate_options(&opts).is_err());
        opts.n_up = 4;
        opts.duplex = "sideways".into();
        assert!(validate_options(&opts).is_err());
        opts.duplex = "short_edge".into();
        opts.fit_mode = "custom_scale".into();
        opts.custom_scale = 500;
        assert!(validate_options(&opts).is_err());
        opts.custom_scale = 150;
        assert!(validate_options(&opts).is_ok());
    }

    #[test]
    fn plan_print_job_computes_live_preview() {
        let opts = PrintOptions {
            n_up: 2,
            duplex: "long_edge".into(),
            copies: 3,
            paper_size: "A3".into(),
            orientation: "landscape".into(),
            ..PrintOptions::default()
        };
        let files = vec![PrintFileInfo {
            name: "report.pdf".into(),
            kind: "pdf".into(),
            pages: Some(10),
        }];
        let plan = plan_print_job(&files, &opts).unwrap();
        assert_eq!(plan.file_count, 1);
        assert_eq!(plan.total_pages, 10);
        assert_eq!(plan.selected_pages.len(), 10);
        assert!(!plan.estimated_pages);
        // 2-up × duplex = 4 pages per sheet -> 10 pages = 3 sheets per copy.
        assert_eq!(plan.sheets_per_copy, 3);
        assert_eq!(plan.total_sheets, 9);
        assert_eq!((plan.paper_w_mm, plan.paper_h_mm), (420.0, 297.0));
        assert_eq!(plan.paper_key, "A3");
        assert!(plan.landscape);
        assert_eq!(plan.placements.len(), 12);
    }

    #[test]
    fn plan_marks_unknown_page_counts_as_estimated() {
        let opts = PrintOptions::default();
        let files = vec![
            PrintFileInfo {
                name: "a.dwg".into(),
                kind: "cad".into(),
                pages: None,
            },
            PrintFileInfo {
                name: "b.png".into(),
                kind: "image".into(),
                pages: Some(1),
            },
        ];
        let plan = plan_print_job(&files, &opts).unwrap();
        assert!(plan.estimated_pages);
        assert_eq!(plan.total_pages, 2);
        assert_eq!(plan.total_sheets, 2);
    }

    #[test]
    fn file_classification_and_digit_formatting() {
        assert_eq!(classify_print_file("plan.DWG"), "cad");
        assert_eq!(classify_print_file("sheet.xlsx"), "office");
        assert_eq!(classify_print_file("photo.jpeg"), "image");
        assert_eq!(classify_print_file("notes.txt"), "text");
        assert_eq!(classify_print_file("book.pdf"), "pdf");
        assert_eq!(classify_print_file("unknown.xyz"), "other");
        assert_eq!(to_arabic_digits("12"), "١٢");
        assert_eq!(normalize_digits("١٢٣٤٥٦٧٨٩٠"), "1234567890");
    }
}
