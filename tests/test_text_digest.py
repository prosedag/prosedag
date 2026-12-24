"""The text digest of a node (S15 [data-model], Text digest), which diff compares."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import random
import re
from collections.abc import Callable
from pathlib import Path

import pytest
from _cli_helpers import _run_amalgam_inproc, _run_package, _run_package_inproc
from markdown_it import MarkdownIt
from test_parser_contract import _unclosed_openers_ratio

from prosedag.ir import GraphIR, NodeAttr, bind_targets, merge
from prosedag.parsers import markdown_parser
from prosedag.parsers.markdown_parser import parse


def _parse(tmp_path: Path, text: str, name: str = "d.md") -> GraphIR:
    path = tmp_path / name
    path.write_bytes(text.encode("utf-8"))
    return parse(str(path))


def _digests(tmp_path: Path, text: str) -> dict[str, str | None]:
    ir = _parse(tmp_path, text)
    return {nid: ir.attrs[nid].text_digest for nid in sorted(ir.nodes)}


def _claim(tmp_path: Path, body: str) -> str | None:
    return _digests(tmp_path, f"**Claim (A):** {body}\n")["@claim:a"]


@pytest.mark.parametrize(
    "old,new",
    [
        ("text [-> @claim:x].", "text."),
        ("text\n[-> @claim:x].", "text."),
        ("text [ref: @claim:x] [-> @claim:y (supports)].", "text."),
        ("text *[-> @claim:x]*.", "text."),
        ("text [-> @claim:x](u).", "text."),
        ("text [see [-> @claim:x]](u).", "text [see](u)."),
        ("text <!-- a comment -->.", "text."),
        ("a\nb  \nc\\\nd", "a b c d"),
        ("a   b", "a b"),
        ("a &amp; b \\*", "a & b &#42;"),
        ("*a* __b__", "a b"),
        ("x\n\n[-> @claim:x]", "x"),
        ("x\n\n- [ref: @claim:x]", "x"),
        ("x\n\n> [meta: status] open", "x"),
        ("x\n\n> [edge: supports] -> @claim:x", "x"),
        ("x\n\n> y\n> [meta: status] open\n> z", "x\n\ny z"),
        ("x\n\n- y\n\n* z", "x\n\ny\n\nz"),
        ("x\n\n> y", "x\n\ny"),
        ("x\n\n<!-- a comment -->", "x"),
        ("x\u00a0\n\n\u00a0y &nbsp;", "x\n\ny"),
        ("\u00a0x [l](u)\u00a0", "x [l](u)"),
        ("x\n\n<div>\n<!-- a comment -->\ny\n</div>", "x\n\n<div>\ny\n</div>"),
        ("x\n\n```\na\n```", "x\n\n    a"),
        ("x\r\ny\r\n\r\n```\r\na\r\n```", "x\ny\n\n```\na\n```"),
        ("x\n\n- y\n\n  z", "x\n\ny\n\nz"),
    ],
)
def test_no_change_of_text(tmp_path: Path, old: str, new: str) -> None:
    assert _claim(tmp_path, old) == _claim(tmp_path, new)


@pytest.mark.parametrize(
    "old,new",
    [
        ("x\n\ny", "x y"),
        ("x y\n\nz", "x\n\ny z"),
        ("x y", "x\n\n```\ny\n```"),
        ("x `a` b", "x a b"),
        ("x `a  b`", "x `a b`"),
        ("x\n\n```\na  b\n```", "x\n\n```\na b\n```"),
        ("x\n\n```py\na\n```", "x\n\n```sh\na\n```"),
        ("x [l](u)", "x [l](v)"),
        ("x [l](u)", "x l u"),
        ("x [l](u 'a')", "x [l](u 'b')"),
        ("x [a b](u)", "x a [b](u)"),
        ("x ![l](u)", "x ![m](u)"),
        ("x ![l](u)", "x ![l](v)"),
        ("x <http://a.example>", "x http://a.example"),
        ("x <b>y</b>", "x y"),
        ("x\n\n<div>y</div>", "x\n\n<div>z</div>"),
        ("x [-> not a target]", "x"),
        ("x `[-> @claim:y]`", "x"),
        ("x [-> @claim:y", "x"),
    ],
)
def test_a_change_of_text(tmp_path: Path, old: str, new: str) -> None:
    assert _claim(tmp_path, old) != _claim(tmp_path, new)


def test_the_digest_is_the_documented_one(tmp_path: Path) -> None:
    # 'p1:a|' then 'f0:k2:b\n|', and a node with no text
    digests = _digests(tmp_path, "**Claim (A):** a\n\n```\nb\n```\n\n**Claim (E):**\n")
    assert digests == {"@claim:a": "v1:7651dd06a5f31fcb", "@claim:e": "v1:e3b0c44298fc1c14"}


def test_frontmatter_is_no_text(tmp_path: Path) -> None:
    text = "**Claim (A):** a\n"
    assert _digests(tmp_path, f"---\ntitle: t\n---\n{text}") == _digests(tmp_path, text)


# Every place a word can stand, each word once. The value is the node a citation
# written there would have as its source, None for text that belongs to no node.
_PLACES = """\
w01 before any node.

## **Goal (G):** w02

w03 lead paragraph of the section.

### w04 untyped deeper heading

w05 still the section.

**Claim (P):** w06

- **Risk (R):** w07

  w08 second paragraph of the item.

  ```w09
  w10
  ```

  - nested w11

w12 after the list, still the lead.

> **Claim (Q):** w13
>
> w14 quoted [w15](http://w16.example "w17") ![w18](w19.png) `w20` <b title="w21">w22</b>

| w23 | w24 |
| --- | --- |
| w25 | w26 |

    w27 indented code

<div>
w28
</div>

## w29 introduction of the next section

w30 belongs to nobody.

- item with no node: w31

  **Claim (K):** w32

  w33 after the nested child.

## **Goal (H):** w34

**Claim (S):** w35

---

w36 after the break, the section again.
"""

_OWNERS = {
    "@goal:g": ["w02", "w03", "w04", "w05"],
    "@claim:p": ["w06", "w12"],
    "@risk:r": ["w07", "w08", "w09", "w10", "w11"],
    "@claim:q": [f"w{n}" for n in range(13, 29)],
    "@claim:k": ["w32", "w33"],
    "@goal:h": ["w34", "w36"],
    "@claim:s": ["w35"],
    None: ["w01", "w29", "w30", "w31"],
}


def _changed(old: dict[str, str | None], new: dict[str, str | None]) -> list[str]:
    assert old.keys() == new.keys()
    return [n for n in old if old[n] != new[n]]


@pytest.mark.parametrize("owner,word", [(o, w) for o, words in _OWNERS.items() for w in words])
def test_one_changed_word_changes_the_digest_of_its_node(
    tmp_path: Path, owner: str | None, word: str
) -> None:
    changed = _changed(
        _digests(tmp_path, _PLACES), _digests(tmp_path, _PLACES.replace(word, "other"))
    )
    assert changed == ([owner] if owner else [])


# Blocks for generated documents. '{a}' is a word in prose, where a probe citation
# shows the source of the block; the other words stand in the same scope.
_BLOCKS = [
    "{a} plain paragraph {b}.",
    "## {a} heading {b}",
    "### {a} heading",
    "## **Goal (G{n}):** {a} {b}",
    "**Claim (C{n}):** {a} {b}",
    "- **Risk (R{n}):** {a}\n\n  {b} more\n\n  ```\n  {c}\n  ```",
    "- {a} item\n  - {b} nested\n- **Claim (L{n}):** x",
    "> {a} quoted `{b}`\n> [{c}](u)",
    "{a}\n\n```\n{b}\n```",
    "{a}\n\n| {b} | x |\n| --- | --- |\n| y | {c} |",
    "{a}\n\n<p>{b}</p>",
    "---\n\n{a}",
]


@pytest.mark.parametrize("seed", range(6))
def test_generated_documents(tmp_path: Path, seed: int) -> None:
    rng = random.Random(seed)
    chunks: list[tuple[str, list[str]]] = []
    for n in range(14):
        words = {k: f"q{n}{k}z" for k in "abc"}
        block = rng.choice(_BLOCKS).format(n=n, **words)
        chunks.append((block, [w for w in words.values() if w in block]))
    text = "Start.\n\n" + "\n\n".join(block for block, _ in chunks) + "\n"
    old = _digests(tmp_path, text)
    for _, placed in chunks:
        probed = _parse(tmp_path, text.replace(placed[0], f"{placed[0]} [ref: @probe]", 1))
        ((_, source),) = probed.refs["@probe"]
        owner = [source] if source in old else []
        for word in placed:
            assert _changed(old, _digests(tmp_path, text.replace(word, "other"))) == owner, word


@pytest.mark.parametrize(
    "old,new",
    [
        ("> [meta: status] see [the\n> doc](u.md)", "> [meta: status] see [the\n> paper](u.md)"),
        ("> [meta: status] see [the\n> doc](u.md)", "> [meta: status] see [the\n> doc](v.md)"),
        ("> [meta: status] v `one\n> two` tail", "> [meta: status] v `one\n> three` tail"),
        ("> [meta: status] v `one\n> two` tail", "> [meta: status] v `one\n> two` end"),
        ("> [meta: status] v ![one\n> two](i.png)", "> [meta: status] v ![one\n> two](j.png)"),
        ("> [meta: status] v <b\n> title='x'>", "> [meta: status] v <b\n> title='y'>"),
        ("> [meta: status] v *one\n> two*", "> [meta: status] v *one\n> three*"),
        ("> [edge: supports] -> @claim:x\n> one [a\n> *b*](u)", "> [edge: supports] -> @claim:x\n> one [a\n> *c*](u)"),
        ("> x `one\n> [meta: status] two` y", "> x `one\n> [meta: status] three` y"),
        ("> x [one\n> [meta: status] v](u)", "> x [one\n> [meta: status] v](w)"),
        ("> x [one\n> [meta: status] v](u)", "> x [two\n> [meta: status] v](u)"),
        ("<script>\nvar s = \"<!--\";\nrun(1);\n</script>", "<script>\nvar s = \"<!--\";\nrun(2);\n</script>"),
        ("<div>\n<script>\nvar s = \"<!-- -->\";\n</script>\n</div>", "<div>\n<script>\nvar s = \"<!--x -->\";\n</script>\n</div>"),
        ("<div title=\"<!-- a -->\">\nx\n</div>", "<div title=\"<!-- b -->\">\nx\n</div>"),
        ("<div>\n<?p <!-- a --> ?>\n</div>", "<div>\n<?p <!-- b --> ?>\n</div>"),
        ("<div>\n<![CDATA[ <!-- a --> ]]>\n</div>", "<div>\n<![CDATA[ <!-- b --> ]]>\n</div>"),
        ("<div>\n<?p <!-- a -->\n</div>", "<div>\n<?p <!-- b -->\n</div>"),
        ("<div>\n<!-- open\none\n</div>", "<div>\n<!-- open\ntwo\n</div>"),
        ("x\u00a0y", "x y"),
        ("```a&amp;b\n```", "```a&b\n```"),
    ],
)
def test_a_change_of_text_beside_syntax(tmp_path: Path, old: str, new: str) -> None:
    assert _claim(tmp_path, f"a.\n\n{old}") != _claim(tmp_path, f"a.\n\n{new}")


@pytest.mark.parametrize("opener", ["<?", "<![CDATA[", "<!--", "<script "])
def test_html_with_openers_that_nothing_closes_is_read_in_linear_time(opener: str) -> None:
    scan = markdown_parser._without_comments
    text = opener * 500
    assert scan(f"<!--c-->{text}") == text
    assert _unclosed_openers_ratio(lambda html: scan(f"<!--c-->{html}"), text) < 4


@pytest.mark.parametrize(
    "old,new",
    [
        ("> [meta: status] `v` [a](u) <b> ![i](j) <!-- c -->\n> more", "> more"),
        ("> word\n> [meta: status] <!-- c -->\n> end", "> word end"),
        ("> [meta: status] v `one\n> two` tail", "> `one\n> two` tail"),
        ("x [-> @claim:x, <http://a.example/long/path>].", "x."),
        ("[a](u 'one\ntwo')", "[a](u 'one two')"),
        ("![a <!-- c -->.](u)", "![a.](u)"),
        ("<div>\nx <!-- c -->\n</div>", "<div>\nx\n</div>"),
    ],
)
def test_no_change_of_text_beside_syntax(tmp_path: Path, old: str, new: str) -> None:
    assert _claim(tmp_path, f"a.\n\n{old}") == _claim(tmp_path, f"a.\n\n{new}")


def _spec_digest(body: str) -> str:
    """S15 [data-model], *Text digest*, written again from its text alone, for the
    text of one node: paragraphs, emphasis, code spans and blocks, links, images,
    citations and lists. Form lines are taken out of body by the caller."""
    blocks = []

    def parts_of(tokens: list) -> list[tuple[str, str]]:
        parts: list[tuple[str, str]] = []
        text = ""
        links: list = []

        def flush() -> None:
            nonlocal text
            kept = re.sub(r"[ \t\n]*\[(?:->|ref:) @[a-z:]+\]", "", text)
            kept = re.sub(r"[ \t\n]+", " ", kept)
            if kept:
                parts.append(("p", kept))
            text = ""

        for t in tokens:
            title = re.sub(r"[ \t\n]+", " ", t.attrGet("title") or "")
            if t.type == "text":
                text += t.content
            elif t.type in ("softbreak", "hardbreak"):
                text += " "
            elif t.type == "code_inline":
                flush()
                parts.append(("c", t.content))
            elif t.type == "link_open":
                flush()
                parts.append(("[", ""))
                links.append((t.attrGet("href"), title))
            elif t.type == "link_close":
                flush()
                href, of_link = links.pop()
                parts.extend([("d", href), ("t", of_link)])
            elif t.type == "image":
                flush()
                alt = "".join(c.content or (" " if "break" in c.type else "") for c in t.children)
                alt = re.sub(r"[ \t\n]+", " ", alt)
                parts.extend([("i", t.attrGet("src")), ("a", alt), ("t", title)])
        flush()
        for end, strip in ((0, str.lstrip), (-1, str.rstrip)):
            if parts and parts[end][0] == "p":
                parts[end] = ("p", strip(parts[end][1]))
        return [(kind, value) for kind, value in parts if value or kind != "p"]

    for t in MarkdownIt("commonmark").parse(body):
        if t.type == "inline":
            blocks.append(parts_of(t.children or []))
        elif t.type == "fence":
            blocks.append([("f", t.info.strip()), ("k", t.content)])
    data = "".join(
        "".join(f"{kind}{len(value)}:{value}" for kind, value in block) + "|"
        for block in blocks
        if block
    )
    return "v1:" + hashlib.sha256(data.encode()).hexdigest()[:16]


# Pieces of generated text: (as written, without the own text of its form lines).
_SAME = [
    "one", "*two*", "**three *four***", "`five`", "`six\nseven`", "[eight\nnine](u 'T\nU')",
    "![ten *eleven*](i.png)", "[*twelve* `13`](v)", "a &amp; b", "[-> @claim:x]",
    "[ref: @claim:y]", "*[-> @claim:x]*", "\\*", "end\\\nnext",
]
_QUOTED = [
    ("> [meta: k] v\n> one two", "> one two"),
    ("> one\n> [meta: k] `v` [a](u) *b* <i> ![c](d)\n> two", "> one\n> two"),
    ("> [meta: k] v `one\n> two` tail", "> `one\n> two` tail"),
    ("> [meta: k] v [one\n> two *three*](u)", "> [two *three*](u)"),
    ("> [meta: k] v ![one\n> two](i)", "> ![one\n> two](i)"),
    ("> [meta: k] v *one\n> two* three", "> two three"),
    ("> [edge: supports] -> @claim:x\n> one [two\n> three](u)", "> one [two\n> three](u)"),
]


@pytest.mark.parametrize("seed", range(20))
def test_the_digest_of_generated_text_follows_the_specification(
    tmp_path: Path, seed: int
) -> None:
    rng = random.Random(seed)
    written, plain = [], []
    for _ in range(8):
        words = " ".join(rng.choices(_SAME, k=rng.randint(1, 5)))
        indented = words.replace("\n", "\n  ")
        block = rng.choice(
            [(f"x {words}",) * 2, (f"- x {indented}",) * 2, (f"```py\n{words}\n```",) * 2, *_QUOTED]
        )
        written.append(block[0])
        plain.append(block[1])
    assert _claim(tmp_path, "a.\n\n" + "\n\n".join(written)) == _spec_digest(
        "a.\n\n" + "\n\n".join(plain)
    )


def test_merge_binding_and_json_keep_the_digest(tmp_path: Path) -> None:
    a = _parse(tmp_path, "**Claim (A):** a\n", "a.md")
    b = _parse(tmp_path, "**Claim (B):** b\n", "b.md")
    bound = bind_targets(merge([a, b]))
    digests = {n: bound.attrs[n].text_digest for n in bound.nodes}
    assert None not in digests.values() and len(set(digests.values())) == 2
    read = GraphIR.from_json(bound.to_json())
    assert {n: read.attrs[n].text_digest for n in read.nodes} == digests


def test_json_without_the_field_reads_as_null() -> None:
    ir = GraphIR.from_json('{"nodes": ["@a"], "edges": [], "attrs": {"@a": {"type": "Claim"}}}')
    assert ir.attrs["@a"].text_digest is None


def test_an_attr_without_the_attribute_exports_null() -> None:
    attr = NodeAttr(type="Claim")
    del attr.__dict__["text_digest"]
    older = dataclasses.make_dataclass("Older", [("type", str)])("Claim")
    for value in (attr, older):
        ir = GraphIR(nodes={"@a"}, attrs={"@a": value})
        assert json.loads(ir.to_json())["attrs"]["@a"]["text_digest"] is None


_OLD = """\
**Claim (A):** first. [-> @claim:b (supports)]

**Claim (B):** second.

**Claim (C):** third.

**Claim (D) [@D]:** fourth.
"""

_NEW = """\
**Claim (A):** first, reworded. [-> @claim:b (supports)]

**Claim (B):** second, reworded.

**Claim (C):** third, reworded. [-> @claim:b (refutes)]

**Claim (E) [@D]:** fourth, reworded.
"""


@pytest.mark.parametrize(
    "run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"]
)
def test_diff_reports_changed_text(run: Callable, tmp_path: Path) -> None:
    (tmp_path / "old.md").write_text(_OLD, encoding="utf-8")
    (tmp_path / "new.md").write_text(_NEW, encoding="utf-8")
    report = json.loads(run("diff", "old.md", "new.md", "--json", cwd=tmp_path).stdout)
    changes = {n["id"]: n["changes"] for n in report["nodes_changed"]}
    assert changes["@claim:a"] == [{"field": "text"}]
    assert {"field": "text"} in changes["@claim:e"]  # a renamed node
    # A new edge to B, or from C, takes both out of the list.
    assert [n["id"] for n in report["text_changed_edges_not"]] == ["@claim:a", "@claim:e"]
    assert report["text_not_compared"] == {"count": 0, "nodes": []}
    dependents = {d["node"] for d in report["dependents"]}
    assert "@claim:b" in dependents
    text = run("diff", "old.md", "new.md", cwd=tmp_path).stdout
    assert "  @claim:a  (new.md:1)\n    text: changed\n" in text
    assert "Text changed, edges not (2):\n  @claim:a  (new.md:1)\n" in text
    assert "not compared" not in text


_PARSER = """\
from prosedag.ir import GraphIR, NodeAttr

def parse(path, config=None):
    with open(path, encoding="utf-8") as f:
        words = f.read().split()
    digest = words[0] if words else None
    return GraphIR(nodes={"@a"}, attrs={"@a": NodeAttr(type="Claim", text_digest=digest)})
"""


@pytest.mark.parametrize(
    "old,new,skipped,changed",
    [
        ("", "", 1, False),
        ("v1:aa", "", 1, False),
        ("", "v1:aa", 1, False),
        ("v1:aa", "v2:bb", 1, False),
        ("v1:aa", "v1:aa", 0, False),
        ("v1:aa", "v1:bb", 0, True),
    ],
)
def test_digests_that_cannot_be_compared(
    tmp_path: Path, old: str, new: str, skipped: int, changed: bool
) -> None:
    (tmp_path / "p.py").write_text(_PARSER, encoding="utf-8")
    (tmp_path / "old.md").write_text(old, encoding="utf-8")
    (tmp_path / "new.md").write_text(new, encoding="utf-8")
    args = ("--parser", "p", "diff", "old.md", "new.md")
    env = {"PYTHONPATH": f"{Path(__file__).parent.parent}:{tmp_path}"}
    result = _run_package(*args, "--json", cwd=tmp_path, env=env)
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["changed"] is changed
    assert report["text_not_compared"] == {"count": skipped, "nodes": ["@a"] * skipped}
    text = _run_package(*args, cwd=tmp_path, env=env).stdout.splitlines()
    if not changed:
        assert text[0] == "No changes."
        assert len(text) == 2 + skipped
    # The last line says that no text outside every node was compared.
    assert bool(skipped) == bool(re.match("Text not compared for 1 ", text[-2]))


def test_digests_of_several_files_do_not_depend_on_the_hash_seed(tmp_path: Path) -> None:
    folder = tmp_path / "docs"
    folder.mkdir()
    (folder / "a.md").write_text(_PLACES, encoding="utf-8")
    (folder / "b.md").write_text(_OLD, encoding="utf-8")
    outputs = {
        _run_package("docs", "export", "--format", "json", cwd=tmp_path, env={"PYTHONHASHSEED": seed}).stdout
        for seed in ("0", "1", "2")
    }
    (output,) = outputs
    attrs = json.loads(output)["attrs"]
    assert all(a["text_digest"].startswith("v1:") for a in attrs.values())
    assert len(attrs) == 12
