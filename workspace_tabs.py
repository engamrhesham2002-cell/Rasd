# Rasd - نظام التبويبات المتعددة بأسلوب Notion / المتصفح لتسهيل تعدد المهام
import json
import threading
import time
from pathlib import Path

from common import *
from storage import get_app_setting, is_project_path, set_app_setting
from theme import mix


class WorkspaceTabsMixin:
    """شريط تبويبات ذكي أسفل شريط العنوان للتنقل السريع بين المشاريع والبحث والشجرات وجوجل."""

    _TAB_SETTINGS_KEY = 'workspace_tabs_v1'
    _MAX_TABS = 14
    _MAX_CLOSED_STACK = 15

    def _tabs_init_state(self):
        if not hasattr(self, '_tabs') or not isinstance(self._tabs, list):
            self._tabs = []
        if not hasattr(self, '_active_tab_id'):
            self._active_tab_id = None
        if not hasattr(self, '_closed_tabs_stack'):
            self._closed_tabs_stack = []
        if not hasattr(self, '_tabs_restoring'):
            self._tabs_restoring = False
        if not hasattr(self, '_tabs_session_loaded'):
            self._tabs_session_loaded = False
        if not hasattr(self, '_tab_seq'):
            self._tab_seq = 0

    def _tabs_new_id(self):
        self._tabs_init_state()
        self._tab_seq += 1
        return f'tab_{int(time.time() * 1000)}_{self._tab_seq}'

    def _make_tab_record(self, kind='home', **extra):
        rec = {
            'id': self._tabs_new_id(),
            'kind': kind,
            'title': 'المشاريع',
            'icon': '🏠',
            'pinned': False,
            'project': '',
            'root': '',
            'current': '',
            'mode': 'folder',
            'view_mode': 'files',
            'explorer_view_mode': 'columns',
            'folder_group': 'الكل',
            'project_group': 'الكل',
            'discipline': 'الكل',
            'specialty_filter': '',
            'tag_filter': 'الكل',
            'backstack': [],
            'forwardstack': [],
            'google_tab': 'calendar',
            'search_query': '',
            'relations_all': False,
        }
        rec.update(extra)
        self._update_tab_display(rec)
        return rec

    def _update_tab_display(self, rec):
        kind = rec.get('kind', 'home')
        proj = str(rec.get('project') or '').strip()
        cur = str(rec.get('current') or '').strip()
        root = str(rec.get('root') or '').strip()

        if kind == 'home':
            rec['icon'] = '🏠'
            rec['title'] = 'المشاريع'
        elif kind == 'google_calendar':
            rec['icon'] = '▦'
            rec['title'] = 'Google Calendar'
        elif kind == 'google_keep':
            rec['icon'] = '📝'
            rec['title'] = 'Google Keep'
        elif kind == 'relations':
            rec['icon'] = '🌐' if rec.get('relations_all') else '🕸'
            rec['title'] = f'شجرة · {proj}' if proj else 'شجرة الملفات'
        elif kind == 'search':
            rec['icon'] = '🔍'
            rec['title'] = f'بحث · {proj}' if proj else 'البحث'
        elif kind in ('collection', 'specialty'):
            vm = rec.get('view_mode', 'files')
            spec = rec.get('specialty_filter', '')
            if spec:
                rec['icon'] = '🏷'
                rec['title'] = f'{proj} · #{spec}' if proj else f'#{spec}'
            else:
                vm_labels = {
                    'favorites': ('★', 'المفضلة'),
                    'opened': ('◷', 'المفتوحة'),
                    'added': ('＋', 'أضيف حديثًا'),
                    'changes': ('↻', 'التغييرات'),
                    'recycle_bin': ('🗑', 'المهملات'),
                }
                ico, lbl = vm_labels.get(vm, ('📁', 'ملفات'))
                rec['icon'] = ico
                rec['title'] = f'{proj} · {lbl}' if proj else lbl
        else:
            rec['icon'] = '📁'
            folder_tail = ''
            if cur and root and os.path.normcase(cur) != os.path.normcase(root):
                try:
                    folder_tail = Path(cur).name
                except Exception:
                    folder_tail = ''
            if proj and folder_tail:
                rec['title'] = f'{proj} / {folder_tail}'
            elif proj:
                rec['title'] = proj
            else:
                rec['title'] = 'المشاريع'

    def _build_tabbar(self):
        """يبني شريط التبويبات أعلى النافذة أسفل شريط العنوان مباشرة."""
        self._tabs_init_state()
        if getattr(self, '_tabbar', None) and self._tabbar.winfo_exists():
            return self._tabbar

        bar = tk.Frame(self, bg=BG_HEADER, height=34, highlightbackground=BORDER_DIM, highlightthickness=1)
        bar.pack_propagate(False)
        self._tabbar = bar
        self._tabbar_visible = False

        # أزرار الجانب البعيد: زر إضافة تبويب جديد + إعادة فتح المغلق + عداد
        actions = tk.Frame(bar, bg=BG_HEADER)
        actions.pack(side='left', fill='y', padx=(6, 4))
        self._tabbar_actions = actions

        self._tab_new_btn = tk.Button(
            actions,
            text='＋',
            command=lambda: self.new_tab('home'),
            bg=BG_PANEL,
            fg=ACCENT_MATRIX,
            activebackground=ACCENT_MATRIX,
            activeforeground=BG_VOID,
            relief='solid',
            borderwidth=1,
            font=(MONO_FONT, 10, 'bold'),
            padx=8,
            pady=1,
            cursor='hand2',
        )
        self._tab_new_btn.pack(side='left', padx=(0, 3), pady=4)

        self._tab_reopen_btn = tk.Button(
            actions,
            text='↩',
            command=self.reopen_closed_tab,
            bg=BG_PANEL,
            fg=ACCENT_CYAN,
            activebackground=BG_SELECTED,
            activeforeground=ACCENT_CYAN,
            relief='solid',
            borderwidth=1,
            font=(MONO_FONT, 9, 'bold'),
            padx=6,
            pady=1,
            cursor='hand2',
        )

        # حاوية التبويبات القابلة للتمرير الأفقي عند كثرة التبويبات
        cv = tk.Canvas(bar, bg=BG_HEADER, height=32, highlightthickness=0, borderwidth=0)
        cv._no_global_scroll = True
        cv.pack(side='right', fill='both', expand=True, padx=(4, 2))
        inner = tk.Frame(cv, bg=BG_HEADER)
        cv.create_window((0, 0), window=inner, anchor='nw', tags='tab_inner')

        def _sync_scroll(_e=None):
            if not cv.winfo_exists() or not inner.winfo_exists():
                return
            cw = max(80, cv.winfo_width())
            req_w = max(cw, inner.winfo_reqwidth())
            cv.itemconfig('tab_inner', width=req_w, height=32)
            cv.configure(scrollregion=(0, 0, req_w, 32))

        def _wheel(event):
            if cv.winfo_exists() and inner.winfo_reqwidth() > cv.winfo_width() + 4:
                cv.xview_scroll(int(-event.delta / 120), 'units')
                return 'break'
            return None

        inner.bind('<Configure>', _sync_scroll)
        cv.bind('<Configure>', _sync_scroll)
        cv.bind('<MouseWheel>', _wheel)
        inner.bind('<MouseWheel>', _wheel)

        self._tabbar_canvas = cv
        self._tabbar_inner = inner
        self._tab_drag_state = None
        return bar

    def _tabs_set_visible(self, visible):
        bar = getattr(self, '_tabbar', None)
        if not bar or not bar.winfo_exists():
            return
        cur_vis = bool(bar.winfo_manager())
        want = bool(visible)
        if want == cur_vis:
            return
        self._tabbar_visible = want
        if want:
            tb = getattr(self, '_titlebar', None)
            if tb and tb.winfo_exists():
                bar.pack(fill='x', side='top', padx=2, pady=(2, 0), after=tb)
            else:
                bar.pack(fill='x', side='top', padx=2, pady=(2, 0))
        else:
            bar.pack_forget()

    def _tabs_restyle(self):
        bar = getattr(self, '_tabbar', None)
        if not bar or not bar.winfo_exists():
            return
        try:
            bar.configure(bg=BG_HEADER, highlightbackground=BORDER_DIM)
            self._tabbar_actions.configure(bg=BG_HEADER)
            self._tabbar_canvas.configure(bg=BG_HEADER)
            self._tabbar_inner.configure(bg=BG_HEADER)
            self._tab_new_btn.configure(bg=BG_PANEL, fg=ACCENT_MATRIX, activebackground=ACCENT_MATRIX, activeforeground=BG_VOID)
            self._tab_reopen_btn.configure(bg=BG_PANEL, fg=ACCENT_CYAN, activebackground=BG_SELECTED)
            self._tabs_render()
        except tk.TclError:
            pass

    def _tabs_find(self, tab_id=None):
        self._tabs_init_state()
        tid = tab_id or self._active_tab_id
        for idx, rec in enumerate(self._tabs):
            if rec.get('id') == tid:
                return idx, rec
        return -1, None

    def _tabs_capture_active(self):
        """يحفظ الحالة الحالية للشاشة المفتوحة داخل التبويب النشط."""
        idx, rec = self._tabs_find()
        if rec is None:
            return
        view = getattr(self, '_current_view', None)
        vname = view[0] if view else ''

        if vname in ('show_welcome', 'show_lock_screen'):
            return

        if vname == 'show_google_hub':
            gtab = getattr(self, '_google_hub_active_tab', 'calendar') or 'calendar'
            rec['kind'] = 'google_keep' if gtab == 'keep' else 'google_calendar'
            rec['google_tab'] = gtab
            rec['project'] = getattr(self, 'project', '') or ''
            rec['root'] = str(getattr(self, 'root', '') or '')
        elif vname == 'show_relations_view' or (
            hasattr(self, 'relations_page') and self.relations_page.winfo_exists() and self.relations_page.winfo_ismapped()
        ):
            rec['kind'] = 'relations'
            rec['project'] = getattr(self, 'project', '') or ''
            rec['root'] = str(getattr(self, 'root', '') or '')
            rec['relations_all'] = bool(getattr(self, '_relations_show_all', False))
        elif vname == 'show_search_page' or (
            hasattr(self, 'search_page') and self.search_page.winfo_exists() and self.search_page.winfo_ismapped()
        ):
            rec['kind'] = 'search'
            rec['project'] = getattr(self, 'project', '') or ''
            rec['root'] = str(getattr(self, 'root', '') or '')
            rec['current'] = str(getattr(self, 'current', '') or '')
            rec['search_query'] = self.search_query.get() if hasattr(self, 'search_query') else ''
        elif vname == 'show_home' or not getattr(self, 'project', None):
            rec['kind'] = 'home'
            rec['project'] = ''
            rec['root'] = ''
            rec['current'] = ''
        else:
            vm = getattr(self, 'view_mode', 'files') or 'files'
            if vm == 'specialty':
                rec['kind'] = 'specialty'
            elif vm in ('favorites', 'opened', 'added', 'changes', 'recycle_bin'):
                rec['kind'] = 'collection'
            else:
                rec['kind'] = 'project'
            rec['project'] = getattr(self, 'project', '') or ''
            rec['root'] = str(getattr(self, 'root', '') or '')
            rec['current'] = str(getattr(self, 'current', '') or '')
            rec['mode'] = getattr(self, 'mode', 'folder') or 'folder'
            rec['view_mode'] = vm
            rec['explorer_view_mode'] = getattr(self, 'explorer_view_mode', 'columns') or 'columns'
            rec['folder_group'] = getattr(self, 'folder_group', 'الكل') or 'الكل'
            rec['project_group'] = getattr(self, 'project_group', 'الكل') or 'الكل'
            rec['discipline'] = getattr(self, 'discipline', 'الكل') or 'الكل'
            rec['specialty_filter'] = str(getattr(self, 'specialty_filter', '') or '')
            try:
                rec['tag_filter'] = self.tag_filter_var.get() if hasattr(self, 'tag_filter_var') else 'الكل'
            except Exception:
                rec['tag_filter'] = 'الكل'
            rec['backstack'] = [str(p) for p in list(getattr(self, 'backstack', []) or [])[-25:]]
            rec['forwardstack'] = [str(p) for p in list(getattr(self, 'forwardstack', []) or [])[-25:]]

        self._update_tab_display(rec)

    def _tabs_save_session(self):
        self._tabs_init_state()
        try:
            payload = {
                'active_id': self._active_tab_id,
                'tabs': [
                    {
                        'id': t.get('id'),
                        'kind': t.get('kind', 'home'),
                        'pinned': bool(t.get('pinned', False)),
                        'project': t.get('project', ''),
                        'root': t.get('root', ''),
                        'current': t.get('current', ''),
                        'mode': t.get('mode', 'folder'),
                        'view_mode': t.get('view_mode', 'files'),
                        'explorer_view_mode': t.get('explorer_view_mode', 'columns'),
                        'folder_group': t.get('folder_group', 'الكل'),
                        'project_group': t.get('project_group', 'الكل'),
                        'discipline': t.get('discipline', 'الكل'),
                        'specialty_filter': t.get('specialty_filter', ''),
                        'tag_filter': t.get('tag_filter', 'الكل'),
                        'google_tab': t.get('google_tab', 'calendar'),
                        'search_query': t.get('search_query', ''),
                        'relations_all': bool(t.get('relations_all', False)),
                    }
                    for t in self._tabs[:self._MAX_TABS]
                ],
            }
            set_app_setting(self._TAB_SETTINGS_KEY, json.dumps(payload, ensure_ascii=False))
        except Exception:
            pass

    def _tabs_try_restore_session(self):
        """يستعيد جلسة التبويبات المحفوظة عند بدء التشغيل إن وُجدت تبويبات صالحة."""
        self._tabs_init_state()
        if self._tabs_session_loaded:
            return False
        self._tabs_session_loaded = True
        try:
            raw = get_app_setting(self._TAB_SETTINGS_KEY, '')
            if not raw:
                return False
            data = json.loads(raw)
            saved_tabs = data.get('tabs') or []
            valid = []
            for st in saved_tabs:
                kind = st.get('kind', 'home')
                if kind in ('project', 'search', 'collection', 'specialty', 'relations'):
                    rp = Path(str(st.get('root') or ''))
                    if not rp.is_dir() or not is_project_path(rp):
                        continue
                    cur_p = Path(str(st.get('current') or rp))
                    if not cur_p.is_dir() or not is_project_path(cur_p):
                        st['current'] = str(rp)
                rec = self._make_tab_record(**{k: v for k, v in st.items() if k != 'id'})
                if st.get('id'):
                    rec['id'] = st['id']
                self._update_tab_display(rec)
                valid.append(rec)
            if not valid:
                return False
            self._tabs = valid
            active_id = data.get('active_id')
            if not any(t['id'] == active_id for t in self._tabs):
                active_id = self._tabs[0]['id']
            self._active_tab_id = active_id
            return True
        except Exception:
            return False

    def _tabs_sync_current(self):
        self._tabs_init_state()
        if not self._tabs:
            rec = self._make_tab_record('home')
            self._tabs.append(rec)
            self._active_tab_id = rec['id']
        self._tabs_capture_active()
        self._tabs_render()
        self._tabs_save_session()

    def _tabs_on_screen_change(self, screen_name):
        self._tabs_init_state()
        if screen_name in ('show_lock_screen', 'show_welcome'):
            self._tabs_set_visible(False)
            return
        self._tabs_set_visible(True)
        if getattr(self, '_tabs_restoring', False):
            return
        if not self._tabs and not self._tabs_session_loaded:
            restored = self._tabs_try_restore_session()
            if restored and screen_name == 'show_home':
                _, active_rec = self._tabs_find()
                if active_rec and active_rec.get('kind') != 'home':
                    self.after(20, lambda tid=active_rec['id']: self.switch_tab(tid))
                    return
        self._tabs_sync_current()

    def _tabs_render(self):
        inner = getattr(self, '_tabbar_inner', None)
        if not inner or not inner.winfo_exists():
            return
        for w in list(inner.winfo_children()):
            w.destroy()

        # تحديث زر إعادة فتح آخر تبويب مغلق
        reopen_btn = getattr(self, '_tab_reopen_btn', None)
        if reopen_btn and reopen_btn.winfo_exists():
            if getattr(self, '_closed_tabs_stack', None):
                if not reopen_btn.winfo_manager():
                    reopen_btn.pack(side='left', padx=(0, 3), pady=4)
            elif reopen_btn.winfo_manager():
                reopen_btn.pack_forget()

        active_id = self._active_tab_id
        inactive_bg = mix(BG_VOID, BG_HEADER, 0.45)

        for idx, rec in enumerate(self._tabs):
            tid = rec['id']
            is_act = (tid == active_id)
            pinned = bool(rec.get('pinned'))
            pill_bg = BG_PANEL if is_act else inactive_bg
            fg_col = ACCENT_MATRIX if is_act else FG_PRIMARY

            pill = tk.Frame(
                inner,
                bg=pill_bg,
                highlightbackground=ACCENT_MATRIX if is_act else BORDER_DIM,
                highlightthickness=1,
                cursor='hand2',
            )
            pill.pack(side='right', padx=(0, 3), pady=(2, 0), fill='y')

            # شريط مؤشر نشط أعلى التبويب (أسلوب Notion / Chrome)
            if is_act:
                tk.Frame(pill, bg=ACCENT_MATRIX, height=2).pack(side='top', fill='x')

            body_row = tk.Frame(pill, bg=pill_bg)
            body_row.pack(fill='both', expand=True, padx=4, pady=2)

            if not pinned:
                close_lbl = tk.Label(
                    body_row,
                    text='×',
                    bg=pill_bg,
                    fg=FG_MUTED,
                    font=(MONO_FONT, 10, 'bold'),
                    padx=4,
                    cursor='hand2',
                )
                close_lbl.pack(side='left')
                close_lbl.bind('<Enter>', lambda _e, lbl=close_lbl: lbl.configure(fg=ACCENT_DANGER))
                close_lbl.bind('<Leave>', lambda _e, lbl=close_lbl: lbl.configure(fg=FG_MUTED))
                close_lbl.bind('<Button-1>', lambda _e, t_id=tid: (self.close_tab(t_id), 'break')[1])
            else:
                pin_lbl = tk.Label(body_row, text='📌', bg=pill_bg, fg=ACCENT_AMBER, font=(TERM_FONT, 8), padx=2)
                pin_lbl.pack(side='left')

            title_text = str(rec.get('title') or 'تبويب')
            if len(title_text) > 22:
                title_text = title_text[:20] + '..'
            ico = rec.get('icon') or '📄'
            lbl_text = f'{ico}  {title_text}' if not pinned else f'{ico} {title_text[:14]}'

            txt_lbl = tk.Label(
                body_row,
                text=RLM + lbl_text if is_rtl() else lbl_text,
                bg=pill_bg,
                fg=fg_col,
                font=(TERM_FONT, 9, 'bold' if is_act else 'normal'),
                padx=5,
                cursor='hand2',
            )
            txt_lbl.pack(side='right')

            def _bind_pill_interactions(widget, tab_id=tid, tab_idx=idx, p_frame=pill, b_row=body_row, t_l=txt_lbl):
                def _on_enter(_e):
                    if tab_id != self._active_tab_id:
                        for w in (p_frame, b_row, t_l):
                            try:
                                w.configure(bg=BG_HOVER)
                            except Exception:
                                pass

                def _on_leave(_e):
                    if tab_id != self._active_tab_id:
                        for w in (p_frame, b_row, t_l):
                            try:
                                w.configure(bg=inactive_bg)
                            except Exception:
                                pass

                def _on_press(event):
                    self._tab_drag_state = {'id': tab_id, 'idx': tab_idx, 'x0': event.x_root, 'moved': False}

                def _on_motion(event):
                    st = getattr(self, '_tab_drag_state', None)
                    if not st or st.get('id') != tab_id:
                        return
                    dx = event.x_root - st['x0']
                    if abs(dx) < 28:
                        return
                    st['moved'] = True
                    # في RTL التحرك لليسار (dx < 0) يعني الانتقال للتبويب التالي، وفي LTR لليمين
                    step = (1 if dx < 0 else -1) if is_rtl() else (1 if dx > 0 else -1)
                    cur_i, cur_rec = self._tabs_find(tab_id)
                    tgt_i = cur_i + step
                    if 0 <= tgt_i < len(self._tabs) and bool(self._tabs[tgt_i].get('pinned')) == bool(cur_rec.get('pinned')):
                        self._tabs[cur_i], self._tabs[tgt_i] = self._tabs[tgt_i], self._tabs[cur_i]
                        st['x0'] = event.x_root
                        self._tabs_render()
                        self._tabs_save_session()

                def _on_release(_event):
                    st = getattr(self, '_tab_drag_state', None)
                    moved = bool(st and st.get('moved'))
                    self._tab_drag_state = None
                    if not moved and tab_id != self._active_tab_id:
                        self.switch_tab(tab_id)

                widget.bind('<Enter>', _on_enter)
                widget.bind('<Leave>', _on_leave)
                widget.bind('<ButtonPress-1>', _on_press)
                widget.bind('<B1-Motion>', _on_motion)
                widget.bind('<ButtonRelease-1>', _on_release)
                widget.bind('<Button-2>', lambda _e, t_id=tab_id: (self.close_tab(t_id), 'break')[1])
                widget.bind('<Button-3>', lambda e, t_id=tab_id: self._tabs_context_menu(e, t_id))

            for w in (pill, body_row, txt_lbl):
                _bind_pill_interactions(w)

        inner.update_idletasks()
        cv = getattr(self, '_tabbar_canvas', None)
        if cv and cv.winfo_exists():
            cw = max(80, cv.winfo_width())
            req_w = max(cw, inner.winfo_reqwidth())
            cv.itemconfig('tab_inner', width=req_w, height=32)
            cv.configure(scrollregion=(0, 0, req_w, 32))

    def _tabs_context_menu(self, event, tab_id):
        idx, rec = self._tabs_find(tab_id)
        if rec is None:
            return
        menu = tk.Menu(
            self, tearoff=0, bg=BG_PANEL, fg=FG_PRIMARY,
            activebackground=BG_SELECTED, activeforeground=ACCENT_MATRIX, font=(TERM_FONT, 9),
        )
        pin_lbl = '📌 إلغاء التثبيت' if rec.get('pinned') else '📌 تثبيت التبويب'
        menu.add_command(label=RLM + pin_lbl, command=lambda: self.toggle_pin_tab(tab_id))
        menu.add_command(label=RLM + '📋 تكرار التبويب', command=lambda: self.duplicate_tab(tab_id))
        menu.add_separator()
        if not rec.get('pinned'):
            menu.add_command(label=RLM + '✕ إغلاق التبويب', command=lambda: self.close_tab(tab_id))
        menu.add_command(label=RLM + '✕ إغلاق التبويبات الأخرى', command=lambda: self.close_other_tabs(tab_id))
        if getattr(self, '_closed_tabs_stack', None):
            menu.add_separator()
            menu.add_command(label=RLM + '↩ إعادة فتح آخر تبويب مغلق', command=self.reopen_closed_tab)
        menu.tk_popup(event.x_root, event.y_root)

    def _tabs_apply_record(self, rec):
        """يُظهر محتوى التبويب المحدد مع استرجاع موضعه الدقيق بدون فقدان التاريخ."""
        self._tabs_restoring = True
        try:
            kind = rec.get('kind', 'home')
            if kind == 'home':
                if hasattr(self, 'show_home'):
                    self.show_home()
            elif kind == 'google_calendar':
                self.project = rec.get('project') or ''
                self.root = Path(rec['root']) if rec.get('root') and Path(rec['root']).is_dir() else None
                if hasattr(self, 'show_google_hub'):
                    self.show_google_hub('calendar')
            elif kind == 'google_keep':
                self.project = rec.get('project') or ''
                self.root = Path(rec['root']) if rec.get('root') and Path(rec['root']).is_dir() else None
                if hasattr(self, 'show_google_hub'):
                    self.show_google_hub('keep')
            elif kind == 'relations':
                rp = Path(str(rec.get('root') or ''))
                proj = rec.get('project') or ''
                if proj and rp.is_dir():
                    self.project = proj
                    self.root = rp
                    if hasattr(self, 'show_relations_view'):
                        self.show_relations_view(proj, show_all=bool(rec.get('relations_all')))
                        return
                if hasattr(self, 'show_home'):
                    self.show_home()
            else:
                rp = Path(str(rec.get('root') or ''))
                proj = rec.get('project') or rp.name
                if not rp.is_dir() or not is_project_path(rp):
                    rec['kind'] = 'home'
                    rec['project'] = ''
                    rec['root'] = ''
                    if hasattr(self, 'show_home'):
                        self.show_home()
                    return
                if hasattr(self, 'watch_stop'):
                    self.watch_stop.set()
                    self.watch_stop = threading.Event()
                    self.watch_root = None
                self.root = rp
                self.project = proj
                cur_p = Path(str(rec.get('current') or rp))
                self.current = cur_p if cur_p.is_dir() and is_project_path(cur_p) else rp
                self.mode = rec.get('mode') or 'folder'
                self.explorer_view_mode = rec.get('explorer_view_mode') or 'columns'
                self.folder_group = rec.get('folder_group') or 'الكل'
                self.project_group = rec.get('project_group') or 'الكل'
                self.discipline = rec.get('discipline') or 'الكل'
                self._restore_tag_filter = rec.get('tag_filter') or 'الكل'
                self.backstack = [Path(p) for p in (rec.get('backstack') or []) if Path(p).is_dir()]
                self.forwardstack = [Path(p) for p in (rec.get('forwardstack') or []) if Path(p).is_dir()]
                if hasattr(self, 'build_explorer'):
                    self.build_explorer()
                vm = rec.get('view_mode') or 'files'
                if kind == 'search' and hasattr(self, 'show_search_page'):
                    self.show_search_page(initial_query=rec.get('search_query', ''))
                elif vm == 'specialty' and rec.get('specialty_filter') and hasattr(self, 'show_specialty'):
                    self.show_specialty(rec['specialty_filter'])
                elif vm in ('favorites', 'opened', 'added', 'changes', 'recycle_bin') and hasattr(self, 'show_collection'):
                    self.show_collection(vm)
        finally:
            self._tabs_restoring = False
            self._tabs_render()
            self._tabs_save_session()

    def switch_tab(self, tab_id):
        """ينتقل إلى التبويب المحدد مع حفظ موضع التبويب الحالي قبل التبديل."""
        self._tabs_init_state()
        idx, target = self._tabs_find(tab_id)
        if target is None:
            return False
        if tab_id == self._active_tab_id:
            return True
        self._tabs_capture_active()
        self._active_tab_id = tab_id
        self._tabs_apply_record(target)
        return True

    def new_tab(self, kind='home', insert_after_active=True, **state):
        """يفتح تبويبًا جديدًا وينشّطه فورًا لتعدد المهام."""
        self._tabs_init_state()
        self._tabs_capture_active()
        if len(self._tabs) >= self._MAX_TABS:
            unpinned = [t for t in self._tabs if not t.get('pinned') and t['id'] != self._active_tab_id]
            if unpinned:
                self._tabs.remove(unpinned[0])
        rec = self._make_tab_record(kind=kind, **state)
        cur_i, _ = self._tabs_find()
        if insert_after_active and cur_i >= 0:
            self._tabs.insert(cur_i + 1, rec)
        else:
            self._tabs.append(rec)
        self._active_tab_id = rec['id']
        if kind == 'project' and state.get('root') and hasattr(self, 'open_project'):
            self._tabs_restoring = True
            try:
                self.open_project(Path(state['root']))
            finally:
                self._tabs_restoring = False
                self._tabs_capture_active()
                self._tabs_render()
                self._tabs_save_session()
        else:
            self._tabs_apply_record(rec)
        return rec['id']

    def open_project_in_new_tab(self, project_root):
        """يفتح مشروعًا محددًا داخل تبويب جديد دون إغلاق المشروع أو الشاشة المفتوحة."""
        rp = Path(project_root).resolve()
        if not rp.is_dir():
            return None
        return self.new_tab(kind='project', project=rp.name, root=str(rp), current=str(rp))

    def open_google_in_new_tab(self, tab_key='calendar'):
        """يفتح Google Calendar أو Google Keep في تبويب جديد."""
        kind = 'google_keep' if tab_key == 'keep' else 'google_calendar'
        return self.new_tab(kind=kind, google_tab=tab_key)

    def close_tab(self, tab_id=None, force=False):
        """يغلق التبويب المحدد (مع حماية التبويبات المثبّتة وحفظه لإمكانية استعادته بـ Ctrl+Shift+T)."""
        self._tabs_init_state()
        idx, rec = self._tabs_find(tab_id)
        if rec is None:
            return False
        if rec.get('pinned') and not force:
            return False
        self._tabs_capture_active()
        closed_copy = dict(rec)
        closed_copy['pinned'] = False
        self._closed_tabs_stack.append(closed_copy)
        self._closed_tabs_stack = self._closed_tabs_stack[-self._MAX_CLOSED_STACK:]

        if len(self._tabs) <= 1:
            fresh = self._make_tab_record('home')
            self._tabs = [fresh]
            self._active_tab_id = fresh['id']
            self._tabs_apply_record(fresh)
            return True

        was_active = (rec['id'] == self._active_tab_id)
        self._tabs.pop(idx)
        if was_active:
            nxt_idx = min(idx, len(self._tabs) - 1)
            nxt = self._tabs[nxt_idx]
            self._active_tab_id = nxt['id']
            self._tabs_apply_record(nxt)
        else:
            self._tabs_render()
            self._tabs_save_session()
        return True

    def close_other_tabs(self, keep_tab_id=None):
        self._tabs_init_state()
        self._tabs_capture_active()
        tid = keep_tab_id or self._active_tab_id
        kept = []
        for t in self._tabs:
            if t['id'] == tid or t.get('pinned'):
                kept.append(t)
            else:
                cp = dict(t)
                cp['pinned'] = False
                self._closed_tabs_stack.append(cp)
        self._closed_tabs_stack = self._closed_tabs_stack[-self._MAX_CLOSED_STACK:]
        self._tabs = kept or [self._make_tab_record('home')]
        if not any(t['id'] == self._active_tab_id for t in self._tabs):
            self._active_tab_id = tid if any(t['id'] == tid for t in self._tabs) else self._tabs[0]['id']
            _, target = self._tabs_find(self._active_tab_id)
            self._tabs_apply_record(target)
        else:
            self._tabs_render()
            self._tabs_save_session()

    def duplicate_tab(self, tab_id=None):
        """يكرر التبويب الحالي أو المحدد إلى تبويب مجاور بنفس المسار والوضع."""
        self._tabs_init_state()
        self._tabs_capture_active()
        idx, rec = self._tabs_find(tab_id)
        if rec is None:
            return None
        clone_data = {k: v for k, v in rec.items() if k not in ('id', 'pinned')}
        clone_data['pinned'] = False
        new_rec = self._make_tab_record(**clone_data)
        self._tabs.insert(idx + 1, new_rec)
        self._active_tab_id = new_rec['id']
        self._tabs_apply_record(new_rec)
        return new_rec['id']

    def toggle_pin_tab(self, tab_id=None):
        """يثبت أو يفك تثبيت التبويب ويرتب التبويبات المثبتة في المقدمة."""
        self._tabs_init_state()
        idx, rec = self._tabs_find(tab_id)
        if rec is None:
            return False
        rec['pinned'] = not bool(rec.get('pinned'))
        pinned_list = [t for t in self._tabs if t.get('pinned')]
        unpinned_list = [t for t in self._tabs if not t.get('pinned')]
        self._tabs = pinned_list + unpinned_list
        self._tabs_render()
        self._tabs_save_session()
        return rec['pinned']

    def reopen_closed_tab(self):
        """يعيد فتح آخر تبويب مغلق مع كامل حالته (Ctrl+Shift+T)."""
        self._tabs_init_state()
        if not self._closed_tabs_stack:
            return None
        self._tabs_capture_active()
        snap = self._closed_tabs_stack.pop()
        snap_data = {k: v for k, v in snap.items() if k != 'id'}
        rec = self._make_tab_record(**snap_data)
        cur_i, _ = self._tabs_find()
        self._tabs.insert(cur_i + 1 if cur_i >= 0 else len(self._tabs), rec)
        self._active_tab_id = rec['id']
        self._tabs_apply_record(rec)
        return rec['id']

    def cycle_tab(self, delta=1):
        """ينتقل للتبويب التالي أو السابق (Ctrl+Tab / Ctrl+Shift+Tab)."""
        self._tabs_init_state()
        if len(self._tabs) <= 1:
            return False
        idx, _ = self._tabs_find()
        if idx < 0:
            idx = 0
        nxt_idx = (idx + int(delta)) % len(self._tabs)
        return self.switch_tab(self._tabs[nxt_idx]['id'])

    def switch_tab_by_index(self, one_based_index):
        """ينتقل إلى التبويب رقم 1..9 عبر Ctrl+1..9."""
        self._tabs_init_state()
        idx = int(one_based_index) - 1
        if 0 <= idx < len(self._tabs):
            return self.switch_tab(self._tabs[idx]['id'])
        return False
