import html
import json
from datetime import datetime
from pathlib import Path

from sqlmodel import Session

from app.db.models import Idol, PublishJob, Tweet
from app.services.original_media_service import OriginalMediaService
from app.services.template_service import TemplateService


class ImageCardService:
    def __init__(self, output_dir: str = "./storage/cards") -> None:
        self.output_dir = Path(output_dir)

    def render_job_card(self, session: Session, job_id: int) -> Path:
        job = session.get(PublishJob, job_id)
        if job is None:
            raise ValueError(f"发布任务不存在: {job_id}")
        tweet = session.get(Tweet, job.tweet_db_id)
        if tweet is None:
            raise ValueError(f"推文不存在: {job.tweet_db_id}")
        idol = session.get(Idol, tweet.idol_id)
        if idol is None:
            raise ValueError(f"偶像账号不存在: {tweet.idol_id}")
        media_service = OriginalMediaService()
        if media_service.has_photo_without_url(tweet):
            media_service.backfill_photo_urls(tweet)
            session.add(tweet)
            session.commit()
            session.refresh(tweet)
        return self.render_tweet_card(idol, tweet)

    def render_tweet_card(self, idol: Idol, tweet: Tweet) -> Path:
        self.output_dir.mkdir(parents=True, exist_ok=True)
        output_path = self.output_dir / f"tweet-{tweet.tweet_id}.jpg"
        legacy_png_path = self.output_dir / f"tweet-{tweet.tweet_id}.png"
        html_text = self._build_html(idol, tweet)

        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(
                viewport={"width": 900, "height": 1200},
                device_scale_factor=2,
            )
            page.set_content(html_text, wait_until="networkidle")
            card = page.locator(".card").first
            card.screenshot(path=str(output_path), type="jpeg", quality=82, scale="css")
            browser.close()
        if legacy_png_path.exists():
            try:
                legacy_png_path.unlink()
            except OSError:
                pass
        return output_path

    def _build_html(self, idol: Idol, tweet: Tweet) -> str:
        translated = tweet.translated_text or tweet.original_text
        original = tweet.original_text
        avatar_url = idol.avatar_url or self._avatar_url(tweet)
        external_links = TemplateService().external_links(tweet)
        photo_media = OriginalMediaService().photo_media_items(tweet)
        timestamp = self._format_time(tweet.created_at)
        avatar_html = (
            f'<img class="avatar" src="{html.escape(avatar_url)}" />'
            if avatar_url
            else f'<div class="avatar avatar-placeholder">{html.escape(idol.name[:1])}</div>'
        )
        links_html = ""
        if external_links:
            items = "\n".join(
                f'<div class="link-row"><span>{html.escape(link["label"])}</span>'
                f'<b>{html.escape(link["url"])}</b></div>'
                for link in external_links
            )
            links_html = f'<section class="links"><div class="section-title">相关链接</div>{items}</section>'
        media_html = ""
        if photo_media:
            items = "\n".join(
                f'<img class="media-image" src="{html.escape(item["url"])}" />'
                for item in photo_media[:4]
            )
            media_html = f'<section class="media-section"><div class="section-title">原推图片</div><div class="media-grid count-{min(len(photo_media), 4)}">{items}</div></section>'

        return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<style>
* {{
  box-sizing: border-box;
}}
body {{
  margin: 0;
  padding: 0;
  background: #ffffff;
  color: #111827;
  font-family: "Microsoft YaHei", "Yu Gothic", "Meiryo", "Noto Sans CJK JP", Arial, sans-serif;
}}
.card {{
  width: 860px;
  padding: 24px 26px 28px;
  background: #fff;
  border: 1px solid #d9d9d9;
  border-radius: 18px;
}}
.header {{
  display: flex;
  gap: 14px;
  align-items: center;
}}
.avatar {{
  width: 58px;
  height: 58px;
  border-radius: 50%;
  object-fit: cover;
  flex: 0 0 auto;
}}
.avatar-placeholder {{
  display: flex;
  align-items: center;
  justify-content: center;
  color: #fff;
  font-size: 30px;
  font-weight: 800;
  background: linear-gradient(135deg, #64c7d9, #7d69d6);
}}
.name-line {{
  display: flex;
  gap: 8px;
  align-items: baseline;
  flex-wrap: wrap;
}}
.name {{
  font-size: 25px;
  font-weight: 800;
}}
.handle {{
  color: #6b7280;
  font-size: 22px;
}}
.time {{
  margin-top: 4px;
  color: #6b7280;
  font-size: 20px;
}}
.brand {{
  margin-top: 22px;
  padding-bottom: 13px;
  border-bottom: 2px solid #c9bd55;
  color: #c5a51c;
  font-size: 23px;
  font-weight: 800;
}}
.section {{
  margin-top: 24px;
}}
.section-title {{
  margin-bottom: 14px;
  font-size: 21px;
  font-weight: 800;
  color: #374151;
}}
.text {{
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  line-height: 1.62;
  font-size: 24px;
  font-weight: 650;
}}
.translated {{
  font-size: 26px;
}}
.original-box {{
  margin-top: 24px;
  padding: 20px 22px;
  border: 1px solid #e5e7eb;
  border-radius: 16px;
  background: #fbfbfb;
}}
.original-box .text {{
  color: #374151;
  font-size: 21px;
  font-weight: 520;
}}
.links {{
  margin-top: 24px;
  padding: 18px 20px;
  border: 1px solid #e5e7eb;
  border-radius: 14px;
  background: #f8fafc;
}}
.link-row {{
  margin-top: 10px;
  line-height: 1.45;
  font-size: 21px;
}}
.link-row span {{
  display: inline-block;
  margin-right: 8px;
  color: #0ea5e9;
  font-weight: 800;
}}
.link-row b {{
  color: #0f75bc;
  font-weight: 700;
  overflow-wrap: anywhere;
}}
.media-section {{
  margin-top: 24px;
}}
.media-grid {{
  display: grid;
  gap: 12px;
}}
.media-grid.count-1 {{
  grid-template-columns: 1fr;
}}
.media-grid.count-2,
.media-grid.count-3,
.media-grid.count-4 {{
  grid-template-columns: repeat(2, minmax(0, 1fr));
}}
.media-image {{
  width: 100%;
  max-height: 560px;
  object-fit: contain;
  border: 1px solid #e5e7eb;
  border-radius: 14px;
  background: #f8fafc;
}}
.footer {{
  margin-top: 26px;
  color: #6b7280;
  line-height: 1.55;
  font-size: 18px;
}}
</style>
</head>
<body>
<article class="card">
  <header class="header">
    {avatar_html}
    <div>
      <div class="name-line">
        <span class="name">{html.escape(idol.name)}</span>
        <span class="handle">@{html.escape(idol.x_username)}</span>
      </div>
      <div class="time">{html.escape(timestamp)}</div>
    </div>
  </header>

  <div class="brand">推文翻译自 X / Twitter</div>

  <section class="section">
    <div class="section-title">译文</div>
    <div class="text translated">{html.escape(translated)}</div>
  </section>

  <section class="original-box">
    <div class="section-title">原文</div>
    <div class="text">{html.escape(original)}</div>
  </section>

  {links_html}

  {media_html}

  <div class="footer">
    原推文：{html.escape(tweet.tweet_url)}<br />
    翻译仅供粉丝交流，如有误欢迎指正。
  </div>
</article>
</body>
</html>"""

    def _avatar_url(self, tweet: Tweet) -> str | None:
        if not tweet.raw_json:
            return None
        try:
            raw = json.loads(tweet.raw_json)
        except json.JSONDecodeError:
            return None
        avatar = raw.get("avatar_url")
        return str(avatar) if avatar else None

    def _format_time(self, value: datetime | None) -> str:
        if value is None:
            return ""
        return value.strftime("%Y年%m月%d日 %H:%M:%S")
