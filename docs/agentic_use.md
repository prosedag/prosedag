# Using proseDAG with AI agents

## What proseDAG does — and does not do

proseDAG is a **deterministic compiler and graph runtime**. It contains no NLP model, no entity recognition, and no LLM. It only parses documents that already contain the syntax (`**Type (Topic):**` labels, `[→ @target (rel)]` citations, `[ref: @target]` references, and `> [edge: rel] -> target` blocks).

**The AI is the tagger. proseDAG is the compiler.**

You prompt the AI:
> *"Analyze this raw architecture proposal. Rewrite it in proseDAG Markdown format, labelling each decision, risk, and mitigation as a bold `**Type (Topic):**` declaration and routing causal links through typed citations such as `[→ @target (rel)]`, and writing a reference that adds no edge as `[ref: @target]`."*

The AI outputs the tagged Markdown. proseDAG validates that the generated graph is structurally sound and acyclic. An arrow always means an edge; the arrow with no relation (`[→ @target]`) is the older form of `[ref: @target]`, still valid, and `prosedag doc.md lint` hints toward `[ref: ...]` (`H_UNTYPED_ARROW`: an advisory hint, counted apart from warnings and ignored by `--strict-lint`), so an agent can use the hint's text to fix a draft.

---

## Self-correction loop

When an LLM writes a large spec or architecture document, it can lose track of dependencies or introduce circular trade-offs. An agent uses proseDAG as a structural validation gate in a standard tool-calling loop:

```
[Agent drafts spec in tagged Markdown]
                  │
                  ▼
      prosedag doc.md check --json
                  │
        ┌─────────┴─────────┐
    Exit 0               Exit 1
        │                   │
        ▼                   ▼
[Accept spec]      [Agent reads JSON payload]
                   - E_CYCLE "Cycle: @a -> @b -> @a"
                   - E_ORPHAN_NODE "@risk:leak"
                            │
                            ▼
                   [Agent fixes edges, re-runs]
```

Two machine-readable hooks enable this:

| Hook | Output |
|---|---|
| `prosedag --schema` | Full CLI contract as JSON — an agent can discover available commands and flags without reading docs |
| `prosedag doc.md check --json` | Structured validation payload with cycles, `flow_cycles` (loops through flow relations: informational, never a failure), orphans, dangling_edges, `unknown_metadata_keys` and `invalid_metadata_values` (empty unless `--strict-metadata`), and `findings`: one entry per failure, each with one stable code (`E_CYCLE`, `E_ORPHAN_NODE`, `E_ORPHAN_EDGE`, `E_TARGET_NOT_FOUND`, ...); non-zero exit on failure. Every finding has a `file` and a `line` to open (`null` when not known); `E_CYCLE` and `E_AMBIGUOUS_TARGET` also have `locations`, a list of `[file, line]`: one per edge of the cycle, or one per candidate's declaration. `file` is spelled from the document argument as typed (`./d.md` stays `./d.md`), except that qualifier and metadata findings drop a `./`. `export --format json` gives each node's `metadata` object (its `> [meta: key] value` lines), which `jq` can filter |
| `prosedag doc.md refs --json` | `{"sites", "resolved", "citations"}`: one entry per citation site (typed, `[ref:]` or the older untyped arrow), with the target as written, the canonical ID it resolves to (null when it resolves to no declared node) and where that node is declared. `check --json` carries the same counts as `citations: {sites, resolved}`; the count is information, never a finding or an exit-code effect |

An agent that can run shell commands can call the CLI as a tool and read both outputs directly. Model Context Protocol tool-calling or OpenAI function calling needs a thin wrapper that runs the CLI: an MCP server or a function definition (an MCP server is planned, see [Roadmap](roadmap.md)).

---

## Citation resolution

A citation can name its target in four forms:

- the canonical ID, `@type:slug`, derived from the declaration's label (`**Claim (Latency SLA):**` is `@claim:latency-sla`);
- an alias the declaration lists, such as `@SLA`;
- a file-qualified ID, `file.md#@id`;
- a bare ID declared in another file of the workspace.

A derived ID appears on no declaration line: the text says `**Claim (Latency SLA):**`, never `@claim:latency-sla`. Text search (`grep`) for a cited ID therefore finds no declaration and proves nothing; a citation can look dangling to grep and still resolve. `check` is authoritative on resolution: a typed citation or cross-boundary edge that does not resolve is a finding (so is an untyped one in a workspace, as `Dangling refs:`), and a clean `check` means none was found. Do not override it with a search of the text.

To see where each citation resolves, run `prosedag docs/ refs --json`. Each entry gives the target as written, the canonical ID it resolves to (`null` when it resolves to no declared node, is an alias that more than one node declares, or names the wrong file) and the file, line, type and topic of that node's declaration. In the text view of `refs`, a row ends in `[unresolved]` when its target names no declared node, and in `[N unresolved]` when N of its sites name the wrong file or a file not compiled. A non-null `resolved` means the target exists, not that `check` accepts the citation: a typed citation written before the first declaration has no source node, and `check` reports it as an orphan edge. `check` prints the totals on its `Citations:` line: information only, so in a single file, an untyped citation that resolves to nothing is counted but does not fail the run.

---

## Graph-filtered retrieval

Instead of ingesting an entire document vault to answer a dependency question, an agent runs a targeted graph query:

```bash
prosedag docs/ descendants @decision:legacy-session-store
```

This returns only the exact downstream nodes — deterministic, a few lines instead of the documents, no hallucinated paths.

Any `ancestors`, `descendants`, or `chain` query works the same way: the agent formulates the target node ID and issues the command; proseDAG returns the exact reachable set.

On a large graph, `ancestors` and `descendants` take options that keep the answer short:

```bash
prosedag docs/ descendants @decision:legacy-session-store --depth 2 --json
```

`--depth N` stops after N steps. `--relation NAME`, which can be repeated, follows only edges with those relations, and the depth then counts only those steps. No relation is left out unless you ask: parents and children are joined by containment relations such as `contains`, so name them too if you want them. A name that no edge has is an error that lists the relations in the graph. `--json` gives `node`, `direction`, `depth`, `relations`, `total` and `nodes`, sorted by distance, then ID. Each entry has `id`, `type`, `topic`, `file`, `line`, `distance` and `via`, the `source`, `target` and `relation` of the last edge of a shortest path. An endpoint that no declaration names has `null` for `type`, `topic`, `file` and `line`. On a cycle, the list without options holds the start node itself; with any of these options it does not.

When the agent knows what a node is about but not its ID, `search` finds it:

```bash
prosedag docs/ search "session store" --limit 5 --json
```

It ranks the nodes by the words of the query over ID, aliases, topic and lead sentence, and lists an exact ID or alias first. `--type` keeps one type. Each hit of `--json` has `id`, `type`, `topic`, `aliases`, `file`, `line`, `lead_sentence` and `score`; `total` counts the matches before `--limit`. One of the words is enough for a match. Words are matched whole, with no stemming or synonyms (`limit` does not find `limits`), so try other forms after `No match.`

---

## Annotating documents with an AI agent

The workflows above assume a document is already tagged. To convert plain prose into ProseDAG Markdown, see the [Agent Annotation Guide](agent_annotation_guide.md).

It provides a production system prompt with a 4-pass CoT scaffolding protocol (`entity_table → symbol_registry → scoping_and_edges → annotated_markdown`) that prevents over-annotation, ID drift, structural orphans, and cycle errors.
