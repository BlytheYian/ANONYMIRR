import os
import re
from dataclasses import dataclass
from datetime import datetime

import requests
import websocket
import yt_dlp
from dotenv import load_dotenv
from app.adapters.common import HistoryPage
'''
    python -m app.adapters.twitch <name>
'''

load_dotenv()

YDL_OPTS = {"quiet": True, "skip_download": True}
CHAT_WS_URL = "wss://irc-ws.chat.twitch.tv:443"
PRIVMSG_RE = re.compile(r"^@(?P<tags>\S+) :\S+ PRIVMSG #\S+ :(?P<message>.*)$")
REQUEST_TIMEOUT = 10

_token_cache: dict = {}


@dataclass
class ChannelResult:
    login: str
    display_name: str
    is_live: bool = False
    avatar_url: str | None = None


@dataclass
class LiveStatus:
    is_live: bool
    title: str | None = None
    display_name: str | None = None
    thumbnail_url: str | None = None


@dataclass
class UserInfo:
    login: str
    display_name: str
    avatar_url: str | None


@dataclass
class VideoEntry:
    external_id: str
    title: str
    url: str
    published_at: datetime
    thumbnail_url: str
    view_count: int


def _get_app_access_token() -> str:
    if "token" in _token_cache:
        return _token_cache["token"]

    resp = requests.post(
        "https://id.twitch.tv/oauth2/token",
        data={
            "client_id": os.environ["TWITCH_CLIENT_ID"],
            "client_secret": os.environ["TWITCH_CLIENT_SECRET"],
            "grant_type": "client_credentials",
        },
        timeout=REQUEST_TIMEOUT,
    )
    resp.raise_for_status()
    token = resp.json()["access_token"]
    _token_cache["token"] = token
    return token


def _helix_headers() -> dict:
    return {
        "Client-Id": os.environ["TWITCH_CLIENT_ID"],
        "Authorization": f"Bearer {_get_app_access_token()}",
    }


def _get_user_id(login: str) -> str | None:
    resp = requests.get(
        "https://api.twitch.tv/helix/users",
        params={"login": login},
        headers=_helix_headers(),
        timeout=REQUEST_TIMEOUT,
    )
    resp.raise_for_status()
    data = resp.json().get("data", [])
    return data[0]["id"] if data else None


def search_channels(query: str, limit: int = 10) -> list[ChannelResult]:
    resp = requests.get(
        "https://api.twitch.tv/helix/search/channels",
        params={"query": query, "first": limit},
        headers=_helix_headers(),
        timeout=REQUEST_TIMEOUT,
    )
    resp.raise_for_status()
    data = resp.json()

    return [
        ChannelResult(
            login=item["broadcaster_login"],
            display_name=item["display_name"],
            is_live=item.get("is_live", False),
            avatar_url=item.get("thumbnail_url"),
        )
        for item in data.get("data", [])[:limit]
    ]


def fetch_recent_videos(login: str, limit: int = 15) -> list[VideoEntry]:
    return fetch_video_history_page(login, None, limit).entries


def fetch_video_history_page(login: str, cursor: str | None = None, page_size: int = 30) -> HistoryPage:
    user_id = _get_user_id(login)
    if not user_id:
        return HistoryPage(entries=[], next_cursor=None, is_complete=True)

    params = {"user_id": user_id, "first": min(page_size, 100), "type": "archive"}
    if cursor:
        params["after"] = cursor
    resp = requests.get(
        "https://api.twitch.tv/helix/videos",
        params=params,
        headers=_helix_headers(),
        timeout=REQUEST_TIMEOUT,
    )
    resp.raise_for_status()
    payload = resp.json()
    data = payload.get("data", [])

    entries = []
    for item in data:
        thumbnail_url = item["thumbnail_url"].replace("%{width}", "440").replace("%{height}", "248")
        entries.append(
            VideoEntry(
                external_id=item["id"],
                title=item["title"],
                url=item["url"],
                published_at=datetime.fromisoformat(item["published_at"].replace("Z", "+00:00")),
                thumbnail_url=thumbnail_url,
                view_count=item.get("view_count", 0),
            )
        )
    next_cursor = payload.get("pagination", {}).get("cursor")
    return HistoryPage(entries=entries, next_cursor=next_cursor, is_complete=not next_cursor)


def lookup_channel(login: str) -> ChannelResult | None:
    try:
        with yt_dlp.YoutubeDL(YDL_OPTS) as ydl:
            info = ydl.extract_info(f"https://www.twitch.tv/{login}", download=False)
        return ChannelResult(login=login, display_name=info.get("uploader") or login)
    except yt_dlp.utils.DownloadError as e:
        if "does not exist" in str(e):
            return None
        return ChannelResult(login=login, display_name=login)


def fetch_live_status(login: str) -> LiveStatus:
    resp = requests.get(
        "https://api.twitch.tv/helix/streams",
        params={"user_login": login},
        headers=_helix_headers(),
        timeout=REQUEST_TIMEOUT,
    )
    resp.raise_for_status()
    data = resp.json().get("data", [])
    if not data:
        return LiveStatus(is_live=False)

    stream = data[0]
    thumbnail_url = stream.get("thumbnail_url")
    if thumbnail_url:
        thumbnail_url = thumbnail_url.replace("{width}", "440").replace("{height}", "248")
    return LiveStatus(
        is_live=True,
        title=stream.get("title"),
        display_name=stream.get("user_name"),
        thumbnail_url=thumbnail_url,
    )


def fetch_user_info(login: str) -> UserInfo | None:
    resp = requests.get(
        "https://api.twitch.tv/helix/users",
        params={"login": login},
        headers=_helix_headers(),
        timeout=REQUEST_TIMEOUT,
    )
    resp.raise_for_status()
    data = resp.json().get("data", [])
    if not data:
        return None

    user = data[0]
    return UserInfo(
        login=user["login"],
        display_name=user["display_name"],
        avatar_url=user.get("profile_image_url"),
    )


def watch_chat(login: str):
    ws = websocket.create_connection(CHAT_WS_URL, timeout=10)
    ws.send("CAP REQ :twitch.tv/tags twitch.tv/commands\r\n")
    ws.send("NICK justinfan12345\r\n")
    ws.send(f"JOIN #{login}\r\n")

    try:
        while True:
            try:
                raw = ws.recv()
            except websocket.WebSocketTimeoutException:
                continue
            for line in raw.split("\r\n"):
                if not line:
                    continue
                if line.startswith("PING"):
                    ws.send("PONG :tmi.twitch.tv\r\n")
                    continue
                match = PRIVMSG_RE.match(line)
                if not match:
                    continue
                tags = dict(pair.split("=", 1) for pair in match.group("tags").split(";") if "=" in pair)
                display_name = tags.get("display-name") or "?"
                yield display_name, match.group("message")
    finally:
        ws.close()


if __name__ == "__main__":
    import sys

    query = sys.argv[1] if len(sys.argv) > 1 else input("Twitch 搜尋關鍵字: ").strip()

    print(f"[search] {query}")
    channels = search_channels(query, limit=5)
    for i, ch in enumerate(channels):
        print(f"  [{i}] {ch.login}  {ch.display_name}  is_live={ch.is_live}")

    if not channels:
        sys.exit(0)

    choice = input(f"\npick a channel [0-{len(channels) - 1}]: ").strip()
    index = int(choice) if choice else 0
    login = channels[index].login

    print(f"\n[videos] {login}")
    for video in fetch_recent_videos(login, limit=5):
        print(f"  {video.published_at}  {video.external_id}  ({video.view_count} views)  {video.title}")

    print(f"\n[live] {login}")
    status = fetch_live_status(login)
    print(f"  {status}")

    print(f"\n[user info] {login}")
    print(f"  {fetch_user_info(login)}")

    if status.is_live:
        print(f"\n[chat] {login} (Ctrl+C 停止)")
        try:
            for author, message in watch_chat(login):
                print(f"  {author}: {message}")
        except KeyboardInterrupt:
            print("\n  已停止")
