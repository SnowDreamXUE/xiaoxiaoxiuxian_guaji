#!/usr/bin/env python3
"""简化版小小修仙机器人入口。"""

import asyncio

from xiuxian_bot.main import main


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n已手动停止")

