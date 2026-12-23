"""The search command and prosedag.search: ranking, words, output."""

from __future__ import annotations

import json
import os
import subprocess
import time
import unicodedata
from collections.abc import Callable
from pathlib import Path

import pytest
from _cli_helpers import (
    _run_amalgam,
    _run_amalgam_inproc,
    _run_package,
    _run_package_inproc,
)

from prosedag.ir import GraphIR, NodeAttr
from prosedag.search import query_words, search_nodes

_DOC = """\
# Doc

**Constraint (Request quota) [@AUTH-RL]:** Each client may send 100 requests per minute.

**Claim (Burst):** A short burst is fine [-> @constraint:request-quota (qualifies)].

**Claim (Vietnamese):** Giới hạn tốc độ cho mỗi khách hàng.

**Claim (Japanese):** 暗号鍵は毎月ローテーションする。APIキーも同じ。

**Claim (German):** Die Straße wird gedrosselt.

**Claim (Hindi):** की सीमा तय है।
"""

_RUNNERS = pytest.mark.parametrize(
    "run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"]
)


def _search(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path, *args: str
) -> subprocess.CompletedProcess[str]:
    (tmp_path / "d.md").write_text(_DOC, encoding="utf-8")
    return run("d.md", "search", *args, cwd=tmp_path)


def _ids(proc: subprocess.CompletedProcess[str]) -> list[str]:
    return [line.split("  ")[0] for line in proc.stdout.splitlines()]


@_RUNNERS
def test_line_has_id_aliases_place_and_lead_sentence(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    proc = _search(run, tmp_path, "requests minute")
    assert (proc.returncode, proc.stdout) == (
        0,
        "@constraint:request-quota  [@AUTH-RL]  d.md:3  "
        "Each client may send 100 requests per minute.\n",
    )
    # A removed citation leaves no space before the final period.
    assert _search(run, tmp_path, "burst").stdout == (
        "@claim:burst  d.md:5  A short burst is fine.\n"
    )


@_RUNNERS
def test_json(run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path) -> None:
    proc = _search(run, tmp_path, "quota", "--json", "--limit", "1")
    data = json.loads(proc.stdout)
    assert list(data) == ["query", "total", "hits"]
    assert (data["query"], data["total"], len(data["hits"])) == ("quota", 1, 1)
    hit = data["hits"][0]
    assert list(hit) == [
        "id", "type", "topic", "aliases", "file", "line", "lead_sentence", "score",
    ]
    assert hit["score"] == round(hit["score"], 6) > 0
    del hit["score"]
    assert hit == {
        "id": "@constraint:request-quota",
        "type": "Constraint",
        "topic": "Request quota",
        "aliases": ["@AUTH-RL"],
        "file": "d.md",
        "line": 3,
        "lead_sentence": "Each client may send 100 requests per minute.",
    }


@_RUNNERS
@pytest.mark.parametrize("args", [["zebra"], ["quota", "--type", "Risk"]])
def test_no_match(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path, args: list[str]
) -> None:
    proc = _search(run, tmp_path, *args)
    assert (proc.returncode, proc.stdout) == (0, "No match.\n")


@_RUNNERS
@pytest.mark.parametrize(
    "args", [["..."], [""], ["x", "--limit", "0"], ["x", "--limit", "two"]]
)
def test_usage_errors(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path, args: list[str]
) -> None:
    proc = _search(run, tmp_path, *args)
    assert (proc.returncode, proc.stdout) == (2, "")


@_RUNNERS
def test_a_file_qualified_id_comes_first(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    (tmp_path / "q.md").write_text(
        "**Claim (Q md claim zz):** q md claim zz.\n\n**Claim (ZZ):** Something else.\n",
        encoding="utf-8",
    )
    for query, first in (("q md claim zz", "@claim:q-md-claim-zz"), ("q.md#@claim:zz", "@claim:zz")):
        assert _ids(run("q.md", "search", query, cwd=tmp_path))[0] == first


@_RUNNERS
def test_a_question_keeps_no_space_and_ten_is_the_limit(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    (tmp_path / "q.md").write_text(
        "**Claim (Other):** Is it [-> @claim:n0 (supports)]?\n\n"
        + "".join(f"**Claim (n{i}):** Many.\n\n" for i in range(12)),
        encoding="utf-8",
    )
    assert run("q.md", "search", "other", cwd=tmp_path).stdout.endswith("  Is it?\n")
    assert len(_ids(run("q.md", "search", "many", cwd=tmp_path))) == 10


@_RUNNERS
def test_type_limit_and_total(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    every = json.loads(_search(run, tmp_path, "claim", "--json").stdout)
    two = json.loads(
        _search(run, tmp_path, "claim", "--type", "claim", "--limit", "2", "--json").stdout
    )
    assert (every["total"], two["total"]) == (5, 5)
    assert two["hits"] == every["hits"][:2]  # --type does not change a score


@_RUNNERS
@pytest.mark.parametrize(
    ("query", "node"),
    [
        ("tốc độ", "@claim:vietnamese"),
        (unicodedata.normalize("NFD", "GIỚI HẠN"), "@claim:vietnamese"),
        ("鍵", "@claim:japanese"),
        ("ローテーション", "@claim:japanese"),
        ("ｱﾋﾟ キー", "@claim:japanese"),
        ("api", "@claim:japanese"),
        ("STRASSE", "@claim:german"),
        ("सीमा", "@claim:hindi"),
    ],
    ids=["vietnamese", "decomposed", "one-han", "katakana", "halfwidth", "latin-in-japanese",
         "german", "hindi"],
)
def test_words_in_other_scripts(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path, query: str, node: str
) -> None:
    assert _ids(_search(run, tmp_path, query)) == [node]


@pytest.mark.parametrize(
    ("text", "words"),
    [
        ("Rate-limit_2: a", {"rate", "limit", "2", "a"}),
        ("की सीमा", {"की", "सीमा"}),
        ("东京都", {"东京", "京都", "东京都"}),
        ("东京", {"东京"}),
        ("京", {"京"}),
        ("กิน", {"กิน"}),  # a vowel sign stays with its consonant: two characters
        ("soft\u00adware", {"software"}),
        ("... --", set()),
    ],
)
def test_query_words(text: str, words: set[str]) -> None:
    assert query_words(text) == words


def _ir(**attrs: NodeAttr) -> GraphIR:
    named = {f"@claim:{name}": attr for name, attr in attrs.items()}
    return GraphIR(nodes=set(named), attrs=named)


@pytest.mark.parametrize(
    ("query", "attr"),
    [
        ("piece", NodeAttr()),  # the ID is @claim:one-piece
        ("rl", NodeAttr(aliases=["@AUTH-RL"])),
        ("quota", NodeAttr(topic="Request quota")),
        ("minute", NodeAttr(lead_sentence="Once per minute.")),
        ("속도", NodeAttr(lead_sentence="속도를 제한한다.")),
        ("istanbul", NodeAttr(topic="İstanbul")),
        ("İSTANBUL", NodeAttr(topic="Istanbul")),
    ],
    ids=["id", "alias", "topic", "lead", "hangul", "dotted-i", "dotted-i-query"],
)
def test_each_field_is_searched(query: str, attr: NodeAttr) -> None:
    ir = _ir(**{"one-piece": attr, "other": NodeAttr(topic="Else")})
    (hit,) = search_nodes(ir, query)[1]
    assert hit.id == "@claim:one-piece"
    assert hit.score > 0


def test_a_topic_counts_more_than_a_lead_sentence() -> None:
    ir = _ir(a=NodeAttr(lead_sentence="Quota."), b=NodeAttr(topic="Quota"))
    assert [h.id for h in search_nodes(ir, "quota")[1]] == ["@claim:b", "@claim:a"]


def test_aliases_given_as_a_set_are_sorted() -> None:
    aliases = {f"@A{i}" for i in range(9)}
    ir = _ir(a=NodeAttr(aliases=aliases))  # type: ignore[arg-type]
    assert search_nodes(ir, "claim")[1][0].aliases == sorted(aliases)


def test_pairs_do_not_match_a_single_shared_character() -> None:
    ir = _ir(a=NodeAttr(topic="东京"), b=NodeAttr(topic="京剧"))
    assert [h.id for h in search_nodes(ir, "东京")[1]] == ["@claim:a"]


@pytest.mark.parametrize("query", ["@claim:zz", "claim:zz", "@Z9", "Z9"])
def test_an_exact_id_or_alias_comes_first(query: str) -> None:
    ir = _ir(
        aa=NodeAttr(topic="claim zz z9 claim zz z9"),
        zz=NodeAttr(aliases=["@Z9"]),
    )
    assert search_nodes(ir, query)[1][0].id == "@claim:zz"


def test_every_node_of_a_shared_alias_comes_first_by_id() -> None:
    ir = _ir(
        c=NodeAttr(topic="shared shared shared"),
        b=NodeAttr(aliases=["@shared"]),
        a=NodeAttr(aliases=["@shared"]),
    )
    assert [h.id for h in search_nodes(ir, "@shared")[1]] == [
        "@claim:a", "@claim:b", "@claim:c",
    ]


def test_ties_break_by_id_and_a_rarer_word_ranks_higher() -> None:
    ir = _ir(
        b=NodeAttr(topic="common"),
        a=NodeAttr(topic="common"),
        c=NodeAttr(topic="rare"),
        d=NodeAttr(topic="common"),
    )
    assert [h.id for h in search_nodes(ir, "common rare")[1]] == [
        "@claim:c", "@claim:a", "@claim:b", "@claim:d",
    ]


def test_missing_and_null_fields_give_null() -> None:
    class Bare:
        aliases: list[str] = []

    nodes = {"@claim:a", "@claim:b", "@claim:c"}
    nulls = NodeAttr()
    nulls.type = nulls.topic = nulls.lead_sentence = None  # type: ignore[assignment]
    nulls.line = nulls.source_file = None  # type: ignore[assignment]
    ir = GraphIR(nodes=nodes, attrs={"@claim:a": Bare(), "@claim:b": nulls})  # type: ignore[dict-item]
    total, hits = search_nodes(ir, "claim")
    assert total == 3
    for hit in hits:
        assert (hit.type, hit.topic, hit.file, hit.line, hit.lead_sentence) == (None,) * 5
        assert hit.aliases == []


_PLUGIN = """\
from prosedag.ir import GraphIR


def parse(doc_path, config=None):
    return GraphIR(nodes={"@claim:a"}, edges=[])
"""


@pytest.mark.parametrize("run", [_run_package, _run_amalgam], ids=["package", "amalgam"])
def test_a_parser_without_attrs(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    (tmp_path / "bare_parser.py").write_text(_PLUGIN, encoding="utf-8")
    (tmp_path / "d.md").write_text("x\n", encoding="utf-8")
    env = {"PYTHONPATH": os.pathsep.join([str(tmp_path), str(Path(__file__).parents[1])])}
    args = ("d.md", "--parser", "bare_parser", "search", "claim")
    assert run(*args, cwd=tmp_path, env=env).stdout == "@claim:a\n"


@pytest.mark.parametrize("run", [_run_package, _run_amalgam], ids=["package", "amalgam"])
def test_output_does_not_depend_on_the_hash_seed(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    (tmp_path / "ws").mkdir()
    for name in ("a", "b"):
        (tmp_path / "ws" / f"{name}.md").write_text(
            "".join(
                f"**Claim ({name} {i}) [@S]:** alpha beta gamma delta {'eta ' * (i % 3)}.\n\n"
                for i in range(12)
            ),
            encoding="utf-8",
        )
    outputs = {
        run(
            "ws", "search", "delta eta alpha S", "--limit", "30", "--json",
            cwd=tmp_path, env={"PYTHONHASHSEED": str(seed)},
        ).stdout
        for seed in range(5)
    }
    assert len(outputs) == 1
    assert json.loads(outputs.pop())["total"] == 24


def test_ten_thousand_nodes() -> None:
    lead = "Each client may send one hundred requests per minute to the public gateway."
    ir = _ir(**{f"n{i}": NodeAttr(topic=f"Quota {i}", lead_sentence=lead) for i in range(10_000)})
    start = time.perf_counter()
    total, hits = search_nodes(ir, "requests quota 77")
    assert time.perf_counter() - start < 5
    assert total == 10_000
    assert hits[0].id == "@claim:n77"
