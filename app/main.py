import asyncio
import re
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, urlparse

import requests
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session, joinedload, selectinload

from app.adapters import bilibili as bilibili_adapter
from app.adapters import twitch as twitch_adapter
from app.adapters import youtube as youtube_adapter
from app.db import get_db
from app.fetching import (
    COMMENTS_STALE,
    apply_live_and_stats,
    fetch_and_upsert_comments,
    fetch_and_upsert_videos,
    refresh_creator_if_stale,
    to_naive_utc,
    utc_now,
)
from app.models import Comment, ContentItem, Creator, Group, ItemType, Platform, SourceType, WatchTarget
from app.scheduler import start_scheduler, stop_scheduler

BASE_DIR = Path(__file__).resolve().parent


@asynccontextmanager
async def lifespan(app: FastAPI):
    start_scheduler()
    yield
    stop_scheduler()


app = FastAPI(title="ANONYMIRR", lifespan=lifespan)


@app.middleware("http")
async def add_referrer_policy(request: Request, call_next):
    response = await call_next(request)
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
templates = Jinja2Templates(directory=BASE_DIR / "templates")

PLATFORM_LABELS = {
    Platform.youtube: "YouTube",
    Platform.bilibili: "Bilibili",
    Platform.twitch: "Twitch",
    Platform.tiktok: "TikTok",
}
PLATFORM_BY_LABEL = {label: platform for platform, label in PLATFORM_LABELS.items()}
FOLLOWER_SUFFIX = {
    Platform.youtube: "訂閱",
    Platform.bilibili: "粉絲",
    Platform.twitch: "關注",
    Platform.tiktok: "粉絲",
}

YOUTUBE_CHANNEL_RE = re.compile(r"youtube\.com/channel/([A-Za-z0-9_-]+)")
BILIBILI_MID_RE = re.compile(r"space\.bilibili\.com/(\d+)")
TWITCH_LOGIN_RE = re.compile(r"twitch\.tv/([A-Za-z0-9_]+)")

BILIBILI_IMAGE_HOSTS = {"i0.hdslb.com", "i1.hdslb.com", "i2.hdslb.com", "i2.hdslb.net"}


def proxy_bilibili_image(url: str | None) -> str | None:
    if not url:
        return url
    if urlparse(url).hostname in BILIBILI_IMAGE_HOSTS:
        return f"/img-proxy?url={quote(url, safe='')}"
    return url


@app.get("/img-proxy")
async def img_proxy(url: str):
    if urlparse(url).hostname not in BILIBILI_IMAGE_HOSTS:
        raise HTTPException(status_code=400, detail="unsupported host")
    try:
        resp = await asyncio.to_thread(requests.get, url, timeout=10)
        resp.raise_for_status()
    except Exception:
        raise HTTPException(status_code=502, detail="upstream fetch failed")
    return Response(content=resp.content, media_type=resp.headers.get("content-type", "image/jpeg"))


def get_live_link(person):
    return next((link for link in person.get("links", []) if link.get("is_live")), None)


MOCK_POSTS = [
    {
        "id": 1,
        "platform": "Bilibili",
        "author": "某某Vtuber",
        "creator_id": 1,
        "content": "今天狀態不錯,晚上八點加開一場,大家記得來玩!",
        "published_at": "1 小時前",
        "minutes_ago": 60,
    },
    {
        "id": 2,
        "platform": "YouTube",
        "author": "某某頻道",
        "creator_id": 2,
        "content": "新影片正在剪輯中,預計這週五上架,敬請期待。",
        "published_at": "3 小時前",
        "minutes_ago": 180,
    },
    {
        "id": 3,
        "platform": "Twitch",
        "author": "某某遊戲台",
        "creator_id": 3,
        "content": "感謝昨天來看排位的大家,今天繼續衝分!",
        "published_at": "5 小時前",
        "minutes_ago": 300,
    },
    {
        "id": 4,
        "platform": "Bilibili",
        "author": "某某美食",
        "creator_id": 6,
        "content": "今天試做的甜點失敗了,下次再挑戰一次(笑",
        "published_at": "昨天",
        "minutes_ago": 1440,
    },
    {
        "id": 5,
        "platform": "YouTube",
        "author": "某某音樂",
        "creator_id": 5,
        "content": "新曲封面搶先看,正式版下週公開。",
        "published_at": "昨天",
        "minutes_ago": 1440,
    },
]

MOCK_COMMENTS = {
    1: [
        {"author": "路人甲", "content": "晚上見!", "published_at": "50 分鐘前"},
        {"author": "路人乙", "content": "已經在等了", "published_at": "45 分鐘前"},
    ],
    2: [
        {"author": "路人丙", "content": "期待新影片", "published_at": "2 小時前"},
    ],
    3: [
        {"author": "路人丁", "content": "加油上分!", "published_at": "4 小時前"},
        {"author": "路人戊", "content": "昨天玩得很爽", "published_at": "3 小時前"},
    ],
}

def format_count(n: int) -> str:
    if n >= 10000:
        return f"{n / 10000:.1f}萬"
    return f"{n:,}"


def format_follower_count(watch_target: WatchTarget) -> str | None:
    if watch_target.follower_count is None:
        return None
    suffix = FOLLOWER_SUFFIX.get(watch_target.platform, "")
    return f"{format_count(watch_target.follower_count)} {suffix}".strip()


def format_relative_time(dt: datetime) -> str:
    minutes = max(0, int((utc_now() - dt).total_seconds() // 60))
    if minutes < 1:
        return "現在"
    if minutes < 60:
        return f"{minutes} 分鐘前"
    hours = minutes // 60
    if hours < 24:
        return f"{hours} 小時前"
    days = hours // 24
    if days == 1:
        return "昨天"
    if days < 7:
        return f"{days} 天前"
    weeks = days // 7
    if weeks < 5:
        return f"{weeks} 週前"
    return dt.strftime("%Y/%m/%d")


def minutes_ago(dt: datetime) -> int:
    return max(0, int((utc_now() - dt).total_seconds() // 60))


def serialize_link(watch_target: WatchTarget) -> dict:
    link = {
        "platform": PLATFORM_LABELS[watch_target.platform],
        "account_name": watch_target.account_name,
        "url": watch_target.channel_url,
        "avatar_url": proxy_bilibili_image(watch_target.avatar_url),
        "follower_count": format_follower_count(watch_target),
    }
    if watch_target.is_live:
        link["is_live"] = True
        link["live_title"] = watch_target.live_title or ""
        link["live_thumbnail_url"] = proxy_bilibili_image(watch_target.live_thumbnail_url)
    return link


def serialize_content_item(item: ContentItem) -> dict:
    watch_target = item.watch_target
    creator = watch_target.creator if watch_target else None
    return {
        "id": item.id,
        "platform": PLATFORM_LABELS[watch_target.platform] if watch_target else "",
        "title": item.title,
        "url": item.url,
        "thumbnail_url": proxy_bilibili_image(item.thumbnail_url),
        "author": creator.display_name if creator else "",
        "creator_id": creator.id if creator else None,
        "published_at": format_relative_time(item.published_at),
        "published_at_exact": item.published_at.strftime("%Y/%m/%d %H:%M"),
        "minutes_ago": minutes_ago(item.published_at),
        "is_live": item.is_live,
    }


def serialize_person(creator: Creator) -> dict:
    avatar_url = creator.avatar_url or next(
        (wt.avatar_url for wt in creator.watch_targets if wt.avatar_url), None
    )
    return {
        "id": creator.id,
        "name": creator.display_name,
        "bio": creator.bio,
        "avatar_url": proxy_bilibili_image(avatar_url),
        "banner_url": creator.banner_url,
        "group": creator.group.name if creator.group else None,
        "updated_at": creator.last_content_at.strftime("%Y-%m-%d") if creator.last_content_at else None,
        "links": [serialize_link(wt) for wt in creator.watch_targets],
    }


def build_live_streamers(db: Session) -> list[dict]:
    live_targets = (
        db.query(WatchTarget)
        .filter(WatchTarget.is_live.is_(True))
        .options(joinedload(WatchTarget.creator))
        .order_by(WatchTarget.creator_id)
        .all()
    )
    seen_creator_ids: set[int] = set()
    result = []
    for wt in live_targets:
        if wt.creator_id in seen_creator_ids:
            continue
        seen_creator_ids.add(wt.creator_id)
        result.append({
            "id": wt.creator_id,
            "name": wt.creator.display_name,
            "live_title": wt.live_title or "",
            "avatar_url": proxy_bilibili_image(wt.creator.avatar_url or wt.avatar_url),
            "live_thumbnail_url": proxy_bilibili_image(wt.live_thumbnail_url),
        })
    return result


@app.get("/")
async def home(request: Request, db: Session = Depends(get_db)):
    live_streamers = build_live_streamers(db)
    recent_items = (
        db.query(ContentItem)
        .filter(ContentItem.item_type == ItemType.video)
        .options(selectinload(ContentItem.watch_target).selectinload(WatchTarget.creator))
        .order_by(ContentItem.published_at.desc())
        .limit(20)
        .all()
    )
    today_items = [serialize_content_item(item) for item in recent_items]
    return templates.TemplateResponse(
        "home.html",
        {
            "request": request,
            "live_streamers": live_streamers,
            "today_items": today_items,
            "today_posts": MOCK_POSTS,
        },
    )


@app.get("/live")
async def live(request: Request, streamer: str | None = None, db: Session = Depends(get_db)):
    live_streamers = build_live_streamers(db)
    return templates.TemplateResponse(
        "live.html",
        {
            "request": request,
            "live_streamers": live_streamers,
            "selected_streamer": streamer,
        },
    )


def get_group(person):
    return person.get("group") or "未分組"


def find_group(db: Session, name: str) -> dict:
    group = db.query(Group).filter(Group.name == name).first()
    if group:
        return {"name": group.name, "pic": group.pic}
    return {"name": name or "未分組", "pic": None}


def augment_with_live_platform(people):
    result = []
    for person in people:
        entry = dict(person)
        live_link = get_live_link(person)
        if live_link:
            entry["live_platform"] = live_link["platform"].lower()
        result.append(entry)
    return result


def build_watchlist_people(db: Session, group: str | None = None) -> list[dict]:
    query = db.query(Creator).options(joinedload(Creator.watch_targets))
    if group is not None:
        query = query.join(Group, Creator.group_id == Group.id).filter(Group.name == group)
    people = [serialize_person(c) for c in query.all()]
    return augment_with_live_platform(people)


@app.get("/watchlist")
async def watchlist(request: Request, db: Session = Depends(get_db)):
    groups_db = db.query(Group).order_by(Group.name).all()
    groups = [
        {"name": g.name, "pic": g.pic, "members": build_watchlist_people(db, g.name)}
        for g in groups_db
    ]
    ungrouped = (
        db.query(Creator)
        .filter(Creator.group_id.is_(None))
        .options(joinedload(Creator.watch_targets))
        .all()
    )
    if ungrouped:
        groups.append(
            {"name": "未分組", "pic": None, "members": augment_with_live_platform([serialize_person(c) for c in ungrouped])}
        )
    return templates.TemplateResponse(
        "watchlist_groups.html", {"request": request, "groups": groups}
    )


@app.get("/watchlist/{group_name}")
async def watchlist_group(request: Request, group_name: str, db: Session = Depends(get_db)):
    if group_name == "未分組":
        people = augment_with_live_platform([
            serialize_person(c)
            for c in db.query(Creator)
            .filter(Creator.group_id.is_(None))
            .options(joinedload(Creator.watch_targets))
            .all()
        ])
    else:
        people = build_watchlist_people(db, group_name)
    return templates.TemplateResponse(
        "overview.html",
        {"request": request, "people": people, "group_name": group_name},
    )


@app.get("/watchlist/groups/new-form")
async def group_new_form(request: Request):
    return templates.TemplateResponse("_group_new_modal.html", {"request": request})


@app.post("/watchlist/groups")
async def create_group(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    name = form.get("name", "").strip()
    pic = form.get("pic", "").strip() or None
    if name and not db.query(Group).filter(Group.name == name).first():
        db.add(Group(name=name, pic=pic))
        db.commit()
    return Response(status_code=204, headers={"HX-Redirect": "/watchlist"})


@app.get("/watchlist/groups/{group_name}/edit-form")
async def group_edit_form(request: Request, group_name: str, db: Session = Depends(get_db)):
    group = db.query(Group).filter(Group.name == group_name).first()
    if group is None:
        return Response(status_code=204)
    return templates.TemplateResponse("_group_edit_modal.html", {"request": request, "group": group})


@app.post("/watchlist/groups/{group_name}/edit")
async def group_edit_submit(request: Request, group_name: str, db: Session = Depends(get_db)):
    group = db.query(Group).filter(Group.name == group_name).first()
    if group is None:
        return Response(status_code=204, headers={"HX-Redirect": "/watchlist"})

    form = await request.form()
    new_name = form.get("name", "").strip()
    pic = form.get("pic", "").strip() or None

    if new_name and (new_name == group.name or not db.query(Group).filter(Group.name == new_name).first()):
        group.name = new_name
    group.pic = pic
    db.commit()

    return Response(status_code=204, headers={"HX-Redirect": f"/watchlist/{quote(group.name)}"})


@app.post("/watchlist/groups/{group_name}/delete")
async def group_delete(group_name: str, db: Session = Depends(get_db)):
    group = db.query(Group).filter(Group.name == group_name).first()
    if group is not None:
        db.delete(group)
        db.commit()
    return Response(status_code=204)


@app.get("/creators/new-form")
async def creator_new_form(request: Request, db: Session = Depends(get_db)):
    groups = db.query(Group).order_by(Group.name).all()
    return templates.TemplateResponse(
        "_creator_new_modal.html", {"request": request, "groups": groups}
    )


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


@app.post("/creators")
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
            "avatar_url": avatar_url.strip() or None,
            "follower_count": int(follower_count_raw) if follower_count_raw.isdigit() else None,
        })

    name = form.get("name", "").strip()
    if not name and raw_links:
        name = raw_links[0]["account_name"] or PLATFORM_LABELS[raw_links[0]["platform"]]
    if not name:
        return Response(status_code=204, headers={"HX-Redirect": "/watchlist"})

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
    return Response(status_code=204, headers={"HX-Redirect": f"/streamer/{creator.id}"})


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


@app.get("/search/accounts")
async def search_accounts(request: Request, q: str = ""):
    query = q.strip()
    results = await search_watch_targets(query) if query else []
    return templates.TemplateResponse(
        "_search_account_results.html",
        {"request": request, "results": results, "query": query},
    )


@app.get("/settings")
async def settings(request: Request):
    return templates.TemplateResponse("settings.html", {"request": request})


def recent_content_items(db: Session, limit: int = 30) -> list[dict]:
    items = (
        db.query(ContentItem)
        .filter(ContentItem.item_type == ItemType.video)
        .options(selectinload(ContentItem.watch_target).selectinload(WatchTarget.creator))
        .order_by(ContentItem.published_at.desc())
        .limit(limit)
        .all()
    )
    return [serialize_content_item(item) for item in items]


@app.get("/feed")
async def feed(request: Request, db: Session = Depends(get_db)):
    feed_entries = [{"type": "post", **post} for post in MOCK_POSTS] + [
        {"type": "video", **item} for item in recent_content_items(db)
    ]
    feed_entries.sort(key=lambda entry: entry["minutes_ago"])
    return templates.TemplateResponse(
        "feed.html", {"request": request, "entries": feed_entries}
    )


@app.get("/favorites")
async def favorites(request: Request, db: Session = Depends(get_db)):
    entries = [{"type": "post", **post} for post in MOCK_POSTS] + [
        {"type": "video", **item} for item in recent_content_items(db)
    ]
    entries.sort(key=lambda entry: entry["minutes_ago"])
    return templates.TemplateResponse(
        "favorites.html", {"request": request, "entries": entries}
    )


@app.get("/streamer/{creator_id}")
async def streamer_detail(request: Request, creator_id: int, db: Session = Depends(get_db)):
    creator = (
        db.query(Creator)
        .options(joinedload(Creator.watch_targets), joinedload(Creator.group))
        .filter(Creator.id == creator_id)
        .first()
    )
    streamer_items = []
    if creator is not None:
        await refresh_creator_if_stale(db, creator)
        content_items = (
            db.query(ContentItem)
            .join(WatchTarget, ContentItem.watch_target_id == WatchTarget.id)
            .filter(WatchTarget.creator_id == creator_id, ContentItem.item_type == ItemType.video)
            .options(selectinload(ContentItem.watch_target).selectinload(WatchTarget.creator))
            .order_by(ContentItem.published_at.desc())
            .all()
        )
        streamer_items = [serialize_content_item(item) for item in content_items]

    person = serialize_person(creator) if creator else None
    streamer_posts = [post for post in MOCK_POSTS if post.get("creator_id") == creator_id]
    return templates.TemplateResponse(
        "streamer.html",
        {
            "request": request,
            "person": person,
            "group": find_group(db, get_group(person)) if person else None,
            "live_link": get_live_link(person) if person else None,
            "streamer_items": streamer_items,
            "streamer_posts": streamer_posts,
        },
    )


@app.get("/streamer/{creator_id}/edit-panel")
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


@app.post("/streamer/{creator_id}/edit")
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
    creator.avatar_url = form.get("avatar_url", "").strip() or None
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
            avatar_url=avatar_url.strip() or None,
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


@app.get("/video/{item_id}")
async def video_detail(request: Request, item_id: int, db: Session = Depends(get_db)):
    content_item = (
        db.query(ContentItem)
        .filter(ContentItem.id == item_id)
        .options(selectinload(ContentItem.watch_target).selectinload(WatchTarget.creator))
        .first()
    )
    item = None
    comments = []
    if content_item is not None:
        now = utc_now()
        if content_item.comments_synced_at is None or now - content_item.comments_synced_at > COMMENTS_STALE:
            await fetch_and_upsert_comments(db, content_item)
            db.commit()

        item = serialize_content_item(content_item)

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
            item["description"] = getattr(details, "description", None)
            view_count = getattr(details, "view_count", None)
            item["view_count"] = format_count(view_count) if view_count is not None else None
            like_count = getattr(details, "like_count", None)
            item["like_count"] = format_count(like_count) if like_count is not None else None

        comment_rows = (
            db.query(Comment)
            .filter(Comment.content_item_id == content_item.id)
            .order_by(Comment.published_at.desc())
            .all()
        )
        comments = [
            {
                "author": c.author_name,
                "content": c.content,
                "published_at": format_relative_time(c.published_at),
            }
            for c in comment_rows
        ]

    return templates.TemplateResponse(
        "video.html", {"request": request, "item": item, "comments": comments, "stats": []}
    )


@app.get("/post/{post_id}")
async def post_detail(request: Request, post_id: int):
    post = next((p for p in MOCK_POSTS if p["id"] == post_id), None)
    comments = MOCK_COMMENTS.get(post_id, [])
    return templates.TemplateResponse(
        "post.html", {"request": request, "post": post, "comments": comments}
    )
