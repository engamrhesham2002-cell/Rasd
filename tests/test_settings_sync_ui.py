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
import google_sync
import quest_hud
import rasd_app
import settings_ui
import storage


class TestSettingsSyncUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.tmp_dir = Path(cls._tmp.name)
        cls.cfg_file = cls.tmp_dir / 'config.json'
        cls.data_dir = cls.tmp_dir / 'appdata'
        cls.data_dir.mkdir(parents=True, exist_ok=True)

        cls._p_cfg = mock.patch.object(storage, 'CONFIG_FILE', cls.cfg_file)
        cls._p_data = mock.patch.object(storage, 'APP_DATA_DIR', cls.data_dir)
        cls._p_cfg.start()
        cls._p_data.start()

        try:
            storage.set_app_setting(quest_hud.SETTING_QUEST_SYNC_MODE, 'local')
            storage.set_app_setting(settings_ui.SETTING_GCAL_ICS_URL, '')
        except Exception:
            pass

        cls.app = rasd_app.App()
        cls.app.geometry('1180x740+60+40')
        cls.app.withdraw()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.app.close_settings()
        except Exception:
            pass
        try:
            storage.set_app_setting(quest_hud.SETTING_QUEST_SYNC_MODE, 'local')
            storage.set_app_setting(settings_ui.SETTING_GCAL_ICS_URL, '')
        except Exception:
            pass
        try:
            cls.app.destroy()
        except Exception:
            pass
        cls._p_data.stop()
        cls._p_cfg.stop()
        try:
            cls._tmp.cleanup()
        except Exception:
            pass

    def setUp(self):
        try:
            self.app.close_settings()
        except Exception:
            pass
        if self.cfg_file.is_file():
            self.cfg_file.unlink()
        for p in (google_sync.get_oauth_client_path(), google_sync.get_oauth_tokens_path()):
            if p.is_file():
                p.unlink()
        try:
            storage.set_app_setting(quest_hud.SETTING_QUEST_SYNC_MODE, 'local')
            storage.set_app_setting(settings_ui.SETTING_GCAL_ICS_URL, '')
        except Exception:
            pass

    def tearDown(self):
        try:
            self.app.close_settings()
        except Exception:
            pass

    def test_three_mode_selector_persists_and_shows_only_active_panel(self):
        with mock.patch.object(self.app, 'refresh_quest_hud') as mock_refresh:
            self.app.open_settings()
            self.app.update_idletasks()

            panels = self.app._quest_sync_panels
            self.assertEqual(set(panels.keys()), {'local', 'google_oauth', 'ics'})

            # Default mode is 'local'
            self.assertEqual(quest_hud.load_quest_sync_mode(), 'local')
            self.assertEqual(panels['local'].winfo_manager(), 'pack')
            self.assertEqual(panels['google_oauth'].winfo_manager(), '')
            self.assertEqual(panels['ics'].winfo_manager(), '')

            # Switch to 'google_oauth'
            self.app.set_quest_sync_mode('google_oauth', apply=True)
            self.app.update_idletasks()
            self.assertEqual(quest_hud.load_quest_sync_mode(), 'google_oauth')
            saved = json.loads(self.cfg_file.read_text(encoding='utf-8'))
            self.assertEqual(saved.get('quest_sync_mode'), 'google_oauth')
            self.assertEqual(panels['local'].winfo_manager(), '')
            self.assertEqual(panels['google_oauth'].winfo_manager(), 'pack')
            self.assertEqual(panels['ics'].winfo_manager(), '')
            mock_refresh.assert_called_with(fetch_calendar=True)

            # Switch to 'ics'
            mock_refresh.reset_mock()
            self.app.set_quest_sync_mode('ics', apply=True)
            self.app.update_idletasks()
            self.assertEqual(quest_hud.load_quest_sync_mode(), 'ics')
            saved = json.loads(self.cfg_file.read_text(encoding='utf-8'))
            self.assertEqual(saved.get('quest_sync_mode'), 'ics')
            self.assertEqual(panels['local'].winfo_manager(), '')
            self.assertEqual(panels['google_oauth'].winfo_manager(), '')
            self.assertEqual(panels['ics'].winfo_manager(), 'pack')
            mock_refresh.assert_called_with(fetch_calendar=True)

            # Re-open Settings in 'ics' mode -> only ICS panel is shown
            self.app.close_settings()
            self.app.open_settings()
            self.app.update_idletasks()
            panels2 = self.app._quest_sync_panels
            self.assertEqual(panels2['local'].winfo_manager(), '')
            self.assertEqual(panels2['google_oauth'].winfo_manager(), '')
            self.assertEqual(panels2['ics'].winfo_manager(), 'pack')

            # Switch back to 'local'
            self.app.set_quest_sync_mode('local', apply=True)
            self.app.update_idletasks()
            self.assertEqual(quest_hud.load_quest_sync_mode(), 'local')
            self.assertEqual(panels2['local'].winfo_manager(), 'pack')
            self.assertEqual(panels2['google_oauth'].winfo_manager(), '')
            self.assertEqual(panels2['ics'].winfo_manager(), '')

    def test_guided_helper_buttons_open_exact_google_urls(self):
        self.app.open_settings()
        self.app.set_quest_sync_mode('google_oauth', apply=False)
        self.app.update_idletasks()

        expected = {
            'calendar_api': google_sync.URL_ENABLE_CALENDAR_API,
            'tasks_api': google_sync.URL_ENABLE_TASKS_API,
            'oauth_consent': google_sync.URL_OAUTH_CONSENT,
            'oauth_credentials': google_sync.URL_OAUTH_CREDENTIALS,
            'calendar_settings': google_sync.URL_GOOGLE_CALENDAR_SETTINGS,
        }

        with mock.patch.object(settings_ui.webbrowser, 'open') as mock_open:
            for key, url in expected.items():
                btn = self.app._google_guided_buttons[key]
                btn.invoke()
                mock_open.assert_called_with(url)
            self.assertEqual(mock_open.call_count, len(expected))

    def test_credentials_save_import_login_and_disconnect(self):
        self.app.open_settings()
        self.app.set_quest_sync_mode('google_oauth', apply=False)
        self.app.update_idletasks()

        # Initially disconnected: disconnect button hidden
        self.assertIn('غير متصل', str(self.app._google_sync_status_badge.cget('text')))
        self.assertEqual(self.app._google_disconnect_btn.winfo_manager(), '')

        # 1) Save Client ID & Secret directly via UI button
        self.app._google_client_id_var.set('my-client-id-123.apps.googleusercontent.com')
        self.app._google_client_secret_var.set('my-secret-xyz')
        self.app._google_save_creds_btn.invoke()
        self.assertEqual(
            google_sync.load_oauth_client(),
            ('my-client-id-123.apps.googleusercontent.com', 'my-secret-xyz'),
        )

        # 2) Import credentials.json via filedialog
        creds_json = self.tmp_dir / 'credentials.json'
        creds_json.write_text(
            json.dumps({'installed': {'client_id': 'imported-id-999', 'client_secret': 'imported-sec-888'}}),
            encoding='utf-8',
        )
        with mock.patch.object(settings_ui.filedialog, 'askopenfilename', return_value=str(creds_json)):
            self.app._google_import_creds_btn.invoke()
        self.assertEqual(self.app._google_client_id_var.get(), 'imported-id-999')
        self.assertEqual(self.app._google_client_secret_var.get(), 'imported-sec-888')
        self.assertEqual(google_sync.load_oauth_client(), ('imported-id-999', 'imported-sec-888'))

        # 3) Login button starts OAuth and updates status badge + shows Disconnect on completion
        def _fake_start_oauth(on_complete=None, timeout_s=180):
            google_sync.save_oauth_tokens({
                'access_token': 'tok-abc',
                'refresh_token': 'ref-xyz',
                'expires_at': 9999999999,
                'account_email': 'eng.amr@example.com',
            })
            if on_complete:
                on_complete(True, 'eng.amr@example.com')
            return None

        with mock.patch.object(google_sync, 'start_oauth_login', side_effect=_fake_start_oauth), \
             mock.patch.object(self.app, 'refresh_quest_hud') as mock_refresh:
            self.app._google_login_btn.invoke()
            self.app.update()
            self.assertIn('متصل بحساب Google', str(self.app._google_sync_status_badge.cget('text')))
            self.assertIn('eng.amr@example.com', str(self.app._google_sync_status_badge.cget('text')))
            self.assertEqual(self.app._google_disconnect_btn.winfo_manager(), 'pack')
            mock_refresh.assert_called_with(fetch_calendar=True)

        # 4) Disconnect button removes tokens, hides disconnect button, resets badge & refreshes HUD
        with mock.patch.object(self.app, 'refresh_quest_hud') as mock_refresh:
            self.app._google_disconnect_btn.invoke()
            self.app.update_idletasks()
            self.assertFalse(google_sync.is_google_connected())
            self.assertIn('غير متصل', str(self.app._google_sync_status_badge.cget('text')))
            self.assertEqual(self.app._google_disconnect_btn.winfo_manager(), '')
            mock_refresh.assert_called_with(fetch_calendar=True)


if __name__ == '__main__':
    unittest.main()
