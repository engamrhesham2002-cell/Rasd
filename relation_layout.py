# Rasd - منطق تخطيط الشجرة والمنحنيات (Bezier) وتصدير الخريطة الذهنية كصورة PNG
# مستقل عن Tk لسهولة الاختبار وإعادة الاستخدام بين العرض التفاعلي والتصدير.
import math
import os
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

try:
    import arabic_reshaper as _arabic_reshaper
    from bidi.algorithm import get_display as _bidi_get_display
except Exception:
    _arabic_reshaper = None
    _bidi_get_display = None

NODE_W = 246
NODE_H = 86
GAP_X_HORIZ = 135
GAP_Y_HORIZ = 34
GAP_X_VERT = 44
GAP_Y_VERT = 110

_ARABIC_RE = re.compile(r'[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff\ufb50-\ufdff\ufe70-\ufeff]')

KIND_ACCENT = {
    'PDF': '#FF3355',
    'Excel': '#00FF66',
    'لوحات CAD': '#00E5FF',
    'Word': '#38BDF8',
    'الصور': '#C084FC',
    'مجلد': '#FFB800',
}


def kind_accent_color(kind, fallback='#00E5FF'):
    return KIND_ACCENT.get(str(kind or ''), fallback)


def kind_short_tag(kind, ext=''):
    mapping = {
        'PDF': 'PDF',
        'Excel': 'XLS',
        'لوحات CAD': 'CAD',
        'Word': 'DOC',
        'الصور': 'IMG',
        'مجلد': 'DIR',
    }
    if kind in mapping:
        return mapping[kind]
    clean = str(ext or '').strip().lstrip('.').upper()
    return clean[:4] if clean else 'FILE'


# ---------------------------------------------------------------------------
# التخطيط الهرمي الذكي للشجرة / الخريطة الذهنية
# ---------------------------------------------------------------------------
def _build_spanning_forest(nodes, edges, root_node_id):
    """يبني غابة تخطيط هرمية تبدأ من الجذر وتشمل كل العقد حتى المنفصلة."""
    node_ids = [n['node_id'] for n in nodes]
    node_set = set(node_ids)
    out_adj = {nid: [] for nid in node_ids}
    undir_adj = {nid: [] for nid in node_ids}
    for e in edges:
        s, t = e.get('source_id'), e.get('target_id')
        if s in node_set and t in node_set and s != t:
            if t not in out_adj[s]:
                out_adj[s].append(t)
            if t not in undir_adj[s]:
                undir_adj[s].append(t)
            if s not in undir_adj[t]:
                undir_adj[t].append(s)

    order = []
    if root_node_id in node_set:
        order.append(root_node_id)
    for nid in node_ids:
        if nid not in order:
            order.append(nid)

    visited = set()
    children_map = {nid: [] for nid in node_ids}
    roots = []

    for candidate in order:
        if candidate in visited:
            continue
        roots.append(candidate)
        visited.add(candidate)
        queue = [candidate]
        while queue:
            cur = queue.pop(0)
            # الأولوية للروابط الخارجة ثم الروابط الواردة لإبقاء التدفق منطقيًا
            neighbors = out_adj[cur] + [nb for nb in undir_adj[cur] if nb not in out_adj[cur]]
            for nb in neighbors:
                if nb not in visited:
                    visited.add(nb)
                    children_map[cur].append(nb)
                    queue.append(nb)
    return roots, children_map


def compute_layout(tree, mode='horizontal', force=False, rtl=True):
    """يحسب إحداثيات (x, y) لمركز كل عقدة في الشجرة.

    - عند force=False: يحافظ على مواقع العقد المحفوظة يدويًا، ويرتّب العقد الجديدة فقط.
    - عند force=True: يعيد ترتيب الشجرة بالكامل بشكل هرمي نظيف بدون تداخل.
    """
    nodes = tree.get('nodes') or []
    edges = tree.get('edges') or []
    if not nodes:
        return {}

    mode = mode if mode in ('horizontal', 'vertical') else 'horizontal'
    roots, children_map = _build_spanning_forest(nodes, edges, tree.get('root_node_id'))

    auto_pos = {}
    if mode == 'horizontal':
        step_x = NODE_W + GAP_X_HORIZ
        step_y = NODE_H + GAP_Y_HORIZ
        direction = -1 if rtl else 1  # في العربية يتدفق التفرع من اليمين إلى اليسار بشكل طبيعي

        def _subtree_height(nid):
            kids = children_map.get(nid) or []
            if not kids:
                return step_y
            return sum(_subtree_height(k) for k in kids)

        def _place_h(nid, depth, top_y):
            kids = children_map.get(nid) or []
            total_h = _subtree_height(nid)
            cx = depth * step_x * direction
            if not kids:
                auto_pos[nid] = (float(cx), float(top_y + step_y / 2.0))
                return
            cursor_y = top_y
            child_ys = []
            for k in kids:
                kh = _subtree_height(k)
                _place_h(k, depth + 1, cursor_y)
                child_ys.append(auto_pos[k][1])
                cursor_y += kh
            cy = (min(child_ys) + max(child_ys)) / 2.0 if child_ys else (top_y + total_h / 2.0)
            auto_pos[nid] = (float(cx), float(cy))

        cursor_top = 0.0
        for root_id in roots:
            h = _subtree_height(root_id)
            _place_h(root_id, 0, cursor_top)
            cursor_top += h + step_y * 0.6
    else:
        step_x = NODE_W + GAP_X_VERT
        step_y = NODE_H + GAP_Y_VERT

        def _subtree_width(nid):
            kids = children_map.get(nid) or []
            if not kids:
                return step_x
            return sum(_subtree_width(k) for k in kids)

        def _place_v(nid, depth, left_x):
            kids = children_map.get(nid) or []
            total_w = _subtree_width(nid)
            cy = depth * step_y
            if not kids:
                auto_pos[nid] = (float(left_x + step_x / 2.0), float(cy))
                return
            cursor_x = left_x
            child_xs = []
            for k in kids:
                kw = _subtree_width(k)
                _place_v(k, depth + 1, cursor_x)
                child_xs.append(auto_pos[k][0])
                cursor_x += kw
            cx = (min(child_xs) + max(child_xs)) / 2.0 if child_xs else (left_x + total_w / 2.0)
            auto_pos[nid] = (float(cx), float(cy))

        cursor_left = 0.0
        for root_id in roots:
            w = _subtree_width(root_id)
            _place_v(root_id, 0, cursor_left)
            cursor_left += w + step_x * 0.5

    # توسيط الإحداثيات حول (0, 0) لتسهيل العرض والملاءمة
    if auto_pos:
        xs = [p[0] for p in auto_pos.values()]
        ys = [p[1] for p in auto_pos.values()]
        ox = (min(xs) + max(xs)) / 2.0
        oy = (min(ys) + max(ys)) / 2.0
        auto_pos = {nid: (round(x - ox, 1), round(y - oy, 1)) for nid, (x, y) in auto_pos.items()}

    if force:
        return auto_pos

    # نحافظ على المواقع اليدوية للعقد التي لها x, y، ونضع أي عقدة جديدة بالقرب من أقرب عقدة متصلة بها
    result = {}
    missing = []
    for n in nodes:
        nid = n['node_id']
        if n.get('x') is not None and n.get('y') is not None:
            result[nid] = (float(n['x']), float(n['y']))
        else:
            missing.append(nid)

    if not result:
        return auto_pos

    for nid in missing:
        # نحاول وضع العقدة الجديدة بالنسبة لموقع والدها الفعلي إن وُجد
        parent_id = None
        for e in edges:
            if e.get('target_id') == nid and e.get('source_id') in result:
                parent_id = e['source_id']
                break
            if e.get('source_id') == nid and e.get('target_id') in result:
                parent_id = e['target_id']
                break
        if parent_id and parent_id in auto_pos and nid in auto_pos:
            dx = auto_pos[nid][0] - auto_pos[parent_id][0]
            dy = auto_pos[nid][1] - auto_pos[parent_id][1]
            cand = (result[parent_id][0] + dx, result[parent_id][1] + dy)
        else:
            cand = auto_pos.get(nid, (0.0, 0.0))
        # تجنب تداخل كامل مع عقدة قائمة
        for _ in range(12):
            if any(abs(cand[0] - px) < NODE_W * 0.7 and abs(cand[1] - py) < NODE_H * 0.7 for px, py in result.values()):
                cand = (cand[0], cand[1] + NODE_H + GAP_Y_HORIZ)
            else:
                break
        result[nid] = (round(cand[0], 1), round(cand[1], 1))
    return result


# ---------------------------------------------------------------------------
# هندسة الروابط المنحنية (Cubic Bézier) وتمييز الجوار
# ---------------------------------------------------------------------------
def edge_curve_geometry(src_xy, dst_xy, node_w=NODE_W, node_h=NODE_H, steps=18, offset_index=0):
    """يحسب نقاط منحنى بيزييه السلس بين عقدتين + نقطة المنتصف لتسمية العلاقة + زاوية السهم."""
    sx, sy = float(src_xy[0]), float(src_xy[1])
    tx, ty = float(dst_xy[0]), float(dst_xy[1])
    dx, dy = tx - sx, ty - sy
    hw, hh = node_w / 2.0, node_h / 2.0

    # اختيار نقاط الربط على حواف العقدة بشكل طبيعي
    if abs(dx) >= abs(dy) * 0.85:
        if dx >= 0:
            p0 = (sx + hw, sy)
            p3 = (tx - hw, ty)
        else:
            p0 = (sx - hw, sy)
            p3 = (tx + hw, ty)
        bend = max(48.0, min(220.0, abs(p3[0] - p0[0]) * 0.48))
        sign = 1.0 if p3[0] >= p0[0] else -1.0
        extra_y = offset_index * 28.0
        p1 = (p0[0] + sign * bend, p0[1] + extra_y)
        p2 = (p3[0] - sign * bend, p3[1] + extra_y)
    else:
        if dy >= 0:
            p0 = (sx, sy + hh)
            p3 = (tx, ty - hh)
        else:
            p0 = (sx, sy - hh)
            p3 = (tx, ty + hh)
        bend = max(44.0, min(200.0, abs(p3[1] - p0[1]) * 0.48))
        sign = 1.0 if p3[1] >= p0[1] else -1.0
        extra_x = offset_index * 32.0
        p1 = (p0[0] + extra_x, p0[1] + sign * bend)
        p2 = (p3[0] + extra_x, p3[1] - sign * bend)

    pts = []
    for i in range(steps + 1):
        t = i / float(steps)
        mt = 1.0 - t
        x = (mt ** 3) * p0[0] + 3 * (mt ** 2) * t * p1[0] + 3 * mt * (t ** 2) * p2[0] + (t ** 3) * p3[0]
        y = (mt ** 3) * p0[1] + 3 * (mt ** 2) * t * p1[1] + 3 * mt * (t ** 2) * p2[1] + (t ** 3) * p3[1]
        pts.append((x, y))

    mid = pts[len(pts) // 2]
    prev = pts[-2] if len(pts) >= 2 else p0
    end = pts[-1]
    angle = math.atan2(end[1] - prev[1], end[0] - prev[0])
    return pts, mid, angle


def connected_subset(tree, node_id):
    """يعيد (مجموعة العقد المتصلة مباشرة، مجموعة الروابط المتصلة مباشرة) لعقدة محددة."""
    if not tree or not node_id:
        return set(), set()
    nodes = {node_id}
    edges = set()
    for e in tree.get('edges') or []:
        if e.get('source_id') == node_id or e.get('target_id') == node_id:
            edges.add(e['edge_id'])
            nodes.add(e['source_id'])
            nodes.add(e['target_id'])
    return nodes, edges


def bounding_box(positions, node_w=NODE_W, node_h=NODE_H):
    if not positions:
        return -200.0, -150.0, 200.0, 150.0
    xs = [p[0] for p in positions.values()]
    ys = [p[1] for p in positions.values()]
    return min(xs) - node_w / 2.0, min(ys) - node_h / 2.0, max(xs) + node_w / 2.0, max(ys) + node_h / 2.0


# ---------------------------------------------------------------------------
# تصدير الشجرة كصورة PNG عالية الدقة (PIL + تشكيل عربي)
# ---------------------------------------------------------------------------
def _shape_ar(text):
    value = str(text or '')
    if _arabic_reshaper and _bidi_get_display and _ARABIC_RE.search(value):
        try:
            return _bidi_get_display(_arabic_reshaper.reshape(value))
        except Exception:
            pass
    return value


def _pil_font(size, bold=False):
    candidates = (
        ['seguisb.ttf', 'arialbd.ttf', 'tahomabd.ttf']
        if bold else
        ['segoeui.ttf', 'arial.ttf', 'tahoma.ttf']
    )
    win_fonts = Path(os.environ.get('WINDIR', r'C:\Windows')) / 'Fonts'
    for name in candidates:
        p = win_fonts / name
        if p.is_file():
            try:
                return ImageFont.truetype(str(p), size)
            except OSError:
                continue
    return ImageFont.load_default()


def _hex_rgb(color, fallback=(13, 18, 25)):
    try:
        c = str(color or '').strip().lstrip('#')
        if len(c) == 3:
            c = ''.join(ch * 2 for ch in c)
        return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16))
    except Exception:
        return fallback


def export_tree_png(tree, positions, output_path, palette=None):
    """يرسم الشجرة كاملة إلى صورة PNG عالية الجودة مع المنحنيات والأسهم والعقد والنص العربي."""
    pal = palette or {
        'BG_VOID': '#070A0E',
        'BG_PANEL': '#0D1219',
        'BG_HEADER': '#131B24',
        'BORDER_DIM': '#1C2A38',
        'FG_PRIMARY': '#E2F1E8',
        'FG_MUTED': '#5E766A',
        'ACCENT_MATRIX': '#00FF66',
        'ACCENT_CYAN': '#00E5FF',
        'ACCENT_AMBER': '#FFB800',
        'ACCENT_DANGER': '#FF3355',
    }
    nodes = tree.get('nodes') or []
    edges = tree.get('edges') or []
    pos = positions or compute_layout(tree, mode=tree.get('layout_mode', 'horizontal'), force=False)

    min_x, min_y, max_x, max_y = bounding_box(pos)
    pad = 85
    header_h = 64
    scale = 1.5  # دقة عالية واضحة عند التكبير أو الطباعة

    world_w = max(560.0, (max_x - min_x) + pad * 2)
    world_h = max(360.0, (max_y - min_y) + pad * 2)
    img_w = min(4800, int(round(world_w * scale)))
    img_h = min(4800, int(round((world_h + header_h) * scale)))
    actual_scale = min(img_w / world_w, (img_h - header_h * scale) / world_h)

    def to_px(wx, wy):
        px = (wx - min_x + pad) * actual_scale
        py = (wy - min_y + pad) * actual_scale + header_h * actual_scale
        return px, py

    im = Image.new('RGB', (img_w, img_h), _hex_rgb(pal['BG_VOID']))
    d = ImageDraw.Draw(im)

    # شريط عنوان الصورة
    hdr_h_px = int(header_h * actual_scale)
    d.rectangle((0, 0, img_w, hdr_h_px), fill=_hex_rgb(pal['BG_HEADER']))
    d.line([(0, hdr_h_px), (img_w, hdr_h_px)], fill=_hex_rgb(pal['ACCENT_MATRIX']), width=2)

    title_font = _pil_font(max(14, int(18 * actual_scale)), bold=True)
    sub_font = _pil_font(max(10, int(11 * actual_scale)), bold=False)
    node_title_font = _pil_font(max(11, int(12 * actual_scale)), bold=True)
    node_sub_font = _pil_font(max(9, int(9.5 * actual_scale)), bold=False)
    badge_font = _pil_font(max(9, int(9.5 * actual_scale)), bold=True)

    title_txt = _shape_ar(f"{tree.get('name', 'الملفات المرتبطة')} — {tree.get('project', '')}")
    bbox = d.textbbox((0, 0), title_txt, font=title_font)
    d.text((img_w - (bbox[2] - bbox[0]) - 24, int(12 * actual_scale)), title_txt,
           fill=_hex_rgb(pal['ACCENT_MATRIX']), font=title_font)
    meta_txt = f"RASD Mindmap · {len(nodes)} nodes · {len(edges)} edges"
    d.text((24, int(22 * actual_scale)), meta_txt, fill=_hex_rgb(pal['FG_MUTED']), font=sub_font)

    # رسم الروابط أولًا
    pair_counts = {}
    for e in edges:
        s_id, t_id = e.get('source_id'), e.get('target_id')
        if s_id not in pos or t_id not in pos:
            continue
        pair_key = tuple(sorted((s_id, t_id)))
        occ = pair_counts.get(pair_key, 0)
        pair_counts[pair_key] = occ + 1
        offset_idx = 0 if occ == 0 else (occ if occ % 2 == 1 else -occ)

        pts, mid, angle = edge_curve_geometry(pos[s_id], pos[t_id], offset_index=offset_idx)
        px_pts = [to_px(x, y) for x, y in pts]
        col = _hex_rgb(e.get('color') or pal['ACCENT_CYAN'])
        d.line(px_pts, fill=col, width=max(2, int(2.2 * actual_scale)), joint='curve')

        # سهم عند النهاية
        ex, ey = px_pts[-1]
        alen = 11 * actual_scale
        aw = 0.42
        a1 = (ex - alen * math.cos(angle - aw), ey - alen * math.sin(angle - aw))
        a2 = (ex - alen * math.cos(angle + aw), ey - alen * math.sin(angle + aw))
        d.polygon([(ex, ey), a1, a2], fill=col)

        # تسمية العلاقة
        rel_txt = _shape_ar(e.get('relation_type') or '')
        if rel_txt:
            mx, my = to_px(mid[0], mid[1])
            tb = d.textbbox((0, 0), rel_txt, font=badge_font)
            tw, th = tb[2] - tb[0], tb[3] - tb[1]
            px_pad = int(8 * actual_scale)
            py_pad = int(4 * actual_scale)
            d.rounded_rectangle(
                (mx - tw / 2 - px_pad, my - th / 2 - py_pad, mx + tw / 2 + px_pad, my + th / 2 + py_pad),
                radius=int(6 * actual_scale),
                fill=_hex_rgb(pal['BG_HEADER']),
                outline=col,
                width=max(1, int(1.2 * actual_scale)),
            )
            d.text((mx - tw / 2, my - th / 2 - 1), rel_txt, fill=col, font=badge_font)

    # رسم العقد
    root_id = tree.get('root_node_id')
    for n in nodes:
        nid = n['node_id']
        if nid not in pos:
            continue
        cx, cy = to_px(pos[nid][0], pos[nid][1])
        w_px = NODE_W * actual_scale
        h_px = NODE_H * actual_scale
        x1, y1 = cx - w_px / 2, cy - h_px / 2
        x2, y2 = cx + w_px / 2, cy + h_px / 2

        exists = bool(n.get('exists', True))
        is_root = nid == root_id
        accent = _hex_rgb(pal['ACCENT_DANGER']) if not exists else _hex_rgb(kind_accent_color(n.get('kind'), pal['ACCENT_CYAN']))
        border = _hex_rgb(pal['ACCENT_MATRIX']) if is_root else accent

        d.rounded_rectangle((x1, y1, x2, y2), radius=int(8 * actual_scale),
                            fill=_hex_rgb(pal['BG_PANEL']), outline=border,
                            width=max(2, int((2.6 if is_root else 1.6) * actual_scale)))
        # شريط جانبي ملون حسب نوع الملف
        bar_w = int(6 * actual_scale)
        d.rectangle((x2 - bar_w, y1 + 3, x2 - 2, y2 - 3), fill=accent)

        # شارة النوع + جذر
        tag_txt = f"[{kind_short_tag(n.get('kind'), n.get('ext'))}]"
        d.text((x1 + int(10 * actual_scale), y1 + int(8 * actual_scale)), tag_txt, fill=accent, font=badge_font)
        if is_root:
            r_txt = _shape_ar('★ جذر')
            rb = d.textbbox((0, 0), r_txt, font=badge_font)
            d.text((x2 - (rb[2] - rb[0]) - int(14 * actual_scale), y1 + int(8 * actual_scale)),
                   r_txt, fill=_hex_rgb(pal['ACCENT_AMBER']), font=badge_font)

        # اسم الملف
        display_name = (n.get('label') or n.get('name') or 'ملف')[:30]
        name_txt = _shape_ar(display_name)
        nb = d.textbbox((0, 0), name_txt, font=node_title_font)
        d.text((x2 - (nb[2] - nb[0]) - int(14 * actual_scale), y1 + int(32 * actual_scale)),
               name_txt, fill=_hex_rgb(pal['FG_PRIMARY']), font=node_title_font)

        # حالة الملف والامتداد
        status_txt = _shape_ar('● موجود' if exists else '▲ مفقود / تم نقله')
        status_col = _hex_rgb(pal['ACCENT_MATRIX'] if exists else pal['ACCENT_DANGER'])
        d.text((x1 + int(10 * actual_scale), y2 - int(24 * actual_scale)), status_txt, fill=status_col, font=node_sub_font)

    out = Path(output_path)
    im.save(str(out), 'PNG')
    return out
