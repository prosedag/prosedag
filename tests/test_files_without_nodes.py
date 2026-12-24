"""check names the files that declare no node (issue 241)."""

from __future__ import annotations

import itertools
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from _cli_helpers import (
    ROOT,
    _run_amalgam,
    _run_amalgam_inproc,
    _run_package,
    _run_package_inproc,
)

_HEAD = "Files without nodes: [INFO] "
_PLAIN = "# Gate\n\nThe gate opens only with a badge.\n"
_EMPTY = ""


def _annotated(n: int) -> str:
    return (
        f"**Claim (A{n}):** x [-> @claim:b{n} (supports)].\n\n**Claim (B{n}):** y.\n"
    )


def _write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def _run(tmp_path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return _run_package_inproc(*args, cwd=tmp_path)


def _listed(tmp_path: Path, *args: str) -> list[str]:
    return json.loads(_run(tmp_path, *args, "--json").stdout)["files_without_nodes"]


def _block(out: str) -> list[str]:
    """The lines of the list in check's text, its head included."""
    lines = out.splitlines()
    start = next((i for i, line in enumerate(lines) if line.startswith(_HEAD)), None)
    if start is None:
        return []
    end = start + 1
    while end < len(lines) and lines[end].startswith("  "):
        end += 1
    return lines[start:end]


_KINDS = ("annotated", "plain", "empty")
_UNANNOTATED = {"plain": _PLAIN, "empty": _EMPTY}


@pytest.mark.parametrize(
    "kinds",
    list(itertools.combinations_with_replacement(_KINDS, 3)),
    ids="-".join,
)
def test_every_mix_of_files(tmp_path: Path, kinds: tuple[str, ...]) -> None:
    files = {
        f"ws/f{i}.md": _UNANNOTATED.get(kind, _annotated(i))
        for i, kind in enumerate(kinds)
    }
    _write(tmp_path, files)
    without = [f"ws/f{i}.md" for i, kind in enumerate(kinds) if kind != "annotated"]
    text = _run(tmp_path, "ws", "check")
    run = _run(tmp_path, "ws", "check", "--json")
    report = json.loads(run.stdout)

    assert report["files_without_nodes"] == without
    assert report["findings"] == []
    assert (text.returncode, run.returncode) == (0, 0)
    expected = [f"{_HEAD}{len(without)}", *(f"  {p}" for p in without)] if without else []
    assert _block(text.stdout) == expected
    if without:  # right after the Citations line
        lines = text.stdout.splitlines()
        assert lines[lines.index(expected[0]) - 1].startswith("Citations:")
    assert ("no nodes found" in text.stderr) == (len(without) == len(kinds))


@pytest.mark.parametrize("count", [10, 11, 12])
def test_long_list_is_cut_in_text_only(tmp_path: Path, count: int) -> None:
    names = [f"ws/p{i:02}.md" for i in range(count)]
    _write(tmp_path, {**dict.fromkeys(names, _PLAIN), "ws/a.md": _annotated(0)})
    more = [f"  ... and {count - 10} more (--json lists all)"] if count > 10 else []

    assert _block(_run(tmp_path, "ws", "check").stdout) == [
        f"{_HEAD}{count}",
        *(f"  {p}" for p in names[:10]),
        *more,
    ]
    assert _listed(tmp_path, "ws", "check") == names


@pytest.mark.parametrize(
    "files, target, listed",
    [
        ({"ws/a/n.md": _PLAIN, "ws/b/n.md": _PLAIN}, "ws", ["ws/a/n.md", "ws/b/n.md"]),
        (
            {"ws/a.md": _PLAIN, "ws/a-b.md": _PLAIN, "ws/a/x.md": _PLAIN},
            "ws",
            ["ws/a-b.md", "ws/a.md", "ws/a/x.md"],
        ),
        ({"ws/only.md": _PLAIN}, "ws", ["ws/only.md"]),
        ({"ws/only.md": _PLAIN}, "./ws/", ["ws/only.md"]),
    ],
    ids=["same-name", "sorted-as-text", "one-file-folder", "typed-with-dot"],
)
def test_folder_paths(
    tmp_path: Path, files: dict[str, str], target: str, listed: list[str]
) -> None:
    _write(tmp_path, files)
    assert _listed(tmp_path, target, "check") == listed
    assert _block(_run(tmp_path, target, "check").stdout)[1:] == [f"  {p}" for p in listed]


def test_path_is_spelled_as_file_of_a_finding(tmp_path: Path) -> None:
    lone = "**Claim (Lone):** nothing joins it.\n"
    _write(tmp_path, {"ws/sub/lone.md": lone, "ws/sub/plain.md": _PLAIN})
    report = json.loads(_run(tmp_path, "./ws", "check", "--json").stdout)
    assert report["findings"][0]["file"] == "ws/sub/lone.md"
    assert report["files_without_nodes"] == ["ws/sub/plain.md"]


@pytest.mark.parametrize(
    "text, listed", [(_PLAIN, ["./d.md"]), (_EMPTY, ["./d.md"]), (_annotated(0), [])]
)
def test_single_document_has_no_new_line(
    tmp_path: Path, text: str, listed: list[str]
) -> None:
    _write(tmp_path, {"d.md": text})
    run = _run(tmp_path, "./d.md", "check")
    assert _HEAD not in run.stdout
    assert ("no nodes found" in run.stderr) == bool(listed)
    assert _listed(tmp_path, "./d.md", "check") == listed


@pytest.mark.skipif(os.name != "posix", reason="Windows forbids a line break in a name")
def test_odd_path_stays_one_line(tmp_path: Path) -> None:
    name = "ws/a b'\"\nc\u2028d.md"
    _write(tmp_path, {name: _PLAIN, "ws/a.md": _annotated(0)})
    assert _block(_run(tmp_path, "ws", "check").stdout) == [
        f"{_HEAD}1",
        "  ws/a b'\"&#10;c&#8232;d.md",
    ]
    assert _listed(tmp_path, "ws", "check") == [name]


# Fills nodes and edges only, or attrs that name another file.
_PARSER = """\
from pathlib import Path

from prosedag.ir import GraphIR, NodeAttr


def parse(doc_path, config=None):
    ids = Path(doc_path).read_text(encoding="utf-8").split()
    ir = GraphIR(set(ids), [(a, b, "next") for a, b in zip(ids, ids[1:])])
    if Path("wrong").exists():
        for nid in ids:
            ir.attrs[nid] = NodeAttr(type="T", topic=nid, source_file="ws/b.md")
    return ir
"""


@pytest.mark.parametrize("wrong_source_file", [False, True], ids=["no-attrs", "wrong-file"])
def test_custom_parser(tmp_path: Path, wrong_source_file: bool) -> None:
    _write(tmp_path, {"lean_parser.py": _PARSER, "ws/a.md": "x y", "ws/b.md": ""})
    if wrong_source_file:
        _write(tmp_path, {"wrong": ""})
    env = {"PYTHONPATH": os.pathsep.join([str(tmp_path), str(ROOT)])}
    for runner in (_run_package_inproc, _run_amalgam_inproc):
        sys.path.insert(0, str(tmp_path))
        try:
            run = runner(
                "--parser", "lean_parser", "ws", "check", "--json", cwd=tmp_path, env=env
            )
        finally:
            sys.path.remove(str(tmp_path))
            sys.modules.pop("lean_parser", None)
        assert json.loads(run.stdout)["files_without_nodes"] == ["ws/b.md"]


def test_sarif_has_nothing_of_it(tmp_path: Path) -> None:
    _write(tmp_path, {"ws/a.md": _annotated(0), "ws/plain.md": _PLAIN})
    run = _run(tmp_path, "ws", "check", "--format", "sarif")
    assert run.returncode == 0
    assert json.loads(run.stdout)["runs"][0]["results"] == []
    assert "plain.md" not in run.stdout


def test_it_comes_before_every_other_list(tmp_path: Path) -> None:
    _write(tmp_path, {"ws/a.md": _annotated(0), "ws/b.md": "See [-> @claim:a0 (supports)].\n"})
    lines = _run(tmp_path, "ws", "check").stdout.splitlines()
    heads = [line.split(":")[0] for line in lines if not line.startswith(("  ", "==="))]
    assert heads[2:5] == ["Citations", "Files without nodes", "Orphan edges"]


def test_it_does_not_change_a_failing_exit_code(tmp_path: Path) -> None:
    _write(tmp_path, {"ws/a.md": "**Claim (Lone):** x.\n", "ws/plain.md": _PLAIN})
    run = _run(tmp_path, "ws", "check")
    assert run.returncode == 1
    assert _block(run.stdout) == [f"{_HEAD}1", "  ws/plain.md"]


@pytest.mark.parametrize("flags", [[], ["--json"]], ids=["text", "json"])
def test_script_and_hash_seeds_agree(tmp_path: Path, flags: list[str]) -> None:
    names = [f"ws/{name}.md" for name in ("zeta", "Alpha", "mid/beta", "gamma")]
    _write(tmp_path, {**dict.fromkeys(names, _PLAIN), "ws/a.md": _annotated(0)})
    env = {"PYTHONPATH": str(ROOT)}
    outputs = {_run(tmp_path, "ws", "check", *flags).stdout}
    for runner, seed in itertools.product((_run_package, _run_amalgam), ("0", "1", "2")):
        run = runner("ws", "check", *flags, cwd=tmp_path, env={**env, "PYTHONHASHSEED": seed})
        outputs.add(run.stdout)
    (out,) = outputs
    assert "ws/mid/beta.md" in out
