import json
import re

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import update
from sqlmodel import Session, select

from app.core.config import settings
from app.db.models import YouTubeMonitor, YouTubeVideo, utcnow
from app.db.session import get_session
from app.services.settings_service import SettingsService
from app.sources.youtube_provider import VIDEO_ID

router = APIRouter()
templates = Jinja2Templates(directory="app/web/templates")


@router.get("/youtube")
async def videos_page(request: Request, session: Session = Depends(get_session)):
    rows = session.exec(select(YouTubeVideo).order_by(YouTubeVideo.created_at.desc()).limit(100)).all()
    monitor = session.get(YouTubeMonitor, settings.youtube_channel_id)
    return templates.TemplateResponse(request=request, name="youtube.html", context={
        "current_path": "/youtube", "stats": None, "videos": rows,
        "youtube_settings": SettingsService(session).all(), "channel_id": settings.youtube_channel_id,
        "collection": settings.youtube_collection_name, "monitor": monitor,
    })


@router.post("/youtube/settings")
async def save_settings(request: Request, session: Session = Depends(get_session)):
    form = await request.form()
    enabled, auto = "enabled" in form, "auto" in form
    if auto and not enabled:
        raise HTTPException(400, "请先启用 YouTube 监控")
    if auto and session.exec(select(YouTubeVideo).where(YouTubeVideo.status.in_(["uploading", "unknown"]))).first():
        raise HTTPException(400, "存在结果未确认的稿件，请先核对 B 站稿件管理并记录结果")
    if enabled and session.get(YouTubeMonitor, settings.youtube_channel_id) is None:
        session.add(YouTubeMonitor(channel_id=settings.youtube_channel_id))
        session.commit()
    config = SettingsService(session)
    config.set("youtube_enabled", str(enabled).lower())
    config.set("youtube_auto_publish_enabled", str(auto).lower())
    return RedirectResponse("/youtube", status_code=303)


@router.post("/youtube/{video_id}/review")
async def review_video(video_id: str, request: Request, session: Session = Depends(get_session)):
    video = session.get(YouTubeVideo, video_id) if VIDEO_ID.fullmatch(video_id) else None
    if video is None:
        raise HTTPException(404, "视频不存在")
    if video.status not in {"needs_review", "failed", "queued"}:
        raise HTTPException(400, "此状态不能重新入队；未确认的投稿请先核对稿件管理")
    form = await request.form()
    name, description = str(form.get("song_name", "")).strip(), str(form.get("description", ""))
    tags = ["COVER", name, settings.youtube_creator_name]
    title = f"【{settings.youtube_creator_name}】{name}"
    if not name or any(len(tag) > 20 or "," in tag for tag in tags) or len(title) > 80:
        raise HTTPException(400, "歌曲名为空、标签超过 20 字/含逗号，或标题超过 80 字")
    if not description or len(description) > 2000 or re.search(r"https?://\S*(?:…|\.\.\.)", description):
        raise HTTPException(400, "简介为空、超过 2000 字，或仍含缩略链接")
    result = session.execute(update(YouTubeVideo).where(
        YouTubeVideo.video_id == video_id,
        YouTubeVideo.status.in_(["needs_review", "failed", "queued"]),
    ).values(song_name=name, title=title, description=description,
             tags_json=json.dumps(tags, ensure_ascii=False), status="queued", fail_reason=None,
             scheduled_at=utcnow(), updated_at=utcnow()))
    if result.rowcount != 1:
        session.rollback()
        raise HTTPException(409, "任务已开始上传或状态已改变，请刷新页面")
    session.commit()
    return RedirectResponse("/youtube", status_code=303)


@router.post("/youtube/{video_id}/resolve")
async def resolve_video(video_id: str, request: Request, session: Session = Depends(get_session)):
    video = session.get(YouTubeVideo, video_id) if VIDEO_ID.fullmatch(video_id) else None
    if video is None or video.status != "unknown":
        raise HTTPException(400, "仅可处理结果不明的投稿")
    form = await request.form()
    bili_url = str(form.get("bili_url", "")).strip()
    if re.fullmatch(r"https://www\.bilibili\.com/video/BV[A-Za-z0-9]{10}/?", bili_url):
        values = dict(status="submitted", bili_url=bili_url, fail_reason=None)
    elif form.get("not_submitted") == "confirmed":
        values = dict(status="failed", fail_reason="人工确认 B 站无此稿件，可检查后重新入队")
    else:
        raise HTTPException(400, "请填写 BV 链接，或明确勾选已确认没有提交成功")
    result = session.execute(update(YouTubeVideo).where(
        YouTubeVideo.video_id == video_id, YouTubeVideo.status == "unknown",
    ).values(**values, updated_at=utcnow()))
    if result.rowcount != 1:
        session.rollback()
        raise HTTPException(409, "任务状态已改变，请刷新页面")
    session.commit()
    return RedirectResponse("/youtube", status_code=303)
