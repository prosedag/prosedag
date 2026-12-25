"""The diff command: what changed in the graph between two versions."""

from __future__ import annotations

import json
import os
import random
import re
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from _cli_helpers import (
    _run_amalgam,
    _run_amalgam_inproc,
    _run_package,
    _run_package_inproc,
)

from prosedag.diff import GraphDiff, compare
from prosedag.engine import Graph
from prosedag.ir import GraphIR, NodeAttr, TextBlock
from prosedag.parsers.markdown_parser import _parse_text, load_config, node_lines

_Run = Callable[..., subprocess.CompletedProcess[str]]

_RUNNERS = pytest.mark.parametrize(
    "run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"]
)

_OLD = """\
# Doc

**Claim (A) [@A]:** a. [-> @B (supports)] [-> @D (depends_on)]

**Claim (B) [@B]:** b. [-> @D (supports)]

**Claim (D) [@D]:** d. [-> @E (supports)]

**Claim (E) [@E]:** e.
"""


def _write(root: Path, name: str, text: str) -> str:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return name


def _diff(
    tmp_path: Path, old: str, new: str, run: _Run = _run_package_inproc, *extra: str
) -> dict[str, Any]:
    _write(tmp_path, "old/d.md", old)
    _write(tmp_path, "new/d.md", new)
    result = run("diff", "old", "new", "--json", *extra, cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def _ids(nodes: list[dict[str, Any]]) -> list[str]:
    return [n["id"] for n in nodes]


def _edges(edges: list[dict[str, str]]) -> list[tuple[str, str, str]]:
    return [(e["source"], e["target"], e["relation"]) for e in edges]


_EMPTY = (
    "nodes_removed",
    "nodes_added",
    "nodes_renamed",
    "nodes_changed",
    "edges_added",
    "edges_removed",
    "edges_relation_changed",
    "dependents",
    "dependents_over_flow",
    "new_cycles",
    "detached",
    "text_changed_edges_not",
)


@pytest.mark.parametrize(
    "new",
    [
        _OLD,
        _OLD.replace("**Claim (A) [@A]:** a. ", "**Claim (A) [@A]:** a.\n"),
        _OLD.replace("# Doc\n", "# Doc\n\n\n\n\n"),
        # an island and a cycle of one version are no news in the other
        _OLD.replace("**Claim (E) [@E]:** e.", "**Claim (E) [@E]:**    e."),
    ],
    ids=["equal", "wrap", "moved", "spaces"],
)
@_RUNNERS
def test_no_changes(run: _Run, tmp_path: Path, new: str) -> None:
    report = _diff(tmp_path, _OLD, new, run)
    assert report["changed"] is False
    assert [report[key] for key in _EMPTY] == [[]] * len(_EMPTY)
    assert run("diff", "old", "new", cwd=tmp_path).stdout == "No changes.\n"


def test_spaces_in_a_topic_or_a_metadata_value_are_no_change(tmp_path: Path) -> None:
    old = "**Claim (Two Words) [@A]:** a. [-> @A2 (supports)]\n\n> [meta: note] one two\n"
    new = old.replace("Two Words", "Two  Words").replace("one two", "one   two")
    assert _diff(tmp_path, old, new)["changed"] is False


@pytest.mark.parametrize(
    "old_text, new_text, field, before, after",
    [
        ("Claim (B)", "Claim (Bee)", "topic", "B", "Bee"),
        ("**Claim (B)", "**Claim [Formal] (B)", "qualifier", None, "Formal"),
        ("(B) [@B]", "(B) [@B] [@B2]", "aliases", ["@B"], ["@B", "@B2"]),
        ("b. [-> @D (supports)]", "b. [-> @D (supports)]\n\n> [meta: status] rejected",
         "metadata", {}, {"status": "rejected"}),
    ],
    ids=["topic", "qualifier", "aliases", "metadata"],
)
def test_a_changed_field(
    tmp_path: Path, old_text: str, new_text: str, field: str, before: Any, after: Any
) -> None:
    report = _diff(tmp_path, _OLD, _OLD.replace(old_text, new_text))
    (node,) = report["nodes_changed"]
    assert node["changes"] == [{"field": field, "old": before, "new": after}]


def test_a_new_type_and_parent_are_changes(tmp_path: Path) -> None:
    old = "**Claim (P) [@P]:** p.\n\n- **Claim (C) [@C]:** c.\n"
    new = "**Claim (P) [@P]:** p.\n\n**Risk (C) [@C]:** c. [-> @P (threatens)]\n"
    report = _diff(tmp_path, old, new)
    (node,) = report["nodes_changed"]
    assert [c["field"] for c in node["changes"]] == ["type", "parent"]
    assert node["changes"][1] == {"field": "parent", "old": "@claim:p", "new": None}
    assert report["nodes_renamed"][0]["matched_by"] == "name"


def test_a_folder_compares_files_by_their_path_from_it(tmp_path: Path) -> None:
    one = "**Claim (A) [@A]:** a. [-> @B (supports)]\n"
    two = "**Claim (B) [@B]:** b.\n\n## Aside\n\nOutside [-> @A (supports)]\n"
    for name in ("old", "new"):
        _write(tmp_path, f"{name}/one.md", one)
        _write(tmp_path, f"{name}/sub/two.md", two)
    result = _run_package_inproc("diff", "old", "new", cwd=tmp_path)
    assert (result.returncode, result.stdout) == (0, "No changes.\n"), result.stderr
    (tmp_path / "new/sub/two.md").rename(tmp_path / "new/moved.md")
    report = json.loads(
        _run_package_inproc("diff", "old", "new", "--json", cwd=tmp_path).stdout
    )
    (node,) = report["nodes_changed"]
    assert node["changes"] == [{"field": "file", "old": "sub/two.md", "new": "moved.md"}]
    assert node["file"] == "new/moved.md"
    # the citation outside every node is named by the file it is in
    assert _edges(report["edges_removed"]) == [("sub/two.md:root", "@claim:a", "supports")]
    assert _edges(report["edges_added"]) == [("moved.md:root", "@claim:a", "supports")]


def test_two_files_with_other_names_are_one_document(tmp_path: Path) -> None:
    text = _OLD + "\nOutside [-> @A (supports)]\n"
    _write(tmp_path, "v1.md", text)
    _write(tmp_path, "v2.md", text)
    result = _run_package_inproc("diff", "v1.md", "v2.md", cwd=tmp_path)
    assert (result.returncode, result.stdout) == (0, "No changes.\n"), result.stderr


@pytest.mark.parametrize(
    "new_header, how",
    [
        ("**Claim (Bee) [@B]:**", "name"),  # a shared alias
        ("**Claim (Bee) [@claim:b]:**", "name"),  # the old ID kept as an alias
        ("**Claim (Bee):**", "edges"),  # the same type, parent and edges
    ],
    ids=["alias", "old-id", "edges"],
)
@_RUNNERS
def test_a_rename(run: _Run, tmp_path: Path, new_header: str, how: str) -> None:
    new = _OLD.replace("**Claim (B) [@B]:**", new_header)
    if how != "name" or "[@B]" not in new_header:  # the citation follows the rename
        new = new.replace("@B (", "@claim:bee (" if how == "edges" else "@claim:b (")
    report = _diff(tmp_path, _OLD, new, run)
    (pair,) = report["nodes_renamed"]
    assert (pair["old"]["id"], pair["new"]["id"], pair["matched_by"]) == (
        "@claim:b", "@claim:bee", how,
    )
    assert report["nodes_removed"] == report["nodes_added"] == []
    # the edges of a renamed node are neither added nor removed
    assert report["edges_added"] == report["edges_removed"] == []


@pytest.mark.parametrize(
    "old, new",
    [
        # two nodes would do on each side
        ("**Claim (H) [@H]:** h. [-> @claim:x (supports)] [-> @claim:y (supports)]\n\n"
         "**Claim (X):** x.\n\n**Claim (Y):** y.\n",
         "**Claim (H) [@H]:** h. [-> @claim:v (supports)] [-> @claim:w (supports)]\n\n"
         "**Claim (V):** v.\n\n**Claim (W):** w.\n"),
        # no edge: two nodes of one type prove nothing
        ("**Claim (X):** x.\n", "**Claim (Y):** y.\n"),
        # one alias on two new nodes
        ("**Claim (X) [@K]:** x.\n",
         "**Claim (V) [@K]:** v.\n\n**Claim (W) [@K]:** w.\n"),
        # another type, no common name
        ("**Claim (H) [@H]:** h. [-> @claim:x (supports)]\n\n**Claim (X):** x.\n",
         "**Claim (H) [@H]:** h. [-> @risk:x (supports)]\n\n**Risk (X):** x.\n"),
    ],
    ids=["two-alike", "no-edge", "shared-alias", "type"],
)
def test_no_rename_without_one_certain_pair(tmp_path: Path, old: str, new: str) -> None:
    report = _diff(tmp_path, old, new)
    assert report["nodes_renamed"] == []
    assert report["nodes_removed"] and report["nodes_added"]


def test_edges_added_removed_and_with_a_new_relation(tmp_path: Path) -> None:
    new = _OLD.replace("@B (supports)", "@B (refutes)").replace(
        "d. [-> @E (supports)]", "d."
    ).replace("e.", "e. [-> @B (supports)]")
    report = _diff(tmp_path, _OLD, new)
    assert _edges(report["edges_added"]) == [("@claim:e", "@claim:b", "supports")]
    assert _edges(report["edges_removed"]) == [("@claim:d", "@claim:e", "supports")]
    assert report["edges_relation_changed"] == [
        {"source": "@claim:a", "target": "@claim:b",
         "old_relation": "supports", "new_relation": "refutes", "target_found": True}
    ]


def _graph(nodes: str, edges: list[tuple[str, str, str]], **classes: str) -> GraphIR:
    return GraphIR(
        nodes=set(nodes.split()),
        edges=edges,
        attrs={n: NodeAttr(type="T") for n in nodes.split()},
        relation_classes=dict(classes),
    )


def _compare(old: GraphIR, new: GraphIR) -> GraphDiff:
    return compare(old, new, old_files={}, new_files={})


def test_a_removed_and_a_changed_node_list_who_reaches_them(tmp_path: Path) -> None:
    # D goes; B changes. A and B cite D, A cites B.
    new = _OLD.replace("**Claim (D) [@D]:** d. [-> @E (supports)]\n\n", "").replace(
        "(B)", "(Bee)"
    ).replace("[@B]", "[@B] [@claim:b]")
    report = _diff(tmp_path, _OLD, new)
    old, changed = report["dependents"]
    assert (old["node"], old["graph"], _ids(old["direct"])) == (
        "@claim:d", "old", ["@claim:a", "@claim:b"],
    )
    assert old["direct"][0]["relations"] == ["depends_on"]
    assert old["indirect"] == []
    assert (changed["node"], changed["graph"], _ids(changed["direct"])) == (
        "@claim:bee", "new", ["@claim:a"],
    )
    # the lines are those of the version the path is in
    assert old["direct"][1]["file"] == "old/d.md"
    assert changed["direct"][0]["file"] == "new/d.md"


def test_an_indirect_node_is_listed_once_and_a_flow_edge_is_not_followed() -> None:
    edges = [("m", "t", "r"), ("n", "u", "r"), ("p", "m", "r"), ("p", "n", "r"),
             ("q", "p", "r"), ("f", "t", "next"), ("g", "f", "r")]
    old = _graph("f g m n p q t u", edges, next="flow")
    new = _graph("f g m n p q t u", edges, next="flow")
    for node in "tu":
        new.attrs[node].topic = "changed"
    t, u = _compare(old, new).dependents
    assert [name for name, _ in t.direct] == ["m"]
    assert [(name, steps) for name, steps, _ in t.indirect] == [("p", 2), ("q", 3)]
    assert [name for name, _ in u.direct] == ["n"]
    assert u.indirect == []


_FLOW_CONFIG = {
    "types": ["State", "Rule"],
    "relations": ["reads", "changed_by", "depends_on"],
    "relation_classes": {"reads": "flow", "changed_by": "flow"},
}
_FLOW = """**State (Exit) [@exit]:** When a builder leaves. [-> @leave (changed_by)]

**Rule (Leaving) [@leave]:** An active builder can leave. [-> @exit (reads)]

**Rule (Bid check) [@bid]:** The builder of a bid is active. [-> @exit (reads)]
"""


@_RUNNERS
def test_a_node_that_only_a_flow_edge_leads_from_is_named(run: _Run, tmp_path: Path) -> None:
    config = _write(tmp_path, "flow.json", json.dumps(_FLOW_CONFIG))
    new = _FLOW.replace("An active builder", "Any builder")
    report = _diff(tmp_path, _FLOW, new, run, "--config", config)
    assert report["dependents"] == []
    found = report["dependents_over_flow"]
    assert [(n["id"], n["graph"], n["line"]) for n in found] == [
        ("@rule:bid-check", "new", 5), ("@state:exit", "new", 1),
    ]
    text = run("diff", "old", "new", "--config", config, cwd=tmp_path).stdout
    assert (
        "Nodes that lead to a removed or changed node only over a flow edge (2):\n"
        "  @rule:bid-check  (new/d.md:5), path in NEW\n"
        "  @state:exit  (new/d.md:1), path in NEW\n"
    ) in text


@pytest.mark.parametrize(
    "edges, gone, expected",
    [
        # a causal edge into a node that a flow edge leads from
        ([("f", "t", "next"), ("g", "f", "r")], "", [("f", False), ("g", False)]),
        # listed as a dependent already, by another path
        ([("m", "t", "r"), ("m", "t", "next")], "", []),
        # the changed node itself, on a loop
        ([("f", "t", "next"), ("t", "f", "next")], "", [("f", False)]),
        # away from the changed node
        ([("t", "f", "next")], "", []),
        # a removed node: the path is in OLD
        ([("f", "u", "next"), ("f", "g", "r")], "u", [("f", True)]),
    ],
    ids=["causal_after_flow", "also_causal", "loop", "other_way", "removed"],
)
def test_who_is_a_dependent_over_flow(
    edges: list[tuple[str, str, str]], gone: str, expected: list[tuple[str, bool]]
) -> None:
    old = _graph("f g m t u", edges, next="flow")
    kept = " ".join(sorted(old.nodes - {gone}))
    new = _graph(kept, [e for e in edges if gone not in e[:2]], next="flow")
    if not gone:
        new.attrs["t"].topic = "changed"
    assert _compare(old, new).dependents_over_flow == expected


@_RUNNERS
def test_the_citers_of_a_removed_node(run: _Run, tmp_path: Path) -> None:
    old = (
        "**Claim (Parent) [@P]:** p.\n\n"
        "- **Claim (Gone) [@G]:** g.\n\n"
        "**Claim (Typed) [@T]:** t. [-> @G (supports)]\n\n"
        "**Claim (Ref) [@R]:** r. [ref: @G] [-> @P (supports)]\n\n"
        "**Claim (Edge) [@E]:** e. [-> @P (supports)]\n\n"
        "> [edge: supports] -> @G\n\n"
        "**Claim (Both) [@Q]:** q. [-> @G (supports)]\n\n"
        "## Aside\n\nOutside [ref: @G]\n"
    )
    new = (
        "**Claim (Parent) [@P]:** p.\n\n"
        "**Claim (Typed) [@T]:** t. [-> @G (supports)]\n\n"
        "**Claim (Ref) [@R]:** r. [-> @P (supports)] [ref: @typo]\n\n"
        "**Claim (Edge) [@E]:** e. [-> @P (supports)]\n\n"
        "## Aside\n\nOutside [ref: @G]\n"
    )
    report = _diff(tmp_path, old, new, run)
    both, gone = report["nodes_removed"]
    assert (both["id"], both["cited_by"]) == ("@claim:both", [])
    # a source only OLD has is given as OLD has it
    assert (gone["cited_by"][0]["file"], gone["cited_by"][0]["line"]) == ("old/d.md", 13)
    # the parent's containment edge is no citation
    assert [
        (c["id"], c["status"], c["still_cites"], c["cites_not_found"]) for c in gone["cited_by"]
    ] == [
        ("@claim:both", "old", [], False),
        ("@claim:edge", "both", [], False),
        ("@claim:ref", "both", [], True),
        ("@claim:typed", "both", ["@G"], True),
        ("d.md:root", "both", ["@G"], True),
    ]
    text = run("diff", "old", "new", cwd=tmp_path).stdout
    assert text.index("cited by:") < text.index("Edges removed")
    assert "@claim:typed  (new/d.md:3): still cites @G, not found in NEW" in text
    assert "@claim:ref  (new/d.md:5): cites something else that is not found in NEW" in text


def test_a_new_cycle_and_not_one_that_was_there(tmp_path: Path) -> None:
    old = (
        "**Claim (A) [@A]:** a. [-> @B (supports)]\n\n"
        "**Claim (B) [@B]:** b. [-> @A (supports)]\n\n"
        "**Claim (C) [@C]:** c. [-> @D (supports)]\n\n"
        "**Claim (D) [@D]:** d.\n"
    )
    # the old cycle moves down, is listed from another node after a rename, and
    # gets another relation: it is not new
    same = "Intro.\n\n" + old.replace("Claim (A)", "Claim (Z)").replace(
        "@B (supports)", "@B (refutes)"
    )
    report = _diff(tmp_path, old, same)
    assert report["new_cycles"] == []
    assert len(report["nodes_renamed"]) == 1
    closed = same.replace("**Claim (D) [@D]:** d.", "**Claim (D) [@D]:** d. [-> @C (supports)]")
    report = _diff(tmp_path, old, closed)
    assert report["new_cycles"] == [
        [["@claim:c", "@claim:d"], ["@claim:d", "@claim:c"]]
    ]


@pytest.mark.parametrize(
    "old, new, cycle",
    [
        ([("a", "b", "r")], [("a", "b", "r"), ("b", "b", "r")], [[("b", "b")]]),
        # a new step inside nodes that already reach each other
        ([("a", "b", "r"), ("b", "c", "r"), ("c", "a", "r")],
         [("a", "b", "r"), ("b", "c", "r"), ("c", "a", "r"), ("b", "a", "r")],
         [[("a", "b"), ("b", "a")]]),
        # a flow step that becomes causal closes a cycle
        ([("a", "b", "r"), ("b", "a", "next")], [("a", "b", "r"), ("b", "a", "r")],
         [[("a", "b"), ("b", "a")]]),
        ([("a", "b", "r")], [("a", "b", "r"), ("b", "a", "next")], []),
    ],
    ids=["self", "chord", "flow-to-causal", "flow"],
)
def test_new_cycles(old: list, new: list, cycle: list) -> None:
    found = _compare(_graph("a b c", old, next="flow"), _graph("a b c", new, next="flow"))
    assert found.new_cycles == cycle


def test_only_a_node_that_loses_its_last_edge_is_reported(tmp_path: Path) -> None:
    old = _OLD + "\n**Claim (Island):** alone.\n"
    new = old.replace(" [-> @E (supports)]", "")
    report = _diff(tmp_path, old, new)
    assert _ids(report["detached"]) == ["@claim:e"]


@pytest.mark.parametrize("side", ["old", "new"])
@pytest.mark.parametrize(
    "bad, code",
    [
        ("**Claim (A):** a.\n\n**Claim (A):** b.\n", "E_DUPLICATE_NODE_ID"),
        ("> " * 120 + "deep\n", "nested 100 or more levels"),
    ],
    ids=["duplicate", "nesting"],
)
@_RUNNERS
def test_an_error_names_the_version(
    run: _Run, tmp_path: Path, side: str, bad: str, code: str
) -> None:
    for name in ("old", "new"):
        _write(tmp_path, f"{name}/d.md", bad if name == side else _OLD)
    result = run("diff", "old", "new", cwd=tmp_path)
    assert (result.returncode, result.stdout) == (1, "")
    assert result.stderr.startswith(f"{side.upper()} ('{side}'): ")
    assert code in result.stderr


@pytest.mark.parametrize(
    "args, code, message",
    [
        (["diff", "d.md", "nope.md"], 1, "NEW ('nope.md'): Error: path does not exist"),
        (["diff", "d.md", "dir"], 1, "not one of each"),
        (["diff", "d.md"], 2, "required: new"),
        (["diff"], 2, "required: old, new"),
        (["d.md", "diff", "d.md", "d.md"], 2, "diff takes no document before it"),
        (["diff", "d.md", "d.md", "--config", "nope.json"], 1, "nope.json"),
    ],
    ids=["missing", "mix", "one-path", "no-path", "document", "config"],
)
@_RUNNERS
def test_errors(run: _Run, tmp_path: Path, args: list[str], code: int, message: str) -> None:
    _write(tmp_path, "d.md", _OLD)
    _write(tmp_path, "dir/d.md", _OLD)
    result = run(*args, cwd=tmp_path)
    assert result.returncode == code, result.stderr
    assert message in result.stderr
    assert result.stdout == ""


def test_a_config_warning_is_written_once(tmp_path: Path) -> None:
    _write(tmp_path, "graph_config.json", '{"unknown_key": 1}')
    _write(tmp_path, "d.md", _OLD)
    result = _run_package_inproc("diff", "d.md", "d.md", cwd=tmp_path)
    assert result.stderr.count("unknown_key") == 1


def test_a_version_without_nodes_is_named(tmp_path: Path) -> None:
    _write(tmp_path, "d.md", _OLD)
    _write(tmp_path, "e.md", "Prose.\n")
    result = _run_package_inproc("diff", "d.md", "e.md", cwd=tmp_path)
    assert result.returncode == 0
    assert result.stderr == "Warning: NEW ('e.md'): no nodes found.\n"


@_RUNNERS
def test_global_options_stand_before_or_after_diff(run: _Run, tmp_path: Path) -> None:
    _write(tmp_path, "c.json", '{"types": ["Point"]}')
    _write(tmp_path, "old.md", "**Point (A):** a.\n")
    _write(tmp_path, "new.md", "**Point (B):** b.\n")
    outputs = {
        run(*args, cwd=tmp_path).stdout
        for args in (
            ["--config", "c.json", "diff", "old.md", "new.md"],
            ["--config=c.json", "diff", "old.md", "new.md"],
            ["diff", "--config", "c.json", "old.md", "new.md"],
            ["diff", "old.md", "new.md", "--config", "c.json"],
        )
    }
    assert outputs == {
        "Nodes removed (1):\n  @point:a  (old.md:1)\n"
        "Nodes added (1):\n  @point:b  (new.md:1)\n"
    }


def test_a_file_named_diff_is_written_with_a_dot_slash(tmp_path: Path) -> None:
    _write(tmp_path, "diff", _OLD)
    result = _run_package_inproc("./diff", "edges", cwd=tmp_path)
    assert result.returncode == 0, result.stderr


_PLUGIN = """\
from pathlib import Path

from prosedag.ir import GraphIR

def parse(path, config=None):
    lines = Path(path).read_text().split()
    edges = [("a", node, 1) for node in lines]
    return GraphIR(nodes={"a", *lines}, edges=edges)
"""


@pytest.mark.parametrize("before", [True, False], ids=["before", "after"])
def test_another_parser_gives_null_for_what_it_does_not_record(
    tmp_path: Path, before: bool
) -> None:
    _write(tmp_path, "plug.py", _PLUGIN)
    _write(tmp_path, "old.txt", "b")
    _write(tmp_path, "new.txt", "b c")
    option = ["--parser", "plug"]
    args = ["diff", "old.txt", "new.txt", "--json"]
    env = {"PYTHONPATH": os.pathsep.join([str(Path(__file__).parents[1]), str(tmp_path)])}
    result = _run_package(*(option + args if before else args + option), cwd=tmp_path, env=env)
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["nodes_added"] == [
        {"id": "c", "type": None, "topic": None, "file": None, "line": None}
    ]
    assert _edges(report["edges_added"]) == [("a", "c", "1")]


def test_the_json_keys_are_in_a_fixed_order(tmp_path: Path) -> None:
    report = _diff(tmp_path, _OLD, _OLD)
    assert list(report) == [
        "old",
        "new",
        "changed",
        *_EMPTY,
        "text_not_compared",
        "text_outside_nodes",
    ]


@pytest.mark.parametrize("run", [_run_package, _run_amalgam], ids=["package", "amalgam"])
@pytest.mark.parametrize("form", [[], ["--json"]], ids=["text", "json"])
def test_output_does_not_depend_on_the_hash_seed(
    run: _Run, tmp_path: Path, form: list[str]
) -> None:
    nodes = "".join(f"**Claim (N{i}) [@N{i}]:** n. [-> @H (supports)]\n\n" for i in range(12))
    old = "**Claim (H) [@H]:** h.\n\n" + nodes + _OLD.replace("# Doc", "")
    new = old.replace("(H) [@H]", "(Hub) [@H]").replace("Claim (N", "Claim (M").replace(
        "d. [-> @E (supports)]", "d. [-> @A (supports)]"
    )
    # removed and added nodes too, several of each
    for i in range(6):
        new = new.replace(f"**Claim (M{i}) [@N{i}]:**", f"**Risk (R{i}) [@R{i}]:**")
    _write(tmp_path, "old.md", old)
    _write(tmp_path, "new.md", new)
    outputs = {
        run(
            "diff", "old.md", "new.md", *form, cwd=tmp_path, env={"PYTHONHASHSEED": str(seed)}
        ).stdout
        for seed in range(8)
    }
    assert len(outputs) == 1
    assert "@claim:hub" in outputs.pop()


def test_many_nodes_of_one_shape_are_not_paired_in_quadratic_time() -> None:
    def version(prefix: str) -> GraphIR:
        names = " ".join(f"{prefix}{i}" for i in range(20_000))
        return _graph(f"h {names}", [(n, "h", "r") for n in names.split()])

    found = _compare(version("a"), version("b"))
    assert found.renamed == [] and len(found.removed) == 20_000


_G = "**Claim (G) [@G]:** g.\n"


@pytest.mark.parametrize("citation", ["[ref: @G]", "[-> @G (supports)]"], ids=["ref", "typed"])
@pytest.mark.parametrize("moved", [True, False], ids=["moved", "deleted"])
def test_a_citation_outside_every_node_in_a_file_that_goes(
    tmp_path: Path, citation: str, moved: bool
) -> None:
    _write(tmp_path, "old/g.md", _G)
    _write(tmp_path, "old/a.md", f"Outside {citation}\n")
    _write(tmp_path, "new/g.md", "# x\n")
    if moved:
        _write(tmp_path, "new/b.md", f"Outside {citation}\n")
    report = json.loads(
        _run_package_inproc("diff", "old", "new", "--json", cwd=tmp_path).stdout
    )
    (gone,) = report["nodes_removed"]
    found = [(c["id"], c["status"], c["still_cites"]) for c in gone["cited_by"]]
    assert found == [("a.md:root", "old", [])] + [("b.md:root", "new", ["@G"])] * moved
    text = _run_package_inproc("diff", "old", "new", cwd=tmp_path).stdout
    assert "a.md:root: only in OLD (its file is not in NEW)\n" in text
    assert "all its citations are found" not in text
    assert ("b.md:root: only in NEW, still cites @G, not found in NEW\n" in text) is moved


@_RUNNERS
def test_who_cites_a_lost_name_in_new(run: _Run, tmp_path: Path) -> None:
    # K goes. Self cited itself; Stay cites a new node; Fresh is new and cites
    # it through a file qualifier; Was is renamed and still cites it.
    old = (
        "**Claim (K) [@K]:** k. [ref: @K]\n\n"
        "**Claim (Was) [@W]:** w. [ref: @K]\n\n"
        "**Claim (Stay) [@S]:** s. [-> @W (supports)]\n"
    )
    new = (
        "**Claim (Now) [@W]:** w. [ref: @K]\n\n"
        "**Claim (Stay) [@S]:** s. [-> @W (supports)] [ref: @claim:k]\n\n"
        "**Claim (Fresh):** f. [ref: x.md#@K] [-> @K (supports)] [-> @W (supports)]\n"
    )
    report = _diff(tmp_path, old, new, run)
    (gone,) = report["nodes_removed"]
    # the old node's citation of itself is not listed
    assert [(c["id"], c["status"], c["still_cites"]) for c in gone["cited_by"]] == [
        ("@claim:fresh", "new", ["@K"]),
        ("@claim:now", "both", ["@K"]),
        ("@claim:stay", "both", ["@claim:k"]),
    ]
    text = run("diff", "old", "new", cwd=tmp_path).stdout
    assert "@claim:fresh  (new/d.md:5): only in NEW, still cites @K, not found in NEW" in text
    assert "@claim:fresh -> @K (supports), target not found\n" in text
    added = {(e["source"], e["target"]): e["target_found"] for e in report["edges_added"]}
    assert added[("@claim:fresh", "@K")] is False
    assert added[("@claim:fresh", "@claim:now")] is True


def test_a_renamed_node_that_cites_its_old_name_is_listed(tmp_path: Path) -> None:
    old = "**Claim (B) [@B]:** b. [ref: @claim:b]\n"
    report = _diff(tmp_path, old, old.replace("Claim (B)", "Claim (Bee)"))
    (pair,) = report["nodes_renamed"]
    assert [(c["id"], c["status"], c["still_cites"]) for c in pair["cited_by"]] == [
        ("@claim:bee", "both", ["@claim:b"])
    ]


def test_a_written_edge_from_the_parent_is_a_citation(tmp_path: Path) -> None:
    old = "> **Claim (P) [@P]:** p.\n> [edge: supports] -> @K\n>\n> - **Claim (K) [@K]:** k.\n"
    report = _diff(tmp_path, old, "**Claim (P) [@P]:** p.\n")
    (gone,) = report["nodes_removed"]
    assert _ids(gone["cited_by"]) == ["@claim:p"]


def test_a_new_relation_to_a_target_that_is_not_found(tmp_path: Path) -> None:
    old = "**Claim (A):** a. [-> @no (supports)]\n"
    report = _diff(tmp_path, old, old.replace("supports", "refutes"))
    (edge,) = report["edges_relation_changed"]
    assert edge["target_found"] is False
    text = _run_package_inproc("diff", "old", "new", cwd=tmp_path).stdout
    assert "@claim:a -> @no: supports -> refutes, target not found\n" in text


def test_edges_that_a_rename_makes_equal_are_one(tmp_path: Path) -> None:
    # A cites @claim:bee before B is renamed so; in NEW both citations bind to it.
    a = "**Claim (A) [@A]:** a. [-> @B (supports)] [-> @claim:bee (supports)]\n\n"
    report = _diff(tmp_path, a + "**Claim (B) [@B]:** b.\n", a + "**Claim (Bee) [@B]:** b.\n")
    assert report["edges_removed"] == report["edges_added"] == []


def test_two_removed_nodes_and_one_added_share_an_alias(tmp_path: Path) -> None:
    old = "**Claim (X) [@K]:** x.\n\n**Claim (Y) [@K]:** y.\n"
    report = _diff(tmp_path, old, "**Claim (Z) [@K]:** z.\n")
    assert report["nodes_renamed"] == []
    assert _ids(report["nodes_removed"]) == ["@claim:x", "@claim:y"]


@pytest.mark.parametrize("child", [False, True], ids=["neighbour", "parent"])
def test_a_rename_by_edges_next_to_one_by_name(tmp_path: Path, child: bool) -> None:
    link = "- " if child else ""
    old = f"**Claim (H) [@H]:** h.\n\n{link}**Claim (X):** x. [-> @H (supports)]\n"
    new = old.replace("Claim (H)", "Claim (Hub)").replace("Claim (X)", "Claim (Y)")
    report = _diff(tmp_path, old, new)
    assert [(p["new"]["id"], p["matched_by"]) for p in report["nodes_renamed"]] == [
        ("@claim:hub", "name"), ("@claim:y", "edges"),
    ]


def test_the_child_of_a_renamed_parent_is_not_changed(tmp_path: Path) -> None:
    old = "**Claim (P) [@P]:** p.\n\n- **Claim (C):** c.\n"
    report = _diff(tmp_path, old, old.replace("Claim (P)", "Claim (Q)"))
    assert _ids(report["nodes_changed"]) == ["@claim:q"]
    assert report["edges_added"] == report["edges_removed"] == []


def test_a_renamed_citer_has_its_new_id(tmp_path: Path) -> None:
    old = "**Claim (C) [@C]:** c. [-> @K (supports)]\n\n**Claim (K) [@K]:** k.\n"
    report = _diff(tmp_path, old, "**Claim (Sea) [@C]:** c.\n")
    (gone,) = report["nodes_removed"]
    assert [(c["id"], c["status"]) for c in gone["cited_by"]] == [("@claim:sea", "both")]


def test_a_self_loop_is_no_dependent_and_the_first_step_is_direct() -> None:
    old = _graph("a b", [("a", "a", "r"), ("b", "a", "r")])
    new = _graph("a b", [("a", "a", "r"), ("b", "a", "r")])
    new.attrs["a"].topic = "changed"
    (found,) = _compare(old, new).dependents
    assert [name for name, _ in found.direct] == ["b"]
    assert found.indirect == []


def test_an_indirect_node_is_under_the_nearest_target_by_id() -> None:
    # p is two steps from both t (through n) and u (through m).
    edges = [("m", "u", "r"), ("n", "t", "r"), ("p", "m", "r"), ("p", "n", "r")]
    old, new = _graph("m n p t u", edges), _graph("m n p t u", edges)
    for node in "tu":
        new.attrs[node].topic = "changed"
    t, u = _compare(old, new).dependents
    assert [(name, edge) for name, _, edge in t.indirect] == [("p", ("p", "n", "r"))]
    assert u.indirect == []


def test_several_metadata_keys_with_one_changed(tmp_path: Path) -> None:
    old = "**Claim (A) [@A]:** a.\n\n> [meta: z] 1\n> [meta: a] 2  x\n"
    _diff(tmp_path, old, old.replace("2  x", "2 x").replace("z] 1", "z] 9"))
    text = _run_package_inproc("diff", "old", "new", cwd=tmp_path).stdout
    assert [line for line in text.splitlines() if "metadata" in line] == [
        '    metadata z: "1" -> "9"'
    ]


def test_reach_from_several_starts() -> None:
    graph = Graph()
    for edge in [("a", "s", "r"), ("t", "s", "r"), ("b", "t", "r"), ("c", "a", "r")]:
        graph.add_edge(*edge)
    for starts in ({"s", "t"}, frozenset({"t", "s"})):
        found = graph.reach(starts, upstream=True)
        # t is a start that another start is reached from: it is not listed
        assert [(r.node_id, r.distance) for r in found] == [("a", 1), ("b", 1), ("c", 2)]


def test_several_new_cycles_are_sorted_by_their_smallest_node() -> None:
    # the component of a and z comes before that of b, but its new step is later
    old = _graph("a b c z", [("a", "c", "r"), ("c", "a", "r"), ("a", "z", "r")])
    new = _graph(
        "a b c z",
        [("a", "c", "r"), ("c", "a", "r"), ("a", "z", "r"), ("z", "c", "r"), ("b", "b", "r")],
    )
    assert _compare(old, new).new_cycles == [
        [("a", "z"), ("z", "c"), ("c", "a")], [("b", "b")],
    ]


def test_a_relation_classed_anew_closes_a_cycle_without_an_edge_change() -> None:
    edges = [("a", "b", "r"), ("b", "a", "next")]
    found = _compare(_graph("a b", edges, next="flow"), _graph("a b", edges))
    assert found.edges_added == [] and found.new_cycles == [[("a", "b"), ("b", "a")]]
    assert found


_SETS = """\
from pathlib import Path

from prosedag.ir import GraphIR, NodeAttr

def parse(path, config=None):
    mark = Path(path).read_text().strip()
    values = {f"{mark}{i}" for i in range(9)}
    attr = NodeAttr(
        type=frozenset(values), topic=set(values), qualifier=set(values),
        metadata={"k": set(values), "l": [set(values)]},
    )
    return GraphIR(nodes={"a", "b"}, edges=[("b", "a", frozenset(values))], attrs={"a": attr})
"""


@pytest.mark.parametrize("form", [[], ["--json"]], ids=["text", "json"])
def test_a_set_from_a_parser_does_not_depend_on_the_hash_seed(
    tmp_path: Path, form: list[str]
) -> None:
    _write(tmp_path, "plug.py", _SETS)
    _write(tmp_path, "old.txt", "x")
    _write(tmp_path, "new.txt", "y")
    env = {"PYTHONPATH": os.pathsep.join([str(Path(__file__).parents[1]), str(tmp_path)])}
    outputs = set()
    for seed in range(6):
        result = _run_package(
            "diff", "old.txt", "new.txt", "--parser", "plug", *form,
            cwd=tmp_path, env={**env, "PYTHONHASHSEED": str(seed)},
        )
        assert result.returncode == 0, result.stderr
        outputs.add(result.stdout)
    assert len(outputs) == 1


def test_a_qualified_reference_alone_still_cites(tmp_path: Path) -> None:
    old = "**Claim (K) [@K]:** k.\n\n**Claim (A):** a. [ref: @K]\n"
    report = _diff(tmp_path, old, "**Claim (A):** a. [ref: x.md#@K]\n")
    (gone,) = report["nodes_removed"]
    assert [c["still_cites"] for c in gone["cited_by"]] == [["@K"]]


def test_the_edges_of_a_parser_without_refs_are_citations() -> None:
    old = _graph("a b", [("a", "b", "r")])
    found = _compare(old, _graph("a", []))
    assert [c.source for c in found.citers["b"]] == ["a"]


def test_a_node_with_a_self_loop_is_renamed_by_its_edges() -> None:
    old = _graph("a h", [("a", "a", "r"), ("a", "h", "r")])
    new = _graph("b h", [("b", "b", "r"), ("b", "h", "r")])
    assert _compare(old, new).renamed == [("a", "b", "edges")]


def test_the_new_cycle_is_the_one_through_the_smallest_new_step() -> None:
    ring = [("a", "b", "r"), ("b", "c", "r"), ("c", "d", "r"), ("d", "a", "r")]
    new = [*ring, ("b", "a", "r"), ("d", "c", "r")]
    found = _compare(_graph("a b c d", ring), _graph("a b c d", new))
    assert found.new_cycles == [[("a", "b"), ("b", "a")]]


def test_a_new_cycle_does_not_depend_on_the_order_of_the_edges() -> None:
    # two equally short ways back from b to a, through c or through d
    old = [("b", "c", "r"), ("b", "d", "r"), ("c", "a", "r"), ("d", "a", "r")]
    for edges in (old, old[::-1]):
        found = _compare(_graph("a b c d", edges), _graph("a b c d", [*edges, ("a", "b", "r")]))
        assert found.new_cycles == [[("a", "b"), ("b", "c"), ("c", "a")]]


def test_new_cycles_are_sorted_by_the_node_they_are_listed_from() -> None:
    # the group of a, c and d comes first, but its new cycle starts at c
    old = [("a", "c", "r"), ("c", "d", "r"), ("d", "a", "r")]
    new = [*old, ("d", "c", "r"), ("b", "b", "r")]
    found = _compare(_graph("a b c d", old), _graph("a b c d", new))
    assert found.new_cycles == [[("b", "b")], [("c", "d"), ("d", "c")]]


def test_a_root_source_is_in_both_versions_while_its_file_is(tmp_path: Path) -> None:
    for name, a in (("old", "Outside [ref: @G]\n"), ("new", "Nothing now.\n")):
        _write(tmp_path, f"{name}/a.md", a)
    _write(tmp_path, "old/g.md", _G)
    _write(tmp_path, "new/g.md", "# x\n")
    report = json.loads(
        _run_package_inproc("diff", "old", "new", "--json", cwd=tmp_path).stdout
    )
    (gone,) = report["nodes_removed"]
    assert [(c["id"], c["status"]) for c in gone["cited_by"]] == [("a.md:root", "both")]


# --- Text outside every node ------------------------------------------------

_NODE = "**Claim (A) [@A]:** a.\n"
_VISITORS = "Visitors must be escorted."


def _outside(
    tmp_path: Path, old: dict[str, str], new: dict[str, str], run: _Run = _run_package_inproc
) -> tuple[list[tuple[str, int, str | None, int, str]], str]:
    """The text_outside_nodes entries of diff over two folders, and the text report."""
    for version, files in (("old", old), ("new", new)):
        (tmp_path / version).mkdir()
        for name, text in (files or {"empty.md": ""}).items():
            path = tmp_path / version / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(text.encode())
    result = run("diff", "old", "new", "--json", cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    entries = json.loads(result.stdout)["text_outside_nodes"]
    shown = run("diff", "old", "new", cwd=tmp_path)
    assert shown.returncode == 0, shown.stderr
    return [
        (e["file"], e["line"], e["heading"], e["blocks"], e["text"]) for e in entries
    ], shown.stdout


@_RUNNERS
def test_an_added_section_with_no_node_is_listed(tmp_path: Path, run: _Run) -> None:
    old = f"# Policy\n\n## Access\n\n{_NODE}"
    new = f"{old}\n## Visitors\n\n{_VISITORS}\n"
    entries, text = _outside(tmp_path, {"p.md": old}, {"p.md": new}, run)
    assert entries == [("new/p.md", 9, "Visitors", 1, _VISITORS)]
    assert text == (
        f"Text outside every node that is not in OLD (1):\n  new/p.md:9  {_VISITORS}\n"
    )
    report = json.loads(run("diff", "old", "new", "--json", cwd=tmp_path).stdout)
    assert report["changed"] is False
    assert list(report)[-1] == "text_outside_nodes"


@pytest.mark.parametrize(
    "new, expected",
    [
        pytest.param(f"Before.\n\n{_NODE}", [(1, None, 1, "Before.")], id="before-first-node"),
        pytest.param(
            f"## **Claim (A) [@A]:** a.\n\n## Other\n\n{_VISITORS}\n",
            [(5, "Other", 1, _VISITORS)],
            id="after-a-heading-that-ends-the-scope",
        ),
        pytest.param(
            f"- {_NODE}\nBetween.\n\n* one\n",
            [(3, None, 2, "Between.")],
            id="between-two-lists",
        ),
        pytest.param(
            f"{_NODE}\n## N\n\n> Quoted.\n", [(5, "N", 1, "> Quoted.")], id="quote"
        ),
        pytest.param(
            "> [meta: owner] bob\n> Visitors must be escorted.\n",
            [(2, None, 1, "> Visitors must be escorted.")],
            id="after-a-meta-line",
        ),
        pytest.param(
            "> [edge: supports] -> @A\n> Visitors must be escorted.\n",
            [(2, None, 1, "> Visitors must be escorted.")],
            id="after-an-edge-line",
        ),
        pytest.param(
            "[ref: @A]\nVisitors must be escorted.\n",
            [(2, None, 1, "Visitors must be escorted.")],
            id="after-a-citation-line",
        ),
        pytest.param(
            "[ref: @A]\n`code`\n", [(2, None, 1, "`code`")], id="code-after-a-citation-line"
        ),
        pytest.param(
            "<!-- reviewed\n2026 --> Visitors must be escorted.\n",
            [(2, None, 1, "2026 --> Visitors must be escorted.")],
            id="after-a-comment-in-an-html-block",
        ),
        pytest.param(
            "<!-- a -->\n<!-- b\n-->\n", [], id="html-blocks-of-comments-only"
        ),
        pytest.param(
            "<div>\n<!-- b -->\nShown.\n</div>\n", [(1, None, 1, "<div>")], id="html-div"
        ),
        pytest.param(
            "## N\n\nOne.\n\n##\n\nTwo.\n",
            [(3, "N", 1, "One."), (7, None, 1, "Two.")],
            id="an-empty-heading-ends-a-run",
        ),
        pytest.param(
            "## N\n\nOne.\n\n> ## Quoted heading\n\nTwo.\n\n- ## Item heading\n\nThree.\n",
            [(3, "N", 3, "One.")],
            id="a-heading-in-a-quote-or-list-splits-no-run",
        ),
        pytest.param(
            "## N\n\n> ## Quoted heading\n> Inside.\n\n- ## Item heading\n\nAfter.\n",
            [(4, "N", 2, "> Inside.")],
            id="a-heading-in-a-quote-or-list-names-nothing",
        ),
        pytest.param(
            f"## N\n\n- plain item\n- {_NODE}",
            [(3, "N", 1, "- plain item")],
            id="list-item-without-node",
        ),
        pytest.param(
            "| a | b |\n| - | - |\n| 1 | 2 |\n", [(1, None, 1, "| a | b |")], id="table"
        ),
        pytest.param("<div>Shown.</div>\n", [(1, None, 1, "<div>Shown.</div>")], id="html"),
        pytest.param(
            "One.\n\n```\ncode\n```\n\nTwo.\n\nThree.\n",
            [(1, None, 3, "One.")],
            id="one-run-over-code",
        ),
        pytest.param(
            "## N\n\nOne.\n\n## N\n\nTwo.\n",
            [(3, "N", 1, "One."), (7, "N", 1, "Two.")],
            id="each-heading-starts-an-entry",
        ),
        pytest.param(
            f"One.\n\n- {_NODE}\nTwo.\n",
            [(1, None, 1, "One."), (5, None, 1, "Two.")],
            id="a-node-ends-a-run",
        ),
        pytest.param(
            "One.\n\n- **Claim (A):**\n\nTwo.\n",
            [(1, None, 1, "One."), (5, None, 1, "Two.")],
            id="a-node-with-no-text-ends-a-run",
        ),
        pytest.param(
            "Title\nof two lines\n===\n\nText.\n",
            [(5, "Title of two lines", 1, "Text.")],
            id="setext-heading",
        ),
        pytest.param(
            "---\r\ntitle: x\r\n---\r\n\r\n#\tNotes\r\n\r\n\ta\tcode\r\n\r\n  Tab\there.\r\n",
            [(9, "Notes", 1, "Tab\there.")],
            id="crlf-tab-front-matter",
        ),
    ],
)
def test_text_outside_every_node_is_listed(
    tmp_path: Path, new: str, expected: list[tuple[int, str | None, int, str]]
) -> None:
    entries, _ = _outside(tmp_path, {"d.md": ""}, {"d.md": new})
    assert entries == [("new/d.md", *row) for row in expected]


_OUTSIDE_OLD = f"## N\n\nKept one two [-> @A (supports)].\n\n## M\n\n{_NODE}"


@pytest.mark.parametrize(
    "new",
    [
        pytest.param(f"{_NODE}\n## Z\n\nKept one two.\n", id="moved"),
        pytest.param(f"## N\n\nKept one\ntwo.\n\n## M\n\n{_NODE}", id="rewrapped"),
        pytest.param(f"## N\n\n- Kept one two.\n\n## M\n\n{_NODE}", id="list-marker"),
        pytest.param(
            f"## N\n\nKept one two [ref: @A].\n\n## M\n\n{_NODE}", id="citation-added"
        ),
        pytest.param(f"## N\n\n## M\n\n{_NODE}", id="removed"),
        pytest.param(
            f"---\nnew: front matter\n---\n\n{_OUTSIDE_OLD}\n## A new heading\n\n"
            "```\nnew code\n```\n\n    indented code\n\n<!-- new comment -->\n\n"
            "> [edge: supports] -> @A\n\n> [meta: owner] someone\n\n[id]: http://x.org\n\n"
            "[ref: @A]\n\n---\n",
            id="what-does-not-count",
        ),
        pytest.param(
            f"## N\n\nKept one two.\n\n## M\n\n{_NODE}\nKept one two.\n", id="copied"
        ),
        pytest.param("## N\n\nKept one two.\n\n## M\n\na.\n", id="header-removed"),
    ],
)
def test_text_that_old_has_is_not_listed(tmp_path: Path, new: str) -> None:
    entries, text = _outside(tmp_path, {"d.md": _OUTSIDE_OLD}, {"d.md": new})
    assert entries == []
    assert "Text outside" not in text


def test_text_outside_nodes_over_a_workspace(tmp_path: Path) -> None:
    old = {"a.md": _NODE, "plain.md": "Same plain text.\n", "moved.md": "Moves.\n"}
    new = {
        "a.md": f"{_NODE}\n## N\n\n{_VISITORS}\n",
        "plain.md": "Same plain text.\n",
        "sub/renamed.md": "Moves.\n",
        "sub/z.md": f"{_VISITORS}\n",  # the same new paragraph in two files
        "empty.md": "",
    }
    entries, _ = _outside(tmp_path, old, new)
    assert entries == [
        ("new/a.md", 5, "N", 1, _VISITORS),
        ("new/sub/z.md", 1, None, 1, _VISITORS),
    ]


def test_a_run_does_not_go_on_into_the_next_file(tmp_path: Path) -> None:
    entries, _ = _outside(tmp_path, {}, {"a.md": "One.\n", "b.md": "Two.\n"})
    assert entries == [("new/a.md", 1, None, 1, "One."), ("new/b.md", 1, None, 1, "Two.")]


@pytest.mark.parametrize("length, cut", [(72, False), (73, True)])
def test_a_line_of_more_than_72_characters_is_cut(
    tmp_path: Path, length: int, cut: bool
) -> None:
    line = "x" * length
    _, text = _outside(tmp_path, {"d.md": ""}, {"d.md": f"{line}\n"})
    shown = f"{line[:69]}..." if cut else line
    assert text.splitlines()[1:] == [f"  new/d.md:1  {shown}"]


def test_two_single_files_and_an_odd_long_line(tmp_path: Path) -> None:
    long = "Line\u2028separator " + "word " * 30
    _write(tmp_path, "v 1.md", _NODE)
    _write(tmp_path, "v\u00e9 2.md", f"{_NODE}\n## N\n\n{long}\n")
    result = _run_package_inproc("diff", "v 1.md", "v\u00e9 2.md", cwd=tmp_path)
    assert result.stdout.splitlines() == [
        "Text outside every node that is not in OLD (1):",
        f"  v\u00e9 2.md:5  {long[:69].replace(chr(0x2028), '&#8232;')}...",
    ], result.stderr
    report = _run_package_inproc("diff", "v 1.md", "v\u00e9 2.md", "--json", cwd=tmp_path)
    (entry,) = json.loads(report.stdout)["text_outside_nodes"]
    assert entry["text"] == long.strip()


def test_text_outside_nodes_is_the_same_under_every_hash_seed(tmp_path: Path) -> None:
    for number in range(8):
        _write(tmp_path, f"old/{number}.md", _NODE.replace("A", f"A{number}"))
        _write(tmp_path, f"new/{number}.md", f"{_NODE.replace('A', f'A{number}')}\n## N\n\nx\n")
    env = {"PYTHONPATH": str(Path(__file__).parents[1])}
    outputs = {
        _run_package(
            "diff", "old", "new", "--json", cwd=tmp_path, env={**env, "PYTHONHASHSEED": seed}
        ).stdout
        for seed in ("0", "1", "2", "3")
    }
    assert len(outputs) == 1
    assert len(json.loads(outputs.pop())["text_outside_nodes"]) == 8


def test_a_parser_module_records_no_text_outside_nodes(tmp_path: Path) -> None:
    _write(tmp_path, "plug.py", _PLUGIN)
    _write(tmp_path, "old.txt", "b")
    env = {"PYTHONPATH": os.pathsep.join([str(Path(__file__).parents[1]), str(tmp_path)])}
    args = ["diff", "old.txt", "old.txt", "--parser", "plug"]
    result = _run_package(*args, "--json", cwd=tmp_path, env=env)
    assert json.loads(result.stdout)["text_outside_nodes"] is None, result.stderr
    lines = _run_package(*args, cwd=tmp_path, env=env).stdout.splitlines()
    assert lines[0] == "No changes."
    assert lines[-1] == "Text outside every node not compared: the --parser records none."


def _generated_document(rng: random.Random) -> tuple[str, list[str]]:
    """A document of random blocks, and the word that marks each prose block."""
    words: list[str] = []

    def word() -> str:
        words.append(f"w{len(words)}x")
        return words[-1]

    def declaration() -> str:
        name = word()
        return f"**Claim ({name}):** {name}."

    blocks = [
        lambda: f"{word()}.",
        declaration,
        lambda: "## Notes",
        lambda: f"## {declaration()}",
        lambda: f"### {declaration()}",
        lambda: f"- {word()}.",
        lambda: f"- {declaration()}",
        lambda: f"- {word()}.\n\n  {declaration()}\n\n  {word()}.",
        lambda: f"- {declaration()}\n\n  {word()}.\n\n  - {word()}.\n\n  - {declaration()}",
        lambda: f"- {word()}.\n  - {declaration()}\n- {word()}.",
        lambda: f"> {word()}.\n>\n> {declaration()}",
        lambda: f"> [meta: owner] x\n> {word()}.",
        lambda: f"| {word()} |\n| - |",
        lambda: f"<div>{word()}</div>",
        lambda: "```\ncode\n```",
        lambda: "<!-- comment -->",
        lambda: "---",
    ]
    text = "\n\n".join(rng.choice(blocks)() for _ in range(rng.randint(0, 12)))
    if text.startswith("---"):  # not front matter
        text = f"\n{text}"
    return f"{text}\n", words


def test_each_prose_block_is_in_a_node_or_can_be_listed() -> None:
    rng = random.Random(239)
    config = load_config(None)
    seen = {True: 0, False: 0}
    for _ in range(400):
        text, words = _generated_document(rng)
        blocks: list[TextBlock] = []
        _parse_text(text, "d.md", config, blocks)
        shown = "\n".join(
            lines for spans in node_lines(text, config).values() for _, _, lines in spans
        )
        headings = "\n".join(line for line in text.split("\n") if line.startswith("#"))
        for word in words:
            if word in headings:
                continue
            pattern = re.compile(rf"\b{word}\b")
            outside = any(b.outside and pattern.search(b.parts.replace(":", " ")) for b in blocks)
            assert bool(pattern.search(shown)) != outside, f"{word} in:\n{text}"
            seen[outside] += 1
    assert min(seen.values()) > 100, seen
