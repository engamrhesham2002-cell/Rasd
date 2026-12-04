# Rasd - بناء صور المعاينة (مع تسريع فائق للوحات وملفات PDF الكبيرة ودعم الخط العربي)
from common import *
from update_utils import *
from storage import *

# حدود أمان للمعاينة: أي صفحة PDF أو صورة مضمنة أو صورة عادية تتجاوز هذه
# الحدود لا تُفكّ ضغطها كاملة حتى لا يستهلك البرنامج كل الذاكرة ويتجمد/يُغلق.
MAX_PDF_PIXEL_SIDE = 1600        # أقصى طول/عرض لبكسلات صفحة PDF
MAX_PDF_PIXELS = 4_000_000       # أقصى عدد بكسلات لصفحة PDF
MAX_IMAGE_PREVIEW_PIXELS = 40_000_000
MAX_EMBEDDED_IMAGE_PIXELS = 24_000_000
MAX_DWG_SCAN_BYTES = 8 * 1024 * 1024
MAX_DWG_VECTOR_PREVIEW_BYTES = 35 * 1024 * 1024
MAX_DWG_PLOT_BYTES = 80 * 1024 * 1024
MAX_DXF_BYTES = 120 * 1024 * 1024

# تشكيل الحروف العربية وإعادة ترتيب اتجاه النص قبل رسمه على صور المعاينة.
# مكتبة PIL ترسم النص كما هو من اليسار لليمين، لذلك النص العربي يظهر مفككًا
# ومقلوبًا بدون هاتين المكتبتين.
try:
    import arabic_reshaper as _arabic_reshaper
    from bidi.algorithm import get_display as _bidi_get_display
except Exception:
    _arabic_reshaper = None
    _bidi_get_display = None

_ARABIC_TEXT_RE = re.compile(r'[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff\ufb50-\ufdff\ufe70-\ufeff]')

def pdf_render_scale(width,height):
    """مقياس رسم آمن لصفحة PDF مع سقف صارم للبكسلات (بدون حد أدنى)."""
    width=max(1.0,float(width or 1.0))
    height=max(1.0,float(height or 1.0))
    if width != width or height != height:width=height=1.0
    max_side=max(width,height)
    scale=min(1.2,760.0/max_side)
    scale=min(scale,MAX_PDF_PIXEL_SIDE/width,MAX_PDF_PIXEL_SIDE/height)
    est_pixels=(width*scale)*(height*scale)
    if est_pixels>MAX_PDF_PIXELS:
        scale*=math.sqrt(MAX_PDF_PIXELS/est_pixels)
    return max(scale,1e-4)

class PreviewRenderMixin:
 def build_preview(self,token,p,meta,page,key=None):
  if token != getattr(self, 'preview_token', 0):
   return
  fitz=PdfReader=Document=None
  try:import fitz
  except ImportError:pass
  try:from pypdf import PdfReader
  except ImportError:pass
  try:from docx import Document
  except ImportError:pass
  try:
   if p.is_dir():
    try:count=sum(1 for _ in p.iterdir())
    except OSError:count=0
    self.previewq.put(('image',token,self.make_card(p.name,'مجلد مشروع',f'يحتوي على {count} عنصر مباشر',kind='folder'),meta,key,''))
    return
   ext=p.suffix.lower()
   if ext in ('.png','.jpg','.jpeg','.bmp','.gif','.tif','.tiff'):
    with Image.open(p) as im:
     # صور ضخمة جدًا (سكانات/لوحات) لا تُفكّ كاملة داخل المعاينة
     if ext in ('.jpg','.jpeg'):
      try:im.draft('RGB',(1200,1000))
      except Exception:pass
     if int(im.width)*int(im.height)>MAX_IMAGE_PREVIEW_PIXELS:
      self.previewq.put(('image',token,self.make_card(p.name,'صورة كبيرة جدًا','هذه الصورة أكبر من أن تُعرض مباشرة هنا؛ انقر مرتين لفتحها في العارض الخارجي.'),meta,key,''))
      return
     frame=im.convert('RGB');frame.thumbnail((850,750),Image.Resampling.BILINEAR)
     self.previewq.put(('image',token,self.frame_image(frame,f'صورة {ext[1:].upper()} — {im.width}×{im.height}'),meta,key,''))
     return
   if ext=='.pdf' and fitz:
    doc=fitz.open(str(p))
    try:
     if token != getattr(self, 'preview_token', 0):
      return
     total=max(1,len(doc));page=min(max(0,page),total-1);self.preview_page=page
     pdf_page=doc[page]
     rect=pdf_page.rect
     # صفحات CAD المصدَّرة PDF قد تكون أبعادها أكبر بمئات المرات من A4.
     # الحد الأدنى القديم (0.35) كان ينتج pixmap بمليارات البكسلات فيستهلك
     # كل الذاكرة ويجمّد البرنامج. نحسب المقياس من أبعاد الصفحة مع سقف
     # صارم للبكسلات، بدون أي حد أدنى.
     width=max(1.0,float(getattr(rect,'width',1.0) or 1.0))
     height=max(1.0,float(getattr(rect,'height',1.0) or 1.0))
     target_scale=pdf_render_scale(width,height)
     pix=pdf_page.get_pixmap(matrix=fitz.Matrix(target_scale,target_scale),alpha=False)
     img=Image.frombytes('RGB',[pix.width,pix.height],pix.samples)
     del pix
    finally:
     doc.close()
    if token != getattr(self, 'preview_token', 0):
     return
    if img.width > 820 or img.height > 720:
     img.thumbnail((820,720),Image.Resampling.BILINEAR)
    note=f'صفحة PDF: {page+1} من {total}'
    self.previewq.put(('image',token,self.frame_image(img,note),meta+f'\n{RLM}{note}',key,note))
    return
   if ext=='.pdf' and PdfReader:
    reader=PdfReader(str(p));total=max(1,len(reader.pages));page=min(max(0,page),total-1);self.preview_page=page;txt=(reader.pages[page].extract_text() or '').strip()
    note=f'صفحة PDF نصية: {page+1} من {total}'
    img=self._text_image(p.name,note,(txt[:1500] if txt else 'هذه الصفحة لا تحتوي على نص قابل للاستخراج، أو أنها ممسوحة كصورة.').splitlines()[:22])
    self.previewq.put(('image',token,img,meta+f'\n{RLM}{note}',key,note));return
   if ext in ('.xlsx','.xlsm','.xltx','.xltm','.xls','.xlsb','.csv'):
    mode = getattr(self, 'excel_preview_mode', 'native')
    if ext != '.csv' and mode == 'native' and fitz:
     try:
      import print_engine as pe
      info = pe.inspect_file(p)
      names = info.get('sheets') or ['Sheet1']
      req_sheet = getattr(self, 'excel_sheet_name', None)
      active_sheet = req_sheet if req_sheet in names else names[0]
      cache_dir = app_cache_dir('.preview_cache') / 'office_print'
      pdf_path = pe.export_office_to_pdf_cached(
       p, cache_dir=cache_dir, excel_scope='active', excel_sheet=active_sheet,
       excel_scale='original', orientation='auto', paper_size='default', color_mode='color'
      )
      if token != getattr(self, 'preview_token', 0):
       return
      if pdf_path and pdf_path.is_file():
       doc = fitz.open(str(pdf_path))
       try:
        total = max(1, len(doc))
        page_idx = min(max(0, page), total - 1)
        self.preview_page = page_idx
        pdf_page = doc[page_idx]
        rect = pdf_page.rect
        w = max(1.0, float(getattr(rect, 'width', 1.0) or 1.0))
        h = max(1.0, float(getattr(rect, 'height', 1.0) or 1.0))
        target_scale = pdf_render_scale(w, h)
        pix = pdf_page.get_pixmap(matrix=fitz.Matrix(target_scale, target_scale), alpha=False)
        img = Image.frombytes('RGB', [pix.width, pix.height], pix.samples)
        del pix
       finally:
        doc.close()
       if token != getattr(self, 'preview_token', 0):
        return
       if img.width > 920 or img.height > 820:
        img.thumbnail((920, 820), Image.Resampling.BILINEAR)
       note = f'معاينة Excel ({active_sheet}) · صفحة {page_idx+1} من {total}'
       self.previewq.put(('excel_visual', token, str(p), meta + f'\n{RLM}{note}', names, active_sheet, img, page_idx, total, key))
       return
     except Exception:
      pass
    names,sheet_name,rows,start_row,total_rows,has_more,note=self.read_spreadsheet_preview(p,getattr(self,'excel_sheet_name',None),getattr(self,'excel_row_limit',150))
    self.previewq.put(('excel',token,str(p),meta+(f'\n{RLM}{note}' if note else ''),names,sheet_name,rows,start_row,total_rows,has_more,key));return
   if ext in ('.docx','.doc','.rtf'):
    wmode = getattr(self, 'word_preview_mode', 'native')
    if wmode == 'native' and fitz:
     try:
      import print_engine as pe
      cache_dir = app_cache_dir('.preview_cache') / 'office_print'
      pdf_path = pe.export_office_to_pdf_cached(
       p, cache_dir=cache_dir, orientation='auto', paper_size='default', color_mode='color'
      )
      if token != getattr(self, 'preview_token', 0):
       return
      if pdf_path and pdf_path.is_file():
       doc = fitz.open(str(pdf_path))
       try:
        total = max(1, len(doc))
        page_idx = min(max(0, page), total - 1)
        self.preview_page = page_idx
        pdf_page = doc[page_idx]
        rect = pdf_page.rect
        w = max(1.0, float(getattr(rect, 'width', 1.0) or 1.0))
        h = max(1.0, float(getattr(rect, 'height', 1.0) or 1.0))
        target_scale = pdf_render_scale(w, h)
        pix = pdf_page.get_pixmap(matrix=fitz.Matrix(target_scale, target_scale), alpha=False)
        img = Image.frombytes('RGB', [pix.width, pix.height], pix.samples)
        del pix
       finally:
        doc.close()
       if token != getattr(self, 'preview_token', 0):
        return
       if img.width > 920 or img.height > 820:
        img.thumbnail((920, 820), Image.Resampling.BILINEAR)
       note = f'معاينة Word · صفحة {page_idx+1} من {total}'
       self.previewq.put(('word_visual', token, str(p), meta + f'\n{RLM}{note}', img, page_idx, total, 'native', key))
       return
     except Exception:
      pass
    if ext == '.docx' and Document:
     d=Document(str(p));lines=[x.text.strip() for x in d.paragraphs if x.text.strip()][:18]
     for tb in d.tables[:2]:
      for row in tb.rows[:5]:
       vals=[c.text.strip().replace('\n',' ') for c in row.cells if c.text.strip()]
       if vals:lines.append(' | '.join(vals[:5]))
     img = self._text_image(p.name,'معاينة مستند Word',lines or ['المستند فارغ أو لا يحتوي على فقرات نصية ظاهرة.'])
     self.previewq.put(('word_visual', token, str(p), meta, img, 0, 1, 'text', key));return
    img = self.make_card(p.name, classify(ext), 'المعاينة النصية غير متاحة لهذا الامتداد؛ استخدم عرض Word أو انقر مرتين للفتح.')
    self.previewq.put(('word_visual', token, str(p), meta, img, 0, 1, 'text', key));return
   if ext in ('.txt','.md','.py','.json','.xml','.ini','.log','.lsp'):
    txt=p.read_text(encoding='utf-8',errors='replace').splitlines()[:22]
    self.previewq.put(('image',token,self._text_image(p.name,f'معاينة ملف نصي ({ext})',txt or ['الملف فارغ.']),meta,key,''));return
   if ext in ('.dwg','.dxf'):
    img,note=self._cad_preview(p,token,meta=meta,key=key)
    if token != getattr(self,'preview_token',0):return
    self.previewq.put(('image',token,img,meta+f'\n{RLM}{note}',key,note));return
   if ext in ('.zip','.rar','.7z','.tar','.tgz','.gz','.bz2','.xz'):
    try:
     from archive_browser import list_archive_entries
     ents=list_archive_entries(p)
     n_files=sum(1 for e in ents if not e.is_dir)
     n_dirs=sum(1 for e in ents if e.is_dir)
     sample=[(('📁 ' if e.is_dir else '📄 ')+e.inner_path) for e in ents[:16]]
     img=self._text_image(p.name,f'ملف مضغوط ({ext[1:].upper()}) — {n_files} ملف · {n_dirs} مجلد (انقر مرتين للتصفح)',sample or ['الأرشيف فارغ.'])
     self.previewq.put(('image',token,img,meta+f'\n{RLM}انقر مرتين لتصفح الأرشيف وفتح ملفاته مباشرةً',key,''));return
    except Exception:
     pass
   self.previewq.put(('image',token,self.make_card(p.name,classify(ext),'المعاينة المباشرة غير متاحة لهذا الامتداد؛ انقر مرتين لفتح الملف.'),meta,key,''))
  except Exception as e:
   self.previewq.put(('image',token,self.make_card(p.name,'تعذرت المعاينة',str(e)[:120]),meta,key,''))

 def frame_image(self,im,caption):
  w,h=im.size;canvas=Image.new('RGB',(max(440,w+24),h+52),(13,18,25));d=ImageDraw.Draw(canvas)
  d.rectangle((0,0,canvas.width-1,38),fill=(19,27,36),outline=(28,42,56));self._draw_text(d,(14,9),caption[:62],(0,255,102),self._font(13,True),right=canvas.width-14,translate=True)
  canvas.paste(im,((canvas.width-w)//2,44));d.rectangle((0,0,canvas.width-1,canvas.height-1),outline=(28,42,56),width=1);return canvas

 def make_card(self,title,subtitle,body,kind=None,translate_title=False):
  im=Image.new('RGB',(520,390),(7,10,14));d=ImageDraw.Draw(im)
  d.rectangle((10,10,510,380),fill=(13,18,25),outline=(28,42,56),width=2)
  d.rectangle((10,10,510,76),fill=(19,27,36),outline=(0,255,102),width=1)
  self._draw_text(d,(24,26),str(subtitle)[:45],(0,255,102),self._font(16,True),right=496,translate=True)
  if kind=='folder':
   d.rectangle((195,108,325,192),fill=(19,27,36),outline=(0,229,255),width=2)
   d.rectangle((195,94,252,114),fill=(0,229,255),outline=(0,229,255),width=1)
   d.text((232,138),'[DIR]',fill=(0,229,255),font=self._font(18,True))
   y=218
  elif kind=='activity':
   d.rectangle((210,100,310,185),fill=(19,27,36),outline=(0,255,102),width=2)
   d.text((232,130),'[LOG]',fill=(0,255,102),font=self._font(18,True))
   y=210
  else:
   y=108
  # الاسم اسم مستخدم (لا يُترجم)، والجسم نص واجهة يُترجم قبل اللف حتى
  # لا تتقسم العبارة العربية بين سطرين فيفشل مطابقتها في القاموس.
  for line in textwrap.wrap(self._translate_ui(title) if translate_title else str(title),width=30)[:3]:
   self._draw_text(d,(26,y),line,(226,241,232),self._font(17,True),right=494);y+=32
  y+=12
  for line in textwrap.wrap(self._translate_ui(body),width=40)[:6]:
   self._draw_text(d,(26,y),line,(94,118,106),self._font(13),right=494);y+=25
  return im

 def _text_image(self,title,subtitle,lines):
  im=Image.new('RGB',(660,540),(13,18,25));d=ImageDraw.Draw(im)
  d.rectangle((0,0,659,68),fill=(19,27,36),outline=(0,255,102),width=1);self._draw_text(d,(18,12),title[:48],(0,255,102),self._font(15,True),right=642);self._draw_text(d,(18,40),subtitle[:62],(0,229,255),self._font(11),right=642,translate=True)
  y=84
  for line in lines[:20]:
   # محتوى الملف بيانات مستخدم: يُلف كما هو ثم يُشكّل عند الرسم فقط.
   for sub in textwrap.wrap(str(line),width=64)[:2] or ['']:
    self._draw_text(d,(18,y),sub,fill=(226,241,232),font=self._font(12),right=642);y+=21
    if y>512:break
   if y>512:break
  d.rectangle((0,0,659,539),outline=(28,42,56),width=1)
  return im

 def _table_image(self,title,subtitle,rows):
  im=Image.new('RGB',(760,540),(13,18,25));d=ImageDraw.Draw(im)
  d.rectangle((0,0,759,66),fill=(19,27,36),outline=(0,255,102),width=1);self._draw_text(d,(16,11),title[:48],(0,255,102),self._font(15,True),right=744,translate=True);self._draw_text(d,(16,39),subtitle[:72],(0,229,255),self._font(11),right=744,translate=True)
  cols=max((len(r) for r in rows),default=1);cols=max(1,min(cols,7));cw=728//cols;rh=25;top=78
  for r_idx,row in enumerate(rows[:17]):
   for c_idx in range(cols):
    x1=16+c_idx*cw;y1=top+r_idx*rh;x2=x1+cw;y2=y1+rh
    fill=(19,27,36) if r_idx==0 else ((10,14,20) if r_idx%2 else (13,18,25))
    d.rectangle((x1,y1,x2,y2),fill=fill,outline=(28,42,56))
    val='' if c_idx>=len(row) or row[c_idx] is None else str(row[c_idx]).strip().replace('\n',' ')
    self._draw_text(d,(x1+6,y1+4),val[:18],(0,255,102) if r_idx==0 else (226,241,232),self._font(11,r_idx==0),right=x2-6)
  d.rectangle((0,0,759,539),outline=(28,42,56),width=1)
  return im

 def _cad_cache_path(self,p,bg_mode='dark'):
  try:
   st=p.stat();cache_dir=app_cache_dir('.preview_cache')
   cache_key=hashlib.sha1(f'{p.resolve()}|{st.st_mtime_ns}|{st.st_size}|{bg_mode}|cad_v4'.encode('utf-8')).hexdigest()
   return cache_dir/f'{cache_key}.png'
  except Exception:
   return None

 def _fast_dwg_thumbnail(self,p):
  """يستخرج صورة معاينة فورية لملف DWG في أقل من 0.15 ثانية (حتى للملفات الضخمة بحجم 1 جيجا)."""
  thumb=None
  try:
   thumb=self._windows_shell_thumbnail(p,1024)
  except Exception:
   thumb=None
  if thumb is None:
   try:
    with p.open('rb') as fh:data=fh.read(4*1024*1024)
    for sig in (b'\x89PNG\r\n\x1a\n',b'\xff\xd8\xff'):
     idx=data.find(sig)
     if idx!=-1:
      thumb=self._fit_embedded_image(data[idx:idx+1_500_000],32)
      if thumb is not None:break
   except Exception:
    thumb=None
  if thumb is not None and max(thumb.size)<620:
   scale=min(3.0,680.0/max(1,max(thumb.size)))
   nw,nh=max(64,int(thumb.width*scale)),max(64,int(thumb.height*scale))
   thumb=thumb.resize((nw,nh),Image.Resampling.LANCZOS)
   try:
    from PIL import ImageFilter
    thumb=thumb.filter(ImageFilter.UnsharpMask(radius=1.0,percent=115,threshold=3))
   except Exception:
    pass
  return thumb

 def _spawn_cad_prewarm_subprocess(self,p,bg_mode='dark',low_priority=True,timeout=75,proc_attr='bg_prewarm_process',stop_check=None):
  """يشغّل عامل --prewarm-cad في عملية منفصلة تمامًا (Zero-GIL) لتجهيز المعاينة + كاش العارض التفاعلي."""
  if getattr(sys,'frozen',False):
   cmd=[sys.executable,'--prewarm-cad',str(p),str(bg_mode)]
  else:
   main_py=Path(__file__).resolve().parent/'main.py'
   cmd=[sys.executable,str(main_py),'--prewarm-cad',str(p),str(bg_mode)]
  flags=getattr(subprocess,'CREATE_NO_WINDOW',0)
  if low_priority:
   try:
    import system_profile as sp
    flags|=int(sp.compute_resource_policy().get('bg_priority_class',0x00004000))
   except Exception:
    flags|=getattr(subprocess,'BELOW_NORMAL_PRIORITY_CLASS',0x00004000)
  proc=subprocess.Popen(cmd,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=flags)
  setattr(self,proc_attr,proc)
  try:
   deadline=time.monotonic()+float(timeout)
   while proc.poll() is None:
    if stop_check and stop_check():
     try:
      import cad_engine as ce
      ce._kill_process_tree(proc)
     except Exception:
      try:proc.kill()
      except OSError:pass
     return False
    if time.monotonic()>deadline:
     try:
      import cad_engine as ce
      ce._kill_process_tree(proc)
     except Exception:
      try:proc.kill()
      except OSError:pass
     return False
    time.sleep(0.08)
   return proc.returncode==0
  finally:
   if getattr(self,proc_attr,None) is proc:
    setattr(self,proc_attr,None)

 def prewarm_cad_preview_file(self,p,stop_check=None):
  """يُجهّز معاينة ملف CAD + كاش العارض التفاعلي في عملية خلفية منفصلة بأولوية منخفضة بدون تجميد الواجهة أو استنزاف الموارد."""
  p=Path(p)
  if not p.is_file():return False
  ext=p.suffix.lower()
  if ext not in ('.dwg','.dxf'):return False
  try:
   st=p.stat()
   fsize=int(st.st_size)
   mtime_ns=int(st.st_mtime_ns)
  except OSError:
   return False

  # تجنب إعادة محاولة الملفات الفاشلة أو غير القابلة للتحويل في حلقة متكررة
  cooldown=getattr(self,'_prewarm_cooldown',None)
  if cooldown is None:
   cooldown={}
   self._prewarm_cooldown=cooldown
  try:
   ckey=os.path.normcase(str(p.resolve()))
  except OSError:
   ckey=os.path.normcase(str(p))
  prev_cd=cooldown.get(ckey)
  now_m=time.monotonic()
  if prev_cd is not None and prev_cd[0]==mtime_ns and prev_cd[1]==fsize and now_m<prev_cd[2]:
   return False

  try:
   import system_profile as sp
   policy=sp.compute_resource_policy()
   if not policy.get('prewarm_enabled',True):
    return False
   max_bg_bytes=min(MAX_DWG_VECTOR_PREVIEW_BYTES,int(policy.get('prewarm_max_bytes',MAX_DWG_VECTOR_PREVIEW_BYTES)))
  except Exception:
   max_bg_bytes=MAX_DWG_VECTOR_PREVIEW_BYTES

  bg_mode=getattr(self,'cad_preview_bg','dark')
  cached=self._cad_cache_path(p,bg_mode)
  is_huge=fsize>max_bg_bytes
  if ext=='.dxf' and is_huge:
   return False

  if cached and cached.is_file():
   # اللوحات الضخمة نكتفي لها بكاش الصورة الفورية في الخلفية ولا نعيد تحويلها تلقائيًا
   if is_huge or ext!='.dwg':
    return False
   # للملفات العادية/المتوسطة نتحقق أيضًا من وجود كاش العارض التفاعلي
   try:
    import cad_engine as ce
    kind,_exe=ce.find_dwg_converter()
    if not kind:return False
    dxf_dir=app_cache_dir('.preview_cache')/'cad_dxf'
    k2=hashlib.sha1(f'{p.resolve()}|{mtime_ns}|{fsize}|{kind}|{ce.CAD_DXF_CACHE_VERSION}'.encode('utf-8')).hexdigest()
    dxf_c=dxf_dir/f'{k2}.dxf'
    if dxf_c.is_file():
     gpath=ce._geom_cache_path(dxf_c)
     if gpath and gpath.is_file():return False
   except Exception:
    return False

  if stop_check and stop_check():return False

  # إذا كان DWG ضخمًا أو لم يتوفر محوّل DWG: نستخرج المصغرة المضمنة محليًا في <50ms بدون تشغيل عملية بايثون ثقيلة
  if ext=='.dwg':
   try:
    import cad_engine as ce
    kind,_exe=ce.find_dwg_converter()
   except Exception:
    kind=None
   if is_huge or not kind:
    if cached and cached.is_file():
     return False
    thumb=self._fast_dwg_thumbnail(p)
    if thumb is not None and cached:
     try:
      caption=f'معاينة فورية للوحة ضخمة ({sizefmt(fsize)})' if is_huge else 'معاينة DWG مضمنة'
      framed=self.frame_image(thumb,caption)
      tmp_png=cached.with_name(f'{cached.name}.part.{os.getpid()}.{threading.get_ident()}.png')
      framed.save(tmp_png,'PNG')
      os.replace(tmp_png,cached)
      return True
     except Exception:
      pass
    cooldown[ckey]=(mtime_ns,fsize,time.monotonic()+1800.0)
    return False

  try:
   ok=self._spawn_cad_prewarm_subprocess(p,bg_mode=bg_mode,low_priority=True,timeout=120,proc_attr='bg_prewarm_process',stop_check=stop_check)
   if not ok:
    cooldown[ckey]=(mtime_ns,fsize,time.monotonic()+900.0)
   return ok
  except Exception:
   cooldown[ckey]=(mtime_ns,fsize,time.monotonic()+900.0)
   return False

 def _cad_preview(self,p,token=None,meta=None,key=None,low_priority=False,stop_check=None):
  ext=p.suffix.lower()
  bg_mode=getattr(self,'cad_preview_bg','dark')
  cached=self._cad_cache_path(p,bg_mode)
  if cached and cached.is_file():
   try:
    with Image.open(cached) as im:return im.convert('RGB').copy(),'معاينة CAD جاهزة من الذاكرة السريعة'
   except Exception:
    try:cached.unlink(missing_ok=True)
    except OSError:pass

  def _is_cancelled():
   if stop_check and stop_check():return True
   if token is not None and token != getattr(self,'preview_token',0):return True
   return False

  try:file_size=p.stat().st_size
  except OSError:file_size=0

  # للملفات الضخمة جدًا (> 35 ميجا مثل لوحات BIND بـ 70–976 ميجا): معاينة فورية خلال < 0.2 ثانية بدون تجميد الجهاز!
  if ext=='.dwg' and file_size>MAX_DWG_VECTOR_PREVIEW_BYTES:
   fast_thumb=self._fast_dwg_thumbnail(p)
   if fast_thumb is not None:
    caption=f'معاينة فورية للوحة ضخمة ({sizefmt(file_size)})'
    framed=self.frame_image(fast_thumb,caption)
    if cached:
     try:
      tmp_png=cached.with_name(f'{cached.name}.part.{os.getpid()}.{threading.get_ident()}.png')
      framed.save(tmp_png,'PNG')
      os.replace(tmp_png,cached)
     except Exception:pass
    return framed,f'معاينة فورية ({sizefmt(file_size)}) — اضغط «عارض CAD التفاعلي» للتفاصيل الكاملة'

  # المرحلة الأولى (للملفات المتوسطة والصغيرة عند نقر المستخدم): عرض المعاينة السريعة خلال 0.05 ثانية فورًا
  # ريثما يكتمل الرسم الفيكتوري الكامل في الخلفية!
  if ext=='.dwg' and token is not None and meta is not None and not _is_cancelled():
   fast_thumb=self._fast_dwg_thumbnail(p)
   if fast_thumb is not None and not _is_cancelled():
    quick_note='معاينة سريعة — جارٍ تحسين دقة الرسم الهندسي...'
    quick_framed=self.frame_image(fast_thumb,quick_note)
    try:
     self.previewq.put(('image',token,quick_framed,meta+f'\n{RLM}{quick_note}',None,quick_note))
    except Exception:pass

  # المرحلة الثانية: تشغيل عامل --prewarm-cad في عملية منفصلة تمامًا (Zero-GIL) لتوليد المعاينة وكاش العارض التفاعلي معًا
  if not _is_cancelled() and ext in ('.dwg','.dxf') and (ext=='.dwg' or file_size<=MAX_DXF_BYTES):
   try:
    ok=self._spawn_cad_prewarm_subprocess(p,bg_mode=bg_mode,low_priority=low_priority,timeout=75,proc_attr='cad_preview_process',stop_check=_is_cancelled)
    if _is_cancelled():
     return self.make_card(p.name,'CAD','تم إلغاء المعاينة'),'تم إلغاء المعاينة'
    if ok and cached and cached.is_file():
     with Image.open(cached) as im:
      return im.convert('RGB').copy(),'معاينة هندسية كاملة جاهزة — اضغط «عارض CAD التفاعلي» للتكبير والقياس'
   except Exception:
    pass

  if _is_cancelled():
   return self.make_card(p.name,'CAD','تم إلغاء المعاينة'),'تم إلغاء المعاينة'
  thumb,note=self._extract_dwg_thumbnail(p,token)
  if thumb:
   framed=self.frame_image(thumb,note)
   if cached and ('AutoCAD' in note or 'مضمنة' in note or 'Windows' in note):
    try:
     tmp_png=cached.with_name(f'{cached.name}.part.{os.getpid()}.{threading.get_ident()}.png')
     framed.save(tmp_png,'PNG')
     os.replace(tmp_png,cached)
    except Exception:pass
   return framed,note
  return self.make_card(p.name,'لوحة AutoCAD DWG',note),note

 def _fit_embedded_image(self,raw,min_side=48):
  try:
   im=Image.open(io.BytesIO(raw));w,h=im.size
   if w<min_side or h<min_side or w*h>MAX_EMBEDDED_IMAGE_PIXELS:return None
   im.load();out=im.convert('RGB');out.thumbnail((900,750),Image.Resampling.BILINEAR)
   return out
  except Exception:return None

 def _extract_dwg_thumbnail(self,p,token=None):
  header_preview=None;header_note='معاينة DWG مضمنة من داخل الملف'
  try:
   # لا نقرأ ملف DWG كاملًا في الذاكرة (قد يتجاوز 100 ميجابايت)؛
   # نمسح أول 32 ميجابايت فقط حيث توجد رؤوس المقاطع والمعاينات المضمنة.
   with p.open('rb') as fh:data=fh.read(MAX_DWG_SCAN_BYTES)
   for sig,ext in ((b'\x89PNG\r\n\x1a\n','PNG'),(b'\xff\xd8\xff','JPEG')):
    idx=data.find(sig)
    while idx!=-1:
     out=self._fit_embedded_image(data[idx:idx+1_500_000])
     if out is not None:
      if max(out.size)>=360:return out,f'معاينة DWG مضمنة ({ext})'
      header_preview=out;break
     idx=data.find(sig,idx+4)
   if len(data)>=32 and data[:2]==b'AC' and header_preview is None:
    sentinel=bytes.fromhex('1F256D07D43628289D57CA3F9D44102B')
    pos=data.find(sentinel)
    candidates=[pos+16] if pos!=-1 else []
    try:candidates.append(int.from_bytes(data[13:17],'little'))
    except Exception:pass
    for start in candidates:
     if start<=0 or start+10>=len(data):continue
     try:
      count=data[start+4];cursor=start+5
      for _ in range(min(count,12)):
       if cursor+9>len(data):break
       code=data[cursor];offset=int.from_bytes(data[cursor+1:cursor+5],'little');size=int.from_bytes(data[cursor+5:cursor+9],'little');cursor+=9
       if offset<=0 or size<=40 or offset+size>len(data):continue
       chunk=data[offset:offset+size]
       if code==6 or chunk.startswith(b'\x89PNG\r\n\x1a\n'):
        out=self._fit_embedded_image(chunk,32)
        if out is not None:header_preview=out;header_note='معاينة DWG مضمنة (PNG)';break
       if code==2:
        bmp=chunk if chunk[:2]==b'BM' else b'BM'+(len(chunk)+14).to_bytes(4,'little')+b'\x00\x00\x00\x00'+int(54).to_bytes(4,'little')+chunk
        for raw in (bmp,chunk):
         out=self._fit_embedded_image(raw,32)
         if out is not None:
          header_preview=out;header_note='معاينة DWG مضمنة من رأس اللوحة';break
        if header_preview:break
      if header_preview:break
     except Exception:continue
  except Exception:pass
  try:dwg_size=p.stat().st_size
  except OSError:dwg_size=0
  if token is not None and token != getattr(self,'preview_token',0):
   return None,'تم إلغاء معاينة اللوحة السابقة'
  if dwg_size>MAX_DWG_PLOT_BYTES:
   acad_img,acad_note=None,'تم تجاوز الرسم عبر AutoCAD لأن ملف اللوحة كبير جدًا'
  else:
   acad_img,acad_note=self._plot_dwg_with_autocad(p,token)
  if acad_img:return acad_img,acad_note
  if header_preview is not None:
   if max(header_preview.size)<260:
    scale=max(2,min(3,360//max(1,max(header_preview.size))))
    header_preview=header_preview.resize((header_preview.width*scale,header_preview.height*scale),Image.Resampling.BICUBIC)
   return header_preview,header_note+(' — جودة المصغرة داخل هذا الملف منخفضة من المصدر' if max(header_preview.size)<420 else '')
  shell=self._windows_shell_thumbnail(p,512)
  if shell:return shell,'معاينة DWG عبر مصغرات Windows'
  version=''
  try:
   with p.open('rb') as f:version=f.read(6).decode('ascii',errors='ignore')
  except Exception:pass
  return None,f'هذا الملف ({version or "DWG"}) لا يحتوي على صورة معاينة مضمنة واضحـة، ولم تتوفر أداة رسم AutoCAD الخلفية ({acad_note}).'

 def _find_accoreconsole(self):
  cached=getattr(self,'_accoreconsole_path',None)
  if cached is not None:return cached if cached and cached.is_file() else None
  try:
   import cad_engine as ce
   kind,exe=ce.find_dwg_converter()
   if kind=='autocad' and exe and Path(exe).is_file():
    self._accoreconsole_path=Path(exe)
    return Path(exe)
  except Exception:pass
  roots=[Path(os.environ.get('ProgramFiles','C:/Program Files'))/'Autodesk',Path(os.environ.get('ProgramFiles(x86)','C:/Program Files (x86)'))/'Autodesk']
  found=[]
  for root in roots:
   if root.is_dir():
    try:found.extend(root.glob('AutoCAD */accoreconsole.exe'))
    except OSError:pass
  found=sorted(found,key=lambda x:str(x),reverse=True)
  self._accoreconsole_path=found[0] if found else False
  return found[0] if found else None

 def _plot_dwg_with_autocad(self,p,token=None):
  console=self._find_accoreconsole()
  if not console:return None,'accoreconsole غير موجود'
  fitz=None
  try:import fitz
  except ImportError:pass
  workdir=Path(tempfile.mkdtemp(prefix='rasd_dwg_'))
  try:
   if token is not None and token != getattr(self,'preview_token',0):return None,'تم إلغاء معاينة اللوحة السابقة'
   src=workdir/'input.dwg';out_png=workdir/'preview.png';out_pdf=workdir/'preview.pdf';scr=workdir/'render.scr'
   shutil.copy2(p,src)
   png_path=str(out_png).replace('\\','/');pdf_path=str(out_pdf).replace('\\','/')
   script='\n'.join([
    'FILEDIA 0','CMDDIA 0','BACKGROUNDPLOT 0','TILEMODE 1','_.ZOOM _E',
    f'_.PNGOUT "{png_path}" ','_.QUIT _Y',''
   ])
   scr.write_text(script,encoding='utf-8')
   flags=getattr(subprocess,'CREATE_NO_WINDOW',0)
   proc=subprocess.Popen([str(console),'/i',str(src),'/s',str(scr),'/l','en-US'],cwd=str(workdir),stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=flags)
   self.cad_preview_process=proc
   try:proc.wait(timeout=35)
   finally:
    if getattr(self,'cad_preview_process',None) is proc:self.cad_preview_process=None
   if out_png.is_file() and out_png.stat().st_size>200:
    with Image.open(out_png) as im:
     rendered=self._prepare_rendered_cad_image(im)
     if rendered:return rendered,'معاينة مرسومة بدقة عبر AutoCAD'
   if token is not None and token != getattr(self,'preview_token',0):return None,'تم إلغاء معاينة اللوحة السابقة'
   if fitz:
    pdf_layouts=[]
    for layout in ('Model','Layout1','Layout2'):
     candidate=workdir/f'preview_{layout}.pdf';cand_path=str(candidate).replace('\\','/')
     pdf_layouts.extend([
      f'_.-PLOT _Y "{layout}" "DWG To PDF.pc3" "ISO full bleed A3 (420.00 x 297.00 MM)" _M _L _E _F _C _Y "monochrome.ctb" _Y _N "{cand_path}" _N _Y',
      f'_.-PLOT _Y "{layout}" "AutoCAD PDF (General Documentation).pc3" "ISO full bleed A3 (420.00 x 297.00 MM)" _M _L _N _E _F _C _Y "." _Y _N "{cand_path}" _N _Y'
     ])
    scr.write_text('\n'.join(['FILEDIA 0','CMDDIA 0','BACKGROUNDPLOT 0',*pdf_layouts,'_.QUIT _Y','']),encoding='utf-8')
    if token is not None and token != getattr(self,'preview_token',0):return None,'تم إلغاء معاينة اللوحة السابقة'
    proc=subprocess.Popen([str(console),'/i',str(src),'/s',str(scr),'/l','en-US'],cwd=str(workdir),stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=flags)
    self.cad_preview_process=proc
    try:proc.wait(timeout=45)
    finally:
     if getattr(self,'cad_preview_process',None) is proc:self.cad_preview_process=None
    if token is not None and token != getattr(self,'preview_token',0):return None,'تم إلغاء معاينة اللوحة السابقة'
    for candidate in sorted(workdir.glob('preview_*.pdf')):
     if candidate.stat().st_size<=400:continue
     doc=fitz.open(str(candidate))
     try:
      rect=doc[0].rect
      scale=min(1.8,2200.0/max(1.0,float(rect.width or 1.0)),2200.0/max(1.0,float(rect.height or 1.0)))
      pix=doc[0].get_pixmap(matrix=fitz.Matrix(scale,scale),alpha=False)
      im=Image.frombytes('RGB',[pix.width,pix.height],pix.samples);del pix
     finally:doc.close()
     rendered=self._prepare_rendered_cad_image(im)
     if rendered:return rendered,'معاينة PDF هندسية عبر AutoCAD'
   return None,'لم ينتج AutoCAD صورة لهذه اللوحة'
  except subprocess.TimeoutExpired:
   proc=getattr(self,'cad_preview_process',None)
   if proc and proc.poll() is None:
    try:proc.kill()
    except OSError:pass
   return None,'انتهت مهلة رسم اللوحة المعقدة'
  except Exception as e:
   return None,str(e)[:60]
  finally:
   shutil.rmtree(workdir,ignore_errors=True)

 def _prepare_rendered_cad_image(self,im):
  rgb=im.convert('RGB');bg=rgb.getpixel((0,0));diff=ImageChops.difference(rgb,Image.new('RGB',rgb.size,bg)).convert('L')
  bbox=diff.point(lambda p:255 if p>8 else 0).getbbox()
  if not bbox:return None
  pad=18;left=max(0,bbox[0]-pad);top=max(0,bbox[1]-pad);right=min(rgb.width,bbox[2]+pad);bottom=min(rgb.height,bbox[3]+pad)
  cropped=rgb.crop((left,top,right,bottom))
  if sum(bg)<120:cropped=ImageOps.invert(cropped)
  cropped.thumbnail((1100,850),Image.Resampling.BILINEAR)
  return cropped

 def _windows_shell_thumbnail(self,p,size=512):
  if os.name!='nt':return None
  try:
   from ctypes import wintypes
   class GUID(ctypes.Structure):
    _fields_=[('Data1',ctypes.c_ulong),('Data2',ctypes.c_ushort),('Data3',ctypes.c_ushort),('Data4',ctypes.c_ubyte*8)]
   class SIZE(ctypes.Structure):
    _fields_=[('cx',ctypes.c_long),('cy',ctypes.c_long)]
   class BITMAP(ctypes.Structure):
    _fields_=[('bmType',ctypes.c_long),('bmWidth',ctypes.c_long),('bmHeight',ctypes.c_long),('bmWidthBytes',ctypes.c_long),('bmPlanes',ctypes.c_ushort),('bmBitsPixel',ctypes.c_ushort),('bmBits',ctypes.c_void_p)]
   class BITMAPINFOHEADER(ctypes.Structure):
    _fields_=[('biSize',wintypes.DWORD),('biWidth', ctypes.c_long),('biHeight',ctypes.c_long),('biPlanes',wintypes.WORD),('biBitCount',wintypes.WORD),('biCompression',wintypes.DWORD),('biSizeImage',wintypes.DWORD),('biXPelsPerMeter',ctypes.c_long),('biYPelsPerMeter',ctypes.c_long),('biClrUsed',wintypes.DWORD),('biClrImportant',wintypes.DWORD)]
   class BITMAPINFO(ctypes.Structure):
    _fields_=[('bmiHeader',BITMAPINFOHEADER),('bmiColors',wintypes.DWORD*3)]
   ole32=ctypes.windll.ole32;shell32=ctypes.windll.shell32;gdi32=ctypes.windll.gdi32;user32=ctypes.windll.user32
   ole32.CoInitialize(None)
   try:
    iid=GUID(0xbcc18b79,0xba16,0x442f,(ctypes.c_ubyte*8)(0x80,0xc4,0x8a,0x59,0xc3,0x0c,0x46,0x3b))
    shell32.SHCreateItemFromParsingName.argtypes=[wintypes.LPCWSTR,ctypes.c_void_p,ctypes.POINTER(GUID),ctypes.POINTER(ctypes.c_void_p)]
    shell32.SHCreateItemFromParsingName.restype=ctypes.c_long
    item=ctypes.c_void_p()
    if shell32.SHCreateItemFromParsingName(str(p),None,ctypes.byref(iid),ctypes.byref(item))!=0 or not item:return None
    vtable=ctypes.cast(item,ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    get_image=ctypes.WINFUNCTYPE(ctypes.c_long,ctypes.c_void_p,SIZE,ctypes.c_int,ctypes.POINTER(wintypes.HBITMAP))(vtable[3])
    release=ctypes.WINFUNCTYPE(ctypes.c_ulong,ctypes.c_void_p)(vtable[2])
    hbmp=wintypes.HBITMAP()
    try:
     hr=get_image(item,SIZE(size,size),0x00000008,ctypes.byref(hbmp))
     if hr!=0 or not hbmp:hr=get_image(item,SIZE(size,size),0x00000000,ctypes.byref(hbmp))
     if hr!=0 or not hbmp:return None
     bmp=BITMAP()
     if gdi32.GetObjectW(hbmp,ctypes.sizeof(bmp),ctypes.byref(bmp))==0 or bmp.bmWidth<48 or bmp.bmHeight<48:return None
     bi=BITMAPINFO();bi.bmiHeader.biSize=ctypes.sizeof(BITMAPINFOHEADER);bi.bmiHeader.biWidth=bmp.bmWidth;bi.bmiHeader.biHeight=-bmp.bmHeight;bi.bmiHeader.biPlanes=1;bi.bmiHeader.biBitCount=32;bi.bmiHeader.biCompression=0
     buf=ctypes.create_string_buffer(bmp.bmWidth*bmp.bmHeight*4);hdc=user32.GetDC(0)
     try:gdi32.GetDIBits(hdc,hbmp,0,bmp.bmHeight,buf,ctypes.byref(bi),0)
     finally:user32.ReleaseDC(0,hdc)
     im=Image.frombuffer('RGBA',(bmp.bmWidth,bmp.bmHeight),buf,'raw','BGRA',0,1).convert('RGB')
     stat=ImageStat.Stat(im.convert('L'))
     if stat.stddev[0]<4.5:return None
     im.thumbnail((900,750),Image.Resampling.BILINEAR)
     return im
    finally:
     if hbmp:gdi32.DeleteObject(hbmp)
     release(item)
   finally:ole32.CoUninitialize()
  except Exception:
   return None

 def _font(self,size,bold=False):
  names=('segoeuib.ttf','arialbd.ttf','tahomabd.ttf','consolab.ttf') if bold else ('segoeui.ttf','tahoma.ttf','arial.ttf','consola.ttf')
  for name in names:
   for candidate in (Path('C:/Windows/Fonts')/name,Path(name)):
    try:return ImageFont.truetype(str(candidate),size)
    except Exception:pass
  return ImageFont.load_default()

 def _is_rtl_text(self,text):
  """يحدد اتجاه الفقرة من أول حرف قوي (عربي = RTL، لاتيني = LTR)."""
  for ch in str(text):
   if _ARABIC_TEXT_RE.match(ch):return True
   if ch.isalpha():return False
  return False

 def _translate_ui(self,text):
  """يترجم تسمية واجهة قبل لفّها إلى أسطر (بدون تشكيل)."""
  try:return tr(str(text))
  except Exception:return str(text)

 def _display_text(self,text,translate=False):
  """يترجم تسميات الواجهة عند الحاجة ثم يشكّل العربية ويعيد ترتيبها بصريًا."""
  value=str(text)
  if translate:
   try:value=tr(value)
   except Exception:pass
  if _ARABIC_TEXT_RE.search(value) and _arabic_reshaper is not None and _bidi_get_display is not None:
   try:value=_bidi_get_display(_arabic_reshaper.reshape(value))
   except Exception:pass
  return value

 def _draw_text(self,draw,xy,text,fill,font,right=None,translate=False):
  """يرسم نصًا مع محاذاة يمين صحيحة للفقرات العربية."""
  shown=self._display_text(text,translate=translate)
  if right is not None and self._is_rtl_text(text):
   draw.text((right,xy[1]),shown,fill=fill,font=font,anchor='ra')
  else:
   draw.text(xy,shown,fill=fill,font=font)
