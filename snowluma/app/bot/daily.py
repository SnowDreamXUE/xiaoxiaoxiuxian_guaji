# -*- coding: utf-8 -*-
"""主流程：每日流程与晚间查漏。"""

import logging
from ..parsers import (
    DailyStatus,
    daily_summary,
    parse_daily,
)

logger = logging.getLogger("snowluma")


class DailyMixin:
    async def nightly_check(self):
        """每晚 22:00 查询日常，发现遗漏则立即补做；全部完成则群内提示"""
        async with self.op_lock:
            logger.info("========== 晚间查漏开始 ==========")
            r = await self.cmd("日常")
            st = parse_daily(r)
            logger.info("晚间状态：%s", daily_summary(st))
            if st.bounty_in_progress:
                st = parse_daily(await self._resume_active_bounty())
                await self._restore_default_state_if_complete("悬赏令", st)
                return
            if st.realm_in_progress:
                st = parse_daily(await self._resume_active_secret_realm())
                await self._restore_default_state_if_complete("秘境", st)
                return
            four_done = (st.signed and st.pill_done
                         and st.sect_left == 0 and st.bounty_left == 0)
            if four_done and st.realm_done:
                logger.info("晚间查漏：无遗漏")
                await self.client.send_group("今日日常任务已全部完成")
                return
            if not four_done:
                logger.warning("晚间查漏：四项日常有遗漏，补做中…")
                await self._run_daily_flow()
                return
            if not st.realm_done and self._realm_type() in ("秘境", "秘域"):
                logger.warning("晚间查漏：探索未完成，补做中…")
                await self._explore_by_type(st)

    async def daily(self) -> DailyStatus:
        """查询一次日常状态。"""
        return parse_daily(await self.cmd("日常"))

    async def run_daily(self):
        async with self.op_lock:
            await self._run_daily_flow()

    async def _run_daily_flow(self):
        logger.info("========== 每日流程开始 ==========")
        r = await self.cmd("日常")
        daily_text = r
        st = parse_daily(r)
        logger.info("当前状态：%s", daily_summary(st))
        original_state = st.state

        # 重启恢复：进行中的悬赏令/秘境优先等待结束并结算，不能重新接取或探索；
        # 结算改变任务状态，重新查询后继续执行剩余流程（剩余悬赏、冷却任务与收尾）
        if st.bounty_in_progress:
            daily_text = await self._resume_active_bounty()
            st = parse_daily(daily_text)
            original_state = f'{str(self.cfg.get("default_state") or "闭关")}中'
        elif st.realm_in_progress:
            daily_text = await self._resume_active_secret_realm()
            st = parse_daily(daily_text)
            original_state = f'{str(self.cfg.get("default_state") or "闭关")}中'

        # 四项日常均已完成：群内提示后仅处理冷却类任务（游历/灵田）
        if st.signed and st.pill_done and st.sect_left == 0 and st.bounty_left == 0:
            logger.info("四项日常均已完成，无需执行")
            await self.client.send_group("当前日常任务均已完成")
            await self.handle_cooldown_tasks(daily_text)
            await self._maybe_explore_secret_realm(st, original_state)
            await self._restore_default_state_if_complete("每日流程", st)
            return

        # 1. 修仙签到
        if not st.signed:
            r = await self.cmd("修仙签到")
            if "签到成功" in r or "今日已签" in r:
                logger.info("修仙签到 ✔")
            else:
                logger.warning("签到返回异常：%s", r[:100])
        else:
            logger.info("修仙签到：已完成，跳过")

        # 2. 宗门丹药领取
        if not st.pill_done:
            # 此指令的回复有时不 @ 触发者；不接收无定向消息，以免把群友的
            # 回执混入当前流程，统一由收尾的「日常」查询确认领取结果。
            await self.client.send_group("宗门丹药领取")
            logger.info("宗门丹药领取已发送，等待收尾日常复核确认")
        else:
            logger.info("宗门丹药领取：已完成，跳过")

        # 3. 宗门任务
        if st.sect_left > 0:
            await self.do_sect_tasks(st)
        else:
            logger.info("宗门任务：已完成，跳过")

        # 4. 悬赏令
        if st.bounty_left > 0:
            await self.do_bounties(st)
        else:
            logger.info("悬赏令：已完成，跳过")

        # 5. 冷却类：游历感悟 + 灵田收取
        await self.handle_cooldown_tasks(daily_text)

        # 收尾：复核 + 恢复原闭关状态
        r = await self.cmd("日常")
        st2 = parse_daily(r)
        logger.info("复核：%s", daily_summary(st2))
        # 启动/日常流程检测到秘境/秘域还有剩余次数时直接补做探索，
        # 以清单显示的次数为准，不再限制在 12:31 刷新时间之后
        need_realm = (
            self._realm_type() in ("秘境", "秘域")
            and not st2.realm_done
            and st2.realm_left > 0
        )
        if need_realm:
            await self._explore_by_type(st2, original_state)
        elif st2.state == "空闲中":
            if original_state == "宗门闭关中":
                await self.cmd("宗门闭关")
            else:
                await self.cmd("闭关")
            logger.info("已恢复闭关状态：%s", "宗门闭关" if original_state == "宗门闭关中" else "闭关")
        if st2.signed and st2.pill_done and st2.sect_left == 0 and st2.bounty_left == 0:
            logger.info("========== 今日任务全部完成 ==========")
        else:
            logger.warning("复核存在未完成项，请人工检查：%s", daily_summary(st2))
