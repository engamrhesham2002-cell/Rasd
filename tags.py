# Rasd - التاجات والتخصصات (إضافة/حذف/تعديل بستايل التيرمينال الداكن)
from common import *
from update_utils import *
from storage import *

class TagsMixin:
 def _center_dialog(self, win, width=None, height=None):
  win.update_idletasks()
  w = width or max(win.winfo_reqwidth(), 360)
  h = height or max(win.winfo_reqheight(), 260)
  sw = max(w, self.winfo_screenwidth())
  sh = max(h, self.winfo_screenheight())
  try:
   rx, ry = self.winfo_rootx(), self.winfo_rooty()
   rw, rh = max(self.winfo_width(), w), max(self.winfo_height(), h)
   x = rx + (rw - w) // 2
   y = ry + (rh - h) // 2
  except Exception:
   x = (sw - w) // 2
   y = (sh - h) // 2
  x = max(8, min(sw - w - 8, x))
  y = max(8, min(sh - h - 8, y))
  win.geometry(f'{w}x{h}+{x}+{y}')

 def _project_tag_stats(self):
  root_prefix = (str(self.root.resolve()).rstrip('\\/') + os.sep).lower() if getattr(self, 'root', None) else ''
  with connect() as c:
   cat_rows = [r[0] for r in c.execute('select tag from file_tag_catalog where project=?', (self.project,)).fetchall()]
   file_tag_rows = c.execute('select t.tag, count(distinct t.path) from tags t join files f on lower(f.path)=lower(t.path) where f.project=? group by t.tag', (self.project,)).fetchall()
   folder_tag_rows = []
   if root_prefix:
    folder_tag_rows = c.execute('select t.tag, count(distinct t.path) from tags t left join files f on lower(f.path)=lower(t.path) where f.path is null and lower(t.path) like ? group by t.tag', (root_prefix + '%',)).fetchall()
  counts = {}
  for t in cat_rows:
   counts.setdefault(t, 0)
  for t, cnt in file_tag_rows:
   counts[t] = counts.get(t, 0) + (cnt or 0)
  for t, cnt in folder_tag_rows:
   counts[t] = counts.get(t, 0) + (cnt or 0)
  return sorted(counts.keys(), key=str.casefold), counts

 def manage_file_tags(self):
  tags, counts = self._project_tag_stats()
  working = list(tags)

  win = tk.Toplevel(self)
  win._rasd_natural_layout = True
  win.title('إدارة وسوم المشروع')
  win.transient(self)
  win.resizable(False, False)
  win.configure(bg=BG_VOID)

  head = tk.Frame(win, bg=BG_HEADER, highlightbackground=BORDER_DIM, highlightthickness=1)
  head.pack(fill='x', padx=14, pady=(14, 6))
  tk.Label(head, text='🏷 إدارة وسوم الملفات والمجلدات', bg=BG_HEADER, fg=ACCENT_MATRIX, font=(TERM_FONT, 11, 'bold'), anchor='e').pack(fill='x', padx=12, pady=(8, 2))
  tk.Label(head, text='حذف أي وسم مستخدم يزيله من كل الملفات والمجلدات المرتبطة به.', bg=BG_HEADER, fg=FG_MUTED, font=(TERM_FONT, 9), anchor='e').pack(fill='x', padx=12, pady=(0, 8))

  addrow = tk.Frame(win, bg=BG_VOID)
  addrow._rasd_natural_order = True
  addrow.pack(fill='x', padx=14, pady=(2, 8))
  value = tk.StringVar()
  entry = tk.Entry(addrow, textvariable=value, bg=BG_PANEL, fg=FG_PRIMARY, insertbackground=ACCENT_MATRIX, relief='solid', borderwidth=1, font=(TERM_FONT, 10), justify='right')
  entry.pack(side='left', fill='x', expand=True, ipady=4)

  list_box = tk.Frame(win, bg=BG_PANEL, highlightbackground=BORDER_DIM, highlightthickness=1)
  list_box.pack(fill='both', expand=True, padx=14, pady=(0, 8))
  cv = tk.Canvas(list_box, bg=BG_PANEL, highlightthickness=0, borderwidth=0)
  cv._no_global_scroll = True
  ybar = ttk.Scrollbar(list_box, orient='vertical', command=cv.yview)
  cv.configure(yscrollcommand=ybar.set)
  cv.pack(side='left', fill='both', expand=True)
  ybar.pack(side='right', fill='y')
  inner = tk.Frame(cv, bg=BG_PANEL)
  win_id = cv.create_window((0, 0), window=inner, anchor='nw')
  inner.bind('<Configure>', lambda _e: cv.configure(scrollregion=cv.bbox('all')) if cv.winfo_exists() else None)
  cv.bind('<Configure>', lambda e: cv.itemconfigure(win_id, width=e.width))
  cv.bind('<MouseWheel>', lambda e: (cv.yview_scroll(-1 if e.delta > 0 else 1, 'units'), 'break')[1])

  def render_rows():
   for w in list(inner.winfo_children()):
    w.destroy()
   if not working:
    tk.Label(inner, text='لا توجد وسوم محفوظة بعد. أضف وسمًا من الأعلى.', bg=BG_PANEL, fg=FG_MUTED, font=(TERM_FONT, 9)).pack(pady=28)
    return
   for tag in working:
    row = tk.Frame(inner, bg=BG_VOID, highlightbackground=BORDER_DIM, highlightthickness=1)
    row._rasd_natural_order = True
    row.pack(fill='x', padx=8, pady=3)
    tk.Label(row, text=tag, bg=BG_VOID, fg=ACCENT_MATRIX, font=(TERM_FONT, 10, 'bold'), anchor='e').pack(side='right', padx=10, pady=5)
    cnt = counts.get(tag, 0)
    tk.Label(row, text=f'{cnt} عنصر', bg=BG_HEADER, fg=ACCENT_CYAN if cnt else FG_MUTED, font=(TERM_FONT, 8), padx=7, pady=2).pack(side='right', padx=4, pady=5)
    tk.Button(
     row, text='× حذف', command=lambda t=tag: (working.remove(t), render_rows()),
     bg=BG_PANEL, fg=ACCENT_DANGER, activebackground=BG_HOVER, activeforeground=ACCENT_DANGER,
     relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'), padx=8, pady=2, cursor='hand2',
    ).pack(side='left', padx=6, pady=4)

  def add_tag(_e=None):
   newtags = ['#' + x.strip().lstrip('#') for x in value.get().replace(',', ' ').replace('،', ' ').split() if x.strip()]
   added_any = False
   for tag in newtags:
    if tag not in working:
     working.append(tag)
     added_any = True
   if added_any:
    working.sort(key=str.casefold)
    render_rows()
   value.set('')

  entry.bind('<Return>', lambda e: (add_tag(), 'break')[1])
  tk.Button(
   addrow, text='＋ إضافة', command=add_tag,
   bg=BG_HEADER, fg=ACCENT_MATRIX, activebackground=ACCENT_MATRIX, activeforeground=BG_VOID,
   relief='solid', borderwidth=1, font=(TERM_FONT, 9, 'bold'), padx=12, pady=4, cursor='hand2',
  ).pack(side='left', padx=(6, 0))

  render_rows()

  buttons = tk.Frame(win, bg=BG_VOID)
  buttons._rasd_natural_order = True
  buttons.pack(fill='x', padx=14, pady=(2, 14))

  def save():
   current = set(working)
   removed = set(tags) - current
   added = current - set(tags)
   if removed and not messagebox.askyesno('حذف وسوم مستخدمة', f'سيتم حذف {len(removed)} وسم من المشروع وكل الملفات والمجلدات المرتبطة. متابعة؟', parent=win):
    return
   root_prefix = (str(self.root.resolve()).rstrip('\\/') + os.sep).lower() if getattr(self, 'root', None) else ''
   with connect() as c:
    for tag in removed:
     c.execute('delete from file_tag_catalog where project=? and tag=?', (self.project, tag))
     c.execute('delete from tags where tag=? and path in (select path from files where project=?)', (tag, self.project))
     if root_prefix:
      c.execute('delete from tags where tag=? and lower(path) like ?', (tag, root_prefix + '%'))
    c.executemany('insert or ignore into file_tag_catalog(project,tag,created) values(?,?,?)', [(self.project, tag, stamp(time.time())) for tag in current])
   if added:
    self.log_activity('إضافة هاشتاجات محفوظة', 'إضافة إلى كتالوج المشروع: ' + ', '.join(sorted(added)))
   if removed:
    self.log_activity('حذف هاشتاجات محفوظة', 'حذف من كتالوج المشروع والعناصر المرتبطة: ' + ', '.join(sorted(removed)))
   self.refresh_tag_filters()
   self.populate()
   if hasattr(self, '_is_miller_active') and self._is_miller_active():
    self._refresh_miller_columns()
   if hasattr(self, 'search_page') and self.search_page.winfo_exists() and self.search_page.winfo_ismapped():
    self.refresh_search_cache()
    self.render_search_results()
   win.destroy()

  tk.Button(buttons, text='حفظ التغييرات', command=save, bg=BG_HEADER, fg=ACCENT_MATRIX, activebackground=ACCENT_MATRIX, activeforeground=BG_VOID, relief='solid', borderwidth=1, font=(TERM_FONT, 9, 'bold'), padx=16, pady=5, cursor='hand2').pack(side='right')
  tk.Button(buttons, text='إلغاء', command=win.destroy, bg=BG_PANEL, fg=FG_MUTED, activebackground=BG_HOVER, relief='solid', borderwidth=1, font=(TERM_FONT, 9), padx=12, pady=5, cursor='hand2').pack(side='right', padx=6)

  win.bind('<Escape>', lambda _e: win.destroy())
  self._center_dialog(win, 480, 450)
  win.grab_set()
  entry.focus_set()

 def _collect_project_folders_fast(self):
  found = {}
  root_res = self.root.resolve()
  try:
   for entry in os.scandir(root_res):
    if entry.is_dir(follow_symlinks=False) and not entry.name.startswith('.'):
     found[entry.name] = (Path(entry.path), entry.name)
     try:
      for sub in os.scandir(entry.path):
       if sub.is_dir(follow_symlinks=False) and not sub.name.startswith('.'):
        rel = f"{entry.name}/{sub.name}"
        found[rel] = (Path(sub.path), rel)
     except OSError: pass
  except OSError: pass

  try:
   with connect() as c:
    rows = c.execute('SELECT DISTINCT rel FROM files WHERE project=?', (self.project,)).fetchall()
    ft_rows = c.execute('SELECT DISTINCT path FROM folder_tags WHERE project=?', (self.project,)).fetchall()
   for r in rows:
    parts = (r[0] or '').split('/')[:-1]
    prefix = ''
    for part in parts:
     if part.startswith('.'): break
     prefix = f'{prefix}/{part}' if prefix else part
     if prefix not in found:
      found[prefix] = (root_res / prefix, prefix)
   for r in ft_rows:
    rel = (r[0] or '').strip()
    if rel and rel != '.' and rel not in found:
     p = root_res / rel
     if p.is_dir(): found[rel] = (p, rel)
  except Exception: pass

  result = list(found.values())
  result.sort(key=lambda x: x[1].casefold())
  return result

 def edit_folder_specialties(self, tree=None, preselect_tag=None):
  selected_dirs = [p.resolve() for p in self.selected_paths(tree) if p.is_dir()]
  if not selected_dirs and getattr(self, 'view_mode', 'files') == 'files':
   if self.current and self.current.is_dir() and self.current.resolve() != self.root.resolve():
    selected_dirs = [self.current.resolve()]
  
  rel_paths = []
  for d in selected_dirs:
   try:
    rel = d.relative_to(self.root.resolve()).as_posix()
    if rel and rel != '.' and not any(r == rel for _, r in rel_paths):
     rel_paths.append((d, rel))
   except ValueError: continue

  with connect() as c:
   c.execute('CREATE TABLE IF NOT EXISTS folder_specialty_catalog(project TEXT, tag TEXT, created TEXT, PRIMARY KEY(project, tag))')
   c.execute('INSERT OR IGNORE INTO folder_specialty_catalog(project, tag, created) SELECT DISTINCT project, tag, created FROM folder_tags WHERE project=?', (self.project,))
   known = sorted({r[0] for r in c.execute('SELECT tag FROM folder_specialty_catalog WHERE project=? UNION SELECT DISTINCT tag FROM folder_tags WHERE project=?', (self.project, self.project))})
   counts_by_tag = {r[0]: r[1] for r in c.execute('SELECT tag, COUNT(DISTINCT path) FROM folder_tags WHERE project=? GROUP BY tag', (self.project,)).fetchall()}

  def get_old_by_rel():
   res = {}
   with connect() as c:
    for _, rel in rel_paths:
     res[rel] = {r[0] for r in c.execute('SELECT tag FROM folder_tags WHERE project=? AND path=?', (self.project, rel))}
   return res

  old_by_rel = get_old_by_rel()
  initial_selected = set().union(*old_by_rel.values()) if old_by_rel else set()
  if preselect_tag:
   initial_selected.add(preselect_tag)

  win = tk.Toplevel(self); win.title('تخصيص المجلد وإدارة التخصصات'); win.transient(self); win.resizable(False, False); win.configure(bg=BG_VOID)
  tk.Label(win, text='[ SPECIALTY_MATRIX // تخصيص المجلدات والتخصصات ]', bg=BG_VOID, fg=ACCENT_MATRIX, font=(TERM_FONT, 11, 'bold')).pack(anchor='e', padx=16, pady=(14, 4))
  
  folder_bar = tk.Frame(win, bg=BG_HEADER, highlightbackground=BORDER_DIM, highlightthickness=1)
  folder_bar.pack(fill='x', padx=16, pady=(0, 8))
  
  target_var = tk.StringVar()
  def update_target_label():
   if len(rel_paths) == 1:
    target_var.set(f'[DIR] المجلد المحدد حالياً: «{rel_paths[0][0].name}» ({rel_paths[0][1]})')
   elif len(rel_paths) > 1:
    target_var.set(f'[DIR] المجلدات المحددة ({len(rel_paths)}): ' + '، '.join(d.name for d, _ in rel_paths[:3]) + ('...' if len(rel_paths) > 3 else ''))
   else:
    target_var.set('[!] لم يتم تحديد مجلد بعينه · يمكنك اختيار مجلد أو الضغط على «اختر مجلدات لهذا التخصص»')

  tk.Button(folder_bar, text='[📂 اختيار مجلد آخر...]', command=lambda: open_folder_picker_modal(for_tag=None), bg=BG_PANEL, fg=ACCENT_CYAN, activebackground=BG_SELECTED, relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'), padx=8, pady=3, cursor='hand2').pack(side='left', padx=8, pady=6)
  update_target_label()
  tk.Label(folder_bar, textvariable=target_var, bg=BG_HEADER, fg=FG_PRIMARY, font=(TERM_FONT, 9, 'bold'), justify='right', wraplength=340).pack(side='right', padx=10, pady=6)

  check_vars = {}

  def refresh_counts_map():
   nonlocal counts_by_tag
   with connect() as c:
    counts_by_tag = {r[0]: r[1] for r in c.execute('SELECT tag, COUNT(DISTINCT path) FROM folder_tags WHERE project=? GROUP BY tag', (self.project,)).fetchall()}

  def sync_checks_from_folders():
   nonlocal old_by_rel
   old_by_rel = get_old_by_rel()
   union_tags = set().union(*old_by_rel.values()) if old_by_rel else set()
   if preselect_tag:
    union_tags.add(preselect_tag)
   for t, v in check_vars.items():
    v.set(t in union_tags)

  def open_folder_picker_modal(for_tag=None):
   all_dirs = self._collect_project_folders_fast()
   if not all_dirs:
    return messagebox.showinfo('لا توجد مجلدات', 'لا توجد مجلدات فرعية داخل هذا المشروع بعد.', parent=win)
   
   try: win.grab_release()
   except tk.TclError: pass

   sub = tk.Toplevel(win)
   sub.title(f'اختيار مجلدات للتخصص {for_tag}' if for_tag else 'اختيار المجلدات المستهدفة')
   sub.transient(win); sub.configure(bg=BG_VOID); sub.geometry('480x440')
   
   header_txt = f'ضع علامة ([x]) أمام المجلدات المنتمية للتخصص «{for_tag}»:' if for_tag else 'ضع علامة ([x]) أمام المجلدات التي تريد تخصيصها الآن:'
   tk.Label(sub, text=header_txt, bg=BG_VOID, fg=ACCENT_MATRIX, font=(TERM_FONT, 9, 'bold')).pack(anchor='e', padx=14, pady=(12, 4))
   
   search_frame = tk.Frame(sub, bg=BG_VOID); search_frame.pack(fill='x', padx=14, pady=(0, 6))
   tk.Label(search_frame, text='بحث سريع:', bg=BG_VOID, fg=FG_MUTED, font=(TERM_FONT, 9)).pack(side='right', padx=(0, 4))
   filter_var = tk.StringVar()
   filter_entry = ttk.Entry(search_frame, textvariable=filter_var, justify='right')
   filter_entry.pack(side='right', fill='x', expand=True)

   list_wrap = tk.Frame(sub, bg=BG_PANEL, highlightbackground=BORDER_DIM, highlightthickness=1)
   list_wrap.pack(fill='both', expand=True, padx=14, pady=4)
   
   dir_tree = ttk.Treeview(list_wrap, columns=('mark', 'name', 'rel'), show='headings', selectmode='browse')
   dir_tree.heading('mark', text='تحديد'); dir_tree.column('mark', width=55, anchor='center', stretch=False)
   dir_tree.heading('name', text='اسم المجلد'); dir_tree.column('name', width=160, anchor='e')
   dir_tree.heading('rel', text='المسار داخل المشروع'); dir_tree.column('rel', width=215, anchor='e')
   
   sb = ttk.Scrollbar(list_wrap, orient='vertical', command=dir_tree.yview)
   dir_tree.configure(yscrollcommand=sb.set)
   sb.pack(side='left', fill='y'); dir_tree.pack(side='right', fill='both', expand=True)

   if for_tag:
    with connect() as c:
     selected_set = {r[0] for r in c.execute('SELECT path FROM folder_tags WHERE project=? AND tag=?', (self.project, for_tag)).fetchall()}
   else:
    selected_set = {r for _, r in rel_paths}

   dir_map = {r_str: fp for fp, r_str in all_dirs}

   def populate_dir_tree(*_):
    q = filter_var.get().strip().casefold()
    dir_tree.delete(*dir_tree.get_children())
    for fp, r_str in all_dirs:
     if q and q not in fp.name.casefold() and q not in r_str.casefold():
      continue
     mark = '[x]' if r_str in selected_set else '[ ]'
     dir_tree.insert('', 'end', iid=r_str, values=(mark, f'[DIR] {fp.name}', r_str))

   def toggle_dir_row(event):
    iid = dir_tree.identify_row(event.y)
    if not iid: return
    if iid in selected_set: selected_set.remove(iid)
    else: selected_set.add(iid)
    vals = list(dir_tree.item(iid, 'values'))
    vals[0] = '[x]' if iid in selected_set else '[ ]'
    dir_tree.item(iid, values=vals)
    return 'break'

   dir_tree.bind('<ButtonPress-1>', toggle_dir_row)
   dir_tree.bind('<Return>', lambda e: toggle_dir_row(e))
   filter_var.trace_add('write', populate_dir_tree)
   populate_dir_tree()

   def close_sub():
    try: sub.grab_release()
    except tk.TclError: pass
    sub.destroy()
    try:
     if win.winfo_exists(): win.grab_set(); win.lift(); win.focus_force()
    except tk.TclError: pass

   def confirm_dirs():
    if for_tag:
     now_str = stamp(time.time())
     with connect() as c:
      c.execute('INSERT OR IGNORE INTO folder_specialty_catalog(project, tag, created) VALUES(?,?,?)', (self.project, for_tag, now_str))
      c.execute('DELETE FROM folder_tags WHERE project=? AND tag=?', (self.project, for_tag))
      c.executemany('INSERT OR IGNORE INTO folder_tags(project, path, tag, created) VALUES(?,?,?,?)', [(self.project, r_str, for_tag, now_str) for r_str in sorted(selected_set)])
     self.log_activity('تخصيص المجلد', f'تحديث مجلدات التخصص {for_tag} ({len(selected_set)} مجلد)')
     refresh_counts_map()
     sync_checks_from_folders()
     render_specialty_checkboxes()
     self.refresh_tag_filters()
     self.populate()
     if hasattr(self, '_is_miller_active') and self._is_miller_active():
      self._refresh_miller_columns()
     self.update_rail_selection()
    else:
     rel_paths.clear()
     for r_str in sorted(selected_set):
      if r_str in dir_map: rel_paths.append((dir_map[r_str], r_str))
     update_target_label()
     sync_checks_from_folders()
    close_sub()

   sub.protocol('WM_DELETE_WINDOW', close_sub)
   b_row = tk.Frame(sub, bg=BG_VOID); b_row.pack(fill='x', padx=14, pady=10)
   tk.Button(b_row, text='[✓ حفظ وتأكيد الاختيار]', command=confirm_dirs, bg=BG_HEADER, fg=ACCENT_MATRIX, activebackground=ACCENT_MATRIX, activeforeground=BG_VOID, relief='solid', borderwidth=1, font=(TERM_FONT, 9, 'bold'), padx=12, pady=5, cursor='hand2').pack(side='right')
   ttk.Button(b_row, text='[تحديد الكل]', command=lambda: (selected_set.update(dir_map.keys()), populate_dir_tree())).pack(side='right', padx=4)
   ttk.Button(b_row, text='[إلغاء الكل]', command=lambda: (selected_set.clear(), populate_dir_tree())).pack(side='right', padx=2)
   ttk.Button(b_row, text='[إغلاق]', command=close_sub).pack(side='left')
   
   sub.update_idletasks()
   bx = win.winfo_rootx() + (win.winfo_width() - 480) // 2
   by = win.winfo_rooty() + (win.winfo_height() - 440) // 2
   sub.geometry(f'480x440+{max(0, bx)}+{max(0, by)}')
   try: sub.grab_set(); filter_entry.focus_set()
   except tk.TclError: pass

  tk.Label(win, text='ضع علامة صح أمام التخصصات لربط المجلد بها (أو اضغط «اختر مجلدات لهذا التخصص» لتعيين عدة مجلدات):', bg=BG_VOID, fg=FG_MUTED, font=(TERM_FONT, 9), justify='right', wraplength=480).pack(anchor='e', padx=16, pady=(2, 2))

  box_frame = tk.Frame(win, bg=BG_PANEL, highlightbackground=BORDER_DIM, highlightthickness=1, height=210, width=490)
  box_frame.pack(fill='both', expand=True, padx=16, pady=4)
  box_frame.pack_propagate(False)
  
  spec_canvas = tk.Canvas(box_frame, bg=BG_PANEL, highlightthickness=0)
  spec_scroll = ttk.Scrollbar(box_frame, orient='vertical', command=spec_canvas.yview)
  spec_inner = tk.Frame(spec_canvas, bg=BG_PANEL)
  spec_scroll.pack(side='left', fill='y')
  spec_canvas.pack(side='right', fill='both', expand=True)
  spec_canvas.configure(yscrollcommand=spec_scroll.set)
  spec_win = spec_canvas.create_window((0, 0), window=spec_inner, anchor='nw')
  spec_inner.bind('<Configure>', lambda e: spec_canvas.configure(scrollregion=spec_canvas.bbox('all')))
  spec_canvas.bind('<Configure>', lambda e: spec_canvas.itemconfig(spec_win, width=e.width))

  def render_specialty_checkboxes():
   for w in spec_inner.winfo_children(): w.destroy()
   if not known:
    tk.Label(spec_inner, text='لا توجد تخصصات بعد. اكتب اسم التخصص بالأسفل واضغط إضافة.', bg=BG_PANEL, fg=FG_MUTED, font=(TERM_FONT, 9)).pack(pady=30)
    return
   for tag in known:
    if tag not in check_vars:
     check_vars[tag] = tk.BooleanVar(value=(tag in initial_selected))
    row_f = tk.Frame(spec_inner, bg=BG_HEADER, highlightbackground=BORDER_DIM, highlightthickness=1)
    row_f.pack(fill='x', padx=6, pady=3)
    
    tk.Button(row_f, text='[× حذف]', command=lambda t=tag: delete_single_specialty(t), bg=BG_PANEL, fg=ACCENT_DANGER, activebackground=BG_HOVER, relief='solid', borderwidth=1, font=(TERM_FONT, 8), padx=6, cursor='hand2').pack(side='left', padx=4, pady=3)
    tk.Button(row_f, text='[📁 اختر مجلدات لهذا التخصص...]', command=lambda t=tag: open_folder_picker_modal(for_tag=t), bg=BG_PANEL, fg=ACCENT_CYAN, activebackground=BG_SELECTED, relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'), padx=8, cursor='hand2').pack(side='left', padx=4, pady=3)
    
    cb = tk.Checkbutton(row_f, text=tag, variable=check_vars[tag], bg=BG_HEADER, activebackground=BG_HEADER, selectcolor=BG_VOID, fg=ACCENT_MATRIX, font=(TERM_FONT, 10, 'bold'), anchor='e', cursor='hand2')
    cb.pack(side='right', padx=6, pady=3)
    
    cnt = counts_by_tag.get(tag, 0)
    tk.Label(row_f, text=f'({cnt} مجلد)', bg=BG_HEADER, fg=FG_MUTED, font=(TERM_FONT, 8)).pack(side='right', padx=2)

  def delete_single_specialty(tag):
   if not messagebox.askyesno('حذف التخصص نهائيًا', f'سيتم حذف التخصص «{tag}» من القائمة الجانبية للمشروع ومن كل المجلدات المرتبطة به. متابعة؟', parent=win):
    return
   with connect() as c:
    c.execute('DELETE FROM folder_specialty_catalog WHERE project=? AND tag=?', (self.project, tag))
    c.execute('DELETE FROM folder_tags WHERE project=? AND tag=?', (self.project, tag))
   self.log_activity('حذف تخصص', f'حذف التخصص {tag} من المشروع')
   if tag in known: known.remove(tag)
   check_vars.pop(tag, None)
   refresh_counts_map()
   render_specialty_checkboxes()
   if self.view_mode == 'specialty' and getattr(self, 'specialty_filter', '') == tag:
    self.show_files_collection()
   else:
    self.refresh_tag_filters(); self.populate(); self.update_rail_selection()
    if hasattr(self, '_is_miller_active') and self._is_miller_active():
     self._refresh_miller_columns()

  render_specialty_checkboxes()

  row = tk.Frame(win, bg=BG_VOID); row.pack(fill='x', padx=16, pady=(6, 2))
  value = tk.StringVar(); entry = ttk.Entry(row, textvariable=value, justify='right', font=(TERM_FONT, 10)); entry.pack(side='right', fill='x', expand=True)

  def add_specialty(_=None):
   new_items = ['#' + x.strip().lstrip('#') for x in value.get().replace(',', ' ').replace('،', ' ').split() if x.strip()]
   if not new_items: return
   now_str = stamp(time.time())
   with connect() as c:
    for tag in new_items:
     c.execute('INSERT OR IGNORE INTO folder_specialty_catalog(project, tag, created) VALUES(?,?,?)', (self.project, tag, now_str))
   for tag in new_items:
    if tag not in known:
     known.append(tag)
    check_vars[tag] = tk.BooleanVar(value=True)
   value.set('')
   render_specialty_checkboxes()
   self.refresh_specialty_nav()

  entry.bind('<Return>', add_specialty)
  tk.Button(row, text='[＋ إضافة تخصص جديد]', command=add_specialty, bg=BG_HEADER, fg=ACCENT_MATRIX, relief='solid', borderwidth=1, font=(TERM_FONT, 9, 'bold'), padx=10, pady=4, cursor='hand2').pack(side='left', padx=(6, 0))

  buttons = tk.Frame(win, bg=BG_VOID); buttons.pack(fill='x', padx=16, pady=(12, 14))
  def save():
   if value.get().strip(): add_specialty()
   chosen = {t for t, v in check_vars.items() if v.get()}
   if chosen and not rel_paths:
    if messagebox.askyesno('اختر مجلدًا أولاً', 'لقد قمت بتحديد تخصصات ولكن لم تختر أي مجلد لربطه بها!\n\nهل تريد اختيار مجلد من المشروع الآن لوضعه في هذا التخصص؟', parent=win):
     open_folder_picker_modal(for_tag=None)
    return
   now_str = stamp(time.time())
   logs_to_write = []
   with connect() as c:
    c.executemany('INSERT OR IGNORE INTO folder_specialty_catalog(project, tag, created) VALUES(?,?,?)', [(self.project, t, now_str) for t in known])
    for d, rel in rel_paths:
     c.execute('DELETE FROM folder_tags WHERE project=? AND path=?', (self.project, rel))
     c.executemany('INSERT OR IGNORE INTO folder_tags(project, path, tag, created) VALUES(?,?,?,?)', [(self.project, rel, t, now_str) for t in chosen])
     prev = old_by_rel.get(rel, set())
     added = chosen - prev; removed = prev - chosen
     if added: logs_to_write.append(('تخصيص المجلد', f'إضافة تخصصات للمجلد «{d.name}»: ' + ', '.join(sorted(added)), d))
     if removed: logs_to_write.append(('تخصيص المجلد', f'إزالة تخصصات من المجلد «{d.name}»: ' + ', '.join(sorted(removed)), d))
   for act, det, p_log in logs_to_write:
    self.log_activity(act, det, path=p_log)
   self.refresh_tag_filters(); self.populate(); self.update_rail_selection()
   if hasattr(self, '_is_miller_active') and self._is_miller_active():
    self._refresh_miller_columns()
   win.destroy()

  tk.Button(buttons, text='[✓ حفظ ربط المجلد بالتخصصات المحددة]', command=save, bg=BG_HEADER, fg=ACCENT_MATRIX, activebackground=ACCENT_MATRIX, activeforeground=BG_VOID, relief='solid', borderwidth=1, font=(TERM_FONT, 9, 'bold'), padx=14, pady=6, cursor='hand2').pack(side='right')
  ttk.Button(buttons, text='[إغلاق]', command=win.destroy).pack(side='left')
  win.update_idletasks()
  bx = self.winfo_rootx() + (self.winfo_width() - win.winfo_reqwidth()) // 2
  by = self.winfo_rooty() + (self.winfo_height() - win.winfo_reqheight()) // 2
  win.geometry(f'+{max(0, bx)}+{max(0, by)}')
  try: win.grab_set(); entry.focus_set()
  except tk.TclError: pass

 def edit_tags(self):
  paths = [p for p in self.selected_paths() if p.is_file() or p.is_dir()]
  if not paths:
   return messagebox.showinfo('اختيار عنصر', 'حدد ملفًا أو مجلدًا واحدًا على الأقل.')
  keys = [str(p.resolve()) for p in paths]
  known, counts = self._project_tag_stats()
  with connect() as c:
   old_by_path = {key: {r[0] for r in c.execute('select tag from tags where lower(path)=lower(?)', (key,)).fetchall()} for key in keys}
   old = set().union(*old_by_path.values()) if old_by_path else set()

  active_tags = set(old)
  all_catalog = sorted(set(known) | active_tags, key=str.casefold)

  win = tk.Toplevel(self)
  win._rasd_natural_layout = True
  win.title('وسوم العناصر')
  win.transient(self)
  win.resizable(False, False)
  win.configure(bg=BG_VOID)

  dirs_cnt = sum(1 for p in paths if p.is_dir())
  files_cnt = len(paths) - dirs_cnt
  if len(paths) == 1:
   target_lbl = f'{"📁" if dirs_cnt else "📄"} {paths[0].name}'
  else:
   target_lbl = f'{len(paths):,} عنصر ({dirs_cnt} مجلد، {files_cnt} ملف)'

  head = tk.Frame(win, bg=BG_HEADER, highlightbackground=BORDER_DIM, highlightthickness=1)
  head.pack(fill='x', padx=14, pady=(14, 8))
  tk.Label(head, text=f'🏷 وسوم: {target_lbl}', bg=BG_HEADER, fg=ACCENT_MATRIX, font=(TERM_FONT, 11, 'bold'), anchor='e').pack(fill='x', padx=12, pady=(8, 2))
  tk.Label(head, text='اضغط على أي وسم لتفعيله أو إلغائه، أو اكتب وسمًا جديدًا واضغط Enter لإضافته فورًا.', bg=BG_HEADER, fg=FG_MUTED, font=(TERM_FONT, 9), anchor='e').pack(fill='x', padx=12, pady=(0, 8))

  # شريط إضافة وسم جديد أو فلترة الوسوم الموجودة
  add_row = tk.Frame(win, bg=BG_VOID)
  add_row._rasd_natural_order = True
  add_row.pack(fill='x', padx=14, pady=(0, 8))
  query_var = tk.StringVar()
  new_entry = tk.Entry(add_row, textvariable=query_var, bg=BG_PANEL, fg=FG_PRIMARY, insertbackground=ACCENT_MATRIX, relief='solid', borderwidth=1, font=(TERM_FONT, 10), justify='right')
  new_entry.pack(side='left', fill='x', expand=True, ipady=4)

  # الوسوم المفعّلة حاليًا
  tk.Label(win, text='الوسوم المطبّقة حاليًا:', bg=BG_VOID, fg=ACCENT_CYAN, font=(TERM_FONT, 9, 'bold'), anchor='e').pack(fill='x', padx=16, pady=(2, 3))
  active_box = tk.Frame(win, bg=BG_PANEL, highlightbackground=BORDER_DIM, highlightthickness=1)
  active_box.pack(fill='x', padx=14, pady=(0, 8))

  # وسوم المشروع القابلة للنقر
  tk.Label(win, text='وسوم المشروع (اضغط للاختيار أو الإلغاء):', bg=BG_VOID, fg=FG_MUTED, font=(TERM_FONT, 9, 'bold'), anchor='e').pack(fill='x', padx=16, pady=(2, 3))
  pool_box = tk.Frame(win, bg=BG_PANEL, highlightbackground=BORDER_DIM, highlightthickness=1)
  pool_box.pack(fill='both', expand=True, padx=14, pady=(0, 10))
  pool_cv = tk.Canvas(pool_box, bg=BG_PANEL, highlightthickness=0, borderwidth=0, height=165)
  pool_cv._no_global_scroll = True
  pool_ybar = ttk.Scrollbar(pool_box, orient='vertical', command=pool_cv.yview)
  pool_cv.configure(yscrollcommand=pool_ybar.set)
  pool_cv.pack(side='left', fill='both', expand=True)
  pool_ybar.pack(side='right', fill='y')
  pool_inner = tk.Frame(pool_cv, bg=BG_PANEL)
  pool_win_id = pool_cv.create_window((0, 0), window=pool_inner, anchor='nw')
  pool_inner.bind('<Configure>', lambda _e: pool_cv.configure(scrollregion=pool_cv.bbox('all')) if pool_cv.winfo_exists() else None)
  pool_cv.bind('<Configure>', lambda e: pool_cv.itemconfigure(pool_win_id, width=e.width))
  pool_cv.bind('<MouseWheel>', lambda e: (pool_cv.yview_scroll(-1 if e.delta > 0 else 1, 'units'), 'break')[1])

  def _pack_wrapping_pills(parent, items, builder, max_w=486):
   for w in list(parent.winfo_children()):
    w.destroy()
   row = tk.Frame(parent, bg=BG_PANEL)
   row._rasd_natural_order = True
   row.pack(fill='x', padx=6, pady=4)
   used_w = 0
   for item in items:
    btn = builder(row, item)
    btn.update_idletasks()
    bw = btn.winfo_reqwidth() + 6
    if used_w > 0 and used_w + bw > max_w:
     row = tk.Frame(parent, bg=BG_PANEL)
     row._rasd_natural_order = True
     row.pack(fill='x', padx=6, pady=3)
     btn.pack_forget()
     btn = builder(row, item)
     used_w = 0
    btn.pack(side='right', padx=3, pady=2)
    used_w += bw

  def render_pills():
   q = query_var.get().strip().lstrip('#').casefold()
   if active_tags:
    _pack_wrapping_pills(
     active_box,
     sorted(active_tags, key=str.casefold),
     lambda parent, t: tk.Button(
      parent, text=f'{t}  ×', command=lambda tg=t: (active_tags.discard(tg), render_pills()),
      bg=BG_SELECTED, fg=ACCENT_MATRIX, activebackground=BG_HOVER, activeforeground=ACCENT_DANGER,
      relief='solid', borderwidth=1, font=(TERM_FONT, 9, 'bold'), padx=9, pady=3, cursor='hand2',
     ),
    )
   else:
    for w in list(active_box.winfo_children()):
     w.destroy()
    tk.Label(active_box, text='لا توجد وسوم محددة حاليًا', bg=BG_PANEL, fg=FG_MUTED, font=(TERM_FONT, 9), pady=10).pack()

   filtered = [t for t in all_catalog if not q or q in t.lstrip('#').casefold()]
   if filtered:
    def _build_pool_btn(parent, t):
     is_on = t in active_tags
     cnt = counts.get(t, 0)
     lbl = f'✓ {t}' + (f' ({cnt})' if cnt else '')
     return tk.Button(
      parent, text=lbl,
      command=lambda tg=t: (active_tags.remove(tg) if tg in active_tags else active_tags.add(tg), render_pills()),
      bg=BG_SELECTED if is_on else BG_VOID,
      fg=ACCENT_MATRIX if is_on else FG_PRIMARY,
      activebackground=BG_SELECTED, activeforeground=ACCENT_MATRIX,
      relief='solid', borderwidth=1, font=(TERM_FONT, 9, 'bold' if is_on else 'normal'),
      padx=9, pady=3, cursor='hand2',
     )
    _pack_wrapping_pills(pool_inner, filtered, _build_pool_btn)
   else:
    for w in list(pool_inner.winfo_children()):
     w.destroy()
    tk.Label(pool_inner, text='اضغط Enter أو «＋ إضافة» لإنشاء هذا الوسم وإضافته فورًا', bg=BG_PANEL, fg=ACCENT_CYAN, font=(TERM_FONT, 9), pady=24).pack()

  def add_from_entry(_e=None):
   new_items = ['#' + x.strip().lstrip('#') for x in query_var.get().replace(',', ' ').replace('،', ' ').split() if x.strip()]
   if not new_items:
    return
   for t in new_items:
    active_tags.add(t)
    if t not in all_catalog:
     all_catalog.append(t)
   all_catalog.sort(key=str.casefold)
   query_var.set('')
   render_pills()

  query_var.trace_add('write', lambda *_: render_pills())
  new_entry.bind('<Return>', lambda e: (add_from_entry(), 'break')[1])

  tk.Button(
   add_row, text='＋ إضافة', command=add_from_entry,
   bg=BG_HEADER, fg=ACCENT_MATRIX, activebackground=ACCENT_MATRIX, activeforeground=BG_VOID,
   relief='solid', borderwidth=1, font=(TERM_FONT, 9, 'bold'), padx=12, pady=4, cursor='hand2',
  ).pack(side='left', padx=(6, 0))

  buttons = tk.Frame(win, bg=BG_VOID)
  buttons._rasd_natural_order = True
  buttons.pack(fill='x', padx=14, pady=(0, 14))

  def save():
   # لو المستخدم كتب وسمًا ولم يضغط Enter نضيفه تلقائيًا عند الحفظ
   pending = ['#' + x.strip().lstrip('#') for x in query_var.get().replace(',', ' ').replace('،', ' ').split() if x.strip()]
   selected = set(active_tags) | set(pending)
   changes = []
   with connect() as c:
    for key in keys:
     c.execute('delete from tags where lower(path)=lower(?)', (key,))
     c.executemany('insert or ignore into tags(path,tag) values(?,?)', [(key, t) for t in selected])
    c.executemany('insert or ignore into file_tag_catalog(project,tag,created) values(?,?,?)', [(self.project, t, stamp(time.time())) for t in selected])
    for p, key in zip(paths, keys):
     previous = old_by_path.get(key, set())
     added = selected - previous
     removed = previous - selected
     if added or removed:
      details = f'«{p.name}»'
      if added:
       details += ' · إضافة: ' + ', '.join(sorted(added))
      if removed:
       details += ' · إزالة: ' + ', '.join(sorted(removed))
      changes.append((p, details))
   for p, details in changes:
    self.log_activity('تعديل هاشتاجات الملف', details, path=p)
   self.refresh_tag_filters()
   self.populate()
   if hasattr(self, '_is_miller_active') and self._is_miller_active():
    self._refresh_miller_columns()
   if hasattr(self, 'search_page') and self.search_page.winfo_exists() and self.search_page.winfo_ismapped():
    self.refresh_search_cache()
    self.render_search_results()
   win.destroy()

  tk.Button(buttons, text='مسح الكل', command=lambda: (active_tags.clear(), render_pills()), bg=BG_PANEL, fg=ACCENT_DANGER, activebackground=BG_HOVER, relief='solid', borderwidth=1, font=(TERM_FONT, 9, 'bold'), padx=10, pady=5, cursor='hand2').pack(side='left')
  tk.Button(buttons, text='حفظ الوسوم', command=save, bg=BG_HEADER, fg=ACCENT_MATRIX, activebackground=ACCENT_MATRIX, activeforeground=BG_VOID, relief='solid', borderwidth=1, font=(TERM_FONT, 9, 'bold'), padx=16, pady=5, cursor='hand2').pack(side='right')
  tk.Button(buttons, text='إلغاء', command=win.destroy, bg=BG_PANEL, fg=FG_MUTED, activebackground=BG_HOVER, relief='solid', borderwidth=1, font=(TERM_FONT, 9), padx=12, pady=5, cursor='hand2').pack(side='right', padx=6)

  win.bind('<Control-Return>', lambda _e: (save(), 'break')[1])
  win.bind('<Escape>', lambda _e: win.destroy())
  self._center_dialog(win, 540, 500)
  render_pills()
  win.grab_set()
  new_entry.focus_set()

 def copy_selected_paths(self,tree=None):
  paths=self.selected_paths(tree)
  if not paths:return
  self.clipboard_clear();self.clipboard_append('\n'.join(str(p) for p in paths))
  if hasattr(self,'status'):self.status.set(f'تم نسخ مسارات {len(paths):,} ملف')

 def selected_paths(self,tree=None):
  file_tree=getattr(self,'file_tree',None)
  if tree is None:
   if hasattr(self,'search_page') and self.search_page.winfo_exists() and self.search_page.winfo_ismapped() and self.search_nb.tabs():
    tree=self.search_views.get(self.search_nb.tab(self.search_nb.select(),'text'),file_tree)
   elif hasattr(self,'_is_miller_active') and self._is_miller_active():
    mv=getattr(self,'miller_view',None)
    if mv is not None and mv.winfo_exists() and hasattr(mv,'get_selected_paths'):
     miller_paths=mv.get_selected_paths()
     if miller_paths:
      return miller_paths
    tree=file_tree
   else:
    tree=file_tree
  elif tree is file_tree and hasattr(self,'_is_miller_active') and self._is_miller_active():
   mv=getattr(self,'miller_view',None)
   if mv is not None and mv.winfo_exists() and hasattr(mv,'get_selected_paths'):
    miller_paths=mv.get_selected_paths()
    if miller_paths:
     return miller_paths
  return [Path(p) for p in (tree.selection() if tree and tree.winfo_exists() else ()) if not str(p).startswith('activity:')]

 def clear_selected_tags(self,tree):
  paths=[p for p in self.selected_paths(tree) if p.is_file() or p.is_dir()]
  if not paths:return
  count=len(paths)
  if count>1 and not messagebox.askyesno('مسح الوسوم',f'مسح كل الوسوم من {count} عناصر محددة؟',parent=self):return
  with connect() as c:
   old={str(p.resolve()):[r[0] for r in c.execute('select tag from tags where lower(path)=lower(?)',(str(p.resolve()),))] for p in paths}
   c.executemany('delete from tags where lower(path)=lower(?)',[(str(p.resolve()),) for p in paths])
  changed=[p for p in paths if old.get(str(p.resolve()))]
  if changed:self.log_activity('مسح هاشتاجات الملف',f'مسح الوسوم من {len(changed):,} عنصر · '+', '.join(p.name for p in changed),path=changed[0] if len(changed)==1 else None)
  self.refresh_tag_filters()
  if hasattr(self,'search_page') and self.search_page.winfo_exists() and self.search_page.winfo_ismapped():
   with connect() as c:self.search_cache=c.execute(FILE_ROWS_SQL,(self.project,)).fetchall()
   self.render_search_results()
  self.populate()
  if hasattr(self,'_is_miller_active') and self._is_miller_active():
   self._refresh_miller_columns()

 def remove_tag_from_file(self,path,tag):
  path=Path(path)
  key=str(path.resolve())
  with connect() as c:
   if not c.execute('select 1 from tags where lower(path)=lower(?) and tag=?',(key,tag)).fetchone():return
   c.execute('delete from tags where lower(path)=lower(?) and tag=?',(key,tag))
  self.log_activity('حذف هاشتاج الملف',f'حذف «{tag}» من {path.name}',path=path)
  self.refresh_tag_filters()
  if hasattr(self,'search_page') and self.search_page.winfo_exists() and self.search_page.winfo_ismapped():
   with connect() as c:self.search_cache=c.execute(FILE_ROWS_SQL,(self.project,)).fetchall()
   self.render_search_results()
  self.populate()
  if hasattr(self,'_is_miller_active') and self._is_miller_active():
   self._refresh_miller_columns()
