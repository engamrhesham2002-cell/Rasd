# Rasd - نموذج البيانات والحفظ لنظام شجرة الملفات المرتبطة (Dependency Tree / Mindmap)
# كل شجرة كيان مستقل بمعرّف (tree_id) يضم (nodes) و(edges)، بحيث يمكن لأي ملف الظهور في أكثر من شجرة دون تعارض.
import json
import os
import sqlite3
import threading
import uuid
from datetime import datetime
from pathlib import Path

import storage
from storage import classify, connect

# أنواع العلاقات القياسية وألوانها المميزة
RELATION_SPECS = (
    ('مرتبط بـ', '#00E5FF'),
    ('يُحدّث', '#00FF66'),
    ('مبني على', '#FFB800'),
    ('مرفق مع', '#A78BFA'),
    ('يعتمد على', '#38BDF8'),
    ('مراجعة لـ', '#FB7185'),
    ('مستخرج من', '#34D399'),
)

RELATION_TYPES = tuple(label for label, _ in RELATION_SPECS)
RELATION_COLORS = {label: color for label, color in RELATION_SPECS}
DEFAULT_RELATION = 'مرتبط بـ'


def _now_text():
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _new_id(prefix):
    return f'{prefix}_{uuid.uuid4().hex[:12]}'


def relation_color(relation_type, custom_color=None):
    if custom_color and str(custom_color).startswith('#'):
        return str(custom_color)
    return RELATION_COLORS.get(str(relation_type or '').strip(), '#00E5FF')


def ensure_relation_schema():
    """ينشئ جداول شجرة الملفات المرتبطة في قاعدة البيانات (آمن للاستدعاء المتكرر)."""
    with connect() as c:
        c.executescript('''
        CREATE TABLE IF NOT EXISTS relation_trees(
            tree_id TEXT PRIMARY KEY,
            project TEXT NOT NULL,
            name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            root_node_id TEXT,
            layout_mode TEXT NOT NULL DEFAULT 'horizontal',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_relation_trees_project
            ON relation_trees(project, updated_at);

        CREATE TABLE IF NOT EXISTS relation_nodes(
            node_id TEXT PRIMARY KEY,
            tree_id TEXT NOT NULL,
            file_path TEXT NOT NULL,
            rel_path TEXT NOT NULL DEFAULT '',
            label TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT '',
            x REAL,
            y REAL,
            created_at TEXT NOT NULL,
            FOREIGN KEY(tree_id) REFERENCES relation_trees(tree_id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_relation_nodes_tree
            ON relation_nodes(tree_id);

        CREATE TABLE IF NOT EXISTS relation_edges(
            edge_id TEXT PRIMARY KEY,
            tree_id TEXT NOT NULL,
            source_id TEXT NOT NULL,
            target_id TEXT NOT NULL,
            relation_type TEXT NOT NULL DEFAULT 'مرتبط بـ',
            note TEXT NOT NULL DEFAULT '',
            color TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY(tree_id) REFERENCES relation_trees(tree_id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_relation_edges_tree
            ON relation_edges(tree_id);
        ''')
    return True


def _norm_project(project):
    return str(project or '').strip()


def _project_key(project):
    return _norm_project(project).casefold()


def _tree_rows_for_project(c, project):
    target_key = _project_key(project)
    if not target_key:
        return []
    rows = c.execute(
        'SELECT * FROM relation_trees ORDER BY updated_at DESC, created_at DESC'
    ).fetchall()
    return [r for r in rows if _project_key(r['project']) == target_key]


def _resolve_input_path(project, file_path):
    raw = str(file_path or '').strip()
    if not raw:
        return Path('')
    p = Path(raw)
    if not p.is_absolute() and project:
        cand = (storage.LOG / _norm_project(project) / raw.replace('\\', '/')).resolve()
        if cand.exists():
            return cand
    try:
        return p.resolve()
    except OSError:
        return p


def _compute_rel_path(project, file_path):
    """يحسب المسار النسبي داخل مجلد المشروع إن كان الملف داخله."""
    if not project or not file_path:
        return ''
    try:
        project_root = (storage.LOG / _norm_project(project)).resolve()
        resolved = _resolve_input_path(project, file_path)
        return resolved.relative_to(project_root).as_posix()
    except (OSError, ValueError):
        return ''


def resolve_node_path(project, file_path, rel_path=''):
    """يُرجع أفضل مسار حالي للملف (يعطي الأولوية للمسار النسبي داخل المشروع ليعمل حتى بعد نقل Log)."""
    clean_rel = str(rel_path or '').strip().replace('\\', '/')
    if project and clean_rel:
        candidate = (storage.LOG / _norm_project(project) / clean_rel).resolve()
        if candidate.exists():
            return candidate
    if file_path:
        try:
            p = Path(file_path)
            if p.exists():
                return p.resolve()
        except OSError:
            pass
    if project and clean_rel:
        return (storage.LOG / _norm_project(project) / clean_rel).resolve()
    return Path(file_path or '')


def _enrich_node(row, project):
    raw = dict(row)
    resolved = resolve_node_path(project, raw.get('file_path', ''), raw.get('rel_path', ''))
    exists = False
    is_dir = False
    try:
        exists = resolved.exists()
        is_dir = resolved.is_dir() if exists else False
    except OSError:
        exists = False
    name = resolved.name or Path(raw.get('file_path', '')).name or 'ملف'
    ext = '' if is_dir else resolved.suffix.lower()
    raw['resolved_path'] = str(resolved)
    raw['name'] = name
    raw['ext'] = ext
    raw['kind'] = 'مجلد' if is_dir else classify(ext)
    raw['exists'] = exists
    raw['is_dir'] = is_dir
    return raw


_SNAPSHOT_LOCK = threading.Lock()
_RECOVERING_PROJECTS = set()


def _snapshot_path(project):
    safe = ''.join('_' if ch in '<>:"/\\|?*' else ch for ch in _norm_project(project)).strip() or 'project'
    return storage.app_cache_dir('relations_backup') / f'{safe}.json'


def _export_project_trees_raw(project):
    out = []
    with connect() as c:
        tree_rows = _tree_rows_for_project(c, project)
        for tr in tree_rows:
            tid = tr['tree_id']
            n_rows = c.execute(
                'SELECT * FROM relation_nodes WHERE tree_id=? ORDER BY created_at, node_id',
                (tid,)
            ).fetchall()
            e_rows = c.execute(
                'SELECT * FROM relation_edges WHERE tree_id=? ORDER BY created_at, edge_id',
                (tid,)
            ).fetchall()
            out.append({
                'schema_version': 1,
                'tree_id': tid,
                'project': tr['project'],
                'name': tr['name'],
                'description': tr['description'] or '',
                'root_node_id': tr['root_node_id'],
                'layout_mode': tr['layout_mode'] or 'horizontal',
                'created_at': tr['created_at'] or '',
                'updated_at': tr['updated_at'] or '',
                'nodes': [
                    {
                        'node_id': n['node_id'],
                        'file_path': n['file_path'],
                        'rel_path': n['rel_path'] or '',
                        'label': n['label'] or '',
                        'note': n['note'] or '',
                        'x': n['x'],
                        'y': n['y'],
                    }
                    for n in n_rows
                ],
                'edges': [
                    {
                        'edge_id': e['edge_id'],
                        'source_id': e['source_id'],
                        'target_id': e['target_id'],
                        'relation_type': e['relation_type'] or DEFAULT_RELATION,
                        'note': e['note'] or '',
                        'color': e['color'],
                    }
                    for e in e_rows
                ],
            })
    return out


def _save_project_snapshot(project):
    if not _norm_project(project):
        return
    try:
        payload = _export_project_trees_raw(project)
        target = _snapshot_path(project)
        tmp = target.with_name(f'{target.name}.tmp.{os.getpid()}')
        with _SNAPSHOT_LOCK:
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
            os.replace(tmp, target)
    except Exception:
        pass


def _project_for_tree(c, tree_id):
    row = c.execute('SELECT project FROM relation_trees WHERE tree_id=?', (str(tree_id),)).fetchone()
    return row['project'] if row else ''


def _recover_project_if_empty(project):
    pkey = _project_key(project)
    if not pkey or pkey in _RECOVERING_PROJECTS:
        return False
    _RECOVERING_PROJECTS.add(pkey)
    try:
        with connect() as c:
            if _tree_rows_for_project(c, project):
                return False
        snap = _snapshot_path(project)
        if snap.is_file():
            try:
                data = json.loads(snap.read_text(encoding='utf-8'))
                if isinstance(data, list) and data:
                    restored = 0
                    for item in data:
                        if isinstance(item, dict):
                            try:
                                import_tree_json(project, item, preserve_ids=True)
                                restored += 1
                            except Exception:
                                continue
                    if restored:
                        return True
            except Exception:
                pass
        with connect() as c:
            try:
                has_legacy = any(
                    _project_key(r['project']) == pkey
                    for r in c.execute('SELECT DISTINCT project FROM file_links').fetchall()
                )
            except sqlite3.OperationalError:
                has_legacy = False
        if has_legacy:
            created = import_from_legacy_links(project)
            return bool(created)
        return False
    finally:
        _RECOVERING_PROJECTS.discard(pkey)


def _touch_tree(c, tree_id):
    c.execute('UPDATE relation_trees SET updated_at=? WHERE tree_id=?', (_now_text(), str(tree_id)))


# ---------------------------------------------------------------------------
# قراءة الأشجار والعقد والروابط
# ---------------------------------------------------------------------------
def list_trees(project, query=''):
    """يعيد ملخص أشجار المشروع، مع إمكانية البحث باسم الشجرة أو أي ملف/علاقة داخلها."""
    ensure_relation_schema()
    _recover_project_if_empty(project)
    q = str(query or '').strip().casefold()
    with connect() as c:
        tree_rows = _tree_rows_for_project(c, project)
        results = []
        for tr_row in tree_rows:
            item = dict(tr_row)
            tid = item['tree_id']
            n_rows = c.execute('SELECT * FROM relation_nodes WHERE tree_id=?', (tid,)).fetchall()
            e_rows = c.execute('SELECT * FROM relation_edges WHERE tree_id=?', (tid,)).fetchall()
            nodes = [_enrich_node(r, project) for r in n_rows]
            edges = [dict(r) for r in e_rows]

            if q:
                match = q in (item['name'] or '').casefold() or q in (item.get('description') or '').casefold()
                if not match:
                    match = any(
                        q in (n['name'] or '').casefold()
                        or q in (n.get('rel_path') or '').casefold()
                        or q in (n.get('label') or '').casefold()
                        or q in (n.get('note') or '').casefold()
                        for n in nodes
                    )
                if not match:
                    match = any(
                        q in (e.get('relation_type') or '').casefold()
                        or q in (e.get('note') or '').casefold()
                        for e in edges
                    )
                if not match:
                    continue

            root_node = next((n for n in nodes if n['node_id'] == item.get('root_node_id')), nodes[0] if nodes else None)
            item['node_count'] = len(nodes)
            item['edge_count'] = len(edges)
            item['missing_count'] = sum(1 for n in nodes if not n['exists'])
            item['root_name'] = root_node['name'] if root_node else ''
            results.append(item)
    return results


def get_tree(tree_id):
    """يعيد الكيان الكامل للشجرة: {tree_id, name, root_node_id, nodes: [...], edges: [...]}."""
    ensure_relation_schema()
    with connect() as c:
        row = c.execute('SELECT * FROM relation_trees WHERE tree_id=?', (str(tree_id),)).fetchone()
        if not row:
            return None
        tree = dict(row)
        project = tree['project']
        n_rows = c.execute(
            'SELECT * FROM relation_nodes WHERE tree_id=? ORDER BY created_at, node_id',
            (str(tree_id),)
        ).fetchall()
        e_rows = c.execute(
            'SELECT * FROM relation_edges WHERE tree_id=? ORDER BY created_at, edge_id',
            (str(tree_id),)
        ).fetchall()
    tree['nodes'] = [_enrich_node(r, project) for r in n_rows]
    tree['edges'] = []
    for er in e_rows:
        ed = dict(er)
        ed['color'] = relation_color(ed.get('relation_type'), ed.get('color'))
        tree['edges'].append(ed)
    return tree


def trees_for_file(project, file_path):
    """يعيد قائمة الأشجار التي يظهر فيها ملف معين داخل المشروع."""
    ensure_relation_schema()
    norm_abs = os.path.normcase(str(_resolve_input_path(project, file_path)))
    rel = _compute_rel_path(project, file_path).casefold()
    found = []
    for summary in list_trees(project):
        full = get_tree(summary['tree_id'])
        if not full:
            continue
        for node in full['nodes']:
            n_abs = os.path.normcase(node['resolved_path'])
            n_rel = (node.get('rel_path') or '').casefold()
            if n_abs == norm_abs or (rel and n_rel == rel):
                found.append(summary)
                break
    return found


def linked_files_for_path(project, file_path):
    """يعيد الملفات المتصلة مباشرةً بالملف المحدد عبر جميع أشجار المشروع (للعرض في شريط المعاينة)."""
    ensure_relation_schema()
    if not project or not file_path:
        return []
    _recover_project_if_empty(project)
    try:
        norm_abs = os.path.normcase(str(_resolve_input_path(project, file_path)))
    except OSError:
        return []
    rel = _compute_rel_path(project, file_path).casefold()

    with connect() as c:
        tree_rows = _tree_rows_for_project(c, project)
        if not tree_rows:
            return []
        tree_names = {r['tree_id']: r['name'] for r in tree_rows}
        tids = list(tree_names.keys())
        ph = ','.join('?' for _ in tids)
        n_rows = c.execute(f'SELECT * FROM relation_nodes WHERE tree_id IN ({ph})', tids).fetchall()
        e_rows = c.execute(f'SELECT * FROM relation_edges WHERE tree_id IN ({ph})', tids).fetchall()

    nodes_by_id = {}
    matching_node_ids = set()
    for r in n_rows:
        enriched = _enrich_node(r, project)
        nid = enriched['node_id']
        nodes_by_id[nid] = enriched
        n_abs = os.path.normcase(enriched['resolved_path'])
        n_rel = (enriched.get('rel_path') or '').casefold()
        if n_abs == norm_abs or (rel and n_rel == rel):
            matching_node_ids.add(nid)

    if not matching_node_ids:
        return []

    seen_paths = {norm_abs}
    neighbors = []
    for er in e_rows:
        src, dst = er['source_id'], er['target_id']
        other_id = dst if src in matching_node_ids else (src if dst in matching_node_ids else None)
        if not other_id or other_id not in nodes_by_id:
            continue
        other = nodes_by_id[other_id]
        if not other['exists']:
            continue
        other_path = Path(other['resolved_path'])
        key = os.path.normcase(str(other_path))
        if key in seen_paths:
            continue
        seen_paths.add(key)
        neighbors.append({
            'path': other_path,
            'relation_type': er['relation_type'] or DEFAULT_RELATION,
            'tree_id': er['tree_id'],
            'tree_name': tree_names.get(er['tree_id'], ''),
        })
    return neighbors


def all_linked_paths(project=None):
    """يعيد مجموعة المسارات الموحّدة لكل الملفات المشاركة في أشجار العلاقات (لشارة <-> في المستكشف والبحث)."""
    ensure_relation_schema()
    if project:
        _recover_project_if_empty(project)
    with connect() as c:
        rows = c.execute(
            'SELECT n.file_path, n.rel_path, t.project '
            'FROM relation_nodes n JOIN relation_trees t ON t.tree_id = n.tree_id'
        ).fetchall()
    if project:
        pkey = _project_key(project)
        rows = [r for r in rows if _project_key(r['project']) == pkey]
    out = set()
    for r in rows:
        try:
            resolved = resolve_node_path(r['project'], r['file_path'], r['rel_path'])
            if str(resolved):
                out.add(os.path.normcase(str(resolved)))
        except OSError:
            continue
    return out


def link_files_from_explorer(project, source_path, target_paths, relation_type=DEFAULT_RELATION, tree_id=None, create_new_tree=False, tree_name=None):
    """يربط ملفًا من مستكشف الملفات بملف أو أكثر داخل شجرة علاقات (تظهر فورًا في الخريطة الذهنية وشريط المعاينة)."""
    ensure_relation_schema()
    src = Path(source_path).resolve()
    src_norm = os.path.normcase(str(src))
    clean_targets = []
    seen = {src_norm}
    for tp in (target_paths or []):
        try:
            p = Path(tp).resolve()
        except OSError:
            continue
        k = os.path.normcase(str(p))
        if k not in seen:
            seen.add(k)
            clean_targets.append(p)
    if not clean_targets:
        return tree_id, 0

    tid = tree_id
    if create_new_tree or not tid:
        if not create_new_tree:
            existing_trees = trees_for_file(project, src)
            if existing_trees:
                tid = existing_trees[0]['tree_id']
        if not tid:
            chosen_name = str(tree_name or '').strip() or f'شجرة {src.stem}'
            tid = create_tree(project, chosen_name, root_file_path=src)

    src_nid = add_node(tid, src)
    added = 0
    for tp in clean_targets:
        dst_nid = add_node(tid, tp)
        if dst_nid != src_nid:
            add_edge(tid, src_nid, dst_nid, relation_type=relation_type or DEFAULT_RELATION)
            added += 1
    return tid, added


def unlink_files_from_explorer(project, source_path, target_path, tree_id=None):
    """يفك الربط بين ملفين داخل شجرة محددة (أو كل أشجار المشروع)، ويزيل العقدة الطرفية إن أصبحت معزولة."""
    ensure_relation_schema()
    src_norm = os.path.normcase(str(Path(source_path).resolve()))
    dst_norm = os.path.normcase(str(Path(target_path).resolve()))
    src_rel = _compute_rel_path(project, source_path).casefold()
    dst_rel = _compute_rel_path(project, target_path).casefold()

    target_trees = [get_tree(tree_id)] if tree_id else [get_tree(t['tree_id']) for t in list_trees(project)]
    removed_edges = 0
    for tree in target_trees:
        if not tree:
            continue
        tid = tree['tree_id']
        src_ids = {
            n['node_id'] for n in tree['nodes']
            if os.path.normcase(n['resolved_path']) == src_norm or (src_rel and (n.get('rel_path') or '').casefold() == src_rel)
        }
        dst_ids = {
            n['node_id'] for n in tree['nodes']
            if os.path.normcase(n['resolved_path']) == dst_norm or (dst_rel and (n.get('rel_path') or '').casefold() == dst_rel)
        }
        if not src_ids or not dst_ids:
            continue
        to_delete_edges = [
            e['edge_id'] for e in tree['edges']
            if (e['source_id'] in src_ids and e['target_id'] in dst_ids)
            or (e['source_id'] in dst_ids and e['target_id'] in src_ids)
        ]
        for eid in to_delete_edges:
            delete_edge(eid)
            removed_edges += 1
        # تنظيف العقدة المستهدفة إن لم تعد مرتبطة بأي عقدة أخرى ولم تكن جذر الشجرة
        if to_delete_edges:
            refreshed = get_tree(tid)
            if refreshed:
                connected_ids = set()
                for e in refreshed['edges']:
                    connected_ids.add(e['source_id'])
                    connected_ids.add(e['target_id'])
                for nid in dst_ids:
                    if nid != refreshed.get('root_node_id') and nid not in connected_ids:
                        delete_node(tid, nid)
    return removed_edges


# ---------------------------------------------------------------------------
# إنشاء وتعديل وحذف الأشجار والعقد والروابط
# ---------------------------------------------------------------------------
def create_tree(project, name, root_file_path=None, description='', layout_mode='horizontal', linked_items=None):
    """ينشئ شجرة جديدة بمعرّف tree_id مستقل، مع ملف جذري وعلاقات مبدئية اختيارية.

    linked_items: قائمة اختيارية من tuples/dicts: (file_path, relation_type) أو
    {'file_path': ..., 'relation_type': ..., 'direction': 'out'|'in', 'note': ''}.
    """
    ensure_relation_schema()
    clean_name = str(name or '').strip()
    if not clean_name:
        raise ValueError('اسم الشجرة مطلوب.')
    tid = _new_id('tree')
    now = _now_text()
    layout_mode = layout_mode if layout_mode in ('horizontal', 'vertical') else 'horizontal'

    with connect() as c:
        c.execute(
            'INSERT INTO relation_trees(tree_id,project,name,description,root_node_id,layout_mode,created_at,updated_at) '
            'VALUES(?,?,?,?,?,?,?,?)',
            (tid, str(project), clean_name, str(description or '').strip(), None, layout_mode, now, now)
        )
        root_id = None
        if root_file_path:
            root_id = _insert_node_conn(c, tid, project, root_file_path)
            c.execute('UPDATE relation_trees SET root_node_id=? WHERE tree_id=?', (root_id, tid))

        if linked_items and root_id:
            for item in linked_items:
                if isinstance(item, dict):
                    fpath = item.get('file_path')
                    rtype = item.get('relation_type') or DEFAULT_RELATION
                    direction = item.get('direction') or 'out'
                    note = item.get('note') or ''
                else:
                    fpath = item[0]
                    rtype = item[1] if len(item) > 1 else DEFAULT_RELATION
                    direction = item[2] if len(item) > 2 else 'out'
                    note = ''
                if not fpath:
                    continue
                child_id = _insert_node_conn(c, tid, project, fpath)
                if child_id == root_id:
                    continue
                src, dst = (root_id, child_id) if direction != 'in' else (child_id, root_id)
                _insert_edge_conn(c, tid, src, dst, rtype, note)
    _save_project_snapshot(project)
    return tid


def rename_tree(tree_id, new_name, description=None):
    ensure_relation_schema()
    clean_name = str(new_name or '').strip()
    if not clean_name:
        raise ValueError('اسم الشجرة مطلوب.')
    with connect() as c:
        proj = _project_for_tree(c, tree_id)
        if description is None:
            c.execute('UPDATE relation_trees SET name=?, updated_at=? WHERE tree_id=?',
                      (clean_name, _now_text(), str(tree_id)))
        else:
            c.execute('UPDATE relation_trees SET name=?, description=?, updated_at=? WHERE tree_id=?',
                      (clean_name, str(description).strip(), _now_text(), str(tree_id)))
    _save_project_snapshot(proj)
    return True


def set_tree_layout_mode(tree_id, layout_mode):
    ensure_relation_schema()
    mode = layout_mode if layout_mode in ('horizontal', 'vertical') else 'horizontal'
    with connect() as c:
        proj = _project_for_tree(c, tree_id)
        c.execute('UPDATE relation_trees SET layout_mode=?, updated_at=? WHERE tree_id=?',
                  (mode, _now_text(), str(tree_id)))
    _save_project_snapshot(proj)
    return mode


def set_root_node(tree_id, node_id):
    ensure_relation_schema()
    with connect() as c:
        proj = _project_for_tree(c, tree_id)
        exists = c.execute(
            'SELECT 1 FROM relation_nodes WHERE tree_id=? AND node_id=?',
            (str(tree_id), str(node_id))
        ).fetchone()
        if not exists:
            raise ValueError('العقدة غير موجودة في هذه الشجرة.')
        c.execute('UPDATE relation_trees SET root_node_id=?, updated_at=? WHERE tree_id=?',
                  (str(node_id), _now_text(), str(tree_id)))
    _save_project_snapshot(proj)
    return True


def delete_tree(tree_id):
    ensure_relation_schema()
    with connect() as c:
        proj = _project_for_tree(c, tree_id)
        c.execute('DELETE FROM relation_edges WHERE tree_id=?', (str(tree_id),))
        c.execute('DELETE FROM relation_nodes WHERE tree_id=?', (str(tree_id),))
        c.execute('DELETE FROM relation_trees WHERE tree_id=?', (str(tree_id),))
    _save_project_snapshot(proj)
    return True


def _insert_node_conn(c, tree_id, project, file_path, x=None, y=None, label='', note=''):
    resolved = str(_resolve_input_path(project, file_path))
    rel = _compute_rel_path(project, resolved)
    norm_abs = os.path.normcase(resolved)
    norm_rel = rel.casefold()
    existing_rows = c.execute(
        'SELECT node_id, file_path, rel_path FROM relation_nodes WHERE tree_id=?',
        (str(tree_id),)
    ).fetchall()
    for row in existing_rows:
        if os.path.normcase(row['file_path'] or '') == norm_abs or (norm_rel and (row['rel_path'] or '').casefold() == norm_rel):
            return row['node_id']
    nid = _new_id('node')
    c.execute(
        'INSERT INTO relation_nodes(node_id,tree_id,file_path,rel_path,label,note,x,y,created_at) '
        'VALUES(?,?,?,?,?,?,?,?,?)',
        (nid, str(tree_id), resolved, rel, str(label or '').strip(), str(note or '').strip(), x, y, _now_text())
    )
    return nid


def add_node(tree_id, file_path, x=None, y=None, label='', note=''):
    """يضيف عقدة ملف إلى شجرة محددة (أو يعيد معرّفها إن كانت موجودة مسبقًا في نفس الشجرة)."""
    ensure_relation_schema()
    with connect() as c:
        row = c.execute('SELECT project, root_node_id FROM relation_trees WHERE tree_id=?', (str(tree_id),)).fetchone()
        if not row:
            raise ValueError('الشجرة غير موجودة.')
        proj = row['project']
        nid = _insert_node_conn(c, tree_id, proj, file_path, x=x, y=y, label=label, note=note)
        if not row['root_node_id']:
            c.execute('UPDATE relation_trees SET root_node_id=? WHERE tree_id=?', (nid, str(tree_id)))
        _touch_tree(c, tree_id)
    _save_project_snapshot(proj)
    return nid


def update_node_position(node_id, x, y):
    ensure_relation_schema()
    with connect() as c:
        row = c.execute('SELECT tree_id FROM relation_nodes WHERE node_id=?', (str(node_id),)).fetchone()
        if not row:
            return False
        c.execute('UPDATE relation_nodes SET x=?, y=? WHERE node_id=?', (float(x), float(y), str(node_id)))
        _touch_tree(c, row['tree_id'])
        proj = _project_for_tree(c, row['tree_id'])
    _save_project_snapshot(proj)
    return True


def bulk_update_positions(tree_id, positions):
    """يحفظ مواقع عدة عقد دفعة واحدة: positions = {node_id: (x, y)}."""
    ensure_relation_schema()
    if not positions:
        return False
    with connect() as c:
        c.executemany(
            'UPDATE relation_nodes SET x=?, y=? WHERE tree_id=? AND node_id=?',
            [(float(xy[0]), float(xy[1]), str(tree_id), str(nid)) for nid, xy in positions.items()]
        )
        _touch_tree(c, tree_id)
        proj = _project_for_tree(c, tree_id)
    _save_project_snapshot(proj)
    return True


def clear_positions(tree_id):
    """يمسح المواقع اليدوية للعقد لإعادة الترتيب التلقائي النظيف."""
    ensure_relation_schema()
    with connect() as c:
        c.execute('UPDATE relation_nodes SET x=NULL, y=NULL WHERE tree_id=?', (str(tree_id),))
        _touch_tree(c, tree_id)
        proj = _project_for_tree(c, tree_id)
    _save_project_snapshot(proj)
    return True


def update_node_meta(node_id, label=None, note=None):
    ensure_relation_schema()
    fields, params = [], []
    if label is not None:
        fields.append('label=?')
        params.append(str(label).strip())
    if note is not None:
        fields.append('note=?')
        params.append(str(note).strip())
    if not fields:
        return False
    params.append(str(node_id))
    with connect() as c:
        row = c.execute('SELECT tree_id FROM relation_nodes WHERE node_id=?', (str(node_id),)).fetchone()
        if not row:
            return False
        c.execute(f'UPDATE relation_nodes SET {", ".join(fields)} WHERE node_id=?', params)
        _touch_tree(c, row['tree_id'])
        proj = _project_for_tree(c, row['tree_id'])
    _save_project_snapshot(proj)
    return True


def relink_node_file(node_id, new_file_path):
    """يحدّث مسار ملف لعقدة مفقودة أو تم نقلها."""
    ensure_relation_schema()
    with connect() as c:
        row = c.execute(
            'SELECT n.tree_id, t.project FROM relation_nodes n JOIN relation_trees t ON t.tree_id=n.tree_id WHERE n.node_id=?',
            (str(node_id),)
        ).fetchone()
        if not row:
            return False
        proj = row['project']
        resolved = str(_resolve_input_path(proj, new_file_path))
        rel = _compute_rel_path(proj, resolved)
        c.execute('UPDATE relation_nodes SET file_path=?, rel_path=? WHERE node_id=?', (resolved, rel, str(node_id)))
        _touch_tree(c, row['tree_id'])
    _save_project_snapshot(proj)
    return True


def delete_node(tree_id, node_id):
    """يحذف عقدة وكل الروابط المتصلة بها داخل الشجرة، ويختار جذرًا بديلًا لو حُذف الجذر."""
    ensure_relation_schema()
    with connect() as c:
        proj = _project_for_tree(c, tree_id)
        c.execute(
            'DELETE FROM relation_edges WHERE tree_id=? AND (source_id=? OR target_id=?)',
            (str(tree_id), str(node_id), str(node_id))
        )
        c.execute('DELETE FROM relation_nodes WHERE tree_id=? AND node_id=?', (str(tree_id), str(node_id)))
        row = c.execute('SELECT root_node_id FROM relation_trees WHERE tree_id=?', (str(tree_id),)).fetchone()
        if row and row['root_node_id'] == str(node_id):
            nxt = c.execute(
                'SELECT node_id FROM relation_nodes WHERE tree_id=? ORDER BY created_at LIMIT 1',
                (str(tree_id),)
            ).fetchone()
            c.execute('UPDATE relation_trees SET root_node_id=? WHERE tree_id=?',
                      (nxt['node_id'] if nxt else None, str(tree_id)))
        _touch_tree(c, tree_id)
    _save_project_snapshot(proj)
    return True


def _insert_edge_conn(c, tree_id, source_id, target_id, relation_type=DEFAULT_RELATION, note='', color=None):
    if str(source_id) == str(target_id):
        raise ValueError('لا يمكن ربط العقدة بنفسها.')
    rtype = str(relation_type or DEFAULT_RELATION).strip() or DEFAULT_RELATION
    exists = c.execute(
        'SELECT edge_id FROM relation_edges WHERE tree_id=? AND source_id=? AND target_id=? AND relation_type=?',
        (str(tree_id), str(source_id), str(target_id), rtype)
    ).fetchone()
    if exists:
        return exists['edge_id']
    eid = _new_id('edge')
    c.execute(
        'INSERT INTO relation_edges(edge_id,tree_id,source_id,target_id,relation_type,note,color,created_at) '
        'VALUES(?,?,?,?,?,?,?,?)',
        (eid, str(tree_id), str(source_id), str(target_id), rtype, str(note or '').strip(),
         color or relation_color(rtype), _now_text())
    )
    return eid


def add_edge(tree_id, source_id, target_id, relation_type=DEFAULT_RELATION, note='', color=None):
    ensure_relation_schema()
    with connect() as c:
        valid = c.execute(
            'SELECT COUNT(*) FROM relation_nodes WHERE tree_id=? AND node_id IN (?,?)',
            (str(tree_id), str(source_id), str(target_id))
        ).fetchone()[0]
        if valid < 2:
            raise ValueError('كلتا العقدتين يجب أن تنتميا إلى نفس الشجرة.')
        eid = _insert_edge_conn(c, tree_id, source_id, target_id, relation_type=relation_type, note=note, color=color)
        _touch_tree(c, tree_id)
        proj = _project_for_tree(c, tree_id)
    _save_project_snapshot(proj)
    return eid


def update_edge(edge_id, relation_type=None, note=None, color=None, reverse=False):
    ensure_relation_schema()
    with connect() as c:
        row = c.execute('SELECT * FROM relation_edges WHERE edge_id=?', (str(edge_id),)).fetchone()
        if not row:
            return False
        new_type = str(relation_type).strip() if relation_type is not None else row['relation_type']
        if not new_type:
            new_type = DEFAULT_RELATION
        new_note = str(note).strip() if note is not None else row['note']
        new_color = color if color is not None else relation_color(new_type)
        src, dst = (row['target_id'], row['source_id']) if reverse else (row['source_id'], row['target_id'])
        c.execute(
            'UPDATE relation_edges SET source_id=?, target_id=?, relation_type=?, note=?, color=? WHERE edge_id=?',
            (src, dst, new_type, new_note, new_color, str(edge_id))
        )
        _touch_tree(c, row['tree_id'])
        proj = _project_for_tree(c, row['tree_id'])
    _save_project_snapshot(proj)
    return True


def delete_edge(edge_id):
    ensure_relation_schema()
    with connect() as c:
        row = c.execute('SELECT tree_id FROM relation_edges WHERE edge_id=?', (str(edge_id),)).fetchone()
        if not row:
            return False
        c.execute('DELETE FROM relation_edges WHERE edge_id=?', (str(edge_id),))
        _touch_tree(c, row['tree_id'])
        proj = _project_for_tree(c, row['tree_id'])
    _save_project_snapshot(proj)
    return True


# ---------------------------------------------------------------------------
# تصدير / استيراد JSON + استيراد الروابط القديمة + ترحيل إعادة التسمية + النسخ الاحتياطي
# ---------------------------------------------------------------------------
def tree_to_dict(tree_id):
    tree = get_tree(tree_id)
    if not tree:
        return None
    return {
        'schema_version': 1,
        'tree_id': tree['tree_id'],
        'project': tree['project'],
        'name': tree['name'],
        'description': tree.get('description', ''),
        'root_node_id': tree.get('root_node_id'),
        'layout_mode': tree.get('layout_mode', 'horizontal'),
        'created_at': tree.get('created_at', ''),
        'updated_at': tree.get('updated_at', ''),
        'nodes': [
            {
                'node_id': n['node_id'],
                'file_path': n['file_path'],
                'rel_path': n.get('rel_path', ''),
                'label': n.get('label', ''),
                'note': n.get('note', ''),
                'x': n.get('x'),
                'y': n.get('y'),
            }
            for n in tree['nodes']
        ],
        'edges': [
            {
                'edge_id': e['edge_id'],
                'source_id': e['source_id'],
                'target_id': e['target_id'],
                'relation_type': e.get('relation_type', DEFAULT_RELATION),
                'note': e.get('note', ''),
                'color': e.get('color'),
            }
            for e in tree['edges']
        ],
    }


def export_tree_json(tree_id, output_path):
    payload = tree_to_dict(tree_id)
    if payload is None:
        raise ValueError('الشجرة غير موجودة.')
    target = Path(output_path)
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
    return target


def import_tree_json(project, source, preserve_ids=False):
    """يستورد شجرة من ملف JSON أو قاموس، ويعيد tree_id الجديد."""
    ensure_relation_schema()
    if isinstance(source, (str, Path)):
        data = json.loads(Path(source).read_text(encoding='utf-8'))
    elif isinstance(source, dict):
        data = source
    else:
        raise ValueError('صيغة بيانات الشجرة غير صالحة.')

    name = str(data.get('name') or 'شجرة مستوردة').strip() or 'شجرة مستوردة'
    nodes_in = data.get('nodes') or []
    edges_in = data.get('edges') or []
    if not isinstance(nodes_in, list) or not isinstance(edges_in, list):
        raise ValueError('ملف الشجرة لا يحتوي على قوائم nodes و edges صالحة.')

    now = _now_text()
    new_tid = str(data.get('tree_id')) if (preserve_ids and data.get('tree_id')) else _new_id('tree')
    layout_mode = data.get('layout_mode') if data.get('layout_mode') in ('horizontal', 'vertical') else 'horizontal'

    id_map = {}
    with connect() as c:
        if preserve_ids and c.execute('SELECT 1 FROM relation_trees WHERE tree_id=?', (new_tid,)).fetchone():
            new_tid = _new_id('tree')
        c.execute(
            'INSERT INTO relation_trees(tree_id,project,name,description,root_node_id,layout_mode,created_at,updated_at) '
            'VALUES(?,?,?,?,?,?,?,?)',
            (new_tid, str(project), name, str(data.get('description') or '').strip(), None, layout_mode, now, now)
        )
        for item in nodes_in:
            if not isinstance(item, dict):
                continue
            old_nid = str(item.get('node_id') or '')
            rel = str(item.get('rel_path') or '').strip()
            fpath = str(item.get('file_path') or '').strip()
            if rel and project:
                resolved = str((storage.LOG / _norm_project(project) / rel.replace('\\', '/')).resolve())
            elif fpath:
                resolved = str(Path(fpath))
                rel = _compute_rel_path(project, resolved)
            else:
                continue
            new_nid = _new_id('node')
            id_map[old_nid] = new_nid
            c.execute(
                'INSERT INTO relation_nodes(node_id,tree_id,file_path,rel_path,label,note,x,y,created_at) '
                'VALUES(?,?,?,?,?,?,?,?,?)',
                (new_nid, new_tid, resolved, rel, str(item.get('label') or ''),
                 str(item.get('note') or ''), item.get('x'), item.get('y'), now)
            )
        old_root = str(data.get('root_node_id') or '')
        new_root = id_map.get(old_root) or (next(iter(id_map.values()), None))
        if new_root:
            c.execute('UPDATE relation_trees SET root_node_id=? WHERE tree_id=?', (new_root, new_tid))

        for item in edges_in:
            if not isinstance(item, dict):
                continue
            src = id_map.get(str(item.get('source_id') or ''))
            dst = id_map.get(str(item.get('target_id') or ''))
            if not src or not dst or src == dst:
                continue
            rtype = str(item.get('relation_type') or DEFAULT_RELATION).strip() or DEFAULT_RELATION
            c.execute(
                'INSERT INTO relation_edges(edge_id,tree_id,source_id,target_id,relation_type,note,color,created_at) '
                'VALUES(?,?,?,?,?,?,?,?)',
                (_new_id('edge'), new_tid, src, dst, rtype, str(item.get('note') or ''),
                 item.get('color') or relation_color(rtype), now)
            )
    _save_project_snapshot(project)
    return new_tid


def import_from_legacy_links(project):
    """يحوّل الروابط البسيطة القديمة (file_links) إلى شجرات علاقات مستقلة دون حذف القديم."""
    ensure_relation_schema()
    pkey = _project_key(project)
    with connect() as c:
        all_rows = c.execute('SELECT project, path1, path2 FROM file_links').fetchall()
        rows = [r for r in all_rows if _project_key(r['project']) == pkey]
    if not rows:
        return []

    adj = {}
    for r in rows:
        p1, p2 = str(r['path1'] or ''), str(r['path2'] or '')
        if not p1 or not p2 or p1 == p2:
            continue
        adj.setdefault(p1, set()).add(p2)
        adj.setdefault(p2, set()).add(p1)

    visited = set()
    created_ids = []
    for start in sorted(adj):
        if start in visited:
            continue
        # BFS لتجميع المكوّن المتصل في شجرة واحدة
        comp = []
        queue = [start]
        visited.add(start)
        while queue:
            cur = queue.pop(0)
            comp.append(cur)
            for nb in sorted(adj.get(cur, ())):
                if nb not in visited:
                    visited.add(nb)
                    queue.append(nb)
        # نختار أكثر ملف ارتباطًا كجذر للشجرة
        root_path = max(comp, key=lambda p: len(adj.get(p, ())))
        tree_name = f'شجرة {Path(root_path).stem}'
        tid = create_tree(project, tree_name, root_file_path=root_path, description='مستوردة من روابط الملفات')
        node_by_path = {root_path: get_tree(tid)['root_node_id']}
        for p in comp:
            if p not in node_by_path:
                node_by_path[p] = add_node(tid, p)
        seen_pairs = set()
        for u in comp:
            for v in sorted(adj.get(u, ())):
                pair = tuple(sorted((u, v)))
                if pair in seen_pairs:
                    continue
                seen_pairs.add(pair)
                src, dst = (u, v) if u == root_path else ((v, u) if v == root_path else (u, v))
                add_edge(tid, node_by_path[src], node_by_path[dst], DEFAULT_RELATION)
        created_ids.append(tid)
    return created_ids


def migrate_renamed_path(project, old_abs, new_abs, old_rel, new_rel):
    """يحدّث مسارات العقد عند إعادة تسمية ملف أو مجلد داخل المشروع."""
    ensure_relation_schema()
    sep = os.sep
    with connect() as c:
        tree_ids = [r['tree_id'] for r in _tree_rows_for_project(c, project)]
        if not tree_ids:
            return 0
        placeholders = ','.join('?' for _ in tree_ids)
        rows = c.execute(
            f'SELECT node_id, file_path, rel_path FROM relation_nodes WHERE tree_id IN ({placeholders})',
            tree_ids
        ).fetchall()
        updated = 0
        old_abs_low = os.path.normcase(str(old_abs))
        old_rel_low = str(old_rel or '').casefold()
        for r in rows:
            fp = str(r['file_path'] or '')
            rp = str(r['rel_path'] or '')
            new_fp, new_rp = fp, rp
            fp_low = os.path.normcase(fp)
            if fp_low == old_abs_low:
                new_fp = str(new_abs)
            elif fp_low.startswith(old_abs_low + os.path.normcase(sep)):
                new_fp = str(new_abs) + fp[len(str(old_abs)):]
            rp_low = rp.casefold()
            if old_rel_low:
                if rp_low == old_rel_low:
                    new_rp = str(new_rel)
                elif rp_low.startswith(old_rel_low + '/'):
                    new_rp = str(new_rel) + rp[len(str(old_rel)):]
            if new_fp != fp or new_rp != rp:
                c.execute('UPDATE relation_nodes SET file_path=?, rel_path=? WHERE node_id=?',
                          (new_fp, new_rp, r['node_id']))
                updated += 1
    if updated:
        _save_project_snapshot(project)
    return updated


def clear_all_relations(project=None):
    """يمسح جميع ارتباطات الملفات وشجرات العلاقات (لمشروع محدد أو لكل المشاريع) دون المساس بالملفات على القرص."""
    ensure_relation_schema()
    with connect() as c:
        if project:
            pkey = _project_key(project)
            tids = [r['tree_id'] for r in _tree_rows_for_project(c, project)]
            if tids:
                ph = ','.join('?' for _ in tids)
                c.execute(f'DELETE FROM relation_edges WHERE tree_id IN ({ph})', tids)
                c.execute(f'DELETE FROM relation_nodes WHERE tree_id IN ({ph})', tids)
                c.execute(f'DELETE FROM relation_trees WHERE tree_id IN ({ph})', tids)
            try:
                fl_projs = {r['project'] for r in c.execute('SELECT DISTINCT project FROM file_links').fetchall() if _project_key(r['project']) == pkey}
                for fp in fl_projs:
                    c.execute('DELETE FROM file_links WHERE project=?', (fp,))
            except sqlite3.OperationalError:
                pass
        else:
            c.execute('DELETE FROM relation_edges')
            c.execute('DELETE FROM relation_nodes')
            c.execute('DELETE FROM relation_trees')
            try:
                c.execute('DELETE FROM file_links')
            except sqlite3.OperationalError:
                pass
    if project:
        _save_project_snapshot(project)
    else:
        try:
            bdir = storage.app_cache_dir('relations_backup')
            for jf in bdir.glob('*.json'):
                jf.unlink(missing_ok=True)
        except Exception:
            pass
    return True


def get_all_project_trees_merged(project):
    """يدمج جميع شجرات المشروع في عرض موحّد واحد لعرض خريطة الملفات المرتبطة كلها معًا."""
    ensure_relation_schema()
    summaries = list_trees(project)
    if not summaries:
        return None
    all_nodes = []
    all_edges = []
    for s in summaries:
        t = get_tree(s['tree_id'])
        if not t:
            continue
        for n in t['nodes']:
            n_copy = dict(n)
            n_copy['tree_name'] = t['name']
            all_nodes.append(n_copy)
        for e in t['edges']:
            e_copy = dict(e)
            e_copy['tree_name'] = t['name']
            all_edges.append(e_copy)
    return {
        'tree_id': '__all__',
        'project': str(project),
        'name': 'شجرة الملفات كلها',
        'description': f'{len(summaries)} شجرة في المشروع',
        'root_node_id': None,
        'layout_mode': 'horizontal',
        'nodes': all_nodes,
        'edges': all_edges,
    }


def export_project_trees(project):
    """يصدّر كل أشجار المشروع كقائمة قواميس للنسخ الاحتياطي (sync_ops)."""
    ensure_relation_schema()
    out = []
    for item in list_trees(project):
        payload = tree_to_dict(item['tree_id'])
        if payload:
            out.append(payload)
    return out


def restore_project_trees(project, payload_list, mode='merge'):
    """يستعيد أشجار المشروع من النسخة الاحتياطية (sync_ops)."""
    ensure_relation_schema()
    if not isinstance(payload_list, list):
        return 0
    if mode == 'overwrite':
        for existing in list_trees(project):
            delete_tree(existing['tree_id'])
    existing_ids = {item['tree_id'] for item in list_trees(project)}
    restored = 0
    for item in payload_list:
        if not isinstance(item, dict):
            continue
        if mode == 'merge' and item.get('tree_id') in existing_ids:
            continue
        try:
            import_tree_json(project, item, preserve_ids=True)
            restored += 1
        except Exception:
            continue
    return restored
