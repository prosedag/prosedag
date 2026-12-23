---
name: prosedag
version: 0.3.0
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
| Read one node: text, edges and who cites it | `prosedag <target> show <node-id> [--json]` |
| List the nodes with a path to a node | `prosedag <target> ancestors <node-id> [--depth N] [--relation NAME] [--json]` |
| List the nodes a node has a path to | `prosedag <target> descendants <node-id> [--depth N] [--relation NAME] [--json]` |
| See what an edit did to the graph and to which nodes' text | `prosedag diff <old> <new> --json` |
| Find longest causal reasoning chain | `prosedag <target> chain` |
| List all directed edges / node IDs | `prosedag <target> edges` |
| Export graph (`mermaid` or `json`) | `prosedag <target> export --format json` |
| Plain Markdown without the proseDAG syntax | `prosedag <file> export --format markdown` (a folder: add `--out-dir <new-dir>`; `--headers drop` removes headers) |

`--config` auto-discovers `graph_config.json` in the current directory and falls back to the packaged default ontology if omitted. It does not find a config beside the documents from elsewhere; a warning names that file.

`prosedag mcp ROOT` (needs the `mcp` extra) serves `check`, `search`, `show`, `ancestors`, `descendants`, `refs` and `export` as MCP tools, with the `graph_config.json` of `ROOT` unless `--config` is given; `lint`, `diff` and the edit need a shell or the client's own tools.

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

   To change a document that is already annotated, follow the path below.

## Workflow: Reading and Changing a Workspace

Run the steps in this order. To only answer a question, stop after step 3. `<target>` is the file or folder. If a warning names the `graph_config.json` of `<target>`, add `--config <that file>` right after `prosedag` in every command of the path, `diff` too.

1. **Find.** `prosedag <target> search "<words>"`. Done when you know the ID; `grep` does not find a derived ID. No match: try other words (matched whole, no stemming), or check the config.
2. **Read.** `prosedag <target> show <id>`. Done when you know its text, its edges and who cites it.
3. **Trace.** `prosedag <target> ancestors <id>` (the nodes with a path to it: they cite it or hold it) and `prosedag <target> descendants <id>` (what it cites or holds). Done when you know which nodes the edit can touch. The relation says which side rests on the other. A node that cites it only with `[ref: ]` has no path, so only `show` lists it.
4. **Copy.** `cp -r <target> <copy>`, with `<copy>` outside `<target>` (a copy inside declares every ID twice). Done when the copy exists.
5. **Edit.** Done when the change is written, by the annotation rules above. A new topic is a new ID: declare the old ID as an alias (`[@type:old-topic]`), or change every citation.
6. **Check.** `prosedag <target> check --json` and `prosedag <target> lint --strict-lint`. Done at exit `0` for both. For a finding, open its `file` and `line` and fix it by its code (table in `references/annotation_protocol.md`).
7. **Compare.** `prosedag diff <copy> <target> --json`. Repair the broken citations in `cited_by` of `nodes_removed` and `nodes_renamed`. Ask whether each change in `nodes_changed` is meant. Ask whether `nodes_added`, `edges_added`, `edges_removed`, `edges_relation_changed` and `detached` are meant. Read the `dependents` with `show`. Check that the edges of `text_changed_edges_not` still hold. Look at `new_cycles`. Done when each is settled, and step 6 passes again after a repair; then delete the copy. Exit `0` does not mean that nothing changed.

## Trust Boundaries

- proseDAG validates **structural graph invariants** (syntax, ID resolution, causal acyclicity, orphans, metadata schema). It does **not** verify factual truth, semantic soundness of prose, or execute external code.
- Untyped headings (`# Section`) delimit lexical scope only and never become graph nodes.

## References

- For all 8 syntactic forms (F1–F8), ScopeStack rules, ID slugification, and `graph_config.json` schema, read `references/syntax_cheatsheet.md`.
- For the 4-pass prose-to-proseDAG transduction protocol and a fix for each diagnostic code, read `references/annotation_protocol.md`.
