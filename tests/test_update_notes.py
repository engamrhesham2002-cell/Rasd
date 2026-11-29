# Rasd - اختبارات تنسيق ملاحظات التحديث (Markdown -> نص منسّق).
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _testhome import HOME as TEST_HOME  # noqa: E402,F401  (يضبط LOCALAPPDATA قبل storage)

from updates import UpdatesMixin  # noqa: E402
import i18n_data  # noqa: E402


def formatter():
    return object.__new__(UpdatesMixin)


class UpdateNotesTests(unittest.TestCase):
    def test_inline_markdown_is_cleaned(self):
        value = formatter()._release_inline_text(
            '**مهم** و`كود` و[رابط](https://example.com) و~~قديم~~ <b>وسم</b>')
        self.assertEqual(value, 'مهم وكود ورابط وقديم وسم')

    def test_headings_and_bullets_are_preserved(self):
        lines = formatter()._release_note_lines(
            '# عنوان الإصدار\n\n## إصلاحات هذه النسخة\n\n- البند الأول\n- البند الثاني\n')
        kinds = [kind for kind, _text in lines]
        self.assertNotIn('title', kinds)
        self.assertIn(('head', 'إصلاحات هذه النسخة'), lines)
        self.assertIn(('bullet', 'البند الأول'), lines)
        self.assertIn(('bullet', 'البند الثاني'), lines)

    def test_long_notes_are_not_truncated(self):
        tail = 'الملاحظة الأخيرة التي يجب أن تظهر كاملة'
        body = '## قائمة\n\n' + ('- ' + ('نص طويل ' * 60) + 'نهاية البند\n') * 8 + '- ' + tail + '\n'
        lines = formatter()._release_note_lines(body)
        flat = '\n'.join(text for _kind, text in lines)
        self.assertIn(tail, flat)
        self.assertGreater(len(flat), 580)

    def test_empty_body_has_fallback(self):
        lines = formatter()._release_note_lines('')
        self.assertEqual(lines, [('body', 'يتضمن هذا الإصدار تحسينات وإصلاحات جديدة.')])

    def test_numbered_and_rule_lines(self):
        lines = formatter()._release_note_lines('1. أولًا\n2) ثانيًا\n\n---\n')
        self.assertIn(('bullet', '1. أولًا'), lines)
        self.assertIn(('bullet', '2. ثانيًا'), lines)
        self.assertTrue(any(kind == 'meta' for kind, _text in lines))

    def test_new_calendar_strings_are_translated(self):
        self.assertEqual(i18n_data.EN.get('☑ ＋ مهمة'), '☑ ＋ Task')
        self.assertEqual(i18n_data.EN.get('ما الجديد في هذا الإصدار:'),
                         "What's new in this release:")
        self.assertEqual(i18n_data.EN.get('إضافة مهمة'), 'Add task')


if __name__ == '__main__':
    unittest.main()
