import os
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import config
import data_core
import exporter


class BuildRowsThreadSafetyTests(unittest.TestCase):
    """_build_rows 在后台线程运行，不得访问任何 Tk 控件。"""

    def test_build_rows_no_tk_access(self):
        import dashboard_gui as dg
        with open(dg.__file__, encoding="utf-8") as f:
            src = f.read()
        start = src.index("    def _build_rows(")
        end = src.index("    # ================= 防撤回", start)
        body = src[start:end]
        for token in ("self.seg", "self.chat", "self.status", "self.btn_",
                      "self.viewer_", "self.progress", "self.slist", "self.multi_"):
            self.assertNotIn(token, body, "_build_rows 不应访问 Tk 控件: " + token)

    def test_build_rows_default_mode_no_tk(self):
        from unittest.mock import patch as _patch
        import dashboard_gui as dg
        with _patch("dashboard_gui.threading.Thread"):
            app = dg.App()
        try:
            app.withdraw()
            app.update_idletasks()
            rows, sub, empty = app._build_rows([], {})
            self.assertEqual(rows, [])
            self.assertIn("0 条", sub)
        finally:
            app.destroy()


class ContentSignatureTests(unittest.TestCase):
    def test_detects_content_edit(self):
        a = {"local_id": 1, "create_time": 100, "sender_username": "x",
             "type": "", "content": "原文"}
        b = dict(a, content="改后")
        self.assertNotEqual(exporter.content_signature([a]),
                            exporter.content_signature([b]))

    def test_stable_for_same_input(self):
        a = {"local_id": 1, "create_time": 100, "sender_username": "x",
             "type": "", "content": "原文"}
        self.assertEqual(exporter.content_signature([a]),
                         exporter.content_signature([dict(a)]))

    def test_detects_sender_change(self):
        a = {"local_id": 1, "create_time": 100, "sender_username": "x",
             "type": "", "content": "hi"}
        b = dict(a, sender_username="y")
        self.assertNotEqual(exporter.content_signature([a]),
                            exporter.content_signature([b]))


class MediaSignatureTests(unittest.TestCase):
    def test_recursive_media_change_invalidates(self):
        with tempfile.TemporaryDirectory() as td:
            md = os.path.join(td, "聊天记录")
            sub = os.path.join(md, "_媒体文件", "图片")
            os.makedirs(sub)
            p = os.path.join(sub, "a.jpg")
            with open(p, "wb") as f:
                f.write(b"a")
            old = config.EXPORT_ROOT
            config.EXPORT_ROOT = md
            data_core.EXPORT_ROOT = md
            try:
                s1 = data_core._data_signature()
                with open(p, "wb") as f:
                    f.write(b"bbbbbb")
                s2 = data_core._data_signature()
                self.assertNotEqual(s1, s2)
            finally:
                config.EXPORT_ROOT = old
                data_core.EXPORT_ROOT = old


class SenderNameTests(unittest.TestCase):
    def test_unmapped_returns_id(self):
        self.assertEqual(data_core.sender_name("wxid_abc"), "wxid_abc")

    def test_empty_returns_empty(self):
        self.assertEqual(data_core.sender_name(""), "")

    def test_local_index_hit(self):
        old = dict(data_core._chat_name_index)
        data_core._chat_name_index["wxid_x"] = "小明"
        try:
            self.assertEqual(data_core.sender_name("wxid_x"), "小明")
        finally:
            data_core._chat_name_index.clear()
            data_core._chat_name_index.update(old)


if __name__ == "__main__":
    unittest.main()
