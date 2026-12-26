import pytest

from prm.analysis.callsites import changed_symbols, find_call_sites, read_changed_files
from prm.analysis.diffparse import parse_diff
from prm.config import ContextSection

DIFF = """\
diff --git a/app/store.py b/app/store.py
--- a/app/store.py
+++ b/app/store.py
@@ -1,5 +1,5 @@
 class Store:
     def fetch(self, key):
-        return self.rows[key]
+        return self.rows.get(key)
 
     def other(self):
"""
STORE = "class Store:\n    def fetch(self, key):\n        return self.rows.get(key)\n\n    def other(self):\n        pass\n"


@pytest.fixture
def head(tmp_path):
    root = tmp_path / "head"
    for rel, text in {
        "app/store.py": STORE,
        "app/api.py": "from app.store import Store\n\ndef show(s):\n    return s.fetch('a').title\n",
        "tests/test_store.py": "def test_x(s):\n    s.fetch('a')\n",
        "node_modules/x.js": "fetch('a')\n",
    }.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return root


def test_finds_the_caller_the_diff_does_not_show(head):
    files = parse_diff(DIFF)
    assert changed_symbols(files, head) == ["fetch"]
    sites = find_call_sites(files, head, ContextSection())
    assert "app/api.py:4" in sites and "s.fetch('a').title" in sites
    assert "test_store" not in sites and "node_modules" not in sites
    assert "app/store.py" not in sites  # the definition is not a use


def test_changed_files_are_shown_in_full_and_bounded(head):
    files = parse_diff(DIFF)
    assert "5     def other(self):" in read_changed_files(files, head, 10_000)
    assert read_changed_files(files, head, 20) == "=== app/store.py: omitted, too large ==="


def test_never_reads_outside_the_head_tree(head, tmp_path):
    (tmp_path / "secret.py").write_text("TOP_SECRET = 1\n")
    (head / "link.py").symlink_to(tmp_path / "secret.py")
    for path in ("link.py", "../secret.py"):
        files = parse_diff(DIFF.replace("app/store.py", path))
        assert "TOP_SECRET" not in read_changed_files(files, head, 10_000)
    assert "TOP_SECRET" not in find_call_sites(
        parse_diff(DIFF.replace("fetch", "TOP_SECRET")), head, ContextSection()
    )


def test_missing_tree_gives_no_evidence_instead_of_an_error(tmp_path):
    files = parse_diff(DIFF)
    assert read_changed_files(files, tmp_path / "nope", 100) == ""
    assert find_call_sites(files, tmp_path / "nope", ContextSection()) == ""
