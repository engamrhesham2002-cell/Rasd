# Rasd - صفحة البحث (Everything) ونتائجه وحفظ البحث (ستايل التيرمينال الداكن)
from common import *
from update_utils import *
from storage import *
import storage as _storage
from perf import timed_method

SEARCH_MODES = (
 ('all', 'الكل'),
 ('name', 'اسم الملف'),
 ('path', 'المسار'),
 ('ext', 'الامتداد'),
 ('tag', 'الهاشتاج'),
)
_SEARCH_MODE_AR = dict(SEARCH_MODES)
_SEARCH_MODE_ALIASES = {}
for _mk, _mar in SEARCH_MODES:
 _SEARCH_MODE_ALIASES[_mk] = _mk
 _SEARCH_MODE_ALIASES[_mar] = _mk
_SEARCH_MODE_ALIASES.update({
 'file name': 'name',
 'filename': 'name',
 'extension': 'ext',
})


def normalize_search_mode(value):
 key = str(value or '').strip()
 if key in _SEARCH_MODE_ALIASES:
  return _SEARCH_MODE_ALIASES[key]
 return _SEARCH_MODE_ALIASES.get(key.casefold(), 'all')


def _everything_data_dir(key):
 base = _storage.app_cache_dir('everything_data') if hasattr(_storage, 'app_cache_dir') else (Path(os.environ.get('LOCALAPPDATA', str(BASE))) / 'Rasd' / '.rasd_data' / 'everything_data')
 d = base / key
 d.mkdir(parents=True, exist_ok=True)
 return d


class _SearchNotebookShim:
 """توافق خلفي مع أي وحدة خارجية تقرأ search_nb.tabs() / search_views."""
 def __init__(self, owner):
  self._owner = owner

 def winfo_exists(self):
  frame = getattr(self._owner, 'search_results_frame', None)
  return bool(frame and frame.winfo_exists())

 def tabs(self):
  title = getattr(self._owner, '_active_search_tab_title', '')
  return (title,) if title and title in getattr(self._owner, 'search_views', {}) else ()

 def select(self, tab_id=None):
  if tab_id is None:
   return getattr(self._owner, '_active_search_tab_title', '')
  kind = self._owner.search_tab_types.get(tab_id)
  if kind:
   self._owner.select_search_type(kind)
  return tab_id

 def tab(self, tab_id, option=None):
  return tab_id

class SearchMixin:
 def show_search_page(self, initial_query=None):
  if not self.root or not self.root.is_dir():return
  if hasattr(self, 'search_page') and self.search_page.winfo_exists():
   try: self.search_page.destroy()
   except tk.TclError: pass
  self.preview_token+=1
  if hasattr(self, 'explorer_page') and self.explorer_page.winfo_exists():
   self.explorer_page.pack_forget()
  self.search_page=tk.Frame(self,bg=BG_VOID);self.search_page.pack(fill='both',expand=True,padx=8,pady=8)
  self.search_page.grid_rowconfigure(0,weight=1);self.search_page.grid_columnconfigure(0,weight=0,minsize=350);self.search_page.grid_columnconfigure(1,weight=1);self.search_page.grid_columnconfigure(2,weight=0,minsize=188)
  
  # === لوحة المعاينة في صفحة البحث ===
  self.search_preview_area=tk.Frame(self.search_page,bg=BG_PANEL,highlightbackground=BORDER_DIM,highlightthickness=1,width=350);self.search_preview_area.grid(row=0,column=0,sticky='nsew',padx=(0,6));self.search_preview_area.grid_propagate(False);self.search_preview_area.grid_rowconfigure(1,weight=1);self.search_preview_area.grid_columnconfigure(0,weight=1)
  preview_head=tk.Frame(self.search_preview_area,bg=BG_HEADER);preview_head.grid(row=0,column=0,sticky='ew')
  tk.Label(preview_head,text='[ PREVIEW_BUFFER // معاينة وتفاصيل ]',bg=BG_HEADER,fg=ACCENT_MATRIX,font=(TERM_FONT,9,'bold'),anchor='e').pack(side='right',fill='x',expand=True,ipady=8,padx=10)
  ttk.Button(preview_head,text='×',width=3,command=self.toggle_preview_panel).pack(side='left',padx=5,pady=4)
  self.search_preview_image=tk.Canvas(self.search_preview_area,bg=BG_VOID,highlightthickness=0);self.search_preview_image.grid(row=1,column=0,sticky='nsew',padx=6,pady=6);self.search_preview_image.bind('<ButtonPress-1>',self.preview_pan_start);self.search_preview_image.bind('<B1-Motion>',self.preview_pan_move);self.search_preview_image.bind('<MouseWheel>',self.preview_wheel)
  self.search_preview_meta=tk.Label(self.search_preview_area,text='اختر نتيجة لمعاينتها.',bg=BG_PANEL,fg=FG_PRIMARY,font=(TERM_FONT,9),justify='right',anchor='ne',wraplength=330);self.search_preview_meta.grid(row=2,column=0,sticky='ew',padx=10,pady=(0,8))
  self.search_preview_related_strip=tk.Frame(self.search_preview_area,bg=BG_HEADER);self.search_preview_related_strip.grid(row=3,column=0,sticky='ew',padx=8,pady=(0,4));self.search_preview_related_strip.grid_remove()
  ctr=tk.Frame(self.search_preview_area,bg=BG_PANEL);ctr.grid(row=4,column=0,sticky='ew',padx=8,pady=(0,8))
  self.search_preview_zoom_out_btn=ttk.Button(ctr,text='−',width=3,command=lambda:self.zoom_preview(-.15))
  self.search_preview_zoom_in_btn=ttk.Button(ctr,text='＋',width=3,command=lambda:self.zoom_preview(.15))
  self.search_preview_print_btn=tk.Button(ctr,text=RLM+'🖨 طباعة',command=lambda:self.open_quick_print(paths=getattr(self,'preview_current_path',None)),bg=BG_HEADER,fg=FG_MUTED,activebackground=ACCENT_MATRIX,activeforeground=BG_VOID,disabledforeground=FG_MUTED,relief='solid',borderwidth=1,font=(TERM_FONT,8,'bold'),padx=7,pady=3,cursor='hand2',state='disabled')
  self.search_preview_cad_btn=tk.Button(ctr,text=RLM+'[🔍 عارض CAD التفاعلي]',command=lambda:self.open_cad_viewer(Path(self.preview_current_path)) if getattr(self,'preview_current_path',None) and hasattr(self,'open_cad_viewer') else None,bg=BG_SELECTED,fg=ACCENT_CYAN,activebackground=ACCENT_CYAN,activeforeground=BG_VOID,disabledforeground=FG_MUTED,relief='solid',borderwidth=1,font=(TERM_FONT,8,'bold'),padx=6,pady=3,cursor='hand2')
  self.search_preview_archive_btn=tk.Button(ctr,text=RLM+'[📦 تصفح الأرشيف]',command=lambda:self.open_archive_viewer(Path(self.preview_current_path)) if getattr(self,'preview_current_path',None) and hasattr(self,'open_archive_viewer') else None,bg=BG_SELECTED,fg=ACCENT_AMBER,activebackground=ACCENT_AMBER,activeforeground=BG_VOID,relief='solid',borderwidth=1,font=(TERM_FONT,8,'bold'),padx=6,pady=3,cursor='hand2')
  self.search_preview_page_prev_btn=ttk.Button(ctr,text='◀ صفحة',command=lambda:self.change_pdf_page(-1))
  self.search_preview_page_next_btn=ttk.Button(ctr,text='صفحة ▶',command=lambda:self.change_pdf_page(1))
  ttk.Button(ctr,text='[<-> ربط ملفات]',command=self.open_related_from_preview).pack(side='right',padx=3)
  self._sync_preview_print_btn(None)

  # === المنطقة الوسطى لصفحة البحث ===
  self.search_center=tk.Frame(self.search_page,bg=BG_VOID);self.search_center.grid(row=0,column=1,sticky='nsew');self.search_center.grid_columnconfigure(0,weight=1)
  head=tk.Frame(self.search_center,bg=BG_HEADER,highlightbackground=BORDER_DIM,highlightthickness=1);head.grid(row=0,column=0,sticky='ew')
  tk.Label(head,text='[ GREP_ENGINE // بحث المشروع ]',font=(TERM_FONT,12,'bold'),fg=ACCENT_MATRIX,bg=BG_HEADER).pack(side='right',padx=14,pady=9)
  ttk.Button(head,text='[← رجوع للملفات]',command=self.hide_search_page).pack(side='left',padx=8,pady=6)
  self.search_preview_toggle=ttk.Button(head,text='[◧ إخفاء المعاينة]',command=self.toggle_preview_panel);self.search_preview_toggle.pack(side='left',padx=4,pady=6)
  
  scope=tk.Frame(self.search_center,bg=BG_PANEL,highlightbackground=BORDER_DIM,highlightthickness=1);scope.grid(row=1,column=0,sticky='ew',pady=(5,6))
  tk.Label(scope,text=f'نتائج البحث محصورة في مشروع «{self.project}»',bg=BG_PANEL,fg=FG_PRIMARY,anchor='e',font=(TERM_FONT,9,'bold')).pack(side='right',padx=12,pady=6)
  tk.Label(scope,text='[SCOPE: FULL_PROJECT]',bg=BG_PANEL,fg=ACCENT_CYAN,font=(TERM_FONT,8,'bold')).pack(side='left',padx=12)
  
  with connect() as c:
   state=c.execute('select query,mode,file_type from project_search_state where project=?',(self.project,)).fetchone()
   self.search_cache=c.execute(FILE_ROWS_SQL,(self.project,)).fetchall()
   saved=c.execute('select query,mode from saved_searches where project=? order by created desc',(self.project,)).fetchall()
   history=c.execute('select query,mode from search_history where project=? order by searched_at desc limit 20',(self.project,)).fetchall()
  
  q,mode,kind=(state['query'],state['mode'],state['file_type']) if state else ('','all','كل النتائج')
  if initial_query is not None:
   q = str(initial_query)
  self.search_type=kind or 'كل النتائج';self.search_query=tk.StringVar(value=q or '');self.search_mode=tk.StringVar(value=normalize_search_mode(mode or 'all'));self.search_job=None;self.search_history_job=None
  
  bar=tk.Frame(self.search_center,bg=BG_PANEL,highlightbackground=ACCENT_MATRIX,highlightthickness=1)
  bar._rasd_natural_order = True
  bar.grid(row=2,column=0,sticky='ew',pady=(0,4))
  tk.Label(bar,text=RLM+'🔍 بحث:',bg=BG_PANEL,fg=ACCENT_CYAN,font=(TERM_FONT,10,'bold')).pack(side='right',padx=(8,4),pady=6)

  entry_wrap=tk.Frame(bar,bg=BG_VOID,highlightbackground=ACCENT_CYAN,highlightthickness=1)
  entry_wrap.pack(side='right',fill='x',expand=True,padx=6,pady=6)
  entry=tk.Entry(entry_wrap,textvariable=self.search_query,bg=BG_VOID,fg=ACCENT_MATRIX,insertbackground=ACCENT_MATRIX,relief='flat',borderwidth=0,font=(TERM_FONT,11,'bold'),justify='right')
  entry.pack(fill='both',expand=True,padx=8,pady=4)
  self._search_entry=entry

  ph_lbl=tk.Label(entry_wrap,text=RLM+'اكتب اسم الملف أو المسار أو الامتداد أو #الوسم...',bg=BG_VOID,fg=FG_MUTED,font=(TERM_FONT,9),cursor='xterm')
  def _sync_ph(*_):
   try:
    if not ph_lbl.winfo_exists():return
    if self.search_query.get():ph_lbl.place_forget()
    else:ph_lbl.place(relx=0.98,rely=0.5,anchor='e')
   except tk.TclError:pass
  ph_lbl.bind('<Button-1>',lambda _e:(entry.focus_set(),'break')[1])
  self.search_query.trace_add('write',_sync_ph)
  _sync_ph()

  tk.Button(bar,text=RLM+'مسح',command=lambda:(self.search_query.set(''),entry.focus_set()),bg=BG_HEADER,fg=FG_PRIMARY,activebackground=BG_SELECTED,activeforeground=ACCENT_MATRIX,relief='solid',borderwidth=1,font=(TERM_FONT,9,'bold'),padx=10,pady=4,cursor='hand2').pack(side='right',padx=3)
  tk.Button(bar,text=RLM+'★ حفظ البحث',command=self.save_search_bookmark,bg=BG_HEADER,fg=ACCENT_AMBER,activebackground=BG_SELECTED,activeforeground=ACCENT_AMBER,relief='solid',borderwidth=1,font=(TERM_FONT,9,'bold'),padx=10,pady=4,cursor='hand2').pack(side='left',padx=6)

  # شريط اختيار نطاق البحث التفاعلي (Search by pills)
  self.search_mode_bar=tk.Frame(self.search_center,bg=BG_PANEL,highlightbackground=BORDER_DIM,highlightthickness=1)
  self.search_mode_bar._rasd_natural_order=True
  self.search_mode_bar.grid(row=3,column=0,sticky='ew',pady=(0,5))
  mode_side='right' if is_rtl() else 'left'
  tk.Label(self.search_mode_bar,text=(RLM if is_rtl() else '')+tr('بحث في:'),bg=BG_PANEL,fg=FG_MUTED,font=(TERM_FONT,9,'bold')).pack(side=mode_side,padx=(8,6),pady=4)
  self.search_mode_pills={}
  for mode_key,mode_ar in SEARCH_MODES:
   pill_btn=tk.Button(
    self.search_mode_bar,
    text=(RLM if is_rtl() else '')+tr(mode_ar),
    command=lambda k=mode_key:self.set_search_mode(k),
    bg=BG_VOID,fg=FG_MUTED,activebackground=BG_SELECTED,activeforeground=ACCENT_MATRIX,
    relief='solid',borderwidth=1,font=(TERM_FONT,8,'bold'),padx=10,pady=2,cursor='hand2',
   )
   pill_btn.pack(side=mode_side,padx=3,pady=4)
   self.search_mode_pills[mode_key]=pill_btn
  self._sync_search_mode_pills()

  presets=tk.Frame(self.search_center,bg=BG_VOID);presets.grid(row=4,column=0,sticky='new',pady=(0,4));self.search_center.grid_rowconfigure(5,weight=1);tk.Label(presets,text='محفوظ:',bg=BG_VOID,fg=FG_MUTED,font=(TERM_FONT,9)).pack(side='right')
  self.saved_search_box=ttk.Combobox(presets,values=[f"{r['query']}  ·  {tr(_SEARCH_MODE_AR.get(normalize_search_mode(r['mode']),'الكل'))}" for r in saved],state='readonly',width=24,justify='right',style='Office.TCombobox');self.saved_search_box.pack(side='right',padx=5);self.saved_search_rows=list(saved);self.saved_search_box.bind('<<ComboboxSelected>>',self.load_search_bookmark)
  ttk.Button(presets,text='[× حذف المحفوظ]',command=self.delete_search_bookmark).pack(side='right',padx=3)
  tk.Label(presets,text='حديث:',bg=BG_VOID,fg=FG_MUTED,font=(TERM_FONT,9)).pack(side='right',padx=(10,2));self.history_rows=list(history);self.history_box=ttk.Combobox(presets,values=[f"{r['query']}  ·  {tr(_SEARCH_MODE_AR.get(normalize_search_mode(r['mode']),'الكل'))}" for r in history],state='readonly',width=30,justify='right',style='Office.TCombobox');self.history_box.pack(side='right',padx=4);self.history_box.bind('<<ComboboxSelected>>',self.load_search_history)

  # حاوية شريط فلاتر الأنواع + جدول النتائج
  self.search_results_container=tk.Frame(self.search_center,bg=BG_VOID)
  self.search_results_container.grid(row=5,column=0,sticky='nsew')
  self.search_results_container.grid_rowconfigure(1,weight=1)
  self.search_results_container.grid_columnconfigure(0,weight=1)

  self.search_filter_bar=tk.Frame(self.search_results_container,bg=BG_PANEL,highlightbackground=BORDER_DIM,highlightthickness=1)
  self.search_filter_bar._rasd_natural_order=True
  self.search_filter_bar.grid(row=0,column=0,sticky='ew',pady=(0,4))
  self.search_filter_bar.grid_columnconfigure(1,weight=1)

  s_right_meta=tk.Frame(self.search_filter_bar,bg=BG_PANEL)
  s_right_meta._rasd_natural_order=True
  s_right_meta.grid(row=0,column=0,sticky='w',padx=(8,4),pady=4)
  self._search_more_types_menu=tk.Menu(s_right_meta,tearoff=0,bg=BG_PANEL,fg=FG_PRIMARY,activebackground=BG_SELECTED,activeforeground=ACCENT_MATRIX,font=(TERM_FONT,9),borderwidth=1,relief='solid')
  self._search_more_types_btn=tk.Button(
   s_right_meta,text=(RLM if is_rtl() else '')+tr('أخرى ▾'),
   command=self._popup_search_more_types_menu,
   bg=BG_VOID,fg=FG_MUTED,activebackground=BG_SELECTED,activeforeground=ACCENT_CYAN,
   relief='solid',borderwidth=1,font=(TERM_FONT,8,'bold'),padx=8,pady=3,cursor='hand2',
  )
  self._search_more_types_btn.pack(side='left',padx=(0,4))

  self.search_filter_canvas=tk.Canvas(self.search_filter_bar,bg=BG_PANEL,height=34,highlightthickness=0)
  self.search_filter_canvas.grid(row=0,column=1,sticky='ew',padx=(4,4),pady=2)
  self.search_filter_canvas._no_global_scroll=True
  self.search_type_controls=tk.Frame(self.search_filter_canvas,bg=BG_PANEL)
  self.search_type_controls._rasd_natural_order=True
  self.search_filter_canvas.create_window((0,0),window=self.search_type_controls,anchor='nw')

  def _on_search_filter_configure(_event=None):
   if not self.search_filter_canvas.winfo_exists():return
   bbox=self.search_filter_canvas.bbox('all')
   if bbox:
    self.search_filter_canvas.configure(scrollregion=(0,0,max(bbox[2],self.search_filter_canvas.winfo_width()),34))
  self.search_type_controls.bind('<Configure>',_on_search_filter_configure)

  def _scroll_search_filter(event):
   if not self.search_filter_canvas.winfo_exists():return 'break'
   if self.search_type_controls.winfo_reqwidth()>self.search_filter_canvas.winfo_width()+4:
    self.search_filter_canvas.xview_scroll(int(-event.delta/120),'units')
   return 'break'
  self.search_filter_canvas.bind('<MouseWheel>',_scroll_search_filter)
  self.search_filter_canvas.bind('<Shift-MouseWheel>',_scroll_search_filter)

  self.search_results_frame=tk.Frame(self.search_results_container,bg=BG_PANEL,highlightbackground=BORDER_DIM,highlightthickness=1)
  self.search_results_frame.grid(row=1,column=0,sticky='nsew')
  self.search_results_frame.grid_rowconfigure(0,weight=1)
  self.search_results_frame.grid_columnconfigure(0,weight=1)
  self.search_tree=self.make_list(self.search_results_frame)
  self.search_tree.grid(row=0,column=0,sticky='nsew')
  s_ybar=ttk.Scrollbar(self.search_results_frame,orient='vertical',command=self.search_tree.yview);s_ybar.grid(row=0,column=1,sticky='ns')
  s_xbar=ttk.Scrollbar(self.search_results_frame,orient='horizontal',command=self.search_tree.xview);s_xbar.grid(row=1,column=0,sticky='ew')
  self.search_tree.configure(yscrollcommand=s_ybar.set,xscrollcommand=s_xbar.set)
  for tag_name in ('file_pdf','file_excel','file_word','file_cad','file_image','file_other'):
   self.search_tree.tag_configure(tag_name,background=BG_PANEL,foreground=FG_PRIMARY)
  self.search_tree.bind('<Double-1>',lambda e,tr=self.search_tree:self.open_file(Path(tr.selection()[0])) if tr.selection() else None)

  self.search_nb=_SearchNotebookShim(self)
  self.search_views={};self.search_tab_types={};self.search_tab_rows={};self._active_search_tab_title=''
  self.search_selection_bar,self.search_selection_label=self.make_selection_bar(self.search_center);self.search_selection_bar.grid(row=6,column=0,sticky='ew',pady=(5,0));self.search_selection_bar.grid_remove()
  self.search_status=tk.StringVar(value='');tk.Label(self.search_center,textvariable=self.search_status,bg=BG_HEADER,fg=ACCENT_MATRIX,anchor='e',font=(TERM_FONT,9,'bold')).grid(row=7,column=0,sticky='ew',pady=(4,0))
  
  # === القائمة الجانبية اليمنى لصفحة البحث ===
  rail=tk.Frame(self.search_page,bg=BG_VOID,highlightbackground=BORDER_DIM,highlightthickness=1,width=188);rail.grid(row=0,column=2,sticky='nsew',padx=(6,0));rail.grid_propagate(False)
  tk.Label(rail,text='// GREP_SCOPE',bg=BG_VOID,fg=FG_MUTED,font=(TERM_FONT,8,'bold')).pack(anchor='e',padx=12,pady=(13,2));tk.Label(rail,text=self.project,bg=BG_VOID,fg=ACCENT_CYAN,font=(TERM_FONT,10,'bold'),wraplength=168,anchor='e').pack(anchor='e',fill='x',padx=12,pady=(0,8))
  tk.Label(rail,text='[ التصفح ]',bg=BG_VOID,fg=FG_MUTED,font=(TERM_FONT,8,'bold')).pack(anchor='e',padx=12,pady=(1,3))
  def search_exit(kind,value=None):self.leave_search_for(kind,value)
  for label,kind in [('ملفات المجلدات','folder'),('ملفات المشروع','project')]:
   tk.Button(rail,text='▦  '+label,command=lambda k=kind:search_exit(k),anchor='e',bg=BG_VOID,fg=FG_PRIMARY,activebackground=BG_HOVER,activeforeground=ACCENT_MATRIX,relief='flat',font=(TERM_FONT,9),padx=11,pady=5,cursor='hand2').pack(fill='x',padx=6,pady=1)
  tk.Label(rail,text='[ الوصول السريع ]',bg=BG_VOID,fg=FG_MUTED,font=(TERM_FONT,8,'bold')).pack(anchor='e',padx=12,pady=(7,2))
  for label,kind in [('المفضلة','favorites'),('آخر ما فتحته','opened'),('أضيف حديثًا','added'),('سجل التغييرات','changes'),('شجرة الملفات المرتبطة','relations'),('شجرة الملفات كلها','all_relations'),('سلة المهملات','recycle_bin')]:
   tk.Button(rail,text='•  '+label,command=lambda k=kind:search_exit(k),anchor='e',bg=BG_VOID,fg=FG_PRIMARY,activebackground=BG_HOVER,activeforeground=ACCENT_MATRIX,relief='flat',font=(TERM_FONT,9),padx=11,pady=4,cursor='hand2').pack(fill='x',padx=6,pady=1)
  with connect() as c:
   search_specialties=sorted({r[0] for r in c.execute('select tag from folder_specialty_catalog where project=? union select distinct tag from folder_tags where project=?',(self.project,self.project))})
  if search_specialties:
   tk.Label(rail,text='[ التخصصات ]',bg=BG_VOID,fg=FG_MUTED,font=(TERM_FONT,8,'bold')).pack(anchor='e',padx=12,pady=(7,2))
   for tag in search_specialties[:5]:
    tk.Button(rail,text='>_ '+tag,command=lambda t=tag:search_exit('specialty',t),anchor='e',bg=BG_VOID,fg=ACCENT_CYAN,activebackground=BG_HOVER,relief='flat',font=(TERM_FONT,9),padx=11,pady=4,cursor='hand2').pack(fill='x',padx=6,pady=1)
  tk.Label(rail,text='نطاق النتائج: المشروع بالكامل',bg=BG_HEADER,fg=ACCENT_MATRIX,font=(TERM_FONT,8,'bold'),justify='right',anchor='e',padx=8,pady=6,wraplength=164).pack(fill='x',padx=6,pady=(6,0))
  tk.Label(rail,text='[ طرق البحث ]',bg=BG_VOID,fg=FG_MUTED,font=(TERM_FONT,8,'bold')).pack(anchor='e',padx=12,pady=(8,2))
  for mode_key,mode_ar in SEARCH_MODES:
   tk.Button(rail,text='⌕  '+mode_ar,command=lambda x=mode_key:self.set_search_mode(x),anchor='e',bg=BG_VOID,fg=FG_PRIMARY,activebackground=BG_HOVER,activeforeground=ACCENT_MATRIX,relief='flat',font=(TERM_FONT,9),padx=11,pady=4,cursor='hand2').pack(fill='x',padx=6,pady=1)
  tk.Frame(rail,bg=BORDER_DIM,height=1).pack(fill='x',padx=10,pady=7);tk.Label(rail,text='النتائج تتحدث أثناء الكتابة. اختر نوعًا من الفلاتر أعلى القائمة.',bg=BG_VOID,fg=FG_MUTED,font=(TERM_FONT,8),justify='right',wraplength=164).pack(anchor='e',padx=10)
  
  self.active_preview=(self.preview_image,self.preview_meta,self.preview_related_strip)
  self.preview_image=self.search_preview_image;self.preview_meta=self.search_preview_meta;self.preview_related_strip=self.search_preview_related_strip
  self.search_query.trace_add('write',self.schedule_search_results);self.search_mode.trace_add('write',self._on_search_mode_var_changed)
  entry.bind('<Return>',self.record_search_history);entry.bind('<Control-f>',lambda e:(entry.focus_set(),'break'));entry.bind('<Escape>',lambda e:(self.hide_search_page(),'break'))
  self.render_search_results();entry.focus_set();self.animate_window_in()
  self.after(40, lambda: entry.focus_set() if entry.winfo_exists() else None)

 def open_related_from_preview(self):
  p_str = getattr(self, 'preview_current_path', None)
  if not p_str:
   return messagebox.showinfo('الملفات المرتبطة', 'حدد ملفاً من النتائج أولاً لإدارة أو فتح ملفاته المرتبطة.', parent=self)
  p = Path(p_str)
  if p.is_file() and hasattr(self, 'manage_file_links'):
   self.manage_file_links(p)

 @timed_method('search.refresh_cache')
 def refresh_search_cache(self):
  with connect() as c:self.search_cache=c.execute(FILE_ROWS_SQL,(self.project,)).fetchall()

 def save_search_state(self):
  if not hasattr(self,'search_query') or not hasattr(self,'search_page') or not self.search_page.winfo_exists():return
  mode_key=normalize_search_mode(self.search_mode.get())
  with connect() as c:c.execute('insert into project_search_state(project,query,mode,file_type) values(?,?,?,?) on conflict(project) do update set query=excluded.query,mode=excluded.mode,file_type=excluded.file_type',(self.project,self.search_query.get(),mode_key,self.search_type))

 def load_search_bookmark(self,e=None):
  i=self.saved_search_box.current()
  if i>=0 and i<len(self.saved_search_rows):r=self.saved_search_rows[i];self.search_mode.set(normalize_search_mode(r['mode']));self.search_query.set(r['query']);self.record_search_history()

 def load_search_history(self,e=None):
  i=self.history_box.current()
  if i>=0 and i<len(self.history_rows):r=self.history_rows[i];self.search_mode.set(normalize_search_mode(r['mode']));self.search_query.set(r['query'])

 def save_search_bookmark(self):
  q=self.search_query.get().strip()
  if not q:return messagebox.showinfo('حفظ البحث','اكتب كلمة البحث أولًا.',parent=self)
  mode=normalize_search_mode(self.search_mode.get())
  with connect() as c:c.execute('insert or replace into saved_searches(project,query,mode,created) values(?,?,?,?)',(self.project,q,mode,stamp(time.time())))
  self.log_activity('حفظ بحث',f'تم حفظ البحث «{q[:300]}» · {_SEARCH_MODE_AR.get(mode,mode)}')
  with connect() as c:self.saved_search_rows=c.execute('select query,mode from saved_searches where project=? order by created desc',(self.project,)).fetchall()
  self.saved_search_box.configure(values=[f"{r['query']}  ·  {tr(_SEARCH_MODE_AR.get(normalize_search_mode(r['mode']),'الكل'))}" for r in self.saved_search_rows]);self.saved_search_box.current(0)

 def delete_search_bookmark(self):
  i=self.saved_search_box.current()
  if i<0 or i>=len(self.saved_search_rows):return
  r=self.saved_search_rows[i]
  with connect() as c:c.execute('delete from saved_searches where project=? and query=? and mode=?',(self.project,r['query'],r['mode']))
  self.log_activity('حذف بحث محفوظ',f'تم حذف البحث المحفوظ «{r["query"][:300]}» · {r["mode"]}')
  with connect() as c:self.saved_search_rows=c.execute('select query,mode from saved_searches where project=? order by created desc',(self.project,)).fetchall()
  self.saved_search_box.set('');self.saved_search_box.configure(values=[f"{x['query']}  ·  {tr(_SEARCH_MODE_AR.get(normalize_search_mode(x['mode']),'الكل'))}" for x in self.saved_search_rows])

 def record_search_history(self,e=None):
  q=self.search_query.get().strip()
  if q:
   mode=normalize_search_mode(self.search_mode.get())
   with connect() as c:c.execute('insert or replace into search_history(project,query,mode,searched_at) values(?,?,?,?)',(self.project,q,mode,stamp(time.time())))
   search_key=(self.project,q,mode)
   if getattr(self,'_last_activity_search',None)!=search_key:
    self.log_activity('بحث',f'بحث عن «{q[:300]}» · {_SEARCH_MODE_AR.get(mode,mode)}')
    self._last_activity_search=search_key
   with connect() as c:self.history_rows=c.execute('select query,mode from search_history where project=? order by searched_at desc limit 20',(self.project,)).fetchall()
   self.history_box.configure(values=[f"{r['query']}  ·  {tr(_SEARCH_MODE_AR.get(normalize_search_mode(r['mode']),'الكل'))}" for r in self.history_rows]);self.history_box.set('')
  self.save_search_state()

 def set_search_mode(self,mode_key):
  canonical=normalize_search_mode(mode_key)
  if self.search_mode.get()!=canonical:
   self.search_mode.set(canonical)
  else:
   self._sync_search_mode_pills()
   self.schedule_search_results()

 def _on_search_mode_var_changed(self,*_):
  self._sync_search_mode_pills()
  self.schedule_search_results()

 def _sync_search_mode_pills(self):
  pills=getattr(self,'search_mode_pills',None)
  if not pills:return
  active=normalize_search_mode(self.search_mode.get())
  for key,btn in pills.items():
   try:
    if not btn.winfo_exists():continue
    is_sel=(key==active)
    btn.configure(
     bg=BG_SELECTED if is_sel else BG_VOID,
     fg=ACCENT_MATRIX if is_sel else FG_MUTED,
     highlightbackground=ACCENT_MATRIX if is_sel else BORDER_DIM,
     font=(TERM_FONT,8,'bold'),
    )
   except tk.TclError:pass

 def search_mode_changed(self,e=None):self.schedule_search_results()

 def search_tab_changed(self,e=None):
  if getattr(self,'search_rendering',False):return
  self.save_search_state()
  title=getattr(self,'_active_search_tab_title','')
  if title:self.render_search_tab(title)

 def _popup_search_more_types_menu(self):
  btn=getattr(self,'_search_more_types_btn',None)
  menu=getattr(self,'_search_more_types_menu',None)
  if not btn or not menu or not btn.winfo_exists():return
  try:
   btn.update_idletasks()
   menu.tk_popup(btn.winfo_rootx(),btn.winfo_rooty()+btn.winfo_height())
  finally:
   try:menu.grab_release()
   except tk.TclError:pass

 def select_search_type(self,kind):
  self.search_type=kind or 'كل النتائج'
  self.save_search_state()
  all_rows=getattr(self,'_search_all_rows',None)
  if all_rows is not None:
   self.render_search_rows(all_rows,getattr(self,'_search_source_note',''))

 def launch_everything_search(self):
  exe=Path(getattr(sys,'_MEIPASS',BASE))/'Everything'/'Everything.exe'
  if not exe.exists():return self.show_search_page()
  try:
   root=self.root.resolve()
   if not is_project_path(root):raise ValueError('يمكن لـ Everything البحث داخل مجلدات المشاريع الموجودة في Log فقط')
   key=hashlib.sha256(str(root).casefold().encode('utf-8')).hexdigest()[:16]
   data=_everything_data_dir(key)
   ini=data/'Everything.ini';db=data/'Everything.db'
   if not ini.exists():ini.write_text('[Everything]\napp_data=0\nrun_as_admin=0\nindex_as_admin=0\nauto_include_fixed_volumes=0\nauto_include_removable_volumes=0\nauto_include_network_volumes=0\nallow_options=0\nallow_admin_options=0\nallow_plugins=0\nsearch_history_enabled=1\nsearch_history_keep_forever=1\nsearch_history_always_suggest=1\n',encoding='utf-8')
   local_exe=data/'Everything.exe';local_lng=data/'Everything.lng'
   for source,target in ((exe,local_exe),(exe.with_name('Everything.lng'),local_lng)):
    if source.exists() and (not target.exists() or target.stat().st_size!=source.stat().st_size):
     try:shutil.copy2(source,target)
     except OSError:pass
   if not local_exe.exists():local_exe=exe
   if ini.exists():
    content=ini.read_text(encoding='utf-8',errors='replace')
    for setting in ('search_history_enabled=1','search_history_keep_forever=1','search_history_always_suggest=1'):
     name,value=setting.split('=',1);lines=content.splitlines();match=[i for i,line in enumerate(lines) if line.strip().split('=',1)[0].casefold()==name.casefold()]
     if match:lines[match[-1]]=setting
     else:lines.append(setting)
     content='\n'.join(lines)+'\n'
    ini.write_text(content,encoding='utf-8')
   self.explorer_page.pack_forget();self.everything_page=tk.Frame(self,bg=BG_VOID);self.everything_page.pack(fill='both',expand=True,padx=10,pady=8)
   head=tk.Frame(self.everything_page,bg=BG_HEADER,highlightbackground=BORDER_DIM,highlightthickness=1);head.pack(fill='x');tk.Label(head,text=f'بحث Everything داخل {self.project}',font=(TERM_FONT,13,'bold'),fg=ACCENT_MATRIX,bg=BG_HEADER).pack(side='right',padx=18,pady=10);ttk.Button(head,text='[← الرجوع للمجلد]',command=self.hide_everything_page).pack(side='left',padx=12,pady=7)
   self.everything_host=tk.Frame(self.everything_page,bg=BG_PANEL,highlightbackground=BORDER_DIM,highlightthickness=1);self.everything_host.pack(fill='both',expand=True,pady=(8,0));self.everything_key=key;self.everything_status=tk.StringVar(value='جارٍ فتح واجهة البحث وفهرسة ملفات هذا المشروع...');tk.Label(self.everything_page,textvariable=self.everything_status,anchor='e',bg=BG_VOID,fg=FG_MUTED,font=(TERM_FONT,9)).pack(fill='x')
   instance='OfficeLogSearch_'+key
   with connect() as c:extensions=[r[0] for r in c.execute('select distinct ext from files where project=? and ext is not null and ext<>\'\'',(self.project,))]
   self.everything_launch=(local_exe,instance,ini,db,data,root,extensions);self.everything_instance=instance;self.everything_data=data;self.everything_exe=local_exe
   self.everything_attempts=0;self.everything_exe_path=str(local_exe.resolve())
   self.everything_exit_proc=subprocess.Popen([str(local_exe),'-instance',instance,'-exit','-wait'],cwd=str(data),stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
   self.after(100,self.start_everything_instance)
  except Exception as e:messagebox.showerror('تعذر تشغيل Everything',str(e),parent=self)

 def start_everything_instance(self):
  if not hasattr(self,'everything_host') or not self.everything_host.winfo_exists():return
  if self.everything_exit_proc and self.everything_exit_proc.poll() is None:
   self.everything_attempts+=1
   if self.everything_attempts>60:
    self.everything_status.set('تعذر إغلاق جلسة البحث السابقة. ارجع للمجلد ثم أعد فتح البحث.')
    return
   self.after(100,self.start_everything_instance);return
  try:
   exe,instance,ini,db,data,root,extensions=self.everything_launch
   sync_everything_filters(data,instance,extensions)
   self.everything_proc=subprocess.Popen([str(exe),'-instance',instance,'-config',str(ini),'-db',str(db),'-no-auto-index','-volumes','','-folders',str(root),'-no-menu','-no-folders-sidebar','-bookmarks-sidebar','-filters-sidebar','-focus-search','-details','-sort','Name','-sort-ascending'],cwd=str(data))
   self.everything_attempts=0;self.after(250,self.attach_everything_window)
  except Exception as e:self.everything_status.set(f'تعذر تشغيل Everything: {e}')

 def attach_everything_window(self):
  if not hasattr(self,'everything_host') or not self.everything_host.winfo_exists():return
  key='OfficeLogSearch_'+str(self.everything_key);found=[];user32=ctypes.windll.user32;target_pid=self.everything_proc.pid if self.everything_proc else 0;target_exe=os.path.normcase(os.path.abspath(getattr(self,'everything_exe_path','')))
  remembered=self.everything_windows.get(key)
  if remembered and user32.IsWindow(remembered):found.append(remembered)
  enum_type=ctypes.WINFUNCTYPE(ctypes.c_bool,ctypes.c_void_p,ctypes.c_void_p)
  def visit(hwnd,_):
   if not user32.IsWindowVisible(hwnd):return True
   n=user32.GetWindowTextLengthW(hwnd)
   if not n:return True
   title=ctypes.create_unicode_buffer(n+1);user32.GetWindowTextW(hwnd,title,n+1)
   pid=ctypes.c_ulong();user32.GetWindowThreadProcessId(hwnd,ctypes.byref(pid))
   matches=key in title.value or (target_pid and pid.value==target_pid)
   if not matches and target_exe:
    kernel32=ctypes.windll.kernel32;handle=kernel32.OpenProcess(0x1000,False,pid.value)
    if handle:
     size=ctypes.c_ulong(32768);path=ctypes.create_unicode_buffer(size.value)
     try:matches=bool(kernel32.QueryFullProcessImageNameW(handle,0,path,ctypes.byref(size))) and os.path.normcase(os.path.abspath(path.value))==target_exe
     finally:kernel32.CloseHandle(handle)
   if matches:found.append(hwnd);return False
   return True
  if not found:user32.EnumWindows(enum_type(visit),0)
  if not found:
   self.everything_attempts+=1
   if self.everything_proc and self.everything_proc.poll() is not None and self.everything_attempts>12:
    self.everything_status.set('تعذر إظهار نافذة البحث. اضغط رجوع ثم أعد فتح البحث.')
    ttk.Button(self.everything_page,text='إعادة المحاولة',command=self.launch_everything_search).pack(anchor='e',pady=6)
    return
   if self.everything_attempts>80:
    self.everything_status.set('استغرق فتح البحث وقتًا أطول من المتوقع. اضغط رجوع ثم أعد المحاولة.')
    return
   self.after(250,self.attach_everything_window);return
  hwnd=found[0];self.everything_hwnd=hwnd;self.everything_windows[key]=hwnd;parent=self.everything_host.winfo_id();user32.SetParent(hwnd,parent)
  GWL_STYLE=-16;style=user32.GetWindowLongW(hwnd,GWL_STYLE);remove=0x80000000|0x00C00000|0x00040000|0x00080000|0x00020000|0x00010000;style=(style&~remove)|0x40000000|0x10000000;user32.SetWindowLongW(hwnd,GWL_STYLE,style);self.everything_host.bind('<Configure>',self.resize_everything_window);self.resize_everything_window();user32.ShowWindow(hwnd,5);self.everything_status.set('بحث سريع داخل ملفات المشروع المفتوح فقط')

 def resize_everything_window(self,event=None):
  if self.everything_hwnd and self.everything_host.winfo_exists():
   user32=ctypes.windll.user32;user32.MoveWindow(self.everything_hwnd,0,0,max(1,self.everything_host.winfo_width()),max(1,self.everything_host.winfo_height()),True)

 def hide_everything_page(self):
  if self.everything_hwnd:
   hwnd=self.everything_hwnd;user32=ctypes.windll.user32;user32.ShowWindow(hwnd,0);user32.SetParent(hwnd,0);user32.PostMessageW(hwnd,0x0010,0,0);self.everything_hwnd=None;self.everything_windows.clear()
  self.stop_everything_instance()
  if hasattr(self,'everything_page'):self.everything_page.destroy()
  self.explorer_page.pack(fill='both',expand=True,padx=8,pady=8);self.status.set('تم الرجوع إلى ملفات المشروع')

 def prepare_everything_search(self,requested_root=None):
  if os.name!='nt':raise RuntimeError('بحث Everything متاح على Windows فقط')
  resource=Path(getattr(sys,'_MEIPASS',BASE))/'Everything';source_exe=resource/'Everything.exe';source_cli=resource/'es.exe'
  if not source_exe.is_file() or not source_cli.is_file():raise FileNotFoundError('ملفات محرك Everything غير موجودة بجوار البرنامج')
  root=Path(requested_root or self.root).resolve()
  if not is_project_path(root):raise ValueError('يمكن لـ Everything البحث داخل مجلدات المشاريع الموجودة في Log فقط')
  key=hashlib.sha256(str(root).casefold().encode('utf-8')).hexdigest()[:16];instance='OfficeLogSearch_'+key;data=_everything_data_dir(key)
  local_exe=data/'Everything.exe';ini=data/'Everything.ini';db=data/'Everything.db'
  with self.search_engine_lock:
   if self.everything_key==key and self.everything_proc and self.everything_proc.poll() is None:
    return local_exe,source_cli,instance,data,root
   if self.everything_instance and self.everything_instance!=instance:self.stop_everything_instance()
   if not local_exe.exists() or local_exe.stat().st_size!=source_exe.stat().st_size:shutil.copy2(source_exe,local_exe)
   if not ini.exists():ini.write_text('[Everything]\napp_data=0\nrun_as_admin=0\nindex_as_admin=0\nauto_include_fixed_volumes=0\nauto_include_removable_volumes=0\nauto_include_network_volumes=0\n',encoding='utf-8')
   if db.exists():
    try:subprocess.run([str(local_exe),'-instance',instance,'-exit','-wait'],cwd=str(data),stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=10,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),check=False)
    except (OSError,subprocess.TimeoutExpired):pass
   flags=getattr(subprocess,'CREATE_NO_WINDOW',0)
   args=[str(local_exe),'-instance',instance,'-config',str(ini),'-db',str(db),'-no-auto-index','-volumes','','-folders',str(root),'-startup']
   self.everything_proc=subprocess.Popen(args,cwd=str(data),stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=flags)
   self.everything_key=key;self.everything_instance=instance;self.everything_data=data;self.everything_exe=local_exe;self.everything_cli=source_cli;self.everything_root=root
  return local_exe,source_cli,instance,data,root

 def search_row_matches(self,row,term,mode):
  if is_task_internal_artifact(row.get('path') or ''):return False
  query=(term or '').strip().casefold()
  if not query:return True
  mode_key=normalize_search_mode(mode)
  name=str(row.get('name') or '')
  rel=str(row.get('rel') or '')
  ext=str(row.get('ext') or '')
  tags=str(row.get('tags') or '')
  if mode_key=='name':source=name
  elif mode_key=='path':source=rel
  elif mode_key=='ext':
   source=ext
   query=query.lstrip('*.')
  elif mode_key=='tag':source=tags
  else:source=' '.join((name,rel,ext,tags,str(row.get('description') or '')))
  terms=[phrase or word for phrase,word in re.findall(r'"([^"]+)"|(\S+)',query)]
  if not terms:terms=[query]
  folded=source.casefold()
  return all(term in folded for term in terms)

 def search_rows_sql(self,project,term,mode,limit=10000):
  """بديل محلي سريع للبحث: يفلتر داخل SQLite بدل تحميل كل ملفات المشروع في الذاكرة."""
  query=(term or '').strip().casefold()
  if not query:
   with connect() as c:rows=[dict(r) for r in c.execute(FILE_ROWS_SQL,(project,)).fetchall()]
   return [r for r in rows if not is_task_internal_artifact(r.get('path') or '')][:limit]
  mode_key=normalize_search_mode(mode)
  terms=[phrase or word for phrase,word in re.findall(r'"([^"]+)"|(\S+)',query)] or [query]
  def like(value):
   return '%'+value.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')+'%'
  where=['f.project=?'];params=[project]
  for item in terms:
   if mode_key=='name':
    where.append("lower(f.name) LIKE ? ESCAPE '\\'");params.append(like(item))
   elif mode_key=='path':
    where.append("lower(f.rel) LIKE ? ESCAPE '\\'");params.append(like(item))
   elif mode_key=='ext':
    where.append("lower(f.ext) LIKE ? ESCAPE '\\'");params.append(like(item.lstrip('*.')))
   elif mode_key=='tag':
    where.append("EXISTS (SELECT 1 FROM tags tg WHERE lower(tg.path)=lower(f.path) AND lower(tg.tag) LIKE ? ESCAPE '\\')");params.append(like(item))
   else:
    where.append("(lower(f.name) LIKE ? ESCAPE '\\' OR lower(f.rel) LIKE ? ESCAPE '\\' OR lower(f.ext) LIKE ? ESCAPE '\\' OR EXISTS (SELECT 1 FROM tags tg WHERE lower(tg.path)=lower(f.path) AND lower(tg.tag) LIKE ? ESCAPE '\\'))")
    params.extend([like(item)]*4)
  sql=("SELECT f.path,f.rel,f.name,f.ext,f.size,f.mtime,f.last_open,"
       "group_concat(t.tag,' ') tags FROM files f LEFT JOIN tags t ON lower(t.path)=lower(f.path) "
       "WHERE "+' AND '.join(where)+" GROUP BY f.path ORDER BY f.name COLLATE NOCASE LIMIT ?")
  params.append(int(limit))
  with connect() as c:rows=[dict(r) for r in c.execute(sql,params).fetchall()]
  return [r for r in rows if not is_task_internal_artifact(r.get('path') or '')]

 def everything_search_worker(self,token,term,mode,root):
  temp_csv=None
  try:
   local_exe,cli,instance,data,root=self.prepare_everything_search(root)
   temp_csv=data/f'search-{secrets.token_hex(8)}.csv'
   args=[str(cli),'-instance',instance,'-timeout','20000','-path',str(root),'-full-path','-count','10000','-export-csv',str(temp_csv),'-utf8-bom']
   mode_key=normalize_search_mode(mode)
   search_text=term
   if mode_key=='ext':
    extension=term.strip().lower().lstrip('*.')
    search_text='ext:'+extension if extension else ''
   elif mode_key in ('all','path'):
    args.append('-match-path')
   if search_text:args.extend(['-search',search_text])
   result=subprocess.run(args,cwd=str(data),stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,timeout=28,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),check=False)
   if result.returncode not in (0,9):
    detail=result.stderr.decode('utf-8','replace').strip()[:180] if result.stderr else f'رمز الخطأ {result.returncode}'
    raise RuntimeError(detail or 'تعذر الاتصال بمحرك البحث')
   paths=[]
   if temp_csv.is_file():
    root_text=os.path.normcase(str(root))
    with temp_csv.open('r',encoding='utf-8-sig',errors='replace',newline='') as f:
     for row in csv.reader(f):
      for value in row:
       value=value.strip().strip('"')
       if not value or not os.path.isabs(value):continue
       try:
        p=Path(value).resolve()
        if os.path.commonpath((root_text,os.path.normcase(str(p))))!=root_text:continue
       except (OSError,ValueError):continue
       if p.is_file() and not is_task_internal_artifact(p):paths.append(p)
       break
   with connect() as c:indexed=c.execute(FILE_ROWS_SQL,(root.name,)).fetchall()
   by_path={os.path.normcase(r['path']):dict(r) for r in indexed};rows=[];seen=set()
   for p in paths:
    key=os.path.normcase(str(p))
    if key in seen:continue
    seen.add(key);item=by_path.get(key)
    if item is None:
     try:st=p.stat();rel=p.relative_to(root).as_posix()
     except (OSError,ValueError):continue
     item={'path':str(p),'project':root.name,'rel':rel,'name':p.name,'ext':p.suffix.lower(),'size':st.st_size,'mtime':st.st_mtime,'last_open':None,'tags':''}
    rows.append(item)
   if mode_key=='all':
    for r in indexed:
     item=dict(r)
     if self.search_row_matches(item,term,'tag') and os.path.normcase(item['path']) not in seen:
      seen.add(os.path.normcase(item['path']));rows.append(item)
   rows=[r for r in rows if self.search_row_matches(r,term,mode_key)]
   note=f'محرك Everything · {len(rows):,} نتيجة داخل هذا المشروع'
   if len(rows)>=10000:note+=' · يعرض أول 10,000 نتيجة'
   self.searchq.put((token,rows,note))
  except Exception as exc:
   rows=[]
   try:
    rows=self.search_rows_sql(root.name,term,mode_key)
   except Exception:
    rows=[]
    try:
     with connect() as c:rows=[dict(r) for r in c.execute(FILE_ROWS_SQL,(root.name,)).fetchall()]
     rows=[r for r in rows if not is_task_internal_artifact(r['path'])]
     rows=[r for r in rows if self.search_row_matches(r,term,mode_key)]
    except Exception:rows=[]
   note='بحث محلي احتياطي · محرك Everything غير متاح: '+str(exc)[:100]
   if len(rows)>=10000:note+=' · يعرض أول 10,000 نتيجة'
   self.searchq.put((token,rows,note))
  finally:
   if temp_csv:
    try:temp_csv.unlink(missing_ok=True)
    except OSError:pass

 @timed_method('search.render_results')
 def render_search_results(self,*_):
  if not hasattr(self,'search_results_frame') or not self.search_results_frame.winfo_exists():return
  term=self.search_query.get().strip().casefold();mode=normalize_search_mode(self.search_mode.get());rows=[dict(r) for r in getattr(self,'search_cache',[])]
  self.search_serial+=1;token=self.search_serial
  if self.search_future and not self.search_future.done():self.search_future.cancel()
  if term and mode!='tag':
   self.search_status.set('[SEARCHING...] جارٍ البحث بمحرك Everything داخل المشروع…')
   self.search_future=self.search_executor.submit(self.everything_search_worker,token,term,mode,self.root.resolve())
   return
  if term:
   try:rows=self.search_rows_sql(self.project,term,mode)
   except Exception:rows=[r for r in rows if self.search_row_matches(r,term,mode)]
  self.render_search_rows(rows,'الفهرس المحلي'+(' · بحث بالهاشتاج' if term else ''))

 def render_search_rows(self,rows,source_note=''):
  if not hasattr(self,'search_results_frame') or not self.search_results_frame.winfo_exists():return
  term=self.search_query.get().strip();mode_key=normalize_search_mode(self.search_mode.get())
  mode_label=tr(_SEARCH_MODE_AR.get(mode_key,'الكل'))
  rows=[dict(r) for r in rows]
  
  try:
   with connect() as c:
    linked_rows = c.execute("SELECT path1 FROM file_links UNION SELECT path2 FROM file_links").fetchall()
    linked_paths_set = {os.path.normcase(str(Path(r[0]).resolve())) for r in linked_rows if r[0]}
    fav_rows = c.execute("SELECT path FROM favorites WHERE project=?", (self.project,)).fetchall()
    favorite_paths_set = {os.path.normcase(str(Path(r[0]).resolve())) for r in fav_rows if r[0]}
   try:
    import relation_store
    linked_paths_set |= relation_store.all_linked_paths(self.project)
   except Exception:
    pass
  except Exception:
   linked_paths_set = set()
   favorite_paths_set = set()

  sorted_rows=sorted(rows,key=lambda x:(self.search_sort_key(x),str(x.get('rel') or '').casefold()),reverse=self.sort_desc)
  self._search_all_rows=sorted_rows
  self._search_source_note=source_note

  primary_types=('لوحات CAD','PDF','Excel','Word','الصور')
  type_counts={}
  for r in sorted_rows:
   k=classify(r.get('ext') or '')
   type_counts[k]=type_counts.get(k,0)+1
  order=lambda x:(x not in primary_types,x.casefold())
  shown_labels=['كل النتائج']+[t for t in primary_types if type_counts.get(t,0)>0]
  other_labels=sorted([k for k in type_counts if k not in primary_types],key=order)
  labels=shown_labels+other_labels
  if self.search_type not in labels:self.search_type='كل النتائج'

  self._search_render_generation=getattr(self,'_search_render_generation',0)+1
  for job in getattr(self,'_search_render_jobs',{}).values():
   try:self.after_cancel(job)
   except tk.TclError:pass
  self._search_render_jobs={}
  self.search_rendering=True

  if hasattr(self,'search_type_controls') and self.search_type_controls.winfo_exists():
   for w in self.search_type_controls.winfo_children():w.destroy()
   for label in shown_labels:
    cnt=len(sorted_rows) if label=='كل النتائج' else type_counts.get(label,0)
    self.make_filter_pill(self.search_type_controls,label,cnt,label==self.search_type,lambda value=label:self.select_search_type(value))

  if hasattr(self,'_search_more_types_menu') and hasattr(self,'_search_more_types_btn'):
   self._search_more_types_menu.delete(0,'end')
   if other_labels:
    for label in other_labels:
     cnt=type_counts.get(label,0)
     disp=(RLM if is_rtl() else '')+f'{tr(label)} · {cnt:,}'
     self._search_more_types_menu.add_command(label=disp,command=lambda value=label:self.select_search_type(value))
    if self.search_type in other_labels:
     self._search_more_types_btn.configure(
      text=(RLM if is_rtl() else '')+f'{tr(self.search_type)} · {type_counts[self.search_type]:,} ▾',
      bg=BG_SELECTED,fg=ACCENT_CYAN,
     )
    else:
     more_word=tr('أخرى ▾').replace('▾','').strip()
     self._search_more_types_btn.configure(
      text=(RLM if is_rtl() else '')+f'{more_word} ({len(other_labels)}) ▾',
      bg=BG_VOID,fg=FG_MUTED,
     )
    if not self._search_more_types_btn.winfo_manager():
     self._search_more_types_btn.pack(side='left',padx=(0,4))
   else:
    self._search_more_types_btn.pack_forget()

  self.search_views={};self.search_tab_types={};self.search_tab_rows={};self.search_tab_rendered=set()
  self._search_badges=(favorite_paths_set,linked_paths_set)
  active_title=''
  for kind in labels:
   subset=sorted_rows if kind=='كل النتائج' else [r for r in sorted_rows if classify(r.get('ext') or '')==kind]
   title=f'{kind} · {len(subset):,}'
   self.search_views[title]=self.search_tree;self.search_tab_types[title]=kind;self.search_tab_rows[title]=subset
   if kind==self.search_type:active_title=title
  if not active_title and labels:
   active_title=f'{labels[0]} · {len(sorted_rows):,}'
  self._active_search_tab_title=active_title
  self.search_rendering=False
  if active_title:
   self.render_search_tab(active_title)
  self.search_status.set(f'>_ {len(rows):,} نتيجة في {self.project}  |  {source_note}  |  بحث في {mode_label}'+(f' عن «{term}»' if term else ''))
  self.title(f'Rasd // Search [{len(rows):,} results] // {self.project}')

 def render_search_tab(self,title):
  """يرسم نتائج النوع المختار في جدول البحث على دفعات حتى لا تتجمد الواجهة."""
  tree=self.search_views.get(title) or getattr(self,'search_tree',None);subset=self.search_tab_rows.get(title)
  if tree is None or subset is None or title in self.search_tab_rendered:return
  self.search_tab_rendered.add(title)
  try:
   if tree.winfo_exists():
    children=tree.get_children()
    if children:tree.delete(*children)
  except tk.TclError:return
  favorite_paths_set,linked_paths_set=getattr(self,'_search_badges',(set(),set()))
  generation=getattr(self,'_search_render_generation',0)
  jobs=getattr(self,'_search_render_jobs',None)
  if jobs is None:self._search_render_jobs={};jobs=self._search_render_jobs
  old=jobs.pop(title,None)
  if old:
   try:self.after_cancel(old)
   except tk.TclError:pass
  chunk=500

  def render_slice(start,end):
   for r in subset[start:end]:
    try:
     p_str = str(r['path'])
     rowtag=self.file_row_tag(p_str)
     if rowtag.startswith('file_ext_'):tree.tag_configure(rowtag,background=BG_PANEL,foreground=FG_PRIMARY)
     norm_p = os.path.normcase(str(Path(p_str).resolve()))
     badges = []
     if norm_p in favorite_paths_set: badges.append('[*]')
     if norm_p in linked_paths_set: badges.append('<->')
     name_txt = '  ' + (' '.join(badges) + ' ' if badges else '') + str(r.get('name') or '')
     opened_raw = r.get('last_open')
     opened_fmt = (' ' + str(opened_raw)[:16] + ' ') if opened_raw else '—'
     mtime_fmt = ' ' + stamp(r.get('mtime') or 0) + ' '
     tree.insert('','end',iid=p_str,values=(name_txt,'[ ]',r.get('ext') or 'ملف',sizefmt(r.get('size') or 0),mtime_fmt,opened_fmt,tag_badges(r.get('tags') or ''),r.get('rel') or ''),image=self.file_icon_image(p_str),tags=(rowtag,))
    except tk.TclError:continue

  def render_chunk(start):
   if generation!=getattr(self,'_search_render_generation',0):return
   try:
    if not tree.winfo_exists():return
   except tk.TclError:return
   end=min(start+chunk,len(subset))
   render_slice(start,end)
   if end<len(subset):
    try:jobs[title]=self.after(1,lambda:render_chunk(end))
    except tk.TclError:return
   else:
    jobs.pop(title,None)

  render_chunk(0)

 def search_sort_key(self,r):
  fields={'name':str(r.get('name') or '').casefold(),'type':str(r.get('ext') or '').casefold(),'size':r.get('size') or 0,'mtime':r.get('mtime') or 0,'opened':r.get('last_open') or '', 'tags':str(r.get('tags') or '').casefold(),'path':str(r.get('rel') or '').casefold()}
  return fields.get(self.sort_col,str(r.get('name') or '').casefold())

 def schedule_search_results(self,*_):
  if getattr(self,'search_job',None):
   try: self.after_cancel(self.search_job)
   except tk.TclError: pass
  if getattr(self,'search_history_job',None):
   try: self.after_cancel(self.search_history_job)
   except tk.TclError: pass
  self.search_job=self.after(130,self.render_search_results)
  self.search_history_job=self.after(900,self.record_search_history)