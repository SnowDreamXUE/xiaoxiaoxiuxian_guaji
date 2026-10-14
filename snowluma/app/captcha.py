# -*- coding: utf-8 -*-
"""表情验证码解析、视觉识别和 SnowLuma 点击参数构造。"""

import json
import logging
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

try:
    from openai import OpenAI
except ImportError:  # 允许未安装 SDK 时继续走人工兜底流程
    OpenAI = None

logger = logging.getLogger("snowluma")


class CaptchaError(RuntimeError):
    """验证码无法被安全识别或提交。"""


def _positive_int(value, field: str) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError) as error:
        raise CaptchaError(f"验证码字段 {field} 无效") from error
    if number <= 0:
        raise CaptchaError(f"验证码字段 {field} 必须为正整数")
    return number


def extract_challenge(event: dict) -> dict:
    """从 SnowLuma 原始群消息中提取图片、题目和按钮。

    验证码必须保留原始 ``inline_keyboard`` 数据，因为点击 action 需要
    ``bot_appid``、``msg_seq``、按钮 id 和按钮 callback_data。
    """
    if not isinstance(event, dict):
        raise CaptchaError("验证码原始消息不是对象")

    message = event.get("message")
    if not isinstance(message, list):
        raise CaptchaError("验证码消息缺少 message segments")

    markdown = None
    keyboard = None
    for segment in message:
        if not isinstance(segment, dict):
            continue
        data = segment.get("data") or {}
        if segment.get("type") == "markdown":
            markdown = str(data.get("content") or "")
        elif segment.get("type") == "inline_keyboard":
            keyboard = data

    if not markdown:
        raise CaptchaError("验证码消息缺少 markdown 内容")
    if not isinstance(keyboard, dict):
        raise CaptchaError("验证码消息缺少 inline_keyboard")

    image_match = re.search(
        r"!\[[^]]*\]\((https?://[^)\s]+)\)", markdown
    )
    target_match = re.search(
        r"请点击图中第\s*(\d+)\s*个表情", markdown
    )
    if not image_match:
        raise CaptchaError("验证码消息缺少图片 URL")
    if not target_match:
        raise CaptchaError("验证码消息缺少目标序号")

    buttons = []
    for row in keyboard.get("rows") or []:
        if not isinstance(row, dict):
            continue
        for button in row.get("buttons") or []:
            if not isinstance(button, dict):
                continue
            button_id = button.get("id")
            label = button.get("label")
            callback_data = button.get("data")
            if button_id is None or label is None:
                continue
            buttons.append({
                "button_id": str(button_id),
                "label": str(label),
                "callback_data": str(callback_data or ""),
            })

    if not buttons:
        raise CaptchaError("验证码消息没有可用按钮")

    return {
        "group_id": _positive_int(event.get("group_id"), "group_id"),
        "bot_appid": _positive_int(keyboard.get("bot_appid"), "bot_appid"),
        "msg_seq": _positive_int(event.get("message_seq"), "message_seq"),
        "image_url": image_match.group(1),
        "question": target_match.group(0),
        "target_index": int(target_match.group(1)),
        "buttons": buttons,
    }


def _content_to_text(content) -> str:
    """兼容 OpenAI SDK 返回的字符串或多段文本内容。"""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, dict) and isinstance(part.get("text"), str):
                parts.append(part["text"])
            elif isinstance(part, str):
                parts.append(part)
        return "".join(parts)
    return ""


def _parse_model_json(content: str) -> dict:
    cleaned = re.sub(
        r"^\s*```(?:json)?\s*|\s*```\s*$", "", content.strip(), flags=re.I
    )
    try:
        result = json.loads(cleaned)
    except json.JSONDecodeError:
        # 某些模型会在 JSON 外附带一句说明，只取最外层对象。
        match = re.search(r"\{[\s\S]*\}", cleaned)
        if not match:
            raise CaptchaError(f"模型没有返回合法 JSON：{cleaned[:300]}")
        try:
            result = json.loads(match.group(0))
        except json.JSONDecodeError as error:
            raise CaptchaError(f"模型没有返回合法 JSON：{cleaned[:300]}") from error
    if not isinstance(result, dict):
        raise CaptchaError("模型返回的验证码结果不是 JSON 对象")
    return result


class CaptchaAI:
    """多视觉模型识别验证码（OpenAI 兼容接口）。

    支持配置多个 AI 并发识别后交叉判定：答案一致直接采用；
    仅一个成功则采用该结果；答案分歧时取置信度最高者。
    配置只来自 config/captcha_ai.json；文件不存在或损坏时视为
    不启用 AI 识别，遇验证码直接转人工。
    """

    def __init__(self, cfg: dict):
        # 总开关：false 时即使已配置 AI 也不启用
        self.enabled = bool(cfg.get("captcha_ai_enabled", True))
        self.timeout = 60.0
        self.confidence_threshold = 0.80
        self.providers = self._load_providers()

    def _load_providers(self) -> list:
        """加载 captcha_ai.json 的多 AI 配置；缺失/损坏时返回空列表。"""
        from .config import load_captcha_ai

        file_cfg = load_captcha_ai()
        providers = []
        if file_cfg:
            self.timeout = float(file_cfg.get("timeout", self.timeout))
            self.confidence_threshold = float(
                file_cfg.get("confidence_threshold", self.confidence_threshold))
            for idx, item in enumerate(file_cfg.get("providers") or [], 1):
                api_key = str(item.get("api_key") or "").strip()
                if not api_key:
                    logger.warning("captcha_ai.json 第 %d 个 AI 缺少 api_key，已跳过", idx)
                    continue
                providers.append({
                    "name": str(item.get("name") or f"AI-{idx}").strip(),
                    "api_key": api_key,
                    "base_url": str(
                        item.get("base_url") or "https://api.siliconflow.cn/v1"
                    ).strip(),
                    "model": str(
                        item.get("model") or "Qwen/Qwen3-VL-32B-Instruct"
                    ).strip(),
                })
        if providers:
            logger.info(
                "验证码 AI 已加载 %d 个模型：%s",
                len(providers),
                "、".join(p["name"] for p in providers),
            )
        else:
            logger.warning(
                "未加载到任何验证码 AI（captcha_ai.json 缺失、损坏或无有效配置），"
                "遇验证码将转人工处理")
        return providers

    def _solve_with(self, provider: dict, challenge: dict) -> dict:
        """调用单个视觉模型并返回经过本地白名单校验的结果。"""
        base_url = provider["base_url"]
        if not base_url.startswith(("http://", "https://")):
            raise CaptchaError(f"{provider['name']} 的 base_url 不是有效的 HTTP 地址")

        choices = [
            {"button_id": button["button_id"], "label": button["label"]}
            for button in challenge["buttons"]
        ]
        prompt = (
            f"{challenge['question']}。观察图片，识别图片中第 "
            f"{challenge['target_index']} 个表情，从候选按钮中选择视觉上相同的 Emoji。"
            "只能选择候选项。只返回 JSON，不要解释，格式："
            '{"button_id":"候选ID","label":"候选Emoji",'
            '"target_emoji":"图片表情","confidence":0.0}。'
            "无法确定时 button_id 和 label 返回 null，confidence 返回 0。"
            f"候选项：{json.dumps(choices, ensure_ascii=False)}"
        )
        logger.debug(
            "验证码 AI 请求（%s）：model=%s prompt=%s image_url=%s",
            provider["name"], provider["model"], prompt, challenge["image_url"],
        )

        try:
            client = OpenAI(
                api_key=provider["api_key"],
                base_url=base_url,
                timeout=self.timeout,
                max_retries=0,
            )
            response = client.chat.completions.create(
                model=provider["model"],
                temperature=0,
                max_tokens=200,
                messages=[
                    {"role": "system", "content": "你是图片表情匹配验证助手。"},
                    {"role": "user", "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {
                            "url": challenge["image_url"]
                        }},
                    ]},
                ],
            )
        except Exception as error:
            raise CaptchaError(f"{provider['name']} SDK 调用失败：{error}") from error

        choices_result = getattr(response, "choices", None) or []
        if not choices_result:
            raise CaptchaError(f"{provider['name']} 没有返回 choices")
        content = _content_to_text(choices_result[0].message.content)
        if not content:
            raise CaptchaError(f"{provider['name']} 没有返回文本结果")
        logger.debug("验证码 AI 返回（%s）：%s", provider["name"], content)
        result = _parse_model_json(content)

        button_id = result.get("button_id")
        if button_id is None:
            raise CaptchaError(f"{provider['name']} 无法确定按钮")
        button_id = str(button_id).strip()
        button = next(
            (item for item in challenge["buttons"]
             if item["button_id"] == button_id),
            None,
        )
        if button is None:
            raise CaptchaError(
                f"{provider['name']} 选择了不存在的按钮：{button_id!r}")

        try:
            confidence = float(result.get("confidence", 0))
        except (TypeError, ValueError) as error:
            raise CaptchaError(
                f"{provider['name']} 返回的 confidence 无效") from error
        if not 0 <= confidence <= 1:
            raise CaptchaError(
                f"{provider['name']} 返回的 confidence 超出范围：{confidence}")
        if confidence < self.confidence_threshold:
            raise CaptchaError(
                f"{provider['name']} 置信度过低：{confidence:.3f} < "
                f"{self.confidence_threshold:.3f}"
            )

        return {
            **result,
            "provider": provider["name"],
            "button_id": button["button_id"],
            "label": button["label"],
            "confidence": confidence,
        }

    def solve(self, challenge: dict) -> dict:
        """并发调用全部 AI 并交叉判定，返回最终识别结果。"""
        if not self.enabled:
            raise CaptchaError("验证码 AI 已关闭")
        if not self.providers:
            raise CaptchaError("未配置任何验证码 AI（config/captcha_ai.json）")
        if OpenAI is None:
            raise CaptchaError("当前 Python 环境未安装 openai SDK")

        # 各 AI 并发识别，单个失败不影响其他
        with ThreadPoolExecutor(max_workers=len(self.providers)) as pool:
            futures = [
                (provider["name"],
                 pool.submit(self._solve_with, provider, challenge))
                for provider in self.providers
            ]
            outcomes = []
            for name, future in futures:
                try:
                    outcomes.append((name, future.result()))
                except CaptchaError as error:
                    logger.warning("验证码 AI「%s」识别失败：%s", name, error)
                    outcomes.append((name, None))

        succeeded = [(name, r) for name, r in outcomes if r is not None]
        if not succeeded:
            # 各 AI 的具体失败原因已在上方逐条 warning，此处仅汇总
            raise CaptchaError(f"全部 {len(outcomes)} 个 AI 识别失败")

        if len(succeeded) == 1:
            name, result = succeeded[0]
            logger.info(
                "仅「%s」识别成功：按钮 %s（置信度 %.3f）",
                name, result["label"], result["confidence"])
            return result

        # 多个成功：严格多数答案一致（超半数）直接采用，无多数时按置信度取最高
        descriptions = "，".join(
            f"「{name}」选 {r['label']}(置信度 {r['confidence']:.3f})"
            for name, r in succeeded)
        votes = Counter(r["button_id"] for _, r in succeeded)
        top_id, top_votes = votes.most_common(1)[0]
        if top_votes * 2 > len(succeeded):
            # 多数一致（含全部一致）：取多数答案中置信度最高者
            best = max(
                (r for _, r in succeeded if r["button_id"] == top_id),
                key=lambda r: r["confidence"])
            logger.info(
                "多 AI 识别多数一致（%s），采用 %s（%d/%d 票，置信度 %.3f）",
                descriptions, best["label"], top_votes, len(succeeded),
                best["confidence"])
        else:
            best = max(succeeded, key=lambda item: item[1]["confidence"])[1]
            logger.warning(
                "多 AI 识别无多数（%s），按置信度采用「%s」的选择 %s（%.3f）",
                descriptions, best["provider"], best["label"],
                best["confidence"])
        return best

    @staticmethod
    def click_params(challenge: dict, result: dict) -> dict:
        """构造 SnowLuma ``click_inline_keyboard_button`` 所需参数。"""
        button = next(
            (item for item in challenge["buttons"]
             if item["button_id"] == result["button_id"]),
            None,
        )
        if button is None:
            raise CaptchaError("识别结果对应的按钮已不在原始消息中")
        return {
            "group_id": challenge["group_id"],
            "bot_appid": challenge["bot_appid"],
            "msg_seq": challenge["msg_seq"],
            "button_id": button["button_id"],
            "callback_data": button["callback_data"],
        }
