# -*- coding: utf-8 -*-
"""认证路由：登录、退出、修改自己的密码。"""

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from ..db.engine import record_runtime_event
from .deps import (
    client_ip, get_current_user, get_db, new_preauth_csrf, verify_csrf,
)

router = APIRouter()


@router.get("/login")
def login_page(request: Request, current=Depends(get_current_user),
               error: str = ""):
    if current is not None:
        return RedirectResponse("/", status_code=303)
    csrf = new_preauth_csrf()
    response = request.app.state.templates.TemplateResponse(request, "login.html", {
        "csrf": csrf,
        "error": _safe_error(error),
        "must_change": False,
    })
    response.set_cookie(
        "snowluma_csrf_preauth", csrf, httponly=True, samesite="lax",
        max_age=1800)
    return response


def _safe_error(error: str) -> str:
    return error[:200]


@router.post("/login")
async def login_submit(request: Request,
                       db: Session = Depends(get_db),
                       csrf_token: str = Form(default=""),
                       username: str = Form(default=""),
                       password: str = Form(default="")):
    # 手动执行登录 CSRF 校验（verify_csrf 依赖对表单解析时机有要求）
    from .deps import get_session_token
    cookie = request.cookies.get("snowluma_csrf_preauth", "")
    import secrets as _secrets
    if not (cookie and csrf_token
            and _secrets.compare_digest(csrf_token, cookie)):
        return _login_error(request, "CSRF 校验失败", username)
    auth = request.app.state.auth
    ip = client_ip(request)
    # IP 维度限速：10 分钟窗口内失败 ≥ 10 次后拒绝
    failures = request.app.state.ip_login_failures
    now_ts = __import__("time").monotonic()
    recent = [t for t in failures.get(ip, []) if now_ts - t < 600]
    if len(recent) >= 10:
        return _login_error(request, "失败次数过多，请稍后再试", username)
    try:
        user = auth.login(db, username, password, ip)
    except ValueError as error:
        db.rollback()
        recent.append(now_ts)
        failures[ip] = recent
        return _login_error(request, str(error), username)
    failures.pop(ip, None)
    # 登录成功：轮换 session id（新建会话并撤销登录前状态）
    token, _ = auth.create_session(db, user)
    db.commit()
    auth.audit(db, user.username, "login", None, "success", {}, ip)
    db.commit()
    record_runtime_event(request.app.state.engine, "auth",
                         f"登录成功：{user.username}")
    response = RedirectResponse("/", status_code=303)
    response.set_cookie(
        request.app.state.settings.session_cookie_name, token,
        httponly=True, samesite="lax",
        secure=request.app.state.settings.environment == "production",
        max_age=request.app.state.settings.session_absolute_seconds)
    response.delete_cookie("snowluma_csrf_preauth")
    return response


def _login_error(request: Request, message: str, username: str):
    csrf = new_preauth_csrf()
    response = request.app.state.templates.TemplateResponse(
        request, "login.html",
        {"csrf": csrf, "error": message, "must_change": False,
         "username": username[:64]},
        status_code=401 if message != "CSRF 校验失败" else 403)
    response.set_cookie(
        "snowluma_csrf_preauth", csrf, httponly=True, samesite="lax",
        max_age=1800)
    return response


@router.post("/logout")
async def logout(request: Request, db: Session = Depends(get_db),
                 current=Depends(verify_csrf)):
    from .deps import get_session_token
    token = get_session_token(request)
    auth = request.app.state.auth
    auth.revoke_session(db, token)
    actor = current.username if current is not None else "anonymous"
    auth.audit(db, actor, "logout", None, "success", {},
               client_ip(request))
    db.commit()
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(request.app.state.settings.session_cookie_name)
    return response


def require_page_login(request: Request,
                       current=Depends(get_current_user)):
    from fastapi import HTTPException
    if current is None:
        raise HTTPException(status_code=303, headers={"Location": "/login"})
    user, session = current
    request.state.session_row = session
    return user


@router.get("/password")
def password_page(request: Request, user=Depends(require_page_login)):
    return request.app.state.templates.TemplateResponse(request, "password.html", {
        "user": user,
        "csrf": request.state.session_row.csrf_token,
        "error": request.query_params.get("err", ""),
        "msg": request.query_params.get("msg", ""),
    })


@router.post("/password")
async def password_submit(request: Request, db: Session = Depends(get_db),
                          old_password: str = Form(default=""),
                          new_password: str = Form(default=""),
                          confirm: str = Form(default=""),
                          current=Depends(verify_csrf)):
    if current is None:
        return RedirectResponse("/login", status_code=303)
    auth = request.app.state.auth
    try:
        if new_password != confirm:
            raise ValueError("两次输入的新密码不一致")
        user = auth.get_user(db, current.username)
        auth.change_own_password(db, user, old_password, new_password)
        db.commit()
    except ValueError as error:
        db.rollback()
        return RedirectResponse(
            f"/password?err={error}", status_code=303)
    return RedirectResponse("/password?msg=密码已修改", status_code=303)
