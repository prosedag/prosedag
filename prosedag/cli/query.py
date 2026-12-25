"""CLI — wires parser → engine.

Usage:
  python -m prosedag.cli.query <document> [--config PATH] [--parser MODULE] <command>

Commands:  check | cycles | chain | edges | ancestors <id> | descendants <id>
           | export [--format NAME] | refs | search <words> | show <id> | lint
       python -m prosedag.cli.query diff <old> <new> [--json]
       python -m prosedag.cli.query mcp <root> [--config PATH]

--parser  accepts any importable module exporting parse(doc_path, config=None) -> GraphIR.
          Default: prosedag.parsers.markdown_parser
--config  path passed through to the parser (defaults to graph_config.json lookup)
--format  built-in names: json, mermaid, markdown. Entry-point names or 'pkg.module:fn'.
"""

from __future__ import annotations

import argparse
import codecs
import contextlib
import importlib
import os
import re
import shlex
import stat
import subprocess
import sys
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from collections.abc import Set as AbstractSet
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from prosedag import engine
from prosedag.cli._manifest import VERSION
from prosedag.diff import GraphDiff, OutsideText, compare, text_outside_nodes
from prosedag.engine import Graph, Reached
from prosedag.ir import (
    DuplicateNodeError,
    GraphIR,
    TextBlock,
    ValidationResult,
    _bound_edge,
    _bound_endpoint,
    _bound_source,
    _cross_edges,
    _declared_attrs,
    _edge_sites,
    _ir_shape_error,
    _is_line,
    _json_default,
    _name_owners,
    _provenance_matches,
    _refs,
    _split_named,
    _split_target,
    _unique_owners,
    bind_targets,
    is_flow,
    merge,
    ref_binder,
    resolve_target,
    target_resolver,
    validate_workspace,
)
from prosedag.linter import _one_line
from prosedag.parsers.markdown_clean import CleanError, apply_spans, clean_spans
from prosedag.parsers.markdown_parser import (
    _PACKAGED_CONFIGS,
    ConfigError,
    NestingLimitError,
    _explicit_config_path,
    _parse_text,
    _read_document,
    _stat_found,
    _warned_config_lines,
    load_config,
    node_lines,
)
from prosedag.sarif import sarif_log
from prosedag.search import (
    SearchHit,
    _alias_list,
    _field_text,
    query_words,
    search_nodes,
)

_EXCLUDE_DIRS = frozenset(
    {".git", ".venv", "venv", "node_modules", "dist", "build", "__pycache__"}
)


def _raise(e: OSError) -> None:
    """os.walk's onerror: the directory named as the found files are, so root '.'
    gives 'ws/lock', not './ws/lock'."""
    e.filename = str(Path(e.filename))
    raise e


def _discover_files(root: Path) -> list[Path]:
    """The .md files under root. OSError for a directory it cannot list, or
    for a found path that is not a regular file once links are followed: it is
    never opened, so a FIFO does not block."""
    found: list[Path] = []
    for folder, dirs, names in os.walk(root, onerror=_raise):
        # Only the names below root: a workspace that itself sits under an
        # excluded name (~/build/notes) is still searched. Sorted in place, so the walk
        # is depth-first in sorted order and the unlistable directory named does not
        # depend on the listing order.
        dirs[:] = sorted(d for d in dirs if d not in _EXCLUDE_DIRS)
        found += [Path(folder, name) for name in names if name.endswith(".md")]
    found.sort()
    for path in found:
        try:
            mode = os.stat(path).st_mode
        except OSError:  # missing or unreadable: read as before
            continue
        if not stat.S_ISREG(mode):
            raise OSError(0, "not a regular file", str(path))
    return found


class _Documents:
    """Looks at, finds and reads what _compile parses: all it does with a path. The
    MCP server gives one that stays inside its root."""

    def stat(self, target: Path) -> os.stat_result | None:
        return _stat_found(target)  # not exists(): from Python 3.14 it hides an OSError

    def look(self, path: Path) -> os.stat_result | None:
        """stat(), and None also for a path that cannot be looked at."""
        try:
            return self.stat(path)
        except (OSError, ValueError):
            return None

    def discover(self, root: Path) -> list[Path]:
        return _discover_files(root)

    def read(self, path: str) -> str:
        return _read_document(Path(path))


def _src_loc(src: str, line: int, ir: GraphIR) -> str:
    """Human-readable provenance string for a ref site, a line break in the file or
    source name as a character reference. A plugin's source_file may be missing or no str."""
    if src.endswith(":root"):
        return f"{_one_line(src[:-5])}:{line}"
    file = getattr(ir.attrs.get(src), "source_file", "")
    prefix = f"{_one_line(f'{file}')}:" if file else ""
    return f"{prefix}{line} ← {_one_line(src)}"


# ---------------------------------------------------------------------------
# Schema / self-documentation
# ---------------------------------------------------------------------------


def _print_schema() -> None:
    """Print manifest as JSON and exit. Called when --schema is in sys.argv.

    With no command name anywhere, a word right after --schema that is no flag is a
    usage error (exit 2), not a request for the whole manifest."""
    import json as _json

    from prosedag.cli._manifest import COMMANDS, GLOBAL_FLAGS, NOTES

    cmd_names = {c["name"] for c in COMMANDS}
    mentioned = next((a for a in sys.argv[1:] if a in cmd_names), None)
    after = sys.argv[sys.argv.index("--schema") + 1 :][:1]
    if not mentioned and after and not after[0].startswith("-"):
        print(
            "prosedag: error: --schema takes a command name, not "
            f"'{_one_line(after[0])}' (one of: {', '.join(c['name'] for c in COMMANDS)})",
            file=sys.stderr,
        )
        sys.exit(2)
    if mentioned:
        payload = next(c for c in COMMANDS if c["name"] == mentioned)
    else:
        payload = {"commands": COMMANDS, "global_flags": GLOBAL_FLAGS, "notes": NOTES}
    print(_json.dumps(payload, indent=2))


# ---------------------------------------------------------------------------
# Argument parser (introspected by tests/meta/test_manifest_drift.py)
# ---------------------------------------------------------------------------


_DEFAULT_PARSER = "prosedag.parsers.markdown_parser"


def _query_text(value: str) -> str:
    """search's query argument: one without a word is a usage error."""
    if not query_words(value):
        raise argparse.ArgumentTypeError("the query has no letter or digit")
    return value


def _positive_int(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        number = 0
    if number < 1:
        raise argparse.ArgumentTypeError(f"'{_one_line(value)}' is not a whole number above 0")
    return number


def _one_of(*names: str) -> Callable[[str], str]:
    """An argparse type that takes one of names."""

    def check(value: str) -> str:
        if value not in names:
            raise argparse.ArgumentTypeError(
                f"'{_one_line(value)}' is not one of: {', '.join(names)}"
            )
        return value

    return check


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="prosedag graph query engine")
    p.add_argument(
        "--version",
        action="version",
        version=f"prosedag {VERSION}",
        help="Print the version and exit",
    )
    p.add_argument("document", help="Path to document or workspace directory")
    p.add_argument(
        "--config",
        default=None,
        help="Config file path (defaults to graph_config.json)",
    )
    p.add_argument(
        "--parser",
        default=_DEFAULT_PARSER,
        help="Importable module implementing parse(doc, config=None) -> GraphIR",
    )

    sub = p.add_subparsers(dest="command", required=True)

    # check
    chk = sub.add_parser("check")
    chk.add_argument(
        "--json", dest="json_out", action="store_true", help="Output as JSON"
    )
    chk.add_argument(
        "--format",
        type=_one_of("text", "json", "sarif"),
        default=None,
        help="text (default), json or sarif; --json means json",
    )
    chk.add_argument(
        "--strict-qualifiers",
        action="store_true",
        help=(
            "Fail with E_UNKNOWN_QUALIFIER when a node uses a qualifier not configured for "
            "its type (S12 [qualifier-policy]); default --parser only"
        ),
    )
    chk.add_argument(
        "--strict-metadata",
        action="store_true",
        help=(
            "Fail with E_UNKNOWN_METADATA_KEY or E_INVALID_METADATA_VALUE when a node's "
            "metadata breaks the config's metadata schema (S19 [metadata-policy]); "
            "default --parser only"
        ),
    )

    # graph queries
    sub.add_parser("cycles")
    sub.add_parser("chain")
    sub.add_parser("edges")
    refs = sub.add_parser("refs")
    refs.add_argument(
        "--json",
        dest="json_out",
        action="store_true",
        help="One entry per citation site, with the node its target resolves to",
    )

    search = sub.add_parser("search")
    search.add_argument(
        "query", type=_query_text, help="Words to look for, or an exact ID or alias"
    )
    search.add_argument(
        "--type",
        dest="node_type",
        default=None,
        metavar="TYPE",
        help="Only nodes of this type"
    )
    search.add_argument(
        "--limit",
        type=_positive_int,
        default=10,
        metavar="N",
        help="Most hits to print (default 10)"
    )
    search.add_argument("--json", dest="json_out", action="store_true", help="Output as JSON")

    for name in ("ancestors", "descendants"):
        related = sub.add_parser(name)
        related.add_argument("node_id", help="Canonical ID (@type:slug) or alias (@ALIAS)")
        related.add_argument(
            "--depth",
            type=_positive_int,
            default=None,
            metavar="N",
            help="Stop after N steps",
        )
        related.add_argument(
            "--relation",
            action="append",
            default=None,
            metavar="NAME",
            help="Follow only edges with this relation; repeatable",
        )
        related.add_argument(
            "--json", dest="json_out", action="store_true", help="Output as JSON"
        )

    show = sub.add_parser("show")
    show.add_argument("node_id", help="Canonical ID (@type:slug) or alias (@ALIAS)")
    show.add_argument(
        "--json", dest="json_out", action="store_true", help="Output as JSON"
    )

    exp = sub.add_parser("export")
    exp.add_argument(
        "--format",
        default="mermaid",
        help="json, mermaid, markdown, entry-point name, or 'pkg.module:fn'",
    )
    exp.add_argument(
        "--headers",
        metavar="{keep,drop}",
        help=(
            "--format markdown only: keep a declaration's topic as a bold label "
            "(default), or drop the whole header"
        ),
    )
    exp.add_argument(
        "--out-dir",
        metavar="DIR",
        help="--format markdown only: write one file per input under DIR",
    )

    # diff takes two paths and no document: _diff_argv() puts it in this shape.
    diff = sub.add_parser("diff", prog=f"{p.prog} diff")
    diff.add_argument("old", help="The earlier document or directory")
    diff.add_argument("new", help="The later document or directory")
    diff.add_argument(
        "--config", dest="diff_config", default=None, metavar="CONFIG", help="As before the command"
    )
    diff.add_argument(
        "--parser", dest="diff_parser", default=None, metavar="PARSER", help="As before the command"
    )
    diff.add_argument("--json", dest="json_out", action="store_true", help="Output as JSON")

    # mcp takes a folder and no document: _diff_argv() puts it in this shape too.
    mcp = sub.add_parser(
        "mcp",
        prog=f"{p.prog} mcp",
        description=(
            "Serve the graph queries to an agent over the Model Context Protocol, on "
            "stdin and stdout. The server only reads, and reads no document outside ROOT."
        ),
    )
    mcp.add_argument("root", metavar="ROOT", help="The folder that the server reads")
    mcp.add_argument(
        "--config",
        dest="mcp_config",
        default=None,
        metavar="CONFIG",
        help=(
            "The config file for every call; it may lie outside ROOT. Without it, "
            "graph_config.json in ROOT, else the packaged config"
        ),
    )

    # lint (S5 [compiler-linter-split])
    lint_parser = sub.add_parser("lint")
    lint_parser.add_argument(
        "--format",
        type=_one_of("text", "sarif"),
        default="text",
        help="text (default) or sarif",
    )
    lint_parser.add_argument(
        "--strict-lint",
        action="store_true",
        help=(
            "Exit with code 1 if any advisory linter warnings are found (S5 [compiler-linter-split]); "
            "hints (H_ codes) never count"
        ),
    )
    return p


# ---------------------------------------------------------------------------
# Graph compilation pass
# ---------------------------------------------------------------------------


@dataclass
class _Workspace:
    """A compiled document or workspace: what every graph command reads."""

    target: Path
    files: list[Path]
    ir: GraphIR
    result: ValidationResult
    dag: Graph
    config: Any  # what the parser received: see _parser_config
    # The citation index as parsed, each target as written (ir.refs is bound).
    written_refs: dict[str, list[tuple[int, str]]]
    # root_relative_names(): each file's path as given to the parser → the name a
    # file part is matched against (EC6 [file-qualified-citation]).
    root_paths: dict[str, str]
    # Each file's text as the default parser read it, in the order of files; empty
    # for a --parser module. The strict checks lint these: a pipe reads only once.
    texts: list[str]
    # (source, target, relation) as parsed → its edges not written as F6
    # [cross-boundary-edge] blocks: the ones that have a site in written_refs.
    typed_edges: Counter[tuple[str, str, str]]
    # ir.edge_sites as parsed, each end as written (ir.edge_sites is bound).
    written_edge_sites: list[tuple[str, str, str, int]]
    # ir.edges as parsed, each end as written (ir.edges is bound).
    written_edges: list[tuple[str, str, str]]
    # Each file's blocks, in the order of files, when the caller asked for them;
    # empty otherwise, and for a --parser module.
    blocks: list[list[TextBlock]]
    # Each file whose own parse declared no node, sorted, spelled as the parser got
    # it, as 'file' in a finding is. A --parser module need fill no attrs.
    files_without_nodes: list[str]


def _parser_config(args: argparse.Namespace) -> Any:
    """The config for the parser. The default parser gets the loaded config, read
    once per command, not once per file; a --parser module gets the
    --config value unchanged (a path or None).
    """
    if args.parser == _DEFAULT_PARSER:
        return load_config(args.config)
    return args.config


def _load_parser(args: argparse.Namespace) -> Any:
    """The --parser module. One that cannot be imported, or that has no callable
    parse, is an error line, checked before the config or the
    path is looked at; exceptions raised inside parse() propagate. Each line is
    written through _one_line, reason included, so it stays one line. An empty or
    relative name, which import_module rejects with ValueError or TypeError, is
    checked before the import; only ImportError is caught around it, so a plugin
    module's own exceptions propagate."""
    if not args.parser:
        sys.exit(_one_line(f"Cannot import parser '{args.parser}': empty module name"))
    if args.parser.startswith("."):
        sys.exit(
            _one_line(
                f"Cannot import parser '{args.parser}': "
                "relative module names are not supported"
            )
        )
    try:
        parser_mod = importlib.import_module(args.parser)
    except ImportError as e:
        sys.exit(_one_line(f"Cannot import parser '{args.parser}': {e}"))
    if not callable(getattr(parser_mod, "parse", None)):
        sys.exit(
            _one_line(f"Cannot import parser '{args.parser}': module has no callable 'parse'")
        )
    return parser_mod


def root_relative_names(document: str, files: list[Path]) -> dict[str, str]:
    """Each file's path as given to the parser → the name a file part is matched
    against (EC6 [file-qualified-citation]): its path from the workspace root
    *document*, or, for a single document (files == [Path(document)]), its file
    name. Never the path as typed, so findings do not depend on the working
    directory. The keys are the paths _compile parses: *document*
    itself for a single document, str(f) for each workspace file.
    """
    root = Path(document)
    if files == [root]:
        return {document: root.name}
    return {str(f): f.relative_to(root).as_posix() for f in files}


def compile_ir(
    ir: GraphIR, *, root_paths: Mapping[str, str]
) -> tuple[GraphIR, ValidationResult, Graph]:
    """Validate, bind and build parsed IR: the graph every command reads.

    Returns the bound IR, the findings and the DAG. root_paths is
    validate_workspace's, from root_relative_names(). The test harness
    (tests/harness.py) builds graphs through this too.
    """
    # Validate, then bind file-qualified and alias targets (S16 [path-provenance], EC6 [file-qualified-citation])
    result = validate_workspace(ir, root_paths=root_paths)
    ir = bind_targets(ir)
    dag = engine.build(ir)
    return ir, result, dag


def _read_error(path: str, e: OSError | UnicodeDecodeError) -> str:
    """The error for a document that cannot be read or is not UTF-8 text."""
    if isinstance(e, UnicodeDecodeError):
        return (
            f"Error: '{_one_line(path)}' is not UTF-8 text: "
            f"cannot decode at byte offset {e.start}"
        )
    return f"Error: cannot read '{_one_line(path)}': {e.strerror or e}"


def _parse_document(
    parser_mod: Any,
    path: str,
    config: Any,
    name: str,
    texts: list[str],
    documents: _Documents,
    blocks: list[list[TextBlock]] | None = None,
) -> GraphIR:
    """The GraphIR of the document at *path*, parser_mod being the --parser module
    *name*. The default parser's document is read here, once, and its text appended
    to *texts*; one that cannot be read is an error, not a traceback. A --parser
    module gets parse(path, config), and its own exceptions propagate; a result
    without the GraphIR shape is one error line, naming the module. With
    *blocks*, the default parser appends the document's blocks to it."""
    if name != _DEFAULT_PARSER:
        ir = parser_mod.parse(path, config)
        reason = _ir_shape_error(ir)
        if reason is not None:
            sys.exit(_one_line(f"Error: --parser '{name}' did not return a GraphIR: {reason}"))
        return ir
    try:
        text = documents.read(path)
        texts.append(text)
        found: list[TextBlock] | None = None
        if blocks is not None:
            found = []
            blocks.append(found)
        return _parse_text(text, path, config, found)
    except (OSError, UnicodeDecodeError) as e:
        sys.exit(_read_error(path, e))


def _unused_config(
    document: str, documents: _Documents
) -> tuple[Path, os.stat_result] | None:
    """The graph_config.json in the folder of *document*, the folder that holds it
    for a file, when config discovery does not use that file; else None. The file is
    looked at, never opened."""
    target = Path(document)
    found = documents.look(target)
    if found is None:  # the command says so
        return None
    folder = target if stat.S_ISDIR(found.st_mode) else target.parent
    beside = folder / "graph_config.json"
    info = documents.look(beside)
    if info is None or not stat.S_ISREG(info.st_mode):
        return None
    # The same file on disk, not the same name. The one of the current directory is
    # in use, or was warned about as one that cannot be used.
    used = [documents.look(Path("graph_config.json"))]
    used += [_Documents().look(path) for path in _PACKAGED_CONFIGS]
    if any(other is not None and os.path.samestat(info, other) for other in used):
        return None
    return beside, info


def _shell_word(path: str) -> str:
    """*path* as one argument of a command line, quoted only when it has to be."""
    if path.startswith("-"):  # else it is read as an option
        path = os.path.join(".", path)
    if os.name == "nt":
        return subprocess.list2cmdline([path])
    return shlex.quote(path)


def _warn_unused_config(
    args: argparse.Namespace, sides: list[tuple[str, str]] | None = None
) -> None:
    """One warning for a config beside the document that discovery does not use
    (S11 [config-contract]). *sides* is diff's (name, document) pairs; a file that
    both have is warned about once. None with --config, or with another --parser,
    which finds its config itself."""
    if args.config is not None or args.parser != _DEFAULT_PARSER:
        return
    documents = _Documents()
    unused: list[tuple[list[str], Path, os.stat_result]] = []
    for side, document in sides or [("", args.document)]:
        found = _unused_config(document, documents)
        if found is None:
            continue
        path, info = found
        names = next((n for n, _, i in unused if os.path.samestat(i, info)), None)
        if names is None:
            unused.append(([side], path, info))
        else:
            names.append(side)
    for names, path, _ in unused:
        prefix = f"{' and '.join(names)}: " if names[0] else ""
        print(
            f"Warning: {prefix}{_one_line(str(path))}: not used, since graph_config.json "
            "is looked for in the current directory only; pass --config "
            f"{_one_line(_shell_word(str(path)))} to use it",
            file=sys.stderr,
        )


def _compile(
    args: argparse.Namespace,
    loaded: tuple[Any, Any] | None = None,
    documents: _Documents | None = None,
    with_blocks: bool = False,
) -> _Workspace:
    """The compiled args.document. loaded is (parser module, config) when the
    caller compiles more than one path and has them already. documents finds and
    reads the files; without it they are read as they are. with_blocks keeps each
    file's blocks, for diff."""
    if loaded is None:
        # The config is loaded before the path is looked at, so an invalid
        # config is reported even for a missing path or a directory with no .md file.
        loaded = _load_parser(args), _parser_config(args)
        _warn_unused_config(args)  # before any error that the other config explains
    parser_mod, config = loaded
    documents = documents or _Documents()
    target = Path(args.document)
    try:
        found = documents.stat(target)
    except OSError as e:  # a path the OS cannot inspect, e.g. a name too long
        # An OSError with no errno writes its text, as _read_error does.
        sys.exit(f"Error: path cannot be read: '{_one_line(str(target))}': {e.strerror or e}")
    if found is None:
        sys.exit(f"Error: path does not exist: '{_one_line(str(target))}'")

    texts: list[str] = []
    blocks: list[list[TextBlock]] = []
    collected = blocks if with_blocks else None
    if stat.S_ISDIR(found.st_mode):
        try:
            files = documents.discover(target)
        except OSError as e:
            sys.exit(_read_error(e.filename, e))
        if not files:
            sys.exit(f"No .md files found under '{_one_line(str(target))}'")
        parsed = {
            str(f): _parse_document(
                parser_mod, str(f), config, args.parser, texts, documents, collected
            )
            for f in files
        }
        ir = merge(list(parsed.values()))
    else:
        files = [target]
        ir = _parse_document(
            parser_mod, args.document, config, args.parser, texts, documents, collected
        )
        parsed = {args.document: ir}
    without_nodes = sorted(path for path, part in parsed.items() if not part.nodes)

    root_paths = root_relative_names(args.document, files)
    written_refs = {t: list(sites) for t, sites in _refs(ir).items()}
    typed_edges = Counter((u, v, rel) for u, v, rel in ir.edges)
    typed_edges -= Counter((u, v, rel) for u, v, rel in _cross_edges(ir))
    written_edge_sites = list(_edge_sites(ir))
    written_edges = list(ir.edges)
    ir, result, dag = compile_ir(ir, root_paths=root_paths)
    return _Workspace(
        target,
        files,
        ir,
        result,
        dag,
        config,
        written_refs,
        root_paths,
        texts,
        typed_edges,
        written_edge_sites,
        written_edges,
        blocks,
        without_nodes,
    )


# ---------------------------------------------------------------------------
# Commands — each returns the exit code
# ---------------------------------------------------------------------------


def _require_default_parser(args: argparse.Namespace, what: str, remedy: str = "") -> None:
    """An error line when *what*, which runs the linter, is given another --parser: the
    linter knows only the default grammar. The module is not imported. *remedy*, ending
    in ', ', goes before the two ways out that name --parser."""
    if args.parser != _DEFAULT_PARSER:
        # _one_line keeps the line one line, whatever the --parser name holds.
        sys.exit(
            _one_line(
                f"Error: {what} checks the default grammar only; --parser '{args.parser}' "
                f"is not supported ({remedy}omit --parser, or pass {_DEFAULT_PARSER})"
            )
        )


def _cmd_lint(args: argparse.Namespace) -> int:
    from prosedag.linter import _doc_path_exists, _finished_warnings, _lint_path, lint

    _require_default_parser(args, "lint")
    # An explicit --config is loaded, so validated, even with no file to lint.
    # Loaded once, so a discovered config is read (and warned about) once.
    # Loaded before the path is looked at, as _compile does.
    config = load_config(args.config)
    _warn_unused_config(args)
    target = Path(args.document)
    try:
        exists = _doc_path_exists(target)
    except OSError as e:  # the line _compile prints
        sys.exit(f"Error: path cannot be read: '{_one_line(str(target))}': {e.strerror or e}")
    if not exists:
        # The linter's E_FILE_NOT_FOUND line; always fails.
        missing = lint(str(target), config)
        if args.format == "sarif":
            _print_sarif(_lint_findings(missing))
            return 1
        for w in missing:
            print(f"{_one_line(w.file)}:{w.line} [{w.code}] {w.message}")
        return 1
    try:
        names = (
            [str(f) for f in _discover_files(target)] if target.is_dir() else [args.document]
        )
    except OSError as e:
        sys.exit(_read_error(e.filename, e))
    documents = []
    for name in names:
        try:
            documents.append(_lint_path(name, config))
        except (OSError, UnicodeDecodeError) as e:
            sys.exit(_read_error(name, e))
    # Over all the files at once: two of them may declare one alias (S3 [alias-resolution]).
    all_warnings = _finished_warnings(documents)

    if args.format == "sarif":
        _print_sarif(_lint_findings(all_warnings))
    else:
        _print_lint_text(all_warnings)
    # A found path that is a dangling or looping
    # link is E_FILE_NOT_FOUND, which always fails, as an explicit missing input does.
    # So does any other E_ code: the error class of S5 [compiler-linter-split].
    if any(w.code.startswith("E_") for w in all_warnings):
        return 1
    # Strict mode enforcement (S5 [compiler-linter-split]); a hint never counts.
    return 1 if args.strict_lint and any(not w.code.startswith("H_") for w in all_warnings) else 0


def _lint_findings(warnings: list[Any]) -> list[dict[str, Any]]:
    """lint's warnings as findings, for SARIF."""
    return [
        {"code": w.code, "message": w.message, "file": w.file, "line": w.line}
        for w in warnings
    ]


def _print_sarif(findings: list[dict[str, Any]]) -> None:
    import json as _json

    print(_json.dumps(sarif_log(findings, VERSION), indent=2))


def _print_lint_text(all_warnings: list[Any]) -> None:
    if not all_warnings:
        print("0 warnings.")
        return
    # S5 [compiler-linter-split]: an H_ code is a hint, an advisory level below a warning.
    hints = [w for w in all_warnings if w.code.startswith("H_")]
    warnings = [w for w in all_warnings if not w.code.startswith("H_")]
    for w in all_warnings:
        label = "hint: " if w.code.startswith("H_") else ""
        print(f"{_one_line(w.file)}:{w.line} [{w.code}] {label}{w.message}")
    summary = f"{len(warnings)} warning(s)"
    if hints:
        summary += f", {len(hints)} hint(s)"
    print(f"\n{summary}.")


def _unknown_qualifiers(args: argparse.Namespace, ws: _Workspace) -> list[Any]:
    """W_UNKNOWN_QUALIFIER warnings, collected only under --strict-qualifiers (S12 [qualifier-policy]).

    Only those of a declared node: lint also warns on a header that declares none.
    Paths, not strings: the parser gets './a.md' as given, lint gets 'a.md'."""
    if not args.strict_qualifiers:
        return []
    declared = {(Path(a.source_file), a.line) for a in ws.ir.attrs.values()}
    found = _lint_warnings(ws, {"W_UNKNOWN_QUALIFIER"})
    return [w for w in found if (Path(w.file), w.line) in declared]


def _strict_metadata_warnings(
    args: argparse.Namespace, ws: _Workspace
) -> tuple[list[Any], list[Any]]:
    """The W_UNKNOWN_METADATA_KEY and W_INVALID_METADATA_VALUE warnings, in that order,
    collected only under --strict-metadata (S19 [metadata-policy])."""
    if not args.strict_metadata:
        return [], []
    found = _lint_warnings(ws, {"W_UNKNOWN_METADATA_KEY", "W_INVALID_METADATA_VALUE"})
    return (
        [w for w in found if w.code == "W_UNKNOWN_METADATA_KEY"],
        [w for w in found if w.code == "W_INVALID_METADATA_VALUE"],
    )


def _lint_warnings(ws: _Workspace, codes: set[str]) -> list[Any]:
    """The lint warnings with a code in *codes*, over the text the parse read. Only for
    the default parser (_require_default_parser)."""
    from prosedag.linter import lint_text

    found: list[Any] = []
    for f, text in zip(ws.files, ws.texts, strict=True):
        # The config the parser read, not a second discovery per file.
        warnings = lint_text(text, ws.config, file_path=str(f))
        found.extend(w for w in warnings if w.code in codes)
    return found


def _finding(code: str, category: str, message: str, **detail: Any) -> dict[str, Any]:
    return {"code": code, "category": category, "message": message, **detail}


def _file_compiled(file_spec: str, names: Collection[str]) -> bool:
    """True when the 'file.md#' qualifier file_spec names a compiled file; names
    are the files' paths from the workspace root (_Workspace.root_paths)."""
    return any(_provenance_matches(file_spec, name) for name in names)


def _target_not_found(target: str, names: Collection[str]) -> str:
    """The code for a target that names no declared node (EC6 [file-qualified-citation]).

    E_TARGET_NOT_FOUND for a bare target. For 'file.md#@id': E_FILE_NOT_FOUND
    when no compiled file matches the qualifier, else E_TARGET_NOT_FOUND_IN_FILE.
    """
    file_spec, _ = _split_target(target)
    if file_spec is None:
        return "E_TARGET_NOT_FOUND"
    if _file_compiled(file_spec, names):
        return "E_TARGET_NOT_FOUND_IN_FILE"
    return "E_FILE_NOT_FOUND"


def _provenance_code(cited_file: str, names: Collection[str]) -> str:
    """The code for a node cited in the wrong file (EC6 [file-qualified-citation]).

    E_FILE_NOT_FOUND when no compiled file matches the qualifier: item 1
    comes before item 3. Else E_PROVENANCE_MISMATCH.
    """
    if _file_compiled(cited_file, names):
        return "E_PROVENANCE_MISMATCH"
    return "E_FILE_NOT_FOUND"


def _written_targets(result: ValidationResult) -> list[list[str]]:
    """Each dangling edge's distinct written targets; a ValidationResult built by
    hand without them has the one target its dangling_edges entry names."""
    if len(result.dangling_edge_targets) == len(result.dangling_edges):
        return result.dangling_edge_targets
    return [[v] for _, v, _ in result.dangling_edges]


def _codes_of(targets: list[str], names: Collection[str]) -> list[tuple[str, str]]:
    """(code, first written target with that code): one finding per distinct code of
    one dangling edge, so no code hides another and the order of the copies does
    not matter (S22 [finding-units])."""
    seen: dict[str, str] = {}
    for v in targets:
        seen.setdefault(_target_not_found(v, names), v)
    return list(seen.items())


def _dangling_edge_findings(ws: _Workspace) -> list[tuple[str, str, str, str, int | None]]:
    """(source, relation, code, target, line) for each dangling edge and distinct
    code: one finding each (S22 [finding-units]), in check's text and --json alike. The
    source and target are in their written form, not bound.

    line is the first one, in edge_sites, of the finding: a copy of the edge,
    however its ends are written, with a target of that code. A declared source
    is in one file, so the lowest line is the first. For an edge with no
    edge_sites entry it is the refs site's (_refs_line), else None."""
    result, names = ws.result, ws.root_paths.values()
    owners = _name_owners(ws.ir)
    resolver = _unique_owners(owners)
    first: dict[tuple[tuple[str, str, str], str], int] = {}
    for u, v, rel, line in ws.written_edge_sites:
        key = (_bound_edge(owners, resolver, (u, v, rel)), _target_not_found(v, names))
        first[key] = min(line, first.get(key, line))
    findings = []
    for (u, w, rel), targets in zip(result.dangling_edges, _written_targets(result), strict=True):
        edge = _bound_edge(owners, resolver, (u, w, rel))
        for code, v in _codes_of(targets, names):
            at = first.get((edge, code))
            findings.append((u, rel, code, v, _refs_line(ws, u, rel, v) if at is None else at))
    return findings


def _digits_only(a: str, b: str) -> bool:
    """True when the names a and b differ, and only in their digits."""
    return a != b and re.sub(r"\d", "", a) == re.sub(r"\d", "", b)


def _edit_distance(a: str, b: str, limit: int) -> int:
    """The edits that turn a into b, or limit + 1 when there are more than limit.
    An insertion, a deletion, a replacement and a swap of two neighbours each count
    as one (the linter counts a swap as two, S5 [compiler-linter-split])."""
    # A shared start and end need no edit, so only what lies between is compared.
    start, end_a, end_b = 0, len(a), len(b)
    while start < end_a and start < end_b and a[start] == b[start]:
        start += 1
    while end_a > start and end_b > start and a[end_a - 1] == b[end_b - 1]:
        end_a, end_b = end_a - 1, end_b - 1
    a, b = a[start:end_a], b[start:end_b]
    over = limit + 1
    if abs(len(a) - len(b)) > limit:
        return over
    # Row i of the table holds only the cells with |i - j| <= limit: every other one
    # is over the limit, so long names cost no more than their length times it.
    older: dict[int, int] = {}
    previous = {j: j for j in range(min(len(b), limit) + 1)}
    for i, x in enumerate(a, 1):
        row = {0: i} if i <= limit else {}
        for j in range(max(1, i - limit), min(len(b), i + limit) + 1):
            y = b[j - 1]
            best = min(
                previous.get(j, over) + 1,
                row.get(j - 1, over) + 1,
                previous.get(j - 1, over) + (x != y),
            )
            if i > 1 and j > 1 and x == b[j - 2] and a[i - 2] == y:
                best = min(best, older.get(j - 2, over) + 1)
            row[j] = best
        if min(row.values(), default=over) > limit:  # a row's lowest value never falls
            return over
        older, previous = previous, row
    return min(previous.get(len(b), over), over)


class _NameIndex:
    """Names of one length, to pick those that can be within k edits of a written
    one without comparing each. Every character of such a name, but for at most k,
    is in the written name no more than k places away. A set of names is an int
    with one bit for each, so all are tested at once."""

    def __init__(self, names: list[str]) -> None:
        self.names = names
        self.at: list[dict[str, int]] = [{} for _ in names[0]]  # place → character → names
        for bit, name in enumerate(names):
            for place, char in zip(self.at, name, strict=True):
                place[char] = place.get(char, 0) | 1 << bit

    def near(self, written: str, k: int) -> Iterator[str]:
        every = (1 << len(self.names)) - 1
        more_than = [0] * (k + 1)  # more_than[n]: names with over n characters elsewhere
        for i, place in enumerate(self.at):
            here = 0
            for char in set(written[max(0, i - k) : i + k + 1]):
                here |= place.get(char, 0)
            elsewhere = every ^ here
            for n in range(k, 0, -1):
                more_than[n] |= more_than[n - 1] & elsewhere
            more_than[0] |= elsewhere
            if more_than[k] == every:
                return
        kept = every ^ more_than[k]
        while kept:
            lowest = kept & -kept
            yield self.names[lowest.bit_length() - 1]
            kept ^= lowest


def _nearest(
    indexes: Mapping[int, _NameIndex],
    declared: Mapping[str, list[tuple[str, str]]],
    written: str,
    k: int,
    floor: int,
    keeps: Callable[[str], bool],
) -> list[tuple[str, str, str]]:
    """The (name, name as compared, node) of the fewest edits from written, k at
    most, among the nodes that keeps accepts. No name is closer than floor edits,
    so two nodes found there end the search."""
    best = k
    closest: list[tuple[str, str, str]] = []
    for length in range(len(written) - k, len(written) + k + 1):
        if length not in indexes:
            continue
        for other in indexes[length].near(written, best):
            distance = _edit_distance(written, other, best)
            if distance > best:
                continue
            named = [(name, other, nid) for name, nid in declared[other] if keeps(nid)]
            if not named:
                continue
            if distance < best:
                best, closest = distance, []
            closest += named
            if best == floor and any(nid != closest[0][2] for _, _, nid in closest):
                return closest
    return closest


# A written target and, for an edge, its written source; None for an untyped citation.
_Cited = tuple[str, str | None]


def _suggestions(ws: _Workspace, cited: Iterable[_Cited]) -> dict[_Cited, str]:
    """Each cited target that names no node → the target that was probably meant,
    where one declared name is clearly the closest (FR4 [invisible-breakage]).
    check's text and its findings both take the hint from here."""
    # A target whose file is not compiled has no name to correct.
    wanted = [
        (target, source)
        for target, source in cited
        if _target_not_found(target, ws.root_paths.values()) != "E_FILE_NOT_FOUND"
    ]
    if not wanted:
        return {}
    owners = _name_owners(ws.ir)
    unique = _unique_owners(owners)
    attrs = getattr(ws.ir, "attrs", None) or {}
    # Name as compared → the (name, node) that are written so.
    declared: dict[str, list[tuple[str, str]]] = {}
    for name, nid in unique.items():
        if not isinstance(name, str):  # a --parser module's, which no target can spell
            continue
        declared.setdefault(name.removeprefix("@").casefold(), []).append((name, nid))
    by_length: dict[int, list[str]] = {}
    for folded in declared:
        by_length.setdefault(len(folded), []).append(folded)
    indexes = {length: _NameIndex(names) for length, names in by_length.items()}

    def in_file(nid: str, file_spec: str) -> bool:
        source = getattr(attrs.get(nid), "source_file", "")
        return bool(source) and _provenance_matches(file_spec, ws.root_paths.get(source, source))

    def meant_by(target: str) -> tuple[str, str] | None:
        """The (target to write, its node) for one written target."""
        file_spec, name = _split_named(owners, target)
        folded = name.removeprefix("@").casefold()
        limit = 0 if len(folded) < 4 else 1 if len(folded) < 9 else 2

        def keeps(nid: str) -> bool:  # with a file part, only what its file declares
            return file_spec is None or in_file(nid, file_spec)

        floor = 0 if folded in declared else 1
        closest = _nearest(indexes, declared, folded, min(limit, 1), floor, keeps)
        if not closest and limit > 1:  # the wider search costs far more
            closest = _nearest(indexes, declared, folded, limit, 2, keeps)
        if len({nid for _, _, nid in closest}) != 1:
            return None
        meant, other, nid = min(closest)
        if _digits_only(folded, other):
            return None
        return (meant if file_spec is None else f"{file_spec}#{meant}"), nid

    by_target = {target: meant_by(target) for target in dict.fromkeys(t for t, _ in wanted)}
    found = {}
    for target, source in wanted:
        hint = by_target[target]
        # A node that cites itself is a cycle, so no edge is told to cite its own node.
        if hint and (source is None or hint[1] != _bound_source(owners, unique, source)):
            found[(target, source)] = hint[0]
    return found


def _did_you_mean(cited: _Cited, suggestions: Mapping[_Cited, str]) -> str:
    """The end of check's text line for cited: the hint, or nothing."""
    if cited not in suggestions:
        return ""
    return f"; did you mean '{_one_line(suggestions[cited])}'?"


def _refs_line(ws: _Workspace, u: str, rel: str, v: str) -> int | None:
    """The line of the first site, in refs, of the typed citation of v with relation
    rel under u, all in written form; None when no site is known to be one.

    Each edge counted in typed_edges has a site; an F6 [cross-boundary-edge] edge has
    none. More sites than count means that some belong to another citation of v by u,
    untyped or with another relation. A site does not say which, so one is given then
    only if all are on one line."""
    count = ws.typed_edges[(u, v, rel)]
    sites = [site for site in ws.written_refs.get(v, []) if site[1] == u]
    if not count or not sites:
        return None
    if len(sites) > count and len({line for line, _ in sites}) > 1:
        return None
    return sites[0][0]


def _orphan_edge_messages(result: ValidationResult) -> list[str]:
    """The EC1 [root-level-citation] message for each orphan edge, by the form that wrote it."""
    cross = Counter(result.orphan_cross_edges)
    messages = []
    for e in result.orphan_edges:
        kind = "Cross-boundary edge" if cross[e] else "Typed edge"
        cross[e] -= 1
        messages.append(f"{kind} '{e[2]}' has no source node")
    return messages


def _orphan_targets(ws: _Workspace) -> list[str]:
    """Each orphan edge's target as edges shows it, which is what binding keeps,
    whether or not it binds: stripped, an alias as its canonical ID, a 'file.md#'
    qualifier dropped as binding drops it. ws.ir is already
    bound, and binding is a fixed point; the ValidationResult keeps the written form."""
    owners = _name_owners(ws.ir)
    resolver = _unique_owners(owners)
    return [_bound_endpoint(owners, resolver, v) for _, v, _ in ws.result.orphan_edges]


def _rel_text(rel: Any) -> str:
    """A relation as the text lines write it, f'{rel}' (a plugin's relation need not
    be a str), through _one_line."""
    return _one_line(f"{rel}")


# A file and a line, each None when it is not known.
_Place = tuple[str | None, int | None]
_NOWHERE: _Place = (None, None)


class _Places:
    """Where check's findings are written (S21 [diagnostic-reporting]). Each index
    is built once, so no finding scans all the edges or refs. A file or a line that
    is not certain is None."""

    def __init__(self, ws: _Workspace) -> None:
        self.ws = ws
        self.owners = _name_owners(ws.ir)
        self.resolver = _unique_owners(self.owners)
        self.declared = _declared_attrs(ws.ir)
        # (target, source), both as written, → the lines of its refs sites.
        self.cited: dict[tuple[str, str], list[int]] = {}
        for target, sites in ws.written_refs.items():
            for line, src in sites:
                self.cited.setdefault((target, src), []).append(line)
        # The files in the order check reads them.
        self.order = {path: i for i, path in enumerate(ws.root_paths)}
        # The '<file>:root' label of a source with no node → its file, under each
        # spelling the parser and binding give it; the plain one wins.
        self.root_files = {f"./{path}:root": path for path in ws.root_paths}
        for path in ws.root_paths:
            label = f"{path}:root"
            self.root_files[label] = self.root_files[label.strip()] = path
        # Each bound edge → its first line in edge_sites.
        self.site_lines: dict[tuple[str, str, str], int] = {}
        for u, v, rel, line in ws.written_edge_sites:
            edge = self._bound((u, v, rel))
            self.site_lines[edge] = min(line, self.site_lines.get(edge, line))
        # Each pair of bound ends → the relations of its causal edges.
        classes = getattr(ws.ir, "relation_classes", None) or {}
        self.causal: dict[tuple[str, str], list[str]] = {}
        for u, v, rel in ws.ir.edges:
            if not is_flow(classes, rel):
                self.causal.setdefault((u, v), []).append(rel)

    def _bound(self, edge: tuple[str, str, str]) -> tuple[str, str, str]:
        return _bound_edge(self.owners, self.resolver, edge)

    def _name(self, target: str) -> str:
        """The name a written target cites, without a file part."""
        return _split_named(self.owners, target)[1]

    def _source(self, source: str) -> str:
        return _bound_source(self.owners, self.resolver, source)

    def node(self, nid: str) -> _Place:
        """Where the node nid is declared."""
        attr = self.declared.get(nid)
        file = getattr(attr, "source_file", None)
        line = getattr(attr, "line", None)
        return f"{file}" if file else None, line if _is_line(line) else None

    def file(self, source: str) -> str | None:
        """The file that the citations of source are written in."""
        bound = self._source(source)
        if bound in self.ws.ir.nodes:
            return self.node(bound)[0]
        return self.root_files.get(source) or self.root_files.get(bound)

    def at(self, source: str, line: object) -> _Place:
        return self.file(source), line if isinstance(line, int) and _is_line(line) else None

    def edge(self, edge: tuple[str, str, str]) -> _Place:
        """Where the bound edge is first written, by edge_sites alone."""
        return self.at(edge[0], self.site_lines.get(edge))

    def cycle(self, cycle: list[tuple[str, str]]) -> list[_Place]:
        """Where each edge of a causal cycle is written, in its order. A containment
        edge is written nowhere itself: it takes the place of the child."""
        places = []
        for u, v in cycle:
            edges = [(u, v, rel) for rel in self.causal.get((u, v), [])]
            lines = [self.site_lines[e] for e in edges if e in self.site_lines]
            if lines:
                places.append(self.at(u, min(lines)))
            # Only a parser that records edge sites shows that no citation wrote it.
            elif self.site_lines and getattr(self.declared.get(v), "parent_id", None) == u:
                places.append(self.node(v))
            else:
                places.append((self.file(u), None))
        return places

    def ambiguous(self) -> dict[str, _Place]:
        """Each ambiguous alias → its first citation, by the order of the files and
        then the line: a citation in refs, or an edge of a declared source."""
        aliases = self.ws.result.ambiguous_targets
        sites: dict[str, list[tuple[str, int]]] = {alias: [] for alias in aliases}
        for (target, src), lines in self.cited.items():
            alias = self._name(target)
            if alias in sites:
                sites[alias] += [(src, line) for line in lines]
        sited: set[tuple[str, str]] = set()
        for u, v, _, line in self.ws.written_edge_sites:
            sited.add((u, v))
            alias = self._name(v)
            if alias in sites and self._source(u) in self.ws.ir.nodes:
                sites[alias].append((u, line))
        # An edge with no site may be the first citation.
        unknown = {
            self._name(v)
            for u, v, _ in self.ws.written_edges
            if (u, v) not in sited and self._source(u) in self.ws.ir.nodes
        }
        return {
            alias: _NOWHERE if alias in unknown else self._first(found)
            for alias, found in sites.items()
        }

    def _first(self, sites: list[tuple[str, int]]) -> _Place:
        """The first of the sites, or nowhere when that is not certain: a site has
        no usable line, or one of several files is not one check reads."""
        places = [self.at(src, line) for src, line in sites]
        if any(line is None for _, line in places) or (
            len(self.ws.files) > 1 and any(file not in self.order for file, _ in places)
        ):
            return _NOWHERE
        return min(
            places,
            key=lambda p: (self.order.get(p[0] or "", 0), p[1] or 0),
            default=_NOWHERE,
        )

    def provenance(self) -> list[_Place]:
        """Where each provenance mismatch is cited, in the order of the result."""
        refs = {
            f"{src}:{line}": (src, line)
            for (_, src), lines in self.cited.items()
            for line in lines
        }
        # The lines of edge_sites that hold no citation in refs: the F6
        # [cross-boundary-edge] lines, which a location 'edge:<source>' stands for.
        in_refs = {(t, src, line) for (t, src), lines in self.cited.items() for line in lines}
        blocks: dict[tuple[str, str, str], int] = {}
        for u, v, _, line in self.ws.written_edge_sites:
            file_spec, name = _split_named(self.owners, v)
            if file_spec and name in self.resolver and (v, u, line) not in in_refs:
                key = (self.resolver[name], file_spec, self._source(u))
                blocks[key] = min(line, blocks.get(key, line))
        places = []
        for nid, cited_file, _, location in self.ws.result.provenance_mismatches:
            if location in refs:
                places.append(self.at(*refs[location]))
            else:
                source = location.removeprefix("edge:")
                places.append(self.at(source, blocks.get((nid, cited_file, source))))
        return places


def _located(place: _Place) -> dict[str, Any]:
    return {"file": place[0], "line": place[1]}


def _check_findings(
    ws: _Workspace,
    cycles: list[list[tuple[str, str]]],
    orphans: list[str],
    unknown_qualifiers: list[Any],
    unknown_keys: list[Any],
    invalid_values: list[Any],
) -> list[dict[str, Any]]:
    """One finding per failure, each with one stable spec code.

    Order is fixed: one cycle per cyclic strongly connected component
    (sorted), isolated nodes (sorted), then the validation
    categories. Each has a 'file' and a 'line' (S21 [diagnostic-reporting]).
    """
    result = ws.result
    places = _Places(ws)
    findings = []
    for cycle in cycles:
        at = places.cycle(cycle)
        findings.append(
            _finding(
                code="E_CYCLE",
                category="cycles",
                message="Cycle: " + " -> ".join([u for u, _ in cycle] + [cycle[-1][1]]),
                cycle=[[u, v] for u, v in cycle],
                **_located(at[0]),
                locations=[list(p) for p in at],
            )
        )
    findings += [
        _finding(
            code="E_ORPHAN_NODE",
            category="orphans",
            message=f"Node '{nid}' has no incoming or outgoing edge",
            node=nid,
            **_located(places.node(nid)),
        )
        for nid in sorted(orphans)
    ]
    # An orphan edge's source shows stripped and its target as edges shows it, as
    # binding keeps them; the ValidationResult keeps the written form.
    findings += [
        _finding(
            code="E_ORPHAN_EDGE",
            category="orphan_edges",
            message=message,
            source=u.strip(),
            target=v,
            relation=rel,
            **_located(places.edge(_bound_edge(places.owners, places.resolver, (u, w, rel)))),
        )
        for (u, w, rel), v, message in zip(
            result.orphan_edges,
            _orphan_targets(ws),
            _orphan_edge_messages(result),
            strict=True,
        )
    ]
    dangling = _dangling_edge_findings(ws)
    untyped = sorted(result.untyped_dangling_cites.items()) if len(ws.files) > 1 else []
    suggestions = _suggestions(
        ws, [(v, u) for u, _, _, v, _ in dangling] + [(t, None) for t, _ in untyped]
    )
    findings += [
        _finding(
            code=code,
            category="dangling_edges",
            message=f"Edge target '{v}' not found",
            source=u,
            target=v,
            relation=rel,
            file=None if line is None else _site_file_text(u, ws.ir),
            line=line,
            **({"suggestion": suggestions[v, u]} if (v, u) in suggestions else {}),
        )
        for u, rel, code, v, line in dangling
    ]
    # Untyped citations only: a typed one is the dangling_edges finding above, or,
    # with no source node, the E_ORPHAN_EDGE one (S21 [diagnostic-reporting], EC1 [root-level-citation]).
    findings += [
        _finding(
            code=_target_not_found(t, ws.root_paths.values()),
            category="dangling_refs",
            message=f"Citation target '{t}' not found",
            target=t,
            sites=[[ln, s] for ln, s in sites],
            **_located(places.at(sites[0][1], sites[0][0])),
            **({"suggestion": suggestions[t, None]} if (t, None) in suggestions else {}),
        )
        for t, sites in untyped
    ]
    first_cited = places.ambiguous()
    findings += [
        _finding(
            code="E_AMBIGUOUS_TARGET",
            category="ambiguous_targets",
            message=f"Alias '{t}' is declared by {len(ids)} nodes: {', '.join(ids)}",
            target=t,
            candidates=ids,
            **_located(first_cited[t]),
            locations=[list(places.node(nid)) for nid in ids],
        )
        for t, ids in result.ambiguous_targets.items()
    ]
    findings += [
        _finding(
            code=_provenance_code(cf, ws.root_paths.values()),
            category="provenance_mismatches",
            message=f"'{nid}' cited in '{cf}' but defined in '{af}'",
            node=nid,
            cited_file=cf,
            actual_file=af,
            location=loc,
            **_located(at),
        )
        for (nid, cf, af, loc), at in zip(
            result.provenance_mismatches, places.provenance(), strict=True
        )
    ]
    findings += [
        _finding(
            code="E_UNKNOWN_QUALIFIER",
            category="unknown_qualifiers",
            message=w.message,
            file=w.file,
            line=w.line,
        )
        for w in unknown_qualifiers
    ]
    for code, category, warnings in (
        ("E_UNKNOWN_METADATA_KEY", "unknown_metadata_keys", unknown_keys),
        ("E_INVALID_METADATA_VALUE", "invalid_metadata_values", invalid_values),
    ):
        findings += [
            _finding(code=code, category=category, message=w.message, file=w.file, line=w.line)
            for w in warnings
        ]
    return findings


def _witness_text(witness: list[tuple[str, str]]) -> str:
    """A cycle witness as 'a -> b -> a', each name through _one_line."""
    return " -> ".join(_one_line(u) for u, _ in witness) + " -> " + _one_line(witness[0][0])


@dataclass
class _Checked:
    """What check found, and whether that fails it."""

    failed: bool
    cycles: list[list[tuple[str, str]]]  # causal cycles
    orphans: list[str]
    unknown_qualifiers: list[Any]
    flow_cycles: list[list[tuple[str, str]]]
    unknown_keys: list[Any]
    invalid_values: list[Any]


def _check_report(ws: _Workspace, checked: _Checked) -> dict[str, Any]:
    """The object of check --json. A --parser module's relation may be any hashable
    object: it is written with default=str."""
    cycles, orphans, result = checked.cycles, checked.orphans, ws.result
    unknown_qualifiers, flow_cycles = checked.unknown_qualifiers, checked.flow_cycles
    unknown_keys, invalid_values = checked.unknown_keys, checked.invalid_values
    return {
        "files": len(ws.files),
        "nodes": len(ws.ir.nodes),
        "edges": len(ws.dag.edges),
        # Information, never a finding: refs --json lists each site.
        "citations": _citation_counts(_citations(ws)),
        # Information, never a finding: a gap in the graph, not an error in it.
        "files_without_nodes": ws.files_without_nodes,
        "cycles": cycles[0] if cycles else None,
        # Flow cycles are information, never findings (S17 [causal-acyclicity]).
        "flow_cycles": [[[u, v] for u, v in w] for w in flow_cycles],
        "orphans": orphans,
        "dangling_refs": {
            t: [[ln, s] for ln, s in sites]
            for t, sites in result.dangling_cites.items()
        },
        "dangling_edges": [[u, v, r] for u, v, r in result.dangling_edges],
        "provenance_mismatches": [
            [nid, cf, af, loc]
            for nid, cf, af, loc in result.provenance_mismatches
        ],
        # The source stripped and the target as edges shows it, as binding
        # keeps them.
        "orphan_edges": [
            [u.strip(), v, r]
            for (u, _, r), v in zip(result.orphan_edges, _orphan_targets(ws), strict=True)
        ],
        "ambiguous_targets": result.ambiguous_targets,
        "unknown_qualifiers": [
            [w.file, w.line, w.message] for w in unknown_qualifiers
        ],
        "unknown_metadata_keys": [[w.file, w.line, w.message] for w in unknown_keys],
        "invalid_metadata_values": [
            [w.file, w.line, w.message] for w in invalid_values
        ],
        "findings": _check_findings(
            ws, cycles, orphans, unknown_qualifiers, unknown_keys, invalid_values
        ),
    }


# The files without nodes that check's text lists before it cuts the list.
_FILES_SHOWN = 10


def _print_cycles_verdict(cycles: list[list[tuple[str, str]]]) -> None:
    """check's 'Cycles:' line; several causal cycles follow it, one line each."""
    if not cycles:
        print("Cycles:        [PASS] 0")
    elif len(cycles) == 1:
        print(f"Cycles:        [FAIL] {cycles[0]}")
    else:
        print(f"Cycles:        [FAIL] {len(cycles)}")
        for witness in cycles:
            print(f"  {_witness_text(witness)}")


def _print_files_without_nodes(ws: _Workspace) -> None:
    """check's lines for the files of a folder that declare no node, at most
    _FILES_SHOWN of them; --json has all. A single document has its warning."""
    paths = ws.files_without_nodes
    if ws.files == [ws.target] or not paths:
        return
    print(f"Files without nodes: [INFO] {len(paths)}")
    for path in paths[:_FILES_SHOWN]:
        print(f"  {_one_line(path)}")
    if len(paths) > _FILES_SHOWN:
        print(f"  ... and {len(paths) - _FILES_SHOWN} more (--json lists all)")


def _print_check_text(ws: _Workspace, checked: _Checked) -> None:
    cycles, orphans, result = checked.cycles, checked.orphans, ws.result
    unknown_qualifiers, flow_cycles = checked.unknown_qualifiers, checked.flow_cycles
    unknown_keys, invalid_values = checked.unknown_keys, checked.invalid_values
    n_files = len(ws.files)
    label = f"Workspace Audit ({n_files} files, " if n_files > 1 else "Audit ("
    print(f"=== {label}{len(ws.ir.nodes)} nodes, {len(ws.dag.edges)} edges) ===")
    _print_cycles_verdict(cycles)
    if flow_cycles:
        print(f"Flow cycles:   [INFO] {len(flow_cycles)}")
        for witness in flow_cycles:
            print(f"  {_witness_text(witness)}")
    print(f"Orphans:       {'[PASS] 0' if not orphans else f'[FAIL] {len(orphans)}'}")
    # Every name on a finding line goes through _one_line, so each finding stays
    # one line.
    for nid in sorted(orphans):
        print(f"  {_one_line(nid)}")
    # Information, never a finding: a clean check says that citations resolve.
    counts = _citation_counts(_citations(ws))
    print(
        f"Citations:     [INFO] {counts['sites']} sites, {counts['resolved']} resolved "
        "(refs --json lists each)"
    )
    _print_files_without_nodes(ws)
    if result.orphan_edges:
        print(f"Orphan edges:  [FAIL] {len(result.orphan_edges)}")
        # The source stripped and the target as edges shows it, as binding keeps
        # them.
        for (u, _, rel), v, message in zip(
            result.orphan_edges,
            _orphan_targets(ws),
            _orphan_edge_messages(result),
            strict=True,
        ):
            print(
                f"  {_one_line(u.strip())} →({_rel_text(rel)})→ {_one_line(v)}: "
                f"{_one_line(message)}"
            )
    if result.ambiguous_targets:
        print(f"Ambiguous:     [FAIL] {len(result.ambiguous_targets)}")
        for tgt, ids in result.ambiguous_targets.items():
            print(f"  {_one_line(tgt)}: declared by {', '.join(map(_one_line, ids))}")
    if result.dangling_edges or n_files > 1:
        de = _dangling_edge_findings(ws)
        suggestions = _suggestions(ws, [(v, u) for u, _, _, v, _ in de])
        print(f"Dangling edges:{'[PASS] 0' if not de else f'[FAIL] {len(de)}'}")
        for u, rel, _, v, line in de:
            where = "" if line is None else f"  ({_src_loc(u, line, ws.ir)})"
            hint = _did_you_mean((v, u), suggestions)
            print(f"  {_one_line(u)} →({_rel_text(rel)})→ {_one_line(v)}{where}{hint}")
    if n_files > 1:
        # Untyped citations only, as check --json counts them: a typed one is a
        # dangling or orphan edge above (S21 [diagnostic-reporting]).
        dc = result.untyped_dangling_cites
        suggestions = _suggestions(ws, [(t, None) for t in dc])
        print(f"Dangling refs: {'[PASS] 0' if not dc else f'[FAIL] {len(dc)}'}")
        for tgt, sites in sorted(dc.items()):
            ln, src = sites[0]
            hint = _did_you_mean((tgt, None), suggestions)
            print(f"  {_one_line(tgt)}  ({_src_loc(src, ln, ws.ir)}){hint}")
    if result.provenance_mismatches:
        pm = result.provenance_mismatches
        print(f"Provenance:    [FAIL] {len(pm)}")
        for nid, cited_file, actual_file, loc in pm:
            print(
                f"  {_one_line(nid)}: cited in '{_one_line(cited_file)}' but defined in "
                f"'{_one_line(actual_file)}'  ({_one_line(loc)})"
            )
    if unknown_qualifiers:
        print(f"Qualifiers:    [FAIL] {len(unknown_qualifiers)}")
        for w in unknown_qualifiers:
            print(f"  {_one_line(w.file)}:{w.line} {w.message}")
    metadata_findings = unknown_keys + invalid_values
    if metadata_findings:
        print(f"Metadata:      [FAIL] {len(metadata_findings)}")
        for w in metadata_findings:
            print(f"  {_one_line(w.file)}:{w.line} {_one_line(w.message)}")


def _warn_if_no_nodes(ws: _Workspace) -> None:
    """A run with no nodes gives a gate nothing to check; say so on stderr. The exit
    code is the caller's."""
    if not ws.ir.nodes:
        print(
            "Warning: no nodes found. A node is a bold label with a colon, "
            "'**Type (Topic):**', with Type in the config 'types'. "
            "Run 'lint' to see near misses.",
            file=sys.stderr,
        )


def _check(args: argparse.Namespace, ws: _Workspace) -> _Checked:
    cycles = ws.dag.cyclic_components()
    flow_cycles = ws.dag.flow_cycles()  # information only: never sets the exit code
    orphans = ws.dag.orphans()
    unknown_qualifiers = _unknown_qualifiers(args, ws)
    unknown_keys, invalid_values = _strict_metadata_warnings(args, ws)
    result = ws.result

    failed = (
        bool(cycles)
        or bool(orphans)
        or bool(result.dangling_edges)
        or bool(result.orphan_edges)
        or bool(result.ambiguous_targets)
        or bool(result.provenance_mismatches)
        or (len(ws.files) > 1 and bool(result.untyped_dangling_cites))
        or bool(unknown_qualifiers)
        or bool(unknown_keys)
        or bool(invalid_values)
    )
    return _Checked(
        failed,
        cycles,
        orphans,
        unknown_qualifiers,
        flow_cycles,
        unknown_keys,
        invalid_values,
    )


def _cmd_check(args: argparse.Namespace, ws: _Workspace) -> int:
    checked = _check(args, ws)

    if args.format == "sarif":
        _print_sarif(
            _check_findings(
                ws,
                checked.cycles,
                checked.orphans,
                checked.unknown_qualifiers,
                checked.unknown_keys,
                checked.invalid_values,
            )
        )
    elif args.json_out or args.format == "json":
        import json as _json

        print(_json.dumps(_check_report(ws, checked), default=str))
    else:
        _print_check_text(ws, checked)
    _warn_if_no_nodes(ws)
    return 1 if checked.failed else 0


def _cmd_cycles(args: argparse.Namespace, ws: _Workspace) -> int:
    # Shows the same cycles as check: one per E_CYCLE finding (_cmd_check).
    # The exit code follows the causal subgraph; flow cycles are listed, allowed.
    cycles = ws.dag.cyclic_components()
    if not cycles:
        print("DAG: yes (0 cycles)")
    elif len(cycles) == 1:
        print(f"DAG: NO — {cycles[0]}")
    else:
        print(f"DAG: NO — {len(cycles)} cycles")
        for witness in cycles:
            print(f"  {_witness_text(witness)}")
    flow_cycles = ws.dag.flow_cycles()
    if flow_cycles:
        print(f"Flow cycles (allowed): {len(flow_cycles)}")
        for witness in flow_cycles:
            print(f"  {_witness_text(witness)}")
    _warn_if_no_nodes(ws)
    return 1 if cycles else 0


def _cmd_chain(args: argparse.Namespace, ws: _Workspace) -> int:
    path = ws.dag.longest_path()
    print(f"Longest path ({len(path)} nodes):")
    # Each name (a node may be a '<file>:root' pseudo-node), type and topic goes through
    # _one_line, so an entry stays one line; a plugin's type or topic need not be a str.
    for i, nid in enumerate(path, 1):
        a = ws.dag.nodes[nid]
        print(f"  {i}. {_one_line(nid)} [{_one_line(f'{a.type}')}] — {_one_line(f'{a.topic}')}")
    return 0


def _cmd_edges(args: argparse.Namespace, ws: _Workspace) -> int:
    print(f"{'Source':<35} {'Relation':<16} Target")
    print("-" * 75)
    # The source may be a '<file>:root' pseudo-node; its name is escaped, as
    # are the relation and the target, so each row stays one line.
    for u, v, rel in ws.dag.edges:
        print(f"{_one_line(u):<35} --({_rel_text(rel)})--> {_one_line(v)}")
    return 0


def _site_file(src: str, ir: GraphIR) -> str | None:
    """The file a citation site is written in: its source node's, or the file of
    a '<file>:root' source; None when the parser records no file."""
    attr = ir.attrs.get(src)
    if attr is not None:
        return getattr(attr, "source_file", "") or None
    if src.endswith(":root"):
        return src[: -len(":root")]
    return None


def _site_file_text(src: str, ir: GraphIR) -> str | None:
    """_site_file as a str: a plugin's source_file may be a Path."""
    file = _site_file(src, ir)
    return None if file is None else f"{file}"


def _declared_at(attr: Any) -> dict[str, Any] | None:
    """Where a resolved node is declared: file, line, type and topic; None when the
    parser records no attr for it."""
    if attr is None:
        return None
    return {
        "file": getattr(attr, "source_file", "") or None,
        "line": getattr(attr, "line", None),
        "type": getattr(attr, "type", None),
        "topic": getattr(attr, "topic", None),
    }


def _citations(ws: _Workspace) -> list[dict[str, Any]]:
    """One entry per citation site (the refs index, typed and untyped citations):
    its file and line, its source, its target as written, the declared node it
    resolves to (resolve_target's rule: None when the target is unknown, an
    ambiguous alias, or file-qualified with the wrong file) and that node's
    declaration. Ordered by file, line, source and target."""
    resolve = target_resolver(ws.ir, root_paths=ws.root_paths)
    out: list[dict[str, Any]] = []
    for target, sites in ws.written_refs.items():
        resolved = resolve(target)
        attr = ws.ir.attrs.get(resolved) if resolved is not None else None
        for line, src in sites:
            out.append(
                {
                    "file": _site_file(src, ws.ir),
                    "line": line,
                    "source": src,
                    "target": target,
                    "resolved": resolved,
                    "declared": _declared_at(attr),
                }
            )
    # Without './', which a root label adds to a path that starts with '@' (after
    # any whitespace), so one file's sites sort together.
    out.sort(
        key=lambda c: (str(c["file"] or "").removeprefix("./"), c["line"], c["source"], c["target"])
    )
    return out


def _citation_counts(citations: list[dict[str, Any]]) -> dict[str, int]:
    """{sites, resolved}: how many citation sites, and how many resolve."""
    resolved = sum(1 for c in citations if c["resolved"] is not None)
    return {"sites": len(citations), "resolved": resolved}


def _refs_report(ws: _Workspace) -> dict[str, Any]:
    """The object of refs --json."""
    citations = _citations(ws)
    return {**_citation_counts(citations), "citations": citations}


def _cmd_refs(args: argparse.Namespace, ws: _Workspace) -> int:
    if args.json_out:
        import json as _json

        print(_json.dumps(_refs_report(ws)))
        return 0
    # The target and the citing source are escaped, so each row stays one line.
    # A row whose key names no declared node keeps its written form, marked
    # '[unresolved]'; a row of a declared node ends in '[N unresolved]' when N of
    # its sites do not resolve (the sites refs --json gives resolved null).
    bind = ref_binder(ws.ir)
    bad: dict[str, int] = {}
    for c in _citations(ws):
        if c["resolved"] is None:
            key = bind(c["target"])
            bad[key] = bad.get(key, 0) + 1
    for target, sites in sorted(ws.ir.refs.items()):
        if target not in ws.ir.nodes:
            mark = "  [unresolved]"
        else:
            mark = f"  [{bad[target]} unresolved]" if bad.get(target) else ""
        print(f"{_one_line(target)}  ({len(sites)} citations){mark}")
        for line, src in sites[:3]:
            print(f"    line {line}  ← {_one_line(src)}")
        if len(sites) > 3:
            print(f"    … {len(sites) - 3} more")
    return 0


def _hit_line(hit: SearchHit) -> str:
    """ID, aliases, file:line and lead sentence on one line; a part with no value is
    left out."""
    where = hit.file
    if where is not None and hit.line is not None:
        where = f"{where}:{hit.line}"
    aliases = f"[{', '.join(hit.aliases)}]" if hit.aliases else None
    lead = hit.lead_sentence
    if lead is not None and lead.endswith((" .", " ?", " !")):  # a removed citation's space
        lead = lead[:-2] + lead[-1]
    parts = (hit.id, aliases, where, lead)
    return "  ".join(_one_line(part) for part in parts if part is not None)


def _search(args: argparse.Namespace, ws: _Workspace) -> tuple[int, list[SearchHit]]:
    return search_nodes(
        ws.ir,
        args.query,
        node_type=args.node_type,
        limit=args.limit,
        root_paths=ws.root_paths,
    )


def _search_report(args: argparse.Namespace, ws: _Workspace) -> dict[str, Any]:
    """The object of search --json."""
    total, hits = _search(args, ws)
    return {"query": args.query, "total": total, "hits": [asdict(hit) for hit in hits]}


def _cmd_search(args: argparse.Namespace, ws: _Workspace) -> int:
    if args.json_out:
        import json as _json

        print(_json.dumps(_search_report(args, ws)))
        return 0
    _, hits = _search(args, ws)
    if not hits:
        print("No match.")
    else:
        for hit in hits:
            print(_hit_line(hit))
    return 0


# --- ANCESTORS & DESCENDANTS WITH ALIAS RESOLUTION (S3 [alias-resolution], EC5 [alias-citation]) ---


def _query_node(args: argparse.Namespace, ws: _Workspace) -> str:
    """The declared node the argument names, through the workspace resolver."""
    canonical_id = resolve_target(ws.ir, args.node_id, root_paths=ws.root_paths)
    if canonical_id is None:
        message = f"Error: node '{args.node_id}' not found in graph"
        # The hint: the name with its '@', before the whole or after the file part.
        file_spec, name = _split_target(args.node_id)
        hints = [f"@{args.node_id.strip()}"]
        if file_spec is not None:
            hints.append(f"{file_spec}#@{name}")
        for hint in hints:
            if resolve_target(ws.ir, hint, root_paths=ws.root_paths) is not None:
                message += f"; did you mean '{hint}'?"
                break
        sys.exit(_one_line(message))
    return canonical_id


def _relation_filter(args: argparse.Namespace, ws: _Workspace) -> set[str] | None:
    """The --relation names, or None without the option; a name no edge has is an error."""
    if args.relation is None:
        return None
    present = ws.dag.relation_names()
    for name in args.relation:
        if name not in present:
            known = ", ".join(sorted(present)) or "none"
            sys.exit(
                _one_line(
                    f"Error: no edge has the relation '{name}' (relations in the graph: {known})"
                )
            )
    return set(args.relation)


def _node_record(node_id: str, attr: Any) -> dict[str, Any]:
    """A node as JSON output names it: ID, type, topic, file and line, each None when
    the parser records none, as for a node that is not declared."""
    line = getattr(attr, "line", None)
    return {
        "id": node_id,
        "type": _field_text(getattr(attr, "type", None)),
        "topic": _field_text(getattr(attr, "topic", None)),
        "file": _field_text(getattr(attr, "source_file", None)),
        "line": line if _is_line(line) else None,
    }


def _reached_records(ir: GraphIR, reached: list[Reached]) -> list[dict[str, Any]]:
    """One JSON entry per reached node: _node_record, its distance and its edge."""
    declared = _declared_attrs(ir)
    records = []
    for found in reached:
        source, target, relation = found.via
        records.append(
            {
                **_node_record(found.node_id, declared.get(found.node_id)),
                "distance": found.distance,
                "via": {"source": source, "target": target, "relation": f"{relation}"},
            }
        )
    return records


def _reach(
    args: argparse.Namespace, ws: _Workspace, node_id: str
) -> tuple[set[str] | None, list[Reached]]:
    """The --relation filter, and the nodes that Graph.reach() finds from node_id."""
    relations = _relation_filter(args, ws)
    upstream = args.command == "ancestors"
    reached = ws.dag.reach(node_id, upstream=upstream, depth=args.depth, relations=relations)
    return relations, reached


def _related_report(args: argparse.Namespace, ws: _Workspace) -> dict[str, Any]:
    """The object of ancestors --json and descendants --json."""
    node_id = _query_node(args, ws)
    relations, reached = _reach(args, ws, node_id)
    return {
        "node": node_id,
        "direction": args.command,
        "depth": args.depth,
        "relations": None if relations is None else sorted(relations),
        "total": len(reached),
        "nodes": _reached_records(ws.ir, reached),
    }


def _cmd_related(args: argparse.Namespace, ws: _Workspace) -> int:
    """ancestors and descendants. Without an option the list is Graph.ancestors() or
    descendants(), which hold the start node when it lies on a cycle; with one, it is
    Graph.reach(), which does not."""
    if args.json_out:
        import json as _json

        print(_json.dumps(_related_report(args, ws)))
        return 0
    node_id = _query_node(args, ws)
    if args.depth is None and args.relation is None:
        upstream = args.command == "ancestors"
        ids = ws.dag.ancestors(node_id) if upstream else ws.dag.descendants(node_id)
    else:
        ids = {found.node_id for found in _reach(args, ws, node_id)[1]}
    label = args.command.capitalize()
    print(f"{label} of {_one_line(args.node_id)}: {sorted(ids) or 'none'}")
    return 0


# --- SHOW ---


def _node_text(args: argparse.Namespace, ws: _Workspace, nid: str, file: str) -> Any:
    """The text of the node nid, which *file* declares, as {start, end, text}
    ranges; None with a --parser module, which records none."""
    if args.parser != _DEFAULT_PARSER:
        return None
    texts = dict(zip(ws.root_paths, ws.texts, strict=True))  # both in file order
    return [
        {"start": start, "end": end, "text": lines}
        for start, end, lines in node_lines(texts[file], ws.config)[nid]
    ]


def _show_report(args: argparse.Namespace, ws: _Workspace) -> dict[str, Any]:
    """The object of show --json. A value that a --parser module does not record
    is None."""
    nid = _query_node(args, ws)
    declared = _declared_attrs(ws.ir)
    attr = declared.get(nid)
    record = _node_record(nid, attr)
    metadata = getattr(attr, "metadata", None)
    children = getattr(attr, "children_ids", None)
    node = {
        "id": nid,
        "type": record["type"],
        "topic": record["topic"],
        "qualifier": _field_text(getattr(attr, "qualifier", None)),
        "aliases": None if attr is None else _alias_list(getattr(attr, "aliases", None)),
        "metadata": {f"{key}": f"{value}" for key, value in metadata.items()}
        if isinstance(metadata, Mapping)
        else None,
        "file": record["file"],
        "line": record["line"],
    }
    places = _Places(ws)

    def edges(end: int) -> list[dict[str, Any]]:
        """The edges that have the node at *end* (0 source, 1 target), by the
        other node's ID, then relation."""
        found: list[dict[str, Any]] = []
        for edge in ws.ir.edges:
            if edge[end] != nid:
                continue
            other = edge[1 - end]
            file, line = places.edge(edge)
            found.append(
                {
                    "relation": f"{edge[2]}",
                    "node": _node_record(other, declared.get(other)),
                    "file": None if line is None else file,
                    "line": line,
                }
            )
        found.sort(key=lambda e: (e["node"]["id"], e["relation"]))
        return found

    return {
        "node": node,
        "text": _node_text(args, ws, nid, record["file"]),
        # Only a collection: a str would give its letters.
        "children": _alias_list(children)
        if isinstance(children, (list, tuple, AbstractSet))
        else [],
        "edges_in": edges(1),
        "edges_out": edges(0),
        "cited_by": [c for c in _citations(ws) if c["resolved"] == nid],
    }


def _where(file: object, line: object) -> str:
    """'file:line', or what is known of it."""
    if file is None:
        return "" if line is None else f"line {line}"
    name = _one_line(f"{file}")
    return name if line is None else f"{name}:{line}"


def _show_text(report: dict[str, Any]) -> list[str]:
    """The lines of show: one per fact and per source line; a section with nothing
    in it is left out."""
    node = report["node"]
    facts = [
        ("id", node["id"]),
        ("type", node["type"]),
        ("topic", node["topic"]),
        ("qualifier", node["qualifier"]),
        ("aliases", ", ".join(node["aliases"] or ())),
        *((f"metadata {key}", value) for key, value in (node["metadata"] or {}).items()),
        ("declared", _where(node["file"], node["line"])),
    ]
    out = [_one_line(f"{name}: {value}") for name, value in facts if value]
    text = report["text"]
    if text is None:
        out.append("text: none, this --parser records no text")
    else:
        out.append("text:")
        width = len(str(text[-1]["end"]))
        for span in text:
            for line, source in enumerate(span["text"].split("\n"), span["start"]):
                out.append(f"  {line:>{width}}  {_one_line(source)}".rstrip(" "))

    def section(title: str, rows: list[str]) -> None:
        if rows:
            out.append(f"{title}:")
            out.extend(f"  {row}".rstrip() for row in rows)

    def edge(source: str, entry: dict[str, Any], target: str) -> str:
        arrow = f"--({_rel_text(entry['relation'])})-->"
        where = _where(entry["file"], entry["line"])
        return f"{_one_line(source)} {arrow} {_one_line(target)}  {where}"

    section("children", [_one_line(child) for child in report["children"]])
    nid = node["id"]
    section("edges in", [edge(e["node"]["id"], e, nid) for e in report["edges_in"]])
    section("edges out", [edge(nid, e, e["node"]["id"]) for e in report["edges_out"]])
    section(
        "cited by",
        [
            f"{_where(c['file'], c['line'])}  "
            f"{_one_line(c['source'])} cites {_one_line(c['target'])}"
            for c in report["cited_by"]
        ],
    )
    return out


def _cmd_show(args: argparse.Namespace, ws: _Workspace) -> int:
    report = _show_report(args, ws)
    if args.json_out:
        import json as _json

        # str: a plugin's source_file may be a Path.
        print(_json.dumps(report, default=str))
    else:
        print("\n".join(_show_text(report)))
    return 0


def _export_output(args: argparse.Namespace, ws: _Workspace) -> str:
    """What export writes, or its error line."""
    from prosedag.formatters import _exception_text, get_formatter, is_builtin_formatter
    from prosedag.formatters.mermaid import MermaidLabelError

    # Every 'Export error:' line is one line, the --format value included;
    # get_formatter writes its messages, an exception's text through
    # _exception_text, the helper the 'failed:' line uses.
    try:
        formatter = get_formatter(args.format)
    except ValueError as e:  # includes FormatterError: a broken plugin
        sys.exit(f"Export error: {_one_line(str(e))}")
    if is_builtin_formatter(formatter):
        # A built-in's other exceptions are an internal bug; a label with no
        # str() is the IR's error, its message on one line.
        try:
            output = formatter(ws.ir)
        except MermaidLabelError as e:
            sys.exit(f"Export error: {_one_line(str(e))}")
        return output
    # Any exception from a plugin formatter is its error, its line one line. Its
    # output is turned into text here, so a str() that raises is that error too;
    # str.__str__ keeps a str subclass from a __str__ as print writes it, without
    # calling __str__ again. The exception text is str(e), never format(e, "");
    # when str(e) raises, the line ends at the type name.
    try:
        output = str.__str__(str(formatter(ws.ir)))
    except Exception as e:
        sys.exit(
            "Export error: "
            + _one_line(f"formatter '{args.format}' failed: " + _exception_text(e))
        )
    return output


def _cmd_export(args: argparse.Namespace, ws: _Workspace) -> int:
    print(_export_output(args, ws))
    return 0


def _cmd_export_markdown(args: argparse.Namespace) -> int:
    """export --format markdown: each document without its proseDAG syntax.

    It needs the source text, so the default parser, and it reads and writes bytes,
    so line endings stay. Every input is read, parsed and checked before any byte
    is written.
    """
    _require_default_parser(args, "export --format markdown")
    if args.out_dir == "":  # not the current folder
        _usage_error("--out-dir needs a folder name")
    config = load_config(args.config)
    _warn_unused_config(args)
    target = Path(args.document)
    try:
        found = _stat_found(target)
    except OSError as e:
        sys.exit(f"Error: path cannot be read: '{_one_line(str(target))}': {e.strerror or e}")
    if found is None:
        sys.exit(f"Error: path does not exist: '{_one_line(str(target))}'")
    folder = stat.S_ISDIR(found.st_mode)
    if folder and args.out_dir is None:
        _usage_error("export --format markdown of a folder needs --out-dir DIR")
    try:
        files = _discover_files(target) if folder else [target]
    except OSError as e:
        sys.exit(_read_error(e.filename, e))
    if not files:
        sys.exit(f"No .md files found under '{_one_line(str(target))}'")

    outputs: list[Path] = []
    if args.out_dir is not None:
        names = [f.relative_to(target) if folder else Path(f.name) for f in files]
        outputs = _output_paths(Path(args.out_dir), names, files, target if folder else None)

    cleaned: list[bytes] = []
    graphs: list[GraphIR] = []
    for path in files:
        name = str(path) if folder else args.document
        try:
            text = Path(name).read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError) as e:
            sys.exit(_read_error(name, e))
        source = _as_parsed(text)
        graphs.append(_parse_text(source, name, config))
        cleaned.append(_clean_text(text, config, args.headers or "keep", name).encode("utf-8"))
    merge(graphs)  # an ID that two files declare is the error every command gives

    if args.out_dir is None:
        _write_bytes(cleaned[0])
        return 0
    for out, data in zip(outputs, cleaned, strict=True):
        try:
            out.parent.mkdir(parents=True, exist_ok=True)
            with out.open("xb") as f:  # never over a file that is there
                f.write(data)
        except OSError as e:
            sys.exit(f"Error: cannot write '{_one_line(str(out))}': {e.strerror or e}")
    return 0


def _usage_error(message: str) -> None:
    print(f"prosedag: error: {message}", file=sys.stderr)
    sys.exit(2)


def _as_parsed(text: str) -> str:
    """*text*, decoded from a document's bytes, as _read_document gives it."""
    return text.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")


def _clean_text(text: str, config: Any, headers: str, name: str) -> str:
    """*text* without its proseDAG syntax; an error line when it cannot be removed."""
    try:
        return apply_spans(text, clean_spans(text, config, headers, name))
    except CleanError as e:
        sys.exit(_one_line(f"Export error: {name}: {e}"))


def _output_paths(
    out_dir: Path, names: list[Path], inputs: list[Path], folder: Path | None
) -> list[Path]:
    """The file to write for each input, else an error line before anything is
    written: no input is written over, nothing is written inside the input
    folder, and no file that is there is replaced."""
    outputs = [out_dir / name for name in names]
    sources = {f.resolve() for f in inputs}
    for out in outputs:
        real = out.resolve()
        shown = _one_line(str(out))
        if real in sources:
            sys.exit(f"Error: output '{shown}' is one of the inputs")
        if folder is not None and real.is_relative_to(folder.resolve()):
            sys.exit(f"Error: output '{shown}' is inside the input folder")
        if os.path.lexists(out):
            sys.exit(f"Error: output '{shown}' exists already")
        blocked = next(
            (p for p in out.parents if os.path.lexists(p) and not p.is_dir()), None
        )
        if blocked is not None:
            sys.exit(f"Error: '{_one_line(str(blocked))}' is not a folder")
    return outputs


def _write_bytes(data: bytes) -> None:
    """*data* on stdout as it is, with no newline translation."""
    sys.stdout.flush()
    buffer = getattr(sys.stdout, "buffer", None)
    if buffer is None:  # a text stream with no bytes under it
        sys.stdout.write(data.decode("utf-8"))
    else:
        buffer.write(data)
        buffer.flush()


# --- DIFF ---

# Stands where argparse expects the document; no command line can hold a NUL.
_NO_DOCUMENT = "\0"


def _diff_argv(argv: list[str]) -> list[str]:
    """argv, with a placeholder document before 'diff' or 'mcp' when that is its
    first argument that is no option: 'diff OLD NEW' and 'mcp ROOT' have no
    document."""
    i = 0
    while i < len(argv) and argv[i].startswith("-"):
        # --config and --parser, abbreviated too, take the next argument.
        takes = len(argv[i]) > 2 and any(f.startswith(argv[i]) for f in ("--config", "--parser"))
        i += 2 if takes else 1
    if argv[i : i + 1] not in (["diff"], ["mcp"]):
        return argv
    return [*argv[:i], _NO_DOCUMENT, *argv[i:]]


def _compile_version(
    args: argparse.Namespace, name: str, path: str, loaded: tuple[Any, Any]
) -> _Workspace:
    """_compile for one side of diff; an error names the side."""
    side = f"{name} ('{_one_line(path)}')"
    try:
        ws = _compile(
            argparse.Namespace(**{**vars(args), "document": path}), loaded, with_blocks=True
        )
    except SystemExit as e:
        if not isinstance(e.code, str):
            raise
        sys.exit(f"{side}: {e.code}")
    except ValueError as e:
        line = _error_line(e)
        if line is not None:
            sys.exit(f"{side}: {line}")
        raise
    if not ws.ir.nodes:
        print(f"Warning: {side}: no nodes found.", file=sys.stderr)
    return ws


def _diff_json(
    args: argparse.Namespace, diff: GraphDiff, outside: list[OutsideText] | None
) -> dict[str, Any]:
    def old(nid: str) -> dict[str, Any]:
        return _node_record(nid, diff.old_attrs.get(nid))

    def new(nid: str) -> dict[str, Any]:
        return _node_record(nid, diff.new_attrs.get(nid))

    def citers(nid: str) -> list[dict[str, Any]]:
        return [
            {
                **(old(c.source) if c.status == "old" else new(c.source)),
                "status": c.status,
                "still_cites": c.still_cited,
                "cites_not_found": c.cites_not_found,
            }
            for c in diff.citers.get(nid, [])
        ]

    def edge(source: str, target: str, relation: str) -> dict[str, str]:
        return {"source": source, "target": target, "relation": f"{relation}"}

    def found(target: str) -> bool:  # whether NEW declares it
        return target in diff.new_attrs

    dependents = []
    for entry in diff.dependents:
        node = old if entry.old_graph else new
        dependents.append(
            {
                "node": entry.node_id,
                "graph": "old" if entry.old_graph else "new",
                "direct": [{**node(u), "relations": rels} for u, rels in entry.direct],
                "indirect": [
                    {**node(u), "distance": steps, "via": edge(*via)}
                    for u, steps, via in entry.indirect
                ],
            }
        )
    return {
        "old": args.old,
        "new": args.new,
        "changed": bool(diff),
        "nodes_removed": [{**old(n), "cited_by": citers(n)} for n in diff.removed],
        "nodes_added": [new(n) for n in diff.added],
        "nodes_renamed": [
            {"old": old(o), "new": new(n), "matched_by": how, "cited_by": citers(o)}
            for o, n, how in diff.renamed
        ],
        "nodes_changed": [
            {
                **new(c.new_id),
                "changes": [
                    {"field": f} if f == "text" else {"field": f, "old": a, "new": b}
                    for f, a, b in c.fields
                ],
            }
            for c in diff.changed
        ],
        "edges_added": [{**edge(*e), "target_found": found(e[1])} for e in diff.edges_added],
        "edges_removed": [edge(*e) for e in diff.edges_removed],
        "edges_relation_changed": [
            {
                "source": u,
                "target": v,
                "old_relation": a,
                "new_relation": b,
                "target_found": found(v),
            }
            for u, v, a, b in diff.edges_relation_changed
        ],
        "dependents": dependents,
        "dependents_over_flow": [
            {**(old(n) if in_old else new(n)), "graph": "old" if in_old else "new"}
            for n, in_old in diff.dependents_over_flow
        ],
        "new_cycles": diff.new_cycles,
        "detached": [new(n) for n in diff.detached],
        "text_changed_edges_not": [new(n) for n in diff.text_only],
        "text_not_compared": {
            "count": len(diff.text_not_compared),
            "nodes": diff.text_not_compared,
        },
        "text_outside_nodes": None if outside is None else [asdict(e) for e in outside],
    }


def _diff_node(node: dict[str, Any]) -> str:
    """A _node_record in text: its ID, then file and line when known."""
    text = _one_line(node["id"])
    if node["file"] is not None:
        line = "" if node["line"] is None else f":{node['line']}"
        text += f"  ({_one_line(node['file'])}{line})"
    return text


def _diff_value(value: Any) -> str:
    if value is None:
        return "none"
    if isinstance(value, list):
        return _one_line(f"[{', '.join(f'{v}' for v in value)}]")
    return _one_line(f'"{value}"')


def _diff_cited(entry: dict[str, Any]) -> list[str]:
    """Under a removed or renamed node, who cites it."""
    lines = ["    cited by:"] if entry["cited_by"] else []
    for c in entry["cited_by"]:
        if c["still_cites"]:
            state = f"still cites {', '.join(c['still_cites'])}, not found in NEW"
        elif c["cites_not_found"]:
            state = "cites something else that is not found in NEW"
        else:
            state = "all its citations are found in NEW"
        if c["status"] == "old":
            gone = "its file is not in NEW" if c["type"] is None else "removed too"
            state = f"only in OLD ({gone})"
        elif c["status"] == "new":
            state = f"only in NEW, {state}"
        lines.append(f"      {_diff_node(c)}: {_one_line(state)}")
    return lines


def _diff_change(change: dict[str, Any]) -> list[str]:
    """One changed field; metadata is one line for each changed key."""
    field = change["field"]
    if field == "text":
        return ["    text: changed"]
    before, after = change["old"], change["new"]
    if field != "metadata":
        return [f"    {field}: {_diff_value(before)} -> {_diff_value(after)}"]
    lines = []
    for key in sorted({*before, *after}, key=str):
        was, now = before.get(key), after.get(key)
        if was is None or now is None or f"{was}".split() != f"{now}".split():
            lines.append(
                f"    metadata {_one_line(f'{key}')}: {_diff_value(was)} -> {_diff_value(now)}"
            )
    return lines


def _diff_dependents(entries: list[dict[str, Any]]) -> list[str]:
    if not entries:
        return []
    lines = ["Nodes with a path to a removed or changed node (flow edges not followed):"]
    for entry in entries:
        where = "removed, paths in OLD" if entry["graph"] == "old" else "changed, paths in NEW"
        lines.append(f"  to {_one_line(entry['node'])} ({where}):")
        lines += [
            f"    direct: {_diff_node(n)} [{_one_line(', '.join(n['relations']))}]"
            for n in entry["direct"]
        ]
        lines += [
            f"    indirect, {n['distance']} steps: {_diff_node(n)}" for n in entry["indirect"]
        ]
    return lines


# The most characters of a source line that the text report of diff shows.
_SHOWN_TEXT = 72


def _diff_text(report: dict[str, Any]) -> list[str]:
    """The text report of _diff_json's object, a section for each non-empty list."""
    skipped = report["text_not_compared"]["count"]
    note = (
        [f"Text not compared for {skipped} node(s): no two digests of one version."]
        if skipped
        else []
    )
    if report["text_outside_nodes"] is None:
        note.append("Text outside every node not compared: the --parser records none.")
    if not report["changed"] and not report["text_outside_nodes"]:
        return ["No changes.", *note]
    lines: list[str] = []

    def section(title: str, key: str, rows: Callable[[Any], list[str]]) -> None:
        if report[key]:
            lines.append(f"{title} ({len(report[key])}):")
            for entry in report[key]:
                lines.extend(rows(entry))

    def node(entry: dict[str, Any]) -> list[str]:
        return [f"  {_diff_node(entry)}"]

    def renamed(pair: dict[str, Any]) -> list[str]:
        how = "same name" if pair["matched_by"] == "name" else "same type, parent and edges"
        head = f"  {_one_line(pair['old']['id'])} -> {_diff_node(pair['new'])}: {how}"
        return [head, *_diff_cited(pair)]

    def unfound(e: dict[str, Any]) -> str:
        return "" if e.get("target_found", True) else ", target not found"

    def edge(e: dict[str, Any]) -> list[str]:
        return [_one_line(f"  {e['source']} -> {e['target']} ({e['relation']}){unfound(e)}")]

    def relabelled(e: dict[str, Any]) -> list[str]:
        relations = f"{e['old_relation']} -> {e['new_relation']}"
        return [_one_line(f"  {e['source']} -> {e['target']}: {relations}{unfound(e)}")]

    section("Nodes removed", "nodes_removed", lambda n: node(n) + _diff_cited(n))
    section("Nodes added", "nodes_added", node)
    section("Nodes renamed", "nodes_renamed", renamed)
    section(
        "Nodes changed",
        "nodes_changed",
        lambda n: node(n) + [row for change in n["changes"] for row in _diff_change(change)],
    )
    section("Edges added", "edges_added", edge)
    section("Edges removed", "edges_removed", edge)
    section("Edges with a new relation", "edges_relation_changed", relabelled)
    lines += _diff_dependents(report["dependents"])
    section(
        "Nodes that lead to a removed or changed node only over a flow edge",
        "dependents_over_flow",
        lambda n: [f"  {_diff_node(n)}, path in {n['graph'].upper()}"],
    )
    section(
        "New cycles",
        "new_cycles",
        lambda cycle: ["  " + _one_line(" -> ".join([u for u, _ in cycle] + [cycle[0][0]]))],
    )
    section("Nodes that have no edge now and had one", "detached", node)
    section("Text changed, edges not", "text_changed_edges_not", node)

    def outside(entry: dict[str, Any]) -> list[str]:
        text = entry["text"]
        if len(text) > _SHOWN_TEXT:
            text = f"{text[: _SHOWN_TEXT - 3]}..."
        return [_one_line(f"  {entry['file']}:{entry['line']}  {text}")]

    section("Text outside every node that is not in OLD", "text_outside_nodes", outside)
    return lines + note


def _cmd_diff(args: argparse.Namespace) -> int:
    loaded = _load_parser(args), _parser_config(args)
    found = [os.path.exists(p) for p in (args.old, args.new)]
    folders = [os.path.isdir(p) for p in (args.old, args.new)]
    if all(found) and folders[0] != folders[1]:
        sys.exit("Error: diff compares two files or two directories, not one of each")
    _warn_unused_config(
        args,
        [
            (f"{name} ('{_one_line(path)}')", path)
            for name, path in (("OLD", args.old), ("NEW", args.new))
        ],
    )
    old = _compile_version(args, "OLD", args.old, loaded)
    new = _compile_version(args, "NEW", args.new, loaded)
    old_files, new_files = old.root_paths, new.root_paths
    if not folders[0]:  # two files are the same document, whatever their names
        old_files = {args.old: Path(args.new).name}
        new_files = {args.new: Path(args.new).name}
    diff = compare(old.ir, new.ir, old_files=old_files, new_files=new_files)
    outside = None
    if args.parser == _DEFAULT_PARSER:
        outside = text_outside_nodes(
            (block for blocks in old.blocks for block in blocks),
            # both in file order
            zip(new.root_paths, new.blocks, strict=True),
        )
    report = _diff_json(args, diff, outside)
    if args.json_out:
        import json as _json

        print(_json.dumps(report, default=_json_default))
    else:
        print("\n".join(_diff_text(report)))
    return 0


# --- MCP ---

_MCP_NEEDS = (
    "Error: the mcp command needs the installed package, Python 3.11 or later and the "
    'mcp extra: pip install "prosedag[mcp] @ git+https://github.com/prosedag/prosedag"'
)


def _has_mcp_sdk() -> bool:
    """True on Python 3.11 or later with version 2 of the MCP SDK, which has
    mcp_types."""
    if sys.version_info < (3, 11):
        return False
    try:
        import mcp_types  # noqa: F401
        from mcp.server import Server  # noqa: F401
    except ImportError:
        return False
    return True


def _cmd_mcp(args: argparse.Namespace) -> int:
    if not _has_mcp_sdk():
        sys.exit(_MCP_NEEDS)
    from prosedag.mcp_server import serve

    return serve(args.root, args.config)


# Graph commands, keyed by subparser name. `lint` does not compile the graph,
# `diff` compiles two, and `mcp` serves them.
_GRAPH_COMMANDS: dict[str, Callable[[argparse.Namespace, _Workspace], int]] = {
    "check": _cmd_check,
    "cycles": _cmd_cycles,
    "chain": _cmd_chain,
    "edges": _cmd_edges,
    "refs": _cmd_refs,
    "search": _cmd_search,
    "show": _cmd_show,
    "ancestors": _cmd_related,
    "descendants": _cmd_related,
    "export": _cmd_export,
}


# ---------------------------------------------------------------------------
# CLI Entry Point
# ---------------------------------------------------------------------------


def _is_known_error_handler(name: str) -> bool:
    """True when codecs knows the error handler *name*. A name it rejects with a
    LookupError or a ValueError (a lone surrogate raises UnicodeEncodeError, a NUL
    ValueError) is not known: it counts as none named."""
    try:
        codecs.lookup_error(name)
    except (LookupError, ValueError):
        return False
    return True


def _is_error(e: ValueError, cls: type[ValueError], module: str) -> bool:
    """True when *e* is a *cls*, or a copy of it that the installed package's
    *module* defines. A --parser module that delegates to the installed package
    raises that copy, which is not the standalone script's own class; matching
    the module too keeps a plugin's own class of the same name propagating, as
    its other exceptions do."""
    return isinstance(e, cls) or any(
        (c.__module__, c.__name__) == (module, cls.__name__) for c in type(e).__mro__
    )


def _error_line(e: ValueError) -> str | None:
    """The line that ends a run on *e*; None for an error that is not one of these."""
    parser = "prosedag.parsers.markdown_parser"
    if _is_error(e, ConfigError, parser) or _is_error(e, NestingLimitError, parser):
        # One line, whatever the file name holds; the error keeps the raw name.
        return f"Error: {_one_line(str(e))}"
    if _is_error(e, DuplicateNodeError, "prosedag.ir"):
        return str(e)
    return None


def _fatal_finding(e: ValueError) -> dict[str, Any] | None:
    """The finding of an error that stops the compilation and has a code of its own,
    for check's SARIF output; None for any other error."""
    if _is_error(e, DuplicateNodeError, "prosedag.ir"):
        # The place to fix is the second declaration; the first is related to it.
        second = getattr(e, "second", None)
        first = getattr(e, "first", None)
        return _finding(
            code="E_DUPLICATE_NODE_ID",
            category="fatal",
            message=str(e).removeprefix("E_DUPLICATE_NODE_ID: "),
            file=getattr(second, "source_file", None),
            line=getattr(second, "line", None),
            locations=[[first.source_file, first.line]] if first else [],
        )
    if _is_error(e, NestingLimitError, "prosedag.parsers.markdown_parser"):
        return _finding(
            code="E_NESTING_LIMIT",
            category="fatal",
            message=str(e),
            file=getattr(e, "file", None),
            line=getattr(e, "line", None),
        )
    return None


def _compile_for(args: argparse.Namespace) -> _Workspace:
    """_compile(); under check's SARIF output a fatal finding is also written, so that
    a tool that reads the file shows it. The error then ends the run as usual."""
    try:
        return _compile(args)
    except ValueError as e:
        if args.command == "check" and args.format == "sarif":
            finding = _fatal_finding(e)
            if finding:
                _print_sarif([finding])
        raise


def main() -> None:
    # An explicit --config that is missing or invalid is a usage error, never
    # a silent fallback to the defaults. A duplicate canonical ID, in one
    # file or across files, is fatal.
    # A character stdout cannot encode, such as the surrogate
    # a file name that is not UTF-8 decodes to, is a backslash escape, as on stderr, in
    # every locale. Output only: LintWarning.file and --json keep the raw name.
    # A handler other than 'strict' that PYTHONIOENCODING
    # names is kept; the variable, not the stream's handler, which a C locale sets too.
    # Under -E or -I it names none.
    # A handler Python does not know counts as none
    # named, so no LookupError reaches the user; the restore still gives it back.
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    errors = getattr(sys.stdout, "errors", None)
    named = "" if sys.flags.ignore_environment else os.environ.get("PYTHONIOENCODING", "")
    handler = named.partition(":")[2]
    if handler not in ("", "strict") and _is_known_error_handler(handler):
        reconfigure = None
    if reconfigure is not None:
        reconfigure(errors="backslashreplace")
    _warned_config_lines.clear()  # each run writes its own config warnings
    try:
        _main()
    except ValueError as e:
        line = _error_line(e)
        if line is not None:
            sys.exit(line)
        raise
    except BrokenPipeError as e:
        # The reader of stdout is gone. With buffered output the shutdown flush
        # reports this (exit 120); with unbuffered output (PYTHONUNBUFFERED, -u) a
        # print raises it here first. Both end the same way: one line, exit 120,
        # no traceback. stdout points at the null device, so no later flush
        # reports it again.
        with contextlib.suppress(OSError, ValueError, AttributeError):
            null = os.open(os.devnull, os.O_WRONLY)
            os.dup2(null, sys.stdout.fileno())
            os.close(null)
        print(f"BrokenPipeError: {_one_line(str(e))}", file=sys.stderr)
        sys.exit(120)
    finally:
        # An in-process caller gets back the handler main() found, however it ends.
        # reconfigure() flushes first: a closed pipe is left to the shutdown flush to
        # report, as before, not a traceback from here. A stdout a plugin closed
        # raises ValueError there; the run's own error or exit stands, not that.
        if reconfigure is not None:
            with contextlib.suppress(OSError, ValueError):
                reconfigure(errors=errors)


def _no_document_args(
    parser: argparse.ArgumentParser, args: argparse.Namespace
) -> None:
    """diff and mcp, which take no document: a usage error for one, and --config and
    --parser written after the command."""
    if args.command == "diff":
        if args.document != _NO_DOCUMENT:
            parser.error("diff takes no document before it: diff OLD NEW")
        if args.diff_config is not None:
            args.config = args.diff_config
        if args.diff_parser is not None:
            args.parser = args.diff_parser
        return
    if args.document != _NO_DOCUMENT:
        parser.error("mcp takes no document before it: mcp ROOT")
    if args.parser != _DEFAULT_PARSER:
        parser.error("mcp takes no --parser")
    if args.mcp_config is not None:
        args.config = args.mcp_config


def _main() -> None:
    if "--schema" in sys.argv:
        _print_schema()
        sys.exit(0)

    parser = _build_parser()
    args = parser.parse_args(_diff_argv(sys.argv[1:]))
    if args.command == "check" and args.json_out and args.format not in (None, "json"):
        parser.error(f"--json cannot be used with --format {args.format}")
    if args.command in ("diff", "mcp"):
        _no_document_args(parser, args)
    # Checked here, before parser dispatch, so that neither --parser nor a
    # command that never loads the config can bypass it.
    if args.config is not None:
        _explicit_config_path(args.config)
    markdown = args.command == "export" and args.format == "markdown"
    if args.command == "export" and not markdown:
        for flag, value in (("--headers", args.headers), ("--out-dir", args.out_dir)):
            if value is not None:
                _usage_error(f"{flag} needs --format markdown")
    if markdown and args.headers not in (None, "keep", "drop"):
        _usage_error(f"--headers is keep or drop, not '{_one_line(args.headers)}'")
    if args.command == "lint":
        code = _cmd_lint(args)
    elif args.command == "diff":
        code = _cmd_diff(args)
    elif args.command == "mcp":
        code = _cmd_mcp(args)
    elif markdown:
        code = _cmd_export_markdown(args)
    else:
        if args.command == "check":
            strict = ["--strict-qualifiers"] * args.strict_qualifiers
            strict += ["--strict-metadata"] * args.strict_metadata
            if strict:
                drop = "drop the flags, " if len(strict) > 1 else "drop the flag, "
                _require_default_parser(args, " ".join(["check", *strict]), drop)
        code = _GRAPH_COMMANDS[args.command](args, _compile_for(args))
    if code:
        sys.exit(code)


if __name__ == "__main__":
    main()
