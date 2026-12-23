"""Known-bug tests — ephemeral.

Each test asserts the *correct* behaviour and is marked xfail(strict=True), so:
- while the bug exists, the test reports as xfailed (suite stays green);
- once the bug is fixed, the test XPASSes and strict mode fails the run.
When that happens, delete the test, and close the bug where it is tracked.
The file stays, even when empty, for later tests of this kind.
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
