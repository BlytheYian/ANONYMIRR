import asyncio

from fastapi import APIRouter, BackgroundTasks, Depends, Request
from sqlalchemy.orm import Session, selectinload

from app.adapters import bilibili as bilibili_adapter
from app.adapters import youtube as youtube_adapter
from app.db import SessionLocal, get_db
from app.fetching import COMMENTS_STALE, fetch_and_upsert_comments, fetch_collaborator_entries, fetch_live_collaborators_map, is_stat_stale, utc_now
from app.models import Comment, ContentItem, ContentItemCollaborator, ContentItemStat, Favorite, Platform, StatSource, WatchTarget
from app.serializers import (
    format_count,
    format_relative_time,
    get_collaborator_creators,
    get_untracked_collaborators,
    PLATFORM_LABELS,
    proxy_bilibili_image,
    serialize_content_item,
)
from app.templating import templates

router = APIRouter()


async def _sync_comments_background(content_item_id: int) -> None:
    db = SessionLocal()
    try:
        content_item = db.query(ContentItem).filter(ContentItem.id == content_item_id).first()
        if content_item is None:
            return
        await fetch_and_upsert_comments(db, content_item)
        db.commit()
    finally:
        db.close()


def _synced_marker(content_item: ContentItem) -> str:
    return content_item.comments_synced_at.isoformat() if content_item.comments_synced_at else ""


def _load_comments(db: Session, content_item_id: int) -> list[dict]:
    comment_rows = (
        db.query(Comment)
        .filter(Comment.content_item_id == content_item_id)
        .order_by(Comment.published_at.desc())
        .all()
    )
    return [
        {
            "author": c.author_name,
            "content": c.content,
            "published_at": format_relative_time(c.published_at),
        }
        for c in comment_rows
    ]


@router.get("/video/{item_id}/comments-panel")
async def video_comments_panel(request: Request, item_id: int, since: str = "", db: Session = Depends(get_db)):
    content_item = db.query(ContentItem).filter(ContentItem.id == item_id).first()
    if content_item is None:
        return templates.TemplateResponse(
            "_video_comments_panel.html",
            {"request": request, "comments": [], "pending": False, "since": since, "item_id": item_id},
        )

    pending = _synced_marker(content_item) == since
    return templates.TemplateResponse(
        "_video_comments_panel.html",
        {
            "request": request,
            "comments": _load_comments(db, content_item.id),
            "pending": pending,
            "since": since,
            "item_id": item_id,
        },
    )


@router.get("/video/{item_id}")
async def video_detail(request: Request, item_id: int, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    content_item = (
        db.query(ContentItem)
        .filter(ContentItem.id == item_id)
        .options(selectinload(ContentItem.watch_target).selectinload(WatchTarget.creator))
        .first()
    )
    item = None
    comments = []
    comments_pending = False
    comments_since = ""
    stats = []
    available_metrics = []
    if content_item is not None:
        now = utc_now()
        comments_since = _synced_marker(content_item)
        if content_item.comments_synced_at is None or now - content_item.comments_synced_at > COMMENTS_STALE:
            comments_pending = True
            background_tasks.add_task(_sync_comments_background, content_item.id)

        item = serialize_content_item(content_item)
        item["is_favorited"] = (
            db.query(Favorite).filter(Favorite.content_item_id == content_item.id).first() is not None
        )
        if content_item.watch_target and content_item.watch_target.platform == Platform.bilibili:
            fresh_entries = await fetch_collaborator_entries(Platform.bilibili, content_item.external_id)
            if fresh_entries:
                existing_rows = {
                    (row.platform, row.platform_uid): row
                    for row in db.query(ContentItemCollaborator)
                    .filter(ContentItemCollaborator.content_item_id == content_item.id)
                    .all()
                }
                for platform_uid, is_primary, role in fresh_entries:
                    row = existing_rows.get((Platform.bilibili, platform_uid))
                    if row is None:
                        row = ContentItemCollaborator(
                            content_item_id=content_item.id,
                            platform=Platform.bilibili,
                            platform_uid=platform_uid,
                        )
                        db.add(row)
                    row.is_primary = is_primary
                    row.role = role
                db.commit()

        tracked_people = get_collaborator_creators(db, [content_item.id]).get(content_item.id, [])
        untracked_pairs = get_untracked_collaborators(db, [content_item.id]).get(content_item.id, [])
        live_people = await fetch_live_collaborators_map(untracked_pairs)
        collaborator_rows = (
            db.query(ContentItemCollaborator)
            .filter(ContentItemCollaborator.content_item_id == content_item.id)
            .all()
        )
        role_by_account = {
            (row.platform, row.platform_uid): (row.is_primary, row.role)
            for row in collaborator_rows
        }

        participants = []
        seen_accounts = set()
        for person in tracked_people:
            platform = next((p for p, label in PLATFORM_LABELS.items() if label == person["platform"]), None)
            account_key = (platform, person["platform_uid"])
            seen_accounts.add(account_key)
            person["is_primary"], stored_role = role_by_account.get(
                account_key, (person["is_primary"], None)
            )
            person["role"] = stored_role or ("主投稿者" if person["is_primary"] else "合作成員")
            participants.append(person)

        for platform, platform_uid in untracked_pairs:
            if (platform, platform_uid) in seen_accounts:
                continue
            live_person = live_people.get((platform, platform_uid)) or {}
            channel_url = {
                Platform.youtube: f"https://www.youtube.com/channel/{platform_uid}",
                Platform.bilibili: f"https://space.bilibili.com/{platform_uid}",
                Platform.twitch: f"https://www.twitch.tv/{platform_uid}",
            }.get(platform, "")
            is_primary, stored_role = role_by_account.get((platform, platform_uid), (False, None))
            participants.append({
                "id": None,
                "name": live_person.get("name") or platform_uid,
                "avatar_url": proxy_bilibili_image(live_person.get("avatar_url")),
                "raw_avatar_url": live_person.get("avatar_url"),
                "is_primary": is_primary,
                "role": stored_role or ("主投稿者" if is_primary else "合作成員"),
                "platform": PLATFORM_LABELS[platform],
                "platform_uid": platform_uid,
                "channel_url": channel_url,
            })

        owner = content_item.watch_target
        owner_key = (owner.platform, owner.external_id) if owner else None
        if owner and owner_key not in seen_accounts:
            has_primary = any(person["is_primary"] for person in participants)
            participants.append({
                "id": item["creator_id"],
                "name": item["author"],
                "avatar_url": item["author_avatar_url"],
                "raw_avatar_url": owner.creator.avatar_url if owner.creator else None,
                "is_primary": not has_primary,
                "role": "合作成員" if has_primary else "主投稿者",
                "platform": PLATFORM_LABELS[owner.platform],
                "platform_uid": owner.external_id,
                "channel_url": owner.channel_url,
            })

        participants.sort(key=lambda person: (not person["is_primary"], person["name"].casefold()))
        primary = next((person for person in participants if person["is_primary"] and person["id"]), None)
        if primary:
            item["creator_id"] = primary["id"]
            item["author"] = primary["name"]
            item["author_avatar_url"] = primary["avatar_url"]
        item["participants"] = participants
        item["collaborators"] = [person for person in participants if person["id"] != item["creator_id"]]

        watch_target = content_item.watch_target
        details = None
        try:
            if watch_target and watch_target.platform == Platform.youtube:
                details = await asyncio.to_thread(youtube_adapter.fetch_video_details, content_item.external_id)
            elif watch_target and watch_target.platform == Platform.bilibili:
                details = await asyncio.to_thread(bilibili_adapter.fetch_video_details, content_item.external_id)
        except Exception:
            details = None

        if details is not None:
            view_count = getattr(details, "view_count", None)
            like_count = getattr(details, "like_count", None)
            comment_count = getattr(details, "comment_count", None)
            item["description"] = getattr(details, "description", None)
            item["view_count"] = format_count(view_count) if view_count is not None else None
            item["like_count"] = format_count(like_count) if like_count is not None else None

            if is_stat_stale(db, content_item.id):
                db.add(ContentItemStat(
                    content_item_id=content_item.id,
                    view_count=view_count,
                    like_count=like_count,
                    comment_count=comment_count,
                    source=StatSource.on_visit,
                ))
                db.commit()

        stat_rows = (
            db.query(ContentItemStat)
            .filter(ContentItemStat.content_item_id == content_item.id)
            .order_by(ContentItemStat.recorded_at.asc())
            .all()
        )
        stats = [
            {
                "date": row.recorded_at.strftime("%m/%d"),
                "views": row.view_count or 0,
                "likes": row.like_count or 0,
                "comments": row.comment_count or 0,
            }
            for row in stat_rows
        ]
        available_metrics = []
        if any(row.view_count is not None for row in stat_rows):
            available_metrics.append("views")
        if any(row.like_count is not None for row in stat_rows):
            available_metrics.append("likes")
        if any(row.comment_count is not None for row in stat_rows):
            available_metrics.append("comments")

        comments = _load_comments(db, content_item.id)

    return templates.TemplateResponse(
        "video.html",
        {
            "request": request,
            "item": item,
            "comments": comments,
            "pending": comments_pending,
            "since": comments_since,
            "item_id": item_id,
            "stats": stats,
            "available_metrics": available_metrics,
        },
    )
