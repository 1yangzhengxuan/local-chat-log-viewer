import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import config
import plain_export as pe


class PlainExportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_root = pe.ROOT
        self.old_export = config.EXPORT_ROOT
        pe.ROOT = os.path.join(self.tmp.name, "明文聊天记录")
        config.EXPORT_ROOT = self.tmp.name
        os.makedirs(pe.ROOT, exist_ok=True)

    def tearDown(self):
        pe.ROOT = self.old_root
        config.EXPORT_ROOT = self.old_export
        self.tmp.cleanup()

    def test_ensure_session_writes_txt(self):
        md = os.path.join(self.tmp.name, "甲.md")
        with open(md, "w", encoding="utf-8") as f:
            f.write("# 甲\n\n- 账号/ID：`wxid_a`\n\n---\n\n"
                    "`[2026-12-06 20:00:00]` **乙**：你好\n")
        folder = pe.ensure_session("甲", "甲.md")
        txt = os.path.join(folder, "聊天记录.txt")
        self.assertTrue(os.path.isfile(txt))
        with open(txt, encoding="utf-8-sig") as f:
            content = f.read()
        self.assertIn("**乙**：你好", content)

    def test_locate_message_line(self):
        lines = ["`[2026-12-06 20:00:00]` **乙**：你好",
                 "`[2026-12-06 20:01:00]` **甲**：在吗"]
        item = ("", "20:01", "甲", "在吗", False, "", False,
                "normal", "", "", "2026-12-06 20:01:00")
        self.assertEqual(pe.locate_message_line(lines, item), 2)

    def test_safe_name(self):
        self.assertEqual(pe.safe_name('a/b\\c:d'), 'a_b_c_d')

    def test_ensure_all(self):
        for name in ("甲.md", "乙.md", "_总报告.md"):
            with open(os.path.join(self.tmp.name, name), "w", encoding="utf-8") as f:
                f.write("# 测试\n\n---\n\n`[2026-12-06 20:00:00]` **乙**：你好\n")
        pe.ensure_all()
        self.assertTrue(os.path.isdir(os.path.join(pe.ROOT, "甲")))
        self.assertTrue(os.path.isdir(os.path.join(pe.ROOT, "乙")))
        self.assertFalse(os.path.exists(os.path.join(pe.ROOT, "_总报告")))


if __name__ == "__main__":
    unittest.main()
