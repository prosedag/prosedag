# Extending proseDAG

## GraphIR — the shared boundary

`GraphIR` is the only type both parsers and the engine import. It is the interchange format between all layers.

```python
@dataclass
class NodeAttr:
    type: str          # semantic type: "Decision", "Claim", "Risk", …
    topic: str
    lead_sentence: str
    qualifier: str | None
    aliases: list[str]
    parent_id: str | None
    children_ids: list[str]
    line: int
    source_file: str
    extra: dict        # parser-specific metadata
    metadata: dict[str, str]  # F7 [metadata-line] key -> value, as written (S18 [metadata-grammar])
    text_digest: str | None   # "v1:" and a digest of the node's text (S15 [data-model]); None if not recorded

@dataclass
class GraphIR:
    nodes: Set[str]                           # declared content node IDs — the graph contract
    edges: List[Tuple[str, str, str]]         # (source_id, target_id, relation)
    attrs: Dict[str, NodeAttr]                # optional display metadata for CLI output
    refs:  Dict[str, List[Tuple[int, str]]]   # citation_target → [(line, source_node)]
    cross_edges: List[Tuple[str, str, str]]   # the subset of edges written as F6 [cross-boundary-edge] blocks
    relation_classes: Dict[str, str]          # relation → "causal" or "flow" (S17 [causal-acyclicity]); unnamed = causal
    superseded: List[Tuple[str, str, str]]    # (parent, child, relation) containment candidates an explicit edge discarded
    edge_sites: List[Tuple[str, str, str, int]]  # (source, target, relation, line) of each written edge, repeats kept
```

`nodes` and `edges` are the only required fields. The engine reads them and `relation_classes`, which is optional: an IR without it has only causal edges. `attrs`, `refs`, `cross_edges` and `edge_sites` may be left empty or omitted. A parser that wants flow edges fills `relation_classes` from its own config; cycle checks, `chain` and topological order then ignore the edges whose relation it classes `flow` (S17 [causal-acyclicity]). `attrs` is populated by the parser for human-readable CLI output — a minimal parser can leave it empty. `refs` is the citation index: every inline citation, `[ref: target]` (the reference form, which adds no edge), the older untyped arrow `[→ target]` (same meaning; `lint` hints toward `[ref:]`) and typed `[→ target (rel)]`, records its target there. A `[ref:]` or untyped citation creates no edge; a typed one also adds an edge to `edges`. Cross-boundary blocks are not recorded in `refs`.

The keys of `attrs` are not the node list. A formatter or other consumer loops over `nodes` and looks each ID up in `attrs`. A node may have no entry, and `attrs` may have keys that are not in `nodes`. The default Markdown parser adds an entry under each alias that repeats the entry of a node that declares it, so a loop over `attrs` can count an aliased node more than once. A parser may also put display metadata there for a vertex that is not declared.

Node IDs and aliases are opaque strings, and they may contain `#`. A target written `file.md#@id` is file-qualified, but a target equal to a declared node ID, or to an alias exactly one node declares (such as `spec#intro`), binds whole to that node, before any `#` file-qualifier split. The default Markdown grammar's node IDs and aliases never contain `#`. The source it writes for an edge that has no source node, `<path>:root` (EC1 [root-level-citation]), does when the document path contains `#`. Binding takes an edge's source whole when it names a declared node (its ID, or an alias exactly one node declares; an alias two nodes declare binds nothing). Otherwise it cuts the source at a `#` file qualifier only when what follows is a declared node ID: `file.md#@id` binds, `file.md#@ALIAS` as a source does not (as a target it does). A source that names no declared node keeps its written form stripped of surrounding whitespace, so a root source is shown whole (`x#y/t.md:root` stays `x#y/t.md:root` in `edges`, `chain`, `ancestors`, the exports and `check`, its `Orphan edges:` line and `check --json` included).

An alias may not equal another node's canonical ID, and a node whose alias is the ID of another declared node stops the run with a fatal `E_DUPLICATE_NODE_ID` (exit 1). An alias in canonical form, such as `@claim:d`, is valid while no node owns that ID, and a target written with it binds to the node that declares it, when exactly one node does.

`source_file` should be the `doc_path` the parser received, unchanged: the CLI maps that path to the file's path from the workspace root (for a single document, its file name) and matches file parts against it (EC6 [file-qualified-citation]); any other value is matched as recorded, so its findings can depend on how the path was typed.

`extra` holds parser-specific data and stays free-form, except that its dict keys must be str. The JSON export writes a value JSON cannot hold as a string: a set as its items' `repr` forms, sorted, in braces, and any other value, such as a date, as the string `str` makes of it. `metadata` holds the F7 [metadata-line] values of the node, key to value as written (S18 [metadata-grammar]); the default Markdown parser fills it, and a third-party parser may fill it too. The engine does not read it. The JSON export writes it for every node, with sorted keys.

`text_digest` is what `diff` compares to see that the words of a node changed. The default Markdown parser records it (S15 [data-model], *Text digest*). A third-party parser may leave it `None`, and `diff` then reports the node's text as not compared. A parser that records it should give its own scheme a version prefix, such as `x1:`, because `diff` compares two digests only when their prefixes are equal.

`cross_edges` lists the edges that were written as cross-boundary blocks (`> [edge: rel] -> target`). It is a subset of `edges`, so every such edge also appears in `edges`. A parser that leaves it empty still works, but `check` then reports every orphan edge as a typed edge rather than as a cross-boundary edge (EC1 [root-level-citation]).

`edge_sites` says where each edge is written: one `(source, target, relation, line)` entry for each target of a typed citation and for each cross-boundary block line, with the endpoints spelled as in `edges`, repeats kept, and none for a containment edge. The line is a positive int, 1-based; the file is the source node's `source_file`. `check` puts it on a `Dangling edges:` line and in the `file` and `line` of the `--json` finding, the lowest line when an edge is written more than once; the `--json` findings for cycles, orphan edges, ambiguous aliases and provenance use it too. For a dangling edge with no entry, `check` takes a line from `refs` only when it is certain, and otherwise gives none (`file` and `line` are `null`). A cycle or an orphan edge with no entry has a `null` `line`. Every `--json` finding has `file` and `line`: a node's place is the `source_file` and `line` of its `attrs` entry, `null` when unset. Without `edge_sites`, `check` cannot tell a containment edge from a written one, so it gives it no line either. A parser that leaves `cross_edges` empty too may then get the location of another citation of the same target. The JSON export writes the list with bound endpoints.

`superseded` matters only in a workspace (S9 [supersession]). A parser that discards a containment edge because an explicit edge joins the parent and the child may list that candidate here, as `(parent, child, relation)`. The workspace merge commits it again when no explicit edge still joins the two after binding over all files, for example because a second file declares the alias the citation used. A parser that leaves it empty works as before. No export holds it.

In the JSON export too, loop over `nodes` and look each ID up in `attrs`: the export writes every `attrs` entry, alias keys included.

JSON form (from `prosedag doc.md export --format json`, trimmed to one node):

```json
{
  "nodes": ["@invariant:idempotency", "@service:billing-worker"],
  "edges": [
    ["@service:billing-worker", "@invariant:idempotency", "constrains"]
  ],
  "attrs": {
    "@service:billing-worker": {
      "type": "Service",
      "topic": "Billing Worker",
      "lead_sentence": "Consumes order-events and charges credit cards.",
      "qualifier": null,
      "aliases": [],
      "parent_id": null,
      "children_ids": ["@invariant:idempotency"],
      "line": 13,
      "source_file": "architecture.md",
      "extra": {},
      "metadata": {},
      "text_digest": "v1:485cb03255a49947"
    }
  },
  "refs": {
    "@invariant:idempotency": [[6, "@service:order-gateway"]]
  },
  "cross_edges": [],
  "relation_classes": {},
  "edge_sites": [
    ["@service:order-gateway", "@invariant:idempotency", "enforces", 6]
  ]
}
```

---

## Writing a custom parser

Create any module that exports a single `parse` function with this signature:

```python
# myproject/parsers/asciidoc_parser.py
from prosedag.ir import GraphIR, NodeAttr

def parse(doc_path: str, config=None) -> GraphIR:
    ir = GraphIR()

    # Minimum viable: only nodes and edges are required by the engine.
    ir.nodes.add("@argument:example")
    ir.nodes.add("@claim:central-thesis")
    ir.edges.append(("@claim:central-thesis", "@argument:example", "supports"))

    # attrs is optional — needed only for human-readable CLI output.
    ir.attrs["@argument:example"] = NodeAttr(
        type="Argument",
        topic="example",
        lead_sentence="First sentence of the argument body.",
        line=10,
    )

    return ir
```

Pass it at runtime — no registration or base class required:

```bash
prosedag doc.adoc --parser myproject.parsers.asciidoc_parser check
```

The module must be importable: installed, or on `PYTHONPATH`. `prosedag` and `standalone/prosedag_cli.py` do not search the current directory; `python -m prosedag` does. For an `asciidoc_parser.py` in the current directory:

```bash
PYTHONPATH=. prosedag doc.adoc --parser asciidoc_parser check
python -m prosedag doc.adoc --parser asciidoc_parser check
```

`parse()` may return any object with the `GraphIR` fields above; its class does not matter. `nodes` must be a set of str, and `edges` a list of `(source, target, relation)` tuples with str endpoints and a hashable relation. `attrs`, `refs` and `relation_classes`, when set, are dicts; `cross_edges` and `superseded` are lists of edges, and `edge_sites` is a list of `(source, target, relation, line)` tuples. If one of these is wrong, the CLI prints `Error: --parser '<module>' did not return a GraphIR: <reason>` and exits 1. The values inside `attrs` and `refs` are not checked. Exceptions raised inside `parse()` propagate, except the package's `ConfigError`, `DuplicateNodeError` and `NestingLimitError` (content nested too deeply to be read): the CLI prints their message and exits 1.

The engine and CLI are entirely unchanged; only the parser is swapped. Every graph command takes `--parser`, except `export --format markdown`, which needs the source positions of the default grammar and is an error (exit 1) with another parser. `lint` checks the default Markdown grammar only: it accepts `--parser` only when it names the default parser (`prosedag.parsers.markdown_parser`), and `lint` with any other `--parser` is an error (exit 1). `check --strict-qualifiers` and `check --strict-metadata` run the same scanner, so the same rule applies to them.

---

## Documents that you cannot edit

Some documents belong to someone else, or must stay exactly as published. You can use proseDAG with them in two ways.

### An annotated copy

This is the default. Copy the documents and annotate the copy. It needs no code, and every command works.

Run `prosedag <copy> export --format markdown --headers drop` and compare the result with the original. Some differences can remain when you only added annotations. A header above a table can stay as a bold label. Where the text would otherwise read differently, a label or a backslash stays. A bold label that you turned into a header is dropped. See [Clean Markdown export](agentic_use.md#clean-markdown-export). For a folder, add `--out-dir <new-dir>`.

When the original changes, export the copy in the same way. Compare that export with the new original. Carry the differences over to the copy by hand.

### A sidecar file

A sidecar file lists the nodes and edges beside the documents. A small `--parser` module reads it. This suits documents that change often, because there is no copy to keep up to date.

Put `graph.json` in the folder of the documents. It names each file by its path from that folder, and ties each node to a heading line:

```json
{
  "access.md": [
    {"id": "@requirement:badge", "heading": "# Access", "edges": [["@requirement:escort", "depends_on"]]}
  ],
  "visitors.md": [
    {"id": "@requirement:escort", "heading": "# Visitors", "edges": []}
  ]
}
```

Save this as `sidecar_parser.py` beside that folder:

```python
import json
import re
from pathlib import Path

from markdown_it import MarkdownIt

from prosedag.ir import GraphIR, NodeAttr
from prosedag.parsers.markdown_parser import ConfigError


def parse(doc_path, config=None):
    doc = Path(doc_path).resolve()
    root = next((d for d in doc.parents if (d / "graph.json").is_file()), None)
    if root is None:
        raise ConfigError(f"no graph.json above {doc_path}")
    nodes = []
    for name, entries in json.loads((root / "graph.json").read_text(encoding="utf-8")).items():
        if not (name.endswith(".md") and (root / name).is_file()):
            raise ConfigError(f"graph.json: no .md file '{name}'")
        if (root / name).resolve() == doc:
            nodes += entries
    text = doc.read_text(encoding="utf-8-sig")
    # Blank the YAML front matter, so that a comment in it is not read as a heading.
    text = re.sub(r"\A---[ \t]*\n(.*\n)*?---[ \t]*\n", lambda m: "\n" * m[0].count("\n"), text)
    lines = text.split("\n")
    headings = [t.map[0] for t in MarkdownIt().parse(text) if t.type == "heading_open"]
    ir = GraphIR()
    for node in nodes:
        found = [i + 1 for i in headings if lines[i] == node["heading"]]
        if len(found) != 1:
            raise ConfigError(f"graph.json: {doc.name} must have the heading '{node['heading']}' once")
        if node["id"] in ir.nodes:
            raise ConfigError(f"graph.json: {doc.name} declares '{node['id']}' twice")
        ir.nodes.add(node["id"])
        ir.attrs[node["id"]] = NodeAttr(
            type="Requirement", topic=node["heading"].lstrip("# "), lead_sentence="",
            line=found[0], source_file=doc_path,
        )
        for target, relation in node["edges"]:
            ir.edges.append((node["id"], target, relation))
            ir.edge_sites.append((node["id"], target, relation, found[0]))
    return ir
```

With the documents in `policy/`, run:

```console
$ PYTHONPATH=. prosedag policy --parser sidecar_parser ancestors @requirement:escort
Ancestors of @requirement:escort: ['@requirement:badge']
```

The parser stops with an error and exit code 1 when `graph.json` does not fit a document that it reads:

| What happened | Message |
|---|---|
| A heading was renamed or removed | `Error: graph.json: visitors.md must have the heading '# Visitors' once` |
| A heading now stands twice in a file | the same message |
| A file was renamed or deleted | `Error: graph.json: no .md file 'visitors.md'` |
| A name is not a `.md` file | `Error: graph.json: no .md file 'visitors.txt'` |
| One `id` stands twice for a file | `Error: graph.json: access.md declares '@requirement:badge' twice` |
| A document has no `graph.json` in its folder or above | `Error: no graph.json above policy/access.md` |

Do not replace these errors with a skip. A skipped node is gone from the graph, and `check` can still pass.

Run `check` on the whole folder. With one file or a subfolder as the target, the headings of the other files are not checked.

A document that `graph.json` does not name has no nodes. This is allowed. Name each file only once, because JSON keeps only the last of two equal keys.

The parser looks for `graph.json` in the folder of the document, then in each folder above it. It takes the first one that it finds, so keep one `graph.json` for each set of documents. A copy of `policy/` carries its own `graph.json`, so `diff` can compare two versions:

```bash
PYTHONPATH=. prosedag diff policy new/policy --parser sidecar_parser
```

The example records no `text_digest`. `diff` therefore reports the text of each node as not compared; [the paragraph on `text_digest`](#graphir--the-shared-boundary) says how a parser records it.

A sidecar cannot do everything that the default grammar does:

- `lint`, `export --format markdown`, `check --strict-qualifiers` and `check --strict-metadata` refuse another parser.
- `show` gives no text for a node, because the parser records none.
- The single-file script runs this parser only where the package `prosedag` can also be imported. Without it, the script prints `Cannot import parser 'sidecar_parser': No module named 'prosedag'`.

---

## Single-file variant

`standalone/prosedag_cli.py` is a standalone version of the full stack. Every layer — IR, config, parser, linter, engine, formatters, manifest, CLI — is concatenated into one file with no internal imports.

Use it when package structure is inconvenient: online AI code runners, quick CI scripts, or environments where only a single file can be pasted.

```bash
python standalone/prosedag_cli.py document.md check
python standalone/prosedag_cli.py document.md chain
python standalone/prosedag_cli.py document.md export --format mermaid
```

Requires only `markdown-it-py`. No `pip install -e .`, no `__init__.py`, no relative imports.

The file has twelve clearly labelled sections (`# ── 1. IR` through `# ── 12. CLI`) that mirror the package layout. `GraphIR` is the seam between section 2 (parser) and section 5 (engine). The file is generated by `scripts/build_amalgam.py`; edit the package, not the file.
