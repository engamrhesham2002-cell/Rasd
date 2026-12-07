# Rasd - عارض لوحات AutoCAD التفاعلي (على غرار DWG FastView / DWG TrueView)
from common import *
from storage import *
import cad_engine as ce


class CadViewerMixin:
    """عارض CAD تفاعلي ثنائي الأبعاد: تكبير/تحريك فوري، إدارة الطبقات، التخطيطات، القياس، والطباعة."""

    def open_cad_viewer(self, path):
        p = Path(path)
        if not p.is_file():
            messagebox.showwarning('غير موجود', f'ملف اللوحة غير موجود على الجهاز:\n{p}', parent=self)
            return

        try:
            key = os.path.normcase(str(p.resolve()))
        except OSError:
            key = os.path.normcase(str(p))
        open_map = getattr(self, '_open_cad_viewers', None)
        if open_map is None:
            open_map = {}
            self._open_cad_viewers = open_map
        existing = open_map.get(key)
        if existing is not None:
            try:
                if existing.winfo_exists():
                    existing.deiconify()
                    existing.lift()
                    existing.focus_force()
                    return existing
            except tk.TclError:
                pass

        win = tk.Toplevel(self)
        win.title(f'Rasd // عارض CAD التفاعلي — {p.name}')
        win.configure(bg=BG_VOID)
        win.geometry('1180x760')
        win.minsize(820, 560)
        # نترك النافذة مستقلة في شريط المهام (بدون transient) مع أزرار التصغير والتكبير ليعمل المستخدم على البرنامج بحرية
        try:
            from tray_icon import _resolve_tray_icon_path
            ico = _resolve_tray_icon_path()
            if ico is not None and ico.is_file():
                win.iconbitmap(str(ico))
        except Exception:
            pass
        open_map[key] = win

        st = {
            'path': p,
            'doc': None,
            'layout_name': 'Model',
            'visible_layers': set(),
            'bg_mode': 'dark',
            'monochrome': False,
            'show_text': True,
            'tool': 'pan',          # 'pan' | 'zoom_window' | 'measure_dist' | 'measure_area'
            'center': (0.0, 0.0),
            'zoom': 1.0,
            'fit_zoom': 1.0,
            'fallback_img': None,   # صورة بديلة عند عدم توفر محوّل DWG
            'fallback_zoom': 1.0,
            'fallback_pan': [0.0, 0.0],
            'drag': None,
            'zoom_box_start': None,
            'area_box_start': None,
            'area_box_cur': None,
            'view_scope': 'fit',    # 'fit' | 'zoom_window' | 'custom'
            'zoom_window_extents': None,
            'measure_kind': None,   # 'dist' | 'area'
            'measure_pts': [],      # نقاط القياس بإحداثيات العالم
            'measure_locked': False,
            'measure_text': '',
            'hover_world': None,
            'layers_visible': True,
            'wheel_job': None,
            'hq_job': None,
            'resize_job': None,
            'render_token': 0,
            'render_pending': None,
            'render_running': False,
            'rendered_img': None,
            'rendered_center': (0.0, 0.0),
            'rendered_zoom': 1.0,
            'rendered_key': None,
            'photo': None,
            'img_item': None,
            'closed': False,
            'has_fit_once': False,
            'load_token': 1,
            'prep_proc': None,
        }

        render_q = queue.Queue()
        render_executor = ThreadPoolExecutor(max_workers=1)

        self._active_cad_viewers = getattr(self, '_active_cad_viewers', 0) + 1

        def _on_close():
            st['closed'] = True
            self._active_cad_viewers = max(0, getattr(self, '_active_cad_viewers', 1) - 1)
            for job_k in ('wheel_job', 'hq_job', 'resize_job'):
                job = st.get(job_k)
                if job:
                    try:
                        win.after_cancel(job)
                    except tk.TclError:
                        pass
                    st[job_k] = None
            try:
                if st.get('prep_proc') is not None:
                    ce._kill_process_tree(st['prep_proc'])
                    st['prep_proc'] = None
            except Exception:
                pass
            try:
                open_map.pop(key, None)
            except Exception:
                pass
            try:
                render_executor.shutdown(wait=False, cancel_futures=True)
            except Exception:
                pass
            # تفريغ مراجع اللوحة والصور فورًا وكسر الدورات المرجعية لتحرير الذاكرة دون إبطاء باقي البرنامج
            try:
                old_doc = st.get('doc')
                if old_doc is not None:
                    if getattr(old_doc, 'layouts', None):
                        for _ld in old_doc.layouts.values():
                            _ld._model_layout_ref = None
                            _ld._block_defs_ref = {}
                            _ld.primitives = []
                            _ld.instances = []
                            _ld.texts = []
                            _ld.viewports = []
                            _ld._prim_verts = None
                            _ld._prim_offsets = None
                            _ld._prim_bboxes = None
                            _ld._prim_lids = None
                            _ld._prim_rgbs = None
                            _ld._prim_solid = None
                            _ld._inst_bboxes = None
                            _ld._inst_lids = None
                            _ld._inst_eff_lids = None
                            _ld._inst_multi_lids = {}
                            _ld._inst_rgbs = None
                            _ld._inst_affines = None
                            _ld._inst_bnames = []
                            _ld._text_xy = None
                            _ld._text_lids = None
                            _ld._text_th = None
                        old_doc.layouts.clear()
                    if getattr(old_doc, 'block_defs', None):
                        old_doc.block_defs.clear()
                    if getattr(old_doc, 'layers', None):
                        old_doc.layers.clear()
            except Exception:
                pass
            st['doc'] = None
            st['rendered_img'] = None
            st['fallback_img'] = None
            st['photo'] = None
            st['render_pending'] = None
            st['rendered_key'] = None
            st['img_item'] = None
            try:
                st['visible_layers'].clear()
            except Exception:
                pass
            for qobj in (render_q, load_q):
                try:
                    while True:
                        qobj.get_nowait()
                except Exception:
                    pass
            try:
                win.destroy()
            except tk.TclError:
                pass
            try:
                import system_profile as sp
                self.after(80, sp.reclaim_memory_now)
            except Exception:
                pass

        win.protocol('WM_DELETE_WINDOW', _on_close)

        # === شريط العنوان ومعلومات اللوحة ===
        top_hdr = tk.Frame(win, bg=BG_HEADER, highlightbackground=ACCENT_MATRIX, highlightthickness=1)
        top_hdr.pack(fill='x', padx=6, pady=(6, 2))
        title_lbl = tk.Label(top_hdr, text=f'📐  \u200e{p.name}\u200e', bg=BG_HEADER, fg=ACCENT_MATRIX,
                             font=(TERM_FONT, 11, 'bold'), anchor='e')
        title_lbl._rasd_no_translate = True
        title_lbl.pack(side='right', padx=12, pady=6)

        mode_var = tk.StringVar(value=tr('جارٍ تحميل اللوحة الهندسية...'))
        mode_var._rasd_no_translate = True
        mode_lbl = tk.Label(top_hdr, textvariable=mode_var, bg=BG_HEADER, fg=ACCENT_CYAN,
                            font=(TERM_FONT, 9, 'bold'))
        mode_lbl._rasd_no_translate = True
        mode_lbl.pack(side='left', padx=12, pady=6)

        # شريط تنبيه مخفي لربط محوّل DWG عند غيابه
        banner = tk.Frame(win, bg=BG_PANEL, highlightbackground=ACCENT_AMBER, highlightthickness=1)
        banner_lbl = tk.Label(
            banner,
            text=RLM + 'وضع المعاينة المضمنة (DWG): لعرض كل الطبقات والخطوط والقياس بدقة 100% اربط محوّل ODA File Converter أو AutoCAD.',
            bg=BG_PANEL, fg=ACCENT_AMBER, font=(TERM_FONT, 8, 'bold'), anchor='e', justify='right',
        )
        banner_lbl.pack(side='right', fill='x', expand=True, padx=10, pady=5)

        # === شريط الأدوات الرئيسي ===
        tbar = tk.Frame(win, bg=BG_PANEL, highlightbackground=BORDER_DIM, highlightthickness=1)
        tbar.pack(fill='x', padx=6, pady=2)

        tool_btns = {}

        def _tbtn(parent, txt, cmd, key=None, fg=FG_PRIMARY, bg=BG_VOID, side='right'):
            b = tk.Button(
                parent, text=RLM + txt, command=cmd, bg=bg, fg=fg,
                activebackground=BG_HOVER, activeforeground=ACCENT_MATRIX,
                relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'),
                padx=8, pady=4, cursor='hand2',
            )
            b.pack(side=side, padx=2, pady=4)
            if key:
                tool_btns[key] = b
            return b

        def _set_tool(name):
            st['tool'] = name
            st['zoom_box_start'] = None
            st['area_box_start'] = None
            st['area_box_cur'] = None
            if name in ('measure_dist', 'measure_area'):
                st['measure_kind'] = 'dist' if name == 'measure_dist' else 'area'
                st['measure_pts'] = []
                st['measure_locked'] = False
                st['measure_text'] = (
                    tr('اسحب مستطيلاً أو حدد النقاط ثم اضغط Enter لإظهار المساحة')
                    if name == 'measure_area' else ''
                )
            for k, btn in tool_btns.items():
                active = (k == name)
                btn.configure(bg=BG_SELECTED if active else BG_VOID, fg=ACCENT_MATRIX if active else FG_PRIMARY)
            canvas.configure(cursor='crosshair' if name != 'pan' else 'hand2')
            _draw_overlays()
            _update_status()

        _tbtn(tbar, '✋ تحريك', lambda: _set_tool('pan'), key='pan')
        _tbtn(tbar, '⬚ تكبير نافذة', lambda: _set_tool('zoom_window'), key='zoom_window')
        _tbtn(tbar, '＋', lambda: _zoom_by(1.25))
        _tbtn(tbar, '−', lambda: _zoom_by(0.8))
        _tbtn(tbar, '⊡ ملاءمة', lambda: _zoom_extents(), fg=ACCENT_MATRIX)
        tk.Frame(tbar, bg=BORDER_DIM, width=1, height=22).pack(side='right', padx=4, pady=4)
        _tbtn(tbar, '📏 قياس مسافة', lambda: _set_tool('measure_dist'), key='measure_dist')
        _tbtn(tbar, '⬟ قياس مساحة', lambda: _set_tool('measure_area'), key='measure_area')
        _tbtn(tbar, '× مسح القياس', lambda: _clear_measure(), fg=ACCENT_DANGER)
        tk.Frame(tbar, bg=BORDER_DIM, width=1, height=22).pack(side='right', padx=4, pady=4)
        bg_btn = _tbtn(tbar, '☀ خلفية بيضاء', lambda: _toggle_bg())
        mono_btn = _tbtn(tbar, '🎨 ألوان', lambda: _toggle_mono())
        txt_btn = _tbtn(tbar, 'T النصوص', lambda: _toggle_text(), fg=ACCENT_MATRIX, bg=BG_SELECTED)
        lyr_btn = _tbtn(tbar, '▤ الطبقات', lambda: _toggle_layers_panel(), fg=ACCENT_CYAN, bg=BG_SELECTED)

        # أزرار التصدير والفتح الخارجي على اليسار
        _tbtn(tbar, '📂 فتح في AutoCAD', lambda: _open_external(), fg=ACCENT_CYAN, side='left')
        _tbtn(tbar, '🖨 طباعة', lambda: _print_cad(), fg=ACCENT_MATRIX, bg=BG_HEADER, side='left')
        _tbtn(tbar, '📄 PDF', lambda: _export_pdf(), fg=ACCENT_AMBER, side='left')
        _tbtn(tbar, '🖼 PNG', lambda: _export_png(), fg=FG_PRIMARY, side='left')
        _tbtn(tbar, '🔄 مسح الكاش وإعادة المعاينة', lambda: _rebuild_cad_cache(), fg=ACCENT_AMBER, side='left')

        # === جسم النافذة: Canvas + لوحة الطبقات الجانبية ===
        body = tk.Frame(win, bg=BG_VOID)
        body.pack(fill='both', expand=True, padx=6, pady=2)
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(0, weight=1)
        body.grid_columnconfigure(1, weight=0, minsize=250)

        canvas_wrap = tk.Frame(body, bg=BG_VOID, highlightbackground=BORDER_DIM, highlightthickness=1)
        canvas_wrap.grid(row=0, column=0, sticky='nsew')
        canvas_wrap.grid_rowconfigure(0, weight=1)
        canvas_wrap.grid_columnconfigure(0, weight=1)

        canvas = tk.Canvas(canvas_wrap, bg='#0B0F14', highlightthickness=0, cursor='hand2')
        canvas._no_global_scroll = True
        canvas.grid(row=0, column=0, sticky='nsew')

        # === لوحة الطبقات (Layers Panel) ===
        layers_panel = tk.Frame(body, bg=BG_PANEL, highlightbackground=BORDER_DIM, highlightthickness=1, width=250)
        layers_panel.grid(row=0, column=1, sticky='nsew', padx=(6, 0))
        layers_panel.grid_propagate(False)
        layers_panel.grid_columnconfigure(0, weight=1)
        layers_panel.grid_rowconfigure(3, weight=1)

        lhdr = tk.Frame(layers_panel, bg=BG_HEADER)
        lhdr.grid(row=0, column=0, sticky='ew')
        tk.Label(lhdr, text=RLM + '▤ طبقات اللوحة (Layers)', bg=BG_HEADER, fg=ACCENT_MATRIX,
                 font=(TERM_FONT, 9, 'bold')).pack(side='right', padx=8, pady=6)
        lcount_var = tk.StringVar(value='0')
        lcount_var._rasd_no_translate = True
        tk.Label(lhdr, textvariable=lcount_var, bg=BG_SELECTED, fg=ACCENT_CYAN,
                 font=(MONO_FONT, 8, 'bold'), padx=6, pady=1).pack(side='left', padx=6, pady=4)

        lsearch_var = tk.StringVar()
        lsearch_var._rasd_no_translate = True
        lsearch_ent = tk.Entry(layers_panel, textvariable=lsearch_var, bg=BG_VOID, fg=FG_PRIMARY,
                               insertbackground=ACCENT_MATRIX, relief='solid', borderwidth=1,
                               font=(TERM_FONT, 8), justify='right')
        lsearch_ent._rasd_no_translate = True
        lsearch_ent.grid(row=1, column=0, sticky='ew', padx=6, pady=(6, 3), ipady=3)

        lbtns = tk.Frame(layers_panel, bg=BG_PANEL)
        lbtns.grid(row=2, column=0, sticky='ew', padx=6, pady=(0, 4))
        tk.Button(lbtns, text=RLM + 'إظهار الكل', command=lambda: _set_all_layers(True),
                  bg=BG_VOID, fg=ACCENT_MATRIX, relief='solid', borderwidth=1,
                  font=(TERM_FONT, 8, 'bold'), padx=4, pady=2, cursor='hand2').pack(side='right', fill='x', expand=True, padx=(2, 0))
        tk.Button(lbtns, text=RLM + 'عزل', command=lambda: _isolate_selected_layer(),
                  bg=BG_VOID, fg=ACCENT_CYAN, relief='solid', borderwidth=1,
                  font=(TERM_FONT, 8, 'bold'), padx=4, pady=2, cursor='hand2').pack(side='right', fill='x', expand=True, padx=2)
        tk.Button(lbtns, text=RLM + 'إخفاء الكل', command=lambda: _set_all_layers(False),
                  bg=BG_VOID, fg=ACCENT_DANGER, relief='solid', borderwidth=1,
                  font=(TERM_FONT, 8, 'bold'), padx=4, pady=2, cursor='hand2').pack(side='left', fill='x', expand=True, padx=(0, 2))

        lscroll_wrap = tk.Frame(layers_panel, bg=BG_VOID, highlightbackground=BORDER_DIM, highlightthickness=1)
        lscroll_wrap.grid(row=3, column=0, sticky='nsew', padx=6, pady=(0, 6))
        lscroll_wrap.grid_rowconfigure(0, weight=1)
        lscroll_wrap.grid_columnconfigure(0, weight=1)

        layers_tv = ttk.Treeview(
            lscroll_wrap,
            columns=('vis', 'name', 'count'),
            show='headings',
            selectmode='browse',
        )
        layers_tv.heading('vis', text='✓')
        layers_tv.heading('name', text='الطبقة')
        layers_tv.heading('count', text='#')
        layers_tv.column('vis', width=32, minwidth=32, stretch=False, anchor='center')
        layers_tv.column('name', width=148, anchor='e')
        layers_tv.column('count', width=48, minwidth=40, stretch=False, anchor='center')
        layers_tv.tag_configure('layer_off', foreground=FG_MUTED, background=BG_VOID)
        layers_tv.grid(row=0, column=0, sticky='nsew')
        lybar = ttk.Scrollbar(lscroll_wrap, orient='vertical', command=layers_tv.yview)
        layers_tv.configure(yscrollcommand=lybar.set)
        lybar.grid(row=0, column=1, sticky='ns')

        # === الشريط السفلي: Layout tabs + شريط الحالة والإحداثيات ===
        bot_bar = tk.Frame(win, bg=BG_HEADER, highlightbackground=BORDER_DIM, highlightthickness=1)
        bot_bar.pack(fill='x', padx=6, pady=(2, 6))
        layouts_bar = tk.Frame(bot_bar, bg=BG_HEADER)
        layouts_bar.pack(side='right', padx=6, pady=3)
        status_var = tk.StringVar(value='')
        status_var._rasd_no_translate = True
        status_lbl = tk.Label(bot_bar, textvariable=status_var, bg=BG_HEADER, fg=FG_PRIMARY,
                              font=(MONO_FONT, 8), anchor='w')
        status_lbl._rasd_no_translate = True
        status_lbl.pack(side='left', fill='x', expand=True, padx=10, pady=4)

        # -------------------------------------------------------------------
        # دوال التحويل والرسم التفاعلي
        # -------------------------------------------------------------------
        def _active_layout():
            doc = st['doc']
            if not doc:
                return None
            return doc.layouts.get(st['layout_name'])

        def _s2w(sx, sy):
            cw = max(64, canvas.winfo_width())
            ch = max(64, canvas.winfo_height())
            cx, cy = st['center']
            z = st['zoom'] or 1.0
            return cx + (sx - cw / 2.0) / z, cy + (ch / 2.0 - sy) / z

        def _w2s(wx, wy):
            cw = max(64, canvas.winfo_width())
            ch = max(64, canvas.winfo_height())
            cx, cy = st['center']
            z = st['zoom'] or 1.0
            return (wx - cx) * z + cw / 2.0, ch / 2.0 - (wy - cy) * z

        def _update_status():
            ldata = _active_layout()
            coord_txt = f"X: {st['hover_world'][0]:.2f}   Y: {st['hover_world'][1]:.2f}" if st['hover_world'] else 'X: —   Y: —'
            if ldata:
                pct = int(round((st['zoom'] / max(1e-9, st['fit_zoom'])) * 100))
                lyrs = f"{len(st['visible_layers'])}/{len(ldata.layers)}"
                total_e = getattr(ldata, 'total_entities', 0) or (len(ldata.primitives) + len(ldata.texts))
                ents = f"{total_e:,}"
                m_part = f"  |  {st['measure_text']}" if st['measure_text'] else ''
                status_var.set(f"{coord_txt}  |  Zoom: {pct}%  |  Layers: {lyrs}  |  Entities: {ents}{m_part}")
            elif st['fallback_img'] is not None:
                pct = int(round(st['fallback_zoom'] * 100))
                status_var.set(f"Preview Zoom: {pct}%  |  {tr('وضع الصورة المضمنة')}")
            else:
                status_var.set(coord_txt)

        try:
            import system_profile as sp
            OVERSCAN = int(sp.compute_resource_policy().get('cad_overscan_px', 160))
        except Exception:
            OVERSCAN = 160  # هامش رسم إضافي حول الشاشة لسلاسة التحريك (Pan) بدون أي فراغات سوداء

        def _scene_style_key():
            return (
                st['layout_name'],
                frozenset(st['visible_layers']),
                st['bg_mode'],
                st['monochrome'],
                st['show_text'],
            )

        def _apply_canvas_image(img, offset_xy=(0, 0)):
            if st['closed'] or not canvas.winfo_exists():
                return
            canvas.delete('all')
            st['photo'] = ImageTk.PhotoImage(img)
            st['img_item'] = canvas.create_image(offset_xy[0], offset_xy[1], image=st['photo'], anchor='nw')
            _draw_overlays()
            _update_status()

        def _show_instant_zoom_preview():
            """تكبير/تصغير فوري للصورة المعروضة حاليًا بدون أي تجميد للواجهة أثناء تحريك عجلة الماوس."""
            base_img = st['rendered_img']
            if base_img is None or st['rendered_key'] != _scene_style_key():
                return
            cw = max(64, canvas.winfo_width())
            ch = max(64, canvas.winfo_height())
            rcx, rcy = st['rendered_center']
            rz = st['rendered_zoom'] or 1.0
            cx, cy = st['center']
            z = st['zoom'] or 1.0
            rw, rh = base_img.size
            # تحويل عكسي من بكسل الشاشة الجديدة (x, y) -> بكسل الصورة المرسومة سابقًا (rx, ry)
            ratio = rz / z
            tx = rw * 0.5 + (cx - rcx) * rz - (cw * 0.5) * ratio
            ty = rh * 0.5 - (cy - rcy) * rz - (ch * 0.5) * ratio
            bg_rgb = ce.BG_MODES.get(st['bg_mode'], ce.BG_MODES['dark'])
            preview_im = base_img.transform(
                (cw, ch),
                Image.Transform.AFFINE,
                (ratio, 0.0, tx, 0.0, ratio, ty),
                resample=Image.Resampling.BILINEAR,
                fillcolor=bg_rgb,
            )
            _apply_canvas_image(preview_im, offset_xy=(0, 0))

        def _launch_render_task(req):
            tok, ldata, cw, ch, center, zoom, vis_copy, bg_mode, mono, show_txt, skey, fast_lod = req
            st['render_running'] = True
            bw = cw + OVERSCAN * 2
            bh = ch + OVERSCAN * 2

            def _worker():
                img = None
                try:
                    if not st['closed'] and tok == st['render_token']:
                        img = ce.render_cad_viewport(
                            ldata, bw, bh, center, zoom,
                            visible_layers=vis_copy,
                            bg_mode=bg_mode,
                            monochrome=mono,
                            show_text=show_txt,
                            fast_lod=fast_lod,
                            cancel_check=lambda t=tok: st['closed'] or t != st['render_token'],
                        )
                except Exception:
                    img = None
                render_q.put((tok, img, center, zoom, skey, (-OVERSCAN, -OVERSCAN)))

            render_executor.submit(_worker)

        def _render_scene(fast_lod=False):
            if st['closed'] or not canvas.winfo_exists():
                return
            cw = max(64, canvas.winfo_width())
            ch = max(64, canvas.winfo_height())
            ldata = _active_layout()
            if ldata is not None:
                st['render_token'] += 1
                tok = st['render_token']
                req = (
                    tok,
                    ldata,
                    cw,
                    ch,
                    st['center'],
                    st['zoom'],
                    set(st['visible_layers']),
                    st['bg_mode'],
                    st['monochrome'],
                    st['show_text'],
                    _scene_style_key(),
                    bool(fast_lod),
                )
                if st['render_running']:
                    st['render_pending'] = req
                else:
                    _launch_render_task(req)
                _update_status()
                return
            if st['fallback_img'] is not None:
                base = st['fallback_img']
                scale = min(cw / max(1, base.width), ch / max(1, base.height)) * st['fallback_zoom']
                rw = max(60, min(3200, int(base.width * scale)))
                rh = max(60, min(3200, int(base.height * scale)))
                bg_rgb = ce.BG_MODES.get(st['bg_mode'], ce.BG_MODES['dark'])
                img = Image.new('RGB', (cw, ch), bg_rgb)
                resized = base.resize((rw, rh), Image.Resampling.BILINEAR)
                px = int(cw // 2 + st['fallback_pan'][0] - rw // 2)
                py = int(ch // 2 + st['fallback_pan'][1] - rh // 2)
                img.paste(resized, (px, py))
                _apply_canvas_image(img)

        def _draw_badge(cx_s, cy_s, text_str, fg_col='#FFB800', border_col='#FFB800'):
            tid = canvas.create_text(
                cx_s, cy_s, text=text_str,
                fill=fg_col, font=(MONO_FONT, 9, 'bold'), justify='center', tags='overlay',
            )
            bb = canvas.bbox(tid)
            if bb:
                bg = canvas.create_rectangle(
                    bb[0] - 6, bb[1] - 4, bb[2] + 6, bb[3] + 4,
                    fill='#0B0F14', outline=border_col, width=1.5, tags='overlay',
                )
                canvas.tag_raise(tid, bg)

        def _draw_overlays():
            if not canvas.winfo_exists():
                return
            canvas.delete('overlay')
            # صندوق التكبير
            if st['tool'] == 'zoom_window' and st['zoom_box_start'] and st.get('drag_cur'):
                x0, y0 = st['zoom_box_start']
                x1, y1 = st['drag_cur']
                canvas.create_rectangle(x0, y0, x1, y1, outline='#00FF66', width=1.5, dash=(4, 3), tags='overlay')

            # سحب مستطيل قياس المساحة المباشر
            if st['tool'] == 'measure_area' and st['area_box_start'] and st['area_box_cur']:
                ax0, ay0 = st['area_box_start']
                ax1, ay1 = st['area_box_cur']
                if abs(ax1 - ax0) > 6 and abs(ay1 - ay0) > 6:
                    canvas.create_rectangle(
                        ax0, ay0, ax1, ay1,
                        fill='#00E5FF', stipple='gray25', outline='#00E5FF', width=2, dash=(5, 3), tags='overlay',
                    )
                    w0 = _s2w(ax0, ay0)
                    w1 = _s2w(ax1, ay1)
                    rpts = [(w0[0], w0[1]), (w1[0], w0[1]), (w1[0], w1[1]), (w0[0], w1[1])]
                    res = ce.measure_polygon_area(rpts)
                    dw, dh = abs(w1[0] - w0[0]), abs(w1[1] - w0[1])
                    st['measure_text'] = f"Area={res['area']:,.3f}  |  Perimeter={res['perimeter']:,.3f}  ({dw:.2f} × {dh:.2f})"
                    _draw_badge((ax0 + ax1) / 2.0, (ay0 + ay1) / 2.0, f"Area = {res['area']:,.3f}\nP = {res['perimeter']:,.3f}", '#00E5FF', '#00E5FF')
                    return

            # قياس المسافة / المساحة
            mpts = st['measure_pts']
            mkind = st['measure_kind']
            if mkind == 'dist' and mpts:
                spts = [_w2s(wx, wy) for wx, wy in mpts]
                if len(spts) == 1 and not st['measure_locked'] and st['tool'] == 'measure_dist' and st['hover_world']:
                    hx, hy = _w2s(*st['hover_world'])
                    spts = [spts[0], (hx, hy)]
                    res = ce.measure_distance(mpts[0], st['hover_world'])
                    st['measure_text'] = f"L={res['dist']:,.3f}  (ΔX={res['dx']:.2f}, ΔY={res['dy']:.2f}, ∠={res['angle_deg']:.1f}°)"
                if len(spts) >= 2:
                    canvas.create_line(spts[0][0], spts[0][1], spts[1][0], spts[1][1],
                                       fill='#FFB800', width=2, dash=(5, 3), tags='overlay')
                    for px, py in spts[:2]:
                        canvas.create_oval(px - 4, py - 4, px + 4, py + 4, fill='#00FF66', outline='#000000', tags='overlay')
                    mx, my = (spts[0][0] + spts[1][0]) / 2.0, (spts[0][1] + spts[1][1]) / 2.0
                    _draw_badge(mx, my - 14, st['measure_text'].split('  (')[0], '#FFB800', '#FFB800')
            elif mkind == 'area' and mpts:
                spts = [_w2s(wx, wy) for wx, wy in mpts]
                live_pts = list(mpts)
                if not st['measure_locked'] and st['tool'] == 'measure_area' and st['hover_world']:
                    spts.append(_w2s(*st['hover_world']))
                    live_pts.append(st['hover_world'])
                if len(spts) >= 2:
                    flat = [v for xy in spts for v in xy]
                    if st['measure_locked'] and len(spts) >= 3:
                        canvas.create_polygon(
                            *flat, fill='#00E5FF', stipple='gray25', outline='#00E5FF', width=2.2, tags='overlay',
                        )
                    elif len(spts) >= 3:
                        canvas.create_polygon(
                            *flat, fill='', outline='#00E5FF', width=1.8, dash=(5, 3), tags='overlay',
                        )
                    else:
                        canvas.create_line(*flat, fill='#00E5FF', width=2, dash=(4, 3), tags='overlay')
                for px, py in spts:
                    canvas.create_oval(px - 3.5, py - 3.5, px + 3.5, py + 3.5, fill='#00FF66', outline='#000000', tags='overlay')
                if st['measure_locked'] and len(mpts) >= 3:
                    res = ce.measure_polygon_area(mpts)
                    st['measure_text'] = f"Area={res['area']:,.3f}  |  Perimeter={res['perimeter']:,.3f}"
                    orig_spts = [_w2s(wx, wy) for wx, wy in mpts]
                    cx_s = sum(p[0] for p in orig_spts) / len(orig_spts)
                    cy_s = sum(p[1] for p in orig_spts) / len(orig_spts)
                    _draw_badge(cx_s, cy_s, f"Area = {res['area']:,.3f}\nP = {res['perimeter']:,.3f}", '#00FF66', '#00E5FF')
                elif len(live_pts) >= 3:
                    res = ce.measure_polygon_area(live_pts)
                    st['measure_text'] = f"Area={res['area']:,.3f}  |  Perimeter={res['perimeter']:,.3f}  [Enter لتثبيت المساحة]"

        def _finish_area_measure(_event=None):
            if st['tool'] != 'measure_area' or _active_layout() is None:
                return
            raw_pts = list(st['measure_pts'])
            pts = []
            for pt in raw_pts:
                if not pts or math.hypot(pt[0] - pts[-1][0], pt[1] - pts[-1][1]) > 1e-6:
                    pts.append(pt)
            if len(pts) == 2:
                # إذا نقر المستخدم ركنين متقابلين وضغط Enter نعتبرهما مستطيلاً كاملاً
                (x0, y0), (x1, y1) = pts[0], pts[1]
                if abs(x1 - x0) > 1e-6 and abs(y1 - y0) > 1e-6:
                    pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
            if len(pts) >= 3:
                st['measure_pts'] = pts
                st['measure_kind'] = 'area'
                st['measure_locked'] = True
                res = ce.measure_polygon_area(pts)
                st['measure_text'] = f"Area={res['area']:,.3f}  |  Perimeter={res['perimeter']:,.3f}"
                _draw_overlays()
                _update_status()

        def _zoom_extents():
            ldata = _active_layout()
            cw = max(200, canvas.winfo_width())
            ch = max(160, canvas.winfo_height())
            st['view_scope'] = 'fit'
            st['zoom_window_extents'] = None
            if ldata is not None:
                ext = ce.compute_visible_extents(ldata, st['visible_layers'])
                center, zoom = ce.fit_zoom_and_center(ext, cw, ch)
                st['center'] = center
                st['zoom'] = zoom
                st['fit_zoom'] = zoom
            else:
                st['fallback_zoom'] = 1.0
                st['fallback_pan'] = [0.0, 0.0]
            _render_scene()

        def _zoom_by(factor, anchor_xy=None):
            st['view_scope'] = 'custom'
            st['zoom_window_extents'] = None
            if _active_layout() is None:
                st['fallback_zoom'] = max(0.3, min(6.0, st['fallback_zoom'] * factor))
                _render_scene()
                return
            cw = max(64, canvas.winfo_width())
            ch = max(64, canvas.winfo_height())
            ax, ay = anchor_xy if anchor_xy else (cw / 2.0, ch / 2.0)
            wx, wy = _s2w(ax, ay)
            new_z = st['zoom'] * factor
            min_z = st['fit_zoom'] * 0.05
            max_z = st['fit_zoom'] * 400.0
            new_z = max(min_z, min(max_z, new_z))
            st['zoom'] = new_z
            st['center'] = (wx - (ax - cw / 2.0) / new_z, wy - (ch / 2.0 - ay) / new_z)
            _render_scene()

        def _clear_measure():
            st['measure_kind'] = None
            st['measure_pts'] = []
            st['measure_locked'] = False
            st['measure_text'] = ''
            st['area_box_start'] = None
            st['area_box_cur'] = None
            _draw_overlays()
            _update_status()

        def _toggle_bg():
            st['bg_mode'] = 'light' if st['bg_mode'] != 'light' else 'dark'
            bg_btn.configure(text=RLM + ('🌙 خلفية سوداء' if st['bg_mode'] == 'light' else '☀ خلفية بيضاء'))
            canvas.configure(bg='#FFFFFF' if st['bg_mode'] == 'light' else '#0B0F14')
            _render_scene()

        def _toggle_mono():
            st['monochrome'] = not st['monochrome']
            mono_btn.configure(
                text=RLM + ('⬛ أبيض وأسود' if st['monochrome'] else '🎨 ألوان'),
                bg=BG_SELECTED if st['monochrome'] else BG_VOID,
                fg=ACCENT_MATRIX if st['monochrome'] else FG_PRIMARY,
            )
            _render_scene()

        def _toggle_text():
            st['show_text'] = not st['show_text']
            txt_btn.configure(bg=BG_SELECTED if st['show_text'] else BG_VOID,
                              fg=ACCENT_MATRIX if st['show_text'] else FG_MUTED)
            _render_scene()

        def _toggle_layers_panel():
            st['layers_visible'] = not st['layers_visible']
            if st['layers_visible']:
                layers_panel.grid()
                lyr_btn.configure(bg=BG_SELECTED, fg=ACCENT_CYAN)
            else:
                layers_panel.grid_remove()
                lyr_btn.configure(bg=BG_VOID, fg=FG_MUTED)
            win.after(30, _render_scene)

        def _set_all_layers(visible):
            ldata = _active_layout()
            if not ldata:
                return
            st['visible_layers'] = set(ldata.layers.keys()) if visible else set()
            _rebuild_layers_list()
            _render_scene()

        def _isolate_selected_layer(target_iid=None):
            ldata = _active_layout()
            if not ldata:
                return
            iid = target_iid
            if not iid:
                sel = layers_tv.selection()
                iid = sel[0] if sel else None
            if not iid or iid not in ldata.layers:
                return
            if st['visible_layers'] == {iid}:
                st['visible_layers'] = {k for k, v in ldata.layers.items() if v.get('on', True)} or set(ldata.layers.keys())
            else:
                st['visible_layers'] = {iid}
            _rebuild_layers_list()
            _render_scene()

        def _layer_status_glyph(info, is_vis):
            if is_vis:
                return '✓'
            if info.get('frozen'):
                return '❄'
            if info.get('off'):
                return '○'
            return ' '

        def _readable_layer_hex(rgb):
            r, g, b = int(rgb[0]), int(rgb[1]), int(rgb[2])
            luma = 0.299 * r + 0.587 * g + 0.114 * b
            if luma < 85:
                if b > 150 and r < 80 and g < 80:
                    return '#58a6ff'
                r = min(255, int(r * 0.45 + 150))
                g = min(255, int(g * 0.45 + 155))
                b = min(255, int(b * 0.45 + 165))
            return f'#{r:02x}{g:02x}{b:02x}'

        def _rebuild_layers_list(*_):
            for iid in layers_tv.get_children():
                layers_tv.delete(iid)
            ldata = _active_layout()
            if not ldata:
                lcount_var.set('0')
                return
            flt = lsearch_var.get().strip().casefold()
            items = sorted(ldata.layers.values(), key=lambda x: (-x['count'], x['name'].casefold()))
            lcount_var.set(f"{len(st['visible_layers'])}/{len(ldata.layers)}")
            for info in items:
                lname = info['name']
                if flt and flt not in lname.casefold():
                    continue
                on = lname in st['visible_layers']
                fg_hex = _readable_layer_hex(info['color'])
                tag_name = f'lyr_{fg_hex[1:]}'
                layers_tv.tag_configure(tag_name, foreground=fg_hex, background=BG_PANEL)
                layers_tv.insert(
                    '', 'end', iid=lname,
                    values=(_layer_status_glyph(info, on), f'  {lname}', str(info['count'])),
                    tags=(tag_name if on else 'layer_off',),
                )

        def _on_layer_click(event):
            iid = layers_tv.identify_row(event.y)
            if not iid:
                return
            ldata = _active_layout()
            if not ldata or iid not in ldata.layers:
                return
            if iid in st['visible_layers']:
                st['visible_layers'].discard(iid)
                on = False
            else:
                st['visible_layers'].add(iid)
                on = True
            info = ldata.layers[iid]
            fg_hex = _readable_layer_hex(info['color'])
            tag_name = f'lyr_{fg_hex[1:]}'
            layers_tv.tag_configure(tag_name, foreground=fg_hex, background=BG_PANEL)
            layers_tv.item(iid, values=(_layer_status_glyph(info, on), f'  {iid}', str(info['count'])),
                           tags=(tag_name if on else 'layer_off',))
            lcount_var.set(f"{len(st['visible_layers'])}/{len(ldata.layers)}")
            _render_scene()

        def _on_layer_double_click(event):
            iid = layers_tv.identify_row(event.y)
            if iid:
                _isolate_selected_layer(iid)

        layers_tv.bind('<ButtonRelease-1>', _on_layer_click)
        layers_tv.bind('<Double-Button-1>', _on_layer_double_click)
        lsearch_var.trace_add('write', _rebuild_layers_list)

        def _switch_layout(name):
            doc = st['doc']
            if not doc or name not in doc.layouts:
                return
            st['layout_name'] = name
            ldata = doc.layouts[name]
            st['visible_layers'] = {k for k, v in ldata.layers.items() if v.get('on', True)} or set(ldata.layers.keys())
            _rebuild_layout_tabs()
            _rebuild_layers_list()
            _zoom_extents()

        def _rebuild_layout_tabs():
            for w in layouts_bar.winfo_children():
                w.destroy()
            doc = st['doc']
            if not doc:
                return
            order = doc.layout_order
            shown_tabs = order if len(order) <= 5 else order[:4]
            for lname in shown_tabs:
                active = (lname == st['layout_name'])
                b = tk.Button(layouts_bar, text=lname, command=lambda n=lname: _switch_layout(n),
                              bg=BG_SELECTED if active else BG_VOID,
                              fg=ACCENT_MATRIX if active else FG_MUTED,
                              relief='solid', borderwidth=1, font=(MONO_FONT, 8, 'bold'), padx=8, pady=2, cursor='hand2')
                b._rasd_no_translate = True
                b.pack(side='right', padx=2)
            if len(order) > 5:
                combo_var = tk.StringVar(value=st['layout_name'])
                combo_var._rasd_no_translate = True
                cb = ttk.Combobox(layouts_bar, textvariable=combo_var, values=tuple(order),
                                  state='readonly', width=22, style='Office.TCombobox')
                cb._rasd_no_translate = True
                cb.pack(side='right', padx=(4, 2))
                cb.bind('<<ComboboxSelected>>', lambda _e: _switch_layout(combo_var.get()))

        # -------------------------------------------------------------------
        # التصدير فائق الدقة (حسب نافذة الزوم الحالية أو اللوحة الكاملة Fit) والطباعة
        # -------------------------------------------------------------------
        def _resolve_export_region(ldata):
            """يعيد (target_extents, pad_ratio, is_window_crop) حسب وضع العرض الحالي (Zoom Window / Custom / Fit)."""
            if st['view_scope'] == 'zoom_window' and st['zoom_window_extents'] is not None:
                return st['zoom_window_extents'], 0.0, True
            if st['view_scope'] == 'custom':
                cw = max(64, canvas.winfo_width())
                ch = max(64, canvas.winfo_height())
                w0 = _s2w(0, ch)
                w1 = _s2w(cw, 0)
                ext = (min(w0[0], w1[0]), min(w0[1], w1[1]), max(w0[0], w1[0]), max(w0[1], w1[1]))
                return ext, 0.0, True
            return ce.compute_visible_extents(ldata, st['visible_layers']), 0.015, False

        def _capture_ultra_hd_png():
            ldata = _active_layout()
            if ldata is not None:
                ext, pad_r, _is_win = _resolve_export_region(ldata)
                return ce.render_cad_ultra_hd_image(
                    ldata,
                    target_extents=ext,
                    visible_layers=st['visible_layers'],
                    bg_mode=st['bg_mode'],
                    monochrome=st['monochrome'],
                    show_text=st['show_text'],
                    long_side_px=5200,
                    pad_ratio=pad_r,
                )
            if st['fallback_img'] is not None:
                return st['fallback_img'].copy()
            return None

        def _export_png():
            if _active_layout() is None and st['fallback_img'] is None:
                return
            suffix = '_window' if st['view_scope'] != 'fit' else ''
            out = filedialog.asksaveasfilename(
                parent=win, title='تصدير اللوحة كصورة PNG فائقة الدقة',
                defaultextension='.png', initialfile=f"{st['path'].stem}{suffix}.png",
                filetypes=[('PNG Image', '*.png')],
            )
            if not out:
                return
            prev_note = mode_var.get()
            try:
                mode_var.set(tr('جارٍ تصدير صورة PNG فائقة الدقة...'))
                win.configure(cursor='watch')
                win.update_idletasks()
                img = _capture_ultra_hd_png()
                if img is not None:
                    img.save(out, 'PNG')
                    messagebox.showinfo('تم التصدير', f'تم حفظ الصورة فائقة الدقة ({img.width}×{img.height}) بنجاح:\n{out}', parent=win)
            finally:
                if win.winfo_exists():
                    win.configure(cursor='')
                    mode_var.set(prev_note)

        def _export_pdf():
            ldata = _active_layout()
            if ldata is None and st['fallback_img'] is None:
                return
            suffix = '_window' if st['view_scope'] != 'fit' else ''
            out = filedialog.asksaveasfilename(
                parent=win, title='تصدير اللوحة إلى PDF فيكتوري فائق الدقة',
                defaultextension='.pdf', initialfile=f"{st['path'].stem}{suffix}.pdf",
                filetypes=[('PDF File', '*.pdf')],
            )
            if not out:
                return
            prev_note = mode_var.get()
            try:
                mode_var.set(tr('جارٍ تصدير ملف PDF فيكتوري بكامل التفاصيل...'))
                win.configure(cursor='watch')
                win.update_idletasks()
                if ldata is not None:
                    ext, pad_r, _is_win = _resolve_export_region(ldata)
                    ce.export_cad_vector_pdf(
                        ldata,
                        out,
                        target_extents=ext,
                        visible_layers=st['visible_layers'],
                        bg_mode=st['bg_mode'],
                        monochrome=st['monochrome'],
                        show_text=st['show_text'],
                        pad_ratio=pad_r,
                    )
                else:
                    ce.export_cad_to_pdf(st['fallback_img'], out)
                messagebox.showinfo('تم التصدير', f'تم حفظ ملف PDF الفيكتوري فائق الدقة بنجاح:\n{out}', parent=win)
            finally:
                if win.winfo_exists():
                    win.configure(cursor='')
                    mode_var.set(prev_note)

        def _print_cad():
            ldata = _active_layout()
            if ldata is None and st['fallback_img'] is None:
                return
            tmp_dir = Path(tempfile.gettempdir()) / 'rasd_cad_print'
            tmp_dir.mkdir(parents=True, exist_ok=True)
            out_pdf = tmp_dir / f"{st['path'].stem}_cad_print.pdf"
            prev_note = mode_var.get()
            try:
                mode_var.set(tr('جارٍ تجهيز اللوحة للطباعة بدقة فائقة...'))
                win.configure(cursor='watch')
                win.update_idletasks()
                if ldata is not None:
                    ext, pad_r, _is_win = _resolve_export_region(ldata)
                    ce.export_cad_vector_pdf(
                        ldata,
                        out_pdf,
                        target_extents=ext,
                        visible_layers=st['visible_layers'],
                        bg_mode=st['bg_mode'],
                        monochrome=st['monochrome'],
                        show_text=st['show_text'],
                        pad_ratio=pad_r,
                    )
                else:
                    ce.export_cad_to_pdf(st['fallback_img'], out_pdf)
            finally:
                if win.winfo_exists():
                    win.configure(cursor='')
                    mode_var.set(prev_note)
            if hasattr(self, 'open_quick_print'):
                self.open_quick_print(paths=[out_pdf])

        def _open_external():
            try:
                os.startfile(str(st['path']))
            except OSError as err:
                messagebox.showerror('تعذر الفتح', str(err), parent=win)

        def _pick_converter():
            chosen = filedialog.askopenfilename(
                parent=win,
                title='اختر ملف ODAFileConverter.exe أو accoreconsole.exe',
                filetypes=[('CAD Converter Executable', '*.exe')],
            )
            if not chosen:
                return
            ce.save_dwg_converter_path(chosen)
            banner.pack_forget()
            _start_async_load()

        tk.Button(banner, text=RLM + '⚙ ربط محوّل DWG...', command=_pick_converter,
                  bg=BG_HEADER, fg=ACCENT_MATRIX, relief='solid', borderwidth=1,
                  font=(TERM_FONT, 8, 'bold'), padx=10, pady=3, cursor='hand2').pack(side='left', padx=8, pady=4)

        # -------------------------------------------------------------------
        # أحداث الماوس على الـ Canvas
        # -------------------------------------------------------------------
        def _on_press(e):
            canvas.focus_set()
            if _active_layout() is None and st['fallback_img'] is None:
                return
            if st['tool'] == 'pan':
                st['drag'] = {'mode': 'pan', 'sx': e.x, 'sy': e.y, 'last_x': e.x, 'last_y': e.y,
                              'orig_center': st['center'], 'orig_fb': list(st['fallback_pan'])}
            elif st['tool'] == 'zoom_window' and _active_layout() is not None:
                st['zoom_box_start'] = (e.x, e.y)
                st['drag_cur'] = (e.x, e.y)
            elif st['tool'] == 'measure_dist' and _active_layout() is not None:
                wx, wy = _s2w(e.x, e.y)
                st['measure_kind'] = 'dist'
                if st['measure_locked'] or len(st['measure_pts']) >= 2:
                    st['measure_pts'] = [(wx, wy)]
                    st['measure_locked'] = False
                    st['measure_text'] = ''
                elif not st['measure_pts']:
                    st['measure_pts'] = [(wx, wy)]
                else:
                    st['measure_pts'].append((wx, wy))
                    st['measure_locked'] = True
                    res = ce.measure_distance(st['measure_pts'][0], st['measure_pts'][1])
                    st['measure_text'] = f"L={res['dist']:,.3f}  (ΔX={res['dx']:.2f}, ΔY={res['dy']:.2f}, ∠={res['angle_deg']:.1f}°)"
                _draw_overlays()
                _update_status()
            elif st['tool'] == 'measure_area' and _active_layout() is not None:
                st['measure_kind'] = 'area'
                st['area_box_start'] = (e.x, e.y)
                st['area_box_cur'] = (e.x, e.y)

        def _on_motion(e):
            if _active_layout() is not None:
                st['hover_world'] = _s2w(e.x, e.y)
            if st['drag'] and st['drag']['mode'] == 'pan':
                dx = e.x - st['drag']['last_x']
                dy = e.y - st['drag']['last_y']
                st['drag']['last_x'] = e.x
                st['drag']['last_y'] = e.y
                if st['img_item']:
                    canvas.move(st['img_item'], dx, dy)
                return
            if st['tool'] == 'zoom_window' and st['zoom_box_start']:
                st['drag_cur'] = (e.x, e.y)
                _draw_overlays()
            elif st['tool'] == 'measure_area' and st['area_box_start']:
                st['area_box_cur'] = (e.x, e.y)
                _draw_overlays()
            elif st['tool'] in ('measure_dist', 'measure_area') and st['measure_pts'] and not st['measure_locked']:
                _draw_overlays()
            _update_status()

        def _on_release(e):
            if st['drag'] and st['drag']['mode'] == 'pan':
                total_dx = e.x - st['drag']['sx']
                total_dy = e.y - st['drag']['sy']
                if abs(total_dx) > 2 or abs(total_dy) > 2:
                    st['view_scope'] = 'custom'
                    st['zoom_window_extents'] = None
                if _active_layout() is not None:
                    z = st['zoom'] or 1.0
                    ocx, ocy = st['drag']['orig_center']
                    st['center'] = (ocx - total_dx / z, ocy + total_dy / z)
                else:
                    st['fallback_pan'] = [st['drag']['orig_fb'][0] + total_dx, st['drag']['orig_fb'][1] + total_dy]
                st['drag'] = None
                _render_scene()
            elif st['tool'] == 'zoom_window' and st['zoom_box_start'] and _active_layout() is not None:
                x0, y0 = st['zoom_box_start']
                x1, y1 = e.x, e.y
                st['zoom_box_start'] = None
                st['drag_cur'] = None
                if abs(x1 - x0) > 10 and abs(y1 - y0) > 10:
                    w0 = _s2w(x0, y0)
                    w1 = _s2w(x1, y1)
                    ext = (min(w0[0], w1[0]), min(w0[1], w1[1]), max(w0[0], w1[0]), max(w0[1], w1[1]))
                    cw = max(64, canvas.winfo_width())
                    ch = max(64, canvas.winfo_height())
                    st['center'], st['zoom'] = ce.fit_zoom_and_center(ext, cw, ch, padding=0.96)
                    st['view_scope'] = 'zoom_window'
                    st['zoom_window_extents'] = ext
                    _set_tool('pan')
                    _render_scene()
                else:
                    _draw_overlays()
            elif st['tool'] == 'measure_area' and st['area_box_start'] and _active_layout() is not None:
                ax0, ay0 = st['area_box_start']
                ax1, ay1 = e.x, e.y
                st['area_box_start'] = None
                st['area_box_cur'] = None
                if abs(ax1 - ax0) > 6 and abs(ay1 - ay0) > 6:
                    # سحب مستطيل مباشر -> يحسب المساحة ويعرضها على اللوحة فورًا (وتظل مثبتة أيضًا عند ضغط Enter)
                    w0 = _s2w(ax0, ay0)
                    w1 = _s2w(ax1, ay1)
                    st['measure_pts'] = [(w0[0], w0[1]), (w1[0], w0[1]), (w1[0], w1[1]), (w0[0], w1[1])]
                    st['measure_locked'] = True
                    res = ce.measure_polygon_area(st['measure_pts'])
                    st['measure_text'] = f"Area={res['area']:,.3f}  |  Perimeter={res['perimeter']:,.3f}"
                else:
                    # نقرة نقطة لمضلع -> تضاف النقطة وعند ضغط Enter (أو كليك يمين) تُغلق المساحة وتظهر على اللوحة
                    wx, wy = _s2w(ax1, ay1)
                    if st['measure_locked']:
                        st['measure_pts'] = [(wx, wy)]
                        st['measure_locked'] = False
                        st['measure_text'] = tr('حدد بقية النقاط ثم اضغط Enter لإظهار المساحة')
                    else:
                        st['measure_pts'].append((wx, wy))
                _draw_overlays()
                _update_status()

        def _on_right_click(_e):
            _finish_area_measure()

        def _on_mid_press(e):
            st['drag'] = {'mode': 'pan', 'sx': e.x, 'sy': e.y, 'last_x': e.x, 'last_y': e.y,
                          'orig_center': st['center'], 'orig_fb': list(st['fallback_pan'])}

        def _on_wheel(e):
            if getattr(e, 'x_root', None) is not None and getattr(e, 'y_root', None) is not None:
                try:
                    target = win.winfo_containing(e.x_root, e.y_root)
                except tk.TclError:
                    target = None
                if target is layers_tv:
                    step = int(-e.delta / 120) or (-1 if e.delta > 0 else 1)
                    try:
                        layers_tv.yview_scroll(step, 'units')
                    except tk.TclError:
                        pass
                    return 'break'
                if target is not None and target is not canvas:
                    return None
            factor = 1.18 if e.delta > 0 else 0.85
            st['view_scope'] = 'custom'
            st['zoom_window_extents'] = None
            try:
                ex = (e.x_root - canvas.winfo_rootx()) if getattr(e, 'x_root', None) is not None else e.x
                ey = (e.y_root - canvas.winfo_rooty()) if getattr(e, 'y_root', None) is not None else e.y
            except Exception:
                ex, ey = e.x, e.y
            if _active_layout() is not None:
                cw = max(64, canvas.winfo_width())
                ch = max(64, canvas.winfo_height())
                wx, wy = _s2w(ex, ey)
                new_z = max(st['fit_zoom'] * 0.05, min(st['fit_zoom'] * 400.0, st['zoom'] * factor))
                st['zoom'] = new_z
                st['center'] = (wx - (ex - cw / 2.0) / new_z, wy - (ch / 2.0 - ey) / new_z)
                _show_instant_zoom_preview()
            else:
                st['fallback_zoom'] = max(0.3, min(6.0, st['fallback_zoom'] * factor))
            for jk in ('wheel_job', 'hq_job'):
                if st[jk]:
                    try:
                        win.after_cancel(st[jk])
                    except tk.TclError:
                        pass
                    st[jk] = None
            if _active_layout() is not None:
                st['wheel_job'] = win.after(45, lambda: _render_scene(fast_lod=True))
                st['hq_job'] = win.after(190, lambda: _render_scene(fast_lod=False))
            else:
                st['wheel_job'] = win.after(45, _render_scene)
            return 'break'

        def _on_configure(_e):
            if st['resize_job']:
                try:
                    win.after_cancel(st['resize_job'])
                except tk.TclError:
                    pass
            if not st['has_fit_once'] and canvas.winfo_width() > 80 and (st['doc'] is not None or st['fallback_img'] is not None):
                st['has_fit_once'] = True
                st['resize_job'] = win.after(40, _zoom_extents)
            else:
                st['resize_job'] = win.after(60, _render_scene)

        canvas.bind('<ButtonPress-1>', _on_press)
        canvas.bind('<B1-Motion>', _on_motion)
        canvas.bind('<ButtonRelease-1>', _on_release)
        canvas.bind('<Double-Button-1>', _finish_area_measure)
        canvas.bind('<Motion>', _on_motion)
        canvas.bind('<Button-3>', _on_right_click)
        canvas.bind('<ButtonPress-2>', _on_mid_press)
        canvas.bind('<Double-Button-2>', lambda _e: _zoom_extents())
        canvas.bind('<B2-Motion>', _on_motion)
        canvas.bind('<ButtonRelease-2>', _on_release)
        def _on_win_wheel(e):
            try:
                target = win.winfo_containing(e.x_root, e.y_root)
            except tk.TclError:
                target = None
            if target is canvas or target is None:
                return _on_wheel(e)
            return None

        def _on_canvas_enter(_e):
            try:
                if win.focus_get() is not lsearch_ent:
                    canvas.focus_set()
            except tk.TclError:
                pass

        canvas.bind('<MouseWheel>', _on_wheel)
        canvas.bind('<Enter>', _on_canvas_enter)
        canvas.bind('<Configure>', _on_configure)
        win.bind('<MouseWheel>', _on_win_wheel)
        win.bind('<Return>', _finish_area_measure)
        win.bind('<KP_Enter>', _finish_area_measure)
        win.bind('<Escape>', lambda _e: _set_tool('pan'))

        # -------------------------------------------------------------------
        # التحميل الخلفي للوحة (DXF مباشر أو تحويل DWG مع fallback عبر Queue آمن للخيوط)
        # -------------------------------------------------------------------
        load_q = queue.Queue()

        def _poll_load():
            if st['closed'] or not win.winfo_exists():
                return
            try:
                while True:
                    tok, img, r_center, r_zoom, skey, off_xy = render_q.get_nowait()
                    st['render_running'] = False
                    if img is not None and tok == st['render_token']:
                        st['rendered_img'] = img
                        st['rendered_center'] = r_center
                        st['rendered_zoom'] = r_zoom
                        st['rendered_key'] = skey
                        _apply_canvas_image(img, offset_xy=off_xy)
                    if st['render_pending'] is not None:
                        next_req = st['render_pending']
                        st['render_pending'] = None
                        _launch_render_task(next_req)
            except queue.Empty:
                pass
            try:
                while True:
                    tok, doc, fb_img, note, need_banner = load_q.get_nowait()
                    if tok != st['load_token']:
                        continue
                    st['doc'] = doc
                    st['fallback_img'] = fb_img
                    mode_var.set(note)
                    if need_banner:
                        banner.pack(fill='x', padx=6, pady=2, before=tbar)
                    else:
                        banner.pack_forget()
                    if doc is not None:
                        st['has_fit_once'] = canvas.winfo_width() > 80
                        _switch_layout(doc.layout_order[0])
                    else:
                        st['has_fit_once'] = canvas.winfo_width() > 80
                        _rebuild_layout_tabs()
                        _rebuild_layers_list()
                        _zoom_extents()
            except queue.Empty:
                pass
            if not st['closed'] and win.winfo_exists():
                busy = st['render_running'] or st['render_pending'] is not None or (st['doc'] is None and st['fallback_img'] is None)
                win.after(25 if busy else 120, _poll_load)

        def _show_viewer_loading():
            if st['closed'] or not canvas.winfo_exists():
                return
            cw = max(240, canvas.winfo_width() or 860)
            ch = max(200, canvas.winfo_height() or 580)
            canvas.delete('all')
            canvas.create_text(cw // 2, ch // 2 - 12, text=RLM + tr('جارٍ تحميل اللوحة الهندسية...'),
                               fill=ACCENT_CYAN, font=(TERM_FONT, 12, 'bold'))
            canvas.create_text(cw // 2, ch // 2 + 18, text=p.name, fill=FG_PRIMARY, font=(MONO_FONT, 9))

        def _start_async_load():
            st['load_token'] += 1
            tok = st['load_token']
            mode_var.set(tr('جارٍ تحميل اللوحة الهندسية...'))
            win.after(20, _show_viewer_loading)

            def _run_zero_gil_prep(target_p):
                if getattr(sys, 'frozen', False):
                    cmd = [sys.executable, '--prepare-cad-geom', str(target_p)]
                else:
                    main_py = Path(__file__).resolve().parent / 'main.py'
                    cmd = [sys.executable, str(main_py), '--prepare-cad-geom', str(target_p)]
                flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
                try:
                    import system_profile as sp
                    pol = sp.compute_resource_policy()
                    if pol.get('on_battery') or pol.get('low_headroom'):
                        flags |= int(pol.get('bg_priority_class', 0x00004000))
                except Exception:
                    pass
                proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)
                st['prep_proc'] = proc
                try:
                    while proc.poll() is None:
                        if st['closed']:
                            ce._kill_process_tree(proc)
                            return False
                        time.sleep(0.08)
                    return proc.returncode == 0
                finally:
                    if st.get('prep_proc') is proc:
                        st['prep_proc'] = None

            def _worker():
                ext = p.suffix.lower()
                doc = None
                fb_img = None
                note = ''
                need_banner = False
                err_reason = ''
                cancel_fn = lambda: st['closed']
                huge_inproc_guard = 15 * 1024 * 1024
                if ext == '.dxf':
                    try:
                        fsize = p.stat().st_size
                        gpath = ce._geom_cache_path(p)
                        if not (gpath and gpath.is_file()) and fsize > 250_000:
                            _run_zero_gil_prep(p)
                        if st['closed']:
                            return
                        if fsize > huge_inproc_guard and not (gpath and gpath.is_file()):
                            note = tr('تعذر تجهيز اللوحة الضخمة ضمن حدود الذاكرة المتاحة')
                        else:
                            inc_ps = fsize <= 45 * 1024 * 1024
                            doc = ce.load_cad_document(p, source_kind='dxf', include_paperspace=inc_ps, cancel_check=cancel_fn)
                            note = tr('وضع الرسم الهندسي الكامل (DXF)')
                    except Exception as err:
                        note = f'DXF Error: {str(err)[:60]}'
                else:  # .dwg
                    # نتحقق أولًا إن كان الكاش الثنائي جاهزًا، وإلا نشغّل التحضير في عملية مستقلة (Zero-GIL)
                    try:
                        import system_profile as sp
                        _on_bat = bool(sp.compute_resource_policy().get('on_battery', False))
                    except Exception:
                        _on_bat = False
                    dxf_path, conv_kind, err_reason = ce.convert_dwg_to_dxf_cached(
                        p,
                        proc_callback=lambda pr: st.__setitem__('prep_proc', pr),
                        low_priority=_on_bat,
                    )
                    if st['closed']:
                        return
                    if dxf_path:
                        dxf_size = dxf_path.stat().st_size
                        gpath = ce._geom_cache_path(dxf_path)
                        if not (gpath and gpath.is_file()) and dxf_size > 250_000:
                            _run_zero_gil_prep(dxf_path)
                        if st['closed']:
                            return
                        if dxf_size > huge_inproc_guard and not (gpath and gpath.is_file()):
                            err_reason = tr('اللوحة ضخمة جدًا وتعذر تجهيز كاشها ضمن حدود الذاكرة')
                        else:
                            try:
                                inc_ps = dxf_size <= 45 * 1024 * 1024
                                doc = ce.load_cad_document(dxf_path, source_kind='dwg_dxf', converter_kind=conv_kind, include_paperspace=inc_ps, cancel_check=cancel_fn)
                                note = f"{tr('وضع الرسم الهندسي الكامل')} ({conv_kind.upper()})"
                            except Exception as err:
                                note = str(err)[:60]
                    if doc is None and not st['closed']:
                        need_banner = True
                        if hasattr(self, '_extract_dwg_thumbnail'):
                            try:
                                fb_img, note = self._extract_dwg_thumbnail(p, token=None)
                            except Exception:
                                fb_img = None
                        if fb_img is None and hasattr(self, '_windows_shell_thumbnail'):
                            try:
                                fb_img = self._windows_shell_thumbnail(p, 512)
                            except Exception:
                                fb_img = None
                        if fb_img is None and hasattr(self, 'make_card'):
                            fb_img = self.make_card(p.name, 'لوحة AutoCAD DWG', err_reason or note or 'تعذر استخراج معاينة مضمنة.')
                        note = err_reason or note or tr('معاينة الصورة المضمنة')
                if not st['closed']:
                    load_q.put((tok, doc, fb_img, note, need_banner))

            threading.Thread(target=_worker, daemon=True).start()

        def _rebuild_cad_cache():
            if st['closed']:
                return
            if st.get('prep_proc') is not None:
                try:
                    ce._kill_process_tree(st['prep_proc'])
                except Exception:
                    pass
                st['prep_proc'] = None
            st['render_token'] += 1
            st['render_pending'] = None
            st['render_running'] = False
            st['doc'] = None
            st['fallback_img'] = None
            st['rendered_img'] = None
            st['rendered_key'] = None
            st['has_fit_once'] = False
            try:
                ce.clear_cad_file_cache(p)
            except Exception:
                pass
            _start_async_load()

        _set_tool('pan')
        win.after(25, _poll_load)
        _start_async_load()
        win.focus_force()
        canvas.focus_set()
        return win
