# Rasd - شريط الإشارات المرجعية والوصول السريع بأسلوب المتصفح (Bookmarks Bar) للبرامج والمواقع
import ctypes
import hashlib
import shutil
import threading
import urllib.parse

from common import *
import storage as _storage
from storage import *
from theme import mix


GLOBAL_BOOKMARK_SCOPE = '__GLOBAL__'
SETTING_BOOKMARKS_VISIBLE = 'bookmarks_bar_visible'


def _bookmark_icon_cache_dir():
    """يعيد مجلد كاش أيقونات شريط الإشارات داخل app_cache_dir مع مسار احتياطي آمن."""
    if hasattr(_storage, 'app_cache_dir'):
        try:
            return _storage.app_cache_dir('bookmark_icons')
        except Exception:
            pass
    p = BASE / '.rasd_data' / 'bookmark_icons'
    try:
        p.mkdir(parents=True, exist_ok=True)
    except OSError:
        p = Path(os.environ.get('LOCALAPPDATA', str(BASE))) / 'Rasd' / '.rasd_data' / 'bookmark_icons'
        try:
            p.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
    return p


def _hicon_to_pil_image(hicon, target_size=18):
    """يحوّل مقبض أيقونة ويندوز HICON إلى صورة PIL.Image RGBA عالية الوضوح عبر GetDIBits."""
    if not hicon or os.name != 'nt':
        return None
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    sz = 32

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ('biSize', wintypes.DWORD), ('biWidth', ctypes.c_long), ('biHeight', ctypes.c_long),
            ('biPlanes', wintypes.WORD), ('biBitCount', wintypes.WORD), ('biCompression', wintypes.DWORD),
            ('biSizeImage', wintypes.DWORD), ('biXPelsPerMeter', ctypes.c_long),
            ('biYPelsPerMeter', ctypes.c_long), ('biClrUsed', wintypes.DWORD), ('biClrImportant', wintypes.DWORD),
        ]

    hdc = user32.GetDC(0)
    mem_dc = gdi32.CreateCompatibleDC(hdc)
    hbmp = gdi32.CreateCompatibleBitmap(hdc, sz, sz)
    old_bmp = gdi32.SelectObject(mem_dc, hbmp)
    try:
        user32.DrawIconEx(mem_dc, 0, 0, hicon, sz, sz, 0, None, 3)
        bmi = BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.biWidth = sz
        bmi.biHeight = -sz
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = 0
        buf = ctypes.create_string_buffer(sz * sz * 4)
        gdi32.SelectObject(mem_dc, old_bmp)
        old_bmp = None
        if not gdi32.GetDIBits(mem_dc, hbmp, 0, sz, buf, ctypes.byref(bmi), 0):
            return None
        raw_img = Image.frombuffer('RGBA', (sz, sz), buf.raw, 'raw', 'BGRA', 0, 1).copy()
        if raw_img.getextrema()[3][1] == 0:
            data = raw_img.getdata()
            raw_img.putdata([(r, g, b, 255 if (r, g, b) != (0, 0, 0) else 0) for r, g, b, _a in data])
        if raw_img.getextrema()[3][1] == 0:
            return None
        return raw_img.resize((target_size, target_size), Image.Resampling.LANCZOS)
    finally:
        if old_bmp:
            gdi32.SelectObject(mem_dc, old_bmp)
        gdi32.DeleteObject(hbmp)
        gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(0, hdc)


def _extract_windows_app_icon(path):
    """يستخرج أيقونة تطبيق ويندوز (.exe / .lnk) كصورة RGBA 18x18 مع تخزين مؤقت PNG."""
    raw_str = str(path or '').strip().strip('"')
    if not raw_str:
        return None
    p = Path(raw_str)
    if not p.exists():
        found = shutil.which(raw_str)
        if found:
            p = Path(found)
        else:
            return None

    cache_dir = _bookmark_icon_cache_dir()
    key_str = str(p.resolve() if p.exists() else p).lower()
    cache_file = cache_dir / f"app_{hashlib.sha256(key_str.encode('utf-8')).hexdigest()[:16]}.png"
    if cache_file.is_file():
        try:
            if cache_file.stat().st_mtime >= p.stat().st_mtime:
                with Image.open(cache_file) as cached:
                    return cached.convert('RGBA').resize((18, 18), Image.Resampling.LANCZOS)
        except Exception:
            pass

    if os.name != 'nt':
        return None

    try:
        from ctypes import wintypes
        shell32 = ctypes.windll.shell32
        user32 = ctypes.windll.user32
        hicon = None

        ext = p.suffix.lower()
        if ext in ('.exe', '.dll', '.ico'):
            h_large = wintypes.HICON()
            n_icons = shell32.ExtractIconExW(str(p), 0, ctypes.byref(h_large), None, 1)
            if n_icons and h_large:
                hicon = h_large

        if not hicon:
            class SHFILEINFOW(ctypes.Structure):
                _fields_ = [
                    ('hIcon', wintypes.HICON), ('iIcon', ctypes.c_int),
                    ('dwAttributes', wintypes.DWORD), ('szDisplayName', wintypes.WCHAR * 260),
                    ('szTypeName', wintypes.WCHAR * 80),
                ]
            shinfo = SHFILEINFOW()
            # SHGFI_ICON | SHGFI_LARGEICON (0x100) resolves .lnk targets and custom icons cleanly
            if shell32.SHGetFileInfoW(str(p), 0, ctypes.byref(shinfo), ctypes.sizeof(shinfo), 0x100) and shinfo.hIcon:
                hicon = shinfo.hIcon

        if not hicon:
            return None

        try:
            img = _hicon_to_pil_image(hicon, target_size=18)
        finally:
            user32.DestroyIcon(hicon)

        if img is not None:
            try:
                img.save(cache_file, 'PNG')
            except OSError:
                pass
        return img
    except Exception:
        return None


class WorkspaceMixin:
    """شريط الإشارات (Bookmarks Bar) أسفل التبويبات لتشغيل برامج الشغل والمواقع المهمة بنقرة واحدة."""

    def _make_fallback_bookmark_icon(self, kind):
        image = Image.new('RGBA', (16, 16), (0, 0, 0, 0))
        d = ImageDraw.Draw(image)
        color = ACCENT_CYAN if kind == 'link' else ACCENT_MATRIX
        d.rounded_rectangle((0, 0, 15, 15), radius=3, fill=BG_PANEL, outline=color, width=1)
        if kind == 'app':
            d.polygon([(5, 4), (12, 8), (5, 12)], fill=color)
        else:
            d.ellipse((3, 3, 12, 12), outline=color, width=1)
            d.line((3, 8, 12, 8), fill=color, width=1)
        return ImageTk.PhotoImage(image)

    def _extract_windows_app_icon(self, path):
        return _extract_windows_app_icon(path)

    def _extract_app_icon_image(self, path):
        return _extract_windows_app_icon(path)

    def get_workspace_icon(self, kind, path, on_ready=None):
        """يعيد أيقونة البرنامج أو الموقع فورًا دون تجميد الواجهة مع كاش محلي على القرص."""
        if not hasattr(self, 'workspace_icons_cache'):
            self.workspace_icons_cache = {}
        key = f'{kind}:{path}'
        if key in self.workspace_icons_cache:
            return self.workspace_icons_cache[key]

        if kind == 'app':
            img = self._extract_windows_app_icon(path)
            if img is None:
                self.workspace_icons_cache[key] = None
                return None
            photo = ImageTk.PhotoImage(img)
            self.workspace_icons_cache[key] = photo
            return photo

        # لمواقع الويب: افحص الكاش على القرص أولًا ثم حمّل في الخلفية عند الحاجة
        parse_path = path if '://' in path else 'https://' + path
        domain = (urllib.parse.urlparse(parse_path).netloc or urllib.parse.urlparse(parse_path).path.split('/')[0]).replace('www.', '').lower()
        cache_file = _bookmark_icon_cache_dir() / f"{hashlib.sha256(domain.encode('utf-8')).hexdigest()[:16]}.png" if domain else None
        if cache_file and cache_file.is_file():
            try:
                with Image.open(cache_file) as im:
                    photo = ImageTk.PhotoImage(im.convert('RGBA').resize((18, 18), Image.Resampling.LANCZOS))
                self.workspace_icons_cache[key] = photo
                return photo
            except Exception:
                pass

        fallback = self._make_fallback_bookmark_icon('link')
        self.workspace_icons_cache[key] = fallback

        if domain and on_ready is not None:
            def _fetch():
                try:
                    url = f'https://icons.duckduckgo.com/ip3/{domain}.ico'
                    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
                    with urllib.request.urlopen(req, timeout=2.5) as resp:
                        raw = resp.read()
                    im = Image.open(io.BytesIO(raw)).convert('RGBA').resize((18, 18), Image.Resampling.LANCZOS)
                    if cache_file:
                        try:
                            im.save(cache_file, 'PNG')
                        except OSError:
                            pass

                    def _apply():
                        try:
                            ph = ImageTk.PhotoImage(im)
                            self.workspace_icons_cache[key] = ph
                            on_ready(ph)
                        except Exception:
                            pass

                    self.after(0, _apply)
                except Exception:
                    pass

            threading.Thread(target=_fetch, name='rasd-favicon', daemon=True).start()

        return fallback

    def _bookmarks_query(self):
        """يجلب الإشارات العامة + إشارات المشروع الحالي (مع إزالة التكرار وترتيب التطبيقات ثم المواقع)."""
        proj = getattr(self, 'project', '') or ''
        rows = []
        with connect() as c:
            if proj:
                raw = c.execute(
                    'SELECT id, project, title, kind, path FROM workspace_tools '
                    'WHERE project=? OR project=? ORDER BY CASE WHEN project=? THEN 0 ELSE 1 END, kind, title',
                    (GLOBAL_BOOKMARK_SCOPE, proj, GLOBAL_BOOKMARK_SCOPE),
                ).fetchall()
            else:
                raw = c.execute(
                    'SELECT id, project, title, kind, path FROM workspace_tools '
                    'WHERE project=? ORDER BY kind, title',
                    (GLOBAL_BOOKMARK_SCOPE,),
                ).fetchall()
        seen = set()
        for r in raw:
            d = dict(r)
            sig = (d['kind'], str(d['path'] or '').strip().casefold())
            if sig in seen:
                continue
            seen.add(sig)
            rows.append(d)
        return rows

    def _launch_bookmark(self, kind, path):
        try:
            if kind == 'link':
                target = path if path.startswith(('http://', 'https://')) else 'https://' + path
                webbrowser.open(target)
            else:
                os.startfile(path)
            if getattr(self, 'project', None) and hasattr(self, 'log_activity'):
                self.log_activity('الإشارات السريعة', f'فتح {"موقع" if kind == "link" else "برنامج"}: {path}')
        except Exception as e:
            messagebox.showerror('خطأ', f'تعذر الفتح:\n{str(e)[:100]}', parent=self)

    def _build_bookmarks_bar(self):
        """يبني شريط الإشارات (Bookmarks Bar) أسفل شريط التبويبات مباشرة بأسلوب المتصفح."""
        if getattr(self, '_bookmarks_bar', None) and self._bookmarks_bar.winfo_exists():
            return self._bookmarks_bar

        bar_bg = mix(BG_VOID, BG_HEADER, 0.55)
        bar = tk.Frame(self, bg=bar_bg, height=30, highlightbackground=BORDER_DIM, highlightthickness=1)
        bar.pack_propagate(False)
        self._bookmarks_bar = bar

        actions = tk.Frame(bar, bg=bar_bg)
        actions.pack(side='left', fill='y', padx=(6, 4))
        self._bm_actions = actions

        self._bm_add_btn = tk.Button(
            actions,
            text=RLM + '＋ إشارة',
            command=lambda: self.manage_workspace_tools(focus_add=True),
            bg=BG_PANEL,
            fg=ACCENT_MATRIX,
            activebackground=BG_SELECTED,
            activeforeground=ACCENT_MATRIX,
            relief='solid',
            borderwidth=1,
            font=(TERM_FONT, 8, 'bold'),
            padx=8,
            pady=1,
            cursor='hand2',
        )
        self._bm_add_btn.pack(side='left', padx=(0, 3), pady=3)

        cv = tk.Canvas(bar, bg=bar_bg, height=28, highlightthickness=0, borderwidth=0)
        cv._no_global_scroll = True
        cv.pack(side='right', fill='both', expand=True, padx=(4, 4))
        inner = tk.Frame(cv, bg=bar_bg)
        cv.create_window((0, 0), window=inner, anchor='nw', tags='bm_inner')

        def _sync_cv(_e=None):
            if not cv.winfo_exists() or not inner.winfo_exists():
                return
            cw = max(80, cv.winfo_width())
            req_w = max(cw, inner.winfo_reqwidth())
            cv.itemconfig('bm_inner', width=req_w, height=28)
            cv.configure(scrollregion=(0, 0, req_w, 28))

        def _wheel(event):
            if cv.winfo_exists() and inner.winfo_reqwidth() > cv.winfo_width() + 4:
                cv.xview_scroll(int(-event.delta / 120), 'units')
                return 'break'
            return None

        inner.bind('<Configure>', _sync_cv)
        cv.bind('<Configure>', _sync_cv)
        cv.bind('<MouseWheel>', _wheel)
        inner.bind('<MouseWheel>', _wheel)

        self._bm_canvas = cv
        self._bm_inner = inner
        return bar

    def _bookmarks_is_enabled(self):
        try:
            return str(get_app_setting(SETTING_BOOKMARKS_VISIBLE, '1')) != '0'
        except Exception:
            return True

    def toggle_bookmarks_bar(self):
        want = not self._bookmarks_is_enabled()
        set_app_setting(SETTING_BOOKMARKS_VISIBLE, '1' if want else '0')
        v = getattr(self, '_current_view', None)
        if not v or v[0] not in ('show_lock_screen', 'show_welcome'):
            self._bookmarks_set_visible(want)
            if want:
                self._bookmarks_render()

    def _bookmarks_set_visible(self, visible):
        bar = getattr(self, '_bookmarks_bar', None)
        if not bar or not bar.winfo_exists():
            return
        want = bool(visible) and self._bookmarks_is_enabled()
        cur = bool(bar.winfo_manager())
        if want == cur:
            return
        if want:
            tb = getattr(self, '_tabbar', None)
            if tb and tb.winfo_exists() and tb.winfo_manager():
                bar.pack(fill='x', side='top', padx=2, pady=(0, 0), after=tb)
            else:
                tbar = getattr(self, '_titlebar', None)
                if tbar and tbar.winfo_exists():
                    bar.pack(fill='x', side='top', padx=2, pady=(0, 0), after=tbar)
                else:
                    bar.pack(fill='x', side='top', padx=2, pady=(0, 0))
        else:
            bar.pack_forget()

    def _bookmarks_restyle(self):
        bar = getattr(self, '_bookmarks_bar', None)
        if not bar or not bar.winfo_exists():
            return
        try:
            bar_bg = mix(BG_VOID, BG_HEADER, 0.55)
            bar.configure(bg=bar_bg, highlightbackground=BORDER_DIM)
            self._bm_actions.configure(bg=bar_bg)
            self._bm_canvas.configure(bg=bar_bg)
            self._bm_inner.configure(bg=bar_bg)
            self._bm_add_btn.configure(bg=BG_PANEL, fg=ACCENT_MATRIX, activebackground=BG_SELECTED)
            self._bookmarks_render()
        except tk.TclError:
            pass

    def _bookmarks_render(self):
        inner = getattr(self, '_bm_inner', None)
        if not inner or not inner.winfo_exists():
            return
        for w in list(inner.winfo_children()):
            w.destroy()

        bar_bg = mix(BG_VOID, BG_HEADER, 0.55)
        items = self._bookmarks_query()

        if not items:
            hint = tk.Label(
                inner,
                text=RLM + '★ شريط الإشارات: أضف برامج الشغل والمواقع المهمة بالضغط على «＋ إشارة» للوصول لها بنقرة واحدة',
                bg=bar_bg, fg=FG_MUTED, font=(TERM_FONT, 8), padx=8, cursor='hand2',
            )
            hint.pack(side='right', pady=4)
            hint.bind('<Button-1>', lambda _e: self.manage_workspace_tools(focus_add=True))
            return

        for item in items:
            kind = item['kind']
            path = item['path']
            title = str(item['title'] or '').strip()
            if len(title) > 22:
                title = title[:20] + '..'

            pill = tk.Frame(inner, bg=bar_bg, highlightbackground=bar_bg, highlightthickness=1, cursor='hand2')
            pill.pack(side='right', padx=(0, 4), pady=2)

            ico_lbl = tk.Label(pill, bg=bar_bg, cursor='hand2')
            ico = self.get_workspace_icon(
                kind, path,
                on_ready=lambda ph, lbl=ico_lbl: lbl.configure(image=ph, text='') if lbl.winfo_exists() else None,
            )
            if ico is not None:
                ico_lbl.configure(image=ico, text='')
                ico_lbl.image = ico
            else:
                ico_lbl.configure(image='', text='▶', fg=ACCENT_MATRIX, font=(TERM_FONT, 9, 'bold'))
            ico_lbl.pack(side='right', padx=(2, 4), pady=2)

            txt_lbl = tk.Label(
                pill,
                text=RLM + title if is_rtl() else title,
                bg=bar_bg,
                fg=FG_PRIMARY,
                font=(TERM_FONT, 9),
                padx=3,
                pady=1,
                cursor='hand2',
            )
            txt_lbl.pack(side='right', padx=(4, 2), pady=2)

            def _bind_pill(w_part, row_d=item, p_fr=pill, i_l=ico_lbl, t_l=txt_lbl):
                def _enter(_e):
                    for w in (p_fr, i_l, t_l):
                        try:
                            w.configure(bg=BG_HOVER)
                        except Exception:
                            pass
                    try:
                        p_fr.configure(highlightbackground=ACCENT_CYAN if row_d['kind'] == 'link' else ACCENT_MATRIX)
                        t_l.configure(fg=ACCENT_CYAN if row_d['kind'] == 'link' else ACCENT_MATRIX)
                    except Exception:
                        pass

                def _leave(_e):
                    for w in (p_fr, i_l, t_l):
                        try:
                            w.configure(bg=bar_bg)
                        except Exception:
                            pass
                    try:
                        p_fr.configure(highlightbackground=bar_bg)
                        t_l.configure(fg=FG_PRIMARY)
                    except Exception:
                        pass

                w_part.bind('<Enter>', _enter)
                w_part.bind('<Leave>', _leave)
                w_part.bind('<Button-1>', lambda _e, k=row_d['kind'], p=row_d['path']: self._launch_bookmark(k, p))
                w_part.bind('<Button-3>', lambda e, r=row_d: self._bookmark_context_menu(e, r))

            for part in (pill, ico_lbl, txt_lbl):
                _bind_pill(part)

        inner.update_idletasks()
        cv = getattr(self, '_bm_canvas', None)
        if cv and cv.winfo_exists():
            cw = max(80, cv.winfo_width())
            req_w = max(cw, inner.winfo_reqwidth())
            cv.itemconfig('bm_inner', width=req_w, height=28)
            cv.configure(scrollregion=(0, 0, req_w, 28))

    def _bookmark_context_menu(self, event, item):
        menu = tk.Menu(
            self, tearoff=0, bg=BG_PANEL, fg=FG_PRIMARY,
            activebackground=BG_SELECTED, activeforeground=ACCENT_MATRIX, font=(TERM_FONT, 9),
        )
        menu.add_command(label=RLM + '🚀 فتح', command=lambda: self._launch_bookmark(item['kind'], item['path']))
        is_global = (item.get('project') == GLOBAL_BOOKMARK_SCOPE)
        cur_proj = getattr(self, 'project', '') or ''
        if not is_global:
            menu.add_command(
                label=RLM + '📌 إظهار في كل المشاريع',
                command=lambda: self._set_bookmark_scope(item['id'], GLOBAL_BOOKMARK_SCOPE),
            )
        elif cur_proj:
            menu.add_command(
                label=RLM + f'📁 قصر على مشروع «{cur_proj}»',
                command=lambda: self._set_bookmark_scope(item['id'], cur_proj),
            )
        menu.add_command(label=RLM + '✎ تعديل أو إدارة الإشارات...', command=self.manage_workspace_tools)
        menu.add_separator()
        menu.add_command(
            label=RLM + '🗑 حذف الإشارة',
            command=lambda: self._delete_bookmark_id(item['id'], item['title']),
            foreground=ACCENT_DANGER,
        )
        menu.tk_popup(event.x_root, event.y_root)

    def _set_bookmark_scope(self, item_id, new_scope):
        with connect() as c:
            c.execute('UPDATE workspace_tools SET project=? WHERE id=?', (new_scope, item_id))
        self._bookmarks_render()

    def _delete_bookmark_id(self, item_id, title=''):
        with connect() as c:
            c.execute('DELETE FROM workspace_tools WHERE id=?', (item_id,))
        if getattr(self, 'project', None) and hasattr(self, 'log_activity'):
            self.log_activity('الإشارات السريعة', f'حذف إشارة: {title}')
        self._bookmarks_render()

    def show_workspace_menu(self, widget=None):
        """واجهة متوافقة مع الأزرار القديمة: تفتح نافذة إدارة الإشارات المرجعية مباشرةً."""
        self.manage_workspace_tools(focus_add=True)

    def manage_workspace_tools(self, focus_add=False):
        cur_proj = getattr(self, 'project', '') or ''
        win = tk.Toplevel(self)
        win.title('إدارة الإشارات المرجعية (Bookmarks)')
        win.transient(self)
        win.resizable(False, False)
        win.configure(bg=BG_VOID)

        tk.Label(
            win, text='[ BOOKMARKS // شريط البرامج والمواقع السريع ]',
            bg=BG_VOID, fg=ACCENT_MATRIX, font=(TERM_FONT, 11, 'bold'),
        ).pack(anchor='e', padx=16, pady=(14, 4))
        tk.Label(
            win, text=RLM + 'أضف برامج الشغل والمواقع المهمة لتظهر في شريط الإشارات أعلى البرنامج أسفل التبويبات.',
            bg=BG_VOID, fg=FG_MUTED, font=(TERM_FONT, 9),
        ).pack(anchor='e', padx=16, pady=(0, 8))

        list_frame = tk.Frame(win, bg=BG_PANEL, highlightbackground=BORDER_DIM, highlightthickness=1)
        list_frame.pack(fill='both', expand=True, padx=16, pady=4)

        tree = ttk.Treeview(list_frame, columns=('title', 'kind', 'scope', 'path', 'id'), show='headings', height=8)
        tree.heading('title', text='الاسم')
        tree.heading('kind', text='النوع')
        tree.heading('scope', text='النطاق')
        tree.heading('path', text='المسار / الرابط')
        tree.column('title', width=120, anchor='e')
        tree.column('kind', width=65, anchor='center')
        tree.column('scope', width=110, anchor='center')
        tree.column('path', width=240, anchor='w')
        tree.column('id', width=0, stretch=False)

        ybar = ttk.Scrollbar(list_frame, orient='vertical', command=tree.yview)
        tree.configure(yscrollcommand=ybar.set)
        tree.pack(side='right', fill='both', expand=True)
        ybar.pack(side='left', fill='y')

        def refresh_list():
            for iid in tree.get_children():
                tree.delete(iid)
            with connect() as c:
                if cur_proj:
                    rows = c.execute(
                        'SELECT * FROM workspace_tools WHERE project=? OR project=? ORDER BY CASE WHEN project=? THEN 0 ELSE 1 END, kind, title',
                        (GLOBAL_BOOKMARK_SCOPE, cur_proj, GLOBAL_BOOKMARK_SCOPE),
                    ).fetchall()
                else:
                    rows = c.execute(
                        'SELECT * FROM workspace_tools ORDER BY CASE WHEN project=? THEN 0 ELSE 1 END, kind, title',
                        (GLOBAL_BOOKMARK_SCOPE,),
                    ).fetchall()
            for r in rows:
                sc_txt = '🌐 كل المشاريع' if r['project'] == GLOBAL_BOOKMARK_SCOPE else f"📁 {r['project']}"
                tree.insert('', 'end', values=(r['title'], 'موقع' if r['kind'] == 'link' else 'برنامج', sc_txt, r['path'], r['id']))
            self._bookmarks_render()

        refresh_list()

        add_frame = tk.Frame(win, bg=BG_VOID)
        add_frame.pack(fill='x', padx=16, pady=8)

        tk.Label(add_frame, text='الاسم:', bg=BG_VOID, fg=FG_PRIMARY, font=(TERM_FONT, 9)).grid(row=0, column=4, sticky='e', padx=2)
        title_var = tk.StringVar()
        title_ent = ttk.Entry(add_frame, textvariable=title_var, justify='right', width=18, font=(TERM_FONT, 9))
        title_ent.grid(row=0, column=3, padx=2)

        kind_var_ar = tk.StringVar(value='برنامج')
        cb = ttk.Combobox(add_frame, textvariable=kind_var_ar, values=('برنامج', 'موقع'), state='readonly', width=8, justify='right', style='Office.TCombobox')
        cb.grid(row=0, column=2, padx=2)

        global_var = tk.BooleanVar(value=True)
        if cur_proj:
            tk.Checkbutton(
                add_frame, text=RLM + 'إظهار في كل المشاريع', variable=global_var,
                bg=BG_VOID, fg=ACCENT_CYAN, selectcolor=BG_PANEL, activebackground=BG_VOID,
                font=(TERM_FONT, 8, 'bold'), cursor='hand2',
            ).grid(row=0, column=1, padx=4)

        tk.Label(add_frame, text='المسار/الرابط:', bg=BG_VOID, fg=FG_PRIMARY, font=(TERM_FONT, 9)).grid(row=1, column=4, sticky='e', padx=2, pady=6)
        path_var = tk.StringVar()
        path_entry = ttk.Entry(add_frame, textvariable=path_var, justify='left', width=28, font=(TERM_FONT, 9))
        path_entry.grid(row=1, column=2, columnspan=2, sticky='ew', padx=2, pady=6)

        def auto_extract_link_name(*_):
            if kind_var_ar.get() == 'موقع' and not title_var.get().strip():
                p = path_var.get().strip()
                if p and p != 'https://':
                    try:
                        domain = urllib.parse.urlparse(p if '://' in p else 'https://' + p).netloc
                        name = domain.replace('www.', '').split('.')[0].capitalize()
                        if name:
                            title_var.set(name)
                    except Exception:
                        pass

        path_entry.bind('<FocusOut>', auto_extract_link_name)

        def browse_app():
            p = filedialog.askopenfilename(
                parent=win, title='اختر البرنامج',
                filetypes=[('Executable/Shortcut', '*.exe *.lnk'), ('All Files', '*.*')],
            )
            if p:
                path_var.set(p)
                if not title_var.get().strip():
                    title_var.set(Path(p).stem.capitalize())

        browse_btn = ttk.Button(add_frame, text='[استعراض...]', command=browse_app, width=11)
        browse_btn.grid(row=1, column=1, padx=2, pady=6)

        def on_kind_change(*_):
            if kind_var_ar.get() == 'موقع':
                browse_btn.configure(state='disabled')
                if not path_var.get():
                    path_var.set('https://')
            else:
                browse_btn.configure(state='normal')
                if path_var.get() == 'https://':
                    path_var.set('')

        kind_var_ar.trace_add('write', on_kind_change)

        def add_tool():
            t = title_var.get().strip()
            p = path_var.get().strip()
            k = 'link' if kind_var_ar.get() == 'موقع' else 'app'
            if not t or not p or p == 'https://':
                return messagebox.showwarning('تنبيه', 'أدخل الاسم والمسار أو الرابط بشكل صحيح.', parent=win)
            scope = GLOBAL_BOOKMARK_SCOPE if (global_var.get() or not cur_proj) else cur_proj
            with connect() as c:
                c.execute('INSERT INTO workspace_tools(project, title, kind, path) VALUES(?,?,?,?)', (scope, t, k, p))
            if cur_proj and hasattr(self, 'log_activity'):
                self.log_activity('الإشارات السريعة', f'إضافة {"موقع" if k == "link" else "برنامج"}: {t}')
            title_var.set('')
            path_var.set('https://' if k == 'link' else '')
            cache_key = f'{k}:{p}'
            if hasattr(self, 'workspace_icons_cache') and cache_key in self.workspace_icons_cache:
                del self.workspace_icons_cache[cache_key]
            refresh_list()

        tk.Button(
            add_frame, text='[＋ إضافة]', command=add_tool,
            bg=BG_HEADER, fg=ACCENT_MATRIX, activebackground=ACCENT_MATRIX, activeforeground=BG_VOID,
            relief='solid', borderwidth=1, font=(TERM_FONT, 9, 'bold'), padx=10, cursor='hand2',
        ).grid(row=0, column=0, rowspan=2, padx=6)

        with connect() as c:
            other_projects = [
                r[0] for r in c.execute(
                    'SELECT DISTINCT project FROM workspace_tools WHERE project != ? AND project != ?',
                    (cur_proj, GLOBAL_BOOKMARK_SCOPE),
                ).fetchall()
            ]
        if other_projects and cur_proj:
            import_frame = tk.Frame(win, bg=BG_HEADER, highlightbackground=BORDER_DIM, highlightthickness=1)
            import_frame.pack(fill='x', padx=16, pady=4, ipady=4)
            tk.Label(import_frame, text='استيراد من مشروع سابق:', bg=BG_HEADER, fg=ACCENT_CYAN, font=(TERM_FONT, 9, 'bold')).pack(side='right', padx=8)
            import_var = tk.StringVar()
            import_cb = ttk.Combobox(import_frame, textvariable=import_var, values=other_projects, state='readonly', width=16, justify='right', style='Office.TCombobox')
            import_cb.pack(side='right', padx=5)

            def import_tools():
                src = import_var.get()
                if not src:
                    return
                with connect() as c:
                    tools = c.execute('SELECT title, kind, path FROM workspace_tools WHERE project=?', (src,)).fetchall()
                    for t in tools:
                        if not c.execute('SELECT 1 FROM workspace_tools WHERE project=? AND path=?', (GLOBAL_BOOKMARK_SCOPE, t['path'])).fetchone():
                            c.execute('INSERT INTO workspace_tools(project, title, kind, path) VALUES(?,?,?,?)', (GLOBAL_BOOKMARK_SCOPE, t['title'], t['kind'], t['path']))
                refresh_list()
                messagebox.showinfo('استيراد', f'تم استيراد الإشارات من {src} إلى الشريط العام.', parent=win)

            ttk.Button(import_frame, text='[استيراد للشريط العام ↧]', command=import_tools).pack(side='right', padx=2)

        actions = tk.Frame(win, bg=BG_VOID)
        actions.pack(fill='x', padx=16, pady=(8, 14))

        def promote_selected():
            sel = tree.selection()
            if not sel:
                return
            item_id = tree.item(sel[0])['values'][4]
            self._set_bookmark_scope(item_id, GLOBAL_BOOKMARK_SCOPE)
            refresh_list()

        def remove_tool():
            sel = tree.selection()
            if not sel:
                return
            vals = tree.item(sel[0])['values']
            self._delete_bookmark_id(vals[4], vals[0])
            refresh_list()

        ttk.Button(actions, text='[− حذف المحدد]', command=remove_tool).pack(side='right', padx=(0, 4))
        ttk.Button(actions, text='[📌 إظهار في كل المشاريع]', command=promote_selected).pack(side='right', padx=4)
        ttk.Button(actions, text='[إغلاق]', command=win.destroy).pack(side='left')

        win.geometry(f'+{self.winfo_rootx() + 50}+{self.winfo_rooty() + 50}')
        if focus_add:
            title_ent.focus_set()
        win.grab_set()
