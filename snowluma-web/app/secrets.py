# -*- coding: utf-8 -*-
"""应用密钥加密：验证码 AI key、OneBot token 等敏感字段的加密存储。"""

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

from .settings import Settings


class SecretBox:
    def __init__(self, settings: Settings):
        digest = hashlib.sha256(settings.app_secret_key.encode()).digest()
        self._fernet = Fernet(base64.urlsafe_b64encode(digest))

    def encrypt(self, plaintext: str) -> bytes:
        return self._fernet.encrypt(plaintext.encode("utf-8"))

    def decrypt(self, token: bytes) -> str:
        try:
            return self._fernet.decrypt(bytes(token)).decode("utf-8")
        except InvalidToken as error:
            raise RuntimeError(
                "敏感配置解密失败：APP_SECRET_KEY 与写入时不一致，"
                "需重新录入相关密钥") from error
