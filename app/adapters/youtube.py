import json
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import requests
from dotenv import load_dotenv
from app.adapters.common import HistoryPage
'''
    python -m app.adapters.youtube <name>
'''

load_dotenv()

HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; ANONYMIRR/0.1)"}
CHAT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
}
REQUEST_TIMEOUT = 10
CHANNEL_SEARCH_FILTER = "EgIQAg=="
CANONICAL_CHANNEL_RE = re.compile(r'<link rel="canonical" href="https://www\.youtube\.com/channel/([^"]+)"')

RELATIVE_UNITS = {
    "秒": timedelta(seconds=1),
    "分鐘": timedelta(minutes=1),
    "小時": timedelta(hours=1),
    "天": timedelta(days=1),
    "週": timedelta(weeks=1),
    "個月": timedelta(days=30),
    "年": timedelta(days=365),
}
RELATIVE_TIME_RE = re.compile(r"(\d+)\s*(秒|分鐘|小時|天|週|個月|年)前")

RELATIVE_UNITS_EN = {
    "second": timedelta(seconds=1),
    "minute": timedelta(minutes=1),
    "hour": timedelta(hours=1),
    "day": timedelta(days=1),
    "week": timedelta(weeks=1),
    "month": timedelta(days=30),
    "year": timedelta(days=365),
}
RELATIVE_TIME_RE_EN = re.compile(r"(\d+)\s*(second|minute|hour|day|week|month|year)s?\s*ago", re.IGNORECASE)


@dataclass
class VideoEntry:
    external_id: str
    title: str
    url: str
    published_at: datetime
    thumbnail_url: str


@dataclass
class VideoDetails:
    video_id: str
    title: str
    description: str
    upload_date: datetime
    view_count: int | None = None
    like_count: int | None = None
    comment_count: int | None = None


@dataclass
class Comment:
    author: str
    author_channel_id: str | None
    content: str
    like_count: str | None
    published_at: str
    reply_count: int


@dataclass
class LiveStatus:
    is_live: bool
    video_id: str | None = None
    live_title: str | None = None


@dataclass
class ChannelResult:
    channel_id: str
    title: str
    subscriber_text: str | None = None
    avatar_url: str | None = None


@dataclass
class ChannelStats:
    subscriber_count: int | None
    avatar_url: str | None
    title: str | None


def _walk(obj, key, results):
    if isinstance(obj, dict):
        if key in obj:
            results.append(obj[key])
        for value in obj.values():
            _walk(value, key, results)
    elif isinstance(obj, list):
        for item in obj:
            _walk(item, key, results)


def _parse_relative_time(text: str) -> datetime:
    match = RELATIVE_TIME_RE.search(text)
    if match:
        amount = int(match.group(1))
        unit = RELATIVE_UNITS[match.group(2)]
        return datetime.now(timezone.utc) - amount * unit
    match = RELATIVE_TIME_RE_EN.search(text)
    if match:
        amount = int(match.group(1))
        unit = RELATIVE_UNITS_EN[match.group(2).lower()]
        return datetime.now(timezone.utc) - amount * unit
    return datetime.now(timezone.utc)


def search_channels(query: str, limit: int = 10) -> list[ChannelResult]:
    url = "https://www.youtube.com/results"
    params = {"search_query": query, "sp": CHANNEL_SEARCH_FILTER}
    resp = requests.get(url, params=params, headers=HEADERS, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()

    match = re.search(r"var ytInitialData = (\{.*?\});</script>", resp.text)
    if not match:
        return []
    data = json.loads(match.group(1))

    renderers: list[dict] = []
    _walk(data, "channelRenderer", renderers)

    results = []
    for cr in renderers[:limit]:
        video_count_text = cr.get("videoCountText", {})
        subscriber_text = (
            video_count_text.get("accessibility", {})
            .get("accessibilityData", {})
            .get("label")
        )
        thumbnails = cr.get("thumbnail", {}).get("thumbnails", [])
        results.append(
            ChannelResult(
                channel_id=cr.get("channelId"),
                title=cr.get("title", {}).get("simpleText"),
                subscriber_text=subscriber_text,
                avatar_url=thumbnails[0]["url"] if thumbnails else None,
            )
        )
    return results


def _extract_video_entries(data: dict, limit: int | None = None) -> list[VideoEntry]:
    renderers: list[dict] = []
    _walk(data, "richItemRenderer", renderers)

    entries = []
    seen_video_ids: set[str] = set()
    for renderer in renderers:
        lvm = renderer.get("content", {}).get("lockupViewModel")
        if not lvm or lvm.get("contentType") != "LOCKUP_CONTENT_TYPE_VIDEO":
            continue

        video_id = lvm.get("contentId")
        if not video_id or video_id in seen_video_ids:
            continue
        metadata = lvm.get("metadata", {}).get("lockupMetadataViewModel", {})
        title = metadata.get("title", {}).get("content", "")

        relative_text = None
        rows = metadata.get("metadata", {}).get("contentMetadataViewModel", {}).get("metadataRows", [])
        for row in rows:
            for part in row.get("metadataParts", []):
                text = part.get("text", {}).get("content", "")
                if "前" in text or " ago" in text.lower():
                    relative_text = text
                    break

        entries.append(
            VideoEntry(
                external_id=video_id,
                title=title,
                url=f"https://www.youtube.com/watch?v={video_id}",
                published_at=_parse_relative_time(relative_text) if relative_text else datetime.now(timezone.utc),
                thumbnail_url=f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
            )
        )
        seen_video_ids.add(video_id)
        if limit is not None and len(entries) >= limit:
            break

    legacy_renderers: list[dict] = []
    _walk(data, "videoRenderer", legacy_renderers)
    _walk(data, "gridVideoRenderer", legacy_renderers)
    for renderer in legacy_renderers:
        video_id = renderer.get("videoId")
        if not video_id or video_id in seen_video_ids:
            continue
        title_data = renderer.get("title", {})
        title = title_data.get("simpleText") or "".join(
            run.get("text", "") for run in title_data.get("runs", [])
        )
        published_data = renderer.get("publishedTimeText", {})
        relative_text = published_data.get("simpleText") or "".join(
            run.get("text", "") for run in published_data.get("runs", [])
        )
        thumbnails = renderer.get("thumbnail", {}).get("thumbnails", [])
        thumbnail_url = (
            thumbnails[-1].get("url")
            if thumbnails
            else f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"
        )
        entries.append(VideoEntry(
            external_id=video_id,
            title=title,
            url=f"https://www.youtube.com/watch?v={video_id}",
            published_at=_parse_relative_time(relative_text),
            thumbnail_url=thumbnail_url,
        ))
        seen_video_ids.add(video_id)
        if limit is not None and len(entries) >= limit:
            break
    return entries


def _extract_continuation(data: dict) -> str | None:
    renderers: list[dict] = []
    _walk(data, "continuationItemRenderer", renderers)
    for renderer in renderers:
        command = (
            renderer.get("continuationEndpoint", {})
            .get("continuationCommand", {})
        )
        if command.get("token"):
            return command["token"]
    return None


def _extract_innertube_config(html: str) -> tuple[str, dict]:
    api_key_match = re.search(r'"INNERTUBE_API_KEY":"([^"]+)"', html)
    version_match = re.search(r'"INNERTUBE_CLIENT_VERSION":"([^"]+)"', html)
    if not api_key_match or not version_match:
        raise RuntimeError("YouTube Innertube configuration not found")
    return api_key_match.group(1), {
        "client": {
            "clientName": "WEB",
            "clientVersion": version_match.group(1),
            "hl": "zh-TW",
        }
    }


def fetch_video_history_page(
    channel_id: str,
    cursor: str | None = None,
    page_size: int = 30,
) -> HistoryPage:
    url = f"https://www.youtube.com/channel/{channel_id}/videos"
    resp = requests.get(url, headers=HEADERS, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()

    if cursor is None:
        match = re.search(r"var ytInitialData = (\{.*?\});</script>", resp.text)
        if not match:
            raise RuntimeError("YouTube initial video data not found")
        data = json.loads(match.group(1))
    else:
        api_key, context = _extract_innertube_config(resp.text)
        continuation_resp = requests.post(
            "https://www.youtube.com/youtubei/v1/browse",
            params={"key": api_key},
            json={"context": context, "continuation": cursor},
            headers=HEADERS,
            timeout=REQUEST_TIMEOUT,
        )
        continuation_resp.raise_for_status()
        data = continuation_resp.json()

    entries = _extract_video_entries(data, page_size)
    next_cursor = _extract_continuation(data)
    return HistoryPage(entries=entries, next_cursor=next_cursor, is_complete=not next_cursor)


def fetch_recent_videos(channel_id: str, limit: int = 15) -> list[VideoEntry]:
    return fetch_video_history_page(channel_id, None, limit).entries


def fetch_shorts(channel_id: str, limit: int = 15) -> list[VideoEntry]:
    url = f"https://www.youtube.com/channel/{channel_id}/shorts"
    resp = requests.get(url, headers=HEADERS, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()

    match = re.search(r"var ytInitialData = (\{.*?\});</script>", resp.text)
    if not match:
        return []
    data = json.loads(match.group(1))

    renderers: list[dict] = []
    _walk(data, "richItemRenderer", renderers)

    entries = []
    for renderer in renderers:
        lvm = renderer.get("content", {}).get("shortsLockupViewModel")
        if not lvm:
            continue

        video_id = (
            lvm.get("onTap", {})
            .get("innertubeCommand", {})
            .get("reelWatchEndpoint", {})
            .get("videoId")
        )
        if not video_id:
            continue
        title = lvm.get("overlayMetadata", {}).get("primaryText", {}).get("content", "")

        entries.append(
            VideoEntry(
                external_id=video_id,
                title=title,
                url=f"https://www.youtube.com/shorts/{video_id}",
                published_at=datetime.now(timezone.utc),
                thumbnail_url=f"https://i.ytimg.com/vi/{video_id}/frame0.jpg",
            )
        )
        if len(entries) >= limit:
            break
    return entries


LIKE_ACCESSIBILITY_RE = re.compile(r"([\d,]+)\s*人")


def _extract_like_count(initial_data: dict) -> int | None:
    buttons: list[dict] = []
    _walk(initial_data, "segmentedLikeDislikeButtonViewModel", buttons)
    for button in buttons:
        texts: list[str] = []
        _walk(button, "accessibilityText", texts)
        for text in texts:
            match = LIKE_ACCESSIBILITY_RE.search(text)
            if match:
                return int(match.group(1).replace(",", ""))
    return None


def _extract_comment_count(initial_data: dict) -> int | None:
    headers: list[dict] = []
    _walk(initial_data, "engagementPanelTitleHeaderRenderer", headers)
    for header in headers:
        title_text = "".join(run.get("text", "") for run in header.get("title", {}).get("runs", []))
        if title_text != "留言":
            continue
        info_text = "".join(run.get("text", "") for run in header.get("contextualInfo", {}).get("runs", []))
        digits = re.sub(r"[^\d]", "", info_text)
        if digits:
            return int(digits)
    return None


def fetch_video_details(video_id: str) -> VideoDetails | None:
    url = f"https://www.youtube.com/watch?v={video_id}"
    resp = requests.get(url, headers=HEADERS, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()

    match = re.search(r"var ytInitialPlayerResponse = (\{.*?\});</script>", resp.text)
    if not match:
        return None
    data = json.loads(match.group(1))

    microformat = data.get("microformat", {}).get("playerMicroformatRenderer", {})
    upload_date = microformat.get("uploadDate")
    if not upload_date:
        return None

    like_count = None
    comment_count = None
    initial_data_match = re.search(r"var ytInitialData = (\{.*?\});</script>", resp.text)
    if initial_data_match:
        try:
            initial_data = json.loads(initial_data_match.group(1))
            like_count = _extract_like_count(initial_data)
            comment_count = _extract_comment_count(initial_data)
        except Exception:
            pass

    view_count = microformat.get("viewCount")
    return VideoDetails(
        video_id=video_id,
        title=microformat.get("title", {}).get("simpleText", ""),
        description=microformat.get("description", {}).get("simpleText", ""),
        upload_date=datetime.fromisoformat(upload_date),
        view_count=int(view_count) if view_count else None,
        like_count=like_count,
        comment_count=comment_count,
    )


def fetch_collaborator_channel_ids(video_id: str) -> list[tuple[str, bool, str | None]]:
    url = f"https://www.youtube.com/watch?v={video_id}"
    resp = requests.get(url, headers=HEADERS, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()

    match = re.search(r"var ytInitialData = (\{.*?\});</script>", resp.text)
    if not match:
        return []
    data = json.loads(match.group(1))

    owner_renderers: list[dict] = []
    _walk(data, "videoOwnerRenderer", owner_renderers)
    owner = next((o for o in owner_renderers if "avatarStack" in o), None)
    if not owner:
        return []

    list_items: list[dict] = []
    _walk(owner.get("attributedTitle", {}), "listItemViewModel", list_items)

    channel_ids = []
    for list_item in list_items:
        command_runs = list_item.get("title", {}).get("commandRuns", [])
        if not command_runs:
            continue
        browse_id = (
            command_runs[0]
            .get("onTap", {})
            .get("innertubeCommand", {})
            .get("browseEndpoint", {})
            .get("browseId")
        )
        if browse_id:
            channel_ids.append((browse_id, False, None))
    return channel_ids


COMMENT_PAGE_LIMIT = 500


def _find_next_comments_token(comment_data: dict) -> str | None:
    for endpoint in comment_data.get("onResponseReceivedEndpoints", []):
        command = (
            endpoint.get("reloadContinuationItemsCommand")
            or endpoint.get("appendContinuationItemsCommand")
            or endpoint.get("appendContinuationItemsAction")
        )
        if not command:
            continue
        items = command.get("continuationItems", [])
        if not items:
            continue
        renderer = items[-1].get("continuationItemRenderer")
        if not renderer:
            continue
        token_results: list[dict] = []
        _walk(renderer, "continuationCommand", token_results)
        if token_results:
            return token_results[0]["token"]
    return None


def fetch_comments(video_id: str, limit: int = COMMENT_PAGE_LIMIT) -> list[Comment]:
    resp = requests.get(
        f"https://www.youtube.com/watch?v={video_id}",
        headers=HEADERS,
        timeout=REQUEST_TIMEOUT,
    )
    resp.raise_for_status()

    match = re.search(r"var ytInitialData = (\{.*?\});</script>", resp.text)
    api_key_match = re.search(r'"INNERTUBE_API_KEY":"([^"]+)"', resp.text)
    client_version_match = re.search(r'"INNERTUBE_CONTEXT_CLIENT_VERSION":"([^"]+)"', resp.text)
    if not match or not api_key_match or not client_version_match:
        return []
    data = json.loads(match.group(1))

    panels = data.get("engagementPanels", [])
    comments_panel = next(
        (p for p in panels if p.get("engagementPanelSectionListRenderer", {}).get("panelIdentifier") == "engagement-panel-comments-section"),
        None,
    )
    if not comments_panel:
        return []

    token_results: list[dict] = []
    _walk(comments_panel, "continuationCommand", token_results)
    if not token_results:
        return []
    token = token_results[0]["token"]
    api_key = api_key_match.group(1)
    client_version = client_version_match.group(1)

    comments: list[Comment] = []
    seen_tokens: set[str] = set()
    while token and token not in seen_tokens and len(comments) < limit:
        seen_tokens.add(token)
        body = {
            "context": {
                "client": {
                    "clientName": "WEB",
                    "clientVersion": client_version,
                }
            },
            "continuation": token,
        }
        resp2 = requests.post(
            "https://www.youtube.com/youtubei/v1/next",
            params={"key": api_key},
            json=body,
            headers=HEADERS,
            timeout=REQUEST_TIMEOUT,
        )
        resp2.raise_for_status()
        comment_data = resp2.json()

        payloads: list[dict] = []
        _walk(comment_data, "commentEntityPayload", payloads)
        for payload in payloads:
            props = payload.get("properties", {})
            author = payload.get("author", {})
            toolbar = payload.get("toolbar", {})
            comments.append(
                Comment(
                    author=author.get("displayName", ""),
                    author_channel_id=author.get("channelId"),
                    content=props.get("content", {}).get("content", ""),
                    like_count=toolbar.get("likeCountLiked"),
                    published_at=props.get("publishedTime", ""),
                    reply_count=int(toolbar.get("replyCount") or 0),
                )
            )
            if len(comments) >= limit:
                break

        token = _find_next_comments_token(comment_data)
        if token:
            time.sleep(0.5)

    return comments


def fetch_live_status(channel_id: str) -> LiveStatus:
    url = f"https://www.youtube.com/channel/{channel_id}/live"
    resp = requests.get(url, headers=HEADERS, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()

    match = re.search(r"var ytInitialPlayerResponse = (\{.*?\});</script>", resp.text)
    if not match:
        return LiveStatus(is_live=False)

    video_details = json.loads(match.group(1)).get("videoDetails", {})
    if not video_details.get("isLive"):
        return LiveStatus(is_live=False)

    return LiveStatus(
        is_live=True,
        video_id=video_details.get("videoId"),
        live_title=video_details.get("title"),
    )


@dataclass
class CommunityPost:
    post_id: str
    text: str
    url: str
    published_at: datetime
    thumbnail_url: str | None = None


def fetch_community_posts(channel_id: str, limit: int = 5) -> list[CommunityPost]:
    url = f"https://www.youtube.com/channel/{channel_id}/community"
    resp = requests.get(url, headers=HEADERS, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()

    match = re.search(r"var ytInitialData = (\{.*?\});</script>", resp.text)
    if not match:
        return []
    data = json.loads(match.group(1))

    renderers: list[dict] = []
    _walk(data, "backstagePostThreadRenderer", renderers)

    posts = []
    for renderer in renderers[:limit]:
        post = renderer.get("post", {}).get("backstagePostRenderer")
        if not post:
            continue

        post_id = post.get("postId")
        text = "".join(run.get("text", "") for run in post.get("contentText", {}).get("runs", []))
        published_text = "".join(run.get("text", "") for run in post.get("publishedTimeText", {}).get("runs", []))

        thumbnails = (
            post.get("backstageAttachment", {})
            .get("backstageImageRenderer", {})
            .get("image", {})
            .get("thumbnails", [])
        )
        thumbnail_url = thumbnails[-1]["url"] if thumbnails else None

        posts.append(
            CommunityPost(
                post_id=post_id,
                text=text,
                url=f"https://www.youtube.com/post/{post_id}",
                published_at=_parse_relative_time(published_text) if published_text else datetime.now(timezone.utc),
                thumbnail_url=thumbnail_url,
            )
        )
    return posts


def resolve_channel_id(url: str) -> str | None:
    resp = requests.get(url, headers=HEADERS, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()
    match = CANONICAL_CHANNEL_RE.search(resp.text)
    return match.group(1) if match else None


def fetch_channel_stats(channel_id: str) -> ChannelStats | None:
    resp = requests.get(
        "https://www.googleapis.com/youtube/v3/channels",
        params={
            "part": "snippet,statistics",
            "id": channel_id,
            "key": os.environ["YOUTUBE_API_KEY"],
        },
        timeout=REQUEST_TIMEOUT,
    )
    resp.raise_for_status()
    items = resp.json().get("items", [])
    if not items:
        return None

    item = items[0]
    snippet = item.get("snippet", {})
    statistics = item.get("statistics", {})
    thumbnails = snippet.get("thumbnails", {})

    subscriber_count = None
    if not statistics.get("hiddenSubscriberCount", False):
        raw = statistics.get("subscriberCount")
        if raw is not None:
            subscriber_count = int(raw)

    avatar_url = (
        thumbnails.get("high", {}).get("url")
        or thumbnails.get("medium", {}).get("url")
        or thumbnails.get("default", {}).get("url")
    )
    return ChannelStats(subscriber_count=subscriber_count, avatar_url=avatar_url, title=snippet.get("title"))


def fetch_live_chat(video_id: str, poll_interval: float = 6.0):
    resp = requests.get(
        f"https://www.youtube.com/live_chat?v={video_id}", headers=CHAT_HEADERS, timeout=REQUEST_TIMEOUT
    )
    resp.raise_for_status()
    html = resp.text

    api_key_match = re.search(r'"INNERTUBE_API_KEY":"([^"]+)"', html)
    client_version_match = re.search(r'"INNERTUBE_CONTEXT_CLIENT_VERSION":"([^"]+)"', html)
    data_match = re.search(r'window\["ytInitialData"\] = (\{.*?\});</script>', html)
    if not api_key_match or not client_version_match or not data_match:
        return
    api_key = api_key_match.group(1)
    client_version = client_version_match.group(1)
    data = json.loads(data_match.group(1))

    try:
        token = data["contents"]["liveChatRenderer"]["continuations"][0]["invalidationContinuationData"]["continuation"]
    except (KeyError, IndexError):
        return

    while True:
        body = {
            "context": {"client": {"clientName": "WEB", "clientVersion": client_version}},
            "continuation": token,
        }
        resp2 = requests.post(
            "https://www.youtube.com/youtubei/v1/live_chat/get_live_chat",
            params={"key": api_key},
            json=body,
            headers=CHAT_HEADERS,
            timeout=REQUEST_TIMEOUT,
        )
        resp2.raise_for_status()
        result = resp2.json()

        messages: list[dict] = []
        _walk(result, "liveChatTextMessageRenderer", messages)
        for message in messages:
            text = "".join(run.get("text", "") for run in message.get("message", {}).get("runs", []))
            author = message.get("authorName", {}).get("simpleText", "")
            yield author, text

        new_tokens: list[str] = []
        _walk(result, "continuation", new_tokens)
        if not new_tokens:
            return
        token = new_tokens[0]

        time.sleep(poll_interval)


if __name__ == "__main__":
    import sys

    query = sys.argv[1] if len(sys.argv) > 1 else "Lofi Girl"

    print(f"[search] {query}")
    channels = search_channels(query, limit=5)
    for i, ch in enumerate(channels):
        print(f"  [{i}] {ch.channel_id}  {ch.title}  {ch.subscriber_text}")

    if not channels:
        sys.exit(0)

    choice = input(f"\npick a channel [0-{len(channels) - 1}]: ").strip()
    index = int(choice) if choice else 0
    target = channels[index].channel_id

    print(f"\n[videos] {target}")
    videos = fetch_recent_videos(target, limit=15)
    for i, video in enumerate(videos):
        print(f"  [{i}] ~{video.published_at}  {video.external_id}  {video.title}")

    print(f"\n[live] {target}")
    status = fetch_live_status(target)
    print(f"  {status}")

    if status.is_live and status.video_id:
        print(f"\n[chat] {status.video_id} (Ctrl+C 停止)")
        try:
            for author, message in fetch_live_chat(status.video_id):
                print(f"  {author}: {message}")
        except KeyboardInterrupt:
            print("\n  已停止")

    print(f"\n[shorts] {target}")
    shorts = fetch_shorts(target, limit=5)
    for i, short in enumerate(shorts):
        print(f"  [{i}] {short.external_id}  {short.title[:40]}")

    print(f"\n[community] {target}")
    posts = fetch_community_posts(target, limit=5)
    if not posts:
        print("  (empty — channel may have community access restricted, or simply has no posts)")
    for i, post in enumerate(posts):
        print(f"  [{i}] {post.published_at}  {post.post_id}  {post.text[:40]}  thumb={bool(post.thumbnail_url)}")

    print(f"\n[channel stats] {target}")
    stats = fetch_channel_stats(target)
    print(f"  {stats}")

    print(f"\n[resolve_channel_id] {target}")
    resolved = resolve_channel_id(f"https://www.youtube.com/channel/{target}")
    print(f"  {resolved}  (matches={resolved == target})")

    if not videos:
        sys.exit(0)

    choice = input(f"\npick a video [0-{len(videos) - 1}]: ").strip()
    index = int(choice) if choice else 0
    video_id = videos[index].external_id

    print(f"\n[video details] {video_id}")
    details = fetch_video_details(video_id)
    print(f"  {details}")

    print(f"\n[comments] top 15")
    for c in fetch_comments(video_id, limit=15):
        print(f"  {c.published_at}  {c.author}  ({c.like_count} likes)  {c.content}")
