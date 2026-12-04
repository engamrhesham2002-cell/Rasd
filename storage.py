# Rasd - مجلد المشاريع، قاعدة البيانات، تصنيف الملفات، الأيقونات، فلاتر Everything
from common import *

def resolve_app_data_dir():
 """يحدد مجلد بيانات التطبيق الداخلية الدائم في %LOCALAPPDATA%\\Rasd\\.rasd_data (خارج مجلد Log ومجلد التثبيت)."""
 test_home = os.environ.get('RASD_TEST_HOME')
 if test_home:
  d = (Path(os.environ.get('LOCALAPPDATA', test_home)) / 'Rasd' / '.rasd_data').resolve()
  d.mkdir(parents=True, exist_ok=True)
  return d
 target = (Path(os.environ.get('LOCALAPPDATA', str(BASE))) / 'Rasd' / '.rasd_data').resolve()
 try:
  target.mkdir(parents=True, exist_ok=True)
  return target
 except OSError:
  fallback = (BASE / '.rasd_data').resolve()
  fallback.mkdir(parents=True, exist_ok=True)
  return fallback

APP_DATA_DIR = resolve_app_data_dir()
CONFIG_FILE = APP_DATA_DIR / 'config.json'
DB = APP_DATA_DIR / '.office_index.db'

def _legacy_config_file():
 return Path(os.environ.get('LOCALAPPDATA', str(BASE))) / 'Rasd' / 'config.json'

def resolve_project_root():
 base_dir = Path(os.environ.get('LOCALAPPDATA', str(BASE))) / 'Rasd'
 config_file = CONFIG_FILE
 legacy_config = _legacy_config_file()
 if not config_file.exists() and legacy_config.is_file():
  try:
   config_file.parent.mkdir(parents=True, exist_ok=True)
   shutil.copy2(str(legacy_config), str(config_file))
  except OSError:
   config_file = legacy_config
 if config_file.exists():
  try:
   import json
   data = json.loads(config_file.read_text(encoding='utf-8'))
   if data.get('custom_log_path'):
    custom_path = Path(data['custom_log_path']).resolve()
    custom_path.mkdir(parents=True, exist_ok=True)
    return custom_path
  except Exception: pass
 root = (base_dir / 'Log').resolve()
 root.mkdir(parents=True, exist_ok=True)
 return root

LOG = resolve_project_root()

def app_cache_dir(name):
 """يعيد مجلد كاش/بيانات فرعي داخل APP_DATA_DIR مع إنشائه تلقائيًا."""
 d = APP_DATA_DIR / str(name)
 d.mkdir(parents=True, exist_ok=True)
 return d

def _migrate_legacy_logs():
 """ترحيل ملفات rasd.log المتبقية من LOG إلى APP_DATA_DIR."""
 try:
  if not LOG.is_dir() or LOG.resolve() == APP_DATA_DIR.resolve():
   return
  APP_DATA_DIR.mkdir(parents=True, exist_ok=True)
  for src in LOG.glob('rasd.log*'):
   if not src.is_file():
    continue
   dst = APP_DATA_DIR / src.name
   try:
    if not dst.exists():
     shutil.copy2(str(src), str(dst))
    src.unlink()
   except OSError:
    pass
 except OSError:
  pass

def _migrate_legacy_app_data():
 """ترحيل آمن لمرة واحدة لبيانات التطبيق الداخلية إلى APP_DATA_DIR (من LOG أو مسار التثبيت أو LocalAppData\\Rasd)."""
 _migrate_legacy_logs()
 if DB.exists():
  return False
 # البحث بالترتيب عن قاعدة البيانات الأقدم في مسارات الإصدارات السابقة
 if os.environ.get('RASD_TEST_HOME'):
  search_places = ((LOG, True),)
 else:
  local_rasd = (Path(os.environ.get('LOCALAPPDATA', str(BASE))) / 'Rasd').resolve()
  base_data = (BASE / '.rasd_data').resolve()
  search_places = ((LOG, True), (local_rasd, False), (base_data, False))
 candidates = []
 for cand_dir, clean_src in search_places:
  try:
   if cand_dir.resolve() == APP_DATA_DIR.resolve():
    continue
  except OSError:
   continue
  if (cand_dir / '.office_index.db').is_file():
   candidates.append((cand_dir, clean_src))
 if not candidates:
  return False
 src_root, clean_source = candidates[0]
 legacy_db = src_root / '.office_index.db'
 APP_DATA_DIR.mkdir(parents=True, exist_ok=True)
 migrated_db = False
 for suffix in ('', '-wal', '-shm'):
  src = src_root / f'.office_index.db{suffix}'
  dst = APP_DATA_DIR / f'.office_index.db{suffix}'
  if src.is_file() and not dst.exists():
   try:
    shutil.copy2(str(src), str(dst))
    if suffix == '':
     migrated_db = True
    if clean_source:
     try:
      src.unlink()
     except OSError:
      pass
   except OSError:
    pass
 dir_map = (
  ('.preview_cache', '.preview_cache'),
  ('.everything_data', '.everything_data'),
  ('.recycle_bin', '.recycle_bin'),
  ('.project_covers', '.project_covers'),
  ('.covers', '.project_covers'),
  ('.workspace_icons', '.workspace_icons'),
  ('bookmark_icons', 'bookmark_icons'),
  ('everything_data', 'everything_data'),
  ('relations_backup', 'relations_backup'),
 )
 for src_name, dst_name in dir_map:
  src_dir = src_root / src_name
  dst_dir = APP_DATA_DIR / dst_name
  if src_dir.is_dir():
   try:
    shutil.copytree(str(src_dir), str(dst_dir), dirs_exist_ok=True)
    if clean_source:
     shutil.rmtree(str(src_dir), ignore_errors=True)
   except OSError:
    pass
 if migrated_db and DB.is_file():
  try:
   with sqlite3.connect(DB, timeout=30.0) as c:
    for table, col in (('project_covers', 'path'), ('recycle_bin', 'bin_path')):
     try:
      rows = c.execute(f'SELECT rowid, {col} FROM {table}').fetchall()
      for rid, old_val in rows:
       if not old_val:
        continue
       p = Path(old_val)
       new_val = None
       if table == 'project_covers':
        cand = APP_DATA_DIR / '.project_covers' / p.name
        if cand.is_file():
         new_val = str(cand)
       elif table == 'recycle_bin':
        for old_bin in (src_root / '.recycle_bin', LOG / '.recycle_bin'):
         try:
          rel = p.relative_to(old_bin)
          new_val = str(APP_DATA_DIR / '.recycle_bin' / rel)
          break
         except ValueError:
          continue
       if new_val and new_val != old_val:
        c.execute(f'UPDATE {table} SET {col}=? WHERE rowid=?', (new_val, rid))
     except sqlite3.OperationalError:
      pass
  except sqlite3.Error:
   pass
 return migrated_db

def is_project_path(path):
 try:
  return Path(path).resolve() != LOG.resolve() and Path(path).resolve().is_relative_to(LOG.resolve())
 except (OSError, ValueError, AttributeError):
  return False

def is_task_internal_artifact(path):
 try:
  p = Path(path); parts = [part.casefold() for part in p.parts]; in_task_folder = any(part.startswith('مهام ') for part in parts)
  return in_task_folder and p.name.startswith('مهمة-') and p.suffix.casefold() in ('.json', '.md')
 except (OSError, TypeError, ValueError):
  return False

GROUPS = {'لوحات CAD': {'.dwg', '.dxf'}, 'PDF': {'.pdf'}, 'Excel': {'.xlsx', '.xls', '.xlsm', '.xlsb', '.csv', '.tsv'}, 'Word': {'.doc', '.docx'}, 'الصور': {'.png', '.jpg', '.jpeg', '.bmp', '.gif', '.tif', '.tiff'}, 'أخرى': set()}
EXCEL_PREVIEW_PAGE_SIZE = 100

# استعلام موحّد لصفوف الملفات + هاشتاجاتها (أعمدة محددة بدل f.* لتحسين الأداء)
FILE_ROWS_SQL = ("SELECT f.path,f.rel,f.name,f.ext,f.size,f.mtime,f.last_open,"
                 "group_concat(t.tag,' ') tags FROM files f "
                 "LEFT JOIN tags t ON t.path=f.path WHERE f.project=? GROUP BY f.path")

@contextmanager
def connect():
 # WAL يُفعّل مرة واحدة عند بدء التشغيل (إعداد دائم على مستوى الملف)
 c = sqlite3.connect(DB, timeout=30.0); c.row_factory = sqlite3.Row
 c.execute('PRAGMA synchronous=NORMAL;')
 c.execute('PRAGMA busy_timeout=30000;') # إجبار المحرك على الانتظار 30 ثانية قبل رفض أي أمر
 try:
  yield c; c.commit()
 except Exception:
  c.rollback(); raise
 finally:
  c.close()


def _enable_wal():
 _c = sqlite3.connect(DB, timeout=30.0)
 try:
  _c.execute('PRAGMA journal_mode=WAL;')
 finally:
  _c.close()


def _run_once(conn, key, sql, params=()):
 """ينفّذ migration ثقيلة مرة واحدة فقط ويسجلها في app_settings."""
 if conn.execute('SELECT 1 FROM app_settings WHERE key=?', (key,)).fetchone():
  return
 conn.execute(sql, params)
 conn.execute('INSERT OR REPLACE INTO app_settings(key,value) VALUES(?,?)', (key, '1'))


_migrate_legacy_app_data()
_enable_wal()


with connect() as c:
 c.executescript('CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY,project TEXT,rel TEXT,name TEXT,ext TEXT,size INTEGER,mtime REAL,last_open TEXT,indexed TEXT); CREATE TABLE IF NOT EXISTS tags(path TEXT,tag TEXT,PRIMARY KEY(path,tag)); CREATE TABLE IF NOT EXISTS file_tag_catalog(project TEXT,tag TEXT,created TEXT,PRIMARY KEY(project,tag)); CREATE TABLE IF NOT EXISTS folder_tags(project TEXT,path TEXT,tag TEXT,created TEXT,PRIMARY KEY(project,path,tag)); CREATE TABLE IF NOT EXISTS extension_colors(ext TEXT PRIMARY KEY,accent TEXT UNIQUE,soft TEXT); CREATE TABLE IF NOT EXISTS search_history(project TEXT,query TEXT,mode TEXT,searched_at TEXT,PRIMARY KEY(project,query,mode)); CREATE TABLE IF NOT EXISTS saved_searches(project TEXT,query TEXT,mode TEXT,created TEXT,PRIMARY KEY(project,query,mode)); CREATE TABLE IF NOT EXISTS project_search_state(project TEXT PRIMARY KEY,query TEXT,mode TEXT,file_type TEXT); CREATE TABLE IF NOT EXISTS favorites(project TEXT,path TEXT,kind TEXT,created TEXT,PRIMARY KEY(project,path)); CREATE TABLE IF NOT EXISTS project_view_state(project TEXT PRIMARY KEY,current_rel TEXT,mode TEXT,folder_filter TEXT,project_filter TEXT,discipline TEXT,sort_col TEXT,sort_desc INTEGER,column_widths TEXT,tag_filter TEXT); CREATE TABLE IF NOT EXISTS file_changes(id INTEGER PRIMARY KEY AUTOINCREMENT,project TEXT,path TEXT,kind TEXT,changed_at TEXT); CREATE INDEX IF NOT EXISTS idx_changes_project ON file_changes(project,changed_at); CREATE TABLE IF NOT EXISTS project_visits(project TEXT PRIMARY KEY,last_visit TEXT); CREATE TABLE IF NOT EXISTS file_open_history(id INTEGER PRIMARY KEY AUTOINCREMENT,project TEXT NOT NULL,path TEXT NOT NULL,opened_at TEXT NOT NULL,UNIQUE(project,path,opened_at)); CREATE INDEX IF NOT EXISTS idx_open_history_project ON file_open_history(project,opened_at); CREATE TABLE IF NOT EXISTS project_scan_state(project TEXT PRIMARY KEY,initial_scan_done INTEGER NOT NULL DEFAULT 0); CREATE TABLE IF NOT EXISTS activity_log(id INTEGER PRIMARY KEY AUTOINCREMENT,project TEXT NOT NULL,action TEXT NOT NULL,details TEXT NOT NULL,path TEXT,occurred_at TEXT NOT NULL); CREATE TABLE IF NOT EXISTS tasks(id INTEGER PRIMARY KEY AUTOINCREMENT,title TEXT NOT NULL,description TEXT NOT NULL DEFAULT \'\',project TEXT NOT NULL DEFAULT \'\',due_date TEXT,start_time TEXT,end_time TEXT,priority INTEGER NOT NULL DEFAULT 2,tags TEXT NOT NULL DEFAULT \'\',created_at TEXT NOT NULL,updated_at TEXT NOT NULL,completed_at TEXT,attachments TEXT NOT NULL DEFAULT \'[]\',document_rel TEXT); CREATE INDEX IF NOT EXISTS idx_tasks_project_due ON tasks(project,due_date,completed_at); CREATE INDEX IF NOT EXISTS idx_tasks_completed ON tasks(completed_at,updated_at); CREATE TABLE IF NOT EXISTS workspace_tools(id INTEGER PRIMARY KEY AUTOINCREMENT, project TEXT NOT NULL, title TEXT NOT NULL, kind TEXT NOT NULL, path TEXT NOT NULL);')
 c.executescript('''
 CREATE TRIGGER IF NOT EXISTS ignore_dot_tasks_insert BEFORE INSERT ON files WHEN NEW.rel = '.tasks' OR NEW.rel LIKE '.tasks/%' OR NEW.rel LIKE '%/.tasks/%' OR NEW.rel LIKE '%/.tasks' BEGIN SELECT RAISE(IGNORE); END;
 CREATE TRIGGER IF NOT EXISTS ignore_dot_tasks_update BEFORE UPDATE ON files WHEN NEW.rel = '.tasks' OR NEW.rel LIKE '.tasks/%' OR NEW.rel LIKE '%/.tasks/%' OR NEW.rel LIKE '%/.tasks' BEGIN SELECT RAISE(IGNORE); END;
 ''')
 c.execute('CREATE INDEX IF NOT EXISTS idx_files_project_rel ON files(project, rel)')
 c.execute('CREATE INDEX IF NOT EXISTS idx_activity_project_time ON activity_log(project, occurred_at)')
 c.execute('CREATE TABLE IF NOT EXISTS app_settings(key TEXT PRIMARY KEY,value TEXT NOT NULL)')
 _run_once(c, 'migration_cleanup_dot_tasks_v1', "DELETE FROM files WHERE rel = '.tasks' OR rel LIKE '.tasks/%' OR rel LIKE '%/.tasks/%' OR rel LIKE '%/.tasks'")

try:
 with connect() as c:
  c.execute('SELECT bin_path FROM recycle_bin LIMIT 1')
except sqlite3.OperationalError:
 with connect() as c:
  c.execute('DROP TABLE IF EXISTS recycle_bin')
  c.execute('CREATE TABLE recycle_bin(id INTEGER PRIMARY KEY AUTOINCREMENT, project TEXT, original_path TEXT, bin_path TEXT, deleted_at TEXT)')

with connect() as c:
 c.execute('CREATE TABLE IF NOT EXISTS file_links(project TEXT, path1 TEXT, path2 TEXT, PRIMARY KEY(path1, path2))')

with connect() as c:
 task_columns = {r['name'] for r in c.execute('PRAGMA table_info(tasks)')}
 for column in ('start_time', 'end_time', 'rich_text', 'attachments', 'document_rel', 'document_mtime', 'subtasks', 'recurrence'):
  if column not in task_columns:
   c.execute(f'ALTER TABLE tasks ADD COLUMN {column} TEXT')
 c.execute('CREATE INDEX IF NOT EXISTS idx_tasks_status_due_project ON tasks(completed_at,due_date,project,priority,start_time)')
 c.execute('CREATE INDEX IF NOT EXISTS idx_tasks_project_status_due ON tasks(project,completed_at,due_date,priority,start_time)')
with connect() as c:
 view_columns = {r['name'] for r in c.execute('PRAGMA table_info(project_view_state)')}
 if 'tag_filter' not in view_columns:
  c.execute('ALTER TABLE project_view_state ADD COLUMN tag_filter TEXT')
with connect() as c:
 _run_once(c, 'migration_open_history_backfill_v1', "insert or ignore into file_open_history(project,path,opened_at) select project,path,last_open from files where coalesce(last_open,'')<>''")
try:
 with connect() as c:
  c.executescript("CREATE VIRTUAL TABLE IF NOT EXISTS task_fts USING fts5(title,description,project,tags,content='tasks',content_rowid='id'); CREATE TRIGGER IF NOT EXISTS task_fts_ai AFTER INSERT ON tasks BEGIN INSERT INTO task_fts(rowid,title,description,project,tags) VALUES(new.id,new.title,new.description,new.project,new.tags); END; CREATE TRIGGER IF NOT EXISTS task_fts_ad AFTER DELETE ON tasks BEGIN INSERT INTO task_fts(task_fts,rowid,title,description,project,tags) VALUES('delete',old.id,old.title,old.description,old.project,old.tags); END; CREATE TRIGGER IF NOT EXISTS task_fts_au AFTER UPDATE OF title,description,project,tags ON tasks BEGIN INSERT INTO task_fts(task_fts,rowid,title,description,project,tags) VALUES('delete',old.id,old.title,old.description,old.project,old.tags); INSERT INTO task_fts(rowid,title,description,project,tags) VALUES(new.id,new.title,new.description,new.project,new.tags); END;")
  if not c.execute("SELECT 1 FROM app_settings WHERE key='task_fts_initialized'").fetchone():
   c.execute("INSERT INTO task_fts(task_fts) VALUES('rebuild')")
   c.execute("INSERT INTO app_settings(key,value) VALUES('task_fts_initialized','1')")
except sqlite3.OperationalError:
 pass

def stamp(t):
 try: return datetime.fromtimestamp(t).strftime('%Y-%m-%d %H:%M')
 except: return '—'


def get_app_setting(key, default=None):
 """يقرأ إعدادًا محفوظًا من جدول app_settings."""
 try:
  with connect() as c:
   row = c.execute('SELECT value FROM app_settings WHERE key=?', (key,)).fetchone()
   return row['value'] if row is not None else default
 except Exception:
  return default


def set_app_setting(key, value):
 """يحفظ إعدادًا في جدول app_settings (يُنشئه أو يحدّثه)."""
 try:
  with connect() as c:
   c.execute('INSERT OR REPLACE INTO app_settings(key,value) VALUES(?,?)', (str(key), str(value)))
  return True
 except Exception:
  return False


# ---------------------------------------------------------------------------
# صور أغلفة المشاريع المخصصة (كليك يمين على المشروع > اختيار صورة)
# ---------------------------------------------------------------------------
COVERS_DIR = app_cache_dir('.project_covers')
COVER_EXTENSIONS = ('.png', '.jpg', '.jpeg', '.bmp', '.gif', '.webp', '.tif', '.tiff')


def _ensure_covers_table():
 try:
  with connect() as c:
   c.execute('CREATE TABLE IF NOT EXISTS project_covers(project TEXT PRIMARY KEY, path TEXT NOT NULL, created TEXT)')
 except Exception:
  pass


def get_project_cover(project):
 """يرجع مسار صورة الغلاف المخصصة للمشروع إن وُجدت وكانت موجودة على القرص."""
 try:
  with connect() as c:
   row = c.execute('SELECT path FROM project_covers WHERE project=?', (project,)).fetchone()
  if not row:
   return None
  path = Path(row['path'])
  if path.is_file():
   return path
  fallback = COVERS_DIR / path.name
  return fallback if fallback.is_file() else None
 except Exception:
  return None


def set_project_cover(project, source_path):
 """ينسخ الصورة المختارة إلى مجلد أغلفة المشاريع ويسجلها للمشروع. يرجع المسار الجديد."""
 source = Path(source_path)
 if not source.is_file():
  raise FileNotFoundError(str(source))
 ext = source.suffix.lower()
 if ext not in COVER_EXTENSIONS:
  ext = '.png'
 _ensure_covers_table()
 COVERS_DIR.mkdir(parents=True, exist_ok=True)
 safe_name = ''.join(ch if ch.isalnum() or ch in ('-', '_') else '_' for ch in str(project))[:80] or 'project'
 target = COVERS_DIR / f'{safe_name}{ext}'
 for old in COVERS_DIR.glob(f'{safe_name}.*'):
  if old.resolve() != target.resolve():
   try: old.unlink()
   except OSError: pass
 shutil.copy2(str(source), str(target))
 with connect() as c:
  c.execute('INSERT OR REPLACE INTO project_covers(project,path,created) VALUES(?,?,?)',
            (project, str(target), stamp(time.time())))
 return target


def clear_project_cover(project):
 """يحذف صورة الغلاف المخصصة للمشروع (الملف والسجل)."""
 try:
  with connect() as c:
   row = c.execute('SELECT path FROM project_covers WHERE project=?', (project,)).fetchone()
   c.execute('DELETE FROM project_covers WHERE project=?', (project,))
  if row:
   try: Path(row['path']).unlink()
   except OSError: pass
  return True
 except Exception:
  return False

def sizefmt(n):
 for u in ('B', 'KB', 'MB', 'GB'):
  if n < 1024: return f'{n:.0f} {u}'
  n /= 1024
 return f'{n:.1f} TB'

def classify(ext):
 ext = (ext or '').lower()
 if ext and not ext.startswith('.'): ext = '.' + ext
 for k, v in GROUPS.items():
  if k != 'أخرى' and ext in v: return k
 return ext[1:].upper() if ext else 'بدون امتداد'

HISTORY_RETENTION_DAYS = 365
HISTORY_MAX_ROWS = {'file_changes': 200000, 'activity_log': 200000, 'file_open_history': 200000}

def cleanup_history(days=HISTORY_RETENTION_DAYS, force=False):
 """يحذف سجلات التغييرات/النشاط/الفتح القديمة مرة واحدة يوميًا للحفاظ على حجم القاعدة."""
 today = datetime.now().strftime('%Y-%m-%d')
 removed = 0
 with connect() as c:
  if not force:
   row = c.execute("select value from app_settings where key='last_history_cleanup'").fetchone()
   if row and row[0] == today: return 0
  cutoff = stamp(time.time() - days * 86400)
  for table, column in (('file_changes', 'changed_at'), ('activity_log', 'occurred_at'), ('file_open_history', 'opened_at'), ('search_history', 'searched_at')):
   try:
    cur = c.execute(f'DELETE FROM {table} WHERE {column} < ?', (cutoff,))
    removed += max(0, cur.rowcount)
   except sqlite3.OperationalError:
    pass
  for table, limit in HISTORY_MAX_ROWS.items():
   try:
    cur = c.execute(f'DELETE FROM {table} WHERE id <= (SELECT id FROM {table} ORDER BY id DESC LIMIT 1 OFFSET ?)', (limit - 1,))
    removed += max(0, cur.rowcount)
   except sqlite3.OperationalError:
    pass
  c.execute("insert or replace into app_settings(key,value) values('last_history_cleanup',?)", (today,))
 return removed

def cleanup_orphans(force=False):
 """يحذف بقايا الملفات المحذوفة (روابط، مفضلة، هاشتاجات مجلدات) للمشاريع المفحوصة بالكامل."""
 today = datetime.now().strftime('%Y-%m-%d')
 removed = 0
 with connect() as c:
  if not force:
   row = c.execute("select value from app_settings where key='last_orphan_cleanup'").fetchone()
   if row and row[0] == today: return 0
  projects = [r[0] for r in c.execute('select project from project_scan_state where initial_scan_done=1').fetchall()]
  for project in projects:
   root = LOG / project
   if not root.is_dir(): continue
   try:
    cur = c.execute(
     'delete from file_links where project=? and (lower(path1) not in (select lower(path) from files where project=?) or lower(path2) not in (select lower(path) from files where project=?))',
     (project, project, project))
    removed += max(0, cur.rowcount)
   except sqlite3.OperationalError:
    pass
   try:
    cur = c.execute(
     "delete from favorites where project=? and kind='file' and lower(path) not in (select lower(path) from files where project=?)",
     (project, project))
    removed += max(0, cur.rowcount)
   except sqlite3.OperationalError:
    pass
   try:
    stale = [r[0] for r in c.execute('select path from folder_tags where project=? group by path', (project,)).fetchall() if not (root / str(r[0] or '')).is_dir()]
    if stale:
     c.executemany('delete from folder_tags where project=? and path=?', [(project, p) for p in stale])
     removed += len(stale)
   except (sqlite3.OperationalError, OSError):
    pass
  c.execute("insert or replace into app_settings(key,value) values('last_orphan_cleanup',?)", (today,))
 try:
  import cad_engine as ce
  removed += ce.prune_cad_cache()
 except Exception:
  pass
 return removed

def file_icon(path, is_dir=False):
 if is_dir: return '📁'
 ext = Path(path).suffix.lower()
 return {'.pdf': '📕', '.xlsx': '📗', '.xls': '📗', '.xlsm': '📗', '.csv': '📗', '.doc': '📘', '.docx': '📘', '.dwg': '📐', '.dxf': '📐', '.png': '🖼', '.jpg': '🖼', '.jpeg': '🖼', '.bmp': '🖼'}.get(ext, '📄')

def type_icon(kind):
 return {'لوحات CAD': '📐', 'PDF': '📕', 'Excel': '📗', 'Word': '📘', 'الصور': '🖼', 'أخرى': '📄'}.get(kind, '📄')

def tag_badges(value):
 tags = [x for x in (value or '').split() if x]
 out = []
 for i, tag in enumerate(tags):
  key = tag.casefold()
  if any(k in key for k in ('ري', 'irrig')): dot = '🟢'
  elif 'زراع' in key: dot = '🟡'
  elif 'صح' in key or 'sewag' in key: dot = '🔵'
  elif 'مطر' in key or 'storm' in key: dot = '🟣'
  elif 'معتمد' in key or 'approved' in key: dot = '✅'
  else: dot = ('🟦', '🟠', '🟣', '🟢')[i % 4]
  out.append(f'{dot} {tag}')
 return '   '.join(out)

FILTER_COLUMNS = ['Name', 'Case', 'Whole Word', 'Path', 'Diacritics', 'Prefix', 'Suffix', 'Ignore Punctuation', 'Ignore Whitespace', 'Regex', 'Search', 'Columns', 'Sort', 'Descending', 'View', 'Macro', 'Key']

def sync_everything_filters(data, instance, extensions):
 path = data / f'Filters-{instance}.csv'; rows = []
 if path.exists():
  for encoding in ('utf-8-sig', 'mbcs', 'cp1252'):
   try:
    with path.open('r', encoding=encoding, newline='') as f: rows = list(csv.reader(f))
    break
   except (UnicodeError, OSError, csv.Error): rows = []
 if rows and rows[0] and rows[0][0].strip().casefold() == 'name': rows = rows[1:]
 managed = '[Project Type] '
 preserved = [row for row in rows if not (row and row[0].startswith(managed))]
 for ext in sorted({e.lower().lstrip('.') for e in extensions if e and e.startswith('.') and e[1:].replace('_', '').replace('-', '').replace('.', '').isalnum()}):
  macro = 'ol_' + ''.join(ch if ch.isalnum() else '_' for ch in ext)
  preserved.append([managed + ext.upper() + f' (*.{ext})', 0, 0, 0, 0, 0, 0, 0, 0, 0, 'ext:' + ext, '', '', 0, '', macro, ''])
 temp = path.with_suffix('.csv.tmp')
 with temp.open('w', encoding='utf-8-sig', newline='') as f:
  writer = csv.writer(f, lineterminator='\n'); writer.writerow(FILTER_COLUMNS); writer.writerows((row + [''] * len(FILTER_COLUMNS))[:len(FILTER_COLUMNS)] for row in preserved)
 temp.replace(path)