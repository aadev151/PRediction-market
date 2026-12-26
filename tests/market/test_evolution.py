"""Trader death and succession (PLAN §6.16)."""

import pytest
from sqlalchemy import select

from prm.config import ConfigError, ServerConfig, TraderSpec, parse_server_config
from prm.market import evolution
from prm.models import Event, Market, Position, Trader
from tests.market.test_engine import NO, YES, Stub, bankrolls, beliefs, bundle, make, market, run

LADDER = ["claude-haiku-5-5", "claude-sonnet-5-5"]


def cfg(**ev) -> ServerConfig:
    return ServerConfig.model_validate({"evolution": {"enabled": True, **ev}})


class ByRole(Stub):
    """Successors answer like their role (``security.g2`` as ``security``)."""

    async def get_belief(self, spec, bundle, escalation=None):
        self.specs = getattr(self, "specs", []) + [spec]
        return await super().get_belief(spec.model_copy(update={"name": spec.role}), bundle, escalation)


async def settle(engine, pr, result):
    mid = await run(engine, bundle(pr=pr, sha=f"s{pr}"))
    engine.close(mid)
    engine.gate(mid, None)
    engine.settle(mid, result)
    return mid


def traders(engine) -> dict[str, Trader]:
    with engine._sf() as s:
        return {t.name: t for t in s.scalars(select(Trader).order_by(Trader.id))}


def set_bankroll(engine, **amounts):
    with engine._sf.begin() as s:
        for t in s.scalars(select(Trader)):
            t.bankroll = amounts.get(t.name, t.bankroll)


def bulls():
    return ByRole(dict.fromkeys(("diff_reader", "coverage", "security", "skeptic"), 0.97))


async def test_a_broke_trader_dies_and_its_successor_takes_the_role():
    engine = make(bulls(), cfg=cfg(model_ladder=LADDER))
    engine.ensure_repo("acme/widgets")
    set_bankroll(engine, skeptic=19.0)
    mid = await settle(engine, 1, NO)

    t = traders(engine)
    assert t["skeptic"].retired_at is not None and t["skeptic"].bankroll < 20
    child = t["skeptic.g2"]
    assert min(bankrolls(engine).values()) < 100 and max(bankrolls(engine).values()) <= 100
    assert engine.status_description(mid).endswith("settled YES · market wrong")


async def test_release_refunds_an_unmerged_gated_market_once():
    engine = make(beliefs(0.1, 0.1, 0.1, 0.1))
    mid = await run(engine)
    assert engine.release(mid, "PR closed") is False  # still trading
    engine.close(mid)
    text = engine.gate(mid, None).description
    assert min(bankrolls(engine).values()) < 100
    assert engine.release(mid, "PR closed") is True and engine.release(mid, "again") is False
    assert bankrolls(engine) == pytest.approx(dict.fromkeys(bankrolls(engine), 100.0))
    m = market(engine, mid)
    assert (m.state, m.resolution, m.gate_description) == ("VOID", "refunded", text)


async def test_release_never_touches_a_merged_market():
    engine = make(bulls())
    mid = await run(engine)
    engine.close(mid)
    engine.gate(mid, None)
    with engine._sf.begin() as s:
        s.get(Market, mid).merge_sha = "c" * 40
    assert engine.release(mid, "x") is False


def test_variants_exist_and_rotate():
    from prm.traders.context import load_prompt

    assert all(load_prompt(f"variants/{v}") for v in evolution.VARIANTS)
    seen = [evolution.pick_variant("security", g) for g in range(2, 2 + len(evolution.VARIANTS))]
    assert sorted(seen) == sorted(evolution.VARIANTS)
    assert evolution.pick_variant("security", 2) != evolution.pick_variant("skeptic", 2)


@pytest.mark.parametrize(
    ("current", "want"), [("a", "b"), ("b", "c"), ("c", "c"), ("elsewhere", "a")]
)  # fmt: skip
def test_model_ladder(current, want):
    assert evolution.next_model(["a", "b", "c"], current) == want
    assert evolution.next_model([], current) == current


def test_first_generation_is_the_config_entry():
    root = TraderSpec(name="security", model="new-model", instructions="x")
    assert evolution.spec_for(root, Trader(name="security", model="old-model")) is root


@pytest.mark.parametrize("toml", ['model_ladder = ["unpriced"]', "enabled = true\nretire_below = 100.0"])
def test_unsafe_evolution_config_is_rejected(toml):
    with pytest.raises(ConfigError):
        parse_server_config(f"[evolution]\n{toml}\n")


async def test_small_turns_make_the_price_independent_of_trade_order():
    """Same beliefs, different shuffle: the verdict should not depend on who happens to trade last."""

    async def spread(**market_cfg):
        prices = []
        for seed in range(12):
            c = ServerConfig.model_validate({"market": market_cfg})
            engine = make(beliefs(0.95, 0.9, 0.4, 0.3), seed=seed, cfg=c)
            mid = await run(engine)
            with engine._sf() as s:
                spent = list(s.scalars(select(Position.spent)))
            assert max(spent) <= 25 + 1e-9  # the cumulative cap still holds
            prices.append(engine.close(mid))
        return max(prices) - min(prices)

    lumpy = await spread(max_escalations=0)
    smooth = await spread(max_escalations=0, turn_fraction=0.25, rounds=12)
    assert smooth < lumpy / 2
