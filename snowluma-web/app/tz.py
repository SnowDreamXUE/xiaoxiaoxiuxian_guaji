# -*- coding: utf-8 -*-
"""业务时区工具：所有调度与展示统一使用 Asia/Shanghai。"""

from datetime import datetime
from zoneinfo import ZoneInfo

BUSINESS_TZ = ZoneInfo("Asia/Shanghai")


def now() -> datetime:
    """当前 Asia/Shanghai 时间（aware）。"""
    return datetime.now(BUSINESS_TZ)


def naive_now() -> datetime:
    """当前 Asia/Shanghai 时间（naive，用于 MySQL DATETIME 存储）。"""
    return datetime.now(BUSINESS_TZ).replace(tzinfo=None)
