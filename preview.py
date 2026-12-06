# Rasd - المعاينة: ضبط اتجاه النصوص العربية بالكامل وتسريع جلب الملفات المرتبطة بدون تجميد الواجهة
from common import *
from update_utils import *
from storage import *
import print_engine as pe

PREVIEW_RESIZE_DEBOUNCE_MS = 90
PREVIEW_RESIZE_MIN_DELTA = 12
PREVIEW_UPGRADE_MAX_SIDE = 1800
PREVIEW_UPGRADE_MAX_PIXELS = 4_000_000

class PreviewMixin:
 def _sync_preview_print_btn(self, path=None):
  p = Path(path) if path else None
  is_file = bool(p and p.is_file())
  ext = p.suffix.lower() if is_file else ''

  is_cad = ext in ('.dwg', '.dxf')
  is_video = ext in ('.mp4', '.mkv', '.avi', '.mov', '.wmv', '.webm', '.flv', '.m4v', '.3gp', '.ts', '.mpg', '.mpeg', '.ogv', '.mts', '.m2ts')
  is_archive = ext in ('.zip', '.rar', '.7z', '.tar', '.tgz', '.gz', '.bz2', '.xz')
  is_paged = ext in ('.pdf', '.docx', '.doc', '.rtf', '.xlsx', '.xlsm', '.xltx', '.xltm', '.xls', '.xlsb', '.csv')
  is_zoomable_img = ext in ('.png', '.jpg', '.jpeg', '.bmp', '.gif', '.tif', '.tiff', '.txt', '.md', '.py', '.json', '.xml', '.ini', '.log', '.lsp')
  printable = bool(is_file and not is_video and not is_archive and not is_cad and pe.is_printable_file(p))

  show_zoom = bool(is_file and not is_video and not is_archive and (is_cad or is_paged or is_zoomable_img))
  show_pages = bool(is_file and is_paged)

  def _pack_or_hide(attr, visible, **pack_kw):
   btn = getattr(self, attr, None)
   if btn is None:
    return
   try:
    if not btn.winfo_exists():
     return
    if visible:
     if not btn.winfo_manager():
      btn.pack(**pack_kw)
    else:
     if btn.winfo_manager():
      btn.pack_forget()
   except tk.TclError:
    pass

  for prefix in ('preview', 'search_preview'):
   _pack_or_hide(f'{prefix}_zoom_out_btn', show_zoom, side='left')
   _pack_or_hide(f'{prefix}_zoom_in_btn', show_zoom, side='left')
   pbtn = getattr(self, f'{prefix}_print_btn', None)
   if pbtn is not None:
    try:
     if pbtn.winfo_exists():
      pbtn.configure(state='normal' if printable else 'disabled',
                     bg=BG_SELECTED if printable else BG_HEADER,
                     fg=ACCENT_MATRIX if printable else FG_MUTED)
    except tk.TclError:
     pass
   _pack_or_hide(f'{prefix}_print_btn', printable, side='left', padx=(6, 0))
   _pack_or_hide(f'{prefix}_cad_btn', is_cad, side='left', padx=(4, 0))
   _pack_or_hide(f'{prefix}_archive_btn', is_archive, side='left', padx=(4, 0))
   _pack_or_hide(f'{prefix}_page_prev_btn', show_pages, side='right', padx=2)
   _pack_or_hide(f'{prefix}_page_next_btn', show_pages, side='right', padx=2)
 def _rtl_lines(self, lines):
  out = []
  for line in lines:
   if line:
    out.append(RLM + str(line))
  return '\n'.join(out)

 def preview_selected(self,tree):
  if not tree or not tree.winfo_exists():
   return
  sel=tree.selection()
  if not sel:
   if tree is getattr(self,'file_tree',None) and hasattr(self,'_is_miller_active') and self._is_miller_active():
    return
   self.clear_preview_display()
   return

  event=getattr(self,'activity_rows',{}).get(str(sel[0])) if tree is getattr(self,'file_tree',None) else None
  if event:
   self.preview_token+=1;self.hide_excel_preview();self.preview_current_path=None;self.preview_page=0;self.preview_zoom=1.0
   self._sync_preview_print_btn(None)
   card=self.make_card('سجل النشاط',event['action'],f"التفاصيل: {event['details']}\nالوقت: {event['occurred_at']}",kind='activity',translate_title=True)
   meta_lines=[
    f"العملية: {event['action']}",
    f"التفاصيل: {event['details']}",
    f"التاريخ والوقت: \u200e{event['occurred_at']}\u200f"
   ]
   if event['path']:meta_lines.append(f"المسار: \u200e{event['path']}\u200f")
   self.render_related_strip(Path('.'),[])
   self.render_preview(card,self._rtl_lines(meta_lines));return
  p=Path(sel[0])
  if self.preview_current_path!=str(p):self.preview_page=0;self.preview_zoom=1.0;self.excel_sheet_name=None;self.excel_row_limit=150;self.preview_current_path=str(p)
  self.request_preview(p)

 def find_related_project_files(self,path):
  # تم إلغاء الربط التلقائي بتشابه الأسماء؛ شريط المعاينة يعرض الملفات المرتبطة يدويًا فقط
  return []

 def request_preview(self,p):
  self.preview_token+=1;token=self.preview_token;page=self.preview_page
  self._sync_preview_print_btn(p)
  if p.suffix.lower() not in ('.xlsx','.xlsm','.xltx','.xltm','.xls','.xlsb','.csv'):self.hide_excel_preview()
  if p.suffix.lower() not in ('.docx','.doc','.rtf'):self.hide_word_preview()
  if hasattr(self,'hide_video_preview') and not (hasattr(self,'show_video_preview') and p.suffix.lower() in ('.mp4','.mkv','.avi','.mov','.wmv','.webm','.flv','.m4v','.3gp','.ts','.mpg','.mpeg','.ogv','.mts','.m2ts')):
   self.hide_video_preview()
  if not p.exists():
   self.render_related_strip(p,[])
   self.render_preview(self.make_card(p.name,'عنصر غير موجود حالياً','ربما تم نقله أو حذفه من المجلد.'),self._rtl_lines([f'الاسم: \u200e{p.name}\u200f','الحالة: غير موجود في المجلد حالياً']));return
  try:st=p.stat()
  except OSError:return
  with connect() as c:
   open_row=c.execute('select last_open from files where path=?',(str(p.resolve()),)).fetchone()
   tags=[r[0] for r in c.execute('select tag from tags where path=? order by tag',(str(p.resolve()),))]
  self.render_related_strip(p,[])
  
  kind_txt = 'مجلد' if p.is_dir() else classify(p.suffix.lower())
  size_txt = sizefmt(self.indexed_folder_size(p)) if p.is_dir() else sizefmt(st.st_size)
  mtime_txt = stamp(st.st_mtime)
  open_txt = (open_row['last_open'] if open_row and open_row['last_open'] else '—')
  
  meta_lines = [
   f"الاسم: \u200e{p.name}\u200f",
   f"النوع: \u200e{kind_txt}\u200f",
   f"الحجم: \u200e{size_txt}\u200f",
   f"آخر تعديل: \u200e{mtime_txt}\u200f",
   f"آخر فتح: \u200e{open_txt}\u200f"
  ]
  if tags:
   meta_lines.append(f"الهاشتاجات: {' '.join('#'+x for x in tags)}")
  meta = self._rtl_lines(meta_lines)

  if p.is_file() and p.suffix.lower() in ('.mp4','.mkv','.avi','.mov','.wmv','.webm','.flv','.m4v','.3gp','.ts','.mpg','.mpeg','.ogv','.mts','.m2ts') and hasattr(self,'show_video_preview'):
   self.show_video_preview(p,meta);return

  key=(str(p.resolve()),st.st_mtime_ns,st.st_size,page,getattr(self,'excel_sheet_name',None),getattr(self,'excel_row_limit',150))
  if key in self.preview_cache and p.suffix.lower() not in ('.xlsx','.xlsm','.xltx','.xltm','.xls','.xlsb','.csv','.docx','.doc','.rtf'):
   image,note=self.preview_cache[key];self.preview_cache.move_to_end(key)
   full_meta = meta + (f'\n{RLM}{note}' if note else '')
   self.render_preview(image,full_meta);return
  self.preview_base=None
  self.preview_photo=None
  self._last_user_preview_ts=time.monotonic()
  old_deb=getattr(self,'_preview_debounce_job',None)
  if old_deb:
   try:self.after_cancel(old_deb)
   except (tk.TclError,AttributeError):pass
   self._preview_debounce_job=None
  self.hide_excel_preview()
  self.hide_word_preview()
  self._show_preview_loading(p.name,token,is_cad=(p.suffix.lower() in ('.dwg','.dxf')))
  self.preview_meta.configure(text=meta+f'\n{RLM}جارٍ تجهيز المعاينة...')
  if p.suffix.lower() in ('.dwg','.dxf'):
   proc=getattr(self,'cad_preview_process',None)
   if proc and proc.poll() is None:
    try:proc.kill()
    except OSError:pass
   def _launch_cad(t=token,path=p,m=meta,pg=page,k=key):
    if t!=getattr(self,'preview_token',0):return
    self.cad_preview_executor.submit(self.build_preview,t,path,m,pg,k)
   self._preview_debounce_job=self.after(90,_launch_cad)
   return
  if self.preview_future and not self.preview_future.done():self.preview_future.cancel()
  self.preview_future=self.preview_executor.submit(self.build_preview,token,p,meta,page,key)

 def _stop_preview_loading(self):
  self.preview_loading_token=0
  job=getattr(self,'_preview_loading_job',None)
  if job:
   try:self.after_cancel(job)
   except (tk.TclError,AttributeError):pass
   self._preview_loading_job=None

 def _show_preview_loading(self,filename,token,is_cad=False):
  self._stop_preview_loading()
  self.preview_loading_token=token
  self._preview_loading_phase=0
  canvas=getattr(self,'preview_image',None)
  if not canvas or not canvas.winfo_exists():return
  sub_txt=tr('جارٍ قراءة وتجهيز لوحة CAD...') if is_cad else tr('جارٍ تجهيز المعاينة...')

  def _tick():
   if getattr(self,'preview_loading_token',0)!=token or getattr(self,'preview_token',0)!=token:
    return
   if not canvas.winfo_exists():
    return
   cw=max(260,canvas.winfo_width())
   ch=max(220,canvas.winfo_height())
   cx,cy=cw//2,ch//2-18
   phase=getattr(self,'_preview_loading_phase',0)
   self._preview_loading_phase=(phase+1)%360
   start_ang=(phase*16)%360
   canvas.delete('all')
   pad=14
   canvas.create_rectangle(pad,pad,cw-pad,ch-pad,fill=BG_PANEL,outline=BORDER_DIM,width=1)
   # حلقة تحميل دوّارة واضحة
   r=24
   canvas.create_oval(cx-r,cy-r,cx+r,cy+r,outline=BORDER_DIM,width=3)
   canvas.create_arc(cx-r,cy-r,cx+r,cy+r,start=start_ang,extent=245,style='arc',outline=ACCENT_CYAN,width=4)
   canvas.create_text(cx,cy+44,text=str(filename)[:42],fill=FG_PRIMARY,font=(TERM_FONT,10,'bold'),width=max(180,cw-48),justify='center')
   canvas.create_text(cx,cy+72,text=RLM+sub_txt,fill=ACCENT_MATRIX,font=(TERM_FONT,9,'bold'),justify='center')
   # شريط تقدم متحرك أسفل النص
   bw=min(220,max(120,cw-80))
   bx0,bx1=cx-bw//2,cx+bw//2
   by0,by1=cy+92,cy+98
   canvas.create_rectangle(bx0,by0,bx1,by1,fill=BG_VOID,outline=BORDER_DIM)
   seg_w=max(36,bw//3)
   travel=bw-seg_w
   t_pos=((phase*7)%(travel*2)) if travel>0 else 0
   if t_pos>travel:t_pos=travel*2-t_pos
   canvas.create_rectangle(bx0+t_pos,by0+1,bx0+t_pos+seg_w,by1-1,fill=ACCENT_CYAN,outline='')
   self._preview_loading_job=self.after(55,_tick)

  _tick()

 def clear_preview_display(self):
  self.preview_token=getattr(self,'preview_token',0)+1
  self._stop_preview_loading()
  self._cancel_preview_resize_job()
  old_deb=getattr(self,'_preview_debounce_job',None)
  if old_deb:
   try:self.after_cancel(old_deb)
   except (tk.TclError,AttributeError):pass
   self._preview_debounce_job=None
  self.preview_base=None
  self.preview_photo=None
  self.preview_current_path=None
  self._preview_last_rendered_size=None
  self._preview_last_photo_size=None
  self._preview_upgrade_sig=None
  self._sync_preview_print_btn(None)
  if hasattr(self,'hide_excel_preview'):self.hide_excel_preview()
  if hasattr(self,'hide_word_preview'):self.hide_word_preview()
  if hasattr(self,'hide_video_preview'):self.hide_video_preview()
  if hasattr(self,'preview_image') and self.preview_image.winfo_exists():
   self.preview_image.delete('all')
  if hasattr(self,'preview_meta') and self.preview_meta.winfo_exists():
   self.preview_meta.configure(text=RLM+'اختر ملفًا أو مجلدًا لعرض المعاينة والتفاصيل.')
  if getattr(self,'preview_related_container',None) and self.preview_related_container.winfo_exists():
   self.preview_related_container.grid_remove()

 def pause_preview_media(self):
  self._stop_preview_loading()
  self._cancel_preview_resize_job()
  old_deb=getattr(self,'_preview_debounce_job',None)
  if old_deb:
   try:self.after_cancel(old_deb)
   except (tk.TclError,AttributeError):pass
   self._preview_debounce_job=None
  if hasattr(self,'_stop_vlc_playback'):
   try:self._stop_vlc_playback()
   except Exception:pass
  if hasattr(self,'hide_video_preview'):
   try:self.hide_video_preview()
   except Exception:pass

 def preview_path(self,path):
  if not path:
   self.clear_preview_display()
   return
  p=Path(path)
  if getattr(self,'preview_current_path',None)!=str(p):
   self.preview_page=0
   self.preview_zoom=1.0
   self.excel_sheet_name=None
   self.excel_row_limit=150
   self.preview_current_path=str(p)
  self.request_preview(p)

 def render_preview(self,image,meta):
  self._stop_preview_loading()
  if hasattr(self,'hide_video_preview'):self.hide_video_preview()
  self.hide_excel_preview();self.hide_word_preview()
  self.preview_base=image
  self.preview_pan=[0,0]
  self._preview_last_rendered_size=None
  self._preview_upgrade_sig=None
  self.paint_preview()
  if hasattr(self,'preview_meta') and self.preview_meta.winfo_exists():
   self.preview_meta.configure(text=meta)

 def _get_active_preview_canvas(self):
  if getattr(self,'excel_visual_active',False) and getattr(self,'excel_visual_canvas',None) and self.excel_visual_canvas.winfo_exists():
   return self.excel_visual_canvas
  if getattr(self,'word_visual_active',False) and getattr(self,'word_visual_canvas',None) and self.word_visual_canvas.winfo_exists():
   return self.word_visual_canvas
  canvas=getattr(self,'preview_image',None)
  if canvas and canvas.winfo_exists():
   return canvas
  return None

 def _cancel_preview_resize_job(self):
  job=getattr(self,'_preview_resize_job',None)
  if job:
   try:self.after_cancel(job)
   except (tk.TclError,AttributeError):pass
   self._preview_resize_job=None

 def _on_preview_canvas_configure(self,event=None):
  w=getattr(event,'width',None) if event is not None else None
  h=getattr(event,'height',None) if event is not None else None
  self.schedule_preview_refit(width=w,height=h)

 def schedule_preview_refit(self,width=None,height=None):
  """Debounced refit/re-render when the preview pane or main window is resized."""
  if getattr(self,'preview_base',None) is None:
   return
  self._cancel_preview_resize_job()
  try:
   self._preview_resize_job=self.after(
    PREVIEW_RESIZE_DEBOUNCE_MS,
    lambda w=width,h=height: self._run_preview_refit(w,h),
   )
  except (tk.TclError,AttributeError):
   self._preview_resize_job=None

 def _is_preview_pane_hidden_or_narrow(self):
  if hasattr(self,'_is_miller_active') and self._is_miller_active():
   mv=getattr(self,'miller_view',None)
   if mv is not None and mv.winfo_exists():
    if getattr(mv,'is_preview_dismissed',False) or getattr(mv,'_was_narrow_hidden',False):
     return True
  return False

 def _run_preview_refit(self,width=None,height=None):
  self._preview_resize_job=None
  if getattr(self,'video_preview_active',False):
   return
  if getattr(self,'preview_base',None) is None:
   return
  if self._is_preview_pane_hidden_or_narrow():
   return
  canvas=self._get_active_preview_canvas()
  if not canvas:
   return
  try:
   canvas.update_idletasks()
   actual_w=int(canvas.winfo_width() or 0)
   actual_h=int(canvas.winfo_height() or 0)
  except tk.TclError:
   return
  if actual_w>20 and actual_h>20:
   target_w,target_h=actual_w,actual_h
  else:
   target_w=int(width or actual_w or 0)
   target_h=int(height or actual_h or 0)
  if target_w<80 or target_h<60:
   return
  last=getattr(self,'_preview_last_rendered_size',None)
  if last is not None and abs(target_w-last[0])<PREVIEW_RESIZE_MIN_DELTA and abs(target_h-last[1])<PREVIEW_RESIZE_MIN_DELTA:
   return
  self.paint_preview(target_w=target_w,target_h=target_h)
  self._maybe_upgrade_preview_resolution(target_w,target_h)

 def _maybe_upgrade_preview_resolution(self,target_w,target_h):
  """Upgrades PDF or high-res image preview_base in background when pane grows larger than cached raster."""
  base=getattr(self,'preview_base',None)
  cur_path=getattr(self,'preview_current_path',None)
  if base is None or not cur_path:
   return
  p=Path(cur_path)
  ext=p.suffix.lower()
  if ext not in ('.pdf','.png','.jpg','.jpeg','.bmp','.tif','.tiff'):
   return
  if not p.is_file():
   return
  zoom=float(getattr(self,'preview_zoom',1.0) or 1.0)
  want_w=min(PREVIEW_UPGRADE_MAX_SIDE,max(200,int(round((target_w-10)*zoom))))
  want_h=min(PREVIEW_UPGRADE_MAX_SIDE,max(180,int(round((target_h-10)*zoom))))
  bw,bh=base.size
  # Only re-render from disk when the required display size noticeably exceeds current preview_base
  if want_w<=int(bw*1.15) and want_h<=int(bh*1.15):
   return
  bucket=(str(p),getattr(self,'preview_page',0),want_w//96,want_h//96)
  if getattr(self,'_preview_upgrade_sig',None)==bucket:
   return
  executor=getattr(self,'preview_executor',None)
  if executor is None:
   return
  self._preview_upgrade_sig=bucket
  token=getattr(self,'preview_token',0)
  page=int(getattr(self,'preview_page',0) or 0)

  def _worker():
   try:
    if token!=getattr(self,'preview_token',0):
     return
    upgraded=None
    if ext=='.pdf':
     try:import fitz
     except ImportError:return
     doc=fitz.open(str(p))
     try:
      if token!=getattr(self,'preview_token',0):
       return
      total=max(1,len(doc))
      pg_idx=min(max(0,page),total-1)
      pdf_page=doc[pg_idx]
      rect=pdf_page.rect
      pw=max(1.0,float(getattr(rect,'width',1.0) or 1.0))
      ph=max(1.0,float(getattr(rect,'height',1.0) or 1.0))
      scale=min(want_w/pw,want_h/ph)
      scale=min(scale,PREVIEW_UPGRADE_MAX_SIDE/pw,PREVIEW_UPGRADE_MAX_SIDE/ph)
      est_px=(pw*scale)*(ph*scale)
      if est_px>PREVIEW_UPGRADE_MAX_PIXELS:
       scale*=math.sqrt(PREVIEW_UPGRADE_MAX_PIXELS/est_px)
      scale=max(scale,1e-4)
      pix=pdf_page.get_pixmap(matrix=fitz.Matrix(scale,scale),alpha=False)
      img=Image.frombytes('RGB',[pix.width,pix.height],pix.samples)
      del pix
     finally:
      doc.close()
     note=f'صفحة PDF: {pg_idx+1} من {total}'
     upgraded=self.frame_image(img,note) if hasattr(self,'frame_image') else img
    else:
     with Image.open(p) as im:
      if int(im.width)*int(im.height)>40_000_000:
       return
      if im.width<=bw and im.height<=bh:
       return
      frame=im.convert('RGB')
      frame.thumbnail((want_w,want_h),Image.Resampling.LANCZOS)
      caption=f'صورة {ext[1:].upper()} — {im.width}×{im.height}'
      upgraded=self.frame_image(frame,caption) if hasattr(self,'frame_image') else frame
    if upgraded is None or token!=getattr(self,'preview_token',0):
     return
    def _apply():
     if token!=getattr(self,'preview_token',0) or getattr(self,'preview_current_path',None)!=str(p):
      return
     if ext=='.pdf' and int(getattr(self,'preview_page',0) or 0)!=page:
      return
     self.preview_base=upgraded
     self.paint_preview()
    try:
     self.after(0,_apply)
    except (tk.TclError,AttributeError):
     pass
   except Exception:
    pass

  try:
   executor.submit(_worker)
  except Exception:
   pass

 def paint_preview(self,target_w=None,target_h=None,fast=False):
  if not getattr(self,'preview_base',None):return
  canvas=self._get_active_preview_canvas()
  if not canvas:return
  try:
   canvas.update_idletasks()
   raw_w=int(canvas.winfo_width() or 0)
   raw_h=int(canvas.winfo_height() or 0)
  except tk.TclError:
   return
  if (raw_w<=20 or raw_h<=20) and target_w and target_h:
   raw_w=int(target_w)
   raw_h=int(target_h)
  cw=max(120,raw_w-10) if raw_w>20 else 200
  ch=max(100,raw_h-10) if raw_h>20 else 180
  bw,bh=self.preview_base.size
  zoom=float(getattr(self,'preview_zoom',1.0) or 1.0)
  scale=min(cw/max(1,bw),ch/max(1,bh))*zoom
  w=max(80,min(2600,int(round(bw*scale))))
  h=max(80,min(2600,int(round(bh*scale))))
  method=Image.Resampling.BILINEAR if fast else Image.Resampling.LANCZOS
  img=self.preview_base.resize((w,h),method)
  self.preview_photo=ImageTk.PhotoImage(img)
  self._preview_last_rendered_size=(raw_w if raw_w>20 else cw+10, raw_h if raw_h>20 else ch+10)
  self._preview_last_photo_size=(w,h)
  canvas.delete('all')
  cx=(raw_w//2) if raw_w>20 else (cw//2)
  cy=(raw_h//2) if raw_h>20 else (ch//2)
  pan=getattr(self,'preview_pan',None) or [0,0]
  x=cx+pan[0];y=cy+pan[1]
  canvas.create_rectangle(max(2,x-w//2-4),max(2,y-h//2-4),x+w//2+4,y+h//2+4,fill=BG_PANEL,outline=BORDER_DIM)
  canvas.create_image(x,y,image=self.preview_photo,anchor='center')

 def preview_pan_start(self,e):self.preview_drag=(e.x,e.y)

 def preview_pan_move(self,e):
  if hasattr(self,'preview_drag') and getattr(self,'preview_base',None):
   dx=e.x-self.preview_drag[0];dy=e.y-self.preview_drag[1];self.preview_drag=(e.x,e.y);self.preview_pan[0]+=dx;self.preview_pan[1]+=dy;self.paint_preview(fast=True)

 def preview_wheel(self,e):
  self.zoom_preview(.12 if e.delta>0 else -.12)
  return 'break'

 def zoom_preview(self,delta):
  if getattr(self,'excel_preview_active',False) and not getattr(self,'excel_visual_active',False):return self.zoom_excel_preview(1 if delta>0 else -1)
  if getattr(self,'preview_base',None):self.preview_zoom=min(3.0,max(.45,round(self.preview_zoom+delta,2)));self.paint_preview()

 def change_pdf_page(self,delta):
  cur = getattr(self, 'preview_current_path', None)
  p = Path(cur) if cur else (self.selected_path() if hasattr(self, 'selected_path') else None)
  if not p or p.suffix.lower() not in ('.pdf','.xlsx','.xlsm','.xltx','.xltm','.xls','.xlsb','.docx','.doc','.rtf'):return
  self.preview_page=max(0,self.preview_page+delta);self.request_preview(p)