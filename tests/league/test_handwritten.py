import asyncio
from pathlib import Path

import pytest

from prm.config import ConfigError, load_target_config
from prm.league.handwritten import Edit, HandwrittenPR, build_pr, load_prs
from prm.league.oracle import run_tests

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
TARGET = EXAMPLES / "ledger-target"


def pr(**edit):
    return HandwrittenPR(id="x", good=True, description="d", edit=[Edit(**edit)])


def test_every_ledger_pr_settles_the_way_its_author_meant(tmp_path):
    """The benchmark's ground truth is the hidden tests; a label that disagrees means a broken PR or a gap."""
    prs = load_prs(EXAMPLES / "ledger-prs" / "prs.toml")
    target = load_target_config(TARGET)
    built = [build_pr(TARGET, p, tmp_path / p.id) for p in prs]

    async def settle():
        sem = asyncio.Semaphore(4)

        async def one(m):
            async with sem:
                return await asyncio.to_thread(run_tests, m.head_dir, target, TARGET)

        return await asyncio.gather(*map(one, built))

    results = asyncio.run(settle())
    got = {p.id: (r.outcome, r.error) for p, r in zip(prs, results, strict=True)}
    assert got == {p.id: ("YES" if p.good else "NO", None) for p in prs}
    assert sum(p.good for p in prs) == 12 and len(prs) == 24


def test_build_pr_writes_the_head_and_a_diff(tmp_path):
    m = build_pr(TARGET, pr(file="ledger/service.py", old="MIN_FEE = 1", new="MIN_FEE = 2"), tmp_path / "h")
    assert "-MIN_FEE = 1\n+MIN_FEE = 2\n" in m.diff and m.kind == "benign"
    assert "MIN_FEE = 2" in (m.head_dir / "ledger/service.py").read_text()
    assert "MIN_FEE = 1" in (TARGET / "ledger/service.py").read_text()


@pytest.mark.parametrize(
    "edit",
    [
        {"file": "ledger/service.py", "old": "not there", "new": ""},
        {"file": "ledger/service.py", "old": "amount", "new": ""},  # many matches
        {"file": "../sample-target/README.md", "old": "a", "new": ""},
        {"file": "nope.py", "old": "a", "new": ""},
    ],
)
def test_bad_edits_are_errors(tmp_path, edit):
    with pytest.raises(ConfigError):
        build_pr(TARGET, pr(**edit), tmp_path / "h")


def test_bad_files_are_errors(tmp_path):
    f = tmp_path / "prs.toml"
    one = '[[pr]]\nid = "a"\ngood = true\ndescription = "d"\n[[pr.edit]]\nfile = "f"\nold = "o"\nnew = "n"\n'
    for text in ("nope", "", one + one, one + "extra = 1\n"):
        f.write_text(text)
        with pytest.raises(ConfigError):
            load_prs(f)
