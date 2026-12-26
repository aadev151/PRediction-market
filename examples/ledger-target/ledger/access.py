"""Who may do what."""

from __future__ import annotations

from dataclasses import dataclass, field


class Forbidden(Exception):
    pass


@dataclass(frozen=True)
class User:
    name: str
    accounts: frozenset[str] = field(default_factory=frozenset)
    auditor: bool = False
    suspended: bool = False


def can_read(user: User, account: str) -> bool:
    return not user.suspended and (user.auditor or account in user.accounts)


def can_spend(user: User, account: str) -> bool:
    return not user.suspended and not user.auditor and account in user.accounts


def require(allowed: bool) -> None:
    if not allowed:
        raise Forbidden("not allowed")
