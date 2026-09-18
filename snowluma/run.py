#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SnowLuma 挂机脚本入口。"""

import asyncio

from app.main import main


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n已手动停止")
