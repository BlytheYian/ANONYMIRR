from datetime import datetime
from urllib.parse import parse_qs, quote, urlparse

from sqlalchemy.orm import Session, aliased, joinedload, selectinload

from app.fetching import utc_now
from app.models import Comment, ContentItem, ContentItemCollaborator, Creator, Group, ItemType, Platform, WatchTarget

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

BILIBILI_IMAGE_HOSTS = {"i0.hdslb.com", "i1.hdslb.com", "i2.hdslb.com", "i2.hdslb.net"}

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


def proxy_bilibili_image(url: str | None) -> str | None:
    if not url:
        return url
    if urlparse(url).hostname in BILIBILI_IMAGE_HOSTS:
        return f"/img-proxy?url={quote(url, safe='')}"
    return url


def original_image_url(url: str | None) -> str | None:
    """Return the upstream URL if a display-only image proxy URL was submitted."""
    if not url:
        return url
    parsed = urlparse(url)
    if parsed.path == "/img-proxy":
        upstream = parse_qs(parsed.query).get("url", [None])[0]
        return upstream or url
    return url


def get_live_link(person):
    return next((link for link in person.get("links", []) if link.get("is_live")), None)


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


def build_video_embed_url(platform: Platform, external_id: str) -> str | None:
    if platform == Platform.youtube:
        return f"https://www.youtube.com/embed/{external_id}"
    if platform == Platform.bilibili:
        return f"https://player.bilibili.com/player.html?bvid={external_id}&page=1&high_quality=1&danmaku=0"
    if platform == Platform.twitch:
        return f"https://player.twitch.tv/?video={external_id}&autoplay=false"
    return None


def build_live_embed_url(watch_target: WatchTarget) -> str | None:
    if watch_target.platform == Platform.youtube:
        if not watch_target.live_video_id:
            return None
        return f"https://www.youtube.com/embed/{watch_target.live_video_id}?autoplay=1"
    if watch_target.platform == Platform.bilibili:
        if not watch_target.live_room_id:
            return None
        return f"https://www.bilibili.com/blackboard/live/live-mobile-playerV3.html?roomId={watch_target.live_room_id}&danmaku=0"
    if watch_target.platform == Platform.twitch:
        return f"https://player.twitch.tv/?channel={watch_target.external_id}&autoplay=true"
    return None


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
        "thumbnail_url": proxy_bilibili_image(item.thumbnail_url),
        "author": creator.display_name if creator else "",
        "author_avatar_url": proxy_bilibili_image(creator.avatar_url) if creator else None,
        "creator_id": creator.id if creator else None,
        "published_at": format_relative_time(item.published_at),
        "published_at_exact": item.published_at.strftime("%Y/%m/%d %H:%M"),
        "minutes_ago": minutes_ago(item.published_at),
        "is_live": item.is_live,
        "embed_url": build_video_embed_url(watch_target.platform, item.external_id) if watch_target else None,
    }


def get_collaborator_creators(db: Session, content_item_ids: list[int]) -> dict[int, list[dict]]:
    if not content_item_ids:
        return {}
    rows = (
        db.query(
            ContentItemCollaborator.content_item_id,
            Creator.id,
            Creator.display_name,
            Creator.avatar_url,
            ContentItemCollaborator.is_primary,
            WatchTarget.platform,
            WatchTarget.external_id,
            WatchTarget.channel_url,
        )
        .join(
            WatchTarget,
            (WatchTarget.platform == ContentItemCollaborator.platform)
            & (WatchTarget.external_id == ContentItemCollaborator.platform_uid),
        )
        .join(Creator, Creator.id == WatchTarget.creator_id)
        .filter(ContentItemCollaborator.content_item_id.in_(content_item_ids))
        .distinct()
        .order_by(ContentItemCollaborator.content_item_id, ContentItemCollaborator.is_primary.desc(), Creator.id)
        .all()
    )
    result: dict[int, list[dict]] = {}
    for content_item_id, creator_id, display_name, avatar_url, is_primary, platform, platform_uid, channel_url in rows:
        result.setdefault(content_item_id, []).append({
            "id": creator_id,
            "name": display_name,
            "avatar_url": proxy_bilibili_image(avatar_url),
            "raw_avatar_url": original_image_url(avatar_url),
            "is_primary": is_primary,
            "platform": PLATFORM_LABELS[platform],
            "platform_uid": platform_uid,
            "channel_url": channel_url,
        })
    return result


def get_untracked_collaborators(db: Session, content_item_ids: list[int]) -> dict[int, list[tuple[Platform, str]]]:
    if not content_item_ids:
        return {}
    rows = (
        db.query(ContentItemCollaborator.content_item_id, ContentItemCollaborator.platform, ContentItemCollaborator.platform_uid)
        .outerjoin(
            WatchTarget,
            (WatchTarget.platform == ContentItemCollaborator.platform)
            & (WatchTarget.external_id == ContentItemCollaborator.platform_uid),
        )
        .filter(ContentItemCollaborator.content_item_id.in_(content_item_ids), WatchTarget.id.is_(None))
        .all()
    )
    result: dict[int, list[tuple[Platform, str]]] = {}
    for content_item_id, platform, platform_uid in rows:
        result.setdefault(content_item_id, []).append((platform, platform_uid))
    return result


def get_collaboration_content_items(db: Session, creator_id: int) -> list[ContentItem]:
    owner_watch_target = aliased(WatchTarget)
    return (
        db.query(ContentItem)
        .join(ContentItemCollaborator, ContentItemCollaborator.content_item_id == ContentItem.id)
        .join(
            WatchTarget,
            (WatchTarget.platform == ContentItemCollaborator.platform)
            & (WatchTarget.external_id == ContentItemCollaborator.platform_uid),
        )
        .join(owner_watch_target, ContentItem.watch_target_id == owner_watch_target.id)
        .filter(
            WatchTarget.creator_id == creator_id,
            owner_watch_target.creator_id != creator_id,
            ContentItem.item_type == ItemType.video,
        )
        .options(selectinload(ContentItem.watch_target).selectinload(WatchTarget.creator))
        .distinct()
        .all()
    )


def serialize_person(creator: Creator) -> dict:
    avatar_url = creator.avatar_url or next(
        (wt.avatar_url for wt in creator.watch_targets if wt.avatar_url), None
    )
    return {
        "id": creator.id,
        "name": creator.display_name,
        "bio": creator.bio,
        "avatar_url": proxy_bilibili_image(avatar_url),
        "raw_avatar_url": original_image_url(avatar_url),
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
        .order_by(WatchTarget.creator_id, WatchTarget.position)
        .all()
    )
    grouped: dict[int, list[WatchTarget]] = {}
    for wt in live_targets:
        grouped.setdefault(wt.creator_id, []).append(wt)

    result = []
    for creator_id, targets in grouped.items():
        primary = targets[0]
        result.append({
            "id": creator_id,
            "name": primary.creator.display_name,
            "live_title": primary.live_title or "",
            "avatar_url": proxy_bilibili_image(primary.creator.avatar_url or primary.avatar_url),
            "live_thumbnail_url": proxy_bilibili_image(primary.live_thumbnail_url),
            "embed_url": build_live_embed_url(primary),
            "platform": PLATFORM_LABELS[primary.platform],
            "sources": [
                {
                    "platform": PLATFORM_LABELS[wt.platform],
                    "live_title": wt.live_title or "",
                    "thumbnail_url": proxy_bilibili_image(wt.live_thumbnail_url),
                    "embed_url": build_live_embed_url(wt),
                }
                for wt in targets
            ],
        })
    return result


def build_watchlist_people(db: Session, group: str | None = None) -> list[dict]:
    query = db.query(Creator).options(joinedload(Creator.watch_targets))
    if group is not None:
        query = query.join(Group, Creator.group_id == Group.id).filter(Group.name == group)
    people = [serialize_person(c) for c in query.all()]
    return augment_with_live_platform(people)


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
