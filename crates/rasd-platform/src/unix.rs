//! Linux / macOS platform adapter.
//! Uses only std + sysinfo + native command-line tools (xdg-open, open, lp, soffice...).

use crate::{
    HotkeyHandle, PlatformError, PlatformResult, PlatformServices, PrintOptions, PrinterInfo,
    ShortcutCallback, ShortcutSpec, SystemSnapshot,
};
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::Arc;

pub struct UnixPlatform;

impl UnixPlatform {
    pub fn new() -> Self {
        Self
    }
}

impl Default for UnixPlatform {
    fn default() -> Self {
        Self::new()
    }
}

fn which(name: &str) -> Option<PathBuf> {
    let path = std::env::var_os("PATH")?;
    for dir in std::env::split_paths(&path) {
        let cand = dir.join(name);
        if cand.is_file() {
            return Some(cand);
        }
    }
    None
}

fn find_file_recursive(root: &Path, file_name: &str, depth: usize) -> Option<PathBuf> {
    if depth == 0 || !root.is_dir() {
        return None;
    }
    let rd = std::fs::read_dir(root).ok()?;
    let mut dirs = Vec::new();
    for entry in rd.flatten() {
        let p = entry.path();
        if p.is_file()
            && entry
                .file_name()
                .to_string_lossy()
                .eq_ignore_ascii_case(file_name)
        {
            return Some(p);
        }
        if p.is_dir() {
            dirs.push(p);
        }
    }
    for d in dirs {
        if let Some(f) = find_file_recursive(&d, file_name, depth - 1) {
            return Some(f);
        }
    }
    None
}

/// Reads battery percentage + AC status from `/sys/class/power_supply` on Linux.
fn linux_power() -> (Option<bool>, Option<f32>) {
    let base = Path::new("/sys/class/power_supply");
    let Ok(rd) = std::fs::read_dir(base) else {
        return (None, None);
    };
    let mut on_battery: Option<bool> = None;
    let mut percent: Option<f32> = None;
    for entry in rd.flatten() {
        let dir = entry.path();
        let read_trim = |name: &str| -> Option<String> {
            std::fs::read_to_string(dir.join(name))
                .ok()
                .map(|s| s.trim().to_string())
        };
        let kind = read_trim("type").unwrap_or_default();
        if kind == "Mains" {
            if let Some(online) = read_trim("online") {
                on_battery = Some(online == "0");
            }
        }
        if kind == "Battery" {
            if let Some(cap) = read_trim("capacity").and_then(|s| s.parse::<f32>().ok()) {
                percent = Some(cap);
            }
            if let Some(status) = read_trim("status") {
                on_battery = Some(!matches!(status.as_str(), "Charging" | "Full"));
            }
        }
    }
    (on_battery, percent)
}

impl PlatformServices for UnixPlatform {
    fn app_data_dir(&self) -> PathBuf {
        rasd_core::resolve_app_data_dir()
    }

    fn default_log_dir(&self) -> PathBuf {
        rasd_core::default_log_dir()
    }

    fn open_external(&self, target: &str) -> PlatformResult<()> {
        #[cfg(target_os = "macos")]
        let mut cmd = {
            let mut c = Command::new("open");
            c.arg(target);
            c
        };
        #[cfg(not(target_os = "macos"))]
        let mut cmd = {
            let mut c = Command::new("xdg-open");
            c.arg(target);
            c
        };
        cmd.spawn()
            .map(|_| ())
            .map_err(|e| PlatformError::Other(format!("open_external failed: {e}")))
    }

    fn reveal_in_file_manager(&self, path: &Path) -> PlatformResult<()> {
        if !path.exists() {
            return Err(PlatformError::Other(format!(
                "path does not exist: {}",
                path.display()
            )));
        }
        #[cfg(target_os = "macos")]
        {
            Command::new("open")
                .arg("-R")
                .arg(path)
                .spawn()
                .map(|_| ())
                .map_err(|e| PlatformError::Other(format!("open -R failed: {e}")))
        }
        #[cfg(not(target_os = "macos"))]
        {
            let dir = if path.is_dir() {
                path.to_path_buf()
            } else {
                path.parent().map(Path::to_path_buf).unwrap_or_default()
            };
            Command::new("xdg-open")
                .arg(dir)
                .spawn()
                .map(|_| ())
                .map_err(|e| PlatformError::Other(format!("xdg-open failed: {e}")))
        }
    }

    fn read_keyboard_indicators(&self) -> (String, bool) {
        // Best-effort: read the XKB layout if available. Never panics on headless systems.
        #[cfg(target_os = "linux")]
        {
            if let Ok(out) = Command::new("setxkbmap").arg("-query").output() {
                let text = String::from_utf8_lossy(&out.stdout);
                for line in text.lines() {
                    if let Some(rest) = line.strip_prefix("layout:") {
                        let first = rest.trim().split(',').next().unwrap_or("us");
                        let code = match first.trim() {
                            "ara" | "ar" => "AR",
                            "us" | "gb" | "en" => "EN",
                            "fr" => "FR",
                            "de" => "DE",
                            other => other,
                        };
                        return (code.to_ascii_uppercase(), false);
                    }
                }
            }
        }
        let lang = std::env::var("LANG")
            .ok()
            .and_then(|l| l.split('_').next().map(|s| s.to_ascii_uppercase()))
            .unwrap_or_else(|| "EN".to_string());
        (lang, false)
    }

    fn system_snapshot(&self) -> SystemSnapshot {
        use sysinfo::{Disks, System};

        let mut sys = System::new();
        sys.refresh_memory();
        sys.refresh_cpu_static_info();

        let total = sys.total_memory();
        let avail = sys.available_memory();
        let percent = if total > 0 {
            (total.saturating_sub(avail) as f32 / total as f32) * 100.0
        } else {
            0.0
        };

        let (on_battery, battery_percent) = {
            #[cfg(target_os = "linux")]
            {
                linux_power()
            }
            #[cfg(target_os = "macos")]
            {
                let pct = Command::new("pmset")
                    .args(["-g", "ps"])
                    .output()
                    .ok()
                    .and_then(|o| {
                        let s = String::from_utf8_lossy(&o.stdout).to_string();
                        s.lines()
                            .find(|l| l.contains("InternalBattery"))
                            .and_then(|l| l.split('%').next())
                            .and_then(|l| l.split_whitespace().last())
                            .and_then(|n| n.parse::<f32>().ok())
                    });
                let on_bat = pct.is_some();
                (Some(on_bat), pct)
            }
            #[cfg(not(any(target_os = "linux", target_os = "macos")))]
            {
                (None, None)
            }
        };

        let _ = Disks::new_with_refreshed_list();

        SystemSnapshot {
            os: std::env::consts::OS.to_string(),
            arch: std::env::consts::ARCH.to_string(),
            cpu_cores: std::thread::available_parallelism()
                .map(|n| n.get() as u32)
                .unwrap_or(1),
            total_memory_bytes: total,
            available_memory_bytes: avail,
            memory_percent: percent,
            on_battery: on_battery.unwrap_or(false),
            battery_percent,
            cpu_percent: None,
            battery_saver: on_battery.unwrap_or(false)
                && battery_percent.map(|p| p <= 20.0).unwrap_or(false),
            idle_seconds: None,
            captured_at: chrono::Local::now().format("%Y-%m-%d %H:%M:%S").to_string(),
        }
    }

    fn extract_app_icon_png(&self, exe_path: &Path, size: u32) -> PlatformResult<Vec<u8>> {
        // On macOS, try to read the bundle icon; otherwise fall back to a generic icon search.
        #[cfg(target_os = "macos")]
        {
            if let Some(parent) = exe_path.parent() {
                let resources = parent.join("Resources");
                if let Ok(rd) = std::fs::read_dir(&resources) {
                    for entry in rd.flatten() {
                        let p = entry.path();
                        if p.extension().and_then(|e| e.to_str()) == Some("icns") {
                            return render_file_thumbnail(&p, size);
                        }
                    }
                }
            }
        }
        let _ = exe_path;
        // Generic fallback: a valid transparent PNG placeholder is not useful; try theme icon.
        Err(PlatformError::Unsupported(
            "extracting executable icons on this platform",
        ))
    }

    fn shell_thumbnail_png(&self, path: &Path, size: u32) -> PlatformResult<Vec<u8>> {
        render_file_thumbnail(path, size)
    }

    fn list_printers(&self) -> PlatformResult<Vec<PrinterInfo>> {
        let mut printers = Vec::new();
        let mut default_name = String::new();

        // macOS: `lpstat -d` prints "system default destination: NAME".
        // Linux: `lpstat -d` works with CUPS too.
        if let Ok(out) = Command::new("lpstat").arg("-d").output() {
            let text = String::from_utf8_lossy(&out.stdout);
            if let Some(pos) = text.rfind(':') {
                default_name = text[pos + 1..].trim().to_string();
            }
        }
        if let Ok(out) = Command::new("lpstat").arg("-a").output() {
            let text = String::from_utf8_lossy(&out.stdout);
            for line in text.lines() {
                let Some(name) = line.split_whitespace().next() else {
                    continue;
                };
                if name.is_empty() {
                    continue;
                }
                let is_default = name.eq_ignore_ascii_case(&default_name);
                let status = if line.contains("accepting") {
                    if is_default {
                        "ready (default)"
                    } else {
                        "ready"
                    }
                } else {
                    "paused"
                };
                printers.push(PrinterInfo {
                    name: name.to_string(),
                    is_default,
                    status: status.to_string(),
                });
            }
        }
        printers.sort_by_key(|p| !p.is_default);
        Ok(printers)
    }

    fn open_printer_properties(&self, printer: &str) -> PlatformResult<()> {
        let url = format!("http://localhost:631/printers/{}", printer.trim());
        self.open_external(&url)
    }

    fn pick_file(
        &self,
        title: &str,
        filter_name: &str,
        filter_ext: &str,
    ) -> PlatformResult<Option<String>> {
        let ext = filter_ext.trim().trim_start_matches('.');
        if let Some(zenity) = which("zenity") {
            let mut cmd = Command::new(zenity);
            cmd.arg("--file-selection").arg("--title").arg(title);
            if !ext.is_empty() {
                cmd.arg("--file-filter")
                    .arg(format!("{filter_name} | *.{}", ext));
            }
            let out = cmd
                .output()
                .map_err(|e| PlatformError::Other(format!("zenity failed: {e}")))?;
            if !out.status.success() {
                return Ok(None);
            }
            let picked = String::from_utf8_lossy(&out.stdout).trim().to_string();
            return Ok((!picked.is_empty()).then_some(picked));
        }
        if let Some(kdialog) = which("kdialog") {
            let filter = if ext.is_empty() {
                "*".to_string()
            } else {
                format!("*.{}|{filter_name}", ext)
            };
            let out = Command::new(kdialog)
                .arg("--title")
                .arg(title)
                .arg("--getopenfilename")
                .arg(".")
                .arg(filter)
                .output()
                .map_err(|e| PlatformError::Other(format!("kdialog failed: {e}")))?;
            if !out.status.success() {
                return Ok(None);
            }
            let picked = String::from_utf8_lossy(&out.stdout).trim().to_string();
            return Ok((!picked.is_empty()).then_some(picked));
        }
        #[cfg(target_os = "macos")]
        {
            let script = if ext.is_empty() {
                format!(
                    "POSIX path of (choose file with prompt \"{}\")",
                    title.replace('"', "'")
                )
            } else {
                format!(
                    "POSIX path of (choose file with prompt \"{}\" of type {{\"{}\"}})",
                    title.replace('"', "'"),
                    ext
                )
            };
            let out = Command::new("osascript")
                .arg("-e")
                .arg(script)
                .output()
                .map_err(|e| PlatformError::Other(format!("osascript failed: {e}")))?;
            if !out.status.success() {
                return Ok(None);
            }
            let picked = String::from_utf8_lossy(&out.stdout).trim().to_string();
            return Ok((!picked.is_empty()).then_some(picked));
        }
        #[cfg(not(target_os = "macos"))]
        {
            let _ = (title, filter_name, ext);
            Err(PlatformError::Unsupported(
                "native file picker (install zenity or kdialog)",
            ))
        }
    }

    fn print_images_native(
        &self,
        printer: Option<&str>,
        images: &[PathBuf],
        opts: &PrintOptions,
    ) -> PlatformResult<()> {
        if images.is_empty() {
            return Err(PlatformError::Other("no images to print".into()));
        }
        let mut args = lp_print_args(printer, opts)?;
        for img in images {
            args.push(img.to_string_lossy().to_string());
        }
        run_lp(&args)
    }

    fn print_pdf_native(
        &self,
        printer: Option<&str>,
        pdf: &Path,
        opts: &PrintOptions,
    ) -> PlatformResult<()> {
        if !pdf.is_file() {
            return Err(PlatformError::Other(format!(
                "file to print not found: {}",
                pdf.display()
            )));
        }
        let mut args = lp_print_args(printer, opts)?;
        // Page range / subset / reverse are honoured by CUPS via `page-ranges`,
        // `page-set` and `outputorder`.
        match opts.page_range_mode.as_str() {
            "custom" => {
                let raw = rasd_core::print_core::normalize_digits(&opts.page_range_custom)
                    .replace(['،', '؛'], ",");
                let cleaned: String = raw.chars().filter(|c| !c.is_whitespace()).collect();
                if cleaned.is_empty() {
                    return Err(PlatformError::Other("Page range is empty".into()));
                }
                args.push("-o".into());
                args.push(format!("page-ranges={cleaned}"));
            }
            "current" => {
                args.push("-o".into());
                args.push(format!("page-ranges={}", opts.current_page.max(1)));
            }
            _ => {}
        }
        match opts.subset.as_str() {
            "odd" => {
                args.push("-o".into());
                args.push("page-set=odd".into());
            }
            "even" => {
                args.push("-o".into());
                args.push("page-set=even".into());
            }
            _ => {}
        }
        if opts.reverse_order {
            args.push("-o".into());
            args.push("outputorder=reverse".into());
        }
        args.push(pdf.to_string_lossy().to_string());
        run_lp(&args)
    }

    fn print_file(&self, path: &Path) -> PlatformResult<()> {
        if !path.is_file() {
            return Err(PlatformError::Other(format!(
                "file to print not found: {}",
                path.display()
            )));
        }
        let out = Command::new("lp")
            .arg(path.to_string_lossy().to_string())
            .output()
            .map_err(|e| PlatformError::Other(format!("lp failed: {e}")))?;
        if !out.status.success() {
            return Err(PlatformError::Other(format!(
                "lp failed: {}",
                String::from_utf8_lossy(&out.stderr).trim()
            )));
        }
        Ok(())
    }

    fn export_office_to_pdf(&self, input: &Path, output: &Path) -> PlatformResult<()> {
        if !input.is_file() {
            return Err(PlatformError::Other(format!(
                "input file not found: {}",
                input.display()
            )));
        }
        let soffice = which("soffice")
            .or_else(|| which("libreoffice"))
            .or_else(|| {
                let mac = PathBuf::from("/Applications/LibreOffice.app/Contents/MacOS/soffice");
                mac.is_file().then_some(mac)
            })
            .ok_or(PlatformError::Unsupported("LibreOffice (soffice) not found"))?;
        let out_dir = output
            .parent()
            .map(Path::to_path_buf)
            .unwrap_or_else(std::env::temp_dir);
        std::fs::create_dir_all(&out_dir)?;
        let out = Command::new(soffice)
            .arg("--headless")
            .arg("--convert-to")
            .arg("pdf")
            .arg("--outdir")
            .arg(&out_dir)
            .arg(input)
            .output()
            .map_err(|e| PlatformError::Other(format!("soffice failed: {e}")))?;
        if !out.status.success() {
            return Err(PlatformError::Other(format!(
                "soffice export failed: {}",
                String::from_utf8_lossy(&out.stderr).trim()
            )));
        }
        // soffice names the output after the input; align to the requested output path.
        let produced = out_dir.join(
            input
                .file_stem()
                .map(|s| s.to_os_string())
                .unwrap_or_default(),
        )
        .with_extension("pdf");
        if produced != output && produced.is_file() {
            std::fs::copy(&produced, output)?;
            let _ = std::fs::remove_file(&produced);
        }
        if output.is_file() {
            Ok(())
        } else {
            Err(PlatformError::Other("soffice did not produce a PDF".into()))
        }
    }

    fn find_dwg_converter(&self) -> Option<PathBuf> {
        for name in ["ODAFileConverter", "oda_file_converter", "dwg2dxf", "accoreconsole"] {
            if let Some(p) = which(name) {
                return Some(p);
            }
        }
        if cfg!(target_os = "macos") {
            for root in [
                PathBuf::from("/Applications/ODA"),
                PathBuf::from("/Applications/Autodesk"),
            ] {
                if let Some(p) = find_file_recursive(&root, "ODAFileConverter", 4) {
                    return Some(p);
                }
            }
        } else {
            for root in [PathBuf::from("/opt/oda"), PathBuf::from("/opt/ODA")] {
                if let Some(p) = find_file_recursive(&root, "ODAFileConverter", 4) {
                    return Some(p);
                }
            }
        }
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
        // Favicon downloading is only wired on Windows; the UI falls back to the
        // Material symbol when no cached icon exists.
        Ok(None)
    }

    fn move_to_trash(&self, path: &Path) -> PlatformResult<()> {
        if !path.exists() {
            return Err(PlatformError::Other(format!(
                "path does not exist: {}",
                path.display()
            )));
        }
        for tool in ["gio", "trash-put"] {
            if which(tool).is_some() {
                let mut cmd = Command::new(tool);
                if tool == "gio" {
                    cmd.arg("trash");
                }
                cmd.arg(path);
                if let Ok(status) = cmd.status() {
                    if status.success() {
                        return Ok(());
                    }
                }
            }
        }
        // Fallback: move into APP_DATA_DIR/.recycle_bin (never inside the LOG folder).
        let bin = self.app_data_dir().join(".recycle_bin");
        std::fs::create_dir_all(&bin)?;
        let name = path
            .file_name()
            .map(|n| n.to_string_lossy().to_string())
            .unwrap_or_else(|| "item".into());
        let stamp = chrono::Local::now().format("%Y%m%d_%H%M%S_%3f");
        let dest = bin.join(format!("{stamp}_{name}"));
        std::fs::rename(path, &dest)?;
        Ok(())
    }

    fn install_win_shortcut_hook(
        &self,
        _spec: &ShortcutSpec,
        _callback: ShortcutCallback,
    ) -> PlatformResult<HotkeyHandle> {
        // Global low-level keyboard hooks are Windows-specific. Desktop shortcuts are handled
        // through in-window key bindings on Unix; return an inert handle gracefully.
        Err(PlatformError::Unsupported(
            "global Win+Space shortcut hook on Unix",
        ))
    }

    fn kill_process_tree(&self, pid: u32) -> PlatformResult<()> {
        if pid == 0 {
            return Ok(());
        }
        // Kill process group first, then direct PID as fallback.
        let _ = Command::new("kill")
            .args(["-9", &format!("-{pid}")])
            .stdin(std::process::Stdio::null())
            .stdout(std::process::Stdio::null())
            .stderr(std::process::Stdio::null())
            .status();
        let _ = Command::new("kill")
            .args(["-9", &pid.to_string()])
            .stdin(std::process::Stdio::null())
            .stdout(std::process::Stdio::null())
            .stderr(std::process::Stdio::null())
            .status();
        Ok(())
    }

    fn system_font_paths(&self) -> Vec<PathBuf> {
        let mut out = Vec::new();
        #[cfg(target_os = "macos")]
        {
            for p in [
                "/System/Library/Fonts/Supplemental/Arial.ttf",
                "/Library/Fonts/Arial.ttf",
                "/System/Library/Fonts/GeezaPro.ttc",
            ] {
                out.push(PathBuf::from(p));
            }
        }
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

    fn configure_hidden_command(&self, _cmd: &mut Command) {}
}

fn render_file_thumbnail(path: &Path, size: u32) -> PlatformResult<Vec<u8>> {
    let size = size.clamp(16, 2048);
    let img = image::open(path)
        .map_err(|e| PlatformError::Other(format!("cannot open {}: {e}", path.display())))?;
    let mut rgba = img.to_rgba8();
    let (w, h) = (rgba.width(), rgba.height());
    if w != size || h != size {
        // Preserve aspect ratio inside a transparent square canvas.
        let scale = (size as f32 / w as f32).min(size as f32 / h as f32);
        let nw = ((w as f32 * scale).round() as u32).max(1);
        let nh = ((h as f32 * scale).round() as u32).max(1);
        let resized = image::imageops::resize(&rgba, nw, nh, image::imageops::FilterType::Lanczos3);
        rgba = image::RgbaImage::new(size, size);
        let ox = (size - nw) / 2;
        let oy = (size - nh) / 2;
        image::imageops::overlay(&mut rgba, &resized, ox as i64, oy as i64);
    }
    let mut cursor = std::io::Cursor::new(Vec::new());
    image::DynamicImage::ImageRgba8(rgba)
        .write_to(&mut cursor, image::ImageFormat::Png)
        .map_err(|e| PlatformError::Other(format!("png encode failed: {e}")))?;
    Ok(cursor.into_inner())
}

// Keep the shared encoder referenced so the helper isn't flagged as dead code on non-Windows.
#[allow(dead_code)]
/// Builds CUPS `lp` arguments from the shared print options.
fn lp_print_args(printer: Option<&str>, opts: &PrintOptions) -> PlatformResult<Vec<String>> {
    use rasd_core::print_core;
    print_core::validate_options(opts).map_err(|e| PlatformError::Other(e.to_string()))?;
    let mut args: Vec<String> = Vec::new();
    if let Some(p) = printer.filter(|p| !p.trim().is_empty()) {
        args.push("-d".into());
        args.push(p.trim().to_string());
    }
    args.push("-n".into());
    args.push(opts.copies.clamp(1, 99).to_string());
    args.push("-o".into());
    args.push(
        if opts.orientation == "landscape" {
            "orientation-requested=4"
        } else {
            "orientation-requested=3"
        }
        .into(),
    );
    args.push("-o".into());
    args.push(
        match opts.fit_mode.as_str() {
            "fill" => "fit-to-page",
            "actual" => "noscale",
            "custom_scale" => "scaling",
            _ => "fit-to-page",
        }
        .into(),
    );
    if opts.fit_mode == "custom_scale" {
        args.push("-o".into());
        args.push(format!("scaling={}", opts.custom_scale.clamp(10, 400)));
    }
    args.push("-o".into());
    args.push(
        match opts.duplex.as_str() {
            "long_edge" => "sides=two-sided-long-edge",
            "short_edge" => "sides=two-sided-short-edge",
            _ => "sides=one-sided",
        }
        .into(),
    );
    if opts.n_up > 1 {
        args.push("-o".into());
        args.push(format!("number-up={}", opts.n_up));
    }
    let media = match opts.paper_size.to_ascii_lowercase().as_str() {
        "a4" => Some("A4"),
        "a3" => Some("A3"),
        "a5" => Some("A5"),
        "letter" => Some("Letter"),
        "legal" => Some("Legal"),
        _ => None,
    };
    if let Some(m) = media {
        args.push("-o".into());
        args.push(format!("media={m}"));
    }
    let margins = print_core::margins_mm(opts).map_err(|e| PlatformError::Other(e.to_string()))?;
    let pt = |mm: f32| mm * 72.0 / 25.4;
    for (key, val) in [
        ("page-top", margins.top),
        ("page-bottom", margins.bottom),
        ("page-left", margins.left),
        ("page-right", margins.right),
    ] {
        args.push("-o".into());
        args.push(format!("{key}={:.2}", pt(val)));
    }
    args.push("-o".into());
    args.push(
        if opts.color_mode == "grayscale" {
            "print-color-mode=monochrome"
        } else {
            "print-color-mode=color"
        }
        .into(),
    );
    if opts.collate {
        args.push("-o".into());
        args.push("collate=true".into());
    }
    Ok(args)
}

fn run_lp(args: &[String]) -> PlatformResult<()> {
    let out = Command::new("lp")
        .args(args)
        .output()
        .map_err(|e| PlatformError::Other(format!("lp failed: {e}")))?;
    if !out.status.success() {
        return Err(PlatformError::Other(format!(
            "lp failed: {}",
            String::from_utf8_lossy(&out.stderr).trim()
        )));
    }
    Ok(())
}

fn _encode_via_shared(w: u32, h: u32, rgba: &[u8]) -> PlatformResult<Vec<u8>> {
    crate::encode_rgba_png(w, h, rgba)
}

#[allow(dead_code)]
fn _arc_type_hint(_: Arc<dyn Fn() + Send + Sync>) {}
