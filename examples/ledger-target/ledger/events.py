"""Publishes committed movements to subscribers."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Movement:
    ref: str
    kind: str
    amount: int


Subscriber = Callable[[Movement], None]


class Bus:
    def __init__(self) -> None:
        self._subscribers: list[Subscriber] = []

    def subscribe(self, fn: Subscriber) -> None:
        self._subscribers.append(fn)

    def publish(self, movement: Movement) -> None:
        for fn in list(self._subscribers):
            try:
                fn(movement)
            except Exception:
                log.exception("subscriber failed for %s", movement.ref)
