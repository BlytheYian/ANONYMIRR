"""Read-only Bilibili subtitle probe using the project's WBI device identity."""

import argparse
import json
import time

import requests

from app.adapters import bilibili
from app.db import SessionLocal
from app.models import ContentItem, Platform, WatchTarget


def request_json(session, url, params, bvid, cookie):
    response = session.get(
        url,
        params=params,
        headers={
            "origin": "https://www.bilibili.com",
            "referer": f"https://www.bilibili.com/video/{bvid}",
            "cookie": cookie,
        },
        timeout=bilibili.REQUEST_TIMEOUT,
    )
    result = {"http_status": response.status_code}
    try:
        data = response.json()
        result["code"] = data.get("code")
        result["message"] = data.get("message")
        result["data"] = data.get("data")
    except ValueError:
        result["message"] = response.text[:120]
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=8)
    args = parser.parse_args()
    db = SessionLocal()
    try:
        rows = (
            db.query(ContentItem.external_id, ContentItem.title)
            .join(WatchTarget, ContentItem.watch_target_id == WatchTarget.id)
            .filter(WatchTarget.platform == Platform.bilibili)
            .order_by(ContentItem.published_at.desc())
            .limit(args.limit * 2)
            .all()
        )
        videos = list(dict.fromkeys(rows))[:args.limit]
    finally:
        db.close()

    session = requests.Session()
    session.headers.update(bilibili.HEADERS)
    buvid3, buvid4 = bilibili._get_buvid(session)
    image_key, sub_key = bilibili._get_wbi_keys(session)
    mixin_key = bilibili._get_mixin_key(image_key, sub_key)
    cookie = f"buvid3={buvid3};buvid4={buvid4}"

    for bvid, title in videos:
        base = {"bvid": bvid, **bilibili.DEVICE_FINGERPRINT_PARAMS}
        view = request_json(
            session, "https://api.bilibili.com/x/web-interface/wbi/view",
            bilibili._sign_params(base, mixin_key), bvid, cookie,
        )
        report = {"bvid": bvid, "title": title, "view_http": view["http_status"], "view_code": view.get("code")}
        if view.get("code") != 0 or not view.get("data"):
            report["status"] = "view_failed"
            report["message"] = view.get("message")
            print(json.dumps(report, ensure_ascii=False))
            continue
        cid = view["data"]["cid"]
        aid = view["data"]["aid"]
        player = request_json(
            session, "https://api.bilibili.com/x/player/wbi/v2",
            bilibili._sign_params({"aid": aid, "cid": cid, **bilibili.DEVICE_FINGERPRINT_PARAMS}, mixin_key),
            bvid, cookie,
        )
        report.update({"player_http": player["http_status"], "player_code": player.get("code")})
        if player.get("code") != 0 or not player.get("data"):
            report["status"] = "player_failed"
            report["message"] = player.get("message")
            print(json.dumps(report, ensure_ascii=False))
            continue
        data = player["data"]
        tracks = (data.get("subtitle") or {}).get("subtitles") or []
        report["need_login_subtitle"] = data.get("need_login_subtitle")
        report["tracks"] = [{"language": track.get("lan"), "name": track.get("lan_doc"), "type": track.get("type")} for track in tracks]
        report["status"] = "tracks_found" if tracks else ("authentication_needed_to_check" if report["need_login_subtitle"] else "no_tracks")
        if tracks:
            subtitle_url = tracks[0].get("subtitle_url", "")
            if subtitle_url.startswith("//"):
                subtitle_url = "https:" + subtitle_url
            subtitle = session.get(subtitle_url, headers={"referer": f"https://www.bilibili.com/video/{bvid}", "cookie": cookie}, timeout=bilibili.REQUEST_TIMEOUT)
            report["subtitle_http"] = subtitle.status_code
            try:
                body = subtitle.json().get("body") or []
                report["subtitle_segments"] = len(body)
                report["sample"] = [segment.get("content", "") for segment in body[:2]]
            except ValueError:
                report["subtitle_segments"] = None
        print(json.dumps(report, ensure_ascii=False))
        time.sleep(0.5)


if __name__ == "__main__":
    main()
