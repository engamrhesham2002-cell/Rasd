# Rasd - لوحة الأوامر السريعة بأسلوب Omarchy (Quick Command Palette: Ctrl+Space / Ctrl+K)
from common import *
from storage import *


class QuickPaletteMixin:
    """قائمة أوامر سريعة عائمة للتنقل الفوري بين المشاريع والأدوات والتقويم والمهام والإعدادات."""

    def build_quick_palette_items(self):
        items = []

        # 1) التنقل بين المشاريع
        items.append((
            'التنقل',
            '🏠  المشاريع الرئيسية (Home)',
            'home projects رئيسية مشاريع',
            self.show_home,
        ))
        try:
            if LOG.is_dir():
                proj_dirs = sorted(
                    [d for d in LOG.iterdir() if d.is_dir() and not d.name.startswith('.')],
                    key=lambda d: d.name.casefold(),
                )
                for pdir in proj_dirs:
                    items.append((
                        'مشروع',
                        f'📁  فتح مشروع: {pdir.name}',
                        f'project {pdir.name} مشروع فتح',
                        lambda d=pdir: self.open_project(d),
                    ))
        except OSError:
            pass

        # 2) التقويم والمهام والأدوات السريعة
        cur_proj = getattr(self, 'project', None) or None
        items.append((
            'أدوات',
            '▦  التقويم (Calendar)' + (f' — {cur_proj}' if cur_proj else ' العام'),
            'calendar تقويم مواعيد',
            lambda p=cur_proj: self.show_task_calendar(p),
        ))
        items.append((
            'أدوات',
            '☑  قائمة المهام (Tasks)' + (f' — {cur_proj}' if cur_proj else ' العامة'),
            'tasks مهام قائمة',
            lambda p=cur_proj: self.show_tasks(p),
        ))

        if cur_proj and getattr(self, 'root', None):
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
            items.append((
                'المشروع الحالي',
                '🔍  بحث شامل في المشروع (Search)',
                'search بحث grep',
                lambda: self.open_search_page() if hasattr(self, 'open_search_page') else None,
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
                    '☰  إظهار / إخفاء قائمة المساحة اليمنى (توسيع المعاينة)',
                    'sidebar workspace rail toggle قائمة مساحة توسيع',
                    self.toggle_workspace_rail,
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

        # 3) الإعدادات والنظام
        if hasattr(self, 'open_settings'):
            items.append((
                'النظام',
                '⚙  الإعدادات (Settings)',
                'settings اعدادات لغة ثيم',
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
        if hasattr(self, 'export_import_backup'):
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
            lambda: os.startfile(str(LOG)),
        ))

        return items

    def open_quick_palette(self, _event=None):
        """يفتح نافذة الوصول السريع العائمة (Command Palette) بأسلوب Omarchy."""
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
        self._quick_palette_win = win
        win.overrideredirect(True)
        win.configure(bg=ACCENT_MATRIX)
        win.transient(self)

        w, h = 580, 420
        try:
            px = self.winfo_rootx() + max(20, (self.winfo_width() - w) // 2)
            py = self.winfo_rooty() + max(48, min(140, (self.winfo_height() - h) // 4))
        except tk.TclError:
            px, py = 200, 120
        win.geometry(f'{w}x{h}+{px}+{py}')

        shell = tk.Frame(win, bg=BG_VOID, padx=10, pady=10)
        shell.pack(fill='both', expand=True, padx=1, pady=1)

        hdr = tk.Frame(shell, bg=BG_VOID)
        hdr.pack(fill='x', pady=(0, 6))
        tk.Label(
            hdr,
            text='[⌘ RASD_LAUNCHER]',
            bg=BG_VOID,
            fg=ACCENT_MATRIX,
            font=(MONO_FONT, 9, 'bold'),
        ).pack(side='left')
        tk.Label(
            hdr,
            text=RLM + 'Ctrl+Space / Ctrl+K  ·  ↑↓ للاختيار  ·  Enter للتنفيذ  ·  Esc للإغلاق',
            bg=BG_VOID,
            fg=FG_MUTED,
            font=(TERM_FONT, 8),
        ).pack(side='right')

        qvar = tk.StringVar()
        entry = tk.Entry(
            shell,
            textvariable=qvar,
            bg=BG_PANEL,
            fg=ACCENT_CYAN,
            insertbackground=ACCENT_MATRIX,
            relief='solid',
            borderwidth=1,
            highlightthickness=1,
            highlightcolor=ACCENT_MATRIX,
            font=(TERM_FONT, 11, 'bold'),
            justify='right',
        )
        entry.pack(fill='x', ipady=7, pady=(0, 8))

        list_wrap = tk.Frame(shell, bg=BG_PANEL, highlightbackground=BORDER_DIM, highlightthickness=1)
        list_wrap.pack(fill='both', expand=True)

        lb = tk.Listbox(
            list_wrap,
            bg=BG_PANEL,
            fg=FG_PRIMARY,
            selectbackground=BG_SELECTED,
            selectforeground=ACCENT_MATRIX,
            activestyle='none',
            borderwidth=0,
            highlightthickness=0,
            font=(TERM_FONT, 10),
        )
        sb = ttk.Scrollbar(list_wrap, orient='vertical', command=lb.yview)
        lb.configure(yscrollcommand=sb.set)
        sb.pack(side='left', fill='y')
        lb.pack(side='right', fill='both', expand=True, padx=4, pady=4)

        filtered = []

        def _close(_e=None):
            self._quick_palette_win = None
            try:
                if win.winfo_exists():
                    win.destroy()
            except tk.TclError:
                pass

        def _refresh(*_args):
            q = (qvar.get() or '').strip().casefold()
            tokens = [t for t in q.split() if t]
            filtered.clear()
            lb.delete(0, 'end')
            for cat, label, kw, fn in all_items:
                hay = f'{cat} {label} {kw}'.casefold()
                if all(tok in hay for tok in tokens):
                    filtered.append((cat, label, fn))
                    lb.insert('end', f'  {label}    [{cat}]')
            if filtered:
                lb.selection_clear(0, 'end')
                lb.selection_set(0)
                lb.activate(0)
                lb.see(0)

        def _run_selected(_e=None):
            sel = lb.curselection()
            idx = sel[0] if sel else (0 if filtered else -1)
            if 0 <= idx < len(filtered):
                _, _, fn = filtered[idx]
                _close()
                try:
                    self.after_idle(fn)
                except Exception:
                    fn()
            return 'break'

        def _move(delta):
            if not filtered:
                return 'break'
            sel = lb.curselection()
            cur = sel[0] if sel else 0
            nxt = max(0, min(len(filtered) - 1, cur + delta))
            lb.selection_clear(0, 'end')
            lb.selection_set(nxt)
            lb.activate(nxt)
            lb.see(nxt)
            return 'break'

        qvar.trace_add('write', _refresh)
        _refresh()

        entry.bind('<Down>', lambda _e: _move(1))
        entry.bind('<Up>', lambda _e: _move(-1))
        entry.bind('<Return>', _run_selected)
        entry.bind('<KP_Enter>', _run_selected)
        entry.bind('<Escape>', lambda _e: (_close(), 'break')[1])
        lb.bind('<Return>', _run_selected)
        lb.bind('<Double-Button-1>', _run_selected)
        lb.bind('<Escape>', lambda _e: (_close(), 'break')[1])
        win.bind('<Escape>', lambda _e: (_close(), 'break')[1])
        win.bind('<FocusOut>', lambda e: self.after(80, lambda: _close() if win.winfo_exists() and not win.focus_displayof() else None))

        win.lift()
        win.focus_force()
        entry.focus_set()
        return 'break'
