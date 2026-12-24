"""check's hint for a citation target that names no node (FR4 [invisible-breakage])."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from prosedag.cli.query import main

_ROOT = Path(__file__).resolve().parents[1]


def _write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def _run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str]:
    sys.argv = ["prosedag", *argv]
    code = 0
    try:
        main()
    except SystemExit as stop:
        code = int(stop.code or 0)
    return code, capsys.readouterr().out


@pytest.fixture
def check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", list(sys.argv))

    def run(files: dict[str, str], *flags: str) -> tuple[int, str]:
        _write(tmp_path, files)
        target = "." if len(files) > 1 else next(iter(files))
        return _run(capsys, target, "check", *flags)

    return run


def _findings(out: str) -> list[dict]:
    found = json.loads(out)["findings"]
    return [f for f in found if f["category"] in ("dangling_edges", "dangling_refs")]


def _doc(aliases: list[str], cited: str) -> str:
    """One node for each alias, then a node that cites *cited*."""
    nodes = [f"**Claim (N{i}) [{alias}]:** x.\n" for i, alias in enumerate(aliases)]
    nodes.append(f"**Risk (Asker):** y [-> {cited} (depends_on)].\n")
    return "\n".join(nodes)


@pytest.mark.parametrize(
    ("aliases", "cited", "meant"),
    [
        pytest.param(["@CACHE"], "@CAHCE", "@CACHE", id="swap-is-one-edit"),
        pytest.param(["@CACHE"], "@CACH", "@CACHE", id="deletion"),
        pytest.param(["@CACHE"], "@CACHEE", "@CACHE", id="insertion"),
        pytest.param(["@CACHE"], "@CASHE", "@CACHE", id="replacement"),
        pytest.param(["@CACHE"], "@cache", "@CACHE", id="case"),
        pytest.param(["@CACHE"], "@cahce", "@CACHE", id="case-and-swap"),
        pytest.param(["@CACHE"], "@CXCHX", None, id="two-edits-in-5"),
        pytest.param(["@ABCDEFGH"], "@ABCDEFXX", None, id="two-edits-in-8"),
        pytest.param(["@ABCDEFGHI"], "@ABCDEFGXX", "@ABCDEFGHI", id="two-edits-in-9"),
        pytest.param(["@ABCDEFGHI"], "@ABCDEFXXX", None, id="three-edits-in-9"),
        pytest.param(["@ABCD"], "@ABCX", "@ABCD", id="one-edit-in-4"),
        pytest.param(["@ABC"], "@ABX", None, id="one-edit-in-3"),
        pytest.param(["@ABC"], "@abc", "@ABC", id="case-in-3"),
        pytest.param(["@STORE", "@STOVE"], "@STOXE", None, id="tie-of-two-nodes"),
        pytest.param(["@STORE", "@STORAGE"], "@STORX", "@STORE", id="one-is-closer"),
        pytest.param(["@CACHE", "@Cache"], "@cache", None, id="tie-in-case"),
        pytest.param(["@cach", "@cace", "@CACHE"], "@cache", "@CACHE", id="only-case-beats-a-tie"),
        pytest.param(["@ABCDEFGHIJKL"], "@ACDEFGHIJL", "@ABCDEFGHIJKL", id="two-insertions"),
        pytest.param(["@ABCDEFGHIJ"], "@AxBCDEFGHIyJ", "@ABCDEFGHIJ", id="two-deletions"),
        pytest.param(["@REQ-13"], "@REQ-12", None, id="digit-replaced"),
        pytest.param(["@REQ-1"], "@REQ-12", None, id="digit-removed"),
        pytest.param(["@REQ-21"], "@REQ-12", None, id="digits-swapped"),
        pytest.param(["@REQ-13", "@REQ-1x"], "@REQ-12", None, id="tie-with-digit-name"),
        pytest.param(["@REQ-12"], "@REQ12", "@REQ-12", id="not-only-digits"),
        pytest.param(["@REQ-12"], "@req-12", "@REQ-12", id="case-with-digits"),
        pytest.param(["@CACH", "@CACHE"], "@cache", "@CACHE", id="closer-name-drops-the-farther"),
        pytest.param(["@ABCDEFGHIJ"], "@BACDEFGHXJ", "@ABCDEFGHIJ", id="swap-and-replacement"),
    ],
)
def test_suggestion_rule(check, aliases: list[str], cited: str, meant: str | None) -> None:
    files = {"doc.md": _doc(aliases, cited)}
    code, out = check(files, "--json")
    (finding,) = _findings(out)
    assert code == 1
    assert finding.get("suggestion") == meant
    assert finding["message"] == f"Edge target '{cited}' not found"
    assert finding["code"] == "E_TARGET_NOT_FOUND"
    text = check(files)[1]
    assert ("did you mean" in text) is (meant is not None)
    if meant is None:
        return
    assert f"; did you mean '{meant}'?\n" in text
    fixed = {"doc.md": files["doc.md"].replace(f"-> {cited} ", f"-> {meant} ")}
    assert _findings(check(fixed, "--json")[1]) == []


@pytest.mark.parametrize(
    ("header", "cited", "meant"),
    [
        pytest.param("**Claim (A) [@KEY1] [@KEY2]:** x.", "@KEY9", None, id="digits-only-apart"),
        pytest.param("**Claim (A) [@KEYB] [@KEYA]:** x.", "@KEYX", "@KEYA", id="two-aliases"),
        pytest.param("**Claim (abcde) [@claim:abcdf]:** x.", "@claim:abcdx",
                     "@claim:abcde", id="id-and-alias"),
    ],
)
def test_names_of_one_node_are_no_tie(check, header: str, cited: str, meant: str | None) -> None:
    text = f"{header}\n\n**Risk (Asker):** y [-> {cited} (depends_on)].\n"
    (finding,) = _findings(check({"doc.md": text}, "--json")[1])
    assert finding.get("suggestion") == meant


def test_digit_rule_is_for_the_chosen_name(check) -> None:
    # '@aaa' differs from '@2aaa' only in a digit; '@2a1a', the first of the node's
    # two equally close names, does not.
    text = "**Claim (A) [@2a1a] [@aaa]:** x.\n\n**Risk (B):** y [-> @2aaa (depends_on)].\n"
    (finding,) = _findings(check({"doc.md": text}, "--json")[1])
    assert finding.get("suggestion") == "@2a1a"


@pytest.mark.parametrize(
    "citation",
    ["x [-> @STAL (depends_on)].", "x.\n\n> [edge: depends_on] -> @STAL"],
    ids=["typed", "edge-line"],
)
def test_a_node_is_not_told_to_cite_itself(check, citation: str) -> None:
    files = {"doc.md": f"**Claim (A) [@STALE]:** {citation}\n"}
    for flags in ([], ["--json"], ["--format", "sarif"]):
        out = check(files, *flags)[1]
        assert "@STAL" in out
        assert "did you mean" not in out
        assert "suggestion" not in out


def test_another_node_is_told_the_same_target(check) -> None:
    text = (
        "**Claim (A) [@STALE]:** x [-> @STAL (depends_on)].\n\n"
        "**Claim (B):** y [-> @STAL (depends_on)].\n"
    )
    found = _findings(check({"doc.md": text}, "--json")[1])
    assert {f["source"]: f.get("suggestion") for f in found} == {
        "@claim:a": None,
        "@claim:b": "@STALE",
    }


@pytest.mark.parametrize("citation", ["[ref: @STAL]", "[-> @STAL]"])
def test_untyped_citation_of_its_own_node_is_suggested(check, citation: str) -> None:
    files = {"a.md": f"**Claim (A) [@STALE]:** x {citation}.\n", "b.md": "Text.\n"}
    (finding,) = _findings(check(files, "--json")[1])
    assert finding["suggestion"] == "@STALE"


def test_names_that_are_no_str_are_left_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "odd_names_parser.py").write_text(
        "from prosedag.ir import GraphIR, NodeAttr\n\n\n"
        "def parse(doc_path, config=None):\n"
        "    attr = NodeAttr(type='Claim', topic='A', aliases=[5])\n"
        "    return GraphIR(\n"
        "        nodes={'n1', 'n2'}, edges=[('n2', 'nx', 'r')], attrs={'n1': attr}\n"
        "    )\n",
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", list(sys.argv))
    _write(tmp_path, {"doc.md": "x\n"})
    for flags in ([], ["--json"]):
        code, out = _run(capsys, "doc.md", "--parser", "odd_names_parser", "check", *flags)
        assert code == 1
        assert "nx" in out


def test_canonical_id_is_suggested(check) -> None:
    text = "**Claim (Latency SLO):** x.\n\n**Risk (A):** y [-> @claim:latency-sla (threatens)].\n"
    out = check({"doc.md": text})[1]
    assert "; did you mean '@claim:latency-slo'?" in out


def test_alias_that_two_nodes_declare_is_not_suggested(check) -> None:
    files = {
        "a.md": "**Claim (A) [@SHARED]:** x [-> @SHAREX (threatens)].\n",
        "b.md": "**Claim (B) [@SHARED]:** y [-> @claim:a (threatens)].\n",
    }
    (finding,) = _findings(check(files, "--json")[1])
    assert "suggestion" not in finding
    assert "did you mean" not in check(files)[1]


def _folder(cited: str) -> dict[str, str]:
    return {
        "a.md": "**Claim (A) [@CACHE]:** x [-> @STALE (threatens)].\n",
        "sub/b.md": "**Claim (B) [@STALE]:** y.\n",
        "c.md": f"**Risk (C):** z [-> @CACHE (threatens)] {cited}.\n",
    }


@pytest.mark.parametrize(
    ("cited", "code", "meant"),
    [
        pytest.param("[-> a.md#@CAHCE (threatens)]", "E_TARGET_NOT_FOUND_IN_FILE",
                     "a.md#@CACHE", id="name-of-the-file"),
        pytest.param("[-> a.md#@STAEL (threatens)]", "E_TARGET_NOT_FOUND_IN_FILE",
                     None, id="name-of-another-file"),
        pytest.param("[-> sub/b.md#@STAEL (threatens)]", "E_TARGET_NOT_FOUND_IN_FILE",
                     "sub/b.md#@STALE", id="file-in-a-folder"),
        pytest.param("[-> x.md#@CAHCE (threatens)]", "E_FILE_NOT_FOUND", None, id="no-file"),
        pytest.param("[ref: @STAEL]", "E_TARGET_NOT_FOUND", "@STALE", id="ref"),
        pytest.param("[-> @STAEL]", "E_TARGET_NOT_FOUND", "@STALE", id="untyped"),
        pytest.param("[ref: a.md#@CAHCE]", "E_TARGET_NOT_FOUND_IN_FILE",
                     "a.md#@CACHE", id="ref-with-file"),
        pytest.param("[ref: @NOTHING]", "E_TARGET_NOT_FOUND", None, id="nothing-close"),
    ],
)
def test_workspace_suggestion(check, cited: str, code: str, meant: str | None) -> None:
    files = _folder(cited)
    (finding,) = _findings(check(files, "--json")[1])
    assert (finding["code"], finding.get("suggestion")) == (code, meant)
    text = check(files)[1]
    assert ("did you mean" in text) is (meant is not None)
    if meant is None:
        return
    (line,) = [ln for ln in text.splitlines() if "did you mean" in ln]
    assert line.endswith(f"; did you mean '{meant}'?")
    fixed = _folder(cited.replace(finding["target"], meant))
    assert check(fixed, "--json")[0] == 0


def test_provenance_mismatch_has_no_suggestion(check) -> None:
    files = _folder("[-> a.md#@STALE (threatens)]")
    out = check(files, "--json")[1]
    assert [f["code"] for f in json.loads(out)["findings"]] == ["E_PROVENANCE_MISMATCH"]
    assert "suggestion" not in out


def test_sarif_adds_the_hint_to_the_message(check) -> None:
    files = {"doc.md": _doc(["@CACHE"], "@CAHCE")}
    results = json.loads(check(files, "--format", "sarif")[1])["runs"][0]["results"]
    assert [r["message"]["text"] for r in results if r["ruleId"] == "E_TARGET_NOT_FOUND"] == [
        "Edge target '@CAHCE' not found; did you mean '@CACHE'?"
    ]


@pytest.mark.parametrize("cited", ["@CA\u2028CHE", "@CACHE{0}", "@CACHE\\", "@\uff43\uff41\uff43\uff48\uff45", "@"])
def test_odd_target_keeps_one_line(check, cited: str) -> None:
    files = {"doc.md": _doc(["@CACHE"], "@OTHER") + f"\n> [edge: threatens] -> {cited}\n"}
    for flags in ([], ["--json"], ["--format", "sarif"]):
        code, out = check(files, *flags)
        assert code == 1
        assert "\u2028" not in out


def test_same_output_under_several_hash_seeds(tmp_path: Path) -> None:
    _write(tmp_path, _folder("[-> @STAEL (threatens)] [-> @CACHX (threatens)] [ref: @CAHCE]"))
    outputs = set()
    for seed in ("0", "1", "2", "3"):
        env = {**os.environ, "PYTHONHASHSEED": seed, "PYTHONPATH": str(_ROOT)}
        run = subprocess.run(
            [sys.executable, "-m", "prosedag.cli.query", ".", "check", "--json"],
            cwd=tmp_path, env=env, capture_output=True, text=True, encoding="utf-8",
        )
        outputs.add(run.stdout)
    (out,) = outputs
    assert out.count('"suggestion"') == 3
