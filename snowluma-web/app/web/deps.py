# -*- coding: utf-8 -*-
"""Web 依赖：会话认证、角色授权、CSRF、来源 IP。"""

import secrets

from fastapi import Depends, HTTPException, Request


def get_auth(request: Request):
    return request.app.state.auth


def get_db(request: Request):
    db = request.app.state.session_factory()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def get_session_token(request: Request) -> str:
    return request.cookies.get(
        request.app.state.settings.session_cookie_name, "")


def _resolve_current(request: Request):
    """用独立 session 解析当前用户；返回 (user, session) 或 None。"""
    token = get_session_token(request)
    if not token:
        return None
    db = request.app.state.session_factory()
    try:
        resolved = request.app.state.auth.resolve_session(db, token)
        if resolved is not None:
            db.commit()
        return resolved
    except Exception:
        db.rollback()
        return None
    finally:
        db.close()


def get_current_user(request: Request):
    """返回 (user, session) 或 None；不抛异常。"""
    return _resolve_current(request)


def client_ip(request: Request) -> str:
    settings = request.app.state.settings
    if settings.trust_proxy_headers:
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            return forwarded.split(",")[0].strip()[:64]
    return (request.client.host if request.client else "")[:64]


async def require_login(request: Request,
                        current=Depends(get_current_user)):
    """页面依赖：未登录跳转登录页；首次登录/被重置密码的账户强制改密。"""
    if current is None:
        raise HTTPException(status_code=303,
                            headers={"Location": "/login"})
    user, session = current
    request.state.session_row = session
    if user.must_change_password and request.url.path != "/password":
        raise HTTPException(
            status_code=303,
            headers={"Location": "/password?err=请先修改临时密码"})
    return user


async def require_admin(current=Depends(require_login)):
    if current.role != "admin":
        raise HTTPException(status_code=403, detail="需要管理员权限")
    return current


async def require_viewer(current=Depends(require_login)):
    return current


async def _a_extract_form_token(request: Request) -> str:
    if request.method not in ("POST", "PUT", "DELETE"):
        return ""
    content_type = request.headers.get("content-type", "")
    if ("application/x-www-form-urlencoded" in content_type
            or "multipart/form-data" in content_type):
        form = await request.form()
        token = str(form.get("csrf_token", ""))
        request.state.form = form
        return token
    return request.headers.get("x-csrf-token", "")


async def verify_csrf(request: Request):
    """写操作 CSRF 校验：已登录会话 token 或登录前 double-submit cookie。

    可作为依赖使用；返回当前用户（登录前场景返回 None）。
    """
    form_token = await _a_extract_form_token(request)
    current = _resolve_current(request)

    if current is not None:
        user, session = current
        request.state.session_row = session
        if form_token and secrets.compare_digest(
                form_token, session.csrf_token):
            return user
        raise HTTPException(status_code=403, detail="CSRF 校验失败")

    # 未登录（登录表单）：cookie double-submit
    cookie_token = request.cookies.get("snowluma_csrf_preauth", "")
    if (cookie_token and form_token
            and secrets.compare_digest(form_token, cookie_token)):
        return None
    raise HTTPException(status_code=403, detail="CSRF 校验失败")


def new_preauth_csrf() -> str:
    return secrets.token_urlsafe(24)
