# sync_ops.py - تصدير واستيراد المشاريع والنسخ الاحتياطية الانتقائية والذكية (Backup & Sync - ستايل التيرمينال الداكن)
from common import *
import storage as _storage
from storage import *
import zipfile
import shutil
import tempfile
import threading
import secrets
import json
import calendar as _py_calendar


_INITIAL_LOG = LOG


def _resolve_log_root(log_root=None):
    if log_root is not None:
        return Path(log_root)
    if LOG != _INITIAL_LOG:
        return Path(LOG)
    return Path(getattr(_storage, 'LOG', LOG))


def safe_zip_target(root, item):
    """يعيد مسارًا آمنًا لعنصر داخل ZIP، أو None إذا كان المسار مطلقًا أو خارج الجذر."""
    try:
        root = Path(root).resolve()
        parts = Path(item).parts
        if Path(item).is_absolute() or any(part in ('..', '') or ':' in part for part in parts):
            return None
        target = (root / item).resolve()
        target.relative_to(root)
        return target
    except (OSError, ValueError):
        return None


def _format_sync_size(num_bytes):
    size = max(0, int(num_bytes or 0))
    if size < 1024:
        return f'{size} B'
    if size < 1024 * 1024:
        return f'{size / 1024:.1f} KB'
    if size < 1024 * 1024 * 1024:
        return f'{size / (1024 * 1024):.1f} MB'
    return f'{size / (1024 * 1024 * 1024):.2f} GB'


def _zip_info_mtime(info):
    try:
        dt = info.date_time
        return float(_py_calendar.timegm((dt[0], dt[1], dt[2], dt[3], dt[4], dt[5], 0, 0, -1)))
    except Exception:
        return 0.0


def inspect_sync_archive(zip_path, log_root=None):
    """يفحص أرشيف ZIP ويعيد هيكل المشاريع والمجلدات والملفات والأحجام وحالة التعارض مع Log."""
    root = _resolve_log_root(log_root)
    projects = {}
    total_files = 0
    total_size = 0

    with zipfile.ZipFile(zip_path, 'r') as zf:
        for info in zf.infolist():
            name = info.filename.replace('\\', '/')
            if safe_zip_target(root, name) is None:
                continue
            parts = [p for p in Path(name).parts if p]
            if not parts:
                continue
            proj = parts[0]
            if proj.startswith('.'):
                continue

            pdata = projects.setdefault(proj, {
                'exists': (root / proj).is_dir(),
                'files': [],
                'folders': set(),
                'total_size': 0,
                'has_meta': False,
                'meta_flags': {
                    'tags': False,
                    'favorites': False,
                    'specialties': False,
                    'relations': False,
                },
            })

            if info.is_dir() or name.endswith('/'):
                if len(parts) > 1 and '.tasks' not in parts[1:] and '.rasd_meta' not in parts[1:]:
                    pdata['folders'].add('/'.join(parts[1:]))
                continue

            if '.tasks' in parts[1:] or '.rasd_meta' in parts[1:]:
                fname = parts[-1]
                if fname == 'project_meta.json':
                    pdata['has_meta'] = True
                    try:
                        meta_obj = json.loads(zf.read(info).decode('utf-8', errors='replace'))
                        if meta_obj.get('tags'):
                            pdata['meta_flags']['tags'] = True
                        if meta_obj.get('favorites'):
                            pdata['meta_flags']['favorites'] = True
                        if meta_obj.get('folder_tags'):
                            pdata['meta_flags']['specialties'] = True
                        if meta_obj.get('relation_trees'):
                            pdata['meta_flags']['relations'] = True
                    except Exception:
                        pass
                continue

            rel_in_proj = '/'.join(parts[1:])
            if len(parts) > 2:
                for idx in range(1, len(parts) - 1):
                    pdata['folders'].add('/'.join(parts[1:idx + 1]))

            local_file = root / proj / Path(*parts[1:])
            exists_local = local_file.is_file()
            zip_mtime = _zip_info_mtime(info)
            is_newer = False
            if exists_local:
                try:
                    is_newer = zip_mtime > (local_file.stat().st_mtime + 2.0)
                except OSError:
                    is_newer = False

            pdata['files'].append({
                'arcname': name,
                'rel': rel_in_proj,
                'size': int(info.file_size or 0),
                'mtime': zip_mtime,
                'exists_local': exists_local,
                'is_newer': is_newer,
            })
            pdata['total_size'] += int(info.file_size or 0)
            total_files += 1
            total_size += int(info.file_size or 0)

    for pdata in projects.values():
        pdata['folders'] = sorted(pdata['folders'])
        pdata['files'].sort(key=lambda item: item['rel'].lower())

    return {
        'zip_path': str(zip_path),
        'projects': dict(sorted(projects.items(), key=lambda kv: kv[0].lower())),
        'total_files': total_files,
        'total_size': total_size,
    }


def _collect_project_meta_files(root, proj_name, include_tags=True, include_relations=True, temp_dir=None):
    """يجهّز بيانات المشروع الوصفية (الوسوم، المفضلة، التخصصات، شجرة الملفات المرتبطة) للتصدير دون تلويث مجلد Log."""
    if not (include_tags or include_relations):
        return []

    links = []
    tags_rows = []
    folder_tags_rows = []
    favorites_rows = []
    activity_rows = []

    with connect() as c:
        if include_tags:
            links = [dict(r) for r in c.execute("SELECT path1, path2 FROM file_links WHERE project=?", (proj_name,)).fetchall()]
            tags_rows = [dict(r) for r in c.execute("SELECT t.path, t.tag FROM tags t JOIN files f ON f.path=t.path WHERE f.project=?", (proj_name,)).fetchall()]
            folder_tags_rows = [dict(r) for r in c.execute("SELECT path, tag FROM folder_tags WHERE project=?", (proj_name,)).fetchall()]
            favorites_rows = [dict(r) for r in c.execute("SELECT path, kind, created FROM favorites WHERE project=?", (proj_name,)).fetchall()]
            activity_rows = [dict(r) for r in c.execute("SELECT action, details, path, occurred_at FROM activity_log WHERE project=?", (proj_name,)).fetchall()]

    rel_trees = []
    if include_relations:
        try:
            import relation_store
            rel_trees = relation_store.export_project_trees(proj_name)
        except Exception:
            rel_trees = []

    meta_payload = {
        'file_links': links if include_tags else [],
        'tags': tags_rows if include_tags else [],
        'folder_tags': folder_tags_rows if include_tags else [],
        'favorites': favorites_rows if include_tags else [],
        'activity_log': activity_rows if include_tags else [],
        'relation_trees': rel_trees if include_relations else [],
    }
    base_tmp = Path(temp_dir) if temp_dir is not None else Path(tempfile.mkdtemp(prefix='rasd_meta_'))
    meta_out_dir = base_tmp / proj_name
    meta_out_dir.mkdir(parents=True, exist_ok=True)
    meta_file = meta_out_dir / 'project_meta.json'
    meta_file.write_text(json.dumps(meta_payload, ensure_ascii=False), encoding='utf-8')
    return [(meta_file, Path(proj_name) / '.rasd_meta' / 'project_meta.json')]


def run_export_archive(
    log_root,
    selected_items,
    save_path,
    include_tags=True,
    include_relations=True,
    progress_cb=None,
    cancel_event=None,
    **_ignored,
):
    """ينفّذ التصدير الانتقائي للمشاريع أو المجلدات/الملفات المحددة مع دعم التقدم والإلغاء."""
    root = _resolve_log_root(log_root)
    files_to_zip = []
    seen_rels = set()
    involved_projects = []

    for entry in selected_items:
        norm = str(entry).replace('\\', '/').strip('/')
        if not norm:
            continue
        parts = [p for p in Path(norm).parts if p]
        if not parts:
            continue
        proj = parts[0]
        if proj not in involved_projects:
            involved_projects.append(proj)

        target = root / Path(*parts)
        if target.is_dir():
            for f in target.rglob('*'):
                if f.is_file():
                    rel = f.relative_to(root)
                    if '.tasks' in rel.parts or '.rasd_meta' in rel.parts:
                        continue
                    rel_key = rel.as_posix()
                    if rel_key not in seen_rels:
                        seen_rels.add(rel_key)
                        files_to_zip.append((f, rel))
        elif target.is_file():
            rel = target.relative_to(root)
            if '.tasks' in rel.parts or '.rasd_meta' in rel.parts:
                continue
            rel_key = rel.as_posix()
            if rel_key not in seen_rels:
                seen_rels.add(rel_key)
                files_to_zip.append((target, rel))

    with tempfile.TemporaryDirectory(prefix='rasd_export_meta_') as meta_tmp:
        for proj in involved_projects:
            if (root / proj).is_dir():
                meta_files = _collect_project_meta_files(
                    root, proj,
                    include_tags=include_tags,
                    include_relations=include_relations,
                    temp_dir=meta_tmp,
                )
                for f, rel in meta_files:
                    rel_key = rel.as_posix()
                    if rel_key not in seen_rels:
                        seen_rels.add(rel_key)
                        files_to_zip.append((f, rel))

        total_f = len(files_to_zip)
        if total_f == 0:
            with zipfile.ZipFile(save_path, 'w', zipfile.ZIP_DEFLATED):
                pass
            if callable(progress_cb):
                progress_cb(0, 0, '')
            return {'exported_files': 0, 'projects': involved_projects, 'cancelled': False}

        cancelled = False
        with zipfile.ZipFile(save_path, 'w', zipfile.ZIP_DEFLATED) as zf:
            for i, (f_path, rel_path) in enumerate(files_to_zip):
                if cancel_event is not None and cancel_event.is_set():
                    cancelled = True
                    break
                zf.write(f_path, arcname=rel_path.as_posix())
                if callable(progress_cb):
                    progress_cb(i + 1, total_f, rel_path.as_posix())

    if cancelled:
        try:
            Path(save_path).unlink(missing_ok=True)
        except OSError:
            pass

    return {'exported_files': total_f if not cancelled else 0, 'projects': involved_projects, 'cancelled': cancelled}


def run_import_archive(
    log_root,
    zip_path,
    selected_items,
    mode='smart_merge',
    include_tags=True,
    include_relations=True,
    target_project=None,
    progress_cb=None,
    cancel_event=None,
    **_ignored,
):
    """ينفّذ الاستيراد الذكي الانتقائي من أرشيف ZIP مع أنماط التعارض وشريط التقدم والإلغاء."""
    root = _resolve_log_root(log_root)
    selected_set = {str(s).replace('\\', '/').strip('/') for s in (selected_items or []) if str(s).strip('/')}
    allow_meta = bool(include_tags or include_relations)

    def _is_selected(arc_norm, proj_name):
        if proj_name in selected_set:
            return True
        if arc_norm in selected_set:
            return True
        parts = arc_norm.split('/')
        for idx in range(1, len(parts)):
            if '/'.join(parts[:idx]) in selected_set:
                return True
        return False

    extracted_files = 0
    skipped_files = 0
    cancelled = False
    imported_projects = []

    with zipfile.ZipFile(zip_path, 'r') as zf:
        relevant_infos = []
        selected_projects = set()
        for info in zf.infolist():
            arc_norm = info.filename.replace('\\', '/').strip('/')
            if not arc_norm:
                continue
            if safe_zip_target(root, arc_norm) is None:
                continue
            parts = [p for p in Path(arc_norm).parts if p]
            if not parts or parts[0].startswith('.'):
                continue
            src_proj = parts[0]
            if '.tasks' in parts[1:] or '.rasd_meta' in parts[1:]:
                if not allow_meta or parts[-1] != 'project_meta.json':
                    continue
                if _is_selected(arc_norm, src_proj) or any(s == src_proj or s.startswith(src_proj + '/') for s in selected_set):
                    relevant_infos.append((info, arc_norm, parts))
                    selected_projects.add(src_proj)
                continue
            if _is_selected(arc_norm, src_proj):
                relevant_infos.append((info, arc_norm, parts))
                selected_projects.add(src_proj)

        cleared_projects = set()
        extracted_metas = []
        total_items = len(relevant_infos)

        for i, (info, arc_norm, parts) in enumerate(relevant_infos):
            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
                break

            src_proj = parts[0]
            dest_proj = target_project.strip() if (mode == 'into_existing' and target_project) else src_proj
            if dest_proj not in imported_projects:
                imported_projects.append(dest_proj)

            remapped_rel = '/'.join([dest_proj] + parts[1:])
            target_path = safe_zip_target(root, remapped_rel)
            if target_path is None:
                continue

            if mode == 'overwrite' and dest_proj not in cleared_projects:
                if (root / dest_proj).exists():
                    shutil.rmtree(root / dest_proj, ignore_errors=True)
                cleared_projects.add(dest_proj)
                with connect() as c:
                    c.execute("DELETE FROM file_links WHERE project=?", (dest_proj,))
                    c.execute("DELETE FROM favorites WHERE project=?", (dest_proj,))
                    c.execute("DELETE FROM folder_tags WHERE project=?", (dest_proj,))
            elif dest_proj not in cleared_projects and not (root / dest_proj).exists():
                cleared_projects.add(dest_proj)

            if info.is_dir() or info.filename.endswith('/'):
                target_path.mkdir(parents=True, exist_ok=True)
                if callable(progress_cb):
                    progress_cb(i + 1, total_items, remapped_rel)
                continue

            if '.tasks' in parts[1:] or '.rasd_meta' in parts[1:]:
                if target_path.name == 'project_meta.json' and (include_tags or include_relations):
                    temp_dir = Path(tempfile.gettempdir()) / 'rasd_import'
                    temp_dir.mkdir(exist_ok=True)
                    temp_file = temp_dir / f"{dest_proj}_project_meta_{secrets.token_hex(4)}.json"
                    with zf.open(info) as source, open(temp_file, 'wb') as f:
                        shutil.copyfileobj(source, f)
                    extracted_metas.append((dest_proj, temp_file))
                if callable(progress_cb):
                    progress_cb(i + 1, total_items, remapped_rel)
                continue

            # Regular project file conflict handling
            should_write = True
            if target_path.exists():
                if mode == 'merge':
                    should_write = False
                elif mode in ('smart_merge', 'into_existing'):
                    try:
                        zip_mtime = _zip_info_mtime(info)
                        local_mtime = target_path.stat().st_mtime
                        should_write = zip_mtime > (local_mtime + 2.0)
                    except OSError:
                        should_write = True

            if should_write:
                target_path.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as source, open(target_path, 'wb') as f:
                    shutil.copyfileobj(source, f)
                zip_mtime = _zip_info_mtime(info)
                if zip_mtime > 0:
                    try:
                        os.utime(target_path, (zip_mtime, zip_mtime))
                    except OSError:
                        pass
                extracted_files += 1
            else:
                skipped_files += 1

            if callable(progress_cb):
                progress_cb(i + 1, total_items, remapped_rel)

        if not cancelled:
            restore_mode = 'overwrite' if mode == 'overwrite' else ('keep' if mode == 'merge' else 'merge')
            for dest_proj, meta_file in extracted_metas:
                SyncOpsMixin._restore_meta_file(
                    root, meta_file, dest_proj, restore_mode,
                    include_tags=include_tags,
                    include_relations=include_relations,
                )

    return {
        'imported_projects': imported_projects,
        'extracted_files': extracted_files,
        'skipped_files': skipped_files,
        'cancelled': cancelled,
    }


class _SyncCheckboxTree(tk.Frame):
    """شجرة تفاعلية بثلاث حالات (☑ / ☐ / ◐) لاختيار المشاريع والمجلدات والملفات."""

    def __init__(self, parent, on_change=None, columns=('size', 'status'), headings=('العنصر', 'الحجم', 'الحالة')):
        super().__init__(parent, bg=BG_PANEL, highlightbackground=BORDER_DIM, highlightthickness=1)
        self.on_change = on_change
        self.states = {}  # iid -> 'checked' | 'unchecked' | 'partial'
        self.raw_labels = {}  # iid -> display label without checkbox glyph
        self.item_paths = {}  # iid -> relative path (e.g. 'ProjA' or 'ProjA/sub/file.dwg')
        self.item_kinds = {}  # iid -> 'project' | 'folder' | 'file'
        self.item_sizes = {}  # iid -> int bytes

        style = ttk.Style()
        style.configure(
            'SyncTree.Treeview',
            background=BG_PANEL,
            foreground=FG_PRIMARY,
            fieldbackground=BG_PANEL,
            borderwidth=0,
            rowheight=24,
            font=(TERM_FONT, 9),
        )
        style.map('SyncTree.Treeview', background=[('selected', BG_SELECTED)], foreground=[('selected', ACCENT_MATRIX)])
        style.configure(
            'SyncTree.Treeview.Heading',
            background=BG_HEADER,
            foreground=ACCENT_CYAN,
            font=(TERM_FONT, 9, 'bold'),
            relief='flat',
        )

        toolbar = tk.Frame(self, bg=BG_HEADER, pady=4, padx=6)
        toolbar.pack(fill='x')
        for label, cmd, fg in (
            ('☑ تحديد الكل', self.select_all, ACCENT_MATRIX),
            ('☐ إلغاء الكل', self.deselect_all, FG_MUTED),
            ('▾ توسيع الكل', self.expand_all, ACCENT_CYAN),
            ('▸ طي الكل', self.collapse_all, FG_PRIMARY),
        ):
            tk.Button(
                toolbar, text=label, command=cmd,
                bg=BG_PANEL, fg=fg, activebackground=BG_SELECTED, activeforeground=fg,
                font=(TERM_FONT, 8, 'bold'), relief='flat', padx=8, pady=2, cursor='hand2',
            ).pack(side='right', padx=3)

        tree_wrap = tk.Frame(self, bg=BG_PANEL)
        tree_wrap.pack(fill='both', expand=True)

        self.tree = ttk.Treeview(tree_wrap, columns=columns, show='tree headings', style='SyncTree.Treeview')
        self.tree.heading('#0', text=headings[0], anchor='e')
        self.tree.column('#0', width=340, stretch=True, anchor='e')
        if len(columns) >= 1:
            self.tree.heading(columns[0], text=headings[1], anchor='center')
            self.tree.column(columns[0], width=90, stretch=False, anchor='center')
        if len(columns) >= 2:
            self.tree.heading(columns[1], text=headings[2], anchor='center')
            self.tree.column(columns[1], width=140, stretch=False, anchor='center')

        vsb = ttk.Scrollbar(tree_wrap, orient='vertical', command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        vsb.pack(side='left', fill='y')
        self.tree.pack(side='right', fill='both', expand=True)

        self.tree.tag_configure('project', foreground=ACCENT_MATRIX, font=(TERM_FONT, 9, 'bold'))
        self.tree.tag_configure('folder', foreground=ACCENT_CYAN, font=(TERM_FONT, 9))
        self.tree.tag_configure('file', foreground=FG_PRIMARY, font=(TERM_FONT, 9))
        self.tree.tag_configure('conflict', foreground=ACCENT_AMBER, font=(TERM_FONT, 9))

        self.tree.bind('<Button-1>', self._on_click)
        self.tree.bind('<space>', self._on_space)

    def _glyph(self, state):
        if state == 'checked':
            return '☑ '
        if state == 'partial':
            return '◐ '
        return '☐ '

    def add_node(self, parent_iid, rel_path, label, kind='file', size=0, status='', checked=True, tags=None):
        state = 'checked' if checked else 'unchecked'
        tag_list = list(tags) if tags else [kind]
        iid = self.tree.insert(
            parent_iid, 'end',
            text=self._glyph(state) + label,
            values=(_format_sync_size(size) if kind != 'folder' or size > 0 else '—', status),
            tags=tuple(tag_list),
            open=False,
        )
        self.states[iid] = state
        self.raw_labels[iid] = label
        self.item_paths[iid] = rel_path
        self.item_kinds[iid] = kind
        self.item_sizes[iid] = int(size or 0)
        return iid

    def _apply_state(self, iid, state):
        self.states[iid] = state
        self.tree.item(iid, text=self._glyph(state) + self.raw_labels[iid])

    def _cascade_down(self, iid, state):
        self._apply_state(iid, state)
        for child in self.tree.get_children(iid):
            self._cascade_down(child, state)

    def _update_ancestors(self, iid):
        parent = self.tree.parent(iid)
        while parent:
            children = self.tree.get_children(parent)
            child_states = {self.states.get(c, 'unchecked') for c in children}
            if child_states == {'checked'}:
                self._apply_state(parent, 'checked')
            elif child_states == {'unchecked'}:
                self._apply_state(parent, 'unchecked')
            else:
                self._apply_state(parent, 'partial')
            parent = self.tree.parent(parent)

    def toggle_node(self, iid):
        if not iid or iid not in self.states:
            return
        cur = self.states[iid]
        nxt = 'unchecked' if cur == 'checked' else 'checked'
        self._cascade_down(iid, nxt)
        self._update_ancestors(iid)
        if callable(self.on_change):
            self.on_change()

    def _on_click(self, event):
        region = self.tree.identify_region(event.x, event.y)
        if region not in ('tree', 'cell'):
            return
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        # إذا ضغط المستخدم على سهم التوسيع، اترك الشجرة تفتح/تغلق دون تغيير التحديد
        elem = self.tree.identify_element(event.x, event.y)
        if 'indicator' in str(elem):
            return
        self.toggle_node(iid)

    def _on_space(self, _event):
        for iid in self.tree.selection():
            self.toggle_node(iid)
        return 'break'

    def select_all(self):
        for iid in self.tree.get_children(''):
            self._cascade_down(iid, 'checked')
        if callable(self.on_change):
            self.on_change()

    def deselect_all(self):
        for iid in self.tree.get_children(''):
            self._cascade_down(iid, 'unchecked')
        if callable(self.on_change):
            self.on_change()

    def expand_all(self):
        def _exp(node):
            self.tree.item(node, open=True)
            for ch in self.tree.get_children(node):
                _exp(ch)
        for root_id in self.tree.get_children(''):
            _exp(root_id)

    def collapse_all(self):
        def _col(node):
            self.tree.item(node, open=False)
            for ch in self.tree.get_children(node):
                _col(ch)
        for root_id in self.tree.get_children(''):
            _col(root_id)

    def get_selected_items(self):
        """يعيد قائمة مختصرة بالمسارات المحددة (المشروع بالكامل إذا كان محددًا بالكامل، وإلا الملفات/المجلدات المحددة)."""
        selected = []

        def _collect(iid):
            st = self.states.get(iid, 'unchecked')
            if st == 'checked':
                selected.append(self.item_paths[iid])
                return
            if st == 'partial':
                for ch in self.tree.get_children(iid):
                    _collect(ch)

        for root_id in self.tree.get_children(''):
            _collect(root_id)
        return selected

    def get_checked_stats(self):
        count = 0
        total_bytes = 0
        for iid, kind in self.item_kinds.items():
            if kind == 'file' and self.states.get(iid) == 'checked':
                count += 1
                total_bytes += self.item_sizes.get(iid, 0)
        return count, total_bytes


class SyncOpsMixin:
    def _center_sync_dialog(self, win, width, height):
        """يوسّط نافذة التصدير/الاستيراد بالنسبة للنافذة الرئيسية داخل حدود الشاشة."""
        try:
            win.update_idletasks()
            self.update_idletasks()
            sw = max(800, win.winfo_screenwidth())
            sh = max(600, win.winfo_screenheight())
            pw = self.winfo_width()
            ph = self.winfo_height()
            if pw > 120 and ph > 120 and self.winfo_viewable():
                px = self.winfo_rootx()
                py = self.winfo_rooty()
                x = px + (pw - width) // 2
                y = py + (ph - height) // 2
            else:
                x = (sw - width) // 2
                y = (sh - height) // 2
            x = max(16, min(x, sw - width - 16))
            y = max(16, min(y, sh - height - 40))
            win.geometry(f'{width}x{height}+{x}+{y}')
        except Exception:
            win.geometry(f'{width}x{height}')

    def show_sync_dialog(self):
        dialog = tk.Toplevel(self)
        dialog.title('تصدير واستيراد Log')
        dialog.configure(bg=BG_VOID)
        dialog.resizable(False, False)
        dialog.transient(self)
        dialog.grab_set()
        self._center_sync_dialog(dialog, 500, 340)

        card = tk.Frame(dialog, bg=BG_PANEL, highlightbackground=BORDER_DIM, highlightthickness=1)
        card.pack(fill='both', expand=True, padx=16, pady=16)

        tk.Label(
            card, text='[ SYNC_IO // إدارة النسخ الاحتياطية ]',
            bg=BG_PANEL, fg=ACCENT_MATRIX, font=(TERM_FONT, 12, 'bold'),
        ).pack(pady=(20, 6))
        tk.Label(
            card, text='تصدير انتقائي للمشاريع والمجلدات والملفات أو استيراد ذكي مع كشف التعارضات',
            bg=BG_PANEL, fg=FG_MUTED, font=(TERM_FONT, 9),
        ).pack(pady=(0, 18))

        btn_frame = tk.Frame(card, bg=BG_PANEL)
        btn_frame.pack(fill='x', padx=28)

        tk.Button(
            btn_frame,
            text='📦  تصدير انتقائي (مشاريع / مجلدات / ملفات)  //  EXPORT',
            command=lambda: [dialog.destroy(), self._sync_export_flow()],
            bg=BG_HEADER, fg=ACCENT_MATRIX, activebackground=ACCENT_MATRIX, activeforeground=BG_VOID,
            font=(TERM_FONT, 10, 'bold'), pady=12, cursor='hand2', relief='solid', borderwidth=1,
        ).pack(fill='x', pady=8)

        tk.Button(
            btn_frame,
            text='📥  استيراد ذكي مع معاينة الأرشيف  //  SMART IMPORT',
            command=lambda: [dialog.destroy(), self._sync_import_flow()],
            bg=BG_HEADER, fg=ACCENT_CYAN, activebackground=ACCENT_CYAN, activeforeground=BG_VOID,
            font=(TERM_FONT, 10, 'bold'), pady=12, cursor='hand2', relief='solid', borderwidth=1,
        ).pack(fill='x', pady=8)

        tk.Button(
            card, text='إغلاق', command=dialog.destroy,
            bg=BG_VOID, fg=FG_MUTED, activebackground=BG_HOVER, activeforeground=FG_PRIMARY,
            font=(TERM_FONT, 9), relief='flat', padx=16, pady=5, cursor='hand2',
        ).pack(pady=(12, 12))

    def _sync_export_flow(self, initial_project=None):
        if hasattr(self, 'password_enabled') and self.password_enabled():
            pwd = simpledialog.askstring('تأكيد الأمان', 'أدخل كلمة المرور الخاصة بالبرنامج للتصدير:', show='*', parent=self)
            if not pwd or not self.verify_password(pwd):
                if pwd is not None:
                    messagebox.showerror('خطأ', 'كلمة المرور غير صحيحة.', parent=self)
                return

        log_root = _resolve_log_root()
        focused_project = str(initial_project).strip() if initial_project else None
        if focused_project:
            if not (log_root / focused_project).is_dir():
                return messagebox.showinfo('نسخة من المشروع', 'المشروع المحدد غير موجود.', parent=self)
            projects = [focused_project]
        else:
            projects = sorted([p.name for p in log_root.iterdir() if p.is_dir() and not p.name.startswith('.')], key=str.lower)
            if not projects:
                return messagebox.showinfo('تصدير', 'لا توجد مشاريع لتصديرها.', parent=self)

        dialog = tk.Toplevel(self)
        if focused_project:
            dialog.title(f'نسخة من المشروع: {focused_project}')
        else:
            dialog.title('معالج التصدير الانتقائي // Selective Export')
        dialog.configure(bg=BG_VOID)
        dialog.transient(self)
        dialog.grab_set()
        self._center_sync_dialog(dialog, 680, 590)

        hdr = tk.Frame(dialog, bg=BG_HEADER, highlightbackground=BORDER_DIM, highlightthickness=1)
        hdr.pack(fill='x', padx=14, pady=(12, 8))
        hdr_title = (
            f'[ PROJECT_BACKUP // نسخة من المشروع: {focused_project} ]'
            if focused_project
            else '[ SELECTIVE_EXPORT // التصدير الانتقائي للمشاريع والملفات ]'
        )
        hdr_sub = (
            'حدّد المشروع بالكامل أو اختر مجلدات أو ملفات محددة داخله'
            if focused_project
            else 'حدّد مشاريع كاملة أو افتح أي مشروع لاختيار مجلدات أو ملفات محددة داخله'
        )
        tk.Label(
            hdr, text=hdr_title,
            bg=BG_HEADER, fg=ACCENT_MATRIX, font=(TERM_FONT, 11, 'bold'),
        ).pack(anchor='e', padx=12, pady=(8, 2))
        tk.Label(
            hdr, text=hdr_sub,
            bg=BG_HEADER, fg=FG_MUTED, font=(TERM_FONT, 8),
        ).pack(anchor='e', padx=12, pady=(0, 8))

        summary_lbl = tk.Label(dialog, text='', bg=BG_VOID, fg=ACCENT_CYAN, font=(TERM_FONT, 9, 'bold'))
        tree_widget = _SyncCheckboxTree(
            dialog,
            on_change=lambda: _refresh_summary(),
            columns=('size', 'status'),
            headings=('المشروع / المجلد / الملف', 'الحجم', 'النوع'),
        )
        tree_widget.pack(fill='both', expand=True, padx=14, pady=4)

        def _populate_folder(parent_iid, dir_path, rel_prefix):
            try:
                entries = sorted(dir_path.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
            except OSError:
                return
            for entry in entries:
                if entry.name.startswith('.'):
                    continue
                rel = f'{rel_prefix}/{entry.name}'
                if entry.is_dir():
                    f_iid = tree_widget.add_node(parent_iid, rel, f'📁 {entry.name}', kind='folder', size=0, status='مجلد', checked=True)
                    _populate_folder(f_iid, entry, rel)
                elif entry.is_file():
                    try:
                        sz = entry.stat().st_size
                    except OSError:
                        sz = 0
                    tree_widget.add_node(parent_iid, rel, f'📄 {entry.name}', kind='file', size=sz, status=entry.suffix.upper().lstrip('.') or 'FILE', checked=True)

        for p in projects:
            p_path = log_root / p
            p_iid = tree_widget.add_node('', p, f'🗂 {p}', kind='project', size=0, status='مشروع', checked=True)
            _populate_folder(p_iid, p_path, p)
            if focused_project:
                tree_widget.tree.item(p_iid, open=True)

        def _refresh_summary():
            cnt, total_b = tree_widget.get_checked_stats()
            summary_lbl.configure(text=f'المحدد للتصدير: {cnt} ملف ({_format_sync_size(total_b)})')

        _refresh_summary()
        summary_lbl.pack(anchor='e', padx=16, pady=(4, 2))

        opts_card = tk.Frame(dialog, bg=BG_PANEL, highlightbackground=BORDER_DIM, highlightthickness=1)
        opts_card.pack(fill='x', padx=14, pady=6)
        include_tags = tk.BooleanVar(value=True)
        include_relations = tk.BooleanVar(value=True)

        tk.Checkbutton(
            opts_card, text='الوسوم والمفضلة والتخصصات', variable=include_tags,
            bg=BG_PANEL, activebackground=BG_PANEL, selectcolor=BG_VOID,
            fg=ACCENT_MATRIX, font=(TERM_FONT, 9, 'bold'), anchor='e',
        ).pack(side='right', padx=10, pady=6)
        tk.Checkbutton(
            opts_card, text='شجرة الملفات المرتبطة', variable=include_relations,
            bg=BG_PANEL, activebackground=BG_PANEL, selectcolor=BG_VOID,
            fg=FG_PRIMARY, font=(TERM_FONT, 9, 'bold'), anchor='e',
        ).pack(side='right', padx=10, pady=6)

        footer = tk.Frame(dialog, bg=BG_VOID)
        footer.pack(fill='x', padx=14, pady=(4, 12))

        def start_export():
            selected = tree_widget.get_selected_items()
            if not selected:
                return messagebox.showwarning('تصدير', 'يجب اختيار مشروع أو مجلد أو ملف واحد على الأقل.', parent=dialog)
            save_kwargs = {
                'title': 'حفظ ملف التصدير',
                'defaultextension': '.zip',
                'filetypes': [('ZIP Files', '*.zip')],
                'parent': dialog,
            }
            if focused_project:
                save_kwargs['initialfile'] = f'{focused_project}_backup.zip'
            save_path = filedialog.asksaveasfilename(**save_kwargs)
            if not save_path:
                return
            dialog.destroy()
            self._sync_run_export_thread(
                selected, save_path,
                include_tags=include_tags.get(),
                include_relations=include_relations.get(),
            )

        tk.Button(
            footer, text='[📦 تصدير المحدد الآن]', command=start_export,
            bg=ACCENT_MATRIX, fg=BG_VOID, activebackground=ACCENT_CYAN, activeforeground=BG_VOID,
            font=(TERM_FONT, 10, 'bold'), padx=18, pady=6, cursor='hand2', relief='flat',
        ).pack(side='right')
        tk.Button(
            footer, text='إلغاء', command=dialog.destroy,
            bg=BG_PANEL, fg=FG_MUTED, activebackground=BG_HOVER, activeforeground=FG_PRIMARY,
            font=(TERM_FONT, 9), padx=14, pady=6, cursor='hand2', relief='flat',
        ).pack(side='left')

    def _create_sync_progress_window(self, title, header_text, accent_color):
        win = tk.Toplevel(self)
        win.title(title)
        win.configure(bg=BG_VOID)
        win.resizable(False, False)
        win.transient(self)
        win.grab_set()
        self._center_sync_dialog(win, 480, 220)

        card = tk.Frame(win, bg=BG_PANEL, highlightbackground=BORDER_DIM, highlightthickness=1)
        card.pack(fill='both', expand=True, padx=14, pady=14)

        top_row = tk.Frame(card, bg=BG_PANEL)
        top_row.pack(fill='x', padx=16, pady=(16, 8))
        tk.Label(top_row, text=header_text, bg=BG_PANEL, fg=accent_color, font=(TERM_FONT, 10, 'bold')).pack(side='right')
        pct_lbl = tk.Label(top_row, text='0%', bg=BG_PANEL, fg=ACCENT_MATRIX, font=(TERM_FONT, 12, 'bold'))
        pct_lbl.pack(side='left')

        progress_var = tk.DoubleVar(value=0.0)
        bar = ttk.Progressbar(card, variable=progress_var, maximum=100)
        bar.pack(fill='x', padx=16, pady=(2, 10))

        info_row = tk.Frame(card, bg=BG_PANEL)
        info_row.pack(fill='x', padx=16)
        counter_lbl = tk.Label(info_row, text='0 / 0', bg=BG_PANEL, fg=ACCENT_CYAN, font=(TERM_FONT, 9, 'bold'))
        counter_lbl.pack(side='left')
        file_lbl = tk.Label(info_row, text='جاري التحضير...', bg=BG_PANEL, fg=FG_PRIMARY, font=(TERM_FONT, 8), anchor='e')
        file_lbl.pack(side='right', fill='x', expand=True, padx=(10, 0))

        cancel_event = threading.Event()
        cancel_btn = tk.Button(
            card, text='✖ إلغاء العملية / Cancel',
            bg=BG_HEADER, fg=ACCENT_DANGER, activebackground=ACCENT_DANGER, activeforeground=BG_VOID,
            font=(TERM_FONT, 9, 'bold'), padx=14, pady=4, relief='solid', borderwidth=1, cursor='hand2',
        )

        def _do_cancel():
            cancel_event.set()
            cancel_btn.configure(state='disabled', text='جاري الإلغاء...')
            file_lbl.configure(text='جاري إيقاف العملية بأمان...', fg=ACCENT_AMBER)

        cancel_btn.configure(command=_do_cancel)
        cancel_btn.pack(pady=(14, 12))
        win.protocol('WM_DELETE_WINDOW', _do_cancel)

        def update_ui(done, total, current_file):
            if not win.winfo_exists():
                return
            pct = int(round((done / total) * 100)) if total > 0 else 100
            pct = max(0, min(100, pct))
            progress_var.set(pct)
            pct_lbl.configure(text=f'{pct}%')
            counter_lbl.configure(text=f'{done} / {total}')
            disp = str(current_file or '')
            if len(disp) > 48:
                disp = '...' + disp[-45:]
            file_lbl.configure(text=disp)

        return win, cancel_event, update_ui

    def _sync_run_export_thread(self, projects, save_path, include_tags=True, include_relations=True, **_ignored):
        self._active_bg_task = 'تصدير المشاريع والنسخة الاحتياطية'
        progress_win, cancel_event, update_ui = self._create_sync_progress_window(
            'جاري التصدير', '[EXPORTING...] جاري ضغط وتجهيز الملفات...', ACCENT_MATRIX,
        )
        log_root = _resolve_log_root()

        def worker():
            try:
                res = run_export_archive(
                    log_root,
                    projects,
                    save_path,
                    include_tags=include_tags,
                    include_relations=include_relations,
                    progress_cb=lambda done, total, cur: self.after(0, lambda d=done, t=total, c=cur: update_ui(d, t, c)),
                    cancel_event=cancel_event,
                )
                self._active_bg_task = None
                if res.get('cancelled'):
                    self.after(0, lambda: [
                        progress_win.destroy() if progress_win.winfo_exists() else None,
                        messagebox.showinfo('تم الإلغاء', 'تم إلغاء عملية التصدير وحذف الملف غير المكتمل.', parent=self),
                    ])
                else:
                    cnt = res.get('exported_files', 0)
                    self.after(0, lambda: [
                        progress_win.destroy() if progress_win.winfo_exists() else None,
                        messagebox.showinfo('نجاح', f'تم تصدير {cnt} ملف بنجاح!', parent=self),
                    ])
            except Exception as e:
                self._active_bg_task = None
                self.after(0, lambda err=e: [
                    progress_win.destroy() if progress_win.winfo_exists() else None,
                    messagebox.showerror('خطأ', f'حدث خطأ أثناء التصدير:\n{err}', parent=self),
                ])

        threading.Thread(target=worker, daemon=True).start()

    def _sync_import_flow(self):
        zip_path = filedialog.askopenfilename(
            title='اختر ملف النسخة الاحتياطية',
            filetypes=[('ZIP Files', '*.zip'), ('All Files', '*.*')],
            parent=self,
        )
        if not zip_path:
            return

        log_root = _resolve_log_root()
        try:
            inspection = inspect_sync_archive(zip_path, log_root=log_root)
        except Exception:
            return messagebox.showerror('خطأ', 'الملف غير صالح أو تالف.', parent=self)

        projects_map = inspection.get('projects', {})
        if not projects_map:
            return messagebox.showinfo('فارغ', 'لا توجد مشاريع في هذا الملف.', parent=self)

        dialog = tk.Toplevel(self)
        dialog.title('معالج الاستيراد الذكي // Smart Import')
        dialog.configure(bg=BG_VOID)
        dialog.transient(self)
        dialog.grab_set()
        self._center_sync_dialog(dialog, 740, 640)

        hdr = tk.Frame(dialog, bg=BG_HEADER, highlightbackground=BORDER_DIM, highlightthickness=1)
        hdr.pack(fill='x', padx=14, pady=(12, 6))
        tk.Label(
            hdr, text='[ SMART_IMPORT // فحص واستيراد النسخة الاحتياطية ]',
            bg=BG_HEADER, fg=ACCENT_CYAN, font=(TERM_FONT, 11, 'bold'),
        ).pack(anchor='e', padx=12, pady=(8, 2))
        tk.Label(
            hdr,
            text=f"الأرشيف: {Path(zip_path).name}  |  المشاريع: {len(projects_map)}  |  الملفات: {inspection['total_files']} ({_format_sync_size(inspection['total_size'])})",
            bg=BG_HEADER, fg=FG_MUTED, font=(TERM_FONT, 8),
        ).pack(anchor='e', padx=12, pady=(0, 8))

        summary_lbl = tk.Label(dialog, text='', bg=BG_VOID, fg=ACCENT_MATRIX, font=(TERM_FONT, 9, 'bold'))
        tree_widget = _SyncCheckboxTree(
            dialog,
            on_change=lambda: _refresh_summary(),
            columns=('size', 'status'),
            headings=('المشروع / المجلد / الملف', 'الحجم', 'الحالة والتعارض'),
        )
        tree_widget.pack(fill='both', expand=True, padx=14, pady=4)

        for proj_name, pdata in projects_map.items():
            flags = pdata.get('meta_flags', {})
            flag_parts = [name for key, name in (('tags', 'وسوم'), ('favorites', 'مفضلة'), ('specialties', 'تخصصات'), ('relations', 'شجرات')) if flags.get(key)]
            p_status = ('موجود مسبقًا' if pdata['exists'] else 'جديد') + (f" [{', '.join(flag_parts)}]" if flag_parts else '')
            p_tags = ('conflict',) if pdata['exists'] else ('project',)
            p_iid = tree_widget.add_node('', proj_name, f'🗂 {proj_name}', kind='project', size=pdata['total_size'], status=p_status, checked=True, tags=p_tags)

            folder_nodes = {'': p_iid}
            for folder_rel in pdata['folders']:
                parts = folder_rel.split('/')
                parent_rel = '/'.join(parts[:-1])
                parent_iid = folder_nodes.get(parent_rel, p_iid)
                f_iid = tree_widget.add_node(parent_iid, f'{proj_name}/{folder_rel}', f'📁 {parts[-1]}', kind='folder', size=0, status='مجلد', checked=True)
                folder_nodes[folder_rel] = f_iid

            for finfo in pdata['files']:
                parts = finfo['rel'].split('/')
                parent_rel = '/'.join(parts[:-1])
                parent_iid = folder_nodes.get(parent_rel, p_iid)
                if finfo['exists_local']:
                    f_status = 'موجود (أحدث بالأرشيف)' if finfo['is_newer'] else 'موجود مسبقًا'
                    f_tags = ('conflict',)
                else:
                    f_status = 'جديد'
                    f_tags = ('file',)
                tree_widget.add_node(
                    parent_iid, finfo['arcname'], f'📄 {parts[-1]}',
                    kind='file', size=finfo['size'], status=f_status, checked=True, tags=f_tags,
                )

        def _refresh_summary():
            cnt, total_b = tree_widget.get_checked_stats()
            summary_lbl.configure(text=f'المحدد للاستيراد: {cnt} ملف ({_format_sync_size(total_b)})')

        _refresh_summary()
        summary_lbl.pack(anchor='e', padx=16, pady=(2, 2))

        mode_card = tk.Frame(dialog, bg=BG_PANEL, highlightbackground=BORDER_DIM, highlightthickness=1)
        mode_card.pack(fill='x', padx=14, pady=4)
        tk.Label(mode_card, text='وضع معالجة التعارضات:', bg=BG_PANEL, fg=ACCENT_AMBER, font=(TERM_FONT, 9, 'bold')).pack(anchor='e', padx=10, pady=(6, 2))

        conflict_mode = tk.StringVar(value='smart_merge')
        existing_projects = sorted([p.name for p in log_root.iterdir() if p.is_dir() and not p.name.startswith('.')], key=str.lower)
        target_project_var = tk.StringVar(value=existing_projects[0] if existing_projects else '')

        modes_row1 = tk.Frame(mode_card, bg=BG_PANEL)
        modes_row1.pack(fill='x', padx=10, pady=2)
        for val, text in (
            ('smart_merge', 'دمج ذكي (إضافة الجديد وتحديث الأحدث فقط) — موصى به'),
            ('merge', 'دمج مع الإبقاء على الحالي (إضافة الجديد فقط)'),
        ):
            tk.Radiobutton(
                modes_row1, text=text, variable=conflict_mode, value=val,
                bg=BG_PANEL, activebackground=BG_PANEL, selectcolor=BG_VOID,
                fg=FG_PRIMARY, font=(TERM_FONT, 9), anchor='e',
            ).pack(side='right', padx=8)

        modes_row2 = tk.Frame(mode_card, bg=BG_PANEL)
        modes_row2.pack(fill='x', padx=10, pady=(2, 6))
        tk.Radiobutton(
            modes_row2, text='استبدال كامل للمشاريع المحددة (Replace)', variable=conflict_mode, value='overwrite',
            bg=BG_PANEL, activebackground=BG_PANEL, selectcolor=BG_VOID,
            fg=ACCENT_DANGER, font=(TERM_FONT, 9), anchor='e',
        ).pack(side='right', padx=8)

        into_state = 'normal' if existing_projects else 'disabled'
        tk.Radiobutton(
            modes_row2, text='استيراد داخل مشروع حالي:', variable=conflict_mode, value='into_existing',
            state=into_state, bg=BG_PANEL, activebackground=BG_PANEL, selectcolor=BG_VOID,
            fg=ACCENT_CYAN, font=(TERM_FONT, 9), anchor='e',
        ).pack(side='right', padx=(8, 4))

        target_combo = ttk.Combobox(modes_row2, textvariable=target_project_var, values=existing_projects, state='readonly' if existing_projects else 'disabled', width=20)
        target_combo.pack(side='right', padx=4)

        opts_card = tk.Frame(dialog, bg=BG_PANEL, highlightbackground=BORDER_DIM, highlightthickness=1)
        opts_card.pack(fill='x', padx=14, pady=4)
        include_tags = tk.BooleanVar(value=True)
        include_relations = tk.BooleanVar(value=True)

        tk.Checkbutton(
            opts_card, text='الوسوم والمفضلة والتخصصات', variable=include_tags,
            bg=BG_PANEL, activebackground=BG_PANEL, selectcolor=BG_VOID,
            fg=ACCENT_MATRIX, font=(TERM_FONT, 9, 'bold'),
        ).pack(side='right', padx=10, pady=5)
        tk.Checkbutton(
            opts_card, text='شجرة الملفات المرتبطة', variable=include_relations,
            bg=BG_PANEL, activebackground=BG_PANEL, selectcolor=BG_VOID,
            fg=FG_PRIMARY, font=(TERM_FONT, 9, 'bold'),
        ).pack(side='right', padx=10, pady=5)

        footer = tk.Frame(dialog, bg=BG_VOID)
        footer.pack(fill='x', padx=14, pady=(6, 12))

        def start_import():
            selected = tree_widget.get_selected_items()
            if not selected:
                return messagebox.showwarning('استيراد', 'يجب اختيار مشروع أو مجلد أو ملف واحد على الأقل.', parent=dialog)
            chosen_mode = conflict_mode.get()
            t_proj = target_project_var.get().strip() if chosen_mode == 'into_existing' else None
            if chosen_mode == 'into_existing' and not t_proj:
                return messagebox.showwarning('استيراد', 'اختر المشروع الهدف للاستيراد داخله.', parent=dialog)
            dialog.destroy()
            self._sync_run_import_thread(
                zip_path, selected,
                mode=chosen_mode,
                include_tags=include_tags.get(),
                include_relations=include_relations.get(),
                target_project=t_proj,
            )

        tk.Button(
            footer, text='[📥 استيراد المحدد الآن]', command=start_import,
            bg=ACCENT_CYAN, fg=BG_VOID, activebackground=ACCENT_MATRIX, activeforeground=BG_VOID,
            font=(TERM_FONT, 10, 'bold'), padx=18, pady=6, cursor='hand2', relief='flat',
        ).pack(side='right')
        tk.Button(
            footer, text='إلغاء', command=dialog.destroy,
            bg=BG_PANEL, fg=FG_MUTED, activebackground=BG_HOVER, activeforeground=FG_PRIMARY,
            font=(TERM_FONT, 9), padx=14, pady=6, cursor='hand2', relief='flat',
        ).pack(side='left')

    def _sync_run_import_thread(
        self, zip_path, projects, mode='smart_merge',
        include_tags=True, include_relations=True, target_project=None, **_ignored,
    ):
        self._active_bg_task = 'استيراد المشاريع وفك ضغط الملفات'
        progress_win, cancel_event, update_ui = self._create_sync_progress_window(
            'جاري الاستيراد', '[IMPORTING...] جاري استخراج الملفات والبيانات...', ACCENT_CYAN,
        )
        log_root = _resolve_log_root()

        def worker():
            try:
                res = run_import_archive(
                    log_root,
                    zip_path,
                    projects,
                    mode=mode,
                    include_tags=include_tags,
                    include_relations=include_relations,
                    target_project=target_project,
                    progress_cb=lambda done, total, cur: self.after(0, lambda d=done, t=total, c=cur: update_ui(d, t, c)),
                    cancel_event=cancel_event,
                )
                for p in res.get('imported_projects', []):
                    proj_dir = log_root / p
                    if proj_dir.is_dir() and hasattr(self, 'scan_worker'):
                        threading.Thread(target=self.scan_worker, args=(proj_dir,), daemon=True).start()

                self._active_bg_task = None
                if res.get('cancelled'):
                    self.after(0, lambda: [
                        progress_win.destroy() if progress_win.winfo_exists() else None,
                        messagebox.showinfo('تم الإلغاء', 'تم إيقاف الاستيراد بناءً على طلبك.', parent=self),
                        getattr(self, 'render_projects', lambda: None)(),
                    ])
                else:
                    msg = f"تم استيراد {res.get('extracted_files', 0)} ملف بنجاح!"
                    if res.get('skipped_files', 0):
                        msg += f"\n(تم تخطي {res['skipped_files']} ملف مطابق أو أحدث محليًا)"
                    self.after(0, lambda m=msg: [
                        progress_win.destroy() if progress_win.winfo_exists() else None,
                        messagebox.showinfo('نجاح', m, parent=self),
                        getattr(self, 'render_projects', lambda: None)(),
                    ])
            except Exception as e:
                self._active_bg_task = None
                self.after(0, lambda err=e: [
                    progress_win.destroy() if progress_win.winfo_exists() else None,
                    messagebox.showerror('خطأ', f'حدث خطأ أثناء الاستيراد:\n{err}', parent=self),
                ])

        threading.Thread(target=worker, daemon=True).start()

    @staticmethod
    def _restore_meta_file(log_root, meta_file, proj_name, mode, include_tags=True, include_relations=True):
        try:
            data = json.loads(meta_file.read_text(encoding='utf-8'))
            project_root = (Path(log_root) / proj_name).resolve()
            if include_tags:
                with connect() as c:
                    for link in data.get('file_links', []):
                        p1 = str(project_root / Path(link['path1']).name) if not os.path.isabs(link['path1']) else link['path1']
                        p2 = str(project_root / Path(link['path2']).name) if not os.path.isabs(link['path2']) else link['path2']
                        c.execute("INSERT OR IGNORE INTO file_links(project, path1, path2) VALUES(?,?,?)", (proj_name, p1, p2))

                    for tg in data.get('tags', []):
                        p = str(project_root / Path(tg['path']).name) if not os.path.isabs(tg['path']) else tg['path']
                        c.execute("INSERT OR IGNORE INTO tags(path, tag) VALUES(?,?)", (p, tg['tag']))
                        c.execute("INSERT OR IGNORE INTO file_tag_catalog(project, tag, created) VALUES(?,?,?)", (proj_name, tg['tag'], stamp(time.time())))

                    for ftg in data.get('folder_tags', []):
                        c.execute("INSERT OR IGNORE INTO folder_tags(project, path, tag, created) VALUES(?,?,?,?)", (proj_name, ftg['path'], ftg['tag'], stamp(time.time())))
                        c.execute("INSERT OR IGNORE INTO folder_specialty_catalog(project, tag, created) VALUES(?,?,?)", (proj_name, ftg['tag'], stamp(time.time())))

                    for fav in data.get('favorites', []):
                        p = str(project_root / Path(fav['path']).name) if not os.path.isabs(fav['path']) else fav['path']
                        c.execute("INSERT OR IGNORE INTO favorites(project, path, kind, created) VALUES(?,?,?,?)", (proj_name, p, fav.get('kind', 'file'), fav.get('created', stamp(time.time()))))

                    for act in data.get('activity_log', []):
                        target_p = str(project_root / Path(act['path']).name) if act.get('path') and not os.path.isabs(act['path']) else act.get('path')
                        c.execute("INSERT INTO activity_log(project, action, details, path, occurred_at) VALUES(?,?,?,?,?)", (proj_name, act['action'], act['details'], target_p, act['occurred_at']))

            if include_relations and data.get('relation_trees'):
                try:
                    import relation_store
                    relation_store.restore_project_trees(proj_name, data['relation_trees'], mode='overwrite' if mode == 'overwrite' else 'merge')
                except Exception:
                    pass
        except Exception:
            pass

    def _sync_restore_project_meta(self, meta_file, proj_name, mode):
        self._restore_meta_file(_resolve_log_root(), meta_file, proj_name, mode)
