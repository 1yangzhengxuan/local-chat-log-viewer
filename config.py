import os
import sys

FROZEN = getattr(sys, "frozen", False)
APP_DIR = os.path.dirname(os.path.abspath(sys.executable if FROZEN else __file__))
ROOT_DIR = os.path.dirname(APP_DIR) if not FROZEN else APP_DIR

DATA_DIR = os.environ.get("CHATVIEW_DATA_DIR") or os.path.join(ROOT_DIR, "data")
RECALL_DIR = os.path.join(DATA_DIR, "recall")
LATEST_EXPORT_DIR = os.path.join(DATA_DIR, "聊天记录")
PLAIN_DIR = os.path.join(DATA_DIR, "明文聊天记录")
AVATAR_DIR = os.path.join(DATA_DIR, "头像")

EXPORT_ROOT = os.environ.get("CHATVIEW_EXPORT_ROOT") or LATEST_EXPORT_DIR
RECALL_DB = os.environ.get("CHATVIEW_RECALL_DB") or os.path.join(RECALL_DIR, "recall.db")
LEGACY_RECALL_DB = ""

for _d in (DATA_DIR, RECALL_DIR, LATEST_EXPORT_DIR, PLAIN_DIR, AVATAR_DIR):
    os.makedirs(_d, exist_ok=True)
