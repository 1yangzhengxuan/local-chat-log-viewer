import importlib
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

MODULES = (
    "theme", "aa", "animations", "widgets", "soft_scrollbar", "emoji_sprite", "plain_export",
    "chat_view", "contact_list", "image_viewer",
    "config", "data_core", "dashboard_gui", "exporter",
)


class ImportTests(unittest.TestCase):
    def test_active_modules_import(self):
        for name in MODULES:
            with self.subTest(module=name):
                importlib.import_module(name)


if __name__ == "__main__":
    unittest.main()
