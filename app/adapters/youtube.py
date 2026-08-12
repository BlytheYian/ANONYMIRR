import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import requests
from dotenv import load_dotenv
'''
    python -m app.adapters.youtube <name>
'''

load_dotenv()

HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; ANONYMIRR/0.1)"}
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


def fetch_recent_videos(channel_id: str, limit: int = 15) -> list[VideoEntry]:
    url = f"https://www.youtube.com/channel/{channel_id}/videos"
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
        lvm = renderer.get("content", {}).get("lockupViewModel")
        if not lvm or lvm.get("contentType") != "LOCKUP_CONTENT_TYPE_VIDEO":
            continue

        video_id = lvm.get("contentId")
        metadata = lvm.get("metadata", {}).get("lockupMetadataViewModel", {})
        title = metadata.get("title", {}).get("content", "")

        relative_text = None
        rows = metadata.get("metadata", {}).get("contentMetadataViewModel", {}).get("metadataRows", [])
        for row in rows:
            for part in row.get("metadataParts", []):
                text = part.get("text", {}).get("content", "")
                if "前" in text:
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
        if len(entries) >= limit:
            break
    return entries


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

    view_count = microformat.get("viewCount")
    return VideoDetails(
        video_id=video_id,
        title=microformat.get("title", {}).get("simpleText", ""),
        description=microformat.get("description", {}).get("simpleText", ""),
        upload_date=datetime.fromisoformat(upload_date),
        view_count=int(view_count) if view_count else None,
    )


def fetch_comments(video_id: str, limit: int = 15) -> list[Comment]:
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

    body = {
        "context": {
            "client": {
                "clientName": "WEB",
                "clientVersion": client_version_match.group(1),
            }
        },
        "continuation": token,
    }
    resp2 = requests.post(
        "https://www.youtube.com/youtubei/v1/next",
        params={"key": api_key_match.group(1)},
        json=body,
        headers=HEADERS,
        timeout=REQUEST_TIMEOUT,
    )
    resp2.raise_for_status()
    comment_data = resp2.json()

    payloads: list[dict] = []
    _walk(comment_data, "commentEntityPayload", payloads)

    comments = []
    for payload in payloads[:limit]:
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
