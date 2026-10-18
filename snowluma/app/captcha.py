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
            f"验证码题目：{challenge['question']}\n\n"
            f"图片中的目标序号：第 {challenge['target_index']} 个前景表情对象\n\n"
            "请严格按照系统提示词完成判断。你必须在内部依次完成以下步骤，但最终不要输出这些步骤：\n"
            "1. 只在验证码图片本身中寻找独立的前景表情对象。\n"
            "2. 排除地图背景、道路线路、纹理、散点、文字、边框和装饰性图形。\n"
            "3. 按从左到右的顺序识别单行图片；如果存在多行，则按从上到下、每行从左到右识别。\n"
            f"4. 找到第 {challenge['target_index']} 个前景表情对象。\n"
            "5. 将该对象与候选按钮逐一比较，检查轮廓、方向、颜色、关键部位和整体语义。\n"
            "6. 只能从候选列表中选择一个可靠匹配，不能根据按钮位置或候选顺序猜测。\n"
            "7. 在返回前再次确认 button_id 和 label 必须来自同一个候选项，并且 button_id 必须逐字符保持一致。\n\n"
            "候选按钮如下：\n"
            f"{json.dumps(choices, ensure_ascii=False)}\n\n"
            "只返回以下格式的 JSON，不要添加任何说明：\n"
            '{"button_id":"候选项中的原始 ID",'
            '"label":"候选项中的原始 label",'
            '"target_emoji":"图片中目标对象对应的 Emoji 或简短对象名称",'
            '"confidence":0.00}\n\n'
            "如果无法安全确定，必须返回：\n"
            '{"button_id":null,"label":null,"target_emoji":null,"confidence":0}'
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
                    {"role": "system", "content": (
                        "你是一个严格的验证码表情视觉判定器。\n\n"
                        "你的任务是：从验证码图片中找到题目要求的第 N 个前景表情对象，"
                        "并从候选按钮中选择与该对象视觉和语义上最匹配的一个。\n\n"
                        "必须遵守以下规则：\n"
                        "1. 只分析验证码图片中的内容。候选按钮会以文字 JSON 形式提供，"
                        "不能把候选按钮的排列顺序、按钮位置或候选项数量当作图片判断依据。\n"
                        "2. 前景表情对象是图片中具有相对清晰轮廓、颜色和语义的独立 emoji、贴纸或物体。\n"
                        "3. 不要把地图背景、道路和线路、网格、纹理、散点、星星、文字、边框、阴影或装饰性小图形当作表情对象。\n"
                        "4. 不要仅因为目标对象较小就忽略它；应根据轮廓、颜色、形状和语义判断它是否是独立的前景对象。\n"
                        "5. 题目没有另行指定编号规则时，按以下顺序给前景表情编号："
                        "单行图片从左到右；多行图片从上到下分行、每行从左到右；"
                        "以每个表情对象的视觉中心作为排序依据；不为背景装饰物编号。\n"
                        "6. 必须先识别并排序图片中的前景表情对象，再定位题目指定的第 N 个对象，最后与候选按钮逐一比较。\n"
                        "7. 比较候选按钮时，重点检查轮廓、朝向、主体颜色、关键部位和整体语义。"
                        "不同字体或平台可能造成 Emoji 外观差异，不要要求像素级完全一致。\n"
                        "8. 必须区分相似但不同的对象，例如书本和电脑、兔子和鸡、葡萄和其他水果，"
                        "不得只根据颜色或大致轮廓猜测。\n"
                        "9. 只能选择候选列表中实际存在的按钮。不得编造 button_id，也不得修改候选按钮的 label。\n"
                        "10. 如果目标序号超出图片中的前景表情数量、目标被严重遮挡、图片无法辨认，"
                        "或者候选项中没有可靠匹配，必须返回无法确定的结果，不要猜测。\n"
                        "11. confidence 必须反映真实的视觉证据：0.98–1.00 表示目标清晰、候选唯一、"
                        "关键特征完全匹配；0.90–0.97 表示匹配非常明确但存在轻微遮挡或渲染差异；"
                        "0.80–0.89 表示基本匹配但存在一定视觉歧义；低于 0.80 表示不能安全提交。"
                        "不要为了给出答案而默认返回 1.000。\n"
                        "12. 只返回合法 JSON，不要输出分析过程、解释文字、Markdown 代码围栏或其他内容。"
                    )},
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
