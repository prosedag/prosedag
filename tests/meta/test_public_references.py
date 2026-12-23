"""
Meta-test: no tracked file points into the folder that `.gitignore` keeps out of the repo,
or cites an ID that no tracked file defines.

R12 [audit-searchability]: a path into an ignored folder leads nowhere for anyone but
the person who has the folder, so the reader of a comment or a doc cannot follow it.

R12 [audit-searchability]: an ID that no tracked file defines leads nowhere too; the text
says in words what such an ID would stand for. The guard reads the shapes of `_DEAD_ID`,
not every ID: rule IDs, decision keys and issue numbers pass.

Scope: every file git tracks, generated files included, except this file, and, for the
folder, `.gitignore`, which names the folder to ignore it. The tests skip without git, as
`_tracked_files` does.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterable
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_code_invariants import _tracked_files  # noqa: E402

_REPO_ROOT = Path(__file__).resolve().parents[2]
_IGNORED = "local_docs"
_EXEMPT = frozenset({_REPO_ROOT / ".gitignore", Path(__file__).resolve()})
_DEAD_ID = re.compile(
    rb"(?<![\w@-])(?:(?:RK|NM|CN|RC)-\d+|P\d{1,2}-\d+|M\d{2}|H\d{1,2}[a-z]|H(?:[7-9]|1\d)"
    rb"|H[1-6](?= item \d|\))|pass-?\d+)\b"
)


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


def _dead_ids(paths: Iterable[Path]) -> list[str]:
    """`path:line` for every line that holds an ID of the shapes of `_DEAD_ID`."""
    return [
        f"{path}:{lineno}"
        for path in paths
        for lineno, line in enumerate(path.read_bytes().splitlines(), 1)
        if _DEAD_ID.search(line)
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


def test_no_tracked_file_cites_an_undefined_id() -> None:
    # .gitignore too, which only the folder test leaves out.
    found = _dead_ids([*_scanned_files(), _REPO_ROOT / ".gitignore"])
    assert not found, (
        "these lines cite an ID that no tracked file defines; say in words what it stands "
        "for (R12 [audit-searchability]):\n  " + "\n  ".join(found)
    )


@pytest.mark.parametrize(
    "cited",
    [
        "RK-5",
        "NM-2",
        "CN-19",
        "RC-1",
        "P4-25",
        "P12-3",
        "M24",
        "H9c",
        "H14e",
        "H6",
        "H4 item 7",
        "H8",
        "H13",
        "pass-1",
        "pass10",
    ],
)
def test_canary_a_planted_id_is_reported(cited: str, tmp_path: Path) -> None:
    planted = tmp_path / "x.py"
    planted.write_bytes(b"\xff is not UTF-8\n# see (" + cited.encode() + b"): x\n")
    assert _dead_ids([planted]) == [f"{planted}:2"]


def test_canary_text_that_cites_no_id_passes(tmp_path: Path) -> None:
    planted = tmp_path / "x.md"
    planted.write_text(
        "UTF-8, S9 [supersession], <h1>, H_UNTYPED_ARROW, P2 [verdict-integrity], D1\n"
        "**Claim (A) [@P4-1]:** a [-> @D-1; f.md#@RK-5], an H2 heading, we pass 3 values\n",
        encoding="utf-8",
    )
    assert _dead_ids([planted]) == []
