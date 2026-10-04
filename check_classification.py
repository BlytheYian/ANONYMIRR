"""Read-only classification probe for the current SQLite data."""

import argparse
import re
from collections import defaultdict

from app.analysis import recent_topics
from app.db import SessionLocal
from app.models import ContentItem, Creator, WatchTarget


# These are evidence rules for a feasibility check, not a production taxonomy.
CATEGORY_RULES = {
    "Minecraft": r"minecraft|\bmc\b|我的世界",
    "Terraria": r"terraria|calamity",
    "PvP／競技": r"\bpvp\b|\branked\b|\branking\b|\bplayoffs\b|\bmidoffs\b|world record|speedrun",
    "反應／觀賽": r"react(?:ing|ion)?|watchparty|watching|觀賽|看影片|看視頻",
    "長時間企劃": r"subathon|sapsathon|馬拉松|马拉松",
    "挑戰／特殊規則": r"\bchallenge\b|only world|逃脫|逃脱|只要|全是|所有.*都",
}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=30, help="Window for topic discovery")
    args = parser.parse_args()
    db = SessionLocal()
    try:
        rows = (
            db.query(ContentItem, WatchTarget, Creator)
            .join(WatchTarget, ContentItem.watch_target_id == WatchTarget.id)
            .join(Creator, WatchTarget.creator_id == Creator.id)
            .order_by(ContentItem.published_at.desc())
            .all()
        )
        unique = {}
        for item, target, creator in rows:
            unique.setdefault((target.platform.value, item.external_id), (item, target, creator))
        samples = defaultdict(list)
        unclassified = []
        for item, target, creator in unique.values():
            labels = [name for name, pattern in CATEGORY_RULES.items() if re.search(pattern, item.title, re.IGNORECASE)]
            if labels:
                for label in labels:
                    samples[label].append((item.id, creator.display_name, item.title))
            else:
                unclassified.append((item.id, creator.display_name, item.title))

        print(f"分類試驗：{len(rows)} 筆資料庫紀錄；{len(unique)} 部不同平台影片")
        print(f"標題有明確類別線索：{len(unique) - len(unclassified)}/{len(unique)}；無線索：{len(unclassified)}")
        for label, matches in sorted(samples.items(), key=lambda pair: -len(pair[1])):
            print(f"\n{label} ({len(matches)})")
            for item_id, creator, title in matches[:3]:
                print(f"  #{item_id} {creator}: {title}")
        print("\n無法由標題判定的例子：")
        for item_id, creator, title in unclassified[:10]:
            print(f"  #{item_id} {creator}: {title}")

        analysis = recent_topics(db, args.days)
        print(f"\n近 {args.days} 天主題試驗：{analysis['analysis_item_count']} 筆去重後內容；{len(analysis['topics'])} 群（至少 3 筆）")
        for topic in analysis["topics"]:
            print(f"  {topic['label']}: {topic['item_count']} 部、{topic['creator_count']} 位創作者；觀看樣本 {topic['view_sample_count']} 部")
    finally:
        db.close()


if __name__ == "__main__":
    main()
