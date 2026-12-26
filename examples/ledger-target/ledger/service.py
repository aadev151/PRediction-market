"""The operations clients call. Checks first, then one ``Store.post``, then bookkeeping and events."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal

from ledger import money
from ledger.access import User, can_spend, require
from ledger.events import Bus, Movement
from ledger.holds import Hold, Holds
from ledger.store import InsufficientFunds, LedgerError, NotFound, Store

FEE_RATE = Decimal("0.01")
MIN_FEE = 1


class Conflict(LedgerError):
    pass


@dataclass
class Transfer:
    ref: str
    source: str
    target: str
    amount: int
    fee: int
    refunded: int = 0


class Ledger:
    def __init__(self, clock: Callable[[], float]) -> None:
        self.store = Store()
        self.holds = Holds()
        self.bus = Bus()
        self._clock = clock
        self._transfers: dict[str, Transfer] = {}
        self._seen: dict[str, tuple[tuple, Transfer]] = {}
        self._n = 0

    def _ref(self, prefix: str) -> str:
        self._n += 1
        return f"{prefix}-{self._n}"

    def available(self, account: str) -> int:
        return self.store.balance(account) - self.holds.held(account, self._clock())

    def deposit(self, account: str, amount: int) -> None:
        if amount <= 0:
            raise ValueError("amount must be positive")
        ref = self._ref("dep")
        self.store.post(self._clock(), ref, [("external", -amount), (account, amount)])
        self.bus.publish(Movement(ref, "deposit", amount))

    def fee_for(self, amount: int) -> int:
        return max(MIN_FEE, money.convert(amount, FEE_RATE))

    def transfer(self, user: User, source: str, target: str, amount: int, key: str | None = None) -> Transfer:
        require(can_spend(user, source))
        params = (user.name, source, target, amount)
        if key is not None and key in self._seen:
            first, result = self._seen[key]
            if first != params:
                raise Conflict(f"key {key!r} was used with other parameters")
            return result
        if amount <= 0 or source == target:
            raise ValueError("need a positive amount and two different accounts")
        fee = self.fee_for(amount)
        if self.available(source) < amount + fee:
            raise InsufficientFunds(source)
        t = Transfer(self._ref("tr"), source, target, amount, fee)
        self.store.post(self._clock(), t.ref, [(source, -amount - fee), (target, amount), ("fees", fee)])
        self._transfers[t.ref] = t
        if key is not None:
            self._seen[key] = (params, t)
        self.bus.publish(Movement(t.ref, "transfer", amount))
        return t

    def refund(self, ref: str, amount: int) -> Transfer:
        """Give back up to what is left of a transfer, from the receiver to the sender."""
        t = self._transfers.get(ref)
        if t is None:
            raise NotFound(ref)
        if amount <= 0 or t.refunded + amount > t.amount:
            raise ValueError("refund exceeds the transfer")
        if self.available(t.target) < amount:
            raise InsufficientFunds(t.target)
        self.store.post(self._clock(), f"{ref}/refund", [(t.target, -amount), (t.source, amount)])
        t.refunded += amount
        self.bus.publish(Movement(ref, "refund", amount))
        return t

    def place_hold(self, user: User, account: str, amount: int, ttl_s: float) -> Hold:
        require(can_spend(user, account))
        if amount <= 0 or ttl_s <= 0:
            raise ValueError("amount and ttl must be positive")
        if self.available(account) < amount:
            raise InsufficientFunds(account)
        return self.holds.add(account, amount, self._clock() + ttl_s)

    def capture(self, hold_id: int, target: str, amount: int) -> None:
        """Pay ``amount`` out of a hold and release the rest. No fee."""
        self.store.balance(target)
        now = self._clock()
        hold = self.holds.close(hold_id, now)
        if not 0 < amount <= hold.amount:
            hold.open = True
            raise ValueError("capture must be between 1 and the held amount")
        ref = f"hold-{hold.id}"
        self.store.post(now, ref, [(hold.account, -amount), (target, amount)])
        self.bus.publish(Movement(ref, "capture", amount))

    def release(self, hold_id: int) -> None:
        self.holds.close(hold_id, self._clock())
