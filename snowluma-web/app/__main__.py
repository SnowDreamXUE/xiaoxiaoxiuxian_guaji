# -*- coding: utf-8 -*-
"""python -m app：启动 Web 服务。"""

from .main import app
from .settings import load_settings


def main():
    import uvicorn
    settings = load_settings()
    uvicorn.run(
        app,
        host=settings.web_host,
        port=settings.web_port,
        proxy_headers=settings.trust_proxy_headers,
        forwarded_allow_ips="*" if settings.trust_proxy_headers else None,
    )


if __name__ == "__main__":
    main()
