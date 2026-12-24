"""CLI command semantics, JSON/text output formats, error escaping, plugins, cycles, metadata, and hints."""

from __future__ import annotations

import contextlib
import importlib
import importlib.metadata
import io
import json
import os
import random
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from _cli_helpers import (
    _EMPTY_AUDIT,
    _FF,
    DEMO,
    INVALID_GRAPH,
    ROOT,
    _empty_parser_run,
    _one_error_line,
    _query_module,
    _run_amalgam,
    _run_amalgam_inproc,
    _run_bytes_inproc,
    _run_package,
    _run_package_inproc,
)

from prosedag.cli._manifest import COMMANDS, VERSION
from prosedag.cli.query import main
from prosedag.engine import build
from prosedag.ir import (
    DuplicateNodeError,
    GraphIR,
    NodeAttr,
    bind_targets,
    build_resolver,
    merge,
    validate_workspace,
)
from prosedag.parsers.markdown_parser import parse


def test_check_json_output() -> None:
    sys.argv = ["prosedag", str(DEMO), "check", "--json"]
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        main()
    result = json.loads(buf.getvalue())
    assert result["files"] == 1
    assert result["nodes"] == 15
    assert result["cycles"] is None
    assert result["orphans"] == []
    assert result["dangling_edges"] == []


def test_schema_full() -> None:
    sys.argv = ["prosedag", "--schema"]
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        with pytest.raises(SystemExit) as exc:
            main()
    assert exc.value.code == 0
    data = json.loads(buf.getvalue())
    names = [c["name"] for c in data["commands"]]
    assert "check" in names
    assert "ancestors" in names
    assert "export" in names


def test_schema_single_command() -> None:
    sys.argv = ["prosedag", "--schema", "check"]
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        with pytest.raises(SystemExit) as exc:
            main()
    assert exc.value.code == 0
    data = json.loads(buf.getvalue())
    assert data["name"] == "check"
    assert "--json" in data["flags"]


@pytest.mark.parametrize("runner", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
@pytest.mark.parametrize(("word", "shown"), [("chek", "chek"), ("a\nb", "a&#10;b")])
def test_schema_with_an_unknown_command_name_is_a_usage_error(
    runner: Callable[..., subprocess.CompletedProcess[str]], word: str, shown: str
) -> None:
    """Regression: a word after --schema that names no command is one usage-error line
    and exit 2, not the whole manifest and exit 0."""
    result = runner("--schema", word)
    assert result.returncode == 2
    assert result.stdout == ""
    names = ", ".join(c["name"] for c in COMMANDS)
    assert result.stderr == (
        f"prosedag: error: --schema takes a command name, not '{shown}' (one of: {names})\n"
    )


@pytest.mark.parametrize("runner", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_version_needs_no_document(
    runner: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """--version prints one line and exits 0 with no document, and before a missing one;
    --schema wins over it, and after the command it is a usage error like any global flag."""
    for args in (("--version",), ("--version", "nosuch.md", "check")):
        result = runner(*args, cwd=tmp_path)
        assert (result.returncode, result.stdout, result.stderr) == (0, f"prosedag {VERSION}\n", ""), args
    result = runner("--schema", "--version", cwd=tmp_path)
    assert (result.returncode, result.stderr) == (0, "")
    assert "--version" in json.loads(result.stdout)["global_flags"]
    assert runner("nosuch.md", "check", "--version", cwd=tmp_path).returncode == 2


@pytest.mark.parametrize("runner", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_schema_with_a_command_name_anywhere_prints_its_entry(
    runner: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    """A command name before or after --schema still prints that command's entry; a
    flag after --schema, with no command name, still prints the whole manifest."""
    for args, name in (
        (("--schema", "check"), "check"),
        (("doc.md", "check", "--schema"), "check"),
        (("--schema", "doc.md", "check"), "check"),
        (("doc.md", "ancestors", "--schema", "@claim:a"), "ancestors"),
    ):
        result = runner(*args)
        assert (result.returncode, result.stderr) == (0, ""), args
        assert json.loads(result.stdout)["name"] == name, args
    result = runner("--schema", "--json")
    assert (result.returncode, result.stderr) == (0, "")
    assert "commands" in json.loads(result.stdout)


@pytest.mark.parametrize("runner", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_workspace_under_excluded_dir_name_is_searched(
    tmp_path: Path, runner: Callable[..., subprocess.CompletedProcess[str]]
) -> None:
    """Medium / low: only the parts below the workspace root are excluded."""
    ws = tmp_path / "node_modules" / "ws"
    (ws / "build").mkdir(parents=True)
    (ws / "a.md").write_text("# A\n\n**Claim (A):** a.\n", encoding="utf-8")
    (ws / "build" / "b.md").write_text("# B\n\n**Claim (B):** b.\n", encoding="utf-8")
    result = runner(str(ws), "check")
    assert "No .md files found" not in result.stderr, result.stderr
    assert result.stdout.startswith("=== Audit (1 nodes"), result.stdout


@pytest.mark.parametrize("command", [["lint"], ["lint", "--strict-lint"]], ids=" ".join)
def test_lint_missing_file_reports_e_file_not_found(
    command: list[str], tmp_path: Path
) -> None:
    """An E_FILE_NOT_FOUND line and exit 1, both runners."""
    missing = tmp_path / "nope.md"
    for result in (
        _run_package_inproc(str(missing), *command),
        _run_amalgam_inproc(str(missing), *command),
    ):
        assert result.returncode == 1, result.stdout + result.stderr
        assert result.stdout == f"{missing}:1 [E_FILE_NOT_FOUND] File not found: {missing}\n"
        assert result.stderr == ""


@pytest.mark.parametrize("parser", ["json", "tests.harness"])
def test_lint_with_non_default_parser_exits_1(parser: str, tmp_path: Path) -> None:
    """`lint` checks the default grammar only, so --parser is an error."""
    doc = tmp_path / "a.md"
    doc.write_text("# A\n\n**Claim (A):** a.\n", encoding="utf-8")
    for result in (
        _run_package_inproc(str(doc), "--parser", parser, "lint"),
        _run_amalgam_inproc(str(doc), "--parser", parser, "lint"),
    ):
        assert result.returncode == 1, result.stdout + result.stderr
        assert result.stdout == ""
        assert result.stderr.startswith(
            f"Error: lint checks the default grammar only; --parser '{parser}' "
        ), result.stderr
    default = ["--parser", "prosedag.parsers.markdown_parser", "lint"]
    for result in (_run_package_inproc(str(doc), *default), _run_amalgam_inproc(str(doc), *default)):
        assert (result.returncode, result.stdout) == (0, "0 warnings.\n")


@pytest.mark.parametrize(
    ("failure", "message"),
    [
        (
            "metadata",
            "Export error: cannot read formatter entry points: "
            "RuntimeError: broken entry-point metadata\n",
        ),
        (
            "load",
            "Export error: cannot load formatter plugin 'boom': ModuleNotFoundError: "
            "No module named 'no_such_module_p2_37'\n",
        ),
    ],
)
@pytest.mark.parametrize("runner", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_export_broken_formatter_plugin_is_a_cli_error(
    runner: Callable[..., subprocess.CompletedProcess[str]],
    failure: str,
    message: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Broken entry-point metadata or plugin is an export error, not a traceback."""
    doc = tmp_path / "a.md"
    doc.write_text("# A\n\n**Claim (A):** a.\n", encoding="utf-8")

    def entry_points(**kw: Any) -> list[importlib.metadata.EntryPoint]:
        if failure == "metadata":
            raise RuntimeError("broken entry-point metadata")
        return [
            importlib.metadata.EntryPoint(
                "boom", "no_such_module_p2_37:fmt", "prosedag.formatters"
            )
        ]

    monkeypatch.setattr(importlib.metadata, "entry_points", entry_points)
    result = runner(str(doc), "export", "--format", "boom", cwd=tmp_path)
    assert result.returncode == 1, result.stdout + result.stderr
    assert result.stdout == ""
    assert result.stderr == message


@pytest.mark.parametrize(
    ("export_format", "message"),
    [
        (
            "no_such_module_p3_1:fmt",
            "Export error: cannot load formatter 'no_such_module_p3_1:fmt': "
            "ModuleNotFoundError: No module named 'no_such_module_p3_1'\n",
        ),
        (
            "json:no_such_fn_p3_1",
            "Export error: cannot load formatter 'json:no_such_fn_p3_1': AttributeError: ",
        ),
    ],
)
def test_export_bad_module_path_is_a_cli_error(
    export_format: str, message: str, tmp_path: Path
) -> None:
    """A 'pkg.module:fn' format that does not import or names no function is
    an export error (exit 1), not a traceback, in both runners."""
    doc = tmp_path / "a.md"
    doc.write_text("# A\n\n**Claim (A):** a.\n", encoding="utf-8")
    for result in (
        _run_package_inproc(str(doc), "export", "--format", export_format),
        _run_amalgam_inproc(str(doc), "export", "--format", export_format),
    ):
        assert result.returncode == 1, result.stdout + result.stderr
        assert result.stdout == ""
        assert result.stderr.startswith(message), result.stderr
        assert "Traceback" not in result.stderr


_FORMATTER_MODULE = (
    "notcallable = 5\n\n"
    "def boom(ir, **kw):\n    raise ValueError('mine')\n\n"
    "def kerr(ir, **kw):\n    raise KeyError('k')\n"
)


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
@pytest.mark.parametrize(
    ("export_format", "message"),
    [
        ("fmtmod_p4_4:notcallable", "is not callable: int"),
        ("fmtmod_p4_4:boom", "failed: ValueError: mine"),
        ("fmtmod_p4_4:kerr", "failed: KeyError: 'k'"),
    ],
)
def test_export_formatter_failure_is_a_cli_error(
    run: Callable[..., subprocess.CompletedProcess[str]],
    export_format: str,
    message: str,
    tmp_path: Path,
) -> None:
    """A non-callable formatter, or any exception a non-built-in formatter
    raises, is 'Export error' naming the format (exit 1), not a traceback."""
    (tmp_path / "fmtmod_p4_4.py").write_text(_FORMATTER_MODULE, encoding="utf-8")
    doc = tmp_path / "a.md"
    doc.write_text("# A\n\n**Claim (A):** a.\n", encoding="utf-8")
    env = {"PYTHONPATH": os.pathsep.join([str(ROOT), str(tmp_path)])}
    result = run(str(doc), "export", "--format", export_format, cwd=tmp_path, env=env)
    assert result.returncode == 1, result.stdout + result.stderr
    assert result.stdout == ""
    assert result.stderr == f"Export error: formatter '{export_format}' {message}\n"


def test_builtin_formatter_exception_is_not_an_export_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A built-in formatter's exception is an internal bug (R6 [error-handling]), not caught."""
    from prosedag import formatters

    def broken(ir: GraphIR, **kw: Any) -> str:
        raise ValueError("internal bug")

    monkeypatch.setitem(formatters._BUILTINS, "json", broken)
    doc = tmp_path / "a.md"
    doc.write_text("# A\n\n**Claim (A):** a.\n", encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["prosedag", str(doc), "export", "--format", "json"])
    with pytest.raises(ValueError, match="internal bug"):
        main()


@pytest.mark.parametrize(
    "export_format",
    [
        "mermaid",
        "prosedag.formatters.mermaid:format_mermaid",
        "prosedag.formatters:format_mermaid",
        "json",
        "prosedag.formatters:_format_json",
    ],
)
def test_builtin_formatter_by_module_path_is_not_an_export_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, export_format: str
) -> None:
    """A built-in is known by the callable get_formatter returns, so its
    exception propagates (R6 [error-handling]) also when a module path reaches it."""
    from prosedag.formatters import mermaid

    def broken(*args: Any, **kw: Any) -> str:
        raise RuntimeError("internal bug")

    monkeypatch.setattr(mermaid, "_sanitize_id", broken)
    monkeypatch.setattr(GraphIR, "to_json", broken)
    doc = tmp_path / "a.md"
    doc.write_text("# A\n\n**Claim (A):** a.\n", encoding="utf-8")
    monkeypatch.setattr(
        sys, "argv", ["prosedag", str(doc), "export", "--format", export_format]
    )
    with pytest.raises(RuntimeError, match="internal bug"):
        main()


@pytest.mark.parametrize("layout", ["in-file", "cross-file"])
def test_duplicate_node_id_exits_1(layout: str, tmp_path: Path) -> None:
    """Regression (D1): duplicate canonical IDs are fatal in both runners."""
    if layout == "in-file":
        (tmp_path / "doc.md").write_text(
            (ROOT / "tests" / "fixtures" / "duplicate_slug_ids.md").read_text(
                encoding="utf-8"
            ),
            encoding="utf-8",
        )
        target = "doc.md"
    else:
        (tmp_path / "a.md").write_text(
            "# A\n\n**Claim (same):** one.\n", encoding="utf-8"
        )
        (tmp_path / "b.md").write_text(
            "# B\n\n**Claim (same):** two.\n", encoding="utf-8"
        )
        target = "."
    for result in (
        _run_package_inproc(target, "check", cwd=tmp_path),
        _run_amalgam_inproc(target, "check", cwd=tmp_path),
    ):
        assert result.returncode == 1, result.stdout + result.stderr
        assert result.stdout == ""
        assert result.stderr.startswith(
            "E_DUPLICATE_NODE_ID: Colliding ID '@claim:same'"
        ), result.stderr
        assert "Traceback" not in result.stderr


_ALIAS_COLLISION_LAYOUTS: dict[str, tuple[dict[str, str], str, list[str]]] = {
    # name -> (files, colliding ID, sites "file:line" naming both nodes)
    "in-file": (
        {
            "doc.md": "# Doc\n\n"
            "**Claim (A):** A depends on B. [-> @claim:b (depends_on)]\n\n"
            "**Claim (B):** B depends on A. [-> @claim:a (depends_on)]\n\n"
            "**Claim (C) [@claim:a]:** C.\n"
        },
        "@claim:a",
        ["'A' (doc.md:3)", "'C' (doc.md:7)"],
    ),
    "cross-file": (
        {
            "a.md": "# A\n\n## **Claim (Old name):** old.\n\n"
            "**Claim (Child):** a child under old.\n",
            "b.md": "# B\n\n**Claim (New name) [@claim:old-name]:** new. "
            "[-> @claim:child (supports)]\n",
        },
        "@claim:old-name",
        ["'Old name' (a.md:3)", "'New name' (b.md:3)"],
    ),
}


@pytest.mark.parametrize("layout", list(_ALIAS_COLLISION_LAYOUTS))
def test_alias_equal_to_canonical_id_exits_1(layout: str, tmp_path: Path) -> None:
    """Regression (alias-canonical-collision): an alias naming another node's canonical ID is fatal."""
    files, nid, sites = _ALIAS_COLLISION_LAYOUTS[layout]
    for name, text in files.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    target = "doc.md" if layout == "in-file" else "."
    for result in (
        _run_package_inproc(target, "check", cwd=tmp_path),
        _run_amalgam_inproc(target, "check", cwd=tmp_path),
    ):
        assert result.returncode == 1, result.stdout + result.stderr
        assert result.stdout == ""
        assert result.stderr.startswith(
            f"E_DUPLICATE_NODE_ID: Colliding ID '{nid}'"
        ), result.stderr
        for site in sites:
            assert site in result.stderr.replace("./", ""), result.stderr
        assert "Traceback" not in result.stderr


def test_canonical_form_alias_resolves(tmp_path: Path) -> None:
    """alias-canonical-collision: an alias in canonical form is valid while no node owns that ID (S3 [alias-resolution])."""
    (tmp_path / "a.md").write_text(
        "# A\n\n**Sub-question (Truncation) [@oq:legacy-truncated-slug]:** q.\n",
        encoding="utf-8",
    )
    (tmp_path / "b.md").write_text(
        "# B\n\n**Claim (Answer):** a. [-> @oq:legacy-truncated-slug (supports)]\n",
        encoding="utf-8",
    )
    for result in (
        _run_package_inproc(".", "edges", cwd=tmp_path),
        _run_amalgam_inproc(".", "edges", cwd=tmp_path),
    ):
        assert result.returncode == 0, result.stdout + result.stderr
        assert "@claim:answer" in result.stdout
        assert "@sub-question:truncation" in result.stdout
        assert "legacy-truncated-slug" not in result.stdout
    for result in (
        _run_package_inproc(".", "check", cwd=tmp_path),
        _run_amalgam_inproc(".", "check", cwd=tmp_path),
    ):
        assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(
    "citation",
    ["Root [-> @claim:b (supports)].", "> [edge: supports] -> @claim:b"],
    ids=["typed-citation", "edge-block"],
)
def test_alias_spelled_as_a_root_label_does_not_take_root_citations(
    citation: str, tmp_path: Path
) -> None:
    """The label of a root-level source is no alias (S16 [path-provenance]), also in a
    path that starts with '@', holds '#@' or starts with a space and then '@': check
    reports what it reports for any other file name."""
    text = f"{citation}\n\n**Claim (B):** b.\n\n**Claim (A) [@d.md:root]:** a.\n"
    labels = {
        "@d.md": "./@d.md:root",
        "a#@d.md": "a#@d.md:root",
        " @d.md": "./ @d.md:root",
        "plain.md": "plain.md:root",
    }
    for name in labels:
        (tmp_path / name).write_text(text, encoding="utf-8")
    for runner in (_run_package_inproc, _run_amalgam_inproc):
        for name, label in labels.items():
            result = runner(name, "check", "--json", cwd=tmp_path)
            assert result.returncode == 1, result.stdout + result.stderr
            report = json.loads(result.stdout)
            assert [f["code"] for f in report["findings"]] == ["E_ORPHAN_NODE", "E_ORPHAN_EDGE"]
            assert report["orphans"] == ["@claim:a"]
            assert report["orphan_edges"] == [[label, "@claim:b", "supports"]]


@pytest.mark.parametrize(
    ("name", "files"),
    [("@d.md", ["0.md", "./@d.md"]), (" @d.md", ["./ @d.md", "0.md"])],
    ids=["at", "space-at"],
)
def test_refs_json_orders_a_root_site_of_an_at_file_by_its_file_name(
    name: str, files: list[str], tmp_path: Path
) -> None:
    """The './' of a root label does not change where its file sorts."""
    (tmp_path / name).write_text("See [-> @claim:b].\n\n**Claim (B):** b.\n", encoding="utf-8")
    (tmp_path / "0.md").write_text("**Claim (C):** c, see [-> @claim:b].\n", encoding="utf-8")
    for runner in (_run_package_inproc, _run_amalgam_inproc):
        result = runner(".", "refs", "--json", cwd=tmp_path)
        assert result.returncode == 0, result.stderr
        assert [c["file"] for c in json.loads(result.stdout)["citations"]] == files


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
@pytest.mark.parametrize(
    "body",
    [
        "> x [-> other.md#@claim:x (supports)]\n> [edge: supports] -> @claim:x\n",
        "> [edge: supports] -> @claim:x\n> x [-> other.md#@claim:x (supports)]\n",
        "x [-> @claim:x (supports)] [-> other.md#@claim:x (supports)] [-> @claim:x (supports)]\n",
    ],
    ids=["inline-first", "f6-first", "repeated"],
)
def test_dangling_edge_gives_one_finding_per_code(
    run: Callable[..., subprocess.CompletedProcess[str]], body: str, tmp_path: Path
) -> None:
    """Regression (conformance-triage-5): one dangling edge written with and
    without a missing file part is one dangling_edges entry and one finding per code,
    whatever the order of its copies; a repeated copy adds nothing."""
    doc = tmp_path / "d.md"
    doc.write_text("**Claim (A):** t.\n\n" + body, encoding="utf-8")
    report = json.loads(run(str(doc), "check", "--json").stdout)
    codes = sorted(f["code"] for f in report["findings"] if f["category"] == "dangling_edges")
    assert codes == ["E_FILE_NOT_FOUND", "E_TARGET_NOT_FOUND"]
    assert len(report["dangling_edges"]) == 1


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_check_root_sources_with_hash_are_two_orphan_edges(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """Regression: root sources that differ before the first '#' are two edges."""
    for d in ("a#y#z", "b#y#z"):
        (tmp_path / d).mkdir()
        (tmp_path / d / "d.md").write_text("Intro [-> @claim:x (supports)].\n", encoding="utf-8")
    (tmp_path / "x.md").write_text(
        "**Claim (X):** x.\n\n**Claim (S):** s. [-> f.md#@claim:gone (supports)] "
        "[-> @claim:gone (supports)]\n",
        encoding="utf-8",
    )
    report = json.loads(run(str(tmp_path), "check", "--json").stdout)
    sources = [f"{tmp_path / d / 'd.md'}:root" for d in ("a#y#z", "b#y#z")]
    assert [e[0] for e in report["orphan_edges"]] == sources
    assert [f["source"] for f in report["findings"] if f["code"] == "E_ORPHAN_EDGE"] == sources
    assert report["dangling_edges"] == [["@claim:s", "f.md#@claim:gone", "supports"]]


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_check_locates_the_same_orphan_edge_in_each_file(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """One orphan edge in two files is two findings, each at its own file and line
    (S15 [data-model], S22 [finding-units])."""
    (tmp_path / "ws").mkdir()
    (tmp_path / "ws" / "a.md").write_text("Intro.\n\n[-> @claim:e (supports)]\n", encoding="utf-8")
    (tmp_path / "ws" / "b.md").write_text("> [edge: supports] -> @claim:e\n", encoding="utf-8")
    (tmp_path / "ws" / "c.md").write_text("**Claim (E):** e.\n", encoding="utf-8")
    report = json.loads(run("ws", "check", "--json", cwd=tmp_path).stdout)
    assert [(f["code"], f["file"], f["line"]) for f in report["findings"]] == [
        ("E_ORPHAN_EDGE", "ws/a.md", 3),
        ("E_ORPHAN_EDGE", "ws/b.md", 1),
    ]


def test_default_grammar_hash_only_in_root_source(tmp_path: Path) -> None:
    """Regression: docs/extension_guide.md on '#' in default-grammar IDs.

    Node IDs and aliases never contain '#'; the root source '<path>:root' does
    when the document path has one.
    """
    doc = tmp_path / "x#y" / "t.md"
    doc.parent.mkdir()
    doc.write_text(
        "# Doc\n\nIntro [-> @claim:a (supports)].\n\n**Claim (A) [@A-1]:** a.\n",
        encoding="utf-8",
    )
    ir = parse(str(doc))
    names = set(ir.nodes) | {a for attr in ir.attrs.values() for a in attr.aliases}
    assert names == {"@claim:a", "@A-1"}
    assert [u for u, _, _ in ir.edges] == [f"{doc}:root"]
    guide = (ROOT / "docs" / "extension_guide.md").read_text(encoding="utf-8")
    assert "The default Markdown grammar's IDs never contain `#`." not in guide
    assert "`<path>:root`" in guide


_HASH_SOURCE_WORKSPACES = {
    "qualified": {
        "x/a{h}b.md": (
            "See [-> @claim:a (supports)] and [-> c.md#@claim:c (refutes)].\n\n"
            "**Claim (A):** a [-> x/c.md#@claim:c (refines)].\n"
        ),
        "x/c.md": "**Claim (C):** c.\n",
    },
    "f6-root": {
        "x/a{h}b.md": "> [edge: supports] -> y.md#@claim:c\n\n**Claim (A):** a.\n",
        "y.md": "**Claim (C):** c.\n",
    },
    "f6-provenance": {
        "x/a{h}b.md": "> [edge: supports] -> z.md#@claim:c\n\n**Claim (A):** a.\n",
        "y.md": "**Claim (C):** c.\n",
    },
    "two-roots": {
        "a{h}y/d.md": "Intro [-> @claim:x (supports)].\n",
        "b{h}y/d.md": "Intro [-> @claim:x (supports)].\n",
        "x.md": "**Claim (X):** x.\n",
    },
}


_HASH_SOURCE_COMMANDS = [
    ["edges"],
    ["chain"],
    ["ancestors", "@claim:c"],
    ["ancestors", "@claim:x"],
    ["export"],
    ["export", "--format", "json"],
    ["check"],
    ["check", "--json"],
    ["refs"],
    ["lint"],
    ["cycles"],
    ["search", "claim c", "--json"],
]


@pytest.mark.parametrize("workspace", list(_HASH_SOURCE_WORKSPACES))
@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_root_source_with_hash_keeps_its_written_form(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path, workspace: str
) -> None:
    """Regression: binding never cuts the '<file>:root' source of a file whose path
    holds '#' at that '#'; every command shows what its twin, with '+' in place of '#',
    shows."""
    outputs = {}
    for h in ("#", "+"):
        root = tmp_path / ("hash" if h == "#" else "plus")
        for name, text in _HASH_SOURCE_WORKSPACES[workspace].items():
            path = root / "ws" / name.format(h=h)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        outputs[h] = [
            (proc.returncode, proc.stdout, proc.stderr)
            for proc in (run("ws", *command, cwd=root) for command in _HASH_SOURCE_COMMANDS)
        ]
    twin = [(code, out.replace("+", "#"), err) for code, out, err in outputs["+"]]
    assert outputs["#"] == twin
    edges = outputs["#"][0][1]
    assert "b.md:root" not in edges.replace("a#b.md:root", "")
    assert "y/d.md:root" not in edges.replace("a#y/d.md:root", "").replace("b#y/d.md:root", "")
    if workspace == "f6-provenance":
        assert "edge:ws/x/a#b.md:root" in outputs["#"][7][1]


_SOURCE_PARSER = '''\
from types import SimpleNamespace

from prosedag.ir import NodeAttr

def parse(doc_path, config=None):
    return SimpleNamespace(
        nodes={"@claim:a", "@claim:b"},
        edges=[
            ("f.md#@claim:zz", "@claim:a", "supports"),
            ("g.md#@claim:b", "@claim:a", "supports"),
            ("@B", "@claim:a", "refutes"),
            ("x#y#z.md:root", "@claim:a", "supports"),
            ("u#v.md:root", "@claim:a", "supports"),
            ("@claim:a", "h.md#@B", "supports"),
        ],
        attrs={"@claim:b": NodeAttr(aliases=["@B"])},
        refs={},
        cross_edges=[],
    )
'''


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_plugin_edge_source_binds_only_to_a_declared_node(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """Regression: a plugin parser's source binds when it names a declared node (whole,
    qualified or an alias); any other keeps its written form; its targets bind as
    before."""
    (tmp_path / "srcparser.py").write_text(_SOURCE_PARSER, encoding="utf-8")
    (tmp_path / "a.md").write_text("x\n", encoding="utf-8")
    env = {"PYTHONPATH": os.pathsep.join([str(tmp_path), str(ROOT)])}
    proc = run("a.md", "--parser", "srcparser", "export", "--format", "json", cwd=tmp_path, env=env)
    assert proc.returncode == 0, proc.stderr
    edges = [(e[0], e[1]) for e in json.loads(proc.stdout)["edges"]]
    assert edges == [
        ("f.md#@claim:zz", "@claim:a"),
        ("@claim:b", "@claim:a"),
        ("@claim:b", "@claim:a"),
        ("x#y#z.md:root", "@claim:a"),
        ("u#v.md:root", "@claim:a"),
        ("@claim:a", "@claim:b"),
    ]
    proc = run("a.md", "--parser", "srcparser", "edges", cwd=tmp_path, env=env)
    sources = [line.split()[0] for line in proc.stdout.splitlines()[2:]]
    assert sources == [
        "f.md#@claim:zz", "@claim:b", "@claim:b", "x#y#z.md:root", "u#v.md:root", "@claim:a"
    ]


def test_bind_targets_keeps_an_undeclared_source_whole() -> None:
    """Regression: bind_targets binds a source only when it names a declared node, and
    stays a fixed point."""
    ir = GraphIR(
        nodes={"@claim:a", "@claim:b"},
        edges=[
            ("f.md#@claim:zz", "@claim:a", "r"),
            (" g.md#@claim:b", "@claim:a", "r"),
            ("@B", "@claim:a", "s"),
            ("f.md#@B", "@claim:a", "r"),
            ("u#v.md:root", "@claim:a", "r"),
            ("a#y/d.md:root", "@claim:a", "r"),
            ("b#y/d.md:root", "@claim:a", "r"),
            ("@claim:a", "h.md#@B", "r"),
        ],
        attrs={"@claim:b": NodeAttr(aliases=["@B"], source_file="b.md")},
        cross_edges=[("u#v.md:root ", "@claim:a", "r")],
    )
    once = bind_targets(ir)
    assert once.edges == [
        ("f.md#@claim:zz", "@claim:a", "r"),
        ("@claim:b", "@claim:a", "r"),
        ("@claim:b", "@claim:a", "s"),
        ("f.md#@B", "@claim:a", "r"),
        ("u#v.md:root", "@claim:a", "r"),
        ("a#y/d.md:root", "@claim:a", "r"),
        ("b#y/d.md:root", "@claim:a", "r"),
        ("@claim:a", "@claim:b", "r"),
    ]
    assert once.cross_edges == [("u#v.md:root", "@claim:a", "r")]
    twice = bind_targets(once)
    assert (twice.edges, twice.cross_edges) == (once.edges, once.cross_edges)


_ONE_SOURCE_PARSER = '''\
from prosedag.ir import GraphIR, NodeAttr

def parse(doc_path, config=None):
    attrs = {
        "@claim:a": NodeAttr(source_file=doc_path),
        "@claim:b": NodeAttr(aliases=["@B"], source_file=doc_path),
    }
    edges = [(SOURCE, "z.md#@claim:a", "supports")]
    return GraphIR(set(attrs), edges, attrs, {}, [])
'''


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
@pytest.mark.parametrize(
    ("source", "bound"),
    [("f.md#@claim:b", True), ("@B", True), ("f.md#@B", False)],
    ids=["qualified-id", "alias", "qualified-alias"],
)
def test_plugin_source_is_cut_at_a_file_part_only_before_a_node_id(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path, source: str, bound: bool
) -> None:
    """A source binds whole (ID or alias) or as 'file.md#' and a node ID. check's
    orphan findings and the source its provenance line names agree."""
    (tmp_path / "onesource.py").write_text(
        f"SOURCE = {source!r}\n{_ONE_SOURCE_PARSER}", encoding="utf-8"
    )
    (tmp_path / "a.md").write_text("x\n", encoding="utf-8")
    env = {"PYTHONPATH": os.pathsep.join([str(tmp_path), str(ROOT)])}
    proc = run("a.md", "--parser", "onesource", "check", "--json", cwd=tmp_path, env=env)
    assert proc.returncode == 1, proc.stderr
    report = json.loads(proc.stdout)
    codes = [f["code"] for f in report["findings"]]
    name = "@claim:b" if bound else source
    assert report["provenance_mismatches"][0][3] == f"edge:{name}"
    if bound:
        assert codes == ["E_FILE_NOT_FOUND"]
    else:
        assert codes == ["E_ORPHAN_NODE", "E_ORPHAN_EDGE", "E_FILE_NOT_FOUND"]
        assert report["orphans"] == ["@claim:b"]
        assert report["orphan_edges"] == [[source, "@claim:a", "supports"]]


_HASH_PARSER = '''\
from types import SimpleNamespace

def parse(doc_path, config=None):
    return SimpleNamespace(
        nodes={"spec#intro", "spec#design"},
        edges=[("spec#intro", "spec#design", "supports"), ("spec#design", "spec#intro", "supports")],
        attrs={},
        refs={},
        cross_edges=[],
    )
'''


def _duck_ir(**fields: Any) -> Any:
    """A third-party IR object with no cross_edges field (cross-edges-ir: optional)."""
    from types import SimpleNamespace

    return SimpleNamespace(**{"attrs": {}, "refs": {}, **fields})


def test_ir_without_cross_edges_works_in_library() -> None:
    """Regression (R: Third-party parsers): merge, bind, validate and build accept it."""
    a = _duck_ir(nodes={"a", "b"}, edges=[("a", "b", "supports"), ("ghost", "b", "x")])
    b = _duck_ir(nodes={"c"}, edges=[("c", "f.md#a", "supports")])
    for ir in (a, merge([a, b])):
        assert validate_workspace(ir).orphan_cross_edges == []
        assert bind_targets(ir).cross_edges == []
        assert "b" in build(ir).nodes
    assert bind_targets(merge([a, b])).edges[-1] == ("c", "a", "supports")


def test_ir_with_only_nodes_and_edges_works_in_library() -> None:
    """Regression: attrs and refs are optional, as the ir.py docstring says."""
    from types import SimpleNamespace

    def minimal(**fields: Any) -> Any:
        return SimpleNamespace(**fields)

    a = minimal(nodes={"a", "b"}, edges=[("a", "b", "supports"), ("ghost", "b", "x")])
    b = minimal(nodes={"c"}, edges=[("c", "f.md#a", "supports")])
    for ir in (a, merge([a, b])):
        assert validate_workspace(ir).orphan_edges == [("ghost", "b", "x")]
        assert bind_targets(ir).refs == {} and bind_targets(ir).attrs == {}
        assert {"a", "b"} <= set(build(ir).nodes)
    assert merge([a, b]).edges == a.edges + b.edges
    assert bind_targets(merge([a, b])).edges[-1] == ("c", "a", "supports")


_MINIMAL_PARSER = '''\
from types import SimpleNamespace

def parse(doc_path, config=None):
    stem = doc_path.rsplit("/", 1)[-1].split(".")[0]
    return SimpleNamespace(nodes={stem, stem + "-2"}, edges=[(stem, stem + "-2", "supports")])
'''


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
@pytest.mark.parametrize("layout", ["single", "workspace"])
@pytest.mark.parametrize("command", [["check"], ["edges"], ["refs"], ["export"]])
def test_cli_accepts_ir_with_only_nodes_and_edges(
    run: Callable[..., subprocess.CompletedProcess[str]],
    layout: str,
    command: list[str],
    tmp_path: Path,
) -> None:
    """Regression: a parser whose IR has no attrs or refs runs through the CLI."""
    (tmp_path / "minparser.py").write_text(_MINIMAL_PARSER, encoding="utf-8")
    docs = tmp_path / "docs"
    docs.mkdir()
    for name in ("a", "b"):
        (docs / f"{name}.md").write_text("x\n", encoding="utf-8")
    target = docs if layout == "workspace" else docs / "a.md"
    env = {"PYTHONPATH": os.pathsep.join([str(tmp_path), str(ROOT)])}
    proc = run(str(target), "--parser", "minparser", *command, env=env)
    assert "Traceback" not in proc.stderr, proc.stderr
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_alias_collision_names_each_site_once() -> None:
    """R: Third-party parsers: an alias key that overwrote a declared ID's attr is not its first site."""
    x = NodeAttr(topic="X", aliases=["y"], line=7, source_file="x.md")
    ir = GraphIR(nodes={"x", "y"}, attrs={"x": x, "y": x})
    for run in (build_resolver, lambda ir: merge([ir])):
        with pytest.raises(DuplicateNodeError) as exc:
            run(ir)
        assert str(exc.value).count("'X' (x.md:7)") == 1, exc.value
        assert "<unknown>" in str(exc.value)


_DUCK_PARSER = '''\
from types import SimpleNamespace

def parse(doc_path, config=None):
    stem = doc_path.rsplit("/", 1)[-1].split(".")[0]
    return SimpleNamespace(
        nodes={stem, stem + "-2"},
        edges=[(stem, stem + "-2", "supports")],
        attrs={},
        refs={},
    )
'''


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
@pytest.mark.parametrize("layout", ["file", "workspace"])
@pytest.mark.parametrize(
    "command", [["check", "--json"], ["check"], ["edges"], ["export", "--format", "json"]],
    ids=" ".join,
)
def test_cli_accepts_ir_without_cross_edges(
    run: Callable[..., subprocess.CompletedProcess[str]],
    layout: str,
    command: list[str],
    tmp_path: Path,
) -> None:
    """R: Third-party parsers: a parser whose IR has no cross_edges runs through the CLI."""
    (tmp_path / "duckparser.py").write_text(_DUCK_PARSER, encoding="utf-8")
    docs = tmp_path / "docs"
    docs.mkdir()
    for name in ("a", "b"):
        (docs / f"{name}.md").write_text("x\n", encoding="utf-8")
    target = docs if layout == "workspace" else docs / "a.md"
    env = {"PYTHONPATH": os.pathsep.join([str(tmp_path), str(ROOT)])}
    proc = run(str(target), "--parser", "duckparser", *command, env=env)
    assert "Traceback" not in proc.stderr, proc.stderr
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "a-2" in proc.stdout or command[0] == "check", proc.stdout


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_cli_binds_hash_node_ids_whole(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """'#' in node IDs, through the CLI: edges stay on the declared IDs, the cycle is found."""
    (tmp_path / "hashparser.py").write_text(_HASH_PARSER, encoding="utf-8")
    doc = tmp_path / "t.adoc"
    doc.write_text("x\n", encoding="utf-8")
    env = {"PYTHONPATH": os.pathsep.join([str(tmp_path), str(ROOT)])}
    proc = run(str(doc), "--parser", "hashparser", "check", "--json", env=env)
    report = json.loads(proc.stdout)
    assert proc.returncode == 1
    assert report["orphan_edges"] == [] and report["dangling_edges"] == []
    assert report["cycles"] == [["spec#design", "spec#intro"], ["spec#intro", "spec#design"]]
    edges = run(str(doc), "--parser", "hashparser", "edges", env=env)
    assert "spec#intro" in edges.stdout and " intro\n" not in edges.stdout


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
@pytest.mark.parametrize("layout", ["cross-file", "in-file", "uncited"])
def test_ambiguous_alias_citation_fails_check(
    run: Callable[..., subprocess.CompletedProcess[str]], layout: str, tmp_path: Path
) -> None:
    """Citing an alias two nodes declare is E_AMBIGUOUS_TARGET, exit 1."""
    one = "**Claim (One) [@DUP]:** one.\n\n"
    two = "**Claim (Two) [@DUP]:** two. [-> @claim:one (supports)]\n"
    cite = "" if layout == "uncited" else "**Claim (Three):** three. [-> @DUP (supports)]\n\n"
    if layout == "cross-file":
        (tmp_path / "a.md").write_text(f"# A\n\n{one}{cite}", encoding="utf-8")
        (tmp_path / "b.md").write_text(f"# B\n\n{two}", encoding="utf-8")
    else:
        (tmp_path / "a.md").write_text(f"# A\n\n{one}{cite}{two}", encoding="utf-8")
    proc = run(str(tmp_path), "check", "--json")
    report = json.loads(proc.stdout)
    ambiguous = [f for f in report["findings"] if f["code"] == "E_AMBIGUOUS_TARGET"]
    if layout == "uncited":
        assert proc.returncode == 0, proc.stdout
        assert ambiguous == []
        return
    assert proc.returncode == 1
    first = str(tmp_path / "a.md")
    second = str(tmp_path / "b.md") if layout == "cross-file" else first
    assert ambiguous == [
        {
            "code": "E_AMBIGUOUS_TARGET",
            "category": "ambiguous_targets",
            "message": "Alias '@DUP' is declared by 2 nodes: @claim:one, @claim:two",
            "target": "@DUP",
            "candidates": ["@claim:one", "@claim:two"],
            "file": first,
            "line": 5,
            "locations": [[first, 3], [second, 3 if layout == "cross-file" else 7]],
        }
    ]
    assert report["ambiguous_targets"] == {"@DUP": ["@claim:one", "@claim:two"]}
    assert report["dangling_edges"] == [] and report["dangling_refs"] == {}
    # Bound to neither declaration.
    edges = run(str(tmp_path), "edges").stdout
    assert "@claim:three" in edges
    assert "@claim:three                       --(supports)--> @claim:" not in edges


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["ancestors", "@NOPE"], None),  # phantom endpoint of a dangling edge
        (["descendants", "@NOPE"], None),
        (["ancestors", "@claim:gamma"], "Ancestors of @claim:gamma: none"),
        (
            ["descendants", "a.md#@claim:gamma"],
            "Descendants of a.md#@claim:gamma: ['@NOPE']",
        ),
        (["descendants", "b.md#@claim:gamma"], None),  # wrong file
    ],
)
def test_query_argument_resolves_to_declared_node(
    run: Callable[..., subprocess.CompletedProcess[str]],
    argv: list[str],
    expected: str | None,
    tmp_path: Path,
) -> None:
    """Regression: query arguments go through the workspace resolver."""
    (tmp_path / "a.md").write_text(
        "# A\n\n**Claim (Gamma):** g. [-> @NOPE (supports)]\n", encoding="utf-8"
    )
    proc = run(str(tmp_path), *argv)
    if expected is None:
        assert proc.returncode == 1
        assert "not found" in proc.stderr
    else:
        assert proc.returncode == 0, proc.stderr
        assert proc.stdout.strip() == expected


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
@pytest.mark.parametrize(
    ("command", "result"),
    [("ancestors", "Ancestors of {}: ['@claim:a']"), ("descendants", "Descendants of {}: ['@claim:c']")],
    ids=["ancestors", "descendants"],
)
@pytest.mark.parametrize(
    ("char", "escaped"),
    [("\n", "&#10;"), ("\r", "&#13;"), ("\u2028", "&#8232;")],
    ids=["lf", "cr", "u2028"],
)
def test_line_break_in_a_node_argument_stays_on_one_line(
    run: Callable[..., subprocess.CompletedProcess[str]],
    command: str,
    result: str,
    char: str,
    escaped: str,
    tmp_path: Path,
) -> None:
    """Regression: ancestors and descendants write a line-splitting character of the
    node argument as a character reference, in the 'not found' error and in the result
    line. The result line is reachable because whitespace around an ID is ignored."""
    doc = tmp_path / "t.md"
    doc.write_text(
        "**Claim (A):** a [-> @claim:b (supports)].\n\n"
        "**Claim (B):** b [-> @claim:c (supports)].\n\n"
        "**Claim (C):** c.\n",
        encoding="utf-8",
    )
    missing = run(str(doc), command, f"@ghost{char}Error: fake")
    assert (missing.returncode, missing.stdout, missing.stderr) == (
        1,
        "",
        f"Error: node '@ghost{escaped}Error: fake' not found in graph\n",
    )
    found = run(str(doc), command, f"@claim:b{char}")
    assert (found.returncode, found.stdout, found.stderr) == (
        0,
        result.format(f"@claim:b{escaped}") + "\n",
        "",
    )


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
@pytest.mark.parametrize("command", ["show", "ancestors", "descendants"])
@pytest.mark.parametrize(
    ("argument", "shown", "hint"),
    [
        ("BK-NIGHT", "BK-NIGHT", "@BK-NIGHT"),
        ("decision:nightly-backup", "decision:nightly-backup", "@decision:nightly-backup"),
        ("a.md#BK-NIGHT", "a.md#BK-NIGHT", "a.md#@BK-NIGHT"),
        ("#BK-NIGHT", "#BK-NIGHT", "#@BK-NIGHT"),
        (" BK-NIGHT\n", " BK-NIGHT&#10;", "@BK-NIGHT"),
        (" a.md # BK-NIGHT ", " a.md # BK-NIGHT ", "a.md#@BK-NIGHT"),
        ("@NIGHT", "@NIGHT", None),
        ("a.md#@NIGHT", "a.md#@NIGHT", None),
        ("NIGHT", "NIGHT", None),
        ("BK-TWICE", "BK-TWICE", None),
        ("b.md#BK-NIGHT", "b.md#BK-NIGHT", None),
        ("a.md#x#BK-NIGHT", "a.md#x#BK-NIGHT", None),
        ("a.md#", "a.md#", None),
        ("", "", None),
        ("x\ny", "x&#10;y", None),
    ],
)
def test_a_name_without_its_at_sign_gets_a_hint(
    run: Callable[..., subprocess.CompletedProcess[str]],
    command: str,
    argument: str,
    shown: str,
    hint: str | None,
    tmp_path: Path,
) -> None:
    """The 'not found' line names the '@' spelling only when that resolves, and the
    suggested name works as written."""
    (tmp_path / "a.md").write_text(
        "**Decision (Nightly Backup) [@BK-NIGHT]:** Copied at 02:00.\n\n"
        "**Claim (One) [@BK-TWICE]:** one.\n",
        encoding="utf-8",
    )
    (tmp_path / "b.md").write_text("**Claim (Two) [@BK-TWICE]:** two.\n", encoding="utf-8")
    line = f"Error: node '{shown}' not found in graph"
    if hint is not None:
        line += f"; did you mean '{hint}'?"
    _one_error_line(run(str(tmp_path), command, argument), line)
    if hint is not None:
        found = run(str(tmp_path), command, hint)
        assert found.returncode == 0, found.stderr


def test_no_hint_with_a_file_part_that_starts_above_the_workspace(tmp_path: Path) -> None:
    """The hint is checked as the argument is: a file part counts from the workspace."""
    folder = tmp_path / "docs"
    folder.mkdir()
    (folder / "a.md").write_text("**Claim (One) [@ONE]:** one.\n", encoding="utf-8")
    for name in ("docs/a.md#ONE", "docs/a.md#@ONE"):
        _one_error_line(
            _run_package_inproc(str(folder), "show", name),
            f"Error: node '{name}' not found in graph",
        )


_HASH_ALIAS_PARSER = '''\
from prosedag.ir import GraphIR, NodeAttr

def parse(doc_path, config=None):
    attrs = {
        "@claim:a": NodeAttr(aliases=["@spec#intro#two", "@a.md#both"], source_file="a.md"),
        "@claim:b": NodeAttr(aliases=["@both"], source_file="a.md"),
    }
    return GraphIR(set(attrs), [], attrs, {}, [])
'''


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
@pytest.mark.parametrize(
    ("argument", "hint"),
    [
        ("spec#intro#two", "@spec#intro#two"),
        ("a.md#spec#intro#two", "a.md#@spec#intro#two"),
        ("a.md#both", "@a.md#both"),
    ],
    ids=["whole", "file-part", "whole-before-file-part"],
)
def test_the_at_sign_hint_of_a_plugin_name_that_holds_a_hash(
    run: Callable[..., subprocess.CompletedProcess[str]],
    argument: str,
    hint: str,
    tmp_path: Path,
) -> None:
    (tmp_path / "hashalias.py").write_text(_HASH_ALIAS_PARSER, encoding="utf-8")
    (tmp_path / "a.md").write_text("x\n", encoding="utf-8")
    env = {"PYTHONPATH": os.pathsep.join([str(tmp_path), str(ROOT)])}
    argv = ["a.md", "--parser", "hashalias", "ancestors"]
    _one_error_line(
        run(*argv, argument, cwd=tmp_path, env=env),
        f"Error: node '{argument}' not found in graph; did you mean '{hint}'?",
    )
    found = run(*argv, hint, cwd=tmp_path, env=env)
    assert found.returncode == 0, found.stderr


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
@pytest.mark.parametrize(
    ("doc", "message"),
    [
        (
            "# Doc\n\nRoot cites. [-> @claim:x (supports)]\n\n**Claim (X):** x.\n",
            "Typed edge 'supports' has no source node",
        ),
        (
            "# Doc\n\n**Claim (X):** x.\n\n# Appendix\n\n> [edge: supports] -> @claim:x\n",
            "Cross-boundary edge 'supports' has no source node",
        ),
        (
            "# Doc\n\n> [edge: supports] -> @claim:x\n\n**Claim (X):** x.\n",
            "Cross-boundary edge 'supports' has no source node",
        ),
        (
            "# Doc\n\n## Notes [-> @claim:x (supports)]\n\n**Claim (X):** x.\n",
            "Typed edge 'supports' has no source node",
        ),
    ],
    ids=[
        "root-citation",
        "cross-edge-after-untyped-heading",
        "cross-edge-before-any-node",
        "citation-in-untyped-heading",  # heading-typed-citation
    ],
)
def test_sourceless_edge_is_orphan_edge(
    run: Callable[..., subprocess.CompletedProcess[str]],
    doc: str,
    message: str,
    tmp_path: Path,
) -> None:
    """Regression (D5, EC1 [root-level-citation]): E_ORPHAN_EDGE, exit 1, the spec message per form."""
    path = tmp_path / "t.md"
    path.write_text(doc, encoding="utf-8")
    proc = run(str(path), "check", "--json")
    report = json.loads(proc.stdout)
    assert proc.returncode == 1
    assert report["dangling_edges"] == []
    assert report["orphan_edges"] == [[f"{path}:root", "@claim:x", "supports"]]
    assert report["findings"] == [
        {
            "code": "E_ORPHAN_EDGE",
            "category": "orphan_edges",
            "message": message,
            "source": f"{path}:root",
            "target": "@claim:x",
            "relation": "supports",
            "file": str(path),
            "line": next(i for i, line in enumerate(doc.splitlines(), 1) if "@claim:x" in line),
        }
    ]
    text = run(str(path), "check")
    assert text.returncode == 1
    assert "Orphan edges:  [FAIL] 1" in text.stdout
    assert message in text.stdout


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
@pytest.mark.parametrize(
    ("body", "message"),
    [
        (
            "- **Claim (A):** a.\n\n> [edge: supports] -> @claim:x\n",
            "Cross-boundary edge 'supports' has no source node",
        ),
        (
            "- **Claim (A):** a.\n\nRoot prose cites [-> @claim:x (supports)]\n",
            "Typed edge 'supports' has no source node",
        ),
        (
            "- **Claim (A):** a.\n- ## Appendix\n\n  > [edge: supports] -> @claim:x\n",
            "Cross-boundary edge 'supports' has no source node",
        ),
        (
            "- **Goal (P):** p.\n  ## Notes\n  Cites [-> @claim:x (supports)]\n",
            "Typed edge 'supports' has no source node",
        ),
    ],
    ids=[
        "cross-edge-after-closed-item",
        "citation-after-closed-item",
        "cross-edge-after-heading-in-sibling-item",
        "citation-after-heading-in-own-item",
    ],
)
def test_no_source_fallback_to_closed_item(
    run: Callable[..., subprocess.CompletedProcess[str]],
    body: str,
    message: str,
    tmp_path: Path,
) -> None:
    """Regression (fallback-scope, both runners): a citation the item no longer encloses is E_ORPHAN_EDGE."""
    path = tmp_path / "t.md"
    path.write_text(f"# Doc\n\n{body}\n**Claim (X):** x.\n", encoding="utf-8")
    proc = run(str(path), "check", "--json")
    report = json.loads(proc.stdout)
    assert proc.returncode == 1
    assert report["orphan_edges"] == [[f"{path}:root", "@claim:x", "supports"]]
    assert [f["message"] for f in report["findings"] if f["code"] == "E_ORPHAN_EDGE"] == [message]


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
@pytest.mark.parametrize("layout", ["file", "workspace"])
@pytest.mark.parametrize("order", ["citation-first", "block-first"])
def test_orphan_edge_written_in_both_forms_is_one_cross_boundary_edge(
    run: Callable[..., subprocess.CompletedProcess[str]],
    layout: str,
    order: str,
    tmp_path: Path,
) -> None:
    """edge-set: one triple, one finding, labelled by the F6 copy, in both modes."""
    cite, block = "Root cites. [-> @claim:x (supports)]", "> [edge: supports] -> @claim:x"
    first, second = (cite, block) if order == "citation-first" else (block, cite)
    path = tmp_path / "t.md"
    path.write_text(f"# Doc\n\n{first}\n\n{second}\n\n**Claim (X):** x.\n", encoding="utf-8")
    report = json.loads(run(str(tmp_path if layout == "workspace" else path), "check", "--json").stdout)
    assert [f["message"] for f in report["findings"]] == [
        "Cross-boundary edge 'supports' has no source node"
    ]
    assert report["edges"] == 1


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
@pytest.mark.parametrize("layout", ["file", "workspace"])
def test_edges_are_a_set_after_binding(
    run: Callable[..., subprocess.CompletedProcess[str]], layout: str, tmp_path: Path
) -> None:
    """Regression (decision edge-set): an alias and a canonical citation give one edge."""
    a = "**Claim (A):** a. [-> @BB (supports)] [-> b.md#@claim:b (supports)] [-> @claim:b (supports)]"
    b = "**Claim (B) [@BB]:** b."
    if layout == "file":
        (tmp_path / "b.md").write_text(f"# B\n\n{a}\n\n{b}\n", encoding="utf-8")
    else:
        (tmp_path / "a.md").write_text(f"# A\n\n{a}\n", encoding="utf-8")
        (tmp_path / "b.md").write_text(f"# B\n\n{b}\n", encoding="utf-8")
    target = tmp_path if layout == "workspace" else tmp_path / "b.md"
    edges = run(str(target), "edges").stdout.splitlines()[2:]
    assert edges == [f"{'@claim:a':<35} --(supports)--> @claim:b"]
    report = json.loads(run(str(target), "check", "--json").stdout)
    assert (report["edges"], report["findings"]) == (1, [])
    exported = json.loads(run(str(target), "export", "--format", "json").stdout)
    assert exported["edges"] == [["@claim:a", "@claim:b", "supports"]]


def test_bound_cross_edges_stay_a_subset_of_edges(tmp_path: Path) -> None:
    """edge-set: two identical F6 blocks are one edge and one cross edge, in both modes."""
    doc = tmp_path / "t.md"
    doc.write_text(
        "# Doc\n\n**Claim (A):** a.\n\n> [edge: supports] -> @claim:b\n\n"
        "> [edge: supports] -> @claim:b\n\n**Claim (B):** b.\n",
        encoding="utf-8",
    )
    for ir in (parse(str(doc)), merge([parse(str(doc))])):
        assert len(ir.cross_edges) == 2 and len(ir.edges) >= 2
        bound = bind_targets(ir)
        assert bound.cross_edges == [("@claim:a", "@claim:b", "supports")]
        assert set(bound.cross_edges) <= set(bound.edges)
        assert len(bound.edges) == len(set(bound.edges))


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
@pytest.mark.parametrize(
    "target",
    ["storage.md#@DEC-01", "storage.md#@decision:storage-engine-choice"],
    ids=["alias", "canonical"],
)
def test_file_qualified_parent_citation_supersedes_containment(
    run: Callable[..., subprocess.CompletedProcess[str]], target: str, tmp_path: Path
) -> None:
    """Regression (S9 [supersession]): a file-qualified citation of the parent is explicit."""
    path = tmp_path / "storage.md"
    path.write_text(
        "# Storage\n\n**Decision (Storage Engine Choice) [@DEC-01]:** We select LMDB.\n\n"
        "* **Risk (Virtual Memory Exhaustion):** big alloc.\n"
        f"  [-> {target} (threatens)]\n",
        encoding="utf-8",
    )
    proc = run(str(path), "check", "--json")
    report = json.loads(proc.stdout)
    assert proc.returncode == 0, proc.stdout
    assert (report["nodes"], report["edges"], report["cycles"]) == (2, 1, None)
    edges = [line.split() for line in run(str(path), "edges").stdout.splitlines()]
    assert [
        "@risk:virtual-memory-exhaustion",
        "--(threatens)-->",
        "@decision:storage-engine-choice",
    ] in edges


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
@pytest.mark.parametrize(
    "argv",
    [["chain", "foo"], [], ["ancestors"]],
    ids=["unrecognized-argument", "no-command", "missing-node-id"],
)
def test_usage_error_exits_2(
    run: Callable[..., subprocess.CompletedProcess[str]], argv: list[str], tmp_path: Path
) -> None:
    """Regression: argparse usage errors exit 2, as the manifest says."""
    (tmp_path / "a.md").write_text("# A\n\n**Claim (A):** a.\n", encoding="utf-8")
    proc = run(str(tmp_path), *argv)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert "usage:" in proc.stderr
    schema = json.loads(run("--schema").stdout)
    assert any("2 = usage error (argparse" in note for note in schema["notes"])


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_check_json_findings_carry_codes(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """D2: every finding of a failing category carries one stable spec code."""
    (tmp_path / "a.md").write_text(
        "# A\n\n**Claim (A):** a. [-> @NOPE (supports)]\n\n"
        "> [edge: depends_on] -> b.md#@claim:missing\n\n"
        "**Claim (C):** c. [-> wrong.md#@claim:b (supports)] [-> b.md#@claim:gone]\n\n"
        "**Requirement [Bogus] (fast):** f. [-> @claim:a (supports)]\n",
        encoding="utf-8",
    )
    (tmp_path / "b.md").write_text(
        "# B\n\n**Claim (B):** b. [-> @claim:a (supports)]\n", encoding="utf-8"
    )
    proc = run(str(tmp_path), "check", "--json", "--strict-qualifiers")
    report = json.loads(proc.stdout)
    assert proc.returncode == 1
    codes = sorted((f["category"], f["code"]) for f in report["findings"])
    assert codes == [
        ("dangling_edges", "E_TARGET_NOT_FOUND"),
        ("dangling_edges", "E_TARGET_NOT_FOUND_IN_FILE"),
        # The typed [-> @NOPE (supports)] is its dangling_edges finding only.
        ("dangling_refs", "E_TARGET_NOT_FOUND_IN_FILE"),
        # qualified-missing-file: wrong.md is not compiled, so EC6 item 1 wins.
        # One finding per typed citation, at its site.
        ("provenance_mismatches", "E_FILE_NOT_FOUND"),
        ("unknown_qualifiers", "E_UNKNOWN_QUALIFIER"),
    ]
    assert len(report["unknown_qualifiers"]) == 1
    # Existing keys keep their shape (P7 [cli-contract]: adding keys only).
    assert len(report["dangling_edges"]) == 2
    assert len(report["provenance_mismatches"]) == 1


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
@pytest.mark.parametrize(
    ("b_text", "expected"),
    [
        ("**Claim (B):** b [-> @claim:ghost (supports)].\n",
         [("dangling_edges", "E_TARGET_NOT_FOUND")]),
        ("**Claim (B):** b [-> a.md#@claim:ghost (supports)].\n",
         [("dangling_edges", "E_TARGET_NOT_FOUND_IN_FILE")]),
        ("**Claim (B):** b [-> nofile.md#@claim:ghost (supports)].\n",
         [("dangling_edges", "E_FILE_NOT_FOUND")]),
        # One edge, two codes: two findings (S22 [finding-units]).
        ("**Claim (B):** b [-> @claim:ghost (supports)] [-> other.md#@claim:ghost (supports)].\n",
         [("dangling_edges", "E_FILE_NOT_FOUND"), ("dangling_edges", "E_TARGET_NOT_FOUND")]),
        # Typed twice in one bracket: one edge, one finding.
        ("**Claim (B):** b [-> @claim:ghost, @claim:ghost (supports)].\n",
         [("dangling_edges", "E_TARGET_NOT_FOUND")]),
        # An untyped clause beside the typed one is its own finding.
        ("**Claim (B):** b [-> @claim:ghost; @claim:ghost (supports)].\n",
         [("dangling_edges", "E_TARGET_NOT_FOUND"), ("dangling_refs", "E_TARGET_NOT_FOUND")]),
        # With no source node the typed citation is an orphan edge only (EC1).
        ("[-> @claim:ghost (supports)]\n\n**Claim (B):** b.\n",
         [("orphan_edges", "E_ORPHAN_EDGE")]),
        ("[-> @claim:ghost]\n\n**Claim (B):** b.\n",
         [("dangling_refs", "E_TARGET_NOT_FOUND")]),
    ],
    ids=["bare", "in-file", "no-file", "two-codes", "typed-twice", "typed-and-untyped", "root-typed",
         "root-untyped"],
)
def test_typed_miss_is_one_finding_in_a_workspace(
    run: Callable[..., subprocess.CompletedProcess[str]],
    b_text: str,
    expected: list[tuple[str, str]],
    tmp_path: Path,
) -> None:
    """Regression: in a workspace, a typed citation that binds to no node is one finding,
    as in a single file (S21 [diagnostic-reporting]), not a second one under dangling_refs;
    the dangling_refs key still lists its site."""
    (tmp_path / "a.md").write_text("**Claim (A):** a [-> @claim:b (supports)].\n", encoding="utf-8")
    (tmp_path / "b.md").write_text(b_text, encoding="utf-8")
    proc = run(str(tmp_path), "check", "--json")
    assert proc.returncode == 1
    report = json.loads(proc.stdout)
    assert sorted((f["category"], f["code"]) for f in report["findings"]) == expected
    assert report["dangling_refs"]
    # The text output counts the same findings, with the same verdict (P2 [verdict-integrity]):
    # a typed miss shows under 'Dangling edges:' or 'Orphan edges:', never again under
    # 'Dangling refs:'.
    text = run(str(tmp_path), "check")
    assert text.returncode == 1
    labels = {
        "orphan_edges": "Orphan edges:  ",
        "dangling_edges": "Dangling edges:",
        "dangling_refs": "Dangling refs: ",
    }
    categories = [category for category, _ in expected]
    assert [line for line in text.stdout.splitlines() if "[FAIL]" in line] == [
        f"{labels[c]}[FAIL] {categories.count(c)}" for c in labels if c in categories
    ], text.stdout
    if "other.md#@claim:ghost" in b_text:
        line = f"  @claim:b →(supports)→ other.md#@claim:ghost  ({tmp_path}/b.md:1 ← @claim:b)\n"
        assert line in text.stdout, text.stdout


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_check_json_codes_cycles_and_isolated_nodes(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """Regression (d2-structural-codes): E_CYCLE and E_ORPHAN_NODE findings, in order."""
    path = tmp_path / "t.md"
    path.write_text(
        "# Doc\n\n**Claim (Z):** z.\n\n**Claim (A):** a. [-> @claim:b (supports)]\n\n"
        "**Claim (B):** b. [-> @claim:a (supports)]\n\n**Claim (M):** m.\n",
        encoding="utf-8",
    )
    proc = run(str(path), "check", "--json")
    report = json.loads(proc.stdout)
    assert proc.returncode == 1
    # The old keys stay.
    assert report["cycles"] == [["@claim:a", "@claim:b"], ["@claim:b", "@claim:a"]]
    assert report["orphans"] == ["@claim:m", "@claim:z"]
    assert report["findings"] == [
        {
            "code": "E_CYCLE",
            "category": "cycles",
            "message": "Cycle: @claim:a -> @claim:b -> @claim:a",
            "cycle": [["@claim:a", "@claim:b"], ["@claim:b", "@claim:a"]],
            "file": str(path),
            "line": 5,
            "locations": [[str(path), 5], [str(path), 7]],
        },
        {
            "code": "E_ORPHAN_NODE",
            "category": "orphans",
            "message": "Node '@claim:m' has no incoming or outgoing edge",
            "node": "@claim:m",
            "file": str(path),
            "line": 9,
        },
        {
            "code": "E_ORPHAN_NODE",
            "category": "orphans",
            "message": "Node '@claim:z' has no incoming or outgoing edge",
            "node": "@claim:z",
            "file": str(path),
            "line": 3,
        },
    ]
    text = run(str(path), "check")
    assert text.returncode == 1
    assert "Orphans:       [FAIL] 2\n  @claim:m\n  @claim:z\n" in text.stdout
    assert "Cycles:        [FAIL]" in text.stdout


_TWO_CYCLES_AND_SELF_LOOP = (
    "# Doc\n\n**Claim (D):** d. [-> @claim:c (supports)]\n\n"
    "**Claim (C):** c. [-> @claim:d (supports)]\n\n"
    "**Claim (A):** a. [-> @claim:b (supports)]\n\n"
    "**Claim (B):** b. [-> @claim:a (supports)] [-> @claim:c (supports)]\n\n"
    "**Claim (E):** e. [-> @claim:a (supports)]\n\n> [edge: supports] -> @claim:e\n"
)


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_check_json_one_cycle_finding_per_component(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """Regression (cycle-findings): one E_CYCLE per cyclic SCC, self-loop included, sorted."""
    path = tmp_path / "t.md"
    path.write_text(_TWO_CYCLES_AND_SELF_LOOP, encoding="utf-8")
    proc = run(str(path), "check", "--json")
    assert proc.returncode == 1
    findings = [f for f in json.loads(proc.stdout)["findings"] if f["code"] == "E_CYCLE"]
    assert [f["message"] for f in findings] == [
        "Cycle: @claim:a -> @claim:b -> @claim:a",
        "Cycle: @claim:c -> @claim:d -> @claim:c",
        "Cycle: @claim:e -> @claim:e",
    ]
    assert findings[2]["cycle"] == [["@claim:e", "@claim:e"]]


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_check_cycles_key_matches_cycle_finding(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """Regression: 'cycles', the E_CYCLE finding and the text show one cycle."""
    path = tmp_path / "t.md"
    path.write_text(
        "# Doc\n\n**Claim (A):** a. [-> @claim:c (supports)] [-> @claim:b (supports)]\n\n"
        "**Claim (B):** b. [-> @claim:a (supports)]\n\n"
        "**Claim (C):** c. [-> @claim:b (supports)]\n",
        encoding="utf-8",
    )
    expected = [["@claim:a", "@claim:b"], ["@claim:b", "@claim:a"]]
    report = json.loads(run(str(path), "check", "--json").stdout)
    (finding,) = [f for f in report["findings"] if f["code"] == "E_CYCLE"]
    assert report["cycles"] == finding["cycle"] == expected
    text = run(str(path), "check").stdout
    cycle = str([tuple(pair) for pair in expected])
    assert f"Cycles:        [FAIL] {cycle}\n" in text, text


_DFS_FINDS_OTHER_CYCLE = {
    # DFS from @claim:a finds a -> c -> b -> a, not a -> b -> a.
    "longer-cycle": (
        "**Claim (A):** a. [-> @claim:c (supports)] [-> @claim:b (supports)]\n\n"
        "**Claim (B):** b. [-> @claim:a (supports)]\n\n"
        "**Claim (C):** c. [-> @claim:b (supports)]\n"
    ),
    # Two components: DFS from @claim:a reaches the c-d component first.
    "other-component": (
        "**Claim (A):** a. [-> @claim:c (supports)] [-> @claim:b (supports)]\n\n"
        "**Claim (B):** b. [-> @claim:a (supports)]\n\n"
        "**Claim (C):** c. [-> @claim:d (supports)]\n\n"
        "**Claim (D):** d. [-> @claim:c (supports)]\n"
    ),
    # A self-loop next to a 2-cycle: DFS from @claim:a reaches the self-loop first.
    "self-loop": (
        "**Claim (A):** a. [-> @claim:c (supports)] [-> @claim:b (supports)]\n\n"
        "**Claim (B):** b. [-> @claim:a (supports)]\n\n"
        "**Claim (C):** c.\n\n> [edge: supports] -> @claim:c\n"
    ),
}


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_cycles_command_prints_check_cycle(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """Regression (cycle-findings): `cycles` prints the cycles of the E_CYCLE findings."""
    paths = [INVALID_GRAPH]
    for name, text in _DFS_FINDS_OTHER_CYCLE.items():
        paths.append(tmp_path / f"{name}.md")
        paths[-1].write_text(f"# Doc\n\n{text}", encoding="utf-8")
    for path in paths:
        report = json.loads(run(str(path), "check", "--json").stdout)
        assert report["cycles"], path
        cycles = [f["cycle"] for f in report["findings"] if f["code"] == "E_CYCLE"]
        assert report["cycles"] == cycles[0], path
        proc = run(str(path), "cycles")
        assert proc.returncode == 1
        witnesses = [
            f["message"].removeprefix("Cycle: ")
            for f in report["findings"]
            if f["code"] == "E_CYCLE"
        ]
        if len(witnesses) == 1:
            expected = f"{[tuple(pair) for pair in report['cycles']]}\n"
        else:
            expected = "".join([f"{len(witnesses)} cycles\n", *(f"  {w}\n" for w in witnesses)])
        assert proc.stdout == f"DAG: NO — {expected}", path
    proc = run(str(DEMO), "cycles")
    assert (proc.returncode, proc.stdout) == (0, "DAG: yes (0 cycles)\n")


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_check_json_missing_file_target_is_file_not_found(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """Regression: a citation of a file that is not there is E_FILE_NOT_FOUND (EC6
    [file-qualified-citation] item 1), not item 2's E_TARGET_NOT_FOUND_IN_FILE, which is
    for a file that is there; a typed citation gets one finding, not two."""
    (tmp_path / "a.md").write_text(
        "# A\n\n**Claim (A):** a. [-> missing.md#@claim:x (implements)]\n"
        "[-> sub/b.md#@claim:gone] [-> nope.md#@claim:y]\n\n"
        "> [edge: depends_on] -> b.md#@claim:lost\n",
        encoding="utf-8",
    )
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b.md").write_text(
        "# B\n\n**Claim (B):** b. [-> @claim:a (supports)]\n", encoding="utf-8"
    )
    proc = run(str(tmp_path), "check", "--json")
    assert proc.returncode == 1
    codes = sorted(
        (f["category"], f["target"], f["code"])
        for f in json.loads(proc.stdout)["findings"]
    )
    assert codes == [
        ("dangling_edges", "b.md#@claim:lost", "E_TARGET_NOT_FOUND_IN_FILE"),
        # The typed citation of missing.md is one finding, not a second under dangling_refs.
        ("dangling_edges", "missing.md#@claim:x", "E_FILE_NOT_FOUND"),
        ("dangling_refs", "nope.md#@claim:y", "E_FILE_NOT_FOUND"),
        ("dangling_refs", "sub/b.md#@claim:gone", "E_TARGET_NOT_FOUND_IN_FILE"),
    ]
    # Single-file mode: the document itself is the only compiled file.
    single = tmp_path / "sub" / "b.md"
    single.write_text(
        "# B\n\n**Claim (B):** b. [-> other.md#@claim:x (supports)]\n\n"
        "**Claim (C):** c. [-> b.md#@claim:none (supports)]\n",
        encoding="utf-8",
    )
    report = json.loads(run(str(single), "check", "--json").stdout)
    assert sorted((f["target"], f["code"]) for f in report["findings"]) == [
        ("b.md#@claim:none", "E_TARGET_NOT_FOUND_IN_FILE"),
        ("other.md#@claim:x", "E_FILE_NOT_FOUND"),
    ]


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_check_json_missing_file_before_provenance(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """Regression (qualified-missing-file): EC6 item 1 comes before item 3."""
    (tmp_path / "a.md").write_text(
        "# A\n\n**Claim (A):** a. [-> gone.md#@claim:b (supports)]\n\n"
        "**Claim (C):** c. [-> d.md#@claim:b (supports)]\n\n"
        "**Claim (E):** e. [-> d.md#@claim:none (supports)]\n",
        encoding="utf-8",
    )
    (tmp_path / "b.md").write_text("# B\n\n**Claim (B):** b.\n", encoding="utf-8")
    (tmp_path / "d.md").write_text("# D\n\n**Claim (D):** d.\n", encoding="utf-8")
    proc = run(str(tmp_path), "check", "--json")
    assert proc.returncode == 1
    codes = sorted(
        (f["category"], f["location"], f["code"])
        for f in json.loads(proc.stdout)["findings"]
        if f["category"] == "provenance_mismatches"
    )
    assert codes == [
        ("provenance_mismatches", "@claim:a:3", "E_FILE_NOT_FOUND"),
        ("provenance_mismatches", "@claim:c:5", "E_PROVENANCE_MISMATCH"),
    ]
    dangling = [
        (f["target"], f["code"])
        for f in json.loads(proc.stdout)["findings"]
        if f["category"] == "dangling_edges"
    ]
    assert dangling == [("d.md#@claim:none", "E_TARGET_NOT_FOUND_IN_FILE")]
    # Single-file mode: the node is in the document, the qualifier names no compiled file.
    single = tmp_path / "b.md"
    single.write_text(
        "# B\n\n**Claim (B):** b.\n\n**Claim (F):** f. [-> x.md#@claim:b (supports)]\n",
        encoding="utf-8",
    )
    report = json.loads(run(str(single), "check", "--json").stdout)
    assert {f["code"] for f in report["findings"]} == {"E_FILE_NOT_FOUND"}


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_check_json_qualified_citation_written_twice_is_one_finding(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """Regression: no two byte-identical findings, workspace and single file."""
    (tmp_path / "a.md").write_text(
        "# A\n\n**Claim (A):** a. [-> c.md#@claim:b (supports)] "
        "and again [-> c.md#@claim:b (supports)].\n\n**Claim (B):** b.\n",
        encoding="utf-8",
    )
    (tmp_path / "c.md").write_text("# C\n\n**Claim (C):** c. [-> @claim:a]\n", encoding="utf-8")
    for target in (tmp_path, tmp_path / "a.md"):
        report = json.loads(run(str(target), "check", "--json").stdout)
        findings = [json.dumps(f, sort_keys=True) for f in report["findings"]]
        assert len(findings) == len(set(findings)), findings
        locations = [
            f["location"]
            for f in report["findings"]
            if f["category"] == "provenance_mismatches"
        ]
        assert locations == ["@claim:a:3"]
        assert len(report["provenance_mismatches"]) == 1


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_check_typed_citation_provenance_is_one_finding(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """Regression: one finding per written target; an F6 block keeps its own."""
    (tmp_path / "a.md").write_text(
        "# A\n\n**Claim (A):** a. [-> c.md#@claim:b (supports)]\n\n"
        "> [edge: supports] -> c.md#@claim:b\n\n"
        "**Claim (D):** d. [-> c.md#@claim:b (supports)]\n\n"
        "> [edge: refines] -> c.md#@claim:b\n\n"
        "**Claim (E):** e. [-> gone.md#@claim:b (supports)]\n\n"
        "**Claim (F):** f. [-> c.md#@claim:b (supports)]\n",
        encoding="utf-8",
    )
    (tmp_path / "b.md").write_text("# B\n\n**Claim (B):** b.\n", encoding="utf-8")
    (tmp_path / "c.md").write_text("# C\n\n**Claim (C):** c.\n", encoding="utf-8")
    proc = run(str(tmp_path), "check", "--json")
    assert proc.returncode == 1
    report = json.loads(proc.stdout)
    found = sorted(
        (f["location"], f["code"])
        for f in report["findings"]
        if f["category"] == "provenance_mismatches"
    )
    assert found == [
        ("@claim:a:3", "E_PROVENANCE_MISMATCH"),
        ("@claim:d:7", "E_PROVENANCE_MISMATCH"),
        ("@claim:e:11", "E_FILE_NOT_FOUND"),
        ("@claim:f:13", "E_PROVENANCE_MISMATCH"),
        ("edge:@claim:a", "E_PROVENANCE_MISMATCH"),
        ("edge:@claim:d", "E_PROVENANCE_MISMATCH"),
    ]
    assert len(report["provenance_mismatches"]) == 6
    text = run(str(tmp_path), "check").stdout
    assert "Provenance:    [FAIL] 6" in text, text


def _file_part_report(
    run: Callable[..., subprocess.CompletedProcess[str]], target: str, cwd: Path
) -> tuple[list[tuple[str, str, str]], list[tuple[str, str | None]], set[str]]:
    """check --json findings as (category, code, site or target), refs --json as
    (target, resolved), and the actual_file values: the parts of a report that
    do not, and the part that does, show the path as typed."""
    proc = run(target, "check", "--json", cwd=cwd)
    findings = json.loads(proc.stdout)["findings"]
    assert proc.returncode == (1 if findings else 0), proc.stdout + proc.stderr
    codes = sorted(
        (f["category"], f["code"], f.get("location") or f.get("target")) for f in findings
    )
    refs = json.loads(run(target, "refs", "--json", cwd=cwd).stdout)["citations"]
    resolved = sorted((c["target"], c["resolved"]) for c in refs)
    shown = {f["actual_file"] for f in findings if "actual_file" in f}
    return codes, resolved, shown


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
@pytest.mark.parametrize(
    ("cwd", "target"),
    [("repo", "docs"), ("repo", "ABS"), ("repo/docs", ".")],
    ids=["relative", "absolute", "inside"],
)
def test_file_part_matches_path_from_workspace_root(
    run: Callable[..., subprocess.CompletedProcess[str]], cwd: str, target: str, tmp_path: Path
) -> None:
    """EC6 [file-qualified-citation]: a file part is matched against each file's path
    from the workspace root, so every spelling of the workspace path and every
    working directory gives the same findings. A part that adds the directory the
    workspace was typed from (docs/specs/gov.md) names no file, in a typed,
    untyped or reference citation, an F6 block and a query argument alike. The
    displayed path stays as typed."""
    docs = tmp_path / "repo" / "docs"
    (docs / "specs").mkdir(parents=True)
    (docs / "specs" / "gov.md").write_text("# Gov\n\n**Claim (Q):** q.\n", encoding="utf-8")
    (docs / "b.md").write_text(
        "# B\n\n"
        "**Claim (A):** a [-> specs/gov.md#@claim:q (supports)] [-> gov.md#@claim:q].\n\n"
        "**Claim (B):** b [-> docs/specs/gov.md#@claim:q (supports)].\n\n"
        "> [edge: refines] -> docs/specs/gov.md#@claim:q\n\n"
        "**Claim (C):** c [-> docs/specs/gov.md#@claim:none (supports)] "
        "[-> specs/gov.md#@claim:none (supports)].\n\n"
        "**Claim (D):** d [-> docs/specs/gov.md#@claim:none] "
        "[ref: docs/specs/gov.md#@claim:q] [-> @claim:q (supports)].\n",
        encoding="utf-8",
    )
    target = str(docs) if target == "ABS" else target
    codes, resolved, shown = _file_part_report(run, target, tmp_path / cwd)
    assert codes == [
        ("dangling_edges", "E_FILE_NOT_FOUND", "docs/specs/gov.md#@claim:none"),
        ("dangling_edges", "E_TARGET_NOT_FOUND_IN_FILE", "specs/gov.md#@claim:none"),
        ("dangling_refs", "E_FILE_NOT_FOUND", "docs/specs/gov.md#@claim:none"),
        ("provenance_mismatches", "E_FILE_NOT_FOUND", "@claim:b:5"),
        ("provenance_mismatches", "E_FILE_NOT_FOUND", "@claim:d:11"),
        ("provenance_mismatches", "E_FILE_NOT_FOUND", "edge:@claim:b"),
    ]
    assert resolved == [
        ("@claim:q", "@claim:q"),
        ("docs/specs/gov.md#@claim:none", None),
        ("docs/specs/gov.md#@claim:none", None),
        ("docs/specs/gov.md#@claim:q", None),
        ("docs/specs/gov.md#@claim:q", None),
        ("gov.md#@claim:q", "@claim:q"),
        ("specs/gov.md#@claim:none", None),
        ("specs/gov.md#@claim:q", "@claim:q"),
    ]
    assert shown == {str(Path(target) / "specs" / "gov.md")}
    over = run(target, "ancestors", "docs/specs/gov.md#@claim:q", cwd=tmp_path / cwd)
    assert over.returncode == 1, over.stdout
    assert "not found in graph" in over.stderr, over.stderr
    rooted = run(target, "ancestors", "specs/gov.md#@claim:q", cwd=tmp_path / cwd)
    assert rooted.returncode == 0, rooted.stdout + rooted.stderr


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
@pytest.mark.parametrize(
    ("cwd", "target"),
    [
        ("deep", "er/doc.md"),
        ("deep/er", "doc.md"),
        # Pins the displayed path: './doc.md' is shown as typed, not normalised.
        ("deep/er", "./doc.md"),
        (".", "deep/er/doc.md"),
        (".", "ABS"),
    ],
    ids=["parent", "inside", "dot-inside", "grandparent", "absolute"],
)
def test_single_document_file_part_matches_file_name(
    run: Callable[..., subprocess.CompletedProcess[str]], cwd: str, target: str, tmp_path: Path
) -> None:
    """EC6 [file-qualified-citation]: in a single document a file part is matched
    against the file name, never against the directories the path was typed
    with: er/doc.md names no file from any directory, absolute invocations
    included. The displayed path stays as typed."""
    doc = tmp_path / "deep" / "er" / "doc.md"
    doc.parent.mkdir(parents=True)
    doc.write_text(
        "**Claim (Q):** q.\n\n"
        "**Claim (R):** r [-> er/doc.md#@claim:q (supports)] [-> doc.md#@claim:q] "
        "[-> er/doc.md#@claim:none (supports)] [-> doc.md#@claim:none (supports)].\n",
        encoding="utf-8",
    )
    target = str(doc) if target == "ABS" else target
    codes, resolved, shown = _file_part_report(run, target, tmp_path / cwd)
    assert codes == [
        ("dangling_edges", "E_FILE_NOT_FOUND", "er/doc.md#@claim:none"),
        ("dangling_edges", "E_TARGET_NOT_FOUND_IN_FILE", "doc.md#@claim:none"),
        ("provenance_mismatches", "E_FILE_NOT_FOUND", "@claim:r:3"),
    ]
    assert resolved == [
        ("doc.md#@claim:none", None),
        ("doc.md#@claim:q", "@claim:q"),
        ("er/doc.md#@claim:none", None),
        ("er/doc.md#@claim:q", None),
    ]
    assert shown == {target}


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_lint_unknown_relation_is_advisory(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """Regression (relation-vocabulary): W_UNKNOWN_RELATION; exit 1 only under --strict-lint."""
    path = tmp_path / "t.md"
    path.write_text(
        "# Doc\n\n**Goal (G):** g.\n\n- **Claim (A):** a. [-> @claim:b (undermines)]\n"
        "- **Claim (B):** b. [-> @goal:g (supported_by)]\n\n"
        "> [edge: implements] -> @goal:g\n",
        encoding="utf-8",
    )
    proc = run(str(path), "lint", cwd=tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert proc.stdout.count("[W_UNKNOWN_RELATION]") == 1
    assert f"{path}:5 [W_UNKNOWN_RELATION] Relation 'undermines'" in proc.stdout
    assert run(str(path), "lint", "--strict-lint", cwd=tmp_path).returncode == 1
    config = tmp_path / "rel.json"
    config.write_text('{"relations": ["undermines", "implements"]}', encoding="utf-8")
    clean = run(str(path), "--config", str(config), "lint", "--strict-lint", cwd=tmp_path)
    assert clean.returncode == 0, clean.stdout
    assert "0 warnings." in clean.stdout


_CITE_A = (
    "# A\n\nIntro cites [-> @claim:alpha-thesis].\n\n"
    "**Claim (Alpha thesis) [@ALPHA]:** Alpha. [-> @DUP]\n\n"
    "**Claim (One) [@DUP]:** one.\n\n"
    "**Claim (Two) [@DUP]:** two. [-> @ALPHA (supports)]\n"
)


_CITE_B = (
    "# B\n\n**Claim (Beta):** b [-> a.md#@claim:one] [-> a.md#@ALPHA] "
    "[-> b.md#@claim:one] [-> nofile.md#@claim:one] [-> @claim:two (supports)] "
    "[-> @claim:gone].\n"
)


_CITE_DECL_ALPHA = {"file": "a.md", "line": 5, "type": "Claim", "topic": "Alpha thesis"}


_CITE_DECL_ONE = {"file": "a.md", "line": 7, "type": "Claim", "topic": "One"}


_CITE_DECL_TWO = {"file": "a.md", "line": 9, "type": "Claim", "topic": "Two"}


# (file, line, source, target, resolved, declared), in refs --json order.
_CITE_EXPECTED = [
    # a root-level citation: the source is '<file>:root', the file is that file's
    ("a.md", 3, "a.md:root", "@claim:alpha-thesis", "@claim:alpha-thesis", _CITE_DECL_ALPHA),
    # an alias that two nodes declare resolves to nothing
    ("a.md", 5, "@claim:alpha-thesis", "@DUP", None, None),
    # an alias, in a typed citation
    ("a.md", 9, "@claim:two", "@ALPHA", "@claim:alpha-thesis", _CITE_DECL_ALPHA),
    # an unknown target
    ("b.md", 3, "@claim:beta", "@claim:gone", None, None),
    # a bare ID declared in another file
    ("b.md", 3, "@claim:beta", "@claim:two", "@claim:two", _CITE_DECL_TWO),
    # file.md#@alias, then file.md#@id
    ("b.md", 3, "@claim:beta", "a.md#@ALPHA", "@claim:alpha-thesis", _CITE_DECL_ALPHA),
    ("b.md", 3, "@claim:beta", "a.md#@claim:one", "@claim:one", _CITE_DECL_ONE),
    # a file part naming the wrong file, and one naming no compiled file
    ("b.md", 3, "@claim:beta", "b.md#@claim:one", None, None),
    ("b.md", 3, "@claim:beta", "nofile.md#@claim:one", None, None),
]


def _cite_workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "a.md").write_text(_CITE_A, encoding="utf-8")
    (ws / "b.md").write_text(_CITE_B, encoding="utf-8")
    return ws


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_refs_json_resolves_each_citation_site(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """refs --json: one entry per site, ordered by file, line, source and target, each
    with the node its target resolves to by check's rule (alias, derived ID, file.md#@id,
    bare cross-file ID; None for an unknown target, an alias two nodes declare, a wrong
    file and a file not compiled); typed and untyped citations, and a root-level one."""
    ws = _cite_workspace(tmp_path)
    proc = run(".", "refs", "--json", cwd=ws)
    assert (proc.returncode, proc.stderr) == (0, "")
    assert proc.stdout.count("\n") == 1
    report = json.loads(proc.stdout)
    assert list(report) == ["sites", "resolved", "citations"]
    assert report["sites"] == len(_CITE_EXPECTED) == 9
    assert report["resolved"] == 5
    keys = ("file", "line", "source", "target", "resolved", "declared")
    assert [tuple(c[k] for k in keys) for c in report["citations"]] == _CITE_EXPECTED
    assert all(list(c) == list(keys) for c in report["citations"])


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_refs_json_single_file_untyped_unknown_target(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """refs --json over one file: an untyped citation of an unknown target is a site
    with resolved null; a file with no citation is {sites: 0, resolved: 0}."""
    doc = tmp_path / "t.md"
    doc.write_text("# D\n\n**Claim (A):** a [-> @claim:nope] [-> @claim:a].\n", encoding="utf-8")
    report = json.loads(run(str(doc), "refs", "--json").stdout)
    assert (report["sites"], report["resolved"]) == (2, 1)
    assert [(c["target"], c["resolved"], c["file"], c["line"]) for c in report["citations"]] == [
        ("@claim:a", "@claim:a", str(doc), 3),
        ("@claim:nope", None, str(doc), 3),
    ]
    assert report["citations"][1]["declared"] is None
    assert report["citations"][0]["declared"] == {
        "file": str(doc), "line": 3, "type": "Claim", "topic": "A",
    }
    empty = tmp_path / "e.md"
    empty.write_text("# D\n\n**Claim (A):** a.\n", encoding="utf-8")
    assert json.loads(run(str(empty), "refs", "--json").stdout) == {
        "sites": 0, "resolved": 0, "citations": [],
    }


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_refs_text_marks_a_target_that_binds_to_no_node(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """refs text is unchanged except that a target binding to no declared node ends in
    '  [unresolved]' (its row stays one line); a resolved one is unmarked."""
    ws = _cite_workspace(tmp_path)
    proc = run(".", "refs", cwd=ws)
    assert (proc.returncode, proc.stderr) == (0, "")
    rows = proc.stdout.splitlines()
    assert "@DUP  (1 citations)  [unresolved]" in rows
    assert "@claim:gone  (1 citations)  [unresolved]" in rows
    assert "@claim:alpha-thesis  (3 citations)" in rows
    assert "@claim:two  (1 citations)" in rows
    # a.md#@claim:one is good; b.md#@claim:one and nofile.md#@claim:one are not
    assert "@claim:one  (3 citations)  [2 unresolved]" in rows
    assert [r for r in rows if "[unresolved]" in r and not r.startswith("@")] == []
    assert sum("[unresolved]" in r for r in rows) == 2
    assert sum("unresolved]" in r for r in rows) == 3


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_refs_text_marks_a_site_naming_the_wrong_or_an_uncompiled_file(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """Regression: a file-qualified citation naming the wrong file or a file not compiled
    folds into its node's refs row, so the row ends in '[N unresolved]' for the N sites
    refs --json gives resolved null; rows with no such site are unmarked. Workspace and
    single file, and a row mixing a good and a bad site."""
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "a.md").write_text(
        "# A\n\n**Claim (One):** First.\n\n"
        "**Claim (Two):** Second. [-> b.md#@claim:one (supports)]\n",
        encoding="utf-8",
    )
    (ws / "b.md").write_text(
        "# B\n\n**Claim (Three):** Third. [-> @claim:two (supports)]\n", encoding="utf-8"
    )
    proc = run(".", "refs", cwd=ws)
    assert (proc.returncode, proc.stderr) == (0, "")
    assert proc.stdout == (
        "@claim:one  (1 citations)  [1 unresolved]\n"
        "    line 5  ← @claim:two\n"
        "@claim:two  (1 citations)\n"
        "    line 3  ← @claim:three\n"
    )
    report = json.loads(run(".", "refs", "--json", cwd=ws).stdout)
    assert [(c["target"], c["resolved"]) for c in report["citations"]] == [
        ("b.md#@claim:one", None),
        ("@claim:two", "@claim:two"),
    ]

    doc = tmp_path / "t.md"
    doc.write_text(
        "# D\n\n**Claim (A):** a [-> @claim:b (supports)] [-> x.md#@claim:b (supports)] "
        "[-> t.md#@claim:b (supports)].\n\n**Claim (B):** b.\n",
        encoding="utf-8",
    )
    proc = run("t.md", "refs", cwd=tmp_path)
    assert proc.stdout == (
        "@claim:b  (3 citations)  [1 unresolved]\n"
        "    line 3  ← @claim:a\n"
        "    line 3  ← @claim:a\n"
        "    line 3  ← @claim:a\n"
    )
    report = json.loads(run("t.md", "refs", "--json", cwd=tmp_path).stdout)
    assert [c["resolved"] for c in report["citations"]].count(None) == 1


_SAME_LINE_PARSER = """\
from prosedag.ir import GraphIR, NodeAttr


def _attr(path):
    return NodeAttr(type="Claim", topic="T", lead_sentence="t.", source_file=path)


def parse(doc_path, config=None):
    attrs = {n: _attr(doc_path) for n in ("@claim:a", "@claim:t", "@claim:z")}
    # two sources cite one target on one line, the later source first
    refs = {"@claim:t": [(3, "@claim:z"), (3, "@claim:a")]}
    return GraphIR(set(attrs), [], attrs, refs, [])
"""


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_refs_json_orders_sites_sharing_file_line_and_target_by_source(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """Regression: refs --json orders by file, line, source, target; two sites with one
    file, line and target and different sources, inserted in reverse, sort by source."""
    (tmp_path / "samelineparser.py").write_text(_SAME_LINE_PARSER, encoding="utf-8")
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "x.md").write_text("x\n", encoding="utf-8")
    env = {"PYTHONPATH": os.pathsep.join([str(tmp_path), str(ROOT)])}
    proc = run("--parser", "samelineparser", "d", "refs", "--json", cwd=tmp_path, env=env)
    assert (proc.returncode, proc.stderr) == (0, "")
    report = json.loads(proc.stdout)
    assert [(c["line"], c["source"], c["target"]) for c in report["citations"]] == [
        (3, "@claim:a", "@claim:t"),
        (3, "@claim:z", "@claim:t"),
    ]


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_check_counts_citations_without_failing(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """check --json gains citations {sites, resolved} after edges; the text gains
    'Citations:' after the Orphans block. Information only: a single file with an
    untyped citation of an unknown target still exits 0 with resolved < sites."""
    clean = tmp_path / "clean.md"
    clean.write_text("# D\n\n**Claim (A):** a. [-> @claim:b (supports)]\n\n**Claim (B):** b.\n",
                     encoding="utf-8")
    proc = run(str(clean), "check")
    assert (proc.returncode, proc.stderr) == (0, "")
    assert proc.stdout.splitlines()[:4] == [
        "=== Audit (2 nodes, 1 edges) ===",
        "Cycles:        [PASS] 0",
        "Orphans:       [PASS] 0",
        "Citations:     [INFO] 1 sites, 1 resolved (refs --json lists each)",
    ]
    report = json.loads(run(str(clean), "check", "--json").stdout)
    keys = list(report)
    assert report["citations"] == {"sites": 1, "resolved": 1}
    assert keys.index("citations") == keys.index("edges") + 1

    unknown = tmp_path / "unknown.md"
    unknown.write_text(
        "# D\n\n**Claim (A):** a [-> @claim:nope].\n\n**Claim (B):** b. [-> @claim:a (supports)]\n",
        encoding="utf-8",
    )
    proc = run(str(unknown), "check")
    assert (proc.returncode, proc.stderr) == (0, "")
    assert "Citations:     [INFO] 2 sites, 1 resolved (refs --json lists each)\n" in proc.stdout
    proc = run(str(unknown), "check", "--json")
    assert proc.returncode == 0
    assert json.loads(proc.stdout)["citations"] == {"sites": 2, "resolved": 1}

    ws = _cite_workspace(tmp_path)
    proc = run(".", "check", cwd=ws)
    assert proc.returncode == 1  # other findings; the citation line is not one
    lines = proc.stdout.splitlines()
    # after the Orphans block (its IDs included), before the other findings
    assert lines[2:5] == [
        "Orphans:       [FAIL] 1",
        "  @claim:one",
        "Citations:     [INFO] 9 sites, 5 resolved (refs --json lists each)",
    ]
    report = json.loads(run(".", "check", "--json", cwd=ws).stdout)
    assert report["citations"] == {"sites": 9, "resolved": 5}
    assert not any("itation" in f["code"] for f in report["findings"])


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_check_citation_count_with_an_empty_parser(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """A parser that records no refs: 0 sites, 0 resolved, in text and --json."""
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "x.md").write_text("x\n", encoding="utf-8")
    proc = _empty_parser_run(run, tmp_path, "d", "check", "--json")
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["citations"] == {"sites": 0, "resolved": 0}
    proc = _empty_parser_run(run, tmp_path, "d", "check")
    audit = _EMPTY_AUDIT + "Files without nodes: [INFO] 1\n  d/x.md\n"
    assert (proc.returncode, proc.stdout) == (0, audit), proc.stderr
    proc = _empty_parser_run(run, tmp_path, "d", "refs", "--json")
    assert json.loads(proc.stdout) == {"sites": 0, "resolved": 0, "citations": []}


def test_check_text_lists_orphan_ids(tmp_path: Path) -> None:
    """Text-mode check names the isolated nodes, not only their count."""
    path = tmp_path / "t.md"
    path.write_text("# Doc\n\n**Claim (Lonely):** alone.\n", encoding="utf-8")
    proc = _run_package_inproc(str(path), "check")
    assert proc.returncode == 1
    assert "Orphans:       [FAIL] 1\n  @claim:lonely\n" in proc.stdout


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc])
@pytest.mark.parametrize("command", [["check"], ["check", "--json"], ["cycles"]])
def test_gates_warn_without_failing_on_zero_nodes(
    tmp_path: Path, run: Callable[..., subprocess.CompletedProcess[str]], command: list[str]
) -> None:
    """A document with no nodes must not pass a gate silently (P2 [verdict-integrity])."""
    path = tmp_path / "t.md"
    path.write_text("# Doc\n\n*Decision (auth):* in emphasis.\n", encoding="utf-8")
    proc = run(str(path), *command)
    assert proc.returncode == 0
    assert "Warning: no nodes found." in proc.stderr
    if command == ["cycles"]:
        assert proc.stdout == "DAG: yes (0 cycles)\n"
    elif "--json" in command:
        assert json.loads(proc.stdout)["nodes"] == 0
    else:
        assert proc.stdout.startswith("=== Audit (0 nodes, 0 edges) ===")


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc])
@pytest.mark.parametrize(
    ("command", "returncode", "stdout_start"),
    [("check", 1, "=== Workspace Audit (2 files, 1 nodes, 0 edges) ==="), ("cycles", 0, "DAG: yes (0 cycles)")],
)
def test_gates_count_zero_nodes_over_the_whole_workspace(
    tmp_path: Path,
    run: Callable[..., subprocess.CompletedProcess[str]],
    command: str,
    returncode: int,
    stdout_start: str,
) -> None:
    """One file with no node, beside a file with one, draws no warning."""
    (tmp_path / "a.md").write_text("**Claim (A):** a.\n", encoding="utf-8")
    (tmp_path / "b.md").write_text("Plain prose.\n", encoding="utf-8")
    proc = run(str(tmp_path), command)
    assert (proc.returncode, proc.stderr) == (returncode, "")
    assert proc.stdout.startswith(stdout_start)


def test_check_does_not_warn_when_nodes_exist() -> None:
    proc = _run_package_inproc(str(DEMO), "check")
    assert proc.stdout.startswith("=== Audit (")
    assert "Warning: no nodes found." not in proc.stderr


# The line-splitting parts of an odd file name: a line feed alone, and a line feed,
# the byte 0xff, a carriage return and U+2028 at once.
_ODD_BREAKS = {"lf": "\n", "mixed": f"\n{_FF}\r\u2028"}


def _write_odd_workspace(root: Path, files: dict[str, str], breaks: str) -> None:
    """files under root/ws, '{b}' in a name replaced by breaks."""
    (root / "ws").mkdir(parents=True)
    for name, text in files.items():
        (root / "ws" / name.format(b=breaks)).write_text(text, encoding="utf-8")


def _assert_odd_name_is_its_twin(
    runner: Callable[..., subprocess.CompletedProcess[str]],
    tmp_path: Path,
    files: dict[str, str],
    breaks: str,
    *command: str,
) -> subprocess.CompletedProcess[bytes]:
    """command on a workspace whose names hold breaks gives, byte for byte, what it
    gives on the twin whose names hold their character references; the odd result."""
    from prosedag.linter import _one_line

    _write_odd_workspace(tmp_path / "odd", files, breaks)
    _write_odd_workspace(tmp_path / "twin", files, _one_line(breaks))
    odd = _run_bytes_inproc(runner, "ws", *command, cwd=tmp_path / "odd")
    twin = _run_bytes_inproc(runner, "ws", *command, cwd=tmp_path / "twin")
    assert (odd.returncode, odd.stdout, odd.stderr) == (
        twin.returncode,
        twin.stdout,
        twin.stderr,
    ), command
    return odd


def _json_strings(value: Any) -> list[str]:
    """Every string in a decoded JSON value."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for k, v in value.items() for s in (k, *_json_strings(v))]
    if isinstance(value, list):
        return [s for item in value for s in _json_strings(item)]
    return []


_DANGLING_SITE_FILES = {
    "we{b}ird.md": "See [-> @claim:gone].\n\n**Claim (A):** a [-> @claim:nope].\n",
    "b.md": "**Claim (B):** b.\n",
}


_PROVENANCE_SITE_FILES = {
    "we{b}ird.md": "**Claim (A):** a.\n",
    "ro{b}ot.md": "See [-> other.md#@claim:a].\n",
    "b.md": "**Claim (B):** b [-> other.md#@claim:a].\n",
    "other.md": "**Claim (C):** c.\n",
}


@pytest.mark.parametrize("breaks", list(_ODD_BREAKS))
@pytest.mark.parametrize("runner", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_line_break_in_a_file_name_stays_on_one_check_line(
    runner: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path, breaks: str
) -> None:
    """Regression: check's 'Dangling refs:' site, in a node and at a document's
    root, and its 'Provenance:' line write each line-splitting character of a file name
    as a character reference, as the lint and 'Error:' lines do."""
    dangling = _assert_odd_name_is_its_twin(
        runner, tmp_path / "dangling", _DANGLING_SITE_FILES, _ODD_BREAKS[breaks], "check"
    ).stdout
    provenance = _assert_odd_name_is_its_twin(
        runner, tmp_path / "prov", _PROVENANCE_SITE_FILES, _ODD_BREAKS[breaks], "check"
    ).stdout
    if breaks == "lf":
        assert b"\n  @claim:gone  (ws/we&#10;ird.md:1)\n" in dangling, dangling
        assert b"\n  @claim:nope  (ws/we&#10;ird.md:3 \xe2\x86\x90 @claim:a)\n" in dangling
        assert b"defined in 'ws/we&#10;ird.md'  (ws/ro&#10;ot.md:root:1)\n" in provenance
        assert b"defined in 'ws/we&#10;ird.md'  (@claim:b:1)\n" in provenance, provenance
    else:
        escaped = b"&#10;\\udcff&#13;&#8232;"
        assert b"  @claim:gone  (ws/we" + escaped + b"ird.md:1)\n" in dangling, dangling
        assert b"  (ws/ro" + escaped + b"ot.md:root:1)\n" in provenance, provenance


@pytest.mark.parametrize("runner", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_check_json_keeps_a_line_break_in_a_file_name(
    runner: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """Regression: only the text escapes the name; check --json keeps it raw."""
    for files in (_DANGLING_SITE_FILES, _PROVENANCE_SITE_FILES):
        root = tmp_path / str(len(files))
        _write_odd_workspace(root, files, "\n")
        proc = runner("ws", "check", "--json", cwd=root)
        strings = _json_strings(json.loads(proc.stdout))
        assert any("we\nird.md" in s for s in strings), strings
        assert not any("&#10;" in s for s in strings), strings


_ROOT_EDGE_FILES = {
    "we{b}ird.md": (
        "See [-> @claim:a (supports)] and [-> @claim:zz (supports)].\n\n"
        "**Claim (A):** a [-> @claim:zz (supports)].\n"
    ),
}


@pytest.mark.parametrize("breaks", list(_ODD_BREAKS))
@pytest.mark.parametrize("runner", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_line_break_in_a_root_pseudo_node_stays_on_one_line(
    runner: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path, breaks: str
) -> None:
    """Regression: the '<file>:root' pseudo-node in the refs site line, the
    edges source column (the escaped name is what is padded) and check's 'Orphan
    edges:' line writes each line-splitting character as a character reference."""
    from prosedag.linter import _one_line

    pseudo = f"ws/we{_one_line(_ODD_BREAKS[breaks])}ird.md:root"
    printed = pseudo.encode("utf-8", "backslashreplace")
    check = _assert_odd_name_is_its_twin(
        runner, tmp_path / "check", _ROOT_EDGE_FILES, _ODD_BREAKS[breaks], "check"
    ).stdout
    assert b"\n  " + printed + b" \xe2\x86\x92(supports)\xe2\x86\x92 @claim:zz: " in check
    refs = _assert_odd_name_is_its_twin(
        runner, tmp_path / "refs", _ROOT_EDGE_FILES, _ODD_BREAKS[breaks], "refs"
    ).stdout
    assert b"\n    line 1  \xe2\x86\x90 " + printed + b"\n" in refs, refs

    # edges is checked against the written-out table rather than a twin.
    _write_odd_workspace(tmp_path / "edges", _ROOT_EDGE_FILES, _ODD_BREAKS[breaks])
    proc = _run_bytes_inproc(runner, "ws", "edges", cwd=tmp_path / "edges")
    expected = "\n".join(
        [
            f"{'Source':<35} {'Relation':<16} Target",
            "-" * 75,
            f"{pseudo:<35} --(supports)--> @claim:a",
            f"{pseudo:<35} --(supports)--> @claim:zz",
            f"{'@claim:a':<35} --(supports)--> @claim:zz",
            "",
        ]
    )
    assert (proc.returncode, proc.stderr) == (0, b""), proc.stderr
    assert proc.stdout == expected.encode("utf-8", "backslashreplace"), proc.stdout


@pytest.mark.parametrize("runner", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_json_keeps_a_line_break_in_a_root_pseudo_node(
    runner: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """Regression: only the text escapes the pseudo-node; check --json and
    export --format json keep the raw name."""
    _write_odd_workspace(tmp_path, _ROOT_EDGE_FILES, "\n")
    for command in (["check", "--json"], ["export", "--format", "json"]):
        strings = _json_strings(json.loads(runner("ws", *command, cwd=tmp_path).stdout))
        assert "ws/we\nird.md:root" in strings, (command, strings)
        assert not any("&#10;" in s for s in strings), (command, strings)


_UNWRITABLE_LABEL_PARSER = """\
import os

from prosedag.ir import GraphIR, NodeAttr


class Boom:
    def __str__(self):
        raise RuntimeError("boom")


class Bye:
    def __str__(self):
        raise SystemExit(3)


def parse(doc_path, config=None):
    case = os.environ["LABEL_CASE"]
    topics = {"@claim:a": "A", "@claim:b": "B", "@claim:c": "C"}
    lead, rel = "s.", "supports"
    if case == "topic":
        topics["@claim:a"] = Boom()
    elif case == "lead":
        topics["@claim:a"], lead = None, Boom()
    elif case == "digits":
        topics["@claim:a"] = 10**5000
    elif case == "relation":
        rel = Boom()
    elif case == "first":
        topics["@claim:b"] = topics["@claim:c"] = rel = Boom()
    elif case == "exit":
        topics["@claim:a"] = Bye()
    attrs = {
        nid: NodeAttr(type="Claim", topic=topic, lead_sentence=lead)
        for nid, topic in topics.items()
    }
    return GraphIR(set(attrs), [("@claim:a", "@claim:b", rel)], attrs)
"""


def _int_digits_message() -> str:
    """The interpreter's own message for str() of an int past its digit limit."""
    try:
        str(10**5000)
    except ValueError as e:
        return str(e)
    raise AssertionError("str(10**5000) did not raise")


@pytest.mark.parametrize("runner", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_mermaid_export_reports_a_label_with_no_str(
    runner: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """Regression: a label value or relation whose str() raises is one 'Export error:'
    line, nothing on stdout, exit 1, naming the first such value in output order; a
    SystemExit from __str__ propagates."""
    (tmp_path / "label_parser.py").write_text(_UNWRITABLE_LABEL_PARSER, encoding="utf-8")
    (tmp_path / "a.md").write_text("**Claim (A):** a.\n", encoding="utf-8")
    path = os.pathsep.join([str(tmp_path), str(ROOT)])
    label = "Export error: cannot write the label of '@claim:a': "
    relation = "Export error: cannot write the relation of '@claim:a' -> '@claim:b': "
    cases = {
        "topic": label + "RuntimeError: boom",
        "lead": label + "RuntimeError: boom",
        "digits": label + "ValueError: " + _int_digits_message(),
        "relation": relation + "RuntimeError: boom",
        "first": "Export error: cannot write the label of '@claim:b': RuntimeError: boom",
    }
    commands = [
        ["export"],
        ["export", "--format", "mermaid"],
        ["export", "--format", "prosedag.formatters.mermaid:format_mermaid"],
    ]
    for command in commands:
        for case, line in cases.items():
            env = {"PYTHONPATH": path, "LABEL_CASE": case}
            proc = runner("--parser", "label_parser", "a.md", *command, cwd=tmp_path, env=env)
            assert (proc.returncode, proc.stdout, proc.stderr) == (1, "", line + "\n"), (
                command, case, proc.stderr,
            )
        env = {"PYTHONPATH": path, "LABEL_CASE": "exit"}
        proc = runner("--parser", "label_parser", "a.md", *command, cwd=tmp_path, env=env)
        assert (proc.returncode, proc.stdout, proc.stderr) == (3, "", ""), (command, proc)
        env = {"PYTHONPATH": path, "LABEL_CASE": "none"}
        proc = runner("--parser", "label_parser", "a.md", *command, cwd=tmp_path, env=env)
        assert (proc.returncode, proc.stderr) == (0, ""), (command, proc.stderr)
        assert '    claim_a["A"]' in proc.stdout.splitlines(), proc.stdout


@pytest.mark.parametrize("runner", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_mermaid_export_draws_one_box_per_node(
    runner: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """Regression: export --format mermaid gives one node line per
    graph node (S15 [data-model]), not one more per alias, on samples/argument.md (which
    declares aliases) and on a small document; a cited alias is drawn as its node's box."""
    def lines(doc: Path) -> list[str]:
        proc = runner(str(doc), "export", "--format", "mermaid")
        assert (proc.returncode, proc.stderr) == (0, ""), proc.stderr
        return proc.stdout.splitlines()

    def boxes(doc: Path) -> list[str]:
        return [line for line in lines(doc) if line.endswith('"]')]

    exported = json.loads(runner(str(DEMO), "export", "--format", "json").stdout)
    assert len(exported["attrs"]) > len(exported["nodes"])  # the sample has an alias
    assert len(boxes(DEMO)) == len(exported["nodes"]), boxes(DEMO)
    doc = tmp_path / "a.md"
    doc.write_text(
        "**Risk (Outage) [@R-7]:** o.\n\n**Claim (Backup):** b [-> @R-7 (mitigates)].\n",
        encoding="utf-8",
    )
    assert boxes(doc) == ['    risk_outage["Outage"]', '    claim_backup["Backup"]']
    assert '    claim_backup -- "mitigates" --> risk_outage' in lines(doc)


_MERMAID_PLUGIN = """\
from prosedag.formatters.mermaid import format_mermaid


def fmt(ir, **kwargs):
    return format_mermaid(ir)
"""


@pytest.mark.parametrize("runner", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_plugin_formatter_line_keeps_a_mermaid_label_error(
    runner: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """Regression: a plugin formatter that raises the mermaid label error keeps
    the plugin line, 'Export error: formatter '<name>' failed: ...'."""
    (tmp_path / "label_parser.py").write_text(_UNWRITABLE_LABEL_PARSER, encoding="utf-8")
    (tmp_path / "mermaid_plugin.py").write_text(_MERMAID_PLUGIN, encoding="utf-8")
    (tmp_path / "a.md").write_text("**Claim (A):** a.\n", encoding="utf-8")
    env = {"PYTHONPATH": os.pathsep.join([str(tmp_path), str(ROOT)]), "LABEL_CASE": "topic"}
    proc = runner(
        "--parser", "label_parser", "a.md", "export", "--format", "mermaid_plugin:fmt",
        cwd=tmp_path, env=env,
    )
    assert (proc.returncode, proc.stdout) == (1, ""), proc.stderr
    assert proc.stderr == (
        "Export error: formatter 'mermaid_plugin:fmt' failed: MermaidLabelError: "
        "cannot write the label of '@claim:a': RuntimeError: boom\n"
    )


# A line feed, a carriage return and U+2028 in a file name.
_NAME_BREAKS = {"lf": "\n", "cr": "\r", "ls": "\u2028"}


_DUPLICATE_SITE_CASES = {
    "cross-file": {"we{b}ird.md": "**Claim (A):** a.\n", "b.md": "**Claim (A):** b.\n"},
    "in-file": {"we{b}ird.md": "**Claim (A):** a.\n\n**Claim (A):** b.\n"},
    "alias": {"q{b}q.md": "**Claim (Q):** q.\n", "a.md": "**Claim (A) [@claim:q]:** a.\n"},
}


@pytest.mark.parametrize("case", list(_DUPLICATE_SITE_CASES))
@pytest.mark.parametrize("breaks", list(_NAME_BREAKS))
@pytest.mark.parametrize("runner", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_line_break_in_a_file_name_stays_on_one_duplicate_line(
    runner: Callable[..., subprocess.CompletedProcess[str]],
    tmp_path: Path,
    breaks: str,
    case: str,
) -> None:
    """Regression: the E_DUPLICATE_NODE_ID 'Generated by:' site writes a line break in
    the file name as a character reference, so check and chain print exactly what the
    twin whose name holds the reference prints."""
    files = _DUPLICATE_SITE_CASES[case]
    commands = [["check"], ["chain"]] if case == "cross-file" else [["check"]]
    for command in commands:
        root = tmp_path / command[0]
        proc = _assert_odd_name_is_its_twin(runner, root, files, _NAME_BREAKS[breaks], *command)
        assert (proc.returncode, proc.stdout) == (1, b""), proc.stderr
        name = next(iter(files)).format(b={"lf": "&#10;", "cr": "&#13;", "ls": "&#8232;"}[breaks])
        topic = "Q" if case == "alias" else "A"
        assert f"\n  - '{topic}' (ws/{name}:1)\n".encode() in proc.stderr, proc.stderr
        assert len(proc.stderr.splitlines()) == 5, proc.stderr


@pytest.mark.parametrize("breaks", list(_NAME_BREAKS))
@pytest.mark.parametrize("runner", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_line_break_in_a_root_pseudo_node_stays_on_one_chain_line(
    runner: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path, breaks: str
) -> None:
    """Regression: chain writes a '<file>:root' pseudo-node's line break as a
    character reference, as edges does; the rest of the line is unchanged."""
    from prosedag.linter import _one_line

    brk = _NAME_BREAKS[breaks]
    (tmp_path / "w").mkdir()
    (tmp_path / "w" / f"we{brk}ird.md").write_text(
        "See [-> @claim:a (supports)].\n\n**Claim (A):** a.\n", encoding="utf-8"
    )
    proc = _run_bytes_inproc(runner, "w", "chain", cwd=tmp_path)
    assert (proc.returncode, proc.stderr) == (0, b""), proc.stderr
    assert proc.stdout == (
        "Longest path (2 nodes):\n"
        f"  1. w/we{_one_line(brk)}ird.md:root [] — \n"
        "  2. @claim:a [Claim] — A\n"
    ).encode()


@pytest.mark.parametrize("breaks", list(_NAME_BREAKS))
@pytest.mark.parametrize("runner", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_line_break_in_a_topic_stays_on_one_chain_line(
    runner: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path, breaks: str
) -> None:
    """chain writes a line break in a topic, here from character references, as a
    character reference. A line feed or carriage return is a space in the topic
    itself (S4 [header-grammar])."""
    from prosedag.linter import _one_line

    brk = _NAME_BREAKS[breaks]
    refs = "".join(f"&#{ord(c)};" for c in brk)
    (tmp_path / "doc.md").write_text(
        f"**Claim (a{refs}b):** x [-> @claim:c (supports)].\n\n**Claim (C):** c.\n",
        encoding="utf-8",
    )
    proc = _run_bytes_inproc(runner, "doc.md", "chain", cwd=tmp_path)
    assert (proc.returncode, proc.stderr) == (0, b""), proc.stderr
    assert proc.stdout == (
        "Longest path (2 nodes):\n"
        f"  1. @claim:a-b [Claim] — a{' ' if brk in (chr(10), chr(13)) else _one_line(brk)}b\n"
        "  2. @claim:c [Claim] — C\n"
    ).encode()


_ODD_ATTR_PARSER = """\
from prosedag.ir import GraphIR, NodeAttr


class Odd:
    def __str__(self):
        return "od\\nd"


def parse(doc_path, config=None):
    attrs = {
        "@claim:a": NodeAttr(type=Odd(), topic=Odd()),
        "@claim:b": NodeAttr(type="Cl\\u2028aim", topic=7),
        "@claim:c": NodeAttr(type=None, topic=("x\\ry",)),
    }
    edges = [("@claim:a", "@claim:b", "supports"), ("@claim:b", "@claim:c", "supports")]
    return GraphIR(set(attrs), edges, attrs)
"""


@pytest.mark.parametrize("runner", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_chain_writes_a_plugin_type_and_topic_on_one_line(
    runner: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """A --parser module's type or topic need not be a str, and either may hold a line
    break: chain formats each, then writes it on the entry's line."""
    (tmp_path / "odd_attr_parser.py").write_text(_ODD_ATTR_PARSER, encoding="utf-8")
    (tmp_path / "doc.md").write_text("x\n", encoding="utf-8")
    env = {"PYTHONPATH": os.pathsep.join([str(tmp_path), str(ROOT)])}
    proc = runner("--parser", "odd_attr_parser", "doc.md", "chain", cwd=tmp_path, env=env)
    assert (proc.returncode, proc.stderr) == (0, ""), proc.stderr
    assert proc.stdout == (
        "Longest path (3 nodes):\n"
        "  1. @claim:a [od&#10;d] — od&#10;d\n"
        "  2. @claim:b [Cl&#8232;aim] — 7\n"
        "  3. @claim:c [None] — ('x\\ry',)\n"
    )


@pytest.mark.parametrize("cites", ["@claim:c, @claim:b", "@claim:b, @claim:c"])
@pytest.mark.parametrize("runner", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_chain_tie_break_is_the_smallest_id_sequence(
    runner: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path, cites: str
) -> None:
    """Regression (#21): on a diamond, chain prints the path with the smallest node-ID
    sequence, whatever the order of the targets inside the citation."""
    (tmp_path / "doc.md").write_text(
        f"**Claim (A):** a [-> {cites} (supports)].\n\n"
        "**Claim (B):** b [-> @claim:d (supports)].\n\n"
        "**Claim (C):** c [-> @claim:d (supports)].\n\n"
        "**Claim (D):** d.\n",
        encoding="utf-8",
    )
    proc = runner("doc.md", "chain", cwd=tmp_path)
    assert (proc.returncode, proc.stderr) == (0, ""), proc.stderr
    assert proc.stdout == (
        "Longest path (3 nodes):\n"
        "  1. @claim:a [Claim] — A\n"
        "  2. @claim:b [Claim] — B\n"
        "  3. @claim:d [Claim] — D\n"
    )


@pytest.mark.parametrize("target", ["@AMB", "@ghost"])
@pytest.mark.parametrize("runner", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_chain_shows_an_ambiguous_alias_without_type_or_topic(
    runner: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path, target: str
) -> None:
    """Regression: an alias two nodes declare binds to neither
    (FR2 [id-collision]), so chain shows it as it shows an unknown target, not with the
    type and topic of a node that declares it."""
    (tmp_path / "doc.md").write_text(
        "**Decision (D) [@AMB]:** d.\n\n"
        "**Decision (E) [@AMB]:** e.\n\n"
        f"**Claim (C):** c [-> {target} (supports)].\n",
        encoding="utf-8",
    )
    proc = runner("doc.md", "chain", cwd=tmp_path)
    assert (proc.returncode, proc.stderr) == (0, ""), proc.stderr
    assert proc.stdout == (
        "Longest path (2 nodes):\n"
        "  1. @claim:c [Claim] — C\n"
        f"  2. {target} [] — \n"
    )


_BROKEN_MESSAGE_PARSER = """\
import os

from prosedag.ir import GraphIR, NodeAttr


class Boom:
    def __str__(self):
        raise RuntimeError(os.environ["BOOM"])


def parse(doc_path, config=None):
    case = os.environ["LABEL_CASE"]
    a = "@claim:a" + (os.environ["BOOM"] if case == "id" else "")
    topics = {a: Boom() if case in ("label", "id") else "A", "@claim:b": "B"}
    rel = Boom() if case == "relation" else "supports"
    attrs = {nid: NodeAttr(type="Claim", topic=t, lead_sentence="s.") for nid, t in topics.items()}
    return GraphIR(set(attrs), [(a, "@claim:b", rel)], attrs)
"""


_BROKEN_MESSAGE_FORMATTER = """\
import os

from prosedag.formatters.mermaid import format_mermaid


def fmt(ir):
    raise RuntimeError(os.environ["BOOM"])


def mer(ir):
    return format_mermaid(ir)
"""


@pytest.mark.parametrize("breaks", list(_NAME_BREAKS))
@pytest.mark.parametrize("runner", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_export_error_writes_an_exception_message_on_one_line(
    runner: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path, breaks: str
) -> None:
    """Regression: the 'Export error:' line for a mermaid label or relation that cannot
    be written, and for a failing plugin formatter, writes the exception's message as
    _one_line does: one stderr line."""
    from prosedag.linter import _one_line

    brk = _NAME_BREAKS[breaks]
    boom, ref = f"bo{brk}om", _one_line(f"bo{brk}om")
    (tmp_path / "p62parser.py").write_text(_BROKEN_MESSAGE_PARSER, encoding="utf-8")
    (tmp_path / "p62fmt.py").write_text(_BROKEN_MESSAGE_FORMATTER, encoding="utf-8")
    (tmp_path / "a.md").write_text("**Claim (A):** a.\n", encoding="utf-8")
    label = f"Export error: cannot write the label of '@claim:a': RuntimeError: {ref}"
    relation = (
        "Export error: cannot write the relation of '@claim:a' -> '@claim:b': "
        f"RuntimeError: {ref}"
    )
    plugin = f"Export error: formatter 'p62fmt:fmt' failed: RuntimeError: {ref}"
    plugin_label = "Export error: formatter 'p62fmt:mer' failed: MermaidLabelError: " + (
        label.removeprefix("Export error: ")
    )
    cases = [
        ("label", [], label),
        ("relation", [], relation),
        ("id", [], label.replace("'@claim:a'", f"'@claim:a{ref}'")),
        ("none", ["--format", "p62fmt:fmt"], plugin),
        ("label", ["--format", "p62fmt:mer"], plugin_label),
    ]
    for case, options, line in cases:
        env = {
            "PYTHONPATH": os.pathsep.join([str(tmp_path), str(ROOT)]),
            "LABEL_CASE": case,
            "BOOM": boom,
        }
        proc = runner("--parser", "p62parser", "a.md", "export", *options, cwd=tmp_path, env=env)
        assert (proc.returncode, proc.stdout, proc.stderr) == (1, "", line + "\n"), (
            case, options, proc.stderr,
        )


# A formatter that raises, bound to a name that holds the line break in BRK.
_BROKEN_NAME_FORMATTER = """\
import os


def _boom(ir):
    raise RuntimeError("boom")


globals()["bo" + os.environ["BRK"] + "om"] = _boom
"""


_FORMAT_VALUE_KINDS = {
    "unknown": "me{b}rmaid",
    "unloadable": "no{b}mod:fmt",
    "plugin": "p69fmt:bo{b}om",
}


@pytest.mark.parametrize("kind", list(_FORMAT_VALUE_KINDS))
@pytest.mark.parametrize("breaks", list(_NAME_BREAKS))
@pytest.mark.parametrize("runner", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_format_value_stays_on_one_export_error_line(
    runner: Callable[..., subprocess.CompletedProcess[str]],
    tmp_path: Path,
    breaks: str,
    kind: str,
) -> None:
    """Regression: the 'Export error:' line for an unknown, an unloadable or a failing
    --format value writes a line break in that value as _one_line does: one stderr
    line."""
    from prosedag.linter import _one_line

    brk = _NAME_BREAKS[breaks]
    value, written = (_FORMAT_VALUE_KINDS[kind].format(b=b) for b in (brk, _one_line(brk)))
    line = {
        "unknown": f"Unknown format '{written}'. Built-ins: json, mermaid, and markdown in the export command. "
        "Or pass a module path: 'pkg.module:function'.",
        "unloadable": f"cannot load formatter '{written}': ModuleNotFoundError: "
        f"No module named {'no' + brk + 'mod'!r}",
        "plugin": f"formatter '{written}' failed: RuntimeError: boom",
    }[kind]
    (tmp_path / "p69fmt.py").write_text(_BROKEN_NAME_FORMATTER, encoding="utf-8")
    (tmp_path / "a.md").write_text("**Claim (A):** a.\n", encoding="utf-8")
    env = {"PYTHONPATH": os.pathsep.join([str(tmp_path), str(ROOT)]), "BRK": brk}
    proc = runner("a.md", "export", "--format", value, cwd=tmp_path, env=env)
    assert (proc.returncode, proc.stdout, proc.stderr) == (
        1, "", f"Export error: {line}\n"
    ), proc.stderr


# Formatters whose output cannot be turned into text.
_UNPRINTABLE_OUTPUT_FORMATTER = """\
class Boom:
    def __str__(self):
        raise RuntimeError("boom")


class BoomStr(str):
    def __str__(self):
        raise RuntimeError("boom")


class IntStr:
    def __str__(self):
        return 1


def ret_obj(ir):
    return Boom()


def ret_str_subclass(ir):
    return BoomStr("x")


def ret_non_string(ir):
    return IntStr()
"""


_UNPRINTABLE_OUTPUTS = {
    "obj": "RuntimeError: boom",
    "str_subclass": "RuntimeError: boom",
    "non_string": "TypeError: __str__ returned non-string (type int)",
}


@pytest.mark.parametrize("kind", list(_UNPRINTABLE_OUTPUTS))
@pytest.mark.parametrize("runner", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_formatter_output_whose_str_raises_gets_one_export_error_line(
    runner: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path, kind: str
) -> None:
    """Regression: a plugin formatter whose output's str() raises gets the 'formatter
    ... failed:' line and exit 1, not a traceback."""
    (tmp_path / "p69fmt.py").write_text(_UNPRINTABLE_OUTPUT_FORMATTER, encoding="utf-8")
    (tmp_path / "a.md").write_text("**Claim (A):** a.\n", encoding="utf-8")
    env = {"PYTHONPATH": os.pathsep.join([str(tmp_path), str(ROOT)])}
    name = f"p69fmt:ret_{kind}"
    proc = runner("a.md", "export", "--format", name, cwd=tmp_path, env=env)
    assert (proc.returncode, proc.stdout, proc.stderr) == (
        1, "", f"Export error: formatter '{name}' failed: {_UNPRINTABLE_OUTPUTS[kind]}\n"
    ), proc.stderr


# Line breaks the parser keeps in a topic (it folds \n and \r to a space).
_TOPIC_BREAKS = {"ls": "\u2028", "ps": "\u2029", "nel": "\x85"}


@pytest.mark.parametrize("breaks", list(_TOPIC_BREAKS))
@pytest.mark.parametrize("runner", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_line_break_in_a_topic_stays_on_one_duplicate_line(
    runner: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path, breaks: str
) -> None:
    """Regression: the E_DUPLICATE_NODE_ID 'Generated by:' site writes a line break in
    the topic as a character reference: the message keeps its five lines."""
    from prosedag.linter import _one_line

    brk = _TOPIC_BREAKS[breaks]
    (tmp_path / "t").mkdir()
    for name in ("x.md", "y.md"):
        (tmp_path / "t" / name).write_text(f"**Claim (A{brk}B):** a.\n", encoding="utf-8")
    proc = runner("t", "check", cwd=tmp_path)
    topic = f"A{_one_line(brk)}B"
    assert (proc.returncode, proc.stdout, proc.stderr) == (
        1,
        "",
        "E_DUPLICATE_NODE_ID: Colliding ID '@claim:a-b'\n"
        "Generated by:\n"
        f"  - '{topic}' (t/x.md:1)\n"
        f"  - '{topic}' (t/y.md:1)\n"
        "Hint: Rename one topic so that the two differ in letters or digits "
        "in the part of the slug that the ID keeps (at most 64 characters, cut at "
        "a hyphen); an alias does not change a canonical ID. If the colliding "
        "ID is an alias, rename the alias.\n",
    ), proc.stderr


@pytest.mark.parametrize("runner", ["package", "amalgam"])
def test_lint_any_e_code_exits_1_without_strict_lint(
    runner: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Regression: lint exits 1 without --strict-lint on any
    diagnostic whose code starts with E_, not only E_FILE_NOT_FOUND; the printed lines
    and the summary are unchanged."""
    module = _query_module(runner, monkeypatch)
    if runner == "package":
        import prosedag.linter as linter  # _cmd_lint imports from it when it runs
    else:
        linter = module
    made_up = linter.LintWarning("E_MADE_UP", "made up", 1, "a.md")
    monkeypatch.setattr(linter, "_finished_warnings", lambda documents: [made_up])
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.md").write_text("**Claim (A):** a.\n", encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["prosedag", "a.md", "lint"])
    with pytest.raises(SystemExit) as raised:
        module.main()
    assert raised.value.code == 1
    assert capsys.readouterr().out == "a.md:1 [E_MADE_UP] made up\n\n1 warning(s).\n"


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_parser_with_no_callable_parse_is_an_import_error(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """Regression: a --parser module that imports but has no
    callable parse (missing, or not callable) gives the import failure's line with a
    reason, exit 1, checked when it loads: before the input path is looked at."""
    (tmp_path / "ok.md").write_text("**Claim (A):** a.\n", encoding="utf-8")
    (tmp_path / "s72int.py").write_text("parse = 5\n", encoding="utf-8")
    (tmp_path / "s72none.py").write_text("x = 1\n", encoding="utf-8")
    env = {"PYTHONPATH": os.pathsep.join([str(tmp_path), str(ROOT)])}
    cases = [
        ("json", "ok.md", "check"),
        ("json", "missing.md", "check"),
        ("prosedag.parsers", "ok.md", "check"),
        ("s72int", "ok.md", "check"),
        ("s72int", "ok.md", "edges"),
        ("s72int", "ok.md", "export"),
        ("s72none", "ok.md", "check"),
    ]
    for parser, doc, command in cases:
        proc = run("--parser", parser, doc, command, cwd=tmp_path, env=env)
        assert (proc.returncode, proc.stdout, proc.stderr) == (
            1,
            "",
            f"Cannot import parser '{parser}': module has no callable 'parse'\n",
        ), (parser, doc, command)


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_parser_name_stays_on_one_error_line(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """Regression: every line that writes the --parser value is written as _one_line
    writes a name, reason included, so it stays one stderr line: both Cannot import
    parser lines and lint's not-supported line."""
    (tmp_path / "ok.md").write_text("**Claim (A):** a.\n", encoding="utf-8")
    env = {"PYTHONPATH": os.pathsep.join([str(tmp_path), str(ROOT)])}
    for brk in ("\n", "\r", "\u2028"):
        ref = f"&#{ord(brk)};"
        name = f"a{brk}b"
        wanted = {
            "check": f"Cannot import parser 'a{ref}b': No module named {name!r}\n",
            "lint": (
                f"Error: lint checks the default grammar only; --parser 'a{ref}b' "
                "is not supported (omit --parser, or pass prosedag.parsers.markdown_parser)\n"
            ),
        }
        for command, stderr in wanted.items():
            proc = run("--parser", name, "ok.md", command, cwd=tmp_path, env=env)
            assert (proc.returncode, proc.stdout, proc.stderr) == (1, "", stderr), (brk, command)
        (tmp_path / f"p{brk}m.py").write_text("x = 1\n", encoding="utf-8")
        proc = run("--parser", f"p{brk}m", "ok.md", "check", cwd=tmp_path, env=env)
        assert (proc.returncode, proc.stdout, proc.stderr) == (
            1,
            "",
            f"Cannot import parser 'p{ref}m': module has no callable 'parse'\n",
        ), brk
        module = f"s72raise{ord(brk)}"
        (tmp_path / f"{module}.py").write_text(
            f'raise ImportError("x" + chr({ord(brk)}) + "y")\n', encoding="utf-8"
        )
        proc = run("--parser", module, "ok.md", "check", cwd=tmp_path, env=env)
        assert (proc.returncode, proc.stdout, proc.stderr) == (
            1,
            "",
            f"Cannot import parser '{module}': x{ref}y\n",
        ), brk
    # A name with no line-splitting character prints as before.
    proc = run("--parser", "nosuch", "ok.md", "check", cwd=tmp_path, env=env)
    assert (proc.returncode, proc.stdout, proc.stderr) == (
        1,
        "",
        "Cannot import parser 'nosuch': No module named 'nosuch'\n",
    )


_FORMAT_OVERRIDING_FORMATTER = """\
class E(Exception):
    def __format__(self, spec):
        raise RuntimeError("no format")


class F(Exception):
    def __format__(self, spec):
        return "FORMATTED"


class Output:
    def __init__(self, error):
        self.error = error

    def __str__(self):
        raise self.error


def e(ir):
    raise E("msg")


def f(ir):
    raise F("msg")


def oe(ir):
    return Output(E("msg"))


def of(ir):
    return Output(F("msg"))
"""


@pytest.mark.parametrize("runner", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_export_error_writes_the_exception_str_not_its_format(
    runner: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """Regression: the plugin-failure line writes the exception text as str(e), never
    format(e, ""), so a class that overrides __format__ prints its str() text, whether
    the formatter raises it or its output's str() does."""
    (tmp_path / "s73exc.py").write_text(_FORMAT_OVERRIDING_FORMATTER, encoding="utf-8")
    (tmp_path / "ok.md").write_text("**Claim (A):** a.\n", encoding="utf-8")
    env = {"PYTHONPATH": os.pathsep.join([str(tmp_path), str(ROOT)])}
    for name, kind in (("e", "E"), ("f", "F"), ("oe", "E"), ("of", "F")):
        proc = runner("ok.md", "export", "--format", f"s73exc:{name}", cwd=tmp_path, env=env)
        assert (proc.returncode, proc.stdout, proc.stderr) == (
            1,
            "",
            f"Export error: formatter 's73exc:{name}' failed: {kind}: msg\n",
        ), name


_TEXTLESS_EXCEPTION_FORMATTER = """\
def _no_text(self):
    raise RuntimeError("no text")


class G(Exception):
    __str__ = _no_text


class H(Exception):
    def __str__(self):
        return 1


Odd = type("G\\u2028x", (Exception,), {"__str__": _no_text})


class Output:
    def __init__(self, error):
        self.error = error

    def __str__(self):
        raise self.error


def g(ir):
    raise G("msg")


def h(ir):
    raise H("msg")


def og(ir):
    return Output(G("msg"))


def oh(ir):
    return Output(H("msg"))


def odd(ir):
    raise Odd("msg")
"""


@pytest.mark.parametrize("runner", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_export_error_ends_at_the_type_name_when_str_raises(
    runner: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """Regression: when the exception's str() raises, the plugin-failure line ends at
    the type name, exit 1, not a traceback, whether the formatter raises it or its
    output's str() does; the line is still one line."""
    (tmp_path / "s73nostr.py").write_text(_TEXTLESS_EXCEPTION_FORMATTER, encoding="utf-8")
    (tmp_path / "ok.md").write_text("**Claim (A):** a.\n", encoding="utf-8")
    env = {"PYTHONPATH": os.pathsep.join([str(tmp_path), str(ROOT)])}
    for name, kind in (("g", "G"), ("h", "H"), ("og", "G"), ("oh", "H"), ("odd", "G&#8232;x")):
        proc = runner("ok.md", "export", "--format", f"s73nostr:{name}", cwd=tmp_path, env=env)
        assert (proc.returncode, proc.stdout, proc.stderr) == (
            1,
            "",
            f"Export error: formatter 's73nostr:{name}' failed: {kind}\n",
        ), name


_STR_SUBCLASS_FORMATTER = """\
class Inner(str):
    def __str__(self):
        return "INNER-STR"


class Outer:
    def __str__(self):
        return Inner("raw-inner")


def outer(ir):
    return Outer()
"""


@pytest.mark.parametrize("runner", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_formatter_output_str_subclass_is_printed_raw(
    runner: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """Regression: a plugin output whose __str__ returns a str subclass prints that
    string's own text, as print writes it, not the text the subclass's __str__ gives."""
    (tmp_path / "s73inner.py").write_text(_STR_SUBCLASS_FORMATTER, encoding="utf-8")
    (tmp_path / "ok.md").write_text("**Claim (A):** a.\n", encoding="utf-8")
    env = {"PYTHONPATH": os.pathsep.join([str(tmp_path), str(ROOT)])}
    proc = runner("ok.md", "export", "--format", "s73inner:outer", cwd=tmp_path, env=env)
    assert (proc.returncode, proc.stdout, proc.stderr) == (0, "raw-inner\n", "")


_S75_VALUE_ERROR_PARSER = 'raise ValueError("s75 parser import")\n'


@pytest.mark.parametrize("runner", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_parser_name_empty_or_relative_is_an_import_error_line(
    runner: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """Regression: an empty --parser name and one that starts with '.' give a Cannot
    import parser line, exit 1, checked before the import and before the path is looked
    at; only ImportError is caught around the import, so a plugin module whose own code
    raises ValueError still propagates uncaught."""
    (tmp_path / "ok.md").write_text("**Claim (A):** a.\n", encoding="utf-8")
    (tmp_path / "s75valerr.py").write_text(_S75_VALUE_ERROR_PARSER, encoding="utf-8")
    env = {"PYTHONPATH": os.pathsep.join([str(tmp_path), str(ROOT)])}
    relative = "relative module names are not supported"
    cases = [
        ("", "ok.md", "check", "Cannot import parser '': empty module name"),
        ("", "missing.md", "check", "Cannot import parser '': empty module name"),
        (".x", "ok.md", "check", f"Cannot import parser '.x': {relative}"),
        (".", "ok.md", "check", f"Cannot import parser '.': {relative}"),
        ("..x", "ok.md", "check", f"Cannot import parser '..x': {relative}"),
        (".x", "missing.md", "check", f"Cannot import parser '.x': {relative}"),
        (".x", "ok.md", "export", f"Cannot import parser '.x': {relative}"),
        (".a\u2028b", "ok.md", "check", f"Cannot import parser '.a&#8232;b': {relative}"),
    ]
    for parser, doc, command, line in cases:
        proc = runner("--parser", parser, doc, command, cwd=tmp_path, env=env)
        assert (proc.returncode, proc.stdout, proc.stderr) == (1, "", line + "\n"), (
            parser,
            doc,
            command,
        )
    with pytest.raises(ValueError, match="^s75 parser import$"):
        runner("--parser", "s75valerr", "ok.md", "check", cwd=tmp_path, env=env)


_S75_STR_SUBCLASS_TEXT_FORMATTER = """\
class T(str):
    def __radd__(self, other):
        raise RuntimeError("radd")


class TH(str):
    def __radd__(self, other):
        return "HRADD"


class TF(str):
    def __format__(self, spec):
        return "TFMT"


class TS(str):
    def __str__(self):
        return "TSTR"


class R(Exception):
    def __str__(self):
        return T("text")


class RH(Exception):
    def __str__(self):
        return TH("text")


class RF(Exception):
    def __str__(self):
        return TF("text")


class RS(Exception):
    def __str__(self):
        return TS("text")


class Output:
    def __str__(self):
        raise R()


def r(ir):
    raise R()


def rh(ir):
    raise RH()


def rf(ir):
    raise RF()


def rs(ir):
    raise RS()


def out(ir):
    return Output()
"""


@pytest.mark.parametrize("runner", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_export_error_text_is_a_plain_str(
    runner: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """Regression: the plugin-failure line writes str(e) made a plain str, so a str
    subclass the exception's __str__ returns neither breaks the line (__radd__) nor
    changes it (__radd__, __format__, __str__), whether the formatter raises it or its
    output's str() does."""
    (tmp_path / "s75strsub.py").write_text(
        _S75_STR_SUBCLASS_TEXT_FORMATTER, encoding="utf-8"
    )
    (tmp_path / "ok.md").write_text("**Claim (A):** a.\n", encoding="utf-8")
    env = {"PYTHONPATH": os.pathsep.join([str(tmp_path), str(ROOT)])}
    for name, kind in (("r", "R"), ("rh", "RH"), ("rf", "RF"), ("rs", "RS"), ("out", "R")):
        proc = runner("ok.md", "export", "--format", f"s75strsub:{name}", cwd=tmp_path, env=env)
        assert (proc.returncode, proc.stdout, proc.stderr) == (
            1,
            "",
            f"Export error: formatter 's75strsub:{name}' failed: {kind}: text\n",
        ), name


_S75_LOAD_EXCEPTIONS = """\
class G(Exception):
    def __str__(self):
        raise RuntimeError("no text")


class F(Exception):
    def __format__(self, spec):
        return "FORMATTED"


class E(Exception):
    def __format__(self, spec):
        raise RuntimeError("no format")


class T(str):
    def __radd__(self, other):
        raise RuntimeError("radd")


class R(Exception):
    def __str__(self):
        return T("text")
"""


@pytest.mark.parametrize("runner", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_formatter_load_lines_write_the_exception_text(
    runner: Callable[..., subprocess.CompletedProcess[str]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression: the cannot load formatter, cannot load formatter plugin and cannot
    read formatter entry points lines write the exception as str(e) made a plain str:
    never format(e, ""), and the type name alone when str(e) raises, exit 1, not a
    traceback."""
    (tmp_path / "s75loadexc.py").write_text(_S75_LOAD_EXCEPTIONS, encoding="utf-8")
    texts = {"G": "G", "F": "F: x", "E": "E: x", "R": "R: text"}
    for kind in texts:
        (tmp_path / f"s75load_{kind}.py").write_text(
            f'from s75loadexc import {kind}\n\nraise {kind}("x")\n', encoding="utf-8"
        )
    (tmp_path / "ok.md").write_text("**Claim (A):** a.\n", encoding="utf-8")
    path = os.pathsep.join([str(tmp_path), str(ROOT)])
    for kind, text in texts.items():
        export_format = f"s75load_{kind}:fn"
        proc = runner(
            "ok.md", "export", "--format", export_format, cwd=tmp_path,
            env={"PYTHONPATH": path},
        )
        assert (proc.returncode, proc.stdout, proc.stderr) == (
            1,
            "",
            f"Export error: cannot load formatter '{export_format}': {text}\n",
        ), kind
    lines = {
        "metadata": "Export error: cannot read formatter entry points: {}\n",
        "load": "Export error: cannot load formatter plugin 's75ep': {}\n",
    }
    for where, line in lines.items():
        for kind, text in texts.items():
            def entry_points(
                _where: str = where, _kind: str = kind, **kw: Any
            ) -> list[importlib.metadata.EntryPoint]:
                if _where == "metadata":
                    raise getattr(importlib.import_module("s75loadexc"), _kind)("x")
                return [
                    importlib.metadata.EntryPoint(
                        "s75ep", f"s75load_{_kind}:fn", "prosedag.formatters"
                    )
                ]

            monkeypatch.setattr(importlib.metadata, "entry_points", entry_points)
            proc = runner(
                "ok.md", "export", "--format", "s75ep", cwd=tmp_path,
                env={"PYTHONPATH": path},
            )
            assert (proc.returncode, proc.stdout, proc.stderr) == (
                1, "", line.format(text)
            ), (where, kind)


_S75_PADDED_SOURCE_PARSER = """\
from prosedag.ir import GraphIR

EDGES = [
    (" \\t@claim:ww\\u3000 ", "@claim:a", "supports"),
    ("  x#y/t.md:root\\t", "@claim:a", "refutes"),
    (" @claim:w\\u2028w ", "@claim:a", "cites"),
]


def parse(doc_path, config=None):
    return GraphIR(
        nodes={"@claim:a"}, edges=list(EDGES), attrs={}, refs={}, cross_edges=CROSS
    )
"""


@pytest.mark.parametrize("runner", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_check_shows_an_orphan_edge_source_stripped(
    runner: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """Regression: check shows an orphan edge's source stripped of surrounding
    whitespace, as binding keeps it, in the Orphan edges: line (still written through
    _one_line), in check --json's orphan_edges array and in the E_ORPHAN_EDGE findings'
    sources; the target and relation stay as they are, and a cross-boundary edge keeps
    its wording."""
    (tmp_path / "ok.md").write_text("**Claim (A):** a.\n", encoding="utf-8")
    (tmp_path / "s75pad.py").write_text(
        _S75_PADDED_SOURCE_PARSER + "\nCROSS = []\n", encoding="utf-8"
    )
    (tmp_path / "s75padx.py").write_text(
        _S75_PADDED_SOURCE_PARSER + "\nCROSS = [EDGES[0]]\n", encoding="utf-8"
    )
    env = {"PYTHONPATH": os.pathsep.join([str(tmp_path), str(ROOT)])}
    sources = ["@claim:ww", "x#y/t.md:root", "@claim:w\u2028w"]
    relations = ["supports", "refutes", "cites"]
    for parser, first in (("s75pad", "Typed edge"), ("s75padx", "Cross-boundary edge")):
        messages = [f"{first} 'supports' has no source node"] + [
            f"Typed edge '{rel}' has no source node" for rel in relations[1:]
        ]
        proc = runner("--parser", parser, "ok.md", "check", cwd=tmp_path, env=env)
        assert (proc.returncode, proc.stderr) == (1, ""), (parser, proc.stderr)
        lines = proc.stdout.splitlines()
        at = lines.index("Orphan edges:  [FAIL] 3")
        assert lines[at + 1 : at + 4] == [
            f"  {src} →({rel})→ @claim:a: {message}"
            for src, rel, message in zip(
                ["@claim:ww", "x#y/t.md:root", "@claim:w&#8232;w"],
                relations,
                messages,
                strict=True,
            )
        ], parser
        proc = runner("--parser", parser, "ok.md", "check", "--json", cwd=tmp_path, env=env)
        assert (proc.returncode, proc.stderr) == (1, ""), (parser, proc.stderr)
        report = json.loads(proc.stdout)
        assert report["orphan_edges"] == [
            [src, "@claim:a", rel] for src, rel in zip(sources, relations, strict=True)
        ], parser
        findings = [f for f in report["findings"] if f["code"] == "E_ORPHAN_EDGE"]
        assert [(f["source"], f["target"], f["relation"], f["message"]) for f in findings] == [
            (src, "@claim:a", rel, message)
            for src, rel, message in zip(sources, relations, messages, strict=True)
        ], parser


_S77_NAME_EXCEPTIONS = """\
class TH(str):
    def __radd__(self, other):
        return "HRADD"


class TR(str):
    def __radd__(self, other):
        raise RuntimeError("radd")


class TF(str):
    def __format__(self, spec):
        return "TFMT"


class TS(str):
    def __str__(self):
        return "TSTR"


class NHG(Exception):
    def __str__(self):
        raise RuntimeError("no text")


class NHR(Exception):
    def __str__(self):
        raise RuntimeError("no text")


class NHF(Exception):
    pass


class NHS(Exception):
    pass


NHG.__name__ = TH("NHG")
NHR.__name__ = TR("NHR")
NHF.__name__ = TF("NHF")
NHS.__name__ = TS("NHS")


def fn(ir, **kwargs):
    raise globals()[KIND]("x")
"""


@pytest.mark.parametrize("runner", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_export_error_type_name_is_a_plain_str(
    runner: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """Regression: the shared export-error helper writes the exception's type name as a
    plain str, so a class whose __name__ is a str subclass changes or breaks neither the
    cannot load formatter line nor the formatter failed: line, whether str(e) raises
    (the type name alone) or works."""
    texts = {"NHG": "NHG", "NHR": "NHR", "NHF": "NHF: x", "NHS": "NHS: x"}
    for kind in texts:
        (tmp_path / f"s77nh_{kind}.py").write_text(
            _S77_NAME_EXCEPTIONS + f'\nKIND = "{kind}"\n', encoding="utf-8"
        )
        (tmp_path / f"s77nhload_{kind}.py").write_text(
            f'from s77nh_{kind} import {kind}\n\nraise {kind}("x")\n', encoding="utf-8"
        )
    (tmp_path / "ok.md").write_text("**Claim (A):** a.\n", encoding="utf-8")
    env = {"PYTHONPATH": os.pathsep.join([str(tmp_path), str(ROOT)])}
    for kind, text in texts.items():
        for export_format, line in (
            (f"s77nhload_{kind}:fn", "cannot load formatter '{}': {}"),
            (f"s77nh_{kind}:fn", "formatter '{}' failed: {}"),
        ):
            proc = runner("ok.md", "export", "--format", export_format, cwd=tmp_path, env=env)
            assert (proc.returncode, proc.stdout, proc.stderr) == (
                1,
                "",
                "Export error: " + line.format(export_format, text) + "\n",
            ), export_format


# A --parser plugin whose node @claim:a has a topic (S77_WHERE=label), or whose edge
# @claim:a -> @claim:b has a relation (S77_WHERE=relation), whose __str__ raises
# the exception class named by S77_KIND.
_S77_MERMAID_LABEL_PARSER = """\
import os

from prosedag.ir import GraphIR, NodeAttr


class T(str):
    def __radd__(self, other):
        raise RuntimeError("radd")


class TH(str):
    def __radd__(self, other):
        return "HRADD"


class TR(str):
    def __radd__(self, other):
        raise RuntimeError("radd")


class TF(str):
    def __format__(self, spec):
        return "TFMT"


class TS(str):
    def __str__(self):
        return "TSTR"


class G(Exception):
    def __str__(self):
        raise RuntimeError("no text")


class F(Exception):
    def __format__(self, spec):
        return "FORMATTED"


class R(Exception):
    def __str__(self):
        return T("text")


class NHG(G):
    pass


class NHR(G):
    pass


class NHF(Exception):
    pass


class NHS(Exception):
    pass


NHG.__name__ = TH("NHG")
NHR.__name__ = TR("NHR")
NHF.__name__ = TF("NHF")
NHS.__name__ = TS("NHS")


class Value:
    def __str__(self):
        raise globals()[os.environ["S77_KIND"]]("x")


def parse(doc_path, config=None):
    where = os.environ["S77_WHERE"]
    topic = Value() if where == "label" else "A"
    rel = Value() if where == "relation" else "supports"
    attrs = {
        "@claim:a": NodeAttr(type="Claim", topic=topic, lead_sentence="a."),
        "@claim:b": NodeAttr(type="Claim", topic="B", lead_sentence="b."),
    }
    return GraphIR(set(attrs), [("@claim:a", "@claim:b", rel)], attrs, {}, [])
"""


@pytest.mark.parametrize("runner", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_mermaid_unwritable_label_writes_the_exception_text(
    runner: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """Regression: mermaid's cannot write the label and cannot write the relation lines
    write the exception through the shared export-error helper: the type name alone when
    str(e) raises, exit 1, not a traceback; neither a __format__ override nor a str
    subclass (the text's or the type name's) changes the line."""
    (tmp_path / "s77mlabel.py").write_text(_S77_MERMAID_LABEL_PARSER, encoding="utf-8")
    (tmp_path / "ok.md").write_text("**Claim (A):** a.\n", encoding="utf-8")
    path = os.pathsep.join([str(tmp_path), str(ROOT)])
    texts = {
        "G": "G", "F": "F: x", "R": "R: text",
        "NHG": "NHG", "NHR": "NHR", "NHF": "NHF: x", "NHS": "NHS: x",
    }
    lines = {
        "label": "Export error: cannot write the label of '@claim:a': ",
        "relation": "Export error: cannot write the relation of '@claim:a' -> '@claim:b': ",
    }
    for where, line in lines.items():
        for kind, text in texts.items():
            env = {"PYTHONPATH": path, "S77_WHERE": where, "S77_KIND": kind}
            proc = runner(
                "--parser", "s77mlabel", "ok.md", "export", "--format", "mermaid",
                cwd=tmp_path, env=env,
            )
            assert (proc.returncode, proc.stdout, proc.stderr) == (
                1, "", line + text + "\n"
            ), (where, kind)


# Exception classes whose metaclass's __name__ (and __qualname__) is no str or
# raises, raised with 'x' by the formatter fn, by a --parser plugin's topic or
# relation (S78_WHERE), or at import by s78load; S78_KIND names the class.
_S78_META_EXCEPTIONS = """\
import os

from prosedag.ir import GraphIR, NodeAttr


class MI(type):
    @property
    def __name__(cls):
        return 5


class MR(type):
    @property
    def __name__(cls):
        raise RuntimeError("no name")


class MQ(type):
    def __getattribute__(cls, name):
        if name in ("__name__", "__qualname__"):
            return 5
        return super().__getattribute__(name)


class MPL(Exception, metaclass=type("MP", (type,), {})):
    pass


class MNI(Exception, metaclass=MI):
    pass


class MRE(Exception, metaclass=MR):
    pass


class MNG(Exception, metaclass=MI):
    def __str__(self):
        raise RuntimeError("no text")


class MQI(Exception, metaclass=MQ):
    pass


def _raise():
    raise globals()[os.environ["S78_KIND"]]("x")


def fn(ir, **kwargs):
    _raise()


class Value:
    def __str__(self):
        _raise()


def parse(doc_path, config=None):
    where = os.environ["S78_WHERE"]
    topic = Value() if where == "label" else "A"
    rel = Value() if where == "relation" else "supports"
    attrs = {
        "@claim:a": NodeAttr(type="Claim", topic=topic, lead_sentence="a."),
        "@claim:b": NodeAttr(type="Claim", topic="B", lead_sentence="b."),
    }
    return GraphIR(set(attrs), [("@claim:a", "@claim:b", rel)], attrs, {}, [])
"""


@pytest.mark.parametrize("runner", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_export_error_type_name_from_the_class(
    runner: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """Regression: the shared export-error helper takes the exception's type name from
    the class itself, so a metaclass whose __name__ is no str (or __getattribute__ gives
    no str for __name__ and __qualname__) or raises changes or breaks neither the cannot
    load formatter, the formatter failed: nor mermaid's cannot write the label /
    relation line, exit 1, not a traceback, whether str(e) raises (the type name alone)
    or works."""
    (tmp_path / "s78meta.py").write_text(_S78_META_EXCEPTIONS, encoding="utf-8")
    (tmp_path / "s78load.py").write_text("from s78meta import _raise\n\n_raise()\n", encoding="utf-8")
    (tmp_path / "ok.md").write_text("**Claim (A):** a.\n", encoding="utf-8")
    path = os.pathsep.join([str(tmp_path), str(ROOT)])
    texts = {"MNI": "MNI: x", "MRE": "MRE: x", "MNG": "MNG", "MQI": "MQI: x", "MPL": "MPL: x"}
    cases = [
        (("ok.md", "export", "--format", "s78load:fn"), {},
         "cannot load formatter 's78load:fn': "),
        (("ok.md", "export", "--format", "s78meta:fn"), {},
         "formatter 's78meta:fn' failed: "),
        (("--parser", "s78meta", "ok.md", "export", "--format", "mermaid"),
         {"S78_WHERE": "label"}, "cannot write the label of '@claim:a': "),
        (("--parser", "s78meta", "ok.md", "export", "--format", "mermaid"),
         {"S78_WHERE": "relation"}, "cannot write the relation of '@claim:a' -> '@claim:b': "),
    ]
    for args, extra, line in cases:
        for kind, text in texts.items():
            env = {"PYTHONPATH": path, "S78_KIND": kind, **extra}
            proc = runner(*args, cwd=tmp_path, env=env)
            assert (proc.returncode, proc.stdout, proc.stderr) == (
                1, "", "Export error: " + line + text + "\n"
            ), (args, extra, kind)


_S77_ONE_LINE_PARSER = """\
from pathlib import Path

from prosedag.ir import GraphIR, NodeAttr


def _attr(path, aliases=()):
    return NodeAttr(
        type="Claim", topic="T", lead_sentence="t.", aliases=list(aliases),
        source_file=path,
    )


def parse(doc_path, config=None):
    if Path(doc_path).name == "two.md":
        attrs = {"@claim:t": _attr(doc_path)}
        edges = [("@claim:t", "@claim:a", "supports")]
        refs = {"@claim:a": [(3, "@claim:t")]}
    else:
        attrs = {
            "@claim:a": _attr(doc_path, ["@A1"]),
            "@claim:c\\u2028C": _attr(doc_path, ["@AMB\\nX"]),
            "@claim:d": _attr(doc_path, ["@AMB\\nX"]),
            "@claim:e\\nE": _attr(doc_path),
        }
        edges = [
            ("@claim:o1", " \\t@claim:a\\u3000 ", "supports"),
            ("@claim:o2", "f.md#@claim:zz", "supports"),
            ("@claim:o3", "@claim:q\\nFAKE", "sup\\nports"),
            ("@claim:o4", "@A1", "refutes"),
            ("@claim:o5", " f.md#g#x ", "cites"),
            ("@claim:a", "@AMB\\nX", "supports"),
            ("@claim:a", "@claim:gone\\u2028G", "rel\\nx"),
            (" @claim:a\\n", "@claim:gone2", "supports"),
            ("@claim:a", "x\\ny.md#@claim:c\\u2028C", "supports"),
        ]
        refs = {"@claim:gone\\nR": [(5, "@claim:a")]}
    return GraphIR(set(attrs), edges, attrs, refs, [])
"""


_S77_ONE_LINE_CHECK = """\
=== Workspace Audit (2 files, 5 nodes, 10 edges) ===
Cycles:        [PASS] 0
Orphans:       [FAIL] 2
  @claim:d
  @claim:e&#10;E
Citations:     [INFO] 2 sites, 1 resolved (refs --json lists each)
Orphan edges:  [FAIL] 5
  @claim:o1 →(supports)→ @claim:a: Typed edge 'supports' has no source node
  @claim:o2 →(supports)→ @claim:zz: Typed edge 'supports' has no source node
  @claim:o3 →(sup&#10;ports)→ @claim:q&#10;FAKE: Typed edge 'sup&#10;ports' has no source node
  @claim:o4 →(refutes)→ @claim:a: Typed edge 'refutes' has no source node
  @claim:o5 →(cites)→ f.md#g#x: Typed edge 'cites' has no source node
Ambiguous:     [FAIL] 1
  @AMB&#10;X: declared by @claim:c&#8232;C, @claim:d
Dangling edges:[FAIL] 2
  @claim:a →(rel&#10;x)→ @claim:gone&#8232;G
   @claim:a&#10; →(supports)→ @claim:gone2
Dangling refs: [FAIL] 1
  @claim:gone&#10;R  (ws/one.md:5 ← @claim:a)
Provenance:    [FAIL] 1
  @claim:c&#8232;C: cited in 'x&#10;y.md' but defined in 'ws/one.md'  (edge:@claim:a)
"""


_S77_ONE_LINE_ORPHANS = [
    ["@claim:o1", "@claim:a", "supports"],
    ["@claim:o2", "@claim:zz", "supports"],
    ["@claim:o3", "@claim:q\nFAKE", "sup\nports"],
    ["@claim:o4", "@claim:a", "refutes"],
    ["@claim:o5", "f.md#g#x", "cites"],
]


@pytest.mark.parametrize("runner", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_check_edges_refs_write_names_on_one_line(
    runner: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """Regression: check's text finding lines and the rows of edges and refs write every
    name through _one_line, so each stays one line; the orphan target shows as edges
    shows it (stripped, an alias as its canonical ID, an unbound file qualifier dropped,
    a bare name holding '#' in its written form), in the text line, orphan_edges and the
    findings."""
    (tmp_path / "s77oneline.py").write_text(_S77_ONE_LINE_PARSER, encoding="utf-8")
    (tmp_path / "ws").mkdir()
    (tmp_path / "ws" / "one.md").write_text("one\n", encoding="utf-8")
    (tmp_path / "ws" / "two.md").write_text("two\n", encoding="utf-8")
    env = {"PYTHONPATH": os.pathsep.join([str(tmp_path), str(ROOT)])}
    args = ("--parser", "s77oneline", "ws")
    proc = runner(*args, "check", cwd=tmp_path, env=env)
    assert (proc.returncode, proc.stdout, proc.stderr) == (1, _S77_ONE_LINE_CHECK, "")
    proc = runner(*args, "check", "--json", cwd=tmp_path, env=env)
    assert (proc.returncode, proc.stderr) == (1, "")
    report = json.loads(proc.stdout)
    assert report["orphan_edges"] == _S77_ONE_LINE_ORPHANS
    findings = [f for f in report["findings"] if f["code"] == "E_ORPHAN_EDGE"]
    assert [(f["source"], f["target"], f["relation"], f["message"]) for f in findings] == [
        (u, v, rel, f"Typed edge '{rel}' has no source node")
        for u, v, rel in _S77_ONE_LINE_ORPHANS
    ]
    proc = runner(*args, "edges", cwd=tmp_path, env=env)
    assert (proc.returncode, proc.stderr) == (0, "")
    rows = proc.stdout.splitlines()
    assert len(rows) == 12, rows
    assert f"{'@claim:o3':<35} --(sup&#10;ports)--> @claim:q&#10;FAKE" in rows
    assert f"{'@claim:a':<35} --(rel&#10;x)--> @claim:gone&#8232;G" in rows
    assert f"{'@claim:o2':<35} --(supports)--> @claim:zz" in rows
    proc = runner(*args, "refs", cwd=tmp_path, env=env)
    assert (proc.returncode, proc.stdout, proc.stderr) == (
        0,
        "@claim:a  (1 citations)\n"
        "    line 3  ← @claim:t\n"
        "@claim:gone&#10;R  (1 citations)  [unresolved]\n"
        "    line 5  ← @claim:a\n",
        "",
    )


def _claim(name: str, *body: str) -> str:
    return "\n".join([f"**Claim ({name}):** t.", *body]) + "\n\n"


_GHOST = "@claim:a →(supports)→ @claim:ghost"
_REFUTES = "@claim:a →(refutes)→ @claim:ghost"
_EDGE_BLOCK = "\n> [edge: supports] -> @claim:ghost"


_NO_SITES_PARSER = """\
from prosedag.parsers.markdown_parser import parse as default_parse


def parse(doc_path, config=None):
    ir = default_parse(doc_path, config)
    ir.edge_sites = []
    return ir
"""

_A2 = f"{_GHOST}  (ws/a.md:2 ← @claim:a)"
_A3 = f"{_GHOST}  (ws/a.md:3 ← @claim:a)"


def _located(line: str) -> tuple[str | None, int | None]:
    """The (file, line) a 'Dangling edges:' line ends with."""
    if "  (" not in line:
        return None, None
    file, at = line.split("  (")[1].split(" ← ")[0].rsplit(":", 1)
    return file, int(at)


@pytest.mark.parametrize("runner", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
@pytest.mark.parametrize(
    "files, lines, without_sites",
    [
        # The first of several citations, and each source its own.
        (
            {
                "a.md": _claim("A", "[-> @claim:ghost (supports)]", "[-> @claim:ghost (supports)]"),
                "b.md": _claim("B", "x", "[-> @claim:ghost (supports)]"),
            },
            [_A2, "@claim:b →(supports)→ @claim:ghost  (ws/b.md:3 ← @claim:b)"],
            None,
        ),
        (
            {"a.md": _claim("A", "[-> x.md#@claim:ghost (supports)]", "[-> @claim:ghost (supports)]")},
            ["@claim:a →(supports)→ x.md#@claim:ghost  (ws/a.md:2 ← @claim:a)", _A3],
            None,
        ),
        # One edge and code, written with two targets: the first of the two.
        (
            {
                "a.md": _claim("A", "[-> b.md#@claim:ghost (supports)]", "[-> c.md#@claim:ghost (supports)]"),
                "b.md": _claim("B"),
                "c.md": _claim("C"),
            },
            ["@claim:a →(supports)→ b.md#@claim:ghost  (ws/a.md:2 ← @claim:a)"],
            None,
        ),
        # Without edge_sites a refs site records no relation and no kind: on one
        # line it is still right, on two lines none is given.
        (
            {"a.md": _claim("A", "[-> @claim:ghost (supports)] [-> @claim:ghost (refutes)]")},
            [_A2, f"{_REFUTES}  (ws/a.md:2 ← @claim:a)"],
            None,
        ),
        (
            {"a.md": _claim("A", "[-> @claim:ghost (supports)]", "[-> @claim:ghost (refutes)]")},
            [_A2, f"{_REFUTES}  (ws/a.md:3 ← @claim:a)"],
            [_GHOST, _REFUTES],
        ),
        (
            {"a.md": _claim("A", "[-> @claim:ghost]", "[-> @claim:ghost (supports)]")},
            [_A3],
            [_GHOST],
        ),
        # An F6 edge has no refs site: not another citation's of the same target.
        (
            {"a.md": _claim("A", "[-> @claim:ghost]", _EDGE_BLOCK)},
            [f"{_GHOST}  (ws/a.md:4 ← @claim:a)"],
            [_GHOST],
        ),
        (
            {"a.md": _claim("A", "[-> @claim:ghost (refutes)]", _EDGE_BLOCK)},
            [_REFUTES + "  (ws/a.md:2 ← @claim:a)", f"{_GHOST}  (ws/a.md:4 ← @claim:a)"],
            [_REFUTES + "  (ws/a.md:2 ← @claim:a)", _GHOST],
        ),
        (
            {"a.md": _claim("A", "[-> @claim:ghost (supports)]", _EDGE_BLOCK)},
            [_A2],
            None,
        ),
        # An edge line above a citation in one blockquote paragraph, and below it.
        (
            {"a.md": _claim("A", "", "> [-> @claim:ghost (supports)]", "> [edge: supports] -> @claim:ghost")},
            [_A3],
            None,
        ),
        # An F6 edge with a file-qualified target has no refs site to fall back on.
        (
            {
                "a.md": _claim("A", "", "> [edge: supports] -> b.md#@claim:ghost"),
                "b.md": _claim("B"),
            },
            ["@claim:a →(supports)→ b.md#@claim:ghost  (ws/a.md:3 ← @claim:a)"],
            ["@claim:a →(supports)→ b.md#@claim:ghost"],
        ),
        # F6 lines in a list item and a deeper blockquote: the edge line, not the
        # paragraph's or the quote's first.
        (
            {
                "a.md": "- **Claim (A):** t.\n\n  > > Note.\n  > > [edge: supports] -> @claim:ghost\n"
                "  > > [edge: refutes] -> @claim:ghost\n"
            },
            [f"{_GHOST}  (ws/a.md:4 ← @claim:a)", f"{_REFUTES}  (ws/a.md:5 ← @claim:a)"],
            [_GHOST, _REFUTES],
        ),
        # One citation on two lines is its opener's line; so is each target of a clause.
        (
            {"a.md": _claim("A", "See [->", "@claim:ghost, @claim:gone (supports)].")},
            [_A2, "@claim:a →(supports)→ @claim:gone  (ws/a.md:2 ← @claim:a)"],
            None,
        ),
    ],
    ids=[
        "first-site-per-source",
        "file-qualified",
        "two-targets-one-code",
        "two-relations-one-line",
        "two-relations-two-lines",
        "typed-and-untyped",
        "edge-block-and-untyped",
        "edge-block-and-other-relation",
        "edge-block-and-same-relation",
        "edge-line-and-citation-in-one-paragraph",
        "file-qualified-edge-block",
        "edge-block-in-list-item",
        "wrapped-citation",
    ],
)
def test_check_dangling_edge_lines_show_the_first_site(
    runner: Callable[..., subprocess.CompletedProcess[str]],
    files: dict[str, str],
    lines: list[str],
    without_sites: list[str] | None,
    tmp_path: Path,
) -> None:
    """Every 'Dangling edges:' line ends with the file and line that first write its
    edge, which the --json finding holds too. A parser with no edge_sites gets a
    location only where refs gives one for certain, else null."""
    (tmp_path / "ws").mkdir()
    for name, text in files.items():
        (tmp_path / "ws" / name).write_text(text, encoding="utf-8")
    (tmp_path / "nosites.py").write_text(_NO_SITES_PARSER, encoding="utf-8")
    env = {"PYTHONPATH": os.pathsep.join([str(tmp_path), str(ROOT)])}
    for parser, expected in (((), lines), (("--parser", "nosites"), without_sites or lines)):
        proc = runner(*parser, "ws", "check", cwd=tmp_path, env=env)
        assert (proc.returncode, proc.stderr) == (1, "")
        block = proc.stdout.split("Dangling edges:")[1].split("Dangling refs:")[0]
        assert block.splitlines() == [f"[FAIL] {len(expected)}", *(f"  {line}" for line in expected)]
        proc = runner(*parser, "ws", "check", "--json", cwd=tmp_path, env=env)
        findings = [f for f in json.loads(proc.stdout)["findings"] if f["category"] == "dangling_edges"]
        assert [(f["file"], f["line"]) for f in findings] == [_located(line) for line in expected]


_ALIASED_SITES_PARSER = """\
from prosedag.ir import GraphIR, NodeAttr


def parse(doc_path, config=None):
    edges = [("@claim:a", "@claim:x", "supports"), ("@claim:a", "@claim:y", "supports")]
    sites = [("@claim:a", "x.md#@claim:x", "supports", 7), ("@claim:a", "@claim:x", "supports", 5)]
    attr = NodeAttr(type="Claim", topic="A", lead_sentence="a.")
    return GraphIR({"@claim:a"}, edges, {"@claim:a": attr}, edge_sites=sites)
"""


def test_check_dangling_edge_location_of_a_partial_edge_sites(tmp_path: Path) -> None:
    """A parser may record some edges only, in any order: the lowest line is the
    first, a line with no source_file has a null file, and an edge with no site
    and no refs has neither."""
    (tmp_path / "partsites.py").write_text(_ALIASED_SITES_PARSER, encoding="utf-8")
    (tmp_path / "one.md").write_text("one\n", encoding="utf-8")
    env = {"PYTHONPATH": os.pathsep.join([str(tmp_path), str(ROOT)])}
    proc = _run_package(
        "one.md", "--parser", "partsites", "check", "--json", cwd=tmp_path, env=env
    )
    assert proc.returncode == 1, proc.stderr
    findings = json.loads(proc.stdout)["findings"]
    assert [(f["target"], f["file"], f["line"]) for f in findings if "line" in f] == [
        ("@claim:x", None, 5),
        ("@claim:y", None, None),
    ]


_SOURCE_BREAK_PARSER = """\
import os
from pathlib import Path

from prosedag.ir import GraphIR, NodeAttr


def parse(doc_path, config=None):
    src = "@claim:a\\nA"
    file = {"str": doc_path, "path": Path(doc_path), "none": None}[os.environ["FILE_KIND"]]
    attr = NodeAttr(type="Claim", topic="T", lead_sentence="t.", source_file=file)
    if file is None:
        del attr.source_file
    edges = [(src, "@claim:ghost", "supports")]
    return GraphIR({src}, edges, {src: attr}, {"@claim:ghost": [(4, src)]})
"""


@pytest.mark.parametrize("runner", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
@pytest.mark.parametrize("kind, file", [("str", "one.md:"), ("path", "one.md:"), ("none", "")])
def test_check_dangling_edge_location_of_a_plugin_node(
    runner: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path, kind: str, file: str
) -> None:
    """The location stays on the edge's line, whatever the source's name; a plugin's
    source_file need not be a str, or be there."""
    (tmp_path / "srcbreak.py").write_text(_SOURCE_BREAK_PARSER, encoding="utf-8")
    (tmp_path / "one.md").write_text("one\n", encoding="utf-8")
    env = {"PYTHONPATH": os.pathsep.join([str(tmp_path), str(ROOT)]), "FILE_KIND": kind}
    proc = runner("--parser", "srcbreak", "one.md", "check", cwd=tmp_path, env=env)
    assert (proc.returncode, proc.stderr) == (1, "")
    assert (
        f"  @claim:a&#10;A →(supports)→ @claim:ghost  ({file}4 ← @claim:a&#10;A)\n" in proc.stdout
    ), proc.stdout


_RC_CONFIG = {"relation_classes": {"next_state": "flow"}}


def _rc_workspace(tmp_path: Path, files: dict[str, str]) -> tuple[Path, str]:
    ws = tmp_path / "ws"
    ws.mkdir(parents=True)
    for name, text in files.items():
        (ws / name).write_text(text, encoding="utf-8")
    cfg = tmp_path / "cfg.json"
    cfg.write_text(json.dumps(_RC_CONFIG), encoding="utf-8")
    return ws, str(cfg)


_FLOW_LOOP = (
    "**Decision (C):** c [-> @decision:d (next_state)].\n\n"
    "**Decision (D):** d [-> @decision:c (next_state)].\n"
)


_CAUSAL_LOOP = (
    "**Claim (A):** a [-> @claim:b (supports)].\n\n"
    "**Claim (B):** b [-> @claim:a (supports)].\n"
)


def _run_main(
    argv: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> tuple[int, str]:
    monkeypatch.setattr(sys, "argv", ["prosedag", *argv])
    code = 0
    try:
        main()
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else 1
    return code, capsys.readouterr().out


_AB = "[('@claim:a', '@claim:b'), ('@claim:b', '@claim:a')]"
_FLOW_LINES = "  @decision:c -> @decision:d -> @decision:c\n"
_TWO_LINES = "  @claim:a -> @claim:b -> @claim:a\n  @claim:e -> @claim:f -> @claim:e\n"
_SECOND_LOOP = (
    "**Claim (E):** e [-> @claim:f (supports)].\n\n"
    "**Claim (F):** f [-> @claim:e (supports)].\n"
)


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
@pytest.mark.parametrize(
    "files, check_lines, cycles_lines",
    [
        pytest.param(
            {"a.md": _CAUSAL_LOOP + "\n" + _FLOW_LOOP},
            f"[FAIL] {_AB}\n",
            f"{_AB}\n",
            id="one-component",
        ),
        pytest.param(
            {"a.md": _SECOND_LOOP + "\n" + _CAUSAL_LOOP + "\n" + _FLOW_LOOP},
            f"[FAIL] 2\n{_TWO_LINES}",
            f"2 cycles\n{_TWO_LINES}",
            id="two-in-one-file",
        ),
        pytest.param(
            {
                "a.md": "**Claim (A):** a [-> @claim:b (supports)].\n",
                "b.md": "**Claim (B):** b [-> @claim:a (supports)].\n\n" + _FLOW_LOOP,
                "c.md": _SECOND_LOOP,
            },
            f"[FAIL] 2\n{_TWO_LINES}",
            f"2 cycles\n{_TWO_LINES}",
            id="workspace",
        ),
    ],
)
def test_text_output_lists_every_causal_cycle(
    run: Callable[..., subprocess.CompletedProcess[str]],
    tmp_path: Path,
    files: dict[str, str],
    check_lines: str,
    cycles_lines: str,
) -> None:
    """`check` and `cycles` text show one cycle per cyclic component, flow cycles after."""
    ws, cfg = _rc_workspace(tmp_path, files)
    check = run(str(ws), "--config", cfg, "check")
    assert check.returncode == 1
    assert f"Cycles:        {check_lines}Flow cycles:   [INFO] 1\n{_FLOW_LINES}" in check.stdout
    cycles = run(str(ws), "--config", cfg, "cycles")
    assert (cycles.returncode, cycles.stdout) == (
        1,
        f"DAG: NO — {cycles_lines}Flow cycles (allowed): 1\n{_FLOW_LINES}",
    )


_CYCLE_BREAK_PARSER = """\
from prosedag.ir import GraphIR


def parse(doc_path, config=None):
    pairs = [("a\\nA", "b"), ("c\\nC", "d")]
    edges = [(u, v, "supports") for a, b in pairs for u, v in ((a, b), (b, a))]
    return GraphIR({u for u, _, _ in edges}, edges)
"""


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_each_of_several_cycles_stays_on_one_line(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    (tmp_path / "cyclebreak.py").write_text(_CYCLE_BREAK_PARSER, encoding="utf-8")
    (tmp_path / "one.md").write_text("one\n", encoding="utf-8")
    env = {"PYTHONPATH": os.pathsep.join([str(tmp_path), str(ROOT)])}
    lines = "  a&#10;A -> b -> a&#10;A\n  c&#10;C -> d -> c&#10;C\n"
    check = run("--parser", "cyclebreak", "one.md", "check", cwd=tmp_path, env=env)
    assert f"\nCycles:        [FAIL] 2\n{lines}Orphans: " in check.stdout, check.stdout
    cycles = run("--parser", "cyclebreak", "one.md", "cycles", cwd=tmp_path, env=env)
    assert cycles.stdout == f"DAG: NO — 2 cycles\n{lines}"


def test_check_reports_a_flow_cycle_without_failing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ws, cfg = _rc_workspace(tmp_path, {"a.md": _FLOW_LOOP})
    code, out = _run_main([str(ws), "--config", cfg, "check"], monkeypatch, capsys)
    assert code == 0
    lines = out.splitlines()
    assert "Cycles:        [PASS] 0" in lines
    assert "Flow cycles:   [INFO] 1" in lines
    assert "  @decision:c -> @decision:d -> @decision:c" in lines
    code, out = _run_main([str(ws), "--config", cfg, "check", "--json"], monkeypatch, capsys)
    data = json.loads(out)
    assert code == 0
    assert data["cycles"] is None
    assert data["flow_cycles"] == [
        [["@decision:c", "@decision:d"], ["@decision:d", "@decision:c"]]
    ]
    assert data["findings"] == []
    # without the config the same document is a causal cycle
    code, out = _run_main([str(ws), "check", "--json"], monkeypatch, capsys)
    data = json.loads(out)
    assert code == 1
    assert data["flow_cycles"] == []
    assert [f["code"] for f in data["findings"]] == ["E_CYCLE"]


def test_check_without_flow_cycles_has_no_flow_line_and_empty_json_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ws, cfg = _rc_workspace(tmp_path, {"a.md": _CAUSAL_LOOP})
    code, out = _run_main([str(ws), "--config", cfg, "check"], monkeypatch, capsys)
    assert code == 1
    assert "Flow cycles" not in out
    _, out = _run_main([str(ws), "--config", cfg, "check", "--json"], monkeypatch, capsys)
    data = json.loads(out)
    assert data["flow_cycles"] == []
    assert [f["code"] for f in data["findings"]] == ["E_CYCLE"]


def test_check_causal_cycle_beside_flow_cycle_fails_with_one_finding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ws, cfg = _rc_workspace(tmp_path, {"a.md": _CAUSAL_LOOP + "\n" + _FLOW_LOOP})
    code, out = _run_main([str(ws), "--config", cfg, "check", "--json"], monkeypatch, capsys)
    data = json.loads(out)
    assert code == 1
    assert [f["code"] for f in data["findings"]] == ["E_CYCLE"]
    assert len(data["flow_cycles"]) == 1


def test_cycles_command_flow_cycles_are_allowed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ws, cfg = _rc_workspace(tmp_path / "flow", {"a.md": _FLOW_LOOP})
    code, out = _run_main([str(ws), "--config", cfg, "cycles"], monkeypatch, capsys)
    assert code == 0
    assert out.splitlines() == [
        "DAG: yes (0 cycles)",
        "Flow cycles (allowed): 1",
        "  @decision:c -> @decision:d -> @decision:c",
    ]
    code, out = _run_main([str(ws), "cycles"], monkeypatch, capsys)  # no config
    assert code == 1
    assert "Flow cycles" not in out
    ws2, cfg2 = _rc_workspace(tmp_path / "both", {"a.md": _CAUSAL_LOOP + "\n" + _FLOW_LOOP})
    code, out = _run_main([str(ws2), "--config", cfg2, "cycles"], monkeypatch, capsys)
    assert code == 1
    assert out.splitlines()[0].startswith("DAG: NO")
    assert "Flow cycles (allowed): 1" in out


def test_workspace_causal_cycle_across_files_beside_a_flow_cycle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ws, cfg = _rc_workspace(
        tmp_path,
        {
            "a.md": "**Claim (A):** a [-> @claim:b (supports)].\n",
            "b.md": "**Claim (B):** b [-> @claim:a (supports)].\n\n" + _FLOW_LOOP,
        },
    )
    code, out = _run_main([str(ws), "--config", cfg, "check", "--json"], monkeypatch, capsys)
    data = json.loads(out)
    assert code == 1
    assert [f["code"] for f in data["findings"]] == ["E_CYCLE"]
    assert len(data["flow_cycles"]) == 1


_META_CONFIG = {
    "metadata": {"Claim": {"due": {"kind": "date"}, "status": {"values": ["open", "done"]}}}
}


_META_DOC = (
    "# Doc\n\n"
    "**Claim (A):** a. [-> @claim:b (supports)]\n\n"
    "> [meta: status] open\n"  # 5 ok
    "> [meta: due] soon\n"  # 6 invalid
    "> [meta: due] 2026-01-01\n"  # 7 repeat: duplicate only
    "> [meta: bogus] x\n"  # 8 unknown
    "> [meta: bogus] y\n\n"  # 9 repeat
    "**Claim (B):** b.\n\n"
    "> [meta: status] maybe\n"  # 13 invalid
)


def _meta_workspace(tmp_path: Path, doc: str = _META_DOC) -> Path:
    (tmp_path / "a.md").write_text(doc, encoding="utf-8")
    (tmp_path / "graph_config.json").write_text(json.dumps(_META_CONFIG), encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_check_strict_metadata_json_and_exit_codes(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    ws = _meta_workspace(tmp_path)
    plain = run("a.md", "check", "--json", cwd=ws)
    assert plain.returncode == 0, plain.stdout + plain.stderr
    report = json.loads(plain.stdout)
    assert report["unknown_metadata_keys"] == [] and report["invalid_metadata_values"] == []
    assert "Metadata:" not in run("a.md", "check", cwd=ws).stdout

    strict = run("a.md", "check", "--json", "--strict-metadata", cwd=ws)
    assert strict.returncode == 1, strict.stdout + strict.stderr
    report = json.loads(strict.stdout)
    assert [(f, ln) for f, ln, _ in report["unknown_metadata_keys"]] == [("a.md", 8)]
    assert [(f, ln) for f, ln, _ in report["invalid_metadata_values"]] == [("a.md", 6), ("a.md", 13)]
    assert [(f["code"], f["category"], f["line"]) for f in report["findings"]] == [
        ("E_UNKNOWN_METADATA_KEY", "unknown_metadata_keys", 8),
        ("E_INVALID_METADATA_VALUE", "invalid_metadata_values", 6),
        ("E_INVALID_METADATA_VALUE", "invalid_metadata_values", 13),
    ]
    # The graph is the same as without the flag.
    for key in ("nodes", "edges", "orphans", "cycles"):
        assert report[key] == json.loads(plain.stdout)[key]


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
@pytest.mark.parametrize(
    ("meta_line", "code"),
    [("> [meta: bogus] x", "E_UNKNOWN_METADATA_KEY"), ("> [meta: due] soon", "E_INVALID_METADATA_VALUE")],
    ids=["only-unknown-key", "only-invalid-value"],
)
def test_check_strict_metadata_exits_1_for_either_kind_alone(
    run: Callable[..., subprocess.CompletedProcess[str]], meta_line: str, code: str, tmp_path: Path
) -> None:
    """S19 [metadata-policy] item 6: each kind fails a strict run on its own. B cites A, so
    no E_ORPHAN_NODE finding holds the exit at 1."""
    ws = _meta_workspace(
        tmp_path,
        f"# D\n\n**Claim (A):** a.\n\n{meta_line}\n\n**Claim (B):** b. [-> @claim:a (supports)]\n",
    )
    plain = run("a.md", "check", "--json", cwd=ws)
    assert plain.returncode == 0, plain.stdout + plain.stderr
    assert json.loads(plain.stdout)["findings"] == []
    strict = run("a.md", "check", "--json", "--strict-metadata", cwd=ws)
    assert [f["code"] for f in json.loads(strict.stdout)["findings"]] == [code]
    assert strict.returncode == 1, strict.stdout + strict.stderr


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_check_strict_metadata_text_lists_one_line_per_finding(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    ws = _meta_workspace(tmp_path)
    proc = run("a.md", "check", "--strict-metadata", cwd=ws)
    assert proc.returncode == 1
    lines = proc.stdout.splitlines()
    at = lines.index("Metadata:      [FAIL] 3")
    assert [ln.split()[0] for ln in lines[at + 1 : at + 4]] == ["a.md:8", "a.md:6", "a.md:13"]
    assert len(lines) == at + 4


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_check_strict_metadata_passes_clean_metadata_and_reads_no_schema_as_open(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    ws = _meta_workspace(
        tmp_path,
        "# D\n\n**Claim (A):** a.\n\n> [meta: status] open\n\n"
        "**Claim (B):** b. [-> @claim:a (supports)]\n\n> [meta: due] 2026-02-28\n",
    )
    proc = run("a.md", "check", "--strict-metadata", cwd=ws)
    assert proc.returncode == 0, proc.stdout
    assert "Metadata:" not in proc.stdout
    # A type with no entry (Goal) and no "*" entry is not checked, in a workspace too.
    (ws / "b.md").write_text(
        "# B\n\n**Goal (G):** g. [-> @claim:a (supports)]\n\n> [meta: any] x\n", encoding="utf-8"
    )
    proc = run(".", "check", "--json", "--strict-metadata", cwd=ws)
    assert proc.returncode == 0, proc.stdout
    assert json.loads(proc.stdout)["unknown_metadata_keys"] == []


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_check_strict_metadata_over_a_workspace_names_each_file(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    ws = _meta_workspace(tmp_path, "# A\n\n**Claim (A):** a.\n\n> [meta: bogus] x\n")
    (ws / "b.md").write_text(
        "# B\n\n**Claim (B):** b. [-> @claim:a (supports)]\n\n> [meta: due] never\n", encoding="utf-8"
    )
    proc = run(".", "check", "--json", "--strict-metadata", cwd=ws)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    report = json.loads(proc.stdout)
    assert [(f, ln) for f, ln, _ in report["unknown_metadata_keys"]] == [("a.md", 5)]
    assert [(f, ln) for f, ln, _ in report["invalid_metadata_values"]] == [("b.md", 5)]
    text = run(".", "check", "--strict-metadata", cwd=ws).stdout
    assert "Metadata:      [FAIL] 2" in text


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
@pytest.mark.parametrize(
    ("parser", "flags", "drop"),
    [
        ("nosuch", "--strict-qualifiers", "drop the flag"),
        ("nosuch", "--strict-metadata", "drop the flag"),
        ("nosuch", "--strict-qualifiers --strict-metadata", "drop the flags"),
        ("", "--strict-metadata", "drop the flag"),
    ],
    ids=["qualifiers", "metadata", "both", "empty-name"],
)
def test_check_strict_flags_with_non_default_parser_exit_1(
    run: Callable[..., subprocess.CompletedProcess[str]],
    parser: str,
    flags: str,
    drop: str,
    tmp_path: Path,
) -> None:
    """The strict checks read the default grammar only, so another --parser is one error
    line naming the flags given, as for lint: the plugin's own nodes would pass unchecked.
    The module is not imported (neither name can be)."""
    (tmp_path / "a.md").write_text("**Claim (A):** a.\n", encoding="utf-8")
    # --json gives the same line; one case runs it.
    for more in ([], ["--json"]) if flags == "--strict-qualifiers" else ([],):
        proc = run("--parser", parser, "a.md", "check", *flags.split(), *more, cwd=tmp_path)
        assert (proc.returncode, proc.stdout, proc.stderr) == (
            1,
            "",
            f"Error: check {flags} checks the default grammar only; --parser '{parser}' is not "
            f"supported ({drop}, omit --parser, or pass prosedag.parsers.markdown_parser)\n",
        ), more


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_check_strict_flags_accept_the_default_parser_by_name(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    ws = _meta_workspace(tmp_path)
    args = ("a.md", "check", "--strict-qualifiers", "--strict-metadata")
    omitted = run(*args, cwd=ws)
    named = run("--parser", "prosedag.parsers.markdown_parser", *args, cwd=ws)
    assert "Metadata:      [FAIL] 3" in omitted.stdout
    assert (named.returncode, named.stdout, named.stderr) == (1, omitted.stdout, "")


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_check_strict_qualifiers_skips_a_header_that_declares_no_node(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """S12 [qualifier-policy] item 3: only a node's qualifier is checked. The header with the
    bad alias tag '[@x#]' declares none; lint still warns."""
    clean = "**Claim (A):** a. [-> @claim:b (supports)]\n\n**Claim (B):** b.\n\n"
    no_node = "**Requirement [Bogus] (E) [@x#]:** e.\n"
    ws = tmp_path
    (ws / "a.md").write_text(clean + no_node, encoding="utf-8")
    strict = ("check", "--json", "--strict-qualifiers")
    proc = run("a.md", *strict, cwd=ws)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert json.loads(proc.stdout)["findings"] == []
    assert "a.md:5 [W_UNKNOWN_QUALIFIER]" in run("a.md", "lint", cwd=ws).stdout

    # A node is still reported beside it, on a header wrapped over two lines too, however
    # the path is spelled ('./a.md' is the parser's file name, 'a.md' is lint's).
    node = "\n**Requirement [Bogus]\n(F):** f. [-> @claim:b (supports)]\n"
    (ws / "a.md").write_text(clean + no_node + node, encoding="utf-8")
    for given in ("a.md", "./a.md"):
        proc = run(given, *strict, cwd=ws)
        assert proc.returncode == 1, (given, proc.stdout, proc.stderr)
        report = json.loads(proc.stdout)
        assert [ln for _, ln, _ in report["unknown_qualifiers"]] == [7], given
        assert [f["code"] for f in report["findings"]] == ["E_UNKNOWN_QUALIFIER"], given

    # The line is matched per file: b.md declares a node on the line of a.md's no-node header.
    (ws / "a.md").write_text(clean + no_node, encoding="utf-8")
    (ws / "b.md").write_text(
        "# B\n\nb\n\n**Requirement [Bogus] (G):** g. [-> @claim:b (supports)]\n", encoding="utf-8"
    )
    report = json.loads(run(".", *strict, cwd=ws).stdout)
    assert [(f, ln) for f, ln, _ in report["unknown_qualifiers"]] == [("b.md", 5)]


_BAD_QUALIFIER = "**Requirement [Bogus] (E):**"


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
@pytest.mark.parametrize(
    ("doc", "line"),
    [
        (f"# D\n\n## {_BAD_QUALIFIER} e.\n", 3),
        (f"# D\n\n{_BAD_QUALIFIER} e.\n---\n", 3),
        (f"# D\n\n- x\n- {_BAD_QUALIFIER} e.\n", 4),
        (f"# D\n\n-\n  {_BAD_QUALIFIER} e.\n", 4),
        (f"# D\n\n> x\n>\n> {_BAD_QUALIFIER} e.\n", 5),
        (f"---\ntitle: d\n---\n\n{_BAD_QUALIFIER} e.\n", 5),
        (f"# D\r\n\r\nx\r\n\r\n{_BAD_QUALIFIER} e.\r\n", 5),
    ],
    ids=["atx", "setext", "list-item", "bare-list-marker", "blockquote", "frontmatter", "crlf"],
)
def test_check_strict_qualifiers_reports_a_node_in_every_block(
    run: Callable[..., subprocess.CompletedProcess[str]], doc: str, line: int, tmp_path: Path
) -> None:
    """The strict check keeps a lint warning only on the line of a declared node, so the
    parser and the linter must give a header the same line, whatever block holds it: a
    difference would drop the finding and pass the run."""
    (tmp_path / "a.md").write_bytes(doc.encode())
    exported = json.loads(run("a.md", "export", "--format", "json", cwd=tmp_path).stdout)
    assert exported["nodes"] == ["@requirement:e"]
    assert exported["attrs"]["@requirement:e"]["qualifier"] == "Bogus"
    proc = run("a.md", "check", "--json", "--strict-qualifiers", cwd=tmp_path)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    report = json.loads(proc.stdout)
    assert [(f, ln) for f, ln, _ in report["unknown_qualifiers"]] == [("a.md", line)]


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_check_strict_metadata_skips_a_header_that_declares_no_node(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """S19 [metadata-policy] item 4: only a node's metadata is checked. A header with the bad
    alias tag '[@x#]' declares no node, so the line under it sets no metadata; with a valid
    tag the same line is reported."""
    (tmp_path / "graph_config.json").write_text(
        json.dumps({"metadata": {"Requirement": {"status": {}}}}), encoding="utf-8"
    )
    doc = "**Requirement (E) [@{}]:** e.\n\n> [meta: bogus] x\n"
    for tag, want in (("x#", []), ("x", [("a.md", 3)])):
        (tmp_path / "a.md").write_text(doc.format(tag), encoding="utf-8")
        report = json.loads(run("a.md", "check", "--json", "--strict-metadata", cwd=tmp_path).stdout)
        assert report["nodes"] == len(want), tag
        assert [(f, ln) for f, ln, _ in report["unknown_metadata_keys"]] == want, tag


_HINT_DOC = "**Claim (A):** a.\n\n**Claim (B):** b [-> @claim:a, @claim:a] [-> @claim:a (supports)].\n"


_HINT_LINE = (
    "t.md:3 [H_UNTYPED_ARROW] hint: '[-> @claim:a, @claim:a]' cites @claim:a, @claim:a "
    "with no relation, which adds no edge; write '[ref: @claim:a, @claim:a]'\n"
)


_BOTH_RUNNERS = pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])


@_BOTH_RUNNERS
def test_lint_prints_a_hint_with_its_label_and_counts_it_apart_from_warnings(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    (tmp_path / "t.md").write_text(_HINT_DOC, encoding="utf-8")
    proc = run("t.md", "lint", cwd=tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert proc.stdout == _HINT_LINE + "\n0 warning(s), 1 hint(s).\n"
    # A warning beside the hint: both lines, both counts.
    (tmp_path / "t.md").write_text(_HINT_DOC + "\nx [->@claim:a (supports)].\n", encoding="utf-8")
    proc = run("t.md", "lint", cwd=tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    lines = proc.stdout.splitlines()
    assert lines[0] == _HINT_LINE.rstrip("\n")
    assert lines[1].startswith("t.md:5 [W_UNSPACED_ARROW] ")
    assert lines[-1] == "1 warning(s), 1 hint(s)."


@_BOTH_RUNNERS
def test_lint_with_no_hint_keeps_its_summary(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    (tmp_path / "t.md").write_text("**Claim (A):** a.\n\n**Claim (B):** b [ref: @claim:a].\n")
    assert run("t.md", "lint", cwd=tmp_path).stdout == "0 warnings.\n"
    (tmp_path / "t.md").write_text("**Claim (A):** a [->@claim:a (supports)].\n", encoding="utf-8")
    assert run("t.md", "lint", cwd=tmp_path).stdout.endswith("\n1 warning(s).\n")


@_BOTH_RUNNERS
def test_strict_lint_exits_0_with_hints_only_and_1_with_a_warning(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    doc = tmp_path / "t.md"
    doc.write_text(_HINT_DOC, encoding="utf-8")
    for flags in ([], ["--strict-lint"]):
        proc = run("t.md", "lint", *flags, cwd=tmp_path)
        assert proc.returncode == 0, proc.stdout + proc.stderr
    doc.write_text(_HINT_DOC + "\nx [->@claim:a (supports)].\n", encoding="utf-8")
    assert run("t.md", "lint", cwd=tmp_path).returncode == 0
    proc = run("t.md", "lint", "--strict-lint", cwd=tmp_path)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "1 warning(s), 1 hint(s)." in proc.stdout


@_BOTH_RUNNERS
def test_no_hint_for_a_citation_with_a_dropped_item(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """rk-review-rulings (1): it draws W_MALFORMED_CITATION, and the hint comes after the fix."""
    (tmp_path / "t.md").write_text(
        "**Claim (A):** a.\n\n**Claim (B):** b [-> @claim:a, junk].\n", encoding="utf-8"
    )
    proc = run("t.md", "lint", "--strict-lint", cwd=tmp_path)
    assert proc.returncode == 1
    assert "[W_MALFORMED_CITATION]" in proc.stdout and "H_UNTYPED_ARROW" not in proc.stdout
    assert proc.stdout.endswith("\n1 warning(s).\n")


@_BOTH_RUNNERS
def test_check_is_unchanged_by_hints(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    (tmp_path / "t.md").write_text(_HINT_DOC, encoding="utf-8")
    (tmp_path / "r.md").write_text(_HINT_DOC.replace("[-> @claim:a, @claim:a]", "[ref: @claim:a, @claim:a]"))
    plain = run("t.md", "check", "--json", cwd=tmp_path)
    ref = run("r.md", "check", "--json", cwd=tmp_path)
    assert plain.returncode == ref.returncode == 0, plain.stdout + plain.stderr
    assert json.loads(plain.stdout) == json.loads(ref.stdout)
    assert "H_UNTYPED_ARROW" not in plain.stdout and "hint" not in plain.stdout.lower()


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_check_dangling_ref_from_root_formats_file_and_line(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """A workspace dangling citation at document root formats provenance as '<file>:<line>'."""
    (tmp_path / "a.md").write_text(
        "# A\n\nSee [-> @claim:ghost].\n\n**Claim (A):** a.\n", encoding="utf-8"
    )
    (tmp_path / "b.md").write_text(
        "# B\n\n**Claim (B):** b. [-> @claim:a (supports)]\n", encoding="utf-8"
    )
    proc = run(str(tmp_path), "check")
    assert proc.returncode == 1
    assert f"@claim:ghost  ({tmp_path / 'a.md'}:3)" in proc.stdout, proc.stdout


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_refs_text_truncates_beyond_three_sites(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """Text-mode refs shows at most 3 sites per target and appends '… N more' for the rest."""
    doc = tmp_path / "many.md"
    doc.write_text(
        "# Many\n\n"
        "**Claim (T):** target.\n\n"
        "**Claim (A):** a. [-> @claim:t (supports)]\n\n"
        "**Claim (B):** b. [-> @claim:t (supports)]\n\n"
        "**Claim (C):** c. [-> @claim:t (supports)]\n\n"
        "**Claim (D):** d. [-> @claim:t (supports)]\n",
        encoding="utf-8",
    )
    proc = run(str(doc), "refs")
    assert proc.returncode == 0, proc.stderr
    assert "@claim:t  (4 citations)" in proc.stdout, proc.stdout
    assert proc.stdout.count("    line ") == 3, proc.stdout
    assert "    … 1 more\n" in proc.stdout, proc.stdout


_NO_ATTR_REF_PARSER = """\
from prosedag.ir import GraphIR


def parse(doc_path, config=None):
    return GraphIR(
        nodes={"@claim:a"},
        edges=[],
        attrs={},
        refs={"@claim:a": [(2, "@claim:no_attr_src")]},
    )
"""


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_refs_json_site_file_is_none_without_attr_or_root(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """refs --json records file=null when a citation source has no NodeAttr and is not ':root'."""
    (tmp_path / "no_attr_ref_parser.py").write_text(_NO_ATTR_REF_PARSER, encoding="utf-8")
    (tmp_path / "a.md").write_text("**Claim (A):** a.\n", encoding="utf-8")
    env = {"PYTHONPATH": os.pathsep.join([str(tmp_path), str(ROOT)])}
    proc = run("--parser", "no_attr_ref_parser", "a.md", "refs", "--json", cwd=tmp_path, env=env)
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["citations"] == [
        {
            "file": None,
            "line": 2,
            "source": "@claim:no_attr_src",
            "target": "@claim:a",
            "resolved": "@claim:a",
            "declared": None,
        }
    ]


def test_written_targets_falls_back_when_dangling_edge_targets_absent() -> None:
    """_written_targets falls back to each dangling edge's target when dangling_edge_targets is empty."""
    from prosedag.cli.query import _written_targets
    from prosedag.ir import ValidationResult

    result = ValidationResult(
        dangling_edges=[("@claim:a", "@claim:missing", "supports")],
        dangling_cites={},
        provenance_mismatches=[],
    )
    assert _written_targets(result) == [["@claim:missing"]]


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_check_reads_a_file_with_a_bom_like_its_copy_without_one(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """Regression: a leading UTF-8 byte-order mark is an encoding signature (S14
    [immutable-syntax]), so it does not hide the orphan declared on line 1."""
    text = (
        b"**Claim (Lonely):** cited by nothing.\n\n"
        b"**Claim (A):** a [-> @claim:b (supports)].\n\n"
        b"**Claim (B):** b.\n"
    )
    verdicts = []
    for name, data in (("bom", b"\xef\xbb\xbf" + text), ("plain", text)):
        (tmp_path / name).mkdir()
        doc = tmp_path / name / "doc.md"
        doc.write_bytes(data)
        proc = run(str(doc), "check", "--json")
        verdicts.append((proc.returncode, json.loads(proc.stdout)["nodes"]))
    assert verdicts == [(1, 3), (1, 3)]


_BAD_RESULT_PARSER = """\
import os
from types import SimpleNamespace

from prosedag.ir import GraphIR


def parse(doc_path, config=None):
    case = os.environ["BAD_RESULT"]
    ok = {"nodes": {"@claim:a", "@claim:b"}, "edges": [("@claim:a", "@claim:b", "supports")]}
    bad = {
        "none": None,
        "dict": ok,
        "no-edges": SimpleNamespace(nodes=ok["nodes"]),
        "list-nodes": SimpleNamespace(nodes=["@claim:a"], edges=[]),
        "int-node": GraphIR({"@claim:a", 7}, []),
        "edges-none": SimpleNamespace(nodes=ok["nodes"], edges=None),
        "edges-set": SimpleNamespace(nodes=ok["nodes"], edges=set(ok["edges"])),
        "2-tuple-edge": GraphIR(ok["nodes"], [("@claim:a", "@claim:b")]),
        "int-endpoint": GraphIR(ok["nodes"], [("@claim:a", 7, "supports")]),
        "str-edge": GraphIR(ok["nodes"], ["abc"]),
        "unhashable-relation": GraphIR(ok["nodes"], [("@claim:a", "@claim:b", ["x"])]),
        "cross-edge": GraphIR(ok["nodes"], ok["edges"], cross_edges=[(1, 2, 3)]),
        "superseded": GraphIR(ok["nodes"], ok["edges"], superseded=["abc"]),
        "list-attrs": GraphIR(ok["nodes"], ok["edges"], attrs=[("@claim:a", None)]),
        "str-refs": GraphIR(ok["nodes"], ok["edges"], refs="x"),
        "list-classes": GraphIR(ok["nodes"], ok["edges"], relation_classes=["flow"]),
        "str-sites": GraphIR(ok["nodes"], ok["edges"], edge_sites="abc"),
        "3-tuple-site": GraphIR(ok["nodes"], ok["edges"], edge_sites=ok["edges"]),
        "int-site": GraphIR(ok["nodes"], ok["edges"], edge_sites=[("a", 7, "r", 1)]),
        "zero-line": GraphIR(
            ok["nodes"], ok["edges"], edge_sites=[("a", "b", "r", 1), ("a", "b", "r", 0)]
        ),
        "str-line": GraphIR(ok["nodes"], ok["edges"], edge_sites=[("a", "b", "r", "3")]),
    }
    return bad[case]
"""


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
@pytest.mark.parametrize(
    ("case", "target", "reason"),
    [
        ("none", "d/a.md", "parse() returned None"),
        ("dict", "d/a.md", "it has no 'nodes'"),
        ("no-edges", "d/a.md", "it has no 'edges'"),
        ("list-nodes", "d/a.md", "'nodes' is not a set"),
        ("int-node", "d/a.md", "'nodes' holds a node ID that is not a str"),
        ("edges-none", "d/a.md", "'edges' is not a list"),
        ("edges-set", "d/a.md", "'edges' is not a list"),
        ("2-tuple-edge", "d/a.md", "'edges[0]' is not a (source, target, relation) tuple"),
        ("int-endpoint", "d/a.md", "'edges[0]' has a source or target that is not a str"),
        ("str-edge", "d/a.md", "'edges[0]' is not a (source, target, relation) tuple"),
        ("unhashable-relation", "d/a.md", "'edges[0]' has a relation that is not hashable"),
        ("cross-edge", "d/a.md", "'cross_edges[0]' has a source or target that is not a str"),
        ("superseded", "d/a.md", "'superseded[0]' is not a (source, target, relation) tuple"),
        ("list-attrs", "d/a.md", "'attrs' is not a dict"),
        ("str-refs", "d/a.md", "'refs' is not a dict"),
        ("list-classes", "d/a.md", "'relation_classes' is not a dict"),
        ("str-sites", "d/a.md", "'edge_sites' is not a list"),
        ("3-tuple-site", "d/a.md", "'edge_sites[0]' is not a (source, target, relation, line) tuple"),
        ("int-site", "d/a.md", "'edge_sites[0]' has a source or target that is not a str"),
        ("zero-line", "d/a.md", "'edge_sites[1]' has a line that is not a positive int"),
        ("str-line", "d/a.md", "'edge_sites[0]' has a line that is not a positive int"),
        pytest.param(
            "int-endpoint", "d", "'edges[0]' has a source or target that is not a str",
            id="workspace",
        ),
    ],
)
def test_parser_result_without_the_graphir_shape_is_one_error_line(
    run: Callable[..., subprocess.CompletedProcess[str]],
    case: str,
    target: str,
    reason: str,
    tmp_path: Path,
) -> None:
    """Regression (R7 [boundary-validation]): a --parser module whose parse() returns
    no GraphIR shape (None, a dict, list nodes, a non-str node ID, edges that are no
    list, a 2-item edge, a non-str endpoint, an unhashable relation, a non-dict
    optional field) is one error line naming the module, exit 1, not a traceback,
    for a document and a workspace. The shape is checked, not the class, so the
    standalone script reads the package's GraphIR the same way."""
    (tmp_path / "badresult.py").write_text(_BAD_RESULT_PARSER, encoding="utf-8")
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "a.md").write_text("x\n", encoding="utf-8")
    env = {"PYTHONPATH": os.pathsep.join([str(tmp_path), str(ROOT)]), "BAD_RESULT": case}
    proc = run(target, "--parser", "badresult", "check", cwd=tmp_path, env=env)
    _one_error_line(proc, f"Error: --parser 'badresult' did not return a GraphIR: {reason}")


_LOOSE_RESULT_PARSER = """\
import os
from collections.abc import Set
from types import MappingProxyType, SimpleNamespace


class Nodes(Set):
    def __init__(self, items):
        self._items = frozenset(items)

    def __contains__(self, item):
        return item in self._items

    def __iter__(self):
        return iter(self._items)

    def __len__(self):
        return len(self._items)


def parse(doc_path, config=None):
    case = os.environ["LOOSE_RESULT"]
    nodes = frozenset({"@claim:a", "@claim:b"})
    edges = [("@claim:a", "@claim:b", 7)]
    optional = None
    if case == "list-edge":
        edges = [["@claim:a", "@claim:b", "supports"]]
    elif case == "tuple-edges":
        edges = tuple(edges)
    elif case == "abc-set-nodes":
        nodes = Nodes(nodes)
    elif case == "empty-optionals":
        optional = []
    elif case == "mapping-optionals":
        return SimpleNamespace(
            nodes=nodes, edges=edges, refs=MappingProxyType({"@claim:b": [(1, "@claim:a")]}),
            attrs=MappingProxyType({}), relation_classes=MappingProxyType({"other": "flow"}),
        )
    return SimpleNamespace(
        nodes=nodes, edges=edges, attrs=optional, refs=optional, cross_edges=optional,
        relation_classes=optional,
    )
"""


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
@pytest.mark.parametrize(
    "case",
    [
        "hashable-relation", "list-edge", "tuple-edges", "abc-set-nodes", "empty-optionals",
        "mapping-optionals",
    ],
)
def test_parser_result_shape_check_accepts_what_ran_before_it(
    run: Callable[..., subprocess.CompletedProcess[str]], case: str, tmp_path: Path
) -> None:
    """The --parser result check keeps accepting the results that ran before it: a
    frozenset or other Set of nodes, a hashable non-str relation, an edge written as
    a list, edges in a tuple, and empty, None or non-dict Mapping optional fields."""
    (tmp_path / "looseresult.py").write_text(_LOOSE_RESULT_PARSER, encoding="utf-8")
    (tmp_path / "a.md").write_text("x\n", encoding="utf-8")
    env = {"PYTHONPATH": os.pathsep.join([str(tmp_path), str(ROOT)]), "LOOSE_RESULT": case}
    proc = run("a.md", "--parser", "looseresult", "edges", cwd=tmp_path, env=env)
    assert (proc.returncode, proc.stderr) == (0, ""), proc.stderr
    assert "@claim:a" in proc.stdout


_OBJECT_RELATION_PARSER = """\
from prosedag.ir import GraphIR


class Relation:
    def __str__(self):
        return "obj-rel"


def parse(doc_path, config=None):
    return GraphIR({"@claim:a"}, [("@claim:a", "@claim:gone", Relation())])
"""


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
@pytest.mark.parametrize("json_flag", [[], ["--json"]], ids=["text", "json"])
def test_check_writes_a_non_str_relation_as_its_str(
    run: Callable[..., subprocess.CompletedProcess[str]], json_flag: list[str], tmp_path: Path
) -> None:
    """Regression: a --parser module's relation may be any hashable object; check and
    check --json write one on a dangling edge as its str(), exit 1, not a
    TypeError from json.dumps."""
    (tmp_path / "objrel.py").write_text(_OBJECT_RELATION_PARSER, encoding="utf-8")
    (tmp_path / "a.md").write_text("x\n", encoding="utf-8")
    env = {"PYTHONPATH": os.pathsep.join([str(tmp_path), str(ROOT)])}
    proc = run("a.md", "--parser", "objrel", "check", *json_flag, cwd=tmp_path, env=env)
    assert (proc.returncode, proc.stderr) == (1, ""), proc.stderr
    if json_flag:
        report = json.loads(proc.stdout)
        assert report["dangling_edges"] == [["@claim:a", "@claim:gone", "obj-rel"]]
    else:
        assert "@claim:a →(obj-rel)→ @claim:gone" in proc.stdout


_UNJSONABLE_EXTRA_PARSER = """\
import datetime

from prosedag.ir import GraphIR, NodeAttr


class Opaque:
    def __str__(self):
        return "opaque"


def parse(doc_path, config=None):
    extra = {
        "tags": {"delta", "alpha", "echo", "charlie", "bravo", "golf", "foxtrot"},
        "frozen": frozenset({2, 1, 3}),
        "when": datetime.date(2026, 1, 2),
        "obj": Opaque(),
        "keys": {"k": 1}.keys(),
        "n": [1],
    }
    attrs = {"@claim:a": NodeAttr(type="Claim", topic="A", extra=extra)}
    return GraphIR({"@claim:a"}, [], attrs)
"""


@pytest.mark.parametrize("run", [_run_package, _run_amalgam], ids=["package", "amalgam"])
def test_export_json_writes_an_unjsonable_extra_value_as_text(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """Regression (R6 [error-handling], P8 [output-determinism]): NodeAttr.extra is
    free-form, so export --format json writes a value JSON cannot hold as a string,
    exit 0, not a TypeError: a set as its items' reprs, sorted, in braces, the same
    under every hash seed; a date or any other object as its str(), a value asdict
    cannot copy (dict.keys()) included. A JSON value stays as it is."""
    (tmp_path / "extraparser.py").write_text(_UNJSONABLE_EXTRA_PARSER, encoding="utf-8")
    (tmp_path / "a.md").write_text("x\n", encoding="utf-8")
    path = os.pathsep.join([str(tmp_path), str(ROOT)])
    outputs = set()
    for seed in ("0", "1", "2", "3"):
        env = {"PYTHONPATH": path, "PYTHONHASHSEED": seed}
        proc = run("a.md", "--parser", "extraparser", "export", "--format", "json",
                   cwd=tmp_path, env=env)
        assert (proc.returncode, proc.stderr) == (0, ""), proc.stderr
        outputs.add(proc.stdout)
    assert len(outputs) == 1
    extra = json.loads(outputs.pop())["attrs"]["@claim:a"]["extra"]
    assert extra == {
        "tags": "{'alpha', 'bravo', 'charlie', 'delta', 'echo', 'foxtrot', 'golf'}",
        "frozen": "{1, 2, 3}",
        "when": "2026-01-02",
        "obj": "opaque",
        "keys": "dict_keys(['k'])",
        "n": [1],
    }


_PACKAGE_PARSE_PLUGIN = "from prosedag.parsers.markdown_parser import parse  # noqa: F401\n"


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
@pytest.mark.parametrize("case", ["config", "duplicate", "nesting"])
def test_package_errors_raised_by_a_parser_plugin_are_reported(
    run: Callable[..., subprocess.CompletedProcess[str]], case: str, tmp_path: Path
) -> None:
    """Regression: a --parser module that delegates to the installed package's parser
    raises the package's ConfigError, DuplicateNodeError or NestingLimitError, which
    the standalone script's own classes are not; both runners print what the default
    parser gives for the same input (the config error line, the E_DUPLICATE_NODE_ID
    message, the nesting line), exit 1, not a traceback."""
    (tmp_path / "pkgparse.py").write_text(_PACKAGE_PARSE_PLUGIN, encoding="utf-8")
    (tmp_path / "bad.json").write_text("{not json\n", encoding="utf-8")
    doc = {
        "config": "x\n",
        "duplicate": "**Claim (a):** One.\n\n**Claim (a):** Two.\n",
        "nesting": ">" * 100 + " x\n",
    }[case]
    (tmp_path / "a.md").write_text(doc, encoding="utf-8")
    args = ["a.md"] + (["--config", "bad.json"] if case == "config" else [])
    env = {"PYTHONPATH": os.pathsep.join([str(tmp_path), str(ROOT)])}
    expected = run(*args, "check", cwd=tmp_path, env=env)
    proc = run(*args, "--parser", "pkgparse", "check", cwd=tmp_path, env=env)
    assert proc.returncode == expected.returncode == 1
    assert proc.stderr == expected.stderr, proc.stderr
    assert proc.stderr.startswith(("Error: ", "E_DUPLICATE_NODE_ID: ")), proc.stderr
    assert "Traceback" not in proc.stderr and proc.stdout == ""


_OWN_ERROR_PARSER = """\
import os


class ConfigError(ValueError):
    pass


class DuplicateNodeError(ValueError):
    pass


def parse(doc_path, config=None):
    raise {"ValueError": ValueError, "ConfigError": ConfigError,
           "DuplicateNodeError": DuplicateNodeError}[os.environ["OWN_ERROR"]]("own error")
"""


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
@pytest.mark.parametrize("error", ["ValueError", "ConfigError", "DuplicateNodeError"])
def test_a_parser_plugins_own_value_error_propagates(
    run: Callable[..., subprocess.CompletedProcess[str]], error: str, tmp_path: Path
) -> None:
    """A --parser module's own ValueError propagates as before, also from a class of
    its own named ConfigError or DuplicateNodeError: only the runner's classes and
    the installed package's copies, matched by module and name, are reported."""
    (tmp_path / "ownerror.py").write_text(_OWN_ERROR_PARSER, encoding="utf-8")
    (tmp_path / "a.md").write_text("x\n", encoding="utf-8")
    env = {"PYTHONPATH": os.pathsep.join([str(tmp_path), str(ROOT)]), "OWN_ERROR": error}
    with pytest.raises(ValueError, match="own error") as exc:
        run("a.md", "--parser", "ownerror", "check", cwd=tmp_path, env=env)
    assert type(exc.value).__name__ == error


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
@pytest.mark.parametrize(
    "command",
    [
        ["check"],
        ["check", "--json"],
        ["cycles"],
        ["chain"],
        ["edges"],
        ["refs"],
        ["ancestors", "@claim:a"],
        ["descendants", "@claim:a"],
        ["export"],
        ["search", "claim"],
    ],
    ids=" ".join,
)
def test_graph_commands_reject_a_document_nested_past_the_limit(
    run: Callable[..., subprocess.CompletedProcess[str]], command: list[str], tmp_path: Path
) -> None:
    """S14 [immutable-syntax] *Nesting limit*: one Error: line naming the file of the
    workspace and the first line not read, exit 1, no output."""
    (tmp_path / "ws").mkdir()
    (tmp_path / "ws" / "a.md").write_text("**Claim (A):** a.\n", encoding="utf-8")
    (tmp_path / "ws" / "b.md").write_text("x\n\n" + ">" * 100 + " x\n", encoding="utf-8")
    _one_error_line(
        run("ws", *command, cwd=tmp_path),
        "Error: ws/b.md: line 3 is nested 100 or more levels deep (a list item counts 2, "
        "a blockquote 1), which is not read; nest the lists or blockquotes less deeply",
    )


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
@pytest.mark.parametrize("strict", [[], ["--strict-lint"]], ids=["default", "strict"])
def test_lint_fails_on_the_nesting_limit_and_reads_the_rest(
    run: Callable[..., subprocess.CompletedProcess[str]], strict: list[str], tmp_path: Path
) -> None:
    """E_NESTING_LIMIT exits 1 with or without --strict-lint, once per document of a
    workspace; a skip in a blockquote ends with it, so later lines are still linted."""
    (tmp_path / "ws").mkdir()
    deep = ">" * 100 + " x\n"
    (tmp_path / "ws" / "a.md").write_text(
        f"{deep}\n{deep}\n**Claim (A):** a [-> @claim:a (suports)].\n", encoding="utf-8"
    )
    proc = run("ws", "lint", *strict, cwd=tmp_path)
    assert proc.returncode == 1
    found = [line.split(" ", 2)[:2] for line in proc.stdout.splitlines() if line.startswith("ws")]
    assert found == [
        ["ws/a.md:1", "[E_NESTING_LIMIT]"],
        ["ws/a.md:5", "[W_UNKNOWN_RELATION]"],
    ]


def _places(findings: list[dict[str, Any]]) -> list[tuple[str, Any, Any]]:
    return [(f["code"], f["file"], f["line"]) for f in findings]


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_check_json_cycle_locations_first_line_and_containment(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """S21 [diagnostic-reporting]: one place per edge of a cycle, the first line of an
    edge written twice, the child's line for a containment edge."""
    (tmp_path / "a.md").write_text(
        "**Claim (A):** a.\n\n- **Claim (B):** b [-> @claim:c (supports)].\n", encoding="utf-8"
    )
    (tmp_path / "b.md").write_text(
        "**Claim (C):** c\n[-> @claim:a (supports)]\n[-> @claim:a (supports)].\n\n"
        "> [edge: supports] -> @claim:a\n",
        encoding="utf-8",
    )
    report = json.loads(run("./", "check", "--json", cwd=tmp_path).stdout)
    (cycle,) = report["findings"]
    assert cycle["cycle"] == [
        ["@claim:a", "@claim:b"], ["@claim:b", "@claim:c"], ["@claim:c", "@claim:a"],
    ]
    assert cycle["locations"] == [["a.md", 3], ["a.md", 3], ["b.md", 2]]
    assert (cycle["file"], cycle["line"]) == ("a.md", 3)
    assert list(cycle)[-4:] == ["cycle", "file", "line", "locations"]


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
@pytest.mark.parametrize(
    "first",
    [
        "x [-> @DUP (supports)].",
        "x [ref: @DUP].",
        "x [-> @DUP].",
        "> [edge: supports] -> @DUP",
        "x [ref: b.md#@DUP].",
    ],
    ids=["typed", "ref", "untyped", "edge-block", "file-part"],
)
def test_check_json_ambiguous_alias_first_citation(
    run: Callable[..., subprocess.CompletedProcess[str]], first: str, tmp_path: Path
) -> None:
    """The first citation of an ambiguous alias, in the order check reads the files."""
    (tmp_path / "a.md").write_text(f"**Claim (N):** n.\n\n{first}\n", encoding="utf-8")
    (tmp_path / "b.md").write_text(
        "**Claim (One) [@DUP]:** [ref: @DUP].\n\n**Claim (Two) [@DUP]:** two.\n",
        encoding="utf-8",
    )
    report = json.loads(run(".", "check", "--json", cwd=tmp_path).stdout)
    (found,) = [f for f in report["findings"] if f["code"] == "E_AMBIGUOUS_TARGET"]
    assert (found["file"], found["line"]) == ("a.md", 3)
    assert found["locations"] == [["b.md", 1], ["b.md", 3]]


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
@pytest.mark.parametrize("name", ["d.md", "a#b c.md", "@x.md", "./@x.md", " lead.md", "x#@claim:a.md"])
def test_check_json_places_in_oddly_named_files(
    run: Callable[..., subprocess.CompletedProcess[str]], name: str, tmp_path: Path
) -> None:
    """A root-level citation has no node to take its file from: the file is still
    the document as typed, as a declared node's is."""
    (tmp_path / name).write_text(
        "r [-> @claim:gone (supports)] [ref: nowhere.md#@claim:a].\n\n"
        "**Claim (A):** a [-> @claim:gone (supports)].\n\n"
        "> [edge: supports] -> other.md#@claim:lost\n\n"
        "**Claim (B):** b.\n\n"
        "> [edge: supports] -> no.md#@claim:a\n",
        encoding="utf-8",
    )
    report = json.loads(run(name, "check", "--json", cwd=tmp_path).stdout)
    assert _places(report["findings"]) == [
        ("E_ORPHAN_EDGE", name, 1),
        ("E_TARGET_NOT_FOUND", name, 3),
        ("E_FILE_NOT_FOUND", name, 5),
        ("E_FILE_NOT_FOUND", name, 1),
        ("E_FILE_NOT_FOUND", name, 9),
    ]


_UNPLACED_PARSER = '''\
from types import SimpleNamespace

def parse(doc_path, config=None):
    return SimpleNamespace(
        nodes={"a", "b", "c", "d", "e"},
        edges=[("a", "b", "r"), ("b", "a", "r"), ("c", "zzz", "r"), ("ghost", "a", "r"),
               ("d", "DUP", "r")],
        attrs=ATTRS,
    )
'''


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
@pytest.mark.parametrize(
    "attrs",
    [
        "None",
        "{}",
        "{n: SimpleNamespace(aliases=['DUP'] if n in 'de' else [], parent_id=p, line=None)"
        " for n, p in zip('abcde', [None, 'a', None, None, None])}",
    ],
    ids=["none", "empty", "no-lines"],
)
def test_check_json_places_are_null_when_a_parser_records_none(
    run: Callable[..., subprocess.CompletedProcess[str]], attrs: str, tmp_path: Path
) -> None:
    """A --parser may leave out attrs, edge_sites, source_file, lines and refs."""
    parser = _UNPLACED_PARSER.replace("ATTRS", attrs)
    (tmp_path / "unplaced.py").write_text(parser, encoding="utf-8")
    (tmp_path / "d.md").write_text("x\n", encoding="utf-8")
    env = {"PYTHONPATH": os.pathsep.join([str(tmp_path), str(ROOT)])}
    proc = run(str(tmp_path / "d.md"), "--parser", "unplaced", "check", "--json", env=env)
    findings = json.loads(proc.stdout)["findings"]
    assert findings
    assert all((f["file"], f["line"]) == (None, None) for f in findings), findings
    for f in findings:
        assert all(p == [None, None] for p in f.get("locations", []))


def _random_workspace(seed: int) -> dict[str, list[tuple[str, str | None]]]:
    """Each file's lines, each with the ID of the node it is written under."""
    rng = random.Random(seed)
    names = rng.sample(["a.md", "b#c.md", "d e.md", "@f.md"], rng.randint(1, 3))
    count = rng.randint(2, 6)
    ids = [f"@claim:n{i}" for i in range(count)]
    targets = ids + ids + ["@DUP", "@claim:ghost", f"{names[0]}#{ids[0]}", "no.md#@claim:n1"]

    def cite() -> str:
        target = rng.choice([t for t in targets if " " not in t])
        return rng.choice([f"[-> {target} (supports)]", f"[ref: {target}]", f"[-> {target}]"])

    files: dict[str, list[tuple[str, str | None]]] = {name: [] for name in names}
    for name in names:
        files[name] += [(f"root {cite()}", None), ("", None)]
    for i, node in enumerate(ids):
        lines = files[rng.choice(names)]
        alias = " [@DUP]" if i < 2 and seed % 2 else ""
        lines.append((f"**Claim (N{i}){alias}:** x {cite()}", node))
        lines += [(cite(), node) for _ in range(rng.randint(0, 2))]
        lines.append(("", None))
        if rng.random() < 0.4:
            lines += [(f"> [edge: supports] -> {rng.choice(ids + ['@DUP'])}", node), ("", None)]
        if rng.random() < 0.3:
            child = f"@claim:c{i}"
            lines += [(f"- **Claim (C{i}):** y [-> {node.upper()}]", child), ("", None)]
            lines.insert(len(lines) - 1, (f"  [-> {rng.choice(ids)} (supports)]", child))
    return files


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_check_json_places_point_at_what_is_written(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """Over many workspaces: each finding's file and line holds what it reports."""
    seen: set[str] = set()
    for seed in range(60):
        files = _random_workspace(seed)
        root = tmp_path / str(seed)
        root.mkdir()
        for name, lines in files.items():
            (root / name).write_text("".join(f"{t}\n" for t, _ in lines), encoding="utf-8")
        report = json.loads(run(".", "check", "--json", cwd=root).stdout)

        def at(place: tuple[str, int], files: Any = files) -> tuple[str, str | None]:
            return files[place[0]][place[1] - 1]

        def declared(nid: str, place: tuple[str, int]) -> bool:
            return f"({nid.split(':')[1].upper()})" in at(place)[0]

        def cites(text: str, target: str) -> bool:
            names = [target] + (["@DUP"] if target in ("@claim:n0", "@claim:n1") else [])
            return any(re.search(rf"(-> |ref: |#){re.escape(n)}(?![\w:-])", text) for n in names)

        everywhere = [
            (name, number)
            for name in sorted(files)
            for number in range(1, len(files[name]) + 1)
        ]
        for f in report["findings"]:
            place = (f["file"], f["line"])
            text, owner = at(place)
            seen.add(f["category"])
            why = (seed, f, text)
            match f["category"]:
                case "orphans":
                    assert declared(f["node"], place), why
                case "cycles":
                    assert list(place) == f["locations"][0], why
                    for (u, v), p in zip(f["cycle"], f["locations"], strict=True):
                        line, source = at(p)
                        written = source == u and cites(line, v)
                        assert written or (declared(v, p) and "- **" in line), (why, u, v, line)
                case "orphan_edges":
                    assert owner is None and cites(text, f["target"]), why
                case "dangling_edges":
                    written = rf"-> {re.escape(f['target'])}( \(|$)"
                    assert owner == f["source"] and re.search(written, text), why
                case "dangling_refs":
                    assert list((f["line"], owner or f["sites"][0][1])) == f["sites"][0], why
                    assert cites(text, f["target"]), why
                case "ambiguous_targets":
                    first = next(p for p in everywhere if re.search(r"(-> |ref: )@DUP\b", at(p)[0]))
                    assert place == first, why
                    for nid, p in zip(f["candidates"], f["locations"], strict=True):
                        assert declared(nid, p), why
                case "provenance_mismatches":
                    assert f"{f['cited_file']}#" in text, why
    assert seen == {
        "orphans", "cycles", "orphan_edges", "dangling_edges", "dangling_refs",
        "ambiguous_targets", "provenance_mismatches",
    }


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_check_json_wrong_file_citation_and_edge_block_have_their_own_lines(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """A typed citation and then an edge block, written twice, naming the same wrong
    file: the citation's line, and the block's first line."""
    (tmp_path / "d.md").write_text(
        "**Claim (A):** a.\n\n**Claim (B):** b\n[-> no.md#@claim:a (supports)].\n\n"
        "> [edge: supports] -> no.md#@claim:a\n> [edge: supports] -> no.md#@claim:a\n",
        encoding="utf-8",
    )
    report = json.loads(run("d.md", "check", "--json", cwd=tmp_path).stdout)
    assert [(f["location"], f["line"]) for f in report["findings"]] == [
        ("@claim:b:4", 4),
        ("edge:@claim:b", 6),
    ]


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_check_json_cycle_edge_of_two_relations_takes_the_first_line(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    (tmp_path / "d.md").write_text(
        "**Claim (A):** a\n[-> @claim:b (supports)]\n[-> @claim:b (implements)].\n\n"
        "**Claim (B):** b [-> @claim:a (supports)].\n",
        encoding="utf-8",
    )
    report = json.loads(run("d.md", "check", "--json", cwd=tmp_path).stdout)
    (cycle,) = report["findings"]
    assert cycle["locations"] == [["d.md", 2], ["d.md", 5]]


# A --parser whose graph is the JSON in the document, so that each case states what
# the parser records.
_JSON_PARSER = '''\
import json
from pathlib import Path
from types import SimpleNamespace

def parse(doc_path, config=None):
    data = json.loads(Path(doc_path).read_text(encoding="utf-8"))
    default = {"source_file": doc_path, "line": 1, "aliases": [], "parent_id": None}
    attrs = {n: SimpleNamespace(**{**default, **a}) for n, a in data["nodes"].items()}
    return SimpleNamespace(
        nodes=set(attrs),
        edges=[tuple(e) for e in data.get("edges", [])],
        attrs=attrs,
        refs={t: [tuple(s) for s in sites] for t, sites in data.get("refs", {}).items()},
        edge_sites=[tuple(s) for s in data.get("edge_sites", [])],
    )
'''
_DUP = {"aliases": ["D"]}


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
@pytest.mark.parametrize(
    ("files", "code", "expected"),
    [
        # A containment edge and a written one look alike without edge_sites.
        (
            {"d.md": {"nodes": {"a": {}, "b": {"parent_id": "a", "line": 3}},
                      "edges": [["a", "b", "r"], ["b", "a", "r"]]}},
            "E_CYCLE",
            {"file": "d.md", "line": None, "locations": [["d.md", None], ["d.md", None]]},
        ),
        # An edge with no site may be the first citation of the alias.
        (
            {"d.md": {"nodes": {"a": {}, "b": _DUP, "c": _DUP},
                      "edges": [["a", "D", "r"]], "refs": {"D": [[5, "b"]]}}},
            "E_AMBIGUOUS_TARGET",
            {"file": None, "line": None},
        ),
        # So may a citation with no usable line.
        (
            {"d.md": {"nodes": {"a": _DUP, "b": _DUP}, "refs": {"D": [[0, "a"], [9, "b"]]}}},
            "E_AMBIGUOUS_TARGET",
            {"file": None, "line": None},
        ),
        # Neither file is one that check reads, so neither comes first.
        (
            {
                "d.md": {"nodes": {"a": {**_DUP, "source_file": "x.md"}}, "refs": {"D": [[7, "a"]]}},
                "e.md": {"nodes": {"b": {**_DUP, "source_file": "y.md"}}, "refs": {"D": [[3, "b"]]}},
            },
            "E_AMBIGUOUS_TARGET",
            {"file": None, "line": None},
        ),
    ],
    ids=["containment", "edge-without-site", "line-zero", "unknown-files"],
)
def test_check_json_gives_no_uncertain_place_for_a_parser(
    run: Callable[..., subprocess.CompletedProcess[str]],
    files: dict[str, Any],
    code: str,
    expected: dict[str, Any],
    tmp_path: Path,
) -> None:
    (tmp_path / "jsonparser.py").write_text(_JSON_PARSER, encoding="utf-8")
    for name, data in files.items():
        (tmp_path / name).write_text(json.dumps(data), encoding="utf-8")
    env = {"PYTHONPATH": os.pathsep.join([str(tmp_path), str(ROOT)])}
    target = "." if len(files) > 1 else "d.md"
    proc = run(target, "--parser", "jsonparser", "check", "--json", cwd=tmp_path, env=env)
    (found,) = [f for f in json.loads(proc.stdout)["findings"] if f["code"] == code]
    assert {key: found[key] for key in expected} == expected
