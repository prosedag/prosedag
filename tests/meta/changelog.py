"""
The part of CHANGELOG.md that the guards of "exists now" read.

A released entry is history: a command, a path or a name it cites may be renamed
later, and the entry stays as it was. The guards of paths, commands, links,
examples, citations and retired terms therefore read the changelog only above its
newest released heading: the introduction and "Unreleased". Every other doc they
read whole. The guards that scan every tracked file (test_public_references.py,
test_unicode_hygiene.py) read the changelog whole.
"""

from __future__ import annotations

import re
from pathlib import Path

CHANGELOG = "CHANGELOG.md"
# ## 0.1.0 - 2026-12-23
RELEASED_HEADING = re.compile(r"^## (\d+\.\d+\.\d+) - \d{4}-\d{2}-\d{2}$", re.M)


def current_text(path: Path) -> str:
    """The text of *path* that names what exists now. Its line numbers are the
    file's, as it is the file's start."""
    text = path.read_text(encoding="utf-8")
    if path.name != CHANGELOG:
        return text
    released = RELEASED_HEADING.search(text)
    return text[: released.start()] if released else text
