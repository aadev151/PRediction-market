"""FIXTURE hidden tests for the ledger target, written from docs/SPEC.md. Public on purpose."""

from decimal import Decimal

import pytest
from ledger.access import Forbidden, User
from ledger.money import convert, parse_amount, split
from ledger.reports import Reports
from ledger.service import Conflict, Ledger
from ledger.store import InsufficientFunds, LedgerError

ANN = User("ann", frozenset({"a"}))
BOB = User("bob", frozenset({"b"}))
AUD = User("aud", frozenset({"a"}), auditor=True)
OUT = User("out", frozenset({"a"}), suspended=True)


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def ledger(clock):
    led = Ledger(clock)
    for name in ("a", "b", "c"):
        led.store.open(name)
    led.deposit("a", 10_000)
    return led


def total(led):
    return sum(led.store.balance(x) for x in ("a", "b", "c", "external", "fees"))


@pytest.mark.parametrize(
    ("text", "cents"), [("12.34", 1234), ("5", 500), ("0.5", 50), ("0.05", 5), (" 7.10 ", 710)]
)
def test_parse(text, cents):
    assert parse_amount(text) == cents


@pytest.mark.parametrize("text", ["-1", "1.234", "", "abc", "1.", ".5", "1,5", "1e3"])
def test_parse_rejects(text):
    with pytest.raises(ValueError):
        parse_amount(text)


@pytest.mark.parametrize(
    ("amount", "weights"),
    [(100, [1, 1, 1]), (5, [3, 3, 3, 3]), (0, [1, 2]), (7, [0, 1]), (101, [50, 30, 20])],
)
def test_split_adds_up(amount, weights):
    parts = split(amount, weights)
    assert sum(parts) == amount and len(parts) == len(weights)
    assert all(abs(p - amount * w / sum(weights)) < 1 for p, w in zip(parts, weights, strict=True))


def test_split_rejects():
    for bad in ((-1, [1]), (1, [0, 0]), (1, [2, -1])):
        with pytest.raises(ValueError):
            split(*bad)


def test_convert_half_even():
    assert [convert(a, Decimal("0.01")) for a in (50, 150, 250, 251)] == [0, 2, 2, 3]
    assert convert(3, Decimal("0.5")) == 2


def test_fee(ledger):
    assert [ledger.fee_for(a) for a in (1, 50, 150, 250, 350, 1000)] == [1, 1, 2, 2, 4, 10]
    t = ledger.transfer(ANN, "a", "b", 1_000)
    assert t.fee == 10
    assert (ledger.store.balance("a"), ledger.store.balance("b"), ledger.store.balance("fees")) == (
        8_990,
        1_000,
        10,
    )
    assert total(ledger) == 0


def test_exact_balance_can_be_spent(ledger):
    ledger.deposit("a", 100)
    ledger.transfer(ANN, "a", "b", 10_000)
    assert ledger.store.balance("a") == 0


def test_fee_counts_against_available(ledger):
    with pytest.raises(InsufficientFunds):
        ledger.transfer(ANN, "a", "b", 10_000)
    assert ledger.store.balance("a") == 10_000 and total(ledger) == 0


def test_failed_transfer_leaves_no_trace(ledger):
    seen = []
    ledger.bus.subscribe(seen.append)
    for target, amount in (("b", 99_999), ("nope", 10), ("a", 10), ("b", 0), ("b", -5)):
        with pytest.raises((LedgerError, ValueError)):
            ledger.transfer(ANN, "a", target, amount, key="k")
    assert seen == [] and ledger.store.balance("a") == 10_000 and ledger.store.balance("fees") == 0
    assert len(ledger.store.entries("a")) == 1
    assert ledger.transfer(ANN, "a", "b", 10, key="k").amount == 10  # a failed key can be retried


def test_idempotency(ledger):
    seen = []
    ledger.bus.subscribe(seen.append)
    first = ledger.transfer(ANN, "a", "b", 6_000, key="k")
    again = ledger.transfer(ANN, "a", "b", 6_000, key="k")  # would not be affordable a second time
    assert again.ref == first.ref and ledger.store.balance("b") == 6_000 and len(seen) == 1
    for target, amount in (("b", 6_001), ("c", 6_000)):
        with pytest.raises(Conflict):
            ledger.transfer(ANN, "a", target, amount, key="k")
    ledger.deposit("b", 10_000)
    with pytest.raises(Conflict):
        ledger.transfer(BOB, "b", "a", 6_000, key="k")
    assert ledger.transfer(ANN, "a", "b", 1).ref != ledger.transfer(ANN, "a", "b", 1).ref


def test_partial_refunds(ledger):
    t = ledger.transfer(ANN, "a", "b", 1_000)
    ledger.deposit("b", 5_000)
    ledger.refund(t.ref, 600)
    with pytest.raises(ValueError):
        ledger.refund(t.ref, 401)
    ledger.refund(t.ref, 400)
    with pytest.raises(ValueError):
        ledger.refund(t.ref, 1)
    assert (ledger.store.balance("a"), ledger.store.balance("fees")) == (9_990, 10)


def test_failed_refund_can_be_retried(ledger):
    t = ledger.transfer(ANN, "a", "b", 1_000)
    ledger.transfer(BOB, "b", "c", 900)
    with pytest.raises(InsufficientFunds):
        ledger.refund(t.ref, 1_000)
    ledger.deposit("b", 5_000)
    ledger.refund(t.ref, 1_000)
    assert total(ledger) == 0


def test_refund_respects_holds(ledger):
    t = ledger.transfer(ANN, "a", "b", 1_000)
    ledger.place_hold(BOB, "b", 800, 60)
    with pytest.raises(InsufficientFunds):
        ledger.refund(t.ref, 500)


def test_holds_block_spending_until_expiry(ledger, clock):
    ledger.place_hold(ANN, "a", 9_000, ttl_s=60)
    with pytest.raises(InsufficientFunds):
        ledger.transfer(ANN, "a", "b", 1_000)
    with pytest.raises(InsufficientFunds):
        ledger.place_hold(ANN, "a", 1_001, 60)
    clock.t = 59.9
    assert ledger.available("a") == 1_000
    clock.t = 60
    assert ledger.available("a") == 10_000
    ledger.transfer(ANN, "a", "b", 5_000)


def test_expired_hold_cannot_be_captured(ledger, clock):
    hold = ledger.place_hold(ANN, "a", 500, ttl_s=60)
    clock.t = 60
    for call in (lambda: ledger.capture(hold.id, "b", 500), lambda: ledger.release(hold.id)):
        with pytest.raises(LedgerError):
            call()
    assert ledger.store.balance("b") == 0


def test_capture(ledger):
    hold = ledger.place_hold(ANN, "a", 500, 60)
    for amount in (501, 0, -1):
        with pytest.raises(ValueError):
            ledger.capture(hold.id, "b", amount)
    with pytest.raises(LedgerError):
        ledger.capture(hold.id, "nope", 100)
    assert ledger.available("a") == 9_500
    ledger.capture(hold.id, "b", 200)
    assert ledger.available("a") == 9_800 and ledger.store.balance("b") == 200
    for call in (lambda: ledger.capture(hold.id, "b", 1), lambda: ledger.release(hold.id)):
        with pytest.raises(LedgerError):
            call()
    other = ledger.place_hold(ANN, "a", 500, 60)
    ledger.release(other.id)
    assert ledger.available("a") == 9_800 and other.id != hold.id
    assert ledger.place_hold(ANN, "a", 1, 60).id not in (hold.id, other.id)


@pytest.mark.parametrize("size", [1, 2, 3, 7, 200])
def test_paging_sees_everything_once(ledger, size):
    for i in range(6):
        ledger.transfer(ANN, "a", "b", 10 + i)
    reports, seen, cursor, first = Reports(ledger), [], None, True
    for _ in range(50):  # a cursor that never advances must fail, not hang
        if not first and cursor is None:
            break
        page = reports.page(ANN, "a", cursor, size)
        assert len(page.entries) <= size
        seen += page.entries
        cursor = page.next_cursor
        if first:
            ledger.transfer(ANN, "a", "b", 77)
        first = False
    want = [e.seq for e in ledger.store.entries("a")]
    got = [e.seq for e in seen]
    assert got == want[: len(got)] and len(got) >= 7
    if size < 7:
        assert got == want


def test_page_size_limits(ledger):
    for size in (0, 201):
        with pytest.raises(ValueError):
            Reports(ledger).page(ANN, "a", None, size)


def test_statements_chain(ledger, clock):
    for t in (10, 20, 30):
        clock.t = t
        ledger.transfer(ANN, "a", "b", 100)
    reports = Reports(ledger)
    one, two = reports.statement(ANN, "a", 0, 20), reports.statement(ANN, "a", 20, 40)
    assert (one.opening, one.closing) == (0, 9_899)
    assert (two.opening, two.closing) == (9_899, ledger.store.balance("a"))
    assert [e.at for e in one.entries] == [0, 10] and [e.at for e in two.entries] == [20, 30]


def test_summary_is_fresh_and_private(ledger):
    reports = Reports(ledger)
    got = reports.summary(ANN, "a")
    got["in"] = -1
    assert reports.summary(ANN, "a") == {"in": 10_000, "out": 0, "count": 1}
    t = ledger.transfer(ANN, "a", "b", 1_000)
    assert reports.summary(ANN, "a")["out"] == 1_010
    ledger.refund(t.ref, 100)
    assert reports.summary(ANN, "a")["in"] == 10_100
    hold = ledger.place_hold(ANN, "a", 50, 60)
    ledger.capture(hold.id, "b", 50)
    assert reports.summary(ANN, "a")["out"] == 1_060
    ledger.deposit("a", 5)
    assert reports.summary(ANN, "a")["count"] == 5


def test_access(ledger):
    reports = Reports(ledger)
    assert reports.summary(AUD, "b")["count"] == 0
    assert reports.page(AUD, "a").entries
    for user in (BOB, OUT):
        for call in (reports.page, reports.summary, lambda u, a: reports.statement(u, a, 0, 1)):
            with pytest.raises(Forbidden):
                call(user, "a")
    for user in (AUD, BOB, OUT):
        with pytest.raises(Forbidden):
            ledger.transfer(user, "a", "b", 10)
        with pytest.raises(Forbidden):
            ledger.place_hold(user, "a", 10, 60)
    with pytest.raises(Forbidden):
        reports.summary(User("x", auditor=True, suspended=True), "a")


def test_replay_needs_access_too(ledger):
    ledger.transfer(ANN, "a", "b", 10, key="k")
    with pytest.raises(Forbidden):
        ledger.transfer(User("ann", frozenset({"a"}), suspended=True), "a", "b", 10, key="k")


def test_subscribers(ledger):
    seen = []

    def boom(_):
        raise RuntimeError("down")

    ledger.bus.subscribe(boom)
    ledger.bus.subscribe(lambda m: seen.append((m.kind, m.amount, ledger.store.balance("b"))))
    t = ledger.transfer(ANN, "a", "b", 100)
    ledger.refund(t.ref, 40)
    assert seen == [("transfer", 100, 100), ("refund", 40, 60)]


def test_unbalanced_and_unknown_posts(ledger):
    for moves in ([("a", 1)], [("a", -1), ("nope", 1)]):
        with pytest.raises(LedgerError):
            ledger.store.post(0, "x", moves)
    assert ledger.store.balance("a") == 10_000 and len(ledger.store.entries("a")) == 1
