# -*- coding: utf-8 -*-
"""日志初始化 + 每日 0 点切割（旧日志以日期前缀命名）"""

import logging
import logging.handlers
import os
import re
import sys
import time
from datetime import datetime, timedelta

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

logger = logging.getLogger("snowluma")


class DailyPrefixRotatingHandler(logging.handlers.TimedRotatingFileHandler):
    """每日 0 点切割日志；旧日志重命名为 日期前缀_原文件名（如 2026-09-16_xiuxian_bot.log）

    继承 TimedRotatingFileHandler(when="midnight")：切割在 0 点后首次写日志时触发，
    若 0 点后无日志则顺延至下一条日志（内容归属不受影响）。
    """

    def __init__(self, filename, backup_count=30, encoding="utf-8"):
        super().__init__(filename, when="midnight", backupCount=backup_count,
                         encoding=encoding, delay=True)
        # 启动时若现有日志文件属于之前的日期，先切割，避免跨天内容混在同一文件
        try:
            if os.path.exists(filename) and os.path.getsize(filename) > 0:
                mtime = datetime.fromtimestamp(os.path.getmtime(filename))
                if mtime.date() < datetime.now().date():
                    self.doRollover(date=mtime.date())
        except OSError:
            pass

    def doRollover(self, date=None):
        if self.stream:
            self.stream.close()
            self.stream = None
        if date is None:
            # 常规 0 点切割：被切内容属于昨天
            date = (datetime.now() - timedelta(days=1)).date()
        folder, base = os.path.split(self.baseFilename)
        dated = os.path.join(folder, date.strftime("%Y-%m-%d") + "_" + base)
        try:
            if os.path.exists(dated):
                os.remove(dated)
            if os.path.exists(self.baseFilename):
                os.rename(self.baseFilename, dated)
                self._cleanup(folder, base)
        except OSError as e:
            logger.error("日志切割失败（不影响运行）：%s", e)
        if not self.delay:
            self.stream = self._open()
        self.rolloverAt = self.computeRollover(int(time.time()))

    def _cleanup(self, folder, base):
        """删除超出保留天数的旧日志（按日期前缀排序）"""
        if not self.backupCount:
            return
        pattern = re.compile(r"^\d{4}-\d{2}-\d{2}_" + re.escape(base) + r"$")
        try:
            olds = sorted(f for f in os.listdir(folder) if pattern.match(f))
        except OSError:
            return
        for f in olds[:-self.backupCount]:
            try:
                os.remove(os.path.join(folder, f))
            except OSError:
                pass


def setup_logging(log_file: str, debug: bool = False, backup_days: int = 30):
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
    logger.setLevel(logging.DEBUG if debug else logging.INFO)
    # websockets 库在 DEBUG 级别会打印每帧收发，调高避免刷屏
    logging.getLogger("websockets").setLevel(logging.WARNING)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    logger.addHandler(sh)
    path = log_file if os.path.isabs(log_file) else os.path.join(PROJECT_ROOT, log_file)
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    fh = DailyPrefixRotatingHandler(path, backup_count=max(backup_days, 1))
    fh.setFormatter(fmt)
    logger.addHandler(fh)
    logger.info("日志文件：%s（每日 0 点切割，保留 %d 天）", path, backup_days)


# Web 层日志的归属 logger：uvicorn 访问/错误日志 + 应用内 snowluma.web
WEB_LOGGERS = ("uvicorn", "uvicorn.access", "uvicorn.error", "snowluma.web")


def setup_web_logging(log_file: str = "log/web/web.log", backup_days: int = 30):
    """Web 层日志独立写入 log/web/（每日 0 点切割为 日期前缀_web.log），不进终端。

    与 bot 日志（log/ 目录）完全分离，互不混放；终端只保留 bot 日志，
    方便对 bot 本体日志做检索；uvicorn 访问日志（如 /api/status 轮询）
    不再刷屏。重复调用幂等（先清空 handler 再挂载）。必须在 uvicorn
    完成日志配置之后调用（lifespan 启动时满足），否则 handler 会被
    dictConfig 覆盖。
    """
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
    path = log_file if os.path.isabs(log_file) else os.path.join(PROJECT_ROOT, log_file)
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    fh = DailyPrefixRotatingHandler(path, backup_count=max(backup_days, 1))
    fh.setFormatter(fmt)
    for name in WEB_LOGGERS:
        lg = logging.getLogger(name)
        lg.handlers.clear()
        lg.addHandler(fh)
        lg.setLevel(logging.INFO)
        lg.propagate = False

