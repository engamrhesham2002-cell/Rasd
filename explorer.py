# Rasd - مستكشف الملفات: ضبط العربية، منع نط الفلاتر، منع رعشة الملفات المرتبطة، وتسريع التحديد
from common import *
from update_utils import *
from storage import *
from explorer_activity import ExplorerActivityMixin
from miller_columns import MillerColumnsView, MillerEntry
import print_engine as pe

class ExplorerMixin(ExplorerActivityMixin):
 def _is_classic_explorer(self):
  style = None
  if isinstance(getattr(self, 'cfg', None), dict):
   style = self.cfg.get('explorer_style')
  if not style and hasattr(self, 'get_explorer_style'):
   try:
    style = self.get_explorer_style()
   except Exception:
    style = 'modern'
  return str(style or 'modern').strip().lower() == 'classic'

 def _is_miller_active(self):
  if self._is_classic_explorer():
   return False
  return (
   getattr(self, 'explorer_view_mode', 'columns') == 'columns'
   and getattr(self, 'mode', 'folder') == 'folder'
   and getattr(self, 'view_mode', 'files') == 'files'
   and getattr(self, 'miller_view', None) is not None
   and self.miller_view.winfo_exists()
  )

 def _build_preview_pane(self, host):
  """Builds Rasd's full PreviewPane inside `host` (Miller Right Pane or List Preview Host)."""
  old = getattr(self, 'preview_area', None)
  if old is not None:
   try:
    if old.winfo_exists():
     if old.master is host:
      return old
     if hasattr(self, 'pause_preview_media'):
      self.pause_preview_media()
     if hasattr(self, 'hide_excel_preview'):
      self.hide_excel_preview()
     if hasattr(self, 'hide_word_preview'):
      self.hide_word_preview()
     old.destroy()
   except tk.TclError:
    pass

  self.preview_area = tk.Frame(host, bg=BG_PANEL, highlightthickness=0)
  self.preview_area.pack(fill='both', expand=True)
  self.preview_area.grid_rowconfigure(1, weight=1)
  self.preview_area.grid_columnconfigure(0, weight=1)

  preview_head = tk.Frame(self.preview_area, bg=BG_HEADER)
  preview_head.grid(row=0, column=0, sticky='ew')
  tk.Label(preview_head, text=RLM+'معاينة وتفاصيل الملف', bg=BG_HEADER, fg=ACCENT_MATRIX, font=(TERM_FONT, 10, 'bold')).pack(side='right', padx=10, pady=7)
  self.preview_panel_close = ttk.Button(preview_head, text='×', width=3, command=self.toggle_preview_panel)
  self.preview_panel_close.pack(side='left', padx=5, pady=4)
  tk.Label(preview_head, text='[PREVIEW]', bg=BG_HEADER, fg=FG_MUTED, font=(MONO_FONT, 8, 'bold')).pack(side='left', padx=4)

  self.preview_image = tk.Canvas(self.preview_area, bg=BG_VOID, highlightthickness=0)
  self.preview_image.grid(row=1, column=0, sticky='nsew', padx=6, pady=6)
  self.preview_image.bind('<ButtonPress-1>', self.preview_pan_start)
  self.preview_image.bind('<B1-Motion>', self.preview_pan_move)
  self.preview_image.bind('<MouseWheel>', self.preview_wheel)
  self.preview_image.bind('<Configure>', lambda e: self._on_preview_canvas_configure(e) if hasattr(self, '_on_preview_canvas_configure') else None, add='+')
  self.preview_image._no_global_scroll = True

  self.preview_meta = tk.Label(
   self.preview_area,
   text=RLM+'اختر ملفًا أو مجلدًا لعرض المعاينة والتفاصيل.\n\nانقر مرة للمعاينة، وانقر مرتين لفتح الملف.',
   bg=BG_PANEL, fg=FG_PRIMARY, font=(TERM_FONT, 9), justify='right', anchor='ne', wraplength=310,
  )
  self.preview_meta.grid(row=2, column=0, sticky='ew', padx=10, pady=(0, 8))

  def _sync_meta_wrap(event=None):
   try:
    if self.preview_area.winfo_exists() and self.preview_meta.winfo_exists():
     w = max(180, self.preview_area.winfo_width() - 24)
     self.preview_meta.configure(wraplength=w)
   except tk.TclError:
    pass
   if hasattr(self, 'schedule_preview_refit'):
    self.schedule_preview_refit()
  self.preview_area.bind('<Configure>', _sync_meta_wrap, add='+')

  self.preview_related_container = tk.Frame(self.preview_area, bg=BG_HEADER, highlightbackground=BORDER_DIM, highlightthickness=1)
  self.preview_related_container.grid(row=3, column=0, sticky='ew', padx=8, pady=(0, 4))
  self.preview_related_container.grid_columnconfigure(0, weight=1)
  self.preview_related_container.grid_remove()

  self._preview_related_current_path = None
  self._last_related_sig = None
  rel_hdr = tk.Frame(self.preview_related_container, bg=BG_HEADER)
  rel_hdr.grid(row=0, column=0, sticky='ew', padx=4, pady=(3, 1))
  self.preview_related_label = tk.Label(rel_hdr, text='', bg=BG_HEADER, fg=ACCENT_CYAN, font=(TERM_FONT, 8, 'bold'))
  self.preview_related_label.pack(side='right', padx=(4, 2))
  self.preview_related_tree_btn = tk.Button(
   rel_hdr, text=RLM+'🕸 شجرة الملفات المرتبطة',
   command=lambda: self.show_relations_view(self.project, focus_file=getattr(self, '_preview_related_current_path', None)) if hasattr(self, 'show_relations_view') else None,
   bg=BG_SELECTED, fg=ACCENT_MATRIX, activebackground=ACCENT_MATRIX, activeforeground=BG_VOID,
   relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'), padx=7, pady=1, cursor='hand2',
  )
  self.preview_related_tree_btn.pack(side='left', padx=(2, 2))

  self.preview_related_canvas = tk.Canvas(self.preview_related_container, bg=BG_HEADER, height=38, width=120, highlightthickness=0)
  self.preview_related_canvas.grid(row=1, column=0, sticky='ew', padx=2, pady=(0, 2))
  self.preview_related_canvas._no_global_scroll = True

  self.preview_related_strip = tk.Frame(self.preview_related_canvas, bg=BG_HEADER)
  self.preview_related_window = self.preview_related_canvas.create_window((0, 0), window=self.preview_related_strip, anchor='nw')

  def _on_related_configure(event=None):
   if not self.preview_related_canvas.winfo_exists(): return
   bbox = self.preview_related_canvas.bbox('all')
   if bbox:
    self.preview_related_canvas.configure(scrollregion=(0, 0, max(bbox[2], self.preview_related_canvas.winfo_width()), 38))
  self.preview_related_strip.bind('<Configure>', _on_related_configure)

  def _scroll_related_strip(event):
   if not self.preview_related_canvas.winfo_exists(): return 'break'
   if self.preview_related_strip.winfo_reqwidth() > self.preview_related_canvas.winfo_width() + 4:
    self.preview_related_canvas.xview_scroll(int(-event.delta / 120), 'units')
   return 'break'

  self.preview_related_canvas.bind('<MouseWheel>', _scroll_related_strip)
  self.preview_related_canvas.bind('<Shift-MouseWheel>', _scroll_related_strip)

  controls = tk.Frame(self.preview_area, bg=BG_PANEL)
  controls.grid(row=4, column=0, sticky='ew', padx=8, pady=(0, 8))
  self.preview_zoom_out_btn = ttk.Button(controls, text='−', width=3, command=lambda: self.zoom_preview(-.15))
  self.preview_zoom_in_btn = ttk.Button(controls, text='＋', width=3, command=lambda: self.zoom_preview(.15))
  self.preview_print_btn = tk.Button(
   controls, text=RLM+'🖨 طباعة',
   command=lambda: self.open_quick_print(paths=getattr(self, 'preview_current_path', None)),
   bg=BG_HEADER, fg=ACCENT_MATRIX, activebackground=ACCENT_MATRIX, activeforeground=BG_VOID,
   disabledforeground=FG_MUTED, relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'),
   padx=8, pady=3, cursor='hand2', state='disabled',
  )
  self.preview_cad_btn = tk.Button(
   controls, text=RLM+'[🔍 عارض CAD التفاعلي]',
   command=lambda: self.open_cad_viewer(Path(self.preview_current_path)) if getattr(self, 'preview_current_path', None) and hasattr(self, 'open_cad_viewer') else None,
   bg=BG_SELECTED, fg=ACCENT_CYAN, activebackground=ACCENT_CYAN, activeforeground=BG_VOID,
   disabledforeground=FG_MUTED, relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'),
   padx=7, pady=3, cursor='hand2',
  )
  self.preview_archive_btn = tk.Button(
   controls, text=RLM+'[📦 تصفح الأرشيف]',
   command=lambda: self.open_archive_viewer(Path(self.preview_current_path)) if getattr(self, 'preview_current_path', None) and hasattr(self, 'open_archive_viewer') else None,
   bg=BG_SELECTED, fg=ACCENT_AMBER, activebackground=ACCENT_AMBER, activeforeground=BG_VOID,
   relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'), padx=7, pady=3, cursor='hand2',
  )
  self.preview_page_prev_btn = ttk.Button(controls, text=RLM+'◀ صفحة', command=lambda: self.change_pdf_page(-1))
  self.preview_page_next_btn = ttk.Button(controls, text=RLM+'صفحة ▶', command=lambda: self.change_pdf_page(1))
  self._sync_preview_print_btn(None)
  return self.preview_area

 def _ensure_preview_host(self):
  """Ensures `self.preview_area` is mounted in the currently visible mode's preview host."""
  if self._is_miller_active():
   host = self.miller_view.preview_content_host
  else:
   host = getattr(self, 'list_preview_host', None)
  if host is None or not host.winfo_exists():
   return
  cur_area = getattr(self, 'preview_area', None)
  if cur_area is not None and cur_area.winfo_exists() and cur_area.master is host:
   return
  prev_path = getattr(self, 'preview_current_path', None)
  self._build_preview_pane(host)
  if prev_path and Path(prev_path).exists():
   if self._is_miller_active():
    sel = self.miller_view.get_selected_path()
    if sel and Path(sel).is_file() and not self.miller_view.is_preview_dismissed:
     self.preview_path(sel)
   else:
    self.preview_path(prev_path)

 def _sync_view_mode_pills(self):
  """Updates the Columns | List segmented pill styling and preview toggle button."""
  active_miller = self._is_miller_active()
  can_columns = (getattr(self, 'mode', 'folder') == 'folder' and getattr(self, 'view_mode', 'files') == 'files')
  btn_c = getattr(self, '_view_btn_columns', None)
  btn_l = getattr(self, '_view_btn_list', None)
  if btn_c and btn_c.winfo_exists() and btn_l and btn_l.winfo_exists():
   btn_c.configure(
    bg=BG_SELECTED if active_miller else BG_VOID,
    fg=ACCENT_MATRIX if active_miller else (FG_PRIMARY if can_columns else FG_MUTED),
    font=(TERM_FONT, 8, 'bold' if active_miller else 'normal'),
   )
   btn_l.configure(
    bg=BG_SELECTED if not active_miller else BG_VOID,
    fg=ACCENT_MATRIX if not active_miller else FG_PRIMARY,
    font=(TERM_FONT, 8, 'bold' if not active_miller else 'normal'),
   )

 def _sync_explorer_view_mode(self):
  """Switches between MillerColumnsView and List view cleanly based on mode/view_mode/explorer_view_mode."""
  mv = getattr(self, 'miller_view', None)
  lv = getattr(self, 'list_view_container', None)
  if mv is None or lv is None or not mv.winfo_exists() or not lv.winfo_exists():
   return
  want_miller = self._is_miller_active()
  if want_miller:
   lv.grid_remove()
   mv.grid(row=0, column=0, sticky='nsew')
  else:
   mv.grid_remove()
   lv.grid(row=0, column=0, sticky='nsew')
  self._ensure_preview_host()
  self._sync_view_mode_pills()

 def set_explorer_view_mode(self, view_mode):
  """Switch Explorer between 'columns' (Strata Miller Columns) and 'list' (Treeview)."""
  mode = 'columns' if str(view_mode).lower() == 'columns' else 'list'
  if mode == 'columns':
   if getattr(self, 'view_mode', 'files') != 'files' or getattr(self, 'mode', 'folder') != 'folder':
    self.mode = 'folder'
    self.view_mode = 'files'
    if hasattr(self, 'collection_button') and self.collection_button.winfo_exists():
     self.collection_button.pack_forget()
    self._update_top_action_bars()
  self.explorer_view_mode = mode
  self._sync_explorer_view_mode()
  if self._is_miller_active():
   self._sync_miller_to_current()
   try:
    self.miller_view.focus_set()
   except tk.TclError:
    pass
  else:
   if hasattr(self, 'file_tree') and self.file_tree.winfo_exists():
    self.populate()
    try:
     self.file_tree.focus_set()
    except tk.TclError:
     pass
  if hasattr(self, '_tabs_sync_current') and not getattr(self, '_tabs_restoring', False):
   self._tabs_sync_current()

 def _render_interactive_breadcrumb(self, target_dir=None, custom_label=None):
  """Renders clickable breadcrumb segments in Modern mode and updates self.breadcrumb in both modes."""
  bar = getattr(self, 'breadcrumb_bar', None)
  has_bar = bool(bar and bar.winfo_exists())
  if has_bar:
   for w in list(bar.winfo_children()):
    w.destroy()

  if custom_label is not None:
   if hasattr(self, 'breadcrumb'):
    self.breadcrumb.set(RLM + custom_label)
   if has_bar:
    tk.Label(bar, text=RLM + custom_label, bg=BG_PANEL, fg=ACCENT_CYAN, font=(TERM_FONT, 9, 'bold')).pack(side='left', padx=6)
   return

  root = getattr(self, 'root', None)
  cur = Path(target_dir) if target_dir else getattr(self, 'current', None)
  proj = getattr(self, 'project', '') or (root.name if root else '')
  if not root or not cur:
   if hasattr(self, 'breadcrumb'):
    self.breadcrumb.set(proj)
   return

  segments = [(proj, root)]
  try:
   rel = cur.resolve().relative_to(root.resolve())
   acc = root.resolve()
   for part in rel.parts:
    acc = acc / part
    segments.append((part, acc))
   rel_str = tr('المجلد الرئيسي') if not rel.parts else rel.as_posix()
   if hasattr(self, 'breadcrumb'):
    self.breadcrumb.set((RLM if is_rtl() else '') + f'{tr("المسار:")}  {proj}  /  {rel_str}')
  except Exception:
   if hasattr(self, 'breadcrumb'):
    self.breadcrumb.set(RLM + str(cur))

  if not has_bar:
   return

  # Show tail segments if deeply nested so the bar never overflows
  if len(segments) > 6:
   display_segs = [segments[0], ('…', None)] + segments[-4:]
  else:
   display_segs = segments

  for idx, (lbl, seg_path) in enumerate(display_segs):
   if idx > 0:
    tk.Label(bar, text='/', bg=BG_PANEL, fg=FG_MUTED, font=(MONO_FONT, 9)).pack(side='left', padx=2)
   is_last = (idx == len(display_segs) - 1)
   if seg_path is None:
    tk.Label(bar, text=lbl, bg=BG_PANEL, fg=FG_MUTED, font=(TERM_FONT, 9)).pack(side='left', padx=2)
   else:
    btn = tk.Button(
     bar,
     text=lbl,
     command=lambda p=seg_path: self._navigate_breadcrumb(p),
     bg=BG_SELECTED if is_last else BG_PANEL,
     fg=ACCENT_MATRIX if is_last else ACCENT_CYAN,
     activebackground=BG_HOVER, activeforeground=ACCENT_MATRIX,
     relief='flat', borderwidth=0,
     font=(TERM_FONT, 9, 'bold' if is_last else 'normal'),
     padx=6, pady=2, cursor='hand2',
    )
    btn._rasd_no_translate = True
    btn.pack(side='left', padx=1)

 def _navigate_breadcrumb(self, target_dir):
  p = Path(target_dir)
  if not p.is_dir():
   return
  self.view_mode = 'files'
  self.mode = 'folder'
  if self._is_miller_active():
   self.current = p
   if self.root and p.resolve() == self.root.resolve():
    self.miller_view.set_root(self.root)
   else:
    self.miller_view.navigate_to(p)
   self._render_interactive_breadcrumb(p)
   if hasattr(self, '_tabs_sync_current') and not getattr(self, '_tabs_restoring', False):
    self._tabs_sync_current()
  else:
   self.navigate_to(p)

 def _miller_list_dir(self, dir_path):
  """Lists directory entries for MillerColumnsView respecting Rasd's filters, favorites, and tags."""
  dp = Path(dir_path)
  if not dp.is_dir():
   return []
  try:
   items = list(dp.iterdir())
  except OSError:
   return []

  fav_set = set()
  tags_map = {}
  folder_tags_map = {}
  linked_set = set()
  try:
   import relation_store
   linked_set.update(relation_store.all_linked_paths(getattr(self, 'project', None)))
  except Exception:
   pass
  try:
   with connect() as c:
    for r in c.execute('SELECT path FROM favorites WHERE project=?', (self.project,)).fetchall():
     if r[0]:
      fav_set.add(os.path.normcase(str(Path(r[0]).resolve())))
    prefix = (str(dp.resolve()).rstrip('\\/') + os.sep).lower()
    for r in c.execute('SELECT path, tag FROM tags WHERE lower(path) LIKE ?', (prefix + '%',)).fetchall():
     if r[0]:
      k = os.path.normcase(str(Path(r[0]).resolve()))
      tags_map.setdefault(k, []).append(r[1])
    for r in c.execute('SELECT path, tag FROM folder_tags WHERE project=?', (self.project,)).fetchall():
     if r[0]:
      folder_tags_map.setdefault(r[0], []).append(r[1])
    for r in c.execute('SELECT path1, path2 FROM file_links').fetchall():
     for raw_p in (r[0], r[1]):
      if raw_p:
       try:
        linked_set.add(os.path.normcase(str(Path(raw_p).resolve())))
       except OSError:
        pass
  except Exception:
   pass

  active_group = getattr(self, 'folder_group', 'الكل')
  tag_var = getattr(self, 'tag_filter_var', None)
  active_tag = tag_var.get() if tag_var else 'الكل'

  entries = []
  root_res = self.root.resolve() if getattr(self, 'root', None) else None
  for p in items:
   try:
    if p.name.startswith('.') or is_task_internal_artifact(p):
     continue
    st = p.stat()
    is_dir = p.is_dir()
   except OSError:
    continue

   norm_p = os.path.normcase(str(p.resolve()))
   item_tags = list(tags_map.get(norm_p, []))
   if is_dir and root_res is not None:
    try:
     rel = p.resolve().relative_to(root_res).as_posix()
     for ft in folder_tags_map.get(rel, []):
      if ft not in item_tags:
       item_tags.append(ft)
    except ValueError:
     pass

   if not is_dir and active_group != 'الكل' and classify(p.suffix.lower()) != active_group:
    continue
   if active_tag != 'الكل':
    if active_tag.casefold() not in [t.casefold() for t in item_tags]:
     continue

   entries.append(MillerEntry(
    path=p.resolve(),
    name=p.name,
    is_dir=is_dir,
    size=0 if is_dir else int(st.st_size),
    mtime=float(st.st_mtime),
    ext='' if is_dir else p.suffix.lower(),
    is_favorite=(norm_p in fav_set),
    tags=tuple(item_tags),
    badge=('🔗' if norm_p in linked_set else ''),
   ))
  return entries

 def _miller_on_preview_file(self, path):
  if hasattr(self, 'preview_path'):
   self.preview_path(path)

 def _miller_on_hide_preview(self):
  if hasattr(self, 'pause_preview_media'):
   self.pause_preview_media()
  if hasattr(self, 'clear_preview_display'):
   self.clear_preview_display()

 def _miller_on_pause_media(self):
  if hasattr(self, 'pause_preview_media'):
   self.pause_preview_media()

 def _miller_on_open_file(self, path):
  p = Path(path)
  if p.is_file():
   self.open_file(p)

 def _miller_on_context_menu(self, event, path, is_dir, col_idx):
  if hasattr(self, 'context_menu_for_path'):
   self.context_menu_for_path(event, path, is_dir=is_dir, col_idx=col_idx)

 def _miller_on_selection_changed(self, path, is_dir, col_idx):
  self._miller_selected_path = Path(path) if path else None
  self._miller_selected_col = col_idx
  mv = getattr(self, 'miller_view', None)
  cur_dir = mv.get_current_dir() if (mv and mv.winfo_exists()) else getattr(self, 'root', None)
  dir_changed = False
  if cur_dir and Path(cur_dir).is_dir():
   resolved_cur = Path(cur_dir).resolve()
   prev_cur = getattr(self, '_last_miller_filter_dir', None)
   if prev_cur is None or prev_cur != resolved_cur:
    self._last_miller_filter_dir = resolved_cur
    dir_changed = True
   self.current = Path(cur_dir)
  self._render_interactive_breadcrumb(self.current)
  if dir_changed and getattr(self, 'mode', 'folder') == 'folder' and getattr(self, 'view_mode', 'files') == 'files':
   self._schedule_miller_filter_bar_sync()
  self._update_miller_selection_bar()
  if hasattr(self, 'status'):
   sel_paths = mv.get_selected_paths() if (mv and mv.winfo_exists() and hasattr(mv, 'get_selected_paths')) else []
   if len(sel_paths) > 1:
    self.status.set(RLM + f'تم تحديد {len(sel_paths):,} عنصر')
   elif path:
    p = Path(path)
    kind = tr('مجلد') if is_dir else (p.suffix.lower() or tr('ملف'))
    self.status.set(RLM + f'{p.name}  ·  {kind}')
   elif mv and mv.winfo_exists() and 0 <= col_idx < len(mv.columns):
    cnt = len(mv.columns[col_idx].get_visible_entries())
    self.status.set(RLM + f'الإجمالي: {cnt:,} عنصر')
  if hasattr(self, '_tabs_capture_active') and not getattr(self, '_tabs_restoring', False):
   self._tabs_capture_active()
   if hasattr(self, '_tabs_render'):
    self._tabs_render()

 def _schedule_miller_filter_bar_sync(self):
  old_after = getattr(self, '_miller_filter_bar_after', None)
  if old_after is not None:
   try:
    self.after_cancel(old_after)
   except tk.TclError:
    pass
  try:
   self._miller_filter_bar_after = self.after(50, self._run_miller_filter_bar_sync)
  except tk.TclError:
   self._run_miller_filter_bar_sync()

 def _run_miller_filter_bar_sync(self):
  self._miller_filter_bar_after = None
  if hasattr(self, 'explorer_page') and self.explorer_page.winfo_exists():
   self.rebuild_folder_tabs()

 def _update_miller_selection_bar(self):
  bar = getattr(self, 'selection_bar', None)
  label = getattr(self, 'selection_label', None)
  if not bar or not bar.winfo_exists() or not label:
   return
  if not self._is_miller_active():
   return
  mv = getattr(self, 'miller_view', None)
  paths = mv.get_selected_paths() if (mv and mv.winfo_exists() and hasattr(mv, 'get_selected_paths')) else []
  if not paths:
   bar.grid_remove()
   return
  dirs = [p for p in paths if p.is_dir()]
  files = [p for p in paths if p.is_file()]
  n = len(paths)
  if dirs and not files:
   label.configure(text=RLM + f'تم تحديد {len(dirs):,} مجلد')
  elif files and not dirs:
   label.configure(text=RLM + f'تم تحديد {len(files):,} ملف')
  else:
   label.configure(text=RLM + f'تم تحديد {n:,} عنصر ({len(dirs)} مجلد، {len(files)} ملف)')
  for b in (bar._btn_print, bar._btn_folder_spec, bar._btn_remove_spec, bar._btn_file_tag, bar._btn_fav, bar._btn_copy, bar._btn_clear_tags):
   b.pack_forget()
  printable_files = [p for p in files if pe.is_printable_file(p)]
  if printable_files:
   bar._btn_print.configure(text=RLM + (f'🖨 طباعة سريعة ({len(printable_files)})' if len(printable_files) > 1 else '🖨 طباعة سريعة'))
   bar._btn_print.pack(side='right', padx=3, pady=4)
  if dirs:
   bar._btn_folder_spec.pack(side='right', padx=3, pady=4)
  if files or dirs:
   bar._btn_file_tag.pack(side='right', padx=3, pady=4)
  bar._btn_fav.pack(side='right', padx=3, pady=4)
  bar._btn_copy.pack(side='right', padx=3, pady=4)
  if files or dirs:
   bar._btn_clear_tags.pack(side='right', padx=3, pady=4)
  bar.grid()

 def _miller_on_root_changed(self, root_path):
  self._render_interactive_breadcrumb(root_path)

 def _miller_on_column_width_changed(self, new_width):
  if hasattr(self, 'set_miller_setting'):
   try:
    self.set_miller_setting('miller_column_width', int(new_width), apply=False)
   except Exception:
    pass

 def _miller_on_preview_resized(self, width=None, height=None):
  if hasattr(self, 'schedule_preview_refit'):
   self.schedule_preview_refit(width=width, height=height)

 def _miller_on_space_action(self):
  """When previewing a video in Miller Columns, Space toggles play/pause instead of dismissing."""
  if getattr(self, 'video_preview_active', False) and hasattr(self, 'toggle_video_play'):
   mv = getattr(self, 'miller_view', None)
   if mv is not None and not getattr(mv, 'is_preview_dismissed', False):
    self.toggle_video_play()
    return True
  return False

 def update_nav_buttons(self):
  """Updates classic nav buttons when present; safe no-op in Modern mode."""
  buttons = getattr(self, 'nav_buttons', None) or ()
  if len(buttons) == 4:
   can_back = bool(getattr(self, 'backstack', None))
   can_fwd = bool(getattr(self, 'forwardstack', None))
   can_up = False
   try:
    if getattr(self, 'current', None) and getattr(self, 'root', None):
     can_up = Path(self.current).resolve() != Path(self.root).resolve()
   except Exception:
    can_up = False
   states = ('normal' if can_back else 'disabled', 'normal' if can_fwd else 'disabled', 'normal' if can_up else 'disabled', 'normal')
   for btn, st in zip(buttons, states):
    try:
     if btn and btn.winfo_exists():
      btn.configure(state=st)
    except tk.TclError:
     pass
   return
  for btn in buttons:
   try:
    if btn and btn.winfo_exists():
     btn.configure(state='normal')
   except tk.TclError:
    pass

 def _sync_miller_to_current(self):
  mv = getattr(self, 'miller_view', None)
  if mv is None or not mv.winfo_exists() or not getattr(self, 'root', None):
   return
  root = Path(self.root).resolve()
  cur = Path(getattr(self, 'current', None) or root).resolve()
  if mv.root_path is None or mv.root_path.resolve() != root:
   mv.set_root(root)
  if cur != root:
   try:
    cur.relative_to(root)
    if mv.get_current_dir() is None or mv.get_current_dir().resolve() != cur:
     mv.navigate_to(cur)
   except ValueError:
    mv.set_root(root)
  self._render_interactive_breadcrumb(cur)

 def _refresh_miller_columns(self):
  mv = getattr(self, 'miller_view', None)
  if mv is None or not mv.winfo_exists():
   return
  for idx in range(len(mv.columns)):
   try:
    mv.refresh_column(idx)
   except Exception:
    pass

 def _on_miller_settings_applied(self, cfg):
  self._sync_view_mode_pills()

 def build_explorer(self):
  with connect() as c:
   c.execute('CREATE TABLE IF NOT EXISTS file_links(project TEXT, path1 TEXT, path2 TEXT, PRIMARY KEY(path1, path2))')
   c.execute('CREATE TABLE IF NOT EXISTS recycle_bin(id INTEGER PRIMARY KEY AUTOINCREMENT, project TEXT, original_path TEXT, bin_path TEXT, deleted_at TEXT)')
   c.execute('CREATE TABLE IF NOT EXISTS folder_specialty_catalog(project TEXT, tag TEXT, created TEXT, PRIMARY KEY(project, tag))')
   c.execute('INSERT OR IGNORE INTO folder_specialty_catalog(project, tag, created) SELECT DISTINCT project, tag, created FROM folder_tags WHERE project=?', (self.project,))

  self.clear()
  h = self.header(self.project, show_search=True)
  ttk.Button(h, text=RLM+'← المشاريع', command=self.show_home).pack(side='right', padx=10, pady=12)

  if self._is_classic_explorer():
   self._build_classic_explorer()
   return

  self.explorer_page = tk.Frame(self, bg=BG_VOID)
  self.explorer_page.pack(fill='both', expand=True, padx=8, pady=(4, 6))
  self.query = tk.StringVar()
  self.mode = getattr(self, 'mode', 'folder') or 'folder'
  self.explorer_view_mode = getattr(self, 'explorer_view_mode', 'columns') or 'columns'
  self.project_group = getattr(self, 'project_group', 'الكل')
  self.folder_group = getattr(self, 'folder_group', 'الكل')
  self.local_group = 'محتويات هذا المجلد'
  self.preview_photo = None
  self.view_mode = 'files'
  self._last_related_target = None
  self._miller_selected_path = None
  self._miller_selected_col = 0
  # Removed docked workspace_rail — Workspace menu lives in Win+Space Quick Workspace overlay
  self.workspace_rail = None
  self.rail_tags = None
  self.rail_nav_buttons = {}

  self.explorer_page.grid_columnconfigure(0, weight=1)
  self.explorer_page.grid_rowconfigure(3, weight=1)

  # Hidden compatibility alias so legacy references to self.center still resolve
  self.center = self.explorer_page
  self.project_tabs_bar = tk.Frame(self.explorer_page, bg=BG_VOID)
  self.project_nb = ttk.Notebook(self.project_tabs_bar)
  self.project_nb.bind('<<NotebookTabChanged>>', self.project_tab_changed)

  # === Row 0: Sleek Compact Strata Explorer Toolbar ===
  toolbar = tk.Frame(self.explorer_page, bg=BG_PANEL, highlightbackground=BORDER_DIM, highlightthickness=1)
  toolbar._rasd_natural_order = True
  toolbar.grid(row=0, column=0, sticky='ew', pady=(0, 3))
  self.explorer_toolbar = toolbar

  # Left side: Interactive Breadcrumb (4 nav buttons removed in v0.46 polish)
  self.nav_buttons = []
  self.breadcrumb = tk.StringVar()
  self.breadcrumb_bar = tk.Frame(toolbar, bg=BG_PANEL)
  self.breadcrumb_bar._rasd_no_side_mirror = True
  self.breadcrumb_bar.pack(side='left', fill='x', expand=True, padx=(8, 6), pady=3)
  self.breadcrumb_label = tk.Label(self.explorer_page, textvariable=self.breadcrumb, bg=BG_PANEL, fg=ACCENT_CYAN)

  # Right side: Quick Actions + Preview Toggle + View-Mode Pill + Quick Workspace
  right_tools = tk.Frame(toolbar, bg=BG_PANEL)
  right_tools._rasd_no_side_mirror = True
  right_tools.pack(side='right', padx=(4, 6), pady=4)

  # Quick Workspace button (replaces docked sidebar)
  ws_shortcut = ''
  if hasattr(self, 'get_workspace_shortcut'):
   try:
    ws_shortcut = self.get_workspace_shortcut() or ''
   except Exception:
    ws_shortcut = ''
  if not ws_shortcut:
   try:
    ws_shortcut = str(get_app_setting('workspace_shortcut', '') or '').strip()
   except Exception:
    ws_shortcut = ''
  ws_shortcut = ws_shortcut or 'Win+Space'
  self.workspace_overlay_btn = tk.Button(
   right_tools,
   text=f'⌘ Workspace · {ws_shortcut}',
   command=lambda: self.open_quick_palette() if hasattr(self, 'open_quick_palette') else None,
   bg=BG_HEADER, fg=ACCENT_CYAN, activebackground=BG_SELECTED, activeforeground=ACCENT_MATRIX,
   relief='solid', borderwidth=1, font=(MONO_FONT, 8, 'bold'), padx=8, pady=3, cursor='hand2',
  )
  self.workspace_overlay_btn._rasd_no_translate = True
  self.workspace_overlay_btn.pack(side='right', padx=(4, 0))
  self._explorer_ws_btn = self.workspace_overlay_btn

  # Active View-Mode Segmented Pill (Columns | List)
  view_pill = tk.Frame(right_tools, bg=BG_VOID, highlightbackground=BORDER_DIM, highlightthickness=1)
  view_pill._rasd_no_side_mirror = True
  view_pill.pack(side='right', padx=(4, 4))
  self._view_btn_columns = tk.Button(
   view_pill, text='Columns',
   command=lambda: self.set_explorer_view_mode('columns'),
   bg=BG_SELECTED, fg=ACCENT_MATRIX, activebackground=BG_SELECTED, activeforeground=ACCENT_MATRIX,
   relief='flat', borderwidth=0, font=(TERM_FONT, 8, 'bold'), padx=9, pady=3, cursor='hand2',
  )
  self._view_btn_columns._rasd_no_translate = True
  self._view_btn_columns.pack(side='left')
  tk.Frame(view_pill, bg=BORDER_DIM, width=1).pack(side='left', fill='y')
  self._view_btn_list = tk.Button(
   view_pill, text='List',
   command=lambda: self.set_explorer_view_mode('list'),
   bg=BG_VOID, fg=FG_PRIMARY, activebackground=BG_SELECTED, activeforeground=ACCENT_MATRIX,
   relief='flat', borderwidth=0, font=(TERM_FONT, 8), padx=9, pady=3, cursor='hand2',
  )
  self._view_btn_list._rasd_no_translate = True
  self._view_btn_list.pack(side='left')

  # Preview Panel toggle button
  self.preview_toggle_button = tk.Button(
   right_tools, text='◧ Preview',
   command=self.toggle_preview_panel,
   bg=BG_VOID, fg=FG_PRIMARY, activebackground=BG_SELECTED, activeforeground=ACCENT_MATRIX,
   relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'), padx=8, pady=3, cursor='hand2',
  )
  self.preview_toggle_button._rasd_no_translate = True
  self.preview_toggle_button.pack(side='right', padx=(2, 2))

  # Quick actions: New Folder, Add File, Search
  for txt, cmd in (
   ('⌕', self.show_search_page),
   ('+ File', self.add_files_to_current),
   ('+ Folder', self.create_new_folder),
  ):
   qb = tk.Button(
    right_tools, text=txt, command=cmd,
    bg=BG_VOID, fg=FG_PRIMARY, activebackground=BG_SELECTED, activeforeground=ACCENT_MATRIX,
    relief='solid', borderwidth=1, font=(TERM_FONT, 8), padx=7, pady=3, cursor='hand2',
   )
   qb._rasd_no_translate = True
   qb.pack(side='right', padx=(2, 0))

  # === Row 1: Compact Type Filter & Scope Bar ===
  self.filter_bar = tk.Frame(self.explorer_page, bg=BG_PANEL, highlightbackground=BORDER_DIM, highlightthickness=1)
  self.filter_bar._rasd_natural_order = True
  self.filter_bar.grid(row=1, column=0, sticky='ew', pady=(0, 3))
  self.filter_bar.grid_columnconfigure(1, weight=1)

  self._scope_seg_frame = tk.Frame(self.filter_bar, bg=BG_VOID, highlightbackground=BORDER_DIM, highlightthickness=1)
  self._scope_seg_frame._rasd_natural_order = True
  self._scope_seg_frame.grid(row=0, column=2, sticky='e', padx=(6, 8), pady=3)
  self._scope_btn_folder = tk.Button(
   self._scope_seg_frame, text=RLM+'المجلد الحالي',
   command=lambda: self._set_scope_mode('folder'),
   bg=BG_SELECTED if self.mode == 'folder' else BG_VOID,
   fg=ACCENT_MATRIX if self.mode == 'folder' else FG_MUTED,
   activebackground=BG_SELECTED, activeforeground=ACCENT_MATRIX,
   relief='flat', borderwidth=0, font=(TERM_FONT, 8, 'bold' if self.mode == 'folder' else 'normal'),
   padx=10, pady=3, cursor='hand2',
  )
  self._scope_btn_folder.pack(side='right')
  tk.Frame(self._scope_seg_frame, bg=BORDER_DIM, width=1).pack(side='right', fill='y')
  self._scope_btn_project = tk.Button(
   self._scope_seg_frame, text=RLM+'المشروع بالكامل',
   command=lambda: self._set_scope_mode('project'),
   bg=BG_SELECTED if self.mode == 'project' else BG_VOID,
   fg=ACCENT_MATRIX if self.mode == 'project' else FG_MUTED,
   activebackground=BG_SELECTED, activeforeground=ACCENT_MATRIX,
   relief='flat', borderwidth=0, font=(TERM_FONT, 8, 'bold' if self.mode == 'project' else 'normal'),
   padx=10, pady=3, cursor='hand2',
  )
  self._scope_btn_project.pack(side='right')

  self.project_filter_canvas = tk.Canvas(self.filter_bar, bg=BG_PANEL, height=32, highlightthickness=0)
  self.project_filter_canvas.grid(row=0, column=1, sticky='ew', padx=(4, 4), pady=2)
  self.project_filter_canvas._no_global_scroll = True
  self.type_filter_controls = tk.Frame(self.project_filter_canvas, bg=BG_PANEL)
  self.type_filter_controls._rasd_natural_order = True
  self.project_filter_window = self.project_filter_canvas.create_window((0, 0), window=self.type_filter_controls, anchor='nw')

  def _on_filter_configure(event=None):
   if not self.project_filter_canvas.winfo_exists(): return
   bbox = self.project_filter_canvas.bbox('all')
   if bbox:
    self.project_filter_canvas.configure(scrollregion=(0, 0, max(bbox[2], self.project_filter_canvas.winfo_width()), 32))
  self.type_filter_controls.bind('<Configure>', _on_filter_configure)

  def _scroll_filter_bar(event):
   if not self.project_filter_canvas.winfo_exists(): return 'break'
   if self.type_filter_controls.winfo_reqwidth() > self.project_filter_canvas.winfo_width() + 4:
    self.project_filter_canvas.xview_scroll(int(-event.delta / 120), 'units')
   return 'break'

  self.project_filter_canvas.bind('<MouseWheel>', _scroll_filter_bar)
  self.project_filter_canvas.bind('<Shift-MouseWheel>', _scroll_filter_bar)
  self._scroll_filter_bar_fn = _scroll_filter_bar

  right_meta = tk.Frame(self.filter_bar, bg=BG_PANEL)
  right_meta._rasd_natural_order = True
  right_meta.grid(row=0, column=0, sticky='w', padx=(8, 4), pady=3)
  self._more_types_menu = tk.Menu(right_meta, tearoff=0, bg=BG_PANEL, fg=FG_PRIMARY, activebackground=BG_SELECTED, activeforeground=ACCENT_MATRIX, font=(TERM_FONT, 9), borderwidth=1, relief='solid')
  self._more_types_btn = tk.Button(
   right_meta, text=(RLM if is_rtl() else '') + tr('أخرى ▾'),
   command=self._popup_more_types_menu,
   bg=BG_VOID, fg=FG_MUTED, activebackground=BG_SELECTED, activeforeground=ACCENT_CYAN,
   relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'), padx=8, pady=2, cursor='hand2',
  )
  self._more_types_btn.pack(side='left', padx=(0, 8))
  self.filter_context = tk.Label(right_meta, text='', bg=BG_PANEL, fg=ACCENT_CYAN, font=(TERM_FONT, 9, 'bold'))
  self.filter_context.pack(side='left', padx=2)

  # Hidden compatibility widgets for legacy folder_filter references
  self.folder_filter_bar = tk.Frame(self.explorer_page, bg=BG_VOID)
  self.folder_menu_var = tk.StringVar(value='الكل')
  self.folder_menu_items = {}
  self.folder_type_menu = tk.Menu(self.folder_filter_bar, tearoff=0, bg=BG_PANEL, fg=FG_PRIMARY, activebackground=BG_SELECTED, activeforeground=ACCENT_MATRIX, font=(TERM_FONT, 9), borderwidth=1, relief='solid')
  self.folder_type_button = ttk.Menubutton(self.folder_filter_bar, textvariable=self.folder_menu_var, menu=self.folder_type_menu, style='Office.TMenubutton', direction='above')
  self.folder_type_filter_controls = None
  self.folder_filter_context = tk.Label(self.folder_filter_bar, text=RLM+'المجلد الحالي', bg=BG_VOID, fg=FG_MUTED, font=(TERM_FONT, 9, 'bold'))

  # === Row 2: Tag / Specialty / Activity Filter Bar ===
  actions = tk.Frame(self.explorer_page, bg=BG_VOID)
  actions.grid(row=2, column=0, sticky='ew', pady=(0, 3))
  self.rail_toggle_button = self.workspace_overlay_btn  # safe compatibility alias

  self.tag_filter_frame = tk.Frame(actions, bg=BG_VOID)
  self.tag_filter_frame._rasd_natural_order = True
  self.tag_filter_frame.pack(side='left', fill='x', expand=True, padx=2)
  tk.Label(self.tag_filter_frame, text=RLM+'الوسوم:', bg=BG_VOID, fg=FG_MUTED, font=(TERM_FONT, 9, 'bold')).pack(side='left', padx=(4, 4))
  self.tag_filter_var = tk.StringVar(value=getattr(self, '_restore_tag_filter', 'الكل'))
  self.tag_filter_box = ttk.Combobox(self.tag_filter_frame, textvariable=self.tag_filter_var, values=('الكل',), state='readonly', width=14, justify='right', style='Office.TCombobox')
  self.tag_filter_box.bind('<<ComboboxSelected>>', self.tag_filter_changed)

  self._tag_pills_canvas = tk.Canvas(self.tag_filter_frame, bg=BG_VOID, height=26, highlightthickness=0, borderwidth=0)
  self._tag_pills_canvas._no_global_scroll = True
  self._tag_pills_canvas.pack(side='left', fill='x', expand=True, padx=(0, 4))
  self._tag_pills_inner = tk.Frame(self._tag_pills_canvas, bg=BG_VOID)
  self._tag_pills_inner._rasd_natural_order = True
  self._tag_pills_canvas.create_window((0, 0), window=self._tag_pills_inner, anchor='nw')
  self._tag_pills_inner.bind('<Configure>', lambda _e: self._tag_pills_canvas.configure(scrollregion=(0, 0, max(self._tag_pills_inner.winfo_reqwidth(), self._tag_pills_canvas.winfo_width()), 26)) if self._tag_pills_canvas.winfo_exists() else None)
  self._tag_pills_canvas.bind('<MouseWheel>', lambda e: (self._tag_pills_canvas.xview_scroll(-1 if e.delta > 0 else 1, 'units'), 'break')[1])

  self.tag_manager_button = tk.Button(
   self.tag_filter_frame, text=RLM+'⚙ إدارة', command=self.manage_file_tags,
   bg=BG_PANEL, fg=ACCENT_CYAN, activebackground=BG_SELECTED, activeforeground=ACCENT_MATRIX,
   relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'), padx=8, pady=2, cursor='hand2',
  )
  self.tag_manager_button.pack(side='left', padx=(2, 2))
  self._reset_filters_btn = tk.Button(
   self.tag_filter_frame, text=RLM+'× مسح الفلاتر', command=self.reset_explorer_filters,
   bg=BG_PANEL, fg=ACCENT_DANGER, activebackground=BG_HOVER, activeforeground=ACCENT_DANGER,
   relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'), padx=8, pady=2, cursor='hand2',
  )

  self.add_to_specialty_btn = tk.Button(
   actions, text=RLM+'📁 + إضافة مجلد لهذا التخصص',
   command=lambda: self.edit_folder_specialties(preselect_tag=getattr(self, 'specialty_filter', None)),
   bg=BG_HEADER, fg=ACCENT_MATRIX, activebackground=ACCENT_MATRIX, activeforeground=BG_VOID,
   relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'), padx=10, pady=4, cursor='hand2',
  )

  self.changes_filter_frame = tk.Frame(actions, bg=BG_VOID)
  self.changes_filter_frame._rasd_natural_order = True
  self.activity_date_mode = getattr(self, 'activity_date_mode', 'all')
  self.activity_custom_date = getattr(self, 'activity_custom_date', tk.StringVar(value=''))
  tk.Label(self.changes_filter_frame, text=RLM+'تاريخ النشاط:', bg=BG_VOID, fg=FG_MUTED, font=(TERM_FONT, 9, 'bold')).pack(side='left', padx=(5, 4))
  self.activity_filter_btns = {}
  for lbl, m in [('الكل', 'all'), ('اليوم', 'today'), ('أمس', 'yesterday')]:
   b = tk.Button(self.changes_filter_frame, text=RLM+lbl, command=lambda mode=m: self.set_activity_date_filter(mode), bg=BG_SELECTED if self.activity_date_mode == m else BG_PANEL, fg=ACCENT_MATRIX if self.activity_date_mode == m else FG_MUTED, relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'), padx=8, pady=3, cursor='hand2')
   b.pack(side='left', padx=2)
   self.activity_filter_btns[m] = b
  self.activity_cal_btn = tk.Button(self.changes_filter_frame, text=RLM+'🗓 اختر يوم...', command=self.pick_activity_date, bg=BG_PANEL, fg=FG_PRIMARY, relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'), padx=8, pady=3, cursor='hand2')
  self.activity_cal_btn.pack(side='left', padx=2)
  self.activity_Filter_btns_cal = self.activity_cal_btn
  self.activity_days_var = tk.StringVar(value='كل الأيام المسجلة')
  self.activity_days_box = ttk.Combobox(self.changes_filter_frame, textvariable=self.activity_days_var, values=('كل الأيام المسجلة',), state='readonly', width=15, justify='center', style='Office.TCombobox')
  self.activity_days_box.pack(side='left', padx=4)
  self.activity_days_box.bind('<<ComboboxSelected>>', self.on_activity_day_combo)
  tk.Button(self.changes_filter_frame, text=RLM+'🗑 مسح السجل المعروض', command=self.clear_displayed_activity_log, bg=BG_PANEL, fg=ACCENT_DANGER, activebackground=BG_HOVER, relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'), padx=8, pady=3, cursor='hand2').pack(side='left', padx=4)

  self.collection_button = ttk.Button(actions, text=RLM+'عرض الملفات', command=self.show_files_collection)

  # === Row 3: Main Explorer Viewport (Strata Miller Columns + List View) ===
  self.explorer_body = tk.Frame(self.explorer_page, bg=BG_VOID)
  self.explorer_body.grid(row=3, column=0, sticky='nsew')
  self.explorer_body.grid_rowconfigure(0, weight=1)
  self.explorer_body.grid_columnconfigure(0, weight=1)

  # 3A. Strata Miller Columns View (default for 'folder' + 'files' mode)
  mcfg = self.get_miller_settings() if hasattr(self, 'get_miller_settings') else {}
  init_root = Path(self.root).resolve() if getattr(self, 'root', None) else None
  miller_kwargs = dict(
   root_path=init_root,
   sidebar_width=0,
   default_column_width=int(mcfg.get('miller_column_width', 300)),
   preview_reserved=bool(mcfg.get('miller_preview_reserved', True)),
   folder_peeking=bool(mcfg.get('miller_folder_peeking', False)),
   reduced_motion=bool(mcfg.get('miller_reduced_motion', False)),
   list_dir_cb=self._miller_list_dir,
   on_preview_file=self._miller_on_preview_file,
   on_hide_preview=self._miller_on_hide_preview,
   on_pause_media=self._miller_on_pause_media,
   on_open_file=self._miller_on_open_file,
   on_context_menu=self._miller_on_context_menu,
   on_selection_changed=self._miller_on_selection_changed,
   on_root_changed=self._miller_on_root_changed,
   on_column_width_changed=self._miller_on_column_width_changed,
   on_space_action=self._miller_on_space_action,
  )
  try:
   import inspect
   if 'on_preview_resized' in inspect.signature(MillerColumnsView.__init__).parameters:
    miller_kwargs['on_preview_resized'] = self._miller_on_preview_resized
  except Exception:
   pass
  self.miller_view = MillerColumnsView(self.explorer_body, **miller_kwargs)
  if not getattr(self.miller_view, 'on_preview_resized', None):
   self.miller_view.on_preview_resized = self._miller_on_preview_resized

  # 3B. List View Container (used for List toggle, Project scope, & flat collections)
  self.list_view_container = tk.Frame(self.explorer_body, bg=BG_VOID)
  self.list_view_container.grid_rowconfigure(0, weight=1)
  self.list_view_container.grid_columnconfigure(0, weight=1)
  self.list_view_container.grid_columnconfigure(1, weight=0, minsize=360)

  self.file_list_frame = tk.Frame(self.list_view_container, bg=BG_PANEL, highlightbackground=BORDER_DIM, highlightthickness=1)
  self.file_list_frame.grid(row=0, column=0, sticky='nsew')
  self.file_list_frame.grid_rowconfigure(0, weight=1)
  self.file_list_frame.grid_columnconfigure(0, weight=1)
  self.file_tree = self.make_list(self.file_list_frame)
  self.file_tree.grid(row=0, column=0, sticky='nsew')
  self.file_tree_ybar = ttk.Scrollbar(self.file_list_frame, orient='vertical', command=self.file_tree.yview)
  self.file_tree_ybar.grid(row=0, column=1, sticky='ns')
  self.file_tree_xbar = ttk.Scrollbar(self.file_list_frame, orient='horizontal', command=self.file_tree.xview)
  self.file_tree_xbar.grid(row=1, column=0, sticky='ew')
  self.file_tree.configure(yscrollcommand=self.file_tree_ybar.set, xscrollcommand=self.file_tree_xbar.set)

  self.list_preview_host = tk.Frame(self.list_view_container, bg=BG_PANEL, highlightbackground=BORDER_DIM, highlightthickness=1, width=360)
  self.list_preview_host.grid(row=0, column=1, sticky='nsew', padx=(6, 0))
  self.list_preview_host.grid_propagate(False)

  # === Row 4 & 5: Selection Bar + Status & Scan Progress ===
  self.selection_bar, self.selection_label = self.make_selection_bar(self.explorer_page)
  self.selection_bar.grid(row=4, column=0, sticky='ew', pady=(4, 0))
  self.selection_bar.grid_remove()

  self.status = tk.StringVar(value=RLM+'جاهز')
  self.scan_summary = tk.StringVar(value='')
  if getattr(self, '_quest_hud_bar', None) is not None and hasattr(self, 'set_hud_context_status'):
   def _mirror_explorer_status(*_args):
    st = self.status.get().strip()
    sc = self.scan_summary.get().strip()
    combined = f'{st}  ·  {sc}' if (st and sc) else (st or sc)
    self.set_hud_context_status(combined)
   self.status.trace_add('write', _mirror_explorer_status)
   self.scan_summary.trace_add('write', _mirror_explorer_status)
   _mirror_explorer_status()
  else:
   status_row = tk.Frame(self.explorer_page, bg=BG_HEADER)
   status_row.grid(row=5, column=0, sticky='ew', pady=(4, 0))
   tk.Label(status_row, textvariable=self.status, anchor='e', bg=BG_HEADER, fg=ACCENT_MATRIX, font=(TERM_FONT, 9, 'bold'), padx=8, pady=2).pack(side='right')
   tk.Label(status_row, textvariable=self.scan_summary, anchor='w', bg=BG_HEADER, fg=FG_MUTED, font=(TERM_FONT, 8), padx=8).pack(side='left')
  self.scan_progress = ttk.Progressbar(self.explorer_page, mode='indeterminate', length=180)
  self.scan_progress.grid(row=6, column=0, sticky='ew', pady=(2, 0))
  self.scan_progress.grid_remove()

  self._bind_explorer_shortcuts()
  self._sync_explorer_view_mode()
  self.refresh_tag_filters()
  self.rebuild_project_tabs()
  self.rebuild_folder_tabs()
  self.refresh_directory()
  if self._is_miller_active():
   self.after(100, lambda: self.miller_view.focus_set() if hasattr(self, 'miller_view') and self.miller_view.winfo_exists() else None)
  else:
   self.after(100, lambda: self.file_tree.focus_set() if hasattr(self, 'file_tree') and self.file_tree.winfo_exists() else None)

 def _build_classic_explorer(self):
  """Classic v0.45 Explorer layout: left Preview + center List + classic nav buttons + docked WORKSPACE rail."""
  self.explorer_page = tk.Frame(self, bg=BG_VOID)
  self.explorer_page.pack(fill='both', expand=True, padx=8, pady=8)
  self.query = tk.StringVar()
  self.mode = getattr(self, 'mode', 'folder') or 'folder'
  self.project_group = getattr(self, 'project_group', 'الكل')
  self.folder_group = getattr(self, 'folder_group', 'الكل')
  self.local_group = 'محتويات هذا المجلد'
  self.preview_photo = None
  self.view_mode = 'files'
  self._last_related_target = None
  self._miller_selected_path = None
  self._miller_selected_col = 0
  self.miller_view = None
  self.list_view_container = None
  self.breadcrumb_bar = None

  self.explorer_page.grid_rowconfigure(0, weight=1)
  self.explorer_page.grid_columnconfigure(0, weight=0, minsize=350)
  self.explorer_page.grid_columnconfigure(1, weight=1)
  self.explorer_page.grid_columnconfigure(2, weight=0, minsize=188)

  # === Left Preview Buffer ===
  self.list_preview_host = tk.Frame(self.explorer_page, bg=BG_PANEL, highlightbackground=BORDER_DIM, highlightthickness=1, width=350)
  self.list_preview_host.grid(row=0, column=0, sticky='nsew', padx=(0, 6))
  self.list_preview_host.grid_propagate(False)
  self._build_preview_pane(self.list_preview_host)

  # === Center Grid ===
  self.center = tk.Frame(self.explorer_page, bg=BG_VOID)
  self.center.grid(row=0, column=1, sticky='nsew')
  self.center.grid_rowconfigure(5, weight=1)
  self.center.grid_columnconfigure(0, weight=1)

  self.project_tabs_bar = tk.Frame(self.center, bg=BG_VOID)
  self.project_nb = ttk.Notebook(self.project_tabs_bar)
  self.project_nb.bind('<<NotebookTabChanged>>', self.project_tab_changed)

  self.filter_bar = tk.Frame(self.center, bg=BG_PANEL, highlightbackground=BORDER_DIM, highlightthickness=1)
  self.filter_bar.grid(row=1, column=0, sticky='ew', pady=(0, 3))
  self.filter_bar._rasd_natural_order = True
  self.filter_bar.grid_columnconfigure(1, weight=1)

  self._scope_seg_frame = tk.Frame(self.filter_bar, bg=BG_VOID, highlightbackground=BORDER_DIM, highlightthickness=1)
  self._scope_seg_frame._rasd_natural_order = True
  self._scope_seg_frame.grid(row=0, column=2, sticky='e', padx=(6, 8), pady=4)
  self._scope_btn_folder = tk.Button(
   self._scope_seg_frame, text=RLM+'المجلد الحالي',
   command=lambda: self._set_scope_mode('folder'),
   bg=BG_SELECTED if self.mode == 'folder' else BG_VOID,
   fg=ACCENT_MATRIX if self.mode == 'folder' else FG_MUTED,
   activebackground=BG_SELECTED, activeforeground=ACCENT_MATRIX,
   relief='flat', borderwidth=0, font=(TERM_FONT, 8, 'bold' if self.mode == 'folder' else 'normal'),
   padx=10, pady=4, cursor='hand2',
  )
  self._scope_btn_folder.pack(side='right')
  tk.Frame(self._scope_seg_frame, bg=BORDER_DIM, width=1).pack(side='right', fill='y')
  self._scope_btn_project = tk.Button(
   self._scope_seg_frame, text=RLM+'المشروع بالكامل',
   command=lambda: self._set_scope_mode('project'),
   bg=BG_SELECTED if self.mode == 'project' else BG_VOID,
   fg=ACCENT_MATRIX if self.mode == 'project' else FG_MUTED,
   activebackground=BG_SELECTED, activeforeground=ACCENT_MATRIX,
   relief='flat', borderwidth=0, font=(TERM_FONT, 8, 'bold' if self.mode == 'project' else 'normal'),
   padx=10, pady=4, cursor='hand2',
  )
  self._scope_btn_project.pack(side='right')

  self.project_filter_canvas = tk.Canvas(self.filter_bar, bg=BG_PANEL, height=34, highlightthickness=0)
  self.project_filter_canvas.grid(row=0, column=1, sticky='ew', padx=(4, 4), pady=2)
  self.project_filter_canvas._no_global_scroll = True
  self.type_filter_controls = tk.Frame(self.project_filter_canvas, bg=BG_PANEL)
  self.type_filter_controls._rasd_natural_order = True
  self.project_filter_window = self.project_filter_canvas.create_window((0, 0), window=self.type_filter_controls, anchor='nw')

  def _on_filter_configure(event=None):
   if not self.project_filter_canvas.winfo_exists(): return
   bbox = self.project_filter_canvas.bbox('all')
   if bbox:
    self.project_filter_canvas.configure(scrollregion=(0, 0, max(bbox[2], self.project_filter_canvas.winfo_width()), 34))
  self.type_filter_controls.bind('<Configure>', _on_filter_configure)

  def _scroll_filter_bar(event):
   if not self.project_filter_canvas.winfo_exists(): return 'break'
   if self.type_filter_controls.winfo_reqwidth() > self.project_filter_canvas.winfo_width() + 4:
    self.project_filter_canvas.xview_scroll(int(-event.delta / 120), 'units')
   return 'break'

  self.project_filter_canvas.bind('<MouseWheel>', _scroll_filter_bar)
  self.project_filter_canvas.bind('<Shift-MouseWheel>', _scroll_filter_bar)
  self._scroll_filter_bar_fn = _scroll_filter_bar

  right_meta = tk.Frame(self.filter_bar, bg=BG_PANEL)
  right_meta._rasd_natural_order = True
  right_meta.grid(row=0, column=0, sticky='w', padx=(8, 4), pady=4)
  self._more_types_menu = tk.Menu(right_meta, tearoff=0, bg=BG_PANEL, fg=FG_PRIMARY, activebackground=BG_SELECTED, activeforeground=ACCENT_MATRIX, font=(TERM_FONT, 9), borderwidth=1, relief='solid')
  self._more_types_btn = tk.Button(
   right_meta, text=(RLM if is_rtl() else '') + tr('أخرى ▾'),
   command=self._popup_more_types_menu,
   bg=BG_VOID, fg=FG_MUTED, activebackground=BG_SELECTED, activeforeground=ACCENT_CYAN,
   relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'), padx=8, pady=3, cursor='hand2',
  )
  self._more_types_btn.pack(side='left', padx=(0, 8))
  self.filter_context = tk.Label(right_meta, text='', bg=BG_PANEL, fg=ACCENT_CYAN, font=(TERM_FONT, 9, 'bold'))
  self.filter_context.pack(side='left', padx=2)

  self.folder_filter_bar = tk.Frame(self.center, bg=BG_VOID)
  self.folder_menu_var = tk.StringVar(value='الكل')
  self.folder_menu_items = {}
  self.folder_type_menu = tk.Menu(self.folder_filter_bar, tearoff=0, bg=BG_PANEL, fg=FG_PRIMARY, activebackground=BG_SELECTED, activeforeground=ACCENT_MATRIX, font=(TERM_FONT, 9), borderwidth=1, relief='solid')
  self.folder_type_button = ttk.Menubutton(self.folder_filter_bar, textvariable=self.folder_menu_var, menu=self.folder_type_menu, style='Office.TMenubutton', direction='above')
  self.folder_type_filter_controls = None
  self.folder_filter_context = tk.Label(self.folder_filter_bar, text=RLM+'المجلد الحالي', bg=BG_VOID, fg=FG_MUTED, font=(TERM_FONT, 9, 'bold'))

  # Classic Navigation Bar (← → ↑ ↻ + Breadcrumb)
  bar = tk.Frame(self.center, bg=BG_PANEL, highlightbackground=BORDER_DIM, highlightthickness=1)
  bar.grid(row=3, column=0, sticky='ew', pady=(4, 4))
  self.explorer_toolbar = bar
  nav = tk.Frame(bar, bg=BG_PANEL)
  nav._rasd_no_side_mirror = True
  nav.pack(side='left', padx=(4, 4), pady=4)
  self.nav_buttons = []
  for symbol, command, padx in (('←', self.go_back, 1), ('→', self.go_forward, 1), ('↑', self.go_up, 1), ('↻', self.rescan, 1)):
   btn = ttk.Button(nav, text=symbol, command=command, width=2)
   btn._rasd_no_side_mirror = True
   btn.pack(side='left', padx=padx)
   self.nav_buttons.append(btn)
  self.breadcrumb = tk.StringVar()
  self.breadcrumb_label = tk.Label(bar, textvariable=self.breadcrumb, bg=BG_PANEL, fg=ACCENT_CYAN, font=(TERM_FONT, 10, 'bold'), anchor='e')
  self.breadcrumb_label._rasd_no_side_mirror = True
  self.breadcrumb_label.pack(side='left', fill='x', expand=True, padx=10)

  # Actions & Tag Filter Bar
  actions = tk.Frame(self.center, bg=BG_VOID)
  actions.grid(row=4, column=0, sticky='ew', pady=(0, 5))
  self.preview_toggle_button = ttk.Button(actions, text=RLM+'◧ إظهار المعاينة', command=self.toggle_preview_panel)
  self.rail_toggle_button = ttk.Button(actions, text=RLM+'☰ القائمة', command=self.toggle_workspace_rail)

  self.tag_filter_frame = tk.Frame(actions, bg=BG_VOID)
  self.tag_filter_frame._rasd_natural_order = True
  self.tag_filter_frame.pack(side='left', fill='x', expand=True, padx=2)
  tk.Label(self.tag_filter_frame, text=RLM+'الوسوم:', bg=BG_VOID, fg=FG_MUTED, font=(TERM_FONT, 9, 'bold')).pack(side='left', padx=(4, 4))
  self.tag_filter_var = tk.StringVar(value=getattr(self, '_restore_tag_filter', 'الكل'))
  self.tag_filter_box = ttk.Combobox(self.tag_filter_frame, textvariable=self.tag_filter_var, values=('الكل',), state='readonly', width=14, justify='right', style='Office.TCombobox')
  self.tag_filter_box.bind('<<ComboboxSelected>>', self.tag_filter_changed)

  self._tag_pills_canvas = tk.Canvas(self.tag_filter_frame, bg=BG_VOID, height=28, highlightthickness=0, borderwidth=0)
  self._tag_pills_canvas._no_global_scroll = True
  self._tag_pills_canvas.pack(side='left', fill='x', expand=True, padx=(0, 4))
  self._tag_pills_inner = tk.Frame(self._tag_pills_canvas, bg=BG_VOID)
  self._tag_pills_inner._rasd_natural_order = True
  self._tag_pills_canvas.create_window((0, 0), window=self._tag_pills_inner, anchor='nw')
  self._tag_pills_inner.bind('<Configure>', lambda _e: self._tag_pills_canvas.configure(scrollregion=(0, 0, max(self._tag_pills_inner.winfo_reqwidth(), self._tag_pills_canvas.winfo_width()), 28)) if self._tag_pills_canvas.winfo_exists() else None)
  self._tag_pills_canvas.bind('<MouseWheel>', lambda e: (self._tag_pills_canvas.xview_scroll(-1 if e.delta > 0 else 1, 'units'), 'break')[1])

  self.tag_manager_button = tk.Button(
   self.tag_filter_frame, text=RLM+'⚙ إدارة', command=self.manage_file_tags,
   bg=BG_PANEL, fg=ACCENT_CYAN, activebackground=BG_SELECTED, activeforeground=ACCENT_MATRIX,
   relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'), padx=8, pady=2, cursor='hand2',
  )
  self.tag_manager_button.pack(side='left', padx=(2, 2))
  self._reset_filters_btn = tk.Button(
   self.tag_filter_frame, text=RLM+'× مسح الفلاتر', command=self.reset_explorer_filters,
   bg=BG_PANEL, fg=ACCENT_DANGER, activebackground=BG_HOVER, activeforeground=ACCENT_DANGER,
   relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'), padx=8, pady=2, cursor='hand2',
  )

  self.add_to_specialty_btn = tk.Button(
   actions, text=RLM+'📁 + إضافة مجلد لهذا التخصص',
   command=lambda: self.edit_folder_specialties(preselect_tag=getattr(self, 'specialty_filter', None)),
   bg=BG_HEADER, fg=ACCENT_MATRIX, activebackground=ACCENT_MATRIX, activeforeground=BG_VOID,
   relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'), padx=10, pady=5, cursor='hand2',
  )

  self.changes_filter_frame = tk.Frame(actions, bg=BG_VOID)
  self.changes_filter_frame._rasd_natural_order = True
  self.activity_date_mode = getattr(self, 'activity_date_mode', 'all')
  self.activity_custom_date = getattr(self, 'activity_custom_date', tk.StringVar(value=''))
  tk.Label(self.changes_filter_frame, text=RLM+'تاريخ النشاط:', bg=BG_VOID, fg=FG_MUTED, font=(TERM_FONT, 9, 'bold')).pack(side='left', padx=(5, 4))
  self.activity_filter_btns = {}
  for lbl, m in [('الكل', 'all'), ('اليوم', 'today'), ('أمس', 'yesterday')]:
   b = tk.Button(self.changes_filter_frame, text=RLM+lbl, command=lambda mode=m: self.set_activity_date_filter(mode), bg=BG_SELECTED if self.activity_date_mode == m else BG_PANEL, fg=ACCENT_MATRIX if self.activity_date_mode == m else FG_MUTED, relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'), padx=8, pady=4, cursor='hand2')
   b.pack(side='left', padx=2)
   self.activity_filter_btns[m] = b
  self.activity_cal_btn = tk.Button(self.changes_filter_frame, text=RLM+'🗓 اختر يوم...', command=self.pick_activity_date, bg=BG_PANEL, fg=FG_PRIMARY, relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'), padx=8, pady=4, cursor='hand2')
  self.activity_cal_btn.pack(side='left', padx=2)
  self.activity_Filter_btns_cal = self.activity_cal_btn
  self.activity_days_var = tk.StringVar(value='كل الأيام المسجلة')
  self.activity_days_box = ttk.Combobox(self.changes_filter_frame, textvariable=self.activity_days_var, values=('كل الأيام المسجلة',), state='readonly', width=15, justify='center', style='Office.TCombobox')
  self.activity_days_box.pack(side='left', padx=4)
  self.activity_days_box.bind('<<ComboboxSelected>>', self.on_activity_day_combo)
  tk.Button(self.changes_filter_frame, text=RLM+'🗑 مسح السجل المعروض', command=self.clear_displayed_activity_log, bg=BG_PANEL, fg=ACCENT_DANGER, activebackground=BG_HOVER, relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'), padx=8, pady=4, cursor='hand2').pack(side='left', padx=4)

  self.collection_button = ttk.Button(actions, text=RLM+'عرض الملفات', command=self.show_files_collection)

  # Classic Center File List
  self.file_list_frame = tk.Frame(self.center, bg=BG_PANEL, highlightbackground=BORDER_DIM, highlightthickness=1)
  self.file_list_frame.grid(row=5, column=0, sticky='nsew')
  self.file_list_frame.grid_rowconfigure(0, weight=1)
  self.file_list_frame.grid_columnconfigure(0, weight=1)
  self.file_tree = self.make_list(self.file_list_frame)
  self.file_tree.grid(row=0, column=0, sticky='nsew')
  self.file_tree_ybar = ttk.Scrollbar(self.file_list_frame, orient='vertical', command=self.file_tree.yview)
  self.file_tree_ybar.grid(row=0, column=1, sticky='ns')
  self.file_tree_xbar = ttk.Scrollbar(self.file_list_frame, orient='horizontal', command=self.file_tree.xview)
  self.file_tree_xbar.grid(row=1, column=0, sticky='ew')
  self.file_tree.configure(yscrollcommand=self.file_tree_ybar.set, xscrollcommand=self.file_tree_xbar.set)

  self.selection_bar, self.selection_label = self.make_selection_bar(self.center)
  self.selection_bar.grid(row=6, column=0, sticky='ew', pady=(4, 0))
  self.selection_bar.grid_remove()
  self.status = tk.StringVar(value=RLM+'جاهز')
  tk.Label(self.center, textvariable=self.status, anchor='e', bg=BG_HEADER, fg=ACCENT_MATRIX, font=(TERM_FONT, 9, 'bold'), padx=8, pady=2).grid(row=7, column=0, sticky='ew', pady=(4, 0))
  self.scan_progress = ttk.Progressbar(self.center, mode='indeterminate', length=180)
  self.scan_progress.grid(row=8, column=0, sticky='ew', pady=(2, 0))
  self.scan_progress.grid_remove()
  self.scan_summary = tk.StringVar(value='')
  tk.Label(self.center, textvariable=self.scan_summary, anchor='e', bg=BG_VOID, fg=FG_MUTED, font=(TERM_FONT, 8)).grid(row=9, column=0, sticky='ew', pady=(1, 0))

  # === Right Docked Navigation Rail (// WORKSPACE) ===
  rail = tk.Frame(self.explorer_page, bg=BG_VOID, highlightbackground=BORDER_DIM, highlightthickness=1, width=188)
  rail.grid(row=0, column=2, sticky='nsew', padx=(6, 0))
  rail.grid_propagate(False)
  self.workspace_rail = rail
  rail_hdr = tk.Frame(rail, bg=BG_VOID)
  rail_hdr.pack(fill='x', padx=8, pady=(10, 2))
  self.rail_close_btn = ttk.Button(rail_hdr, text='×', width=3, command=self.toggle_workspace_rail)
  self.rail_close_btn.pack(side='left', padx=(0, 2))
  tk.Label(rail_hdr, text='// WORKSPACE', bg=BG_VOID, fg=FG_MUTED, font=(MONO_FONT, 8, 'bold')).pack(side='right', padx=4)
  tk.Label(rail, text=RLM+self.project, bg=BG_VOID, fg=ACCENT_CYAN, font=(TERM_FONT, 11, 'bold'), anchor='e', wraplength=170).pack(anchor='e', fill='x', padx=12, pady=(0, 12))
  self.rail_nav_buttons = {}

  def rail_button(label, command, active=False, key=None):
   key = key or label
   b = tk.Button(rail, text=RLM+label, command=command, anchor='e', bg=BG_SELECTED if active else BG_VOID, fg=ACCENT_MATRIX if active else FG_PRIMARY, activebackground=BG_HOVER, activeforeground=ACCENT_MATRIX, relief='flat', font=(TERM_FONT, 9, 'bold' if active else 'normal'), padx=12, pady=7, cursor='hand2', borderwidth=0)
   b.pack(fill='x', padx=6, pady=1)
   self.rail_nav_buttons[key] = b
   return b

  tk.Label(rail, text=RLM+'التصفح', bg=BG_VOID, fg=FG_MUTED, font=(TERM_FONT, 8, 'bold')).pack(anchor='e', padx=12, pady=(2, 3))
  rail_button('ملفات المجلدات', self.show_folder_mode, active=self.mode == 'folder', key='folder')
  rail_button('ملفات المشروع', lambda: self.select_project_scope(), active=self.mode == 'project', key='project')
  tk.Label(rail, text=RLM+'الوصول السريع', bg=BG_VOID, fg=FG_MUTED, font=(TERM_FONT, 8, 'bold')).pack(anchor='e', padx=12, pady=(12, 3))
  rail_button('★  المفضلة', lambda: self.show_collection('favorites'), key='favorites')
  rail_button('◷  آخر ما فتحته', lambda: self.show_collection('opened'), key='opened')
  rail_button('＋  أضيف حديثًا', lambda: self.show_collection('added'), key='added')
  rail_button('↻  سجل التغييرات', lambda: self.show_collection('changes'), key='changes')
  b_cal = rail_button('▦  تقويم Google', lambda: self.show_google_hub('calendar'), key='calendar')
  b_cal.bind('<Button-2>', lambda _e: (self.open_google_in_new_tab('calendar'), 'break')[1] if hasattr(self, 'open_google_in_new_tab') else None)
  b_cal.bind('<Control-Button-1>', lambda _e: (self.open_google_in_new_tab('calendar'), 'break')[1] if hasattr(self, 'open_google_in_new_tab') else None)
  b_keep = rail_button('📝  ملاحظات Keep', lambda: self.show_google_hub('keep'), key='keep')
  b_keep.bind('<Button-2>', lambda _e: (self.open_google_in_new_tab('keep'), 'break')[1] if hasattr(self, 'open_google_in_new_tab') else None)
  b_keep.bind('<Control-Button-1>', lambda _e: (self.open_google_in_new_tab('keep'), 'break')[1] if hasattr(self, 'open_google_in_new_tab') else None)
  rail_button('🕸  شجرة الملفات المرتبطة', lambda: self.show_relations_view(self.project), key='relations')
  rail_button('🌐  شجرة الملفات كلها', lambda: self.show_relations_view(self.project, show_all=True), key='all_relations')
  rail_button('🗑  سلة المهملات', lambda: self.show_collection('recycle_bin'), key='recycle_bin')

  spec_head = tk.Frame(rail, bg=BG_VOID)
  spec_head.pack(fill='x', padx=10, pady=(12, 3))
  tk.Label(spec_head, text=RLM+'التخصصات', bg=BG_VOID, fg=FG_MUTED, font=(TERM_FONT, 8, 'bold')).pack(side='right')
  tk.Button(spec_head, text='＋', command=lambda: self.edit_folder_specialties(), bg=BG_HEADER, fg=ACCENT_MATRIX, activebackground=ACCENT_MATRIX, activeforeground=BG_VOID, relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'), padx=6, pady=0, cursor='hand2').pack(side='left')

  self.rail_tags = tk.Frame(rail, bg=BG_VOID)
  self.rail_tags.pack(fill='x')
  self.refresh_tag_filters()
  tk.Frame(rail, bg=BORDER_DIM, height=1).pack(fill='x', padx=10, pady=10)
  rail_button('فتح مجلد المشروع', lambda: os.startfile(str(self.root)), key='open_root')
  self.export_project_btn = rail_button('نسخة من المشروع', self._export_current_project, key='export_project')

  self._bind_explorer_shortcuts()
  if str(get_app_setting('workspace_rail_collapsed', '0')) == '1':
   self.toggle_workspace_rail(save=False)
  self.rebuild_project_tabs()
  self.rebuild_folder_tabs()
  self.refresh_directory()
  self.update_nav_buttons()
  self.after(100, lambda: self.file_tree.focus_set() if hasattr(self, 'file_tree') and self.file_tree.winfo_exists() else None)

 def _update_top_action_bars(self):
  if not hasattr(self, 'tag_filter_frame') or not hasattr(self, 'changes_filter_frame'): return
  if hasattr(self, 'add_to_specialty_btn'):
   self.add_to_specialty_btn.pack_forget()
  if getattr(self, 'view_mode', 'files') == 'changes':
   self.tag_filter_frame.pack_forget()
   self.changes_filter_frame.pack(side='left', padx=2)
   self.refresh_activity_days_combo()
   self._sync_activity_filter_buttons()
  else:
   self.changes_filter_frame.pack_forget()
   self.tag_filter_frame.pack(side='left', padx=2)
   if getattr(self, 'view_mode', 'files') == 'specialty' and hasattr(self, 'add_to_specialty_btn'):
    self.add_to_specialty_btn.pack(side='left', padx=4)

 def _is_typing_in_input(self, event=None):
  w = event.widget if event and getattr(event, 'widget', None) else self.focus_get()
  if not w: return False
  try: return w.winfo_class() in ('Entry', 'TEntry', 'Text', 'Combobox', 'TCombobox', 'Spinbox', 'TSpinbox')
  except Exception: return False

 def _in_explorer_context(self):
  if hasattr(self, 'search_page') and self.search_page.winfo_exists() and self.search_page.winfo_ismapped():
   return True
  return hasattr(self, 'explorer_page') and self.explorer_page.winfo_exists() and self.explorer_page.winfo_ismapped()

 def _on_global_ctrl_key(self, event):
  if not self._in_explorer_context() or self._is_typing_in_input(event):
   return
  kc = getattr(event, 'keycode', 0)
  ks = getattr(event, 'keysym', '').lower()
  tree = self.current_selection_tree()
  in_miller = self._is_miller_active() and not (hasattr(self, 'search_page') and self.search_page.winfo_exists() and self.search_page.winfo_ismapped())
  miller_sel = self.miller_view.get_selected_path() if in_miller else None

  if kc == 65 or ks == 'a':
   if not in_miller:
    self.select_all_visible(tree)
   return 'break'
  elif kc == 67 or ks == 'c':
   if in_miller and miller_sel:
    self.copy_files_to_clipboard(is_cut=False, explicit_paths=[miller_sel])
   else:
    self.copy_files_to_clipboard(tree, is_cut=False)
   return 'break'
  elif kc == 88 or ks == 'x':
   if in_miller and miller_sel:
    self.copy_files_to_clipboard(is_cut=True, explicit_paths=[miller_sel])
   else:
    self.copy_files_to_clipboard(tree, is_cut=True)
   return 'break'
  elif kc == 86 or ks == 'v':
   self.paste_files()
   return 'break'
  elif kc == 70 or ks == 'f':
   self.show_search_page()
   return 'break'
  elif kc == 79 or ks == 'o':
   if in_miller and miller_sel:
    if Path(miller_sel).is_dir():
     self.miller_view.navigate_to(miller_sel)
    else:
     self.open_file(Path(miller_sel))
   elif tree:
    self.activate(tree)
   return 'break'
  elif kc == 80 or ks == 'p':
   if in_miller and miller_sel and Path(miller_sel).is_file():
    self.open_quick_print(paths=[Path(miller_sel)])
   else:
    self.open_quick_print(tree=tree)
   return 'break'

 def _handle_backspace_shortcut(self):
  if self._is_miller_active() and not (hasattr(self, 'search_page') and self.search_page.winfo_exists() and self.search_page.winfo_ismapped()):
   if self.miller_view.get_focused_column_index() > 0:
    self.miller_view.handle_key_action('left')
    return
  self.go_back()

 def _handle_rename_shortcut(self):
  if self._is_miller_active() and not (hasattr(self, 'search_page') and self.search_page.winfo_exists() and self.search_page.winfo_ismapped()):
   sel = self.miller_view.get_selected_path()
   col_idx = self.miller_view.get_focused_column_index()
   if sel is not None:
    self.rename_selected_path(explicit_path=sel, miller_col_idx=col_idx)
   return
  self.rename_selected_path(self.current_selection_tree())

 def _bind_explorer_shortcuts(self):
  self.bind_all('<Control-KeyPress>', self._on_global_ctrl_key)
  self.bind_all('<Delete>', lambda e: (self._handle_delete_shortcut(self.current_selection_tree()), 'break') if self._in_explorer_context() and not self._is_typing_in_input(e) else None)
  self.bind_all('<BackSpace>', lambda e: (self._handle_backspace_shortcut(), 'break') if self._in_explorer_context() and not self._is_typing_in_input(e) else None)
  self.bind_all('<Alt-Left>', lambda e: (self.go_back(), 'break') if self._in_explorer_context() else None)
  self.bind_all('<Alt-Right>', lambda e: (self.go_forward(), 'break') if self._in_explorer_context() else None)
  self.bind_all('<Alt-Up>', lambda e: (self.go_up(), 'break') if self._in_explorer_context() else None)
  self.bind_all('<F5>', lambda e: (self.rescan(), 'break') if self._in_explorer_context() else None)
  self.bind_all('<F2>', lambda e: (self._handle_rename_shortcut(), 'break') if self._in_explorer_context() and not self._is_typing_in_input(e) else None)
  self.bind_all('<Escape>', lambda e: (self._handle_escape_shortcut(), 'break') if self._in_explorer_context() else None)

 def _handle_delete_shortcut(self, tree=None):
  in_search = hasattr(self, 'search_page') and self.search_page.winfo_exists() and self.search_page.winfo_ismapped()
  if not in_search and self._is_miller_active():
   sel = self.miller_view.get_selected_path()
   col_idx = self.miller_view.get_focused_column_index()
   if sel is not None:
    self.delete_selected_paths(explicit_paths=[sel], miller_col_idx=col_idx)
   return
  tree = tree or self.current_selection_tree()
  if not tree or not tree.winfo_exists(): return
  if getattr(self, 'view_mode', '') == 'recycle_bin':
   sel = self.selected_paths(tree)
   if sel: self.empty_recycle_bin(sel)
  elif getattr(self, 'view_mode', '') == 'changes':
   self.delete_selected_activity_logs(tree)
  else:
   self.delete_selected_paths(tree)

 def _handle_escape_shortcut(self):
  if hasattr(self, 'search_page') and self.search_page.winfo_exists() and self.search_page.winfo_ismapped():
   self.hide_search_page()
   return
  if self._is_miller_active():
   self.miller_view.handle_key_action('escape')
   return
  tree = self.current_selection_tree()
  if tree and tree.winfo_exists() and tree.selection():
   tree.selection_remove(tree.selection())
   self.sync_selection_marks(tree)
   self.update_selection_status(tree)
   self.schedule_preview_selected(tree)
  elif getattr(self, 'view_mode', 'files') != 'files':
   self.show_files_collection()

 def _export_current_project(self):
  if not getattr(self, 'project', None): return
  if hasattr(self, '_sync_export_flow'):
   self._sync_export_flow(initial_project=self.project)

 def toggle_preview_panel(self):
  searching = hasattr(self, 'search_page') and self.search_page.winfo_exists() and self.search_page.winfo_ismapped()
  if searching:
   area = self.search_preview_area
   page = self.search_page
   button = self.search_preview_toggle
   visible = area.winfo_manager() != ''
   if visible:
    area.grid_remove()
    page.grid_columnconfigure(0, minsize=0, weight=0)
    button.configure(text=RLM+'◧ إظهار المعاينة')
   else:
    area.grid()
    page.grid_columnconfigure(0, minsize=350, weight=0)
    button.configure(text=RLM+'◧ إخفاء المعاينة')
   return

  if self._is_classic_explorer():
   host = getattr(self, 'list_preview_host', None)
   page = getattr(self, 'explorer_page', None)
   button = getattr(self, 'preview_toggle_button', None)
   if host is None or page is None or not host.winfo_exists():
    return
   visible = host.winfo_manager() != ''
   if visible:
    if hasattr(self, 'pause_preview_media'):
     self.pause_preview_media()
    host.grid_remove()
    page.grid_columnconfigure(0, minsize=0, weight=0)
    if button and button.winfo_exists():
     button.configure(text=RLM+'◧ إظهار المعاينة')
     button.pack(side='right', padx=(3, 0))
   else:
    rail = getattr(self, 'workspace_rail', None)
    rail_hidden = bool(rail and rail.winfo_exists() and rail.winfo_manager() == '')
    pw = 430 if rail_hidden else 350
    try:
     host.configure(width=pw)
    except tk.TclError:
     pass
    host.grid(row=0, column=0, sticky='nsew', padx=(0, 6))
    page.grid_columnconfigure(0, minsize=pw, weight=0)
    if button and button.winfo_exists():
     button.configure(text=RLM+'◧ إخفاء المعاينة')
     button.pack_forget()
    self.after_idle(lambda: self.paint_preview() if getattr(self, 'preview_base', None) else None)
   return

  if self._is_miller_active():
   self.miller_view.toggle_preview()
   self._sync_view_mode_pills()
   return

  host = getattr(self, 'list_preview_host', None)
  cont = getattr(self, 'list_view_container', None)
  if host is None or cont is None or not host.winfo_exists():
   return
  visible = host.winfo_manager() != ''
  if visible:
   if hasattr(self, 'pause_preview_media'):
    self.pause_preview_media()
   host.grid_remove()
   cont.grid_columnconfigure(1, minsize=0, weight=0)
  else:
   host.grid(row=0, column=1, sticky='nsew', padx=(6, 0))
   cont.grid_columnconfigure(1, minsize=360, weight=0)
   self.after_idle(lambda: self.paint_preview() if getattr(self, 'preview_base', None) else None)

 def toggle_workspace_rail(self, save=True):
  """Toggles docked WORKSPACE rail in Classic mode, or opens Win+Space Quick Workspace in Modern mode."""
  if self._is_classic_explorer():
   rail = getattr(self, 'workspace_rail', None)
   page = getattr(self, 'explorer_page', None)
   if rail is None or page is None or not rail.winfo_exists():
    return
   btn = getattr(self, 'rail_toggle_button', None)
   host = getattr(self, 'list_preview_host', None)
   visible = rail.winfo_manager() != ''
   preview_visible = bool(host and host.winfo_exists() and host.winfo_manager() != '')
   if visible:
    rail.grid_remove()
    page.grid_columnconfigure(2, minsize=0, weight=0)
    if preview_visible:
     try:
      host.configure(width=430)
     except tk.TclError:
      pass
     page.grid_columnconfigure(0, minsize=430, weight=0)
    if btn is not None and btn.winfo_exists():
     btn.pack(side='right', padx=(3, 0))
    if save:
     try:
      set_app_setting('workspace_rail_collapsed', '1')
     except Exception:
      pass
   else:
    rail.grid(row=0, column=2, sticky='nsew', padx=(6, 0))
    page.grid_columnconfigure(2, minsize=188, weight=0)
    if preview_visible:
     try:
      host.configure(width=350)
     except tk.TclError:
      pass
     page.grid_columnconfigure(0, minsize=350, weight=0)
    if btn is not None and btn.winfo_exists():
     btn.pack_forget()
    if save:
     try:
      set_app_setting('workspace_rail_collapsed', '0')
     except Exception:
      pass
   self.after_idle(lambda: self.paint_preview() if getattr(self, 'preview_base', None) else None)
   return
  if hasattr(self, 'open_quick_palette'):
   self.open_quick_palette()

 def make_selection_bar(self,parent):
  bar=tk.Frame(parent,bg=BG_HEADER,highlightbackground=ACCENT_MATRIX,highlightthickness=1)
  label=tk.Label(bar,text='',bg=BG_HEADER,fg=ACCENT_MATRIX,font=(TERM_FONT,9,'bold'));label.pack(side='right',padx=12,pady=8)
  
  btn_print = tk.Button(bar,text=RLM+'🖨 طباعة سريعة',command=lambda:self.open_quick_print(paths=self.selected_paths()) if self._is_miller_active() else self.open_quick_print(tree=self.current_selection_tree()),bg=BG_SELECTED,fg=ACCENT_MATRIX,activebackground=ACCENT_MATRIX,activeforeground=BG_VOID,relief='solid',borderwidth=1,font=(TERM_FONT,8,'bold'),padx=10,pady=4,cursor='hand2')
  btn_folder_spec = tk.Button(bar,text=RLM+'📁 تخصيص المجلد',command=lambda:self.edit_folder_specialties(self.current_selection_tree()),bg=BG_PANEL,fg=ACCENT_CYAN,activebackground=BG_SELECTED,relief='solid',borderwidth=1,font=(TERM_FONT,8,'bold'),padx=8,pady=4,cursor='hand2')
  btn_remove_spec = tk.Button(bar,text=RLM+'× إزالة من التخصص',command=lambda:self.remove_selected_from_current_specialty(self.current_selection_tree()),bg=BG_PANEL,fg=ACCENT_DANGER,activebackground=BG_HOVER,relief='solid',borderwidth=1,font=(TERM_FONT,8,'bold'),padx=8,pady=4,cursor='hand2')
  btn_file_tag = tk.Button(bar,text=RLM+'🏷 الوسوم',command=self.edit_tags,bg=BG_PANEL,fg=ACCENT_MATRIX,activebackground=BG_SELECTED,relief='solid',borderwidth=1,font=(TERM_FONT,8,'bold'),padx=8,pady=4,cursor='hand2')
  btn_fav = tk.Button(bar,text=RLM+'★ المفضلة',command=self.toggle_favorite,bg=BG_PANEL,fg=ACCENT_AMBER,activebackground=BG_SELECTED,relief='solid',borderwidth=1,font=(TERM_FONT,8,'bold'),padx=8,pady=4,cursor='hand2')
  btn_copy = tk.Button(bar,text=RLM+'⧉ نسخ المسارات',command=lambda:self.copy_selected_paths(),bg=BG_PANEL,fg=FG_PRIMARY,activebackground=BG_SELECTED,relief='solid',borderwidth=1,font=(TERM_FONT,8,'bold'),padx=8,pady=4,cursor='hand2')
  btn_clear_tags = tk.Button(bar,text=RLM+'× مسح الهاشتاجات',command=lambda:self.clear_selected_tags(self.current_selection_tree()),bg=BG_PANEL,fg=ACCENT_DANGER,activebackground=BG_HOVER,relief='solid',borderwidth=1,font=(TERM_FONT,8,'bold'),padx=8,pady=4,cursor='hand2')
  
  bar._btn_print = btn_print
  bar._btn_folder_spec = btn_folder_spec
  bar._btn_remove_spec = btn_remove_spec
  bar._btn_file_tag = btn_file_tag
  bar._btn_fav = btn_fav
  bar._btn_copy = btn_copy
  bar._btn_clear_tags = btn_clear_tags
  return bar,label

 def current_selection_tree(self):
  if hasattr(self,'search_page') and self.search_page.winfo_exists() and self.search_page.winfo_ismapped() and getattr(self,'search_nb',None) and self.search_nb.tabs():return self.search_views.get(self.search_nb.tab(self.search_nb.select(),'text'),getattr(self,'file_tree',None))
  return getattr(self,'file_tree',None)

 def select_project_scope(self):
  if not self.current:return
  self.mode='project';self.view_mode='files';self.collection_button.pack_forget();self._update_top_action_bars();self._sync_explorer_view_mode();self.rebuild_folder_tabs(preferred=self.project_group);self.save_view_state();self.populate();self.update_rail_selection()

 def type_color(self,label):
  defaults={
   'PDF':(ACCENT_DANGER,'#290D14'),
   'Excel':(ACCENT_MATRIX,'#0B2418'),
   'لوحات CAD':(ACCENT_CYAN,'#0A2229'),
   'Word':('#38BDF8','#0C2030'),
   'الصور':('#C084FC','#221233'),
   'الكل':(ACCENT_MATRIX,BG_SELECTED),
   'كل النتائج':(ACCENT_MATRIX,BG_SELECTED),
   'مجلد':(ACCENT_AMBER,'#292008'),
   'بدون امتداد':(FG_MUTED,BG_HEADER)
  }
  if label in defaults:return defaults[label]
  return (ACCENT_CYAN, BG_HEADER)

 def type_icon_path(self,label):
  return {'لوحات CAD':'sample.dwg','PDF':'sample.pdf','Excel':'sample.xlsx','Word':'sample.docx','الصور':'sample.png','الكل':'','كل النتائج':'','بدون امتداد':''}.get(label,'sample.'+str(label).strip().lstrip('.').lower())

 def file_type_color(self,path):
  return self.type_color(classify(Path(path).suffix.lower()))

 def make_filter_pill(self,controls,label,count,selected,command):
  accent,soft=self.type_color(label)
  font=tkfont.Font(family=TERM_FONT,size=9,weight='bold' if selected else 'normal')
  caption=(RLM if is_rtl() else '')+tr(str(label))
  count_text=f'{count:,}'
  count_w=max(28,tkfont.Font(family=MONO_FONT,size=8,weight='bold').measure(count_text)+12)
  width=max(92,font.measure(caption)+count_w+26)
  pill=tk.Canvas(controls,width=width,height=32,bg=BG_VOID,highlightthickness=0,cursor='hand2')
  pill._no_global_scroll = True
  
  fill_bg = BG_SELECTED if selected else BG_PANEL
  outline_col = ACCENT_MATRIX if selected else BORDER_DIM
  pill.create_rectangle(1, 2, width-2, 30, fill=fill_bg, outline=outline_col, width=1, tags=('pill',))
  pill.create_rectangle(width-count_w-2, 3, width-3, 29, fill=accent if selected else BG_HEADER, outline='', tags=('pill',))
  pill.create_text(width-count_w/2-2, 16, text=count_text, fill=BG_VOID if selected else accent, font=(MONO_FONT,8,'bold'), tags=('pill',))
  pill.create_text(10, 16, text=caption, anchor='w', fill=ACCENT_MATRIX if selected else FG_PRIMARY, font=font, tags=('pill',))
  
  pill.tag_bind('pill','<Button-1>',lambda e:command())
  pill.bind('<MouseWheel>', lambda e: self._scroll_filter_bar_fn(e) if hasattr(self, '_scroll_filter_bar_fn') else 'break')
  pill.bind('<Shift-MouseWheel>', lambda e: self._scroll_filter_bar_fn(e) if hasattr(self, '_scroll_filter_bar_fn') else 'break')
  pill.pack(side='left',padx=3,pady=2)

 def set_discipline(self,value):
  if hasattr(self,'discipline_var'):
   self.discipline_var.set(value);self.discipline_changed()

 def file_icon_image(self,path,is_dir=False):
  cache=getattr(self,'file_icon_images',None)
  if cache is None:self.file_icon_images={};cache=self.file_icon_images
  ext=Path(path).suffix.lower();group=classify(ext) if not is_dir else 'مجلد'
  key='term_folder' if is_dir else (f'term_{group}' if group in ('لوحات CAD','PDF','Excel','Word','الصور') else f'term_ext:{ext}')
  if key in cache:return cache[key]
  
  accent,soft=self.type_color('مجلد' if is_dir else (group if group in ('لوحات CAD','PDF','Excel','Word','الصور','بدون امتداد') else ext[1:].upper()))
  im=Image.new('RGBA',(34,22),(0,0,0,0));d=ImageDraw.Draw(im)
  label = 'DIR' if is_dir else {'PDF':'PDF','Excel':'XLS','Word':'DOC','لوحات CAD':'CAD','الصور':'IMG'}.get(group,(ext[1:].upper()[:3] if ext else 'FIL'))
  
  d.rectangle((1, 2, 32, 19), fill='#070A0E', outline=accent, width=1)
  font=self._font(8,True)
  bbox=d.textbbox((0,0),label,font=font)
  tw = bbox[2]-bbox[0]
  th = bbox[3]-bbox[1]
  d.text(((34-tw)/2, (20-th)/2 - 1), label, font=font, fill=accent)
  photo=ImageTk.PhotoImage(im);cache[key]=photo;return photo

 def file_row_tag(self,path,is_dir=False):
  if is_dir:return 'file_folder'
  ext=Path(path).suffix.lower();group=classify(ext);known={'PDF':'file_pdf','Excel':'file_excel','Word':'file_word','لوحات CAD':'file_cad','الصور':'file_image'}
  return known.get(group,'file_ext_'+hashlib.sha1(ext.encode('utf-8')).hexdigest()[:12])

 def make_list(self,parent):
  t=ttk.Treeview(parent,columns=('name','mark','type','size','mtime','opened','tags','path'),show='tree headings',selectmode='extended')
  t.heading('#0',text='');t.column('#0',width=46,minwidth=46,stretch=False,anchor='center');t.heading('mark',text='');t.column('mark',width=38,minwidth=38,stretch=False,anchor='center')
  
  col_specs = [
   ('name', RLM+'اسم الملف', 200, 130, True, 'w'),
   ('type', RLM+'النوع', 68, 56, False, 'center'),
   ('size', RLM+'الحجم', 76, 64, False, 'center'),
   ('mtime', RLM+'تاريخ الملف', 142, 132, False, 'center'),
   ('opened', RLM+'آخر فتح', 142, 132, False, 'center'),
   ('tags', RLM+'الهاشتاجات', 120, 85, False, 'e'),
   ('path', RLM+'المسار داخل المشروع', 210, 120, True, 'e')
  ]
  saved_widths = getattr(self, 'column_widths', {})
  for col, title, default_w, min_w, is_stretch, align in col_specs:
   t.heading(col, text=title, command=lambda c=col: self.sort_by(c))
   actual_w = max(min_w, int(saved_widths.get(col, default_w)))
   t.column(col, width=actual_w, minwidth=min_w, stretch=is_stretch, anchor=align)
  
  t.bind('<<TreeviewSelect>>',lambda e,tree=t:self.on_tree_selection(tree))
  t.bind('<ButtonPress-1>',lambda e,tree=t:self.on_tree_click(e,tree))
  t.bind('<B1-Motion>',lambda e,tree=t:self.on_tree_drag(e,tree))
  t.bind('<Shift-Up>',lambda e,tree=t:self.on_tree_shift_arrow(e,tree,-1))
  t.bind('<Shift-Down>',lambda e,tree=t:self.on_tree_shift_arrow(e,tree,1))
  
  t.bind('<Configure>',lambda e,tree=t:self.remember_column_widths(tree),add='+')
  t.bind('<Double-1>',lambda e,tree=t:self.activate(tree))
  t.bind('<Button-3>',lambda e,tree=t:self.context_menu(e,tree))
  t.bind('<Return>',lambda e,tree=t:(self.activate(tree),'break'))
  return t

 def schedule_preview_selected(self, tree):
  job = getattr(self, '_preview_debounce_job', None)
  if job:
   try: self.after_cancel(job)
   except tk.TclError: pass
  self._preview_debounce_job = self.after(55, lambda tr=tree: self.preview_selected(tr))

 def on_tree_selection(self,tree):
  self.sync_selection_marks(tree);self.update_selection_status(tree);self.schedule_preview_selected(tree)

 def sync_selection_marks(self,tree):
  selected=set(tree.selection())
  prev=getattr(tree,'_prev_selected_set',None)
  if prev is not None:
   changed = selected ^ prev
   for item in changed:
    if tree.exists(item):
     try: tree.set(item, 'mark', '[x]' if item in selected else '[ ]')
     except tk.TclError: pass
  else:
   for item in tree.get_children():
    try: tree.set(item, 'mark', '[x]' if item in selected else '[ ]')
    except tk.TclError: pass
  tree._prev_selected_set = set(selected)

 def on_tree_click(self, event, tree):
  tree.focus_set()
  region = tree.identify_region(event.x, event.y)
  if region == 'heading' or region == 'separator':
   return
  
  row = tree.identify_row(event.y)
  col = tree.identify_column(event.x)
  
  if not row:
   tree.selection_remove(tree.selection())
   self.on_tree_selection(tree)
   return 'break'

  ctrl = (event.state & 0x0004) != 0
  shift = (event.state & 0x0001) != 0

  if col == '#2' and not shift:
   if row in tree.selection():
    tree.selection_remove(row)
   else:
    tree.selection_add(row)
    tree.focus(row)
    tree._selection_anchor = row
   self.on_tree_selection(tree)
   return 'break'

  if shift:
   items = list(tree.get_children(''))
   anchor = getattr(tree, '_selection_anchor', None)
   if not anchor or anchor not in items:
    anchor = tree.focus() or (tree.selection()[0] if tree.selection() else row)
   if anchor in items and row in items:
    i1, i2 = items.index(anchor), items.index(row)
    start, end = min(i1, i2), max(i1, i2)
    span = items[start:end+1]
    if ctrl:
     tree.selection_add(span)
    else:
     tree.selection_set(span)
    tree.focus(row)
   else:
    tree.selection_set(row)
    tree.focus(row)
    tree._selection_anchor = row
   self.on_tree_selection(tree)
   return 'break'

  if ctrl:
   if row in tree.selection():
    tree.selection_remove(row)
   else:
    tree.selection_add(row)
   tree.focus(row)
   tree._selection_anchor = row
   self.on_tree_selection(tree)
   return 'break'

  tree.selection_set(row)
  tree.focus(row)
  tree._selection_anchor = row
  self.on_tree_selection(tree)
  return 'break'

 def on_tree_drag(self, event, tree):
  row = tree.identify_row(event.y)
  if not row: return
  items = list(tree.get_children(''))
  anchor = getattr(tree, '_selection_anchor', None)
  if not anchor or anchor not in items:
   anchor = row
   tree._selection_anchor = row
  if anchor in items and row in items:
   i1, i2 = items.index(anchor), items.index(row)
   span = items[min(i1, i2):max(i1, i2)+1]
   if set(tree.selection()) != set(span):
    tree.selection_set(span)
    tree.focus(row)
    tree.see(row)
    self.on_tree_selection(tree)
  return 'break'

 def on_tree_shift_arrow(self, event, tree, delta):
  items = list(tree.get_children(''))
  if not items: return 'break'
  cur = tree.focus() or (tree.selection()[-1] if tree.selection() else items[0])
  if cur not in items: return 'break'
  anchor = getattr(tree, '_selection_anchor', None)
  if not anchor or anchor not in items:
   anchor = cur
   tree._selection_anchor = anchor
  new_idx = max(0, min(len(items) - 1, items.index(cur) + delta))
  target = items[new_idx]
  i1, i2 = items.index(anchor), new_idx
  span = items[min(i1, i2):max(i1, i2)+1]
  tree.selection_set(span)
  tree.focus(target)
  tree.see(target)
  self.on_tree_selection(tree)
  return 'break'

 def rebuild_project_tabs(self):
  if not hasattr(self,'project_nb') or not self.current:return
  for tab in self.project_nb.tabs():self.project_nb.forget(tab)
  self.project_nb.add(tk.Frame(self.project_nb,bg=BG_VOID),text='تصفح المجلدات')
  self.project_nb.add(tk.Frame(self.project_nb,bg=BG_VOID),text='المشروع بالكامل')
  target='تصفح المجلدات' if self.mode=='folder' else 'المشروع بالكامل'
  self.project_nb.select(next(t for t in self.project_nb.tabs() if self.project_nb.tab(t,'text')==target))

 def _set_scope_mode(self, scope):
  if scope == 'folder':
   self.show_folder_mode()
  else:
   self.select_project_scope()

 def _sync_reset_filters_btn(self):
  btn = getattr(self, '_reset_filters_btn', None)
  if not btn or not btn.winfo_exists():
   return
  active_type = self.folder_group if self.mode == 'folder' else self.project_group
  active_tag = self.tag_filter_var.get() if hasattr(self, 'tag_filter_var') else 'الكل'
  if active_type != 'الكل' or active_tag != 'الكل':
   if not btn.winfo_manager():
    btn.pack(side='left', padx=(2, 2))
  else:
   btn.pack_forget()

 def reset_explorer_filters(self):
  self.folder_group = 'الكل'
  self.project_group = 'الكل'
  if hasattr(self, 'tag_filter_var'):
   self.tag_filter_var.set('الكل')
  self.rebuild_folder_tabs()
  self.save_view_state()
  self.populate()
  if self._is_miller_active():
   self._refresh_miller_columns()

 def rebuild_folder_tabs(self,preferred=None):
  if not hasattr(self,'type_filter_controls') or not self.current:return
  if preferred is not None:
   if self.mode=='folder':self.folder_group=preferred
   else:self.project_group=preferred
  for w in self.type_filter_controls.winfo_children():w.destroy()
  with connect() as c:rows=c.execute('select rel,ext from files where project=?',(self.project,)).fetchall()
  folder_rel='' if self.current.resolve()==self.root.resolve() else self.current.resolve().relative_to(self.root.resolve()).as_posix().rstrip('/')+'/';local_rows=[r for r in rows if r['rel'].startswith(folder_rel)]
  def type_counts(source):
   counts={}
   for row in source:
    kind=classify(row['ext'] or '');counts[kind]=counts.get(kind,0)+1
   return counts
  project_counts=type_counts(rows);folder_counts=type_counts(local_rows);order=lambda x:(x not in ('لوحات CAD','PDF','Excel','Word','الصور'),x.casefold())
  if self.project_group not in ['الكل',*project_counts]:self.project_group='الكل'
  if self.folder_group not in ['الكل',*folder_counts]:self.folder_group='الكل'

  # تحديث مبدّل النطاق المتصل
  if hasattr(self, '_scope_btn_folder') and self._scope_btn_folder.winfo_exists():
   is_f = (self.mode == 'folder')
   self._scope_btn_folder.configure(bg=BG_SELECTED if is_f else BG_VOID, fg=ACCENT_MATRIX if is_f else FG_MUTED, font=(TERM_FONT, 8, 'bold' if is_f else 'normal'))
   self._scope_btn_project.configure(bg=BG_SELECTED if not is_f else BG_VOID, fg=ACCENT_MATRIX if not is_f else FG_MUTED, font=(TERM_FONT, 8, 'bold' if not is_f else 'normal'))

  active_scope = self.mode if self.mode in ('folder', 'project') else 'project'
  active_counts = folder_counts if active_scope == 'folder' else project_counts
  active_selected = self.folder_group if active_scope == 'folder' else self.project_group
  total_active = sum(active_counts.values())

  prefix = RLM if is_rtl() else ''
  if active_scope == 'folder':
   self.filter_context.configure(text=prefix + f'داخل «{self.current.name or self.project}»: {len(local_rows):,} ملف')
  else:
   self.filter_context.configure(text=prefix + f'المشروع: {len(rows):,} ملف')
  self.folder_filter_context.configure(text=prefix + f'داخل «{self.current.name or self.project}» · {len(local_rows):,} ملف')

  primary_types = ('لوحات CAD', 'PDF', 'Excel', 'Word', 'الصور')
  shown_labels = ['الكل'] + [t for t in primary_types if active_counts.get(t, 0) > 0]
  other_labels = sorted([k for k in active_counts if k not in primary_types], key=order)

  self.project_type_labels = set(project_counts)
  for label in shown_labels:
   count = total_active if label == 'الكل' else active_counts.get(label, 0)
   self.make_filter_pill(self.type_filter_controls, label, count, label == active_selected, lambda value=label, sc=active_scope: self.type_filter_changed(sc, value))

  # قائمة الأنواع الثانوية (أخرى ▾)
  if hasattr(self, '_more_types_menu') and hasattr(self, '_more_types_btn'):
   self._more_types_menu.delete(0, 'end')
   if other_labels:
    for label in other_labels:
     cnt = active_counts.get(label, 0)
     disp = (RLM if is_rtl() else '') + f'{tr(label)} · {cnt:,}'
     self._more_types_menu.add_command(label=disp, command=lambda value=label, sc=active_scope: self.type_filter_changed(sc, value))
    if active_selected in other_labels:
     self._more_types_btn.configure(
      text=(RLM if is_rtl() else '') + f'{tr(active_selected)} · {active_counts[active_selected]:,} ▾',
      bg=BG_SELECTED, fg=ACCENT_CYAN,
     )
    else:
     more_word = tr('أخرى ▾').replace('▾', '').strip()
     self._more_types_btn.configure(
      text=(RLM if is_rtl() else '') + f'{more_word} ({len(other_labels)}) ▾',
      bg=BG_VOID, fg=FG_MUTED,
     )
    if not self._more_types_btn.winfo_manager():
     self._more_types_btn.pack(side='left', padx=(0, 8))
   else:
    self._more_types_btn.pack_forget()

  # إبقاء القائمة القديمة محدّثة للتوافق
  self.folder_menu_items={}
  self.folder_type_menu.delete(0,'end')
  for label in ['الكل']+sorted(folder_counts,key=order):
   count=sum(folder_counts.values()) if label=='الكل' else folder_counts[label]
   display=(RLM if is_rtl() else '')+f'{tr(label)} · {count:,}'
   self.folder_menu_items[display]=label
   self.folder_type_menu.add_command(label=display,command=lambda value=label:self.type_filter_changed('folder',value))
  selected=next((display for display,label in self.folder_menu_items.items() if label==self.folder_group),next(iter(self.folder_menu_items),(RLM if is_rtl() else '')+tr('الكل')))
  self.folder_menu_var.set(selected)
  self.refresh_tag_filters()
  self._sync_reset_filters_btn()

 def _popup_more_types_menu(self):
  btn = getattr(self, '_more_types_btn', None)
  menu = getattr(self, '_more_types_menu', None)
  if not btn or not menu or not btn.winfo_exists():
   return
  try:
   btn.update_idletasks()
   x = btn.winfo_rootx()
   y = btn.winfo_rooty() + btn.winfo_height()
   menu.tk_popup(x, y)
  finally:
   try:
    menu.grab_release()
   except tk.TclError:
    pass

 def scroll_project_filter_to_end(self):
  canvas=getattr(self,'project_filter_canvas',None)
  if not canvas or not canvas.winfo_exists():return
  target=1.0;start=canvas.xview()[0] if canvas.xview() else 0.0
  def step(i):
   if not canvas.winfo_exists():return
   value=start+(target-start)*i/7;canvas.xview_moveto(value)
   if i<7:canvas.after(18,lambda:step(i+1))
  step(1)

 def project_tab_changed(self,e=None):
  if not getattr(self,'project_nb',None) or not self.project_nb.tabs():return
  tab=self.project_nb.tab(self.project_nb.select(),'text')
  new_mode='folder' if tab=='تصفح المجلدات' else 'project'
  if self.mode==new_mode:return
  self.mode=new_mode;self.view_mode='files';self.collection_button.pack_forget();self._update_top_action_bars();self._sync_explorer_view_mode()
  self.save_view_state();self.rebuild_folder_tabs();self.populate();self.update_rail_selection()
  if self._is_miller_active():self._sync_miller_to_current()
  self.log_activity('تغيير نطاق العرض','عرض '+('ملفات المجلد' if new_mode=='folder' else 'كل ملفات المشروع'),path=self.current)

 def type_filter_changed(self,scope,selected):
  self.view_mode='files';self.collection_button.pack_forget();self.mode=scope;self._update_top_action_bars();self._sync_explorer_view_mode()
  if hasattr(self,'project_nb'):
   target='تصفح المجلدات' if scope=='folder' else 'المشروع بالكامل'
   for tab in self.project_nb.tabs():
    if self.project_nb.tab(tab,'text')==target:self.project_nb.select(tab);break
  if scope=='folder':self.folder_group=selected
  else:self.project_group=selected
  self.rebuild_folder_tabs();self.save_view_state();self.populate();self.update_rail_selection()
  if self._is_miller_active():self._refresh_miller_columns()
  self.log_activity('تغيير فلتر النوع',f'{"المجلد الحالي" if scope=="folder" else "المشروع بالكامل"} · {selected}',path=self.current)

 def discipline_changed(self,e=None):
  self.save_view_state();self.populate()
  if hasattr(self,'discipline_var'):self.log_activity('تغيير فلتر التخصص',f'تصفية حسب {self.discipline_var.get()}',path=self.current)

 def sort_by(self,col):
  if getattr(self,'view_mode','files')=='opened':
   if getattr(self,'opened_sort_col','opened')==col:self.opened_sort_desc=not getattr(self,'opened_sort_desc',True)
   else:self.opened_sort_col=col;self.opened_sort_desc=False
   self.populate();self.log_activity('ترتيب الملفات',f'{col} · {"تنازلي" if self.opened_sort_desc else "تصاعدي"}',path=self.current);return
  if getattr(self,'sort_col','name')==col:self.sort_desc=not self.sort_desc
  else:self.sort_col=col;self.sort_desc=False
  self.save_view_state()
  if hasattr(self,'search_page') and self.search_page.winfo_exists() and self.search_page.winfo_ismapped():self.render_search_results()
  else:self.populate()
  self.log_activity('ترتيب الملفات',f'{col} · {"تنازلي" if self.sort_desc else "تصاعدي"}',path=self.current)

 def remember_column_widths(self,tree):
  if getattr(self,'remember_width_job',None):
   try:self.after_cancel(self.remember_width_job)
   except tk.TclError:pass
  self.remember_width_job=self.after(500,lambda:self._store_widths(tree))

 def _store_widths(self,tree):
  if tree.winfo_exists():self.column_widths={c:tree.column(c,'width') for c in tree['columns']};self.save_view_state()

 def save_view_state(self):
  if not getattr(self,'project',''):return
  try:
   rel=self.current.relative_to(self.root).as_posix() if self.current and self.root else ''
   widths=json.dumps(getattr(self,'column_widths',{}))
   tag_var=getattr(self,'tag_filter_var',None)
   tag_filter=tag_var.get() if tag_var else getattr(self,'discipline','الكل')
   with connect() as c:c.execute('insert into project_view_state(project,current_rel,mode,folder_filter,project_filter,discipline,tag_filter,sort_col,sort_desc,column_widths) values(?,?,?,?,?,?,?,?,?,?) on conflict(project) do update set current_rel=excluded.current_rel,mode=excluded.mode,folder_filter=excluded.folder_filter,project_filter=excluded.project_filter,discipline=excluded.discipline,tag_filter=excluded.tag_filter,sort_col=excluded.sort_col,sort_desc=excluded.sort_desc,column_widths=excluded.column_widths',(self.project,rel,getattr(self,'mode','folder'),getattr(self,'folder_group','الكل'),getattr(self,'project_group','الكل'),getattr(self,'discipline','الكل'),tag_filter,getattr(self,'sort_col','name'),int(getattr(self,'sort_desc',False)),widths))
  except Exception:pass

 def reset_empty_restored_filters(self):
  """لو الفلاتر المستعادة خلت الشاشة فاضية رغم وجود ملفات، نرجع لعرض الكل بدل شاشة فاضية."""
  try:
   if not hasattr(self,'file_tree') or not self.file_tree.winfo_exists():return
   if self.file_tree.get_children():return
   with connect() as c:total=c.execute('select count(*) from files where project=?',(self.project,)).fetchone()[0]
   if total<=0:return
   tag=self.tag_filter_var.get() if hasattr(self,'tag_filter_var') else 'الكل'
   if self.folder_group=='الكل' and self.project_group=='الكل' and tag=='الكل':return
   self.folder_group='الكل';self.project_group='الكل'
   if hasattr(self,'tag_filter_var'):self.tag_filter_var.set('الكل')
   self.rebuild_folder_tabs();self.refresh_directory();self.save_view_state()
  except Exception:pass

 def update_selection_status(self,tree):
  selected=set(tree.selection())
  if tree is getattr(self,'file_tree',None) and getattr(self,'view_mode','') in ('changes', 'recycle_bin'):
   bar=getattr(self,'selection_bar',None)
   if bar and bar.winfo_exists():bar.grid_remove()
   if hasattr(self,'status'):
    if getattr(self,'view_mode','')=='changes':
     self.status.set(RLM+f'عدد الأحداث في السجل: {len(tree.get_children()):,}' + (f'  ·  المحدد: {len(selected):,}' if selected else ''))
    else:
     self.status.set(RLM+f'العناصر في السلة: {len(tree.get_children()):,}' + (f'  ·  المحدد: {len(selected):,}' if selected else ''))
   return
  n=len(selected)
  if tree is getattr(self,'file_tree',None):
   bar=getattr(self,'selection_bar',None);label=getattr(self,'selection_label',None)
   if hasattr(self,'status') and self.view_mode=='files':self.status.set(RLM+(f'الإجمالي: {len(tree.get_children()):,} عنصر  ·  المحدد: {n:,}' if n else f'الإجمالي: {len(tree.get_children()):,} عنصر'))
  else:
   bar=getattr(self,'search_selection_bar',None);label=getattr(self,'search_selection_label',None)
  if bar and bar.winfo_exists():
   if n:
    paths = [Path(p) for p in selected if not str(p).startswith('activity:')]
    dirs = [p for p in paths if p.is_dir()]
    files = [p for p in paths if p.is_file()]
    if dirs and not files:
     label.configure(text=RLM+f'تم تحديد {len(dirs):,} مجلد')
    elif files and not dirs:
     label.configure(text=RLM+f'تم تحديد {len(files):,} ملف')
    else:
     label.configure(text=RLM+f'تم تحديد {n:,} عنصر ({len(dirs)} مجلد، {len(files)} ملف)')
    
    for b in (bar._btn_print, bar._btn_folder_spec, bar._btn_remove_spec, bar._btn_file_tag, bar._btn_fav, bar._btn_copy, bar._btn_clear_tags):
     b.pack_forget()
    printable_files = [p for p in files if pe.is_printable_file(p)]
    if printable_files:
     bar._btn_print.configure(text=RLM+(f'🖨 طباعة سريعة ({len(printable_files)})' if len(printable_files) > 1 else '🖨 طباعة سريعة'))
     bar._btn_print.pack(side='right', padx=3, pady=4)
    if dirs:
     bar._btn_folder_spec.pack(side='right', padx=3, pady=4)
     if getattr(self, 'view_mode', '') == 'specialty' and getattr(self, 'specialty_filter', None):
      bar._btn_remove_spec.configure(text=RLM+f"× إزالة من «{self.specialty_filter}»")
      bar._btn_remove_spec.pack(side='right', padx=3, pady=4)
    if files or dirs:
     bar._btn_file_tag.pack(side='right', padx=3, pady=4)
    bar._btn_fav.pack(side='right', padx=3, pady=4)
    bar._btn_copy.pack(side='right', padx=3, pady=4)
    if files or dirs:
     bar._btn_clear_tags.pack(side='right', padx=3, pady=4)
    bar.grid()
   else:bar.grid_remove()

 def select_all_visible(self, tree=None):
  tree = tree or self.current_selection_tree()
  if not tree or not tree.winfo_exists():return
  rows=tree.get_children('')
  if rows:
   tree.selection_set(rows)
   tree.focus(rows[0])
   tree._selection_anchor = rows[0]
   self.sync_selection_marks(tree)
   self.update_selection_status(tree)
   self.schedule_preview_selected(tree)

 def show_collection(self,kind):
  self.save_view_state();self.view_mode=kind;self.collection_button.pack(side='right',padx=3);self._update_top_action_bars();self._sync_explorer_view_mode();self.populate()
  labels={'favorites':'المفضلة','opened':'آخر ما فتحته','added':'أضيف حديثًا','changes':'سجل التغييرات', 'recycle_bin': 'سلة المهملات'}
  label=labels.get(kind,kind);self._render_interactive_breadcrumb(custom_label=f'القسم: {self.project}  /  {label}');self.update_rail_selection();self.log_activity('فتح قسم',label)

 def show_files_collection(self):
  self.view_mode='files';self.collection_button.pack_forget();self._update_top_action_bars();self._sync_explorer_view_mode();self.refresh_directory();self.update_rail_selection()

 def toggle_favorite(self,path=None):
  paths=([path] if isinstance(path,(str,Path)) else list(path)) if path else self.selected_paths()
  paths=[Path(p) for p in paths if p]
  if not paths:return messagebox.showinfo('المفضلة','حدد ملفًا أو مجلدًا أولًا.',parent=self)
  added=[];removed=[]
  with connect() as c:
   for p in paths:
    key=str(p.resolve());exists=c.execute('select 1 from favorites where project=? and lower(path)=lower(?)',(self.project,key)).fetchone()
    if exists:
     c.execute('delete from favorites where project=? and lower(path)=lower(?)',(self.project,key));removed.append(p)
    else:
     c.execute('insert into favorites(project,path,kind,created) values(?,?,?,?)',(self.project,key,'folder' if p.is_dir() else 'file',stamp(time.time())));added.append(p)
  if added:self.log_activity('إضافة إلى المفضلة','إضافة: '+', '.join(p.name for p in added),path=added[0] if len(added)==1 else None)
  if removed:self.log_activity('إزالة من المفضلة','إزالة: '+', '.join(p.name for p in removed),path=removed[0] if len(removed)==1 else None)
  self.status.set(RLM+f'تم تحديث المفضلة لـ {len(paths):,} عنصر')
  self.populate()
  if hasattr(self, '_is_miller_active') and self._is_miller_active():
   self._refresh_miller_columns()
  if hasattr(self,'search_page') and self.search_page.winfo_exists() and self.search_page.winfo_ismapped():
   self.render_search_results()

 def is_favorite(self,path):
  with connect() as c:return c.execute('select 1 from favorites where project=? and lower(path)=lower(?)',(self.project,str(Path(path).resolve()))).fetchone() is not None

 def get_smart_links(self, path):
  try:
   target = str(Path(path).resolve()).casefold()
   res = []
   seen = {os.path.normcase(str(Path(path).resolve()))}
   # 1) الروابط من نظام شجرات «الملفات المرتبطة» (Mindmap / Dependency Tree)
   try:
    import relation_store
    for item in relation_store.linked_files_for_path(getattr(self, 'project', ''), path):
     p = item['path']
     k = os.path.normcase(str(p))
     if k not in seen and p.exists():
      seen.add(k)
      res.append(p)
   except Exception:
    pass
   # 2) الروابط القديمة المباشرة (file_links) للتوافق الكامل
   with connect() as c:
    links = c.execute("SELECT path1, path2 FROM file_links").fetchall()
   for r in links:
    p1 = str(Path(r[0]).resolve()).casefold()
    p2 = str(Path(r[1]).resolve()).casefold()
    cand = Path(r[1]) if p1 == target else (Path(r[0]) if p2 == target else None)
    if cand is not None:
     k = os.path.normcase(str(cand.resolve()))
     if k not in seen and cand.exists():
      seen.add(k)
      res.append(cand)
   return res
  except Exception: return []

 def related_file_thumbnail(self,path):
  p=Path(path);image=None;resolved=str(p.resolve())
  for cache_key,(cached,note) in reversed(list(self.preview_cache.items())):
   if isinstance(cache_key,tuple) and cache_key and cache_key[0]==resolved:image=cached.copy();break
  if image is None and p.suffix.lower()=='.dwg':
   try:
    st=p.stat();key=hashlib.sha1(f'{p.resolve()}|{st.st_mtime_ns}|{st.st_size}'.encode('utf-8')).hexdigest();cached_path=app_cache_dir('.preview_cache')/(key+'.png')
    if cached_path.is_file():
     with Image.open(cached_path) as cached:image=cached.convert('RGB').copy()
   except (OSError,ValueError):pass
  if image is None and p.suffix.lower() in ('.png','.jpg','.jpeg','.bmp','.gif','.tif','.tiff'):
   try:
    # لا نفكّ صورًا ضخمة على خيط الواجهة أثناء رسم شريط الملفات المرتبطة
    if p.stat().st_size > 25*1024*1024:return self.file_icon_image(str(p))
    with Image.open(p) as source:
     try:source.draft('RGB',(120,90))
     except Exception:pass
     if source.width*source.height > 12_000_000:return self.file_icon_image(str(p))
     image=source.convert('RGB').copy()
   except (OSError,ValueError):pass
  if image is None:return self.file_icon_image(str(p))
  image=ImageOps.fit(image,(44,30),method=Image.Resampling.BILINEAR);photo=ImageTk.PhotoImage(image);return photo

 def render_related_strip(self,current,paths):
  if not getattr(self,'preview_related_container',None) or not self.preview_related_container.winfo_exists():return
  # يعرض فقط الملفات المرتبطة فعليًا من قِبل المستخدم (بدون ربط تلقائي بالأسماء المتشابهة)
  smart_links = self.get_smart_links(current) if current and str(current) != '.' else []
  all_paths = list(dict.fromkeys(smart_links))
  rel_trees = []
  rel_meta = {}
  if current and str(current) != '.' and getattr(self, 'project', ''):
   try:
    import relation_store
    rel_trees = relation_store.trees_for_file(self.project, current)
    for item in relation_store.linked_files_for_path(self.project, current):
     rel_meta[os.path.normcase(str(item['path']))] = item.get('relation_type') or ''
   except Exception:
    rel_trees = []

  self._preview_related_current_path = current if (current and str(current) != '.') else None
  sig = (str(current), tuple(str(x) for x in all_paths), tuple(t['tree_id'] for t in rel_trees))
  if getattr(self, '_last_related_sig', None) == sig:
   if not all_paths and not rel_trees:
    self.preview_related_container.grid_remove()
   else:
    self.preview_related_container.grid()
   return
  self._last_related_sig = sig

  for widget in self.preview_related_strip.winfo_children():widget.destroy()
  self.preview_related_strip._related_photos=[]
  
  if not all_paths and not rel_trees:
   self.preview_related_container.grid_remove();return
  self.preview_related_container.grid()
  self.preview_related_label.configure(text=RLM+f'مرتبط ({len(all_paths)}):')
  if hasattr(self, 'preview_related_tree_btn') and self.preview_related_tree_btn.winfo_exists():
   tree_lbl = (f'🕸 شجرة الملفات المرتبطة ({len(rel_trees)})' if len(rel_trees) > 1
               else '🕸 شجرة الملفات المرتبطة')
   self.preview_related_tree_btn.configure(text=RLM+tree_lbl)
  
  def _scroll_rel(e):
   if self.preview_related_canvas.winfo_exists() and self.preview_related_strip.winfo_reqwidth() > self.preview_related_canvas.winfo_width() + 4:
    self.preview_related_canvas.xview_scroll(int(-e.delta/120), 'units')
   return 'break'

  for path in all_paths:
   photo=self.related_file_thumbnail(path);self.preview_related_strip._related_photos.append(photo)
   rtype = rel_meta.get(os.path.normcase(str(path.resolve())), '')
   btn_txt = f"{path.name[:16]} · {tr(rtype)}" if rtype else path.name[:16]
   btn=tk.Button(self.preview_related_strip,text=btn_txt,image=photo,compound='left',command=lambda p=path:self.preview_related_file(p),bg=BG_PANEL,fg=ACCENT_CYAN,activebackground=BG_SELECTED,relief='solid',borderwidth=1,font=(MONO_FONT,8),padx=5,pady=2,cursor='hand2')
   btn._rasd_no_translate = True
   btn.pack(side='right',padx=2,pady=2)
   btn.bind('<MouseWheel>', _scroll_rel)
   btn.bind('<Shift-MouseWheel>', _scroll_rel)
   
  self.preview_related_strip.update_idletasks()
  if self.preview_related_canvas.winfo_exists():
   bbox = self.preview_related_canvas.bbox('all')
   if bbox:
    self.preview_related_canvas.configure(scrollregion=(0, 0, max(bbox[2], self.preview_related_canvas.winfo_width()), 38))

 def preview_related_file(self,path):
  p=Path(path)
  if not p.is_file():return
  searching=hasattr(self,'search_page') and self.search_page.winfo_exists() and self.search_page.winfo_ismapped()
  if searching:self.hide_search_page()
  if self.view_mode!='files' or self.mode!='folder' or self.current.resolve()!=p.parent.resolve():
   self.save_view_state()
   if self.current and self.current.resolve()!=p.parent.resolve():self.backstack.append(self.current)
   self.forwardstack.clear();self.current=p.parent;self.mode='folder';self.folder_group='الكل';self.view_mode='files';self.collection_button.pack_forget();self._update_top_action_bars();self.refresh_directory();self.animate_window_in()
  iid=str(p.resolve())
  def select_related_file():
   if self.file_tree.exists(iid):self.file_tree.selection_set(iid);self.file_tree.focus(iid);self.file_tree.see(iid);self.on_tree_selection(self.file_tree)
  if getattr(self,'_populate_render_job',None) and not self.file_tree.exists(iid):
   self.run_when_populate_rendered(select_related_file)
  else:
   select_related_file()

 def leave_search_for(self,kind,value=None):
  self.hide_search_page()
  if kind=='folder':self.show_folder_mode()
  elif kind=='project':self.select_project_scope()
  elif kind=='relations':self.show_relations_view(self.project)
  elif kind=='all_relations':self.show_relations_view(self.project, show_all=True)
  elif kind in ('favorites','opened','added','changes', 'recycle_bin'):self.show_collection(kind)
  elif kind=='specialty' and value:self.show_specialty(value)

 def _collection_rows(self):
  with connect() as c:
   if self.view_mode=='recycle_bin':
    try:
     rows = c.execute("SELECT * FROM recycle_bin WHERE project=? ORDER BY deleted_at DESC", (self.project,)).fetchall()
     out = []
     for row in rows:
      try:
       p = Path(row['original_path'])
       bin_p = Path(row['bin_path'])
       if not bin_p.name or not bin_p.exists(): continue
       out.append({'path':str(bin_p.resolve()),'kind':'recycle_item','rel':p.name,'name':f"{p.name}",'ext':p.suffix.lower() if bin_p.is_file() else 'مجلد','size':bin_p.stat().st_size if bin_p.is_file() else 0,'mtime':bin_p.stat().st_mtime if bin_p.exists() else 0,'last_open':row['deleted_at'],'tags':''})
      except Exception: continue
     return out
    except Exception: return []
   if self.view_mode=='specialty':
    rows=c.execute("select path,group_concat(tag, ' ') tags from folder_tags where project=? and tag=? group by path order by path",(self.project,self.specialty_filter)).fetchall();out=[]
    for row in rows:
     rel=row['path'] or '.';p=(self.root/rel).resolve()
     if not p.is_dir():continue
     all_t = [r[0] for r in c.execute("select tag from folder_tags where project=? and path=? order by tag",(self.project,rel)).fetchall()]
     out.append({'path':str(p.resolve()),'kind':'folder','rel':rel,'name':p.name,'ext':'مجلد','size':0,'mtime':p.stat().st_mtime,'last_open':'','tags':' '.join(all_t)})
    return out
   if self.view_mode=='favorites':
    return c.execute("select v.path,v.kind,f.rel,f.name,f.ext,f.size,f.mtime,f.last_open,group_concat(t.tag,' ') tags from favorites v left join files f on lower(f.path)=lower(v.path) left join tags t on lower(t.path)=lower(f.path) where v.project=? group by v.path order by v.created desc",(self.project,)).fetchall()
   if self.view_mode=='opened':
    return c.execute("select f.path,f.project,f.rel,f.name,f.ext,f.size,f.mtime,max(h.opened_at) last_open,f.indexed,group_concat(t.tag,' ') tags from file_open_history h join files f on f.path=h.path and f.project=h.project left join tags t on t.path=f.path where h.project=? group by f.path order by max(h.opened_at) desc,max(h.id) desc limit 500",(self.project,)).fetchall()
   if self.view_mode=='added':
    return c.execute("select f.*,group_concat(t.tag,' ') tags,max(a.occurred_at) added_at from activity_log a join files f on f.path=a.path and f.project=a.project left join tags t on t.path=f.path where a.project=? and a.action='إضافة ملف' and a.occurred_at>=? group by f.path order by max(a.id) desc limit 500",(self.project,stamp(time.time()-30*86400))).fetchall()
   if self.view_mode=='changes':
    mode = getattr(self, 'activity_date_mode', 'all')
    target_date = None
    if mode == 'today': target_date = date.today().isoformat()
    elif mode == 'yesterday': target_date = (date.today() - timedelta(days=1)).isoformat()
    elif mode == 'custom' and hasattr(self, 'activity_custom_date') and self.activity_custom_date.get():
     target_date = self.activity_custom_date.get()
    if target_date:
     return c.execute("select id,project,action,details,path,occurred_at from activity_log where project=? and substr(occurred_at, 1, 10)=? order by id desc limit 2000",(self.project, target_date)).fetchall()
    return c.execute("select id,project,action,details,path,occurred_at from activity_log where project=? order by id desc limit 2000",(self.project,)).fetchall()
  return []

 def _discipline_match(self,tags):
  selected=getattr(self,'tag_filter_var',None)
  selected=selected.get() if selected else 'الكل'
  return selected=='الكل' or selected.casefold() in (tags or '').casefold().split()

 def refresh_tag_filters(self):
  if not getattr(self,'project',''):return
  try:
   root_prefix = (str(self.root.resolve()).rstrip('\\/') + os.sep).lower() if getattr(self, 'root', None) else ''
   with connect() as c:
    sql = 'select tag from file_tag_catalog where project=? union select distinct t.tag from tags t join files f on lower(f.path)=lower(t.path) where f.project=?'
    params = [self.project, self.project]
    if root_prefix:
     sql += ' union select distinct tag from tags where lower(path) like ?'
     params.append(root_prefix + '%')
    tags = sorted({r[0] for r in c.execute(sql, tuple(params))}, key=str.casefold)
   values=['الكل']+tags
   if hasattr(self,'tag_filter_box'):
    current=self.tag_filter_var.get();self.tag_filter_box.configure(values=values)
    if current not in values:self.tag_filter_var.set('الكل')
   self._render_quick_tag_pills(values)
   self._sync_reset_filters_btn()
   self.refresh_specialty_nav()
  except Exception:pass

 def _render_quick_tag_pills(self, values):
  inner = getattr(self, '_tag_pills_inner', None)
  if not inner or not inner.winfo_exists():
   return
  for w in list(inner.winfo_children()):
   w.destroy()
  current = self.tag_filter_var.get() if hasattr(self, 'tag_filter_var') else 'الكل'
  for val in values:
   is_on = (val == current)
   lbl = tr('الكل') if val == 'الكل' else val
   btn = tk.Button(
    inner, text=lbl,
    command=lambda v=val: self.apply_tag_filter(v),
    bg=BG_SELECTED if is_on else BG_PANEL,
    fg=ACCENT_MATRIX if is_on else FG_MUTED,
    activebackground=BG_SELECTED, activeforeground=ACCENT_MATRIX,
    relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold' if is_on else 'normal'),
    padx=8, pady=1, cursor='hand2',
   )
   btn._rasd_no_translate = (val != 'الكل')
   btn.pack(side='left', padx=2, pady=2)

 def refresh_specialty_nav(self):
  if not hasattr(self,'rail_tags') or not self.rail_tags.winfo_exists():return
  try:
   with connect() as c:
    c.execute('CREATE TABLE IF NOT EXISTS folder_specialty_catalog(project TEXT, tag TEXT, created TEXT, PRIMARY KEY(project, tag))')
    tags=sorted({r[0] for r in c.execute('select tag from folder_specialty_catalog where project=? union select distinct tag from folder_tags where project=?',(self.project,self.project))})
   for key in [k for k in self.rail_nav_buttons if k.startswith('specialty:')]:self.rail_nav_buttons.pop(key,None)
   for w in self.rail_tags.winfo_children():w.destroy()
   for tag in tags:
    key='specialty:'+tag
    btn=tk.Button(self.rail_tags,text=RLM+'●  '+tag,command=lambda t=tag:self.show_specialty(t),anchor='e',bg=BG_VOID,fg=ACCENT_CYAN,activebackground=BG_HOVER,relief='flat',font=(TERM_FONT,9),padx=12,pady=5,cursor='hand2',borderwidth=0)
    btn.pack(fill='x',padx=6,pady=1);self.rail_nav_buttons[key]=btn
   self.update_rail_selection()
  except Exception:pass

 def highlight_rail_nav(self):
  self.update_rail_selection()

 def update_rail_selection(self):
  buttons=getattr(self,'rail_nav_buttons',{})
  if not buttons:return
  if self.view_mode=='specialty':active='specialty:'+getattr(self,'specialty_filter','')
  elif self.view_mode in ('favorites','opened','added','changes', 'recycle_bin', 'related'):
   active=self.view_mode if self.view_mode != 'related' else 'folder'
  else:active='folder' if self.mode=='folder' else 'project'
  
  for key,button in list(buttons.items()):
   try:
    selected = (key == active)
    button.configure(bg=BG_SELECTED if selected else BG_VOID, fg=ACCENT_MATRIX if selected else FG_PRIMARY, font=(TERM_FONT,9,'bold' if selected else 'normal'))
   except tk.TclError:pass

 def show_specialty(self,tag):
  self.view_mode='specialty';self.specialty_filter=tag;self.collection_button.pack(side='right',padx=3);self._update_top_action_bars();self._sync_explorer_view_mode();self.populate();self._render_interactive_breadcrumb(custom_label=f'التخصصات: {self.project}  /  {tag}');self.update_rail_selection();self.log_activity('عرض تخصص',tag)

 def apply_tag_filter(self,value):
  if hasattr(self,'tag_filter_var'):
   self.tag_filter_var.set(value)
   self.save_view_state()
   self.populate()
   if hasattr(self,'tag_filter_box') and self.tag_filter_box.winfo_exists():
    self._render_quick_tag_pills(list(self.tag_filter_box.cget('values')))
   self._sync_reset_filters_btn()
   if self._is_miller_active():self._refresh_miller_columns()

 def tag_filter_changed(self,e=None):
  self.save_view_state()
  self.populate()
  self._sync_reset_filters_btn()
  if self._is_miller_active():self._refresh_miller_columns()
  value=self.tag_filter_var.get() if hasattr(self,'tag_filter_var') else 'الكل'
  self.log_activity('تغيير فلتر الهاشتاج',value,path=self.current)

 def indexed_folder_size(self,path,size_map=None):
  p=Path(path)
  try:rel=p.relative_to(self.root).as_posix().rstrip('/')
  except (ValueError,TypeError):return 0
  if size_map and rel in size_map:return size_map[rel]
  cached=getattr(self,'_folder_size_cache',None)
  if not cached or cached[0]!=self.project:
   sizes={}
   with connect() as c:rows=c.execute('select rel,size from files where project=?',(self.project,)).fetchall()
   for row in rows:
    prefix=''
    for part in (row['rel'] or '').split('/')[:-1]:
     prefix=f'{prefix}/{part}' if prefix else part;sizes[prefix]=sizes.get(prefix,0)+(row['size'] or 0)
   self._folder_size_cache=(self.project,sizes)
  return self._folder_size_cache[1].get(rel,0)

 def refresh_directory(self):
  if not self.current:return
  self._render_interactive_breadcrumb(self.current)
  self.view_mode='files';self.collection_button.pack_forget();self._update_top_action_bars();self._sync_explorer_view_mode()
  preferred=self.project_group if self.mode=='project' else self.folder_group
  self.rebuild_folder_tabs(preferred=preferred)
  if hasattr(self,'project_nb'):
   for tab in self.project_nb.tabs():
    if self.project_nb.tab(tab,'text')==('تصفح المجلدات' if self.mode=='folder' else 'المشروع بالكامل'):self.project_nb.select(tab);break
  self.save_view_state();self.populate();self.update_rail_selection()
  if self._is_miller_active():
   self._sync_miller_to_current()
  if hasattr(self,'_tabs_sync_current') and not getattr(self,'_tabs_restoring',False):
   self._tabs_sync_current()

 def show_folder_mode(self,from_tab=False):
  self.mode='folder';self.view_mode='files';self.folder_group='الكل';self.collection_button.pack_forget();self._update_top_action_bars();self._sync_explorer_view_mode();self.rebuild_folder_tabs(preferred='الكل')
  if not from_tab and hasattr(self,'project_nb'):
   for tab in self.project_nb.tabs():
    if self.project_nb.tab(tab,'text')=='تصفح المجلدات':self.project_nb.select(tab);break
  self.populate();self.update_rail_selection()
  if self._is_miller_active():
   self._sync_miller_to_current()
