"""统一日志：写入程序目录下的 app.log，便于排障而不污染 stdout。"""
import atexit
import logging
import os
import sys

LOG_DIR = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))
LOG_PATH = os.path.join(LOG_DIR, "app.log")

_handler = logging.FileHandler(LOG_PATH, encoding="utf-8")
atexit.register(_handler.close)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    handlers=[_handler],
)
log = logging.getLogger("chatlog")
