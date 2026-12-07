# Rasd - Pure-Python Google OAuth2 (PKCE Loopback) + Calendar API v3 + Tasks API v1 Two-Way Sync
import base64
import hashlib
import json
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from datetime import date, datetime, time as dt_time, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import storage

# ---------------------------------------------------------------------------
# Constants & Guided Setup URLs
# ---------------------------------------------------------------------------

GOOGLE_SCOPES = [
    'https://www.googleapis.com/auth/calendar.readonly',
    'https://www.googleapis.com/auth/tasks',
]

GOOGLE_AUTH_URL = 'https://accounts.google.com/o/oauth2/v2/auth'
GOOGLE_TOKEN_URL = 'https://oauth2.googleapis.com/token'
GOOGLE_CALENDAR_PRIMARY_URL = 'https://www.googleapis.com/calendar/v3/calendars/primary'
GOOGLE_CALENDAR_EVENTS_URL = 'https://www.googleapis.com/calendar/v3/calendars/primary/events'
GOOGLE_TASKS_BASE_URL = 'https://tasks.googleapis.com/tasks/v1'

URL_ENABLE_CALENDAR_API = 'https://console.cloud.google.com/apis/library/calendar-json.googleapis.com'
URL_ENABLE_TASKS_API = 'https://console.cloud.google.com/apis/library/tasks.googleapis.com'
URL_OAUTH_CREDENTIALS = 'https://console.cloud.google.com/apis/credentials'
URL_OAUTH_CONSENT = 'https://console.cloud.google.com/apis/credentials/consent'
URL_GOOGLE_CALENDAR_SETTINGS = 'https://calendar.google.com/calendar/u/0/r/settings'

USER_AGENT = 'Rasd-GoogleSync/0.46'

_active_login_lock = threading.Lock()
_active_login_server = None


# ---------------------------------------------------------------------------
# Storage Paths
# ---------------------------------------------------------------------------

def _app_data_dir():
    base = getattr(storage, 'APP_DATA_DIR', None)
    if base is None:
        base = storage.resolve_app_data_dir()
    return Path(base)


def get_oauth_client_path():
    return _app_data_dir() / 'google_oauth_client.json'


def get_oauth_tokens_path():
    return _app_data_dir() / 'google_oauth_tokens.json'


# ---------------------------------------------------------------------------
# Client Config & Token Persistence
# ---------------------------------------------------------------------------

def save_oauth_client(client_id, client_secret=''):
    """Saves OAuth2 client_id and client_secret to APP_DATA_DIR/google_oauth_client.json."""
    clean_id = str(client_id or '').strip()
    clean_secret = str(client_secret or '').strip()
    if not clean_id:
        raise ValueError('client_id is required')
    p = get_oauth_client_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        'client_id': clean_id,
        'client_secret': clean_secret,
    }
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
    return clean_id, clean_secret


def load_oauth_client():
    """Returns (client_id, client_secret) tuple, or ('', '') if not configured."""
    p = get_oauth_client_path()
    if not p.is_file():
        return '', ''
    try:
        data = json.loads(p.read_text(encoding='utf-8'))
        if not isinstance(data, dict):
            return '', ''
        if 'installed' in data and isinstance(data['installed'], dict):
            data = data['installed']
        elif 'web' in data and isinstance(data['web'], dict):
            data = data['web']
        cid = str(data.get('client_id') or '').strip()
        csec = str(data.get('client_secret') or '').strip()
        return cid, csec
    except Exception:
        return '', ''


def import_oauth_client_file(path):
    """Parses a Google credentials.json ('installed' or 'web' or flat dict) and saves it."""
    src = Path(path)
    if not src.is_file():
        raise FileNotFoundError(f'Credentials file not found: {src}')
    try:
        raw = json.loads(src.read_text(encoding='utf-8'))
    except Exception as exc:
        raise ValueError(f'Invalid JSON in credentials file: {exc}') from exc

    if not isinstance(raw, dict):
        raise ValueError('Credentials JSON must be an object')

    section = raw.get('installed') or raw.get('web') or raw
    if not isinstance(section, dict):
        raise ValueError('Missing installed/web OAuth client configuration')

    client_id = str(section.get('client_id') or '').strip()
    client_secret = str(section.get('client_secret') or '').strip()
    if not client_id:
        raise ValueError('Credentials file does not contain client_id')

    return save_oauth_client(client_id, client_secret)


def load_oauth_tokens():
    """Reads stored OAuth2 tokens dict, or returns {}."""
    p = get_oauth_tokens_path()
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_oauth_tokens(tokens):
    """Persists OAuth2 tokens dict to APP_DATA_DIR/google_oauth_tokens.json."""
    if not isinstance(tokens, dict):
        raise ValueError('tokens must be a dict')
    p = get_oauth_tokens_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(tokens, ensure_ascii=False, indent=2), encoding='utf-8')
    return True


def is_google_connected():
    """Returns True if OAuth2 tokens exist with an access_token or refresh_token."""
    tokens = load_oauth_tokens()
    return bool(tokens.get('access_token') or tokens.get('refresh_token'))


def get_connection_status():
    """Returns {'connected': bool, 'has_client': bool, 'email': str, 'error': str}."""
    client_id, _ = load_oauth_client()
    tokens = load_oauth_tokens()
    connected = bool(tokens.get('access_token') or tokens.get('refresh_token'))
    return {
        'connected': connected,
        'has_client': bool(client_id),
        'email': str(tokens.get('account_email') or ''),
        'error': str(tokens.get('last_error') or ''),
    }


def disconnect_google():
    """Deletes google_oauth_tokens.json to disconnect Google account."""
    p = get_oauth_tokens_path()
    try:
        if p.is_file():
            p.unlink()
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# PKCE & OAuth2 Helpers
# ---------------------------------------------------------------------------

def generate_pkce_pair():
    """Generates (code_verifier, code_challenge) using PKCE S256."""
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode('ascii')).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b'=').decode('ascii')
    return verifier, challenge


def build_auth_url(client_id, redirect_uri, code_challenge, state, scopes=None):
    """Builds the Google OAuth2 authorization consent URL with PKCE S256."""
    scope_list = list(scopes) if scopes is not None else list(GOOGLE_SCOPES)
    params = {
        'client_id': client_id,
        'redirect_uri': redirect_uri,
        'response_type': 'code',
        'scope': ' '.join(scope_list),
        'access_type': 'offline',
        'prompt': 'consent',
        'code_challenge': code_challenge,
        'code_challenge_method': 'S256',
        'state': state,
    }
    return f'{GOOGLE_AUTH_URL}?{urllib.parse.urlencode(params)}'


def _http_json_request(url, method='GET', headers=None, json_body=None, form_body=None, timeout=15.0):
    """Performs an HTTP request using stdlib urllib.request and returns parsed JSON (or None on 204)."""
    req_headers = {'User-Agent': USER_AGENT}
    if headers:
        req_headers.update(headers)

    data = None
    if json_body is not None:
        data = json.dumps(json_body).encode('utf-8')
        req_headers.setdefault('Content-Type', 'application/json; charset=utf-8')
    elif form_body is not None:
        data = urllib.parse.urlencode(form_body).encode('utf-8')
        req_headers.setdefault('Content-Type', 'application/x-www-form-urlencoded')

    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, 'status', 200)
            raw = resp.read()
            if status == 204 or not raw:
                return None
            return json.loads(raw.decode('utf-8', errors='replace'))
    except urllib.error.HTTPError as exc:
        body = ''
        try:
            body = exc.read().decode('utf-8', errors='replace')
        except Exception:
            pass
        detail = body
        try:
            parsed = json.loads(body)
            if isinstance(parsed, dict):
                err_obj = parsed.get('error')
                if isinstance(err_obj, dict):
                    detail = err_obj.get('message') or str(err_obj)
                elif isinstance(err_obj, str):
                    desc = parsed.get('error_description') or ''
                    detail = f'{err_obj}: {desc}'.strip(': ')
        except Exception:
            pass
        raise RuntimeError(f'HTTP {exc.code}: {detail or exc.reason}') from exc


def _fetch_account_email(access_token, timeout=10.0):
    """Best-effort fetch of primary calendar ID (usually the user's Google account email)."""
    try:
        data = _http_json_request(
            GOOGLE_CALENDAR_PRIMARY_URL,
            method='GET',
            headers={'Authorization': f'Bearer {access_token}'},
            timeout=timeout,
        )
        if isinstance(data, dict):
            cal_id = str(data.get('id') or '').strip()
            if '@' in cal_id:
                return cal_id
            summary = str(data.get('summary') or '').strip()
            if '@' in summary:
                return summary
    except Exception:
        pass
    return ''


def exchange_code_for_tokens(code, code_verifier, redirect_uri, client_id=None, client_secret=None, timeout=15.0):
    """Exchanges an authorization code + PKCE verifier for OAuth2 tokens and saves them."""
    if not client_id:
        client_id, loaded_secret = load_oauth_client()
        if client_secret is None:
            client_secret = loaded_secret
    if not client_id:
        raise ValueError('Google OAuth client_id is not configured')

    form = {
        'grant_type': 'authorization_code',
        'code': code,
        'code_verifier': code_verifier,
        'redirect_uri': redirect_uri,
        'client_id': client_id,
    }
    if client_secret:
        form['client_secret'] = client_secret

    resp = _http_json_request(GOOGLE_TOKEN_URL, method='POST', form_body=form, timeout=timeout)
    if not isinstance(resp, dict) or not resp.get('access_token'):
        raise RuntimeError('Token exchange did not return access_token')

    expires_in = int(resp.get('expires_in') or 3600)
    access_token = str(resp['access_token'])
    email = _fetch_account_email(access_token, timeout=min(timeout, 10.0))

    existing = load_oauth_tokens()
    tokens = {
        'access_token': access_token,
        'refresh_token': str(resp.get('refresh_token') or existing.get('refresh_token') or ''),
        'expires_at': time.time() + expires_in,
        'account_email': email or str(existing.get('account_email') or ''),
        'token_type': str(resp.get('token_type') or 'Bearer'),
        'scope': str(resp.get('scope') or ' '.join(GOOGLE_SCOPES)),
    }
    save_oauth_tokens(tokens)
    return tokens


def refresh_access_token(timeout=15.0):
    """Refreshes the OAuth2 access token using the stored refresh_token."""
    client_id, client_secret = load_oauth_client()
    tokens = load_oauth_tokens()
    refresh_token = str(tokens.get('refresh_token') or '').strip()
    if not client_id:
        raise RuntimeError('Google OAuth client_id is not configured')
    if not refresh_token:
        raise RuntimeError('No Google refresh_token available; please reconnect')

    form = {
        'grant_type': 'refresh_token',
        'refresh_token': refresh_token,
        'client_id': client_id,
    }
    if client_secret:
        form['client_secret'] = client_secret

    resp = _http_json_request(GOOGLE_TOKEN_URL, method='POST', form_body=form, timeout=timeout)
    if not isinstance(resp, dict) or not resp.get('access_token'):
        raise RuntimeError('Token refresh did not return access_token')

    expires_in = int(resp.get('expires_in') or 3600)
    tokens['access_token'] = str(resp['access_token'])
    tokens['expires_at'] = time.time() + expires_in
    if resp.get('refresh_token'):
        tokens['refresh_token'] = str(resp['refresh_token'])
    tokens.pop('last_error', None)
    save_oauth_tokens(tokens)
    return tokens['access_token']


def get_valid_access_token(timeout=15.0):
    """Returns a valid access token, refreshing automatically if expired."""
    tokens = load_oauth_tokens()
    access_token = str(tokens.get('access_token') or '').strip()
    expires_at = float(tokens.get('expires_at') or 0.0)
    if access_token and expires_at > (time.time() + 60.0):
        return access_token
    if tokens.get('refresh_token'):
        return refresh_access_token(timeout=timeout)
    if access_token and expires_at == 0.0:
        return access_token
    raise RuntimeError('Google account is not connected')


def _stop_previous_login_server():
    global _active_login_server
    with _active_login_lock:
        srv = _active_login_server
        _active_login_server = None
    if srv is not None:
        try:
            srv.shutdown()
            srv.server_close()
        except Exception:
            pass


def start_oauth_login(on_complete=None, timeout_s=180):
    """Starts Desktop Loopback + PKCE OAuth2 login in a background thread.

    Opens Google's consent page in the user's browser, listens on 127.0.0.1:<ephemeral>,
    exchanges the authorization code for tokens, saves them, and calls on_complete(ok, msg).
    """
    client_id, client_secret = load_oauth_client()
    if not client_id:
        msg = 'يرجى استيراد ملف credentials.json أو إدخال Client ID أولاً.'
        if on_complete:
            on_complete(False, msg)
        return None

    _stop_previous_login_server()

    code_verifier, code_challenge = generate_pkce_pair()
    expected_state = secrets.token_urlsafe(24)
    result_box = {'done': False, 'code': None, 'error': None}

    class _CallbackHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return  # silence stderr logging

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path not in ('/callback', '/', ''):
                self.send_response(404)
                self.end_headers()
                return

            qs = urllib.parse.parse_qs(parsed.query)
            err = (qs.get('error') or [''])[0]
            code = (qs.get('code') or [''])[0]
            state = (qs.get('state') or [''])[0]

            if err:
                result_box['error'] = f'OAuth error: {err}'
                result_box['done'] = True
                html = (
                    '<!doctype html><html dir="rtl" lang="ar"><meta charset="utf-8">'
                    '<body style="font-family:sans-serif;background:#0d1117;color:#f85149;padding:40px;text-align:center;">'
                    '<h2>تعذر ربط حساب Google</h2>'
                    f'<p>{err}</p>'
                    '<p style="color:#8b949e;">يمكنك إغلاق هذه الصفحة والعودة إلى تطبيق راصد.</p>'
                    '</body></html>'
                )
            elif state != expected_state:
                result_box['error'] = 'Invalid OAuth state parameter'
                result_box['done'] = True
                html = (
                    '<!doctype html><html dir="rtl" lang="ar"><meta charset="utf-8">'
                    '<body style="font-family:sans-serif;background:#0d1117;color:#f85149;padding:40px;text-align:center;">'
                    '<h2>خطأ في التحقق من الجلسة (State Mismatch)</h2>'
                    '</body></html>'
                )
            elif code:
                result_box['code'] = code
                result_box['done'] = True
                html = (
                    '<!doctype html><html dir="rtl" lang="ar"><meta charset="utf-8">'
                    '<body style="font-family:sans-serif;background:#0d1117;color:#3fb950;padding:40px;text-align:center;">'
                    '<h2>✓ تم ربط حساب Google بنجاح!</h2>'
                    '<p style="color:#c9d1d9;">يمكنك إغلاق هذه النافذة الآن والعودة إلى تطبيق راصد (Rasd).</p>'
                    '</body></html>'
                )
            else:
                self.send_response(400)
                self.end_headers()
                return

            body = html.encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = HTTPServer(('127.0.0.1', 0), _CallbackHandler)
    server.timeout = 0.5
    port = server.server_address[1]
    redirect_uri = f'http://127.0.0.1:{port}/callback'
    auth_url = build_auth_url(client_id, redirect_uri, code_challenge, expected_state)

    with _active_login_lock:
        global _active_login_server
        _active_login_server = server

    def _worker():
        ok = False
        msg = ''
        try:
            webbrowser.open(auth_url)
            deadline = time.time() + max(5.0, float(timeout_s))
            while not result_box['done'] and time.time() < deadline:
                server.handle_request()
            if result_box['error']:
                msg = result_box['error']
            elif not result_box['code']:
                msg = 'انتهت مهلة تسجيل الدخول عبر Google.'
            else:
                tokens = exchange_code_for_tokens(
                    code=result_box['code'],
                    code_verifier=code_verifier,
                    redirect_uri=redirect_uri,
                    client_id=client_id,
                    client_secret=client_secret,
                )
                email = tokens.get('account_email') or ''
                ok = True
                msg = f'تم الربط بنجاح ({email})' if email else 'تم ربط حساب Google بنجاح'
        except Exception as exc:
            ok = False
            msg = str(exc)
        finally:
            try:
                server.server_close()
            except Exception:
                pass
            with _active_login_lock:
                global _active_login_server
                if _active_login_server is server:
                    _active_login_server = None
            if on_complete:
                try:
                    on_complete(ok, msg)
                except Exception:
                    pass

    t = threading.Thread(target=_worker, name='rasd-google-oauth', daemon=True)
    t.start()
    return t


# ---------------------------------------------------------------------------
# Google Calendar API v3
# ---------------------------------------------------------------------------

def _get_local_tz(local_tz=None):
    if local_tz is not None:
        return local_tz
    return datetime.now().astimezone().tzinfo or timezone.utc


def _parse_rfc3339(val, tz):
    s = str(val or '').strip()
    if not s:
        return None
    if s.endswith('Z'):
        s = s[:-1] + '+00:00'
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=tz)
        return dt.astimezone(tz)
    except ValueError:
        return None


def _format_event_status(start_dt, end_dt, now_dt, all_day=False):
    if all_day:
        return 'ongoing', 'طوال اليوم'
    if start_dt <= now_dt < end_dt:
        return 'ongoing', 'جاري الآن'
    if now_dt < start_dt:
        diff_sec = int((start_dt - now_dt).total_seconds())
        mins = max(1, (diff_sec + 30) // 60)
        if mins < 60:
            return 'upcoming', f'بعد {mins} د'
        hrs, rem = divmod(mins, 60)
        if rem == 0:
            return 'upcoming', f'بعد {hrs} س'
        return 'upcoming', f'بعد {hrs} س {rem} د'
    return 'past', 'انتهى'


def fetch_today_calendar_events(target_date=None, now=None, local_tz=None, timeout=15.0):
    """Fetches today's primary Google Calendar events via Calendar API v3."""
    tz = _get_local_tz(local_tz)
    now_dt = now.astimezone(tz) if (now is not None and now.tzinfo is not None) else (
        now.replace(tzinfo=tz) if now is not None else datetime.now(tz)
    )
    tgt_date = target_date if target_date is not None else now_dt.date()

    start_of_day = datetime.combine(tgt_date, dt_time(0, 0, 0), tzinfo=tz)
    end_of_day = datetime.combine(tgt_date, dt_time(23, 59, 59), tzinfo=tz)

    token = get_valid_access_token(timeout=timeout)
    params = urllib.parse.urlencode({
        'singleEvents': 'true',
        'orderBy': 'startTime',
        'timeMin': start_of_day.isoformat(),
        'timeMax': end_of_day.isoformat(),
    })
    url = f'{GOOGLE_CALENDAR_EVENTS_URL}?{params}'
    data = _http_json_request(
        url,
        method='GET',
        headers={'Authorization': f'Bearer {token}'},
        timeout=timeout,
    )
    items = (data or {}).get('items') or []
    events = []

    for item in items:
        if not isinstance(item, dict):
            continue
        if item.get('status') == 'cancelled':
            continue
        start_obj = item.get('start') or {}
        end_obj = item.get('end') or {}

        all_day = False
        start_iso = ''
        end_iso = ''
        start_dt = None
        end_dt = None

        if start_obj.get('dateTime'):
            start_iso = str(start_obj['dateTime'])
            start_dt = _parse_rfc3339(start_iso, tz)
            end_iso = str(end_obj.get('dateTime') or '')
            end_dt = _parse_rfc3339(end_iso, tz) if end_iso else None
        elif start_obj.get('date'):
            all_day = True
            start_iso = str(start_obj['date'])
            end_iso = str(end_obj.get('date') or '')
            try:
                d_start = date.fromisoformat(start_iso[:10])
                start_dt = datetime.combine(d_start, dt_time(0, 0), tzinfo=tz)
            except ValueError:
                start_dt = None
            if end_iso:
                try:
                    d_end = date.fromisoformat(end_iso[:10])
                    end_dt = datetime.combine(d_end, dt_time(0, 0), tzinfo=tz)
                except ValueError:
                    end_dt = None

        if start_dt is None:
            continue
        if end_dt is None or end_dt <= start_dt:
            end_dt = start_dt + (timedelta(days=1) if all_day else timedelta(hours=1))

        # For all-day events, verify tgt_date falls within [start_date, end_date)
        if all_day:
            last_day = (end_dt - timedelta(days=1)).date()
            if not (start_dt.date() <= tgt_date <= last_day):
                continue

        title = str(item.get('summary') or '').strip() or '(بدون عنوان)'
        location = str(item.get('location') or '').strip()
        status, countdown = _format_event_status(start_dt, end_dt, now_dt, all_day=all_day)
        start_label = 'طوال اليوم' if all_day else start_dt.strftime('%H:%M')
        end_label = '' if all_day else end_dt.strftime('%H:%M')

        events.append({
            'uid': str(item.get('id') or ''),
            'title': title,
            'summary': title,
            'location': location,
            'start_iso': start_iso,
            'end_iso': end_iso,
            'start': start_dt,
            'end': end_dt,
            'all_day': all_day,
            'start_label': start_label,
            'start_str': start_label,
            'end_str': end_label,
            'status': status,
            'countdown_text': countdown,
            'source': 'google',
        })

    events.sort(key=lambda e: (0 if e['all_day'] else 1, e['start']))
    return events


# ---------------------------------------------------------------------------
# Google Tasks API v1 (Two-Way Sync)
# ---------------------------------------------------------------------------

def _normalize_google_task(item, tasklist_id='@default'):
    return {
        'id': str(item.get('id') or ''),
        'tasklist_id': str(tasklist_id or '@default'),
        'title': str(item.get('title') or '').strip(),
        'done': (str(item.get('status') or '').lower() == 'completed'),
        'due': str(item.get('due') or ''),
        'source': 'google',
        'updated': str(item.get('updated') or ''),
        'xp': 25,
    }


def fetch_google_tasks(tasklist_id='@default', show_completed=True, show_hidden=False, timeout=15.0):
    """Fetches tasks from Google Tasks API v1 (@default tasklist)."""
    token = get_valid_access_token(timeout=timeout)
    list_id = urllib.parse.quote(str(tasklist_id or '@default'), safe='@')
    params = urllib.parse.urlencode({
        'showCompleted': 'true' if show_completed else 'false',
        'showHidden': 'true' if show_hidden else 'false',
        'maxResults': '100',
    })
    url = f'{GOOGLE_TASKS_BASE_URL}/lists/{list_id}/tasks?{params}'
    data = _http_json_request(
        url,
        method='GET',
        headers={'Authorization': f'Bearer {token}'},
        timeout=timeout,
    )
    items = (data or {}).get('items') or []
    tasks = []
    for item in items:
        if not isinstance(item, dict):
            continue
        if item.get('deleted'):
            continue
        norm = _normalize_google_task(item, tasklist_id=tasklist_id)
        if not norm['title']:
            continue
        tasks.append(norm)
    return tasks


def create_google_task(title, due_today=True, tasklist_id='@default', timeout=15.0):
    """Creates a new task in Google Tasks (@default tasklist)."""
    clean = str(title or '').strip()
    if not clean:
        raise ValueError('Task title cannot be empty')
    token = get_valid_access_token(timeout=timeout)
    list_id = urllib.parse.quote(str(tasklist_id or '@default'), safe='@')
    url = f'{GOOGLE_TASKS_BASE_URL}/lists/{list_id}/tasks'
    payload = {'title': clean}
    if due_today:
        payload['due'] = f'{date.today().isoformat()}T00:00:00.000Z'
    resp = _http_json_request(
        url,
        method='POST',
        headers={'Authorization': f'Bearer {token}'},
        json_body=payload,
        timeout=timeout,
    )
    return _normalize_google_task(resp or {'title': clean}, tasklist_id=tasklist_id)


def set_google_task_completed(task_id, completed, tasklist_id='@default', timeout=15.0):
    """Marks a Google Task completed ('completed') or active ('needsAction')."""
    tid = str(task_id or '').strip()
    if not tid:
        raise ValueError('task_id is required')
    token = get_valid_access_token(timeout=timeout)
    list_id = urllib.parse.quote(str(tasklist_id or '@default'), safe='@')
    safe_tid = urllib.parse.quote(tid, safe='')
    url = f'{GOOGLE_TASKS_BASE_URL}/lists/{list_id}/tasks/{safe_tid}'
    if completed:
        payload = {'status': 'completed'}
    else:
        payload = {'status': 'needsAction', 'completed': None}
    resp = _http_json_request(
        url,
        method='PATCH',
        headers={'Authorization': f'Bearer {token}'},
        json_body=payload,
        timeout=timeout,
    )
    return _normalize_google_task(resp or {'id': tid, 'status': payload['status']}, tasklist_id=tasklist_id)


def delete_google_task(task_id, tasklist_id='@default', timeout=15.0):
    """Deletes a task from Google Tasks."""
    tid = str(task_id or '').strip()
    if not tid:
        raise ValueError('task_id is required')
    token = get_valid_access_token(timeout=timeout)
    list_id = urllib.parse.quote(str(tasklist_id or '@default'), safe='@')
    safe_tid = urllib.parse.quote(tid, safe='')
    url = f'{GOOGLE_TASKS_BASE_URL}/lists/{list_id}/tasks/{safe_tid}'
    _http_json_request(
        url,
        method='DELETE',
        headers={'Authorization': f'Bearer {token}'},
        timeout=timeout,
    )
    return True
