# Rasd - لوحة الأوامر السريعة بأسلوب Omarchy (Quick Command Palette: Win+Space / Ctrl+Space / Ctrl+K)
import json
import os
import threading
from pathlib import Path

from common import *
import storage
from storage import LOG, get_app_setting, set_app_setting
from theme import mix


SETTING_PALETTE_CONFIG = 'quick_palette_config_v1'
SETTING_WORKSPACE_SHORTCUT = 'workspace_shortcut'
DEFAULT_WORKSPACE_SHORTCUT = 'Win+Space'

QUICK_PALETTE_DEFAULTS = {
    'win_space_enabled': True,
    'open_project_in_new_tab': False,
    # Quick Workspace Menu sections (v0.46.3)
    'show_browse': True,
    'show_quick_access': True,
    'show_specialties': True,
    'show_project_actions': True,
    # Global search & system commands
    'show_projects': True,
    'show_system': True,
    # Backwards-compatible legacy keys
    'show_tabs': True,
    'show_navigation': True,
    'show_google': True,
    'show_current_project': True,
    'show_view': True,
}

_MOD_ORDER = ('Ctrl', 'Alt', 'Shift', 'Win')
_MOD_ALIASES = {
    'ctrl': 'Ctrl',
    'control': 'Ctrl',
    'control_l': 'Ctrl',
    'control_r': 'Ctrl',
    'alt': 'Alt',
    'alt_l': 'Alt',
    'alt_r': 'Alt',
    'option': 'Alt',
    'shift': 'Shift',
    'shift_l': 'Shift',
    'shift_r': 'Shift',
    'win': 'Win',
    'windows': 'Win',
    'super': 'Win',
    'super_l': 'Win',
    'super_r': 'Win',
    'win_l': 'Win',
    'win_r': 'Win',
    'meta': 'Win',
    'meta_l': 'Win',
    'meta_r': 'Win',
    'cmd': 'Win',
    'command': 'Win',
}
_KEY_ALIASES = {
    'space': 'Space',
    ' ': 'Space',
    'tab': 'Tab',
    'return': 'Return',
    'enter': 'Return',
    'kp_enter': 'Return',
    'backspace': 'BackSpace',
    'delete': 'Delete',
    'insert': 'Insert',
    'home': 'Home',
    'end': 'End',
    'prior': 'Prior',
    'pageup': 'Prior',
    'page_up': 'Prior',
    'next': 'Next',
    'pagedown': 'Next',
    'page_down': 'Next',
    'up': 'Up',
    'down': 'Down',
    'left': 'Left',
    'right': 'Right',
    'grave': 'grave',
    'quoteleft': 'grave',
    '`': 'grave',
    'minus': 'minus',
    '-': 'minus',
    'equal': 'equal',
    '=': 'equal',
    'bracketleft': 'bracketleft',
    '[': 'bracketleft',
    'bracketright': 'bracketright',
    ']': 'bracketright',
    'slash': 'slash',
    '/': 'slash',
    'backslash': 'backslash',
    '\\': 'backslash',
    'comma': 'comma',
    ',': 'comma',
    'period': 'period',
    '.': 'period',
    'semicolon': 'semicolon',
    ';': 'semicolon',
    'apostrophe': 'apostrophe',
    "'": 'apostrophe',
}
_FUNCTION_KEYS = {f'f{i}': f'F{i}' for i in range(1, 13)}
_VK_MAP = {
    'Space': 0x20,
    'Tab': 0x09,
    'Return': 0x0D,
    'BackSpace': 0x08,
    'Delete': 0x2E,
    'Insert': 0x2D,
    'Home': 0x24,
    'End': 0x23,
    'Prior': 0x21,
    'Next': 0x22,
    'Left': 0x25,
    'Up': 0x26,
    'Right': 0x27,
    'Down': 0x28,
    'grave': 0xC0,
    'minus': 0xBD,
    'equal': 0xBB,
    'bracketleft': 0xDB,
    'bracketright': 0xDD,
    'slash': 0xBF,
    'backslash': 0xDC,
    'comma': 0xBC,
    'period': 0xBE,
    'semicolon': 0xBA,
    'apostrophe': 0xDE,
}
for _i in range(1, 13):
    _VK_MAP[f'F{_i}'] = 0x70 + (_i - 1)


def _read_qp_config_json():
    cfg_path = getattr(storage, 'CONFIG_FILE', None)
    if not cfg_path:
        return {}
    try:
        if cfg_path.is_file():
            data = json.loads(cfg_path.read_text(encoding='utf-8'))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def _write_qp_config_json(data):
    cfg_path = getattr(storage, 'CONFIG_FILE', None)
    if not cfg_path:
        return False
    try:
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        cfg_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        return True
    except Exception:
        return False


def _parse_shortcut_parts(spec):
    """Parses a shortcut string into (ordered_mods_tuple, canonical_key) or None if invalid."""
    if not spec:
        return None
    s = str(spec).strip()
    if not s:
        return None
    if s.startswith('<') and s.endswith('>'):
        s = s[1:-1].strip()
    # Split on '+' or '-' (preserving '-' as key if standalone or trailing)
    if '+' in s:
        raw_parts = [p.strip() for p in s.split('+') if p.strip()]
    elif '-' in s and len(s) > 1:
        raw_parts = [p.strip() for p in s.split('-') if p.strip()]
    else:
        raw_parts = [s]

    mods = set()
    key = None
    for part in raw_parts:
        low = part.lower()
        if low.startswith('key-'):
            low = low[4:]
            part = part[4:]
        if low in _MOD_ALIASES:
            mods.add(_MOD_ALIASES[low])
            continue
        if low in ('escape', 'esc'):
            return None
        if low in _FUNCTION_KEYS:
            key = _FUNCTION_KEYS[low]
        elif low in _KEY_ALIASES:
            key = _KEY_ALIASES[low]
        elif len(part) == 1 and part.isascii() and part.isalnum():
            key = part.upper()
        else:
            return None

    if not key:
        return None
    is_fn_key = key in _FUNCTION_KEYS.values()
    if not mods and not is_fn_key:
        return None
    ordered_mods = tuple(m for m in _MOD_ORDER if m in mods)
    return ordered_mods, key


def normalize_shortcut(spec):
    """Normalizes a keyboard shortcut spec (e.g. 'ctrl+shift+w' -> 'Ctrl+Shift+W')."""
    parsed = _parse_shortcut_parts(spec)
    if not parsed:
        return DEFAULT_WORKSPACE_SHORTCUT
    mods, key = parsed
    return '+'.join(mods + (key,))


def shortcut_to_tk_sequence(spec):
    """Converts a shortcut spec into a Tk bind_all sequence, or None if Win+ is used."""
    parsed = _parse_shortcut_parts(spec)
    if not parsed:
        return None
    mods, key = parsed
    if 'Win' in mods:
        return None
    tk_mods = []
    for m in mods:
        if m == 'Ctrl':
            tk_mods.append('Control')
        elif m == 'Alt':
            tk_mods.append('Alt')
        elif m == 'Shift':
            tk_mods.append('Shift')
    if key == 'Space':
        tk_key = 'space'
    elif len(key) == 1 and key.isalpha():
        tk_key = key.upper() if 'Shift' in mods else key.lower()
    elif len(key) == 1 and key.isdigit():
        tk_key = f'Key-{key}'
    else:
        tk_key = key
    parts = tk_mods + [tk_key]
    return '<' + '-'.join(parts) + '>'


def shortcut_to_win_combo(spec):
    """If spec uses Win+, returns (frozenset(mods), vk_code); otherwise None."""
    parsed = _parse_shortcut_parts(spec)
    if not parsed:
        return None
    mods, key = parsed
    if 'Win' not in mods:
        return None
    if len(key) == 1 and key.isascii() and key.isalnum():
        vk = ord(key.upper())
    else:
        vk = _VK_MAP.get(key)
    if not vk:
        return None
    return frozenset(mods), vk


def load_workspace_shortcut():
    """Loads workspace_shortcut from config.json / app_settings (default 'Win+Space')."""
    raw = _read_qp_config_json()
    if SETTING_WORKSPACE_SHORTCUT in raw and str(raw[SETTING_WORKSPACE_SHORTCUT] or '').strip():
        return normalize_shortcut(raw[SETTING_WORKSPACE_SHORTCUT])
    db_val = get_app_setting(SETTING_WORKSPACE_SHORTCUT, '')
    if db_val and str(db_val).strip():
        return normalize_shortcut(db_val)
    return DEFAULT_WORKSPACE_SHORTCUT


def save_workspace_shortcut(shortcut):
    """Persists normalized workspace_shortcut to config.json and app_settings."""
    val = normalize_shortcut(shortcut)
    raw = _read_qp_config_json()
    raw[SETTING_WORKSPACE_SHORTCUT] = val
    _write_qp_config_json(raw)
    try:
        set_app_setting(SETTING_WORKSPACE_SHORTCUT, val)
    except Exception:
        pass
    return val


def load_quick_palette_config():
    cfg = dict(QUICK_PALETTE_DEFAULTS)
    try:
        raw = get_app_setting(SETTING_PALETTE_CONFIG, '')
        if raw:
            data = json.loads(raw)
            if isinstance(data, dict):
                for k in cfg:
                    if k in data:
                        cfg[k] = bool(data[k])
    except Exception:
        pass
    return cfg


def save_quick_palette_config(cfg):
    clean = {k: bool(cfg.get(k, default)) for k, default in QUICK_PALETTE_DEFAULTS.items()}
    try:
        set_app_setting(SETTING_PALETTE_CONFIG, json.dumps(clean, ensure_ascii=False))
    except Exception:
        pass
    return clean


def _live_log_root():
    try:
        root = storage.resolve_project_root()
        if root:
            return Path(root)
    except Exception:
        pass
    try:
        if getattr(storage, 'LOG', None):
            return Path(storage.LOG)
    except Exception:
        pass
    return Path(LOG) if LOG else Path('.')


def _infer_shortcut_hint(label, cat):
    s = str(label or '')
    if 'Ctrl+T' in s:
        return 'Ctrl+T'
    if 'Ctrl+Shift+T' in s:
        return 'Ctrl+Shift+T'
    if 'Ctrl+Shift+D' in s:
        return 'Ctrl+Shift+D'
    if 'Ctrl+W' in s:
        return 'Ctrl+W'
    if 'Ctrl+F' in s or 'بحث شامل' in s:
        return 'Ctrl+F'
    if 'Ctrl+P' in s or 'طباعة' in s:
        return 'Ctrl+P'
    if 'Ctrl+B' in s or 'قائمة المساحة' in s:
        return 'Ctrl+B'
    if 'تحديث فهرسة' in s or 'F5' in s:
        return 'F5'
    if cat == 'مشروع':
        return '↵ فتح'
    return ''


class QuickPaletteMixin:
    """قائمة أوامر سريعة عائمة بأسلوب Omarchy للتنقل الفوري بين المشاريع والأدوات والتبويبات."""

    def build_quick_palette_items(self):
        cfg = load_quick_palette_config()
        items = []
        log_root = _live_log_root()
        open_new_tab = bool(cfg.get('open_project_in_new_tab')) and hasattr(self, 'open_project_in_new_tab')

        # 1) التنقل الأساسي
        if cfg.get('show_navigation', True):
            items.append((
                'التنقل',
                '🏠  المشاريع الرئيسية (Home)',
                'home projects رئيسية مشاريع',
                self.show_home,
            ))

        # 2) التبويبات وتعدد المهام
        if cfg.get('show_tabs', True) and hasattr(self, 'new_tab'):
            items.append((
                'التبويبات',
                '📑  تبويب جديد (New Tab · Ctrl+T)',
                'tab new تبويب جديد نافذة تعدد مهام ctrl+t',
                lambda: self.new_tab('home'),
            ))
            if hasattr(self, 'duplicate_tab'):
                items.append((
                    'التبويبات',
                    '📋  تكرار التبويب الحالي (Ctrl+Shift+D)',
                    'duplicate tab تكرار تبويب',
                    lambda: self.duplicate_tab(),
                ))
            if hasattr(self, 'reopen_closed_tab') and getattr(self, '_closed_tabs_stack', None):
                items.append((
                    'التبويبات',
                    '↩  إعادة فتح آخر تبويب مغلق (Ctrl+Shift+T)',
                    'reopen closed tab استرجاع تبويب مغلق',
                    self.reopen_closed_tab,
                ))
            if hasattr(self, 'close_tab'):
                items.append((
                    'التبويبات',
                    '✕  إغلاق التبويب الحالي (Ctrl+W)',
                    'close tab اغلاق تبويب',
                    self.close_tab,
                ))

        # 3) كل المشاريع داخل مجلد Log الحي (يشمل أي مشروع مضاف حديثًا فورًا)
        if cfg.get('show_projects', True):
            try:
                if log_root.is_dir():
                    proj_dirs = sorted(
                        [d for d in log_root.iterdir() if d.is_dir() and not d.name.startswith('.')],
                        key=lambda d: d.name.casefold(),
                    )
                    for pdir in proj_dirs:
                        act = (lambda d=pdir: self.open_project_in_new_tab(d)) if open_new_tab else (lambda d=pdir: self.open_project(d))
                        items.append((
                            'مشروع',
                            f'📁  فتح مشروع: {pdir.name}',
                            f'project {pdir.name} مشروع فتح',
                            act,
                        ))
            except OSError:
                pass

        # 4) شريط الإشارات (Bookmarks)
        if hasattr(self, '_bookmarks_query'):
            try:
                for bm in self._bookmarks_query()[:12]:
                    ico = '🌐' if bm['kind'] == 'link' else '🚀'
                    items.append((
                        'إشارات',
                        f"{ico}  {bm['title']}",
                        f"bookmark {bm['title']} {bm['path']} اشاره برنامج موقع",
                        lambda k=bm['kind'], p=bm['path']: self._launch_bookmark(k, p),
                    ))
            except Exception:
                pass

        # 5) Google Calendar & Google Keep
        if cfg.get('show_google', True):
            items.append((
                'Google',
                '▦  تقويم Google (Google Calendar + Tasks)',
                'google calendar tasks تقويم مواعيد مهام',
                lambda: self.show_google_hub('calendar') if hasattr(self, 'show_google_hub') else None,
            ))
            items.append((
                'Google',
                '📝  ملاحظات Google (Google Keep)',
                'google keep notes ملاحظات نوتس',
                lambda: self.show_google_hub('keep') if hasattr(self, 'show_google_hub') else None,
            ))
            if hasattr(self, 'open_google_in_new_tab'):
                items.append((
                    'Google',
                    '📑  فتح Google Calendar في تبويب جديد',
                    'google calendar new tab تبويب جديد تقويم',
                    lambda: self.open_google_in_new_tab('calendar'),
                ))

        cur_proj = getattr(self, 'project', None) or None

        # 5) أدوات المشروع الحالي
        if cfg.get('show_current_project', True) and cur_proj and getattr(self, 'root', None):
            if hasattr(self, 'show_search_page') or hasattr(self, 'open_search_page'):
                items.append((
                    'المشروع الحالي',
                    '🔍  بحث شامل في المشروع (Ctrl+F)',
                    'search بحث grep ctrl+f',
                    lambda: self.show_search_page() if hasattr(self, 'show_search_page') else self.open_search_page(),
                ))
            if hasattr(self, 'open_quick_print'):
                items.append((
                    'المشروع الحالي',
                    '🖨  الطباعة السريعة (Ctrl+P)',
                    'print quick طباعة سريعة ctrl+p',
                    self.open_quick_print,
                ))
            items.append((
                'المشروع الحالي',
                '🕸  شجرة الملفات المرتبطة (Related Files Tree)',
                'related tree شجرة مرتبطة علاقات',
                lambda p=cur_proj: self.show_relations_view(p),
            ))
            items.append((
                'المشروع الحالي',
                '🌐  كل الأشجار المرتبطة (All Related Trees)',
                'all related trees كل الأشجار',
                lambda p=cur_proj: self.show_relations_view(p, show_all=True),
            ))
            if hasattr(self, 'show_folder_mode'):
                items.append((
                    'المشروع الحالي',
                    '🗂  تصفح المجلدات',
                    'folder mode مجلدات تصفح',
                    lambda: self._run_in_explorer(self.show_folder_mode),
                ))
            items.append((
                'المشروع الحالي',
                '★  المفضلة (Favorites)',
                'favorites مفضلة',
                lambda: self._run_in_explorer(lambda: self.show_collection('favorites')),
            ))
            items.append((
                'المشروع الحالي',
                '◷  آخر ما فتحته (Recently opened)',
                'recent opened مفتوحة مؤخرا',
                lambda: self._run_in_explorer(lambda: self.show_collection('opened')),
            ))
            items.append((
                'المشروع الحالي',
                '＋  أضيف حديثًا (Recently added)',
                'recent added مضافة حديثا',
                lambda: self._run_in_explorer(lambda: self.show_collection('added')),
            ))
            items.append((
                'المشروع الحالي',
                '↻  سجل التغييرات (Change log)',
                'changes log سجل التغييرات',
                lambda: self._run_in_explorer(lambda: self.show_collection('changes')),
            ))
            items.append((
                'المشروع الحالي',
                '🗑  سلة المهملات (Recycle bin)',
                'recycle bin سلة مهملات',
                lambda: self._run_in_explorer(lambda: self.show_collection('recycle_bin')),
            ))
            if hasattr(self, 'rescan'):
                items.append((
                    'المشروع الحالي',
                    '🔄  تحديث فهرسة المشروع (F5)',
                    'rescan refresh فهرسة تحديث f5',
                    lambda: self._run_in_explorer(self.rescan),
                ))
            items.append((
                'المشروع الحالي',
                '📂  فتح مجلد المشروع في Windows Explorer',
                'open folder مجلد المشروع',
                lambda r=self.root: os.startfile(str(r)),
            ))
            if hasattr(self, '_export_current_project'):
                items.append((
                    'المشروع الحالي',
                    '📦  تصدير المشروع (Export)',
                    'export تصدير مشروع',
                    self._export_current_project,
                ))

        if cfg.get('show_view', True) and hasattr(self, 'toggle_bookmarks_bar'):
            items.append((
                'العرض',
                '★  إظهار / إخفاء شريط الإشارات (Ctrl+Shift+B)',
                'bookmarks bar toggle شريط اشارات برامج مواقع',
                self.toggle_bookmarks_bar,
            ))

        # 6) اختصارات العرض
        if cfg.get('show_view', True) and cur_proj and getattr(self, 'root', None):
            if hasattr(self, 'toggle_preview_panel'):
                items.append((
                    'العرض',
                    '◧  إظهار / إخفاء لوحة المعاينة الجانبية',
                    'preview panel toggle معاينة اخفاء اظهار',
                    lambda: self._run_in_explorer(self.toggle_preview_panel),
                ))
            if hasattr(self, 'toggle_workspace_rail'):
                items.append((
                    'العرض',
                    '☰  قائمة المساحة اليمنى / مساحة العمل (Win+Space · Ctrl+B)',
                    'sidebar workspace rail quick palette قائمة مساحة العمل ctrl+b win+space',
                    self.toggle_workspace_rail,
                ))

        # 6b) تخصصات المشروع الحالي في البحث السريع
        if cfg.get('show_current_project', True) and cur_proj and getattr(self, 'root', None):
            for tag in self._get_workspace_specialties():
                items.append((
                    'التخصصات',
                    f'●  {tag}',
                    f'specialty تخصص {tag}',
                    lambda t=tag: self._run_in_explorer(lambda: self.show_specialty(t)),
                ))

        # 7) الإعدادات والنظام
        if cfg.get('show_system', True):
            if hasattr(self, 'open_settings'):
                items.append((
                    'النظام',
                    '⚙  الإعدادات وتخصيص القائمة (Settings)',
                    'settings اعدادات لغة ثيم تخصيص launcher',
                    self.open_settings,
                ))
            if hasattr(self, 'manage_password'):
                items.append((
                    'النظام',
                    '🔒  حماية التطبيق وكلمة المرور',
                    'security password lock حماية كلمة مرور',
                    self.manage_password,
                ))
            if hasattr(self, 'check_for_updates'):
                items.append((
                    'النظام',
                    '🔄  فحص التحديثات (Check for Updates)',
                    'update check تحديثات',
                    lambda: self.check_for_updates(manual=True),
                ))
            if hasattr(self, 'show_sync_dialog'):
                items.append((
                    'النظام',
                    '💾  استيراد وتصدير النسخة الاحتياطية',
                    'backup import export نسخ احتياطي',
                    self.show_sync_dialog,
                ))
            elif hasattr(self, 'export_import_backup'):
                items.append((
                    'النظام',
                    '💾  استيراد وتصدير النسخة الاحتياطية',
                    'backup import export نسخ احتياطي',
                    self.export_import_backup,
                ))
            items.append((
                'النظام',
                '📁  فتح مجلد التخزين الرئيسي (LOG)',
                'log folder مجلد التخزين',
                lambda r=log_root: os.startfile(str(r)),
            ))

        return items

    def _get_workspace_specialties(self):
        cur_proj = getattr(self, 'project', None) or ''
        if not cur_proj:
            return []
        try:
            with storage.connect() as c:
                c.execute(
                    'CREATE TABLE IF NOT EXISTS folder_specialty_catalog('
                    'project TEXT, tag TEXT, created TEXT, PRIMARY KEY(project, tag))'
                )
                rows = c.execute(
                    'select tag from folder_specialty_catalog where project=? '
                    'union select distinct tag from folder_tags where project=?',
                    (cur_proj, cur_proj),
                ).fetchall()
            return sorted({r[0] for r in rows if r and r[0]})
        except Exception:
            return []

    def _ensure_explorer_ready(self):
        """يعيد بناء واجهة الإكسبلورر إذا كانت قد أُزيلت عند الانتقال لشاشة أخرى (مثل تقويم Google أو Keep)."""
        exp = getattr(self, 'explorer_page', None)
        exp_alive = False
        if exp is not None:
            try:
                exp_alive = bool(exp.winfo_exists())
            except tk.TclError:
                exp_alive = False
        if not exp_alive and getattr(self, 'project', None) and getattr(self, 'root', None) and hasattr(self, 'build_explorer'):
            self.build_explorer()

    def _run_in_explorer(self, fn):
        if fn is None:
            return None
        self._ensure_explorer_ready()
        return fn()

    def _active_workspace_key(self):
        vm = getattr(self, 'view_mode', 'files') or 'files'
        if vm == 'specialty':
            return 'specialty:' + str(getattr(self, 'specialty_filter', '') or '')
        if vm in ('favorites', 'opened', 'added', 'changes', 'recycle_bin'):
            return vm
        return 'folder'

    def build_workspace_menu_sections(self):
        """يبني أقسام قائمة مساحة العمل (// WORKSPACE) المنقولة من الشريط الجانبي إلى Win+Space."""
        cfg = load_quick_palette_config()
        cur_proj = getattr(self, 'project', None) or ''
        cur_root = getattr(self, 'root', None)
        in_project = bool(cur_proj and cur_root)
        sections = []

        if in_project:
            if cfg.get('show_browse', True):
                browse_items = []
                if hasattr(self, 'show_folder_mode'):
                    browse_items.append({
                        'key': 'folder',
                        'cat': 'التصفح',
                        'label': tr('ملفات المجلدات'),
                        'keywords': 'folder files browse ملفات المجلدات التصفح',
                        'action': lambda: self._run_in_explorer(self.show_folder_mode),
                    })
                if browse_items:
                    sections.append({
                        'id': 'browse',
                        'title': tr('التصفح'),
                        'items': browse_items,
                    })

            if cfg.get('show_quick_access', True):
                quick_items = [
                    {
                        'key': 'favorites',
                        'cat': 'الوصول السريع',
                        'label': tr('★  المفضلة'),
                        'keywords': 'favorites quick access المفضلة مفضلة',
                        'action': lambda: self._run_in_explorer(lambda: self.show_collection('favorites')),
                    },
                    {
                        'key': 'opened',
                        'cat': 'الوصول السريع',
                        'label': tr('◷  آخر ما فتحته'),
                        'keywords': 'recently opened recent آخر ما فتحته مفتوحة',
                        'action': lambda: self._run_in_explorer(lambda: self.show_collection('opened')),
                    },
                    {
                        'key': 'added',
                        'cat': 'الوصول السريع',
                        'label': tr('＋  أضيف حديثًا'),
                        'keywords': 'recently added recent أضيف حديثا مضافة',
                        'action': lambda: self._run_in_explorer(lambda: self.show_collection('added')),
                    },
                    {
                        'key': 'changes',
                        'cat': 'الوصول السريع',
                        'label': tr('↻  سجل التغييرات'),
                        'keywords': 'change log changes activity سجل التغييرات',
                        'action': lambda: self._run_in_explorer(lambda: self.show_collection('changes')),
                    },
                    {
                        'key': 'calendar',
                        'cat': 'الوصول السريع',
                        'label': tr('▦  تقويم Google'),
                        'keywords': 'google calendar tasks تقويم مواعيد مهام',
                        'action': lambda: self.show_google_hub('calendar') if hasattr(self, 'show_google_hub') else None,
                        'alt_action': (lambda: self.open_google_in_new_tab('calendar')) if hasattr(self, 'open_google_in_new_tab') else None,
                    },
                    {
                        'key': 'keep',
                        'cat': 'الوصول السريع',
                        'label': tr('📝  ملاحظات Keep'),
                        'keywords': 'google keep notes ملاحظات نوتس',
                        'action': lambda: self.show_google_hub('keep') if hasattr(self, 'show_google_hub') else None,
                        'alt_action': (lambda: self.open_google_in_new_tab('keep')) if hasattr(self, 'open_google_in_new_tab') else None,
                    },
                    {
                        'key': 'relations',
                        'cat': 'الوصول السريع',
                        'label': tr('🕸  شجرة الملفات المرتبطة'),
                        'keywords': 'related files tree شجرة الملفات المرتبطة علاقات',
                        'action': lambda p=cur_proj: self.show_relations_view(p),
                    },
                    {
                        'key': 'all_relations',
                        'cat': 'الوصول السريع',
                        'label': tr('🌐  شجرة الملفات كلها'),
                        'keywords': 'all related trees شجرة الملفات كلها كل الأشجار',
                        'action': lambda p=cur_proj: self.show_relations_view(p, show_all=True),
                    },
                    {
                        'key': 'recycle_bin',
                        'cat': 'الوصول السريع',
                        'label': tr('🗑  سلة المهملات'),
                        'keywords': 'recycle bin trash سلة المهملات مهملات',
                        'action': lambda: self._run_in_explorer(lambda: self.show_collection('recycle_bin')),
                    },
                ]
                sections.append({
                    'id': 'quick_access',
                    'title': tr('الوصول السريع'),
                    'items': quick_items,
                })

            if cfg.get('show_specialties', True):
                spec_items = []
                for tag in self._get_workspace_specialties():
                    spec_items.append({
                        'key': 'specialty:' + tag,
                        'cat': 'التخصصات',
                        'label': f'●  {tag}',
                        'keywords': f'specialty specialties تخصص التخصصات {tag}',
                        'action': lambda t=tag: self._run_in_explorer(lambda: self.show_specialty(t)),
                        'no_translate': True,
                    })
                sections.append({
                    'id': 'specialties',
                    'title': tr('التخصصات'),
                    'items': spec_items,
                    'header_action': ('＋', lambda: self._run_in_explorer(self.edit_folder_specialties)) if hasattr(self, 'edit_folder_specialties') else None,
                })

            if cfg.get('show_project_actions', True):
                footer_items = [
                    {
                        'key': 'open_root',
                        'cat': 'المشروع الحالي',
                        'label': tr('📂  فتح مجلد المشروع'),
                        'keywords': 'open project folder explorer فتح مجلد المشروع',
                        'action': lambda r=cur_root: os.startfile(str(r)),
                    },
                ]
                if hasattr(self, '_export_current_project'):
                    footer_items.append({
                        'key': 'export_project',
                        'cat': 'المشروع الحالي',
                        'label': tr('📦  نسخة من المشروع'),
                        'keywords': 'project backup export نسخة من المشروع تصدير',
                        'action': self._export_current_project,
                    })
                sections.append({
                    'id': 'project_actions',
                    'title': tr('إجراءات المشروع'),
                    'items': footer_items,
                    'is_footer': True,
                })
        elif cfg.get('show_quick_access', True):
            sections.append({
                'id': 'quick_access',
                'title': tr('الوصول السريع'),
                'items': [
                    {
                        'key': 'calendar',
                        'cat': 'Google',
                        'label': tr('▦  تقويم Google'),
                        'keywords': 'google calendar tasks تقويم مواعيد مهام',
                        'action': lambda: self.show_google_hub('calendar') if hasattr(self, 'show_google_hub') else None,
                        'alt_action': (lambda: self.open_google_in_new_tab('calendar')) if hasattr(self, 'open_google_in_new_tab') else None,
                    },
                    {
                        'key': 'keep',
                        'cat': 'Google',
                        'label': tr('📝  ملاحظات Keep'),
                        'keywords': 'google keep notes ملاحظات نوتس',
                        'action': lambda: self.show_google_hub('keep') if hasattr(self, 'show_google_hub') else None,
                        'alt_action': (lambda: self.open_google_in_new_tab('keep')) if hasattr(self, 'open_google_in_new_tab') else None,
                    },
                ],
            })

        return sections

    def open_quick_palette(self, _event=None):
        """يفتح قائمة مساحة العمل والوصول السريع العائمة (Win+Space / Ctrl+Space / Ctrl+K / Ctrl+B)."""
        if getattr(self, 'locked', False):
            return 'break'
        existing = getattr(self, '_quick_palette_win', None)
        if existing is not None:
            try:
                if existing.winfo_exists():
                    existing.destroy()
                    self._quick_palette_win = None
                    return 'break'
            except tk.TclError:
                pass

        cur_proj = getattr(self, 'project', None) or ''
        in_project = bool(cur_proj and getattr(self, 'root', None))
        workspace_sections = self.build_workspace_menu_sections()
        all_items = self.build_quick_palette_items()

        # دمج عناصر مساحة العمل مع أوامر اللوحة للبحث الشامل بدون تكرار
        searchable_items = []
        seen_keys = set()
        for sec in workspace_sections:
            for item in sec['items']:
                sig = (item['cat'], item['label'])
                if sig not in seen_keys:
                    seen_keys.add(sig)
                    searchable_items.append((item['cat'], item['label'], item['keywords'], item['action'], item.get('alt_action')))
        for cat, label, kw, fn in all_items:
            sig = (cat, label)
            if sig not in seen_keys:
                seen_keys.add(sig)
                searchable_items.append((cat, label, kw, fn, None))

        win = tk.Toplevel(self)
        win._rasd_natural_layout = True
        self._quick_palette_win = win
        win.overrideredirect(True)
        win.configure(bg=ACCENT_MATRIX)
        win.transient(self)

        w = 660
        try:
            max_h = max(460, self.winfo_screenheight() - 100)
        except tk.TclError:
            max_h = 620
        h = min(560, max_h)
        try:
            px = self.winfo_rootx() + max(20, (self.winfo_width() - w) // 2)
            py = self.winfo_rooty() + max(36, min(90, (self.winfo_height() - h) // 6))
        except tk.TclError:
            px, py = 200, 100
        win.geometry(f'{w}x{h}+{px}+{py}')

        shell = tk.Frame(win, bg=BG_VOID, padx=14, pady=12)
        shell.pack(fill='both', expand=True, padx=2, pady=2)

        def _close(_e=None):
            self._quick_palette_win = None
            try:
                if win.winfo_exists():
                    win.destroy()
            except tk.TclError:
                pass

        # الترويسة: // WORKSPACE + اسم المشروع الحالي + زر الإغلاق [×]
        hdr = tk.Frame(shell, bg=BG_VOID)
        hdr.pack(fill='x', pady=(0, 8))

        tk.Label(
            hdr, text='// WORKSPACE',
            bg=BG_VOID, fg=ACCENT_MATRIX, font=(MONO_FONT, 10, 'bold'),
        ).pack(side='left')

        if cur_proj:
            proj_lbl = tk.Label(
                hdr,
                text=(RLM + cur_proj) if is_rtl() else cur_proj,
                bg=BG_HEADER, fg=ACCENT_CYAN,
                font=(TERM_FONT, 9, 'bold'), padx=8, pady=2,
            )
            proj_lbl.pack(side='left', padx=(8, 0))

        close_btn = tk.Button(
            hdr, text='×', command=_close,
            bg=BG_PANEL, fg=FG_MUTED, activebackground=ACCENT_DANGER, activeforeground=BG_VOID,
            relief='solid', borderwidth=1, font=(MONO_FONT, 9, 'bold'), padx=7, pady=1, cursor='hand2',
        )
        close_btn.pack(side='right')

        count_lbl = tk.Label(
            hdr, text='', bg=BG_HEADER, fg=ACCENT_CYAN, font=(MONO_FONT, 8, 'bold'), padx=8, pady=2,
        )
        count_lbl.pack(side='right', padx=(0, 6))

        if hasattr(self, 'open_settings'):
            cust_btn = tk.Button(
                hdr,
                text=RLM + tr('⚙ تخصيص') if is_rtl() else tr('⚙ تخصيص'),
                command=lambda: (_close(), self.after(40, lambda: self.open_settings(initial_tab='launcher') if 'initial_tab' in self.open_settings.__code__.co_varnames else self.open_settings())),
                bg=BG_PANEL, fg=FG_MUTED, activebackground=BG_SELECTED, activeforeground=ACCENT_MATRIX,
                relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'), padx=8, pady=1, cursor='hand2',
            )
            cust_btn.pack(side='right', padx=(0, 6))

        # شريط البحث البارز (Omarchy Prompt Bar)
        search_box = tk.Frame(shell, bg=BG_PANEL, highlightbackground=ACCENT_MATRIX, highlightthickness=1)
        search_box.pack(fill='x', pady=(0, 10))
        tk.Label(
            search_box, text=' ❯ ', bg=BG_PANEL, fg=ACCENT_MATRIX, font=(MONO_FONT, 13, 'bold'),
        ).pack(side='left', padx=(6, 2))

        qvar = tk.StringVar()
        entry = tk.Entry(
            search_box,
            textvariable=qvar,
            bg=BG_PANEL,
            fg=FG_PRIMARY,
            insertbackground=ACCENT_MATRIX,
            relief='flat',
            borderwidth=0,
            font=(TERM_FONT, 11, 'bold'),
            justify='right' if is_rtl() else 'left',
        )
        entry.pack(side='left', fill='x', expand=True, ipady=7, padx=(2, 6))

        tk.Button(
            search_box, text='×', command=lambda: qvar.set(''),
            bg=BG_PANEL, fg=FG_MUTED, activebackground=BG_HOVER, activeforeground=ACCENT_DANGER,
            relief='flat', borderwidth=0, font=(MONO_FONT, 11, 'bold'), padx=8, cursor='hand2',
        ).pack(side='right')

        # قائمة الصفوف الغنية القابلة للتمرير
        base_bg = mix(BG_VOID, BG_PANEL, 0.35)
        list_wrap = tk.Frame(shell, bg=base_bg, highlightbackground=BORDER_DIM, highlightthickness=1)
        list_wrap.pack(fill='both', expand=True)

        cv = tk.Canvas(list_wrap, bg=base_bg, highlightthickness=0, borderwidth=0)
        cv._no_global_scroll = True
        sb = ttk.Scrollbar(list_wrap, orient='vertical', command=cv.yview)
        cv.configure(yscrollcommand=sb.set)
        sb.pack(side='left', fill='y')
        cv.pack(side='right', fill='both', expand=True, padx=4, pady=4)

        rows_frame = tk.Frame(cv, bg=base_bg)
        cv.create_window((0, 0), window=rows_frame, anchor='nw', tags='rows_inner')

        def _sync_cv(_e=None):
            if not cv.winfo_exists() or not rows_frame.winfo_exists():
                return
            cw = max(100, cv.winfo_width())
            cv.itemconfig('rows_inner', width=cw)
            cv.configure(scrollregion=(0, 0, cw, max(cv.winfo_height(), rows_frame.winfo_reqheight())))

        rows_frame.bind('<Configure>', _sync_cv)
        cv.bind('<Configure>', _sync_cv)

        def _wheel(event):
            if cv.winfo_exists() and rows_frame.winfo_reqheight() > cv.winfo_height() + 4:
                cv.yview_scroll(int(-event.delta / 120), 'units')
            return 'break'

        cv.bind('<MouseWheel>', _wheel)
        rows_frame.bind('<MouseWheel>', _wheel)

        # شريط التلميحات السفلي
        foot = tk.Frame(shell, bg=BG_VOID)
        foot.pack(fill='x', pady=(8, 0))
        hint_text = tr('↑↓ تنقل  ·  Enter تنفيذ  ·  اكتب للبحث في الأوامر والمشاريع  ·  Esc إغلاق')
        tk.Label(
            foot,
            text=(RLM + hint_text) if is_rtl() else hint_text,
            bg=BG_VOID, fg=FG_MUTED, font=(TERM_FONT, 8),
        ).pack(side='right')

        cat_colors = {
            'التصفح': ACCENT_MATRIX,
            'الوصول السريع': ACCENT_CYAN,
            'التخصصات': ACCENT_CYAN,
            'مشروع': ACCENT_MATRIX,
            'التبويبات': ACCENT_CYAN,
            'Google': ACCENT_AMBER,
            'المشروع الحالي': ACCENT_CYAN,
            'التنقل': ACCENT_MATRIX,
            'العرض': FG_PRIMARY,
            'النظام': FG_MUTED,
        }
        filtered = []
        row_widgets = []
        workspace_buttons = {}
        state = {'sel': 0, 'executing': False}
        active_ws_key = self._active_workspace_key()

        def _exec_fn(fn):
            if fn is None:
                return 'break'
            state['executing'] = True
            _close()
            try:
                self.after(10, fn)
            except Exception:
                fn()
            return 'break'

        def _apply_row_highlight(new_idx, ensure_visible=True):
            if not row_widgets:
                return
            new_idx = max(0, min(len(row_widgets) - 1, int(new_idx)))
            state['sel'] = new_idx
            for i, info in enumerate(row_widgets):
                is_sel = (i == new_idx)
                is_act = bool(info.get('active'))
                if is_sel:
                    rbg = BG_SELECTED
                    tfg = ACCENT_MATRIX
                    bar_col = ACCENT_MATRIX
                elif is_act:
                    rbg = mix(BG_SELECTED, base_bg, 0.45)
                    tfg = ACCENT_MATRIX
                    bar_col = ACCENT_CYAN
                else:
                    rbg = base_bg
                    tfg = info.get('default_fg', FG_PRIMARY)
                    bar_col = rbg
                info['row'].configure(bg=rbg)
                info['bar'].configure(bg=bar_col)
                info['title'].configure(bg=rbg, fg=tfg)
                if info.get('sc') is not None:
                    info['sc'].configure(bg=BG_HEADER if is_sel else BG_VOID)
            if ensure_visible:
                rows_frame.update_idletasks()
                tgt = row_widgets[new_idx]['row']
                ry = tgt.winfo_y()
                rh = tgt.winfo_height()
                tot_h = max(1, rows_frame.winfo_reqheight())
                ch = max(1, cv.winfo_height())
                top_v, bot_v = cv.yview()
                if ry < top_v * tot_h:
                    cv.yview_moveto(ry / tot_h)
                elif (ry + rh) > bot_v * tot_h:
                    cv.yview_moveto(max(0.0, (ry + rh - ch) / tot_h))

        def _run_index(idx):
            if 0 <= idx < len(filtered):
                _, _, fn = filtered[idx]
                return _exec_fn(fn)
            return 'break'

        def _add_workspace_row(item):
            idx = len(filtered)
            is_act = (item.get('key') == active_ws_key)
            filtered.append((item['cat'], item['label'], item['action']))

            row = tk.Frame(rows_frame, bg=base_bg, cursor='hand2')
            row.pack(fill='x', pady=1, padx=4)

            bar = tk.Frame(row, bg=ACCENT_CYAN if is_act else base_bg, width=3)
            bar.pack(side='right' if is_rtl() else 'left', fill='y', padx=(0, 6) if is_rtl() else (0, 6))

            lbl_text = item['label']
            if is_rtl():
                lbl_text = RLM + lbl_text
            default_fg = ACCENT_CYAN if str(item.get('key', '')).startswith('specialty:') else FG_PRIMARY
            title_lbl = tk.Label(
                row,
                text=lbl_text,
                bg=base_bg,
                fg=ACCENT_MATRIX if is_act else default_fg,
                font=(TERM_FONT, 10, 'bold' if is_act else 'normal'),
                anchor='e' if is_rtl() else 'w',
            )
            title_lbl.pack(side='right' if is_rtl() else 'left', fill='x', expand=True, padx=6, pady=5)

            sc_lbl = None
            if is_act:
                sc_lbl = tk.Label(
                    row, text='● ACTIVE', bg=BG_HEADER, fg=ACCENT_MATRIX,
                    font=(MONO_FONT, 7, 'bold'), padx=6, pady=1,
                )
                sc_lbl.pack(side='left' if is_rtl() else 'right', padx=6, pady=5)

            info = {
                'row': row,
                'bar': bar,
                'title': title_lbl,
                'sc': sc_lbl,
                'active': is_act,
                'default_fg': default_fg,
                'key': item.get('key'),
            }
            row_widgets.append(info)
            if item.get('key'):
                workspace_buttons[item['key']] = row

            alt_fn = item.get('alt_action')
            parts = (row, bar, title_lbl) + ((sc_lbl,) if sc_lbl else ())
            for w_part in parts:
                w_part.bind('<Enter>', lambda _e, i=idx: _apply_row_highlight(i, ensure_visible=False))
                w_part.bind('<Button-1>', lambda _e, i=idx: _run_index(i))
                w_part.bind('<MouseWheel>', _wheel)
                if alt_fn is not None:
                    w_part.bind('<Button-2>', lambda _e, f=alt_fn: _exec_fn(f))
                    w_part.bind('<Control-Button-1>', lambda _e, f=alt_fn: _exec_fn(f))

        def _render_workspace_menu():
            active_idx = 0
            for sec in workspace_sections:
                if sec.get('is_footer'):
                    tk.Frame(rows_frame, bg=BORDER_DIM, height=1).pack(fill='x', padx=10, pady=(8, 6))
                sec_hdr = tk.Frame(rows_frame, bg=base_bg)
                sec_hdr.pack(fill='x', padx=10, pady=(8 if not sec.get('is_footer') else 2, 3))

                sec_title = (RLM + sec['title']) if is_rtl() else sec['title']
                tk.Label(
                    sec_hdr,
                    text=sec_title,
                    bg=base_bg,
                    fg=FG_MUTED,
                    font=(TERM_FONT, 8, 'bold'),
                    anchor='e' if is_rtl() else 'w',
                ).pack(side='right' if is_rtl() else 'left')

                hdr_act = sec.get('header_action')
                if hdr_act:
                    btn_txt, btn_fn = hdr_act
                    add_btn = tk.Button(
                        sec_hdr,
                        text=btn_txt,
                        command=lambda f=btn_fn: _exec_fn(f),
                        bg=BG_HEADER, fg=ACCENT_MATRIX,
                        activebackground=ACCENT_MATRIX, activeforeground=BG_VOID,
                        relief='solid', borderwidth=1,
                        font=(TERM_FONT, 8, 'bold'), padx=7, pady=0, cursor='hand2',
                    )
                    add_btn.pack(side='left' if is_rtl() else 'right')
                    workspace_buttons[f"{sec['id']}:add"] = add_btn

                if not sec['items'] and sec['id'] == 'specialties':
                    empty_msg = tr('لا توجد تخصصات بعد — اضغط ＋ لإضافة تخصص')
                    tk.Label(
                        rows_frame,
                        text=(RLM + empty_msg) if is_rtl() else empty_msg,
                        bg=base_bg, fg=FG_MUTED, font=(TERM_FONT, 8),
                        anchor='e' if is_rtl() else 'w', padx=16, pady=3,
                    ).pack(fill='x')
                else:
                    for item in sec['items']:
                        if item.get('key') == active_ws_key:
                            active_idx = len(filtered)
                        _add_workspace_row(item)

            count_lbl.configure(text=f'{len(filtered)} / {len(searchable_items)}')
            _sync_cv()
            _apply_row_highlight(active_idx, ensure_visible=True)

        def _render_filtered_list(tokens):
            matches = []
            for cat, label, kw, fn, alt_fn in searchable_items:
                hay = f'{cat} {label} {kw}'.casefold()
                if all(tok in hay for tok in tokens):
                    matches.append((cat, label, fn, alt_fn))

            count_lbl.configure(text=f'{len(matches)} / {len(searchable_items)}')

            if not matches:
                tk.Label(
                    rows_frame, text=RLM + tr('لا توجد نتائج مطابقة لبحثك.'),
                    bg=base_bg, fg=FG_MUTED, font=(TERM_FONT, 10), pady=28,
                ).pack(fill='x')
                _sync_cv()
                return

            for idx, (cat, label, fn, alt_fn) in enumerate(matches[:70]):
                filtered.append((cat, label, fn))
                row = tk.Frame(rows_frame, bg=base_bg, cursor='hand2')
                row.pack(fill='x', pady=1)

                bar = tk.Frame(row, bg=base_bg, width=3)
                bar.pack(side='right', fill='y', padx=(0, 6))

                badge_col = cat_colors.get(cat, ACCENT_CYAN)
                badge = tk.Label(
                    row, text=RLM + cat, bg=BG_HEADER, fg=badge_col,
                    font=(TERM_FONT, 8, 'bold'), padx=7, pady=2, width=13, anchor='center',
                )
                badge.pack(side='right', padx=(4, 6), pady=5)

                title_lbl = tk.Label(
                    row, text=RLM + label if is_rtl() else label,
                    bg=base_bg, fg=FG_PRIMARY, font=(TERM_FONT, 10, 'bold'),
                    anchor='e' if is_rtl() else 'w',
                )
                title_lbl.pack(side='right', fill='x', expand=True, padx=4, pady=5)

                sc_hint = _infer_shortcut_hint(label, cat)
                sc_lbl = None
                if sc_hint:
                    sc_lbl = tk.Label(
                        row, text=sc_hint, bg=BG_VOID, fg=FG_MUTED,
                        font=(MONO_FONT, 8, 'bold'), padx=6, pady=1,
                    )
                    sc_lbl.pack(side='left', padx=(8, 4), pady=5)

                info = {'row': row, 'bar': bar, 'title': title_lbl, 'sc': sc_lbl, 'active': False, 'default_fg': FG_PRIMARY}
                row_widgets.append(info)

                for w_part in (row, bar, badge, title_lbl) + ((sc_lbl,) if sc_lbl else ()):
                    w_part.bind('<Enter>', lambda _e, i=idx: _apply_row_highlight(i, ensure_visible=False))
                    w_part.bind('<Button-1>', lambda _e, i=idx: _run_index(i))
                    w_part.bind('<MouseWheel>', _wheel)
                    if alt_fn is not None:
                        w_part.bind('<Button-2>', lambda _e, f=alt_fn: _exec_fn(f))
                        w_part.bind('<Control-Button-1>', lambda _e, f=alt_fn: _exec_fn(f))

            _sync_cv()
            _apply_row_highlight(0, ensure_visible=True)

        def _refresh(*_args):
            q = (qvar.get() or '').strip().casefold()
            tokens = [t for t in q.split() if t]
            filtered.clear()
            row_widgets.clear()
            workspace_buttons.clear()
            for child in list(rows_frame.winfo_children()):
                child.destroy()

            if not tokens and in_project:
                _render_workspace_menu()
            else:
                _render_filtered_list(tokens)

        def _move(delta):
            if not row_widgets:
                return 'break'
            _apply_row_highlight(state['sel'] + delta, ensure_visible=True)
            return 'break'

        win._qvar = qvar
        win._entry = entry
        win._rows_frame = rows_frame
        win._close = _close
        win._filtered = filtered
        win._workspace_sections = workspace_sections
        win._workspace_buttons = workspace_buttons

        qvar.trace_add('write', _refresh)
        _refresh()

        entry.bind('<Down>', lambda _e: _move(1))
        entry.bind('<Up>', lambda _e: _move(-1))
        entry.bind('<Next>', lambda _e: _move(6))
        entry.bind('<Prior>', lambda _e: _move(-6))
        entry.bind('<Return>', lambda _e: _run_index(state['sel']))
        entry.bind('<KP_Enter>', lambda _e: _run_index(state['sel']))
        entry.bind('<Escape>', lambda _e: (_close(), 'break')[1])
        win.bind('<Escape>', lambda _e: (_close(), 'break')[1])
        win.bind('<FocusOut>', lambda _e: self.after(90, lambda: _close() if (not state['executing']) and win.winfo_exists() and not win.focus_displayof() else None))

        win.lift()
        win.focus_force()
        entry.focus_set()
        return 'break'

    def get_workspace_shortcut(self):
        sc = load_workspace_shortcut()
        self._workspace_shortcut = sc
        if isinstance(getattr(self, 'cfg', None), dict):
            self.cfg[SETTING_WORKSPACE_SHORTCUT] = sc
        return sc

    def _update_workspace_shortcut_labels(self, sc):
        label_txt = f'[⌘ Workspace · {sc}]'
        for attr in ('_titlebar_cmd_btn', '_explorer_ws_btn', 'workspace_overlay_btn'):
            btn = getattr(self, attr, None)
            if btn is not None:
                try:
                    if btn.winfo_exists():
                        btn.configure(text=label_txt)
                except Exception:
                    pass

    def apply_workspace_shortcut(self, shortcut=None):
        """يطبق اختصار فتح قائمة مساحة العمل (Win+ أو Tk bind_all) ويحدث تسميات الأزرار فورًا."""
        if shortcut is None:
            sc = load_workspace_shortcut()
        else:
            sc = save_workspace_shortcut(shortcut)

        self._workspace_shortcut = sc
        if isinstance(getattr(self, 'cfg', None), dict):
            self.cfg[SETTING_WORKSPACE_SHORTCUT] = sc

        # Unbind previously registered custom Tk bindings cleanly
        prev_bindings = list(getattr(self, '_custom_ws_tk_bindings', None) or [])
        for seq in prev_bindings:
            try:
                self.unbind_all(seq)
            except Exception:
                pass
        self._custom_ws_tk_bindings = []

        win_combo = shortcut_to_win_combo(sc)
        if win_combo is not None:
            self._win_shortcut_combo = win_combo
            self._win_shortcut_enabled = True
            self._active_ws_tk_sequence = None
            try:
                self._install_win_space_hook()
            except Exception:
                pass
        else:
            self._win_shortcut_combo = None
            self._win_shortcut_enabled = False
            tk_seq = shortcut_to_tk_sequence(sc)
            self._active_ws_tk_sequence = tk_seq
            if tk_seq:
                seqs_to_bind = [tk_seq]
                # Also bind opposite case for single-letter keys without Shift ambiguity
                if len(tk_seq) >= 4 and tk_seq[-2].isalpha() and tk_seq[-3] == '-':
                    alt_char = tk_seq[-2].swapcase()
                    alt_seq = tk_seq[:-2] + alt_char + '>'
                    if alt_seq not in seqs_to_bind:
                        seqs_to_bind.append(alt_seq)
                for seq in seqs_to_bind:
                    try:
                        self.bind_all(seq, self.open_quick_palette, add='+')
                        self._custom_ws_tk_bindings.append(seq)
                    except Exception:
                        pass

        self._update_workspace_shortcut_labels(sc)
        return sc

    def _install_win_space_hook(self):
        """يلتقط اختصار Win+<Key> المخصص داخل رصد ويمنع فتح قائمة ابدأ أو تبديل لغة ويندوز."""
        if os.name != 'nt' or getattr(self, '_win_space_hook_thread', None) is not None:
            return
        self._win_space_hook_tid = None
        if not hasattr(self, '_win_shortcut_combo'):
            sc = load_workspace_shortcut()
            combo = shortcut_to_win_combo(sc)
            self._win_shortcut_combo = combo
            self._win_shortcut_enabled = combo is not None

        def _hook_loop():
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            WH_KEYBOARD_LL = 13
            WM_KEYDOWN = 0x0100
            WM_KEYUP = 0x0101
            WM_SYSKEYDOWN = 0x0104
            WM_SYSKEYUP = 0x0105
            VK_LWIN = 0x5B
            VK_RWIN = 0x5C
            VK_CONTROL = 0x11
            VK_MENU = 0x12
            VK_SHIFT = 0x10
            VK_MASK = 0xFC  # VK_NONAME: يقمع فتح قائمة ابدأ عند ترك زر Win
            KEYEVENTF_KEYUP = 0x0002
            LLKHF_INJECTED = 0x10
            GA_ROOT = 2
            my_pid = os.getpid()
            swallowed_up = {'pending_vk': None}

            class KBDLLHOOKSTRUCT(ctypes.Structure):
                _fields_ = [
                    ('vkCode', wintypes.DWORD),
                    ('scanCode', wintypes.DWORD),
                    ('flags', wintypes.DWORD),
                    ('time', wintypes.DWORD),
                    ('dwExtraInfo', ctypes.c_size_t),
                ]

            LRESULT = ctypes.c_ssize_t
            HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
            user32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
            user32.CallNextHookEx.restype = LRESULT
            user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, ctypes.c_void_p, wintypes.DWORD]
            user32.SetWindowsHookExW.restype = ctypes.c_void_p
            user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
            user32.GetAncestor.restype = wintypes.HWND

            def _is_rasd_foreground():
                fg = user32.GetForegroundWindow()
                if not fg:
                    return False
                pid = wintypes.DWORD(0)
                user32.GetWindowThreadProcessId(fg, ctypes.byref(pid))
                if pid.value == my_pid:
                    return True
                root_fg = user32.GetAncestor(fg, GA_ROOT)
                if root_fg and root_fg != fg:
                    user32.GetWindowThreadProcessId(root_fg, ctypes.byref(pid))
                    if pid.value == my_pid:
                        return True
                return False

            def _mods_match(req_mods):
                win_down = bool((user32.GetAsyncKeyState(VK_LWIN) & 0x8000) or (user32.GetAsyncKeyState(VK_RWIN) & 0x8000))
                if not win_down:
                    return False
                ctrl_down = bool(user32.GetAsyncKeyState(VK_CONTROL) & 0x8000)
                alt_down = bool(user32.GetAsyncKeyState(VK_MENU) & 0x8000)
                shift_down = bool(user32.GetAsyncKeyState(VK_SHIFT) & 0x8000)
                if ('Ctrl' in req_mods) != ctrl_down:
                    return False
                if ('Alt' in req_mods) != alt_down:
                    return False
                if ('Shift' in req_mods) != shift_down:
                    return False
                return True

            def _low_level_cb(nCode, wParam, lParam):
                if nCode == 0:
                    kb = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                    if (kb.flags & LLKHF_INJECTED) == 0:
                        combo = getattr(self, '_win_shortcut_combo', None)
                        enabled = bool(getattr(self, '_win_shortcut_enabled', False)) and not bool(getattr(self, '_capturing_workspace_shortcut', False))
                        if enabled and combo is not None:
                            req_mods, target_vk = combo
                            if kb.vkCode == target_vk:
                                if wParam in (WM_KEYDOWN, WM_SYSKEYDOWN):
                                    if _mods_match(req_mods) and _is_rasd_foreground() and load_quick_palette_config().get('win_space_enabled', True):
                                        swallowed_up['pending_vk'] = target_vk
                                        # إرسال مفتاح غير مستخدم حتى لا يفتح زر Win قائمة ابدأ عند رفعه
                                        user32.keybd_event(VK_MASK, 0, 0, 0)
                                        user32.keybd_event(VK_MASK, 0, KEYEVENTF_KEYUP, 0)
                                        try:
                                            self.after(0, self.open_quick_palette)
                                        except Exception:
                                            pass
                                        return 1
                                elif wParam in (WM_KEYUP, WM_SYSKEYUP) and swallowed_up['pending_vk'] == target_vk:
                                    swallowed_up['pending_vk'] = None
                                    return 1
                        elif wParam in (WM_KEYUP, WM_SYSKEYUP) and swallowed_up['pending_vk'] is not None and kb.vkCode == swallowed_up['pending_vk']:
                            swallowed_up['pending_vk'] = None
                            return 1
                return user32.CallNextHookEx(hook_handle, nCode, wParam, lParam)

            cb = HOOKPROC(_low_level_cb)
            self._win_space_hook_cb = cb
            hmod = kernel32.GetModuleHandleW(None)
            hook_handle = user32.SetWindowsHookExW(WH_KEYBOARD_LL, cb, hmod, 0)
            if not hook_handle:
                hook_handle = user32.SetWindowsHookExW(WH_KEYBOARD_LL, cb, None, 0)
            if not hook_handle:
                return
            self._win_space_hook_handle = hook_handle
            self._win_space_hook_tid = kernel32.GetCurrentThreadId()
            msg = wintypes.MSG()
            try:
                while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                    user32.TranslateMessage(ctypes.byref(msg))
                    user32.DispatchMessageW(ctypes.byref(msg))
            finally:
                try:
                    user32.UnhookWindowsHookEx(hook_handle)
                except Exception:
                    pass
                self._win_space_hook_handle = None
                self._win_space_hook_tid = None

        t = threading.Thread(target=_hook_loop, name='rasd-win-space-hook', daemon=True)
        self._win_space_hook_thread = t
        t.start()

    def _uninstall_win_space_hook(self):
        if os.name != 'nt':
            return
        try:
            tid = getattr(self, '_win_space_hook_tid', None)
            if tid:
                ctypes.windll.user32.PostThreadMessageW(int(tid), 0x0012, 0, 0)
        except Exception:
            pass
        try:
            hh = getattr(self, '_win_space_hook_handle', None)
            if hh:
                ctypes.windll.user32.UnhookWindowsHookEx(hh)
                self._win_space_hook_handle = None
        except Exception:
            pass
