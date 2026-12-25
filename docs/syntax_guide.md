# Authoring Guide: Designing Custom Ontologies

> **Canonical Reference:** This guide is a practical walkthrough for designing domain vocabularies and avoiding authoring traps. For the formal token grammar and the `graph_config.json` schema, see [Syntax Reference](syntax_reference.md) and [Specification](specification.md).

`prosedag` is domain-agnostic. Its default configuration uses argument-analysis types (`Claim`, `Argument`, `Scope`), but the engine operates on arbitrary Directed Acyclic Graphs. You can define vocabularies for software architectures (`Service`, `Database`, `Topic`), culinary workflows (`Step`, `Ingredient`, `Tool`), or operational runbooks entirely through configuration.

---

## Contents

1. [The Graph Mental Model](#1-the-graph-mental-model)
2. [The Authoring Rules](#2-the-authoring-rules)
3. [Configuring Your Vocabulary (`graph_config.json`)](#3-configuring-your-vocabulary-graph_configjson)
4. [End-to-End Walkthrough: Microservices Topology](#4-end-to-end-walkthrough-microservices-topology)
5. [Pattern: AND / OR Gates](#5-pattern-and--or-gates)
6. [Node Metadata](#6-node-metadata)

---

## 1. The Graph Mental Model

In `prosedag`, prose structure maps directly to graph topology:

```
Headings (#, ##, ###)                ──►  Lexical scope (a node only if labelled)
Bold labels **Type (Topic):**        ──►  Content vertices (ir.nodes)
Nested list items                    ──►  Containment edges (Parent → Child)
Typed citations [→ @target (rel)]    ──►  Explicit edges (ir.edges), indexed in ir.refs
References [ref: @target]            ──►  Provenance & audit index (ir.refs) only
Cross-boundary blocks > [edge: rel]  ──►  Explicit edges to other sections or files
```

- **Identity:** Every content node receives an identifier formatted as `@{type}:{slug}` (e.g., `@service:order-gateway`).
- **Directionality:** Edges flow from **parent to child** (containment) or from **source to target** (explicit edges).
- **Acyclicity:** Cycles of causal relations are forbidden (S17 [causal-acyclicity]). If node A depends on B, B cannot directly or indirectly depend on A. Every relation is causal unless the config classes it `flow`; a loop through a flow relation (a state machine, a review that returns a draft) is allowed and `check` reports it for information.

The syntactic forms the parser recognizes are listed in the [Syntax Reference](syntax_reference.md).

---

## 2. The Authoring Rules

### Rule 1: A Node Needs a Bold Label, a Colon and a Configured Type

Only a bold span that ends in a colon (white space after it, such as `&nbsp;`, is skipped), and whose type is in `types`, becomes a node. A bold label without a colon, or with a misspelled type, is ordinary emphasis and produces nothing:

```markdown
**Decision (Auth):** We will use OAuth2 tokens.
```

<!-- example: invalid -->
```markdown
**Decision (Auth)** We will use OAuth2 tokens. Missing colon: no node.
```

<!-- example: invalid -->
```markdown
**Decison (Auth):** Misspelled type: no node. `lint` suggests `Decision`.
```

Run `prosedag <doc> lint` to see these. Lint warnings (`W_` codes) never change the exit code unless you pass `--strict-lint`; an error lint reports, such as `E_FILE_NOT_FOUND` for a missing file, exits 1 without it. `lint` also reports `W_EMPHASIS_HEADER` for a label in single asterisks, in single underscores or with emphasis around bold, instead of plain bold: the parser ignores it. A hint (`H_` code) is advice, not a warning: `lint` prints it with the word `hint`, counts it apart in its summary (`N warning(s), M hint(s)`), and `--strict-lint` ignores it. The one hint today is `H_UNTYPED_ARROW` for an arrow citation that gives a reference (Rule 5).

### Rule 2: The Label Must Start Its Block

A label in the middle of a sentence is not a declaration:

<!-- example: invalid -->
```markdown
Our choice is **Decision (Auth):** OAuth2 tokens. This produces no node.
```

A label at the start of the line right after a line of text, with no blank line between them, does not start a block either: it continues that paragraph, so it declares no node and becomes part of that paragraph's text. `lint` reports the line as `W_CONTINUATION_HEADER`. The same goes in a list item or a blockquote, whether or not the line repeats the item's indentation or the `>`, and for a list item or a heading line indented four or more spaces past its container's text (the left margin, the item's content column, or the text after `> `) right after a line of text: it starts no block, so it declares nothing, and a heading there ends nothing. (A `-`, `*` or `+` item, a `>` or a `#` heading indented less than that does start a new block, and so does an ordered item that continues an open list or starts a new one at `1.` or `1)`; a new ordered list that starts at another number, such as `2.`, does not.) Put a blank line before each declaration and heading:

<!-- example: invalid -->
```markdown
**Decision (Auth):** We will use OAuth2 tokens.
**Risk (Token Theft):** No blank line above it: no node. `lint` reports `W_CONTINUATION_HEADER`.
```

### Rule 3: Colon Placement

The colon may sit inside the bold span or directly after it. Both forms are accepted:

- `**Decision (Auth):** Body`
- `**Decision (Auth)**: Body`

Nothing else may stand in the colon's place: `**Decision (Auth).**` declares no node, and `lint` reports `W_MISSING_COLON`, as for a span with no colon. The space before the topic is required too: `lint` reports `**Decision(Auth):**` as `W_MALFORMED_HEADER`.

### Rule 4: Containment: Nesting, and the Blocks After a Declaration Paragraph

A node that another node contains gets a containment edge from it. The relation comes from `containment_defaults` for the parent and child types. Besides a typed heading's section (Rule 6), two rules give containment:

- **Nesting.** A list item contains the items indented under it and the blocks indented inside it. An item without a label is not a node: what is nested under it goes to the nearest declared node that encloses the item, if there is one.
- **The declaration paragraph above.** A declaration paragraph contains the nodes declared in the blocks that follow it, up to the next declaration paragraph (one in a blockquote counts), heading outside a list, or thematic break outside a list (`---` with a blank line above it; a `---` right under a line of text makes that text a heading). That includes a list right after it **that is not indented**: the list renders as the paragraph's sibling, yet its top-level items are the paragraph's children. The reach goes further than that list:
  - prose between does not end it, so the items of a second list after the prose are its children too;
  - a typed citation in that prose has the declaration as its source;
  - a declared item in a later blockquote (`> - **Claim (Audit Log):** ...`) is its child too.

  Items nested inside those items stay with their own item. A declaration in a list item does not end the paragraph's reach; inside the item, a later declaration paragraph contains the list nested after it, up to the next declaration in the item, a thematic break in it or its end. A break does not end the reach of the item's own declaration.

  To end the reach without a heading, put a thematic break after the content: write `---` on its own line, with a blank line above it. Right under the declaration line, with no blank line, `---` is a setext underline instead: it makes the declaration a level-2 heading, whose section holds what follows. `lint` reports that as `W_SETEXT_DECLARATION`. Right under a line of untyped text, `---` makes that text an untyped level-2 heading: it ends the lead, and also the section of a typed `##` (or deeper) heading above it; indented to a list item's text, it hides every lead and list item's node open before it, but not a typed heading outside the list, until the item ends. `lint` reports such a heading as `W_SETEXT_HEADING` when it ends something. Inside a list item, a `---` that is not indented to the item's text is a thematic break that ends the list, not a heading.

The same containment can be written in either form. The lead form puts the declaration paragraph above an unindented list:

<!-- file: lead.md -->
<!-- example: nodes=3 edges=2 -->
```markdown
**Decision (Auth):** We will use OAuth2 tokens.

- **Risk (Token Theft):** Stolen bearer tokens grant full access.
  - **Requirement (Token Rotation):** Rotate refresh tokens on every use.
```

The explicit form makes the declaration a list item and indents the list under it:

<!-- example: nodes=3 edges=2 -->
```markdown
- **Decision (Auth):** We will use OAuth2 tokens.
  - **Risk (Token Theft):** Stolen bearer tokens grant full access.
    - **Requirement (Token Rotation):** Rotate refresh tokens on every use.
```

With the lead form saved as `lead.md`, `edges` prints the following, and the explicit form gives the same edges:

```bash
prosedag lead.md edges
# Source                              Relation         Target
# ---------------------------------------------------------------------------
# @decision:auth                      --(threatened_by)--> @risk:token-theft
# @risk:token-theft                   --(contains)--> @requirement:token-rotation
```

The reach of a declaration paragraph runs across prose, a second list and a later blockquote. Here `Decision (Auth)` contains both risks and the claim, and `Decision (Storage)` ends its reach:

<!-- file: reach.md -->
<!-- example: nodes=6 edges=4 -->
```markdown
**Decision (Auth):** We will use OAuth2 tokens.

- **Risk (Token Theft):** Stolen bearer tokens grant full access.

The rollout starts with the admin console.

- **Risk (Clock Skew):** Expiry checks fail when clocks drift.

> - **Claim (Audit Log):** Every token use is logged.

**Decision (Storage):** Keep tokens in Redis.

- **Risk (Eviction):** Redis may evict live tokens.
```

With that document saved as `reach.md`:

```bash
prosedag reach.md edges
# Source                              Relation         Target
# ---------------------------------------------------------------------------
# @decision:auth                      --(threatened_by)--> @risk:token-theft
# @decision:auth                      --(threatened_by)--> @risk:clock-skew
# @decision:auth                      --(contains)--> @claim:audit-log
# @decision:storage                   --(threatened_by)--> @risk:eviction
```

**Columns.** Nesting follows the column where each line starts, as in CommonMark:

- Start a child at its parent's content column, where the text after the list marker begins: indent it 2 spaces under `- `, 3 under `1. `, 4 under `10. `.
- Put a space, not a tab, after a list marker. After `-` and a tab, the content column moves, and a child indented two spaces is no longer nested.
- Indent the children of an ordered-list item to its content column: under `1. **Decision (D):** d.`, a child indented two spaces is not nested and gets no edge from it; indented three spaces, it is.
- Do not nest very deeply. Content inside 100 or more levels is not read, where a blockquote is one level and a list item two: at most 99 blockquotes or 49 list items can be nested around content. A document with content deeper than that is an error for every graph command, and `lint` reports `E_NESTING_LIMIT`.
- Do not indent a block four or more spaces past where its container's text starts (the left margin, the item's content column, or the text after `> `), unless it continues a line of text right above it: that makes it an indented code block, and a label, heading, typed citation, `> [edge: ...]` or `> [meta: ...]` line in code gives nothing. `lint` reports each such line as `W_INDENTED_CODE_HEADER`: remove the extra indentation, or put real code in a fenced block, whose content is never read.

A block indented past a list marker but short of the item's content column is not in the item, though it looks nested: it is read at the list's own indentation. A list item there becomes the item's sibling, or starts a list of its own after the item's list, and takes its parent from what encloses the list. Any other block ends the list: a declaration paragraph there is a new lead, which ends the lead the list was under, if any, and takes the lists after it; its parent is the typed heading or list item that encloses it, if any, not the lead it ends. Either way its nodes are never the item's children. `lint` reports the line as `W_MISALIGNED_INDENT`, with the columns to indent it to. Here the requirement is a child of `Decision (Auth)`, not of the risk:

<!-- example: invalid -->
```markdown
**Decision (Auth):** We will use OAuth2 tokens.

1. **Risk (Token Theft):** Stolen bearer tokens grant full access.
  - **Requirement (Token Rotation):** Indented 2, short of 3: `W_MISALIGNED_INDENT`.
```

An item that holds only its marker (`-` alone on its line) ends at the blank line after it, so no block after that blank line is in it, at any indentation; `lint` reports a block indented past such a marker too, and advises removing the blank lines, and indenting the block to the item's content column unless it already starts there or up to three columns past it.

### Rule 5: Typed Citations Create Edges; References Do Not

A citation with a relation in parentheses adds an edge: the arrow (`→` or `->`) always means an edge. A reference that adds no edge, only a record in the citation index, is written with the `ref:` keyword:

<!-- example: fragment -->
```markdown
Telemetry is in [ref: @evidence:load-test]. A reference: records a ref only.
```

Several targets are comma-separated, `[ref: @a, @b]`. A reference takes no relation and no `;` clause: `[ref: @a (supports)]` is malformed (`lint` reports `W_MALFORMED_CITATION`), and gives neither a ref nor an edge, so `ref:` can never become a second way to write an edge. The keyword is lowercase, with its colon right after it: `[Ref: @a]` is prose.

The older form, an arrow with no relation (`[→ @evidence:load-test]`), is still valid and means the same as `[ref: ...]`: a ref and no edge. `prosedag <doc> lint` reports it as the hint `H_UNTYPED_ARROW`, with the exact `[ref: ...]` to write instead (see Rule 1 for `lint`; a hint never changes the exit code, not even under `--strict-lint`).

A child that cites its own parent with a typed citation suppresses the containment edge between them, so the two cannot form a cycle. This is the supersession rule (S9 [supersession]):

```markdown
**Claim (Latency SLA):** p99 stays under 200 ms.

- **Evidence (Load Test):** Benchmarks at 10k requests per second. [→ @claim:latency-sla (supports)]
```

### Rule 6: A Heading Is a Node Only If It Carries a Label

An untyped heading only scopes the content below it and never appears in the node list or the edge list. A heading whose text starts with a declaration label, such as `## **Goal (Ship):** Ship it.`, declares a node like a declaration paragraph does, and the content in its section is contained by it (S8 [scope-stack]):

<!-- example: nodes=2 edges=1 -->
```markdown
## **Goal (Ship):** Ship it.

- **Risk (Delay):** Might slip.
```

---

## 3. Configuring Your Vocabulary (`graph_config.json`)

To use your own terms, declare them in a `graph_config.json` in your project directory. It is found automatically, or pass it with `--config`:

<!-- file: graph_config.json -->
```json
{
  "types": ["Service", "Database", "Topic", "Invariant"],

  "containment_defaults": [
    { "parent": "*", "child": "Database",  "relation": "writes_to" },
    { "parent": "*", "child": "Topic",     "relation": "publishes_to" },
    { "parent": "*", "child": "Invariant", "relation": "constrains" },
    { "parent": "*", "child": "*",         "relation": "contains" }
  ]
}
```

- **`types`:** Node types recognized in bold labels. A label whose type is not listed creates no node.
- **`qualifiers`:** Allowed qualifiers per type, e.g. `"Sub-question": ["Empirical", "Formal"]`. A qualifier missing from its type's list is reported by `lint` as `W_UNKNOWN_QUALIFIER`; a type with no list accepts any qualifier. Each type your config lists replaces that type's packaged qualifier list, and the other types keep their packaged lists.
- **`relations`:** Relation names your citations use, such as `supports`. A typed citation or `> [edge: ...]` relation that is neither listed here nor a `containment_defaults` relation is reported by `lint` as `W_UNKNOWN_RELATION` (advisory: the edge is still built). A config that omits `relations` has an open vocabulary: `lint` checks no relation, and the default list is not merged in.
- **`relation_classes`:** Maps a relation to `causal` or `flow`, e.g. `{"next_state": "flow"}`. A relation it does not name is `causal`, so a misspelt name stays causal; any other class value is a config error. The packaged config sets none. `check`, `cycles`, `chain`, topological order and the `dependents` of `diff` use causal edges only (`diff` has a separate list, `dependents_over_flow`, for the nodes that lead to a change only over a flow edge); `ancestors`, `descendants`, orphans, `edges` and the exports use every edge, and Mermaid draws flow edges dashed.
- **`metadata`:** Optional schema of the metadata keys (Section 6) per type, or `"*"` for every type. Each key maps to `{}` (any string), `{"values": ["draft", "accepted"]}` or `{"kind": "date"}`, where `kind` is `string`, `integer`, `number`, `boolean` or `date`. A key or value outside the schema is reported by `lint`, and by `check --strict-metadata`. The packaged config sets none, so nothing is checked by default; the types you list replace their packaged entries.
- **`containment_defaults`:** Relation a nested child gets from its parent. The most specific rule wins, and a nesting no rule matches gets `contains` (order in spec S13 [containment-precedence]).

A key your config omits takes the packaged config's value, except `relations`, which stays open when omitted; spec S11 [config-contract] gives the rule.

---

## 4. End-to-End Walkthrough: Microservices Topology

### Step 1: Create `graph_config.json`

Save the configuration from Section 3 to `graph_config.json` in the directory you run from.

### Step 2: Write `architecture.md`

<!-- file: architecture.md -->
<!-- example: fragment -->
```markdown
# Core Order Pipeline

## Ingestion Layer

**Service (Order Gateway):** Ingests external REST payloads and validates schemas.
[→ @invariant:idempotency (enforces)]

- **Database (Raw Orders):** Unprocessed JSON staging store.
- **Topic (Order Events):** High-throughput event stream.

## Fulfillment Layer

**Service (Billing Worker):** Consumes order-events and charges credit cards.

- **Invariant (Idempotency):** Every charge must include an idempotent transaction key.
```

The typed citation in the first paragraph adds the edge `@service:order-gateway --(enforces)--> @invariant:idempotency`. The two list items under the service add containment edges to their database and topic.

### Step 3: Run the Audit

```bash
prosedag architecture.md --config graph_config.json check
# === Audit (5 nodes, 4 edges) ===
# Cycles:        [PASS] 0
# Orphans:       [PASS] 0
# Citations:     [INFO] 1 sites, 1 resolved (refs --json lists each)
```

### Step 4: Inspect Typed Edges

```bash
prosedag architecture.md --config graph_config.json edges
# Source                              Relation         Target
# ---------------------------------------------------------------------------
# @service:order-gateway              --(enforces)--> @invariant:idempotency
# @service:order-gateway              --(writes_to)--> @database:raw-orders
# @service:order-gateway              --(publishes_to)--> @topic:order-events
# @service:billing-worker             --(constrains)--> @invariant:idempotency
```

The headings ("Ingestion Layer", "Fulfillment Layer") do not appear, because they are not nodes.

### Step 5: Trace Blast Radius

```bash
prosedag architecture.md --config graph_config.json ancestors @invariant:idempotency
# Ancestors of @invariant:idempotency: ['@service:billing-worker', '@service:order-gateway']
```

---

## 5. Pattern: AND / OR Gates

A fault tree or a requirement tree often needs to say "this happens only if **all** of these happen" or "**any** of these is enough". You can model that with what the language already has: a node type for the gate, and the gate logic in the qualifier slot. This is a modelling pattern, not a language rule. The spec gives a gate no meaning of its own, and `check` computes nothing from its logic.

Add a `Gate` type and its qualifiers to your config. `types` replaces the packaged list, so list every type you use:

```json
{
  "types": ["Risk", "Gate"],
  "qualifiers": {"Gate": ["AND", "OR"]}
}
```

Then write each gate as a node between an event and its inputs:

```markdown
**Risk (Cache Outage):** Reads fail when no cache answers.

- **Gate [AND] (Dual Cache Loss):** Both caches must be down.
  - **Risk (Primary Down):** The primary cache node fails.
  - **Risk (Replica Down):** The replica fails or lags past its timeout.

**Risk (Region Loss):** The region goes dark.

- **Gate [OR] (Region Fault):** Either fault is enough. [→ @risk:power-loss (depends_on)] [→ @risk:network-partition (depends_on)]

**Risk (Power Loss):** Both power feeds fail.

**Risk (Network Partition):** The region loses its uplinks.
```

With that config, the document has 8 nodes and 6 edges. Every edge points down the tree: event → gate → input.

- **Logic:** `[AND]` means the event above the gate happens only if every input does. `[OR]` means any one input is enough.
- **Inputs:** a gate's inputs are the nodes it points to: the items nested under it and the targets of its typed citations. Cite the inputs from the gate, as `Region Fault` does, not the gate from the inputs, so the direction matches containment. Use a causal relation (Section 3, `relation_classes`).
- **Nothing else on a gate:** every outgoing edge of a gate reads as an input, so do not nest notes or other nodes under a gate.
- **Addressable:** a gate is an ordinary node. It has an ID (`@gate:dual-cache-loss`), it can be cited, and it appears in `ancestors` and `descendants`: the ancestors of `@risk:primary-down` are the gate and `@risk:cache-outage`.

What is checked: a qualifier outside the `Gate` list, such as `[XOR]`, is `W_UNKNOWN_QUALIFIER` in `lint` and `E_UNKNOWN_QUALIFIER` under `check --strict-qualifiers`. What is not checked: a gate with no qualifier, and a gate with fewer than two inputs.

One side effect of the type name: `lint` flags a bold label whose type is within edit distance 2 of a configured type, so with `Gate` configured, a prose label such as `**Note (aside):**` gets `W_SUSPECTED_TYPO`. If your documents use such labels, pick a type name further from common words.

---

## 6. Node Metadata

A node can carry facts that are not part of the argument, such as its status or owner. Write each as a `> [meta: key] value` line in a blockquote under the node, one per line, beside or instead of `> [edge: ...]` lines:

<!-- example: nodes=2 edges=1 -->
```markdown
**Decision (Storage Engine):** Use LMDB for the index.

> [meta: status] accepted
> [meta: owner] storage-team
> [edge: depends_on] -> @claim:fast-reads

**Claim (Fast Reads):** LMDB serves reads without copying.
```

- **Key and value:** the key is lowercase (`[a-z][a-z0-9_-]*`); the value is the rest of the line, as written. A key given twice on one node keeps its first value.
- **No graph effect:** a metadata line gives no edge and no ref, and never changes an ID. A citation inside a value is just text.
- **Read it back:** `prosedag doc.md export --format json` writes each node's `metadata` object; filter it with `jq`. There is no query command.
- **Checks:** with a `metadata` schema in your config (Section 3), `lint` reports an unknown key (`W_UNKNOWN_METADATA_KEY`) and a value that breaks its spec (`W_INVALID_METADATA_VALUE`), and `check --strict-metadata` fails on them (`E_UNKNOWN_METADATA_KEY`, `E_INVALID_METADATA_VALUE`). `lint` also warns on a malformed line (`W_MALFORMED_METADATA`) and a repeated key (`W_DUPLICATE_METADATA_KEY`).
