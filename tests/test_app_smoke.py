import os
import sys
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import dashboard_gui as dg  # noqa: E402


class AppSmokeTests(unittest.TestCase):
    def setUp(self):
        with patch("dashboard_gui.threading.Thread"):
            self.app = dg.App()
        self.app.withdraw()
        self.app.update_idletasks()

    def tearDown(self):
        try:
            self.app.chat._pool.shutdown(wait=False)
        except Exception:
            pass
        try:
            self.app.chat.scroller.cancel()
        except Exception:
            pass
        self.app.destroy()

    def test_context_menu_has_only_two_items(self):
        labels = [
            self.app.chat_menu.entrycget(i, "label")
            for i in range(self.app.chat_menu.index("end") + 1)
        ]
        self.assertEqual(labels, ["多选", "打开此条消息所在明文位置"])

    def test_multi_bar_follows_mode(self):
        self.app.chat.set_items([
            ("", "", "甲", "第一条", False, "", False, "normal", "", ""),
            ("", "", "乙", "第二条", False, "", False, "normal", "", ""),
        ], animate=False)
        self.app._context_index = 0
        self.app._enter_multi_mode()
        self.app.update_idletasks()
        self.assertTrue(self.app.multi_bar.place_info())
        self.assertEqual(self.app.multi_count.cget("text"), "已选 1 条")

        self.app.chat.toggle_index(1)
        self.app.update_idletasks()
        self.assertEqual(self.app.multi_count.cget("text"), "已选 2 条")

        self.app.chat.exit_multi_mode()
        self.app.update_idletasks()
        self.assertFalse(self.app.multi_bar.place_info())


if __name__ == "__main__":
    unittest.main()
