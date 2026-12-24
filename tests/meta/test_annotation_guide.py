"""
Meta-test: the examples of the annotation guide follow the guide's own rules.

test_doc_examples.py counts the nodes and edges of each example. This file checks
what a count does not show, in docs/agent_annotation_guide.md:

- Annotating keeps the text. The worked example and the example of a clause with
  a label each have a source block (```text) and an annotated document. The clean
  export of the second equals the first, apart from paragraph breaks.
- Every example passes `check` and `lint --strict-lint`. A count alone also passes
  for an example with a cycle.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_doc_examples import Example, _extract_examples  # noqa: E402

_ROOT = Path(__file__).resolve().parents[2]
_GUIDE = _ROOT / "docs" / "agent_annotation_guide.md"
_BLOCK = re.compile(r"^(?P<indent> *)```(?:text|markdown)\n(?P<body>.*?)^(?P=indent)```$", re.M | re.S)
_WALKTHROUGH = re.compile(r"<pass4_annotated_markdown>\n(?P<body>\S.*?)</pass4_annotated_markdown>", re.S)


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "prosedag", *args], cwd=_ROOT, capture_output=True, text=True, encoding="utf-8"
    )


def _guide() -> str:
    return _GUIDE.read_text(encoding="utf-8").replace("\r\n", "\n")


def _blocks(text: str) -> list[str]:
    """The bodies of the text and markdown blocks of *text*, without their indentation."""
    return [re.sub(rf"(?m)^{m['indent']}", "", m["body"]) for m in _BLOCK.finditer(text)]


def _walkthrough() -> tuple[str, str]:
    """(source, annotated document) of the worked example."""
    section = _guide().partition("\n# Example Transduction Walkthrough\n")[2]
    found = _WALKTHROUGH.search(section)
    assert found, "the worked example has no annotated document"
    return _blocks(section)[0], found["body"]


def _clause() -> tuple[str, str]:
    """(source, annotated document) of the example of a clause with a label."""
    section = _guide().partition("**First Inline Token:**")[2].partition("**Blank Line Before:**")[0]
    source, annotated = _blocks(section)
    return source, annotated


def _paragraph_breaks_removed(text: str) -> str:
    """*text* with each paragraph that follows a paragraph joined to it: a header in
    the middle of a paragraph needs a blank line before it."""
    return re.sub(r"\n\n(?=[^\s\-*#>])", " ", text).strip()


def _text_problem(source: str, annotated: str, workdir: Path) -> str | None:
    """How the clean export of *annotated* differs from *source* (None: it does not)."""
    doc = workdir / "annotated.md"
    doc.write_text(annotated, encoding="utf-8")
    result = _run(str(doc), "export", "--format", "markdown", "--headers", "drop")
    assert result.returncode == 0, result.stderr
    want, got = _paragraph_breaks_removed(source), _paragraph_breaks_removed(result.stdout)
    return None if want == got else f"source:\n{want}\nclean export:\n{got}"


@pytest.mark.parametrize("pair", [_walkthrough, _clause])
def test_annotating_keeps_the_text(pair: Callable[[], tuple[str, str]], tmp_path: Path) -> None:
    source, annotated = pair()
    problem = _text_problem(source, annotated, tmp_path)
    assert problem is None, problem


def test_canary_text_problem_reports_a_changed_word_a_marker_and_a_lost_label(tmp_path: Path) -> None:
    source = "Intro. (a) No more than five retries.\n"
    assert _text_problem(source, "Intro.\n\n**Constraint (R):** (a) No more than five retries.\n", tmp_path) is None
    for wrong in (
        "Intro.\n\n**Constraint (R):** (a) At most five retries.\n",
        "Intro.\n\n- **Constraint (R):** (a) No more than five retries.\n",
        "Intro.\n\n**Constraint (R (a)):** No more than five retries.\n",
    ):
        assert _text_problem(source, wrong, tmp_path), wrong


def _examples() -> list[Example]:
    text = _guide()
    walkthrough = Example("walkthrough", 0, 0, _walkthrough()[1], "default")
    return [*_extract_examples(text, "guide"), walkthrough]


@pytest.mark.parametrize("command", [["check"], ["lint", "--strict-lint"]], ids=["check", "lint"])
def test_every_connected_example_passes(command: list[str], tmp_path: Path) -> None:
    """An example without an edge shows only a form, so `check` reports its nodes as orphans."""
    examples = [e for e in _examples() if "[->" in e.body]
    assert len(examples) >= 4
    for example in examples:
        doc = tmp_path / "example.md"
        doc.write_text(example.body, encoding="utf-8")
        result = _run(str(doc), *command)
        assert result.returncode == 0, f"{example.case_id}:{example.line}\n{result.stdout}{result.stderr}"


def _ancestors(topics: list[str], node: str, workdir: Path) -> list[str]:
    """`ancestors` of *node* in the one example that declares exactly *topics*, sorted."""
    bodies = [e.body for e in _examples() if re.findall(r"\*\*\w+ \((.+?)\)", e.body) == topics]
    assert len(bodies) == 1, f"{len(bodies)} examples declare {topics}"
    doc = workdir / "example.md"
    doc.write_text(bodies[0], encoding="utf-8")
    result = _run(str(doc), "ancestors", node, "--json")
    assert result.returncode == 0, result.stderr
    return sorted(n["id"] for n in json.loads(result.stdout)["nodes"])


_EXCEPTIONS = ["Refund Window", "Opened Software", "Faulty Disc"]
_NESTED_EXCEPTIONS = ["Return Period", "Custom Goods", "Damaged Goods"]
_SECTION_RULE = ["Payment Handling", "Card Storage", "Refund Log", "Audit Log", "Token Vault"]


@pytest.mark.parametrize(
    ("topics", "node", "expected"),
    [
        # 3.3: the rule lists its exceptions, also when it names one and when it holds them
        (_EXCEPTIONS, "@constraint:refund-window", ["@constraint:faulty-disc", "@constraint:opened-software"]),
        (_NESTED_EXCEPTIONS, "@constraint:return-period", ["@constraint:custom-goods", "@constraint:damaged-goods"]),
        # 3.4: a nested node that relies on the section's rule cites it and its parent
        (_SECTION_RULE, "@constraint:audit-log", ["@requirement:refund-log"]),
        (_SECTION_RULE, "@requirement:refund-log", []),
        (
            _SECTION_RULE,
            "@requirement:card-storage",
            ["@claim:token-vault", "@constraint:audit-log", "@goal:payment-handling", "@requirement:refund-log"],
        ),
    ],
)
def test_examples_answer_as_the_text_says(topics: list[str], node: str, expected: list[str], tmp_path: Path) -> None:
    assert _ancestors(topics, node, tmp_path) == expected
