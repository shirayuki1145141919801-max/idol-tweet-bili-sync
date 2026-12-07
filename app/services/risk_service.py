import re
from dataclasses import dataclass
from typing import Any

from app.core.config import settings


SENSITIVE_WORDS = [
    "政治",
    "战争",
    "爆破",
    "自杀",
    "杀人",
    "色情",
    "裸",
    "炎上",
    "辱骂",
    "歧视",
]

SEVERE_WORDS = ["政治", "战争", "辱骂", "炎上", "色情", "暴力", "歧视"]


@dataclass
class RiskResult:
    score: int
    reasons: list[str]
    decision: str


class RiskService:
    def score(self, input: dict[str, Any]) -> RiskResult:
        score = 0
        reasons: list[str] = []
        text = str(input.get("text") or "")
        translated_text = str(input.get("translated_text") or "")
        combined = f"{text}\n{translated_text}"
        media = input.get("media") or []
        external_links = input.get("external_links") or []
        has_video = any(str(item.get("type", "")).lower() in {"video", "animated_gif"} for item in media if isinstance(item, dict))

        if media:
            score += 20
            reasons.append("包含图片或媒体")
        if has_video:
            score += 40
            reasons.append("包含视频或动图")
        if re.search(r"https?://", text) or external_links:
            score += 15
            reasons.append("包含外链")
        if re.search(r"@\w+", text):
            score += 10
            reasons.append("包含 @ 他人")
        if len(re.findall(r"#\w+", text)) > 1:
            score += 10
            reasons.append("包含多个 hashtag")
        if input.get("is_quote"):
            score += 25
            reasons.append("引用推")
        if input.get("is_reply"):
            score += 30
            reasons.append("回复推")
        if input.get("is_retweet"):
            score += 30
            reasons.append("转推")
        if input.get("translation_uncertain"):
            score += 30
            reasons.append("翻译不确定")
        if any(word in combined for word in SENSITIVE_WORDS):
            score += 50
            reasons.append("包含敏感词")
        if any(word in combined for word in SEVERE_WORDS):
            score += 70
            reasons.append("包含政治、辱骂、炎上、色情或暴力相关词")
        if input.get("daily_limit_reached"):
            score += 40
            reasons.append("当天已自动发布超过上限")
        if self._empty_or_link_only(text):
            score += 50
            reasons.append("文本为空或只有链接")

        force_review = False
        if media and not settings.media_auto_publish_enabled and not settings.original_media_publish_enabled:
            force_review = True
            reasons.append("媒体内容默认需要人工审核")
        if has_video:
            force_review = True
            reasons.append("视频或动图默认需要人工审核")
        if input.get("is_quote") and not settings.quote_auto_publish_enabled:
            force_review = True
            reasons.append("引用推默认需要人工审核")
        if input.get("is_reply") and not settings.reply_auto_publish_enabled:
            force_review = True
            reasons.append("回复推默认需要人工审核")
        if input.get("is_retweet") and not settings.retweet_auto_publish_enabled:
            force_review = True
            reasons.append("转推默认需要人工审核")

        if score >= 71:
            decision = "blocked"
        elif force_review:
            decision = "needs_review"
        elif score <= 30:
            decision = "auto_publish"
        else:
            decision = "needs_review"
        return RiskResult(score=score, reasons=reasons, decision=decision)

    def _empty_or_link_only(self, text: str) -> bool:
        stripped = text.strip()
        if not stripped:
            return True
        without_links = re.sub(r"https?://\S+", "", stripped).strip()
        return not without_links
