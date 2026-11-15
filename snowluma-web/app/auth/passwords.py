# -*- coding: utf-8 -*-
"""密码哈希（Argon2id）。"""

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError, InvalidHashError

_hasher = PasswordHasher()  # argon2id，独立随机 salt


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def check_rehash(password: str, password_hash: str) -> str | None:
    """参数过旧时返回新哈希，否则 None。"""
    try:
        if _hasher.check_needs_rehash(password_hash):
            return _hasher.hash(password)
    except InvalidHashError:
        pass
    return None
