# Rasd - نافذة الإعدادات (اللغة + الثيم + اللون المميز + أعمدة Miller) وزر الإعدادات الدائم
import json
from common import *
import storage
from storage import get_app_setting, set_app_setting
import theme as theme_engine

SETTING_LANGUAGE = 'ui_language'
SETTING_THEME = 'ui_theme'
SETTING_ACCENT = 'ui_accent'
SETTING_EXPLORER_STYLE = 'explorer_style'
SETTING_USER_DISPLAY_NAME = 'user_display_name'
SETTING_GCAL_ICS_URL = 'google_calendar_ics_url'
SETTING_QUEST_SYNC_MODE = 'quest_sync_mode'

EXPLORER_STYLES = ('modern', 'classic')
DEFAULT_EXPLORER_STYLE = 'modern'

THEME_ORDER = ('matrix', 'light', 'dark')

MILLER_DEFAULTS = {
    'miller_preview_reserved': True,
    'miller_folder_peeking': False,
    'miller_reduced_motion': False,
    'miller_column_width': 300,
}


def _normalize_miller_value(key, value):
    default = MILLER_DEFAULTS[key]
    if isinstance(default, bool):
        if isinstance(value, str):
            return value.strip().lower() in ('1', 'true', 'yes', 'on')
        return bool(value)
    if isinstance(default, int):
        try:
            iv = int(round(float(value)))
        except Exception:
            iv = default
        return max(300, min(900, iv))
    return value


def _read_config_json():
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


def _write_config_json(data):
    cfg_path = getattr(storage, 'CONFIG_FILE', None)
    if not cfg_path:
        return False
    try:
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        cfg_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        return True
    except Exception:
        return False


def load_miller_settings():
    """يقرأ إعدادات أعمدة Miller من config.json مع القيم الافتراضية النظيفة."""
    raw = _read_config_json()
    result = dict(MILLER_DEFAULTS)
    for k, default in MILLER_DEFAULTS.items():
        if k in raw:
            result[k] = _normalize_miller_value(k, raw[k])
        else:
            db_val = get_app_setting(k, None)
            if db_val is not None:
                result[k] = _normalize_miller_value(k, db_val)
            else:
                result[k] = default
    return result


def save_miller_settings(updates):
    """يحفظ إعدادات أعمدة Miller في config.json (مع الحفاظ على باقي مفاتيح الملف) وفي app_settings."""
    current = load_miller_settings()
    if isinstance(updates, dict):
        for k in MILLER_DEFAULTS:
            if k in updates:
                current[k] = _normalize_miller_value(k, updates[k])
    raw = _read_config_json()
    raw.update(current)
    _write_config_json(raw)
    for k, v in current.items():
        try:
            set_app_setting(k, '1' if v is True else ('0' if v is False else str(v)))
        except Exception:
            pass
    return current


def normalize_explorer_style(value):
    return 'classic' if str(value or '').strip().lower() == 'classic' else 'modern'


def load_explorer_style():
    """يقرأ نمط المستكشف (modern | classic) من config.json مع القيمة الافتراضية 'modern'."""
    raw = _read_config_json()
    if SETTING_EXPLORER_STYLE in raw:
        return normalize_explorer_style(raw[SETTING_EXPLORER_STYLE])
    db_val = get_app_setting(SETTING_EXPLORER_STYLE, None)
    if db_val is not None:
        return normalize_explorer_style(db_val)
    return DEFAULT_EXPLORER_STYLE


def save_explorer_style(style):
    """يحفظ نمط المستكشف (modern | classic) في config.json وفي app_settings."""
    val = normalize_explorer_style(style)
    raw = _read_config_json()
    raw[SETTING_EXPLORER_STYLE] = val
    _write_config_json(raw)
    try:
        set_app_setting(SETTING_EXPLORER_STYLE, val)
    except Exception:
        pass
    return val


def load_user_display_name():
    """يقرأ اسم المستخدم المعروض في شريط الحالة من config.json أو app_settings."""
    raw = _read_config_json()
    if SETTING_USER_DISPLAY_NAME in raw and raw[SETTING_USER_DISPLAY_NAME] is not None:
        return str(raw[SETTING_USER_DISPLAY_NAME]).strip()
    db_val = get_app_setting(SETTING_USER_DISPLAY_NAME, '')
    return str(db_val or '').strip()


def save_user_display_name(name):
    """يحفظ اسم المستخدم المعروض في config.json وفي app_settings."""
    val = str(name or '').strip()
    raw = _read_config_json()
    raw[SETTING_USER_DISPLAY_NAME] = val
    _write_config_json(raw)
    try:
        set_app_setting(SETTING_USER_DISPLAY_NAME, val)
    except Exception:
        pass
    return val


def load_google_calendar_ics_url():
    """يقرأ رابط ICS الخاص بتقويم Google من config.json أو app_settings."""
    raw = _read_config_json()
    if SETTING_GCAL_ICS_URL in raw and raw[SETTING_GCAL_ICS_URL] is not None:
        return str(raw[SETTING_GCAL_ICS_URL]).strip()
    db_val = get_app_setting(SETTING_GCAL_ICS_URL, '')
    return str(db_val or '').strip()


def save_google_calendar_ics_url(url):
    """يحفظ رابط ICS الخاص بتقويم Google في config.json وفي app_settings."""
    val = str(url or '').strip()
    raw = _read_config_json()
    raw[SETTING_GCAL_ICS_URL] = val
    _write_config_json(raw)
    try:
        set_app_setting(SETTING_GCAL_ICS_URL, val)
    except Exception:
        pass
    return val


def load_ui_settings():
    """يُستدعى عند بدء التطبيق قبل إنشاء أي واجهة، لتطبيق اللغة والثيم المحفوظين."""
    language = get_app_setting(SETTING_LANGUAGE, 'ar') or 'ar'
    theme_name = get_app_setting(SETTING_THEME, 'matrix') or 'matrix'
    accent = get_app_setting(SETTING_ACCENT, '') or ''
    set_language(language)
    theme_engine.apply_theme(theme_name, accent or None)
    return language, theme_name, accent


def current_accent(theme_name=None):
    theme_name = theme_name or theme_engine.CURRENT_THEME
    saved = get_app_setting(SETTING_ACCENT, '') or ''
    return saved or theme_engine.DEFAULT_ACCENTS.get(theme_name, '#00FF66')


class SettingsMixin:
    # ------------------------------------------------------------------
    # نمط مستكشف الملفات (الشكل الجديد Miller Columns / الشكل القديم Classic)
    # ------------------------------------------------------------------
    def get_explorer_style(self):
        style = load_explorer_style()
        if not isinstance(getattr(self, 'cfg', None), dict):
            self.cfg = {}
        self.cfg[SETTING_EXPLORER_STYLE] = style
        return style

    def set_explorer_style(self, style, apply=True):
        val = save_explorer_style(style)
        if not isinstance(getattr(self, 'cfg', None), dict):
            self.cfg = {}
        self.cfg[SETTING_EXPLORER_STYLE] = val
        if val == 'modern':
            self.explorer_view_mode = 'columns'
        if apply:
            on_explorer = (
                hasattr(self, 'explorer_page')
                and self.explorer_page is not None
                and self.explorer_page.winfo_exists()
                and bool(self.explorer_page.winfo_manager())
            )
            if on_explorer and getattr(self, 'root', None):
                prev_view_mode = getattr(self, 'view_mode', 'files')
                prev_specialty = getattr(self, 'specialty_filter', None)
                self.build_explorer()
                if prev_view_mode == 'specialty' and prev_specialty and hasattr(self, 'show_specialty'):
                    self.show_specialty(prev_specialty)
                elif prev_view_mode in ('favorites', 'opened', 'added', 'changes', 'recycle_bin') and hasattr(self, 'show_collection'):
                    self.show_collection(prev_view_mode)
            self._render_settings_body()
            self._sync_miller_section_visibility()
        return val

    # ------------------------------------------------------------------
    # الملف الشخصي ومهام اليوم (User Profile & Google Calendar Quest HUD)
    # ------------------------------------------------------------------
    def get_user_display_name(self):
        val = load_user_display_name()
        if isinstance(getattr(self, 'cfg', None), dict):
            self.cfg[SETTING_USER_DISPLAY_NAME] = val
        return val

    def set_user_display_name(self, name, apply=True):
        val = save_user_display_name(name)
        if not isinstance(getattr(self, 'cfg', None), dict):
            self.cfg = {}
        self.cfg[SETTING_USER_DISPLAY_NAME] = val
        if apply and hasattr(self, 'refresh_quest_hud'):
            try:
                self.refresh_quest_hud()
            except Exception:
                pass
        return val

    def get_google_calendar_ics_url(self):
        val = load_google_calendar_ics_url()
        if isinstance(getattr(self, 'cfg', None), dict):
            self.cfg[SETTING_GCAL_ICS_URL] = val
        return val

    def set_google_calendar_ics_url(self, url, apply=True):
        val = save_google_calendar_ics_url(url)
        if not isinstance(getattr(self, 'cfg', None), dict):
            self.cfg = {}
        self.cfg[SETTING_GCAL_ICS_URL] = val
        if apply and hasattr(self, 'refresh_quest_hud'):
            try:
                self.refresh_quest_hud(fetch_calendar=True)
            except TypeError:
                try:
                    self.refresh_quest_hud()
                except Exception:
                    pass
            except Exception:
                pass
        return val

    def get_quest_sync_mode(self):
        import quest_hud
        val = quest_hud.load_quest_sync_mode()
        if isinstance(getattr(self, 'cfg', None), dict):
            self.cfg[SETTING_QUEST_SYNC_MODE] = val
        return val

    def set_quest_sync_mode(self, mode, apply=True):
        import quest_hud
        val = quest_hud.save_quest_sync_mode(mode)
        if not isinstance(getattr(self, 'cfg', None), dict):
            self.cfg = {}
        self.cfg[SETTING_QUEST_SYNC_MODE] = val
        mode_var = getattr(self, '_quest_sync_mode_var', None)
        if mode_var is not None:
            try:
                if mode_var.get() != val:
                    mode_var.set(val)
            except Exception:
                pass
        self._sync_quest_mode_panels(val)
        if apply and hasattr(self, 'refresh_quest_hud'):
            try:
                self.refresh_quest_hud(fetch_calendar=True)
            except TypeError:
                try:
                    self.refresh_quest_hud()
                except Exception:
                    pass
            except Exception:
                pass
        return val

    # ------------------------------------------------------------------
    # إعدادات أعمدة Miller (حفظ وتطبيق فوري)
    # ------------------------------------------------------------------
    def get_miller_settings(self):
        cfg = load_miller_settings()
        if not isinstance(getattr(self, 'cfg', None), dict):
            self.cfg = dict(cfg)
        else:
            for k, v in cfg.items():
                self.cfg[k] = v
        return dict(cfg)

    def set_miller_setting(self, key, value, apply=True):
        if key not in MILLER_DEFAULTS:
            raise KeyError(f'Unknown Miller setting: {key}')
        if apply:
            saved = self.apply_miller_settings(**{key: value})
            return saved[key]
        saved = save_miller_settings({key: value})
        if not isinstance(getattr(self, 'cfg', None), dict):
            self.cfg = dict(saved)
        else:
            self.cfg.update(saved)
        return saved[key]

    def apply_miller_settings(self, **overrides):
        """يطبق إعدادات أعمدة Miller فورًا على الواجهة الحية ويحفظ أي تعديلات."""
        base = load_miller_settings()
        if not isinstance(getattr(self, 'cfg', None), dict):
            self.cfg = dict(base)
        else:
            for k in MILLER_DEFAULTS:
                if k in self.cfg:
                    base[k] = _normalize_miller_value(k, self.cfg[k])
        for k in MILLER_DEFAULTS:
            if k in overrides and overrides[k] is not None:
                base[k] = _normalize_miller_value(k, overrides[k])
        saved = save_miller_settings(base)
        self.cfg.update(saved)

        mv = getattr(self, 'miller_view', None)
        if mv is not None:
            try:
                exists = mv.winfo_exists() if hasattr(mv, 'winfo_exists') else True
            except Exception:
                exists = False
            if exists:
                if hasattr(mv, 'apply_settings'):
                    try:
                        mv.apply_settings(
                            preview_reserved=saved['miller_preview_reserved'],
                            folder_peeking=saved['miller_folder_peeking'],
                            reduced_motion=saved['miller_reduced_motion'],
                            column_width=saved['miller_column_width'],
                        )
                    except Exception:
                        pass
                else:
                    for setter, attr, key in (
                        ('set_preview_reserved', 'preview_reserved', 'miller_preview_reserved'),
                        ('set_folder_peeking', 'folder_peeking', 'miller_folder_peeking'),
                        ('set_reduced_motion', 'reduced_motion', 'miller_reduced_motion'),
                        ('set_column_width', 'column_width', 'miller_column_width'),
                    ):
                        val = saved[key]
                        try:
                            if hasattr(mv, setter):
                                getattr(mv, setter)(val)
                            elif hasattr(mv, attr):
                                setattr(mv, attr, val)
                        except Exception:
                            pass
                    for method_name in ('relayout', 'refresh_layout', '_relayout'):
                        if hasattr(mv, method_name):
                            try:
                                getattr(mv, method_name)()
                                break
                            except Exception:
                                pass
        if hasattr(self, '_on_miller_settings_applied'):
            try:
                self._on_miller_settings_applied(dict(saved))
            except Exception:
                pass
        return dict(saved)

    # ------------------------------------------------------------------
    # التطبيق الفوري
    # ------------------------------------------------------------------
    def apply_ui_settings(self, language=None, theme=None, accent=None, persist=True):
        if language:
            set_language(language)
            if persist:
                set_app_setting(SETTING_LANGUAGE, language)
        if theme:
            if persist:
                set_app_setting(SETTING_THEME, theme)
        if accent is not None:
            if persist:
                set_app_setting(SETTING_ACCENT, accent or '')

        theme_engine.apply_theme(theme or theme_engine.CURRENT_THEME,
                                 accent if accent is not None else (get_app_setting(SETTING_ACCENT, '') or None))
        for step in (self.setup_style, self._apply_widget_defaults, self._restyle_titlebar):
            try:
                step()
            except Exception:
                pass
        try:
            import localize_ui
            localize_ui.retranslate_tree(self)
        except Exception:
            pass
        self.rebuild_current_screen()
        self._render_settings_body()
        return True

    # ------------------------------------------------------------------
    # النافذة
    # ------------------------------------------------------------------
    def open_settings(self, initial_tab='general'):
        win = getattr(self, '_settings_dialog', None)
        try:
            if win is not None and win.winfo_exists():
                win.lift()
                win.focus_force()
                if initial_tab == 'launcher' and getattr(self, '_settings_nb', None):
                    try:
                        self._settings_nb.select(1)
                    except Exception:
                        pass
                return
        except tk.TclError:
            pass
        win = tk.Toplevel(self)
        win.withdraw()
        win.title(tr('الإعدادات'))
        win.configure(bg=BG_VOID)
        win.resizable(False, False)
        win.transient(self)
        win.protocol('WM_DELETE_WINDOW', self.close_settings)
        self._settings_dialog = win
        self._settings_body = None
        self._settings_active_tab = 1 if initial_tab == 'launcher' else 0
        self._render_settings_body()
        try:
            self._center_settings_window(win)
            win.deiconify()
            win.lift()
            win.focus_force()
        except Exception:
            win.deiconify()

    def _center_settings_window(self, win):
        win.update_idletasks()
        max_h = max(520, self.winfo_screenheight() - 80)
        width = max(600, win.winfo_reqwidth())
        height = min(max_h, max(540, win.winfo_reqheight()))
        x = self.winfo_x() + max(0, (self.winfo_width() - width) // 2)
        y = self.winfo_y() + max(0, (self.winfo_height() - height) // 2)
        win.geometry(f'{width}x{height}+{x}+{y}')

    def close_settings(self):
        self._cancel_shortcut_capture()
        win = getattr(self, '_settings_dialog', None)
        try:
            if win is not None and win.winfo_exists():
                win.destroy()
        except tk.TclError:
            pass
        self._settings_dialog = None
        self._settings_body = None

    # ------------------------------------------------------------------
    # بناء المحتوى (يُعاد بناؤه بعد كل تغيير حتى تتبدل الألوان فورًا)
    # ------------------------------------------------------------------
    def _t(self, text):
        value = tr(text)
        return RLM + value if is_rtl() else value

    def _render_settings_body(self):
        win = getattr(self, '_settings_dialog', None)
        try:
            if win is None or not win.winfo_exists():
                return
        except tk.TclError:
            return
        win.configure(bg=BG_VOID)
        win.title(tr('الإعدادات'))
        old = getattr(self, '_settings_body', None)
        if old is not None:
            try:
                old.destroy()
            except tk.TclError:
                pass

        side = 'right'
        anchor = 'e'

        body = tk.Frame(win, bg=BG_VOID)
        body.pack(fill='both', expand=True, padx=14, pady=14)
        self._settings_body = body

        head = tk.Frame(body, bg=BG_HEADER, height=44, highlightbackground=ACCENT_MATRIX, highlightthickness=1)
        head.pack(fill='x')
        head.pack_propagate(False)
        tk.Label(head, text=self._t('الإعدادات'), bg=BG_HEADER, fg=ACCENT_MATRIX,
                 font=(TERM_FONT, 12, 'bold'), anchor=anchor).pack(side=side, padx=14, pady=10)
        tk.Button(head, text=tr('[✖]'), command=self.close_settings,
                  bg=BG_HEADER, fg=ACCENT_DANGER, activebackground=ACCENT_DANGER,
                  activeforeground=BG_VOID, relief='solid', borderwidth=1,
                  font=(MONO_FONT, 9, 'bold'), padx=6, pady=0, cursor='hand2').pack(side='left' if side == 'right' else 'right', padx=8)

        nb = ttk.Notebook(body)
        nb.pack(fill='both', expand=True, pady=(10, 0))
        self._settings_nb = nb

        tab_general = tk.Frame(nb, bg=BG_VOID)
        tab_launcher = tk.Frame(nb, bg=BG_VOID)
        nb.add(tab_general, text=self._t(' 🎨 المظهر واللغة '))
        nb.add(tab_launcher, text=self._t(' ⌘ قائمة مساحة العمل '))

        general_host = self._make_scrollable_tab(tab_general)
        launcher_host = self._make_scrollable_tab(tab_launcher)

        self._build_language_section(general_host, side, anchor)
        self._build_theme_section(general_host, side, anchor)
        self._build_accent_section(general_host, side, anchor)
        self._build_explorer_style_section(general_host, side, anchor)
        self._build_miller_section(general_host, side, anchor)
        self._build_profile_quest_section(general_host, side, anchor)
        self._build_relations_section(general_host, side, anchor)
        self._build_launcher_section(launcher_host, side, anchor)

        try:
            idx = int(getattr(self, '_settings_active_tab', 0) or 0)
            if idx in (0, 1):
                nb.select(idx)
        except Exception:
            pass
        nb.bind('<<NotebookTabChanged>>', lambda _e: setattr(self, '_settings_active_tab', nb.index(nb.select())))

        foot = tk.Frame(body, bg=BG_VOID)
        foot.pack(fill='x', pady=(10, 0))
        tk.Label(foot, text=self._t('يتم الحفظ والتطبيق فورًا.'), bg=BG_VOID, fg=FG_MUTED,
                 font=(TERM_FONT, 9), anchor=anchor).pack(side=side, padx=4)
        tk.Button(foot, text=self._t('إغلاق'), command=self.close_settings,
                  bg=ACCENT_MATRIX, fg=BG_VOID, activebackground=BG_SELECTED,
                  activeforeground=FG_PRIMARY, relief='solid', borderwidth=1,
                  font=(TERM_FONT, 10, 'bold'), padx=18, pady=6, cursor='hand2').pack(side='left' if side == 'right' else 'right', padx=4)

        try:
            self._center_settings_window(win)
        except Exception:
            pass

    def _make_scrollable_tab(self, parent):
        """ينشئ حاوية قابلة للتمرير داخل تبويب الإعدادات حتى لا تنقص البطاقات على الشاشات الصغيرة."""
        cv = tk.Canvas(parent, bg=BG_VOID, highlightthickness=0, borderwidth=0, height=460)
        cv._no_global_scroll = True
        sb = ttk.Scrollbar(parent, orient='vertical', command=cv.yview)
        cv.configure(yscrollcommand=sb.set)
        sb.pack(side='left', fill='y')
        cv.pack(side='right', fill='both', expand=True)

        inner = tk.Frame(cv, bg=BG_VOID)
        win_id = cv.create_window((0, 0), window=inner, anchor='nw')

        def _sync(_e=None):
            if not cv.winfo_exists() or not inner.winfo_exists():
                return
            cw = max(100, cv.winfo_width())
            cv.itemconfig(win_id, width=cw)
            cv.configure(scrollregion=(0, 0, cw, max(cv.winfo_height(), inner.winfo_reqheight() + 8)))

        def _wheel(event):
            if cv.winfo_exists() and inner.winfo_reqheight() > cv.winfo_height() + 4:
                cv.yview_scroll(int(-event.delta / 120), 'units')
            return 'break'

        inner.bind('<Configure>', _sync)
        cv.bind('<Configure>', _sync)
        cv.bind('<MouseWheel>', _wheel)
        inner.bind('<MouseWheel>', _wheel)
        return inner

    # ------------------------------------------------------------------
    # مسجّل اختصار الكيبورد (Game-Style Keybinding Recorder)
    # ------------------------------------------------------------------
    def _cancel_shortcut_capture(self):
        self._capturing_workspace_shortcut = False
        win = getattr(self, '_settings_dialog', None)
        bind_id = getattr(self, '_shortcut_capture_bind_id', None)
        if win is not None and bind_id:
            try:
                if win.winfo_exists():
                    win.unbind('<KeyPress>', bind_id)
            except Exception:
                pass
        self._shortcut_capture_bind_id = None
        try:
            from quick_palette import load_workspace_shortcut
            sc = load_workspace_shortcut()
            badge = getattr(self, '_shortcut_badge_lbl', None)
            if badge is not None and badge.winfo_exists():
                badge.configure(text=f'[⌘ {sc}]', fg=ACCENT_CYAN, bg=BG_VOID, highlightbackground=ACCENT_MATRIX)
            btn = getattr(self, '_shortcut_edit_btn', None)
            if btn is not None and btn.winfo_exists():
                btn.configure(text=self._t('⌨ تعديل الاختصار'), bg=BG_HEADER, fg=FG_PRIMARY)
            status = getattr(self, '_shortcut_status_lbl', None)
            if status is not None and status.winfo_exists():
                status.configure(text='', fg=FG_MUTED)
        except Exception:
            pass

    def _start_shortcut_capture(self):
        if getattr(self, '_capturing_workspace_shortcut', False):
            self._cancel_shortcut_capture()
            return
        win = getattr(self, '_settings_dialog', None)
        if win is None:
            return
        try:
            if not win.winfo_exists():
                return
        except tk.TclError:
            return
        self._capturing_workspace_shortcut = True
        badge = getattr(self, '_shortcut_badge_lbl', None)
        if badge is not None and badge.winfo_exists():
            badge.configure(text='[ ... ]', fg=ACCENT_AMBER, bg=BG_SELECTED, highlightbackground=ACCENT_AMBER)
        btn = getattr(self, '_shortcut_edit_btn', None)
        if btn is not None and btn.winfo_exists():
            btn.configure(text=self._t('✖ إلغاء التسجيل'), bg=BG_SELECTED, fg=ACCENT_AMBER)
        status = getattr(self, '_shortcut_status_lbl', None)
        if status is not None and status.winfo_exists():
            status.configure(
                text=self._t('اضغط على الاختصار الجديد من الكيبورد... (Esc للإلغاء)'),
                fg=ACCENT_AMBER,
            )
        try:
            win.focus_force()
            self._shortcut_capture_bind_id = win.bind('<KeyPress>', self._on_shortcut_capture_keypress)
        except Exception:
            pass

    def _detect_capture_modifiers(self, event):
        state = int(getattr(event, 'state', 0) or 0)
        mods = []
        if state & 0x0004:
            mods.append('Ctrl')
        if (state & 0x20000) or (state & 0x0008):
            mods.append('Alt')
        if state & 0x0001:
            mods.append('Shift')

        explicit_win = getattr(event, 'win_mod', None)
        if explicit_win is not None:
            win_down = bool(explicit_win)
        else:
            win_down = bool(state & 0x0040)
            if not win_down and os.name == 'nt' and getattr(event, 'widget', None) is not None:
                try:
                    u32 = ctypes.windll.user32
                    win_down = bool((u32.GetAsyncKeyState(0x5B) & 0x8000) or (u32.GetAsyncKeyState(0x5C) & 0x8000))
                except Exception:
                    win_down = False
        if win_down:
            mods.append('Win')
        return mods

    def _on_shortcut_capture_keypress(self, event):
        if not getattr(self, '_capturing_workspace_shortcut', False):
            return None
        from quick_palette import _parse_shortcut_parts, normalize_shortcut

        keysym = str(getattr(event, 'keysym', '') or '')
        if not keysym:
            return 'break'
        if keysym == 'Escape':
            self._cancel_shortcut_capture()
            return 'break'

        mod_keysyms = {
            'Control_L', 'Control_R', 'Shift_L', 'Shift_R',
            'Alt_L', 'Alt_R', 'Super_L', 'Super_R',
            'Win_L', 'Win_R', 'Meta_L', 'Meta_R',
        }
        mods = self._detect_capture_modifiers(event)
        if keysym in mod_keysyms:
            key_mod_map = {
                'Control_L': 'Ctrl', 'Control_R': 'Ctrl',
                'Alt_L': 'Alt', 'Alt_R': 'Alt',
                'Shift_L': 'Shift', 'Shift_R': 'Shift',
                'Super_L': 'Win', 'Super_R': 'Win',
                'Win_L': 'Win', 'Win_R': 'Win',
                'Meta_L': 'Win', 'Meta_R': 'Win',
            }
            m = key_mod_map.get(keysym)
            if m and m not in mods:
                mods.append(m)
            badge = getattr(self, '_shortcut_badge_lbl', None)
            if badge is not None and badge.winfo_exists():
                badge.configure(text=f"[⌘ {'+'.join(mods)}+...]")
            return 'break'

        candidate = '+'.join(mods + [keysym]) if mods else keysym
        if _parse_shortcut_parts(candidate) is None:
            status = getattr(self, '_shortcut_status_lbl', None)
            if status is not None and status.winfo_exists():
                status.configure(
                    text=self._t('استخدم Ctrl أو Alt أو Shift أو Win مع مفتاح، أو F1-F12 (Esc للإلغاء)'),
                    fg=ACCENT_DANGER,
                )
            return 'break'

        new_sc = normalize_shortcut(candidate)
        self._commit_captured_shortcut(new_sc)
        return 'break'

    def _commit_captured_shortcut(self, new_shortcut):
        self._cancel_shortcut_capture()
        if hasattr(self, 'apply_workspace_shortcut'):
            sc = self.apply_workspace_shortcut(new_shortcut)
        else:
            from quick_palette import save_workspace_shortcut
            sc = save_workspace_shortcut(new_shortcut)
        badge = getattr(self, '_shortcut_badge_lbl', None)
        if badge is not None and badge.winfo_exists():
            badge.configure(text=f'[⌘ {sc}]', fg=ACCENT_MATRIX, bg=BG_VOID, highlightbackground=ACCENT_MATRIX)
        status = getattr(self, '_shortcut_status_lbl', None)
        if status is not None and status.winfo_exists():
            status.configure(text=self._t(f'✓ تم حفظ وتطبيق الاختصار: {sc}'), fg=ACCENT_MATRIX)
        return sc

    def _reset_workspace_shortcut(self):
        from quick_palette import DEFAULT_WORKSPACE_SHORTCUT
        return self._commit_captured_shortcut(DEFAULT_WORKSPACE_SHORTCUT)

    def _build_launcher_section(self, parent, side, anchor):
        from quick_palette import (
            DEFAULT_WORKSPACE_SHORTCUT,
            QUICK_PALETTE_DEFAULTS,
            load_quick_palette_config,
            load_workspace_shortcut,
            save_quick_palette_config,
        )

        # 1) بطاقة مسجل الاختصار (Game-Style Keybinding Recorder)
        sc_inner = self._section(parent, 'اختصار فتح قائمة مساحة العمل (Keybinding)', side, anchor)
        cur_sc = load_workspace_shortcut()

        sc_row = tk.Frame(sc_inner, bg=BG_PANEL)
        sc_row.pack(fill='x', pady=(2, 4))

        badge = tk.Label(
            sc_row,
            text=f'[⌘ {cur_sc}]',
            bg=BG_VOID,
            fg=ACCENT_CYAN,
            font=(MONO_FONT, 10, 'bold'),
            padx=12,
            pady=5,
            highlightbackground=ACCENT_MATRIX,
            highlightthickness=1,
        )
        badge.pack(side=side, padx=(0, 8) if side == 'left' else (8, 0))
        self._shortcut_badge_lbl = badge

        edit_btn = tk.Button(
            sc_row,
            text=self._t('⌨ تعديل الاختصار'),
            command=self._start_shortcut_capture,
            bg=BG_HEADER,
            fg=FG_PRIMARY,
            activebackground=BG_SELECTED,
            activeforeground=ACCENT_MATRIX,
            relief='solid',
            borderwidth=1,
            font=(TERM_FONT, 9, 'bold'),
            padx=12,
            pady=4,
            cursor='hand2',
        )
        edit_btn.pack(side=side, padx=4)
        self._shortcut_edit_btn = edit_btn

        reset_btn = tk.Button(
            sc_row,
            text=self._t(f'افتراضي ({DEFAULT_WORKSPACE_SHORTCUT})'),
            command=self._reset_workspace_shortcut,
            bg=BG_HEADER,
            fg=FG_MUTED,
            activebackground=BG_HOVER,
            activeforeground=ACCENT_CYAN,
            relief='solid',
            borderwidth=1,
            font=(TERM_FONT, 8, 'bold'),
            padx=10,
            pady=4,
            cursor='hand2',
        )
        reset_btn.pack(side='left' if side == 'right' else 'right', padx=4)
        self._shortcut_reset_btn = reset_btn

        status_lbl = tk.Label(
            sc_inner,
            text='',
            bg=BG_PANEL,
            fg=FG_MUTED,
            font=(TERM_FONT, 8, 'bold'),
            anchor=anchor,
            justify='right' if is_rtl() else 'left',
        )
        status_lbl.pack(fill='x', pady=(2, 0))
        self._shortcut_status_lbl = status_lbl

        # 2) بطاقة تخصيص أقسام قائمة مساحة العمل (Quick Workspace Menu)
        cfg = load_quick_palette_config()
        inner = self._section(parent, 'أقسام قائمة مساحة العمل (Quick Workspace Menu)', side, anchor)
        tk.Label(
            inner,
            text=self._t('اختر الأقسام التي تظهر عند فتح قائمة مساحة العمل والبحث السريع:'),
            bg=BG_PANEL, fg=FG_MUTED, font=(TERM_FONT, 8), anchor=anchor, justify='right' if is_rtl() else 'left',
        ).pack(fill='x', pady=(0, 6))

        vars_map = {}
        options = (
            ('show_browse', '📂 التصفح (ملفات المجلدات / ملفات المشروع)'),
            ('show_quick_access', '⚡ الوصول السريع (المفضلة، المفتوحة/المضافة حديثًا، التغييرات، Google، الشجرات، المهملات)'),
            ('show_specialties', '🏷 التخصصات (+ زر إضافة تخصص)'),
            ('show_project_actions', '🧰 إجراءات المشروع (فتح مجلد المشروع، نسخة من المشروع)'),
            ('show_projects', '📁 البحث في كل المشاريع (مجلد Log — يحدث تلقائيًا)'),
            ('open_project_in_new_tab', '📑 فتح المشروع المختار من القائمة في تبويب جديد تلقائيًا'),
            ('show_system', '⚙ أوامر النظام (الإعدادات، الحماية، التحديثات)'),
        )

        count_var = tk.StringVar()

        def _update_count():
            n = 0
            try:
                if hasattr(self, 'build_workspace_menu_sections'):
                    for sec in self.build_workspace_menu_sections():
                        n += len(sec.get('items', []))
                if hasattr(self, 'build_quick_palette_items'):
                    n = max(n, len(self.build_quick_palette_items()))
                count_var.set(self._t(f'العناصر المتاحة حاليًا: {n} عنصر'))
            except Exception:
                pass

        def _on_toggle():
            merged = load_quick_palette_config()
            for k, v in vars_map.items():
                merged[k] = bool(v.get())
            save_quick_palette_config(merged)
            _update_count()

        for key, lbl in options:
            var = tk.BooleanVar(value=bool(cfg.get(key, QUICK_PALETTE_DEFAULTS[key])))
            vars_map[key] = var
            cb = tk.Checkbutton(
                inner,
                text=self._t(lbl),
                variable=var,
                command=_on_toggle,
                bg=BG_PANEL,
                fg=FG_PRIMARY,
                selectcolor=BG_VOID,
                activebackground=BG_PANEL,
                activeforeground=ACCENT_MATRIX,
                font=(TERM_FONT, 9),
                anchor=anchor,
                cursor='hand2',
            )
            cb.pack(fill='x', pady=2)

        self._launcher_setting_vars = vars_map
        _update_count()
        act_row = tk.Frame(inner, bg=BG_PANEL)
        act_row.pack(fill='x', pady=(8, 0))
        tk.Label(act_row, textvariable=count_var, bg=BG_PANEL, fg=ACCENT_CYAN, font=(TERM_FONT, 8, 'bold')).pack(side=side)

        def _reset_defaults():
            save_quick_palette_config(QUICK_PALETTE_DEFAULTS)
            for k, v in vars_map.items():
                v.set(bool(QUICK_PALETTE_DEFAULTS[k]))
            _update_count()

        tk.Button(
            act_row, text=self._t('↺ استعادة الافتراضي'), command=_reset_defaults,
            bg=BG_HEADER, fg=FG_PRIMARY, activebackground=BG_HOVER, relief='solid', borderwidth=1,
            font=(TERM_FONT, 8, 'bold'), padx=10, pady=3, cursor='hand2',
        ).pack(side='left' if side == 'right' else 'right', padx=4)

        if hasattr(self, 'open_quick_palette'):
            tk.Button(
                act_row, text=self._t('⌘ معاينة القائمة الآن'),
                command=lambda: (self.close_settings(), self.after(40, self.open_quick_palette)),
                bg=BG_SELECTED, fg=ACCENT_MATRIX, activebackground=ACCENT_MATRIX, activeforeground=BG_VOID,
                relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'), padx=10, pady=3, cursor='hand2',
            ).pack(side='left' if side == 'right' else 'right', padx=4)

    def _section(self, parent, title, side, anchor):
        card = tk.Frame(parent, bg=BG_PANEL, highlightbackground=BORDER_DIM, highlightthickness=1)
        card.pack(fill='x', pady=(10, 0))
        tk.Label(card, text=self._t(title), bg=BG_PANEL, fg=FG_PRIMARY,
                 font=(TERM_FONT, 10, 'bold'), anchor=anchor).pack(fill='x', padx=12, pady=(8, 4))
        inner = tk.Frame(card, bg=BG_PANEL)
        inner.pack(fill='x', padx=12, pady=(0, 10))
        return inner

    def _build_language_section(self, parent, side, anchor):
        inner = self._section(parent, 'اللغة', side, anchor)
        current = get_language()
        for code, label in (('ar', 'العربية'), ('en', 'English')):
            active = current == code
            tk.Button(
                inner, text=(RLM + label if code == 'ar' else label),
                command=lambda c=code: self.apply_ui_settings(language=c),
                bg=BG_SELECTED if active else BG_HEADER,
                fg=ACCENT_MATRIX if active else FG_PRIMARY,
                activebackground=BG_HOVER, activeforeground=ACCENT_MATRIX,
                relief='solid', borderwidth=1, font=(TERM_FONT, 10, 'bold'),
                padx=22, pady=7, cursor='hand2',
            ).pack(side=side, padx=(0, 8) if side == 'left' else (8, 0))

    def _build_theme_section(self, parent, side, anchor):
        inner = self._section(parent, 'الثيم', side, anchor)
        current = theme_engine.CURRENT_THEME
        accent = current_accent()
        for name in THEME_ORDER:
            active = current == name
            palette = theme_engine.build_palette(name, accent if name != 'matrix' else None)
            card = tk.Frame(inner, bg=BG_ALT_ROW,
                            highlightbackground=ACCENT_MATRIX if active else BORDER_DIM,
                            highlightthickness=2 if active else 1, cursor='hand2')
            card.pack(side=side, padx=6, pady=2)

            preview = tk.Frame(card, bg=palette['BG_VOID'], width=96, height=44)
            preview.pack(fill='x')
            preview.pack_propagate(False)
            tk.Frame(preview, bg=palette['BG_HEADER'], height=10).pack(fill='x')
            bar = tk.Frame(preview, bg=palette['BG_VOID'])
            bar.pack(fill='both', expand=True, padx=6, pady=(4, 0))
            tk.Frame(bar, bg=palette['ACCENT_MATRIX'], width=24, height=5).pack(anchor='w')
            tk.Frame(bar, bg=palette['FG_MUTED'], width=54, height=3).pack(anchor='w', pady=(4, 0))

            label = theme_engine.THEME_LABELS.get(name, {}).get(get_language(), name)
            theme_label = tk.Label(card, text=label, bg=BG_ALT_ROW,
                                   fg=ACCENT_MATRIX if active else FG_PRIMARY,
                                   font=(TERM_FONT, 9, 'bold'), cursor='hand2')
            theme_label.pack(padx=8, pady=5)

            for widget in (card, preview, bar, theme_label):
                widget.bind('<Button-1>', lambda e, n=name: self.apply_ui_settings(theme=n))
            for child in (preview,) + tuple(preview.winfo_children()):
                child.bind('<Button-1>', lambda e, n=name: self.apply_ui_settings(theme=n))

    def _build_accent_section(self, parent, side, anchor):
        inner = self._section(parent, 'اللون المميز', side, anchor)
        theme_name = theme_engine.CURRENT_THEME
        current = current_accent()
        if theme_name == 'matrix':
            tk.Label(inner, text=self._t('ثيم Matrix يستخدم اللون الأخضر المميز افتراضيًا.'),
                     bg=BG_PANEL, fg=FG_MUTED, font=(TERM_FONT, 9), anchor=anchor).pack(fill='x')
            return
        row = tk.Frame(inner, bg=BG_PANEL)
        row.pack(fill='x', pady=(0, 6))
        for color in theme_engine.ACCENT_PRESETS:
            selected = color.upper() == current.upper()
            swatch = tk.Frame(row, bg=color, width=26, height=26, cursor='hand2',
                              highlightbackground=ACCENT_MATRIX if selected else BORDER_DIM,
                              highlightthickness=2 if selected else 1)
            swatch.pack(side=side, padx=3)
            swatch.bind('<Button-1>', lambda e, c=color: self.apply_ui_settings(accent=c))
        tk.Button(row, text=self._t('لون مخصص...'), command=self._pick_custom_accent,
                  bg=BG_HEADER, fg=FG_PRIMARY, activebackground=BG_HOVER,
                  activeforeground=ACCENT_MATRIX, relief='solid', borderwidth=1,
                  font=(TERM_FONT, 9, 'bold'), padx=10, pady=4, cursor='hand2').pack(side='left' if side == 'right' else 'right', padx=6)

    def _pick_custom_accent(self):
        win = getattr(self, '_settings_dialog', None)
        try:
            _, color = colorchooser.askcolor(color=current_accent(), parent=win, title=tr('اختر اللون المميز'))
        except Exception:
            _, color = colorchooser.askcolor(color=current_accent())
        if color:
            self.apply_ui_settings(accent=color)

    def _build_explorer_style_section(self, parent, side, anchor):
        current = self.get_explorer_style()
        inner = self._section(parent, 'شكل مستكشف الملفات (Explorer Style)', side, anchor)
        self._explorer_style_card = inner.master
        row = tk.Frame(inner, bg=BG_PANEL)
        row.pack(fill='x')
        self._explorer_style_cards = {}
        options = (
            (
                'modern',
                'الشكل الجديد (Strata Miller Columns)',
                'أعمدة Miller (حتى 3 أعمدة) · معاينة تلقائية · قائمة مساحة العمل',
            ),
            (
                'classic',
                'الشكل القديم (Classic Explorer)',
                'القائمة الجانبية الثابتة (WORKSPACE) · معاينة يسارًا · أزرار التنقل',
            ),
        )
        for style_key, title_txt, desc_txt in options:
            active = (current == style_key)
            card = tk.Frame(
                row,
                bg=BG_SELECTED if active else BG_HEADER,
                highlightbackground=ACCENT_MATRIX if active else BORDER_DIM,
                highlightthickness=2 if active else 1,
                cursor='hand2',
            )
            card.pack(side=side, fill='x', expand=True, padx=4, pady=2)
            lbl_title = tk.Label(
                card,
                text=self._t(('● ' if active else '○ ') + title_txt),
                bg=BG_SELECTED if active else BG_HEADER,
                fg=ACCENT_MATRIX if active else FG_PRIMARY,
                font=(TERM_FONT, 9, 'bold'),
                anchor=anchor,
                cursor='hand2',
            )
            lbl_title.pack(fill='x', padx=10, pady=(6, 1))
            lbl_desc = tk.Label(
                card,
                text=self._t(desc_txt),
                bg=BG_SELECTED if active else BG_HEADER,
                fg=FG_PRIMARY if active else FG_MUTED,
                font=(TERM_FONT, 8),
                anchor=anchor,
                cursor='hand2',
            )
            lbl_desc.pack(fill='x', padx=10, pady=(0, 6))
            for w in (card, lbl_title, lbl_desc):
                w.bind('<Button-1>', lambda _e, s=style_key: self.set_explorer_style(s, apply=True))
            self._explorer_style_cards[style_key] = card

    def _sync_miller_section_visibility(self):
        card = getattr(self, '_miller_settings_card', None)
        if card is None:
            return
        try:
            if not card.winfo_exists():
                return
        except tk.TclError:
            return
        if self.get_explorer_style() == 'classic':
            card.pack_forget()
        else:
            exp_card = getattr(self, '_explorer_style_card', None)
            try:
                if exp_card is not None and exp_card.winfo_exists():
                    card.pack(fill='x', pady=(10, 0), after=exp_card)
                else:
                    card.pack(fill='x', pady=(10, 0))
            except tk.TclError:
                card.pack(fill='x', pady=(10, 0))

    def _build_miller_section(self, parent, side, anchor):
        cfg = self.get_miller_settings()
        inner = self._section(parent, 'أعمدة العرض (Miller Columns)', side, anchor)
        self._miller_settings_card = inner.master

        vars_map = {}
        toggles = (
            ('miller_preview_reserved', '◧ حجز لوحة المعاينة في أعمدة Miller (Reserve Preview Panel)'),
            ('miller_folder_peeking', '👁 معاينة المجلدات عند التمرير (Hover Folder Peeking)'),
            ('miller_reduced_motion', '⚡ تقليل الحركة — انتقالات فورية للأعمدة (Reduce Motion)'),
        )

        def _on_toggle(key):
            self.apply_miller_settings(**{key: bool(vars_map[key].get())})

        for key, lbl in toggles:
            var = tk.BooleanVar(value=bool(cfg.get(key, MILLER_DEFAULTS[key])))
            vars_map[key] = var
            tk.Checkbutton(
                inner,
                text=self._t(lbl),
                variable=var,
                command=lambda k=key: _on_toggle(k),
                bg=BG_PANEL,
                fg=FG_PRIMARY,
                selectcolor=BG_VOID,
                activebackground=BG_PANEL,
                activeforeground=ACCENT_MATRIX,
                font=(TERM_FONT, 9),
                anchor=anchor,
                cursor='hand2',
            ).pack(fill='x', pady=1)

        width_row = tk.Frame(inner, bg=BG_PANEL)
        width_row.pack(fill='x', pady=(6, 0))
        tk.Label(
            width_row,
            text=self._t('العرض الافتراضي للعمود (px):'),
            bg=BG_PANEL, fg=FG_MUTED, font=(TERM_FONT, 9), anchor=anchor,
        ).pack(side=side, padx=(0, 8) if side == 'left' else (8, 0))

        width_var = tk.StringVar(value=str(cfg.get('miller_column_width', MILLER_DEFAULTS['miller_column_width'])))
        vars_map['miller_column_width'] = width_var
        width_guard = {'busy': False}

        def _commit_width(_e=None):
            if width_guard['busy']:
                return
            width_guard['busy'] = True
            try:
                val = _normalize_miller_value('miller_column_width', width_var.get())
                if width_var.get() != str(val):
                    width_var.set(str(val))
                self.apply_miller_settings(miller_column_width=val)
            finally:
                width_guard['busy'] = False

        def _on_width_change(*_args):
            if width_guard['busy']:
                return
            raw_txt = (width_var.get() or '').strip()
            if raw_txt.isdigit():
                iv = int(raw_txt)
                if 300 <= iv <= 900:
                    width_guard['busy'] = True
                    try:
                        self.apply_miller_settings(miller_column_width=iv)
                    finally:
                        width_guard['busy'] = False

        width_var.trace_add('write', _on_width_change)

        spin = tk.Spinbox(
            width_row,
            from_=300,
            to=900,
            increment=10,
            textvariable=width_var,
            command=_commit_width,
            width=6,
            bg=BG_VOID,
            fg=ACCENT_MATRIX,
            buttonbackground=BG_HEADER,
            insertbackground=ACCENT_MATRIX,
            relief='solid',
            borderwidth=1,
            font=(MONO_FONT, 9, 'bold'),
        )
        spin.pack(side=side)
        spin.bind('<Return>', _commit_width)
        spin.bind('<FocusOut>', _commit_width)
        spin.bind('<KeyRelease>', _on_width_change)
        self._miller_width_spin = spin
        self._miller_setting_vars = vars_map
        self._sync_miller_section_visibility()

    def _open_google_setup_url(self, url, feedback=None):
        """يفتح صفحة إعداد Google المطلوبة في المتصفح الافتراضي."""
        try:
            webbrowser.open(url)
            if feedback:
                self._set_profile_quest_status(feedback, ACCENT_CYAN)
        except Exception as err:
            self._set_profile_quest_status(f'تعذر فتح المتصفح: {err}', ACCENT_DANGER)

    def _set_profile_quest_status(self, text, color=None):
        lbl = getattr(self, '_profile_quest_status_lbl', None)
        if lbl is None:
            return
        try:
            if lbl.winfo_exists():
                lbl.configure(text=self._t(text), fg=color or FG_MUTED)
        except tk.TclError:
            pass

    def _sync_quest_mode_panels(self, active_mode=None):
        """يُظهر لوحة وضع المزامنة النشط فقط ويخفي باقي اللوحات فورًا."""
        mode = active_mode or self.get_quest_sync_mode()
        panels = getattr(self, '_quest_sync_panels', None) or {}
        for key, panel in panels.items():
            try:
                if panel is None or not panel.winfo_exists():
                    continue
                if key == mode:
                    if panel.winfo_manager() != 'pack':
                        panel.pack(fill='x', pady=(6, 2))
                else:
                    if panel.winfo_manager():
                        panel.pack_forget()
            except tk.TclError:
                pass

        # تحديث مظهر أزرار/بطاقات اختيار الوضع الثلاثة
        mode_cards = getattr(self, '_quest_sync_mode_cards', None) or {}
        for key, refs in mode_cards.items():
            active = (key == mode)
            card = refs.get('card')
            title_lbl = refs.get('title')
            desc_lbl = refs.get('desc')
            raw_title = refs.get('raw_title', '')
            try:
                if card is not None and card.winfo_exists():
                    card.configure(
                        bg=BG_SELECTED if active else BG_HEADER,
                        highlightbackground=ACCENT_MATRIX if active else BORDER_DIM,
                        highlightthickness=2 if active else 1,
                    )
                if title_lbl is not None and title_lbl.winfo_exists():
                    title_lbl.configure(
                        text=self._t(('● ' if active else '○ ') + raw_title),
                        bg=BG_SELECTED if active else BG_HEADER,
                        fg=ACCENT_MATRIX if active else FG_PRIMARY,
                    )
                if desc_lbl is not None and desc_lbl.winfo_exists():
                    desc_lbl.configure(
                        bg=BG_SELECTED if active else BG_HEADER,
                        fg=FG_PRIMARY if active else FG_MUTED,
                    )
            except tk.TclError:
                pass

        if mode == 'google_oauth':
            self._refresh_google_sync_status_ui()

    def _refresh_google_sync_status_ui(self):
        """يحدث شارة حالة الربط بحساب Google وزر فصل الحساب وفق الحالة الحالية."""
        import google_sync
        try:
            st = google_sync.get_connection_status()
        except Exception as err:
            st = {'connected': False, 'has_client': False, 'email': '', 'error': str(err)}

        connected = bool(st.get('connected'))
        email = str(st.get('email') or '').strip()

        badge = getattr(self, '_google_sync_status_badge', None)
        if badge is not None:
            try:
                if badge.winfo_exists():
                    if connected:
                        txt = f'🟢 متصل بحساب Google ({email})' if email else '🟢 متصل بحساب Google'
                        badge.configure(text=self._t(txt), fg=ACCENT_MATRIX, highlightbackground=ACCENT_MATRIX)
                    else:
                        badge.configure(text=self._t('⚪ غير متصل بعد'), fg=ACCENT_AMBER, highlightbackground=BORDER_DIM)
            except tk.TclError:
                pass

        disc_btn = getattr(self, '_google_disconnect_btn', None)
        if disc_btn is not None:
            try:
                if disc_btn.winfo_exists():
                    disc_side = getattr(self, '_google_action_side', 'right')
                    if connected:
                        if disc_btn.winfo_manager() != 'pack':
                            disc_btn.pack(side='left' if disc_side == 'right' else 'right', padx=3)
                    else:
                        if disc_btn.winfo_manager():
                            disc_btn.pack_forget()
            except tk.TclError:
                pass
        return st

    def _import_google_credentials_file(self):
        import google_sync
        win = getattr(self, '_settings_dialog', None) or self
        try:
            path = filedialog.askopenfilename(
                parent=win,
                title=tr('اختر ملف credentials.json من Google Cloud'),
                filetypes=[('JSON Files', '*.json'), ('All Files', '*.*')],
            )
        except Exception:
            path = ''
        if not path:
            return False
        try:
            cid, csec = google_sync.import_oauth_client_file(path)
        except Exception as err:
            self._set_profile_quest_status(f'تعذر استيراد الملف: {err}', ACCENT_DANGER)
            return False
        cid_var = getattr(self, '_google_client_id_var', None)
        csec_var = getattr(self, '_google_client_secret_var', None)
        if cid_var is not None:
            cid_var.set(cid)
        if csec_var is not None:
            csec_var.set(csec)
        self._refresh_google_sync_status_ui()
        self._set_profile_quest_status('✓ تم استيراد وحفظ مفاتيح OAuth بنجاح — يمكنك الآن تسجيل الدخول.', ACCENT_MATRIX)
        return True

    def _save_google_credentials_fields(self):
        import google_sync
        cid = (getattr(self, '_google_client_id_var', None).get() if getattr(self, '_google_client_id_var', None) else '').strip()
        csec = (getattr(self, '_google_client_secret_var', None).get() if getattr(self, '_google_client_secret_var', None) else '').strip()
        if not cid:
            self._set_profile_quest_status('يرجى إدخال Client ID أو استيراد ملف credentials.json أولًا.', ACCENT_DANGER)
            return False
        try:
            google_sync.save_oauth_client(cid, csec)
        except Exception as err:
            self._set_profile_quest_status(f'تعذر حفظ المفاتيح: {err}', ACCENT_DANGER)
            return False
        self._refresh_google_sync_status_ui()
        self._set_profile_quest_status('✓ تم حفظ Client ID و Client Secret بنجاح.', ACCENT_MATRIX)
        return True

    def _start_google_oauth_login_ui(self):
        import google_sync
        # حفظ الحقول تلقائيًا إن أدخل المستخدم Client ID ولم يضغط حفظ بعد
        cid_var = getattr(self, '_google_client_id_var', None)
        csec_var = getattr(self, '_google_client_secret_var', None)
        if cid_var is not None and cid_var.get().strip():
            try:
                google_sync.save_oauth_client(cid_var.get().strip(), csec_var.get().strip() if csec_var else '')
            except Exception:
                pass

        self._set_profile_quest_status('جارٍ انتظار تسجيل الدخول في المتصفح...', ACCENT_AMBER)

        def _on_done(ok, msg):
            def _finish():
                self._refresh_google_sync_status_ui()
                if ok:
                    self._set_profile_quest_status(f'✓ تم الربط بنجاح: {msg}', ACCENT_MATRIX)
                    if hasattr(self, 'refresh_quest_hud'):
                        try:
                            self.refresh_quest_hud(fetch_calendar=True)
                        except TypeError:
                            self.refresh_quest_hud()
                        except Exception:
                            pass
                else:
                    self._set_profile_quest_status(f'تعذر إكمال الربط: {msg}', ACCENT_DANGER)
            try:
                self.after(0, _finish)
            except Exception:
                _finish()

        try:
            google_sync.start_oauth_login(on_complete=_on_done)
        except Exception as err:
            self._set_profile_quest_status(f'تعذر بدء تسجيل الدخول: {err}', ACCENT_DANGER)

    def _disconnect_google_account_ui(self):
        import google_sync
        try:
            google_sync.disconnect_google()
        except Exception as err:
            self._set_profile_quest_status(f'تعذر فصل الحساب: {err}', ACCENT_DANGER)
            return False
        self._refresh_google_sync_status_ui()
        if hasattr(self, 'refresh_quest_hud'):
            try:
                self.refresh_quest_hud(fetch_calendar=True)
            except TypeError:
                try:
                    self.refresh_quest_hud()
                except Exception:
                    pass
            except Exception:
                pass
        self._set_profile_quest_status('✓ تم فصل حساب Google بنجاح.', ACCENT_CYAN)
        return True

    def _build_profile_quest_section(self, parent, side, anchor):
        import google_sync

        inner = self._section(parent, 'الملف الشخصي ومهام اليوم (Profile & Quest HUD)', side, anchor)

        # الصف الأول: اسم المستخدم
        name_row = tk.Frame(inner, bg=BG_PANEL)
        name_row.pack(fill='x', pady=(0, 8))
        tk.Label(
            name_row,
            text=self._t('👤 اسمك المعروض:'),
            bg=BG_PANEL, fg=FG_MUTED, font=(TERM_FONT, 9), anchor=anchor,
        ).pack(side=side, padx=(0, 8) if side == 'left' else (8, 0))

        name_var = tk.StringVar(value=self.get_user_display_name())
        self._user_name_var = name_var

        def _save_name(_e=None):
            self.set_user_display_name(name_var.get(), apply=True)
            self._set_profile_quest_status('✓ تم تحديث الاسم في شريط الحالة', ACCENT_MATRIX)

        name_entry = tk.Entry(
            name_row,
            textvariable=name_var,
            bg=BG_VOID, fg=FG_PRIMARY, insertbackground=ACCENT_MATRIX,
            relief='solid', borderwidth=1, font=(TERM_FONT, 9),
            justify='right' if is_rtl() else 'left',
        )
        name_entry.pack(side=side, fill='x', expand=True, padx=4, ipady=2)
        name_entry.bind('<Return>', _save_name)
        name_entry.bind('<FocusOut>', _save_name)
        self._user_name_entry = name_entry

        tk.Button(
            name_row,
            text=self._t('حفظ'),
            command=_save_name,
            bg=BG_HEADER, fg=ACCENT_MATRIX,
            activebackground=BG_SELECTED, activeforeground=ACCENT_MATRIX,
            relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'),
            padx=10, pady=2, cursor='hand2',
        ).pack(side='left' if side == 'right' else 'right', padx=2)

        # الصف الثاني: محدد وضع المزامنة الذكي (3 أوضاع)
        tk.Label(
            inner,
            text=self._t('⚔ مصدر مهام اليوم ومزامنة Google (Quest Sync Mode):'),
            bg=BG_PANEL, fg=FG_PRIMARY, font=(TERM_FONT, 9, 'bold'), anchor=anchor,
        ).pack(fill='x', pady=(2, 4))

        cur_mode = self.get_quest_sync_mode()
        self._quest_sync_mode_var = tk.StringVar(value=cur_mode)
        self._quest_sync_mode_cards = {}

        mode_options = (
            (
                'local',
                '🖥 محلي فقط (Local)',
                'مهام يومية محلية على جهازك فقط دون الحاجة للإنترنت أو حساب Google',
            ),
            (
                'google_oauth',
                '🔗 ربط Google Calendar + Tasks (تزامن حي ثنائي الاتجاه)',
                'مزامنة حية ثنائية الاتجاه لمواعيد التقويم ومهام Google Tasks تلقائيًا',
            ),
            (
                'ics',
                '📅 رابط ICS فقط (قراءة مواعيد التقويم)',
                'قراءة مواعيد اليوم من تقويم Google عبر رابط ICS الخاص (للقراءة فقط)',
            ),
        )

        modes_box = tk.Frame(inner, bg=BG_PANEL)
        modes_box.pack(fill='x', pady=(0, 4))

        for mode_key, title_txt, desc_txt in mode_options:
            active = (cur_mode == mode_key)
            card = tk.Frame(
                modes_box,
                bg=BG_SELECTED if active else BG_HEADER,
                highlightbackground=ACCENT_MATRIX if active else BORDER_DIM,
                highlightthickness=2 if active else 1,
                cursor='hand2',
            )
            card.pack(fill='x', pady=2)
            lbl_title = tk.Label(
                card,
                text=self._t(('● ' if active else '○ ') + title_txt),
                bg=BG_SELECTED if active else BG_HEADER,
                fg=ACCENT_MATRIX if active else FG_PRIMARY,
                font=(TERM_FONT, 9, 'bold'),
                anchor=anchor,
                cursor='hand2',
            )
            lbl_title.pack(fill='x', padx=10, pady=(5, 0))
            lbl_desc = tk.Label(
                card,
                text=self._t(desc_txt),
                bg=BG_SELECTED if active else BG_HEADER,
                fg=FG_PRIMARY if active else FG_MUTED,
                font=(TERM_FONT, 8),
                anchor=anchor,
                cursor='hand2',
            )
            lbl_desc.pack(fill='x', padx=10, pady=(0, 5))

            for w in (card, lbl_title, lbl_desc):
                w.bind('<Button-1>', lambda _e, m=mode_key: self.set_quest_sync_mode(m, apply=True))

            self._quest_sync_mode_cards[mode_key] = {
                'card': card,
                'title': lbl_title,
                'desc': lbl_desc,
                'raw_title': title_txt,
            }

        # حاوية اللوحات الديناميكية (تظهر لوحة الوضع النشط فقط)
        panels_host = tk.Frame(inner, bg=BG_PANEL)
        panels_host.pack(fill='x')
        self._quest_sync_panels_host = panels_host

        # --- (1) لوحة الوضع المحلي (Local) ---
        panel_local = tk.Frame(
            panels_host, bg=BG_VOID,
            highlightbackground=BORDER_DIM, highlightthickness=1,
        )
        tk.Label(
            panel_local,
            text=self._t('🖥 الوضع المحلي نشط: تُحفظ مهامك اليومية محليًا على جهازك فقط بدون أي اتصال خارجي أو إعداد Google.'),
            bg=BG_VOID, fg=FG_MUTED, font=(TERM_FONT, 8),
            anchor=anchor, justify='right' if is_rtl() else 'left', wraplength=520,
        ).pack(fill='x', padx=10, pady=8)

        # --- (2) لوحة الربط الحي (Google Calendar + Tasks OAuth) ---
        panel_oauth = tk.Frame(
            panels_host, bg=BG_VOID,
            highlightbackground=ACCENT_CYAN, highlightthickness=1,
        )
        oauth_pad = tk.Frame(panel_oauth, bg=BG_VOID)
        oauth_pad.pack(fill='x', padx=10, pady=8)

        # شارة حالة الربط الحية
        status_row = tk.Frame(oauth_pad, bg=BG_VOID)
        status_row.pack(fill='x', pady=(0, 6))
        status_badge = tk.Label(
            status_row,
            text=self._t('⚪ غير متصل بعد'),
            bg=BG_PANEL, fg=ACCENT_AMBER,
            font=(TERM_FONT, 9, 'bold'),
            padx=10, pady=4,
            highlightbackground=BORDER_DIM, highlightthickness=1,
            anchor=anchor,
        )
        status_badge.pack(side=side)
        self._google_sync_status_badge = status_badge

        # أزرار الإعداد الإرشادي بنقرة واحدة (One-Click Guided Setup Buttons)
        tk.Label(
            oauth_pad,
            text=self._t('🧭 خطوات الإعداد السريع في Google Cloud (تفتح الصفحة المطلوبة مباشرة):'),
            bg=BG_VOID, fg=FG_MUTED, font=(TERM_FONT, 8, 'bold'), anchor=anchor,
        ).pack(fill='x', pady=(2, 4))

        guided_grid = tk.Frame(oauth_pad, bg=BG_VOID)
        guided_grid.pack(fill='x', pady=(0, 8))
        guided_grid.columnconfigure(0, weight=1)
        guided_grid.columnconfigure(1, weight=1)

        self._google_guided_buttons = {}
        guided_steps = (
            ('calendar_api', '1️⃣ تفعيل Calendar API', google_sync.URL_ENABLE_CALENDAR_API, 0, 1),
            ('tasks_api', '2️⃣ تفعيل Tasks API', google_sync.URL_ENABLE_TASKS_API, 0, 0),
            ('oauth_consent', '3️⃣ شاشة الموافقة (OAuth Consent)', google_sync.URL_OAUTH_CONSENT, 1, 1),
            ('oauth_credentials', '4️⃣ إنشاء مفتاح OAuth Desktop', google_sync.URL_OAUTH_CREDENTIALS, 1, 0),
        )
        for key, label_txt, target_url, r, c in guided_steps:
            btn = tk.Button(
                guided_grid,
                text=self._t(label_txt),
                command=lambda u=target_url, l=label_txt: self._open_google_setup_url(u, f'تم فتح: {l}'),
                bg=BG_HEADER, fg=ACCENT_CYAN,
                activebackground=BG_SELECTED, activeforeground=ACCENT_MATRIX,
                relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'),
                padx=8, pady=4, cursor='hand2',
            )
            btn.grid(row=r, column=c, sticky='ew', padx=3, pady=2)
            self._google_guided_buttons[key] = btn

        # صف استيراد ملف credentials.json + حقول Client ID / Client Secret
        saved_cid, saved_csec = google_sync.load_oauth_client()
        self._google_client_id_var = tk.StringVar(value=saved_cid)
        self._google_client_secret_var = tk.StringVar(value=saved_csec)

        import_row = tk.Frame(oauth_pad, bg=BG_VOID)
        import_row.pack(fill='x', pady=(0, 5))
        import_btn = tk.Button(
            import_row,
            text=self._t('📂 استيراد ملف credentials.json'),
            command=self._import_google_credentials_file,
            bg=BG_HEADER, fg=FG_PRIMARY,
            activebackground=BG_SELECTED, activeforeground=ACCENT_MATRIX,
            relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'),
            padx=10, pady=3, cursor='hand2',
        )
        import_btn.pack(side=side)
        self._google_import_creds_btn = import_btn

        tk.Label(
            import_row,
            text=self._t('أو أدخل المفاتيح يدويًا أدناه:'),
            bg=BG_VOID, fg=FG_MUTED, font=(TERM_FONT, 8), anchor=anchor,
        ).pack(side=side, padx=8)

        creds_row = tk.Frame(oauth_pad, bg=BG_VOID)
        creds_row.pack(fill='x', pady=(0, 6))

        tk.Label(
            creds_row, text='Client ID:', bg=BG_VOID, fg=FG_MUTED, font=(MONO_FONT, 8),
        ).pack(side='left', padx=(0, 3))
        cid_entry = tk.Entry(
            creds_row,
            textvariable=self._google_client_id_var,
            bg=BG_PANEL, fg=ACCENT_CYAN, insertbackground=ACCENT_MATRIX,
            relief='solid', borderwidth=1, font=(MONO_FONT, 8), width=22,
        )
        cid_entry.pack(side='left', fill='x', expand=True, padx=(0, 6), ipady=2)
        self._google_client_id_entry = cid_entry

        tk.Label(
            creds_row, text='Secret:', bg=BG_VOID, fg=FG_MUTED, font=(MONO_FONT, 8),
        ).pack(side='left', padx=(0, 3))
        csec_entry = tk.Entry(
            creds_row,
            textvariable=self._google_client_secret_var,
            bg=BG_PANEL, fg=FG_PRIMARY, insertbackground=ACCENT_MATRIX,
            relief='solid', borderwidth=1, font=(MONO_FONT, 8), width=14, show='•',
        )
        csec_entry.pack(side='left', fill='x', expand=True, padx=(0, 6), ipady=2)
        self._google_client_secret_entry = csec_entry

        save_creds_btn = tk.Button(
            creds_row,
            text=self._t('حفظ المفاتيح'),
            command=self._save_google_credentials_fields,
            bg=BG_HEADER, fg=ACCENT_MATRIX,
            activebackground=BG_SELECTED, activeforeground=ACCENT_MATRIX,
            relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'),
            padx=8, pady=2, cursor='hand2',
        )
        save_creds_btn.pack(side='left')
        self._google_save_creds_btn = save_creds_btn

        # صف أزرار الإجراءات (تسجيل الدخول، مزامنة الآن، فصل الحساب)
        action_row = tk.Frame(oauth_pad, bg=BG_VOID)
        action_row.pack(fill='x', pady=(2, 0))
        self._google_action_side = side

        login_btn = tk.Button(
            action_row,
            text=self._t('🔗 تسجيل الدخول والربط بحساب Google'),
            command=self._start_google_oauth_login_ui,
            bg=ACCENT_MATRIX, fg=BG_VOID,
            activebackground=BG_SELECTED, activeforeground=ACCENT_MATRIX,
            relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'),
            padx=10, pady=4, cursor='hand2',
        )
        login_btn.pack(side=side, padx=(0, 4) if side == 'left' else (4, 0))
        self._google_login_btn = login_btn

        def _sync_oauth_now():
            if hasattr(self, 'refresh_quest_hud'):
                try:
                    self.refresh_quest_hud(fetch_calendar=True)
                except TypeError:
                    self.refresh_quest_hud()
                except Exception:
                    pass
            self._refresh_google_sync_status_ui()
            self._set_profile_quest_status('✓ جارٍ مزامنة مواعيد التقويم ومهام Google Tasks الآن...', ACCENT_CYAN)

        sync_now_btn = tk.Button(
            action_row,
            text=self._t('🔄 مزامنة الآن'),
            command=_sync_oauth_now,
            bg=BG_SELECTED, fg=ACCENT_CYAN,
            activebackground=ACCENT_CYAN, activeforeground=BG_VOID,
            relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'),
            padx=10, pady=4, cursor='hand2',
        )
        sync_now_btn.pack(side=side, padx=4)
        self._google_sync_now_btn = sync_now_btn

        disc_btn = tk.Button(
            action_row,
            text=self._t('🔌 فصل الحساب'),
            command=self._disconnect_google_account_ui,
            bg=BG_HEADER, fg=ACCENT_DANGER,
            activebackground=ACCENT_DANGER, activeforeground=BG_VOID,
            relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'),
            padx=10, pady=4, cursor='hand2',
        )
        self._google_disconnect_btn = disc_btn

        # --- (3) لوحة رابط ICS فقط (قراءة مواعيد التقويم) ---
        panel_ics = tk.Frame(
            panels_host, bg=BG_VOID,
            highlightbackground=BORDER_DIM, highlightthickness=1,
        )
        ics_pad = tk.Frame(panel_ics, bg=BG_VOID)
        ics_pad.pack(fill='x', padx=10, pady=8)

        ics_row = tk.Frame(ics_pad, bg=BG_VOID)
        ics_row.pack(fill='x', pady=(0, 6))
        tk.Label(
            ics_row,
            text=self._t('📅 رابط ICS:'),
            bg=BG_VOID, fg=FG_MUTED, font=(TERM_FONT, 9), anchor=anchor,
        ).pack(side=side, padx=(0, 8) if side == 'left' else (8, 0))

        ics_var = tk.StringVar(value=self.get_google_calendar_ics_url())
        self._gcal_ics_var = ics_var

        def _save_and_refresh_ics(_e=None):
            self.set_google_calendar_ics_url(ics_var.get(), apply=True)
            self._set_profile_quest_status('✓ تم حفظ رابط ICS ومزامنة مواعيد اليوم', ACCENT_CYAN)

        ics_entry = tk.Entry(
            ics_row,
            textvariable=ics_var,
            bg=BG_PANEL, fg=ACCENT_CYAN, insertbackground=ACCENT_MATRIX,
            relief='solid', borderwidth=1, font=(MONO_FONT, 8),
            justify='left',
        )
        ics_entry.pack(side=side, fill='x', expand=True, padx=4, ipady=2)
        ics_entry.bind('<Return>', _save_and_refresh_ics)
        ics_entry.bind('<FocusOut>', _save_and_refresh_ics)
        self._gcal_ics_entry = ics_entry

        refresh_btn = tk.Button(
            ics_row,
            text=self._t('حفظ ومزامنة'),
            command=_save_and_refresh_ics,
            bg=BG_SELECTED, fg=ACCENT_CYAN,
            activebackground=ACCENT_CYAN, activeforeground=BG_VOID,
            relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'),
            padx=10, pady=2, cursor='hand2',
        )
        refresh_btn.pack(side='left' if side == 'right' else 'right', padx=2)
        self._quest_refresh_btn = refresh_btn

        ics_help_btn = tk.Button(
            ics_pad,
            text=self._t('📅 فتح إعدادات تقويم Google (لنسخ رابط ICS)'),
            command=lambda: self._open_google_setup_url(
                google_sync.URL_GOOGLE_CALENDAR_SETTINGS,
                'تم فتح إعدادات تقويم Google لنسخ الرابط السري بصيغة iCal (ICS).',
            ),
            bg=BG_HEADER, fg=ACCENT_CYAN,
            activebackground=BG_SELECTED, activeforeground=ACCENT_MATRIX,
            relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'),
            padx=10, pady=4, cursor='hand2',
        )
        ics_help_btn.pack(side=side)
        self._google_ics_help_btn = ics_help_btn
        self._google_guided_buttons['calendar_settings'] = ics_help_btn

        self._quest_panel_local = panel_local
        self._quest_panel_google_oauth = panel_oauth
        self._quest_panel_ics = panel_ics
        self._quest_sync_panels = {
            'local': panel_local,
            'google_oauth': panel_oauth,
            'ics': panel_ics,
        }

        status_lbl = tk.Label(
            inner,
            text='',
            bg=BG_PANEL, fg=FG_MUTED, font=(TERM_FONT, 8), anchor=anchor,
            justify='right' if is_rtl() else 'left',
        )
        status_lbl.pack(fill='x', pady=(4, 0))
        self._profile_quest_status_lbl = status_lbl

        self._sync_quest_mode_panels(cur_mode)

    def _build_relations_section(self, parent, side, anchor):
        inner = self._section(parent, 'ارتباطات الملفات', side, anchor)
        tk.Label(
            inner,
            text=self._t('يمسح جميع شجرات وروابط الملفات المحفوظة دون حذف الملفات نفسها.'),
            bg=BG_PANEL, fg=FG_MUTED, font=(TERM_FONT, 8), anchor=anchor, justify='right' if is_rtl() else 'left',
        ).pack(fill='x', pady=(0, 6))
        tk.Button(
            inner,
            text=self._t('🗑 مسح كل ارتباطات الملفات'),
            command=self._confirm_clear_all_relations,
            bg=BG_VOID, fg=ACCENT_DANGER,
            activebackground=ACCENT_DANGER, activeforeground=BG_VOID,
            relief='solid', borderwidth=1, font=(TERM_FONT, 9, 'bold'),
            padx=14, pady=6, cursor='hand2',
        ).pack(side=side)

    def _confirm_clear_all_relations(self):
        win = getattr(self, '_settings_dialog', None) or self
        confirmed = messagebox.askyesno(
            tr('تحذير: مسح كل ارتباطات الملفات'),
            tr('تحذير: سيتم مسح جميع ارتباطات الملفات وشجرات العلاقات نهائيًا في البرنامج.\n'
               '(لن يتم حذف أي ملفات فعلية من جهازك)\n\n'
               'هل أنت متأكد من المتابعة؟'),
            parent=win,
        )
        if not confirmed:
            return
        try:
            import relation_store
            relation_store.clear_all_relations()
        except Exception as err:
            messagebox.showerror(tr('خطأ'), str(err), parent=win)
            return

        # تحديث الواجهة الحالية فورًا بعد المسح
        self._last_related_sig = None
        try:
            if hasattr(self, 'preview_related_container') and self.preview_related_container.winfo_exists():
                self.render_related_strip(Path('.'), [])
        except Exception:
            pass
        try:
            if hasattr(self, '_rel_canvas') and self._rel_canvas.winfo_exists():
                self._rel_load_tree(None)
            elif hasattr(self, 'explorer_page') and self.explorer_page.winfo_exists() and self.explorer_page.winfo_ismapped():
                self.populate()
        except Exception:
            pass
        messagebox.showinfo(tr('تم المسح'), tr('تم مسح جميع ارتباطات الملفات وشجرات العلاقات بنجاح.'), parent=win)

    # ------------------------------------------------------------------
    # زر الإعدادات في شريط العنوان
    # ------------------------------------------------------------------
    def _settings_button(self, parent):
        btn = tk.Button(parent, text='[⚙]', command=self.open_settings,
                        bg=BG_HEADER, fg=ACCENT_MATRIX, activebackground=ACCENT_MATRIX,
                        activeforeground=BG_VOID, relief='solid', borderwidth=1,
                        font=(MONO_FONT, 10, 'bold'), padx=8, pady=1, cursor='hand2')
        btn.pack(side='left', padx=(8, 2), pady=4)
        self._settings_btn = btn
        return btn
