"""Known-bug tests — ephemeral; see the current pass's tracker
(local_docs/code_review/repair_protocol.md names it).

Each test asserts the *correct* behaviour and is marked xfail(strict=True), so:
- while the bug exists, the test reports as xfailed (suite stays green);
- once the bug is fixed, the test XPASSes and strict mode fails the run.
When that happens, delete the test, then mark the item fixed in the tracker.
The file stays, even when empty, for the next pass's tests (user, 2026-10-19).

The spec-conformance work tracks its known bugs in
local_docs/conformance/triage.md.

The conformance test T-15 was removed when its bug was fixed; its regression
test is test_typed_miss_is_one_finding_in_a_workspace in
tests/test_cli_contract.py.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from prosedag.linter import lint_text
from prosedag.parsers.markdown_parser import load_config, parse


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason=(
        "markdown-it's maxNesting cap drops content from 10 nested list levels on, "
        "from parse and lint, with no warning"
    ),
)
def test_content_after_twelve_nested_list_levels_is_not_lost_silently(tmp_path: Path) -> None:
    """A top-level declaration after 12 nested list levels is exported, or lint says
    why it is not."""
    text = "".join("  " * k + "- x\n" for k in range(12)) + "\n**Claim (Z):** z.\n"
    doc = tmp_path / "deep.md"
    doc.write_text(text, encoding="utf-8")
    config = load_config()
    exported = "@claim:z" in parse(str(doc), config).nodes
    warned = bool(lint_text(text, config, file_path=str(doc)))
    assert exported or warned


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason=(
        "after a tab in a blockquote three levels deep, markdown-it's columns differ "
        "from CommonMark's, so a block leaves its list item with no warning"
    ),
)
def test_tab_in_a_third_blockquote_keeps_the_item_or_warns(tmp_path: Path) -> None:
    """CommonMark puts line 3 in the item of line 1, so A contains C; markdown-it puts
    it outside. Either C is contained by A, or lint says why it is not."""
    text = ">>>\t- **Claim (A):** a.\n>>>\n> > >   **Claim (C):** c.\n"
    doc = tmp_path / "tab.md"
    doc.write_text(text, encoding="utf-8")
    config = load_config()
    contained = any(
        (s, t) == ("@claim:a", "@claim:c") for s, t, _ in parse(str(doc), config).edges
    )
    warned = bool(lint_text(text, config, file_path=str(doc)))
    assert contained or warned
