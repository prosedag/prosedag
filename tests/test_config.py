"""CLI config loading, branch precedence, error handling, and isolation tests."""

from __future__ import annotations

import importlib.util
import json
import os
import shlex
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from _cli_helpers import (
    _PARITY_COMMANDS,
    ROOT,
    _cached_amalgam_module,
    _empty_parser_run,
    _one_error_line,
    _parity_setup,
    _run_amalgam,
    _run_amalgam_inproc,
    _run_package,
    _run_package_inproc,
)


def _mutate_nested(value: Any) -> None:
    """Append to every list and add a key to every dict, at any depth."""
    items = list(value.values()) if isinstance(value, dict) else list(value)
    for item in items:
        if isinstance(item, (dict, list)):
            _mutate_nested(item)
    if isinstance(value, dict):
        value["ZZZ"] = ["ZZZ"]
    else:
        value.append("ZZZ")


@pytest.mark.parametrize("runner", ["package", "amalgam"])
def test_load_config_results_share_no_mutable_state(
    runner: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A load_config() result shares no list or dict with the defaults,
    the caller's dict or another result."""
    if runner == "package":
        from prosedag.parsers import markdown_parser as module
    else:
        spec = importlib.util.spec_from_file_location(
            "prosedag_amalgam", ROOT / "standalone" / "prosedag_cli.py"
        )
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, "prosedag_amalgam", module)  # for @dataclass
        spec.loader.exec_module(module)
    user = {"types": ["Claim"], "qualifiers": {"Claim": ["X"]}}
    for src in (None, {}, user):
        snap = json.dumps(module.load_config(src))
        _mutate_nested(module.load_config(src))
        assert json.dumps(module.load_config(src)) == snap, src
    assert user == {"types": ["Claim"], "qualifiers": {"Claim": ["X"]}}
    if runner == "package":
        # No packaged config: the last resort, _BUNDLED_DEFAULTS.
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(module, "__file__", str(tmp_path / "markdown_parser.py"))
        snap = json.dumps(module._BUNDLED_DEFAULTS)
        _mutate_nested(module.load_config())
        assert json.dumps(module._BUNDLED_DEFAULTS) == snap


@pytest.mark.parametrize(
    ("branch", "expected"),
    [
        ("packaged", 1),  # packaged config: Requirement has no Speed qualifier
        ("cwd-config", 0),
        ("explicit-config", 0),
        ("missing-config", 1),  # config error, not _BUNDLED_DEFAULTS
        ("invalid-config", 1),
    ],
)
def test_config_branch_decides_strict_qualifiers(
    branch: str, expected: int, tmp_path: Path
) -> None:
    """The parity matrix can only catch a wrong branch if branches disagree."""
    argv, cwd = _parity_setup(tmp_path, "user-qualifier", branch)
    for result in (
        _run_package_inproc(*argv, "check", "--strict-qualifiers", cwd=cwd),
        _run_amalgam_inproc(*argv, "check", "--strict-qualifiers", cwd=cwd),
    ):
        assert result.returncode == expected, result.stdout + result.stderr


@pytest.mark.parametrize(
    "argv",
    [
        ["--parser", "json", "check"],  # a parser that never reads the config
        ["edges"],
        ["lint"],
    ],
    ids=" ".join,
)
@pytest.mark.parametrize("layout", ["file", "empty-dir"])
def test_missing_config_checked_before_dispatch(
    layout: str, argv: list[str], tmp_path: Path
) -> None:
    """A missing --config fails for every parser, command and target."""
    doc = tmp_path / "ws"
    doc.mkdir()
    if layout == "file":
        doc = doc / "a.md"
        doc.write_text("# A\n\n**Claim (A):** a.\n", encoding="utf-8")
    missing = str(tmp_path / "missing.json")
    for result in (
        _run_package_inproc(str(doc), "--config", missing, *argv),
        _run_amalgam_inproc(str(doc), "--config", missing, *argv),
    ):
        assert result.returncode == 1
        assert result.stdout == ""
        assert result.stderr.startswith(f"Error: config file not found: '{missing}'")


@pytest.mark.parametrize("command", _PARITY_COMMANDS, ids=" ".join)
@pytest.mark.parametrize(
    ("branch", "message"),
    [
        ("missing-config", "Error: config file not found: '{path}'"),
        ("invalid-config", "Error: invalid config file '{path}': "),
    ],
)
def test_explicit_config_error_exits_nonzero(
    branch: str, message: str, command: list[str], tmp_path: Path
) -> None:
    """Regression: a bad --config path fails loudly in both runners."""
    argv, cwd = _parity_setup(tmp_path, "unknown-qualifier", branch)
    expected = message.format(path=argv[argv.index("--config") + 1])
    for result in (
        _run_package_inproc(*argv, *command, cwd=cwd),
        _run_amalgam_inproc(*argv, *command, cwd=cwd),
    ):
        assert result.returncode == 1, result.stdout + result.stderr
        assert result.stdout == ""
        assert result.stderr.startswith(expected), result.stderr
        assert "Traceback" not in result.stderr


@pytest.mark.parametrize(
    "command", [["check"], ["edges"], ["ancestors", "@claim:a"], ["lint"]], ids=" ".join
)
@pytest.mark.parametrize("layout", ["file", "workspace"])
@pytest.mark.parametrize("branch", ["missing", "invalid", "directory", "empty"])
def test_explicit_config_error_every_command_and_layout(
    branch: str, layout: str, command: list[str], tmp_path: Path
) -> None:
    """R: Config errors: graph queries and workspaces fail like check / lint on a file."""
    doc = tmp_path / "ws"
    doc.mkdir()
    (doc / "a.md").write_text("# A\n\n**Claim (A):** a.\n", encoding="utf-8")
    if layout == "file":
        doc = doc / "a.md"
    config = tmp_path / "c.json"
    expected = {
        "missing": f"config file not found: '{config}'",
        "invalid": f"invalid config file '{config}': ",
        "directory": f"config path is a directory, not a file: '{tmp_path}'",
        "empty": "config file path is empty: ''",
    }[branch]
    if branch == "invalid":
        config.write_text('{"types": ', encoding="utf-8")
    path = {"directory": str(tmp_path), "empty": ""}.get(branch, str(config))
    for result in (
        _run_package_inproc(str(doc), "--config", path, *command),
        _run_amalgam_inproc(str(doc), "--config", path, *command),
    ):
        assert result.returncode == 1, result.stdout + result.stderr
        assert result.stdout == ""
        assert result.stderr.startswith(f"Error: {expected}"), result.stderr
        assert "Traceback" not in result.stderr


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_empty_directory_reports_an_invalid_config(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """A graph command on a directory with no .md file reports an invalid
    explicit --config (exit 1, naming the file); with a valid config or none it
    stays 'No .md files found'. 'missing.md --config <bad> lint' exits 1."""
    empty = tmp_path / "empty"
    empty.mkdir()
    bad = tmp_path / "shape.json"
    bad.write_text('{"types": 5}', encoding="utf-8")
    good = tmp_path / "good.json"
    good.write_text("{}", encoding="utf-8")
    for command in ("edges", "check", "export"):
        result = run(str(empty), "--config", str(bad), command, cwd=tmp_path)
        assert result.returncode == 1, result.stdout + result.stderr
        assert result.stderr.startswith(f"Error: invalid config file '{bad}': "), result.stderr
        for config in (["--config", str(good)], []):
            result = run(str(empty), *config, command, cwd=tmp_path)
            assert result.returncode == 1
            assert result.stderr == f"No .md files found under '{empty}'\n"
    result = run("missing.md", "--config", str(bad), "lint", cwd=tmp_path)
    assert result.returncode == 1
    assert "Traceback" not in result.stderr


_CONFIG_RECORDING_PARSER = (
    "import sys\n"
    "from types import SimpleNamespace\n\n"
    "def parse(doc_path, config=None):\n"
    "    print(f'config={config!r}', file=sys.stderr)\n"
    "    return SimpleNamespace(nodes={'@claim:a'}, edges=[])\n"
)


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_cli_reads_the_config_once(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """A command reads the config once, so an invalid cwd graph_config.json
    warns once, and the output is that of the same command without the file; a
    --parser module still receives the --config value unchanged."""
    docs = {
        "a.md": "**Claim (A):** a. [-> @claim:b (supports)]\n",
        "b.md": "**Claim (B):** b.\n",
    }
    with_bad, without = tmp_path / "bad", tmp_path / "none"
    for d in (with_bad, without):
        d.mkdir()
        for name, text in docs.items():
            (d / name).write_text(text, encoding="utf-8")
    (with_bad / "graph_config.json").write_text('{"types": ', encoding="utf-8")
    commands = [["check"], ["lint"], ["edges"], ["check", "--strict-qualifiers"]]
    for target in (".", "a.md"):
        for command in commands:
            got = run(target, *command, cwd=with_bad)
            want = run(target, *command, cwd=without)
            assert got.stderr.count("Warning:") == 1, (target, command, got.stderr)
            assert (got.returncode, got.stdout) == (want.returncode, want.stdout)
    (tmp_path / "recparser_p4_6.py").write_text(_CONFIG_RECORDING_PARSER, encoding="utf-8")
    env = {"PYTHONPATH": os.pathsep.join([str(ROOT), str(tmp_path)])}
    config = tmp_path / "c.json"
    config.write_text("{}", encoding="utf-8")
    for extra, seen in (([], "config=None"), (["--config", str(config)], f"config={str(config)!r}")):
        result = run(
            "a.md", "--parser", "recparser_p4_6", *extra, "edges", cwd=without, env=env
        )
        assert result.returncode == 0, result.stderr
        assert result.stderr.splitlines() == [seen]


_ALL_COMMANDS = [
    ["check"],
    ["cycles"],
    ["chain"],
    ["edges"],
    ["refs"],
    ["ancestors", "@claim:a"],
    ["descendants", "@claim:a"],
    ["export"],
    ["lint"],
]


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_config_error_comes_before_a_missing_path(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """Every command loads the config before it looks at the input path; with a valid
    config or none, the missing path is reported."""
    (tmp_path / "shape.json").write_text('{"types": 5}', encoding="utf-8")
    (tmp_path / "ok.json").write_text("{}", encoding="utf-8")
    for command in _ALL_COMMANDS:
        result = run("missing.md", "--config", "shape.json", *command, cwd=tmp_path)
        assert result.returncode == 1, (command, result.stdout + result.stderr)
        assert "invalid config file 'shape.json'" in result.stderr, (command, result.stderr)
        assert "path does not exist" not in result.stderr + result.stdout, command
    for config in (["--config", "ok.json"], []):
        for command in (["check"], ["edges"], ["lint"]):
            result = run("missing.md", *config, *command, cwd=tmp_path)
            assert result.returncode == 1, (command, result.stdout + result.stderr)
            if command == ["lint"]:
                assert "[E_FILE_NOT_FOUND]" in result.stdout, result.stdout
            else:
                assert result.stderr == "Error: path does not exist: 'missing.md'\n"
    (tmp_path / "graph_config.json").write_text('{"types": 5}', encoding="utf-8")
    for command in (["check"], ["lint"]):
        result = run("missing.md", *command, cwd=tmp_path)
        assert result.returncode == 1, (command, result.stdout + result.stderr)
        assert result.stderr.count("Warning:") == 1, result.stderr
        assert result.stderr.startswith("Warning: graph_config.json: "), result.stderr


_BAD_SHAPE_CONFIGS = {
    "not-object": ("[]", "top level must be an object, not list"),
    "wrong-type": ('{"types": "Claim"}', "'types' must be a list of strings"),
}


@pytest.mark.parametrize("command", [["check"], ["edges"], ["lint"]], ids=" ".join)
@pytest.mark.parametrize("layout", ["file", "workspace"])
@pytest.mark.parametrize("name", list(_BAD_SHAPE_CONFIGS))
def test_config_with_bad_shape_exits_1(
    name: str, layout: str, command: list[str], tmp_path: Path
) -> None:
    """A ConfigError naming the file, both runners."""
    text, message = _BAD_SHAPE_CONFIGS[name]
    config = tmp_path / "bad.json"
    config.write_text(text, encoding="utf-8")
    doc = tmp_path / "ws"
    doc.mkdir()
    (doc / "a.md").write_text("# A\n\n**Claim (A):** a.\n", encoding="utf-8")
    if layout == "file":
        doc = doc / "a.md"
    for result in (
        _run_package_inproc(str(doc), "--config", str(config), *command),
        _run_amalgam_inproc(str(doc), "--config", str(config), *command),
    ):
        assert result.returncode == 1, result.stdout + result.stderr
        assert result.stdout == ""
        assert result.stderr == f"Error: invalid config file '{config}': {message}\n"


@pytest.mark.parametrize("name", [*_BAD_SHAPE_CONFIGS, "missing", "undecodable"])
def test_lint_validates_config_with_no_files(name: str, tmp_path: Path) -> None:
    """`lint` on a directory with no .md files still validates an explicit
    --config: a missing, undecodable or wrongly shaped one exits 1, both runners."""
    empty = tmp_path / "empty"
    empty.mkdir()
    config = tmp_path / "bad.json"
    if name == "missing":
        expected = f"Error: config file not found: '{config}'\n"
    elif name == "undecodable":
        config.write_text('{"types": ', encoding="utf-8")
        expected = f"Error: invalid config file '{config}': "
    else:
        text, message = _BAD_SHAPE_CONFIGS[name]
        config.write_text(text, encoding="utf-8")
        expected = f"Error: invalid config file '{config}': {message}\n"
    for result in (
        _run_package_inproc(str(empty), "--config", str(config), "lint"),
        _run_amalgam_inproc(str(empty), "--config", str(config), "lint"),
    ):
        assert result.returncode == 1, result.stdout + result.stderr
        assert result.stdout == ""
        assert result.stderr.startswith(expected), result.stderr
    # Must hold: without --config an empty directory lints clean.
    for result in (_run_package_inproc(str(empty), "lint"), _run_amalgam_inproc(str(empty), "lint")):
        assert (result.returncode, result.stdout) == (0, "0 warnings.\n")


_UNDECODABLE_CONFIGS = {
    "int-digits": '{"x": 1' + "0" * 5000 + "}",  # ValueError from json.loads
    "deep": "[" * 20000 + "]" * 20000,  # RecursionError from json.loads
}


@pytest.mark.parametrize("name", list(_UNDECODABLE_CONFIGS))
def test_undecodable_config_is_a_config_error(name: str, tmp_path: Path) -> None:
    """An explicit --config json.loads cannot decode exits 1 without a
    traceback; as a discovered cwd graph_config.json it warns and falls back."""
    doc = tmp_path / "a.md"
    doc.write_text("# A\n\n- **Goal (P):** p.\n  - **Claim (A):** a.\n", encoding="utf-8")
    config = tmp_path / "big.json"
    config.write_text(_UNDECODABLE_CONFIGS[name], encoding="utf-8")
    for result in (
        _run_package_inproc(str(doc), "--config", str(config), "check"),
        _run_amalgam_inproc(str(doc), "--config", str(config), "check"),
    ):
        assert result.returncode == 1, result.stdout + result.stderr
        assert result.stdout == ""
        assert result.stderr.startswith(f"Error: invalid config file '{config}': ")
        assert "Traceback" not in result.stderr
    (tmp_path / "graph_config.json").write_text(
        _UNDECODABLE_CONFIGS[name], encoding="utf-8"
    )
    for result in (
        _run_package_inproc("a.md", "check", cwd=tmp_path),
        _run_amalgam_inproc("a.md", "check", cwd=tmp_path),
    ):
        assert result.returncode == 0, result.stdout + result.stderr
        assert result.stderr.startswith("Warning: graph_config.json: "), result.stderr
        assert "Traceback" not in result.stderr


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_config_too_deep_to_copy_is_a_config_error_in_cli(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """An explicit --config deepcopy cannot copy exits 1 naming the file, no
    traceback; as a discovered cwd graph_config.json it warns and falls back."""
    doc = tmp_path / "a.md"
    doc.write_text("# A\n\n- **Goal (P):** p.\n  - **Claim (A):** a.\n", encoding="utf-8")
    text = '{"x": ' + "[" * 600 + "]" * 600 + "}"
    config = tmp_path / "deep.json"
    config.write_text(text, encoding="utf-8")
    for command in (["check"], ["edges"], ["lint"]):
        result = run(str(doc), "--config", str(config), *command, cwd=tmp_path)
        assert result.returncode == 1, result.stdout + result.stderr
        assert result.stderr.startswith(f"Error: invalid config file '{config}': ")
        assert "Traceback" not in result.stderr
    (tmp_path / "graph_config.json").write_text(text, encoding="utf-8")
    result = run("a.md", "check", cwd=tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stderr.startswith("Warning: graph_config.json: "), result.stderr
    assert "Traceback" not in result.stderr


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_config_without_relations_has_an_open_vocabulary(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """A config file that omits 'relations' checks no relation; with no config the default
    list applies; a user list is never merged (relation-vocabulary-scope)."""
    doc = "# Doc\n\n**Claim (A):** a. [-> @claim:b ({rel})]\n\n**Claim (B):** b.\n"
    for rel in ("frobnicates", "depends_on"):
        (tmp_path / f"{rel}.md").write_text(doc.format(rel=rel), encoding="utf-8")
    (tmp_path / "open.json").write_text('{"types": ["Claim"]}', encoding="utf-8")
    (tmp_path / "closed.json").write_text(
        '{"types": ["Claim"], "relations": ["supports"]}', encoding="utf-8"
    )

    def unknown(name: str, *config: str) -> int:
        proc = run(str(tmp_path / name), *config, "lint", cwd=tmp_path)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        return proc.stdout.count("[W_UNKNOWN_RELATION]")

    assert unknown("frobnicates.md", "--config", str(tmp_path / "open.json")) == 0
    assert unknown("frobnicates.md") == 1
    assert unknown("depends_on.md") == 0
    assert unknown("depends_on.md", "--config", str(tmp_path / "closed.json")) == 1


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_config_setting_only_relations_keeps_packaged_types(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """A config that sets only 'relations' takes 'types' and 'containment_defaults' from
    the packaged config (config-defaults-source)."""
    doc = tmp_path / "t.md"
    doc.write_text(
        "**Goal (G):** g.\n\n- **Mitigation (M):** m.\n- **Question (Q):** q.\n",
        encoding="utf-8",
    )
    (tmp_path / "rel.json").write_text('{"relations": ["supports"]}', encoding="utf-8")
    packaged = run(str(doc), "edges", cwd=tmp_path)
    with_config = run(str(doc), "--config", str(tmp_path / "rel.json"), "edges", cwd=tmp_path)
    assert "@goal:g" in packaged.stdout and "@mitigation:m" in packaged.stdout
    assert "@question:q" not in packaged.stdout
    assert (with_config.returncode, with_config.stdout) == (0, packaged.stdout)


@pytest.mark.skipif(
    not hasattr(os, "geteuid") or os.geteuid() == 0, reason="root reads any file"
)
@pytest.mark.parametrize("runner", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_config_error_line_is_one_line(
    runner: Callable[..., subprocess.CompletedProcess[str]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression: a line-splitting character in a --config name is a numeric
    character reference in the Error: line, for every config error, parser and
    command; ConfigError itself keeps the raw name."""
    from prosedag.parsers.markdown_parser import ConfigError, load_config

    (tmp_path / "a.md").write_text("**Claim (A):** a.\n", encoding="utf-8")
    try:
        json.loads("{")
    except json.JSONDecodeError as e:
        decode_error = str(e)
    for raw in ("\n", "\u2028", "\r"):
        ref = f"&#{ord(raw)};"
        (tmp_path / f"un{raw}read.json").write_text("{}", encoding="utf-8")
        try:
            (tmp_path / f"un{raw}read.json").chmod(0)
            (tmp_path / f"di{raw}r").mkdir()
            (tmp_path / f"in{raw}valid.json").write_text("{", encoding="utf-8")
            lines = {
                f"go{raw}ne.json": f"config file not found: 'go{ref}ne.json'",
                f"un{raw}read.json": f"config file cannot be read: 'un{ref}read.json': "
                "Permission denied",
                f"di{raw}r": f"config path is a directory, not a file: 'di{ref}r'",
                f"in{raw}valid.json": f"invalid config file 'in{ref}valid.json': {decode_error}",
            }
            for config, line in lines.items():
                for command in ("check", "lint"):
                    _one_error_line(
                        runner("--config", config, "a.md", command, cwd=tmp_path),
                        f"Error: {line}",
                    )
                    if config.startswith(("go", "di")):  # the path check, before any parser
                        _one_error_line(
                            _empty_parser_run(
                                runner, tmp_path, "--config", config, "a.md", command
                            ),
                            f"Error: {line}",
                        )
        finally:
            (tmp_path / f"un{raw}read.json").chmod(0o644)
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ConfigError) as exc:
        load_config("go\nne.json")
    assert str(exc.value) == "config file not found: 'go\nne.json'"


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_malformed_metadata_config_exits_1_with_one_error_line(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    (tmp_path / "a.md").write_text("**Claim (A):** a.\n", encoding="utf-8")
    bad = tmp_path / "bad.json"
    bad.write_text('{"metadata": {"Claim": {"k": {"kind": "text"}}}}', encoding="utf-8")
    for command in (["check"], ["lint"], ["check", "--strict-metadata"]):
        proc = run("a.md", "--config", str(bad), *command, cwd=tmp_path)
        assert proc.returncode == 1, proc.stdout + proc.stderr
        assert proc.stderr.startswith(f"Error: invalid config file '{bad}': 'metadata' must be ")
        assert len(proc.stderr.strip().splitlines()) == 1
        assert proc.stdout == ""


_PROBLEM_CONFIG = {
    "$schema": "x",
    "relatoins": ["supports"],
    "types": ["Claim", "Risk", "claim", "Open Question", "Line\nBreak"],
    "relations": ["supports", "Refutes", "*"],
    "qualifiers": {"risk": ["High"]},
    "containment_defaults": [
        {"parent": "Goal", "child": "claims", "relation": ""},
        {"parent": "Goal", "child": "*", "relation": "Has\x1b"},
    ],
}

_PROBLEMS = [
    "unknown key 'relatoins' is ignored",
    "'claim' in 'types' is not a valid type name",
    "'Open Question' in 'types' is not a valid type name",
    "'Line\\nBreak' in 'types' is not a valid type name",
    "'Refutes' in 'relations' is not a valid relation name",
    "'*' in 'relations' is not a valid relation name",
    "relation '' in 'containment_defaults' is not a valid relation name",
    "relation 'Has\\x1b' in 'containment_defaults' is not a valid relation name",
    "'risk' in 'qualifiers' is not a configured type",
    "parent 'Goal' in 'containment_defaults' is not a configured type",
    "child 'claims' in 'containment_defaults' is not a configured type",
]

_RUNNERS = pytest.mark.parametrize(
    "run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"]
)


@_RUNNERS
def test_config_file_problems_warn_once_per_run(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """S11 [config-contract]: each problem of a config file, given or discovered, is
    one stderr line, once per run over several files; stdout and exit codes are those
    of the same config without the entries."""
    ws = tmp_path / "ws"
    ws.mkdir()
    for name in ("a", "b", "c"):
        (ws / f"{name}.md").write_text(f"**Claim ({name}):** x.\n", encoding="utf-8")
    text = json.dumps(_PROBLEM_CONFIG)
    (tmp_path / "given.json").write_text(text, encoding="utf-8")
    clean = tmp_path / "clean"
    clean.mkdir()
    (clean / "graph_config.json").write_text(
        '{"types": ["Claim", "Risk"], "relations": ["supports"]}', encoding="utf-8"
    )
    found = tmp_path / "found"
    found.mkdir()
    (found / "graph_config.json").write_text(text, encoding="utf-8")
    for command in (["check"], ["check", "--strict-qualifiers"], ["edges"], ["lint"]):
        want = run(str(ws), *command, cwd=clean)
        assert want.stderr == ""
        for _ in range(2):  # a second run in the same process warns again
            for origin, result in (
                ("given.json", run(str(ws), "--config", "given.json", *command, cwd=tmp_path)),
                ("graph_config.json", run(str(ws), *command, cwd=found)),
            ):
                assert result.stderr.splitlines() == [
                    f"Warning: {origin}: {problem}" for problem in _PROBLEMS
                ], command
                assert (result.returncode, result.stdout) == (want.returncode, want.stdout)


@_RUNNERS
@pytest.mark.parametrize(
    "config",
    [
        {},
        {"$schema": "x", "metadata": {"nothing": {"Any Key": {}}}},
        # The packaged qualifiers and containment entries name types this drops.
        {"types": ["Hypothesis"]},
        {"containment_defaults": [{"parent": "*", "child": "*", "relation": "contains"}]},
        # Checked against the packaged types.
        {"qualifiers": {"Risk": ["High"]}},
    ],
)
def test_correct_config_file_does_not_warn(
    run: Callable[..., subprocess.CompletedProcess[str]],
    config: dict[str, Any],
    tmp_path: Path,
) -> None:
    (tmp_path / "a.md").write_text("**Claim (A):** a.\n", encoding="utf-8")
    (tmp_path / "c.json").write_text(json.dumps(config), encoding="utf-8")
    for command in ("edges", "lint"):
        assert run("a.md", "--config", "c.json", command, cwd=tmp_path).stderr == ""


@pytest.mark.parametrize("runner", ["package", "amalgam"])
def test_dict_config_does_not_warn_and_a_path_warns_once(
    runner: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A dict a program passes is silent; a file, loaded at each call, warns once."""
    if runner == "package":
        from prosedag import linter
        from prosedag.parsers import markdown_parser
    else:
        linter = markdown_parser = _cached_amalgam_module()
    monkeypatch.setattr(markdown_parser, "_warned_config_lines", set())
    doc = tmp_path / "a.md"
    doc.write_text("**Claim (A):** a.\n", encoding="utf-8")
    markdown_parser.parse(str(doc), _PROBLEM_CONFIG)
    linter.lint(str(doc), _PROBLEM_CONFIG)
    linter.lint_text("", _PROBLEM_CONFIG)
    assert capsys.readouterr().err == ""
    path = tmp_path / "c.json"
    path.write_text('{"nope": 1}', encoding="utf-8")
    for _ in range(3):
        markdown_parser.parse(str(doc), str(path))
    assert capsys.readouterr().err == f"Warning: {path}: unknown key 'nope' is ignored\n"


@_RUNNERS
@pytest.mark.parametrize(
    ("header", "code"),
    [("**Clam (A):** a.", "W_SUSPECTED_TYPO"), ("**Clam (A).** a.", "W_MISSING_COLON")],
)
def test_lint_suggests_only_declarable_types(
    run: Callable[..., subprocess.CompletedProcess[str]],
    header: str,
    code: str,
    tmp_path: Path,
) -> None:
    """S4 [header-grammar]: 'clam' is nearer to 'Clam' than 'Claim' is, but is no
    TypeName; with no declarable type near, there is no finding."""
    (tmp_path / "a.md").write_text(header + "\n", encoding="utf-8")
    for types, suggested in ((["clam", "Claim"], True), (["clam"], False)):
        (tmp_path / "c.json").write_text(json.dumps({"types": types}), encoding="utf-8")
        out = run("a.md", "--config", "c.json", "lint", cwd=tmp_path).stdout
        assert (code in out) is suggested, out
        assert "'clam'?" not in out
        if suggested:
            assert "'Claim'?" in out


# ---------------------------------------------------------------------------
# A graph_config.json beside the document that is not used (S11 [config-contract])
# ---------------------------------------------------------------------------

_INPROC = pytest.mark.parametrize(
    "run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"]
)
_HAZARDS = '{"types": ["Hazard"]}'


def _not_used(file: str, value: str = "", side: str = "") -> str:
    return (
        f"Warning: {side}{file}: not used, since graph_config.json is looked for in "
        f"the current directory only; pass --config {value or file} to use it\n"
    )


def _beside(tmp_path: Path, folder: str = "docs", text: str = _HAZARDS) -> Path:
    """tmp_path/folder with a document; its graph_config.json holds *text* if any."""
    docs = tmp_path / folder
    docs.mkdir(parents=True, exist_ok=True)
    (docs / "a.md").write_text(
        "**Claim (A):** a.\n\n**Hazard (H):** h.\n", encoding="utf-8"
    )
    if text:
        (docs / "graph_config.json").write_text(text, encoding="utf-8")
    return docs


@_INPROC
@pytest.mark.parametrize("target", ["docs", "docs/a.md"])
@pytest.mark.parametrize(
    "command",
    [
        *_ALL_COMMANDS,
        ["search", "a"],
        ["check", "--json"],
        ["check", "--format", "sarif"],
        ["lint", "--format", "sarif"],
        ["export", "--format", "markdown"],
    ],
    ids=" ".join,
)
def test_an_unused_config_beside_the_document_is_one_warning(
    run: Callable[..., subprocess.CompletedProcess[str]],
    command: list[str],
    target: str,
    tmp_path: Path,
) -> None:
    """Nothing else changes: not stdout, not the exit code, not the other lines."""
    docs = _beside(tmp_path, text="")
    markdown = command[-1] == "markdown"

    def go(out_dir: str) -> subprocess.CompletedProcess[str]:
        extra = ["--out-dir", out_dir] if markdown and target == "docs" else []
        return run(target, *command, *extra, cwd=tmp_path)

    before = go("out1")
    (docs / "graph_config.json").write_text(_HAZARDS, encoding="utf-8")
    after = go("out2")
    line = _not_used(str(Path("docs", "graph_config.json")))
    assert after.stderr == line + before.stderr
    assert (after.returncode, after.stdout) == (before.returncode, before.stdout)


@_INPROC
@pytest.mark.parametrize(
    ("document", "failure"),
    [
        ("**Hazard (H):** h [-> @hazard:g (reduces)].\n", "no nodes found"),
        ("**Claim (A):** a.\n\n**Claim (A):** b.\n", "E_DUPLICATE_NODE_ID"),
        ("> " * 200 + "x\n", "levels deep"),
        (b"\xff", "is not UTF-8 text"),
    ],
    ids=["no-nodes", "duplicate-id", "nesting-limit", "not-utf8"],
)
def test_the_unused_config_is_named_when_the_command_fails(
    run: Callable[..., subprocess.CompletedProcess[str]],
    document: str | bytes,
    failure: str,
    tmp_path: Path,
) -> None:
    docs = _beside(tmp_path)
    data = document if isinstance(document, bytes) else document.encode()
    (docs / "a.md").write_bytes(data)
    result = run("docs", "check", cwd=tmp_path)
    assert result.returncode == 1
    assert result.stderr.startswith(_not_used(str(Path("docs", "graph_config.json"))))
    assert failure in result.stdout + result.stderr


@_INPROC
@pytest.mark.parametrize("folder", ["docs", "my docs", "-docs", "it's $HOME"])
def test_the_config_option_of_the_warning_works_as_written(
    run: Callable[..., subprocess.CompletedProcess[str]], folder: str, tmp_path: Path
) -> None:
    if os.name == "nt":
        pytest.skip("the line is quoted for a POSIX shell here")
    _beside(tmp_path, folder)
    document = f"./{folder}/a.md"
    first = run(document, "check", "--json", cwd=tmp_path)
    value = first.stderr.rsplit("pass --config ", 1)[1].removesuffix(" to use it\n")
    assert (value == f"{folder}/graph_config.json") is (folder == "docs")
    again = run(document, "--config", *shlex.split(value), "check", "--json", cwd=tmp_path)
    assert again.stderr == ""
    assert json.loads(first.stdout)["nodes"] == 1  # Claim, of the packaged config
    assert json.loads(again.stdout)["nodes"] == 1  # Hazard, of the file beside


@pytest.mark.parametrize(
    ("os_name", "path", "word"),
    [
        ("posix", "docs/graph_config.json", "docs/graph_config.json"),
        ("posix", "a b/graph_config.json", "'a b/graph_config.json'"),
        ("nt", "docs\\graph_config.json", "docs\\graph_config.json"),
        ("nt", "a b\\graph_config.json", '"a b\\graph_config.json"'),
    ],
)
def test_the_config_path_is_quoted_for_the_shell_of_the_system(
    os_name: str, path: str, word: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from prosedag.cli import query

    monkeypatch.setattr(query.os, "name", os_name)
    got = query._shell_word(path)
    monkeypatch.undo()
    assert got == word


@_INPROC
@pytest.mark.parametrize(
    ("argv", "cwd"),
    [
        (["docs", "--config", "docs/graph_config.json", "check"], "."),
        (["docs", "--config", "other.json", "check"], "."),
        ([".", "check"], "docs"),
        (["a.md", "check"], "docs"),
        (["../docs/a.md", "check"], "docs"),
        (["sub/..", "check"], "docs"),
        (["missing", "check"], "."),
        (["docs/missing.md", "check"], "."),
        (["docs/missing.md", "lint"], "."),
    ],
)
def test_no_warning_for_the_config_in_use_or_without_a_document(
    run: Callable[..., subprocess.CompletedProcess[str]],
    argv: list[str],
    cwd: str,
    tmp_path: Path,
) -> None:
    (_beside(tmp_path) / "sub").mkdir()
    (tmp_path / "other.json").write_text("{}", encoding="utf-8")
    result = run(*argv, cwd=tmp_path / cwd)
    assert "not used" not in result.stderr


@_INPROC
@pytest.mark.parametrize(
    "case", ["linked-folder", "linked-file", "broken-cwd", "folder", "fifo", "loop"]
)
def test_no_warning_for_the_same_file_or_no_regular_file(
    run: Callable[..., subprocess.CompletedProcess[str]], case: str, tmp_path: Path
) -> None:
    if os.name != "posix":
        pytest.skip("needs links and FIFOs")
    docs = _beside(tmp_path, text="")
    beside = docs / "graph_config.json"
    used = tmp_path / "graph_config.json"
    argv, warnings = ["docs", "check"], 0
    if case == "linked-folder":
        used.write_text(_HAZARDS, encoding="utf-8")
        (tmp_path / "link").symlink_to(tmp_path)
        argv = ["link", "check"]
    elif case == "linked-file":
        used.write_text(_HAZARDS, encoding="utf-8")
        beside.symlink_to(used)
    elif case == "broken-cwd":
        used.write_text("{", encoding="utf-8")
        argv, warnings = [".", "check"], 1  # the one about the broken file
        (tmp_path / "a.md").write_text("**Claim (A):** a.\n", encoding="utf-8")
    elif case == "folder":
        beside.mkdir()
    elif case == "fifo":
        os.mkfifo(beside)
    else:
        beside.symlink_to(beside)
    result = run(*argv, cwd=tmp_path)
    assert result.stderr.count("Warning:") == warnings, result.stderr
    assert "not used" not in result.stderr


def test_no_warning_beside_the_packaged_config() -> None:
    from prosedag.parsers import markdown_parser

    folder = Path(markdown_parser.__file__).parent
    result = _run_package_inproc(str(folder), "check", cwd=folder.parent)
    assert "not used" not in result.stderr


def test_no_warning_with_another_parser(tmp_path: Path) -> None:
    _beside(tmp_path)
    (tmp_path / "recparser_unused.py").write_text(
        _CONFIG_RECORDING_PARSER, encoding="utf-8"
    )
    env = {"PYTHONPATH": os.pathsep.join([str(ROOT), str(tmp_path)])}
    result = _run_package_inproc(
        "docs/a.md", "--parser", "recparser_unused", "edges", cwd=tmp_path, env=env
    )
    assert result.stderr == "config=None\n"


# Writes a line for each open of a graph_config.json of the folder 'docs'.
_OPEN_WATCH = """
import sys
def hook(event, args):
    if event == "open" and str(args[0]).replace("\\\\", "/").endswith("docs/graph_config.json"):
        print("OPENED", file=sys.stderr)
sys.addaudithook(hook)
from prosedag.cli.query import main
main()
"""


@pytest.mark.parametrize(
    ("text", "mode"), [("{", 0o644), (_HAZARDS, 0)], ids=["invalid", "mode-000"]
)
@pytest.mark.parametrize("command", ["check", "lint"])
def test_the_unused_config_is_never_opened(
    command: str, text: str, mode: int, tmp_path: Path
) -> None:
    (_beside(tmp_path, text=text) / "graph_config.json").chmod(mode)
    result = subprocess.run(  # fixed argv; a hook cannot be removed from this process
        [sys.executable, "-c", _OPEN_WATCH, "docs", command],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
    )
    assert result.stderr == _not_used(str(Path("docs", "graph_config.json")))


@_INPROC
@pytest.mark.parametrize(
    ("old", "new", "with_config", "lines"),
    [
        ("v1", "v2", ["v1", "v2"], [("v1", "OLD ('v1'): "), ("v2", "NEW ('v2'): ")]),
        ("v1", "v2", ["v2"], [("v2", "NEW ('v2'): ")]),
        ("v1", "v1", ["v1"], [("v1", "OLD ('v1') and NEW ('v1'): ")]),
        ("v1/a.md", "v1/a.md", ["v1"], [("v1", "OLD ('v1/a.md') and NEW ('v1/a.md'): ")]),
        ("v1", "v2", [], []),
    ],
    ids=["both", "one", "same-folder", "same-file", "none"],
)
def test_diff_names_the_side_of_an_unused_config(
    run: Callable[..., subprocess.CompletedProcess[str]],
    old: str,
    new: str,
    with_config: list[str],
    lines: list[tuple[str, str]],
    tmp_path: Path,
) -> None:
    for name in ("v1", "v2"):
        _beside(tmp_path, name, _HAZARDS if name in with_config else "")
    result = run("diff", old, new, cwd=tmp_path)
    assert result.returncode == 0
    assert result.stderr == "".join(
        _not_used(str(Path(folder, "graph_config.json")), side=side)
        for folder, side in lines
    )
    assert run("diff", old, new, "--config", "v1/a.md", cwd=tmp_path).returncode == 1
    (tmp_path / "c.json").write_text("{}", encoding="utf-8")
    assert run("diff", old, new, "--config", "c.json", cwd=tmp_path).stderr == ""


@pytest.mark.parametrize("run", [_run_package, _run_amalgam], ids=["package", "amalgam"])
def test_the_unused_config_warning_in_a_process(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    _beside(tmp_path)
    result = run("docs", "check", cwd=tmp_path)
    assert result.stderr == _not_used(str(Path("docs", "graph_config.json")))
