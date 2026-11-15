#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SnowLuma Web 启动入口：python run.py"""

from pathlib import Path

from dotenv import load_dotenv
import uvicorn

# 自动加载项目根目录的 .env（必须在导入 app 之前，保证 load_settings 能读到）
load_dotenv(Path(__file__).resolve().parent / ".env")

from app.main import app
from app.settings import load_settings

if __name__ == "__main__":
    settings = load_settings()
    uvicorn.run(
        app,
        host=settings.web_host,
        port=settings.web_port,
        proxy_headers=settings.trust_proxy_headers,
        forwarded_allow_ips="*" if settings.trust_proxy_headers else None,
        # 不安装 uvicorn 默认终端 handler；Web 日志由 lifespan 统一写入 logs/web.log
        log_config=None,
    )
