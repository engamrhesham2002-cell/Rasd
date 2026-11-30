# Rasd - اختبارات نظام الطباعة السريعة (print_engine + quick_print)
import os
import sys
import tempfile
import unittest
from pathlib import Path
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _testhome import HOME as TEST_HOME  # noqa: E402

import print_engine as pe  # noqa: E402
import i18n  # noqa: E402


class QuickPrintEngineTests(unittest.TestCase):
    def test_printable_extensions_and_kinds(self):
        self.assertEqual(pe.printable_kind('plan.pdf'), 'PDF')
        self.assertEqual(pe.printable_kind('boq.xlsx'), 'Excel')
        self.assertEqual(pe.printable_kind('boq.xls'), 'Excel')
        self.assertEqual(pe.printable_kind('boq.xlsb'), 'Excel')
        self.assertEqual(pe.printable_kind('data.csv'), 'Excel')
        self.assertEqual(pe.printable_kind('spec.docx'), 'Word')
        self.assertEqual(pe.printable_kind('spec.doc'), 'Word')
        self.assertEqual(pe.printable_kind('letter.rtf'), 'Word')
        self.assertEqual(pe.printable_kind('deck.pptx'), 'PowerPoint')
        self.assertEqual(pe.printable_kind('photo.png'), 'الصور')
        self.assertEqual(pe.printable_kind('photo.jpg'), 'الصور')
        self.assertEqual(pe.printable_kind('scan.tiff'), 'الصور')
        self.assertEqual(pe.printable_kind('notes.txt'), 'نصوص')
        self.assertEqual(pe.printable_kind('readme.md'), 'نصوص')
        self.assertIsNone(pe.printable_kind('drawing.dwg'))
        self.assertIsNone(pe.printable_kind('archive.zip'))
        self.assertFalse(pe.is_printable_ext('setup.exe'))
        self.assertTrue(pe.is_printable_ext('REPORT.PDF'))

    def test_margins_subset_reverse_and_nup(self):
        self.assertIsNone(pe.resolve_margins('default'))
        normal = pe.resolve_margins('normal')
        self.assertEqual(normal['top'], 0.75)
        self.assertEqual(normal['left'], 0.7)
        custom = pe.resolve_margins('custom', {'top': '٠.٥', 'bottom': '1,25', 'left': '99', 'right': '-1'})
        self.assertEqual(custom['top'], 0.5)
        self.assertEqual(custom['bottom'], 1.25)
        self.assertEqual(custom['left'], 4.0)
        self.assertEqual(custom['right'], 0.0)

        self.assertEqual(pe.select_page_indices(6, '', 'odd', False), [1, 3, 5])
        self.assertEqual(pe.select_page_indices(6, '', 'even', True), [6, 4, 2])
        self.assertEqual(pe.select_page_indices(6, '2-5', 'odd', False), [3, 5])

        imgs = [Image.new('RGB', (300, 400), (i * 40, 100, 150)) for i in range(5)]
        nup2 = pe.compose_nup_pages(imgs, pages_per_sheet=2)
        nup4 = pe.compose_nup_pages(imgs, pages_per_sheet=4)
        self.assertEqual(len(nup2), 3)
        self.assertEqual(len(nup4), 2)
        self.assertGreater(nup2[0].width, nup2[0].height)

    def test_text_file_inspect_preview_and_print(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            txt_path = tmp_dir / 'note.txt'
            txt_path.write_text('ملاحظات الموقع\nالبند الأول: فحص الشبكة\nLine 3', encoding='utf-8')
            info = pe.inspect_file(txt_path)
            self.assertEqual(info['kind'], 'نصوص')
            self.assertEqual(info['page_count'], 1)
            paper, note, pages = pe.render_preview_page_ex(txt_path, margins='narrow', center_h=True, center_v=False)
            self.assertEqual(pages, 1)
            self.assertGreater(paper.height, 100)
            if os.name == 'nt' and 'Microsoft Print to PDF' in pe.list_printers()[0]:
                out_pdf = tmp_dir / 'txt_out.pdf'
                ok = pe.print_file(txt_path, {
                    'printer': 'Microsoft Print to PDF',
                    'margins': 'narrow',
                    'collated': False,
                    'copies': 2,
                    'output_path': str(out_pdf),
                })
                self.assertTrue(ok)
                self.assertTrue(out_pdf.is_file() and out_pdf.stat().st_size > 500)

    def test_parse_page_range_valid_and_arabic(self):
        self.assertIsNone(pe.parse_page_range(''))
        self.assertIsNone(pe.parse_page_range('الكل'))
        self.assertIsNone(pe.parse_page_range('all'))
        self.assertEqual(pe.parse_page_range('1-3, 5, 2'), [1, 2, 3, 5])
        self.assertEqual(pe.parse_page_range('١-٣، ٥'), [1, 2, 3, 5])
        self.assertEqual(pe.parse_page_range('2-10', total_pages=4), [2, 3, 4])

    def test_parse_page_range_rejects_invalid(self):
        for bad in ('0', '5-2', 'abc', '1-2-3'):
            with self.assertRaises(ValueError):
                pe.parse_page_range(bad)
        with self.assertRaises(ValueError):
            pe.parse_page_range('7', total_pages=5)

    def test_inspect_and_preview_image_and_csv(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            img_path = tmp_dir / 'site.png'
            Image.new('RGB', (640, 480), (40, 160, 90)).save(img_path)
            self.assertTrue(pe.is_printable_file(img_path))
            self.assertFalse(pe.is_printable_file(tmp_dir))

            info = pe.inspect_file(img_path)
            self.assertEqual(info['kind'], 'الصور')
            self.assertEqual((info['width'], info['height']), (640, 480))
            self.assertEqual(info['page_count'], 1)

            paper_land, _ = pe.render_preview_page(img_path, orientation='landscape', color_mode='grayscale')
            paper_port, _ = pe.render_preview_page(img_path, orientation='portrait', color_mode='color')
            self.assertGreater(paper_land.width, paper_land.height)
            self.assertGreater(paper_port.height, paper_port.width)

            csv_path = tmp_dir / 'boq.csv'
            csv_path.write_text('البند,الكمية,السعر\nخرسانة مسلحة,120,4500\nحديد تسليح,15,38000\n', encoding='utf-8-sig')
            csv_info = pe.inspect_file(csv_path)
            self.assertEqual(csv_info['kind'], 'Excel')
            self.assertEqual(csv_info['sheets'], ['boq'])
            csv_paper, csv_note = pe.render_preview_page(csv_path, sheet_name='boq')
            self.assertGreater(csv_paper.width, 100)
            self.assertIn('boq', csv_note)

    def test_inspect_and_preview_xlsx(self):
        import openpyxl
        with tempfile.TemporaryDirectory() as tmp:
            xlsx_path = Path(tmp) / 'schedule.xlsx'
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = 'الكميات'
            ws.append(['Item', 'Qty', 'Unit'])
            ws.append(['Pipe DN150', 250, 'm'])
            wb.create_sheet('ملخص')
            wb.save(xlsx_path)

            info = pe.inspect_file(xlsx_path)
            self.assertEqual(info['kind'], 'Excel')
            self.assertEqual(info['sheets'], ['الكميات', 'ملخص'])
            paper, note = pe.render_preview_page(xlsx_path, sheet_name='الكميات')
            self.assertGreater(paper.height, 100)
            self.assertIn('الكميات', note)

    def test_gdi_print_image_to_pdf_file(self):
        if os.name != 'nt':
            self.skipTest('Windows only')
        printers, _default = pe.list_printers()
        if 'Microsoft Print to PDF' not in printers:
            self.skipTest('Microsoft Print to PDF not available')
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            img_path = tmp_dir / 'drawing.png'
            Image.new('RGB', (500, 350), (30, 90, 200)).save(img_path)
            out_pdf = tmp_dir / 'result.pdf'
            ok = pe.print_file(img_path, {
                'printer': 'Microsoft Print to PDF',
                'copies': 1,
                'orientation': 'auto',
                'paper_size': 'A4',
                'color_mode': 'color',
                'fit_mode': 'fit',
                'output_path': str(out_pdf),
            })
            self.assertTrue(ok)
            self.assertTrue(out_pdf.is_file())
            self.assertGreater(out_pdf.stat().st_size, 500)

    def test_inspect_preview_and_print_pdf_and_docx(self):
        try:
            import fitz
            from docx import Document
        except ImportError:
            self.skipTest('fitz/python-docx not installed in this interpreter')
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            pdf_path = tmp_dir / 'sheet.pdf'
            doc = fitz.open()
            for idx in range(3):
                page = doc.new_page(width=595, height=842)
                page.insert_text((72, 100), f'Rasd Print Page {idx + 1}')
            doc.save(str(pdf_path))
            doc.close()

            info = pe.inspect_file(pdf_path)
            self.assertEqual(info['kind'], 'PDF')
            self.assertEqual(info['page_count'], 3)
            paper, note = pe.render_preview_page(pdf_path, page_index=1)
            self.assertGreater(paper.height, 100)
            self.assertIn('2', note)

            if os.name == 'nt' and 'Microsoft Print to PDF' in pe.list_printers()[0]:
                out_pdf = tmp_dir / 'printed_pdf.pdf'
                ok = pe.print_file(pdf_path, {
                    'printer': 'Microsoft Print to PDF',
                    'page_range': '1, 3',
                    'copies': 1,
                    'output_path': str(out_pdf),
                })
                self.assertTrue(ok)
                self.assertTrue(out_pdf.is_file() and out_pdf.stat().st_size > 500)

            docx_path = tmp_dir / 'memo.docx'
            wdoc = Document()
            wdoc.add_paragraph('مذكرة فنية للمشروع')
            wdoc.save(str(docx_path))
            d_paper, d_note = pe.render_preview_page(docx_path)
            self.assertGreater(d_paper.height, 100)
            self.assertTrue(bool(d_note))

    def test_quick_print_translations(self):
        prev = i18n.get_language()
        try:
            i18n.set_language('en')
            self.assertEqual(i18n.tr('🖨 طباعة سريعة'), '🖨 Quick Print')
            self.assertEqual(i18n.tr('🖨 طباعة الآن'), '🖨 Print Now')
            self.assertEqual(i18n.tr('الطابعة:'), 'Printer:')
            self.assertEqual(i18n.tr('أبيض وأسود'), 'Black & White')
            self.assertEqual(i18n.tr('الطباعة على الوجهين:'), 'Two-sided (Duplex):')
            self.assertEqual(i18n.tr('وجه واحد فقط'), 'One-sided (Simplex)')
            self.assertEqual(i18n.tr('وش وضهر (قلب طويل)'), 'Two-sided (Long edge)')
            self.assertEqual(i18n.tr('إعدادات Excel الأصلية'), 'Original Excel layout')
        finally:
            i18n.set_language(prev)

    def test_duplex_gdi_print_and_odd_copy_padding(self):
        if os.name != 'nt':
            self.skipTest('Windows only')
        printers, _default = pe.list_printers()
        if 'Microsoft Print to PDF' not in printers:
            self.skipTest('Microsoft Print to PDF not available')
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            img_path = tmp_dir / 'duplex_page.png'
            Image.new('RGB', (400, 600), (15, 80, 140)).save(img_path)
            out_pdf = tmp_dir / 'duplex_out.pdf'
            ok = pe.print_file(img_path, {
                'printer': 'Microsoft Print to PDF',
                'copies': 2,
                'duplex': 'long_edge',
                'orientation': 'portrait',
                'output_path': str(out_pdf),
            })
            self.assertTrue(ok)
            self.assertTrue(out_pdf.is_file() and out_pdf.stat().st_size > 500)
            try:
                import fitz
                doc = fitz.open(str(out_pdf))
                try:
                    # 1 صفحة × نسختين وش وضهر -> صفحة1 + صفحة فاصلة فارغة + صفحة1 = 3 صفحات
                    self.assertEqual(len(doc), 3)
                finally:
                    doc.close()
            except ImportError:
                pass

    def test_ssl_cert_error_detection_and_schannel_fallback(self):
        import ssl
        import urllib.error
        from unittest import mock
        import update_utils

        ssl_err = ssl.SSLCertVerificationError(1, '[SSL: CERTIFICATE_VERIFY_FAILED] unable to get local issuer certificate')
        url_err = urllib.error.URLError(ssl_err)
        self.assertTrue(update_utils.is_ssl_cert_error(ssl_err))
        self.assertTrue(update_utils.is_ssl_cert_error(url_err))
        self.assertFalse(update_utils.is_ssl_cert_error(ValueError('other error')))
        ctx = update_utils.build_ssl_context()
        self.assertIsNotNone(ctx)

        def fake_schannel(url, dest, headers=None, timeout=60):
            Path(dest).write_bytes(b'{"tag_name":"v0.45.6"}')

        with mock.patch('urllib.request.urlopen', side_effect=url_err), \
             mock.patch.object(update_utils, '_win_schannel_download', side_effect=fake_schannel) as patched:
            data = update_utils.https_get_bytes('https://api.github.com/repos/engamrhesham2002-cell/Rasd/releases/latest')
            self.assertIn(b'v0.45.6', data)
            self.assertEqual(patched.call_count, 1)


if __name__ == '__main__':
    unittest.main()
