# Rasd - واجهة الطباعة السريعة (PDF / Excel / Word / الصور)
from common import *
from storage import *
import print_engine as pe

_ORIENTATION_CHOICES = (
    ('auto', 'تلقائي'),
    ('portrait', 'عمودي (Portrait)'),
    ('landscape', 'أفقي (Landscape)'),
)

_PAPER_CHOICES = (
    ('default', 'افتراضي الطابعة'),
    ('A4', 'A4'),
    ('A3', 'A3'),
    ('Letter', 'Letter'),
)

_COLOR_CHOICES = (
    ('color', 'ألوان'),
    ('grayscale', 'أبيض وأسود'),
)

_FIT_CHOICES = (
    ('fit', 'ملاءمة الصفحة'),
    ('fill', 'ملء الصفحة'),
    ('actual', 'الحجم الفعلي'),
)

_PAGES_MODE_CHOICES = (
    ('all', 'كل الصفحات'),
    ('current', 'الصفحة الحالية'),
    ('custom', 'نطاق مخصص'),
)

_EXCEL_SCOPE_CHOICES = (
    ('active', 'الشيت المحدد'),
    ('all', 'كل الشيتات'),
)

_DUPLEX_CHOICES = (
    ('simplex', 'وجه واحد فقط'),
    ('long_edge', 'وش وضهر (قلب طويل)'),
    ('short_edge', 'وش وضهر (قلب قصير)'),
)

_EXCEL_SCALE_CHOICES = (
    ('original', 'إعدادات Excel الأصلية'),
    ('fit_cols', 'ملاءمة الأعمدة في صفحة واحدة'),
    ('fit_rows', 'ملاءمة الصفوف في صفحة واحدة'),
    ('fit_page', 'ملاءمة الشيت في صفحة واحدة'),
)


def _choice_key(choices, displayed_text, fallback):
    text = str(displayed_text or '').strip()
    for key, label in choices:
        if text == label or text == tr(label):
            return key
    return fallback


class QuickPrintMixin:
    def printable_selected_paths(self, tree=None):
        """يعيد قائمة الملفات القابلة للطباعة من العناصر المحددة حاليًا."""
        tree = tree or self.current_selection_tree()
        paths = self.selected_paths(tree) if tree else []
        return [p for p in paths if pe.is_printable_file(p)]

    def open_quick_print(self, paths=None, tree=None):
        """يفتح واجهة الطباعة السريعة للملفات المحددة (PDF / Excel / Word / صور)."""
        if paths is None:
            targets = self.printable_selected_paths(tree)
            if not targets:
                current_p = getattr(self, 'preview_current_path', None)
                if current_p and pe.is_printable_file(current_p):
                    targets = [Path(current_p)]
        else:
            if isinstance(paths, (str, Path)):
                paths = [Path(paths)]
            targets = [Path(p) for p in paths if pe.is_printable_file(p)]

        if not targets:
            messagebox.showinfo(
                'الطباعة السريعة',
                'حدد ملف PDF أو Excel أو Word أو صورة أولًا للطباعة السريعة.',
                parent=self,
            )
            return

        printers, default_printer = pe.list_printers()
        saved_printer = get_app_setting('last_printer', '') or ''
        initial_printer = saved_printer if saved_printer in printers else (default_printer or (printers[0] if printers else ''))

        file_infos = [pe.inspect_file(p) for p in targets]
        multi_file = len(file_infos) > 1
        primary = file_infos[0]

        win = tk.Toplevel(self)
        win.title('الطباعة السريعة')
        win.configure(bg=BG_VOID)
        win.transient(self)
        win.grab_set()
        win.minsize(780, 560)

        shell = tk.Frame(win, bg=BG_PANEL, highlightbackground=ACCENT_MATRIX, highlightthickness=1)
        shell.pack(fill='both', expand=True, padx=12, pady=12)
        shell.grid_rowconfigure(1, weight=1)
        shell.grid_columnconfigure(0, weight=1, minsize=340)
        shell.grid_columnconfigure(1, weight=0, minsize=390)

        # --- الشريط العلوي ---
        head = tk.Frame(shell, bg=BG_HEADER, height=44)
        head.grid(row=0, column=0, columnspan=2, sticky='ew')
        head.pack_propagate(False)
        title_str = f'🖨 الطباعة السريعة · {len(file_infos)} ملفات' if multi_file else f'🖨 الطباعة السريعة · {primary["kind"]}'
        tk.Label(head, text=RLM + title_str, bg=BG_HEADER, fg=ACCENT_MATRIX,
                 font=(TERM_FONT, 11, 'bold')).pack(side='right', padx=14, pady=8)
        tk.Label(head, text='[QUICK_PRINT]', bg=BG_HEADER, fg=FG_MUTED,
                 font=(MONO_FONT, 8, 'bold')).pack(side='left', padx=12)

        # --- اللوحة اليسرى: معاينة الورقة + قائمة الملفات (في حالة التحديد المتعدد) ---
        preview_col = tk.Frame(shell, bg=BG_VOID, highlightbackground=BORDER_DIM, highlightthickness=1)
        preview_col.grid(row=1, column=0, sticky='nsew', padx=(10, 6), pady=10)
        preview_col.grid_rowconfigure(1, weight=1)
        preview_col.grid_columnconfigure(0, weight=1)

        preview_top = tk.Frame(preview_col, bg=BG_HEADER)
        preview_top.grid(row=0, column=0, sticky='ew')
        preview_file_var = tk.StringVar()
        preview_file_var._rasd_no_translate = True
        preview_file_var.set(primary['name'])
        lbl_fname = tk.Label(preview_top, textvariable=preview_file_var, bg=BG_HEADER, fg=ACCENT_CYAN,
                             font=(TERM_FONT, 9, 'bold'), anchor='e')
        lbl_fname._rasd_no_translate = True
        lbl_fname.pack(side='right', fill='x', expand=True, padx=10, pady=6)

        preview_canvas = tk.Canvas(preview_col, bg=BG_VOID, highlightthickness=0)
        preview_canvas.grid(row=1, column=0, sticky='nsew', padx=8, pady=8)

        preview_bar = tk.Frame(preview_col, bg=BG_HEADER)
        preview_bar.grid(row=2, column=0, sticky='ew')
        preview_note_var = tk.StringVar(value='')
        tk.Label(preview_bar, textvariable=preview_note_var, bg=BG_HEADER, fg=FG_MUTED,
                 font=(TERM_FONT, 8), anchor='e').pack(side='right', padx=8, pady=5)

        nav_frame = tk.Frame(preview_bar, bg=BG_HEADER)
        nav_frame._rasd_natural_order = True
        nav_frame.pack(side='left', padx=6, pady=4)
        btn_prev_pg = ttk.Button(nav_frame, text='◀', width=3)
        page_indicator = tk.Label(nav_frame, text='1 / 1', bg=BG_HEADER, fg=FG_PRIMARY, font=(MONO_FONT, 8, 'bold'))
        page_indicator._rasd_no_translate = True
        btn_next_pg = ttk.Button(nav_frame, text='▶', width=3)
        btn_prev_pg.pack(side='left', padx=2)
        page_indicator.pack(side='left', padx=4)
        btn_next_pg.pack(side='left', padx=2)

        # قائمة الملفات لو المستخدم حدد أكثر من ملف
        file_checks = []
        active_index = {'idx': 0}
        preview_page_state = {'page': max(0, int(getattr(self, 'preview_page', 0) or 0)) if not multi_file and primary['kind'] == 'PDF' else 0}
        preview_token = {'seq': 0}
        preview_photo_ref = {'photo': None}

        if multi_file:
            q_frame = tk.Frame(preview_col, bg=BG_PANEL, highlightbackground=BORDER_DIM, highlightthickness=1)
            q_frame.grid(row=3, column=0, sticky='ew', padx=6, pady=(0, 6))
            tk.Label(q_frame, text=RLM + f'الملفات المختارة للطباعة ({len(file_infos)}):', bg=BG_PANEL,
                     fg=ACCENT_MATRIX, font=(TERM_FONT, 8, 'bold'), anchor='e').pack(fill='x', padx=8, pady=(5, 2))
            q_list = tk.Frame(q_frame, bg=BG_PANEL)
            q_list.pack(fill='x', padx=6, pady=(0, 5))
            for idx, info in enumerate(file_infos):
                var = tk.BooleanVar(value=True)
                file_checks.append((info, var))
                row = tk.Frame(q_list, bg=BG_PANEL)
                row.pack(fill='x', pady=1)
                cb = tk.Checkbutton(row, variable=var, bg=BG_PANEL, activebackground=BG_PANEL,
                                    selectcolor=BG_VOID, fg=ACCENT_MATRIX, cursor='hand2')
                cb.pack(side='right')
                name_lbl = tk.Label(row, text=f"{info['name']}  [{info['kind']}]", bg=BG_PANEL,
                                    fg=FG_PRIMARY, font=(TERM_FONT, 8), anchor='e', cursor='hand2')
                name_lbl._rasd_no_translate = True
                name_lbl.pack(side='right', fill='x', expand=True, padx=4)
                name_lbl.bind('<Button-1>', lambda _e, i=idx: select_preview_file(i))
        else:
            file_checks.append((primary, tk.BooleanVar(value=True)))

        # --- اللوحة اليمنى: إعدادات الطباعة ---
        opts_col = tk.Frame(shell, bg=BG_PANEL)
        opts_col.grid(row=1, column=1, sticky='nsew', padx=(6, 12), pady=10)
        opts_col.grid_columnconfigure(0, weight=1)

        def section_label(parent, text, row_idx):
            tk.Label(parent, text=RLM + text, bg=BG_PANEL, fg=ACCENT_CYAN,
                     font=(TERM_FONT, 9, 'bold'), anchor='e').grid(row=row_idx, column=0, sticky='ew', pady=(8, 2))

        # 1. الطابعة
        section_label(opts_col, 'الطابعة:', 0)
        printer_row = tk.Frame(opts_col, bg=BG_PANEL)
        printer_row.grid(row=1, column=0, sticky='ew', pady=(0, 4))
        printer_var = tk.StringVar()
        printer_var._rasd_no_translate = True
        printer_var.set(initial_printer)
        printer_combo = ttk.Combobox(printer_row, textvariable=printer_var, values=printers,
                                     state='readonly', justify='right', style='Office.TCombobox')
        printer_combo._rasd_no_translate = True
        printer_combo.pack(side='right', fill='x', expand=True)

        def refresh_printers():
            found, dflt = pe.list_printers()
            printer_combo.configure(values=found)
            if printer_var.get() not in found:
                printer_var.set(dflt or (found[0] if found else ''))

        ttk.Button(printer_row, text='↻', width=3, command=refresh_printers).pack(side='left', padx=(0, 3))
        ttk.Button(printer_row, text=RLM + '⚙ خصائص',
                   command=lambda: pe.open_printer_properties(printer_var.get())).pack(side='left', padx=(0, 4))

        # 2. عدد النسخ + حجم الورق
        row_copies_paper = tk.Frame(opts_col, bg=BG_PANEL)
        row_copies_paper.grid(row=2, column=0, sticky='ew', pady=(6, 4))
        row_copies_paper.grid_columnconfigure(0, weight=1)
        row_copies_paper.grid_columnconfigure(1, weight=1)

        # عدد النسخ
        copies_box = tk.Frame(row_copies_paper, bg=BG_PANEL)
        copies_box.grid(row=0, column=1, sticky='ew', padx=(6, 0))
        tk.Label(copies_box, text=RLM + 'عدد النسخ:', bg=BG_PANEL, fg=ACCENT_CYAN,
                 font=(TERM_FONT, 9, 'bold'), anchor='e').pack(fill='x', pady=(0, 2))
        copies_ctrl = tk.Frame(copies_box, bg=BG_PANEL)
        copies_ctrl._rasd_natural_order = True
        copies_ctrl.pack(fill='x')
        copies_var = tk.StringVar(value='1')
        copies_var._rasd_no_translate = True

        def step_copies(delta):
            try:
                cur = int(copies_var.get().strip() or '1')
            except ValueError:
                cur = 1
            copies_var.set(str(max(1, min(99, cur + delta))))

        ttk.Button(copies_ctrl, text='−', width=3, command=lambda: step_copies(-1)).pack(side='left')
        copies_entry = ttk.Entry(copies_ctrl, textvariable=copies_var, width=6, justify='center')
        copies_entry._rasd_no_translate = True
        copies_entry.pack(side='left', fill='x', expand=True, padx=4)
        ttk.Button(copies_ctrl, text='＋', width=3, command=lambda: step_copies(1)).pack(side='left')

        # حجم الورق
        paper_box = tk.Frame(row_copies_paper, bg=BG_PANEL)
        paper_box.grid(row=0, column=0, sticky='ew', padx=(0, 6))
        tk.Label(paper_box, text=RLM + 'حجم الورق:', bg=BG_PANEL, fg=ACCENT_CYAN,
                 font=(TERM_FONT, 9, 'bold'), anchor='e').pack(fill='x', pady=(0, 2))
        paper_var = tk.StringVar(value=_PAPER_CHOICES[0][1])
        paper_combo = ttk.Combobox(paper_box, textvariable=paper_var,
                                   values=tuple(lbl for _, lbl in _PAPER_CHOICES),
                                   state='readonly', justify='right', style='Office.TCombobox')
        paper_combo.pack(fill='x')

        # 3. الاتجاه + الألوان
        row_orient_color = tk.Frame(opts_col, bg=BG_PANEL)
        row_orient_color.grid(row=3, column=0, sticky='ew', pady=(6, 4))
        row_orient_color.grid_columnconfigure(0, weight=1)
        row_orient_color.grid_columnconfigure(1, weight=1)

        orient_box = tk.Frame(row_orient_color, bg=BG_PANEL)
        orient_box.grid(row=0, column=1, sticky='ew', padx=(6, 0))
        tk.Label(orient_box, text=RLM + 'الاتجاه:', bg=BG_PANEL, fg=ACCENT_CYAN,
                 font=(TERM_FONT, 9, 'bold'), anchor='e').pack(fill='x', pady=(0, 2))
        orient_var = tk.StringVar(value=_ORIENTATION_CHOICES[0][1])
        orient_combo = ttk.Combobox(orient_box, textvariable=orient_var,
                                    values=tuple(lbl for _, lbl in _ORIENTATION_CHOICES),
                                    state='readonly', justify='right', style='Office.TCombobox')
        orient_combo.pack(fill='x')

        color_box = tk.Frame(row_orient_color, bg=BG_PANEL)
        color_box.grid(row=0, column=0, sticky='ew', padx=(0, 6))
        tk.Label(color_box, text=RLM + 'الألوان:', bg=BG_PANEL, fg=ACCENT_CYAN,
                 font=(TERM_FONT, 9, 'bold'), anchor='e').pack(fill='x', pady=(0, 2))
        color_var = tk.StringVar(value=_COLOR_CHOICES[0][1])
        color_combo = ttk.Combobox(color_box, textvariable=color_var,
                                   values=tuple(lbl for _, lbl in _COLOR_CHOICES),
                                   state='readonly', justify='right', style='Office.TCombobox')
        color_combo.pack(fill='x')

        # 4. نطاق الصفحات
        pages_section = tk.Frame(opts_col, bg=BG_PANEL)
        pages_section.grid(row=4, column=0, sticky='ew', pady=(6, 4))
        tk.Label(pages_section, text=RLM + 'نطاق الصفحات:', bg=BG_PANEL, fg=ACCENT_CYAN,
                 font=(TERM_FONT, 9, 'bold'), anchor='e').pack(fill='x', pady=(0, 2))
        pages_row = tk.Frame(pages_section, bg=BG_PANEL)
        pages_row.pack(fill='x')
        pages_mode_var = tk.StringVar(value=_PAGES_MODE_CHOICES[0][1])
        pages_mode_combo = ttk.Combobox(pages_row, textvariable=pages_mode_var,
                                        values=tuple(lbl for _, lbl in _PAGES_MODE_CHOICES),
                                        state='readonly', width=14, justify='right', style='Office.TCombobox')
        pages_mode_combo.pack(side='right')
        pages_custom_var = tk.StringVar(value='')
        pages_custom_var._rasd_no_translate = True
        pages_custom_entry = ttk.Entry(pages_row, textvariable=pages_custom_var, justify='center')
        pages_custom_entry._rasd_no_translate = True
        pages_custom_entry.pack(side='right', fill='x', expand=True, padx=(0, 6))
        pages_hint = tk.Label(pages_section, text=RLM + 'مثال: 1-3, 5', bg=BG_PANEL, fg=FG_MUTED,
                              font=(TERM_FONT, 8), anchor='e')
        pages_hint.pack(fill='x', pady=(2, 0))

        def sync_pages_state(*_args):
            mode = _choice_key(_PAGES_MODE_CHOICES, pages_mode_combo.get(), 'all')
            pages_custom_entry.configure(state='normal' if mode == 'custom' else 'disabled')

        pages_mode_combo.bind('<<ComboboxSelected>>', sync_pages_state)
        sync_pages_state()

        # 5. الوجهين (وش بس / وش وضهر) + الملاءمة
        row_duplex_fit = tk.Frame(opts_col, bg=BG_PANEL)
        row_duplex_fit.grid(row=5, column=0, sticky='ew', pady=(6, 4))
        row_duplex_fit.grid_columnconfigure(0, weight=1)
        row_duplex_fit.grid_columnconfigure(1, weight=1)

        duplex_box = tk.Frame(row_duplex_fit, bg=BG_PANEL)
        duplex_box.grid(row=0, column=1, sticky='ew', padx=(6, 0))
        tk.Label(duplex_box, text=RLM + 'الطباعة على الوجهين:', bg=BG_PANEL, fg=ACCENT_CYAN,
                 font=(TERM_FONT, 9, 'bold'), anchor='e').pack(fill='x', pady=(0, 2))
        duplex_var = tk.StringVar(value=_DUPLEX_CHOICES[0][1])
        duplex_combo = ttk.Combobox(duplex_box, textvariable=duplex_var,
                                    values=tuple(lbl for _, lbl in _DUPLEX_CHOICES),
                                    state='readonly', justify='right', style='Office.TCombobox')
        duplex_combo.pack(fill='x')

        fit_box = tk.Frame(row_duplex_fit, bg=BG_PANEL)
        fit_box.grid(row=0, column=0, sticky='ew', padx=(0, 6))
        tk.Label(fit_box, text=RLM + 'ملاءمة المحتوى:', bg=BG_PANEL, fg=ACCENT_CYAN,
                 font=(TERM_FONT, 9, 'bold'), anchor='e').pack(fill='x', pady=(0, 2))
        fit_var = tk.StringVar(value=_FIT_CHOICES[0][1])
        fit_combo = ttk.Combobox(fit_box, textvariable=fit_var,
                                 values=tuple(lbl for _, lbl in _FIT_CHOICES),
                                 state='readonly', justify='right', style='Office.TCombobox')
        fit_combo.pack(fill='x')

        # 6. خيارات Excel (تظهر فقط لو فيه ملف Excel)
        has_excel = any(info['kind'] == 'Excel' for info in file_infos)
        excel_section = tk.Frame(opts_col, bg=BG_HEADER, highlightbackground=BORDER_DIM, highlightthickness=1)
        excel_scope_var = tk.StringVar(value=_EXCEL_SCOPE_CHOICES[0][1])
        excel_sheet_var = tk.StringVar()
        excel_sheet_var._rasd_no_translate = True
        excel_scale_var = tk.StringVar(value=_EXCEL_SCALE_CHOICES[0][1])
        excel_scope_combo = None
        excel_sheet_combo = None
        excel_scale_combo = None

        if has_excel:
            excel_section.grid(row=6, column=0, sticky='ew', pady=(8, 4))
            tk.Label(excel_section, text=RLM + 'خيارات طباعة Excel:', bg=BG_HEADER, fg=ACCENT_MATRIX,
                     font=(TERM_FONT, 9, 'bold'), anchor='e').pack(fill='x', padx=10, pady=(6, 4))
            ex_row = tk.Frame(excel_section, bg=BG_HEADER)
            ex_row.pack(fill='x', padx=10, pady=(0, 4))
            excel_scope_combo = ttk.Combobox(ex_row, textvariable=excel_scope_var,
                                             values=tuple(lbl for _, lbl in _EXCEL_SCOPE_CHOICES),
                                             state='readonly', width=13, justify='right', style='Office.TCombobox')
            excel_scope_combo.pack(side='right')
            sheets = primary['sheets'] if primary['kind'] == 'Excel' else []
            preferred_sheet = getattr(self, 'excel_sheet_name', None)
            excel_sheet_var.set(preferred_sheet if preferred_sheet in sheets else (sheets[0] if sheets else ''))
            excel_sheet_combo = ttk.Combobox(ex_row, textvariable=excel_sheet_var, values=sheets,
                                             state='readonly', justify='right', style='Office.TCombobox')
            excel_sheet_combo._rasd_no_translate = True
            excel_sheet_combo.pack(side='right', fill='x', expand=True, padx=(0, 6))

            scale_row = tk.Frame(excel_section, bg=BG_HEADER)
            scale_row.pack(fill='x', padx=10, pady=(2, 8))
            tk.Label(scale_row, text=RLM + 'التحجيم:', bg=BG_HEADER, fg=ACCENT_CYAN,
                     font=(TERM_FONT, 9, 'bold')).pack(side='right', padx=(0, 6))
            excel_scale_combo = ttk.Combobox(scale_row, textvariable=excel_scale_var,
                                             values=tuple(lbl for _, lbl in _EXCEL_SCALE_CHOICES),
                                             state='readonly', justify='right', style='Office.TCombobox')
            excel_scale_combo.pack(side='right', fill='x', expand=True)

            def sync_excel_scope(_event=None, refresh=True):
                sc = _choice_key(_EXCEL_SCOPE_CHOICES, excel_scope_combo.get(), 'active')
                excel_sheet_combo.configure(state='readonly' if (sc == 'active' and sheets) else 'disabled')
                if refresh:
                    preview_page_state['page'] = 0
                    schedule_preview_refresh()

            excel_scope_combo.bind('<<ComboboxSelected>>', sync_excel_scope)
            excel_sheet_combo.bind('<<ComboboxSelected>>', lambda _e: (preview_page_state.update(page=0), schedule_preview_refresh()))
            excel_scale_combo.bind('<<ComboboxSelected>>', lambda _e: (preview_page_state.update(page=0), schedule_preview_refresh()))
            sync_excel_scope(refresh=False)

        # --- شريط الحالة والأزرار السفلي ---
        foot = tk.Frame(shell, bg=BG_HEADER, highlightbackground=BORDER_DIM, highlightthickness=1)
        foot.grid(row=2, column=0, columnspan=2, sticky='ew')
        status_var = tk.StringVar(value=RLM + ('جاهز للطباعة.' if printers else 'لا توجد طابعة متصلة على الجهاز.'))
        tk.Label(foot, textvariable=status_var, bg=BG_HEADER, fg=ACCENT_CYAN if printers else ACCENT_DANGER,
                 font=(TERM_FONT, 9, 'bold'), anchor='e').pack(side='right', fill='x', expand=True, padx=12, pady=10)

        btn_cancel = ttk.Button(foot, text=RLM + 'إلغاء', command=win.destroy)
        btn_cancel.pack(side='left', padx=(10, 4), pady=8)

        btn_print = tk.Button(
            foot, text=RLM + '🖨 طباعة الآن', bg=ACCENT_MATRIX, fg=BG_VOID,
            activebackground=BG_SELECTED, activeforeground=ACCENT_MATRIX,
            relief='solid', borderwidth=1, font=(TERM_FONT, 10, 'bold'),
            padx=20, pady=6, cursor='hand2', state='normal' if printers else 'disabled',
        )
        btn_print.pack(side='left', padx=6, pady=8)

        # --- منطق تحديث المعاينة الحية ---
        def current_info():
            return file_infos[active_index['idx']]

        def update_nav_controls():
            info = current_info()
            total = info.get('page_count') or 1
            cur = max(0, min(preview_page_state['page'], total - 1))
            preview_page_state['page'] = cur
            page_indicator.configure(text=f'{cur + 1} / {total}')
            btn_prev_pg.configure(state='normal' if cur > 0 else 'disabled')
            btn_next_pg.configure(state='normal' if cur + 1 < total else 'disabled')

        def shift_preview_page(delta):
            info = current_info()
            total = info.get('page_count') or 1
            preview_page_state['page'] = max(0, min(total - 1, preview_page_state['page'] + delta))
            update_nav_controls()
            schedule_preview_refresh()

        btn_prev_pg.configure(command=lambda: shift_preview_page(-1))
        btn_next_pg.configure(command=lambda: shift_preview_page(1))

        def select_preview_file(idx):
            active_index['idx'] = idx
            preview_page_state['page'] = 0
            info = current_info()
            preview_file_var.set(info['name'])
            if excel_sheet_combo is not None and info['kind'] == 'Excel':
                excel_sheet_combo.configure(values=info['sheets'])
                if info['sheets'] and excel_sheet_var.get() not in info['sheets']:
                    excel_sheet_var.set(info['sheets'][0])
            update_nav_controls()
            schedule_preview_refresh()

        office_cache_dir = LOG / '.preview_cache' / 'office_print'

        def render_preview_async():
            if not win.winfo_exists():
                return
            preview_token['seq'] += 1
            token = preview_token['seq']
            info = current_info()
            page_idx = preview_page_state['page']
            orient_key = _choice_key(_ORIENTATION_CHOICES, orient_combo.get(), 'auto')
            paper_key = _choice_key(_PAPER_CHOICES, paper_combo.get(), 'default')
            color_key = _choice_key(_COLOR_CHOICES, color_combo.get(), 'color')
            fit_key = _choice_key(_FIT_CHOICES, fit_combo.get(), 'fit')
            sheet_val = excel_sheet_var.get() if info['kind'] == 'Excel' else None
            ex_scope = _choice_key(_EXCEL_SCOPE_CHOICES, excel_scope_combo.get(), 'active') if excel_scope_combo else 'active'
            ex_scale = _choice_key(_EXCEL_SCALE_CHOICES, excel_scale_combo.get(), 'original') if excel_scale_combo else 'original'
            cw = max(260, preview_canvas.winfo_width() - 16)
            ch = max(280, preview_canvas.winfo_height() - 16)
            if info['kind'] in ('Excel', 'Word'):
                preview_note_var.set(RLM + 'جارٍ تجهيز معاينة الطباعة المطابقة...')

            def worker():
                try:
                    paper_img, note, total_pages = pe.render_preview_page_ex(
                        info['path'], page_index=page_idx, sheet_name=sheet_val,
                        max_size=(cw, ch), fit_mode=fit_key, orientation=orient_key,
                        color_mode=color_key, paper_size=paper_key,
                        excel_scope=ex_scope, excel_scale=ex_scale,
                        cache_dir=office_cache_dir, use_office_com=True,
                    )
                except Exception as exc:
                    paper_img, note, total_pages = None, str(exc)[:60], 1

                def apply():
                    if token != preview_token['seq'] or not win.winfo_exists():
                        return
                    if total_pages and total_pages > 0:
                        info['page_count'] = total_pages
                        update_nav_controls()
                    preview_note_var.set(note or '')
                    preview_canvas.delete('all')
                    if paper_img is not None:
                        photo = ImageTk.PhotoImage(paper_img)
                        preview_photo_ref['photo'] = photo
                        cx = max(paper_img.width // 2 + 8, preview_canvas.winfo_width() // 2)
                        cy = max(paper_img.height // 2 + 8, preview_canvas.winfo_height() // 2)
                        # ظل خفيف للورقة
                        x1 = cx - paper_img.width // 2
                        y1 = cy - paper_img.height // 2
                        preview_canvas.create_rectangle(x1 + 4, y1 + 4, x1 + paper_img.width + 4,
                                                        y1 + paper_img.height + 4, fill='#040608', outline='')
                        preview_canvas.create_image(cx, cy, image=photo, anchor='center')

                try:
                    win.after(0, apply)
                except tk.TclError:
                    pass

            threading.Thread(target=worker, daemon=True).start()

        preview_job = {'id': None}

        def schedule_preview_refresh(_event=None):
            if preview_job['id']:
                try:
                    win.after_cancel(preview_job['id'])
                except tk.TclError:
                    pass
            preview_job['id'] = win.after(60, render_preview_async)

        for combo in (paper_combo, orient_combo, color_combo, fit_combo):
            combo.bind('<<ComboboxSelected>>', schedule_preview_refresh)
        preview_canvas.bind('<Configure>', schedule_preview_refresh)

        # --- تنفيذ الطباعة في خيط خلفي ---
        printing_state = {'busy': False}

        def start_print():
            if printing_state['busy']:
                return
            printer = printer_var.get().strip()
            if not printer:
                messagebox.showwarning('الطباعة السريعة', 'اختر طابعة أولًا.', parent=win)
                return
            selected_infos = [info for info, var in file_checks if var.get()]
            if not selected_infos:
                messagebox.showwarning('الطباعة السريعة', 'اختر ملفًا واحدًا على الأقل للطباعة.', parent=win)
                return
            try:
                copies = int(copies_var.get().strip() or '1')
                if not 1 <= copies <= 99:
                    raise ValueError
            except ValueError:
                messagebox.showwarning('الطباعة السريعة', 'عدد النسخ يجب أن يكون رقمًا بين 1 و 99.', parent=win)
                return

            pages_mode = _choice_key(_PAGES_MODE_CHOICES, pages_mode_combo.get(), 'all')
            if pages_mode == 'current':
                page_range = str(preview_page_state['page'] + 1)
            elif pages_mode == 'custom':
                page_range = pages_custom_var.get().strip()
                try:
                    total_check = primary['page_count'] if not multi_file else None
                    pe.parse_page_range(page_range, total_pages=total_check)
                except ValueError as exc:
                    messagebox.showwarning('نطاق الصفحات', str(exc), parent=win)
                    return
            else:
                page_range = ''

            options = {
                'printer': printer,
                'copies': copies,
                'page_range': page_range,
                'orientation': _choice_key(_ORIENTATION_CHOICES, orient_combo.get(), 'auto'),
                'paper_size': _choice_key(_PAPER_CHOICES, paper_combo.get(), 'default'),
                'color_mode': _choice_key(_COLOR_CHOICES, color_combo.get(), 'color'),
                'fit_mode': _choice_key(_FIT_CHOICES, fit_combo.get(), 'fit'),
                'duplex': _choice_key(_DUPLEX_CHOICES, duplex_combo.get(), 'simplex'),
                'excel_scope': _choice_key(_EXCEL_SCOPE_CHOICES, excel_scope_combo.get(), 'active') if excel_scope_combo else 'active',
                'excel_sheet': excel_sheet_var.get() if has_excel else '',
                'excel_scale': _choice_key(_EXCEL_SCALE_CHOICES, excel_scale_combo.get(), 'original') if excel_scale_combo else 'original',
                'cache_dir': office_cache_dir,
            }

            set_app_setting('last_printer', printer)
            printing_state['busy'] = True
            self._active_bg_task = 'طباعة الملفات'
            btn_print.configure(state='disabled')
            btn_cancel.configure(state='disabled')
            status_var.set(RLM + 'جارٍ إرسال الملفات إلى الطابعة...')

            def worker():
                printed = []
                errors = []
                for idx, info in enumerate(selected_infos, start=1):
                    try:
                        win.after(0, lambda n=info['name'], i=idx, t=len(selected_infos):
                                  status_var.set(RLM + f'جارٍ طباعة ({i}/{t}): {n}') if win.winfo_exists() else None)
                    except tk.TclError:
                        pass
                    try:
                        pe.print_file(info['path'], options)
                        printed.append(info)
                    except Exception as exc:
                        errors.append(f"{info['name']}: {str(exc)[:140]}")

                def finish():
                    printing_state['busy'] = False
                    self._active_bg_task = None
                    for info in printed:
                        try:
                            self.log_activity('طباعة سريعة', f'طباعة {info["name"]} → {printer}', path=info['path'])
                        except Exception:
                            pass
                    if not win.winfo_exists():
                        return
                    btn_print.configure(state='normal')
                    btn_cancel.configure(state='normal')
                    if errors:
                        status_var.set(RLM + 'تعذرت طباعة بعض الملفات.')
                        messagebox.showerror(
                            'خطأ في الطباعة',
                            'حدث خطأ أثناء الطباعة:\n\n' + '\n'.join(errors[:5]),
                            parent=win,
                        )
                    else:
                        if hasattr(self, 'status'):
                            try:
                                self.status.set(RLM + f'تم إرسال {len(printed):,} ملف للطباعة على «{printer}».')
                            except Exception:
                                pass
                        win.destroy()
                        if hasattr(self, '_task_show_toast'):
                            msg = f'{printed[0]["name"]} → {printer}' if len(printed) == 1 else f'{len(printed)} ملفات → {printer}'
                            self._task_show_toast('[PRINT // تم الإرسال للطابعة]', msg)

                try:
                    self.after(0, finish)
                except tk.TclError:
                    pass

            threading.Thread(target=worker, daemon=True).start()

        btn_print.configure(command=start_print)
        win.bind('<Escape>', lambda _e: None if printing_state['busy'] else win.destroy())
        win.bind('<Control-Return>', lambda _e: (start_print(), 'break'))

        update_nav_controls()
        win.update_idletasks()
        w = max(840, win.winfo_reqwidth())
        h = max(600, min(720, win.winfo_reqheight()))
        x = self.winfo_rootx() + max(0, (self.winfo_width() - w) // 2)
        y = self.winfo_rooty() + max(0, (self.winfo_height() - h) // 2)
        win.geometry(f'{w}x{h}+{x}+{y}')
        win.after(80, render_preview_async)
