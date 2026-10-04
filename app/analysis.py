"""Exploratory, read-only clustering of stored content titles."""

import math
import re
import statistics
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.models import ContentItem, ContentItemStat, Creator, WatchTarget


STOP_WORDS = {"the", "and", "for", "but", "with", "from", "this", "that", "day", "night", "new", "video", "live", "stream", "today", "tomorrow", "what", "when", "into", "they", "your", "you", "are", "all", "after", "before", "minecraft", "world", "everything", "reacting", "watching", "playing", "hanging", "training", "season", "hours", "never", "anyone", "break", "practice", "returning", "chained", "preparing", "当你"}


def _terms(title: str) -> set[str]:
    title = unicodedata.normalize("NFKC", title).lower()
    title = re.sub(r"![a-z_]+|\b(?:day|night)\s*\d+\b|\b\d+(?:am|pm|est|cet)\b", " ", title)
    words = {word for word in re.findall(r"[a-z]{3,}", title) if word not in STOP_WORDS}
    for chunk in re.findall(r"[\u3400-\u9fff]{3,}", title):
        for size in (2, 3, 4):
            words.update(chunk[i:i + size] for i in range(len(chunk) - size + 1))
    return words - STOP_WORDS


def _age_bucket(item: ContentItem, stat: ContentItemStat) -> str:
    days = (stat.recorded_at - item.published_at).total_seconds() / 86400
    return "0-7d" if days < 7 else "8-30d" if days < 30 else "31d+"


def recent_topics(db: Session, days: int = 30) -> dict:
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    since = now - timedelta(days=days)
    rows = (
        db.query(ContentItem, WatchTarget, Creator)
        .join(WatchTarget, ContentItem.watch_target_id == WatchTarget.id)
        .join(Creator, WatchTarget.creator_id == Creator.id)
        .filter(ContentItem.published_at >= since, ContentItem.published_at <= now)
        .order_by(ContentItem.published_at.desc())
        .all()
    )
    unique = {}
    for item, target, creator in rows:
        key = (target.platform.value, item.external_id)
        if key not in unique:
            unique[key] = (item, target, {creator.display_name})
        else:
            unique[key][2].add(creator.display_name)
    seen_titles = set()
    entries = []
    for item, target, names in unique.values():
        normalized_title = re.sub(r"\W+", "", unicodedata.normalize("NFKC", item.title).lower())
        title_key = (target.creator_id, item.published_at.date(), normalized_title)
        if title_key in seen_titles:
            continue
        seen_titles.add(title_key)
        entries.append((item, target, names))
    terms = [_terms(item.title) for item, _, _ in entries]
    frequency = Counter(term for tokens in terms for term in tokens)
    weights = {term: math.log((len(entries) + 1) / (count + 1)) + 1 for term, count in frequency.items()}

    # Repeated distinctive terms form candidate topics. Avoid transitive graph
    # chaining, which joins unrelated titles through generic bridge words.
    candidates = defaultdict(list)
    for index, tokens in enumerate(terms):
        for term in tokens:
            if len(term) >= 5 or re.fullmatch(r"[\u3400-\u9fff]{2,4}", term):
                candidates[term].append(index)
    ranked = sorted(
        ((term, indices) for term, indices in candidates.items() if 3 <= len(indices) <= max(20, len(entries) // 3)),
        key=lambda pair: (-len(pair[1]), -len(pair[0]), -weights[pair[0]], pair[0]),
    )
    clusters = []
    for anchor, indices in ranked:
        members = set(indices)
        if any(len(members & previous) / len(members | previous) >= 0.5 for _, previous in clusters):
            continue
        clusters.append((anchor, members))

    latest = {}
    for stat in db.query(ContentItemStat).order_by(ContentItemStat.recorded_at.desc(), ContentItemStat.id.desc()).all():
        latest.setdefault(stat.content_item_id, stat)
    baselines = defaultdict(list)
    for item, target in db.query(ContentItem, WatchTarget).join(WatchTarget, ContentItem.watch_target_id == WatchTarget.id).all():
        stat = latest.get(item.id)
        if stat and stat.view_count is not None:
            baselines[(target.creator_id, target.platform.value, _age_bucket(item, stat))].append((item.id, stat.view_count))

    topics = []
    for anchor, indices in clusters:
        creators = set()
        items = []
        ratios = []
        for index in indices:
            item, target, names = entries[index]
            creators.update(names)
            stat = latest.get(item.id)
            baseline = ratio = None
            if stat and stat.view_count is not None:
                peers = [views for peer_id, views in baselines[(target.creator_id, target.platform.value, _age_bucket(item, stat))] if peer_id != item.id]
                if len(peers) >= 3:
                    baseline = statistics.median(peers)
                    if baseline > 0:
                        ratio = round(stat.view_count / baseline, 2)
                        ratios.append(ratio)
            items.append({
                "id": item.id, "title": item.title, "creators": sorted(names),
                "platform": target.platform.value,
                "published_at": item.published_at.isoformat() + "Z",
                "url": f"/video/{item.id}",
                "views": stat.view_count if stat else None,
                "creator_baseline_views": baseline,
                "relative_attention": ratio,
            })
        common = Counter(term for index in indices for term in terms[index])
        items.sort(key=lambda item: item["published_at"], reverse=True)
        quoted = Counter(
            phrase for item in items
            for phrase in re.findall(r"[「『《](.{2,30}?)[」』》]", item["title"])
        )
        label = next((phrase for phrase, count in quoted.most_common() if count >= 2), anchor)
        views_by_platform = defaultdict(list)
        for entry in items:
            if entry["views"] is not None:
                views_by_platform[entry["platform"]].append(entry["views"])
        topics.append({
            "anchor": anchor,
            "label": label,
            "representative_title": min(items, key=lambda item: len(item["title"]))["title"],
            "keywords": [term for term, count in common.most_common() if count >= 2][:5],
            "item_count": len(items), "creator_count": len(creators),
            "creators": sorted(creators),
            "median_views_by_platform": {
                platform: statistics.median(views) for platform, views in views_by_platform.items()
            },
            "view_sample_count": sum(map(len, views_by_platform.values())),
            "median_relative_attention": round(statistics.median(ratios), 2) if len(ratios) >= 3 else None,
            "attention_sample_count": len(ratios),
            "creator_influence_assessment": "insufficient_data",
            "items": items,
        })
    topics.sort(key=lambda topic: (-topic["creator_count"], -topic["item_count"]))
    return {
        "generated_at": now.isoformat() + "Z", "since": since.isoformat() + "Z",
        "days": days, "content_count": len(rows),
        "unique_platform_content_count": len(unique), "analysis_item_count": len(entries),
        "method": "repeated title terms; creator/platform/video-age median baseline; exploratory, not causal",
        "topics": topics,
    }
