"""Findings as a SARIF 2.1.0 log, for code scanning and editors.

sarif_log() takes the findings as `check --json` and `lint` produce them: each
with a 'code', a 'message', a 'file' and a 'line' (either may be None) and, for
some, 'locations', a list of [file, line] (S21 [diagnostic-reporting]).
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import quote

from prosedag.ir import _is_line

# The short text of each code the tool can emit; a test compares it with the code
# table of the specification.
RULE_TEXTS = {
    "E_AMBIGUOUS_TARGET": "Cited alias that more than one node declares",
    "E_CYCLE": "Cycle of causal edges",
    "E_DUPLICATE_NODE_ID": "Two declarations produce one ID",
    "E_FILE_NOT_FOUND": "File not found",
    "E_INVALID_METADATA_VALUE": "Metadata value that the config rejects",
    "E_NESTING_LIMIT": "Content nested too deeply to be read",
    "E_ORPHAN_EDGE": "Edge with no source node",
    "E_ORPHAN_NODE": "Node with no edge",
    "E_PROVENANCE_MISMATCH": "Node cited in a file that does not declare it",
    "E_TARGET_NOT_FOUND": "Cited node not found",
    "E_TARGET_NOT_FOUND_IN_FILE": "Cited node not found in the named file",
    "E_UNKNOWN_METADATA_KEY": "Metadata key that the config does not list",
    "E_UNKNOWN_QUALIFIER": "Qualifier not configured for the node type",
    "H_UNTYPED_ARROW": "Arrow citation with no relation",
    "W_CONTINUATION_HEADER": "Header that continues a paragraph",
    "W_DUPLICATE_ALIAS": "Alias that two nodes declare",
    "W_DUPLICATE_METADATA_KEY": "Metadata key given twice for one node",
    "W_EMPHASIS_HEADER": "Header in emphasis instead of bold",
    "W_HEADER_NOT_FIRST": "Header that does not start its block",
    "W_INDENTED_CODE_HEADER": "Syntax inside an indented code block",
    "W_INVALID_METADATA_VALUE": "Metadata value that the config rejects",
    "W_MALFORMED_CITATION": "Malformed citation",
    "W_MALFORMED_EDGE": "Line that gives no cross-boundary edge",
    "W_MALFORMED_HEADER": "Malformed declaration header",
    "W_MALFORMED_METADATA": "Line that gives no metadata",
    "W_MISALIGNED_INDENT": "Block indented short of the list item above it",
    "W_MISSING_COLON": "Declaration header with no colon at its end",
    "W_SETEXT_DECLARATION": "Declaration turned into a heading by an underline",
    "W_SETEXT_HEADING": "Underlined heading that ends the scope of a node",
    "W_SUSPECTED_TYPO": "Header type close to a configured type",
    "W_UNKNOWN_METADATA_KEY": "Metadata key that the config does not list",
    "W_UNKNOWN_QUALIFIER": "Qualifier not configured for the node type",
    "W_UNKNOWN_RELATION": "Relation that the config does not list",
    "W_UNQUOTED_PATH_WITH_SPACES": "Path with spaces that is not quoted",
    "W_UNSPACED_ARROW": "Citation arrow with no space before the target",
}

_LEVELS = {"E_": "error", "W_": "warning", "H_": "note"}

# What RFC 3986 allows in a path besides letters, digits and '_.-~'. A ':' is not
# listed: in the first segment of a relative reference it would read as a scheme.
_URI_SAFE = "/!$&'()*+,;=@"


def _absolute_path(name: str) -> Path:
    """name as an absolute path, its links kept: only a '..' after a link resolves
    that link, since dropping both segments would name another file."""
    joined = Path(os.getcwd(), name)
    path = Path(joined.anchor)
    for part in joined.parts[1:]:
        if part != "..":
            path /= part
            continue
        if os.path.islink(path):
            path = Path(os.path.realpath(path))
        path = path.parent
    return path


def _name_bytes(name: str) -> bytes:
    """The bytes of a file name, those that are not UTF-8 included."""
    try:
        return os.fsencode(name)
    except UnicodeEncodeError:  # a lone surrogate that stands for no byte
        return name.encode("utf-8", "surrogatepass")


def _file_uri(name: str) -> str:
    """The URI of a file: relative to the current directory, or a 'file:' URI for a
    file outside of it."""
    path = _absolute_path(name)
    bases = [os.getcwd()]
    # The shell's name for the current directory, which may go through a link.
    shell = os.environ.get("PWD", "")
    if os.path.isabs(shell) and os.path.realpath(shell) == os.path.realpath(bases[0]):
        bases.append(shell)
    for base in bases:
        if path.is_relative_to(base):
            return quote(_name_bytes(path.relative_to(base).as_posix()), safe=_URI_SAFE)
    posix = path.as_posix()
    root = "" if posix.startswith("/") else "/"  # a drive letter has no '/'
    return "file://" + root + quote(_name_bytes(posix), safe=_URI_SAFE + ":")


# A ']' that would end the text of an embedded link, '[text](target)'.
_LINK_CLOSER_RE = re.compile(r"(?<!\\)((?:\\\\)*)\]\(")


def _message_text(message: str) -> str:
    """message as SARIF plain text, which gives '{0}' and '[text](target)' a meaning
    (SARIF 2.1.0, 3.11.5 and 3.11.6): braces are doubled, and a ']' before '(' has a
    backslash, so that Markdown a message quotes is shown and not followed."""
    # A surrogate, from a file name that is not UTF-8, is no valid JSON text.
    text = message.encode("utf-8", "backslashreplace").decode("utf-8")
    return _LINK_CLOSER_RE.sub(r"\1\](", text.replace("{", "{{").replace("}", "}}"))


def _sarif_location(file: object, line: object) -> dict[str, Any] | None:
    """A SARIF location; None without a file, and no region without a line."""
    if not file:
        return None
    physical: dict[str, Any] = {"artifactLocation": {"uri": _file_uri(f"{file}")}}
    if _is_line(line):
        physical["region"] = {"startLine": line}
    return {"physicalLocation": physical}


def sarif_log(findings: Sequence[Mapping[str, Any]], version: str) -> dict[str, Any]:
    """The SARIF log of one run: one result for each finding, in their order.
    version is that of the tool."""
    codes = sorted({f["code"] for f in findings})
    results = []
    for finding in findings:
        code = finding["code"]
        message = finding["message"]
        if "suggestion" in finding:  # check's hint for a mistyped target
            message += f"; did you mean '{finding['suggestion']}'?"
        result: dict[str, Any] = {
            "ruleId": code,
            "ruleIndex": codes.index(code),
            "level": _LEVELS[code[:2]],
            "message": {"text": _message_text(message)},
        }
        location = _sarif_location(finding["file"], finding["line"])
        if location:
            result["locations"] = [location]
        related = [_sarif_location(*place) for place in finding.get("locations", ())]
        if any(related):
            result["relatedLocations"] = [place for place in related if place]
        results.append(result)
    return {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "prosedag",
                        "version": version,
                        "informationUri": "https://github.com/prosedag/prosedag",
                        "rules": [
                            {"id": c, "shortDescription": {"text": RULE_TEXTS[c]}}
                            for c in codes
                        ],
                    }
                },
                "results": results,
            }
        ],
    }
