"""
Meta-test: retired Design A terms and renamed identifiers stay gone.

R12 [audit-searchability]: a retired name that survives in code or docs sends
grep-based audits (and readers) to concepts that no longer exist.

Registry: _RETIRED. Each entry is one test case. An entry whose cleanup is still
in progress has its pending flag set and runs as xfail(strict=True): removing its
last occurrence makes the case XPASS, which fails the run - then drop the pending
flag from the entry so the term stays enforced.

Worklist (every remaining occurrence, with its replacement):
    pytest tests/meta/test_retired_terms.py --runxfail

Opt-out: a line containing "retired-term-ok:" followed by a reason is skipped.

CHANGELOG.md is read above its newest released heading only (changelog.py): a
released entry may name what was renamed since.

standalone/prosedag_cli.py is excluded (generated - regenerate it instead).
"""

from __future__ import annotations

import functools
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from changelog import current_text  # noqa: E402

_REPO_ROOT = Path(__file__).resolve().parents[2]
_THIS_FILE = Path(__file__).resolve()
_OPT_OUT = "retired-term-ok:"

# (root relative to repo, glob patterns)
_SCAN_ROOTS: list[tuple[str, tuple[str, ...]]] = [
    ("prosedag", ("**/*.py", "**/*.json")),
    ("tests", ("**/*.py", "**/*.md")),
    ("scripts", ("build_amalgam.py",)),
    ("docs", ("**/*.md",)),
    ("skills", ("**/*.md",)),
    (".", ("README.md", "AGENTS.md", "CONTRIBUTING.md", "CHANGELOG.md")),
    ("samples", ("**/*.md", "**/*.json")),
]
_EXCLUDED_PARTS = frozenset({"__pycache__", ".venv", ".pytest_cache"})


@dataclass(frozen=True)
class RetiredTerm:
    slug: str
    pattern: str
    replacement: str
    pending: bool = False


_RETIRED: list[RetiredTerm] = [
    RetiredTerm(
        "production-dag-class",
        r"\bProductionDAG\b",
        "Graph (engine class, decided 2026-10-18)",
    ),
    RetiredTerm(
        "content-node-set",
        r"\b_content\b",
        "_declared",
    ),
    RetiredTerm(
        "heading-node-model",
        r"\b[Hh]eading nodes?\b|\b[Ss]tructural nodes?\b",
        "delete: Design A heading-node model (Design B has no heading nodes)",
    ),
    RetiredTerm(
        "heading-node-ids",
        r"\bhN-LN\b|\bh[1-6]-L\d+-",
        "delete: Design A heading IDs",
    ),
    RetiredTerm(
        "old-project-name",
        r"\bdocDAG\b",
        "proseDAG",
    ),
    RetiredTerm(
        "design-a-mention",
        r"\bDesign A\b",
        "delete: migration is finished",
    ),
    RetiredTerm(
        "fmt-command",
        r"prosedag fmt\b|\"fmt\"|\bfmt_source\b|\btest_fmt",
        "delete: fmt command was removed",
    ),
    RetiredTerm(
        "legacy-config-keys",
        r"\b(?:qualified_)?node_types\b|\bcontainment_mapping\b",
        "S11 [config-contract] keys: types / qualifiers / containment_defaults",
    ),
    RetiredTerm(
        "lint-subparser-abbrev",
        r"\blnt\b",
        "lint_parser",
    ),
    RetiredTerm(
        "spec-candidate-path",
        r"syntax_design_candidate",
        "canonical spec path",
    ),
    RetiredTerm(
        "config-name-hyphen",
        r"graph-config\.json",
        "graph_config.json (config file name, decided 2026-10-18)",
    ),
    RetiredTerm(
        "config-name-syntax",
        r"syntax_config\.json",
        "graph_config.json (config file name, decided 2026-10-18)",
    ),
]


def _scan_files() -> list[Path]:
    files: set[Path] = set()
    for root, globs in _SCAN_ROOTS:
        base = _REPO_ROOT / root
        for pattern in globs:
            for p in base.glob(pattern):
                if p.is_file() and not any(part in _EXCLUDED_PARTS for part in p.parts):
                    files.add(p.resolve())
    files.discard(_THIS_FILE)
    return sorted(files)


@functools.cache
def _read_lines(fpath: Path) -> tuple[str, ...]:
    return tuple(current_text(fpath).splitlines())


def _display(fpath: Path) -> str:
    return (
        str(fpath.relative_to(_REPO_ROOT))
        if fpath.is_relative_to(_REPO_ROOT)
        else fpath.name
    )


def _find_hits(regex: re.Pattern[str], files: list[Path]) -> list[str]:
    hits: list[str] = []
    for fpath in files:
        rel = _display(fpath)
        for lineno, line in enumerate(_read_lines(fpath), 1):
            if _OPT_OUT in line:
                continue
            if regex.search(line):
                hits.append(f"{rel}:{lineno}: {line.strip()}")
    return hits


# ---------------------------------------------------------------------------
# Guards
# ---------------------------------------------------------------------------


def test_discovery_is_non_empty() -> None:
    files = _scan_files()
    assert len(files) >= 40, f"Expected at least 40 files to scan, found {len(files)}"
    assert _REPO_ROOT / "skills" / "prosedag" / "SKILL.md" in files
    for name in ("AGENTS.md", "CONTRIBUTING.md", "CHANGELOG.md"):
        assert _REPO_ROOT / name in files, f"{name} is not scanned"


def test_registry_slugs_unique() -> None:
    slugs = [t.slug for t in _RETIRED]
    assert len(slugs) == len(set(slugs)), f"Duplicate slugs in _RETIRED: {slugs}"


def _term(slug: str) -> RetiredTerm:
    return next(t for t in _RETIRED if t.slug == slug)


def test_retired_terms_canary(tmp_path: Path) -> None:
    sample = tmp_path / "sample.md"
    sample.write_text(
        "The ProductionDAG keeps dag._content in sync.\n"  # line 1: both hit
        "Quoted on purpose. retired-term-ok: history (ProductionDAG)\n"  # line 2: opt-out
        "GraphProductionDAGs and read_content are other names.\n",  # line 3: no hit
        encoding="utf-8",
    )
    class_hits = _find_hits(re.compile(_term("production-dag-class").pattern), [sample])
    content_hits = _find_hits(re.compile(_term("content-node-set").pattern), [sample])
    assert [h.split(":")[1] for h in class_hits] == ["1"]
    assert [h.split(":")[1] for h in content_hits] == ["1"]


def test_canary_changelog_terms_are_read_above_its_releases_only(tmp_path: Path) -> None:
    doc = tmp_path / "CHANGELOG.md"
    doc.write_text(
        "## Unreleased\n\nProductionDAG\n\n## 0.1.0 - 2026-12-23\n\nProductionDAG\n",
        encoding="utf-8",
    )
    hits = _find_hits(re.compile(_term("production-dag-class").pattern), [doc])
    assert [h.split(":")[1] for h in hits] == ["3"]


# ---------------------------------------------------------------------------
# One case per retired term
# ---------------------------------------------------------------------------


def _cases() -> list[object]:
    return [
        pytest.param(
            term,
            id=term.slug,
            marks=(
                [pytest.mark.xfail(strict=True, reason="cleanup pending")]
                if term.pending
                else []
            ),
        )
        for term in _RETIRED
    ]


@pytest.mark.parametrize("term", _cases())
def test_retired_term_absent(term: RetiredTerm) -> None:
    hits = _find_hits(re.compile(term.pattern), _scan_files())
    if hits:
        pytest.fail(
            f"{len(hits)} occurrence(s) of retired term '{term.slug}' "
            f"(replace with: {term.replacement}):\n  " + "\n  ".join(hits)
        )
