"""Read side: paging, statements and a cached summary."""

from __future__ import annotations

from dataclasses import dataclass

from ledger.access import User, can_read, require
from ledger.events import Movement
from ledger.service import Ledger
from ledger.store import Entry


@dataclass(frozen=True)
class Page:
    entries: list[Entry]
    next_cursor: int | None


@dataclass(frozen=True)
class Statement:
    opening: int
    closing: int
    entries: list[Entry]


class Reports:
    def __init__(self, ledger: Ledger) -> None:
        self._ledger = ledger
        self._summary: dict[str, dict[str, int]] = {}
        ledger.bus.subscribe(self._on_movement)

    def _on_movement(self, movement: Movement) -> None:
        self._summary.clear()

    def page(self, user: User, account: str, cursor: int | None = None, size: int = 50) -> Page:
        require(can_read(user, account))
        if not 1 <= size <= 200:
            raise ValueError("size must be between 1 and 200")
        rows = self._ledger.store.entries(account, after_seq=cursor or 0)
        page = rows[:size]
        return Page(page, page[-1].seq if len(rows) > size else None)

    def statement(self, user: User, account: str, start: float, end: float) -> Statement:
        require(can_read(user, account))
        rows = self._ledger.store.entries(account)
        opening = sum(e.delta for e in rows if e.at < start)
        inside = [e for e in rows if start <= e.at < end]
        return Statement(opening, opening + sum(e.delta for e in inside), inside)

    def summary(self, user: User, account: str) -> dict[str, int]:
        """Money in, money out and entry count. Cached until the next movement."""
        require(can_read(user, account))
        if account not in self._summary:
            deltas = [e.delta for e in self._ledger.store.entries(account)]
            self._summary[account] = {
                "in": sum(d for d in deltas if d > 0),
                "out": -sum(d for d in deltas if d < 0),
                "count": len(deltas),
            }
        return dict(self._summary[account])
