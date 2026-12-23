"""check --format sarif and lint --format sarif: the findings as SARIF 2.1.0
(S21 [diagnostic-reporting], *SARIF*). The official schema is not in the repo, so
the required fields are checked by hand here."""

from __future__ import annotations

import json
import os
import re
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import unquote_to_bytes

import pytest
from _cli_helpers import (
    ROOT,
    _run_amalgam,
    _run_amalgam_inproc,
    _run_package,
    _run_package_inproc,
)

from prosedag.cli._manifest import VERSION
from prosedag.sarif import RULE_TEXTS, sarif_log

Runner = Callable[..., subprocess.CompletedProcess[str]]

RUNNERS = [
    pytest.param(_run_package_inproc, id="package"),
    pytest.param(_run_amalgam_inproc, id="amalgam"),
]

# Findings of several categories: a cycle, an orphan node, orphan edges, a dangling
# edge, dangling citations, an ambiguous alias and a provenance mismatch.
_WORKSPACE = {
    "a.md": (
        "[-> @claim:gone (supports)]\n"
        "[-> @nothing]\n"
        "\n"
        "**Claim (A) [@X]:** a [-> @claim:b (supports)] [-> @claim:ghost (supports)].\n"
        "\n"
        "**Claim (B):** b [-> @claim:a (supports)].\n"
    ),
    "sub/b.md": (
        "**Claim (C) [@X]:** c [-> @X (supports)] [-> other.md#@claim:a (supports)].\n"
        "\n"
        "**Claim (Alone):** d.\n"
    ),
}


def _write(folder: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def _sarif(run: subprocess.CompletedProcess[str]) -> dict[str, Any]:
    """The one run of a SARIF output, its required fields checked."""
    log = json.loads(run.stdout)
    assert log["version"] == "2.1.0"
    (only,) = log["runs"]
    driver = only["tool"]["driver"]
    assert driver["name"] == "prosedag"
    assert driver["version"] == VERSION
    assert driver["informationUri"] == "https://github.com/prosedag/prosedag"
    ids = [rule["id"] for rule in driver["rules"]]
    assert ids == sorted({result["ruleId"] for result in only["results"]})
    for rule in driver["rules"]:
        assert rule["shortDescription"]["text"]
    for result in only["results"]:
        assert ids[result["ruleIndex"]] == result["ruleId"]
        level = {"E": "error", "W": "warning", "H": "note"}[result["ruleId"][0]]
        assert result["level"] == level
        assert result["message"]["text"]
        assert len(result.get("locations", [])) <= 1
        for location in result.get("locations", []) + result.get("relatedLocations", []):
            physical = location["physicalLocation"]
            assert physical["artifactLocation"]["uri"]
            assert physical.get("region", {"startLine": 1})["startLine"] >= 1
    return only


def _place(location: dict[str, Any]) -> tuple[str, int | None]:
    physical = location["physicalLocation"]
    return (
        physical["artifactLocation"]["uri"],
        physical.get("region", {}).get("startLine"),
    )


def _uris(run: subprocess.CompletedProcess[str]) -> list[str]:
    return [
        _place(location)[0]
        for result in _sarif(run)["results"]
        for location in result.get("locations", []) + result.get("relatedLocations", [])
    ]


@pytest.mark.parametrize("runner", RUNNERS)
def test_check_lists_the_findings_of_check_json(runner: Runner, tmp_path: Path) -> None:
    _write(tmp_path / "ws", _WORKSPACE)
    as_json = runner("ws", "check", "--json", cwd=tmp_path)
    as_sarif = runner("ws", "check", "--format", "sarif", cwd=tmp_path)
    assert as_sarif.returncode == as_json.returncode == 1
    findings = json.loads(as_json.stdout)["findings"]
    assert {f["code"] for f in findings} >= {
        "E_CYCLE",
        "E_ORPHAN_NODE",
        "E_ORPHAN_EDGE",
        "E_TARGET_NOT_FOUND",
        "E_AMBIGUOUS_TARGET",
        "E_FILE_NOT_FOUND",
    }
    results = _sarif(as_sarif)["results"]
    assert [
        (r["ruleId"], r["message"]["text"], _place(r["locations"][0])) for r in results
    ] == [(f["code"], f["message"], (f["file"], f["line"])) for f in findings]
    assert [
        [_place(p) for p in r.get("relatedLocations", [])] for r in results
    ] == [[tuple(p) for p in f.get("locations", [])] for f in findings]
    assert any(r.get("relatedLocations") for r in results)


@pytest.mark.parametrize(
    ("document", "exit_code", "strict"),
    [
        pytest.param("**Claim (A):** a [->@x] [-> @nothing].\n", 0, (), id="warnings"),
        pytest.param(
            "**Claim (A):** a [->@x] [-> @nothing].\n", 1, ("--strict-lint",), id="strict"
        ),
        pytest.param("[-> @nothing]\n", 0, ("--strict-lint",), id="hint-only"),
        pytest.param("**Claim (A):** a.\n", 0, (), id="clean"),
        pytest.param(">" * 100 + " x\n", 1, (), id="error"),
    ],
)
@pytest.mark.parametrize("runner", RUNNERS)
def test_lint_lists_the_findings_of_the_text(
    runner: Runner, document: str, exit_code: int, strict: tuple[str, ...], tmp_path: Path
) -> None:
    _write(tmp_path, {"d.md": document})
    text = runner("d.md", "lint", *strict, cwd=tmp_path)
    as_sarif = runner("d.md", "lint", "--format", "sarif", *strict, cwd=tmp_path)
    assert as_sarif.returncode == text.returncode == exit_code
    lines = re.findall(r"^(.+):(\d+) \[(\w+)\] (?:hint: )?(.+)$", text.stdout, re.MULTILINE)
    assert [
        (*_place(r["locations"][0]), r["ruleId"], r["message"]["text"])
        for r in _sarif(as_sarif)["results"]
    ] == [(file, int(line), code, message) for file, line, code, message in lines]


@pytest.mark.parametrize("runner", RUNNERS)
def test_lint_of_a_missing_file(runner: Runner, tmp_path: Path) -> None:
    run = runner("no.md", "lint", "--format", "sarif", cwd=tmp_path)
    assert run.returncode == 1
    assert [r["ruleId"] for r in _sarif(run)["results"]] == ["E_FILE_NOT_FOUND"]


@pytest.mark.parametrize("strict", ["--strict-qualifiers", "--strict-metadata"])
def test_check_strict_findings(strict: str, tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "d.md": (
                "**Sub-question [Bogus] (Q):** q.\n\n"
                "**Claim (A):** a [-> @sub-question:q (supports)].\n\n"
                "> [meta: bogus] x\n\n"
                "**Claim (Alone):** b.\n"
            ),
            "graph_config.json": '{"metadata": {"Claim": {"due": {"kind": "date"}}}}',
        },
    )
    run = _run_package_inproc("./d.md", "check", "--format", "sarif", strict, cwd=tmp_path)
    assert run.returncode == 1
    # check's own finding names './d.md', the strict one 'd.md': one URI for both.
    assert [_place(r["locations"][0]) for r in _sarif(run)["results"]] == [
        ("d.md", 7),
        ("d.md", 1 if strict == "--strict-qualifiers" else 5),
    ]


@pytest.mark.parametrize("command", ["check", "lint"])
@pytest.mark.parametrize(
    ("name", "uri"),
    [
        ("a b.md", "a%20b.md"),
        ("a#b.md", "a%23b.md"),
        ("100%.md", "100%25.md"),
        ("a?b.md", "a%3Fb.md"),
        ("a:b.md", "a%3Ab.md"),
        ("\u65e5.md", "%E6%97%A5.md"),
        (os.fsdecode(b"\xff.md"), "%FF.md"),
        ("@x.md", "@x.md"),
    ],
    ids=["space", "hash", "percent", "question", "colon", "non-ascii", "non-utf-8", "at"],
)
def test_uri_is_percent_encoded(command: str, name: str, uri: str, tmp_path: Path) -> None:
    try:
        (tmp_path / name).write_text("**Claim (A):** a [->@x].\n", encoding="utf-8")
    except OSError:
        pytest.skip("the file system rejects this name")
    run = _run_package_inproc(".", command, "--format", "sarif", cwd=tmp_path)
    assert set(_uris(run)) == {uri}
    assert os.fsdecode(unquote_to_bytes(uri)) == name


@pytest.mark.parametrize("command", ["check", "lint"])
@pytest.mark.parametrize(
    ("cwd", "document", "uri"),
    [
        (".", "ws", "ws/sub/d.md"),
        (".", "./ws//", "ws/sub/d.md"),
        (".", "ws/sub/../sub/d.md", "ws/sub/d.md"),
        (".", "{tmp}/ws", "ws/sub/d.md"),
        ("ws", ".", "sub/d.md"),
        ("ws/sub", "..", "file://{tmp}/ws/sub/d.md"),
        ("ws/sub", "../sub", "file://{tmp}/ws/sub/d.md"),
        ("other", "../ws", "file://{tmp}/ws/sub/d.md"),
    ],
)
def test_uri_from_each_directory(
    command: str, cwd: str, document: str, uri: str, tmp_path: Path
) -> None:
    """'..' from ws/sub names the folder ws, whose file is under the current directory."""
    _write(tmp_path, {"ws/sub/d.md": "**Claim (A):** a [->@x].\n"})
    (tmp_path / "other").mkdir()
    real = tmp_path.resolve()
    if cwd == "ws/sub" and document.startswith(".."):
        uri = "d.md"
    run = _run_package_inproc(
        document.format(tmp=real), command, "--format", "sarif", cwd=real / cwd
    )
    assert set(_uris(run)) == {uri.format(tmp=real)}


@pytest.mark.parametrize(
    ("document", "uri"),
    [
        # A link keeps the name the user sees.
        ("link/d.md", "link/d.md"),
        # A '..' after a link leaves the link's target, not the folder that holds it.
        ("link/../d.md", "far/d.md"),
    ],
)
def test_uri_through_a_link(document: str, uri: str, tmp_path: Path) -> None:
    _write(tmp_path, {"far/in/d.md": "x [->@x].\n", "far/d.md": "x [->@x].\n"})
    try:
        (tmp_path / "link").symlink_to(tmp_path / "far" / "in", target_is_directory=True)
    except OSError:
        pytest.skip("no symbolic links here")
    run = _run_package_inproc(document, "lint", "--format", "sarif", cwd=tmp_path)
    assert set(_uris(run)) == {uri}


def test_uri_when_the_shell_names_the_directory_through_a_link(tmp_path: Path) -> None:
    _write(tmp_path, {"real/d.md": "x [->@x].\n"})
    link = tmp_path / "link"
    try:
        link.symlink_to(tmp_path / "real", target_is_directory=True)
    except OSError:
        pytest.skip("no symbolic links here")
    run = _run_package_inproc(
        str(link / "d.md"), "lint", "--format", "sarif", cwd=link, env={"PWD": str(link)}
    )
    assert set(_uris(run)) == {"d.md"}


def test_no_line_no_file_and_odd_values() -> None:
    def finding(file: object, line: object, **detail: Any) -> dict[str, Any]:
        return {"code": "E_CYCLE", "message": "m", "file": file, "line": line, **detail}

    log = sarif_log(
        [
            finding("d.md", None),
            finding("d.md", 0),
            finding(None, 3),
            finding(Path("d.md"), 2, locations=[[None, 1], ["d.md", None]]),
            finding(None, None, locations=[[None, None]]),
        ],
        "1",
    )
    results = log["runs"][0]["results"]
    assert [[_place(p) for p in r.get("locations", [])] for r in results] == [
        [("d.md", None)],
        [("d.md", None)],
        [],
        [("d.md", 2)],
        [],
    ]
    assert [[_place(p) for p in r.get("relatedLocations", [])] for r in results] == [
        [],
        [],
        [],
        [("d.md", None)],
        [],
    ]
    assert "locations" not in results[2]
    assert "relatedLocations" not in results[4]


@pytest.mark.parametrize(
    ("message", "text"),
    [
        ("in {0} of {name}", "in {{0}} of {{name}}"),
        ("see [the guide](g.md) or [x](1)", r"see [the guide\](g.md) or [x\](1)"),
        (r"an escaped [a\](b), a real [a\\](b)", r"an escaped [a\](b), a real [a\\\](b)"),
        ("[-> @a (supports)] [@A] (b)", "[-> @a (supports)] [@A] (b)"),
        ("name \udcff.md", "name \\udcff.md"),
    ],
    ids=["braces", "link", "backslashes", "no-link", "surrogate"],
)
def test_message_text_is_plain(message: str, text: str) -> None:
    finding = {"code": "E_CYCLE", "message": message, "file": None, "line": None}
    (result,) = sarif_log([finding], "1")["runs"][0]["results"]
    assert result["message"]["text"] == text


_ODD_PARSER = """\
from pathlib import Path

from prosedag.ir import GraphIR, NodeAttr


def parse(doc_path, config=None):
    attrs = {
        "@claim:a": NodeAttr(
            type="Claim", topic="A", lead_sentence="", line=1,
            source_file=Path(doc_path),
        )
    }
    return GraphIR({"@claim:a"}, [("@claim:a", "@claim:b", 7)], attrs)
"""


@pytest.mark.parametrize("runner", [_run_package, _run_amalgam])
def test_parser_with_odd_values(runner: Runner, tmp_path: Path) -> None:
    _write(tmp_path, {"odd.py": _ODD_PARSER, "d.md": "x\n"})
    env = {"PYTHONPATH": os.pathsep.join([str(tmp_path), str(ROOT)])}
    run = runner(
        "d.md", "--parser", "odd", "check", "--format", "sarif", cwd=tmp_path, env=env
    )
    assert (run.returncode, run.stderr) == (1, "")
    (result,) = _sarif(run)["results"]
    assert result["ruleId"] == "E_TARGET_NOT_FOUND"
    assert "locations" not in result


@pytest.mark.parametrize(
    ("files", "code", "place", "related"),
    [
        pytest.param(
            {"a.md": "**Claim (A):** a.\n", "b.md": "x\n\n**Claim (A):** b.\n"},
            "E_DUPLICATE_NODE_ID",
            ("ws/b.md", 3),
            [("ws/a.md", 1)],
            id="duplicate",
        ),
        pytest.param(
            {"a.md": "**Claim (A):** a.\n\n**Claim (B) [@claim:a]:** b.\n"},
            "E_DUPLICATE_NODE_ID",
            ("ws/a.md", 3),
            [("ws/a.md", 1)],
            id="alias",
        ),
        pytest.param(
            {"a.md": "x\n\n" + ">" * 100 + " y\n"},
            "E_NESTING_LIMIT",
            ("ws/a.md", 3),
            [],
            id="nesting",
        ),
    ],
)
@pytest.mark.parametrize("runner", RUNNERS)
def test_fatal_error_is_a_result(
    runner: Runner,
    files: dict[str, str],
    code: str,
    place: tuple[str, int],
    related: list[tuple[str, int]],
    tmp_path: Path,
) -> None:
    _write(tmp_path / "ws", files)
    text = runner("ws", "check", cwd=tmp_path)
    run = runner("ws", "check", "--format", "sarif", cwd=tmp_path)
    assert run.returncode == text.returncode == 1
    assert run.stderr == text.stderr
    assert text.stdout == ""
    (result,) = _sarif(run)["results"]
    assert result["ruleId"] == code
    assert _place(result["locations"][0]) == place
    assert [_place(p) for p in result.get("relatedLocations", [])] == related
    # Only check's SARIF output has it.
    for args in (("check", "--json"), ("edges",)):
        assert runner("ws", *args, cwd=tmp_path).stdout == ""


def test_fatal_error_of_a_parser_that_uses_the_package(tmp_path: Path) -> None:
    # The standalone script has its own copy of the class the module raises.
    _write(
        tmp_path,
        {
            "own.py": "from prosedag.parsers.markdown_parser import parse as parse\n",
            "d.md": "**Claim (A):** a.\n\n**Claim (A):** b.\n",
        },
    )
    env = {"PYTHONPATH": os.pathsep.join([str(tmp_path), str(ROOT)])}
    run = _run_amalgam(
        "d.md", "--parser", "own", "check", "--format", "sarif", cwd=tmp_path, env=env
    )
    assert run.returncode == 1
    (result,) = _sarif(run)["results"]
    assert (result["ruleId"], _place(result["locations"][0])) == (
        "E_DUPLICATE_NODE_ID", ("d.md", 3),
    )


@pytest.mark.parametrize(
    "args",
    [
        ("no.md", "check", "--format", "sarif"),
        ("d.md", "--config", "no.json", "check", "--format", "sarif"),
        ("empty", "check", "--format", "sarif"),
    ],
    ids=["no-file", "no-config", "no-markdown"],
)
def test_other_errors_go_to_stderr_alone(args: tuple[str, ...], tmp_path: Path) -> None:
    (tmp_path / "empty").mkdir()
    _write(tmp_path, {"d.md": "x\n"})
    run = _run_package_inproc(*args, cwd=tmp_path)
    assert (run.returncode, run.stdout) == (1, "")
    assert run.stderr


@pytest.mark.parametrize(
    ("args", "exit_code"),
    [
        (("check", "--json", "--format", "sarif"), 2),
        (("check", "--json", "--format", "text"), 2),
        (("check", "--format", "xml"), 2),
        (("lint", "--format", "json"), 2),
        (("check", "--json", "--format", "json"), 0),
        (("check", "--format", "json"), 0),
        (("check", "--format", "text"), 0),
    ],
)
def test_format_usage(args: tuple[str, ...], exit_code: int, tmp_path: Path) -> None:
    _write(tmp_path, {"d.md": "**Claim (A):** a.\n\n**Claim (B):** b [-> @claim:a (supports)].\n"})
    run = _run_package_inproc("d.md", *args, cwd=tmp_path)
    assert run.returncode == exit_code
    if exit_code == 0:
        same = ("--json",) if "json" in " ".join(args) else ()
        assert run.stdout == _run_package_inproc("d.md", "check", *same, cwd=tmp_path).stdout


@pytest.mark.parametrize("command", ["check", "lint"])
def test_output_is_seed_independent(command: str, tmp_path: Path) -> None:
    _write(tmp_path / "ws", _WORKSPACE)
    outputs = {
        _run_package(
            "ws", command, "--format", "sarif", cwd=tmp_path, env={"PYTHONHASHSEED": seed}
        ).stdout
        for seed in ("0", "1", "2", "3")
    }
    assert len(outputs) == 1
    assert str(tmp_path) not in outputs.pop()


def test_rule_texts_are_the_codes_of_the_specification() -> None:
    spec = (ROOT / "docs" / "specification.md").read_text(encoding="utf-8")
    emitted = set(re.findall(r"^\| `([EWH]_\w+)` \| emitted", spec, re.MULTILINE))
    assert set(RULE_TEXTS) == emitted
