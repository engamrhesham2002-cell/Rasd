# Rasd - متصفح وفاحص الملفات المضغوطة (ZIP / RAR / 7Z / TAR / GZ) وفتح محتواها مباشرةً
import hashlib
import os
import shutil
import subprocess
import tarfile
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path

from common import *
from storage import *

ARCHIVE_EXTENSIONS = frozenset({
    '.zip', '.rar', '.7z', '.tar', '.tgz', '.gz', '.bz2', '.xz',
})


def is_archive_file(path):
    try:
        return Path(path).suffix.lower() in ARCHIVE_EXTENSIONS
    except Exception:
        return False


@dataclass
class ArchiveEntry:
    inner_path: str      # المسار الداخلي بصيغة POSIX (بدون / في البداية أو النهاية)
    name: str
    is_dir: bool
    size: int = 0
    mtime: str = ''


def _find_7z_exe():
    candidates = [
        shutil.which('7z'),
        shutil.which('7z.exe'),
        r'C:\Program Files\7-Zip\7z.exe',
        r'C:\Program Files (x86)\7-Zip\7z.exe',
    ]
    for c in candidates:
        if c and Path(c).is_file():
            return Path(c)
    return None


def _find_unrar_exe():
    candidates = [
        shutil.which('UnRAR.exe'),
        shutil.which('unrar'),
        r'C:\Program Files\WinRAR\UnRAR.exe',
        r'C:\Program Files\WinRAR\WinRAR.exe',
        r'C:\Program Files (x86)\WinRAR\UnRAR.exe',
    ]
    for c in candidates:
        if c and Path(c).is_file():
            return Path(c)
    return None


def _normalize_entries(raw_entries):
    """يرتّب المدخلات ويضمن وجود المجلدات الأبوية كمدخلات صريحة للتنقل الهرمي."""
    seen = {}
    for ent in raw_entries:
        norm = str(ent.inner_path or '').replace('\\', '/').strip('/')
        if not norm:
            continue
        parts = [pt for pt in norm.split('/') if pt and pt != '.']
        if not parts:
            continue
        for idx in range(len(parts) - 1):
            parent_p = '/'.join(parts[:idx + 1])
            if parent_p not in seen:
                seen[parent_p] = ArchiveEntry(parent_p, parts[idx], True, 0, ent.mtime)
        full_p = '/'.join(parts)
        if full_p not in seen or not ent.is_dir:
            seen[full_p] = ArchiveEntry(full_p, parts[-1], ent.is_dir, ent.size, ent.mtime)
    return list(seen.values())


def list_archive_entries(archive_path, password=''):
    """يقرأ قائمة جميع الملفات والمجلدات داخل الأرشيف بمختلف الصيغ."""
    p = Path(archive_path)
    if not p.is_file():
        raise FileNotFoundError(str(p))
    ext = p.suffix.lower()
    raw = []

    if ext == '.zip':
        with zipfile.ZipFile(str(p), 'r') as zf:
            for info in zf.infolist():
                dt = ''
                try:
                    dt = f'{info.date_time[0]:04d}-{info.date_time[1]:02d}-{info.date_time[2]:02d} {info.date_time[3]:02d}:{info.date_time[4]:02d}'
                except Exception:
                    pass
                is_d = info.is_dir() if hasattr(info, 'is_dir') else str(info.filename).endswith('/')
                raw.append(ArchiveEntry(info.filename, Path(info.filename).name, is_d, int(info.file_size or 0), dt))
        return _normalize_entries(raw)

    if ext in ('.tar', '.tgz', '.gz', '.bz2', '.xz') and tarfile.is_tarfile(str(p)):
        with tarfile.open(str(p), 'r:*') as tf:
            for m in tf.getmembers():
                raw.append(ArchiveEntry(m.name, Path(m.name).name, m.isdir(), int(m.size or 0), ''))
        return _normalize_entries(raw)

    exe_7z = _find_7z_exe()
    if exe_7z:
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        cmd = [str(exe_7z), 'l', '-slt', '-sccUTF-8']
        if password:
            cmd.append(f'-p{password}')
        else:
            cmd.append('-p-')
        cmd.append(str(p))
        res = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=30, creationflags=flags)
        cur = {}
        in_body = False
        for line in res.stdout.splitlines():
            if line.strip() == '----------':
                in_body = True
                continue
            if not in_body:
                continue
            if not line.strip():
                if cur.get('Path'):
                    ip = cur['Path']
                    is_d = ('D' in cur.get('Attributes', '')) or cur.get('Folder', '') == '+'
                    sz = int(cur.get('Size') or 0) if (cur.get('Size') or '').isdigit() else 0
                    mt = (cur.get('Modified') or '')[:16]
                    raw.append(ArchiveEntry(ip, Path(ip).name, is_d, sz, mt))
                cur = {}
                continue
            if ' = ' in line:
                k, v = line.split(' = ', 1)
                cur[k.strip()] = v.strip()
        if cur.get('Path'):
            ip = cur['Path']
            is_d = ('D' in cur.get('Attributes', '')) or cur.get('Folder', '') == '+'
            sz = int(cur.get('Size') or 0) if (cur.get('Size') or '').isdigit() else 0
            mt = (cur.get('Modified') or '')[:16]
            raw.append(ArchiveEntry(ip, Path(ip).name, is_d, sz, mt))
        if raw or res.returncode == 0:
            return _normalize_entries(raw)

    # بديل tar.exe المدمج في Windows 11/10 لقراءة RAR/7Z/TAR
    bsdtar = shutil.which('tar')
    if bsdtar:
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        res = subprocess.run([bsdtar, '-tf', str(p)], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=30, creationflags=flags)
        if res.returncode == 0:
            for line in res.stdout.splitlines():
                line = line.strip()
                if line:
                    raw.append(ArchiveEntry(line, Path(line).name, line.endswith('/'), 0, ''))
            return _normalize_entries(raw)

    raise RuntimeError('تعذر قراءة هذا الأرشيف؛ تأكد من توفر 7-Zip أو صحة الملف.')


def extract_archive_entry(archive_path, inner_path, dest_dir, password=''):
    """يستخرج ملفًا محددًا (أو مجلدًا) من الأرشيف بأمان (حماية من Zip-Slip) ويعيد مساره المستخرج."""
    p = Path(archive_path)
    out_root = Path(dest_dir).resolve()
    out_root.mkdir(parents=True, exist_ok=True)
    clean_inner = str(inner_path or '').replace('\\', '/').strip('/')
    safe_rel = Path(*[pt for pt in clean_inner.split('/') if pt and pt not in ('.', '..')])
    target = (out_root / safe_rel).resolve()
    target.relative_to(out_root)

    ext = p.suffix.lower()
    pwd_bytes = password.encode('utf-8') if password else None

    if ext == '.zip':
        with zipfile.ZipFile(str(p), 'r') as zf:
            for info in zf.infolist():
                norm = info.filename.replace('\\', '/').strip('/')
                if norm == clean_inner or norm.startswith(clean_inner + '/'):
                    rel = Path(*[pt for pt in norm.split('/') if pt and pt not in ('.', '..')])
                    dest_f = (out_root / rel).resolve()
                    dest_f.relative_to(out_root)
                    if norm.endswith('/') or (hasattr(info, 'is_dir') and info.is_dir()):
                        dest_f.mkdir(parents=True, exist_ok=True)
                    else:
                        dest_f.parent.mkdir(parents=True, exist_ok=True)
                        with zf.open(info, 'r', pwd=pwd_bytes) as src, open(dest_f, 'wb') as dst:
                            shutil.copyfileobj(src, dst)
        return target

    if ext in ('.tar', '.tgz', '.gz', '.bz2', '.xz') and tarfile.is_tarfile(str(p)):
        with tarfile.open(str(p), 'r:*') as tf:
            for m in tf.getmembers():
                norm = m.name.replace('\\', '/').strip('/')
                if norm == clean_inner or norm.startswith(clean_inner + '/'):
                    rel = Path(*[pt for pt in norm.split('/') if pt and pt not in ('.', '..')])
                    dest_f = (out_root / rel).resolve()
                    dest_f.relative_to(out_root)
                    if m.isdir():
                        dest_f.mkdir(parents=True, exist_ok=True)
                    elif m.isfile():
                        dest_f.parent.mkdir(parents=True, exist_ok=True)
                        src = tf.extractfile(m)
                        if src:
                            with src, open(dest_f, 'wb') as dst:
                                shutil.copyfileobj(src, dst)
        return target

    exe_7z = _find_7z_exe()
    if exe_7z:
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        cmd = [str(exe_7z), 'x', '-y', f'-o{out_root}']
        if password:
            cmd.append(f'-p{password}')
        cmd.extend([str(p), clean_inner, f'{clean_inner}/*'])
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60, creationflags=flags, check=False)
        if target.exists():
            return target

    unrar = _find_unrar_exe()
    if unrar and ext == '.rar':
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        cmd = [str(unrar), 'x', '-y']
        if password:
            cmd.append(f'-p{password}')
        cmd.extend([str(p), clean_inner, str(out_root) + os.sep])
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60, creationflags=flags, check=False)
        if target.exists():
            return target

    bsdtar = shutil.which('tar')
    if bsdtar:
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        subprocess.run([bsdtar, '-xf', str(p), '-C', str(out_root), clean_inner],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60, creationflags=flags, check=False)
        if target.exists():
            return target

    raise RuntimeError('تعذر استخراج الملف المحدد من الأرشيف.')


def extract_all_archive(archive_path, dest_dir, password=''):
    """يفك ضغط الأرشيف بالكامل إلى المجلد الهدف بأمان."""
    p = Path(archive_path)
    out_root = Path(dest_dir).resolve()
    out_root.mkdir(parents=True, exist_ok=True)
    ext = p.suffix.lower()

    if ext == '.zip':
        pwd_bytes = password.encode('utf-8') if password else None
        with zipfile.ZipFile(str(p), 'r') as zf:
            for info in zf.infolist():
                norm = info.filename.replace('\\', '/').strip('/')
                if not norm:
                    continue
                rel = Path(*[pt for pt in norm.split('/') if pt and pt not in ('.', '..')])
                dest_f = (out_root / rel).resolve()
                dest_f.relative_to(out_root)
                if info.is_dir() if hasattr(info, 'is_dir') else norm.endswith('/'):
                    dest_f.mkdir(parents=True, exist_ok=True)
                else:
                    dest_f.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info, 'r', pwd=pwd_bytes) as src, open(dest_f, 'wb') as dst:
                        shutil.copyfileobj(src, dst)
        return out_root

    if ext in ('.tar', '.tgz', '.gz', '.bz2', '.xz') and tarfile.is_tarfile(str(p)):
        with tarfile.open(str(p), 'r:*') as tf:
            for m in tf.getmembers():
                norm = m.name.replace('\\', '/').strip('/')
                if not norm:
                    continue
                rel = Path(*[pt for pt in norm.split('/') if pt and pt not in ('.', '..')])
                dest_f = (out_root / rel).resolve()
                dest_f.relative_to(out_root)
                if m.isdir():
                    dest_f.mkdir(parents=True, exist_ok=True)
                elif m.isfile():
                    dest_f.parent.mkdir(parents=True, exist_ok=True)
                    src = tf.extractfile(m)
                    if src:
                        with src, open(dest_f, 'wb') as dst:
                            shutil.copyfileobj(src, dst)
        return out_root

    exe_7z = _find_7z_exe()
    if exe_7z:
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        cmd = [str(exe_7z), 'x', '-y', f'-o{out_root}']
        if password:
            cmd.append(f'-p{password}')
        cmd.append(str(p))
        res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=180, creationflags=flags)
        if res.returncode == 0:
            return out_root

    unrar = _find_unrar_exe()
    if unrar and ext == '.rar':
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        cmd = [str(unrar), 'x', '-y']
        if password:
            cmd.append(f'-p{password}')
        cmd.extend([str(p), str(out_root) + os.sep])
        res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=180, creationflags=flags)
        if res.returncode == 0:
            return out_root

    bsdtar = shutil.which('tar')
    if bsdtar:
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        res = subprocess.run([bsdtar, '-xf', str(p), '-C', str(out_root)],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=180, creationflags=flags)
        if res.returncode == 0:
            return out_root

    raise RuntimeError('تعذر فك ضغط الأرشيف بالكامل.')


class ArchiveBrowserMixin:
    """عارض ومتصفح محتويات الملفات المضغوطة (ZIP / RAR / 7Z / TAR)."""

    def open_archive_viewer(self, path):
        p = Path(path)
        if not p.is_file():
            messagebox.showwarning('غير موجود', f'الملف المضغوط غير موجود:\n{p}', parent=self)
            return

        win = tk.Toplevel(self)
        win.title(f'Rasd // متصفح الأرشيف — {p.name}')
        win.configure(bg=BG_VOID)
        win.geometry('920x620')
        win.minsize(680, 460)
        win.transient(self)

        st_key = hashlib.sha1(f'{p.resolve()}|{p.stat().st_mtime_ns}'.encode('utf-8')).hexdigest()[:12]
        temp_extract_root = Path(tempfile.gettempdir()) / 'rasd_archive_view' / st_key
        state = {'entries': [], 'cur_dir': '', 'history': [], 'password': ''}

        # رأس النافذة
        hdr = tk.Frame(win, bg=BG_HEADER, highlightbackground=ACCENT_MATRIX, highlightthickness=1)
        hdr.pack(fill='x', padx=8, pady=(8, 4))
        lbl = tk.Label(hdr, text=f'📦  \u200e{p.name}\u200e  ({sizefmt(p.stat().st_size)})',
                       bg=BG_HEADER, fg=ACCENT_MATRIX, font=(TERM_FONT, 10, 'bold'), anchor='e')
        lbl._rasd_no_translate = True
        lbl.pack(side='right', padx=12, pady=6)

        # شريط المسار والبحث
        nav = tk.Frame(win, bg=BG_PANEL, highlightbackground=BORDER_DIM, highlightthickness=1)
        nav.pack(fill='x', padx=8, pady=2)

        def _go_up():
            if not state['cur_dir']:
                return
            state['history'].append(state['cur_dir'])
            parts = state['cur_dir'].split('/')[:-1]
            state['cur_dir'] = '/'.join(parts)
            _populate()

        def _go_back():
            if state['history']:
                state['cur_dir'] = state['history'].pop()
                _populate()

        tk.Button(nav, text='←', command=_go_back, bg=BG_VOID, fg=FG_PRIMARY, relief='solid', borderwidth=1,
                  font=(MONO_FONT, 9, 'bold'), padx=8, pady=3, cursor='hand2').pack(side='left', padx=(6, 2), pady=4)
        tk.Button(nav, text='↑', command=_go_up, bg=BG_VOID, fg=ACCENT_CYAN, relief='solid', borderwidth=1,
                  font=(MONO_FONT, 9, 'bold'), padx=8, pady=3, cursor='hand2').pack(side='left', padx=2, pady=4)

        path_var = tk.StringVar(value='/')
        path_var._rasd_no_translate = True
        tk.Label(nav, textvariable=path_var, bg=BG_PANEL, fg=ACCENT_CYAN, font=(MONO_FONT, 9), anchor='w').pack(
            side='left', fill='x', expand=True, padx=8)

        search_var = tk.StringVar()
        search_var._rasd_no_translate = True
        ent = tk.Entry(nav, textvariable=search_var, bg=BG_VOID, fg=FG_PRIMARY, insertbackground=ACCENT_MATRIX,
                       relief='solid', borderwidth=1, font=(TERM_FONT, 9), width=24, justify='right')
        ent._rasd_no_translate = True
        ent.pack(side='right', padx=8, pady=4, ipady=2)
        tk.Label(nav, text=RLM + 'بحث:', bg=BG_PANEL, fg=FG_MUTED, font=(TERM_FONT, 8)).pack(side='right')

        # قائمة الملفات داخل الأرشيف
        body = tk.Frame(win, bg=BG_VOID, highlightbackground=BORDER_DIM, highlightthickness=1)
        body.pack(fill='both', expand=True, padx=8, pady=4)
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(0, weight=1)

        tv = ttk.Treeview(body, columns=('badge', 'name', 'type', 'size', 'date'), show='headings', selectmode='extended')
        tv.heading('badge', text='')
        tv.heading('name', text='الاسم')
        tv.heading('type', text='النوع')
        tv.heading('size', text='الحجم')
        tv.heading('date', text='التاريخ')
        tv.column('badge', width=54, minwidth=50, stretch=False, anchor='center')
        tv.column('name', width=430, anchor='e')
        tv.column('type', width=120, stretch=False, anchor='center')
        tv.column('size', width=95, stretch=False, anchor='center')
        tv.column('date', width=140, stretch=False, anchor='center')
        tv.grid(row=0, column=0, sticky='nsew')
        ybar = ttk.Scrollbar(body, orient='vertical', command=tv.yview)
        tv.configure(yscrollcommand=ybar.set)
        ybar.grid(row=0, column=1, sticky='ns')

        status_var = tk.StringVar(value=RLM + 'جارٍ قراءة محتويات الأرشيف...')
        status_var._rasd_no_translate = True

        def _populate(*_):
            for iid in tv.get_children():
                tv.delete(iid)
            cur = state['cur_dir']
            path_var.set('/' + cur if cur else '/')
            flt = search_var.get().strip().casefold()
            rows = []
            for ent_obj in state['entries']:
                if flt:
                    if flt not in ent_obj.name.casefold() and flt not in ent_obj.inner_path.casefold():
                        continue
                else:
                    parent = '/'.join(ent_obj.inner_path.split('/')[:-1])
                    if parent != cur:
                        continue
                rows.append(ent_obj)
            rows.sort(key=lambda x: (0 if x.is_dir else 1, x.name.casefold()))
            for r in rows:
                ext = Path(r.name).suffix.lower()
                badge = '[DIR]' if r.is_dir else f'[{ext[1:].upper()[:4] or "FILE"}]'
                kind = 'مجلد' if r.is_dir else classify(ext)
                sz = '—' if r.is_dir else sizefmt(r.size)
                tv.insert('', 'end', iid=r.inner_path, values=(badge, r.name, kind, sz, r.mtime or '—'))
            status_var.set(f'{len(rows)} عنصر  |  الإجمالي داخل الأرشيف: {len(state["entries"])}')

        def _open_selected(_e=None):
            sel = tv.selection()
            if not sel:
                return
            iid = sel[0]
            obj = next((x for x in state['entries'] if x.inner_path == iid), None)
            if not obj:
                return
            if obj.is_dir:
                state['history'].append(state['cur_dir'])
                state['cur_dir'] = obj.inner_path
                search_var.set('')
                _populate()
                return
            try:
                extracted = extract_archive_entry(p, obj.inner_path, temp_extract_root, password=state['password'])
                if extracted.suffix.lower() in ('.dwg', '.dxf') and hasattr(self, 'open_cad_viewer'):
                    self.open_cad_viewer(extracted)
                elif extracted.suffix.lower() in ARCHIVE_EXTENSIONS:
                    self.open_archive_viewer(extracted)
                else:
                    os.startfile(str(extracted))
            except Exception as err:
                messagebox.showerror('تعذر الفتح', str(err), parent=win)

        def _extract_selected():
            sel = tv.selection()
            if not sel:
                messagebox.showinfo('تحديد', 'اختر ملفًا أو مجلدًا واحدًا على الأقل للاستخراج.', parent=win)
                return
            dest = filedialog.askdirectory(parent=win, title='اختر مجلد الاستخراج')
            if not dest:
                return
            try:
                for iid in sel:
                    extract_archive_entry(p, iid, dest, password=state['password'])
                messagebox.showinfo('تم الاستخراج', f'تم استخراج العناصر المحددة إلى:\n{dest}', parent=win)
            except Exception as err:
                messagebox.showerror('فشل الاستخراج', str(err), parent=win)

        def _extract_all():
            dest = filedialog.askdirectory(parent=win, title='اختر مجلد فك الضغط بالكامل')
            if not dest:
                return
            target_dir = Path(dest) / p.stem
            try:
                extract_all_archive(p, target_dir, password=state['password'])
                messagebox.showinfo('تم فك الضغط', f'تم استخراج جميع الملفات إلى:\n{target_dir}', parent=win)
                try:
                    os.startfile(str(target_dir))
                except OSError:
                    pass
            except Exception as err:
                messagebox.showerror('فشل فك الضغط', str(err), parent=win)

        tv.bind('<Double-Button-1>', _open_selected)
        tv.bind('<Return>', _open_selected)
        search_var.trace_add('write', _populate)

        foot = tk.Frame(win, bg=BG_HEADER, highlightbackground=BORDER_DIM, highlightthickness=1)
        foot.pack(fill='x', padx=8, pady=(2, 8))
        tk.Label(foot, textvariable=status_var, bg=BG_HEADER, fg=FG_MUTED, font=(TERM_FONT, 8)).pack(side='right', padx=10, pady=6)
        tk.Button(foot, text=RLM + '📂 فتح المحدد', command=_open_selected, bg=BG_SELECTED, fg=ACCENT_MATRIX,
                  relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'), padx=10, pady=4, cursor='hand2').pack(side='left', padx=(8, 4), pady=4)
        tk.Button(foot, text=RLM + '📤 استخراج المحدد...', command=_extract_selected, bg=BG_VOID, fg=ACCENT_CYAN,
                  relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'), padx=10, pady=4, cursor='hand2').pack(side='left', padx=4, pady=4)
        tk.Button(foot, text=RLM + '📦 فك الضغط بالكامل...', command=_extract_all, bg=BG_VOID, fg=ACCENT_AMBER,
                  relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'), padx=10, pady=4, cursor='hand2').pack(side='left', padx=4, pady=4)

        load_q = queue.Queue()

        def _poll_archive():
            if not win.winfo_exists():
                return
            try:
                while True:
                    ok, payload = load_q.get_nowait()
                    if ok:
                        state['entries'] = payload
                        _populate()
                    else:
                        status_var.set(f'تعذر قراءة الأرشيف: {payload}')
            except queue.Empty:
                pass
            if win.winfo_exists():
                win.after(50, _poll_archive)

        def _load_worker():
            try:
                ents = list_archive_entries(p)
                load_q.put((True, ents))
            except Exception as err:
                load_q.put((False, str(err)))

        win.after(20, _poll_archive)
        threading.Thread(target=_load_worker, daemon=True).start()

        win.focus_force()
        return win
