import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import data_core as core


class SplitQuoteTests(unittest.TestCase):
    def test_new_format(self):
        who, orig, body = core.split_quote("〔引用|文博|你家住哪儿〕住学校附近")
        self.assertEqual(who, "文博")
        self.assertEqual(orig, "你家住哪儿")
        self.assertEqual(body, "住学校附近")

    def test_legacy_format(self):
        who, orig, body = core.split_quote("[引用|序|王何烨考了多少啊]772@序")
        self.assertEqual(who, "序")
        self.assertEqual(orig, "王何烨考了多少啊")
        self.assertEqual(body, "772@序")

    def test_plain_text(self):
        self.assertEqual(core.split_quote("普通消息"), ("", "", "普通消息"))


class MediaPathTests(unittest.TestCase):
    def test_media_path_is_absolute(self):
        rel = "_媒体文件\\图片\\sample.jpg"
        path = core.media_path(rel)
        self.assertTrue(os.path.isabs(path))
        self.assertTrue(path.endswith(os.path.join("_媒体文件", "图片", "sample.jpg")))

    def test_emoji_media_path_missing(self):
        self.assertEqual(core.emoji_media_path("0" * 32), "")


class ClassifyTests(unittest.TestCase):
    def test_emoji_marker(self):
        self.assertEqual(core.classify("😀[表情|bf5a19b51281e22c4799e23aa9798578]"), "表情")

    def test_animated_emoji_marker(self):
        self.assertEqual(core.classify("😀[动画表情]"), "表情")


class BuildDataCacheTests(unittest.TestCase):
    def test_cache_returns_same_object_until_files_change(self):
        first = core.build_data(force=True)
        second = core.build_data()
        self.assertIs(first, second)

    def test_force_rebuild_returns_fresh_equal_data(self):
        first = core.build_data(force=True)
        second = core.build_data(force=True)
        self.assertIsNot(first, second)
        self.assertEqual(first["overview"], second["overview"])
        self.assertEqual(first["types"], second["types"])

    def test_chat_name_uses_build_index(self):
        core.build_data(force=True)
        if not core._chat_name_index:
            self.skipTest("导出文件中没有账号 ID 头")
        chat = next(iter(core._chat_name_index))
        self.assertEqual(core.chat_name(chat), core._chat_name_index[chat])


class RecallCleanTests(unittest.TestCase):
    def test_plain_text(self):
        self.assertEqual(core.clean_recall_text("睡了"), ("", "睡了"))

    def test_sender_prefix(self):
        sender, text = core.clean_recall_text("wxid_abc123:\n电子版的发我一下")
        self.assertEqual(sender, "wxid_abc123")
        self.assertEqual(text, "电子版的发我一下")

    def test_img_xml(self):
        raw = 'wxid_abc123:\n<?xml version="1.0"?><msg><img md5="x"/></msg>'
        sender, text = core.clean_recall_text(raw)
        self.assertEqual(sender, "wxid_abc123")
        self.assertEqual(text, "[图片]")

    def test_appmsg_title(self):
        raw = '<?xml version="1.0"?><msg><appmsg><title>打卡</title></appmsg></msg>'
        self.assertEqual(core.clean_recall_text(raw)[1], "[链接] 打卡")


if __name__ == "__main__":
    unittest.main()
