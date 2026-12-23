"""
Meta-test: no tracked file points into the folder that `.gitignore` keeps out of the repo.

R12 [audit-searchability]: a path into an ignored folder leads nowhere for anyone but
the person who has the folder, so the reader of a comment or a doc cannot follow it.

Scope: every file git tracks, except `.gitignore`, which names the folder to ignore it,
and this file. The test skips without git, as `_tracked_files` does.
"""

from __future__ import annotations

import sys
from collections.abc import Iterable
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_code_invariants import _tracked_files  # noqa: E402

_REPO_ROOT = Path(__file__).resolve().parents[2]
_IGNORED = "local_docs"
_EXEMPT = frozenset({_REPO_ROOT / ".gitignore", Path(__file__).resolve()})


def _scanned_files() -> list[Path]:
    return sorted(_tracked_files() - _EXEMPT)


def _references(paths: Iterable[Path]) -> list[str]:
    """`path:line` for every line that names the ignored folder."""
    return [
        f"{path}:{lineno}"
        for path in paths
        for lineno, line in enumerate(path.read_bytes().splitlines(), 1)
        if _IGNORED.encode() in line
    ]


def test_discovery_covers_every_kind_of_file() -> None:
    files = set(_scanned_files())
    for name in (
        "LICENSE",
        "pyproject.toml",
        "docs/specification.md",
        "scripts/conformance_reader.py",
        ".github/workflows/ci.yml",
        "tests/conformance/spec_examples.json",
        "tests/reference/corpus_slice.jsonl",
    ):
        assert _REPO_ROOT / name in files, f"{name} is not scanned"


def test_no_tracked_file_names_the_ignored_folder() -> None:
    found = _references(_scanned_files())
    assert not found, (
        f"these lines name {_IGNORED}/, which is not in the repo; say what the reader needs "
        "to know, or cite a tracked file:\n  " + "\n  ".join(found)
    )


@pytest.mark.parametrize("name", ["x.py", "x.md", "x.json", "x.toml", "x.yml", "x.jsonl", "x"])
def test_canary_a_planted_path_is_reported(name: str, tmp_path: Path) -> None:
    planted = tmp_path / name
    planted.write_bytes(b"\xff is not UTF-8\nsee " + _IGNORED.encode() + b"/notes.md\n")
    assert _references([planted]) == [f"{planted}:2"]
