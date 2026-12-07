import ctypes
import sys
import tkinter as tk
import unittest
from pathlib import Path
from unittest import mock

V46_DIR = Path(__file__).resolve().parent.parent
TESTS_DIR = Path(__file__).resolve().parent
if str(V46_DIR) not in sys.path:
    sys.path.insert(0, str(V46_DIR))
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from _testhome import HOME as TEST_HOME  # noqa: E402,F401
import google_hub as gh
import rasd_app


class _FakeUser32:
    def __init__(self, initial_style=0x14CF0000, initial_exstyle=0x00040100, root_hwnd=9001, rgn_ok=1):
        self.styles = {1001: initial_style}
        self.exstyles = {1001: initial_exstyle}
        self.owners = {}
        self.root_hwnd = root_hwnd
        self.rgn_ok = rgn_ok
        self.set_parent_calls = []
        self.set_window_pos_calls = []
        self.set_window_rgn_calls = []
        self.show_window_calls = []
        self.foreground_calls = []
        self.visible = {1001: True}
        self.valid = {1001, 2002, root_hwnd}

    def IsWindow(self, hwnd):
        return int(hwnd) in self.valid

    def IsWindowVisible(self, hwnd):
        return bool(self.visible.get(int(hwnd), False))

    def GetAncestor(self, hwnd, flags):
        return self.root_hwnd

    def GetWindowLongW(self, hwnd, idx):
        if idx == -16:
            return self.styles.get(int(hwnd), 0)
        if idx == -20:
            return self.exstyles.get(int(hwnd), 0)
        return 0

    def SetWindowLongW(self, hwnd, idx, val):
        if idx == -16:
            self.styles[int(hwnd)] = int(val)
        elif idx == -20:
            self.exstyles[int(hwnd)] = int(val)
        elif idx == -8:
            self.owners[int(hwnd)] = int(val)
        return int(val)

    def SetWindowLongPtrW(self, hwnd, idx, val):
        if idx == -8:
            self.owners[int(hwnd)] = int(val)
        return int(val)

    def SetParent(self, child, parent):
        self.set_parent_calls.append((int(child), int(parent)))
        return int(parent)

    def GetWindowRect(self, hwnd, rect_ptr):
        rect = rect_ptr._obj
        rect.left = 140
        rect.top = 180
        rect.right = 1140
        rect.bottom = 780
        return 1

    def SetWindowPos(self, hwnd, after, x, y, w, h, flags):
        self.set_window_pos_calls.append((int(hwnd), int(after), int(x), int(y), int(w), int(h), int(flags)))
        return 1

    def SetWindowRgn(self, hwnd, rgn, redraw):
        self.set_window_rgn_calls.append((int(hwnd), int(rgn), bool(redraw)))
        return self.rgn_ok

    def ShowWindow(self, hwnd, cmd):
        self.show_window_calls.append((int(hwnd), int(cmd)))
        self.visible[int(hwnd)] = (int(cmd) != 0)
        return 1

    def SetForegroundWindow(self, hwnd):
        self.foreground_calls.append(int(hwnd))
        return 1


class _FakeGdi32:
    def __init__(self, rgn_handle=777):
        self.rgn_handle = rgn_handle
        self.create_calls = []
        self.deleted = []

    def CreateRectRgn(self, x1, y1, x2, y2):
        self.create_calls.append((int(x1), int(y1), int(x2), int(y2)))
        return self.rgn_handle

    def DeleteObject(self, obj):
        self.deleted.append(int(obj))
        return 1


class _FakeHubHost(gh.GoogleHubMixin, tk.Tk):
    def __init__(self):
        super().__init__()
        self.withdraw()
        self._google_hub_hwnds = {}
        self._google_hub_active_tab = None

    def clear(self):
        self._hide_google_hub_windows()
        for w in list(self.winfo_children()):
            w.destroy()

    def header(self, title_text, show_search=False):
        h = tk.Frame(self)
        h.pack(fill='x')
        return h

    def show_home(self):
        self.clear()


class TestGoogleHubKeyboardFix(unittest.TestCase):
    def test_embed_uses_owned_top_level_popup_never_ws_child_or_setparent(self):
        fake_u32 = _FakeUser32()
        fake_gdi = _FakeGdi32()
        with mock.patch.object(ctypes.windll, 'user32', fake_u32), \
             mock.patch.object(ctypes.windll, 'gdi32', fake_gdi), \
             mock.patch.object(gh, '_disable_window_rounded_corners', return_value=True), \
             mock.patch.object(gh, '_get_chrome_frame_insets', return_value=(7, 30, 7, 7)):
            ok = gh._embed_hwnd_into_frame(1001, 2002, 1000, 600, activate=True)

        self.assertTrue(ok)
        # Never calls SetParent(child, host) — avoids cross-process WS_CHILD focus/keyboard death
        self.assertEqual(fake_u32.set_parent_calls, [])
        style = fake_u32.styles[1001]
        self.assertTrue(style & 0x80000000)   # WS_POPUP set
        self.assertTrue(style & 0x10000000)   # WS_VISIBLE set
        self.assertFalse(style & 0x40000000)  # WS_CHILD cleared
        self.assertFalse(style & 0x00C00000)  # WS_CAPTION cleared

        exstyle = fake_u32.exstyles[1001]
        self.assertTrue(exstyle & 0x00000080)   # WS_EX_TOOLWINDOW set
        self.assertFalse(exstyle & 0x00040000)  # WS_EX_APPWINDOW cleared
        self.assertFalse(exstyle & 0x08000000)  # WS_EX_NOACTIVATE cleared

        # Owned by top-level Rasd HWND
        self.assertEqual(fake_u32.owners[1001], 9001)
        # Shifted by exact insets (-7, -30) and clipped via SetWindowRgn to (7, 30, 1007, 630)
        # so the visible & hit-testable surface is strictly (140, 180)-(1140, 780) with ZERO titlebar
        # and ZERO overlap over Rasd's top toolbar.
        self.assertEqual(len(fake_u32.set_window_pos_calls), 1)
        hwnd, _after, x, y, w, h, flags = fake_u32.set_window_pos_calls[0]
        self.assertEqual((hwnd, x, y, w, h), (1001, 133, 150, 1014, 637))
        self.assertFalse(flags & 0x0010)  # SWP_NOACTIVATE not set when activate=True
        self.assertEqual(fake_u32.foreground_calls, [1001])

        self.assertEqual(fake_gdi.create_calls, [(7, 30, 1007, 630)])
        self.assertEqual(fake_u32.set_window_rgn_calls, [(1001, 777, True)])
        self.assertEqual(fake_gdi.deleted, [])

    def test_embed_detaches_legacy_ws_child_and_falls_back_on_rgn_failure(self):
        fake_u32 = _FakeUser32(initial_style=0x40000000, rgn_ok=0)
        fake_gdi = _FakeGdi32(rgn_handle=888)
        with mock.patch.object(ctypes.windll, 'user32', fake_u32), \
             mock.patch.object(ctypes.windll, 'gdi32', fake_gdi), \
             mock.patch.object(gh, '_disable_window_rounded_corners', return_value=True), \
             mock.patch.object(gh, '_get_chrome_frame_insets', return_value=(7, 32, 7, 7)):
            ok = gh._embed_hwnd_into_frame(1001, 2002, 800, 500, activate=False)

        self.assertTrue(ok)
        self.assertEqual(fake_u32.set_parent_calls, [(1001, 0)])
        self.assertEqual(fake_u32.foreground_calls, [])
        # Failed SetWindowRgn must delete the created GDI region and fall back to strict (rx, ry, w, h)
        self.assertEqual(fake_gdi.deleted, [888])
        self.assertEqual(fake_u32.set_window_rgn_calls, [(1001, 888, True), (1001, 0, True)])
        hwnd, _after, x, y, w, h, flags = fake_u32.set_window_pos_calls[-1]
        self.assertEqual((hwnd, x, y, w, h), (1001, 140, 180, 1000, 600))
        self.assertTrue(flags & 0x0010)  # SWP_NOACTIVATE set

    def test_embed_never_overlaps_toolbar_if_direct_composition_exstyle_present(self):
        # WS_EX_NOREDIRECTIONBITMAP (0x00200000) ignores SetWindowRgn on Win11; must stay at y == ry
        fake_u32 = _FakeUser32(initial_exstyle=0x00200100)
        fake_gdi = _FakeGdi32()
        with mock.patch.object(ctypes.windll, 'user32', fake_u32), \
             mock.patch.object(ctypes.windll, 'gdi32', fake_gdi), \
             mock.patch.object(gh, '_disable_window_rounded_corners', return_value=True), \
             mock.patch.object(gh, '_get_chrome_frame_insets', return_value=(7, 30, 7, 7)):
            ok = gh._embed_hwnd_into_frame(1001, 2002, 1000, 600, activate=False)

        self.assertTrue(ok)
        self.assertEqual(fake_gdi.create_calls, [])
        self.assertEqual(fake_u32.set_window_rgn_calls, [(1001, 0, True)])
        hwnd, _after, x, y, w, h, _flags = fake_u32.set_window_pos_calls[0]
        self.assertEqual((hwnd, x, y, w, h), (1001, 140, 180, 1000, 600))

    def test_launch_command_disables_direct_composition_for_seamless_clip(self):
        app = _FakeHubHost()
        captured = {}

        class _ImmediateThread:
            def __init__(self, target, name=None, daemon=None):
                self._target = target

            def start(self):
                self._target()

        def _fake_popen(cmd, **kwargs):
            captured['cmd'] = list(cmd)
            raise RuntimeError('stop_after_capture')

        try:
            with mock.patch.object(app, '_launch_or_show_google_tab'):
                app.show_google_hub('keep')
            with mock.patch.object(gh, '_find_chromium_browser', return_value=Path(r'C:\Edge\msedge.exe')), \
                 mock.patch.object(gh, '_enum_chrome_windows', return_value=set()), \
                 mock.patch.object(gh.threading, 'Thread', _ImmediateThread), \
                 mock.patch.object(gh.subprocess, 'Popen', side_effect=_fake_popen):
                app._launch_or_show_google_tab('keep')
            cmd = captured.get('cmd', [])
            self.assertIn('--disable-direct-composition', cmd)
            self.assertIn('--disable-gpu-compositing', cmd)
            self.assertIn('--disable-background-mode', cmd)
            self.assertIn('--app=https://keep.google.com/', cmd)
        finally:
            app.destroy()

    def test_hide_google_hub_windows_hides_without_setparent(self):
        app = _FakeHubHost()
        fake_u32 = _FakeUser32()
        try:
            app._google_hub_hwnds = {'calendar': 1001}
            with mock.patch.object(ctypes.windll, 'user32', fake_u32):
                app._hide_google_hub_windows()
            self.assertEqual(fake_u32.show_window_calls, [(1001, 0)])
            self.assertEqual(fake_u32.set_parent_calls, [])
        finally:
            app.destroy()

    def test_sync_hides_when_withdrawn_and_activates_when_visible(self):
        app = _FakeHubHost()
        fake_u32 = _FakeUser32()
        try:
            with mock.patch.object(app, '_launch_or_show_google_tab'):
                app.show_google_hub('calendar')
            app._google_hub_hwnds = {'calendar': 1001}
            app.update_idletasks()

            # Withdrawn app must hide the owned Chrome window instead of showing it floating
            with mock.patch.object(ctypes.windll, 'user32', fake_u32):
                res = app._sync_active_google_hub_window(activate=True)
            self.assertFalse(res)
            self.assertIn((1001, 0), fake_u32.show_window_calls)

            # When visible, _sync_active_google_hub_window calls _embed_hwnd_into_frame with activate=True
            with mock.patch.object(app, 'state', return_value='normal'), \
                 mock.patch.object(app.google_host, 'winfo_viewable', return_value=True), \
                 mock.patch.object(ctypes.windll, 'user32', fake_u32), \
                 mock.patch.object(gh, '_embed_hwnd_into_frame', return_value=True) as embed_mock:
                res2 = app._sync_active_google_hub_window(activate=True)
            self.assertTrue(res2)
            embed_mock.assert_called_once()
            self.assertTrue(embed_mock.call_args.kwargs.get('activate'))
        finally:
            app.destroy()

    def test_rasd_app_minimize_and_frameless_restore_sync_google_hub(self):
        app = rasd_app.App()
        try:
            app.withdraw()
            with mock.patch.object(app, '_hide_google_hub_windows') as hide_mock, \
                 mock.patch.object(app, 'overrideredirect'), \
                 mock.patch.object(app, 'iconify'):
                app._minimize_window()
            hide_mock.assert_called_once()

            with mock.patch.object(app, 'overrideredirect'), \
                 mock.patch.object(app, 'after') as after_mock:
                app._apply_frameless_terminal_window()
            scheduled_fns = [call.args[1] for call in after_mock.call_args_list if len(call.args) >= 2]
            self.assertIn(app._sync_active_google_hub_window, scheduled_fns)
        finally:
            try:
                app.destroy()
            except Exception:
                pass


if __name__ == '__main__':
    unittest.main()
