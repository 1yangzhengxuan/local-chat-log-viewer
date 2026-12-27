"""统一日志：惰性初始化，import 时不配置全局 logging、不创建文件。"""
import atexit
import logging
import os
import sys

_DEFAULT_DIR = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))
LOG_DIR = os.environ.get("CHATVIEW_LOG_DIR") or _DEFAULT_DIR
LOG_PATH = os.path.join(LOG_DIR, "app.log")

_handler = None
log = logging.getLogger("chatlog")


def init():
    """首次调用时创建延迟文件句柄；目录不可写时降级为静默，不影响主程序。"""
    global _handler
    if _handler is not None:
        return
    try:
        _handler = logging.FileHandler(LOG_PATH, encoding="utf-8", delay=True)
        _handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        log.addHandler(_handler)
        log.setLevel(logging.INFO)
        atexit.register(_handler.close)
    except OSError:
        pass
