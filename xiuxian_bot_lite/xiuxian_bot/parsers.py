"""小小回复文本解析，只包含四项日常所需字段。"""

import re
from dataclasses import dataclass


@dataclass
class DailyStatus:
    state: str = "未知"
    signed: bool = False
    pill_done: bool = False
    sect_left: int = 0
    bounty_left: int = 0
    bounty_in_progress: bool = False


@dataclass
class BountyTask:
    idx: int
    rate: int
    reward: int


def parse_daily(text: str) -> DailyStatus:
    status = DailyStatus()
    state = re.search(r"当前状态[：:]\s*(\S+)", text)
    if state:
        status.state = state.group(1).strip()
    status.signed = "✅ 修仙签到" in text
    status.pill_done = "✅ 宗门丹药领取" in text
    sect = re.search(r"宗门任务[：:]\s*剩\s*(\d+)\s*/\s*4", text)
    bounty = re.search(r"悬赏令(?:刷新|结算)[：:]\s*剩\s*(\d+)\s*/\s*3", text)
    if sect:
        status.sect_left = int(sect.group(1))
    if bounty:
        status.bounty_left = int(bounty.group(1))
    status.bounty_in_progress = status.state.startswith("悬赏令")
    return status


def daily_summary(status: DailyStatus) -> str:
    return (
        f"状态={status.state} 签到={'✅' if status.signed else '❌'} "
        f"丹药={'✅' if status.pill_done else '❌'} "
        f"宗门任务剩={status.sect_left}/4 悬赏剩={status.bounty_left}/3"
    )


TASK_TYPES = ("除魔令", "宗门密令", "九转仙丹", "坊市通告", "仗义疏财")


def parse_task_type(text: str):
    for task_type in TASK_TYPES:
        if f"【{task_type}】" in text:
            return task_type
    return None


def parse_bounty_list(text: str):
    tasks = []
    marks = list(re.finditer(r"悬赏([壹贰叁])[·•・]", text))
    number_map = {"壹": 1, "贰": 2, "叁": 3}
    for index, mark in enumerate(marks):
        end = marks[index + 1].start() if index + 1 < len(marks) else len(text)
        segment = text[mark.end():end]
        rate = re.search(r"成功率[：:]\s*(\d+)\s*%", segment)
        reward = re.search(r"基础奖励\s*(\d+)\s*修为", segment)
        if rate and reward:
            tasks.append(BountyTask(number_map[mark.group(1)], int(rate.group(1)), int(reward.group(1))))
    return tasks


def parse_minutes(text: str):
    match = re.search(r"预计时间[：:]\s*(\d+(?:\.\d+)?)\s*分钟", text)
    return float(match.group(1)) if match else None


def parse_cooldown_seconds(text: str):
    match = re.search(r"还有\s*(\d+)\s*秒", text)
    return int(match.group(1)) if match else 60

