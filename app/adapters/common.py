from dataclasses import dataclass
from typing import Any


@dataclass
class HistoryPage:
    entries: list[Any]
    next_cursor: str | None
    is_complete: bool
