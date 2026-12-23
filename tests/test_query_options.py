"""ancestors and descendants with --depth, --relation and --json, and Graph.reach."""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest
from _cli_helpers import (
    _run_amalgam,
    _run_amalgam_inproc,
    _run_package,
    _run_package_inproc,
)

from prosedag.engine import Graph

_Run = Callable[..., subprocess.CompletedProcess[str]]

_RUNNERS = pytest.mark.parametrize(
    "run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"]
)

# D is reached from A in one 'depends_on' step and in two 'supports' steps; A and
# E lie on a cycle; @NOPE is not declared.
_DOC = """\
# Doc

**Claim (A) [@A]:** a. [-> @B (supports)] [-> @D (depends_on)] [-> @NOPE (supports)]

**Claim (B) [@B]:** b. [-> @D (supports)]

**Claim (D) [@D]:** d. [-> @E (supports)]

**Claim (E) [@E]:** e. [-> @A (supports)]
"""


def _write(tmp_path: Path, text: str = _DOC, name: str = "doc.md") -> str:
    (tmp_path / name).write_text(text, encoding="utf-8")
    return name


def _json(run: _Run, tmp_path: Path, *args: str) -> dict:
    result = run(*args, "--json", cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def _short(result: dict) -> list[tuple[str, int, str, str, str]]:
    return [
        (n["id"], n["distance"], n["via"]["source"], n["via"]["target"], n["via"]["relation"])
        for n in result["nodes"]
    ]


def test_reach_takes_the_smallest_edge_of_a_shortest_path() -> None:
    """via is the smallest (source, target, relation), whatever the insertion order."""
    edges = [("s", "b", "z"), ("s", "a", "r"), ("b", "t", "a"), ("a", "t", "z"),
             ("a", "t", "m")]
    for order in (edges, edges[::-1]):
        graph = Graph()
        for edge in order:
            graph.add_edge(*edge)
        found = graph.reach("s", upstream=False)
        assert [(r.node_id, r.distance, r.via) for r in found] == [
            ("a", 1, ("s", "a", "r")),
            ("b", 1, ("s", "b", "z")),
            ("t", 2, ("a", "t", "m")),
        ]


def test_reach_on_a_long_chain_needs_no_recursion() -> None:
    graph = Graph()
    for i in range(20_000):
        graph.add_edge(f"n{i}", f"n{i + 1}", "next")
    assert len(graph.reach("n0", upstream=False)) == 20_000
    assert graph.reach("n20000", upstream=True, depth=3)[-1].node_id == "n19997"


@_RUNNERS
def test_json_shape_and_order(run: _Run, tmp_path: Path) -> None:
    result = _json(run, tmp_path, _write(tmp_path), "descendants", "@A")
    assert list(result) == ["node", "direction", "depth", "relations", "total", "nodes"]
    assert [result[k] for k in list(result)[:5]] == [
        "@claim:a", "descendants", None, None, 4,
    ]
    assert _short(result) == [
        ("@NOPE", 1, "@claim:a", "@NOPE", "supports"),
        ("@claim:b", 1, "@claim:a", "@claim:b", "supports"),
        ("@claim:d", 1, "@claim:a", "@claim:d", "depends_on"),
        ("@claim:e", 2, "@claim:d", "@claim:e", "supports"),
    ]
    nope, b = result["nodes"][:2]
    assert [nope[k] for k in ("type", "topic", "file", "line")] == [None] * 4
    assert b == {
        "id": "@claim:b", "type": "Claim", "topic": "B", "file": "doc.md", "line": 5,
        "distance": 1,
        "via": {"source": "@claim:a", "target": "@claim:b", "relation": "supports"},
    }


@_RUNNERS
def test_ancestors_keep_the_direction_of_via(run: _Run, tmp_path: Path) -> None:
    result = _json(run, tmp_path, _write(tmp_path), "ancestors", "doc.md#@claim:d")
    assert (result["node"], result["direction"]) == ("@claim:d", "ancestors")
    assert _short(result) == [
        ("@claim:a", 1, "@claim:a", "@claim:d", "depends_on"),
        ("@claim:b", 1, "@claim:b", "@claim:d", "supports"),
        ("@claim:e", 2, "@claim:e", "@claim:a", "supports"),
    ]


@_RUNNERS
@pytest.mark.parametrize(
    ("options", "expected"),
    [
        (["--depth", "1"], [("@NOPE", 1), ("@claim:b", 1), ("@claim:d", 1)]),
        (
            ["--relation", "supports"],
            [("@NOPE", 1), ("@claim:b", 1), ("@claim:d", 2), ("@claim:e", 3)],
        ),
        # The depth counts only the steps that pass the filter.
        (["--relation", "supports", "--depth", "1"], [("@NOPE", 1), ("@claim:b", 1)]),
        (["--relation", "depends_on"], [("@claim:d", 1)]),
        (
            ["--relation", "depends_on", "--relation", "supports", "--depth", "2"],
            [("@NOPE", 1), ("@claim:b", 1), ("@claim:d", 1), ("@claim:e", 2)],
        ),
    ],
    ids=["depth", "relation", "both", "one-relation", "two-relations"],
)
def test_depth_and_relation(
    run: _Run, tmp_path: Path, options: list[str], expected: list[tuple[str, int]]
) -> None:
    name = _write(tmp_path)
    result = _json(run, tmp_path, name, "descendants", "@A", *options)
    assert [(n["id"], n["distance"]) for n in result["nodes"]] == expected
    assert result["total"] == len(expected)
    text = run(name, "descendants", "@A", *options, cwd=tmp_path)
    assert text.stdout == f"Descendants of @A: {sorted(i for i, _ in expected)}\n"


@_RUNNERS
def test_filter_and_depth_are_echoed(run: _Run, tmp_path: Path) -> None:
    result = _json(
        run, tmp_path, _write(tmp_path), "descendants", "@A", "--depth", "7",
        "--relation", "supports", "--relation", "depends_on", "--relation", "supports",
    )
    assert (result["depth"], result["relations"]) == (7, ["depends_on", "supports"])


@_RUNNERS
def test_the_start_node_of_a_cycle(run: _Run, tmp_path: Path) -> None:
    """Without options the list is as before and holds the start node on a cycle;
    with an option it does not."""
    name = _write(tmp_path)
    plain = run(name, "descendants", "@A", cwd=tmp_path)
    assert plain.stdout == (
        "Descendants of @A: ['@NOPE', '@claim:a', '@claim:b', '@claim:d', '@claim:e']\n"
    )
    for options in (["--depth", "99"], ["--relation", "supports"], ["--json"]):
        result = run(name, "descendants", "@A", *options, cwd=tmp_path)
        assert result.returncode == 0, result.stderr
        assert "'@claim:a'" not in result.stdout and '"id": "@claim:a"' not in result.stdout


@_RUNNERS
def test_an_empty_result(run: _Run, tmp_path: Path) -> None:
    name = _write(tmp_path, "**Claim (Alone):** a.\n")
    result = _json(run, tmp_path, name, "ancestors", "@claim:alone")
    assert (result["total"], result["nodes"]) == (0, [])
    text = run(name, "ancestors", "@claim:alone", "--depth", "1", cwd=tmp_path)
    assert text.stdout == "Ancestors of @claim:alone: none\n"
    error = run(name, "ancestors", "@claim:alone", "--relation", "x", cwd=tmp_path)
    assert error.stderr == "Error: no edge has the relation 'x' (relations in the graph: none)\n"


@_RUNNERS
@pytest.mark.parametrize("command", ["ancestors", "descendants"])
def test_an_unknown_relation_is_an_error(run: _Run, tmp_path: Path, command: str) -> None:
    result = run(
        _write(tmp_path), command, "@A", "--relation", "supports", "--relation", "no\nsuch",
        "--json", cwd=tmp_path,
    )
    assert (result.returncode, result.stdout) == (1, "")
    assert result.stderr == (
        "Error: no edge has the relation 'no&#10;such' "
        "(relations in the graph: depends_on, supports)\n"
    )


@_RUNNERS
@pytest.mark.parametrize("value", ["0", "-1", "two", "1.5"])
def test_a_depth_below_one_is_a_usage_error(run: _Run, tmp_path: Path, value: str) -> None:
    result = run(_write(tmp_path), "ancestors", "@A", f"--depth={value}", cwd=tmp_path)
    assert (result.returncode, result.stdout) == (2, "")
    assert "--depth" in result.stderr


@_RUNNERS
def test_a_workspace_gives_each_file_and_root_source(run: _Run, tmp_path: Path) -> None:
    (tmp_path / "ws").mkdir()
    _write(tmp_path / "ws", "**Claim (One):** a.\n", "a.md")
    _write(
        tmp_path / "ws",
        "> [edge: supports] -> a.md#@claim:one\n\n# T\n\n"
        "**Claim (Two):** b. [-> @claim:one (supports)]\n",
        "b.md",
    )
    result = _json(run, tmp_path, "ws", "ancestors", "@claim:one")
    two, root = result["nodes"]  # sorted by ID
    assert (root["id"], root["type"], root["file"]) == ("ws/b.md:root", None, None)
    assert (two["id"], two["file"], two["line"]) == ("@claim:two", "ws/b.md", 5)


_PLUGIN = """\
from pathlib import Path

from prosedag.ir import GraphIR, NodeAttr

def parse(path, config=None):
    ir = GraphIR(nodes={"a", "b", "c"}, edges=[("a", "b", 1), ("b", "c", None)])
    ir.attrs = {"b": NodeAttr(type=7, source_file=Path("x.md"), line=True)}
    return ir
"""


def test_a_parser_with_other_values(tmp_path: Path) -> None:
    (tmp_path / "plug.py").write_text(_PLUGIN, encoding="utf-8")
    name = _write(tmp_path)
    args = (name, "--parser", "plug", "descendants", "a")
    env = {"PYTHONPATH": os.pathsep.join([str(Path(__file__).parents[1]), str(tmp_path)])}
    result = _run_package(*args, "--json", cwd=tmp_path, env=env)
    assert result.returncode == 0, result.stderr
    nodes = json.loads(result.stdout)["nodes"]
    assert [(n["id"], n["type"], n["file"], n["line"], n["via"]["relation"]) for n in nodes] == [
        ("b", "7", "x.md", None, "1"), ("c", None, None, None, "None"),
    ]
    filtered = _run_package(*args, "--relation", "1", cwd=tmp_path, env=env)
    assert filtered.stdout == "Descendants of a: ['b']\n", filtered.stderr


@pytest.mark.parametrize("run", [_run_package, _run_amalgam], ids=["package", "amalgam"])
def test_output_does_not_depend_on_the_hash_seed(run: _Run, tmp_path: Path) -> None:
    name = _write(tmp_path)
    outputs = {
        run(
            name, "descendants", "@A", "--relation", "supports", "--relation", "depends_on",
            "--json", cwd=tmp_path, env={"PYTHONHASHSEED": str(seed)},
        ).stdout
        for seed in range(5)
    }
    assert len(outputs) == 1
    assert json.loads(outputs.pop())["total"] == 4
