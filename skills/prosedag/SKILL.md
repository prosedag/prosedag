---
name: prosedag
version: 0.4.2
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

1. **Bind the ontology first.** Inspect the active `graph_config.json` (or `--config` file) before writing. Emit only configured `types`, `qualifiers`, and `relations`. Nothing outside them fails `check`: a header with an unconfigured type is plain prose (no node, exit `0`, so compare the node count `check` reports with your plan), and an unconfigured relation still gives its edge (`lint` warns `W_UNKNOWN_RELATION`). The packaged lists are in `references/syntax_cheatsheet.md` under *Configuration*. If they do not fit (a contract, say), write your own `types` and `relations` to a `graph_config.json` beside the documents and put `--config <that file>` right after `prosedag` in every command.
2. **Apply the sparsity threshold.** Annotate a sentence only if it states a rule, decision, claim, risk or the like, and it depends on another such sentence or another one depends on it. An exception depends on its rule, and a mitigation on its risk, so both are nodes. Leave background, framing, and narrative prose as plain Markdown, and also a rule that depends on no other and that no other depends on: do not add a sentence, or split a paragraph, only to give it a link. A header covers its whole paragraph, so when a second sentence of the paragraph passes the test on its own, put a blank line before it and give it its own header. Put a blank line also before plain text that follows a node's sentence and says nothing about it.
3. **Keep topics short and deterministic.** Use 2–4 words (<30 characters) in `**Type (Topic):**` so canonical IDs (`@type:slug`) never hit word-boundary truncation. Assign short aliases with a prefix per document (`[@AUTH-DEC-01]`) to root goals, to nodes that more than one node cites, and to cited nodes with non-English topics; aliases are ASCII only, and aliases and IDs are shared by the whole workspace. Only the `a-z0-9` part of a topic makes the ID: when a topic has any, that part must be unique.
   - A declaration starts its block: keep a clause label in the text, right after the colon, and do not turn a paragraph into a list item. For a table's rule, put the header on a sentence above the table that is already there, with no heading or other declaration between them; if there is none, the table stays prose. Declare a condition on the list item that states it ("When backups are off:"): `show` leaves out the text of a plain item above a node.
4. **Separate edges from references.**
   - Causal/dependency edge: `[-> @target (relation)]` at the end of the node's prose, or `> [edge: relation] -> [file#]@target` on a line of its own; both reach other sections and files.
   - Direction: the node that needs `@x` cites it (`depends_on`), so `ancestors @x` lists that node. A relation reads from the node that cites: `[-> @x (supports)]` in A says that A supports `x`. Nesting points from parent to child, so when a nested node's citations lead back to its parent, as through a sibling that cites the parent, the nested node must cite the parent itself too (`E_CYCLE`).
   - Non-edge reference ("see also"): `[ref: @target]` (never write an untyped arrow `[-> @target]`).
   - Node metadata: `> [meta: key] value` (adds no edge or ref).
   - Exception to a rule: its own node with `[-> @rule (qualifies)]`, so `ancestors @rule` lists it. This also holds when the rule names the exception ("except as..."): the rule never cites it with an edge. Leave it where the source has it. If that is nested under the rule, an exception to an exception beside it also cites the rule: `[-> @exception (qualifies); @rule (depends_on)]` (else `E_CYCLE`).
   - Rule for a whole section ("every payment under part 1..."): the rule cites the node of the section's heading, `[-> @section (constrains)]`. If the heading is plain, make it a node and keep its words after the colon: `## 1. Payment` becomes `## **Scope (Payment Handling):** 1. Payment` (`Goal` if it states one). These are names of the packaged config: with another one, use the type and the relation of it that fit best. Each rule nested under the heading is then covered: that counts as a dependency (step 2), and it does not cite the heading. One exception: a nested node whose own text relies on the section's rule cites that rule and the node that directly holds it, `[-> @rule, @section (depends_on)]` (else `E_CYCLE`). The rule does not cite it back, and `ancestors @rule` lists it. `ancestors @section` omits a node that cites only a child, so also run `ancestors` on each node written inside the section.
5. **Run the deterministic validation loop.** Execute `check --json` and `lint --strict-lint` after every edit:
   - Exit `0`: graph is structurally sound and acyclic.
   - Exit `1`: read `findings` (`E_CYCLE`, `E_ORPHAN_NODE`, `E_ORPHAN_EDGE`, `E_TARGET_NOT_FOUND`, etc.) and `lint` warnings (`W_*`) or hints (`H_UNTYPED_ARROW`), fix the Markdown, and re-run until exit `0`.

   Then compare `prosedag <file> export --format markdown --headers drop` with the original: if you only added annotations, they should be the same, apart from blank lines that you added.

   To change a document that is already annotated, follow the path below.

## Workflow: Annotating a Part of a Workspace

The steps are those of the annotation workflow above.

- Annotate the chosen documents in full. In other files, declare only the rules that an edge from them needs (they pass step 2), and none for a `[ref: ]` alone (`E_ORPHAN_NODE`).
- When you write an edge to an undeclared rule, declare the rule in the same edit, with a topic and alias by step 3. Put the header on the sentence that states it, and change no word. Inside a paragraph, add a blank line before that sentence; in a list item, keep its indentation. Run step 5 on the whole folder.
- When you change a section without a node, annotate what passes step 2, and declare what it cites.
- Text can depend on a rule without an edge. Search the text of the files as well: `files_without_nodes` of `check --json` lists the files without a node, but not the plain sections of the others. Never say "nothing depends on this" from the graph alone.
- Leave out an edge that you are not sure of.

Tell the user which files you did not annotate in full, including those with only a cited rule.

## Workflow: Reading and Changing a Workspace

Run the steps in this order. To only answer a question, stop after step 3. `<target>` is the file or folder. If a warning names the `graph_config.json` of `<target>`, add `--config <that file>` right after `prosedag` in every command of the path, `diff` too.

1. **Find.** `prosedag <target> search "<words>"`. Done when you know the ID (an ID or alias starts with `@`); `grep` does not find a derived ID. No match: try other words (matched whole, no stemming), or check the config. `search` reads only the ID, aliases, topic and lead sentence of a node: to show that a document does not say something, search its text for the words and read the section.
2. **Read.** `prosedag <target> show <id>`. Done when you know its text, its edges and who cites it.
3. **Trace.** `prosedag <target> ancestors <id>` (the nodes with a path to it: they cite it or hold it) and `prosedag <target> descendants <id>` (what it cites or holds). Done when you know which nodes the edit can touch. The relation says which side rests on the other. A node that cites it only with `[ref: ]` has no path, so only `show` lists it. The lists are only as complete as the edges, and `none` does not show that nothing depends on the node: before you change a number, a name or a term, also search the text for the old value.
4. **Copy.** `cp -r <target> <copy>`, with `<copy>` outside `<target>` (a copy inside declares every ID twice). Done when the copy exists.
5. **Edit.** Done when the change is written, by the annotation rules above. A new topic is a new ID: declare the old ID as an alias (`[@type:old-topic]`), or change every citation.
6. **Check.** `prosedag <target> check --json` and `prosedag <target> lint --strict-lint`. Done at exit `0` for both. For a finding, open its `file` and `line` and fix it by its code (table in `references/annotation_protocol.md`).
7. **Compare.** `prosedag diff <copy> <target> --json`. Repair the broken citations in `cited_by` of `nodes_removed` and `nodes_renamed`. Ask whether each change in `nodes_changed` is meant. Ask whether `nodes_added`, `edges_added`, `edges_removed`, `edges_relation_changed` and `detached` are meant. Read the `dependents` and the `dependents_over_flow` with `show`. Check that the edges of `text_changed_edges_not` still hold. Look at `new_cycles`. Each entry of `text_outside_nodes` (new or reworded text that no node holds) shows only the first line of its run: open `file` at `line`, read the whole run, and annotate what states a rule; else leave it. Done when each is settled, and step 6 passes again after a repair; then delete the copy. Exit `0` does not mean that nothing changed, and removed text outside every node is not listed.

If you cannot edit the documents, annotate a copy, or use a [sidecar file and a parser](https://github.com/prosedag/prosedag/blob/main/docs/extension_guide.md#documents-that-you-cannot-edit).

## Trust Boundaries

- proseDAG validates **structural graph invariants** (syntax, ID resolution, causal acyclicity, orphans, metadata schema). It does **not** verify factual truth, semantic soundness of prose, or execute external code.
- Untyped headings (`# Section`) delimit lexical scope only and never become graph nodes.

## References

- For all 8 syntactic forms (F1–F8), ScopeStack rules, ID slugification, and `graph_config.json` schema, read `references/syntax_cheatsheet.md`.
- For the 4-pass prose-to-proseDAG transduction protocol and a fix for each diagnostic code, read `references/annotation_protocol.md`.
