"""Search — rank the declared nodes of a GraphIR by the words of a query.

BM25 over each node's ID, aliases, topic and lead sentence, computed on every run:
no index file and no dependency beyond the standard library. No parser imports.
The order and the scores depend on the graph and the query alone (P8
[output-determinism]): nodes and query words are summed in sorted order.
"""

from __future__ import annotations

import math
import unicodedata
from collections.abc import Iterator
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from itertools import pairwise
from typing import Any

from prosedag.ir import (
    GraphIR,
    _declared_attrs,
    _is_line,
    _name_owners,
    target_resolver,
)

# The weights of the ranking. A word counts this many times in each field.
_FIELD_WEIGHTS = {"id": 2, "aliases": 2, "topic": 3, "lead_sentence": 1}
# The usual BM25 constants: how fast a repeated word saturates, and how much a
# long node is marked down.
_BM25_K1 = 1.2
_BM25_B = 0.75

# Scripts written without spaces between words, and Hangul, whose words carry
# their particles: Thai, Lao, Myanmar, Hangul, Khmer, Hiragana, Katakana, Han.
_SPACELESS_RANGES = (
    (0x0E00, 0x0EFF),  # Thai, Lao
    (0x1000, 0x109F),  # Myanmar
    (0x1100, 0x11FF),  # Hangul Jamo
    (0x1780, 0x17FF),  # Khmer
    (0x19E0, 0x19FF),
    (0x2E80, 0x2FDF),  # Han radicals
    (0x3005, 0x3007),
    (0x3040, 0x30FF),  # Hiragana, Katakana
    (0x3130, 0x318F),
    (0x31F0, 0x31FF),
    (0x3400, 0x4DBF),  # Han
    (0x4E00, 0x9FFF),
    (0xA960, 0xA97F),
    (0xA9E0, 0xA9FF),
    (0xAA60, 0xAA7F),
    (0xAC00, 0xD7FF),  # Hangul syllables
    (0xF900, 0xFAFF),
    (0x1AFF0, 0x1B16F),  # Kana
    (0x20000, 0x3FFFF),  # Han
)

# Invisible characters that stand inside a word: soft hyphen, the zero-width
# (non-)joiner, word joiner, byte order mark. A zero-width space separates words.
_IN_WORD_INVISIBLE = dict.fromkeys((0x00AD, 0x200C, 0x200D, 0x2060, 0xFEFF))


@dataclass
class SearchHit:
    """One node that matches. A field the parser does not record is None."""

    id: str
    type: str | None
    topic: str | None
    aliases: list[str]
    file: str | None
    line: int | None
    lead_sentence: str | None
    score: float


def _is_spaceless(char: str) -> bool:
    code = ord(char)
    return code >= 0x0E00 and any(low <= code <= high for low, high in _SPACELESS_RANGES)


def _runs(text: str) -> Iterator[tuple[bool, list[str]]]:
    """(spaceless, characters) for each run of letters and digits in *text*, after
    NFKC and casefold. A character is a letter or digit with the combining marks that
    follow it, so a vowel sign or an accent never breaks a word. A run ends where a
    script without spaces meets one with spaces."""
    text = unicodedata.normalize("NFKC", text).casefold()
    text = unicodedata.normalize("NFKC", text).translate(_IN_WORD_INVISIBLE)
    text = text.replace("i\u0307", "i")  # casefold leaves the dot of a capital İ
    starts: list[int] = []  # where each character of the open run starts
    spaceless = False

    def run(end: int) -> tuple[bool, list[str]]:
        return spaceless, [text[a:b] for a, b in pairwise([*starts, end])]

    for i, char in enumerate(text):
        if char.isalnum():
            kind = _is_spaceless(char)
            if starts and kind != spaceless:
                yield run(i)
                starts = []
            spaceless = kind
            starts.append(i)
        elif starts and not unicodedata.category(char).startswith("M"):
            yield run(i)
            starts = []
    if starts:
        yield run(len(text))


def _indexed_words(text: str) -> tuple[list[str], int]:
    """(words, length) of a node's text. A run without spaces gives each character,
    each pair and the whole run, so that one character is findable too. length counts
    a word as 1 and such a run as its number of characters."""
    words: list[str] = []
    length = 0
    for spaceless, chars in _runs(text):
        if not spaceless:
            words.append("".join(chars))
            length += 1
            continue
        words += chars
        words += [a + b for a, b in pairwise(chars)]
        if len(chars) > 2:
            words.append("".join(chars))
        length += len(chars)
    return words, length


def query_words(query: str) -> set[str]:
    """The words a query looks for; empty when it holds no letter and no digit. A
    run without spaces gives its pairs, not its single characters, unless it is one
    character: two characters do not match a node that holds only one of them."""
    words: set[str] = set()
    for spaceless, chars in _runs(query):
        if spaceless:
            words.update(a + b for a, b in pairwise(chars))
        if not spaceless or len(chars) != 2:
            words.add("".join(chars))
    return words


def _field_text(value: Any) -> str | None:
    """A parser's value as text; None when it is missing or empty."""
    if value is None:
        return None
    return f"{value}" or None


def _alias_list(value: Any) -> list[str]:
    """A node's aliases as written; a set, which has no order, is sorted."""
    if not value:
        return []
    names = [f"{alias}" for alias in value]
    return sorted(names) if isinstance(value, AbstractSet) else names


def _hit(node_id: str, attr: Any) -> SearchHit:
    line = getattr(attr, "line", None)
    return SearchHit(
        id=node_id,
        type=_field_text(getattr(attr, "type", None)),
        topic=_field_text(getattr(attr, "topic", None)),
        aliases=_alias_list(getattr(attr, "aliases", None)),
        file=_field_text(getattr(attr, "source_file", None)),
        line=line if _is_line(line) else None,
        lead_sentence=_field_text(getattr(attr, "lead_sentence", None)),
        score=0.0,
    )


def _named_exactly(ir: GraphIR, query: str, root_paths: dict[str, str] | None) -> set[str]:
    """The nodes that *query* names: an ID or alias, with or without its '@' (every
    node that declares a shared alias), or a file-qualified target."""
    name = query.strip()
    owners = _name_owners(ir)
    named = set(owners.get(name, ())) | set(owners.get(f"@{name}", ()))
    resolved = target_resolver(ir, root_paths=root_paths)(name)
    if resolved is not None:
        named.add(resolved)
    return named


def search_nodes(
    ir: GraphIR,
    query: str,
    *,
    node_type: str | None = None,
    limit: int = 10,
    root_paths: dict[str, str] | None = None,
) -> tuple[int, list[SearchHit]]:
    """(number of matching nodes, the first *limit* of them) for *query*.

    A node the query names exactly comes first; then the BM25 score, highest first;
    ties go by ID. node_type, compared without case, filters the hits and does not
    change a score. root_paths is validate_workspace's, for a file-qualified query.
    """
    wanted = sorted(query_words(query))
    looked_for = set(wanted)
    declared = _declared_attrs(ir)  # in sorted ID order
    hits: list[SearchHit] = []
    counts: list[dict[str, int]] = []  # per node: each query word → weighted count
    lengths: list[int] = []
    nodes_with: dict[str, int] = dict.fromkeys(wanted, 0)
    for node_id, attr in declared.items():
        hit = _hit(node_id, attr)
        fields = {
            "id": node_id,
            "aliases": " ".join(hit.aliases),
            "topic": hit.topic or "",
            "lead_sentence": hit.lead_sentence or "",
        }
        found: dict[str, int] = {}
        length = 0
        for field_name, weight in _FIELD_WEIGHTS.items():
            words, size = _indexed_words(fields[field_name])
            length += weight * size
            for word in words:
                if word in looked_for:
                    found[word] = found.get(word, 0) + weight
        for word in found:
            nodes_with[word] += 1
        hits.append(hit)
        counts.append(found)
        lengths.append(length)

    average = sum(lengths) / len(lengths) if lengths else 0.0
    idf = {
        word: math.log(1 + (len(hits) - n + 0.5) / (n + 0.5)) for word, n in nodes_with.items()
    }
    named = _named_exactly(ir, query, root_paths)
    kind = None if node_type is None else node_type.casefold()
    matches: list[SearchHit] = []
    for hit, found, length in zip(hits, counts, lengths, strict=True):
        if not found and hit.id not in named:
            continue
        if kind is not None and (hit.type or "").casefold() != kind:
            continue
        score = 0.0
        for word in wanted:  # a fixed order: float sums depend on it
            tf = found.get(word, 0)
            if tf:
                norm = 1 - _BM25_B + _BM25_B * length / average
                score += idf[word] * tf * (_BM25_K1 + 1) / (tf + _BM25_K1 * norm)
        hit.score = round(score, 6)
        matches.append(hit)
    matches.sort(key=lambda h: (h.id not in named, -h.score, h.id))
    return len(matches), matches[:limit]
