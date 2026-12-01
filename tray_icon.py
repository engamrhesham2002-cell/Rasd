# Rasd - أيقونة شريط المهام (Windows System Tray) باستخدام Win32 API بدون مكتبات خارجية
import ctypes
from ctypes import wintypes
import os
import threading
from pathlib import Path

WM_DESTROY = 0x0002
WM_COMMAND = 0x0111
WM_USER = 0x0400
WM_TRAYICON = WM_USER + 42
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002

NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
LR_DEFAULTSIZE = 0x00000040
IDI_APPLICATION = 32512

MF_STRING = 0x00000000
MF_SEPARATOR = 0x00000800
TPM_LEFTALIGN = 0x0000
TPM_BOTTOMALIGN = 0x0020
TPM_RETURNCMD = 0x0100

CMD_RESTORE = 1001
CMD_EXIT = 1002

if os.name == 'nt':
    _LRESULT = getattr(wintypes, 'LRESULT', ctypes.c_ssize_t)
    _WNDPROCTYPE = ctypes.WINFUNCTYPE(_LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

    class _WNDCLASSW(ctypes.Structure):
        _fields_ = [
            ('style', wintypes.UINT),
            ('lpfnWndProc', _WNDPROCTYPE),
            ('cbClsExtra', ctypes.c_int),
            ('cbWndExtra', ctypes.c_int),
            ('hInstance', wintypes.HINSTANCE),
            ('hIcon', wintypes.HICON),
            ('hCursor', wintypes.HANDLE),
            ('hbrBackground', wintypes.HBRUSH),
            ('lpszMenuName', wintypes.LPCWSTR),
            ('lpszClassName', wintypes.LPCWSTR),
        ]

    class _NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ('cbSize', wintypes.DWORD),
            ('hWnd', wintypes.HWND),
            ('uID', wintypes.UINT),
            ('uFlags', wintypes.UINT),
            ('uCallbackMessage', wintypes.UINT),
            ('hIcon', wintypes.HICON),
            ('szTip', wintypes.WCHAR * 128),
        ]

    class _POINT(ctypes.Structure):
        _fields_ = [('x', wintypes.LONG), ('y', wintypes.LONG)]


class RasdTrayIcon:
    """أيقونة شريط المهام الأصلية على ويندوز مع قائمة كليك يمين لفتح البرنامج أو الإغلاق التام."""

    def __init__(self, icon_path, tooltip='Rasd — رصد (يعمل في الخلفية)', on_restore=None, on_exit=None,
                 restore_label='فتح رصد — Open Rasd', exit_label='إغلاق تام — Exit'):
        self.icon_path = Path(icon_path) if icon_path else None
        self.tooltip = str(tooltip or 'Rasd')[:120]
        self.on_restore = on_restore
        self.on_exit = on_exit
        self.restore_label = str(restore_label)
        self.exit_label = str(exit_label)
        self._thread = None
        self._hwnd = None
        self._hicon = None
        self._nid = None
        self._running = False
        self._class_name = f'RasdTrayWnd_{id(self)}'
        self._wndproc_ref = None

    @property
    def is_running(self):
        return bool(self._running)

    def start(self):
        if os.name != 'nt' or self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._run_loop, name='rasd-tray', daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False
        if os.name != 'nt':
            return
        hwnd = self._hwnd
        if hwnd:
            try:
                user32 = ctypes.windll.user32
                user32.PostMessageW(hwnd, WM_DESTROY, 0, 0)
            except Exception:
                pass

    def _remove_icon(self):
        if self._nid is not None:
            try:
                ctypes.windll.shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid))
            except Exception:
                pass
            self._nid = None
        if self._hicon:
            try:
                ctypes.windll.user32.DestroyIcon(self._hicon)
            except Exception:
                pass
            self._hicon = None

    def _show_context_menu(self, hwnd):
        user32 = ctypes.windll.user32
        hmenu = user32.CreatePopupMenu()
        if not hmenu:
            return
        try:
            user32.AppendMenuW(hmenu, MF_STRING, CMD_RESTORE, self.restore_label)
            user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
            user32.AppendMenuW(hmenu, MF_STRING, CMD_EXIT, self.exit_label)
            pt = _POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            user32.SetForegroundWindow(hwnd)
            cmd = user32.TrackPopupMenu(
                hmenu,
                TPM_LEFTALIGN | TPM_BOTTOMALIGN | TPM_RETURNCMD,
                pt.x,
                pt.y,
                0,
                hwnd,
                None,
            )
            user32.PostMessageW(hwnd, 0, 0, 0)
            if cmd == CMD_RESTORE and self.on_restore:
                self.on_restore()
            elif cmd == CMD_EXIT and self.on_exit:
                self.on_exit()
        finally:
            user32.DestroyMenu(hmenu)

    def _run_loop(self):
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        shell32 = ctypes.windll.shell32

        user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.DefWindowProcW.restype = _LRESULT

        def _wndproc(hwnd, msg, wparam, lparam):
            if msg == WM_TRAYICON:
                ev = lparam & 0xFFFF
                if ev in (WM_LBUTTONDBLCLK, WM_LBUTTONUP):
                    if self.on_restore:
                        self.on_restore()
                elif ev == WM_RBUTTONUP:
                    self._show_context_menu(hwnd)
                return 0
            if msg == WM_DESTROY:
                self._remove_icon()
                user32.PostQuitMessage(0)
                return 0
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._wndproc_ref = _WNDPROCTYPE(_wndproc)
        hinst = kernel32.GetModuleHandleW(None)

        wc = _WNDCLASSW()
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinst
        wc.lpszClassName = self._class_name
        user32.RegisterClassW(ctypes.byref(wc))

        hwnd = user32.CreateWindowExW(0, self._class_name, 'RasdTray', 0, 0, 0, 0, 0, 0, 0, hinst, None)
        if not hwnd:
            self._running = False
            return
        self._hwnd = hwnd

        hicon = None
        if self.icon_path and self.icon_path.is_file():
            hicon = user32.LoadImageW(None, str(self.icon_path), IMAGE_ICON, 16, 16, LR_LOADFROMFILE)
        if not hicon:
            hicon = user32.LoadIconW(None, IDI_APPLICATION)
        self._hicon = hicon

        nid = _NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAYICON
        nid.hIcon = hicon
        nid.szTip = self.tooltip
        self._nid = nid
        shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))

        msg = wintypes.MSG()
        while self._running and user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

        self._remove_icon()
        try:
            user32.DestroyWindow(hwnd)
            user32.UnregisterClassW(self._class_name, hinst)
        except Exception:
            pass
        self._hwnd = None
        self._running = False
