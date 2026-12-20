//! `rasd-platform` — OS abstraction layer for RASD.
//!
//! Every OS-specific call (Win32, registry, printers, shell, keyboard hooks, Linux/macOS XDG,
//! Android adapters) sits behind the [`PlatformServices`] trait. Business logic in `rasd-core`
//! never touches OS APIs directly.

use serde::{Deserialize, Serialize};
use std::path::{Path, PathBuf};
use std::sync::Arc;
use thiserror::Error;

#[cfg(target_os = "android")]
pub mod android;
#[cfg(any(target_os = "linux", target_os = "macos"))]
pub mod unix;
#[cfg(target_os = "windows")]
pub mod windows;

/// Platform error type.
#[derive(Debug, Error)]
pub enum PlatformError {
    #[error("unsupported on this platform: {0}")]
    Unsupported(&'static str),
    #[error("io error: {0}")]
    Io(#[from] std::io::Error),
    #[error("{0}")]
    Other(String),
}

pub type PlatformResult<T> = Result<T, PlatformError>;

/// Point-in-time system telemetry used by the adaptive resource policy.
#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct SystemSnapshot {
    pub os: String,
    pub arch: String,
    pub cpu_cores: u32,
    pub total_memory_bytes: u64,
    pub available_memory_bytes: u64,
    pub memory_percent: f32,
    pub on_battery: bool,
    pub battery_percent: Option<f32>,
    /// CPU busy percentage since the previous snapshot (None when no previous sample).
    pub cpu_percent: Option<f32>,
    /// OS battery-saver / low-power mode flag.
    pub battery_saver: bool,
    pub idle_seconds: Option<u64>,
    pub captured_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct PrinterInfo {
    pub name: String,
    pub is_default: bool,
    pub status: String,
}

/// Full v0.46.5 print options shared with `rasd_core::print_core`.
pub use rasd_core::print_core::PrintOptions;

/// Keyboard shortcut description (`key` may be a single key name like "Space" or "K",
/// or a full combo such as "Win+Space"; explicit modifier flags are combined with it).
#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct ShortcutSpec {
    pub id: String,
    #[serde(default)]
    pub ctrl: bool,
    #[serde(default)]
    pub alt: bool,
    #[serde(default)]
    pub shift: bool,
    #[serde(default)]
    pub win: bool,
    pub key: String,
}

/// Callback invoked when a registered global shortcut fires.
pub type ShortcutCallback = Arc<dyn Fn() + Send + Sync>;

/// RAII handle returned by [`PlatformServices::install_win_shortcut_hook`].
/// Dropping it unregisters the hook and joins the hook thread.
pub struct HotkeyHandle {
    id: String,
    stop: Option<Box<dyn FnOnce() + Send + Sync>>,
}

impl HotkeyHandle {
    pub fn new(id: impl Into<String>, stop: impl FnOnce() + Send + Sync + 'static) -> Self {
        Self {
            id: id.into(),
            stop: Some(Box::new(stop)),
        }
    }

    /// An inert handle used when no shortcut is active.
    pub fn inactive(id: impl Into<String>) -> Self {
        Self {
            id: id.into(),
            stop: None,
        }
    }

    pub fn id(&self) -> &str {
        &self.id
    }

    pub fn is_active(&self) -> bool {
        self.stop.is_some()
    }
}

impl Drop for HotkeyHandle {
    fn drop(&mut self) {
        if let Some(stop) = self.stop.take() {
            stop();
        }
    }
}

/// The cross-platform OS service contract.
pub trait PlatformServices: Send + Sync {
    /// Permanent internal data directory (`%LOCALAPPDATA%\Rasd\.rasd_data` etc.).
    fn app_data_dir(&self) -> PathBuf;

    /// Default LOG projects directory (`%LOCALAPPDATA%\Rasd\Log`).
    fn default_log_dir(&self) -> PathBuf;

    /// Opens a file/URL/folder with the OS default application.
    fn open_external(&self, target: &str) -> PlatformResult<()>;

    /// Reveals a file in the system file manager (Windows: `explorer /select`).
    fn reveal_in_file_manager(&self, path: &Path) -> PlatformResult<()>;

    /// Current keyboard layout language code ("AR"/"EN"/...) and Caps Lock state.
    fn read_keyboard_indicators(&self) -> (String, bool);

    /// Memory / power / idle / CPU telemetry snapshot.
    fn system_snapshot(&self) -> SystemSnapshot;

    /// Extracts an executable/package icon and returns PNG bytes at `size`x`size`.
    fn extract_app_icon_png(&self, exe_path: &Path, size: u32) -> PlatformResult<Vec<u8>>;

    /// Renders a shell thumbnail (thumbnail or icon fallback) as PNG bytes.
    fn shell_thumbnail_png(&self, path: &Path, size: u32) -> PlatformResult<Vec<u8>>;

    /// Lists available printers (default printer first).
    fn list_printers(&self) -> PlatformResult<Vec<PrinterInfo>>;

    /// Opens the OS printer properties dialog.
    fn open_printer_properties(&self, printer: &str) -> PlatformResult<()>;

    /// Opens the native "open file" dialog filtered by `*.filter_ext`.
    /// Returns `Ok(None)` when the user cancels.
    fn pick_file(
        &self,
        title: &str,
        filter_name: &str,
        filter_ext: &str,
    ) -> PlatformResult<Option<String>>;

    /// Prints decoded raster images (1 image = 1 page) directly through the
    /// native print subsystem, honouring the full [`PrintOptions`] layout plan
    /// (copies, subset/reverse applied upstream, duplex, N-up, paper size,
    /// orientation, colour/grayscale, fit mode, margins, centering).
    fn print_images_native(
        &self,
        printer: Option<&str>,
        images: &[PathBuf],
        opts: &PrintOptions,
    ) -> PlatformResult<()>;

    /// Prints an existing PDF file through the native print path honouring
    /// [`PrintOptions`] (printer, copies, duplex, paper, orientation, range).
    fn print_pdf_native(
        &self,
        printer: Option<&str>,
        pdf: &Path,
        opts: &PrintOptions,
    ) -> PlatformResult<()>;

    /// Sends a single document/file to the OS default printer ("Quick Print").
    fn print_file(&self, path: &Path) -> PlatformResult<()>;

    /// Exports an Office document (Word/Excel/PowerPoint) to PDF.
    fn export_office_to_pdf(&self, input: &Path, output: &Path) -> PlatformResult<()>;

    /// Locates a DWG -> DXF converter (ODA File Converter / AutoCAD accoreconsole / LibreDWG).
    fn find_dwg_converter(&self) -> Option<PathBuf>;

    /// Extracts a native icon for `source` (`.exe` / `.lnk` / `.ico`) and caches it as a
    /// 32x32 PNG inside `APP_DATA_DIR/bookmark_icons/`. Returns the cached PNG path.
    fn cache_app_icon(&self, source: &Path, size: u32) -> PlatformResult<PathBuf>;

    /// Downloads and disk-caches a website favicon inside `APP_DATA_DIR/favicons/`.
    /// Returns `Ok(None)` when the site has no reachable favicon (graceful, offline-safe).
    fn cache_favicon(&self, url: &str) -> PlatformResult<Option<PathBuf>>;

    /// Sends a file or folder to the OS trash / recycle bin (undoable when supported).
    fn move_to_trash(&self, path: &Path) -> PlatformResult<()>;

    /// Installs a global keyboard hook for the workspace launcher shortcut.
    /// Returns a graceful unsupported error on platforms without global hooks.
    fn install_win_shortcut_hook(
        &self,
        spec: &ShortcutSpec,
        callback: ShortcutCallback,
    ) -> PlatformResult<HotkeyHandle>;

    /// Terminates a process and all of its descendants (used by CAD DWG converters
    /// on cancel / timeout / app teardown).
    fn kill_process_tree(&self, pid: u32) -> PlatformResult<()>;

    /// Returns ordered candidate paths to OS TrueType fonts for CAD text/PDF export.
    fn system_font_paths(&self) -> Vec<PathBuf>;

    /// Configures a child `Command` so it spawns without a visible console window
    /// (Windows: `CREATE_NO_WINDOW`; Unix/Android: no-op).
    fn configure_hidden_command(&self, cmd: &mut std::process::Command);

    /// Maps a staging directory to a pure-ASCII, space-free path for legacy CLI
    /// converters such as AutoCAD Core Console (Windows: `GetShortPathNameW` with
    /// pure-ASCII temp fallback; Unix/Android: identity).
    fn ascii_safe_path(&self, path: &Path) -> PathBuf {
        path.to_path_buf()
    }

    /// Updates OS application shortcuts (Windows: Desktop, Start Menu, and writable
    /// install-dir `Rasd.lnk`) to display `ico_path` and refreshes the shell icon cache.
    /// No-op on Unix/Android.
    fn apply_app_icon_shortcuts(&self, _ico_path: &Path) -> PlatformResult<()> {
        Ok(())
    }
}

/// Extracts the host name from an `http(s)://` URL (lowercased, no port or userinfo).
pub fn favicon_host(url: &str) -> Option<String> {
    let trimmed = url.trim();
    let rest = trimmed
        .strip_prefix("https://")
        .or_else(|| trimmed.strip_prefix("http://"))
        .or_else(|| trimmed.strip_prefix("HTTPS://"))
        .or_else(|| trimmed.strip_prefix("HTTP://"))?;
    let authority = rest
        .split(['/', '?', '#'])
        .next()
        .unwrap_or("")
        .trim();
    let host_port = authority.rsplit('@').next().unwrap_or(authority);
    let host = if host_port.starts_with('[') {
        // IPv6 literal — keep brackets.
        host_port.split(']').next().map(|h| format!("{h}]")).unwrap_or_default()
    } else {
        host_port.split(':').next().unwrap_or("").to_string()
    };
    let host = host.trim().to_ascii_lowercase();
    if host.is_empty()
        || !host
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | '-' | '[' | ']' | ':'))
    {
        return None;
    }
    Some(host)
}

/// Stable FNV-1a cache key for a source path + icon size + modification time.
pub fn icon_cache_key(source: &Path, size: u32) -> String {
    let mut hash: u64 = 0xcbf2_9ce4_8422_2325;
    let norm = source.to_string_lossy().to_ascii_lowercase();
    let mtime = std::fs::metadata(source)
        .ok()
        .and_then(|m| m.modified().ok())
        .and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok())
        .map(|d| d.as_secs())
        .unwrap_or(0);
    for b in norm
        .bytes()
        .chain(size.to_le_bytes())
        .chain(mtime.to_le_bytes())
    {
        hash ^= b as u64;
        hash = hash.wrapping_mul(0x0000_0100_0000_01b3);
    }
    format!("{hash:016x}")
}

/// Wires the OS-specific process-tree terminator, hidden-window command hook,
/// and system font candidates from `platform` into the OS-agnostic `rasd-core` hooks.
pub fn register_core_hooks(platform: &Arc<dyn PlatformServices>) {
    let killer_platform = Arc::clone(platform);
    rasd_core::cad::converter::register_process_tree_killer(Arc::new(move |pid| {
        let _ = killer_platform.kill_process_tree(pid);
    }));
    let cmd_platform = Arc::clone(platform);
    rasd_core::config::register_hidden_command_hook(Arc::new(move |cmd| {
        cmd_platform.configure_hidden_command(cmd);
    }));
    let path_platform = Arc::clone(platform);
    rasd_core::cad::converter::register_ascii_path_hook(Arc::new(move |p| {
        path_platform.ascii_safe_path(p)
    }));
    rasd_core::cad::text_shape::register_font_candidates(platform.system_font_paths());
}

/// Returns the platform implementation for the current target OS and registers
/// its process-tree killer & system font hooks into `rasd-core`.
pub fn current_platform() -> Arc<dyn PlatformServices> {
    let platform: Arc<dyn PlatformServices> = {
        #[cfg(target_os = "windows")]
        {
            Arc::new(windows::WindowsPlatform::new())
        }
        #[cfg(any(target_os = "linux", target_os = "macos"))]
        {
            Arc::new(unix::UnixPlatform::new())
        }
        #[cfg(target_os = "android")]
        {
            Arc::new(android::AndroidPlatform::new())
        }
    };
    register_core_hooks(&platform);
    platform
}

/// Shared helper to convert an RGBA buffer into PNG bytes (used by platform image code).
#[allow(dead_code)]
pub(crate) fn encode_rgba_png(width: u32, height: u32, rgba: &[u8]) -> PlatformResult<Vec<u8>> {
    #[cfg(any(target_os = "windows", target_os = "linux", target_os = "macos"))]
    {
        if rgba.len() != (width as usize * height as usize * 4) {
            return Err(PlatformError::Other("invalid RGBA buffer length".into()));
        }
        let Some(img) = image::RgbaImage::from_raw(width, height, rgba.to_vec()) else {
            return Err(PlatformError::Other("failed to build image buffer".into()));
        };
        let mut cursor = std::io::Cursor::new(Vec::new());
        image::DynamicImage::ImageRgba8(img)
            .write_to(&mut cursor, image::ImageFormat::Png)
            .map_err(|e| PlatformError::Other(format!("png encode failed: {e}")))?;
        Ok(cursor.into_inner())
    }
    #[cfg(target_os = "android")]
    {
        let _ = (width, height, rgba);
        Err(PlatformError::Unsupported("png encoding on android"))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn snapshot_is_populated_on_host() {
        let platform = current_platform();
        let snap = platform.system_snapshot();
        assert!(!snap.os.is_empty());
        assert!(snap.cpu_cores >= 1);
        assert!(!snap.captured_at.is_empty());
        // Directories must resolve without creating files inside LOG.
        assert!(platform.app_data_dir().to_string_lossy().len() > 3);
        assert!(platform.default_log_dir().to_string_lossy().len() > 3);
    }

    #[test]
    fn hotkey_handle_inactive_is_inert() {
        let h = HotkeyHandle::inactive("Win+Space");
        assert_eq!(h.id(), "Win+Space");
        assert!(!h.is_active());
    }
}
