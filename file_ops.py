# Rasd - حذف/نسخ المسارات، القائمة اليمنى الداكنة، التنقل الذكي، وإزالة من التخصص
from common import *
from update_utils import *
from storage import *
import shutil
import uuid
import threading
import time
import print_engine as pe

class FileOpsMixin:
 def copy_files_to_clipboard(self, tree=None, is_cut=False, explicit_paths=None):
  if explicit_paths is not None:
   raw = [Path(p) for p in explicit_paths if p]
  else:
   raw = self.selected_paths(tree)
  paths = [p.resolve() for p in raw if p.exists()]
  if not paths: return
  self.app_clipboard = {'action': 'cut' if is_cut else 'copy', 'paths': paths}
  if hasattr(self, 'status'):
   self.status.set(f"[CLIPBOARD] تم {'قص' if is_cut else 'نسخ'} {len(paths):,} عنصر. جاهز للصق.")

 def paste_files(self):
  clip = getattr(self, 'app_clipboard', None)
  if not clip or not clip['paths']: return
  
  target_dir = self.current
  if not target_dir or not target_dir.is_dir(): return
  
  action = clip['action']
  paths = clip['paths']
  
  self.status.set("[PASTING...] جارٍ اللصق...")
  self.update_idletasks()
  
  def _paste_worker():
   now_str = stamp(time.time())
   for p in paths:
    if not p.exists(): continue
    target_path = target_dir / p.name
    
    counter = 1
    while target_path.exists():
     target_path = target_dir / f"{p.stem}_{counter}{p.suffix}"
     counter += 1
     
    try:
     if action == 'cut': shutil.move(str(p), str(target_path))
     else:
      if p.is_dir(): shutil.copytree(str(p), str(target_path))
      else: shutil.copy2(str(p), str(target_path))
      
     with connect() as c:
      c.execute("INSERT INTO activity_log(project,action,details,path,occurred_at) VALUES(?,?,?,?,?)", (self.project, f"{'نقل' if action == 'cut' else 'نسخ'} ملف", f"إلى: {target_path.name}", str(target_path), now_str))
    except Exception as e:
     self.after(0, lambda err=e, name=p.name: messagebox.showerror("خطأ في اللصق", f"تعذر لصق {name}\n{err}", parent=self))
   
   if action == 'cut': self.app_clipboard = None
   def _after_paste():
    if hasattr(self, '_refresh_miller_columns'):
     self._refresh_miller_columns()
    self.rescan()
   self.after(0, _after_paste)

  threading.Thread(target=_paste_worker, daemon=True).start()

 def remove_selected_from_current_specialty(self, tree=None):
  spec_tag = getattr(self, 'specialty_filter', None)
  if getattr(self, 'view_mode', '') != 'specialty' or not spec_tag:
   return
  selected_dirs = [p.resolve() for p in self.selected_paths(tree) if p.is_dir()]
  if not selected_dirs:
   return messagebox.showinfo('التخصصات', 'حدد مجلداً أو أكثر أولاً لإزالته من هذا التخصص.', parent=self)
  
  rels = []
  for d in selected_dirs:
   try:
    rel = d.relative_to(self.root.resolve()).as_posix()
    if rel and rel != '.':
     rels.append((d, rel))
   except ValueError:
    continue
  if not rels:
   return

  with connect() as c:
   for _, rel in rels:
    c.execute('DELETE FROM folder_tags WHERE project=? AND path=? AND tag=?', (self.project, rel, spec_tag))
  
  for d, _ in rels:
   self.log_activity('تخصيص المجلد', f'إزالة المجلد «{d.name}» من التخصص {spec_tag}', path=d)
  
  if hasattr(self, 'status'):
   self.status.set(f'تمت إزالة {len(rels):,} مجلد من التخصص {spec_tag}')
  self.refresh_tag_filters()
  self.populate()
  self.update_rail_selection()

 def delete_selected_paths(self, tree=None, explicit_paths=None, miller_col_idx=None):
  if explicit_paths is not None:
   raw_paths = [Path(p) for p in explicit_paths if p]
  else:
   raw_paths = self.selected_paths(tree)
  paths = [p.resolve() for p in raw_paths if p.exists()]
  if not paths: return
  root = self.root.resolve()
  safe = []
  for path in paths:
   try: path.relative_to(root)
   except ValueError: continue
   if path != root and path not in safe: safe.append(path)
  
  if not safe: return messagebox.showwarning('الحذف غير متاح', 'لا يمكن حذف ملفات خارج مجلد المشروع أو حذف مجلد المشروع نفسه.', parent=self)
  
  if not messagebox.askyesno('سلة المهملات', f'هل تريد نقل {len(safe):,} عنصر إلى سلة المهملات الداخلية للمشروع؟\n\n(يمكنك استرجاعهم لاحقاً من قسم سلة المهملات)', icon='warning', parent=self): return
  
  self.status.set("جارٍ نقل العناصر إلى السلة...")
  
  if hasattr(self, 'hide_excel_preview'): self.hide_excel_preview()
  if hasattr(self, 'preview_image'): self.preview_image.delete('all')
  if getattr(self, 'preview_future', None) and not self.preview_future.done():
   self.preview_future.cancel()

  bin_root = app_cache_dir('.recycle_bin')
  bin_dir = bin_root / self.project
  bin_dir.mkdir(parents=True, exist_ok=True)
  if os.name == 'nt':
   try:
    import ctypes
    ctypes.windll.kernel32.SetFileAttributesW(str(bin_root), 2)
   except: pass

  def _delete_worker():
   time.sleep(0.3)
   now_str = stamp(time.time())
   deleted_count = 0
   errors = []
   
   db_records = []
   activities = []
   for p in safe:
    unique_name = f"{uuid.uuid4().hex[:8]}_{p.name}"
    bin_path = bin_dir / unique_name
    try:
     shutil.move(str(p), str(bin_path))
     db_records.append({'orig': str(p), 'bin': str(bin_path)})
     activities.append((self.project, "حذف إلى السلة", f"تم نقل {p.name} إلى السلة.", str(p), now_str))
     deleted_count += 1
    except Exception as e:
     errors.append(f"{p.name}: {str(e)[:50]}")
   
   if db_records:
    for attempt in range(5):
     try:
      with connect() as c:
       for r in db_records:
        c.execute("INSERT INTO recycle_bin(project, original_path, bin_path, deleted_at) VALUES(?,?,?,?)", (self.project, r['orig'], r['bin'], now_str))
        c.execute('DELETE FROM tags WHERE path=?', (r['orig'],))
        c.execute('DELETE FROM files WHERE path=?', (r['orig'],))
        c.execute('DELETE FROM favorites WHERE path=?', (r['orig'],))
        c.execute('DELETE FROM file_links WHERE path1=? OR path2=?', (r['orig'], r['orig']))
       c.executemany("INSERT INTO activity_log(project,action,details,path,occurred_at) VALUES(?,?,?,?,?)", activities)
      break
     except sqlite3.OperationalError as db_err:
      if 'locked' in str(db_err).lower(): time.sleep(0.5)
      else: raise db_err
   
   def _update_ui():
    if errors:
     msg = "\n".join(errors[:4])
     if len(errors) > 4: msg += f"\n... و {len(errors)-4} أخطاء أخرى."
     messagebox.showerror('خطأ في الحذف', f'تعذر حذف بعض الملفات، ربما تكون مفتوحة في برنامج آخر:\n{msg}', parent=self)
    self.status.set(f"تم نقل {deleted_count} عنصر إلى السلة.")
    if miller_col_idx is not None and deleted_count > 0 and getattr(self, 'miller_view', None) is not None:
     try:
      if self.miller_view.winfo_exists():
       self.miller_view.handle_entry_deleted(miller_col_idx, safe[0])
     except Exception:
      pass
    self.rescan()

   self.after(0, _update_ui)
  
  threading.Thread(target=_delete_worker, daemon=True).start()

 def restore_recycled_files(self, bin_paths):
  if not bin_paths: return
  self.status.set("جارٍ استرجاع الملفات...")
  
  def _restore_worker():
   time.sleep(0.1)
   errors = []
   restored = 0
   now_str = stamp(time.time())
   
   records_to_restore = []
   with connect() as c:
    for b_path in bin_paths:
     r = c.execute("SELECT * FROM recycle_bin WHERE bin_path=?", (str(b_path),)).fetchone()
     if r: records_to_restore.append(dict(r))
     
   success_ids = []
   activities = []
   for rec in records_to_restore:
    orig = Path(rec['original_path'])
    b_path = Path(rec['bin_path'])
    try:
     if b_path.exists():
      orig.parent.mkdir(parents=True, exist_ok=True)
      shutil.move(str(b_path), str(orig))
     success_ids.append(rec['id'])
     activities.append((self.project, "استرجاع ملف", f"تم استرجاع {orig.name} لمكانه الأصلي", str(orig), now_str))
     restored += 1
    except Exception as e:
     errors.append(f"{orig.name}: {str(e)[:50]}")
     
   if success_ids:
    for attempt in range(5):
     try:
      with connect() as c:
       c.executemany("DELETE FROM recycle_bin WHERE id=?", [(i,) for i in success_ids])
       c.executemany("INSERT INTO activity_log(project,action,details,path,occurred_at) VALUES(?,?,?,?,?)", activities)
      break
     except sqlite3.OperationalError as db_err:
      if 'locked' in str(db_err).lower(): time.sleep(0.5)
      else: raise db_err
       
   def _update_ui():
    if errors:
     msg = "\n".join(errors[:4])
     messagebox.showerror('خطأ', f'تعذر استرجاع بعض الملفات:\n{msg}', parent=self)
    self.status.set(f"تم استرجاع {restored} ملفات.")
    self.show_collection('recycle_bin')
    self.rescan()
    
   self.after(0, _update_ui)

  threading.Thread(target=_restore_worker, daemon=True).start()

 def empty_recycle_bin(self, specific_paths=None):
  msg = f"حذف {len(specific_paths)} عنصر نهائياً؟" if specific_paths else "هل تريد إفراغ سلة المهملات بالكامل لهذا المشروع؟\n\n(لا يمكن التراجع عن هذا الإجراء)"
  if not messagebox.askyesno('تفريغ السلة', msg, parent=self): return
  
  self.status.set("جارٍ الحذف النهائي...")
  
  def _empty_worker():
   time.sleep(0.1)
   now_str = stamp(time.time())
   logs = []
   
   if specific_paths:
    for b_path in specific_paths:
     try:
      p = Path(b_path)
      if p.is_dir(): shutil.rmtree(str(p))
      else: p.unlink(missing_ok=True)
      logs.append((self.project, "تفريغ السلة", f"تم الحذف النهائي لـ {p.name}", str(p), now_str))
     except: pass
   else:
    bin_dir = app_cache_dir('.recycle_bin') / self.project
    if bin_dir.exists(): shutil.rmtree(str(bin_dir), ignore_errors=True)
    logs.append((self.project, "تفريغ السلة", "تم تفريغ سلة المهملات بالكامل من المجلد المؤقت", "", now_str))
      
   for attempt in range(5):
    try:
     with connect() as c:
      if specific_paths:
       c.executemany("DELETE FROM recycle_bin WHERE bin_path=?", [(str(b_path),) for b_path in specific_paths])
      else:
       c.execute("DELETE FROM recycle_bin WHERE project=?", (self.project,))
      
      if logs:
       c.executemany("INSERT INTO activity_log(project,action,details,path,occurred_at) VALUES(?,?,?,?,?)", logs)
     break
    except sqlite3.OperationalError as db_err:
     if 'locked' in str(db_err).lower(): time.sleep(0.5)
     else: raise db_err
   
   def _update_ui():
    self.show_collection('recycle_bin')
    self.status.set("تم تفريغ الملفات بنجاح.")
    
   self.after(0, _update_ui)
   
  threading.Thread(target=_empty_worker, daemon=True).start()

 def context_menu(self, e, tree):
  row = tree.identify_row(e.y)
  if not row:
   menu = tk.Menu(self, tearoff=0, bg=BG_PANEL, fg=FG_PRIMARY, activebackground=BG_SELECTED, activeforeground=ACCENT_MATRIX, font=(TERM_FONT, 10))
   clip = getattr(self, 'app_clipboard', None)
   if clip and clip['paths'] and getattr(self, 'view_mode', 'files') == 'files':
    menu.add_command(label='📋 لصق (Paste)', command=self.paste_files)
   current_dir = getattr(self, 'current', None)
   can_create = (getattr(self, 'view_mode', 'files') == 'files'
                 and current_dir is not None and Path(current_dir).is_dir())
   if can_create:
    menu.add_separator()
    menu.add_command(label='📁 مجلد جديد', command=self.create_new_folder)
    menu.add_command(label='📄 إضافة ملف...', command=self.add_files_to_current)
   if getattr(self, 'view_mode', '') == 'recycle_bin':
    menu.add_command(label='🗑 تفريغ السلة بالكامل', command=self.empty_recycle_bin, foreground=ACCENT_DANGER)
   elif getattr(self, 'view_mode', '') == 'changes':
    menu.add_command(label='🗑 مسح كل أحداث السجل المعروض', command=self.clear_displayed_activity_log, foreground=ACCENT_DANGER)
   if menu.index('end') is not None:
    menu.tk_popup(e.x_root, e.y_root)
   return

  if row not in tree.selection():
   tree.selection_set(row)
   tree.focus(row)
   self.on_tree_selection(tree)
  
  event=getattr(self,'activity_rows',{}).get(str(row))
  if event:
   menu=tk.Menu(self,tearoff=0,bg=BG_PANEL,fg=FG_PRIMARY,activebackground=BG_SELECTED,activeforeground=ACCENT_MATRIX,font=(TERM_FONT, 10));target=Path(event['path']) if event['path'] else None
   if target and target.exists():menu.add_command(label='📂 فتح الملف أو المجلد المرتبط',command=lambda p=target:self.navigate_to(p) if p.is_dir() else self.open_file(p))
   menu.add_command(label='📋 نسخ تفاصيل الحدث',command=lambda d=event['details']:(self.clipboard_clear(),self.clipboard_append(d)))
   menu.add_separator()
   sel_events = [iid for iid in tree.selection() if str(iid).startswith('activity:')]
   lbl_del = f'🗑 مسح الأحداث المحددة ({len(sel_events)})' if len(sel_events) > 1 else '🗑 مسح هذا الحدث من السجل'
   menu.add_command(label=lbl_del, command=lambda: self.delete_selected_activity_logs(tree), foreground=ACCENT_DANGER)
   menu.add_command(label='🧹 مسح السجل المعروض بالكامل...', command=self.clear_displayed_activity_log, foreground=ACCENT_DANGER)
   menu.tk_popup(e.x_root,e.y_root);return

  if getattr(self, 'view_mode', '') == 'recycle_bin':
   menu = tk.Menu(self, tearoff=0, bg=BG_PANEL, fg=FG_PRIMARY, activebackground=BG_SELECTED, activeforeground=ACCENT_MATRIX, font=(TERM_FONT, 10))
   selected = self.selected_paths(tree)
   menu.add_command(label='↩️ استرجاع لمكانه الأصلي', command=lambda: self.restore_recycled_files(selected))
   menu.add_command(label='🗑 حذف نهائي', command=lambda: self.empty_recycle_bin(selected), foreground=ACCENT_DANGER)
   menu.tk_popup(e.x_root, e.y_root)
   return

  selected = self.selected_paths(tree)
  p = Path(row)
  files = [x for x in selected if x.is_file()]
  dirs = [x for x in selected if x.is_dir()]
  menu = tk.Menu(self, tearoff=0, bg=BG_PANEL, fg=FG_PRIMARY, activebackground=BG_SELECTED, activeforeground=ACCENT_MATRIX, font=(TERM_FONT, 10))
  
  if len(selected) == 1:
   if p.is_dir(): menu.add_command(label='📂 فتح المجلد', command=lambda: self.navigate_to(p))
   else: menu.add_command(label='📄 فتح الملف', command=lambda: self.open_file(p))
   menu.add_command(label='📁 فتح المسار في ويندوز', command=lambda fp=p: self.reveal_path_in_windows(fp))
   menu.add_command(label='✏️ إعادة تسمية (F2)', command=lambda: self.rename_selected_path(tree))
   menu.add_separator()

  if len(selected) == 1 and p.is_file():
   if p.suffix.lower() in ('.dwg', '.dxf') and hasattr(self, 'open_cad_viewer'):
    menu.add_command(label='📐 معاينة في عارض CAD التفاعلي', command=lambda fp=p: self.open_cad_viewer(fp))
   if p.suffix.lower() in ('.zip', '.rar', '.7z', '.tar', '.tgz', '.gz', '.bz2', '.xz') and hasattr(self, 'open_archive_viewer'):
    menu.add_command(label='📦 تصفح محتوى الأرشيف...', command=lambda fp=p: self.open_archive_viewer(fp))
   menu.add_command(label='🔗 إدارة ربط الملفات...', command=lambda: self.manage_file_links(p))
   if hasattr(self, 'show_relations_view'):
    menu.add_command(label='🕸 عرض في شجرة الملفات المرتبطة', command=lambda fp=p: self.show_relations_view(self.project, focus_file=fp))
   menu.add_separator()

  printable_files = [x for x in files if pe.is_printable_file(x)]
  if printable_files:
   print_lbl = (f'🖨 طباعة سريعة ({len(printable_files)} ملف)...'
                if len(printable_files) > 1 else '🖨 طباعة سريعة... (Ctrl+P)')
   menu.add_command(label=print_lbl, command=lambda pf=printable_files: self.open_quick_print(paths=pf))
   menu.add_separator()

  menu.add_command(label='✂️ قص (Cut)', command=lambda: self.copy_files_to_clipboard(tree, is_cut=True))
  menu.add_command(label='📑 نسخ (Copy)', command=lambda: self.copy_files_to_clipboard(tree, is_cut=False))
  
  clip = getattr(self, 'app_clipboard', None)
  if clip and clip['paths'] and len(selected) == 1 and p.is_dir():
   menu.add_command(label='📋 لصق داخل المجلد', command=lambda target=p: self._paste_into(target))
      
  menu.add_separator()
  
  fav_label = '[*] إزالة من المفضلة' if selected and all(self.is_favorite(x) for x in selected) else '[*] إضافة إلى المفضلة'
  menu.add_command(label=fav_label, command=lambda: self.toggle_favorite(selected))
  
  if dirs:
   menu.add_command(label=f'📁 تخصيص المجلد ({len(dirs)} مجلد)' if len(dirs)>1 else '📁 تخصيص المجلد', command=lambda: self.edit_folder_specialties(tree))
   if getattr(self, 'view_mode', '') == 'specialty' and getattr(self, 'specialty_filter', None):
    spec_t = self.specialty_filter
    rm_lbl = f'× إزالة من التخصص «{spec_t}» ({len(dirs)} مجلد)' if len(dirs)>1 else f'× إزالة من التخصص «{spec_t}»'
    menu.add_command(label=rm_lbl, command=lambda: self.remove_selected_from_current_specialty(tree), foreground=ACCENT_DANGER)

  tag_items = [p for p in selected if p.is_file() or p.is_dir()]
  if tag_items:
   if len(tag_items) == 1:
    key = str(tag_items[0].resolve())
    with connect() as c: current_tags = [r[0] for r in c.execute('select tag from tags where lower(path)=lower(?) order by tag', (key,)).fetchall()]
    tags_menu = tk.Menu(menu, tearoff=0, bg=BG_PANEL, fg=FG_PRIMARY, activebackground=BG_SELECTED, activeforeground=ACCENT_MATRIX, font=(TERM_FONT, 10))
    tags_menu.add_command(label='🏷 تعديل الوسوم...', command=self.edit_tags)
    if current_tags:
     tags_menu.add_separator()
     for tag in current_tags:
      tags_menu.add_command(label=f'× إزالة «{tag}»', command=lambda t=tag, path=tag_items[0]: self.remove_tag_from_file(path, t))
    tags_menu.add_separator()
    tags_menu.add_command(label='× مسح كل الوسوم', command=lambda: self.clear_selected_tags(tree), foreground=ACCENT_DANGER)
    menu.add_cascade(label='🏷 الوسوم', menu=tags_menu)
   else:
    menu.add_command(label=f'🏷 تعديل الوسوم ({len(tag_items)} عنصر)', command=self.edit_tags)
    menu.add_command(label=f'مسح كل الوسوم ({len(tag_items)} عنصر)', command=lambda: self.clear_selected_tags(tree))
   
  if selected and all(path.exists() for path in selected):
   menu.add_separator()
   menu.add_command(label=f'🗑 إرسال إلى سلة المحذوفات ({len(selected)})', command=lambda: self.delete_selected_paths(tree), foreground=ACCENT_DANGER)
      
  menu.tk_popup(e.x_root, e.y_root)

 def context_menu_for_path(self, e, path, is_dir=False, col_idx=0):
  """القائمة السياقية لأعمدة Miller Columns (تدعم المساحة الفارغة والملفات والمجلدات)."""
  menu = tk.Menu(self, tearoff=0, bg=BG_PANEL, fg=FG_PRIMARY, activebackground=BG_SELECTED, activeforeground=ACCENT_MATRIX, font=(TERM_FONT, 10))
  col_dir = None
  mv = getattr(self, 'miller_view', None)
  if mv is not None and 0 <= col_idx < len(getattr(mv, 'columns', [])):
   col_dir = mv.columns[col_idx].dir_path
  target_dir = col_dir or getattr(self, 'current', None)

  if path is None:
   clip = getattr(self, 'app_clipboard', None)
   if clip and clip['paths'] and target_dir and Path(target_dir).is_dir():
    menu.add_command(label='📋 لصق (Paste)', command=lambda td=target_dir: self._paste_into(td))
   if target_dir and Path(target_dir).is_dir():
    if menu.index('end') is not None:
     menu.add_separator()
    menu.add_command(label='📁 مجلد جديد', command=lambda td=target_dir: self.create_new_folder(target_dir=td))
    menu.add_command(label='📄 إضافة ملف...', command=lambda td=target_dir: self.add_files_to_current(target_dir=td))
   if menu.index('end') is not None:
    menu.tk_popup(e.x_root, e.y_root)
   return

  p = Path(path)
  if not p.exists():
   return
  is_dir = p.is_dir()

  if not is_dir:
   def _preview_now(fp=p):
    if mv is not None and mv.winfo_exists():
     mv.show_preview()
    if hasattr(self, 'preview_path'):
     self.preview_path(fp)
   menu.add_command(label='👁 معاينة (Preview)', command=_preview_now)
   menu.add_command(label='📄 فتح الملف', command=lambda fp=p: self.open_file(fp))
  else:
   menu.add_command(label='📂 فتح المجلد', command=lambda fp=p: mv.navigate_to(fp) if (mv is not None and mv.winfo_exists()) else self.navigate_to(fp))

  menu.add_command(label='📁 فتح المسار في ويندوز', command=lambda fp=p: self.reveal_path_in_windows(fp))
  menu.add_command(label='✏️ إعادة تسمية (F2)', command=lambda fp=p, ci=col_idx: self.rename_selected_path(explicit_path=fp, miller_col_idx=ci))
  menu.add_separator()

  if not is_dir:
   if p.suffix.lower() in ('.dwg', '.dxf') and hasattr(self, 'open_cad_viewer'):
    menu.add_command(label='📐 معاينة في عارض CAD التفاعلي', command=lambda fp=p: self.open_cad_viewer(fp))
   if p.suffix.lower() in ('.zip', '.rar', '.7z', '.tar', '.tgz', '.gz', '.bz2', '.xz') and hasattr(self, 'open_archive_viewer'):
    menu.add_command(label='📦 تصفح محتوى الأرشيف...', command=lambda fp=p: self.open_archive_viewer(fp))
   menu.add_command(label='🔗 إدارة ربط الملفات...', command=lambda fp=p: self.manage_file_links(fp))
   if hasattr(self, 'show_relations_view'):
    menu.add_command(label='🕸 عرض في شجرة الملفات المرتبطة', command=lambda fp=p: self.show_relations_view(self.project, focus_file=fp))
   menu.add_separator()
   if pe.is_printable_file(p):
    menu.add_command(label='🖨 طباعة سريعة... (Ctrl+P)', command=lambda fp=p: self.open_quick_print(paths=[fp]))
    menu.add_separator()

  menu.add_command(label='✂️ قص (Cut)', command=lambda fp=p: self.copy_files_to_clipboard(is_cut=True, explicit_paths=[fp]))
  menu.add_command(label='📑 نسخ (Copy)', command=lambda fp=p: self.copy_files_to_clipboard(is_cut=False, explicit_paths=[fp]))

  clip = getattr(self, 'app_clipboard', None)
  if clip and clip['paths'] and is_dir:
   menu.add_command(label='📋 لصق داخل المجلد', command=lambda target=p: self._paste_into(target))

  menu.add_separator()
  fav_label = '[*] إزالة من المفضلة' if self.is_favorite(p) else '[*] إضافة إلى المفضلة'
  def _toggle_fav_and_refresh(fp=p, ci=col_idx):
   self.toggle_favorite([fp])
   if mv is not None and mv.winfo_exists():
    mv.refresh_column(ci)
  menu.add_command(label=fav_label, command=_toggle_fav_and_refresh)

  if is_dir:
   menu.add_command(label='📁 تخصيص المجلد', command=lambda: self.edit_folder_specialties())
   menu.add_command(label='📁 مجلد جديد بداخل هذا المجلد', command=lambda td=p: self.create_new_folder(target_dir=td))

  key = str(p.resolve())
  with connect() as c:
   current_tags = [r[0] for r in c.execute('select tag from tags where lower(path)=lower(?) order by tag', (key,)).fetchall()]
  tags_menu = tk.Menu(menu, tearoff=0, bg=BG_PANEL, fg=FG_PRIMARY, activebackground=BG_SELECTED, activeforeground=ACCENT_MATRIX, font=(TERM_FONT, 10))
  tags_menu.add_command(label='🏷 تعديل الوسوم...', command=lambda fp=p: self._edit_tags_for_path(fp))
  if current_tags:
   tags_menu.add_separator()
   for tag in current_tags:
    def _rm_tag(t=tag, fp=p, ci=col_idx):
     self.remove_tag_from_file(fp, t)
     if mv is not None and mv.winfo_exists():
      mv.refresh_column(ci)
    tags_menu.add_command(label=f'× إزالة «{tag}»', command=_rm_tag)
  menu.add_cascade(label='🏷 الوسوم', menu=tags_menu)

  menu.add_separator()
  menu.add_command(
   label='🗑 إرسال إلى سلة المحذوفات',
   command=lambda fp=p, ci=col_idx: self.delete_selected_paths(explicit_paths=[fp], miller_col_idx=ci),
   foreground=ACCENT_DANGER,
  )
  menu.tk_popup(e.x_root, e.y_root)

 def _edit_tags_for_path(self, path):
  tree = getattr(self, 'file_tree', None)
  iid = str(Path(path).resolve())
  if tree is not None and tree.winfo_exists() and tree.exists(iid):
   tree.selection_set(iid)
   tree.focus(iid)
  self.edit_tags()
  if hasattr(self, '_refresh_miller_columns'):
   self._refresh_miller_columns()

 def rename_selected_path(self, tree=None, explicit_path=None, miller_col_idx=None):
  """إعادة تسمية ملف أو مجلد واحد داخل المشروع مع ترحيل مراجعه في قاعدة البيانات."""
  if explicit_path is not None:
   paths = [Path(explicit_path)] if Path(explicit_path).exists() else []
  else:
   tree = tree or self.current_selection_tree()
   if tree is None or tree is not getattr(self, 'file_tree', None): return
   paths = [p for p in self.selected_paths(tree) if p.exists()]
  if len(paths) != 1:
   messagebox.showwarning('إعادة تسمية', 'اختر ملفًا أو مجلدًا واحدًا فقط لإعادة تسميته.', parent=self)
   return
  src = paths[0].resolve()
  root = self.root.resolve() if getattr(self, 'root', None) else None
  if root is None: return
  try: src.relative_to(root)
  except ValueError:
   messagebox.showwarning('إعادة تسمية', 'لا يمكن إعادة تسمية عنصر خارج مجلد المشروع.', parent=self)
   return
  if src == root:
   messagebox.showwarning('إعادة تسمية', 'لا يمكن إعادة تسمية مجلد المشروع نفسه.', parent=self)
   return

  new_name = simpledialog.askstring('إعادة تسمية', 'الاسم الجديد:', parent=self, initialvalue=src.name)
  if new_name is None: return
  new_name = new_name.strip().rstrip('. ')
  if not new_name or new_name in ('.', '..'):
   messagebox.showerror('اسم غير صالح', 'اكتب اسمًا صالحًا للملف أو المجلد.', parent=self)
   return
  if re.search(r'[<>:"/\\|?*\x00-\x1f]', new_name):
   messagebox.showerror('اسم غير صالح', 'الاسم يحتوي على رموز غير مسموح بها في ويندوز.', parent=self)
   return
  if new_name == src.name: return

  dest = src.with_name(new_name)
  same_path = os.path.normcase(str(dest)) == os.path.normcase(str(src))
  if dest.exists() and not same_path:
   messagebox.showerror('موجود', 'يوجد ملف أو مجلد بهذا الاسم بالفعل.', parent=self)
   return
  try:
   os.rename(str(src), str(dest))
  except OSError as err:
   messagebox.showerror('خطأ', f'تعذر إعادة التسمية:\n{err}', parent=self)
   return

  # لو كنا داخل المجلد الذي أُعيدت تسميته، نحدّث المسار الحالي أولًا.
  current = getattr(self, 'current', None)
  if current:
   try:
    resolved_current = Path(current).resolve()
    rel_inside = resolved_current.relative_to(src)
    self.current = dest / rel_inside
   except ValueError:
    pass

  try: self._migrate_renamed_path(src, dest)
  except Exception: pass

  if hasattr(self, 'status'):
   self.status.set(f'تمت إعادة التسمية: {new_name}')
  try: self.log_activity('إعادة تسمية', f'{src.name} ← {new_name}', path=dest)
  except Exception: pass

  target = str(dest.resolve())
  mv = getattr(self, 'miller_view', None)
  if miller_col_idx is not None and mv is not None and mv.winfo_exists():
   mv.refresh_column(miller_col_idx)
   try:
    mv.navigate_to(dest)
   except Exception:
    pass
  files_view = getattr(self, 'view_mode', 'files') == 'files'
  if files_view:
   self.refresh_directory()
  else:
   self.populate()
  if hasattr(self, 'run_when_populate_rendered'):
   self.run_when_populate_rendered(lambda: self._select_renamed_path(target))
  else:
   self.after(250, lambda: self._select_renamed_path(target))

 def _select_renamed_path(self, target):
  tree = getattr(self, 'file_tree', None)
  if tree is None: return
  try:
   if not tree.winfo_exists() or not tree.exists(target): return
   tree.selection_set(target); tree.focus(target); tree.see(target)
   self.on_tree_selection(tree)
  except tk.TclError:
   pass

 def _migrate_renamed_path(self, old_path, new_path):
  """يحدّث كل مراجع المسار القديم (والعناصر التابعة له) إلى المسار الجديد."""
  root = self.root.resolve()
  old_abs = str(old_path.resolve()); new_abs = str(new_path.resolve())
  old_rel = old_path.resolve().relative_to(root).as_posix()
  new_rel = new_path.resolve().relative_to(root).as_posix()
  sep = os.sep

  def migrate_column(c, table, column, old_value, new_value, separator, project=None):
   where = f'{column} = ? OR substr({column}, 1, ?) = ?'
   params = [new_value, len(old_value) + 1]
   if project is not None:
    where = f'project = ? AND ({where})'
    params.append(project)
   params.extend([old_value, len(old_value) + 1, old_value + separator])
   c.execute(
    f'UPDATE {table} SET {column} = ? || substr({column}, ?) WHERE {where}',
    params
   )

  with connect() as c:
   migrate_column(c, 'files', 'path', old_abs, new_abs, sep)
   migrate_column(c, 'files', 'rel', old_rel, new_rel, '/', self.project)
   c.execute('UPDATE files SET name=? WHERE path=?', (new_path.name, new_abs))
   for table, columns, old_value, new_value, separator, scoped in (
    ('tags', ('path',), old_abs, new_abs, sep, False),
    ('folder_tags', ('path',), old_rel, new_rel, '/', True),
    ('favorites', ('path',), old_abs, new_abs, sep, True),
    ('file_links', ('path1', 'path2'), old_abs, new_abs, sep, True),
    ('file_open_history', ('path',), old_abs, new_abs, sep, True),
    ('file_changes', ('path',), old_abs, new_abs, sep, True),
    ('recycle_bin', ('original_path', 'bin_path'), old_abs, new_abs, sep, True),
    ('activity_log', ('path',), old_abs, new_abs, sep, True),
   ):
    for column in columns:
     try: migrate_column(c, table, column, old_value, new_value, separator,
                         self.project if scoped else None)
     except sqlite3.OperationalError: pass
   try:
    migrate_column(c, 'project_view_state', 'current_rel', old_rel, new_rel, '/', self.project)
   except sqlite3.OperationalError:
    pass
  try:
   import relation_store
   relation_store.migrate_renamed_path(self.project, old_abs, new_abs, old_rel, new_rel)
  except Exception:
   pass

 def _paste_into(self, target_dir):
  old_current = self.current
  self.current = target_dir
  self.paste_files()
  self.current = old_current

 def create_new_folder(self, target_dir=None):
  """إنشاء مجلد جديد داخل المجلد الحالي باسم يختاره المستخدم (بنفس أسلوب ويندوز)."""
  target_dir = target_dir or getattr(self, 'current', None)
  if not target_dir or not Path(target_dir).is_dir(): return
  name = simpledialog.askstring('مجلد جديد', 'اسم المجلد:', parent=self,
                                initialvalue=tr('مجلد جديد'))
  if not name: return
  name = name.strip()
  if not name: return
  if name in ('.', '..') or re.search(r'[<>:"/\\|?*\x00-\x1f]', name):
   messagebox.showerror('اسم غير صالح', 'اسم المجلد يحتوي على رموز غير مسموح بها في ويندوز.', parent=self)
   return
  dest = Path(target_dir) / name
  if dest.exists():
   messagebox.showerror('موجود', 'يوجد ملف أو مجلد بهذا الاسم بالفعل.', parent=self)
   return
  try:
   dest.mkdir()
  except OSError as err:
   messagebox.showerror('خطأ', str(err), parent=self)
   return
  if hasattr(self, 'status'):
   self.status.set(f'تم إنشاء المجلد «{name}»')
  if hasattr(self, '_refresh_miller_columns'):
   self._refresh_miller_columns()
  self.rescan()

 def add_files_to_current(self, target_dir=None):
  """اختيار ملفات من أي مكان في الجهاز ونسخها إلى المجلد الحالي."""
  target_dir = target_dir or getattr(self, 'current', None)
  if not target_dir or not Path(target_dir).is_dir(): return
  target_dir = Path(target_dir)
  try:
   chosen = filedialog.askopenfilenames(parent=self, title='اختر الملفات لإضافتها')
  except Exception:
   return
  if not chosen: return
  sources = [Path(p) for p in chosen if Path(p).is_file()]
  if not sources: return
  if hasattr(self, 'status'):
   self.status.set('[COPYING...] جارٍ نسخ الملفات...')
   try: self.update_idletasks()
   except tk.TclError: pass

  def _copy_worker():
   now_str = stamp(time.time())
   copied = 0
   errors = []
   for src in sources:
    target = target_dir / src.name
    counter = 1
    while target.exists():
     target = target_dir / f'{src.stem}_{counter}{src.suffix}'
     counter += 1
    try:
     shutil.copy2(str(src), str(target))
     with connect() as c:
      c.execute('INSERT INTO activity_log(project,action,details,path,occurred_at) VALUES(?,?,?,?,?)',
                (self.project, 'نسخ ملف', f'إلى: {target.name}', str(target), now_str))
     copied += 1
    except Exception as err:
     errors.append(f'{src.name}: {err}')

   def _done():
    if errors:
     messagebox.showerror('خطأ في النسخ', '\n'.join(errors[:8]), parent=self)
    if hasattr(self, 'status'):
     self.status.set(f'تمت إضافة {copied:,} ملف إلى المجلد الحالي')
    if hasattr(self, '_refresh_miller_columns'):
     self._refresh_miller_columns()
    self.rescan()

   try: self.after(0, _done)
   except tk.TclError: pass

  threading.Thread(target=_copy_worker, daemon=True).start()

 def reveal_path_in_windows(self, path):
  """يفتح مستكشف ويندوز مباشرةً على مسار الملف أو المجلد المحدد."""
  try:
   p = Path(path).resolve()
   if not p.exists():
    messagebox.showwarning('غير موجود', f'المسار غير موجود على الجهاز:\n{p}', parent=self)
    return
   if p.is_file() and os.name == 'nt':
    subprocess.Popen(['explorer', '/select,', str(p)])
   else:
    os.startfile(str(p))
  except Exception as err:
   messagebox.showerror('تعذر فتح المسار', str(err), parent=self)

 def pick_project_files_dialog(self, parent=None, initial_dir=None, multiple=True, title=None):
  """مستكشف ملفات مصغّر داخل نافذة راصد، محصور بالكامل داخل مجلد المشروع الحالي في Log."""
  proj_root = Path(getattr(self, 'root', None) or (LOG / str(getattr(self, 'project', '') or ''))).resolve()
  if not proj_root.is_dir():
   return [] if multiple else ''

  start = proj_root
  if initial_dir:
   try:
    cand = Path(initial_dir).resolve()
    if cand.is_file():
     cand = cand.parent
    if cand.is_dir() and (cand == proj_root or cand.is_relative_to(proj_root)):
     start = cand
   except (OSError, ValueError):
    start = proj_root

  owner = parent or self
  win = tk.Toplevel(owner)
  win.title(tr(title) if title else tr('اختيار ملفات من المشروع'))
  win.transient(owner)
  win.configure(bg=BG_VOID)
  win.geometry('760x560')
  win.minsize(620, 460)

  state = {'dir': start, 'back': [], 'result': [], 'bag': OrderedDict()}

  # شريط التنقل والمسار النسبي داخل المشروع
  nav = tk.Frame(win, bg=BG_HEADER, highlightbackground=BORDER_DIM, highlightthickness=1)
  nav.pack(side='top', fill='x', padx=10, pady=(10, 4))
  nav_btns = tk.Frame(nav, bg=BG_HEADER)
  nav_btns._rasd_no_side_mirror = True
  nav_btns.pack(side='left', padx=6, pady=4)

  btn_back = ttk.Button(nav_btns, text='←', width=3)
  btn_up = ttk.Button(nav_btns, text='↑', width=3)
  btn_home = ttk.Button(nav_btns, text='⌂', width=3)
  btn_ref = ttk.Button(nav_btns, text='↻', width=3)
  for b in (btn_back, btn_up, btn_home, btn_ref):
   b._rasd_no_side_mirror = True
   b.pack(side='left', padx=1)

  crumb_var = tk.StringVar()
  crumb_var._rasd_no_translate = True
  crumb_lbl = tk.Label(nav, textvariable=crumb_var, bg=BG_HEADER, fg=ACCENT_CYAN,
                       font=(TERM_FONT, 9, 'bold'), anchor='e')
  crumb_lbl._rasd_no_translate = True
  crumb_lbl.pack(side='right', fill='x', expand=True, padx=8)

  # شريط البحث داخل المجلد الحالي
  sbar = tk.Frame(win, bg=BG_PANEL, highlightbackground=BORDER_DIM, highlightthickness=1)
  sbar.pack(side='top', fill='x', padx=10, pady=(0, 4))
  tk.Label(sbar, text='⌕ ' + tr('تصفية المجلد:'), bg=BG_PANEL, fg=FG_MUTED,
           font=(TERM_FONT, 8, 'bold')).pack(side='right', padx=(8, 4), pady=4)
  q_var = tk.StringVar()
  q_var._rasd_no_translate = True
  q_ent = tk.Entry(sbar, textvariable=q_var, bg=BG_VOID, fg=FG_PRIMARY,
                   insertbackground=ACCENT_MATRIX, relief='solid', borderwidth=1,
                   font=(TERM_FONT, 9), justify='right')
  q_ent._rasd_no_translate = True
  q_ent.pack(side='right', fill='x', expand=True, padx=4, pady=4, ipady=2)

  # الشريط السفلي للأزرار يُثبّت أولًا من الأسفل حتى لا يختفي أبدًا عند صغر النافذة
  foot = tk.Frame(win, bg=BG_VOID)
  foot.pack(side='bottom', fill='x', padx=10, pady=(4, 10))

  bag_bar = tk.Frame(win, bg=BG_HEADER, highlightbackground=BORDER_DIM, highlightthickness=1)
  bag_bar.pack(side='bottom', fill='x', padx=10, pady=(2, 2))
  bag_lbl_var = tk.StringVar(value='')
  bag_lbl_var._rasd_no_translate = True
  tk.Label(bag_bar, textvariable=bag_lbl_var, bg=BG_HEADER, fg=ACCENT_MATRIX,
           font=(TERM_FONT, 8, 'bold'), anchor='e', wraplength=600, justify='right' if is_rtl() else 'left').pack(
   side='right' if is_rtl() else 'left', fill='x', expand=True, padx=8, pady=4
  )
  clear_bag_btn = tk.Button(
   bag_bar, text=RLM + '× مسح التحديد',
   bg=BG_PANEL, fg=ACCENT_DANGER, activebackground=BG_HOVER, activeforeground=ACCENT_DANGER,
   relief='solid', borderwidth=1, font=(TERM_FONT, 8), padx=8, pady=2, cursor='hand2'
  )
  clear_bag_btn.pack(side='left' if is_rtl() else 'right', padx=6, pady=3)

  # قائمة الملفات والمجلدات المصغرة
  list_wrap = tk.Frame(win, bg=BG_PANEL, highlightbackground=BORDER_DIM, highlightthickness=1)
  list_wrap.pack(side='top', fill='both', expand=True, padx=10, pady=4)
  list_wrap.grid_rowconfigure(0, weight=1)
  list_wrap.grid_columnconfigure(0, weight=1)

  tv = ttk.Treeview(
   list_wrap,
   columns=('mark', 'name', 'type', 'size'),
   show='tree headings',
   selectmode='extended' if multiple else 'browse',
  )
  tv.heading('#0', text='')
  tv.heading('mark', text='✓')
  tv.heading('name', text='الاسم')
  tv.heading('type', text='النوع')
  tv.heading('size', text='الحجم')
  tv.column('#0', width=56, minwidth=56, stretch=False, anchor='center')
  tv.column('mark', width=36, minwidth=36, stretch=False, anchor='center')
  tv.column('name', width=360, anchor='e')
  tv.column('type', width=105, anchor='center')
  tv.column('size', width=90, anchor='center')
  tv.tag_configure('picked', background=BG_SELECTED, foreground=ACCENT_MATRIX)
  tv.grid(row=0, column=0, sticky='nsew')
  ybar = ttk.Scrollbar(list_wrap, orient='vertical', command=tv.yview)
  tv.configure(yscrollcommand=ybar.set)
  ybar.grid(row=0, column=1, sticky='ns')

  def _update_sel_info(_e=None):
   cnt = len(state['bag'])
   if multiple:
    if cnt:
     names = ', '.join(Path(p).name for p in list(state['bag'].values())[:5])
     more = f' (+{cnt - 5})' if cnt > 5 else ''
     bag_lbl_var.set(f"{tr('الملفات المختارة')} ({cnt}): {names}{more}")
    else:
     bag_lbl_var.set(tr('انقر على أي ملف لتحديده، ويمكنك التنقل بين المجلدات لاختيار ملفات أخرى.'))
    confirm_btn.configure(text=RLM + (f"{tr('✓ اختيار المحدد')} ({cnt})" if cnt else tr('✓ اختيار المحدد')))
   else:
    bag_lbl_var.set(tr('انقر مرتين على أي مجلد للدخول، واختر الملف المطلوب.'))

  def _load_dir(target_dir, push_back=True):
   try:
    td = Path(target_dir).resolve()
    if td != proj_root and not td.is_relative_to(proj_root):
     td = proj_root
   except (OSError, ValueError):
    td = proj_root
   if push_back and state['dir'] != td:
    state['back'].append(state['dir'])
   state['dir'] = td

   try:
    rel = td.relative_to(proj_root).as_posix()
   except ValueError:
    rel = '.'
   proj_name = getattr(self, 'project', '') or proj_root.name
   crumb_var.set(f"{proj_name} / {tr('المجلد الرئيسي') if rel == '.' else rel}")
   btn_up.configure(state='disabled' if td == proj_root else 'normal')
   btn_back.configure(state='normal' if state['back'] else 'disabled')
   _populate_list()

  def _populate_list(*_):
   for iid in tv.get_children():
    tv.delete(iid)
   cur = state['dir']
   flt = q_var.get().strip().casefold()
   try:
    entries = list(cur.iterdir())
   except OSError:
    entries = []
   dirs = []
   files = []
   for ent in entries:
    if ent.name.startswith('.'):
     continue
    if flt and flt not in ent.name.casefold():
     continue
    if ent.is_dir():
     dirs.append(ent)
    elif ent.is_file() and not is_task_internal_artifact(ent):
     files.append(ent)
   dirs.sort(key=lambda x: x.name.casefold())
   files.sort(key=lambda x: x.name.casefold())

   for d in dirs:
    img = self.file_icon_image(str(d)) if hasattr(self, 'file_icon_image') else ''
    tv.insert('', 'end', iid=str(d), image=img, values=('', f'  {d.name}', tr('مجلد'), '—'), tags=('dir',))
   for f in files:
    img = self.file_icon_image(str(f)) if hasattr(self, 'file_icon_image') else ''
    try:
     sz = sizefmt(f.stat().st_size)
    except OSError:
     sz = '—'
    key = os.path.normcase(str(f.resolve()))
    picked = key in state['bag']
    tv.insert(
     '', 'end', iid=str(f), image=img,
     values=('[✓]' if picked else '[ ]', f'  {f.name}', f.suffix.lower() or tr('ملف'), sz),
     tags=('picked',) if picked else ('file',),
    )
   _update_sel_info()

  def _toggle_file_in_bag(file_path):
   res = str(Path(file_path).resolve())
   key = os.path.normcase(res)
   if key in state['bag']:
    state['bag'].pop(key, None)
    picked = False
   else:
    state['bag'][key] = res
    picked = True
   iid = str(file_path)
   if tv.exists(iid):
    vals = list(tv.item(iid, 'values'))
    if vals:
     vals[0] = '[✓]' if picked else '[ ]'
     tv.item(iid, values=vals, tags=('picked',) if picked else ('file',))
   _update_sel_info()

  def _on_click(event):
   if not multiple:
    return
   iid = tv.identify_row(event.y)
   if not iid:
    return
   p = Path(iid)
   if p.is_file():
    _toggle_file_in_bag(p)

  def _clear_bag():
   state['bag'].clear()
   for iid in tv.get_children():
    if Path(iid).is_file():
     vals = list(tv.item(iid, 'values'))
     if vals:
      vals[0] = '[ ]'
      tv.item(iid, values=vals, tags=('file',))
   _update_sel_info()

  clear_bag_btn.configure(command=_clear_bag)
  if not multiple:
   clear_bag_btn.pack_forget()

  def _go_back():
   if state['back']:
    _load_dir(state['back'].pop(), push_back=False)

  def _go_up():
   if state['dir'] != proj_root and (state['dir'].parent.is_relative_to(proj_root) or state['dir'].parent == proj_root):
    _load_dir(state['dir'].parent)

  btn_back.configure(command=_go_back)
  btn_up.configure(command=_go_up)
  btn_home.configure(command=lambda: _load_dir(proj_root))
  btn_ref.configure(command=_populate_list)
  q_var.trace_add('write', _populate_list)
  tv.bind('<ButtonRelease-1>', _on_click)

  def _confirm():
   if multiple:
    if not state['bag']:
     for iid in tv.selection():
      p = Path(iid)
      if p.is_file():
       res = str(p.resolve())
       state['bag'][os.path.normcase(res)] = res
    sel = list(state['bag'].values())
   else:
    sel = [str(Path(iid).resolve()) for iid in tv.selection() if Path(iid).is_file()]
   if not sel:
    messagebox.showwarning('تنبيه', 'اختر ملفًا واحدًا على الأقل.', parent=win)
    return
   state['result'] = sel if multiple else [sel[0]]
   win.destroy()

  def _on_dbl(_e=None):
   sel = tv.selection()
   if not sel:
    return
   p = Path(sel[0])
   if p.is_dir():
    _load_dir(p)
   elif p.is_file() and not multiple:
    state['result'] = [str(p.resolve())]
    win.destroy()

  tv.bind('<Double-1>', _on_dbl)

  confirm_btn = tk.Button(foot, text=RLM + '✓ اختيار المحدد', command=_confirm, bg=BG_HEADER, fg=ACCENT_MATRIX,
                          activebackground=ACCENT_MATRIX, activeforeground=BG_VOID, relief='solid', borderwidth=1,
                          font=(TERM_FONT, 9, 'bold'), padx=14, pady=5, cursor='hand2')
  confirm_btn.pack(side='left')
  ttk.Button(foot, text=RLM + 'إلغاء', command=win.destroy).pack(side='right')

  _load_dir(start, push_back=False)
  win.update_idletasks()
  x = owner.winfo_rootx() + max(20, (owner.winfo_width() - win.winfo_width()) // 2)
  y = owner.winfo_rooty() + max(20, (owner.winfo_height() - win.winfo_height()) // 2)
  win.geometry(f'+{x}+{y}')
  win.lift()
  win.focus_force()
  win.grab_set()
  win.wait_window()
  if multiple:
   return state['result']
  return state['result'][0] if state['result'] else ''

 def manage_file_links(self, path):
  import relation_store as rstore
  path = Path(path).resolve()
  str_path = str(path)

  def _canon_rel(val):
   raw = str(val or '').strip()
   for spec in rstore.RELATION_TYPES:
    if raw == spec or raw == tr(spec):
     return spec
   return raw or rstore.DEFAULT_RELATION

  win = tk.Toplevel(self); win.title('إدارة ربط الملفات'); win.transient(self); win.resizable(False, False); win.configure(bg=BG_VOID)
  tk.Label(win, text='[ <-> ربط الملفات بشجرة العلاقات ]', bg=BG_VOID, fg=ACCENT_MATRIX, font=(TERM_FONT, 12, 'bold')).pack(anchor='e', padx=16, pady=(14, 4))
  sub_lbl = tk.Label(win, text=f'\u200e{path.name}\u200e', bg=BG_VOID, fg=ACCENT_CYAN, font=(TERM_FONT, 9, 'bold'), justify='right')
  sub_lbl._rasd_no_translate = True
  sub_lbl.pack(anchor='e', padx=16, pady=(0, 2))
  tk.Label(win, text='أي ملف تربطه هنا يُحفظ مباشرةً في شجرة الملفات المرتبطة ويظهر في شريط المعاينة.', bg=BG_VOID, fg=FG_MUTED, font=(TERM_FONT, 8), justify='right').pack(anchor='e', padx=16, pady=(0, 8))

  # اختيار الشجرة ونوع العلاقة عند إضافة رابط جديد
  opts = tk.Frame(win, bg=BG_PANEL, highlightbackground=BORDER_DIM, highlightthickness=1)
  opts.pack(fill='x', padx=16, pady=(0, 6))
  col_lbl = 1 if is_rtl() else 0
  col_inp = 0 if is_rtl() else 1
  opts.grid_columnconfigure(col_inp, weight=1)

  tree_choices = []  # [(tree_id or '__new__', display_label)]
  tree_var = tk.StringVar()
  tree_var._rasd_no_translate = True
  tk.Label(opts, text=RLM + 'الشجرة:', bg=BG_PANEL, fg=FG_PRIMARY, font=(TERM_FONT, 8, 'bold')).grid(row=0, column=col_lbl, sticky='e', padx=8, pady=(6, 4))
  tree_cb = ttk.Combobox(opts, textvariable=tree_var, state='readonly', width=34, justify='right', style='Office.TCombobox')
  tree_cb._rasd_no_translate = True
  tree_cb.grid(row=0, column=col_inp, sticky='ew', padx=8, pady=(6, 4))

  tk.Label(opts, text=RLM + 'اسم الشجرة:', bg=BG_PANEL, fg=ACCENT_AMBER, font=(TERM_FONT, 8, 'bold')).grid(row=1, column=col_lbl, sticky='e', padx=8, pady=4)
  name_row = tk.Frame(opts, bg=BG_PANEL)
  name_row.grid(row=1, column=col_inp, sticky='ew', padx=8, pady=4)
  tree_name_var = tk.StringVar(value=f'شجرة {path.stem}')
  tree_name_var._rasd_no_translate = True
  tree_name_ent = tk.Entry(name_row, textvariable=tree_name_var, bg=BG_VOID, fg=FG_PRIMARY,
                           insertbackground=ACCENT_MATRIX, relief='solid', borderwidth=1,
                           font=(TERM_FONT, 9), justify='right')
  tree_name_ent._rasd_no_translate = True
  tree_name_ent._rasd_no_side_mirror = True
  tree_name_ent.pack(side='right' if is_rtl() else 'left', fill='x', expand=True, ipady=3)
  clear_name_btn = tk.Button(
   name_row, text='×',
   command=lambda: (tree_name_var.set(''), tree_name_ent.focus_set()),
   bg=BG_HEADER, fg=FG_MUTED, activebackground=BG_HOVER, activeforeground=ACCENT_DANGER,
   relief='solid', borderwidth=1, font=(TERM_FONT, 9, 'bold'), padx=6, pady=1, cursor='hand2'
  )
  clear_name_btn._rasd_no_side_mirror = True
  clear_name_btn.pack(side='left' if is_rtl() else 'right', padx=(0, 4) if is_rtl() else (4, 0))
  tree_name_ent.bind('<FocusIn>', lambda _e: tree_name_ent.after_idle(lambda: (
   tree_name_ent.selection_range(0, 'end'),
   tree_name_ent.icursor('end'),
  ) if tree_name_ent.winfo_exists() else None))

  tk.Label(opts, text=RLM + 'نوع العلاقة:', bg=BG_PANEL, fg=FG_PRIMARY, font=(TERM_FONT, 8, 'bold')).grid(row=2, column=col_lbl, sticky='e', padx=8, pady=(4, 6))
  rel_var = tk.StringVar(value=rstore.DEFAULT_RELATION)
  rel_cb = ttk.Combobox(opts, textvariable=rel_var, values=rstore.RELATION_TYPES, width=34, justify='right', style='Office.TCombobox')
  rel_cb.grid(row=2, column=col_inp, sticky='ew', padx=8, pady=(4, 6))

  def _sync_tree_name_from_combo(_e=None):
   ci = tree_cb.current()
   if 0 <= ci < len(tree_choices):
    tid, lbl = tree_choices[ci]
    if tid == '__new__':
     if not tree_name_var.get().strip() or any(t['name'] == tree_name_var.get().strip() for t in rstore.list_trees(self.project)):
      tree_name_var.set(f'شجرة {path.stem}')
    else:
     t_obj = rstore.get_tree(tid)
     if t_obj:
      tree_name_var.set(t_obj['name'])

  tree_cb.bind('<<ComboboxSelected>>', _sync_tree_name_from_combo)

  def refresh_tree_choices(select_tid=None):
   tree_choices.clear()
   file_trees = rstore.trees_for_file(self.project, path)
   file_tids = {t['tree_id'] for t in file_trees}
   all_trees = rstore.list_trees(self.project)
   for t in file_trees:
    tree_choices.append((t['tree_id'], f"★ {t['name']}"))
   for t in all_trees:
    if t['tree_id'] not in file_tids:
     tree_choices.append((t['tree_id'], t['name']))
   tree_choices.append(('__new__', f"+ {tr('شجرة جديدة')}"))
   tree_cb.configure(values=[lbl for _, lbl in tree_choices])
   idx = 0
   if select_tid:
    for i, (tid, _) in enumerate(tree_choices):
     if tid == select_tid:
      idx = i; break
   tree_cb.current(idx)
   _sync_tree_name_from_combo()

  list_frame = tk.Frame(win, bg=BG_PANEL, highlightbackground=BORDER_DIM, highlightthickness=1)
  list_frame.pack(fill='both', expand=True, padx=16, pady=4)
  
  tree = ttk.Treeview(list_frame, columns=('name', 'rel', 'tree_name', 'path'), show='headings', height=6)
  tree.heading('name', text='الملف المرتبط')
  tree.heading('rel', text='العلاقة')
  tree.heading('tree_name', text='الشجرة')
  tree.heading('path', text='المسار')
  tree.column('name', width=155, anchor='e')
  tree.column('rel', width=90, anchor='center')
  tree.column('tree_name', width=130, anchor='e')
  tree.column('path', width=175, anchor='e')
  
  ybar = ttk.Scrollbar(list_frame, orient='vertical', command=tree.yview)
  tree.configure(yscrollcommand=ybar.set)
  tree.pack(side='right', fill='both', expand=True); ybar.pack(side='left', fill='y')

  row_meta = {}

  def refresh_links(select_tid=None):
   refresh_tree_choices(select_tid=select_tid)
   for iid in tree.get_children(): tree.delete(iid)
   row_meta.clear()
   seen_keys = set()

   # 1) الروابط من نظام شجرة الملفات المرتبطة
   for item in rstore.linked_files_for_path(self.project, path):
    linked_p = item['path']
    try: rel = linked_p.relative_to(self.root).as_posix()
    except Exception: rel = str(linked_p)
    rtype = item.get('relation_type') or rstore.DEFAULT_RELATION
    tname = item.get('tree_name') or ''
    iid = tree.insert('', 'end', values=(linked_p.name, tr(rtype) if rtype in rstore.RELATION_TYPES else rtype, tname, rel))
    row_meta[iid] = {'path': str(linked_p), 'tree_id': item.get('tree_id'), 'legacy': False}
    seen_keys.add(os.path.normcase(str(linked_p)))

   # 2) أي روابط قديمة متبقية في file_links
   with connect() as c:
    links = c.execute("SELECT path2 FROM file_links WHERE path1=? UNION SELECT path1 FROM file_links WHERE path2=?", (str_path, str_path)).fetchall()
   for r in links:
    linked_p = Path(r[0])
    if linked_p.exists() and os.path.normcase(str(linked_p.resolve())) not in seen_keys:
     try: rel = linked_p.relative_to(self.root).as_posix()
     except Exception: rel = str(linked_p)
     iid = tree.insert('', 'end', values=(linked_p.name, tr(rstore.DEFAULT_RELATION), tr('رابط مباشر'), rel))
     row_meta[iid] = {'path': str(linked_p.resolve()), 'tree_id': None, 'legacy': True}

  refresh_links()
  
  btn_frame = tk.Frame(win, bg=BG_VOID); btn_frame.pack(fill='x', padx=16, pady=10)
  
  def _refresh_explorer_after_link():
   self._last_related_sig = None
   self.populate()
   if getattr(self, 'preview_current_path', None) and os.path.normcase(str(Path(self.preview_current_path).resolve())) == os.path.normcase(str_path):
    self.render_related_strip(path, [])

  def add_link():
   chosen = self.pick_project_files_dialog(
    parent=win,
    initial_dir=path.parent,
    multiple=True,
    title='اختر الملفات للربط (داخل المشروع)',
   )
   if not chosen: return
   ci = tree_cb.current()
   chosen_tid = tree_choices[ci][0] if 0 <= ci < len(tree_choices) else '__new__'
   custom_tname = tree_name_var.get().strip()
   if chosen_tid != '__new__' and custom_tname:
    try:
     rstore.rename_tree(chosen_tid, custom_tname)
    except Exception:
     pass
   rtype = _canon_rel(rel_var.get())
   tid, count = rstore.link_files_from_explorer(
    self.project,
    path,
    chosen,
    relation_type=rtype,
    tree_id=None if chosen_tid == '__new__' else chosen_tid,
    create_new_tree=(chosen_tid == '__new__'),
    tree_name=custom_tname,
   )
   if count:
    self.log_activity('ربط ملفات', f'تم ربط {count} ملف بـ {path.name} ({rtype})', path=path)
   refresh_links(select_tid=tid)
   _refresh_explorer_after_link()

  def remove_link():
   sel = tree.selection()
   if not sel: return messagebox.showinfo('تنبيه', 'حدد ملفاً لفك الربط.', parent=win)
   meta = row_meta.get(sel[0], {})
   linked_name = tree.item(sel[0])['values'][0]
   linked_path = meta.get('path', '')
   if not linked_path:
    return
   rstore.unlink_files_from_explorer(self.project, path, linked_path, tree_id=meta.get('tree_id'))
   p1, p2 = min(str_path, linked_path), max(str_path, linked_path)
   with connect() as c:
    c.execute("DELETE FROM file_links WHERE path1=? AND path2=?", (p1, p2))
   self.log_activity('فك ارتباط', f'تم فك ارتباط الملف مع {linked_name}', path=path)
   refresh_links()
   _refresh_explorer_after_link()

  def open_in_mindmap():
   win.destroy()
   if hasattr(self, 'show_relations_view'):
    self.show_relations_view(self.project, focus_file=path)

  ttk.Button(btn_frame, text='[− فك الارتباط المحدد]', command=remove_link).pack(side='right', padx=4)
  tk.Button(btn_frame, text='[🕸 شجرة الملفات المرتبطة]', command=open_in_mindmap, bg=BG_PANEL, fg=ACCENT_CYAN, relief='solid', borderwidth=1, font=(TERM_FONT, 9, 'bold'), padx=9, cursor='hand2').pack(side='left', padx=4)
  tk.Button(btn_frame, text='[＋ ربط بملف جديد]', command=add_link, bg=BG_HEADER, fg=ACCENT_MATRIX, relief='solid', borderwidth=1, font=(TERM_FONT, 9, 'bold'), padx=10, cursor='hand2').pack(side='left', padx=4)
  
  win.geometry(f'+{self.winfo_rootx() + 50}+{self.winfo_rooty() + 50}')
  win.grab_set()

 def go_back(self):
  if getattr(self, 'view_mode', 'files') != 'files':
   self.show_files_collection()
   self.animate_window_in()
   return
  if self.backstack:
   self.save_view_state();self.forwardstack.append(self.current);self.current=self.backstack.pop();self.mode='folder';self.folder_group='الكل';self.refresh_directory();self.log_activity('رجوع في المجلدات',f'رجوع إلى «{self.current.name}»',path=self.current);self.animate_window_in()

 def go_forward(self):
  if self.forwardstack:
   self.save_view_state();self.backstack.append(self.current);self.current=self.forwardstack.pop();self.mode='folder';self.folder_group='الكل';self.refresh_directory();self.log_activity('تقدم في المجلدات',f'فتح «{self.current.name}»',path=self.current);self.animate_window_in()

 def go_up(self):
  if getattr(self, 'view_mode', 'files') != 'files':
   self.show_folder_mode()
   self.animate_window_in()
   return
  if getattr(self, 'mode', 'folder') == 'project':
   self.show_folder_mode()
   self.animate_window_in()
   return
  if getattr(self, 'folder_group', 'الكل') != 'الكل':
   self.folder_group = 'الكل'
   self.refresh_directory()
   self.animate_window_in()
   return
  if self.current and self.root and self.current.resolve() != self.root.resolve():
   self.save_view_state();self.backstack.append(self.current);self.forwardstack.clear();self.current=self.current.parent;self.mode='folder';self.folder_group='الكل';self.refresh_directory();self.log_activity('الانتقال للمجلد الأعلى',f'فتح «{self.current.name}»',path=self.current);self.animate_window_in()
  else:
   self.show_home()

 def rescan(self):
  self.scan_summary.set('[SCANNING...] جارٍ تحديث فهرس المشروع...');self.start_scan_progress();threading.Thread(target=self.scan_worker,args=(self.root,),daemon=True).start()