import asyncio
import logging
from urllib.parse import urlparse

import requests
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session, joinedload, selectinload

from app.db import get_db
from app.fetching import apply_live_and_stats, fetch_and_upsert_videos, fetch_live_collaborators_map, refresh_channel_metadata
from app.models import ContentItem, ItemType, WatchTarget
from app.scheduler import (
    ensure_history_backfill,
    get_background_job_status,
    get_history_backfill_status,
    trigger_all_background_jobs,
    trigger_background_job,
)
from app.serializers import (
    BILIBILI_IMAGE_HOSTS,
    MOCK_COMMENTS,
    MOCK_POSTS,
    build_live_streamers,
    get_collaborator_creators,
    get_untracked_collaborators,
    proxy_bilibili_image,
    recent_content_items,
    serialize_content_item,
)
from app.templating import templates

router = APIRouter()
logger = logging.getLogger(__name__)


@router.get("/img-proxy")
async def img_proxy(url: str):
    if urlparse(url).hostname not in BILIBILI_IMAGE_HOSTS:
        raise HTTPException(status_code=400, detail="unsupported host")
    try:
        resp = await asyncio.to_thread(requests.get, url, timeout=10)
        resp.raise_for_status()
    except Exception:
        raise HTTPException(status_code=502, detail="upstream fetch failed")
    return Response(content=resp.content, media_type=resp.headers.get("content-type", "image/jpeg"))


@router.post("/refresh-all")
async def refresh_all(db: Session = Depends(get_db)):
    targets = db.query(WatchTarget).options(joinedload(WatchTarget.creator)).all()
    if targets:
        await apply_live_and_stats(targets)
        for wt in targets:
            try:
                await refresh_channel_metadata(wt)
                if wt.history_sync_cursor == "complete":
                    await fetch_and_upsert_videos(db, wt, limit=5)
                else:
                    ensure_history_backfill(wt.id)
                db.commit()
            except Exception:
                db.rollback()
                logger.exception("Manual content sync failed for watch target %s", wt.id)
    return Response(status_code=204)


@router.get("/")
async def home(request: Request, db: Session = Depends(get_db)):
    live_streamers = build_live_streamers(db)
    recent_rows = (
        db.query(ContentItem)
        .filter(ContentItem.item_type == ItemType.video)
        .options(selectinload(ContentItem.watch_target).selectinload(WatchTarget.creator))
        .order_by(ContentItem.published_at.desc())
        .limit(100)
        .all()
    )
    recent_items = []
    seen_videos = set()
    for content_item in recent_rows:
        watch_target = content_item.watch_target
        key = (watch_target.platform, content_item.external_id) if watch_target else (None, content_item.id)
        if key in seen_videos:
            continue
        seen_videos.add(key)
        recent_items.append(content_item)
        if len(recent_items) == 20:
            break
    today_items = [serialize_content_item(item) for item in recent_items]
    item_ids = [item["id"] for item in today_items]
    collaborators_by_item = get_collaborator_creators(db, item_ids)
    untracked_by_item = get_untracked_collaborators(db, item_ids)
    all_untracked_pairs = [pair for pairs in untracked_by_item.values() for pair in pairs]
    live_collaborators = await fetch_live_collaborators_map(all_untracked_pairs)
    for c in live_collaborators.values():
        if c is not None:
            c["avatar_url"] = proxy_bilibili_image(c["avatar_url"])
    for item in today_items:
        tracked_people = collaborators_by_item.get(item["id"], [])
        primary = next((c for c in tracked_people if c["is_primary"]), None)
        if primary is not None:
            item["author"] = primary["name"]
            item["author_avatar_url"] = primary["avatar_url"]
            item["creator_id"] = primary["id"]
        tracked = [c for c in tracked_people if c["id"] != item["creator_id"]]
        live_extras = [
            live_collaborators[pair]
            for pair in untracked_by_item.get(item["id"], [])
            if live_collaborators.get(pair) is not None
        ]
        item["collaborators"] = tracked + live_extras
    return templates.TemplateResponse(
        "home.html",
        {
            "request": request,
            "live_streamers": live_streamers,
            "today_items": today_items,
            "today_posts": MOCK_POSTS,
        },
    )


@router.get("/feed")
async def feed(request: Request, db: Session = Depends(get_db)):
    feed_entries = [{"type": "post", **post} for post in MOCK_POSTS] + [
        {"type": "video", **item} for item in recent_content_items(db)
    ]
    feed_entries.sort(key=lambda entry: entry["minutes_ago"])
    return templates.TemplateResponse(
        "feed.html", {"request": request, "entries": feed_entries}
    )


def _history_sync_context(db: Session) -> dict:
    targets = db.query(WatchTarget).options(joinedload(WatchTarget.creator)).order_by(WatchTarget.id).all()
    runtime = get_history_backfill_status()
    rows = []
    for wt in targets:
        status = runtime.get(wt.id, {})
        if wt.history_sync_cursor == "complete" and not status:
            continue
        cursor = status.get("cursor", wt.history_sync_cursor)
        if cursor is None:
            cursor_label = "尚未開始"
        elif cursor == "complete":
            cursor_label = "已完成"
        elif wt.platform.value == "bilibili":
            cursor_label = f"第 {cursor} 頁"
        else:
            cursor_label = "續傳位置已保存"
        updated_at = status.get("updated_at")
        rows.append({
            "name": wt.account_name or wt.creator.display_name or wt.external_id,
            "platform": wt.platform.value,
            "state": status.get("state", "waiting"),
            "cursor": cursor_label,
            "pages": status.get("pages", 0),
            "added": status.get("added", 0),
            "error": status.get("error"),
            "updated_at": updated_at.astimezone().strftime("%H:%M:%S") if updated_at else None,
        })
    background_jobs = []
    for job in get_background_job_status():
        row = job.copy()
        for key in ("started_at", "finished_at", "next_run_at"):
            value = row.get(key)
            row[key] = value.astimezone().strftime("%m/%d %H:%M:%S") if value else None
        background_jobs.append(row)
    return {
        "background_jobs": background_jobs,
        "history_rows": rows,
        "history_total": len(targets),
        "history_complete": sum(wt.history_sync_cursor == "complete" for wt in targets),
        "history_running": sum(row["state"] in {"queued", "running"} for row in rows),
    }


@router.get("/settings")
async def settings(request: Request, db: Session = Depends(get_db)):
    return templates.TemplateResponse(
        "settings.html",
        {"request": request, **_history_sync_context(db)},
    )


@router.get("/settings/history-sync-status")
async def settings_history_sync_status(request: Request, db: Session = Depends(get_db)):
    return templates.TemplateResponse(
        "_history_sync_status.html",
        {"request": request, **_history_sync_context(db)},
    )


@router.post("/settings/background-jobs/run-all")
async def settings_run_all_background_jobs(request: Request, db: Session = Depends(get_db)):
    trigger_all_background_jobs()
    return templates.TemplateResponse(
        "_history_sync_status.html",
        {"request": request, **_history_sync_context(db)},
    )


@router.post("/settings/background-jobs/{job_id}/run")
async def settings_run_background_job(job_id: str, request: Request, db: Session = Depends(get_db)):
    trigger_background_job(job_id)
    return templates.TemplateResponse(
        "_history_sync_status.html",
        {"request": request, **_history_sync_context(db)},
    )


@router.get("/post/{post_id}")
async def post_detail(request: Request, post_id: int):
    post = next((p for p in MOCK_POSTS if p["id"] == post_id), None)
    comments = MOCK_COMMENTS.get(post_id, [])
    return templates.TemplateResponse(
        "post.html", {"request": request, "post": post, "comments": comments}
    )
