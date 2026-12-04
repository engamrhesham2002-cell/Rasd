import sys
import tempfile
import threading
import tkinter as tk
import unittest
from pathlib import Path
from unittest import mock

V45_DIR = Path(__file__).resolve().parent.parent
TESTS_DIR = Path(__file__).resolve().parent
if str(V45_DIR) not in sys.path:
    sys.path.insert(0, str(V45_DIR))
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from _testhome import HOME as TEST_HOME  # noqa: E402
import common
import google_hub as gh
import storage
import rasd_app


class _FakeTabHostApp(
    gh.GoogleHubMixin,
    rasd_app.WorkspaceTabsMixin,
    tk.Tk,
):
    def __init__(self, log_root):
        super().__init__()
        self.withdraw()
        self._log_root = Path(log_root).resolve()
        self.project = ''
        self.root = None
        self.current = None
        self.mode = 'folder'
        self.view_mode = 'files'
        self.folder_group = 'الكل'
        self.project_group = 'الكل'
        self.discipline = 'الكل'
        self.specialty_filter = ''
        self.backstack = []
        self.forwardstack = []
        self._google_hub_hwnds = {}
        self._current_view = None
        self.watch_stop = threading.Event()
        self.watch_root = None

        self._titlebar = tk.Frame(self, bg=common.BG_VOID, height=30)
        self._titlebar.pack(fill='x', side='top')
        self._build_tabbar()
        self._install_test_tracking()

    def _install_test_tracking(self):
        import functools
        for name in ('show_welcome', 'show_lock_screen', 'show_home', 'build_explorer', 'show_google_hub', 'show_relations_view', 'show_search_page'):
            orig = getattr(self, name, None)
            if orig:
                def _wrap(fn, n):
                    @functools.wraps(fn)
                    def _w(*a, **kw):
                        self._current_view = (n, a, kw)
                        r = fn(*a, **kw)
                        self._tabs_on_screen_change(n)
                        return r
                    return _w
                setattr(self, name, _wrap(orig, name))

    def clear(self):
        keep = {id(self._titlebar), id(self._tabbar)}
        for w in list(self.winfo_children()):
            if id(w) not in keep:
                w.destroy()

    def header(self, title_text, show_search=False):
        h = tk.Frame(self, bg=common.BG_HEADER)
        h.pack(fill='x')
        tk.Label(h, text=title_text, bg=common.BG_HEADER, fg=common.FG_PRIMARY).pack(side='left')
        return h

    def show_welcome(self):
        self.clear()

    def show_lock_screen(self):
        self.clear()

    def show_home(self):
        self.clear()
        self.project = ''
        self.root = None
        tk.Label(self, text='Home').pack()

    def open_project(self, root_path):
        rp = Path(root_path).resolve()
        self.root = rp
        self.project = rp.name
        self.current = rp
        self.mode = 'folder'
        self.view_mode = 'files'
        self.backstack = []
        self.forwardstack = []
        self.build_explorer()

    def build_explorer(self):
        self.clear()
        tk.Label(self, text=f'Explorer:{self.project}:{self.current}').pack()


class TestWorkspaceTabsAndNoAi(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.log_dir = Path(self.tmp.name) / 'Log'
        self.proj_a = self.log_dir / 'ProjAlpha'
        self.sub_a = self.proj_a / 'SubA' / 'NestedA'
        self.sub_a.mkdir(parents=True, exist_ok=True)
        self.proj_b = self.log_dir / 'ProjBeta'
        self.sub_b = self.proj_b / 'SubB'
        self.sub_b.mkdir(parents=True, exist_ok=True)

        self.p1 = mock.patch.object(storage, 'LOG', self.log_dir)
        self.p2 = mock.patch('workspace_tabs.is_project_path', side_effect=lambda p: Path(p).resolve() != self.log_dir.resolve() and Path(p).resolve().is_relative_to(self.log_dir.resolve()))
        self.p1.start()
        self.p2.start()

    def tearDown(self):
        self.p2.stop()
        self.p1.stop()
        self.tmp.cleanup()

    def test_no_ai_left_in_app_or_hub(self):
        self.assertFalse((V45_DIR / 'ai_planner.py').exists())
        self.assertNotIn('AiPlannerMixin', [c.__name__ for c in rasd_app.App.__mro__])
        self.assertIn('WorkspaceTabsMixin', [c.__name__ for c in rasd_app.App.__mro__])
        self.assertEqual([k for k, _lbl, _u in gh.GOOGLE_HUB_TABS], ['calendar', 'keep'])

    def test_real_app_init_succeeds_without_tcl_errors(self):
        app = rasd_app.App()
        try:
            app.withdraw()
            app.update_idletasks()
            self.assertTrue(hasattr(app, '_tabbar'))
        finally:
            try:
                app.destroy()
            except Exception:
                pass

    def test_google_hub_uses_full_width_without_ai_panel(self):
        app = _FakeTabHostApp(self.log_dir)
        try:
            app.geometry('1200x700+32000+32000')
            app.deiconify()
            with mock.patch.object(app, '_launch_or_show_google_tab'):
                app.show_google_hub('calendar')
            app.update_idletasks()
            app.update()
            self.assertFalse(hasattr(app, '_google_hub_ai_panel'))
            self.assertGreaterEqual(app.google_host.winfo_width(), 1150)
        finally:
            app.destroy()

    def test_tabbar_visibility_and_multitask_state_preservation(self):
        app = _FakeTabHostApp(self.log_dir)
        try:
            app.geometry('1200x700+20+20')
            app.show_welcome()
            app.update()
            self.assertEqual(app._tabbar.winfo_manager(), '')

            app.show_home()
            app.update()
            self.assertEqual(app._tabbar.winfo_manager(), 'pack')
            self.assertEqual(len(app._tabs), 1)
            t1 = app._active_tab_id

            # فتح مشروع A والدخول لمجلد فرعي داخل التبويب 1
            app.open_project(self.proj_a)
            app.current = self.sub_a
            app.backstack = [self.proj_a]
            app._tabs_sync_current()
            self.assertIn('NestedA', app._tabs[0]['title'])

            # فتح مشروع B في تبويب جديد (2)
            t2 = app.open_project_in_new_tab(self.proj_b)
            app.current = self.sub_b
            app._tabs_sync_current()
            self.assertEqual(len(app._tabs), 2)
            self.assertEqual(app._active_tab_id, t2)

            # فتح Google Calendar في تبويب ثالث (3)
            with mock.patch.object(app, '_launch_or_show_google_tab'):
                t3 = app.open_google_in_new_tab('calendar')
            self.assertEqual(len(app._tabs), 3)
            self.assertEqual(app._tabs_find(t3)[1]['kind'], 'google_calendar')

            # العودة للتبويب الأول: يجب استرجاع ProjAlpha + SubA/NestedA + backstack
            app.switch_tab(t1)
            self.assertEqual(app.project, 'ProjAlpha')
            self.assertEqual(Path(app.current).resolve(), self.sub_a.resolve())
            self.assertEqual([Path(p).resolve() for p in app.backstack], [self.proj_a.resolve()])

            # العودة للتبويب الثاني: يجب استرجاع ProjBeta + SubB
            app.switch_tab(t2)
            self.assertEqual(app.project, 'ProjBeta')
            self.assertEqual(Path(app.current).resolve(), self.sub_b.resolve())
        finally:
            app.destroy()

    def test_pin_duplicate_close_reopen_cycle_and_session(self):
        app = _FakeTabHostApp(self.log_dir)
        try:
            app.geometry('1200x700+20+20')
            app.show_home()
            t1 = app._active_tab_id
            t2 = app.open_project_in_new_tab(self.proj_a)
            t3 = app.duplicate_tab(t2)
            self.assertEqual(len(app._tabs), 3)

            # تثبيت ت2 يجب أن يمنع إغلاقه العادي وينقله لبداية الشريط
            pinned = app.toggle_pin_tab(t2)
            self.assertTrue(pinned)
            self.assertEqual(app._tabs[0]['id'], t2)
            self.assertFalse(app.close_tab(t2))
            self.assertEqual(len(app._tabs), 3)

            # إغلاق ت3 ثم استرجاعه بـ reopen_closed_tab
            self.assertTrue(app.close_tab(t3))
            self.assertEqual(len(app._tabs), 2)
            restored_id = app.reopen_closed_tab()
            self.assertIsNotNone(restored_id)
            self.assertEqual(len(app._tabs), 3)
            self.assertEqual(app._tabs_find(restored_id)[1]['project'], 'ProjAlpha')

            # التنقل بالتبويبات Ctrl+Tab / Ctrl+1..9
            self.assertTrue(app.switch_tab_by_index(1))
            self.assertEqual(app._active_tab_id, t2)
            app.cycle_tab(1)
            self.assertNotEqual(app._active_tab_id, t2)

            # close_other_tabs يترك المثبّت + الهدف فقط
            app.close_other_tabs(t1)
            remaining_ids = {t['id'] for t in app._tabs}
            self.assertEqual(remaining_ids, {t2, t1})

            # اختبار حفظ واسترجاع الجلسة
            app._tabs_save_session()
            app2 = _FakeTabHostApp(self.log_dir)
            try:
                self.assertTrue(app2._tabs_try_restore_session())
                self.assertEqual(len(app2._tabs), 2)
                self.assertTrue(app2._tabs[0]['pinned'])
            finally:
                app2.destroy()
        finally:
            app.destroy()

    def test_quick_palette_live_projects_customization_and_ui(self):
        import quick_palette as qp
        app = rasd_app.App()
        try:
            app.withdraw()
            with mock.patch.object(storage, 'resolve_project_root', return_value=self.log_dir):
                # إضافة مشروع جديد ديناميكيًا والتحقق من ظهوره فورًا في القائمة
                new_proj = self.log_dir / 'BrandNewProj'
                new_proj.mkdir(parents=True, exist_ok=True)
                qp.save_quick_palette_config(qp.QUICK_PALETTE_DEFAULTS)
                items = app.build_quick_palette_items()
                labels = [lbl for _c, lbl, _kw, _fn in items]
                self.assertTrue(any('BrandNewProj' in l for l in labels))

                # إخفاء قسم المشاريع وجوجل عبر التخصيص
                qp.save_quick_palette_config({**qp.QUICK_PALETTE_DEFAULTS, 'show_projects': False, 'show_google': False})
                filtered_items = app.build_quick_palette_items()
                cats = {c for c, _l, _kw, _fn in filtered_items}
                self.assertNotIn('مشروع', cats)
                self.assertNotIn('Google', cats)

                # استعادة الافتراضي وفتح نافذة Omarchy وإعدادات التخصيص
                qp.save_quick_palette_config(qp.QUICK_PALETTE_DEFAULTS)
                app.open_quick_palette()
                app.update_idletasks()
                self.assertIsNotNone(getattr(app, '_quick_palette_win', None))
                self.assertTrue(app._quick_palette_win.winfo_exists())
                app._quick_palette_win.destroy()

                app.open_settings(initial_tab='launcher')
                app.update_idletasks()
                self.assertIsNotNone(getattr(app, '_settings_nb', None))
                self.assertEqual(app._settings_nb.index(app._settings_nb.select()), 1)
                app.close_settings()
        finally:
            qp.save_quick_palette_config(qp.QUICK_PALETTE_DEFAULTS)
            try:
                app.destroy()
            except Exception:
                pass

    def test_bookmarks_bar_global_project_and_toggle(self):
        import workspace as ws
        app = rasd_app.App()
        try:
            app.withdraw()
            with storage.connect() as c:
                c.execute(
                    'INSERT INTO workspace_tools(project, title, kind, path) VALUES(?,?,?,?)',
                    (ws.GLOBAL_BOOKMARK_SCOPE, 'Gemini', 'link', 'https://gemini.google.com'),
                )
                c.execute(
                    'INSERT INTO workspace_tools(project, title, kind, path) VALUES(?,?,?,?)',
                    ('ProjAlpha', 'AutoCAD 2020', 'app', r'C:\Program Files\Autodesk\AutoCAD 2020\acad.exe'),
                )
            app.show_home()
            app.update_idletasks()
            self.assertEqual(app._bookmarks_bar.winfo_manager(), 'pack')
            titles_home = [r['title'] for r in app._bookmarks_query()]
            self.assertIn('Gemini', titles_home)
            self.assertNotIn('AutoCAD 2020', titles_home)

            app.project = 'ProjAlpha'
            app._bookmarks_render()
            titles_proj = [r['title'] for r in app._bookmarks_query()]
            self.assertEqual(set(titles_proj), {'Gemini', 'AutoCAD 2020'})

            app.toggle_bookmarks_bar()
            self.assertEqual(app._bookmarks_bar.winfo_manager(), '')
            app.toggle_bookmarks_bar()
            self.assertEqual(app._bookmarks_bar.winfo_manager(), 'pack')
            self.assertFalse(hasattr(app, '_bm_mgr_btn'))
        finally:
            try:
                app.destroy()
            except Exception:
                pass

    def test_explorer_bookmarks_button_removed_and_welcome_lock_integrated(self):
        app = rasd_app.App()
        try:
            app.withdraw()
            app.store_password('secret123')
            app.show_welcome()
            app.update_idletasks()

            self.assertTrue(app.locked)
            self.assertTrue(hasattr(app, 'password_entry'))
            self.assertTrue(app.password_entry.winfo_exists())
            self.assertTrue(hasattr(app, '_lang_badge'))
            self.assertTrue(hasattr(app, '_caps_badge'))
            self.assertIn('LANG:', app._lang_badge.cget('text'))
            self.assertIn('CAPS:', app._caps_badge.cget('text'))

            # كلمة مرور خاطئة تمنع الدخول وتبقي شاشة الترحيب مقفولة
            app.password_entry.insert(0, 'wrongpass')
            app.enter_app()
            self.assertTrue(app.locked)
            self.assertIn('ACCESS_DENIED', app.login_status.get())

            # كلمة المرور الصحيحة تفتح مباشرة إلى الشاشة الرئيسية بضغطة واحدة
            app.password_entry.insert(0, 'secret123')
            app.enter_app()
            app.update_idletasks()
            self.assertFalse(app.locked)
            self.assertEqual(app._current_view[0], 'show_home')

            # زر إشارات المرجعية في المستكشف تم إزالته
            proj_dir = self.log_dir / 'ProjAlpha'
            proj_dir.mkdir(parents=True, exist_ok=True)
            app.project = 'ProjAlpha'
            app.root = proj_dir
            app.current = proj_dir
            app.folder_group = 'الكل'
            app.project_group = 'الكل'
            app.build_explorer()
            self.assertFalse(hasattr(app, 'workspace_btn'))
        finally:
            app.clear_password()
            try:
                app.destroy()
            except Exception:
                pass


if __name__ == '__main__':
    unittest.main()
