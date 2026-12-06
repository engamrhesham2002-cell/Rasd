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
        saved = save_miller_settings({key: value})
        if not isinstance(getattr(self, 'cfg', None), dict):
            self.cfg = dict(saved)
        else:
            self.cfg.update(saved)
        if apply:
            self.apply_miller_settings()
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
        max_h = max(480, self.winfo_screenheight() - 80)
        width = max(540, win.winfo_reqwidth())
        height = min(max_h, max(440, win.winfo_reqheight()))
        x = self.winfo_x() + max(0, (self.winfo_width() - width) // 2)
        y = self.winfo_y() + max(0, (self.winfo_height() - height) // 2)
        win.geometry(f'{width}x{height}+{x}+{y}')

    def close_settings(self):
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
        nb.add(tab_launcher, text=self._t(' ⌘ قائمة Win+Space '))

        self._build_language_section(tab_general, side, anchor)
        self._build_theme_section(tab_general, side, anchor)
        self._build_accent_section(tab_general, side, anchor)
        self._build_explorer_style_section(tab_general, side, anchor)
        self._build_miller_section(tab_general, side, anchor)
        self._build_relations_section(tab_general, side, anchor)
        self._build_launcher_section(tab_launcher, side, anchor)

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

    def _build_launcher_section(self, parent, side, anchor):
        from quick_palette import QUICK_PALETTE_DEFAULTS, load_quick_palette_config, save_quick_palette_config

        cfg = load_quick_palette_config()
        inner = self._section(parent, 'تخصيص قائمة الوصول السريع (Omarchy Launcher)', side, anchor)
        tk.Label(
            inner,
            text=self._t('اختر الأقسام التي تظهر عند الضغط على Win+Space أو Ctrl+K للتنقل السريع:'),
            bg=BG_PANEL, fg=FG_MUTED, font=(TERM_FONT, 8), anchor=anchor, justify='right' if is_rtl() else 'left',
        ).pack(fill='x', pady=(0, 6))

        vars_map = {}
        options = (
            ('win_space_enabled', '⌘ تفعيل اختصار Win+Space داخل رصد (يمنع فتح قائمة ويندوز)'),
            ('show_projects', '📁 إظهار كل المشاريع (مجلد Log — يحدث تلقائيًا عند إضافة مشروع)'),
            ('open_project_in_new_tab', '📑 فتح المشروع المختار من القائمة في تبويب جديد تلقائيًا'),
            ('show_tabs', '🗂 إظهار أوامر التبويبات (تبويب جديد · تكرار · استرجاع المغلق)'),
            ('show_navigation', '🏠 إظهار التنقل والعودة للشاشة الرئيسية'),
            ('show_google', '▦ إظهار Google Calendar و Google Keep'),
            ('show_current_project', '⚡ إظهار أدوات المشروع الحالي (بحث، طباعة، شجرات، مفضلة، سجلات)'),
            ('show_view', '◧ إظهار اختصارات العرض (المعاينة والقائمة الجانبية)'),
            ('show_system', '⚙ إظهار أوامر النظام (الإعدادات، الحماية، التحديثات، النسخ الاحتياطي)'),
        )

        count_var = tk.StringVar()

        def _update_count():
            if hasattr(self, 'build_quick_palette_items'):
                try:
                    n = len(self.build_quick_palette_items())
                    count_var.set(self._t(f'العناصر الظاهرة حاليًا: {n} عنصر'))
                except Exception:
                    pass

        def _on_toggle():
            new_cfg = {k: bool(v.get()) for k, v in vars_map.items()}
            save_quick_palette_config(new_cfg)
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
        row = tk.Frame(inner, bg=BG_PANEL)
        row.pack(fill='x')
        self._explorer_style_cards = {}
        options = (
            (
                'modern',
                'الشكل الجديد (Strata Miller Columns)',
                'أعمدة Miller (حتى 3 أعمدة) · معاينة تلقائية · Win+Space',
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

    def _build_miller_section(self, parent, side, anchor):
        cfg = self.get_miller_settings()
        inner = self._section(parent, 'أعمدة العرض (Miller Columns)', side, anchor)

        vars_map = {}
        toggles = (
            ('miller_preview_reserved', '◧ حجز لوحة المعاينة في أعمدة Miller (Reserve Preview Panel)'),
            ('miller_folder_peeking', '👁 معاينة المجلدات عند التمرير (Hover Folder Peeking)'),
            ('miller_reduced_motion', '⚡ تقليل الحركة — انتقالات فورية للأعمدة (Reduce Motion)'),
        )

        def _on_toggle(key):
            self.set_miller_setting(key, bool(vars_map[key].get()), apply=True)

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

        def _commit_width(_e=None):
            val = _normalize_miller_value('miller_column_width', width_var.get())
            width_var.set(str(val))
            self.set_miller_setting('miller_column_width', val, apply=True)

        spin = tk.Spinbox(
            width_row,
            from_=300,
            to=700,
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
        self._miller_setting_vars = vars_map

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
