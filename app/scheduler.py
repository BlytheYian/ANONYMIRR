import asyncio

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy.orm import joinedload

from app.db import SessionLocal
from app.fetching import apply_live_and_stats, fetch_and_upsert_videos, refresh_channel_metadata
from app.models import WatchTarget

_scheduler = AsyncIOScheduler()


async def poll_live_status() -> None:
    db = SessionLocal()
    try:
        targets = db.query(WatchTarget).options(joinedload(WatchTarget.creator)).all()
        if targets:
            await apply_live_and_stats(targets)
            db.commit()
    finally:
        db.close()


async def poll_content_and_metadata() -> None:
    db = SessionLocal()
    try:
        targets = db.query(WatchTarget).options(joinedload(WatchTarget.creator)).all()
        for wt in targets:
            await refresh_channel_metadata(wt)
            await fetch_and_upsert_videos(db, wt)
        if targets:
            db.commit()
    finally:
        db.close()


def start_scheduler() -> None:
    _scheduler.add_job(poll_live_status, "interval", minutes=2, id="live_status", replace_existing=True)
    _scheduler.add_job(poll_content_and_metadata, "interval", minutes=10, id="content_metadata", replace_existing=True)
    _scheduler.start()


def stop_scheduler() -> None:
    _scheduler.shutdown(wait=False)
