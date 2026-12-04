import os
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
import openpyxl
import common
import rasd_app
import storage
from excel_preview import ExcelGridWidget


class TestExcelGridTagsAndFilters(unittest.TestCase):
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
                c.execute("DELETE FROM files WHERE project='ProjExcelTags'")
                c.execute("DELETE FROM file_tag_catalog WHERE project='ProjExcelTags'")
                c.execute("DELETE FROM tags WHERE lower(path) LIKE ?", (str(self.root_dir).lower() + '%',))
        except Exception:
            pass
        self._p_log.stop()
        try:
            self._tmp.cleanup()
        except Exception:
            pass

    def test_excel_preserves_row_numbers_merges_and_grid_interaction(self):
        xlsx_path = self.root_dir / 'boq.xlsx'
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = 'BOQ'
        # Row 1 empty, Row 2 merged header A2:C2, Row 5 has data
        ws['A2'] = 'Project Summary'
        ws.merge_cells('A2:C2')
        ws['A5'] = 'Item-01'
        ws['B5'] = 'Concrete Works'
        ws['C5'] = 1250
        wb.create_sheet('Specs')['A1'] = 'Grade 40'
        wb.save(xlsx_path)
        wb.close()

        app = rasd_app.App()
        try:
            app.withdraw()
            names, sheet_name, rows, start_row, total_rows, has_more, _note = app.read_spreadsheet_preview(xlsx_path, row_limit=50)
            self.assertEqual(names, ['BOQ', 'Specs'])
            self.assertEqual(sheet_name, 'BOQ')
            self.assertEqual(start_row, 1)
            self.assertEqual(total_rows, 5)
            self.assertFalse(has_more)
            # Row 2 (index 1) has Project Summary, Row 5 (index 4) has Concrete Works
            self.assertEqual(rows[1][0], 'Project Summary')
            self.assertEqual(rows[4][1], 'Concrete Works')

            gmeta = app._last_excel_grid_meta[(os.path.normcase(str(xlsx_path)), 'BOQ')]
            self.assertIn((2, 1, 2, 3), gmeta['merges'])

            selected_events = []
            grid = ExcelGridWidget(app, on_select=lambda a, v: selected_events.append((a, v)))
            grid.pack()
            grid.set_data(rows, start_row=start_row, max_col=3, merges=gmeta['merges'])
            app.update_idletasks()

            grid.select_cell(5, 2)
            self.assertEqual(grid.active_cell_address(), 'B5')
            self.assertEqual(grid.active_cell_value(), 'Concrete Works')
            self.assertEqual(selected_events[-1], ('B5', 'Concrete Works'))

            # Selecting inside merged range B2 resolves to top-left A2
            grid.select_cell(2, 2)
            self.assertEqual(grid.active_cell_address(), 'A2')
            self.assertEqual(grid.active_cell_value(), 'Project Summary')

            idx, tot = grid.find_text('Concrete', step=1)
            self.assertEqual((idx, tot), (1, 1))
            self.assertEqual(grid.active_cell_address(), 'B5')
        finally:
            try:
                app.destroy()
            except Exception:
                pass

    def test_folder_and_file_multi_tags_centered_dialogs_and_filter_bar(self):
        proj_dir = self.log_dir / 'ProjExcelTags'
        sub_a = proj_dir / 'FolderA'
        sub_b = proj_dir / 'FolderB'
        sub_a.mkdir(parents=True, exist_ok=True)
        sub_b.mkdir(parents=True, exist_ok=True)
        f_pdf = proj_dir / 'report.pdf'
        f_pdf.write_bytes(b'%PDF-1.4\n')
        f_zip = proj_dir / 'archive.zip'
        f_zip.write_bytes(b'PK\x05\x06' + b'\x00' * 18)

        with storage.connect() as c:
            now = storage.stamp(1700000000)
            c.execute(
                'INSERT INTO files(path,project,rel,name,ext,size,mtime,last_open,indexed) VALUES(?,?,?,?,?,?,?,?,?)',
                (str(f_pdf.resolve()), 'ProjExcelTags', 'report.pdf', 'report.pdf', '.pdf', 100, 1700000000, '', now),
            )
            c.execute(
                'INSERT INTO files(path,project,rel,name,ext,size,mtime,last_open,indexed) VALUES(?,?,?,?,?,?,?,?,?)',
                (str(f_zip.resolve()), 'ProjExcelTags', 'archive.zip', 'archive.zip', '.zip', 200, 1700000000, '', now),
            )
            c.executemany(
                'INSERT INTO tags(path, tag) VALUES(?, ?)',
                [
                    (str(sub_a.resolve()), '#structural'),
                    (str(sub_a.resolve()), '#approved'),
                    (str(f_pdf.resolve()), '#approved'),
                ],
            )
            c.executemany(
                'INSERT INTO file_tag_catalog(project, tag, created) VALUES(?, ?, ?)',
                [
                    ('ProjExcelTags', '#structural', now),
                    ('ProjExcelTags', '#approved', now),
                ],
            )

        app = rasd_app.App()
        try:
            app.geometry('1100x720+100+80')
            app.update_idletasks()
            app.withdraw()
            with mock.patch.object(storage, 'resolve_project_root', return_value=self.log_dir):
                app.project = 'ProjExcelTags'
                app.root = proj_dir
                app.current = proj_dir
                app.mode = 'folder'
                app.folder_group = 'الكل'
                app.project_group = 'الكل'
                app.build_explorer()
                app.update_idletasks()

                # Both folder and file tags appear in filter list
                vals = list(app.tag_filter_box.cget('values'))
                self.assertIn('#structural', vals)
                self.assertIn('#approved', vals)

                # Filter by folder-only tag #structural -> only FolderA remains visible
                app.apply_tag_filter('#structural')
                visible_names = [app.file_tree.item(iid, 'values')[0].strip() for iid in app.file_tree.get_children()]
                self.assertEqual(visible_names, ['FolderA'])

                # Reset filters restores all items
                app.reset_explorer_filters()
                all_names = [app.file_tree.item(iid, 'values')[0].strip() for iid in app.file_tree.get_children()]
                self.assertIn('FolderA', all_names)
                self.assertIn('FolderB', all_names)
                self.assertIn('report.pdf', all_names)

                # Selection bar enables Tag button for folders too
                app.file_tree.selection_set(str(sub_a.resolve()))
                app.update_selection_status(app.file_tree)
                self.assertEqual(app.selection_bar._btn_file_tag.winfo_manager(), 'pack')

                # Centered edit_tags & manage_file_tags dialogs do not open at (0, 0)
                app.edit_tags()
                app.update_idletasks()
                for w in list(app.winfo_children()):
                    if w.winfo_class() == 'Toplevel':
                        parts = w.geometry().split('+')
                        self.assertEqual(len(parts), 3)
                        self.assertGreater(int(parts[1]), 10)
                        self.assertGreater(int(parts[2]), 10)
                        w.destroy()

                app.manage_file_tags()
                app.update_idletasks()
                for w in list(app.winfo_children()):
                    if w.winfo_class() == 'Toplevel':
                        parts = w.geometry().split('+')
                        self.assertEqual(len(parts), 3)
                        self.assertGreater(int(parts[1]), 10)
                        self.assertGreater(int(parts[2]), 10)
                        w.destroy()
        finally:
            try:
                app.destroy()
            except Exception:
                pass


if __name__ == '__main__':
    unittest.main()
