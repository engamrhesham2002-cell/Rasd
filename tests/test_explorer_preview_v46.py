import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

V46_DIR = Path(__file__).resolve().parent.parent
TESTS_DIR = Path(__file__).resolve().parent
if str(V46_DIR) not in sys.path:
    sys.path.insert(0, str(V46_DIR))
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from _testhome import HOME as TEST_HOME  # noqa: E402, F401
import preview
import rasd_app


def _walk_widgets(widget):
    out = [widget]
    for child in widget.winfo_children():
        out.extend(_walk_widgets(child))
    return out


def _pump_tk(root, seconds=0.18):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        root.update()
        time.sleep(0.01)
    root.update()


class TestExplorerPreviewPolishV46(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.proj_root = Path(cls._tmp.name) / 'DemoProject'
        cls.proj_root.mkdir(parents=True, exist_ok=True)
        (cls.proj_root / 'sub').mkdir()
        Image.new('RGB', (1200, 900), (20, 80, 140)).save(cls.proj_root / 'sample.png')

        cls.app = rasd_app.App()
        cls.app.geometry('1180x740+40+40')

    @classmethod
    def tearDownClass(cls):
        try:
            cls.app.destroy()
        except Exception:
            pass
        cls._tmp.cleanup()

    def setUp(self):
        self.app.project = 'DemoProject'
        self.app.root = self.proj_root
        self.app.current = self.proj_root
        self.app.build_explorer()
        self.app.update_idletasks()
        self.app.update()

    def test_explorer_toolbar_has_no_nav_buttons_and_safe_guards(self):
        toolbar = self.app.explorer_toolbar
        self.assertTrue(toolbar.winfo_exists())

        forbidden_symbols = {'←', '→', '↑', '↻'}
        found_forbidden = []
        for w in _walk_widgets(toolbar):
            try:
                txt = str(w.cget('text')).strip()
            except Exception:
                txt = ''
            if txt in forbidden_symbols:
                found_forbidden.append((w, txt))

        self.assertEqual(found_forbidden, [], f'Removed nav buttons still present: {found_forbidden}')
        self.assertEqual(getattr(self.app, 'nav_buttons', None), [])

        # Breadcrumb bar should be the leftmost child packed in toolbar (no empty nav wrapper)
        toolbar_children = toolbar.winfo_children()
        self.assertIs(toolbar_children[0], self.app.breadcrumb_bar)

        # Compatibility guards & underlying navigation methods still work safely
        self.app.update_nav_buttons()
        for method_name in ('go_back', 'go_forward', 'go_up', 'rescan'):
            self.assertTrue(callable(getattr(self.app, method_name, None)))

    def test_preview_refits_automatically_on_pane_resize(self):
        # Mount preview pane inside a dedicated resizable container so we can resize deterministically
        host = rasd_app.tk.Frame(self.app, width=300, height=440, bg='#0D1219')
        self.addCleanup(lambda: host.destroy() if host.winfo_exists() else None)
        host.place(x=10, y=10, width=300, height=440)
        host.pack_propagate(False)
        self.app._build_preview_pane(host)
        self.app.update_idletasks()
        self.app.update()

        img = Image.new('RGB', (1000, 750), (30, 120, 90))
        self.app.preview_current_path = str(self.proj_root / 'sample.png')
        self.app.preview_zoom = 1.0
        self.app.render_preview(img, 'Sample Image')
        self.app.update()

        narrow_w = self.app.preview_photo.width()
        self.assertGreater(narrow_w, 100)
        self.assertLessEqual(narrow_w, 300)

        # Widen preview pane (simulating dragging divider left or widening window)
        host.place_configure(width=660, height=620)
        _pump_tk(self.app, seconds=0.22)

        wide_w = self.app.preview_photo.width()
        self.assertGreater(wide_w, narrow_w + 150, f'Expected preview to grow on widen: {narrow_w} -> {wide_w}')
        self.assertLessEqual(wide_w, 660)

        # Shrink preview pane back down
        host.place_configure(width=260, height=420)
        _pump_tk(self.app, seconds=0.22)

        shrunk_w = self.app.preview_photo.width()
        self.assertLess(shrunk_w, wide_w - 150, f'Expected preview to shrink on narrow: {wide_w} -> {shrunk_w}')
        self.assertLessEqual(shrunk_w, 260)

    def test_preview_refit_ignores_micro_resize_below_threshold(self):
        host = rasd_app.tk.Frame(self.app, width=400, height=460, bg='#0D1219')
        self.addCleanup(lambda: host.destroy() if host.winfo_exists() else None)
        host.place(x=10, y=10, width=400, height=460)
        host.pack_propagate(False)
        self.app._build_preview_pane(host)
        self.app.update()

        img = Image.new('RGB', (800, 600), (80, 40, 110))
        self.app.render_preview(img, 'Micro Test')
        _pump_tk(self.app, seconds=0.16)

        last_w, last_h = self.app._preview_last_rendered_size
        with mock.patch.object(self.app, 'paint_preview', wraps=self.app.paint_preview) as spy_paint:
            # Resize by only 4px (< PREVIEW_RESIZE_MIN_DELTA = 12)
            host.place_configure(width=404, height=464)
            _pump_tk(self.app, seconds=0.18)
            self.assertEqual(spy_paint.call_count, 0)

            # Resize by 80px (>= 12px) should trigger exactly one debounced repaint
            host.place_configure(width=484, height=464)
            _pump_tk(self.app, seconds=0.18)
            self.assertGreaterEqual(spy_paint.call_count, 1)
            new_w, _ = self.app._preview_last_rendered_size
            self.assertGreater(new_w, last_w + 50)

    def test_pdf_preview_refits_on_widen(self):
        try:
            import fitz
        except ImportError:
            self.skipTest('PyMuPDF (fitz) not installed')

        pdf_path = self.proj_root / 'sheet.pdf'
        doc = fitz.open()
        page = doc.new_page(width=595, height=842)
        page.insert_text((72, 120), 'Rasd v0.46 PDF Resize Test', fontsize=24)
        doc.save(str(pdf_path))
        doc.close()

        host = rasd_app.tk.Frame(self.app, width=280, height=420, bg='#0D1219')
        self.addCleanup(lambda: host.destroy() if host.winfo_exists() else None)
        host.place(x=10, y=10, width=280, height=420)
        host.pack_propagate(False)
        self.app._build_preview_pane(host)
        self.app.update()

        # Render initial lower-res PDF preview base
        small_pdf_img = Image.new('RGB', (320, 450), (245, 245, 245))
        self.app.preview_current_path = str(pdf_path)
        self.app.preview_page = 0
        self.app.preview_zoom = 1.0
        self.app.render_preview(small_pdf_img, 'PDF Page 1')
        self.app.update()

        initial_w = self.app.preview_photo.width()

        # Widen pane significantly so both refit and crisp PDF upgrade trigger
        host.place_configure(width=680, height=680)
        _pump_tk(self.app, seconds=0.45)

        widened_w = self.app.preview_photo.width()
        self.assertGreater(widened_w, initial_w + 100)

    def test_miller_on_preview_resized_callback_wired(self):
        self.assertTrue(callable(getattr(self.app.miller_view, 'on_preview_resized', None)))
        with mock.patch.object(self.app, 'schedule_preview_refit') as spy_sched:
            self.app.miller_view.on_preview_resized(520, 640)
            spy_sched.assert_called_once_with(width=520, height=640)


if __name__ == '__main__':
    unittest.main()
