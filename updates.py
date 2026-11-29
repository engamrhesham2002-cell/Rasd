# Rasd - فحص وتنزيل تحديثات البرنامج من GitHub (ستايل التيرمينال الداكن)
from common import *
from update_utils import *
from storage import *

class UpdatesMixin:
 def _fetch_latest_release(self):
  request=urllib.request.Request(LATEST_RELEASE_API,headers={'Accept':'application/vnd.github+json','User-Agent':'Rasd-Desktop-Updater','X-GitHub-Api-Version':'2022-11-28'})
  with urllib.request.urlopen(request,timeout=10) as response:data=json.loads(response.read(2_000_000).decode('utf-8'))
  if data.get('draft') or data.get('prerelease'):raise ValueError('GitHub returned a draft or prerelease as the latest release.')
  tag=str(data.get('tag_name',''))
  match=re.search(r'v?(\d+(?:\.\d+){1,3})',tag,re.IGNORECASE)
  if not match:match=re.search(r'(\d+)',tag)
  if not match:raise ValueError('Release version is missing or invalid.')
  
  ver_str=match.group(1)
  version=tuple(int(part) for part in ver_str.split('.'))
  assets=data.get('assets') or []
  return {'tag':tag,'version':version,'name':str(data.get('name') or tag),'body':str(data.get('body') or ''),'html_url':str(data.get('html_url') or ''),'assets':assets}

 def check_for_updates(self,manual=False):
  if self._update_check_running:
   if manual:messagebox.showinfo('التحديثات','جارٍ بالفعل فحص الإصدارات.',parent=self)
   return
  self._update_check_running=True
  future=self.update_executor.submit(self._fetch_latest_release)
  future.add_done_callback(lambda done:self.updateq.put(('release',manual,done)))

 def _update_version_tuple(self):
  clean_ver=re.sub(r'[^0-9.]','',APP_VERSION)
  parts=[int(p) for p in clean_ver.split('.') if p.isdigit()]
  return tuple(parts) if parts else (0, 40)

 def _release_asset(self, release):
  for asset in release['assets']:
   name = str(asset.get('name', ''))
   if name.lower().endswith('.exe') and asset.get('state', 'uploaded') == 'uploaded':
    return 'standard', asset
  return 'standard', None

 def _handle_update_check(self,manual,future):
  self._update_check_running=False
  try:release=future.result()
  except Exception as exc:
   if manual:messagebox.showwarning('تعذر فحص التحديثات',f'تعذر الاتصال بـ GitHub الآن. تحقق من الإنترنت وحاول مرة أخرى.\n\n{str(exc)[:240]}',parent=self)
   return
  
  if release['version']<=self._update_version_tuple():
   if manual:messagebox.showinfo('التحديثات','أنت تستخدم أحدث إصدار من Rasd.',parent=self)
   return
  try:
   with connect() as c:row=c.execute("select value from app_settings where key='updates_snooze_until'").fetchone()
   if not manual and row and float(row['value'])>time.time():return
  except (OSError,ValueError,TypeError,sqlite3.Error):pass
  mode,asset=self._release_asset(release)
  self._show_update_dialog(release,mode,asset)

 def _release_inline_text(self,text):
  """يُزيل تنسيق Markdown السطري مع إبقاء النص نفسه."""
  value=str(text or '')
  value=re.sub(r'!\[([^\]]*)\]\([^)]*\)',r'\1',value)
  value=re.sub(r'\[([^\]]+)\]\([^)]*\)',r'\1',value)
  value=re.sub(r'`+([^`]*)`+',r'\1',value)
  value=re.sub(r'\*\*([^*]+)\*\*',r'\1',value)
  value=re.sub(r'__([^_]+)__',r'\1',value)
  value=re.sub(r'~~([^~]+)~~',r'\1',value)
  value=re.sub(r'(?<![\w*])\*([^*\n]+)\*(?![\w*])',r'\1',value)
  value=re.sub(r'<[^>]+>','',value)
  return re.sub(r'[ \t]+',' ',value).strip()

 def _release_note_lines(self,body):
  """يحوّل Markdown ملاحظات الإصدار إلى قائمة (نوع، سطر) للعرض المنسّق."""
  text=str(body or '').replace('\r\n','\n').replace('\r','\n').strip()
  lines=[]
  for raw in text.split('\n'):
   stripped=raw.strip()
   if not stripped:
    if lines and lines[-1][0]!='blank':lines.append(('blank',''))
    continue
   if re.fullmatch(r'([-*_])\1{2,}',stripped):
    lines.append(('meta','─'*30));continue
   heading=re.match(r'^(#{1,6})\s+(.+)$',stripped)
   if heading:
    level=len(heading.group(1));title=self._release_inline_text(heading.group(2))
    if level==1:continue
    lines.append(('head' if level==2 else 'sub',title));continue
   bullet=re.match(r'^[-*+]\s+(.+)$',stripped)
   if bullet:
    lines.append(('bullet',self._release_inline_text(bullet.group(1))));continue
   numbered=re.match(r'^(\d+)[.)]\s+(.+)$',stripped)
   if numbered:
    lines.append(('bullet',numbered.group(1)+'. '+self._release_inline_text(numbered.group(2))));continue
   lines.append(('body',self._release_inline_text(stripped)))
  while lines and lines[0][0]=='blank':lines.pop(0)
  while lines and lines[-1][0]=='blank':lines.pop()
  return lines or [('body','يتضمن هذا الإصدار تحسينات وإصلاحات جديدة.')]

 def _show_update_dialog(self,release,mode,asset):
  if not self.winfo_exists():return
  dialog=tk.Toplevel(self);dialog.title('تحديث Rasd');dialog.configure(bg=BG_VOID);dialog.resizable(True,True);dialog.minsize(600,560);dialog.transient(self);dialog.grab_set()
  card=tk.Frame(dialog,bg=BG_PANEL,highlightbackground=ACCENT_MATRIX,highlightthickness=1);card.pack(fill='both',expand=True,padx=14,pady=14)
  tk.Label(card,text=RLM+'[ SYSTEM_UPDATE_AVAILABLE ] إصدار جديد من Rasd جاهز للتثبيت',bg=BG_PANEL,fg=ACCENT_MATRIX,font=(TERM_FONT,11,'bold'),wraplength=610,justify='right').pack(fill='x',padx=20,pady=(18,7),anchor='e')
  tk.Label(card,text=RLM+f'إصدار جديد متاح: {release["tag"]}   |   إصدارك الحالي: {APP_VERSION}',bg=BG_PANEL,fg=ACCENT_CYAN,font=(TERM_FONT,9,'bold'),justify='right').pack(fill='x',padx=20,pady=(0,4),anchor='e')
  tk.Label(card,text=RLM+'ما الجديد في هذا الإصدار:',bg=BG_PANEL,fg=ACCENT_AMBER,font=(TERM_FONT,9,'bold'),justify='right').pack(fill='x',padx=20,pady=(6,4),anchor='e')
  notes_host=tk.Frame(card,bg=BG_VOID,highlightbackground=BORDER_DIM,highlightthickness=1)
  notes_host.pack(fill='both',expand=True,padx=18,pady=(0,10))
  notes_bar=ttk.Scrollbar(notes_host,orient='vertical')
  notes_canvas=tk.Canvas(notes_host,bg=BG_VOID,highlightthickness=0,yscrollcommand=notes_bar.set)
  notes_bar.configure(command=notes_canvas.yview)
  notes_bar.pack(side='left',fill='y')
  notes_canvas.pack(side='right',fill='both',expand=True)
  notes_inner=tk.Frame(notes_canvas,bg=BG_VOID)
  notes_window=notes_canvas.create_window((0,0),window=notes_inner,anchor='ne')
  note_labels=[]
  fit_state={'width':0}
  def fit_notes(_event=None):
   try:
    canvas_width=notes_canvas.winfo_width()
    if canvas_width<=1:canvas_width=600
    if abs(canvas_width-fit_state['width'])<2:
     notes_canvas.configure(scrollregion=notes_canvas.bbox('all'))
     return
    fit_state['width']=canvas_width
    notes_canvas.itemconfigure(notes_window,width=max(240,canvas_width-2))
    wrap=max(200,canvas_width-48)
    for label in note_labels:
     try:label.configure(wraplength=wrap)
     except tk.TclError:pass
    notes_canvas.configure(scrollregion=notes_canvas.bbox('all'))
   except tk.TclError:pass
  notes_inner.bind('<Configure>',fit_notes)
  notes_canvas.bind('<Configure>',fit_notes)
  def wheel_notes(event):
   try:notes_canvas.yview_scroll(int(-1*(event.delta/120))*3,'units')
   except tk.TclError:pass
   return 'break'
  for kind,line in self._release_note_lines(release.get('body')):
   if kind=='blank':
    tk.Frame(notes_inner,bg=BG_VOID,height=7).pack(fill='x');continue
   if kind in ('head','sub'):
    color=ACCENT_MATRIX if kind=='head' else ACCENT_CYAN
    size=10 if kind=='head' else 9
    label=tk.Label(notes_inner,text=RLM+line,bg=BG_VOID,fg=color,font=(TERM_FONT,size,'bold'),justify='right',anchor='e',wraplength=420)
    label.pack(fill='x',padx=10,pady=(10 if kind=='head' else 6,3))
   elif kind=='bullet':
    label=tk.Label(notes_inner,text=RLM+'• '+line,bg=BG_VOID,fg=FG_PRIMARY,font=(TERM_FONT,9),justify='right',anchor='e',wraplength=420)
    label.pack(fill='x',padx=10,pady=1)
   elif kind=='meta':
    label=tk.Label(notes_inner,text=RLM+line,bg=BG_VOID,fg=FG_MUTED,font=(TERM_FONT,9),justify='right',anchor='e')
    label.pack(fill='x',padx=10,pady=4)
   else:
    label=tk.Label(notes_inner,text=RLM+line,bg=BG_VOID,fg=FG_PRIMARY,font=(TERM_FONT,9),justify='right',anchor='e',wraplength=420)
    label.pack(fill='x',padx=10,pady=1)
   note_labels.append(label)
   label.bind('<MouseWheel>',wheel_notes)
  notes_inner.bind('<MouseWheel>',wheel_notes)
  notes_canvas.bind('<MouseWheel>',wheel_notes)
  self._update_notes_canvas=notes_canvas
  self._update_notes_inner=notes_inner
  self.after_idle(fit_notes)
  if asset is None:
   tk.Label(card,text=RLM+'ملف التثبيت المناسب لهذا النوع من النسخ غير مرفوع بعد. يمكنك فتح صفحة الإصدار والتحميل يدويًا.',bg=BG_PANEL,fg=ACCENT_DANGER,font=(TERM_FONT,9),justify='right',wraplength=610).pack(fill='x',padx=20,pady=(0,8),anchor='e')
  actions=tk.Frame(card,bg=BG_PANEL);actions.pack(fill='x',padx=18,pady=(8,16))
  def dismiss():
   try:
    with connect() as c:c.execute("insert into app_settings(key,value) values('updates_snooze_until',?) on conflict(key) do update set value=excluded.value",(str(time.time()+86400),))
   except sqlite3.Error:pass
   dialog.destroy()
  def update_now():
   if asset is None:
    if release['html_url']:webbrowser.open(release['html_url'])
    return
   dialog.destroy();self._begin_update_download(release,mode,asset,'now')
  def update_next():
   if asset is None:
    if release['html_url']:webbrowser.open(release['html_url'])
    return
   dialog.destroy();self._begin_update_download(release,mode,asset,'next')
  ttk.Button(actions,text='[طنّشني ليوم]',command=dismiss).pack(side='left',padx=3)
  if asset is not None:ttk.Button(actions,text='[حدّثني لما أشتغل تاني]',command=update_next).pack(side='right',padx=3)
  tk.Button(actions,text='[حدّثني الآن]',command=update_now,bg=BG_HEADER,fg=ACCENT_MATRIX,activebackground=ACCENT_MATRIX,activeforeground=BG_VOID,relief='solid',borderwidth=1,font=(TERM_FONT,9,'bold'),padx=12,pady=5,cursor='hand2').pack(side='right',padx=3)
  dialog.protocol('WM_DELETE_WINDOW',dismiss)
  dialog.update_idletasks()
  width=700
  height=min(820,max(640,dialog.winfo_reqheight()))
  x=max(0,self.winfo_rootx()+(self.winfo_width()-width)//2)
  y=max(0,self.winfo_rooty()+(self.winfo_height()-height)//2)
  dialog.geometry(f'{width}x{height}+{x}+{y}')

 def _download_release_asset(self,asset):
  url=str(asset.get('browser_download_url') or '')
  if not url.startswith('https://github.com/engamrhesham2002-cell/Rasd/releases/download/'):raise ValueError('رابط ملف التحديث لا يخص إصدارات Rasd الرسمية.')
  size=int(asset.get('size') or 0)
  if size<=0 or size>350_000_000:raise ValueError('حجم ملف التحديث غير صالح.')
  UPDATE_HOME.mkdir(parents=True,exist_ok=True);downloads=UPDATE_HOME/'downloads';downloads.mkdir(parents=True,exist_ok=True)
  name=Path(str(asset.get('name') or '')).name
  if not name.lower().endswith('.exe') or name!=str(asset.get('name') or ''):raise ValueError('اسم ملف التحديث غير صالح.')
  target=downloads/name;partial=target.with_suffix(target.suffix+'.part');written=0
  digest=hashlib.sha256()
  expected=str(asset.get('digest') or '').strip().lower()
  request=urllib.request.Request(url,headers={'User-Agent':'Rasd-Desktop-Updater'})
  try:
   with urllib.request.urlopen(request,timeout=30) as response,partial.open('wb') as output:
    while True:
     chunk=response.read(1024*1024)
     if not chunk:break
     written+=len(chunk)
     if written>size:raise ValueError('ملف التحديث أكبر من الحجم المعلن.')
     digest.update(chunk)
     output.write(chunk)
   if written!=size:raise ValueError(f'اكتمل تنزيل {written:,} بايت فقط من أصل {size:,}.')
   actual=digest.hexdigest()
   if expected.startswith('sha256:') and actual!=expected.split(':',1)[1]:
    raise ValueError('بصمة ملف التحديث لا تطابق البصمة المعلنة من GitHub؛ تم إلغاء التثبيت.')
   partial.replace(target);return target,actual
  except Exception:
   try:partial.unlink(missing_ok=True)
   except OSError:pass
   raise

 def _begin_update_download(self,release,mode,asset,when):
  dialog=tk.Toplevel(self);dialog.title('تنزيل تحديث Rasd');dialog.configure(bg=BG_VOID);dialog.resizable(False,False);dialog.transient(self);dialog.grab_set()
  self._update_download_dialog=dialog
  frame=tk.Frame(dialog,bg=BG_PANEL,highlightbackground=BORDER_DIM,highlightthickness=1);frame.pack(fill='both',expand=True,padx=14,pady=14)
  tk.Label(frame,text=f'[DOWNLOADING...] جارٍ تنزيل Rasd {release["tag"]}…',bg=BG_PANEL,fg=ACCENT_MATRIX,font=(TERM_FONT,10,'bold')).pack(pady=(16,12),padx=18)
  bar=ttk.Progressbar(frame,mode='indeterminate',length=360);bar.pack(padx=18);bar.start(12)
  tk.Label(frame,text='سيتم التحقق من سلامة الملف قبل تثبيته.',bg=BG_PANEL,fg=FG_MUTED,font=(TERM_FONT,9)).pack(pady=(10,16),padx=18)
  dialog.protocol('WM_DELETE_WINDOW',lambda:None);dialog.update_idletasks();dialog.geometry(f'+{self.winfo_rootx()+(self.winfo_width()-dialog.winfo_width())//2}+{self.winfo_rooty()+(self.winfo_height()-dialog.winfo_reqheight())//2}')
  future=self.update_executor.submit(self._download_release_asset,asset)
  future.add_done_callback(lambda done:self.updateq.put(('download',when,release['tag'],dialog,done)))

 def _handle_update_download(self,when,tag,dialog,future):
  self._update_download_dialog=None
  try:installer,file_hash=future.result()
  except Exception as exc:
   try:dialog.destroy()
   except tk.TclError:pass
   messagebox.showerror('فشل تنزيل التحديث',f'لم يكتمل تنزيل التحديث. يمكنك المحاولة لاحقًا.\n\n{str(exc)[:300]}',parent=self);return
  try:dialog.destroy()
  except tk.TclError:pass
  mode='standard'
  if not queue_pending_update(installer,mode,tag,file_hash):
   messagebox.showerror('تعذر تجهيز التحديث','تعذر حفظ التحديث لهذا التثبيت. تأكد من صلاحية الكتابة داخل مجلد البرنامج وحاول مرة أخرى.',parent=self);return
  if when=='now':
   if not start_scheduled_update(os.getpid(),installer,BASE,sys.executable):
    UPDATE_PENDING.unlink(missing_ok=True);messagebox.showerror('تعذر بدء التحديث','تعذر تشغيل مساعد التثبيت المدمج في Windows؛ سيظل البرنامج مفتوحًا. جرّب تنزيل المثبّت وتشغيله يدويًا.',parent=self);return
   self._update_install_on_close=True
   messagebox.showinfo('التحديث جاهز',f'تم تنزيل Rasd {tag}. سيُغلق البرنامج الآن لتثبيت التحديث ثم يُفتح تلقائيًا.',parent=self)
   if self.winfo_exists():self.close_app(force=True)
  else:
   messagebox.showinfo('التحديث جاهز',f'تم تنزيل Rasd {tag} والتحقق منه. سيبدأ التثبيت تلقائيًا في المرة القادمة التي تفتح فيها البرنامج.',parent=self)

 def _show_update_failure(self,detail):
  try:UPDATE_FAILURE.unlink(missing_ok=True)
  except OSError:pass
  if self.winfo_exists():messagebox.showwarning('تعذر تثبيت التحديث','لم يكتمل تثبيت التحديث؛ فتح Rasd الإصدار الحالي. يمكنك إعادة المحاولة أو تشغيل ملف التثبيت يدويًا.\n\n'+detail[:300],parent=self)

 def _poll_update_queue(self):
  try:
   while True:
    item=self.updateq.get_nowait()
    if item[0]=='release':self._handle_update_check(item[1],item[2])
    elif item[0]=='download':self._handle_update_download(item[1],item[2],item[3],item[4])
  except queue.Empty:pass