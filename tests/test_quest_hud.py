import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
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
import storage


class TestIcsParser(unittest.TestCase):
    def test_parse_today_events_folded_utc_and_status(self):
        tz_cairo = timezone(timedelta(hours=2))
        target = date(2026, 12, 7)
        now = datetime(2026, 12, 7, 13, 30, tzinfo=tz_cairo)

        ics = (
            "BEGIN:VCALENDAR\r\n"
            "VERSION:2.0\r\n"
            # Past event: 08:00Z -> 10:00 Cairo to 11:00 Cairo
            "BEGIN:VEVENT\r\n"
            "UID:past-1\r\n"
            "DTSTART:20261207T080000Z\r\n"
            "DTEND:20261207T090000Z\r\n"
            "SUMMARY:Morning Standup\\, Team A\r\n"
            "BEGIN:VALARM\r\n"
            "ACTION:DISPLAY\r\n"
            "SUMMARY:Alarm Should Not Overwrite\r\n"
            "END:VALARM\r\n"
            "END:VEVENT\r\n"
            # Ongoing event: 11:00Z -> 13:00 to 14:00 Cairo (folded summary)
            "BEGIN:VEVENT\r\n"
            "UID:ongoing-1\r\n"
            "DTSTART:20261207T110000Z\r\n"
            "DTEND:20261207T120000Z\r\n"
            "SUMMARY:اجتماع مراجعة \r\n"
            " المشروع الهندسي\r\n"
            "END:VEVENT\r\n"
            # Upcoming event: 13:00Z -> 15:00 to 16:00 Cairo
            "BEGIN:VEVENT\r\n"
            "UID:upcoming-1\r\n"
            "DTSTART:20261207T130000Z\r\n"
            "DTEND:20261207T140000Z\r\n"
            "SUMMARY:تسليم اللوحات\r\n"
            "END:VEVENT\r\n"
            # Different day event (should be ignored)
            "BEGIN:VEVENT\r\n"
            "UID:other-day\r\n"
            "DTSTART:20261208T100000Z\r\n"
            "DTEND:20261208T110000Z\r\n"
            "SUMMARY:Tomorrow Event\r\n"
            "END:VEVENT\r\n"
            "END:VCALENDAR\r\n"
        )

        events = quest_hud.parse_ics_events_for_date(ics, target_date=target, now=now, local_tz=tz_cairo)
        self.assertEqual(len(events), 3)

        by_uid = {e['uid']: e for e in events}
        self.assertEqual(by_uid['past-1']['summary'], 'Morning Standup, Team A')
        self.assertEqual(by_uid['past-1']['start_str'], '10:00')
        self.assertEqual(by_uid['past-1']['status'], 'past')

        self.assertEqual(by_uid['ongoing-1']['summary'], 'اجتماع مراجعة المشروع الهندسي')
        self.assertEqual(by_uid['ongoing-1']['start_str'], '13:00')
        self.assertEqual(by_uid['ongoing-1']['status'], 'ongoing')
        self.assertEqual(by_uid['ongoing-1']['countdown_text'], 'جاري الآن')

        self.assertEqual(by_uid['upcoming-1']['start_str'], '15:00')
        self.assertEqual(by_uid['upcoming-1']['status'], 'upcoming')
        self.assertIn('بعد', by_uid['upcoming-1']['countdown_text'])

        nxt = quest_hud.get_next_or_ongoing_event(events)
        self.assertIsNotNone(nxt)
        self.assertEqual(nxt['uid'], 'ongoing-1')

    def test_rrule_daily_weekly_and_all_day(self):
        tz_cairo = timezone(timedelta(hours=2))
        # 2026-12-07 is a Monday (MO)
        target = date(2026, 12, 7)
        now = datetime(2026, 12, 7, 9, 0, tzinfo=tz_cairo)

        ics = (
            "BEGIN:VCALENDAR\n"
            "BEGIN:VEVENT\n"
            "UID:daily-1\n"
            "DTSTART:20261201T093000\n"
            "DTEND:20261201T100000\n"
            "RRULE:FREQ=DAILY;INTERVAL=2\n"
            "SUMMARY:Every Other Day Sync\n"
            "END:VEVENT\n"
            "BEGIN:VEVENT\n"
            "UID:weekly-mo\n"
            "DTSTART:20261116T140000\n"
            "DTEND:20261116T150000\n"
            "RRULE:FREQ=WEEKLY;BYDAY=MO,WE\n"
            "SUMMARY:Weekly Monday Review\n"
            "END:VEVENT\n"
            "BEGIN:VEVENT\n"
            "UID:allday-1\n"
            "DTSTART;VALUE=DATE:20261207\n"
            "DTEND;VALUE=DATE:20261208\n"
            "SUMMARY:Deadline Day\n"
            "END:VEVENT\n"
            "END:VCALENDAR\n"
        )

        events = quest_hud.parse_ics_events_for_date(ics, target_date=target, now=now, local_tz=tz_cairo)
        uids = [e['uid'] for e in events]
        self.assertIn('daily-1', uids)
        self.assertIn('weekly-mo', uids)
        self.assertIn('allday-1', uids)
        # All-day sorts first
        self.assertEqual(events[0]['uid'], 'allday-1')
        self.assertTrue(events[0]['all_day'])
        # Next timed event is daily-1 at 09:30
        nxt = quest_hud.get_next_or_ongoing_event(events)
        self.assertEqual(nxt['uid'], 'daily-1')


class TestDailyQuestStore(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.qpath = Path(self._tmp.name) / 'daily_quests.json'
        self.store = quest_hud.DailyQuestStore(path=self.qpath)

    def tearDown(self):
        self._tmp.cleanup()

    def test_crud_progress_persistence_and_rollover(self):
        d1 = date(2026, 12, 7)
        q1 = self.store.add_quest('مراجعة مخططات الدور الأول', xp=30, today=d1)
        q2 = self.store.add_quest('تحديث جدول الكميات', xp=20, today=d1)
        q3 = self.store.add_quest('إرسال التقرير للمالك', xp=50, today=d1)

        prog = self.store.get_progress(today=d1)
        self.assertEqual(prog['total'], 3)
        self.assertEqual(prog['done'], 0)
        self.assertEqual(prog['xp'], 0)
        self.assertEqual(prog['max_xp'], 100)

        # Toggle q1 done
        toggled = self.store.toggle_quest(q1['id'], today=d1)
        self.assertTrue(toggled['done'])
        prog = self.store.get_progress(today=d1)
        self.assertEqual(prog['done'], 1)
        self.assertEqual(prog['xp'], 30)
        self.assertAlmostEqual(prog['pct'], 33.3, places=1)

        # Delete q3
        self.assertTrue(self.store.delete_quest(q3['id'], today=d1))
        self.assertFalse(self.store.delete_quest('nonexistent', today=d1))

        # Reload from disk in fresh store instance
        fresh = quest_hud.DailyQuestStore(path=self.qpath)
        loaded = fresh.load(today=d1)
        self.assertEqual(len(loaded), 2)
        self.assertEqual({q['id'] for q in loaded}, {q1['id'], q2['id']})

        # Date rollover drops completed q1 and keeps incomplete q2
        d2 = date(2026, 12, 8)
        rolled = fresh.load(today=d2)
        self.assertEqual(len(rolled), 1)
        self.assertEqual(rolled[0]['id'], q2['id'])


class TestQuestHudUI(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.cfg_file = self.tmp_dir / 'config.json'
        self.data_dir = self.tmp_dir / '.rasd_data'
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.proj_dir = self.tmp_dir / 'QuestProj'
        self.proj_dir.mkdir(parents=True, exist_ok=True)
        (self.proj_dir / 'plan.txt').write_text('quest demo', encoding='utf-8')

        self._p_cfg = mock.patch.object(storage, 'CONFIG_FILE', self.cfg_file)
        self._p_data = mock.patch.object(storage, 'APP_DATA_DIR', self.data_dir)
        self._p_cfg.start()
        self._p_data.start()

        try:
            storage.set_app_setting(quest_hud.SETTING_USER_DISPLAY_NAME, '')
            storage.set_app_setting(quest_hud.SETTING_USER_ONBOARDED, '0')
            storage.set_app_setting(quest_hud.SETTING_CALENDAR_ICS_URL, '')
            storage.set_app_setting(quest_hud.SETTING_QUEST_SYNC_MODE, '')
        except Exception:
            pass

        self.app = rasd_app.App()
        self.app.geometry('1180x740+60+40')
        self.app.withdraw()

    def tearDown(self):
        try:
            self.app._close_quest_log_popup()
        except Exception:
            pass
        try:
            self.app.destroy()
        except Exception:
            pass
        self._p_data.stop()
        self._p_cfg.stop()
        try:
            self._tmp.cleanup()
        except Exception:
            pass

    def test_onboarding_guard_in_tests_vs_first_run(self):
        # Under automated tests, onboarding dialog must NOT prompt
        self.assertTrue(quest_hud.is_automated_test_env())
        self.assertFalse(quest_hud.should_prompt_user_name())
        self.assertIsNone(self.app.maybe_show_user_onboarding())

        # Outside automated tests, should_prompt_user_name() is True until name is saved
        with mock.patch.object(quest_hud, 'is_automated_test_env', return_value=False):
            self.assertTrue(quest_hud.should_prompt_user_name())
            quest_hud.save_user_display_name('عمرو هشام', onboarded=True)
            self.assertFalse(quest_hud.should_prompt_user_name())
            self.assertEqual(quest_hud.load_user_display_name(), 'عمرو هشام')
            saved = json.loads(self.cfg_file.read_text(encoding='utf-8'))
            self.assertEqual(saved.get('user_display_name'), 'عمرو هشام')

    def test_bottom_hud_renders_and_refreshes_live(self):
        # Hidden on welcome screen, visible on Home & Explorer
        self.app.show_home()
        self.app.update_idletasks()
        self.assertIsNotNone(getattr(self.app, '_quest_hud_bar', None))
        self.assertTrue(self.app._quest_hud_bar.winfo_exists())
        self.assertEqual(self.app._quest_hud_bar.winfo_manager(), 'pack')

        # Add quests & set display name, then call refresh_quest_hud()
        store = self.app._quest_store()
        q1 = store.add_quest('إنهاء المخطط الإنشائي')
        store.add_quest('اجتماع الموقع')
        store.toggle_quest(q1['id'])

        quest_hud.save_user_display_name('م. عمرو', onboarded=True)
        self.app.refresh_quest_hud(fetch_calendar=False)
        self.app.update_idletasks()

        self.assertIn('م. عمرو', self.app._hud_user_btn.cget('text'))
        self.assertIn('[1/2]', self.app._hud_quest_lbl.cget('text'))

        # Configure cached ICS feed and verify live ticker update
        today_str = date.today().strftime('%Y%m%d')
        fake_ics = (
            "BEGIN:VCALENDAR\n"
            "BEGIN:VEVENT\n"
            "UID:live-1\n"
            f"DTSTART;VALUE=DATE:{today_str}\n"
            "SUMMARY:اجتماع المشروع الكبير\n"
            "END:VEVENT\n"
            "END:VCALENDAR\n"
        )
        ics_url = 'https://calendar.google.com/calendar/ical/demo/basic.ics'
        quest_hud.save_calendar_ics_url(ics_url)
        quest_hud.save_cached_ics(ics_url, fake_ics)

        self.app.refresh_quest_hud(fetch_calendar=False)
        self.app.update_idletasks()
        self.assertIn('اجتماع المشروع الكبير', self.app._hud_cal_lbl.cget('text'))

        # Toggle Quest Log popup open & closed — verify it anchors above _quest_hud_bar (not clipped at 0,0)
        self.app.deiconify()
        self.app.geometry('1180x740+60+40')
        self.app.update()
        pop = self.app.toggle_quest_log_popup()
        self.app.update()
        self.assertIsNotNone(pop)
        self.assertTrue(pop.winfo_exists())
        bar = self.app._quest_hud_bar
        self.assertGreater(pop.winfo_rootx(), 0)
        self.assertGreater(pop.winfo_rooty(), 0)
        self.assertLessEqual(pop.winfo_rooty() + pop.winfo_height(), bar.winfo_rooty() + 2)
        self.app.toggle_quest_log_popup()
        self.app.withdraw()
        self.assertIsNone(self.app._quest_popup)

    def test_explorer_unified_bottom_bar_and_ws_btn_alias(self):
        self.app.project = 'QuestProj'
        self.app.root = self.proj_dir
        self.app.current = self.proj_dir
        self.app.mode = 'folder'
        self.app.folder_group = 'الكل'
        self.app.project_group = 'الكل'
        self.app.build_explorer()
        self.app.update_idletasks()

        self.assertIsNotNone(getattr(self.app, '_explorer_ws_btn', None))
        self.assertIs(self.app._explorer_ws_btn, self.app.workspace_overlay_btn)
        self.assertIn('Workspace', self.app._explorer_ws_btn.cget('text'))

        self.app.status.set('تم تحديد 3 عناصر')
        self.app.update_idletasks()
        self.assertIn('تم تحديد 3 عناصر', self.app._hud_context_lbl.cget('text'))

    def test_quest_sync_modes_and_google_oauth_two_way_delegation(self):
        # 1) Default mode with nothing configured is 'local'
        self.assertEqual(quest_hud.load_quest_sync_mode(), 'local')

        # 2) If ICS URL is saved (and no explicit mode), default auto-detects 'ics'
        quest_hud.save_calendar_ics_url('https://calendar.google.com/calendar/ical/demo/basic.ics')
        self.assertEqual(quest_hud.load_quest_sync_mode(), 'ics')

        # 3) Explicit 'local' mode overrides ICS and makes zero network calls
        quest_hud.save_quest_sync_mode('local')
        self.assertEqual(quest_hud.load_quest_sync_mode(), 'local')
        self.app.show_home()
        self.app.refresh_quest_hud(fetch_calendar=False)
        self.app.update_idletasks()
        self.assertIn('محلي', self.app._hud_cal_lbl.cget('text'))

        with mock.patch.object(quest_hud, 'fetch_ics_url', side_effect=AssertionError('No network in local mode')), \
             mock.patch.object(google_sync, 'fetch_today_calendar_events', side_effect=AssertionError('No network in local mode')):
            self.app.fetch_calendar_events_async()

        # 4) Explicit 'google_oauth' mode with connected account delegates add/toggle/delete/sync to google_sync
        quest_hud.save_quest_sync_mode('google_oauth')
        self.assertEqual(quest_hud.load_quest_sync_mode(), 'google_oauth')
        google_sync.save_oauth_tokens({'access_token': 'tok-ok', 'expires_at': 9999999999.0})

        fake_events = [{
            'uid': 'g-ev-1',
            'title': 'اجتماع المكتب الهندسي',
            'summary': 'اجتماع المكتب الهندسي',
            'start_iso': '2026-12-07T14:00:00+02:00',
            'end_iso': '2026-12-07T15:00:00+02:00',
            'all_day': False,
            'start_label': '14:00',
            'start_str': '14:00',
            'end_str': '15:00',
            'status': 'upcoming',
            'countdown_text': 'بعد 30 د',
            'source': 'google',
        }]
        fake_tasks = [{
            'id': 'gt-1',
            'tasklist_id': '@default',
            'title': 'مراجعة تسليح السقف',
            'done': False,
            'due': '2026-12-07T00:00:00.000Z',
            'source': 'google',
            'updated': '',
            'xp': 25,
        }]

        import threading
        add_called = threading.Event()
        toggle_called = threading.Event()
        delete_called = threading.Event()

        def _fake_create(title, due_today=True, **kw):
            add_called.set()
            return {
                'id': 'gt-2',
                'tasklist_id': '@default',
                'title': title,
                'done': False,
                'due': '',
                'source': 'google',
                'updated': '',
                'xp': 25,
            }

        def _fake_toggle(task_id, completed, tasklist_id='@default', **kw):
            self.assertEqual(task_id, 'gt-1')
            self.assertTrue(completed)
            toggle_called.set()
            return {'id': task_id, 'done': completed, 'tasklist_id': tasklist_id, 'title': 'مراجعة تسليح السقف', 'xp': 25}

        def _fake_delete(task_id, tasklist_id='@default', **kw):
            self.assertEqual(task_id, 'gt-1')
            delete_called.set()
            return True

        with mock.patch.object(google_sync, 'fetch_today_calendar_events', return_value=fake_events), \
             mock.patch.object(google_sync, 'fetch_google_tasks', return_value=fake_tasks), \
             mock.patch.object(google_sync, 'create_google_task', side_effect=_fake_create), \
             mock.patch.object(google_sync, 'set_google_task_completed', side_effect=_fake_toggle), \
             mock.patch.object(google_sync, 'delete_google_task', side_effect=_fake_delete):
            self.app.fetch_calendar_events_async()
            # Pump Tk loop briefly until background sync applies
            for _ in range(30):
                self.app.update()
                if not self.app._hud_calendar_fetching and len(self.app._hud_google_tasks) == 1:
                    break
                import time
                time.sleep(0.02)

            self.assertIn('اجتماع المكتب الهندسي', self.app._hud_cal_lbl.cget('text'))
            self.assertIn('[0/1]', self.app._hud_quest_lbl.cget('text'))

            # Add task -> updates UI immediately + delegates to create_google_task
            self.app.add_quest_item('تحديث الرسومات التنفيذية')
            self.assertIn('[0/2]', self.app._hud_quest_lbl.cget('text'))
            self.assertTrue(add_called.wait(timeout=3.0))

            # Toggle task -> updates XP/progress immediately + delegates to set_google_task_completed
            self.app.toggle_quest_item('gt-1')
            self.assertIn('[1/2]', self.app._hud_quest_lbl.cget('text'))
            self.assertTrue(toggle_called.wait(timeout=3.0))

            # Delete task -> removes immediately + delegates to delete_google_task
            self.assertTrue(self.app.delete_quest_item('gt-1'))
            self.assertIn('[0/1]', self.app._hud_quest_lbl.cget('text'))
            self.assertTrue(delete_called.wait(timeout=3.0))


if __name__ == '__main__':
    unittest.main()
