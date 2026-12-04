# Rasd - واجهة الطباعة السريعة المتكاملة (PDF / Excel / Word / PowerPoint / الصور / النصوص)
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
    ('A4', 'A4 (210×297 mm)'),
    ('A3', 'A3 (297×420 mm)'),
    ('A5', 'A5 (148×210 mm)'),
    ('Letter', 'Letter (8.5"×11")'),
    ('Legal', 'Legal (8.5"×14")'),
)

_COLOR_CHOICES = (
    ('color', 'ألوان'),
    ('grayscale', 'أبيض وأسود'),
)

_FIT_CHOICES = (
    ('fit', 'ملاءمة الصفحة'),
    ('fill', 'ملء الصفحة'),
    ('actual', 'الحجم الفعلي (100%)'),
    ('custom_scale', 'نسبة مخصصة (%)'),
)

_PAGES_MODE_CHOICES = (
    ('all', 'كل الصفحات'),
    ('current', 'الصفحة الحالية'),
    ('custom', 'نطاق مخصص'),
)

_SUBSET_CHOICES = (
    ('all', 'كل الصفحات'),
    ('odd', 'الفردية فقط'),
    ('even', 'الزوجية فقط'),
)

_COLLATION_CHOICES = (
    ('collated', 'مرتّبة (1,2,3 · 1,2,3)'),
    ('uncollated', 'غير مرتّبة (1,1 · 2,2)'),
)

_DUPLEX_CHOICES = (
    ('simplex', 'وجه واحد فقط'),
    ('long_edge', 'وش وضهر (قلب طويل)'),
    ('short_edge', 'وش وضهر (قلب قصير)'),
)

_NUP_CHOICES = (
    ('1', '1 صفحة / ورقة'),
    ('2', '2 صفحة / ورقة'),
    ('4', '4 صفحات / ورقة'),
    ('6', '6 صفحات / ورقة'),
)

_MARGIN_CHOICES = (
    ('default', 'افتراضي الملف'),
    ('normal', 'عادية (Normal · 0.75"/0.7")'),
    ('narrow', 'ضيقة (Narrow · 0.75"/0.25")'),
    ('wide', 'واسعة (Wide · 1")'),
    ('none', 'بدون هوامش (0")'),
    ('custom', 'مخصصة (Custom)...'),
)

_EXCEL_SCOPE_CHOICES = (
    ('active', 'الشيت المحدد'),
    ('all', 'كل الشيتات'),
)

_EXCEL_SCALE_CHOICES = (
    ('original', 'إعدادات Excel الأصلية'),
    ('no_scaling', 'بدون تحجيم (100% الحجم الفعلي)'),
    ('fit_page', 'ملاءمة الشيت في صفحة واحدة'),
    ('fit_cols', 'ملاءمة الأعمدة في صفحة واحدة'),
    ('fit_rows', 'ملاءمة الصفوف في صفحة واحدة'),
    ('custom_percent', 'نسبة مخصصة (%)'),
)


def _choice_key(choices, displayed_text, fallback):
    text = str(displayed_text or '').strip()
    for key, label in choices:
        if text == label or text == tr(label):
            return key
    return fallback


def _load_saved_custom_margins():
    raw = get_app_setting('last_custom_margins', '') or ''
    if raw:
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                return pe.resolve_margins('custom', data) or dict(pe.MARGIN_PRESETS['normal'])
        except Exception:
            pass
    return dict(pe.MARGIN_PRESETS['normal'])


def _save_custom_margins(margins_dict):
    try:
        set_app_setting('last_custom_margins', json.dumps(margins_dict))
    except Exception:
        pass


class QuickPrintMixin:
    def printable_selected_paths(self, tree=None):
        """يعيد قائمة الملفات القابلة للطباعة من العناصر المحددة حاليًا."""
        tree = tree or self.current_selection_tree()
        paths = self.selected_paths(tree) if tree else []
        return [p for p in paths if pe.is_printable_file(p)]

    def open_quick_print(self, paths=None, tree=None):
        """يفتح واجهة الطباعة السريعة المتكاملة للملفات المحددة."""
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
                'حدد ملفًا قابلًا للطباعة (PDF / Excel / Word / PowerPoint / صورة / نص) أولًا.',
                parent=self,
            )
            return

        printers, default_printer = pe.list_printers()
        saved_printer = get_app_setting('last_printer', '') or ''
        initial_printer = saved_printer if saved_printer in printers else (default_printer or (printers[0] if printers else ''))

        file_infos = [pe.inspect_file(p) for p in targets]
        multi_file = len(file_infos) > 1
        primary = file_infos[0]
        custom_margins_state = _load_saved_custom_margins()
        office_cache_dir = app_cache_dir('.preview_cache') / 'office_print'

        win = tk.Toplevel(self)
        win.title('الطباعة السريعة')
        win.configure(bg=BG_VOID)
        win.transient(self)
        win.grab_set()
        win.minsize(840, 580)

        shell = tk.Frame(win, bg=BG_PANEL, highlightbackground=ACCENT_MATRIX, highlightthickness=1)
        shell.pack(fill='both', expand=True, padx=12, pady=12)
        shell.grid_rowconfigure(1, weight=1)
        shell.grid_columnconfigure(0, weight=1, minsize=340)
        shell.grid_columnconfigure(1, weight=0, minsize=430)

        # --- الشريط العلوي ---
        head = tk.Frame(shell, bg=BG_HEADER, height=44)
        head.grid(row=0, column=0, columnspan=2, sticky='ew')
        head.pack_propagate(False)
        title_str = f'🖨 الطباعة السريعة · {len(file_infos)} ملفات' if multi_file else f'🖨 الطباعة السريعة · {primary["kind"]}'
        tk.Label(head, text=RLM + title_str, bg=BG_HEADER, fg=ACCENT_MATRIX,
                 font=(TERM_FONT, 11, 'bold')).pack(side='right', padx=14, pady=8)
        tk.Label(head, text='[QUICK_PRINT // FULL_SUITE]', bg=BG_HEADER, fg=FG_MUTED,
                 font=(MONO_FONT, 8, 'bold')).pack(side='left', padx=12)

        # --- اللوحة اليسرى: معاينة الورقة الحية + قائمة الملفات ---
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

        file_checks = []
        active_index = {'idx': 0}
        preview_page_state = {
            'page': max(0, int(getattr(self, 'preview_page', 0) or 0))
            if not multi_file and primary['kind'] in ('PDF', 'Excel') else 0
        }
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

        # --- اللوحة اليمنى: قائمة إعدادات قابلة للتمرير السلس ---
        opts_host = tk.Frame(shell, bg=BG_PANEL)
        opts_host.grid(row=1, column=1, sticky='nsew', padx=(4, 10), pady=10)
        opts_host.grid_rowconfigure(0, weight=1)
        opts_host.grid_columnconfigure(0, weight=1)

        opts_canvas = tk.Canvas(opts_host, bg=BG_PANEL, highlightthickness=0, width=410)
        opts_canvas._no_global_scroll = True
        opts_scroll = ttk.Scrollbar(opts_host, orient='vertical', command=opts_canvas.yview)
        opts_canvas.configure(yscrollcommand=opts_scroll.set)
        opts_scroll.grid(row=0, column=1, sticky='ns')
        opts_canvas.grid(row=0, column=0, sticky='nsew')

        opts_col = tk.Frame(opts_canvas, bg=BG_PANEL)
        opts_win = opts_canvas.create_window((0, 0), window=opts_col, anchor='nw')
        opts_col.grid_columnconfigure(0, weight=1)

        def _sync_opts_scroll(_event=None):
            if not opts_canvas.winfo_exists():
                return
            w_avail = max(360, opts_canvas.winfo_width() - 4)
            opts_canvas.itemconfigure(opts_win, width=w_avail)
            bbox = opts_canvas.bbox('all')
            if bbox:
                opts_canvas.configure(scrollregion=(0, 0, w_avail, max(opts_canvas.winfo_height(), bbox[3] + 8)))

        opts_col.bind('<Configure>', _sync_opts_scroll)
        opts_canvas.bind('<Configure>', _sync_opts_scroll)

        def _wheel_opts(event):
            try:
                if opts_col.winfo_reqheight() > opts_canvas.winfo_height() + 4:
                    opts_canvas.yview_scroll(int(-1 * (event.delta / 120)) * 2, 'units')
            except tk.TclError:
                pass
            return 'break'

        def _bind_wheel_recursive(widget):
            if widget.winfo_class() not in ('TCombobox', 'Combobox'):
                widget.bind('<MouseWheel>', _wheel_opts, add='+')
            for ch in widget.winfo_children():
                _bind_wheel_recursive(ch)

        row_cursor = 0

        def next_row():
            nonlocal row_cursor
            r = row_cursor
            row_cursor += 1
            return r

        def section_label(text):
            tk.Label(opts_col, text=RLM + text, bg=BG_PANEL, fg=ACCENT_CYAN,
                     font=(TERM_FONT, 9, 'bold'), anchor='e').grid(row=next_row(), column=0, sticky='ew', padx=6, pady=(6, 2))

        # 1. الطابعة
        section_label('الطابعة:')
        printer_row = tk.Frame(opts_col, bg=BG_PANEL)
        printer_row.grid(row=next_row(), column=0, sticky='ew', padx=6, pady=(0, 4))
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

        # 2. عدد النسخ + ترتيب النسخ (Collated / Uncollated)
        row_copies = tk.Frame(opts_col, bg=BG_PANEL)
        row_copies.grid(row=next_row(), column=0, sticky='ew', padx=6, pady=(4, 4))
        row_copies.grid_columnconfigure(0, weight=3)
        row_copies.grid_columnconfigure(1, weight=2)

        copies_box = tk.Frame(row_copies, bg=BG_PANEL)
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
        copies_entry = ttk.Entry(copies_ctrl, textvariable=copies_var, width=5, justify='center')
        copies_entry._rasd_no_translate = True
        copies_entry.pack(side='left', fill='x', expand=True, padx=3)
        ttk.Button(copies_ctrl, text='＋', width=3, command=lambda: step_copies(1)).pack(side='left')

        coll_box = tk.Frame(row_copies, bg=BG_PANEL)
        coll_box.grid(row=0, column=0, sticky='ew', padx=(0, 6))
        tk.Label(coll_box, text=RLM + 'ترتيب النسخ:', bg=BG_PANEL, fg=ACCENT_CYAN,
                 font=(TERM_FONT, 9, 'bold'), anchor='e').pack(fill='x', pady=(0, 2))
        collation_var = tk.StringVar(value=_COLLATION_CHOICES[0][1])
        collation_combo = ttk.Combobox(coll_box, textvariable=collation_var,
                                       values=tuple(lbl for _, lbl in _COLLATION_CHOICES),
                                       state='readonly', justify='right', style='Office.TCombobox')
        collation_combo.pack(fill='x')

        # 3. نطاق الصفحات + فردية/زوجية + ترتيب عكسي
        pages_section = tk.Frame(opts_col, bg=BG_PANEL)
        pages_section.grid(row=next_row(), column=0, sticky='ew', padx=6, pady=(4, 4))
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

        subset_row = tk.Frame(pages_section, bg=BG_PANEL)
        subset_row.pack(fill='x', pady=(4, 0))
        subset_var = tk.StringVar(value=_SUBSET_CHOICES[0][1])
        subset_combo = ttk.Combobox(subset_row, textvariable=subset_var,
                                    values=tuple(lbl for _, lbl in _SUBSET_CHOICES),
                                    state='readonly', width=14, justify='right', style='Office.TCombobox')
        subset_combo.pack(side='right')
        reverse_var = tk.BooleanVar(value=False)
        tk.Checkbutton(subset_row, text=RLM + 'ترتيب عكسي', variable=reverse_var,
                       bg=BG_PANEL, activebackground=BG_PANEL, selectcolor=BG_VOID,
                       fg=FG_PRIMARY, font=(TERM_FONT, 8), cursor='hand2').pack(side='right', padx=(0, 8))
        tk.Label(subset_row, text=RLM + 'مثال: 1-3, 5', bg=BG_PANEL, fg=FG_MUTED,
                 font=(TERM_FONT, 8)).pack(side='left')

        def sync_pages_state(*_args):
            mode = _choice_key(_PAGES_MODE_CHOICES, pages_mode_combo.get(), 'all')
            pages_custom_entry.configure(state='normal' if mode == 'custom' else 'disabled')

        pages_mode_combo.bind('<<ComboboxSelected>>', sync_pages_state)
        sync_pages_state()

        # 4. الطباعة على الوجهين + صفحات في الورقة (N-up)
        row_duplex_nup = tk.Frame(opts_col, bg=BG_PANEL)
        row_duplex_nup.grid(row=next_row(), column=0, sticky='ew', padx=6, pady=(4, 4))
        row_duplex_nup.grid_columnconfigure(0, weight=1)
        row_duplex_nup.grid_columnconfigure(1, weight=1)

        duplex_box = tk.Frame(row_duplex_nup, bg=BG_PANEL)
        duplex_box.grid(row=0, column=1, sticky='ew', padx=(6, 0))
        tk.Label(duplex_box, text=RLM + 'الطباعة على الوجهين:', bg=BG_PANEL, fg=ACCENT_CYAN,
                 font=(TERM_FONT, 9, 'bold'), anchor='e').pack(fill='x', pady=(0, 2))
        duplex_var = tk.StringVar(value=_DUPLEX_CHOICES[0][1])
        duplex_combo = ttk.Combobox(duplex_box, textvariable=duplex_var,
                                    values=tuple(lbl for _, lbl in _DUPLEX_CHOICES),
                                    state='readonly', justify='right', style='Office.TCombobox')
        duplex_combo.pack(fill='x')

        nup_box = tk.Frame(row_duplex_nup, bg=BG_PANEL)
        nup_box.grid(row=0, column=0, sticky='ew', padx=(0, 6))
        tk.Label(nup_box, text=RLM + 'صفحات في الورقة:', bg=BG_PANEL, fg=ACCENT_CYAN,
                 font=(TERM_FONT, 9, 'bold'), anchor='e').pack(fill='x', pady=(0, 2))
        nup_var = tk.StringVar(value=_NUP_CHOICES[0][1])
        nup_combo = ttk.Combobox(nup_box, textvariable=nup_var,
                                 values=tuple(lbl for _, lbl in _NUP_CHOICES),
                                 state='readonly', justify='right', style='Office.TCombobox')
        nup_combo.pack(fill='x')

        # 5. حجم الورق + الاتجاه
        row_paper_orient = tk.Frame(opts_col, bg=BG_PANEL)
        row_paper_orient.grid(row=next_row(), column=0, sticky='ew', padx=6, pady=(4, 4))
        row_paper_orient.grid_columnconfigure(0, weight=1)
        row_paper_orient.grid_columnconfigure(1, weight=1)

        orient_box = tk.Frame(row_paper_orient, bg=BG_PANEL)
        orient_box.grid(row=0, column=1, sticky='ew', padx=(6, 0))
        tk.Label(orient_box, text=RLM + 'الاتجاه:', bg=BG_PANEL, fg=ACCENT_CYAN,
                 font=(TERM_FONT, 9, 'bold'), anchor='e').pack(fill='x', pady=(0, 2))
        orient_var = tk.StringVar(value=_ORIENTATION_CHOICES[0][1])
        orient_combo = ttk.Combobox(orient_box, textvariable=orient_var,
                                    values=tuple(lbl for _, lbl in _ORIENTATION_CHOICES),
                                    state='readonly', justify='right', style='Office.TCombobox')
        orient_combo.pack(fill='x')

        paper_box = tk.Frame(row_paper_orient, bg=BG_PANEL)
        paper_box.grid(row=0, column=0, sticky='ew', padx=(0, 6))
        tk.Label(paper_box, text=RLM + 'حجم الورق:', bg=BG_PANEL, fg=ACCENT_CYAN,
                 font=(TERM_FONT, 9, 'bold'), anchor='e').pack(fill='x', pady=(0, 2))
        paper_var = tk.StringVar(value=_PAPER_CHOICES[0][1])
        paper_combo = ttk.Combobox(paper_box, textvariable=paper_var,
                                   values=tuple(lbl for _, lbl in _PAPER_CHOICES),
                                   state='readonly', justify='right', style='Office.TCombobox')
        paper_combo.pack(fill='x')

        # 6. الألوان + الملاءمة (للصور و PDF والنصوص)
        row_color_fit = tk.Frame(opts_col, bg=BG_PANEL)
        row_color_fit.grid(row=next_row(), column=0, sticky='ew', padx=6, pady=(4, 4))
        row_color_fit.grid_columnconfigure(0, weight=1)
        row_color_fit.grid_columnconfigure(1, weight=1)

        color_box = tk.Frame(row_color_fit, bg=BG_PANEL)
        color_box.grid(row=0, column=1, sticky='ew', padx=(6, 0))
        tk.Label(color_box, text=RLM + 'الألوان:', bg=BG_PANEL, fg=ACCENT_CYAN,
                 font=(TERM_FONT, 9, 'bold'), anchor='e').pack(fill='x', pady=(0, 2))
        color_var = tk.StringVar(value=_COLOR_CHOICES[0][1])
        color_combo = ttk.Combobox(color_box, textvariable=color_var,
                                   values=tuple(lbl for _, lbl in _COLOR_CHOICES),
                                   state='readonly', justify='right', style='Office.TCombobox')
        color_combo.pack(fill='x')

        fit_box = tk.Frame(row_color_fit, bg=BG_PANEL)
        fit_box.grid(row=0, column=0, sticky='ew', padx=(0, 6))
        tk.Label(fit_box, text=RLM + 'ملاءمة المحتوى:', bg=BG_PANEL, fg=ACCENT_CYAN,
                 font=(TERM_FONT, 9, 'bold'), anchor='e').pack(fill='x', pady=(0, 2))
        fit_row = tk.Frame(fit_box, bg=BG_PANEL)
        fit_row.pack(fill='x')
        fit_var = tk.StringVar(value=_FIT_CHOICES[0][1])
        fit_combo = ttk.Combobox(fit_row, textvariable=fit_var,
                                 values=tuple(lbl for _, lbl in _FIT_CHOICES),
                                 state='readonly', justify='right', style='Office.TCombobox')
        fit_combo.pack(side='right', fill='x', expand=True)
        fit_scale_var = tk.StringVar(value='100')
        fit_scale_var._rasd_no_translate = True
        fit_scale_entry = ttk.Entry(fit_row, textvariable=fit_scale_var, width=4, justify='center')
        fit_scale_entry._rasd_no_translate = True

        def sync_fit_scale(_event=None, refresh=True):
            fk = _choice_key(_FIT_CHOICES, fit_combo.get(), 'fit')
            if fk == 'custom_scale':
                fit_scale_entry.pack(side='left', padx=(0, 3))
            else:
                fit_scale_entry.pack_forget()
            if refresh:
                schedule_preview_refresh()

        fit_combo.bind('<<ComboboxSelected>>', sync_fit_scale)
        fit_scale_entry.bind('<Return>', lambda _e: schedule_preview_refresh())
        fit_scale_entry.bind('<FocusOut>', lambda _e: schedule_preview_refresh())

        # 7. الهوامش وإعداد الصفحة (Margins + Center on Page)
        margins_card = tk.Frame(opts_col, bg=BG_HEADER, highlightbackground=BORDER_DIM, highlightthickness=1)
        margins_card.grid(row=next_row(), column=0, sticky='ew', padx=6, pady=(6, 4))
        tk.Label(margins_card, text=RLM + 'الهوامش وموضع الصفحة:', bg=BG_HEADER, fg=ACCENT_CYAN,
                 font=(TERM_FONT, 9, 'bold'), anchor='e').pack(fill='x', padx=8, pady=(6, 3))

        m_row = tk.Frame(margins_card, bg=BG_HEADER)
        m_row.pack(fill='x', padx=8, pady=(0, 4))
        margin_var = tk.StringVar(value=_MARGIN_CHOICES[0][1])
        margin_combo = ttk.Combobox(m_row, textvariable=margin_var,
                                    values=tuple(lbl for _, lbl in _MARGIN_CHOICES),
                                    state='readonly', justify='right', style='Office.TCombobox')
        margin_combo.pack(side='right', fill='x', expand=True)

        center_h_var = tk.BooleanVar(value=(primary['kind'] != 'Excel'))
        center_v_var = tk.BooleanVar(value=(primary['kind'] != 'Excel'))
        center_touched = {'h': False, 'v': False}

        def open_custom_margins_dialog():
            sub = tk.Toplevel(win)
            sub.title('إعداد الصفحة — الهوامش')
            sub.configure(bg=BG_VOID)
            sub.transient(win)
            sub.grab_set()
            sub.resizable(False, False)

            card = tk.Frame(sub, bg=BG_PANEL, highlightbackground=ACCENT_MATRIX, highlightthickness=1)
            card.pack(fill='both', expand=True, padx=12, pady=12)
            tk.Label(card, text=RLM + 'الهوامش بالبوصة (Inches) وتوسيط الصفحة', bg=BG_HEADER,
                     fg=ACCENT_MATRIX, font=(TERM_FONT, 10, 'bold'), anchor='e', padx=12, pady=8).pack(fill='x')

            grid_f = tk.Frame(card, bg=BG_PANEL)
            grid_f.pack(fill='x', padx=16, pady=12)
            for col_i in range(4):
                grid_f.grid_columnconfigure(col_i, weight=1)

            m_vars = {}
            field_specs = (
                ('top', 'أعلى (Top):', 0, 1),
                ('header', 'الرأس (Header):', 0, 3),
                ('left', 'يسار (Left):', 1, 1),
                ('right', 'يمين (Right):', 1, 3),
                ('bottom', 'أسفل (Bottom):', 2, 1),
                ('footer', 'التذييل (Footer):', 2, 3),
            )
            for key, lbl_text, r_i, c_i in field_specs:
                tk.Label(grid_f, text=RLM + lbl_text, bg=BG_PANEL, fg=ACCENT_CYAN,
                         font=(TERM_FONT, 9), anchor='e').grid(row=r_i, column=c_i, sticky='e', padx=(8, 4), pady=5)
                v = tk.StringVar(value=f"{custom_margins_state.get(key, 0.75):.2f}")
                v._rasd_no_translate = True
                ent = ttk.Entry(grid_f, textvariable=v, width=8, justify='center')
                ent._rasd_no_translate = True
                ent.grid(row=r_i, column=c_i - 1, sticky='ew', padx=4, pady=5)
                m_vars[key] = v

            # أزرار تعبئة سريعة للهوامش
            quick_f = tk.Frame(card, bg=BG_PANEL)
            quick_f.pack(fill='x', padx=16, pady=(0, 8))
            for pk, plbl in (('normal', 'عادية'), ('narrow', 'ضيقة'), ('wide', 'واسعة'), ('none', 'صفر')):
                def _fill(preset_key=pk):
                    vals = pe.MARGIN_PRESETS[preset_key]
                    for k, var in m_vars.items():
                        var.set(f"{vals[k]:.2f}")
                ttk.Button(quick_f, text=RLM + plbl, command=_fill).pack(side='right', padx=3)

            # توسيط الصفحة
            c_frame = tk.Frame(card, bg=BG_HEADER, highlightbackground=BORDER_DIM, highlightthickness=1)
            c_frame.pack(fill='x', padx=16, pady=(2, 10))
            tk.Label(c_frame, text=RLM + 'توسيط في الصفحة:', bg=BG_HEADER, fg=ACCENT_CYAN,
                     font=(TERM_FONT, 9, 'bold'), anchor='e').pack(fill='x', padx=10, pady=(5, 2))
            ch_tmp = tk.BooleanVar(value=center_h_var.get())
            cv_tmp = tk.BooleanVar(value=center_v_var.get())
            tk.Checkbutton(c_frame, text=RLM + 'توسيط أفقي (Horizontally)', variable=ch_tmp,
                           bg=BG_HEADER, activebackground=BG_HEADER, selectcolor=BG_VOID,
                           fg=FG_PRIMARY, font=(TERM_FONT, 9), anchor='e', cursor='hand2').pack(fill='x', padx=10, pady=2)
            tk.Checkbutton(c_frame, text=RLM + 'توسيط رأسي (Vertically)', variable=cv_tmp,
                           bg=BG_HEADER, activebackground=BG_HEADER, selectcolor=BG_VOID,
                           fg=FG_PRIMARY, font=(TERM_FONT, 9), anchor='e', cursor='hand2').pack(fill='x', padx=10, pady=(2, 6))

            def apply_custom():
                parsed = pe.resolve_margins('custom', {k: v.get() for k, v in m_vars.items()})
                if parsed:
                    custom_margins_state.update(parsed)
                    _save_custom_margins(custom_margins_state)
                center_h_var.set(bool(ch_tmp.get()))
                center_v_var.set(bool(cv_tmp.get()))
                center_touched['h'] = True
                center_touched['v'] = True
                margin_var.set(tr(_MARGIN_CHOICES[-1][1]))
                margin_summary_var.set(
                    f"T:{custom_margins_state['top']:.2f}\" B:{custom_margins_state['bottom']:.2f}\" "
                    f"L:{custom_margins_state['left']:.2f}\" R:{custom_margins_state['right']:.2f}\""
                )
                sub.destroy()
                try:
                    win.grab_set()
                except tk.TclError:
                    pass
                preview_page_state['page'] = 0
                schedule_preview_refresh()

            def close_sub():
                sub.destroy()
                try:
                    win.grab_set()
                except tk.TclError:
                    pass

            btns = tk.Frame(card, bg=BG_PANEL)
            btns.pack(fill='x', padx=16, pady=(0, 12))
            tk.Button(btns, text=RLM + '✓ تطبيق', command=apply_custom, bg=ACCENT_MATRIX, fg=BG_VOID,
                      relief='solid', borderwidth=1, font=(TERM_FONT, 9, 'bold'), padx=14, pady=4,
                      cursor='hand2').pack(side='right', padx=3)
            ttk.Button(btns, text=RLM + 'إلغاء', command=close_sub).pack(side='left', padx=3)
            sub.protocol('WM_DELETE_WINDOW', close_sub)
            sub.bind('<Escape>', lambda _e: close_sub())
            sub.bind('<Return>', lambda _e: apply_custom())
            sub.update_idletasks()
            sx = win.winfo_rootx() + max(0, (win.winfo_width() - sub.winfo_reqwidth()) // 2)
            sy = win.winfo_rooty() + max(0, (win.winfo_height() - sub.winfo_reqheight()) // 2)
            sub.geometry(f'+{sx}+{sy}')

        ttk.Button(m_row, text=RLM + '⚙ تخصيص', command=open_custom_margins_dialog).pack(side='left', padx=(0, 4))

        margin_summary_var = tk.StringVar(value='')
        margin_summary_var._rasd_no_translate = True
        tk.Label(margins_card, textvariable=margin_summary_var, bg=BG_HEADER, fg=FG_MUTED,
                 font=(MONO_FONT, 8), anchor='e').pack(fill='x', padx=8)

        center_row = tk.Frame(margins_card, bg=BG_HEADER)
        center_row.pack(fill='x', padx=8, pady=(2, 6))

        def on_center_toggle(axis):
            center_touched[axis] = True
            schedule_preview_refresh()

        tk.Checkbutton(center_row, text=RLM + 'توسيط أفقي', variable=center_h_var,
                       command=lambda: on_center_toggle('h'), bg=BG_HEADER, activebackground=BG_HEADER,
                       selectcolor=BG_VOID, fg=FG_PRIMARY, font=(TERM_FONT, 8), cursor='hand2').pack(side='right', padx=(0, 6))
        tk.Checkbutton(center_row, text=RLM + 'توسيط رأسي', variable=center_v_var,
                       command=lambda: on_center_toggle('v'), bg=BG_HEADER, activebackground=BG_HEADER,
                       selectcolor=BG_VOID, fg=FG_PRIMARY, font=(TERM_FONT, 8), cursor='hand2').pack(side='right', padx=6)

        def on_margin_changed(_event=None):
            mk = _choice_key(_MARGIN_CHOICES, margin_combo.get(), 'default')
            if mk == 'custom':
                open_custom_margins_dialog()
                return
            if mk in pe.MARGIN_PRESETS:
                m = pe.MARGIN_PRESETS[mk]
                margin_summary_var.set(f"T:{m['top']:.2f}\" B:{m['bottom']:.2f}\" L:{m['left']:.2f}\" R:{m['right']:.2f}\"")
            else:
                margin_summary_var.set('')
            preview_page_state['page'] = 0
            schedule_preview_refresh()

        margin_combo.bind('<<ComboboxSelected>>', on_margin_changed)

        # 8. خيارات Excel (تظهر فقط لو فيه ملف Excel)
        has_excel = any(info['kind'] == 'Excel' for info in file_infos)
        excel_section = tk.Frame(opts_col, bg=BG_HEADER, highlightbackground=ACCENT_MATRIX, highlightthickness=1)
        excel_scope_var = tk.StringVar(value=_EXCEL_SCOPE_CHOICES[0][1])
        excel_sheet_var = tk.StringVar()
        excel_sheet_var._rasd_no_translate = True
        excel_scale_var = tk.StringVar(value=_EXCEL_SCALE_CHOICES[0][1])
        excel_zoom_var = tk.StringVar(value='100')
        excel_zoom_var._rasd_no_translate = True
        excel_gridlines_var = tk.BooleanVar(value=False)
        excel_ignore_pa_var = tk.BooleanVar(value=False)
        excel_scope_combo = None
        excel_sheet_combo = None
        excel_scale_combo = None

        if has_excel:
            excel_section.grid(row=next_row(), column=0, sticky='ew', padx=6, pady=(6, 6))
            tk.Label(excel_section, text=RLM + 'خيارات طباعة Excel:', bg=BG_HEADER, fg=ACCENT_MATRIX,
                     font=(TERM_FONT, 9, 'bold'), anchor='e').pack(fill='x', padx=8, pady=(6, 4))
            ex_row = tk.Frame(excel_section, bg=BG_HEADER)
            ex_row.pack(fill='x', padx=8, pady=(0, 4))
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
            scale_row.pack(fill='x', padx=8, pady=(2, 4))
            tk.Label(scale_row, text=RLM + 'التحجيم:', bg=BG_HEADER, fg=ACCENT_CYAN,
                     font=(TERM_FONT, 9, 'bold')).pack(side='right', padx=(0, 6))
            excel_scale_combo = ttk.Combobox(scale_row, textvariable=excel_scale_var,
                                             values=tuple(lbl for _, lbl in _EXCEL_SCALE_CHOICES),
                                             state='readonly', justify='right', style='Office.TCombobox')
            excel_scale_combo.pack(side='right', fill='x', expand=True)
            excel_zoom_entry = ttk.Entry(scale_row, textvariable=excel_zoom_var, width=5, justify='center')
            excel_zoom_entry._rasd_no_translate = True

            ex_checks = tk.Frame(excel_section, bg=BG_HEADER)
            ex_checks.pack(fill='x', padx=8, pady=(2, 6))
            tk.Checkbutton(ex_checks, text=RLM + 'خطوط الشبكة', variable=excel_gridlines_var,
                           command=lambda: (preview_page_state.update(page=0), schedule_preview_refresh()),
                           bg=BG_HEADER, activebackground=BG_HEADER, selectcolor=BG_VOID,
                           fg=FG_PRIMARY, font=(TERM_FONT, 8), cursor='hand2').pack(side='right', padx=(0, 6))
            tk.Checkbutton(ex_checks, text=RLM + 'تجاهل منطقة الطباعة', variable=excel_ignore_pa_var,
                           command=lambda: (preview_page_state.update(page=0), schedule_preview_refresh()),
                           bg=BG_HEADER, activebackground=BG_HEADER, selectcolor=BG_VOID,
                           fg=FG_PRIMARY, font=(TERM_FONT, 8), cursor='hand2').pack(side='right', padx=6)

            def sync_excel_scope(_event=None, refresh=True):
                sc = _choice_key(_EXCEL_SCOPE_CHOICES, excel_scope_combo.get(), 'active')
                excel_sheet_combo.configure(state='readonly' if (sc == 'active' and sheets) else 'disabled')
                if refresh:
                    preview_page_state['page'] = 0
                    schedule_preview_refresh()

            def sync_excel_scale(_event=None, refresh=True):
                sk = _choice_key(_EXCEL_SCALE_CHOICES, excel_scale_combo.get(), 'original')
                if sk == 'custom_percent':
                    excel_zoom_entry.pack(side='left', padx=(0, 4))
                else:
                    excel_zoom_entry.pack_forget()
                if refresh:
                    preview_page_state['page'] = 0
                    schedule_preview_refresh()

            excel_scope_combo.bind('<<ComboboxSelected>>', sync_excel_scope)
            excel_sheet_combo.bind('<<ComboboxSelected>>', lambda _e: (preview_page_state.update(page=0), schedule_preview_refresh()))
            excel_scale_combo.bind('<<ComboboxSelected>>', sync_excel_scale)
            excel_zoom_entry.bind('<Return>', lambda _e: (preview_page_state.update(page=0), schedule_preview_refresh()))
            excel_zoom_entry.bind('<FocusOut>', lambda _e: (preview_page_state.update(page=0), schedule_preview_refresh()))
            sync_excel_scope(refresh=False)
            sync_excel_scale(refresh=False)

        sync_fit_scale(refresh=False)

        # --- شريط الحالة والأزرار السفلي الثابت ---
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

        def _parse_int(text, fallback, lo=10, hi=400):
            try:
                val = int(str(text or '').strip().translate(pe._ARABIC_DIGITS))
                return max(lo, min(hi, val))
            except ValueError:
                return fallback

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
            scale_pct = _parse_int(fit_scale_var.get(), 100)
            margin_key = _choice_key(_MARGIN_CHOICES, margin_combo.get(), 'default')
            nup_val = int(_choice_key(_NUP_CHOICES, nup_combo.get(), '1'))
            subset_key = _choice_key(_SUBSET_CHOICES, subset_combo.get(), 'all')
            rev_val = bool(reverse_var.get())
            sheet_val = excel_sheet_var.get() if info['kind'] == 'Excel' else None
            ex_scope = _choice_key(_EXCEL_SCOPE_CHOICES, excel_scope_combo.get(), 'active') if excel_scope_combo else 'active'
            ex_scale = _choice_key(_EXCEL_SCALE_CHOICES, excel_scale_combo.get(), 'original') if excel_scale_combo else 'original'
            ex_zoom = _parse_int(excel_zoom_var.get(), 100)
            ex_grid = True if excel_gridlines_var.get() else None
            ex_ign_pa = bool(excel_ignore_pa_var.get())
            ch_arg = bool(center_h_var.get()) if (info['kind'] != 'Excel' or center_touched['h']) else None
            cv_arg = bool(center_v_var.get()) if (info['kind'] != 'Excel' or center_touched['v']) else None
            cw = max(260, preview_canvas.winfo_width() - 16)
            ch = max(280, preview_canvas.winfo_height() - 16)
            if info['kind'] in ('Excel', 'Word', 'PowerPoint'):
                preview_note_var.set(RLM + 'جارٍ تجهيز معاينة الطباعة المطابقة...')

            def worker():
                try:
                    paper_img, note, total_pages = pe.render_preview_page_ex(
                        info['path'], page_index=page_idx, sheet_name=sheet_val,
                        max_size=(cw, ch), fit_mode=fit_key, orientation=orient_key,
                        color_mode=color_key, paper_size=paper_key,
                        excel_scope=ex_scope, excel_scale=ex_scale, excel_zoom_pct=ex_zoom,
                        excel_gridlines=ex_grid, excel_ignore_print_area=ex_ign_pa,
                        margins=margin_key, custom_margins=dict(custom_margins_state),
                        center_h=ch_arg if ch_arg is not None else True,
                        center_v=cv_arg if cv_arg is not None else True,
                        scale_percent=scale_pct, pages_per_sheet=nup_val,
                        page_subset=subset_key, reverse_order=rev_val,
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
            preview_job['id'] = win.after(65, render_preview_async)

        for combo in (paper_combo, orient_combo, color_combo, nup_combo, subset_combo):
            combo.bind('<<ComboboxSelected>>', lambda _e: (preview_page_state.update(page=0), schedule_preview_refresh()))
        reverse_var.trace_add('write', lambda *_: (preview_page_state.update(page=0), schedule_preview_refresh()))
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
                copies = int(copies_var.get().strip().translate(pe._ARABIC_DIGITS) or '1')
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
                    total_check = primary['page_count'] if (not multi_file and int(_choice_key(_NUP_CHOICES, nup_combo.get(), '1')) == 1) else None
                    pe.parse_page_range(page_range, total_pages=total_check)
                except ValueError as exc:
                    messagebox.showwarning('نطاق الصفحات', str(exc), parent=win)
                    return
            else:
                page_range = ''

            options = {
                'printer': printer,
                'copies': copies,
                'collated': _choice_key(_COLLATION_CHOICES, collation_combo.get(), 'collated') == 'collated',
                'page_range': page_range,
                'page_subset': _choice_key(_SUBSET_CHOICES, subset_combo.get(), 'all'),
                'reverse_order': bool(reverse_var.get()),
                'orientation': _choice_key(_ORIENTATION_CHOICES, orient_combo.get(), 'auto'),
                'paper_size': _choice_key(_PAPER_CHOICES, paper_combo.get(), 'default'),
                'color_mode': _choice_key(_COLOR_CHOICES, color_combo.get(), 'color'),
                'fit_mode': _choice_key(_FIT_CHOICES, fit_combo.get(), 'fit'),
                'scale_percent': _parse_int(fit_scale_var.get(), 100),
                'duplex': _choice_key(_DUPLEX_CHOICES, duplex_combo.get(), 'simplex'),
                'pages_per_sheet': int(_choice_key(_NUP_CHOICES, nup_combo.get(), '1')),
                'margins': _choice_key(_MARGIN_CHOICES, margin_combo.get(), 'default'),
                'custom_margins': dict(custom_margins_state),
                'center_h': bool(center_h_var.get()),
                'center_v': bool(center_v_var.get()),
                'excel_center_h': bool(center_h_var.get()) if center_touched['h'] else None,
                'excel_center_v': bool(center_v_var.get()) if center_touched['v'] else None,
                'excel_scope': _choice_key(_EXCEL_SCOPE_CHOICES, excel_scope_combo.get(), 'active') if excel_scope_combo else 'active',
                'excel_sheet': excel_sheet_var.get() if has_excel else '',
                'excel_scale': _choice_key(_EXCEL_SCALE_CHOICES, excel_scale_combo.get(), 'original') if excel_scale_combo else 'original',
                'excel_zoom_pct': _parse_int(excel_zoom_var.get(), 100),
                'excel_gridlines': True if excel_gridlines_var.get() else None,
                'excel_ignore_print_area': bool(excel_ignore_pa_var.get()),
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
        _bind_wheel_recursive(opts_col)
        opts_canvas.bind('<MouseWheel>', _wheel_opts, add='+')

        update_nav_controls()
        win.update_idletasks()
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        w = min(sw - 60, max(900, win.winfo_reqwidth()))
        h = min(sh - 80, max(640, min(740, win.winfo_reqheight())))
        x = self.winfo_rootx() + max(0, (self.winfo_width() - w) // 2)
        y = self.winfo_rooty() + max(0, (self.winfo_height() - h) // 2)
        win.geometry(f'{w}x{h}+{max(0, x)}+{max(0, y)}')
        win.after(40, _sync_opts_scroll)
        win.after(80, render_preview_async)
