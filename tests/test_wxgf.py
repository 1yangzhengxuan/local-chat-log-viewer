import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import wxgf


class WxgfTests(unittest.TestCase):
    def test_hevc_offset_prefers_vps(self):
        data = b"wxgf" + b"\x00" * 8 + b"\x00\x00\x00\x01\x16\xcc" \
               + b"\x00" * 12 + b"\x00\x00\x00\x01\x40\x01payload"
        self.assertEqual(wxgf.hevc_offset(data), 30)

    def test_hevc_offset_falls_back(self):
        data = b"abc\x00\x00\x00\x01\x16\xccpayload"
        self.assertEqual(wxgf.hevc_offset(data), 3)

    def test_resolved_returns_jpg(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            wx = os.path.join(td, "a.wxgf")
            jpg = os.path.join(td, "a.jpg")
            with open(wx, "wb") as f:
                f.write(b"x")
            self.assertEqual(wxgf.resolved(wx), "")
            with open(jpg, "wb") as f:
                f.write(b"x")
            self.assertEqual(wxgf.resolved(wx), jpg)


if __name__ == "__main__":
    unittest.main()
