"""export --format markdown: the document without its proseDAG syntax."""

from __future__ import annotations

import json
import random
import subprocess
import sys
from pathlib import Path

import pytest
from _cli_helpers import _AMALGAM_ENV, _PACKAGE_ENV, ROOT

from prosedag.parsers.markdown_clean import (
    _SHAPE_MD,
    CleanError,
    _offsets_in_source,
    _place_inline,
    _verify,
    apply_spans,
    clean_spans,
)
from prosedag.parsers.markdown_parser import load_config, walk_document

_CONFIG = load_config(None)


def _clean(source: str, headers: str = "keep", config: dict | None = None) -> str:
    """The clean text of *source*, checked: nothing left to read, and a second run
    changes nothing."""
    cfg = load_config(config) if config else _CONFIG
    out = apply_spans(source, clean_spans(source, cfg, headers))
    walker = walk_document(out.replace("\r\n", "\n"), "d.md", cfg, lenient=True)
    ir = walker.walk()
    assert not (ir.nodes or ir.edges or ir.refs or walker.meta_settings), out
    assert apply_spans(out, clean_spans(out, cfg, headers)) == out
    return out


@pytest.mark.parametrize(
    "source, keep, drop",
    [
        pytest.param(
            "**Decision (Use Postgres) [@DB]:** We chose it.\n",
            "**Use Postgres:** We chose it.\n",
            "We chose it.\n",
            id="topic-and-alias",
        ),
        pytest.param(
            "**Sub-question [Formal] (c (d)) [@A] [@B.1]:** x.\n",
            "**c (d):** x.\n",
            "x.\n",
            id="nested-parentheses",
        ),
        pytest.param("**Claim (x)**: y.\n", "**x**: y.\n", "y.\n", id="colon-outside"),
        pytest.param(
            "**Claim&#10;(x)&NewLine;[@A]:** y.\n", "**x:** y.\n", "y.\n", id="decoded-breaks"
        ),
        pytest.param("__Claim (x):__ y.\n", "__x:__ y.\n", "y.\n", id="underscores"),
        pytest.param(
            "**Claim (a `b` *c*):** y.\n", "**a `b` *c*:** y.\n", "y.\n", id="markup-topic"
        ),
        pytest.param(
            "**[Claim (x)](u.md):** y.\n", "**x:** y.\n", "y.\n", id="header-is-a-link"
        ),
        pytest.param(
            "**Claim (two\nlines):** y.\n", "**two\nlines:** y.\n", "y.\n", id="wrapped"
        ),
        pytest.param(
            "1) **Claim (x):** y.\n2) **Claim (z):** w.\n",
            "1) **x:** y.\n2) **z:** w.\n",
            "1) y.\n2) w.\n",
            id="paren-list",
        ),
        pytest.param("## **Goal (G):** ship.\n", "## **G:** ship.\n", "## ship.\n", id="atx"),
        pytest.param("**Goal (G):** ship.\n===\n", "**G:** ship.\n===\n", "ship.\n===\n", id="setext"),
        pytest.param("a\n\n## **Goal (G):**\n\nb\n", "a\n\n## **G:**\n\nb\n", "a\n\nb\n", id="bare-heading"),
        pytest.param("**Goal (G):**\n===\n\nb\n", "**G:**\n===\n\nb\n", "b\n", id="bare-setext"),
        pytest.param("**Claim (a):**\nbody.\n", "**a:**\nbody.\n", "body.\n", id="body-below"),
        pytest.param(
            "> **Claim (a):**\n> body.\n", "> **a:**\n> body.\n", "> body.\n", id="quoted"
        ),
        pytest.param(
            "- **Claim (a):**\n  - child\n", "- **a:**\n  - child\n", "- - child\n",
            id="item-keeps-its-list",
        ),
        pytest.param(
            "- **Claim (a):**\n\n  more.\n- last\n", "- **a:**\n\n  more.\n- last\n",
            "- more.\n- last\n", id="item-keeps-its-paragraph",
        ),
    ],
)
def test_headers(source: str, keep: str, drop: str) -> None:
    assert _clean(source) == keep
    assert _clean(source, "drop") == drop


@pytest.mark.parametrize(
    "rest",
    [
        "- x", "+ x", "# x", "1. x", "1) x", "> x", "---", "***", "```", "~~~",
        "<div>", "[a]: b.md", "| a |\n|---|",
    ],
)
def test_a_dropped_header_never_makes_another_construct(rest: str) -> None:
    source = f"**Claim (A):** {rest}\n"
    assert _clean(source, "drop") == f"**A:** {rest}\n"


def test_a_dropped_header_is_kept_where_the_next_line_needs_it() -> None:
    assert _clean("**Claim (A):**\n2. b\n", "drop") == "**A:**\n2. b\n"


@pytest.mark.parametrize(
    "source, expected",
    [
        pytest.param("a [-> @x (supports)].\n", "a.\n", id="typed"),
        pytest.param("a [→ @x] b.\n", "a b.\n", id="untyped"),
        pytest.param("a [ref: @x, @y].\n", "a.\n", id="ref"),
        pytest.param(
            "a [-> @x, @y (supports); @z, f.md#@w (refutes)] b.\n", "a b.\n", id="clauses"
        ),
        pytest.param("a [-> @x,\n@y (supports)] b.\n", "a b.\n", id="several-lines"),
        pytest.param("> a [ref:\n> @x]\n> b.\n", "> a\n> b.\n", id="several-lines-quoted"),
        pytest.param("[ref: @x] a.\n", "a.\n", id="first-on-the-line"),
        pytest.param("a [ref: @x] [ref: @y].\n", "a.\n", id="two"),
        pytest.param("[ref: @x] [ref: @y] a.\n", "a.\n", id="two-first"),
        pytest.param("a [-> @x](u.md) b.\n", "a b.\n", id="link-text"),
        pytest.param("a [-> @x][l] b.\n\n[l]: u.md\n", "a b.\n\n[l]: u.md\n", id="reference-link"),
        pytest.param("[see [ref: @x] here](u.md)\n", "[see here](u.md)\n", id="inside-a-link"),
        pytest.param("a *[ref: @x]* b.\n", "a b.\n", id="emphasis-alone"),
        pytest.param("**bold [ref: @x]** and *[ref: @x] em*.\n", "**bold** and *em*.\n", id="in-emphasis"),
        pytest.param("a.  \n[ref: @x]  \nb.\n", "a.  \nb.\n", id="line-of-its-own"),
        pytest.param("a.\n[ref: @x]\n", "a.\n", id="last-line"),
        pytest.param("a.\\\n[ref: @x]\n", "a.\n", id="hard-break-before-last"),
        pytest.param("a [ref: @x]  \nb.\n", "a  \nb.\n", id="hard-break-stays"),
        pytest.param("[ref: @x] - a\n", "\\- a\n", id="would-be-a-list"),
        pytest.param("[ref: @x] 1. a\n", "1\\. a\n", id="would-be-ordered"),
        pytest.param("a\n[ref: @x] # b\n", "a\n\\# b\n", id="would-be-a-heading"),
        pytest.param("a\n--- [ref: @x]\n", "a\n\\---\n", id="would-be-an-underline"),
        pytest.param(
            "| a | b |\n|---|---|\n| [ref: @x] | y [-> @z (supports)] |\n",
            "| a | b |\n|---|---|\n| | y |\n",
            id="table",
        ),
        pytest.param("a.\n\n[ref: @x]\n\nb.\n", "a.\n\nb.\n", id="paragraph"),
        pytest.param("[ref: @x]\n\nb.\n", "b.\n", id="first-paragraph"),
        pytest.param("a.\n\n[ref: @x]\n", "a.\n", id="last-paragraph"),
        pytest.param("a.\n\n[ref: @x]\n\n[ref: @y]\n\nb.\n", "a.\n\nb.\n", id="two-paragraphs"),
        pytest.param("- a\n- [ref: @x]\n- b\n", "- a\n- b\n", id="list-item"),
        pytest.param("a.\n\n> [ref: @x]\n\nb.\n", "a.\n\nb.\n", id="blockquote"),
        pytest.param("> - [ref: @x]\n\nb.\n", "b.\n", id="nested"),
        pytest.param("a.\n\n\nb [ref: @x].\n\n\nc.\n", "a.\n\n\nb.\n\n\nc.\n", id="double-blanks"),
        pytest.param("a\n\n> [edge: supports] -> @x\n\n> [meta: k] v\n", "a\n", id="forms-alone"),
        pytest.param(
            "> [edge: supports] -> @x\n> continues the quote.\n",
            "> continues the quote.\n",
            id="quote-after-edge",
        ),
        pytest.param("> [edge: supports] -> @x\nlazy.\n", "> lazy.\n", id="lazy-after-edge"),
        pytest.param("> a\n> [meta: k] v [ref: @y]\n> b\n", "> a\n> b\n", id="meta-between"),
        pytest.param("text\n> [meta: k] v\n---\n", "text\n\n---\n", id="no-new-setext"),
        pytest.param("a\n\n> [meta: k] v\n2. b\n", "a\n\n2. b\n", id="list-after-quote"),
        pytest.param("[ref: @x]\n\n---\n\na\n\n---\n", "---\n\na\n\n---\n", id="no-front-matter"),
        pytest.param("> k\n- [ref: @x]\n> j\n", "> k\n\n> j\n", id="two-quotes-stay-two"),
        pytest.param(
            "> > k\n> - [ref: @x]\n> > j\n", "> > k\n>\n> > j\n", id="two-inner-quotes"
        ),
        pytest.param(
            "> k\n> # [ref: @x]\n> j\n", "> k\n>\n> j\n", id="two-paragraphs-of-a-quote"
        ),
    ],
)
def test_citations_and_lines(source: str, expected: str) -> None:
    out = _clean(source)
    if expected.startswith("---\n"):
        expected = "\n" + expected  # or the two breaks would open front matter
    assert out == expected


@pytest.mark.parametrize(
    "source, expected, headers",
    [
        # Where the text of a block stands.
        ("# a [ref: @x] #\n", "# a #\n", "keep"),
        # A citation that starts in a metadata value is part of the value.
        ("> [meta: k] [ref:\n> @a] x\n", "> @a] x\n", "keep"),
        # The space after a backslash stays, or it would be a hard break.
        ("a\\ [ref: @x]\nb\n", "a\\ \nb\n", "keep"),
        # One space stays where text would run into what stands before it.
        ("foo [ref: @x]bar\n", "foo bar\n", "keep"),
        ("*a [ref: @x]*b\n", "*a *b\n", "keep"),
        ("**Note.** [ref: @x]Then\n", "**Note.** Then\n", "keep"),
        ("a [ref: @x]_b_\n", "a _b_\n", "keep"),
        # One space stays before whatever is no space, line end or closing mark.
        ("see [ref: @x][the doc](u)\n", "see [the doc](u)\n", "keep"),
        ("see [ref: @x]`c`\n", "see `c`\n", "keep"),
        ('see [ref: @x]"q"\n', 'see "q"\n', "keep"),
        ("see [ref: @x]<b>x</b>\n", "see <b>x</b>\n", "keep"),
        ("see [ref: @x]![i](u)\n", "see ![i](u)\n", "keep"),
        ('"a [ref: @x]" (b [ref: @x]).\n', '"a" (b).\n', "keep"),
        ("**bold [ref: @x]**: ok\n", "**bold**: ok\n", "keep"),
        # A footnote definition gets no backslash.
        (
            "a.[^1] [ref: @x]\n\n[^1]: Smith [ref: @x].\n",
            "a.[^1]\n\n[^1]: Smith.\n",
            "keep",
        ),
        ("[^1]: a [ref: @x]\n[^2]: b [ref: @x]\n", "[^1]: a\n[^2]: b\n", "keep"),
        # A bare '>' goes with the quote that empties.
        ("a\n> [meta: k] v\n>\n", "a\n", "keep"),
        ("> [meta: k] v\n>\n> [meta: j] w\n", "", "keep"),
        # A topic that was only a citation leaves no label.
        ("**Claim ([ref: @x]):** y\n", "y\n", "keep"),
        ("**Claim (`f(x)` rules):** y\n", "**`f(x)` rules:** y\n", "keep"),
        ("**Claim (a):**\t<!-- c -->\n", "**a:**\t<!-- c -->\n", "drop"),
        # A comment or a tag alone is the same HTML once it starts a line.
        ("[ref: @x] <!-- note -->\n", "<!-- note -->\n", "keep"),
        ("[ref: @x] <div>\n", "<div>\n", "keep"),
        ("> [meta: k] v\n> <!-- c -->\n", "> <!-- c -->\n", "keep"),
        # Containers that empty, and ones a link definition keeps.
        ("> [ref: @x]\n>\n> [ref: @y]\n\nb\n", "b\n", "keep"),
        ("> [ref: @x]\n>\n> [l]: u.md\n\n[l]\n", "> [l]: u.md\n\n[l]\n", "keep"),
        # '- ---' would be a thematic break, so the marker keeps its line.
        ("- [ref: @x]\n\n  ---\n", "-\n  ---\n", "keep"),
        # The markers of nested items end up side by side.
        (
            "- [ref: @x]\n  - [ref: @x]\n    - [ref: @x]\n      - b\n",
            "- - - - b\n",
            "keep",
        ),
        ("1. [ref: @x]\n   - [ref: @x]\n     - b\n", "1. - - b\n", "keep"),
        # Of two blank lines that meet, the one of the outer quote stays.
        ("> > a\n> >\n> > [ref: @x]\n>\n> b\n", "> > a\n>\n> b\n", "keep"),
        ("a\n\n[ref: @x]", "a", "keep"),
        ("a\r\n\r\n[ref: @x]", "a", "keep"),
        # A blank line put in takes the quote's marker and the file's ending.
        (
            "> text\r\n> > [meta: k] v\r\n> ---\r\n",
            "> text\r\n>\r\n> ---\r\n",
            "keep",
        ),
        # A table stays a table, with nothing escaped.
        ("[ref: @x] a | b\n--|--\n", "a | b\n--|--\n", "keep"),
        ("| a\\|b [ref: @x] | c |\n|--|--|\n", "| a\\|b | c |\n|--|--|\n", "keep"),
        ("[ref: @x] - a | b\n--|--\n", "- a | b\n--|--\n", "keep"),
        ("a | b\n--|--\n[ref: @x] # c\n", "a | b\n--|--\n\\# c\n", "keep"),
        # Not a table before, so not one after.
        ("a | b\n--|-- [ref: @x]\n", "a | b\n\\--|--\n", "keep"),
        # A citation at the start of a link's text, and beside emptied emphasis.
        ("[[ref: @x] a](u.md)\n", "[ a](u.md)\n", "keep"),
        ("a [ref: @x]*[ref: @y]* b\n", "a b\n", "keep"),
        # An item that empties goes with a marker on a line of its own.
        ("a\n\n-\n  [ref: @x]\n- b\n", "a\n\n- b\n", "keep"),
        # Two lists become one, and two indented code blocks join.
        ("- a\n\n[ref: @x]\n\n- b\n", "- a\n\n- b\n", "keep"),
        ("    a\n\n[ref: @x]\n\n    b\n", "    a\n\n    b\n", "keep"),
    ],
)
def test_the_text_left_reads_as_before(source: str, expected: str, headers: str) -> None:
    assert _clean(source, headers) == expected


@pytest.mark.parametrize(
    "source, keep, drop",
    [
        ("**Claim\t(A):** x.\n", "**A:** x.\n", "x.\n"),
        ("**Claim&#9;(A):** x.\n", "**A:** x.\n", "x.\n"),
        ("**Claim\t[Formal] (A):** x.\n", "**A:** x.\n", "x.\n"),
        ("**Claim [Very\tFormal]&#9;(A):** x.\n", "**A:** x.\n", "x.\n"),
        ("**Claim (A)\t[@a]:** x.\n", "**A:** x.\n", "x.\n"),
        ("**Claim (A) [@a]&#9;[@b]:** x.\n", "**A:** x.\n", "x.\n"),
        ("**Claim\t\t(A)\t:** x.\n", "**A:** x.\n", "x.\n"),
        ("-\t**Claim\t(A):** x.\n", "-\t**A:** x.\n", "-\tx.\n"),
        (">\t**Claim\t(A):** x.\n", ">\t**A:** x.\n", ">\tx.\n"),
        ("> -\t**Claim\t(A):** x.\n", "> -\t**A:** x.\n", "> -\tx.\n"),
        ("**Claim\t\n(A)\t\n[@a]:** x.\n", "**A:** x.\n", "x.\n"),
        ("# **Claim\t(A):** x\n", "# **A:** x\n", "# x\n"),
        # A tab inside the topic is the author's text, as a space there is.
        ("**Claim\t(a\tb):** x.\n", "**a\tb:** x.\n", "x.\n"),
    ],
)
def test_a_tab_goes_with_the_header_as_a_space_does(
    source: str, keep: str, drop: str
) -> None:
    assert _clean(source) == keep
    assert _clean(source, "drop") == drop


@pytest.mark.parametrize(
    "source, keep, drop",
    [
        ("**Claim (A) [@a]\n:** x.\n", "**A:** x.\n", "x.\n"),
        ("**Claim (A) [@a]\n[@b]:** x.\n", "**A:** x.\n", "x.\n"),
        ("**Claim\n[Formal]\n(A)\n[@a]\n[@b]\n:** x.\n", "**A:** x.\n", "x.\n"),
        ("**Claim (A)\n      :** x.\n", "**A:** x.\n", "x.\n"),
        ("> **Claim (A)\n> :** x.\n", "> **A:** x.\n", "> x.\n"),
        ("> **Claim (A)\n>:** x.\n", "> **A:** x.\n", "> x.\n"),
        ("> **Claim (A)\n:** x.\n", "> **A:** x.\n", "> x.\n"),
        ("- **Claim (A)\n  :** x.\n", "- **A:** x.\n", "- x.\n"),
        ("- **Claim (A)\n\t:** x.\n", "- **A:** x.\n", "- x.\n"),
        ("- > **Claim (A)\n  > :** x.\n", "- > **A:** x.\n", "- > x.\n"),
        ("> - **Claim (A)\n>\t:** x.\n", "> - **A:** x.\n", "> - x.\n"),
        ("- - **Claim (A)\n\t:** x.\n", "- - **A:** x.\n", "- - x.\n"),
        ("> **Claim (\n> A\n> ):** x.\n", "> **A:** x.\n", "> x.\n"),
        ("**Claim (A) [@a]\n:** x\ny.\n---\n", "**A:** x\ny.\n---\n", "x\ny.\n---\n"),
        # A hard break in a header goes with it too.
        ("**Claim (A)  \n:** x.\n", "**A:** x.\n", "x.\n"),
        ("**Claim (A)\\\n[@a]:** x.\n", "**A:** x.\n", "x.\n"),
        ("> **Claim (A)  \n> :** x.\n", "> **A:** x.\n", "> x.\n"),
        ("**Claim (\\\nA\\\n)\n:** x.\n", "**A:** x.\n", "x.\n"),
        ("> **Claim (\\\n> A\\\n> ):** x.\n", "> **A:** x.\n", "> x.\n"),
        # An escaped backslash is the author's text.
        ("**Claim (A\\\\\n):** x.\n", "**A\\\\:** x.\n", "x.\n"),
        ("> **Claim (A) [@a]\r\n> :** x.\r\n", "> **A:** x.\r\n", "> x.\r\n"),
        # A line break inside the topic is the author's text.
        ("> **Claim (a\n> b)\n> :** x.\n", "> **a\n> b:** x.\n", "> x.\n"),
    ],
)
def test_a_line_break_goes_with_the_header_as_a_space_does(
    source: str, keep: str, drop: str
) -> None:
    assert _clean(source) == keep
    assert _clean(source, "drop") == drop


@pytest.mark.parametrize(
    "source, keep, drop",
    [
        ("**Claim ([ref: @q] z):** x.\n", "**z:** x.\n", "x.\n"),
        ("**Claim ( [ref: @q]\tz):** x.\n", "**z:** x.\n", "x.\n"),
        ("**Claim ([ref: @q] [ref: @r] z):** x.\n", "**z:** x.\n", "x.\n"),
        ("__Claim ([-> @q (supports)] z) [@a]:__ x.\n", "__z:__ x.\n", "x.\n"),
        ("**Claim ([ref: @q] z)**: x.\n", "**z**: x.\n", "x.\n"),
        ("**Claim (*[ref: @q]* z):** x.\n", "**z:** x.\n", "x.\n"),
        ("**Claim ([ref: @q] *z*):** x.\n", "***z*:** x.\n", "x.\n"),
        ("# **Claim ([ref: @q] z):** x\n", "# **z:** x\n", "# x\n"),
        # Line breaks after the citation go too, hard ones with their backslash.
        ("**Claim ([ref: @q]\nz):** x.\n", "**z:** x.\n", "x.\n"),
        ("> **Claim ([ref: @q]  \n> z):** x.\n", "> **z:** x.\n", "> x.\n"),
        ("- **Claim ([ref: @q] \\\n  z):** x.\n", "- **z:** x.\n", "- x.\n"),
        ("**Claim (\\\n[ref: @q] z):** x.\n", "**z:** x.\n", "x.\n"),
        (
            "**Claim ([ref: @q]\\\n[ref: @r]\\\nz):** x.\n",
            "**z:** x.\n",
            "x.\n",
        ),
        (
            "**Claim ([ref: @q]\n  [ref: @r]\nz):** x.\n",
            "**z:** x.\n",
            "x.\n",
        ),
        # A character reference and an escape are the author's text.
        ("**Claim ([ref: @q] &nbsp;z):** x.\n", "**&nbsp;z:** x.\n", "x.\n"),
        ("**Claim ([ref: @q] \\* z):** x.\n", "**\\* z:** x.\n", "x.\n"),
        # No label is left of a topic that is only citations and line breaks.
        ("**Claim ([ref: @q]\\\n[ref: @r]):** x.\n", "x.\n", "x.\n"),
    ],
)
def test_a_citation_that_starts_a_topic_takes_the_space_after_it(
    source: str, keep: str, drop: str
) -> None:
    assert _clean(source) == keep
    assert _clean(source, "drop") == drop


@pytest.mark.parametrize(
    "source, keep, drop",
    [
        ("**Claim (a b\n[ref: @q]):** x.\n", "**a b:** x.\n", "x.\n"),
        ("**Claim (z\n[ref: @q])**: x.\n", "**z**: x.\n", "x.\n"),
        ("__Claim (z  \n[-> @q (supports)]) [@a]:__ x.\n", "__z:__ x.\n", "x.\n"),
        ("**Claim (z \\\n[ref: @q]\n):** x.\n", "**z:** x.\n", "x.\n"),
        ("**Claim (z\n[ref: @q]\n[ref: @r] [ref: @s]):** x.\n", "**z:** x.\n", "x.\n"),
        ("**Claim (z\n*[ref: @q]*):** x.\n", "**z:** x.\n", "x.\n"),
        ("**Claim ([ref: @q]\nz\n[ref: @r]):** x.\n", "**z:** x.\n", "x.\n"),
        ("> **Claim (z\n> [ref: @q]):** x.\n", "> **z:** x.\n", "> x.\n"),
        ("- **Claim (z\r\n  [ref: @q]):** x.\r\n", "- **z:** x.\r\n", "- x.\r\n"),
        # The author's own line breaks stay, and so does an escaped backslash.
        ("**Claim (a\nb\n[ref: @q]):** x.\n", "**a\nb:** x.\n", "x.\n"),
        ("**Claim (a\n[ref: @q]\nb):** x.\n", "**a\nb:** x.\n", "x.\n"),
        ("**Claim (z\\\\\n[ref: @q]):** x.\n", "**z\\\\:** x.\n", "x.\n"),
        # A backslash keeps its space, or it would escape the colon.
        ("**Claim (z\\ [ref: @q]):** x.\n", "**z\\ :** x.\n", "x.\n"),
        ("**Claim (z):**\n[ref: @q]\ny.\n", "**z:**\ny.\n", "y.\n"),
    ],
)
def test_a_citation_that_ends_a_topic_takes_the_line_break_before_it(
    source: str, keep: str, drop: str
) -> None:
    assert _clean(source) == keep
    assert _clean(source, "drop") == drop


@pytest.mark.parametrize("gap", [" ", "\n", "\\\n"])
@pytest.mark.parametrize("rest", ["**s** w", "**s** _t_", "*e* z", "`c` z", "(p) z"])
def test_a_topic_after_a_citation_exports_as_without_it(gap: str, rest: str) -> None:
    source = f"**Claim ([ref: @q]{gap}{rest}):** x.\n"
    assert _clean(source) == _clean(f"**Claim ({rest}):** x.\n")


def test_a_label_that_would_read_differently_is_refused() -> None:
    """As without the citation: '****s**' closes no bold text before the '_'."""
    for cited in ("[ref: @q] ", "[ref: @q]\\\n", ""):
        with pytest.raises(CleanError, match="would change what a block shows"):
            clean_spans(f"**Claim ({cited}**s** _t_)**: x.\n", _CONFIG)


# What may stand between two parts of a header (HeaderWs, S4 [header-grammar]),
# the tab also written as a character reference.
_GAPS = (" ", "\t", "&#9;", "  ", "\t\t", " \t", "\t ", "&#9; \t")
# (what opens the first line, what opens a following line)
_CONTAINERS = (
    ("", ""),
    ("- ", "  "),
    ("-\t", "\t"),
    ("> ", "> "),
    (">\t", ">\t"),
    ("> -\t", ">\t"),
    ("- > ", "  > "),
    ("- -\t", "\t"),
    ("# ", None),
)


def _gapped_document(rng: random.Random) -> tuple[str, str]:
    """A declaration with a random gap between the parts of its header, and the
    same document with a single space for each gap."""
    head, more = rng.choice(_CONTAINERS)
    parts = ["**Claim"]
    if rng.random() < 0.5:
        parts.append("[" + rng.choice(["Formal", "Very"]))
        if rng.random() < 0.5:
            parts.append("Open")
        parts[-1] += "]"
    parts.append("(" + rng.choice(["A", "a b", "c (d)"]) + ")")
    parts += [f"[@t{i}]" for i in range(rng.choice([0, 0, 1, 2]))]
    colon = rng.choice([":**", ":**", "**:"])
    if colon == ":**" and rng.random() < 0.4:
        parts.append(colon)  # a gap before the colon
    else:
        parts[-1] += colon

    gapped, spaced = head + parts[0], head + parts[0]
    for part in parts[1:]:
        gap = rng.choice(_GAPS)
        if more is not None and rng.random() < 0.15:
            end = rng.choice(["", "\t", " "])
            gapped += end + "\n" + more + part
            spaced += end.replace("\t", " ") + "\n" + more + part
        else:
            gapped += gap + part
            spaced += " " + part
    body = rng.choice([" x.", "\tx y.", " x&#9;y.", ""]) + "\n"
    return gapped + body, spaced + body


def test_gaps_in_headers_export_as_single_spaces() -> None:
    rng = random.Random(207)
    for _ in range(300):
        gapped, spaced = _gapped_document(rng)
        walker = walk_document(gapped, "d.md", _CONFIG)
        assert len(walker.walk().nodes) == 1, repr(gapped)
        for headers in ("keep", "drop"):
            assert _clean(gapped, headers) == _clean(spaced, headers), repr(gapped)


_APART = "put a space or a blank line between the syntax and the text beside it"


@pytest.mark.parametrize(
    "source, line, shows",
    [
        # A block moves into a list, or a list takes an indented code block.
        ("- item\n\n> [meta: k] v\n\n  ```\n  c\n  ```\n", 3, 5),
        ("- a\n\n[ref: @x]\n\n    code\n", 3, 5),
        # A table is made, or lost.
        ("| a | b |\n[ref: @x]\n|---|---|\n", 2, 1),
        ("a|[ref: @x]\n-|-\n", 1, None),
        ("[ref: @x] | b\n--|--\n1 | 2\n", 1, None),
        # What a paragraph holds changes: a link, a hard break, a new HTML block.
        ("x\n\n[foo][ref: @x]\n\n[foo]: bar\n", 3, None),
        ("a.\n[ref: @x]  \nb.\n", 2, 1),
        ("text\n[ref: @x] <!-- c -->\n", 2, 1),
        ("[ref: @x] <!-- c --> t\n", 1, None),
        # Of a long block, the line of the syntax, not of the block.
        ("l1\nl2\nl3\n_term_[ref: @x]s l4\n", 4, 1),
    ],
)
def test_a_change_of_the_markdown_is_refused(
    source: str, line: int, shows: int | None
) -> None:
    where = "" if shows is None else f"; line {shows} is where it would show"
    for headers in ("keep", "drop"):
        with pytest.raises(CleanError, match=rf"^line {line} \(.*{where}; "):
            clean_spans(source, _CONFIG, headers)


@pytest.mark.parametrize(
    "source, message",
    [
        # The syntax left would be read: each advice, on the line it came from.
        (
            "**Claim (A):** a\n\n> [meta: status] x\n[meta: owner] team\n",
            r"^line 3 .*; line 4 is where.*write line 4 with its own '>'",
        ),
        ("**Claim (Risk (x)):** y\n", r"^line 1 .*reword the topic"),
        ("a\n\n**Claim `(`A):** y\n", r"^line 3 .*outside the code span$"),
        (
            "- **Claim (A):** a\n\n> [meta: status] open\n\n  Continuation.\n",
            r"^line 3 .*; line 5 is where.*indent line 3, .* into the list item",
        ),
        ("a|[ref: @x]\n-|-\n", rf"{_APART}$"),
    ],
)
def test_a_refusal_says_what_to_change(source: str, message: str) -> None:
    with pytest.raises(CleanError, match=message):
        clean_spans(source, _CONFIG)


@pytest.mark.parametrize(
    "source",
    [
        # As the two advices above say to write them.
        "- **Claim (A):** a\n\n  > [meta: status] open\n\n  Continuation.\n",
        "- **Claim (A):** a\n\n  > [meta: status] open\n\n  ```\n  c\n  ```\n",
        "**Claim (A):** a\n\n> [meta: status] x\n> [meta: owner] team\n",
    ],
)
def test_a_document_written_as_advised_is_exported(source: str) -> None:
    for headers in ("keep", "drop"):
        _clean(source, headers)


def _verified(source: str, output: str) -> None:
    """The check alone, on an output that the cutter did not make."""
    walker = walk_document(source, "d.md", _CONFIG)
    walker.walk()
    _verify(source, output, walker, _CONFIG)


@pytest.mark.parametrize(
    "source, output",
    [
        # What a cutter that takes too much or too little would write.
        ("a [ref: @x]\nlast line\n", "a\n"),
        ("one [ref: @x]\n\ntwo\n", "two\n\none\n"),
        ("[ref: @x]\n\nnext\n", ""),
        ("a [ref: @x] bc\n", "a c\n"),
        ("a [ref: @x] b\n", "a] b\n"),
        ("a [ref: @x] b\n", "ab\n"),
        ("a [ref: @x]\nb\n", "a b\n"),
        ("[a](u.md) [ref: @x]\n", "[a]\n"),
        ("> [meta: k] v\n\n```\nc\n```\n", "```\n```\n"),
        ("**Claim (topic):** x\n", "**opic:** x\n"),
        # A tab in a header leaves the check as strict about the text after it.
        ("**Claim\t(A):** a\tb.\n", "**A:** ab.\n"),
        ("**Claim&#9;(A):** a&#9;b.\n", "**A:** ab.\n"),
        ("**Claim\t(A):** a&#9;b.\n", "**A:** a b.\n"),
        ("**Claim (a\tb):** x\n", "**ab:** x\n"),
        # So does a line break in a header.
        ("**Claim (A)\n:** a\nb.\n", "**A:** ab.\n"),
        ("**Claim (A) [@a]\n:** a  \nb.\n", "**A:** a\nb.\n"),
        ("**Claim (a\nb)\n:** x\n", "**ab:** x\n"),
        ("**Claim (A)\n:** x\n\na [ref: @q]\nb\n", "**A:** x\n\na b\n"),
        ("**Claim (A\\\n):** x\n", "**A\\\n:** x\n"),
        ("**Claim (a\nb\n[ref: @q]):** x\n", "**ab:** x\n"),
        ("**Claim (a\n[ref: @q]\nb):** x\n", "**ab:** x\n"),
        ("**Claim (A\n[ref: @q]):** a\nb.\n", "**A:** ab.\n"),
        ("> **Claim (A)\n> :** x.\n", "> **A> :** x.\n"),
    ],
)
def test_the_check_refuses_lost_or_left_characters(source: str, output: str) -> None:
    with pytest.raises(CleanError, match="lose or move other text|shows|block"):
        _verified(source, output)


@pytest.mark.parametrize(
    "source, output, problem",
    [
        # Every character is there, and the Markdown reads otherwise.
        ('[a](u "x y") [ref: @x]\n', '[a](u "xy")\n', "what a block shows"),
        ("[a](u.md) [ref: @x]\n", "[a] (u.md)\n", "what a block shows"),
        ("![a b](u) [ref: @x]\n", "![ab](u)\n", "what a block shows"),
        ("*a* [ref: @x]\n", "*a *\n", "what a block shows"),
        ("a [ref: @x]  \nb\n", "a\nb\n", "what a block shows"),
        ("a [ref: @x]\nb\n", "a\n\nb\n", "what a block shows|which block"),
        ("a [ref: @x]\n\nb\n", "a\nb\n", "what a block shows"),
        # HTML is the same only when it was a paragraph, not moved out of a list.
        ("- a [ref: @x]\n\n  <!-- c -->\n", "- a\n\n<!-- c -->\n", "which block"),
        # As many blocks around the line, of another kind.
        ("x [ref: @x]\n\n    <div>\n", "x\n\n<div>\n", "which block"),
    ],
)
def test_the_check_refuses_another_reading(
    source: str, output: str, problem: str
) -> None:
    with pytest.raises(CleanError, match=problem):
        _verified(source, output)


def test_a_text_that_cannot_be_located_is_refused() -> None:
    token = _SHAPE_MD.parse("abc\n")
    with pytest.raises(CleanError, match="^line 1 .*cannot be located"):
        _place_inline(token[1], token[0], ["xyz"])
    cell = _SHAPE_MD.parse("|abc|\n|---|\n")
    opener = next(t for t in cell if t.type == "th_open")
    inline = cell[cell.index(opener) + 1]
    with pytest.raises(CleanError, match="^line 1 .*cannot be located"):
        _offsets_in_source(inline, opener, ["|xyz|"], [0], {})


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("---\nnote: '[ref: @a]'\nx: '**Claim (A):**'\n---\ntext\n", id="front-matter"),
        pytest.param("`[-> @a (supports)]` and `**Claim (A):**`\n", id="code-span"),
        pytest.param("    [ref: @a]\n    **Claim (A):** x\n", id="indented-code"),
        pytest.param("```\n> [edge: supports] -> @a\n```\n", id="fence"),
        pytest.param("a <!-- [ref: @a] --> b\n\n<!--\n**Claim (A):** x\n-->\n", id="html-comment"),
        pytest.param("**Note (see below):** keep me.\n", id="no-configured-type"),
        pytest.param("See **Claim (A):** x\n", id="header-after-words"),
        pytest.param("**Claim (A) [@r#3]:** x\n", id="malformed-header"),
        pytest.param("a [ref: @a (supports)] b\n", id="malformed-citation"),
        pytest.param("a [ref: Smith 2020] b [-> @a\n", id="no-citation"),
        pytest.param("> # [edge: supports] -> @a\n\n[meta: k] v\n", id="forms-not-read"),
        pytest.param("# T\r\n\r\n\ta\u2028b\x0c  \r\n\n\n\n- x  \ny\t", id="bytes"),
        pytest.param("\ufefftext\r", id="mark-and-lone-return"),
        pytest.param("", id="empty"),
    ],
)
def test_a_document_without_syntax_comes_out_as_it_is(source: str) -> None:
    for headers in ("keep", "drop"):
        assert clean_spans(source, _CONFIG, headers) == []


@pytest.mark.parametrize("end", ["\n", "\r\n", "\r"])
def test_line_endings_and_odd_characters_stay(end: str) -> None:
    lines = [
        "\ufeff# T\u2028x",
        "",
        "**Claim (a):**\tone [ref: @x].  ",
        "two\x0cthree",
        "",
        "> [meta: k] v",
        "",
        "- last",
    ]
    out = _clean(end.join(lines))
    assert out == end.join(
        ["\ufeff# T\u2028x", "", "**a:**\tone.  ", "two\x0cthree", "", "- last"]
    )


def test_custom_types_count_as_the_default_ones_do() -> None:
    config = {"types": ["Fact"]}
    source = "**Fact (A):** a.\n\n**Claim (B):** b.\n"
    assert _clean(source, config=config) == "**A:** a.\n\n**Claim (B):** b.\n"


# ---------------------------------------------------------------------------
# The command, package and single file
# ---------------------------------------------------------------------------

_RUNNERS = {
    "package": (["-m", "prosedag"], _PACKAGE_ENV),
    "standalone": ([str(ROOT / "standalone" / "prosedag_cli.py")], _AMALGAM_ENV),
}


@pytest.fixture(params=sorted(_RUNNERS))
def run(request: pytest.FixtureRequest, tmp_path: Path):  # noqa: ANN201
    head, env = _RUNNERS[request.param]

    def _run(*args: str) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(  # fixed argv: this interpreter and repo code
            [sys.executable, *head, *args], capture_output=True, cwd=tmp_path, env=env
        )

    return _run


_DOC = b"\xef\xbb\xbf# T\r\n\r\n**Claim (a) [@A]:** one.\r\n\r\n> [meta: k] v\r\nend [ref: @A]"
_OUT = b"\xef\xbb\xbf# T\r\n\r\n**a:** one.\r\n\r\n> end"


def test_cli_file_to_stdout(run, tmp_path: Path) -> None:  # noqa: ANN001
    (tmp_path / "d.md").write_bytes(_DOC)
    result = run("d.md", "export", "--format", "markdown")
    assert (result.returncode, result.stdout, result.stderr) == (0, _OUT, b"")
    assert (tmp_path / "d.md").read_bytes() == _DOC


def test_cli_folder_to_out_dir(run, tmp_path: Path) -> None:  # noqa: ANN001
    docs = tmp_path / "docs"
    (docs / "sub").mkdir(parents=True)
    (docs / "a.md").write_bytes(_DOC)
    (docs / "sub" / "b.md").write_bytes(b"**Claim (b):** two [ref: @claim:a].\n")
    result = run("docs", "export", "--format", "markdown", "--headers", "drop", "--out-dir", "o/p")
    assert (result.returncode, result.stdout, result.stderr) == (0, b"", b"")
    assert (tmp_path / "o/p/a.md").read_bytes() == b"\xef\xbb\xbf# T\r\n\r\none.\r\n\r\n> end"
    assert (tmp_path / "o/p/sub/b.md").read_bytes() == b"two.\n"
    assert (docs / "a.md").read_bytes() == _DOC

    one = run("docs/a.md", "export", "--format", "markdown", "--out-dir", "one")
    assert one.returncode == 0
    assert (tmp_path / "one/a.md").read_bytes() == _OUT


@pytest.mark.parametrize(
    "document, out_dir, message",
    [
        ("docs/a.md", "docs", b"is one of the inputs"),
        ("docs", "docs", b"is one of the inputs"),
        ("docs", "docs/new", b"is inside the input folder"),
        ("docs", "taken", b"exists already"),
        ("docs", "file", b"is not a folder"),
    ],
)
def test_cli_refused_out_dir_writes_nothing(
    run, tmp_path: Path, document: str, out_dir: str, message: bytes  # noqa: ANN001
) -> None:
    for folder in ("docs", "taken"):
        (tmp_path / folder).mkdir()
    for name in ("docs/a.md", "docs/b.md", "taken/b.md", "file"):
        (tmp_path / name).write_bytes(b"**Claim (a):** x\n" if "a" in name[5:] else b"y\n")
    before = sorted((p, p.is_file() and p.read_bytes()) for p in tmp_path.rglob("*"))
    result = run(document, "export", "--format", "markdown", "--out-dir", out_dir)
    assert result.returncode == 1
    assert message in result.stderr
    assert sorted((p, p.is_file() and p.read_bytes()) for p in tmp_path.rglob("*")) == before


@pytest.mark.parametrize(
    "args, code, message",
    [
        (["docs", "export", "--format", "markdown"], 2, b"needs --out-dir"),
        (["docs", "export", "--headers", "drop"], 2, b"--headers needs --format markdown"),
        (["docs", "export", "--format", "json", "--out-dir", "o"], 2, b"--out-dir needs"),
        (["docs", "export", "--format", "markdown", "--headers", "no"], 2, b"keep or drop"),
        (["docs", "--parser", "other", "export", "--format", "markdown"], 1, b"is not supported"),
        (["nothing.md", "export", "--format", "markdown"], 1, b"does not exist"),
        (["docs", "export", "--format", "markdown", "--out-dir", ""], 2, b"folder name"),
        (["docs/a.md", "export", "--format", "markdown", "--out-dir="], 2, b"folder name"),
    ],
)
def test_cli_errors(run, tmp_path: Path, args: list[str], code: int, message: bytes) -> None:  # noqa: ANN001
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.md").write_bytes(b"x\n")
    result = run(*args)
    assert (result.returncode, result.stdout) == (code, b"")
    assert message in result.stderr
    assert not (tmp_path / "o").exists()


@pytest.mark.parametrize(
    "source",
    [
        # The label left would declare a node of its own.
        b"**Claim (Risk (x)):** y\n",
        # The header left would start its block.
        b"# [ref: @a] **Claim (b):** y\n",
    ],
)
def test_cli_writes_nothing_when_syntax_would_be_left(
    run, tmp_path: Path, source: bytes  # noqa: ANN001
) -> None:
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.md").write_bytes(b"**Claim (a):** fine\n")
    (tmp_path / "docs" / "b.md").write_bytes(source)
    result = run("docs", "export", "--format", "markdown", "--out-dir", "o")
    assert result.returncode == 1
    assert result.stderr.startswith(b"Export error: docs/b.md: line 1 (")
    assert not (tmp_path / "o").exists()


def test_cli_config_types(run, tmp_path: Path) -> None:  # noqa: ANN001
    (tmp_path / "c.json").write_text(json.dumps({"types": ["Fact"]}))
    (tmp_path / "d.md").write_bytes(b"**Fact (A):** a.\n")
    result = run("d.md", "--config", "c.json", "export", "--format", "markdown")
    assert result.stdout == b"**A:** a.\n"
