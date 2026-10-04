import hashlib
import json
import struct
import time
import urllib.parse
import zlib
from dataclasses import dataclass
from datetime import datetime, timezone

import brotli
import requests
import websocket

from app.adapters.common import HistoryPage

'''
    python -m app.adapters.bilibili <name>
'''

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/89.0.4389.90 Safari/537.36 Edg/89.0.774.63",
}
REQUEST_TIMEOUT = 10
MIXIN_KEY_ENC_TAB = [
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35, 27, 43, 5, 49,
    33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13, 37, 48, 7, 16, 24, 55, 40,
    61, 26, 17, 0, 1, 60, 51, 30, 4, 22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11,
    36, 20, 34, 44, 52,
]

DEVICE_FINGERPRINT_PARAMS = {
    "web_location": 1550101,
    "order_avoided": "true",
    "platform": "web",
    "dm_img_list": "[]",
    "dm_img_str": "V2ViR0wgMS4wIChPcGVuR0wgRVMgMi4wIENocm9taXVtKQ",
    "dm_cover_img_str": "QU5HTEUgKE5WSURJQSwgTlZJRElBIEdlRm9yY2UgR1RYIDE2NTAgKDB4MDAwMDFGOTEpIERpcmVjdDNEMTEgdnNfNV8wIHBzXzVfMCwgRDNEMTEpR29vZ2xlIEluYy4gKE5WSURJQS",
    "dm_img_inter": '{"ds":[],"wh":[0,0,0],"of":[0,0,0]}',
}


@dataclass
class VideoEntry:
    external_id: str
    title: str
    url: str
    published_at: datetime
    thumbnail_url: str


@dataclass
class LiveStatus:
    is_live: bool
    room_id: int | None = None
    live_title: str | None = None
    thumbnail_url: str | None = None


@dataclass
class UserResult:
    mid: int
    name: str
    fans: int | None = None
    signature: str | None = None
    avatar_url: str | None = None


@dataclass
class UserInfo:
    mid: int
    name: str
    avatar_url: str | None
    fans: int | None


@dataclass
class VideoDetails:
    aid: int
    bvid: str
    title: str
    description: str
    view_count: int
    like_count: int
    comment_count: int
    duration: int
    published_at: datetime


@dataclass
class Comment:
    author: str
    author_mid: int
    content: str
    like_count: int
    published_at: datetime
    reply_count: int


def _get_buvid(session: requests.Session) -> tuple[str, str]:
    resp = session.get("https://api.bilibili.com/x/frontend/finger/spi", timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()
    data = resp.json()["data"]
    return data["b_3"], data["b_4"]


def _get_wbi_keys(session: requests.Session) -> tuple[str, str]:
    resp = session.get("https://api.bilibili.com/x/web-interface/nav", timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()
    data = resp.json()["data"]["wbi_img"]
    img_key = data["img_url"].rsplit("/", 1)[-1].split(".")[0]
    sub_key = data["sub_url"].rsplit("/", 1)[-1].split(".")[0]
    return img_key, sub_key


def _get_mixin_key(img_key: str, sub_key: str) -> str:
    combined = img_key + sub_key
    return "".join(combined[i] for i in MIXIN_KEY_ENC_TAB)[:32]


def _sign_params(params: dict, mixin_key: str) -> dict:
    signed = dict(params)
    signed["wts"] = round(time.time())
    signed = dict(sorted(signed.items()))
    signed = {k: "".join(c for c in str(v) if c not in "!'()*") for k, v in signed.items()}
    query = urllib.parse.urlencode(signed)
    signed["w_rid"] = hashlib.md5((query + mixin_key).encode()).hexdigest()
    return signed


def search_users(keyword: str, limit: int = 10) -> list[UserResult]:
    session = requests.Session()
    session.headers.update(HEADERS)
    buvid3, buvid4 = _get_buvid(session)

    params = {
        "context": "",
        "page": 1,
        "order": "",
        "page_size": limit,
        "keyword": keyword,
        "duration": "",
        "tids_1": "",
        "tids_2": "",
        "__refresh__": "true",
        "_extra": "",
        "highlight": 1,
        "single_column": 0,
        "platform": "pc",
        "from_source": "",
        "search_type": "bili_user",
        "dynamic_offset": 0,
    }

    resp = session.get(
        "https://api.bilibili.com/x/web-interface/search/type",
        params=params,
        headers={
            "accept": "application/json, text/plain, */*",
            "origin": "https://search.bilibili.com",
            "sec-fetch-site": "same-site",
            "sec-fetch-mode": "cors",
            "sec-fetch-dest": "empty",
            "referer": "https://search.bilibili.com/",
            "cookie": f"buvid3={buvid3};buvid4={buvid4}",
        },
        timeout=REQUEST_TIMEOUT,
    )
    resp.raise_for_status()
    data = resp.json()
    if data.get("code") != 0:
        return []

    results = []
    for item in data["data"].get("result", [])[:limit]:
        avatar_url = item.get("upic")
        if avatar_url and avatar_url.startswith("//"):
            avatar_url = "https:" + avatar_url
        results.append(
            UserResult(
                mid=item["mid"],
                name=item["uname"],
                fans=item.get("fans"),
                signature=item.get("usign"),
                avatar_url=avatar_url,
            )
        )
    return results


def fetch_recent_videos(mid: int, limit: int = 15, max_attempts: int = 3) -> list[VideoEntry]:
    return fetch_video_history_page(mid, "1", limit, max_attempts).entries


def fetch_video_history_page(
    mid: int,
    cursor: str | None = None,
    page_size: int = 15,
    max_attempts: int = 3,
) -> HistoryPage:
    session = requests.Session()
    session.headers.update(HEADERS)
    buvid3, buvid4 = _get_buvid(session)
    img_key, sub_key = _get_wbi_keys(session)
    mixin_key = _get_mixin_key(img_key, sub_key)
    base_params = {
        "mid": mid,
        "pn": int(cursor or "1"),
        "ps": page_size,
        "tid": 0,
        "order": "pubdate",
        "keyword": "",
        **DEVICE_FINGERPRINT_PARAMS,
    }

    resp = None
    for attempt in range(max_attempts):
        params = _sign_params(base_params, mixin_key)
        resp = session.get(
            "https://api.bilibili.com/x/space/wbi/arc/search",
            params=params,
            headers={
                "origin": "https://space.bilibili.com",
                "referer": f"https://space.bilibili.com/{mid}/video",
                "cookie": f"buvid3={buvid3};buvid4={buvid4}",
            },
            timeout=REQUEST_TIMEOUT,
        )
        if resp.status_code != 412:
            break
        if attempt < max_attempts - 1:
            time.sleep(1)

    resp.raise_for_status()
    data = resp.json()
    if data.get("code") != 0:
        raise RuntimeError(
            f"Bilibili video history failed ({data.get('code')}): {data.get('message')}"
        )

    entries = []
    vlist = data["data"]["list"].get("vlist", [])
    for item in vlist:
        entries.append(
            VideoEntry(
                external_id=item["bvid"],
                title=item["title"],
                url=f"https://www.bilibili.com/video/{item['bvid']}",
                published_at=datetime.fromtimestamp(item["created"], tz=timezone.utc),
                thumbnail_url=item["pic"],
            )
        )
    page = data["data"].get("page", {})
    page_number = int(cursor or "1")
    total = int(page.get("count") or 0)
    is_complete = not vlist or page_number * page_size >= total
    return HistoryPage(
        entries=entries,
        next_cursor=None if is_complete else str(page_number + 1),
        is_complete=is_complete,
    )


@dataclass
class DynamicEntry:
    id_str: str
    text: str
    url: str
    published_at: datetime


def fetch_dynamics(mid: int, limit: int = 5, max_attempts: int = 5) -> list[DynamicEntry]:
    session = requests.Session()
    session.headers.update(HEADERS)

    buvid3, buvid4 = _get_buvid(session)
    img_key, sub_key = _get_wbi_keys(session)
    mixin_key = _get_mixin_key(img_key, sub_key)

    base_params = {
        "host_mid": mid,
        "offset": "",
        "timezone_offset": -480,
        "features": "itemOpusStyle",
        **DEVICE_FINGERPRINT_PARAMS,
    }

    resp = None
    data = None
    for attempt in range(max_attempts):
        params = _sign_params(base_params, mixin_key)
        resp = session.get(
            "https://api.bilibili.com/x/polymer/web-dynamic/v1/feed/space",
            params=params,
            headers={
                "origin": "https://space.bilibili.com",
                "referer": f"https://space.bilibili.com/{mid}/dynamic",
                "accept": "application/json, text/plain, */*",
                "cookie": f"buvid3={buvid3};buvid4={buvid4}",
            },
            timeout=REQUEST_TIMEOUT,
        )
        data = resp.json()
        if data.get("code") == 0:
            break
        if attempt < max_attempts - 1:
            time.sleep(2)

    if not data or data.get("code") != 0:
        return []

    entries = []
    for item in data["data"]["items"][:limit]:
        author = item.get("modules", {}).get("module_author", {})
        dynamic = item.get("modules", {}).get("module_dynamic", {})
        desc = dynamic.get("desc") or {}
        major = dynamic.get("major") or {}
        text = desc.get("text") or ""
        if not text:
            archive = major.get("archive")
            opus = major.get("opus")
            draw = major.get("draw")
            if archive:
                text = archive.get("title", "")
            elif opus:
                text = (opus.get("summary") or {}).get("text", "")
            elif draw:
                text = f"[圖片動態 x{len(draw.get('items', []))}]"
        id_str = item.get("id_str", "")
        pub_ts = author.get("pub_ts")
        entries.append(
            DynamicEntry(
                id_str=id_str,
                text=text,
                url=f"https://t.bilibili.com/{id_str}",
                published_at=datetime.fromtimestamp(pub_ts, tz=timezone.utc) if pub_ts else datetime.now(timezone.utc),
            )
        )
    return entries


def fetch_video_details(bvid: str) -> VideoDetails | None:
    session = requests.Session()
    session.headers.update(HEADERS)

    buvid3, buvid4 = _get_buvid(session)
    img_key, sub_key = _get_wbi_keys(session)
    mixin_key = _get_mixin_key(img_key, sub_key)

    params = _sign_params({"bvid": bvid}, mixin_key)
    resp = session.get(
        "https://api.bilibili.com/x/web-interface/wbi/view",
        params=params,
        headers={
            "referer": f"https://www.bilibili.com/video/{bvid}",
            "cookie": f"buvid3={buvid3};buvid4={buvid4}",
        },
        timeout=REQUEST_TIMEOUT,
    )
    resp.raise_for_status()
    data = resp.json()
    if data.get("code") != 0:
        return None

    v = data["data"]
    stat = v["stat"]
    return VideoDetails(
        aid=v["aid"],
        bvid=v["bvid"],
        title=v["title"],
        description=v.get("desc", ""),
        view_count=stat.get("view", 0),
        like_count=stat.get("like", 0),
        comment_count=stat.get("reply", 0),
        duration=v.get("duration", 0),
        published_at=datetime.fromtimestamp(v["pubdate"], tz=timezone.utc),
    )


def fetch_collaborator_mids(bvid: str) -> list[tuple[str, bool, str | None]]:
    session = requests.Session()
    session.headers.update(HEADERS)

    buvid3, buvid4 = _get_buvid(session)
    img_key, sub_key = _get_wbi_keys(session)
    mixin_key = _get_mixin_key(img_key, sub_key)

    params = _sign_params({"bvid": bvid}, mixin_key)
    resp = session.get(
        "https://api.bilibili.com/x/web-interface/wbi/view",
        params=params,
        headers={
            "referer": f"https://www.bilibili.com/video/{bvid}",
            "cookie": f"buvid3={buvid3};buvid4={buvid4}",
        },
        timeout=REQUEST_TIMEOUT,
    )
    resp.raise_for_status()
    data = resp.json()
    if data.get("code") != 0:
        return []

    staff = data["data"].get("staff")
    if not staff:
        return []
    return [
        (str(member["mid"]), member.get("title") == "UP主", member.get("title"))
        for member in staff
    ]


COMMENT_PAGE_LIMIT = 500


def fetch_comments(aid: int, limit: int = COMMENT_PAGE_LIMIT) -> list[Comment]:
    session = requests.Session()
    session.headers.update(HEADERS)

    img_key, sub_key = _get_wbi_keys(session)
    mixin_key = _get_mixin_key(img_key, sub_key)

    comments: list[Comment] = []
    offset: str | None = None
    while len(comments) < limit:
        base_params = {"type": 1, "mode": 3, "oid": aid, "plat": 1, "web_location": 1315875}
        if offset:
            base_params["pagination_str"] = json.dumps({"offset": offset}, separators=(",", ":"))
        params = _sign_params(base_params, mixin_key)
        resp = session.get(
            "https://api.bilibili.com/x/v2/reply/wbi/main",
            params=params,
            timeout=REQUEST_TIMEOUT,
        )
        resp.raise_for_status()
        data = resp.json()
        if data.get("code") != 0:
            break

        replies = data["data"].get("replies") or []
        for item in replies:
            member = item["member"]
            comments.append(
                Comment(
                    author=member["uname"],
                    author_mid=int(member["mid"]),
                    content=item["content"]["message"],
                    like_count=item.get("like", 0),
                    published_at=datetime.fromtimestamp(item["ctime"], tz=timezone.utc),
                    reply_count=item.get("rcount", 0),
                )
            )
            if len(comments) >= limit:
                break

        cursor = data["data"].get("cursor") or {}
        if cursor.get("is_end") or not replies:
            break
        offset = cursor.get("pagination_reply", {}).get("next_offset")
        if not offset:
            break
        time.sleep(1.5)

    return comments


def fetch_live_status(uids: list[int]) -> dict[int, LiveStatus]:
    resp = requests.post(
        "https://api.live.bilibili.com/room/v1/Room/get_status_info_by_uids",
        json={"uids": uids},
        headers=HEADERS,
        timeout=REQUEST_TIMEOUT,
    )
    resp.raise_for_status()
    data = resp.json()

    results = {}
    for uid_str, info in data.get("data", {}).items():
        is_live = info.get("live_status") == 1
        results[int(uid_str)] = LiveStatus(
            is_live=is_live,
            room_id=info.get("room_id") if is_live else None,
            live_title=info.get("title") if is_live else None,
            thumbnail_url=(info.get("keyframe") or info.get("cover_from_user") or None) if is_live else None,
        )
    return results


def fetch_user_info(mid: int) -> UserInfo | None:
    resp = requests.get(
        "https://api.bilibili.com/x/web-interface/card",
        params={"mid": mid, "photo": "true"},
        headers=HEADERS,
        timeout=REQUEST_TIMEOUT,
    )
    resp.raise_for_status()
    data = resp.json()
    if data.get("code") != 0:
        return None

    card = data["data"]["card"]
    return UserInfo(
        mid=int(card["mid"]),
        name=card["name"],
        avatar_url=card.get("face"),
        fans=card.get("fans"),
    )


DANMAKU_HEARTBEAT_INTERVAL = 25


def _get_danmu_info(room_id: int, session: requests.Session, max_attempts: int = 5) -> tuple[str, dict, str]:
    buvid3, buvid4 = _get_buvid(session)
    img_key, sub_key = _get_wbi_keys(session)
    mixin_key = _get_mixin_key(img_key, sub_key)

    base_params = {"id": room_id, "type": 0, **DEVICE_FINGERPRINT_PARAMS}
    resp = None
    for attempt in range(max_attempts):
        params = _sign_params(base_params, mixin_key)
        resp = session.get(
            "https://api.live.bilibili.com/xlive/web-room/v1/index/getDanmuInfo",
            params=params,
            headers={
                "origin": "https://live.bilibili.com",
                "referer": f"https://live.bilibili.com/{room_id}",
                "cookie": f"buvid3={buvid3};buvid4={buvid4}",
            },
            timeout=REQUEST_TIMEOUT,
        )
        if resp.status_code == 200 and resp.json().get("code") == 0:
            break
        if attempt < max_attempts - 1:
            time.sleep(1.5)

    resp.raise_for_status()
    data = resp.json()
    if data.get("code") != 0:
        raise RuntimeError(f"getDanmuInfo failed: {data.get('message')}")
    return data["data"]["token"], data["data"]["host_list"][0], buvid3


def _pack_danmaku_frame(operation: int, body: bytes, protocol_version: int = 1) -> bytes:
    header = struct.pack(">IHHII", 16 + len(body), 16, protocol_version, operation, 1)
    return header + body


def _unpack_danmaku_frame(raw: bytes) -> list[tuple[int, int, bytes]]:
    packets = []
    offset = 0
    while offset < len(raw):
        packet_length, header_length, protocol_version, operation, _seq = struct.unpack(">IHHII", raw[offset:offset + 16])
        payload = raw[offset + header_length:offset + packet_length]
        packets.append((protocol_version, operation, payload))
        offset += packet_length
    return packets


def fetch_live_danmaku(room_id: int):
    session = requests.Session()
    session.headers.update(HEADERS)
    token, host, buvid3 = _get_danmu_info(room_id, session)

    ws = websocket.create_connection(f"wss://{host['host']}:{host['wss_port']}/sub", timeout=REQUEST_TIMEOUT)
    auth_body = json.dumps({
        "uid": 0,
        "roomid": room_id,
        "protover": 3,
        "buvid": buvid3,
        "platform": "web",
        "type": 2,
        "key": token,
    }).encode()
    ws.send(_pack_danmaku_frame(7, auth_body), websocket.ABNF.OPCODE_BINARY)
    ws.recv()  # auth reply, discarded (a failed auth just yields no further messages)

    last_heartbeat = time.time()
    try:
        while True:
            if time.time() - last_heartbeat > DANMAKU_HEARTBEAT_INTERVAL:
                ws.send(_pack_danmaku_frame(2, b""), websocket.ABNF.OPCODE_BINARY)
                last_heartbeat = time.time()

            try:
                ws.settimeout(5)
                raw = ws.recv()
            except websocket.WebSocketTimeoutException:
                continue
            except websocket.WebSocketConnectionClosedException:
                return

            for protocol_version, operation, payload in _unpack_danmaku_frame(raw):
                if operation != 5:
                    continue
                if protocol_version == 0:
                    messages_raw = [payload]
                else:
                    decompressed = zlib.decompress(payload) if protocol_version == 2 else brotli.decompress(payload)
                    messages_raw = [
                        sub_payload for _, sub_op, sub_payload in _unpack_danmaku_frame(decompressed) if sub_op == 5
                    ]
                for message_raw in messages_raw:
                    try:
                        message = json.loads(message_raw.decode("utf-8"))
                    except Exception:
                        continue
                    if message.get("cmd", "").startswith("DANMU_MSG"):
                        info = message["info"]
                        yield info[2][1], info[1]
    finally:
        ws.close()


if __name__ == "__main__":
    import sys

    query = sys.argv[1] if len(sys.argv) > 1 else "影视飓风"

    print(f"[search] {query}")
    users = search_users(query, limit=5)
    for i, u in enumerate(users):
        print(f"  [{i}] {u.mid}  {u.name}  fans={u.fans}")

    if not users:
        sys.exit(0)

    choice = input(f"\npick a user [0-{len(users) - 1}]: ").strip()
    index = int(choice) if choice else 0
    mid = users[index].mid

    print(f"\n[videos] {mid}")
    videos = fetch_recent_videos(mid, limit=5)
    for i, video in enumerate(videos):
        print(f"  [{i}] {video.published_at}  {video.external_id}  {video.title}")

    print(f"\n[live] {mid}")
    live_statuses = fetch_live_status([mid])
    for uid, status in live_statuses.items():
        print(f"  {uid}: {status}")

    live_status = live_statuses.get(mid)
    if live_status and live_status.is_live and live_status.room_id:
        print(f"\n[danmaku] room {live_status.room_id} (Ctrl+C 停止)")
        try:
            for author, message in fetch_live_danmaku(live_status.room_id):
                print(f"  {author}: {message}")
        except KeyboardInterrupt:
            print("\n  已停止")

    print(f"\n[user info] {mid}")
    print(f"  {fetch_user_info(mid)}")

    print(f"\n[dynamics] {mid}")
    dynamics = fetch_dynamics(mid, limit=5)
    if not dynamics:
        print("  (empty — anonymous request likely rate-limited/risk-blocked, try again later)")
    for i, dyn in enumerate(dynamics):
        print(f"  [{i}] {dyn.published_at}  {dyn.id_str}  {dyn.text[:40]}")

    if not videos:
        sys.exit(0)

    choice = input(f"\npick a video [0-{len(videos) - 1}]: ").strip()
    index = int(choice) if choice else 0
    bvid = videos[index].external_id

    print(f"\n[video details] {bvid}")
    details = fetch_video_details(bvid)
    print(f"  {details}")

    if details:
        print(f"\n[comments] top 15")
        for c in fetch_comments(details.aid, limit=15):
            print(f"  {c.published_at}  {c.author}  ({c.like_count} likes)  {c.content}")
