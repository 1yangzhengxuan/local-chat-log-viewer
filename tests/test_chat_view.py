import os
import sys
import tkinter as tk
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import theme  # noqa: F401  必须先导入，确保 DPI 感知已设置
from chat_view import ChatView


class ChatViewMeasureTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.view = ChatView(self.root)
        self.root.update_idletasks()

    def tearDown(self):
        try:
            self.view._pool.shutdown(wait=False)
        except Exception:
            pass
        try:
            self.view.scroller.cancel()
        except Exception:
            pass
        self.root.destroy()

    def test_text_measure_matches_canvas_render(self):
        text = "是明星还是咱学校的啊"
        measured = self.view._tw(text, self.view.f_body)
        item = self.view.canvas.create_text(
            0, 0, text=text, font=self.view.f_body, anchor="nw")
        bbox = self.view.canvas.bbox(item)
        self.assertIsNotNone(bbox)
        self.assertLessEqual(abs((bbox[2] - bbox[0]) - measured), 4)

    def test_wrap_keeps_lines_within_width(self):
        text = "这是一条比较长的消息，用来验证气泡宽度和自动换行是否一致，避免文字压到头像上"
        width = 220
        lines = self.view._wrap(text, width, self.view.f_body)
        self.assertGreater(len(lines), 1)
        for line in lines:
            self.assertLessEqual(self.view._tw(line, self.view.f_body), width + 4)

    def test_segments_fallback_without_sprite(self):
        import emoji_sprite
        if not emoji_sprite.has("微笑"):
            segs = self.view._segments("你好[微笑]呀")
            self.assertIn(("text", "[微笑]"), segs)

    @unittest.skipUnless(__import__("emoji_sprite").has("微笑"), "无贴图时表情降级为文字")
    def test_segments_split_emoji_codes(self):
        segs = self.view._segments("你好[微笑]呀[不存在的表情]")
        self.assertEqual(segs[0], ("text", "你好"))
        self.assertEqual(segs[1], ("emoji", "微笑"))
        self.assertEqual(segs[-1], ("text", "[不存在的表情]"))

    @unittest.skipUnless(__import__("emoji_sprite").has("微笑"), "无贴图时表情降级为文字")
    def test_wrap_rich_counts_emoji_width(self):
        lines = self.view._wrap_rich("你好[微笑][旺柴]结束", 80, self.view.f_body, 24)
        joined = [item for line in lines for item in line]
        self.assertIn(("emoji", "微笑"), joined)
        for line in lines:
            self.assertLessEqual(self.view._seg_width(line, self.view.f_body, 24), 84)

    def test_multi_mode_toggle_selection(self):
        self.view.set_items([
            ("", "", "甲", "第一条", False, "", False, "normal", "", ""),
            ("", "", "乙", "第二条", False, "", False, "normal", "", ""),
        ], animate=False)
        self.view.enter_multi_mode(0)
        self.assertTrue(self.view.multi_mode)
        self.assertEqual(self.view.selected, {0})
        self.view.toggle_index(1)
        self.assertEqual(self.view.selected, {0, 1})
        self.view.toggle_index(1)
        self.assertEqual(self.view.selected, {0})
        self.view.exit_multi_mode()
        self.assertFalse(self.view.multi_mode)
        self.assertEqual(self.view.selected, set())


if __name__ == "__main__":
    unittest.main()
