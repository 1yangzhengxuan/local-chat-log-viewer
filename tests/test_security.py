import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import config
import plain_export
from wechatauto import _keycache


class KeyCacheTests(unittest.TestCase):
    def test_encrypted_not_plaintext(self):
        keys = {r"Msg\a.db": bytes.fromhex("ab" * 32)}
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "keys.json")
            _keycache.save_keys(p, keys)
            with open(p, "rb") as f:
                raw = f.read()
            self.assertNotIn(b"abab", raw)
            self.assertEqual(_keycache.load_keys(p), keys)


class MediaPathTests(unittest.TestCase):
    def test_traversal_blocked(self):
        import data_core
        self.assertEqual(data_core.media_path("../../etc/passwd"), "")
        self.assertEqual(data_core.media_path("..\\..\\windows\\win.ini"), "")

    def test_normal_path_ok(self):
        import data_core
        p = data_core.media_path("_媒体文件/图片/sample.jpg")
        self.assertTrue(p.endswith(os.path.join("_媒体文件", "图片", "sample.jpg")))


class PlainWindowTests(unittest.TestCase):
    def test_no_key_injection_or_sleep(self):
        with open(plain_export.__file__, encoding="utf-8") as f:
            src = f.read()
        self.assertNotIn("keybd_event", src)
        self.assertNotIn("time.sleep", src)
        self.assertNotIn("GetForegroundWindow", src)
        self.assertIn("def open_plain_window", src)

    def test_open_messages_without_parent(self):
        import tempfile
        import config
        old_root, old_export = plain_export.ROOT, config.EXPORT_ROOT
        with tempfile.TemporaryDirectory() as td:
            plain_export.ROOT = td
            config.EXPORT_ROOT = td
            try:
                os.makedirs(os.path.join(td, "甲"), exist_ok=True)
                with open(os.path.join(td, "甲", "聊天记录.txt"),
                          "w", encoding="utf-8-sig") as f:
                    f.write("`[2026-12-06 20:01:00]` **乙**：你好\n")
                from row_model import MessageRow
                row = MessageRow(ts="2026-12-06 20:01:00", sender="乙", text="你好")
                path, line, located = plain_export.open_messages("甲", None, [row])
                self.assertEqual(line, 1)
                self.assertFalse(located)
                self.assertTrue(os.path.isfile(path))
            finally:
                plain_export.ROOT, config.EXPORT_ROOT = old_root, old_export

    def test_locate_failure_returns_zero(self):
        from row_model import MessageRow
        row = MessageRow(ts="2099-01-01 00:00:00", sender="不存在", text="无此消息")
        self.assertEqual(plain_export.locate_message_line(["任意一行"], row), 0)


class LoggingSmokeTests(unittest.TestCase):
    def test_all_modules_import_app_log(self):
        import aa, animations, chat_view, dashboard_gui, data_core, exporter, theme
        for m in (aa, animations, chat_view, dashboard_gui, data_core, exporter, theme):
            self.assertTrue(hasattr(m, "app_log"), m.__name__)

    def test_no_double_percent_placeholder(self):
        import glob
        # 拼接出检查目标，避免测试文件自身包含该字面量导致误报
        bad = "%" + "%s"
        for p in glob.glob(os.path.join(ROOT, "*.py")):
            with open(p, encoding="utf-8") as f:
                self.assertNotIn(bad, f.read(), p)

    def test_except_branch_does_not_raise(self):
        import data_core
        self.assertFalse(data_core.session_recalls("不存在的文件.md")["ok"])


class HardcodeTests(unittest.TestCase):
    def test_no_hardcoded_wxid(self):
        import re
        p = os.path.join(ROOT, "data_core.py")
        with open(p, encoding="utf-8") as f:
            src = f.read()
        self.assertIsNone(re.search(r"['\"]wxid_[0-9a-z]{8,}['\"]", src))


class ThreadSafetyTests(unittest.TestCase):
    def test_ui_dispatch_method_exists(self):
        from unittest.mock import patch
        import dashboard_gui as dg
        with patch("dashboard_gui.threading.Thread"):
            app = dg.App()
        try:
            self.assertTrue(hasattr(app, "_ui"))
            self.assertTrue(hasattr(app, "_drain_ui"))
        finally:
            app.destroy()


if __name__ == "__main__":
    unittest.main()
