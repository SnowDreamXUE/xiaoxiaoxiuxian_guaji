"""日志初始化。"""

import logging
import os
import sys
from logging.handlers import TimedRotatingFileHandler


def setup_logging(path: str, debug: bool = False, backup_days: int = 30):
    if not os.path.isabs(path):
        if getattr(sys, "frozen", False):
            project_root = os.path.dirname(os.path.abspath(sys.executable))
        else:
            project_root = os.path.dirname(os.path.dirname(__file__))
        path = os.path.join(project_root, path)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        "%Y-%m-%d %H:%M:%S",
    )
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if debug else logging.INFO)
    if root.handlers:
        return
    file_handler = TimedRotatingFileHandler(
        path, when="midnight", interval=1, backupCount=max(1, backup_days), encoding="utf-8"
    )
    console_handler = logging.StreamHandler()
    file_handler.setFormatter(formatter)
    console_handler.setFormatter(formatter)
    root.addHandler(file_handler)
    root.addHandler(console_handler)
