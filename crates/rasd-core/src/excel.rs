//! Excel / CSV Fast View backend.
//!
//! - Spreadsheets (`.xlsx`, `.xlsm`, `.xls`, `.xlsb`, `.ods`) are read with
//!   `calamine`: real 1-based row numbers, `A..ZZ` column letters, merged cell
//!   ranges, formatted numbers / dates, frozen panes and column widths (xlsx
//!   sheet XML).
//! - CSV / TSV files are decoded with automatic encoding detection
//!   (UTF-8, UTF-8-BOM, Windows-1256 Arabic, Windows-1252 / Latin-1).
//!
//! The frontend renders pages on demand (virtualized grid + "Load More").

use crate::{CoreError, CoreResult};
use calamine::{open_workbook_auto, Data, Dimensions, Reader, Sheets};
use quick_xml::events::Event;
use quick_xml::Reader as XmlReader;
use serde::{Deserialize, Serialize};
use std::fs::File;
use std::io::{BufReader, Read};
use std::path::Path;

/// Maximum displayed column index: `ZZ` = 702 columns.
pub const MAX_COLS: u32 = 702;
const DEFAULT_COL_WIDTH: f32 = 96.0;
const MAX_CSV_ROWS: usize = 500_000;

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ExcelSheetInfo {
    pub name: String,
    pub non_empty: bool,
    pub row_count: u32,
    pub col_count: u32,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ExcelMerge {
    pub r1: u32,
    pub c1: u32,
    pub r2: u32,
    pub c2: u32,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ExcelCell {
    /// Absolute 0-based row index (display row = r + 1).
    pub r: u32,
    /// Absolute 0-based column index (display column = A..ZZ).
    pub c: u32,
    /// `text` | `number` | `date` | `bool` | `error`
    pub kind: String,
    /// Formatted display value.
    pub value: String,
    /// Raw value for the formula bar / clipboard (unformatted number, ISO date…).
    pub raw: String,
    /// `left` | `right` | `center`
    pub align: String,
    pub numeric: Option<f64>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ExcelRow {
    pub r: u32,
    pub cells: Vec<ExcelCell>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ExcelPage {
    pub file_name: String,
    /// `xlsx` | `xls` | `xlsb` | `ods` | `csv` | `tsv`
    pub format: String,
    pub encoding: Option<String>,
    pub sheets: Vec<ExcelSheetInfo>,
    pub sheet: String,
    pub start_row: u32,
    pub total_rows: u32,
    pub total_cols: u32,
    pub rows: Vec<ExcelRow>,
    pub merges: Vec<ExcelMerge>,
    pub col_widths: Vec<f32>,
    pub frozen_rows: u32,
    pub frozen_cols: u32,
    pub has_more: bool,
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

/// Converts a 0-based column index to Excel letters (`0 → A`, `25 → Z`, `26 → AA`, `701 → ZZ`).
pub fn col_letter(mut index: u32) -> String {
    let mut out = Vec::new();
    loop {
        out.push(b'A' + (index % 26) as u8);
        if index < 26 {
            break;
        }
        index = index / 26 - 1;
    }
    out.reverse();
    String::from_utf8(out).unwrap_or_default()
}

/// Formats a floating point cell value without floating-point noise.
pub fn format_number(v: f64) -> String {
    if !v.is_finite() {
        return v.to_string();
    }
    if v == 0.0 {
        return "0".to_string();
    }
    if v.fract() == 0.0 && v.abs() < 1e15 {
        return format!("{v:.0}");
    }
    let abs = v.abs();
    if abs >= 1e12 || abs < 1e-6 {
        let s = format!("{v:.6E}");
        return s;
    }
    let s = format!("{v:.10}");
    let trimmed = s.trim_end_matches('0').trim_end_matches('.');
    if trimmed.is_empty() || trimmed == "-" {
        "0".to_string()
    } else {
        trimmed.to_string()
    }
}

/// Parses a single `A1` style cell reference into 0-based `(row, col)`.
pub fn parse_cell_ref(r: &str) -> Option<(u32, u32)> {
    let mut col: u32 = 0;
    let mut row: u32 = 0;
    let mut seen_digit = false;
    let mut col_done = false;
    for ch in r.trim().chars() {
        if ch.is_ascii_alphabetic() && !col_done {
            col = col
                .checked_mul(26)?
                .checked_add((ch.to_ascii_uppercase() as u8 - b'A' + 1) as u32)?;
        } else if ch.is_ascii_digit() {
            col_done = true;
            seen_digit = true;
            row = row.checked_mul(10)?.checked_add(ch.to_digit(10)?)?;
        } else if ch == '$' {
            continue;
        } else {
            return None;
        }
    }
    if !seen_digit || col == 0 || row == 0 {
        return None;
    }
    Some((row - 1, col - 1))
}

fn format_excel_datetime(dt: &calamine::ExcelDateTime) -> (String, String) {
    if dt.is_duration() {
        let total_secs = (dt.as_f64() * 86_400.0).round().max(0.0) as u64;
        let h = total_secs / 3600;
        let m = (total_secs % 3600) / 60;
        let s = total_secs % 60;
        let text = format!("{h:02}:{m:02}:{s:02}");
        return (text.clone(), text);
    }
    let (y, mo, d, h, mi, s, _ms) = dt.to_ymd_hms_milli();
    let date = format!("{y:04}-{mo:02}-{d:02}");
    if h == 0 && mi == 0 && s == 0 {
        (date.clone(), date)
    } else if s == 0 {
        let text = format!("{date} {h:02}:{mi:02}");
        let iso = format!("{date}T{h:02}:{mi:02}:00");
        (text, iso)
    } else {
        let text = format!("{date} {h:02}:{mi:02}:{s:02}");
        let iso = format!("{date}T{h:02}:{mi:02}:{s:02}");
        (text, iso)
    }
}

fn convert_data(r: u32, c: u32, data: &Data) -> Option<ExcelCell> {
    let mk = |kind: &str, value: String, raw: String, align: &str, numeric: Option<f64>| {
        Some(ExcelCell {
            r,
            c,
            kind: kind.to_string(),
            value,
            raw,
            align: align.to_string(),
            numeric,
        })
    };
    match data {
        Data::Empty => None,
        Data::String(s) => {
            if s.is_empty() {
                None
            } else {
                mk("text", s.clone(), s.clone(), "left", None)
            }
        }
        Data::Int(i) => mk(
            "number",
            i.to_string(),
            i.to_string(),
            "right",
            Some(*i as f64),
        ),
        Data::Float(f) => {
            if !f.is_finite() {
                mk("text", f.to_string(), f.to_string(), "left", None)
            } else {
                mk(
                    "number",
                    format_number(*f),
                    format_number(*f),
                    "right",
                    Some(*f),
                )
            }
        }
        Data::Bool(b) => {
            let text = if *b { "TRUE" } else { "FALSE" };
            mk("bool", text.to_string(), text.to_string(), "center", None)
        }
        Data::DateTime(dt) => {
            let (value, raw) = format_excel_datetime(dt);
            mk("date", value, raw, "right", Some(dt.as_f64()))
        }
        Data::DateTimeIso(s) => {
            if s.is_empty() {
                None
            } else {
                let display = s.replace('T', " ");
                mk("date", display, s.clone(), "right", None)
            }
        }
        Data::DurationIso(s) => {
            if s.is_empty() {
                None
            } else {
                mk("text", s.clone(), s.clone(), "left", None)
            }
        }
        Data::Error(e) => mk(
            "error",
            format!("{e:?}"),
            format!("{e:?}"),
            "center",
            None,
        ),
    }
}

// ---------------------------------------------------------------------------
// CSV decoding
// ---------------------------------------------------------------------------

/// Decodes CSV bytes with automatic UTF-8 / UTF-8-BOM / CP1256 / Latin-1 detection.
/// Returns `(decoded_text, encoding_label)`.
pub fn decode_csv_bytes(bytes: &[u8]) -> (String, &'static str) {
    if bytes.len() >= 3 && bytes[0] == 0xEF && bytes[1] == 0xBB && bytes[2] == 0xBF {
        let (text, _, _) = encoding_rs::UTF_8.decode(&bytes[3..]);
        return (text.into_owned(), "utf-8-bom");
    }
    if let Ok(s) = std::str::from_utf8(bytes) {
        return (s.to_string(), "utf-8");
    }
    // Try Windows-1256 (Arabic). If it yields Arabic letters, it is CP1256;
    // otherwise fall back to Windows-1252 (Latin-1 superset).
    let (cand, _, _) = encoding_rs::WINDOWS_1256.decode(bytes);
    let arabic = cand
        .chars()
        .filter(|c| ('\u{0600}'..='\u{06FF}').contains(c))
        .count();
    let high_bytes = bytes.iter().filter(|b| **b >= 0x80).count();
    if arabic > 0 && arabic * 3 >= high_bytes.max(1) {
        return (cand.into_owned(), "windows-1256");
    }
    let (latin, _, _) = encoding_rs::WINDOWS_1252.decode(bytes);
    (latin.into_owned(), "windows-1252")
}

fn detect_delimiter(text: &str) -> u8 {
    let first_line = text
        .lines()
        .find(|l| !l.trim().is_empty())
        .unwrap_or("");
    let count = |ch: char| first_line.matches(ch).count();
    let semi = count(';');
    let comma = count(',');
    let tab = count('\t');
    if tab > comma && tab >= semi {
        b'\t'
    } else if semi > comma {
        b';'
    } else {
        b','
    }
}

fn csv_cell(r: u32, c: u32, raw: &str) -> Option<ExcelCell> {
    let text = raw.trim();
    if text.is_empty() {
        return None;
    }
    let looks_numeric = !text.starts_with('0')
        || text.starts_with("0.")
        || text.eq_ignore_ascii_case("0")
        || text.starts_with("-0.")
        || text.starts_with("+0.")
        || text == "-0";
    if looks_numeric {
        if let Ok(num) = text.parse::<f64>() {
            if num.is_finite() {
                return Some(ExcelCell {
                    r,
                    c,
                    kind: "number".to_string(),
                    value: format_number(num),
                    raw: format_number(num),
                    align: "right".to_string(),
                    numeric: Some(num),
                });
            }
        }
    }
    Some(ExcelCell {
        r,
        c,
        kind: "text".to_string(),
        value: raw.to_string(),
        raw: raw.to_string(),
        align: "left".to_string(),
        numeric: None,
    })
}

fn read_csv_page(path: &Path, start_row: u32, row_count: u32) -> CoreResult<ExcelPage> {
    let bytes = std::fs::read(path)?;
    if bytes.is_empty() {
        return Ok(ExcelPage {
            file_name: file_name_of(path),
            format: "csv".to_string(),
            encoding: Some("utf-8".to_string()),
            sheets: vec![ExcelSheetInfo {
                name: "CSV".to_string(),
                non_empty: false,
                row_count: 0,
                col_count: 0,
            }],
            sheet: "CSV".to_string(),
            start_row: 0,
            total_rows: 0,
            total_cols: 0,
            rows: Vec::new(),
            merges: Vec::new(),
            col_widths: Vec::new(),
            frozen_rows: 0,
            frozen_cols: 0,
            has_more: false,
        });
    }
    let (text, encoding) = decode_csv_bytes(&bytes);
    let delimiter = detect_delimiter(&text);
    let ext = path
        .extension()
        .and_then(|e| e.to_str())
        .map(|e| e.to_lowercase())
        .unwrap_or_else(|| "csv".to_string());
    let format = if ext == "tsv" || delimiter == b'\t' {
        "tsv".to_string()
    } else {
        "csv".to_string()
    };

    let mut rdr = csv::ReaderBuilder::new()
        .has_headers(false)
        .delimiter(delimiter)
        .flexible(true)
        .from_reader(text.as_bytes());
    let mut records: Vec<Vec<String>> = Vec::new();
    let mut total_cols: u32 = 0;
    for rec in rdr.records() {
        let rec = rec.map_err(|e| CoreError::Other(format!("CSV parse error: {e}")))?;
        let row: Vec<String> = rec.iter().map(|s| s.to_string()).collect();
        let cols = row.len().min(MAX_COLS as usize);
        total_cols = total_cols.max(cols as u32);
        records.push(row);
        if records.len() >= MAX_CSV_ROWS {
            break;
        }
    }
    let total_rows = records.len() as u32;
    let total_cols = total_cols.min(MAX_COLS);
    let start = start_row.min(total_rows);
    let end = start.saturating_add(row_count.clamp(1, 2000)).min(total_rows);
    let mut rows: Vec<ExcelRow> = Vec::with_capacity((end - start) as usize);
    for (idx, rec) in records.iter().enumerate().skip(start as usize).take((end - start) as usize) {
        let r = idx as u32;
        let mut cells = Vec::new();
        for (c, raw) in rec.iter().enumerate().take(total_cols as usize) {
            if let Some(cell) = csv_cell(r, c as u32, raw) {
                cells.push(cell);
            }
        }
        rows.push(ExcelRow { r, cells });
    }
    let non_empty = total_rows > 0 && total_cols > 0;
    Ok(ExcelPage {
        file_name: file_name_of(path),
        format,
        encoding: Some(encoding.to_string()),
        sheets: vec![ExcelSheetInfo {
            name: "CSV".to_string(),
            non_empty,
            row_count: total_rows,
            col_count: total_cols,
        }],
        sheet: "CSV".to_string(),
        start_row: start,
        total_rows,
        total_cols,
        rows,
        merges: Vec::new(),
        col_widths: vec![120.0; total_cols as usize],
        frozen_rows: 0,
        frozen_cols: 0,
        has_more: end < total_rows,
    })
}

fn file_name_of(path: &Path) -> String {
    path.file_name()
        .map(|n| n.to_string_lossy().to_string())
        .unwrap_or_default()
}

// ---------------------------------------------------------------------------
// XLSX sheet XML metadata (column widths + frozen panes)
// ---------------------------------------------------------------------------

fn xml_attr(e: &quick_xml::events::BytesStart<'_>, local: &str) -> Option<String> {
    for attr in e.attributes().flatten() {
        if attr.key.local_name().as_ref() == local {
            if let Ok(v) = attr.normalized_value(quick_xml::XmlVersion::Implicit1_0) {
                return Some(v.into_owned());
            }
        }
    }
    None
}

fn zip_read_string(zip: &mut zip::ZipArchive<File>, name: &str) -> Option<String> {
    let mut f = zip.by_name(name).ok()?;
    let mut buf = Vec::new();
    f.read_to_end(&mut buf).ok()?;
    Some(String::from_utf8_lossy(&buf).into_owned())
}

fn normalize_zip_target(target: &str) -> String {
    let t = target.replace('\\', "/");
    let trimmed = t.trim_start_matches('/');
    if trimmed.starts_with("xl/") {
        trimmed.to_string()
    } else {
        format!("xl/{}", trimmed.trim_start_matches("./"))
    }
}

/// Resolves the xlsx worksheet XML path for a sheet name from workbook.xml + rels.
fn xlsx_sheet_path(zip: &mut zip::ZipArchive<File>, sheet_name: &str) -> Option<String> {
    let workbook = zip_read_string(zip, "xl/workbook.xml")?;
    let mut rel_id: Option<String> = None;
    let mut reader = XmlReader::from_str(&workbook);
    loop {
        match reader.read_event() {
            Ok(Event::Start(e)) | Ok(Event::Empty(e)) => {
                if e.local_name().as_ref() == "sheet" {
                    let name = xml_attr(&e, "name").unwrap_or_default();
                    if name == sheet_name {
                        // `r:id` or any `*:id` attribute.
                        for attr in e.attributes().flatten() {
                            let key = attr.key.as_ref();
                            if key == "r:id" || key == "id" {
                                if let Ok(v) = attr.normalized_value(quick_xml::XmlVersion::Implicit1_0) {
                                    rel_id = Some(v.into_owned());
                                }
                            }
                        }
                        break;
                    }
                }
            }
            Ok(Event::Eof) => break,
            Err(_) => break,
            _ => {}
        }
    }
    let rel_id = rel_id?;
    let rels = zip_read_string(zip, "xl/_rels/workbook.xml.rels")?;
    let mut reader = XmlReader::from_str(&rels);
    loop {
        match reader.read_event() {
            Ok(Event::Start(e)) | Ok(Event::Empty(e)) => {
                if e.local_name().as_ref() == "Relationship" {
                    let id = xml_attr(&e, "Id").unwrap_or_default();
                    if id == rel_id {
                        let target = xml_attr(&e, "Target")?;
                        return Some(normalize_zip_target(&target));
                    }
                }
            }
            Ok(Event::Eof) => break,
            Err(_) => break,
            _ => {}
        }
    }
    None
}

struct SheetMeta {
    widths: Vec<f32>,
    frozen_rows: u32,
    frozen_cols: u32,
}

fn parse_xlsx_sheet_meta(path: &Path, sheet_name: &str, total_cols: u32) -> Option<SheetMeta> {
    let file = File::open(path).ok()?;
    let mut zip = zip::ZipArchive::new(file).ok()?;
    let sheet_path = xlsx_sheet_path(&mut zip, sheet_name)?;
    let xml = zip_read_string(&mut zip, &sheet_path)?;
    let cols = (total_cols as usize).min(MAX_COLS as usize);
    let mut meta = SheetMeta {
        widths: vec![DEFAULT_COL_WIDTH; cols],
        frozen_rows: 0,
        frozen_cols: 0,
    };
    let mut reader = XmlReader::from_str(&xml);
    loop {
        match reader.read_event() {
            Ok(Event::Start(e)) => {
                let local = e.local_name();
                match local.as_ref() {
                    "sheetData" => break,
                    "pane" => {
                        let state = xml_attr(&e, "state").unwrap_or_default();
                        if state.starts_with("frozen") {
                            meta.frozen_cols = xml_attr(&e, "xSplit")
                                .and_then(|v| v.parse::<f64>().ok())
                                .map(|v| v.max(0.0).round() as u32)
                                .unwrap_or(0)
                                .min(MAX_COLS);
                            meta.frozen_rows = xml_attr(&e, "ySplit")
                                .and_then(|v| v.parse::<f64>().ok())
                                .map(|v| v.max(0.0).round() as u32)
                                .unwrap_or(0)
                                .min(5000);
                        }
                    }
                    "col" => apply_col(&e, &mut meta.widths),
                    _ => {}
                }
            }
            Ok(Event::Empty(e)) => {
                let local = e.local_name();
                match local.as_ref() {
                    "pane" => {
                        let state = xml_attr(&e, "state").unwrap_or_default();
                        if state.starts_with("frozen") {
                            meta.frozen_cols = xml_attr(&e, "xSplit")
                                .and_then(|v| v.parse::<f64>().ok())
                                .map(|v| v.max(0.0).round() as u32)
                                .unwrap_or(0)
                                .min(MAX_COLS);
                            meta.frozen_rows = xml_attr(&e, "ySplit")
                                .and_then(|v| v.parse::<f64>().ok())
                                .map(|v| v.max(0.0).round() as u32)
                                .unwrap_or(0)
                                .min(5000);
                        }
                    }
                    "col" => apply_col(&e, &mut meta.widths),
                    _ => {}
                }
            }
            Ok(Event::Eof) => break,
            Err(_) => break,
            _ => {}
        }
    }
    Some(meta)
}

fn apply_col(e: &quick_xml::events::BytesStart<'_>, widths: &mut [f32]) {
    let min = xml_attr(e, "min").and_then(|v| v.parse::<u32>().ok());
    let max = xml_attr(e, "max").and_then(|v| v.parse::<u32>().ok());
    let width = xml_attr(e, "width").and_then(|v| v.parse::<f32>().ok());
    let (Some(min), Some(max), Some(width)) = (min, max, width) else {
        return;
    };
    if min == 0 || width <= 0.0 {
        return;
    }
    // Excel column width units → approximate pixels.
    let px = (width * 7.0 + 5.0).clamp(28.0, 520.0);
    let lo = (min - 1) as usize;
    let hi = (max.min(MAX_COLS) as usize).min(widths.len());
    for w in widths.iter_mut().take(hi).skip(lo) {
        *w = px;
    }
}

// ---------------------------------------------------------------------------
// Spreadsheet reader
// ---------------------------------------------------------------------------

/// Reads one page of a spreadsheet or CSV file. When `sheet` is `None`, the
/// first non-empty sheet is selected automatically (falling back to the first).
pub fn read_excel_page(
    path: &Path,
    sheet: Option<&str>,
    start_row: u32,
    row_count: u32,
) -> CoreResult<ExcelPage> {
    if !path.is_file() {
        return Err(CoreError::Other(format!(
            "الملف غير موجود: {}",
            path.display()
        )));
    }
    let ext = path
        .extension()
        .and_then(|e| e.to_str())
        .map(|e| e.to_lowercase())
        .unwrap_or_default();
    match ext.as_str() {
        "csv" | "tsv" => return read_csv_page(path, start_row, row_count),
        "xlsx" | "xlsm" | "xlam" | "xls" | "xla" | "xlsb" | "ods" => {}
        _ => {
            return Err(CoreError::Other(format!(
                "صيغة جدول غير مدعومة: .{ext}"
            )))
        }
    }

    let mut wb: Sheets<BufReader<File>> = open_workbook_auto(path)
        .map_err(|e| CoreError::Other(format!("Excel open failed: {e}")))?;
    let sheet_names = wb.sheet_names();
    if sheet_names.is_empty() {
        return Err(CoreError::Other("المصنف لا يحتوي على أوراق عمل.".to_string()));
    }

    let mut sheets: Vec<ExcelSheetInfo> = Vec::with_capacity(sheet_names.len());
    for name in &sheet_names {
        let info = match wb.worksheet_range(name) {
            Ok(range) => {
                let non_empty = range.used_cells().next().is_some();
                let (row_count, col_count) = match (range.start(), range.end()) {
                    (Some(_), Some((er, ec))) => {
                        (er.saturating_add(1), (ec + 1).min(MAX_COLS))
                    }
                    _ => (0, 0),
                };
                ExcelSheetInfo {
                    name: name.clone(),
                    non_empty,
                    row_count: if non_empty { row_count } else { 0 },
                    col_count: if non_empty { col_count } else { 0 },
                }
            }
            Err(_) => ExcelSheetInfo {
                name: name.clone(),
                non_empty: false,
                row_count: 0,
                col_count: 0,
            },
        };
        sheets.push(info);
    }

    let chosen = match sheet {
        Some(req) if sheet_names.iter().any(|n| n == req) => req.to_string(),
        _ => sheets
            .iter()
            .find(|s| s.non_empty)
            .map(|s| s.name.clone())
            .unwrap_or_else(|| sheet_names[0].clone()),
    };
    let chosen_info = sheets
        .iter()
        .find(|s| s.name == chosen)
        .cloned()
        .unwrap_or(ExcelSheetInfo {
            name: chosen.clone(),
            non_empty: false,
            row_count: 0,
            col_count: 0,
        });

    let range = wb
        .worksheet_range(&chosen)
        .map_err(|e| CoreError::Other(format!("Excel sheet read failed: {e}")))?;

    let total_rows = if chosen_info.non_empty {
        chosen_info.row_count
    } else {
        0
    };
    let total_cols = if chosen_info.non_empty {
        chosen_info.col_count.min(MAX_COLS)
    } else {
        0
    };

    let start = start_row.min(total_rows);
    let end = start
        .saturating_add(row_count.clamp(1, 2000))
        .min(total_rows);
    let mut rows: Vec<ExcelRow> = Vec::with_capacity((end - start) as usize);
    for r in start..end {
        let mut cells = Vec::new();
        for c in 0..total_cols {
            if let Some(data) = range.get_value((r, c)) {
                if let Some(cell) = convert_data(r, c, data) {
                    cells.push(cell);
                }
            }
        }
        rows.push(ExcelRow { r, cells });
    }

    let all_merges: Vec<ExcelMerge> = {
        let dims: Vec<Dimensions> = match &mut wb {
            Sheets::Xlsx(x) => x.merge_cells_by_sheet_name(&chosen).unwrap_or_default(),
            Sheets::Xls(x) => x.merge_cells_by_sheet_name(&chosen).unwrap_or_default(),
            Sheets::Xlsb(x) => x.merge_cells_by_sheet_name(&chosen).unwrap_or_default(),
            Sheets::Ods(_) => Vec::new(),
        };
        dims.into_iter()
            .map(|d| ExcelMerge {
                r1: d.start.0.min(d.end.0),
                c1: d.start.1.min(d.end.1),
                r2: d.start.0.max(d.end.0),
                c2: d.start.1.max(d.end.1),
            })
            .filter(|m| m.c1 < MAX_COLS)
            .collect()
    };
    let page_last_row = end.saturating_sub(1);
    let merges: Vec<ExcelMerge> = if total_rows == 0 {
        Vec::new()
    } else {
        all_merges
            .into_iter()
            .filter(|m| m.r2 >= start && m.r1 <= page_last_row)
            .collect()
    };

    let (col_widths, frozen_rows, frozen_cols) = if ext == "xlsx" || ext == "xlsm" || ext == "xlam" {
        match parse_xlsx_sheet_meta(path, &chosen, total_cols) {
            Some(meta) => (
                meta.widths,
                meta.frozen_rows.min(total_rows),
                meta.frozen_cols.min(total_cols),
            ),
            None => (
                vec![DEFAULT_COL_WIDTH; total_cols as usize],
                0,
                0,
            ),
        }
    } else {
        (vec![DEFAULT_COL_WIDTH; total_cols as usize], 0, 0)
    };

    let format = match ext.as_str() {
        "xlsm" | "xlam" => "xlsx".to_string(),
        other => other.to_string(),
    };

    Ok(ExcelPage {
        file_name: file_name_of(path),
        format,
        encoding: None,
        sheets,
        sheet: chosen,
        start_row: start,
        total_rows,
        total_cols,
        rows,
        merges,
        col_widths,
        frozen_rows,
        frozen_cols,
        has_more: end < total_rows,
    })
}

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;
    use tempfile::TempDir;

    const CONTENT_TYPES: &str = r#"<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
<Override PartName="/xl/worksheets/sheet2.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>
<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>
</Types>"#;

    const ROOT_RELS: &str = r#"<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>
</Relationships>"#;

    const WORKBOOK: &str = r#"<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
<sheets>
<sheet name="Empty" sheetId="1" r:id="rId1"/>
<sheet name="التقرير" sheetId="2" r:id="rId2"/>
</sheets>
</workbook>"#;

    const WORKBOOK_RELS: &str = r#"<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>
<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet2.xml"/>
<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/>
<Relationship Id="rId4" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
</Relationships>"#;

    const SHARED_STRINGS: &str = r#"<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="3" uniqueCount="3">
<si><t>التقرير</t></si>
<si><t>café</t></si>
<si><t>بند</t></si>
</sst>"#;

    const STYLES: &str = r#"<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
<fonts count="1"><font><sz val="11"/><name val="Calibri"/></font></fonts>
<fills count="1"><fill><patternFill patternType="none"/></fill></fills>
<borders count="1"><border/></borders>
<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="2">
<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>
<xf numFmtId="14" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>
</cellXfs>
</styleSheet>"#;

    const SHEET_EMPTY: &str = r#"<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData/></worksheet>"#;

    const SHEET_REPORT: &str = r#"<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>
<cols><col min="1" max="1" width="20" customWidth="1"/><col min="2" max="3" width="10.5" customWidth="1"/></cols>
<sheetData>
<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>2</v></c></row>
<row r="2"><c r="A2"><v>100</v></c><c r="B2"><v>1234.5</v></c><c r="C2" t="s"><v>1</v></c></row>
<row r="3"><c r="A3" s="1"><v>46023</v></c><c r="B3" t="b"><v>1</v></c></row>
<row r="4"><c r="C4" t="s"><v>2</v></c></row>
</sheetData>
<mergeCells count="2"><mergeCell ref="A1:C1"/><mergeCell ref="A3:A4"/></mergeCells>
</worksheet>"#;

    fn add_file(zip: &mut zip::ZipWriter<File>, name: &str, content: &str) {
        let opts = zip::write::SimpleFileOptions::default()
            .compression_method(zip::CompressionMethod::Deflated);
        zip.start_file(name, opts).unwrap();
        zip.write_all(content.as_bytes()).unwrap();
    }

    fn write_fixture_xlsx(path: &Path) {
        let file = File::create(path).unwrap();
        let mut zip = zip::ZipWriter::new(file);
        add_file(&mut zip, "[Content_Types].xml", CONTENT_TYPES);
        add_file(&mut zip, "_rels/.rels", ROOT_RELS);
        add_file(&mut zip, "xl/workbook.xml", WORKBOOK);
        add_file(&mut zip, "xl/_rels/workbook.xml.rels", WORKBOOK_RELS);
        add_file(&mut zip, "xl/sharedStrings.xml", SHARED_STRINGS);
        add_file(&mut zip, "xl/styles.xml", STYLES);
        add_file(&mut zip, "xl/worksheets/sheet1.xml", SHEET_EMPTY);
        add_file(&mut zip, "xl/worksheets/sheet2.xml", SHEET_REPORT);
        zip.finish().unwrap();
    }

    #[test]
    fn column_letters_and_cell_refs() {
        assert_eq!(col_letter(0), "A");
        assert_eq!(col_letter(25), "Z");
        assert_eq!(col_letter(26), "AA");
        assert_eq!(col_letter(27), "AB");
        assert_eq!(col_letter(51), "AZ");
        assert_eq!(col_letter(52), "BA");
        assert_eq!(col_letter(701), "ZZ");
        assert_eq!(parse_cell_ref("A1"), Some((0, 0)));
        assert_eq!(parse_cell_ref("C4"), Some((3, 2)));
        assert_eq!(parse_cell_ref("AA10"), Some((9, 26)));
        assert_eq!(parse_cell_ref("ZZ701"), Some((700, 701)));
        assert_eq!(parse_cell_ref("bad"), None);
        assert_eq!(format_number(1234.5), "1234.5");
        assert_eq!(format_number(100.0), "100");
        assert_eq!(format_number(0.1 + 0.2), "0.3");
        assert_eq!(format_number(-0.0), "0");
    }

    #[test]
    fn xlsx_auto_selects_first_non_empty_sheet_with_merges_widths_and_dates() {
        let tmp = TempDir::new().unwrap();
        let path = tmp.path().join("report.xlsx");
        write_fixture_xlsx(&path);

        let page = read_excel_page(&path, None, 0, 100).unwrap();
        assert_eq!(page.sheets.len(), 2);
        assert!(!page.sheets[0].non_empty);
        assert!(page.sheets[1].non_empty);
        assert_eq!(page.sheet, "التقرير");
        assert_eq!(page.format, "xlsx");
        assert_eq!(page.total_rows, 4);
        assert_eq!(page.total_cols, 3);
        assert_eq!(page.frozen_rows, 1);
        assert_eq!(page.frozen_cols, 0);
        // Widths: col A = 20*7+5 = 145; B,C = 10.5*7+5 = 78.5.
        assert_eq!(page.col_widths, vec![145.0, 78.5, 78.5]);
        // Merged ranges.
        assert_eq!(
            page.merges,
            vec![
                ExcelMerge { r1: 0, c1: 0, r2: 0, c2: 2 },
                ExcelMerge { r1: 2, c1: 0, r2: 3, c2: 0 },
            ]
        );
        // Row 1 cells.
        let cell = |r: u32, c: u32| -> Option<ExcelCell> {
            page.rows
                .iter()
                .find(|row| row.r == r)
                .and_then(|row| row.cells.iter().find(|cl| cl.c == c).cloned())
        };
        let a1 = cell(0, 0).unwrap();
        assert_eq!(a1.value, "التقرير");
        assert_eq!(a1.kind, "text");
        let b2 = cell(1, 1).unwrap();
        assert_eq!(b2.value, "1234.5");
        assert_eq!(b2.kind, "number");
        assert_eq!(b2.numeric, Some(1234.5));
        assert_eq!(b2.align, "right");
        assert_eq!(cell(1, 0).unwrap().value, "100");
        let c2 = cell(1, 2).unwrap();
        assert_eq!(c2.value, "café");
        // Date cell (serial 46023 = 2026-01-01) and boolean cell.
        let a3 = cell(2, 0).unwrap();
        assert_eq!(a3.kind, "date");
        assert_eq!(a3.value, "2026-01-01");
        let b3 = cell(2, 1).unwrap();
        assert_eq!(b3.kind, "bool");
        assert_eq!(b3.value, "TRUE");
        let c4 = cell(3, 2).unwrap();
        assert_eq!(c4.value, "بند");

        // Paging preserves real 1-based row numbers (0-based indices here +1 in UI).
        let p2 = read_excel_page(&path, Some("التقرير"), 2, 2).unwrap();
        assert_eq!(p2.start_row, 2);
        assert_eq!(p2.rows.iter().map(|r| r.r).collect::<Vec<_>>(), vec![2, 3]);
        assert!(!p2.has_more);
        let p3 = read_excel_page(&path, Some("التقرير"), 0, 2).unwrap();
        assert!(p3.has_more);
        // Merges filtered to page: page rows 2..3 includes A3:A4 (starts at row 2).
        assert_eq!(p2.merges, vec![ExcelMerge { r1: 2, c1: 0, r2: 3, c2: 0 }]);

        // Unknown sheet name falls back to the auto-selected sheet.
        let fallback = read_excel_page(&path, Some("Nope"), 0, 10).unwrap();
        assert_eq!(fallback.sheet, "التقرير");

        // Explicit empty sheet returns zero rows.
        let empty = read_excel_page(&path, Some("Empty"), 0, 10).unwrap();
        assert_eq!(empty.total_rows, 0);
        assert!(empty.rows.is_empty());
    }

    #[test]
    fn csv_auto_detects_utf8_bom_cp1256_and_latin1() {
        // UTF-8 with BOM.
        let mut bom = vec![0xEF, 0xBB, 0xBF];
        bom.extend_from_slice("الاسم,القيمة\nمشروع,25\n".as_bytes());
        let (text, enc) = decode_csv_bytes(&bom);
        assert_eq!(enc, "utf-8-bom");
        assert!(!text.starts_with('\u{feff}'));
        assert!(text.contains("الاسم"));

        // Plain UTF-8.
        let (text, enc) = decode_csv_bytes("name,value\nalpha,1\n".as_bytes());
        assert_eq!(enc, "utf-8");
        assert!(text.contains("alpha"));

        // CP1256 (Arabic) bytes.
        let (cp1256, _, _) = encoding_rs::WINDOWS_1256.encode("تصنيع,100\nبند,20\n");
        let (text, enc) = decode_csv_bytes(&cp1256);
        assert_eq!(enc, "windows-1256");
        assert!(text.contains("تصنيع"));

        // Latin-1 / Windows-1252 bytes (invalid UTF-8).
        let latin = b"caf\xe9,2\nna\xefve,3\n";
        let (text, enc) = decode_csv_bytes(latin);
        assert_eq!(enc, "windows-1252");
        assert!(text.contains("café"));
        assert!(text.contains("naïve"));

        // CSV page reading with CP1256 Arabic content + numeric detection.
        let tmp = TempDir::new().unwrap();
        let path = tmp.path().join("جدول.csv");
        std::fs::write(&path, &cp1256).unwrap();
        let page = read_excel_page(&path, None, 0, 50).unwrap();
        assert_eq!(page.format, "csv");
        assert_eq!(page.encoding.as_deref(), Some("windows-1256"));
        assert_eq!(page.sheet, "CSV");
        assert_eq!(page.total_rows, 2);
        assert_eq!(page.total_cols, 2);
        let a1 = page.rows[0].cells.iter().find(|c| c.c == 0).unwrap();
        assert_eq!(a1.value, "تصنيع");
        assert_eq!(a1.kind, "text");
        let b1 = page.rows[0].cells.iter().find(|c| c.c == 1).unwrap();
        assert_eq!(b1.value, "100");
        assert_eq!(b1.kind, "number");
        assert_eq!(b1.align, "right");
        // Leading zeros stay text.
        let path2 = tmp.path().join("codes.csv");
        std::fs::write(&path2, "code;name\n0012;A\n").unwrap();
        let p2 = read_excel_page(&path2, None, 0, 10).unwrap();
        let code = p2.rows[1].cells.iter().find(|c| c.c == 0).unwrap();
        assert_eq!(code.kind, "text");
        assert_eq!(code.value, "0012");
        let name = p2.rows[1].cells.iter().find(|c| c.c == 1).unwrap();
        assert_eq!(name.value, "A");

        // CSV paging keeps real row numbers.
        let latin_path = tmp.path().join("latin.csv");
        std::fs::write(&latin_path, latin).unwrap();
        let paged = read_excel_page(&latin_path, None, 1, 1).unwrap();
        assert_eq!(paged.start_row, 1);
        assert_eq!(paged.rows.len(), 1);
        assert_eq!(paged.rows[0].r, 1);
        assert_eq!(paged.rows[0].cells[0].value, "naïve");
        assert!(!paged.has_more);
    }
}
