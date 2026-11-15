# -*- coding: utf-8 -*-
"""CLI：migration、管理员 bootstrap、JSON 导入。

用法：
  python -m app.cli migrate
  python -m app.cli bootstrap                  # 使用 BOOTSTRAP_ADMIN_* 环境变量或交互输入
  python -m app.cli import-json --config-dir ../snowluma/config
  python -m app.cli import-json --config-dir ... --overwrite   # 覆盖已有业务配置（需确认）
"""

import argparse
import getpass
import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

# 与 run.py 一致：自动加载项目根目录 .env（在导入 settings 前执行）
load_dotenv(Path(__file__).resolve().parents[1] / ".env")

from sqlalchemy import select

from .auth.service import AuthService
from .db.engine import check_and_migrate, create_db_engine, make_session_factory
from .models.orm import AppUser, BotSettingValue, CaptchaAiProvider, CustomCommand, DualPartner
from .secrets import SecretBox
from .services.config_schema import FIELD_DEFS, ConfigError, validate_full_config
from .services.config_service import SINGLETON_ID, ConfigService
from .settings import load_settings


def _connect():
    settings = load_settings()
    engine = create_db_engine(settings)
    session_factory = make_session_factory(engine)
    return settings, engine, session_factory


def cmd_migrate(_args):
    _settings, engine, _ = _connect()
    check_and_migrate(engine)
    print("migration 完成")


def cmd_bootstrap(args):
    settings, engine, session_factory = _connect()
    check_and_migrate(engine)
    username = settings.bootstrap_admin_username or input("管理员用户名：").strip()
    password = settings.bootstrap_admin_password
    if not password:
        password = getpass.getpass("管理员临时密码（至少 8 位）：")
    if not username or not password:
        print("用户名/密码不能为空", file=sys.stderr)
        sys.exit(2)
    auth = AuthService(settings)
    with session_factory() as db:
        existing = list(db.scalars(select(AppUser).where(AppUser.role == "admin")))
        if existing and not args.force:
            print("已存在管理员账户，拒绝重复 bootstrap（使用 --force 可强制创建新管理员）",
                  file=sys.stderr)
            sys.exit(1)
        try:
            user = auth.create_user(db, username, password, "admin",
                                    must_change=True, actor="bootstrap")
            db.commit()
        except ValueError as error:
            print(f"创建失败：{error}", file=sys.stderr)
            sys.exit(2)
        print(f"管理员已创建：{user.username}（首次登录必须修改密码）")


def _is_placeholder_secret(value: str) -> bool:
    lowered = value.lower()
    return (
        not value
        or "你的" in value
        or lowered.startswith("sk-你")
        or lowered in ("change-me", "sk-xxx", "sk-yyy", "xxx")
    )


def cmd_import_json(args):
    settings, engine, session_factory = _connect()
    check_and_migrate(engine)
    config_dir = os.path.abspath(args.config_dir)
    paths = {
        "config": os.path.join(config_dir, "config.json"),
        "dual_partners": os.path.join(config_dir, "dual_partners.json"),
        "custom_commands": os.path.join(config_dir, "custom_commands.json"),
        "captcha_ai": os.path.join(config_dir, "captcha_ai.json"),
    }
    box = SecretBox(settings)
    auth = AuthService(settings)
    config_service = ConfigService(box, auth)

    loaded = {}
    for key, path in paths.items():
        if not os.path.exists(path):
            print(f"[跳过] 未找到 {path}")
            loaded[key] = None
            continue
        try:
            with open(path, encoding="utf-8") as f:
                loaded[key] = json.load(f)
        except (OSError, ValueError) as error:
            print(f"[错误] {path} 读取失败：{error}", file=sys.stderr)
            sys.exit(2)

    with session_factory() as db:
        config_service.ensure_singleton(db)
        has_values = db.query(BotSettingValue).filter_by(
            setting_id=SINGLETON_ID).count() > 0
        has_business = (
            has_values
            or db.query(DualPartner).count() > 0
            or db.query(CustomCommand).count() > 0
            or db.query(CaptchaAiProvider).count() > 0
        )
        if has_business and not args.overwrite:
            print("数据库已有业务配置，拒绝导入（需显式 --overwrite 并再次确认）",
                  file=sys.stderr)
            sys.exit(1)
        if has_business and args.overwrite and not args.yes:
            answer = input("覆盖现有业务配置？输入 yes 确认：").strip().lower()
            if answer != "yes":
                print("已取消", file=sys.stderr)
                sys.exit(1)

        stats = {"fields": 0, "dual": 0, "custom": 0, "providers": 0,
                 "skipped_secrets": 0, "invalid_items": []}

        # ---- 主配置 ----
        cfg = loaded.get("config")
        if isinstance(cfg, dict):
            values = {}
            for field in FIELD_DEFS:
                name = field["name"]
                if name not in cfg:
                    continue
                raw = cfg[name]
                if field["type"] == "secret":
                    if _is_placeholder_secret(str(raw or "")):
                        stats["skipped_secrets"] += 1
                        continue  # 占位/空 secret 不导入
                    values[name] = str(raw)
                elif raw is None or (isinstance(raw, str) and not raw.strip()):
                    # 未配置项（如模板中的 null）跳过，保留数据库默认值
                    continue
                else:
                    values[name] = raw
            try:
                validated = validate_full_config(values)
            except ConfigError as error:
                print(f"[错误] config.json 校验失败：{error}", file=sys.stderr)
                sys.exit(2)
            for name, value in validated.items():
                field = next(f for f in FIELD_DEFS if f["name"] == name)
                is_secret = field["type"] == "secret"
                if is_secret and not value:
                    continue
                config_service._upsert_value(db, name, value, is_secret=is_secret)
                stats["fields"] += 1

        # ---- 双修名单 ----
        partners = loaded.get("dual_partners")
        if isinstance(partners, list):
            items = []
            for idx, item in enumerate(partners, 1):
                if not isinstance(item, dict):
                    stats["invalid_items"].append(f"双修名单第 {idx} 项不是对象")
                    continue
                dao_id = str(item.get("id") or "").strip()
                count = item.get("count")
                if not dao_id or not isinstance(count, int) \
                        or isinstance(count, bool) or count <= 0:
                    stats["invalid_items"].append(f"双修名单第 {idx} 项缺少有效 id/count")
                    continue
                items.append({"dao_id": dao_id, "count": count})
            if items:
                config_service.save_dual_partners(db, items, "import-json")
                stats["dual"] = len(items)

        # ---- 自定义指令 ----
        commands = loaded.get("custom_commands")
        if isinstance(commands, list):
            items = []
            for idx, item in enumerate(commands, 1):
                if not isinstance(item, dict):
                    stats["invalid_items"].append(f"自定义指令第 {idx} 项不是对象")
                    continue
                try:
                    items.append({
                        "time": str(item.get("time") or "").strip(),
                        "command": str(item.get("command") or "").strip(),
                        "count": int(item.get("count", 1)),
                        "interval": int(float(item.get("interval", 0))),
                        "enabled": True,
                    })
                except (TypeError, ValueError):
                    stats["invalid_items"].append(f"自定义指令第 {idx} 项字段非法")
                    continue
            valid_items = [i for i in items if i["command"]]
            for i in items:
                if not i["command"]:
                    stats["invalid_items"].append("自定义指令存在空 command 项")
                    break
            if valid_items:
                try:
                    config_service.save_custom_commands(db, valid_items, "import-json")
                    stats["custom"] = len(valid_items)
                except ConfigError as error:
                    print(f"[错误] 自定义指令校验失败：{error}", file=sys.stderr)
                    sys.exit(2)

        # ---- 验证码 AI ----
        captcha = loaded.get("captcha_ai")
        if isinstance(captcha, dict):
            providers = []
            for idx, item in enumerate(captcha.get("providers") or [], 1):
                if not isinstance(item, dict):
                    stats["invalid_items"].append(f"验证码 AI 第 {idx} 项不是对象")
                    continue
                api_key = str(item.get("api_key") or "").strip()
                if _is_placeholder_secret(api_key):
                    stats["skipped_secrets"] += 1
                    continue
                providers.append({
                    "name": str(item.get("name") or f"AI-{idx}").strip(),
                    "api_key": api_key,
                    "base_url": str(item.get("base_url")
                                    or "https://api.siliconflow.cn/v1").strip(),
                    "model": str(item.get("model")
                                 or "Qwen/Qwen3-VL-32B-Instruct").strip(),
                    "enabled": True,
                })
            if providers:
                try:
                    config_service.save_captcha_providers(db, providers, "import-json")
                    stats["providers"] = len(providers)
                except ConfigError as error:
                    print(f"[错误] 验证码 AI 校验失败：{error}", file=sys.stderr)
                    sys.exit(2)
            try:
                config_service.save_captcha_settings(db, {
                    "enabled": True,
                    "timeout": captcha.get("timeout", 60),
                    "confidence_threshold": captcha.get("confidence_threshold", 0.80),
                    "click_action": "click_inline_keyboard_button",
                }, "import-json")
            except ConfigError as error:
                print(f"[错误] 验证码全局设置校验失败：{error}", file=sys.stderr)
                sys.exit(2)

        db.commit()

    print("=== 导入结果 ===")
    print(f"主配置字段：{stats['fields']}")
    print(f"双修名单：{stats['dual']} 项")
    print(f"自定义指令：{stats['custom']} 条")
    print(f"验证码 AI provider：{stats['providers']} 个")
    print(f"跳过占位/空 secret：{stats['skipped_secrets']} 个")
    if stats["invalid_items"]:
        print("以下项目未导入（请修正后手动处理）：")
        for item in stats["invalid_items"]:
            print(f"  - {item}")
    print("注意：导入不删除、不修改旧 JSON 文件；回滚请使用数据库备份。")


def main():
    parser = argparse.ArgumentParser(prog="app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("migrate", help="执行数据库 migration")
    p_boot = sub.add_parser("bootstrap", help="创建初始管理员")
    p_boot.add_argument("--force", action="store_true",
                        help="已存在管理员时仍允许创建")
    p_import = sub.add_parser("import-json", help="从旧版 JSON 导入配置")
    p_import.add_argument("--config-dir", required=True, help="旧版 config 目录路径")
    p_import.add_argument("--overwrite", action="store_true",
                          help="允许覆盖已有业务配置（需再次确认）")
    p_import.add_argument("--yes", action="store_true", help="跳过覆盖确认（脚本部署用）")
    args = parser.parse_args()
    {"migrate": cmd_migrate,
     "bootstrap": cmd_bootstrap,
     "import-json": cmd_import_json}[args.command](args)


if __name__ == "__main__":
    main()
