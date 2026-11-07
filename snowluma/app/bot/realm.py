# -*- coding: utf-8 -*-
"""秘境/秘域探索：进入判定、等待结束提醒、结算与重启恢复。"""

import asyncio
import logging
import re
from ..parsers import (
    DailyStatus,
    daily_summary,
    get_message_text,
    parse_daily,
    parse_realm_entry,
    parse_secret_domain_entry,
)
from .messaging import CAPTCHA_BLOCK_SECONDS

# 重启后恢复进行中的秘境时，结束通知可能在脚本离线期间丢失；超时后尝试直接结算
REALM_RESUME_TIMEOUT = 4 * 60 * 60
# 秘域选区：按钮点击间隔、路线确认等待、验证码后重开重试次数
DOMAIN_CLICK_INTERVAL = 3.0
DOMAIN_CONFIRM_TIMEOUT = 60.0
DOMAIN_STAGE_ATTEMPTS = 3
# 秘域出发回复未解析到时长时的默认等待（分钟）
DOMAIN_DEFAULT_MINUTES = 120.0
DOMAIN_PREFERRED_PILLS = ["天命血凝丹"]
# 秘域选区：最多选 3 处地区，其中高危地区最多 1 处
DOMAIN_ZONE_LIMIT = 3
DOMAIN_MAX_HIGH_ZONES = 1

# 各秘域隐藏路线（低危/中危/高危各一处），来自 doc/小小修仙秘域地图信息.md
DOMAIN_HIDDEN_ROUTES = {
    "西玄域": ("望霞口", "落霞坪", "断云崖"),
    "东玄域": ("断碑林", "剑冢", "剑心台"),
    "乱魔海": ("旧灯塔", "沉舟渊", "鲸落场"),
    "妖域": ("兽径口", "妖王遗窟", "妖骨冢"),
    "幻雾林": ("迷踪径", "幻心塘", "失名林"),
    "狐鸣山": ("听鸣亭", "九尾祠", "噬心殿"),
    "云梦泽": ("拾梦汀", "龙眠洲", "万梦渊"),
    "乱星原": ("拾星滩", "陨星坑", "坠仙台"),
    "黑水湖": ("静水湾", "玄冥井", "万沉渊"),
    "幽都": ("忘川渡口", "黄泉路", "幽都城心"),
}

logger = logging.getLogger("snowluma")


class RealmMixin:
    def _realm_type(self) -> str:
        """配置的自动探索类型：秘境 / 秘域 / 空字符串（不自动探索）。"""
        return str(self.cfg.get("realm_type") or "").strip()

    async def _explore_by_type(
            self, status: DailyStatus = None, original_state: str = None):
        """按 realm_type 分发探索流程。"""
        if self._secret_realm_active:
            logger.info("已有探索流程进行中，跳过本次分发")
            return
        self._secret_realm_active = True
        try:
            if self._realm_type() == "秘域":
                await self._explore_secret_domain(status, original_state)
            else:
                await self._explore_secret_realm(status, original_state)
        finally:
            self._secret_realm_active = False

    async def _maybe_explore_secret_realm(
            self, st: DailyStatus, original_state: str):
        """根据已有日常结果，检测到秘境/秘域还有剩余次数时立即补做探索。"""
        if st.realm_done or st.realm_left <= 0:
            return
        realm_type = self._realm_type()
        if realm_type not in ("秘境", "秘域"):
            logger.info(
                "今日探索未完成，realm_type=%s，跳过自动补做",
                realm_type or "未配置")
            return
        logger.warning("今日%s剩 %d 次，立即补做", realm_type, st.realm_left)
        await self._explore_by_type(st, original_state)

    async def explore_secret_realm(self):
        """秘境/秘域探索入口（12:31 定时）：按 realm_type 分发，null 时跳过。"""
        realm_type = self._realm_type()
        if not realm_type:
            logger.info("realm_type 未配置，跳过自动探索")
            return
        async with self.op_lock:
            if self._secret_realm_active:
                logger.info("已有探索流程进行中，跳过本次定时探索")
                return
            r = await self.cmd("日常")
            st = parse_daily(r)
            if st.bounty_in_progress:
                # 悬赏进行中：先恢复结算，再按最新状态判断探索
                st = parse_daily(await self._resume_active_bounty())
            if st.realm_in_progress:
                await self._resume_active_secret_realm()
            elif st.realm_done:
                logger.info("今日秘境/秘域已探索，跳过重复探索")
            else:
                await self._explore_by_type(st)

    async def _explore_secret_realm(
            self, status: DailyStatus = None, original_state: str = None):
        """秘境探索：进入和结算需持有 op_lock，等待结束提醒时临时释放。"""
        if self._realm_type() != "秘境":
            logger.info(
                "realm_type=%s，跳过秘境探索", self._realm_type() or "未配置")
            return
        logger.info("========== 秘境探索开始 ==========")
        # 前置：秘境探索需处于非闭关状态，记录原状态用于事后恢复
        if status is None:
            r = await self.cmd("日常")
            status = parse_daily(r)
        if original_state is None:
            original_state = status.state
        if status.state == "闭关中":
            await self.cmd("出关")
        elif status.state == "宗门闭关中":
            await self.cmd("宗门出关")
        self._drain_queue(self.realm_done_q)
        r = await self.cmd("探索秘境")
        # 标题持续变化（昭告/通告/诏令/启程/妖域通牒…），按「道友已…：地点」结构判定进入
        entered, realm_name, minutes = parse_realm_entry(r)
        if not entered:
            logger.warning("未能进入秘境（可能今日已探索）：%s", r[:100])
            await self._restore_seclusion(original_state)
            return
        if minutes is None:
            minutes = 120.0
        logger.info("已踏入秘境【%s】，探索时长 %.1f 分钟，等待结束提醒",
                    realm_name or "未知", minutes)
        try:
            await self.wait_task_completion(
                self.realm_done_q, timeout=minutes * 60 + 300)
        except asyncio.TimeoutError:
            logger.warning("超时未收到秘境结束提醒，尝试直接结算")
        r = await self.cmd("秘境结算")
        logger.info("秘境结算：%s", r[:100])
        await self._restore_seclusion(original_state)

    # ---------- 秘域探索：按钮点击选区 ----------

    @staticmethod
    def _flat_buttons(raw: dict):
        """提取消息 inline_keyboard 的全部按钮（展平，保留 id/label/data）。"""
        for segment in raw.get("message") or []:
            if not isinstance(segment, dict):
                continue
            if segment.get("type") != "inline_keyboard":
                continue
            rows = (segment.get("data") or {}).get("rows") or []
            return [
                button
                for row in rows
                if isinstance(row, dict)
                for button in (row.get("buttons") or [])
                if isinstance(button, dict)
            ]
        return []

    @staticmethod
    def _parse_domain_name(raw: dict) -> str:
        """从面板消息提取域名：「【秘域探险 · 妖域】」→ 妖域。"""
        m = re.search(r"【秘域探险\s*·\s*(.*?)】", get_message_text(raw))
        return m.group(1).strip() if m else ""

    def _match_hidden_route(self, raw: dict, zones):
        """面板现世地区完整包含当前域隐藏路线的 3 处地点时返回对应按钮。

        按钮按「难度前缀 + 地点名前缀」匹配（如「高·断云崖」匹配隐藏
        路线的「断云」，兼容地图文档中的简写）；三处未全部现世返回 None。
        """
        route = DOMAIN_HIDDEN_ROUTES.get(self._parse_domain_name(raw))
        if not route:
            return None
        picked = []
        for grade, name in zip("低中高", route):
            for zone in zones:
                label = str(zone.get("label") or "")
                place = label.split("·", 1)[-1]
                if label.startswith(grade) and place.startswith(name):
                    picked.append(zone)
                    break
            else:
                return None
        return picked

    @staticmethod
    def _zone_grade(button: dict) -> str:
        """按标签前缀分类：低·/中·/高· 为可选地区，禁... 为禁区，其他不可选。"""
        label = str(button.get("label") or "").strip()
        for grade in ("低", "中", "高"):
            if label.startswith(f"{grade}·"):
                return grade
        if label.startswith("禁"):
            return "禁"
        return ""

    def _pick_zone_buttons(self, raw: dict, buttons):
        """分类选取现世地区：禁区不选、高危最多 1 个、优先中危再低危，最多 3 个。

        面板完整现世隐藏路线时优先采用隐藏路线，但仍按同一套分类与
        高危上限校验；否则按低/中/高分类补足名额，输出保持面板顺序。
        """
        entries = []
        for index, button in enumerate(buttons):
            grade = self._zone_grade(button)
            if grade:
                entries.append((index, button, grade))
        zones = [button for _, button, grade in entries if grade != "禁"]
        hidden = self._match_hidden_route(raw, zones)
        if hidden:
            hidden_ids = {id(button) for button in hidden}
            picked = [
                entry for entry in entries
                if id(entry[1]) in hidden_ids and entry[2] != "禁"
            ]
            if (len(picked) == DOMAIN_ZONE_LIMIT
                    and sum(1 for entry in picked if entry[2] == "高")
                    <= DOMAIN_MAX_HIGH_ZONES):
                return [entry[1] for entry in picked], True
        selected = [
            entry for entry in entries if entry[2] == "高"
        ][-DOMAIN_MAX_HIGH_ZONES:]
        for grade in ("中", "低"):
            remaining = DOMAIN_ZONE_LIMIT - len(selected)
            if remaining <= 0:
                break
            selected += [
                entry for entry in entries if entry[2] == grade
            ][-remaining:]
        selected.sort(key=lambda entry: entry[0])
        return [entry[1] for entry in selected], False

    @staticmethod
    def _pick_pill_buttons(buttons):
        """按内置偏好选择丹药；偏好无效时默认取最后 3 个。"""
        pills = [
            b for b in buttons
            if str(b.get("label") or "").endswith("丹")
        ]
        if DOMAIN_PREFERRED_PILLS:
            pill_by_label = {str(button.get("label") or ""): button
                             for button in pills}
            if all(name in pill_by_label for name in DOMAIN_PREFERRED_PILLS):
                return [pill_by_label[name] for name in DOMAIN_PREFERRED_PILLS]
        return pills[-3:]

    async def _click_inline_button(self, raw: dict, button: dict):
        """点击小小消息 inline_keyboard 上的按钮（复用验证码的点击通道）。"""
        keyboard = {}
        for segment in raw.get("message") or []:
            if (isinstance(segment, dict)
                    and segment.get("type") == "inline_keyboard"):
                keyboard = segment.get("data") or {}
                break
        params = {
            "group_id": raw.get("group_id"),
            "bot_appid": keyboard.get("bot_appid"),
            "msg_seq": raw.get("message_seq"),
            "button_id": str(button.get("id")),
            "callback_data": str(button.get("data") or ""),
        }
        action = str(
            self.cfg.get("captcha_click_action")
            or "click_inline_keyboard_button"
        ).strip()
        await self.client.call_api(
            action, params, timeout=float(self.cfg.get("api_timeout", 15)))

    async def _wait_captcha_cleared_for_domain(self):
        """选区期间触发验证码：等待验证通过（AI 或人工），最长 10 分钟。"""
        logger.warning("秘域选区期间触发验证码，等待验证通过后重开选择面板")
        await asyncio.wait_for(
            self._captcha_cleared.wait(), CAPTCHA_BLOCK_SECONDS)

    async def _click_stage_buttons(self, raw: dict, buttons) -> bool:
        """依次点击阶段按钮；任一环节触发验证码则等待通过并返回 False。"""
        for button in buttons:
            if not self._captcha_cleared.is_set():
                await self._wait_captcha_cleared_for_domain()
                return False
            await self._click_inline_button(raw, button)
            await asyncio.sleep(DOMAIN_CLICK_INTERVAL)
            if not self._captcha_cleared.is_set():
                await self._wait_captcha_cleared_for_domain()
                return False
        return True

    async def _domain_wait_confirm(self, future: asyncio.Future):
        """等待地区选区完成后的路线确认（含备药按钮），最多 3 条消息。

        future 为点击前预挂的等待：确认可能在最后一次点击后的间隔
        等待期间就已到达并被捕获，也可能需要继续等待后续消息。
        """
        try:
            for _ in range(3):
                if future is None:
                    future = self._arm_raw_reply()
                raw = await asyncio.wait_for(future, DOMAIN_CONFIRM_TIMEOUT)
                self._disarm_raw_reply(future)
                future = None
                if self._pick_pill_buttons(self._flat_buttons(raw)):
                    return raw
                logger.info("选区后收到非路线确认消息，继续等待")
        except asyncio.TimeoutError:
            pass
        finally:
            if future is not None:
                self._disarm_raw_reply(future)
        return None

    async def _domain_zone_stage(self, raw: dict):
        """地区选区：按分类规则点击地区并等待路线确认，返回确认消息原始事件。

        验证码触发或确认超时后发送「秘域重选地区」重新开始本阶段。
        """
        for attempt in range(1, DOMAIN_STAGE_ATTEMPTS + 1):
            zones, is_hidden = self._pick_zone_buttons(
                raw, self._flat_buttons(raw))
            if not zones:
                logger.error("秘域地区面板未解析到地区按钮，放弃选区")
                return None
            route_name = "隐藏路线" if is_hidden else "分类选取"
            logger.info(
                "秘域选区（第 %d 次尝试，%s）：%s",
                attempt, route_name, "、".join(str(b.get("label")) for b in zones))
            # 点击前预挂等待：最后一次点击后路线确认可能立即到达，
            # 若等 wait_raw_reply 挂起才等待会错过（进入文本队列丢失按钮）
            future = self._arm_raw_reply()
            if await self._click_stage_buttons(raw, zones):
                confirm = await self._domain_wait_confirm(future)
                future = None
                if confirm is not None:
                    return confirm
                logger.warning("地区选区后未收到路线确认（第 %d 次尝试）", attempt)
            else:
                # 验证码中断：遗弃预挂的等待
                self._disarm_raw_reply(future)
            # 验证码已通过或确认超时：重开地区面板重新选区
            raw = await self.cmd_raw("秘域重选地区")
        return None

    async def _domain_pill_stage(self, raw: dict) -> bool:
        """备药选区：点击偏好丹药，偏好无效时点击最后 3 颗。

        验证码触发后发送「秘域重选丹药」重新开始本阶段。
        """
        for attempt in range(1, DOMAIN_STAGE_ATTEMPTS + 1):
            pills = self._pick_pill_buttons(self._flat_buttons(raw))
            if not pills:
                logger.error("秘域备药面板未解析到丹药按钮，放弃备药")
                return False
            logger.info(
                "秘域备药（第 %d 次尝试）：%s",
                attempt, "、".join(str(b.get("label")) for b in pills))
            if await self._click_stage_buttons(raw, pills):
                return True
            # 验证码已通过：重开备药面板重新选药
            raw = await self.cmd_raw("秘域重选丹药")
        return False

    async def _explore_secret_domain(
            self, status: DailyStatus = None, original_state: str = None,
            initial_raw: dict = None):
        """秘域探索：选区/备药用按钮点击，出发与结算用文本指令。

        initial_raw 为已接管的小小地图面板，传入时跳过「探索秘域」发送。
        """
        logger.info("========== 秘域探索开始 ==========")
        # 前置：探索需处于非闭关状态，记录原状态用于事后恢复
        if status is None:
            status = parse_daily(await self.cmd("日常"))
        if original_state is None:
            original_state = status.state
        if initial_raw is not None and status.realm_in_progress:
            logger.warning("接管面板时秘域已在探索中，放弃本次接管")
            return False
        if status.state == "闭关中":
            await self.cmd("出关")
        elif status.state == "宗门闭关中":
            await self.cmd("宗门出关")
        self._drain_queue(self.realm_done_q)
        try:
            # 1. 打开秘域地图（现世地区按钮）；接管时直接复用面板
            raw = initial_raw if initial_raw is not None else await self.cmd_raw(
                "探索秘域")
            # 2. 地区选区 → 等待路线确认（备药按钮）
            raw = await self._domain_zone_stage(raw)
            if raw is None:
                raise TimeoutError("秘域地区选区未完成")
            # 3. 备药选区
            if not await self._domain_pill_stage(raw):
                raise TimeoutError("秘域备药选区未完成")
            # 4. 文本出发（与手动流程一致）
            r = await self.cmd("秘域出发")
        except (TimeoutError, asyncio.TimeoutError) as error:
            logger.error("秘域探索中止：%s", error)
            await self._restore_seclusion(original_state)
            return False
        # 5. 解析进入与探索时长
        entered, domain_name, minutes = parse_secret_domain_entry(r)
        if not entered:
            logger.warning("未能进入秘域（可能今日已探索）：%s", r[:100])
            await self._restore_seclusion(original_state)
            return False
        if minutes is None:
            minutes = DOMAIN_DEFAULT_MINUTES
        logger.info("已踏入秘域【%s】，探索时长 %.1f 分钟，等待结束提醒",
                    domain_name, minutes)
        # 6. 等待结束提醒（等待期间释放操作锁，供灵田/坊市等任务执行）
        try:
            await self.wait_task_completion(
                self.realm_done_q, timeout=minutes * 60 + 300)
        except asyncio.TimeoutError:
            logger.warning("超时未收到秘域结束提醒，尝试直接结算")
        # 7. 结算并记录所获
        r = await self.cmd("秘域结算")
        m = re.search(r"获灵石\s*(\d+)\s*枚、修为\s*(\d+)\s*点", r)
        if m:
            logger.info("秘域结算完成 ✔ 获灵石 %s 枚、修为 %s 点",
                        m.group(1), m.group(2))
        else:
            logger.info("秘域结算：%s", r[:100])
        await self._restore_seclusion(original_state)
        return True

    async def _run_takeover_domain(self, panel: dict):
        """使用小小返回的地图面板接管秘域流程；active 已由消息层占位。"""
        try:
            async with self.op_lock:
                if not self._secret_realm_active:
                    return
                ok = await self._explore_secret_domain(initial_raw=panel)
            if not ok:
                self._domain_notice("秘域接管失败，请稍后重试")
        except asyncio.CancelledError:
            raise
        except Exception as error:
            logger.exception("秘域接管流程异常：%s", error)
            self._domain_notice("秘域接管失败，请稍后重试")
        finally:
            self._secret_realm_active = False

    async def _resume_active_secret_realm(self):
        """重启恢复进行中的秘境/秘域：等待结束通知后结算，返回结算后的日常回复。"""
        if self._secret_realm_active:
            logger.info("已有探索流程进行中，跳过重启恢复")
            return await self.cmd("日常")
        self._secret_realm_active = True
        try:
            return await self._resume_active_secret_realm_locked()
        finally:
            self._secret_realm_active = False

    async def _resume_active_secret_realm_locked(self):
        """重启恢复的实际流程；调用方负责占位 active 并在 finally 清理。"""
        realm_type = self._realm_type()
        if realm_type not in ("秘境", "秘域"):
            logger.warning(
                "检测到探索进行中但 realm_type=%s，跳过自动恢复，请手动结算",
                realm_type or "未配置")
            return await self.cmd("日常")
        settle_command = "秘域结算" if realm_type == "秘域" else "秘境结算"
        logger.warning("检测到%s探索进行中，恢复等待结束通知", realm_type)
        try:
            await self.wait_task_completion(
                self.realm_done_q, timeout=REALM_RESUME_TIMEOUT)
        except asyncio.TimeoutError:
            logger.warning("恢复探索等待超时，尝试直接结算")
        r = await self.cmd(settle_command)
        logger.info("重启恢复%s结算：%s", realm_type, r[:100])
        r = await self.cmd("日常")
        logger.info("%s结算后复核：%s",
                    realm_type, daily_summary(parse_daily(r)))
        return r

    async def _restore_seclusion(self, original_state: str):
        """按原状态恢复闭关"""
        if original_state == "闭关中":
            await self.cmd("闭关")
            logger.info("已恢复闭关")
        elif original_state == "宗门闭关中":
            await self.cmd("宗门闭关")
            logger.info("已恢复宗门闭关")
