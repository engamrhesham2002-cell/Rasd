//! `rasd-thumb://` custom URI protocol — serves project covers, fallback project images,
//! cached native bookmark icons and cached website favicons to the webview.
//!
//! Routes (all inside `APP_DATA_DIR` or an explicitly allowed project image):
//! - `/cover/<file>`   → `APP_DATA_DIR/.project_covers/<file>`
//! - `/icon/<file>`    → `APP_DATA_DIR/bookmark_icons/<file>`
//! - `/favicon/<file>` → `APP_DATA_DIR/favicons/<file>`
//! - `/file/<path>`    → absolute raster image path strictly inside the LOG root or
//!   `APP_DATA_DIR` (percent-encoded), image extensions only.
//!
//! Nothing outside those roots is ever served; hidden files are rejected.

use crate::state::AppState;
use percent_encoding::percent_decode_str;
use std::path::{Component, Path, PathBuf};
use tauri::http::{header, Request, Response, StatusCode};
use tauri::{Manager, Runtime};

const IMAGE_EXTS: [&str; 7] = ["png", "jpg", "jpeg", "webp", "gif", "bmp", "svg"];

fn ext_of(path: &Path) -> String {
    path.extension()
        .and_then(|e| e.to_str())
        .map(|e| e.to_ascii_lowercase())
        .unwrap_or_default()
}

fn mime_for(path: &Path) -> &'static str {
    match ext_of(path).as_str() {
        "png" => "image/png",
        "jpg" | "jpeg" => "image/jpeg",
        "webp" => "image/webp",
        "gif" => "image/gif",
        "bmp" => "image/bmp",
        "svg" => "image/svg+xml",
        "ico" => "image/x-icon",
        _ => "application/octet-stream",
    }
}

fn is_safe_file_name(name: &str) -> bool {
    !name.is_empty()
        && !name.starts_with('.')
        && !name.contains('/')
        && !name.contains('\\')
        && !name.contains("..")
        && Path::new(name)
            .components()
            .all(|c| matches!(c, Component::Normal(_)))
}

fn is_image_path(path: &Path) -> bool {
    IMAGE_EXTS.contains(&ext_of(path).as_str())
}

/// Normalizes a path for root-boundary comparisons, stripping Windows verbatim
/// prefixes (`\\?\` and `\\?\UNC\`) and comparing case-insensitively on Windows.
fn norm(path: &Path) -> PathBuf {
    let canon = std::fs::canonicalize(path).unwrap_or_else(|_| path.to_path_buf());
    let text = canon.to_string_lossy();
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

fn is_within(path: &Path, root: &Path) -> bool {
    norm(path).starts_with(norm(root))
}

/// Returns `true` when any segment *inside* `root` starts with `.` (so dot-prefixed
/// OS roots such as Linux `$HOME/.local/share/Rasd/Log` or `.rasd_data` are allowed,
/// while hidden files/folders inside a project or cache subfolder are rejected).
fn has_hidden_relative_segment(path: &Path, root: &Path) -> bool {
    let npath = norm(path);
    let nroot = norm(root);
    match npath.strip_prefix(&nroot) {
        Ok(rel) => rel
            .components()
            .any(|c| matches!(c, Component::Normal(s) if s.to_string_lossy().starts_with('.'))),
        Err(_) => true,
    }
}

fn error_response(status: StatusCode, msg: &str) -> Response<Vec<u8>> {
    Response::builder()
        .status(status)
        .header(header::CONTENT_TYPE, "text/plain; charset=utf-8")
        .header(header::ACCESS_CONTROL_ALLOW_ORIGIN, "*")
        .header(header::CACHE_CONTROL, "no-store")
        .body(msg.as_bytes().to_vec())
        .unwrap_or_else(|_| Response::new(Vec::new()))
}

/// Resolves a `rasd-thumb` request path (without leading slash) into a safe file path.
pub fn resolve_route(state: &AppState, route: &str) -> Result<PathBuf, (StatusCode, String)> {
    let route = route.trim_start_matches('/');
    let (kind, rest) = route.split_once('/').unwrap_or((route, ""));
    let decoded = percent_decode_str(rest)
        .decode_utf8()
        .map_err(|_| (StatusCode::BAD_REQUEST, "invalid utf-8 in path".to_string()))?
        .to_string();

    let app_data = &state.paths.app_data_dir;
    let candidate = match kind {
        "cover" => {
            if !is_safe_file_name(&decoded) {
                return Err((StatusCode::BAD_REQUEST, "invalid cover file name".into()));
            }
            app_data.join(".project_covers").join(&decoded)
        }
        "icon" => {
            if !is_safe_file_name(&decoded) {
                return Err((StatusCode::BAD_REQUEST, "invalid icon file name".into()));
            }
            app_data.join("bookmark_icons").join(&decoded)
        }
        "favicon" => {
            if !is_safe_file_name(&decoded) {
                return Err((StatusCode::BAD_REQUEST, "invalid favicon file name".into()));
            }
            app_data.join("favicons").join(&decoded)
        }
        "file" => {
            if decoded.trim().is_empty() {
                return Err((StatusCode::BAD_REQUEST, "missing file path".into()));
            }
            // Reject `..` segments explicitly before touching the filesystem.
            let raw = PathBuf::from(&decoded);
            if raw.components().any(|c| matches!(c, Component::ParentDir)) {
                return Err((StatusCode::BAD_REQUEST, "invalid path".into()));
            }
            if !is_image_path(&raw) {
                return Err((StatusCode::FORBIDDEN, "only raster images are served".into()));
            }
            let log_root = state.log_root();
            let resolved = if raw.is_absolute() {
                raw
            } else {
                log_root.join(raw)
            };
            let archive_root = app_data.join(".preview_cache").join("archive_temp");
            let covers_root = app_data.join(".project_covers");
            let matched_root = if is_within(&resolved, &log_root) {
                Some(&log_root)
            } else if is_within(&resolved, &archive_root) {
                Some(&archive_root)
            } else if is_within(&resolved, &covers_root) {
                Some(&covers_root)
            } else {
                None
            };
            let Some(root) = matched_root else {
                return Err((StatusCode::FORBIDDEN, "path outside allowed roots".into()));
            };
            if has_hidden_relative_segment(&resolved, root) {
                return Err((StatusCode::FORBIDDEN, "hidden files are not served".into()));
            }
            resolved
        }
        _ => return Err((StatusCode::NOT_FOUND, "unknown thumbnail route".into())),
    };

    if !candidate.is_file() {
        return Err((StatusCode::NOT_FOUND, "image not found".into()));
    }
    let canon = std::fs::canonicalize(&candidate)
        .map_err(|_| (StatusCode::FORBIDDEN, "cannot canonicalize path".into()))?;
    let allowed_covers = app_data.join(".project_covers");
    let allowed_icons = app_data.join("bookmark_icons");
    let allowed_favicons = app_data.join("favicons");
    let allowed_archive = app_data.join(".preview_cache").join("archive_temp");
    let log_root = state.log_root();
    let allowed = match kind {
        "cover" => is_within(&canon, &allowed_covers),
        "icon" => is_within(&canon, &allowed_icons),
        "favicon" => is_within(&canon, &allowed_favicons),
        _ => {
            if is_within(&canon, &log_root) {
                !has_hidden_relative_segment(&canon, &log_root)
            } else if is_within(&canon, &allowed_archive) {
                !has_hidden_relative_segment(&canon, &allowed_archive)
            } else if is_within(&canon, &allowed_covers) {
                !has_hidden_relative_segment(&canon, &allowed_covers)
            } else {
                false
            }
        }
    };
    if !allowed {
        return Err((StatusCode::FORBIDDEN, "resolved path outside allowed roots".into()));
    }
    Ok(canon)
}

/// Tauri protocol handler for `rasd-thumb://`.
pub fn handle_thumb<R: Runtime>(
    ctx: tauri::UriSchemeContext<'_, R>,
    request: Request<Vec<u8>>,
) -> Response<Vec<u8>> {
    let uri = request.uri();
    let raw_path = uri.path().trim_start_matches('/');
    let route = raw_path.to_string();
    if route.is_empty() {
        return error_response(StatusCode::BAD_REQUEST, "missing route");
    }
    let Some(state) = ctx.app_handle().try_state::<AppState>() else {
        return error_response(StatusCode::SERVICE_UNAVAILABLE, "state unavailable");
    };
    match resolve_route(&state, &route) {
        Ok(path) => match std::fs::read(&path) {
            Ok(bytes) => Response::builder()
                .status(StatusCode::OK)
                .header(header::CONTENT_TYPE, mime_for(&path))
                .header(header::ACCESS_CONTROL_ALLOW_ORIGIN, "*")
                .header(header::CACHE_CONTROL, "private, max-age=86400")
                .header(header::X_CONTENT_TYPE_OPTIONS, "nosniff")
                .body(bytes)
                .unwrap_or_else(|_| error_response(StatusCode::INTERNAL_SERVER_ERROR, "response build failed")),
            Err(e) => error_response(StatusCode::NOT_FOUND, &format!("read failed: {e}")),
        },
        Err((status, msg)) => error_response(status, &msg),
    }
}

// ===========================================================================
// `rasd-media://` — HTTP Range streaming for videos/audio and archive temp files
// ===========================================================================
//
// Routes (all strictly inside the LOG root or `APP_DATA_DIR/.preview_cache`):
// - `/video/<percent-encoded abs path>` → streamable media inside LOG or preview cache
// - `/archive/<percent-encoded abs path>` → extracted temp file inside
//   `.preview_cache/archive_temp`
// - `/poster/<file>` → cached ffmpeg video poster in `.preview_cache/video_posters`
//
// `Range: bytes=…` is answered with `206 Partial Content` (+ `Content-Range`,
// `Accept-Ranges: bytes`); each response is capped at 4 MiB so multi-GB videos
// are never buffered whole. Unsatisfiable ranges return `416`.

use rasd_core::media::{
    cap_range_end, content_range_header, is_audio_path, is_video_path, media_mime_for,
    parse_range_header, RangeOutcome,
};

/// Maximum number of bytes returned in one media response.
pub const MEDIA_CHUNK_BYTES: u64 = 4 * 1024 * 1024;
const EXPOSE_RANGE_HEADERS: &str = "Content-Range, Accept-Ranges, Content-Length";

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum MediaRouteKind {
    Stream,
    Archive,
    Poster,
}

/// Resolves a `rasd-media` request path into a canonicalized, allowed file path.
pub fn resolve_media_route(
    route: &str,
    log_root: &Path,
    app_data: &Path,
) -> Result<(PathBuf, MediaRouteKind), (StatusCode, String)> {
    let route = route.trim_start_matches('/');
    let (kind, rest) = route.split_once('/').unwrap_or((route, ""));
    let cache_root = app_data.join(".preview_cache");
    match kind {
        "poster" => {
            let name = percent_decode_str(rest)
                .decode_utf8()
                .map_err(|_| (StatusCode::BAD_REQUEST, "invalid utf-8 in poster name".to_string()))?
                .to_string();
            if !is_safe_file_name(&name) {
                return Err((StatusCode::BAD_REQUEST, "invalid poster name".into()));
            }
            let ext = ext_of(Path::new(&name));
            if !matches!(ext.as_str(), "jpg" | "jpeg" | "png" | "webp") {
                return Err((StatusCode::FORBIDDEN, "poster must be an image".into()));
            }
            let dir = cache_root.join("video_posters");
            let candidate = dir.join(&name);
            if !candidate.is_file() {
                return Err((StatusCode::NOT_FOUND, "poster not found".into()));
            }
            let canon = std::fs::canonicalize(&candidate)
                .map_err(|_| (StatusCode::FORBIDDEN, "cannot canonicalize poster".into()))?;
            if !is_within(&canon, &dir) {
                return Err((StatusCode::FORBIDDEN, "poster outside cache".into()));
            }
            Ok((canon, MediaRouteKind::Poster))
        }
        "video" | "archive" => {
            let decoded = percent_decode_str(rest)
                .decode_utf8()
                .map_err(|_| (StatusCode::BAD_REQUEST, "invalid utf-8 in media path".to_string()))?
                .to_string();
            let decoded = decoded.trim().to_string();
            if decoded.is_empty() {
                return Err((StatusCode::BAD_REQUEST, "missing media path".into()));
            }
            let raw = PathBuf::from(&decoded);
            if raw.components().any(|c| matches!(c, Component::ParentDir)) {
                return Err((StatusCode::BAD_REQUEST, "invalid media path".into()));
            }
            let resolved = if raw.is_absolute() {
                raw
            } else {
                log_root.join(raw)
            };
            if !resolved.is_file() {
                return Err((StatusCode::NOT_FOUND, "media file not found".into()));
            }
            let canon = std::fs::canonicalize(&resolved)
                .map_err(|_| (StatusCode::FORBIDDEN, "cannot canonicalize media path".into()))?;
            let archive_root = cache_root.join("archive_temp");
            let matched_root = if kind == "archive" {
                if is_within(&canon, &archive_root) {
                    Some(archive_root.as_path())
                } else {
                    None
                }
            } else if is_within(&canon, log_root) {
                Some(log_root)
            } else if is_within(&canon, &archive_root) {
                Some(archive_root.as_path())
            } else {
                None
            };
            let Some(root) = matched_root else {
                return Err((StatusCode::FORBIDDEN, "media path outside allowed roots".into()));
            };
            if has_hidden_relative_segment(&canon, root) {
                return Err((StatusCode::FORBIDDEN, "hidden files are not served".into()));
            }
            if kind == "video" && !is_video_path(&canon) && !is_audio_path(&canon) {
                return Err((StatusCode::FORBIDDEN, "only audio/video media files are served".into()));
            }
            let kind = if kind == "archive" {
                MediaRouteKind::Archive
            } else {
                MediaRouteKind::Stream
            };
            Ok((canon, kind))
        }
        _ => Err((StatusCode::NOT_FOUND, "unknown media route".into())),
    }
}

/// Builds an HTTP GET response for a file, honouring a single `Range` header.
#[cfg(test)]
pub fn build_stream_response(
    path: &Path,
    range_header: Option<&str>,
    cache_control: &str,
) -> Response<Vec<u8>> {
    build_stream_response_with_method(path, range_header, cache_control, false)
}

/// Builds an HTTP `GET` or `HEAD` streaming response for a file, honouring `Range`.
pub fn build_stream_response_with_method(
    path: &Path,
    range_header: Option<&str>,
    cache_control: &str,
    head_only: bool,
) -> Response<Vec<u8>> {
    let meta = match std::fs::metadata(path) {
        Ok(m) if m.is_file() => m,
        Ok(_) => return error_response(StatusCode::NOT_FOUND, "not a file"),
        Err(e) => return error_response(StatusCode::NOT_FOUND, &format!("stat failed: {e}")),
    };
    let len = meta.len();
    let mime = media_mime_for(path);
    let outcome = parse_range_header(range_header, len);

    let read_slice = |start: u64, end: u64| -> Result<Vec<u8>, std::io::Error> {
        use std::io::{Read, Seek, SeekFrom};
        let mut file = std::fs::File::open(path)?;
        file.seek(SeekFrom::Start(start))?;
        let take = end.saturating_sub(start).saturating_add(1);
        let mut buf = vec![0u8; take as usize];
        file.read_exact(&mut buf)?;
        Ok(buf)
    };

    match outcome {
        RangeOutcome::None => {
            if len <= MEDIA_CHUNK_BYTES {
                let bytes = if head_only || len == 0 {
                    Vec::new()
                } else {
                    match std::fs::read(path) {
                        Ok(b) => b,
                        Err(e) => {
                            return error_response(
                                StatusCode::INTERNAL_SERVER_ERROR,
                                &format!("read failed: {e}"),
                            );
                        }
                    }
                };
                Response::builder()
                    .status(StatusCode::OK)
                    .header(header::CONTENT_TYPE, mime)
                    .header(header::ACCEPT_RANGES, "bytes")
                    .header(header::CONTENT_LENGTH, len.to_string())
                    .header(header::ACCESS_CONTROL_ALLOW_ORIGIN, "*")
                    .header(header::ACCESS_CONTROL_EXPOSE_HEADERS, EXPOSE_RANGE_HEADERS)
                    .header(header::CACHE_CONTROL, cache_control)
                    .header(header::X_CONTENT_TYPE_OPTIONS, "nosniff")
                    .body(bytes)
                    .unwrap_or_else(|_| {
                        error_response(StatusCode::INTERNAL_SERVER_ERROR, "response build failed")
                    })
            } else {
                // Huge file without a Range header: answer with the first chunk as 206.
                let start = 0u64;
                let end = cap_range_end(start, len - 1, MEDIA_CHUNK_BYTES);
                let chunk_len = end.saturating_sub(start).saturating_add(1);
                let bytes = if head_only {
                    Vec::new()
                } else {
                    match read_slice(start, end) {
                        Ok(b) => b,
                        Err(e) => {
                            return error_response(
                                StatusCode::INTERNAL_SERVER_ERROR,
                                &format!("read failed: {e}"),
                            );
                        }
                    }
                };
                Response::builder()
                    .status(StatusCode::PARTIAL_CONTENT)
                    .header(header::CONTENT_TYPE, mime)
                    .header(header::ACCEPT_RANGES, "bytes")
                    .header(header::CONTENT_RANGE, content_range_header(start, end, len))
                    .header(header::CONTENT_LENGTH, chunk_len.to_string())
                    .header(header::ACCESS_CONTROL_ALLOW_ORIGIN, "*")
                    .header(header::ACCESS_CONTROL_EXPOSE_HEADERS, EXPOSE_RANGE_HEADERS)
                    .header(header::CACHE_CONTROL, cache_control)
                    .header(header::X_CONTENT_TYPE_OPTIONS, "nosniff")
                    .body(bytes)
                    .unwrap_or_else(|_| {
                        error_response(StatusCode::INTERNAL_SERVER_ERROR, "response build failed")
                    })
            }
        }
        RangeOutcome::Partial { start, end } => {
            let end = cap_range_end(start, end, MEDIA_CHUNK_BYTES);
            let chunk_len = end.saturating_sub(start).saturating_add(1);
            let bytes = if head_only {
                Vec::new()
            } else {
                match read_slice(start, end) {
                    Ok(b) => b,
                    Err(e) => {
                        return error_response(
                            StatusCode::INTERNAL_SERVER_ERROR,
                            &format!("read failed: {e}"),
                        );
                    }
                }
            };
            Response::builder()
                .status(StatusCode::PARTIAL_CONTENT)
                .header(header::CONTENT_TYPE, mime)
                .header(header::ACCEPT_RANGES, "bytes")
                .header(header::CONTENT_RANGE, content_range_header(start, end, len))
                .header(header::CONTENT_LENGTH, chunk_len.to_string())
                .header(header::ACCESS_CONTROL_ALLOW_ORIGIN, "*")
                .header(header::ACCESS_CONTROL_EXPOSE_HEADERS, EXPOSE_RANGE_HEADERS)
                .header(header::CACHE_CONTROL, cache_control)
                .header(header::X_CONTENT_TYPE_OPTIONS, "nosniff")
                .body(bytes)
                .unwrap_or_else(|_| {
                    error_response(StatusCode::INTERNAL_SERVER_ERROR, "response build failed")
                })
        }
        RangeOutcome::Unsatisfiable => {
            let body = if head_only {
                Vec::new()
            } else {
                b"range not satisfiable".to_vec()
            };
            Response::builder()
                .status(StatusCode::RANGE_NOT_SATISFIABLE)
                .header(header::CONTENT_RANGE, format!("bytes */{len}"))
                .header(header::ACCEPT_RANGES, "bytes")
                .header(header::CONTENT_LENGTH, b"range not satisfiable".len().to_string())
                .header(header::CONTENT_TYPE, "text/plain; charset=utf-8")
                .header(header::ACCESS_CONTROL_ALLOW_ORIGIN, "*")
                .header(header::ACCESS_CONTROL_EXPOSE_HEADERS, EXPOSE_RANGE_HEADERS)
                .body(body)
                .unwrap_or_else(|_| error_response(StatusCode::RANGE_NOT_SATISFIABLE, "range not satisfiable"))
        }
    }
}

/// Tauri protocol handler for `rasd-media://`.
pub fn handle_media<R: Runtime>(
    ctx: tauri::UriSchemeContext<'_, R>,
    request: Request<Vec<u8>>,
) -> Response<Vec<u8>> {
    let uri = request.uri();
    let route = uri.path().trim_start_matches('/').to_string();
    if route.is_empty() {
        return error_response(StatusCode::BAD_REQUEST, "missing route");
    }
    let Some(state) = ctx.app_handle().try_state::<AppState>() else {
        return error_response(StatusCode::SERVICE_UNAVAILABLE, "state unavailable");
    };
    let log_root = state.log_root();
    let app_data = state.paths.app_data_dir.clone();
    let head_only = request.method() == tauri::http::Method::HEAD;
    match resolve_media_route(&route, &log_root, &app_data) {
        Ok((path, kind)) => {
            let range_header = request
                .headers()
                .get(header::RANGE)
                .and_then(|v| v.to_str().ok());
            let cache = match kind {
                MediaRouteKind::Poster => "private, max-age=86400",
                _ => "no-store",
            };
            if kind == MediaRouteKind::Poster {
                // Posters are small; serve them as a regular image response.
                build_stream_response_with_method(&path, None, cache, head_only)
            } else {
                build_stream_response_with_method(&path, range_header, cache, head_only)
            }
        }
        Err((status, msg)) => error_response(status, &msg),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn safe_file_name_rejects_traversal_and_hidden() {
        assert!(is_safe_file_name("cover_1.png"));
        assert!(!is_safe_file_name("../secret.png"));
        assert!(!is_safe_file_name("a/b.png"));
        assert!(!is_safe_file_name("a\\b.png"));
        assert!(!is_safe_file_name(".hidden.png"));
        assert!(!is_safe_file_name(""));
        assert!(!is_safe_file_name(".."));
    }

    #[test]
    fn image_extensions_are_enforced() {
        assert!(is_image_path(Path::new("x.PNG")));
        assert!(is_image_path(Path::new("x.webp")));
        assert!(!is_image_path(Path::new("x.exe")));
        assert!(!is_image_path(Path::new("x.db")));
        assert!(!is_image_path(Path::new("noext")));
    }

    #[test]
    fn within_check_respects_directory_boundaries() {
        let base = std::env::temp_dir().join("rasd-protocol-test-root");
        let child = base.join("a/b.png");
        let sibling = std::env::temp_dir().join("rasd-protocol-test-root-other/x.png");
        assert!(is_within(&child, &base));
        assert!(!is_within(&sibling, &base));
    }

    fn temp_roots(tag: &str) -> (PathBuf, PathBuf, PathBuf) {
        let base = std::env::temp_dir().join(format!(
            "rasd-media-test-{tag}-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map(|d| d.as_nanos())
                .unwrap_or(0)
        ));
        let log_root = base.join("LOG");
        let app_data = base.join("appdata");
        std::fs::create_dir_all(log_root.join("Proj")).unwrap();
        std::fs::create_dir_all(app_data.join(".preview_cache").join("archive_temp").join("job")).unwrap();
        std::fs::create_dir_all(app_data.join(".preview_cache").join("video_posters")).unwrap();
        (base, log_root, app_data)
    }

    #[test]
    fn media_route_enforces_allowed_roots() {
        let (base, log_root, app_data) = temp_roots("routes");
        let video = log_root.join("Proj").join("clip.mp4");
        std::fs::write(&video, b"0123456789abcdef").unwrap();
        let encoded = percent_encoding::utf8_percent_encode(
            &video.to_string_lossy(),
            percent_encoding::NON_ALPHANUMERIC,
        )
        .to_string();
        let (resolved, kind) =
            resolve_media_route(&format!("/video/{encoded}"), &log_root, &app_data).unwrap();
        assert_eq!(kind, MediaRouteKind::Stream);
        assert_eq!(resolved, std::fs::canonicalize(&video).unwrap());

        // Non-media file inside LOG is rejected on /video/.
        let secret_txt = log_root.join("Proj").join("notes.txt");
        std::fs::write(&secret_txt, b"plain").unwrap();
        let txt_enc = percent_encoding::utf8_percent_encode(
            &secret_txt.to_string_lossy(),
            percent_encoding::NON_ALPHANUMERIC,
        )
        .to_string();
        assert_eq!(
            resolve_media_route(&format!("/video/{txt_enc}"), &log_root, &app_data)
                .unwrap_err()
                .0,
            StatusCode::FORBIDDEN
        );

        // Hidden file inside LOG is rejected on /video/.
        let hidden_dir = log_root.join("Proj").join(".secret");
        std::fs::create_dir_all(&hidden_dir).unwrap();
        let hidden_vid = hidden_dir.join("clip.mp4");
        std::fs::write(&hidden_vid, b"hidden").unwrap();
        let hidden_enc = percent_encoding::utf8_percent_encode(
            &hidden_vid.to_string_lossy(),
            percent_encoding::NON_ALPHANUMERIC,
        )
        .to_string();
        assert_eq!(
            resolve_media_route(&format!("/video/{hidden_enc}"), &log_root, &app_data)
                .unwrap_err()
                .0,
            StatusCode::FORBIDDEN
        );

        // Outside both roots → forbidden.
        let outside = base.join("secret.mp4");
        std::fs::write(&outside, b"secret").unwrap();
        let outside_enc = percent_encoding::utf8_percent_encode(
            &outside.to_string_lossy(),
            percent_encoding::NON_ALPHANUMERIC,
        )
        .to_string();
        let err = resolve_media_route(&format!("/video/{outside_enc}"), &log_root, &app_data).unwrap_err();
        assert_eq!(err.0, StatusCode::FORBIDDEN);

        // Extracted temp archive files are reachable via /archive and /video (when media),
        // while LOG files are rejected via /archive.
        let inner = app_data
            .join(".preview_cache")
            .join("archive_temp")
            .join("job")
            .join("inner.mp4");
        std::fs::write(&inner, b"inner").unwrap();
        let inner_enc = percent_encoding::utf8_percent_encode(
            &inner.to_string_lossy(),
            percent_encoding::NON_ALPHANUMERIC,
        )
        .to_string();
        let (_, kind) = resolve_media_route(&format!("/archive/{inner_enc}"), &log_root, &app_data).unwrap();
        assert_eq!(kind, MediaRouteKind::Archive);
        let (_, kind) = resolve_media_route(&format!("/video/{inner_enc}"), &log_root, &app_data).unwrap();
        assert_eq!(kind, MediaRouteKind::Stream);
        let log_file_enc = percent_encoding::utf8_percent_encode(
            &video.to_string_lossy(),
            percent_encoding::NON_ALPHANUMERIC,
        )
        .to_string();
        let err = resolve_media_route(&format!("/archive/{log_file_enc}"), &log_root, &app_data).unwrap_err();
        assert_eq!(err.0, StatusCode::FORBIDDEN);

        // Posters: safe file names only, inside the poster cache.
        let poster = app_data.join(".preview_cache").join("video_posters").join("abc123.jpg");
        std::fs::write(&poster, b"\xff\xd8\xff").unwrap();
        let (p, kind) = resolve_media_route("/poster/abc123.jpg", &log_root, &app_data).unwrap();
        assert_eq!(kind, MediaRouteKind::Poster);
        assert_eq!(p, std::fs::canonicalize(&poster).unwrap());
        assert_eq!(
            resolve_media_route("/poster/..%2Fsecret.jpg", &log_root, &app_data).unwrap_err().0,
            StatusCode::BAD_REQUEST
        );
        assert_eq!(
            resolve_media_route("/poster/notfound.jpg", &log_root, &app_data).unwrap_err().0,
            StatusCode::NOT_FOUND
        );
        // Traversal attempts and unknown routes.
        assert_eq!(
            resolve_media_route("/video/..%2F..%2Fsecret.mp4", &log_root, &app_data).unwrap_err().0,
            StatusCode::BAD_REQUEST
        );
        assert_eq!(
            resolve_media_route("/nope/x", &log_root, &app_data).unwrap_err().0,
            StatusCode::NOT_FOUND
        );
        std::fs::remove_dir_all(&base).ok();
    }

    #[test]
    fn dot_prefixed_parent_root_is_allowed_while_hidden_child_is_rejected() {
        let dir = tempfile::tempdir().unwrap();
        let log_root = dir.path().join(".local").join("share").join("Rasd").join("Log");
        std::fs::create_dir_all(log_root.join("Proj").join(".hidden")).unwrap();
        let ok_file = log_root.join("Proj").join("clip.mp4");
        let hidden_file = log_root.join("Proj").join(".hidden").join("clip.mp4");
        std::fs::write(&ok_file, b"ok").unwrap();
        std::fs::write(&hidden_file, b"no").unwrap();

        assert!(!has_hidden_relative_segment(&ok_file, &log_root));
        assert!(has_hidden_relative_segment(&hidden_file, &log_root));
    }

    #[test]
    fn stream_response_honours_http_ranges() {
        let dir = std::env::temp_dir().join(format!("rasd-media-range-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let file = dir.join("clip.mp4");
        let payload: Vec<u8> = (0u8..=255).cycle().take(20_000).collect();
        std::fs::write(&file, &payload).unwrap();

        // No Range → 200 with the full body.
        let full = build_stream_response(&file, None, "no-store");
        assert_eq!(full.status(), StatusCode::OK);
        assert_eq!(full.headers().get(header::ACCEPT_RANGES).unwrap(), "bytes");
        assert_eq!(full.headers().get(header::CONTENT_TYPE).unwrap(), "video/mp4");
        assert_eq!(full.body().as_slice(), payload.as_slice());

        // HEAD returns empty body with accurate Content-Length.
        let head = build_stream_response_with_method(&file, None, "no-store", true);
        assert_eq!(head.status(), StatusCode::OK);
        assert_eq!(head.headers().get(header::CONTENT_LENGTH).unwrap(), "20000");
        assert!(head.body().is_empty());

        // bytes=100-199 → 206 Partial Content with exactly those bytes.
        let part = build_stream_response(&file, Some("bytes=100-199"), "no-store");
        assert_eq!(part.status(), StatusCode::PARTIAL_CONTENT);
        assert_eq!(part.headers().get(header::CONTENT_RANGE).unwrap(), "bytes 100-199/20000");
        assert_eq!(part.headers().get(header::CONTENT_LENGTH).unwrap(), "100");
        assert_eq!(part.body().as_slice(), &payload[100..=199]);

        // bytes=19900- → 206 to EOF.
        let tail = build_stream_response(&file, Some("bytes=19900-"), "no-store");
        assert_eq!(tail.status(), StatusCode::PARTIAL_CONTENT);
        assert_eq!(tail.headers().get(header::CONTENT_RANGE).unwrap(), "bytes 19900-19999/20000");
        assert_eq!(tail.body().len(), 100);

        // bytes=-50 → suffix range.
        let suffix = build_stream_response(&file, Some("bytes=-50"), "no-store");
        assert_eq!(suffix.status(), StatusCode::PARTIAL_CONTENT);
        assert_eq!(suffix.body().as_slice(), &payload[19950..]);

        // Open-ended ranges are capped at the 4 MiB chunk size.
        let capped = build_stream_response(&file, Some("bytes=0-"), "no-store");
        assert_eq!(capped.status(), StatusCode::PARTIAL_CONTENT);
        assert_eq!(capped.body().len(), 20_000);

        // Unsatisfiable → 416 with Content-Range: bytes */total.
        let bad = build_stream_response(&file, Some("bytes=999999-"), "no-store");
        assert_eq!(bad.status(), StatusCode::RANGE_NOT_SATISFIABLE);
        assert_eq!(bad.headers().get(header::CONTENT_RANGE).unwrap(), "bytes */20000");
        let bad2 = build_stream_response(&file, Some("bytes=50-10"), "no-store");
        assert_eq!(bad2.status(), StatusCode::RANGE_NOT_SATISFIABLE);

        // Empty file: 200 OK without Range, 416 with Range.
        let empty = dir.join("empty.mp4");
        std::fs::write(&empty, b"").unwrap();
        let empty_ok = build_stream_response(&empty, None, "no-store");
        assert_eq!(empty_ok.status(), StatusCode::OK);
        assert_eq!(empty_ok.headers().get(header::CONTENT_LENGTH).unwrap(), "0");
        assert!(empty_ok.body().is_empty());
        let empty_416 = build_stream_response(&empty, Some("bytes=0-0"), "no-store");
        assert_eq!(empty_416.status(), StatusCode::RANGE_NOT_SATISFIABLE);
        assert_eq!(empty_416.headers().get(header::CONTENT_RANGE).unwrap(), "bytes */0");

        std::fs::remove_dir_all(&dir).ok();
    }
}
