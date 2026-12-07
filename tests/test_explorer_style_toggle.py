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
import rasd_app
import settings_ui
import storage


class TestExplorerStyleToggle(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.cfg_file = self.tmp_dir / 'config.json'
        self.proj_dir = self.tmp_dir / 'StyleDemo'
        self.proj_dir.mkdir(parents=True, exist_ok=True)
        (self.proj_dir / 'SubA').mkdir()
        (self.proj_dir / 'readme.txt').write_text('hello v0.46', encoding='utf-8')

        self._p_cfg = mock.patch.object(storage, 'CONFIG_FILE', self.cfg_file)
        self._p_cfg.start()
        try:
            storage.set_app_setting(settings_ui.SETTING_EXPLORER_STYLE, 'modern')
            storage.set_app_setting('workspace_rail_collapsed', '0')
        except Exception:
            pass

        self.app = rasd_app.App()
        self.app.geometry('1180x740+60+40')
        self.app.withdraw()
        self.app.project = 'StyleDemo'
        self.app.root = self.proj_dir
        self.app.current = self.proj_dir
        self.app.mode = 'folder'
        self.app.folder_group = 'الكل'
        self.app.project_group = 'الكل'

    def tearDown(self):
        try:
            storage.set_app_setting(settings_ui.SETTING_EXPLORER_STYLE, 'modern')
        except Exception:
            pass
        try:
            self.app.destroy()
        except Exception:
            pass
        self._p_cfg.stop()
        try:
            self._tmp.cleanup()
        except Exception:
            pass

    def test_default_modern_then_switch_classic_and_back_to_modern(self):
        # 1. Default is 'modern' (Miller Columns active, no docked workspace_rail)
        self.assertEqual(self.app.cfg.get('explorer_style'), 'modern')
        self.assertEqual(settings_ui.load_explorer_style(), 'modern')

        self.app.build_explorer()
        self.app.update_idletasks()

        self.assertTrue(self.app._is_miller_active())
        self.assertIsNone(getattr(self.app, 'workspace_rail', None))
        self.assertEqual(getattr(self.app, 'nav_buttons', None), [])

        # 2. Switch to 'classic' -> persists to config.json & immediately rebuilds Explorer
        res_classic = self.app.set_explorer_style('classic', apply=True)
        self.app.update_idletasks()

        self.assertEqual(res_classic, 'classic')
        self.assertEqual(self.app.cfg.get('explorer_style'), 'classic')
        self.assertEqual(settings_ui.load_explorer_style(), 'classic')
        saved_json = json.loads(self.cfg_file.read_text(encoding='utf-8'))
        self.assertEqual(saved_json.get('explorer_style'), 'classic')

        self.assertFalse(self.app._is_miller_active())
        self.assertIsNone(getattr(self.app, 'miller_view', None))
        self.assertIsNotNone(getattr(self.app, 'workspace_rail', None))
        self.assertTrue(self.app.workspace_rail.winfo_exists())
        self.assertEqual(self.app.workspace_rail.winfo_manager(), 'grid')
        self.assertTrue(self.app.file_tree.winfo_exists())
        self.assertEqual(len(self.app.nav_buttons), 4)
        self.assertEqual([str(b.cget('text')) for b in self.app.nav_buttons], ['←', '→', '↑', '↻'])

        # Classic toggle_workspace_rail collapses & restores the docked rail
        self.app.toggle_workspace_rail(save=False)
        self.assertEqual(self.app.workspace_rail.winfo_manager(), '')
        self.app.toggle_workspace_rail(save=False)
        self.assertEqual(self.app.workspace_rail.winfo_manager(), 'grid')

        # 3. Switch back to 'modern' -> persists & restores Miller Columns without docked rail
        res_modern = self.app.set_explorer_style('modern', apply=True)
        self.app.update_idletasks()

        self.assertEqual(res_modern, 'modern')
        self.assertEqual(self.app.cfg.get('explorer_style'), 'modern')
        self.assertEqual(settings_ui.load_explorer_style(), 'modern')
        saved_json = json.loads(self.cfg_file.read_text(encoding='utf-8'))
        self.assertEqual(saved_json.get('explorer_style'), 'modern')

        self.assertTrue(self.app._is_miller_active())
        self.assertIsNone(getattr(self.app, 'workspace_rail', None))
        self.assertEqual(getattr(self.app, 'nav_buttons', None), [])

    def test_settings_dialog_renders_explorer_style_cards_and_miller_tags_selection(self):
        self.app.build_explorer()
        self.app.update_idletasks()

        # Settings dialog exposes both Explorer Style cards and hides Miller card in Classic mode
        self.app.open_settings()
        self.app.update_idletasks()
        cards = getattr(self.app, '_explorer_style_cards', {})
        self.assertIn('modern', cards)
        self.assertIn('classic', cards)
        self.assertEqual(self.app._miller_settings_card.winfo_manager(), 'pack')

        # Switching to Classic immediately hides Miller Columns settings card
        self.app.set_explorer_style('classic', apply=True)
        self.app.update_idletasks()
        self.assertEqual(self.app._miller_settings_card.winfo_manager(), '')

        # Re-opening Settings while in Classic mode keeps Miller card hidden
        self.app.close_settings()
        self.app.open_settings()
        self.app.update_idletasks()
        self.assertEqual(self.app._miller_settings_card.winfo_manager(), '')

        # Switching back to Modern immediately shows Miller Columns settings card again
        self.app.set_explorer_style('modern', apply=True)
        self.app.update_idletasks()
        self.assertEqual(self.app._miller_settings_card.winfo_manager(), 'pack')
        self.app.close_settings()

        # Selecting a file in Miller Columns is returned by selected_paths() and opens edit_tags cleanly
        target_file = (self.proj_dir / 'readme.txt').resolve()
        self.app.miller_view._select_path_in_col(0, target_file)
        self.app.update_idletasks()

        sel = self.app.selected_paths()
        self.assertEqual([p.resolve() for p in sel], [target_file])

        # Also works when file_tree is passed by selection_bar callbacks in Miller mode
        sel_via_tree = self.app.selected_paths(self.app.file_tree)
        self.assertEqual([p.resolve() for p in sel_via_tree], [target_file])

        self.app.edit_tags()
        self.app.update_idletasks()
        dialogs = [w for w in self.app.winfo_children() if w.winfo_class() == 'Toplevel']
        self.assertTrue(len(dialogs) >= 1)
        for d in dialogs:
            d.destroy()


if __name__ == '__main__':
    unittest.main()
