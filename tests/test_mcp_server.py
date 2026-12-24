"""`prosedag mcp`: the tools of the server against the CLI, what it refuses to read,
and what it answers when a call fails or an answer is long."""

from __future__ import annotations

import json
import os
import re
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from _cli_helpers import (
    ROOT,
    SAMPLES_DIR,
    _run_amalgam,
    _run_package,
    _run_package_inproc,
)

from prosedag.cli._manifest import COMMANDS
from prosedag.cli.query import _build_parser

# The server needs the MCP SDK, which needs Python 3.11. On 3.11 and later a
# missing SDK fails these tests: the 'dev' extra installs it.
needs_sdk = pytest.mark.skipif(
    sys.version_info < (3, 11), reason="the MCP SDK needs Python 3.11 or later"
)
posix_only = pytest.mark.skipif(os.name != "posix", reason="needs links and FIFOs")

_CYCLE = (
    "**Claim (A):** a [-> @claim:b (supports)]\n\n"
    "**Claim (B):** b [-> @claim:a (supports)]\n"
)
_CHAIN = (
    "**Claim (Base) [@BASE]:** The base claim.\n\n"
    "**Claim (Middle):** Rests on it [-> @BASE (supports)].\n\n"
    "**Claim (Top):** Rests on that [-> @claim:middle (refines)] [ref: @BASE].\n"
)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    folder = tmp_path / "root"
    folder.mkdir()
    return folder


def _write(folder: Path, name: str, text: str) -> Path:
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


Caller = Callable[..., Any]


@pytest.fixture(params=["descriptors", "paths"])
def walking(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> str:
    """Both ways of the walk: from descriptors, and by paths as on Windows."""
    from prosedag import mcp_server

    if request.param == "paths":
        monkeypatch.setattr(mcp_server, "_BY_DESCRIPTOR", False)
    elif not mcp_server._BY_DESCRIPTOR:
        pytest.skip("this OS opens nothing from a descriptor")
    return str(request.param)


def _within(seconds: float, function: Callable[[], Any]) -> Any:
    """function(), or a failure when it has not come back: an open that blocks."""
    out: list[Any] = []
    thread = threading.Thread(target=lambda: out.append(function()), daemon=True)
    thread.start()
    thread.join(seconds)
    assert not thread.is_alive(), "blocked"
    return out[0]


@pytest.fixture
def serve(monkeypatch: pytest.MonkeyPatch) -> Callable[..., Caller]:
    """serve(root) -> call(tool, **arguments) -> (the answer or the error line, failed)."""

    def make(folder: Path, config: str | None = None, mode: str = "auto") -> Caller:
        import anyio
        from mcp import Client

        from prosedag import mcp_server

        monkeypatch.chdir(folder)  # start() changes into it; this changes back
        server = mcp_server.start(str(folder), config)

        def call(tool: str, /, **arguments: Any) -> Any:
            async def run() -> Any:
                async with Client(server, mode=mode) as client:
                    return await client.call_tool(tool, arguments)

            result = anyio.run(run)
            assert result.structured_content is None
            (content,) = result.content
            assert len(content.text) <= mcp_server.MAX_ANSWER_CHARS
            content.text.encode("utf-8")  # a message the SDK can send
            if result.is_error:
                return content.text, True
            return json.loads(content.text), False

        return call

    return make


def _cli(folder: Path, *args: str) -> tuple[int, str, str]:
    run = _run_package_inproc(*args, cwd=folder)
    return run.returncode, run.stdout, run.stderr


def _config_unused(line: str) -> str:
    return re.sub(r"(: not used, since ).*", r"\1...", line)


def _same_as_cli(folder: Path, call: Caller, tool: str, arguments: dict, argv: list[str]) -> None:
    """The tool's answer is what the command writes in the root."""
    code, out, err = _cli(folder, *argv)
    answer, failed = call(tool, **arguments)
    if not out:
        assert failed and code, (answer, err)
        assert _config_unused(answer) == _config_unused(err.removesuffix("\n"))
        return
    assert not failed, answer
    # The one warning that the server words for its own callers.
    own = [_config_unused(line) for line in answer.get("warnings", [])]
    assert own == [_config_unused(line) for line in err.splitlines()]
    assert "truncated" not in answer
    if tool == "export" and arguments.get("format", "mermaid") == "mermaid":
        assert answer["result"] == out.removesuffix("\n")
    else:
        assert answer["result"] == json.loads(out)
    if tool == "check":
        assert answer["passed"] is (code == 0)
    else:
        assert "passed" not in answer


def _calls(document: str, node: str) -> list[tuple[str, dict, list[str]]]:
    """(tool, arguments, the command line) for each tool, on document and node."""
    calls: list[tuple[str, dict, list[str]]] = [
        ("check", {}, ["check", "--json"]),
        (
            "check",
            {"strict_qualifiers": True, "strict_metadata": True},
            ["check", "--strict-qualifiers", "--strict-metadata", "--json"],
        ),
        ("search", {"query": "the claim"}, ["search", "the claim", "--json"]),
        (
            "search",
            {"query": "claim", "type": "claim", "limit": 2},
            ["search", "claim", "--type", "claim", "--limit", "2", "--json"],
        ),
        ("refs", {}, ["refs", "--json"]),
        ("export", {}, ["export"]),
        ("export", {"format": "json"}, ["export", "--format", "json"]),
    ]
    calls.append(("show", {"node_id": node}, ["show", node, "--json"]))
    for tool in ("ancestors", "descendants"):
        calls += [
            (tool, {"node_id": node}, [tool, node, "--json"]),
            (
                tool,
                {"node_id": node, "depth": 1, "relation": ["supports"]},
                [tool, node, "--depth", "1", "--relation", "supports", "--json"],
            ),
        ]
    return [
        (tool, {"document": document, **arguments}, [document, *argv])
        for tool, arguments, argv in calls
    ]


@needs_sdk
@pytest.mark.parametrize(
    "document",
    ["argument.md", "adr.md", "invalid_graph.md", "workspace", "annotated", "."],
)
def test_each_tool_answers_as_the_cli_on_the_samples(
    serve: Callable[..., Caller], document: str
) -> None:
    call = serve(SAMPLES_DIR)
    _, out, _ = _cli(SAMPLES_DIR, document, "export", "--format", "json")
    node = (json.loads(out)["nodes"] if out else []) or ["@claim:none"]
    for tool, arguments, argv in _calls(document, node[0]):
        _same_as_cli(SAMPLES_DIR, call, tool, arguments, argv)


@needs_sdk
@pytest.mark.parametrize(
    "text",
    [
        pytest.param(_CHAIN, id="chain"),
        pytest.param(_CYCLE, id="cycle"),
        pytest.param("**Claim (A):** a [-> @claim:no (supports)]\n", id="dangling"),
        pytest.param("**Claim (A):** a.\n\n**Claim (A):** again.\n", id="duplicate-id"),
        pytest.param("- " * 80 + "x\n", id="nesting-limit"),
        pytest.param("# No node here\n", id="no-nodes"),
        pytest.param("", id="empty"),
    ],
)
def test_each_tool_answers_as_the_cli_on_small_documents(
    serve: Callable[..., Caller], root: Path, text: str
) -> None:
    _write(root, "a.md", text)
    call = serve(root)
    for tool, arguments, argv in _calls("a.md", "@claim:base"):
        _same_as_cli(root, call, tool, arguments, argv)


@needs_sdk
def test_the_document_defaults_to_the_whole_root(
    serve: Callable[..., Caller], root: Path
) -> None:
    _write(root, "a.md", "**Claim (A):** a [-> @claim:b (supports)]\n")
    _write(root, "sub/b.md", "**Claim (B):** b.\n")
    _write(root, "node_modules/c.md", "**Claim (C):** not read.\n")
    call = serve(root)
    _same_as_cli(root, call, "check", {}, [".", "check", "--json"])
    assert call("check")[0]["result"]["files"] == 2


@needs_sdk
@pytest.mark.parametrize("given", ["{root}/sub/b.md", "sub/../sub/b.md", "{root}/sub/../sub/b.md"])
def test_an_absolute_or_dotted_document_is_named_from_the_root(
    serve: Callable[..., Caller], root: Path, given: str
) -> None:
    _write(root, "sub/b.md", "**Claim (B):** b.\n")
    call = serve(root)
    answer, failed = call("export", document=given.format(root=root), format="json")
    assert not failed, answer
    assert answer["result"]["attrs"]["@claim:b"]["source_file"] == "sub/b.md"


@needs_sdk
def test_a_config_is_read_again_for_each_call_and_warns_each_time(
    serve: Callable[..., Caller], root: Path
) -> None:
    _write(root, "a.md", "**Gizmo (A):** a.\n")
    config = _write(root, "graph_config.json", '{"types": ["Gizmo"], "zzz": 1}')
    call = serve(root)
    for _ in range(2):
        answer, _ = call("check")
        assert answer["result"]["nodes"] == 1
        assert len(answer["warnings"]) == 1 and "zzz" in answer["warnings"][0]
    config.write_text('{"types": ["Claim"]}', encoding="utf-8")
    assert call("check")[0]["result"]["nodes"] == 0
    config.write_text("{", encoding="utf-8")
    _same_as_cli(root, call, "check", {}, [".", "check", "--json"])


@needs_sdk
def test_config_option_lies_outside_and_is_read_as_the_cli_reads_it(
    serve: Callable[..., Caller], root: Path, tmp_path: Path
) -> None:
    _write(root, "a.md", "**Gizmo (A):** a.\n")
    config = _write(tmp_path, "outside.json", '{"types": ["Gizmo"]}')
    relative = os.path.relpath(config, root)
    call = serve(root, relative)
    assert call("check")[0]["result"]["nodes"] == 1
    config.unlink()
    answer, failed = call("check")
    assert failed and answer.startswith("Error: config file not found:"), answer


# ---------------------------------------------------------------------------
# Nothing outside the root is read
# ---------------------------------------------------------------------------

_OUTSIDE_DOC = "**Claim (Secret):** outside words.\n"


@pytest.fixture
def outside(tmp_path: Path, root: Path) -> Path:
    """A folder beside the root, with a document and a config."""
    folder = tmp_path / "outside"
    _write(folder, "secret.md", _OUTSIDE_DOC)
    _write(folder, "graph_config.json", '{"types": ["Gizmo"]}')
    _write(root, "in.md", "**Claim (In):** inside words.\n")
    return folder


def _refusal(given: str) -> tuple[str, bool]:
    return (
        f"Error: '{given}' leads outside the root; a tool reads only inside it",
        True,
    )


@needs_sdk
@pytest.mark.usefixtures("walking")
@pytest.mark.parametrize(
    "given",
    [
        "..",
        "../outside",
        "../outside/secret.md",
        "../outside/no_such.md",
        "{outside}/secret.md",
        "{outside}/no_such.md",
        "{root}/../outside/secret.md",
        "/",
    ],
)
def test_a_document_outside_is_refused_whether_it_exists_or_not(
    serve: Callable[..., Caller], root: Path, outside: Path, given: str
) -> None:
    given = given.format(outside=outside, root=root)
    call = serve(root)
    assert call("check", document=given) == _refusal(given)


@needs_sdk
@posix_only
@pytest.mark.usefixtures("walking")
@pytest.mark.parametrize(
    "link, target, given",
    [
        pytest.param("out.md", "../outside/secret.md", "out.md", id="file"),
        pytest.param("out", "../outside", "out", id="folder"),
        pytest.param("out", "../outside", "out/secret.md", id="through-folder"),
        pytest.param("gone.md", "../outside/no_such.md", "gone.md", id="dangling"),
        pytest.param("out", "..", "out/outside/secret.md", id="parent"),
    ],
)
def test_a_link_that_leads_outside_is_refused_and_not_shown(
    serve: Callable[..., Caller],
    root: Path,
    outside: Path,
    link: str,
    target: str,
    given: str,
) -> None:
    (root / link).symlink_to(target)
    call = serve(root)
    for tool in ("check", "refs", "export"):
        assert call(tool, document=given) == _refusal(given)


@needs_sdk
@posix_only
@pytest.mark.usefixtures("walking")
def test_a_folder_leaves_out_each_file_that_leads_outside_and_names_the_link(
    serve: Callable[..., Caller], root: Path, outside: Path
) -> None:
    (root / "out.md").symlink_to(outside / "secret.md")
    (root / "chain.md").symlink_to("hop")  # inside, then inside, then outside
    (root / "hop").symlink_to(outside / "secret.md")
    (root / "gone.md").symlink_to(outside / "no_such.md")
    (root / "dir").symlink_to(outside)  # a folder walk follows no folder link
    call = serve(root)
    for tool, arguments in (
        ("check", {}),
        ("export", {"format": "json"}),
        ("refs", {}),
        ("search", {"query": "words"}),
    ):
        answer, failed = call(tool, **arguments)
        assert not failed, answer
        assert answer["notes"] == [
            f"'{name}' is left out: it leads outside the root"
            for name in ("chain.md", "gone.md", "out.md")
        ]
        text = json.dumps(answer)
        assert "Secret" not in text and "secret" not in text and "outside words" not in text


@needs_sdk
@posix_only
@pytest.mark.usefixtures("walking")
def test_more_than_ten_left_out_files_are_counted(
    serve: Callable[..., Caller], root: Path, outside: Path
) -> None:
    for i in range(13):
        (root / f"out{i:02}.md").symlink_to(outside / "secret.md")
    notes = serve(root)("check")[0]["notes"]
    assert len(notes) == 11 and notes[-1].startswith("3 more files")


@needs_sdk
@posix_only
@pytest.mark.usefixtures("walking")
def test_a_folder_with_only_files_that_lead_outside_says_so(
    serve: Callable[..., Caller], root: Path, outside: Path
) -> None:
    for path in root.glob("**/*.md"):
        path.unlink()
    (root / "out.md").symlink_to(outside / "secret.md")
    answer, failed = serve(root)("check")
    assert failed
    assert answer == (
        "Error: every .md file under '.' leads outside the root; "
        "a tool reads only inside it"
    )


@needs_sdk
@posix_only
@pytest.mark.usefixtures("walking")
def test_links_that_stay_inside_are_read_as_the_cli_reads_them(
    serve: Callable[..., Caller], root: Path, tmp_path: Path
) -> None:
    _write(root, "deep/a.md", "**Claim (A):** a.\n")
    _write(root, "deep/down/b.md", "**Claim (B):** b.\n")
    (root / "alias.md").symlink_to("deep/a.md")
    (root / "folder").symlink_to(root / "deep")  # an absolute target in the root
    (root / "up").symlink_to("deep/down/..")
    (root / "twice").symlink_to("folder/down/../a.md")
    call = serve(root)
    for document in (
        "alias.md",
        "folder",
        "folder/a.md",
        "up",
        "up/down/b.md",
        "twice",
        "deep/down/../a.md",
    ):
        answer, failed = call("export", document=document, format="json")
        assert not failed, (document, answer)
        if ".." not in document:
            _same_as_cli(root, call, "check", {"document": document}, [document, "check", "--json"])


@needs_sdk
@posix_only
@pytest.mark.usefixtures("walking")
def test_a_linked_root_takes_absolute_names_of_both_spellings(
    serve: Callable[..., Caller], root: Path, tmp_path: Path
) -> None:
    _write(root, "a.md", "**Claim (A):** a.\n")
    linked = tmp_path / "linked"
    linked.symlink_to(root)
    (root / "by-given.md").symlink_to(linked / "a.md")
    (root / "by-real.md").symlink_to(root / "a.md")
    call = serve(linked)
    for document in (str(linked / "a.md"), str(root / "a.md"), "by-given.md", "by-real.md"):
        answer, failed = call("export", document=document, format="json")
        assert not failed, (document, answer)
    answer, _ = call("export", document=str(linked / "a.md"), format="json")
    assert answer["result"]["attrs"]["@claim:a"]["source_file"] == "a.md"


@needs_sdk
@posix_only
@pytest.mark.usefixtures("walking")
def test_a_root_given_through_a_link_and_dots_takes_only_its_own_names(
    serve: Callable[..., Caller], tmp_path: Path
) -> None:
    """'first/link/../ws' is second/ws, not first/ws."""
    _write(tmp_path, "first/ws/a.md", "**Claim (Other):** o.\n")
    _write(tmp_path, "second/ws/a.md", "**Claim (A):** a.\n")
    (tmp_path / "second/inner").mkdir()
    (tmp_path / "first/link").symlink_to(tmp_path / "second/inner")
    call = serve(tmp_path / "first/link/../ws")
    for given in ("first/link/../ws/a.md", "second/ws/a.md"):
        answer, failed = call("export", document=str(tmp_path / given), format="json")
        assert not failed and list(answer["result"]["attrs"]) == ["@claim:a"], answer
    other = str(tmp_path / "first/ws/a.md")
    assert call("check", document=other) == _refusal(other)


@needs_sdk
@posix_only
@pytest.mark.usefixtures("walking")
def test_a_way_above_the_root_has_one_answer_whatever_is_there(
    serve: Callable[..., Caller], root: Path, outside: Path, tmp_path: Path
) -> None:
    """What '..' goes through outside the root is never looked at."""
    _write(tmp_path, "a-file", "x")
    (tmp_path / "a-link").symlink_to(outside)
    call = serve(root)
    for middle in ("outside", "a-link", "a-file", "nothing"):
        for given in (f"../{middle}/../root/in.md", f"{tmp_path}/{middle}/../root/in.md"):
            assert call("check", document=given) == _refusal(given)


@needs_sdk
@posix_only
@pytest.mark.usefixtures("walking")
def test_a_link_that_comes_back_through_outside_is_refused(
    serve: Callable[..., Caller], root: Path, outside: Path
) -> None:
    _write(root, "deep/a.md", "**Claim (A):** a.\n")
    (outside / "again").symlink_to(root / "deep")
    (root / "back").symlink_to(outside / "again")
    call = serve(root)
    assert call("check", document="back/a.md") == _refusal("back/a.md")


@needs_sdk
@posix_only
@pytest.mark.usefixtures("walking")
def test_a_loop_before_a_link_that_leads_outside_shows_nothing_outside(
    serve: Callable[..., Caller], root: Path, outside: Path
) -> None:
    (outside / "SECRETNAME").mkdir()
    _write(outside, "SECRETNAME/x.md", _OUTSIDE_DOC)
    (outside / "SECRETNAME").chmod(0)
    (root / "loop").symlink_to("loop")
    (root / "esc").symlink_to(outside)
    call = serve(root)
    try:
        for document in ("loop/../esc", "esc/../esc", "loop", "loop/../esc/SECRETNAME"):
            answer, failed = call("check", document=document)
            assert failed and "SECRETNAME/" not in answer, answer
            assert answer.count("SECRETNAME") == document.count("SECRETNAME"), answer
            _same_as_cli(root, call, "check", {"document": "loop"}, ["loop", "check", "--json"])
    finally:
        (outside / "SECRETNAME").chmod(0o755)


def _tree(root: Path, outside: Path) -> None:
    """A folder with every kind of entry the walk of a folder meets."""
    _write(root, "z.md", "**Claim (Z):** z.\n")
    _write(root, "a/b/c.md", "**Claim (C):** c.\n")
    _write(root, "a.md", "**Claim (A):** a.\n")
    _write(root, "a-b/d.md", "**Claim (D):** d.\n")
    _write(root, "build/no.md", "**Claim (No):** excluded.\n")
    _write(root, "dir.md/e.md", "**Claim (E):** e.\n")
    (root / "to-folder.md").symlink_to("a")
    (root / "linked").symlink_to("a")
    (root / "out-folder").symlink_to(outside)


@needs_sdk
@posix_only
@pytest.mark.usefixtures("walking")
def test_a_folder_lists_as_the_cli_lists_it(
    root: Path, outside: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from prosedag import mcp_server
    from prosedag.cli import query

    _tree(root, outside)
    (root / "gone.md").symlink_to("no_such.md")
    (root / "loop.md").symlink_to("loop.md")
    monkeypatch.chdir(root)
    documents = mcp_server._InsideRoot(mcp_server._Root(str(root), None))
    for folder in (".", "a", "linked", "dir.md"):
        assert documents.discover(Path(folder)) == query._discover_files(Path(folder))
    assert documents.left_out == []


@needs_sdk
@posix_only
@pytest.mark.usefixtures("walking")
@pytest.mark.parametrize(
    "locked, mode, document",
    [
        ("a/b", 0, "."),
        ("a", 0, "."),
        ("a", 0, "a"),
        ("a", 0, "a/b/c.md"),
        ("a.md", 0, "."),
        ("a.md", 0, "a.md"),
        # Can be listed, but nothing in it can be looked at.
        ("a", 0o600, "."),
        ("a", 0o600, "a"),
    ],
)
def test_what_cannot_be_read_is_the_cli_error(
    serve: Callable[..., Caller],
    root: Path,
    outside: Path,
    locked: str,
    mode: int,
    document: str,
) -> None:
    _tree(root, outside)
    (root / "out-folder").unlink()
    (root / locked).chmod(mode)
    try:
        call = serve(root)
        _same_as_cli(root, call, "check", {"document": document}, [document, "check", "--json"])
    finally:
        (root / locked).chmod(0o755)


# ---- a path changes while a call walks it ------------------------------------


def _swap_before(
    monkeypatch: pytest.MonkeyPatch,
    function: str,
    name: str | None,
    swap: Callable[[], None],
    nth: int = 1,
) -> list[bool]:
    """Run swap() just before the nth call of os.<function> on name (None: any)."""
    real = getattr(os, function)
    calls: list[bool] = []
    done: list[bool] = []

    def hooked(path: Any, *args: Any, **kwargs: Any) -> Any:
        if name is None or os.path.basename(os.fspath(path)) == name:
            calls.append(True)
            if len(calls) == nth:
                done.append(True)
                swap()
        return real(path, *args, **kwargs)

    monkeypatch.setattr(os, function, hooked)
    return done


def _replace(path: Path, target: Path) -> None:
    path.rename(path.with_name("moved-" + path.name))
    path.symlink_to(target)


@needs_sdk
@posix_only
@pytest.mark.parametrize("plain_flags", [False, True], ids=["nofollow", "plain"])
@pytest.mark.parametrize("swapped, opened", [("sub/a.md", "a.md"), ("sub", "sub"), ("sub", "a.md")])
@pytest.mark.parametrize("nth", [1, 2, 3])  # each walk of a call opens a folder anew
def test_a_file_or_folder_swapped_for_a_link_is_not_followed(
    root: Path,
    outside: Path,
    monkeypatch: pytest.MonkeyPatch,
    walking: str,
    plain_flags: bool,
    swapped: str,
    opened: str,
    nth: int,
) -> None:
    """With 'plain', as where the OS has no O_NOFOLLOW: the parts are looked at again."""
    from prosedag import mcp_server

    if plain_flags:
        if walking != "paths":
            pytest.skip("descriptors come with O_NOFOLLOW")
        monkeypatch.setattr(mcp_server, "_FILE_FLAGS", os.O_RDONLY)
    _write(root, "sub/a.md", "**Claim (A):** a.\n")
    _write(outside, "a.md", _OUTSIDE_DOC)
    monkeypatch.chdir(root)
    held = mcp_server._Root(str(root), None)
    target = outside / "a.md" if swapped.endswith(".md") else outside
    done = _swap_before(
        monkeypatch, "open", opened, lambda: _replace(root / swapped, target), nth
    )
    text, failed = mcp_server._call(held, "export", {"document": "sub/a.md", "format": "json"})
    # Whatever was swapped when: the outside file is never the one read.
    assert "Secret" not in text and "outside words" not in text
    if done and opened == swapped.rpartition("/")[2]:
        assert failed, text


@needs_sdk
@posix_only
def test_a_listed_folder_that_became_a_link_is_not_followed(
    root: Path, monkeypatch: pytest.MonkeyPatch, walking: str
) -> None:
    """As the CLI, which follows no linked folder, also one that leads inside."""
    from prosedag import mcp_server

    _write(root, "inner/a.md", "**Claim (A):** a.\n")
    _write(root, "node_modules/other.md", "**Claim (Other):** not listed.\n")
    monkeypatch.chdir(root)
    held = mcp_server._Root(str(root), None)
    done = _swap_before(
        monkeypatch,
        "stat",
        "inner",
        lambda: _replace(root / "inner", root / "node_modules"),
    )
    text, failed = mcp_server._call(held, "export", {"format": "json"})
    assert done and failed and "not listed" not in text, text


@needs_sdk
@posix_only
def test_a_document_folder_swapped_during_the_walk_shows_no_outside_name(
    root: Path, outside: Path, monkeypatch: pytest.MonkeyPatch, walking: str
) -> None:
    from prosedag import mcp_server

    _write(root, "sub/a.md", "**Claim (A):** a.\n")
    _write(outside, "SECRETNAME.md", _OUTSIDE_DOC)
    (outside / "SECRETFOLDER").mkdir()
    (outside / "SECRETFOLDER").chmod(0)
    monkeypatch.chdir(root)
    held = mcp_server._Root(str(root), None)
    done = _swap_before(monkeypatch, "scandir", None, lambda: _replace(root / "sub", outside))
    try:
        text, failed = mcp_server._call(held, "check", {"document": "sub"})
    finally:
        (outside / "SECRETFOLDER").chmod(0o755)
    assert done and "SECRET" not in text, text


@needs_sdk
@posix_only
@pytest.mark.parametrize("plain_flags", [False, True], ids=["nofollow", "plain"])
def test_a_graph_config_swapped_for_a_link_is_not_read(
    root: Path,
    outside: Path,
    monkeypatch: pytest.MonkeyPatch,
    walking: str,
    plain_flags: bool,
) -> None:
    from prosedag import mcp_server

    if plain_flags:
        if walking != "paths":
            pytest.skip("descriptors come with O_NOFOLLOW")
        monkeypatch.setattr(mcp_server, "_FILE_FLAGS", os.O_RDONLY)
    _write(root, "a.md", "**Claim (A):** a.\n")
    _write(root, "graph_config.json", "{}")
    _write(outside, "graph_config.json", '{"PRIVATEKEY": 1}')
    monkeypatch.chdir(root)
    held = mcp_server._Root(str(root), None)
    done = _swap_before(
        monkeypatch,
        "open",
        "graph_config.json",
        lambda: _replace(root / "graph_config.json", outside / "graph_config.json"),
    )
    text, failed = mcp_server._call(held, "check", {})
    assert done and not failed and "PRIVATEKEY" not in text, text


@needs_sdk
@posix_only
def test_a_file_swapped_for_a_fifo_does_not_block(
    root: Path, monkeypatch: pytest.MonkeyPatch, walking: str
) -> None:
    from prosedag import mcp_server

    _write(root, "a.md", "**Claim (A):** a.\n")
    monkeypatch.chdir(root)
    held = mcp_server._Root(str(root), None)

    def swap() -> None:
        (root / "a.md").unlink()
        os.mkfifo(root / "a.md")

    done = _swap_before(monkeypatch, "open", "a.md", swap)
    text, failed = _within(10, lambda: mcp_server._call(held, "check", {"document": "a.md"}))
    assert done and failed and text == "Error: cannot read 'a.md': not a regular file"


@needs_sdk
@posix_only
def test_no_descriptor_is_left_open(
    root: Path, outside: Path, monkeypatch: pytest.MonkeyPatch, walking: str
) -> None:
    from prosedag import mcp_server

    if not os.path.isdir("/proc/self/fd"):
        pytest.skip("no /proc/self/fd to count")
    _tree(root, outside)
    _write(root, "graph_config.json", "{}")
    (root / "loop").symlink_to("loop")
    (root / "out.md").symlink_to(outside / "secret.md")
    os.mkfifo(root / "pipe")
    (root / "bad.md").write_bytes(b"\xff")
    monkeypatch.chdir(root)
    held = mcp_server._Root(str(root), None)
    calls = [
        {},
        {"document": "a/b/c.md"},
        {"document": "linked/b"},
        {"document": ".."},
        {"document": "a/b/../../../x"},
        {"document": "loop"},
        {"document": "out.md"},
        {"document": "no/such"},
        {"document": "a.md/x"},
        {"document": "pipe"},
        {"document": "bad.md"},
    ]
    count = len(os.listdir("/proc/self/fd"))
    for arguments in calls * 3:
        mcp_server._call(held, "check", arguments)
    (root / "a" / "b").chmod(0)
    try:
        assert mcp_server._call(held, "check", {})[1]
    finally:
        (root / "a" / "b").chmod(0o755)
    monkeypatch.setattr(mcp_server, "MAX_DOCUMENT_BYTES", 5)
    assert mcp_server._call(held, "check", {"document": "a"})[1]
    assert len(os.listdir("/proc/self/fd")) == count


@needs_sdk
@pytest.mark.usefixtures("walking")
@pytest.mark.parametrize(
    "config",
    [
        pytest.param(b"{", id="invalid"),
        pytest.param(b'{"types": 1}', id="bad-shape"),
        pytest.param(b"\xff", id="not-utf8"),
        pytest.param(b'{"zzz": 1,\r\n "types": ["Claim"]}', id="warning"),
        pytest.param(b'{\r\n\r\n,}', id="crlf-position"),
    ],
)
def test_a_graph_config_in_the_root_warns_as_in_the_cli(
    serve: Callable[..., Caller], root: Path, config: bytes
) -> None:
    _write(root, "a.md", "**Claim (A):** a.\n")
    (root / "graph_config.json").write_bytes(config)
    _same_as_cli(root, serve(root), "check", {}, [".", "check", "--json"])


@needs_sdk
@pytest.mark.usefixtures("walking")
def test_a_graph_config_above_its_size_is_not_read(
    serve: Callable[..., Caller], root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from prosedag import mcp_server

    _write(root, "a.md", "**Gizmo (A):** a.\n")
    _write(root, "graph_config.json", '{"types": ["Gizmo"]}')
    call = serve(root)
    assert call("check")[0]["result"]["nodes"] == 1
    monkeypatch.setattr(mcp_server, "MAX_CONFIG_BYTES", 5)
    answer, _ = call("check")
    assert answer["result"]["nodes"] == 0
    assert "larger than 5 bytes" in answer["warnings"][0]


@needs_sdk
@posix_only
@pytest.mark.usefixtures("walking")
def test_a_graph_config_that_leads_outside_is_not_read(
    serve: Callable[..., Caller], root: Path, outside: Path
) -> None:
    (root / "graph_config.json").symlink_to(outside / "graph_config.json")
    answer, failed = serve(root)("check")
    assert not failed
    assert answer["result"]["nodes"] == 1  # in.md's Claim, which Gizmo's config lacks
    assert answer["warnings"] == [
        "Warning: graph_config.json leads outside the root and is not read; "
        "the packaged config is used"
    ]


def _not_used(folder: str) -> str:
    return (
        f"Warning: {folder}/graph_config.json: not used, since graph_config.json is "
        "looked for in the root folder of this server only; the person who starts "
        "the server can use this file with 'prosedag mcp ROOT --config <path>'"
    )


@needs_sdk
@pytest.mark.usefixtures("walking")
@pytest.mark.parametrize("document", ["sub", "sub/a.md", "sub/../sub"])
def test_a_config_beside_a_document_below_the_root_is_a_warning(
    serve: Callable[..., Caller], root: Path, document: str
) -> None:
    _write(root, "sub/a.md", "**Claim (A):** a.\n")
    _write(root, "sub/graph_config.json", '{"types": ["Gizmo"]}')
    answer, failed = serve(root)("check", document=document)
    assert not failed
    assert answer["result"]["nodes"] == 1
    assert answer["warnings"] == [_not_used("sub")]
    # A call that fails holds the line too.
    _write(root, "sub/a.md", "**Claim (A):** a.\n\n**Claim (A):** b.\n")
    text, failed = serve(root)("check", document=document)
    assert failed
    assert text.splitlines()[0] == _not_used("sub")


@needs_sdk
@pytest.mark.parametrize("given", ["root", "option", "packaged-option"])
def test_the_server_warns_only_about_a_config_it_does_not_use(
    serve: Callable[..., Caller], root: Path, tmp_path: Path, given: str
) -> None:
    _write(root, "a.md", "**Claim (A):** a.\n")
    _write(root, "graph_config.json", '{"types": ["Claim"]}')
    config = None
    if given != "root":
        _write(root, "sub/a.md", "**Claim (B):** b.\n")
        _write(root, "sub/graph_config.json", '{"types": ["Gizmo"]}')
        where = root / "sub" if given == "option" else tmp_path
        if given == "packaged-option":
            _write(tmp_path, "graph_config.json", "{}")
        config = str(where / "graph_config.json")
    for document in (".", "sub") if config else (".", "a.md"):
        answer, _ = serve(root, config)("check", document=document)
        assert "not used" not in json.dumps(answer)


@needs_sdk
@posix_only
@pytest.mark.usefixtures("walking")
@pytest.mark.parametrize("linked", ["file", "root-config"])
def test_no_config_outside_is_looked_at_for_the_warning(
    serve: Callable[..., Caller], root: Path, outside: Path, linked: str
) -> None:
    _write(root, "sub/a.md", "**Claim (A):** a.\n")
    if linked == "file":
        (root / "sub" / "graph_config.json").symlink_to(outside / "graph_config.json")
        answer, failed = serve(root)("check", document="sub")
        assert not failed and "warnings" not in answer
    else:  # the root's is not read, so the one beside is still named
        (root / "graph_config.json").symlink_to(outside / "graph_config.json")
        _write(root, "sub/graph_config.json", "{}")
        answer, failed = serve(root)("check", document="sub")
        assert not failed and answer["warnings"][-1] == _not_used("sub")


@needs_sdk
@posix_only
def test_only_regular_files_are_read(
    serve: Callable[..., Caller], root: Path
) -> None:
    os.mkfifo(root / "pipe")  # reading it would block
    call = serve(root)
    answer, failed = _within(10, lambda: call("check", document="pipe"))
    assert failed and answer == "Error: cannot read 'pipe': not a regular file"
    os.mkfifo(root / "pipe.md")
    _same_as_cli(root, call, "check", {}, [".", "check", "--json"])


@needs_sdk
def test_more_bytes_than_the_limit_are_an_error(
    serve: Callable[..., Caller], root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from prosedag import mcp_server

    _write(root, "a.md", "**Claim (A):** a.\n")
    _write(root, "b.md", "**Claim (B):** b.\n")
    call = serve(root)
    monkeypatch.setattr(mcp_server, "MAX_DOCUMENT_BYTES", 30)
    assert not call("check", document="a.md")[1]
    answer, failed = call("check")
    assert failed and answer.startswith("Error: more than 30 bytes of documents")


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


@needs_sdk
@pytest.mark.parametrize(
    "tool, arguments, error",
    [
        (
            "nope",
            {},
            "Error: unknown tool 'nope' (tools: check, search, show, ancestors, descendants, refs, export)",
        ),
        (
            "refs",
            {"parser": "x"},
            "Error: unknown argument 'parser' (refs takes: document)",
        ),
        ("search", {}, "Error: missing argument 'query'"),
        ("ancestors", {}, "Error: missing argument 'node_id'"),
        ("check", {"document": 1}, "Error: argument 'document' must be a string"),
        ("check", {"document": None}, "Error: argument 'document' must be a string"),
        (
            "check",
            {"strict_metadata": "yes"},
            "Error: argument 'strict_metadata' must be true or false",
        ),
        *[
            (
                "search",
                {"query": "a", "limit": limit},
                "Error: argument 'limit' must be a whole number above 0",
            )
            for limit in (0, True, "1", 1.5)
        ],
        (
            "ancestors",
            {"node_id": "@claim:base", "depth": False},
            "Error: argument 'depth' must be a whole number above 0",
        ),
        *[
            (
                "descendants",
                {"node_id": "@claim:base", "relation": relation},
                "Error: argument 'relation' must be a list of one or more strings",
            )
            for relation in ("supports", [], [1])
        ],
        ("export", {"format": "markdown"}, "Error: argument 'format' must be json or mermaid"),
        ("search", {"query": "!!"}, "Error: argument 'query': the query has no letter or digit"),
        ("check", {"document": "no.md"}, "Error: path does not exist: 'no.md'"),
        ("check", {"document": "a\0b"}, "Error: path does not exist: 'a\0b'"),
        (
            "ancestors",
            {"node_id": "@claim:none"},
            "Error: node '@claim:none' not found in graph",
        ),
        (
            "ancestors",
            {"node_id": "BASE"},
            "Error: node 'BASE' not found in graph; did you mean '@BASE'?",
        ),
        (
            "ancestors",
            {"node_id": "@claim:base", "relation": ["zz"]},
            "Error: no edge has the relation 'zz' (relations in the graph: refines, supports)",
        ),
    ],
)
def test_a_wrong_call_is_a_tool_error(
    serve: Callable[..., Caller], root: Path, tool: str, arguments: dict, error: str
) -> None:
    _write(root, "a.md", _CHAIN)
    call = serve(root)
    assert call(tool, **arguments) == (error, True)
    assert not call("check")[1]


@needs_sdk
def test_an_unexpected_exception_ends_the_call_not_the_server(
    serve: Callable[..., Caller],
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from prosedag.cli import query

    _write(root, "a.md", _CHAIN)
    call = serve(root)

    def boom(ws: Any) -> Any:
        raise RuntimeError("private words")

    with monkeypatch.context() as patched:
        patched.setattr(query, "_refs_report", boom)
        assert call("refs") == ("Internal error: RuntimeError", True)
    assert "private words" in capsys.readouterr().err  # the traceback
    assert not call("refs")[1]


@needs_sdk
def test_what_a_call_prints_does_not_reach_stdout(
    serve: Callable[..., Caller],
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from prosedag.cli import query

    _write(root, "a.md", _CHAIN)
    call = serve(root)
    report = query._refs_report

    def noisy(ws: Any) -> Any:
        print("stray")
        return report(ws)

    monkeypatch.setattr(query, "_refs_report", noisy)
    assert not call("refs")[1]
    captured = capsys.readouterr()
    assert "stray" not in captured.out and "stray" in captured.err


@needs_sdk
@pytest.mark.parametrize("fails", [False, True])
def test_only_the_call_s_own_stderr_lines_are_warnings(
    serve: Callable[..., Caller],
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    fails: bool,
) -> None:
    """Such as a log line of the SDK, written by the event loop's thread."""
    from prosedag.cli import query

    _write(root, "a.md", _CHAIN)
    call = serve(root)
    report = query._refs_report

    def noisy(ws: Any) -> Any:
        print("Warning: own line", file=sys.stderr)
        other = threading.Thread(target=lambda: print("a log line", file=sys.stderr))
        other.start()
        other.join()
        if fails:
            sys.exit("Error: the line")
        return report(ws)

    monkeypatch.setattr(query, "_refs_report", noisy)
    answer, failed = call("refs")
    if fails:
        assert (answer, failed) == ("Warning: own line\nError: the line", True)
    else:
        assert answer["warnings"] == ["Warning: own line"]
    assert "a log line" in capsys.readouterr().err


@needs_sdk
def test_a_failed_call_has_the_cli_s_warnings_before_its_line(
    serve: Callable[..., Caller], root: Path
) -> None:
    _write(root, "a.md", "**Claim (A):** a.\n\n**Claim (A):** again.\n")
    _write(root, "graph_config.json", '{"zzz": 1}')
    call = serve(root)
    _same_as_cli(root, call, "check", {}, [".", "check", "--json"])
    assert call("check")[0].startswith("Warning: graph_config.json: ")


@needs_sdk
def test_warnings_give_way_to_the_error_line() -> None:
    from prosedag import mcp_server

    text = mcp_server._error_text("Error: x", ["w" * 1000] * 100)
    assert len(text) <= mcp_server.MAX_ANSWER_CHARS
    assert text.endswith("\nError: x") and text.startswith("www")


@needs_sdk
def test_a_whole_number_written_with_a_point_is_one(
    serve: Callable[..., Caller], root: Path
) -> None:
    _write(root, "a.md", _CHAIN)
    call = serve(root)
    assert len(call("search", query="claim", limit=1.0)[0]["result"]["hits"]) == 1
    answer, _ = call("descendants", node_id="@claim:top", depth=1.0)
    assert answer["result"]["depth"] == 1 and answer["result"]["total"] == 1


# ---------------------------------------------------------------------------
# The size of an answer
# ---------------------------------------------------------------------------


def _large(count: int) -> str:
    """A chain of count claims, each with an edge to no node too."""
    return "\n".join(
        f"**Claim (Number {i}):** Words of claim {i} "
        f"[-> @claim:number-{i - 1} (supports); @claim:no-{i} (supports)].\n"
        for i in range(1, count + 1)
    )


@needs_sdk
@pytest.mark.parametrize(
    "tool, arguments, argv, hint",
    [
        ("check", {}, ["check", "--json"], "reports its targets in other files as missing"),
        (
            "export",
            {"format": "json"},
            ["export", "--format", "json"],
            "an edge may name a node that is not in 'nodes'",
        ),
        ("refs", {}, ["refs", "--json"], "One file cannot be asked for in parts"),
        (
            "search",
            {"query": "claim", "limit": 100000},
            ["search", "claim", "--limit", "100000", "--json"],
            "a smaller 'limit'",
        ),
        (
            "ancestors",
            {"node_id": "@claim:number-1"},
            ["ancestors", "@claim:number-1", "--json"],
            "'depth' or 'relation'",
        ),
    ],
)
def test_a_long_answer_is_cut_at_whole_entries_and_says_so(
    serve: Callable[..., Caller],
    root: Path,
    tool: str,
    arguments: dict,
    argv: list[str],
    hint: str,
) -> None:
    from prosedag import mcp_server

    _write(root, "a.md", _large(1500))
    call = serve(root)
    full = json.loads(_cli(root, "a.md", *argv)[1])
    answer, failed = call(tool, document="a.md", **arguments)
    assert not failed, answer
    assert answer["truncated"] is True
    assert hint in answer["hint"]
    assert answer["total"]
    for key, value in answer["result"].items():
        whole = full[key]
        if key in answer["total"]:
            assert answer["total"][key] == len(whole) > len(value), key
            if isinstance(value, dict):
                assert list(value.items()) == list(whole.items())[: len(value)], key
            else:
                assert value == whole[: len(value)], key
        else:
            assert value == whole, key
    assert any(answer["result"][key] for key in answer["total"])  # something is kept
    # Little of the room is left unused.
    size = len(json.dumps(answer, separators=(",", ":")))
    assert size > mcp_server.MAX_ANSWER_CHARS * 0.9


@needs_sdk
def test_check_s_findings_get_the_room_first(
    serve: Callable[..., Caller], root: Path
) -> None:
    _write(root, "a.md", _large(1500))
    answer, _ = serve(root)("check", document="a.md")
    others = {k: v for k, v in answer["result"].items() if k in answer["total"]}
    findings = others.pop("findings")
    assert len(json.dumps(findings)) > 45_000
    assert sum(len(json.dumps(v)) for v in others.values()) < 1_000


def _ring(count: int) -> str:
    """count claims in one causal cycle."""
    return "".join(
        f"**Claim (N{i}):** x [-> @claim:n{(i + 1) % count} (supports)].\n\n"
        for i in range(count)
    )


@needs_sdk
@pytest.mark.parametrize("count, flows", [(30, 2000), (600, 0), (2000, 0)])
def test_the_one_cycle_of_check_is_whole_or_left_out(
    serve: Callable[..., Caller], root: Path, count: int, flows: int
) -> None:
    pairs = "".join(
        f"**Claim (A{i}):** a [-> @claim:b{i} (next)].\n\n"
        f"**Claim (B{i}):** b [-> @claim:a{i} (next)].\n\n"
        for i in range(flows)
    )
    _write(root, "a.md", _ring(count) + pairs)
    _write(root, "graph_config.json", '{"relation_classes": {"next": "flow"}}')
    whole = json.loads(_cli(root, "a.md", "check", "--json")[1])["cycles"]
    answer, _ = serve(root)("check", document="a.md")
    cycles = answer["result"]["cycles"]
    assert len(whole) == count
    if cycles:
        assert cycles == whole and "cycles" not in answer["total"]
    else:
        assert answer["total"]["cycles"] == count
    assert bool(cycles) == (count == 30)


@needs_sdk
def test_a_long_mermaid_text_is_cut_at_whole_lines_and_keeps_its_fence(
    serve: Callable[..., Caller], root: Path
) -> None:
    _write(root, "a.md", _large(1500))
    call = serve(root)
    lines = _cli(root, "a.md", "export")[1].removesuffix("\n").split("\n")
    answer, _ = call("export", document="a.md")
    kept = answer["result"].split("\n")
    assert answer["total"] == {"result": len(lines)}
    assert lines[-1] == kept[-1] == "```"
    assert 100 < len(kept) < len(lines) and kept[:-1] == lines[: len(kept) - 1]


@needs_sdk
def test_an_answer_too_long_with_its_lists_empty_is_an_error(
    serve: Callable[..., Caller], root: Path
) -> None:
    _write(root, "a.md", _CHAIN)
    call = serve(root)
    for tool, arguments in (
        ("search", {"query": "claim " * 20000}),
        ("nope" * 20000, {}),
        ("check", {"x" * 80000: 1}),
    ):
        answer, failed = call(tool, **arguments)
        assert failed, answer[:100]
    answer, _ = call("search", query="claim " * 20000)
    assert answer.startswith("Error: the answer is longer than 50000 characters")


@needs_sdk
def test_long_warnings_are_cut_with_the_rest(
    serve: Callable[..., Caller], root: Path
) -> None:
    _write(root, "a.md", _CHAIN)
    keys = {f"unknown_key_{i}": 1 for i in range(2000)}
    _write(root, "graph_config.json", json.dumps(keys))
    answer, failed = serve(root)("check")
    assert not failed
    assert answer["total"] == {"warnings": 2000}
    assert 2000 > len(answer["warnings"]) > 0
    assert answer["hint"] == "Only warnings are cut; they are about the config file."


@needs_sdk
@posix_only
def test_notes_and_warnings_stay_beside_many_findings(
    serve: Callable[..., Caller], root: Path, outside: Path
) -> None:
    _write(root, "a.md", _large(1500))
    _write(root, "graph_config.json", '{"one": 1, "two": 2}')
    (root / "out.md").symlink_to(outside / "secret.md")
    answer, _ = serve(root)("check")
    assert len(answer["notes"]) == 1 and len(answer["warnings"]) == 2
    assert answer["total"]["findings"] > len(answer["result"]["findings"]) > 0
    assert not {"notes", "warnings"} & set(answer["total"])


@needs_sdk
@pytest.mark.skipif(sys.platform != "linux", reason="needs a name that is not UTF-8")
def test_a_file_name_that_is_not_utf8_can_be_sent(
    serve: Callable[..., Caller], root: Path
) -> None:
    name = os.fsdecode(b"bad\xff.md")
    _write(root, name, "**Claim (A):** a [-> @claim:no (supports)] é\n")
    call = serve(root)
    _same_as_cli(root, call, "check", {}, [".", "check", "--json"])
    assert call("check")[0]["result"]["findings"][0]["file"] == name
    _write(root, name, "**Claim (A):** a.\n\n**Claim (A):** again.\n")
    answer, failed = call("check")
    assert failed and "bad\\udcff.md" in answer


# ---------------------------------------------------------------------------
# The protocol
# ---------------------------------------------------------------------------

_MODES = ["legacy", "auto"]  # with 'initialize', and with 'server/discover'


@needs_sdk
@pytest.mark.parametrize("mode", _MODES)
def test_the_tools_are_listed_as_read_only_with_closed_schemas(
    root: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    import anyio
    from mcp import Client

    from prosedag import mcp_server

    monkeypatch.chdir(root)
    server = mcp_server.start(str(root), None)

    async def run() -> Any:
        async with Client(server, mode=mode) as client:
            return await client.list_tools(), client.instructions

    listed, instructions = anyio.run(run)
    assert not instructions
    assert [t.name for t in listed.tools] == [
        "check", "search", "show", "ancestors", "descendants", "refs", "export"
    ]
    for tool in listed.tools:
        assert tool.annotations.read_only_hint is True
        assert tool.input_schema["additionalProperties"] is False


@needs_sdk
def test_parameters_defaults_and_values_agree_with_the_cli() -> None:
    """A parameter is an option or an argument of the command: its name, default and
    allowed values are the CLI parser's."""
    from prosedag import mcp_server

    subparsers = next(a for a in _build_parser()._actions if a.dest == "command")
    commands: Any = subparsers.choices
    manifest = {c["name"]: c for c in COMMANDS}
    for name, tool in mcp_server._TOOLS.items():
        schema = tool.definition().input_schema
        actions = {}
        for action in commands[name]._actions:
            flag = action.option_strings[-1] if action.option_strings else action.dest
            actions[flag.lstrip("-").replace("-", "_")] = action
        offered = set(schema["properties"]) - {"document"}
        # What the command has and the tool leaves out: how to print, and for export
        # what belongs to markdown.
        omitted = {"help", "json", "headers", "out_dir"}
        if name == "check":
            omitted.add("format")
        assert offered == set(actions) - omitted, name
        for param in offered:
            spec = schema["properties"][param]
            assert spec["description"], param
            if actions[param].nargs != 0:  # a flag has False, the schema says it
                assert spec.get("default") == actions[param].default, (name, param)
            else:
                assert spec["default"] is False, (name, param)
        required = [p["name"] for p in manifest[name]["positional_args"]]
        assert schema["required"] == required, name
    formats = mcp_server._TOOLS["export"].definition().input_schema["properties"]["format"]
    for value in formats["enum"]:
        assert value in manifest["export"]["description"]


_DOCS = ROOT / "docs" / "agentic_use.md"


def _documented_tools(text: str) -> dict[str, list[str]]:
    """tool -> parameters, from the table under '### Tools'."""
    section = text.partition("\n### Tools\n")[2].partition("\n### ")[0]
    rows = re.findall(r"(?m)^\| `(\w+)` \| ([^|]*) \|", section)
    return {tool: re.findall(r"`(\w+)`", cell) for tool, cell in rows}


@needs_sdk
def test_the_documented_tools_are_the_servers() -> None:
    from prosedag import mcp_server

    served = {
        name: list(tool.definition().input_schema["properties"])
        for name, tool in mcp_server._TOOLS.items()
    }
    assert _documented_tools(_DOCS.read_text(encoding="utf-8")) == served
    text = _DOCS.read_text(encoding="utf-8")
    assert f"{mcp_server.MAX_ANSWER_CHARS:,} characters" in text
    assert f"{mcp_server.MAX_DOCUMENT_BYTES:,} bytes" in text


@needs_sdk
@pytest.mark.parametrize("mode", _MODES)
def test_over_stdio_as_a_client_starts_it(
    tmp_path: Path, root: Path, mode: str
) -> None:
    import anyio
    from mcp import Client, StdioServerParameters

    _write(root, "a.md", _CHAIN)
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "prosedag", "mcp", str(root)],
        cwd=str(tmp_path),
        env={**os.environ, "PYTHONPATH": str(ROOT)},
    )

    async def run() -> Any:
        with anyio.fail_after(60):
            async with Client(params, mode=mode) as client:
                return (
                    await client.call_tool("check", {}),
                    await client.call_tool("check", {"document": ".."}),
                    await client.call_tool("refs", {}),
                )

    check, refused, refs = anyio.run(run)
    assert json.loads(check.content[0].text)["passed"] is True
    assert refused.is_error
    assert json.loads(refs.content[0].text)["result"]["sites"] == 3


@needs_sdk
@pytest.mark.parametrize("mode", _MODES)
def test_calls_run_one_at_a_time_and_a_ping_is_answered(
    root: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    import anyio
    from mcp import Client

    from prosedag import mcp_server
    from prosedag.cli import query

    _write(root, "a.md", _CHAIN)
    monkeypatch.chdir(root)
    server = mcp_server.start(str(root), None)
    report = query._refs_report
    entered, release = threading.Event(), threading.Event()
    running: list[int] = []
    most: list[int] = []

    def slow(ws: Any) -> Any:
        running.append(1)
        most.append(len(running))
        entered.set()
        release.wait(30)
        running.pop()
        return report(ws)

    monkeypatch.setattr(query, "_refs_report", slow)
    answers: list[Any] = []

    async def run() -> None:
        with anyio.fail_after(60):
            async with Client(server, mode=mode) as client:

                async def call() -> None:
                    answers.append(await client.call_tool("refs", {}))

                async with anyio.create_task_group() as group:
                    group.start_soon(call)
                    group.start_soon(call)
                    while not entered.is_set():
                        await anyio.sleep(0.01)
                    if mode == "legacy":  # the newer revision has no ping
                        await client.send_ping()
                    else:
                        await client.list_tools(cache_mode="bypass")
                    await anyio.sleep(0.1)  # time for the second call to overtake
                    release.set()

    anyio.run(run)
    assert [a.is_error for a in answers] == [False, False]
    assert max(most) == 1


# ---------------------------------------------------------------------------
# The command line
# ---------------------------------------------------------------------------

_NEEDS = (
    "Error: the mcp command needs the installed package, Python 3.11 or later and the "
    'mcp extra: pip install "prosedag[mcp] @ git+https://github.com/prosedag/prosedag"'
)


def _one_line_exit(run: Any, line: str) -> None:
    assert (run.returncode, run.stdout, run.stderr.splitlines()) == (1, "", [line])


def test_the_standalone_script_says_what_mcp_needs() -> None:
    _one_line_exit(_run_amalgam("mcp", "."), _NEEDS)


@pytest.mark.skipif(sys.version_info >= (3, 11), reason="the message of Python 3.10")
def test_on_python_3_10_the_package_says_what_mcp_needs() -> None:
    _one_line_exit(_run_package("mcp", "."), _NEEDS)


def test_without_the_sdk_the_package_says_what_mcp_needs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "mcp_types", None)  # its import raises
    _one_line_exit(_run_package_inproc("mcp", "."), _NEEDS)


@pytest.mark.parametrize(
    "args, message",
    [
        (["a.md", "mcp", "."], "mcp takes no document before it: mcp ROOT"),
        (["--parser", "x", "mcp", "."], "mcp takes no --parser"),
        (["mcp"], "the following arguments are required: ROOT"),
    ],
)
def test_usage_errors(args: list[str], message: str) -> None:
    run = _run_package_inproc(*args)
    assert run.returncode == 2 and message in run.stderr


@needs_sdk
@pytest.mark.parametrize(
    "args, line",
    [
        (["mcp", "no_such"], "Error: the root is not a folder: 'no_such'"),
        (["mcp", "a.md"], "Error: the root is not a folder: 'a.md'"),
        (["mcp", ".", "--config", "no.json"], "Error: config file not found: 'no.json'"),
        (["--config", "no.json", "mcp", "."], "Error: config file not found: 'no.json'"),
    ],
)
def test_a_bad_root_or_config_stops_the_start(
    root: Path, args: list[str], line: str
) -> None:
    _write(root, "a.md", _CHAIN)
    _one_line_exit(_run_package(*args, cwd=root), line)


@needs_sdk
def test_an_invalid_config_stops_the_start_with_the_cli_line(root: Path) -> None:
    _write(root, "a.md", _CHAIN)
    _write(root, "bad.json", "{")
    cli = _run_package("--config", "bad.json", "a.md", "check", cwd=root)
    _one_line_exit(_run_package("mcp", ".", "--config", "bad.json", cwd=root), cli.stderr.strip())


# ---------------------------------------------------------------------------
# show
# ---------------------------------------------------------------------------


def _shown(serve: Callable[..., Caller], root: Path, node: str) -> tuple[dict, dict]:
    """The server's answer and the command's object for a cut node of a.md."""
    answer, failed = serve(root)("show", document="a.md", node_id=node)
    assert not failed, answer
    full = json.loads(_cli(root, "a.md", "show", node, "--json")[1])
    assert answer["truncated"] is True
    assert answer["result"]["node"] == full["node"]
    assert "if 'text' is empty, read from 'node.line'" in answer["hint"]
    return answer, full


@needs_sdk
def test_a_long_text_of_show_is_cut_at_whole_lines_inside_a_range(
    serve: Callable[..., Caller], root: Path
) -> None:
    from prosedag import mcp_server

    # One range of 3 lines, then, after a child, one of 4000.
    _write(
        root,
        "a.md",
        "## **Claim (A):** a.\n\nmore\n\n- **Claim (B):** b.\n\n"
        + "".join(f'words "quoted" é of line {n}\n' for n in range(4000)),
    )
    answer, full = _shown(serve, root, "@claim:a")
    text = answer["result"]["text"]
    first, cut = full["text"]
    assert text[0] == first
    kept = text[1]["text"].split("\n")
    assert kept == cut["text"].split("\n")[: len(kept)]
    assert (text[1]["start"], text[1]["end"]) == (7, 7 + len(kept) - 1)
    # The text comes first: a short list gets only what the last whole line leaves.
    assert answer["total"].pop("text") == 3 + 4000
    assert set(answer["total"]) <= {"children", "edges_out"}
    size = len(json.dumps(answer, separators=(",", ":"), ensure_ascii=False))
    assert size > mcp_server.MAX_ANSWER_CHARS - 200


@needs_sdk
def test_show_of_one_huge_line_keeps_no_part_of_it(
    serve: Callable[..., Caller], root: Path
) -> None:
    _write(root, "a.md", "**Claim (A):** " + "word " * 20_000 + "\n")
    answer, _ = _shown(serve, root, "@claim:a")
    assert answer["result"]["text"] == [] and answer["total"] == {"text": 1}


@needs_sdk
def test_show_s_text_gets_the_room_before_many_citations(
    serve: Callable[..., Caller], root: Path
) -> None:
    _write(
        root,
        "a.md",
        "**Claim (A):** a.\n\n"
        + "".join(f"**Claim (N{n}):** n [-> @claim:a (supports)].\n\n" for n in range(900)),
    )
    answer, full = _shown(serve, root, "@claim:a")
    result = answer["result"]
    assert result["text"] == full["text"]
    assert answer["total"] == {"edges_in": 900, "cited_by": 900}
    for key in answer["total"]:
        assert 0 < len(result[key]) < 900
        assert result[key] == full[key][: len(result[key])]


@needs_sdk
def test_show_s_text_gets_more_than_an_equal_share(
    serve: Callable[..., Caller], root: Path
) -> None:
    _write(
        root,
        "a.md",
        "**Claim (A):** a.\n\n"
        + "more words of the claim\n" * 1000
        + "\n"
        + "".join(f"**Claim (N{n}):** n [-> @claim:a (supports)].\n\n" for n in range(900)),
    )
    answer, full = _shown(serve, root, "@claim:a")
    assert answer["result"]["text"] == full["text"]
    assert len(json.dumps(full["text"])) > 50_000 // 3  # edges_in, cited_by and text


@needs_sdk
def test_much_metadata_of_show_is_cut_at_whole_entries(
    serve: Callable[..., Caller], root: Path
) -> None:
    _write(
        root,
        "a.md",
        "**Claim (A):** a.\n\n" + "".join(f"> [meta: k{n}] {'v' * 200}\n" for n in range(300)),
    )
    answer, failed = serve(root)("show", document="a.md", node_id="@claim:a")
    assert not failed, answer
    full = json.loads(_cli(root, "a.md", "show", "@claim:a", "--json")[1])
    assert answer["total"] == {"text": 302, "metadata": 300}
    kept = answer["result"]["node"].pop("metadata")
    whole = full["node"].pop("metadata")
    assert list(kept.items()) == list(whole.items())[: len(kept)]
    assert answer["result"]["node"] == full["node"]
    assert "'[meta: ]' lines" in answer["hint"]


@needs_sdk
def test_a_node_of_show_too_long_for_an_answer_says_where_it_is(
    serve: Callable[..., Caller], root: Path
) -> None:
    _write(root, "a.md", "# T\n\n**Claim (" + "word " * 12_000 + "end):** a.\n")
    node = json.loads(_cli(root, "a.md", "export", "--format", "json")[1])["nodes"][0]
    assert serve(root)("show", document="a.md", node_id=node) == (
        "Error: the answer is longer than 50000 characters even with its lists "
        "empty. The node's own fields, such as its topic or aliases, are too long "
        "for an answer. It is declared in 'a.md', line 3.",
        True,
    )


@needs_sdk
def test_show_of_many_ranges_stays_within_the_limit(
    serve: Callable[..., Caller], root: Path
) -> None:
    from prosedag import mcp_server

    # Each paragraph after a child is a range of its own.
    blocks = "".join(f"- **Claim (N{n}):** n.\n\nback\n\n" for n in range(2000))
    _write(root, "a.md", "## **Claim (A):** a.\n\n" + blocks)
    answer, full = _shown(serve, root, "@claim:a")
    text = answer["result"]["text"]
    assert 500 < len(text) < len(full["text"]) and text == full["text"][: len(text)]
    size = len(json.dumps(answer, separators=(",", ":"), ensure_ascii=False))
    assert size <= mcp_server.MAX_ANSWER_CHARS


@needs_sdk
def test_the_metadata_of_show_gives_way_to_its_text(
    serve: Callable[..., Caller], root: Path
) -> None:
    value = "v" * 200
    _write(
        root,
        "a.md",
        "**Claim (A):** a.\n\n"
        + "".join(f"> [meta: k{n}] {value}\n" for n in range(300))
        + "\nend\n",
    )
    answer, failed = serve(root)("show", document="a.md", node_id="@claim:a")
    assert not failed
    # Neither fits whole, and nearly all of the room goes to the text.
    text, metadata = answer["result"]["text"], answer["result"]["node"]["metadata"]
    assert len(text[0]["text"]) > 40_000
    assert len(json.dumps(metadata)) < 5_000
    assert answer["total"] == {"text": 304, "metadata": 300}



@needs_sdk
def test_check_names_the_files_without_nodes(
    serve: Callable[..., Caller], root: Path
) -> None:
    _write(root, "ws/a.md", _CHAIN)
    _write(root, "ws/plain.md", "# Plain\n\nNo node here.\n")
    answer, failed = serve(root)("check", document="ws")
    assert not failed and answer["passed"]
    assert answer["result"]["files_without_nodes"] == ["ws/plain.md"]
