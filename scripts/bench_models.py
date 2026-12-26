#!/usr/bin/env python3
"""Ask real models for beliefs on a hand-written PR set, through the logged-in ``claude`` CLI (no API key).

    .venv/bin/python scripts/bench_models.py TARGET PRS.toml --out DIR \\
        --model claude-haiku-5-5 --roles integrator,edge_cases [--limit N]

Every trader gets exactly the prompts production builds (``build_context``) and answers in the same schema.
The CLI runs in an empty directory with no tools, settings or MCP servers, so a model can't look up the answer.
Beliefs go to ``DIR/beliefs.jsonl`` and are cached: a rerun only asks what is missing. Unlike the production call,
the CLI may let a model think before it answers. ``scripts/bench_report.py`` scores the result.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
import time
from pathlib import Path

from prm.config import ServerConfig, TraderSpec, load_target_config
from prm.league.handwritten import build_pr, load_prs
from prm.league.run import CachingProvider, _bundle
from prm.traders.base import abstain
from prm.traders.llm import Belief
from prm.traders.roster import EngineProvider
from prm.types import ALL_ROLES, BELIEF_MAX, BELIEF_MIN, BeliefResult

TIMEOUT_S = 240


class ClaudeCLIProvider:
    """``prm.traders.base.BeliefProvider`` over ``claude -p``. Failures abstain, like the real provider."""

    def __init__(self, cwd: Path) -> None:
        self.cwd = cwd
        self.usd = 0.0

    async def belief(self, spec, ctx, bundle, escalation=None) -> BeliefResult:
        start = time.perf_counter()
        argv = [
            "claude", "-p", "--model", spec.model, "--tools", "", "--setting-sources", "", "--strict-mcp-config",
            "--no-session-persistence", "--output-format", "json", "--system-prompt", ctx.system_prompt,
            "--json-schema", json.dumps(Belief.model_json_schema()),
        ]  # fmt: skip
        proc = await asyncio.create_subprocess_exec(
            *argv, cwd=self.cwd, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )  # fmt: skip
        try:
            out, _ = await asyncio.wait_for(proc.communicate(ctx.user_prompt.encode()), TIMEOUT_S)
            row = json.loads(out)
            self.usd += row.get("total_cost_usd", 0.0)
            b = Belief.model_validate(row["structured_output"])
        except Exception as exc:
            if proc.returncode is None:
                proc.kill()
            return abstain(spec.name, spec.model, f"cli error: {type(exc).__name__}")
        u = row["usage"]
        tokens_in = sum(
            u.get(k, 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
        )
        return BeliefResult(
            spec.name, min(BELIEF_MAX, max(BELIEF_MIN, b.p_yes)), b.rationale[:600], b.key_risks[:3], spec.model,
            tokens_in, u["output_tokens"], int((time.perf_counter() - start) * 1000), row["total_cost_usd"], None,
        )  # fmt: skip


async def run(args: argparse.Namespace) -> int:
    target_dir = Path(args.target).resolve()
    target = load_target_config(target_dir)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    prs = load_prs(Path(args.prs))[: args.limit]
    roles = args.roles.split(",") if args.roles else ALL_ROLES
    specs = [TraderSpec(name=r, model=args.model, instructions=args.instructions) for r in roles]
    failed = 0
    with tempfile.TemporaryDirectory(prefix="prm-bench-") as tmp:
        (Path(tmp) / "empty").mkdir()
        cli = ClaudeCLIProvider(Path(tmp) / "empty")
        cache = CachingProvider(EngineProvider(cli), out / "beliefs.jsonl", "cli")
        bundles = [_bundle(build_pr(target_dir, p, Path(tmp) / p.id), target_dir, target) for p in prs]
        sem = asyncio.Semaphore(args.concurrency)

        async def one(spec, bundle) -> None:
            nonlocal failed
            async with sem:
                failed += (await cache.get_belief(spec, bundle)).p_yes is None

        await asyncio.gather(*(one(s, b) for b in bundles for s in specs))
        print(f"{args.model}: {cache.calls} calls, {failed} failed, ${cli.usd:.3f} at list price")
    return 1 if failed else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("target")
    ap.add_argument("prs")
    ap.add_argument("--out", required=True)
    ap.add_argument("--model", default=ServerConfig().traders[0].model)
    ap.add_argument("--roles", default="")
    ap.add_argument("--instructions", default="")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--concurrency", type=int, default=6)
    return asyncio.run(run(ap.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
