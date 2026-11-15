# -*- coding: utf-8 -*-
"""账户与会话管理：登录、限速锁定、session 生命周期、用户管理、审计。"""

import hashlib
import json
import secrets
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..models.orm import AppUser, AuditLog, WebSession
from ..tz import naive_now
from .passwords import hash_password, verify_password

VALID_ROLES = ("admin", "viewer")
# 登录失败限速：连续 5 次失败锁定 10 分钟
MAX_FAILED = 5
LOCKOUT_SECONDS = 600


def normalize_username(raw: str) -> str:
    """用户名规范化：trim、压缩内部空白、转小写（大小写规则固定）。"""
    return " ".join(str(raw or "").split()).lower()


def validate_username(raw: str) -> str:
    username = normalize_username(raw)
    if not 2 <= len(username) <= 64:
        raise ValueError("用户名长度须为 2–64 个字符")
    if any(c.isspace() for c in username):
        raise ValueError("用户名不能包含空白字符")
    return username


def validate_password(raw: str) -> str:
    if len(raw or "") < 8:
        raise ValueError("密码长度至少 8 位")
    return raw


class AuthService:
    def __init__(self, settings):
        self.settings = settings

    # ---------- 用户 ----------

    def get_user(self, db: Session, username: str) -> AppUser | None:
        return db.scalar(
            select(AppUser).where(AppUser.username == normalize_username(username)))

    def get_user_by_id(self, db: Session, user_id: int) -> AppUser | None:
        return db.get(AppUser, user_id)

    def create_user(self, db: Session, username: str, password: str,
                    role: str, must_change: bool = False,
                    actor: str = "system") -> AppUser:
        username = validate_username(username)
        validate_password(password)
        if role not in VALID_ROLES:
            raise ValueError("角色只能是 admin 或 viewer")
        if self.get_user(db, username):
            raise ValueError("用户名已存在")
        user = AppUser(
            username=username,
            password_hash=hash_password(password),
            role=role,
            must_change_password=must_change,
        )
        db.add(user)
        db.flush()
        self.audit(db, actor, "user.create", username, "success",
                   {"role": role})
        return user

    def set_role(self, db: Session, user_id: int, role: str,
                 actor: str) -> None:
        if role not in VALID_ROLES:
            raise ValueError("角色只能是 admin 或 viewer")
        user = db.get(AppUser, user_id)
        if not user:
            raise ValueError("用户不存在")
        user.role = role
        self.audit(db, actor, "user.set_role", user.username, "success",
                   {"role": role})

    def set_active(self, db: Session, user_id: int, active: bool,
                   actor: str) -> None:
        user = db.get(AppUser, user_id)
        if not user:
            raise ValueError("用户不存在")
        user.is_active = active
        if not active:
            self.revoke_user_sessions(db, user.id)
        self.audit(db, actor, "user.disable" if not active else "user.enable",
                   user.username, "success", {})

    def reset_password(self, db: Session, user_id: int, new_password: str,
                       actor: str, must_change: bool = True) -> None:
        user = db.get(AppUser, user_id)
        if not user:
            raise ValueError("用户不存在")
        validate_password(new_password)
        user.password_hash = hash_password(new_password)
        user.must_change_password = must_change
        user.failed_count = 0
        user.locked_until = None
        self.revoke_user_sessions(db, user.id)
        self.audit(db, actor, "user.reset_password", user.username,
                   "success", {})

    def change_own_password(self, db: Session, user: AppUser, old: str,
                            new: str) -> None:
        if not verify_password(old, user.password_hash):
            raise ValueError("原密码不正确")
        validate_password(new)
        user.password_hash = hash_password(new)
        user.must_change_password = False
        self.audit(db, user.username, "user.change_password",
                   user.username, "success", {})

    def list_users(self, db: Session) -> list[AppUser]:
        return list(db.scalars(select(AppUser).order_by(AppUser.id)))

    # ---------- 登录 ----------

    def login(self, db: Session, username: str, password: str,
              source_ip: str) -> AppUser:
        username = normalize_username(username)
        # 统一错误信息：不泄露用户名是否存在
        fail = ValueError("用户名或密码不正确")
        user = self.get_user(db, username)
        if user is None:
            self.audit(db, username, "login", None, "failure", {
                "ip": source_ip, "reason": "no_user"})
            raise fail
        if not user.is_active:
            self.audit(db, username, "login", None, "failure", {
                "ip": source_ip, "reason": "disabled"})
            raise fail
        if user.locked_until and user.locked_until > naive_now():
            self.audit(db, username, "login", None, "failure", {
                "ip": source_ip, "reason": "locked"})
            raise ValueError("失败次数过多，请稍后再试")
        if not verify_password(password, user.password_hash):
            user.failed_count += 1
            if user.failed_count >= MAX_FAILED:
                user.locked_until = naive_now() + timedelta(
                    seconds=LOCKOUT_SECONDS)
                user.failed_count = 0
            self.audit(db, username, "login", None, "failure", {
                "ip": source_ip})
            raise fail
        user.failed_count = 0
        user.locked_until = None
        user.last_login_at = naive_now()
        return user

    # ---------- 会话 ----------

    def create_session(self, db: Session, user: AppUser) -> tuple[str, str]:
        """创建会话，返回 (session token, csrf token)。登录成功后轮换 id。"""
        token = secrets.token_urlsafe(32)
        now = naive_now()
        session = WebSession(
            token_hash=hashlib.sha256(token.encode()).hexdigest(),
            user_id=user.id,
            csrf_token=secrets.token_urlsafe(24),
            idle_expires_at=now + timedelta(
                seconds=self.settings.session_idle_seconds),
            absolute_expires_at=now + timedelta(
                seconds=self.settings.session_absolute_seconds),
        )
        db.add(session)
        db.flush()
        return token, session.csrf_token

    def resolve_session(self, db: Session,
                        token: str) -> tuple[AppUser, WebSession] | None:
        if not token:
            return None
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        session = db.scalar(
            select(WebSession).where(WebSession.token_hash == token_hash))
        if session is None or session.revoked_at is not None:
            return None
        now = naive_now()
        if (session.absolute_expires_at <= now
                or session.idle_expires_at <= now):
            return None
        user = db.get(AppUser, session.user_id)
        if user is None or not user.is_active:
            return None
        session.last_seen_at = now
        session.idle_expires_at = now + timedelta(
            seconds=self.settings.session_idle_seconds)
        db.flush()
        return user, session

    def revoke_session(self, db: Session, token: str) -> None:
        if not token:
            return
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        db.execute(
            update(WebSession)
            .where(WebSession.token_hash == token_hash,
                   WebSession.revoked_at.is_(None))
            .values(revoked_at=naive_now()))

    def revoke_user_sessions(self, db: Session, user_id: int) -> None:
        db.execute(
            update(WebSession)
            .where(WebSession.user_id == user_id,
                   WebSession.revoked_at.is_(None))
            .values(revoked_at=naive_now()))

    # ---------- 审计 ----------

    def audit(self, db: Session, actor: str, event: str, target: str | None,
              result: str, detail: dict | None = None,
              source_ip: str | None = None) -> None:
        db.add(AuditLog(
            actor=actor[:64],
            event=event[:64],
            target=(str(target)[:128] if target is not None else None),
            result=result[:16],
            source_ip=source_ip,
            detail=json.dumps(detail or {}, ensure_ascii=False,
                              default=str)[:4000] if detail else None,
        ))
