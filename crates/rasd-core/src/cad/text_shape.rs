//! Arabic shaping (presentation forms + RTL visual ordering) and runtime font
//! discovery shared by the PNG and vector PDF exporters.
//!
//! The embedded Arabic font is never bundled into the binary: the exporter uses
//! the first available TrueType font (Tahoma / Arial / DejaVu), which keeps the
//! core crates portable and licensing-clean.

use std::path::PathBuf;
use std::sync::{Arc, OnceLock, RwLock};

/// Joining capability of an Arabic letter.
#[derive(Clone, Copy, PartialEq, Eq)]
enum Join {
    /// Connects to both previous and next letters (dual-joining).
    Dual,
    /// Connects only to the previous letter.
    Right,
    /// Non-joining.
    None,
}

struct Forms {
    iso: char,
    fin: char,
    ini: char,
    med: char,
}

fn arabic_forms(c: char) -> Option<(Join, Forms)> {
    // (joining, isolated, final, initial, medial)
    let (join, iso, fin, ini, med) = match c {
        '\u{0621}' => (Join::None, '\u{FE80}', '\u{FE80}', '\u{FE80}', '\u{FE80}'),
        '\u{0622}' => (Join::Right, '\u{FE81}', '\u{FE82}', '\u{FE81}', '\u{FE82}'),
        '\u{0623}' => (Join::Right, '\u{FE83}', '\u{FE84}', '\u{FE83}', '\u{FE84}'),
        '\u{0624}' => (Join::Right, '\u{FE85}', '\u{FE86}', '\u{FE85}', '\u{FE86}'),
        '\u{0625}' => (Join::Right, '\u{FE87}', '\u{FE88}', '\u{FE87}', '\u{FE88}'),
        '\u{0626}' => (Join::Dual, '\u{FE89}', '\u{FE8A}', '\u{FE8B}', '\u{FE8C}'),
        '\u{0627}' => (Join::Right, '\u{FE8D}', '\u{FE8E}', '\u{FE8D}', '\u{FE8E}'),
        '\u{0628}' => (Join::Dual, '\u{FE8F}', '\u{FE90}', '\u{FE91}', '\u{FE92}'),
        '\u{0629}' => (Join::Right, '\u{FE93}', '\u{FE94}', '\u{FE93}', '\u{FE94}'),
        '\u{062A}' => (Join::Dual, '\u{FE95}', '\u{FE96}', '\u{FE97}', '\u{FE98}'),
        '\u{062B}' => (Join::Dual, '\u{FE99}', '\u{FE9A}', '\u{FE9B}', '\u{FE9C}'),
        '\u{062C}' => (Join::Dual, '\u{FE9D}', '\u{FE9E}', '\u{FE9F}', '\u{FEA0}'),
        '\u{062D}' => (Join::Dual, '\u{FEA1}', '\u{FEA2}', '\u{FEA3}', '\u{FEA4}'),
        '\u{062E}' => (Join::Dual, '\u{FEA5}', '\u{FEA6}', '\u{FEA7}', '\u{FEA8}'),
        '\u{062F}' => (Join::Right, '\u{FEA9}', '\u{FEAA}', '\u{FEA9}', '\u{FEAA}'),
        '\u{0630}' => (Join::Right, '\u{FEAB}', '\u{FEAC}', '\u{FEAB}', '\u{FEAC}'),
        '\u{0631}' => (Join::Right, '\u{FEAD}', '\u{FEAE}', '\u{FEAD}', '\u{FEAE}'),
        '\u{0632}' => (Join::Right, '\u{FEAF}', '\u{FEB0}', '\u{FEAF}', '\u{FEB0}'),
        '\u{0633}' => (Join::Dual, '\u{FEB1}', '\u{FEB2}', '\u{FEB3}', '\u{FEB4}'),
        '\u{0634}' => (Join::Dual, '\u{FEB5}', '\u{FEB6}', '\u{FEB7}', '\u{FEB8}'),
        '\u{0635}' => (Join::Dual, '\u{FEB9}', '\u{FEBA}', '\u{FEBB}', '\u{FEBC}'),
        '\u{0636}' => (Join::Dual, '\u{FEBD}', '\u{FEBE}', '\u{FEBF}', '\u{FEC0}'),
        '\u{0637}' => (Join::Dual, '\u{FEC1}', '\u{FEC2}', '\u{FEC3}', '\u{FEC4}'),
        '\u{0638}' => (Join::Dual, '\u{FEC5}', '\u{FEC6}', '\u{FEC7}', '\u{FEC8}'),
        '\u{0639}' => (Join::Dual, '\u{FEC9}', '\u{FECA}', '\u{FECB}', '\u{FECC}'),
        '\u{063A}' => (Join::Dual, '\u{FECD}', '\u{FECE}', '\u{FECF}', '\u{FED0}'),
        '\u{0641}' => (Join::Dual, '\u{FED1}', '\u{FED2}', '\u{FED3}', '\u{FED4}'),
        '\u{0642}' => (Join::Dual, '\u{FED5}', '\u{FED6}', '\u{FED7}', '\u{FED8}'),
        '\u{0643}' => (Join::Dual, '\u{FED9}', '\u{FEDA}', '\u{FEDB}', '\u{FEDC}'),
        '\u{0644}' => (Join::Dual, '\u{FEDD}', '\u{FEDE}', '\u{FEDF}', '\u{FEE0}'),
        '\u{0645}' => (Join::Dual, '\u{FEE1}', '\u{FEE2}', '\u{FEE3}', '\u{FEE4}'),
        '\u{0646}' => (Join::Dual, '\u{FEE5}', '\u{FEE6}', '\u{FEE7}', '\u{FEE8}'),
        '\u{0647}' => (Join::Dual, '\u{FEE9}', '\u{FEEA}', '\u{FEEB}', '\u{FEEC}'),
        '\u{0648}' => (Join::Right, '\u{FEED}', '\u{FEEE}', '\u{FEED}', '\u{FEEE}'),
        '\u{0649}' => (Join::Right, '\u{FEEF}', '\u{FEF0}', '\u{FEEF}', '\u{FEF0}'),
        '\u{064A}' => (Join::Dual, '\u{FEF1}', '\u{FEF2}', '\u{FEF3}', '\u{FEF4}'),
        // Persian / Urdu additions
        '\u{067E}' => (Join::Dual, '\u{FB56}', '\u{FB57}', '\u{FB58}', '\u{FB59}'),
        '\u{0686}' => (Join::Dual, '\u{FB7A}', '\u{FB7B}', '\u{FB7C}', '\u{FB7D}'),
        '\u{0698}' => (Join::Right, '\u{FB8A}', '\u{FB8B}', '\u{FB8A}', '\u{FB8B}'),
        '\u{06AF}' => (Join::Dual, '\u{FB92}', '\u{FB93}', '\u{FB94}', '\u{FB95}'),
        '\u{06A9}' => (Join::Dual, '\u{FB8E}', '\u{FB8F}', '\u{FB90}', '\u{FB91}'),
        '\u{06CC}' => (Join::Dual, '\u{FBFC}', '\u{FBFD}', '\u{FBFE}', '\u{FBFF}'),
        _ => return None,
    };
    Some((
        join,
        Forms {
            iso,
            fin,
            ini,
            med,
        },
    ))
}

fn is_arabic(c: char) -> bool {
    matches!(
        c as u32,
        0x0600..=0x06FF | 0x0750..=0x077F | 0x08A0..=0x08FF | 0xFB50..=0xFDFF | 0xFE70..=0xFEFF
    )
}

fn joins_next(c: char) -> bool {
    matches!(arabic_forms(c), Some((Join::Dual, _)))
}

fn joins_prev(c: char) -> bool {
    matches!(arabic_forms(c), Some((Join::Dual, _)) | Some((Join::Right, _)))
}

/// Shapes a single Arabic word into presentation forms in logical order.
pub fn shape_arabic_word(word: &str) -> Vec<char> {
    let chars: Vec<char> = word.chars().collect();
    let mut out = Vec::with_capacity(chars.len());
    for (i, &c) in chars.iter().enumerate() {
        // Skip combining marks (harakat) in joining analysis; keep them attached.
        let prev = if i > 0 { Some(chars[i - 1]) } else { None };
        let next = chars.get(i + 1).copied();
        let Some((join, forms)) = arabic_forms(c) else {
            out.push(c);
            continue;
        };
        let prev_joins = prev.map(joins_next).unwrap_or(false);
        let next_joins = next.map(joins_prev).unwrap_or(false);
        let shaped = match join {
            Join::Dual => match (prev_joins, next_joins) {
                (true, true) => forms.med,
                (true, false) => forms.fin,
                (false, true) => forms.ini,
                (false, false) => forms.iso,
            },
            Join::Right => {
                if prev_joins {
                    forms.fin
                } else {
                    forms.iso
                }
            }
            Join::None => forms.iso,
        };
        out.push(shaped);
    }
    out
}

/// Converts logical text into visual glyph order suitable for left-to-right
/// drawing: Arabic words are shaped into presentation forms and reversed, and
/// word order is reversed when the text contains Arabic (bidi-lite).
pub fn shape_arabic_visual(text: &str) -> Vec<char> {
    let has_arabic = text.chars().any(is_arabic);
    let single_line: String = text
        .chars()
        .map(|c| if c == '\n' || c == '\r' || c == '\t' { ' ' } else { c })
        .collect();
    if !has_arabic {
        return single_line.chars().collect();
    }
    let words: Vec<&str> = single_line.split(' ').collect();
    let mut visual: Vec<char> = Vec::with_capacity(single_line.len() + 4);
    let mut first = true;
    for word in words.into_iter().rev() {
        if word.is_empty() {
            continue;
        }
        if !first {
            visual.push(' ');
        }
        first = false;
        if word.chars().any(is_arabic) {
            let shaped = shape_arabic_word(word);
            visual.extend(shaped.into_iter().rev());
        } else {
            visual.extend(word.chars());
        }
    }
    visual
}

type CachedFont = Option<Option<Arc<Vec<u8>>>>;

static REGISTERED_FONTS: OnceLock<RwLock<Vec<PathBuf>>> = OnceLock::new();
static FONT_DATA: OnceLock<RwLock<CachedFont>> = OnceLock::new();

fn registered_fonts_slot() -> &'static RwLock<Vec<PathBuf>> {
    REGISTERED_FONTS.get_or_init(|| RwLock::new(Vec::new()))
}

fn font_cache_slot() -> &'static RwLock<CachedFont> {
    FONT_DATA.get_or_init(|| RwLock::new(None))
}

/// Registers OS-provided TrueType font search paths supplied by `rasd-platform`.
/// Invalidates any cached lookup so newly registered platform paths take effect.
pub fn register_font_candidates(paths: Vec<PathBuf>) {
    if let Ok(mut guard) = registered_fonts_slot().write() {
        *guard = paths;
    }
    if let Ok(mut cache) = font_cache_slot().write() {
        *cache = None;
    }
}

fn font_candidates() -> Vec<PathBuf> {
    let mut out = Vec::new();
    if let Ok(explicit) = std::env::var("RASD_CAD_FONT") {
        if !explicit.trim().is_empty() {
            out.push(PathBuf::from(explicit));
        }
    }
    if let Ok(guard) = registered_fonts_slot().read() {
        out.extend(guard.iter().cloned());
    }
    // Generic Unix/FreeDesktop fallbacks (OS-agnostic static paths).
    for p in [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansArabic-Regular.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ] {
        out.push(PathBuf::from(p));
    }
    out
}

fn is_valid_sfnt(bytes: &[u8]) -> bool {
    bytes.len() > 1024
        && (bytes.starts_with(&[0x00, 0x01, 0x00, 0x00]) || bytes.starts_with(b"true"))
}

/// Returns TrueType font bytes for text rendering (`RASD_CAD_FONT` + platform-registered fonts).
pub fn load_font_data() -> Option<Arc<Vec<u8>>> {
    if let Ok(cache) = font_cache_slot().read() {
        if let Some(cached) = cache.as_ref() {
            return cached.clone();
        }
    }
    let found = font_candidates().into_iter().find_map(|p| {
        let bytes = std::fs::read(&p).ok()?;
        is_valid_sfnt(&bytes).then(|| Arc::new(bytes))
    });
    if let Ok(mut cache) = font_cache_slot().write() {
        *cache = Some(found.clone());
    }
    found
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn arabic_letters_join_into_presentation_forms() {
        // "سلام": seen initial, lam medial? (lam connects both sides here) alef final, meem isolated.
        let shaped = shape_arabic_word("سلام");
        assert_eq!(shaped[0], '\u{FEB3}'); // seen initial
        assert_eq!(*shaped.last().unwrap(), '\u{FEE1}'); // meem isolated (after alef which is right-joining only)
        assert_eq!(shaped[1], '\u{FEE0}'); // lam medial (prev dual, next alef joins prev)
        assert_eq!(shaped[2], '\u{FE8E}'); // alef final
        // Non-joining hamza stays isolated.
        let hamza = shape_arabic_word("أحمد");
        assert_eq!(hamza[0], '\u{FE83}');
        assert_eq!(hamza[1], '\u{FEA3}'); // hah initial (prev alef does not join next)
    }

    #[test]
    fn visual_order_reverses_arabic_and_keeps_numbers() {
        let visual = shape_arabic_visual("غرفة 101");
        let s: String = visual.into_iter().collect();
        assert!(s.starts_with("101 "), "visual={s}");
        // Arabic word is reversed visually: ta marbuta (final form) is the first letter
        // of the word, so it appears right after the leading "101 " run.
        assert!(s.contains('\u{FE94}'), "visual={s}");
        assert!(s.starts_with("101 \u{FE94}"), "visual={s}");
        let latin = shape_arabic_visual("A-101");
        assert_eq!(latin.into_iter().collect::<String>(), "A-101");
    }

    #[test]
    fn font_discovery_returns_valid_sfnt_when_available() {
        if let Some(font) = load_font_data() {
            assert!(font.len() > 1024);
            assert_eq!(&font[0..4], &[0x00, 0x01, 0x00, 0x00]);
        }
    }
}
