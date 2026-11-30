# Rasd - محرك الطباعة المتكامل (PDF / Excel / Word / PowerPoint / الصور / النصوص)
# مستقل عن Tk لسهولة الاختبار، ويعتمد على Win32 GDI32 وOffice COM وPIL وPyMuPDF.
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
WORD_EXTS = frozenset({'.docx', '.doc', '.rtf'})
PPT_EXTS = frozenset({'.pptx', '.ppt'})
IMAGE_EXTS = frozenset({'.png', '.jpg', '.jpeg', '.bmp', '.gif', '.tif', '.tiff', '.webp'})
TEXT_EXTS = frozenset({'.txt', '.md', '.log'})
PRINTABLE_EXTS = PDF_EXTS | EXCEL_EXTS | WORD_EXTS | PPT_EXTS | IMAGE_EXTS | TEXT_EXTS

PAPER_SIZES = {
    'default': 0,
    'A4': 9,       # DMPAPER_A4
    'A3': 8,       # DMPAPER_A3
    'A5': 11,      # DMPAPER_A5
    'Letter': 1,   # DMPAPER_LETTER
    'Legal': 5,    # DMPAPER_LEGAL
}

PAPER_MM = {
    'default': (210, 297),
    'A4': (210, 297),
    'A3': (297, 420),
    'A5': (148, 210),
    'Letter': (216, 279),
    'Legal': (216, 356),
}

DUPLEX_MODES = {
    'simplex': 1,     # DMDUP_SIMPLEX (وجه واحد)
    'long_edge': 2,   # DMDUP_VERTICAL (وش وضهر - قلب طويل)
    'short_edge': 3,  # DMDUP_HORIZONTAL (وش وضهر - قلب قصير)
}

EXCEL_SCALE_MODES = ('original', 'no_scaling', 'fit_page', 'fit_cols', 'fit_rows', 'custom_percent')

# هوامش قياسية بالبوصة (مطابقة لقائمة هوامش Microsoft Excel / Word)
MARGIN_PRESETS = {
    'normal': {'top': 0.75, 'bottom': 0.75, 'left': 0.7, 'right': 0.7, 'header': 0.3, 'footer': 0.3},
    'wide': {'top': 1.0, 'bottom': 1.0, 'left': 1.0, 'right': 1.0, 'header': 0.5, 'footer': 0.5},
    'narrow': {'top': 0.75, 'bottom': 0.75, 'left': 0.25, 'right': 0.25, 'header': 0.3, 'footer': 0.3},
    'none': {'top': 0.0, 'bottom': 0.0, 'left': 0.0, 'right': 0.0, 'header': 0.0, 'footer': 0.0},
}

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
    """يعيد تصنيف الملف القابل للطباعة: PDF / Excel / Word / PowerPoint / الصور / نصوص / None."""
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
    if ext in PPT_EXTS:
        return 'PowerPoint'
    if ext in IMAGE_EXTS:
        return 'الصور'
    if ext in TEXT_EXTS:
        return 'نصوص'
    return None


def resolve_margins(preset='default', custom_margins=None):
    """يعيد قاموس الهوامش بالبوصة أو None عند اختيار 'default' (إعدادات الملف الأصلية)."""
    key = str(preset or 'default').strip().lower()
    if key == 'default':
        return None
    if key in MARGIN_PRESETS:
        return dict(MARGIN_PRESETS[key])
    if key == 'custom' and isinstance(custom_margins, dict):
        out = {}
        defaults = MARGIN_PRESETS['normal']
        for side in ('top', 'bottom', 'left', 'right', 'header', 'footer'):
            try:
                raw = str(custom_margins.get(side, defaults[side])).strip().translate(_ARABIC_DIGITS).replace(',', '.')
                val = float(raw) if raw != '' else defaults[side]
            except (TypeError, ValueError):
                val = defaults[side]
            out[side] = max(0.0, min(4.0, round(val, 3)))
        return out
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


def select_page_indices(total_pages, page_range='', page_subset='all', reverse_order=False):
    """يحسب قائمة أرقام الصفحات (1-based) بعد تطبيق النطاق + الفردية/الزوجية + الترتيب العكسي."""
    total_pages = max(0, int(total_pages or 0))
    if total_pages <= 0:
        return []
    parsed = parse_page_range(page_range, total_pages=total_pages)
    pages = parsed if parsed is not None else list(range(1, total_pages + 1))
    subset = str(page_subset or 'all').strip().lower()
    if subset == 'odd':
        pages = [n for n in pages if n % 2 == 1]
    elif subset == 'even':
        pages = [n for n in pages if n % 2 == 0]
    if reverse_order:
        pages = list(reversed(pages))
    return pages


def compose_nup_pages(images, pages_per_sheet=1, orientation='auto', paper_size='default'):
    """يدمج كل 2 أو 4 أو 6 صفحات في ورقة واحدة مرتّبة (N-up) مع إطار خفيف بين الصفحات."""
    try:
        nup = int(pages_per_sheet or 1)
    except (TypeError, ValueError):
        nup = 1
    if nup not in (2, 4, 6) or not images:
        return list(images)

    pw, ph = PAPER_MM.get(paper_size or 'default', (210, 297))
    # 2 و 6 صفحات في الورقة تناسب الوضع الأفقي تلقائيًا، و 4 صفحات تناسب العمودي
    if orientation == 'landscape' or (orientation == 'auto' and nup in (2, 6)):
        sw, sh = ph, pw
    else:
        sw, sh = pw, ph

    # دقة ورقة عالية كافية للطباعة الواضحة
    long_px = 2400
    scale = long_px / max(sw, sh)
    sheet_w = max(800, int(round(sw * scale)))
    sheet_h = max(800, int(round(sh * scale)))

    if nup == 2:
        cols, rows = (2, 1) if sheet_w >= sheet_h else (1, 2)
    elif nup == 4:
        cols, rows = 2, 2
    else:
        cols, rows = (3, 2) if sheet_w >= sheet_h else (2, 3)

    outer_pad = max(24, int(min(sheet_w, sheet_h) * 0.025))
    gap = max(18, int(min(sheet_w, sheet_h) * 0.018))
    cell_w = max(60, (sheet_w - outer_pad * 2 - gap * (cols - 1)) // cols)
    cell_h = max(60, (sheet_h - outer_pad * 2 - gap * (rows - 1)) // rows)

    composed = []
    for start in range(0, len(images), nup):
        batch = images[start:start + nup]
        sheet = Image.new('RGB', (sheet_w, sheet_h), (255, 255, 255))
        draw = ImageDraw.Draw(sheet)
        for idx, page in enumerate(batch):
            r, c = divmod(idx, cols)
            x0 = outer_pad + c * (cell_w + gap)
            y0 = outer_pad + r * (cell_h + gap)
            fitted = page.convert('RGB')
            fitted.thumbnail((cell_w - 4, cell_h - 4), Image.Resampling.LANCZOS)
            px = x0 + (cell_w - fitted.width) // 2
            py = y0 + (cell_h - fitted.height) // 2
            sheet.paste(fitted, (px, py))
            draw.rectangle((px - 1, py - 1, px + fitted.width, py + fitted.height), outline=(203, 213, 225), width=1)
        composed.append(sheet)
    return composed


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

    if kind == 'نصوص':
        try:
            pages = _render_text_pages(p)
            info['page_count'] = max(1, len(pages))
        except Exception:
            info['page_count'] = 1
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


def _render_lines_pages(lines, title='', page_size_px=(1654, 2339)):
    """يرسم سطور نصية على صفحات بيضاء نظيفة مع دعم العربية والتقسيم التلقائي."""
    w, h = page_size_px
    margin = max(72, int(w * 0.06))
    font = _load_font(24, bold=False)
    sub_font = _load_font(18, bold=False)
    line_h = 36
    wrap_chars = max(40, (w - margin * 2) // 13)

    wrapped = []
    for line in (lines or [title or '']):
        if not line:
            wrapped.append('')
        else:
            wrapped.extend(textwrap.wrap(str(line), width=wrap_chars) or [''])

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
    return _render_lines_pages(lines or [Path(path).name], title=Path(path).name, page_size_px=page_size_px)


def _render_text_pages(path, page_size_px=(1654, 2339)):
    """يقرأ ملف نصي (.txt/.md/.log) ويرسمه كصفحات بيضاء نظيفة."""
    p = Path(path)
    raw = ''
    for enc in ('utf-8-sig', 'utf-8', 'cp1256', 'latin-1'):
        try:
            raw = p.read_text(encoding=enc)
            break
        except Exception:
            continue
    lines = raw.splitlines()[:2500] or [p.name]
    return _render_lines_pages(lines, title=p.name, page_size_px=page_size_px)


# ---------------------------------------------------------------------------
# معاينة صفحة الورقة داخل نافذة الطباعة السريعة
# ---------------------------------------------------------------------------
def _paper_aspect(paper_size, orientation, content_w, content_h):
    pw, ph = PAPER_MM.get(paper_size or 'default', (210, 297))
    if orientation == 'landscape':
        return ph, pw
    if orientation == 'portrait':
        return pw, ph
    if content_w and content_h and content_w > content_h * 1.05:
        return ph, pw
    return pw, ph


def render_preview_page_ex(path, page_index=0, sheet_name=None, max_size=(340, 440),
                           fit_mode='fit', orientation='auto', color_mode='color', paper_size='default',
                           excel_scope='active', excel_scale='original', excel_zoom_pct=100,
                           excel_gridlines=None, excel_ignore_print_area=False,
                           margins='default', custom_margins=None, center_h=True, center_v=True,
                           scale_percent=100, pages_per_sheet=1, page_subset='all', reverse_order=False,
                           cache_dir=None, use_office_com=True):
    """ينشئ صورة معاينة لشكل الورقة المطبوعة ويعيد (paper_image, note, total_pages)."""
    p = Path(path)
    kind = printable_kind(p)
    content = None
    note = ''
    total_pages = 1
    native_office_pdf = False
    resolved_margins = resolve_margins(margins, custom_margins)
    try:
        nup = int(pages_per_sheet or 1)
    except (TypeError, ValueError):
        nup = 1

    def _preview_from_pdf(pdf_file, label_prefix):
        nonlocal content, note, total_pages, native_office_pdf
        import fitz
        doc = fitz.open(str(pdf_file))
        try:
            raw_total = max(1, len(doc))
            selected = select_page_indices(raw_total, '', page_subset=page_subset, reverse_order=reverse_order)
            if not selected:
                selected = [1]
            if nup in (2, 4, 6):
                total_pages = max(1, math.ceil(len(selected) / nup))
                sheet_idx = max(0, min(int(page_index), total_pages - 1))
                batch_nums = selected[sheet_idx * nup:(sheet_idx + 1) * nup]
                batch_imgs = []
                for pnum in batch_nums:
                    pg = doc[pnum - 1]
                    rect = pg.rect
                    sc = min(1.3, 720.0 / max(1.0, max(rect.width, rect.height)))
                    pix = pg.get_pixmap(matrix=fitz.Matrix(sc, sc), alpha=False)
                    batch_imgs.append(Image.frombytes('RGB', [pix.width, pix.height], pix.samples))
                composed = compose_nup_pages(batch_imgs, pages_per_sheet=nup, orientation=orientation, paper_size=paper_size)
                content = composed[0] if composed else None
                native_office_pdf = True
                note = f'{label_prefix} · ورقة {sheet_idx + 1} من {total_pages} ({nup}×)'
            else:
                total_pages = len(selected)
                idx = max(0, min(int(page_index), total_pages - 1))
                pg = doc[selected[idx] - 1]
                rect = pg.rect
                sc = min(1.5, 960.0 / max(1.0, max(rect.width, rect.height)))
                pix = pg.get_pixmap(matrix=fitz.Matrix(sc, sc), alpha=False)
                content = Image.frombytes('RGB', [pix.width, pix.height], pix.samples)
                note = f'{label_prefix} · صفحة {idx + 1} من {total_pages}'
        finally:
            doc.close()

    try:
        if kind == 'PDF':
            if _has_fitz():
                _preview_from_pdf(p, 'PDF')
            else:
                note = 'معاينة PDF المباشرة غير متاحة'
        elif kind == 'الصور':
            with Image.open(p) as im:
                raw_total = max(1, int(getattr(im, 'n_frames', 1) or 1))
                selected = select_page_indices(raw_total, '', page_subset=page_subset, reverse_order=reverse_order) or [1]
                total_pages = len(selected)
                idx = max(0, min(int(page_index), total_pages - 1))
                try:
                    im.seek(selected[idx] - 1)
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
                    excel_scale=excel_scale, excel_zoom_pct=excel_zoom_pct,
                    excel_gridlines=excel_gridlines, excel_ignore_print_area=excel_ignore_print_area,
                    orientation=orientation, paper_size=paper_size, color_mode=color_mode,
                    margins=resolved_margins, center_h=center_h, center_v=center_v,
                )
            if pdf_path and pdf_path.is_file() and _has_fitz():
                sh_lbl = 'كل الشيتات' if excel_scope == 'all' else (sheet_name or 'Excel')
                native_office_pdf = True
                _preview_from_pdf(pdf_path, f'معاينة Excel ({sh_lbl})')
            else:
                used_sheet, rows = _read_excel_rows(p, sheet_name=sheet_name, max_rows=120, max_cols=12)
                page_px = (1550, 1100) if orientation == 'landscape' else (1100, 1550)
                pages = _render_table_pages(p.name, used_sheet, rows, page_size_px=page_px)
                if nup in (2, 4, 6):
                    pages = compose_nup_pages(pages, pages_per_sheet=nup, orientation=orientation, paper_size=paper_size)
                total_pages = max(1, len(pages))
                idx = max(0, min(int(page_index), total_pages - 1))
                content = pages[idx] if pages else None
                note = f'شيت: {used_sheet} · صفحة {idx + 1} من {total_pages}'
        elif kind == 'Word':
            pdf_path = None
            if use_office_com and _has_fitz():
                pdf_path = export_office_to_pdf_cached(
                    p, cache_dir=cache_dir, orientation=orientation, paper_size=paper_size,
                    margins=resolved_margins,
                )
            if pdf_path and pdf_path.is_file() and _has_fitz():
                native_office_pdf = True
                _preview_from_pdf(pdf_path, 'معاينة Word')
            elif p.suffix.lower() == '.docx':
                try:
                    pages = _render_docx_pages(p, page_size_px=(1100, 1550))
                    if nup in (2, 4, 6):
                        pages = compose_nup_pages(pages, pages_per_sheet=nup, orientation=orientation, paper_size=paper_size)
                    total_pages = max(1, len(pages))
                    idx = max(0, min(int(page_index), total_pages - 1))
                    content = pages[idx] if pages else None
                    note = f'مستند Word · معاينة تقريبية ({idx + 1}/{total_pages})'
                except Exception:
                    note = 'سيُطبع بتنسيق Word الأصلي'
            else:
                note = 'سيُطبع بتنسيق Word الأصلي'
        elif kind == 'PowerPoint':
            pdf_path = None
            if use_office_com and _has_fitz():
                pdf_path = export_office_to_pdf_cached(p, cache_dir=cache_dir)
            if pdf_path and pdf_path.is_file() and _has_fitz():
                native_office_pdf = True
                _preview_from_pdf(pdf_path, 'PowerPoint')
            else:
                note = 'سيُطبع بتنسيق PowerPoint الأصلي'
        elif kind == 'نصوص':
            page_px = (1550, 1100) if orientation == 'landscape' else (1100, 1550)
            pages = _render_text_pages(p, page_size_px=page_px)
            if nup in (2, 4, 6):
                pages = compose_nup_pages(pages, pages_per_sheet=nup, orientation=orientation, paper_size=paper_size)
            total_pages = max(1, len(pages))
            idx = max(0, min(int(page_index), total_pages - 1))
            content = pages[idx] if pages else None
            note = f'ملف نصي · صفحة {idx + 1} من {total_pages}'
    except Exception as exc:
        note = str(exc)[:80]

    cw, ch = content.size if content is not None else (210, 297)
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
            # تطبيق الهوامش المرئية على ورقة المعاينة
            mm_w, mm_h = _paper_aspect(paper_size, orientation, cw, ch)
            if resolved_margins is not None:
                m_left = int(round((resolved_margins['left'] * 25.4 / max(1, mm_w)) * sheet_w))
                m_right = int(round((resolved_margins['right'] * 25.4 / max(1, mm_w)) * sheet_w))
                m_top = int(round((resolved_margins['top'] * 25.4 / max(1, mm_h)) * sheet_h))
                m_bottom = int(round((resolved_margins['bottom'] * 25.4 / max(1, mm_h)) * sheet_h))
            else:
                pad = max(6, int(min(sheet_w, sheet_h) * 0.03))
                m_left = m_right = m_top = m_bottom = pad
            m_left = max(0, min(sheet_w // 3, m_left))
            m_right = max(0, min(sheet_w // 3, m_right))
            m_top = max(0, min(sheet_h // 3, m_top))
            m_bottom = max(0, min(sheet_h // 3, m_bottom))
            inner_w = max(20, sheet_w - m_left - m_right)
            inner_h = max(20, sheet_h - m_top - m_bottom)

            if fit_mode == 'fill':
                fitted = ImageOps.fit(content, (inner_w, inner_h), method=Image.Resampling.BILINEAR)
            elif fit_mode == 'custom_scale':
                pct = max(10, min(400, int(scale_percent or 100))) / 100.0
                base_scale = min(inner_w / max(1, content.width), inner_h / max(1, content.height))
                nw = max(10, min(inner_w, int(round(content.width * base_scale * pct))))
                nh = max(10, min(inner_h, int(round(content.height * base_scale * pct))))
                fitted = content.resize((nw, nh), Image.Resampling.BILINEAR)
            elif fit_mode == 'actual':
                scale = min(1.0, inner_w / max(1, content.width), inner_h / max(1, content.height))
                nw = max(10, int(content.width * scale * 0.85))
                nh = max(10, int(content.height * scale * 0.85))
                fitted = content.resize((nw, nh), Image.Resampling.BILINEAR)
            else:
                fitted = content.copy()
                fitted.thumbnail((inner_w, inner_h), Image.Resampling.BILINEAR)

            px = m_left + ((inner_w - fitted.width) // 2 if center_h else 0)
            py = m_top + ((inner_h - fitted.height) // 2 if center_v else 0)
            paper.paste(fitted, (px, py))

            # خطوط إرشادية خفيفة للهوامش عند اختيار هوامش مخصصة
            if resolved_margins is not None and (m_left or m_right or m_top or m_bottom):
                draw.rectangle((m_left, m_top, sheet_w - m_right - 1, sheet_h - m_bottom - 1),
                               outline=(147, 197, 253), width=1)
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
                        excel_scope='active', excel_scale='original', cache_dir=None, use_office_com=False,
                        **extra):
    """ينشئ صورة معاينة لشكل الورقة المطبوعة (واجهة متوافقة تعيد (paper, note))."""
    paper, note, _total = render_preview_page_ex(
        path, page_index=page_index, sheet_name=sheet_name, max_size=max_size,
        fit_mode=fit_mode, orientation=orientation, color_mode=color_mode, paper_size=paper_size,
        excel_scope=excel_scope, excel_scale=excel_scale, cache_dir=cache_dir,
        use_office_com=use_office_com, **extra,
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
        dm_copies.value = 1
        fields |= _DM_COPIES
        dm_color.value = 1 if color_mode == 'grayscale' else 2
        fields |= _DM_COLOR
        duplex_code = DUPLEX_MODES.get(duplex or 'simplex', 1)
        dm_duplex.value = duplex_code
        fields |= _DM_DUPLEX
        dm_fields.value = fields

        winspool.DocumentPropertiesW(None, hprinter, printer_name, buf, buf, 10)
        return buf
    finally:
        winspool.ClosePrinter(hprinter)


def _gdi_print_images(images, printer_name, doc_name, orientation='auto', paper_size='default',
                      copies=1, color_mode='color', fit_mode='fit', scale_percent=100,
                      duplex='simplex', collated=True, margins=None, center_h=True, center_v=True,
                      output_path=None, progress_cb=None):
    """يطبع قائمة صور PIL مباشرة إلى طابعة ويندوز المختارة عبر GDI32 (دعم كامل للوجهين والهوامش والترتيب)."""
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
    is_duplex = duplex in ('long_edge', 'short_edge')

    # بناء تسلسل الطباعة حسب الترتيب (Collated 1,2,3 - 1,2,3 أو Uncollated 1,1 - 2,2)
    sequence = []
    if collated or copies == 1:
        pad_between = is_duplex and copies > 1 and (len(images) % 2 == 1)
        for copy_idx in range(copies):
            for img in images:
                sequence.append(img)
            if pad_between and copy_idx < copies - 1:
                sequence.append(None)  # صفحة فاصلة فارغة لتبدأ النسخة الجديدة على وجه ورقة
    else:
        for img in images:
            for _ in range(copies):
                sequence.append(img)
            if is_duplex and (copies % 2 == 1) and len(images) > 1:
                sequence.append(None)

    total_steps = max(1, len(sequence))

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
            for step, img in enumerate(sequence, start=1):
                if progress_cb:
                    progress_cb(step, total_steps)
                if img is None:
                    if gdi32.StartPage(hdc) > 0:
                        gdi32.EndPage(hdc)
                    continue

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

                # حساب المساحة القابلة للرسم مع احترام الهوامش المطلوبة
                if isinstance(margins, dict):
                    ml = max(0, min(horz_res // 3, int(round(margins.get('left', 0.0) * dpi_x))))
                    mr = max(0, min(horz_res // 3, int(round(margins.get('right', 0.0) * dpi_x))))
                    mt = max(0, min(vert_res // 3, int(round(margins.get('top', 0.0) * dpi_y))))
                    mb = max(0, min(vert_res // 3, int(round(margins.get('bottom', 0.0) * dpi_y))))
                else:
                    ml = mr = mt = mb = 0
                area_w = max(1, horz_res - ml - mr)
                area_h = max(1, vert_res - mt - mb)

                if gdi32.StartPage(hdc) <= 0:
                    raise RuntimeError('فشل بدء الصفحة أثناء الطباعة.')

                try:
                    if fit_mode == 'fill':
                        scale = max(area_w / max(1, iw), area_h / max(1, ih))
                        dest_w = int(round(iw * scale))
                        dest_h = int(round(ih * scale))
                    elif fit_mode == 'custom_scale':
                        pct = max(10, min(400, int(scale_percent or 100))) / 100.0
                        base_scale = min(area_w / max(1, iw), area_h / max(1, ih))
                        dest_w = max(1, int(round(iw * base_scale * pct)))
                        dest_h = max(1, int(round(ih * base_scale * pct)))
                    elif fit_mode == 'actual':
                        img_dpi = page_img.info.get('dpi', (96, 96))
                        src_dx = max(72, float(img_dpi[0] or 96))
                        src_dy = max(72, float(img_dpi[1] or 96))
                        dest_w = int(round(iw * dpi_x / src_dx))
                        dest_h = int(round(ih * dpi_y / src_dy))
                        if dest_w > area_w or dest_h > area_h:
                            scale = min(area_w / max(1, dest_w), area_h / max(1, dest_h))
                            dest_w = int(round(dest_w * scale))
                            dest_h = int(round(dest_h * scale))
                    else:
                        scale = min(area_w / max(1, iw), area_h / max(1, ih))
                        dest_w = int(round(iw * scale))
                        dest_h = int(round(ih * scale))

                    dest_x = ml + ((area_w - dest_w) // 2 if center_h else 0)
                    dest_y = mt + ((area_h - dest_h) // 2 if center_v else 0)

                    bgra = page_img.convert('RGBA').tobytes('raw', 'BGRA')
                    bmi = _BITMAPINFOHEADER()
                    bmi.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
                    bmi.biWidth = iw
                    bmi.biHeight = -ih
                    bmi.biPlanes = 1
                    bmi.biBitCount = 32
                    bmi.biCompression = 0
                    bmi.biSizeImage = len(bgra)

                    gdi32.SetStretchBltMode(hdc, 4)  # HALFTONE
                    gdi32.StretchDIBits(
                        hdc, dest_x, dest_y, dest_w, dest_h,
                        0, 0, iw, ih,
                        bgra, ctypes.byref(bmi), 0, 0x00CC0020,
                    )
                finally:
                    gdi32.EndPage(hdc)
        finally:
            gdi32.EndDoc(hdc)
    finally:
        gdi32.DeleteDC(hdc)
    return True


# ---------------------------------------------------------------------------
# مساعدات Office COM / LibreOffice / Shell للـ Word و Excel و PowerPoint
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
    # FileName, ConfirmConversions=$false, ReadOnly=$true, AddToRecentFiles=$false
    $doc = $word.Documents.Open([string]$job.source, $false, $true, $false)

    try {
        $ps = $doc.PageSetup
        if ($job.orientation -eq 'landscape') { $ps.Orientation = 1 } # wdOrientLandscape
        elseif ($job.orientation -eq 'portrait') { $ps.Orientation = 0 } # wdOrientPortrait
        if ($job.paper_size -eq 'A4') { $ps.PaperSize = 7 }
        elseif ($job.paper_size -eq 'A3') { $ps.PaperSize = 6 }
        elseif ($job.paper_size -eq 'A5') { $ps.PaperSize = 8 }
        elseif ($job.paper_size -eq 'Letter') { $ps.PaperSize = 2 }
        elseif ($job.paper_size -eq 'Legal') { $ps.PaperSize = 4 }
        if ($job.margins -ne $null) {
            $ps.TopMargin = [double]$job.margins.top * 72.0
            $ps.BottomMargin = [double]$job.margins.bottom * 72.0
            $ps.LeftMargin = [double]$job.margins.left * 72.0
            $ps.RightMargin = [double]$job.margins.right * 72.0
            if ($job.margins.header -ne $null) { $ps.HeaderDistance = [double]$job.margins.header * 72.0 }
            if ($job.margins.footer -ne $null) { $ps.FooterDistance = [double]$job.margins.footer * 72.0 }
        }
    } catch { }

    if ($job.export_pdf) {
        $doc.ExportAsFixedFormat([string]$job.export_pdf, 17)
    } else {
        if ($job.printer) {
            try { $word.ActivePrinter = [string]$job.printer } catch { }
        }
        $copies = [int]$job.copies
        if ($copies -lt 1) { $copies = 1 }
        if ($job.pages) {
            $doc.PrintOut($false, $false, 4, '', '', '', 0, $copies, [string]$job.pages)
        } else {
            $doc.PrintOut($false, $false, 0, '', '', '', 0, $copies)
        }
    }
    Write-Output 'OK'
} finally {
    if ($doc -ne $null) { try { $doc.Close($false) } catch { }; try { [System.Runtime.InteropServices.Marshal]::ReleaseComObject($doc) | Out-Null } catch { } }
    if ($word -ne $null) { try { $word.Quit($false) } catch { }; try { [System.Runtime.InteropServices.Marshal]::ReleaseComObject($word) | Out-Null } catch { } }
    [System.GC]::Collect()
    [System.GC]::WaitForPendingFinalizers()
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
    $missing = [System.Type]::Missing
    # FileName, UpdateLinks=0, ReadOnly=$true, Format, Password, WriteResPassword, IgnoreReadOnlyRecommended=$true
    $wb = $excel.Workbooks.Open([string]$job.source, 0, $true, $missing, $missing, $missing, $true)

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
    $hasMargins = ($job.margins -ne $null)
    $hasGrid = ($job.excel_gridlines -ne $null)
    $needsSetup = ($job.orientation -eq 'landscape' -or $job.orientation -eq 'portrait' -or $job.paper_code -gt 0 -or $job.color_mode -eq 'grayscale' -or $scaleMode -ne 'original' -or $hasMargins -or $job.center_h -eq $true -or $job.center_v -eq $true -or $hasGrid)

    if ($needsSetup) {
        try { $excel.PrintCommunication = $false } catch { }
        foreach ($ws in $targets) {
            try {
                $ps = $ws.PageSetup
                if ($job.orientation -eq 'landscape') { $ps.Orientation = 2 }
                elseif ($job.orientation -eq 'portrait') { $ps.Orientation = 1 }
                if ($job.paper_code -gt 0) { $ps.PaperSize = [int]$job.paper_code }
                if ($job.color_mode -eq 'grayscale') { $ps.BlackAndWhite = $true }
                if ($hasMargins) {
                    $ps.TopMargin = [double]$job.margins.top * 72.0
                    $ps.BottomMargin = [double]$job.margins.bottom * 72.0
                    $ps.LeftMargin = [double]$job.margins.left * 72.0
                    $ps.RightMargin = [double]$job.margins.right * 72.0
                    if ($job.margins.header -ne $null) { $ps.HeaderMargin = [double]$job.margins.header * 72.0 }
                    if ($job.margins.footer -ne $null) { $ps.FooterMargin = [double]$job.margins.footer * 72.0 }
                }
                if ($job.center_h -eq $true) { $ps.CenterHorizontally = $true }
                elseif ($job.center_h -eq $false) { $ps.CenterHorizontally = $false }
                if ($job.center_v -eq $true) { $ps.CenterVertically = $true }
                elseif ($job.center_v -eq $false) { $ps.CenterVertically = $false }
                if ($hasGrid) { $ps.PrintGridlines = [bool]$job.excel_gridlines }

                if ($scaleMode -eq 'no_scaling') {
                    $ps.Zoom = 100
                } elseif ($scaleMode -eq 'custom_percent') {
                    $pct = [int]$job.excel_zoom_pct
                    if ($pct -lt 10) { $pct = 10 }
                    if ($pct -gt 400) { $pct = 400 }
                    $ps.Zoom = $pct
                } elseif ($scaleMode -eq 'fit_cols') {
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

    $ignorePA = [bool]$job.excel_ignore_print_area
    if ($job.export_pdf) {
        if ($job.excel_scope -eq 'all') {
            $wb.ExportAsFixedFormat(0, [string]$job.export_pdf, 0, $true, $ignorePA)
        } else {
            $targets[0].ExportAsFixedFormat(0, [string]$job.export_pdf, 0, $true, $ignorePA)
        }
    } else {
        $copies = [int]$job.copies
        if ($copies -lt 1) { $copies = 1 }
        $printerArg = $missing
        if ($job.printer) { $printerArg = [string]$job.printer }
        $fromArg = $missing
        $toArg = $missing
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

_PPT_COM_SCRIPT = r'''param([string]$JobPath)
$ErrorActionPreference = 'Stop'
$utf8 = New-Object System.Text.UTF8Encoding($false)
$job = [System.IO.File]::ReadAllText($JobPath, $utf8) | ConvertFrom-Json
$ppt = $null
$pres = $null
try {
    $ppt = New-Object -ComObject PowerPoint.Application
    # ReadOnly=-1 (msoTrue), Untitled=0, WithWindow=0 (msoFalse)
    $pres = $ppt.Presentations.Open([string]$job.source, -1, 0, 0)
    # ppSaveAsPDF = 32
    $pres.SaveAs([string]$job.export_pdf, 32)
    Write-Output 'OK'
} finally {
    if ($pres -ne $null) { try { $pres.Close() } catch { }; try { [System.Runtime.InteropServices.Marshal]::ReleaseComObject($pres) | Out-Null } catch { } }
    if ($ppt -ne $null) { try { $ppt.Quit() } catch { }; try { [System.Runtime.InteropServices.Marshal]::ReleaseComObject($ppt) | Out-Null } catch { } }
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
                                excel_scale='original', excel_zoom_pct=100,
                                excel_gridlines=None, excel_ignore_print_area=False,
                                orientation='auto', paper_size='default', color_mode='color',
                                margins=None, center_h=None, center_v=None):
    """يصدّر ملف Excel / Word / PowerPoint إلى PDF عبر Office COM (أو LibreOffice) مع كاش على القرص."""
    p = Path(path).resolve()
    if not p.is_file():
        return None
    kind = printable_kind(p)
    if kind not in ('Excel', 'Word', 'PowerPoint'):
        return None
    try:
        st = p.stat()
    except OSError:
        return None

    target_dir = Path(cache_dir) if cache_dir else _default_office_cache_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    m_key = json.dumps(margins, sort_keys=True) if isinstance(margins, dict) else ''
    key_raw = (f'v3|{p}|{st.st_mtime_ns}|{st.st_size}|{kind}|{excel_scope}|{excel_sheet}|'
               f'{excel_scale}|{excel_zoom_pct}|{excel_gridlines}|{int(bool(excel_ignore_print_area))}|'
               f'{orientation}|{paper_size}|{color_mode}|{m_key}|{center_h}|{center_v}')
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
                'excel_zoom_pct': int(excel_zoom_pct or 100),
                'excel_gridlines': excel_gridlines,
                'excel_ignore_print_area': bool(excel_ignore_print_area),
                'margins': margins if isinstance(margins, dict) else None,
                'center_h': center_h,
                'center_v': center_v,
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
                'orientation': orientation,
                'paper_size': paper_size,
                'margins': margins if isinstance(margins, dict) else None,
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
        elif kind == 'PowerPoint':
            payload = {'source': str(p), 'export_pdf': str(tmp_pdf)}
            try:
                code, out, _err = _run_powershell_json(_PPT_COM_SCRIPT, payload)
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


def _render_pdf_pages_for_print(pdf_path, page_range_text='', page_subset='all',
                                reverse_order=False, target_dpi=240):
    import fitz
    doc = fitz.open(str(pdf_path))
    images = []
    try:
        total = len(doc)
        if total <= 0:
            raise ValueError('ملف PDF لا يحتوي على صفحات للطباعة.')
        page_numbers = select_page_indices(total, page_range_text, page_subset=page_subset, reverse_order=reverse_order)
        if not page_numbers:
            raise ValueError('لا توجد صفحات مطابقة لنطاق الصفحات المختار (فردية/زوجية).')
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


def _load_image_pages_for_print(image_path, page_range_text='', page_subset='all', reverse_order=False):
    images = []
    with Image.open(image_path) as im:
        total = max(1, int(getattr(im, 'n_frames', 1) or 1))
        indices = select_page_indices(total, page_range_text, page_subset=page_subset, reverse_order=reverse_order)
        if not indices:
            raise ValueError('لا توجد صفحات مطابقة لنطاق الصفحات المختار.')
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
    """يطبع ملفًا واحدًا (PDF / Excel / Word / PowerPoint / صورة / نص) حسب الإعدادات المختارة."""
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
    page_subset = str(opts.get('page_subset') or 'all')
    reverse_order = bool(opts.get('reverse_order', False))
    orientation = str(opts.get('orientation') or 'auto')
    paper_size = str(opts.get('paper_size') or 'default')
    color_mode = str(opts.get('color_mode') or 'color')
    fit_mode = str(opts.get('fit_mode') or 'fit')
    scale_percent = max(10, min(400, int(opts.get('scale_percent') or 100)))
    duplex = str(opts.get('duplex') or 'simplex')
    collated = bool(opts.get('collated', True))
    pages_per_sheet = int(opts.get('pages_per_sheet') or 1)
    margins_dict = resolve_margins(opts.get('margins', 'default'), opts.get('custom_margins'))
    center_h = bool(opts.get('center_h', True))
    center_v = bool(opts.get('center_v', True))
    cache_dir = opts.get('cache_dir')
    output_path = opts.get('output_path')

    # التحقق من صحة نطاق الصفحات مبكرًا
    parse_page_range(page_range)

    def _finish_gdi(pages_list, office_handled_layout=False):
        if pages_per_sheet in (2, 4, 6):
            pages_list = compose_nup_pages(
                pages_list, pages_per_sheet=pages_per_sheet,
                orientation=orientation, paper_size=paper_size,
            )
            eff_orient = 'auto'
            eff_margins = None
            eff_fit = 'fit'
        elif office_handled_layout:
            eff_orient = 'auto'
            eff_margins = None
            eff_fit = 'fit'
        else:
            eff_orient = orientation
            eff_margins = margins_dict
            eff_fit = fit_mode

        return _gdi_print_images(
            pages_list, printer, p.name, orientation=eff_orient, paper_size=paper_size,
            copies=copies, color_mode=color_mode, fit_mode=eff_fit, scale_percent=scale_percent,
            duplex=duplex, collated=collated, margins=eff_margins,
            center_h=center_h, center_v=center_v,
            output_path=output_path, progress_cb=progress_cb,
        )

    if kind == 'الصور':
        pages = _load_image_pages_for_print(p, page_range, page_subset=page_subset, reverse_order=reverse_order)
        return _finish_gdi(pages, office_handled_layout=False)

    if kind == 'PDF':
        if _has_fitz():
            pages = _render_pdf_pages_for_print(p, page_range, page_subset=page_subset, reverse_order=reverse_order)
            return _finish_gdi(pages, office_handled_layout=False)
        return _shell_print_fallback(p, printer)

    if kind == 'نصوص':
        page_px = (2339, 1654) if orientation == 'landscape' else (1654, 2339)
        pages = _render_text_pages(p, page_size_px=page_px)
        indices = select_page_indices(len(pages), page_range, page_subset=page_subset, reverse_order=reverse_order)
        if not indices:
            raise ValueError('لا توجد صفحات مطابقة لنطاق الصفحات المختار.')
        return _finish_gdi([pages[i - 1] for i in indices], office_handled_layout=False)

    if kind == 'PowerPoint':
        if _has_fitz():
            cached_pdf = export_office_to_pdf_cached(p, cache_dir=cache_dir)
            if cached_pdf and cached_pdf.is_file():
                pages = _render_pdf_pages_for_print(cached_pdf, page_range, page_subset=page_subset, reverse_order=reverse_order)
                return _finish_gdi(pages, office_handled_layout=True)
        return _shell_print_fallback(p, printer)

    if kind == 'Word':
        if _has_fitz():
            cached_pdf = export_office_to_pdf_cached(
                p, cache_dir=cache_dir, orientation=orientation, paper_size=paper_size,
                margins=margins_dict,
            )
            if cached_pdf and cached_pdf.is_file():
                pages = _render_pdf_pages_for_print(cached_pdf, page_range, page_subset=page_subset, reverse_order=reverse_order)
                return _finish_gdi(pages, office_handled_layout=True)
        else:
            payload = {
                'source': str(p),
                'printer': printer,
                'copies': copies,
                'pages': page_range.translate(_ARABIC_DIGITS).replace('،', ','),
                'orientation': orientation,
                'paper_size': paper_size,
                'margins': margins_dict,
                'export_pdf': '',
            }
            try:
                code, out, _err = _run_powershell_json(_WORD_COM_SCRIPT, payload)
                if code == 0 and 'OK' in out:
                    return True
            except Exception:
                pass

        if p.suffix.lower() == '.docx':
            try:
                pages = _render_docx_pages(p)
                indices = select_page_indices(len(pages), page_range, page_subset=page_subset, reverse_order=reverse_order)
                if not indices:
                    raise ValueError('لا توجد صفحات مطابقة لنطاق الصفحات المختار.')
                return _finish_gdi([pages[i - 1] for i in indices], office_handled_layout=False)
            except Exception:
                pass
        return _shell_print_fallback(p, printer)

    if kind == 'Excel':
        excel_scope = str(opts.get('excel_scope') or 'active')
        excel_sheet = str(opts.get('excel_sheet') or '')
        excel_scale = str(opts.get('excel_scale') or '').strip()
        if not excel_scale:
            excel_scale = 'fit_cols' if opts.get('excel_fit_cols') is True else 'original'
        excel_zoom_pct = max(10, min(400, int(opts.get('excel_zoom_pct') or 100)))
        excel_gridlines = opts.get('excel_gridlines')
        excel_ignore_print_area = bool(opts.get('excel_ignore_print_area', False))
        # في Excel، نرسل center_h / center_v فقط لو اختارهم المستخدم صراحة
        ex_ch = opts.get('excel_center_h')
        ex_cv = opts.get('excel_center_v')

        parsed_pages = parse_page_range(page_range)
        from_page = min(parsed_pages) if parsed_pages else 0
        to_page = max(parsed_pages) if parsed_pages else 0

        if _has_fitz():
            cached_pdf = export_office_to_pdf_cached(
                p, cache_dir=cache_dir, excel_scope=excel_scope, excel_sheet=excel_sheet,
                excel_scale=excel_scale, excel_zoom_pct=excel_zoom_pct,
                excel_gridlines=excel_gridlines, excel_ignore_print_area=excel_ignore_print_area,
                orientation=orientation, paper_size=paper_size, color_mode=color_mode,
                margins=margins_dict, center_h=ex_ch, center_v=ex_cv,
            )
            if cached_pdf and cached_pdf.is_file():
                pages = _render_pdf_pages_for_print(cached_pdf, page_range, page_subset=page_subset, reverse_order=reverse_order)
                return _finish_gdi(pages, office_handled_layout=True)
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
                'excel_zoom_pct': excel_zoom_pct,
                'excel_gridlines': excel_gridlines,
                'excel_ignore_print_area': excel_ignore_print_area,
                'margins': margins_dict,
                'center_h': ex_ch,
                'center_v': ex_cv,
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

        try:
            used_sheet, rows = _read_excel_rows(p, sheet_name=excel_sheet or None)
            page_px = (2339, 1654) if orientation == 'landscape' else (1654, 2339)
            pages = _render_table_pages(p.name, used_sheet, rows, page_size_px=page_px)
            indices = select_page_indices(len(pages), page_range, page_subset=page_subset, reverse_order=reverse_order)
            if not indices:
                raise ValueError('لا توجد صفحات مطابقة لنطاق الصفحات المختار.')
            return _finish_gdi([pages[i - 1] for i in indices], office_handled_layout=False)
        except Exception:
            pass
        return _shell_print_fallback(p, printer)

    raise ValueError(f'نوع غير مدعوم للطباعة: {kind}')
