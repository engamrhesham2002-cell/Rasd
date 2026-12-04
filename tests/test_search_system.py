import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

V45_DIR = Path(__file__).resolve().parent.parent
TESTS_DIR = Path(__file__).resolve().parent
if str(V45_DIR) not in sys.path:
    sys.path.insert(0, str(V45_DIR))
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from _testhome import HOME as TEST_HOME  # noqa: E402
import rasd_app
import storage


class TestSearchSystem(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root_dir = Path(self._tmp.name)
        self.log_dir = self.root_dir / 'Log'
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self._p_log = mock.patch.object(storage, 'LOG', self.log_dir)
        self._p_log.start()

    def tearDown(self):
        try:
            with storage.connect() as c:
                c.execute("DELETE FROM files WHERE project='ProjSearchTest'")
                c.execute("DELETE FROM tags WHERE lower(path) LIKE ?", (str(self.root_dir).lower() + '%',))
                c.execute("DELETE FROM project_search_state WHERE project='ProjSearchTest'")
                c.execute("DELETE FROM saved_searches WHERE project='ProjSearchTest'")
                c.execute("DELETE FROM search_history WHERE project='ProjSearchTest'")
        except Exception:
            pass
        self._p_log.stop()
        try:
            self._tmp.cleanup()
        except Exception:
            pass

    def test_search_bar_visibility_focus_sql_matching_and_hide(self):
        proj_dir = self.log_dir / 'ProjSearchTest'
        sub = proj_dir / 'Drawings'
        sub.mkdir(parents=True, exist_ok=True)
        f_dxf = sub / 'Layout_Ground.dxf'
        f_dxf.write_text('0\nEOF\n', encoding='utf-8')
        f_pdf = proj_dir / 'Specs_Final.pdf'
        f_pdf.write_bytes(b'%PDF-1.4\n')

        with storage.connect() as c:
            now = storage.stamp(1700000000)
            c.execute(
                'INSERT INTO files(path,project,rel,name,ext,size,mtime,last_open,indexed) VALUES(?,?,?,?,?,?,?,?,?)',
                (str(f_dxf.resolve()), 'ProjSearchTest', 'Drawings/Layout_Ground.dxf', 'Layout_Ground.dxf', '.dxf', 10, 1700000000, '', now),
            )
            c.execute(
                'INSERT INTO files(path,project,rel,name,ext,size,mtime,last_open,indexed) VALUES(?,?,?,?,?,?,?,?,?)',
                (str(f_pdf.resolve()), 'ProjSearchTest', 'Specs_Final.pdf', 'Specs_Final.pdf', '.pdf', 20, 1700000000, '', now),
            )
            c.execute(
                'INSERT INTO tags(path, tag) VALUES(?, ?)',
                (str(f_dxf.resolve()), '#structural'),
            )

        app = rasd_app.App()
        try:
            app.deiconify()
            app.geometry('1280x780+60+40')
            with mock.patch.object(storage, 'resolve_project_root', return_value=self.log_dir):
                app.project = 'ProjSearchTest'
                app.root = proj_dir
                app.current = proj_dir
                app.folder_group = 'الكل'
                app.project_group = 'الكل'
                app.build_explorer()
                app.update()

                # Open search page and verify prominent non-clipped search entry
                app.show_search_page()
                app.update()
                self.assertTrue(hasattr(app, '_search_entry'))
                self.assertTrue(app._search_entry.winfo_exists())
                self.assertGreater(app._search_entry.winfo_width(), 200)

                bar = app._search_entry.master.master
                for child in bar.winfo_children():
                    if child.winfo_class() == 'Button':
                        self.assertGreaterEqual(child.winfo_width(), child.winfo_reqwidth() - 2)

                # Clicking header search pill while search_page is open keeps same page
                sp_id = id(app.search_page)
                header_widgets = [w for w in app.winfo_children() if w.winfo_class() == 'Frame']
                for hw in header_widgets:
                    for sub_w in hw.winfo_children():
                        if sub_w.winfo_class() == 'Canvas':
                            sub_w.event_generate('<Button-1>')
                app.update_idletasks()
                self.assertEqual(id(app.search_page), sp_id)

                # SQL search works across name, extension, and #tag
                self.assertEqual([r['name'] for r in app.search_rows_sql('ProjSearchTest', 'Layout', 'الكل')], ['Layout_Ground.dxf'])
                self.assertEqual([r['name'] for r in app.search_rows_sql('ProjSearchTest', 'pdf', 'الامتداد')], ['Specs_Final.pdf'])
                self.assertEqual([r['name'] for r in app.search_rows_sql('ProjSearchTest', '#structural', 'الهاشتاج')], ['Layout_Ground.dxf'])

                # Hide search page returns cleanly to explorer_page
                app.hide_search_page()
                app.update_idletasks()
                self.assertFalse(app.search_page.winfo_exists())
                self.assertEqual(app.explorer_page.winfo_manager(), 'pack')
        finally:
            try:
                app.destroy()
            except Exception:
                pass


if __name__ == '__main__':
    unittest.main()
