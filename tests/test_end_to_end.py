import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import data_core
import emoji_sprite
import plain_export
from row_model import MessageRow

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "sample_chat.md")


class ParseSessionTests(unittest.TestCase):
    def setUp(self):
        with open(FIXTURE, encoding="utf-8") as f:
            self.rows = data_core.parse_session(f.read())

    def test_message_count(self):
        self.assertEqual(len(self.rows), 6)

    def test_no_header_dirty_rows(self):
        for ts, snd, body, media in self.rows:
            self.assertTrue(ts, "存在无时间戳的脏行: %r" % (body,))
            self.assertFalse(body.startswith("# "))
            self.assertFalse(body.startswith("- "))
            self.assertNotEqual(body.strip(), "---")

    def test_quote_preserved(self):
        body = self.rows[2][2]
        self.assertIn("〔引用|张三|你家住哪儿〕", body)
        self.assertIn("住学校附近", body)

    def test_emoji_and_media(self):
        self.assertEqual(self.rows[3][2], "[微笑]")
        self.assertEqual(self.rows[4][2], "[图片]")
        self.assertTrue(self.rows[4][3].endswith("sample.jpg"))

    def test_system_message(self):
        self.assertEqual(self.rows[5][1], "系统消息")


class EmojiFallbackTests(unittest.TestCase):
    def test_has_false_without_sprite(self):
        old = emoji_sprite.SPRITE
        emoji_sprite.SPRITE = os.path.join(ROOT, "assets", "__nonexistent__.png")
        emoji_sprite._sprite = None
        try:
            self.assertFalse(emoji_sprite.has("微笑"))
            self.assertIsNone(emoji_sprite.image("微笑", 24))
        finally:
            emoji_sprite.SPRITE = old
            emoji_sprite._sprite = None

    def test_segments_and_image_with_sprite(self):
        import tempfile
        from PIL import Image
        old = emoji_sprite.SPRITE
        emoji_sprite._sprite = None
        emoji_sprite._cache.clear()
        with tempfile.TemporaryDirectory() as td:
            sprite = os.path.join(td, "sprite.png")
            Image.new("RGBA", (emoji_sprite.CELL, emoji_sprite.CELL * 148),
                      (0, 0, 0, 0)).save(sprite)
            emoji_sprite.SPRITE = sprite
            try:
                self.assertTrue(emoji_sprite.has("微笑"))
                im = emoji_sprite.image("微笑", 24)
                self.assertIsNotNone(im)
                self.assertEqual(im.size, (24, 24))
                import chat_view
                root = chat_view.tk.Tk()
                root.withdraw()
                try:
                    view = chat_view.ChatView(root)
                    segs = view._segments("你好[微笑]呀")
                    self.assertIn(("emoji", "微笑"), segs)
                    view.destroy()
                finally:
                    root.destroy()
            finally:
                emoji_sprite.SPRITE = old
                emoji_sprite._sprite = None
                emoji_sprite._cache.clear()


class MessageRowTests(unittest.TestCase):
    def test_namedtuple_fields(self):
        r = MessageRow(show_day="2026-12-06", show_time="20:00", sender="张三",
                       text="你好", mine=False, media="", is_recall=False,
                       kind="normal", qwho="", qorig="", ts="2026-12-06 20:00:00")
        self.assertEqual(r.show_day, "2026-12-06")
        self.assertEqual(r.ts, "2026-12-06 20:00:00")
        self.assertEqual(r.kind, "normal")
        self.assertEqual(len(r), 11)

    def test_field_names_match_build_rows(self):
        import inspect
        import dashboard_gui
        src = inspect.getsource(dashboard_gui.App._build_rows)
        self.assertIn("MessageRow(", src)
        self.assertIn("show_day=", src)
        self.assertIn("qorig=", src)


class SafeNameUniqueTests(unittest.TestCase):
    def test_distinct_files_produce_distinct_dirs(self):
        import tempfile
        old = plain_export.ROOT
        with tempfile.TemporaryDirectory() as td:
            plain_export.ROOT = td
            try:
                d1 = plain_export.session_dir("同名", "a.md")
                d2 = plain_export.session_dir("同名", "b.md")
                self.assertNotEqual(d1, d2)
            finally:
                plain_export.ROOT = old


if __name__ == "__main__":
    unittest.main()
