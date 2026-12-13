import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import emoji_sprite


class EmojiSpriteTests(unittest.TestCase):
    def test_known_names(self):
        self.assertEqual(emoji_sprite.index("微笑"), 1)
        self.assertEqual(emoji_sprite.index("旺柴"), 127)
        self.assertEqual(emoji_sprite.index("合十"), 148)

    def test_alias(self):
        self.assertEqual(emoji_sprite.index("no"), 89)
        self.assertEqual(emoji_sprite.index("可爱"), 22)

    def test_unknown(self):
        self.assertEqual(emoji_sprite.index("不存在的表情"), 0)

    @unittest.skipUnless(os.path.isfile(emoji_sprite.SPRITE), "未附带贴图，跳过")
    def test_image_size(self):
        im = emoji_sprite.image("微笑", 32)
        self.assertIsNotNone(im)
        self.assertEqual(im.size, (32, 32))


if __name__ == "__main__":
    unittest.main()
