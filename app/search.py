import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from difflib import SequenceMatcher
from functools import lru_cache

from opencc import OpenCC
from sqlalchemy.orm import Session, selectinload

from app.models import ContentItem, Creator, ItemType, Platform, WatchTarget
from app.serializers import PLATFORM_LABELS, serialize_content_item

FIELD_WEIGHTS = {
    "title": 1.00,
    "creator": 0.90,
    "collaborator": 0.85,
    "account": 0.80,
    "group": 0.55,
    "platform": 0.35,
}
MIN_FIELD_SCORE = 0.30
MIN_VIDEO_SCORE = 0.40
MIN_TIME_WEIGHT = 0.85
TIME_WEIGHT_RANGE = 0.15
TIME_WEIGHT_DAYS = 365.25 * 3
_to_simplified = OpenCC("t2s")


@dataclass
class SearchHit:
    item: ContentItem
    score: float
    matched_fields: tuple[str, ...]
    matched_terms: int


@lru_cache(maxsize=50_000)
def normalize_search_text(value: str | None, keep_spaces: bool = False) -> str:
    if not value:
        return ""
    value = unicodedata.normalize("NFKC", value)
    value = _to_simplified.convert(value).casefold()
    if keep_spaces:
        return re.sub(r"[^\w\u3400-\u9fff]+", " ", value).strip()
    return re.sub(r"[^\w\u3400-\u9fff]+", "", value)


def char_ngrams(text: str, size: int = 2) -> set[str]:
    if len(text) < size:
        return {text} if text else set()
    return {text[index:index + size] for index in range(len(text) - size + 1)}


def dice_similarity(search_term: str, field_value: str) -> float:
    query_parts = char_ngrams(search_term)
    field_parts = char_ngrams(field_value)
    if not query_parts or not field_parts:
        return 0.0
    return 2 * len(query_parts & field_parts) / (len(query_parts) + len(field_parts))


def text_match_score(search_term: str, field_value: str) -> float:
    search_term = normalize_search_text(search_term)
    field_value = normalize_search_text(field_value)
    if not search_term or not field_value:
        return 0.0
    if search_term == field_value:
        return 1.0
    if field_value.startswith(search_term):
        return 0.95
    if search_term in field_value:
        return 0.85
    if len(search_term) < 2:
        return 0.0
    ngram_similarity = dice_similarity(search_term, field_value)
    ngram_score = ngram_similarity * 0.75
    # SequenceMatcher is substantially more expensive. With no shared
    # character fragment it cannot produce a useful result above our cutoff.
    sequence_score = (
        SequenceMatcher(None, search_term, field_value).ratio() * 0.65
        if ngram_similarity > 0
        else 0.0
    )
    return max(ngram_score, sequence_score)


def time_weight(published_at: datetime, now: datetime | None = None) -> float:
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    if now.tzinfo is not None:
        now = now.astimezone(timezone.utc).replace(tzinfo=None)
    if published_at.tzinfo is not None:
        published_at = published_at.astimezone(timezone.utc).replace(tzinfo=None)
    age_days = max(0.0, (now - published_at).total_seconds() / 86_400)
    remaining_ratio = max(0.0, 1.0 - age_days / TIME_WEIGHT_DAYS)
    return MIN_TIME_WEIGHT + TIME_WEIGHT_RANGE * remaining_ratio


def _platform_aliases(platform: Platform) -> tuple[str, ...]:
    aliases = {
        Platform.youtube: ("YouTube", "YT", "油管"),
        Platform.bilibili: ("Bilibili", "B站", "哔哩哔哩", "嗶哩嗶哩"),
        Platform.twitch: ("Twitch",),
        Platform.tiktok: ("TikTok", "抖音"),
    }
    return aliases.get(platform, (PLATFORM_LABELS.get(platform, platform.value),))


def _video_fields(item: ContentItem, tracked_targets: dict[tuple[Platform, str], WatchTarget]):
    target = item.watch_target
    creator = target.creator if target else None
    fields: list[tuple[str, str, float]] = [("title", item.title, FIELD_WEIGHTS["title"])]
    if target:
        fields.extend(
            ("platform", alias, FIELD_WEIGHTS["platform"])
            for alias in _platform_aliases(target.platform)
        )
        if target.account_name:
            fields.append(("account", target.account_name, FIELD_WEIGHTS["account"]))
    if creator:
        fields.append(("creator", creator.display_name, FIELD_WEIGHTS["creator"]))
        if creator.group:
            fields.append(("group", creator.group.name, FIELD_WEIGHTS["group"]))
    for collaborator in item.collaborators:
        tracked = tracked_targets.get((collaborator.platform, collaborator.platform_uid))
        if tracked is None:
            continue
        fields.append(("collaborator", tracked.creator.display_name, FIELD_WEIGHTS["collaborator"]))
        if tracked.account_name:
            fields.append(("account", tracked.account_name, FIELD_WEIGHTS["account"]))
        if tracked.creator.group:
            fields.append(("group", tracked.creator.group.name, FIELD_WEIGHTS["group"]))
    return fields


def search_videos(db: Session, query: str) -> list[dict]:
    normalized_query = normalize_search_text(query, keep_spaces=True)
    terms = [normalize_search_text(term) for term in normalized_query.split() if normalize_search_text(term)]
    if not terms:
        return []
    full_query = normalize_search_text(query)

    targets = (
        db.query(WatchTarget)
        .options(selectinload(WatchTarget.creator).selectinload(Creator.group))
        .all()
    )
    tracked_targets = {(target.platform, target.external_id): target for target in targets}
    items = (
        db.query(ContentItem)
        .filter(ContentItem.item_type == ItemType.video)
        .options(
            selectinload(ContentItem.watch_target).selectinload(WatchTarget.creator).selectinload(Creator.group),
            selectinload(ContentItem.collaborators),
        )
        .all()
    )

    hits: list[SearchHit] = []
    for item in items:
        fields = _video_fields(item, tracked_targets)
        best_matches = []
        matched_fields: set[str] = set()
        for term in terms:
            candidates = []
            for field_name, field_value, weight in fields:
                raw_score = text_match_score(term, field_value)
                if raw_score >= MIN_FIELD_SCORE:
                    candidates.append((raw_score * weight, field_name))
            if candidates:
                best_score, field_name = max(candidates)
                best_matches.append(best_score)
                matched_fields.add(field_name)
            else:
                best_matches.append(0.0)

        matched_terms = sum(score > 0 for score in best_matches)
        coverage = matched_terms / len(terms)
        average_score = sum(best_matches) / matched_terms if matched_terms else 0.0
        score = average_score * (0.4 + 0.6 * coverage)

        phrase_matches = []
        for field_name, field_value, weight in fields:
            raw_score = text_match_score(full_query, field_value)
            if raw_score >= 0.85:
                phrase_matches.append((raw_score, weight, field_name))
        if phrase_matches:
            _raw_score, weight, field_name = max(phrase_matches)
            score += 0.15 * weight
            matched_fields.add(field_name)
        if len(matched_fields) > 1:
            score += min(0.05, 0.02 * (len(matched_fields) - 1))

        if score >= MIN_VIDEO_SCORE:
            score *= time_weight(item.published_at)
            hits.append(SearchHit(item, score, tuple(sorted(matched_fields)), matched_terms))

    hits.sort(key=lambda hit: (hit.score, hit.matched_terms, len(hit.matched_fields), hit.item.published_at), reverse=True)
    results = []
    for hit in hits:
        result = serialize_content_item(hit.item)
        result["search_score"] = round(hit.score, 3)
        result["matched_fields"] = hit.matched_fields
        results.append(result)
    return results
