//! Windows platform adapter — Win32 / GDI32 / Shell / Printing / Low-level keyboard hook.
//! Compiled ONLY on `target_os = "windows"`.

use crate::{
    HotkeyHandle, PlatformError, PlatformResult, PlatformServices, PrintOptions, PrinterInfo,
    ShortcutCallback, ShortcutSpec, SystemSnapshot,
};
use std::collections::HashMap;
use std::ffi::c_void;
use std::os::windows::ffi::OsStrExt;
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::atomic::{AtomicPtr, AtomicU32, Ordering};
use std::sync::{Mutex, OnceLock};

use windows::core::{w, HRESULT, HSTRING, PCWSTR, PWSTR};
use windows::Win32::Foundation::{
    ERROR_CANCELLED, HANDLE, HWND, LPARAM, LRESULT, RPC_E_CHANGED_MODE, SIZE, WPARAM,
};
use windows::Win32::Graphics::Gdi::{
    CreateCompatibleDC, CreateDIBSection, CreateDCW, DeleteDC, DeleteObject, GetDC, GetDeviceCaps,
    GetDIBits, GetObjectW, IntersectClipRect, ReleaseDC, RestoreDC, SaveDC, SelectObject,
    SetStretchBltMode, StretchDIBits, BITMAP, BITMAPINFO, BITMAPINFOHEADER, DEVMODEW,
    DEVMODE_FIELD_FLAGS, DIB_RGB_COLORS, DMCOLOR_COLOR, DMCOLOR_MONOCHROME, DMDUP_HORIZONTAL,
    DMDUP_SIMPLEX, DMDUP_VERTICAL, DMPAPER_A3, DMPAPER_A4, DMPAPER_A5, DMPAPER_LEGAL,
    DMPAPER_LETTER, DMORIENT_LANDSCAPE, DMORIENT_PORTRAIT, DM_COLOR, DM_COPIES, DM_DUPLEX,
    DM_IN_BUFFER, DM_ORIENTATION, DM_OUT_BUFFER, DM_PAPERSIZE, HALFTONE, HGDIOBJ, HORZRES,
    LOGPIXELSX, LOGPIXELSY, SRCCOPY, VERTRES,
};
use windows::Win32::Graphics::Printing::{
    ClosePrinter, DocumentPropertiesW, EnumPrintersW, GetDefaultPrinterW, OpenPrinterW,
    PRINTER_ENUM_CONNECTIONS, PRINTER_ENUM_LOCAL, PRINTER_INFO_4W,
};
use windows::Win32::Networking::WinHttp::{
    WinHttpCloseHandle, WinHttpConnect, WinHttpOpen, WinHttpOpenRequest, WinHttpQueryHeaders,
    WinHttpReadData, WinHttpReceiveResponse, WinHttpSendRequest, WinHttpSetTimeouts,
    WINHTTP_ACCESS_TYPE_DEFAULT_PROXY, WINHTTP_FLAG_SECURE, WINHTTP_OPEN_REQUEST_FLAGS,
    WINHTTP_QUERY_FLAG_NUMBER, WINHTTP_QUERY_STATUS_CODE,
};
use windows::Win32::Storage::FileSystem::{GetShortPathNameW, FILE_FLAGS_AND_ATTRIBUTES};
use windows::Win32::Storage::Xps::{EndDoc, EndPage, StartDocW, StartPage, DOCINFOW};
use windows::Win32::System::Com::{
    CoCreateInstance, CoInitializeEx, CoTaskMemFree, CoUninitialize, CLSCTX_INPROC_SERVER,
    COINIT_APARTMENTTHREADED,
};
use windows::Win32::System::LibraryLoader::GetModuleHandleW;
use windows::Win32::System::Power::{GetSystemPowerStatus, SYSTEM_POWER_STATUS};
use windows::Win32::System::SystemInformation::{
    GetTickCount64, GlobalMemoryStatusEx, MEMORYSTATUSEX,
};
use windows::Win32::System::Threading::{GetCurrentThreadId, GetSystemTimes};
use windows::Win32::UI::Input::KeyboardAndMouse::{
    GetAsyncKeyState, GetKeyState, GetKeyboardLayout, GetLastInputInfo, KEYBD_EVENT_FLAGS,
    LASTINPUTINFO, VK_CAPITAL, VK_CONTROL, VK_LWIN, VK_MENU, VK_RWIN, VK_SHIFT,
};
use windows::Win32::UI::Shell::{
    FileOpenDialog, IFileOpenDialog, ILCreateFromPathW, ILFree, IShellItem,
    IShellItemImageFactory, SHChangeNotify, SHCreateItemFromParsingName, SHFileOperationW,
    SHGetFileInfoW, SHOpenFolderAndSelectItems, FOS_FORCEFILESYSTEM, FOS_NOCHANGEDIR,
    FOS_PATHMUSTEXIST, FOS_PICKFOLDERS, FO_DELETE, FOF_ALLOWUNDO, FOF_NOCONFIRMATION,
    FOF_NOERRORUI, FOF_SILENT, SHCNE_ASSOCCHANGED, SHCNE_UPDATEITEM, SHCNF_FLUSH, SHCNF_IDLIST,
    SHCNF_PATHW, SHFILEINFOW, SHFILEOPSTRUCTW,
    SHGFI_ICON, SHGFI_LARGEICON, SIGDN_FILESYSPATH, SIIGBF_BIGGERSIZEOK, SIIGBF_THUMBNAILONLY,
    ShellExecuteW,
};
use windows::Win32::UI::WindowsAndMessaging::{
    CallNextHookEx, DestroyIcon, DispatchMessageW, DrawIconEx, GetAncestor, GetForegroundWindow,
    GetIconInfo, GetMessageW, GetSystemMetrics, GetWindowThreadProcessId, LoadImageW,
    PostThreadMessageW, SendMessageW, SetWindowsHookExW, TranslateMessage, UnhookWindowsHookEx,
    DI_NORMAL, GA_ROOT, HHOOK, HICON, ICONINFO, ICON_BIG, ICON_SMALL, IMAGE_ICON, KBDLLHOOKSTRUCT,
    LR_LOADFROMFILE, MSG, SM_CXICON, SM_CXSMICON, SM_CYICON, SM_CYSMICON, SW_HIDE, SW_SHOWNORMAL,
    WH_KEYBOARD_LL, WM_KEYDOWN, WM_KEYUP, WM_QUIT, WM_SETICON, WM_SYSKEYDOWN, WM_SYSKEYUP,
};

pub struct WindowsPlatform {
    /// Previous `(idle, kernel, user)` FILETIME counters for CPU% sampling.
    cpu_sample: std::sync::Mutex<Option<(u64, u64, u64)>>,
}

impl WindowsPlatform {
    pub fn new() -> Self {
        Self {
            cpu_sample: std::sync::Mutex::new(None),
        }
    }
}

fn filetime_to_u64(ft: windows::Win32::Foundation::FILETIME) -> u64 {
    ((ft.dwHighDateTime as u64) << 32) | ft.dwLowDateTime as u64
}

impl Default for WindowsPlatform {
    fn default() -> Self {
        Self::new()
    }
}

// ---------------------------------------------------------------------------
// Win32 → PNG helpers
// ---------------------------------------------------------------------------

fn bgra_to_rgba(bgra: &[u8], un_premultiply: bool) -> Vec<u8> {
    let mut out = vec![0u8; bgra.len()];
    for (src, dst) in bgra
        .as_chunks::<4>()
        .0
        .iter()
        .zip(out.as_chunks_mut::<4>().0.iter_mut())
    {
        let b = src[0] as u32;
        let g = src[1] as u32;
        let r = src[2] as u32;
        let a = src[3];
        if un_premultiply && a > 0 && a < 255 {
            dst[0] = ((r * 255) / a as u32).min(255) as u8;
            dst[1] = ((g * 255) / a as u32).min(255) as u8;
            dst[2] = ((b * 255) / a as u32).min(255) as u8;
        } else {
            dst[0] = r as u8;
            dst[1] = g as u8;
            dst[2] = b as u8;
        }
        dst[3] = a;
    }
    // If the alpha channel is completely empty (legacy icons), treat the bitmap as opaque.
    if out.as_chunks::<4>().0.iter().all(|p| p[3] == 0) {
        for p in out.as_chunks_mut::<4>().0 {
            p[3] = 255;
        }
    }
    out
}

fn encode_sized_rgba(rgba: &[u8], w: u32, h: u32, size: u32) -> PlatformResult<Vec<u8>> {
    let Some(img) = image::RgbaImage::from_raw(w, h, rgba.to_vec()) else {
        return Err(PlatformError::Other("invalid image buffer".into()));
    };
    let img = if w != size || h != size {
        image::imageops::resize(&img, size, size, image::imageops::FilterType::Lanczos3)
    } else {
        img
    };
    let mut cursor = std::io::Cursor::new(Vec::new());
    image::DynamicImage::ImageRgba8(img)
        .write_to(&mut cursor, image::ImageFormat::Png)
        .map_err(|e| PlatformError::Other(format!("png encode failed: {e}")))?;
    Ok(cursor.into_inner())
}

fn make_bitmap_info(width: i32, height: i32) -> BITMAPINFO {
    BITMAPINFO {
        bmiHeader: BITMAPINFOHEADER {
            biSize: std::mem::size_of::<BITMAPINFOHEADER>() as u32,
            biWidth: width,
            biHeight: height,
            biPlanes: 1,
            biBitCount: 32,
            biCompression: 0, // BI_RGB
            ..Default::default()
        },
        ..Default::default()
    }
}

unsafe fn hicon_to_rgba(hicon: HICON, size: u32) -> PlatformResult<Vec<u8>> {
    let hdc_screen = GetDC(None);
    if hdc_screen.0.is_null() {
        return Err(PlatformError::Other("GetDC failed".into()));
    }
    let hdc_mem = CreateCompatibleDC(hdc_screen);
    let bmi = make_bitmap_info(size as i32, -(size as i32));
    let mut bits: *mut c_void = std::ptr::null_mut();
    let hbmp = CreateDIBSection(hdc_mem, &bmi, DIB_RGB_COLORS, &mut bits, None, 0)
        .map_err(|e| PlatformError::Other(format!("CreateDIBSection failed: {e}")))?;
    let old = SelectObject(hdc_mem, HGDIOBJ(hbmp.0));
    let _ = DrawIconEx(
        hdc_mem,
        0,
        0,
        hicon,
        size as i32,
        size as i32,
        0,
        None,
        DI_NORMAL,
    );
    let len = (size * size * 4) as usize;
    let mut bgra = vec![0u8; len];
    if !bits.is_null() {
        std::ptr::copy_nonoverlapping(bits as *const u8, bgra.as_mut_ptr(), len);
    }
    let _ = SelectObject(hdc_mem, old);
    let _ = DeleteObject(HGDIOBJ(hbmp.0));
    let _ = DeleteDC(hdc_mem);
    ReleaseDC(None, hdc_screen);
    Ok(bgra_to_rgba(&bgra, false))
}

unsafe fn hbitmap_to_rgba(hbitmap: windows::Win32::Graphics::Gdi::HBITMAP) -> PlatformResult<(u32, u32, Vec<u8>)> {
    let mut bmp = BITMAP::default();
    let got = GetObjectW(
        HGDIOBJ(hbitmap.0),
        std::mem::size_of::<BITMAP>() as i32,
        Some(&mut bmp as *mut _ as *mut c_void),
    );
    if got == 0 || bmp.bmWidth <= 0 || bmp.bmHeight == 0 {
        return Err(PlatformError::Other("GetObjectW(BITMAP) failed".into()));
    }
    let w = bmp.bmWidth as u32;
    let h = bmp.bmHeight.unsigned_abs();
    let hdc = GetDC(None);
    let mut bmi = make_bitmap_info(w as i32, -(h as i32));
    let mut bgra = vec![0u8; (w * h * 4) as usize];
    let lines = GetDIBits(
        hdc,
        hbitmap,
        0,
        h,
        Some(bgra.as_mut_ptr() as *mut c_void),
        &mut bmi,
        DIB_RGB_COLORS,
    );
    ReleaseDC(None, hdc);
    if lines == 0 {
        return Err(PlatformError::Other("GetDIBits failed".into()));
    }
    Ok((w, h, bgra_to_rgba(&bgra, true)))
}

fn win_err(context: &str, e: windows::core::Error) -> PlatformError {
    PlatformError::Other(format!("{context}: {e}"))
}

// ---------------------------------------------------------------------------
// Converters / shortcut parsing
// ---------------------------------------------------------------------------

fn which_in_path(names: &[&str]) -> Option<PathBuf> {
    let path = std::env::var_os("PATH")?;
    for dir in std::env::split_paths(&path) {
        for name in names {
            let cand = dir.join(name);
            if cand.is_file() {
                return Some(cand);
            }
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
    dirs.sort();
    dirs.reverse();
    for d in dirs {
        if let Some(f) = find_file_recursive(&d, file_name, depth - 1) {
            return Some(f);
        }
    }
    None
}

fn registry_autocad_consoles() -> Vec<PathBuf> {
    let mut found = Vec::new();
    use std::os::windows::process::CommandExt;
    const CREATE_NO_WINDOW: u32 = 0x0800_0000;
    let Ok(out) = Command::new("reg")
        .args(["query", r"HKLM\SOFTWARE\Autodesk\AutoCAD", "/s", "/v", "AcadLocation"])
        .creation_flags(CREATE_NO_WINDOW)
        .output()
    else {
        return found;
    };
    if !out.status.success() {
        return found;
    }
    let text = String::from_utf16_lossy(
        &out.stdout
            .as_chunks::<2>()
            .0
            .iter()
            .map(|c| u16::from_le_bytes([c[0], c[1]]))
            .collect::<Vec<u16>>(),
    );
    for line in text.lines() {
        if let Some(pos) = line.find("REG_SZ") {
            let loc = line[pos + 6..].trim();
            if !loc.is_empty() {
                let cand = PathBuf::from(loc).join("accoreconsole.exe");
                if cand.is_file() {
                    found.push(cand);
                }
            }
        }
    }
    found
}

fn parse_vk(name: &str) -> Option<u32> {
    let up = name.trim().to_ascii_uppercase();
    if up.len() == 1 {
        let c = up.as_bytes()[0];
        if c.is_ascii_alphanumeric() {
            return Some(c as u32);
        }
    }
    if let Some(rest) = up.strip_prefix('F') {
        if let Ok(n) = rest.parse::<u32>() {
            if (1..=24).contains(&n) {
                return Some(0x70 + n - 1);
            }
        }
    }
    Some(match up.as_str() {
        "SPACE" | "SPACEBAR" => 0x20,
        "TAB" => 0x09,
        "ENTER" | "RETURN" => 0x0D,
        "ESC" | "ESCAPE" => 0x1B,
        "BACKSPACE" => 0x08,
        "DELETE" | "DEL" => 0x2E,
        "INSERT" | "INS" => 0x2D,
        "HOME" => 0x24,
        "END" => 0x23,
        "PAGEUP" | "PGUP" => 0x21,
        "PAGEDOWN" | "PGDN" => 0x22,
        "UP" => 0x26,
        "DOWN" => 0x28,
        "LEFT" => 0x25,
        "RIGHT" => 0x27,
        "`" | "OEM_3" => 0xC0,
        "," => 0xBC,
        "." => 0xBE,
        "/" => 0xBF,
        ";" => 0xBA,
        "'" => 0xDE,
        "[" => 0xDB,
        "\\" => 0xDC,
        "]" => 0xDD,
        "-" => 0xBD,
        "=" => 0xBB,
        _ => return None,
    })
}

#[derive(Debug, Clone, Copy)]
struct ParsedCombo {
    vk: u32,
    win: bool,
    ctrl: bool,
    alt: bool,
    shift: bool,
}

fn parse_shortcut(spec: &ShortcutSpec) -> Option<ParsedCombo> {
    let mut win = spec.win;
    let mut ctrl = spec.ctrl;
    let mut alt = spec.alt;
    let mut shift = spec.shift;
    let mut key = spec.key.trim().to_string();
    if key.contains('+') {
        let parts: Vec<&str> = key.split('+').map(|p| p.trim()).filter(|p| !p.is_empty()).collect();
        if let Some((last, mods)) = parts.split_last() {
            for m in mods {
                match m.to_ascii_lowercase().as_str() {
                    "win" | "windows" | "super" | "meta" => win = true,
                    "ctrl" | "control" => ctrl = true,
                    "alt" => alt = true,
                    "shift" => shift = true,
                    _ => {}
                }
            }
            key = last.to_string();
        }
    }
    let vk = parse_vk(&key)?;
    Some(ParsedCombo { vk, win, ctrl, alt, shift })
}

// ---------------------------------------------------------------------------
// Low-level keyboard hook state (WH_KEYBOARD_LL, mirrors Python quick_palette)
// ---------------------------------------------------------------------------

struct HookState {
    combo: ParsedCombo,
    callback: ShortcutCallback,
    pending_vk: AtomicU32,
}

static HOOK_STATE: AtomicPtr<HookState> = AtomicPtr::new(std::ptr::null_mut());

unsafe extern "system" fn low_level_keyboard_proc(
    code: i32,
    wparam: WPARAM,
    lparam: LPARAM,
) -> LRESULT {
    if code == 0 && lparam.0 != 0 {
        let state_ptr = HOOK_STATE.load(Ordering::Acquire);
        if !state_ptr.is_null() {
            let state = &*state_ptr;
            let kb = &*(lparam.0 as *const KBDLLHOOKSTRUCT);
            let flags = kb.flags.0;
            let injected = (flags & 0x10) != 0; // LLKHF_INJECTED
            if !injected {
                let msg = wparam.0 as u32;
                let is_down = msg == WM_KEYDOWN || msg == WM_SYSKEYDOWN;
                let is_up = msg == WM_KEYUP || msg == WM_SYSKEYUP;
                if kb.vkCode == state.combo.vk {
                    if is_down && modifiers_match(&state.combo) {
                        state.pending_vk.store(state.combo.vk, Ordering::Release);
                        // Let Windows know the Win key was "used" so the Start menu does not open.
                        let mask = 0xFCu32;
                        keybd_event(mask as u8, 0, 0, 0);
                        keybd_event(mask as u8, 0, 0x0002, 0);
                        let cb = state.callback.clone();
                        std::thread::spawn(move || cb());
                        return LRESULT(1);
                    }
                    if is_up && state.pending_vk.load(Ordering::Acquire) == state.combo.vk {
                        state.pending_vk.store(0, Ordering::Release);
                        return LRESULT(1);
                    }
                } else if is_up
                    && state.pending_vk.load(Ordering::Acquire) != 0
                {
                    state.pending_vk.store(0, Ordering::Release);
                }
            }
        }
    }
    CallNextHookEx(HHOOK::default(), code, wparam, lparam)
}

unsafe fn modifiers_match(combo: &ParsedCombo) -> bool {
    let win_down = (GetAsyncKeyState(VK_LWIN.0 as i32) as u16 & 0x8000) != 0
        || (GetAsyncKeyState(VK_RWIN.0 as i32) as u16 & 0x8000) != 0;
    let ctrl_down = (GetAsyncKeyState(VK_CONTROL.0 as i32) as u16 & 0x8000) != 0;
    let alt_down = (GetAsyncKeyState(VK_MENU.0 as i32) as u16 & 0x8000) != 0;
    let shift_down = (GetAsyncKeyState(VK_SHIFT.0 as i32) as u16 & 0x8000) != 0;
    if win_down != (combo.win || combo.ctrl || combo.alt || combo.shift) && !combo.win {
        return false;
    }
    if combo.win && !win_down {
        return false;
    }
    ctrl_down == combo.ctrl && alt_down == combo.alt && shift_down == combo.shift
}

#[allow(non_snake_case)]
unsafe fn keybd_event(bVk: u8, bScan: u8, dwFlags: u32, dwExtraInfo: usize) {
    windows::Win32::UI::Input::KeyboardAndMouse::keybd_event(
        bVk,
        bScan,
        KEYBD_EVENT_FLAGS(dwFlags),
        dwExtraInfo,
    );
}

/// True when the foreground window belongs to `my_pid` (kept for diagnostics/tests).
#[allow(dead_code)]
pub(crate) unsafe fn is_rasd_foreground(my_pid: u32) -> bool {
    let fg: HWND = GetForegroundWindow();
    if fg.0.is_null() {
        return false;
    }
    let mut pid: u32 = 0;
    GetWindowThreadProcessId(fg, Some(&mut pid as *mut u32));
    if pid == my_pid {
        return true;
    }
    let root = GetAncestor(fg, GA_ROOT);
    if !root.0.is_null() && root.0 != fg.0 {
        let mut root_pid: u32 = 0;
        GetWindowThreadProcessId(root, Some(&mut root_pid as *mut u32));
        if root_pid == my_pid {
            return true;
        }
    }
    false
}

// ---------------------------------------------------------------------------
// Favicon fetching (WinHTTP) + trash + cached icons
// ---------------------------------------------------------------------------

fn favicon_ext(bytes: &[u8]) -> Option<&'static str> {
    if bytes.starts_with(&[0x00, 0x00, 0x01, 0x00]) {
        return Some("ico");
    }
    if bytes.starts_with(&[0x89, b'P', b'N', b'G', 0x0D, 0x0A, 0x1A, 0x0A]) {
        return Some("png");
    }
    if bytes.starts_with(&[0xFF, 0xD8, 0xFF]) {
        return Some("jpg");
    }
    if bytes.starts_with(b"GIF87a") || bytes.starts_with(b"GIF89a") {
        return Some("gif");
    }
    if bytes.len() >= 12 && &bytes[0..4] == b"RIFF" && &bytes[8..12] == b"WEBP" {
        return Some("webp");
    }
    let head = &bytes[..bytes.len().min(512)];
    let text = String::from_utf8_lossy(head);
    let trimmed = text.trim_start();
    if trimmed.starts_with("<svg")
        || (trimmed.starts_with("<?xml") && text.to_ascii_lowercase().contains("<svg"))
    {
        return Some("svg");
    }
    None
}

/// Downloads `<scheme>://<host>/favicon.ico` using WinHTTP. Returns `None` on any failure.
fn fetch_favicon_winhttp(host: &str, https: bool) -> Option<Vec<u8>> {
    unsafe {
        let agent = HSTRING::from("RASD/1.1.0 (Windows)");
        let session = WinHttpOpen(
            PCWSTR(agent.as_ptr()),
            WINHTTP_ACCESS_TYPE_DEFAULT_PROXY,
            PCWSTR(std::ptr::null()),
            PCWSTR(std::ptr::null()),
            0,
        );
        if session.is_null() {
            return None;
        }
        let _ = WinHttpSetTimeouts(session, 3000, 3000, 4000, 4000);
        let host_w = HSTRING::from(host);
        let connect = WinHttpConnect(
            session,
            PCWSTR(host_w.as_ptr()),
            if https { 443u16 } else { 80u16 },
            0,
        );
        if connect.is_null() {
            let _ = WinHttpCloseHandle(session);
            return None;
        }
        let flags = if https {
            WINHTTP_FLAG_SECURE
        } else {
            WINHTTP_OPEN_REQUEST_FLAGS(0)
        };
        let request = WinHttpOpenRequest(
            connect,
            w!("GET"),
            w!("/favicon.ico"),
            PCWSTR(std::ptr::null()),
            PCWSTR(std::ptr::null()),
            std::ptr::null(),
            flags,
        );
        let mut result: Option<Vec<u8>> = None;
        if !request.is_null() {
            if WinHttpSendRequest(request, None, None, 0, 0, 0).is_ok()
                && WinHttpReceiveResponse(request, std::ptr::null_mut()).is_ok()
            {
                let mut status: u32 = 0;
                let mut len: u32 = 4;
                let mut index: u32 = 0;
                let status_ok = WinHttpQueryHeaders(
                    request,
                    WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER,
                    PCWSTR(std::ptr::null()),
                    Some(&mut status as *mut u32 as *mut c_void),
                    &mut len,
                    &mut index,
                )
                .is_ok();
                if status_ok && status == 200 {
                    let mut data: Vec<u8> = Vec::new();
                    let mut buf = vec![0u8; 16_384];
                    loop {
                        let mut read: u32 = 0;
                        if WinHttpReadData(
                            request,
                            buf.as_mut_ptr() as *mut c_void,
                            buf.len() as u32,
                            &mut read,
                        )
                        .is_err()
                        {
                            break;
                        }
                        if read == 0 {
                            break;
                        }
                        data.extend_from_slice(&buf[..read as usize]);
                        if data.len() > 262_144 {
                            data.clear();
                            break;
                        }
                    }
                    if !data.is_empty() {
                        result = Some(data);
                    }
                }
            }
            let _ = WinHttpCloseHandle(request);
        }
        let _ = WinHttpCloseHandle(connect);
        let _ = WinHttpCloseHandle(session);
        result
    }
}

fn fetch_favicon_bytes(host: &str) -> Option<Vec<u8>> {
    // `ipapi`-style hosts without a dot (e.g. localhost) are only tried over http.
    if host.contains('.') {
        if let Some(bytes) = fetch_favicon_winhttp(host, true) {
            return Some(bytes);
        }
    }
    fetch_favicon_winhttp(host, false)
}

// ---------------------------------------------------------------------------
// Print helpers (DEVMODE builder, SumatraPDF lookup, fit math)
// ---------------------------------------------------------------------------

fn default_printer_name() -> Option<String> {
    unsafe {
        let mut needed: u32 = 0;
        let _ = GetDefaultPrinterW(PWSTR::null(), &mut needed);
        if needed == 0 {
            return None;
        }
        let mut buf = vec![0u16; needed as usize];
        let mut len = needed;
        if GetDefaultPrinterW(PWSTR(buf.as_mut_ptr()), &mut len).as_bool() {
            let end = buf.iter().position(|&c| c == 0).unwrap_or(buf.len());
            Some(String::from_utf16_lossy(&buf[..end]))
        } else {
            None
        }
    }
}

fn paper_code(paper: &str) -> Option<i16> {
    match paper.to_ascii_lowercase().as_str() {
        "a4" => Some(DMPAPER_A4 as i16),
        "a3" => Some(DMPAPER_A3 as i16),
        "a5" => Some(DMPAPER_A5 as i16),
        "letter" => Some(DMPAPER_LETTER as i16),
        "legal" => Some(DMPAPER_LEGAL as i16),
        _ => None,
    }
}

/// Builds a driver-validated `DEVMODEW` buffer (struct + `dmDriverExtra`) with
/// orientation, paper, duplex, colour and copies applied. Copies are always 1
/// here because the caller loops copies itself.
unsafe fn build_devmode(printer: &str, opts: &PrintOptions) -> Option<Vec<u8>> {
    let name = HSTRING::from(printer);
    let pname = PCWSTR(name.as_ptr());
    let mut hprinter = HANDLE::default();
    if OpenPrinterW(pname, &mut hprinter, None).is_err() {
        return None;
    }
    let result = (|| -> Option<Vec<u8>> {
        let hwnd = HWND::default();
        let size = DocumentPropertiesW(hwnd, hprinter, pname, None, None, 0);
        if size <= 0 {
            return None;
        }
        let mut buf = vec![0u8; size as usize];
        let out = buf.as_mut_ptr() as *mut DEVMODEW;
        let r = DocumentPropertiesW(hwnd, hprinter, pname, Some(out), None, DM_OUT_BUFFER.0);
        if r < 0 {
            return None;
        }
        {
            let dm = &mut *out;
            let mut fields: DEVMODE_FIELD_FLAGS = dm.dmFields;
            let anon = &mut dm.Anonymous1.Anonymous1;
            anon.dmOrientation = if opts.orientation == "landscape" {
                DMORIENT_LANDSCAPE as i16
            } else {
                DMORIENT_PORTRAIT as i16
            };
            fields |= DM_ORIENTATION;
            if let Some(code) = paper_code(&opts.paper_size) {
                anon.dmPaperSize = code;
                fields |= DM_PAPERSIZE;
            }
            anon.dmCopies = 1;
            fields |= DM_COPIES;
            dm.dmDuplex = match opts.duplex.as_str() {
                "long_edge" => DMDUP_VERTICAL,
                "short_edge" => DMDUP_HORIZONTAL,
                _ => DMDUP_SIMPLEX,
            };
            fields |= DM_DUPLEX;
            dm.dmColor = if opts.color_mode == "grayscale" {
                DMCOLOR_MONOCHROME
            } else {
                DMCOLOR_COLOR
            };
            fields |= DM_COLOR;
            dm.dmFields = fields;
        }
        let r = DocumentPropertiesW(
            hwnd,
            hprinter,
            pname,
            Some(out),
            Some(out as *const DEVMODEW),
            (DM_IN_BUFFER | DM_OUT_BUFFER).0,
        );
        if r < 0 {
            return None;
        }
        Some(buf)
    })();
    let _ = ClosePrinter(hprinter);
    result
}

fn find_sumatra_pdf() -> Option<PathBuf> {
    if let Some(p) = which_in_path(&["SumatraPDF.exe", "SumatraPDF"]) {
        return Some(p);
    }
    let mut roots: Vec<PathBuf> = Vec::new();
    if let Some(local) = std::env::var_os("LOCALAPPDATA") {
        let dir = PathBuf::from(local).join("SumatraPDF");
        let direct = dir.join("SumatraPDF.exe");
        if direct.is_file() {
            return Some(direct);
        }
        roots.push(dir);
    }
    for var in ["ProgramFiles", "ProgramFiles(x86)"] {
        if let Some(pf) = std::env::var_os(var) {
            let direct = PathBuf::from(pf).join("SumatraPDF").join("SumatraPDF.exe");
            if direct.is_file() {
                return Some(direct);
            }
        }
    }
    for root in roots {
        if let Some(f) = find_file_recursive(&root, "SumatraPDF.exe", 3) {
            return Some(f);
        }
    }
    None
}

// ---------------------------------------------------------------------------
// PlatformServices implementation
// ---------------------------------------------------------------------------

impl PlatformServices for WindowsPlatform {
    fn app_data_dir(&self) -> PathBuf {
        rasd_core::resolve_app_data_dir()
    }

    fn default_log_dir(&self) -> PathBuf {
        rasd_core::default_log_dir()
    }

    fn open_external(&self, target: &str) -> PlatformResult<()> {
        let file = HSTRING::from(target);
        let result = unsafe {
            ShellExecuteW(
                None,
                w!("open"),
                PCWSTR(file.as_ptr()),
                None,
                None,
                SW_SHOWNORMAL,
            )
        };
        if result.0 as isize > 32 {
            Ok(())
        } else {
            Err(PlatformError::Other(format!(
                "ShellExecuteW failed with code {}",
                result.0 as isize
            )))
        }
    }

    fn reveal_in_file_manager(&self, path: &Path) -> PlatformResult<()> {
        let normalized = normalize_win_explorer_path(path);
        if normalized.is_empty() {
            return Err(PlatformError::Other("path must not be empty".into()));
        }
        // Drive roots (e.g. `F:\`) have no parent folder to select inside; open them directly.
        if is_drive_root(&normalized) {
            let wide = HSTRING::from(&normalized);
            let res = unsafe {
                ShellExecuteW(
                    None,
                    w!("explore"),
                    PCWSTR(wide.as_ptr()),
                    None,
                    None,
                    SW_SHOWNORMAL,
                )
            };
            if res.0 as isize > 32 {
                return Ok(());
            }
            Command::new("explorer.exe")
                .raw_arg(format!("\"{}\"", normalized.replace('"', "")))
                .spawn()?;
            return Ok(());
        }

        // Primary: Win32 `SHOpenFolderAndSelectItems` — immune to spaces, commas, Arabic/Unicode,
        // `™`, and `explorer.exe` command-line quoting quirks (which fall back to Documents).
        if reveal_via_shell_select(&normalized).is_ok() {
            return Ok(());
        }

        // Fallback: `explorer.exe /select,"<normalized>"` using `raw_arg` so quotes sit AFTER
        // `/select,` (standard `.arg("/select,...")` wraps the whole token in quotes and fails).
        let raw = build_explorer_select_raw_arg(&normalized);
        Command::new("explorer.exe").raw_arg(raw).spawn()?;
        Ok(())
    }

    fn read_keyboard_indicators(&self) -> (String, bool) {
        unsafe {
            let hwnd = GetForegroundWindow();
            let tid = if !hwnd.0.is_null() {
                GetWindowThreadProcessId(hwnd, None)
            } else {
                0
            };
            let hkl = GetKeyboardLayout(tid);
            let lang_id = (hkl.0 as usize as u32) & 0x03FF;
            let lang = match lang_id {
                0x01 => "AR".to_string(),
                0x09 => "EN".to_string(),
                other => format!("0x{:02X}", other),
            };
            let caps = (GetKeyState(VK_CAPITAL.0 as i32) & 1) != 0;
            (lang, caps)
        }
    }

    fn system_snapshot(&self) -> SystemSnapshot {
        let mut snap = SystemSnapshot {
            os: std::env::consts::OS.to_string(),
            arch: std::env::consts::ARCH.to_string(),
            cpu_cores: std::thread::available_parallelism()
                .map(|n| n.get() as u32)
                .unwrap_or(1),
            captured_at: chrono::Local::now().format("%Y-%m-%d %H:%M:%S").to_string(),
            ..Default::default()
        };
        unsafe {
            let mut mem = MEMORYSTATUSEX {
                dwLength: std::mem::size_of::<MEMORYSTATUSEX>() as u32,
                ..Default::default()
            };
            if GlobalMemoryStatusEx(&mut mem).is_ok() {
                snap.total_memory_bytes = mem.ullTotalPhys;
                snap.available_memory_bytes = mem.ullAvailPhys;
                snap.memory_percent = mem.dwMemoryLoad as f32;
            }
            let mut power = SYSTEM_POWER_STATUS::default();
            if GetSystemPowerStatus(&mut power).is_ok() {
                let ac_online = power.ACLineStatus == 1;
                snap.on_battery = power.ACLineStatus == 0 && !ac_online;
                if power.BatteryLifePercent != 255 {
                    snap.battery_percent = Some(power.BatteryLifePercent as f32);
                }
                snap.battery_saver = power.SystemStatusFlag == 1;
            }
            let mut idle_ft = windows::Win32::Foundation::FILETIME::default();
            let mut kernel_ft = windows::Win32::Foundation::FILETIME::default();
            let mut user_ft = windows::Win32::Foundation::FILETIME::default();
            if GetSystemTimes(Some(&mut idle_ft), Some(&mut kernel_ft), Some(&mut user_ft)).is_ok() {
                let cur = (
                    filetime_to_u64(idle_ft),
                    filetime_to_u64(kernel_ft),
                    filetime_to_u64(user_ft),
                );
                if let Ok(mut guard) = self.cpu_sample.lock() {
                    if let Some(prev) = *guard {
                        let d_idle = cur.0.saturating_sub(prev.0);
                        let d_kernel = cur.1.saturating_sub(prev.1);
                        let d_user = cur.2.saturating_sub(prev.2);
                        // Kernel time includes idle time on Windows.
                        let total = d_kernel.saturating_add(d_user);
                        if total > 0 {
                            let busy = total.saturating_sub(d_idle);
                            snap.cpu_percent = Some(((busy as f64 / total as f64) * 100.0) as f32);
                        } else {
                            snap.cpu_percent = Some(0.0);
                        }
                    }
                    *guard = Some(cur);
                }
            }
            let mut lii = LASTINPUTINFO {
                cbSize: std::mem::size_of::<LASTINPUTINFO>() as u32,
                dwTime: 0,
            };
            if GetLastInputInfo(&mut lii).as_bool() {
                let now = GetTickCount64() & 0xFFFF_FFFF;
                let idle_ms = now.wrapping_sub(lii.dwTime as u64) & 0xFFFF_FFFF;
                snap.idle_seconds = Some(idle_ms / 1000);
            }
        }
        snap
    }

    fn extract_app_icon_png(&self, exe_path: &Path, size: u32) -> PlatformResult<Vec<u8>> {
        let size = size.clamp(16, 512);
        let wide = HSTRING::from(exe_path.as_os_str());
        unsafe {
            let mut info = SHFILEINFOW::default();
            let res = SHGetFileInfoW(
                PCWSTR(wide.as_ptr()),
                FILE_FLAGS_AND_ATTRIBUTES(0),
                Some(&mut info as *mut SHFILEINFOW),
                std::mem::size_of::<SHFILEINFOW>() as u32,
                SHGFI_ICON | SHGFI_LARGEICON,
            );
            if res == 0 || info.hIcon.0.is_null() {
                return Err(PlatformError::Other(format!(
                    "no icon found for {}",
                    exe_path.display()
                )));
            }
            let hicon = info.hIcon;
            let mut icon_info = ICONINFO::default();
            let has_info = GetIconInfo(hicon, &mut icon_info).is_ok();
            let rgba = hicon_to_rgba(hicon, size);
            let _ = DestroyIcon(hicon);
            if has_info {
                if !icon_info.hbmColor.0.is_null() {
                    let _ = DeleteObject(HGDIOBJ(icon_info.hbmColor.0));
                }
                if !icon_info.hbmMask.0.is_null() {
                    let _ = DeleteObject(HGDIOBJ(icon_info.hbmMask.0));
                }
            }
            let rgba = rgba?;
            encode_sized_rgba(&rgba, size, size, size)
        }
    }

    fn shell_thumbnail_png(&self, path: &Path, size: u32) -> PlatformResult<Vec<u8>> {
        let size = size.clamp(32, 2048);
        let wide = HSTRING::from(path.as_os_str());
        unsafe {
            let com_ok = CoInitializeEx(None, COINIT_APARTMENTTHREADED).is_ok();
            let result = (|| -> PlatformResult<Vec<u8>> {
                let factory: IShellItemImageFactory =
                    SHCreateItemFromParsingName(PCWSTR(wide.as_ptr()), None)
                        .map_err(|e| win_err("SHCreateItemFromParsingName", e))?;
                let hbitmap = factory
                    .GetImage(
                        SIZE {
                            cx: size as i32,
                            cy: size as i32,
                        },
                        SIIGBF_THUMBNAILONLY | SIIGBF_BIGGERSIZEOK,
                    )
                    .map_err(|e| win_err("IShellItemImageFactory::GetImage", e))?;
                let decoded = hbitmap_to_rgba(hbitmap);
                let _ = DeleteObject(HGDIOBJ(hbitmap.0));
                let (w, h, rgba) = decoded?;
                encode_sized_rgba(&rgba, w, h, size)
            })();
            if com_ok {
                CoUninitialize();
            }
            result
        }
    }

    fn list_printers(&self) -> PlatformResult<Vec<PrinterInfo>> {
        let mut printers: Vec<PrinterInfo> = Vec::new();
        let mut default_name = String::new();
        unsafe {
            // Default printer (two-call pattern).
            let mut needed: u32 = 0;
            let _ = GetDefaultPrinterW(PWSTR::null(), &mut needed);
            if needed > 0 {
                let mut buf = vec![0u16; needed as usize];
                let mut len = needed;
                if GetDefaultPrinterW(PWSTR(buf.as_mut_ptr()), &mut len).as_bool() {
                    let end = buf.iter().position(|&c| c == 0).unwrap_or(buf.len());
                    default_name = String::from_utf16_lossy(&buf[..end]);
                }
            }

            // Enumerate local + connection printers (level 4 = PRINTER_INFO_4W, like Python).
            let flags = PRINTER_ENUM_LOCAL | PRINTER_ENUM_CONNECTIONS;
            let mut needed: u32 = 0;
            let mut returned: u32 = 0;
            let _ = EnumPrintersW(
                flags,
                PCWSTR::null(),
                4,
                None,
                &mut needed,
                &mut returned,
            );
            if needed > 0 {
                // `Vec<usize>` keeps the buffer pointer-aligned for PRINTER_INFO_4W.
                let words = ((needed as usize) + std::mem::size_of::<usize>() - 1)
                    / std::mem::size_of::<usize>();
                let mut raw = vec![0usize; words];
                let mut needed2 = needed;
                let buf: &mut [u8] =
                    std::slice::from_raw_parts_mut(raw.as_mut_ptr() as *mut u8, raw.len() * std::mem::size_of::<usize>());
                if EnumPrintersW(
                    flags,
                    PCWSTR::null(),
                    4,
                    Some(buf),
                    &mut needed2,
                    &mut returned,
                )
                .is_ok()
                {
                    let arr = raw.as_ptr() as *const PRINTER_INFO_4W;
                    let slice = std::slice::from_raw_parts(arr, returned as usize);
                    for item in slice {
                        let name = if item.pPrinterName.is_null() {
                            String::new()
                        } else {
                            item.pPrinterName.to_string().unwrap_or_default()
                        };
                        let name = name.trim().to_string();
                        if !name.is_empty() && !printers.iter().any(|p| p.name == name) {
                            let is_default = name.eq_ignore_ascii_case(&default_name);
                            printers.push(PrinterInfo {
                                name,
                                is_default,
                                status: if is_default { "ready (default)" } else { "ready" }.to_string(),
                            });
                        }
                    }
                }
            }
        }
        // Default printer first (mirrors Python list_printers ordering).
        printers.sort_by_key(|p| !p.is_default);
        if !default_name.is_empty() && !printers.iter().any(|p| p.is_default) {
            printers.insert(
                0,
                PrinterInfo {
                    name: default_name,
                    is_default: true,
                    status: "ready (default)".to_string(),
                },
            );
        }
        Ok(printers)
    }

    fn open_printer_properties(&self, printer: &str) -> PlatformResult<()> {
        if printer.trim().is_empty() {
            return Err(PlatformError::Other("printer name is empty".into()));
        }
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        Command::new("rundll32.exe")
            .args(["printui.dll,PrintUIEntry", "/e", "/n", printer])
            .creation_flags(CREATE_NO_WINDOW)
            .spawn()?;
        Ok(())
    }

    fn pick_file(
        &self,
        title: &str,
        filter_name: &str,
        filter_ext: &str,
    ) -> PlatformResult<Option<String>> {
        use windows::Win32::UI::Controls::Dialogs::{
            GetOpenFileNameW, OPENFILENAMEW, OFN_EXPLORER, OFN_FILEMUSTEXIST, OFN_HIDEREADONLY,
            OFN_NOCHANGEDIR, OFN_PATHMUSTEXIST,
        };
        let (pattern, def_ext) = build_win32_file_filter_pattern(filter_ext);
        let title_w = HSTRING::from(title);
        let filter_name_w = HSTRING::from(if filter_name.trim().is_empty() {
            "Files"
        } else {
            filter_name
        });
        let pattern_w = HSTRING::from(&pattern);
        let all_files_label = HSTRING::from("All Files (*.*)");
        let all_files_pattern = HSTRING::from("*.*");
        let mut filter: Vec<u16> = Vec::new();
        filter.extend_from_slice(filter_name_w.as_wide());
        filter.push(0);
        filter.extend_from_slice(pattern_w.as_wide());
        filter.push(0);
        if pattern != "*.*" {
            filter.extend_from_slice(all_files_label.as_wide());
            filter.push(0);
            filter.extend_from_slice(all_files_pattern.as_wide());
            filter.push(0);
        }
        filter.push(0);
        let ext_w = def_ext.as_deref().map(HSTRING::from);
        let mut buf = vec![0u16; 4096];
        let mut ofn = OPENFILENAMEW {
            lStructSize: std::mem::size_of::<OPENFILENAMEW>() as u32,
            lpstrFilter: PCWSTR(filter.as_ptr()),
            lpstrFile: PWSTR(buf.as_mut_ptr()),
            nMaxFile: buf.len() as u32,
            lpstrTitle: PCWSTR(title_w.as_ptr()),
            lpstrDefExt: match ext_w.as_ref() {
                Some(w) => PCWSTR(w.as_ptr()),
                None => PCWSTR::null(),
            },
            Flags: OFN_EXPLORER
                | OFN_FILEMUSTEXIST
                | OFN_PATHMUSTEXIST
                | OFN_NOCHANGEDIR
                | OFN_HIDEREADONLY,
            ..Default::default()
        };
        let picked = unsafe { GetOpenFileNameW(&mut ofn).as_bool() };
        if picked {
            let end = buf.iter().position(|&c| c == 0).unwrap_or(buf.len());
            Ok(Some(String::from_utf16_lossy(&buf[..end])))
        } else {
            Ok(None)
        }
    }

    fn print_images_native(
        &self,
        printer: Option<&str>,
        images: &[PathBuf],
        opts: &PrintOptions,
    ) -> PlatformResult<()> {
        use rasd_core::print_core::{self, PrintFileInfo};
        if images.is_empty() {
            return Err(PlatformError::Other("no images to print".into()));
        }
        print_core::validate_options(opts).map_err(|e| PlatformError::Other(e.to_string()))?;
        let files: Vec<PrintFileInfo> = images
            .iter()
            .enumerate()
            .map(|(i, p)| PrintFileInfo {
                name: p
                    .file_name()
                    .map(|n| n.to_string_lossy().to_string())
                    .unwrap_or_else(|| format!("page-{}.png", i + 1)),
                kind: "image".into(),
                pages: Some(1),
            })
            .collect();
        let plan =
            print_core::plan_print_job(&files, opts).map_err(|e| PlatformError::Other(e.to_string()))?;
        let margins = print_core::margins_mm(opts).map_err(|e| PlatformError::Other(e.to_string()))?;

        // Decode every image once before touching the print spooler.
        struct Decoded {
            w: i32,
            h: i32,
            bgra: Vec<u8>,
            gray: Option<Vec<u8>>,
        }
        let grayscale = opts.color_mode == "grayscale";
        let mut decoded: Vec<Decoded> = Vec::with_capacity(images.len());
        for path in images {
            let img = image::open(path)
                .map_err(|e| PlatformError::Other(format!("cannot decode {}: {e}", path.display())))?
                .to_rgba8();
            let (w, h) = (img.width() as i32, img.height() as i32);
            // Convert RGBA -> BGRA for 32bpp BI_RGB DIB.
            let mut bgra = img.into_raw();
            for px in bgra.as_chunks_mut::<4>().0 {
                px.swap(0, 2);
            }
            let gray = if grayscale {
                let mut g = Vec::with_capacity(bgra.len());
                for px in bgra.as_chunks::<4>().0 {
                    let l = ((px[2] as u32 * 299 + px[1] as u32 * 587 + px[0] as u32 * 114) / 1000)
                        as u8;
                    g.extend_from_slice(&[l, l, l, 255]);
                }
                Some(g)
            } else {
                None
            };
            decoded.push(Decoded { w, h, bgra, gray });
        }

        let printer_clean = printer
            .map(str::trim)
            .filter(|p| !p.is_empty())
            .map(str::to_string);
        let resolved = printer_clean.clone().or_else(default_printer_name);
        let device = HSTRING::from(resolved.as_deref().unwrap_or(""));
        let devmode = resolved
            .as_deref()
            .and_then(|name| unsafe { build_devmode(name, opts) });

        unsafe {
            let hdc = CreateDCW(
                w!("WINSPOOL"),
                if resolved.is_some() {
                    PCWSTR(device.as_ptr())
                } else {
                    PCWSTR::null()
                },
                PCWSTR::null(),
                devmode.as_ref().map(|b| b.as_ptr() as *const DEVMODEW),
            );
            if hdc.0.is_null() {
                return Err(PlatformError::Other(format!(
                    "CreateDCW failed for printer '{}'",
                    printer.unwrap_or("(default)")
                )));
            }
            let page_w = GetDeviceCaps(hdc, HORZRES);
            let page_h = GetDeviceCaps(hdc, VERTRES);
            let dpi_x = GetDeviceCaps(hdc, LOGPIXELSX).max(96);
            let dpi_y = GetDeviceCaps(hdc, LOGPIXELSY).max(96);
            let _ = SetStretchBltMode(hdc, HALFTONE);

            // Printable area inset by the resolved margins (mm -> device pixels).
            let mm_px = |mm: f32, dpi: i32| -> i32 { (mm * dpi as f32 / 25.4).round() as i32 };
            let inset_l = mm_px(margins.left, dpi_x).max(0);
            let inset_r = mm_px(margins.right, dpi_x).max(0);
            let inset_t = mm_px(margins.top, dpi_y).max(0);
            let inset_b = mm_px(margins.bottom, dpi_y).max(0);
            let area_x = inset_l.min((page_w - 1).max(0));
            let area_y = inset_t.min((page_h - 1).max(0));
            let area_w = (page_w - inset_l - inset_r).max(1);
            let area_h = (page_h - inset_t - inset_b).max(1);

            let cols = plan.nup_cols.max(1) as i32;
            let rows = plan.nup_rows.max(1) as i32;
            let gap = ((dpi_x.min(dpi_y) as f32 * 0.04).round() as i32).max(4);
            let cell_w = ((area_w - gap * (cols - 1)) / cols).max(1);
            let cell_h = ((area_h - gap * (rows - 1)) / rows).max(1);

            let doc = DOCINFOW {
                cbSize: std::mem::size_of::<DOCINFOW>() as i32,
                lpszDocName: w!("RASD Print"),
                lpszOutput: PCWSTR::null(),
                lpszDatatype: PCWSTR::null(),
                fwType: 0,
            };
            if StartDocW(hdc, &doc) <= 0 {
                let _ = DeleteDC(hdc);
                return Err(PlatformError::Other("StartDocW failed".into()));
            }
            let mut failed: Option<String> = None;
            let per_side = (cols * rows) as usize;
            'copies: for _ in 0..plan.copies.max(1) {
                let mut idx = 0usize;
                while idx < plan.placements.len() {
                    let end = (idx + per_side).min(plan.placements.len());
                    if StartPage(hdc) <= 0 {
                        failed = Some("StartPage failed".into());
                        break 'copies;
                    }
                    for pl in &plan.placements[idx..end] {
                        let Some(page) = pl.page else { continue };
                        let Some(img) = decoded.get((page - 1) as usize) else {
                            continue;
                        };
                        if img.w <= 0 || img.h <= 0 {
                            continue;
                        }
                        let cell_x = area_x + pl.col as i32 * (cell_w + gap);
                        let cell_y = area_y + pl.row as i32 * (cell_h + gap);
                        let iw = img.w as f32;
                        let ih = img.h as f32;
                        let (dw_f, dh_f) = match opts.fit_mode.as_str() {
                            "fit" => {
                                let s = (cell_w as f32 / iw).min(cell_h as f32 / ih);
                                (iw * s, ih * s)
                            }
                            "fill" => {
                                let s = (cell_w as f32 / iw).max(cell_h as f32 / ih);
                                (iw * s, ih * s)
                            }
                            "actual" => (iw * dpi_x as f32 / 96.0, ih * dpi_y as f32 / 96.0),
                            _ => {
                                let sf = opts.custom_scale.clamp(10, 400) as f32 / 100.0;
                                (
                                    iw * dpi_x as f32 / 96.0 * sf,
                                    ih * dpi_y as f32 / 96.0 * sf,
                                )
                            }
                        };
                        let draw_w = (dw_f.round() as i32).max(1);
                        let draw_h = (dh_f.round() as i32).max(1);
                        let (x, y) = match opts.fit_mode.as_str() {
                            "fit" | "fill" => (
                                cell_x + (cell_w - draw_w) / 2,
                                cell_y + (cell_h - draw_h) / 2,
                            ),
                            _ => (
                                cell_x
                                    + if opts.center_h {
                                        (cell_w - draw_w) / 2
                                    } else {
                                        0
                                    },
                                cell_y
                                    + if opts.center_v {
                                        (cell_h - draw_h) / 2
                                    } else {
                                        0
                                    },
                            ),
                        };
                        // Clip fill/actual/custom draws to their cell so pages never bleed
                        // into neighbouring N-up slots.
                        let clip = matches!(
                            opts.fit_mode.as_str(),
                            "fill" | "actual" | "custom_scale"
                        );
                        let saved = if clip {
                            let s = SaveDC(hdc);
                            let _ = IntersectClipRect(
                                hdc,
                                cell_x,
                                cell_y,
                                cell_x + cell_w,
                                cell_y + cell_h,
                            );
                            s
                        } else {
                            0
                        };
                        let bmi = make_bitmap_info(img.w, -img.h);
                        let bits = img.gray.as_ref().unwrap_or(&img.bgra);
                        let scanned = StretchDIBits(
                            hdc,
                            x,
                            y,
                            draw_w,
                            draw_h,
                            0,
                            0,
                            img.w,
                            img.h,
                            Some(bits.as_ptr() as *const c_void),
                            &bmi,
                            DIB_RGB_COLORS,
                            SRCCOPY,
                        );
                        if clip && saved != 0 {
                            let _ = RestoreDC(hdc, saved);
                        }
                        if scanned == 0 || scanned == -1 {
                            failed = Some("StretchDIBits failed".into());
                        }
                    }
                    let _ = EndPage(hdc);
                    if failed.is_some() {
                        break 'copies;
                    }
                    idx = end;
                }
            }
            let _ = EndDoc(hdc);
            let _ = DeleteDC(hdc);
            if let Some(err) = failed {
                return Err(PlatformError::Other(err));
            }
        }
        Ok(())
    }

    fn print_pdf_native(
        &self,
        printer: Option<&str>,
        pdf: &Path,
        opts: &PrintOptions,
    ) -> PlatformResult<()> {
        use rasd_core::print_core;
        if !pdf.is_file() {
            return Err(PlatformError::Other(format!(
                "file to print not found: {}",
                pdf.display()
            )));
        }
        print_core::validate_options(opts).map_err(|e| PlatformError::Other(e.to_string()))?;
        let printer_clean = printer
            .map(str::trim)
            .filter(|p| !p.is_empty())
            .map(str::to_string);

        // 1) SumatraPDF honours printer + print settings (duplex, paper, orientation,
        //    colour, copies, fit, subset and custom page ranges).
        if let Some(exe) = find_sumatra_pdf() {
            let target = printer_clean
                .clone()
                .or_else(default_printer_name)
                .unwrap_or_else(|| "default".into());
            let mut parts: Vec<String> = Vec::new();
            parts.push(format!("{}x", opts.copies.clamp(1, 99)));
            parts.push(
                if opts.orientation == "landscape" {
                    "landscape"
                } else {
                    "portrait"
                }
                .into(),
            );
            parts.push(
                match opts.duplex.as_str() {
                    "long_edge" => "duplexlong",
                    "short_edge" => "duplexshort",
                    _ => "simplex",
                }
                .into(),
            );
            match opts.paper_size.to_ascii_lowercase().as_str() {
                "a4" => parts.push("paper=A4".into()),
                "a3" => parts.push("paper=A3".into()),
                "a5" => parts.push("paper=A5".into()),
                "letter" => parts.push("paper=letter".into()),
                "legal" => parts.push("paper=legal".into()),
                _ => {}
            }
            if opts.color_mode == "grayscale" {
                parts.push("monochrome".into());
            }
            parts.push(
                match opts.fit_mode.as_str() {
                    "fit" | "fill" => "fit",
                    _ => "noscale",
                }
                .into(),
            );
            let custom = print_core::normalize_digits(&opts.page_range_custom)
                .replace(['،', '؛'], ",");
            if opts.page_range_mode == "custom" && !custom.trim().is_empty() {
                parts.push(custom.trim().to_string());
            } else if opts.subset == "odd" {
                parts.push("odd".into());
            } else if opts.subset == "even" {
                parts.push("even".into());
            }
            let settings = parts.join(", ");
            use std::os::windows::process::CommandExt;
            const CREATE_NO_WINDOW: u32 = 0x0800_0000;
            let mut cmd = Command::new(&exe);
            if target != "default" {
                cmd.arg("-print-to").arg(&target);
            } else {
                cmd.arg("-print-to-default");
            }
            cmd.arg("-print-settings").arg(&settings).arg("-silent").arg(pdf);
            cmd.creation_flags(CREATE_NO_WINDOW);
            match cmd.output() {
                Ok(out) if out.status.success() => return Ok(()),
                Ok(_) | Err(_) => { /* fall through to shell verb */ }
            }
        }

        // 2) Shell fallback via the registered PDF handler's printto / print verb.
        let lossy = pdf.to_string_lossy();
        let file = HSTRING::from(lossy.as_ref());
        let verb = if printer_clean.is_some() {
            w!("printto")
        } else {
            w!("print")
        };
        let params = printer_clean
            .as_ref()
            .map(|p| HSTRING::from(format!("\"{p}\"")));
        let result = unsafe {
            ShellExecuteW(
                None,
                verb,
                PCWSTR(file.as_ptr()),
                params
                    .as_ref()
                    .map(|p| PCWSTR(p.as_ptr()))
                    .unwrap_or(PCWSTR::null()),
                None,
                SW_HIDE,
            )
        };
        if result.0 as isize > 32 {
            Ok(())
        } else {
            Err(PlatformError::Other(format!(
                "Native PDF print failed (ShellExecuteW code {}). Install SumatraPDF for full print options or bundle pdfium.",
                result.0 as isize
            )))
        }
    }

    fn print_file(&self, path: &Path) -> PlatformResult<()> {
        if !path.is_file() {
            return Err(PlatformError::Other(format!(
                "file to print not found: {}",
                path.display()
            )));
        }
        let lossy = path.to_string_lossy();
        let file = HSTRING::from(lossy.as_ref());
        let result = unsafe {
            ShellExecuteW(
                None,
                w!("print"),
                PCWSTR(file.as_ptr()),
                None,
                None,
                SW_HIDE,
            )
        };
        if result.0 as isize > 32 {
            Ok(())
        } else {
            Err(PlatformError::Other(format!(
                "ShellExecuteW print failed with code {}",
                result.0 as isize
            )))
        }
    }

    fn export_office_to_pdf(&self, input: &Path, output: &Path) -> PlatformResult<()> {
        if !input.is_file() {
            return Err(PlatformError::Other(format!(
                "input file not found: {}",
                input.display()
            )));
        }
        // Keep the script strictly pure-ASCII and pass user paths via native
        // UTF-16 environment variables (`CreateProcessW`) so PowerShell 5.1
        // never mangles Arabic, Unicode symbols (e.g. `™`), quotes, or `$`.
        let script = r#"$ErrorActionPreference = 'Stop'
$src = $env:RASD_OFFICE_SRC
$dst = $env:RASD_OFFICE_DST
if ([string]::IsNullOrWhiteSpace($src) -or [string]::IsNullOrWhiteSpace($dst)) {
  throw 'Missing RASD_OFFICE_SRC or RASD_OFFICE_DST environment variable'
}
$ext = [System.IO.Path]::GetExtension($src).ToLowerInvariant()
if (-not (Test-Path -LiteralPath $src)) { throw "Input missing: $src" }
$dstDir = [System.IO.Path]::GetDirectoryName($dst)
if ($dstDir -and -not (Test-Path -LiteralPath $dstDir)) {
  New-Item -ItemType Directory -Path $dstDir -Force | Out-Null
}
function Release-Com([object]$obj) {
  if ($null -ne $obj) {
    try { [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($obj) } catch {}
  }
}
switch ($ext) {
  { $_ -in '.doc','.docx','.rtf','.odt','.txt' } {
    $app = $null; $doc = $null
    try {
      $app = New-Object -ComObject Word.Application
      $app.Visible = $false
      $app.DisplayAlerts = 0
      $doc = $app.Documents.Open($src, $false, $true)
      $doc.ExportAsFixedFormat($dst, 17)
    } finally {
      if ($null -ne $doc) { try { $doc.Close($false) } catch {}; Release-Com $doc }
      if ($null -ne $app) { try { $app.Quit() } catch {}; Release-Com $app }
    }
  }
  { $_ -in '.xls','.xlsx','.xlsm','.xlsb','.csv' } {
    $app = $null; $wb = $null
    try {
      $app = New-Object -ComObject Excel.Application
      $app.Visible = $false
      $app.DisplayAlerts = $false
      $wb = $app.Workbooks.Open($src, 0, $true)
      $wb.ExportAsFixedFormat(0, $dst)
    } finally {
      if ($null -ne $wb) { try { $wb.Close($false) } catch {}; Release-Com $wb }
      if ($null -ne $app) { try { $app.Quit() } catch {}; Release-Com $app }
    }
  }
  { $_ -in '.ppt','.pptx','.pps','.ppsx' } {
    $app = $null; $pres = $null
    try {
      $app = New-Object -ComObject PowerPoint.Application
      $pres = $app.Presentations.Open($src, $true, $false, $false)
      $pres.SaveAs($dst, 32)
    } finally {
      if ($null -ne $pres) { try { $pres.Close() } catch {}; Release-Com $pres }
      if ($null -ne $app) { try { $app.Quit() } catch {}; Release-Com $app }
    }
  }
  default { throw "Unsupported Office document type: $ext" }
}
if (-not (Test-Path -LiteralPath $dst)) { throw "Export did not produce output: $dst" }
"#;
        static SCRIPT_SEQ: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
        let seq = SCRIPT_SEQ.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
        let nanos = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_nanos())
            .unwrap_or(0);
        let script_path = std::env::temp_dir().join(format!(
            "rasd_office_export_{}_{}_{}.ps1",
            std::process::id(),
            nanos,
            seq
        ));
        std::fs::write(&script_path, script.as_bytes())?;
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        let mut cmd = Command::new("powershell.exe");
        cmd.args([
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
        ])
        .arg(&script_path)
        .env("RASD_OFFICE_SRC", input.as_os_str())
        .env("RASD_OFFICE_DST", output.as_os_str())
        .creation_flags(CREATE_NO_WINDOW);
        let result = cmd.output();
        let _ = std::fs::remove_file(&script_path);
        let out = result?;
        if !out.status.success() {
            // Fallback to LibreOffice headless (`soffice.exe`) when Microsoft Office COM is unavailable.
            if export_office_via_libreoffice(input, output).is_ok() {
                return Ok(());
            }
            let stderr = String::from_utf8_lossy(&out.stderr);
            let stdout = String::from_utf8_lossy(&out.stdout);
            return Err(PlatformError::Other(format!(
                "Office PDF export failed: {} {}",
                stderr.trim(),
                stdout.trim()
            )));
        }
        Ok(())
    }

    fn find_dwg_converter(&self) -> Option<PathBuf> {
        // 1) ODA File Converter
        if let Some(p) = which_in_path(&["ODAFileConverter.exe", "ODAFileConverter"]) {
            return Some(p);
        }
        let pf = std::env::var_os("ProgramFiles")
            .map(PathBuf::from)
            .unwrap_or_else(|| PathBuf::from("C:/Program Files"));
        let pf86 = std::env::var_os("ProgramFiles(x86)")
            .map(PathBuf::from)
            .unwrap_or_else(|| PathBuf::from("C:/Program Files (x86)"));
        let app_root = rasd_core::config::app_root_for(&rasd_core::config::PathInputs::from_env());
        for root in [
            pf.join("ODA"),
            pf86.join("ODA"),
            PathBuf::from("D:/ODA"),
            app_root.join("Tools"),
        ] {
            if let Some(f) = find_file_recursive(&root, "ODAFileConverter.exe", 4) {
                return Some(f);
            }
        }

        // 2) AutoCAD Core Console
        if let Some(p) = which_in_path(&["accoreconsole.exe"]) {
            return Some(p);
        }
        let mut acad: Vec<PathBuf> = registry_autocad_consoles();
        for root in [
            pf.join("Autodesk"),
            pf86.join("Autodesk"),
            PathBuf::from("C:/2020"),
            PathBuf::from("D:/Autodesk"),
            PathBuf::from("E:/Autodesk"),
        ] {
            if let Ok(rd) = std::fs::read_dir(&root) {
                for entry in rd.flatten() {
                    let name = entry.file_name().to_string_lossy().to_lowercase();
                    if name.starts_with("autocad") {
                        let cand = entry.path().join("accoreconsole.exe");
                        if cand.is_file() {
                            acad.push(cand);
                        }
                    }
                }
            }
        }
        acad.sort();
        if let Some(p) = acad.pop() {
            return Some(p);
        }

        // 3) LibreDWG dwg2dxf
        if let Some(p) = which_in_path(&["dwg2dxf.exe", "dwg2dxf"]) {
            return Some(p);
        }
        let local = app_root.join("Tools").join("dwg2dxf.exe");
        if local.is_file() {
            return Some(local);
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
            if let Ok(meta) = std::fs::metadata(&dest) {
                if meta.len() > 0 {
                    return Ok(dest);
                }
            }
        }
        let png = self.extract_app_icon_png(source, size)?;
        rasd_core::config::write_bytes_atomic(&dest, &png)?;
        Ok(dest)
    }

    fn cache_favicon(&self, url: &str) -> PlatformResult<Option<PathBuf>> {
        let Some(host) = crate::favicon_host(url) else {
            return Ok(None);
        };
        let dir = self.app_data_dir().join("favicons");
        std::fs::create_dir_all(&dir)?;
        let safe_host: String = host
            .chars()
            .map(|c| {
                if c.is_ascii_alphanumeric() || c == '.' || c == '-' || c == '_' {
                    c
                } else {
                    '_'
                }
            })
            .collect();
        for ext in ["ico", "png", "jpg", "gif", "webp", "svg"] {
            let cand = dir.join(format!("{safe_host}.{ext}"));
            if cand.is_file() {
                return Ok(Some(cand));
            }
        }
        let Some(bytes) = fetch_favicon_bytes(&host) else {
            return Ok(None);
        };
        let Some(ext) = favicon_ext(&bytes) else {
            return Ok(None);
        };
        let dest = dir.join(format!("{safe_host}.{ext}"));
        rasd_core::config::write_bytes_atomic(&dest, &bytes)?;
        Ok(Some(dest))
    }

    fn move_to_trash(&self, path: &Path) -> PlatformResult<()> {
        if !path.exists() {
            return Err(PlatformError::Other(format!(
                "path does not exist: {}",
                path.display()
            )));
        }
        let mut wide: Vec<u16> = path.as_os_str().encode_wide().collect();
        wide.push(0);
        wide.push(0); // SHFileOperationW requires a double-null-terminated list.
        unsafe {
            let flags = (FOF_ALLOWUNDO.0 | FOF_NOCONFIRMATION.0 | FOF_SILENT.0 | FOF_NOERRORUI.0) as u16;
            let mut op = SHFILEOPSTRUCTW {
                hwnd: HWND(std::ptr::null_mut()),
                wFunc: FO_DELETE,
                pFrom: PCWSTR(wide.as_ptr()),
                pTo: PCWSTR(std::ptr::null()),
                fFlags: flags,
                ..Default::default()
            };
            let rc = SHFileOperationW(&mut op);
            if rc != 0 {
                return Err(PlatformError::Other(format!(
                    "SHFileOperationW failed with code {rc}"
                )));
            }
            if op.fAnyOperationsAborted.as_bool() {
                return Err(PlatformError::Other("trash operation was aborted".into()));
            }
        }
        Ok(())
    }

    fn install_win_shortcut_hook(
        &self,
        spec: &ShortcutSpec,
        callback: ShortcutCallback,
    ) -> PlatformResult<HotkeyHandle> {
        let Some(combo) = parse_shortcut(spec) else {
            return Err(PlatformError::Other(format!(
                "unsupported shortcut key: {}",
                spec.key
            )));
        };
        let id = spec.id.clone();
        let (tx, rx) = std::sync::mpsc::channel::<Result<u32, String>>();

        let join = std::thread::Builder::new()
            .name("rasd-win-shortcut-hook".into())
            .spawn(move || unsafe {
                let state = Box::new(HookState {
                    combo,
                    callback,
                    pending_vk: AtomicU32::new(0),
                });
                HOOK_STATE.store(Box::into_raw(state), Ordering::Release);

                let hmod = match GetModuleHandleW(None) {
                    Ok(h) => h,
                    Err(e) => {
                        let raw = HOOK_STATE.swap(std::ptr::null_mut(), Ordering::AcqRel);
                        if !raw.is_null() {
                            drop(Box::from_raw(raw));
                        }
                        let _ = tx.send(Err(format!("GetModuleHandleW: {e}")));
                        return;
                    }
                };
                let hook = match SetWindowsHookExW(
                    WH_KEYBOARD_LL,
                    Some(low_level_keyboard_proc),
                    hmod,
                    0,
                ) {
                    Ok(h) => h,
                    Err(e) => {
                        let raw = HOOK_STATE.swap(std::ptr::null_mut(), Ordering::AcqRel);
                        if !raw.is_null() {
                            drop(Box::from_raw(raw));
                        }
                        let _ = tx.send(Err(format!("SetWindowsHookExW: {e}")));
                        return;
                    }
                };
                let tid = GetCurrentThreadId();
                let _ = tx.send(Ok(tid));

                let mut msg = MSG::default();
                while GetMessageW(&mut msg, HWND(std::ptr::null_mut()), 0, 0).as_bool() {
                    let _ = TranslateMessage(&msg);
                    DispatchMessageW(&msg);
                }

                let _ = UnhookWindowsHookEx(hook);
                let raw = HOOK_STATE.swap(std::ptr::null_mut(), Ordering::AcqRel);
                if !raw.is_null() {
                    drop(Box::from_raw(raw));
                }
            })
            .map_err(|e| PlatformError::Other(format!("failed to spawn hook thread: {e}")))?;

        match rx.recv() {
            Ok(Ok(tid)) => Ok(HotkeyHandle::new(id, move || {
                unsafe {
                    let _ = PostThreadMessageW(tid, WM_QUIT, WPARAM(0), LPARAM(0));
                }
                let _ = join.join();
            })),
            Ok(Err(msg)) => Err(PlatformError::Other(msg)),
            Err(_) => Err(PlatformError::Other("keyboard hook thread exited early".into())),
        }
    }

    fn kill_process_tree(&self, pid: u32) -> PlatformResult<()> {
        if pid == 0 {
            return Ok(());
        }
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        let _ = Command::new("taskkill")
            .args(["/PID", &pid.to_string(), "/T", "/F"])
            .creation_flags(CREATE_NO_WINDOW)
            .stdin(std::process::Stdio::null())
            .stdout(std::process::Stdio::null())
            .stderr(std::process::Stdio::null())
            .status();
        Ok(())
    }

    fn system_font_paths(&self) -> Vec<PathBuf> {
        let windir = std::env::var_os("WINDIR")
            .map(PathBuf::from)
            .unwrap_or_else(|| PathBuf::from("C:/Windows"));
        ["tahoma.ttf", "arial.ttf", "segoeui.ttf", "times.ttf"]
            .iter()
            .map(|name| windir.join("Fonts").join(name))
            .collect()
    }

    fn configure_hidden_command(&self, cmd: &mut Command) {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }

    fn ascii_safe_path(&self, path: &Path) -> PathBuf {
        win_ascii_safe_dir(path)
    }

    fn apply_app_icon_shortcuts(&self, ico_path: &Path) -> PlatformResult<()> {
        win_apply_app_icon_shortcuts(ico_path)
    }
}

fn file_is_writable(path: &Path) -> bool {
    std::fs::OpenOptions::new().write(true).open(path).is_ok()
}

fn dir_is_writable(dir: &Path) -> bool {
    let probe = dir.join(format!(".rasd_icon_probe_{}.tmp", std::process::id()));
    match std::fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&probe)
    {
        Ok(_) => {
            let _ = std::fs::remove_file(&probe);
            true
        }
        Err(_) => false,
    }
}

fn win_apply_app_icon_shortcuts(ico_path: &Path) -> PlatformResult<()> {
    if !ico_path.is_file() {
        return Err(PlatformError::Other(format!(
            "theme icon file not found: {}",
            ico_path.display()
        )));
    }
    let ico_clean = rasd_core::file_ops::strip_verbatim(&ico_path.to_string_lossy());
    let exe_path = std::env::current_exe().unwrap_or_default();
    let exe_clean = rasd_core::file_ops::strip_verbatim(&exe_path.to_string_lossy());
    let exe_name = exe_path
        .file_name()
        .map(|n| n.to_string_lossy().to_ascii_lowercase())
        .unwrap_or_default();
    let is_rasd_exe = exe_name == "rasd.exe";

    // Collect existing Rasd shortcuts on Desktop / OneDrive Desktop / Public Desktop /
    // Start Menu (strictly when writable so we never trigger UAC prompts), plus writable exe_dir shortcut.
    let mut targets: Vec<(PathBuf, bool)> = Vec::new();
    if let Some(profile) = std::env::var_os("USERPROFILE") {
        let p = PathBuf::from(profile);
        targets.push((p.join("Desktop").join("Rasd.lnk"), false));
        targets.push((p.join("Desktop").join("RASD.lnk"), false));
        targets.push((p.join("OneDrive").join("Desktop").join("Rasd.lnk"), false));
        targets.push((p.join("OneDrive").join("Desktop").join("RASD.lnk"), false));
    }
    if let Some(public_dir) = std::env::var_os("PUBLIC") {
        let pub_desk = PathBuf::from(public_dir).join("Desktop");
        for cand in [pub_desk.join("Rasd.lnk"), pub_desk.join("RASD.lnk")] {
            if cand.is_file() && file_is_writable(&cand) {
                targets.push((cand, false));
            }
        }
    }
    if let Some(appdata) = std::env::var_os("APPDATA") {
        let appdata_path = PathBuf::from(appdata);
        let programs = appdata_path
            .join("Microsoft")
            .join("Windows")
            .join("Start Menu")
            .join("Programs");
        targets.push((programs.join("Rasd").join("Rasd.lnk"), false));
        targets.push((programs.join("RASD").join("RASD.lnk"), false));
        targets.push((programs.join("Rasd.lnk"), false));
        targets.push((programs.join("RASD.lnk"), false));
        let pinned_taskbar = appdata_path
            .join("Microsoft")
            .join("Internet Explorer")
            .join("Quick Launch")
            .join("User Pinned")
            .join("TaskBar");
        targets.push((pinned_taskbar.join("Rasd.lnk"), false));
        targets.push((pinned_taskbar.join("RASD.lnk"), false));
    }
    if let Some(progdata) = std::env::var_os("ProgramData") {
        let programs = PathBuf::from(progdata)
            .join("Microsoft")
            .join("Windows")
            .join("Start Menu")
            .join("Programs");
        for cand in [
            programs.join("Rasd").join("Rasd.lnk"),
            programs.join("RASD").join("RASD.lnk"),
            programs.join("Rasd.lnk"),
            programs.join("RASD.lnk"),
        ] {
            if cand.is_file() && file_is_writable(&cand) {
                targets.push((cand, false));
            }
        }
    }
    if is_rasd_exe {
        if let Some(exe_dir) = exe_path.parent() {
            if dir_is_writable(exe_dir) {
                targets.push((exe_dir.join("Rasd.lnk"), true));
            }
        }
    }

    let mut active_targets: Vec<String> = Vec::new();
    for (lnk, create_if_missing) in targets {
        if lnk.is_file() || create_if_missing {
            let s = rasd_core::file_ops::strip_verbatim(&lnk.to_string_lossy());
            if !active_targets.iter().any(|x| x.eq_ignore_ascii_case(&s)) {
                active_targets.push(s);
            }
        }
    }

    let script = r#"$ErrorActionPreference = 'SilentlyContinue'
$wsh = New-Object -ComObject WScript.Shell
$ico = "$env:RASD_ICON_ICO,0"
$exe = $env:RASD_ICON_EXE
$exeDir = if ($exe) { Split-Path -Parent $exe } else { '' }
$list = New-Object System.Collections.Generic.List[string]
foreach ($item in (($env:RASD_ICON_TARGETS -split "`n") | Where-Object { $_.Trim().Length -gt 0 })) {
    $list.Add($item.Trim())
}
# Catch redirected Desktop folders (e.g. OneDrive Known Folder Move).
$shellDesk = [Environment]::GetFolderPath('Desktop')
if ($shellDesk) {
    foreach ($n in @('Rasd.lnk', 'RASD.lnk')) {
        $cand = Join-Path $shellDesk $n
        if ((Test-Path -LiteralPath $cand) -and -not ($list | Where-Object { $_ -ieq $cand })) {
            $list.Add($cand)
        }
    }
}
foreach ($lnkPath in $list) {
    $sc = $wsh.CreateShortcut($lnkPath)
    if (-not $sc.TargetPath -and $exe) {
        $sc.TargetPath = $exe
        if ($exeDir) { $sc.WorkingDirectory = $exeDir }
    }
    $sc.IconLocation = $ico
    $sc.Save()
}
"#;
    use std::os::windows::process::CommandExt;
    const CREATE_NO_WINDOW: u32 = 0x0800_0000;
    let _ = Command::new("powershell.exe")
        .args([
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            script,
        ])
        .env("RASD_ICON_ICO", &ico_clean)
        .env("RASD_ICON_EXE", if is_rasd_exe { &exe_clean } else { "" })
        .env("RASD_ICON_TARGETS", active_targets.join("\n"))
        .creation_flags(CREATE_NO_WINDOW)
        .stdin(std::process::Stdio::null())
        .stdout(std::process::Stdio::null())
        .stderr(std::process::Stdio::null())
        .status();

    unsafe {
        for lnk in &active_targets {
            let wide: Vec<u16> = std::ffi::OsStr::new(lnk)
                .encode_wide()
                .chain(std::iter::once(0))
                .collect();
            SHChangeNotify(
                SHCNE_UPDATEITEM,
                SHCNF_PATHW | SHCNF_FLUSH,
                Some(wide.as_ptr() as *const c_void),
                None,
            );
        }
        SHChangeNotify(SHCNE_ASSOCCHANGED, SHCNF_IDLIST | SHCNF_FLUSH, None, None);
    }
    Ok(())
}

fn win_short_path(path: &Path) -> Option<PathBuf> {
    let wide: Vec<u16> = path
        .as_os_str()
        .encode_wide()
        .chain(std::iter::once(0))
        .collect();
    unsafe {
        let needed = GetShortPathNameW(PCWSTR(wide.as_ptr()), None);
        if needed == 0 {
            return None;
        }
        let mut buf = vec![0u16; needed as usize + 1];
        let written = GetShortPathNameW(PCWSTR(wide.as_ptr()), Some(&mut buf));
        if written == 0 || written as usize >= buf.len() {
            return None;
        }
        let s = String::from_utf16_lossy(&buf[..written as usize]);
        if s.is_empty() {
            None
        } else {
            Some(PathBuf::from(s))
        }
    }
}

fn is_ascii_space_free(path: &Path) -> bool {
    let s = path.to_string_lossy();
    !s.is_empty() && s.is_ascii() && !s.contains(' ')
}

fn win_ascii_safe_dir(path: &Path) -> PathBuf {
    let stripped = PathBuf::from(rasd_core::file_ops::strip_verbatim(
        &path.to_string_lossy(),
    ));
    if is_ascii_space_free(&stripped) {
        return stripped;
    }
    let _ = std::fs::create_dir_all(&stripped);
    if let Some(short) = win_short_path(&stripped) {
        if is_ascii_space_free(&short) {
            return short;
        }
    }
    // Fallback when NTFS 8.3 short names are disabled on the volume:
    // stage inside a pure-ASCII, space-free temp folder outside user `Log/`.
    let leaf: String = stripped
        .file_name()
        .map(|n| {
            n.to_string_lossy()
                .chars()
                .map(|c| {
                    if c.is_ascii_alphanumeric() || c == '-' || c == '_' {
                        c
                    } else {
                        '_'
                    }
                })
                .take(48)
                .collect()
        })
        .filter(|s: &String| !s.is_empty())
        .unwrap_or_else(|| format!("job-{}", std::process::id()));

    let mut bases: Vec<PathBuf> = Vec::new();
    if let Some(pd) = std::env::var_os("ProgramData") {
        bases.push(PathBuf::from(pd).join("Rasd").join("cad_tmp"));
    }
    let sys_drive = std::env::var("SystemDrive").unwrap_or_else(|_| "C:".to_string());
    bases.push(PathBuf::from(format!("{sys_drive}\\RasdCadTmp")));

    for base in bases {
        if !is_ascii_space_free(&base) {
            continue;
        }
        let cand = base.join(&leaf);
        if std::fs::create_dir_all(&cand).is_ok() {
            return cand;
        }
    }
    stripped
}

fn find_libreoffice() -> Option<PathBuf> {
    if let Some(p) = which_in_path(&["soffice.exe", "soffice.com", "soffice"]) {
        return Some(p);
    }
    let pf = std::env::var_os("ProgramFiles")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("C:/Program Files"));
    let pf86 = std::env::var_os("ProgramFiles(x86)")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("C:/Program Files (x86)"));
    [
        pf.join("LibreOffice").join("program").join("soffice.exe"),
        pf86.join("LibreOffice").join("program").join("soffice.exe"),
    ]
    .into_iter()
    .find(|cand| cand.is_file())
}

fn export_office_via_libreoffice(input: &Path, output: &Path) -> PlatformResult<()> {
    let soffice = find_libreoffice()
        .ok_or_else(|| PlatformError::Other("LibreOffice (soffice.exe) not found".into()))?;
    let stem = input
        .file_stem()
        .ok_or_else(|| PlatformError::Other("input file has no stem".into()))?;
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    let tmp_dir = std::env::temp_dir().join(format!(
        "rasd_lo_export_{}_{}",
        std::process::id(),
        nanos
    ));
    std::fs::create_dir_all(&tmp_dir)?;
    use std::os::windows::process::CommandExt;
    const CREATE_NO_WINDOW: u32 = 0x0800_0000;
    let status = Command::new(&soffice)
        .args(["--headless", "--convert-to", "pdf", "--outdir"])
        .arg(&tmp_dir)
        .arg(input)
        .creation_flags(CREATE_NO_WINDOW)
        .stdin(std::process::Stdio::null())
        .stdout(std::process::Stdio::null())
        .stderr(std::process::Stdio::null())
        .status();
    let produced = tmp_dir.join(format!("{}.pdf", stem.to_string_lossy()));
    let res = match status {
        Ok(s) if s.success() && produced.is_file() => {
            if let Some(parent) = output.parent() {
                let _ = std::fs::create_dir_all(parent);
            }
            if std::fs::rename(&produced, output).is_err() {
                std::fs::copy(&produced, output)?;
            }
            Ok(())
        }
        Ok(s) => Err(PlatformError::Other(format!(
            "LibreOffice PDF export exited with {s}"
        ))),
        Err(e) => Err(PlatformError::Other(format!(
            "LibreOffice launch failed: {e}"
        ))),
    };
    let _ = std::fs::remove_dir_all(&tmp_dir);
    res
}

// ---------------------------------------------------------------------------
// Reveal in Explorer, Taskbar Icon (WM_SETICON), and Native Folder Picker
// ---------------------------------------------------------------------------

/// Builds a valid Win32 `OPENFILENAMEW` semicolon-delimited wildcard filter
/// (e.g. `"exe;lnk;bat"` -> `("*.exe;*.lnk;*.bat", None)`) and optional default extension.
pub fn build_win32_file_filter_pattern(filter_ext: &str) -> (String, Option<String>) {
    let mut parts: Vec<String> = Vec::new();
    for raw in filter_ext.split([';', ',']) {
        let cleaned = raw
            .trim()
            .trim_start_matches('*')
            .trim_start_matches('.')
            .trim();
        if cleaned.is_empty() {
            continue;
        }
        if cleaned == "*" {
            return ("*.*".to_string(), None);
        }
        if !parts.iter().any(|p| p.eq_ignore_ascii_case(cleaned)) {
            parts.push(cleaned.to_string());
        }
    }
    if parts.is_empty() {
        return ("*.*".to_string(), None);
    }
    let pattern = parts
        .iter()
        .map(|ext| format!("*.{ext}"))
        .collect::<Vec<_>>()
        .join(";");
    let def_ext = if parts.len() == 1 {
        Some(parts[0].clone())
    } else {
        None
    };
    (pattern, def_ext)
}

/// Normalizes any Windows path (including `\\?\`, `\\?\UNC\`, forward slashes,
/// Arabic/Unicode, spaces, `™`, and trailing separators) into a clean Win32 path
/// that `SHOpenFolderAndSelectItems` and `explorer.exe` accept reliably.
pub fn normalize_win_explorer_path(path: &Path) -> String {
    let raw = path.to_string_lossy();
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return String::new();
    }
    let stripped = if let Some(rest) = trimmed
        .strip_prefix(r"\\?\UNC\")
        .or_else(|| trimmed.strip_prefix(r"\\?\unc\"))
    {
        format!(r"\\{rest}")
    } else if let Some(rest) = trimmed.strip_prefix(r"\\?\") {
        rest.to_string()
    } else {
        trimmed.to_string()
    };
    let mut normalized = stripped.replace('/', r"\");
    // Bare drive letter like `F:` -> `F:\`
    let bytes = normalized.as_bytes();
    if bytes.len() == 2 && bytes[0].is_ascii_alphabetic() && bytes[1] == b':' {
        normalized.push('\\');
        return normalized;
    }
    // Trim trailing backslashes except for drive roots like `F:\`
    while normalized.len() > 3 && normalized.ends_with('\\') {
        normalized.pop();
    }
    normalized
}

fn is_drive_root(normalized: &str) -> bool {
    let b = normalized.as_bytes();
    b.len() == 3 && b[0].is_ascii_alphabetic() && b[1] == b':' && b[2] == b'\\'
}

/// Builds the exact raw argument string for `explorer.exe /select,"<path>"`
/// where quotes sit AFTER `/select,` so `explorer.exe` never falls back to Documents.
pub fn build_explorer_select_raw_arg(normalized: &str) -> String {
    format!("/select,\"{}\"", normalized.replace('"', ""))
}

fn reveal_via_shell_select(normalized: &str) -> PlatformResult<()> {
    let wide = HSTRING::from(normalized);
    unsafe {
        let hr = CoInitializeEx(None, COINIT_APARTMENTTHREADED);
        let should_uninit = hr.is_ok();
        if !should_uninit && hr != RPC_E_CHANGED_MODE {
            return Err(PlatformError::Other(format!("CoInitializeEx failed: {hr:?}")));
        }
        let pidl = ILCreateFromPathW(PCWSTR(wide.as_ptr()));
        let res = if pidl.is_null() {
            Err(PlatformError::Other(format!(
                "ILCreateFromPathW returned null for '{normalized}'"
            )))
        } else {
            let r = SHOpenFolderAndSelectItems(pidl, None, 0)
                .map_err(|e| win_err("SHOpenFolderAndSelectItems", e));
            ILFree(Some(pidl));
            r
        };
        if should_uninit {
            CoUninitialize();
        }
        res
    }
}

static WINDOW_ICON_HANDLES: OnceLock<Mutex<HashMap<isize, (isize, isize)>>> = OnceLock::new();

unsafe fn load_ico_pair(ico_path: &Path) -> PlatformResult<(HICON, HICON)> {
    let clean = normalize_win_explorer_path(ico_path);
    if clean.is_empty() || !Path::new(&clean).is_file() {
        return Err(PlatformError::Other(format!(
            "icon file not found: {}",
            ico_path.display()
        )));
    }
    let wide = HSTRING::from(&clean);
    let big_w = GetSystemMetrics(SM_CXICON).max(32);
    let big_h = GetSystemMetrics(SM_CYICON).max(32);
    let small_w = GetSystemMetrics(SM_CXSMICON).max(16);
    let small_h = GetSystemMetrics(SM_CYSMICON).max(16);

    let big_handle = LoadImageW(
        None,
        PCWSTR(wide.as_ptr()),
        IMAGE_ICON,
        big_w,
        big_h,
        LR_LOADFROMFILE,
    )
    .map_err(|e| win_err("LoadImageW(ICON_BIG)", e))?;
    let small_handle = LoadImageW(
        None,
        PCWSTR(wide.as_ptr()),
        IMAGE_ICON,
        small_w,
        small_h,
        LR_LOADFROMFILE,
    )
    .map_err(|e| {
        let _ = DestroyIcon(HICON(big_handle.0));
        win_err("LoadImageW(ICON_SMALL)", e)
    })?;

    Ok((HICON(big_handle.0), HICON(small_handle.0)))
}

/// Applies BOTH `WM_SETICON(ICON_BIG)` (Windows Taskbar / Alt+Tab) and
/// `WM_SETICON(ICON_SMALL)` (window caption / small taskbar) from a multi-res `.ico`
/// and keeps the `HICON` handles alive until replaced.
pub fn apply_window_taskbar_icon(hwnd_raw: isize, ico_path: &Path) -> PlatformResult<()> {
    if hwnd_raw == 0 {
        return Err(PlatformError::Other("null HWND".into()));
    }
    unsafe {
        let (big, small) = load_ico_pair(ico_path)?;
        let hwnd = HWND(hwnd_raw as *mut c_void);
        SendMessageW(hwnd, WM_SETICON, WPARAM(ICON_BIG as usize), LPARAM(big.0 as isize));
        SendMessageW(
            hwnd,
            WM_SETICON,
            WPARAM(ICON_SMALL as usize),
            LPARAM(small.0 as isize),
        );

        let map = WINDOW_ICON_HANDLES.get_or_init(|| Mutex::new(HashMap::new()));
        if let Ok(mut guard) = map.lock() {
            if let Some((old_big, old_small)) =
                guard.insert(hwnd_raw, (big.0 as isize, small.0 as isize))
            {
                if old_big != 0 && old_big != big.0 as isize {
                    let _ = DestroyIcon(HICON(old_big as *mut c_void));
                }
                if old_small != 0 && old_small != small.0 as isize {
                    let _ = DestroyIcon(HICON(old_small as *mut c_void));
                }
            }
        }
    }
    Ok(())
}

/// Opens the modern Windows Explorer folder picker (`IFileOpenDialog` with `FOS_PICKFOLDERS`).
/// Returns `Ok(None)` when the user cancels.
pub fn pick_folder(title: &str, initial_dir: Option<&str>) -> PlatformResult<Option<String>> {
    unsafe {
        let hr = CoInitializeEx(None, COINIT_APARTMENTTHREADED);
        let should_uninit = hr.is_ok();
        if !should_uninit && hr != RPC_E_CHANGED_MODE {
            return Err(PlatformError::Other(format!("CoInitializeEx failed: {hr:?}")));
        }

        let res = (|| -> PlatformResult<Option<String>> {
            let dialog: IFileOpenDialog =
                CoCreateInstance(&FileOpenDialog, None, CLSCTX_INPROC_SERVER)
                    .map_err(|e| win_err("CoCreateInstance(FileOpenDialog)", e))?;
            let opts = dialog
                .GetOptions()
                .map_err(|e| win_err("IFileOpenDialog::GetOptions", e))?;
            dialog
                .SetOptions(
                    opts | FOS_PICKFOLDERS | FOS_FORCEFILESYSTEM | FOS_PATHMUSTEXIST | FOS_NOCHANGEDIR,
                )
                .map_err(|e| win_err("IFileOpenDialog::SetOptions", e))?;

            if !title.trim().is_empty() {
                let title_w = HSTRING::from(title.trim());
                let _ = dialog.SetTitle(PCWSTR(title_w.as_ptr()));
            }

            if let Some(dir) = initial_dir {
                let clean = normalize_win_explorer_path(Path::new(dir));
                if !clean.is_empty() && Path::new(&clean).is_dir() {
                    let dir_w = HSTRING::from(&clean);
                    if let Ok(item) =
                        SHCreateItemFromParsingName::<_, _, IShellItem>(PCWSTR(dir_w.as_ptr()), None)
                    {
                        let _ = dialog.SetFolder(&item);
                    }
                }
            }

            match dialog.Show(None) {
                Ok(()) => {
                    let item = dialog
                        .GetResult()
                        .map_err(|e| win_err("IFileOpenDialog::GetResult", e))?;
                    let pwstr = item
                        .GetDisplayName(SIGDN_FILESYSPATH)
                        .map_err(|e| win_err("IShellItem::GetDisplayName", e))?;
                    let picked = pwstr.to_string().unwrap_or_default();
                    CoTaskMemFree(Some(pwstr.0 as *const c_void));
                    let trimmed = picked.trim().to_string();
                    if trimmed.is_empty() {
                        Ok(None)
                    } else {
                        Ok(Some(trimmed))
                    }
                }
                Err(e) if e.code() == HRESULT::from_win32(ERROR_CANCELLED.0) => Ok(None),
                Err(e) => Err(win_err("IFileOpenDialog::Show", e)),
            }
        })();

        if should_uninit {
            CoUninitialize();
        }
        res
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn shortcut_parser_handles_win_space() {
        let spec = ShortcutSpec {
            id: "launcher".into(),
            key: "Win+Space".into(),
            ..Default::default()
        };
        let combo = parse_shortcut(&spec).unwrap();
        assert_eq!(combo.vk, 0x20);
        assert!(combo.win);
        assert!(!combo.ctrl && !combo.alt && !combo.shift);

        let spec2 = ShortcutSpec {
            id: "f9".into(),
            key: "F9".into(),
            ..Default::default()
        };
        assert_eq!(parse_shortcut(&spec2).unwrap().vk, 0x78);

        let spec3 = ShortcutSpec {
            id: "ctrlk".into(),
            key: "K".into(),
            ctrl: true,
            ..Default::default()
        };
        let c3 = parse_shortcut(&spec3).unwrap();
        assert_eq!(c3.vk, b'K' as u32);
        assert!(c3.ctrl);
    }

    #[test]
    fn snapshot_reads_real_win32_telemetry() {
        let snap = WindowsPlatform::new().system_snapshot();
        assert_eq!(snap.os, "windows");
        assert!(snap.total_memory_bytes > 0, "GlobalMemoryStatusEx should report RAM");
        assert!(snap.available_memory_bytes <= snap.total_memory_bytes);
        assert!(snap.captured_at.contains('-'));
    }

    #[test]
    fn keyboard_indicators_return_valid_language() {
        let (lang, _caps) = WindowsPlatform::new().read_keyboard_indicators();
        assert!(!lang.is_empty());
    }

    #[test]
    fn printer_list_does_not_fail() {
        let res = WindowsPlatform::new().list_printers();
        assert!(res.is_ok());
    }

    #[test]
    fn favicon_host_and_icon_key_helpers() {
        assert_eq!(
            crate::favicon_host("https://Calendar.Google.com/foo?x=1#y").as_deref(),
            Some("calendar.google.com")
        );
        assert_eq!(
            crate::favicon_host("http://user:pw@example.com:8080/a").as_deref(),
            Some("example.com")
        );
        assert_eq!(crate::favicon_host("not a url"), None);
        assert_eq!(crate::favicon_host("ftp://example.com"), None);
        assert_eq!(crate::favicon_host("https://"), None);

        let dir = tempfile::TempDir::new().unwrap();
        let f = dir.path().join("app.exe");
        std::fs::write(&f, b"stub").unwrap();
        let k1 = crate::icon_cache_key(&f, 32);
        let k2 = crate::icon_cache_key(&f, 64);
        assert_eq!(k1.len(), 16);
        assert_ne!(k1, k2, "different sizes hash differently");
        assert_eq!(k1, crate::icon_cache_key(&f, 32));
    }

    #[test]
    fn favicon_magic_detection() {
        assert_eq!(favicon_ext(&[0, 0, 1, 0, 1, 0]), Some("ico"));
        assert_eq!(favicon_ext(&[0x89, b'P', b'N', b'G', 0x0D, 0x0A, 0x1A, 0x0A, 1]), Some("png"));
        assert_eq!(favicon_ext(&[0xFF, 0xD8, 0xFF, 0xE0]), Some("jpg"));
        assert_eq!(favicon_ext(b"GIF89a..."), Some("gif"));
        assert_eq!(favicon_ext(b"RIFF0000WEBP"), Some("webp"));
        assert_eq!(favicon_ext(b"<svg xmlns=\"http://www.w3.org/2000/svg\"></svg>"), Some("svg"));
        assert_eq!(favicon_ext(b"<html>not found</html>"), None);
    }

    #[test]
    fn windows_platform_registers_fonts_and_cad_process_tree_kill() {
        let _platform = crate::current_platform();
        let font = rasd_core::cad::text_shape::load_font_data().expect("Windows system font");
        assert!(font.len() > 1024);

        let dir = tempfile::tempdir().unwrap();
        let root = dir.path().to_path_buf();
        let app_data_dir = root.join(".rasd_data");
        std::fs::create_dir_all(&app_data_dir).unwrap();
        let paths = rasd_core::config::AppPaths {
            config_file: app_data_dir.join("config.json"),
            db_file: app_data_dir.join(".office_index.db"),
            log_root: root.join("Log"),
            covers_dir: app_data_dir.join(".project_covers"),
            recycle_bin_dir: app_data_dir.join(".recycle_bin"),
            preview_cache_dir: app_data_dir.join(".preview_cache"),
            relations_backup_dir: app_data_dir.join("relations_backup"),
            cad_markups_dir: app_data_dir.join("cad_markups"),
            app_data_dir,
        };

        // 1) Generic converter runs on a temporary copy and caches atomically.
        let src_dir = root.join("src");
        std::fs::create_dir_all(&src_dir).unwrap();
        let dwg = src_dir.join("tower.dwg");
        std::fs::write(&dwg, b"DWGDATA-123").unwrap();
        let conv = root.join("fake-converter.cmd");
        std::fs::write(&conv, "@echo off\r\ncopy /Y \"%~1\" \"%~2\" >nul\r\n").unwrap();
        let cache = rasd_core::cad::converter::convert_dwg_to_dxf_with(
            &dwg,
            &paths,
            Some(conv.clone()),
            &std::sync::atomic::AtomicBool::new(false),
            std::time::Duration::from_secs(30),
        )
        .unwrap();
        assert!(cache.is_file());
        assert_eq!(std::fs::read(&cache).unwrap(), b"DWGDATA-123");

        // 2) Slow converter process tree is killed cleanly on cancel.
        let slow_dwg = root.join("slow.dwg");
        std::fs::write(&slow_dwg, b"DWGDATA-SLOW").unwrap();
        let slow_conv = root.join("slow-converter.cmd");
        std::fs::write(&slow_conv, "@echo off\r\nping -n 20 127.0.0.1 >nul\r\n").unwrap();
        let flag = std::sync::Arc::new(std::sync::atomic::AtomicBool::new(false));
        let f2 = flag.clone();
        let handle = std::thread::spawn(move || {
            std::thread::sleep(std::time::Duration::from_millis(180));
            f2.store(true, std::sync::atomic::Ordering::SeqCst);
        });
        let started = std::time::Instant::now();
        let err = rasd_core::cad::converter::convert_dwg_to_dxf_with(
            &slow_dwg,
            &paths,
            Some(slow_conv),
            &flag,
            std::time::Duration::from_secs(30),
        )
        .unwrap_err();
        handle.join().unwrap();
        assert!(matches!(err, rasd_core::cad::CadError::Cancelled), "unexpected: {err:?}");
        assert!(started.elapsed() < std::time::Duration::from_secs(10));
        let leftovers: Vec<_> = std::fs::read_dir(paths.preview_cache_dir.join("cad_tmp"))
            .map(|rd| rd.flatten().collect())
            .unwrap_or_default();
        assert!(leftovers.is_empty());
    }

    #[test]
    fn powershell_office_export_preserves_arabic_and_unicode_paths() {
        let dir = tempfile::tempdir().unwrap();
        let nested = dir.path().join("مشروع سوت ميد").join("User's™ Folder");
        std::fs::create_dir_all(&nested).unwrap();
        let sample = nested.join("محضر التلفيات (1-31).txt");
        std::fs::write(&sample, b"hello").unwrap();

        let script = r#"$ErrorActionPreference = 'Stop'
$src = $env:RASD_OFFICE_SRC
if (-not (Test-Path -LiteralPath $src)) { throw "Input missing: $src" }
Write-Output ([System.IO.Path]::GetExtension($src).ToLowerInvariant())
"#;
        let script_path = dir.path().join("rasd_unicode_test.ps1");
        std::fs::write(&script_path, script.as_bytes()).unwrap();
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        let out = Command::new("powershell.exe")
            .args([
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
            ])
            .arg(&script_path)
            .env("RASD_OFFICE_SRC", sample.as_os_str())
            .creation_flags(CREATE_NO_WINDOW)
            .output()
            .expect("powershell.exe should run");
        assert!(
            out.status.success(),
            "stderr={} stdout={}",
            String::from_utf8_lossy(&out.stderr),
            String::from_utf8_lossy(&out.stdout)
        );
        assert_eq!(String::from_utf8_lossy(&out.stdout).trim(), ".txt");
    }

    #[test]
    fn current_platform_wires_hidden_command_hook() {
        let platform = crate::current_platform();
        let mut cmd = Command::new("cmd.exe");
        cmd.args(["/C", "echo", "hidden-ok"]);
        // Verify both trait method and core hook run cleanly with CREATE_NO_WINDOW.
        platform.configure_hidden_command(&mut cmd);
        rasd_core::config::configure_hidden_command(&mut cmd);
        let out = cmd.output().expect("hidden cmd.exe should run");
        assert!(out.status.success());
        assert_eq!(String::from_utf8_lossy(&out.stdout).trim(), "hidden-ok");
    }

    #[test]
    fn ascii_safe_path_handles_unicode_and_spaces() {
        let platform = crate::current_platform();
        let dir = tempfile::tempdir().unwrap();
        let nasty = dir.path().join("Acer_3aLmy™").join("مشروع سوث ميد").join("all softscape");
        std::fs::create_dir_all(&nasty).unwrap();
        let safe = platform.ascii_safe_path(&nasty);
        let s = safe.to_string_lossy();
        assert!(s.is_ascii(), "expected ASCII path, got: {s}");
        assert!(!s.contains(' '), "expected space-free path, got: {s}");
        assert!(safe.is_dir(), "expected existing directory: {s}");
        // Hook registered in rasd-core produces the same pure-ASCII path.
        let hooked = rasd_core::cad::converter::to_ascii_safe_path(&nasty);
        assert!(hooked.to_string_lossy().is_ascii());
        assert!(!hooked.to_string_lossy().contains(' '));
        // Clean up fallback dir if outside tempdir
        if !safe.starts_with(dir.path()) {
            let _ = std::fs::remove_dir_all(&safe);
        }
    }

    #[test]
    #[ignore = "Live integration test against real user DWG + installed AutoCAD Core Console"]
    fn live_all_softscape_dwg_conversion_and_parse() {
        let source = PathBuf::from(
            r"F:\my log\لى لى لاندسكيب\مشروع سوث ميد\PROJECTS BY CONTRACT\PEG-1202\all softscape.dwg",
        );
        assert!(source.is_file(), "source DWG missing: {}", source.display());
        let platform = crate::current_platform();
        let detected = platform
            .find_dwg_converter()
            .expect("AutoCAD Core Console / DWG converter should be detected");
        println!("Detected converter: {}", detected.display());

        // Stage cache strictly inside a temporary APP_DATA_DIR (never in F:\my log).
        let tmp = tempfile::tempdir().unwrap();
        let app_data_dir = tmp.path().join("Acer_3aLmy™ Rasd").join(".rasd_data");
        std::fs::create_dir_all(&app_data_dir).unwrap();
        let paths = rasd_core::config::AppPaths {
            config_file: app_data_dir.join("config.json"),
            db_file: app_data_dir.join(".office_index.db"),
            log_root: tmp.path().join("Log"),
            covers_dir: app_data_dir.join(".project_covers"),
            recycle_bin_dir: app_data_dir.join(".recycle_bin"),
            preview_cache_dir: app_data_dir.join(".preview_cache"),
            relations_backup_dir: app_data_dir.join("relations_backup"),
            cad_markups_dir: app_data_dir.join("cad_markups"),
            app_data_dir,
        };

        let t0 = std::time::Instant::now();
        let dxf_path = rasd_core::cad::converter::convert_dwg_to_dxf(
            &source,
            &paths,
            Some(detected.clone()),
        )
        .expect("DWG -> DXF conversion should succeed");
        let conv_ms = t0.elapsed().as_millis();
        let dxf_bytes = std::fs::metadata(&dxf_path).unwrap().len();
        println!(
            "Converted DWG -> DXF in {} ms ({} bytes) at {}",
            conv_ms,
            dxf_bytes,
            dxf_path.display()
        );
        assert!(dxf_bytes > 1024, "DXF should be non-trivial");

        // Count raw DXF ENTITIES section entity types to spot any unparsed types.
        let raw_text = std::fs::read_to_string(&dxf_path).unwrap_or_default();
        let mut kind_counts: std::collections::BTreeMap<String, usize> =
            std::collections::BTreeMap::new();
        let mut in_entities = false;
        let mut lines = raw_text.lines().peekable();
        while let Some(code_line) = lines.next() {
            let Some(val_line) = lines.next() else { break };
            let code = code_line.trim();
            let val = val_line.trim();
            if code == "2" && val.eq_ignore_ascii_case("ENTITIES") {
                in_entities = true;
            } else if code == "0" && val.eq_ignore_ascii_case("ENDSEC") && in_entities {
                break;
            } else if in_entities && code == "0" {
                *kind_counts.entry(val.to_ascii_uppercase()).or_insert(0) += 1;
            }
        }
        println!("Raw ENTITIES breakdown: {:?}", kind_counts);

        let t1 = std::time::Instant::now();
        let doc = rasd_core::cad::load_document(&source, &paths, Some(detected), false)
            .expect("CAD document should load & parse cleanly");
        let load_ms = t1.elapsed().as_millis();
        println!(
            "Parsed doc in {} ms: entities={}, layers={}, spaces={}, blocks_used={}, block_instances={}, units={} ({}), extents={:?}",
            load_ms,
            doc.geom.entities.len(),
            doc.geom.layers.len(),
            doc.geom.spaces.len(),
            doc.geom.block_defs_used,
            doc.geom.block_instance_count,
            doc.geom.unit_label,
            doc.geom.unit_scale,
            doc.geom.extents,
        );
        for sp in &doc.geom.spaces {
            println!(
                "  Space '{}' (paper={}): entities={}, viewports={}, extents={:?}",
                sp.name,
                sp.paper,
                sp.entity_count,
                sp.viewports.len(),
                sp.extents
            );
        }
        let mut geom_kinds = [0usize; 5];
        for e in &doc.geom.entities {
            match e.kind {
                rasd_core::cad::model::GeomKind::Polyline { .. } => geom_kinds[0] += 1,
                rasd_core::cad::model::GeomKind::Circle { .. } => geom_kinds[1] += 1,
                rasd_core::cad::model::GeomKind::Arc { .. } => geom_kinds[2] += 1,
                rasd_core::cad::model::GeomKind::Point { .. } => geom_kinds[3] += 1,
                rasd_core::cad::model::GeomKind::Text { .. } => geom_kinds[4] += 1,
            }
        }
        println!(
            "Parsed GeomKinds: polyline={}, circle={}, arc={}, point={}, text={}",
            geom_kinds[0], geom_kinds[1], geom_kinds[2], geom_kinds[3], geom_kinds[4]
        );
        assert!(!doc.geom.entities.is_empty(), "parsed entities must not be empty");
        let ext = doc.geom.extents.expect("extents must be computed");
        // Verify Window-Crop PNG & Vector PDF export on a real 25% quadrant of the drawing.
        let crop = rasd_core::cad::model::WorldBounds {
            min_x: ext[0] + (ext[2] - ext[0]) * 0.25,
            min_y: ext[1] + (ext[3] - ext[1]) * 0.25,
            max_x: ext[0] + (ext[2] - ext[0]) * 0.50,
            max_y: ext[1] + (ext[3] - ext[1]) * 0.50,
        };
        let crop_opts = rasd_core::cad::model::ExportOptions {
            extents: Some(crop),
            background: "dark".into(),
            ..Default::default()
        };
        let t2 = std::time::Instant::now();
        let (png_bytes, pw, ph) =
            rasd_core::cad::export::render_png_bytes(&doc, &crop_opts, 1600).unwrap();
        let pdf_out = rasd_core::cad::pdf::build_pdf(&doc, &crop_opts).unwrap();
        println!(
            "Window-Crop export in {} ms: PNG {}x{} ({} bytes), Vector PDF {}x{} ({} bytes)",
            t2.elapsed().as_millis(),
            pw,
            ph,
            png_bytes.len(),
            pdf_out.width,
            pdf_out.height,
            pdf_out.bytes.len()
        );
        assert!(png_bytes.starts_with(b"\x89PNG\r\n\x1a\n"));
        assert!(pdf_out.bytes.starts_with(b"%PDF-1.4"));
    }

    #[test]
    #[ignore = "Live integration test against real AG AS BUILT MAIN ROAD.dwg + installed AutoCAD Core Console"]
    fn live_ag_as_built_main_road_full_parse_and_fast_viewport() {
        let source = PathBuf::from(
            r"F:\my log\لى لى لاندسكيب\مشروع سوث ميد\PROJECTS BY CONTRACT\PEG-1202\AG AS BUILT MAIN ROAD.dwg",
        );
        assert!(source.is_file(), "source DWG missing: {}", source.display());
        let platform = crate::current_platform();
        let detected = platform
            .find_dwg_converter()
            .expect("AutoCAD Core Console / DWG converter should be detected");

        let tmp = tempfile::tempdir().unwrap();
        let app_data_dir = tmp.path().join("Acer_3aLmy™ Rasd").join(".rasd_data");
        std::fs::create_dir_all(&app_data_dir).unwrap();
        let paths = rasd_core::config::AppPaths {
            config_file: app_data_dir.join("config.json"),
            db_file: app_data_dir.join(".office_index.db"),
            log_root: tmp.path().join("Log"),
            covers_dir: app_data_dir.join(".project_covers"),
            recycle_bin_dir: app_data_dir.join(".recycle_bin"),
            preview_cache_dir: app_data_dir.join(".preview_cache"),
            relations_backup_dir: app_data_dir.join("relations_backup"),
            cad_markups_dir: app_data_dir.join("cad_markups"),
            app_data_dir,
        };

        let t0 = std::time::Instant::now();
        let doc = rasd_core::cad::load_document(&source, &paths, Some(detected), false)
            .expect("AG AS BUILT MAIN ROAD.dwg should convert and parse cleanly");
        let total_ms = t0.elapsed().as_millis();
        let entity_count = doc.geom.entities.len();
        let ext = doc.geom.extents.expect("extents must be computed");
        println!(
            "AG AS BUILT MAIN ROAD.dwg loaded in {} ms: entities={}, layers={}, spaces={}, blocks_used={}, block_instances={}, units={} ({}), extents={:?}",
            total_ms,
            entity_count,
            doc.geom.layers.len(),
            doc.geom.spaces.len(),
            doc.geom.block_defs_used,
            doc.geom.block_instance_count,
            doc.geom.unit_label,
            doc.geom.unit_scale,
            ext,
        );
        assert!(
            entity_count > 400_000,
            "expected >400,000 entities (was truncated at 400k!), got {entity_count}"
        );
        assert!(
            entity_count < rasd_core::cad::parser::MAX_ENTITIES,
            "drawing hit MAX_ENTITIES cap ({entity_count}) — must parse 100% untruncated!"
        );

        // Overview viewport buffer (full extents on 1400x900)
        let overview_req = rasd_core::cad::model::ViewportRequest {
            space: Some("Model".into()),
            bounds: rasd_core::cad::model::WorldBounds {
                min_x: ext[0],
                min_y: ext[1],
                max_x: ext[2],
                max_y: ext[3],
            },
            visible_layers: None,
            monochrome: false,
            show_text: true,
            lod: true,
            units_per_px: ((ext[2] - ext[0]) / 1400.0).max((ext[3] - ext[1]) / 900.0),
            viewport_w: Some(1400.0),
            viewport_h: Some(900.0),
        };
        let t_ov = std::time::Instant::now();
        let ov_buf = rasd_core::cad::viewport_buffer(&doc, &overview_req);
        let ov_ms = t_ov.elapsed().as_millis();
        let ov_poly = u32::from_le_bytes(ov_buf[24..28].try_into().unwrap());
        let ov_shape = u32::from_le_bytes(ov_buf[28..32].try_into().unwrap());
        let ov_point = u32::from_le_bytes(ov_buf[32..36].try_into().unwrap());
        let ov_text = u32::from_le_bytes(ov_buf[36..40].try_into().unwrap());
        let ov_total = (ov_poly + ov_shape + ov_point + ov_text) as usize;
        println!(
            "Overview viewport_buffer: {} ms, {} bytes, primitives={} (poly={}, shape={}, point={}, text={})",
            ov_ms,
            ov_buf.len(),
            ov_total,
            ov_poly,
            ov_shape,
            ov_point,
            ov_text
        );
        assert!(ov_total > 0 && ov_total <= rasd_core::cad::VIEWPORT_LOD_MAX_PRIMITIVES);

        // Zoomed-in viewport buffer (5% x 5% window around center)
        let cx = (ext[0] + ext[2]) * 0.5;
        let cy = (ext[1] + ext[3]) * 0.5;
        let hw = (ext[2] - ext[0]) * 0.025;
        let hh = (ext[3] - ext[1]) * 0.025;
        let zoom_req = rasd_core::cad::model::ViewportRequest {
            space: Some("Model".into()),
            bounds: rasd_core::cad::model::WorldBounds {
                min_x: cx - hw,
                min_y: cy - hh,
                max_x: cx + hw,
                max_y: cy + hh,
            },
            visible_layers: None,
            monochrome: false,
            show_text: true,
            lod: true,
            units_per_px: ((2.0 * hw) / 1400.0).max((2.0 * hh) / 900.0),
            viewport_w: Some(1400.0),
            viewport_h: Some(900.0),
        };
        let t_z = std::time::Instant::now();
        let z_buf = rasd_core::cad::viewport_buffer(&doc, &zoom_req);
        let z_ms = t_z.elapsed().as_millis();
        println!("Zoomed-in viewport_buffer: {} ms, {} bytes", z_ms, z_buf.len());
    }

    #[test]
    fn explorer_path_normalization_handles_arabic_spaces_trademark_and_verbatim() {
        assert_eq!(
            normalize_win_explorer_path(Path::new(
                r"\\?\F:\my log\لى لى لاندسكيب\مشروع (1).pdf"
            )),
            r"F:\my log\لى لى لاندسكيب\مشروع (1).pdf"
        );
        assert_eq!(
            normalize_win_explorer_path(Path::new(
                r"C:/Users/Acer_3aLmy™/Desktop/مشروع سوت ميد/"
            )),
            r"C:\Users\Acer_3aLmy™\Desktop\مشروع سوت ميد"
        );
        assert_eq!(
            normalize_win_explorer_path(Path::new(r"\\?\UNC\server\share\folder\a.dwg")),
            r"\\server\share\folder\a.dwg"
        );
        assert_eq!(normalize_win_explorer_path(Path::new("F:")), r"F:\");
        assert_eq!(normalize_win_explorer_path(Path::new("F:/")), r"F:\");
        assert!(is_drive_root(r"F:\"));
        assert!(!is_drive_root(r"F:\my log"));
        assert_eq!(
            build_explorer_select_raw_arg(r"F:\my log\لى لى لاندسكيب\file.pdf"),
            r#"/select,"F:\my log\لى لى لاندسكيب\file.pdf""#
        );
    }

    #[test]
    fn load_ico_pair_loads_generated_7_layer_theme_ico_for_taskbar() {
        let dir = tempfile::tempdir().unwrap();
        let ico_path = rasd_core::brand_icon::write_theme_icon_cache(
            dir.path(),
            "rasd_cyber_dark",
            "#06B6D4",
            "#10B981",
            "#0B0F14",
        )
        .unwrap();
        unsafe {
            let (big, small) = load_ico_pair(&ico_path)
                .expect("LoadImageW must load both ICON_BIG and ICON_SMALL from 7-layer .ico");
            assert!(!big.0.is_null(), "ICON_BIG handle must not be null");
            assert!(!small.0.is_null(), "ICON_SMALL handle must not be null");
            let _ = DestroyIcon(big);
            let _ = DestroyIcon(small);
        }
    }

    #[test]
    fn pick_file_filter_pattern_supports_single_multi_and_wildcard() {
        assert_eq!(
            build_win32_file_filter_pattern("exe;lnk;bat;cmd;msi"),
            ("*.exe;*.lnk;*.bat;*.cmd;*.msi".to_string(), None)
        );
        assert_eq!(
            build_win32_file_filter_pattern(".json"),
            ("*.json".to_string(), Some("json".to_string()))
        );
        assert_eq!(
            build_win32_file_filter_pattern("*.png, .jpg ; WEBP"),
            ("*.png;*.jpg;*.WEBP".to_string(), None)
        );
        assert_eq!(build_win32_file_filter_pattern(""), ("*.*".to_string(), None));
        assert_eq!(build_win32_file_filter_pattern("*"), ("*.*".to_string(), None));
    }

    #[test]
    fn file_is_writable_checks_existing_and_missing_files() {
        let dir = tempfile::tempdir().unwrap();
        let file = dir.path().join("Rasd.lnk");
        assert!(!file_is_writable(&file), "missing file must not report writable");
        std::fs::write(&file, b"lnk").unwrap();
        assert!(file_is_writable(&file), "normal temp file must report writable");
    }
}
