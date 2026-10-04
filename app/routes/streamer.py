import asyncio
import re

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session, joinedload, selectinload

from app.adapters import bilibili as bilibili_adapter
from app.adapters import twitch as twitch_adapter
from app.adapters import youtube as youtube_adapter
from app.db import get_db
from app.fetching import apply_live_and_stats, refresh_creator_if_stale
from app.models import ContentItem, Creator, Group, ItemType, Platform, WatchTarget
from app.scheduler import ensure_history_backfill
from app.serializers import (
    MOCK_POSTS,
    PLATFORM_BY_LABEL,
    PLATFORM_LABELS,
    find_group,
    format_count,
    get_collaboration_content_items,
    get_group,
    get_live_link,
    original_image_url,
    proxy_bilibili_image,
    serialize_content_item,
    serialize_person,
)
from app.templating import templates

router = APIRouter()

YOUTUBE_CHANNEL_RE = re.compile(r"youtube\.com/channel/([A-Za-z0-9_-]+)")
BILIBILI_MID_RE = re.compile(r"space\.bilibili\.com/(\d+)")
TWITCH_LOGIN_RE = re.compile(r"twitch\.tv/([A-Za-z0-9_]+)")
CREATOR_VIDEO_PAGE_SIZE = 9


def creator_video_items(db: Session, creator_id: int) -> list[dict]:
    own_items = (
        db.query(ContentItem)
        .join(WatchTarget, ContentItem.watch_target_id == WatchTarget.id)
        .filter(WatchTarget.creator_id == creator_id, ContentItem.item_type == ItemType.video)
        .options(selectinload(ContentItem.watch_target).selectinload(WatchTarget.creator))
        .all()
    )
    collaboration_items = get_collaboration_content_items(db, creator_id)
    unique_items = {item.id: item for item in own_items + collaboration_items}
    content_items = sorted(unique_items.values(), key=lambda item: item.published_at, reverse=True)
    return [serialize_content_item(item) for item in content_items]


async def resolve_external_id(platform: Platform, url: str) -> tuple[str, bool]:
    if platform == Platform.youtube:
        match = YOUTUBE_CHANNEL_RE.search(url)
        if match:
            return match.group(1), True
        try:
            channel_id = await asyncio.to_thread(youtube_adapter.resolve_channel_id, url)
        except Exception:
            channel_id = None
        if channel_id:
            return channel_id, True
        return url.rstrip("/").rsplit("/", 1)[-1], False
    if platform == Platform.bilibili:
        match = BILIBILI_MID_RE.search(url)
        if match:
            return match.group(1), True
        return url.rstrip("/").rsplit("/", 1)[-1], False
    if platform == Platform.twitch:
        match = TWITCH_LOGIN_RE.search(url)
        if match:
            return match.group(1), True
        return url.rstrip("/").rsplit("/", 1)[-1], False
    return url.rstrip("/").rsplit("/", 1)[-1], False


def search_youtube(query: str, limit: int) -> list[dict]:
    results = []
    for channel in youtube_adapter.search_channels(query, limit=limit):
        results.append({
            "platform": "YouTube",
            "display_name": channel.title,
            "url": f"https://www.youtube.com/channel/{channel.channel_id}",
            "followers": channel.subscriber_text or "",
            "avatar_url": channel.avatar_url,
            "avatar_display_url": channel.avatar_url,
        })
    return results


def search_bilibili(query: str, limit: int) -> list[dict]:
    results = []
    for user in bilibili_adapter.search_users(query, limit=limit):
        followers = f"{format_count(user.fans)} 粉絲" if user.fans is not None else ""
        results.append({
            "platform": "Bilibili",
            "display_name": user.name,
            "url": f"https://space.bilibili.com/{user.mid}",
            "followers": followers,
            "follower_count": user.fans,
            "avatar_url": user.avatar_url,
            "avatar_display_url": proxy_bilibili_image(user.avatar_url),
        })
    return results


def search_twitch(query: str, limit: int) -> list[dict]:
    results = []
    for channel in twitch_adapter.search_channels(query, limit=limit):
        results.append({
            "platform": "Twitch",
            "display_name": channel.display_name,
            "url": f"https://www.twitch.tv/{channel.login}",
            "followers": "直播中" if channel.is_live else "",
            "avatar_url": channel.avatar_url,
            "avatar_display_url": channel.avatar_url,
        })
    return results


SEARCH_PROVIDERS = [search_youtube, search_bilibili, search_twitch]


async def search_watch_targets(query: str, limit: int = 5) -> list[dict]:
    tasks = [asyncio.to_thread(provider, query, limit) for provider in SEARCH_PROVIDERS]
    outcomes = await asyncio.gather(*tasks, return_exceptions=True)

    results = []
    for outcome in outcomes:
        if isinstance(outcome, Exception):
            continue
        results.extend(outcome)
    return results


@router.get("/search/accounts")
async def search_accounts(request: Request, q: str = ""):
    query = q.strip()
    results = await search_watch_targets(query) if query else []
    return templates.TemplateResponse(
        "_search_account_results.html",
        {"request": request, "results": results, "query": query},
    )


@router.get("/creators/new-form")
async def creator_new_form(
    request: Request,
    platform: str = "",
    external_id: str = "",
    name: str = "",
    avatar_url: str = "",
    db: Session = Depends(get_db),
):
    groups = db.query(Group).order_by(Group.name).all()
    channel_url = ""
    if platform == "YouTube":
        channel_url = f"https://www.youtube.com/channel/{external_id}"
    elif platform == "Bilibili":
        channel_url = f"https://space.bilibili.com/{external_id}"
    elif platform == "Twitch":
        channel_url = f"https://www.twitch.tv/{external_id}"
    prefill = None
    if platform in PLATFORM_BY_LABEL and external_id:
        prefill = {
            "platform": platform,
            "external_id": external_id,
            "name": name.strip() or external_id,
            "avatar_url": original_image_url(avatar_url),
            "channel_url": channel_url,
        }
    return templates.TemplateResponse(
        "_creator_new_modal.html", {"request": request, "groups": groups, "prefill": prefill}
    )


@router.post("/creators")
async def create_creator(request: Request, db: Session = Depends(get_db)):
    form = await request.form()

    raw_links = []
    for platform_label, account_name, url, avatar_url, follower_count_raw in zip(
        form.getlist("link_platform"),
        form.getlist("link_account_name"),
        form.getlist("link_url"),
        form.getlist("link_avatar_url"),
        form.getlist("link_follower_count"),
    ):
        url = url.strip()
        if not url or platform_label not in PLATFORM_BY_LABEL:
            continue
        platform = PLATFORM_BY_LABEL[platform_label]
        external_id, resolved = await resolve_external_id(platform, url)
        follower_count_raw = follower_count_raw.strip()
        raw_links.append({
            "platform": platform,
            "external_id": external_id,
            "resolved": resolved,
            "account_name": account_name.strip() or None,
            "url": url,
            "avatar_url": original_image_url(avatar_url.strip()) or None,
            "follower_count": int(follower_count_raw) if follower_count_raw.isdigit() else None,
        })

    name = form.get("name", "").strip()
    if not name and raw_links:
        name = raw_links[0]["account_name"] or PLATFORM_LABELS[raw_links[0]["platform"]]
    if not name:
        return Response(status_code=204, headers={"HX-Redirect": "/watchlist"})

    for link in raw_links:
        existing_target = (
            db.query(WatchTarget)
            .filter(
                WatchTarget.platform == link["platform"],
                WatchTarget.external_id == link["external_id"],
            )
            .first()
        )
        if existing_target is not None:
            return Response(
                status_code=204,
                headers={"HX-Redirect": f"/streamer/{existing_target.creator_id}"},
            )

    bio = form.get("bio", "").strip() or None
    group_name = form.get("group", "").strip()
    group = db.query(Group).filter(Group.name == group_name).first() if group_name else None

    creator = Creator(display_name=name, bio=bio, group=group)
    db.add(creator)
    db.flush()

    existing_keys = {(wt.platform, wt.external_id) for wt in db.query(WatchTarget.platform, WatchTarget.external_id).all()}
    seen_keys: set[tuple[Platform, str]] = set()
    created_targets = []
    fetch_targets = []
    for link in raw_links:
        key = (link["platform"], link["external_id"])
        if key in existing_keys or key in seen_keys:
            continue
        seen_keys.add(key)
        wt = WatchTarget(
            creator_id=creator.id,
            platform=link["platform"],
            external_id=link["external_id"],
            channel_url=link["url"],
            account_name=link["account_name"],
            avatar_url=link["avatar_url"],
            follower_count=link["follower_count"],
            position=len(created_targets),
        )
        db.add(wt)
        created_targets.append(wt)
        if link["resolved"]:
            fetch_targets.append(wt)
    db.flush()

    await apply_live_and_stats(fetch_targets)

    if not creator.avatar_url:
        creator.avatar_url = next((wt.avatar_url for wt in created_targets if wt.avatar_url), None)

    db.commit()
    for wt in created_targets:
        ensure_history_backfill(wt.id)
    return Response(status_code=204, headers={"HX-Redirect": f"/streamer/{creator.id}"})


@router.get("/streamer/{creator_id}")
async def streamer_detail(request: Request, creator_id: int, db: Session = Depends(get_db)):
    creator = (
        db.query(Creator)
        .options(joinedload(Creator.watch_targets), joinedload(Creator.group))
        .filter(Creator.id == creator_id)
        .first()
    )
    streamer_items = []
    has_more_videos = False
    if creator is not None:
        await refresh_creator_if_stale(db, creator)
        all_items = creator_video_items(db, creator_id)
        initial_limit = CREATOR_VIDEO_PAGE_SIZE * 2
        streamer_items = all_items[:initial_limit]
        has_more_videos = len(all_items) > initial_limit

    person = serialize_person(creator) if creator else None
    streamer_posts = [post for post in MOCK_POSTS if post.get("creator_id") == creator_id]
    return templates.TemplateResponse(
        "streamer.html",
        {
            "request": request,
            "creator_id": creator_id,
            "person": person,
            "group": find_group(db, get_group(person)) if person else None,
            "live_link": get_live_link(person) if person else None,
            "streamer_items": streamer_items,
            "has_more_videos": has_more_videos,
            "next_video_page": 3,
            "streamer_posts": streamer_posts,
        },
    )


@router.get("/streamer/{creator_id}/videos")
async def streamer_video_page(request: Request, creator_id: int, page: int = 3, db: Session = Depends(get_db)):
    page = max(page, 3)
    all_items = creator_video_items(db, creator_id)
    offset = (page - 1) * CREATOR_VIDEO_PAGE_SIZE
    items = all_items[offset:offset + CREATOR_VIDEO_PAGE_SIZE]
    return templates.TemplateResponse(
        "_streamer_video_items.html",
        {
            "request": request,
            "creator_id": creator_id,
            "streamer_items": items,
            "has_more_videos": len(all_items) > offset + CREATOR_VIDEO_PAGE_SIZE,
            "next_video_page": page + 1,
        },
    )


@router.get("/streamer/{creator_id}/edit-panel")
async def streamer_edit_panel(request: Request, creator_id: int, db: Session = Depends(get_db)):
    creator = (
        db.query(Creator)
        .options(joinedload(Creator.watch_targets))
        .filter(Creator.id == creator_id)
        .first()
    )
    person = serialize_person(creator) if creator else None
    groups = db.query(Group).order_by(Group.name).all()
    return templates.TemplateResponse(
        "_streamer_sidebar_edit.html",
        {"request": request, "person": person, "groups": groups},
    )


@router.post("/streamer/{creator_id}/edit")
async def streamer_edit_submit(request: Request, creator_id: int, db: Session = Depends(get_db)):
    creator = (
        db.query(Creator)
        .options(joinedload(Creator.watch_targets), joinedload(Creator.group))
        .filter(Creator.id == creator_id)
        .first()
    )
    if creator is None:
        return templates.TemplateResponse(
            "_streamer_sidebar.html",
            {"request": request, "person": None, "group": None, "live_link": None},
        )

    form = await request.form()
    old_name = creator.display_name
    new_name = form.get("name", "").strip() or old_name
    creator.display_name = new_name
    creator.bio = form.get("bio", "").strip() or None
    creator.banner_url = form.get("banner_url", "").strip() or None
    creator.avatar_url = original_image_url(form.get("avatar_url", "").strip()) or None
    group_name = form.get("group", "").strip()
    creator.group = db.query(Group).filter(Group.name == group_name).first() if group_name else None

    old_ordered = list(creator.watch_targets)
    old_first_avatar = old_ordered[0].avatar_url if old_ordered else None

    existing_by_key = {(wt.platform, wt.external_id): wt for wt in old_ordered}
    submitted_keys: set[tuple[Platform, str]] = set()
    fetch_targets = []
    ordered_targets = []

    for platform_label, account_name, url, avatar_url, follower_count_raw in zip(
        form.getlist("link_platform"),
        form.getlist("link_account_name"),
        form.getlist("link_url"),
        form.getlist("link_avatar_url"),
        form.getlist("link_follower_count"),
    ):
        url = url.strip()
        if not url or platform_label not in PLATFORM_BY_LABEL:
            continue
        platform = PLATFORM_BY_LABEL[platform_label]
        external_id, resolved = await resolve_external_id(platform, url)
        key = (platform, external_id)
        if key in submitted_keys:
            continue
        submitted_keys.add(key)

        existing = existing_by_key.get(key)
        if existing:
            existing.account_name = account_name.strip() or None
            existing.channel_url = url
            existing.position = len(ordered_targets)
            ordered_targets.append(existing)
            continue

        conflict = db.query(WatchTarget).filter(
            WatchTarget.platform == platform, WatchTarget.external_id == external_id
        ).first()
        if conflict:
            continue

        follower_count_raw = follower_count_raw.strip()
        wt = WatchTarget(
            creator_id=creator.id,
            platform=platform,
            external_id=external_id,
            channel_url=url,
            account_name=account_name.strip() or None,
            avatar_url=original_image_url(avatar_url.strip()) or None,
            follower_count=int(follower_count_raw) if follower_count_raw.isdigit() else None,
            position=len(ordered_targets),
        )
        db.add(wt)
        ordered_targets.append(wt)
        if resolved:
            fetch_targets.append(wt)

    for key, wt in existing_by_key.items():
        if key not in submitted_keys:
            db.delete(wt)

    db.flush()

    await apply_live_and_stats(fetch_targets)

    new_first_avatar = ordered_targets[0].avatar_url if ordered_targets else None
    if not creator.avatar_url:
        creator.avatar_url = next((wt.avatar_url for wt in ordered_targets if wt.avatar_url), None)
    elif creator.avatar_url == old_first_avatar and new_first_avatar != old_first_avatar:
        creator.avatar_url = new_first_avatar

    if new_name != old_name:
        for post in MOCK_POSTS:
            if post.get("creator_id") == creator_id:
                post["author"] = new_name

    db.commit()
    for wt in fetch_targets:
        ensure_history_backfill(wt.id)
    db.refresh(creator)

    person = serialize_person(creator)
    return templates.TemplateResponse(
        "_streamer_sidebar.html",
        {
            "request": request,
            "person": person,
            "group": find_group(db, get_group(person)),
            "live_link": get_live_link(person),
        },
    )
