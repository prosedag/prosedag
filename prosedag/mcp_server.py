"""`prosedag mcp ROOT`: the graph queries as Model Context Protocol tools over stdio.

A thin adapter over prosedag.cli.query: each tool calls the function that the
command writes its --json output from. This module adds what a server needs:
arguments checked against a schema, reading only inside ROOT, a size limit on each
answer, and an error that ends a call, not the server.

It needs Python 3.11 and the 'mcp' extra, so only the mcp command imports it, and
the standalone script does not hold it.
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import io
import json
import os
import re
import stat
import sys
import threading
import traceback
from collections import deque
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TextIO

import anyio
import mcp_types as types
from mcp.server import Server
from mcp.server.stdio import stdio_server

from prosedag.cli import query
from prosedag.cli._manifest import VERSION
from prosedag.linter import _one_line
from prosedag.parsers import markdown_parser
from prosedag.search import query_words

# The most characters of an answer's text, errors included.
MAX_ANSWER_CHARS = 50_000
# The most bytes of documents that one call reads.
MAX_DOCUMENT_BYTES = 20_000_000
# The most bytes of a graph_config.json that is found in the root.
MAX_CONFIG_BYTES = 1_000_000
_MAX_NOTED_FILES = 10
_MAX_LINKS = 40  # followed for one name, as Linux counts them
_MAX_NAME_BYTES = 4096

# Each part of a name is opened from a descriptor of the folder before it, following
# no link. Where the OS cannot (Windows), the parts are looked at by their paths.
_BY_DESCRIPTOR = (
    {os.open, os.stat, os.readlink} <= os.supports_dir_fd
    and os.scandir in os.supports_fd
    and hasattr(os, "O_NOFOLLOW")
)
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_DIRECTORY = getattr(os, "O_DIRECTORY", 0)
# A folder on the way needs no permission to be listed, only to be searched.
_ON_THE_WAY_FLAGS = getattr(os, "O_PATH", os.O_RDONLY) | _DIRECTORY | _NOFOLLOW
_FOLDER_FLAGS = os.O_RDONLY | _DIRECTORY | _NOFOLLOW
# O_NONBLOCK: a file that was swapped for a FIFO does not block the open.
_FILE_FLAGS = (
    os.O_RDONLY
    | _NOFOLLOW
    | getattr(os, "O_NONBLOCK", 0)
    | getattr(os, "O_BINARY", 0)
)
_MOUNT_POINT = 0xA0000003  # a Windows junction: a link that lstat does not call one


class _CallError(Exception):
    """A call that fails; its text is the tool error."""


# ---------------------------------------------------------------------------
# The root
# ---------------------------------------------------------------------------


class _OutsideError(Exception):
    """A name that leads outside the root. Nothing outside was looked at."""


@dataclass
class _Found:
    """What a name leads to inside the root."""

    info: os.stat_result  # of fd when there is one
    parts: tuple[str, ...]  # the way from the root, with no link in it
    fd: int | None = None


def _split(name: str) -> tuple[str, bool, list[str]]:
    """(drive, is it absolute, its parts without '' and '.')."""
    drive, rest = os.path.splitdrive(name)
    if os.altsep:
        rest = rest.replace(os.altsep, os.sep)
    parts = [part for part in rest.split(os.sep) if part not in ("", ".")]
    return drive, bool(drive) or rest.startswith(os.sep), parts


def _is_link(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or (
        getattr(info, "st_reparse_tag", 0) == _MOUNT_POINT
    )


class _Way:
    """The folders of one walk, each below the one before, the first below the root."""

    def __init__(self, root: _Root) -> None:
        self.root = root
        self.folders: list[tuple[str, int | None]] = []  # (name, descriptor)

    def at(self, part: str) -> tuple[str, int | None]:
        """(path, dir_fd) of part in the last folder."""
        if self.root.fd is None:
            return os.path.join(self.root.path, *self.names(), part), None
        return part, self.folders[-1][1] if self.folders else self.root.fd

    def names(self) -> list[str]:
        return [name for name, _ in self.folders]

    def enter(self, part: str) -> None:
        inner = None
        if self.root.fd is not None:
            path, dir_fd = self.at(part)
            inner = os.open(path, _ON_THE_WAY_FLAGS, dir_fd=dir_fd)
        self.folders.append((part, inner))

    def leave(self) -> None:
        inner = self.folders.pop()[1]
        if inner is not None:
            os.close(inner)

    def close(self) -> None:
        while self.folders:
            self.leave()

    def go(self, todo: deque[str], follow: bool) -> tuple[str, os.stat_result]:
        """(name, lstat) of what the parts of todo lead to, the last folder holding it.
        A link's parts are walked from the folder that holds it."""
        links = 0
        while todo:
            part = todo.popleft()
            if part == "..":
                if not self.folders:
                    raise _OutsideError
                self.leave()
                continue
            path, dir_fd = self.at(part)
            info = os.stat(path, dir_fd=dir_fd, follow_symlinks=False)
            if _is_link(info):
                links += 1
                if not follow or links > _MAX_LINKS:
                    raise OSError(errno.ELOOP, os.strerror(errno.ELOOP))
                target = os.readlink(path, dir_fd=dir_fd)
                absolute, parts = self.root.parts_of(target)
                if absolute:
                    self.close()
                todo.extendleft(reversed(parts))
            elif not todo:
                return part, info
            elif stat.S_ISDIR(info.st_mode):
                self.enter(part)
            else:
                raise OSError(errno.ENOTDIR, os.strerror(errno.ENOTDIR))
        path, dir_fd = self.at(".")  # the name ends at a folder that was walked into
        return ".", os.stat(path, dir_fd=dir_fd, follow_symlinks=False)


class _Root:
    """The folder a server reads, and the config of --config. Made before the server
    changes into the folder, so both are read from where the user started it.

    walk() is the only way from a name to a file or a folder: it goes from the root
    part by part and follows each link itself, so it never asks the OS about a path
    outside the root, and no answer can depend on what is there."""

    def __init__(self, root: str, config: str | None) -> None:
        self.path = os.path.realpath(root)
        # An absolute name is inside when its text begins with one of these: the real
        # path, the root as given, and that without '..' if it is still the same folder.
        spellings = [self.path, os.path.join(os.getcwd(), root)]
        if os.path.realpath(os.path.abspath(root)) == self.path:
            spellings.append(os.path.abspath(root))
        self.prefixes = []
        for spelling in spellings:
            drive, _, parts = _split(spelling)
            self.prefixes.append((drive, parts))
        # Joined, not normalised: 'link/..' stays the file the user named.
        self.config = None if config is None else os.path.join(os.getcwd(), config)
        self.fd: int | None = None
        if _BY_DESCRIPTOR:
            self.fd = os.open(self.path, _ON_THE_WAY_FLAGS)

    def parts_of(self, name: str) -> tuple[bool, list[str]]:
        """(is name absolute, the parts to walk). An absolute name is walked from the
        root, and is _OutsideError when its text does not begin with the root's."""
        drive, absolute, parts = _split(name)
        if not absolute:
            # On Windows 'C:x' would leave the folder it is joined to.
            if any(os.path.splitdrive(part)[0] for part in parts):
                raise _OutsideError
            return False, parts
        for prefix_drive, prefix in self.prefixes:
            if drive == prefix_drive and parts[: len(prefix)] == prefix:
                return True, parts[len(prefix) :]
        raise _OutsideError

    @contextlib.contextmanager
    def walk(
        self, name: str, *, open_it: bool = True, follow: bool = True
    ) -> Iterator[_Found]:
        """What name, from the root, leads to. With open_it a regular file or a folder
        is open at fd, and info is of that descriptor, so what was checked is what is
        read; without it, and for any other kind of file, fd is None. Every descriptor
        is closed on the way out. _OutsideError for a way out of the root, else OSError, or
        ValueError for a name the OS cannot take."""
        if len(os.fsencode(name)) >= _MAX_NAME_BYTES:
            raise OSError(errno.ENAMETOOLONG, os.strerror(errno.ENAMETOOLONG))
        todo = deque(self.parts_of(name)[1])
        way = _Way(self)
        fd: int | None = None
        try:
            part, info = way.go(todo, follow)
            path, dir_fd = way.at(part)
            is_folder = stat.S_ISDIR(info.st_mode)
            # A folder is not opened by its path: Windows cannot.
            opens = stat.S_ISREG(info.st_mode) or (is_folder and self.fd is not None)
            if open_it and opens:
                flags = _FOLDER_FLAGS if is_folder else _FILE_FLAGS
                fd = os.open(path, flags, dir_fd=dir_fd)
                info = os.fstat(fd)
            parts = (*way.names(), *(() if part == "." else (part,)))
            if self.fd is None:
                self.confirm(parts, info)
            yield _Found(info, parts, fd)
        finally:
            if fd is not None:
                os.close(fd)
            way.close()

    def confirm(self, parts: tuple[str, ...], info: os.stat_result) -> None:
        """Without descriptors: every part is looked at again after the open, and
        OSError unless none is a link and the last one is what info says."""
        path = self.path
        now = os.lstat(path)
        for part in parts:
            path = os.path.join(path, part)
            now = os.lstat(path)
            if _is_link(now):
                break
        if _is_link(now) or not os.path.samestat(now, info):
            raise OSError(0, "changed while it was opened")

    def name_of(self, given: str) -> str:
        """The document argument as the command is given it: as written, or from the
        root when it is absolute or goes through '..'."""
        if "\0" in given:
            raise _CallError(f"Error: path does not exist: '{_one_line(given)}'")
        try:
            with self.walk(given, open_it=False) as found:
                resolved = found.parts
        except _OutsideError:
            raise _refusal(given) from None
        except (OSError, ValueError):
            return given  # _compile writes the line for it
        absolute, parts = self.parts_of(given)
        if ".." not in parts:
            if not absolute:
                return given
            resolved = tuple(parts)
        return "/".join(resolved) or "."

    def load_config(self) -> Any:
        """The config of one call, read again each time: --config, else the
        graph_config.json in the root, else the packaged one."""
        if self.config is not None:
            return markdown_parser.load_config(self.config)
        name = "graph_config.json"
        warning = None
        try:
            with self.walk(name) as found:
                if found.fd is not None and stat.S_ISREG(found.info.st_mode):
                    with open(found.fd, "rb", closefd=False) as file:
                        data = file.read(MAX_CONFIG_BYTES + 1)
                    if len(data) <= MAX_CONFIG_BYTES:
                        return markdown_parser._load_config_file(
                            Path(name), lambda: _lines(data.decode("utf-8"))
                        )
                    warning = (
                        f"{name}: config file is larger than {MAX_CONFIG_BYTES} "
                        f"bytes: '{name}'"
                    )
        except _OutsideError:
            warning = (
                f"{name} leads outside the root and is not read; "
                "the packaged config is used"
            )
        except markdown_parser.ConfigError as e:
            warning = f"{name}: {e}"
        except OSError as e:
            if e.errno not in markdown_parser._MISSING_PATH_ERRNOS:
                warning = (
                    f"{name}: config file cannot be read: '{name}': {e.strerror or e}"
                )
        if warning:
            print(f"Warning: {warning}", file=sys.stderr)
        packaged = Path(markdown_parser.__file__).with_name(name)
        return markdown_parser.load_config(str(packaged))


def _lines(text: str) -> str:
    """text with its line endings as Path.read_text() gives them."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _refusal(name: str) -> _CallError:
    return _CallError(
        f"Error: '{_one_line(name)}' leads outside the root; "
        "a tool reads only inside it"
    )


class _InsideRoot(query._Documents):
    """What one call looks at, finds and reads: only inside the root, all through
    _Root.walk, and up to MAX_DOCUMENT_BYTES."""

    def __init__(self, root: _Root) -> None:
        self.root = root
        self.bytes_left = MAX_DOCUMENT_BYTES
        self.left_out: list[str] = []  # found files that lead outside the root

    def stat(self, target: Path) -> os.stat_result | None:
        try:
            with self.root.walk(str(target), open_it=False) as found:
                return found.info
        except _OutsideError:
            raise _refusal(str(target)) from None
        except ValueError:
            return None
        except OSError as e:
            if e.errno in markdown_parser._MISSING_PATH_ERRNOS:
                return None
            raise

    def look(self, path: Path) -> os.stat_result | None:
        try:
            return super().look(path)
        except _CallError:  # it leads outside the root
            return None

    def discover(self, root: Path) -> list[Path]:
        """As query._discover_files, folder by folder from the walk. A file that
        leads outside the root is left out, whether its target is there or not."""
        try:
            with self.root.walk(str(root), open_it=False) as top:
                base = top.parts
        except _OutsideError:
            raise _refusal(str(root)) from None
        except OSError as e:  # the line names the folder asked for
            e.filename = str(root)
            raise
        found: list[Path] = []
        pending: list[tuple[str, ...]] = [()]  # folders below root, the next last
        while pending:
            below = pending.pop()
            try:
                folders, names = self._entries("/".join(base + below) or ".")
            except _OutsideError:
                raise _refusal(str(root)) from None
            except OSError as e:
                e.filename = str(Path(root, *below))
                raise
            found += [Path(root, *below, n) for n in names if n.endswith(".md")]
            pending += [
                (*below, name)
                for name in sorted(folders, reverse=True)
                if name not in query._EXCLUDE_DIRS
            ]
        found.sort()
        inside = [path for path in found if self._is_document(path)]
        if self.left_out and not inside:  # 'No .md files found' would hide why
            raise _CallError(
                f"Error: every .md file under '{_one_line(str(root))}' leads outside "
                "the root; a tool reads only inside it"
            )
        return inside

    def _entries(self, name: str) -> tuple[list[str], list[str]]:
        """(the folders, everything else) in the folder name, a link among the second.
        No link is followed to the folder: its way was found without one."""
        folders: list[str] = []
        names: list[str] = []
        with self.root.walk(name, follow=False) as folder:
            if not stat.S_ISDIR(folder.info.st_mode):
                raise OSError(errno.ENOTDIR, os.strerror(errno.ENOTDIR))
            where: int | str = os.path.join(self.root.path, *folder.parts)
            if folder.fd is not None:
                where = folder.fd
            with os.scandir(where) as entries:
                for entry in entries:
                    try:
                        is_folder = entry.is_dir(follow_symlinks=False)
                    except OSError:
                        is_folder = False
                    if is_folder:  # not when it is a junction; a folder that has no
                        with contextlib.suppress(OSError):  # stat fails when listed
                            is_folder = not _is_link(entry.stat(follow_symlinks=False))
                    (folders if is_folder else names).append(entry.name)
            if folder.fd is None:
                self.root.confirm(folder.parts, folder.info)
        return folders, names

    def _is_document(self, path: Path) -> bool:
        try:
            with self.root.walk(str(path), open_it=False) as found:
                mode = found.info.st_mode
        except _OutsideError:
            self.left_out.append(str(path))
            return False
        except (OSError, ValueError):  # missing or unreadable: the read says so
            return True
        if stat.S_ISDIR(mode):  # a link to a folder is no file, as for the CLI
            return False
        if not stat.S_ISREG(mode):
            raise OSError(0, "not a regular file", str(path))
        return True

    def read(self, path: str) -> str:
        try:
            with self.root.walk(path) as found:
                if found.fd is None or not stat.S_ISREG(found.info.st_mode):
                    raise OSError(0, "not a regular file")
                with open(found.fd, "rb", closefd=False) as file:
                    data = file.read(self.bytes_left + 1)
        except _OutsideError:
            raise OSError(0, "leads outside the root") from None
        if len(data) > self.bytes_left:
            raise _CallError(
                f"Error: more than {MAX_DOCUMENT_BYTES} bytes of documents in one call; "
                "ask for a smaller 'document'"
            )
        self.bytes_left -= len(data)
        return query._as_parsed(data.decode("utf-8"))


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class _Param:
    name: str
    kind: str  # a key of _KINDS
    description: str
    default: Any = None
    required: bool = False


# kind -> (JSON schema, the test of a value, what the error says it must be)
_KINDS: dict[str, tuple[dict[str, Any], Callable[[Any], bool], str]] = {
    "string": ({"type": "string"}, lambda v: isinstance(v, str), "a string"),
    "boolean": ({"type": "boolean"}, lambda v: isinstance(v, bool), "true or false"),
    "count": (
        {"type": "integer", "minimum": 1},
        # In JSON Schema 1.0 is an integer; a bool is none here.
        lambda v: (type(v) is int or (type(v) is float and v.is_integer())) and v >= 1,
        "a whole number above 0",
    ),
    "strings": (
        {"type": "array", "items": {"type": "string"}, "minItems": 1},
        lambda v: isinstance(v, list) and bool(v) and all(isinstance(i, str) for i in v),
        "a list of one or more strings",
    ),
    "format": (
        {"type": "string", "enum": ["json", "mermaid"]},
        lambda v: v in ("json", "mermaid"),
        "json or mermaid",
    ),
}

_DOCUMENT = _Param(
    "document",
    "string",
    "The Markdown file, or the folder of them, to read: a path from the server's root "
    "folder. '.', the default, is every .md file under the root.",
    ".",
)
_NODE_ID = _Param(
    "node_id",
    "string",
    "The node to start from: its ID such as '@claim:latency', one of its aliases, or "
    "'file.md#@id'. search finds the ID of a node.",
    required=True,
)
_DEPTH = _Param(
    "depth", "count", "Follow at most this many edges from the node. Default: no limit."
)
_RELATION = _Param(
    "relation",
    "strings",
    "Follow only edges with one of these relations, such as ['supports']. Default: "
    "every edge.",
)

_Run = Callable[[argparse.Namespace, query._Workspace], tuple[Any, dict[str, Any]]]


@dataclass(frozen=True)
class _Tool:
    name: str
    description: str
    params: tuple[_Param, ...]
    run: _Run  # the result, and the other keys of the answer that are always there
    hint: str  # how to ask for less, after an answer that was cut
    # From the result, what the error says in place of the hint when the answer does
    # not fit with its lists empty; None when the hint is true there too.
    too_long: Callable[[Any], str] | None = None

    def definition(self) -> Any:
        properties = {}
        for param in self.params:
            schema = {**_KINDS[param.kind][0], "description": param.description}
            if param.default is not None:
                schema["default"] = param.default
            properties[param.name] = schema
        return types.Tool(
            name=self.name,
            description=self.description,
            input_schema={
                "type": "object",
                "properties": properties,
                "required": [p.name for p in self.params if p.required],
                "additionalProperties": False,
            },
            annotations=types.ToolAnnotations(read_only_hint=True),
        )

    def arguments(self, given: Mapping[str, Any]) -> dict[str, Any]:
        """Each parameter's value, or _CallError naming the argument that is wrong."""
        known = [p.name for p in self.params]
        for name in given:
            if name not in known:
                raise _CallError(
                    f"Error: unknown argument '{_one_line(name)}' "
                    f"({self.name} takes: {', '.join(known)})"
                )
        values = {}
        for param in self.params:
            if param.name not in given:
                if param.required:
                    raise _CallError(f"Error: missing argument '{param.name}'")
                values[param.name] = param.default
                continue
            value = given[param.name]
            _, valid, must_be = _KINDS[param.kind]
            if not valid(value):
                raise _CallError(f"Error: argument '{param.name}' must be {must_be}")
            values[param.name] = int(value) if param.kind == "count" else value
        if "query" in values and not query_words(values["query"]):
            raise _CallError("Error: argument 'query': the query has no letter or digit")
        return values


def _run_check(args: argparse.Namespace, ws: query._Workspace) -> tuple[Any, dict]:
    checked = query._check(args, ws)
    report = query._check_report(ws, checked)
    query._warn_if_no_nodes(ws)
    return report, {"passed": not checked.failed}


def _run_export(args: argparse.Namespace, ws: query._Workspace) -> tuple[Any, dict]:
    output = query._export_output(args, ws)
    return (json.loads(output) if args.format == "json" else output), {}


# For the answers that cannot be asked for in parts.
_NARROWER = (
    "One file cannot be asked for in parts; search, ancestors and descendants answer "
    "narrower questions."
)


def _related_tool(name: str, description: str) -> _Tool:
    return _Tool(
        name,
        description,
        (_DOCUMENT, _NODE_ID, _DEPTH, _RELATION),
        lambda args, ws: (query._related_report(args, ws), {}),
        "Ask for less with 'depth' or 'relation'. A smaller 'document' gives only the "
        "paths that it holds.",
    )


def _node_too_long(result: Any) -> str:
    """For show, whose node has fields that are never cut. It gives the place itself:
    search would have to fit the same topic in its answer."""
    node = result["node"]
    return (
        "The node's own fields, such as its topic or aliases, are too long for an "
        f"answer. It is declared in '{_one_line(node['file'])}', line {node['line']}."
    )


_TOOLS = {
    tool.name: tool
    for tool in (
        _Tool(
            "check",
            "Check that the graph of the documents is sound: cycles, nodes with no "
            "edge, and citations that resolve to no node or to the wrong one. 'passed' "
            "is false when something fails; 'findings' says what, and where to fix it.",
            (
                _DOCUMENT,
                _Param(
                    "strict_qualifiers",
                    "boolean",
                    "Also fail on a node whose qualifier the config does not list for "
                    "its type.",
                    False,
                ),
                _Param(
                    "strict_metadata",
                    "boolean",
                    "Also fail on a node whose metadata breaks the config's metadata "
                    "schema.",
                    False,
                ),
            ),
            _run_check,
            "A smaller 'document' gives less, but a file checked alone reports its "
            "targets in other files as missing. " + _NARROWER,
        ),
        _Tool(
            "search",
            "Find nodes by words in their ID, aliases, topic and first sentence, best "
            "match first. Gives each node's ID, type, file and line.",
            (
                _DOCUMENT,
                _Param(
                    "query",
                    "string",
                    "The words to look for, or an exact ID or alias. A node needs one "
                    "of the words.",
                    required=True,
                ),
                _Param("type", "string", "Only nodes of this type, such as 'Claim'."),
                _Param("limit", "count", "The most nodes to give.", 10),
            ),
            lambda args, ws: (query._search_report(args, ws), {}),
            "Ask for less with a smaller 'limit', a 'type' or a smaller 'document'.",
        ),
        _Tool(
            "show",
            "One node: its text, its edges and who cites it. 'text' holds the source "
            "lines of the node as ranges with their first and last line numbers; the "
            "text of a nested node is not in it, and 'children' gives its ID. "
            "'edges_in' and 'edges_out' give the other node and where each edge is "
            "written. 'cited_by' is each place that cites the node; a typed citation "
            "is also an edge in 'edges_in'.",
            (
                _DOCUMENT,
                _Param(
                    "node_id",
                    "string",
                    "The node to show: its ID such as '@claim:latency', one of its "
                    "aliases, or 'file.md#@id'. search finds the ID of a node.",
                    required=True,
                ),
            ),
            lambda args, ws: (query._show_report(args, ws), {}),
            "The rest of a cut 'text' is in 'node.file' after the last 'end' given; if "
            "'text' is empty, read from 'node.line', or from the start of its list "
            "item, which can hold lines of the node before that line. A cut 'metadata' "
            "is in the '[meta: ]' lines of that file. ancestors and descendants with "
            "'depth' 1 give the nodes that share an edge with this one, and refs lists "
            "citations with the node each resolves to. A smaller 'document', such as "
            "'node.file', gives only the edges and citations of that document.",
            _node_too_long,
        ),
        _related_tool(
            "ancestors",
            "All nodes with a path of edges to a node, with the distance of each and "
            "the edge that reached it.",
        ),
        _related_tool(
            "descendants",
            "All nodes that a node has a path of edges to, with the distance of each "
            "and the edge that reached it.",
        ),
        _Tool(
            "refs",
            "Every place where the documents cite a node: file, line, the citing node, "
            "the target as written and the node it resolves to.",
            (_DOCUMENT,),
            lambda args, ws: (query._refs_report(ws), {}),
            "A smaller 'document' gives less, but shows its citations of other files "
            "as unresolved. " + _NARROWER,
        ),
        _Tool(
            "export",
            "The whole graph of the documents: its nodes and edges as JSON, or as a "
            "Mermaid diagram.",
            (
                _DOCUMENT,
                _Param(
                    "format",
                    "format",
                    "'mermaid', a diagram as text, or 'json', every field of the graph.",
                    "mermaid",
                ),
            ),
            _run_export,
            "A smaller 'document' gives less. " + _NARROWER,
        ),
    )
}

# The hint when only warnings were cut: no narrower call has fewer of them.
_CUT_WARNINGS = "Only warnings are cut; they are about the config file."
# After the hint of an export that was cut.
_CUT_JSON = (
    " Each list is cut on its own, so an edge may name a node that is not in 'nodes'."
)


# ---------------------------------------------------------------------------
# Answers
# ---------------------------------------------------------------------------

_SURROGATE_RE = re.compile("[\ud800-\udfff]")


def _dumps(value: Any) -> str:
    """value as JSON with its letters as they are. A lone surrogate, as in a file name
    that is not UTF-8, is an escape: UTF-8 cannot hold it."""
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return _SURROGATE_RE.sub(lambda m: f"\\u{ord(m[0]):04x}", text)


def _text_lines(spans: list[dict[str, Any]]) -> list[tuple[dict[str, Any], int, str]]:
    """Each line of the ranges of show's 'text': (its range, its place in it, it)."""
    return [
        (span, n, line)
        for span in spans
        for n, line in enumerate(span["text"].split("\n"))
    ]


def _first_lines(spans: list[dict[str, Any]], count: int) -> list[dict[str, Any]]:
    """The first count lines of the ranges; a range that is cut ends at its last."""
    out = []
    for span in spans:
        lines = span["text"].split("\n")[:count]
        if not lines:
            break
        count -= len(lines)
        end = span["start"] + len(lines) - 1
        out.append({**span, "end": end, "text": "\n".join(lines)})
    return out


def _cut(name: str, value: Any) -> tuple[list[Any], Callable[[int], Any]]:
    """(the whole entries of value, value with its first n of them). 'cycles' is one
    witness, so one entry; the 'text' of show is cut at lines, also inside a range; a
    Mermaid text keeps the line that closes its fence."""
    if name == "text":
        return _text_lines(value), lambda n: _first_lines(value, n)
    if name == "cycles":
        return [value], lambda n: value if n else []
    if isinstance(value, str):
        lines = value.split("\n")
        closing = lines[-1:] if lines[-1] == "```" else []
        body = lines[: len(lines) - len(closing)]
        return body, lambda n: "\n".join(body[:n] + closing)
    if isinstance(value, dict):
        items = list(value.items())
        return items, lambda n: dict(items[:n])
    return value, lambda n: value[:n]


def _cost(value: Any, entry: Any) -> int:
    """The characters that entry of value adds to an answer, its separator included."""
    if isinstance(entry, tuple) and len(entry) == 3:  # a line of show's text
        span, n, line = entry
        if n:
            return len(_dumps(line))  # without its quotes, with '\n'
        return len(_dumps({**span, "text": line})) + 1  # it opens its range
    if isinstance(value, str):
        return len(_dumps(entry))  # without its quotes, with '\n'
    if isinstance(value, dict):
        return len(_dumps(entry[0])) + len(_dumps(entry[1])) + 2
    return len(_dumps(entry)) + 1


def _cuttable(answer: dict[str, Any]) -> dict[str, tuple[dict[str, Any], str]]:
    """Each part of answer that can be cut, by the name 'total' gives it: the map that
    holds it and its key. 'citations' of check is two counts, 'relations' is what the
    call asked for, and 'node' of show is one node: none is a list of the result.
    Of that node, 'metadata' can be cut."""
    result = answer["result"]
    found: dict[str, tuple[dict[str, Any], str]] = {
        key: (answer, key) for key in ("notes", "warnings") if key in answer
    }
    if isinstance(result, str):
        found["result"] = (answer, "result")
        return found
    for key, value in result.items():
        counts = key == "citations" and isinstance(value, dict)
        if isinstance(value, (list, dict)) and not counts and key not in ("relations", "node"):
            found[key] = (result, key)
    node = result.get("node")
    if isinstance(node, dict) and node["metadata"]:  # a str for ancestors
        found["metadata"] = (node, "metadata")
    return {name: (held, key) for name, (held, key) in found.items() if held[key]}


def _fit(
    result: Any,
    extra: dict[str, Any],
    notes: list[str],
    warnings: list[str],
    hint: str,
    too_long: str | None = None,
) -> str:
    """The text of an answer, at most MAX_ANSWER_CHARS: a longer one has as many of
    the first entries of its lists as fit, and says so."""
    tail = {}
    if notes:
        tail["notes"] = notes
    if warnings:
        tail["warnings"] = warnings
    answer = {"result": result, **extra, **tail}
    text = _dumps(answer)
    if len(text) <= MAX_ANSWER_CHARS:
        return text
    answer = {
        "result": result,
        **extra,
        "truncated": True,
        "total": {},
        "hint": hint,
        **tail,
    }
    parts = _cuttable(answer)
    values = {name: held[key] for name, (held, key) in parts.items()}
    cuts = {name: _cut(name, value) for name, value in values.items()}
    total = {
        name: len(value.split("\n")) if isinstance(value, str) else len(value)
        for name, value in values.items()
    }
    if "text" in total:  # its lines, not its ranges
        total["text"] = len(cuts["text"][0])
    # The answer with every part empty says how much room the entries have.
    answer["total"] = total
    for name, (held, key) in parts.items():
        held[key] = cuts[name][1](0)
    free = MAX_ANSWER_CHARS - len(_dumps(answer))
    if free < 0:
        raise _CallError(
            f"Error: the answer is longer than {MAX_ANSWER_CHARS} characters even "
            f"with its lists empty. {too_long or hint}"
        )
    costs = {
        name: [_cost(values[name], entry) for entry in entries]
        for name, (entries, _) in cuts.items()
    }
    if "cycles" in costs:  # one witness: all of it or nothing
        costs["cycles"] = [len(_dumps(values["cycles"])) - len("[]")]
    kept = dict.fromkeys(values, 0)

    def take(name: str, room: int) -> int:
        used = 0
        while kept[name] < len(costs[name]) and used + costs[name][kept[name]] <= room:
            used += costs[name][kept[name]]
            kept[name] += 1
        return used

    # A small share for notes and warnings, which say what the result leaves out, then
    # check's findings or show's text. Then an equal share each, the shortest first, so
    # that what it leaves goes to the longer ones; then what is left, in order.
    share = free // 10
    for name in ("notes", "warnings"):
        if name in costs:
            free -= take(name, share)
    first = [n for n in ("findings", "text") if n in costs]
    for name in first:
        free -= take(name, free)
    others = sorted((n for n in values if n not in first), key=lambda n: sum(costs[n]))
    for i, name in enumerate(others):
        free -= take(name, free // (len(others) - i))
    for name in values:
        free -= take(name, free)
    for name, (held, key) in parts.items():
        held[key] = cuts[name][1](kept[name])
    answer["total"] = {n: c for n, c in total.items() if kept[n] < len(costs[n])}
    if set(answer["total"]) == {"warnings"}:
        answer["hint"] = min(_CUT_WARNINGS, hint, key=len)
    return _dumps(answer)


class _OwnThread(io.TextIOBase):
    """Stands for stderr while a call runs: what the call's thread writes is kept,
    and what another thread writes, such as a log line, goes to the stream."""

    def __init__(self, stream: TextIO, kept: io.StringIO) -> None:
        self.stream = stream
        self.kept = kept
        self.thread = threading.get_ident()

    def write(self, text: str) -> int:
        own = threading.get_ident() == self.thread
        return (self.kept if own else self.stream).write(text)

    def flush(self) -> None:
        self.stream.flush()


def _encodable(line: str) -> str:
    return line.encode("utf-8", "backslashreplace").decode("utf-8")


def _error_text(line: str, warnings: list[str]) -> str:
    """line as a tool error holds it, after the warnings of the call, as the command
    writes them: encodable, and no longer than an answer. Warnings give way to it."""
    text = _encodable(line)
    if len(text) > MAX_ANSWER_CHARS:
        text = text[: MAX_ANSWER_CHARS - 4] + " ..."
    room = MAX_ANSWER_CHARS - len(text)
    before = []
    for warning in map(_encodable, warnings):
        if len(warning) + 1 > room:
            break
        room -= len(warning) + 1
        before.append(warning)
    return "\n".join([*before, text])


def _answer(
    root: _Root, name: str, given: Mapping[str, Any], err: io.StringIO
) -> str:
    """The text of one call. What the call writes on stderr goes to err."""
    tool = _TOOLS.get(name)
    if tool is None:
        raise _CallError(
            f"Error: unknown tool '{_one_line(name)}' (tools: {', '.join(_TOOLS)})"
        )
    values = tool.arguments(given)
    document = root.name_of(values.pop("document"))
    args = argparse.Namespace(
        command=name,
        document=document,
        parser=query._DEFAULT_PARSER,
        node_type=values.pop("type", None),
        **values,
    )
    documents = _InsideRoot(root)
    out = io.StringIO()
    own = _OwnThread(sys.stderr, err)
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(own):
            # As at the start of a CLI run: each call writes its own config warnings.
            markdown_parser._warned_config_lines.clear()
            loaded = query._load_parser(args), root.load_config()
            if root.config is None:
                _warn_unused_config(document, documents)
            ws = query._compile(args, loaded, documents)
            result, extra = tool.run(args, ws)
            # As the command's --json writes it: tuples as lists, any relation as str.
            result = json.loads(json.dumps(result, default=str))
    finally:
        sys.stderr.write(out.getvalue())  # never on stdout, which is the protocol's
    notes = [
        f"'{_one_line(path)}' is left out: it leads outside the root"
        for path in documents.left_out[:_MAX_NOTED_FILES]
    ]
    more = len(documents.left_out) - len(notes)
    if more:
        notes.append(f"{more} more files that lead outside the root are left out")
    hint = tool.hint
    if name == "export" and args.format == "json":
        hint += _CUT_JSON
    too_long = tool.too_long(result) if tool.too_long else None
    return _fit(result, extra, notes, err.getvalue().splitlines(), hint, too_long)


def _warn_unused_config(document: str, documents: _InsideRoot) -> None:
    """The CLI's warning for a config beside *document*, with what a server can do
    about it: a caller cannot pass --config."""
    found = query._unused_config(document, documents)
    if found is not None:
        print(
            f"Warning: {_one_line(str(found[0]))}: not used, since graph_config.json "
            "is looked for in the root folder of this server only; the person who "
            "starts the server can use this file with 'prosedag mcp ROOT --config "
            "<path>'",
            file=sys.stderr,
        )


def _call(root: _Root, name: str, given: Mapping[str, Any]) -> tuple[str, bool]:
    """(text, is it an error) of one call; no exception of a call ends the server."""
    err = io.StringIO()
    try:
        return _answer(root, name, given, err), False
    except _CallError as e:
        line = str(e)
    except SystemExit as e:  # the command's error line
        line = str(e.code)
    except Exception as e:
        known = query._error_line(e) if isinstance(e, ValueError) else None
        if known is None:
            traceback.print_exc()
            known = f"Internal error: {type(e).__name__}"
        line = known
    return _error_text(line, err.getvalue().splitlines()), True


# ---------------------------------------------------------------------------
# Server
# ---------------------------------------------------------------------------


def start(root: str, config: str | None) -> Any:
    """The server of the folder root, the working directory changed to it, so that
    names in results are from the root, as in a run of the CLI there. A root that is
    no folder, or a --config that cannot be used, ends with one line."""
    if config is not None:
        markdown_parser.load_config(config)  # main() writes its ConfigError
    if not os.path.isdir(root):
        sys.exit(f"Error: the root is not a folder: '{_one_line(root)}'")
    try:
        held = _Root(root, config)
        os.chdir(held.path)
    except OSError as e:
        sys.exit(f"Error: cannot open the root '{_one_line(root)}': {e.strerror or e}")
    # One call at a time: a call redirects stderr, which the process has once.
    lock = anyio.Lock()

    async def list_tools(context: Any, params: Any) -> Any:
        return types.ListToolsResult(tools=[t.definition() for t in _TOOLS.values()])

    async def call_tool(context: Any, params: Any) -> Any:
        async with lock:  # in a thread, so the loop still answers pings
            text, failed = await anyio.to_thread.run_sync(
                _call, held, params.name, params.arguments or {}
            )
        content = [types.TextContent(type="text", text=text)]
        return types.CallToolResult(content=content, is_error=failed)

    return Server(
        "prosedag", version=VERSION, on_list_tools=list_tools, on_call_tool=call_tool
    )


async def _run(server: Any) -> None:
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


def serve(root: str, config: str | None) -> int:
    """Serve root on stdin and stdout until stdin ends."""
    server = start(root, config)
    try:
        anyio.run(_run, server)
    except KeyboardInterrupt:
        return 130
    return 0
