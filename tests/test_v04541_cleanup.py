import importlib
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
import explorer
import rasd_app
import storage
import sync_ops


class TestV04541Cleanup(unittest.TestCase):
    def test_legacy_tasks_calendar_modules_removed_and_app_initializes(self):
        legacy_files = [
            'tasks_actions.py',
            'tasks_calendar.py',
            'tasks_details.py',
            'tasks_list.py',
            'tasks_utils.py',
            'calendar_core.py',
            'calendar_dialog.py',
            'calendar_store.py',
            'tests/test_calendar_deep.py',
            'tests/ui_calendar_check.py',
        ]
        for rel in legacy_files:
            self.assertFalse((V45_DIR / rel).exists(), f'Legacy file still exists: {rel}')

        for mod_name in (
            'tasks_actions',
            'tasks_calendar',
            'tasks_details',
            'tasks_list',
            'tasks_utils',
            'calendar_core',
            'calendar_dialog',
            'calendar_store',
        ):
            with self.assertRaises(ModuleNotFoundError):
                importlib.import_module(mod_name)

        base_names = {c.__name__ for c in rasd_app.App.__mro__}
        self.assertNotIn('TasksUtilsMixin', base_names)
        self.assertNotIn('TasksListMixin', base_names)
        self.assertNotIn('TasksCalendarMixin', base_names)

        app = rasd_app.App()
        try:
            app.withdraw()
            app.update_idletasks()
            self.assertTrue(hasattr(app, '_route_mousewheel'))
            self.assertTrue(hasattr(app, 'show_google_hub'))
        finally:
            try:
                app.destroy()
            except Exception:
                pass

    def test_app_data_config_log_db_and_caches_stay_outside_log(self):
        app_dir = storage.APP_DATA_DIR.resolve()
        log_dir = storage.LOG.resolve()

        self.assertFalse(app_dir.is_relative_to(log_dir))
        self.assertEqual(storage.CONFIG_FILE.resolve(), (app_dir / 'config.json').resolve())
        self.assertEqual(storage.DB.resolve(), (app_dir / '.office_index.db').resolve())
        self.assertEqual(storage.COVERS_DIR.resolve(), (app_dir / '.project_covers').resolve())

        for cache_name in ('.preview_cache', '.everything_data', '.recycle_bin', 'bookmark_icons', 'relations_backup'):
            cdir = storage.app_cache_dir(cache_name).resolve()
            self.assertTrue(cdir.is_relative_to(app_dir))
            self.assertFalse(cdir.is_relative_to(log_dir))

        main_src = (V45_DIR / 'main.py').read_text(encoding='utf-8')
        self.assertIn("configure_perf(APP_DATA_DIR / 'rasd.log')", main_src)
        self.assertNotIn("configure_perf(LOG / 'rasd.log')", main_src)

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            root = Path(td)
            fake_log = root / 'Log'
            fake_app_data = root / 'RasdData'
            fake_log.mkdir(parents=True)
            (fake_log / 'rasd.log').write_text('line1\n', encoding='utf-8')
            (fake_log / 'rasd.log.1').write_text('line0\n', encoding='utf-8')

            with mock.patch.object(storage, 'LOG', fake_log), \
                 mock.patch.object(storage, 'APP_DATA_DIR', fake_app_data):
                storage._migrate_legacy_logs()

            self.assertFalse((fake_log / 'rasd.log').exists())
            self.assertFalse((fake_log / 'rasd.log.1').exists())
            self.assertTrue((fake_app_data / 'rasd.log').is_file())
            self.assertTrue((fake_app_data / 'rasd.log.1').is_file())

    def test_export_current_project_launches_selective_backup_without_dot_tasks(self):
        class _DummyExplorer(explorer.ExplorerMixin):
            def __init__(self, project):
                self.project = project
                self.called_with = None

            def _sync_export_flow(self, initial_project=None):
                self.called_with = initial_project

        dummy = _DummyExplorer('BridgeProject')
        dummy._export_current_project()
        self.assertEqual(dummy.called_with, 'BridgeProject')

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            root = Path(td)
            fake_log = root / 'Log'
            proj_dir = fake_log / 'BridgeProject'
            (proj_dir / 'Drawings').mkdir(parents=True)
            (proj_dir / 'Drawings' / 'plan.dxf').write_text('0\nEOF\n', encoding='utf-8')
            out_zip = root / 'BridgeProject_backup.zip'

            stats = sync_ops.run_export_archive(
                fake_log,
                selected_items=['BridgeProject'],
                save_path=out_zip,
                include_tags=True,
                include_relations=True,
            )

            self.assertEqual(stats['exported_files'], 2)
            self.assertFalse((proj_dir / '.tasks').exists())
            self.assertFalse((fake_log / '.tasks').exists())

            with zipfile.ZipFile(out_zip, 'r') as zf:
                names = zf.namelist()
            self.assertIn('BridgeProject/Drawings/plan.dxf', names)
            self.assertIn('BridgeProject/.rasd_meta/project_meta.json', names)
            self.assertFalse(any('/.tasks/' in n or n.endswith('/.tasks') for n in names))


if __name__ == '__main__':
    unittest.main()
