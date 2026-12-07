import json
import logging
from dataclasses import dataclass

from app.core.config import settings

logger = logging.getLogger(__name__)


@dataclass
class TranslationResult:
    translated_text: str
    notes: list[str]
    uncertain: bool


class TranslationService:
    async def translate_tweet(self, text: str) -> TranslationResult:
        if not settings.openai_api_key or settings.translation_provider.lower() != "openai":
            return TranslationResult(
                translated_text=text,
                notes=["未配置翻译服务，使用原文占位"],
                uncertain=True,
            )
        try:
            from openai import AsyncOpenAI

            client_kwargs = {"api_key": settings.openai_api_key}
            if settings.openai_base_url:
                client_kwargs["base_url"] = settings.openai_base_url
            client = AsyncOpenAI(**client_kwargs)
            prompt = self._prompt(text)
            response = await client.chat.completions.create(
                model=settings.openai_model,
                messages=[{"role": "user", "content": prompt}],
                temperature=0.2,
                response_format={"type": "json_object"},
            )
            content = response.choices[0].message.content or "{}"
            data = json.loads(content)
            return TranslationResult(
                translated_text=str(data.get("translated_text") or text),
                notes=[str(note) for note in data.get("notes", [])],
                uncertain=bool(data.get("uncertain", False)),
            )
        except Exception as exc:
            logger.exception("翻译失败：%s", type(exc).__name__)
            return TranslationResult(
                translated_text=text,
                notes=[f"翻译失败，使用原文占位：{type(exc).__name__}"],
                uncertain=True,
            )

    def _prompt(self, tweet_text: str) -> str:
        return f"""你是一个粉丝向推文翻译助手。
请把下面的推文翻译成自然中文。

要求：
1. 不要添加原文没有的信息。
2. 保留 emoji。
3. 保留 tag。
4. 保留人名、作品名、活动名。
5. 如果有双关、梗、语气词，可以在 notes 中解释。
6. 如果你不确定含义，把 uncertain 设为 true。
7. 输出 JSON，不要输出 Markdown。

输入推文：
{tweet_text}

输出格式：
{{
  "translated_text": "...",
  "notes": ["..."],
  "uncertain": false
}}
"""
