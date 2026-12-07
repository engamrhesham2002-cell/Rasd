# Rasd - مركز Google Workspace المدمج (Google Calendar · Google Tasks · Google Keep)
import os
import shutil
import subprocess
import threading
import time
import webbrowser
from pathlib import Path

from common import *
from config import BASE


GOOGLE_HUB_TABS = (
    ('calendar', '▦  Google Calendar', 'https://calendar.google.com/calendar/u/0/r'),
    ('keep', '📝  Google Keep', 'https://keep.google.com/'),
)


def _find_chromium_browser():
    """يعيد مسار Microsoft Edge أو Google Chrome المثبّت لتشغيل تطبيقات Google داخل نافذة رصد."""
    candidates = [
        Path(r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'),
        Path(r'C:\Program Files\Microsoft\Edge\Application\msedge.exe'),
        Path(os.environ.get('LOCALAPPDATA', '')) / 'Microsoft' / 'Edge' / 'Application' / 'msedge.exe',
        Path(r'C:\Program Files\Google\Chrome\Application\chrome.exe'),
        Path(r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe'),
        Path(os.environ.get('LOCALAPPDATA', '')) / 'Google' / 'Chrome' / 'Application' / 'chrome.exe',
    ]
    for cand in candidates:
        try:
            if cand and str(cand) and cand.is_file():
                return cand
        except OSError:
            pass
    for exe_name in ('msedge', 'chrome'):
        hit = shutil.which(exe_name)
        if hit and Path(hit).is_file():
            return Path(hit)
    return None


def _google_web_profile_dir():
    """مسار بروفايل محلي دائم لحفظ تسجيل دخول Google مرة واحدة فقط."""
    p = Path(os.environ.get('LOCALAPPDATA', str(BASE))) / 'Rasd' / 'google_web_profile'
    try:
        p.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return p


def _enum_chrome_windows():
    """يعيد مجموعة مقبض النوافذ العليا لنوافذ Chromium/Edge الظاهرة."""
    found = set()
    if os.name != 'nt':
        return found
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        cls_buf = ctypes.create_unicode_buffer(128)

        def _cb(hwnd, _lp):
            try:
                if user32.IsWindowVisible(hwnd):
                    user32.GetClassNameW(hwnd, cls_buf, 128)
                    if 'Chrome_WidgetWin' in cls_buf.value:
                        found.add(int(hwnd))
            except Exception:
                pass
            return True

        cb = WNDENUMPROC(_cb)
        user32.EnumWindows(cb, 0)
    except Exception:
        pass
    return found


def _get_chrome_titlebar_crop(child_hwnd):
    """يحسب ارتفاع شريط العنوان المدمج داخل نافذة Edge/Chrome لإخفاء أزرار - □ × كليًا."""
    if os.name != 'nt' or not child_hwnd:
        return 34
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        dpi = 96
        try:
            dpi = int(user32.GetDpiForWindow(int(child_hwnd)) or 96)
        except Exception:
            dpi = 96
        scale = max(1.0, dpi / 96.0)
        fallback = int(round(34 * scale))

        parent_rect = wintypes.RECT()
        if not user32.GetWindowRect(int(child_hwnd), ctypes.byref(parent_rect)):
            return fallback

        deltas = []
        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        cls_buf = ctypes.create_unicode_buffer(128)
        crect = wintypes.RECT()

        def _child_cb(ch_hwnd, _lp):
            try:
                user32.GetClassNameW(ch_hwnd, cls_buf, 128)
                cname = cls_buf.value
                if ('Chrome_RenderWidgetHostHWND' in cname or 'Intermediate D3D Window' in cname) and user32.GetWindowRect(ch_hwnd, ctypes.byref(crect)):
                    delta = int(crect.top - parent_rect.top)
                    if 20 <= delta <= int(round(68 * scale)):
                        deltas.append(delta)
            except Exception:
                pass
            return True

        cb = WNDENUMPROC(_child_cb)
        user32.EnumChildWindows(int(child_hwnd), cb, 0)
        return min(deltas) if deltas else fallback
    except Exception:
        return 34


def _set_window_owner(child_hwnd, owner_hwnd):
    """يربط نافذة المتصفح بالنافذة الرئيسية كـ Owned Top-Level Window بدون SetParent/WS_CHILD."""
    if os.name != 'nt' or not child_hwnd:
        return False
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        GWLP_HWNDPARENT = -8
        if hasattr(user32, 'SetWindowLongPtrW'):
            fn = user32.SetWindowLongPtrW
            try:
                fn.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
                fn.restype = ctypes.c_void_p
            except (AttributeError, TypeError):
                pass
            fn(int(child_hwnd), GWLP_HWNDPARENT, int(owner_hwnd or 0))
        else:
            user32.SetWindowLongW(int(child_hwnd), GWLP_HWNDPARENT, int(owner_hwnd or 0))
        return True
    except Exception:
        return False


def _get_host_screen_rect(host_hwnd, width=None, height=None, screen_x=None, screen_y=None):
    """يعيد إحداثيات وأبعاد إطار الاستضافة على الشاشة بوحدات Win32 الفعلية."""
    fallback_w = max(200, int(width or 900))
    fallback_h = max(200, int(height or 600))
    if screen_x is not None and screen_y is not None:
        return int(screen_x), int(screen_y), fallback_w, fallback_h
    if os.name == 'nt' and host_hwnd:
        try:
            import ctypes
            from ctypes import wintypes

            rect = wintypes.RECT()
            if ctypes.windll.user32.GetWindowRect(int(host_hwnd), ctypes.byref(rect)):
                w = max(200, int(rect.right - rect.left))
                h = max(200, int(rect.bottom - rect.top))
                return int(rect.left), int(rect.top), w, h
        except Exception:
            pass
    return int(screen_x or 0), int(screen_y or 0), fallback_w, fallback_h


def _get_chrome_frame_insets(child_hwnd):
    """يحسب هوامش الإطار غير العميل وشريط العنوان (يسار، أعلى، يمين، أسفل) لقصها بدقة البكسل."""
    if os.name != 'nt' or not child_hwnd:
        return (0, 34, 0, 0)
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        dpi = 96
        try:
            dpi = int(user32.GetDpiForWindow(int(child_hwnd)) or 96)
        except Exception:
            dpi = 96
        scale = max(1.0, dpi / 96.0)
        fallback_top = _get_chrome_titlebar_crop(child_hwnd)

        parent_rect = wintypes.RECT()
        if not user32.GetWindowRect(int(child_hwnd), ctypes.byref(parent_rect)):
            return (0, fallback_top, 0, 0)

        found = []
        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        cls_buf = ctypes.create_unicode_buffer(128)
        crect = wintypes.RECT()
        max_side = int(round(20 * scale))
        max_top = int(round(68 * scale))

        def _child_cb(ch_hwnd, _lp):
            try:
                user32.GetClassNameW(ch_hwnd, cls_buf, 128)
                if 'Chrome_RenderWidgetHostHWND' in cls_buf.value and user32.GetWindowRect(ch_hwnd, ctypes.byref(crect)):
                    left_c = max(0, int(crect.left - parent_rect.left))
                    top_c = int(crect.top - parent_rect.top)
                    right_c = max(0, int(parent_rect.right - crect.right))
                    bot_c = max(0, int(parent_rect.bottom - crect.bottom))
                    if 20 <= top_c <= max_top and left_c <= max_side and right_c <= max_side and bot_c <= max_side:
                        found.append((left_c, top_c, right_c, bot_c))
            except Exception:
                pass
            return True

        cb = WNDENUMPROC(_child_cb)
        user32.EnumChildWindows(int(child_hwnd), cb, 0)
        if found:
            return min(found, key=lambda item: item[1])
        return (0, fallback_top, 0, 0)
    except Exception:
        return (0, 34, 0, 0)


def _disable_window_rounded_corners(child_hwnd):
    """يعطّل زوايا Windows 11 الدائرية للنافذة المدمجة حتى تتطابق حوافها تمامًا مع إطار رصد."""
    if os.name != 'nt' or not child_hwnd:
        return False
    try:
        import ctypes

        dwmapi = ctypes.windll.dwmapi
        DWMWA_WINDOW_CORNER_PREFERENCE = 33
        DWMWCP_DONOTROUND = ctypes.c_int(1)
        dwmapi.DwmSetWindowAttribute(
            int(child_hwnd),
            DWMWA_WINDOW_CORNER_PREFERENCE,
            ctypes.byref(DWMWCP_DONOTROUND),
            ctypes.sizeof(DWMWCP_DONOTROUND),
        )
        return True
    except Exception:
        return False


def _apply_chrome_clip_region(child_hwnd, width, height, top_crop, left_crop=0):
    """يقص شريط عنوان المتصفح العلوي وهوامشه عبر SetWindowRgn دون حجب شريط أدوات رصد."""
    if os.name != 'nt' or not child_hwnd:
        return False
    try:
        import ctypes

        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        w = max(1, int(width))
        h = max(1, int(height))
        top_c = max(0, int(top_crop))
        left_c = max(0, int(left_crop))
        rgn = gdi32.CreateRectRgn(left_c, top_c, left_c + w, top_c + h)
        if not rgn:
            return False
        if not user32.SetWindowRgn(int(child_hwnd), rgn, True):
            gdi32.DeleteObject(rgn)
            return False
        return True
    except Exception:
        return False


def _focus_google_hub_window(child_hwnd):
    """ينقل التركيز الفعلي للنافذة المدمجة لتعمل الكتابة بالعربية والإنجليزية فورًا."""
    if os.name != 'nt' or not child_hwnd:
        return False
    try:
        import ctypes

        user32 = ctypes.windll.user32
        if not user32.IsWindow(int(child_hwnd)) or not user32.IsWindowVisible(int(child_hwnd)):
            return False
        user32.SetForegroundWindow(int(child_hwnd))
        return True
    except Exception:
        return False


def _embed_hwnd_into_frame(
    child_hwnd,
    host_hwnd,
    width=None,
    height=None,
    *,
    owner_hwnd=None,
    screen_x=None,
    screen_y=None,
    activate=False,
):
    """يعرض نافذة Chromium/Edge كـ Owned Borderless Top-Level فوق إطار Tk حتى يعمل الكيبورد بالكامل."""
    if os.name != 'nt' or not child_hwnd or not host_hwnd:
        return False
    try:
        import ctypes

        user32 = ctypes.windll.user32
        if not user32.IsWindow(int(child_hwnd)) or not user32.IsWindow(int(host_hwnd)):
            return False

        GWL_STYLE = -16
        GWL_EXSTYLE = -20
        GA_ROOT = 2
        WS_CAPTION = 0x00C00000
        WS_THICKFRAME = 0x00040000
        WS_MINIMIZEBOX = 0x00020000
        WS_MAXIMIZEBOX = 0x00010000
        WS_SYSMENU = 0x00080000
        WS_POPUP = 0x80000000
        WS_CHILD = 0x40000000
        WS_VISIBLE = 0x10000000
        WS_EX_APPWINDOW = 0x00040000
        WS_EX_TOOLWINDOW = 0x00000080
        WS_EX_NOACTIVATE = 0x08000000
        WS_EX_NOREDIRECTIONBITMAP = 0x00200000
        SWP_NOZORDER = 0x0004
        SWP_NOACTIVATE = 0x0010
        SWP_FRAMECHANGED = 0x0020
        SWP_SHOWWINDOW = 0x0040

        resolved_owner = int(owner_hwnd or 0)
        if not resolved_owner:
            try:
                resolved_owner = int(user32.GetAncestor(int(host_hwnd), GA_ROOT) or host_hwnd)
            except Exception:
                resolved_owner = int(host_hwnd)

        # عدم استخدام SetParent/WS_CHILD لأن تضمين Chromium عبر العمليات كـ WS_CHILD
        # يمنع وصول WM_ACTIVATE وWM_SETFOCUS فيتوقف الكيبورد تمامًا داخل Calendar/Tasks/Keep.
        style = user32.GetWindowLongW(int(child_hwnd), GWL_STYLE)
        if style & WS_CHILD:
            try:
                user32.SetParent(int(child_hwnd), 0)
            except Exception:
                pass
        style &= ~(WS_CAPTION | WS_THICKFRAME | WS_MINIMIZEBOX | WS_MAXIMIZEBOX | WS_SYSMENU | WS_CHILD)
        style |= (WS_POPUP | WS_VISIBLE)
        user32.SetWindowLongW(int(child_hwnd), GWL_STYLE, style)

        ex_style = user32.GetWindowLongW(int(child_hwnd), GWL_EXSTYLE)
        has_direct_comp = bool(ex_style & WS_EX_NOREDIRECTIONBITMAP)
        ex_style = (ex_style & ~(WS_EX_APPWINDOW | WS_EX_NOACTIVATE)) | WS_EX_TOOLWINDOW
        user32.SetWindowLongW(int(child_hwnd), GWL_EXSTYLE, ex_style)

        _set_window_owner(int(child_hwnd), resolved_owner)
        _disable_window_rounded_corners(int(child_hwnd))

        rx, ry, w, h = _get_host_screen_rect(
            host_hwnd,
            width=width,
            height=height,
            screen_x=screen_x,
            screen_y=screen_y,
        )
        swp_flags = SWP_NOZORDER | SWP_FRAMECHANGED | SWP_SHOWWINDOW
        if not activate:
            swp_flags |= SWP_NOACTIVATE

        # عند تعطيل DirectComposition (--disable-direct-composition --disable-gpu-compositing)
        # يختفي WS_EX_NOREDIRECTIONBITMAP ويطبّق Windows 11 قص SetWindowRgn بدقة البكسل
        # بصريًا وللنقر بالماوس، فيختفي شريط العنوان الأزرق (- □ ×) نهائيًا دون حجب شريط رصد.
        clipped = False
        if not has_direct_comp:
            left_c, top_c, right_c, bot_c = _get_chrome_frame_insets(int(child_hwnd))
            if top_c > 0:
                user32.SetWindowPos(
                    int(child_hwnd),
                    0,
                    rx - left_c,
                    ry - top_c,
                    w + left_c + right_c,
                    h + top_c + bot_c,
                    swp_flags,
                )
                clipped = _apply_chrome_clip_region(
                    int(child_hwnd),
                    w,
                    h,
                    top_c,
                    left_crop=left_c,
                )
        if not clipped:
            try:
                user32.SetWindowRgn(int(child_hwnd), 0, True)
            except Exception:
                pass
            user32.SetWindowPos(int(child_hwnd), 0, rx, ry, w, h, swp_flags)
        if activate:
            _focus_google_hub_window(child_hwnd)
        return True
    except Exception:
        return False


class GoogleHubMixin:
    """واجهة مدمجة لـ Google Calendar وGoogle Tasks وGoogle Keep بدل التقويم والمهام المحليين."""

    def _ensure_google_hub_root_bindings(self):
        """يربط أحداث تحريك/تغيير حجم/تصغير النافذة الرئيسية لتزامن نافذة Google المدمجة."""
        if getattr(self, '_google_hub_root_bound', False):
            return
        self._google_hub_root_bound = True
        try:
            self.bind('<Configure>', self._on_google_hub_root_configure, add='+')
            self.bind('<Unmap>', self._on_google_hub_root_unmap, add='+')
        except Exception:
            pass

    def _on_google_hub_root_configure(self, event=None):
        if event is not None and getattr(event, 'widget', None) is not self:
            return
        host = getattr(self, 'google_host', None)
        if host is None:
            return
        try:
            if not host.winfo_exists():
                return
        except Exception:
            return
        self._sync_active_google_hub_window(activate=False)

    def _on_google_hub_root_unmap(self, event=None):
        if event is not None and getattr(event, 'widget', None) is not self:
            return
        try:
            if self.state() in ('iconic', 'withdrawn'):
                self._hide_google_hub_windows()
        except Exception:
            self._hide_google_hub_windows()

    def _hide_google_hub_windows(self):
        """يُخفي نوافذ Google المدمجة عند التنقل أو التصغير دون إغلاقها للتبديل الفوري."""
        hwnds = getattr(self, '_google_hub_hwnds', None)
        if not hwnds or os.name != 'nt':
            return
        try:
            user32 = ctypes.windll.user32
            SW_HIDE = 0
            for tab_key, hwnd in list(hwnds.items()):
                try:
                    if hwnd and user32.IsWindow(int(hwnd)):
                        user32.ShowWindow(int(hwnd), SW_HIDE)
                    else:
                        hwnds.pop(tab_key, None)
                except Exception:
                    pass
        except Exception:
            pass

    def _close_google_hub_windows(self):
        """يغلق جميع نوافذ Google المدمجة عند إغلاق البرنامج."""
        hwnds = getattr(self, '_google_hub_hwnds', None)
        if not hwnds:
            return
        if os.name == 'nt':
            try:
                user32 = ctypes.windll.user32
                WM_CLOSE = 0x0010
                for hwnd in list(hwnds.values()):
                    try:
                        if hwnd and user32.IsWindow(int(hwnd)):
                            user32.PostMessageW(int(hwnd), WM_CLOSE, 0, 0)
                    except Exception:
                        pass
            except Exception:
                pass
        hwnds.clear()

    def _sync_active_google_hub_window(self, _event=None, *, activate=False):
        """يزامن موضع وحجم ومالك نافذة Google النشطة مع إطار google_host."""
        host = getattr(self, 'google_host', None)
        active = getattr(self, '_google_hub_active_tab', None)
        hwnd = getattr(self, '_google_hub_hwnds', {}).get(active)
        if not host or not hwnd or os.name != 'nt':
            return False
        try:
            if not host.winfo_exists():
                return False
            try:
                if self.state() in ('iconic', 'withdrawn') or not host.winfo_viewable():
                    ctypes.windll.user32.ShowWindow(int(hwnd), 0)
                    return False
            except Exception:
                pass
            host.update_idletasks()
            user32 = ctypes.windll.user32
            if not user32.IsWindow(int(hwnd)):
                return False
            return _embed_hwnd_into_frame(
                hwnd,
                host.winfo_id(),
                host.winfo_width(),
                host.winfo_height(),
                activate=activate,
            )
        except Exception:
            return False

    def _resize_active_google_hub(self, _event=None):
        self._sync_active_google_hub_window(_event, activate=False)

    def reveal_in_rasd(self, target_path):
        """يفتح مجلدًا أو ملفًا محددًا مباشرةً داخل مستكشف برنامج رصد ويحدده للمعاينة."""
        try:
            from storage import resolve_project_root
            p = Path(target_path).resolve()
            log_root = resolve_project_root().resolve()
            if not p.exists() or not p.is_relative_to(log_root):
                if p.exists():
                    os.startfile(str(p))
                return False
            rel_parts = p.relative_to(log_root).parts
            if not rel_parts:
                if hasattr(self, 'show_home'):
                    self.show_home()
                return True
            proj_dir = log_root / rel_parts[0]
            self._hide_google_hub_windows()
            if hasattr(self, 'open_project'):
                self.open_project(proj_dir)
            self.mode = 'folder'
            self.view_mode = 'files'
            self.folder_group = 'الكل'
            self.discipline = 'الكل'
            target_dir = p if p.is_dir() else p.parent
            if target_dir.is_dir():
                self.current = target_dir
            if hasattr(self, 'refresh_directory'):
                self.refresh_directory()
            if p.is_file():
                def _pick():
                    tree = getattr(self, 'file_tree', None)
                    if not tree or not tree.winfo_exists():
                        return
                    target_norm = os.path.normcase(str(p))
                    match_iid = None
                    if tree.exists(str(p)):
                        match_iid = str(p)
                    else:
                        for iid in tree.get_children(''):
                            if os.path.normcase(str(iid)) == target_norm:
                                match_iid = iid
                                break
                    if match_iid:
                        tree.selection_set(match_iid)
                        tree.focus(match_iid)
                        tree.see(match_iid)
                        if hasattr(self, 'on_tree_selection'):
                            self.on_tree_selection(tree)
                self.after(140, _pick)
            return True
        except Exception:
            try:
                if Path(target_path).exists():
                    os.startfile(str(target_path))
            except Exception:
                pass
            return False

    def _open_app_search_from_hub(self):
        """يفتح صفحة البحث الشامل الخاصة ببرنامج رصد مباشرةً."""
        if getattr(self, 'project', None) and getattr(self, 'root', None) and Path(self.root).is_dir():
            self.build_explorer()
            if hasattr(self, 'show_search_page'):
                self.after(70, self.show_search_page)
            return
        try:
            from storage import LOG
            if LOG and Path(LOG).is_dir():
                projs = sorted([d for d in Path(LOG).iterdir() if d.is_dir() and not d.name.startswith('.')], key=lambda d: d.name.casefold())
                if projs and hasattr(self, 'open_project'):
                    self.open_project(projs[0])
                    if hasattr(self, 'show_search_page'):
                        self.after(90, self.show_search_page)
                    return
        except Exception:
            pass
        if hasattr(self, 'show_home'):
            self.show_home()

    def _launch_or_show_google_tab(self, tab_key):
        host = getattr(self, 'google_host', None)
        if not host or not host.winfo_exists():
            return
        hwnds = getattr(self, '_google_hub_hwnds', None)
        if hwnds is None:
            hwnds = {}
            self._google_hub_hwnds = hwnds

        # إخفاء التبويبات الأخرى دون إغلاقها للتبديل الفوري
        if os.name == 'nt':
            user32 = ctypes.windll.user32
            for k, h in list(hwnds.items()):
                if k != tab_key and h and user32.IsWindow(int(h)):
                    try:
                        user32.ShowWindow(int(h), 0)
                    except Exception:
                        pass

        url = next((u for k, _lbl, u in GOOGLE_HUB_TABS if k == tab_key), GOOGLE_HUB_TABS[0][2])
        existing_hwnd = hwnds.get(tab_key)
        if existing_hwnd and os.name == 'nt' and ctypes.windll.user32.IsWindow(int(existing_hwnd)):
            host.update_idletasks()
            ok = self._sync_active_google_hub_window(activate=True)
            if ok:
                lbl = getattr(self, '_google_status_lbl', None)
                if lbl and lbl.winfo_exists():
                    lbl.configure(text='')
                return

        hwnds.pop(tab_key, None)
        browser = _find_chromium_browser()
        if browser is None or os.name != 'nt':
            lbl = getattr(self, '_google_status_lbl', None)
            if lbl and lbl.winfo_exists():
                lbl.configure(text=RLM + 'لم يتم العثور على Microsoft Edge أو Google Chrome لتضمينه، اضغط «فتح في المتصفح».')
            return

        lbl = getattr(self, '_google_status_lbl', None)
        if lbl and lbl.winfo_exists():
            tab_title = next((t for k, t, _u in GOOGLE_HUB_TABS if k == tab_key), tab_key)
            lbl.configure(text=RLM + f'جارٍ فتح {tab_title.strip()} داخل رصد... (يُحفظ تسجيل دخول Google تلقائيًا)')

        tok = getattr(self, '_google_launch_token', 0) + 1
        self._google_launch_token = tok
        profile_dir = _google_web_profile_dir()
        host.update_idletasks()
        init_w = max(950, int(host.winfo_width() or 1100))
        init_h = max(650, int(host.winfo_height() or 720))

        def _spawn_and_find():
            before = _enum_chrome_windows()
            cmd = [
                str(browser),
                f'--user-data-dir={profile_dir}',
                '--new-window',
                '--no-first-run',
                '--disable-background-mode',
                '--disable-direct-composition',
                '--disable-gpu-compositing',
                f'--app={url}',
                f'--window-size={init_w},{init_h}',
            ]
            flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
            try:
                subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)
            except Exception as err:
                def _err_ui():
                    if getattr(self, '_google_launch_token', 0) == tok and lbl and lbl.winfo_exists():
                        lbl.configure(text=f'تعذر تشغيل المتصفح المدمج: {str(err)[:100]}')
                try:
                    self.after(0, _err_ui)
                except Exception:
                    pass
                return

            new_hwnd = None
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                if getattr(self, '_google_launch_token', 0) != tok:
                    return
                after_set = _enum_chrome_windows()
                diff = sorted(after_set - before)
                if diff:
                    new_hwnd = diff[-1]
                    break
                time.sleep(0.15)

            def _attach():
                if getattr(self, '_google_launch_token', 0) != tok:
                    return
                if not host.winfo_exists() or getattr(self, '_google_hub_active_tab', None) != tab_key:
                    return
                if not new_hwnd:
                    if lbl and lbl.winfo_exists():
                        lbl.configure(text=RLM + 'فُتح في نافذة منفصلة أو استغرق وقتًا أطول، يمكنك استخدام «فتح في المتصفح».')
                    return
                hwnds[tab_key] = int(new_hwnd)
                host.update_idletasks()
                self._sync_active_google_hub_window(activate=True)
                try:
                    self.after(280, lambda: self._sync_active_google_hub_window(activate=False))
                except Exception:
                    pass
                if lbl and lbl.winfo_exists():
                    lbl.configure(text='')

            try:
                self.after(0, _attach)
            except Exception:
                pass

        threading.Thread(target=_spawn_and_find, name=f'rasd-google-{tab_key}', daemon=True).start()

    def show_google_hub(self, tab='calendar'):
        """يعرض مركز Google Workspace المدمج (Google Calendar وTasks وGoogle Keep) بكامل الشاشة."""
        valid_tabs = {k for k, _lbl, _u in GOOGLE_HUB_TABS}
        if tab not in valid_tabs:
            tab = 'calendar'

        if getattr(self, 'project', None) and getattr(self, 'root', None):
            prev = getattr(self, '_current_view', None)
            if prev and prev[0] != 'show_google_hub':
                self._google_hub_return_to = 'explorer'
            elif not getattr(self, '_google_hub_return_to', None):
                self._google_hub_return_to = 'explorer'
        else:
            self._google_hub_return_to = 'home'

        self.clear()
        self._ensure_google_hub_root_bindings()
        self._google_hub_active_tab = tab

        h = self.header('Google Workspace')
        ret = getattr(self, '_google_hub_return_to', 'home')
        if ret == 'explorer' and getattr(self, 'project', None) and getattr(self, 'root', None):
            ttk.Button(h, text=RLM + '← العودة للمشروع', command=self.build_explorer).pack(side='right', padx=10, pady=12)
        else:
            ttk.Button(h, text=RLM + '← المشاريع', command=self.show_home).pack(side='right', padx=10, pady=12)

        tbar = tk.Frame(self, bg=BG_HEADER, highlightbackground=BORDER_DIM, highlightthickness=1)
        tbar.pack(fill='x', padx=8, pady=(6, 2))

        self._google_tab_btns = {}
        for k, lbl, _url in GOOGLE_HUB_TABS:
            is_act = (k == tab)
            btn = tk.Button(
                tbar,
                text=RLM + lbl,
                command=lambda tk_k=k: self.show_google_hub(tk_k),
                bg=BG_SELECTED if is_act else BG_PANEL,
                fg=ACCENT_MATRIX if is_act else FG_PRIMARY,
                activebackground=BG_SELECTED,
                activeforeground=ACCENT_MATRIX,
                relief='solid',
                borderwidth=1,
                font=(TERM_FONT, 10, 'bold' if is_act else 'normal'),
                padx=14,
                pady=6,
                cursor='hand2',
            )
            btn.pack(side='right', padx=4, pady=6)
            self._google_tab_btns[k] = btn

        tk.Button(
            tbar,
            text=RLM + '🔍 البحث في البرنامج',
            command=self._open_app_search_from_hub,
            bg=BG_HEADER,
            fg=ACCENT_CYAN,
            activebackground=BG_SELECTED,
            relief='solid',
            borderwidth=1,
            font=(TERM_FONT, 9, 'bold'),
            padx=12,
            pady=6,
            cursor='hand2',
        ).pack(side='right', padx=(10, 4), pady=6)

        active_url = next((u for k, _lbl, u in GOOGLE_HUB_TABS if k == tab), GOOGLE_HUB_TABS[0][2])

        def _reload_tab():
            hwnd = getattr(self, '_google_hub_hwnds', {}).pop(tab, None)
            if hwnd and os.name == 'nt':
                try:
                    ctypes.windll.user32.PostMessageW(int(hwnd), 0x0010, 0, 0)
                except Exception:
                    pass
            self._launch_or_show_google_tab(tab)

        body = tk.Frame(self, bg=BG_VOID)
        body.pack(fill='both', expand=True, padx=8, pady=(2, 8))
        self._google_hub_body = body

        self.google_host = tk.Frame(body, bg=BG_VOID, highlightbackground=BORDER_DIM, highlightthickness=1)
        self.google_host.pack(fill='both', expand=True)
        self._google_status_lbl = tk.Label(
            self.google_host,
            text='',
            bg=BG_VOID,
            fg=ACCENT_CYAN,
            font=(TERM_FONT, 11, 'bold'),
        )
        self._google_status_lbl.place(relx=0.5, rely=0.48, anchor='center')
        self.google_host.bind('<Configure>', self._resize_active_google_hub)
        self.google_host.bind('<Unmap>', lambda _e: self._hide_google_hub_windows())

        tk.Button(
            tbar,
            text=RLM + '↗ فتح في المتصفح',
            command=lambda u=active_url: webbrowser.open(u),
            bg=BG_PANEL,
            fg=ACCENT_CYAN,
            activebackground=BG_SELECTED,
            relief='solid',
            borderwidth=1,
            font=(TERM_FONT, 9, 'bold'),
            padx=10,
            pady=5,
            cursor='hand2',
        ).pack(side='left', padx=(6, 4), pady=6)

        tk.Button(
            tbar,
            text=RLM + '🔄 إعادة تحميل',
            command=_reload_tab,
            bg=BG_PANEL,
            fg=FG_PRIMARY,
            activebackground=BG_SELECTED,
            relief='solid',
            borderwidth=1,
            font=(TERM_FONT, 9),
            padx=10,
            pady=5,
            cursor='hand2',
        ).pack(side='left', padx=4, pady=6)

        self.after(60, lambda: self._launch_or_show_google_tab(tab))

    def show_tasks(self, project=None):
        """يحوّل فتح المهام إلى Google Calendar (حيث تتوفر Google Tasks مدمجة بداخله)."""
        self.show_google_hub('calendar')

    def show_task_calendar(self, project=None, initial_date=None):
        """يحوّل فتح التقويم إلى Google Calendar المدمج."""
        self.show_google_hub('calendar')
