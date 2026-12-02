# Rasd - واجهة شجرة الملفات المرتبطة والخرائط الذهنية التفاعلية (Mindmap / Dependency Tree)
# منفصلة عن نموذج البيانات (relation_store.py) ومنطق التخطيط والرسم (relation_layout.py).
from common import *
from storage import *
import relation_store as rstore
import relation_layout as rlayout


def _canonical_relation_type(value):
    """يعيد اسم العلاقة القياسي (بالعربية) حتى لو عُرض مترجمًا في الوضع الإنجليزي، أو يبقي النص المخصص."""
    raw = str(value or '').strip()
    if not raw:
        return rstore.DEFAULT_RELATION
    for spec in rstore.RELATION_TYPES:
        if raw == spec or raw == tr(spec):
            return spec
    return raw


def _display_relation_type(value):
    raw = str(value or rstore.DEFAULT_RELATION).strip()
    return tr(raw) if raw in rstore.RELATION_TYPES else raw


def _current_palette():
    return {
        'BG_VOID': BG_VOID,
        'BG_PANEL': BG_PANEL,
        'BG_HEADER': BG_HEADER,
        'BG_SELECTED': BG_SELECTED,
        'BG_HOVER': BG_HOVER,
        'BORDER_DIM': BORDER_DIM,
        'FG_PRIMARY': FG_PRIMARY,
        'FG_MUTED': FG_MUTED,
        'ACCENT_MATRIX': ACCENT_MATRIX,
        'ACCENT_CYAN': ACCENT_CYAN,
        'ACCENT_AMBER': ACCENT_AMBER,
        'ACCENT_DANGER': ACCENT_DANGER,
    }


def _truncate_text(text, max_chars):
    s = str(text or '')
    if len(s) <= max_chars:
        return s
    return s[:max(4, max_chars - 1)] + '…'


class RelationsMixin:
    """واجهة «الملفات المرتبطة»: عرض شجرات العلاقات التفاعلية على Canvas مع التكبير والسحب والإدارة الكاملة."""

    def show_relations_view(self, project=None, tree_id=None, focus_file=None, show_all=False):
        proj = str(project or getattr(self, 'project', '') or '')
        if not proj:
            messagebox.showinfo('الملفات المرتبطة', 'افتح مشروعًا أولًا لعرض وإدارة الملفات المرتبطة.', parent=self)
            return
        if getattr(self, 'project', '') == proj and hasattr(self, 'explorer_page'):
            try:
                self.save_view_state()
            except Exception:
                pass
        self.project = proj
        self.root = (LOG / proj).resolve()
        rstore.ensure_relation_schema()

        # حالة العرض التفاعلي
        self._rel_project = proj
        self._rel_tree_id = tree_id
        self._rel_tree = None
        self._rel_positions = {}
        self._rel_zoom = 1.0
        self._rel_pan_x = 0.0
        self._rel_pan_y = 0.0
        self._rel_selected_node = None
        self._rel_selected_edge = None
        self._rel_drag_state = None
        self._rel_search_text = ''
        self._rel_hit_nodes = {}  # canvas item id -> node_id
        self._rel_hit_edges = {}  # canvas item id -> edge_id
        self._rel_focus_file = str(Path(focus_file).resolve()) if focus_file else None

        self.clear()
        self.configure(bg=BG_VOID)
        self.title(f'Rasd // شجرة الملفات المرتبطة // {proj}')

        head = self.header('شجرة الملفات المرتبطة', show_search=False)
        ttk.Button(head, text=RLM + '← العودة للمشروع', command=self.build_explorer).pack(side='right', padx=6, pady=12)
        proj_badge = tk.Label(head, text=f'[{proj}]', bg=BG_HEADER, fg=ACCENT_CYAN,
                              font=(TERM_FONT, 9, 'bold'), padx=10, pady=4)
        proj_badge._rasd_no_translate = True
        proj_badge.pack(side='right', padx=4, pady=12)

        # حاوية الصفحة الرئيسية: يسار/وسط = مساحة الـ Canvas، يمين = قائمة الأشجار
        body = tk.Frame(self, bg=BG_VOID)
        body.pack(fill='both', expand=True, padx=8, pady=8)
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(0, weight=1)
        body.grid_columnconfigure(1, weight=0, minsize=272)
        self._rel_body = body

        # === المساحة الرئيسية (شريط الأدوات + Canvas + الشريط السفلي) ===
        workspace = tk.Frame(body, bg=BG_VOID)
        workspace.grid(row=0, column=0, sticky='nsew', padx=(0, 6))
        workspace.grid_columnconfigure(0, weight=1)
        workspace.grid_rowconfigure(1, weight=1)

        self._rel_build_toolbar(workspace)
        self._rel_build_canvas(workspace)
        self._rel_build_inspector(workspace)

        # === اللوحة الجانبية اليمنى (قائمة الأشجار والبحث والإنشاء) ===
        self._rel_build_sidebar(body)

        # اختيار الشجرة الأولية
        trees = rstore.list_trees(proj)
        target_tid = tree_id
        if not target_tid and show_all and trees:
            target_tid = '__all__'
        if not target_tid and self._rel_focus_file:
            matching = rstore.trees_for_file(proj, self._rel_focus_file)
            if matching:
                target_tid = matching[0]['tree_id']
        if not target_tid and trees:
            target_tid = trees[0]['tree_id']

        self._rel_refresh_sidebar()
        if target_tid:
            self._rel_load_tree(target_tid, fit=True)
            # إن جاء المستخدم من ملف معين، نحدده تلقائيًا داخل الشجرة
            if self._rel_focus_file and self._rel_tree:
                norm_focus = os.path.normcase(self._rel_focus_file)
                for n in self._rel_tree.get('nodes', []):
                    if os.path.normcase(n.get('resolved_path', '')) == norm_focus:
                        self._rel_selected_node = n['node_id']
                        self._rel_redraw_canvas()
                        self._rel_update_inspector()
                        break
        else:
            self._rel_load_tree(None)

        # اختصارات لوحة المفاتيح على الشجرة (تُربط مرة واحدة مع فحص وجود الشاشة)
        if not getattr(self, '_rel_keys_bound', False):
            self.bind('<Delete>', self._rel_on_delete_key, add='+')
            self.bind('<Escape>', self._rel_on_escape_key, add='+')
            self._rel_keys_bound = True
        self.after(60, lambda: self._rel_fit_to_screen() if self._rel_tree else None)

    # -----------------------------------------------------------------------
    # بناء أجزاء الواجهة (Sidebar / Toolbar / Canvas / Inspector)
    # -----------------------------------------------------------------------
    def _rel_build_sidebar(self, parent):
        side = tk.Frame(parent, bg=BG_PANEL, highlightbackground=BORDER_DIM, highlightthickness=1, width=272)
        side.grid(row=0, column=1, sticky='nsew')
        side.grid_propagate(False)
        side.grid_columnconfigure(0, weight=1)
        side.grid_rowconfigure(3, weight=1)

        # عنوان اللوحة
        hdr = tk.Frame(side, bg=BG_HEADER, highlightbackground=BORDER_DIM, highlightthickness=1)
        hdr.grid(row=0, column=0, sticky='ew')
        tk.Label(hdr, text=RLM + '🕸 أشجار العلاقات', bg=BG_HEADER, fg=ACCENT_MATRIX,
                 font=(TERM_FONT, 10, 'bold'), anchor='e').pack(side='right', padx=10, pady=8)
        self._rel_tree_count_lbl = tk.Label(hdr, text='0', bg=BG_SELECTED, fg=ACCENT_CYAN,
                                            font=(MONO_FONT, 9, 'bold'), padx=7, pady=2)
        self._rel_tree_count_lbl._rasd_no_translate = True
        self._rel_tree_count_lbl.pack(side='left', padx=8, pady=6)

        # صندوق البحث السريع في الأشجار والعقد
        search_box = tk.Frame(side, bg=BG_PANEL)
        search_box.grid(row=1, column=0, sticky='ew', padx=8, pady=(8, 4))
        search_box.grid_columnconfigure(1, weight=1)
        tk.Label(search_box, text='⌕', bg=BG_PANEL, fg=ACCENT_CYAN, font=(TERM_FONT, 10, 'bold')).grid(row=0, column=2, padx=(4, 2))
        self._rel_search_var = tk.StringVar()
        self._rel_search_var._rasd_no_translate = True
        ent = tk.Entry(search_box, textvariable=self._rel_search_var, bg=BG_VOID, fg=FG_PRIMARY,
                       insertbackground=ACCENT_MATRIX, relief='solid', borderwidth=1,
                       font=(TERM_FONT, 9), justify='right')
        ent._rasd_no_translate = True
        ent.grid(row=0, column=1, sticky='ew', ipady=4)
        self._rel_search_placeholder = tr('ابحث في الأشجار والملفات...')
        ent.insert(0, self._rel_search_placeholder)
        ent.configure(fg=FG_MUTED)

        def _on_focus_in(_e=None):
            if ent.get() == self._rel_search_placeholder:
                ent.delete(0, 'end')
                ent.configure(fg=FG_PRIMARY)

        def _on_focus_out(_e=None):
            if not ent.get().strip():
                ent.delete(0, 'end')
                ent.insert(0, self._rel_search_placeholder)
                ent.configure(fg=FG_MUTED)

        ent.bind('<FocusIn>', _on_focus_in)
        ent.bind('<FocusOut>', _on_focus_out)
        self._rel_search_entry = ent

        def _clear_search():
            ent.delete(0, 'end')
            ent.configure(fg=FG_PRIMARY)
            self._rel_search_var.set('')
            self._rel_on_search_changed()

        tk.Button(search_box, text='×', command=_clear_search, bg=BG_VOID, fg=FG_MUTED,
                  activebackground=BG_HOVER, activeforeground=ACCENT_DANGER, relief='flat',
                  font=(TERM_FONT, 9, 'bold'), padx=5, cursor='hand2').grid(row=0, column=0, padx=(0, 3))
        self._rel_search_var.trace_add('write', lambda *_: self._rel_on_search_changed())

        # أزرار إنشاء شجرة جديدة واستيراد
        act = tk.Frame(side, bg=BG_PANEL)
        act.grid(row=2, column=0, sticky='ew', padx=8, pady=(2, 6))
        tk.Button(
            act, text=RLM + '＋ شجرة علاقات جديدة',
            command=lambda: self._relation_new_tree_dialog(initial_root=self._rel_focus_file),
            bg=BG_HEADER, fg=ACCENT_MATRIX, activebackground=ACCENT_MATRIX, activeforeground=BG_VOID,
            relief='solid', borderwidth=1, font=(TERM_FONT, 9, 'bold'), pady=6, cursor='hand2'
        ).pack(fill='x', pady=(0, 4))

        sub_act = tk.Frame(act, bg=BG_PANEL)
        sub_act.pack(fill='x')
        tk.Button(
            sub_act, text=RLM + '📥 استيراد JSON', command=self._rel_import_json,
            bg=BG_VOID, fg=FG_PRIMARY, activebackground=BG_HOVER, activeforeground=ACCENT_CYAN,
            relief='solid', borderwidth=1, font=(TERM_FONT, 8), pady=3, cursor='hand2'
        ).pack(side='right', fill='x', expand=True, padx=(2, 0))
        tk.Button(
            sub_act, text=RLM + '↧ استيراد الروابط', command=self._rel_import_legacy,
            bg=BG_VOID, fg=FG_PRIMARY, activebackground=BG_HOVER, activeforeground=ACCENT_AMBER,
            relief='solid', borderwidth=1, font=(TERM_FONT, 8), pady=3, cursor='hand2'
        ).pack(side='left', fill='x', expand=True, padx=(0, 2))

        # قائمة الأشجار القابلة للتمرير
        list_wrap = tk.Frame(side, bg=BG_VOID, highlightbackground=BORDER_DIM, highlightthickness=1)
        list_wrap.grid(row=3, column=0, sticky='nsew', padx=8, pady=(0, 8))
        list_wrap.grid_rowconfigure(0, weight=1)
        list_wrap.grid_columnconfigure(0, weight=1)

        self._rel_side_canvas = tk.Canvas(list_wrap, bg=BG_VOID, highlightthickness=0)
        self._rel_side_canvas._no_global_scroll = True
        self._rel_side_scroll = ttk.Scrollbar(list_wrap, orient='vertical', command=self._rel_side_canvas.yview)
        self._rel_side_canvas.configure(yscrollcommand=self._rel_side_scroll.set)
        self._rel_side_canvas.grid(row=0, column=0, sticky='nsew')
        self._rel_side_scroll.grid(row=0, column=1, sticky='ns')

        self._rel_side_inner = tk.Frame(self._rel_side_canvas, bg=BG_VOID)
        self._rel_side_win = self._rel_side_canvas.create_window((0, 0), window=self._rel_side_inner, anchor='nw')

        def _sync_side(_e=None):
            if not self._rel_side_canvas.winfo_exists():
                return
            self._rel_side_canvas.itemconfigure(self._rel_side_win, width=self._rel_side_canvas.winfo_width())
            self._rel_side_canvas.configure(scrollregion=self._rel_side_canvas.bbox('all'))

        self._rel_side_inner.bind('<Configure>', _sync_side)
        self._rel_side_canvas.bind('<Configure>', _sync_side)

        def _side_wheel(e):
            if self._rel_side_canvas.winfo_exists():
                self._rel_side_canvas.yview_scroll(int(-e.delta / 120), 'units')
            return 'break'

        self._rel_side_canvas.bind('<MouseWheel>', _side_wheel)
        self._rel_side_wheel_fn = _side_wheel

    def _rel_build_toolbar(self, parent):
        bar = tk.Frame(parent, bg=BG_PANEL, highlightbackground=BORDER_DIM, highlightthickness=1)
        bar.grid(row=0, column=0, sticky='ew', pady=(0, 6))
        bar.grid_columnconfigure(0, weight=1)

        # الصف الأول: عنوان الشجرة النشطة + أدوات التصدير والتكبير
        row1 = tk.Frame(bar, bg=BG_HEADER)
        row1.grid(row=0, column=0, sticky='ew')

        self._rel_title_lbl = tk.Label(row1, text=RLM + 'اختر شجرة أو أنشئ شجرة جديدة',
                                       bg=BG_HEADER, fg=ACCENT_MATRIX, font=(TERM_FONT, 11, 'bold'), anchor='e')
        self._rel_title_lbl._rasd_no_translate = True
        self._rel_title_lbl.pack(side='right', padx=12, pady=6)

        self._rel_desc_lbl = tk.Label(row1, text='', bg=BG_HEADER, fg=FG_MUTED,
                                      font=(TERM_FONT, 8), anchor='e')
        self._rel_desc_lbl._rasd_no_translate = True
        self._rel_desc_lbl.pack(side='right', padx=(4, 6), pady=6)

        # أدوات التكبير والتصدير على اليسار
        zoom_box = tk.Frame(row1, bg=BG_HEADER)
        zoom_box._rasd_natural_order = True
        zoom_box.pack(side='left', padx=8, pady=4)

        def _tbtn(master, txt, cmd, fg=FG_PRIMARY, bg=BG_PANEL, padx=8):
            b = tk.Button(master, text=txt, command=cmd, bg=bg, fg=fg,
                          activebackground=BG_HOVER, activeforeground=ACCENT_MATRIX,
                          relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'),
                          padx=padx, pady=3, cursor='hand2')
            b.pack(side='left', padx=2)
            return b

        _tbtn(zoom_box, '🖼 PNG', self._rel_export_png, fg=ACCENT_CYAN)
        _tbtn(zoom_box, '📦 JSON', self._rel_export_json, fg=ACCENT_AMBER)
        tk.Frame(zoom_box, bg=BORDER_DIM, width=1, height=18).pack(side='left', padx=5)
        _tbtn(zoom_box, '−', lambda: self._rel_zoom_by(0.85), padx=6)
        self._rel_zoom_lbl = tk.Label(zoom_box, text='100%', bg=BG_VOID, fg=ACCENT_MATRIX,
                                      font=(MONO_FONT, 8, 'bold'), width=5, relief='solid', borderwidth=1)
        self._rel_zoom_lbl._rasd_no_translate = True
        self._rel_zoom_lbl.pack(side='left', padx=2)
        _tbtn(zoom_box, '＋', lambda: self._rel_zoom_by(1.18), padx=6)
        _tbtn(zoom_box, RLM + '⊡ ملاءمة', self._rel_fit_to_screen, fg=ACCENT_MATRIX)

        # الصف الثاني: أدوات تحرير العقد والروابط والتخطيط
        row2 = tk.Frame(bar, bg=BG_PANEL)
        row2.grid(row=1, column=0, sticky='ew', padx=8, pady=5)

        def _ebtn(txt, cmd, fg=FG_PRIMARY, bg=BG_VOID, side='right'):
            b = tk.Button(row2, text=RLM + txt, command=cmd, bg=bg, fg=fg,
                          activebackground=BG_HOVER, activeforeground=ACCENT_MATRIX,
                          relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'),
                          padx=9, pady=4, cursor='hand2')
            b.pack(side=side, padx=2)
            return b

        self._rel_btn_add_node = _ebtn('＋ إضافة ملف / عقدة', self._rel_action_add_node, fg=ACCENT_MATRIX, bg=BG_HEADER)
        self._rel_btn_connect = _ebtn('🔗 ربط عقدتين', self._rel_action_connect_nodes, fg=ACCENT_CYAN)
        self._rel_btn_auto = _ebtn('↻ ترتيب تلقائي', self._rel_action_auto_layout, fg=FG_PRIMARY)
        self._rel_btn_horiz = _ebtn('⇄ أفقي', lambda: self._rel_set_layout_mode('horizontal'), fg=FG_MUTED)
        self._rel_btn_vert = _ebtn('⇅ عمودي', lambda: self._rel_set_layout_mode('vertical'), fg=FG_MUTED)

        self._rel_autosave_lbl = tk.Label(row2, text=RLM + '● الحفظ التلقائي مفعّل', bg=BG_PANEL, fg=FG_MUTED,
                                          font=(TERM_FONT, 8))
        self._rel_autosave_lbl.pack(side='left', padx=6)

    def _rel_build_canvas(self, parent):
        wrap = tk.Frame(parent, bg=BG_VOID, highlightbackground=BORDER_DIM, highlightthickness=1)
        wrap.grid(row=1, column=0, sticky='nsew')
        wrap.grid_rowconfigure(0, weight=1)
        wrap.grid_columnconfigure(0, weight=1)

        c = tk.Canvas(wrap, bg=BG_VOID, highlightthickness=0, cursor='arrow')
        c._no_global_scroll = True
        c.grid(row=0, column=0, sticky='nsew')
        self._rel_canvas = c

        # أحداث التفاعل على الـ Canvas
        c.bind('<ButtonPress-1>', self._rel_on_press)
        c.bind('<B1-Motion>', self._rel_on_motion)
        c.bind('<ButtonRelease-1>', self._rel_on_release)
        c.bind('<Double-Button-1>', self._rel_on_double_click)
        c.bind('<ButtonPress-2>', self._rel_on_pan_press)
        c.bind('<B2-Motion>', self._rel_on_pan_motion)
        c.bind('<ButtonRelease-2>', self._rel_on_pan_release)
        c.bind('<Button-3>', self._rel_on_right_click)
        c.bind('<MouseWheel>', self._rel_on_wheel)
        c.bind('<Configure>', lambda _e: self._rel_redraw_canvas())

        # طبقة الحالة الفارغة (تُظهر فقط لو لا توجد أشجار)
        self._rel_empty_frame = tk.Frame(wrap, bg=BG_PANEL, highlightbackground=ACCENT_MATRIX, highlightthickness=1)
        tk.Label(self._rel_empty_frame, text='🕸', bg=BG_PANEL, fg=ACCENT_MATRIX,
                 font=(TERM_FONT, 28, 'bold')).pack(pady=(22, 4))
        tk.Label(self._rel_empty_frame, text=RLM + 'لا توجد أشجار علاقات في هذا المشروع بعد',
                 bg=BG_PANEL, fg=FG_PRIMARY, font=(TERM_FONT, 12, 'bold')).pack(padx=28, pady=(0, 6))
        tk.Label(self._rel_empty_frame,
                 text=RLM + 'أنشئ شجرة جديدة باختيار ملف جذري وربطه بالملفات المرتبطة به،\n'
                            'ويمكن لنفس الملف الظهور في أكثر من شجرة بشكل مستقل تمامًا.',
                 bg=BG_PANEL, fg=FG_MUTED, font=(TERM_FONT, 9), justify='center').pack(padx=24, pady=(0, 14))
        btns = tk.Frame(self._rel_empty_frame, bg=BG_PANEL)
        btns.pack(pady=(0, 22), padx=20)
        tk.Button(btns, text=RLM + '＋ إنشاء أول شجرة علاقات',
                  command=lambda: self._relation_new_tree_dialog(initial_root=self._rel_focus_file),
                  bg=BG_HEADER, fg=ACCENT_MATRIX, activebackground=ACCENT_MATRIX, activeforeground=BG_VOID,
                  relief='solid', borderwidth=1, font=(TERM_FONT, 10, 'bold'), padx=16, pady=7,
                  cursor='hand2').pack(side='right', padx=5)
        tk.Button(btns, text=RLM + '↧ استيراد الروابط القديمة', command=self._rel_import_legacy,
                  bg=BG_VOID, fg=ACCENT_AMBER, activebackground=BG_HOVER,
                  relief='solid', borderwidth=1, font=(TERM_FONT, 9, 'bold'), padx=12, pady=7,
                  cursor='hand2').pack(side='left', padx=5)

    def _rel_build_inspector(self, parent):
        bar = tk.Frame(parent, bg=BG_HEADER, highlightbackground=BORDER_DIM, highlightthickness=1)
        bar.grid(row=2, column=0, sticky='ew', pady=(6, 0))
        bar.grid_columnconfigure(0, weight=1)
        self._rel_inspector = bar

        self._rel_insp_info = tk.Label(bar, text='', bg=BG_HEADER, fg=FG_PRIMARY,
                                       font=(TERM_FONT, 9), anchor='e', justify='right')
        self._rel_insp_info._rasd_no_translate = True
        self._rel_insp_info.grid(row=0, column=0, sticky='ew', padx=10, pady=6)

        self._rel_insp_actions = tk.Frame(bar, bg=BG_HEADER)
        self._rel_insp_actions.grid(row=0, column=1, sticky='w', padx=6, pady=4)

    # -----------------------------------------------------------------------
    # تحميل وتحديث الشجرة والشريط الجانبي
    # -----------------------------------------------------------------------
    def _rel_current_search_query(self):
        if not hasattr(self, '_rel_search_var'):
            return ''
        val = self._rel_search_var.get().strip()
        if val == getattr(self, '_rel_search_placeholder', ''):
            return ''
        return val

    def _rel_on_search_changed(self):
        self._rel_search_text = self._rel_current_search_query()
        self._rel_refresh_sidebar()
        self._rel_redraw_canvas()

    def _rel_refresh_sidebar(self):
        if not hasattr(self, '_rel_side_inner') or not self._rel_side_inner.winfo_exists():
            return
        for w in self._rel_side_inner.winfo_children():
            w.destroy()
        q = self._rel_current_search_query()
        trees = rstore.list_trees(self._rel_project, query=q)
        self._rel_tree_count_lbl.configure(text=str(len(trees)))

        if not trees:
            msg = tr('لا توجد نتائج مطابقة للبحث.') if q else tr('لا توجد أشجار بعد.\nاضغط «＋ شجرة علاقات جديدة» للبدء.')
            tk.Label(self._rel_side_inner, text=RLM + msg, bg=BG_VOID, fg=FG_MUTED,
                     font=(TERM_FONT, 9), justify='center', wraplength=220).pack(pady=28, padx=10)
            return

        if not q:
            all_sel = (self._rel_tree_id == '__all__')
            all_bg = BG_SELECTED if all_sel else BG_HEADER
            all_card = tk.Frame(self._rel_side_inner, bg=all_bg,
                                highlightbackground=ACCENT_CYAN if all_sel else BORDER_DIM,
                                highlightthickness=1, cursor='hand2')
            all_card.pack(fill='x', padx=5, pady=(4, 6))
            all_title = tk.Label(all_card, text=RLM + '🌐 شجرة الملفات كلها', bg=all_bg,
                                 fg=ACCENT_CYAN if all_sel else ACCENT_MATRIX,
                                 font=(TERM_FONT, 9, 'bold'), anchor='e', cursor='hand2')
            all_title.pack(fill='x', padx=8, pady=(6, 2))
            total_nodes = sum(t['node_count'] for t in trees)
            total_edges = sum(t['edge_count'] for t in trees)
            all_meta = tk.Label(all_card, text=f"{len(trees)} {tr('شجرة')}  ·  {total_nodes} {tr('عقدة')}  ·  {total_edges} {tr('رابط')}",
                                bg=all_bg, fg=FG_MUTED, font=(TERM_FONT, 8), anchor='e', cursor='hand2')
            all_meta._rasd_no_translate = True
            all_meta.pack(fill='x', padx=8, pady=(0, 6))
            for w in (all_card, all_title, all_meta):
                w.bind('<Button-1>', lambda _e: self._rel_load_tree('__all__', fit=True))
                w.bind('<MouseWheel>', self._rel_side_wheel_fn)

        for item in trees:
            tid = item['tree_id']
            selected = (tid == self._rel_tree_id)
            card_bg = BG_SELECTED if selected else BG_PANEL
            border = ACCENT_MATRIX if selected else BORDER_DIM
            card = tk.Frame(self._rel_side_inner, bg=card_bg, highlightbackground=border,
                            highlightthickness=1, cursor='hand2')
            card.pack(fill='x', padx=5, pady=3)

            top = tk.Frame(card, bg=card_bg)
            top.pack(fill='x', padx=7, pady=(6, 2))
            name_lbl = tk.Label(top, text=item['name'], bg=card_bg,
                                fg=ACCENT_MATRIX if selected else FG_PRIMARY,
                                font=(TERM_FONT, 9, 'bold'), anchor='e', wraplength=165, justify='right',
                                cursor='hand2')
            name_lbl._rasd_no_translate = True
            name_lbl.pack(side='right', fill='x', expand=True)

            # أزرار سريعة لإعادة التسمية وحذف الشجرة
            del_b = tk.Button(top, text='×', command=lambda t=tid, n=item['name']: self._rel_delete_tree(t, n),
                              bg=card_bg, fg=FG_MUTED, activebackground=BG_HOVER, activeforeground=ACCENT_DANGER,
                              relief='flat', font=(TERM_FONT, 9, 'bold'), padx=3, pady=0, cursor='hand2')
            del_b.pack(side='left')
            ren_b = tk.Button(top, text='✎', command=lambda t=tid: self._rel_rename_tree(t),
                              bg=card_bg, fg=FG_MUTED, activebackground=BG_HOVER, activeforeground=ACCENT_CYAN,
                              relief='flat', font=(TERM_FONT, 8, 'bold'), padx=3, pady=0, cursor='hand2')
            ren_b.pack(side='left')

            meta_parts = [f"{item['node_count']} {tr('عقدة')}", f"{item['edge_count']} {tr('رابط')}"]
            if item.get('root_name'):
                meta_parts.append(f"★ {_truncate_text(item['root_name'], 18)}")
            meta_lbl = tk.Label(card, text='  ·  '.join(meta_parts), bg=card_bg, fg=FG_MUTED,
                                font=(TERM_FONT, 8), anchor='e', cursor='hand2')
            meta_lbl._rasd_no_translate = True
            meta_lbl.pack(fill='x', padx=7, pady=(0, 4))

            if item.get('missing_count', 0) > 0:
                miss_lbl = tk.Label(card, text=RLM + f"▲ {item['missing_count']} {tr('ملف مفقود')}",
                                    bg=card_bg, fg=ACCENT_DANGER, font=(TERM_FONT, 8, 'bold'), anchor='e', cursor='hand2')
                miss_lbl._rasd_no_translate = True
                miss_lbl.pack(fill='x', padx=7, pady=(0, 5))

            def _bind_select(widget, t=tid):
                widget.bind('<Button-1>', lambda _e, tid_val=t: self._rel_load_tree(tid_val, fit=True))
                widget.bind('<MouseWheel>', self._rel_side_wheel_fn)

            for w in (card, top, name_lbl, meta_lbl):
                _bind_select(w)

    def _rel_load_tree(self, tree_id, fit=False, keep_selection=False):
        self._rel_tree_id = tree_id
        if not keep_selection:
            self._rel_selected_node = None
            self._rel_selected_edge = None

        if not tree_id:
            self._rel_tree = None
            self._rel_positions = {}
            self._rel_title_lbl.configure(text=tr('لا توجد شجرة محددة'))
            self._rel_desc_lbl.configure(text='')
            self._rel_set_toolbar_enabled(False)
            self._rel_empty_frame.place(relx=0.5, rely=0.5, anchor='center')
            self._rel_redraw_canvas()
            self._rel_update_inspector()
            self._rel_refresh_sidebar()
            return

        if tree_id == '__all__':
            tree = rstore.get_all_project_trees_merged(self._rel_project)
            if not tree:
                return self._rel_load_tree(None)
            self._rel_empty_frame.place_forget()
            self._rel_tree = tree
            mode = getattr(self, '_rel_all_layout_mode', 'horizontal')
            self._rel_positions = rlayout.compute_layout(tree, mode=mode, force=True, rtl=is_rtl())
            self._rel_title_lbl.configure(text=f"🌐 {tr('شجرة الملفات كلها')}")
            self._rel_desc_lbl.configure(text=f"— {tree.get('description', '')}")
            self._rel_set_toolbar_enabled(True)
            for b in (self._rel_btn_add_node, self._rel_btn_connect):
                try:
                    b.configure(state='disabled')
                except tk.TclError:
                    pass
            self._rel_sync_layout_buttons(mode)
        else:
            tree = rstore.get_tree(tree_id)
            if not tree:
                return self._rel_load_tree(None)

            self._rel_empty_frame.place_forget()
            self._rel_tree = tree
            mode = tree.get('layout_mode', 'horizontal')
            self._rel_positions = rlayout.compute_layout(tree, mode=mode, force=False, rtl=is_rtl())
            # حفظ المواقع التلقائية لأي عقد جديدة بدون إحداثيات حتى تثبت
            unsaved = {n['node_id']: self._rel_positions[n['node_id']]
                       for n in tree['nodes']
                       if (n.get('x') is None or n.get('y') is None) and n['node_id'] in self._rel_positions}
            if unsaved:
                rstore.bulk_update_positions(tree_id, unsaved)

            self._rel_title_lbl.configure(text=f"🕸 {tree['name']}")
            self._rel_desc_lbl.configure(text=f"— {tree['description']}" if tree.get('description') else '')
            self._rel_set_toolbar_enabled(True)
            self._rel_sync_layout_buttons(mode)

        if self._rel_selected_node and not any(n['node_id'] == self._rel_selected_node for n in tree['nodes']):
            self._rel_selected_node = None
        if self._rel_selected_edge and not any(e['edge_id'] == self._rel_selected_edge for e in tree['edges']):
            self._rel_selected_edge = None

        self._rel_refresh_sidebar()
        if fit:
            self._rel_fit_to_screen()
        else:
            self._rel_redraw_canvas()
        self._rel_update_inspector()

    def _rel_set_toolbar_enabled(self, enabled):
        state = 'normal' if enabled else 'disabled'
        for b in (self._rel_btn_add_node, self._rel_btn_connect, self._rel_btn_auto,
                  self._rel_btn_horiz, self._rel_btn_vert):
            try:
                b.configure(state=state)
            except tk.TclError:
                pass

    def _rel_sync_layout_buttons(self, mode):
        try:
            self._rel_btn_horiz.configure(
                bg=BG_SELECTED if mode == 'horizontal' else BG_VOID,
                fg=ACCENT_MATRIX if mode == 'horizontal' else FG_MUTED,
            )
            self._rel_btn_vert.configure(
                bg=BG_SELECTED if mode == 'vertical' else BG_VOID,
                fg=ACCENT_MATRIX if mode == 'vertical' else FG_MUTED,
            )
        except tk.TclError:
            pass

    def _rel_flash_saved(self, text=None):
        if not hasattr(self, '_rel_autosave_lbl') or not self._rel_autosave_lbl.winfo_exists():
            return
        msg = text or tr('✓ تم الحفظ تلقائيًا')
        self._rel_autosave_lbl.configure(text=RLM + msg, fg=ACCENT_MATRIX)
        self.after(2200, lambda: (
            self._rel_autosave_lbl.configure(text=RLM + tr('● الحفظ التلقائي مفعّل'), fg=FG_MUTED)
            if hasattr(self, '_rel_autosave_lbl') and self._rel_autosave_lbl.winfo_exists() else None
        ))

    # -----------------------------------------------------------------------
    # التحويل الإحداثي (World <-> Screen) والتكبير والملاءمة
    # -----------------------------------------------------------------------
    def _w2s(self, wx, wy):
        return wx * self._rel_zoom + self._rel_pan_x, wy * self._rel_zoom + self._rel_pan_y

    def _s2w(self, sx, sy):
        z = self._rel_zoom or 1.0
        return (sx - self._rel_pan_x) / z, (sy - self._rel_pan_y) / z

    def _rel_zoom_by(self, factor, anchor_xy=None):
        if not hasattr(self, '_rel_canvas') or not self._rel_canvas.winfo_exists():
            return
        old_z = self._rel_zoom
        new_z = max(0.35, min(2.20, old_z * factor))
        if abs(new_z - old_z) < 1e-4:
            return
        if anchor_xy is None:
            ax = max(1, self._rel_canvas.winfo_width()) / 2.0
            ay = max(1, self._rel_canvas.winfo_height()) / 2.0
        else:
            ax, ay = anchor_xy
        wx, wy = self._s2w(ax, ay)
        self._rel_zoom = new_z
        self._rel_pan_x = ax - wx * new_z
        self._rel_pan_y = ay - wy * new_z
        self._rel_zoom_lbl.configure(text=f'{int(round(new_z * 100))}%')
        self._rel_redraw_canvas()

    def _rel_fit_to_screen(self):
        if not hasattr(self, '_rel_canvas') or not self._rel_canvas.winfo_exists():
            return
        cw = max(320, self._rel_canvas.winfo_width())
        ch = max(240, self._rel_canvas.winfo_height())
        if not self._rel_positions:
            self._rel_zoom = 1.0
            self._rel_pan_x = cw / 2.0
            self._rel_pan_y = ch / 2.0
            self._rel_zoom_lbl.configure(text='100%')
            self._rel_redraw_canvas()
            return
        min_x, min_y, max_x, max_y = rlayout.bounding_box(self._rel_positions)
        w = max(180.0, max_x - min_x + 120.0)
        h = max(140.0, max_y - min_y + 120.0)
        z = min(1.25, max(0.38, min(cw / w, ch / h)))
        cx = (min_x + max_x) / 2.0
        cy = (min_y + max_y) / 2.0
        self._rel_zoom = z
        self._rel_pan_x = cw / 2.0 - cx * z
        self._rel_pan_y = ch / 2.0 - cy * z
        self._rel_zoom_lbl.configure(text=f'{int(round(z * 100))}%')
        self._rel_redraw_canvas()

    # -----------------------------------------------------------------------
    # رسم الخريطة الذهنية على Canvas
    # -----------------------------------------------------------------------
    def _rel_redraw_canvas(self):
        c = getattr(self, '_rel_canvas', None)
        if not c or not c.winfo_exists():
            return
        c.delete('all')
        self._rel_hit_nodes.clear()
        self._rel_hit_edges.clear()

        cw = max(10, c.winfo_width())
        ch = max(10, c.winfo_height())
        self._rel_draw_grid(c, cw, ch)

        tree = self._rel_tree
        if not tree or not tree.get('nodes'):
            return

        nodes = tree['nodes']
        edges = tree['edges']
        pos = self._rel_positions
        z = self._rel_zoom
        q = self._rel_search_text.casefold().strip()

        # حساب العقد والروابط المميّزة (تحديد عقدة أو تحديد رابط)
        hi_nodes, hi_edges = set(), set()
        has_focus = False
        if self._rel_selected_node:
            has_focus = True
            hi_nodes, hi_edges = rlayout.connected_subset(tree, self._rel_selected_node)
        elif self._rel_selected_edge:
            has_focus = True
            hi_edges = {self._rel_selected_edge}
            for e in edges:
                if e['edge_id'] == self._rel_selected_edge:
                    hi_nodes.update((e['source_id'], e['target_id']))
                    break

        # 1) رسم الروابط المنحنية مع الأسهم وتسميات العلاقة
        pair_counts = {}
        for e in edges:
            s_id, t_id = e['source_id'], e['target_id']
            if s_id not in pos or t_id not in pos:
                continue
            eid = e['edge_id']
            pair_key = tuple(sorted((s_id, t_id)))
            occ = pair_counts.get(pair_key, 0)
            pair_counts[pair_key] = occ + 1
            offset_idx = 0 if occ == 0 else (occ if occ % 2 == 1 else -occ)

            pts_w, mid_w, angle = rlayout.edge_curve_geometry(pos[s_id], pos[t_id], offset_index=offset_idx)
            flat_s = []
            for wx, wy in pts_w:
                sx, sy = self._w2s(wx, wy)
                flat_s.extend((sx, sy))

            is_sel = (eid == self._rel_selected_edge)
            is_hi = (eid in hi_edges)
            base_col = e.get('color') or ACCENT_CYAN
            line_col = ACCENT_MATRIX if is_sel else (base_col if (not has_focus or is_hi) else BORDER_DIM)
            line_w = max(1.5, (3.2 if is_sel else (2.5 if is_hi else 1.8)) * min(1.3, max(0.7, z)))

            line_id = c.create_line(*flat_s, fill=line_col, width=line_w, smooth=True, capstyle='round')
            self._rel_hit_edges[line_id] = eid

            # رأس السهم عند العقدة الهدف
            ex, ey = flat_s[-2], flat_s[-1]
            alen = max(7.0, 11.0 * z)
            aw = 0.42
            a1 = (ex - alen * math.cos(angle - aw), ey - alen * math.sin(angle - aw))
            a2 = (ex - alen * math.cos(angle + aw), ey - alen * math.sin(angle + aw))
            arrow_id = c.create_polygon(ex, ey, a1[0], a1[1], a2[0], a2[1], fill=line_col, outline=line_col)
            self._rel_hit_edges[arrow_id] = eid

            # شارة نوع العلاقة في منتصف المنحنى
            if z >= 0.48:
                rel_label = _display_relation_type(e.get('relation_type'))
                mx, my = self._w2s(mid_w[0], mid_w[1])
                fsize = max(7, int(round(8.5 * z)))
                txt_id = c.create_text(mx, my, text=rel_label, fill=line_col if (not has_focus or is_hi) else FG_MUTED,
                                       font=(TERM_FONT, fsize, 'bold'))
                bbox = c.bbox(txt_id)
                if bbox:
                    pad_x, pad_y = max(4, int(7 * z)), max(2, int(3 * z))
                    pill_id = c.create_rectangle(
                        bbox[0] - pad_x, bbox[1] - pad_y, bbox[2] + pad_x, bbox[3] + pad_y,
                        fill=BG_SELECTED if is_sel else BG_HEADER,
                        outline=line_col,
                        width=1.5 if (is_sel or is_hi) else 1,
                    )
                    c.tag_raise(txt_id, pill_id)
                    self._rel_hit_edges[pill_id] = eid
                self._rel_hit_edges[txt_id] = eid

        # 2) رسم العقد التفاعلية
        root_id = tree.get('root_node_id')
        w_s = rlayout.NODE_W * z
        h_s = rlayout.NODE_H * z

        for n in nodes:
            nid = n['node_id']
            if nid not in pos:
                continue
            cx, cy = self._w2s(pos[nid][0], pos[nid][1])
            x1, y1, x2, y2 = cx - w_s / 2.0, cy - h_s / 2.0, cx + w_s / 2.0, cy + h_s / 2.0

            exists = bool(n.get('exists', True))
            is_root = (nid == root_id)
            is_sel = (nid == self._rel_selected_node)
            is_hi = (nid in hi_nodes)
            is_search_match = bool(
                q and (
                    q in (n.get('name') or '').casefold()
                    or q in (n.get('label') or '').casefold()
                    or q in (n.get('rel_path') or '').casefold()
                    or q in (n.get('note') or '').casefold()
                )
            )

            kind_col = ACCENT_DANGER if not exists else rlayout.kind_accent_color(n.get('kind'), ACCENT_CYAN)
            dimmed = has_focus and not is_hi and not is_search_match

            fill_col = BG_SELECTED if is_sel else (BG_VOID if dimmed else BG_PANEL)
            if is_sel:
                outline_col = ACCENT_MATRIX
                outline_w = 2.6
            elif is_search_match:
                outline_col = ACCENT_AMBER
                outline_w = 2.4
            elif is_root and not dimmed:
                outline_col = ACCENT_MATRIX
                outline_w = 2.0
            elif is_hi:
                outline_col = kind_col
                outline_w = 2.0
            else:
                outline_col = BORDER_DIM if dimmed else kind_col
                outline_w = 1.2

            # هالة خفيفة للعقدة المحددة أو المطابقة للبحث
            if is_sel or is_search_match:
                glow = ACCENT_MATRIX if is_sel else ACCENT_AMBER
                g_id = c.create_rectangle(x1 - 3, y1 - 3, x2 + 3, y2 + 3, outline=glow, width=1.2)
                self._rel_hit_nodes[g_id] = nid

            dash_opt = (5, 3) if not exists else ()
            rect_id = c.create_rectangle(x1, y1, x2, y2, fill=fill_col, outline=outline_col,
                                         width=outline_w, dash=dash_opt)
            self._rel_hit_nodes[rect_id] = nid

            # الشريط الملون الجانبي حسب نوع الملف
            stripe_w = max(3, int(6 * z))
            stripe_col = BORDER_DIM if dimmed else kind_col
            if is_rtl():
                sx1, sx2 = x2 - stripe_w, x2
            else:
                sx1, sx2 = x1, x1 + stripe_w
            st_id = c.create_rectangle(sx1, y1 + 1, sx2, y2 - 1, fill=stripe_col, outline='')
            self._rel_hit_nodes[st_id] = nid

            # محتوى البطاقة النصي (يتكيف مع مستوى التكبير)
            if z >= 0.42:
                tag_f = max(7, int(round(8 * z)))
                title_f = max(8, int(round(10 * z)))
                sub_f = max(7, int(round(8 * z)))

                tag_txt = f"[{rlayout.kind_short_tag(n.get('kind'), n.get('ext'))}]"
                if n.get('note'):
                    tag_txt += ' 📝'
                t_id = c.create_text(
                    x1 + 10 * z if is_rtl() else x2 - 10 * z,
                    y1 + 14 * z,
                    text=tag_txt,
                    anchor='w' if is_rtl() else 'e',
                    fill=FG_MUTED if dimmed else kind_col,
                    font=(MONO_FONT, tag_f, 'bold'),
                )
                self._rel_hit_nodes[t_id] = nid

                if is_root:
                    r_id = c.create_text(
                        x2 - (stripe_w + 8 * z) if is_rtl() else x1 + (stripe_w + 8 * z),
                        y1 + 14 * z,
                        text=tr('★ جذر'),
                        anchor='e' if is_rtl() else 'w',
                        fill=FG_MUTED if dimmed else ACCENT_AMBER,
                        font=(TERM_FONT, tag_f, 'bold'),
                    )
                    self._rel_hit_nodes[r_id] = nid

                display_name = _truncate_text(n.get('label') or n.get('name') or tr('ملف'), 26)
                n_id = c.create_text(
                    cx, cy + 1 * z,
                    text=display_name,
                    anchor='center',
                    fill=FG_MUTED if dimmed else FG_PRIMARY,
                    font=(TERM_FONT, title_f, 'bold'),
                )
                self._rel_hit_nodes[n_id] = nid

                if z >= 0.55:
                    status_txt = tr('● موجود') if exists else tr('▲ مفقود / تم نقله')
                    status_col = FG_MUTED if dimmed else (ACCENT_MATRIX if exists else ACCENT_DANGER)
                    s_id = c.create_text(
                        x1 + 10 * z if is_rtl() else x2 - 10 * z,
                        y2 - 13 * z,
                        text=status_txt,
                        anchor='w' if is_rtl() else 'e',
                        fill=status_col,
                        font=(TERM_FONT, sub_f, 'bold' if not exists else 'normal'),
                    )
                    self._rel_hit_nodes[s_id] = nid

                    ext_txt = (n.get('ext') or ('DIR' if n.get('is_dir') else '')).upper()
                    if ext_txt:
                        e_id = c.create_text(
                            x2 - (stripe_w + 8 * z) if is_rtl() else x1 + (stripe_w + 8 * z),
                            y2 - 13 * z,
                            text=ext_txt,
                            anchor='e' if is_rtl() else 'w',
                            fill=FG_MUTED,
                            font=(MONO_FONT, sub_f),
                        )
                        self._rel_hit_nodes[e_id] = nid

    def _rel_draw_grid(self, c, cw, ch):
        step = max(22.0, 36.0 * self._rel_zoom)
        if step < 22.0:
            return
        ox = self._rel_pan_x % step
        oy = self._rel_pan_y % step
        # شبكة نقاط هادئة لتعزيز الإحساس بمساحة الخريطة الذهنية بدون إزعاج بصري
        x = ox
        while x < cw:
            y = oy
            while y < ch:
                c.create_rectangle(x, y, x + 1, y + 1, fill=BORDER_DIM, outline='')
                y += step
            x += step

    # -----------------------------------------------------------------------
    # شريط المعلومات والأوامر السريع (Inspector)
    # -----------------------------------------------------------------------
    def _rel_update_inspector(self):
        if not hasattr(self, '_rel_insp_actions') or not self._rel_insp_actions.winfo_exists():
            return
        for w in self._rel_insp_actions.winfo_children():
            w.destroy()

        def _ibtn(txt, cmd, fg=FG_PRIMARY, bg=BG_PANEL):
            b = tk.Button(self._rel_insp_actions, text=RLM + txt, command=cmd, bg=bg, fg=fg,
                          activebackground=BG_HOVER, activeforeground=ACCENT_MATRIX,
                          relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'),
                          padx=7, pady=3, cursor='hand2')
            b.pack(side='right', padx=2)
            return b

        tree = self._rel_tree
        if not tree:
            self._rel_insp_info.configure(
                text=RLM + tr('أنشئ شجرة جديدة من القائمة اليمنى لبدء بناء خريطة علاقات الملفات.'),
                fg=FG_MUTED,
            )
            return

        if self._rel_selected_node:
            node = next((n for n in tree['nodes'] if n['node_id'] == self._rel_selected_node), None)
            if node:
                _, conn_edges = rlayout.connected_subset(tree, node['node_id'])
                status = tr('موجود') if node['exists'] else tr('مفقود / تم نقله!')
                path_disp = node.get('rel_path') or node.get('resolved_path') or ''
                note_part = f"  ·  📝 {node['note']}" if node.get('note') else ''
                info = f"{node['name']}  |  {status}  |  {len(conn_edges)} {tr('رابط')}  |  {path_disp}{note_part}"
                self._rel_insp_info.configure(text=info, fg=ACCENT_DANGER if not node['exists'] else FG_PRIMARY)

                _ibtn('＋ ملف مرتبط', lambda n=node: self._relation_add_linked_dialog(tree['tree_id'], anchor_node_id=n['node_id']), fg=ACCENT_MATRIX)
                _ibtn('🔗 ربط بعقدة', lambda n=node: self._relation_connect_nodes_dialog(tree['tree_id'], source_node_id=n['node_id']), fg=ACCENT_CYAN)
                if node['exists']:
                    _ibtn('📂 فتح', lambda n=node: self._rel_open_node_file(n), fg=FG_PRIMARY)
                    _ibtn('📁 بالمجلد', lambda n=node: self._rel_reveal_in_explorer(n), fg=FG_PRIMARY)
                else:
                    _ibtn('↻ تحديث المسار', lambda n=node: self._rel_relink_node(n), fg=ACCENT_AMBER, bg=BG_SELECTED)
                if tree.get('root_node_id') != node['node_id']:
                    _ibtn('★ تعيين كجذر', lambda n=node: self._rel_set_root(n['node_id']), fg=ACCENT_AMBER)
                _ibtn('✎ تعديل', lambda n=node: self._relation_edit_node_dialog(tree['tree_id'], n), fg=FG_PRIMARY)
                _ibtn('× حذف', lambda n=node: self._rel_delete_node(n), fg=ACCENT_DANGER)
                return

        if self._rel_selected_edge:
            edge = next((e for e in tree['edges'] if e['edge_id'] == self._rel_selected_edge), None)
            if edge:
                nmap = {n['node_id']: n['name'] for n in tree['nodes']}
                s_name = nmap.get(edge['source_id'], '?')
                t_name = nmap.get(edge['target_id'], '?')
                note_part = f"  ·  📝 {edge['note']}" if edge.get('note') else ''
                self._rel_insp_info.configure(
                    text=f"{s_name}  ──[{_display_relation_type(edge.get('relation_type'))}]──▶  {t_name}{note_part}",
                    fg=ACCENT_CYAN,
                )
                _ibtn('✎ تعديل العلاقة', lambda ed=edge: self._relation_edit_edge_dialog(tree['tree_id'], ed), fg=ACCENT_MATRIX)
                _ibtn('⇄ عكس الاتجاه', lambda ed=edge: self._rel_reverse_edge(ed['edge_id']), fg=ACCENT_AMBER)
                _ibtn('× حذف الرابط', lambda ed=edge: self._rel_delete_edge(ed['edge_id']), fg=ACCENT_DANGER)
                return

        missing = sum(1 for n in tree['nodes'] if not n['exists'])
        warn = f"  |  ▲ {missing} {tr('مفقود')}" if missing else ''
        hint = tr('اسحب الخلفية للتحريك · عجلة الماوس للتكبير · اسحب أي عقدة لتغيير مكانها · نقر مزدوج لفتح الملف')
        self._rel_insp_info.configure(
            text=f"{len(tree['nodes'])} {tr('عقدة')} · {len(tree['edges'])} {tr('رابط')}{warn}   |   {hint}",
            fg=ACCENT_AMBER if missing else FG_MUTED,
        )

    # -----------------------------------------------------------------------
    # تفاعل الماوس ولوحة المفاتيح على الـ Canvas
    # -----------------------------------------------------------------------
    def _rel_hit_test(self, sx, sy):
        c = self._rel_canvas
        overlapping = c.find_overlapping(sx - 5, sy - 5, sx + 5, sy + 5)
        # الأولوية للعقد (تُرسم فوق الروابط)
        for item_id in reversed(overlapping):
            if item_id in self._rel_hit_nodes:
                return 'node', self._rel_hit_nodes[item_id]
        for item_id in reversed(overlapping):
            if item_id in self._rel_hit_edges:
                return 'edge', self._rel_hit_edges[item_id]
        return None, None

    def _rel_on_press(self, event):
        if not self._rel_tree:
            return
        kind, obj_id = self._rel_hit_test(event.x, event.y)
        if kind == 'node':
            self._rel_selected_node = obj_id
            self._rel_selected_edge = None
            wx, wy = self._rel_positions.get(obj_id, (0.0, 0.0))
            self._rel_drag_state = {
                'mode': 'node',
                'node_id': obj_id,
                'start_sx': event.x,
                'start_sy': event.y,
                'orig_wx': wx,
                'orig_wy': wy,
                'moved': False,
            }
            self._rel_redraw_canvas()
            self._rel_update_inspector()
        elif kind == 'edge':
            self._rel_selected_edge = obj_id
            self._rel_selected_node = None
            self._rel_drag_state = None
            self._rel_redraw_canvas()
            self._rel_update_inspector()
        else:
            if self._rel_selected_node or self._rel_selected_edge:
                self._rel_selected_node = None
                self._rel_selected_edge = None
                self._rel_update_inspector()
            self._rel_drag_state = {
                'mode': 'pan',
                'start_sx': event.x,
                'start_sy': event.y,
                'orig_pan_x': self._rel_pan_x,
                'orig_pan_y': self._rel_pan_y,
                'moved': False,
            }
            self._rel_canvas.configure(cursor='fleur')
            self._rel_redraw_canvas()

    def _rel_on_motion(self, event):
        st = self._rel_drag_state
        if not st:
            return
        dx = event.x - st['start_sx']
        dy = event.y - st['start_sy']
        if not st['moved'] and (abs(dx) > 4 or abs(dy) > 4):
            st['moved'] = True
        if not st['moved']:
            return
        if st['mode'] == 'pan':
            self._rel_pan_x = st['orig_pan_x'] + dx
            self._rel_pan_y = st['orig_pan_y'] + dy
            self._rel_redraw_canvas()
        elif st['mode'] == 'node':
            z = self._rel_zoom or 1.0
            nid = st['node_id']
            self._rel_positions[nid] = (
                round(st['orig_wx'] + dx / z, 1),
                round(st['orig_wy'] + dy / z, 1),
            )
            self._rel_redraw_canvas()

    def _rel_on_release(self, _event):
        st = self._rel_drag_state
        self._rel_drag_state = None
        if hasattr(self, '_rel_canvas') and self._rel_canvas.winfo_exists():
            self._rel_canvas.configure(cursor='arrow')
        if st and st['mode'] == 'node' and st['moved']:
            nid = st['node_id']
            xy = self._rel_positions.get(nid)
            if xy:
                rstore.update_node_position(nid, xy[0], xy[1])
                self._rel_flash_saved()

    def _rel_on_pan_press(self, event):
        self._rel_drag_state = {
            'mode': 'pan',
            'start_sx': event.x,
            'start_sy': event.y,
            'orig_pan_x': self._rel_pan_x,
            'orig_pan_y': self._rel_pan_y,
            'moved': True,
        }
        self._rel_canvas.configure(cursor='fleur')

    def _rel_on_pan_motion(self, event):
        self._rel_on_motion(event)

    def _rel_on_pan_release(self, event):
        self._rel_on_release(event)

    def _rel_on_wheel(self, event):
        if not self._rel_tree:
            return 'break'
        factor = 1.12 if event.delta > 0 else 0.89
        self._rel_zoom_by(factor, anchor_xy=(event.x, event.y))
        return 'break'

    def _rel_on_double_click(self, event):
        if not self._rel_tree:
            return
        kind, obj_id = self._rel_hit_test(event.x, event.y)
        if kind == 'node':
            node = next((n for n in self._rel_tree['nodes'] if n['node_id'] == obj_id), None)
            if node:
                self._rel_open_node_file(node)
        elif kind == 'edge':
            edge = next((e for e in self._rel_tree['edges'] if e['edge_id'] == obj_id), None)
            if edge:
                self._relation_edit_edge_dialog(self._rel_tree['tree_id'], edge)

    def _rel_on_right_click(self, event):
        if not self._rel_tree:
            return
        kind, obj_id = self._rel_hit_test(event.x, event.y)
        menu = tk.Menu(self, tearoff=0, bg=BG_PANEL, fg=FG_PRIMARY,
                       activebackground=BG_SELECTED, activeforeground=ACCENT_MATRIX,
                       font=(TERM_FONT, 9), borderwidth=1, relief='solid')
        tid = self._rel_tree['tree_id']

        if kind == 'node':
            self._rel_selected_node = obj_id
            self._rel_selected_edge = None
            self._rel_redraw_canvas()
            self._rel_update_inspector()
            node = next((n for n in self._rel_tree['nodes'] if n['node_id'] == obj_id), None)
            if not node:
                return
            if node['exists']:
                menu.add_command(label=RLM + '📂 فتح الملف', command=lambda n=node: self._rel_open_node_file(n))
                menu.add_command(label=RLM + '📁 إظهار في متصفح المشروع', command=lambda n=node: self._rel_reveal_in_explorer(n))
            else:
                menu.add_command(label=RLM + '↻ تحديث مسار الملف المفقود...', command=lambda n=node: self._rel_relink_node(n))
            menu.add_separator()
            menu.add_command(label=RLM + '＋ إضافة ملف مرتبط بهذه العقدة',
                             command=lambda n=node: self._relation_add_linked_dialog(tid, anchor_node_id=n['node_id']))
            menu.add_command(label=RLM + '🔗 ربط بعقدة موجودة',
                             command=lambda n=node: self._relation_connect_nodes_dialog(tid, source_node_id=n['node_id']))
            if self._rel_tree.get('root_node_id') != node['node_id']:
                menu.add_command(label=RLM + '★ تعيين كجذر للشجرة', command=lambda n=node: self._rel_set_root(n['node_id']))
            menu.add_command(label=RLM + '✎ تعديل التسمية والملاحظة',
                             command=lambda n=node: self._relation_edit_node_dialog(tid, n))
            menu.add_separator()
            menu.add_command(label=RLM + '× حذف العقدة من الشجرة', command=lambda n=node: self._rel_delete_node(n))
        elif kind == 'edge':
            self._rel_selected_edge = obj_id
            self._rel_selected_node = None
            self._rel_redraw_canvas()
            self._rel_update_inspector()
            edge = next((e for e in self._rel_tree['edges'] if e['edge_id'] == obj_id), None)
            if not edge:
                return
            menu.add_command(label=RLM + '✎ تعديل نوع العلاقة والملاحظة',
                             command=lambda ed=edge: self._relation_edit_edge_dialog(tid, ed))
            menu.add_command(label=RLM + '⇄ عكس اتجاه السهم',
                             command=lambda ed=edge: self._rel_reverse_edge(ed['edge_id']))
            menu.add_separator()
            menu.add_command(label=RLM + '× حذف الرابط', command=lambda ed=edge: self._rel_delete_edge(ed['edge_id']))
        else:
            drop_xy = self._s2w(event.x, event.y)
            menu.add_command(label=RLM + '＋ إضافة ملف هنا',
                             command=lambda xy=drop_xy: self._relation_add_linked_dialog(tid, drop_xy=xy))
            menu.add_command(label=RLM + '🔗 ربط عقدتين', command=self._rel_action_connect_nodes)
            menu.add_separator()
            menu.add_command(label=RLM + '⊡ ملاءمة الشاشة', command=self._rel_fit_to_screen)
            menu.add_command(label=RLM + '↻ ترتيب تلقائي', command=self._rel_action_auto_layout)

        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _rel_on_delete_key(self, event=None):
        if not hasattr(self, '_rel_canvas') or not self._rel_canvas.winfo_exists():
            return
        if hasattr(self, '_is_typing_in_input') and self._is_typing_in_input(event):
            return
        if not self._rel_tree:
            return
        if self._rel_selected_node:
            node = next((n for n in self._rel_tree['nodes'] if n['node_id'] == self._rel_selected_node), None)
            if node:
                self._rel_delete_node(node)
        elif self._rel_selected_edge:
            self._rel_delete_edge(self._rel_selected_edge)

    def _rel_on_escape_key(self, _event=None):
        if not hasattr(self, '_rel_canvas') or not self._rel_canvas.winfo_exists():
            return
        if self._rel_selected_node or self._rel_selected_edge:
            self._rel_selected_node = None
            self._rel_selected_edge = None
            self._rel_redraw_canvas()
            self._rel_update_inspector()

    # -----------------------------------------------------------------------
    # أوامر إدارة الأشجار والعقد والروابط والملفات
    # -----------------------------------------------------------------------
    def _rel_open_node_file(self, node):
        resolved = Path(node.get('resolved_path') or node.get('file_path') or '')
        if not resolved.exists():
            ans = messagebox.askyesno(
                'الملف غير موجود في مساره',
                f"لم يتم العثور على الملف:\n{resolved}\n\n"
                f"ربما تم نقله أو حذفه من الجهاز.\nهل تريد تحديد مساره الجديد لتحديث العقدة؟",
                parent=self,
            )
            if ans:
                self._rel_relink_node(node)
            return
        try:
            if resolved.is_file() and resolved.suffix.lower() in ('.zip', '.rar', '.7z', '.tar', '.tgz', '.gz', '.bz2', '.xz') and hasattr(self, 'open_archive_viewer'):
                self.open_archive_viewer(resolved)
            else:
                os.startfile(str(resolved))
            if hasattr(self, 'log_activity'):
                self.log_activity('فتح ملف', f'من شجرة العلاقات: {resolved.name}', path=resolved)
        except OSError as err:
            messagebox.showerror('تعذر فتح الملف', str(err), parent=self)

    def _rel_reveal_in_explorer(self, node):
        resolved = Path(node.get('resolved_path') or node.get('file_path') or '')
        if not resolved.exists():
            return self._rel_open_node_file(node)
        try:
            resolved.relative_to(self.root.resolve())
            in_project = True
        except ValueError:
            in_project = False
        if in_project and hasattr(self, 'build_explorer'):
            self.current = resolved if resolved.is_dir() else resolved.parent
            self.mode = 'folder'
            self.build_explorer()
            if resolved.is_file() and hasattr(self, 'file_tree') and self.file_tree.winfo_exists():
                iid = str(resolved)
                def _sel():
                    if hasattr(self, 'file_tree') and self.file_tree.winfo_exists() and self.file_tree.exists(iid):
                        self.file_tree.selection_set(iid)
                        self.file_tree.focus(iid)
                        self.file_tree.see(iid)
                        if hasattr(self, 'on_tree_selection'):
                            self.on_tree_selection(self.file_tree)
                if hasattr(self, 'run_when_populate_rendered'):
                    self.run_when_populate_rendered(_sel)
                else:
                    self.after(120, _sel)
        else:
            # ملف خارج مجلد المشروع -> فتح مجلده في Windows Explorer
            try:
                if resolved.is_file():
                    subprocess.Popen(['explorer', '/select,', str(resolved)])
                else:
                    os.startfile(str(resolved))
            except OSError as err:
                messagebox.showerror('تعذر فتح المسار', str(err), parent=self)

    def _rel_relink_node(self, node):
        chosen = filedialog.askopenfilename(
            parent=self,
            initialdir=str(self.root) if self.root and self.root.is_dir() else None,
            title='اختر الموقع الجديد للملف',
        )
        if not chosen:
            return
        rstore.relink_node_file(node['node_id'], chosen)
        self._rel_load_tree(self._rel_tree_id, keep_selection=True)
        self._rel_flash_saved(tr('✓ تم تحديث مسار الملف'))

    def _rel_set_root(self, node_id):
        if not self._rel_tree_id:
            return
        rstore.set_root_node(self._rel_tree_id, node_id)
        self._rel_load_tree(self._rel_tree_id, keep_selection=True)
        self._rel_flash_saved(tr('✓ تم تعيين الجذر الجديد'))

    def _rel_delete_node(self, node):
        if not self._rel_tree_id:
            return
        if not messagebox.askyesno(
            'حذف عقدة',
            f"حذف العقدة «{node['name']}» وجميع الروابط المتصلة بها داخل هذه الشجرة فقط؟\n(لن يُحذف الملف من الجهاز)",
            parent=self,
        ):
            return
        rstore.delete_node(self._rel_tree_id, node['node_id'])
        self._rel_selected_node = None
        self._rel_load_tree(self._rel_tree_id)
        self._rel_flash_saved()

    def _rel_reverse_edge(self, edge_id):
        rstore.update_edge(edge_id, reverse=True)
        self._rel_load_tree(self._rel_tree_id, keep_selection=True)
        self._rel_flash_saved(tr('✓ تم عكس اتجاه الرابط'))

    def _rel_delete_edge(self, edge_id):
        if not messagebox.askyesno('حذف رابط', 'حذف هذا الرابط من الشجرة؟', parent=self):
            return
        rstore.delete_edge(edge_id)
        self._rel_selected_edge = None
        self._rel_load_tree(self._rel_tree_id)
        self._rel_flash_saved()

    def _rel_rename_tree(self, tree_id):
        tree = rstore.get_tree(tree_id)
        if not tree:
            return
        win = tk.Toplevel(self)
        win.title('إعادة تسمية الشجرة')
        win.transient(self)
        win.resizable(False, False)
        win.configure(bg=BG_VOID)

        tk.Label(win, text=RLM + 'اسم الشجرة:', bg=BG_VOID, fg=FG_PRIMARY, font=(TERM_FONT, 9, 'bold')).pack(anchor='e', padx=16, pady=(14, 3))
        name_var = tk.StringVar(value=tree['name'])
        name_var._rasd_no_translate = True
        ne = tk.Entry(win, textvariable=name_var, width=36, bg=BG_PANEL, fg=FG_PRIMARY,
                      insertbackground=ACCENT_MATRIX, relief='solid', borderwidth=1, font=(TERM_FONT, 10), justify='right')
        ne._rasd_no_translate = True
        ne.pack(padx=16, ipady=4)

        tk.Label(win, text=RLM + 'وصف مختصر (اختياري):', bg=BG_VOID, fg=FG_MUTED, font=(TERM_FONT, 9)).pack(anchor='e', padx=16, pady=(10, 3))
        desc_var = tk.StringVar(value=tree.get('description', ''))
        desc_var._rasd_no_translate = True
        de = tk.Entry(win, textvariable=desc_var, width=36, bg=BG_PANEL, fg=FG_PRIMARY,
                      insertbackground=ACCENT_MATRIX, relief='solid', borderwidth=1, font=(TERM_FONT, 9), justify='right')
        de._rasd_no_translate = True
        de.pack(padx=16, ipady=4)

        def _save():
            nm = name_var.get().strip()
            if not nm:
                messagebox.showwarning('تنبيه', 'اكتب اسمًا للشجرة.', parent=win)
                return
            rstore.rename_tree(tree_id, nm, description=desc_var.get().strip())
            win.destroy()
            self._rel_load_tree(self._rel_tree_id, keep_selection=True)
            self._rel_flash_saved()

        btns = tk.Frame(win, bg=BG_VOID)
        btns.pack(fill='x', padx=16, pady=14)
        tk.Button(btns, text=RLM + '✓ حفظ', command=_save, bg=BG_HEADER, fg=ACCENT_MATRIX,
                  activebackground=ACCENT_MATRIX, activeforeground=BG_VOID, relief='solid', borderwidth=1,
                  font=(TERM_FONT, 9, 'bold'), padx=14, pady=4, cursor='hand2').pack(side='left')
        ttk.Button(btns, text=RLM + 'إلغاء', command=win.destroy).pack(side='right')
        ne.bind('<Return>', lambda _e: _save())
        ne.focus_set()
        self._rel_center_dialog(win)
        win.grab_set()

    def _rel_delete_tree(self, tree_id, name):
        if not messagebox.askyesno(
            'حذف الشجرة',
            f"حذف الشجرة «{name}» بالكامل؟\n(لن تُحذف أي ملفات من الجهاز — سيتم حذف مخطط العلاقات فقط)",
            parent=self,
        ):
            return
        rstore.delete_tree(tree_id)
        if self._rel_tree_id == tree_id:
            remaining = rstore.list_trees(self._rel_project)
            self._rel_load_tree(remaining[0]['tree_id'] if remaining else None, fit=True)
        else:
            self._rel_refresh_sidebar()
        self._rel_flash_saved()

    def _rel_set_layout_mode(self, mode):
        if not self._rel_tree_id:
            return
        if self._rel_tree_id == '__all__':
            self._rel_all_layout_mode = mode if mode in ('horizontal', 'vertical') else 'horizontal'
            self._rel_load_tree('__all__', fit=True, keep_selection=True)
            return
        rstore.set_tree_layout_mode(self._rel_tree_id, mode)
        rstore.clear_positions(self._rel_tree_id)
        self._rel_load_tree(self._rel_tree_id, fit=True, keep_selection=True)
        self._rel_flash_saved()

    def _rel_action_auto_layout(self):
        if not self._rel_tree_id:
            return
        if self._rel_tree_id == '__all__':
            self._rel_load_tree('__all__', fit=True, keep_selection=True)
            return
        rstore.clear_positions(self._rel_tree_id)
        self._rel_load_tree(self._rel_tree_id, fit=True, keep_selection=True)
        self._rel_flash_saved(tr('✓ تم إعادة الترتيب التلقائي'))

    def _rel_action_add_node(self):
        if not self._rel_tree_id:
            return
        self._relation_add_linked_dialog(self._rel_tree_id, anchor_node_id=self._rel_selected_node)

    def _rel_action_connect_nodes(self):
        if not self._rel_tree_id:
            return
        self._relation_connect_nodes_dialog(self._rel_tree_id, source_node_id=self._rel_selected_node)

    def _rel_export_png(self):
        if not self._rel_tree:
            return
        safe_name = re.sub(r'[<>:"/\\|?*]', '_', self._rel_tree['name']).strip() or 'relation_tree'
        out = filedialog.asksaveasfilename(
            parent=self,
            title='تصدير الشجرة كصورة PNG',
            defaultextension='.png',
            initialfile=f'{safe_name}.png',
            filetypes=[('PNG Image', '*.png')],
        )
        if not out:
            return
        try:
            rlayout.export_tree_png(self._rel_tree, self._rel_positions, out, palette=_current_palette())
            messagebox.showinfo('تم التصدير', f'تم حفظ صورة الشجرة بنجاح:\n{out}', parent=self)
        except Exception as err:
            messagebox.showerror('خطأ في التصدير', str(err), parent=self)

    def _rel_export_json(self):
        if not self._rel_tree:
            return
        safe_name = re.sub(r'[<>:"/\\|?*]', '_', self._rel_tree['name']).strip() or 'relation_tree'
        out = filedialog.asksaveasfilename(
            parent=self,
            title='تصدير بيانات الشجرة (JSON)',
            defaultextension='.json',
            initialfile=f'{safe_name}.json',
            filetypes=[('JSON File', '*.json')],
        )
        if not out:
            return
        try:
            rstore.export_tree_json(self._rel_tree['tree_id'], out)
            messagebox.showinfo('تم التصدير', f'تم حفظ ملف بيانات الشجرة بنجاح:\n{out}', parent=self)
        except Exception as err:
            messagebox.showerror('خطأ في التصدير', str(err), parent=self)

    def _rel_import_json(self):
        chosen = filedialog.askopenfilename(
            parent=self,
            title='استيراد شجرة علاقات (JSON)',
            filetypes=[('JSON File', '*.json')],
        )
        if not chosen:
            return
        try:
            tid = rstore.import_tree_json(self._rel_project, chosen, preserve_ids=False)
            self._rel_load_tree(tid, fit=True)
            self._rel_flash_saved(tr('✓ تم استيراد الشجرة'))
        except Exception as err:
            messagebox.showerror('خطأ في الاستيراد', str(err), parent=self)

    def _rel_import_legacy(self):
        ids = rstore.import_from_legacy_links(self._rel_project)
        if not ids:
            messagebox.showinfo('استيراد الروابط', 'لا توجد روابط ملفات سابقة في هذا المشروع لاستيرادها.', parent=self)
            return
        self._rel_load_tree(ids[0], fit=True)
        messagebox.showinfo('تم الاستيراد', f'تم تحويل الروابط السابقة إلى {len(ids)} شجرة علاقات مستقلة.', parent=self)

    # -----------------------------------------------------------------------
    # حوارات الإنشاء والتعديل (New Tree / Add Linked / Connect / Edit Edge / Edit Node)
    # -----------------------------------------------------------------------
    def _rel_center_dialog(self, win):
        win.update_idletasks()
        x = self.winfo_rootx() + max(20, (self.winfo_width() - win.winfo_reqwidth()) // 2)
        y = self.winfo_rooty() + max(20, (self.winfo_height() - win.winfo_reqheight()) // 2)
        win.geometry(f'+{x}+{y}')

    def _relation_new_tree_dialog(self, initial_root=None):
        win = tk.Toplevel(self)
        win.title('إنشاء شجرة ملفات مرتبطة جديدة')
        win.transient(self)
        win.resizable(False, False)
        win.configure(bg=BG_VOID)

        tk.Label(win, text=RLM + '🕸 إنشاء شجرة علاقات جديدة', bg=BG_VOID, fg=ACCENT_MATRIX,
                 font=(TERM_FONT, 12, 'bold')).pack(anchor='e', padx=16, pady=(14, 2))
        tk.Label(win, text=RLM + 'اختر الملف الجذري وأضف الملفات المرتبطة به ونوع العلاقة بينها.',
                 bg=BG_VOID, fg=FG_MUTED, font=(TERM_FONT, 9)).pack(anchor='e', padx=16, pady=(0, 10))

        form = tk.Frame(win, bg=BG_PANEL, highlightbackground=BORDER_DIM, highlightthickness=1)
        form.pack(fill='x', padx=16, pady=4)
        form.grid_columnconfigure(0, weight=1)

        # اسم الشجرة
        tk.Label(form, text=RLM + 'اسم الشجرة:', bg=BG_PANEL, fg=FG_PRIMARY, font=(TERM_FONT, 9, 'bold')).grid(row=0, column=1, sticky='e', padx=10, pady=(10, 4))
        name_var = tk.StringVar(value=(f'شجرة {Path(initial_root).stem}' if initial_root else ''))
        name_var._rasd_no_translate = True
        name_ent = tk.Entry(form, textvariable=name_var, width=38, bg=BG_VOID, fg=FG_PRIMARY,
                            insertbackground=ACCENT_MATRIX, relief='solid', borderwidth=1, font=(TERM_FONT, 10), justify='right')
        name_ent._rasd_no_translate = True
        name_ent.grid(row=0, column=0, sticky='ew', padx=(10, 4), pady=(10, 4), ipady=4)

        # الوصف
        tk.Label(form, text=RLM + 'الوصف (اختياري):', bg=BG_PANEL, fg=FG_MUTED, font=(TERM_FONT, 9)).grid(row=1, column=1, sticky='e', padx=10, pady=4)
        desc_var = tk.StringVar()
        desc_var._rasd_no_translate = True
        desc_ent = tk.Entry(form, textvariable=desc_var, width=38, bg=BG_VOID, fg=FG_PRIMARY,
                            insertbackground=ACCENT_MATRIX, relief='solid', borderwidth=1, font=(TERM_FONT, 9), justify='right')
        desc_ent._rasd_no_translate = True
        desc_ent.grid(row=1, column=0, sticky='ew', padx=(10, 4), pady=4, ipady=3)

        # الملف الجذري
        tk.Label(form, text=RLM + 'الملف الجذري (Root):', bg=BG_PANEL, fg=ACCENT_AMBER, font=(TERM_FONT, 9, 'bold')).grid(row=2, column=1, sticky='e', padx=10, pady=(6, 10))
        root_row = tk.Frame(form, bg=BG_PANEL)
        root_row.grid(row=2, column=0, sticky='ew', padx=(10, 4), pady=(6, 10))
        root_var = tk.StringVar(value=str(initial_root or ''))
        root_var._rasd_no_translate = True
        root_ent = tk.Entry(root_row, textvariable=root_var, bg=BG_VOID, fg=ACCENT_CYAN,
                            relief='solid', borderwidth=1, font=(TERM_FONT, 9), state='readonly',
                            readonlybackground=BG_VOID, justify='right')
        root_ent._rasd_no_translate = True
        root_ent.pack(side='right', fill='x', expand=True, ipady=4)

        def _pick_root():
            if hasattr(self, 'pick_project_files_dialog'):
                chosen = self.pick_project_files_dialog(
                    parent=win,
                    initial_dir=Path(root_var.get()).parent if root_var.get() else self.root,
                    multiple=False,
                    title='اختر الملف الجذري للشجرة',
                )
            else:
                chosen = filedialog.askopenfilename(
                    parent=win,
                    initialdir=str(self.root) if self.root and self.root.is_dir() else None,
                    title='اختر الملف الجذري للشجرة',
                )
            if chosen:
                root_var.set(chosen)
                if not name_var.get().strip():
                    name_var.set(f'شجرة {Path(chosen).stem}')

        tk.Button(root_row, text=RLM + '📂 اختيار...', command=_pick_root, bg=BG_HEADER, fg=ACCENT_AMBER,
                  relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'), padx=9, pady=3, cursor='hand2').pack(side='left', padx=(0, 6))

        # ملفات مرتبطة مبدئية
        rel_box = tk.Frame(win, bg=BG_PANEL, highlightbackground=BORDER_DIM, highlightthickness=1)
        rel_box.pack(fill='both', expand=True, padx=16, pady=(8, 4))

        ctrl = tk.Frame(rel_box, bg=BG_HEADER)
        ctrl.pack(fill='x', padx=1, pady=1)
        tk.Label(ctrl, text=RLM + 'ملفات مرتبطة مبدئية (اختياري):', bg=BG_HEADER, fg=ACCENT_CYAN,
                 font=(TERM_FONT, 9, 'bold')).pack(side='right', padx=8, pady=6)

        rel_type_var = tk.StringVar(value=rstore.DEFAULT_RELATION)
        rel_combo = ttk.Combobox(ctrl, textvariable=rel_type_var, values=rstore.RELATION_TYPES,
                                 width=13, justify='right', style='Office.TCombobox')
        rel_combo.pack(side='left', padx=4, pady=4)

        dir_var = tk.StringVar(value='out')
        dir_btn_txt = tk.StringVar(value='من الجذر ← الملف')

        def _toggle_dir():
            if dir_var.get() == 'out':
                dir_var.set('in')
                dir_btn_txt.set('من الملف ← الجذر')
            else:
                dir_var.set('out')
                dir_btn_txt.set('من الجذر ← الملف')

        tk.Button(ctrl, textvariable=dir_btn_txt, command=_toggle_dir, bg=BG_VOID, fg=FG_PRIMARY,
                  relief='solid', borderwidth=1, font=(TERM_FONT, 8), padx=6, pady=2, cursor='hand2').pack(side='left', padx=3)

        linked_items = []
        lv = ttk.Treeview(rel_box, columns=('file', 'rel', 'dir'), show='headings', height=5)
        lv.heading('file', text='الملف')
        lv.heading('rel', text='العلاقة')
        lv.heading('dir', text='الاتجاه')
        lv.column('file', width=240, anchor='e')
        lv.column('rel', width=110, anchor='center')
        lv.column('dir', width=120, anchor='center')
        lv.pack(fill='both', expand=True, padx=6, pady=6)

        def _add_linked_files():
            if hasattr(self, 'pick_project_files_dialog'):
                chosen = self.pick_project_files_dialog(
                    parent=win,
                    initial_dir=Path(root_var.get()).parent if root_var.get() else self.root,
                    multiple=True,
                    title='اختر الملفات المرتبطة',
                )
            else:
                chosen = filedialog.askopenfilenames(
                    parent=win,
                    initialdir=str(self.root) if self.root and self.root.is_dir() else None,
                    title='اختر الملفات المرتبطة',
                )
            if not chosen:
                return
            rtype = _canonical_relation_type(rel_type_var.get())
            direction = dir_var.get()
            for p in chosen:
                if root_var.get() and os.path.normcase(str(Path(p).resolve())) == os.path.normcase(str(Path(root_var.get()).resolve())):
                    continue
                item = {'file_path': p, 'relation_type': rtype, 'direction': direction}
                linked_items.append(item)
                d_lbl = tr('من الجذر ← الملف') if direction == 'out' else tr('من الملف ← الجذر')
                lv.insert('', 'end', values=(Path(p).name, _display_relation_type(rtype), d_lbl))

        def _remove_selected():
            sel = lv.selection()
            if not sel:
                return
            idxs = sorted((lv.index(i) for i in sel), reverse=True)
            for idx in idxs:
                if 0 <= idx < len(linked_items):
                    linked_items.pop(idx)
            for i in sel:
                lv.delete(i)

        sub_btns = tk.Frame(rel_box, bg=BG_PANEL)
        sub_btns.pack(fill='x', padx=6, pady=(0, 6))
        tk.Button(sub_btns, text=RLM + '＋ إضافة ملفات...', command=_add_linked_files,
                  bg=BG_HEADER, fg=ACCENT_MATRIX, relief='solid', borderwidth=1,
                  font=(TERM_FONT, 8, 'bold'), padx=10, pady=3, cursor='hand2').pack(side='right')
        tk.Button(sub_btns, text=RLM + '− إزالة المحدد', command=_remove_selected,
                  bg=BG_VOID, fg=ACCENT_DANGER, relief='solid', borderwidth=1,
                  font=(TERM_FONT, 8), padx=8, pady=3, cursor='hand2').pack(side='left')

        def _create():
            root_path = root_var.get().strip()
            if not root_path:
                messagebox.showwarning('تنبيه', 'اختر الملف الجذري أولًا.', parent=win)
                return
            tname = name_var.get().strip() or f'شجرة {Path(root_path).stem}'
            try:
                tid = rstore.create_tree(
                    self._rel_project,
                    tname,
                    root_file_path=root_path,
                    description=desc_var.get().strip(),
                    linked_items=linked_items,
                )
            except Exception as err:
                messagebox.showerror('خطأ', str(err), parent=win)
                return
            win.destroy()
            self._rel_load_tree(tid, fit=True)
            self._rel_flash_saved(tr('✓ تم إنشاء الشجرة'))

        foot = tk.Frame(win, bg=BG_VOID)
        foot.pack(fill='x', padx=16, pady=12)
        tk.Button(foot, text=RLM + '✓ إنشاء الشجرة', command=_create, bg=BG_HEADER, fg=ACCENT_MATRIX,
                  activebackground=ACCENT_MATRIX, activeforeground=BG_VOID, relief='solid', borderwidth=1,
                  font=(TERM_FONT, 10, 'bold'), padx=16, pady=5, cursor='hand2').pack(side='left')
        ttk.Button(foot, text=RLM + 'إلغاء', command=win.destroy).pack(side='right')
        self._rel_center_dialog(win)
        win.grab_set()

    def _relation_add_linked_dialog(self, tree_id, anchor_node_id=None, drop_xy=None):
        tree = rstore.get_tree(tree_id)
        if not tree:
            return
        nodes = tree['nodes']

        win = tk.Toplevel(self)
        win.title('إضافة ملف إلى الشجرة')
        win.transient(self)
        win.resizable(False, False)
        win.configure(bg=BG_VOID)

        tk.Label(win, text=RLM + '＋ إضافة ملف / عقدة للشجرة', bg=BG_VOID, fg=ACCENT_MATRIX,
                 font=(TERM_FONT, 11, 'bold')).pack(anchor='e', padx=16, pady=(14, 6))

        box = tk.Frame(win, bg=BG_PANEL, highlightbackground=BORDER_DIM, highlightthickness=1)
        box.pack(fill='x', padx=16, pady=4)
        box.grid_columnconfigure(0, weight=1)

        chosen_files = []
        files_var = tk.StringVar(value='')
        files_var._rasd_no_translate = True

        tk.Label(box, text=RLM + 'الملفات:', bg=BG_PANEL, fg=FG_PRIMARY, font=(TERM_FONT, 9, 'bold')).grid(row=0, column=1, sticky='e', padx=10, pady=8)
        frow = tk.Frame(box, bg=BG_PANEL)
        frow.grid(row=0, column=0, sticky='ew', padx=(10, 4), pady=8)
        fent = tk.Entry(frow, textvariable=files_var, width=32, bg=BG_VOID, fg=ACCENT_CYAN,
                        relief='solid', borderwidth=1, font=(TERM_FONT, 9), state='readonly',
                        readonlybackground=BG_VOID, justify='right')
        fent._rasd_no_translate = True
        fent.pack(side='right', fill='x', expand=True, ipady=4)

        def _pick_files():
            if hasattr(self, 'pick_project_files_dialog'):
                start_dir = self.root
                if anchor_node_id:
                    anch = next((n for n in nodes if n['node_id'] == anchor_node_id), None)
                    if anch and anch.get('resolved_path'):
                        start_dir = Path(anch['resolved_path']).parent
                res = self.pick_project_files_dialog(
                    parent=win,
                    initial_dir=start_dir,
                    multiple=True,
                    title='اختر ملفًا أو أكثر',
                )
            else:
                res = filedialog.askopenfilenames(
                    parent=win,
                    initialdir=str(self.root) if self.root and self.root.is_dir() else None,
                    title='اختر ملفًا أو أكثر',
                )
            if res:
                chosen_files[:] = list(res)
                files_var.set(', '.join(Path(p).name for p in chosen_files))

        tk.Button(frow, text=RLM + '📂 اختيار...', command=_pick_files, bg=BG_HEADER, fg=ACCENT_MATRIX,
                  relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'), padx=8, pady=3, cursor='hand2').pack(side='left', padx=(0, 6))

        # الربط التلقائي بعقدة قائمة
        node_choices = [(None, tr('— بدون ربط تلقائي —'))] + [(n['node_id'], n['name']) for n in nodes]
        default_idx = 0
        if anchor_node_id:
            for i, (nid, _) in enumerate(node_choices):
                if nid == anchor_node_id:
                    default_idx = i
                    break
        elif tree.get('root_node_id') and drop_xy is None:
            for i, (nid, _) in enumerate(node_choices):
                if nid == tree['root_node_id']:
                    default_idx = i
                    break

        tk.Label(box, text=RLM + 'ربط مع العقدة:', bg=BG_PANEL, fg=FG_PRIMARY, font=(TERM_FONT, 9)).grid(row=1, column=1, sticky='e', padx=10, pady=5)
        anchor_var = tk.StringVar(value=node_choices[default_idx][1])
        anchor_var._rasd_no_translate = True
        anchor_combo = ttk.Combobox(box, textvariable=anchor_var, values=[lbl for _, lbl in node_choices],
                                    state='readonly', width=32, justify='right', style='Office.TCombobox')
        anchor_combo._rasd_no_translate = True
        anchor_combo.current(default_idx)
        anchor_combo.grid(row=1, column=0, sticky='ew', padx=(10, 4), pady=5)

        tk.Label(box, text=RLM + 'نوع العلاقة:', bg=BG_PANEL, fg=FG_PRIMARY, font=(TERM_FONT, 9)).grid(row=2, column=1, sticky='e', padx=10, pady=5)
        rel_var = tk.StringVar(value=rstore.DEFAULT_RELATION)
        rel_combo = ttk.Combobox(box, textvariable=rel_var, values=rstore.RELATION_TYPES,
                                 width=32, justify='right', style='Office.TCombobox')
        rel_combo.grid(row=2, column=0, sticky='ew', padx=(10, 4), pady=5)

        tk.Label(box, text=RLM + 'اتجاه العلاقة:', bg=BG_PANEL, fg=FG_PRIMARY, font=(TERM_FONT, 9)).grid(row=3, column=1, sticky='e', padx=10, pady=5)
        dir_var = tk.StringVar(value='out')
        dir_frame = tk.Frame(box, bg=BG_PANEL)
        dir_frame.grid(row=3, column=0, sticky='e', padx=(10, 4), pady=5)
        tk.Radiobutton(dir_frame, text=RLM + 'من العقدة ← الملف الجديد', variable=dir_var, value='out',
                       bg=BG_PANEL, fg=FG_PRIMARY, selectcolor=BG_VOID, activebackground=BG_PANEL,
                       font=(TERM_FONT, 8)).pack(side='right', padx=4)
        tk.Radiobutton(dir_frame, text=RLM + 'من الملف الجديد ← العقدة', variable=dir_var, value='in',
                       bg=BG_PANEL, fg=FG_PRIMARY, selectcolor=BG_VOID, activebackground=BG_PANEL,
                       font=(TERM_FONT, 8)).pack(side='right', padx=4)

        tk.Label(box, text=RLM + 'ملاحظة (اختياري):', bg=BG_PANEL, fg=FG_MUTED, font=(TERM_FONT, 9)).grid(row=4, column=1, sticky='e', padx=10, pady=(5, 10))
        note_var = tk.StringVar()
        note_var._rasd_no_translate = True
        ne = tk.Entry(box, textvariable=note_var, bg=BG_VOID, fg=FG_PRIMARY,
                      insertbackground=ACCENT_MATRIX, relief='solid', borderwidth=1, font=(TERM_FONT, 9), justify='right')
        ne._rasd_no_translate = True
        ne.grid(row=4, column=0, sticky='ew', padx=(10, 4), pady=(5, 10), ipady=3)

        def _commit():
            if not chosen_files:
                messagebox.showwarning('تنبيه', 'اختر ملفًا واحدًا على الأقل.', parent=win)
                return
            sel_idx = anchor_combo.current()
            target_anchor = node_choices[sel_idx][0] if 0 <= sel_idx < len(node_choices) else None
            rtype = _canonical_relation_type(rel_var.get())
            direction = dir_var.get()
            note = note_var.get().strip()

            last_nid = None
            for i, fpath in enumerate(chosen_files):
                x_val = drop_xy[0] if drop_xy else None
                y_val = (drop_xy[1] + i * (rlayout.NODE_H + 28)) if drop_xy else None
                nid = rstore.add_node(tree_id, fpath, x=x_val, y=y_val)
                last_nid = nid
                if target_anchor and target_anchor != nid:
                    src, dst = (target_anchor, nid) if direction == 'out' else (nid, target_anchor)
                    rstore.add_edge(tree_id, src, dst, relation_type=rtype, note=note)

            win.destroy()
            self._rel_selected_node = last_nid
            self._rel_load_tree(tree_id, keep_selection=True)
            self._rel_flash_saved(tr('✓ تمت إضافة الملفات'))

        foot = tk.Frame(win, bg=BG_VOID)
        foot.pack(fill='x', padx=16, pady=12)
        tk.Button(foot, text=RLM + '✓ إضافة', command=_commit, bg=BG_HEADER, fg=ACCENT_MATRIX,
                  activebackground=ACCENT_MATRIX, activeforeground=BG_VOID, relief='solid', borderwidth=1,
                  font=(TERM_FONT, 9, 'bold'), padx=16, pady=4, cursor='hand2').pack(side='left')
        ttk.Button(foot, text=RLM + 'إلغاء', command=win.destroy).pack(side='right')
        self._rel_center_dialog(win)
        win.grab_set()

    def _relation_connect_nodes_dialog(self, tree_id, source_node_id=None):
        tree = rstore.get_tree(tree_id)
        if not tree or len(tree['nodes']) < 2:
            messagebox.showinfo('ربط عقدتين', 'يجب أن تحتوي الشجرة على عقدتين على الأقل لإنشاء رابط بينهما.', parent=self)
            return
        nodes = tree['nodes']
        labels = [f"{n['name']}" for n in nodes]

        win = tk.Toplevel(self)
        win.title('ربط عقدتين')
        win.transient(self)
        win.resizable(False, False)
        win.configure(bg=BG_VOID)

        tk.Label(win, text=RLM + '🔗 إضافة رابط بين عقدتين', bg=BG_VOID, fg=ACCENT_CYAN,
                 font=(TERM_FONT, 11, 'bold')).pack(anchor='e', padx=16, pady=(14, 6))

        box = tk.Frame(win, bg=BG_PANEL, highlightbackground=BORDER_DIM, highlightthickness=1)
        box.pack(fill='x', padx=16, pady=4)
        box.grid_columnconfigure(0, weight=1)

        src_idx = 0
        if source_node_id:
            for i, n in enumerate(nodes):
                if n['node_id'] == source_node_id:
                    src_idx = i
                    break
        dst_idx = 1 if src_idx == 0 else 0

        tk.Label(box, text=RLM + 'من العقدة (المصدر):', bg=BG_PANEL, fg=FG_PRIMARY, font=(TERM_FONT, 9, 'bold')).grid(row=0, column=1, sticky='e', padx=10, pady=7)
        src_var = tk.StringVar(value=labels[src_idx])
        src_var._rasd_no_translate = True
        src_cb = ttk.Combobox(box, textvariable=src_var, values=labels, state='readonly', width=34, justify='right', style='Office.TCombobox')
        src_cb._rasd_no_translate = True
        src_cb.current(src_idx)
        src_cb.grid(row=0, column=0, sticky='ew', padx=(10, 4), pady=7)

        tk.Label(box, text=RLM + 'إلى العقدة (الهدف):', bg=BG_PANEL, fg=FG_PRIMARY, font=(TERM_FONT, 9, 'bold')).grid(row=1, column=1, sticky='e', padx=10, pady=7)
        dst_var = tk.StringVar(value=labels[dst_idx])
        dst_var._rasd_no_translate = True
        dst_cb = ttk.Combobox(box, textvariable=dst_var, values=labels, state='readonly', width=34, justify='right', style='Office.TCombobox')
        dst_cb._rasd_no_translate = True
        dst_cb.current(dst_idx)
        dst_cb.grid(row=1, column=0, sticky='ew', padx=(10, 4), pady=7)

        tk.Label(box, text=RLM + 'نوع العلاقة:', bg=BG_PANEL, fg=FG_PRIMARY, font=(TERM_FONT, 9)).grid(row=2, column=1, sticky='e', padx=10, pady=7)
        rel_var = tk.StringVar(value=rstore.DEFAULT_RELATION)
        rel_cb = ttk.Combobox(box, textvariable=rel_var, values=rstore.RELATION_TYPES, width=34, justify='right', style='Office.TCombobox')
        rel_cb.grid(row=2, column=0, sticky='ew', padx=(10, 4), pady=7)

        tk.Label(box, text=RLM + 'ملاحظة (اختياري):', bg=BG_PANEL, fg=FG_MUTED, font=(TERM_FONT, 9)).grid(row=3, column=1, sticky='e', padx=10, pady=(7, 10))
        note_var = tk.StringVar()
        note_var._rasd_no_translate = True
        ne = tk.Entry(box, textvariable=note_var, bg=BG_VOID, fg=FG_PRIMARY,
                      insertbackground=ACCENT_MATRIX, relief='solid', borderwidth=1, font=(TERM_FONT, 9), justify='right')
        ne._rasd_no_translate = True
        ne.grid(row=3, column=0, sticky='ew', padx=(10, 4), pady=(7, 10), ipady=3)

        def _commit():
            si, di = src_cb.current(), dst_cb.current()
            if si < 0 or di < 0 or si == di:
                messagebox.showwarning('تنبيه', 'اختر عقدتين مختلفتين للربط بينهما.', parent=win)
                return
            rtype = _canonical_relation_type(rel_var.get())
            eid = rstore.add_edge(tree_id, nodes[si]['node_id'], nodes[di]['node_id'],
                                  relation_type=rtype, note=note_var.get().strip())
            win.destroy()
            self._rel_selected_edge = eid
            self._rel_selected_node = None
            self._rel_load_tree(tree_id, keep_selection=True)
            self._rel_flash_saved(tr('✓ تم إنشاء الرابط'))

        foot = tk.Frame(win, bg=BG_VOID)
        foot.pack(fill='x', padx=16, pady=12)
        tk.Button(foot, text=RLM + '✓ ربط', command=_commit, bg=BG_HEADER, fg=ACCENT_MATRIX,
                  activebackground=ACCENT_MATRIX, activeforeground=BG_VOID, relief='solid', borderwidth=1,
                  font=(TERM_FONT, 9, 'bold'), padx=16, pady=4, cursor='hand2').pack(side='left')
        ttk.Button(foot, text=RLM + 'إلغاء', command=win.destroy).pack(side='right')
        self._rel_center_dialog(win)
        win.grab_set()

    def _relation_edit_edge_dialog(self, tree_id, edge):
        tree = rstore.get_tree(tree_id)
        if not tree:
            return
        nmap = {n['node_id']: n['name'] for n in tree['nodes']}
        s_name = nmap.get(edge['source_id'], '?')
        t_name = nmap.get(edge['target_id'], '?')

        win = tk.Toplevel(self)
        win.title('تعديل العلاقة')
        win.transient(self)
        win.resizable(False, False)
        win.configure(bg=BG_VOID)

        tk.Label(win, text=RLM + '✎ تعديل الرابط والعلاقة', bg=BG_VOID, fg=ACCENT_MATRIX,
                 font=(TERM_FONT, 11, 'bold')).pack(anchor='e', padx=16, pady=(14, 4))
        pair_lbl = tk.Label(win, text=f'{s_name}  ──▶  {t_name}', bg=BG_VOID, fg=ACCENT_CYAN,
                            font=(TERM_FONT, 9, 'bold'))
        pair_lbl._rasd_no_translate = True
        pair_lbl.pack(anchor='e', padx=16, pady=(0, 8))

        box = tk.Frame(win, bg=BG_PANEL, highlightbackground=BORDER_DIM, highlightthickness=1)
        box.pack(fill='x', padx=16, pady=4)
        box.grid_columnconfigure(0, weight=1)

        tk.Label(box, text=RLM + 'نوع العلاقة:', bg=BG_PANEL, fg=FG_PRIMARY, font=(TERM_FONT, 9, 'bold')).grid(row=0, column=1, sticky='e', padx=10, pady=8)
        rel_var = tk.StringVar(value=edge.get('relation_type', rstore.DEFAULT_RELATION))
        rel_cb = ttk.Combobox(box, textvariable=rel_var, values=rstore.RELATION_TYPES, width=30, justify='right', style='Office.TCombobox')
        rel_cb.grid(row=0, column=0, sticky='ew', padx=(10, 4), pady=8)

        tk.Label(box, text=RLM + 'ملاحظة:', bg=BG_PANEL, fg=FG_MUTED, font=(TERM_FONT, 9)).grid(row=1, column=1, sticky='e', padx=10, pady=6)
        note_var = tk.StringVar(value=edge.get('note', ''))
        note_var._rasd_no_translate = True
        ne = tk.Entry(box, textvariable=note_var, bg=BG_VOID, fg=FG_PRIMARY,
                      insertbackground=ACCENT_MATRIX, relief='solid', borderwidth=1, font=(TERM_FONT, 9), justify='right')
        ne._rasd_no_translate = True
        ne.grid(row=1, column=0, sticky='ew', padx=(10, 4), pady=6, ipady=3)

        rev_var = tk.BooleanVar(value=False)
        tk.Checkbutton(box, text=RLM + '⇄ عكس اتجاه السهم', variable=rev_var, bg=BG_PANEL, fg=ACCENT_AMBER,
                       selectcolor=BG_VOID, activebackground=BG_PANEL, font=(TERM_FONT, 9)).grid(row=2, column=0, columnspan=2, sticky='e', padx=10, pady=(4, 10))

        def _save():
            rtype = _canonical_relation_type(rel_var.get())
            rstore.update_edge(edge['edge_id'], relation_type=rtype, note=note_var.get().strip(), reverse=rev_var.get())
            win.destroy()
            self._rel_load_tree(tree_id, keep_selection=True)
            self._rel_flash_saved()

        def _del():
            win.destroy()
            self._rel_delete_edge(edge['edge_id'])

        foot = tk.Frame(win, bg=BG_VOID)
        foot.pack(fill='x', padx=16, pady=12)
        tk.Button(foot, text=RLM + '✓ حفظ', command=_save, bg=BG_HEADER, fg=ACCENT_MATRIX,
                  activebackground=ACCENT_MATRIX, activeforeground=BG_VOID, relief='solid', borderwidth=1,
                  font=(TERM_FONT, 9, 'bold'), padx=14, pady=4, cursor='hand2').pack(side='left')
        tk.Button(foot, text=RLM + '× حذف الرابط', command=_del, bg=BG_VOID, fg=ACCENT_DANGER,
                  relief='solid', borderwidth=1, font=(TERM_FONT, 9), padx=10, pady=4, cursor='hand2').pack(side='left', padx=6)
        ttk.Button(foot, text=RLM + 'إلغاء', command=win.destroy).pack(side='right')
        self._rel_center_dialog(win)
        win.grab_set()

    def _relation_edit_node_dialog(self, tree_id, node):
        win = tk.Toplevel(self)
        win.title('تعديل العقدة')
        win.transient(self)
        win.resizable(False, False)
        win.configure(bg=BG_VOID)

        tk.Label(win, text=RLM + '✎ تفاصيل وتسمية العقدة', bg=BG_VOID, fg=ACCENT_MATRIX,
                 font=(TERM_FONT, 11, 'bold')).pack(anchor='e', padx=16, pady=(14, 6))

        box = tk.Frame(win, bg=BG_PANEL, highlightbackground=BORDER_DIM, highlightthickness=1)
        box.pack(fill='x', padx=16, pady=4)
        box.grid_columnconfigure(0, weight=1)

        tk.Label(box, text=RLM + 'اسم العرض (اختياري):', bg=BG_PANEL, fg=FG_PRIMARY, font=(TERM_FONT, 9, 'bold')).grid(row=0, column=1, sticky='e', padx=10, pady=8)
        label_var = tk.StringVar(value=node.get('label', ''))
        label_var._rasd_no_translate = True
        le = tk.Entry(box, textvariable=label_var, width=34, bg=BG_VOID, fg=FG_PRIMARY,
                      insertbackground=ACCENT_MATRIX, relief='solid', borderwidth=1, font=(TERM_FONT, 9), justify='right')
        le._rasd_no_translate = True
        le.grid(row=0, column=0, sticky='ew', padx=(10, 4), pady=8, ipady=3)

        tk.Label(box, text=RLM + 'ملاحظة:', bg=BG_PANEL, fg=FG_MUTED, font=(TERM_FONT, 9)).grid(row=1, column=1, sticky='e', padx=10, pady=6)
        note_var = tk.StringVar(value=node.get('note', ''))
        note_var._rasd_no_translate = True
        ne = tk.Entry(box, textvariable=note_var, width=34, bg=BG_VOID, fg=FG_PRIMARY,
                      insertbackground=ACCENT_MATRIX, relief='solid', borderwidth=1, font=(TERM_FONT, 9), justify='right')
        ne._rasd_no_translate = True
        ne.grid(row=1, column=0, sticky='ew', padx=(10, 4), pady=6, ipady=3)

        tk.Label(box, text=RLM + 'مسار الملف:', bg=BG_PANEL, fg=FG_MUTED, font=(TERM_FONT, 9)).grid(row=2, column=1, sticky='e', padx=10, pady=(6, 10))
        prow = tk.Frame(box, bg=BG_PANEL)
        prow.grid(row=2, column=0, sticky='ew', padx=(10, 4), pady=(6, 10))
        path_var = tk.StringVar(value=node.get('resolved_path') or node.get('file_path') or '')
        path_var._rasd_no_translate = True
        pe = tk.Entry(prow, textvariable=path_var, bg=BG_VOID, fg=ACCENT_CYAN if node['exists'] else ACCENT_DANGER,
                      relief='solid', borderwidth=1, font=(TERM_FONT, 8), state='readonly', readonlybackground=BG_VOID)
        pe._rasd_no_translate = True
        pe.pack(side='right', fill='x', expand=True, ipady=3)

        def _browse():
            chosen = filedialog.askopenfilename(
                parent=win,
                initialdir=str(self.root) if self.root and self.root.is_dir() else None,
                title='تحديث مسار الملف',
            )
            if chosen:
                path_var.set(chosen)

        tk.Button(prow, text=RLM + '↻ تغيير...', command=_browse, bg=BG_HEADER, fg=ACCENT_AMBER,
                  relief='solid', borderwidth=1, font=(TERM_FONT, 8), padx=7, pady=2, cursor='hand2').pack(side='left', padx=(0, 6))

        def _save():
            rstore.update_node_meta(node['node_id'], label=label_var.get().strip(), note=note_var.get().strip())
            new_p = path_var.get().strip()
            if new_p and os.path.normcase(new_p) != os.path.normcase(node.get('resolved_path') or ''):
                rstore.relink_node_file(node['node_id'], new_p)
            win.destroy()
            self._rel_load_tree(tree_id, keep_selection=True)
            self._rel_flash_saved()

        foot = tk.Frame(win, bg=BG_VOID)
        foot.pack(fill='x', padx=16, pady=12)
        tk.Button(foot, text=RLM + '✓ حفظ', command=_save, bg=BG_HEADER, fg=ACCENT_MATRIX,
                  activebackground=ACCENT_MATRIX, activeforeground=BG_VOID, relief='solid', borderwidth=1,
                  font=(TERM_FONT, 9, 'bold'), padx=14, pady=4, cursor='hand2').pack(side='left')
        ttk.Button(foot, text=RLM + 'إلغاء', command=win.destroy).pack(side='right')
        self._rel_center_dialog(win)
        win.grab_set()
