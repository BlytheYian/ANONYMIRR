import asyncio
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.adapters import bilibili as bilibili_adapter
from app.adapters import twitch as twitch_adapter
from app.adapters import youtube as youtube_adapter
from app.models import Comment, ContentItem, Creator, ItemType, Platform, SourceType, WatchTarget

LIVE_STALE = timedelta(minutes=2)
CONTENT_STALE = timedelta(minutes=10)
COMMENTS_STALE = timedelta(minutes=5)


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
            stats = await asyncio.to_thread(youtube_adapter.fetch_channel_stats, wt.external_id)
        except Exception:
            stats = None
        if stats:
            if stats.subscriber_count is not None:
                wt.follower_count = stats.subscriber_count
            if stats.avatar_url:
                wt.avatar_url = stats.avatar_url
        try:
            status = await asyncio.to_thread(youtube_adapter.fetch_live_status, wt.external_id)
        except Exception:
            return
        wt.is_live = status.is_live
        wt.live_title = status.live_title if status.is_live else None
        wt.live_checked_at = utc_now()
        if status.is_live and status.video_id:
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
    Platform.youtube: lambda wt: youtube_adapter.fetch_recent_videos(wt.external_id),
    Platform.bilibili: lambda wt: bilibili_adapter.fetch_recent_videos(int(wt.external_id)),
    Platform.twitch: lambda wt: twitch_adapter.fetch_recent_videos(wt.external_id),
}


async def fetch_and_upsert_videos(db: Session, watch_target: WatchTarget) -> None:
    fetcher = PLATFORM_VIDEO_FETCHERS.get(watch_target.platform)
    if fetcher is None:
        watch_target.content_checked_at = utc_now()
        return

    try:
        entries = await asyncio.to_thread(fetcher, watch_target)
    except Exception:
        watch_target.content_checked_at = utc_now()
        return

    existing_external_ids = {
        row[0]
        for row in db.query(ContentItem.external_id)
        .filter(ContentItem.watch_target_id == watch_target.id)
        .all()
    }

    newest_published_at = None
    for entry in entries:
        if entry.external_id in existing_external_ids:
            continue
        thumbnail_url = getattr(entry, "thumbnail_url", None)
        if thumbnail_url and "_404/404_processing" in thumbnail_url:
            continue
        published_at = to_naive_utc(entry.published_at)
        db.add(ContentItem(
            source_type=SourceType.watch_target,
            watch_target_id=watch_target.id,
            item_type=ItemType.video,
            external_id=entry.external_id,
            title=entry.title,
            url=entry.url,
            thumbnail_url=thumbnail_url,
            published_at=published_at,
        ))
        if newest_published_at is None or published_at > newest_published_at:
            newest_published_at = published_at

    watch_target.content_checked_at = utc_now()
    if newest_published_at is not None:
        creator = watch_target.creator
        if creator.last_content_at is None or newest_published_at > creator.last_content_at:
            creator.last_content_at = newest_published_at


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
        if wt.content_checked_at is None or now - wt.content_checked_at > CONTENT_STALE
    ]
    if live_stale:
        await apply_live_and_stats(live_stale)
    for wt in content_stale:
        await fetch_and_upsert_videos(db, wt)
    if live_stale or content_stale:
        db.commit()
