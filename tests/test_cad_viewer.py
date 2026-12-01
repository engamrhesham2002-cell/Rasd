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

            # تصدير PDF صالح
            out_pdf = Path(td) / 'cad_out.pdf'
            ce.export_cad_to_pdf(img_dark, out_pdf)
            self.assertTrue(out_pdf.is_file())
            self.assertTrue(out_pdf.read_bytes().startswith(b'%PDF'))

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


if __name__ == '__main__':
    unittest.main()
