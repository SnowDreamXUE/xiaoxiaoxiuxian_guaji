# -*- coding: utf-8 -*-
"""SnowLuma 消息文本解析"""

import re
from dataclasses import dataclass
from datetime import timedelta


@dataclass
class DailyStatus:
    state: str = "未知"          # 闭关中 / 宗门闭关中 / 空闲中
    signed: bool = False
    pill_done: bool = False
    sect_left: int = 0
    bounty_left: int = 0
    realm_done: bool = False     # 探索秘境/秘域：今日已探或次数用尽
    realm_left: int = -1         # 探索秘境/秘域剩余次数（-1 未识别）
    realm_total: int = 0         # 探索秘境/秘域每日总次数
    bounty_in_progress: bool = False  # 当前正在进行悬赏令
    realm_in_progress: bool = False   # 当前正在探索秘境
    daily_complete: bool = False


@dataclass
class BountyTask:
    idx: int      # 悬赏壹=1 贰=2 叁=3
    rate: int     # 成功率 %
    reward: int   # 基础修为奖励


def get_message_text(data: dict) -> str:
    """提取 OneBot 文本、CQ 码及 SnowLuma Markdown 消息正文。"""
    message = data.get("message")

    if isinstance(message, list):
        parts = []
        for segment in message:
            if not isinstance(segment, dict):
                continue
            segment_type = segment.get("type")
            segment_data = segment.get("data") or {}
            if segment_type == "text":
                parts.append(str(segment_data.get("text", "")))
            elif segment_type == "markdown":
                parts.append(str(segment_data.get("content", "")))
        return "".join(parts).strip()

    if isinstance(message, str):
        return re.sub(r"\[CQ:[^\]]+\]", "", message).strip()

    for key in ("text", "content"):
        value = data.get(key)
        if isinstance(value, str):
            return value.strip()

    return ""


def _label_pattern(name: str) -> str:
    """匹配普通文本标签和 SnowLuma 生成的 Markdown 链接标签。"""
    return rf"(?:{re.escape(name)}|\[{re.escape(name)}\]\([^)]*\))"


def parse_daily(text: str) -> DailyStatus:
    st = DailyStatus()
    m = re.search(r"当前状态[：:]\s*(\S+)", text)
    if m:
        st.state = m.group(1).strip()

    signed_label = _label_pattern("修仙签到")
    pill_label = _label_pattern("宗门丹药领取")
    st.signed = bool(re.search(rf"✅\s*{signed_label}(?:[：:]|$)", text))
    st.pill_done = bool(re.search(rf"✅\s*{pill_label}(?:[：:]|$)", text))

    sect_label = _label_pattern("宗门任务")
    # 兼容「宗门任务：进行中，剩 3/4 次」等带状态前缀的行
    m = re.search(rf"{sect_label}[：:][^\n]*?剩\s*(\d+)\s*/\s*4", text)
    if m:
        st.sect_left = int(m.group(1))

    bounty_labels = "|".join(
        _label_pattern(name)
        for name in ("悬赏令刷新", "悬赏令结算", "悬赏令")
    )
    m = re.search(rf"(?:{bounty_labels})[：:][^\n]*?剩\s*(\d+)\s*/\s*3", text)
    if m:
        st.bounty_left = int(m.group(1))

    # 秘境/秘域次数一起计算；未完成行显示「剩 N 次」（旧格式「剩 N/M 次」），
    # 完成后显示「今日已探」。合并标签存在带空格变体（探索秘境 /探索秘域 ），
    # 也兼容单独「探索秘境」「探索秘域」标签（含 Markdown 链接形式）
    realm_combined = r"探索秘境\s*/\s*探索秘域"
    realm_labels = "|".join([
        rf"(?:{realm_combined}\s*|\[{realm_combined}\s*\]\([^)]*\))",
        _label_pattern("探索秘境"),
        _label_pattern("探索秘域"),
    ])
    st.realm_done = bool(
        re.search(rf"✅\s*(?:{realm_labels})\s*[：:]\s*今日已探", text)
    )
    m = re.search(
        rf"(?:{realm_labels})\s*[：:]\s*剩\s*(\d+)(?:\s*/\s*(\d+))?\s*次",
        text)
    if m:
        st.realm_left = int(m.group(1))
        if m.group(2):
            st.realm_total = int(m.group(2))
    if st.realm_done:
        st.realm_left = 0
    elif st.realm_left == 0:
        st.realm_done = True
    st.bounty_in_progress = st.state.startswith("悬赏令")
    st.realm_in_progress = st.state.startswith(("探索秘境", "探索秘域"))
    st.daily_complete = (
        st.signed
        and st.pill_done
        and st.sect_left == 0
        and st.bounty_left == 0
        and st.realm_done
    )
    return st


def daily_summary(st: DailyStatus) -> str:
    if st.realm_done:
        realm_part = "秘境=✅"
    elif st.realm_left >= 0:
        realm_part = (
            f"秘境剩={st.realm_left}/{st.realm_total}"
            if st.realm_total else f"秘境剩={st.realm_left}"
        )
    else:
        realm_part = "秘境=❌"
    return (
        f"状态={st.state} 签到={'✅' if st.signed else '❌'} "
        f"丹药={'✅' if st.pill_done else '❌'} "
        f"宗门任务剩={st.sect_left}/4 悬赏剩={st.bounty_left}/3 "
        f"{realm_part}"
    )


# 宗门任务类型（任务名在【】中，字段名可能为「当前任务」或「当前接取」）
TASK_TYPES = ("除魔令", "宗门密令", "九转仙丹", "坊市通告", "仗义疏财")


def parse_task_type(text: str):
    """返回任务类型名；未识别返回 None"""
    for t in TASK_TYPES:
        if f"【{t}】" in text:
            return t
    return None


def parse_bounty_list(text: str):
    """解析「🌠·天机悬赏令🌠」任务列表 → [BountyTask]"""
    tasks = []
    marker = (
        r"(?:悬赏(?P<plain>[壹贰叁])|"
        r"\[悬赏(?P<link>[壹贰叁])\]\([^)]*\))"
        r"\s*[·•・]"
    )
    marks = list(re.finditer(marker, text))
    num_map = {"壹": 1, "贰": 2, "叁": 3}
    for i, m in enumerate(marks):
        seg = text[m.end(): marks[i + 1].start() if i + 1 < len(marks) else len(text)]
        r_rate = re.search(r"成功率[：:]\s*(\d+)\s*%", seg)
        r_reward = re.search(r"基础奖励[：:]?\s*(\d+)\s*修为", seg)
        if r_rate and r_reward:
            numeral = m.group("plain") or m.group("link")
            tasks.append(
                BountyTask(num_map[numeral], int(r_rate.group(1)), int(r_reward.group(1)))
            )
    return tasks


def parse_minutes(text: str):
    """解析任务回复中的预计耗时，兼容「预计时间」和「预计耗时」。"""
    m = re.search(r"预计(?:时间|耗时)[：:]\s*(\d+(?:\.\d+)?)\s*分钟", text)
    return float(m.group(1)) if m else None


def parse_realm_entry(text: str):
    """解析「探索秘境」进入回复 → (是否进入, 秘境名, 探索分钟数)

    标题与时长标签持续变化（秘境昭告/通告/诏令/启程/妖域通牒；
    探索时长/勘历天时/蚀时探索/妖时流转…），因此按固定结构识别：
    进入行「道友已…：<地点>」判定进入成功；时长行「⏳ …：N分钟」
    尽力解析，未识别到时返回 None，由调用方使用默认时长。
    """
    realm_name = None
    m = re.search(r"道友已[^\n：:]*[：:]\s*(\S+)", text)
    if m:
        realm_name = m.group(1)
    m = re.search(r"⏳[^\n：:]*[：:]\s*(\d+(?:\.\d+)?)\s*分钟", text)
    minutes = float(m.group(1)) if m else None
    return realm_name is not None, realm_name, minutes


def parse_secret_domain_entry(text: str):
    """解析「秘域出发」进入回复 → (是否进入, 域名, 探索分钟数)

    进入行「道友已入【东玄域】」判定进入成功；
    时长行「约 66 分钟后可发『秘域结算』」尽力解析，未识别时返回 None。
    """
    m = re.search(r"道友已入【(.*?)】", text)
    if not m:
        return False, None, None
    domain_name = m.group(1)
    m = re.search(r"约\s*(\d+(?:\.\d+)?)\s*分钟", text)
    minutes = float(m.group(1)) if m else None
    return True, domain_name, minutes


def parse_cooldown_seconds(text: str):
    """「时间还没到，还有 58 秒」→ 58"""
    m = re.search(r"还有\s*(\d+)\s*秒", text)
    return int(m.group(1)) if m else 60


def _parse_cooldown_line(text: str, name: str):
    """解析日常清单中冷却类任务行 → ("ready"|"cooldown"|None, timedelta|None)
    格式示例：
      ✅ 游历感悟：可外出游历
      ⏳ 游历感悟：约 46小时23分后可游历
      ⏳ 灵田收取：成长中，还需 24.0 小时
    """
    label = rf"(?:{re.escape(name)}|\[{re.escape(name)}\]\([^)]*\))"
    m = re.search(rf"[✅⏳❌]\s*{label}[：:][^\n]*", text)
    if not m:
        return None, None
    line = m.group(0)
    if name == "游历感悟" and "可外出游历" in line:
        return "ready", None
    if name in ("灵田收取",) and ("成长中" not in line and "还需" not in line):
        return "ready", None
    h = re.search(r"(\d+(?:\.\d+)?)\s*小时", line)
    mi = re.search(r"(\d+)\s*分", line)
    if h or mi:
        td = timedelta(
            hours=float(h.group(1)) if h else 0,
            minutes=int(mi.group(1)) if mi else 0,
        )
        return "cooldown", td
    return None, None


def parse_youlai(text: str):
    """游历感悟行 → ("ready"|"cooldown"|None, timedelta|None)"""
    return _parse_cooldown_line(text, "游历感悟")


def parse_beichuangong(text: str):
    """被传功行（拜师后替代游历感悟）→ ("ready"|"cooldown"|None, timedelta|None)
    格式示例：
      ⏳ 被传功：22小时7分 后可再被传功
      ⏳ 被传功 ：44小时58分42秒 后可再被传功
    行存在但没有剩余时间时视为可被传功。
    """
    m = re.search(r"[✅⏳❌]\s*被传功\s*[：:][^\n]*", text)
    if not m:
        return None, None
    line = m.group(0)
    h = re.search(r"(\d+(?:\.\d+)?)\s*小时", line)
    mi = re.search(r"(\d+)\s*分", line)
    if h or mi:
        td = timedelta(
            hours=float(h.group(1)) if h else 0,
            minutes=int(mi.group(1)) if mi else 0,
        )
        return "cooldown", td
    return "ready", None


def parse_farm(text: str):
    """灵田收取行 → ("ready"|"cooldown"|None, timedelta|None)"""
    return _parse_cooldown_line(text, "灵田收取")


# 物品名中可能夹带零宽字符（如 五火‌七禽扇），清理后作为状态键与显示
_ZERO_WIDTH = "\u200b\u200c\u200d\ufeff"


def _parse_market_name(value: str) -> str:
    """提取坊市 Markdown 链接标题；旧格式没有链接时保留原文本。"""
    m = re.search(r"\[([^\]]+)\]\([^)]*\)", value)
    name = m.group(1) if m else value
    return name.translate(str.maketrans("", "", _ZERO_WIDTH)).strip()


def parse_herb_backpack(text: str):
    """解析「药材背包」回复的当前页药材 → [(名称, 数量)]

    行格式：玉髓芝 - 数量：1 炼金 | 坊市数据 | 快速上架
    名称可能为 Markdown 链接（复用坊市名称清洗）；
    仅解析带「数量：N」的药材行，品阶表头与分页行自然跳过。
    """
    result = []
    for line in text.splitlines():
        m = re.match(r"^\s*(.+?)\s*-\s*数量[：:]\s*(\d+)", line.strip())
        if not m:
            continue
        name = _parse_market_name(m.group(1))
        if name:
            result.append((name, int(m.group(2))))
    return result


def parse_market_favorites(text: str):
    """解析「坊市查看装备/技能」回复中的收藏物品（⭐ 置顶行）→ [(名称, 有货, 价格)]
    有货行：⭐价格:600万 无上仙器 防具 [苦难行衣](...)
    无货行：⭐无货 无上仙器 防具 [苦难行衣](...)
    无 ⭐ 前缀的普通 listing 行忽略
    """
    result = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("⭐"):
            continue

        name = price = None
        m = re.match(r"⭐\s*价格[：:]\s*(\S+)\s+(\S+)\s+(.*)$", line)
        if m:
            price = m.group(1)
            name = m.group(3)
        else:
            m = re.match(r"⭐\s*无货\s+(\S+)\s+(.*)$", line)
            if m:
                name = m.group(2)

        if name is None:
            continue

        name = _parse_market_name(name)
        if name:
            result.append((name, price is not None, price))
    return result

