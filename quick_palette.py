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

QUICK_PALETTE_DEFAULTS = {
    'win_space_enabled': True,
    'open_project_in_new_tab': False,
    'show_projects': True,
    'show_tabs': True,
    'show_navigation': True,
    'show_google': True,
    'show_current_project': True,
    'show_view': True,
    'show_system': True,
}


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
                lambda: self.show_google_hub('calendar') if hasattr(self, 'show_google_hub') else self.show_task_calendar(None),
            ))
            items.append((
                'Google',
                '📝  ملاحظات Google (Google Keep)',
                'google keep notes ملاحظات نوتس',
                lambda: self.show_google_hub('keep') if hasattr(self, 'show_google_hub') else self.show_tasks(None),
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
                    self.show_folder_mode,
                ))
            if hasattr(self, 'select_project_scope'):
                items.append((
                    'المشروع الحالي',
                    '📋  ملفات المشروع بالكامل',
                    'project files scope كل ملفات المشروع',
                    self.select_project_scope,
                ))
            items.append((
                'المشروع الحالي',
                '★  المفضلة (Favorites)',
                'favorites مفضلة',
                lambda: self.show_collection('favorites'),
            ))
            items.append((
                'المشروع الحالي',
                '◷  آخر ما فتحته (Recently opened)',
                'recent opened مفتوحة مؤخرا',
                lambda: self.show_collection('opened'),
            ))
            items.append((
                'المشروع الحالي',
                '＋  أضيف حديثًا (Recently added)',
                'recent added مضافة حديثا',
                lambda: self.show_collection('added'),
            ))
            items.append((
                'المشروع الحالي',
                '↻  سجل التغييرات (Change log)',
                'changes log سجل التغييرات',
                lambda: self.show_collection('changes'),
            ))
            items.append((
                'المشروع الحالي',
                '🗑  سلة المهملات (Recycle bin)',
                'recycle bin سلة مهملات',
                lambda: self.show_collection('recycle_bin'),
            ))
            if hasattr(self, 'rescan'):
                items.append((
                    'المشروع الحالي',
                    '🔄  تحديث فهرسة المشروع (F5)',
                    'rescan refresh فهرسة تحديث f5',
                    self.rescan,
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
                    self.toggle_preview_panel,
                ))
            if hasattr(self, 'toggle_workspace_rail'):
                items.append((
                    'العرض',
                    '☰  إظهار / إخفاء قائمة المساحة اليمنى (Ctrl+B)',
                    'sidebar workspace rail toggle قائمة مساحة توسيع ctrl+b',
                    self.toggle_workspace_rail,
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

    def open_quick_palette(self, _event=None):
        """يفتح نافذة الوصول السريع العائمة بأسلوب Omarchy (Walker/Fuzzel Launcher)."""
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

        all_items = self.build_quick_palette_items()
        win = tk.Toplevel(self)
        win._rasd_natural_layout = True
        self._quick_palette_win = win
        win.overrideredirect(True)
        win.configure(bg=ACCENT_MATRIX)
        win.transient(self)

        w, h = 650, 470
        try:
            px = self.winfo_rootx() + max(20, (self.winfo_width() - w) // 2)
            py = self.winfo_rooty() + max(44, min(120, (self.winfo_height() - h) // 5))
        except tk.TclError:
            px, py = 200, 120
        win.geometry(f'{w}x{h}+{px}+{py}')

        shell = tk.Frame(win, bg=BG_VOID, padx=14, pady=12)
        shell.pack(fill='both', expand=True, padx=2, pady=2)

        # الترويسة بأسلوب Omarchy
        hdr = tk.Frame(shell, bg=BG_VOID)
        hdr.pack(fill='x', pady=(0, 8))
        tk.Label(
            hdr, text='[ ⌘ OMARCHY // RASD_LAUNCHER ]',
            bg=BG_VOID, fg=ACCENT_MATRIX, font=(MONO_FONT, 9, 'bold'),
        ).pack(side='left')

        count_lbl = tk.Label(
            hdr, text='', bg=BG_HEADER, fg=ACCENT_CYAN, font=(MONO_FONT, 8, 'bold'), padx=8, pady=2,
        )
        count_lbl.pack(side='right')

        if hasattr(self, 'open_settings'):
            cust_btn = tk.Button(
                hdr,
                text=RLM + '⚙ تخصيص',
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
            font=(TERM_FONT, 12, 'bold'),
            justify='right' if is_rtl() else 'left',
        )
        entry.pack(side='left', fill='x', expand=True, ipady=8, padx=(2, 6))

        tk.Button(
            search_box, text='×', command=lambda: qvar.set(''),
            bg=BG_PANEL, fg=FG_MUTED, activebackground=BG_HOVER, activeforeground=ACCENT_DANGER,
            relief='flat', borderwidth=0, font=(MONO_FONT, 11, 'bold'), padx=8, cursor='hand2',
        ).pack(side='right')

        # قائمة الصفوف الغنية القابلة للتمرير
        list_wrap = tk.Frame(shell, bg=mix(BG_VOID, BG_PANEL, 0.35), highlightbackground=BORDER_DIM, highlightthickness=1)
        list_wrap.pack(fill='both', expand=True)

        cv = tk.Canvas(list_wrap, bg=mix(BG_VOID, BG_PANEL, 0.35), highlightthickness=0, borderwidth=0)
        cv._no_global_scroll = True
        sb = ttk.Scrollbar(list_wrap, orient='vertical', command=cv.yview)
        cv.configure(yscrollcommand=sb.set)
        sb.pack(side='left', fill='y')
        cv.pack(side='right', fill='both', expand=True, padx=4, pady=4)

        rows_frame = tk.Frame(cv, bg=mix(BG_VOID, BG_PANEL, 0.35))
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
        tk.Label(
            foot,
            text=RLM + '↑↓ تنقل  ·  Enter تنفيذ  ·  Win+Space / Ctrl+K فتح  ·  Esc إغلاق',
            bg=BG_VOID, fg=FG_MUTED, font=(TERM_FONT, 8),
        ).pack(side='right')

        cat_colors = {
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
        state = {'sel': 0}

        def _close(_e=None):
            self._quick_palette_win = None
            try:
                if win.winfo_exists():
                    win.destroy()
            except tk.TclError:
                pass

        def _apply_row_highlight(new_idx, ensure_visible=True):
            if not row_widgets:
                return
            new_idx = max(0, min(len(row_widgets) - 1, int(new_idx)))
            state['sel'] = new_idx
            base_bg = mix(BG_VOID, BG_PANEL, 0.35)
            for i, info in enumerate(row_widgets):
                is_sel = (i == new_idx)
                rbg = BG_SELECTED if is_sel else base_bg
                tfg = ACCENT_MATRIX if is_sel else FG_PRIMARY
                info['row'].configure(bg=rbg)
                info['bar'].configure(bg=ACCENT_MATRIX if is_sel else rbg)
                info['title'].configure(bg=rbg, fg=tfg)
                if info['sc'] is not None:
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
                _close()
                try:
                    self.after_idle(fn)
                except Exception:
                    fn()
            return 'break'

        def _refresh(*_args):
            q = (qvar.get() or '').strip().casefold()
            tokens = [t for t in q.split() if t]
            filtered.clear()
            row_widgets.clear()
            for child in list(rows_frame.winfo_children()):
                child.destroy()

            for cat, label, kw, fn in all_items:
                hay = f'{cat} {label} {kw}'.casefold()
                if all(tok in hay for tok in tokens):
                    filtered.append((cat, label, fn))

            count_lbl.configure(text=f'{len(filtered)} / {len(all_items)}')
            base_bg = mix(BG_VOID, BG_PANEL, 0.35)

            if not filtered:
                tk.Label(
                    rows_frame, text=RLM + 'لا توجد نتائج مطابقة لبحثك.',
                    bg=base_bg, fg=FG_MUTED, font=(TERM_FONT, 10), pady=28,
                ).pack(fill='x')
                _sync_cv()
                return

            for idx, (cat, label, _fn) in enumerate(filtered[:70]):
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

                info = {'row': row, 'bar': bar, 'title': title_lbl, 'sc': sc_lbl}
                row_widgets.append(info)

                for w_part in (row, bar, badge, title_lbl) + ((sc_lbl,) if sc_lbl else ()):
                    w_part.bind('<Enter>', lambda _e, i=idx: _apply_row_highlight(i, ensure_visible=False))
                    w_part.bind('<Button-1>', lambda _e, i=idx: _run_index(i))
                    w_part.bind('<MouseWheel>', _wheel)

            _sync_cv()
            _apply_row_highlight(0, ensure_visible=True)

        def _move(delta):
            if not row_widgets:
                return 'break'
            _apply_row_highlight(state['sel'] + delta, ensure_visible=True)
            return 'break'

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
        win.bind('<FocusOut>', lambda _e: self.after(90, lambda: _close() if win.winfo_exists() and not win.focus_displayof() else None))

        win.lift()
        win.focus_force()
        entry.focus_set()
        return 'break'

    def _install_win_space_hook(self):
        """يلتقط Win+Space داخل رصد ويمنع فتح قائمة ابدأ أو تبديل لغة ويندوز."""
        if os.name != 'nt' or getattr(self, '_win_space_hook_thread', None) is not None:
            return
        self._win_space_hook_tid = None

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
            VK_SPACE = 0x20
            VK_LWIN = 0x5B
            VK_RWIN = 0x5C
            VK_MASK = 0xFC  # VK_NONAME: يقمع فتح قائمة ابدأ عند ترك زر Win
            KEYEVENTF_KEYUP = 0x0002
            LLKHF_INJECTED = 0x10
            GA_ROOT = 2
            my_pid = os.getpid()
            swallowed_up = {'pending': False}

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

            def _low_level_cb(nCode, wParam, lParam):
                if nCode == 0:
                    kb = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                    if (kb.flags & LLKHF_INJECTED) == 0 and kb.vkCode == VK_SPACE:
                        if wParam in (WM_KEYDOWN, WM_SYSKEYDOWN):
                            win_down = bool((user32.GetAsyncKeyState(VK_LWIN) & 0x8000) or (user32.GetAsyncKeyState(VK_RWIN) & 0x8000))
                            if win_down and _is_rasd_foreground() and load_quick_palette_config().get('win_space_enabled', True):
                                swallowed_up['pending'] = True
                                # إرسال مفتاح غير مستخدم حتى لا يفتح زر Win قائمة ابدأ عند رفعه
                                user32.keybd_event(VK_MASK, 0, 0, 0)
                                user32.keybd_event(VK_MASK, 0, KEYEVENTF_KEYUP, 0)
                                try:
                                    self.after(0, self.open_quick_palette)
                                except Exception:
                                    pass
                                return 1
                        elif wParam in (WM_KEYUP, WM_SYSKEYUP) and swallowed_up['pending']:
                            swallowed_up['pending'] = False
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
