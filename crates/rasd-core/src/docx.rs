//! Word Fast Text Mode — native Rust parsing of `.docx` XML paragraphs &
//! tables (`zip` + `quick-xml`) and a lightweight `.rtf` text extractor.
//! `.doc` (legacy binary) is rendered through Native Visual Mode (Office COM
//! or LibreOffice) instead.

use crate::{CoreError, CoreResult};
use quick_xml::events::Event;
use quick_xml::Reader as XmlReader;
use serde::{Deserialize, Serialize};
use std::fs::File;
use std::io::Read;
use std::path::Path;

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct DocBlock {
    /// `paragraph` | `heading` | `table`
    pub kind: String,
    pub text: String,
    pub style: Option<String>,
    /// Present for `table` blocks.
    pub rows: Vec<Vec<String>>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct WordText {
    pub blocks: Vec<DocBlock>,
    pub paragraph_count: usize,
    pub table_count: usize,
    pub truncated: bool,
    /// `docx` | `rtf`
    pub format: String,
}

fn push_ref_char(out: &mut String, r: &quick_xml::events::BytesRef<'_>) {
    if let Ok(Some(ch)) = r.resolve_char_ref() {
        out.push(ch);
        return;
    }
    match r.as_ref() {
        "amp" => out.push('&'),
        "lt" => out.push('<'),
        "gt" => out.push('>'),
        "quot" => out.push('"'),
        "apos" => out.push('\''),
        "nbsp" => out.push('\u{00A0}'),
        _ => {}
    }
}

fn xml_attr_local(e: &quick_xml::events::BytesStart<'_>, local: &str) -> Option<String> {
    for attr in e.attributes().flatten() {
        if attr.key.local_name().as_ref() == local {
            if let Ok(v) = attr.normalized_value(quick_xml::XmlVersion::Implicit1_0) {
                return Some(v.into_owned());
            }
        }
    }
    None
}

/// Parses the `word/document.xml` payload of a `.docx` package.
pub fn parse_docx_document_xml(xml: &str) -> WordText {
    let mut blocks: Vec<DocBlock> = Vec::new();
    let mut paragraph_count = 0usize;
    let mut table_count = 0usize;
    let mut truncated = false;

    let mut in_text = false;
    let mut para_text = String::new();
    let mut para_style: Option<String> = None;

    let mut in_table = false;
    let mut rows: Vec<Vec<String>> = Vec::new();
    let mut current_row: Vec<String> = Vec::new();
    let mut current_cell: Option<String> = None;
    let mut in_cell_paragraph = false;
    let mut cell_para_text = String::new();

    let mut reader = XmlReader::from_str(xml);
    loop {
        match reader.read_event() {
            Ok(Event::Start(e)) => {
                let local = e.local_name();
                match local.as_ref() {
                    "tbl" => {
                        if !in_table {
                            in_table = true;
                            rows.clear();
                        }
                    }
                    "tr" if in_table => current_row.clear(),
                    "tc" if in_table => current_cell = Some(String::new()),
                    "p" => {
                        if in_table {
                            if !in_cell_paragraph {
                                cell_para_text.clear();
                            }
                            in_cell_paragraph = true;
                        } else {
                            para_text.clear();
                            para_style = None;
                        }
                    }
                    "pStyle" => {
                        let val = xml_attr_local(&e, "val");
                        if in_table {
                            if let Some(v) = val {
                                if is_heading_style(&v) {
                                }
                            }
                        } else {
                            para_style = val;
                        }
                    }
                    "t" => in_text = true,
                    "tab" => {
                        if in_text {
                            push_text_target(&mut para_text, &mut cell_para_text, in_table, '\t');
                        }
                    }
                    "br" | "cr" => {
                        push_text_target(&mut para_text, &mut cell_para_text, in_table, '\n');
                    }
                    _ => {}
                }
            }
            Ok(Event::Empty(e)) => {
                let local = e.local_name();
                match local.as_ref() {
                    "pStyle" => {
                        let val = xml_attr_local(&e, "val");
                        if in_table {
                            if let Some(v) = val {
                                if is_heading_style(&v) {
                                }
                            }
                        } else {
                            para_style = val;
                        }
                    }
                    "tab" => {
                        push_text_target(&mut para_text, &mut cell_para_text, in_table, '\t');
                    }
                    "br" | "cr" => {
                        push_text_target(&mut para_text, &mut cell_para_text, in_table, '\n');
                    }
                    _ => {}
                }
            }
            Ok(Event::Text(t)) => {
                if in_text {
                    let content = t.xml10_content();
                    if in_table {
                        if in_cell_paragraph {
                            cell_para_text.push_str(&content);
                        }
                    } else {
                        para_text.push_str(&content);
                    }
                }
            }
            Ok(Event::CData(t)) => {
                if in_text {
                    let content = t.xml10_content();
                    if in_table {
                        if in_cell_paragraph {
                            cell_para_text.push_str(&content);
                        }
                    } else {
                        para_text.push_str(&content);
                    }
                }
            }
            Ok(Event::GeneralRef(r)) => {
                if in_text {
                    let mut tmp = String::new();
                    push_ref_char(&mut tmp, &r);
                    if in_table {
                        if in_cell_paragraph {
                            cell_para_text.push_str(&tmp);
                        }
                    } else {
                        para_text.push_str(&tmp);
                    }
                }
            }
            Ok(Event::End(e)) => {
                let local = e.local_name();
                match local.as_ref() {
                    "t" => in_text = false,
                    "p" => {
                        if in_table {
                            if in_cell_paragraph {
                                let text = cell_para_text.trim().to_string();
                                if let Some(cell) = current_cell.as_mut() {
                                    if !text.is_empty() {
                                        if !cell.is_empty() {
                                            cell.push('\n');
                                        }
                                        cell.push_str(&text);
                                    }
                                }
                                cell_para_text.clear();
                                in_cell_paragraph = false;
                            }
                        } else {
                            let text = para_text.trim_end_matches(['\r', '\n']).trim().to_string();
                            if !text.is_empty() && blocks.len() < 6000 {
                                let style = para_style.clone();
                                let kind = if style.as_deref().map(is_heading_style).unwrap_or(false) {
                                    "heading"
                                } else {
                                    "paragraph"
                                };
                                blocks.push(DocBlock {
                                    kind: kind.to_string(),
                                    text,
                                    style,
                                    rows: Vec::new(),
                                });
                                paragraph_count += 1;
                            } else if blocks.len() >= 6000 {
                                truncated = true;
                            }
                            para_text.clear();
                            para_style = None;
                        }
                    }
                    "tc" if in_table => {
                        let cell = current_cell.take().unwrap_or_default();
                        current_row.push(cell.trim().to_string());
                    }
                    "tr" if in_table => {
                        if !current_row.is_empty() {
                            rows.push(std::mem::take(&mut current_row));
                        }
                    }
                    "tbl" if in_table => {
                        in_table = false;
                        if !rows.is_empty() {
                            table_count += 1;
                            blocks.push(DocBlock {
                                kind: "table".to_string(),
                                text: String::new(),
                                style: None,
                                rows: std::mem::take(&mut rows),
                            });
                        }
                        current_row.clear();
                        current_cell = None;
                        in_cell_paragraph = false;
                    }
                    _ => {}
                }
            }
            Ok(Event::Eof) => break,
            Err(_) => break,
            _ => {}
        }
    }

    WordText {
        blocks,
        paragraph_count,
        table_count,
        truncated,
        format: "docx".to_string(),
    }
}

fn push_text_target(
    para_text: &mut String,
    cell_para_text: &mut String,
    in_table: bool,
    ch: char,
) {
    if in_table {
        cell_para_text.push(ch);
    } else {
        para_text.push(ch);
    }
}

fn is_heading_style(style: &str) -> bool {
    let lower = style.to_lowercase();
    lower.starts_with("heading") || lower == "title" || lower == "subtitle" || lower == "عنوان"
}

/// Reads a `.docx` file and extracts paragraphs and tables.
pub fn read_docx_text(path: &Path) -> CoreResult<WordText> {
    let file = File::open(path)?;
    let mut zip = zip::ZipArchive::new(file)
        .map_err(|e| CoreError::Other(format!("DOCX open failed: {e}")))?;
    let mut doc = zip
        .by_name("word/document.xml")
        .map_err(|_| CoreError::Other("DOCX document.xml not found".to_string()))?;
    let mut bytes = Vec::new();
    doc.read_to_end(&mut bytes)?;
    let xml = String::from_utf8_lossy(&bytes);
    let mut parsed = parse_docx_document_xml(&xml);
    if parsed.blocks.is_empty() {
        // Some producers split body content into alternative parts — try main document only.
        parsed.format = "docx".to_string();
    }
    Ok(parsed)
}

// ---------------------------------------------------------------------------
// RTF text extractor
// ---------------------------------------------------------------------------

struct RtfState {
    skip: bool,
    uc: usize,
}

/// Extracts plain text from an RTF byte stream (Wordpad / Word `.rtf`).
pub fn rtf_to_text(bytes: &[u8]) -> String {
    let src = String::from_utf8_lossy(bytes);
    let chars: Vec<char> = src.chars().collect();
    let mut out = String::new();
    let mut pending_bytes: Vec<u8> = Vec::new();
    let mut codepage_arabic = false;
    let mut stack: Vec<RtfState> = Vec::new();
    let mut state = RtfState {
        skip: false,
        uc: 1,
    };
    let mut skip_chars: usize = 0;
    let mut i = 0usize;
    let n = chars.len();

    let flush_bytes = |pending: &mut Vec<u8>, out: &mut String, arabic: bool| {
        if pending.is_empty() {
            return;
        }
        let decoded = if arabic {
            encoding_rs::WINDOWS_1256.decode(pending).0.into_owned()
        } else {
            encoding_rs::WINDOWS_1252.decode(pending).0.into_owned()
        };
        out.push_str(&decoded);
        pending.clear();
    };

    while i < n {
        let ch = chars[i];
        if ch == '{' {
            flush_bytes(&mut pending_bytes, &mut out, codepage_arabic);
            stack.push(RtfState {
                skip: state.skip,
                uc: state.uc,
            });
            // Detect destination groups that must be skipped entirely.
            if i + 1 < n && chars[i + 1] == '\\' {
                let mut j = i + 2;
                if j < n && chars[j] == '*' {
                    state.skip = true;
                } else {
                    let mut word = String::new();
                    while j < n && chars[j].is_ascii_alphabetic() {
                        word.push(chars[j]);
                        j += 1;
                    }
                    if is_rtf_skip_destination(&word) {
                        state.skip = true;
                    }
                }
            }
            i += 1;
            continue;
        }
        if ch == '}' {
            flush_bytes(&mut pending_bytes, &mut out, codepage_arabic);
            if let Some(prev) = stack.pop() {
                state = prev;
            }
            i += 1;
            continue;
        }
        if ch == '\r' || ch == '\n' {
            i += 1;
            continue;
        }
        if ch != '\\' {
            if skip_chars > 0 {
                skip_chars -= 1;
                i += 1;
                continue;
            }
            if !state.skip {
                flush_bytes(&mut pending_bytes, &mut out, codepage_arabic);
                out.push(ch);
            }
            i += 1;
            continue;
        }
        // Control sequence.
        i += 1;
        if i >= n {
            break;
        }
        let c = chars[i];
        match c {
            '\\' | '{' | '}' => {
                if !state.skip {
                    flush_bytes(&mut pending_bytes, &mut out, codepage_arabic);
                    out.push(c);
                }
                i += 1;
            }
            '\'' => {
                // Hex byte escape \'hh
                if i + 2 < n {
                    let hex: String = chars[i + 1..i + 3].iter().collect();
                    if let Ok(b) = u8::from_str_radix(&hex, 16) {
                        if !state.skip {
                            if skip_chars > 0 {
                                skip_chars -= 1;
                            } else {
                                pending_bytes.push(b);
                            }
                        }
                    }
                    i += 3;
                } else {
                    i += 1;
                }
            }
            '~' | '_' => {
                if !state.skip {
                    flush_bytes(&mut pending_bytes, &mut out, codepage_arabic);
                    out.push(' ');
                }
                i += 1;
            }
            '-' => {
                i += 1;
            }
            '*' => {
                state.skip = true;
                i += 1;
            }
            c if c.is_ascii_alphabetic() => {
                let mut word = String::new();
                while i < n && chars[i].is_ascii_alphabetic() {
                    word.push(chars[i]);
                    i += 1;
                }
                let mut num_str = String::new();
                if i < n && (chars[i] == '-' || chars[i].is_ascii_digit()) {
                    num_str.push(chars[i]);
                    i += 1;
                    while i < n && chars[i].is_ascii_digit() {
                        num_str.push(chars[i]);
                        i += 1;
                    }
                }
                if i < n && chars[i] == ' ' {
                    i += 1;
                }
                let param: i32 = num_str.parse().unwrap_or(0);
                match word.as_str() {
                    "ansicpg" => {
                        codepage_arabic = param == 1256;
                    }
                    "uc" => {
                        state.uc = param.max(0) as usize;
                        skip_chars = 0;
                    }
                    "u" => {
                        if !state.skip {
                            flush_bytes(&mut pending_bytes, &mut out, codepage_arabic);
                            let code = if param < 0 { param + 65536 } else { param } as u32;
                            if let Some(uc) = char::from_u32(code) {
                                out.push(uc);
                            } else {
                                out.push('\u{FFFD}');
                            }
                        }
                        skip_chars = state.uc;
                    }
                    "par" | "line" | "sect" | "page" => {
                        if !state.skip {
                            flush_bytes(&mut pending_bytes, &mut out, codepage_arabic);
                            out.push('\n');
                        }
                    }
                    "tab" => {
                        if !state.skip {
                            flush_bytes(&mut pending_bytes, &mut out, codepage_arabic);
                            out.push('\t');
                        }
                    }
                    "emdash" => {
                        if !state.skip {
                            flush_bytes(&mut pending_bytes, &mut out, codepage_arabic);
                            out.push('—');
                        }
                    }
                    "endash" => {
                        if !state.skip {
                            flush_bytes(&mut pending_bytes, &mut out, codepage_arabic);
                            out.push('–');
                        }
                    }
                    "bullet" => {
                        if !state.skip {
                            flush_bytes(&mut pending_bytes, &mut out, codepage_arabic);
                            out.push('•');
                        }
                    }
                    "bin" => {
                        let count = param.max(0) as usize;
                        i = (i + count).min(n);
                    }
                    "fonttbl" | "colortbl" | "stylesheet" | "info" | "pict" | "object"
                    | "header" | "footer" | "listtable" | "listoverridetable"
                    | "rsidtbl" | "generator" | "themedata" | "colorschememapping"
                    | "latentstyles" | "datastore" | "xmlnstbl" | "fldinst" => {
                        state.skip = true;
                    }
                    _ => {}
                }
            }
            _ => {
                // Escaped literal control symbol (e.g. `\ ` or `\;`).
                i += 1;
            }
        }
    }
    flush_bytes(&mut pending_bytes, &mut out, codepage_arabic);
    out
}

fn is_rtf_skip_destination(word: &str) -> bool {
    matches!(
        word,
        "fonttbl"
            | "colortbl"
            | "stylesheet"
            | "info"
            | "pict"
            | "object"
            | "header"
            | "footer"
            | "headerl"
            | "headerr"
            | "footerl"
            | "footerr"
            | "listtable"
            | "listoverridetable"
            | "rsidtbl"
            | "generator"
            | "themedata"
            | "colorschememapping"
            | "latentstyles"
            | "datastore"
            | "xmlnstbl"
            | "fldinst"
            | "pntext"
            | "pn"
            | "listtext"
    )
}

/// Converts extracted RTF text into paragraph blocks.
pub fn read_rtf_text(path: &Path) -> CoreResult<WordText> {
    let bytes = std::fs::read(path)?;
    let text = rtf_to_text(&bytes);
    let mut blocks: Vec<DocBlock> = Vec::new();
    let mut paragraph_count = 0usize;
    for line in text.lines() {
        let trimmed = line.trim();
        if trimmed.is_empty() {
            continue;
        }
        blocks.push(DocBlock {
            kind: "paragraph".to_string(),
            text: trimmed.to_string(),
            style: None,
            rows: Vec::new(),
        });
        paragraph_count += 1;
    }
    Ok(WordText {
        blocks,
        paragraph_count,
        table_count: 0,
        truncated: false,
        format: "rtf".to_string(),
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;
    use tempfile::TempDir;

    const DOC_XML: &str = r#"<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
<w:body>
<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>تقرير المشروع</w:t></w:r></w:p>
<w:p><w:r><w:t xml:space="preserve">This is  a </w:t></w:r><w:r><w:t>test &amp; sample</w:t></w:r></w:p>
<w:p><w:r><w:t>Line A</w:t><w:br/><w:t>Line B</w:t><w:tab/><w:t>Col</w:t></w:r></w:p>
<w:tbl>
<w:tr><w:tc><w:p><w:r><w:t>البند</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>القيمة</w:t></w:r></w:p></w:tc></w:tr>
<w:tr><w:tc><w:p><w:r><w:t>حديد</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>1200</w:t></w:r></w:p></w:tc></w:tr>
</w:tbl>
</w:body></w:document>"#;

    #[test]
    fn docx_fast_text_extracts_paragraphs_and_tables() {
        let parsed = parse_docx_document_xml(DOC_XML);
        assert_eq!(parsed.paragraph_count, 3);
        assert_eq!(parsed.table_count, 1);
        assert_eq!(parsed.format, "docx");
        assert_eq!(parsed.blocks.len(), 4);
        assert_eq!(parsed.blocks[0].kind, "heading");
        assert_eq!(parsed.blocks[0].text, "تقرير المشروع");
        assert_eq!(parsed.blocks[0].style.as_deref(), Some("Heading1"));
        assert_eq!(parsed.blocks[1].kind, "paragraph");
        assert_eq!(parsed.blocks[1].text, "This is  a test & sample");
        assert_eq!(parsed.blocks[2].text, "Line A\nLine B\tCol");
        assert_eq!(parsed.blocks[3].kind, "table");
        assert_eq!(
            parsed.blocks[3].rows,
            vec![
                vec!["البند".to_string(), "القيمة".to_string()],
                vec!["حديد".to_string(), "1200".to_string()],
            ]
        );

        // End-to-end through a real zip package on disk.
        let tmp = TempDir::new().unwrap();
        let path = tmp.path().join("doc.docx");
        {
            let file = File::create(&path).unwrap();
            let mut zip = zip::ZipWriter::new(file);
            let opts = zip::write::SimpleFileOptions::default();
            zip.start_file("word/document.xml", opts).unwrap();
            zip.write_all(DOC_XML.as_bytes()).unwrap();
            zip.finish().unwrap();
        }
        let from_disk = read_docx_text(&path).unwrap();
        assert_eq!(from_disk.paragraph_count, 3);
        assert_eq!(from_disk.table_count, 1);
    }

    #[test]
    fn rtf_extracts_unicode_arabic_and_skips_destinations() {
        // {\rtf1\ansi\ansicpg1256 {\fonttbl{\f0 Arial;}} \f0 \u1578?\u1589?\u1606?\u1610?\u1593? 100\par Second\'20line\par}
        let rtf = br#"{\rtf1\ansi\ansicpg1256{\fonttbl{\f0 Arial;}}{\colortbl;\red0\green0\blue0;}{\*\generator Rasd;}\f0 \u1578?\u1589?\u1606?\u1610?\u1593? 100\par Second\'20line\par}"#;
        let text = rtf_to_text(rtf);
        assert!(text.contains("تصنيع 100"), "got: {text:?}");
        assert!(text.contains("Second line"), "got: {text:?}");
        assert!(!text.contains("Arial"));
        assert!(!text.contains("Rasd"));

        let tmp = TempDir::new().unwrap();
        let path = tmp.path().join("note.rtf");
        std::fs::write(&path, rtf).unwrap();
        let parsed = read_rtf_text(&path).unwrap();
        assert_eq!(parsed.format, "rtf");
        assert_eq!(parsed.paragraph_count, 2);
        assert_eq!(parsed.blocks[0].text, "تصنيع 100");
        assert_eq!(parsed.blocks[1].text, "Second line");
    }
}
