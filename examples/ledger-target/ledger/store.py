"""Accounts and the append-only journal."""

from __future__ import annotations

from dataclasses import dataclass


class LedgerError(Exception):
    pass


class NotFound(LedgerError):
    pass


class InsufficientFunds(LedgerError):
    pass


@dataclass(frozen=True)
class Entry:
    seq: int
    at: float
    account: str
    delta: int
    ref: str


class Store:
    """The journal is the truth; ``_totals`` is a running sum per account."""

    def __init__(self) -> None:
        self._journal: list[Entry] = []
        self._totals: dict[str, int] = {"external": 0, "fees": 0}

    def open(self, account: str) -> None:
        self._totals.setdefault(account, 0)

    def balance(self, account: str) -> int:
        if account not in self._totals:
            raise NotFound(account)
        return self._totals[account]

    def post(self, at: float, ref: str, moves: list[tuple[str, int]]) -> list[Entry]:
        """Append one balanced movement. All of it or nothing."""
        if sum(delta for _, delta in moves) != 0:
            raise LedgerError("unbalanced movement")
        for account, _ in moves:
            self.balance(account)
        entries = []
        for account, delta in moves:
            entry = Entry(len(self._journal) + 1, at, account, delta, ref)
            self._journal.append(entry)
            self._totals[account] += delta
            entries.append(entry)
        return entries

    def entries(self, account: str, after_seq: int = 0) -> list[Entry]:
        """This account's entries with ``seq > after_seq``, oldest first."""
        self.balance(account)
        return [e for e in self._journal if e.account == account and e.seq > after_seq]
