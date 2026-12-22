"""Reference sample validations and quoted CLI and export output guards."""

from __future__ import annotations

import json
import re
import shlex
import subprocess
import sys
from collections import Counter
from collections.abc import Callable, Iterator
from itertools import takewhile
from pathlib import Path

import pytest
from _cli_helpers import (
    ADR,
    DEMO,
    INVALID_GRAPH,
    ROOT,
    SAMPLES_DIR,
    WORKSPACE_DIR,
    _run_amalgam_inproc,
    _run_package_inproc,
)
from harness import compile_docs
from markdown_it import MarkdownIt
from markdown_it.token import Token

from prosedag.cli.query import main
from prosedag.parsers.markdown_parser import parse

POLICY_MEMO = SAMPLES_DIR / "policy_memo.md"


RECIPE = SAMPLES_DIR / "recipe.md"


RECIPE_CONFIG = SAMPLES_DIR / "recipe_config.json"


DB_MIGRATION = SAMPLES_DIR / "db_migration.md"


POSTMORTEM = SAMPLES_DIR / "postmortem.md"


SAFETY_CASE = SAMPLES_DIR / "safety_case.md"


SAFETY_CONFIG = SAMPLES_DIR / "safety_case_config.json"


def test_demo_parses_without_crash() -> None:
    assert DEMO.exists(), f"argument.md not found at {DEMO}"
    c = compile_docs(DEMO)
    c.assert_valid()
    assert set(c.dag.nodes) == c.ir.nodes  # no phantom alias nodes (H12b)


def test_demo_is_acyclic() -> None:
    cycle = compile_docs(DEMO).dag.find_cycle()
    assert cycle is None, f"Unexpected cycle in argument.md: {cycle}"


def test_demo_node_count() -> None:
    ir = parse(str(DEMO))
    assert len(ir.nodes) == 15, (
        f"argument.md content node count changed: expected 15, got {len(ir.nodes)}"
    )


def test_demo_no_orphans() -> None:
    orphans = compile_docs(DEMO).dag.orphans()
    assert orphans == [], f"Unexpected orphans in argument.md: {orphans}"


def test_demo_has_longest_path() -> None:
    path = compile_docs(DEMO).dag.longest_path()
    assert len(path) >= 3, f"Longest path suspiciously short: {path}"


@pytest.mark.parametrize("runner", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
@pytest.mark.parametrize(
    "target", [DEMO, DB_MIGRATION, POSTMORTEM, WORKSPACE_DIR], ids=lambda p: p.name
)
def test_library_longest_path_matches_cli_chain(
    runner: Callable[..., subprocess.CompletedProcess[str]], target: Path
) -> None:
    """Regression (P2-35): the library Graph.longest_path() and the CLI 'chain' agree."""
    files = sorted(target.rglob("*.md")) if target.is_dir() else [target]
    library = compile_docs(*files).dag.longest_path()
    proc = runner(str(target), "chain")
    assert proc.returncode == 0, proc.stderr
    lines = proc.stdout.splitlines()
    assert lines[0] == f"Longest path ({len(library)} nodes):"
    assert [ln.split()[1] for ln in lines[1:]] == library
    assert len(library) > 1


def test_adr_parses_cleanly() -> None:
    assert ADR.exists(), f"adr.md not found at {ADR}"
    c = compile_docs(ADR)
    c.assert_valid()
    assert c.dag.find_cycle() is None
    assert c.dag.orphans() == []
    assert set(c.dag.nodes) == c.ir.nodes  # no phantom alias nodes (H12b)
    assert len(c.dag.longest_path()) == 4


def test_policy_memo_parses_cleanly() -> None:
    assert POLICY_MEMO.exists(), f"policy_memo.md not found at {POLICY_MEMO}"
    c = compile_docs(POLICY_MEMO)
    c.assert_valid()
    ir, dag = c.ir, c.dag
    assert dag.find_cycle() is None
    assert dag.orphans() == []
    assert len(ir.nodes) == 9
    assert "@sub-question:grid-interconnection-delays" in ir.nodes
    assert "@sub-question:resale-value-volatility" in ir.nodes


def test_invalid_graph_exits_1() -> None:
    sys.argv = ["prosedag", str(INVALID_GRAPH), "check"]
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 1


def test_invalid_graph_has_cycle_and_orphan() -> None:
    dag = compile_docs(INVALID_GRAPH).dag
    cycle_result = dag.find_cycle()
    assert cycle_result is not None
    assert "@decision:disconnected" in dag.orphans()
    cycle_nodes: set[str] = {n for edge in cycle_result for n in edge}
    assert {"@decision:service-alpha", "@decision:service-beta"}.issubset(cycle_nodes)


def test_recipe_parses_cleanly_and_traces_descendants() -> None:
    assert RECIPE.exists(), f"recipe.md not found at {RECIPE}"
    assert RECIPE_CONFIG.exists(), f"recipe_config.json not found at {RECIPE_CONFIG}"
    c = compile_docs(RECIPE, config=str(RECIPE_CONFIG))
    c.assert_valid()
    ir, dag = c.ir, c.dag
    assert dag.find_cycle() is None
    assert dag.orphans() == []
    assert len(ir.nodes) == 13

    # Resting window failure affects baking and shell outcome downstream
    descendants = set(dag.descendants("@constraint:resting-window"))
    assert {"@step:bake-shells", "@outcome:macaron-shells"}.issubset(descendants)


def _parse_workspace() -> tuple:
    c = compile_docs(*sorted(WORKSPACE_DIR.glob("*.md")))
    return c.ir, c.result, c.dag


def test_workspace_parses_cleanly() -> None:
    assert WORKSPACE_DIR.exists(), f"samples/workspace/ not found at {WORKSPACE_DIR}"
    ir, result, dag = _parse_workspace()
    assert dag.find_cycle() is None
    assert dag.orphans() == []
    assert result.dangling_edges == []
    assert result.dangling_cites == {}
    assert result.provenance_mismatches == []
    assert len(ir.nodes) == 7


def test_workspace_cross_file_dependency_reachable() -> None:
    ir, _, dag = _parse_workspace()
    descendants = dag.descendants("@requirement:tenant-isolation")
    assert "@invariant:jwt-schema" in descendants, (
        f"Cross-file edge not traversable; descendants: {descendants}"
    )


_SAMPLE_CONFIGS = {
    "adr.md": "adr_config.json",
    "adr_agent_transduction.md": "adr_agent_transduction_config.json",
    "argument.md": "argument_config.json",
    "db_migration.md": "db_migration_config.json",
    "invalid_graph.md": None,
    "policy_memo.md": "policy_memo_config.json",
    "postmortem.md": "postmortem_config.json",
    "recipe.md": "recipe_config.json",
    "safety_case.md": "safety_case_config.json",
    "annotated": None,
    "unannotated": None,
    "workspace": "workspace/graph_config.json",
}


def test_sample_config_table_covers_every_sample() -> None:
    samples = ROOT / "samples"
    shipped = {p.name for p in samples.glob("*.md")} | {p.name for p in samples.iterdir() if p.is_dir()}
    assert shipped == set(_SAMPLE_CONFIGS)


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
@pytest.mark.parametrize("sample", sorted(_SAMPLE_CONFIGS))
def test_sample_lints_clean_under_strict_lint(
    run: Callable[..., subprocess.CompletedProcess[str]], sample: str, tmp_path: Path
) -> None:
    """P3-8 (sample-relation-configs), P3-41 (samples-lint-clean): each sample, with its
    own config or the default, has no lint warning at all.
    """
    cfg = _SAMPLE_CONFIGS[sample]
    config = ["--config", str(ROOT / "samples" / cfg)] if cfg else []
    proc = run(str(ROOT / "samples" / sample), *config, "lint", "--strict-lint", cwd=tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    # No warning at all; a hint (H_UNTYPED_ARROW) is advisory and is no warning.
    assert re.search(r"^0 warnings?(\(s\))?[.,]", proc.stdout, re.M), proc.stdout


_FILE_MARKER = re.compile(r"<!-- file: (\S+) -->")


def _fences(doc: Path) -> Iterator[tuple[Token, dict[str, str]]]:
    """Each fence of `doc`, with the files marked so far. A `<!-- file: NAME -->` line
    above a fence marks its content as a file. It goes above an `<!-- example: ... -->`
    line, which must stay nearest to the fence (tests/meta/test_doc_examples.py)."""
    files: dict[str, str] = {}
    name = None
    for block in MarkdownIt().parse(doc.read_text(encoding="utf-8")):
        if block.type == "html_block" and (marker := _FILE_MARKER.match(block.content)):
            name = marker[1]
        if block.type == "fence":
            if name:
                files[name], name = block.content, None
            yield block, files


def _quoted_cli_outputs() -> Iterator[tuple[str, list[str], list[str], dict[str, str]]]:
    """Each quote carries the marked files (`_fences`) that its command names, each as
    an argument of its own."""
    docs = [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md")), *sorted(SAMPLES_DIR.rglob("*.md"))]
    for doc in docs:
        for block, files in _fences(doc):
            if block.info.strip() not in {"", "bash", "sh", "shell"}:
                continue
            lines = re.sub(r"\\\n[ \t]*", " ", block.content).splitlines()
            for i, command in enumerate(lines):
                if not command.startswith("prosedag "):
                    continue
                quoted = [
                    line[2:] for line in takewhile(lambda s: s.startswith("# "), lines[i + 1 :])
                ]
                if quoted:
                    argv = shlex.split(command)[1:]
                    label = f"{doc.relative_to(ROOT).as_posix()}: {command}"
                    yield label, argv, quoted, {a: files[a] for a in argv if a in files}


def test_quoted_cli_outputs_are_found() -> None:
    """Pins which docs quote output and how often, so that a quote the scan no longer
    sees (removed, moved away from its command, another fence language) fails here."""
    assert Counter(label.split(": ")[0] for label, *_ in _quoted_cli_outputs()) == {
        "README.md": 1,
        "docs/getting_started.md": 1,
        "docs/syntax_guide.md": 5,
        "samples/adr_agent_transduction.md": 1,
        "samples/db_migration.md": 2,
        "samples/postmortem.md": 3,
        "samples/recipe.md": 2,
        "samples/safety_case.md": 2,
        "samples/workspace/billing_service.md": 1,
    }


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
@pytest.mark.parametrize(
    ("argv", "quoted", "files"),
    [pytest.param(*case, id=label) for label, *case in _quoted_cli_outputs()],
)
def test_quoted_cli_output_matches_real_output(
    argv: list[str],
    quoted: list[str],
    files: dict[str, str],
    run: Callable[..., subprocess.CompletedProcess[str]],
    tmp_path: Path,
) -> None:
    """The comment lines immediately below a command quote its complete stdout."""
    for name, content in files.items():
        (tmp_path / name).write_text(content, encoding="utf-8")
    proc = run(*argv, cwd=tmp_path if files else ROOT)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert quoted == proc.stdout.splitlines()


@pytest.mark.parametrize("run", [_run_package_inproc, _run_amalgam_inproc], ids=["package", "amalgam"])
def test_extension_guide_export_excerpt_matches_real_export(
    run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path
) -> None:
    """The extension guide's JSON export, "trimmed to one node", is an excerpt of the
    export of the syntax guide's `architecture.md`: every listed value is the real one.
    """
    guide = (ROOT / "docs" / "extension_guide.md").read_text(encoding="utf-8")
    tokens = MarkdownIt().parse(guide)
    fences = [
        fence
        for text, fence in zip(tokens, tokens[2:], strict=False)
        if "trimmed to one node" in text.content and fence.type == "fence"
    ]
    assert len(fences) == 1, "expected one fence right after the 'trimmed to one node' paragraph"
    excerpt = json.loads(fences[0].content)
    assert all(excerpt[key] for key in ("nodes", "edges", "attrs", "refs", "edge_sites"))

    *_, (_, files) = _fences(ROOT / "docs" / "syntax_guide.md")
    for name in ("architecture.md", "graph_config.json"):
        (tmp_path / name).write_text(files[name], encoding="utf-8")
    proc = run(
        "architecture.md", "--config", "graph_config.json", "export", "--format", "json", cwd=tmp_path
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    real = json.loads(proc.stdout)

    assert excerpt.keys() == real.keys()
    for key in ("nodes", "edges", "edge_sites"):
        assert [item for item in excerpt[key] if item not in real[key]] == [], key
    for key in ("attrs", "refs"):
        assert excerpt[key] == {node: real[key][node] for node in excerpt[key]}, key
    for key in ("cross_edges", "relation_classes"):
        assert excerpt[key] == real[key], key


def test_db_migration_parses_cleanly() -> None:
    assert DB_MIGRATION.exists(), f"db_migration.md not found at {DB_MIGRATION}"
    c = compile_docs(DB_MIGRATION)
    c.assert_valid()
    assert c.dag.find_cycle() is None
    assert c.dag.orphans() == []
    assert len(c.ir.nodes) == 8


def test_db_migration_chain_covers_all_phases() -> None:
    path = compile_docs(DB_MIGRATION).dag.longest_path()
    pipeline = [
        "@requirement:zero-downtime",
        "@decision:dual-write-proxy",
        "@decision:cdc-backfill",
        "@invariant:checksum-parity",
        "@decision:read-cutover",
        "@decision:retire-v14",
    ]
    assert path == pipeline, (
        f"Critical path mismatch:\nExpected: {pipeline}\nGot: {path}"
    )


def test_postmortem_parses_cleanly() -> None:
    assert POSTMORTEM.exists(), f"postmortem.md not found at {POSTMORTEM}"
    c = compile_docs(POSTMORTEM)
    c.assert_valid()
    assert c.dag.find_cycle() is None
    assert c.dag.orphans() == []
    assert len(c.ir.nodes) == 7


def test_postmortem_rca_finds_contributing_factors() -> None:
    ancestors = set(compile_docs(POSTMORTEM).dag.ancestors("@claim:checkout-outage"))
    expected = {
        "@argument:pool-exhaustion",
        "@argument:slow-third-party",
        "@argument:retry-amplification",
        "@closure:resilience-guarantee",
        "@requirement:circuit-breaker",
        "@requirement:jittered-backoff",
    }
    assert expected.issubset(ancestors), (
        f"Missing RCA ancestors: {expected - ancestors}"
    )


def test_postmortem_blast_radius() -> None:
    dag = compile_docs(POSTMORTEM).dag
    descendants = set(dag.descendants("@argument:slow-third-party"))
    assert {"@argument:pool-exhaustion", "@claim:checkout-outage"}.issubset(descendants)


def test_safety_case_parses_cleanly() -> None:
    assert SAFETY_CASE.exists(), f"safety_case.md not found at {SAFETY_CASE}"
    assert SAFETY_CONFIG.exists(), f"safety_case_config.json not found at {SAFETY_CONFIG}"
    c = compile_docs(SAFETY_CASE, config=str(SAFETY_CONFIG))
    c.assert_valid()
    assert c.dag.find_cycle() is None
    assert c.dag.orphans() == []
    assert len(c.ir.nodes) == 7


def test_safety_case_evidence_traces_to_goal() -> None:
    dag = compile_docs(SAFETY_CASE, config=str(SAFETY_CONFIG)).dag
    descendants = set(dag.descendants("@evidence:hil-fault-injection-log"))
    expected_path = {
        "@claim:dual-channel-plausibility",
        "@strategy:sensor-actuator-decoupling",
        "@goal:zero-uncommanded-torque",
    }
    assert expected_path.issubset(descendants), (
        f"GSN proof chain broken: {expected_path - descendants}"
    )


