import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

V45_DIR = Path(__file__).resolve().parent.parent
TESTS_DIR = Path(__file__).resolve().parent
if str(V45_DIR) not in sys.path:
    sys.path.insert(0, str(V45_DIR))
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from _testhome import HOME as TEST_HOME  # noqa: E402, F401
import i18n
import rasd_app
import relation_store
import search
import storage
import sync_ops
import workspace


class TestV04540AppDataAndMigration(unittest.TestCase):
    def test_app_data_dir_and_db_are_outside_log(self):
        app_dir = storage.APP_DATA_DIR.resolve()
        log_dir = storage.LOG.resolve()
        self.assertFalse(app_dir.is_relative_to(log_dir))
        self.assertEqual(storage.DB.resolve(), (app_dir / '.office_index.db').resolve())
        cache_dir = storage.app_cache_dir('v04540_probe')
        self.assertTrue(cache_dir.is_dir())
        self.assertEqual(cache_dir.resolve(), (app_dir / 'v04540_probe').resolve())
        shutil.rmtree(cache_dir, ignore_errors=True)

    def test_migrate_legacy_app_data_moves_db_and_caches(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            root = Path(td)
            fake_log = root / 'Log'
            fake_app_data = root / 'RasdData'
            fake_log.mkdir(parents=True)

            legacy_db = fake_log / '.office_index.db'
            c = sqlite3.connect(legacy_db)
            try:
                c.execute('CREATE TABLE project_covers(project TEXT, path TEXT)')
                c.execute('CREATE TABLE recycle_bin(project TEXT, original_path TEXT, bin_path TEXT)')
                cover_file = fake_log / '.project_covers' / 'p1.png'
                cover_file.parent.mkdir(parents=True, exist_ok=True)
                cover_file.write_bytes(b'PNG')
                bin_file = fake_log / '.recycle_bin' / 'p1' / 'old.txt'
                bin_file.parent.mkdir(parents=True, exist_ok=True)
                bin_file.write_text('old', encoding='utf-8')
                c.execute('INSERT INTO project_covers VALUES(?, ?)', ('p1', str(cover_file)))
                c.execute('INSERT INTO recycle_bin VALUES(?, ?, ?)', ('p1', 'x', str(bin_file)))
                c.commit()
            finally:
                c.close()

            (fake_log / '.preview_cache').mkdir(parents=True, exist_ok=True)
            (fake_log / '.preview_cache' / 'abc.png').write_bytes(b'123')
            (fake_log / '.everything_data').mkdir(parents=True, exist_ok=True)
            (fake_log / '.everything_data' / 'inst.ini').write_text('x=1', encoding='utf-8')

            new_db = fake_app_data / '.office_index.db'
            with mock.patch.object(storage, 'LOG', fake_log), \
                 mock.patch.object(storage, 'APP_DATA_DIR', fake_app_data), \
                 mock.patch.object(storage, 'DB', new_db):
                migrated = storage._migrate_legacy_app_data()

            self.assertTrue(migrated)
            self.assertTrue(new_db.is_file())
            self.assertFalse(legacy_db.exists())
            self.assertTrue((fake_app_data / '.preview_cache' / 'abc.png').is_file())
            self.assertTrue((fake_app_data / '.everything_data' / 'inst.ini').is_file())
            self.assertTrue((fake_app_data / '.project_covers' / 'p1.png').is_file())
            self.assertTrue((fake_app_data / '.recycle_bin' / 'p1' / 'old.txt').is_file())

            c2 = sqlite3.connect(new_db)
            try:
                cov = c2.execute('SELECT path FROM project_covers').fetchone()[0]
                rb = c2.execute('SELECT bin_path FROM recycle_bin').fetchone()[0]
            finally:
                c2.close()
            self.assertEqual(Path(cov).resolve(), (fake_app_data / '.project_covers' / 'p1.png').resolve())
            self.assertEqual(Path(rb).resolve(), (fake_app_data / '.recycle_bin' / 'p1' / 'old.txt').resolve())


class TestV04540RelationPersistence(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.log_dir = Path(self._tmp.name) / 'Log'
        self.proj = 'RelUpgradeProj'
        self.proj_dir = self.log_dir / self.proj
        self.proj_dir.mkdir(parents=True, exist_ok=True)
        self.f1 = self.proj_dir / 'Plan.dwg'
        self.f2 = self.proj_dir / 'BOQ.xlsx'
        self.f1.write_text('dwg', encoding='utf-8')
        self.f2.write_text('xlsx', encoding='utf-8')
        self._p_log = mock.patch.object(storage, 'LOG', self.log_dir)
        self._p_log.start()

    def tearDown(self):
        try:
            relation_store.clear_all_relations(self.proj)
        except Exception:
            pass
        try:
            snap = relation_store._snapshot_path(self.proj)
            snap.unlink(missing_ok=True)
        except Exception:
            pass
        self._p_log.stop()
        self._tmp.cleanup()

    def test_snapshot_persistence_and_automatic_recovery(self):
        tid = relation_store.create_tree(
            self.proj,
            'Main Tree',
            root_file_path=str(self.f1),
            linked_items=[{'file_path': str(self.f2), 'relation_type': 'اعتماد'}],
        )
        snap = relation_store._snapshot_path(self.proj)
        self.assertTrue(snap.is_file())
        data = json.loads(snap.read_text(encoding='utf-8'))
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]['tree_id'], tid)

        # Simulate DB row loss for relation tables while backup JSON remains
        with storage.connect() as c:
            c.execute('DELETE FROM relation_edges WHERE tree_id=?', (tid,))
            c.execute('DELETE FROM relation_nodes WHERE tree_id=?', (tid,))
            c.execute('DELETE FROM relation_trees WHERE tree_id=?', (tid,))

        # Case-insensitive project lookup should trigger automatic recovery
        trees = relation_store.list_trees(self.proj.lower())
        self.assertEqual(len(trees), 1)
        self.assertEqual(trees[0]['tree_id'], tid)
        full = relation_store.get_tree(tid)
        self.assertIsNotNone(full)
        self.assertEqual(len(full['nodes']), 2)
        self.assertEqual(len(full['edges']), 1)


class TestV04540SearchAndExplorerUI(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root_dir = Path(self._tmp.name)
        self.log_dir = self.root_dir / 'Log'
        self.proj = 'UIUpgradeProj'
        self.proj_dir = self.log_dir / self.proj
        self.proj_dir.mkdir(parents=True, exist_ok=True)

        # Create primary + rare extension files for Search & Explorer More (N) tests
        (self.proj_dir / 'Floor.dxf').write_text('0\nEOF\n', encoding='utf-8')
        (self.proj_dir / 'Spec.pdf').write_bytes(b'%PDF-1.4\n')
        (self.proj_dir / 'Cost.xlsx').write_bytes(b'PK\x03\x04')
        (self.proj_dir / 'Archive.zip').write_bytes(b'PK\x03\x04')
        (self.proj_dir / 'Backup.bak').write_text('bak', encoding='utf-8')
        (self.proj_dir / 'Survey.sdr').write_text('sdr', encoding='utf-8')

        # Populate files table so build_explorer / search_rows_sql see them immediately
        with storage.connect() as c:
            now = storage.stamp(1700000000)
            for fname in ('Floor.dxf', 'Spec.pdf', 'Cost.xlsx', 'Archive.zip', 'Backup.bak', 'Survey.sdr'):
                fp = self.proj_dir / fname
                c.execute(
                    'INSERT INTO files(path,project,rel,name,ext,size,mtime,last_open,indexed) VALUES(?,?,?,?,?,?,?,?,?)',
                    (str(fp.resolve()), self.proj, fname, fname, fp.suffix.lower(), fp.stat().st_size, 1700000000, '', now),
                )

        self._p_log = mock.patch.object(storage, 'LOG', self.log_dir)
        self._p_log.start()
        self.app = rasd_app.App()
        self.app.geometry('1280x780+32000+32000')
        self.app.withdraw()
        self.app.project = self.proj
        self.app.root = self.proj_dir
        self.app.current = self.proj_dir
        self.app.folder_group = 'الكل'
        self.app.project_group = 'الكل'

    def tearDown(self):
        try:
            i18n.set_language('ar')
        except Exception:
            pass
        try:
            with storage.connect() as c:
                c.execute('DELETE FROM files WHERE project=?', (self.proj,))
                c.execute('DELETE FROM project_search_state WHERE project=?', (self.proj,))
        except Exception:
            pass
        try:
            self.app.destroy()
        except Exception:
            pass
        self._p_log.stop()
        self._tmp.cleanup()

    def test_search_by_pills_ar_en_and_non_overlapping_type_pills(self):
        self.assertEqual(search.normalize_search_mode('الكل'), 'all')
        self.assertEqual(search.normalize_search_mode('All'), 'all')
        self.assertEqual(search.normalize_search_mode('اسم الملف'), 'name')
        self.assertEqual(search.normalize_search_mode('File name'), 'name')
        self.assertEqual(search.normalize_search_mode('الهاشتاج'), 'tag')
        self.assertEqual(search.normalize_search_mode('Tag'), 'tag')

        self.app.build_explorer()
        self.app.show_search_page()
        self.app.update_idletasks()

        self.assertEqual(set(self.app.search_mode_pills.keys()), {'all', 'name', 'path', 'ext', 'tag'})
        self.app.set_search_mode('name')
        self.assertEqual(search.normalize_search_mode(self.app.search_mode.get()), 'name')

        # Switch to English and ensure mode still resolves cleanly
        i18n.set_language('en')
        self.app.show_search_page()
        self.app.update_idletasks()
        self.assertEqual(self.app.search_mode_pills['name'].cget('text'), 'File name')
        self.app.set_search_mode('ext')
        self.assertEqual(search.normalize_search_mode(self.app.search_mode.get()), 'ext')

        # Verify horizontal type filter pills do not overlap each other
        self.app.deiconify()
        self.app.update_idletasks()
        pills = [w for w in self.app.search_type_controls.winfo_children() if w.winfo_ismapped()]
        self.assertGreaterEqual(len(pills), 2)
        xs = sorted((w.winfo_x(), w.winfo_x() + w.winfo_width()) for w in pills)
        for i in range(len(xs) - 1):
            self.assertLessEqual(xs[i][1], xs[i + 1][0] + 1)

    def test_explorer_more_button_popup_and_filtering(self):
        import explorer as _explorer
        with mock.patch.object(_explorer, 'LOG', self.log_dir):
            self.app.build_explorer()
            self.app.update_idletasks()
            btn = self.app._more_types_btn
            self.assertEqual(btn.winfo_class(), 'Button')
            self.assertTrue(btn.winfo_manager())
            self.assertIn('أخرى', btn.cget('text'))

            # Verify English localization of More (N) button
            i18n.set_language('en')
            self.app.build_explorer()
            self.app.update_idletasks()
            btn = self.app._more_types_btn
            self.assertIn('More (', btn.cget('text'))

            # Verify popup menu opens at button coordinates and filters rare extension
            with mock.patch.object(self.app._more_types_menu, 'tk_popup') as m_popup:
                self.app._popup_more_types_menu()
                m_popup.assert_called_once()
            self.assertGreaterEqual(self.app._more_types_menu.index('end'), 2)

            self.app._more_types_menu.invoke(0)
            self.app.update_idletasks()
            shown_names = [self.app.file_tree.item(iid, 'values')[0] for iid in self.app.file_tree.get_children()]
            self.assertEqual(len(shown_names), 1)
            self.assertFalse(any('Floor.dxf' in str(n) for n in shown_names))


class TestV04540BookmarksAndSync(unittest.TestCase):
    def test_windows_app_icon_extraction_and_caching(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            cache_dir = Path(td) / 'bookmark_icons'
            cache_dir.mkdir(parents=True, exist_ok=True)
            with mock.patch.object(workspace, '_bookmark_icon_cache_dir', return_value=cache_dir):
                img = workspace._extract_windows_app_icon(sys.executable)
                self.assertIsNotNone(img)
                self.assertEqual(img.size, (18, 18))
                self.assertEqual(img.mode, 'RGBA')
                cached_pngs = list(cache_dir.glob('*.png'))
                self.assertEqual(len(cached_pngs), 1)

                # Missing executable should fall back cleanly to None
                self.assertIsNone(workspace._extract_windows_app_icon(Path(td) / 'missing_app.exe'))

    def test_selective_export_inspect_and_smart_import_with_progress(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            root = Path(td)
            src_log = root / 'SrcLog'
            dst_log = root / 'DstLog'
            proj = src_log / 'ProjSync'
            (proj / 'SubA').mkdir(parents=True)
            (proj / 'SubB').mkdir(parents=True)
            (proj / 'SubA' / 'a1.txt').write_text('new_a1', encoding='utf-8')
            (proj / 'SubA' / 'a2.txt').write_text('skip_a2', encoding='utf-8')
            (proj / 'SubB' / 'b1.txt').write_text('b1', encoding='utf-8')

            zip_path = root / 'selective.zip'
            export_ticks = []
            exp_res = sync_ops.run_export_archive(
                src_log,
                selected_items=['ProjSync/SubA/a1.txt', 'ProjSync/SubB'],
                save_path=zip_path,
                include_tasks=False,
                include_tags=False,
                include_relations=False,
                progress_cb=lambda done, total, cur: export_ticks.append((done, total, cur)),
            )
            self.assertFalse(exp_res['cancelled'])
            self.assertEqual(exp_res['exported_files'], 2)
            self.assertTrue(export_ticks)
            self.assertEqual(export_ticks[-1][0], export_ticks[-1][1])

            with zipfile.ZipFile(zip_path, 'r') as zf:
                names = set(zf.namelist())
            self.assertIn('ProjSync/SubA/a1.txt', names)
            self.assertIn('ProjSync/SubB/b1.txt', names)
            self.assertNotIn('ProjSync/SubA/a2.txt', names)

            # Prepare destination with an older a1.txt and inspect conflict
            (dst_log / 'ProjSync' / 'SubA').mkdir(parents=True)
            old_a1 = dst_log / 'ProjSync' / 'SubA' / 'a1.txt'
            old_a1.write_text('old_a1', encoding='utf-8')
            os.utime(old_a1, (1000000, 1000000))

            inspected = sync_ops.inspect_sync_archive(zip_path, log_root=dst_log)
            self.assertIn('ProjSync', inspected['projects'])
            self.assertTrue(inspected['projects']['ProjSync']['exists'])
            self.assertEqual(inspected['total_files'], 2)

            import_ticks = []
            imp_res = sync_ops.run_import_archive(
                dst_log,
                zip_path,
                selected_items=['ProjSync/SubA/a1.txt'],
                mode='smart_merge',
                include_tasks=False,
                include_tags=False,
                include_relations=False,
                progress_cb=lambda done, total, cur: import_ticks.append((done, total, cur)),
            )
            self.assertFalse(imp_res['cancelled'])
            self.assertEqual(imp_res['extracted_files'], 1)
            self.assertEqual(old_a1.read_text(encoding='utf-8'), 'new_a1')
            self.assertFalse((dst_log / 'ProjSync' / 'SubB' / 'b1.txt').exists())
            self.assertTrue(import_ticks)


if __name__ == '__main__':
    unittest.main()
