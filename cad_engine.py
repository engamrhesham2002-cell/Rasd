# Rasd - محرك قراءة وتحويل ورسم لوحات AutoCAD (DXF / DWG) عالي الدقة والسرعة
import gc
import hashlib
import math
import os
import pickle
import re
import shutil
import subprocess
import tempfile
import threading
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from config import BASE
import storage
from storage import LOG, app_cache_dir, get_app_setting, set_app_setting


def _preview_cache_root():
    if LOG != storage.LOG:
        return LOG / '.preview_cache'
    return app_cache_dir('.preview_cache')

try:
    import arabic_reshaper as _arabic_reshaper
    from bidi.algorithm import get_display as _bidi_get_display
except Exception:
    _arabic_reshaper = None
    _bidi_get_display = None

APP_SETTING_CAD_CONVERTER = 'cad_converter_path'
CAD_GEOM_CACHE_VERSION = 'cad_geom_v8'
CAD_DXF_CACHE_VERSION = 'cad_dxf_v2'
MAX_INSERT_DEPTH = 16
_ARABIC_RE = re.compile(r'[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff\ufb50-\ufdff\ufe70-\ufeff]')

# ألوان الخلفية القياسية
BG_MODES = {
    'dark': (11, 15, 20),
    'light': (255, 255, 255),
    'blueprint': (11, 25, 44),
}


@dataclass
class CadBlockDef:
    name: str
    # items: list of (raw_layer, color_mode_int, rgb_tuple, pts_nx2_f32, is_solid_bool)
    # color_mode_int: 0=bylayer, 1=byblock, 2=explicit_rgb
    items: list = field(default_factory=list)
    lod_items: list = field(default_factory=list)  # نسخة مبسطة سريعة للبلوكات المعقدة عند الأحجام المتوسطة (3..42px)
    texts: list = field(default_factory=list)   # (lx, ly, height, rot_deg, text, raw_layer, color_mode_int, rgb_tuple)
    bbox: tuple = None                          # (minx, miny, maxx, maxy)
    primary_layer: str = '0'
    primary_cmode: int = 0
    primary_rgb: tuple = (220, 230, 240)
    layers: frozenset = field(default_factory=frozenset)  # كل الطبقات الخام داخل البلوك (لعدم إخفاء أي طبقة متعددة)


class _PackedPrimitivesView:
    """واجهة خفيفة متوافقة مع قائمة الكيانات بدون الاحتفاظ بملايين كائنات بايثون ومصفوفات numpy منفصلة في الرام."""
    __slots__ = ('_verts', '_offsets', '_bboxes', '_lids', '_rgbs', '_solid', '_layer_names')

    def __init__(self, verts, offsets, bboxes, lids, rgbs, solid, layer_names):
        self._verts = verts
        self._offsets = offsets
        self._bboxes = bboxes
        self._lids = lids
        self._rgbs = rgbs
        self._solid = solid
        self._layer_names = layer_names

    def __len__(self):
        return max(0, len(self._offsets) - 1) if self._offsets is not None else 0

    def __bool__(self):
        return len(self) > 0

    def __getitem__(self, idx):
        if isinstance(idx, slice):
            return [self[i] for i in range(*idx.indices(len(self)))]
        n = len(self)
        if idx < 0:
            idx += n
        if idx < 0 or idx >= n:
            raise IndexError(idx)
        s = int(self._offsets[idx])
        e = int(self._offsets[idx + 1])
        arr = self._verts[s:e]
        lid = int(self._lids[idx])
        lyr = self._layer_names[lid] if 0 <= lid < len(self._layer_names) else '0'
        c = self._rgbs[idx]
        rgb = (int(c[0]), int(c[1]), int(c[2]))
        bb = self._bboxes[idx]
        bbox = (float(bb[0]), float(bb[1]), float(bb[2]), float(bb[3]))
        sol = bool(self._solid[idx])
        return (lyr, rgb, arr, bbox, sol)

    def __iter__(self):
        for i in range(len(self)):
            yield self[i]


@dataclass
class CadLayoutData:
    name: str
    layers: dict = field(default_factory=dict)       # layer_name -> {'name', 'color', 'on', 'count'}
    primitives: list = field(default_factory=list)   # [(layer_name, rgb_tuple, arr_nx2_f32, bbox_4tuple, is_solid)] أو _PackedPrimitivesView
    instances: list = field(default_factory=list)    # [(ins_layer, ins_rgb, block_name, affine6_tuple, world_bbox_4tuple)]
    texts: list = field(default_factory=list)        # [(x, y, height, text, layer_name, rgb_tuple, rot_deg)]
    viewports: list = field(default_factory=list)    # Paper Space viewports -> [{'paper_bbox', 'model_bbox', 'frozen_layers'}]
    extents: tuple = (-100.0, -100.0, 100.0, 100.0)
    total_entities: int = 0

    # فهارس ومخازن NumPy مضغوطة للفرز والرسم الفوري بأقل استهلاك للذاكرة (تُبنى تلقائيًا عبر _finalize_layout)
    _layer_names: list = field(default_factory=list, repr=False)
    _layer_index: dict = field(default_factory=dict, repr=False)
    _layer_rgbs: object = field(default=None, repr=False)
    _prim_verts: object = field(default=None, repr=False)
    _prim_offsets: object = field(default=None, repr=False)
    _prim_bboxes: object = field(default=None, repr=False)
    _prim_lids: object = field(default=None, repr=False)
    _prim_rgbs: object = field(default=None, repr=False)
    _prim_solid: object = field(default=None, repr=False)
    _inst_bboxes: object = field(default=None, repr=False)
    _inst_lids: object = field(default=None, repr=False)
    _inst_eff_lids: object = field(default=None, repr=False)
    _inst_multi_lids: dict = field(default_factory=dict, repr=False)  # inst_idx -> tuple(eff_lids) للبلوكات متعددة الطبقات
    _inst_rgbs: object = field(default=None, repr=False)
    _inst_affines: object = field(default=None, repr=False)
    _inst_bnames: list = field(default_factory=list, repr=False)
    _text_xy: object = field(default=None, repr=False)
    _text_lids: object = field(default=None, repr=False)
    _text_th: object = field(default=None, repr=False)
    _block_defs_ref: dict = field(default_factory=dict, repr=False)
    _model_layout_ref: object = field(default=None, repr=False)


@dataclass
class CadDocument:
    path: str
    source_kind: str  # 'dxf' | 'dwg_dxf'
    converter_kind: str = ''
    layouts: dict = field(default_factory=dict)      # layout_name -> CadLayoutData
    layout_order: list = field(default_factory=list)
    layers: dict = field(default_factory=dict)       # union of layers
    block_defs: dict = field(default_factory=dict)   # block_name -> CadBlockDef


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
        Path('C:/2020'),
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


class CadLoadCancelled(Exception):
    """يُرفع عند إلغاء قراءة اللوحة لأن المستخدم انتقل إلى ملف آخر."""


def _kill_process_tree(proc):
    """ينهي العملية وكافة عملياتها الفرعية (مثل accoreconsole.exe) لمنع بقاء عمليات يتيمة في الخلفية."""
    if proc is None:
        return
    try:
        if proc.poll() is not None:
            return
    except Exception:
        pass
    if os.name == 'nt':
        try:
            pid = int(getattr(proc, 'pid', 0) or 0)
            if pid > 0:
                subprocess.run(
                    ['taskkill', '/F', '/T', '/PID', str(pid)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                    timeout=5,
                )
        except Exception:
            pass
    try:
        proc.kill()
    except OSError:
        pass


def convert_dwg_to_dxf_cached(dwg_path, cache_dir=None, timeout=None, proc_callback=None, low_priority=False):
    """يحوّل ملف DWG إلى DXF في الكاش (دون أي تعديل على الملف الأصلي)، ويعيد (dxf_path, kind, error_reason)."""
    p = Path(dwg_path)
    if not p.is_file():
        return None, None, 'الملف غير موجود'

    kind, exe = find_dwg_converter()
    if not kind or not exe:
        return None, None, 'لم يتوفر محوّل DWG (ODA File Converter أو AutoCAD)'

    try:
        st = p.stat()
        key_raw = f'{p.resolve()}|{st.st_mtime_ns}|{st.st_size}|{kind}|{CAD_DXF_CACHE_VERSION}'
    except OSError as err:
        return None, None, str(err)

    if timeout is None:
        mb = st.st_size / (1024 * 1024)
        if mb > 150:
            timeout = 300
        elif mb > 35:
            timeout = 180
        else:
            timeout = 75

    target_dir = Path(cache_dir) if cache_dir else (_preview_cache_root() / 'cad_dxf')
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

    # التوافق مع ملفات الكاش المحوّلة مسبقًا إن وُجدت بنفس المفتاح القديم
    legacy_key = hashlib.sha1(f'{p.resolve()}|{st.st_mtime_ns}|{st.st_size}|{kind}'.encode('utf-8')).hexdigest()
    legacy_dxf = target_dir / f'{legacy_key}.dxf'
    if legacy_dxf.is_file():
        try:
            if legacy_dxf.stat().st_size > 100:
                return legacy_dxf, kind, None
        except OSError:
            pass

    workdir = Path(tempfile.mkdtemp(prefix='rasd_dwg2dxf_'))
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    if low_priority:
        try:
            import system_profile as sp
            flags |= int(sp.compute_resource_policy().get('bg_priority_class', 0x00004000))
        except Exception:
            flags |= getattr(subprocess, 'BELOW_NORMAL_PRIORITY_CLASS', 0x00004000)
    env = os.environ.copy()
    # إضافة مجلد اللوحة الأصلي لمسار البحث عن المراجع الخارجية (XREFs) للقراءة فقط دون لمس الملف الأصلي
    orig_dir = str(p.parent)
    env['ACAD'] = orig_dir + (';' + env['ACAD'] if env.get('ACAD') else '')

    def _run_managed(cmd):
        proc = subprocess.Popen(
            cmd, cwd=str(workdir), env=env,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=flags,
        )
        if proc_callback:
            try:
                proc_callback(proc)
            except Exception:
                pass
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_process_tree(proc)
            raise
        finally:
            if proc_callback:
                try:
                    proc_callback(None)
                except Exception:
                    pass

    try:
        if kind == 'oda':
            in_dir = workdir / 'in'
            out_dir = workdir / 'out'
            in_dir.mkdir(parents=True, exist_ok=True)
            out_dir.mkdir(parents=True, exist_ok=True)
            src = in_dir / 'input.dwg'
            shutil.copy2(p, src)
            cmd = [str(exe), str(in_dir), str(out_dir), 'ACAD2018', 'DXF', '0', '1', src.name]
            _run_managed(cmd)
            produced = out_dir / 'input.dxf'
            if not produced.is_file():
                dxf_cands = list(out_dir.glob('*.dxf'))
                produced = dxf_cands[0] if dxf_cands else produced
        elif kind == 'autocad':
            src = workdir / 'input.dwg'
            produced = workdir / 'output.dxf'
            scr = workdir / 'to_dxf.scr'
            shutil.copy2(p, src)
            scr.write_text('FILEDIA 0\nCMDDIA 0\n_.DXFOUT "output.dxf" 16\n_.QUIT _Y\n', encoding='ascii')
            cmd = [str(exe), '/i', str(src), '/s', str(scr), '/l', 'en-US']
            _run_managed(cmd)
        else:  # libredwg
            src = workdir / 'input.dwg'
            produced = workdir / 'output.dxf'
            shutil.copy2(p, src)
            cmd = [str(exe), '-o', str(produced), str(src)]
            _run_managed(cmd)

        if produced.is_file() and produced.stat().st_size > 100:
            tmp_dxf = cached_dxf.with_name(f'{cached_dxf.name}.part.{os.getpid()}.{threading.get_ident()}.dxf')
            shutil.copy2(produced, tmp_dxf)
            os.replace(tmp_dxf, cached_dxf)
            return cached_dxf, kind, None
        return None, kind, 'فشل تحويل ملف DWG إلى DXF'
    except subprocess.TimeoutExpired:
        return None, kind, 'انتهت مهلة تحويل ملف DWG'
    except Exception as err:
        return None, kind, str(err)[:80]
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


# ---------------------------------------------------------------------------
# دوال الألوان والتحويلات الهندسية الدقيقة (OCS / Matrix44 / Bulge / Paths)
# ---------------------------------------------------------------------------
def _aci_to_rgb(aci, fallback=(220, 230, 240)):
    try:
        import ezdxf
        idx = abs(int(aci))
        if idx == 7:
            return (255, 255, 255)
        if 1 <= idx <= 255:
            rgb = ezdxf.colors.aci2rgb(idx)
            return (int(rgb[0]), int(rgb[1]), int(rgb[2]))
    except Exception:
        pass
    return fallback


def _build_doc_layers(doc):
    import ezdxf
    out = {}
    for lyr in doc.layers:
        try:
            name = str(lyr.dxf.name or '0')
        except Exception:
            continue
        rgb = (220, 230, 240)
        try:
            if lyr.dxf.hasattr('true_color'):
                c = ezdxf.colors.int2rgb(int(lyr.dxf.true_color))
                rgb = (int(c[0]), int(c[1]), int(c[2]))
            else:
                raw_c = int(getattr(lyr.dxf, 'color', 7) or 7)
                rgb = _aci_to_rgb(abs(raw_c))
        except Exception:
            pass
        is_off = False
        is_frozen = False
        try:
            is_off = not bool(lyr.is_on())
            is_frozen = bool(lyr.is_frozen())
        except Exception:
            pass
        on = (not is_off) and (not is_frozen)
        if name.casefold() == 'defpoints':
            on = False
        out[name] = {
            'name': name,
            'color': rgb,
            'on': on,
            'off': is_off,
            'frozen': is_frozen,
            'count': 0,
        }
    if '0' not in out:
        out['0'] = {'name': '0', 'color': (255, 255, 255), 'on': True, 'off': False, 'frozen': False, 'count': 0}
    return out


def _entity_color_spec(entity):
    """يعيد (mode, rgb) حيث mode: 0=ByLayer, 1=ByBlock, 2=ExplicitRGB."""
    try:
        if entity.dxf.hasattr('true_color'):
            import ezdxf
            c = ezdxf.colors.int2rgb(int(entity.dxf.true_color))
            return 2, (int(c[0]), int(c[1]), int(c[2]))
        aci = int(getattr(entity.dxf, 'color', 256) or 256)
        if aci == 0:
            return 1, (220, 230, 240)
        if aci == 256 or aci < 0:
            return 0, (220, 230, 240)
        return 2, _aci_to_rgb(aci)
    except Exception:
        return 0, (220, 230, 240)


def _resolve_color(cmode, crgb, eff_layer, layers_map, parent_rgb=None):
    if cmode == 2:
        return crgb
    if cmode == 1 and parent_rgb is not None:
        return parent_rgb
    info = layers_map.get(eff_layer) or layers_map.get('0')
    return info['color'] if info else (220, 230, 240)


def _matrix44_to_affine6(m):
    """يستخرج معاملات التحويل الثنائي الأبعاد (m00, m01, m10, m11, tx, ty) من Matrix44."""
    p0 = m.transform((0.0, 0.0, 0.0))
    px = m.transform((1.0, 0.0, 0.0))
    py = m.transform((0.0, 1.0, 0.0))
    tx, ty = float(p0.x), float(p0.y)
    return (
        float(px.x) - tx,
        float(px.y) - ty,
        float(py.x) - tx,
        float(py.y) - ty,
        tx,
        ty,
    )


def _compose_affine6(parent_a, child_a):
    """يركّب تحويلين ثنائيي الأبعاد: parent(child(pt))."""
    a00, a01, a10, a11, atx, aty = parent_a
    b00, b01, b10, b11, btx, bty = child_a
    return (
        b00 * a00 + b01 * a10,
        b00 * a01 + b01 * a11,
        b10 * a00 + b11 * a10,
        b10 * a01 + b11 * a11,
        btx * a00 + bty * a10 + atx,
        btx * a01 + bty * a11 + aty,
    )


def _apply_affine6(pts_nx2, aff):
    if aff == (1.0, 0.0, 0.0, 1.0, 0.0, 0.0):
        return pts_nx2
    m00, m01, m10, m11, tx, ty = aff
    x = pts_nx2[:, 0]
    y = pts_nx2[:, 1]
    out = np.empty_like(pts_nx2, dtype=np.float64)
    out[:, 0] = x * m00 + y * m10 + tx
    out[:, 1] = x * m01 + y * m11 + ty
    return out


def _fast_bbox_2d(arr):
    """يحسب صندوق الإحاطة بأقل تكلفة ممكنة (مسار سريع لخطوط نقطتين)."""
    if len(arr) == 2:
        x0, y0 = float(arr[0, 0]), float(arr[0, 1])
        x1, y1 = float(arr[1, 0]), float(arr[1, 1])
        return (x0 if x0 <= x1 else x1, y0 if y0 <= y1 else y1, x1 if x0 <= x1 else x0, y1 if y0 <= y1 else y0)
    return (float(arr[:, 0].min()), float(arr[:, 1].min()), float(arr[:, 0].max()), float(arr[:, 1].max()))


def _affine_scale_and_rot(aff):
    m00, m01, m10, m11, _, _ = aff
    sx = math.hypot(m00, m01)
    sy = math.hypot(m10, m11)
    scale = max(sx, sy, 1e-6)
    rot_deg = math.degrees(math.atan2(m01, m00))
    return scale, rot_deg


def _clean_mtext(raw):
    txt = str(raw or '')
    if not txt:
        return ''
    try:
        from ezdxf.tools.text import plain_mtext
        txt = plain_mtext(txt, split=False)
    except Exception:
        txt = txt.replace('\\P', '\n').replace('\\~', ' ')
        txt = re.sub(r'\\S([^;^#/~]*)[/^#~]([^;]*);', r'\1/\2', txt)
        txt = re.sub(r'\{\\[fFcChHwWaAqQpPtTmM][^;]*;', '', txt)
        txt = re.sub(r'\\[fFcChHwWaAqQpPtTmM][^;]*;', '', txt)
        txt = txt.replace('{', '').replace('}', '')
        txt = re.sub(r'\\L|\\l|\\O|\\o|\\K|\\k', '', txt)
    txt = txt.replace('\\P', '\n').replace('\\~', ' ')
    txt = re.sub(r'%%[uUoO]', '', txt)
    txt = txt.replace('%%c', 'Ø').replace('%%C', 'Ø').replace('%%d', '°').replace('%%D', '°').replace('%%p', '±').replace('%%P', '±')
    return txt.strip()


def _bulge_segment_points(p1, p2, bulge, steps=16):
    """يحوّل ضلع LWPOLYLINE ذي تقوّس (bulge) إلى نقاط قوس صحيحة بالاتجاه الصحيح (CW أو CCW)."""
    if abs(bulge) < 1e-6:
        return [p2]
    try:
        from ezdxf.math import bulge_to_arc
        # ملاحظة مهمة: bulge_to_arc يبدّل زاويتي البداية والنهاية تلقائيًا عندما يكون bulge سالبًا
        # بحيث يكون القوس دائمًا بعكس عقارب الساعة من start_ang إلى end_ang!
        center, start_ang, end_ang, radius = bulge_to_arc(p1, p2, bulge)
        if radius <= 1e-9 or not math.isfinite(radius):
            return [p2]
        ccw_span = (end_ang - start_ang) % (2.0 * math.pi)
        if ccw_span < 1e-9:
            ccw_span = 2.0 * math.pi
        n = max(4, min(steps, int(ccw_span / (2.0 * math.pi) * 32) + 2))
        cx, cy = float(center[0]), float(center[1])
        out = []
        if bulge > 0:
            for i in range(1, n):
                ang = start_ang + ccw_span * (i / n)
                out.append((cx + radius * math.cos(ang), cy + radius * math.sin(ang)))
        else:
            for i in range(1, n):
                ang = end_ang - ccw_span * (i / n)
                out.append((cx + radius * math.cos(ang), cy + radius * math.sin(ang)))
        out.append((float(p2[0]), float(p2[1])))
        return out
    except Exception:
        return [p2]


_COS24 = np.cos(np.linspace(0.0, 2.0 * np.pi, 25, dtype=np.float64))
_SIN24 = np.sin(np.linspace(0.0, 2.0 * np.pi, 25, dtype=np.float64))


def _is_default_ocs(entity):
    try:
        ex = entity.dxf.extrusion
        return abs(float(ex[0])) < 1e-6 and abs(float(ex[1])) < 1e-6 and abs(float(ex[2]) - 1.0) < 1e-6
    except Exception:
        return True


def _extract_entity_paths_2d(entity, ezpath_mod):
    """يحوّل كيان DXF إلى قائمة مصفوفات Nx2 (float64) بإحداثيات العالم WCS بدقة كاملة وسرعة فائقة."""
    dxftype = entity.dxftype()
    polys = []

    if dxftype == 'LINE':
        s, en = entity.dxf.start, entity.dxf.end
        arr = np.array([[float(s.x), float(s.y)], [float(en.x), float(en.y)]], dtype=np.float64)
        if np.all(np.isfinite(arr)):
            polys.append(arr)
        return polys

    if dxftype == 'POINT':
        loc = entity.dxf.location
        px, py = float(loc.x), float(loc.y)
        if math.isfinite(px) and math.isfinite(py):
            polys.append(np.array([[px, py], [px, py]], dtype=np.float64))
        return polys

    if dxftype == 'LEADER':
        try:
            verts = [(float(v.x), float(v.y)) for v in getattr(entity, 'vertices', ()) or ()]
            if len(verts) >= 2:
                arr = np.asarray(verts, dtype=np.float64)
                if np.all(np.isfinite(arr)):
                    polys.append(arr)
        except Exception:
            pass
        return polys

    if dxftype == 'WIPEOUT':
        try:
            pts = [(float(v.x), float(v.y)) for v in entity.boundary_path_wcs()]
            if len(pts) >= 3:
                pts.append(pts[0])
                arr = np.asarray(pts, dtype=np.float64)
                if np.all(np.isfinite(arr)):
                    polys.append(arr)
        except Exception:
            pass
        return polys

    # مسار سريع مباشر للكيانات ثنائية الأبعاد القياسية (extrusion = 0,0,1) — أسرع بـ 30× من ezpath
    if _is_default_ocs(entity):
        if dxftype == 'LWPOLYLINE':
            try:
                raw = list(entity.get_points('xyb'))
                n_raw = len(raw)
                if n_raw >= 2:
                    has_bulge = any(abs(float(pt[2])) >= 1e-6 for pt in raw)
                    if not has_bulge:
                        pts = [(float(pt[0]), float(pt[1])) for pt in raw]
                        if entity.closed:
                            pts.append(pts[0])
                        arr = np.asarray(pts, dtype=np.float64)
                        if np.all(np.isfinite(arr)):
                            polys.append(arr)
                        return polys
                    pts = [(float(raw[0][0]), float(raw[0][1]))]
                    for i in range(n_raw - 1):
                        p1 = (float(raw[i][0]), float(raw[i][1]))
                        p2 = (float(raw[i + 1][0]), float(raw[i + 1][1]))
                        b = float(raw[i][2])
                        if abs(b) < 1e-6:
                            pts.append(p2)
                        else:
                            pts.extend(_bulge_segment_points(p1, p2, b))
                    if entity.closed:
                        p1 = (float(raw[-1][0]), float(raw[-1][1]))
                        p2 = (float(raw[0][0]), float(raw[0][1]))
                        b = float(raw[-1][2])
                        if abs(b) < 1e-6:
                            pts.append(p2)
                        else:
                            pts.extend(_bulge_segment_points(p1, p2, b))
                    arr = np.asarray(pts, dtype=np.float64)
                    if len(arr) >= 2 and np.all(np.isfinite(arr)):
                        polys.append(arr)
                return polys
            except Exception:
                pass
        elif dxftype == 'CIRCLE':
            try:
                c = entity.dxf.center
                cx, cy, r = float(c.x), float(c.y), float(entity.dxf.radius)
                if r > 1e-9 and math.isfinite(cx) and math.isfinite(cy) and math.isfinite(r):
                    arr = np.empty((25, 2), dtype=np.float64)
                    arr[:, 0] = cx + r * _COS24
                    arr[:, 1] = cy + r * _SIN24
                    polys.append(arr)
                return polys
            except Exception:
                pass
        elif dxftype == 'ARC':
            try:
                c = entity.dxf.center
                cx, cy, r = float(c.x), float(c.y), float(entity.dxf.radius)
                if r > 1e-9 and math.isfinite(cx) and math.isfinite(cy) and math.isfinite(r):
                    a1 = math.radians(float(entity.dxf.start_angle))
                    a2 = math.radians(float(entity.dxf.end_angle))
                    while a2 <= a1:
                        a2 += 2.0 * math.pi
                    span = a2 - a1
                    n = max(6, min(28, int(span / (2.0 * math.pi) * 28) + 3))
                    angs = np.linspace(a1, a2, n, dtype=np.float64)
                    arr = np.empty((n, 2), dtype=np.float64)
                    arr[:, 0] = cx + r * np.cos(angs)
                    arr[:, 1] = cy + r * np.sin(angs)
                    polys.append(arr)
                return polys
            except Exception:
                pass
        elif dxftype in ('SOLID', 'TRACE', '3DFACE'):
            try:
                corners = []
                for attr in ('vtx0', 'vtx1', 'vtx2', 'vtx3'):
                    if hasattr(entity.dxf, attr):
                        v = getattr(entity.dxf, attr)
                        corners.append((float(v.x), float(v.y)))
                if len(corners) >= 3:
                    if len(corners) == 4 and corners[2] != corners[3] and dxftype in ('SOLID', 'TRACE'):
                        # في DXF، ترتيب رؤوس SOLID/TRACE يكون v0, v1, v3, v2 (أما 3DFACE فدوري v0, v1, v2, v3)
                        corners = [corners[0], corners[1], corners[3], corners[2], corners[0]]
                    else:
                        corners.append(corners[0])
                    arr = np.asarray(corners, dtype=np.float64)
                    if np.all(np.isfinite(arr)):
                        polys.append(arr)
                return polys
            except Exception:
                pass

    if dxftype == 'HATCH':
        try:
            # مسار سريع مباشر لمسارات PolylinePath عند OCS القياسي لتسريع القراءة 10×
            if _is_default_ocs(entity):
                handled_fast = True
                fast_polys = []
                for hp in entity.paths:
                    if hasattr(hp, 'vertices'):
                        verts = hp.vertices
                        n_v = len(verts)
                        if n_v >= 2:
                            has_b = any(abs(float(v[2])) >= 1e-6 for v in verts)
                            if not has_b:
                                pts = [(float(v[0]), float(v[1])) for v in verts]
                                if getattr(hp, 'is_closed', True):
                                    pts.append(pts[0])
                            else:
                                pts = [(float(verts[0][0]), float(verts[0][1]))]
                                for i in range(n_v - 1):
                                    p1 = (float(verts[i][0]), float(verts[i][1]))
                                    p2 = (float(verts[i + 1][0]), float(verts[i + 1][1]))
                                    b = float(verts[i][2])
                                    if abs(b) < 1e-6:
                                        pts.append(p2)
                                    else:
                                        pts.extend(_bulge_segment_points(p1, p2, b))
                                if getattr(hp, 'is_closed', True):
                                    p1 = (float(verts[-1][0]), float(verts[-1][1]))
                                    p2 = (float(verts[0][0]), float(verts[0][1]))
                                    b = float(verts[-1][2])
                                    if abs(b) < 1e-6:
                                        pts.append(p2)
                                    else:
                                        pts.extend(_bulge_segment_points(p1, p2, b))
                            arr = np.asarray(pts, dtype=np.float64)
                            if len(arr) >= 2 and np.all(np.isfinite(arr)):
                                fast_polys.append(arr)
                    else:
                        handled_fast = False
                        break
                if handled_fast and fast_polys:
                    return fast_polys
            for p in ezpath_mod.from_hatch(entity):
                cpts = p.control_vertices()
                if not cpts:
                    continue
                xs = [v.x for v in cpts]
                ys = [v.y for v in cpts]
                span = max(max(xs) - min(xs), max(ys) - min(ys))
                dist = max(0.015, span * 0.012)
                pts = [(v.x, v.y) for v in p.flattening(distance=dist)]
                if len(pts) >= 2:
                    arr = np.asarray(pts, dtype=np.float64)
                    if np.all(np.isfinite(arr)):
                        polys.append(arr)
        except Exception:
            pass
        return polys

    if dxftype in ('LWPOLYLINE', 'POLYLINE', 'CIRCLE', 'ARC', 'ELLIPSE', 'SPLINE', 'HELIX', 'SOLID', 'TRACE', '3DFACE'):
        try:
            p = ezpath_mod.make_path(entity)
            if len(p) == 0:
                return polys
            cpts = p.control_vertices()
            if cpts:
                xs = [v.x for v in cpts]
                ys = [v.y for v in cpts]
                span = max(max(xs) - min(xs), max(ys) - min(ys))
            else:
                span = 1.0
            dist = max(0.012, span * 0.01)
            for sub in p.sub_paths():
                pts = [(v.x, v.y) for v in sub.flattening(distance=dist)]
                if len(pts) >= 2:
                    arr = np.asarray(pts, dtype=np.float64)
                    if np.all(np.isfinite(arr)):
                        polys.append(arr)
        except Exception:
            pass
    return polys


def _extract_text_spec(entity):
    """يستخرج (wx, wy, height, rot_deg, clean_text) من TEXT أو MTEXT أو ATTRIB مع تحويل OCS ونقطة المحاذاة."""
    dxftype = entity.dxftype()
    try:
        if dxftype in ('TEXT', 'ATTRIB'):
            halign = int(getattr(entity.dxf, 'halign', 0) or 0)
            valign = int(getattr(entity.dxf, 'valign', 0) or 0)
            raw_ins = entity.dxf.insert
            if (halign != 0 or valign != 0) and entity.dxf.hasattr('align_point'):
                ap = entity.dxf.align_point
                if ap is not None and math.isfinite(float(ap.x)) and math.isfinite(float(ap.y)):
                    # في AutoCAD تكون نقطة المحاذاة align_point هي الموقع الحقيقي لأي نص بمحاذاة غير اليسار/الأساس
                    raw_ins = ap
            try:
                wcs_pt = entity.ocs().to_wcs(raw_ins)
                tx, ty = float(wcs_pt.x), float(wcs_pt.y)
            except Exception:
                tx, ty = float(raw_ins.x), float(raw_ins.y)
            h = float(getattr(entity.dxf, 'height', 0.0) or 1.0)
            rot = float(getattr(entity.dxf, 'rotation', 0.0) or 0.0)
            raw_txt = getattr(entity.dxf, 'text', '')
        else:  # MTEXT
            ins = entity.dxf.insert
            tx, ty = float(ins.x), float(ins.y)
            h = float(getattr(entity.dxf, 'char_height', 0.0) or getattr(entity.dxf, 'height', 0.0) or 1.0)
            rot = 0.0
            try:
                rot = float(entity.get_rotation())
            except Exception:
                rot = float(getattr(entity.dxf, 'rotation', 0.0) or 0.0)
            raw_txt = getattr(entity, 'text', '')
        if not (math.isfinite(tx) and math.isfinite(ty) and math.isfinite(h)):
            return None
        clean = _clean_mtext(raw_txt)
        if not clean:
            return None
        return (tx, ty, max(0.01, abs(h)), rot, clean)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# حساب الحدود الذكية (Dominant Cluster Extents) لتفادي النقاط الشاذة عند (0,0)
# ---------------------------------------------------------------------------
def compute_extents(primitives, texts=None, instances=None):
    """يحسب حدود اللوحة الفعلية مع استبعاد النقاط الشاذة المعزولة بعيدًا بمئات الكيلومترات (مثل 0,0 في لوحات UTM)."""
    boxes = []
    weights = []

    for item in primitives or ():
        bb = item[3]
        if all(math.isfinite(v) for v in bb):
            boxes.append(bb)
            weights.append(1.0)

    for inst in instances or ():
        bb = inst[4]
        if all(math.isfinite(v) for v in bb):
            boxes.append(bb)
            weights.append(3.0)

    if not boxes and texts:
        for t in texts:
            tx, ty, th = float(t[0]), float(t[1]), float(t[2])
            if math.isfinite(tx) and math.isfinite(ty):
                boxes.append((tx, ty, tx + th * 2.0, ty + th))
                weights.append(1.0)

    if not boxes:
        return (-100.0, -100.0, 100.0, 100.0)

    arr = np.asarray(boxes, dtype=np.float64)
    if len(arr) >= 20:
        w = np.asarray(weights, dtype=np.float64)
        cx = (arr[:, 0] + arr[:, 2]) * 0.5
        cy = (arr[:, 1] + arr[:, 3]) * 0.5

        # الوسيط الموزون لمركز ثقل المشروع الحقيقي
        order_x = np.argsort(cx)
        cum_x = np.cumsum(w[order_x])
        total_w = cum_x[-1]
        med_x = cx[order_x[np.searchsorted(cum_x, total_w * 0.5)]]
        q02_x = arr[order_x[np.searchsorted(cum_x, total_w * 0.02)], 0]
        q98_x = arr[order_x[np.searchsorted(cum_x, total_w * 0.98)], 2]

        order_y = np.argsort(cy)
        cum_y = np.cumsum(w[order_y])
        med_y = cy[order_y[np.searchsorted(cum_y, total_w * 0.5)]]
        q02_y = arr[order_y[np.searchsorted(cum_y, total_w * 0.02)], 1]
        q98_y = arr[order_y[np.searchsorted(cum_y, total_w * 0.98)], 3]

        core_span = max(10.0, max(q98_x - q02_x, q98_y - q02_y))
        raw_span = max(float(arr[:, 2].max() - arr[:, 0].min()), float(arr[:, 3].max() - arr[:, 1].min()))

        # إذا كان هناك عنصر شاذ يبعد أكثر من 3 أضعاف حجم المشروع (مثل نقطة عند 0,0 أو XREF بعيد في لوحات UTM)
        if raw_span > core_span * 3.0:
            margin = core_span * 0.6
            keep = (
                (arr[:, 2] >= min(q02_x, med_x) - margin)
                & (arr[:, 0] <= max(q98_x, med_x) + margin)
                & (arr[:, 3] >= min(q02_y, med_y) - margin)
                & (arr[:, 1] <= max(q98_y, med_y) + margin)
            )
            if np.any(keep):
                arr = arr[keep]

    minx = float(arr[:, 0].min())
    miny = float(arr[:, 1].min())
    maxx = float(arr[:, 2].max())
    maxy = float(arr[:, 3].max())
    if maxx - minx < 1e-6:
        minx -= 5.0
        maxx += 5.0
    if maxy - miny < 1e-6:
        miny -= 5.0
        maxy += 5.0
    return (minx, miny, maxx, maxy)


# ---------------------------------------------------------------------------
# بناء الفهارس السريعة وتحميل مستند CAD مع الكاش الثنائي
# ---------------------------------------------------------------------------
def _finalize_layout(ldata, block_defs, model_layout=None):
    ldata._block_defs_ref = block_defs
    ldata._model_layout_ref = model_layout

    lnames = list(ldata.layers.keys())
    if '0' not in ldata.layers:
        ldata.layers['0'] = {'name': '0', 'color': (255, 255, 255), 'on': True, 'count': 0}
        lnames.append('0')
    lidx = {name: idx for idx, name in enumerate(lnames)}
    ldata._layer_names = lnames
    ldata._layer_index = lidx
    ldata._layer_rgbs = np.array([ldata.layers[n]['color'] for n in lnames], dtype=np.uint8)

    if ldata._prim_verts is not None and ldata._prim_offsets is not None:
        if not isinstance(ldata.primitives, _PackedPrimitivesView):
            ldata.primitives = _PackedPrimitivesView(
                ldata._prim_verts, ldata._prim_offsets,
                ldata._prim_bboxes, ldata._prim_lids, ldata._prim_rgbs, ldata._prim_solid,
                lnames,
            )
        else:
            ldata.primitives._layer_names = lnames
    elif ldata.primitives:
        raw_prims = ldata.primitives
        ldata.primitives = []
        n_prims = len(raw_prims)
        bboxes = np.empty((n_prims, 4), dtype=np.float64)
        lids = np.empty((n_prims,), dtype=np.int32)
        rgbs = np.empty((n_prims, 3), dtype=np.uint8)
        solid = np.empty((n_prims,), dtype=bool)
        offsets = np.empty((n_prims + 1,), dtype=np.int64)
        offsets[0] = 0
        cur = 0
        for i, p in enumerate(raw_prims):
            lids[i] = lidx.get(p[0], 0)
            rgbs[i] = p[1]
            cur += len(p[2])
            offsets[i + 1] = cur
            bboxes[i] = p[3]
            solid[i] = bool(p[4]) if len(p) > 4 else False
        verts = np.empty((cur, 2), dtype=np.float64)
        for i, p in enumerate(raw_prims):
            s = int(offsets[i])
            e = int(offsets[i + 1])
            if e > s:
                verts[s:e] = p[2]
        raw_prims.clear()
        del raw_prims
        if offsets[-1] <= 0x7FFFFFFF:
            offsets = offsets.astype(np.int32, copy=False)
        ldata._prim_verts = verts
        ldata._prim_offsets = offsets
        ldata._prim_bboxes = bboxes
        ldata._prim_lids = lids
        ldata._prim_rgbs = rgbs
        ldata._prim_solid = solid
        ldata.primitives = _PackedPrimitivesView(verts, offsets, bboxes, lids, rgbs, solid, lnames)
    else:
        ldata._prim_verts = np.zeros((0, 2), dtype=np.float64)
        ldata._prim_offsets = np.zeros((1,), dtype=np.int32)
        ldata._prim_bboxes = np.zeros((0, 4), dtype=np.float64)
        ldata._prim_lids = np.zeros((0,), dtype=np.int32)
        ldata._prim_rgbs = np.zeros((0, 3), dtype=np.uint8)
        ldata._prim_solid = np.zeros((0,), dtype=bool)
        ldata.primitives = _PackedPrimitivesView(
            ldata._prim_verts, ldata._prim_offsets,
            ldata._prim_bboxes, ldata._prim_lids, ldata._prim_rgbs, ldata._prim_solid,
            lnames,
        )

    if ldata.instances:
        ldata._inst_bboxes = np.array([ins[4] for ins in ldata.instances], dtype=np.float64)
        ldata._inst_lids = np.array([lidx.get(ins[0], 0) for ins in ldata.instances], dtype=np.int32)
        eff_lids = []
        multi_lids = {}
        eff_rgbs = []
        bnames = []
        for idx_i, (ins_lyr, ins_rgb, bname, _aff, _wbb) in enumerate(ldata.instances):
            bnames.append(bname)
            bdef = block_defs.get(bname)
            if bdef is not None:
                raw_lyrs = getattr(bdef, 'layers', None)
                if not raw_lyrs:
                    raw_lyrs = frozenset({bdef.primary_layer})
                eff_set = {lidx.get(ins_lyr if rl == '0' else rl, lidx.get(ins_lyr, 0)) for rl in raw_lyrs}
                if len(eff_set) == 1:
                    eff_lids.append(next(iter(eff_set)))
                else:
                    eff_lids.append(-1)
                    multi_lids[idx_i] = tuple(eff_set)
                el = ins_lyr if bdef.primary_layer == '0' else bdef.primary_layer
                eff_rgbs.append(_resolve_color(bdef.primary_cmode, bdef.primary_rgb, el, ldata.layers, ins_rgb))
            else:
                eff_lids.append(lidx.get(ins_lyr, 0))
                eff_rgbs.append(ins_rgb)
        ldata._inst_eff_lids = np.asarray(eff_lids, dtype=np.int32)
        ldata._inst_multi_lids = multi_lids
        ldata._inst_rgbs = np.asarray(eff_rgbs, dtype=np.uint8)
        ldata._inst_affines = np.array([ins[3] for ins in ldata.instances], dtype=np.float64)
        ldata._inst_bnames = bnames
    else:
        ldata._inst_bboxes = np.zeros((0, 4), dtype=np.float64)
        ldata._inst_lids = np.zeros((0,), dtype=np.int32)
        ldata._inst_eff_lids = np.zeros((0,), dtype=np.int32)
        ldata._inst_multi_lids = {}
        ldata._inst_rgbs = np.zeros((0, 3), dtype=np.uint8)
        ldata._inst_affines = np.zeros((0, 6), dtype=np.float64)
        ldata._inst_bnames = []

    if ldata.texts:
        ldata._text_xy = np.array([(t[0], t[1]) for t in ldata.texts], dtype=np.float64)
        ldata._text_lids = np.array([lidx.get(t[4], 0) for t in ldata.texts], dtype=np.int32)
        ldata._text_th = np.array([float(t[2]) for t in ldata.texts], dtype=np.float64)
    else:
        ldata._text_xy = np.zeros((0, 2), dtype=np.float64)
        ldata._text_lids = np.zeros((0,), dtype=np.int32)
        ldata._text_th = np.zeros((0,), dtype=np.float64)


def _geom_cache_path(p):
    try:
        st = p.stat()
        raw = f'{p.resolve()}|{st.st_mtime_ns}|{st.st_size}|{CAD_GEOM_CACHE_VERSION}'
        key = hashlib.sha1(raw.encode('utf-8')).hexdigest()
        cdir = _preview_cache_root() / 'cad_geom'
        cdir.mkdir(parents=True, exist_ok=True)
        return cdir / f'{key}.pkl'
    except Exception:
        return None


def load_cad_document(path, source_kind='dxf', converter_kind='', use_cache=True, include_paperspace=True, cancel_check=None):
    """يقرأ ملف DXF (أو DXF محوّل من DWG) ويعيد CadDocument فائق السرعة والدقة."""
    import ezdxf
    from ezdxf import path as ezpath

    p = Path(path)
    cache_file = _geom_cache_path(p) if use_cache else None
    if cache_file and cache_file.is_file():
        try:
            with cache_file.open('rb') as fh:
                doc_obj = pickle.load(fh)
            if isinstance(doc_obj, CadDocument) and doc_obj.layout_order:
                model_ly = doc_obj.layouts.get('Model')
                for lname, ldata in doc_obj.layouts.items():
                    _finalize_layout(ldata, doc_obj.block_defs, model_layout=(model_ly if lname != 'Model' else None))
                doc_obj.path = str(p)
                doc_obj.source_kind = source_kind
                if converter_kind:
                    doc_obj.converter_kind = converter_kind
                return doc_obj
        except Exception:
            try:
                cache_file.unlink(missing_ok=True)
            except OSError:
                pass

    try:
        doc = ezdxf.readfile(str(p))
    except Exception:
        from ezdxf import recover
        doc, _auditor = recover.readfile(str(p))

    base_layers = _build_doc_layers(doc)
    layer_ci_map = {k.casefold(): k for k in base_layers}

    def norm_layer(raw_name):
        s = str(raw_name or '0')
        cf = s.casefold()
        found = layer_ci_map.get(cf)
        if found is not None:
            return found
        layer_ci_map[cf] = s
        return s

    # حساب عدد مرات استدعاء كل بلوك وحجمه الفعلي (باستثناء Paper Space حتى لا تُحتسب المراجع الفريدة كرموز متكررة)
    insert_counts = Counter()
    for blk in doc.blocks:
        if str(getattr(blk, 'name', '') or '').startswith('*Paper_Space'):
            continue
        for e in blk:
            if e.dxftype() == 'INSERT':
                rc = max(1, int(getattr(e.dxf, 'row_count', 1) or 1))
                cc = max(1, int(getattr(e.dxf, 'column_count', 1) or 1))
                insert_counts[str(getattr(e.dxf, 'name', '') or '')] += rc * cc

    raw_block_cache = {}  # bname -> (polys_list, texts_list, sub_inserts_list)
    raw_block_in_progress = set()

    def _collect_raw_virtual(entities_iter, b_polys, b_texts, b_inserts, p_lyr, p_cm, p_rgb, depth):
        for se in entities_iter:
            if getattr(se.dxf, 'invisible', 0):
                continue
            try:
                st_t = se.dxftype()
            except Exception:
                continue
            s_raw = norm_layer(getattr(se.dxf, 'layer', '0'))
            eff_l = p_lyr if (p_lyr and s_raw == '0') else s_raw
            s_cm, s_rgb = _entity_color_spec(se)
            eff_cm, eff_rgb = (p_cm, p_rgb) if s_cm == 1 else (s_cm, s_rgb)
            if st_t == 'INSERT' and depth < MAX_INSERT_DEPTH:
                sub_name = str(getattr(se.dxf, 'name', '') or '')
                if sub_name:
                    try:
                        aff = _matrix44_to_affine6(se.matrix44())
                        b_inserts.append((eff_l, eff_cm, eff_rgb, sub_name, aff))
                    except Exception:
                        pass
                continue
            if st_t in ('TEXT', 'MTEXT', 'ATTRIB'):
                ts = _extract_text_spec(se)
                if ts:
                    b_texts.append((*ts, eff_l, eff_cm, eff_rgb))
                continue
            if st_t in ('DIMENSION', 'LEADER', 'MLEADER', 'ACAD_TABLE', 'MLINE') and depth < MAX_INSERT_DEPTH:
                try:
                    subs = list(se.virtual_entities())
                except Exception:
                    subs = []
                if subs:
                    _collect_raw_virtual(subs, b_polys, b_texts, b_inserts, eff_l, eff_cm, eff_rgb, depth + 1)
                    continue
            is_solid = (st_t == 'HATCH' and bool(getattr(se.dxf, 'solid_fill', 0))) or st_t in ('SOLID', 'TRACE')
            for arr in _extract_entity_paths_2d(se, ezpath):
                b_polys.append((eff_l, eff_cm, eff_rgb, arr, is_solid))

    def get_raw_block(bname, depth=0):
        if bname in raw_block_cache:
            return raw_block_cache[bname]
        if depth > MAX_INSERT_DEPTH or not bname or bname not in doc.blocks or bname in raw_block_in_progress:
            return ([], [], [])
        raw_block_in_progress.add(bname)
        try:
            blk = doc.blocks.get(bname)
            b_polys = []     # (raw_lyr, cmode, crgb, arr_f64, is_solid)
            b_texts = []     # (tx, ty, th, rot, clean, raw_lyr, cmode, crgb)
            b_inserts = []   # (raw_lyr, cmode, crgb, sub_bname, aff6)
            raw_tick = 0
            for be in blk:
                raw_tick += 1
                if cancel_check and (raw_tick & 511) == 0 and cancel_check():
                    raise CadLoadCancelled()
                if getattr(be.dxf, 'invisible', 0):
                    continue
                try:
                    bt = be.dxftype()
                except Exception:
                    continue
                raw_lyr = norm_layer(getattr(be.dxf, 'layer', '0'))
                cmode, crgb = _entity_color_spec(be)
                if bt == 'INSERT':
                    sub_name = str(getattr(be.dxf, 'name', '') or '')
                    # نصوص ATTRIB المرفقة بالبلوك الفرعي
                    try:
                        sub_attribs = list(getattr(be, 'attribs', ()) or ())
                    except Exception:
                        sub_attribs = []
                    for att in sub_attribs:
                        if getattr(att.dxf, 'invisible', 0):
                            continue
                        a_lyr = norm_layer(getattr(att.dxf, 'layer', '0'))
                        a_eff_l = raw_lyr if a_lyr == '0' else a_lyr
                        a_cm, a_rgb = _entity_color_spec(att)
                        a_eff_cm, a_eff_rgb = (cmode, crgb) if a_cm == 1 else (a_cm, a_rgb)
                        ts = _extract_text_spec(att)
                        if ts:
                            b_texts.append((*ts, a_eff_l, a_eff_cm, a_eff_rgb))
                    if sub_name:
                        rc = int(getattr(be.dxf, 'row_count', 1) or 1)
                        cc = int(getattr(be.dxf, 'column_count', 1) or 1)
                        if rc > 1 or cc > 1:
                            try:
                                grid_ins = list(be.multi_insert())
                            except Exception:
                                grid_ins = [be]
                        else:
                            grid_ins = [be]
                        for gi in grid_ins:
                            try:
                                aff = _matrix44_to_affine6(gi.matrix44())
                                b_inserts.append((raw_lyr, cmode, crgb, sub_name, aff))
                            except Exception:
                                pass
                    continue
                if (bt in ('DIMENSION', 'LEADER', 'MLEADER', 'ACAD_TABLE', 'MLINE') or
                        (bt == 'POLYLINE' and (getattr(be, 'is_poly_face_mesh', False) or getattr(be, 'is_polygon_mesh', False)))) and depth < MAX_INSERT_DEPTH:
                    try:
                        subs = list(be.virtual_entities())
                    except Exception:
                        subs = []
                    if subs:
                        _collect_raw_virtual(subs, b_polys, b_texts, b_inserts, raw_lyr, cmode, crgb, depth + 1)
                        continue
                if bt in ('TEXT', 'MTEXT', 'ATTRIB'):
                    ts = _extract_text_spec(be)
                    if ts:
                        b_texts.append((*ts, raw_lyr, cmode, crgb))
                    continue
                is_solid = (bt == 'HATCH' and bool(getattr(be.dxf, 'solid_fill', 0))) or bt in ('SOLID', 'TRACE')
                for arr in _extract_entity_paths_2d(be, ezpath):
                    b_polys.append((raw_lyr, cmode, crgb, arr, is_solid))

            res = (b_polys, b_texts, b_inserts)
            raw_block_cache[bname] = res
            return res
        finally:
            raw_block_in_progress.discard(bname)

    total_cost_memo = {}
    cost_in_progress = set()

    def estimate_block_cost(bname, depth=0):
        if bname in total_cost_memo:
            return total_cost_memo[bname]
        if depth > MAX_INSERT_DEPTH or not bname or bname not in doc.blocks or bname in cost_in_progress:
            return 0
        cost_in_progress.add(bname)
        try:
            blk = doc.blocks.get(bname)
            cost = 0
            for be in blk:
                if be.dxftype() == 'INSERT':
                    cost += estimate_block_cost(str(getattr(be.dxf, 'name', '') or ''), depth + 1)
                else:
                    cost += 1
                if cost > 80000:
                    break
            total_cost_memo[bname] = cost
            return cost
        finally:
            cost_in_progress.discard(bname)

    def is_leaf_symbol_block(bname):
        if not bname or bname not in doc.blocks:
            return False
        if insert_counts.get(bname, 0) < 2:
            return False
        cost = estimate_block_cost(bname)
        return 0 < cost <= 75000

    block_defs = {}
    leaf_in_progress = set()

    def get_leaf_block_def(bname, depth=0):
        if bname in block_defs:
            return block_defs[bname]
        if depth > MAX_INSERT_DEPTH or bname not in doc.blocks or bname in leaf_in_progress:
            return None
        leaf_in_progress.add(bname)
        try:
            b_polys, b_texts, b_inserts = get_raw_block(bname, depth)
            items = list(b_polys)
            btexts = list(b_texts)
            for raw_lyr, cmode, crgb, sub_name, aff in b_inserts:
                if depth >= MAX_INSERT_DEPTH:
                    continue
                sub_def = get_leaf_block_def(sub_name, depth + 1)
                if sub_def:
                    for s_lyr, s_cm, s_rgb, s_arr, s_solid in sub_def.items:
                        eff_l = raw_lyr if s_lyr == '0' else s_lyr
                        eff_cm, eff_rgb = (cmode, crgb) if s_cm == 1 else (s_cm, s_rgb)
                        items.append((eff_l, eff_cm, eff_rgb, _apply_affine6(s_arr, aff), s_solid))
                    sc, arot = _affine_scale_and_rot(aff)
                    for tx, ty, th, rot, clean, t_lyr, t_cm, t_rgb in sub_def.texts:
                        pt = _apply_affine6(np.array([[tx, ty]], dtype=np.float64), aff)
                        eff_l = raw_lyr if t_lyr == '0' else t_lyr
                        eff_cm, eff_rgb = (cmode, crgb) if t_cm == 1 else (t_cm, t_rgb)
                        btexts.append((float(pt[0, 0]), float(pt[0, 1]), th * sc, rot + arot, clean, eff_l, eff_cm, eff_rgb))

            if not items and not btexts:
                block_defs[bname] = None
                return None

            if items:
                all_xy = np.vstack([it[3] for it in items])
                bb = (float(all_xy[:, 0].min()), float(all_xy[:, 1].min()), float(all_xy[:, 0].max()), float(all_xy[:, 1].max()))
                p_lyr, p_cm, p_rgb = items[0][0], items[0][1], items[0][2]
            else:
                xs = [t[0] for t in btexts]
                ys = [t[1] for t in btexts]
                bb = (min(xs), min(ys), max(xs) + 1.0, max(ys) + 1.0)
                p_lyr, p_cm, p_rgb = btexts[0][5], btexts[0][6], btexts[0][7]

            b_layers = frozenset({it[0] for it in items} | {t[5] for t in btexts})

            # بناء نسخة مبسطة (LOD) للبلوكات الغنية بالمنحنيات (> 16 عنصر) لتسريع الرندر 15× أثناء التحريك والزوم المتوسط
            if len(items) > 16:
                step = max(1, len(items) // 14)
                lod_items = []
                for it in items[::step][:16]:
                    s_arr = it[3]
                    if len(s_arr) > 8:
                        s_arr = s_arr[::max(1, len(s_arr) // 6)]
                    lod_items.append((it[0], it[1], it[2], s_arr, it[4]))
            else:
                lod_items = items

            bdef = CadBlockDef(
                name=bname,
                items=items,
                lod_items=lod_items,
                texts=btexts,
                bbox=bb,
                primary_layer=p_lyr,
                primary_cmode=p_cm,
                primary_rgb=p_rgb,
                layers=b_layers,
            )
            block_defs[bname] = bdef
            return bdef
        finally:
            leaf_in_progress.discard(bname)

    def ensure_layer(layers_dict, lname):
        if lname not in layers_dict:
            if lname in base_layers:
                layers_dict[lname] = dict(base_layers[lname])
            else:
                layers_dict[lname] = {'name': lname, 'color': (220, 230, 240), 'on': True, 'off': False, 'frozen': False, 'count': 0}

    def emit_cached_container_block(bname, layers_dict, primitives, instances, texts,
                                    depth, parent_layer, parent_rgb, world_aff, ancestors=frozenset()):
        if depth > MAX_INSERT_DEPTH or not bname or bname not in doc.blocks or bname in ancestors:
            return
        next_anc = ancestors | {bname}
        b_polys, b_texts, b_inserts = get_raw_block(bname, depth)
        emit_tick = 0
        for raw_lyr, cmode, crgb, arr, is_solid in b_polys:
            emit_tick += 1
            if cancel_check and (emit_tick & 511) == 0 and cancel_check():
                raise CadLoadCancelled()
            lyr = parent_layer if (parent_layer and raw_lyr == '0') else raw_lyr
            ensure_layer(layers_dict, lyr)
            rgb = _resolve_color(cmode, crgb, lyr, layers_dict, parent_rgb=parent_rgb)
            w_arr = _apply_affine6(arr, world_aff) if world_aff is not None else arr
            if len(w_arr) >= 2 and np.all(np.isfinite(w_arr)):
                bb = _fast_bbox_2d(w_arr)
                primitives.append((lyr, rgb, w_arr, bb, is_solid))
                layers_dict[lyr]['count'] += 1

        if b_texts:
            sc, arot = _affine_scale_and_rot(world_aff) if world_aff is not None else (1.0, 0.0)
            for tx, ty, th, rot, clean, raw_lyr, cmode, crgb in b_texts:
                lyr = parent_layer if (parent_layer and raw_lyr == '0') else raw_lyr
                ensure_layer(layers_dict, lyr)
                rgb = _resolve_color(cmode, crgb, lyr, layers_dict, parent_rgb=parent_rgb)
                if world_aff is not None:
                    pt = _apply_affine6(np.array([[tx, ty]], dtype=np.float64), world_aff)
                    wx, wy = float(pt[0, 0]), float(pt[0, 1])
                else:
                    wx, wy = tx, ty
                if math.isfinite(wx) and math.isfinite(wy):
                    texts.append((wx, wy, max(0.01, th * sc), clean, lyr, rgb, rot + arot))
                    layers_dict[lyr]['count'] += 1

        for raw_lyr, cmode, crgb, sub_bname, child_aff in b_inserts:
            lyr = parent_layer if (parent_layer and raw_lyr == '0') else raw_lyr
            ensure_layer(layers_dict, lyr)
            rgb = _resolve_color(cmode, crgb, lyr, layers_dict, parent_rgb=parent_rgb)
            sub_world_aff = _compose_affine6(world_aff, child_aff) if world_aff is not None else child_aff
            if is_leaf_symbol_block(sub_bname):
                bdef = get_leaf_block_def(sub_bname)
                if bdef is not None and bdef.bbox is not None:
                    bx0, by0, bx1, by1 = bdef.bbox
                    corners = np.array([[bx0, by0], [bx1, by0], [bx1, by1], [bx0, by1]], dtype=np.float64)
                    wc = _apply_affine6(corners, sub_world_aff)
                    if np.all(np.isfinite(wc)):
                        wbb = (float(wc[:, 0].min()), float(wc[:, 1].min()), float(wc[:, 0].max()), float(wc[:, 1].max()))
                        instances.append((lyr, rgb, sub_bname, sub_world_aff, wbb))
                        for s_lyr, *_ in bdef.items:
                            eff_l = lyr if s_lyr == '0' else s_lyr
                            ensure_layer(layers_dict, eff_l)
                            layers_dict[eff_l]['count'] += 1
                        for bt_item in bdef.texts:
                            eff_l = lyr if bt_item[5] == '0' else bt_item[5]
                            ensure_layer(layers_dict, eff_l)
                            layers_dict[eff_l]['count'] += 1
            else:
                emit_cached_container_block(sub_bname, layers_dict, primitives, instances, texts,
                                            depth + 1, lyr, rgb, sub_world_aff, ancestors=next_anc)

    def collect_entities(entities, layers_dict, primitives, instances, texts, viewports, is_paperspace=False,
                         depth=0, parent_layer=None, parent_rgb=None, parent_aff=None):
        vp_seen = 0
        ent_tick = 0
        for e in entities:
            ent_tick += 1
            if cancel_check and (ent_tick & 255) == 0 and cancel_check():
                raise CadLoadCancelled()
            if getattr(e.dxf, 'invisible', 0):
                continue
            try:
                dt = e.dxftype()
            except Exception:
                continue

            raw_lyr = norm_layer(getattr(e.dxf, 'layer', '0'))
            lyr = parent_layer if (parent_layer and raw_lyr == '0') else raw_lyr
            ensure_layer(layers_dict, lyr)
            cmode, crgb = _entity_color_spec(e)
            rgb = _resolve_color(cmode, crgb, lyr, layers_dict, parent_rgb=parent_rgb)

            if is_paperspace and depth == 0 and dt == 'VIEWPORT':
                vp_seen += 1
                # أول VIEWPORT في Paper Space هو إطار الورقة العام نفسه، وما بعده نوافذ Model Space الفعلية
                if vp_seen >= 2:
                    try:
                        c = e.dxf.center
                        pw = float(getattr(e.dxf, 'width', 0.0) or 0.0)
                        ph = float(getattr(e.dxf, 'height', 0.0) or 0.0)
                        mlim = e.get_modelspace_limits()
                        if pw > 1e-6 and ph > 1e-6 and mlim and (mlim[2] > mlim[0]) and (mlim[3] > mlim[1]):
                            pb = (float(c.x) - pw * 0.5, float(c.y) - ph * 0.5, float(c.x) + pw * 0.5, float(c.y) + ph * 0.5)
                            fl = frozenset(norm_layer(fl_n) for fl_n in (getattr(e, 'frozen_layers', ()) or ()))
                            viewports.append({'paper_bbox': pb, 'model_bbox': tuple(float(v) for v in mlim), 'frozen_layers': fl})
                            # إضافة مستطيل إطار الـ Viewport كخط في Paper Space
                            border = np.array([[pb[0], pb[1]], [pb[2], pb[1]], [pb[2], pb[3]], [pb[0], pb[3]], [pb[0], pb[1]]], dtype=np.float64)
                            primitives.append((lyr, rgb, border, pb, False))
                            layers_dict[lyr]['count'] += 1
                    except Exception:
                        pass
                continue

            if dt == 'INSERT' and depth < MAX_INSERT_DEPTH:
                bname = str(getattr(e.dxf, 'name', '') or '')
                # نصوص الـ ATTRIB المرفقة بالبلوك
                try:
                    attribs = list(getattr(e, 'attribs', ()) or ())
                except Exception:
                    attribs = []
                if attribs:
                    collect_entities(attribs, layers_dict, primitives, instances, texts, viewports,
                                     is_paperspace=False, depth=depth + 1, parent_layer=lyr, parent_rgb=rgb, parent_aff=parent_aff)

                # دعم MINSERT (شبكة صفوف وأعمدة من البلوكات)
                rc = int(getattr(e.dxf, 'row_count', 1) or 1)
                cc = int(getattr(e.dxf, 'column_count', 1) or 1)
                if rc > 1 or cc > 1:
                    try:
                        grid_ins = list(e.multi_insert())
                    except Exception:
                        grid_ins = [e]
                else:
                    grid_ins = [e]

                is_leaf = is_leaf_symbol_block(bname)
                bdef = get_leaf_block_def(bname) if is_leaf else None

                for gi in grid_ins:
                    try:
                        this_aff = _matrix44_to_affine6(gi.matrix44())
                    except Exception:
                        continue
                    world_aff = _compose_affine6(parent_aff, this_aff) if parent_aff is not None else this_aff

                    if is_leaf:
                        if bdef is not None and bdef.bbox is not None:
                            bx0, by0, bx1, by1 = bdef.bbox
                            corners = np.array([[bx0, by0], [bx1, by0], [bx1, by1], [bx0, by1]], dtype=np.float64)
                            wc = _apply_affine6(corners, world_aff)
                            if np.all(np.isfinite(wc)):
                                wbb = (float(wc[:, 0].min()), float(wc[:, 1].min()), float(wc[:, 0].max()), float(wc[:, 1].max()))
                                instances.append((lyr, rgb, bname, world_aff, wbb))
                                for s_lyr, *_ in bdef.items:
                                    eff_l = lyr if s_lyr == '0' else s_lyr
                                    ensure_layer(layers_dict, eff_l)
                                    layers_dict[eff_l]['count'] += 1
                                for bt_item in bdef.texts:
                                    eff_l = lyr if bt_item[5] == '0' else bt_item[5]
                                    ensure_layer(layers_dict, eff_l)
                                    layers_dict[eff_l]['count'] += 1
                        continue

                    # بلوك حاوٍ (مثل Bound XREF أو بلوك مفرّد): يُفكّ عبر الكاش الخام دون إعادة تحليل كيانات DXF
                    if bname in doc.blocks:
                        emit_cached_container_block(bname, layers_dict, primitives, instances, texts,
                                                    depth + 1, lyr, rgb, world_aff)
                continue

            if (dt in ('DIMENSION', 'LEADER', 'MLEADER', 'ACAD_TABLE', 'MLINE') or
                    (dt == 'POLYLINE' and (getattr(e, 'is_poly_face_mesh', False) or getattr(e, 'is_polygon_mesh', False)))) and depth < MAX_INSERT_DEPTH:
                try:
                    subs = list(e.virtual_entities())
                except Exception:
                    subs = []
                if subs:
                    collect_entities(subs, layers_dict, primitives, instances, texts, viewports,
                                     is_paperspace=False, depth=depth + 1, parent_layer=lyr, parent_rgb=rgb, parent_aff=parent_aff)
                    continue

            if dt in ('TEXT', 'MTEXT', 'ATTRIB'):
                ts = _extract_text_spec(e)
                if ts:
                    tx, ty, th, rot, clean = ts
                    if parent_aff is not None:
                        pt = _apply_affine6(np.array([[tx, ty]], dtype=np.float64), parent_aff)
                        tx, ty = float(pt[0, 0]), float(pt[0, 1])
                        sc, arot = _affine_scale_and_rot(parent_aff)
                        th *= sc
                        rot += arot
                    if math.isfinite(tx) and math.isfinite(ty):
                        texts.append((tx, ty, max(0.01, th), clean, lyr, rgb, rot))
                        layers_dict[lyr]['count'] += 1
                continue

            is_solid = (dt == 'HATCH' and bool(getattr(e.dxf, 'solid_fill', 0))) or dt in ('SOLID', 'TRACE')
            for arr in _extract_entity_paths_2d(e, ezpath):
                if parent_aff is not None:
                    arr = _apply_affine6(arr, parent_aff)
                if len(arr) >= 2 and np.all(np.isfinite(arr)):
                    bb = _fast_bbox_2d(arr)
                    primitives.append((lyr, rgb, arr, bb, is_solid))
                    layers_dict[lyr]['count'] += 1

    layouts = {}
    layout_order = []
    all_layers = {}

    raw_names = [ly.name for ly in doc.layouts]
    if include_paperspace:
        ordered_names = (['Model'] if 'Model' in raw_names else []) + sorted(n for n in raw_names if n != 'Model')
    else:
        ordered_names = ['Model'] if 'Model' in raw_names else (raw_names[:1] if raw_names else [])

    for lname in ordered_names:
        try:
            ly = doc.layouts.get(lname)
        except Exception:
            continue
        is_ps = (lname != 'Model')
        # في Model نحتفظ بكل طبقات المستند المعرّفة (بما فيها المطفأة والمجمدة) حتى لا تختفي أي طبقة من لوحة الطبقات
        layers_dict = {k: dict(v) for k, v in base_layers.items()} if not is_ps else {}
        primitives = []
        instances = []
        texts = []
        viewports = []
        collect_entities(ly, layers_dict, primitives, instances, texts, viewports, is_paperspace=is_ps)

        if is_ps and not primitives and not instances and not texts and not viewports:
            continue

        if is_ps:
            active_layers_dict = {k: v for k, v in layers_dict.items() if v['count'] > 0}
            if not active_layers_dict and layers_dict:
                active_layers_dict = {'0': layers_dict.get('0', {'name': '0', 'color': (255, 255, 255), 'on': True, 'off': False, 'frozen': False, 'count': 0})}
        else:
            active_layers_dict = layers_dict
            if not active_layers_dict:
                active_layers_dict = {'0': {'name': '0', 'color': (255, 255, 255), 'on': True, 'off': False, 'frozen': False, 'count': 0}}

        inst_ent_sum = sum(len(block_defs[ins[2]].items) if block_defs.get(ins[2]) else 1 for ins in instances)
        total_ents = len(primitives) + inst_ent_sum + len(texts)

        ldata = CadLayoutData(
            name=lname,
            layers=active_layers_dict,
            primitives=primitives,
            instances=instances,
            texts=texts,
            viewports=viewports,
            extents=(-100.0, -100.0, 100.0, 100.0),
            total_entities=total_ents,
        )
        # ضغط الكيانات فورًا في مصفوفات NumPy متجاورة لتحرير ملايين كائنات بايثون قبل حساب الحدود والانتقال للتخطيط التالي
        _finalize_layout(ldata, block_defs, model_layout=None)
        del primitives
        vis_names = {k for k, v in active_layers_dict.items() if v.get('on', True)}
        has_vis_ents = any(active_layers_dict[k]['count'] > 0 for k in vis_names if k in active_layers_dict)
        ldata.extents = compute_visible_extents(ldata, vis_names if has_vis_ents else None, _use_shortcut=False)
        layouts[lname] = ldata
        layout_order.append(lname)
        for k, v in active_layers_dict.items():
            if k not in all_layers:
                all_layers[k] = dict(v)
            else:
                all_layers[k]['count'] += v['count']

    if not layout_order:
        layouts['Model'] = CadLayoutData(name='Model')
        layout_order = ['Model']
        _finalize_layout(layouts['Model'], block_defs, model_layout=None)

    clean_block_defs = {k: v for k, v in block_defs.items() if v is not None}
    # تحرير شجرة ezdxf والكاش الخام بالكامل من الرام قبل حفظ الكاش الثنائي على القرص
    raw_block_cache.clear()
    total_cost_memo.clear()
    block_defs.clear()
    doc = None
    gc.collect()

    cad_doc = CadDocument(
        path=str(p),
        source_kind=source_kind,
        converter_kind=converter_kind,
        layouts=layouts,
        layout_order=layout_order,
        layers=all_layers,
        block_defs=clean_block_defs,
    )

    model_ly = cad_doc.layouts.get('Model')
    for lname, ldata in cad_doc.layouts.items():
        if lname != 'Model' and ldata.viewports and model_ly is not None:
            # دمج طبقات Model الظاهرة عبر نوافذ Viewport داخل قائمة طبقات تخطيط الورقة ليتمكن المستخدم من إظهارها/إخفائها
            all_vp_frozen = set.intersection(*(set(vp.get('frozen_layers') or ()) for vp in ldata.viewports)) if ldata.viewports else set()
            merged_added = False
            for mk, mv in model_ly.layers.items():
                if mk not in ldata.layers:
                    entry = dict(mv)
                    if mk in all_vp_frozen:
                        entry['on'] = False
                        entry['frozen'] = True
                    ldata.layers[mk] = entry
                    merged_added = True
                else:
                    ldata.layers[mk]['count'] += mv.get('count', 0)
            if merged_added:
                _finalize_layout(ldata, clean_block_defs, model_layout=model_ly)
        ldata._block_defs_ref = clean_block_defs
        ldata._model_layout_ref = (model_ly if lname != 'Model' else None)

    # حفظ كاش ثنائي سريع للملفات المتوسطة والضخمة لتسريع الفتح التالي إلى جزء من الثانية (كتابة ذرية آمنة)
    if cache_file:
        tmp_pkl = cache_file.with_name(f'{cache_file.name}.part.{os.getpid()}.{threading.get_ident()}.pkl')
        try:
            if p.stat().st_size > 250_000:
                with tmp_pkl.open('wb') as fh:
                    pickle.dump(cad_doc, fh, protocol=pickle.HIGHEST_PROTOCOL)
                os.replace(tmp_pkl, cache_file)
        except Exception:
            try:
                tmp_pkl.unlink(missing_ok=True)
            except OSError:
                pass

    return cad_doc


# ---------------------------------------------------------------------------
# الرسم السريع للمشهد (Vectorized Viewport Rendering) وأدوات القياس والتصدير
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
    r, g, b = int(rgb[0]), int(rgb[1]), int(rgb[2])
    luma = 0.299 * r + 0.587 * g + 0.114 * b
    if bg_mode == 'light':
        if luma > 215:
            # الأصفر الفاتح على خلفية بيضاء يتحول لذهبي داكن مقروء، والأبيض يتحول لأسود فحمي
            if r > 200 and g > 200 and b < 90:
                return (168, 122, 0)
            return (24, 28, 34)
    else:
        if luma < 38:
            if b > 170 and r < 60 and g < 60:
                return (68, 136, 255)
            return (235, 240, 245)
    return (r, g, b)


def _adapt_colors_array(rgbs_u8, bg_mode='dark', monochrome=False):
    if len(rgbs_u8) == 0:
        return rgbs_u8
    out = rgbs_u8.copy()
    if monochrome:
        out[:] = (20, 24, 30) if bg_mode == 'light' else (240, 246, 250)
        return out
    r = out[:, 0].astype(np.float32)
    g = out[:, 1].astype(np.float32)
    b = out[:, 2].astype(np.float32)
    luma = 0.299 * r + 0.587 * g + 0.114 * b
    if bg_mode == 'light':
        hi = luma > 215.0
        yel = hi & (r > 200) & (g > 200) & (b < 90)
        white_ish = hi & ~yel
        out[yel] = (168, 122, 0)
        out[white_ish] = (24, 28, 34)
    else:
        lo = luma < 38.0
        deep_blue = lo & (b > 170) & (r < 60) & (g < 60)
        dark_ish = lo & ~deep_blue
        out[deep_blue] = (68, 136, 255)
        out[dark_ish] = (235, 240, 245)
    return out


def fit_zoom_and_center(extents, width, height, padding=0.90):
    minx, miny, maxx, maxy = extents
    span_x = max(1e-6, maxx - minx)
    span_y = max(1e-6, maxy - miny)
    zoom = min((max(40, width) * padding) / span_x, (max(40, height) * padding) / span_y)
    cx = (minx + maxx) / 2.0
    cy = (miny + maxy) / 2.0
    return (cx, cy), max(1e-9, float(zoom))


def _compute_extents_from_boxes(boxes_arr, weights_arr):
    if len(boxes_arr) == 0:
        return (-100.0, -100.0, 100.0, 100.0)
    arr = np.asarray(boxes_arr, dtype=np.float64)
    if len(arr) >= 20:
        w = np.asarray(weights_arr, dtype=np.float64)
        cx = (arr[:, 0] + arr[:, 2]) * 0.5
        cy = (arr[:, 1] + arr[:, 3]) * 0.5

        order_x = np.argsort(cx)
        cum_x = np.cumsum(w[order_x])
        total_w = cum_x[-1]
        med_x = cx[order_x[np.searchsorted(cum_x, total_w * 0.5)]]
        q02_x = arr[order_x[np.searchsorted(cum_x, total_w * 0.02)], 0]
        q98_x = arr[order_x[np.searchsorted(cum_x, total_w * 0.98)], 2]

        order_y = np.argsort(cy)
        cum_y = np.cumsum(w[order_y])
        med_y = cy[order_y[np.searchsorted(cum_y, total_w * 0.5)]]
        q02_y = arr[order_y[np.searchsorted(cum_y, total_w * 0.02)], 1]
        q98_y = arr[order_y[np.searchsorted(cum_y, total_w * 0.98)], 3]

        core_span = max(10.0, max(q98_x - q02_x, q98_y - q02_y))
        raw_span = max(float(arr[:, 2].max() - arr[:, 0].min()), float(arr[:, 3].max() - arr[:, 1].min()))

        if raw_span > core_span * 6.0:
            margin = core_span * 2.5
            keep = (
                (arr[:, 2] >= min(q02_x, med_x) - margin)
                & (arr[:, 0] <= max(q98_x, med_x) + margin)
                & (arr[:, 3] >= min(q02_y, med_y) - margin)
                & (arr[:, 1] <= max(q98_y, med_y) + margin)
            )
            if np.any(keep):
                arr = arr[keep]

    minx = float(arr[:, 0].min())
    miny = float(arr[:, 1].min())
    maxx = float(arr[:, 2].max())
    maxy = float(arr[:, 3].max())
    if maxx - minx < 1e-6:
        minx -= 5.0
        maxx += 5.0
    if maxy - miny < 1e-6:
        miny -= 5.0
        maxy += 5.0
    return (minx, miny, maxx, maxy)


def _instances_vis_mask(layout_data, vis_mask):
    """قناع ظهور البلوكات الرمزية بدعم كامل للبلوكات متعددة الطبقات (يظهر البلوك إذا ظهرت أي طبقة من عناصره)."""
    eff_lids = layout_data._inst_eff_lids
    n = len(eff_lids)
    if n == 0:
        return np.zeros((0,), dtype=bool)
    multi = getattr(layout_data, '_inst_multi_lids', None)
    if not multi:
        return vis_mask[eff_lids]
    out = np.zeros((n,), dtype=bool)
    single_sel = eff_lids >= 0
    if np.any(single_sel):
        out[single_sel] = vis_mask[eff_lids[single_sel]]
    for idx_i, lids_tuple in multi.items():
        if idx_i < n:
            for lid in lids_tuple:
                if vis_mask[lid]:
                    out[idx_i] = True
                    break
    return out


def compute_visible_extents(layout_data, visible_layers=None, _use_shortcut=True):
    """يحسب حدود العناصر الظاهرة حاليًا حسب الطبقات المفعّلة عبر NumPy بدون تخصيص قوائم ضخمة."""
    if layout_data is None:
        return (-100.0, -100.0, 100.0, 100.0)
    if _use_shortcut:
        if visible_layers is None:
            return layout_data.extents
        default_on = {k for k, v in layout_data.layers.items() if v.get('on', True)} or set(layout_data.layers.keys())
        if visible_layers == default_on or not visible_layers:
            return layout_data.extents
    if layout_data._prim_bboxes is None:
        _finalize_layout(layout_data, layout_data._block_defs_ref or {})

    if visible_layers is None:
        vis_mask = np.ones((max(1, len(layout_data._layer_names)),), dtype=bool)
    else:
        vis_mask = np.array([n in visible_layers for n in layout_data._layer_names], dtype=bool)
    if len(vis_mask) == 0:
        return layout_data.extents

    box_parts = []
    w_parts = []
    p_bb = layout_data._prim_bboxes
    if len(p_bb) > 0:
        pmask = vis_mask[layout_data._prim_lids]
        if np.any(pmask):
            sel_p = p_bb[pmask]
            box_parts.append(sel_p)
            w_parts.append(np.ones((len(sel_p),), dtype=np.float64))

    i_bb = layout_data._inst_bboxes
    if len(i_bb) > 0:
        imask = _instances_vis_mask(layout_data, vis_mask)
        if np.any(imask):
            sel_i = i_bb[imask]
            box_parts.append(sel_i)
            w_parts.append(np.full((len(sel_i),), 3.0, dtype=np.float64))

    if not box_parts and layout_data._text_xy is not None and len(layout_data._text_xy) > 0:
        tmask = vis_mask[layout_data._text_lids]
        if np.any(tmask):
            txy = layout_data._text_xy[tmask]
            tth = layout_data._text_th[tmask]
            tbb = np.column_stack((txy[:, 0], txy[:, 1], txy[:, 0] + tth * 2.0, txy[:, 1] + tth))
            box_parts.append(tbb)
            w_parts.append(np.ones((len(tbb),), dtype=np.float64))

    if not box_parts:
        return layout_data.extents
    all_boxes = np.vstack(box_parts) if len(box_parts) > 1 else box_parts[0]
    all_weights = np.concatenate(w_parts) if len(w_parts) > 1 else w_parts[0]
    return _compute_extents_from_boxes(all_boxes, all_weights)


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
    fast_lod=False,
    _allow_viewports=True,
    cancel_check=None,
):
    """يرسم الجزء الظاهر من اللوحة بدقة وسرعة عالية عبر فرز NumPy ودعم البلوكات والـ Viewports."""
    w = max(64, int(width))
    h = max(64, int(height))
    bg_rgb = BG_MODES.get(bg_mode, BG_MODES['dark'])
    if layout_data is None:
        return Image.new('RGB', (w, h), bg_rgb)

    if layout_data._prim_bboxes is None:
        _finalize_layout(layout_data, layout_data._block_defs_ref or {})

    cx, cy = float(view_center[0]), float(view_center[1])
    z = max(1e-9, float(zoom))
    hw = w / 2.0
    hh = h / 2.0

    v_minx = cx - hw / z
    v_maxx = cx + hw / z
    v_miny = cy - hh / z
    v_maxy = cy + hh / z

    # مصفوفة قناع الطبقات المفعّلة
    n_layers = len(layout_data._layer_names)
    if visible_layers is None:
        vis_mask = np.ones((max(1, n_layers),), dtype=bool)
    else:
        vis_mask = np.array([name in visible_layers for name in layout_data._layer_names], dtype=bool)
        if len(vis_mask) == 0:
            vis_mask = np.zeros((1,), dtype=bool)

    canvas_np = np.empty((h, w, 3), dtype=np.uint8)
    canvas_np[:] = bg_rgb

    # 1) رسم نوافذ Paper Space Viewports (Model Space المضمنة داخل الخرطوشة) أولًا إن وجدت
    if _allow_viewports and layout_data.viewports and layout_data._model_layout_ref is not None:
        model_ly = layout_data._model_layout_ref
        base_im_vp = Image.fromarray(canvas_np, 'RGB')
        pasted_any = False
        for vp in layout_data.viewports:
            px0, py0, px1, py1 = vp['paper_bbox']
            if px1 < v_minx or px0 > v_maxx or py1 < v_miny or py0 > v_maxy:
                continue
            sx0 = int(round((px0 - cx) * z + hw))
            sx1 = int(round((px1 - cx) * z + hw))
            sy0 = int(round(hh - (py1 - cy) * z))
            sy1 = int(round(hh - (py0 - cy) * z))
            cx0, cy0 = max(0, sx0), max(0, sy0)
            cx1, cy1 = min(w, sx1), min(h, sy1)
            vw, vh = cx1 - cx0, cy1 - cy0
            if vw < 8 or vh < 8 or (sx1 - sx0) < 8 or (sy1 - sy0) < 8:
                continue
            mx0, my0, mx1, my1 = vp['model_bbox']
            m_scale = min((sx1 - sx0) / max(1e-6, mx1 - mx0), (sy1 - sy0) / max(1e-6, my1 - my0))
            # مركز الجزء الظاهر من نافذة الـ Viewport بعد القصّ على حدود الشاشة
            sub_center_sx = (cx0 + cx1) * 0.5
            sub_center_sy = (cy0 + cy1) * 0.5
            vp_center_sx = (sx0 + sx1) * 0.5
            vp_center_sy = (sy0 + sy1) * 0.5
            mcx = (mx0 + mx1) * 0.5 + (sub_center_sx - vp_center_sx) / m_scale
            mcy = (my0 + my1) * 0.5 - (sub_center_sy - vp_center_sy) / m_scale
            frozen = vp.get('frozen_layers') or frozenset()
            if visible_layers is not None:
                m_vis = {k for k in model_ly.layers if k in visible_layers and k not in frozen}
            else:
                m_vis = {k for k, v in model_ly.layers.items() if v.get('on', True) and k not in frozen}
            sub_im = render_cad_viewport(
                model_ly, vw, vh, (mcx, mcy), m_scale,
                visible_layers=m_vis, bg_mode=bg_mode, monochrome=monochrome,
                show_text=show_text, fast_lod=fast_lod, _allow_viewports=False,
                cancel_check=cancel_check,
            )
            if sub_im is None:
                return None
            base_im_vp.paste(sub_im, (cx0, cy0))
            pasted_any = True
        if pasted_any:
            canvas_np = np.array(base_im_vp, dtype=np.uint8)

    # 2) فرز الكيانات المباشرة (Primitives) عبر NumPy في جزء من المللي ثانية
    p_bb = layout_data._prim_bboxes
    draw_line_indices = ()
    draw_solid_indices = ()
    if len(p_bb) > 0:
        pmask = (
            vis_mask[layout_data._prim_lids]
            & (p_bb[:, 2] >= v_minx) & (p_bb[:, 0] <= v_maxx)
            & (p_bb[:, 3] >= v_miny) & (p_bb[:, 1] <= v_maxy)
        )
        vis_idx = np.nonzero(pmask)[0]
        if len(vis_idx) > 0:
            vbb = p_bb[vis_idx]
            span_px = np.maximum(vbb[:, 2] - vbb[:, 0], vbb[:, 3] - vbb[:, 1]) * z
            sub_thr = 1.4 if fast_lod else 0.9
            sub_sel = span_px < sub_thr
            if np.any(sub_sel):
                sub_idx = vis_idx[sub_sel]
                sbb = p_bb[sub_idx]
                mx = (((sbb[:, 0] + sbb[:, 2]) * 0.5 - cx) * z + hw).astype(np.int32)
                my = (hh - ((sbb[:, 1] + sbb[:, 3]) * 0.5 - cy) * z).astype(np.int32)
                inb = (mx >= 0) & (mx < w) & (my >= 0) & (my < h)
                if np.any(inb):
                    cols = _adapt_colors_array(layout_data._prim_rgbs[sub_idx[inb]], bg_mode, monochrome)
                    canvas_np[my[inb], mx[inb]] = cols
            big_mask = ~sub_sel
            big_idx = vis_idx[big_mask]
            if len(big_idx) > 0:
                big_spans = span_px[big_mask]
                sol_flags = layout_data._prim_solid[big_idx]
                if np.any(sol_flags):
                    draw_solid_indices = big_idx[sol_flags & (big_spans >= 2.0)]
                draw_line_indices = (big_idx, big_spans)

    # 3) فرز البلوكات الرمزية المتكررة (Instances) مع مستوى تفاصيل ذكي (LOD)
    i_bb = layout_data._inst_bboxes
    full_inst_indices = ()
    if len(i_bb) > 0:
        imask = (
            _instances_vis_mask(layout_data, vis_mask)
            & (i_bb[:, 2] >= v_minx) & (i_bb[:, 0] <= v_maxx)
            & (i_bb[:, 3] >= v_miny) & (i_bb[:, 1] <= v_maxy)
        )
        ivis_idx = np.nonzero(imask)[0]
        if len(ivis_idx) > 0:
            ivbb = i_bb[ivis_idx]
            ispan_px = np.maximum(ivbb[:, 2] - ivbb[:, 0], ivbb[:, 3] - ivbb[:, 1]) * z
            inst_thr = 5.5 if fast_lod else 3.2
            small_sel = ispan_px < inst_thr
            if np.any(small_sel):
                s_idx = ivis_idx[small_sel]
                sbb = i_bb[s_idx]
                mx = (((sbb[:, 0] + sbb[:, 2]) * 0.5 - cx) * z + hw).astype(np.int32)
                my = (hh - ((sbb[:, 1] + sbb[:, 3]) * 0.5 - cy) * z).astype(np.int32)
                inb = (mx >= 0) & (mx < w - 1) & (my >= 0) & (my < h - 1)
                if np.any(inb):
                    cols = _adapt_colors_array(layout_data._inst_rgbs[s_idx[inb]], bg_mode, monochrome)
                    mx_ok, my_ok = mx[inb], my[inb]
                    canvas_np[my_ok, mx_ok] = cols
                    # نقطة بحجم 2×2 عندما يكون الرمز بين 1.3 و3 بكسل لتوضيح شجيرات اللاندسكيب
                    med = ispan_px[small_sel][inb] >= 1.25
                    if np.any(med):
                        m2x, m2y, c2 = mx_ok[med], my_ok[med], cols[med]
                        canvas_np[m2y, m2x + 1] = c2
                        canvas_np[m2y + 1, m2x] = c2
                        canvas_np[m2y + 1, m2x + 1] = c2
            full_inst_indices = ivis_idx[~small_sel]

    if cancel_check and cancel_check():
        return None

    im = Image.fromarray(canvas_np, 'RGB')
    del canvas_np

    # 4) رسم المساحات المسمطة (Solid Fills) بشفافية خفيفة تحت الخطوط
    p_verts = layout_data._prim_verts
    p_offsets = layout_data._prim_offsets
    p_rgbs = layout_data._prim_rgbs
    prims = layout_data.primitives
    if len(draw_solid_indices) > 0:
        im_rgba = im.convert('RGBA')
        fill_ov = Image.new('RGBA', (w, h), (0, 0, 0, 0))
        df = ImageDraw.Draw(fill_ov)
        sol_cols = _adapt_colors_array(p_rgbs[draw_solid_indices], bg_mode, monochrome).tolist()
        for k_i, idx in enumerate(draw_solid_indices.tolist()):
            if cancel_check and (k_i & 511) == 0 and cancel_check():
                return None
            if p_verts is not None and p_offsets is not None:
                arr = p_verts[int(p_offsets[idx]):int(p_offsets[idx + 1])]
            else:
                arr = prims[idx][2]
            if len(arr) < 3:
                continue
            col = sol_cols[k_i]
            sx = (arr[:, 0] - cx) * z + hw
            sy = hh - (arr[:, 1] - cy) * z
            df.polygon(list(zip(sx.tolist(), sy.tolist())), fill=(col[0], col[1], col[2], 95))
        im = Image.alpha_composite(im_rgba, fill_ov).convert('RGB')
        del im_rgba, fill_ov

    d = ImageDraw.Draw(im)

    # 5) رسم الخطوط والأقواس والمنحنيات الظاهرة مع مسار NumPy متجهي للخطوط الثنائية بدون تخصيص كائنات لكل خط
    if draw_line_indices:
        line_idx_arr, line_spans = draw_line_indices
        decimate_thr = 7.0 if fast_lod else 4.0
        adapted_cols = _adapt_colors_array(p_rgbs[line_idx_arr], bg_mode, monochrome)

        if p_verts is not None and p_offsets is not None:
            lens = p_offsets[line_idx_arr + 1] - p_offsets[line_idx_arr]
            seg_mask = (lens == 2)
            if np.any(seg_mask):
                seg_ids = line_idx_arr[seg_mask]
                starts = p_offsets[seg_ids]
                p0 = p_verts[starts]
                p1 = p_verts[starts + 1]
                coords = np.empty((len(seg_ids), 4), dtype=np.float64)
                coords[:, 0] = (p0[:, 0] - cx) * z + hw
                coords[:, 1] = hh - (p0[:, 1] - cy) * z
                coords[:, 2] = (p1[:, 0] - cx) * z + hw
                coords[:, 3] = hh - (p1[:, 1] - cy) * z
                seg_cols = adapted_cols[seg_mask].tolist()
                for k_i, (xy, col) in enumerate(zip(coords.tolist(), seg_cols)):
                    if cancel_check and (k_i & 4095) == 0 and cancel_check():
                        return None
                    d.line(xy, fill=(col[0], col[1], col[2]), width=1)
                del coords, p0, p1

            poly_mask = ~seg_mask
            if np.any(poly_mask):
                poly_ids = line_idx_arr[poly_mask]
                poly_spans = line_spans[poly_mask]
                poly_cols = adapted_cols[poly_mask].tolist()
                for k_i, (idx, sp_px, col) in enumerate(zip(poly_ids.tolist(), poly_spans.tolist(), poly_cols)):
                    if cancel_check and (k_i & 2047) == 0 and cancel_check():
                        return None
                    arr = p_verts[int(p_offsets[idx]):int(p_offsets[idx + 1])]
                    if sp_px < decimate_thr and len(arr) > 4:
                        arr = arr[::max(1, len(arr) // 3)]
                    buf = np.empty((len(arr), 2), dtype=np.float64)
                    buf[:, 0] = (arr[:, 0] - cx) * z + hw
                    buf[:, 1] = hh - (arr[:, 1] - cy) * z
                    d.line(buf.ravel().tolist(), fill=(col[0], col[1], col[2]), width=1)
        else:
            for k_i, (idx, sp_px, col) in enumerate(zip(line_idx_arr.tolist(), line_spans.tolist(), adapted_cols.tolist())):
                if cancel_check and (k_i & 2047) == 0 and cancel_check():
                    return None
                arr = prims[idx][2]
                if sp_px < decimate_thr and len(arr) > 4:
                    arr = arr[::max(1, len(arr) // 3)]
                buf = np.empty((len(arr), 2), dtype=np.float64)
                buf[:, 0] = (arr[:, 0] - cx) * z + hw
                buf[:, 1] = hh - (arr[:, 1] - cy) * z
                d.line(buf.ravel().tolist(), fill=(col[0], col[1], col[2]), width=1)

    # 6) رسم البلوكات المكبّرة مع اختيار مستوى التفاصيل المناسب (LOD للأحجام 3..42px، كامل التفاصيل لـ >42px)
    inst_texts_to_draw = []
    if len(full_inst_indices) > 0:
        bdefs = layout_data._block_defs_ref
        insts = layout_data.instances
        ibb_full = i_bb[full_inst_indices]
        full_spans = np.maximum(ibb_full[:, 2] - ibb_full[:, 0], ibb_full[:, 3] - ibb_full[:, 1]) * z
        lod_switch_px = 64.0 if fast_lod else 42.0
        col_cache = {}
        inst_solid_polys = []
        for k_i, (idx, sp_px) in enumerate(zip(full_inst_indices.tolist(), full_spans.tolist())):
            if cancel_check and (k_i & 511) == 0 and cancel_check():
                return None
            ins_lyr, ins_rgb, bname, aff, _wbb = insts[idx]
            bdef = bdefs.get(bname)
            if bdef is None:
                continue
            use_lod = bool(sp_px < lod_switch_px and bdef.lod_items)
            use_items = bdef.lod_items if use_lod else bdef.items
            m00, m01, m10, m11, atx, aty = aff

            # قصّ سريع لكيانات البلوكات الضخمة في إحداثيات البلوك المحلية قبل الرسم (يمنع رسم ملايين العناصر خارج الشاشة)
            iter_items = use_items
            if len(use_items) > 32:
                bb_attr = '_lod_bboxes' if use_lod else '_items_bboxes'
                l_bbs = getattr(bdef, bb_attr, None)
                if l_bbs is None or len(l_bbs) != len(use_items):
                    l_bbs = np.empty((len(use_items), 4), dtype=np.float64)
                    for bi, it in enumerate(use_items):
                        sa = it[3]
                        l_bbs[bi, 0] = float(sa[:, 0].min())
                        l_bbs[bi, 1] = float(sa[:, 1].min())
                        l_bbs[bi, 2] = float(sa[:, 0].max())
                        l_bbs[bi, 3] = float(sa[:, 1].max())
                    setattr(bdef, bb_attr, l_bbs)
                det = m00 * m11 - m01 * m10
                if abs(det) > 1e-18:
                    inv_det = 1.0 / det
                    # التحويل العكسي لزوايا الشاشة الأربع إلى الفضاء المحلي للبلوك
                    dx0, dx1 = v_minx - atx, v_maxx - atx
                    dy0, dy1 = v_miny - aty, v_maxy - aty
                    lx0 = (dx0 * m11 - dy0 * m10) * inv_det
                    ly0 = (-dx0 * m01 + dy0 * m00) * inv_det
                    lx1 = (dx1 * m11 - dy0 * m10) * inv_det
                    ly1 = (-dx1 * m01 + dy0 * m00) * inv_det
                    lx2 = (dx0 * m11 - dy1 * m10) * inv_det
                    ly2 = (-dx0 * m01 + dy1 * m00) * inv_det
                    lx3 = (dx1 * m11 - dy1 * m10) * inv_det
                    ly3 = (-dx1 * m01 + dy1 * m00) * inv_det
                    l_minx = min(lx0, lx1, lx2, lx3)
                    l_maxx = max(lx0, lx1, lx2, lx3)
                    l_miny = min(ly0, ly1, ly2, ly3)
                    l_maxy = max(ly0, ly1, ly2, ly3)
                    sc_inst = max(math.hypot(m00, m01), math.hypot(m10, m11), 1e-9)
                    min_local_span = (0.9 if fast_lod else 0.55) / (sc_inst * z)
                    lmask = (
                        (l_bbs[:, 2] >= l_minx) & (l_bbs[:, 0] <= l_maxx)
                        & (l_bbs[:, 3] >= l_miny) & (l_bbs[:, 1] <= l_maxy)
                        & (np.maximum(l_bbs[:, 2] - l_bbs[:, 0], l_bbs[:, 3] - l_bbs[:, 1]) >= min_local_span)
                    )
                    vis_sub_idx = np.nonzero(lmask)[0]
                    if fast_lod and len(vis_sub_idx) > 25000:
                        step = max(2, len(vis_sub_idx) // 25000)
                        vis_sub_idx = vis_sub_idx[::step]
                    iter_items = [use_items[si] for si in vis_sub_idx.tolist()]

            for s_lyr, s_cm, s_rgb, s_arr, s_sol in iter_items:
                eff_l = ins_lyr if s_lyr == '0' else s_lyr
                if visible_layers is not None and eff_l not in visible_layers:
                    continue
                ck = (s_cm, s_rgb, eff_l, ins_rgb)
                col = col_cache.get(ck)
                if col is None:
                    col_raw = _resolve_color(s_cm, s_rgb, eff_l, layout_data.layers, parent_rgb=ins_rgb)
                    col = _adapt_color(col_raw, bg_mode=bg_mode, monochrome=monochrome)
                    col_cache[ck] = col
                x = s_arr[:, 0]
                y = s_arr[:, 1]
                buf = np.empty((len(s_arr), 2), dtype=np.float64)
                buf[:, 0] = ((x * m00 + y * m10 + atx) - cx) * z + hw
                buf[:, 1] = hh - ((x * m01 + y * m11 + aty) - cy) * z
                if s_sol and len(buf) >= 3:
                    inst_solid_polys.append((list(zip(buf[:, 0].tolist(), buf[:, 1].tolist())), col))
                d.line(buf.ravel().tolist(), fill=col, width=1)
            if show_text and bdef.texts and sp_px >= 14.0:
                sc, arot = _affine_scale_and_rot(aff)
                for tx, ty, th, rot, clean, t_lyr, t_cm, t_rgb in bdef.texts:
                    eff_l = ins_lyr if t_lyr == '0' else t_lyr
                    if visible_layers is not None and eff_l not in visible_layers:
                        continue
                    w_th = th * sc
                    if w_th * z < 6.0:
                        continue
                    wtx = tx * m00 + ty * m10 + atx
                    wty = tx * m01 + ty * m11 + aty
                    col_raw = _resolve_color(t_cm, t_rgb, eff_l, layout_data.layers, parent_rgb=ins_rgb)
                    inst_texts_to_draw.append((float(wtx), float(wty), w_th, clean, eff_l, col_raw, rot + arot))
        if inst_solid_polys:
            im_rgba = im.convert('RGBA')
            fill_ov = Image.new('RGBA', (w, h), (0, 0, 0, 0))
            df = ImageDraw.Draw(fill_ov)
            for poly_pts, col in inst_solid_polys:
                df.polygon(poly_pts, fill=(col[0], col[1], col[2], 95))
            im = Image.alpha_composite(im_rgba, fill_ov).convert('RGB')
            del im_rgba, fill_ov
            d = ImageDraw.Draw(im)

    # 7) رسم النصوص العربية والإنجليزية (مع فرز NumPy السريع ودعم زاوية الدوران)
    if show_text and (layout_data.texts or inst_texts_to_draw):
        font_cache = {}
        vis_texts = []
        txy = layout_data._text_xy
        if txy is not None and len(txy) > 0:
            tmask = (
                vis_mask[layout_data._text_lids]
                & (txy[:, 0] >= v_minx) & (txy[:, 0] <= v_maxx)
                & (txy[:, 1] >= v_miny) & (txy[:, 1] <= v_maxy)
                & ((layout_data._text_th * z) >= 6.0)
            )
            t_indices = np.nonzero(tmask)[0]
            if len(t_indices) > 0:
                l_texts = layout_data.texts
                vis_texts = [l_texts[i] for i in t_indices.tolist()]
        all_texts_iter = vis_texts + inst_texts_to_draw if inst_texts_to_draw else vis_texts
        for k_i, item in enumerate(all_texts_iter):
            if cancel_check and (k_i & 511) == 0 and cancel_check():
                return None
            tx, ty, th, text_val, lyr, rgb = item[:6]
            rot_deg = item[6] if len(item) > 6 else 0.0
            px_h = int(round(th * z))
            if px_h < 6:
                continue
            fsize = max(8, min(38, px_h))
            font = font_cache.get(fsize)
            if font is None:
                font = _pil_font(fsize)
                font_cache[fsize] = font
            sx = int(round((tx - cx) * z + hw))
            sy = int(round(hh - (ty - cy) * z - fsize))
            col = _adapt_color(rgb, bg_mode=bg_mode, monochrome=monochrome)
            lines = [ln.strip() for ln in str(text_val).splitlines() if ln.strip()][:6]
            if not lines:
                continue
            line_step = max(fsize + 2, int(round(fsize * 1.18)))
            if abs(rot_deg % 360.0) > 3.0:
                shown = _shape_ar(lines[0][:80])
                try:
                    tbb = font.getbbox(shown)
                    tw = max(4, tbb[2] - tbb[0] + 6)
                    th_px = max(4, tbb[3] - tbb[1] + 6)
                    txt_im = Image.new('RGBA', (tw, th_px), (0, 0, 0, 0))
                    ImageDraw.Draw(txt_im).text((2, 2 - tbb[1]), shown, fill=(col[0], col[1], col[2], 255), font=font)
                    rot_im = txt_im.rotate(rot_deg, expand=True, resample=Image.Resampling.BILINEAR)
                    im.paste(rot_im, (sx, sy), rot_im)
                    continue
                except Exception:
                    pass
            for li, ln_txt in enumerate(lines):
                d.text((sx, sy + li * line_step), _shape_ar(ln_txt[:80]), fill=col, font=font)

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
    rgb.save(str(out), 'PDF', resolution=200.0)
    return out


# ---------------------------------------------------------------------------
# تصدير فيكتوري فائق الدقة (True Vector PDF + Ultra-HD 5200px Anti-Aliased PNG)
# ---------------------------------------------------------------------------
def _emit_layout_pdf_content(
    pdf,
    ldata,
    wx0,
    wy0,
    wx1,
    wy1,
    dest_x,
    dest_y,
    dest_w,
    dest_h,
    vis_layers,
    bg_mode,
    monochrome,
    show_text,
    xobj_map,
    text_items_out,
    raster_px_scale=None,
):
    """يبني أوامر PDF الفيكتورية لمنطقة محددة من اللوحة (مع دعم Form XObjects للبلوكات بجميع تفاصيلها)."""
    from collections import defaultdict

    if ldata._prim_bboxes is None:
        _finalize_layout(ldata, ldata._block_defs_ref or {})

    wspan = max(1e-6, wx1 - wx0)
    hspan = max(1e-6, wy1 - wy0)
    scale = min(dest_w / wspan, dest_h / hspan)
    # توسيط المنطقة الهندسية داخل المستطيل الهدف
    ox = dest_x + (dest_w - wspan * scale) * 0.5
    oy = dest_y + (dest_h - hspan * scale) * 0.5

    if vis_layers is None:
        vis_set = set(ldata.layers.keys())
        vis_mask = np.ones((max(1, len(ldata._layer_names)),), dtype=bool)
    else:
        vis_set = set(vis_layers)
        vis_mask = np.array([n in vis_set for n in ldata._layer_names], dtype=bool)
        if len(vis_mask) == 0:
            vis_mask = np.zeros((1,), dtype=bool)

    chunks = [
        b'q\n',
        f'{dest_x:.2f} {dest_y:.2f} {dest_w:.2f} {dest_h:.2f} re W n\n'.encode('ascii'),
        b'1 J 1 j\n',
    ]

    # 1) نوافذ Paper Space Viewports المضمنة
    if ldata.viewports and ldata._model_layout_ref is not None:
        model_ly = ldata._model_layout_ref
        for vp in ldata.viewports:
            px0, py0, px1, py1 = vp['paper_bbox']
            if px1 < wx0 or px0 > wx1 or py1 < wy0 or py0 > wy1:
                continue
            vx = ox + (px0 - wx0) * scale
            vy = oy + (py0 - wy0) * scale
            vw = (px1 - px0) * scale
            vh = (py1 - py0) * scale
            if vw < 2.0 or vh < 2.0:
                continue
            mx0, my0, mx1, my1 = vp['model_bbox']
            frozen = vp.get('frozen_layers') or frozenset()
            if vis_layers is not None:
                m_vis = {k for k in model_ly.layers if k in vis_set and k not in frozen}
            else:
                m_vis = {k for k, v in model_ly.layers.items() if v.get('on', True) and k not in frozen}
            chunks.extend(_emit_layout_pdf_content(
                pdf, model_ly, mx0, my0, mx1, my1, vx, vy, vw, vh,
                m_vis, bg_mode, monochrome, show_text, xobj_map, text_items_out,
                raster_px_scale=raster_px_scale,
            ))

    # 2) الكيانات المباشرة (Primitives)
    p_bb = ldata._prim_bboxes
    color_lines = defaultdict(list)
    solid_fills = defaultdict(list)
    prims = ldata.primitives

    if len(p_bb) > 0:
        pmask = (
            vis_mask[ldata._prim_lids]
            & (p_bb[:, 2] >= wx0) & (p_bb[:, 0] <= wx1)
            & (p_bb[:, 3] >= wy0) & (p_bb[:, 1] <= wy1)
        )
        p_idx = np.nonzero(pmask)[0]
        if len(p_idx) > 0:
            vbb = p_bb[p_idx]
            span_pt = np.maximum(vbb[:, 2] - vbb[:, 0], vbb[:, 3] - vbb[:, 1]) * scale
            micro_thr = 0.14 if raster_px_scale is None else max(0.14, 0.55 / max(0.1, raster_px_scale))
            micro_sel = span_pt < micro_thr
            if np.any(micro_sel):
                m_idx = p_idx[micro_sel]
                mbb = p_bb[m_idx]
                mx = ox + ((mbb[:, 0] + mbb[:, 2]) * 0.5 - wx0) * scale
                my = oy + ((mbb[:, 1] + mbb[:, 3]) * 0.5 - wy0) * scale
                mcols = _adapt_colors_array(ldata._prim_rgbs[m_idx], bg_mode, monochrome)
                uniq_c, inv = np.unique(mcols, axis=0, return_inverse=True)
                tick = max(0.18, micro_thr)
                for ci, uc in enumerate(uniq_c):
                    sel = inv == ci
                    xs, ys = mx[sel], my[sel]
                    col_t = (int(uc[0]), int(uc[1]), int(uc[2]))
                    color_lines[col_t].append('\n'.join(f'{x:.2f} {y:.2f} m {x + tick:.2f} {y:.2f} l' for x, y in zip(xs.tolist(), ys.tolist())))

            for idx in p_idx[~micro_sel].tolist():
                _lyr, rgb, arr, _bb, is_sol = prims[idx]
                col = _adapt_color(rgb, bg_mode=bg_mode, monochrome=monochrome)
                px = ox + (arr[:, 0] - wx0) * scale
                py = oy + (arr[:, 1] - wy0) * scale
                coords = list(zip(px.tolist(), py.tolist()))
                x0, y0 = coords[0]
                segs = f'{x0:.2f} {y0:.2f} m ' + ' '.join(f'{x:.2f} {y:.2f} l' for x, y in coords[1:])
                if is_sol and len(coords) >= 3:
                    solid_fills[col].append(segs + ' h')
                color_lines[col].append(segs)

    # 3) البلوكات الرمزية المتكررة عبر PDF Form XObjects (بكامل تفاصيلها الهندسية!)
    xobj_calls = []
    i_bb = ldata._inst_bboxes
    if len(i_bb) > 0:
        imask = (
            _instances_vis_mask(ldata, vis_mask)
            & (i_bb[:, 2] >= wx0) & (i_bb[:, 0] <= wx1)
            & (i_bb[:, 3] >= wy0) & (i_bb[:, 1] <= wy1)
        )
        i_idx = np.nonzero(imask)[0]
        if len(i_idx) > 0:
            if raster_px_scale is not None:
                # عند التصدير لصورة PNG فقط: الرموز الأصغر من 3 بكسل في الصورة النهائية تُرسم كعلامة دقيقة لتسريع الرندر 10× دون أي فرق بصري
                ivbb = i_bb[i_idx]
                ispan_px = np.maximum(ivbb[:, 2] - ivbb[:, 0], ivbb[:, 3] - ivbb[:, 1]) * scale * raster_px_scale
                imicro = ispan_px < 3.0
                if np.any(imicro):
                    mi_idx = i_idx[imicro]
                    mibb = i_bb[mi_idx]
                    mx = ox + ((mibb[:, 0] + mibb[:, 2]) * 0.5 - wx0) * scale
                    my = oy + ((mibb[:, 1] + mibb[:, 3]) * 0.5 - wy0) * scale
                    mcols = _adapt_colors_array(ldata._inst_rgbs[mi_idx], bg_mode, monochrome)
                    uniq_c, inv = np.unique(mcols, axis=0, return_inverse=True)
                    r_pt = max(0.28, 0.85 / max(0.1, raster_px_scale))
                    for ci, uc in enumerate(uniq_c):
                        sel = inv == ci
                        xs, ys = mx[sel], my[sel]
                        col_t = (int(uc[0]), int(uc[1]), int(uc[2]))
                        color_lines[col_t].append('\n'.join(
                            f'{x - r_pt:.2f} {y:.2f} m {x + r_pt:.2f} {y:.2f} l {x:.2f} {y - r_pt:.2f} m {x:.2f} {y + r_pt:.2f} l'
                            for x, y in zip(xs.tolist(), ys.tolist())
                        ))
                i_full_idx = i_idx[~imicro]
            else:
                # في تصدير PDF الفيكتوري: 100% من البلوكات تُصدَّر بكامل خطوطها ومنحنياتها لتكبير لا نهائي!
                i_full_idx = i_idx

            bdefs = ldata._block_defs_ref
            insts = ldata.instances
            for idx in i_full_idx.tolist():
                ins_lyr, ins_rgb, bname, aff, _wbb = insts[idx]
                bdef = bdefs.get(bname)
                if bdef is None or bdef.bbox is None:
                    continue
                m00, m01, m10, m11, tx, ty = aff
                a = m00 * scale
                b = m01 * scale
                c = m10 * scale
                d = m11 * scale
                e = ox + (tx - wx0) * scale
                f = oy + (ty - wy0) * scale
                pscale = max(math.hypot(a, b), math.hypot(c, d), 1e-6)
                sbucket = int(round(math.log2(max(1e-6, pscale)) * 2))
                key = (id(ldata), bname, ins_lyr, ins_rgb, sbucket, bg_mode, monochrome)
                if key not in xobj_map:
                    b_lines = defaultdict(list)
                    b_fills = defaultdict(list)
                    for s_lyr, s_cm, s_rgb, s_arr, s_sol in bdef.items:
                        eff_l = ins_lyr if s_lyr == '0' else s_lyr
                        if eff_l not in vis_set:
                            continue
                        col = _adapt_color(_resolve_color(s_cm, s_rgb, eff_l, ldata.layers, ins_rgb), bg_mode=bg_mode, monochrome=monochrome)
                        coords = list(zip(s_arr[:, 0].tolist(), s_arr[:, 1].tolist()))
                        x0, y0 = coords[0]
                        segs = f'{x0:.4f} {y0:.4f} m ' + ' '.join(f'{x:.4f} {y:.4f} l' for x, y in coords[1:])
                        if s_sol and len(coords) >= 3:
                            b_fills[col].append(segs + ' h')
                        b_lines[col].append(segs)
                    if not b_lines and not b_fills:
                        xobj_map[key] = None
                    else:
                        lw_local = 0.40 / pscale
                        b_chunks = [f'1 J 1 j {lw_local:.6f} w\n'.encode('ascii')]
                        for col, fps in b_fills.items():
                            b_chunks.append(f'{col[0]/255:.4f} {col[1]/255:.4f} {col[2]/255:.4f} rg\n'.encode('ascii'))
                            b_chunks.append(('\n'.join(fps) + '\nf\n').encode('ascii'))
                        for col, lps in b_lines.items():
                            b_chunks.append(f'{col[0]/255:.4f} {col[1]/255:.4f} {col[2]/255:.4f} RG\n'.encode('ascii'))
                            b_chunks.append(('\n'.join(lps) + '\nS\n').encode('ascii'))
                        fxref = pdf.get_new_xref()
                        bx0, by0, bx1, by1 = bdef.bbox
                        bpad = max(1.0, (bx1 - bx0 + by1 - by0) * 0.1)
                        pdf.update_object(
                            fxref,
                            f'<< /Type /XObject /Subtype /Form /BBox [{bx0 - bpad:.4f} {by0 - bpad:.4f} {bx1 + bpad:.4f} {by1 + bpad:.4f}] >>',
                        )
                        pdf.update_stream(fxref, b''.join(b_chunks))
                        xname = f'Fm{len(xobj_map)}'
                        xobj_map[key] = (xname, fxref)

                entry = xobj_map[key]
                if entry is not None:
                    xobj_calls.append(f'q {a:.5f} {b:.5f} {c:.5f} {d:.5f} {e:.2f} {f:.2f} cm /{entry[0]} Do Q')

                if show_text and bdef.texts:
                    sc_aff, arot = _affine_scale_and_rot(aff)
                    for ltx, lty, lth, lrot, clean, t_lyr, t_cm, t_rgb in bdef.texts:
                        eff_l = ins_lyr if t_lyr == '0' else t_lyr
                        if eff_l not in vis_set:
                            continue
                        w_th = lth * sc_aff
                        if w_th * scale < 1.8:
                            continue
                        pt = _apply_affine6(np.array([[ltx, lty]], dtype=np.float64), aff)
                        wtx, wty = float(pt[0, 0]), float(pt[0, 1])
                        if wx0 <= wtx <= wx1 and wy0 <= wty <= wy1:
                            col = _adapt_color(_resolve_color(t_cm, t_rgb, eff_l, ldata.layers, ins_rgb), bg_mode=bg_mode, monochrome=monochrome)
                            sx = ox + (wtx - wx0) * scale
                            sy_pdf = oy + (wty - wy0) * scale
                            text_items_out.append((sx, sy_pdf, w_th * scale, clean, col, lrot + arot, (dest_x, dest_y, dest_w, dest_h)))

    for col, fpaths in solid_fills.items():
        chunks.append(f'{col[0]/255:.4f} {col[1]/255:.4f} {col[2]/255:.4f} rg\n'.encode('ascii'))
        for i in range(0, len(fpaths), 2000):
            chunks.append(('\n'.join(fpaths[i:i + 2000]) + '\nf\n').encode('ascii'))

    chunks.append(b'0.42 w\n')
    for col, lpaths in color_lines.items():
        chunks.append(f'{col[0]/255:.4f} {col[1]/255:.4f} {col[2]/255:.4f} RG\n'.encode('ascii'))
        for i in range(0, len(lpaths), 4000):
            chunks.append(('\n'.join(lpaths[i:i + 4000]) + '\nS\n').encode('ascii'))

    if xobj_calls:
        chunks.append(('\n'.join(xobj_calls) + '\n').encode('ascii'))

    chunks.append(b'Q\n')

    if show_text and ldata.texts:
        for item in ldata.texts:
            tx, ty, th, text_val, lyr, rgb = item[:6]
            rot_deg = item[6] if len(item) > 6 else 0.0
            if lyr not in vis_set or tx < wx0 or tx > wx1 or ty < wy0 or ty > wy1:
                continue
            fsize = th * scale
            if fsize < 1.8:
                continue
            sx = ox + (tx - wx0) * scale
            sy_pdf = oy + (ty - wy0) * scale
            col = _adapt_color(rgb, bg_mode=bg_mode, monochrome=monochrome)
            text_items_out.append((sx, sy_pdf, fsize, text_val, col, rot_deg, (dest_x, dest_y, dest_w, dest_h)))

    return chunks


def _build_cad_fitz_pdf(
    layout_data,
    target_extents,
    visible_layers=None,
    bg_mode='dark',
    monochrome=False,
    show_text=True,
    pad_ratio=0.015,
    long_side_pt=2800.0,
    raster_px_long=None,
):
    """يبني مستند fitz.Document فيكتوري كامل للمنطقة المطلوبة (سواء نافذة زوم أو اللوحة الكاملة)."""
    import fitz

    wx0, wy0, wx1, wy1 = (
        float(min(target_extents[0], target_extents[2])),
        float(min(target_extents[1], target_extents[3])),
        float(max(target_extents[0], target_extents[2])),
        float(max(target_extents[1], target_extents[3])),
    )
    wspan = max(1e-6, wx1 - wx0)
    hspan = max(1e-6, wy1 - wy0)
    if pad_ratio > 0:
        wx0 -= wspan * pad_ratio
        wx1 += wspan * pad_ratio
        wy0 -= hspan * pad_ratio
        wy1 += hspan * pad_ratio
        wspan = wx1 - wx0
        hspan = wy1 - wy0

    if wspan >= hspan:
        pw = float(long_side_pt)
        ph = max(180.0, float(long_side_pt) * (hspan / wspan))
    else:
        ph = float(long_side_pt)
        pw = max(180.0, float(long_side_pt) * (wspan / hspan))

    raster_px_scale = (float(raster_px_long) / max(pw, ph)) if raster_px_long else None

    pdf = fitz.open()
    page = pdf.new_page(width=pw, height=ph)
    bg_c = BG_MODES.get(bg_mode, BG_MODES['dark'])

    xobj_map = {}
    text_items = []
    body_chunks = _emit_layout_pdf_content(
        pdf, layout_data, wx0, wy0, wx1, wy1, 0.0, 0.0, pw, ph,
        visible_layers, bg_mode, monochrome, show_text, xobj_map, text_items,
        raster_px_scale=raster_px_scale,
    )

    header_chunk = f'q\n{bg_c[0]/255:.4f} {bg_c[1]/255:.4f} {bg_c[2]/255:.4f} rg 0 0 {pw:.2f} {ph:.2f} re f\nQ\n'.encode('ascii')
    stream_xref = pdf.get_new_xref()
    pdf.update_object(stream_xref, '<<>>')
    pdf.update_stream(stream_xref, header_chunk + b''.join(body_chunks))
    page.set_contents(stream_xref)

    valid_xobjs = [v for v in xobj_map.values() if v is not None]
    if valid_xobjs:
        xdict = ' '.join(f'/{xname} {fxref} 0 R' for xname, fxref in valid_xobjs)
        rk, rv = pdf.xref_get_key(page.xref, 'Resources')
        if rk == 'xref':
            res_xref = int(rv.split()[0])
            pdf.xref_set_key(res_xref, 'XObject', f'<< {xdict} >>')
        else:
            pdf.xref_set_key(page.xref, 'Resources/XObject', f'<< {xdict} >>')

    page.wrap_contents()

    if show_text and text_items:
        win_fonts = Path(os.environ.get('WINDIR', r'C:\Windows')) / 'Fonts'
        font_file = next((str(win_fonts / fn) for fn in ('tahoma.ttf', 'segoeui.ttf', 'arial.ttf') if (win_fonts / fn).is_file()), None)
        sh_txt = page.new_shape()
        t_cnt = 0
        for sx, sy_pdf, fsize, text_val, col, rot_deg, _clip_r in text_items:
            sy_fitz = ph - sy_pdf
            fsize_clamped = min(56.0, max(2.0, fsize))
            shown = _shape_ar(str(text_val).splitlines()[0][:90])
            if not shown:
                continue
            pt = fitz.Point(sx, sy_fitz)
            kw = {
                'fontsize': fsize_clamped,
                'fontname': 'cadf' if font_file else 'helv',
                'fontfile': font_file,
                'color': (col[0] / 255.0, col[1] / 255.0, col[2] / 255.0),
            }
            if abs(rot_deg % 360.0) > 2.0:
                kw['morph'] = (pt, fitz.Matrix(-float(rot_deg)))
            try:
                sh_txt.insert_text(pt, shown, **kw)
                t_cnt += 1
            except Exception:
                continue
        if t_cnt > 0:
            sh_txt.commit()

    return pdf


def export_cad_vector_pdf(
    layout_data,
    output_path,
    target_extents=None,
    visible_layers=None,
    bg_mode='dark',
    monochrome=False,
    show_text=True,
    pad_ratio=0.015,
):
    """يصدّر المنطقة المحددة (أو اللوحة الكاملة) إلى ملف PDF فيكتوري حقيقي بدقة لا نهائية."""
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    ext = target_extents if target_extents is not None else compute_visible_extents(layout_data, visible_layers)
    try:
        pdf = _build_cad_fitz_pdf(
            layout_data, ext, visible_layers=visible_layers,
            bg_mode=bg_mode, monochrome=monochrome, show_text=show_text,
            pad_ratio=pad_ratio, long_side_pt=2800.0, raster_px_long=None,
        )
        try:
            pdf.save(str(out), deflate=True)
        finally:
            pdf.close()
        return out
    except Exception:
        im = render_cad_ultra_hd_image(
            layout_data, target_extents=ext, visible_layers=visible_layers,
            bg_mode=bg_mode, monochrome=monochrome, show_text=show_text,
            long_side_px=4200, pad_ratio=pad_ratio,
        )
        return export_cad_to_pdf(im, out)


def render_cad_ultra_hd_image(
    layout_data,
    target_extents=None,
    visible_layers=None,
    bg_mode='dark',
    monochrome=False,
    show_text=True,
    long_side_px=5200,
    pad_ratio=0.015,
):
    """يولّد صورة PNG فائقة الدقة (Ultra-HD 5200px) من المحرك الفيكتوري مباشرةً مع تنعيم الحواف وكامل التفاصيل."""
    ext = target_extents if target_extents is not None else compute_visible_extents(layout_data, visible_layers)
    try:
        import fitz
        pdf = _build_cad_fitz_pdf(
            layout_data, ext, visible_layers=visible_layers,
            bg_mode=bg_mode, monochrome=monochrome, show_text=show_text,
            pad_ratio=pad_ratio, long_side_pt=2600.0, raster_px_long=long_side_px,
        )
        try:
            page = pdf[0]
            scale = float(long_side_px) / max(1.0, max(page.rect.width, page.rect.height))
            pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
            img = Image.frombytes('RGB', (pix.width, pix.height), pix.samples)
            del pix
            return img
        finally:
            pdf.close()
    except Exception:
        wx0, wy0, wx1, wy1 = ext
        wspan = max(1e-6, abs(wx1 - wx0))
        hspan = max(1e-6, abs(wy1 - wy0))
        if wspan >= hspan:
            w_px = int(long_side_px)
            h_px = max(240, int(long_side_px * (hspan / wspan)))
        else:
            h_px = int(long_side_px)
            w_px = max(240, int(long_side_px * (wspan / hspan)))
        center, zoom = fit_zoom_and_center(ext, w_px, h_px, padding=1.0 - pad_ratio * 2.0)
        return render_cad_viewport(
            layout_data, w_px, h_px, center, zoom,
            visible_layers=visible_layers, bg_mode=bg_mode,
            monochrome=monochrome, show_text=show_text,
        )


def prune_cad_cache(max_dxf_mb=1200, max_geom_mb=800, max_png_mb=300, max_age_days=21):
    """ينظف كاش لوحات CAD تلقائيًا عند تجاوز الحد الأقصى للمساحة أو العمر لمنع امتلاء القرص."""
    import time as _time
    cache_root = _preview_cache_root()
    if not cache_root.is_dir():
        return 0
    now = _time.time()
    max_age_s = max(1.0, float(max_age_days)) * 86400.0
    targets = [
        (cache_root / 'cad_dxf', max_dxf_mb * 1024 * 1024, ('.dxf',)),
        (cache_root / 'cad_geom', max_geom_mb * 1024 * 1024, ('.pkl',)),
        (cache_root, max_png_mb * 1024 * 1024, ('.png',)),
    ]
    removed = 0
    for folder, cap_bytes, exts in targets:
        if not folder.is_dir():
            continue
        entries = []
        total_bytes = 0
        try:
            for item in folder.iterdir():
                if not item.is_file():
                    continue
                if item.name.endswith('.part') or '.part.' in item.name:
                    try:
                        if (now - item.stat().st_mtime) > 3600:
                            item.unlink(missing_ok=True)
                            removed += 1
                    except OSError:
                        pass
                    continue
                if item.suffix.lower() not in exts:
                    continue
                try:
                    st = item.stat()
                except OSError:
                    continue
                if (now - st.st_mtime) > max_age_s:
                    try:
                        item.unlink(missing_ok=True)
                        removed += 1
                    except OSError:
                        pass
                    continue
                total_bytes += st.st_size
                entries.append((st.st_mtime, st.st_size, item))
        except OSError:
            continue
        if total_bytes > cap_bytes:
            entries.sort(key=lambda x: x[0])  # الأقدم أولًا
            for _mt, sz, item in entries:
                if total_bytes <= int(cap_bytes * 0.85):
                    break
                try:
                    item.unlink(missing_ok=True)
                    total_bytes -= sz
                    removed += 1
                except OSError:
                    pass
    return removed


def clear_cad_file_cache(file_path):
    """يمسح ملفات الكاش الخاصة بلوحة CAD محددة (DXF المحوّل، الهندسة .pkl، ومعاينة PNG) لإعادة بنائها من الصفر."""
    p = Path(file_path)
    removed = 0
    cache_root = _preview_cache_root()
    candidates = []
    try:
        dxf_c = _dxf_cache_path(p)
        if dxf_c is not None:
            candidates.append(dxf_c)
            g_dxf = _geom_cache_path(dxf_c)
            if g_dxf is not None:
                candidates.append(g_dxf)
    except Exception:
        pass
    try:
        g_self = _geom_cache_path(p)
        if g_self is not None:
            candidates.append(g_self)
    except Exception:
        pass
    try:
        if p.exists() and cache_root.is_dir():
            st = p.stat()
            png_key = hashlib.sha1(f'{p.resolve()}|{st.st_mtime_ns}|{st.st_size}'.encode('utf-8')).hexdigest()
            candidates.append(cache_root / f'{png_key}.png')
    except Exception:
        pass
    for c in candidates:
        try:
            if c and c.is_file():
                c.unlink(missing_ok=True)
                removed += 1
        except OSError:
            pass
    return removed
