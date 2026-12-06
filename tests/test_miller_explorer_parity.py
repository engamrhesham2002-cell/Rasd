import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

V46_DIR = Path(__file__).resolve().parent.parent
TESTS_DIR = Path(__file__).resolve().parent
if str(V46_DIR) not in sys.path:
    sys.path.insert(0, str(V46_DIR))
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from _testhome import HOME as TEST_HOME  # noqa: E402, F401
import rasd_app
import relation_store
from storage import connect


def _pump_tk(root, seconds=0.15):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        root.update()
        time.sleep(0.01)
    root.update()


class TestMillerExplorerParityV46(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.proj_root = (Path(cls._tmp.name).resolve()) / 'ParityProj'
        cls.proj_root.mkdir(parents=True, exist_ok=True)
        cls.sub_dir = cls.proj_root / 'SubFolder'
        cls.sub_dir.mkdir()
        cls.file_a = cls.proj_root / 'alpha.txt'
        cls.file_b = cls.proj_root / 'beta.txt'
        cls.sub_file_1 = cls.sub_dir / 'plan_1.pdf'
        cls.sub_file_2 = cls.sub_dir / 'plan_2.dwg'
        cls.file_a.write_text('alpha', encoding='utf-8')
        cls.file_b.write_text('beta', encoding='utf-8')
        cls.sub_file_1.write_bytes(b'%PDF-1.4\n')
        cls.sub_file_2.write_bytes(b'AC1027')

        cls.app = rasd_app.App()
        cls.app.geometry('1200x760+40+40')

    @classmethod
    def tearDownClass(cls):
        try:
            cls.app.destroy()
        except Exception:
            pass
        cls._tmp.cleanup()

    def setUp(self):
        self.app.project = 'ParityProj'
        self.app.root = self.proj_root
        self.app.current = self.proj_root
        self.app.mode = 'folder'
        self.app.view_mode = 'files'
        self.app.explorer_view_mode = 'columns'
        with connect() as c:
            c.execute('DELETE FROM files WHERE project=?', ('ParityProj',))
            for rel, ext in (
                ('alpha.txt', '.txt'),
                ('beta.txt', '.txt'),
                ('SubFolder/plan_1.pdf', '.pdf'),
                ('SubFolder/plan_2.dwg', '.dwg'),
            ):
                p = self.proj_root / rel
                c.execute(
                    'INSERT OR REPLACE INTO files(project, path, rel, name, ext, size, mtime) VALUES(?,?,?,?,?,?,?)',
                    ('ParityProj', str(p), rel, p.name, ext, p.stat().st_size, p.stat().st_mtime),
                )
            c.execute('DELETE FROM favorites WHERE project=?', ('ParityProj',))
            c.execute('DELETE FROM file_links')
        self.app.build_explorer()
        _pump_tk(self.app, 0.15)

    def test_short_column_mousewheel_does_not_overscroll(self):
        mv = self.app.miller_view
        col = mv.columns[0]
        _pump_tk(self.app, 0.1)
        col._on_mousewheel(SimpleNamespace(delta=-120))
        col._on_mousewheel(SimpleNamespace(delta=-120))
        _pump_tk(self.app, 0.05)
        y0, y1 = col.canvas.yview()
        self.assertEqual(y0, 0.0)
        self.assertGreaterEqual(y1, 0.99)

    def test_linked_file_shows_link_badge_in_miller_column(self):
        relation_store.link_files_from_explorer('ParityProj', self.file_a, [self.sub_file_1])
        entries = self.app._miller_list_dir(self.proj_root)
        by_name = {e.name: e for e in entries}
        self.assertEqual(by_name['alpha.txt'].badge, '🔗')
        self.assertEqual(by_name['beta.txt'].badge, '')

        self.app._refresh_miller_columns()
        _pump_tk(self.app, 0.08)
        col = self.app.miller_view.columns[0]
        alpha_idx = next(i for i, e in enumerate(col.get_visible_entries()) if e.name == 'alpha.txt')
        _, _, _, chev_lbl = col._row_widgets[alpha_idx]
        self.assertEqual(chev_lbl.cget('text'), '🔗')

    def test_clicking_column_updates_top_filter_bar_context(self):
        mv = self.app.miller_view
        col0 = mv.columns[0]
        sub_idx = next(i for i, e in enumerate(col0.get_visible_entries()) if e.name == 'SubFolder')
        mv._on_column_row_click(0, sub_idx)
        _pump_tk(self.app, 0.12)
        self.assertEqual(len(mv.columns), 2)

        # Click inside column 1 (SubFolder)
        mv._on_column_row_click(1, 0)
        _pump_tk(self.app, 0.12)
        self.assertEqual(self.app.current.resolve(), self.sub_dir.resolve())
        self.assertIn('SubFolder', self.app.filter_context.cget('text'))

        # Click back on column 0 header -> top bar switches back to root
        mv.focus_column(0)
        _pump_tk(self.app, 0.12)
        self.assertEqual(self.app.current.resolve(), self.proj_root.resolve())
        self.assertIn('ParityProj', self.app.filter_context.cget('text'))

    def test_miller_multiselect_and_toggle_favorite_parity(self):
        mv = self.app.miller_view
        col0 = mv.columns[0]
        idx_a = next(i for i, e in enumerate(col0.get_visible_entries()) if e.name == 'alpha.txt')
        idx_b = next(i for i, e in enumerate(col0.get_visible_entries()) if e.name == 'beta.txt')

        mv._on_column_row_click(0, idx_a)
        mv._on_column_row_click(0, idx_b, event=SimpleNamespace(state=0x4))  # Ctrl+Click
        _pump_tk(self.app, 0.08)

        sel = self.app.selected_paths()
        self.assertEqual({p.name for p in sel}, {'alpha.txt', 'beta.txt'})
        self.assertTrue(self.app.selection_bar.winfo_ismapped())

        self.app.toggle_favorite()
        _pump_tk(self.app, 0.08)
        self.assertTrue(self.app.is_favorite(self.file_a))
        self.assertTrue(self.app.is_favorite(self.file_b))
        entries = {e.name: e for e in mv.columns[0].get_visible_entries()}
        self.assertTrue(entries['alpha.txt'].is_favorite)
        self.assertTrue(entries['beta.txt'].is_favorite)


if __name__ == '__main__':
    unittest.main()
