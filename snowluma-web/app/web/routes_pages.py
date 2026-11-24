# -*- coding: utf-8 -*-
"""控制台页面与受控操作路由。"""

import json

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import PlainTextResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth.service import AuthService
from ..models.orm import AuditLog, RuntimeEvent
from ..runtime.runtime import OperationBusy
from ..services.config_schema import FIELD_DEFS
from ..services.config_service import ConfigError, VersionConflict
from .deps import (
    client_ip, get_db, require_admin, require_login, require_viewer,
    verify_csrf,
)

router = APIRouter()

CONNECTION_FIELDS = [
    "ws_url", "access_token", "group_id", "self_qq", "bot_qq", "admin_qq",
    "captcha_notify_mode",
]
TASK_FIELDS = [
    "default_state", "realm_type", "manual_secret_realm",
    "manual_secret_realm_notice", "master_qq", "daily_hour",
    "bot_auto_start", "market_monitor", "dual_cultivation", "dual_time",
    "auto_gift_enabled",
    "send_interval",
    "api_timeout", "reply_timeout", "captcha_ai_enabled",
    "reconnect_initial_seconds", "reconnect_max_seconds",
    "debug", "log_file", "log_backup_days",
]


def _fields(names):
    return [f for f in FIELD_DEFS if f["name"] in names]


def _page_ctx(request: Request, user, **extra):
    ctx = {
        "user": user,
        "msg": request.query_params.get("msg", ""),
        "err": request.query_params.get("err", ""),
        "csrf": request.state.session_row.csrf_token,
    }
    ctx.update(extra)
    return ctx


def _redirect(path: str, msg: str = "", err: str = ""):
    from urllib.parse import quote
    suffix = ""
    if msg:
        suffix += ("&" if "?" in path else "?") + "msg=" + quote(msg)
    if err:
        suffix += ("&" if "?" in path else "?") + "err=" + quote(err)
    return RedirectResponse(path + suffix, status_code=303)


async def verify_csrf_admin_csrf(request: Request):
    """CSRF 校验并要求 admin；返回 current user。"""
    current = await verify_csrf(request)
    if current is None or current.role != "admin":
        raise HTTPException(status_code=403, detail="需要管理员权限")
    return current


# ---------- 总览 ----------

@router.get("/")
def dashboard(request: Request, db: Session = Depends(get_db),
              user=Depends(require_login)):
    runtime = request.app.state.control.runtime
    status = runtime.get_status() if runtime else {
        "online": False, "stopped": True, "runtime_switches": {},
        "operations": {}, "recent_errors": [], "captcha_pending": False,
        "secret_realm_active": False, "herb_listing_active": False,
    }
    events = list(db.scalars(select(RuntimeEvent)
                             .order_by(RuntimeEvent.id.desc()).limit(20)))
    version = request.app.state.config.get_version(db)
    return request.app.state.templates.TemplateResponse(request, "dashboard.html", _page_ctx(
        request, user, status=status, events=events, config_version=version))


@router.get("/api/status")
def api_status(request: Request, db: Session = Depends(get_db),
               user=Depends(require_viewer)):
    runtime = request.app.state.control.runtime
    status = runtime.get_status() if runtime else {"online": False}
    status["config_version"] = request.app.state.config.get_version(db)
    return status


# ---------- 主配置 ----------

@router.get("/settings/connection")
def connection_page(request: Request, db: Session = Depends(get_db),
                    user=Depends(require_admin)):
    config = request.app.state.config
    values = config.load_values(db, include_secrets=False)
    token_status = config.get_secret_status(db, "access_token")
    return request.app.state.templates.TemplateResponse(
        request, "settings.html", _page_ctx(
            request, user,
            title="基础连接与群配置", action="/settings/connection",
            fields=_fields(CONNECTION_FIELDS), values=values,
            version=config.get_version(db),
            is_connection_page=True,
            token_status=token_status,
        ))


@router.get("/settings/tasks")
def tasks_page(request: Request, db: Session = Depends(get_db),
               user=Depends(require_admin)):
    config = request.app.state.config
    values = config.load_values(db, include_secrets=False)
    return request.app.state.templates.TemplateResponse(
        request, "settings.html", _page_ctx(
            request, user,
            title="任务配置", action="/settings/tasks",
            fields=_fields(TASK_FIELDS), values=values,
            version=config.get_version(db), is_connection_page=False))


@router.post("/settings/connection")
async def connection_save(request: Request, db: Session = Depends(get_db),
                          user=Depends(require_admin),
                          _current=Depends(verify_csrf_admin_csrf),
                          version: int = Form(default=0)):
    return _save_main(request, db, user, CONNECTION_FIELDS, version,
                      "/settings/connection")


@router.post("/settings/tasks")
async def tasks_save(request: Request, db: Session = Depends(get_db),
                     user=Depends(require_admin),
                     _current=Depends(verify_csrf_admin_csrf),
                     version: int = Form(default=0)):
    return _save_main(request, db, user, TASK_FIELDS, version,
                      "/settings/tasks")


def _save_main(request: Request, db: Session, user, field_names: list,
               version: int, back_path: str):
    form = request.state.form
    control = request.app.state.control
    config = request.app.state.config
    form_values = {}
    for name in field_names:
        if name in form:
            if name == "access_token":
                continue  # 单独处理
            form_values[name] = form.get(name)
    # bool 复选框：未提交 = false
    for name in field_names:
        fdef = next(f for f in FIELD_DEFS if f["name"] == name)
        if fdef["type"] == "bool" and name not in form:
            form_values[name] = "false"
    # access_token：仅当字段非空或显式清除时提交
    if "access_token" in form:
        incoming = str(form.get("access_token") or "").strip()
        form_values["access_token"] = incoming if incoming else "__KEEP__"
        if form.get("access_token_clear") == "1":
            form_values["access_token"] = "__CLEAR__"

    if form_values.get("access_token") == "__KEEP__":
        del form_values["access_token"]

    try:
        result = config.save_main_config(
            db, form_values, version, user.username, client_ip(request))
        db.commit()
    except VersionConflict as error:
        db.rollback()
        return _redirect(back_path, err=str(error))
    except ConfigError as error:
        db.rollback()
        return _redirect(back_path, err=str(error))
    # 应用到 runtime（读取新配置；失败时明确提示“已保存但尚未生效”）
    applied_note = ""
    try:
        reload_result = control.reload_configuration(
            user.username, client_ip(request))
        if reload_result.get("applied"):
            applied_note = "并已应用到运行中的机器人"
        elif control.runtime is None:
            applied_note = "（机器人未运行，将在启动时生效）"
        else:
            applied_note = "；但应用失败，请重试应用或受控重启"
    except Exception as error:  # noqa: BLE001
        applied_note = f"；但应用失败：{error}"
    return _redirect(
        back_path,
        msg=f"配置已保存（v{result['version']}）{applied_note}")


# ---------- 名单管理 ----------

@router.get("/settings/lists")
def lists_page(request: Request, db: Session = Depends(get_db),
               user=Depends(require_admin)):
    config = request.app.state.config
    return request.app.state.templates.TemplateResponse(
        request, "lists.html", _page_ctx(
            request, user,
            dual_partners=config.list_dual_partners(db),
            gift_whitelist=config.list_gift_whitelist(db),
            custom_commands=config.list_custom_commands(db),
            captcha_providers=config.list_captcha_providers(db),
            captcha_settings=config.get_captcha_settings(db),
        ))


@router.post("/settings/dual-partners")
async def dual_partners_save(request: Request,
                             db: Session = Depends(get_db),
                             user=Depends(require_admin),
                             _c=Depends(verify_csrf_admin_csrf)):
    form = request.state.form
    items = []
    dao_ids = [str(x) for x in form.getlist("dao_id")]
    counts = [str(x) for x in form.getlist("count")]
    for dao_id, count in zip(dao_ids, counts):
        if dao_id.strip():
            items.append({"dao_id": dao_id, "count": count})
    try:
        request.app.state.config.save_dual_partners(db, items, user.username)
        db.commit()
    except ConfigError as error:
        db.rollback()
        return _redirect("/settings/lists", err=str(error))
    applied = _apply_lists(request, user)
    return _redirect("/settings/lists", msg=f"双修名单已保存（{len(items)} 项）{applied}")


@router.post("/settings/gift-whitelist")
async def gift_whitelist_save(request: Request,
                              db: Session = Depends(get_db),
                              user=Depends(require_admin),
                              _c=Depends(verify_csrf_admin_csrf)):
    form = request.state.form
    qqs = [str(x) for x in form.getlist("gift_qq") if str(x).strip()]
    try:
        request.app.state.config.save_gift_whitelist(db, qqs, user.username)
        db.commit()
    except ConfigError as error:
        db.rollback()
        return _redirect("/settings/lists", err=str(error))
    applied = _apply_lists(request, user)
    count = len([q for q in qqs if q.isdigit()])
    return _redirect("/settings/lists",
                     msg=f"自动赠送灵石名单已保存（{count} 项）{applied}")


@router.post("/settings/custom-commands")
async def custom_commands_save(request: Request,
                               db: Session = Depends(get_db),
                               user=Depends(require_admin),
                               _c=Depends(verify_csrf_admin_csrf)):
    form = request.state.form
    times = [str(x) for x in form.getlist("time")]
    commands = [str(x) for x in form.getlist("command")]
    counts = [str(x) for x in form.getlist("count")]
    intervals = [str(x) for x in form.getlist("interval")]
    enableds = set(form.getlist("enabled_idx"))
    items = []
    for idx, (t, c, n, i) in enumerate(zip(times, commands, counts, intervals)):
        if not c.strip():
            continue
        items.append({"time": t, "command": c, "count": n, "interval": i,
                      "enabled": str(idx) in enableds})
    try:
        request.app.state.config.save_custom_commands(db, items, user.username)
        db.commit()
    except ConfigError as error:
        db.rollback()
        return _redirect("/settings/lists", err=str(error))
    applied = _apply_lists(request, user)
    return _redirect("/settings/lists",
                     msg=f"自定义指令已保存（{len(items)} 条）{applied}")


@router.post("/settings/captcha-settings")
async def captcha_settings_save(request: Request,
                                db: Session = Depends(get_db),
                                user=Depends(require_admin),
                                _c=Depends(verify_csrf_admin_csrf),
                                enabled: str = Form(default="false"),
                                timeout: int = Form(default=60),
                                confidence_threshold: str = Form(default="0.80"),
                                click_action: str = Form(default="")):
    try:
        request.app.state.config.save_captcha_settings(db, {
            "enabled": enabled, "timeout": timeout,
            "confidence_threshold": confidence_threshold,
            "click_action": click_action,
        }, user.username)
        db.commit()
    except ConfigError as error:
        db.rollback()
        return _redirect("/settings/lists", err=str(error))
    applied = _apply_lists(request, user)
    return _redirect("/settings/lists", msg=f"验证码全局设置已保存{applied}")


@router.post("/settings/captcha-providers")
async def captcha_providers_save(request: Request,
                                 db: Session = Depends(get_db),
                                 user=Depends(require_admin),
                                 _c=Depends(verify_csrf_admin_csrf)):
    form = request.state.form
    names = [str(x) for x in form.getlist("p_name")]
    api_keys = [str(x) for x in form.getlist("p_api_key")]
    base_urls = [str(x) for x in form.getlist("p_base_url")]
    models = [str(x) for x in form.getlist("p_model")]
    enabled_idx = set(form.getlist("p_enabled_idx"))
    items = []
    for idx, (name, key, url, model) in enumerate(
            zip(names, api_keys, base_urls, models)):
        if not name.strip() and not key.strip():
            continue
        items.append({"name": name, "api_key": key, "base_url": url,
                      "model": model, "enabled": str(idx) in enabled_idx})
    try:
        request.app.state.config.save_captcha_providers(
            db, items, user.username)
        db.commit()
    except ConfigError as error:
        db.rollback()
        return _redirect("/settings/lists", err=str(error))
    applied = _apply_lists(request, user)
    return _redirect("/settings/lists",
                     msg=f"验证码 AI 配置已保存（{len(items)} 项）{applied}")


def _apply_lists(request: Request, user) -> str:
    """列表/验证码配置属于热加载字段，保存后立即应用到 runtime。"""
    try:
        result = request.app.state.control.reload_configuration(
            user.username, client_ip(request))
        if result.get("applied"):
            return "，并已热加载"
        return "（机器人未运行，启动时生效）"
    except Exception as error:  # noqa: BLE001
        return f"；热加载失败：{error}"


# ---------- 受控操作 ----------

@router.get("/operations")
def operations_page(request: Request, user=Depends(require_admin)):
    runtime = request.app.state.control.runtime
    status = runtime.get_status() if runtime else None
    return request.app.state.templates.TemplateResponse(
        request, "operations.html", _page_ctx(
            request, user, status=status))


@router.post("/operations/{action}")
async def operations_action(request: Request, action: str,
                            db: Session = Depends(get_db),
                            user=Depends(require_admin),
                            _c=Depends(verify_csrf_admin_csrf)):
    control = request.app.state.control
    auth: AuthService = request.app.state.auth
    ip = client_ip(request)
    try:
        if action == "start-bot":
            if control.runtime is not None:
                return _redirect("/operations", err="机器人已在运行")
            control.start_bot()
            auth.audit(db, user.username, "operation", "start-bot",
                       "success", {}, ip)
            db.commit()
            return _redirect("/operations", msg="机器人启动指令已发出")
        if action == "stop-bot":
            if control.runtime is None:
                return _redirect("/operations", err="机器人未运行")
            await control.stop_bot()
            auth.audit(db, user.username, "operation", "stop-bot",
                       "success", {}, ip)
            db.commit()
            return _redirect("/operations", msg="机器人已停止")
        runtime = control.runtime
        if runtime is None:
            return _redirect("/operations", err="机器人未运行")
        if action == "daily":
            runtime.start_daily()
        elif action == "nightly":
            runtime.nightly_check()
        elif action == "explore":
            runtime.explore_secret_realm()
        elif action == "herb":
            runtime.start_herb_listing()
        elif action == "market-on":
            await runtime.set_market_monitor(True)
        elif action == "market-off":
            await runtime.set_market_monitor(False)
        elif action == "dual-on":
            runtime.set_dual_cultivation(True)
        elif action == "dual-off":
            runtime.set_dual_cultivation(False)
        elif action == "beichuangong-on":
            runtime.set_beichuangong(True)
        elif action == "beichuangong-off":
            runtime.set_beichuangong(False)
        elif action == "reload-config":
            result = control.reload_configuration(user.username, ip)
            auth.audit(db, user.username, "operation", "reload-config",
                       "success", result, ip)
            db.commit()
            return _redirect("/operations",
                             msg=f"配置已重读并应用（变更 {len(result.get('changed', []))} 项）")
        else:
            return _redirect("/operations", err="未知操作")
        auth.audit(db, user.username, "operation", action, "success", {}, ip)
        db.commit()
        return _redirect("/operations", msg=f"操作「{action}」已触发")
    except OperationBusy as error:
        db.rollback()
        auth.audit(db, user.username, "operation", action, "rejected",
                   {"reason": str(error)}, ip)
        db.commit()
        return _redirect("/operations", err=str(error))
    except Exception as error:  # noqa: BLE001
        db.rollback()
        return _redirect("/operations", err=f"操作失败：{error}")


# ---------- 用户管理 ----------

@router.get("/users")
def users_page(request: Request, db: Session = Depends(get_db),
               user=Depends(require_admin)):
    auth: AuthService = request.app.state.auth
    return request.app.state.templates.TemplateResponse(
        request, "users.html", _page_ctx(
            request, user, users=auth.list_users(db)))


@router.post("/users/create")
async def users_create(request: Request, db: Session = Depends(get_db),
                       user=Depends(require_admin),
                       _c=Depends(verify_csrf_admin_csrf),
                       new_username: str = Form(default=""),
                       new_password: str = Form(default=""),
                       new_role: str = Form(default="viewer")):
    auth: AuthService = request.app.state.auth
    try:
        created = auth.create_user(db, new_username, new_password, new_role,
                                   must_change=True, actor=user.username)
        db.commit()
        return _redirect("/users",
                         msg=f"账户 {created.username} 已创建（首次登录需改密）")
    except ValueError as error:
        db.rollback()
        return _redirect("/users", err=str(error))


@router.post("/users/{user_id}/disable")
async def users_disable(request: Request, user_id: int,
                        db: Session = Depends(get_db),
                        user=Depends(require_admin),
                        _c=Depends(verify_csrf_admin_csrf)):
    auth: AuthService = request.app.state.auth
    try:
        if user_id == user.id:
            raise ValueError("不能禁用自己的账户")
        auth.set_active(db, user_id, False, user.username)
        db.commit()
        return _redirect("/users", msg="账户已禁用")
    except ValueError as error:
        db.rollback()
        return _redirect("/users", err=str(error))


@router.post("/users/{user_id}/enable")
async def users_enable(request: Request, user_id: int,
                       db: Session = Depends(get_db),
                       user=Depends(require_admin),
                       _c=Depends(verify_csrf_admin_csrf)):
    auth: AuthService = request.app.state.auth
    try:
        auth.set_active(db, user_id, True, user.username)
        db.commit()
        return _redirect("/users", msg="账户已启用")
    except ValueError as error:
        db.rollback()
        return _redirect("/users", err=str(error))


@router.post("/users/{user_id}/role")
async def users_role(request: Request, user_id: int,
                     db: Session = Depends(get_db),
                     user=Depends(require_admin),
                     _c=Depends(verify_csrf_admin_csrf),
                     role: str = Form(default="viewer")):
    auth: AuthService = request.app.state.auth
    try:
        auth.set_role(db, user_id, role, user.username)
        db.commit()
        return _redirect("/users", msg="角色已更新")
    except ValueError as error:
        db.rollback()
        return _redirect("/users", err=str(error))


@router.post("/users/{user_id}/reset-password")
async def users_reset_password(request: Request, user_id: int,
                               db: Session = Depends(get_db),
                               user=Depends(require_admin),
                               _c=Depends(verify_csrf_admin_csrf),
                               new_password: str = Form(default="")):
    auth: AuthService = request.app.state.auth
    try:
        auth.reset_password(db, user_id, new_password, user.username)
        db.commit()
        return _redirect("/users", msg="密码已重置（该用户旧会话已全部撤销）")
    except ValueError as error:
        db.rollback()
        return _redirect("/users", err=str(error))


@router.post("/users/{user_id}/revoke-sessions")
async def users_revoke(request: Request, user_id: int,
                       db: Session = Depends(get_db),
                       user=Depends(require_admin),
                       _c=Depends(verify_csrf_admin_csrf)):
    auth: AuthService = request.app.state.auth
    target = auth.get_user_by_id(db, user_id)
    if target is None:
        return _redirect("/users", err="用户不存在")
    auth.revoke_user_sessions(db, user_id)
    auth.audit(db, user.username, "user.revoke_sessions",
               target.username, "success", {})
    db.commit()
    return _redirect("/users", msg="该用户全部会话已撤销")


# ---------- 审计 ----------

@router.get("/audit")
def audit_page(request: Request, db: Session = Depends(get_db),
               user=Depends(require_admin)):
    logs = list(db.scalars(select(AuditLog)
                           .order_by(AuditLog.id.desc()).limit(200)))
    return request.app.state.templates.TemplateResponse(
        request, "audit.html", _page_ctx(request, user, logs=logs))
