# Rasd - محرك الطباعة السريعة (PDF / Excel / Word / الصور) بدون مكتبات خارجية إضافية
# هذا الملف مستقل عن Tk حتى يسهل اختباره، ويعتمد على Win32 GDI32 وOffice COM وPIL وPyMuPDF.
import csv
import ctypes
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import textwrap
import threading
from ctypes import wintypes as wt
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

try:
    import arabic_reshaper as _arabic_reshaper
    from bidi.algorithm import get_display as _bidi_get_display
except Exception:
    _arabic_reshaper = None
    _bidi_get_display = None

PDF_EXTS = frozenset({'.pdf'})
EXCEL_EXTS = frozenset({'.xlsx', '.xls', '.xlsm', '.xlsb', '.csv', '.tsv'})
WORD_EXTS = frozenset({'.docx', '.doc'})
IMAGE_EXTS = frozenset({'.png', '.jpg', '.jpeg', '.bmp', '.gif', '.tif', '.tiff', '.webp'})
PRINTABLE_EXTS = PDF_EXTS | EXCEL_EXTS | WORD_EXTS | IMAGE_EXTS

PAPER_SIZES = {
    'default': 0,
    'A4': 9,       # DMPAPER_A4
    'A3': 8,       # DMPAPER_A3
    'Letter': 1,   # DMPAPER_LETTER
}

PAPER_MM = {
    'default': (210, 297),
    'A4': (210, 297),
    'A3': (297, 420),
    'Letter': (216, 279),
}

DUPLEX_MODES = {
    'simplex': 1,     # DMDUP_SIMPLEX (وجه واحد)
    'long_edge': 2,   # DMDUP_VERTICAL (وش وضهر - قلب طويل)
    'short_edge': 3,  # DMDUP_HORIZONTAL (وش وضهر - قلب قصير)
}

EXCEL_SCALE_MODES = ('original', 'fit_cols', 'fit_rows', 'fit_page')

_OFFICE_EXPORT_LOCK = threading.Lock()

_ARABIC_DIGITS = str.maketrans('٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹', '01234567890123456789')
_ARABIC_TEXT_RE = re.compile(r'[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff\ufb50-\ufdff\ufe70-\ufeff]')

# سقف آمن للبكسلات أثناء الطباعة لحماية الذاكرة في لوحات CAD/PDF الضخمة
MAX_PRINT_PAGE_SIDE = 4200
MAX_PRINT_PAGE_PIXELS = 14_000_000


def is_printable_ext(path):
    """هل امتداد المسار ضمن الأنواع المدعومة للطباعة السريعة؟"""
    if not path:
        return False
    try:
        return Path(path).suffix.lower() in PRINTABLE_EXTS
    except (TypeError, ValueError):
        return False


def is_printable_file(path):
    """هل المسار ملف موجود فعليًا ومن الأنواع المدعومة للطباعة؟"""
    if not path:
        return False
    try:
        p = Path(path)
        return p.is_file() and p.suffix.lower() in PRINTABLE_EXTS
    except (OSError, TypeError, ValueError):
        return False


def printable_kind(path):
    """يعيد تصنيف الملف القابل للطباعة: PDF / Excel / Word / الصور / None."""
    if not path:
        return None
    try:
        ext = Path(path).suffix.lower()
    except (TypeError, ValueError):
        return None
    if ext in PDF_EXTS:
        return 'PDF'
    if ext in EXCEL_EXTS:
        return 'Excel'
    if ext in WORD_EXTS:
        return 'Word'
    if ext in IMAGE_EXTS:
        return 'الصور'
    return None


def parse_page_range(text, total_pages=None):
    """يحوّل نص نطاق الصفحات مثل '1-3, 5' إلى قائمة أرقام صفحات تبدأ من 1.

    يعيد None عندما يكون النص فارغًا أو يعني «الكل».
    يدعم الأرقام العربية والفاصلة العربية.
    """
    raw = str(text or '').strip().translate(_ARABIC_DIGITS)
    if not raw or raw.casefold() in ('all', 'الكل', '*'):
        return None
    normalized = raw.replace('،', ',').replace('؛', ',').replace(';', ',')
    pages = []
    seen = set()
    for part in normalized.split(','):
        token = part.strip()
        if not token:
            continue
        if '-' in token:
            pieces = token.split('-')
            if len(pieces) != 2 or not pieces[0].strip().isdigit() or not pieces[1].strip().isdigit():
                raise ValueError(f'نطاق صفحات غير صالح: «{token}». استخدم صيغة مثل 1-3, 5.')
            start, end = int(pieces[0].strip()), int(pieces[1].strip())
            if start < 1 or end < start:
                raise ValueError(f'نطاق صفحات غير صالح: «{token}».')
            if total_pages is not None and start > total_pages:
                raise ValueError(f'رقم الصفحة {start} أكبر من إجمالي الصفحات ({total_pages}).')
            limit = min(end, total_pages) if total_pages is not None else end
            if limit - start > 2000:
                raise ValueError('نطاق الصفحات كبير جدًا في عملية طباعة واحدة.')
            for page in range(start, limit + 1):
                if page not in seen:
                    seen.add(page)
                    pages.append(page)
        else:
            if not token.isdigit():
                raise ValueError(f'رقم صفحة غير صالح: «{token}». استخدم أرقامًا مثل 1-3, 5.')
            page = int(token)
            if page < 1:
                raise ValueError('أرقام الصفحات تبدأ من 1.')
            if total_pages is not None and page > total_pages:
                raise ValueError(f'رقم الصفحة {page} أكبر من إجمالي الصفحات ({total_pages}).')
            if page not in seen:
                seen.add(page)
                pages.append(page)
    if not pages:
        raise ValueError('لم يتم تحديد صفحات صالحة للطباعة.')
    return pages


# ---------------------------------------------------------------------------
# استعلام الطابعات وخصائصها (Win32 winspool.drv)
# ---------------------------------------------------------------------------
def list_printers():
    """يعيد (قائمة أسماء الطابعات، اسم الطابعة الافتراضية)."""
    if os.name != 'nt':
        return [], ''
    printers = []
    default_printer = ''
    try:
        winspool = ctypes.WinDLL('winspool.drv', use_last_error=True)
        buf_size = wt.DWORD(0)
        winspool.GetDefaultPrinterW(None, ctypes.byref(buf_size))
        if buf_size.value:
            buf = ctypes.create_unicode_buffer(buf_size.value)
            if winspool.GetDefaultPrinterW(buf, ctypes.byref(buf_size)):
                default_printer = buf.value.strip()

        needed = wt.DWORD(0)
        returned = wt.DWORD(0)
        flags = 0x00000002 | 0x00000004  # PRINTER_ENUM_LOCAL | PRINTER_ENUM_CONNECTIONS
        winspool.EnumPrintersW(flags, None, 4, None, 0, ctypes.byref(needed), ctypes.byref(returned))
        if needed.value:
            class PRINTER_INFO_4W(ctypes.Structure):
                _fields_ = [
                    ('pPrinterName', wt.LPWSTR),
                    ('pServerName', wt.LPWSTR),
                    ('Attributes', wt.DWORD),
                ]
            raw = (ctypes.c_byte * needed.value)()
            if winspool.EnumPrintersW(flags, None, 4, raw, needed.value, ctypes.byref(needed), ctypes.byref(returned)):
                arr = ctypes.cast(raw, ctypes.POINTER(PRINTER_INFO_4W))
                for idx in range(returned.value):
                    name = (arr[idx].pPrinterName or '').strip()
                    if name and name not in printers:
                        printers.append(name)
    except Exception:
        pass
    if default_printer and default_printer in printers:
        printers.remove(default_printer)
        printers.insert(0, default_printer)
    elif default_printer:
        printers.insert(0, default_printer)
    return printers, default_printer


def open_printer_properties(printer_name):
    """يفتح نافذة خصائص الطابعة الأصلية في ويندوز لتعديل إعدادات التعريف المتقدمة."""
    if os.name != 'nt' or not printer_name:
        return False
    try:
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000)
        subprocess.Popen(
            ['rundll32.exe', 'printui.dll,PrintUIEntry', '/e', '/n', str(printer_name)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags
        )
        return True
    except OSError:
        return False


# ---------------------------------------------------------------------------
# فحص معلومات الملف قبل الطباعة
# ---------------------------------------------------------------------------
def inspect_file(path):
    """يقرأ معلومات سريعة عن الملف (عدد الصفحات أو أسماء الشيتات أو أبعاد الصورة)."""
    p = Path(path)
    kind = printable_kind(p)
    info = {
        'path': p,
        'name': p.name,
        'ext': p.suffix.lower(),
        'kind': kind or '',
        'page_count': None,
        'sheets': [],
        'width': None,
        'height': None,
    }
    if not p.is_file() or not kind:
        return info

    if kind == 'PDF':
        try:
            import fitz
            doc = fitz.open(str(p))
            try:
                info['page_count'] = len(doc)
                if len(doc) > 0:
                    rect = doc[0].rect
                    info['width'] = int(round(rect.width))
                    info['height'] = int(round(rect.height))
            finally:
                doc.close()
            return info
        except Exception:
            pass
        try:
            from pypdf import PdfReader
            reader = PdfReader(str(p))
            info['page_count'] = len(reader.pages)
        except Exception:
            pass
        return info

    if kind == 'الصور':
        try:
            with Image.open(p) as im:
                info['width'], info['height'] = im.size
                info['page_count'] = max(1, int(getattr(im, 'n_frames', 1) or 1))
        except Exception:
            info['page_count'] = 1
        return info

    if kind == 'Excel':
        ext = p.suffix.lower()
        if ext in ('.csv', '.tsv'):
            info['sheets'] = [p.stem or 'CSV']
        elif ext == '.xls':
            try:
                import xlrd
                book = xlrd.open_workbook(str(p), on_demand=True)
                try:
                    info['sheets'] = list(book.sheet_names())
                finally:
                    book.release_resources()
            except Exception:
                pass
        elif ext == '.xlsb':
            try:
                from pyxlsb import open_workbook as open_xlsb
                with open_xlsb(str(p)) as wb:
                    info['sheets'] = list(wb.sheets)
            except Exception:
                pass
        else:
            try:
                import openpyxl
                wb = openpyxl.load_workbook(str(p), read_only=True, data_only=True)
                try:
                    info['sheets'] = list(wb.sheetnames)
                finally:
                    wb.close()
            except Exception:
                pass
        return info

    return info


# ---------------------------------------------------------------------------
# مساعدات النصوص العربية والرسم لصفحات المعاينة والطباعة البديلة
# ---------------------------------------------------------------------------
def _shape_text(text):
    value = str(text or '')
    if _arabic_reshaper and _bidi_get_display and _ARABIC_TEXT_RE.search(value):
        try:
            return _bidi_get_display(_arabic_reshaper.reshape(value))
        except Exception:
            pass
    return value


def _load_font(size, bold=False):
    candidates = (
        ['arialbd.ttf', 'tahomabd.ttf', 'seguisb.ttf', 'DejaVuSans-Bold.ttf']
        if bold else
        ['arial.ttf', 'tahoma.ttf', 'segoeui.ttf', 'DejaVuSans.ttf']
    )
    win_fonts = Path(os.environ.get('WINDIR', r'C:\Windows')) / 'Fonts'
    for name in candidates:
        for folder in (win_fonts, Path('.')):
            candidate = folder / name
            if candidate.is_file():
                try:
                    return ImageFont.truetype(str(candidate), size)
                except OSError:
                    continue
    return ImageFont.load_default()


def _draw_aligned_text(draw, x_left, x_right, y, text, font, fill=(20, 20, 20)):
    raw = str(text or '')
    rtl = bool(_ARABIC_TEXT_RE.search(raw))
    shaped = _shape_text(raw)
    if rtl:
        try:
            bbox = draw.textbbox((0, 0), shaped, font=font)
            tw = bbox[2] - bbox[0]
        except Exception:
            tw = len(shaped) * 7
        draw.text((max(x_left, x_right - tw), y), shaped, fill=fill, font=font)
    else:
        draw.text((x_left, y), shaped, fill=fill, font=font)


def _read_excel_rows(path, sheet_name=None, max_rows=500, max_cols=16):
    p = Path(path)
    ext = p.suffix.lower()
    rows = []
    used_sheet = sheet_name or p.stem

    def fmt(val):
        if val is None:
            return ''
        if isinstance(val, float):
            return str(int(val)) if val.is_integer() else f'{val:,.2f}'.rstrip('0').rstrip('.')
        return str(val).strip().replace('\n', ' ')

    if ext in ('.csv', '.tsv'):
        delim = '\t' if ext == '.tsv' else ','
        raw = None
        for enc in ('utf-8-sig', 'cp1256', 'utf-8', 'latin-1'):
            try:
                with p.open('r', encoding=enc, errors='strict', newline='') as f:
                    raw = list(csv.reader(f, delimiter=delim))
                break
            except Exception:
                continue
        if raw is None:
            with p.open('r', encoding='utf-8', errors='replace', newline='') as f:
                raw = list(csv.reader(f, delimiter=delim))
        for r in raw:
            if any(str(x or '').strip() for x in r):
                rows.append([fmt(x) for x in r[:max_cols]])
                if len(rows) >= max_rows:
                    break
        return used_sheet, rows

    if ext == '.xls':
        import xlrd
        book = xlrd.open_workbook(str(p), on_demand=True)
        try:
            names = list(book.sheet_names()) or ['Sheet1']
            used_sheet = sheet_name if sheet_name in names else names[0]
            sh = book.sheet_by_name(used_sheet)
            for r_idx in range(min(sh.nrows, max_rows * 2)):
                vals = [sh.cell_value(r_idx, c_idx) for c_idx in range(min(sh.ncols, max_cols))]
                if any(str(x or '').strip() for x in vals):
                    rows.append([fmt(x) for x in vals])
                    if len(rows) >= max_rows:
                        break
        finally:
            book.release_resources()
        return used_sheet, rows

    if ext == '.xlsb':
        from pyxlsb import open_workbook as open_xlsb
        with open_xlsb(str(p)) as wb:
            names = list(wb.sheets) or ['Sheet1']
            used_sheet = sheet_name if sheet_name in names else names[0]
            with wb.get_sheet(used_sheet) as sh:
                for row in sh.rows():
                    vals = [cell.v for cell in row[:max_cols]]
                    if any(str(x or '').strip() for x in vals):
                        rows.append([fmt(x) for x in vals])
                        if len(rows) >= max_rows:
                            break
        return used_sheet, rows

    import openpyxl
    wb = openpyxl.load_workbook(str(p), read_only=True, data_only=True)
    try:
        names = list(wb.sheetnames) or ['Sheet1']
        used_sheet = sheet_name if sheet_name in names else names[0]
        ws = wb[used_sheet]
        for row in ws.iter_rows(min_row=1, max_row=max_rows * 2, max_col=max_cols, values_only=True):
            if any(x is not None and str(x).strip() != '' for x in row):
                rows.append([fmt(x) for x in row])
                if len(rows) >= max_rows:
                    break
    finally:
        wb.close()
    return used_sheet, rows


def _render_table_pages(title, sheet_name, rows, page_size_px=(1654, 2339)):
    """يحوّل جدول بيانات إلى صفحات صور بيضاء نظيفة جاهزة للطباعة عبر GDI."""
    w, h = page_size_px
    margin = max(60, int(w * 0.045))
    header_h = 90
    footer_h = 50
    row_h = 44

    max_cols = max((len(r) for r in rows), default=1)
    max_cols = max(1, min(max_cols, 12))
    trimmed = [r[:max_cols] + [''] * max(0, max_cols - len(r)) for r in rows]

    usable_h = h - margin * 2 - header_h - footer_h
    rows_per_page = max(5, usable_h // row_h)

    head_row = trimmed[0] if trimmed else ['']
    body_rows = trimmed[1:] if len(trimmed) > 1 else []
    if not body_rows:
        chunks = [[]]
    else:
        chunks = [body_rows[i:i + rows_per_page - 1] for i in range(0, len(body_rows), max(1, rows_per_page - 1))]

    title_font = _load_font(28, bold=True)
    sub_font = _load_font(20, bold=False)
    cell_bold = _load_font(19, bold=True)
    cell_font = _load_font(18, bold=False)

    table_w = w - margin * 2
    col_w = table_w // max_cols
    pages = []
    total_pages = len(chunks)

    for page_idx, chunk in enumerate(chunks, start=1):
        im = Image.new('RGB', (w, h), (255, 255, 255))
        d = ImageDraw.Draw(im)
        _draw_aligned_text(d, margin, w - margin, margin, title, title_font, fill=(15, 23, 42))
        _draw_aligned_text(d, margin, w - margin, margin + 40, f'{sheet_name}', sub_font, fill=(71, 85, 105))
        y = margin + header_h

        page_rows = [head_row] + chunk
        for r_i, row in enumerate(page_rows):
            bg = (226, 232, 240) if r_i == 0 else ((248, 250, 252) if r_i % 2 == 0 else (255, 255, 255))
            d.rectangle((margin, y, margin + col_w * max_cols, y + row_h), fill=bg, outline=(148, 163, 184), width=1)
            for c_i in range(max_cols):
                x1 = margin + c_i * col_w
                x2 = x1 + col_w
                d.line([(x1, y), (x1, y + row_h)], fill=(148, 163, 184), width=1)
                val = str(row[c_i] or '')[:max(8, col_w // 10)]
                _draw_aligned_text(d, x1 + 8, x2 - 8, y + 10, val, cell_bold if r_i == 0 else cell_font,
                                   fill=(15, 23, 42))
            y += row_h

        footer = f'{page_idx} / {total_pages}'
        d.text((w // 2 - 30, h - margin - 24), footer, fill=(100, 116, 139), font=sub_font)
        pages.append(im)
    return pages


def _render_docx_pages(path, page_size_px=(1654, 2339)):
    """يحوّل ملف .docx إلى صفحات صور نظيفة جاهزة للطباعة كبديل عند عدم توفر Word."""
    from docx import Document
    doc = Document(str(path))
    lines = []
    for para in doc.paragraphs:
        txt = para.text.strip()
        if txt:
            lines.append(txt)
        elif lines and lines[-1] != '':
            lines.append('')
    for tb in doc.tables:
        lines.append('─' * 50)
        for row in tb.rows:
            vals = [c.text.strip().replace('\n', ' ') for c in row.cells]
            if any(vals):
                lines.append(' | '.join(v for v in vals if v))
        lines.append('')
    if not lines:
        lines = [Path(path).name]

    w, h = page_size_px
    margin = max(72, int(w * 0.06))
    font = _load_font(24, bold=False)
    sub_font = _load_font(18, bold=False)
    line_h = 36
    wrap_chars = max(40, (w - margin * 2) // 13)

    wrapped = []
    for line in lines:
        if not line:
            wrapped.append('')
        else:
            wrapped.extend(textwrap.wrap(line, width=wrap_chars) or [''])

    lines_per_page = max(10, (h - margin * 2 - 60) // line_h)
    chunks = [wrapped[i:i + lines_per_page] for i in range(0, len(wrapped), lines_per_page)] or [['']]
    pages = []
    total = len(chunks)
    for idx, chunk in enumerate(chunks, start=1):
        im = Image.new('RGB', (w, h), (255, 255, 255))
        d = ImageDraw.Draw(im)
        y = margin
        for line in chunk:
            if line:
                _draw_aligned_text(d, margin, w - margin, y, line, font, fill=(15, 23, 42))
            y += line_h
        d.text((w // 2 - 30, h - margin - 20), f'{idx} / {total}', fill=(100, 116, 139), font=sub_font)
        pages.append(im)
    return pages


# ---------------------------------------------------------------------------
# معاينة صفحة الورقة داخل نافذة الطباعة السريعة
# ---------------------------------------------------------------------------
def _paper_aspect(paper_size, orientation, content_w, content_h):
    pw, ph = PAPER_MM.get(paper_size or 'default', (210, 297))
    if orientation == 'landscape':
        return ph, pw
    if orientation == 'portrait':
        return pw, ph
    # auto
    if content_w and content_h and content_w > content_h * 1.05:
        return ph, pw
    return pw, ph


def render_preview_page_ex(path, page_index=0, sheet_name=None, max_size=(340, 440),
                           fit_mode='fit', orientation='auto', color_mode='color', paper_size='default',
                           excel_scope='active', excel_scale='original', cache_dir=None, use_office_com=True):
    """ينشئ صورة معاينة لشكل الورقة المطبوعة ويعيد (paper_image, note, total_pages)."""
    p = Path(path)
    kind = printable_kind(p)
    content = None
    note = ''
    total_pages = 1
    native_office_pdf = False

    try:
        if kind == 'PDF':
            try:
                import fitz
                doc = fitz.open(str(p))
                try:
                    total_pages = max(1, len(doc))
                    idx = max(0, min(int(page_index), total_pages - 1))
                    page = doc[idx]
                    rect = page.rect
                    scale = min(1.5, 900.0 / max(1.0, max(rect.width, rect.height)))
                    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
                    content = Image.frombytes('RGB', [pix.width, pix.height], pix.samples)
                    note = f'صفحة {idx + 1} من {total_pages}'
                finally:
                    doc.close()
            except Exception:
                note = 'معاينة PDF المباشرة غير متاحة'
        elif kind == 'الصور':
            with Image.open(p) as im:
                total_pages = max(1, int(getattr(im, 'n_frames', 1) or 1))
                idx = max(0, min(int(page_index), total_pages - 1))
                try:
                    im.seek(idx)
                except EOFError:
                    pass
                content = ImageOps.exif_transpose(im).convert('RGB')
                content.thumbnail((1000, 1000), Image.Resampling.BILINEAR)
                note = f'{im.width}×{im.height}' + (f' · صفحة {idx + 1}/{total_pages}' if total_pages > 1 else '')
        elif kind == 'Excel':
            pdf_path = None
            if use_office_com and _has_fitz() and p.suffix.lower() not in ('.csv', '.tsv'):
                pdf_path = export_office_to_pdf_cached(
                    p, cache_dir=cache_dir, excel_scope=excel_scope, excel_sheet=sheet_name or '',
                    excel_scale=excel_scale, orientation=orientation, paper_size=paper_size,
                    color_mode=color_mode,
                )
            if pdf_path and pdf_path.is_file() and _has_fitz():
                import fitz
                doc = fitz.open(str(pdf_path))
                try:
                    total_pages = max(1, len(doc))
                    idx = max(0, min(int(page_index), total_pages - 1))
                    page = doc[idx]
                    rect = page.rect
                    scale = min(1.6, 1000.0 / max(1.0, max(rect.width, rect.height)))
                    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
                    content = Image.frombytes('RGB', [pix.width, pix.height], pix.samples)
                    native_office_pdf = True
                    sh_lbl = 'كل الشيتات' if excel_scope == 'all' else (sheet_name or 'Excel')
                    note = f'معاينة Excel ({sh_lbl}) · صفحة {idx + 1} من {total_pages}'
                finally:
                    doc.close()
            else:
                used_sheet, rows = _read_excel_rows(p, sheet_name=sheet_name, max_rows=120, max_cols=12)
                page_px = (1550, 1100) if orientation == 'landscape' else (1100, 1550)
                pages = _render_table_pages(p.name, used_sheet, rows, page_size_px=page_px)
                total_pages = max(1, len(pages))
                idx = max(0, min(int(page_index), total_pages - 1))
                content = pages[idx] if pages else None
                note = f'شيت: {used_sheet} · صفحة {idx + 1} من {total_pages}'
        elif kind == 'Word':
            pdf_path = None
            if use_office_com and _has_fitz():
                pdf_path = export_office_to_pdf_cached(p, cache_dir=cache_dir)
            if pdf_path and pdf_path.is_file() and _has_fitz():
                import fitz
                doc = fitz.open(str(pdf_path))
                try:
                    total_pages = max(1, len(doc))
                    idx = max(0, min(int(page_index), total_pages - 1))
                    page = doc[idx]
                    rect = page.rect
                    scale = min(1.5, 900.0 / max(1.0, max(rect.width, rect.height)))
                    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
                    content = Image.frombytes('RGB', [pix.width, pix.height], pix.samples)
                    native_office_pdf = True
                    note = f'معاينة Word · صفحة {idx + 1} من {total_pages}'
                finally:
                    doc.close()
            elif p.suffix.lower() == '.docx':
                try:
                    pages = _render_docx_pages(p, page_size_px=(1100, 1550))
                    total_pages = max(1, len(pages))
                    idx = max(0, min(int(page_index), total_pages - 1))
                    content = pages[idx] if pages else None
                    note = f'مستند Word · معاينة تقريبية ({idx + 1}/{total_pages})'
                except Exception:
                    note = 'سيُطبع بتنسيق Word الأصلي'
            else:
                note = 'سيُطبع بتنسيق Word الأصلي'
    except Exception as exc:
        note = str(exc)[:80]

    cw, ch = content.size if content is not None else (210, 297)
    # في حالة معاينة Excel/Word المصدّرة فعليًا من Office، الصفحة تحمل أبعاد واتجاه الورقة الحقيقي بالفعل
    if native_office_pdf and content is not None:
        pw, ph = cw, ch
    else:
        pw, ph = _paper_aspect(paper_size, orientation, cw, ch)
    max_w, max_h = max_size
    ratio = min((max_w - 16) / max(1, pw), (max_h - 16) / max(1, ph))
    sheet_w = max(120, int(round(pw * ratio)))
    sheet_h = max(120, int(round(ph * ratio)))

    paper = Image.new('RGB', (sheet_w, sheet_h), (255, 255, 255))
    draw = ImageDraw.Draw(paper)

    if content is not None:
        if color_mode == 'grayscale':
            content = ImageOps.grayscale(content).convert('RGB')
        if native_office_pdf:
            fitted = content.resize((sheet_w, sheet_h), Image.Resampling.BILINEAR)
            paper.paste(fitted, (0, 0))
        else:
            pad = max(8, int(min(sheet_w, sheet_h) * 0.04))
            inner_w = max(20, sheet_w - pad * 2)
            inner_h = max(20, sheet_h - pad * 2)
            if fit_mode == 'fill':
                fitted = ImageOps.fit(content, (inner_w, inner_h), method=Image.Resampling.BILINEAR)
                paper.paste(fitted, (pad, pad))
            elif fit_mode == 'actual':
                scale = min(1.0, inner_w / max(1, content.width), inner_h / max(1, content.height))
                nw = max(10, int(content.width * scale * 0.85))
                nh = max(10, int(content.height * scale * 0.85))
                fitted = content.resize((nw, nh), Image.Resampling.BILINEAR)
                paper.paste(fitted, ((sheet_w - nw) // 2, (sheet_h - nh) // 2))
            else:
                fitted = content.copy()
                fitted.thumbnail((inner_w, inner_h), Image.Resampling.BILINEAR)
                paper.paste(fitted, ((sheet_w - fitted.width) // 2, (sheet_h - fitted.height) // 2))
    else:
        title_font = _load_font(15, bold=True)
        body_font = _load_font(12, bold=False)
        draw.rectangle((14, 14, sheet_w - 14, sheet_h - 14), outline=(203, 213, 225), width=1)
        _draw_aligned_text(draw, 22, sheet_w - 22, sheet_h // 2 - 28, p.name[:34], title_font, fill=(30, 41, 59))
        if note:
            _draw_aligned_text(draw, 22, sheet_w - 22, sheet_h // 2 + 4, note[:48], body_font, fill=(100, 116, 139))

    draw.rectangle((0, 0, sheet_w - 1, sheet_h - 1), outline=(148, 163, 184), width=1)
    return paper, note, total_pages


def render_preview_page(path, page_index=0, sheet_name=None, max_size=(340, 440),
                        fit_mode='fit', orientation='auto', color_mode='color', paper_size='default',
                        excel_scope='active', excel_scale='original', cache_dir=None, use_office_com=False):
    """ينشئ صورة معاينة لشكل الورقة المطبوعة (واجهة متوافقة تعيد (paper, note))."""
    paper, note, _total = render_preview_page_ex(
        path, page_index=page_index, sheet_name=sheet_name, max_size=max_size,
        fit_mode=fit_mode, orientation=orientation, color_mode=color_mode, paper_size=paper_size,
        excel_scope=excel_scope, excel_scale=excel_scale, cache_dir=cache_dir,
        use_office_com=use_office_com,
    )
    return paper, note


# ---------------------------------------------------------------------------
# الطباعة المباشرة عبر Win32 GDI32 (ctypes بدون pywin32)
# ---------------------------------------------------------------------------
class _DOCINFOW(ctypes.Structure):
    _fields_ = [
        ('cbSize', ctypes.c_int),
        ('lpszDocName', wt.LPCWSTR),
        ('lpszOutput', wt.LPCWSTR),
        ('lpszDatatype', wt.LPCWSTR),
        ('fwType', wt.DWORD),
    ]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ('biSize', wt.DWORD),
        ('biWidth', wt.LONG),
        ('biHeight', wt.LONG),
        ('biPlanes', wt.WORD),
        ('biBitCount', wt.WORD),
        ('biCompression', wt.DWORD),
        ('biSizeImage', wt.DWORD),
        ('biXPelsPerMeter', wt.LONG),
        ('biYPelsPerMeter', wt.LONG),
        ('biClrUsed', wt.DWORD),
        ('biClrImportant', wt.DWORD),
    ]


# إزاحات الحقول القياسية في DEVMODEW (ثابتة في Win32/Win64)
_DM_OFF_FIELDS = 72       # DWORD dmFields
_DM_OFF_ORIENTATION = 76  # short dmOrientation
_DM_OFF_PAPERSIZE = 78    # short dmPaperSize
_DM_OFF_COPIES = 86       # short dmCopies
_DM_OFF_COLOR = 92        # short dmColor
_DM_OFF_DUPLEX = 94       # short dmDuplex

_DM_ORIENTATION = 0x00000001
_DM_PAPERSIZE = 0x00000002
_DM_COPIES = 0x00000100
_DM_COLOR = 0x00000800
_DM_DUPLEX = 0x00001000


def _build_devmode(winspool, printer_name, orientation='portrait', paper_size='default',
                   copies=1, color_mode='color', duplex='simplex'):
    """يحصل على DEVMODEW الأصلي للطابعة ويعدّل الاتجاه وحجم الورق واللون والطباعة على الوجهين."""
    hprinter = wt.HANDLE()
    if not winspool.OpenPrinterW(printer_name, ctypes.byref(hprinter), None):
        return None
    try:
        size = winspool.DocumentPropertiesW(None, hprinter, printer_name, None, None, 0)
        if size <= 100:
            return None
        buf = ctypes.create_string_buffer(size)
        if winspool.DocumentPropertiesW(None, hprinter, printer_name, buf, None, 2) < 0:  # DM_OUT_BUFFER
            return None

        dm_fields = ctypes.c_uint32.from_buffer(buf, _DM_OFF_FIELDS)
        dm_orient = ctypes.c_int16.from_buffer(buf, _DM_OFF_ORIENTATION)
        dm_paper = ctypes.c_int16.from_buffer(buf, _DM_OFF_PAPERSIZE)
        dm_copies = ctypes.c_int16.from_buffer(buf, _DM_OFF_COPIES)
        dm_color = ctypes.c_int16.from_buffer(buf, _DM_OFF_COLOR)
        dm_duplex = ctypes.c_int16.from_buffer(buf, _DM_OFF_DUPLEX)

        fields = dm_fields.value
        if orientation in ('portrait', 'landscape'):
            dm_orient.value = 2 if orientation == 'landscape' else 1
            fields |= _DM_ORIENTATION
        paper_code = PAPER_SIZES.get(paper_size or 'default', 0)
        if paper_code:
            dm_paper.value = paper_code
            fields |= _DM_PAPERSIZE
        # نكرر الصفحات برمجيًا لضمان عمل عدد النسخ مع كل الطابعات (بما فيها PDF/XPS)
        dm_copies.value = 1
        fields |= _DM_COPIES
        dm_color.value = 1 if color_mode == 'grayscale' else 2
        fields |= _DM_COLOR
        duplex_code = DUPLEX_MODES.get(duplex or 'simplex', 1)
        dm_duplex.value = duplex_code
        fields |= _DM_DUPLEX
        dm_fields.value = fields

        # DM_IN_BUFFER | DM_OUT_BUFFER (8 | 2 = 10) للتحقق والتوحيد مع تعريف الطابعة
        winspool.DocumentPropertiesW(None, hprinter, printer_name, buf, buf, 10)
        return buf
    finally:
        winspool.ClosePrinter(hprinter)


def _gdi_print_images(images, printer_name, doc_name, orientation='auto', paper_size='default',
                      copies=1, color_mode='color', fit_mode='fit', duplex='simplex',
                      output_path=None, progress_cb=None):
    """يطبع قائمة صور PIL مباشرة إلى طابعة ويندوز المختارة باستخدام GDI32 (مع دعم الوش والضهر)."""
    if os.name != 'nt':
        raise RuntimeError('الطباعة المباشرة مدعومة على نظام Windows فقط.')
    if not images:
        raise ValueError('لا توجد صفحات صالحة للطباعة.')

    winspool = ctypes.WinDLL('winspool.drv', use_last_error=True)
    gdi32 = ctypes.WinDLL('gdi32.dll', use_last_error=True)

    winspool.OpenPrinterW.argtypes = [wt.LPWSTR, ctypes.POINTER(wt.HANDLE), wt.LPVOID]
    winspool.OpenPrinterW.restype = wt.BOOL
    winspool.ClosePrinter.argtypes = [wt.HANDLE]
    winspool.ClosePrinter.restype = wt.BOOL
    winspool.DocumentPropertiesW.argtypes = [wt.HWND, wt.HANDLE, wt.LPWSTR, wt.LPVOID, wt.LPVOID, wt.DWORD]
    winspool.DocumentPropertiesW.restype = wt.LONG

    gdi32.CreateDCW.argtypes = [wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, wt.LPVOID]
    gdi32.CreateDCW.restype = wt.HDC
    gdi32.DeleteDC.argtypes = [wt.HDC]
    gdi32.DeleteDC.restype = wt.BOOL
    gdi32.GetDeviceCaps.argtypes = [wt.HDC, ctypes.c_int]
    gdi32.GetDeviceCaps.restype = ctypes.c_int
    gdi32.StartDocW.argtypes = [wt.HDC, ctypes.POINTER(_DOCINFOW)]
    gdi32.StartDocW.restype = ctypes.c_int
    gdi32.EndDoc.argtypes = [wt.HDC]
    gdi32.EndDoc.restype = ctypes.c_int
    gdi32.StartPage.argtypes = [wt.HDC]
    gdi32.StartPage.restype = ctypes.c_int
    gdi32.EndPage.argtypes = [wt.HDC]
    gdi32.EndPage.restype = ctypes.c_int
    gdi32.SetStretchBltMode.argtypes = [wt.HDC, ctypes.c_int]
    gdi32.SetStretchBltMode.restype = ctypes.c_int
    gdi32.StretchDIBits.argtypes = [
        wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wt.LPVOID, ctypes.POINTER(_BITMAPINFOHEADER), wt.UINT, wt.DWORD,
    ]
    gdi32.StretchDIBits.restype = ctypes.c_int
    gdi32.ResetDCW.argtypes = [wt.HDC, wt.LPVOID]
    gdi32.ResetDCW.restype = wt.HDC

    first_w, first_h = images[0].size
    first_orient = orientation if orientation in ('portrait', 'landscape') else ('landscape' if first_w > first_h * 1.05 else 'portrait')
    devmode = _build_devmode(winspool, printer_name, first_orient, paper_size, copies=1, color_mode=color_mode, duplex=duplex)

    hdc = gdi32.CreateDCW('WINSPOOL', str(printer_name), None, devmode)
    if not hdc:
        hdc = gdi32.CreateDCW('WINSPOOL', str(printer_name), None, None)
    if not hdc:
        raise RuntimeError(f'تعذر الاتصال بالطابعة «{printer_name}».')

    copies = max(1, min(99, int(copies or 1)))
    total_steps = len(images) * copies
    step = 0
    # عند الطباعة وش وضهر لعدد صفحات فردي مع أكثر من نسخة، نضيف صفحة فارغة بين النسخ
    # حتى تبدأ كل نسخة جديدة على وجه ورقة جديدة ولا تُطبع على ظهر النسخة السابقة.
    pad_between_copies = (duplex in ('long_edge', 'short_edge') and copies > 1 and (len(images) % 2 == 1))

    try:
        di = _DOCINFOW()
        di.cbSize = ctypes.sizeof(_DOCINFOW)
        di.lpszDocName = str(doc_name or 'Rasd Print')[:120]
        di.lpszOutput = str(output_path) if output_path else None
        di.lpszDatatype = None
        di.fwType = 0

        if gdi32.StartDocW(hdc, ctypes.byref(di)) <= 0:
            raise RuntimeError(f'تعذر بدء مهمة الطباعة على الطابعة «{printer_name}».')

        try:
            current_orient = first_orient
            for copy_idx in range(copies):
                for img in images:
                    step += 1
                    if progress_cb:
                        progress_cb(step, total_steps)

                    page_img = img.convert('RGB')
                    if color_mode == 'grayscale':
                        page_img = ImageOps.grayscale(page_img).convert('RGB')

                    iw, ih = page_img.size
                    desired_orient = orientation if orientation in ('portrait', 'landscape') else ('landscape' if iw > ih * 1.05 else 'portrait')
                    if desired_orient != current_orient:
                        dm = _build_devmode(winspool, printer_name, desired_orient, paper_size, copies=1, color_mode=color_mode, duplex=duplex)
                        if dm is not None:
                            gdi32.ResetDCW(hdc, dm)
                            current_orient = desired_orient

                    horz_res = max(1, gdi32.GetDeviceCaps(hdc, 8))   # HORZRES
                    vert_res = max(1, gdi32.GetDeviceCaps(hdc, 10))  # VERTRES
                    dpi_x = max(72, gdi32.GetDeviceCaps(hdc, 88))    # LOGPIXELSX
                    dpi_y = max(72, gdi32.GetDeviceCaps(hdc, 90))    # LOGPIXELSY

                    if gdi32.StartPage(hdc) <= 0:
                        raise RuntimeError('فشل بدء الصفحة أثناء الطباعة.')

                    try:
                        # حساب الأبعاد على الصفحة حسب وضع الملاءمة
                        if fit_mode == 'fill':
                            scale = max(horz_res / max(1, iw), vert_res / max(1, ih))
                            dest_w = int(round(iw * scale))
                            dest_h = int(round(ih * scale))
                            dest_x = (horz_res - dest_w) // 2
                            dest_y = (vert_res - dest_h) // 2
                        elif fit_mode == 'actual':
                            img_dpi = page_img.info.get('dpi', (96, 96))
                            src_dx = max(72, float(img_dpi[0] or 96))
                            src_dy = max(72, float(img_dpi[1] or 96))
                            dest_w = int(round(iw * dpi_x / src_dx))
                            dest_h = int(round(ih * dpi_y / src_dy))
                            if dest_w > horz_res or dest_h > vert_res:
                                scale = min(horz_res / max(1, dest_w), vert_res / max(1, dest_h))
                                dest_w = int(round(dest_w * scale))
                                dest_h = int(round(dest_h * scale))
                            dest_x = (horz_res - dest_w) // 2
                            dest_y = (vert_res - dest_h) // 2
                        else:
                            # fit: ملاءمة كاملة مع الحفاظ على النسبة
                            scale = min(horz_res / max(1, iw), vert_res / max(1, ih))
                            dest_w = int(round(iw * scale))
                            dest_h = int(round(ih * scale))
                            dest_x = (horz_res - dest_w) // 2
                            dest_y = (vert_res - dest_h) // 2

                        # تحويل إلى 32-bit BGRA (top-down باستخدام biHeight سالب)
                        bgra = page_img.convert('RGBA').tobytes('raw', 'BGRA')
                        bmi = _BITMAPINFOHEADER()
                        bmi.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
                        bmi.biWidth = iw
                        bmi.biHeight = -ih  # top-down DIB
                        bmi.biPlanes = 1
                        bmi.biBitCount = 32
                        bmi.biCompression = 0  # BI_RGB
                        bmi.biSizeImage = len(bgra)

                        gdi32.SetStretchBltMode(hdc, 4)  # HALFTONE
                        gdi32.StretchDIBits(
                            hdc, dest_x, dest_y, dest_w, dest_h,
                            0, 0, iw, ih,
                            bgra, ctypes.byref(bmi), 0, 0x00CC0020,  # DIB_RGB_COLORS, SRCCOPY
                        )
                    finally:
                        gdi32.EndPage(hdc)
                if pad_between_copies and copy_idx < copies - 1:
                    if gdi32.StartPage(hdc) > 0:
                        gdi32.EndPage(hdc)
        finally:
            gdi32.EndDoc(hdc)
    finally:
        gdi32.DeleteDC(hdc)
    return True


# ---------------------------------------------------------------------------
# مساعدات Office COM / LibreOffice / Shell للـ Word و Excel
# ---------------------------------------------------------------------------
def _powershell_exe():
    for candidate in (
        Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32' / 'WindowsPowerShell' / 'v1.0' / 'powershell.exe',
        Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'Sysnative' / 'WindowsPowerShell' / 'v1.0' / 'powershell.exe',
    ):
        if candidate.is_file():
            return str(candidate)
    return 'powershell.exe'


def _run_powershell_json(script_body, payload, timeout=180):
    """يشغّل سكربت PowerShell مخفي مع تمرير البيانات عبر UTF-8 JSON لتفادي مشاكل الترميز."""
    with tempfile.TemporaryDirectory(prefix='rasd_print_') as tmp:
        tmp_dir = Path(tmp)
        job_file = tmp_dir / 'job.json'
        ps_file = tmp_dir / 'run.ps1'
        job_file.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
        ps_file.write_text(script_body, encoding='ascii')
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000)
        proc = subprocess.run(
            [_powershell_exe(), '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
             '-WindowStyle', 'Hidden', '-File', str(ps_file), '-JobPath', str(job_file)],
            capture_output=True, text=True, encoding='utf-8', errors='replace',
            timeout=timeout, creationflags=flags
        )
        return proc.returncode, (proc.stdout or '').strip(), (proc.stderr or '').strip()


_WORD_COM_SCRIPT = r'''param([string]$JobPath)
$ErrorActionPreference = 'Stop'
$utf8 = New-Object System.Text.UTF8Encoding($false)
$job = [System.IO.File]::ReadAllText($JobPath, $utf8) | ConvertFrom-Json
$word = $null
$doc = $null
try {
    $word = New-Object -ComObject Word.Application
    $word.Visible = $false
    $word.DisplayAlerts = 0
    $doc = $word.Documents.Open([string]$job.source, $false, $true)
    if ($job.export_pdf) {
        $doc.ExportAsFixedFormat([string]$job.export_pdf, 17)
    } else {
        if ($job.printer) {
            try { $word.ActivePrinter = [string]$job.printer } catch { }
        }
        $copies = [int]$job.copies
        if ($copies -lt 1) { $copies = 1 }
        if ($job.pages) {
            # wdPrintRangeOfPages = 4
            $doc.PrintOut($false, $false, 4, '', '', '', 0, $copies, [string]$job.pages)
        } else {
            $doc.PrintOut($false, $false, 0, '', '', '', 0, $copies)
        }
    }
    Write-Output 'OK'
} finally {
    if ($doc -ne $null) { try { $doc.Close($false) } catch { }; try { [System.Runtime.InteropServices.Marshal]::ReleaseComObject($doc) | Out-Null } catch { } }
    if ($word -ne $null) { try { $word.Quit($false) } catch { }; try { [System.Runtime.InteropServices.Marshal]::ReleaseComObject($word) | Out-Null } catch { } }
}
'''

_EXCEL_COM_SCRIPT = r'''param([string]$JobPath)
$ErrorActionPreference = 'Stop'
$utf8 = New-Object System.Text.UTF8Encoding($false)
$job = [System.IO.File]::ReadAllText($JobPath, $utf8) | ConvertFrom-Json
$excel = $null
$wb = $null
try {
    $excel = New-Object -ComObject Excel.Application
    $excel.Visible = $false
    $excel.DisplayAlerts = $false
    try { $excel.AskToUpdateLinks = $false } catch { }
    try { $excel.EnableEvents = $false } catch { }
    try { $excel.ScreenUpdating = $false } catch { }
    $wb = $excel.Workbooks.Open([string]$job.source, 0, $true)

    $targets = @()
    if ($job.excel_scope -eq 'all') {
        foreach ($ws in $wb.Worksheets) {
            if ($ws.Visible -eq -1) { $targets += $ws }
        }
        if ($targets.Count -eq 0) {
            foreach ($ws in $wb.Worksheets) { $targets += $ws }
        }
    } elseif ($job.excel_sheet) {
        $found = $null
        try { $found = $wb.Sheets.Item([string]$job.excel_sheet) } catch { }
        if ($found -ne $null) { $targets += $found } else { $targets += $wb.ActiveSheet }
    } else {
        $targets += $wb.ActiveSheet
    }

    $scaleMode = [string]$job.excel_scale
    if (-not $scaleMode) { $scaleMode = 'original' }
    $needsSetup = ($job.orientation -eq 'landscape' -or $job.orientation -eq 'portrait' -or $job.paper_code -gt 0 -or $job.color_mode -eq 'grayscale' -or $scaleMode -ne 'original')

    if ($needsSetup) {
        try { $excel.PrintCommunication = $false } catch { }
        foreach ($ws in $targets) {
            try {
                $ps = $ws.PageSetup
                if ($job.orientation -eq 'landscape') { $ps.Orientation = 2 }
                elseif ($job.orientation -eq 'portrait') { $ps.Orientation = 1 }
                if ($job.paper_code -gt 0) { $ps.PaperSize = [int]$job.paper_code }
                if ($job.color_mode -eq 'grayscale') { $ps.BlackAndWhite = $true }
                if ($scaleMode -eq 'fit_cols') {
                    $ps.Zoom = $false
                    $ps.FitToPagesWide = 1
                    $ps.FitToPagesTall = $false
                } elseif ($scaleMode -eq 'fit_rows') {
                    $ps.Zoom = $false
                    $ps.FitToPagesWide = $false
                    $ps.FitToPagesTall = 1
                } elseif ($scaleMode -eq 'fit_page') {
                    $ps.Zoom = $false
                    $ps.FitToPagesWide = 1
                    $ps.FitToPagesTall = 1
                }
            } catch { }
        }
        try { $excel.PrintCommunication = $true } catch { }
    }

    if ($job.export_pdf) {
        # xlTypePDF=0, Quality=xlQualityStandard(0), IncludeDocProperties=$true, IgnorePrintAreas=$false
        if ($job.excel_scope -eq 'all') {
            $wb.ExportAsFixedFormat(0, [string]$job.export_pdf, 0, $true, $false)
        } else {
            $targets[0].ExportAsFixedFormat(0, [string]$job.export_pdf, 0, $true, $false)
        }
    } else {
        $copies = [int]$job.copies
        if ($copies -lt 1) { $copies = 1 }
        $printerArg = [System.Type]::Missing
        if ($job.printer) { $printerArg = [string]$job.printer }
        $fromArg = [System.Type]::Missing
        $toArg = [System.Type]::Missing
        if ($job.from_page -gt 0) { $fromArg = [int]$job.from_page }
        if ($job.to_page -gt 0) { $toArg = [int]$job.to_page }
        if ($job.excel_scope -eq 'all') {
            $wb.PrintOut($fromArg, $toArg, $copies, $false, $printerArg)
        } else {
            $targets[0].PrintOut($fromArg, $toArg, $copies, $false, $printerArg)
        }
    }
    Write-Output 'OK'
} finally {
    if ($wb -ne $null) { try { $wb.Close($false) } catch { }; try { [System.Runtime.InteropServices.Marshal]::ReleaseComObject($wb) | Out-Null } catch { } }
    if ($excel -ne $null) { try { $excel.Quit() } catch { }; try { [System.Runtime.InteropServices.Marshal]::ReleaseComObject($excel) | Out-Null } catch { } }
    [System.GC]::Collect()
    [System.GC]::WaitForPendingFinalizers()
}
'''


def _default_office_cache_dir():
    base = Path(os.environ.get('LOCALAPPDATA', tempfile.gettempdir())) / 'Rasd' / 'office_preview_cache'
    base.mkdir(parents=True, exist_ok=True)
    return base


def _prune_office_cache(cache_dir, max_files=60):
    try:
        pdfs = sorted(Path(cache_dir).glob('*.pdf'), key=lambda item: item.stat().st_mtime, reverse=True)
        for old in pdfs[max_files:]:
            try:
                old.unlink(missing_ok=True)
            except OSError:
                pass
    except OSError:
        pass


def export_office_to_pdf_cached(path, cache_dir=None, excel_scope='active', excel_sheet='',
                                excel_scale='original', orientation='auto', paper_size='default',
                                color_mode='color'):
    """يصدّر ملف Excel أو Word إلى PDF عبر Office COM (أو LibreOffice) مع كاش على القرص.

    يحافظ على إعدادات الطباعة الأصلية في Excel بالكامل عند اختيار excel_scale='original'،
    مما يطابق المعاينة والطباعة من داخل Microsoft Excel نفسه.
    """
    p = Path(path).resolve()
    if not p.is_file():
        return None
    kind = printable_kind(p)
    if kind not in ('Excel', 'Word'):
        return None
    try:
        st = p.stat()
    except OSError:
        return None

    target_dir = Path(cache_dir) if cache_dir else _default_office_cache_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    key_raw = f'v2|{p}|{st.st_mtime_ns}|{st.st_size}|{kind}|{excel_scope}|{excel_sheet}|{excel_scale}|{orientation}|{paper_size}|{color_mode}'
    cache_key = hashlib.sha1(key_raw.encode('utf-8')).hexdigest()
    cached_pdf = target_dir / f'{cache_key}.pdf'
    if cached_pdf.is_file() and cached_pdf.stat().st_size > 100:
        return cached_pdf

    with _OFFICE_EXPORT_LOCK:
        if cached_pdf.is_file() and cached_pdf.stat().st_size > 100:
            return cached_pdf
        tmp_pdf = target_dir / f'{cache_key}.tmp.pdf'
        try:
            tmp_pdf.unlink(missing_ok=True)
        except OSError:
            pass

        if kind == 'Excel':
            payload = {
                'source': str(p),
                'printer': '',
                'copies': 1,
                'orientation': orientation,
                'paper_code': PAPER_SIZES.get(paper_size or 'default', 0),
                'color_mode': color_mode,
                'excel_scope': excel_scope or 'active',
                'excel_sheet': excel_sheet or '',
                'excel_scale': excel_scale or 'original',
                'from_page': 0,
                'to_page': 0,
                'export_pdf': str(tmp_pdf),
            }
            try:
                code, out, _err = _run_powershell_json(_EXCEL_COM_SCRIPT, payload)
                if code == 0 and 'OK' in out and tmp_pdf.is_file() and tmp_pdf.stat().st_size > 100:
                    tmp_pdf.replace(cached_pdf)
                    _prune_office_cache(target_dir)
                    return cached_pdf
            except Exception:
                pass
        elif kind == 'Word':
            payload = {
                'source': str(p),
                'printer': '',
                'copies': 1,
                'pages': '',
                'export_pdf': str(tmp_pdf),
            }
            try:
                code, out, _err = _run_powershell_json(_WORD_COM_SCRIPT, payload)
                if code == 0 and 'OK' in out and tmp_pdf.is_file() and tmp_pdf.stat().st_size > 100:
                    tmp_pdf.replace(cached_pdf)
                    _prune_office_cache(target_dir)
                    return cached_pdf
            except Exception:
                pass

        try:
            tmp_pdf.unlink(missing_ok=True)
        except OSError:
            pass

        # بديل LibreOffice إن لم يكن Microsoft Office متوفرًا
        with tempfile.TemporaryDirectory(prefix='rasd_lo_') as lo_tmp:
            converted = _convert_with_libreoffice(p, lo_tmp)
            if converted and converted.is_file() and converted.stat().st_size > 100:
                shutil.copy2(str(converted), str(cached_pdf))
                _prune_office_cache(target_dir)
                return cached_pdf
    return None


def _find_soffice():
    for candidate in (
        shutil.which('soffice'),
        shutil.which('soffice.exe'),
        r'C:\Program Files\LibreOffice\program\soffice.exe',
        r'C:\Program Files (x86)\LibreOffice\program\soffice.exe',
    ):
        if candidate and Path(candidate).is_file():
            return str(candidate)
    return None


def _convert_with_libreoffice(source_path, out_dir):
    soffice = _find_soffice()
    if not soffice:
        return None
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000)
    try:
        proc = subprocess.run(
            [soffice, '--headless', '--convert-to', 'pdf', '--outdir', str(out_dir), str(source_path)],
            capture_output=True, timeout=120, creationflags=flags
        )
        if proc.returncode == 0:
            pdf = Path(out_dir) / (Path(source_path).stem + '.pdf')
            if pdf.is_file():
                return pdf
    except Exception:
        pass
    return None


def _shell_print_fallback(path, printer_name):
    """بديل أخير عبر ShellExecuteW ('printto' أو 'print')."""
    if os.name != 'nt':
        raise RuntimeError('الطباعة عبر النظام غير متاحة على هذا النظام.')
    shell32 = ctypes.windll.shell32
    shell32.ShellExecuteW.argtypes = [wt.HWND, wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, ctypes.c_int]
    shell32.ShellExecuteW.restype = wt.HINSTANCE
    if printer_name:
        res = shell32.ShellExecuteW(None, 'printto', str(path), f'"{printer_name}"', None, 0)
        if res and res > 32:
            return True
    res = shell32.ShellExecuteW(None, 'print', str(path), None, None, 0)
    if res and res > 32:
        return True
    raise RuntimeError(f'تعذرت طباعة الملف «{Path(path).name}» عبر التطبيق الافتراضي في ويندوز.')


def _has_fitz():
    try:
        import fitz  # noqa: F401
        return True
    except ImportError:
        return False


def _render_pdf_pages_for_print(pdf_path, page_range_text='', target_dpi=240):
    import fitz
    doc = fitz.open(str(pdf_path))
    images = []
    try:
        total = len(doc)
        if total <= 0:
            raise ValueError('ملف PDF لا يحتوي على صفحات للطباعة.')
        selected = parse_page_range(page_range_text, total_pages=total)
        page_numbers = selected if selected is not None else list(range(1, total + 1))
        for page_num in page_numbers:
            page = doc[page_num - 1]
            rect = page.rect
            w = max(1.0, float(rect.width or 1.0))
            h = max(1.0, float(rect.height or 1.0))
            scale = target_dpi / 72.0
            scale = min(scale, MAX_PRINT_PAGE_SIDE / w, MAX_PRINT_PAGE_SIDE / h)
            est = (w * scale) * (h * scale)
            if est > MAX_PRINT_PAGE_PIXELS:
                scale *= math.sqrt(MAX_PRINT_PAGE_PIXELS / est)
            scale = max(scale, 0.05)
            pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
            images.append(Image.frombytes('RGB', [pix.width, pix.height], pix.samples))
            del pix
    finally:
        doc.close()
    return images


def _load_image_pages_for_print(image_path, page_range_text=''):
    images = []
    with Image.open(image_path) as im:
        total = max(1, int(getattr(im, 'n_frames', 1) or 1))
        selected = parse_page_range(page_range_text, total_pages=total)
        indices = selected if selected is not None else list(range(1, total + 1))
        for idx in indices:
            try:
                im.seek(idx - 1)
            except EOFError:
                continue
            frame = ImageOps.exif_transpose(im).convert('RGB')
            if frame.width > MAX_PRINT_PAGE_SIDE or frame.height > MAX_PRINT_PAGE_SIDE:
                frame.thumbnail((MAX_PRINT_PAGE_SIDE, MAX_PRINT_PAGE_SIDE), Image.Resampling.LANCZOS)
            images.append(frame)
    return images


# ---------------------------------------------------------------------------
# الواجهة الرئيسية للطباعة
# ---------------------------------------------------------------------------
def print_file(path, options=None, progress_cb=None):
    """يطبع ملفًا واحدًا (PDF / Excel / Word / صورة) حسب الإعدادات المختارة."""
    opts = dict(options or {})
    p = Path(path).resolve()
    if not p.is_file():
        raise FileNotFoundError(f'الملف غير موجود: {p.name}')

    kind = printable_kind(p)
    if not kind:
        raise ValueError(f'نوع الملف «{p.suffix}» غير مدعوم في الطباعة السريعة.')

    printers, default_printer = list_printers()
    printer = str(opts.get('printer') or default_printer or (printers[0] if printers else '')).strip()
    if not printer:
        raise RuntimeError('لا توجد طابعة متاحة على هذا الجهاز.')

    copies = max(1, min(99, int(opts.get('copies') or 1)))
    page_range = str(opts.get('page_range') or '').strip()
    orientation = str(opts.get('orientation') or 'auto')
    paper_size = str(opts.get('paper_size') or 'default')
    color_mode = str(opts.get('color_mode') or 'color')
    fit_mode = str(opts.get('fit_mode') or 'fit')
    duplex = str(opts.get('duplex') or 'simplex')
    cache_dir = opts.get('cache_dir')
    output_path = opts.get('output_path')

    # التحقق من صحة نطاق الصفحات مبكرًا
    parse_page_range(page_range)

    if kind == 'الصور':
        pages = _load_image_pages_for_print(p, page_range)
        return _gdi_print_images(
            pages, printer, p.name, orientation=orientation, paper_size=paper_size,
            copies=copies, color_mode=color_mode, fit_mode=fit_mode, duplex=duplex,
            output_path=output_path, progress_cb=progress_cb
        )

    if kind == 'PDF':
        if _has_fitz():
            pages = _render_pdf_pages_for_print(p, page_range)
            return _gdi_print_images(
                pages, printer, p.name, orientation=orientation, paper_size=paper_size,
                copies=copies, color_mode=color_mode, fit_mode=fit_mode, duplex=duplex,
                output_path=output_path, progress_cb=progress_cb
            )
        return _shell_print_fallback(p, printer)

    if kind == 'Word':
        if _has_fitz():
            cached_pdf = export_office_to_pdf_cached(p, cache_dir=cache_dir)
            if cached_pdf and cached_pdf.is_file():
                pages = _render_pdf_pages_for_print(cached_pdf, page_range)
                return _gdi_print_images(
                    pages, printer, p.name, orientation=orientation, paper_size=paper_size,
                    copies=copies, color_mode=color_mode, fit_mode=fit_mode, duplex=duplex,
                    output_path=output_path, progress_cb=progress_cb
                )
        else:
            payload = {
                'source': str(p),
                'printer': printer,
                'copies': copies,
                'pages': page_range.translate(_ARABIC_DIGITS).replace('،', ','),
                'export_pdf': '',
            }
            try:
                code, out, _err = _run_powershell_json(_WORD_COM_SCRIPT, payload)
                if code == 0 and 'OK' in out:
                    return True
            except Exception:
                pass

        # بديل python-docx + GDI (لا يحتاج Word أو LibreOffice)
        if p.suffix.lower() == '.docx':
            try:
                pages = _render_docx_pages(p)
                selected = parse_page_range(page_range, total_pages=len(pages))
                if selected is not None:
                    pages = [pages[i - 1] for i in selected]
                return _gdi_print_images(
                    pages, printer, p.name, orientation=orientation, paper_size=paper_size,
                    copies=copies, color_mode=color_mode, fit_mode=fit_mode, duplex=duplex,
                    output_path=output_path, progress_cb=progress_cb
                )
            except Exception:
                pass
        return _shell_print_fallback(p, printer)

    if kind == 'Excel':
        excel_scope = str(opts.get('excel_scope') or 'active')
        excel_sheet = str(opts.get('excel_sheet') or '')
        excel_scale = str(opts.get('excel_scale') or '').strip()
        if not excel_scale:
            excel_scale = 'fit_cols' if opts.get('excel_fit_cols') is True else 'original'
        parsed_pages = parse_page_range(page_range)
        from_page = min(parsed_pages) if parsed_pages else 0
        to_page = max(parsed_pages) if parsed_pages else 0

        if _has_fitz():
            cached_pdf = export_office_to_pdf_cached(
                p, cache_dir=cache_dir, excel_scope=excel_scope, excel_sheet=excel_sheet,
                excel_scale=excel_scale, orientation=orientation, paper_size=paper_size,
                color_mode=color_mode,
            )
            if cached_pdf and cached_pdf.is_file():
                pages = _render_pdf_pages_for_print(cached_pdf, page_range)
                # صفحات Excel المصدَّرة من Office تحمل اتجاه كل ورقة فعليًا (عمودي/أفقي)
                return _gdi_print_images(
                    pages, printer, p.name, orientation='auto', paper_size=paper_size,
                    copies=copies, color_mode=color_mode, fit_mode='fit', duplex=duplex,
                    output_path=output_path, progress_cb=progress_cb
                )
        else:
            payload = {
                'source': str(p),
                'printer': printer,
                'copies': copies,
                'orientation': orientation,
                'paper_code': PAPER_SIZES.get(paper_size or 'default', 0),
                'color_mode': color_mode,
                'excel_scope': excel_scope,
                'excel_sheet': excel_sheet,
                'excel_scale': excel_scale,
                'from_page': from_page,
                'to_page': to_page,
                'export_pdf': '',
            }
            try:
                code, out, _err = _run_powershell_json(_EXCEL_COM_SCRIPT, payload)
                if code == 0 and 'OK' in out:
                    return True
            except Exception:
                pass

        # بديل الرسم الجدولي المدمج (لا يحتاج Excel أو LibreOffice)
        try:
            used_sheet, rows = _read_excel_rows(p, sheet_name=excel_sheet or None)
            page_px = (2339, 1654) if orientation == 'landscape' else (1654, 2339)
            pages = _render_table_pages(p.name, used_sheet, rows, page_size_px=page_px)
            selected = parse_page_range(page_range, total_pages=len(pages))
            if selected is not None:
                pages = [pages[i - 1] for i in selected]
            return _gdi_print_images(
                pages, printer, p.name, orientation=orientation, paper_size=paper_size,
                copies=copies, color_mode=color_mode, fit_mode=fit_mode, duplex=duplex,
                output_path=output_path, progress_cb=progress_cb
            )
        except Exception:
            pass
        return _shell_print_fallback(p, printer)

    raise ValueError(f'نوع غير مدعوم للطباعة: {kind}')
