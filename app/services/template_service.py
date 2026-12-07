import json
import re

from app.db.models import Idol, Tweet
from app.services.translation_service import TranslationResult


class TemplateService:
    def render_bili_dynamic(
        self,
        idol: Idol,
        tweet: Tweet,
        translation: TranslationResult,
    ) -> str:
        content = f"""【{idol.name} 推文翻译】

{translation.translated_text}

——
原文：
{tweet.original_text}

来源：X / Twitter
原链接：{tweet.tweet_url}

翻译仅供粉丝交流，如有误欢迎指正。"""
        if translation.notes:
            notes = "\n".join(f"- {note}" for note in translation.notes)
            content += f"\n\n译注：\n{notes}"
        links = self.external_links(tweet)
        if links:
            rendered_links = "\n".join(f"- {link['label']}：{link['url']}" for link in links)
            content += f"\n\n相关链接：\n{rendered_links}"
        return content

    def external_links(self, tweet: Tweet) -> list[dict[str, str]]:
        if not tweet.raw_json:
            return []
        try:
            raw = json.loads(tweet.raw_json)
        except json.JSONDecodeError:
            return []
        links = raw.get("external_links", [])
        if not isinstance(links, list):
            return []
        result: list[dict[str, str]] = []
        seen: set[str] = set()
        for item in links:
            if not isinstance(item, dict) or not item.get("url"):
                continue
            label = str(item.get("label") or "")
            url = self._expand_short_url(str(item["url"]).strip(), label)
            if not url or url in seen:
                continue
            seen.add(url)
            result.append({"url": url, "label": self._clean_label(label, url)})
        return result

    def _expand_short_url(self, url: str, label: str) -> str:
        if "://t.co/" not in url:
            return url
        compact_label = re.sub(r"\s+", "", label).strip().rstrip("…").rstrip(".")
        if compact_label.startswith(("http://", "https://")) and "://t.co/" not in compact_label:
            return compact_label
        if compact_label.startswith("www."):
            return f"https://{compact_label}"
        if compact_label.startswith(("youtube.com/", "youtu.be/", "nicovideo.jp/", "twitch.tv/")):
            return f"https://{compact_label}"
        return url

    def _clean_label(self, label: str, url: str) -> str:
        lowered = url.lower()
        if "youtu.be" in lowered or "youtube.com" in lowered:
            return "YouTube"
        label = label.strip()
        if not label or label == url or label.startswith("http"):
            return "外部链接"
        return label
