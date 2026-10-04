import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Callable

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.adapters import bilibili as bilibili_adapter
from app.adapters import twitch as twitch_adapter
from app.adapters import youtube as youtube_adapter
from app.models import (
    Comment,
    ContentItem,
    ContentItemCollaborator,
    ContentItemStat,
    Creator,
    ItemType,
    Platform,
    SourceType,
    StatSource,
    WatchTarget,
)

LIVE_STALE = timedelta(minutes=2)
CONTENT_STALE = timedelta(minutes=10)
COMMENTS_STALE = timedelta(minutes=5)
LIVE_COLLABORATOR_CACHE_TTL = timedelta(minutes=15)
ON_VISIT_STAT_STALE = timedelta(hours=1)
STAT_SNAPSHOT_DELAY = {Platform.youtube: 1.0, Platform.bilibili: 3.0}

_live_collaborator_cache: dict[tuple[Platform, str], tuple[dict | None, datetime]] = {}
logger = logging.getLogger(__name__)


def utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def to_naive_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=None) if dt.tzinfo else dt


async def apply_live_and_stats(watch_targets: list[WatchTarget]) -> None:
    youtube_targets = [wt for wt in watch_targets if wt.platform == Platform.youtube]
    twitch_targets = [wt for wt in watch_targets if wt.platform == Platform.twitch]
    bilibili_targets = [wt for wt in watch_targets if wt.platform == Platform.bilibili]

    async def apply_youtube(wt: WatchTarget):
        try:
            status = await asyncio.to_thread(youtube_adapter.fetch_live_status, wt.external_id)
        except Exception:
            return
        wt.is_live = status.is_live
        wt.live_title = status.live_title if status.is_live else None
        wt.live_checked_at = utc_now()
        if status.is_live and status.video_id:
            wt.live_video_id = status.video_id
            wt.live_thumbnail_url = f"https://i.ytimg.com/vi/{status.video_id}/hqdefault.jpg"

    async def apply_twitch(wt: WatchTarget):
        try:
            status = await asyncio.to_thread(twitch_adapter.fetch_live_status, wt.external_id)
        except Exception:
            return
        wt.is_live = status.is_live
        wt.live_title = status.title if status.is_live else None
        wt.live_checked_at = utc_now()
        if status.is_live and status.thumbnail_url:
            wt.live_thumbnail_url = status.thumbnail_url

    async def apply_bilibili_batch(targets: list[WatchTarget]):
        if not targets:
            return
        try:
            uids = [int(wt.external_id) for wt in targets]
            statuses = await asyncio.to_thread(bilibili_adapter.fetch_live_status, uids)
        except Exception:
            return
        for wt in targets:
            status = statuses.get(int(wt.external_id))
            if status is None:
                continue
            wt.is_live = status.is_live
            wt.live_title = status.live_title if status.is_live else None
            wt.live_checked_at = utc_now()
            if status.is_live and status.thumbnail_url:
                wt.live_thumbnail_url = status.thumbnail_url
            if status.is_live and status.room_id:
                wt.live_room_id = status.room_id

    tasks = [apply_youtube(wt) for wt in youtube_targets]
    tasks += [apply_twitch(wt) for wt in twitch_targets]
    tasks.append(apply_bilibili_batch(bilibili_targets))
    await asyncio.gather(*tasks, return_exceptions=True)


async def refresh_channel_metadata(watch_target: WatchTarget) -> None:
    try:
        if watch_target.platform == Platform.youtube:
            stats = await asyncio.to_thread(youtube_adapter.fetch_channel_stats, watch_target.external_id)
            if stats:
                if stats.subscriber_count is not None:
                    watch_target.follower_count = stats.subscriber_count
                if stats.avatar_url:
                    watch_target.avatar_url = stats.avatar_url
                if stats.title:
                    watch_target.account_name = stats.title
        elif watch_target.platform == Platform.bilibili:
            info = await asyncio.to_thread(bilibili_adapter.fetch_user_info, int(watch_target.external_id))
            if info:
                if info.fans is not None:
                    watch_target.follower_count = info.fans
                if info.avatar_url:
                    watch_target.avatar_url = info.avatar_url
                if info.name:
                    watch_target.account_name = info.name
        elif watch_target.platform == Platform.twitch:
            info = await asyncio.to_thread(twitch_adapter.fetch_user_info, watch_target.external_id)
            if info:
                if info.avatar_url:
                    watch_target.avatar_url = info.avatar_url
                if info.display_name:
                    watch_target.account_name = info.display_name
    except Exception:
        pass


PLATFORM_VIDEO_FETCHERS = {
    Platform.youtube: lambda wt, limit: youtube_adapter.fetch_recent_videos(wt.external_id, limit),
    Platform.bilibili: lambda wt, limit: bilibili_adapter.fetch_recent_videos(int(wt.external_id), limit),
    Platform.twitch: lambda wt, limit: twitch_adapter.fetch_recent_videos(wt.external_id, limit),
}

PLATFORM_HISTORY_FETCHERS = {
    Platform.youtube: lambda wt, cursor: youtube_adapter.fetch_video_history_page(wt.external_id, cursor),
    Platform.bilibili: lambda wt, cursor: bilibili_adapter.fetch_video_history_page(int(wt.external_id), cursor),
    Platform.twitch: lambda wt, cursor: twitch_adapter.fetch_video_history_page(wt.external_id, cursor),
}

PLATFORM_COLLABORATOR_FETCHERS = {
    Platform.youtube: youtube_adapter.fetch_collaborator_channel_ids,
    Platform.bilibili: bilibili_adapter.fetch_collaborator_mids,
}


async def fetch_collaborator_entries(platform: Platform, external_id: str) -> list[tuple[str, bool, str | None]]:
    fetcher = PLATFORM_COLLABORATOR_FETCHERS.get(platform)
    if fetcher is None:
        return []
    try:
        return await asyncio.to_thread(fetcher, external_id)
    except Exception:
        return []


def reassign_primary_if_needed(db: Session, content_item: ContentItem, watch_target: WatchTarget) -> None:
    if content_item.watch_target_id == watch_target.id:
        return
    is_primary_match = (
        db.query(ContentItemCollaborator)
        .filter(
            ContentItemCollaborator.content_item_id == content_item.id,
            ContentItemCollaborator.platform == watch_target.platform,
            ContentItemCollaborator.platform_uid == watch_target.external_id,
            ContentItemCollaborator.is_primary.is_(True),
        )
        .first()
    )
    if is_primary_match is not None:
        content_item.watch_target_id = watch_target.id


async def fetch_live_collaborator(platform: Platform, platform_uid: str) -> dict | None:
    key = (platform, platform_uid)
    cached = _live_collaborator_cache.get(key)
    if cached is not None and utc_now() - cached[1] < LIVE_COLLABORATOR_CACHE_TTL:
        return cached[0]

    result = None
    try:
        if platform == Platform.bilibili:
            info = await asyncio.to_thread(bilibili_adapter.fetch_user_info, int(platform_uid))
            if info:
                result = {"id": None, "name": info.name, "avatar_url": info.avatar_url}
        elif platform == Platform.youtube:
            stats = await asyncio.to_thread(youtube_adapter.fetch_channel_stats, platform_uid)
            if stats:
                result = {"id": None, "name": stats.title, "avatar_url": stats.avatar_url}
    except Exception:
        result = None

    _live_collaborator_cache[key] = (result, utc_now())
    return result


async def fetch_live_collaborators_map(pairs: list[tuple[Platform, str]]) -> dict[tuple[Platform, str], dict | None]:
    unique_pairs = list(dict.fromkeys(pairs))
    if not unique_pairs:
        return {}
    results = await asyncio.gather(*(fetch_live_collaborator(p, uid) for p, uid in unique_pairs))
    return dict(zip(unique_pairs, results))


async def fetch_live_collaborators(pairs: list[tuple[Platform, str]]) -> list[dict]:
    resolved = await fetch_live_collaborators_map(pairs)
    return [r for r in resolved.values() if r is not None]


async def upsert_video_entries(db: Session, watch_target: WatchTarget, entries: list) -> int:
    if not entries:
        return 0
    entries = list({entry.external_id: entry for entry in entries}.values())
    existing_items = {
        item.external_id: item
        for item in db.query(ContentItem)
        .join(WatchTarget, ContentItem.watch_target_id == WatchTarget.id)
        .filter(
            WatchTarget.platform == watch_target.platform,
            ContentItem.external_id.in_([entry.external_id for entry in entries]),
        )
        .all()
    }

    newest_published_at = None
    inserted_count = 0
    for entry in entries:
        existing_item = existing_items.get(entry.external_id)
        if existing_item is not None:
            reassign_primary_if_needed(db, existing_item, watch_target)
            continue
        thumbnail_url = getattr(entry, "thumbnail_url", None)
        if thumbnail_url and "_404/404_processing" in thumbnail_url:
            continue
        published_at = to_naive_utc(entry.published_at)
        collaborator_entries = await fetch_collaborator_entries(watch_target.platform, entry.external_id)
        primary_uid = next((uid for uid, is_primary, _role in collaborator_entries if is_primary), None)
        owner_target = watch_target
        if primary_uid and primary_uid != watch_target.external_id:
            tracked_primary = (
                db.query(WatchTarget)
                .filter(
                    WatchTarget.platform == watch_target.platform,
                    WatchTarget.external_id == primary_uid,
                )
                .first()
            )
            if tracked_primary is not None:
                owner_target = tracked_primary
        item = ContentItem(
            source_type=SourceType.watch_target,
            watch_target_id=owner_target.id,
            item_type=ItemType.video,
            external_id=entry.external_id,
            title=entry.title,
            thumbnail_url=thumbnail_url,
            published_at=published_at,
            collaborators=[
                ContentItemCollaborator(
                    platform=watch_target.platform,
                    platform_uid=uid,
                    is_primary=is_primary,
                    role=role,
                )
                for uid, is_primary, role in collaborator_entries
            ],
        )
        try:
            # Concurrent sync jobs may discover the same video between the
            # existence check above and this insert.
            with db.begin_nested():
                db.add(item)
                db.flush()
        except IntegrityError:
            continue
        inserted_count += 1
        if newest_published_at is None or published_at > newest_published_at:
            newest_published_at = published_at

    if newest_published_at is not None:
        creator = watch_target.creator
        if creator.last_content_at is None or newest_published_at > creator.last_content_at:
            creator.last_content_at = newest_published_at
    return inserted_count


async def fetch_and_upsert_videos(db: Session, watch_target: WatchTarget, limit: int = 5) -> int:
    fetcher = PLATFORM_VIDEO_FETCHERS.get(watch_target.platform)
    if fetcher is None:
        watch_target.content_checked_at = utc_now()
        return 0

    try:
        entries = await asyncio.to_thread(fetcher, watch_target, limit)
    except Exception:
        logger.exception(
            "Incremental video fetch failed for %s:%s",
            watch_target.platform.value,
            watch_target.external_id,
        )
        return 0

    inserted_count = await upsert_video_entries(db, watch_target, entries)
    watch_target.content_checked_at = utc_now()
    return inserted_count


async def sync_video_history_batch(db: Session, watch_target: WatchTarget) -> tuple[int, bool]:
    if watch_target.history_sync_cursor == "complete":
        return 0, True

    fetcher = PLATFORM_HISTORY_FETCHERS.get(watch_target.platform)
    if fetcher is None:
        watch_target.history_sync_cursor = "complete"
        watch_target.content_checked_at = utc_now()
        return 0, True

    page = await asyncio.to_thread(fetcher, watch_target, watch_target.history_sync_cursor)
    inserted_count = await upsert_video_entries(db, watch_target, page.entries)

    if page.is_complete:
        watch_target.history_sync_cursor = "complete"
        # Close the small window between the first history page and completion.
        inserted_count += await fetch_and_upsert_videos(db, watch_target, limit=5)
        watch_target.content_checked_at = utc_now()
        return inserted_count, True

    if not page.next_cursor:
        raise RuntimeError("History page did not provide a continuation cursor")
    watch_target.history_sync_cursor = page.next_cursor
    return inserted_count, False


async def sync_target_content(db: Session, watch_target: WatchTarget) -> tuple[int, bool]:
    if watch_target.history_sync_cursor == "complete":
        return await fetch_and_upsert_videos(db, watch_target, limit=5), True
    return await sync_video_history_batch(db, watch_target)


async def fetch_and_upsert_comments(db: Session, content_item: ContentItem) -> None:
    watch_target = content_item.watch_target
    if watch_target is None:
        return

    parsed: list[tuple[str, str | None, str, datetime]] = []
    try:
        if watch_target.platform == Platform.youtube:
            raw_comments = await asyncio.to_thread(youtube_adapter.fetch_comments, content_item.external_id)
            for c in raw_comments:
                published_at = to_naive_utc(youtube_adapter._parse_relative_time(c.published_at))
                parsed.append((c.author, c.author_channel_id, c.content, published_at))
        elif watch_target.platform == Platform.bilibili:
            video = await asyncio.to_thread(bilibili_adapter.fetch_video_details, content_item.external_id)
            if video is not None:
                raw_comments = await asyncio.to_thread(bilibili_adapter.fetch_comments, video.aid)
                for c in raw_comments:
                    parsed.append((c.author, str(c.author_mid), c.content, to_naive_utc(c.published_at)))
    except Exception:
        content_item.comments_synced_at = utc_now()
        return

    existing_keys = {
        (row[0], row[1])
        for row in db.query(Comment.content, Comment.published_at)
        .filter(Comment.content_item_id == content_item.id)
        .all()
    }
    for author_name, author_external_id, content, published_at in parsed:
        if (content, published_at) in existing_keys:
            continue
        db.add(Comment(
            content_item_id=content_item.id,
            author_name=author_name,
            author_external_id=author_external_id,
            content=content,
            published_at=published_at,
        ))

    content_item.comments_synced_at = utc_now()


async def refresh_creator_if_stale(db: Session, creator: Creator) -> None:
    now = utc_now()
    live_stale = [
        wt for wt in creator.watch_targets
        if wt.live_checked_at is None or now - wt.live_checked_at > LIVE_STALE
    ]
    content_stale = [
        wt for wt in creator.watch_targets
        if wt.history_sync_cursor == "complete"
        and (wt.content_checked_at is None or now - wt.content_checked_at > CONTENT_STALE)
    ]
    if live_stale:
        await apply_live_and_stats(live_stale)
    for wt in content_stale:
        await sync_target_content(db, wt)
    if live_stale or content_stale:
        db.commit()


async def fetch_current_stats(content_item: ContentItem) -> tuple[int | None, int | None, int | None] | None:
    watch_target = content_item.watch_target
    if watch_target is None:
        return None
    try:
        if watch_target.platform == Platform.youtube:
            details = await asyncio.to_thread(youtube_adapter.fetch_video_details, content_item.external_id)
            if details is None:
                return None
            return details.view_count, None, None
        if watch_target.platform == Platform.bilibili:
            details = await asyncio.to_thread(bilibili_adapter.fetch_video_details, content_item.external_id)
            if details is None:
                return None
            return details.view_count, details.like_count, details.comment_count
    except Exception:
        return None
    return None


def is_stat_stale(db: Session, content_item_id: int) -> bool:
    latest = (
        db.query(ContentItemStat)
        .filter(ContentItemStat.content_item_id == content_item_id)
        .order_by(ContentItemStat.recorded_at.desc())
        .first()
    )
    return latest is None or utc_now() - latest.recorded_at > ON_VISIT_STAT_STALE


async def snapshot_all_content_stats(
    db: Session,
    progress_callback: Callable[[int, int, ContentItem | None, int], None] | None = None,
) -> None:
    items = (
        db.query(ContentItem)
        .join(WatchTarget, ContentItem.watch_target_id == WatchTarget.id)
        .filter(
            WatchTarget.platform.in_([Platform.youtube, Platform.bilibili]),
            ContentItem.item_type == ItemType.video,
        )
        .options(selectinload(ContentItem.watch_target))
        .all()
    )
    total = len(items)
    succeeded = 0
    if progress_callback:
        progress_callback(0, total, None, succeeded)
    for processed, item in enumerate(items, start=1):
        stats = await fetch_current_stats(item)
        if stats is not None:
            view_count, like_count, comment_count = stats
            db.add(ContentItemStat(
                content_item_id=item.id,
                view_count=view_count,
                like_count=like_count,
                comment_count=comment_count,
                source=StatSource.scheduled,
            ))
            db.commit()
            succeeded += 1
        if progress_callback:
            progress_callback(processed, total, item, succeeded)
        await asyncio.sleep(STAT_SNAPSHOT_DELAY.get(item.watch_target.platform, 1.0))
