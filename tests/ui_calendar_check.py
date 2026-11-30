# فحص واجهة: إضافة مهمة من التقويم + نافذة التحديث
import os
import shutil
import sys
import tempfile
import traceback
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))

HOME = tempfile.mkdtemp(prefix='rasd_ui_task_')
os.environ['LOCALAPPDATA'] = HOME

import tkinter as tk
from tkinter import ttk

import storage
from storage import LOG

import rasd_app
from rasd_app import App
import calendar_store as store
import i18n


def walk(root, kind):
    out = []
    try:
        children = root.winfo_children()
    except tk.TclError:
        return out
    for child in children:
        if isinstance(child, kind):
            out.append(child)
        out.extend(walk(child, kind))
    return out


def dialogs(app):
    return [w for w in app.winfo_children() if isinstance(w, tk.Toplevel)]


def close_dialogs(app):
    for win in dialogs(app):
        try:
            win.grab_release()
        except tk.TclError:
            pass
        try:
            win.destroy()
        except tk.TclError:
            pass


def set_entry(entry, value):
    entry.delete(0, 'end')
    entry.insert(0, value)


def pump(app, times=3):
    for _ in range(times):
        app.update_idletasks()
        app.update()


def toast_windows(app):
    out = []
    for win in app.winfo_children():
        if not isinstance(win, tk.Toplevel):
            continue
        try:
            if win.overrideredirect():
                out.append(win)
        except tk.TclError:
            pass
    return out


def close_toasts(app):
    for win in toast_windows(app):
        try:
            win.destroy()
        except tk.TclError:
            pass


class FakeEvent:
    def __init__(self, widget, x, y, x_root=None, y_root=None):
        self.widget = widget
        self.x = x
        self.y = y
        self.x_root = x if x_root is None else x_root
        self.y_root = y if y_root is None else y_root


created_events = []


def draw(app, view, target):
    if not getattr(app, 'task_calendar_active', False):
        app.show_task_calendar()
        pump(app)
    app.task_calendar_view = view
    app.task_calendar_date = target
    app._task_calendar_draw(preserve_scroll=False)
    pump(app)
    surface = getattr(app, '_cal_surface', None)
    if surface is not None:
        surface.yview_moveto(0)
        pump(app)


def work_calendar():
    return [r for r in store.calendar_rows() if r['kind'] == 'work'][0]


def new_event(title, start, end, all_day=False, rrule=None):
    event_id = store.create_event(work_calendar()['id'], title, start, end,
                                  is_all_day=all_day, rrule=rrule)
    created_events.append(event_id)
    return event_id


def timeline_tag(app, title):
    body = app._cal_surface
    for item_id in body.find_all():
        if body.type(item_id) != 'text':
            continue
        if title not in str(body.itemcget(item_id, 'text')):
            continue
        for tag in body.gettags(item_id):
            if tag.startswith('cal'):
                return tag
    return None


def add_task(title, target):
    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    with store.connect() as c:
        cursor = c.execute(
            'INSERT INTO tasks(title,project,due_date,priority,created_at,updated_at) '
            'VALUES(?,?,?,?,?,?)',
            (title, 'مشروع تجريبي', target.isoformat(), 2, now, now))
        return cursor.lastrowid


results = []


def check(name):
    def deco(fn):
        results.append((name, fn))
        return fn
    return deco


@check('إضافة مهمة من التقويم تظهر فورًا في اليوم')
def test_add_task_from_calendar(app):
    close_dialogs(app)
    target = date.today()
    app.show_task_calendar()
    pump(app)
    app.task_calendar_date = target
    app._calendar_create_task_clicked()
    pump(app)
    wins = [w for w in dialogs(app) if 'مهمة' in str(w.title())]
    assert wins, 'لم تُفتح نافذة المهمة'
    win = wins[0]
    entries = [e for e in walk(win, ttk.Entry) if not isinstance(e, ttk.Combobox)]
    assert entries, 'لا يوجد حقل عنوان'
    set_entry(entries[0], 'مهمة من التقويم')
    combos = walk(win, ttk.Combobox)
    for combo in combos:
        try:
            if combo.get() in ('اختر مشروعًا…', ''):
                combo.set('مشروع تجريبي')
        except tk.TclError:
            pass
    buttons = walk(win, tk.Button) + walk(win, ttk.Button)
    save = [b for b in buttons if 'حفظ المهمة' in str(b.cget('text'))]
    assert save, 'لا يوجد زر حفظ'
    save[0].invoke()
    pump(app)
    with store.connect() as c:
        row = c.execute("SELECT * FROM tasks WHERE title='مهمة من التقويم'").fetchone()
    assert row is not None, 'لم تُحفظ المهمة في قاعدة البيانات'
    assert str(row['due_date'])[:10] == target.isoformat(), row['due_date']
    items = store.load_items(target, target)
    assert any(i.get('task_id') == row['id'] for i in items), 'المهمة لا تظهر ضمن عناصر اليوم'
    # يجب أن يُرسم عنوانها داخل التقويم
    pump(app)
    texts = [str(l.cget('text')) for l in walk(app.task_calendar_main, tk.Label)]
    assert any('مهمة من التقويم' in t for t in texts), 'المهمة غير مرسومة في التقويم'


@check('إضافة مهمة تُظهر تقويم المهام لو كان مخفيًا')
def test_task_calendar_autoshow(app):
    close_dialogs(app)
    tasks_id = store.tasks_calendar_id()
    store.set_calendar_visible(tasks_id, False)
    target = date.today() + timedelta(days=1)
    app.show_task_calendar()
    pump(app)
    app.task_calendar_date = target
    app._calendar_create_task_clicked()
    pump(app)
    assert tasks_id in store.visible_calendar_ids(), 'تقويم المهام ما زال مخفيًا'
    close_dialogs(app)


@check('إضافة موعد في تقويم مخفي تُظهره وتُرسم الموعد')
def test_event_autoshow(app):
    close_dialogs(app)
    work = [r for r in store.calendar_rows() if r['kind'] == 'work'][0]
    store.set_calendar_visible(work['id'], False)
    target = date.today()
    app.show_task_calendar()
    pump(app)
    app.task_calendar_date = target
    app._calendar_event_dialog(initial_date=target, initial_start='10:00', initial_end='11:00')
    pump(app)
    win = [w for w in dialogs(app) if 'موعد' in str(w.title())][0]
    entries = [e for e in walk(win, ttk.Entry) if not isinstance(e, ttk.Combobox)]
    set_entry(entries[0], 'موعد في تقويم مخفي')
    combos = walk(win, ttk.Combobox)
    combos[0].set(work['name'])
    save = [b for b in walk(win, tk.Button) if 'حفظ' in str(b.cget('text'))]
    save[0].invoke()
    pump(app)
    assert work['id'] in store.visible_calendar_ids(), 'تقويم العمل ما زال مخفيًا'
    items = store.load_items(target, target)
    assert any(i.get('title') == 'موعد في تقويم مخفي' for i in items), 'الموعد لا يظهر'


@check('نافذة التحديث تعرض كل الملاحظات داخل منطقة قابلة للتمرير')
def test_update_notes_full(app):
    close_dialogs(app)
    body = ('# RASD v9.9 — تجربة\n\n'
            '## إصلاحات هذه النسخة\n\n'
            '- البند الأول في القائمة الطويلة.\n'
            '- البند الثاني **مهم جدًا** مع تفاصيل إضافية.\n'
            '- البند الثالث `كود` داخل النص.\n\n'
            '## مزايا جديدة\n\n'
            '- الميزة الأولى.\n'
            '- ' + ('نص طويل جدًا ' * 40) + 'نهاية الميزة الثانية.\n\n'
            '## ملاحظات\n\n'
            '- الملاحظة الأخيرة التي يجب أن تظهر كاملة بدون اقتطاع.\n')
    release = {'tag': 'v9.9', 'version': (9, 9), 'name': 'RASD v9.9',
               'body': body, 'html_url': 'https://example.com',
               'assets': [{'name': 'RasdSetup.exe', 'state': 'uploaded',
                           'browser_download_url': 'https://example.com/x.exe', 'size': 1}]}
    app._show_update_dialog(release, 'standard', release['assets'][0])
    pump(app)
    win = [w for w in dialogs(app) if 'تحديث' in str(w.title())][0]
    canvas = app._update_notes_canvas
    inner = app._update_notes_inner
    assert canvas.winfo_exists(), 'لا توجد منطقة ملاحظات قابلة للتمرير'
    labels = [str(label.cget('text')) for label in walk(inner, tk.Label)]
    content = '\n'.join(labels)
    assert any('إصلاحات هذه النسخة' in text for text in labels), 'العناوين الفرعية غير معروضة'
    assert any('البند الأول' in text for text in labels), 'بنود القائمة مفقودة'
    assert 'نهاية الميزة الثانية' in content, 'الملاحظات الطويلة اقتُطعت'
    assert 'الملاحظة الأخيرة' in content, 'آخر الملاحظات مفقود'
    assert '**' not in content and '`' not in content, 'بقيت رموز Markdown في النص'
    assert any(text.startswith('\u200f• ') for text in labels), 'النقاط غير منسّقة'
    # التمرير متاح فعليًا عندما تكون القائمة أطول من المساحة المتاحة
    win.geometry('640x420')
    pump(app)
    first = canvas.yview()
    canvas.yview_moveto(1.0)
    pump(app)
    last = canvas.yview()
    assert first != last, 'النص لا يقبل التمرير'
    win.destroy()
    pump(app)


@check('كل العروض الأربعة تُبنى بدون أخطاء')
def test_all_views(app):
    target = date(2026, 12, 2)
    for view in ('month', 'week', 'day', 'agenda'):
        draw(app, view, target)
        assert app.task_calendar_view == view
        assert app.task_calendar_main.winfo_children(), 'العرض فارغ: ' + view


@check('النقر على مساحة فارغة يفتح إضافة موعد بالوقت الصحيح')
def test_click_empty(app):
    close_dialogs(app)
    target = date(2026, 12, 3)
    draw(app, 'week', target)
    body = app._cal_surface
    geometry = app._cal_geometry
    x = geometry['gutter'] + geometry['col_width'] * 0.5
    y = 10 * 60 + 30
    body.event_generate('<Button-1>', x=int(x), y=int(y))
    pump(app)
    wins = [w for w in dialogs(app) if 'موعد' in str(w.title())]
    assert len(wins) == 1, 'عدد نوافذ الإضافة: %d' % len(wins)
    combos = walk(wins[0], ttk.Combobox)
    start_text = str(combos[1].get())
    assert app._calendar_parse_time(start_text) == 10 * 60 + 30, start_text
    close_dialogs(app)


@check('النقر على موعد موجود يفتح نافذة تعديل واحدة فقط')
def test_click_event_once(app):
    close_dialogs(app)
    target = date(2026, 12, 4)
    base = datetime.combine(target, datetime.min.time()).replace(hour=9)
    event_id = new_event('موعد للنقر', base, base + timedelta(hours=1))
    draw(app, 'week', target)
    body = app._cal_surface
    tag = timeline_tag(app, 'موعد للنقر')
    assert tag, 'لم يُرسم الموعد'
    bbox = body.bbox(tag)
    # النقر على المساحة (binding الخاص بالـCanvas) يجب ألا ينشئ موعدًا جديدًا فوق موعد مرسوم.
    body.event_generate('<Button-1>', x=int(bbox[0] + 10), y=int(bbox[1] + 10))
    pump(app)
    assert not [w for w in dialogs(app) if 'إضافة' in str(w.title())], 'فُتحت نافذة إضافة فوق موعد موجود'
    # ثم معالج الموعد نفسه يفتح التعديل مرة واحدة.
    item = [i for i in store.load_items(target, target) if i.get('event_id') == event_id][0]
    app._calendar_timeline_press(FakeEvent(body, bbox[0] + 10, bbox[1] + 10), item, tag)
    app._calendar_timeline_release(FakeEvent(body, bbox[0] + 10, bbox[1] + 10))
    pump(app)
    wins = [w for w in dialogs(app) if 'موعد' in str(w.title())]
    assert len(wins) == 1, 'فُتحت %d نوافذ' % len(wins)
    assert 'تعديل' in str(wins[0].title()), wins[0].title()
    close_dialogs(app)


@check('السحب ينقل الموعد ليوم ووقت آخر')
def test_drag_move(app):
    close_dialogs(app)
    target = date(2026, 12, 6)
    base = datetime.combine(target, datetime.min.time()).replace(hour=10)
    event_id = new_event('موعد للسحب', base, base + timedelta(hours=1))
    draw(app, 'week', target)
    body = app._cal_surface
    tag = timeline_tag(app, 'موعد للسحب')
    bbox = body.bbox(tag)
    item = [i for i in store.load_items(target, target) if i.get('event_id') == event_id][0]
    app._calendar_timeline_press(FakeEvent(body, bbox[0] + 5, bbox[1] + 5), item, tag)
    geometry = app._cal_geometry
    visual_span = app._cal_visual_span
    target_visual = (visual_span.index(target) + 2) % len(visual_span)
    x = geometry['gutter'] + geometry['col_width'] * (target_visual + 0.5)
    app._calendar_timeline_motion(FakeEvent(body, x, 14 * 60, 400, 400))
    app._calendar_timeline_release(FakeEvent(body, x, 14 * 60, 400, 400))
    pump(app)
    start, end = store.event_local_times(store.get_event(event_id))
    assert start.date() == visual_span[target_visual], (start.date(), visual_span[target_visual])
    assert (start.hour, start.minute) == (14, 0), (start.hour, start.minute)
    assert (end - start) == timedelta(hours=1)

@check('سحب الحافة السفلية يغيّر مدة الموعد')
def test_drag_resize(app):
    close_dialogs(app)
    target = date(2026, 12, 7)
    base = datetime.combine(target, datetime.min.time()).replace(hour=9)
    event_id = new_event('موعد للمدة', base, base + timedelta(hours=1))
    draw(app, 'week', target)
    body = app._cal_surface
    tag = timeline_tag(app, 'موعد للمدة')
    bbox = body.bbox(tag)
    item = [i for i in store.load_items(target, target) if i.get('event_id') == event_id][0]
    app._calendar_timeline_press(FakeEvent(body, bbox[0] + 5, bbox[3] - 2), item, tag)
    app._calendar_timeline_motion(FakeEvent(body, bbox[0] + 5, 13 * 60, 300, 300))
    app._calendar_timeline_release(FakeEvent(body, bbox[0] + 5, 13 * 60, 300, 300))
    pump(app)
    start, end = store.event_local_times(store.get_event(event_id))
    assert (start.hour, start.minute) == (9, 0)
    assert (end.hour, end.minute) == (13, 0), (end.hour, end.minute)


@check('سحب موعد كل اليوم إلى يوم آخر')
def test_drag_all_day(app):
    close_dialogs(app)
    target = date(2026, 12, 8)
    event_id = new_event('يوم كامل', datetime.combine(target, datetime.min.time()), None,
                         all_day=True)
    draw(app, 'week', target)
    all_day_canvas = None
    for canvas in walk(app.task_calendar_main, tk.Canvas):
        if canvas is app._cal_surface:
            continue
        try:
            if int(float(canvas.cget('height'))) == 40:
                all_day_canvas = canvas
                break
        except (tk.TclError, ValueError):
            continue
    assert all_day_canvas is not None, 'شريط كل اليوم غير موجود'
    tag = None
    for item_id in all_day_canvas.find_all():
        tags = [t for t in all_day_canvas.gettags(item_id)
                if t.startswith('allday') and not t.startswith('alldaymore')]
        if tags:
            tag = tags[0]
            break
    assert tag, 'لم يُرسم موعد كل اليوم'
    item = [i for i in store.load_items(target, target) if i.get('event_id') == event_id][0]
    app._calendar_allday_press(FakeEvent(all_day_canvas, 5, 5), item, tag)
    geometry = app._cal_geometry
    span = app._cal_visual_span
    target_visual = (span.index(target) + 3) % len(span)
    x = geometry['gutter'] + geometry['col_width'] * (target_visual + 0.5)
    app._calendar_allday_motion(FakeEvent(all_day_canvas, x, 10, 500, 500))
    app._calendar_allday_release(FakeEvent(all_day_canvas, x, 10, 500, 500))
    pump(app)
    start, _ = store.event_local_times(store.get_event(event_id))
    assert start.date() == span[target_visual], (start.date(), span[target_visual])


@check('إتمام مهمة من الأجندة يغيّر حالتها')
def test_task_done_agenda(app):
    close_dialogs(app)
    target = date(2026, 12, 9)
    task_id = add_task('مهمة للأجندة', target)
    draw(app, 'agenda', target)
    checks = walk(app.task_calendar_main, tk.Checkbutton)
    assert checks, 'لا يوجد مربع إتمام في الأجندة'
    checks[0].invoke()
    pump(app)
    with store.connect() as c:
        row = c.execute('SELECT completed_at FROM tasks WHERE id=?', (task_id,)).fetchone()
    assert row and row['completed_at'], 'لم تُعلَّم المهمة كمكتملة'
    with store.connect() as c:
        c.execute('DELETE FROM tasks WHERE id=?', (task_id,))


@check('إخفاء تقويم المهام يخفي مهامه من كل العروض')
def test_visibility(app):
    close_dialogs(app)
    target = date(2026, 12, 10)
    task_id = add_task('مهمة للإخفاء', target)
    tasks_id = store.tasks_calendar_id()
    draw(app, 'day', target)
    assert any(i.get('task_id') == task_id for i in store.load_items(target, target))
    store.set_calendar_visible(tasks_id, False)
    draw(app, 'day', target)
    assert not any(i.get('task_id') == task_id for i in store.load_items(target, target))
    store.set_calendar_visible(tasks_id, True)
    with store.connect() as c:
        c.execute('DELETE FROM tasks WHERE id=?', (task_id,))


@check('المهمة السريعة بتاريخ تظهر في التقويم')
def test_quick_add_appears_in_calendar(app):
    close_dialogs(app)
    target = date(2026, 12, 13)
    app.show_tasks()
    pump(app)
    app.task_quick_var.set('مهمة سريعة في التقويم')
    app.task_due_var.set(target.isoformat())
    app.task_project_var.set('مشروع تجريبي')
    app._task_add_quick()
    pump(app)
    with store.connect() as c:
        row = c.execute("SELECT * FROM tasks WHERE title='مهمة سريعة في التقويم'").fetchone()
    assert row is not None, 'الإضافة السريعة لم تحفظ المهمة'
    assert str(row['due_date'])[:10] == target.isoformat(), row['due_date']
    draw(app, 'agenda', target)
    texts = [str(label.cget('text')) for label in walk(app.task_calendar_main, tk.Label)]
    assert any('مهمة سريعة في التقويم' in text for text in texts), 'المهمة السريعة لا تظهر في التقويم'
    with store.connect() as c:
        c.execute('DELETE FROM tasks WHERE id=?', (row['id'],))


@check('التكرار اليومي يعمل في الواجهة العربية أيضًا')
def test_arabic_daily_event(app):
    close_dialogs(app)
    target = date(2026, 12, 22)
    app._calendar_event_dialog(initial_date=target, initial_start='12:00', initial_end='13:00')
    pump(app)
    win = [w for w in dialogs(app) if 'موعد' in str(w.title())][0]
    combos = walk(win, ttk.Combobox)
    repeat = next(c for c in combos if 'يومياً' in tuple(c.cget('values')))
    entries = [e for e in walk(win, ttk.Entry) if not isinstance(e, ttk.Combobox)]
    set_entry(entries[0], 'Arabic daily event')
    repeat.set('يومياً')
    pump(app)
    save = [b for b in walk(win, tk.Button) + walk(win, ttk.Button)
            if 'حفظ' in str(b.cget('text')) or 'Save' in str(b.cget('text'))][0]
    save.invoke()
    pump(app)
    with store.connect() as c:
        row = c.execute("SELECT * FROM calendar_events WHERE title='Arabic daily event'").fetchone()
    assert row is not None, 'لم يُحفظ الموعد'
    assert row['rrule'] == 'FREQ=DAILY', row['rrule']
    items = store.load_items(target, target + timedelta(days=2))
    mine = [i for i in items if i.get('event_id') == row['id']]
    assert len(mine) == 3, len(mine)
    assert {i['start'].strftime('%H:%M') for i in mine} == {'12:00'}
    with store.connect() as c:
        c.execute('DELETE FROM calendar_events WHERE id=?', (row['id'],))


@check('الواجهة الإنجليزية تحفظ التكرار اليومي والتذكير والتقويم الصحيح')
def test_english_daily_event(app):
    close_dialogs(app)
    i18n.set_language('en')
    try:
        target = date(2026, 12, 20)
        work = work_calendar()
        personal = [r for r in store.calendar_rows() if r['kind'] == 'personal'][0]
        app._calendar_event_dialog(initial_date=target, initial_start='10:00', initial_end='11:00')
        pump(app)
        win = [w for w in dialogs(app) if 'event' in str(w.title()).lower() or 'موعد' in str(w.title())][0]
        combos = walk(win, ttk.Combobox)
        repeat = next(c for c in combos if 'Daily' in tuple(c.cget('values')))
        reminder = next(c for c in combos if '30 minutes before' in tuple(c.cget('values')))
        calendar = next(c for c in combos if i18n.tr(personal['name']) in tuple(c.cget('values')))
        entries = [e for e in walk(win, ttk.Entry) if not isinstance(e, ttk.Combobox)]
        set_entry(entries[0], 'English daily event')
        repeat.set('Daily')
        reminder.set('30 minutes before')
        calendar.set(i18n.tr(personal['name']))
        pump(app)
        save = [b for b in walk(win, tk.Button) + walk(win, ttk.Button)
                if 'Save' in str(b.cget('text')) or 'حفظ' in str(b.cget('text'))][0]
        save.invoke()
        pump(app)
        with store.connect() as c:
            row = c.execute("SELECT * FROM calendar_events WHERE title='English daily event'").fetchone()
        assert row is not None, 'لم يُحفظ الموعد'
        assert row['rrule'] == 'FREQ=DAILY', row['rrule']
        assert int(row['calendar_id']) == int(personal['id']), (row['calendar_id'], personal['id'])
        assert int(row['reminder_minutes']) == 30, row['reminder_minutes']
        items = store.load_items(target, target + timedelta(days=2))
        mine = [i for i in items if i.get('event_id') == row['id']]
        assert len(mine) == 3, len(mine)
        assert {i['start'].strftime('%H:%M') for i in mine} == {'10:00'}
        with store.connect() as c:
            c.execute('DELETE FROM calendar_events WHERE id=?', (row['id'],))
    finally:
        i18n.set_language('ar')
        pump(app)


@check('تعديل ظهور واحد في الواجهة الإنجليزية لا يغيّر باقي السلسلة')
def test_english_single_occurrence(app):
    close_dialogs(app)
    i18n.set_language('en')
    try:
        target = date(2026, 12, 21)
        base = datetime.combine(target, datetime.min.time()).replace(hour=9)
        event_id = new_event('Series base', base, base + timedelta(hours=1), rrule='FREQ=DAILY')
        draw(app, 'day', target)
        day2 = target + timedelta(days=1)
        occurrence = [i for i in store.load_items(target, target + timedelta(days=2))
                      if i.get('event_id') == event_id and i['occurrence_date'] == day2][0]
        app._calendar_event_dialog(event_id=event_id, occurrence=occurrence)
        pump(app)
        win = [w for w in dialogs(app) if 'event' in str(w.title()).lower() or 'موعد' in str(w.title())][0]
        entries = [e for e in walk(win, ttk.Entry) if not isinstance(e, ttk.Combobox)]
        set_entry(entries[0], 'Edited once')
        save = [b for b in walk(win, tk.Button) + walk(win, ttk.Button)
                if 'Save' in str(b.cget('text')) or 'حفظ' in str(b.cget('text'))][0]
        save.invoke()
        pump(app)
        after = [i for i in store.load_items(target, target + timedelta(days=2))
                 if i.get('event_id') == event_id]
        titles = {i['occurrence_date']: i['title'] for i in after}
        assert titles.get(day2) == 'Edited once', titles
        assert titles.get(target) == 'Series base', titles
        assert titles.get(day2 + timedelta(days=1)) == 'Series base', titles
        with store.connect() as c:
            row = c.execute('SELECT rrule FROM calendar_events WHERE id=?', (event_id,)).fetchone()
        assert row['rrule'] == 'FREQ=DAILY', row['rrule']
    finally:
        i18n.set_language('ar')
        pump(app)


@check('مهمة يومية من الواجهة الإنجليزية تُحفظ وتتكرر')
def test_english_daily_task(app):
    close_dialogs(app)
    i18n.set_language('en')
    try:
        target = date(2026, 12, 23)
        app._task_task_dialog(initial_date=target, project='مشروع تجريبي')
        pump(app)
        win = [w for w in dialogs(app)
               if 'task' in str(w.title()).lower() or 'مهمة' in str(w.title())][0]
        combos = walk(win, ttk.Combobox)
        rec = next(c for c in combos if 'Daily' in tuple(c.cget('values')))
        entries = [e for e in walk(win, ttk.Entry) if not isinstance(e, ttk.Combobox)]
        set_entry(entries[0], 'English daily task')
        rec.set('Daily')
        pump(app)
        save = [b for b in walk(win, tk.Button) + walk(win, ttk.Button)
                if 'Save' in str(b.cget('text')) or 'حفظ' in str(b.cget('text'))][0]
        save.invoke()
        pump(app)
        with store.connect() as c:
            row = c.execute("SELECT * FROM tasks WHERE title='English daily task'").fetchone()
        assert row is not None, 'لم تُحفظ المهمة'
        assert row['recurrence'] == 'يومياً', row['recurrence']
        items = [i for i in store.load_items(target, target + timedelta(days=2))
                 if i.get('task_id') == row['id']]
        assert len(items) == 3, len(items)
        assert all(i['all_day'] for i in items), items
        with store.connect() as c:
            c.execute('DELETE FROM tasks WHERE id=?', (row['id'],))
    finally:
        i18n.set_language('ar')
        pump(app)


@check('التنبيهات تصل من المواعيد والمهام وتتكدس دون تكرار')
def test_notifications(app):
    close_dialogs(app)
    close_toasts(app)
    for attr in ('calendar_notified', 'notified_tasks'):
        if hasattr(app, attr):
            getattr(app, attr).clear()
    now = datetime.now()
    soon = (now + timedelta(minutes=5)).replace(second=0, microsecond=0)
    fifteen = (now + timedelta(minutes=15)).replace(second=0, microsecond=0)
    new_event('حدث تنبيه واجهة', soon, soon + timedelta(hours=1))
    stamp = now.strftime('%Y-%m-%d %H:%M:%S')
    task_ids = []

    def add(title, start):
        with store.connect() as c:
            cursor = c.execute(
                'INSERT INTO tasks(title,project,due_date,start_time,end_time,priority,'
                'created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)',
                (title, 'مشروع تجريبي', date.today().isoformat(), start.strftime('%H:%M'),
                 (start + timedelta(hours=1)).strftime('%H:%M'), 2, stamp, stamp))
            task_ids.append(cursor.lastrowid)

    add('مهمة تنبيه واجهة', soon)
    add('مهمة تنبيه 15', fifteen)
    try:
        app._calendar_reminder_tick()
        pump(app)
        wins = toast_windows(app)
        assert len(wins) >= 3, len(wins)
        texts = [' / '.join(str(lbl.cget('text')) for lbl in walk(win, tk.Label))
                 for win in wins]
        joined = '\n'.join(texts)
        assert 'حدث تنبيه واجهة' in joined, joined
        assert 'مهمة تنبيه واجهة' in joined, joined
        assert 'تذكير مهمة' in joined and 'تذكير موعد' in joined, joined
        positions = {win.geometry() for win in wins}
        assert len(positions) == len(wins), positions
        before = len(wins)
        app._task_rollover_tick()
        pump(app)
        after = len(toast_windows(app))
        assert after == before, (before, after)
    finally:
        close_toasts(app)
        with store.connect() as c:
            for task_id in task_ids:
                c.execute('DELETE FROM tasks WHERE id=?', (task_id,))


@check('إخفاء تقويم المهام لا يكتم تنبيهات المهام')
def test_hidden_tasks_reminders(app):
    close_dialogs(app)
    close_toasts(app)
    if hasattr(app, 'calendar_notified'):
        app.calendar_notified.clear()
    now = datetime.now()
    soon = (now + timedelta(minutes=5)).replace(second=0, microsecond=0)
    stamp = now.strftime('%Y-%m-%d %H:%M:%S')
    with store.connect() as c:
        cursor = c.execute(
            'INSERT INTO tasks(title,project,due_date,start_time,end_time,priority,'
            'created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)',
            ('مهمة في تقويم مخفي', 'مشروع تجريبي', date.today().isoformat(),
             soon.strftime('%H:%M'), (soon + timedelta(hours=1)).strftime('%H:%M'),
             2, stamp, stamp))
        task_id = cursor.lastrowid
    tasks_id = store.tasks_calendar_id()
    store.set_calendar_visible(tasks_id, False)
    try:
        app._calendar_reminder_tick()
        pump(app)
        joined = '\n'.join(' / '.join(str(lbl.cget('text')) for lbl in walk(win, tk.Label))
                           for win in toast_windows(app))
        assert 'مهمة في تقويم مخفي' in joined, joined
    finally:
        store.set_calendar_visible(tasks_id, True)
        close_toasts(app)
        with store.connect() as c:
            c.execute('DELETE FROM tasks WHERE id=?', (task_id,))


@check('المغادرة والتحديث الدوري لا يسببان أخطاء')
def test_leave_and_tick(app):
    close_dialogs(app)
    app.clear()
    pump(app)
    app.task_calendar_active = True
    app._calendar_global_tick()
    app._calendar_reminder_tick()
    pump(app)


def main():
    app = App()
    app.update_idletasks()
    # مشروع تجريبي على القرص حتى تعمل ملفات المهمة
    (LOG / 'مشروع تجريبي').mkdir(parents=True, exist_ok=True)
    passed = failed = 0
    try:
        for name, fn in results:
            close_dialogs(app)
            try:
                fn(app)
            except Exception:
                failed += 1
                print('FAIL', name)
                traceback.print_exc()
            else:
                passed += 1
                print('PASS', name)
    finally:
        close_dialogs(app)
        try:
            with store.connect() as c:
                c.execute("DELETE FROM tasks WHERE title IN ('مهمة من التقويم')")
                c.execute("DELETE FROM calendar_events WHERE title='موعد في تقويم مخفي'")
                for event_id in set(created_events):
                    c.execute('DELETE FROM calendar_events WHERE id=?', (event_id,))
        except Exception:
            pass
        try:
            app.destroy()
        except Exception:
            pass
        shutil.rmtree(HOME, ignore_errors=True)
    print('\nRESULT %d/%d passed, %d failed' % (passed, passed + failed, failed))
    return 0 if failed == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
