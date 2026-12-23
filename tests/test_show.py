"""`show`: the lines of a node's text, its edges and who cites it.

The expected ranges are written by hand from the scope rules (S8 [scope-stack]) and
from what belongs to a node (S15 [data-model], *Text digest*).
"""

from __future__ import annotations

import json
import random
import re
import string
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from _cli_helpers import (
    SAMPLES_DIR,
    WORKSPACE_DIR,
    _run_amalgam_inproc,
    _run_package,
    _run_package_inproc,
)

from prosedag.parsers.markdown_parser import (
    _parse_text,
    _read_document,
    load_config,
    node_lines,
)

_CONFIG = load_config(str(Path(__file__).parents[1] / "prosedag/parsers/graph_config.json"))
_A = "**Claim (A):** x."
_RUNNERS = [_run_package_inproc, _run_amalgam_inproc]


def _ranges(text: str) -> dict[str, list[tuple[int, int]]]:
    return {
        nid: [(start, end) for start, end, _ in spans]
        for nid, spans in node_lines(text, _CONFIG).items()
    }


# ---------------------------------------------------------------------------
# The line ranges
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, expected",
    [
        pytest.param(f"---\ntitle: x\n---\n\n{_A}\n", {"a": [(5, 5)]}, id="frontmatter"),
        pytest.param(
            "**Claim (A):** x\r\nmore\r\n\r\n**Claim (B):** y.\r\n",
            {"a": [(1, 2)], "b": [(4, 4)]},
            id="crlf",
        ),
        pytest.param("**Claim (A):** x\rmore\r", {"a": [(1, 2)]}, id="cr"),
        pytest.param(
            "**Claim (A):** x\x0cy\u2028z\n\tmore\n",
            {"a": [(1, 2)]},
            id="form-feed-and-line-separator-end-no-line",
        ),
        pytest.param(f"> {_A}\nlazy\n", {"a": [(1, 2)]}, id="lazy-line"),
        pytest.param(
            "## **Goal (G):** g.\n\n- **Claim (C):** c.\n\nBack to the goal.\n",
            {"g": [(1, 1), (5, 5)], "c": [(3, 3)]},
            id="paragraph-after-a-child",
        ),
        pytest.param(
            "## **Goal (G):** g.\n\n### Notes\n\ntext\n\n## Other\n\nafter\n",
            {"g": [(1, 5)]},
            id="heading-declaration-owns-deeper-untyped-headings",
        ),
        pytest.param(
            "- ```\n  code\n  ```\n\n  **Claim (A):** x.\n- plain item\n",
            {"a": [(1, 5)]},
            id="blocks-before-an-items-declaration",
        ),
        pytest.param(
            f"- > 1. {_A}\n  >    more\n\nafter\n",
            {"a": [(1, 2)]},
            id="containers-on-one-line",
        ),
        pytest.param(
            f"{_A}\n\n| a | b |\n|---|---|\n| 1 | 2 |\n", {"a": [(1, 5)]}, id="table"
        ),
        pytest.param(
            "**Goal (G):** g\n---\n\nbody\n", {"g": [(1, 4)]}, id="setext-declaration"
        ),
        pytest.param(f"{_A}\n\nTitle\n===\n\nrest\n", {"a": [(1, 1)]}, id="setext-ends-it"),
        pytest.param(
            f"{_A}\n\n```\ncode\n\n\n", {"a": [(1, 6)]}, id="fence-not-closed"
        ),
        pytest.param(
            f"- {_A}\n\n  ```\n  code\n\nafter\n", {"a": [(1, 5)]}, id="fence-not-closed-item"
        ),
        pytest.param(f"{_A}\n\n    code\n\n\n", {"a": [(1, 3)]}, id="indented-code"),
        pytest.param(
            f"{_A}\n\n<!-- note -->\n\n**Claim (B):** y.\n",
            {"a": [(1, 3)], "b": [(5, 5)]},
            id="html-comment-only",
        ),
        pytest.param(f"{_A}\n\n<div>\nh\n\n\n", {"a": [(1, 4)]}, id="html-block"),
        pytest.param(
            f"{_A}\n\n[ref: @claim:a]\n\n> [meta: owner] bob\n\n> [edge: supports] -> @x\n",
            {"a": [(1, 7)]},
            id="citation-metadata-and-edge-only-blocks",
        ),
        pytest.param(
            "## **Goal (G):** g.\n\n***\n\nmore\n\n[d]: /x\n\nend\n",
            {"g": [(1, 1), (5, 5), (9, 9)]},
            id="thematic-break-and-definition-split",
        ),
        pytest.param(f"> {_A}\n>\n> more\n", {"a": [(1, 3)]}, id="quote-markers-join"),
        pytest.param(f"> {_A}\n>\t\n> more\n", {"a": [(1, 3)]}, id="quote-marker-and-tab"),
        pytest.param(f"> {_A}\n>\n>\n\n", {"a": [(1, 1)]}, id="last-in-a-quote"),
        pytest.param(f"- {_A}\n\n\n\nz\n", {"a": [(1, 1)]}, id="last-in-a-list"),
        pytest.param(
            f"- {_A}\n\n  ### H\n\n  hidden\n", {"a": [(1, 1)]}, id="untyped-heading-in-item"
        ),
        pytest.param(
            f"{_A}\n\n- **Risk (C):** z.\n  more\n",
            {"a": [(1, 1)], "c": [(3, 4)]},
            id="child-in-a-list",
        ),
    ],
)
def test_node_lines(text: str, expected: dict[str, list[tuple[int, int]]]) -> None:
    found = {nid.split(":")[1]: spans for nid, spans in _ranges(text).items()}
    assert found == expected


def test_the_lines_are_as_the_parser_read_them(tmp_path: Path) -> None:
    path = tmp_path / "a.md"
    path.write_bytes(b"\xef\xbb\xbf- **Claim (A):** x\x00\r\n\r\n  > y\r\n")
    assert node_lines(_read_document(path), _CONFIG) == {
        "@claim:a": [(1, 3, "- **Claim (A):** x\ufffd\n\n  > y")]
    }


# ---------------------------------------------------------------------------
# The ranges against the digest
# ---------------------------------------------------------------------------

# A word that no rule reads as syntax: its replacement is letters only.
_WORD_RE = re.compile(r"[A-Za-z]{3,}")
# A header, brackets, a comment, a tag and a link destination: a change there is one
# of syntax, or of nothing.
_SYNTAX_RE = re.compile(
    r"\*\*[^*]*\([^*]*\)[^*]*:\*\*|<!--.*?(?:-->|$)|\[[^\]]*\](?:\([^)]*\))?|<[^>]*>"
)
# Lines where no word is plain text: definitions, fence openers and edge lines.
_NOT_PLAIN_RE = re.compile(r"^[ \t>*+\-\d.]*(?:\[|```|~~~)|<!--|-->")

_BLOCKS = [
    "**Claim (N{n}):** alpha beta\ngamma delta.",
    "## **Goal (N{n}):** alpha beta",
    "### Untyped heading words",
    "## Untyped title",
    "- **Risk (N{n}):** alpha beta\n  gamma delta",
    "- plain item words\n\n  more item words",
    "  - nested item words",
    "- ```\n  inside words\n  ```\n\n  **Scope (N{n}):** alpha beta",
    "> **Claim (N{n}):** alpha beta\nlazy words",
    "> quoted words\n>\n> second words",
    "- > 1. **Claim (N{n}):** alpha beta",
    "```\ncode words\n\nmore words\n```",
    "```\nunclosed words",
    "    indented words",
    "<div>\nmarkup words\n</div>",
    "<!-- comment words -->",
    "***",
    "[label{n}]: /target",
    "plain words here",
    "Setext words\n---",
    "**Claim (N{n}):** alpha\n===",
    "| head | words |\n|------|-------|\n| cell | words |",
    "[ref: @claim:n1]",
    "> [edge: supports] -> @claim:n1",
    "> [meta: owner] somebody",
]


def _generated(seed: int) -> str:
    rng = random.Random(seed)
    blocks = [rng.choice(_BLOCKS).format(n=n) for n in range(14)]
    return "".join(block + rng.choice(["\n\n", "\n\n", "\n"]) for block in blocks)


def _digests(text: str) -> dict[str, str | None]:
    ir = _parse_text(text, "a.md", _CONFIG)
    return {nid: ir.attrs[nid].text_digest for nid in ir.nodes}


def _letters(number: int) -> str:
    return "zq" + "".join(string.ascii_lowercase[int(d)] for d in str(number))


def _check_against_the_digest(text: str, rng: random.Random, words: int) -> int:
    """(a) no line is in two nodes; (b, c) a changed word changes no other node's
    digest; (d) a changed plain word changes its node's digest. The number of
    words tried."""
    before = _digests(text)
    owner: dict[int, str] = {}
    for nid, spans in node_lines(text, _CONFIG).items():
        for start, end, block in spans:
            assert len(block.split("\n")) == end - start + 1
            for row in range(start, end + 1):
                assert row not in owner, (row, owner[row], nid, text)
                owner[row] = nid
    lines = text.split("\n")
    front = 0
    if lines[0] == "---":
        front = lines.index("---", 1) + 1
    places = []
    for number, line in enumerate(lines[front:], front):
        syntax = [m.span() for m in _SYNTAX_RE.finditer(line)]
        places += [
            (number, m.start(), m.end())
            for m in _WORD_RE.finditer(line)
            if not any(a < m.end() and m.start() < b for a, b in syntax)
            and not _NOT_PLAIN_RE.search(line)
        ]
    chosen = rng.sample(places, min(words, len(places)))
    for count, (number, left, right) in enumerate(chosen):
        changed = list(lines)
        changed[number] = changed[number][:left] + _letters(count) + changed[number][right:]
        after = _digests("\n".join(changed))
        assert after.keys() == before.keys()
        differ = {nid for nid in before if before[nid] != after[nid]}
        mine = owner.get(number + 1)
        where = (number + 1, lines[number], text)
        assert differ == ({mine} if mine else set()), where
    return len(chosen)


def test_the_ranges_agree_with_the_digest_on_generated_documents() -> None:
    rng = random.Random(202)
    tried = sum(_check_against_the_digest(_generated(seed), rng, 12) for seed in range(250))
    assert tried > 2000


@pytest.mark.parametrize("path", sorted(SAMPLES_DIR.rglob("*.md")), ids=lambda p: p.name)
def test_the_ranges_agree_with_the_digest_on_the_samples(path: Path) -> None:
    _check_against_the_digest(_read_document(path), random.Random(202), 60)


# ---------------------------------------------------------------------------
# The command
# ---------------------------------------------------------------------------

_DOC = """\
**Goal (Speed) [@SPEED]:** Be fast.

## **Decision [Proposed] (Cache) [@CACHE]:** Cache answers [-> @SPEED (supports)].

> [meta: owner] ada
> [edge: supports] -> @SPEED

- **Risk (Stale):** Old answers [-> @CACHE (threatens)].

It stays small [ref: @CACHE].
"""
_OTHER = "See [ref: a.md#@decision:cache].\n\n**Claim (Far):** f [ref: @CACHE].\n"


def _folder(tmp_path: Path) -> Path:
    (tmp_path / "a.md").write_text(_DOC, encoding="utf-8")
    (tmp_path / "b.md").write_text(_OTHER, encoding="utf-8")
    return tmp_path


def _place(file: str | None, line: int | None) -> dict[str, Any]:
    return {"file": file, "line": line}


@pytest.mark.parametrize("run", [*_RUNNERS, _run_package])
@pytest.mark.parametrize("node", ["@decision:cache", "@CACHE", "a.md#@decision:cache"])
def test_show_json(tmp_path: Path, run: Callable[..., Any], node: str) -> None:
    proc = run(".", "show", node, "--json", cwd=_folder(tmp_path))
    assert (proc.returncode, proc.stderr) == (0, "")
    report = json.loads(proc.stdout)
    assert list(report) == ["node", "text", "children", "edges_in", "edges_out", "cited_by"]
    assert list(report["node"].items()) == list(
        {
            "id": "@decision:cache",
            "type": "Decision",
            "topic": "Cache",
            "qualifier": "Proposed",
            "aliases": ["@CACHE"],
            "metadata": {"owner": "ada"},
            "file": "a.md",
            "line": 3,
        }.items()
    )
    lines = _DOC.split("\n")
    assert report["text"] == [
        {"start": 3, "end": 6, "text": "\n".join(lines[2:6])},
        {"start": 10, "end": 10, "text": lines[9]},
    ]
    assert report["children"] == ["@risk:stale"]
    edges = {
        key: [
            (e["relation"], e["node"]["id"], e["node"]["type"], e["file"], e["line"])
            for e in report[key]
        ]
        for key in ("edges_in", "edges_out")
    }
    assert edges == {
        "edges_in": [("threatens", "@risk:stale", "Risk", "a.md", 8)],
        # The first of the two places of the edge.
        "edges_out": [("supports", "@goal:speed", "Goal", "a.md", 3)],
    }
    assert list(report["edges_in"][0]) == ["relation", "node", "file", "line"]
    assert list(report["edges_in"][0]["node"]) == ["id", "type", "topic", "file", "line"]
    refs = json.loads(run(".", "refs", "--json", cwd=tmp_path).stdout)["citations"]
    assert report["cited_by"] == [c for c in refs if c["resolved"] == "@decision:cache"]
    assert [(c["file"], c["line"], c["source"]) for c in report["cited_by"]] == [
        ("a.md", 8, "@risk:stale"),  # typed: an edge too
        ("a.md", 10, "@decision:cache"),  # itself
        ("b.md", 1, "b.md:root"),  # from outside any node
        ("b.md", 3, "@claim:far"),
    ]


@pytest.mark.parametrize("run", _RUNNERS)
def test_show_text(tmp_path: Path, run: Callable[..., Any]) -> None:
    proc = run(".", "show", "@CACHE", cwd=_folder(tmp_path))
    assert (proc.returncode, proc.stderr) == (0, "")
    assert proc.stdout == """\
id: @decision:cache
type: Decision
topic: Cache
qualifier: Proposed
aliases: @CACHE
metadata owner: ada
declared: a.md:3
text:
   3  ## **Decision [Proposed] (Cache) [@CACHE]:** Cache answers [-> @SPEED (supports)].
   4
   5  > [meta: owner] ada
   6  > [edge: supports] -> @SPEED
  10  It stays small [ref: @CACHE].
children:
  @risk:stale
edges in:
  @risk:stale --(threatens)--> @decision:cache  a.md:8
edges out:
  @decision:cache --(supports)--> @goal:speed  a.md:3
cited by:
  a.md:8  @risk:stale cites @CACHE
  a.md:10  @decision:cache cites @CACHE
  b.md:1  b.md:root cites a.md#@decision:cache
  b.md:3  @claim:far cites @CACHE
"""


@pytest.mark.parametrize("run", _RUNNERS)
def test_show_leaves_out_empty_sections_and_writes_one_line_per_line(
    tmp_path: Path, run: Callable[..., Any]
) -> None:
    (tmp_path / "a.md").write_text("**Claim (A):** x\u2028y\x0cz\n", encoding="utf-8")
    proc = run("a.md", "show", "@claim:a", cwd=tmp_path)
    assert proc.stdout == (
        "id: @claim:a\ntype: Claim\ntopic: A\ndeclared: a.md:1\ntext:\n"
        "  1  **Claim (A):** x&#8232;y&#12;z\n"
    )


def test_show_takes_the_edges_of_containment_as_written_nowhere(tmp_path: Path) -> None:
    proc = _run_package_inproc(
        str(SAMPLES_DIR / "recipe.md"), "show", "@risk:cracked-tops", "--json"
    )
    (edge,) = json.loads(proc.stdout)["edges_in"]
    assert (edge["relation"], edge["file"], edge["line"]) == ("contains", None, None)


@pytest.mark.parametrize("run", _RUNNERS)
@pytest.mark.parametrize(
    "document, node",
    [
        (".", "@claim:none"),
        (".", "@dup"),  # an alias of two nodes
        (".", "b.md#@decision:cache"),  # the wrong file
        ("none.md", "@CACHE"),
    ],
)
def test_show_fails_as_ancestors_does(
    tmp_path: Path, run: Callable[..., Any], document: str, node: str
) -> None:
    _folder(tmp_path)
    (tmp_path / "c.md").write_text(
        "**Claim (One) [@dup]:** 1.\n\n**Claim (Two) [@dup]:** 2.\n", encoding="utf-8"
    )
    show = run(document, "show", node, cwd=tmp_path)
    ancestors = run(document, "ancestors", node, cwd=tmp_path)
    assert show.returncode == ancestors.returncode == 1
    assert (show.stdout, show.stderr) == (ancestors.stdout, ancestors.stderr)


# Edges written in another order than the one show gives, two of one pair, and
# children whose IDs do not sort as they are written.
_ORDER = """\
**Claim (Hub):** h [-> @claim:zed (supports); @claim:zed (refines); @claim:mid (supports)].

- **Risk (Zulu):** z.
- **Risk (Alpha):** a.

**Claim (Yak):** y [-> @claim:hub (supports); @claim:hub (refines)].

**Claim (Bee):** b [-> @claim:hub (supports)].

**Claim (Zed):** z.

**Claim (Mid):** m.
"""


def test_show_orders_edges_by_node_then_relation_and_children_as_written(
    tmp_path: Path,
) -> None:
    (tmp_path / "a.md").write_text(_ORDER, encoding="utf-8")
    proc = _run_package_inproc("a.md", "show", "@claim:hub", "--json", cwd=tmp_path)
    report = json.loads(proc.stdout)
    assert report["children"] == ["@risk:zulu", "@risk:alpha"]
    assert [(e["node"]["id"], e["relation"]) for e in report["edges_in"]] == [
        ("@claim:bee", "supports"),
        ("@claim:yak", "refines"),
        ("@claim:yak", "supports"),
    ]
    assert [(e["node"]["id"], e["relation"]) for e in report["edges_out"]] == [
        ("@claim:mid", "supports"),
        ("@claim:zed", "refines"),
        ("@claim:zed", "supports"),
        ("@risk:alpha", "contains"),
        ("@risk:zulu", "contains"),
    ]


# A parser whose names hold line breaks.
_BROKEN_NAMES_PARSER = """\
from types import SimpleNamespace


def parse(path, config=None):
    def attr(**fields):
        return SimpleNamespace(source_file="f\\nile.md", line=1, **fields)

    return SimpleNamespace(
        nodes={"a", "o\\nther"},
        edges=[("o\\nther", "a", "in\\nrel"), ("a", "o\\nther", "out\\nrel")],
        edge_sites=[("o\\nther", "a", "in\\nrel", 2), ("a", "o\\nther", "out\\nrel", 3)],
        attrs={
            "a": attr(aliases=["al\\nias"], children_ids=["ch\\nild"]),
            "o\\nther": attr(aliases=[]),
        },
        refs={"al\\nias": [(4, "o\\nther")]},
    )
"""


@pytest.mark.parametrize("run", _RUNNERS)
def test_show_writes_each_name_of_a_parser_on_one_line(
    tmp_path: Path, run: Callable[..., Any]
) -> None:
    (tmp_path / "brokenparser.py").write_text(_BROKEN_NAMES_PARSER, encoding="utf-8")
    (tmp_path / "a.md").write_text("", encoding="utf-8")
    env = {"PYTHONPATH": str(tmp_path)}
    proc = run("a.md", "--parser", "brokenparser", "show", "a", cwd=tmp_path, env=env)
    assert (proc.returncode, proc.stderr) == (0, "")
    assert proc.stdout == """\
id: a
aliases: al&#10;ias
declared: f&#10;ile.md:1
text: none, this --parser records no text
children:
  ch&#10;ild
edges in:
  o&#10;ther --(in&#10;rel)--> a  f&#10;ile.md:2
edges out:
  a --(out&#10;rel)--> o&#10;ther  f&#10;ile.md:3
cited by:
  f&#10;ile.md:4  o&#10;ther cites al&#10;ias
"""


@pytest.mark.parametrize(
    "children, expected",
    [
        ('"xyz"', []),
        ("7", []),
        ("None", []),
        ('("b", 1)', ["b", "1"]),
        ('{"b", "c", "a"}', ["a", "b", "c"]),
    ],
)
def test_show_takes_children_only_from_a_collection(
    tmp_path: Path, children: str, expected: list[str]
) -> None:
    # One module name per case: an imported module is kept.
    name = f"childparser{len(expected)}{sum(map(ord, children))}"
    (tmp_path / f"{name}.py").write_text(
        "from types import SimpleNamespace\n\n\n"
        "def parse(path, config=None):\n"
        f"    attr = SimpleNamespace(aliases=[], children_ids={children})\n"
        '    return SimpleNamespace(nodes={"a"}, edges=[], attrs={"a": attr})\n',
        encoding="utf-8",
    )
    (tmp_path / "a.md").write_text("", encoding="utf-8")
    env = {"PYTHONPATH": str(tmp_path)}
    args = ("a.md", "--parser", name, "show", "a", "--json")
    proc = _run_package_inproc(*args, cwd=tmp_path, env=env)
    assert (proc.returncode, proc.stderr) == (0, "")
    assert json.loads(proc.stdout)["children"] == expected


def test_show_of_a_workspace_sample() -> None:
    proc = _run_package_inproc(str(WORKSPACE_DIR), "show", "@risk:stale-keys", "--json")
    assert [(s["start"], s["end"]) for s in json.loads(proc.stdout)["text"]] == [(19, 20)]


# A parser that records no text, and little else.
_BARE_PARSER = """\
from pathlib import Path
from types import SimpleNamespace


def parse(path, config=None):
    attr = SimpleNamespace(source_file=Path(path), aliases=[], metadata="m")
    return SimpleNamespace(
        nodes={"a", "b"}, edges=[("a", "b", "supports")], attrs={"a": attr},
        refs={"a": [(1, "b")]},
    )
"""


@pytest.mark.parametrize("run", _RUNNERS)
@pytest.mark.parametrize("node", ["a", "b"])
def test_show_with_another_parser(
    tmp_path: Path, run: Callable[..., Any], node: str
) -> None:
    (tmp_path / "bareparser.py").write_text(_BARE_PARSER, encoding="utf-8")
    (tmp_path / "a.md").write_text("", encoding="utf-8")
    env = {"PYTHONPATH": str(tmp_path)}
    args = ("a.md", "--parser", "bareparser", "show", node)
    proc = run(*args, "--json", cwd=tmp_path, env=env)
    assert (proc.returncode, proc.stderr) == (0, "")
    report = json.loads(proc.stdout)
    assert report["text"] is None and report["children"] == []
    assert report["node"] == {
        "id": node, "type": None, "topic": None, "qualifier": None,
        "aliases": [] if node == "a" else None, "metadata": None,
        "file": "a.md" if node == "a" else None, "line": None,
    }  # fmt: skip
    (edge,) = report["edges_out" if node == "a" else "edges_in"]
    assert (edge["file"], edge["line"]) == (None, None)
    text = run(*args, cwd=tmp_path, env=env)
    assert (text.returncode, text.stderr) == (0, "")
    assert "text: none, this --parser records no text\n" in text.stdout


def test_show_is_the_same_under_every_hash_seed(tmp_path: Path) -> None:
    _folder(tmp_path)
    outputs = {
        _run_package(".", "show", "@CACHE", "--json", cwd=tmp_path, env={"PYTHONHASHSEED": s}).stdout
        for s in ("0", "1", "2", "3")
    }
    assert len(outputs) == 1
