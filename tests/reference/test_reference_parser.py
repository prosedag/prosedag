"""The clean-room reference parser against the spec and against the product.

`refparser.py` was first written from the spec alone; see README.md here.

1. The reference reproduces the expected block of every example in the
   conformance file (tests/conformance/spec_examples.json): it still reads the
   spec as the examples do.
2. The reference and the product agree on the conformance examples, on every
   input in samples/ and on corpus_slice.jsonl (every 12th row of the generated
   parser corpus, plus its hand-written `fixed-*` rows).
3. The reference reads the line endings LF, CRLF and CR alike.
4. The reference and the product agree on U+FEFF: one that starts a file is
   removed, any other is content.

A failure is a product bug, a spec gap or a reference error. Change the
reference's reading only together with a recorded spec decision, and name that
decision in README.md; never change it only to match the product.
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from typing import Any

import pytest

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
SPEC_FILE = REPO / "tests" / "conformance" / "spec_examples.json"
SAMPLES = REPO / "samples"
CORPUS_SLICE = HERE / "corpus_slice.jsonl"
KEYS = ("nodes", "edges", "refs", "check")

sys.path[:0] = [str(HERE), str(REPO / "scripts"), str(REPO / "tests" / "meta")]

import refparser
import refparser_harness as harness
import test_spec_conformance as product_runner
from conformance_reader import Example

# (id, files, config or None)
Input = tuple[str, dict[str, str], Any]


def _conformance() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(SPEC_FILE.read_text(encoding="utf-8"))
    return data


def _sample_config(stem: str) -> Any:
    for name in (f"{stem}_config.json", f"{stem.split('_')[0]}_config.json"):
        path = SAMPLES / name
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8"))
    return None


def sample_inputs() -> list[Input]:
    """Each samples/*.md as one document; each subfolder as a document set.

    Each runs with the packaged config and, where one exists, with its own
    (samples/<stem>_config.json, or <first word of stem>_config.json).
    """
    out: list[Input] = []
    for md in sorted(SAMPLES.glob("*.md")):
        files = {"example.md": md.read_text(encoding="utf-8")}
        out.append((f"samples:{md.name}", files, None))
        cfg = _sample_config(md.stem)
        if cfg is not None:
            out.append((f"samples:{md.name}+config", files, cfg))
    for folder in sorted(p for p in SAMPLES.iterdir() if p.is_dir()):
        mds = sorted(folder.rglob("*.md"))
        if len(mds) == 1:
            files = {"example.md": mds[0].read_text(encoding="utf-8")}
        else:
            files = {str(p.relative_to(folder)): p.read_text(encoding="utf-8") for p in mds}
        out.append((f"samples:{folder.name}/", files, None))
        cfg = _sample_config(folder.name)
        if cfg is not None:
            out.append((f"samples:{folder.name}/+config", files, cfg))
    return out


def corpus_inputs(path: Path = CORPUS_SLICE) -> list[Input]:
    """Rows of a parser corpus file ({"id", "text"} per line), each one document."""
    rows = [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    return [(f"corpus:{r['id']}", {"example.md": r["text"]}, None) for r in rows]


def product(files: dict[str, str], config: Any) -> dict[str, Any]:
    """The product's normal form (package runner; lint left out)."""
    ex = Example(id="x", rule="r", source="s", line=1, files=files,
                 workspace=len(files) > 1 or "example.md" not in files,
                 config=config, expected={})
    with tempfile.TemporaryDirectory() as tmp:
        got = product_runner.run_example(ex, "package", Path(tmp), include_lint=False)
    return harness.normalise(got)


def reference(files: dict[str, str], config: Any, packaged: dict[str, Any]) -> dict[str, Any]:
    """The reference's normal form. Inputs are deep-copied: the parser may not change them."""
    return harness.normalise(refparser.parse(dict(files), json.loads(json.dumps(packaged)),
                                             json.loads(json.dumps(config))))


def _input_text(files: dict[str, str]) -> str:
    if len(files) == 1 and "example.md" in files:
        text = files["example.md"]
    else:
        text = "\n".join(f"--- {k}\n{v}" for k, v in files.items())
    return text if len(text) <= 1500 else text[:1500] + "\n[... cut]"


# ---------------------------------------------------------------------------
# 1. The reference against the expected blocks
# ---------------------------------------------------------------------------

_DATA = _conformance()
_PACKAGED: dict[str, Any] = _DATA["packaged_config"]


# Examples the spec states ahead of the reference: each fails on it until the
# reference update lands (red first). When it lands the example XPASSes and strict
# mode fails the run: delete its entry.
PENDING: dict[str, str] = {}


def _examples() -> list[Any]:
    return [
        pytest.param(e, id=e["id"], marks=[pytest.mark.xfail(strict=True, reason=PENDING[e["id"]])])
        if e["id"] in PENDING
        else pytest.param(e, id=e["id"])
        for e in _DATA["examples"]
    ]


def test_pending_examples_exist() -> None:
    """A PENDING entry names an example that exists, so none outlives its example."""
    assert set(PENDING) <= {e["id"] for e in _DATA["examples"]}


@pytest.mark.parametrize("example", _examples())
def test_reference_reproduces_the_expected_block(example: dict[str, Any]) -> None:
    want = harness.expected_form(example["expected"])
    got = reference(example["files"], example["config"], _PACKAGED)
    lines = harness.diff(want, got, KEYS)
    if lines:
        pytest.fail(f"{example['source']}:{example['line']} ({example['id']}); "
                    "expected = the example's block, got = the reference\n" + "\n".join(lines))


# ---------------------------------------------------------------------------
# 2. The reference against the product
# ---------------------------------------------------------------------------

# Spec examples are already proven equal by transitivity: test_spec_conformance.py
# asserts product == expected and test_reference_reproduces_the_expected_block asserts
# reference == expected. Differential checks here cover samples and the corpus slice.
_INPUTS = sample_inputs() + corpus_inputs()


def test_inputs_are_present_and_unique() -> None:
    ids = [i[0] for i in _INPUTS]
    assert len(ids) == len(set(ids)), "duplicate input IDs"
    for prefix in ("samples:", "corpus:"):
        assert any(i.startswith(prefix) for i in ids), f"no {prefix} inputs"


# Inputs on which the reference and the product read the spec differently while one
# of them waits for a spec change: each disagrees until that change lands, then
# XPASSes and strict mode fails the run: delete its entry.
PRODUCT_PENDING: dict[str, str] = {}


def _product_cases() -> list[Any]:
    return [
        pytest.param(i, id=i[0], marks=[pytest.mark.xfail(strict=True, reason=PRODUCT_PENDING[i[0]])])
        if i[0] in PRODUCT_PENDING
        else pytest.param(i, id=i[0])
        for i in _INPUTS
    ]


def test_product_pending_inputs_exist() -> None:
    """A PRODUCT_PENDING entry names an input that exists."""
    assert set(PRODUCT_PENDING) <= {i[0] for i in _INPUTS}


@pytest.mark.parametrize("item", _product_cases())
def test_reference_agrees_with_the_product(item: Input) -> None:
    iid, files, config = item
    lines = harness.diff(product(files, config), reference(files, config, _PACKAGED), KEYS)
    if lines:
        pytest.fail(f"{iid}{' (own config)' if config else ''}; "
                    "expected = the product, got = the reference\n"
                    + _input_text(files) + "\n" + "\n".join(lines))


# ---------------------------------------------------------------------------
# 3. Line endings (the conformance file is read with universal newlines, so no
#    example can hold a carriage return)
# ---------------------------------------------------------------------------

_LINE_ENDINGS_TEXT = (
    "---\n**Claim (F):** frontmatter.\n---\n"
    "**Claim (A):** a [ref: @claim:x].\n\n"
    "> [edge: supports] -> @claim:x\n"
    "> [meta: status] open\n\n"
    "**Claim (X):** x.\n"
)


@pytest.mark.parametrize("ending", ["\n", "\r\n", "\r"], ids=["lf", "crlf", "cr"])
def test_reference_reads_every_commonmark_line_ending(ending: str) -> None:
    got = reference({"example.md": _LINE_ENDINGS_TEXT.replace("\n", ending)}, None, _PACKAGED)
    assert got["edges"] == [["@claim:a", "@claim:x", "supports"]]
    assert got["refs"] == {"@claim:x": [[4, "@claim:a"]]}
    assert {nid: (n["line"], n["metadata"]) for nid, n in got["nodes"].items()} == {
        "@claim:a": (4, {"status": "open"}),
        "@claim:x": (9, {}),
    }


# ---------------------------------------------------------------------------
# 4. Byte-order marks. The product removes the mark when it reads a file, and
#    product() writes the files to disk, so both see a file that starts with it.
# ---------------------------------------------------------------------------

# With no blank line before it, the closing `---` would make `**Claim (F):**` a setext heading
# when the first `---` opens no frontmatter.
_FRONTMATTER_TEXT = "---\n\n**Claim (F):** frontmatter.\n\n---\n\n**Claim (A):** a.\n"
_TWO_CLAIMS_TEXT = "**Claim (A):** a.\n\n**Claim (B):** b.\n"


@pytest.mark.parametrize(
    ("files", "lines"),
    [
        pytest.param({"example.md": "\ufeff" + _TWO_CLAIMS_TEXT},
                     {"@claim:a": 1, "@claim:b": 3}, id="one-declaration"),
        pytest.param({"example.md": "\ufeff" + _FRONTMATTER_TEXT},
                     {"@claim:a": 7}, id="one-frontmatter"),
        pytest.param({"example.md": "\ufeff\ufeff" + _TWO_CLAIMS_TEXT},
                     {"@claim:b": 3}, id="two-declaration"),
        pytest.param({"example.md": "\ufeff\ufeff" + _FRONTMATTER_TEXT},
                     {"@claim:f": 3, "@claim:a": 7}, id="two-frontmatter"),
        pytest.param({"example.md": "**Claim (A):** a.\n\n\ufeff**Claim (B):** b.\n"},
                     {"@claim:a": 1}, id="middle"),
        pytest.param({"a.md": "**Claim (A):** a.\n", "b.md": "\ufeff**Claim (B):** b.\n"},
                     {"@claim:a": 1, "@claim:b": 1}, id="second-file-of-workspace"),
    ],
)
def test_reference_and_product_remove_one_leading_bom(
    files: dict[str, str], lines: dict[str, int]
) -> None:
    got = reference(files, None, _PACKAGED)
    assert {nid: n["line"] for nid, n in got["nodes"].items()} == lines
    assert not harness.diff(product(files, None), got, KEYS)


def test_a_conformance_example_starts_with_a_bom() -> None:
    """The mark is invisible, and its example reads the same without it: an editor that
    drops it would leave an example that tests nothing."""
    examples = _conformance()["examples"]
    assert any(t.startswith("\ufeff") for e in examples for t in e["files"].values())
