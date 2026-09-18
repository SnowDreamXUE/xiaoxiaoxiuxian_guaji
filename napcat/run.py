#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""小小修仙挂机脚本入口

使用：
  python run.py            （本地 / 宝塔 Python 项目「命令行启动」填 run.py）
  python -m app            （等效）

配置见 napcat/ 目录下 config.json；流程说明见 doc/小小修仙挂机脚本需求.md
"""

import asyncio

from app.main import main

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n已手动停止")
