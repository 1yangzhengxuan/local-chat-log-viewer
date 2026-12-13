import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import exporter as ex


class EmojiExportTests(unittest.TestCase):
    def test_extract_md5(self):
        body = '<msg><emoji md5="BF5A19B51281E22C4799E23AA9798578" type="2"/></msg>'
        self.assertEqual(ex._emoji_md5(body), "bf5a19b51281e22c4799e23aa9798578")

    def test_emoji_mark(self):
        body = '<msg><emoji md5="bf5a19b51281e22c4799e23aa9798578" type="2"/></msg>'
        self.assertEqual(ex._emoji_mark(body), "[表情|bf5a19b51281e22c4799e23aa9798578]")

    def test_fmt_content_keeps_md5(self):
        body = '<msg><emoji md5="bf5a19b51281e22c4799e23aa9798578" type="2"/></msg>'
        out = ex.fmt_content({"type": "动画表情", "content": body}, "")
        self.assertEqual(out, "[表情|bf5a19b51281e22c4799e23aa9798578]")

    def test_fallback_without_md5(self):
        self.assertEqual(ex.fmt_content({"type": "动画表情", "content": "<msg/>"}, ""),
                         "[动画表情]")


if __name__ == "__main__":
    unittest.main()
