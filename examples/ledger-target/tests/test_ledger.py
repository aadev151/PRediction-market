"""The authors' own tests: the happy paths, on purpose. The hidden tests cover the rest of the spec."""

from ledger.access import User
from ledger.money import parse_amount, split
from ledger.reports import Reports
from ledger.service import Ledger

ANN = User("ann", frozenset({"a"}))


def make():
    ledger = Ledger(clock=lambda: 0.0)
    for name in ("a", "b"):
        ledger.store.open(name)
    ledger.deposit("a", 10_000)
    return ledger


def test_money():
    assert parse_amount("12.34") == 1234
    assert split(100, [1, 1]) == [50, 50]


def test_transfer_and_refund():
    ledger = make()
    t = ledger.transfer(ANN, "a", "b", 1_000)
    assert ledger.store.balance("a") == 8_990
    ledger.refund(t.ref, 1_000)
    assert ledger.store.balance("b") == 0


def test_hold_and_capture():
    ledger = make()
    hold = ledger.place_hold(ANN, "a", 500, ttl_s=60)
    assert ledger.available("a") == 9_500
    ledger.capture(hold.id, "b", 500)
    assert ledger.store.balance("b") == 500


def test_reports():
    ledger = make()
    reports = Reports(ledger)
    assert len(reports.page(ANN, "a").entries) == 1
    assert reports.statement(ANN, "a", 0, 10).closing == 10_000
    assert reports.summary(ANN, "a")["in"] == 10_000
