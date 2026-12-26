"""Trader death and succession (PLAN §6.16). Pure bookkeeping inside the engine's settlement transaction.

A trader dies when its **equity** falls below ``retire_below``: bankroll plus what it still has staked in open
markets. Post-merge settlement takes days, so a busy trader can have a small bankroll without having lost
anything; that is not broke.

Its successor keeps the role (so the evidence stays diverse) and changes how it thinks: the next prompt variant,
a track record and optionally the next model. The track record is **numbers only**, computed here from settled
markets. An LLM never writes another trader's prompt, and no rationale is passed on: rationales are written while
reading untrusted PRs, and a planted sentence must not outlive its PR inside a trader's system prompt.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from prm.config import ServerConfig, TraderSpec
from prm.models import Belief, Event, Market, Position, Trader
from prm.types import ALL_ROLES, TERMINAL_STATES, TraderRole

# Thinking styles in prompts/variants/. They work on top of any role prompt.
VARIANTS = ("trace", "falsify", "base_rate")
BIAS = 0.10  # mean belief minus observed rate beyond which the track record names the bias


def lineage(t: Trader) -> str:
    return t.lineage or t.name


def generation(t: Trader) -> int:
    return t.generation or 1


def spec_for(root: TraderSpec, t: Trader) -> TraderSpec:
    """The roster entry for the living member of a lineage. The config still owns role and instructions, and
    the first generation is exactly the config entry (a model changed in the config applies at once)."""
    if generation(t) == 1:
        return root
    return root.model_copy(
        update={
            "name": t.name,
            "model": t.model or root.model,
            "variant": t.variant or "",
            "track_record": t.track_record or "",
        }
    )


def pick_variant(role: TraderRole, gen: int) -> str:
    """Variant for generation ``gen`` (2, 3, ...). Roles start at different variants, so a bad week that
    kills several traders doesn't give all the successors the same style."""
    return VARIANTS[(ALL_ROLES.index(role) + gen - 2) % len(VARIANTS)]


def next_model(ladder: list[str], current: str) -> str:
    """The rung after ``current``; the first rung if it isn't on the ladder; the top rung stays."""
    if not ladder:
        return current
    if current not in ladder:
        return ladder[0]
    return ladder[min(ladder.index(current) + 1, len(ladder) - 1)]


def equity(s: Session, t: Trader) -> float:
    staked = s.scalar(
        select(func.coalesce(func.sum(Position.spent), 0.0))
        .join(Market, Market.id == Position.market_id)
        .where(Position.trader_id == t.id, Market.state.not_in([x.value for x in TERMINAL_STATES]))
    )
    return t.bankroll + float(staked or 0.0)


def track_record(s: Session, t: Trader) -> str:
    """How the trader's last belief in each paid market compares with the outcome, in plain words."""
    rows = s.execute(
        select(Belief.market_id, Belief.p_yes, Market.outcome)
        .join(Market, Market.id == Belief.market_id)
        .where(Belief.trader_id == t.id, Belief.p_yes.is_not(None), Market.resolution == "paid")
        .order_by(Belief.market_id, Belief.escalation)
    )
    last = {mid: (p, outcome) for mid, p, outcome in rows}  # the latest escalation wins
    held = [p for p, o in last.values() if o == "YES"]
    failed = [p for p, o in last.values() if o == "NO"]
    if not last:
        return ""
    lines = [
        "You replace a trader in this role that lost its money. Its record, computed by the factory from "
        f"{len(last)} merged PRs with a known outcome:"
    ]
    if held:
        lines.append(f"- {len(held)} held up. Its average probability for them was {_mean(held):.2f}.")
    if failed:
        lines.append(f"- {len(failed)} failed. Its average probability for them was {_mean(failed):.2f}.")
    gap = _mean(held + failed) - len(held) / len(last)
    if gap > BIAS:
        lines.append(
            "It was too optimistic: it approved changes without finding the case that broke them. Before you "
            "go above 0.8, name to yourself the riskiest input or caller and check it."
        )
    elif gap < -BIAS:
        lines.append(
            "It was too pessimistic: it bet against changes that were fine. Go below 0.4 only if you can name "
            "a concrete input or caller that breaks."
        )
    else:
        lines.append(
            "On average it was not biased, but it did not tell good changes from bad ones. Commit to a number "
            "far from the middle only when you have traced the reason."
        )
    return "\n".join(lines)


def _mean(xs: list[float]) -> float:
    return sum(xs) / len(xs)


def retire_broke(s: Session, m: Market, cfg: ServerConfig, now: datetime) -> list[str]:
    """After ``m`` paid out: retire every agent that traded in it and is broke, and spawn successors. Returns
    the names retired. Runs in the settlement transaction, so a repeated settle can't kill anyone twice."""
    ev = cfg.evolution
    roots = {t.name: t for t in cfg.traders}
    retired: list[str] = []
    traders = s.scalars(
        select(Trader)
        .join(Position, Position.trader_id == Trader.id)
        .where(Position.market_id == m.id, Trader.kind == "agent", Trader.retired_at.is_(None))
        .order_by(Trader.id)
    ).all()
    for t in traders:
        root = roots.get(lineage(t))
        worth = equity(s, t)
        if root is None or worth >= ev.retire_below:
            continue
        gen = generation(t)
        if gen >= ev.max_generations:
            living = {
                lineage(x)
                for x in s.scalars(
                    select(Trader).where(
                        Trader.repo_id == t.repo_id, Trader.kind == "agent", Trader.retired_at.is_(None)
                    )
                )
            } & set(roots)
            if len(living) - 1 <= cfg.market.min_traders:  # a market needs min_traders, plus one spare
                continue
            t.retired_at = now
            detail = f"retired {t.name} (equity {worth:.2f}): last generation, no successor"
        else:
            t.retired_at = now
            child = Trader(
                repo_id=t.repo_id, name=f"{root.name}.g{gen + 1}", kind="agent",
                model=next_model(ev.model_ladder, t.model or root.model), bankroll=cfg.market.start_bankroll,
                lineage=root.name, generation=gen + 1, variant=pick_variant(root.role, gen + 1),
                track_record=track_record(s, t), parent_id=t.id, created_at=now,
            )  # fmt: skip
            s.add(child)
            detail = (
                f"retired {t.name} (equity {worth:.2f}) -> spawned {child.name} "
                f"(variant {child.variant}, model {child.model})"
            )
        s.flush()
        s.add(Event(market_id=m.id, from_state=m.state, to_state=m.state, actor="engine", detail=detail,
                    created_at=now))  # fmt: skip
        retired.append(t.name)
    return retired
