# Rasd - شريط المهام اليومية (Video-Game Daily Quest HUD) + ملف المستخدم + تقويم Google ICS
import json
import os
import re
import threading
import time
import urllib.request
import uuid
from datetime import date, datetime, time as dt_time, timedelta, timezone
from pathlib import Path

try:
    from zoneinfo import ZoneInfo
except Exception:
    ZoneInfo = None

from common import *
import google_sync
import storage
from storage import get_app_setting, set_app_setting

SETTING_USER_DISPLAY_NAME = 'user_display_name'
SETTING_USER_ONBOARDED = 'user_name_onboarded'
SETTING_CALENDAR_ICS_URL = 'google_calendar_ics_url'
SETTING_QUEST_SYNC_MODE = 'quest_sync_mode'

SYNC_MODE_LOCAL = 'local'
SYNC_MODE_ICS = 'ics'
SYNC_MODE_GOOGLE_OAUTH = 'google_oauth'
VALID_SYNC_MODES = (SYNC_MODE_LOCAL, SYNC_MODE_ICS, SYNC_MODE_GOOGLE_OAUTH)

DEFAULT_USER_PLACEHOLDER = 'مستخدم راصد'
CALENDAR_REFRESH_MS = 5 * 60 * 1000  # 5 minutes (ICS)
GOOGLE_OAUTH_REFRESH_MS = 60 * 1000  # 60 seconds (Google OAuth two-way sync)

_WEEKDAY_MAP = {
    'MO': 0, 'TU': 1, 'WE': 2, 'TH': 3, 'FR': 4, 'SA': 5, 'SU': 6,
}

_WINDOWS_TZ_ALIASES = {
    'Egypt Standard Time': 'Africa/Cairo',
    'Arab Standard Time': 'Asia/Riyadh',
    'Arabian Standard Time': 'Asia/Dubai',
    'UTC': 'UTC',
    'GMT Standard Time': 'Europe/London',
    'Eastern Standard Time': 'America/New_York',
    'Pacific Standard Time': 'America/Los_Angeles',
    'Central European Standard Time': 'Europe/Berlin',
}


# ---------------------------------------------------------------------------
# Config & Settings Helpers (config.json + app_settings)
# ---------------------------------------------------------------------------

def _read_config_json():
    cfg_path = getattr(storage, 'CONFIG_FILE', None)
    if not cfg_path:
        return {}
    try:
        p = Path(cfg_path)
        if p.is_file():
            data = json.loads(p.read_text(encoding='utf-8'))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def _write_config_json(data):
    cfg_path = getattr(storage, 'CONFIG_FILE', None)
    if not cfg_path:
        return False
    try:
        p = Path(cfg_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        return True
    except Exception:
        return False


def is_automated_test_env():
    """Returns True when running under pytest or RASD_TEST_HOME."""
    return bool(os.environ.get('RASD_TEST_HOME') or os.environ.get('PYTEST_CURRENT_TEST'))


def load_user_display_name():
    """Reads `user_display_name` from config.json first, falling back to app_settings."""
    raw = _read_config_json()
    if SETTING_USER_DISPLAY_NAME in raw and raw[SETTING_USER_DISPLAY_NAME] is not None:
        return str(raw[SETTING_USER_DISPLAY_NAME]).strip()
    try:
        db_val = get_app_setting(SETTING_USER_DISPLAY_NAME, '')
        if db_val is not None:
            return str(db_val).strip()
    except Exception:
        pass
    return ''


def save_user_display_name(name, onboarded=True):
    """Persists `user_display_name` to config.json and app_settings."""
    clean = str(name or '').strip()
    raw = _read_config_json()
    raw[SETTING_USER_DISPLAY_NAME] = clean
    if onboarded:
        raw[SETTING_USER_ONBOARDED] = True
    _write_config_json(raw)
    try:
        set_app_setting(SETTING_USER_DISPLAY_NAME, clean)
        if onboarded:
            set_app_setting(SETTING_USER_ONBOARDED, '1')
    except Exception:
        pass
    return clean


def is_user_name_onboarded():
    """True if user already has a saved display name or completed/skipped first-run onboarding."""
    if load_user_display_name():
        return True
    raw = _read_config_json()
    if raw.get(SETTING_USER_ONBOARDED):
        return True
    try:
        if str(get_app_setting(SETTING_USER_ONBOARDED, '0')).strip().lower() in ('1', 'true', 'yes'):
            return True
    except Exception:
        pass
    return False


def should_prompt_user_name():
    """True only on real first launch (not under automated tests and not yet onboarded)."""
    return (not is_automated_test_env()) and (not is_user_name_onboarded())


def load_calendar_ics_url():
    """Reads `google_calendar_ics_url` from config.json, falling back to app_settings."""
    raw = _read_config_json()
    if SETTING_CALENDAR_ICS_URL in raw and raw[SETTING_CALENDAR_ICS_URL] is not None:
        return str(raw[SETTING_CALENDAR_ICS_URL]).strip()
    try:
        db_val = get_app_setting(SETTING_CALENDAR_ICS_URL, '')
        if db_val is not None:
            return str(db_val).strip()
    except Exception:
        pass
    return ''


def save_calendar_ics_url(url):
    """Persists `google_calendar_ics_url` to config.json and app_settings."""
    clean = str(url or '').strip()
    raw = _read_config_json()
    raw[SETTING_CALENDAR_ICS_URL] = clean
    _write_config_json(raw)
    try:
        set_app_setting(SETTING_CALENDAR_ICS_URL, clean)
    except Exception:
        pass
    return clean


def load_quest_sync_mode():
    """Reads `quest_sync_mode` ('local' | 'ics' | 'google_oauth').

    Defaults to 'google_oauth' if connected, else 'ics' if ICS URL is configured, else 'local'.
    """
    raw = _read_config_json()
    if SETTING_QUEST_SYNC_MODE in raw and raw[SETTING_QUEST_SYNC_MODE] is not None:
        val = str(raw[SETTING_QUEST_SYNC_MODE]).strip().lower()
        if val in VALID_SYNC_MODES:
            return val
    try:
        db_val = get_app_setting(SETTING_QUEST_SYNC_MODE, '')
        if db_val is not None:
            val = str(db_val).strip().lower()
            if val in VALID_SYNC_MODES:
                return val
    except Exception:
        pass
    try:
        if google_sync.is_google_connected():
            return SYNC_MODE_GOOGLE_OAUTH
    except Exception:
        pass
    if load_calendar_ics_url():
        return SYNC_MODE_ICS
    return SYNC_MODE_LOCAL


def save_quest_sync_mode(mode):
    """Persists `quest_sync_mode` ('local' | 'ics' | 'google_oauth') to config.json and app_settings."""
    clean = str(mode or '').strip().lower()
    if clean not in VALID_SYNC_MODES:
        clean = SYNC_MODE_LOCAL
    raw = _read_config_json()
    raw[SETTING_QUEST_SYNC_MODE] = clean
    _write_config_json(raw)
    try:
        set_app_setting(SETTING_QUEST_SYNC_MODE, clean)
    except Exception:
        pass
    return clean


# ---------------------------------------------------------------------------
# Daily Quests Store (daily_quests.json in APP_DATA_DIR)
# ---------------------------------------------------------------------------

def get_daily_quests_path():
    base = getattr(storage, 'APP_DATA_DIR', None)
    if base is None:
        base = storage.resolve_app_data_dir()
    return Path(base) / 'daily_quests.json'


def get_calendar_cache_path():
    base = getattr(storage, 'APP_DATA_DIR', None)
    if base is None:
        base = storage.resolve_app_data_dir()
    return Path(base) / 'calendar_ics_cache.json'


class DailyQuestStore:
    """Persistent daily quests manager stored in `APP_DATA_DIR/daily_quests.json`."""

    def __init__(self, path=None):
        self._custom_path = Path(path) if path is not None else None

    @property
    def path(self):
        return self._custom_path if self._custom_path is not None else get_daily_quests_path()

    def _today_str(self, today=None):
        d = today if today is not None else date.today()
        return d.isoformat()

    def load(self, today=None, auto_rollover=True):
        today_iso = self._today_str(today)
        p = self.path
        if not p.is_file():
            return []
        try:
            data = json.loads(p.read_text(encoding='utf-8'))
        except Exception:
            return []
        if not isinstance(data, dict):
            return []
        stored_date = str(data.get('date') or '')
        raw_quests = data.get('quests')
        if not isinstance(raw_quests, list):
            return []
        quests = []
        for item in raw_quests:
            if not isinstance(item, dict):
                continue
            title = str(item.get('title') or '').strip()
            if not title:
                continue
            quests.append({
                'id': str(item.get('id') or f'q_{uuid.uuid4().hex[:10]}'),
                'title': title,
                'done': bool(item.get('done', False)),
                'xp': int(item.get('xp', 25) or 25),
                'created_at': str(item.get('created_at') or ''),
            })
        if auto_rollover and stored_date and stored_date != today_iso:
            # Roll over incomplete quests to the new day; archive/drop yesterday's completed ones
            quests = [q for q in quests if not q['done']]
            self.save(quests, today=today)
        return quests

    def save(self, quests, today=None):
        today_iso = self._today_str(today)
        p = self.path
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                'date': today_iso,
                'quests': list(quests),
            }
            p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
            return True
        except Exception:
            return False

    def add_quest(self, title, xp=25, today=None):
        clean = str(title or '').strip()
        if not clean:
            return None
        quests = self.load(today=today)
        item = {
            'id': f'q_{uuid.uuid4().hex[:10]}',
            'title': clean,
            'done': False,
            'xp': max(5, int(xp or 25)),
            'created_at': datetime.now().isoformat(timespec='seconds'),
        }
        quests.append(item)
        self.save(quests, today=today)
        return item

    def toggle_quest(self, quest_id, today=None):
        quests = self.load(today=today)
        target = None
        for q in quests:
            if q['id'] == quest_id:
                q['done'] = not q['done']
                target = dict(q)
                break
        if target is not None:
            self.save(quests, today=today)
        return target

    def delete_quest(self, quest_id, today=None):
        quests = self.load(today=today)
        new_quests = [q for q in quests if q['id'] != quest_id]
        if len(new_quests) == len(quests):
            return False
        self.save(new_quests, today=today)
        return True

    def clear_completed(self, today=None):
        quests = self.load(today=today)
        remaining = [q for q in quests if not q['done']]
        removed = len(quests) - len(remaining)
        if removed > 0:
            self.save(remaining, today=today)
        return removed

    def get_progress(self, today=None):
        quests = self.load(today=today)
        total = len(quests)
        done = sum(1 for q in quests if q.get('done'))
        xp = sum(int(q.get('xp', 25)) for q in quests if q.get('done'))
        max_xp = sum(int(q.get('xp', 25)) for q in quests)
        pct = (done / total * 100.0) if total > 0 else 0.0
        return {
            'done': done,
            'total': total,
            'pct': round(pct, 1),
            'xp': xp,
            'max_xp': max_xp,
        }


# ---------------------------------------------------------------------------
# Pure-Python ICS Parser (RFC 5545 unfolding, TZ/UTC, basic RRULE)
# ---------------------------------------------------------------------------

def _get_local_tz(local_tz=None):
    if local_tz is not None:
        return local_tz
    return datetime.now().astimezone().tzinfo or timezone.utc


def _resolve_tzid(tzid, fallback_tz):
    if not tzid:
        return fallback_tz
    clean = str(tzid).strip().strip('"')
    clean = _WINDOWS_TZ_ALIASES.get(clean, clean)
    if clean.upper() in ('UTC', 'GMT', 'Z'):
        return timezone.utc
    if ZoneInfo is not None:
        try:
            return ZoneInfo(clean)
        except Exception:
            pass
    # Handle fixed offset strings like UTC+02:00 or +0200
    m = re.match(r'^(?:UTC|GMT)?([+-])(\d{2}):?(\d{2})$', clean, re.IGNORECASE)
    if m:
        sign = 1 if m.group(1) == '+' else -1
        hrs, mins = int(m.group(2)), int(m.group(3))
        return timezone(timedelta(minutes=sign * (hrs * 60 + mins)))
    return fallback_tz


def _unescape_ics_text(val):
    if not val:
        return ''
    s = str(val)
    s = s.replace('\\n', ' ').replace('\\N', ' ')
    s = s.replace('\\,', ',').replace('\\;', ';').replace('\\\\', '\\')
    return re.sub(r'\s+', ' ', s).strip()


def unfold_ics_lines(ics_text):
    """Unfolds RFC 5545 folded lines (CRLF/LF followed by single space or tab)."""
    if not ics_text:
        return []
    text = str(ics_text).replace('\r\n', '\n').replace('\r', '\n')
    unfolded = re.sub(r'\n[ \t]', '', text)
    return [line for line in unfolded.split('\n') if line.strip()]


def _parse_ics_prop(line):
    """Splits an ICS content line into (prop_name, params_dict, value)."""
    if ':' not in line:
        return None, {}, ''
    head, val = line.split(':', 1)
    parts = head.split(';')
    name = parts[0].strip().upper()
    params = {}
    for p in parts[1:]:
        if '=' in p:
            pk, pv = p.split('=', 1)
            params[pk.strip().upper()] = pv.strip().strip('"')
    return name, params, val.strip()


def _parse_ics_datetime(val, params, local_tz):
    """Returns (aware_datetime, is_all_day) or (None, False)."""
    if not val:
        return None, False
    val_type = params.get('VALUE', '').upper()
    tzid = params.get('TZID', '')
    s = val.strip()

    # Date-only (all-day): YYYYMMDD
    if val_type == 'DATE' or (len(s) == 8 and s.isdigit()):
        try:
            d = datetime.strptime(s[:8], '%Y%m%d').date()
            return datetime.combine(d, dt_time(0, 0), tzinfo=local_tz), True
        except ValueError:
            return None, False

    # UTC datetime: YYYYMMDDTHHMMSSZ
    if s.endswith('Z') and len(s) >= 16:
        try:
            dt = datetime.strptime(s[:15], '%Y%m%dT%H%M%S').replace(tzinfo=timezone.utc)
            return dt.astimezone(local_tz), False
        except ValueError:
            return None, False

    # Local or TZID datetime: YYYYMMDDTHHMMSS
    if len(s) >= 15 and 'T' in s:
        try:
            naive = datetime.strptime(s[:15], '%Y%m%dT%H%M%S')
            src_tz = _resolve_tzid(tzid, local_tz)
            return naive.replace(tzinfo=src_tz).astimezone(local_tz), False
        except ValueError:
            return None, False

    return None, False


def _parse_rrule(rrule_str):
    rule = {}
    for part in str(rrule_str or '').split(';'):
        if '=' in part:
            k, v = part.split('=', 1)
            rule[k.strip().upper()] = v.strip().upper()
    return rule


def _parse_until_date(until_str, local_tz):
    if not until_str:
        return None
    dt, _ = _parse_ics_datetime(until_str, {}, local_tz)
    return dt.date() if dt else None


def _rrule_matches_date(rrule, start_date, target_date, local_tz):
    """Checks if a basic DAILY/WEEKLY/MONTHLY/YEARLY RRULE generates an occurrence on `target_date`."""
    if target_date < start_date:
        return False
    freq = rrule.get('FREQ', '')
    if not freq:
        return False
    try:
        interval = max(1, int(rrule.get('INTERVAL', '1')))
    except ValueError:
        interval = 1

    until_date = _parse_until_date(rrule.get('UNTIL', ''), local_tz)
    if until_date is not None and target_date > until_date:
        return False

    count = None
    if 'COUNT' in rrule:
        try:
            count = max(1, int(rrule['COUNT']))
        except ValueError:
            count = None

    delta_days = (target_date - start_date).days

    if freq == 'DAILY':
        if delta_days % interval != 0:
            return False
        occ_idx = delta_days // interval
        return count is None or occ_idx < count

    if freq == 'WEEKLY':
        byday_raw = rrule.get('BYDAY', '')
        if byday_raw:
            allowed_days = {_WEEKDAY_MAP[d[-2:]] for d in byday_raw.split(',') if d[-2:] in _WEEKDAY_MAP}
        else:
            allowed_days = {start_date.weekday()}
        if target_date.weekday() not in allowed_days:
            return False
        # Align to Monday of each week
        start_week = start_date - timedelta(days=start_date.weekday())
        target_week = target_date - timedelta(days=target_date.weekday())
        weeks_diff = (target_week - start_week).days // 7
        if weeks_diff % interval != 0:
            return False
        if count is not None:
            # Approximate exact count across allowed_days
            occ = 0
            cur = start_date
            while cur <= target_date:
                wdiff = ((cur - timedelta(days=cur.weekday())) - start_week).days // 7
                if wdiff % interval == 0 and cur.weekday() in allowed_days:
                    occ += 1
                cur += timedelta(days=1)
            if occ > count:
                return False
        return True

    if freq == 'MONTHLY':
        if target_date.day != start_date.day:
            return False
        months_diff = (target_date.year - start_date.year) * 12 + (target_date.month - start_date.month)
        if months_diff < 0 or months_diff % interval != 0:
            return False
        occ_idx = months_diff // interval
        return count is None or occ_idx < count

    if freq == 'YEARLY':
        if (target_date.month, target_date.day) != (start_date.month, start_date.day):
            return False
        years_diff = target_date.year - start_date.year
        if years_diff < 0 or years_diff % interval != 0:
            return False
        occ_idx = years_diff // interval
        return count is None or occ_idx < count

    return False


def _format_countdown(start_dt, end_dt, now_dt, all_day=False):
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


def parse_ics_events_for_date(ics_text, target_date=None, now=None, local_tz=None):
    """Parses an ICS string and returns today's VEVENT occurrences sorted chronologically."""
    tz = _get_local_tz(local_tz)
    now_dt = now.astimezone(tz) if (now is not None and now.tzinfo is not None) else (
        now.replace(tzinfo=tz) if now is not None else datetime.now(tz)
    )
    tgt_date = target_date if target_date is not None else now_dt.date()

    lines = unfold_ics_lines(ics_text)
    events = []
    in_event = False
    in_alarm = False
    cur = {}

    def _finalize_event(ev):
        dtstart_raw = ev.get('DTSTART')
        if not dtstart_raw:
            return
        start_dt, all_day = _parse_ics_datetime(dtstart_raw[1], dtstart_raw[0], tz)
        if start_dt is None:
            return
        dtend_raw = ev.get('DTEND')
        if dtend_raw:
            end_dt, end_all_day = _parse_ics_datetime(dtend_raw[1], dtend_raw[0], tz)
        else:
            end_dt, end_all_day = None, all_day

        if end_dt is None or end_dt <= start_dt:
            if all_day:
                end_dt = start_dt + timedelta(days=1)
            else:
                end_dt = start_dt + timedelta(hours=1)

        duration = end_dt - start_dt
        exdates = ev.get('EXDATES', set())
        matched_start = None

        if ev.get('RRULE'):
            rule = _parse_rrule(ev['RRULE'])
            if _rrule_matches_date(rule, start_dt.date(), tgt_date, tz):
                if tgt_date not in exdates:
                    matched_start = datetime.combine(tgt_date, start_dt.timetz())
        else:
            if all_day:
                # RFC 5545 exclusive DTEND for DATE values
                last_day = (end_dt - timedelta(days=1)).date()
                if start_dt.date() <= tgt_date <= last_day and tgt_date not in exdates:
                    matched_start = datetime.combine(tgt_date, dt_time(0, 0), tzinfo=tz)
            else:
                if start_dt.date() == tgt_date and tgt_date not in exdates:
                    matched_start = start_dt
                elif start_dt.date() < tgt_date < end_dt.date() and tgt_date not in exdates:
                    matched_start = datetime.combine(tgt_date, dt_time(0, 0), tzinfo=tz)

        if matched_start is None:
            return

        matched_end = matched_start + duration
        summary = _unescape_ics_text(ev.get('SUMMARY', '')) or '(بدون عنوان)'
        location = _unescape_ics_text(ev.get('LOCATION', ''))
        status, countdown = _format_countdown(matched_start, matched_end, now_dt, all_day=all_day)
        events.append({
            'uid': ev.get('UID', ''),
            'summary': summary,
            'location': location,
            'start': matched_start,
            'end': matched_end,
            'start_str': 'طوال اليوم' if all_day else matched_start.strftime('%H:%M'),
            'end_str': '' if all_day else matched_end.strftime('%H:%M'),
            'all_day': all_day,
            'status': status,
            'countdown_text': countdown,
        })

    for line in lines:
        upper = line.upper()
        if upper == 'BEGIN:VEVENT':
            in_event = True
            in_alarm = False
            cur = {'EXDATES': set()}
            continue
        if upper == 'END:VEVENT':
            if in_event:
                _finalize_event(cur)
            in_event = False
            in_alarm = False
            cur = {}
            continue
        if not in_event:
            continue
        if upper == 'BEGIN:VALARM':
            in_alarm = True
            continue
        if upper == 'END:VALARM':
            in_alarm = False
            continue
        if in_alarm:
            continue

        name, params, val = _parse_ics_prop(line)
        if not name:
            continue
        if name in ('DTSTART', 'DTEND'):
            cur[name] = (params, val)
        elif name in ('SUMMARY', 'UID', 'LOCATION', 'RRULE'):
            cur[name] = val
        elif name == 'EXDATE':
            for token in val.split(','):
                ex_dt, _ = _parse_ics_datetime(token.strip(), params, tz)
                if ex_dt is not None:
                    cur['EXDATES'].add(ex_dt.date())

    events.sort(key=lambda e: (0 if e['all_day'] else 1, e['start']))
    return events


def get_next_or_ongoing_event(events):
    """Returns the first ongoing event, else the first upcoming event, else None."""
    if not events:
        return None
    for ev in events:
        if ev.get('status') == 'ongoing' and not ev.get('all_day'):
            return ev
    for ev in events:
        if ev.get('status') == 'upcoming':
            return ev
    for ev in events:
        if ev.get('status') == 'ongoing':
            return ev
    return None


def fetch_ics_url(url, timeout=10.0):
    """Fetches an ICS feed URL using stdlib urllib.request (zero external deps)."""
    clean = str(url or '').strip()
    if not (clean.startswith('https://') or clean.startswith('http://')):
        raise ValueError('ICS URL must start with http:// or https://')
    req = urllib.request.Request(
        clean,
        headers={'User-Agent': 'Rasd-QuestHUD/0.46'},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    return raw.decode('utf-8', errors='replace')


def load_cached_ics(expected_url=None):
    p = get_calendar_cache_path()
    if not p.is_file():
        return ''
    try:
        data = json.loads(p.read_text(encoding='utf-8'))
        if not isinstance(data, dict):
            return ''
        if expected_url and str(data.get('url') or '').strip() != str(expected_url).strip():
            return ''
        return str(data.get('ics_text') or '')
    except Exception:
        return ''


def save_cached_ics(url, ics_text):
    p = get_calendar_cache_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            'url': str(url or '').strip(),
            'fetched_at': time.time(),
            'ics_text': str(ics_text or ''),
        }
        p.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# QuestHudMixin for App
# ---------------------------------------------------------------------------

class QuestHudMixin:
    """First-run User Name Onboarding + Persistent Bottom Quest HUD Status Bar + Quest Log Popup."""

    def _quest_store(self):
        if not hasattr(self, '_daily_quest_store') or self._daily_quest_store is None:
            self._daily_quest_store = DailyQuestStore()
        return self._daily_quest_store

    def _init_quest_hud_state(self):
        if not hasattr(self, '_hud_calendar_events'):
            self._hud_calendar_events = []
        if not hasattr(self, '_hud_calendar_error'):
            self._hud_calendar_error = ''
        if not hasattr(self, '_hud_calendar_fetching'):
            self._hud_calendar_fetching = False
        if not hasattr(self, '_hud_last_ics_url'):
            self._hud_last_ics_url = ''
        if not hasattr(self, '_hud_last_sync_mode'):
            self._hud_last_sync_mode = ''
        if not hasattr(self, '_hud_google_tasks'):
            self._hud_google_tasks = []
        if not hasattr(self, '_hud_google_sync_error'):
            self._hud_google_sync_error = ''
        if not hasattr(self, '_hud_ui_queue'):
            self._hud_ui_queue = queue.Queue()
        if not hasattr(self, '_quest_cal_after_id'):
            self._quest_cal_after_id = None
        if not hasattr(self, '_quest_popup'):
            self._quest_popup = None
        if not hasattr(self, '_onboarding_dialog'):
            self._onboarding_dialog = None

    def _is_google_oauth_active(self):
        """True when quest_sync_mode is 'google_oauth' and Google account is connected."""
        if load_quest_sync_mode() != SYNC_MODE_GOOGLE_OAUTH:
            return False
        try:
            return bool(google_sync.is_google_connected())
        except Exception:
            return False

    def _get_active_quests(self):
        self._init_quest_hud_state()
        if self._is_google_oauth_active():
            return list(self._hud_google_tasks)
        return self._quest_store().load()

    def _get_active_progress(self):
        quests = self._get_active_quests()
        total = len(quests)
        done = sum(1 for q in quests if q.get('done'))
        xp = sum(int(q.get('xp', 25) or 25) for q in quests if q.get('done'))
        max_xp = sum(int(q.get('xp', 25) or 25) for q in quests)
        pct = (done / total * 100.0) if total > 0 else 0.0
        return {
            'done': done,
            'total': total,
            'pct': round(pct, 1),
            'xp': xp,
            'max_xp': max_xp,
        }

    def _drain_hud_ui_queue(self):
        self._init_quest_hud_state()
        while True:
            try:
                fn = self._hud_ui_queue.get_nowait()
            except queue.Empty:
                break
            try:
                fn()
            except Exception:
                pass

    def _run_on_ui_thread(self, fn):
        self._init_quest_hud_state()
        self._hud_ui_queue.put(fn)
        try:
            if self.winfo_exists():
                self.after(0, self._drain_hud_ui_queue)
        except Exception:
            pass

    def _schedule_ui_queue_poll(self, attempts=40):
        """Main-thread poller so background completions apply even without mainloop()."""
        def _poll(rem=attempts):
            self._drain_hud_ui_queue()
            if rem > 0 and (self._hud_calendar_fetching or not self._hud_ui_queue.empty()):
                try:
                    if self.winfo_exists():
                        self.after(25, lambda: _poll(rem - 1))
                except Exception:
                    pass
        try:
            if self.winfo_exists():
                self.after(25, _poll)
        except Exception:
            pass

    def add_quest_item(self, title):
        """Adds a task in active mode (Google Tasks in google_oauth mode, else local DailyQuestStore)."""
        self._init_quest_hud_state()
        clean = str(title or '').strip()
        if not clean:
            return None
        if self._is_google_oauth_active():
            temp_id = f'pending_{uuid.uuid4().hex[:10]}'
            item = {
                'id': temp_id,
                'tasklist_id': '@default',
                'title': clean,
                'done': False,
                'due': f'{date.today().isoformat()}T00:00:00.000Z',
                'source': 'google',
                'updated': '',
                'xp': 25,
            }
            self._hud_google_tasks.append(item)
            self.refresh_quest_hud(fetch_calendar=False)

            def _worker():
                try:
                    created = google_sync.create_google_task(clean, due_today=True)
                    def _apply():
                        for idx, t in enumerate(self._hud_google_tasks):
                            if t.get('id') == temp_id:
                                self._hud_google_tasks[idx] = created
                                break
                        self._hud_google_sync_error = ''
                        self.refresh_quest_hud(fetch_calendar=False)
                    self._run_on_ui_thread(_apply)
                except Exception as exc:
                    self._hud_google_sync_error = str(exc)

            self._schedule_ui_queue_poll()
            threading.Thread(target=_worker, name='rasd-gtask-add', daemon=True).start()
            return item

        item = self._quest_store().add_quest(clean)
        self.refresh_quest_hud(fetch_calendar=False)
        return item

    def toggle_quest_item(self, quest_id):
        """Toggles completion in active mode (delegates to Google Tasks in google_oauth mode)."""
        self._init_quest_hud_state()
        if self._is_google_oauth_active():
            target = None
            for t in self._hud_google_tasks:
                if t.get('id') == quest_id:
                    t['done'] = not bool(t.get('done'))
                    target = dict(t)
                    break
            if target is None:
                return None
            self.refresh_quest_hud(fetch_calendar=False)
            new_done = bool(target['done'])
            tlist = target.get('tasklist_id') or '@default'
            if not str(quest_id).startswith('pending_'):
                def _worker():
                    try:
                        google_sync.set_google_task_completed(quest_id, new_done, tasklist_id=tlist)
                        self._hud_google_sync_error = ''
                    except Exception as exc:
                        self._hud_google_sync_error = str(exc)
                threading.Thread(target=_worker, name='rasd-gtask-toggle', daemon=True).start()
            return target

        res = self._quest_store().toggle_quest(quest_id)
        self.refresh_quest_hud(fetch_calendar=False)
        return res

    def delete_quest_item(self, quest_id):
        """Deletes a task in active mode (delegates to Google Tasks in google_oauth mode)."""
        self._init_quest_hud_state()
        if self._is_google_oauth_active():
            target = None
            remaining = []
            for t in self._hud_google_tasks:
                if t.get('id') == quest_id and target is None:
                    target = t
                else:
                    remaining.append(t)
            if target is None:
                return False
            self._hud_google_tasks = remaining
            self.refresh_quest_hud(fetch_calendar=False)
            tlist = target.get('tasklist_id') or '@default'
            if not str(quest_id).startswith('pending_'):
                def _worker():
                    try:
                        google_sync.delete_google_task(quest_id, tasklist_id=tlist)
                        self._hud_google_sync_error = ''
                    except Exception as exc:
                        self._hud_google_sync_error = str(exc)
                threading.Thread(target=_worker, name='rasd-gtask-del', daemon=True).start()
            return True

        ok = self._quest_store().delete_quest(quest_id)
        self.refresh_quest_hud(fetch_calendar=False)
        return ok

    def clear_completed_quests(self):
        """Clears completed tasks in active mode."""
        self._init_quest_hud_state()
        if self._is_google_oauth_active():
            completed = [t for t in self._hud_google_tasks if t.get('done')]
            if not completed:
                return 0
            self._hud_google_tasks = [t for t in self._hud_google_tasks if not t.get('done')]
            self.refresh_quest_hud(fetch_calendar=False)

            def _worker():
                for t in completed:
                    tid = str(t.get('id') or '')
                    if tid and not tid.startswith('pending_'):
                        try:
                            google_sync.delete_google_task(tid, tasklist_id=t.get('tasklist_id') or '@default')
                        except Exception as exc:
                            self._hud_google_sync_error = str(exc)

            threading.Thread(target=_worker, name='rasd-gtask-clear', daemon=True).start()
            return len(completed)

        removed = self._quest_store().clear_completed()
        self.refresh_quest_hud(fetch_calendar=False)
        return removed

    # ------------------------------------------------------------------
    # Persistent Bottom HUD Status Bar
    # ------------------------------------------------------------------
    def _build_quest_hud_bar(self):
        self._init_quest_hud_state()
        old = getattr(self, '_quest_hud_bar', None)
        if old is not None:
            try:
                if old.winfo_exists():
                    old.destroy()
            except tk.TclError:
                pass

        bar = tk.Frame(
            self,
            bg=BG_HEADER,
            height=32,
            highlightbackground=BORDER_DIM,
            highlightthickness=1,
        )
        bar._rasd_natural_layout = True
        bar.pack(side='bottom', fill='x', padx=2, pady=(0, 2))
        bar.pack_propagate(False)
        self._quest_hud_bar = bar

        # Right side: User Profile Chip + Explorer context status
        right_box = tk.Frame(bar, bg=BG_HEADER)
        right_box._rasd_natural_layout = True
        right_box.pack(side='right', fill='y', padx=(6, 6))
        self._hud_right_box = right_box

        self._hud_user_btn = tk.Button(
            right_box,
            text='',
            command=lambda: self.show_user_name_dialog(edit_mode=True),
            bg=BG_PANEL,
            fg=ACCENT_CYAN,
            activebackground=BG_SELECTED,
            activeforeground=ACCENT_MATRIX,
            relief='solid',
            borderwidth=1,
            font=(TERM_FONT, 8, 'bold'),
            padx=9,
            pady=1,
            cursor='hand2',
        )
        self._hud_user_btn._rasd_no_translate = True
        self._hud_user_btn.pack(side='right', pady=4, padx=(4, 0))

        self._hud_context_lbl = tk.Label(
            right_box,
            text='',
            bg=BG_HEADER,
            fg=FG_MUTED,
            font=(TERM_FONT, 8),
            anchor='e',
        )
        self._hud_context_lbl._rasd_no_translate = True
        self._hud_context_lbl.pack(side='right', padx=(6, 8))

        # Left / Center: Video-Game-Style Daily Quest Ticker
        quest_chip = tk.Frame(
            bar,
            bg=BG_PANEL,
            highlightbackground=BORDER_DIM,
            highlightthickness=1,
            cursor='hand2',
        )
        quest_chip._rasd_natural_layout = True
        quest_chip.pack(side='left', fill='y', padx=(6, 6), pady=3)
        self._hud_quest_chip = quest_chip

        self._hud_progress_canvas = tk.Canvas(
            quest_chip,
            width=54,
            height=8,
            bg=BG_VOID,
            highlightthickness=1,
            highlightbackground=BORDER_DIM,
            cursor='hand2',
        )
        self._hud_progress_canvas._no_global_scroll = True
        self._hud_progress_canvas.pack(side='left', padx=(8, 6), pady=7)

        self._hud_quest_lbl = tk.Label(
            quest_chip,
            text='',
            bg=BG_PANEL,
            fg=ACCENT_MATRIX,
            font=(TERM_FONT, 8, 'bold'),
            cursor='hand2',
        )
        self._hud_quest_lbl._rasd_no_translate = True
        self._hud_quest_lbl.pack(side='left', padx=(0, 6))

        self._hud_sep_lbl = tk.Label(
            quest_chip,
            text='·',
            bg=BG_PANEL,
            fg=FG_MUTED,
            font=(MONO_FONT, 9, 'bold'),
            cursor='hand2',
        )
        self._hud_sep_lbl.pack(side='left', padx=(0, 6))

        self._hud_cal_lbl = tk.Label(
            quest_chip,
            text='',
            bg=BG_PANEL,
            fg=ACCENT_CYAN,
            font=(TERM_FONT, 8, 'bold'),
            cursor='hand2',
        )
        self._hud_cal_lbl._rasd_no_translate = True
        self._hud_cal_lbl.pack(side='left', padx=(0, 9))

        def _on_chip_enter(_e=None):
            try:
                quest_chip.configure(highlightbackground=ACCENT_MATRIX, bg=BG_SELECTED)
                for w in (self._hud_quest_lbl, self._hud_sep_lbl, self._hud_cal_lbl):
                    w.configure(bg=BG_SELECTED)
            except tk.TclError:
                pass

        def _on_chip_leave(_e=None):
            try:
                quest_chip.configure(highlightbackground=BORDER_DIM, bg=BG_PANEL)
                for w in (self._hud_quest_lbl, self._hud_sep_lbl, self._hud_cal_lbl):
                    w.configure(bg=BG_PANEL)
            except tk.TclError:
                pass

        def _on_chip_click(_e=None):
            self.toggle_quest_log_popup()

        for w in (quest_chip, self._hud_progress_canvas, self._hud_quest_lbl, self._hud_sep_lbl, self._hud_cal_lbl):
            w.bind('<Enter>', _on_chip_enter)
            w.bind('<Leave>', _on_chip_leave)
            w.bind('<Button-1>', _on_chip_click)

        # Load cached ICS events immediately if in ICS mode
        sync_mode = load_quest_sync_mode()
        self._hud_last_sync_mode = sync_mode
        ics_url = load_calendar_ics_url()
        self._hud_last_ics_url = ics_url
        if sync_mode == SYNC_MODE_ICS and ics_url:
            cached = load_cached_ics(expected_url=ics_url)
            if cached:
                self._hud_calendar_events = parse_ics_events_for_date(cached)

        self.refresh_quest_hud(fetch_calendar=False)

        # Schedule periodic background refresh in real runtime
        if not is_automated_test_env():
            self._schedule_calendar_refresh(initial_delay_ms=2500)

        return bar

    def _quest_hud_set_visible(self, visible):
        bar = getattr(self, '_quest_hud_bar', None)
        if bar is None:
            return
        try:
            if not bar.winfo_exists():
                return
            if visible:
                if not bar.winfo_manager():
                    # Pack before other children so side='bottom' always anchors at the very bottom edge
                    siblings = [w for w in self.winfo_children() if w is not bar and w.winfo_manager() == 'pack']
                    if siblings:
                        bar.pack(side='bottom', fill='x', padx=2, pady=(0, 2), before=siblings[0])
                    else:
                        bar.pack(side='bottom', fill='x', padx=2, pady=(0, 2))
            else:
                self._close_quest_log_popup()
                if bar.winfo_manager():
                    bar.pack_forget()
        except tk.TclError:
            pass

    def _quest_hud_on_screen_change(self, screen_name):
        vis = screen_name not in ('show_lock_screen', 'show_welcome')
        self._quest_hud_set_visible(vis)
        if screen_name not in ('build_explorer', 'show_collection', 'show_files_collection', 'show_specialty', 'show_folder_mode'):
            self.set_hud_context_status('')
        if vis:
            self.refresh_quest_hud(fetch_calendar=False)

    def set_hud_context_status(self, text):
        lbl = getattr(self, '_hud_context_lbl', None)
        if lbl is None:
            return
        try:
            if lbl.winfo_exists():
                lbl.configure(text=str(text or ''))
        except tk.TclError:
            pass

    def _quest_hud_restyle(self):
        bar = getattr(self, '_quest_hud_bar', None)
        if bar is None:
            return
        try:
            if not bar.winfo_exists():
                return
            bar.configure(bg=BG_HEADER, highlightbackground=BORDER_DIM)
            if getattr(self, '_hud_right_box', None) and self._hud_right_box.winfo_exists():
                self._hud_right_box.configure(bg=BG_HEADER)
            if getattr(self, '_hud_user_btn', None) and self._hud_user_btn.winfo_exists():
                self._hud_user_btn.configure(
                    bg=BG_PANEL, fg=ACCENT_CYAN,
                    activebackground=BG_SELECTED, activeforeground=ACCENT_MATRIX,
                )
            if getattr(self, '_hud_context_lbl', None) and self._hud_context_lbl.winfo_exists():
                self._hud_context_lbl.configure(bg=BG_HEADER, fg=FG_MUTED)
            if getattr(self, '_hud_quest_chip', None) and self._hud_quest_chip.winfo_exists():
                self._hud_quest_chip.configure(bg=BG_PANEL, highlightbackground=BORDER_DIM)
            if getattr(self, '_hud_progress_canvas', None) and self._hud_progress_canvas.winfo_exists():
                self._hud_progress_canvas.configure(bg=BG_VOID, highlightbackground=BORDER_DIM)
            if getattr(self, '_hud_quest_lbl', None) and self._hud_quest_lbl.winfo_exists():
                self._hud_quest_lbl.configure(bg=BG_PANEL, fg=ACCENT_MATRIX)
            if getattr(self, '_hud_sep_lbl', None) and self._hud_sep_lbl.winfo_exists():
                self._hud_sep_lbl.configure(bg=BG_PANEL, fg=FG_MUTED)
            if getattr(self, '_hud_cal_lbl', None) and self._hud_cal_lbl.winfo_exists():
                self._hud_cal_lbl.configure(bg=BG_PANEL, fg=ACCENT_CYAN)
            self.refresh_quest_hud(fetch_calendar=False)
        except tk.TclError:
            pass

    def _draw_hud_progress_bar(self, pct):
        cv = getattr(self, '_hud_progress_canvas', None)
        if cv is None:
            return
        try:
            if not cv.winfo_exists():
                return
            cv.delete('all')
            w = 54
            h = 8
            fill_w = max(0, min(w, int(round(w * (pct / 100.0)))))
            if fill_w > 0:
                col = ACCENT_MATRIX if pct < 100 else ACCENT_CYAN
                cv.create_rectangle(0, 0, fill_w, h, fill=col, outline='')
        except tk.TclError:
            pass

    def refresh_quest_hud(self, fetch_calendar=False):
        """Refreshes User Name, Daily Quest progress, and Today's Calendar ticker live."""
        self._init_quest_hud_state()

        # 1) User Display Name
        user_name = load_user_display_name() or DEFAULT_USER_PLACEHOLDER
        user_btn = getattr(self, '_hud_user_btn', None)
        if user_btn is not None:
            try:
                if user_btn.winfo_exists():
                    user_btn.configure(text=RLM + f'👤 {user_name}')
            except tk.TclError:
                pass

        # 2) Daily Quests Progress
        prog = self._get_active_progress()
        done, total, pct = prog['done'], prog['total'], prog['pct']
        if total == 0:
            q_text = RLM + '⚔ مهام اليوم [0/0] · أضف مهمة'
        elif done == total:
            q_text = RLM + f'🏆 مهام اليوم [{done}/{total}] مكتمل!'
        else:
            q_text = RLM + f'⚔ مهام اليوم [{done}/{total}]'

        quest_lbl = getattr(self, '_hud_quest_lbl', None)
        if quest_lbl is not None:
            try:
                if quest_lbl.winfo_exists():
                    quest_lbl.configure(
                        text=q_text,
                        fg=ACCENT_CYAN if (total > 0 and done == total) else ACCENT_MATRIX,
                    )
            except tk.TclError:
                pass
        self._draw_hud_progress_bar(pct)

        # 3) Google Calendar / Sync Ticker
        sync_mode = load_quest_sync_mode()
        mode_changed = (sync_mode != self._hud_last_sync_mode)
        if mode_changed:
            self._hud_last_sync_mode = sync_mode
            self._hud_calendar_error = ''
            if sync_mode == SYNC_MODE_LOCAL:
                self._hud_calendar_events = []

        ics_url = load_calendar_ics_url()
        url_changed = (ics_url != self._hud_last_ics_url)
        if url_changed:
            self._hud_last_ics_url = ics_url
            if sync_mode == SYNC_MODE_ICS:
                self._hud_calendar_error = ''
                if ics_url:
                    cached = load_cached_ics(expected_url=ics_url)
                    self._hud_calendar_events = parse_ics_events_for_date(cached) if cached else []
                else:
                    self._hud_calendar_events = []
        elif mode_changed and sync_mode == SYNC_MODE_ICS and ics_url:
            cached = load_cached_ics(expected_url=ics_url)
            self._hud_calendar_events = parse_ics_events_for_date(cached) if cached else []

        oauth_connected = False
        if sync_mode == SYNC_MODE_GOOGLE_OAUTH:
            try:
                oauth_connected = bool(google_sync.is_google_connected())
            except Exception:
                oauth_connected = False

        if sync_mode == SYNC_MODE_LOCAL:
            cal_text = RLM + '📋 وضع محلي'
            cal_fg = FG_MUTED
        elif sync_mode == SYNC_MODE_GOOGLE_OAUTH and not oauth_connected:
            cal_text = RLM + '📅 ربط حساب Google'
            cal_fg = FG_MUTED
        elif sync_mode == SYNC_MODE_ICS and not ics_url:
            cal_text = RLM + '📅 ربط تقويم Google'
            cal_fg = FG_MUTED
        else:
            # Refresh countdowns against current time
            events = self._hud_calendar_events
            next_ev = get_next_or_ongoing_event(events)
            if next_ev is not None:
                title_short = next_ev.get('summary') or next_ev.get('title') or ''
                if len(title_short) > 28:
                    title_short = title_short[:27] + '…'
                if next_ev['status'] == 'ongoing' and not next_ev['all_day']:
                    cal_text = RLM + f"🔴 جاري الآن: {title_short}"
                    cal_fg = ACCENT_AMBER
                elif next_ev['all_day']:
                    cal_text = RLM + f"📅 اليوم: {title_short}"
                    cal_fg = ACCENT_CYAN
                else:
                    start_lbl = next_ev.get('start_str') or next_ev.get('start_label') or ''
                    cal_text = RLM + f"📅 التالي {start_lbl}: {title_short}"
                    cal_fg = ACCENT_CYAN
            elif self._hud_calendar_fetching:
                cal_text = RLM + '📅 جاري تحديث التقويم...'
                cal_fg = FG_MUTED
            elif self._hud_calendar_error:
                cal_text = RLM + '📅 تعذر تحديث التقويم'
                cal_fg = ACCENT_AMBER
            else:
                cal_text = RLM + '📅 لا توجد مواعيد متبقية اليوم'
                cal_fg = FG_MUTED

        cal_lbl = getattr(self, '_hud_cal_lbl', None)
        if cal_lbl is not None:
            try:
                if cal_lbl.winfo_exists():
                    cal_lbl.configure(text=cal_text, fg=cal_fg)
            except tk.TclError:
                pass

        # 4) Re-render popup if open
        if getattr(self, '_quest_popup', None) is not None:
            try:
                if self._quest_popup.winfo_exists():
                    self._render_quest_popup_body()
            except tk.TclError:
                pass

        # 5) Trigger background fetch if requested or config changed (never in local mode)
        if sync_mode == SYNC_MODE_GOOGLE_OAUTH and oauth_connected:
            if fetch_calendar or (mode_changed and not is_automated_test_env()):
                self.fetch_calendar_events_async()
        elif sync_mode == SYNC_MODE_ICS and ics_url:
            if fetch_calendar or ((url_changed or mode_changed) and not is_automated_test_env()):
                self.fetch_calendar_events_async()

    # ------------------------------------------------------------------
    # Background Sync Refresh (60s Google OAuth / 5m ICS / Off in Local)
    # ------------------------------------------------------------------
    def _schedule_calendar_refresh(self, initial_delay_ms=None):
        self._init_quest_hud_state()
        if self._quest_cal_after_id:
            try:
                self.after_cancel(self._quest_cal_after_id)
            except Exception:
                pass
            self._quest_cal_after_id = None

        sync_mode = load_quest_sync_mode()
        interval_ms = GOOGLE_OAUTH_REFRESH_MS if sync_mode == SYNC_MODE_GOOGLE_OAUTH else CALENDAR_REFRESH_MS
        delay = initial_delay_ms if initial_delay_ms is not None else interval_ms

        def _tick():
            self._quest_cal_after_id = None
            try:
                if not self.winfo_exists():
                    return
            except tk.TclError:
                return
            cur_mode = load_quest_sync_mode()
            if cur_mode == SYNC_MODE_GOOGLE_OAUTH and google_sync.is_google_connected():
                self.fetch_calendar_events_async()
            elif cur_mode == SYNC_MODE_ICS and load_calendar_ics_url():
                self.fetch_calendar_events_async()
            next_interval = GOOGLE_OAUTH_REFRESH_MS if cur_mode == SYNC_MODE_GOOGLE_OAUTH else CALENDAR_REFRESH_MS
            self._schedule_calendar_refresh(initial_delay_ms=next_interval)

        try:
            self._quest_cal_after_id = self.after(delay, _tick)
        except tk.TclError:
            pass

    def sync_google_oauth_async(self):
        """Fetches BOTH today's Google Calendar events AND Google Tasks in a background thread."""
        self._init_quest_hud_state()
        if self._hud_calendar_fetching or not google_sync.is_google_connected():
            return
        self._hud_calendar_fetching = True
        self._hud_calendar_error = ''
        self._hud_google_sync_error = ''

        def _worker():
            cal_err = ''
            tasks_err = ''
            events = None
            tasks = None
            try:
                events = google_sync.fetch_today_calendar_events(timeout=15.0)
            except Exception as exc:
                cal_err = str(exc)
            try:
                tasks = google_sync.fetch_google_tasks(timeout=15.0)
            except Exception as exc:
                tasks_err = str(exc)

            def _apply():
                self._hud_calendar_fetching = False
                if events is not None:
                    self._hud_calendar_events = events
                    self._hud_calendar_error = ''
                else:
                    self._hud_calendar_error = cal_err or 'fetch_failed'
                if tasks is not None:
                    self._hud_google_tasks = tasks
                    self._hud_google_sync_error = ''
                else:
                    self._hud_google_sync_error = tasks_err or 'tasks_fetch_failed'
                try:
                    if self.winfo_exists():
                        self.refresh_quest_hud(fetch_calendar=False)
                except tk.TclError:
                    pass

            self._run_on_ui_thread(_apply)

        self._schedule_ui_queue_poll()
        threading.Thread(target=_worker, name='rasd-google-oauth-sync', daemon=True).start()

    def fetch_calendar_events_async(self):
        self._init_quest_hud_state()
        sync_mode = load_quest_sync_mode()
        if sync_mode == SYNC_MODE_LOCAL:
            return
        if sync_mode == SYNC_MODE_GOOGLE_OAUTH:
            self.sync_google_oauth_async()
            return
        url = load_calendar_ics_url()
        if not url or self._hud_calendar_fetching:
            return
        self._hud_calendar_fetching = True
        self._hud_calendar_error = ''

        def _worker():
            err = ''
            events = None
            try:
                ics_text = fetch_ics_url(url, timeout=10.0)
                save_cached_ics(url, ics_text)
                events = parse_ics_events_for_date(ics_text)
            except Exception as exc:
                err = str(exc)

            def _apply():
                self._hud_calendar_fetching = False
                if events is not None:
                    self._hud_calendar_events = events
                    self._hud_calendar_error = ''
                else:
                    self._hud_calendar_error = err or 'fetch_failed'
                try:
                    if self.winfo_exists():
                        self.refresh_quest_hud(fetch_calendar=False)
                except tk.TclError:
                    pass

            self._run_on_ui_thread(_apply)

        self._schedule_ui_queue_poll()
        threading.Thread(target=_worker, name='rasd-quest-ics', daemon=True).start()

    # ------------------------------------------------------------------
    # First-Run User Name Onboarding Dialog
    # ------------------------------------------------------------------
    def maybe_show_user_onboarding(self, force=False):
        """Shows the first-run name prompt unless already onboarded or running automated tests."""
        if not force and not should_prompt_user_name():
            return None
        return self.show_user_name_dialog(edit_mode=False)

    def show_user_name_dialog(self, edit_mode=False):
        """Sleek themed dialog: 'أهلاً بك في راصد — اسمك إيه؟' (or quick profile edit)."""
        self._init_quest_hud_state()
        old = getattr(self, '_onboarding_dialog', None)
        if old is not None:
            try:
                if old.winfo_exists():
                    old.lift()
                    old.focus_force()
                    return old
            except tk.TclError:
                pass

        dlg = tk.Toplevel(self)
        dlg.withdraw()
        dlg.title('Rasd // ملف المستخدم' if edit_mode else 'أهلاً بك في راصد')
        dlg.configure(bg=BG_VOID)
        dlg.transient(self)
        dlg.resizable(False, False)
        self._onboarding_dialog = dlg

        card = tk.Frame(dlg, bg=BG_PANEL, highlightbackground=ACCENT_MATRIX, highlightthickness=1)
        card._rasd_natural_layout = True
        card.pack(fill='both', expand=True, padx=8, pady=8)

        hdr = tk.Frame(card, bg=BG_HEADER, height=34)
        hdr.pack(fill='x')
        hdr.pack_propagate(False)
        tk.Label(
            hdr,
            text=' [>_ RASD // USER_PROFILE]',
            bg=BG_HEADER, fg=ACCENT_MATRIX, font=(MONO_FONT, 9, 'bold'),
        ).pack(side='left', padx=8)

        body = tk.Frame(card, bg=BG_PANEL)
        body.pack(fill='both', expand=True, padx=20, pady=(16, 14))

        heading_txt = 'تعديل اسم المستخدم' if edit_mode else 'أهلاً بك في راصد — اسمك إيه؟'
        tk.Label(
            body,
            text=RLM + heading_txt,
            bg=BG_PANEL, fg=ACCENT_CYAN, font=(TERM_FONT, 13, 'bold'), anchor='e', justify='right',
        ).pack(fill='x', pady=(0, 6))

        sub_txt = 'سيظهر اسمك في شريط الحالة السفلي ويمكنك تعديله في أي وقت من الإعدادات.'
        tk.Label(
            body,
            text=RLM + sub_txt,
            bg=BG_PANEL, fg=FG_MUTED, font=(TERM_FONT, 9), anchor='e', justify='right', wraplength=360,
        ).pack(fill='x', pady=(0, 12))

        name_var = tk.StringVar(value=load_user_display_name())
        entry = tk.Entry(
            body,
            textvariable=name_var,
            bg=BG_VOID,
            fg=ACCENT_MATRIX,
            insertbackground=ACCENT_MATRIX,
            relief='solid',
            borderwidth=1,
            font=(TERM_FONT, 11, 'bold'),
            justify='right',
        )
        entry.pack(fill='x', ipady=6, pady=(0, 14))
        dlg._name_entry = entry

        btn_row = tk.Frame(body, bg=BG_PANEL)
        btn_row.pack(fill='x')

        def _save_and_close(_e=None):
            save_user_display_name(name_var.get(), onboarded=True)
            self._onboarding_dialog = None
            try:
                dlg.destroy()
            except tk.TclError:
                pass
            self.refresh_quest_hud(fetch_calendar=False)

        def _skip_and_close(_e=None):
            if not edit_mode:
                save_user_display_name(load_user_display_name(), onboarded=True)
            self._onboarding_dialog = None
            try:
                dlg.destroy()
            except tk.TclError:
                pass
            self.refresh_quest_hud(fetch_calendar=False)

        start_btn = tk.Button(
            btn_row,
            text=RLM + ('حفظ' if edit_mode else 'ابدأ'),
            command=_save_and_close,
            bg=ACCENT_MATRIX,
            fg=BG_VOID,
            activebackground=ACCENT_CYAN,
            activeforeground=BG_VOID,
            relief='solid',
            borderwidth=1,
            font=(TERM_FONT, 10, 'bold'),
            padx=18,
            pady=4,
            cursor='hand2',
        )
        start_btn.pack(side='right', padx=(6, 0))
        dlg._start_btn = start_btn

        skip_btn = tk.Button(
            btn_row,
            text=RLM + ('إلغاء' if edit_mode else 'تخطي'),
            command=_skip_and_close,
            bg=BG_HEADER,
            fg=FG_MUTED,
            activebackground=BG_SELECTED,
            activeforeground=FG_PRIMARY,
            relief='solid',
            borderwidth=1,
            font=(TERM_FONT, 9),
            padx=12,
            pady=4,
            cursor='hand2',
        )
        skip_btn.pack(side='right', padx=(6, 0))
        dlg._skip_btn = skip_btn

        if edit_mode and hasattr(self, 'open_settings_dialog'):
            tk.Button(
                btn_row,
                text=RLM + '⚙ الإعدادات',
                command=lambda: (_skip_and_close(), self.open_settings_dialog()),
                bg=BG_HEADER,
                fg=ACCENT_CYAN,
                activebackground=BG_SELECTED,
                activeforeground=ACCENT_MATRIX,
                relief='solid',
                borderwidth=1,
                font=(TERM_FONT, 9),
                padx=10,
                pady=4,
                cursor='hand2',
            ).pack(side='left')

        entry.bind('<Return>', _save_and_close)
        dlg.bind('<Escape>', _skip_and_close)
        dlg.protocol('WM_DELETE_WINDOW', _skip_and_close)

        # Center over parent window
        dlg.update_idletasks()
        w, h = 420, 215
        try:
            px = self.winfo_rootx() + max(0, (self.winfo_width() - w) // 2)
            py = self.winfo_rooty() + max(0, (self.winfo_height() - h) // 2)
        except Exception:
            px, py = 200, 200
        dlg.geometry(f'{w}x{h}+{px}+{py}')
        dlg.deiconify()
        dlg.lift()
        dlg.update_idletasks()
        try:
            entry.focus_set()
            entry.select_range(0, 'end')
        except tk.TclError:
            pass
        return dlg

    # ------------------------------------------------------------------
    # Video-Game-Style Quest Log Popup (Anchored above Bottom Bar)
    # ------------------------------------------------------------------
    def _close_quest_log_popup(self):
        pop = getattr(self, '_quest_popup', None)
        self._quest_popup = None
        if pop is not None:
            try:
                if pop.winfo_exists():
                    pop.destroy()
            except tk.TclError:
                pass

    def toggle_quest_log_popup(self):
        pop = getattr(self, '_quest_popup', None)
        if pop is not None:
            try:
                if pop.winfo_exists():
                    self._close_quest_log_popup()
                    return None
            except tk.TclError:
                pass
        return self.open_quest_log_popup()

    def open_quest_log_popup(self):
        self._init_quest_hud_state()
        self._close_quest_log_popup()

        pop = tk.Toplevel(self)
        pop.withdraw()
        pop.overrideredirect(True)
        pop.configure(bg=ACCENT_MATRIX)
        pop.transient(self)
        self._quest_popup = pop

        outer = tk.Frame(pop, bg=BG_PANEL)
        outer._rasd_natural_layout = True
        outer.pack(fill='both', expand=True, padx=1, pady=1)

        # Popup Header
        hdr = tk.Frame(outer, bg=BG_HEADER, height=36)
        hdr.pack(fill='x')
        hdr.pack_propagate(False)

        tk.Label(
            hdr,
            text='⚔ DAILY QUEST LOG',
            bg=BG_HEADER, fg=ACCENT_MATRIX, font=(MONO_FONT, 9, 'bold'),
        ).pack(side='left', padx=(10, 6))

        self._popup_xp_lbl = tk.Label(
            hdr,
            text='',
            bg=BG_SELECTED, fg=ACCENT_CYAN, font=(MONO_FONT, 8, 'bold'), padx=6, pady=1,
        )
        self._popup_xp_lbl.pack(side='left', padx=4, pady=7)

        tk.Button(
            hdr,
            text='×',
            command=self._close_quest_log_popup,
            bg=BG_HEADER, fg=ACCENT_DANGER, activebackground=ACCENT_DANGER, activeforeground=BG_VOID,
            relief='flat', borderwidth=0, font=(MONO_FONT, 11, 'bold'), padx=8, cursor='hand2',
        ).pack(side='right', padx=4)

        tk.Label(
            hdr,
            text=date.today().strftime('%Y-%m-%d'),
            bg=BG_HEADER, fg=FG_MUTED, font=(MONO_FONT, 8),
        ).pack(side='right', padx=4)

        # Dynamic body container
        self._popup_body = tk.Frame(outer, bg=BG_PANEL)
        self._popup_body.pack(fill='both', expand=True, padx=12, pady=10)

        self._render_quest_popup_body()

        pop.bind('<Escape>', lambda _e: self._close_quest_log_popup())

        # Position anchored above bottom HUD bar (withdrawn until positioned to avoid Win32 (0,0) clip)
        self.update_idletasks()
        pop.update_idletasks()
        pw, ph = 460, 440
        bar = getattr(self, '_quest_hud_bar', None)
        try:
            if bar is not None and bar.winfo_exists():
                bx = bar.winfo_rootx() + 6
                by = bar.winfo_rooty() - ph - 4
            else:
                bx = self.winfo_rootx() + 20
                by = self.winfo_rooty() + max(40, self.winfo_height() - ph - 40)
            bx = max(8, min(bx, max(8, self.winfo_screenwidth() - pw - 8)))
            by = max(8, by)
        except Exception:
            bx, by = 80, 120
        pop.geometry(f'{pw}x{ph}+{bx}+{by}')
        pop.deiconify()
        try:
            pop.lift()
        except tk.TclError:
            pass
        pop.update_idletasks()
        return pop

    def _render_quest_popup_body(self):
        body = getattr(self, '_popup_body', None)
        if body is None:
            return
        try:
            if not body.winfo_exists():
                return
        except tk.TclError:
            return

        for w in list(body.winfo_children()):
            w.destroy()

        sync_mode = load_quest_sync_mode()
        oauth_active = self._is_google_oauth_active()
        quests = self._get_active_quests()
        prog = self._get_active_progress()

        if getattr(self, '_popup_xp_lbl', None) and self._popup_xp_lbl.winfo_exists():
            self._popup_xp_lbl.configure(text=f"XP {prog['xp']}/{prog['max_xp']}")

        # --- Section 1: Today's Google Calendar Events ---
        cal_hdr = tk.Frame(body, bg=BG_PANEL)
        cal_hdr.pack(fill='x', pady=(0, 6))

        tk.Label(
            cal_hdr,
            text=RLM + '📅 مواعيد اليوم — Google Calendar',
            bg=BG_PANEL, fg=ACCENT_CYAN, font=(TERM_FONT, 10, 'bold'),
        ).pack(side='right')

        def _open_gcal():
            self._close_quest_log_popup()
            if hasattr(self, 'show_google_hub'):
                self.show_google_hub('calendar')

        def _open_settings():
            self._close_quest_log_popup()
            if hasattr(self, 'open_settings_dialog'):
                self.open_settings_dialog()

        tk.Button(
            cal_hdr, text='↻', command=self.fetch_calendar_events_async,
            bg=BG_HEADER, fg=ACCENT_MATRIX, relief='solid', borderwidth=1,
            font=(MONO_FONT, 8, 'bold'), padx=5, pady=1, cursor='hand2',
        ).pack(side='left', padx=(0, 4))

        tk.Button(
            cal_hdr, text=RLM + '▦ فتح التقويم', command=_open_gcal,
            bg=BG_HEADER, fg=ACCENT_CYAN, relief='solid', borderwidth=1,
            font=(TERM_FONT, 8, 'bold'), padx=6, pady=1, cursor='hand2',
        ).pack(side='left', padx=(0, 4))

        tk.Button(
            cal_hdr, text=RLM + '⚙ مزامنة', command=_open_settings,
            bg=BG_HEADER, fg=FG_MUTED, relief='solid', borderwidth=1,
            font=(TERM_FONT, 8), padx=5, pady=1, cursor='hand2',
        ).pack(side='left')

        cal_box = tk.Frame(body, bg=BG_VOID, highlightbackground=BORDER_DIM, highlightthickness=1)
        cal_box.pack(fill='x', pady=(0, 12))

        ics_url = load_calendar_ics_url()
        if sync_mode == SYNC_MODE_LOCAL:
            tk.Label(
                cal_box,
                text=RLM + 'الوضع المحلي مفعّل (بدون اتصال). يمكنك تفعيل مزامنة Google أو رابط ICS من الإعدادات.',
                bg=BG_VOID, fg=FG_MUTED, font=(TERM_FONT, 8), justify='right', anchor='e', wraplength=410,
            ).pack(fill='x', padx=10, pady=8)
        elif sync_mode == SYNC_MODE_GOOGLE_OAUTH and not oauth_active:
            tk.Label(
                cal_box,
                text=RLM + 'قم بربط حساب Google من الإعدادات لمزامنة المواعيد والمهام ثنائي الاتجاه.',
                bg=BG_VOID, fg=FG_MUTED, font=(TERM_FONT, 8), justify='right', anchor='e', wraplength=410,
            ).pack(fill='x', padx=10, pady=8)
        elif sync_mode == SYNC_MODE_ICS and not ics_url:
            tk.Label(
                cal_box,
                text=RLM + 'اربط رابط التقويم الخاص (ICS) من الإعدادات لعرض مواعيدك اليومية هنا تلقائيًا.',
                bg=BG_VOID, fg=FG_MUTED, font=(TERM_FONT, 8), justify='right', anchor='e', wraplength=410,
            ).pack(fill='x', padx=10, pady=8)
        elif not self._hud_calendar_events:
            msg = 'جاري تحميل مواعيد اليوم...' if self._hud_calendar_fetching else (
                f'تعذر تحميل التقويم ({self._hud_calendar_error})' if self._hud_calendar_error else 'لا توجد مواعيد مجدولة اليوم 🎉'
            )
            tk.Label(
                cal_box, text=RLM + msg, bg=BG_VOID, fg=FG_MUTED,
                font=(TERM_FONT, 8), anchor='e',
            ).pack(fill='x', padx=10, pady=8)
        else:
            for ev in self._hud_calendar_events[:5]:
                row = tk.Frame(cal_box, bg=BG_VOID)
                row.pack(fill='x', padx=8, pady=3)

                st = ev['status']
                badge_bg = BG_SELECTED if st == 'ongoing' else BG_HEADER
                badge_fg = ACCENT_AMBER if st == 'ongoing' else (ACCENT_CYAN if st == 'upcoming' else FG_MUTED)
                tk.Label(
                    row,
                    text=RLM + ev.get('countdown_text', ''),
                    bg=badge_bg, fg=badge_fg, font=(TERM_FONT, 7, 'bold'), padx=6, pady=1,
                ).pack(side='left')

                time_lbl = ev.get('start_str') or ev.get('start_label') or ''
                tk.Label(
                    row, text=time_lbl, bg=BG_VOID, fg=ACCENT_MATRIX if st != 'past' else FG_MUTED,
                    font=(MONO_FONT, 8, 'bold'), width=9, anchor='e',
                ).pack(side='right', padx=(6, 0))

                tk.Label(
                    row, text=RLM + (ev.get('summary') or ev.get('title') or ''), bg=BG_VOID,
                    fg=FG_PRIMARY if st != 'past' else FG_MUTED,
                    font=(TERM_FONT, 9, 'bold' if st == 'ongoing' else 'normal'), anchor='e',
                ).pack(side='right', fill='x', expand=True, padx=4)

        # --- Section 2: Active Daily Quests / Tasks ---
        q_hdr = tk.Frame(body, bg=BG_PANEL)
        q_hdr.pack(fill='x', pady=(0, 6))

        tasks_title = f"⚔ مهام Google Tasks  ({prog['done']}/{prog['total']} مكتمل)" if oauth_active else f"⚔ المهام اليومية  ({prog['done']}/{prog['total']} مكتمل)"
        tk.Label(
            q_hdr,
            text=RLM + tasks_title,
            bg=BG_PANEL, fg=ACCENT_MATRIX, font=(TERM_FONT, 10, 'bold'),
        ).pack(side='right')

        if prog['done'] > 0:
            tk.Button(
                q_hdr,
                text=RLM + 'تنظيف المكتمل',
                command=self.clear_completed_quests,
                bg=BG_HEADER, fg=FG_MUTED, relief='solid', borderwidth=1,
                font=(TERM_FONT, 7), padx=6, pady=1, cursor='hand2',
            ).pack(side='left')

        # Visual XP / Completion progress bar
        pbar = tk.Canvas(body, height=8, bg=BG_VOID, highlightthickness=1, highlightbackground=BORDER_DIM)
        pbar._no_global_scroll = True
        pbar.pack(fill='x', pady=(0, 8))
        pbar.update_idletasks()
        pw_bar = max(200, pbar.winfo_width() or 420)
        fill_w = int(round(pw_bar * (prog['pct'] / 100.0)))
        if fill_w > 0:
            pbar.create_rectangle(0, 0, fill_w, 8, fill=ACCENT_MATRIX, outline='')

        # Quick "+ مهمة جديدة" input row
        add_row = tk.Frame(body, bg=BG_PANEL)
        add_row.pack(fill='x', pady=(0, 8))

        add_var = tk.StringVar()
        add_entry = tk.Entry(
            add_row,
            textvariable=add_var,
            bg=BG_VOID, fg=FG_PRIMARY, insertbackground=ACCENT_MATRIX,
            relief='solid', borderwidth=1, font=(TERM_FONT, 9), justify='right',
        )
        add_entry.pack(side='right', fill='x', expand=True, ipady=4, padx=(6, 0))
        self._popup_add_entry = add_entry

        def _do_add(_e=None):
            txt = add_var.get().strip()
            if not txt:
                return
            add_var.set('')
            self.add_quest_item(txt)

        tk.Button(
            add_row,
            text=RLM + '+ مهمة جديدة',
            command=_do_add,
            bg=ACCENT_MATRIX, fg=BG_VOID, activebackground=ACCENT_CYAN, activeforeground=BG_VOID,
            relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'), padx=10, pady=3, cursor='hand2',
        ).pack(side='left')
        add_entry.bind('<Return>', _do_add)

        # Quests list (scrollable frame)
        list_wrap = tk.Frame(body, bg=BG_VOID, highlightbackground=BORDER_DIM, highlightthickness=1)
        list_wrap.pack(fill='both', expand=True)

        if not quests:
            tk.Label(
                list_wrap,
                text=RLM + 'لا توجد مهام بعد — أضف أول مهمة لليوم وابدأ جمع النقاط ⚔',
                bg=BG_VOID, fg=FG_MUTED, font=(TERM_FONT, 9), anchor='center',
            ).pack(fill='both', expand=True, padx=12, pady=18)
        else:
            cv = tk.Canvas(list_wrap, bg=BG_VOID, highlightthickness=0)
            cv._no_global_scroll = True
            sb = ttk.Scrollbar(list_wrap, orient='vertical', command=cv.yview)
            inner = tk.Frame(cv, bg=BG_VOID)
            cv.configure(yscrollcommand=sb.set)
            sb.pack(side='left', fill='y')
            cv.pack(side='right', fill='both', expand=True)
            win_id = cv.create_window((0, 0), window=inner, anchor='nw')

            def _sync_scroll(_e=None):
                try:
                    cv.itemconfigure(win_id, width=max(100, cv.winfo_width()))
                    cv.configure(scrollregion=cv.bbox('all'))
                except tk.TclError:
                    pass
            inner.bind('<Configure>', _sync_scroll)
            cv.bind('<Configure>', _sync_scroll)

            for q in quests:
                qid = q['id']
                is_done = bool(q['done'])
                qrow = tk.Frame(inner, bg=BG_SELECTED if is_done else BG_VOID)
                qrow.pack(fill='x', padx=4, pady=2)

                chk_txt = '[✓]' if is_done else '[ ]'
                tk.Button(
                    qrow,
                    text=chk_txt,
                    command=lambda _id=qid: self.toggle_quest_item(_id),
                    bg=BG_HEADER, fg=ACCENT_MATRIX if is_done else FG_PRIMARY,
                    relief='flat', borderwidth=0, font=(MONO_FONT, 9, 'bold'), padx=4, cursor='hand2',
                ).pack(side='right', padx=(4, 2), pady=2)

                tk.Label(
                    qrow,
                    text=RLM + q['title'],
                    bg=BG_SELECTED if is_done else BG_VOID,
                    fg=FG_MUTED if is_done else FG_PRIMARY,
                    font=(TERM_FONT, 9, 'overstrike' if is_done else 'normal'),
                    anchor='e',
                ).pack(side='right', fill='x', expand=True, padx=4)

                tk.Button(
                    qrow,
                    text='✕',
                    command=lambda _id=qid: self.delete_quest_item(_id),
                    bg=BG_SELECTED if is_done else BG_VOID, fg=ACCENT_DANGER,
                    relief='flat', borderwidth=0, font=(MONO_FONT, 8, 'bold'), padx=5, cursor='hand2',
                ).pack(side='left', padx=2)

                tk.Label(
                    qrow,
                    text=f"+{q.get('xp', 25)}XP",
                    bg=BG_SELECTED if is_done else BG_VOID,
                    fg=ACCENT_MATRIX if is_done else FG_MUTED,
                    font=(MONO_FONT, 7, 'bold'),
                ).pack(side='left', padx=4)
