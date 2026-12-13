# -*- coding: utf-8 -*-
"""本地聊天记录查看器配置。

路径全部相对程序所在目录，自动探测数据；不含任何密钥扫描 / 数据库解密。
源码运行与打包成 exe 两种模式通用。

数据目录约定（与 exe 或 src 同级）：
    ./data/聊天记录/         Markdown 聊天记录（含 _媒体文件）
    ./data/头像/             头像图片
    ./data/明文聊天记录/      明文导出

可用环境变量覆盖：
    CHATVIEW_DATA_DIR       数据根目录
    CHATVIEW_EXPORT_ROOT    聊天记录 Markdown 目录
"""
import os
import sys

FROZEN = getattr(sys, "frozen", False)
APP_DIR = os.path.dirname(os.path.abspath(sys.executable if FROZEN else __file__))
ROOT_DIR = os.path.dirname(APP_DIR) if not FROZEN else APP_DIR

DATA_DIR = os.environ.get("CHATVIEW_DATA_DIR") or os.path.join(ROOT_DIR, "data")
RECALL_DIR = os.path.join(DATA_DIR, "recall")
EXPORT_DIR = os.path.join(DATA_DIR, "聊天记录导出")
LATEST_EXPORT_DIR = os.path.join(DATA_DIR, "聊天记录")
PLAIN_DIR = os.path.join(DATA_DIR, "明文聊天记录")
AVATAR_DIR = os.path.join(DATA_DIR, "头像")

EXPORT_ROOT = os.environ.get("CHATVIEW_EXPORT_ROOT") or LATEST_EXPORT_DIR

# 发行版不提供密钥 / 数据库解密 / 防撤回监听
WECHAT_DB_DIR = ""
WECHATAUTO_ROOT = ""
RECALL_DB = os.environ.get("CHATVIEW_RECALL_DB") or os.path.join(RECALL_DIR, "recall.db")
LEGACY_RECALL_DB = ""

for _d in (DATA_DIR, RECALL_DIR, EXPORT_DIR, LATEST_EXPORT_DIR, PLAIN_DIR, AVATAR_DIR):
    os.makedirs(_d, exist_ok=True)
