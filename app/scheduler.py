import asyncio
import logging
from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy.orm import joinedload

from app.db import SessionLocal
from app.fetching import (
    apply_live_and_stats,
    fetch_and_upsert_videos,
    refresh_channel_metadata,
    snapshot_all_content_stats,
    sync_video_history_batch,
)
from app.models import ContentItemStat, Platform, StatSource, WatchTarget

_scheduler = AsyncIOScheduler()
logger = logging.getLogger(__name__)
CONTENT_STATS_HOUR = 6
HISTORY_SYNC_DELAY = {
    Platform.bilibili: 45.0,
    Platform.youtube: 1.0,
    Platform.twitch: 1.0,
}
_history_tasks: dict[int, asyncio.Task] = {}
_history_request_lock = asyncio.Lock()
_history_status: dict[int, dict] = {}
_job_status: dict[str, dict] = {}
_manual_job_tasks: dict[str, asyncio.Task] = {}

JOB_DEFINITIONS = {
    "live_status": ("直播狀態", "每 2 分鐘"),
    "content_metadata": ("頻道資料與最新影片", "每 10 分鐘"),
    "history_backfill": ("歷史影片", "啟動時及每 10 分鐘檢查"),
    "content_stats": ("影片數據快照", "每日 06:00"),
}


def _job_started(job_id: str) -> None:
    _job_status.setdefault(job_id, {}).update(
        state="running",
        started_at=datetime.now(timezone.utc),
        error=None,
    )


def _job_finished(job_id: str, detail: str | None = None, error: Exception | None = None) -> None:
    _job_status.setdefault(job_id, {}).update(
        state="error" if error else "idle",
        finished_at=datetime.now(timezone.utc),
        detail=detail,
        error=(f"{type(error).__name__}: {error}"[:240] if error else None),
    )


def get_background_job_status() -> list[dict]:
    rows = []
    for job_id, (name, schedule) in JOB_DEFINITIONS.items():
        status = _job_status.get(job_id, {}).copy()
        job = _scheduler.get_job(job_id)
        status.update(id=job_id, name=name, schedule=schedule)
        status.setdefault("state", "waiting")
        status["next_run_at"] = getattr(job, "next_run_time", None) if job is not None else None
        rows.append(status)
    return rows


def trigger_background_job(job_id: str) -> bool:
    current = _manual_job_tasks.get(job_id)
    if current is not None and not current.done():
        return False
    if _job_status.get(job_id, {}).get("state") == "running":
        return False

    if job_id == "live_status":
        coroutine = poll_live_status()
    elif job_id == "content_metadata":
        coroutine = poll_content_and_metadata()
    elif job_id == "history_backfill":
        coroutine = start_pending_history_backfills()
    elif job_id == "content_stats":
        coroutine = poll_content_stats(force=True)
    else:
        return False

    _job_status.setdefault(job_id, {}).update(state="queued", error=None)
    task = asyncio.create_task(coroutine)
    _manual_job_tasks[job_id] = task

    def discard(completed: asyncio.Task) -> None:
        if _manual_job_tasks.get(job_id) is completed:
            _manual_job_tasks.pop(job_id, None)

    task.add_done_callback(discard)
    return True


def trigger_all_background_jobs() -> None:
    for job_id in JOB_DEFINITIONS:
        trigger_background_job(job_id)


def get_history_backfill_status() -> dict[int, dict]:
    return {target_id: status.copy() for target_id, status in _history_status.items()}


async def _backfill_target_history(watch_target_id: int) -> None:
    status = _history_status.setdefault(watch_target_id, {})
    status.update(state="queued", pages=0, added=0, error=None, started_at=datetime.now(timezone.utc))
    while True:
        async with _history_request_lock:
            db = SessionLocal()
            try:
                wt = (
                    db.query(WatchTarget)
                    .options(joinedload(WatchTarget.creator))
                    .filter(WatchTarget.id == watch_target_id)
                    .first()
                )
                if wt is None or wt.history_sync_cursor == "complete":
                    status.update(state="complete", cursor="complete", updated_at=datetime.now(timezone.utc))
                    return
                delay = HISTORY_SYNC_DELAY.get(wt.platform, 1.0)
                status.update(
                    state="running",
                    platform=wt.platform.value,
                    account_name=wt.account_name or wt.external_id,
                    cursor=wt.history_sync_cursor,
                    updated_at=datetime.now(timezone.utc),
                )
                inserted, complete = await sync_video_history_batch(db, wt)
                db.commit()
                status.update(
                    pages=status["pages"] + 1,
                    added=status["added"] + inserted,
                    cursor=wt.history_sync_cursor,
                    updated_at=datetime.now(timezone.utc),
                )
            except asyncio.CancelledError:
                db.rollback()
                status.update(state="stopped", updated_at=datetime.now(timezone.utc))
                raise
            except Exception as exc:
                db.rollback()
                error_text = f"{type(exc).__name__}: {exc}"
                status.update(
                    state="error",
                    error=error_text[:240],
                    updated_at=datetime.now(timezone.utc),
                )
                logger.exception("History backfill failed for watch target %s", watch_target_id)
                return
            finally:
                db.close()
            if complete:
                status.update(state="complete", cursor="complete", updated_at=datetime.now(timezone.utc))
                return
            # Keep all history requests serialized so several new creators do
            # not hit a platform in a burst.
            await asyncio.sleep(delay)
        status.update(state="queued", updated_at=datetime.now(timezone.utc))


def ensure_history_backfill(watch_target_id: int) -> None:
    current = _history_tasks.get(watch_target_id)
    if current is not None and not current.done():
        return
    _history_status.setdefault(watch_target_id, {}).update(
        state="queued",
        error=None,
        updated_at=datetime.now(timezone.utc),
    )
    task = asyncio.create_task(_backfill_target_history(watch_target_id))
    _history_tasks[watch_target_id] = task

    def discard(completed: asyncio.Task) -> None:
        if _history_tasks.get(watch_target_id) is completed:
            _history_tasks.pop(watch_target_id, None)

    task.add_done_callback(discard)


async def start_pending_history_backfills() -> None:
    _job_started("history_backfill")
    db = SessionLocal()
    try:
        target_ids = [
            row[0]
            for row in db.query(WatchTarget.id)
            .filter(
                (WatchTarget.history_sync_cursor.is_(None))
                | (WatchTarget.history_sync_cursor != "complete")
            )
            .all()
        ]
    except Exception as exc:
        _job_finished("history_backfill", error=exc)
        raise
    finally:
        db.close()
    for target_id in target_ids:
        ensure_history_backfill(target_id)
    _job_finished("history_backfill", f"確認 {len(target_ids)} 個未完成頻道")


def _content_stats_run_boundary():
    # The cron trigger below fires in the scheduler's local timezone, so the
    # "already ran today" boundary must be computed in local time too, then
    # converted to naive UTC to compare against recorded_at.
    local_now = datetime.now().astimezone()
    boundary_local = local_now.replace(hour=CONTENT_STATS_HOUR, minute=0, second=0, microsecond=0)
    if local_now < boundary_local:
        boundary_local -= timedelta(days=1)
    return boundary_local.astimezone(timezone.utc).replace(tzinfo=None)


async def poll_live_status() -> None:
    _job_started("live_status")
    db = SessionLocal()
    try:
        targets = db.query(WatchTarget).options(joinedload(WatchTarget.creator)).all()
        if targets:
            await apply_live_and_stats(targets)
            db.commit()
        _job_finished("live_status", f"更新 {len(targets)} 個頻道")
    except Exception as exc:
        db.rollback()
        _job_finished("live_status", error=exc)
        raise
    finally:
        db.close()


async def poll_content_and_metadata() -> None:
    _job_started("content_metadata")
    db = SessionLocal()
    try:
        targets = db.query(WatchTarget).options(joinedload(WatchTarget.creator)).all()
        failed = 0
        for wt in targets:
            await refresh_channel_metadata(wt)
            try:
                if wt.history_sync_cursor == "complete":
                    await fetch_and_upsert_videos(db, wt, limit=5)
                else:
                    ensure_history_backfill(wt.id)
                db.commit()
            except Exception:
                db.rollback()
                failed += 1
                logger.exception("Content sync failed for watch target %s", wt.id)
        detail = f"更新 {len(targets)} 個頻道"
        if failed:
            detail += f"，{failed} 個失敗"
        _job_finished("content_metadata", detail)
    except Exception as exc:
        db.rollback()
        _job_finished("content_metadata", error=exc)
        raise
    finally:
        db.close()


async def poll_content_stats(force: bool = False) -> None:
    _job_started("content_stats")
    _job_status["content_stats"].update(
        processed=0,
        total=0,
        succeeded=0,
        percentage=0.0,
        current_item=None,
    )
    db = SessionLocal()
    try:
        boundary = _content_stats_run_boundary()
        already_ran = (
            db.query(ContentItemStat)
            .filter(ContentItemStat.source == StatSource.scheduled, ContentItemStat.recorded_at >= boundary)
            .first()
        )
        if already_ran is not None and not force:
            _job_finished("content_stats", "今日已完成")
            return
        def update_progress(processed, total, item, succeeded):
            percentage = round(processed / total * 100, 1) if total else 100.0
            _job_status.setdefault("content_stats", {}).update(
                processed=processed,
                total=total,
                succeeded=succeeded,
                percentage=percentage,
                current_item=item.title if item is not None else None,
            )

        await snapshot_all_content_stats(db, progress_callback=update_progress)
        _job_finished("content_stats", "快照完成")
    except Exception as exc:
        db.rollback()
        _job_finished("content_stats", error=exc)
        raise
    finally:
        db.close()


def start_scheduler() -> None:
    _scheduler.add_job(poll_live_status, "interval", minutes=2, id="live_status", replace_existing=True)
    _scheduler.add_job(
        poll_content_and_metadata,
        "interval",
        minutes=10,
        id="content_metadata",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    _scheduler.add_job(
        start_pending_history_backfills,
        "interval",
        minutes=10,
        id="history_backfill",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    _scheduler.add_job(start_pending_history_backfills, "date", id="history_backfill_startup", replace_existing=True)
    _scheduler.add_job(poll_content_stats, "cron", hour=CONTENT_STATS_HOUR, minute=0, id="content_stats", replace_existing=True)
    _scheduler.add_job(poll_content_stats, "date", id="content_stats_catchup", replace_existing=True)
    _scheduler.start()


def stop_scheduler() -> None:
    for task in _history_tasks.values():
        task.cancel()
    _history_tasks.clear()
    for task in _manual_job_tasks.values():
        task.cancel()
    _manual_job_tasks.clear()
    _scheduler.shutdown(wait=False)
