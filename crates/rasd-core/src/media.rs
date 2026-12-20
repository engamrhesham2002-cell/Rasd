//! Pure media helpers shared by the `rasd-media://` protocol and the frontend
//! preview engines: HTTP Range parsing (RFC 9110 §14.1.2 single-range form),
//! MIME guessing and streamable-video extension detection.

/// Result of interpreting a `Range` request header for a file of known length.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RangeOutcome {
    /// Header absent / not a `bytes=` single range → serve `200 OK` with the full body.
    None,
    /// Valid satisfiable range with inclusive `start..=end` byte offsets.
    Partial { start: u64, end: u64 },
    /// Header present and syntactically a byte range, but not satisfiable → `416`.
    Unsatisfiable,
}

/// Parses an HTTP `Range` header value against a file of length `file_len`.
///
/// Supports `bytes=start-end`, `bytes=start-` and `bytes=-suffix`.
/// Multi-range requests are answered with the first range (browsers request a
/// single range for `<video>` seeking). Malformed headers are ignored (`None`).
pub fn parse_range_header(header_value: Option<&str>, file_len: u64) -> RangeOutcome {
    let Some(raw) = header_value else {
        return RangeOutcome::None;
    };
    let raw = raw.trim();
    if raw.is_empty() {
        return RangeOutcome::None;
    }
    let Some(rest) = raw.strip_prefix("bytes=").or_else(|| raw.strip_prefix("BYTES=")) else {
        return RangeOutcome::None;
    };
    let first = rest.split(',').next().unwrap_or("").trim();
    if first.is_empty() {
        return RangeOutcome::None;
    }
    let Some((left, right)) = first.split_once('-') else {
        return RangeOutcome::None;
    };
    let left = left.trim();
    let right = right.trim();

    if file_len == 0 {
        return RangeOutcome::Unsatisfiable;
    }

    if left.is_empty() {
        // Suffix range: last N bytes.
        let Ok(suffix) = right.parse::<u64>() else {
            return RangeOutcome::None;
        };
        if suffix == 0 {
            return RangeOutcome::Unsatisfiable;
        }
        let start = file_len.saturating_sub(suffix);
        return RangeOutcome::Partial {
            start,
            end: file_len - 1,
        };
    }

    let Ok(start) = left.parse::<u64>() else {
        return RangeOutcome::None;
    };
    if right.is_empty() {
        if start >= file_len {
            return RangeOutcome::Unsatisfiable;
        }
        return RangeOutcome::Partial {
            start,
            end: file_len - 1,
        };
    }
    let Ok(end) = right.parse::<u64>() else {
        return RangeOutcome::None;
    };
    if start > end {
        return RangeOutcome::Unsatisfiable;
    }
    if start >= file_len {
        return RangeOutcome::Unsatisfiable;
    }
    RangeOutcome::Partial {
        start,
        end: end.min(file_len - 1),
    }
}

/// Formats a `Content-Range` header value (`bytes start-end/total`).
pub fn content_range_header(start: u64, end: u64, total: u64) -> String {
    format!("bytes {start}-{end}/{total}")
}

/// Caps the number of bytes read per response so a `bytes=start-` request on a
/// multi-GB video never buffers the whole file in memory. The client continues
/// with further range requests.
pub fn cap_range_end(start: u64, end: u64, max_chunk: u64) -> u64 {
    if max_chunk == 0 {
        return end;
    }
    let max_end = start.saturating_add(max_chunk.saturating_sub(1));
    end.min(max_end)
}

/// Extensions streamed natively through the HTML5 `<video>` player.
pub const STREAMABLE_VIDEO_EXTS: [&str; 4] = ["mp4", "webm", "mov", "m4v"];

/// Extensions offered through the external player button.
pub const EXTERNAL_VIDEO_EXTS: [&str; 7] = ["mkv", "avi", "wmv", "flv", "ts", "mpg", "mpeg"];

pub fn ext_lower(path: &std::path::Path) -> String {
    path.extension()
        .and_then(|e| e.to_str())
        .map(|e| e.to_ascii_lowercase())
        .unwrap_or_default()
}

pub fn is_video_path(path: &std::path::Path) -> bool {
    let e = ext_lower(path);
    STREAMABLE_VIDEO_EXTS.contains(&e.as_str()) || EXTERNAL_VIDEO_EXTS.contains(&e.as_str())
}

pub fn is_streamable_video(path: &std::path::Path) -> bool {
    STREAMABLE_VIDEO_EXTS.contains(&ext_lower(path).as_str())
}

pub fn is_audio_path(path: &std::path::Path) -> bool {
    matches!(
        ext_lower(path).as_str(),
        "mp3" | "wav" | "ogg" | "m4a" | "flac" | "aac" | "wma"
    )
}

/// MIME type for a media file served by `rasd-media://`.
pub fn media_mime_for(path: &std::path::Path) -> &'static str {
    match ext_lower(path).as_str() {
        "mp4" | "m4v" => "video/mp4",
        "webm" => "video/webm",
        "mov" => "video/quicktime",
        "mkv" => "video/x-matroska",
        "avi" => "video/x-msvideo",
        "wmv" => "video/x-ms-wmv",
        "flv" => "video/x-flv",
        "ts" => "video/mp2t",
        "mpg" | "mpeg" => "video/mpeg",
        "3gp" => "video/3gpp",
        "mp3" => "audio/mpeg",
        "wav" => "audio/wav",
        "ogg" => "audio/ogg",
        "m4a" => "audio/mp4",
        "flac" => "audio/flac",
        "aac" => "audio/aac",
        "wma" => "audio/x-ms-wma",
        "jpg" | "jpeg" => "image/jpeg",
        "png" => "image/png",
        "webp" => "image/webp",
        "gif" => "image/gif",
        "bmp" => "image/bmp",
        "svg" => "image/svg+xml",
        "pdf" => "application/pdf",
        _ => "application/octet-stream",
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn range_explicit_start_end() {
        assert_eq!(
            parse_range_header(Some("bytes=0-99"), 1000),
            RangeOutcome::Partial { start: 0, end: 99 }
        );
        assert_eq!(
            parse_range_header(Some("bytes=100-199"), 1000),
            RangeOutcome::Partial { start: 100, end: 199 }
        );
        // End beyond EOF is clamped.
        assert_eq!(
            parse_range_header(Some("bytes=900-5000"), 1000),
            RangeOutcome::Partial { start: 900, end: 999 }
        );
        // Single byte.
        assert_eq!(
            parse_range_header(Some("bytes=0-0"), 1000),
            RangeOutcome::Partial { start: 0, end: 0 }
        );
    }

    #[test]
    fn range_open_ended_and_suffix() {
        assert_eq!(
            parse_range_header(Some("bytes=500-"), 1000),
            RangeOutcome::Partial { start: 500, end: 999 }
        );
        assert_eq!(
            parse_range_header(Some("bytes=0-"), 10),
            RangeOutcome::Partial { start: 0, end: 9 }
        );
        assert_eq!(
            parse_range_header(Some("bytes=-500"), 1000),
            RangeOutcome::Partial { start: 500, end: 999 }
        );
        // Suffix larger than the file → whole file.
        assert_eq!(
            parse_range_header(Some("bytes=-5000"), 1000),
            RangeOutcome::Partial { start: 0, end: 999 }
        );
        // Multi-range → first range only.
        assert_eq!(
            parse_range_header(Some("bytes=10-20, 30-40"), 100),
            RangeOutcome::Partial { start: 10, end: 20 }
        );
    }

    #[test]
    fn range_unsatisfiable_and_invalid() {
        assert_eq!(
            parse_range_header(Some("bytes=1000-"), 1000),
            RangeOutcome::Unsatisfiable
        );
        assert_eq!(
            parse_range_header(Some("bytes=2000-3000"), 1000),
            RangeOutcome::Unsatisfiable
        );
        assert_eq!(
            parse_range_header(Some("bytes=50-20"), 1000),
            RangeOutcome::Unsatisfiable
        );
        assert_eq!(
            parse_range_header(Some("bytes=-0"), 1000),
            RangeOutcome::Unsatisfiable
        );
        assert_eq!(
            parse_range_header(Some("bytes=0-10"), 0),
            RangeOutcome::Unsatisfiable
        );
        // Absent / malformed headers are ignored → full response.
        assert_eq!(parse_range_header(None, 1000), RangeOutcome::None);
        assert_eq!(parse_range_header(Some(""), 1000), RangeOutcome::None);
        assert_eq!(parse_range_header(Some("items=0-10"), 1000), RangeOutcome::None);
        assert_eq!(parse_range_header(Some("bytes=abc-def"), 1000), RangeOutcome::None);
        assert_eq!(parse_range_header(Some("bytes=10"), 1000), RangeOutcome::None);
    }

    #[test]
    fn helpers_format_headers_and_cap_chunks() {
        assert_eq!(content_range_header(0, 99, 1000), "bytes 0-99/1000");
        assert_eq!(cap_range_end(0, 9_999_999, 4), 3);
        assert_eq!(cap_range_end(5, 7, 4), 7);
        assert_eq!(cap_range_end(0, 7, 0), 7);
        assert!(is_streamable_video(std::path::Path::new("a.MP4")));
        assert!(!is_streamable_video(std::path::Path::new("a.mkv")));
        assert!(is_video_path(std::path::Path::new("a.mkv")));
        assert_eq!(media_mime_for(std::path::Path::new("a.webm")), "video/webm");
        assert_eq!(media_mime_for(std::path::Path::new("a.mov")), "video/quicktime");
    }
}
