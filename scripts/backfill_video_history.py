import argparse
import asyncio
import sys

from sqlalchemy.orm import joinedload

from app.db import SessionLocal
from app.fetching import sync_video_history_batch
from app.models import Platform, WatchTarget


def _label(target: WatchTarget) -> str:
    name = target.account_name or target.creator.display_name or target.external_id
    return f"{target.platform.value}:{name} ({target.external_id})"


def _cursor_label(cursor: str | None) -> str:
    if cursor is None:
        return "start"
    if cursor == "complete" or len(cursor) <= 20:
        return cursor
    return f"{cursor[:10]}...{cursor[-6:]}"


async def run(delay: float, bilibili_delay: float, max_rounds: int | None) -> None:
    round_number = 0
    failed_target_ids: set[int] = set()
    while max_rounds is None or round_number < max_rounds:
        db = SessionLocal()
        try:
            targets = (
                db.query(WatchTarget)
                .options(joinedload(WatchTarget.creator))
                .filter(
                    (WatchTarget.history_sync_cursor.is_(None))
                    | (WatchTarget.history_sync_cursor != "complete")
                )
                .order_by(WatchTarget.id)
                .all()
            )
            targets = [target for target in targets if target.id not in failed_target_ids]
            if not targets:
                if failed_target_ids:
                    print(
                        f"Run finished with {len(failed_target_ids)} failed channel(s); rerun later to retry them.",
                        flush=True,
                    )
                else:
                    print("All channel histories are complete.", flush=True)
                return

            round_number += 1
            print(f"Round {round_number}: {len(targets)} channel(s) pending", flush=True)
            successes = 0
            for target in targets:
                before = _cursor_label(target.history_sync_cursor)
                try:
                    inserted, complete = await sync_video_history_batch(db, target)
                    db.commit()
                    successes += 1
                    after = "complete" if complete else _cursor_label(target.history_sync_cursor)
                    print(
                        f"  {_label(target)}: {before} -> {after}; added {inserted}",
                        flush=True,
                    )
                except KeyboardInterrupt:
                    db.rollback()
                    raise
                except Exception as exc:
                    db.rollback()
                    failed_target_ids.add(target.id)
                    print(f"  {_label(target)}: ERROR {type(exc).__name__}: {exc}", flush=True)
                target_delay = bilibili_delay if target.platform == Platform.bilibili else delay
                if target_delay:
                    await asyncio.sleep(target_delay)

            if successes == 0:
                raise RuntimeError("No channel made progress in this round; stopping for a later retry.")
        finally:
            db.close()


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    parser = argparse.ArgumentParser(description="Backfill all channel video histories with resumable cursors.")
    parser.add_argument("--delay", type=float, default=1.0, help="Seconds between channel page requests.")
    parser.add_argument(
        "--bilibili-delay",
        type=float,
        default=15.0,
        help="Seconds after each Bilibili channel page request.",
    )
    parser.add_argument("--max-rounds", type=int, default=None, help="Stop after this many round-robin passes.")
    args = parser.parse_args()
    asyncio.run(run(max(args.delay, 0), max(args.bilibili_delay, 0), args.max_rounds))


if __name__ == "__main__":
    main()
