# Rasd - اختبارات محرك وعارض لوحات AutoCAD (cad_engine + cad_viewer)
import os
import sys
import tempfile
import unittest
from pathlib import Path
from PIL import Image, ImageStat

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _testhome import HOME as TEST_HOME  # noqa: E402

import cad_engine as ce  # noqa: E402
import i18n  # noqa: E402


class CadEngineTests(unittest.TestCase):
    def _create_sample_dxf(self, path):
        import ezdxf
        doc = ezdxf.new('R2010')
        doc.layers.add('WALLS', color=1)   # Red
        doc.layers.add('DIMS', color=3)    # Green
        doc.layers.add('TEXTS', color=5)   # Blue

        # Block INSERT test (entities on layer '0' must inherit INSERT layer 'WALLS')
        blk = doc.blocks.new(name='DOOR_BLK')
        blk.add_line((0, 0), (0, 20), dxfattribs={'layer': '0'})
        blk.add_arc((0, 0), radius=20, start_angle=0, end_angle=90, dxfattribs={'layer': '0'})

        msp = doc.modelspace()
        msp.add_line((0, 0), (100, 0), dxfattribs={'layer': 'WALLS'})
        msp.add_lwpolyline([(0, 0), (100, 0), (100, 60), (0, 60)], close=True, dxfattribs={'layer': 'DIMS'})
        msp.add_circle((50, 30), radius=12, dxfattribs={'layer': 'DIMS'})
        msp.add_arc((50, 30), radius=18, start_angle=0, end_angle=180, dxfattribs={'layer': 'WALLS'})
        msp.add_ellipse((50, 30), major_axis=(15, 0), ratio=0.5, dxfattribs={'layer': 'DIMS'})
        msp.add_blockref('DOOR_BLK', (10, 0), dxfattribs={'layer': 'WALLS'})
        msp.add_text('غرفة التحكم', height=6, dxfattribs={'layer': 'TEXTS', 'insert': (30, 30)})

        # Paper space layout test
        ps = doc.layout('Layout1')
        ps.add_line((0, 0), (50, 50), dxfattribs={'layer': 'WALLS'})

        doc.saveas(str(path))
        return path

    def test_load_dxf_layers_layouts_blocks_and_extents(self):
        with tempfile.TemporaryDirectory() as td:
            dxf_path = self._create_sample_dxf(Path(td) / 'sample.dxf')
            doc = ce.load_cad_document(dxf_path)

            self.assertEqual(doc.source_kind, 'dxf')
            self.assertIn('Model', doc.layout_order)
            self.assertIn('Layout1', doc.layout_order)

            model = doc.layouts['Model']
            self.assertIn('WALLS', model.layers)
            self.assertIn('DIMS', model.layers)
            self.assertIn('TEXTS', model.layers)
            self.assertGreaterEqual(len(model.primitives), 5)  # includes flattened block entities
            self.assertEqual(len(model.texts), 1)
            self.assertEqual(model.texts[0][3], 'غرفة التحكم')

            minx, miny, maxx, maxy = model.extents
            self.assertLessEqual(minx, 0.0)
            self.assertGreaterEqual(maxx, 100.0)
            self.assertGreaterEqual(maxy, 60.0)

    def test_viewport_rendering_layers_bg_and_monochrome(self):
        with tempfile.TemporaryDirectory() as td:
            dxf_path = self._create_sample_dxf(Path(td) / 'render.dxf')
            doc = ce.load_cad_document(dxf_path)
            model = doc.layouts['Model']
            center, zoom = ce.fit_zoom_and_center(model.extents, 500, 380)

            all_layers = set(model.layers.keys())
            img_dark = ce.render_cad_viewport(model, 500, 380, center, zoom, visible_layers=all_layers, bg_mode='dark')
            img_light = ce.render_cad_viewport(model, 500, 380, center, zoom, visible_layers=all_layers, bg_mode='light')
            img_mono = ce.render_cad_viewport(model, 500, 380, center, zoom, visible_layers=all_layers, bg_mode='dark', monochrome=True)
            img_hidden = ce.render_cad_viewport(model, 500, 380, center, zoom, visible_layers=set(), bg_mode='dark')

            self.assertEqual(img_dark.size, (500, 380))
            self.assertEqual(img_light.getpixel((0, 0)), (255, 255, 255))
            self.assertEqual(img_dark.getpixel((0, 0)), (11, 15, 20))
            # مع إخفاء جميع الطبقات تصبح الصورة بلون الخلفية تمامًا بينما في الوضع العادي فيها رسم واضح
            self.assertEqual(ImageStat.Stat(img_hidden).stddev, [0.0, 0.0, 0.0])
            self.assertGreater(max(ImageStat.Stat(img_dark).stddev), 5.0)
            self.assertGreater(max(ImageStat.Stat(img_mono).stddev), 5.0)

            # تصدير PDF فيكتوري فائق الدقة وصورة PNG فائقة الدقة (سواء للوحة الكاملة Fit أو لنافذة زوم Zoom Window)
            out_pdf_full = Path(td) / 'cad_full_vector.pdf'
            ce.export_cad_vector_pdf(model, out_pdf_full, target_extents=model.extents, visible_layers=all_layers, bg_mode='dark')
            self.assertTrue(out_pdf_full.is_file())
            self.assertTrue(out_pdf_full.read_bytes().startswith(b'%PDF'))

            zoom_win_ext = (30.0, 15.0, 70.0, 45.0)
            out_pdf_win = Path(td) / 'cad_window_vector.pdf'
            ce.export_cad_vector_pdf(model, out_pdf_win, target_extents=zoom_win_ext, visible_layers=all_layers, bg_mode='light', pad_ratio=0.0)
            self.assertTrue(out_pdf_win.is_file())

            uhd_win_img = ce.render_cad_ultra_hd_image(
                model, target_extents=zoom_win_ext, visible_layers=all_layers,
                bg_mode='dark', long_side_px=1600, pad_ratio=0.0,
            )
            self.assertEqual(max(uhd_win_img.size), 1600)
            self.assertGreater(max(ImageStat.Stat(uhd_win_img).stddev), 3.0)

    def test_measurements_and_converter_override(self):
        d = ce.measure_distance((0, 0), (3, 4))
        self.assertAlmostEqual(d['dist'], 5.0)
        self.assertAlmostEqual(d['dx'], 3.0)
        self.assertAlmostEqual(d['dy'], 4.0)

        a = ce.measure_polygon_area([(0, 0), (10, 0), (10, 5), (0, 5)])
        self.assertAlmostEqual(a['area'], 50.0)
        self.assertAlmostEqual(a['perimeter'], 30.0)

        # حفظ واسترجاع مسار محوّل DWG المخصص
        with tempfile.TemporaryDirectory() as td:
            fake_conv = Path(td) / 'ODAFileConverter.exe'
            fake_conv.write_bytes(b'MZ')
            ce.save_dwg_converter_path(fake_conv)
            kind, found = ce.find_dwg_converter()
            self.assertEqual(kind, 'oda')
            self.assertEqual(Path(found).resolve(), fake_conv.resolve())
            ce.save_dwg_converter_path('')

    def test_negative_bulge_ocs_instancing_and_viewports(self):
        """اختبار انحدار (Regression): عدم تحوّل أقواس bulge السالبة لدوائر عملاقة، ودعم OCS والبلوكات المتكررة."""
        import ezdxf
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'regression_civil.dxf'
            doc = ezdxf.new('R2010')
            doc.layers.add('ROAD', color=5)      # Deep blue
            doc.layers.add('TREES', color=3)     # Green
            doc.layers.add('OUTLIER', color=1)

            # بلوك شجرة يتكرر 5 مرات (يُختبر كـ Leaf Symbol Instance)
            tree = doc.blocks.new(name='TREE_SYM')
            tree.add_circle((0, 0), radius=1.5, dxfattribs={'layer': '0'})
            tree.add_line((-1, 0), (1, 0), dxfattribs={'layer': '0'})

            msp = doc.modelspace()
            # مضلع بـ bulge سالب (قوس صغير باتجاه عقارب الساعة حول زاوية رصيف بعرض 100×50)
            pts = [
                (1000.0, 2000.0, 0.0),
                (1080.0, 2000.0, -0.25),   # قوس CW صغير جدًا، كان سابقًا يتحول لدائرة ضخمة!
                (1100.0, 2020.0, 0.0),
                (1100.0, 2050.0, 0.0),
                (1000.0, 2050.0, 0.0),
            ]
            msp.add_lwpolyline(pts, format='xyb', close=True, dxfattribs={'layer': 'ROAD'})

            # قوس مقلوب بـ OCS extrusion=(0, 0, -1): إحداثي X في OCS سالب ليصبح موجبًا في WCS (حول X=+1050)
            msp.add_arc(center=(-1050.0, 2025.0, 0.0), radius=8.0, start_angle=0, end_angle=90,
                        dxfattribs={'layer': 'ROAD', 'extrusion': (0, 0, -1)})

            for i in range(5):
                msp.add_blockref('TREE_SYM', (1010.0 + i * 18.0, 2025.0), dxfattribs={'layer': 'TREES'})

            doc.saveas(str(p))
            cad = ce.load_cad_document(p, use_cache=False)
            model = cad.layouts['Model']

            minx, miny, maxx, maxy = model.extents
            # يجب أن تبقى حدود اللوحة محصورة بدقة حول (1000..1100, 2000..2050) بدون أي دائرة عملاقة أو انعكاس لـ -1050!
            self.assertGreaterEqual(minx, 990.0)
            self.assertLessEqual(maxx, 1110.0)
            self.assertGreaterEqual(miny, 1990.0)
            self.assertLessEqual(maxy, 2060.0)
            self.assertEqual(len(model.instances), 5)

            # التحقق من ملاءمة طبقة الأشجار منفردة ورسمها
            tree_ext = ce.compute_visible_extents(model, {'TREES'})
            self.assertGreaterEqual(tree_ext[0], 1005.0)
            center, zoom = ce.fit_zoom_and_center(model.extents, 640, 420)
            im = ce.render_cad_viewport(model, 640, 420, center, zoom, visible_layers={'ROAD', 'TREES'}, bg_mode='dark')
            self.assertGreater(max(ImageStat.Stat(im).stddev), 4.0)

    def test_cad_viewer_translations(self):
        prev = i18n.get_language()
        try:
            i18n.set_language('en')
            self.assertEqual(i18n.tr('[🔍 عارض CAD التفاعلي]'), '[🔍 Interactive CAD Viewer]')
            self.assertEqual(i18n.tr('📐 معاينة في عارض CAD التفاعلي'), '📐 Open in CAD Viewer')
            self.assertEqual(i18n.tr('📏 قياس مسافة'), '📏 Distance')
            self.assertEqual(i18n.tr('⬟ قياس مساحة'), '⬟ Area')
        finally:
            i18n.set_language(prev)

    def test_prewarm_huge_dwg_skips_heavy_conversion(self):
        import main
        from unittest import mock
        from PIL import Image
        with tempfile.TemporaryDirectory() as td:
            dwg = Path(td) / 'huge_test.dwg'
            # sparse / large stat size mock without writing 40MB to disk
            dwg.write_bytes(b'AC1032' + b'\x00' * 128)
            fake_stat = mock.MagicMock()
            fake_stat.st_size = 50 * 1024 * 1024
            fake_stat.st_mtime_ns = 123456789
            fake_stat.st_mode = 0o100644
            cached_png = Path(td) / 'huge_cached.png'

            orig_stat = Path.stat
            def _stat_side_effect(self_p, *a, **kw):
                if self_p.name == 'huge_test.dwg':
                    return fake_stat
                return orig_stat(self_p, *a, **kw)

            with mock.patch.object(Path, 'stat', _stat_side_effect), \
                 mock.patch('preview_render.PreviewRenderMixin._cad_cache_path', return_value=cached_png), \
                 mock.patch('preview_render.PreviewRenderMixin._fast_dwg_thumbnail', return_value=Image.new('RGB', (120, 80), (10, 20, 30))), \
                 mock.patch('cad_engine.convert_dwg_to_dxf_cached') as m_conv, \
                 mock.patch('cad_engine.load_cad_document') as m_load:
                rc = main._run_cad_prewarm_cli(str(dwg), 'dark')
            self.assertEqual(rc, 0)
            m_conv.assert_not_called()
            m_load.assert_not_called()
            self.assertTrue(cached_png.is_file())

    def test_corrupt_geom_cache_recovers_cleanly(self):
        import ezdxf
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'recover_cache.dxf'
            doc = ezdxf.new('R2018')
            doc.modelspace().add_line((0, 0), (100, 100))
            doc.saveas(str(p))

            gpath = ce._geom_cache_path(p)
            gpath.parent.mkdir(parents=True, exist_ok=True)
            gpath.write_bytes(b'corrupt-truncated-pickle-data')
            try:
                cad = ce.load_cad_document(p, use_cache=True)
                self.assertIn('Model', cad.layouts)
                self.assertFalse(gpath.is_file())
            finally:
                if gpath.is_file():
                    gpath.unlink(missing_ok=True)

    def test_corrupt_png_cache_recovers_cleanly(self):
        from preview_render import PreviewRenderMixin
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'sample_broken.dwg'
            p.write_bytes(b'AC1032' + b'\x00' * 128)
            bad_png = Path(td) / 'bad_preview.png'
            bad_png.write_bytes(b'not-a-valid-png')
            helper = PreviewRenderMixin()
            helper.cad_preview_bg = 'dark'
            from unittest import mock
            with mock.patch.object(helper, '_cad_cache_path', return_value=bad_png), \
                 mock.patch.object(helper, '_spawn_cad_prewarm_subprocess', return_value=False), \
                 mock.patch.object(helper, '_extract_dwg_thumbnail', return_value=(None, 'fallback')):
                im, _note = helper._cad_preview(p)
            self.assertIsNotNone(im)
            self.assertFalse(bad_png.is_file())

    def test_prepare_cad_geom_cli_creates_cache(self):
        import ezdxf, main
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'cli_prep.dxf'
            doc = ezdxf.new('R2018')
            doc.modelspace().add_line((0, 0), (50, 50))
            doc.saveas(str(p))
            rc = main._run_prepare_cad_geom_cli(str(p))
            self.assertEqual(rc, 0)

    def test_system_profile_resource_policy_battery_and_ram(self):
        import system_profile as sp
        high_ac = sp.compute_resource_policy({
            'total_ram_gb': 32.0, 'avail_ram_gb': 18.0, 'mem_load_pct': 44,
            'cpu_count': 12, 'on_battery': False, 'battery_pct': 100, 'battery_saver': False,
        })
        self.assertEqual(high_ac['mode'], 'performance')
        self.assertTrue(high_ac['prewarm_enabled'])
        self.assertEqual(high_ac['prewarm_max_bytes'], 35 * 1024 * 1024)
        self.assertEqual(high_ac['cad_overscan_px'], 200)

        battery_eco = sp.compute_resource_policy({
            'total_ram_gb': 16.0, 'avail_ram_gb': 9.0, 'mem_load_pct': 45,
            'cpu_count': 8, 'on_battery': True, 'battery_pct': 75, 'battery_saver': False,
        })
        self.assertEqual(battery_eco['mode'], 'eco')
        self.assertTrue(battery_eco['prewarm_enabled'])
        self.assertEqual(battery_eco['prewarm_max_bytes'], 15 * 1024 * 1024)
        self.assertEqual(battery_eco['cad_overscan_px'], 96)
        self.assertEqual(battery_eco['bg_priority_class'], 0x00000040)

        critical_bat = sp.compute_resource_policy({
            'total_ram_gb': 8.0, 'avail_ram_gb': 3.5, 'mem_load_pct': 60,
            'cpu_count': 4, 'on_battery': True, 'battery_pct': 15, 'battery_saver': True,
        })
        self.assertFalse(critical_bat['prewarm_enabled'])

        low_ram = sp.compute_resource_policy({
            'total_ram_gb': 8.0, 'avail_ram_gb': 1.2, 'mem_load_pct': 90,
            'cpu_count': 4, 'on_battery': False, 'battery_pct': 100, 'battery_saver': False,
        })
        self.assertFalse(low_ram['prewarm_enabled'])
        sp.reclaim_memory_now()

    def test_quick_palette_items_include_projects_tools_and_settings(self):
        from quick_palette import QuickPaletteMixin
        class DummyApp(QuickPaletteMixin):
            project = 'DemoProj'
            root = Path('.')
            show_home = lambda self: None
            open_project = lambda self, d: None
            show_google_hub = lambda self, tab='calendar': None
            show_task_calendar = lambda self, p=None: None
            show_tasks = lambda self, p=None: None
            show_relations_view = lambda self, p, show_all=False: None
            show_collection = lambda self, k: None
            toggle_preview_panel = lambda self: None
            toggle_workspace_rail = lambda self: None
            open_settings = lambda self: None
            check_for_updates = lambda self, manual=False: None
        items = DummyApp().build_quick_palette_items()
        labels = ' '.join(lbl for _c, lbl, _kw, _fn in items)
        self.assertIn('Google Calendar', labels)
        self.assertNotIn('Google Tasks', labels)
        self.assertIn('Google Keep', labels)
        self.assertIn('الإعدادات', labels)
        self.assertIn('قائمة المساحة اليمنى', labels)

    def test_google_hub_tabs_and_profile(self):
        import google_hub as gh
        keys = [k for k, _lbl, _u in gh.GOOGLE_HUB_TABS]
        self.assertEqual(keys, ['calendar', 'keep'])
        prof = gh._google_web_profile_dir()
        self.assertTrue(str(prof).endswith('google_web_profile'))
        browser = gh._find_chromium_browser()
        self.assertTrue(browser is None or browser.is_file())

    def test_packed_geometry_cache_roundtrip_and_cancel_check(self):
        import ezdxf
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'packed_stress.dxf'
            doc = ezdxf.new('R2010')
            doc.layers.add('GRID', color=2)
            doc.layers.add('PIPES', color=4)
            msp = doc.modelspace()
            # 1,500 خط ثنائي + مضلعات لاختبار المسار المتجهي المضغوط
            for i in range(1500):
                msp.add_line((i * 2.0, 0.0), (i * 2.0, 100.0), dxfattribs={'layer': 'GRID'})
            msp.add_lwpolyline([(0, 10), (3000, 10), (3000, 90), (0, 90)], close=True, dxfattribs={'layer': 'PIPES'})
            doc.saveas(str(p))

            cad = ce.load_cad_document(p, use_cache=True)
            model = cad.layouts['Model']
            self.assertIsInstance(model.primitives, ce._PackedPrimitivesView)
            self.assertEqual(len(model.primitives), 1501)
            self.assertIsNotNone(model._prim_verts)
            self.assertIsNotNone(model._prim_offsets)
            # التحقق من Indexing / Slicing / Negative Index
            first = model.primitives[0]
            last = model.primitives[-1]
            self.assertEqual(first[0], 'GRID')
            self.assertEqual(last[0], 'PIPES')
            self.assertEqual(len(model.primitives[:5]), 5)

            # التحقق من compute_visible_extents بدون تخصيص قوائم
            ext_pipes = ce.compute_visible_extents(model, {'PIPES'})
            self.assertAlmostEqual(ext_pipes[0], 0.0, delta=1.0)
            self.assertAlmostEqual(ext_pipes[2], 3000.0, delta=1.0)

            # التحقق من الإلغاء الفوري أثناء الرندر
            c, z = ce.fit_zoom_and_center(model.extents, 600, 400)
            aborted = ce.render_cad_viewport(model, 600, 400, c, z, cancel_check=lambda: True)
            self.assertIsNone(aborted)

            # رندر فعلي سليم
            im = ce.render_cad_viewport(model, 600, 400, c, z, visible_layers={'GRID', 'PIPES'}, bg_mode='dark')
            self.assertIsNotNone(im)
            self.assertGreater(max(ImageStat.Stat(im).stddev), 5.0)

    def test_smart_resource_policy_cpu_busy_and_prewarm_cooldown(self):
        import system_profile as sp
        from preview_render import PreviewRenderMixin
        from unittest import mock

        cpu_busy = sp.compute_resource_policy({
            'total_ram_gb': 16.0, 'avail_ram_gb': 10.0, 'mem_load_pct': 38,
            'cpu_count': 8, 'cpu_load_pct': 82, 'on_battery': False, 'battery_pct': 100, 'battery_saver': False,
        })
        self.assertTrue(cpu_busy['cpu_busy'])
        self.assertFalse(cpu_busy['prewarm_enabled'])

        with tempfile.TemporaryDirectory() as td:
            # ملف DXF ضخم يجب تجاهله في الخلفية بدون استدعاء subprocess
            big_dxf = Path(td) / 'huge_bg.dxf'
            big_dxf.write_bytes(b'0\nSECTION\n')
            helper = PreviewRenderMixin()
            helper.cad_preview_bg = 'dark'
            fake_stat = mock.MagicMock()
            fake_stat.st_size = 60 * 1024 * 1024
            fake_stat.st_mtime_ns = 999999
            fake_stat.st_mode = 0o100644
            orig_stat = Path.stat
            def _stat_se(self_p, *a, **kw):
                if self_p.name == 'huge_bg.dxf':
                    return fake_stat
                return orig_stat(self_p, *a, **kw)
            with mock.patch.object(Path, 'stat', _stat_se), \
                 mock.patch.object(helper, '_spawn_cad_prewarm_subprocess') as m_spawn:
                ok = helper.prewarm_cad_preview_file(big_dxf)
            self.assertFalse(ok)
            m_spawn.assert_not_called()

            # ملف DWG بدون محول وبدون مصغرة يدخل cooldown ولا يعيد المحاولة مباشرة
            no_conv_dwg = Path(td) / 'no_conv.dwg'
            no_conv_dwg.write_bytes(b'AC1032' + b'\x00' * 128)
            png_target = Path(td) / 'no_conv.png'
            with mock.patch.object(helper, '_cad_cache_path', return_value=png_target), \
                 mock.patch('cad_engine.find_dwg_converter', return_value=(None, None)), \
                 mock.patch.object(helper, '_fast_dwg_thumbnail', return_value=None) as m_thumb:
                self.assertFalse(helper.prewarm_cad_preview_file(no_conv_dwg))
                self.assertFalse(helper.prewarm_cad_preview_file(no_conv_dwg))
                self.assertEqual(m_thumb.call_count, 1)

    def test_viewport_cancel_check_propagation_and_prune_cache(self):
        import os
        import time
        import numpy as np
        from unittest import mock

        model_ly = ce.CadLayoutData(
            name='Model',
            layers={'0': {'name': '0', 'color': (255, 255, 255), 'on': True, 'count': 1}},
            primitives=[('0', (255, 255, 255), np.array([[0.0, 0.0], [100.0, 100.0]], dtype=np.float32), (0.0, 0.0, 100.0, 100.0), False)],
            extents=(0.0, 0.0, 100.0, 100.0),
            total_entities=1,
        )
        ce._finalize_layout(model_ly, {})
        ps_ly = ce.CadLayoutData(
            name='Layout1',
            layers={'0': {'name': '0', 'color': (255, 255, 255), 'on': True, 'count': 1}},
            viewports=[{'paper_bbox': (0.0, 0.0, 200.0, 200.0), 'model_bbox': (0.0, 0.0, 100.0, 100.0), 'frozen_layers': frozenset()}],
            extents=(0.0, 0.0, 200.0, 200.0),
            total_entities=1,
        )
        ce._finalize_layout(ps_ly, {}, model_layout=model_ly)

        calls = {'n': 0}
        def _cancel_on_inner():
            calls['n'] += 1
            return calls['n'] >= 1

        c, z = ce.fit_zoom_and_center(ps_ly.extents, 400, 400)
        res = ce.render_cad_viewport(ps_ly, 400, 400, c, z, cancel_check=_cancel_on_inner)
        self.assertIsNone(res)

        with tempfile.TemporaryDirectory() as td:
            log_dir = Path(td)
            croot = log_dir / '.preview_cache'
            dxf_dir = croot / 'cad_dxf'
            geom_dir = croot / 'cad_geom'
            dxf_dir.mkdir(parents=True, exist_ok=True)
            geom_dir.mkdir(parents=True, exist_ok=True)

            old_part = geom_dir / 'stale.pkl.part'
            old_part.write_bytes(b'1234')
            old_ts = time.time() - 7200
            os.utime(old_part, (old_ts, old_ts))

            f1 = dxf_dir / 'a.dxf'
            f2 = dxf_dir / 'b.dxf'
            f1.write_bytes(b'x' * (700 * 1024))
            f2.write_bytes(b'y' * (700 * 1024))
            os.utime(f1, (time.time() - 100, time.time() - 100))

            with mock.patch.object(ce, 'LOG', log_dir):
                removed = ce.prune_cad_cache(max_dxf_mb=1, max_geom_mb=1, max_png_mb=1, max_age_days=21)
            self.assertGreaterEqual(removed, 2)
            self.assertFalse(old_part.exists())
            self.assertFalse(f1.exists())
            self.assertTrue(f2.exists())

    def test_viewer_mousewheel_zoom_and_layers_scroll(self):
        import time as _t
        import tkinter as tk
        from tkinter import ttk
        from cad_viewer import CadViewerMixin

        class _Host(tk.Tk, CadViewerMixin):
            pass

        with tempfile.TemporaryDirectory() as td:
            dxf_path = self._create_sample_dxf(Path(td) / 'ui_wheel.dxf')
            app = _Host()
            app.withdraw()
            try:
                win = app.open_cad_viewer(dxf_path)
                win.geometry('1180x760+80+80')
                labels, canvases, trees, buttons = [], [], [], []
                for _ in range(120):
                    app.update()
                    _t.sleep(0.03)
                    labels, canvases, trees, buttons = [], [], [], []
                    def _walk(w):
                        for c in w.winfo_children():
                            if isinstance(c, tk.Canvas): canvases.append(c)
                            elif isinstance(c, tk.Label): labels.append(c)
                            elif isinstance(c, ttk.Treeview): trees.append(c)
                            elif isinstance(c, tk.Button): buttons.append(c)
                            _walk(c)
                    _walk(win)
                    if any('Zoom:' in str(l.cget('text')) for l in labels):
                        break
                canvas = canvases[0]
                tv = trees[0]
                app.update()
                cx = canvas.winfo_rootx() + max(20, canvas.winfo_width() // 2)
                cy = canvas.winfo_rooty() + max(20, canvas.winfo_height() // 2)
                tx = tv.winfo_rootx() + max(10, tv.winfo_width() // 2)
                ty = tv.winfo_rooty() + max(10, tv.winfo_height() // 2)

                def _zoom_txt():
                    return next(str(l.cget('text')) for l in labels if 'Zoom:' in str(l.cget('text')))

                self.assertIn('Zoom: 100%', _zoom_txt())

                # Scroll over layers_tv while canvas has focus -> must NOT zoom canvas
                canvas.focus_set()
                app.update()
                canvas.event_generate('<MouseWheel>', delta=-120, rootx=tx, rooty=ty)
                app.update(); _t.sleep(0.15); app.update()
                self.assertIn('Zoom: 100%', _zoom_txt())

                # Scroll over canvas -> must zoom
                canvas.event_generate('<MouseWheel>', delta=120, rootx=cx, rooty=cy)
                app.update(); _t.sleep(0.15); app.update()
                self.assertNotIn('Zoom: 100%', _zoom_txt())
                after_canvas_wheel = _zoom_txt()

                # Focus on toolbar button, scroll over canvas -> must still zoom via win binding
                buttons[0].focus_set()
                app.update()
                win.event_generate('<MouseWheel>', delta=120, rootx=cx, rooty=cy)
                app.update(); _t.sleep(0.15); app.update()
                self.assertNotEqual(_zoom_txt(), after_canvas_wheel)
            finally:
                try:
                    win.destroy()
                except Exception:
                    pass
                app.destroy()

    def test_insert_layer0_byblock_bylayer_multilayer_and_minsert(self):
        import ezdxf
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'blocks_layers.dxf'
            doc = ezdxf.new('R2010')
            doc.layers.add('WALLS', color=1)    # Red (255, 0, 0)
            doc.layers.add('PIPE', color=3)     # Green (0, 255, 0)
            doc.layers.add('HIDDEN_L', color=5) # Blue (0, 0, 255)
            doc.layers.get('HIDDEN_L').off()
            doc.layers.add('FROZEN_L', color=6) # Magenta
            doc.layers.get('FROZEN_L').freeze()
            doc.layers.add('EMPTY_L', color=2)  # Yellow, 0 entities

            # Multi-layer leaf block: first item on HIDDEN_L, second on PIPE, third on '0' with BYBLOCK color (aci=0)
            mb = doc.blocks.new(name='MULTI_SYM')
            mb.add_line((0, 0), (10, 0), dxfattribs={'layer': 'HIDDEN_L'})
            mb.add_line((0, 5), (10, 5), dxfattribs={'layer': 'PIPE'})
            mb.add_line((0, 10), (10, 10), dxfattribs={'layer': '0', 'color': 0})  # BYBLOCK
            mb.add_solid([(0, 0), (4, 0), (0, 4), (4, 4)], dxfattribs={'layer': 'PIPE'})

            msp = doc.modelspace()
            # Insert MULTI_SYM 3 times on WALLS with explicit color=2 (Yellow) -> becomes leaf symbol block
            for i in range(3):
                msp.add_blockref('MULTI_SYM', (i * 20.0, 0.0), dxfattribs={'layer': 'WALLS', 'color': 2})
            # Case-insensitive layer name ('walls' should map to 'WALLS', not duplicate)
            msp.add_line((0, 30), (50, 30), dxfattribs={'layer': 'walls'})
            # MINSERT 2x3 grid
            grid_blk = doc.blocks.new(name='GRID_CELL')
            grid_blk.add_circle((0, 0), radius=1.0, dxfattribs={'layer': '0'})
            msp.add_blockref('GRID_CELL', (0, 50), dxfattribs={
                'layer': 'PIPE', 'row_count': 2, 'column_count': 3,
                'row_spacing': 10.0, 'column_spacing': 10.0,
            })
            doc.saveas(str(p))

            cad = ce.load_cad_document(p, use_cache=False)
            model = cad.layouts['Model']

            # All doc.layers must be present (including off, frozen, and empty!)
            for lname in ('WALLS', 'PIPE', 'HIDDEN_L', 'FROZEN_L', 'EMPTY_L', '0'):
                self.assertIn(lname, model.layers)
            self.assertNotIn('walls', model.layers)  # normalized to WALLS
            self.assertFalse(model.layers['HIDDEN_L']['on'])
            self.assertTrue(model.layers['HIDDEN_L']['off'])
            self.assertFalse(model.layers['FROZEN_L']['on'])
            self.assertTrue(model.layers['FROZEN_L']['frozen'])

            # MINSERT 2x3 -> 6 instances + 3 MULTI_SYM instances = 9 instances
            self.assertEqual(len(model.instances), 9)

            # Multi-layer leaf block: even when HIDDEN_L (primary_layer) and WALLS (ins_lyr) are OFF,
            # isolating ONLY {'PIPE'} MUST still render the PIPE geometry inside MULTI_SYM!
            c, z = ce.fit_zoom_and_center((-5, -5, 65, 20), 400, 300)
            im_pipe_only = ce.render_cad_viewport(model, 400, 300, c, z, visible_layers={'PIPE'}, bg_mode='dark')
            self.assertGreater(max(ImageStat.Stat(im_pipe_only).stddev), 2.0)

            # Turning on ONLY {'WALLS'} renders the layer-'0' BYBLOCK line with the INSERT's yellow color!
            im_walls_only = ce.render_cad_viewport(model, 400, 300, c, z, visible_layers={'WALLS'}, bg_mode='dark')
            self.assertGreater(max(ImageStat.Stat(im_walls_only).stddev), 1.0)

    def test_large_coordinate_float64_precision_and_aligned_text(self):
        import ezdxf
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'utm_precision.dxf'
            doc = ezdxf.new('R2010')
            msp = doc.modelspace()
            ox, oy = 237222882.55, 872725399.47
            for i in range(10):
                msp.add_line((ox + i * 2.5, oy), (ox + i * 2.5, oy + 20.0))
            # Aligned TEXT whose insert is at (0,0) but align_point is at the real drawing coordinate
            t = msp.add_text('VALVE CHAMBER', height=2.5, dxfattribs={
                'insert': (0.0, 0.0),
                'align_point': (ox + 10.0, oy + 10.0),
                'halign': 1,
                'valign': 2,
            })
            doc.saveas(str(p))

            cad = ce.load_cad_document(p, use_cache=False)
            model = cad.layouts['Model']
            # Verify float64 precision preserved (all 10 distinct X positions survive, unlike float32!)
            xs = sorted({round(float(model._prim_verts[i, 0]), 2) for i in range(len(model._prim_verts))})
            self.assertEqual(len(xs), 10)
            self.assertAlmostEqual(xs[-1] - xs[0], 22.5, delta=0.05)

            # Aligned text must be placed near ox+10, oy+10, NOT at (0, 0)
            self.assertEqual(len(model.texts), 1)
            self.assertAlmostEqual(model.texts[0][0], ox + 10.0, delta=0.1)
            self.assertAlmostEqual(model.texts[0][1], oy + 10.0, delta=0.1)

            c, z = ce.fit_zoom_and_center(model.extents, 500, 400)
            im = ce.render_cad_viewport(model, 500, 400, c, z, bg_mode='dark')
            self.assertGreater(max(ImageStat.Stat(im).stddev), 5.0)

    def test_entities_fidelity_bulge_hatch_dim_spline_solid_3dface_mtext(self):
        import ezdxf
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'fidelity.dxf'
            doc = ezdxf.new('R2010')
            doc.layers.add('GEO', color=4)
            doc.layers.add('HATCHES', color=2)
            doc.layers.add('DIMS', color=3)
            msp = doc.modelspace()

            # LWPOLYLINE with positive & negative bulges
            msp.add_lwpolyline([(0, 0, 0.5), (20, 0, -0.5), (40, 0, 0.0)], format='xyb', dxfattribs={'layer': 'GEO'})
            # Solid HATCH
            h = msp.add_hatch(color=2, dxfattribs={'layer': 'HATCHES'})
            h.paths.add_polyline_path([(0, 20), (20, 20), (20, 35), (0, 35)], is_closed=True)
            # SPLINE & ELLIPSE
            msp.add_spline([(0, 40), (10, 50), (20, 42), (30, 55)], dxfattribs={'layer': 'GEO'})
            msp.add_ellipse((50, 25), major_axis=(10, 0), ratio=0.6, dxfattribs={'layer': 'GEO'})
            # 3DFACE cyclic vertex order check (must NOT swap v2/v3)
            msp.add_3dface([(60, 0), (70, 0), (70, 10), (60, 10)], dxfattribs={'layer': 'GEO'})
            # Linear DIMENSION rendered via virtual_entities()
            dim = msp.add_linear_dim(base=(0, -10), p1=(0, 0), p2=(40, 0), dxfattribs={'layer': 'DIMS'})
            dim.render()
            # Formatted multiline MTEXT
            msp.add_mtext(r'{\fArial|b1;LINE 1 %%c100}\P\H0.8x;LINE 2 90%%d %%p0.5', dxfattribs={
                'insert': (5, 60), 'char_height': 4.0, 'layer': 'GEO',
            })
            doc.saveas(str(p))

            cad = ce.load_cad_document(p, use_cache=False)
            model = cad.layouts['Model']
            # Verify MTEXT cleanup & multiline preserved
            mtext_vals = [t[3] for t in model.texts if 'LINE 1' in t[3]]
            self.assertEqual(len(mtext_vals), 1)
            self.assertIn('Ø100', mtext_vals[0])
            self.assertIn('\n', mtext_vals[0])
            self.assertIn('°', mtext_vals[0])
            self.assertIn('±', mtext_vals[0])
            # Verify DIMENSION geometry extracted
            self.assertGreater(model.layers['DIMS']['count'], 0)
            # Verify HATCH solid extracted
            self.assertGreater(model.layers['HATCHES']['count'], 0)
            # Verify 3DFACE did not swap v2/v3 (segment from (70,0) -> (70,10) -> (60,10))
            found_3dface = False
            for lyr, _rgb, arr, _bb, _sol in model.primitives:
                if lyr == 'GEO' and len(arr) == 5 and abs(arr[0, 0] - 60.0) < 0.01 and abs(arr[2, 0] - 70.0) < 0.01 and abs(arr[2, 1] - 10.0) < 0.01:
                    found_3dface = True
                    break
            self.assertTrue(found_3dface)

            c, z = ce.fit_zoom_and_center(model.extents, 600, 450)
            im = ce.render_cad_viewport(model, 600, 450, c, z, bg_mode='dark')
            self.assertGreater(max(ImageStat.Stat(im).stddev), 5.0)

    def test_viewer_layers_panel_completeness_and_toggle(self):
        import time as _t
        import tkinter as tk
        from tkinter import ttk
        from cad_viewer import CadViewerMixin
        import ezdxf

        class _Host(tk.Tk, CadViewerMixin):
            pass

        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'ui_layers.dxf'
            doc = ezdxf.new('R2010')
            doc.layers.add('L_ON', color=1)
            doc.layers.add('L_OFF', color=3)
            doc.layers.get('L_OFF').off()
            doc.layers.add('L_FROZEN', color=5)
            doc.layers.get('L_FROZEN').freeze()
            doc.layers.add('L_EMPTY', color=2)
            doc.modelspace().add_line((0, 0), (100, 0), dxfattribs={'layer': 'L_ON'})
            doc.modelspace().add_line((0, 10), (100, 10), dxfattribs={'layer': 'L_OFF'})
            doc.saveas(str(p))

            app = _Host()
            app.withdraw()
            try:
                win = app.open_cad_viewer(p)
                win.geometry('1180x760+80+80')
                trees = []
                for _ in range(120):
                    app.update()
                    _t.sleep(0.03)
                    trees = []
                    def _walk(w):
                        for c in w.winfo_children():
                            if isinstance(c, ttk.Treeview):
                                trees.append(c)
                            _walk(c)
                    _walk(win)
                    if trees and len(trees[0].get_children()) >= 4:
                        break
                tv = trees[0]
                children = set(tv.get_children())
                for lname in ('L_ON', 'L_OFF', 'L_FROZEN', 'L_EMPTY'):
                    self.assertIn(lname, children)
                self.assertEqual(tv.item('L_ON', 'values')[0], '✓')
                self.assertEqual(tv.item('L_OFF', 'values')[0], '○')
                self.assertEqual(tv.item('L_FROZEN', 'values')[0], '❄')
            finally:
                try:
                    win.destroy()
                except Exception:
                    pass
                app.destroy()


if __name__ == '__main__':
    unittest.main()
