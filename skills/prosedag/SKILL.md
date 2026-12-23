---
name: prosedag
version: 0.2.0
description: Annotate, audit, lint, and query structured Markdown dependency graphs with proseDAG. Use when converting plain prose (ADRs, specs, postmortems, safety cases, plans) into proseDAG Markdown, validating documents or multi-file workspaces for causal cycles, orphans, or dangling references, or querying ancestors, descendants, reasoning chains, and citation indexes.
---

# proseDAG

proseDAG is a deterministic Markdown-to-DAG compiler and graph runtime. **You are the tagger; `prosedag` is the compiler.** Never rely on prose rules or text `grep` to verify graph structure—always run the CLI.

## CLI Invocation

Use whichever runner is available in the environment:

```bash
prosedag <doc-or-dir> [--config PATH] <command>
# or without package install:
python3 -m prosedag <doc-or-dir> [--config PATH] <command>
python3 standalone/prosedag_cli.py <doc-or-dir> [--config PATH] <command>
```

Discover the exact CLI contract at runtime with `prosedag --schema`.

## Core Commands

| Task | Command |
|---|---|
| Audit structure (cycles, orphans, dangling edges/refs) | `prosedag <target> check --json` |
| Findings as SARIF 2.1.0, for code scanning and editors | `prosedag <target> check --format sarif` (also `lint --format sarif`) |
| Lint near-miss syntax & untyped-arrow hints | `prosedag <target> lint --strict-lint` |
| Inspect citation resolution (never use `grep` for IDs) | `prosedag <target> refs --json` |
| Find a node by its words (ID, aliases, topic, lead sentence) | `prosedag <target> search "<words>" [--type TYPE] [--limit N] --json` |
| Trace upstream dependencies | `prosedag <target> ancestors <node-id> [--depth N] [--relation NAME] [--json]` |
| Trace downstream blast radius | `prosedag <target> descendants <node-id> [--depth N] [--relation NAME] [--json]` |
| See what an edit did to the graph and to which nodes' text | `prosedag diff <old> <new> --json` |
| Find longest causal reasoning chain | `prosedag <target> chain` |
| List all directed edges / node IDs | `prosedag <target> edges` |
| Export graph (`mermaid` or `json`) | `prosedag <target> export --format json` |
| Plain Markdown without the proseDAG syntax | `prosedag <file> export --format markdown` (a folder: add `--out-dir <new-dir>`; `--headers drop` removes headers) |

`--config` auto-discovers `graph_config.json` in the current directory and falls back to the packaged default ontology if omitted.

## Workflow: Annotating Prose into proseDAG Markdown

1. **Bind the ontology first.** Inspect the active `graph_config.json` (or `--config` file) before writing. Emit only configured `types`, `qualifiers`, and `relations`. Nothing outside them fails `check`: a header with an unconfigured type is plain prose (no node, exit `0`, so compare the node count `check` reports with your plan), and an unconfigured relation still gives its edge (`lint` warns `W_UNKNOWN_RELATION`).
2. **Apply the sparsity threshold.** Annotate a sentence only if removing it would disconnect or invalidate a downstream node. Leave background, framing, and narrative prose as plain Markdown.
3. **Keep topics short and deterministic.** Use 2–4 words (<30 characters) in `**Type (Topic):**` so canonical IDs (`@type:slug`) never hit word-boundary truncation. Assign short aliases with a prefix per document (`[@AUTH-DEC-01]`) to hub nodes and to cited nodes with non-English topics; aliases are ASCII only, and aliases and IDs are shared by the whole workspace. Only the `a-z0-9` part of a topic makes the ID: when a topic has any, that part must be unique.
   - A declaration starts its block: put a clause label after the colon and declare a table's rule above the table.
4. **Separate edges from references.**
   - Causal/dependency edge: `[-> @target (relation)]` at the end of the node's prose, or `> [edge: relation] -> [file#]@target` on a line of its own; both reach other sections and files.
   - Non-edge reference ("see also"): `[ref: @target]` (never write an untyped arrow `[-> @target]`).
   - Node metadata: `> [meta: key] value` (adds no edge or ref).
   - Exception to a rule: its own node with `[-> @rule (qualifies)]`, so `ancestors @rule` lists it. Write it beside the rule, never nested under it (`E_CYCLE` with an exception to an exception).
   - Rule for a whole section: cite the typed heading's node, and let no nested node cite it. `ancestors @section` omits a node that cites only a child, so also run `ancestors` on each node written inside the section.
5. **Run the deterministic validation loop.** Execute `check --json` and `lint --strict-lint` after every edit:
   - Exit `0`: graph is structurally sound and acyclic.
   - Exit `1`: read `findings` (`E_CYCLE`, `E_ORPHAN_NODE`, `E_ORPHAN_EDGE`, `E_TARGET_NOT_FOUND`, etc.) and `lint` warnings (`W_*`) or hints (`H_UNTYPED_ARROW`), fix the Markdown, and re-run until exit `0`.

   After editing an annotated document, compare it with a copy taken before the edit (`prosedag diff <old> <new>`): check `cited_by` of removed and renamed nodes, `detached`, and `text_changed_edges_not` (the words of the node changed, its edges did not: check that they still hold). `diff` takes no document before it, always exits `0` for two versions that compile, and does not show the changed words.

## Workflow: Querying an Existing Workspace

Instead of reading every document to answer dependency questions:
1. Run `prosedag <dir> search "<words>"` to locate exact canonical IDs (`edges` and `refs --json` list them all). Words are matched whole, with no stemming.
2. Run `ancestors <id>`, `descendants <id>`, or `chain` to retrieve the exact reachable subgraph. On a large graph, add `--depth N` or `--relation NAME` (repeatable) to `ancestors` and `descendants`; `--json` gives each node's file, line, distance and the edge that reached it.
3. Trust `check` and `refs --json` over text search—derived canonical IDs (`@type:slug`) do not appear verbatim on declaration lines.

## Trust Boundaries

- proseDAG validates **structural graph invariants** (syntax, ID resolution, causal acyclicity, orphans, metadata schema). It does **not** verify factual truth, semantic soundness of prose, or execute external code.
- Untyped headings (`# Section`) delimit lexical scope only and never become graph nodes.

## References

- For all 8 syntactic forms (F1–F8), ScopeStack rules, ID slugification, and `graph_config.json` schema, read `references/syntax_cheatsheet.md`.
- For the 4-pass prose-to-proseDAG transduction protocol and common diagnostic fixes, read `references/annotation_protocol.md`.
