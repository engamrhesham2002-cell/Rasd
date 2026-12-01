# Rasd - اختبارات أيقونة التراي ومشغل الفيديو ومتصفح الملفات المضغوطة
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _testhome import HOME as TEST_HOME  # noqa: E402

import archive_browser as ab  # noqa: E402
import tray_icon as ti  # noqa: E402
import video_player as vp  # noqa: E402


class VideoArchiveTrayTests(unittest.TestCase):
    def test_tray_icon_resolves_app_logo(self):
        ico = ti.resolve_app_icon_path()
        self.assertIsNotNone(ico)
        self.assertTrue(Path(ico).is_file())
        self.assertEqual(Path(ico).name.lower(), 'rasd_logo.ico')

    def test_video_extensions_and_time_format(self):
        for ext in ('.mp4', '.mkv', '.avi', '.mov', '.webm', '.wmv'):
            self.assertTrue(vp.is_video_file(f'clip{ext}'))
        self.assertFalse(vp.is_video_file('drawing.dwg'))
        self.assertEqual(vp._fmt_ms(0), '00:00')
        self.assertEqual(vp._fmt_ms(65000), '01:05')
        self.assertEqual(vp._fmt_ms(3661000), '1:01:01')

    def test_zip_archive_list_and_extract(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            zp = td / 'package.zip'
            with zipfile.ZipFile(zp, 'w') as zf:
                zf.writestr('docs/readme.txt', 'hello rasd')
                zf.writestr('drawings/plan.dxf', '0\nEOF\n')

            entries = ab.list_archive_entries(zp)
            names = {e.inner_path: e.is_dir for e in entries}
            self.assertTrue(names.get('docs'))
            self.assertFalse(names.get('docs/readme.txt'))
            self.assertFalse(names.get('drawings/plan.dxf'))

            out_dir = td / 'out_one'
            extracted = ab.extract_archive_entry(zp, 'docs/readme.txt', out_dir)
            self.assertTrue(extracted.is_file())
            self.assertEqual(extracted.read_text(encoding='utf-8'), 'hello rasd')

            out_all = td / 'out_all'
            ab.extract_all_archive(zp, out_all)
            self.assertTrue((out_all / 'drawings' / 'plan.dxf').is_file())

    def test_tar_gz_archive_list_and_extract(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            src = td / 'sample.txt'
            src.write_text('tar content', encoding='utf-8')
            tp = td / 'bundle.tgz'
            with tarfile.open(tp, 'w:gz') as tf:
                tf.add(src, arcname='sub/sample.txt')

            entries = ab.list_archive_entries(tp)
            self.assertTrue(any(e.inner_path == 'sub/sample.txt' and not e.is_dir for e in entries))
            extracted = ab.extract_archive_entry(tp, 'sub/sample.txt', td / 'out_tar')
            self.assertEqual(extracted.read_text(encoding='utf-8'), 'tar content')


if __name__ == '__main__':
    unittest.main()
