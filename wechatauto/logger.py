from .param import WxParam

import logging
import colorama
from pathlib import Path
from datetime import datetime
import sys
import io


colorama.init()

if hasattr(sys.stdout, 'buffer'):
    try:
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='ignore')
    except Exception:
        pass

LOG_COLORS = {
    'DEBUG': colorama.Fore.CYAN,
    'INFO': colorama.Fore.GREEN,
    'WARNING': colorama.Fore.YELLOW,
    'ERROR': colorama.Fore.RED,
    'CRITICAL': colorama.Fore.MAGENTA
}

class ColoredFormatter(logging.Formatter):
    def format(self, record):
        levelname = record.levelname
        message = super().format(record)
        return f"{LOG_COLORS[levelname]}{message}{colorama.Style.RESET_ALL}"

class WechatautoLogger:
    name: str = 'wechatauto'

    def __init__(self):
        self.logger = self.setup_logger()
        self.file_handler = None  
        self.set_debug(False)

    def setup_logger(self) -> logging.Logger:
        root_logger = logging.getLogger()
        root_logger.setLevel(logging.DEBUG)

        logging.getLogger('asyncio').setLevel(logging.WARNING)

        logging.getLogger('comtypes').setLevel(logging.WARNING)
        logging.getLogger('urllib3').setLevel(logging.WARNING)
        logging.getLogger('requests').setLevel(logging.WARNING)

        root_logger.handlers.clear()

        fmt = '%(asctime)s [%(name)s] [%(levelname)s] [%(filename)s:%(lineno)d]  %(message)s'

        self.console_handler = logging.StreamHandler()
        console_formatter = ColoredFormatter(
            fmt=fmt,
            datefmt="%Y-%m-%d %H:%M:%S"
        )
        self.console_handler.setFormatter(console_formatter)
        self.console_handler.setLevel(logging.DEBUG)

        root_logger.addHandler(self.console_handler)

        return logging.getLogger(self.name)

    def setup_file_logger(self):
        if not WxParam.ENABLE_FILE_LOGGER or self.file_handler is not None:
            return

        log_dir = Path("wechatauto_logs")
        log_dir.mkdir(parents=True, exist_ok=True)

        current_time = datetime.now().strftime("%Y%m%d")
        log_file = log_dir / f"app_{current_time}.log"

        self.file_handler = logging.FileHandler(log_file, encoding='utf-8')
        file_formatter = logging.Formatter(
            '%(asctime)s [%(name)s] [%(levelname)s] [%(filename)s:%(lineno)d]  %(message)s',
            datefmt="%Y-%m-%d %H:%M:%S"
        )
        self.file_handler.setFormatter(file_formatter)
        self.file_handler.setLevel(logging.DEBUG)

        logging.getLogger().addHandler(self.file_handler)

    def set_debug(self, debug=False):
        if debug:
            self.console_handler.setLevel(logging.DEBUG)
        else:
            self.console_handler.setLevel(logging.INFO)

    def _ensure_file_logger(self):
        if WxParam.ENABLE_FILE_LOGGER and self.file_handler is None:
            self.setup_file_logger()

    def debug(self, msg: str, *args, stacklevel=2, **kwargs):
        self._ensure_file_logger()  
        self.logger.debug(msg, *args, stacklevel=stacklevel, **kwargs)

    def info(self, msg: str, *args, stacklevel=2, **kwargs):
        self._ensure_file_logger()  
        self.logger.info(msg, *args, stacklevel=stacklevel, **kwargs)

    def warning(self, msg: str, *args, stacklevel=2, **kwargs):
        self._ensure_file_logger()  
        self.logger.warning(msg, *args, stacklevel=stacklevel, **kwargs)

    def error(self, msg: str, *args, stacklevel=2, **kwargs):
        self._ensure_file_logger()  
        self.logger.error(msg, *args, stacklevel=stacklevel, **kwargs)

    def critical(self, msg: str, *args, stacklevel=2, **kwargs):
        self._ensure_file_logger()  
        self.logger.critical(msg, *args, stacklevel=stacklevel, **kwargs)

wxlog = WechatautoLogger()
