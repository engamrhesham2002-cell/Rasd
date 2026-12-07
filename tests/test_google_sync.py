import base64
import hashlib
import io
import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
import urllib.request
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
import storage


class _FakeHTTPResponse:
    def __init__(self, payload=None, status=200):
        self.status = status
        if payload is None:
            self._raw = b''
        elif isinstance(payload, (dict, list)):
            self._raw = json.dumps(payload).encode('utf-8')
        elif isinstance(payload, str):
            self._raw = payload.encode('utf-8')
        else:
            self._raw = bytes(payload)

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class TestGoogleSync(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name) / '.rasd_data'
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._p_data = mock.patch.object(storage, 'APP_DATA_DIR', self.data_dir)
        self._p_data.start()

    def tearDown(self):
        self._p_data.stop()
        self._tmp.cleanup()

    def test_guided_urls_constants(self):
        self.assertEqual(
            google_sync.URL_ENABLE_CALENDAR_API,
            'https://console.cloud.google.com/apis/library/calendar-json.googleapis.com',
        )
        self.assertEqual(
            google_sync.URL_ENABLE_TASKS_API,
            'https://console.cloud.google.com/apis/library/tasks.googleapis.com',
        )
        self.assertEqual(
            google_sync.URL_OAUTH_CREDENTIALS,
            'https://console.cloud.google.com/apis/credentials',
        )
        self.assertEqual(
            google_sync.URL_OAUTH_CONSENT,
            'https://console.cloud.google.com/apis/credentials/consent',
        )
        self.assertEqual(
            google_sync.URL_GOOGLE_CALENDAR_SETTINGS,
            'https://calendar.google.com/calendar/u/0/r/settings',
        )

    def test_import_oauth_client_installed_and_web_and_manual(self):
        installed_file = Path(self._tmp.name) / 'cred_installed.json'
        installed_file.write_text(json.dumps({
            'installed': {
                'client_id': '12345.apps.googleusercontent.com',
                'client_secret': 'GOCSPX-secret-1',
            }
        }), encoding='utf-8')

        cid, csec = google_sync.import_oauth_client_file(installed_file)
        self.assertEqual(cid, '12345.apps.googleusercontent.com')
        self.assertEqual(csec, 'GOCSPX-secret-1')
        self.assertEqual(google_sync.load_oauth_client(), (cid, csec))

        web_file = Path(self._tmp.name) / 'cred_web.json'
        web_file.write_text(json.dumps({
            'web': {
                'client_id': '99999.apps.googleusercontent.com',
                'client_secret': 'GOCSPX-web-2',
            }
        }), encoding='utf-8')
        cid2, csec2 = google_sync.import_oauth_client_file(web_file)
        self.assertEqual(cid2, '99999.apps.googleusercontent.com')
        self.assertEqual(csec2, 'GOCSPX-web-2')

        bad_file = Path(self._tmp.name) / 'bad.json'
        bad_file.write_text(json.dumps({'installed': {}}), encoding='utf-8')
        with self.assertRaises(ValueError):
            google_sync.import_oauth_client_file(bad_file)

        google_sync.save_oauth_client('manual-id', 'manual-secret')
        self.assertEqual(google_sync.load_oauth_client(), ('manual-id', 'manual-secret'))

    def test_pkce_and_auth_url_generation(self):
        verifier, challenge = google_sync.generate_pkce_pair()
        self.assertGreaterEqual(len(verifier), 43)
        expected = base64.urlsafe_b64encode(
            hashlib.sha256(verifier.encode('ascii')).digest()
        ).rstrip(b'=').decode('ascii')
        self.assertEqual(challenge, expected)

        url = google_sync.build_auth_url(
            client_id='my-cid',
            redirect_uri='http://127.0.0.1:54321/callback',
            code_challenge=challenge,
            state='state-xyz',
        )
        parsed = urllib.parse.urlparse(url)
        qs = urllib.parse.parse_qs(parsed.query)
        self.assertEqual(qs['client_id'], ['my-cid'])
        self.assertEqual(qs['redirect_uri'], ['http://127.0.0.1:54321/callback'])
        self.assertEqual(qs['response_type'], ['code'])
        self.assertEqual(qs['code_challenge'], [challenge])
        self.assertEqual(qs['code_challenge_method'], ['S256'])
        self.assertEqual(qs['state'], ['state-xyz'])
        self.assertEqual(qs['access_type'], ['offline'])
        scopes = qs['scope'][0].split(' ')
        self.assertIn('https://www.googleapis.com/auth/calendar.readonly', scopes)
        self.assertIn('https://www.googleapis.com/auth/tasks', scopes)

    def test_token_refresh_status_and_disconnect(self):
        google_sync.save_oauth_client('cid-1', 'csec-1')
        self.assertFalse(google_sync.is_google_connected())
        st0 = google_sync.get_connection_status()
        self.assertFalse(st0['connected'])
        self.assertTrue(st0['has_client'])

        # Save an expired token with refresh_token
        google_sync.save_oauth_tokens({
            'access_token': 'old-token',
            'refresh_token': 'ref-token-1',
            'expires_at': time.time() - 120,
            'account_email': 'engineer@gmail.com',
        })
        self.assertTrue(google_sync.is_google_connected())
        st1 = google_sync.get_connection_status()
        self.assertTrue(st1['connected'])
        self.assertEqual(st1['email'], 'engineer@gmail.com')

        captured = {}

        def _fake_urlopen(req, timeout=15.0):
            captured['url'] = req.full_url
            captured['method'] = req.get_method()
            captured['body'] = req.data.decode('utf-8')
            return _FakeHTTPResponse({'access_token': 'fresh-token-99', 'expires_in': 3600})

        with mock.patch.object(urllib.request, 'urlopen', side_effect=_fake_urlopen):
            tok = google_sync.get_valid_access_token()

        self.assertEqual(tok, 'fresh-token-99')
        self.assertEqual(captured['url'], google_sync.GOOGLE_TOKEN_URL)
        self.assertIn('grant_type=refresh_token', captured['body'])
        self.assertIn('refresh_token=ref-token-1', captured['body'])

        # Second call should use cached token without calling urlopen
        with mock.patch.object(urllib.request, 'urlopen', side_effect=AssertionError('Should not refresh')):
            self.assertEqual(google_sync.get_valid_access_token(), 'fresh-token-99')

        # Disconnect deletes tokens file
        self.assertTrue(google_sync.disconnect_google())
        self.assertFalse(google_sync.is_google_connected())
        self.assertFalse(google_sync.get_oauth_tokens_path().exists())

    def test_start_oauth_login_loopback_flow(self):
        google_sync.save_oauth_client('loop-cid', 'loop-sec')
        done_evt = threading.Event()
        outcome = {}

        def _on_complete(ok, msg):
            outcome['ok'] = ok
            outcome['msg'] = msg
            done_evt.set()

        def _fake_browser_open(auth_url):
            parsed = urllib.parse.urlparse(auth_url)
            qs = urllib.parse.parse_qs(parsed.query)
            redir = qs['redirect_uri'][0]
            state = qs['state'][0]

            def _hit_callback():
                cb_url = f'{redir}?code=auth-code-42&state={urllib.parse.quote(state)}'
                with urllib.request.urlopen(cb_url, timeout=5.0) as r:
                    r.read()

            threading.Thread(target=_hit_callback, daemon=True).start()
            return True

        def _fake_http(url, method='GET', headers=None, json_body=None, form_body=None, timeout=15.0):
            if url == google_sync.GOOGLE_TOKEN_URL:
                self.assertEqual(form_body['code'], 'auth-code-42')
                self.assertTrue(len(form_body['code_verifier']) >= 43)
                return {
                    'access_token': 'acc-new',
                    'refresh_token': 'ref-new',
                    'expires_in': 3600,
                }
            if url == google_sync.GOOGLE_CALENDAR_PRIMARY_URL:
                return {'id': 'amr@gmail.com', 'summary': 'amr@gmail.com'}
            raise AssertionError(f'Unexpected URL: {url}')

        with mock.patch.object(google_sync.webbrowser, 'open', side_effect=_fake_browser_open), \
             mock.patch.object(google_sync, '_http_json_request', side_effect=_fake_http):
            t = google_sync.start_oauth_login(on_complete=_on_complete, timeout_s=10)
            self.assertIsNotNone(t)
            self.assertTrue(done_evt.wait(timeout=8.0))

        self.assertTrue(outcome['ok'], outcome.get('msg'))
        self.assertIn('amr@gmail.com', outcome['msg'])
        self.assertTrue(google_sync.is_google_connected())
        self.assertEqual(google_sync.get_connection_status()['email'], 'amr@gmail.com')

    def test_fetch_today_calendar_events(self):
        google_sync.save_oauth_tokens({
            'access_token': 'valid-tok',
            'expires_at': time.time() + 3600,
        })
        tz_cairo = timezone(timedelta(hours=2))
        target = date(2026, 12, 7)
        now = datetime(2026, 12, 7, 13, 30, tzinfo=tz_cairo)

        api_payload = {
            'items': [
                {
                    'id': 'ev-upcoming',
                    'summary': 'تسليم المخططات',
                    'start': {'dateTime': '2026-12-07T15:00:00+02:00'},
                    'end': {'dateTime': '2026-12-07T16:00:00+02:00'},
                    'status': 'confirmed',
                },
                {
                    'id': 'ev-ongoing',
                    'summary': 'اجتماع الفريق',
                    'start': {'dateTime': '2026-12-07T13:00:00+02:00'},
                    'end': {'dateTime': '2026-12-07T14:00:00+02:00'},
                    'status': 'confirmed',
                },
                {
                    'id': 'ev-allday',
                    'summary': 'موعد تسليم نهائي',
                    'start': {'date': '2026-12-07'},
                    'end': {'date': '2026-12-08'},
                    'status': 'confirmed',
                },
                {
                    'id': 'ev-cancelled',
                    'summary': 'ملغي',
                    'start': {'dateTime': '2026-12-07T10:00:00+02:00'},
                    'end': {'dateTime': '2026-12-07T11:00:00+02:00'},
                    'status': 'cancelled',
                },
            ]
        }

        captured = {}

        def _fake_urlopen(req, timeout=15.0):
            captured['url'] = req.full_url
            captured['auth'] = req.get_header('Authorization')
            return _FakeHTTPResponse(api_payload)

        with mock.patch.object(urllib.request, 'urlopen', side_effect=_fake_urlopen):
            events = google_sync.fetch_today_calendar_events(target_date=target, now=now, local_tz=tz_cairo)

        self.assertEqual(captured['auth'], 'Bearer valid-tok')
        self.assertIn('singleEvents=true', captured['url'])
        self.assertIn('orderBy=startTime', captured['url'])
        self.assertEqual(len(events), 3)
        # All-day sorts first
        self.assertEqual(events[0]['title'], 'موعد تسليم نهائي')
        self.assertTrue(events[0]['all_day'])
        self.assertEqual(events[0]['start_label'], 'طوال اليوم')

        self.assertEqual(events[1]['title'], 'اجتماع الفريق')
        self.assertEqual(events[1]['status'], 'ongoing')
        self.assertEqual(events[1]['start_label'], '13:00')

        self.assertEqual(events[2]['title'], 'تسليم المخططات')
        self.assertEqual(events[2]['status'], 'upcoming')
        self.assertEqual(events[2]['start_label'], '15:00')

    def test_google_tasks_crud(self):
        google_sync.save_oauth_tokens({
            'access_token': 'valid-tok',
            'expires_at': time.time() + 3600,
        })

        # 1) fetch_google_tasks
        tasks_payload = {
            'items': [
                {
                    'id': 't1',
                    'title': 'مراجعة الأعمدة',
                    'status': 'needsAction',
                    'due': '2026-12-07T00:00:00.000Z',
                    'updated': '2026-12-07T08:00:00.000Z',
                },
                {
                    'id': 't2',
                    'title': 'إرسال المقايسة',
                    'status': 'completed',
                    'updated': '2026-12-07T09:00:00.000Z',
                },
                {
                    'id': 't3',
                    'title': 'محذوفة',
                    'deleted': True,
                    'status': 'needsAction',
                },
            ]
        }
        with mock.patch.object(urllib.request, 'urlopen', return_value=_FakeHTTPResponse(tasks_payload)):
            tasks = google_sync.fetch_google_tasks()
        self.assertEqual(len(tasks), 2)
        self.assertEqual(tasks[0]['id'], 't1')
        self.assertFalse(tasks[0]['done'])
        self.assertEqual(tasks[0]['source'], 'google')
        self.assertEqual(tasks[1]['id'], 't2')
        self.assertTrue(tasks[1]['done'])

        # 2) create_google_task
        req_log = {}

        def _fake_create(req, timeout=15.0):
            req_log['method'] = req.get_method()
            req_log['url'] = req.full_url
            req_log['body'] = json.loads(req.data.decode('utf-8'))
            return _FakeHTTPResponse({
                'id': 't-new-1',
                'title': req_log['body']['title'],
                'status': 'needsAction',
                'due': req_log['body'].get('due', ''),
            })

        with mock.patch.object(urllib.request, 'urlopen', side_effect=_fake_create):
            created = google_sync.create_google_task('مهمة جديدة من راصد', due_today=True)
        self.assertEqual(req_log['method'], 'POST')
        self.assertIn('/lists/@default/tasks', req_log['url'])
        self.assertEqual(req_log['body']['title'], 'مهمة جديدة من راصد')
        self.assertTrue(req_log['body']['due'].startswith(date.today().isoformat()))
        self.assertEqual(created['id'], 't-new-1')
        self.assertEqual(created['source'], 'google')

        # 3) set_google_task_completed (True & False)
        patch_bodies = []

        def _fake_patch(req, timeout=15.0):
            self.assertEqual(req.get_method(), 'PATCH')
            body = json.loads(req.data.decode('utf-8'))
            patch_bodies.append(body)
            return _FakeHTTPResponse({'id': 't-new-1', 'title': 'مهمة جديدة', 'status': body['status']})

        with mock.patch.object(urllib.request, 'urlopen', side_effect=_fake_patch):
            t_done = google_sync.set_google_task_completed('t-new-1', True)
            t_undone = google_sync.set_google_task_completed('t-new-1', False)
        self.assertTrue(t_done['done'])
        self.assertFalse(t_undone['done'])
        self.assertEqual(patch_bodies[0], {'status': 'completed'})
        self.assertEqual(patch_bodies[1], {'status': 'needsAction', 'completed': None})

        # 4) delete_google_task
        def _fake_delete(req, timeout=15.0):
            self.assertEqual(req.get_method(), 'DELETE')
            self.assertIn('/lists/@default/tasks/t-new-1', req.full_url)
            return _FakeHTTPResponse(None, status=204)

        with mock.patch.object(urllib.request, 'urlopen', side_effect=_fake_delete):
            self.assertTrue(google_sync.delete_google_task('t-new-1'))


if __name__ == '__main__':
    unittest.main()
