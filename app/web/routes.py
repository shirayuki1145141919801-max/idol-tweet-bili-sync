import json
from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlmodel import Session, select

from app.db.models import Idol, PublishJob, Setting, Tweet
from app.db.session import get_session
from app.services.idol_service import IdolService
from app.services.publish_queue_service import PublishQueueService
from app.services.settings_service import SettingsService
from app.services.tweet_service import TweetService

router = APIRouter()
templates = Jinja2Templates(directory="app/web/templates")


def redirect(path: str) -> RedirectResponse:
    return RedirectResponse(path, status_code=303)


def format_cst(value: datetime | None) -> str:
    if value is None:
        return ""
    return f"{(value + timedelta(hours=8)).strftime('%Y-%m-%d %H:%M:%S')} CST"


def job_auto_publish_note(job: PublishJob, settings: dict[str, str]) -> str:
    if job.status != "queued":
        return ""
    notes: list[str] = []
    if settings.get("auto_publish_enabled", "false").lower() != "true":
        notes.append("自动发布关闭")
    if job.scheduled_at and job.scheduled_at > datetime.utcnow():
        notes.append("未到计划时间")
    retry_limit = _int_setting(settings, "max_retry_count", 2)
    if job.retry_count >= retry_limit:
        notes.append(f"retry 已达上限 {retry_limit}")
    risk_threshold = _int_setting(settings, "auto_publish_risk_threshold", 30)
    if job.risk_score > risk_threshold:
        notes.append(f"风险分 {job.risk_score} > 阈值 {risk_threshold}，不会自动发布")
    return "；".join(notes) if notes else "等待调度器执行"


def _int_setting(settings: dict[str, str], key: str, default: int) -> int:
    try:
        return int(settings.get(key, str(default)))
    except ValueError:
        return default


def tweet_external_links(tweet: Tweet) -> list[dict[str, str]]:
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
    for item in links:
        if not isinstance(item, dict) or not item.get("url"):
            continue
        result.append({"url": str(item["url"]), "label": str(item.get("label") or "外部链接")})
    return result


@router.get("/health")
async def health() -> dict[str, bool]:
    return {"ok": True}


@router.get("/", response_class=HTMLResponse)
async def index(request: Request, session: Session = Depends(get_session)) -> HTMLResponse:
    stats = {
        "idols": len(session.exec(select(Idol)).all()),
        "tweets": len(session.exec(select(Tweet)).all()),
        "queued": len(session.exec(select(PublishJob).where(PublishJob.status == "queued")).all()),
        "needs_review": len(session.exec(select(PublishJob).where(PublishJob.status == "needs_review")).all()),
    }
    settings = SettingsService(session).all()
    return templates.TemplateResponse(request, "base.html", {"stats": stats, "settings": settings})


@router.get("/idols", response_class=HTMLResponse)
async def idols_page(request: Request, session: Session = Depends(get_session)) -> HTMLResponse:
    idols = session.exec(select(Idol).order_by(Idol.id.desc())).all()
    return templates.TemplateResponse(request, "idols.html", {"idols": idols})


@router.post("/idols")
async def create_idol_form(
    name: str = Form(...),
    x_username: str = Form(...),
    enabled: str | None = Form(None),
    session: Session = Depends(get_session),
) -> RedirectResponse:
    IdolService(session).create(name=name, x_username=x_username, enabled=enabled == "on")
    return redirect("/idols")


@router.post("/idols/{idol_id}/toggle")
async def toggle_idol(idol_id: int, session: Session = Depends(get_session)) -> RedirectResponse:
    idol = session.get(Idol, idol_id)
    if idol:
        IdolService(session).update(idol_id, enabled=not idol.enabled)
    return redirect("/idols")


@router.post("/idols/{idol_id}/delete")
async def delete_idol(idol_id: int, session: Session = Depends(get_session)) -> RedirectResponse:
    IdolService(session).delete(idol_id)
    return redirect("/idols")


@router.post("/sync-once")
async def sync_once_form(session: Session = Depends(get_session)) -> RedirectResponse:
    await TweetService(session).sync_all_idols()
    return redirect("/tweets")


@router.get("/tweets", response_class=HTMLResponse)
async def tweets_page(request: Request, session: Session = Depends(get_session)) -> HTMLResponse:
    tweets = session.exec(select(Tweet).order_by(Tweet.created_at.desc()).limit(100)).all()
    idols = {idol.id: idol for idol in session.exec(select(Idol)).all()}
    return templates.TemplateResponse(
        request,
        "tweets.html",
        {"tweets": tweets, "idols": idols, "tweet_external_links": tweet_external_links},
    )


@router.get("/publish-jobs", response_class=HTMLResponse)
async def publish_jobs_page(request: Request, session: Session = Depends(get_session)) -> HTMLResponse:
    jobs = session.exec(select(PublishJob).order_by(PublishJob.created_at.desc()).limit(100)).all()
    settings = SettingsService(session).all()
    return templates.TemplateResponse(
        request,
        "publish_jobs.html",
        {
            "jobs": jobs,
            "settings": settings,
            "format_cst": format_cst,
            "job_auto_publish_note": job_auto_publish_note,
        },
    )


@router.post("/publish-jobs/{job_id}/approve")
async def approve_job_form(job_id: int, session: Session = Depends(get_session)) -> RedirectResponse:
    PublishQueueService(session).approve(job_id)
    return redirect("/publish-jobs")


@router.post("/publish-jobs/{job_id}/block")
async def block_job_form(job_id: int, session: Session = Depends(get_session)) -> RedirectResponse:
    PublishQueueService(session).block(job_id)
    return redirect("/publish-jobs")


@router.post("/publish-jobs/{job_id}/retry")
async def retry_job_form(job_id: int, session: Session = Depends(get_session)) -> RedirectResponse:
    PublishQueueService(session).retry(job_id)
    return redirect("/publish-jobs")


@router.post("/publish-once")
async def publish_once_form(session: Session = Depends(get_session)) -> RedirectResponse:
    await PublishQueueService(session).publish_due_jobs(limit=1)
    return redirect("/publish-jobs")


@router.get("/settings", response_class=HTMLResponse)
async def settings_page(request: Request, session: Session = Depends(get_session)) -> HTMLResponse:
    values = SettingsService(session).all()
    return templates.TemplateResponse(request, "settings.html", {"settings": values})


@router.post("/settings")
async def update_settings_form(request: Request, session: Session = Depends(get_session)) -> RedirectResponse:
    form = await request.form()
    service = SettingsService(session)
    checkbox_keys = {
        "auto_publish_enabled",
        "image_card_publish_enabled",
        "original_media_publish_enabled",
        "media_auto_publish_enabled",
        "quote_auto_publish_enabled",
        "reply_auto_publish_enabled",
        "retweet_auto_publish_enabled",
    }
    for key in [
        "publish_delay_minutes",
        "max_auto_posts_per_day",
        "auto_publish_risk_threshold",
        "max_retry_count",
    ]:
        if key in form:
            service.set(key, str(form[key]))
    for key in checkbox_keys:
        service.set(key, "true" if key in form else "false")
    return redirect("/settings")


@router.get("/api/idols")
async def api_list_idols(session: Session = Depends(get_session)) -> list[Idol]:
    return IdolService(session).list()


@router.post("/api/idols")
async def api_create_idol(payload: dict[str, Any], session: Session = Depends(get_session)) -> Idol:
    return IdolService(session).create(
        name=str(payload.get("name", "")),
        x_username=str(payload.get("x_username", "")),
        enabled=bool(payload.get("enabled", True)),
    )


@router.patch("/api/idols/{idol_id}")
async def api_update_idol(idol_id: int, payload: dict[str, Any], session: Session = Depends(get_session)) -> Idol:
    idol = IdolService(session).update(idol_id, **payload)
    if idol is None:
        raise HTTPException(status_code=404, detail="idol not found")
    return idol


@router.delete("/api/idols/{idol_id}")
async def api_delete_idol(idol_id: int, session: Session = Depends(get_session)) -> dict[str, bool]:
    return {"ok": IdolService(session).delete(idol_id)}


@router.get("/api/tweets")
async def api_list_tweets(session: Session = Depends(get_session)) -> list[Tweet]:
    return session.exec(select(Tweet).order_by(Tweet.created_at.desc()).limit(100)).all()


@router.get("/api/tweets/{tweet_id}")
async def api_get_tweet(tweet_id: str, session: Session = Depends(get_session)) -> Tweet:
    tweet = session.exec(select(Tweet).where(Tweet.tweet_id == tweet_id)).first()
    if tweet is None:
        raise HTTPException(status_code=404, detail="tweet not found")
    return tweet


@router.get("/api/publish-jobs")
async def api_list_publish_jobs(session: Session = Depends(get_session)) -> list[PublishJob]:
    return session.exec(select(PublishJob).order_by(PublishJob.created_at.desc()).limit(100)).all()


@router.get("/api/publish-jobs/{job_id}")
async def api_get_publish_job(job_id: int, session: Session = Depends(get_session)) -> PublishJob:
    job = session.get(PublishJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    return job


@router.post("/api/publish-jobs/{job_id}/approve")
async def api_approve_job(job_id: int, session: Session = Depends(get_session)) -> PublishJob:
    job = PublishQueueService(session).approve(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    return job


@router.post("/api/publish-jobs/{job_id}/block")
async def api_block_job(job_id: int, session: Session = Depends(get_session)) -> PublishJob:
    job = PublishQueueService(session).block(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    return job


@router.post("/api/publish-jobs/{job_id}/retry")
async def api_retry_job(job_id: int, session: Session = Depends(get_session)) -> PublishJob:
    job = PublishQueueService(session).retry(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    return job


@router.get("/api/settings")
async def api_get_settings(session: Session = Depends(get_session)) -> dict[str, str]:
    return SettingsService(session).all()


@router.patch("/api/settings")
async def api_update_settings(payload: dict[str, Any], session: Session = Depends(get_session)) -> dict[str, str]:
    service = SettingsService(session)
    for key, value in payload.items():
        service.set(key, str(value).lower() if isinstance(value, bool) else str(value))
    return service.all()


@router.post("/api/sync-once")
async def api_sync_once(session: Session = Depends(get_session)) -> dict[str, int]:
    count = await TweetService(session).sync_all_idols()
    return {"created": count}


@router.post("/api/publish-once")
async def api_publish_once(session: Session = Depends(get_session)) -> dict[str, int]:
    count = await PublishQueueService(session).publish_due_jobs(limit=1)
    return {"published": count}
