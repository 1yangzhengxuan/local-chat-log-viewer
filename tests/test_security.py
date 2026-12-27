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
