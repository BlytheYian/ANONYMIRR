from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

BASE_DIR = Path(__file__).resolve().parent

app = FastAPI(title="ANONYMIRR")
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
templates = Jinja2Templates(directory=BASE_DIR / "templates")

MOCK_PEOPLE = [
    {
        "id": 1,
        "name": "某某Vtuber",
        "bio": "偶爾唱歌,偶爾雜談,歡迎路過坐坐。",
        "group": "VTuber",
        "updated_at": "2026-08-09",
        "links": [
            {"platform": "Bilibili", "account_name": "某某Vtuber", "url": "https://space.bilibili.com/000001", "is_live": True, "live_title": "深夜聊天雜談ing", "follower_count": "12.4萬 粉絲"},
            {"platform": "Bilibili", "account_name": "某某Vtuber雜談台", "url": "https://space.bilibili.com/000002", "follower_count": "3.2萬 粉絲"},
            {"platform": "YouTube", "account_name": "某某Vtuber", "url": "https://youtube.com/@somevtuber", "follower_count": "8.9萬 訂閱"},
        ],
    },
    {
        "id": 2,
        "name": "某某頻道",
        "bio": "週更雜談頻道,分享日常大小事。",
        "group": "生活頻道",
        "updated_at": "2026-08-08",
        "links": [
            {"platform": "YouTube", "account_name": "某某頻道", "url": "https://youtube.com/@somechannel", "is_live": True, "live_title": "週末雜談直播", "follower_count": "15.6萬 訂閱"},
        ],
    },
    {
        "id": 3,
        "name": "某某遊戲台",
        "bio": "主打競技遊戲上分實況。",
        "group": "遊戲實況",
        "updated_at": "2026-08-07",
        "links": [
            {"platform": "Twitch", "account_name": "某某遊戲台", "url": "https://twitch.tv/somegamer", "is_live": True, "live_title": "排位上分實況", "follower_count": "6.8萬 關注"},
            {"platform": "YouTube", "account_name": "某某遊戲台精華剪輯", "url": "https://youtube.com/@somegamerclips", "follower_count": "2.1萬 訂閱"},
        ],
    },
    {
        "id": 4,
        "name": "某某舞蹈家",
        "bio": "舞蹈練習室,深夜限定。",
        "group": "VTuber",
        "updated_at": "2026-08-09",
        "links": [
            {"platform": "TikTok", "account_name": "某某舞蹈家", "url": "https://tiktok.com/@somedancer", "is_live": True, "live_title": "深夜練習室", "follower_count": "24.3萬 粉絲"},
        ],
    },
    {
        "id": 5,
        "name": "某某音樂",
        "bio": "原創音樂與翻唱分享。",
        "group": "VTuber",
        "updated_at": "2026-08-06",
        "links": [
            {"platform": "YouTube", "account_name": "某某音樂", "url": "https://youtube.com/@somemusic", "follower_count": "5.4萬 訂閱"},
            {"platform": "Bilibili", "account_name": "某某音樂翻唱台", "url": "https://space.bilibili.com/000003", "follower_count": "1.9萬 粉絲"},
        ],
    },
    {"id": 6, "name": "某某美食", "bio": "業餘美食實驗紀錄。", "group": "生活頻道", "updated_at": "2026-08-05"},
]

MOCK_GROUPS = [
    {"name": "VTuber", "pic": None},
    {"name": "生活頻道", "pic": None},
    {"name": "遊戲實況", "pic": None},
]

MOCK_SEARCH_RESULTS = [
    {"platform": "YouTube", "display_name": "某某頻道二號機", "url": "https://youtube.com/@somechannel2", "followers": "8.4萬 訂閱"},
    {"platform": "Bilibili", "display_name": "深夜雜談小屋", "url": "https://space.bilibili.com/900001", "followers": "1.8萬 粉絲"},
    {"platform": "Twitch", "display_name": "某某遊戲台二號機", "url": "https://twitch.tv/somegamer2", "followers": "1.1萬 關注"},
    {"platform": "YouTube", "display_name": "新人實況主A", "url": "https://youtube.com/@newfacea", "followers": "320 訂閱"},
    {"platform": "Bilibili", "display_name": "某某美食日記", "url": "https://space.bilibili.com/900002", "followers": "9,200 粉絲"},
    {"platform": "Twitch", "display_name": "某某音樂人", "url": "https://twitch.tv/somemusician", "followers": "4,800 關注"},
]


def get_live_link(person):
    return next((link for link in person.get("links", []) if link.get("is_live")), None)

MOCK_ITEMS = [
    {
        "id": 1,
        "platform": "YouTube",
        "title": "【定期放送】週末雜談 EP.42",
        "author": "某某頻道",
        "creator_id": 2,
        "published_at": "2 小時前",
        "published_at_exact": "2026/08/10 18:00",
        "minutes_ago": 120,
        "is_live": False,
        "description": "本週雜談內容包含近況分享、觀眾提問回覆,以及下週企劃預告。",
        "view_count": "1.2萬",
        "like_count": "890",
    },
    {
        "id": 2,
        "platform": "Bilibili",
        "title": "深夜聊天雜談ing",
        "author": "某某Vtuber",
        "creator_id": 1,
        "published_at": "現在",
        "published_at_exact": "2026/08/10 20:00",
        "minutes_ago": 0,
        "is_live": True,
        "description": "直播中,歡迎路過坐坐聊聊天。",
        "view_count": "3,420",
        "like_count": "156",
    },
    {
        "id": 3,
        "platform": "YouTube",
        "title": "新曲 MV 正式公開",
        "author": "某某音樂",
        "creator_id": 5,
        "published_at": "昨天",
        "published_at_exact": "2026/08/09 20:00",
        "minutes_ago": 1440,
        "is_live": False,
        "description": "全新原創曲目 MV,詞曲編曲皆為自製,歡迎收聽分享。",
        "view_count": "5.8萬",
        "like_count": "4,200",
    },
    {
        "id": 4,
        "platform": "Bilibili",
        "title": "今天吃了什麼 - 動態更新",
        "author": "某某美食",
        "creator_id": 6,
        "published_at": "3 小時前",
        "published_at_exact": "2026/08/10 17:00",
        "minutes_ago": 180,
        "is_live": False,
        "description": "",
        "view_count": "2,100",
        "like_count": "310",
    },
    {
        "id": 5,
        "platform": "Twitch",
        "title": "排位上分實況",
        "author": "某某遊戲台",
        "creator_id": 3,
        "published_at": "1 小時前",
        "published_at_exact": "2026/08/10 19:00",
        "minutes_ago": 60,
        "is_live": False,
        "description": "今天目標衝上大師分,歡迎來聊戰術。",
        "view_count": "8,760",
        "like_count": "612",
    },
]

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

MOCK_VIDEO_STATS = {
    1: [
        {"date": "8/04", "views": 3200, "likes": 220, "comments": 40},
        {"date": "8/05", "views": 4800, "likes": 340, "comments": 65},
        {"date": "8/06", "views": 6100, "likes": 460, "comments": 90},
        {"date": "8/07", "views": 7900, "likes": 580, "comments": 120},
        {"date": "8/08", "views": 9400, "likes": 700, "comments": 150},
        {"date": "8/09", "views": 10700, "likes": 800, "comments": 180},
        {"date": "8/10", "views": 12000, "likes": 890, "comments": 210},
    ],
    2: [
        {"date": "8/04", "views": 800, "likes": 30, "comments": 5},
        {"date": "8/05", "views": 1400, "likes": 55, "comments": 10},
        {"date": "8/06", "views": 1900, "likes": 80, "comments": 15},
        {"date": "8/07", "views": 2500, "likes": 105, "comments": 20},
        {"date": "8/08", "views": 2900, "likes": 125, "comments": 25},
        {"date": "8/09", "views": 3200, "likes": 140, "comments": 30},
        {"date": "8/10", "views": 3420, "likes": 156, "comments": 38},
    ],
    3: [
        {"date": "8/04", "views": 15000, "likes": 900, "comments": 120},
        {"date": "8/05", "views": 22000, "likes": 1500, "comments": 220},
        {"date": "8/06", "views": 31000, "likes": 2200, "comments": 320},
        {"date": "8/07", "views": 40000, "likes": 2900, "comments": 430},
        {"date": "8/08", "views": 47000, "likes": 3400, "comments": 520},
        {"date": "8/09", "views": 53000, "likes": 3800, "comments": 600},
        {"date": "8/10", "views": 58000, "likes": 4200, "comments": 680},
    ],
    4: [
        {"date": "8/04", "views": 400, "likes": 40, "comments": 5},
        {"date": "8/05", "views": 700, "likes": 70, "comments": 9},
        {"date": "8/06", "views": 1000, "likes": 110, "comments": 14},
        {"date": "8/07", "views": 1350, "likes": 150, "comments": 19},
        {"date": "8/08", "views": 1650, "likes": 190, "comments": 24},
        {"date": "8/09", "views": 1900, "likes": 240, "comments": 29},
        {"date": "8/10", "views": 2100, "likes": 310, "comments": 35},
    ],
    5: [
        {"date": "8/04", "views": 1200, "likes": 60, "comments": 10},
        {"date": "8/05", "views": 2400, "likes": 120, "comments": 20},
        {"date": "8/06", "views": 3600, "likes": 190, "comments": 32},
        {"date": "8/07", "views": 5000, "likes": 270, "comments": 46},
        {"date": "8/08", "views": 6300, "likes": 350, "comments": 60},
        {"date": "8/09", "views": 7500, "likes": 450, "comments": 78},
        {"date": "8/10", "views": 8760, "likes": 612, "comments": 95},
    ],
}

MOCK_VIDEO_COMMENTS = {
    1: [
        {"author": "路人A", "content": "這集雜談笑死", "published_at": "1 小時前"},
        {"author": "路人B", "content": "剪輯越來越好了", "published_at": "40 分鐘前"},
    ],
    2: [
        {"author": "路人C", "content": "現正觀看", "published_at": "5 分鐘前"},
        {"author": "路人D", "content": "今天狀態不錯", "published_at": "2 分鐘前"},
    ],
    3: [
        {"author": "路人E", "content": "新曲好聽!", "published_at": "3 小時前"},
    ],
}


def build_live_streamers():
    live_streamers = []
    for person in MOCK_PEOPLE:
        live_link = get_live_link(person)
        if live_link:
            live_streamers.append(
                {"id": person["id"], "name": person["name"], "live_title": live_link.get("live_title", "")}
            )
    return live_streamers


@app.get("/")
async def home(request: Request):
    live_streamers = build_live_streamers()
    return templates.TemplateResponse(
        "home.html",
        {
            "request": request,
            "live_streamers": live_streamers,
            "today_items": MOCK_ITEMS,
            "today_posts": MOCK_POSTS,
        },
    )


@app.get("/live")
async def live(request: Request, streamer: str | None = None):
    live_streamers = build_live_streamers()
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


def known_group_names():
    return {g["name"] for g in MOCK_GROUPS}


def find_group(name):
    return next((g for g in MOCK_GROUPS if g["name"] == name), {"name": name or "未分組", "pic": None})


def augment_with_live_platform(people):
    result = []
    for person in people:
        entry = dict(person)
        live_link = get_live_link(person)
        if live_link:
            entry["live_platform"] = live_link["platform"].lower()
        result.append(entry)
    return result


def build_watchlist_people(group=None):
    people = MOCK_PEOPLE if group is None else [p for p in MOCK_PEOPLE if get_group(p) == group]
    return augment_with_live_platform(people)


@app.get("/watchlist")
async def watchlist(request: Request):
    groups = [
        {"name": g["name"], "pic": g.get("pic"), "members": build_watchlist_people(g["name"])}
        for g in MOCK_GROUPS
    ]
    ungrouped = [p for p in MOCK_PEOPLE if get_group(p) not in known_group_names()]
    if ungrouped:
        groups.append({"name": "未分組", "pic": None, "members": augment_with_live_platform(ungrouped)})
    return templates.TemplateResponse(
        "watchlist_groups.html", {"request": request, "groups": groups}
    )


@app.get("/watchlist/{group_name}")
async def watchlist_group(request: Request, group_name: str):
    if group_name == "未分組" and group_name not in known_group_names():
        people = augment_with_live_platform(
            [p for p in MOCK_PEOPLE if get_group(p) not in known_group_names()]
        )
    else:
        people = build_watchlist_people(group_name)
    return templates.TemplateResponse(
        "overview.html",
        {"request": request, "people": people, "group_name": group_name},
    )


@app.get("/watchlist/groups/new-form")
async def group_new_form(request: Request):
    return templates.TemplateResponse("_group_new_modal.html", {"request": request})


@app.post("/watchlist/groups")
async def create_group(request: Request):
    form = await request.form()
    name = form.get("name", "").strip()
    pic = form.get("pic", "").strip() or None
    if name and name not in known_group_names():
        MOCK_GROUPS.append({"name": name, "pic": pic})
    return Response(status_code=204, headers={"HX-Redirect": "/watchlist"})


@app.get("/creators/new-form")
async def creator_new_form(request: Request):
    return templates.TemplateResponse(
        "_creator_new_modal.html", {"request": request, "groups": MOCK_GROUPS}
    )


@app.post("/creators")
async def create_creator(request: Request):
    form = await request.form()

    links = []
    for platform, account_name, url in zip(
        form.getlist("link_platform"),
        form.getlist("link_account_name"),
        form.getlist("link_url"),
    ):
        url = url.strip()
        if not url:
            continue
        links.append({
            "platform": platform,
            "account_name": account_name.strip(),
            "url": url,
        })

    name = form.get("name", "").strip()
    if not name and links:
        # 沒填名稱時,預設用第一個頻道連結的帳號名稱(平台帳號真實名稱,不是使用者自訂的標籤)
        name = links[0]["account_name"] or links[0]["platform"]
    if not name:
        return Response(status_code=204, headers={"HX-Redirect": "/watchlist"})

    bio = form.get("bio", "").strip()
    group = form.get("group", "").strip()

    new_id = max((p["id"] for p in MOCK_PEOPLE), default=0) + 1
    person = {"id": new_id, "name": name, "bio": bio}
    if group:
        person["group"] = group
    if links:
        person["links"] = links
    MOCK_PEOPLE.append(person)

    return Response(status_code=204, headers={"HX-Redirect": f"/streamer/{new_id}"})


@app.get("/search/accounts")
async def search_accounts(request: Request, q: str = ""):
    query = q.strip().lower()
    results = [r for r in MOCK_SEARCH_RESULTS if query and query in r["display_name"].lower()]
    return templates.TemplateResponse(
        "_search_account_results.html",
        {"request": request, "results": results, "query": query},
    )


@app.get("/settings")
async def settings(request: Request):
    return templates.TemplateResponse("settings.html", {"request": request})


@app.get("/feed")
async def feed(request: Request):
    feed_entries = [{"type": "post", **post} for post in MOCK_POSTS] + [
        {"type": "video", **item} for item in MOCK_ITEMS
    ]
    feed_entries.sort(key=lambda entry: entry["minutes_ago"])
    return templates.TemplateResponse(
        "feed.html", {"request": request, "entries": feed_entries}
    )


@app.get("/favorites")
async def favorites(request: Request):
    entries = [{"type": "post", **post} for post in MOCK_POSTS] + [
        {"type": "video", **item} for item in MOCK_ITEMS
    ]
    entries.sort(key=lambda entry: entry["minutes_ago"])
    return templates.TemplateResponse(
        "favorites.html", {"request": request, "entries": entries}
    )


@app.get("/streamer/{creator_id}")
async def streamer_detail(request: Request, creator_id: int):
    person = next((p for p in MOCK_PEOPLE if p["id"] == creator_id), None)
    streamer_items = [item for item in MOCK_ITEMS if item.get("creator_id") == creator_id]
    streamer_posts = [post for post in MOCK_POSTS if post.get("creator_id") == creator_id]
    return templates.TemplateResponse(
        "streamer.html",
        {
            "request": request,
            "person": person,
            "group": find_group(get_group(person)) if person else None,
            "live_link": get_live_link(person) if person else None,
            "streamer_items": streamer_items,
            "streamer_posts": streamer_posts,
        },
    )


@app.get("/streamer/{creator_id}/edit-panel")
async def streamer_edit_panel(request: Request, creator_id: int):
    person = next((p for p in MOCK_PEOPLE if p["id"] == creator_id), None)
    return templates.TemplateResponse(
        "_streamer_sidebar_edit.html",
        {"request": request, "person": person, "groups": MOCK_GROUPS},
    )


@app.post("/streamer/{creator_id}/edit")
async def streamer_edit_submit(request: Request, creator_id: int):
    person = next((p for p in MOCK_PEOPLE if p["id"] == creator_id), None)
    if person is None:
        return templates.TemplateResponse(
            "_streamer_sidebar.html",
            {"request": request, "person": None, "group": None, "live_link": None},
        )

    form = await request.form()
    old_name = person["name"]
    new_name = form.get("name", "").strip() or old_name
    person["name"] = new_name
    person["bio"] = form.get("bio", "").strip()
    person["banner_url"] = form.get("banner_url", "").strip() or None
    person["avatar_url"] = form.get("avatar_url", "").strip() or None
    group = form.get("group", "").strip()
    if group:
        person["group"] = group
    else:
        person.pop("group", None)

    old_links_by_url = {link["url"]: link for link in person.get("links", [])}
    links = []
    for platform, account_name, url in zip(
        form.getlist("link_platform"),
        form.getlist("link_account_name"),
        form.getlist("link_url"),
    ):
        url = url.strip()
        if not url:
            continue
        new_link = {
            "platform": platform,
            "account_name": account_name.strip(),
            "url": url,
        }
        old_link = old_links_by_url.get(url)
        if old_link and old_link.get("is_live"):
            new_link["is_live"] = True
            new_link["live_title"] = old_link.get("live_title", "")
        if old_link and old_link.get("follower_count"):
            new_link["follower_count"] = old_link["follower_count"]
        links.append(new_link)
    person["links"] = links

    if new_name != old_name:
        # id 才是真正的識別碼,改名不影響路由；這裡只是同步更新顯示用的快取文字
        for item in MOCK_ITEMS:
            if item.get("creator_id") == creator_id:
                item["author"] = new_name
        for post in MOCK_POSTS:
            if post.get("creator_id") == creator_id:
                post["author"] = new_name

    return templates.TemplateResponse(
        "_streamer_sidebar.html",
        {
            "request": request,
            "person": person,
            "group": find_group(get_group(person)),
            "live_link": get_live_link(person),
        },
    )


@app.get("/video/{item_id}")
async def video_detail(request: Request, item_id: int):
    item = next((i for i in MOCK_ITEMS if i["id"] == item_id), None)
    comments = MOCK_VIDEO_COMMENTS.get(item_id, [])
    stats = MOCK_VIDEO_STATS.get(item_id, [])
    return templates.TemplateResponse(
        "video.html", {"request": request, "item": item, "comments": comments, "stats": stats}
    )


@app.get("/post/{post_id}")
async def post_detail(request: Request, post_id: int):
    post = next((p for p in MOCK_POSTS if p["id"] == post_id), None)
    comments = MOCK_COMMENTS.get(post_id, [])
    return templates.TemplateResponse(
        "post.html", {"request": request, "post": post, "comments": comments}
    )
