<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/header-dark.svg">
    <img src="docs/assets/header-light.svg" alt="proseDAG" width="420">
  </picture>
</p>

<p align="center">Dependency graphs from structured Markdown</p>

<p align="center">
  <a href="#quickstart">Quickstart</a> &nbsp;·&nbsp;
  <a href="#docs">Docs</a> &nbsp;·&nbsp;
  <a href="docs/specification.md">Specification</a> &nbsp;·&nbsp;
  <a href="CONTRIBUTING.md">Contributing</a> &nbsp;·&nbsp;
  <a href="LICENSE">License</a>
</p>

> [!NOTE]
> **Maintenance mode.** proseDAG gets bug fixes, but no new features for now. The [experiments](https://github.com/prosedag/prosedag-experiments) have not shown that the graphs help. See [open problems](https://github.com/prosedag/prosedag-experiments/blob/main/OPEN_PROBLEMS.md).

Turns structured markdown documents into a directed acyclic graph (DAG) and runs graph analysis against their dependency structure: cycles, orphans, longest chain, ancestor/descendant blast radius, typed edge list, and citation index.

## Syntax at a glance

Write standard markdown; proseDAG turns bold `**Type (Topic):**` labels into typed nodes, nested lists into containment edges, and `[→ @target (rel)]` into typed edges:

```markdown
# Architecture

**Decision (Auth):** Migrate to OAuth2 tokens [→ @requirement:compliance (satisfies)].

- **Requirement (Compliance):** Must enforce MFA across all active sessions.
- **Risk (Session Invalidation):** Existing v1 cookies will be revoked.
  - **Mitigation (Grace Period):** Keep v1 cookies valid for 14 days.
```

An arrow always means an edge. A reference that adds no edge, only a record in the citation index, is written `[ref: @target]`; the arrow with no relation (`[→ @target]`) is the older form of the same reference, still valid, and `lint` hints toward `[ref: ...]`.

## Install

```bash
# Option A: The tagged release, to use the tool (CLI command `prosedag`)
pip install git+https://github.com/prosedag/prosedag@v0.4.2

# Option B: Editable install from a checkout, to change the code
pip install -e .

# Option C: Single-file runner from a checkout (no package install required)
pip install "markdown-it-py>=3.0"
python standalone/prosedag_cli.py samples/argument.md check
```

Python 3.10+.

> **Contributors:** see [CONTRIBUTING.md](CONTRIBUTING.md), and run `python scripts/build_amalgam.py` after modifying package source to regenerate `standalone/prosedag_cli.py`.

## Quickstart

The examples use files of this repo, so run them in a checkout.

```bash
prosedag samples/argument.md check
# === Audit (15 nodes, 12 edges) ===
# Cycles:        [PASS] 0
# Orphans:       [PASS] 0
# Citations:     [INFO] 8 sites, 8 resolved (refs --json lists each)

# Exits 0 on a clean pass, 1 on causal cycles, isolated nodes (orphans), dangling edges,
# orphan edges (no source node), ambiguous targets, provenance mismatches,
# dangling refs (workspace mode) or, under --strict-qualifiers, unknown
# qualifiers, or, under --strict-metadata, unknown metadata keys and
# invalid metadata values — drop directly into CI

# workspace: audits all .md files in a directory
prosedag samples/workspace/ --config samples/workspace/graph_config.json check

prosedag samples/argument.md chain          # longest reasoning path
prosedag samples/argument.md edges          # all typed directed edges
prosedag samples/argument.md check --json   # machine-readable output
prosedag --schema                       # full CLI contract as JSON
prosedag --version                      # the version of the tool
```

## CLI reference

```
prosedag [--schema] [--version]
prosedag <document|directory> [--config PATH] [--parser MODULE] <command>
prosedag diff OLD NEW [--config PATH] [--parser MODULE] [--json]
prosedag mcp ROOT [--config PATH]
```

| Command | Output |
|---|---|
| `check` | Node/edge counts, cycle check (causal edges; flow cycles are listed as `[INFO]` and never fail), orphan check, dangling edge check, and an informational citation count (`Citations:` line, `citations` key in `--json`; never a failure). Pass a directory for multi-file workspace audit: it then also names the files that have no node (`Files without nodes:`, at most 10 paths; `files_without_nodes` in `--json` has all; never a failure). `--json` for structured output; `--format sarif` for [code scanning](#github-code-scanning). |
| `cycles` | DAG acyclicity test on causal edges — exits 1 if a cycle is found; flow cycles are listed as allowed |
| `chain` | Longest reasoning path over causal edges (nodes in topological order; ties go to the smallest node-ID sequence) |
| `edges` | All typed directed edges |
| `refs [--json]` | Citation index — every `[ref: target]` reference (and every citation, typed or older untyped) with source and line; a target that resolves to no declared node ends in `[unresolved]`, and a row with N sites naming the wrong file or a file not compiled ends in `[N unresolved]`. `--json` lists each site with the declared node its target resolves to |
| `search "<words>" [--type TYPE] [--limit N] [--json]` | Nodes that match the words, best first, over ID, aliases, topic and lead sentence; an exact ID or alias comes first. One line each: ID, aliases, `file:line`, lead sentence |
| `show <id> [--json]` | One node: its text as the source lines that are its own, with line numbers, its children, its edges in and out with where each is written, and every place that cites it |
| `ancestors <id> [--depth N] [--relation NAME] [--json]` | All nodes that reach `<id>` upstream. `--depth` stops after N steps, `--relation` (repeatable) follows only those relations, and `--json` gives each node's place, distance and the edge that reached it |
| `descendants <id> [--depth N] [--relation NAME] [--json]` | All nodes reachable downstream from `<id>`, with the same options |
| `export [--format FORMAT]` | Export graph: `mermaid` (default), `json`, or registered plugin. `markdown` writes the documents as [plain Markdown](docs/agentic_use.md#clean-markdown-export) without the proseDAG syntax (`--headers keep\|drop`, `--out-dir DIR`) |
| `diff OLD NEW [--json]` | What changed in the graph between two files or two directories: nodes and edges, changed text, new text outside every node, who cited a removed or renamed node, what has a path to a changed one, new cycles. It takes no `<document>` before it |
| `mcp ROOT` | The graph queries for an agent without a shell, over the Model Context Protocol: an [MCP server](docs/agentic_use.md#mcp-server) that reads only inside `ROOT`. It needs Python 3.11 or later and the `mcp` extra, and takes no `<document>` before it |
| `lint [--strict-lint] [--format sarif]` | Advisory near-miss warnings for the default grammar (e.g. a misspelled type, a missing colon), and hints (`H_` codes: `H_UNTYPED_ARROW` for an arrow reference such as `[→ @a]`, with the `[ref: @a]` to write instead); the summary counts them apart (`N warning(s), M hint(s)`); `--strict-lint` exits 1 on any warning and ignores hints; `--format sarif` writes the findings as SARIF 2.1.0 |

Node IDs match the `@type:slug` syntax from the document (e.g. `@decision:auth`, `@argument:compliance`). Run `prosedag <doc> edges` to see all IDs in a graph.

`--config` auto-discovers `graph_config.json` in the current directory; falls back to the packaged config (`prosedag/parsers/graph_config.json`) if omitted. The config key `relation_classes` classes a relation `flow` (default `causal`) so that loops through it are allowed; see [the syntax guide](docs/syntax_guide.md).

`diff` compares two paths. To compare with another revision, check that revision out beside your work (`diff` does not run `git`, and has no `--base` option):

```bash
git worktree add ../before origin/main
prosedag diff ../before/docs docs
git worktree remove ../before
```

`diff` compares type, qualifier, topic, aliases, parent, file, metadata, edges and the text of each node. A `[ref: @target]` or untyped citation is no edge, so adding or removing one is not reported; it only counts for who cited a removed or renamed node, and `check` finds the citations that are broken. A node whose words changed is a changed node with the field `text`; `diff` does not show the words, so use a text diff for that. It also lists the nodes whose text changed while no edge from or to them did: those edges may be out of date. The text of a node is what the scope rules give it (S15 [data-model]); citations, `[edge: ]` and `[meta: ]` lines, HTML comments and line wraps are no change of text. With a `--parser` that records no text digest, the text is reported as not compared. A node that only moved to other lines is no change. Text outside every node that is in NEW and not in OLD, new or reworded, is listed with its file and line (`text_outside_nodes` in `--json`), so that an addition with no annotation is not missed. The unit is a block, such as a paragraph or a table, so a paragraph that a blank line splits in two is listed. Removed text of that kind is not listed, headings, code blocks and front matter do not count, and `changed` does not count it. With another `--parser` it is not compared. A removed and an added node are one renamed node when they share a name (an alias, or the old ID kept as an alias); otherwise when they have the same type, parent and edges (at least one edge), and no other removed or added node does. The lists of nodes with a path to a changed node (in NEW) or a removed node (in OLD) follow causal edges only, and give each indirect node once, under the nearest changed or removed node. `diff` is no gate: it exits 0 when both versions compile, changed or not. A document named `diff` is written `./diff`, and one named `mcp` is written `./mcp`.

`--parser` swaps the Markdown parser for any module exporting `parse(doc_path, config=None) -> GraphIR`. `lint` checks the default grammar only, so `lint` with a non-default `--parser` is an error (exit 1), and so is `check` with `--strict-qualifiers` or `--strict-metadata`.

### GitHub code scanning

`check --format sarif` and `lint --format sarif` write the findings as SARIF 2.1.0, which GitHub code scanning and editors show at each line. File names are relative to the current directory, so run the command from the root of the repository. `check` exits 1 when it has findings, so the upload step must run after a failed step:

```yaml
name: proseDAG
on: [push, pull_request]
permissions:
  contents: read
  security-events: write
  actions: read # only needed in a private repository
jobs:
  check:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: actions/setup-python@v7
        with:
          python-version: "3.12"
      - run: pip install git+https://github.com/prosedag/prosedag
      - run: prosedag docs/ check --format sarif > prosedag.sarif
      - uses: github/codeql-action/upload-sarif@v4
        if: always()
        with:
          sarif_file: prosedag.sarif
```

## Architecture

Three layers, one shared type:

```
parsers/markdown_parser.py   reads document → emits GraphIR
              ↓
         GraphIR (ir.py)     the shared boundary type
              ↓
           engine.py         pure graph algorithms, no markdown awareness
              ↓
        cli/query.py         wires parse → build → command, no logic
```

Any module exporting `parse(doc_path, config=None) -> GraphIR` is a valid parser. GraphIR's fields are in [docs/extension_guide.md](docs/extension_guide.md#graphir--the-shared-boundary). The package's file tree and dependency directions are in [docs/architecture.md](docs/architecture.md#file-layout).

## Docs

- **[Getting started](docs/getting_started.md)** — configure `graph_config.json` for your own vocabulary
- **[Syntax reference](docs/syntax_reference.md)** — the syntax forms the default parser understands
- **[Authoring guide](docs/syntax_guide.md)** — custom ontology design with end-to-end walkthrough
- **[Specification](docs/specification.md)** — the normative language: grammar, IDs, containment, config contract
- **[Agent annotation guide](docs/agent_annotation_guide.md)** — a prompt for converting plain prose into annotated Markdown
- **[Extension guide](docs/extension_guide.md)** — GraphIR contract, custom parsers, output formatters, single-file variant
- **[Agentic use](docs/agentic_use.md)** — tool-calling loops, graph-filtered RAG, self-correction patterns
- **[Architecture](docs/architecture.md)** — layer contracts, data-flow diagram, defensive design
- **[Testing](docs/testing.md)** — running and listing the tests, fixture frontmatter and notes
- **[Code audit criteria](docs/code_audit_criteria.md)** — adversarial review protocol (R1–R13, P1–P8) and enforcement status
- **[Roadmap](docs/roadmap.md)** — what is planned, in which order, and what stays out
- **[Changelog](CHANGELOG.md)** — what each version contains, what may change and the known limits
