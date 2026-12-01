# Rasd - محرك قراءة وتحويل ورسم لوحات AutoCAD (DXF / DWG) مستقل عن واجهة Tk
import hashlib
import math
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from config import BASE
from storage import LOG, get_app_setting, set_app_setting

try:
    import arabic_reshaper as _arabic_reshaper
    from bidi.algorithm import get_display as _bidi_get_display
except Exception:
    _arabic_reshaper = None
    _bidi_get_display = None

APP_SETTING_CAD_CONVERTER = 'cad_converter_path'
MAX_DXF_PRIMITIVES = 250_000
MAX_INSERT_DEPTH = 6
_ARABIC_RE = re.compile(r'[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff\ufb50-\ufdff\ufe70-\ufeff]')

# ألوان الخلفية القياسية
BG_MODES = {
    'dark': (11, 15, 20),
    'light': (255, 255, 255),
    'blueprint': (11, 25, 44),
}


@dataclass
class CadLayoutData:
    name: str
    layers: dict = field(default_factory=dict)       # layer_name -> {'name', 'color', 'on', 'count'}
    primitives: list = field(default_factory=list)   # [(layer_name, rgb_tuple, points_tuple, bbox_4tuple)]
    texts: list = field(default_factory=list)        # [(x, y, height, text, layer_name, rgb_tuple)]
    extents: tuple = (-100.0, -100.0, 100.0, 100.0)


@dataclass
class CadDocument:
    path: str
    source_kind: str  # 'dxf' | 'dwg_dxf'
    converter_kind: str = ''
    layouts: dict = field(default_factory=dict)      # layout_name -> CadLayoutData
    layout_order: list = field(default_factory=list)
    layers: dict = field(default_factory=dict)       # union of layers


# ---------------------------------------------------------------------------
# اكتشاف محوّل DWG وتحويل DWG -> DXF مع الكاش
# ---------------------------------------------------------------------------
def _classify_converter(exe_path):
    name = Path(exe_path).name.casefold()
    if 'odafileconverter' in name:
        return 'oda'
    if 'accoreconsole' in name:
        return 'autocad'
    if 'dwg2dxf' in name:
        return 'libredwg'
    return 'autocad'


def _registry_autocad_consoles():
    found = []
    if os.name != 'nt':
        return found
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Autodesk\AutoCAD') as root:
            i = 0
            while True:
                try:
                    ver_name = winreg.EnumKey(root, i)
                    i += 1
                except OSError:
                    break
                try:
                    with winreg.OpenKey(root, ver_name) as ver_key:
                        j = 0
                        while True:
                            try:
                                prod_name = winreg.EnumKey(ver_key, j)
                                j += 1
                            except OSError:
                                break
                            try:
                                with winreg.OpenKey(ver_key, prod_name) as pk:
                                    loc, _ = winreg.QueryValueEx(pk, 'AcadLocation')
                                    if loc:
                                        cand = Path(str(loc)) / 'accoreconsole.exe'
                                        if cand.is_file():
                                            found.append(cand)
                            except OSError:
                                continue
                except OSError:
                    continue
    except OSError:
        pass
    return found


def find_dwg_converter():
    """يبحث عن أداة تحويل DWG->DXF بالترتيب: إعداد المستخدم، ODA، AutoCAD Console، LibreDWG."""
    try:
        custom = (get_app_setting(APP_SETTING_CAD_CONVERTER, '') or '').strip()
    except Exception:
        custom = ''
    if custom:
        cp = Path(custom)
        if cp.is_file():
            return _classify_converter(cp), cp

    tools_dir = Path(BASE) / 'Tools'

    # 1) ODA File Converter
    oda_which = shutil.which('ODAFileConverter.exe') or shutil.which('ODAFileConverter')
    if oda_which and Path(oda_which).is_file():
        return 'oda', Path(oda_which)
    oda_roots = [
        Path(os.environ.get('ProgramFiles', 'C:/Program Files')) / 'ODA',
        Path(os.environ.get('ProgramFiles(x86)', 'C:/Program Files (x86)')) / 'ODA',
        Path('D:/ODA'),
        tools_dir,
    ]
    oda_found = []
    for root in oda_roots:
        if root.is_dir():
            try:
                oda_found.extend(root.glob('**/ODAFileConverter.exe'))
            except OSError:
                pass
    if oda_found:
        oda_found.sort(key=lambda x: str(x), reverse=True)
        return 'oda', oda_found[0]

    # 2) AutoCAD Core Console
    acad_which = shutil.which('accoreconsole.exe')
    if acad_which and Path(acad_which).is_file():
        return 'autocad', Path(acad_which)
    acad_roots = [
        Path(os.environ.get('ProgramFiles', 'C:/Program Files')) / 'Autodesk',
        Path(os.environ.get('ProgramFiles(x86)', 'C:/Program Files (x86)')) / 'Autodesk',
        Path('D:/Autodesk'),
        Path('E:/Autodesk'),
    ]
    acad_found = list(_registry_autocad_consoles())
    for root in acad_roots:
        if root.is_dir():
            try:
                acad_found.extend(root.glob('AutoCAD */accoreconsole.exe'))
            except OSError:
                pass
    if acad_found:
        acad_found.sort(key=lambda x: str(x), reverse=True)
        return 'autocad', acad_found[0]

    # 3) LibreDWG dwg2dxf
    lib_which = shutil.which('dwg2dxf.exe') or shutil.which('dwg2dxf')
    if lib_which and Path(lib_which).is_file():
        return 'libredwg', Path(lib_which)
    lib_local = tools_dir / 'dwg2dxf.exe'
    if lib_local.is_file():
        return 'libredwg', lib_local

    return None, None


def save_dwg_converter_path(exe_path):
    """يحفظ مسار محوّل DWG المخصص في إعدادات التطبيق."""
    val = str(Path(exe_path).resolve()) if exe_path else ''
    set_app_setting(APP_SETTING_CAD_CONVERTER, val)
    return val


def convert_dwg_to_dxf_cached(dwg_path, cache_dir=None, timeout=45):
    """يحوّل ملف DWG إلى DXF في الكاش، ويعيد (dxf_path, kind, error_reason)."""
    p = Path(dwg_path)
    if not p.is_file():
        return None, None, 'الملف غير موجود'

    kind, exe = find_dwg_converter()
    if not kind or not exe:
        return None, None, 'لم يتوفر محوّل DWG (ODA File Converter أو AutoCAD)'

    try:
        st = p.stat()
        key_raw = f'{p.resolve()}|{st.st_mtime_ns}|{st.st_size}|{kind}'
    except OSError as err:
        return None, None, str(err)

    target_dir = Path(cache_dir) if cache_dir else (LOG / '.preview_cache' / 'cad_dxf')
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        target_dir = Path(tempfile.gettempdir()) / 'rasd_cad_dxf'
        target_dir.mkdir(parents=True, exist_ok=True)

    cache_key = hashlib.sha1(key_raw.encode('utf-8')).hexdigest()
    cached_dxf = target_dir / f'{cache_key}.dxf'
    if cached_dxf.is_file():
        try:
            if cached_dxf.stat().st_size > 100:
                return cached_dxf, kind, None
        except OSError:
            pass

    workdir = Path(tempfile.mkdtemp(prefix='rasd_dwg2dxf_'))
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    try:
        if kind == 'oda':
            in_dir = workdir / 'in'
            out_dir = workdir / 'out'
            in_dir.mkdir(parents=True, exist_ok=True)
            out_dir.mkdir(parents=True, exist_ok=True)
            src = in_dir / 'input.dwg'
            shutil.copy2(p, src)
            cmd = [str(exe), str(in_dir), str(out_dir), 'ACAD2018', 'DXF', '0', '1', src.name]
            subprocess.run(cmd, cwd=str(workdir), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=timeout, creationflags=flags, check=False)
            produced = out_dir / 'input.dxf'
            if not produced.is_file():
                dxf_cands = list(out_dir.glob('*.dxf'))
                produced = dxf_cands[0] if dxf_cands else produced
        elif kind == 'autocad':
            src = workdir / 'input.dwg'
            produced = workdir / 'output.dxf'
            scr = workdir / 'to_dxf.scr'
            shutil.copy2(p, src)
            dxf_str = str(produced).replace('\\', '/')
            scr.write_text(f'FILEDIA 0\nCMDDIA 0\n_.DXFOUT "{dxf_str}" 16\n_.QUIT _Y\n', encoding='utf-8')
            cmd = [str(exe), '/i', str(src), '/s', str(scr), '/l', 'en-US']
            subprocess.run(cmd, cwd=str(workdir), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=timeout, creationflags=flags, check=False)
        else:  # libredwg
            src = workdir / 'input.dwg'
            produced = workdir / 'output.dxf'
            shutil.copy2(p, src)
            cmd = [str(exe), '-o', str(produced), str(src)]
            subprocess.run(cmd, cwd=str(workdir), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=timeout, creationflags=flags, check=False)

        if produced.is_file() and produced.stat().st_size > 100:
            shutil.copy2(produced, cached_dxf)
            return cached_dxf, kind, None
        return None, kind, 'فشل تحويل ملف DWG إلى DXF'
    except subprocess.TimeoutExpired:
        return None, kind, 'انتهت مهلة تحويل ملف DWG'
    except Exception as err:
        return None, kind, str(err)[:80]
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


# ---------------------------------------------------------------------------
# استخراج الكيانات والطبقات والـ Layouts من DXF عبر ezdxf
# ---------------------------------------------------------------------------
def _aci_to_rgb(aci, fallback=(220, 230, 240)):
    try:
        import ezdxf
        idx = int(aci)
        if 1 <= idx <= 255:
            rgb = ezdxf.colors.aci2rgb(idx)
            return (int(rgb[0]), int(rgb[1]), int(rgb[2]))
    except Exception:
        pass
    return fallback


def _layer_rgb(doc, layer_name):
    try:
        if layer_name in doc.layers:
            lyr = doc.layers.get(layer_name)
            tc = getattr(lyr.dxf, 'true_color', None)
            if tc:
                import ezdxf
                rgb = ezdxf.colors.int2rgb(int(tc))
                return (int(rgb[0]), int(rgb[1]), int(rgb[2]))
            return _aci_to_rgb(getattr(lyr.dxf, 'color', 7))
    except Exception:
        pass
    return (220, 230, 240)


def _entity_rgb(entity, doc, layer_rgb, parent_rgb=None):
    try:
        tc = getattr(entity.dxf, 'true_color', None)
        if tc:
            import ezdxf
            rgb = ezdxf.colors.int2rgb(int(tc))
            return (int(rgb[0]), int(rgb[1]), int(rgb[2]))
        aci = int(getattr(entity.dxf, 'color', 256))
        if aci == 0 and parent_rgb is not None:  # ByBlock
            return parent_rgb
        if aci == 256 or aci < 0:  # ByLayer
            return layer_rgb
        return _aci_to_rgb(aci, layer_rgb)
    except Exception:
        return layer_rgb


def _clean_mtext(raw):
    txt = str(raw or '')
    txt = txt.replace('\\P', '\n').replace('\\~', ' ')
    txt = re.sub(r'\{\\[fFcChHwWaAqQpPtT][^;]*;', '', txt)
    txt = re.sub(r'\\[fFcChHwWaAqQpPtT][^;]*;', '', txt)
    txt = txt.replace('{', '').replace('}', '')
    txt = re.sub(r'\\L|\\l|\\O|\\o|\\K|\\k', '', txt)
    return txt.strip()


def _bbox_of_points(pts):
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return (min(xs), min(ys), max(xs), max(ys))


def _bulge_segment_points(p1, p2, bulge, steps=12):
    """يحوّل ضلع LWPOLYLINE ذي تقوّس (bulge) إلى نقاط قوس سلسة."""
    if abs(bulge) < 1e-6:
        return [p2]
    try:
        from ezdxf.math import bulge_to_arc
        center, start_ang, end_ang, radius = bulge_to_arc(p1, p2, bulge)
        if radius <= 1e-9 or not math.isfinite(radius):
            return [p2]
        sweep = end_ang - start_ang
        if bulge > 0 and sweep < 0:
            sweep += 2 * math.pi
        elif bulge < 0 and sweep > 0:
            sweep -= 2 * math.pi
        n = max(4, min(28, int(abs(sweep) / (2 * math.pi) * 28) + 2))
        out = []
        cx, cy = float(center[0]), float(center[1])
        for i in range(1, n):
            ang = start_ang + sweep * (i / n)
            out.append((cx + radius * math.cos(ang), cy + radius * math.sin(ang)))
        out.append(p2)
        return out
    except Exception:
        return [p2]


def _arc_points(cx, cy, r, start_deg, end_deg, steps=28):
    if r <= 1e-9 or not (math.isfinite(cx) and math.isfinite(cy) and math.isfinite(r)):
        return []
    a1 = math.radians(start_deg)
    a2 = math.radians(end_deg)
    while a2 <= a1:
        a2 += 2 * math.pi
    span = a2 - a1
    n = max(6, min(steps, int(span / (2 * math.pi) * steps) + 3))
    return [(cx + r * math.cos(a1 + span * i / n), cy + r * math.sin(a1 + span * i / n)) for i in range(n + 1)]


def _circle_points(cx, cy, r, steps=36):
    if r <= 1e-9 or not (math.isfinite(cx) and math.isfinite(cy) and math.isfinite(r)):
        return []
    return [(cx + r * math.cos(2 * math.pi * i / steps), cy + r * math.sin(2 * math.pi * i / steps)) for i in range(steps + 1)]


def compute_extents(primitives, texts=None):
    """يحسب حدود اللوحة مع حماية من النقاط الشاذة البعيدة جدًا عن بقية الرسم."""
    xs = []
    ys = []
    for _, _, pts, bbox in primitives:
        if bbox[0] == bbox[2] and bbox[1] == bbox[3]:
            xs.append(bbox[0])
            ys.append(bbox[1])
        else:
            xs.extend((bbox[0], bbox[2]))
            ys.extend((bbox[1], bbox[3]))
    if not xs and texts:
        for tx, ty, *_ in texts:
            xs.append(tx)
            ys.append(ty)
    if not xs:
        return (-100.0, -100.0, 100.0, 100.0)

    raw_minx, raw_maxx = min(xs), max(xs)
    raw_miny, raw_maxy = min(ys), max(ys)

    if len(primitives) > 200:
        sxs = sorted(xs)
        sys_ = sorted(ys)
        n = len(sxs)
        lo = max(0, int(n * 0.01))
        hi = min(n - 1, int(n * 0.99))
        t_minx, t_maxx = sxs[lo], sxs[hi]
        t_miny, t_maxy = sys_[lo], sys_[hi]
        t_span = max(1e-6, max(t_maxx - t_minx, t_maxy - t_miny))
        raw_span = max(raw_maxx - raw_minx, raw_maxy - raw_miny)
        if raw_span > 50.0 * t_span:
            raw_minx, raw_maxx, raw_miny, raw_maxy = t_minx, t_maxx, t_miny, t_maxy

    if raw_maxx - raw_minx < 1e-6:
        raw_minx -= 5.0
        raw_maxx += 5.0
    if raw_maxy - raw_miny < 1e-6:
        raw_miny -= 5.0
        raw_maxy += 5.0
    return (float(raw_minx), float(raw_miny), float(raw_maxx), float(raw_maxy))


def _collect_layout_entities(doc, entities, layers_dict, primitives, texts, depth=0, parent_layer=None, parent_rgb=None):
    for e in entities:
        if len(primitives) >= MAX_DXF_PRIMITIVES:
            return
        try:
            dxftype = e.dxftype()
        except Exception:
            continue

        try:
            raw_lyr = str(getattr(e.dxf, 'layer', '') or '')
            # في AutoCAD، الكيانات المرسومة على الطبقة '0' داخل البلوك ترث طبقة الـ INSERT
            if parent_layer and (not raw_lyr or raw_lyr == '0'):
                lyr = parent_layer
            else:
                lyr = raw_lyr or '0'
        except Exception:
            lyr = parent_layer or '0'

        if lyr not in layers_dict:
            lrgb = _layer_rgb(doc, lyr)
            lon = True
            try:
                if lyr in doc.layers:
                    lyr_obj = doc.layers.get(lyr)
                    lon = bool(lyr_obj.is_on()) and not bool(lyr_obj.is_frozen())
            except Exception:
                pass
            layers_dict[lyr] = {'name': lyr, 'color': lrgb, 'on': lon, 'count': 0}

        lrgb = layers_dict[lyr]['color']
        rgb = _entity_rgb(e, doc, lrgb, parent_rgb=parent_rgb)

        if dxftype in ('INSERT', 'DIMENSION', 'LEADER', 'ACAD_TABLE') and depth < MAX_INSERT_DEPTH:
            try:
                sub_entities = list(e.virtual_entities())
            except Exception:
                sub_entities = []
            if sub_entities:
                _collect_layout_entities(doc, sub_entities, layers_dict, primitives, texts,
                                         depth=depth + 1, parent_layer=lyr, parent_rgb=rgb)
            continue

        pts = None
        try:
            if dxftype == 'LINE':
                s, en = e.dxf.start, e.dxf.end
                pts = [(float(s.x), float(s.y)), (float(en.x), float(en.y))]
            elif dxftype == 'LWPOLYLINE':
                raw = list(e.get_points('xyb'))
                if len(raw) >= 2:
                    pts = [(float(raw[0][0]), float(raw[0][1]))]
                    for i in range(len(raw) - 1):
                        p1 = (float(raw[i][0]), float(raw[i][1]))
                        p2 = (float(raw[i + 1][0]), float(raw[i + 1][1]))
                        pts.extend(_bulge_segment_points(p1, p2, float(raw[i][2])))
                    if e.closed:
                        p1 = (float(raw[-1][0]), float(raw[-1][1]))
                        p2 = (float(raw[0][0]), float(raw[0][1]))
                        pts.extend(_bulge_segment_points(p1, p2, float(raw[-1][2])))
            elif dxftype == 'POLYLINE':
                verts = [(float(v.dxf.location.x), float(v.dxf.location.y)) for v in e.vertices]
                if len(verts) >= 2:
                    if getattr(e, 'is_closed', False):
                        verts.append(verts[0])
                    pts = verts
            elif dxftype == 'CIRCLE':
                c = e.dxf.center
                r = float(e.dxf.radius)
                pts = _circle_points(float(c.x), float(c.y), r)
            elif dxftype == 'ARC':
                c = e.dxf.center
                r = float(e.dxf.radius)
                pts = _arc_points(float(c.x), float(c.y), r, float(e.dxf.start_angle), float(e.dxf.end_angle))
            elif dxftype in ('ELLIPSE', 'SPLINE'):
                try:
                    from ezdxf import path as ezpath
                    ep = ezpath.make_path(e)
                    pts = [(float(v.x), float(v.y)) for v in ep.flattening(distance=0.25)]
                except Exception:
                    try:
                        pts = [(float(v.x), float(v.y)) for v in e.flattening(0.5)]
                    except Exception:
                        try:
                            pts = [(float(v[0]), float(v[1])) for v in e.control_points]
                        except Exception:
                            pts = None
            elif dxftype in ('SOLID', 'TRACE', '3DFACE'):
                corners = []
                for attr in ('vtx0', 'vtx1', 'vtx2', 'vtx3'):
                    if hasattr(e.dxf, attr):
                        v = getattr(e.dxf, attr)
                        corners.append((float(v.x), float(v.y)))
                if len(corners) >= 3:
                    corners.append(corners[0])
                    pts = corners
            elif dxftype == 'HATCH':
                for path in getattr(e, 'paths', []) or []:
                    if len(primitives) >= MAX_DXF_PRIMITIVES:
                        break
                    hpts = []
                    if hasattr(path, 'vertices') and path.vertices:
                        hpts = [(float(v[0]), float(v[1])) for v in path.vertices]
                        if len(hpts) >= 2:
                            hpts.append(hpts[0])
                    elif hasattr(path, 'edges'):
                        for ed in path.edges:
                            if hasattr(ed, 'start') and hasattr(ed, 'end'):
                                hpts.append((float(ed.start[0]), float(ed.start[1])))
                                hpts.append((float(ed.end[0]), float(ed.end[1])))
                    if len(hpts) >= 2 and all(math.isfinite(x) and math.isfinite(y) for x, y in hpts):
                        tpts = tuple(hpts)
                        primitives.append((lyr, rgb, tpts, _bbox_of_points(tpts)))
                        layers_dict[lyr]['count'] += 1
                continue
            elif dxftype in ('TEXT', 'MTEXT'):
                ins = e.dxf.insert
                tx, ty = float(ins.x), float(ins.y)
                if math.isfinite(tx) and math.isfinite(ty):
                    h = float(getattr(e.dxf, 'height', 0.0) or getattr(e.dxf, 'char_height', 0.0) or 1.0)
                    raw_txt = getattr(e.dxf, 'text', '') if dxftype == 'TEXT' else getattr(e, 'text', '')
                    clean = _clean_mtext(raw_txt)
                    if clean:
                        texts.append((tx, ty, max(0.01, h), clean, lyr, rgb))
                        layers_dict[lyr]['count'] += 1
                continue
        except Exception:
            pts = None

        if pts and len(pts) >= 2:
            clean_pts = tuple((x, y) for x, y in pts if math.isfinite(x) and math.isfinite(y))
            if len(clean_pts) >= 2:
                primitives.append((lyr, rgb, clean_pts, _bbox_of_points(clean_pts)))
                layers_dict[lyr]['count'] += 1


def load_cad_document(path, source_kind='dxf', converter_kind=''):
    """يقرأ ملف DXF (أو DXF محوّل من DWG) ويعيد CadDocument جاهزًا للعرض التفاعلي."""
    import ezdxf
    p = Path(path)
    try:
        doc = ezdxf.readfile(str(p))
    except Exception:
        from ezdxf import recover
        doc, _auditor = recover.readfile(str(p))

    layouts = {}
    layout_order = []
    all_layers = {}

    # جمع أسماء الـ Layouts بالترتيب: Model أولًا ثم Paper Space
    raw_names = [ly.name for ly in doc.layouts]
    ordered_names = (['Model'] if 'Model' in raw_names else []) + sorted(n for n in raw_names if n != 'Model')

    for lname in ordered_names:
        try:
            ly = doc.layouts.get(lname)
        except Exception:
            continue
        layers_dict = {}
        primitives = []
        texts = []
        _collect_layout_entities(doc, ly, layers_dict, primitives, texts)
        if lname != 'Model' and not primitives and not texts:
            continue
        extents = compute_extents(primitives, texts)
        ldata = CadLayoutData(
            name=lname,
            layers=layers_dict,
            primitives=primitives,
            texts=texts,
            extents=extents,
        )
        layouts[lname] = ldata
        layout_order.append(lname)
        for k, v in layers_dict.items():
            if k not in all_layers:
                all_layers[k] = dict(v)
            else:
                all_layers[k]['count'] += v['count']

    if not layout_order:
        layouts['Model'] = CadLayoutData(name='Model')
        layout_order = ['Model']

    return CadDocument(
        path=str(p),
        source_kind=source_kind,
        converter_kind=converter_kind,
        layouts=layouts,
        layout_order=layout_order,
        layers=all_layers,
    )


# ---------------------------------------------------------------------------
# الرسم السريع للمشهد (Viewport Rendering) وأدوات القياس والتصدير
# ---------------------------------------------------------------------------
def _shape_ar(text):
    val = str(text or '')
    if _arabic_reshaper and _bidi_get_display and _ARABIC_RE.search(val):
        try:
            return _bidi_get_display(_arabic_reshaper.reshape(val))
        except Exception:
            pass
    return val


def _pil_font(size):
    win_fonts = Path(os.environ.get('WINDIR', r'C:\Windows')) / 'Fonts'
    for name in ('segoeui.ttf', 'tahoma.ttf', 'arial.ttf'):
        p = win_fonts / name
        if p.is_file():
            try:
                return ImageFont.truetype(str(p), size)
            except OSError:
                continue
    return ImageFont.load_default()


def _adapt_color(rgb, bg_mode='dark', monochrome=False):
    if monochrome:
        return (20, 24, 30) if bg_mode == 'light' else (240, 246, 250)
    r, g, b = rgb
    lum = r + g + b
    if bg_mode == 'light':
        if lum > 640:
            return (24, 28, 34)
    else:
        if lum < 90:
            return (235, 240, 245)
    return rgb


def fit_zoom_and_center(extents, width, height, padding=0.90):
    minx, miny, maxx, maxy = extents
    span_x = max(1e-6, maxx - minx)
    span_y = max(1e-6, maxy - miny)
    zoom = min((max(40, width) * padding) / span_x, (max(40, height) * padding) / span_y)
    cx = (minx + maxx) / 2.0
    cy = (miny + maxy) / 2.0
    return (cx, cy), max(1e-9, float(zoom))


def render_cad_viewport(
    layout_data,
    width,
    height,
    view_center,
    zoom,
    visible_layers=None,
    bg_mode='dark',
    monochrome=False,
    show_text=True,
):
    """يرسم الجزء الظاهر من اللوحة حسب المركز والتكبير والطبقات المفعّلة إلى صورة PIL RGB."""
    w = max(64, int(width))
    h = max(64, int(height))
    bg_rgb = BG_MODES.get(bg_mode, BG_MODES['dark'])
    im = Image.new('RGB', (w, h), bg_rgb)
    if layout_data is None:
        return im

    d = ImageDraw.Draw(im)
    cx, cy = float(view_center[0]), float(view_center[1])
    z = max(1e-9, float(zoom))
    hw = w / 2.0
    hh = h / 2.0

    # حدود العالم الظاهرة لفرز الكيانات بسرعة (Frustum Culling)
    v_minx = cx - hw / z
    v_maxx = cx + hw / z
    v_miny = cy - hh / z
    v_maxy = cy + hh / z

    for lyr, rgb, pts, bbox in layout_data.primitives:
        if visible_layers is not None and lyr not in visible_layers:
            continue
        if bbox[2] < v_minx or bbox[0] > v_maxx or bbox[3] < v_miny or bbox[1] > v_maxy:
            continue
        col = _adapt_color(rgb, bg_mode=bg_mode, monochrome=monochrome)
        screen_pts = [((x - cx) * z + hw, hh - (y - cy) * z) for x, y in pts]
        d.line(screen_pts, fill=col, width=1)

    if show_text and layout_data.texts:
        font_cache = {}
        for tx, ty, th, text_val, lyr, rgb in layout_data.texts:
            if visible_layers is not None and lyr not in visible_layers:
                continue
            if tx < v_minx or tx > v_maxx or ty < v_miny or ty > v_maxy:
                continue
            px_h = int(round(th * z))
            if px_h < 6:
                continue
            fsize = max(8, min(36, px_h))
            font = font_cache.get(fsize)
            if font is None:
                font = _pil_font(fsize)
                font_cache[fsize] = font
            sx = (tx - cx) * z + hw
            sy = hh - (ty - cy) * z - fsize
            col = _adapt_color(rgb, bg_mode=bg_mode, monochrome=monochrome)
            first_line = text_val.splitlines()[0][:60]
            d.text((sx, sy), _shape_ar(first_line), fill=col, font=font)

    return im


def measure_distance(p1, p2):
    dx = float(p2[0]) - float(p1[0])
    dy = float(p2[1]) - float(p1[1])
    dist = math.hypot(dx, dy)
    angle = math.degrees(math.atan2(dy, dx))
    return {'dist': dist, 'dx': dx, 'dy': dy, 'angle_deg': angle}


def measure_polygon_area(points):
    pts = list(points or [])
    if len(pts) < 3:
        perim = sum(math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1]) for i in range(max(0, len(pts) - 1)))
        return {'area': 0.0, 'perimeter': perim}
    area2 = 0.0
    perim = 0.0
    n = len(pts)
    for i in range(n):
        x1, y1 = float(pts[i][0]), float(pts[i][1])
        x2, y2 = float(pts[(i + 1) % n][0]), float(pts[(i + 1) % n][1])
        area2 += (x1 * y2) - (x2 * y1)
        perim += math.hypot(x2 - x1, y2 - y1)
    return {'area': abs(area2) / 2.0, 'perimeter': perim}


def export_cad_to_pdf(pil_image, output_path):
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    rgb = pil_image.convert('RGB')
    rgb.save(str(out), 'PDF', resolution=150.0)
    return out
