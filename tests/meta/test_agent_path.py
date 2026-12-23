"""
The skill and the agent guide: one path through the tools, and a fix for every code.

- The table "Diagnostic Fixes" of the skill has one row for each code that the
  specification lists as emitted (S21 [diagnostic-reporting]), and no other.
- The skill and docs/agentic_use.md give the same steps with these commands.
- Those commands, read from each document, run on a small workspace, and an
  edit made by mistake shows under the key that the document names.
- The last step names every list of `diff --json`, and no key that is not there.
"""

from __future__ import annotations

import json
import re
import shlex
import shutil
import sys
from collections import Counter
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_diagnostic_code_parity import _spec_rows  # noqa: E402
from test_spec_conformance import RUNNERS  # noqa: E402

_ROOT = Path(__file__).resolve().parents[2]
_SPEC = _ROOT / "docs" / "specification.md"
_TABLE = _ROOT / "skills" / "prosedag" / "references" / "annotation_protocol.md"

# document -> the heading of the section that holds the path
_PATHS = {
    "skills/prosedag/SKILL.md": "## Workflow: Reading and Changing a Workspace",
    "docs/agentic_use.md": "## One path through the tools",
}
# The steps in order, each with the commands that it runs, as written.
_STEPS = [
    ("Find", ['prosedag <target> search "<words>"']),
    ("Read", ["prosedag <target> show <id>"]),
    ("Trace", ["prosedag <target> ancestors <id>", "prosedag <target> descendants <id>"]),
    ("Copy", ["cp -r <target> <copy>"]),
    ("Edit", []),
    ("Check", ["prosedag <target> check --json", "prosedag <target> lint --strict-lint"]),
    ("Compare", ["prosedag diff <copy> <target> --json"]),
]
_STEP = re.compile(r"^(\d+)\. \*\*([^*]+)\.\*\* (.*)$", re.MULTILINE)
_COMMAND = re.compile(r"`((?:prosedag|cp) [^`]*)`")
_FIX_ROW = re.compile(r"^\| `([EWH]_[A-Z0-9_]+)` \|", re.MULTILINE)


# --- The table of fixes -----------------------------------------------------


def _section(text: str, heading: str) -> str:
    """The text under *heading*, up to the next heading of level 2."""
    _, found, rest = text.partition(f"\n{heading}\n")
    assert found, f"no section {heading!r}"
    return rest.split("\n## ", 1)[0]


def _emitted() -> set[str]:
    rows = _spec_rows(_SPEC.read_text(encoding="utf-8"))
    return {code for code, status in rows.items() if status == "emitted"}


def _table_problems(text: str, emitted: set[str]) -> tuple[set[str], set[str], set[str]]:
    """(codes with no row, rows for no emitted code, codes with two rows or more)."""
    rows = Counter(_FIX_ROW.findall(_section(text, "## Diagnostic Fixes")))
    return (
        emitted - set(rows),
        set(rows) - emitted,
        {code for code, count in rows.items() if count > 1},
    )


def test_fix_table_has_one_row_for_each_emitted_code() -> None:
    emitted = _emitted()
    assert len(emitted) >= 30, f"only {len(emitted)} emitted codes found"
    missing, extra, double = _table_problems(_TABLE.read_text(encoding="utf-8"), emitted)
    assert not missing, f"codes with no row: {sorted(missing)}"
    assert not extra, f"rows for codes the tool does not emit: {sorted(extra)}"
    assert not double, f"codes with more than one row: {sorted(double)}"


def test_both_documents_point_to_the_fix_table() -> None:
    skill = (_ROOT / "skills/prosedag/SKILL.md").read_text(encoding="utf-8")
    guide = (_ROOT / "docs/agentic_use.md").read_text(encoding="utf-8")
    assert "`references/annotation_protocol.md`" in _section(
        skill, _PATHS["skills/prosedag/SKILL.md"]
    )
    assert "(../skills/prosedag/references/annotation_protocol.md#diagnostic-fixes)" in _section(
        guide, _PATHS["docs/agentic_use.md"]
    )


def test_canary_fix_table_reports_a_missing_an_extra_and_a_double_row() -> None:
    text = _TABLE.read_text(encoding="utf-8")
    emitted = _emitted()
    row = next(line for line in text.splitlines() if line.startswith("| `E_CYCLE` |"))
    reserved = "| `E_UNRESOLVED_TARGET` | m | r |"
    assert _table_problems(text.replace(row + "\n", ""), emitted) == ({"E_CYCLE"}, set(), set())
    assert _table_problems(text.replace(row, f"{row}\n{reserved}"), emitted) == (
        set(),
        {"E_UNRESOLVED_TARGET"},
        set(),
    )
    assert _table_problems(text.replace(row, f"{row}\n{row}"), emitted) == (
        set(),
        set(),
        {"E_CYCLE"},
    )


# --- The path ---------------------------------------------------------------


def _steps(text: str, heading: str) -> list[tuple[str, list[str], str]]:
    """(name, commands, text) of each numbered step of the section, in order."""
    found = _STEP.findall(_section(text, heading))
    assert [int(number) for number, _, _ in found] == list(range(1, len(found) + 1))
    return [(name, _COMMAND.findall(body), body) for _, name, body in found]


def _document_steps(document: str) -> list[tuple[str, list[str], str]]:
    return _steps((_ROOT / document).read_text(encoding="utf-8"), _PATHS[document])


def _subcommand(command: str) -> str:
    """'cp', 'diff' of `prosedag diff <old> <new>`, else the word after the target."""
    words = shlex.split(command)
    if words[0] == "cp" or words[1] == "diff":
        return words[0] if words[0] == "cp" else words[1]
    return words[2]


@pytest.mark.parametrize("document", sorted(_PATHS))
def test_path_has_the_steps_and_commands_in_order(document: str) -> None:
    assert [(name, commands) for name, commands, _ in _document_steps(document)] == _STEPS


# --- Running the path -------------------------------------------------------

_WORKSPACE = {
    "a.md": (
        "**Requirement (Session Length):** Sessions end after one hour.\n\n"
        "**Decision (Session Store):** Keep sessions in memory "
        "[-> @requirement:session-length (satisfies)].\n\n"
        "> [meta: owner] team-a\n"
    ),
    "b.md": (
        "**Claim (Restart Cost):** Restarts are rare "
        "[-> @decision:session-store (supports)].\n"
    ),
}
_DECISION = "@decision:session-store"
_VALUES = {
    "<target>": "docs",
    "<copy>": "before",
    "<words>": "memory",
    "<id>": _DECISION,
}


def _run(command: str, runner: str, cwd: Path) -> tuple[int, str]:
    """Run one command of a document, with its placeholders filled in."""
    argv = [_VALUES.get(word, word) for word in shlex.split(command)]
    assert not any(word.startswith("<") for word in argv), f"unknown placeholder: {command}"
    if argv[0] == "cp":
        assert argv == ["cp", "-r", "docs", "before"], command
        shutil.copytree(cwd / "docs", cwd / "before")
        return 0, ""
    assert argv[0] == "prosedag", command
    run = RUNNERS[runner](argv[1:], cwd)
    return run.code, run.out


def _walk(
    steps: list[tuple[str, list[str], str]], runner: str, cwd: Path, edit: tuple[str, str, str]
) -> dict[str, tuple[int, str]]:
    """Run the steps on the workspace, with *edit* (file, old, new) as the edit step.
    Returns the exit code and output of each command by its name. The commands
    before the edit must succeed."""
    (cwd / "docs").mkdir()
    for name, text in _WORKSPACE.items():
        (cwd / "docs" / name).write_text(text, encoding="utf-8")
    results: dict[str, tuple[int, str]] = {}
    edited = False
    for name, commands, _ in steps:
        if name == "Edit":
            file, old, new = edit
            path = cwd / "docs" / file
            text = path.read_text(encoding="utf-8")
            assert old in text
            path.write_text(text.replace(old, new), encoding="utf-8")
            edited = True
        for command in commands:
            key = _subcommand(command)
            code, out = results[key] = _run(command, runner, cwd)
            if not edited:
                assert code == 0, f"{command}: exit {code}\n{out}"
    return results


_NO_EDIT = ("a.md", "memory", "memory")


@pytest.mark.parametrize("runner", sorted(RUNNERS))
@pytest.mark.parametrize("document", sorted(_PATHS))
def test_the_commands_of_the_path_run(document: str, runner: str, tmp_path: Path) -> None:
    results = _walk(_document_steps(document), runner, tmp_path, _NO_EDIT)
    assert _DECISION in results["search"][1]
    assert "Keep sessions in memory" in results["show"][1]
    assert "@claim:restart-cost" in results["ancestors"][1]
    assert "@requirement:session-length" in results["descendants"][1]
    assert results["check"][0] == 0, results["check"][1]
    assert results["lint"][0] == 0, results["lint"][1]
    assert results["diff"][0] == 0, results["diff"][1]
    assert json.loads(results["diff"][1])["changed"] is False


# (edit, exit code of check, keys of diff --json that show it)
_MISTAKES = {
    "a cited node renamed": (
        ("a.md", "(Session Store)", "(Session Cache)"),
        1,
        ["nodes_removed", "cited_by"],
    ),
    "words changed, edges not": (
        ("a.md", "in memory", "on disk"),
        0,
        ["text_changed_edges_not"],
    ),
    "an edge removed": (
        ("a.md", " [-> @requirement:session-length (satisfies)]", ""),
        1,
        ["edges_removed", "detached"],
    ),
    "a metadata value changed": (("a.md", "team-a", "team-b"), 0, ["nodes_changed"]),
}
# The keys of diff --json that hold no change, or only how much was not compared.
_NOT_LISTS_OF_CHANGES = {"old", "new", "changed", "text_not_compared"}


def _keys(value: object) -> set[str]:
    """Every key of every object in *value*."""
    if isinstance(value, dict):
        return set(value).union(*map(_keys, value.values()))
    if isinstance(value, list):
        return set().union(*map(_keys, value))
    return set()


@pytest.mark.parametrize("mistake", sorted(_MISTAKES))
@pytest.mark.parametrize("document", sorted(_PATHS))
def test_a_mistake_shows_where_the_path_says(
    document: str, mistake: str, tmp_path: Path
) -> None:
    edit, check_code, keys = _MISTAKES[mistake]
    steps = _document_steps(document)
    texts = {name: body for name, _, body in steps}
    results = _walk(steps, "package", tmp_path, edit)

    code, out = results["check"]
    assert code == check_code, out
    for finding in json.loads(out)["findings"]:
        assert finding["file"] and finding["line"]
    assert "`file`" in texts["Check"] and "`line`" in texts["Check"]

    code, out = results["diff"]
    assert code == 0, out
    report = json.loads(out)
    for key in keys:
        assert f"`{key}`" in texts["Compare"], f"{document} does not name {key}"
        if key == "cited_by":
            cited_by = report["nodes_removed"][0]["cited_by"]
            assert [c["id"] for c in cited_by] == ["@claim:restart-cost"]
        else:
            assert report[key], f"{key} is empty: {report}"
    if keys == ["nodes_changed"]:
        others = set(report) - _NOT_LISTS_OF_CHANGES - {"nodes_changed", "dependents"}
        assert not [key for key in others if report[key]], report


@pytest.mark.parametrize("document", sorted(_PATHS))
def test_the_compare_step_names_the_keys_of_the_report(document: str, tmp_path: Path) -> None:
    steps = _document_steps(document)
    text = {name: body for name, _, body in steps}["Compare"]
    lists: set[str] = set()
    keys: set[str] = set()
    for number, (edit, _, _) in enumerate(_MISTAKES.values()):
        cwd = tmp_path / str(number)
        cwd.mkdir()
        report = json.loads(_walk(steps, "package", cwd, edit)["diff"][1])
        lists |= set(report)
        keys |= _keys(report)
    named = set(re.findall(r"`([a-z_]+)`", text)) - {"show"}
    assert not named - keys, f"no such key: {sorted(named - keys)}"
    missing = lists - _NOT_LISTS_OF_CHANGES - named
    assert not missing, f"lists that the step does not name: {sorted(missing)}"
