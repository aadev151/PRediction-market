"""Holds reserve part of a balance until they are captured, released or expire."""

from __future__ import annotations

from dataclasses import dataclass

from ledger.store import LedgerError, NotFound


@dataclass
class Hold:
    id: int
    account: str
    amount: int
    expires_at: float
    open: bool = True

    def active(self, now: float) -> bool:
        return self.open and now < self.expires_at


class Holds:
    def __init__(self) -> None:
        self._holds: dict[int, Hold] = {}

    def add(self, account: str, amount: int, expires_at: float) -> Hold:
        hold = Hold(len(self._holds) + 1, account, amount, expires_at)
        self._holds[hold.id] = hold
        return hold

    def held(self, account: str, now: float) -> int:
        return sum(h.amount for h in self._holds.values() if h.account == account and h.active(now))

    def close(self, hold_id: int, now: float) -> Hold:
        """Close an active hold and return it. Closing twice, or after expiry, is an error."""
        hold = self._holds.get(hold_id)
        if hold is None:
            raise NotFound(f"hold {hold_id}")
        if not hold.active(now):
            raise LedgerError(f"hold {hold_id} is not active")
        hold.open = False
        return hold
