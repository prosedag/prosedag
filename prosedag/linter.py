"""Advisory Linter Pass (prosedag lint) — ProseDAG CommonMark Specification.

Implements advisory validation rules:
- S3 [alias-resolution]: W_DUPLICATE_ALIAS (a declaration has an alias that an earlier
  declaration of another node has; lint_text compares one document, the 'lint' command
  all the files it reads)
- S4 [header-grammar]: W_SUSPECTED_TYPO (Levenshtein distance <= 2 on Strong headers)
- S4 [header-grammar]: W_MISSING_COLON (Declaration header missing terminal colon,
  also with one other punctuation mark in its place)
- S4 [header-grammar]: W_MALFORMED_HEADER (configured type and colon, but the space
  before the topic is missing, the topic is unbalanced, blank or several
  parenthesised groups, an alias tag breaks the Alias grammar, or a link reference
  definition makes the qualifier or an alias tag a link, so no node is declared)
- S5 [compiler-linter-split]: W_HEADER_NOT_FIRST (a declaration header after only a
  label on its line, right after a '|', or after only a label in a GFM table cell, so
  it declares no node)
- S6 [citation-grammar]: W_UNSPACED_ARROW (Citation arrow missing whitespace before target)
- S6 [citation-grammar]: W_MALFORMED_CITATION (reports a list item of a citation that is not a target,
  an unclosed citation and a malformed F8 [ref-citation] reference citation)
- S6 [citation-grammar]: H_UNTYPED_ARROW, a hint (an arrow citation with a target in a clause with
  no relation; the message gives the F8 [ref-citation] replacement)
- S7 [edge-block-grammar]: W_UNQUOTED_PATH_WITH_SPACES (F6 [cross-boundary-edge] path holding whitespace)
- S7 [edge-block-grammar]: W_MALFORMED_EDGE (a line that gives no F6 edge, a citation on
  it still gives its edge: in a blockquote paragraph, a malformed or lazy `[edge:` line and every other line beside a valid one
  but the header of the paragraph's opening declaration; any `[edge:` line elsewhere)
- S12 [qualifier-policy]: W_UNKNOWN_QUALIFIER (Qualifier unconfigured for node type)
- S11 [config-contract]: W_UNKNOWN_RELATION (typed-citation or F6 [cross-boundary-edge] relation
  that is neither in config 'relations' nor a containment relation)
- S18 [metadata-grammar]: W_MALFORMED_METADATA (an `[meta:` line that gives no metadata: in
  a blockquote paragraph a malformed, lazy or node-less one and, beside a valid F7 line and
  no valid F6 line, every other line that is not an `[edge:` line nor part of the header of
  the paragraph's opening declaration; any `[meta:` line elsewhere), W_DUPLICATE_METADATA_KEY
  (a valid F7 line whose node already has its key)
- S19 [metadata-policy]: W_UNKNOWN_METADATA_KEY (a key outside the node's schema),
  W_INVALID_METADATA_VALUE (a value its spec rejects)
- S14 [immutable-syntax]: E_NESTING_LIMIT (content nested too deeply to be read)
- S5 [compiler-linter-split]: W_EMPHASIS_HEADER (a declaration header in emphasis
  instead of Strong: single asterisks, single underscores or emphasis around Strong)
- S20 [indentation-guards], from the token stream and the source lines, with no
  graph change: W_CONTINUATION_HEADER (a declaration-shaped or heading-shaped line
  that continues a paragraph or a setext heading's text, so it declares no node or
  opens no heading), W_MISALIGNED_INDENT (a line that starts a block indented
  between the marker and the content of a list item that holds the last non-blank
  line before it, or past the marker of an empty item, so the block is not in that
  item), W_INDENTED_CODE_HEADER (a line of an indented code block that is
  declaration-, heading-, citation-, edge- or metadata-shaped; the one read of code
  for its content, FR6 [code-fence-isolation] rule 1; fenced code is never read)
- S8 [scope-stack]: W_SETEXT_DECLARATION (a typed heading whose setext underline, a run
  of '-' or '=', is under its declaration paragraph: the paragraph became a heading, and a
  '-' underline is no thematic break), W_SETEXT_HEADING (an untyped heading with a setext
  underline that ends the scope of at least one node: outside a list it closes an open
  lead or a typed heading's section, in a list item it hides a lead or a list item's node)
"""

from __future__ import annotations

import datetime
import errno
import re
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Collection
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any, NamedTuple

from markdown_it import MarkdownIt
from markdown_it.common.utils import normalizeReference
from markdown_it.token import Token

from prosedag.ir import NodeAttr, _one_line
from prosedag.parsers.markdown_parser import (
    _ALIAS_TAG_RE,
    _NODE_HEADER_PREFIX_RE,
    _TYPE_NAME_RE,
    _UNSPACED_HEADER_PREFIX_RE,
    CROSS_EDGE_LINE_RE,
    CROSS_EDGE_RE,
    MAX_NESTING,
    META_LINE_RE,
    HeadingClosure,
    MetaSetting,
    _config_in_use,
    _frontmatter_blanked,
    _is_target,
    _prose_part,
    _prose_token_parts,
    _read_document,
    alias_is_well_formed,
    citation_clauses,
    citation_non_target_spans,
    commonmark_md,
    cross_edge_matches,
    edge_block_inlines,
    edge_meta_inert_lines,
    extract_node_declaration,
    first_skipped_line,
    header_shape,
    inline_prose_lines,
    inline_tokens,
    lazy_lines,
    line_start_kinds,
    lint_facts,
    malformed_references,
    meta_line_matches,
    offset_tokens,
    quote_markers,
    source_lines,
    span_close_index,
    span_pieces,
    tagged_emphasis,
    topic_is_well_formed,
    unclosed_citations,
    untyped_arrow_citations,
)


@dataclass
class LintWarning:
    code: str
    message: str
    line: int
    file: str = ""


# ---------------------------------------------------------------------------
# Compiled patterns
# ---------------------------------------------------------------------------

# Arrow immediately followed by non-space (missing whitespace)
_UNSPACED_ARROW_RE = re.compile(r"\[(?:->|→)[^\s\]]")

# A character the suggested Strong header writes with a backslash, so that it reads
# back as the same text: '*', '`' and '<', an '_' not between two letters or digits,
# a '\' before ASCII punctuation, and an '&' that starts an entity.
_MARKUP_CHAR_RE = re.compile(
    r"[*`<]|(?<![^\W_])_|_(?![^\W_])|\\(?=[!-/:-@\[-`{-~])|&(?=#?[0-9A-Za-z]+;)"
)
# The same in a header's topic, and '[' and ']', which are text there.
_TOPIC_MARKUP_CHAR_RE = re.compile(_MARKUP_CHAR_RE.pattern + r"|[\[\]]")

# A line break in a header's source, with the spaces around it and a hard break's
# backslash: a quote writes it as one space. An escaped backslash or backtick is
# passed over whole, so a code span after it still opens; a code span is matched
# first, so a backslash in it is literal and stays.
_BREAK_RE = re.compile(r"\\\\(?!\n)|\\`|(?<!`)(`+)(?s:.*?)(?<!`)\1(?!`)|[ \t]*\\?\n[ \t]*")
_SPAN_BREAK_RE = re.compile(r"[ \t]*\n[ \t]*")

# A colon in a header's source: plain, backslash-escaped or a character reference.
_WRITTEN_COLON_RE = re.compile(r"\\?:|&(?:colon|#0*58|#[xX]0*3[aA]);")

# A header after a label (S5 [compiler-linter-split]). _LABEL_PART_RE is one part of a
# label, read on the decoded text without emphasis markers, NUL for inline HTML: a
# number ('4.2', '1)', also after a section sign), up to five letters or digits in '()' or '[]', a letter
# or a roman numeral with '.' or ')', a task box, or a run with no letter and no digit.
_ROMAN = r"m{0,3}(?:cm|cd|d?c{0,3})(?:xc|xl|l?x{0,3})(?:ix|iv|v?i{0,3})"
_LABEL_PART_RE = re.compile(
    r"(?:\xa7[^\S\n]*)?[0-9]+(?:\.[0-9]+)*[.)]?(?![^\W_])"
    r"|\([^\W_]{1,5}\)|\[[^\W_]{1,5}\]|\[[ xX]\]"
    rf"|(?:[^\W\d_]|(?=[ivxlcdm]){_ROMAN}|(?=[IVXLCDM]){_ROMAN.upper()})[.)](?![^\W_])"
    r"|\x00|(?:[^\w\s(\[\x00]|_)+"
)
_MAX_LABEL_PARTS = 4
_TASK_BOX_RE = re.compile(r"\[[ xX]\]")
# A '|' in a label that is a cell border: not escaped, not in inline HTML.
_CELL_BORDER_RE = re.compile(r"<[^>]*>|\\.|(?P<border>\|)", re.S)
# A '|' that separates two cells of a GFM table row, also in a code span or in HTML.
_ROW_PIPE_RE = re.compile(r"(?<!\\)\|")
# A cell of the delimiter row under a GFM table's header row.
_DELIMITER_CELL_RE = re.compile(r"[ \t]*:?-+:?[ \t]*")

# What stat() fails with for a path that names no file.
_MISSING_ERRNOS = frozenset(
    {errno.ENOENT, errno.ENOTDIR, errno.EBADF, errno.ELOOP, errno.ENAMETOOLONG}
)

# The Alias grammar (S4 [header-grammar]) as a message states it.
_ALIAS_RULE = "'@' followed by ASCII letters, digits, '_', '.', ':' or '-'"
# What may stand where a header's terminal colon belongs, the fullwidth colon and
# semicolon included.
_STRAY_PUNCTUATION = (".", ",", ";", "!", "?", "\uff1a", "\uff1b")

# The patterns of the metadata `kind`s that are not any string (S19 [metadata-policy] item 3),
# matched on the whole value, ASCII only.
_KIND_RES = {
    "integer": re.compile(r"-?(0|[1-9][0-9]*)"),
    "number": re.compile(r"-?(0|[1-9][0-9]*)(\.[0-9]+)?([eE][+-]?[0-9]+)?"),
    "boolean": re.compile(r"true|false"),
    "date": re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})"),
}

# A span's 'Type [Q](topic)' whose '[Q](topic)', as written, is a link. A '/', '.',
# '#', '<' or quote in the parentheses makes it a real link (a URL, a file, an anchor,
# a title), not a topic.
_LINKED_QUALIFIER_RE = re.compile(
    r"[A-Z][a-zA-Z0-9_-]*[ \t]+\[[^\[\]]+\]"
    r"\((?:[^/.#<\"'()\[\]]|\([^/.#<\"'()\[\]]*\))+\)"
)
# A header topic's ')' and then, past spaces or tabs, a '[': where the topic ends
# when the brackets after it are no run of alias tags.
_TOPIC_THEN_BRACKET_RE = re.compile(r"\)[ \t]*\[")


def _lint_md() -> MarkdownIt:
    # inline_definitions: a link reference definition is a 'definition' token with
    # its lines, so the indentation guards see the block it starts (S20
    # [indentation-guards] item 2). No other check reads that token type.
    md = commonmark_md({"inline_definitions": True})
    md.inline.ruler.at("emphasis", tagged_emphasis)
    return md


# The CommonMark parser the linter reads a document with: its emphasis delimiters
# carry their source offsets (tagged_emphasis).
_LINT_MD = _lint_md()


# ---------------------------------------------------------------------------
# Levenshtein distance
# ---------------------------------------------------------------------------


def _levenshtein(s1: str, s2: str) -> int:
    if len(s1) > len(s2):
        s1, s2 = s2, s1
    distances = list(range(len(s1) + 1))
    for i2, c2 in enumerate(s2):
        distances_ = [i2 + 1]
        for i1, c1 in enumerate(s1):
            if c1 == c2:
                distances_.append(distances[i1])
            else:
                distances_.append(
                    1 + min(distances[i1], distances[i1 + 1], distances_[-1])
                )
        distances = distances_
    return distances[-1]


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def _doc_path_exists(path: Path) -> bool:
    """Whether path.stat() finds path. What Path.exists() reads as missing on Python
    3.12, and a name too long, is False, so lint reports E_FILE_NOT_FOUND. Every
    other OSError (permission denied) propagates: the file may exist, so it is not
    reported as missing. stat(), since exists() returns False
    for any OSError from Python 3.14."""
    try:
        path.stat()
    except OSError as e:
        if e.errno in _MISSING_ERRNOS:
            return False
        raise
    except ValueError:  # an embedded NUL, or a name the filesystem encoding rejects
        return False
    return True


def lint(doc_path: str, config: str | dict | None = None) -> list[LintWarning]:
    """Return LintWarnings for near-misses in doc_path.

    *config* is read by load_config, as parse() reads it: a dict is validated and
    merged with the defaults exactly like a config file with the same content; a
    config load_config returned is used as it is while unchanged. The config
    is loaded before the path is looked at, as parse() does.

    A missing doc_path gives one E_FILE_NOT_FOUND warning. Any other path that
    cannot be read raises: an OSError (PermissionError for a mode 000 file or a
    file under a mode 000 parent, IsADirectoryError for a directory), or
    UnicodeDecodeError for a file that is not UTF-8.

    W_DUPLICATE_ALIAS compares the declarations of this one file; the 'lint' command
    compares all the files it reads.
    """
    cfg = _config_in_use(config)  # A dict is validated and merged too
    return _finished_warnings([_lint_path(doc_path, cfg)])


class _Document(NamedTuple):
    """One linted document: its warnings, without W_DUPLICATE_ALIAS, which may need
    other documents, and its declarations (LintFacts.declared)."""

    file: str
    warnings: list[LintWarning]
    declared: dict[str, NodeAttr | None]


def _lint_path(doc_path: str, config: dict[str, Any]) -> _Document:
    """lint() of one file up to _finished_warnings, for a config load_config returned."""
    path = Path(doc_path)
    if not _doc_path_exists(path):
        missing = LintWarning(
            code="E_FILE_NOT_FOUND",
            message=f"File not found: {path}",
            line=1,
            file=str(path),
        )
        return _Document(str(path), [missing], {})
    return _lint_document(_read_document(path), config, str(path))


def _finished_warnings(documents: list[_Document]) -> list[LintWarning]:
    """The warnings of *documents*, in their order, with the W_DUPLICATE_ALIAS warnings
    of them all, each message on one line."""
    duplicates = _duplicate_alias_warnings(documents)
    warnings: list[LintWarning] = []
    for document, found in zip(documents, duplicates, strict=True):
        warnings.extend(_merged_by_line(document.warnings, found))
    # A quote or suggestion holds a line break only as written, an entity, not the
    # character an entity or the source has.
    for w in warnings:
        w.message = _one_line(w.message)
    return warnings


def _duplicate_alias_warnings(documents: list[_Document]) -> list[list[LintWarning]]:
    """W_DUPLICATE_ALIAS (S3 [alias-resolution]), one list per document, in line order.

    The first declaration of an alias is the first in the order of *documents*, then
    of lines. Each other node with the alias gets one warning at its line, which
    names that first one. A node is its canonical ID, so an alias written twice in
    a header, and a declaration read twice, give none. An alias that is some node's
    canonical ID gives none either: parse() rejects it on any other node.
    """
    node_ids = {nid for document in documents for nid in document.declared}
    first: dict[str, tuple[str, int, int]] = {}  # alias -> node, document, line
    warned: set[tuple[str, str]] = set()
    result: list[list[LintWarning]] = []
    for index, document in enumerate(documents):
        found: list[LintWarning] = []
        for nid, attr in document.declared.items():
            if attr is None:
                continue
            for alias in dict.fromkeys(attr.aliases):
                if alias in node_ids:
                    continue
                first_nid, first_index, first_line = first.setdefault(
                    alias, (nid, index, attr.line)
                )
                if nid == first_nid or (alias, nid) in warned:
                    continue
                warned.add((alias, nid))
                place = (
                    f"line {first_line}"
                    if first_index == index
                    else f"{documents[first_index].file}:{first_line}"
                )
                found.append(
                    LintWarning(
                        code="W_DUPLICATE_ALIAS",
                        message=(
                            f"alias '{alias}' is declared here and at {place}, so a "
                            "citation of it is ambiguous, with a file part "
                            f"('file.md#{alias}') too. Rename one of the two aliases, "
                            "and the citations that mean its node."
                        ),
                        line=attr.line,
                        file=document.file,
                    )
                )
        result.append(found)
    return result


def _header_line_count(tok: Token, types: set[str]) -> int:
    """How many lines the header of a paragraph's opening declaration takes, else 0.

    The header is the Strong span and its terminal colon (S4 [header-grammar]); a
    wrapped one takes more than one line. It opens a declaration only when the
    parser reads one there.
    """
    children = tok.children or []
    if extract_node_declaration(children, types) is None:
        return 0
    first = next(k for k, c in enumerate(children) if c.type != "text" or c.content.strip())
    _, has_colon = _span_payload(children, first)
    end = _span_end(children, first, has_colon, tok.content)
    return tok.content.count("\n", 0, end) + 1


def _edge_line_warnings(
    tok: Token,
    lazy: set[int],
    inert: set[int],
    header_lines: int,
    item_prefix: str | None,
    src_lines: list[str],
    file_path: str,
) -> list[LintWarning]:
    """F6 [cross-boundary-edge] checks for one blockquote paragraph (S7 [edge-block-grammar]).

    A `[edge:` line the parser does not turn into an edge is flagged, also a
    lazy line, which has fewer '>' than its blockquote depth. So is a prose
    line beside a valid edge line: each line counts on its own, so the
    prose line gives no F6 edge (a citation on it still gives its edge) and the
    author should know. The header_lines lines of the paragraph's opening declaration
    (_header_line_count) are no such prose line. Each
    warning names the line it is about, not the paragraph's first line. A line in
    inert (edge_meta_inert_lines) is an inert line (S7 [edge-block-grammar]) and is
    not checked.
    """
    warnings: list[LintWarning] = []
    first = tok.map[0] + 1 if tok.map else 1
    lines = [bline.strip() for bline in tok.content.split("\n")]
    has_edge = bool(cross_edge_matches(tok.content, lazy, inert))
    markers = quote_markers(tok, src_lines)
    for n, s in enumerate(lines):
        line_no = first + n
        if n in inert:
            continue
        if not s.startswith("[edge:"):
            # A line that starts with `[meta:` is F7's, valid or not (S18 [metadata-grammar]).
            if has_edge and n >= header_lines and s and not s.startswith("[meta:"):
                warnings.append(_malformed_edge_warning(s, line_no, file_path))
            continue
        own = _edge_line_own_warnings(s, line_no, file_path)
        if n not in lazy:
            warnings.extend(own)
            continue
        valid = CROSS_EDGE_RE.match(s) is not None
        # For an invalid line the '>' alone is not enough, so the message adds what
        # the line gets with all of them.
        malformed = [w for w in own if w.code == "W_MALFORMED_EDGE"]
        own = [w for w in own if w.code != "W_MALFORMED_EDGE"]
        warnings.append(
            LintWarning(
                code="W_MALFORMED_EDGE",
                message=_lazy_line_message(
                    s,
                    markers,
                    n,
                    "gives no F6 [cross-boundary-edge] edge",
                    "[edge: <rel>] -> @target",
                    valid,
                    malformed[0].message if malformed else "fix the line too.",
                    item_prefix,
                ),
                line=line_no,
                file=file_path,
            )
        )
        warnings.extend(own)
    return warnings


def _lazy_line_message(
    s: str,
    markers: list[int | None],
    n: int,
    lost: str,
    form: str,
    valid: bool,
    problem: str,
    item_prefix: str | None,
) -> str:
    """The message for line n of a paragraph, a lazy '[edge:' or '[meta:' line s.

    markers is quote_markers' list; lost says what the line does not do. valid: the
    line matches form once it has all its '>'; if not, problem says what else is wrong.
    item_prefix: _item_prefix's, when a list item holds the blockquote, else None.
    """
    some = bool(markers[n])  # A lazy line with some '>' has fewer than its depth.
    depth = markers[0] or 1
    has = "fewer '>' than its blockquote depth" if some else "no '>' of its own"
    as_many = "with as many '>' as the blockquote's depth"
    if item_prefix is not None:
        # The '>' alone is not enough: at the margin it starts a blockquote outside
        # the item. The quoted prefix places each '>' and the indentation.
        item = "to the content of the list item"
        if valid:
            add = f"Write it {as_many}" if some else "Add the '>'"
            hint = f"{add} and indent the line {item}: '{item_prefix}{form}'."
        else:
            add = f"Writing it {as_many}" if some or depth > 1 else "Adding the '>'"
            hint = (
                f"{add} and indenting the line {item}, as in '{item_prefix}', "
                f"is not enough: {problem}"
            )
    elif valid:
        # With some '>' already, the add-the-'>' hint repeats the form the author wrote.
        hint = f"Write it {as_many}." if some else f"Add the '>': '{'> ' * depth}{form}'."
    else:
        # With some '>' already, or a depth over one, what it needs is not one '>'.
        needs = f"Writing it {as_many}" if some or depth > 1 else "Adding the '>'"
        hint = f"{needs} is not enough: {problem}"
    return f"'{s}' has {has} (a lazy continuation line), so it {lost}. {hint}"


def _item_prefix(tok: Token, src_lines: list[str]) -> str:
    """What a line of a paragraph in a blockquote in a list item starts with: the first
    line's blockquote markers and indentation, a list marker as spaces."""
    first = src_lines[tok.map[0] if tok.map else 0].rstrip()
    before = first.removesuffix(tok.content.split("\n")[0].strip())
    return _as_indentation(before).rstrip() + " "


def _as_indentation(before: str) -> str:
    """The start of a source line with its list markers as spaces. A '>' takes one
    space after it, so one right before a list marker gets that space too."""
    spaced = re.sub(r">(?=[^>\s])", "> ", before)
    return re.sub(r"[^>\s]", " ", spaced)


def _edge_line_own_warnings(s: str, line_no: int, file_path: str) -> list[LintWarning]:
    """The warnings for an `[edge:` line with all its '>' (S7 [edge-block-grammar])."""
    m = CROSS_EDGE_LINE_RE.match(s)
    if m:
        # The line has a file path only if it ends in '#@Target'. EdgePath holds no
        # '#', so the last one ends the path.
        path, _, target = m.group(2).rpartition("#")
        blanks = set(re.findall(r"\s", path))
        if blanks and _is_target(target):
            held = "spaces" if blanks == {" "} else "whitespace"
            also = " A path holds no '#' either." if "#" in path else ""
            return [
                LintWarning(
                    code="W_UNQUOTED_PATH_WITH_SPACES",
                    message=(
                        f"F6 [cross-boundary-edge] edge file path '{path}' contains "
                        f"{held}. Use hyphens or underscores instead.{also}"
                    ),
                    line=line_no,
                    file=file_path,
                )
            ]
    # A line the parser does not turn into an edge is ignored.
    if not CROSS_EDGE_RE.match(s):
        return [_malformed_edge_warning(s, line_no, file_path)]
    return []


def _lines_needing_a_blank(tokens: list[Token]) -> set[int]:
    """The source lines, from 0, of headings that, written as _quoting_advice says,
    need a blank line before them: what is above would join or swallow the line.

    A block's containers are the list items and blockquotes that hold it, outermost
    first. A heading's first line takes one when _block_above_takes says so. A later
    line of a heading whose innermost container is a blockquote joins the heading's
    line above it, unless that is a '[meta:' or '[edge:' line, which it may stand
    under.
    """
    needing: set[int] = set()
    containers: list[tuple[str, int]] = []
    above: tuple[int, list[tuple[str, int]], Token | None] = (-1, [], None)
    for i, t in enumerate(tokens):
        if t.type in ("list_item_open", "blockquote_open"):
            containers.append((t.type, i))
        elif t.type in ("list_item_close", "blockquote_close"):
            containers.pop()
        elif t.type in ("paragraph_open", "html_block", "fence") and t.map:
            above = (t.map[1], containers.copy(), t)
        elif t.type == "heading_open" and t.map:
            if containers and containers[-1][0] == "blockquote_open":
                lines = tokens[i + 1].content.split("\n")
                needing.update(
                    t.map[0] + n
                    for n in range(1, len(lines))
                    if not lines[n - 1].strip().startswith(("[meta:", "[edge:"))
                )
            end, held_by, block = above
            if t.map[0] == end and block and _block_above_takes(block, held_by, containers):
                needing.add(t.map[0])
    return needing


def _block_above_takes(
    block: Token, held_by: list[tuple[str, int]], containers: list[tuple[str, int]]
) -> bool:
    """Whether the block that ends right above a heading would take the heading's quoted
    line, and a blank line before the line would stop that.

    held_by are the block's containers and containers the heading's. The advised line
    continues the outermost blockquote or, in a list item, the heading's own containers,
    with a new blockquote if the innermost is not one (which continues a blockquote
    right above). It joins a paragraph that is in all of these, also a deeper one (as a
    lazy continuation line). An HTML block or a fenced code block takes it only when it
    is still open and in exactly these.
    """
    kinds = [kind for kind, _ in containers]
    line_in = containers if "list_item_open" in kinds else containers[:1]
    size = len(line_in)
    if not size or kinds[size - 1] != "blockquote_open":  # a new blockquote
        if [kind for kind, _ in held_by[size : size + 1]] != ["blockquote_open"]:
            return False
        line_in = line_in + held_by[size : size + 1]
    if block.type == "paragraph_open":
        return held_by[: len(line_in)] == line_in
    if held_by != line_in or not _takes_a_line(block, "\n"):
        return False
    # The blank line has the heading's '>', or one for a new blockquote. It closes a
    # deeper quote and the block with it; otherwise the block has to end at a blank line.
    quotes = max(kinds.count("blockquote_open"), 1)
    deeper = [kind for kind, _ in held_by].count("blockquote_open") > quotes
    return deeper or not _takes_a_line(block, "\n\n")


def _takes_a_line(block: Token, breaks: str) -> bool:
    """Whether the block takes a line of text written after it, with breaks between them.
    The block is an HTML block or a fenced code block."""
    content = block.content.rstrip("\n")
    if block.type == "fence":
        # A fence takes every line until its closing fence, which is a line of the
        # block that is no line of its content.
        start, end = block.map or (0, 0)
        return end - start == block.content.count("\n") + 1
    # An HTML block ends at a blank line or at its closing text, by how it starts:
    # read it again with the line after it.
    _, end = _LINT_MD.parse(f"{content}{breaks}x\n")[0].map or (0, 0)
    return end >= content.count("\n") + len(breaks) + 1


def _quoting_advice(
    tok: Token,
    n: int,
    form: str,
    heading: str,
    blank_lines: set[int],
    in_list_item: bool,
    src_lines: list[str],
) -> str:
    """How to write line n of a paragraph or heading that is not in a blockquote paragraph.
    heading is the heading's markup ('##', '=' or '-'), empty for a paragraph; blank_lines
    is _lines_needing_a_blank's.

    Outside a list item the line takes one '>'. In a list item a '>' at the margin
    starts a blockquote outside the item, so the quoted line starts with what stands
    before the first line's text: the indentation, with a list marker as spaces on a
    later line, and no '#' of a heading. It adds a '>', except for a heading that is
    in a blockquote already. Tabs are given as the columns they stand for.

    A heading then becomes a paragraph, so what is around it can join it: the
    underline of a setext heading has to go, the line after a '#' heading needs a
    blank line before it, and so does the quoted line itself when what is above
    would join or swallow it.
    """
    if not (tok.map and (in_list_item or heading)):
        return f"Write it as '> {form}'."
    if in_list_item:
        first = src_lines[tok.map[0]]
        before = first[: first.rfind(tok.content.split("\n")[0].strip())].expandtabs(4)
        if heading.startswith("#"):
            before = before.rstrip().removesuffix(heading)
        # At most one space after the '>': the content of a list item in a blockquote
        # has more, so this is a heading in a blockquote.
        quoted = re.search(r">[ ]?$", before) is not None
        if n:
            before = _as_indentation(before)
        start = before.rstrip() + " " if quoted else before + "> "
        advice = f"In the list item, write it as '{start}{form}'"
    else:
        advice = f"Write it as '> {form}'"
    joins = tok.map[0] + n in blank_lines
    before_it = "a blank line that keeps its '>' before it"
    end = tok.map[1]
    below = src_lines[end] if end < len(src_lines) else ""
    keeps = " that keeps its '>'" if below.lstrip().startswith(">") else ""
    blank = f"a blank line{keeps}"
    text = below.strip(" \t>")
    if heading.startswith("#"):
        blanks = [before_it] if joins else []
        if text:
            # One blank line is named for both places when both keep their '>'.
            blanks.append("after it" if joins and keeps else f"{blank} after it")
        if blanks:
            advice += f", and put {' and '.join(blanks)}"
    elif heading == "=" or (heading and (keeps or text == "--")):
        # Outside a blockquote, any other '-' underline ends the quoted paragraph (as a
        # thematic break or an empty list item), which is harmless.
        if joins:
            advice += f", put {before_it}"
        advice += f", and replace the '{text}' underline with {blank}"
    elif joins:
        advice += f", and put {before_it}"
    return advice + "."


def _unquoted_edge_warnings(
    tok: Token,
    inert: set[int],
    heading: str,
    blank_lines: set[int],
    in_list_item: bool,
    src_lines: list[str],
    file_path: str,
) -> list[LintWarning]:
    """W_MALFORMED_EDGE for each `[edge:` line outside a blockquote paragraph.

    F6 [cross-boundary-edge] exists only in a paragraph directly inside a blockquote,
    so the parser gives a line elsewhere no edge: outside a blockquote, or in a heading
    or list item inside one (S7 [edge-block-grammar]). A line in inert
    (edge_meta_inert_lines) is literal text, not an edge line.
    """
    first = tok.map[0] + 1 if tok.map else 1
    return [
        LintWarning(
            code="W_MALFORMED_EDGE",
            message=(
                f"'{s}' is not in a blockquote paragraph, so it gives no F6 "
                "[cross-boundary-edge] edge. "
                + _quoting_advice(
                    tok,
                    n,
                    "[edge: <rel>] -> @target",
                    heading,
                    blank_lines,
                    in_list_item,
                    src_lines,
                )
            ),
            line=first + n,
            file=file_path,
        )
        for n, s in enumerate(bline.strip() for bline in tok.content.split("\n"))
        if s.startswith("[edge:") and n not in inert
    ]


def _malformed_edge_warning(s: str, line_no: int, file_path: str) -> LintWarning:
    return LintWarning(
        code="W_MALFORMED_EDGE",
        message=(
            f"'{s}' is not a valid F6 [cross-boundary-edge] edge line, so it gives no "
            "F6 edge. "
            "Use '> [edge: <rel>] -> @target' (or '→'), one edge per line."
        ),
        line=line_no,
        file=file_path,
    )


def _known_relations(config: dict[str, Any]) -> set[str] | None:
    """Config 'relations' plus each containment relation; None when no vocabulary is set."""
    if "relations" not in config:
        return None
    return set(config["relations"]) | {
        rule["relation"] for rule in config.get("containment_defaults", [])
    }


def _relation_warnings(
    prose: str,
    prose_lines: list[int],
    edge_lines: list[tuple[int, re.Match[str]]],
    known: set[str] | None,
    first: int,
    file_path: str,
) -> list[LintWarning]:
    """W_UNKNOWN_RELATION for each typed citation and F6 [cross-boundary-edge] edge.

    The relations are read as the parser reads them: typed-citation clauses that
    name a valid target, and the edge lines of a blockquote (edge_lines, from
    cross_edge_matches). Each warning is at the line of its citation or edge line.
    """
    if known is None:
        return []
    rels = [
        (rel, prose_lines[start])
        for rel, targets, start in citation_clauses(prose)
        if rel and targets
    ]
    rels += [(m.group(1), n) for n, m in edge_lines]
    return [
        LintWarning(
            code="W_UNKNOWN_RELATION",
            message=(
                f"Relation '{rel}' is not in the config 'relations' and is not a "
                "containment relation."
            ),
            line=first + offset,
            file=file_path,
        )
        for rel, offset in rels
        if rel not in known
    ]


def _source_text(c: Token) -> str:
    """What the source writes for one inline token, for a message to quote.

    An escape or an entity is its reference as written; an inert part is its source
    text (a code span, an image, an HTML tag), never NUL. A code span and an image are
    quoted as the source writes them, kept by the prose tokeniser.
    """
    if c.type == "text":
        return c.content
    if c.type == "text_special":
        return c.markup or c.content
    if c.type in ("link_open", "link_close"):
        return "[" if c.type == "link_open" else "]"
    if c.type in ("em_open", "em_close", "strong_open", "strong_close"):
        return c.markup
    if c.type in ("softbreak", "hardbreak"):
        return "\n"
    if c.type in ("code_inline", "image"):
        return str(c.meta["source"])
    return c.content  # html_inline


def _inline_prose_sources(tok: Token, env: dict) -> list[str]:
    """The source text of each character of inline_prose_lines' stream.

    A part whose source text is as long as the part gives each character its own
    text; otherwise the text sits on the part's first character and the rest are ''
    (an entity, an inert part). An autolink is its source text on its opening character.
    """
    pieces: list[str] = []
    in_autolink = False
    for c in inline_tokens(tok, env):
        if c.type in ("link_open", "link_close") and c.markup == "autolink":
            in_autolink = c.type == "link_open"
            text = str(c.meta["source"]) if in_autolink else ""
            part = "\x00"
        elif in_autolink:
            continue
        else:
            part = _prose_part(c)
            text = _source_text(c)
        if len(text) == len(part):
            pieces.extend(text)
        elif part:
            pieces.extend([text, *("" for _ in part[1:])])
    return pieces


def _malformed_citation_warnings(
    prose: str, prose_lines: list[int], sources: list[str], first: int, file_path: str
) -> list[LintWarning]:
    """W_MALFORMED_CITATION for each list item of a citation that is not a target.

    The parser drops the item; a bracket with no valid target is prose and gets no
    warning. Each warning is at its citation's line. The
    item is quoted from its own span of the source (sources): an entity as written, no
    NUL, a line break as one space.
    So is each opener (an arrow, or '[ref:') that no ']' closes when a target follows
    it, from the opener to the target's end; it is not W_UNSPACED_ARROW.
    """
    warnings: list[LintWarning] = []
    for (a, b), start in citation_non_target_spans(prose):
        quoted = _SPAN_BREAK_RE.sub(" ", "".join(sources[a:b]))
        warnings.append(
            LintWarning(
                code="W_MALFORMED_CITATION",
                message=(
                    f"'{quoted}' in a citation is not a target and is ignored. A target "
                    "is '@ID' or 'path#@ID', and a relation follows the targets as '(rel)'."
                ),
                line=first + prose_lines[start],
                file=file_path,
            )
        )
    for start, end in malformed_references(prose):
        quoted = _SPAN_BREAK_RE.sub(" ", "".join(sources[start:end]))
        warnings.append(
            LintWarning(
                code="W_MALFORMED_CITATION",
                message=(
                    f"'{quoted}' is a reference citation with a relation or a ';', "
                    "which it cannot have, so it gives no ref and no edge. A reference "
                    "citation is a list of targets, '[ref: @a, @b]'; an edge is a typed "
                    "citation, '[-> @a (rel)]'."
                ),
                line=first + prose_lines[start],
                file=file_path,
            )
        )
    for start, end in unclosed_citations(prose):
        quoted = _SPAN_BREAK_RE.sub(" ", "".join(sources[start:end]))
        # What an unclosed opener loses: a '[ref:' its ref, an arrow its edge.
        kind, lost = (
            ("reference citation", "ref") if prose.startswith("[ref:", start) else ("citation", "edge")
        )
        warnings.append(
            LintWarning(
                code="W_MALFORMED_CITATION",
                message=(
                    f"'{quoted}' starts a {kind} that no ']' closes before the next "
                    f"opener or the end of its block, so it gives no {lost}. "
                    "Close it with ']'."
                ),
                line=first + prose_lines[start],
                file=file_path,
            )
        )
    warnings.sort(key=lambda w: w.line)
    return warnings


def _untyped_arrow_hints(
    prose: str, prose_lines: list[int], sources: list[str], first: int, file_path: str
) -> list[LintWarning]:
    """H_UNTYPED_ARROW for each arrow citation with a target in a clause with no relation.

    S6 [citation-grammar], *Hint*: at the arrow's line, with the citation quoted as
    written (a line break is one space) and its replacement with a reference
    citation, each target as written in the source.
    """

    def written(a: int, b: int) -> str:
        return "".join(sources[a:b])

    hints: list[LintWarning] = []
    for cite in untyped_arrow_citations(prose):
        quoted = _SPAN_BREAK_RE.sub(" ", written(cite.start, cite.end))
        untyped = [written(a, b) for a, b in cite.untyped]
        replacement = "[ref: " + ", ".join(untyped) + "]"
        if cite.typed:
            clauses = "; ".join(
                ", ".join(written(a, b) for a, b in spans) + f" ({rel})"
                for rel, spans in cite.typed
            )
            replacement = f"[{cite.arrow} {clauses}] {replacement}"
        hints.append(
            LintWarning(
                code="H_UNTYPED_ARROW",
                message=(
                    f"'{quoted}' cites {', '.join(untyped)} with no relation, which adds "
                    f"no edge; write '{replacement}'"
                ),
                line=first + prose_lines[cite.start],
                file=file_path,
            )
        )
    return hints


def _emphasis_header_warnings(
    tok: Token, md_env: dict, em_idx: int, types: set[str], line: int, file_path: str
) -> list[LintWarning]:
    """W_EMPHASIS_HEADER: a header in emphasis, not Strong, declares no node.

    The header is read by the parser's grammar (S4 [header-grammar]).
    """
    children, content = tok.children or [], tok.content
    span, has_colon = _span_payload(children, em_idx)
    # Any topic, and any alias tag: a malformed one does not hide the emphasis.
    written_tag = partial(_written_tag, tok, md_env)
    header, alias_rule, bad_tag = _header_and_alias_rule(span, written_tag=written_tag)
    if not (has_colon and header and header[0] in types):
        return []
    if bad_tag is not None:
        # The same alias in double asterisks would be W_MALFORMED_HEADER.
        fix = (
            f"Its alias tag '{bad_tag}' is malformed too: an alias must be {_ALIAS_RULE}. "
            "Fix the alias and write the header in double asterisks."
        )
    elif alias_rule is not None:
        # Brackets after the topic that are no run of alias tags: the same in double
        # asterisks would be W_MALFORMED_HEADER.
        fix = (
            f"Its alias tags are malformed: {alias_rule}. "
            "Fix them and write the header in double asterisks."
        )
    elif topic_is_well_formed(header[2]):
        # The span's text with its markup characters escaped again, so the suggestion
        # declares the node the header declares in Strong.
        # A bracket in the topic is text, so it is escaped too, or '\[x\](y)' would be
        # a link; the qualifier and alias tags stay as written.
        # The span is escaped in one pass, so a backslash before the topic's ')' keeps
        # its escape.
        topic_start = span.index("(") + 1
        topic_end = topic_start + len(header[2])

        def escaped(m: re.Match[str]) -> str:
            in_topic = topic_start <= m.start() < topic_end
            return m.group(0) if m.group(0) in "[]" and not in_topic else "\\" + m.group(0)

        fix = f"Use '**{_TOPIC_MARKUP_CHAR_RE.sub(escaped, span)}:**'."
    else:
        # The same topic in double asterisks would be W_MALFORMED_HEADER.
        fix = (
            f"Its topic is malformed too: it must {_topic_rule(header[2])}. "
            "Fix the topic and write the header in double asterisks."
        )
    # '***Type (Topic):***' is Strong inside emphasis, not single asterisks.
    inner = next(
        (c for c in children[em_idx + 1 :] if c.type != "text" or c.content), None
    )
    # Quoted as written: its own delimiters, '*' or '_', and the colon where it stands.
    written = _written_span(children, em_idx, has_colon, content)
    if inner is not None and inner.type == "strong_open":
        form = "emphasis around Strong"
    elif children[em_idx].markup == "_":
        form = "single underscores"
    else:
        form = "single asterisks"
    return [
        LintWarning(
            code="W_EMPHASIS_HEADER",
            message=(
                f"'{written}' is in {form}, not a plain Strong span, "
                f"and declares no node. {fix}"
            ),
            line=line,
            file=file_path,
        )
    ]


def _header_and_alias_rule(
    span: str,
    unspaced: bool = False,
    written_tag: Callable[[int, int], str | None] | None = None,
) -> tuple[tuple[str, str | None, str, list[str]] | None, str | None, str | None]:
    """A span's header shape, the alias rule it breaks, if any, and the broken tag.

    Every bracket after the topic is an alias tag (S4 [header-grammar] rule 3), so
    '[REQ]' and '[@REQ#3]' are broken ones, and so are brackets that are no run of
    tags ('[@a[b]]', '[@ok][@b]', '(A)[@a]', '[@a] x'): there the topic ends
    at the first ')' a '[' follows. A broken alias hides no other header warning,
    so the shape is returned with it. unspaced is header_shape's. written_tag gives
    the source of a part of span, to quote the broken tag as written; the rule holds
    that quote too. No tag is returned for brackets that are no run of tags.
    """
    header = header_shape(span, unspaced=unspaced)
    if header:
        return header, None, None
    header = header_shape(span, any_alias=True, unspaced=unspaced)
    if header:
        index, bad = next(
            (i, a) for i, a in enumerate(header[3]) if not alias_is_well_formed(a)
        )
        # The tags end the span, so theirs are its last bracket pairs.
        tag = list(_ALIAS_TAG_RE.finditer(span))[index - len(header[3])]
        quoted = (written_tag and written_tag(*tag.span())) or f"[{bad}]"
        return header, f"its alias tag '{quoted}' must be {_ALIAS_RULE}", quoted
    pm = (_UNSPACED_HEADER_PREFIX_RE if unspaced else _NODE_HEADER_PREFIX_RE).match(span)
    tags = _TOPIC_THEN_BRACKET_RE.search(span, pm.end()) if pm else None
    if pm is None or tags is None:
        return None, None, None
    topic = span[pm.end() : tags.start()]
    return (pm.group(1), pm.group(2) or None, topic, []), (
        "what follows its topic must be alias tags, each whitespace (spaces or tabs) and then "
        f"'[@Alias]', where an alias is {_ALIAS_RULE}"
    ), None


def _topic_rule(topic: str) -> str:
    """The TopicName rule a malformed raw topic breaks, as a W_MALFORMED_HEADER message says it."""
    if _topic_is_groups(topic):
        return "be one parenthesised group"
    return "have balanced parentheses and at least one non-blank character"


def _topic_is_groups(topic: str) -> bool:
    """Whether a header's raw topic is several parenthesised groups.

    Its parentheses balance only with the outer pair: '**Decision (a) (b):**' has
    the topic 'a) (b', which closes the outer '(' once and reopens it.
    """
    depth = low = 0
    for ch in topic:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            low = min(low, depth)
    return depth == 0 and low == -1


class _LinkedHeader(NamedTuple):
    """A Strong header read with the brackets that links took from it."""

    source: str  # the span, colon dropped
    defined: list[str]  # the labels, as written, whose link definitions keep it a link
    written_tag: Callable[[int, int], str | None]  # as for _header_and_alias_rule


def _linked_header(tok: Token, md_env: dict, open_idx: int) -> _LinkedHeader | None:
    """The span opened at tok's children[open_idx], colon dropped, with the brackets of
    the links that stand where a qualifier or an alias tag does; None with no link, or
    when text follows the topic of '[Q](topic)'.

    Two links count. One is a shortcut reference, '[label]' with a link reference
    definition, before the topic's '(' or, with a label that starts with '@', after its
    ')'. The other is '[Q](topic)' in '**Type [Q](topic):**', unless it stands elsewhere
    or leads somewhere (_LINKED_QUALIFIER_RE). The rest is the text as the parser reads
    it (S4 [header-grammar]), so a character reference counts and a tag drops out.
    """
    children = tok.children or []
    close_idx = span_close_index(children, open_idx)
    # Most bold labels hold no link: do not parse those a second time.
    if close_idx >= len(children) or all(
        c.type != "link_open" for c in children[open_idx + 1 : close_idx]
    ):
        return None

    def payload(a: int, b: int) -> str:
        return "".join(piece for _, piece in span_pieces(tokens, a, b))

    # Only blank text precedes the span, so its opener is the first Strong one.
    tokens = offset_tokens(tok, md_env)
    at = next(i for i, c in enumerate(tokens) if c.type == "strong_open")
    end = span_close_index(tokens, at)
    links = [i for i in range(at + 1, end) if tokens[i].type == "link_open"]
    # Where the last ')' of the payload stands: an alias tag comes after it.
    closings = [c.meta["pos"] for c, piece in span_pieces(tokens, at, end) if ")" in piece]
    last_closing = max(closings, default=-1)
    text = ""
    added: list[int] = []  # where text has characters that the payload has not
    tags: dict[int, str] = {}  # where an alias tag in brackets starts, and its source
    defined: list[str] = []
    topic_link_end = 0  # where '[Q](topic)' ends in text
    for i in links:
        if i < at:  # an autolink in the text of the link before
            continue
        close = span_close_index(tokens, i)
        text += payload(at, i)
        at = close
        label = payload(i, close)
        written = _BREAK_RE.sub(_break_as_space, str(tokens[i].meta["source"]))
        label_start, label_end = tokens[i].meta["pos"], tokens[close].meta["pos"]
        label_source = tok.content[label_start:label_end]
        # A shortcut reference's source is its label in brackets and nothing more.
        shortcut = len(tokens[i].meta["source"]) == len(label_source) + 2
        if shortcut and ("(" not in text or (label.startswith("@") and last_closing < label_end)):
            if label.startswith("@"):
                tags[len(text)] = written
            defined.append(written)
            added += [len(text), len(text) + len(label) + 1]
            text += f"[{label}]"
        elif i == links[0] and _LINKED_QUALIFIER_RE.fullmatch((text + written).lstrip()):
            added += [len(text)] * (len(written) - len(label))
            if normalizeReference(label_source) in md_env.get("references", {}):
                defined.append(_BREAK_RE.sub(_break_as_space, f"[{label_source}]"))
            text += written
            topic_link_end = len(text)
        else:
            text += label
    text += payload(at, end)
    if topic_link_end:
        # What follows the topic is nothing, or brackets, whose rule the caller names.
        tail = text[topic_link_end:].rstrip().removesuffix(":").strip()
        if tail and not (tail[0] == "[" and tail[-1] == "]"):
            return None
    lead = len(text) - len(text.lstrip())

    def written_tag(start: int, stop: int) -> str | None:
        start, stop = start + lead, stop + lead
        if start in tags:
            return tags[start]
        over = sum(k < start for k in added)
        return _written_tag(tok, md_env, start - lead - over, stop - lead - over)

    source = text[lead:].rstrip().removesuffix(":").rstrip()
    return _LinkedHeader(source, list(dict.fromkeys(defined)), written_tag)


def _definition_rule(labels: list[str], too: str) -> str:
    """What a message says of the links that definitions make of a header's labels."""
    if len(labels) == 1:
        return (
            f"a link reference definition makes '{labels[0]}' a link{too}: "
            "remove or rename each definition of that label"
        )
    *first, last = (f"'{label}'" for label in labels)
    named = f"{', '.join(first)} and {last}"
    return (
        f"link reference definitions make {named} links{too}: "
        "remove or rename each definition of those labels"
    )


def _stray_punctuation_message(
    written: str, stray: str, type_name: str, raw_topic: str, types: set[str]
) -> str:
    """The W_MISSING_COLON message of a header with one punctuation mark where the colon
    belongs, naming the mark and whatever else keeps the header from declaring a node.
    """
    if stray == "\uff1a":
        fix = f"'{stray}' is a fullwidth colon: write ':' instead"
    else:
        fix = f"write ':' instead of the '{stray}' after the topic"
    message = f"Missing terminal colon in '{written}': {fix}."
    if type_name not in types:
        near = min((_levenshtein(type_name, t), t) for t in types)[1]
        message += f" '{type_name}' is not a configured type: did you mean '{near}'?"
    if not topic_is_well_formed(raw_topic):
        message += f" The topic must also {_topic_rule(raw_topic)}."
    return message


def _span_payload(children: list[Token], open_idx: int) -> tuple[str, bool]:
    """Text of the span opened at children[open_idx], and whether a terminal colon ends it.

    The colon may close the span or lead the next sibling (S4 [header-grammar]); the
    returned text never includes it. The span ends at its own closer, not a nested
    span's.
    """
    idx = span_close_index(children, open_idx)
    span = "".join(piece for _, piece in span_pieces(children, open_idx, idx)).strip()
    if span.endswith(":"):
        return span[:-1].strip(), True
    next_idx = idx + 1
    has_colon = (
        next_idx < len(children)
        and children[next_idx].type == "text"
        and children[next_idx].content.startswith(":")
    )
    return span, has_colon


def _span_end(children: list[Token], open_idx: int, has_colon: bool, content: str) -> int:
    """The offset in content just past the span opened at children[open_idx] and its colon.

    The colon stands inside the span or after its closer. An unclosed span ends
    with content.
    """
    close_idx = span_close_index(children, open_idx)
    end = len(content)
    if close_idx < len(children):
        closer = children[close_idx]
        end = closer.meta["pos"] + len(closer.markup)
    inner = "".join(
        c.content
        for c in children[open_idx + 1 : close_idx]
        if c.type in ("text", "code_inline")
    )
    if has_colon and not inner.rstrip().endswith(":"):
        # The colon after the closer, as written: also escaped or an entity.
        colon = _WRITTEN_COLON_RE.match(content, end)
        end = colon.end() if colon else end + 1
    return end


def _written_span(
    children: list[Token], open_idx: int, has_colon: bool, content: str
) -> str:
    """The span opened at children[open_idx] as written, for a message to quote.

    Its source text in content, the inline's content: its own delimiters
    ('**', '__', '*', '_' and any nested ones), its markup as written and the
    terminal colon where the source has it: inside the span, between two closers or
    after the span. Either line break is one space, as in _span_payload. The
    delimiters' offsets are tagged_emphasis's.
    """
    opener = children[open_idx]
    start = opener.meta["pos"] - len(opener.markup) + 1
    end = _span_end(children, open_idx, has_colon, content)
    return _BREAK_RE.sub(_break_as_space, content[start:end])


def _written_tag(tok: Token, env: dict, start: int, end: int) -> str | None:
    """The source of an alias tag, from start to end in the text of the Strong or
    emphasis span that opens tok (_span_payload), with a line break as one space (`env`
    as for inline_tokens).

    That text has no markup and decodes escapes and entities, so the tag is put together
    from the source of the tokens it covers; markup at its edges is not part of it.
    None, for a caller to quote the text itself, when it holds a link, whose destination
    no token keeps, or an edge of it is inside a code span.
    """
    tokens = inline_tokens(tok, env)
    # Only blank text precedes that span, so its opener is the first of either kind.
    first = next(i for i, c in enumerate(tokens) if c.type in ("em_open", "strong_open"))
    parts: list[tuple[int, str, Token]] = []  # each token's offset in the text, and its text
    text = ""
    for c in tokens[first + 1 : span_close_index(tokens, first)]:
        is_break = c.type in ("softbreak", "hardbreak")
        read = c.content if c.type in ("text", "text_special", "code_inline") else " " * is_break
        parts.append((len(text), read, c))
        text += read
    lead = len(text) - len(text.lstrip())
    start, end = start + lead, end + lead
    written = ""
    for at, read, c in parts:
        if not (at < end and at + len(read) > start if read else start < at < end):
            continue
        if c.type == "text":
            written += read[max(start - at, 0) : end - at]
        elif c.type in ("softbreak", "hardbreak"):
            written = written.rstrip(" \t") + " "
        elif c.type in ("link_open", "link_close") or at < start or at + len(read) > end:
            return None
        else:
            written += _SPAN_BREAK_RE.sub(" ", _source_text(c))
    return written


def _break_as_space(m: re.Match[str]) -> str:
    """A line break outside a code span is one space; inside one, its backslashes stay."""
    if m.group(1) is not None:
        return _SPAN_BREAK_RE.sub(" ", m.group(0))
    if m.group(0) in ("\\\\", "\\`"):
        return m.group(0)
    return " "


def lint_text(
    text: str,
    config: dict[str, Any],
    file_path: str = "",
) -> list[LintWarning]:
    """Lint text content in-memory.

    *config* goes through load_config, so a malformed dict is a ConfigError and a
    partial one is merged with the defaults. A dict load_config
    already returned is used as it is while unchanged, not validated or copied
    again.
    """
    config = _config_in_use(config)
    return _finished_warnings([_lint_document(text, config, file_path)])


def _lint_document(text: str, config: dict[str, Any], file_path: str) -> _Document:
    """lint_text() of one document up to _finished_warnings, for a config load_config
    returned."""
    types: set[str] = set(config.get("types", []))
    qualifiers: dict[str, list[str]] = config.get("qualifiers", {})
    relations = _known_relations(config)
    metadata_schema: dict[str, dict[str, Any]] = config.get("metadata", {})
    # From the parser's walker: the node each valid F7 line sets (S18 [metadata-grammar]),
    # and what each untyped heading closes (S8 [scope-stack]).
    facts = lint_facts(text, config)
    meta_by_line = {m.line: m for m in facts.meta_settings}

    text = _frontmatter_blanked(text)

    md_env: dict = {}
    tokens = _LINT_MD.parse(text, md_env)
    warnings: list[LintWarning] = []

    # S7 [edge-block-grammar]: the inlines whose `[edge:` lines the parser reads as F6
    # [cross-boundary-edge], the same set parse() uses.
    edge_inlines = edge_block_inlines(tokens)
    src_lines = source_lines(text)
    lines_needing_a_blank = _lines_needing_a_blank(tokens)
    open_items = 0
    open_quotes = 0
    for tok_idx, tok in enumerate(tokens):
        line = tok.map[0] + 1 if tok.map else 1
        open_items += {"list_item_open": 1, "list_item_close": -1}.get(tok.type, 0)
        open_quotes += {"blockquote_open": 1, "blockquote_close": -1}.get(tok.type, 0)

        # FR6 [code-fence-isolation] rule 1: no check reads code for its content; the
        # one exception, W_INDENTED_CODE_HEADER, is in _indentation_guard_warnings.
        if tok.type in ("fence", "code_block"):
            continue

        if tok.type != "inline":
            continue

        warnings.extend(
            _inline_citation_warnings(
                tok,
                tok_idx in edge_inlines,
                tokens[tok_idx - 1].markup,
                open_items > 0,
                src_lines,
                md_env,
                relations,
                line,
                file_path,
                meta_by_line,
                metadata_schema,
                types,
                lines_needing_a_blank,
            )
        )
        warnings.extend(_header_warnings(tok, md_env, types, qualifiers, line, file_path))
        warnings.extend(
            _header_not_first_warnings(
                tok,
                tokens[tok_idx - 1].markup,
                open_items > 0,
                open_quotes,
                md_env,
                types,
                facts.citation_sources,
                meta_by_line,
                line,
                file_path,
                # Outside a block quote no line is lazy in lazy_lines' sense.
                partial(lazy_lines, tok, src_lines) if open_quotes else set,
            )
        )
        # An inline's opener: a heading_open or a paragraph_open (whose markup is empty).
        warnings.extend(
            _setext_declaration_warnings(tokens[tok_idx - 1], tok, types, src_lines, file_path)
        )
        warnings.extend(
            _setext_heading_warnings(
                tokens[tok_idx - 1], facts.heading_closures, src_lines, file_path
            )
        )

    guards = _indentation_guard_warnings(tokens, src_lines, md_env, types, file_path)
    # A line that continues a paragraph has its own warning, never both.
    continued = {w.line for w in guards if w.code == "W_CONTINUATION_HEADER"}
    warnings = [
        w for w in warnings if w.code != "W_HEADER_NOT_FIRST" or w.line not in continued
    ]
    warnings = _merged_by_line(warnings, guards)
    warnings = _merged_by_line(warnings, _nesting_limit_errors(md_env, file_path))
    return _Document(file_path, warnings, facts.declared)


def _nesting_limit_errors(env: dict, file_path: str) -> list[LintWarning]:
    """E_NESTING_LIMIT at the first line the parser skips at its nesting limit, once for
    the document (S14 [immutable-syntax]); the parser rejects such a document."""
    line = first_skipped_line(env)
    if line is None:
        return []
    return [
        LintWarning(
            code="E_NESTING_LIMIT",
            message=(
                f"nested {MAX_NESTING} or more levels deep (a list item counts 2 levels, "
                "a blockquote 1), which is not read: the parser skips from this line to "
                "the end of the innermost blockquote around it, or of the document if "
                "there is none. Nest the lists or blockquotes less deeply."
            ),
            line=line,
            file=file_path,
        )
    ]


def _inline_citation_warnings(
    tok: Token,
    in_edge_block: bool,
    heading: str,
    in_list_item: bool,
    src_lines: list[str],
    md_env: dict,
    relations: set[str] | None,
    line: int,
    file_path: str,
    meta_by_line: dict[int, MetaSetting],
    metadata_schema: dict[str, dict[str, Any]],
    types: set[str],
    blank_lines: set[int],
) -> list[LintWarning]:
    """One inline's edge-line or unquoted-edge, metadata, relation, malformed-citation
    and unspaced-arrow warnings, in that order (lint_text).

    in_edge_block: whether the inline is one of edge_block_inlines; heading: its
    heading's markup, empty for a paragraph; in_list_item: whether a list item holds
    it; blank_lines: _lines_needing_a_blank's. A valid F7 [metadata-line] line gets no
    citation warning: its value is text (S18 [metadata-grammar] item 3).
    """
    warnings: list[LintWarning] = []
    edge_lines: list[tuple[int, re.Match[str]]] = []
    meta_at: set[int] = set()
    # FR6 [code-fence-isolation]: a line that starts inside an inline construct is
    # literal text, so it is no F6 or F7 line, as in parse().
    inert = edge_meta_inert_lines(tok, md_env)
    if in_edge_block:
        lazy = lazy_lines(tok, src_lines)
        edge_lines = cross_edge_matches(tok.content, lazy, inert)
        meta_at = {n for n, _ in meta_line_matches(tok.content, lazy, inert)}
        header_lines = _header_line_count(tok, types)
        item_prefix = _item_prefix(tok, src_lines) if in_list_item else None
        warnings.extend(
            _edge_line_warnings(
                tok, lazy, inert, header_lines, item_prefix, src_lines, file_path
            )
        )
        warnings.extend(
            _metadata_warnings(
                tok,
                lazy,
                inert,
                header_lines,
                item_prefix,
                bool(edge_lines),
                src_lines,
                meta_by_line,
                metadata_schema,
                file_path,
            )
        )
    else:
        warnings.extend(
            _unquoted_edge_warnings(
                tok, inert, heading, blank_lines, in_list_item, src_lines, file_path
            )
        )
        warnings.extend(
            _unquoted_meta_warnings(
                tok, inert, heading, blank_lines, in_list_item, src_lines, file_path
            )
        )

    # S11 [config-contract]: relations outside the configured vocabulary. F6
    # [cross-boundary-edge] lines count only in a blockquote paragraph, each with as
    # many '>' as its depth.
    prose, prose_lines = inline_prose_lines(tok, md_env)
    citation_warnings = _relation_warnings(
        prose,
        prose_lines,
        edge_lines,
        relations,
        line,
        file_path,
    )
    sources = _inline_prose_sources(tok, md_env)
    citation_warnings.extend(
        _malformed_citation_warnings(prose, prose_lines, sources, line, file_path)
    )

    # S6 [citation-grammar]: Unspaced arrow check, one per arrow, each at its own
    # line. Only a closed bracket with a valid target is a citation.
    cited = {start for _, targets, start in citation_clauses(prose) if targets}
    citation_warnings.extend(
        LintWarning(
            code="W_UNSPACED_ARROW",
            message=(
                "Citation arrow is missing whitespace before target "
                "(e.g. '[-> @target]' or '[→ @target]')."
            ),
            line=line + prose_lines[unspaced.start()],
            file=file_path,
        )
        for unspaced in _UNSPACED_ARROW_RE.finditer(prose)
        if unspaced.start() in cited
    )
    citation_warnings.extend(
        _untyped_arrow_hints(prose, prose_lines, sources, line, file_path)
    )
    meta_lines = {line + n for n in meta_at}
    warnings.extend(w for w in citation_warnings if w.line not in meta_lines)
    return warnings


def _metadata_warnings(
    tok: Token,
    lazy: set[int],
    inert: set[int],
    header_lines: int,
    item_prefix: str | None,
    has_edge: bool,
    src_lines: list[str],
    meta_by_line: dict[int, MetaSetting],
    schema: dict[str, dict[str, Any]],
    file_path: str,
) -> list[LintWarning]:
    """F7 [metadata-line] checks for one blockquote paragraph (S18 [metadata-grammar], S19 [metadata-policy]).

    One warning per line at most: a `[meta:` line that gives no metadata (malformed,
    lazy, or with no node), a valid line whose key the node already has, a kept
    line whose key or value the config's schema rejects, and, in a paragraph with a
    valid F7 line and no valid F6 line (has_edge), every other line that is not an
    `[edge:` line nor one of the header_lines lines of the paragraph's opening
    declaration (_header_line_count). The node of each valid line is the parser's
    (meta_by_line). A line in inert (edge_meta_inert_lines) is an inert line (S7
    [edge-block-grammar]) and is not checked.
    """
    warnings: list[LintWarning] = []
    first = tok.map[0] + 1 if tok.map else 1
    valid = {n for n, _ in meta_line_matches(tok.content, lazy, inert)}
    markers = quote_markers(tok, src_lines)
    for n, bline in enumerate(tok.content.split("\n")):
        s = bline.strip()
        line_no = first + n
        if n in inert:
            continue
        if n in valid:
            setting = meta_by_line.get(line_no)
            if setting is None:
                continue
            if setting.node_id is None:
                warnings.append(
                    _malformed_metadata_warning(
                        f"'{s}' has no node to set: no declaration is in scope.",
                        line_no,
                        file_path,
                    )
                )
            elif not setting.kept:
                warnings.append(
                    LintWarning(
                        code="W_DUPLICATE_METADATA_KEY",
                        message=(
                            f"Metadata key '{setting.key}' is already set on "
                            f"'{setting.node_id}'; the first value is kept and this one is ignored."
                        ),
                        line=line_no,
                        file=file_path,
                    )
                )
            else:
                warnings.extend(_policy_warnings(setting, schema, file_path))
        elif s.startswith("[meta:"):
            if n in lazy:
                note = _lazy_line_message(
                    s,
                    markers,
                    n,
                    "sets no metadata",
                    "[meta: <key>] <value>",
                    META_LINE_RE.match(s) is not None,
                    _malformed_meta_text(s),
                    item_prefix,
                )
            else:
                note = _malformed_meta_text(s)
            warnings.append(_malformed_metadata_warning(note, line_no, file_path))
        elif (
            s and valid and not has_edge and n >= header_lines and not s.startswith("[edge:")
        ):
            if n > min(valid):
                note = (
                    f"'{s}' follows a metadata line and sets no metadata: a value is "
                    "one line, so write it on the line of its '[meta: <key>]'."
                )
            else:
                depth = markers[0] or 1
                note = (
                    f"'{s}' is beside a metadata line and sets no metadata: put it in a "
                    f"paragraph of its own, with a line '{' '.join('>' * depth)}' between them."
                )
            warnings.append(_malformed_metadata_warning(note, line_no, file_path))
    return warnings


def _unquoted_meta_warnings(
    tok: Token,
    inert: set[int],
    heading: str,
    blank_lines: set[int],
    in_list_item: bool,
    src_lines: list[str],
    file_path: str,
) -> list[LintWarning]:
    """W_MALFORMED_METADATA for each `[meta:` line outside a blockquote paragraph.

    F7 [metadata-line] stands where F6 does (S18 [metadata-grammar] item 1), so a
    line in a plain paragraph, a heading or a list item sets no metadata. A line in
    inert (edge_meta_inert_lines) is literal text, not a metadata line.
    """
    first = tok.map[0] + 1 if tok.map else 1
    return [
        _malformed_metadata_warning(
            f"'{s}' is not in a blockquote paragraph, so it sets no metadata. "
            + _quoting_advice(
                tok, n, "[meta: <key>] <value>", heading, blank_lines, in_list_item, src_lines
            ),
            first + n,
            file_path,
        )
        for n, s in enumerate(bline.strip() for bline in tok.content.split("\n"))
        if s.startswith("[meta:") and n not in inert
    ]


def _malformed_meta_text(s: str) -> str:
    return (
        f"'{s}' is not a valid F7 [metadata-line] line, so it sets no metadata. "
        "Use '> [meta: <key>] <value>': a lowercase key, then a value on the same line."
    )


def _malformed_metadata_warning(message: str, line_no: int, file_path: str) -> LintWarning:
    return LintWarning(
        code="W_MALFORMED_METADATA", message=message, line=line_no, file=file_path
    )


def _policy_warnings(
    setting: MetaSetting, schema: dict[str, dict[str, Any]], file_path: str
) -> list[LintWarning]:
    """W_UNKNOWN_METADATA_KEY or W_INVALID_METADATA_VALUE for a kept line (S19 [metadata-policy]).

    The node's schema is its type's entry and the "*" entry, the type's spec winning
    for a key both name; with neither entry there is no schema. An unknown key's
    value is not checked.
    """
    node_type = setting.node_type or ""
    entries = [schema[t] for t in ("*", node_type) if t in schema]
    if not entries:
        return []
    allowed: dict[str, Any] = {}
    for entry in entries:  # "*" first, so the type's spec wins
        allowed.update(entry)
    if setting.key not in allowed:
        return [
            LintWarning(
                code="W_UNKNOWN_METADATA_KEY",
                message=(
                    f"Metadata key '{setting.key}' is not configured for type '{node_type}'."
                ),
                line=setting.line,
                file=file_path,
            )
        ]
    if _value_fits(setting.value, allowed[setting.key]):
        return []
    return [
        LintWarning(
            code="W_INVALID_METADATA_VALUE",
            message=(
                f"Metadata value '{setting.value}' of key '{setting.key}' does not fit "
                f"its configured spec {_spec_text(allowed[setting.key])}."
            ),
            line=setting.line,
            file=file_path,
        )
    ]


def _spec_text(spec: dict[str, Any]) -> str:
    if "values" in spec:
        return "(one of " + ", ".join(f"'{v}'" for v in spec["values"]) + ")"
    return f"(kind '{spec['kind']}')"


def _value_fits(value: str, spec: dict[str, Any]) -> bool:
    """Whether *value* satisfies the value spec (S19 [metadata-policy] item 3)."""
    if "values" in spec:
        return value in spec["values"]
    pattern = _KIND_RES.get(spec.get("kind", "string"))
    if pattern is None:  # {} and "string" accept any value
        return True
    m = pattern.fullmatch(value)
    if m is None or spec["kind"] != "date":
        return m is not None
    year, month, day = (int(g) for g in m.groups())
    try:
        datetime.date(year, month, day)  # a real Gregorian day, year 1 to 9999
    except ValueError:
        return False
    return True


def _setext_declaration_warnings(
    opener: Token, tok: Token, types: set[str], src_lines: list[str], file_path: str
) -> list[LintWarning]:
    """W_SETEXT_DECLARATION for a typed heading with a setext underline (S8 [scope-stack],
    *Advisory (lint)*), at the underline's line.

    opener is the token before the inline tok: a heading_open or a paragraph_open. An
    ATX heading's markup is its '#' run, a setext heading's the underline's character,
    a paragraph's empty.
    """
    if opener.markup not in ("-", "="):
        return []
    children = tok.children or []
    if extract_node_declaration(children, types) is None:
        return []
    first = next(k for k, c in enumerate(children) if c.type != "text" or c.content.strip())
    _, has_colon = _span_payload(children, first)
    span = _written_span(children, first, has_colon, tok.content)
    # The heading's lines, from 0: its last one, under_line - 1, is the underline.
    first_line, under_line = opener.map or (0, 0)
    # The underline line holds only the run, whitespace and blockquote markers.
    underline = src_lines[under_line - 1].strip(" \t>")
    blank = "a blank line"
    if ">" in src_lines[under_line - 1]:
        blank += " that keeps its '>'"
    head = (
        f"the '{underline}' on this line underlines '{span}' on line {first_line + 1}, "
        "so it makes that declaration a "
    )
    if opener.markup == "-":
        message = (
            f"{head}level-2 heading and is no thematic break. Put a blank line above it and "
            f"write '---' to make it a thematic break, or replace it with {blank}."
        )
    else:
        message = (
            f"{head}level-1 heading. Replace the '{underline}' with {blank}; if you "
            "mean a heading, also write the declaration on one line after '# '."
        )
    return [
        LintWarning(code="W_SETEXT_DECLARATION", message=message, line=under_line, file=file_path)
    ]


def _setext_heading_warnings(
    opener: Token,
    closures: dict[int, HeadingClosure],
    src_lines: list[str],
    file_path: str,
) -> list[LintWarning]:
    """W_SETEXT_HEADING for an untyped heading with a setext underline that ends the
    scope of at least one node (S8 [scope-stack], *Advisory (lint)*), at the underline's
    line.

    opener is the token before an inline. closures holds the untyped headings the walker
    read, by first line: outside a list what each closes, in a list item what it hides.
    """
    if opener.markup not in ("-", "="):
        return []
    first_line, under_line = opener.map or (0, 0)
    closure = closures.get(first_line + 1)
    if closure is None or not closure.closed:
        return []
    underline = src_lines[under_line - 1].strip(" \t>")
    level = 2 if opener.markup == "-" else 1
    nid, decl_line = closure.closed[0]
    named = f"'{nid}' (line {decl_line})"
    if len(closure.closed) > 1:
        named += f" and {len(closure.closed) - 1} more"
    if closure.in_list:
        effect = f"hides {named} until this list item ends"
        breaks = "only the leads declared in this list item"
    else:
        effect = f"closes {named}"
        breaks = "every open lead but no heading's section"
    message = (
        f"the '{underline}' on this line makes the text that starts on line {first_line + 1} "
        f"a level-{level} heading, which {effect}. Put a blank line above it and write "
        f"'---' to make it a thematic break, which ends {breaks}, or, if you mean a "
        f"heading, write the text on one line after '{'#' * level} '."
    )
    return [
        LintWarning(code="W_SETEXT_HEADING", message=message, line=under_line, file=file_path)
    ]


def _header_warnings(
    tok: Token,
    md_env: dict,
    types: set[str],
    qualifiers: dict[str, list[str]],
    line: int,
    file_path: str,
) -> list[LintWarning]:
    """The emphasis- or Strong-header warnings of one inline that opens with a span (lint_text)."""
    children = tok.children or []

    # S4 [header-grammar] / S12 [qualifier-policy]: Strong header checks.
    first_idx = 0
    while (
        first_idx < len(children)
        and children[first_idx].type == "text"
        and not children[first_idx].content.strip()
    ):
        first_idx += 1

    if first_idx >= len(children):
        return []

    if children[first_idx].type == "em_open":
        return _emphasis_header_warnings(tok, md_env, first_idx, types, line, file_path)

    if children[first_idx].type != "strong_open":
        return []

    return _strong_header_warnings(tok, md_env, first_idx, types, qualifiers, line, file_path)


def _strong_header_warnings(
    tok: Token,
    md_env: dict,
    first_idx: int,
    types: set[str],
    qualifiers: dict[str, list[str]],
    line: int,
    file_path: str,
) -> list[LintWarning]:
    """The warnings of the Strong span opened at tok's children[first_idx]: missing
    colon, suspected typo, malformed header, unknown qualifier, in that order (lint_text).
    """
    children = tok.children or []
    raw_span, has_colon = _span_payload(children, first_idx)
    written = _written_span(children, first_idx, has_colon, tok.content)

    # The header's shape, whatever its topic and alias tags hold: a malformed topic
    # or alias tag hides no warning.
    written_tag = partial(_written_tag, tok, md_env)
    header, alias_rule, _ = _header_and_alias_rule(raw_span, written_tag=written_tag)
    # Two near misses of that shape: no space before the topic of a header with a
    # colon (without one, 'Type(x)' reads as a function call), and one other
    # punctuation mark where the colon belongs.
    unspaced, stray = False, ""
    defined: list[str] = []
    # A span that declares a node has no link to read again.
    linked = None
    if has_colon and (not header or alias_rule or not topic_is_well_formed(header[2])):
        linked = _linked_header(tok, md_env, first_idx)
    shape, shape_rule = None, None
    if linked:
        shape, shape_rule, _ = _header_and_alias_rule(
            linked.source, unspaced=True, written_tag=linked.written_tag
        )
    if linked and shape:
        header, alias_rule, defined = shape, shape_rule, linked.defined
        unspaced = _NODE_HEADER_PREFIX_RE.match(linked.source) is None
    elif not header and has_colon:
        header, alias_rule, _ = _header_and_alias_rule(
            raw_span, unspaced=True, written_tag=written_tag
        )
        unspaced = header is not None
    elif not header and raw_span.endswith(_STRAY_PUNCTUATION):
        header, stray = header_shape(raw_span[:-1]), raw_span[-1]
    if not header:
        return []

    type_name, qualifier, raw_topic, _ = header

    # Only a TypeName can be declared (S4 [header-grammar]), so only one is near.
    declarable = {t for t in types if _TYPE_NAME_RE.fullmatch(t)}

    # W_MISSING_COLON: candidate declaration without terminal colon. A topic of
    # several parenthesised groups without the colon is prose.
    if not has_colon:
        is_candidate = not _topic_is_groups(raw_topic) and (
            type_name in types
            or any(_levenshtein(type_name, t) <= 2 for t in declarable)
        )
        if is_candidate:
            message = (
                f"Missing terminal colon after '{written}'. "
                "Node declarations must terminate with a colon."
            )
            if stray:
                message = _stray_punctuation_message(written, stray, type_name, raw_topic, declarable)
            return [
                LintWarning(
                    code="W_MISSING_COLON",
                    message=message,
                    line=line,
                    file=file_path,
                )
            ]
        return []

    # W_SUSPECTED_TYPO: known-type near-miss.
    if type_name not in types:
        # The closest type, ties by name: types is a set, so the first
        # match in iteration order would depend on the hash seed.
        near = sorted((_levenshtein(type_name, t), t) for t in declarable)
        if near and near[0][0] <= 2:
            space = " The topic needs a space before its '(' too." if unspaced else ""
            if defined:
                rule = _definition_rule(defined, " too")
                space += f" {rule[0].upper()}{rule[1:]}."
            return [
                LintWarning(
                    code="W_SUSPECTED_TYPO",
                    message=(
                        f"'{written}' is not a configured type. "
                        f"Did you mean '{near[0][1]}'?{space}"
                    ),
                    line=line,
                    file=file_path,
                )
            ]
        return []  # do not cascade to qualifier check on a typo line

    warnings: list[LintWarning] = []

    # W_MALFORMED_HEADER: a configured type and a colon, but the space before the
    # topic is missing, a link definition makes a link of the qualifier or an alias tag,
    # an alias tag breaks the Alias grammar or the topic is not a TopicName, so the
    # parser declares no node (S4 [header-grammar]).
    rules = ["it needs a space before the '(' of its topic"] if unspaced else []
    if defined:
        rules.append(_definition_rule(defined, " too" if unspaced else ""))
    if alias_rule or not topic_is_well_formed(raw_topic):
        rules.append(alias_rule or f"its topic must {_topic_rule(raw_topic)}")
    if rules:
        rule = "; ".join(rules)
        warnings.append(
            LintWarning(
                code="W_MALFORMED_HEADER",
                message=f"'{written}' declares no node: {rule}.",
                line=line,
                file=file_path,
            )
        )

    # W_UNKNOWN_QUALIFIER: qualifier not registered for this type.
    if qualifier and type_name in qualifiers:
        if qualifier not in qualifiers[type_name]:
            warnings.append(
                LintWarning(
                    code="W_UNKNOWN_QUALIFIER",
                    message=(
                        f"Qualifier '{qualifier}' is not configured for type '{type_name}'."
                    ),
                    line=line,
                    file=file_path,
                )
            )
    return warnings


# ---------------------------------------------------------------------------
# S5 [compiler-linter-split]: W_HEADER_NOT_FIRST.
# ---------------------------------------------------------------------------


def _is_label(source: str, env: dict) -> bool:
    """Whether source, what stands before a header on its line, is only a label: one to
    four parts (_LABEL_PART_RE), in emphasis or not, with no code, link or image."""
    text = ""
    for c in _LINT_MD.parseInline(source.strip(), dict(env))[0].children or []:
        if c.type == "text":
            text += c.content
        elif c.type == "html_inline":
            text += "\x00"
        elif c.type not in ("em_open", "em_close", "strong_open", "strong_close"):
            return False
    text = text.strip()
    at = parts = 0
    while at < len(text) and parts < _MAX_LABEL_PARTS:
        part = _LABEL_PART_RE.match(text, at)
        if part is None:
            return False
        parts += 1
        at = part.end()
        while at < len(text) and text[at].isspace():
            at += 1
    return parts > 0 and at == len(text)


def _follows_pipe(content: str, line_start: int, start: int) -> bool:
    """Whether only spaces and tabs stand between content[start] and a '|' before it on
    its line that is not escaped. A '|' in a code span or in HTML never does: the
    construct's own end stands after it."""
    at = start - 1
    while at >= line_start and content[at] in " \t":
        at -= 1
    if at < line_start or content[at] != "|":
        return False
    slashes = at
    while slashes > line_start and content[slashes - 1] == "\\":
        slashes -= 1
    return (at - slashes) % 2 == 0


def _row_cells(row: str) -> list[str]:
    """The cells of a line as GFM counts them: split at each '|' that is not escaped,
    also in a code span, the outer pipes optional."""
    cells = _ROW_PIPE_RE.split(row.strip())
    return cells[cells[0] == "" : len(cells) - (cells[-1] == "")]


def _table_rows(content: str, lazy: Collection[int]) -> range:
    """The rows, from 0, of a GFM table in the content of a block: the header row,
    which has a '|', the delimiter row under it with as many cells, and every row
    after it up to the block's end or a lazy line. Empty with no table."""
    lines = content.split("\n")
    for row in range(1, len(lines)):
        # A line indented by four is no delimiter row and no header row.
        if any(k in lazy or lines[k].startswith(("    ", "\t")) for k in (row - 1, row)):
            continue
        cells = _row_cells(lines[row])
        if not cells or not all(map(_DELIMITER_CELL_RE.fullmatch, cells)):
            continue
        if "|" in lines[row - 1] and len(_row_cells(lines[row - 1])) == len(cells):
            end = min((k for k in lazy if k > row), default=len(lines))
            return range(row - 1, end)
    return range(0)


class _Misplaced(NamedTuple):
    """A header that would declare a node if it stood first in its block."""

    strong: int  # which of the inline's top-level Strong spans it is, from 0
    row: int  # its line in the inline, from 0
    header: str  # as written
    label: str  # as written, in a table cell the part in that cell; may be empty there
    in_cell: bool  # whether a table cell's '|' stands before it on its line


def _misplaced_headers(
    tok: Token,
    env: dict,
    types: set[str],
    skip: Collection[int],
    table_rows: bool,
    lazy: Callable[[], Collection[int]],
) -> list[_Misplaced]:
    """The headers of an inline that only a label or, with table_rows, the '|' of a
    table cell keeps from declaring a node; none on a line of skip (from 0). In a
    row of a GFM table the label is also read from the last '|' before the header;
    lazy() gives the inline's lazy lines, which end a table.

    One pass: a line, or a table cell, that has words before one header has them
    before every later one, so its label is read no further.
    """
    children, content = tok.children or [], tok.content
    if "**" not in content and "__" not in content:
        return []
    line_starts = [0, *(m.end() for m in re.finditer("\n", content))]
    found: list[_Misplaced] = []
    worded: set[int] = set()  # rows
    worded_cells: set[int] = set()  # where each cell's text starts
    pipes: dict[int, list[int]] = {}  # by table row, where the text after each starts
    table: range | None = None  # read when first asked for
    nth = -1
    for i, c in enumerate(children):
        if c.type != "strong_open" or c.level:
            continue
        nth += 1
        close = span_close_index(children, i)
        if extract_node_declaration(children[i : close + 2], types) is None:
            continue
        start = c.meta["pos"] - len(c.markup) + 1
        row = bisect_right(line_starts, start) - 1
        if row in skip:
            continue
        label = ""
        in_cell = table_rows and _follows_pipe(content, line_starts[row], start)
        if not in_cell:
            if row not in worded:
                label = content[line_starts[row] : start].strip()
                if not _is_label(label, env):
                    worded.add(row)
            if row not in worded:
                borders = [m.end() for m in _CELL_BORDER_RE.finditer(label) if m["border"]]
                if table_rows and borders:
                    in_cell, label = True, label[borders[-1] :].strip()
            else:
                # Words before the header's cell do not count in a table row.
                if not table_rows:
                    continue
                if table is None:
                    table = _table_rows(content, lazy())
                if row not in table:
                    continue
                if row not in pipes:
                    end = content.find("\n", line_starts[row])
                    found_pipes = _ROW_PIPE_RE.finditer(
                        content, line_starts[row], len(content) if end < 0 else end
                    )
                    pipes[row] = [m.end() for m in found_pipes]
                before = bisect_right(pipes[row], start)
                if not before or (cell := pipes[row][before - 1]) in worded_cells:
                    continue
                label = content[cell:start].strip()
                if not _is_label(label, env):
                    worded_cells.add(cell)
                    continue
                in_cell = True
        _, has_colon = _span_payload(children[i : close + 2], 0)
        header = _written_span(children[i : close + 2], 0, has_colon, content)
        found.append(_Misplaced(nth, row, header, label, in_cell))
    return found


def _header_not_first_warnings(
    tok: Token,
    heading: str,
    in_list_item: bool,
    quote_depth: int,
    env: dict,
    types: set[str],
    citation_sources: dict[int, str | None],
    meta_lines: Collection[int],
    line: int,
    file_path: str,
    lazy: Callable[[], Collection[int]],
) -> list[LintWarning]:
    """W_HEADER_NOT_FIRST for each header of an inline that stands after only a label on
    its line, right after a '|', or after only a label in a GFM table cell (S5
    [compiler-linter-split]).

    heading is the heading's markup, empty for a paragraph; line is the inline's
    first line. A valid F7 [metadata-line] line's text is a value. The message names
    the node that each typed citation after the header belongs to now, from the
    parser's walk (citation_sources): the citations up to the next such header and,
    for a table row, the end of its line.
    """
    atx = heading.startswith("#")
    skip = {n - line for n in meta_lines if n >= line}
    found = _misplaced_headers(tok, env, types, skip, not atx, lazy)
    if not found:
        return []

    # Where each header and each typed citation stand in the prose stream.
    strongs: list[int] = []
    cites: list[tuple[int, int, int]] = []  # start, end and line of a typed citation
    sources: list[str] = []
    if "[" in tok.content:
        parts: list[str] = []
        size = 0
        for c, part in _prose_token_parts(tok, env):
            if c.type == "strong_open" and not c.level:
                strongs.append(size)
            parts.append(part)
            size += len(part)
        prose, prose_lines = "".join(parts), inline_prose_lines(tok, env)[1]
        sources = _inline_prose_sources(tok, env)
        closers = [i for i, ch in enumerate(prose) if ch == "]"]
        cites = [
            (start, closers[bisect_left(closers, start)] + 1, prose_lines[start])
            for rel, targets, start in citation_clauses(prose)
            if rel and targets and line + prose_lines[start] in citation_sources
        ]
    starts = [start for start, _, _ in cites]

    warnings: list[LintWarning] = []
    for k, header in enumerate(found):
        message = f"'{header.header}' declares no node: a declaration has to start its block, "
        if not header.in_cell:
            message += f"and the label '{header.label}' stands before it."
        elif header.label:
            message += f"and here it follows a '|' and the label '{header.label}', as in a table cell."
        else:
            message += "and here it follows a '|', as in a table cell."

        if cites:
            first = bisect_left(starts, strongs[header.strong])
            after = bisect_left(starts, strongs[found[k + 1].strong]) if k + 1 < len(found) else len(cites)
            if header.in_cell:
                after = min(after, bisect_right(cites, header.row, key=lambda c: c[2]))
            # A clause with several relations is one citation.
            if first < after:
                start, end, row = cites[first]
                quoted = _SPAN_BREAK_RE.sub(" ", "".join(sources[start:end]))
                node = citation_sources[line + row]
                owner = f"belongs to '{node}' now" if node else "has no source node now"
                more = len({s for s, _, _ in cites[first:after]}) - 1
                subject = f"The typed citation '{quoted}' after it"
                if more:
                    subject = f"The typed citations after it, '{quoted}' and {more} more,"
                    owner = f"belong to '{node}' now" if node else "have no source node now"
                message += f" {subject} {owner}."

        # A label with a backtick is part of a code span that a '|' cut: not copied.
        label = "" if "`" in header.label else header.label
        fixed = " ".join(part for part in (header.header, label, "…") if part)
        if header.in_cell:
            message += (
                " Write the declaration outside the table, as a block of its own or a "
                f"list item: '- {fixed}'."
            )
        elif atx:
            message += f" Write '{fixed}', so that the header starts the heading."
        elif header.row or heading:
            blank = "after a blank line"
            if quote_depth:
                blank += " that keeps its '>'"
            message += f" Write it as a list item, '- {fixed}', or as '{fixed}' {blank}."
        elif in_list_item:
            if _TASK_BOX_RE.match(header.label):
                message += " The header cannot start an item that keeps its task box."
            message += f" Write '{fixed}', so that the header starts the block."
        else:
            message += f" Write '{fixed}', or '- {fixed}' as a list item."
        warnings.append(
            LintWarning(
                code="W_HEADER_NOT_FIRST",
                message=message,
                line=line + header.row,
                file=file_path,
            )
        )
    return warnings


# ---------------------------------------------------------------------------
# S20 [indentation-guards]: W_CONTINUATION_HEADER, W_MISALIGNED_INDENT and
# W_INDENTED_CODE_HEADER. They read the token stream and the source lines and
# change no graph: the parser never sees them.
# ---------------------------------------------------------------------------

# *Shapes* step 1: the leading spaces and tabs, then any run of blockquote markers
# ('>') and list markers (each followed by at least one space or tab), with the
# spaces and tabs after them. What is left is the line's rest.
_GUARD_MARKERS_RE = re.compile(r"[ \t]*(?:(?:>|(?:[-+*]|[0-9]{1,9}[.)])[ \t])[ \t]*)*")
# *Shapes* step 3: an ATX heading opener, one to six '#' and a space, a tab or the
# line's end.
_ATX_OPENER_RE = re.compile(r"#{1,6}(?:[ \t]|$)")
# *Shapes* step 2: the opener a declaration is read without, '#' to '######' and a
# space or a tab.
_ATX_DECLARATION_OPENER_RE = re.compile(r"#{1,6}[ \t]")
# *Shapes* step 5: the leading spaces and tabs and a run of '>' markers, each with
# the spaces and tabs after it. A list marker stays.
_QUOTE_RUN_RE = re.compile(r"[ \t]*(?:>[ \t]*)*")
# A list marker as CommonMark reads one: a space, a tab or the line's end after it.
_LIST_MARKER_RE = re.compile(r"(?:[-+*]|[0-9]{1,9}[.)])(?=[ \t]|$)")
# A line that may be blank for S20: spaces, tabs and '>' only. _guard_blank_rows
# decides.
_GUARD_BLANK_RE = re.compile(r"[ \t>]*")
# The tokens of the blocks a line can start (item 2); 'definition' is a link
# reference definition (_lint_md).
_BLOCK_START_TOKENS = frozenset(
    {
        "paragraph_open",
        "heading_open",
        "blockquote_open",
        "bullet_list_open",
        "ordered_list_open",
        "list_item_open",
        "code_block",
        "fence",
        "html_block",
        "hr",
        "definition",
    }
)
_CODE_ADVICE = "Remove the indentation that makes it code, or put the code in a fenced block."


class _ListItem(NamedTuple):
    """A list item as S20 [indentation-guards] item 2 reads it.

    first and end are its token's lines (from 0, end excluded); marker and content
    are M and C in its frame, -1 when its marker is not found on its first line
    (then no line is between them); quotes are the token indexes of the
    blockquotes that hold it, outermost first; parent is the index of the item
    around it in the list of items, -1 for none.
    """

    first: int
    end: int
    marker: int
    content: int
    empty: bool
    quotes: tuple[int, ...]
    parent: int


class _Mark(NamedTuple):
    """A container marker at the start of a source line, columns counted from 0.

    For a '>' (quote True), col is its column and content its blockquote's content
    column. For a list marker, col is the marker's column and content C, both
    counted from the line start; alone is True when only whitespace follows it.
    """

    quote: bool
    col: int
    content: int
    alone: bool


def _next_col(col: int, ch: str) -> int:
    """The column after ch at col: a tab advances to the next multiple of 4."""
    return (col // 4 + 1) * 4 if ch == "\t" else col + 1


def _skip_blank(line: str, i: int, col: int) -> tuple[int, int]:
    """Index and column past the spaces and tabs at line[i]."""
    while i < len(line) and line[i] in " \t":
        col = _next_col(col, line[i])
        i += 1
    return i, col


def _container_marks(line: str) -> list[_Mark]:
    """The blockquote and list markers that open a source line, left to right.

    S20 [indentation-guards], *Columns and indentation*: a '>' takes its own column
    and one column of a space or tab after it, of a tab only its first; a list
    item's C is its marker's column, plus the marker's width, plus the columns of
    whitespace after it, or the width plus one when the line holds only the marker
    or five or more columns of whitespace follow it.
    """
    marks: list[_Mark] = []
    i, col = 0, 0
    while True:
        i, col = _skip_blank(line, i, col)
        if i < len(line) and line[i] == ">":
            i, col = i + 1, col + 1
            content = col + 1 if i < len(line) and line[i] in " \t" else col
            marks.append(_Mark(True, col - 1, content, False))
            continue
        m = _LIST_MARKER_RE.match(line, i)
        if m is None:
            return marks
        width = m.end() - i
        after, after_col = _skip_blank(line, m.end(), col + width)
        alone = after >= len(line)
        space = after_col - col - width
        content = col + width + (1 if alone or space >= 5 else space)
        marks.append(_Mark(False, col, content, alone))
        i, col = m.end(), col + width


def _guard_blank_rows(tokens: list[Token], src_lines: list[str]) -> list[bool]:
    """Whether each source line (from 0) is blank for S20 [indentation-guards].

    *Columns and indentation*: only spaces, tabs and '>' markers, each '>' a
    container marker of a blockquote open on the line before. So a line is not
    blank when a blockquote opens on it, or when it holds more '>' than the
    blockquotes that hold it: the others are content, in code, an HTML block or a
    paragraph's text.
    """
    n = len(src_lines)
    depth = [0] * (n + 1)  # blockquotes that hold each line, as differences
    opens: set[int] = set()
    for tok in tokens:
        if tok.type != "blockquote_open" or not tok.map:
            continue
        first, end = tok.map[0], min(tok.map[1], n)
        opens.add(first)
        if first < end:
            depth[first] += 1
            depth[end] -= 1
    blank: list[bool] = []
    held = 0
    for row, line in enumerate(src_lines):
        held += depth[row]
        blank.append(
            _GUARD_BLANK_RE.fullmatch(line) is not None
            and (">" not in line or (row not in opens and line.count(">") == held))
        )
    return blank


def _list_item(
    tok: Token,
    nth: int,
    src_lines: list[str],
    blank: list[bool],
    quotes: tuple[int, ...],
    parent: int,
) -> _ListItem:
    """The _ListItem of a list_item_open token, the nth item that starts on its line.

    Nested items that start on one line open left to right, so the nth item is the
    nth list marker of the line. Its frame is the innermost blockquote that holds
    it, whose '>' is the last one before its marker.
    """
    first, end = tok.map or (0, 0)
    line = src_lines[first] if first < len(src_lines) else ""
    marks = _container_marks(line)
    items = [k for k, mark in enumerate(marks) if not mark.quote]
    if nth >= len(items):
        return _ListItem(first, end, -1, -1, False, quotes, parent)
    k = items[nth]
    base = next((mark.content for mark in reversed(marks[:k]) if mark.quote), 0)
    mark = marks[k]
    # An empty item: only its marker, and a blank next line, where it ends.
    empty = mark.alone and first + 1 < len(blank) and blank[first + 1]
    return _ListItem(
        first, end, mark.col - base, mark.content - base, empty, quotes, parent
    )


def _frame_indent(line: str, depth: int) -> int | None:
    """A line's indentation in the frame of its depth-th blockquote (0: the top level).

    The column of its first character that is not a space, a tab or one of the
    first depth '>' markers, less the content column of the depth-th one; None when
    the line does not hold depth '>' markers.
    """
    i, col, base = 0, 0, 0
    for _ in range(depth):
        i, col = _skip_blank(line, i, col)
        if i >= len(line) or line[i] != ">":
            return None
        i, col = i + 1, col + 1
        base = col + 1 if i < len(line) and line[i] in " \t" else col
    return _skip_blank(line, i, col)[1] - base


def _guard_rest(line: str) -> str:
    """The line's rest (S20 [indentation-guards], *Shapes* step 1)."""
    m = _GUARD_MARKERS_RE.match(line)
    return line[m.end() :] if m else line


def _declaration_span(rest: str, types: set[str], env: dict) -> str | None:
    """The Strong span and its colon as written, when rest is declaration-shaped.

    *Shapes* step 2: rest, without an ATX heading opener, read on its own as the
    text of a paragraph, declares a node under the parser's own check. Strong is
    its first child only when it starts with '**' or '__'.
    """
    m = _ATX_DECLARATION_OPENER_RE.match(rest)
    text = (rest[m.end() :] if m else rest).strip()
    if not text.startswith(("**", "__")):
        return None
    children = _LINT_MD.parseInline(text, dict(env))[0].children or []
    if extract_node_declaration(children, types) is None:
        return None
    # The Strong span opens at the first child that is not empty text.
    first = next(k for k, c in enumerate(children) if c.type != "text" or c.content.strip())
    _, has_colon = _span_payload(children, first)
    return _written_span(children, first, has_colon, text)


def _typed_citation(rest: str, env: dict) -> str | None:
    """The first bracket of rest, as written, that gives an edge read as a paragraph.

    *Shapes* step 4: a typed clause with a valid target, whatever its relation.
    A bracket runs from its opener to the first ']' after it.
    """
    text = rest.strip()
    if "[" not in text:
        return None
    tok = Token("inline", "", 0)
    tok.content = text
    prose, _ = inline_prose_lines(tok, env)
    for rel, targets, start in citation_clauses(prose):
        if rel and targets:
            end = prose.index("]", start) + 1
            return "".join(_inline_prose_sources(tok, env)[start:end])
    return None


def _code_line_shape(text: str, types: set[str], env: dict) -> tuple[str, str] | None:
    """(quote, what it loses) for a line of indented code with any of the five shapes.

    S20 [indentation-guards] item 3: the first of a declaration, a heading, an F6
    line, an F7 line and a typed citation.
    """
    rest = _guard_rest(text)
    span = _declaration_span(rest, types, env)
    if span is not None:
        return span, "declares no node"
    if _ATX_OPENER_RE.match(rest):
        return rest.rstrip(), "is no heading"
    m = _QUOTE_RUN_RE.match(text)
    unquoted = text[m.end() :] if m else text
    if CROSS_EDGE_RE.match(unquoted):
        return text.strip(), "gives no edge"
    if META_LINE_RE.match(unquoted):
        return text.strip(), "sets no metadata"
    bracket = _typed_citation(rest, env)
    if bracket is not None:
        return bracket, "gives no edge"
    return None


def _code_block_warnings(
    tok: Token, types: set[str], env: dict, file_path: str
) -> list[LintWarning]:
    """W_INDENTED_CODE_HEADER for each line of an indented code block with a shape.

    The one read of code for its content (FR6 [code-fence-isolation] rule 1): each
    line of the block's content, at its own line, once.
    """
    first = tok.map[0] if tok.map else 0
    warnings: list[LintWarning] = []
    for k, text in enumerate(tok.content.split("\n")):
        shape = _code_line_shape(text, types, env)
        if shape is not None:
            quote, lost = shape
            warnings.append(
                LintWarning(
                    code="W_INDENTED_CODE_HEADER",
                    message=(
                        f"'{quote}' is in an indented code block, so it {lost}. {_CODE_ADVICE}"
                    ),
                    line=first + k + 1,
                    file=file_path,
                )
            )
    return warnings


def _continuation_warnings(
    tok: Token, first: int, quote_depth: int, types: set[str], env: dict, file_path: str
) -> list[LintWarning]:
    """W_CONTINUATION_HEADER for each declaration- or heading-shaped line of a paragraph
    or a setext heading's text but its first (S20 [indentation-guards] item 1).

    first is the paragraph's first line (from 0); quote_depth the number of
    blockquotes that hold it. The line's text is the inline's line, without what
    its containers take.
    """
    advice = (
        "Start a new block for it: a blank line before it, at the indentation of the "
        "block it belongs to"
    )
    if quote_depth:
        advice += f", or a line '{' '.join('>' * quote_depth)}' before it to keep it in the blockquote"
    warnings: list[LintWarning] = []
    kinds = None
    for k, text in enumerate(tok.content.split("\n")):
        if k == 0:
            continue
        rest = _guard_rest(text)
        span = _declaration_span(rest, types, env)
        if span is None and not _ATX_OPENER_RE.match(rest):
            continue
        if kinds is None:
            kinds = line_start_kinds(tok, env)
        if kinds[k] != "top":
            continue  # it starts in a link's text or an inert part
        quote, lost = (span, "declares no node") if span else (rest.rstrip(), "is no heading")
        warnings.append(
            LintWarning(
                code="W_CONTINUATION_HEADER",
                message=(
                    f"'{quote}' continues the paragraph that starts on line {first + 1}, "
                    f"so it {lost}. {advice}."
                ),
                line=first + k + 1,
                file=file_path,
            )
        )
    return warnings


def _columns(n: int) -> str:
    return f"{n} column" if n == 1 else f"{n} columns"


def _misaligned_warnings(
    items: list[_ListItem],
    starts: dict[int, tuple[int, ...]],
    src_lines: list[str],
    blank: list[bool],
    file_path: str,
) -> list[LintWarning]:
    """W_MISALIGNED_INDENT at each line that starts a block (S20 [indentation-guards] item 2).

    starts maps each such line (from 0) to the blockquotes that hold it; blank says
    which lines are blank (_guard_blank_rows). The items that hold the last non-blank
    line before it are the innermost one's chain of parents; those that do not hold
    the line come first in it. At most one warning a line: the innermost item that
    meets the rule.
    """
    inner = [-1] * len(src_lines)
    for i, item in enumerate(items):  # an item comes before the items in it
        for row in range(item.first, min(item.end, len(src_lines))):
            inner[row] = i
    warnings: list[LintWarning] = []
    for row in sorted(starts):
        if blank[row]:
            continue  # a blank line starts no block; a '>' that opens a blockquote does
        prev = row - 1
        while prev >= 0 and blank[prev]:
            prev -= 1
        i = inner[prev] if prev >= 0 else -1
        while i >= 0:
            item = items[i]
            if item.first <= row < item.end:
                break  # it holds the line, and so does every item around it
            i = item.parent
            if starts[row][: len(item.quotes)] != item.quotes:
                continue  # a blockquote that holds the item does not hold the line
            x = _frame_indent(src_lines[row], len(item.quotes))
            if x is None or not (item.marker < x and (item.empty or x < item.content)):
                continue
            warnings.append(
                LintWarning(
                    code="W_MISALIGNED_INDENT",
                    message=_misaligned_message(x, item),
                    line=row + 1,
                    file=file_path,
                )
            )
            break
    return warnings


def _misaligned_message(x: int, item: _ListItem) -> str:
    if item.empty:
        # Removing the blank lines alone is enough only for C <= X < C+4. Below C it
        # leaves the block outside the item; at C+4 or more the block becomes an
        # indented code block in the item (S20 [indentation-guards] item 3).
        content = item.content
        fix = "" if content <= x < content + 4 else f" and indent it {_columns(content)}"
        return (
            f"indented {_columns(x)}, past the marker ({item.marker}) of the list item "
            f"on line {item.first + 1}, which holds only its marker and ends at the blank "
            "line after it, so this block is not in that item. Remove the blank lines "
            f"between them{fix} to put it in the item, or indent it {item.marker} to end "
            "the item."
        )
    return (
        f"indented {_columns(x)}, between the marker ({item.marker}) and the content "
        f"({item.content}) of the list item on line {item.first + 1}, so this block is "
        f"not in that item. Indent it {_columns(item.content)} to put it in the item, "
        f"or {item.marker} to end the item."
    )


def _indentation_guard_warnings(
    tokens: list[Token],
    src_lines: list[str],
    env: dict,
    types: set[str],
    file_path: str,
) -> list[LintWarning]:
    """The S20 [indentation-guards] warnings of a document, in line order.

    One pass over the tokens: paragraphs and setext headings for item 1, indented
    code blocks for item 3, and the list items, blockquotes and block starts that
    item 2 reads. On one line, W_MISALIGNED_INDENT comes first.
    """
    found: list[tuple[int, int, LintWarning]] = []
    quotes: list[int] = []
    open_items: list[int] = []
    items: list[_ListItem] = []
    items_on_line: dict[int, int] = {}
    starts: dict[int, tuple[int, ...]] = {}
    blank = _guard_blank_rows(tokens, src_lines)
    for idx, tok in enumerate(tokens):
        if tok.map and tok.type in _BLOCK_START_TOKENS:
            starts.setdefault(tok.map[0], tuple(quotes))
        if tok.type == "blockquote_open":
            quotes.append(idx)
        elif tok.type == "blockquote_close":
            quotes.pop()
        elif tok.type == "list_item_open" and tok.map:
            nth = items_on_line.get(tok.map[0], 0)
            items_on_line[tok.map[0]] = nth + 1
            parent = open_items[-1] if open_items else -1
            open_items.append(len(items))
            items.append(_list_item(tok, nth, src_lines, blank, tuple(quotes), parent))
        elif tok.type == "list_item_close" and open_items:
            open_items.pop()
        elif tok.type == "code_block":
            found.extend((w.line, 1, w) for w in _code_block_warnings(tok, types, env, file_path))
        elif tok.type == "inline" and idx and tokens[idx - 1].map:
            opener = tokens[idx - 1]
            # A paragraph, or a setext heading's text; an ATX heading is one line.
            if opener.type == "paragraph_open" or (
                opener.type == "heading_open" and not opener.markup.startswith("#")
            ):
                found.extend(
                    (w.line, 1, w)
                    for w in _continuation_warnings(
                        tok, (opener.map or [0])[0], len(quotes), types, env, file_path
                    )
                )
    found.extend(
        (w.line, 0, w)
        for w in _misaligned_warnings(items, starts, src_lines, blank, file_path)
    )
    found.sort(key=lambda entry: (entry[0], entry[1]))
    return [w for _, _, w in found]


def _merged_by_line(warnings: list[LintWarning], guards: list[LintWarning]) -> list[LintWarning]:
    """warnings with guards, which are in line order, merged in: each guard before the
    first warning of a later line. The order within each list stays."""
    merged: list[LintWarning] = []
    g = 0
    for w in warnings:
        while g < len(guards) and guards[g].line < w.line:
            merged.append(guards[g])
            g += 1
        merged.append(w)
    merged.extend(guards[g:])
    return merged
