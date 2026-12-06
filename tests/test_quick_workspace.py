import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

V46_DIR = Path(__file__).resolve().parent.parent
TESTS_DIR = Path(__file__).resolve().parent
if str(V46_DIR) not in sys.path:
    sys.path.insert(0, str(V46_DIR))
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from _testhome import HOME as TEST_HOME  # noqa: E402, F401
import i18n
import rasd_app
import settings_ui
import storage


def _collect_widget_texts(widget):
    texts = []
    try:
        txt = widget.cget('text')
        if txt:
            texts.append(str(txt))
    except Exception:
        pass
    try:
        for child in widget.winfo_children():
            texts.extend(_collect_widget_texts(child))
    except Exception:
        pass
    return texts


class TestQuickWorkspaceAndMillerSettings(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.root_dir = Path(cls._tmp.name)
        cls.log_dir = cls.root_dir / 'Log'
        cls.proj = 'QuickWsProj'
        cls.proj_dir = cls.log_dir / cls.proj
        cls.proj_dir.mkdir(parents=True, exist_ok=True)
        cls.cfg_file = cls.root_dir / 'config.json'

        cls._p_log = mock.patch.object(storage, 'LOG', cls.log_dir)
        cls._p_cfg = mock.patch.object(storage, 'CONFIG_FILE', cls.cfg_file)
        cls._p_log.start()
        cls._p_cfg.start()

        with storage.connect() as c:
            c.execute(
                'CREATE TABLE IF NOT EXISTS folder_specialty_catalog('
                'project TEXT, tag TEXT, created TEXT, PRIMARY KEY(project, tag))'
            )
            c.execute(
                'INSERT OR REPLACE INTO folder_specialty_catalog(project, tag, created) VALUES(?, ?, ?)',
                (cls.proj, 'معماري', '2026-01-01 00:00'),
            )
            c.execute(
                'INSERT OR REPLACE INTO folder_specialty_catalog(project, tag, created) VALUES(?, ?, ?)',
                (cls.proj, 'إنشائي', '2026-01-01 00:00'),
            )

        cls.app = rasd_app.App()
        cls.app.geometry('1280x780+32000+32000')
        cls.app.withdraw()

    @classmethod
    def tearDownClass(cls):
        try:
            i18n.set_language('ar')
        except Exception:
            pass
        try:
            with storage.connect() as c:
                c.execute('DELETE FROM folder_specialty_catalog WHERE project=?', (cls.proj,))
                for k in settings_ui.MILLER_DEFAULTS:
                    c.execute('DELETE FROM app_settings WHERE key=?', (k,))
        except Exception:
            pass
        for pool_name in ('preview_executor', 'cad_preview_executor', 'search_executor', 'update_executor'):
            pool = getattr(cls.app, pool_name, None)
            if pool is not None:
                try:
                    pool.shutdown(wait=False)
                except Exception:
                    pass
        try:
            cls.app._uninstall_win_space_hook()
        except Exception:
            pass
        try:
            cls.app.destroy()
        except Exception:
            pass
        cls._p_cfg.stop()
        cls._p_log.stop()
        cls._tmp.cleanup()

    def setUp(self):
        self.app.project = self.proj
        self.app.root = self.proj_dir
        self.app.current = self.proj_dir
        self.app.mode = 'folder'
        self.app.view_mode = 'files'
        self.app.miller_view = None
        if self.cfg_file.exists():
            self.cfg_file.unlink()
        with storage.connect() as c:
            for k in settings_ui.MILLER_DEFAULTS:
                c.execute('DELETE FROM app_settings WHERE key=?', (k,))
        self.app.cfg = settings_ui.load_miller_settings()

    def tearDown(self):
        try:
            win = getattr(self.app, '_quick_palette_win', None)
            if win is not None and win.winfo_exists():
                win.destroy()
            self.app._quick_palette_win = None
        except Exception:
            pass
        try:
            self.app.close_settings()
        except Exception:
            pass

    def test_open_quick_palette_renders_relocated_workspace_sections(self):
        self.app.open_quick_palette()
        self.app.update_idletasks()
        win = self.app._quick_palette_win
        self.assertIsNotNone(win)
        self.assertTrue(win.winfo_exists())

        all_texts = '\n'.join(_collect_widget_texts(win))
        # Header: // WORKSPACE + current project name + close button
        self.assertIn('// WORKSPACE', all_texts)
        self.assertIn(self.proj, all_texts)
        self.assertIn('×', all_texts)

        # Browse section (only Folder files; Project files removed)
        self.assertIn('التصفح', all_texts)
        self.assertIn('ملفات المجلدات', all_texts)
        self.assertNotIn('ملفات المشروع', all_texts)
        self.assertNotIn('project', win._workspace_buttons)
        self.assertIn('● ACTIVE', all_texts)

        # Quick access section
        self.assertIn('الوصول السريع', all_texts)
        for key in ('favorites', 'opened', 'added', 'changes', 'calendar', 'keep', 'relations', 'all_relations', 'recycle_bin'):
            self.assertIn(key, win._workspace_buttons)

        # Specialties section + add button
        self.assertIn('التخصصات', all_texts)
        self.assertIn('معماري', all_texts)
        self.assertIn('إنشائي', all_texts)
        self.assertIn('specialty:معماري', win._workspace_buttons)
        self.assertIn('specialties:add', win._workspace_buttons)

        # Footer / Project Actions
        self.assertIn('open_root', win._workspace_buttons)
        self.assertIn('export_project', win._workspace_buttons)
        self.assertIn('فتح مجلد المشروع', all_texts)
        self.assertIn('نسخة من المشروع', all_texts)

        # Toggle closed by calling open_quick_palette again
        self.app.open_quick_palette()
        self.assertIsNone(self.app._quick_palette_win)

    def test_workspace_active_mode_highlights_collection_or_folder(self):
        self.app.mode = 'folder'
        self.app.view_mode = 'favorites'
        self.assertEqual(self.app._active_workspace_key(), 'favorites')

        self.app.open_quick_palette()
        self.app.update_idletasks()
        win = self.app._quick_palette_win
        fav_row = win._workspace_buttons['favorites']
        folder_row = win._workspace_buttons['folder']
        self.assertIn('● ACTIVE', '\n'.join(_collect_widget_texts(fav_row)))
        self.assertNotIn('● ACTIVE', '\n'.join(_collect_widget_texts(folder_row)))

    def test_workspace_actions_rebuild_explorer_when_launched_from_non_explorer_screen(self):
        # Simulate being on Google Calendar / Keep / Relations where explorer_page is destroyed
        self.app.clear()
        self.app.update_idletasks()
        exp = getattr(self.app, 'explorer_page', None)
        self.assertTrue(exp is None or not exp.winfo_exists())

        # Triggering Favorites from Quick Workspace must rebuild Explorer and switch view_mode
        self.app.open_quick_palette()
        self.app.update_idletasks()
        win = self.app._quick_palette_win
        fav_idx = next(i for i, (_c, lbl, _fn) in enumerate(win._filtered) if 'المفضلة' in lbl)
        win._rows_frame.winfo_children()
        win._filtered[fav_idx][2]()
        self.app.update()
        self.assertTrue(self.app.explorer_page.winfo_exists())
        self.assertEqual(self.app.view_mode, 'favorites')

        # Simulate leaving Explorer again, then switching back to Folder files and Specialty
        self.app.clear()
        self.app.update_idletasks()
        self.app._run_in_explorer(self.app.show_folder_mode)
        self.app.update()
        self.assertTrue(self.app.explorer_page.winfo_exists())
        self.assertEqual(self.app.view_mode, 'files')
        self.assertEqual(self.app.mode, 'folder')

        self.app.clear()
        self.app.update_idletasks()
        self.app._run_in_explorer(lambda: self.app.show_specialty('معماري'))
        self.app.update()
        self.assertTrue(self.app.explorer_page.winfo_exists())
        self.assertEqual(self.app.view_mode, 'specialty')
        self.assertEqual(self.app.specialty_filter, 'معماري')

    def test_typing_filters_workspace_and_palette_commands(self):
        self.app.open_quick_palette()
        self.app.update_idletasks()
        win = self.app._quick_palette_win

        # Filter by specialty name
        win._qvar.set('معماري')
        self.app.update_idletasks()
        self.assertTrue(any('معماري' in label for _, label, _ in win._filtered))

        # Filter by quick palette global command (Settings)
        win._qvar.set('settings')
        self.app.update_idletasks()
        self.assertTrue(any('Settings' in label or 'الإعدادات' in label for _, label, _ in win._filtered))

        # Filter by workspace action (Project Backup)
        win._qvar.set('backup')
        self.app.update_idletasks()
        self.assertTrue(len(win._filtered) >= 1)

        # Clearing query restores structured Workspace Menu
        win._qvar.set('')
        self.app.update_idletasks()
        self.assertIn('folder', win._workspace_buttons)
        self.assertIn('export_project', win._workspace_buttons)

    def test_titlebar_workspace_button_and_ctrl_b(self):
        btn = self.app._titlebar_cmd_btn
        self.assertIn('Workspace', btn.cget('text'))
        self.assertIn('Win+Space', btn.cget('text'))
        # Invoking button opens Quick Workspace overlay
        btn.invoke()
        self.app.update_idletasks()
        self.assertIsNotNone(self.app._quick_palette_win)
        self.assertTrue(self.app._quick_palette_win.winfo_exists())

    def test_miller_settings_defaults_persistence_and_live_apply(self):
        # Preserve unrelated config.json keys
        self.cfg_file.write_text(json.dumps({'custom_log_path': str(self.log_dir)}), encoding='utf-8')

        defaults = self.app.get_miller_settings()
        self.assertEqual(defaults, {
            'miller_preview_reserved': True,
            'miller_folder_peeking': False,
            'miller_reduced_motion': False,
            'miller_column_width': 300,
        })

        # Mount a fake MillerColumnsView exposing apply_settings
        applied_calls = []

        class FakeMillerView:
            def winfo_exists(self):
                return True

            def apply_settings(self, **kwargs):
                applied_calls.append(kwargs)

        self.app.miller_view = FakeMillerView()
        self.app.set_miller_setting('miller_preview_reserved', False)
        self.app.set_miller_setting('miller_folder_peeking', True)
        self.app.set_miller_setting('miller_reduced_motion', True)
        self.app.set_miller_setting('miller_column_width', 360)

        self.assertEqual(self.app.cfg['miller_preview_reserved'], False)
        self.assertEqual(self.app.cfg['miller_folder_peeking'], True)
        self.assertEqual(self.app.cfg['miller_reduced_motion'], True)
        self.assertEqual(self.app.cfg['miller_column_width'], 360)
        self.assertEqual(applied_calls[-1], {
            'preview_reserved': False,
            'folder_peeking': True,
            'reduced_motion': True,
            'column_width': 360,
        })

        # Verify persisted in config.json without clobbering custom_log_path
        persisted = json.loads(self.cfg_file.read_text(encoding='utf-8'))
        self.assertEqual(persisted['custom_log_path'], str(self.log_dir))
        self.assertEqual(persisted['miller_preview_reserved'], False)
        self.assertEqual(persisted['miller_folder_peeking'], True)
        self.assertEqual(persisted['miller_reduced_motion'], True)
        self.assertEqual(persisted['miller_column_width'], 360)

        # Reloading from disk returns the persisted values
        reloaded = settings_ui.load_miller_settings()
        self.assertEqual(reloaded, {
            'miller_preview_reserved': False,
            'miller_folder_peeking': True,
            'miller_reduced_motion': True,
            'miller_column_width': 360,
        })

    def test_settings_dialog_renders_miller_section(self):
        self.app.open_settings(initial_tab='general')
        self.app.update_idletasks()
        self.assertTrue(hasattr(self.app, '_miller_setting_vars'))
        for key in settings_ui.MILLER_DEFAULTS:
            self.assertIn(key, self.app._miller_setting_vars)

    def test_app_clear_stops_video_playback_safely(self):
        calls = []
        with mock.patch.object(self.app, 'hide_video_preview', side_effect=lambda: calls.append('hide')), \
             mock.patch.object(self.app, '_stop_vlc_playback', side_effect=lambda: calls.append('stop')):
            self.app.clear()
        self.assertEqual(calls, ['hide', 'stop'])


if __name__ == '__main__':
    unittest.main()
