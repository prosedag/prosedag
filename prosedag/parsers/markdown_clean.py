"""Where the proseDAG syntax of a document stands, for the clean Markdown export.

clean_spans(text, config) gives the spans of *text* to cut or replace so that plain
Markdown is left. What is syntax is decided by the walk parse() uses
(walk_document): the declarations it declared, the F6 [cross-boundary-edge] and F7
[metadata-line] lines it read, and the citations of the inline prose stream. This
module reads no proseDAG syntax of its own; it only finds where those stand in the
source, and keeps what is left the Markdown it was. A last check compares the
source and the result, and takes nothing from the list of cuts: a result that holds
proseDAG syntax, has lost another character, or reads as other Markdown with
tables, is refused.
"""

from __future__ import annotations

import re
import string
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from functools import partial

from markdown_it.token import Token

from prosedag.parsers.markdown_parser import (
    _NODE_HEADER_PREFIX_RE,
    _brackets,
    _config_in_use,
    _DocumentWalker,
    _frontmatter_blanked,
    _is_target,
    _prose_token_parts,
    citation_clauses,
    commonmark_md,
    first_span_index,
    header_shape,
    offset_tokens,
    span_close_index,
    span_pieces,
    walk_document,
)

# A span of the source to replace: (start, end, replacement). A cut has "".
Span = tuple[int, int, str]

_BOM = "\ufeff"
# Reads a candidate line as CommonMark does, with GFM tables: what a reader of the
# rendered text would see it become.
_SHAPE_MD = commonmark_md().enable("table")
_BLOCK_MD = commonmark_md()
# What opens a line before its text: quote markers and list markers.
_PREFIX_RE = re.compile(r"(?:[ \t>]|(?:[-+*]|\d{1,9}[.)])(?=[ \t]|$))*")
_MARKER_RE = re.compile(r"(?:[-+*]|\d{1,9}[.)])(?=[ \t]|$)")
# White space, with line breaks, hard ones too.
_BREAKS_RE = re.compile(r"(?:[ \t\n]|\\\n)*")
_FOOTNOTE_RE = re.compile(r"(?m)^([ \t>]*)\[\^")
# What may follow a removed citation with no space before it.
_CLOSING = ".,;:!?)]}\u201d\u2019\u00bb"
# For the check: white space among the atoms of an inline, and the constructs that
# follow text, or open, or end a line, with no space after them.
_SPACE, _BREAK = " ", "\n"  # white space, and a soft line break
_GONE, _END = "gone", "end"  # syntax that goes, and a citation's last ']'
_CLOSERS = frozenset([*_CLOSING, "\"", "'", "br"])


def _no_footnotes(text: str) -> str:
    """*text*, a footnote definition no link definition (GitHub reads it as a
    footnote, CommonMark does not), with every offset kept."""
    return _FOOTNOTE_RE.sub(r"\1x^", text)


class CleanError(ValueError):
    """The syntax of a document cannot be removed without changing what is left."""


def _split_lines(text: str) -> tuple[list[str], list[str], list[int]]:
    """(line, ending, start offset) per line of *text*, split as markdown-it splits."""
    lines: list[str] = []
    ends: list[str] = []
    starts: list[int] = []
    pos = 0
    for part in text.splitlines(keepends=True) or [""]:
        # str.splitlines also splits at form feeds, U+2028 and others, which
        # CommonMark keeps inside a line: those pieces are joined again.
        body = part.rstrip("\r\n")
        end = part[len(body) :]
        if lines and not ends[-1]:
            lines[-1] += body
            ends[-1] = end
        else:
            lines.append(body)
            ends.append(end)
            starts.append(pos)
        pos += len(part)
    return lines, ends, starts


_APART = "put a space or a blank line between the syntax and the text beside it"


def _refusal(
    row: int, line: str, problem: str, advice: str = _APART, reading: int | None = None
) -> CleanError:
    """A CleanError that names the line of the syntax (*row*), the line whose
    reading would change if that is another one, and what to do."""
    shown = line.strip()
    shown = shown if len(shown) <= 60 else shown[:57] + "..."
    if reading is not None and reading != row:
        problem = f"{problem}; line {reading + 1} is where it would show"
    return CleanError(f"line {row + 1} ({shown!r}): {problem}; {advice}")


def _newline_translated(text: str) -> str:
    """*text* with every line ending as a line feed, as parse() reads a file."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


@dataclass
class _Inline:
    """One inline block: its token, its heading or paragraph opener, and where each
    line of its content stands in the source."""

    tok: Token
    block: Token
    rows: list[int]
    # Per content line: the source column of its first non-blank character, that
    # character's offset in the content line, and the stripped length.
    cols: list[tuple[int, int, int]]
    starts: list[int] = field(default_factory=list)  # content offset of each line

    def line_of(self, p: int) -> int:
        return bisect_right(self.starts, p) - 1


def _place_inline(tok: Token, block: Token, src_lines: list[str]) -> _Inline:
    row0 = tok.map[0] if tok.map else 0
    rows: list[int] = []
    cols: list[tuple[int, int, int]] = []
    starts: list[int] = []
    offset = 0
    for n, line in enumerate(tok.content.split("\n")):
        row = row0 + n
        src = src_lines[row] if row < len(src_lines) else ""
        core = line.strip()
        lead = len(line) - len(line.lstrip())
        if block.type == "heading_open" and block.markup.startswith("#"):
            hashes = src.find(block.markup)
            col = src.find(core, hashes + len(block.markup)) if hashes >= 0 else -1
        else:
            col = len(src.rstrip()) - len(core)
        if col < 0 or src[col : col + len(core)] != core:
            raise _refusal(row, src, "the syntax on this line cannot be located")
        rows.append(row)
        cols.append((col, lead, len(core)))
        starts.append(offset)
        offset += len(line) + 1
    return _Inline(tok, block, rows, cols, starts)


# ---------------------------------------------------------------------------
# What to cut in one inline, in offsets of its content
# ---------------------------------------------------------------------------


@dataclass
class _Char:
    """One character of a header's payload, and the content span that writes it."""

    ch: str
    start: int
    end: int
    code: bool


def _source_length(tok: Token) -> int:
    return len(str(tok.meta.get("source", tok.content)))


def _payload(children: list[Token], first: int, close: int) -> list[_Char]:
    chars: list[_Char] = []
    for tok, piece in span_pieces(children, first, close):
        pos = tok.meta["pos"]
        if tok.type == "text":
            chars += [_Char(c, pos + i, pos + i + 1, False) for i, c in enumerate(piece)]
        elif tok.type == "code_inline":
            end = pos + _source_length(tok)
            chars += [_Char(c, pos, end, True) for c in piece]
        elif tok.type == "text_special":
            end = pos + _source_length(tok)
            chars += [_Char(c, pos, end, False) for c in piece]
        else:  # a line break
            chars.append(_Char(piece, pos, pos + 1, False))
    return chars


def _stripped(chars: list[_Char]) -> list[_Char]:
    a, b = 0, len(chars)
    while a < b and chars[a].ch.isspace():
        a += 1
    while b > a and chars[b - 1].ch.isspace():
        b -= 1
    return chars[a:b]


def _marker_span(tok: Token) -> tuple[int, int]:
    """The content span of an emphasis or Strong marker (tagged_emphasis)."""
    if tok.nesting > 0:
        end = tok.meta["pos"] + 1
        return end - len(tok.markup), end
    return tok.meta["pos"], tok.meta["pos"] + len(tok.markup)


def _emphasis_pairs(children: list[Token]) -> Iterator[tuple[Token, Token]]:
    stack: list[Token] = []
    for tok in children:
        if tok.type in ("em_open", "strong_open"):
            stack.append(tok)
        elif tok.type in ("em_close", "strong_close") and stack:
            yield stack.pop(), tok


@dataclass
class _Header:
    """A declaration header: the cuts that keep its topic as a bold label, and the
    span that goes when the whole header is dropped."""

    keep: list[Span]
    drop: tuple[int, int]
    topic: tuple[int, int]
    strong: tuple[int, int]  # the positions of its Strong tokens in the children


def _header(content: str, children: list[Token]) -> _Header:
    first = first_span_index(children)
    close = span_close_index(children, first)
    opener, closer = _marker_span(children[first]), _marker_span(children[close])
    chars = _stripped(_payload(children, first, close))
    colon: tuple[int, int] | None = None
    if chars and chars[-1].ch == ":":
        colon = (chars[-1].start, chars[-1].end)
        chars = _stripped(chars[:-1])
        drop_end = closer[1]
    else:
        after = next(t for t in children[close + 1 :] if t.content)
        drop_end = after.meta["pos"] + (
            1 if after.type == "text" else _source_length(after)
        )

    raw = "".join(c.ch for c in chars)
    prefix = _NODE_HEADER_PREFIX_RE.match(raw)
    shape = header_shape(raw)
    if prefix is None or shape is None:  # not met: the walk declared this header
        raise CleanError("a declaration header cannot be located")
    lo, hi = prefix.end(), prefix.end() + len(shape[2])
    paren, end_paren = chars[lo - 1], chars[hi]
    stop = colon[0] if colon else closer[0]
    if paren.code or end_paren.code:
        raise CleanError("a parenthesis of this header's topic is in a code span")
    a, b = paren.end, end_paren.start
    # The backslash of a hard break goes with it.
    while a < b and (content[a].isspace() or content.startswith("\\\n", a)):
        a += 1
    while b > a and (
        content[b - 1].isspace() or (content[b] == "\n" and _backslashed(content, b))
    ):
        b -= 1
    keep = [(opener[1], a, ""), (b, stop, "")]
    topic = (a, b)
    if colon:
        keep.append((colon[1], closer[0], ""))
    return _Header(keep, (opener[0], drop_end), topic, (first, close))


def _cited_spans(
    tok: Token, env: dict, children: list[Token], values: set[int]
) -> list[tuple[int, int]]:
    """The content span of each citation the parser reads: a bracket with a target.

    *values* are the F7 [metadata-line] lines, whose citations are value text.
    """
    parts: list[str] = []
    spans: list[tuple[int, int]] = []
    links: list[tuple[int, int, int]] = []  # start, ']' and end of each link
    open_links: list[tuple[int, int]] = []
    for c in children:
        # A link's rule pushes link_open after it has moved past the '['.
        if c.type == "link_open" and c.markup != "autolink":
            start = c.meta["pos"] - 1
            open_links.append((start, start + _source_length(c)))
        elif c.type == "link_close" and c.markup != "autolink":
            start, end = open_links.pop()
            links.append((start, c.meta["pos"], end))
    for c, part in _prose_token_parts(tok, env, children):
        pos = c.meta["pos"]
        if c.type == "link_open" and c.markup != "autolink":
            pos -= 1
        parts.append(part)
        if c.type == "text":
            spans += [(pos + i, pos + i + 1) for i in range(len(part))]
        else:
            spans += [(pos, pos + 1)] * len(part)
    prose = "".join(parts)
    breaks = [i for i, c in enumerate(tok.content) if c == "\n"]
    read = {
        start
        for _, targets, start in citation_clauses(prose)
        if any(_is_target(t) for t in targets)
    }
    link_starts = [start for start, _, _ in links]  # links do not nest
    found: list[tuple[int, int]] = []
    for bracket in _brackets(prose):
        if bracket.start not in read:
            continue
        a, b = spans[bracket.start][0], spans[bracket.close][1]
        if values and bisect_right(breaks, a - 1) in values:
            continue
        # A citation that takes a link's own bracket takes the whole link, so no
        # destination is left behind.
        k = bisect_left(link_starts, b) - 1
        while k >= 0 and links[k][2] > a:
            start, label_end, end = links[k]
            if a <= start < b or a <= label_end < b:
                a, b = min(a, start), max(b, end)
            k -= 1
        found.append((a, b))
    return found


def _backslashed(content: str, end: int) -> bool:
    """True when an odd run of backslashes ends at *end*."""
    n = 0
    while n < end and content[end - 1 - n] == "\\":
        n += 1
    return n % 2 == 1


def _closes(content: str, at: int) -> bool:
    """True when text may stand right against *at*: the end of the line, a space, or
    punctuation that closes, after emphasis markers too."""
    while at < len(content) and content[at] in "*_~":
        at += 1
    ch = content[at : at + 1]
    if content[at : at + 2] == "![":
        return False  # an image, not the end of a sentence
    if not ch or ch.isspace() or ch in _CLOSING or content[at:] == "\\":
        return True
    if content[at : at + 2] == "\\\n":
        return True
    # A straight quote closes when no word follows it.
    return ch in "\"'" and not content[at + 1 : at + 2].isalnum()


def _citation_cuts(
    content: str, children: list[Token], found: list[tuple[int, int]], skip: int
) -> tuple[list[Span], set[int]]:
    """*found* with the spaces before each citation, and with the emphasis that
    holds nothing else; and where the text of each emphasis starts. *skip* is the
    header's own Strong token."""
    if not found:
        return [], set()
    before: list[Span] = []
    for a, b in found:
        while a > 0 and content[a - 1] in " \t" and not _backslashed(content, a - 1):
            a -= 1
        before.append((a, b, ""))
    merged = _union(before)
    starts, ends = [a for a, _, _ in merged], [b for _, b, _ in merged]
    # filled[i]: the offset of the first character from i on that is not blank.
    filled = [len(content)] * (len(content) + 1)
    for i in range(len(content) - 1, -1, -1):
        filled[i] = filled[i + 1] if content[i].isspace() else i
    openers: set[int] = set()
    # Inner pairs come first, so one pass finds emphasis that holds emptied emphasis.
    for o, c in _emphasis_pairs(children):
        if skip >= 0 and o is children[skip]:
            continue
        (start, inner), (stop, end) = _marker_span(o), _marker_span(c)
        openers.add(inner)
        k = bisect_left(ends, end)
        if k < len(ends) and starts[k] <= start:
            continue  # a cut holds it already
        k = bisect_right(ends, inner)
        pos, hit = inner, False
        while k < len(ends) and starts[k] < stop and filled[pos] >= starts[k]:
            pos, hit = max(pos, ends[k]), True
            k += 1
        if not hit or filled[pos] < stop:
            continue
        while start > 0 and content[start - 1] in " \t":
            start -= 1
        i, j = bisect_left(ends, start), bisect_right(starts, end)
        if i < j:
            start, end = min(start, starts[i]), max(end, ends[j - 1])
        starts[i:j] = [start]
        ends[i:j] = [end]
    cuts: list[Span] = []
    for a, b in zip(starts, ends, strict=True):
        # One space stays unless the citation is followed by a space, the end of
        # the line or closing punctuation.
        inside = a and content[a - 1] != "\n" and a not in openers
        if inside and content[a] in " \t" and not _closes(content, b):
            a += 1
        cuts.append((a, b, ""))
    return cuts, openers


# ---------------------------------------------------------------------------
# One inline block: lines
# ---------------------------------------------------------------------------


@dataclass
class _Logical:
    """Content lines that the cuts leave as one line."""

    first: int
    last: int
    text: str  # what is left of them
    kept: list[int]  # the content offset of each character of text, -1 if new
    cut: bool  # something was cut in these lines


def _logical_lines(inline: _Inline, cuts: list[Span]) -> list[_Logical]:
    content = inline.tok.content
    lines: list[_Logical] = []
    n, total = 0, len(inline.starts)
    ends = [b for _, b, _ in cuts]  # in order, as the cuts are apart
    while n < total:
        first = n
        while n + 1 < total:
            # A cut over the line break joins the next line to this one.
            stop = inline.starts[n + 1] - 1
            k = bisect_right(ends, stop)
            if k == len(cuts) or cuts[k][0] > stop:
                break
            n += 1
        stop = inline.starts[n + 1] - 1 if n + 1 < total else len(content)
        lo = inline.starts[first]
        text: list[str] = []
        kept: list[int] = []
        pos = lo
        touched = False
        for k in range(bisect_right(ends, lo), len(cuts)):
            a, b, new = cuts[k]
            if a >= stop:
                break
            touched = True
            for i in range(pos, max(pos, a)):
                text.append(content[i])
                kept.append(i)
            text.extend(new)
            kept.extend([-1] * len(new))
            pos = max(pos, b)
        for i in range(pos, stop):
            text.append(content[i])
            kept.append(i)
        lines.append(_Logical(first, n, "".join(text), kept, touched))
        n += 1
    return lines


def _emptied(line: _Logical) -> bool:
    return line.cut and line.text.strip() in ("", "\\")


def _one_block(block: Token, lines: list[str]) -> bool:
    """True when CommonMark reads *lines* as the text of the block they stand in,
    and as nothing else: no list, quote, heading, break, table, code, HTML block,
    link definition. A line after the first keeps its indentation."""
    text = "\n".join([lines[0].strip(), *(line.rstrip() for line in lines[1:])])
    text = _no_footnotes(text)
    if block.type == "heading_open" and block.markup.startswith("#"):
        source, kinds = f"# {text}", ["heading_open", "inline", "heading_close"]
    elif block.type == "heading_open":
        source, kinds = f"{text}\n===", ["heading_open", "inline", "heading_close"]
    else:
        source, kinds = text, ["paragraph_open", "inline", "paragraph_close"]
    tokens = _SHAPE_MD.parse(source)
    if [t.type for t in tokens] != kinds:
        return False
    read = [line.strip() for line in tokens[1].content.split("\n")]
    return read == [line.strip() for line in text.split("\n")]


def _same_table(content: str, lines: list[str]) -> bool:
    """True when the block was a GFM table to begin with, which CommonMark reads as
    a paragraph, and *lines* are still a table of the same shape."""
    was = [t.type for t in _SHAPE_MD.parse(content)]
    text = "\n".join(lines)
    return "table_open" in was and was == [t.type for t in _SHAPE_MD.parse(text)]


def _escaped(line: str) -> int:
    """Where a backslash goes so that *line* starts no block: before its first
    character, or before the '.' or ')' of a list number."""
    digits = len(line) - len(line.lstrip(string.digits))
    return digits if 0 < digits < len(line) and line[digits] in ".)" else 0


@dataclass
class _Plan:
    cuts: list[Span]
    lines: list[_Logical]
    escapes: list[int]  # content offsets a backslash goes before
    dropped: bool  # the whole declaration header goes

    @property
    def gone(self) -> bool:
        return all(_emptied(line) for line in self.lines)


def _fits(inline: _Inline, lines: list[_Logical]) -> tuple[bool, list[int]]:
    """Whether the lines left are still the text of their block, after the escapes
    that are returned."""
    left = [line for line in lines if not _emptied(line)]
    if not left:
        return True, []
    # A cut at a line's end can leave '---' or '===' too, not only one at its start.
    changed = [
        k for k, line in enumerate(left) if line.cut or (k == 0 and line.first > 0)
    ]
    if not changed:
        return True, []
    # Each line with its indentation under the first one, as the source writes it.
    column = inline.cols[lines[0].first][0]
    texts = [
        " " * max(0, inline.cols[line.first][0] - column) * bool(k) + line.text.strip()
        for k, line in enumerate(left)
    ]
    if _one_block(inline.block, texts) or _same_table(inline.tok.content, texts):
        return True, []
    escapes: list[int] = []
    for k in changed:
        line, text = left[k], texts[k]
        indent = len(text) - len(text.lstrip())
        at = indent + _escaped(text[indent:])
        # A '<' is not escaped: that would show a comment or a tag as text.
        if at >= len(text) or text[at] not in string.punctuation.replace("<", ""):
            continue
        # A line is judged with the one before it, so the whole is parsed once.
        if _one_block(inline.block, texts[max(k - 1, 0) : k + 1]):
            continue
        lead = len(line.text) - len(line.text.lstrip())
        offset = line.kept[lead + at - indent]
        if offset < 0:
            continue
        texts[k] = text[:at] + "\\" + text[at:]
        escapes.append(offset)
    return _one_block(inline.block, texts), escapes


def _plan(
    inline: _Inline, env: dict, walker: _DocumentWalker, headers: str
) -> _Plan | None:
    tok = inline.tok
    declares = id(tok) in walker.declaring
    forms = walker.form_lines.get(id(tok), set())
    content = tok.content
    if not declares and not forms and "[" not in content:
        return None
    children = offset_tokens(tok, env)
    header = None
    if declares:
        try:
            header = _header(content, children)
        except CleanError as e:
            row = inline.rows[0]
            advice = "write the two parentheses of the topic outside the code span"
            raise _refusal(row, walker.src_lines[row], str(e), advice) from None
    found = _cited_spans(tok, env, children, walker.value_lines.get(id(tok), set()))
    cited, openers = _citation_cuts(
        content, children, found, header.strong[0] if header else -1
    )
    content_lines = content.split("\n")
    form_cuts = []
    for n in forms:
        line = content_lines[n]
        a = inline.starts[n] + len(line) - len(line.lstrip())
        form_cuts.append((a, a + len(line.strip()), ""))

    def plan(drop: bool) -> tuple[bool, _Plan]:
        cuts: list[Span] = [*form_cuts, *cited]
        if header:
            if drop:
                cuts.append((*header.drop, ""))
            else:
                cuts += header.keep
        # The text of a label that is kept starts where the header's marker ends.
        label = header.keep[0][0] if header and not drop else -1
        cuts = _from_line_start(content, _union(cuts), openers, label)
        if header and not drop:
            cuts = _from_label_end(content, cuts, header.topic[1])
        lines = _logical_lines(inline, cuts)
        ok, escapes = _fits(inline, lines)
        # A dropped header that has a topic is kept rather than escaped around.
        if drop and labelled:
            ok = ok and not escapes
        return ok, _Plan(cuts, lines, escapes, drop and header is not None)

    drop = labelled = False
    if header:
        a, b = header.topic
        topic = list(content[a:b])
        for lo, hi, _ in cited:
            for i in range(max(lo, a), min(hi, b)):
                topic[i - a] = " "
        # A topic that was only a citation leaves no label to keep.
        labelled = bool(_BREAKS_RE.sub("", "".join(topic)).strip()) or a == b
        drop = headers == "drop" or not labelled
    ok, result = plan(drop)
    if not ok and drop and labelled:
        # The text after the header would become something else: keep the topic.
        ok, result = plan(False)
    # A result that still does not fit is left to _verify.
    return result if result.cuts else None


def _from_line_start(
    content: str, cuts: list[Span], openers: set[int], label: int
) -> list[Span]:
    """*cuts*, one that starts a line, or the text of an emphasis (*openers*),
    taking the spaces after it too, such as the one a citation right after a
    dropped header leaves. Where a header's label starts (*label*, -1 for none), as
    after citations that start its topic, line breaks go too: no white space may
    follow the '**'."""
    out: list[Span] = []
    for a, b, new in cuts:
        if not new and a <= label:
            # The next cut may start where this one ends.
            b = label = _BREAKS_RE.match(content, b).end()  # type: ignore[union-attr]
        elif not new and (a == 0 or content[a - 1] == "\n" or a in openers):
            while b < len(content) and content[b] in " \t":
                b += 1
        out.append((a, b, new))
    return _union(out)


def _from_label_end(content: str, cuts: list[Span], end: int) -> list[Span]:
    """*cuts*, the one at the *end* of a header's label, as after citations that end
    its topic, taking the white space before it too, with line breaks."""
    out: list[Span] = []
    for a, b, new in reversed(cuts):
        if a <= end <= b:
            while a and (
                content[a - 1] == "\n"
                or (content[a - 1] in " \t" and not _backslashed(content, a - 1))
                or (content[a] == "\n" and _backslashed(content, a))
            ):
                a -= 1
            end = a  # the cut before this one may end here
        out.append((a, b, new))
    return _union(out)


def _union(spans: list[Span]) -> list[Span]:
    """*spans* in order, overlapping ones as one. A span inside a cut goes with it."""
    out: list[Span] = []
    # An insertion at the start of a cut stays in front of it.
    for a, b, new in sorted(spans, key=lambda s: (s[0], s[0] != s[1], -s[1])):
        if out and a < out[-1][1]:
            prev = out[-1]
            out[-1] = (prev[0], max(prev[1], b), prev[2])
        elif out and a == out[-1][1] and not new and not out[-1][2] and a < b:
            out[-1] = (out[-1][0], b, "")  # two cuts that meet are one
        else:
            out.append((a, b, new))
    return sorted(out, key=lambda s: (s[0], s[1]))


# ---------------------------------------------------------------------------
# The whole document
# ---------------------------------------------------------------------------


@dataclass
class _Container:
    """A blockquote or list item, or the document, with the blocks directly in it."""

    tok: Token | None
    children: list[_Container | Token] = field(default_factory=list)


def _tree(tokens: list[Token]) -> _Container:
    root = _Container(None)
    stack = [root]
    for tok in tokens:
        if tok.type in ("blockquote_open", "list_item_open"):
            node = _Container(tok)
            stack[-1].children.append(node)
            stack.append(node)
        elif tok.type in ("blockquote_close", "list_item_close"):
            stack.pop()
        elif tok.block and tok.map and tok.nesting >= 0 and tok.type != "inline":
            if tok.type not in ("bullet_list_open", "ordered_list_open"):
                stack[-1].children.append(tok)
    return root


class _CleanDocument:
    def __init__(self, text: str, doc_path: str, cfg: dict, headers: str) -> None:
        self.text = text
        self.lines, self.ends, self.starts = _split_lines(text)
        # The empty line after a final newline is no line of the document.
        self.count = len(self.lines)
        walker = walk_document(_newline_translated(text), doc_path, cfg)
        walker.walk()
        self.walker = walker
        self.headers = headers
        self.edits: list[Span] = []
        self.dropped: set[int] = set()  # first rows of the headers that go whole
        self.gone: set[int] = set()  # rows that go as a whole

    def trimmed(self, a: int, b: int) -> range:
        """The rows of a token's map without trailing blank rows."""
        b = min(b, self.count)
        while b > a and not self.lines[b - 1].strip(" \t>"):
            b -= 1
        return range(a, b)

    def at(self, inline: _Inline, p: int) -> int:
        """The source offset of content offset *p*."""
        n = inline.line_of(p)
        col, lead, size = inline.cols[n]
        c = min(max(p - inline.starts[n] - lead, 0), size)
        return self.starts[inline.rows[n]] + col + c

    def end_at(self, inline: _Inline, p: int) -> int:
        """The source offset just past content offset *p* - 1; the text of the line of
        *p* when only its indentation, or the line break, stands before *p*."""
        n = inline.line_of(p)
        if p - inline.starts[n] <= inline.cols[n][1]:
            return self.at(inline, p)  # with the quote markers or indentation
        return self.at(inline, p - 1) + 1

    def inline_edits(self, inline: _Inline, plan: _Plan) -> None:
        def start_of(line: _Logical) -> int:
            return self.at(inline, inline.starts[line.first])

        def end_of(line: _Logical) -> int:
            n = line.last
            col, _, size = inline.cols[n]
            return self.starts[inline.rows[n]] + col + size

        for a, b, new in plan.cuts:
            s = self.at(inline, a)
            self.edits.append((s, max(s, self.end_at(inline, b)), new))
        for p in plan.escapes:
            s = self.at(inline, p)
            self.edits.append((s, s, "\\"))
        lines = plan.lines
        left = [k for k, line in enumerate(lines) if not _emptied(line)]
        first, last = left[0], left[-1]
        if first:
            # The first line left takes the first line's container markers.
            self.edits.append((start_of(lines[0]), start_of(lines[first]), ""))
        for line in lines[first + 1 : last]:
            if _emptied(line):
                row, stop = inline.rows[line.first], inline.rows[line.last] + 1
                self.edits.append((self.starts[row], self.starts[stop], ""))
        if last + 1 < len(lines):
            end = end_of(lines[last])
            text = lines[last].text.rstrip()
            # A hard break's backslash would be left as text.
            if _backslashed(text, len(text)):
                kept = lines[last].kept[len(text) - 1]
                if kept >= 0:
                    self.edits.append((self.at(inline, kept), end, ""))
            self.edits.append((end, end_of(lines[-1]), ""))

    def containers(self, node: _Container, removed: set[int]) -> bool:
        """Add to self.gone the rows of each blockquote and list item of *node*
        that nothing is left in; True when that is so for *node* itself."""
        empty = bool(node.children)
        for child in node.children:
            if isinstance(child, _Container):
                empty = self.containers(child, removed) and empty
            else:
                empty = empty and child.map is not None and child.map[0] in removed
        if not empty or node.tok is None or node.tok.map is None:
            return False
        rows = self.trimmed(*node.tok.map)
        if node.tok.type == "blockquote_open":
            # A bare '>' at the end is part of the quote.
            stop = min(node.tok.map[1], self.count)
            while stop > rows.stop and not self.lines[stop - 1].strip():
                stop -= 1
            rows = range(rows.start, stop)
        for row in rows:
            rest = self.lines[row].strip(" \t>")
            marker = rest in ("", "-", "+", "*") or rest.rstrip(".)").isdigit()
            if row not in self.gone and not marker:
                return False  # a line with no token, such as a link definition
        self.gone.update(rows)
        return True

    def marker_end(self, row: int, chain: list[Token]) -> int:
        """The column after the markers of the containers *chain*, outer first, on
        *row*."""
        line, pos = self.lines[row], 0
        for tok in chain:
            while pos < len(line) and line[pos] in " \t":
                pos += 1
            if tok.type == "blockquote_open":
                if line[pos : pos + 1] == ">":
                    pos += 1
            elif tok.map and tok.map[0] == row:
                while pos < len(line) and line[pos] in string.digits:
                    pos += 1
                pos += 1
                while pos < len(line) and line[pos] in " \t":
                    pos += 1
        return pos

    def pull_up(
        self, node: _Container, chain: list[Token], heads: dict[int, tuple[int, str]]
    ) -> None:
        """A list item whose first line goes, and that keeps other content, keeps
        its marker: the next line left moves up to it. *heads* gets, per line that
        moves up, the first line it replaces and the markers it gets, those of
        nested items side by side."""
        here = [*chain, node.tok] if node.tok else chain
        for child in node.children:
            if isinstance(child, _Container):
                self.pull_up(child, here, heads)
        tok = node.tok
        if tok is None or tok.type != "list_item_open" or tok.map is None:
            return
        row, stop = tok.map[0], min(tok.map[1], self.count)
        if row not in self.gone:
            return
        following = next(
            (
                r
                for r in range(row + 1, stop)
                if r not in self.gone and self.lines[r].strip(" \t>")
            ),
            None,
        )
        if following is None:
            return
        head = self.lines[row][: self.marker_end(row, here)]
        if not head.endswith((" ", "\t")):
            head += " "
        if following in heads:
            inner = heads[following][1].ljust(len(head))
            pairs = zip(head.ljust(len(inner)), inner, strict=True)
            head = "".join(a if b == " " else b for a, b in pairs)
        heads[following] = row, head

    def move_up(self, heads: dict[int, tuple[int, str]]) -> set[int]:
        """The edits of pull_up, and the lines that they replace."""
        pulled: set[int] = set()
        for following, (row, head) in heads.items():
            line = self.lines[following]
            width = len(head)
            if line[:width].strip(" \t>"):
                width = len(line) - len(line.lstrip(" \t>"))
            tokens = _BLOCK_MD.parse(head.lstrip(" \t>") + line[width:])
            if any(t.type == "hr" for t in tokens):
                # '- ---' is a thematic break: the marker stays on a line of its own.
                end = head.rstrip() + (self.ends[row] or "\n")
                self.edits.append((self.starts[row], self.starts[following], end))
            else:
                end_of_head = self.starts[following] + width
                self.edits.append((self.starts[row], end_of_head, head))
            pulled.update(range(row, following))
        return pulled

    def remove_rows(self, pulled: set[int]) -> None:
        """Cut the rows that go, and one of two blank lines that would meet."""
        def blank(row: int) -> bool:
            return not self.lines[row].strip(" \t>")

        rows = sorted(self.gone)
        runs: list[list[int]] = []
        for row in rows:
            if runs and row == runs[-1][1] + 1:
                runs[-1][1] = row
            else:
                runs.append([row, row])
        lo = hi = -1  # the run before, with what it took
        for i, j in runs:
            if i in pulled:
                continue
            # With the blank lines that earlier runs took.
            while i - 1 in self.gone and i - 1 not in pulled:
                if lo <= i - 1 <= hi:
                    i = lo
                    break
                i -= 1
            while j + 1 in self.gone:
                j += 1
            lo, hi = i, j + 1
            before, after = i - 1, j + 1
            if after >= self.count:
                if before >= 0 and blank(before):
                    self.gone.add(before)
            elif blank(after) and (before < 0 or blank(before)):
                drop = after
                if before >= 0 and self.lines[before].count(">") > self.lines[
                    after
                ].count(">"):
                    drop = before
                self.gone.add(drop)
        row = 0
        while row < self.count:
            if row not in self.gone or row in pulled:
                row += 1
                continue
            stop = row
            while stop < self.count and stop in self.gone and stop not in pulled:
                stop += 1
            a = self.starts[row]
            b = self.starts[stop - 1] + len(self.lines[stop - 1] + self.ends[stop - 1])
            # A document with no final newline does not get one.
            if stop == self.count and not self.ends[stop - 1] and row:
                a -= len(self.ends[row - 1])
            self.edits.append((a, b, ""))
            row = stop

    def spans(self) -> list[Span]:
        walker = self.walker
        tokens = walker.tokens
        removed: set[int] = set()  # the first row of each block that goes
        for k, tok in enumerate(tokens):
            if tok.type != "inline" or tok.map is None:
                continue
            block = tokens[k - 1]
            if "[" not in tok.content and id(tok) not in walker.declaring:
                continue
            inline = _place_inline(tok, block, walker.src_lines)
            plan = _plan(inline, walker.md_env, walker, self.headers)
            if plan is None:
                continue
            if plan.dropped:
                self.dropped.add(tok.map[0])
            if plan.gone:
                first, stop = block.map or tok.map
                removed.add(first)
                self.gone.update(self.trimmed(first, stop))
            else:
                self.inline_edits(inline, plan)
        if self.gone:
            tree = _tree(tokens)
            self.containers(tree, removed)
            heads: dict[int, tuple[int, str]] = {}
            self.pull_up(tree, [], heads)
            self.remove_rows(self.move_up(heads))
        edits = _union(self.edits)
        return _union(edits + self.repairs(edits))

    def repairs(self, edits: list[Span]) -> list[Span]:
        """A blank line before each block that would now run into the text above
        it, and one at the start if the text now opens like front matter."""
        if not edits:
            return []
        cleaned, pieces = _applied(self.text, edits)
        translated = _newline_translated(cleaned)
        newline = next((end for end in self.ends if end), "\n")
        if (
            _frontmatter_blanked(translated) != translated
            and _frontmatter_blanked(_newline_translated(self.text))
            == _newline_translated(self.text)
        ):
            return [(0, 0, newline)]
        blocks: dict[int, int] = {}  # first row -> the quotes open around the block
        depth = 0
        for t in self.walker.tokens:
            if t.map and t.block and t.nesting >= 0:
                blocks.setdefault(t.map[0], depth)
            if t.type in ("blockquote_open", "blockquote_close"):
                depth += t.nesting
        lines, _, starts = _split_lines(cleaned)
        parsed = _BLOCK_MD.parse(_no_footnotes(_frontmatter_blanked(translated)))
        found = {t.map[0] for t in parsed if t.map and t.block and t.nesting >= 0}
        offsets = [p[0] for p in pieces]
        added: list[Span] = []
        for n, line in enumerate(lines):
            if n in found or not n or not lines[n - 1].strip(" \t>"):
                continue
            first = starts[n] + len(line) - len(line.lstrip(" \t>"))
            k = bisect_right(offsets, first) - 1
            if k < 0 or first - pieces[k][0] >= pieces[k][2]:
                continue
            at = pieces[k][1] + first - pieces[k][0]
            row = bisect_right(self.starts, at) - 1
            if row not in blocks:
                continue
            # Only the quotes around the block: with its own, two would join.
            prefix = line[: len(line) - len(line.lstrip(" \t>"))]
            marks = [m.end() for m in re.finditer(">", prefix)]
            around = min(blocks[row], len(marks))
            quote = line[: marks[around - 1]] if around else ""
            # The line's start in the source: in the piece that holds it, or, when
            # new text starts the line, just past the piece before it.
            k = bisect_right(offsets, starts[n]) - 1
            if k >= 0 and starts[n] - pieces[k][0] < pieces[k][2]:
                begin = pieces[k][1] + starts[n] - pieces[k][0]
            else:
                begin = pieces[k][1] + pieces[k][2] if k >= 0 else 0
            added.append((begin, begin, quote + newline))
        return added


def _applied(text: str, spans: list[Span]) -> tuple[str, list[tuple[int, int, int]]]:
    """*text* with *spans* replaced, and (offset in the result, offset in *text*,
    length) of each piece of *text* that is kept."""
    out: list[str] = []
    pieces: list[tuple[int, int, int]] = []
    size = pos = 0
    for a, b, new in [*spans, (len(text), len(text), "")]:
        if a > pos:
            pieces.append((size, pos, a - pos))
            out.append(text[pos:a])
            size += a - pos
        out.append(new)
        size += len(new)
        pos = max(pos, b)
    return "".join(out), pieces


# ---------------------------------------------------------------------------
# The check of the result
# ---------------------------------------------------------------------------


def _residue_line(text: str, cfg: dict, doc_path: str) -> int | None:
    """The first line of *text* that holds proseDAG syntax, or None."""
    walker = walk_document(_newline_translated(text), doc_path, cfg, lenient=True)
    ir = walker.walk()
    found = [attr.line for attr in ir.attrs.values()]
    found += [site[3] for site in ir.edge_sites]
    found += [line for sites in ir.refs.values() for line, _ in sites]
    found += [setting.line for setting in walker.meta_settings]
    return min(found, default=None)


# What the parser read as syntax, in offsets of one inline's content. This takes
# nothing from the cutter but _marker_span and _source_length, which give where a
# token stands.


def _read_citations(
    tok: Token, env: dict, children: list[Token], values: set[int]
) -> list[tuple[int, int]]:
    """(start, end) of each citation bracket that names a target, with the whole of a
    link whose bracket it takes."""
    prose: list[str] = []
    at: list[int] = []  # the content offset of each prose character
    links: list[tuple[int, int, int]] = []  # '[', ']' and end
    open_links: list[tuple[int, int]] = []
    for c, part in _prose_token_parts(tok, env, children):
        pos = c.meta["pos"]
        if c.type == "link_open" and c.markup != "autolink":
            pos -= 1
            open_links.append((pos, pos + _source_length(c)))
        elif c.type == "link_close" and c.markup != "autolink":
            start, end = open_links.pop()
            links.append((start, pos, end))
        prose.append(part)
        step = 1 if c.type == "text" else 0
        at += [pos + step * i for i in range(len(part))]
    read = "".join(prose)
    named = {start for _, targets, start in citation_clauses(read) if targets}
    links.sort()
    link_starts = [link[0] for link in links]
    breaks = [i for i, ch in enumerate(tok.content) if ch == "\n"]
    out: list[tuple[int, int]] = []
    for bracket in _brackets(read):
        if bracket.start not in named:
            continue
        a, b = at[bracket.start], at[bracket.close] + 1
        if bisect_right(breaks, a - 1) in values:
            continue
        k = bisect_left(link_starts, b) - 1
        while k >= 0 and links[k][2] > a:
            start, close, end = links[k]
            if a <= start < b or a <= close < b:
                a, b = min(a, start), max(b, end)
            k -= 1
        out.append((a, b))
    return out


def _read_header(
    content: str, children: list[Token], dropped: bool, cited: set[int], keep: bool
) -> set[int]:
    """The offsets of a declaration header that are syntax: its type, qualifier and
    aliases, or, when *dropped*, all of it. In "keep" mode only a header whose topic
    is all citations may be dropped."""
    first = first_span_index(children)
    close = span_close_index(children, first)
    opener, closer = _marker_span(children[first]), _marker_span(children[close])
    chars: list[tuple[str, int, int]] = []
    for c, piece in span_pieces(children, first, close):
        pos = c.meta["pos"]
        if c.type == "text":
            chars += [(ch, pos + i, pos + i + 1) for i, ch in enumerate(piece)]
        else:
            end = pos + (1 if c.type.endswith("break") else _source_length(c))
            chars += [(ch, pos, end) for ch in piece]
    # A tab, written or decoded, is HeaderWs as a space is (S4 [header-grammar]).
    chars = [(" " if c == "\t" else c, a, b) for c, a, b in chars]
    chars = [c for c in chars if not c[0].isspace() or c[0] == " "]
    while chars and chars[-1][0] == " ":
        chars.pop()
    while chars and chars[0][0] == " ":
        chars.pop(0)
    colon = chars.pop() if chars and chars[-1][0] == ":" else None
    raw = "".join(c[0] for c in chars).rstrip()
    prefix, shape = _NODE_HEADER_PREFIX_RE.match(raw), header_shape(raw)
    if prefix is None or shape is None:
        return set()  # not met: the walk declared this header
    topic = chars[prefix.end() : prefix.end() + len(shape[2])]
    topic = [c for c in topic if c[0] != " "]
    lo = prefix.end()
    start, end = chars[lo - 1][2], chars[lo + len(shape[2])][1]  # in the parentheses
    # A hard break's backslash beside a parenthesis is as blank as its line break.
    while start < end and (content[start].isspace() or content[start:start + 2] == "\\\n"):
        start += 1
    # White space before citations that end the topic goes with them.
    while end > start and (
        content[end - 1].isspace()
        or end - 1 in cited
        or (content[end] == "\n" and _backslashed(content, end))
    ):
        end -= 1
    label = set(range(start, end))
    if dropped and not (keep and any(i not in cited for c in topic for i in [c[1]])):
        end = closer[1] if colon else content.find(":", closer[1]) + 1
        return set(range(opener[0], end))
    if colon:
        label |= set(range(colon[1], colon[2]))
    return set(range(opener[1], closer[0])) - label


def _emptied_emphasis(children: list[Token], gone: set[int]) -> None:
    """Add to *gone* the markers of emphasis that holds syntax and nothing else."""
    # Per open emphasis, the outermost first: [holds syntax, holds other, opener].
    stack: list[list] = [[False, False, None]]
    for c in children:
        if c.type in ("em_open", "strong_open"):
            stack.append([False, False, c])
        elif c.type in ("em_close", "strong_close") and len(stack) > 1:
            syntax, other, opener = stack.pop()
            markers = [*range(*_marker_span(opener)), *range(*_marker_span(c))]
            if syntax and not other:
                gone.update(markers)
            # A header's own markers are syntax already.
            syntax = syntax or markers[0] in gone
            stack[-1][0] |= syntax
            stack[-1][1] |= other or markers[0] not in gone
        elif c.type == "text":
            pos = c.meta["pos"]
            for i, ch in enumerate(c.content):
                if not ch.isspace():
                    stack[-1][0 if pos + i in gone else 1] = True
        elif c.type not in ("softbreak", "hardbreak"):
            stack[-1][0 if c.meta["pos"] in gone else 1] = True


def _emptied_items(
    tokens: list[Token],
    lines: list[str],
    starts: list[int],
    others: Callable[[int], Iterator[int]],
    gone: set[int],
) -> None:
    """Add to *gone* the marker of each list item that holds syntax and nothing
    else. *others* gives the offsets of a row's text, after its markers."""
    used: dict[int, int] = {}  # per row, the column after the last marker taken
    # The open items, after the document: [token, marker, next row to look at,
    # holds syntax, holds other text].
    stack: list[list] = [[None, [], 0, False, False]]

    def look(item: list, stop: int) -> None:
        """The rows of *item* up to *stop* that no item inside it holds."""
        for row in range(item[2], min(stop, len(lines))):
            for i in others(row):
                item[3 if i in gone else 4] = True
        item[2] = max(item[2], stop)

    for tok in tokens:
        if tok.type == "list_item_open" and tok.map:
            row = tok.map[0]
            look(stack[-1], row)
            line = lines[row]
            prefix = _PREFIX_RE.match(line).end()  # type: ignore[union-attr]
            found = _MARKER_RE.search(line, used.get(row, 0), prefix)
            marker: list[int] = []
            if found:
                used[row] = found.end()
                marker = [starts[row] + i for i in range(*found.span())]
            stack.append([tok, marker, row, False, False])
        elif tok.type == "list_item_close" and len(stack) > 1:
            item = stack.pop()
            stop = item[0].map[1]
            look(item, stop)
            if item[3] and not item[4]:
                gone.update(item[1])
                stack[-1][3] = True
            else:
                stack[-1][4] = True
            stack[-1][2] = max(stack[-1][2], stop)


def _source_offset(at: list[tuple[int, list[int]]], offsets: list[int], p: int) -> int:
    """The source offset of content offset *p*, -1 for a line's end (at and offsets
    from _offsets_in_source)."""
    offset, sources = at[bisect_right(offsets, p) - 1]
    return sources[p - offset] if p - offset < len(sources) else -1


def _syntax_offsets(
    walker: _DocumentWalker,
    text: str,
    lines: list[str],
    starts: list[int],
    headers: str,
    dropped: set[int],
) -> tuple[set[int], set[int], dict[int, set[int]]]:
    """The offsets of *text* that must go (what the parser read as syntax, and the
    markers of emphasis, headings and containers that hold nothing else), those that
    may go (the backslash of a hard break), and, per first row of a declaration, the
    offsets in its content of the header's syntax."""
    tokens = walker.tokens
    gone: set[int] = set()
    optional: set[int] = set()
    declared: dict[int, set[int]] = {}
    headings: list[tuple[Token, list[int]]] = []  # heading, offsets of its text
    for k, tok in enumerate(tokens):
        if tok.type != "inline" or not tok.map:
            continue
        forms = walker.form_lines.get(id(tok), set())
        declares = id(tok) in walker.declaring
        if not declares and not forms and "[" not in tok.content:
            continue
        at = _offsets_in_source(tok, tokens[k - 1], lines, starts, {})
        offsets = [offset for offset, _ in at]
        content = tok.content
        children = offset_tokens(tok, walker.md_env)
        cited: set[int] = set()
        values = walker.value_lines.get(id(tok), set())
        for a, b in _read_citations(tok, walker.md_env, children, values):
            cited.update(range(a, b))
        syntax = set(cited)
        for n in forms:
            end = offsets[n + 1] if n + 1 < len(offsets) else len(content)
            syntax.update(range(offsets[n], end))
        if declares:
            row = tok.map[0]
            _emptied_emphasis(children, cited)
            declared[row] = _read_header(
                content, children, row in dropped, cited, headers == "keep"
            )
            syntax |= declared[row]
        _emptied_emphasis(children, syntax)

        source = partial(_source_offset, at, offsets)
        gone.update(source(p) for p in syntax if not content[p].isspace())
        optional.update(
            source(c.meta["pos"])
            for c in children
            if c.type == "hardbreak" and content[c.meta["pos"]] == "\\"
        )
        if tokens[k - 1].type == "heading_open" and syntax:
            headings.append((tokens[k - 1], [source(p) for p in range(len(content))
                                              if not content[p].isspace()]))
    gone.discard(-1)

    def others(row: int) -> Iterator[int]:
        line = lines[row]
        for i in range(_PREFIX_RE.match(line).end(), len(line)):  # type: ignore[union-attr]
            if not line[i].isspace():
                yield starts[row] + i

    for heading, body in headings:
        if heading.map and all(i in gone for i in body):
            # The '#' marks, or the underline, of a heading with no text left.
            atx = heading.markup.startswith("#")
            row = heading.map[0] if atx else heading.map[1] - 1
            gone.update(
                starts[row] + i
                for i, ch in enumerate(lines[row])
                if ch == ("#" if atx else heading.markup) and starts[row] + i not in body
            )

    _emptied_items(tokens, lines, starts, others, gone)
    return gone, optional, declared


def _aligned(
    lines: list[str],
    starts: list[int],
    out_lines: list[str],
    out_starts: list[int],
    gone: set[int],
    optional: set[int],
) -> tuple[list[tuple[int, int]], int | None]:
    """(offset in the source, offset in the result) of each character kept, and the
    offset in the source where the two part: a character that is no syntax is lost,
    or one is there that should not be. Blanks and quote markers are not compared."""

    def shown(lines: list[str], starts: list[int]) -> Iterator[tuple[int, str]]:
        for start, line in zip(starts, lines, strict=True):
            prefix = _PREFIX_RE.match(line).end()  # type: ignore[union-attr]
            for i, ch in enumerate(line):
                if not ch.isspace() and not (ch == ">" and i < prefix):
                    yield start + i, ch

    out = list(shown(out_lines, out_starts))
    pairs: list[tuple[int, int]] = []
    bad: int | None = None
    j = 0
    for i, ch in shown(lines, starts):
        if i in gone:
            continue
        # A backslash put before this character.
        if ch != "\\" and j + 1 < len(out) and out[j][1] == "\\" and out[j + 1][1] == ch:
            j += 1
        if j < len(out) and out[j][1] == ch:
            pairs.append((i, out[j][0]))
            j += 1
        elif i not in optional:
            bad = i
            break
    if bad is None and j < len(out):
        bad = pairs[-1][0] if pairs else 0
    return pairs, bad


def _chains(tokens: list[Token], count: int) -> list[list[str]]:
    """Per line, the blocks that hold it, the outermost first."""
    chains: list[list[str]] = [[] for _ in range(count)]
    for tok in tokens:
        if tok.map and tok.nesting >= 0 and tok.type != "inline":
            for row in range(tok.map[0], min(tok.map[1], count)):
                chains[row].append(f"{tok.type} {tok.tag}")
    return chains


def _offsets_in_source(
    tok: Token,
    opener: Token,
    lines: list[str],
    starts: list[int],
    cursor: dict[int, int],
) -> list[tuple[int, list[int]]]:
    """Per content line of the inline *tok*: its offset in the content, and the
    source offset of each of its characters. *cursor* is the column where the last
    table cell of a row ended."""
    out: list[tuple[int, list[int]]] = []
    offset = 0
    row = tok.map[0] if tok.map else 0
    for n, line in enumerate(tok.content.split("\n")):
        src = lines[row + n] if row + n < len(lines) else ""
        core = line.strip()
        columns: list[int] | range
        if opener.type in ("th_open", "td_open"):
            # A cell reads '\|' as '|'.
            kept = [i for i in range(len(src)) if src[i : i + 2] != "\\|"]
            read = "".join(src[i] for i in kept)
            col = read.find(core, cursor.get(row, 0))
            cursor[row] = col + len(core)
            columns = kept[col : col + len(core)]
        else:
            if opener.type == "heading_open" and opener.markup.startswith("#"):
                col = src.find(core, src.find(opener.markup) + len(opener.markup))
            else:
                col = len(src.rstrip()) - len(core)
            columns = range(col, col + len(core))
        if col < 0 or "".join(src[i] for i in columns) != core:
            raise _refusal(row + n, src, "the syntax here cannot be located")
        lead = len(line) - len(line.lstrip())
        out.append((offset, [-1] * lead + [starts[row + n] + i for i in columns]))
        offset += len(line) + 1
    return out


def _atoms(
    children: list[Token], header: set[int]
) -> Iterator[tuple[object, int | None]]:
    """(construct or visible character, offset in the content) of an inline, with
    _SPACE for white space. A line break at an offset of *header*, the syntax of a
    declaration header, is white space there (S4 [header-grammar]). A hard break has
    no offset: no cut may take it from between two texts."""
    for c in children:
        if c.type == "text":
            for i, ch in enumerate(c.content):
                yield (_SPACE, None) if ch.isspace() else (ch, c.meta["pos"] + i)
        elif c.type == "text_special":
            yield from ((ch, c.meta["pos"]) for ch in c.content)
        elif c.type in ("softbreak", "hardbreak") and c.meta["pos"] in header:
            yield _SPACE, None
        elif c.type == "hardbreak":
            yield _SPACE, None
            yield "br", None
        elif c.type in ("em_open", "em_close", "strong_open", "strong_close"):
            continue  # a marker that stops being one is a character of the text
        elif c.type == "link_open":
            # A link's rule pushes link_open after it has moved past the '['.
            pos = c.meta["pos"] - (c.markup != "autolink")
            yield ("a", c.attrGet("href"), c.attrGet("title")), pos
        elif c.type == "image":
            yield ("image", c.attrGet("src"), c.attrGet("title"), c.content), c.meta["pos"]
        elif c.type == "softbreak":
            yield _BREAK, None
        else:
            yield (c.type, c.content), c.meta["pos"]


def _shown(atoms: list[object]) -> tuple[object, list[int]]:
    """*atoms* as they are compared, None for nothing: no hard break at an edge or
    twice, and HTML alone as the HTML block it is once it starts a line. With them,
    for each, what stands right before it: nothing (0), white space (1) or a line
    break (2)."""
    out: list[object] = []
    spaced: list[int] = []
    # What stands before the next atom. A space before syntax that goes (_GONE, or
    # _END for a citation's last ']') goes with it; a line break stays, unless it
    # is inside the syntax.
    before = 0
    inside = False
    for atom in atoms:
        if atom in (_GONE, _END):
            inside = atom == _GONE
            before = before if before == 2 else 0
        elif atom == _SPACE:
            before = max(before, 1)
        elif atom == _BREAK:
            if not inside:
                before = 2
        else:
            if atom != "br" or (out and out[-1] != "br"):
                out.append(atom)
                spaced.append(before)
            before, inside = 0, False
    if out and out[-1] == "br":
        out.pop()
    if out and all(isinstance(a, tuple) and a[0] == "html_inline" for a in out):
        html = "".join("".join(a[1].split()) for a in out)  # type: ignore[index]
        return ("html", html), []
    return out or None, spaced


def _glued(was: tuple[object, list[int]], now: tuple[object, list[int]]) -> bool:
    """True when two things of a block with the same atoms lost the line break
    between them, or the white space, other than before closing punctuation or a
    closing marker."""
    atoms = was[0]
    if not isinstance(atoms, list):
        return False
    return any(
        atoms[i - 1] != "br"
        and not (isinstance(atoms[i - 1], tuple) and atoms[i - 1][0] == "a")
        and (
            was[1][i] == 2 > now[1][i]
            or (
                was[1][i]
                and not now[1][i]
                and not (isinstance(atoms[i], str) and atoms[i] in _CLOSERS)
                and atoms[i] != ("/a",)
            )
        )
        for i in range(1, len(atoms))
    )


def _blocks(
    tokens: list[Token],
    env: dict,
    lines: list[str],
    starts: list[int],
    gone: list[int],
    declared: dict[int, set[int]],
) -> list[tuple[tuple[object, list[int]], int, int]]:
    """(what it shows, as _shown gives it, first line, the line after it) of each inline and HTML block,
    without the syntax at the offsets *gone*; *declared* as _syntax_offsets gives
    it."""
    syntax = set(gone)
    out: list[tuple[tuple[object, list[int]], int, int]] = []
    cursor: dict[int, int] = {}
    for k, tok in enumerate(tokens):
        if tok.type == "html_block" and tok.map:
            html = ("html", "".join(tok.content.split()))
            out.append(((html, []), tok.map[0], tok.map[1]))
        if tok.type != "inline" or not tok.map:
            continue
        row, stop = tok.map
        end = starts[stop] if stop < len(starts) else starts[-1] + len(lines[-1])
        first = bisect_left(gone, starts[row])
        touched = first < len(gone) and gone[first] < end
        atoms: list[object] = []
        if touched:
            at = _offsets_in_source(tok, tokens[k - 1], lines, starts, cursor)
            offsets = [offset for offset, _ in at]
            for atom, p in _atoms(offset_tokens(tok, env), declared.get(row, set())):
                if p is not None:
                    offset, sources = at[bisect_right(offsets, p) - 1]
                    if sources[min(p - offset, len(sources) - 1)] in syntax:
                        # White space before what goes is no space before the next.
                        atoms.append(_END if atom == "]" else _GONE)
                        continue
                atoms.append(atom)
        else:
            # The cursor of a table row moves on for the cells that are read.
            atoms = [atom for atom, _ in _atoms(offset_tokens(tok, env), set())]
        shown = _shown(atoms)
        if shown[0] is not None:
            out.append((shown, row, stop))
    return out


def _verify(
    text: str,
    output: str,
    walker: _DocumentWalker,
    cfg: dict,
    headers: str = "keep",
    dropped: set[int] = frozenset(),  # type: ignore[assignment]
) -> None:
    """CleanError unless *output* is *text* without its proseDAG syntax: it holds
    none, every other character is there, and, as CommonMark with tables reads both,
    each line is in the same blocks and each block shows what it showed. *walker*
    has walked *text*; *dropped* are the rows of the headers that go whole."""
    lines, _, starts = _split_lines(text)
    out_lines, _, out_starts = _split_lines(output)
    gone_set, optional, declared = _syntax_offsets(
        walker, text, lines, starts, headers, dropped
    )
    gone = sorted(gone_set)
    pairs, bad = _aligned(lines, starts, out_lines, out_starts, gone_set, optional)

    def row_of(offset: int) -> int:
        return bisect_right(starts, offset) - 1

    def refuse(
        reading: int, problem: str, stop: int = 0, advice: str = _APART
    ) -> CleanError:
        """The error at line *reading*, naming the syntax: the first in the block
        that ends before row *stop*, else the nearest before it."""
        a = starts[reading]
        b = starts[stop] if 0 < stop < len(starts) else a + len(lines[reading])
        k = bisect_left(gone, a)
        if not (stop and k < len(gone) and gone[k] < b):
            k = max(bisect_left(gone, b) - 1, 0)
        row = row_of(gone[k]) if gone else reading
        return _refusal(row, lines[row], problem, advice, reading)

    line = _residue_line(output, cfg, walker.doc_path)
    if line is not None:
        at = out_starts[line - 1]
        at += _PREFIX_RE.match(out_lines[line - 1]).end()  # type: ignore[union-attr]
        ordered = [p[1] for p in pairs]
        k = min(bisect_left(ordered, at), len(pairs) - 1)
        reading = row_of(pairs[k][0]) if pairs else 0
        read = lines[reading].lstrip()
        advice = _APART
        if read.startswith(("[meta:", "[edge:")) and reading:
            advice = f"write line {reading + 1} with its own '>', as the line above has"
        elif output[at : at + 2] in ("**", "__"):
            advice = "reword the topic: the label left would itself be read as a header"
        raise refuse(
            reading, "this would still be read as proseDAG syntax", advice=advice
        )
    if bad is not None:
        raise refuse(row_of(bad), "removing the syntax would lose or move other text")

    env: dict = {}
    out_env: dict = {}
    shape = _no_footnotes(_frontmatter_blanked(_newline_translated(text)))
    source = _SHAPE_MD.parse(shape, env)
    result = _SHAPE_MD.parse(
        _no_footnotes(_frontmatter_blanked(_newline_translated(output))), out_env
    )
    was, now = _chains(source, len(lines)), _chains(result, len(out_lines))
    kept = [p[0] for p in pairs]
    for row, line_text in enumerate(lines):
        # The first character of the line that stays and is no list marker.
        prefix = _PREFIX_RE.match(line_text).end()  # type: ignore[union-attr]
        k = bisect_left(kept, starts[row] + prefix)
        if k == len(kept) or kept[k] >= starts[row] + len(line_text):
            continue
        out_row = bisect_right(out_starts, pairs[k][1]) - 1
        old, new = was[row], now[out_row]
        html = old[-1:] == ["paragraph_open p"] and new == [*old[:-1], "html_block "]
        if old == new or html:
            continue
        problem = "removing the syntax would change which block a line is in"
        item = "list_item_open li"
        error = refuse(row, problem)
        if new.count(item) > old.count(item) and gone:
            at = row_of(gone[max(bisect_left(gone, starts[row]) - 1, 0)])
            if _indent(lines[at]) < _indent(line_text):
                error = refuse(
                    row,
                    problem,
                    advice=f"indent line {at + 1}, and the rest of its quote or "
                    "paragraph, into the list item, as far as the item's text",
                )
        raise error

    lines_shape = _split_lines(_no_footnotes(text))[0]
    expected = _blocks(source, env, lines_shape, starts, gone, declared)
    out_shape = _split_lines(_no_footnotes(output))[0]
    found = _blocks(result, out_env, out_shape, out_starts, [], {})
    for n in range(max(len(expected), len(found))):
        if (
            n >= len(expected)
            or n >= len(found)
            or expected[n][0][0] != found[n][0][0]
            or _glued(expected[n][0], found[n][0])
        ):
            row, stop = expected[min(n, len(expected) - 1)][1:] if expected else (0, 1)
            raise refuse(
                row, "removing the syntax would change what a block shows", stop
            )


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" \t"))


def clean_spans(
    text: str,
    config: str | dict | None = None,
    headers: str = "keep",
    doc_path: str = "",
) -> list[tuple[int, int, str]]:
    """The spans of *text* to replace to leave plain Markdown, in order and apart.

    text is a document as its bytes decode, line endings untouched, with or without
    a byte-order mark. headers "keep" turns a declaration header into a bold label
    of its topic; "drop" removes it, unless the text after it would then be read as
    another Markdown construct. Every character outside the spans stays. A document
    with no proseDAG syntax gives no span.

    CleanError, naming the line, when the syntax cannot be removed safely;
    DuplicateNodeError and NestingLimitError as parse() raises them.
    """
    cfg = _config_in_use(config)
    shift = 1 if text.startswith(_BOM) else 0
    body = text[shift:]
    document = _CleanDocument(body, doc_path, cfg, headers)
    spans = document.spans()
    if spans:
        output = _applied(body, spans)[0]
        _verify(body, output, document.walker, cfg, headers, document.dropped)
    return [(a + shift, b + shift, new) for a, b, new in spans]


def apply_spans(text: str, spans: list[tuple[int, int, str]]) -> str:
    """*text* with each span replaced."""
    return _applied(text, spans)[0]
