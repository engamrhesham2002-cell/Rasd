//! Android platform adapter — graceful mobile stubs.
//!
//! Desktop-only capabilities (native printing, Office COM export, DWG converters, global
//! keyboard hooks, shell thumbnails) return `PlatformError::Unsupported` so callers can hide
//! or disable those features without crashing. Pure-std paths keep this module dependency-free.

use crate::{
    HotkeyHandle, PlatformError, PlatformResult, PlatformServices, PrintOptions, PrinterInfo,
    ShortcutCallback, ShortcutSpec, SystemSnapshot,
};
use std::path::{Path, PathBuf};

pub struct AndroidPlatform;

impl AndroidPlatform {
    pub fn new() -> Self {
        Self
    }
}

impl Default for AndroidPlatform {
    fn default() -> Self {
        Self::new()
    }
}

impl PlatformServices for AndroidPlatform {
    fn app_data_dir(&self) -> PathBuf {
        let dir = rasd_core::resolve_app_data_dir();
        let _ = std::fs::create_dir_all(&dir);
        dir
    }

    fn default_log_dir(&self) -> PathBuf {
        rasd_core::default_log_dir()
    }

    fn open_external(&self, target: &str) -> PlatformResult<()> {
        // On-device intents are wired by the Tauri Android plugin layer (opener plugin);
        // the core trait reports unsupported when that bridge is absent.
        if target.trim().is_empty() {
            return Err(PlatformError::Other("empty target".into()));
        }
        Err(PlatformError::Unsupported(
            "open_external requires the Android intent bridge",
        ))
    }

    fn reveal_in_file_manager(&self, _path: &Path) -> PlatformResult<()> {
        Err(PlatformError::Unsupported(
            "reveal_in_file_manager on Android",
        ))
    }

    fn read_keyboard_indicators(&self) -> (String, bool) {
        // Soft keyboards do not expose layout/caps-lock state; report neutral defaults.
        ("EN".to_string(), false)
    }

    fn system_snapshot(&self) -> SystemSnapshot {
        SystemSnapshot {
            os: std::env::consts::OS.to_string(),
            arch: std::env::consts::ARCH.to_string(),
            cpu_cores: std::thread::available_parallelism()
                .map(|n| n.get() as u32)
                .unwrap_or(1),
            total_memory_bytes: 0,
            available_memory_bytes: 0,
            memory_percent: 0.0,
            on_battery: true,
            battery_percent: None,
            cpu_percent: None,
            battery_saver: true,
            idle_seconds: None,
            captured_at: chrono::Local::now().format("%Y-%m-%d %H:%M:%S").to_string(),
        }
    }

    fn extract_app_icon_png(&self, _exe_path: &Path, _size: u32) -> PlatformResult<Vec<u8>> {
        Err(PlatformError::Unsupported("extract_app_icon_png on Android"))
    }

    fn shell_thumbnail_png(&self, _path: &Path, _size: u32) -> PlatformResult<Vec<u8>> {
        Err(PlatformError::Unsupported("shell_thumbnail_png on Android"))
    }

    fn list_printers(&self) -> PlatformResult<Vec<PrinterInfo>> {
        // Android print is handled through the system print framework; no enumerable list here.
        Ok(Vec::new())
    }

    fn open_printer_properties(&self, _printer: &str) -> PlatformResult<()> {
        Err(PlatformError::Unsupported("open_printer_properties on Android"))
    }

    fn pick_file(
        &self,
        _title: &str,
        _filter_name: &str,
        _filter_ext: &str,
    ) -> PlatformResult<Option<String>> {
        Err(PlatformError::Unsupported("pick_file on Android"))
    }

    fn print_images_native(
        &self,
        _printer: Option<&str>,
        _images: &[PathBuf],
        _opts: &PrintOptions,
    ) -> PlatformResult<()> {
        Err(PlatformError::Unsupported("print_images_native on Android"))
    }

    fn print_pdf_native(
        &self,
        _printer: Option<&str>,
        _pdf: &Path,
        _opts: &PrintOptions,
    ) -> PlatformResult<()> {
        Err(PlatformError::Unsupported("print_pdf_native on Android"))
    }

    fn print_file(&self, _path: &Path) -> PlatformResult<()> {
        Err(PlatformError::Unsupported("direct file printing"))
    }

    fn export_office_to_pdf(&self, _input: &Path, _output: &Path) -> PlatformResult<()> {
        Err(PlatformError::Unsupported("export_office_to_pdf on Android"))
    }

    fn find_dwg_converter(&self) -> Option<PathBuf> {
        None
    }

    fn cache_app_icon(&self, source: &Path, size: u32) -> PlatformResult<PathBuf> {
        let size = size.clamp(16, 256);
        if !source.exists() {
            return Err(PlatformError::Other(format!(
                "icon source not found: {}",
                source.display()
            )));
        }
        let dir = self.app_data_dir().join("bookmark_icons");
        std::fs::create_dir_all(&dir)?;
        let key = crate::icon_cache_key(source, size);
        let dest = dir.join(format!("{key}.png"));
        if dest.is_file() {
            return Ok(dest);
        }
        let png = self.extract_app_icon_png(source, size)?;
        rasd_core::config::write_bytes_atomic(&dest, &png)?;
        Ok(dest)
    }

    fn cache_favicon(&self, _url: &str) -> PlatformResult<Option<PathBuf>> {
        Ok(None)
    }

    fn move_to_trash(&self, path: &Path) -> PlatformResult<()> {
        if !path.exists() {
            return Err(PlatformError::Other(format!(
                "path does not exist: {}",
                path.display()
            )));
        }
        if path.is_dir() {
            std::fs::remove_dir_all(path)?;
        } else {
            std::fs::remove_file(path)?;
        }
        Ok(())
    }

    fn install_win_shortcut_hook(
        &self,
        _spec: &ShortcutSpec,
        _callback: ShortcutCallback,
    ) -> PlatformResult<HotkeyHandle> {
        Err(PlatformError::Unsupported(
            "global shortcut hook on Android",
        ))
    }

    fn kill_process_tree(&self, _pid: u32) -> PlatformResult<()> {
        Err(PlatformError::Unsupported("kill_process_tree on Android"))
    }

    fn system_font_paths(&self) -> Vec<PathBuf> {
        [
            "/system/fonts/NotoNaskhArabic-Regular.ttf",
            "/system/fonts/Roboto-Regular.ttf",
            "/system/fonts/DroidSans.ttf",
        ]
        .iter()
        .map(PathBuf::from)
        .collect()
    }

    fn configure_hidden_command(&self, _cmd: &mut std::process::Command) {}
}
