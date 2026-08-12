# 獨立驗證腳本：比較 yt-dlp 抓「頻道/使用者影片列表」跟「直播狀態」的表現，
# 跟我們自己手刻的 youtube.py / bilibili.py 對照。
# 搜尋頻道/使用者本身還是用我們自己的 search_channels() / search_users()，
# 因為 yt-dlp 沒有「用名字搜頻道」這個功能。
#
# 用法: python -m app.adapters.ytdlp_test

import sys

import yt_dlp

from app.adapters import bilibili, youtube


def ytdlp_recent_videos(url: str, limit: int = 5):
    opts = {
        "extract_flat": True,
        "quiet": True,
        "skip_download": True,
        "playlistend": limit,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    return info.get("entries", [])[:limit]


def ytdlp_live_status(url: str):
    opts = {"quiet": True, "skip_download": True}
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
        return info.get("is_live"), info.get("title")
    except yt_dlp.utils.DownloadError as e:
        return False, str(e)


def test_youtube():
    query = input("YouTube 搜尋關鍵字: ").strip()
    channels = youtube.search_channels(query, limit=5)
    for i, ch in enumerate(channels):
        print(f"  [{i}] {ch.channel_id}  {ch.title}")
    if not channels:
        return
    idx = int(input(f"pick [0-{len(channels)-1}]: ").strip() or 0)
    channel_id = channels[idx].channel_id

    print("\n[yt-dlp videos]")
    for entry in ytdlp_recent_videos(f"https://www.youtube.com/channel/{channel_id}/videos"):
        print(f"  {entry.get('id')}  {entry.get('title')}")

    print("\n[yt-dlp live]")
    is_live, title = ytdlp_live_status(f"https://www.youtube.com/channel/{channel_id}/live")
    print(f"  is_live={is_live}  {title}")


def test_bilibili():
    query = input("Bilibili 搜尋關鍵字: ").strip()
    users = bilibili.search_users(query, limit=5)
    for i, u in enumerate(users):
        print(f"  [{i}] {u.mid}  {u.name}")
    if not users:
        return
    idx = int(input(f"pick [0-{len(users)-1}]: ").strip() or 0)
    mid = users[idx].mid

    print("\n[yt-dlp videos]")
    for entry in ytdlp_recent_videos(f"https://space.bilibili.com/{mid}/video"):
        print(f"  {entry.get('id')}  {entry.get('title')}")

    print("\n[yt-dlp live]")
    is_live, title = ytdlp_live_status(f"https://live.bilibili.com/{mid}")
    print(f"  is_live={is_live}  {title}")


if __name__ == "__main__":
    platform = sys.argv[1] if len(sys.argv) > 1 else input("平台 (youtube/bilibili): ").strip()
    if platform == "youtube":
        test_youtube()
    elif platform == "bilibili":
        test_bilibili()
    else:
        print("unknown platform")
