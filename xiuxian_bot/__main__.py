# -*- coding: utf-8 -*-
"""python -m xiuxian_bot 入口"""

import asyncio

from .main import main

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n已手动停止")
