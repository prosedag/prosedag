# Agent Annotation Guide

> How an AI agent converts an unannotated prose document into ProseDAG-annotated Markdown.

---

# Part 1: Agent Guide

## Phase 1: Semantic Entity Extraction & Sparsity Filtering

### 1.1 Authoritative Schema Binding

This section is about the prompt in Part 2, for an agent without tools. An agent with a shell follows the [skill](../skills/prosedag/SKILL.md#workflow-annotating-prose-into-prosedag-markdown) and reads the active `graph_config.json` first.

With the prompt, the agent does not search the filesystem for configuration files. The inline schema provided in the prompt is the **authoritative compilation target**: the agent emits only the node types, qualifiers and relations it lists. The prompt below lists the packaged config (`prosedag/parsers/graph_config.json`); to compile with another `graph_config.json`, replace the lists with that config's.

Nothing outside the lists fails the compile, so a mistake can pass silently (S5 [compiler-linter-split], S11 [config-contract]):

- A header whose type is not in `types` declares no node: it stays plain prose, `check` exits 0, and `lint` warns only when the type is close to a configured one (`W_SUSPECTED_TYPO`). Compare the node count `check` reports with the symbol registry.
- A typed citation or edge block whose relation is neither in `relations` nor a containment relation still gives its edge; `lint` warns `W_UNKNOWN_RELATION`, but only when the config in use sets `relations` (a config that omits the key has an open vocabulary and no relation is checked).
- A qualifier still declares the node, whatever it is (S12 [qualifier-policy]). For a type with a `qualifiers` entry, an unlisted qualifier draws `W_UNKNOWN_QUALIFIER`; a type with no entry accepts any qualifier with no warning, so a qualifier on such a type passes unnoticed.

### 1.2 The Sparsity Threshold Heuristic

LLMs tend to over-annotate, turning introductory paragraphs, section overviews, and transitional commentary into nodes.

**The Dependency Heuristic:** A sentence qualifies as a graph node *if and only if* it states something that can hold or fail (a goal, requirement, decision, claim, risk, mitigation, exception or the like), and a real dependency joins it to another such sentence, in either direction: another one would lose its ground without it, or it would lose its own ground without another one. So an exception and a mitigation are nodes, although nothing may depend on them. If a sentence merely provides background, rhetorical framing, or narrative context, it **must remain plain Markdown prose**. So does a rule that depends on no other and that no other depends on: the agent does not add a sentence, or split a paragraph, only to give it a link. A rule for a whole section counts as a dependency of the rules in it, and the heading that stands for the section is a node too (3.4).

**Two Rules in One Paragraph:** A header covers its whole paragraph, so when a second sentence of the paragraph passes the test on its own, put a blank line before it and give it its own header. Put a blank line also before plain text that follows a node's sentence and says nothing about it. The worked example at the end does this. Never split inside a sentence.

To annotate only a part of a workspace, follow [Annotating a Part of a Workspace](../skills/prosedag/SKILL.md#workflow-annotating-a-part-of-a-workspace) in the skill. A rule that an edge from another file needs passes this heuristic.

---

## Phase 2: Identifier Registry & LLM-Safe Slugification

### 2.1 The 4-Word / 30-Character Safety Rule

CommonMark slugification algorithms specify character-exact truncation rules at positions 32 and 64. Large Language Models approximate character counts and cannot reliably compute word boundaries at exact byte offsets.

**The Safety Rule:** The agent must formulate topics that are strictly **2 to 4 words** and **under 30 characters**.

*Example:* Rather than `**Decision (Implementation of Embedded Key-Value Storage Architecture):**` (which triggers character-offset truncation), use `**Decision (Storage Engine):**` → `@decision:storage-engine`. This eliminates truncation ambiguity entirely.

### 2.2 Hub Node Alias Assignment

Any node that serves as a root objective or that more than one node cites, its own children included, must be assigned an explicit, short public alias (e.g., `[@AUTH-GOAL]`, `[@AUTH-ROUTER]`).

Aliases and canonical IDs are shared by the whole workspace: two files cannot both declare `**Claim (Term 1):**` (`E_DUPLICATE_NODE_ID`). When two declare `[@SLA]`, a citation of it is ambiguous (`E_AMBIGUOUS_TARGET`), even with a file part (`auth.md#@SLA`); `lint` on the folder reports `W_DUPLICATE_ALIAS`, on one file it does not see the others. Give each document its own prefix (`[@AUTH-SLA]`, `[@PAY-SLA]`).

### 2.3 Topics in Other Languages

Only the `a-z0-9` part of a topic makes the ID, and when a topic has any, that part must be unique for its type: `bán hàng` and `bàn hàng` both give `@claim:b-n-h-ng`, `支払期限 4` and `解除通知 4` both `@claim:4`, `API 認証` and `API 認可` both `@claim:api`, and an alias does not help. A topic with none gets a hash ID (`@claim:u-` and 8 characters). So leave a Japanese or Chinese topic without ASCII, or make its ASCII part unique (a document code and clause number). Nobody can write such IDs by hand: give every cited node with a non-English topic an alias, and cite the alias. Aliases are ASCII only: `[@CLÉ]` declares no node (`W_MALFORMED_HEADER`).

```markdown
**Claim (bán hàng 4.1) [@SALES-DISCOUNT]:** Sales staff may give a discount.

**Claim (bàn hàng 4.2) [@SALES-HANDOVER]:** The goods are handed over on receipt.
```

---

## Phase 3: Structural Hierarchy vs. Causal Edges

### 3.1 ScopeStack Lexical Invariants

To prevent structural orphan errors (`E_ORPHAN_EDGE`) and incorrect parentage, the agent must adhere to five AST traversal invariants:

1. **Untyped Headings Sever Scope:** An untyped heading (e.g., `## Performance Benchmarks`) closes every scope it ends: the paragraph and list-item nodes before it, and, at top level, any typed heading of the same or a deeper level. At top level, only a typed heading of a higher level still encloses what follows. A F6 [cross-boundary-edge] cross-boundary block (`> [edge: rel] -> ...`) placed after an untyped heading with no node declared under it and no enclosing typed heading has no source node: `check` reports it as `E_ORPHAN_EDGE`. Inside a list item, an untyped heading severs scope until that item closes; heading levels carry no scope there, so a typed heading of any level outside any list still encloses what follows. A typed heading that is the first paragraph or heading in a list item, before any nested list, after any code block, thematic break or HTML block and inside any blockquote, is the item's own declaration, scoped like `- **Claim (X):** x.`: later declarations in the item nest under it. Any later typed heading inside a list item is a declaration in that item, scoped like a node declared in a later paragraph of the item (rule 3), and a later untyped heading in the same item cuts it like any lead: after `- **Claim (I):** i.` / `  # **Goal (H):** h.` / `  ## Untyped`, a blockquote edge in the item takes neither `@goal:h` nor `@claim:i` as its source, only a typed heading outside any list, and with none it has no source node (`E_ORPHAN_EDGE`).

2. **Section Lead Persistence:** When a paragraph declares a node (e.g., `**Decision (Auth):** ...`), it establishes a `SECTION_LEAD` frame. All subsequent lists attach structurally to this node until a new heading or paragraph node outside a list replaces it, or a thematic break outside a list (such as `---` after a blank line) ends it. A `---` right under the declaration line, with no blank line, is no thematic break: it makes the declaration a heading (`lint`: `W_SETEXT_DECLARATION`). Outside a list, a `---` right under a line of untyped text makes that text an untyped heading, which ends the lead and also the section of a typed `##` (or deeper) heading above it; `lint` reports such a heading as `W_SETEXT_HEADING` when it ends something. A declaration inside a list item (the item's own node, or a later paragraph or typed heading in that item) does not replace a lead declared outside the list: after `**Decision (A):** a.` / `- **Risk (R):** r.`, a blockquote edge below the list still takes `@decision:a` as its source. A lead declared in a list item lasts until the next declaration in that list item itself (a later paragraph or typed heading in it; a declaration in a list nested in the item does not close it), a thematic break in that item, or until the item closes.

3. **Loose List Item Encapsulation:** If a list item contains multiple paragraphs and the second paragraph contains a node declaration, that node attaches structurally to the *list item's declared node*, not the top-level section heading.

4. **Containment Relation Selection (Technical Edge Direction):** In `GraphIR`, structural containment edges are directed **`parent → child (relation)`**. The relation comes from the config's `containment_defaults`, matched on the (parent type, child type) pair, not on the child type alone. S13 [containment-precedence] orders the rules: an exact pair first, then the parent type with `"child": "*"`, then `"parent": "*"` with the child type, then `*` with `*`; among rules of the same priority the first listed wins, and a nesting that no rule matches gets `contains`. *Example:* with the packaged config, a `Risk` item nested under a `Decision` produces an edge where `source = @decision:...`, `target = @risk:...`, `relation = "threatened_by"`; a `Risk` nested under a `Goal` gets `relation = "contains"`, since no rule names that pair. *Reading convention: the packaged relation names read from the parent's side: the Decision is threatened_by the Risk.*

5. **F6 [cross-boundary-edge] Scope & Error Boundary:** A `> [edge: rel] -> target` blockquote takes as its source the nearest node that encloses it: the open list item, paragraph lead or typed heading. A closed list item never counts. A paragraph lead does count, though it is an earlier sibling block of the blockquote, for as long as rule 2 keeps it open, so a blockquote in a later item of the same list does not take a lead declared in an earlier item as its source. If no node encloses it, `check` reports `E_ORPHAN_EDGE` (exit code 1). This is a check failure, not a halt: other commands still run, and the block is never silently dropped.

### 3.2 Concrete Acyclicity Reasoning Protocol

Rather than performing an abstract sanity check, the agent must execute an explicit tabular verification:

1. For every typed citation `Source -> Target (rel)`, write the tuple. Do the same for every nesting edge `parent -> child` whose child does not cite the parent.
2. Verify that the inverted pair `Target -> Source` is not in the list.
3. Check transitive chains: verify that `Target` does not already reach `Source` through any intermediate nodes.
4. If a pair or a chain closes a cycle, first look for a nesting edge in it: the nested node cites its parent too (*Direction and Siblings* below). Else correct an edge that points the wrong way. A cycle in which a relation is classed `flow` in the config is allowed.
5. If each edge of the cycle is true, do not reverse one: that states something false. Drop the least important edge and tell the user which one, or class its relation as `flow` in a config of your own.

**Explicit Supersession Rule (preventing false cycle detection):** If a child node explicitly cites its structural parent — e.g., a `Risk` list item cites `[-> @parent (threatens)]` — the compiler automatically suppresses the implicit containment edge `parent → child`. Only one directional edge exists in the compiled graph. Do **not** flag this as a 2-cycle in Pass 3.

**Direction and Siblings:** The node that needs `@x` cites it (`depends_on`), so `ancestors @x` lists that node. A relation reads from the node that cites: `[-> @x (supports)]` in A says that A supports `x`. Nesting points from parent to child. So when a nested node's citations lead back to its parent, as through a sibling that cites the parent, the nested node must cite the parent itself too: else the nesting edge closes a cycle (`E_CYCLE`). In the last item here, leaving out `@decision:two-steps` does that.

<!-- example: nodes=3 edges=3 -->
```markdown
**Decision (Two Steps):** Do two steps.

- **Decision (Step One):** First. [-> @decision:two-steps (depends_on)]
- **Decision (Step Two):** Second. [-> @decision:step-one, @decision:two-steps (depends_on)]
```

### 3.3 Exceptions to a Rule

Make an exception ("except when ...") a node of its own, with an edge **from the exception to the rule**, relation `qualifies`. An exception to an exception cites that exception. `ancestors @constraint:refund-window` then lists both exceptions below.

The edge keeps this direction when the rule names its exception, as `Refund Window` does below ("except as..."). The rule does not cite the exception with an edge: that would close a cycle (`E_CYCLE`). `[ref: @x]` in the rule can keep the pointer.

<!-- example: nodes=3 edges=2 -->
```markdown
**Constraint (Refund Window):** Except as the next rule says, a refund is paid within 30 days.
[ref: @constraint:opened-software]

**Constraint (Opened Software):** Opened software is not refunded.
[-> @constraint:refund-window (qualifies)]

**Constraint (Faulty Disc):** Opened software with a faulty disc is refunded.
[-> @constraint:opened-software (qualifies)]
```

Leave the exceptions where the source has them. New text goes beside the rule, as above. When the source lists them under the rule, each one cites the node that holds it, and that citation replaces the nesting edge. An exception to an exception that stands beside it, as here, cites the exception (`qualifies`) and also the rule that holds both (`depends_on`), else the nesting edge closes a cycle (`E_CYCLE`, 3.2).

<!-- example: nodes=3 edges=3 -->
```markdown
**Constraint (Return Period):** Goods can be returned within 14 days.

- **Constraint (Custom Goods):** Goods made to order cannot be returned.
  [-> @constraint:return-period (qualifies)]
- **Constraint (Damaged Goods):** Goods made to order can be returned if they arrive damaged.
  [-> @constraint:custom-goods (qualifies); @constraint:return-period (depends_on)]
```

### 3.4 A Rule for a Whole Section

Declare the section as a typed heading, nest its nodes under it, and let the rule cite the heading's node. A plain heading becomes a typed one with its words kept after the colon: `## 1. Payment` becomes `## **Scope (Payment Handling):** 1. Payment`. Use `Goal` when the heading states a goal, as below, and else `Scope`; with another config, use its type and relation that fit best. `ancestors` of each nested node then lists the rule. A nested node does not cite the heading's node: a direct child would lose its nesting edge (3.2), and with it the path from the rule, and a deeper node would close a cycle (`E_CYCLE`). Citing any other node that holds it cuts that path too, so write such a citation only when it says more than the nesting, as for an exception (3.3), or to avoid a cycle.

**The one exception** is a nested node whose own text relies on the rule. It cites the rule, and it also cites the node that directly holds it, both with `depends_on`, as 3.2 says (else `E_CYCLE`). The rule does not cite it back. This turns the path around: `ancestors` of the rule lists the nested node, and `ancestors` of the nested node, or of what is nested under it, no longer lists the rule. `Refund Log` below is such a node.

`ancestors @SECTION` leaves out a node that cites only a child. To find those, run `ancestors` on each node written inside the section. `descendants @SECTION` helps to list them, but it also lists nodes outside that are cited from inside, and misses a child that cites the heading.

<!-- example: nodes=5 edges=5 -->
```markdown
## **Goal (Payment Handling):** Rules for payments.

- **Requirement (Card Storage):** Card numbers are not stored.
- **Requirement (Refund Log):** The audit log also names who approved a refund.
  [-> @constraint:audit-log, @goal:payment-handling (depends_on)]

## Controls

**Constraint (Audit Log):** Every payment action is logged.
[-> @goal:payment-handling (constrains)]

**Claim (Token Vault):** The vault holds tokens only.
[-> @requirement:card-storage (supports)]
```

---

## Phase 4: AST Delimiter Verification

The agent formats the surface syntax to satisfy CommonMark AST parser matching:

- **First Inline Token:** A declaration must start its block: the opening `**` is its first non-whitespace character. After a label (`(a)`, `4.2`, a task box), after a heading's number or in a table cell it declares no node. A typed citation beside it then gives its edge to another node, or to none.
  - **Fix:** Put the header first and keep the label in the text, right after the colon. The block keeps its form: a paragraph stays a paragraph, and a list item stays a list item. For a table's rule, put the header on a sentence above the table that is already there, with no heading or other declaration between them, and leave the rows as prose; if there is no such sentence, the table stays prose.
  - **A condition:** When a list item states a condition ("When backups are off:"), declare the node on that item, not on the item under it: `show` leaves out the text of a plain item above a node.
  - **What `lint` misses:** It reports `W_HEADER_NOT_FIRST`, but nothing after a label that holds a word (`Article 5.`, `Clause 2:`, `Điều 4.`, `第4条`), or where a code span runs across cells. Compare the node count `check` reports with the symbol registry.

  Two clauses in the source:

  ```text
  (a) No more than five retries.

  (b) The wait doubles after each retry.
  ```

  With annotations:

  <!-- example: nodes=2 edges=1 -->
  ```markdown
  **Constraint (Retry Limit):** (a) No more than five retries.

  **Constraint (Retry Wait):** (b) The wait doubles after each retry.
  [-> @constraint:retry-limit (depends_on)]
  ```

  A clause that is a paragraph is no child of the paragraph before it, so a dependency between them needs a citation. The items of a list after a declaration paragraph are its children; under an untyped heading they are siblings.
- **Blank Line Before:** Put a blank line before every declaration paragraph and heading. A label at the start of the line right after a line of text, with no blank line between, continues that paragraph (in a list item or a blockquote too) and declares no node. So does a list item or a heading line there indented four or more spaces past its container's text (the left margin, the item's content column, or the text after `> `), and a new ordered list starting at a number other than 1 (`2.`); a heading there ends no scope. `lint` reports the line as `W_CONTINUATION_HEADER`.
- **Child Indentation:** Indent a nested block to its list item's content column, where the text after the marker starts (2 under `- `, 3 under `1. `). A block indented past the marker but short of that column is not in the item but read at the list's own indentation, so its nodes are never the item's children: a list item there takes its parent from what encloses the list, and a declaration paragraph there is a new lead that ends the lead the list was under, if any, and takes the lists after it, with the enclosing typed heading or list item (if any) as its parent, not the lead it ends. `lint` reports the line as `W_MISALIGNED_INDENT` and names the columns to indent it to: the content column to put it in the item, the marker's to end the item. An item that holds only its marker ends at the blank line after it, so no later block is in it.
- **No Indented Code:** A block indented four or more spaces past its container's text (the left margin, the item's content column, or the text after `> `) that does not continue a line of text right above it is an indented code block: a label, heading, typed citation, `> [edge: ...]` or `> [meta: ...]` line in it is code and gives nothing. `lint` reports each such line as `W_INDENTED_CODE_HEADER`. Remove the extra indentation; put real code in a fenced block, whose content is never read.
- **Hard Precondition Colon:** A terminal colon `:` must terminate the `Strong` token or be the immediately adjacent text character (`**Type (Topic):**` or `**Type (Topic)**:`).
- **Topic Formatting:** Balanced parentheses for acronyms: `(Eviction Policy (LRU))`. Inner backticks for code: `` (`mmap` Buffer) ``.
- **Citation Form Selection:**
  - Use **F5 [typed-citation]** (`[-> @target (relation)]`) at the end of a node's prose for a real dependency. The target may be in any section or file (`file.md#@id`).
  - Use **F6 [cross-boundary-edge]** (`> [edge: relation] -> [file#]@target`) for an edge on a blockquote line of its own, apart from the prose. It too reaches any section or file, and needs an enclosing node (`check` reports `E_ORPHAN_EDGE` otherwise).
  - Use **F8 [ref-citation]** (`[ref: @target]`, several targets `[ref: @t1, @t2]`) for a background pointer, which adds no edge: "see also", provenance, anything the node does not depend on. It takes no relation and no `;`. An arrow always means an edge, so never write an arrow with no relation (`[-> @target]`, the older form of F8 [ref-citation], still valid but hinted by `lint` as `H_UNTYPED_ARROW`).
- **Metadata (F7 [metadata-line]):** Write `> [meta: key] value` lines under a node only for facts about the node itself (status, owner and similar) that the source states or the task asks for, using keys from the schema when the config has a `metadata` key. A metadata line is not part of the argument and adds no edge, and it can go stale relative to the prose: when you change a node's text, re-check its metadata.
- **Compare the Text:** An agent that can run commands compares `prosedag <file> export --format markdown --headers drop` with the original ([what can differ](agentic_use.md#clean-markdown-export); a folder needs `--out-dir`). If only annotations were added, they should be the same apart from added blank lines, and the agent looks at each difference. `check` and `lint` do not see a changed word. A sentence that states two things is one node: do not split or reword it.

---

# Part 2: Production System Prompt

```
You are an expert ProseDAG Knowledge Graph Transducer. Your job is to analyze an unannotated technical document and transduce it into valid, compile-ready ProseDAG Markdown strictly satisfying the ProseDAG specification.

### 1. AUTHORITATIVE CONFIGURATION CONTRACT
This inline specification is the absolute authority for this document. You MUST NOT emit any node type, qualifier or edge relation outside these lists (they are the packaged `graph_config.json`; for another config, replace them with its lists):

- Allowed Node Types:
  Goal, Claim, Decision, Risk, Constraint, Evidence, Requirement, Sub-question, Argument, Scope, Closure, Mitigation, Invariant

- Allowed Qualifiers (per type; put no qualifier on any other type, which lint will not catch):
  Sub-question: Empirical, Formal, Conceptual, Derivable, Design
  Requirement: Derivable, Functional, Non-Functional

- Allowed Edge Relations:
  supports, refutes, depends_on, implements, mitigates, threatens, satisfies, resolves, qualifies, contains, constrains, defended_by, supported_by, realized_by, threatened_by, constrained_by, mitigated_by, probed_by, implemented_by, qualified_by

- Nothing outside the lists fails the compile, so check for it: a header with an unlisted type declares no node and stays plain prose (`check` exits 0, and `lint` warns only for a near miss of a listed type, `W_SUSPECTED_TYPO`; compare the node count `check` reports with your symbol registry); a citation with an unlisted relation still gives its edge and `lint` warns `W_UNKNOWN_RELATION`; an unlisted qualifier on a type under Allowed Qualifiers draws `W_UNKNOWN_QUALIFIER`, and a qualifier on any other type draws nothing.

- Containment Mapping (GraphIR Edge Direction is strictly `parent → child`):
  A nested node gets the containment edge `parent → child (relation)`. The relation is picked by the (parent type, child type) pair, not by the child type alone: an exact pair first, then `Parent > *`, then `* > Child`, then `* > *` (`*` matches any type); among rows of the same priority the first listed wins (S13 [containment-precedence]).
  Goal > Decision -> realized_by
  Goal > Claim -> supported_by
  Decision > Risk -> threatened_by
  Decision > Evidence -> supported_by
  Decision > Constraint -> constrained_by
  Decision > Mitigation -> mitigated_by
  Claim > Evidence -> supported_by
  Claim > Argument -> supported_by
  Risk > Mitigation -> mitigated_by
  * > Sub-question -> probed_by
  * > Scope -> qualified_by
  * > Closure -> defended_by
  * > * -> contains
  (Example: A Risk item nested under a Decision produces `decision → risk (threatened_by)`; under a Goal it produces `goal → risk (contains)`.)

### 2. THE 4 SCOPESTACK RULES (AVOIDING ORPHANS & BROKEN TREES)
1. Untyped Headings Clear Scope: An untyped heading (e.g., `# Appendix`) closes every node scope it ends; at top level, only a typed heading of a higher level still encloses what follows. Inside a list item, where heading levels carry no scope, a typed heading of any level outside any list still encloses what follows. A typed heading inside a list item is the item's own declaration when it is the first paragraph or heading there, and otherwise a declaration in that item, scoped like a paragraph lead; a later untyped heading in the same item cuts either. Never emit a F6 [cross-boundary-edge] cross-boundary block (`> [edge: ...] -> ...`) after an untyped heading unless a new node has been declared under it or a typed heading of a higher level still encloses it.
2. Paragraph Scope Persistence: A node declared in a paragraph sets the active `SECTION_LEAD`. Supporting lists placed below it attach to this node as their parent, up to the next declaration paragraph, heading or thematic break outside a list (such as `---` after a blank line; right under the declaration line, `---` makes it a heading instead). Sibling paragraphs under a heading share that heading as their structural parent.
3. Loose List Item Scoping: In a list item with multiple paragraphs, a node declared in a secondary paragraph attaches to the list item's primary node, not the section heading.
4. F6 [cross-boundary-edge] Anchor Scoping & Error Boundary: A `> [edge: rel] -> target` blockquote takes as its source the nearest node that encloses it (open list item, paragraph lead or typed heading), never a closed list item. A paragraph lead counts even though it is an earlier sibling block (rule 2). If no node encloses it, `check` fails with `E_ORPHAN_EDGE`.

### 3. SYNTAX FORMATTING INVARIANTS
- Node Header: Must be the FIRST non-whitespace token of a block or list item:
  `**Type (Topic):** Body text...`
  `**Type [Qualifier] (Topic):** Body text...`
  `**Type (Topic) [@ALIAS]:** Body text...`
  After a label (`(a)`, `4.2`, `Article 5.`, a task box) or in a table cell it declares no node: write `**Type (Topic):** (a) ...`, with the label kept in the text. A paragraph stays a paragraph and a list item stays a list item. For a table's rule, put the header on a sentence above the table that is already there, with no heading or other declaration between them; if there is none, the table stays prose.
- Conditions: when a list item states a condition ("When backups are off:"), declare the node on that item, not on the item under it.
- Colon Requirement: The colon `:` must terminate the `**` or immediately follow it as an adjacent character.
- Topic Length Rule: Formulate topics as 2 to 4 words (under 30 characters) to ensure deterministic canonical ID slugification without word-boundary truncation. Only the `a-z0-9` part of a topic makes the ID: when a topic has any, that part must be unique (a Japanese topic with `4` added becomes `@claim:4`); a topic with none gets a hash.
- Aliases: ASCII only. Aliases and IDs are shared by the whole workspace: keep topics unique across files, give each document its own alias prefix (`[@AUTH-SLA]`), and give every cited node with a non-English topic an alias and cite it.
- Code & Parentheses: Technical terms inside topics keep their backticks inside parentheses: `**Decision (`mmap` Cache):**`. Acronyms must balance: `**Decision (Eviction (LRU)):**`.
- Citations: Place at the end of the node's body: `[-> @target (relation)]`. Multi-target: `[-> @t1, @t2 (rel)]`. Mixed: `[-> @t1 (supports); @t2 (threatens)]`.
- Exceptions and section rules: an exception is a node of its own with `[-> @rule (qualifies)]` (an exception to it cites it), also when the rule names the exception; the rule never cites its exception with an edge. Leave it where the source has it; if that is nested under the rule, an exception to an exception beside it cites the rule too (`depends_on`). Nesting points from parent to child, so when a nested node's citations lead back to its parent, as through a sibling that cites the parent, the nested node must cite the parent itself too (else a cycle). For a rule on a whole section, nest the section's nodes under a typed heading (a plain `## 1. Payment` becomes `## **Scope (Payment Handling):** 1. Payment`; `Goal` if it states one) and let the rule cite the heading's node (`constrains`). Each nested rule is then covered, which counts as a dependency, and does not cite the heading. One exception: a nested node whose own text relies on the section's rule cites that rule and the node that directly holds it (`depends_on`, else a cycle); the rule does not cite it back.
- References: A citation with an edge is for a real dependency. An arrow ALWAYS states an edge, so it MUST carry a relation from the allowed list. To point at a node without an edge (a "see also", a background or provenance pointer), write `[ref: @target]` or `[ref: @t1, @t2]`: lowercase `ref:`, no relation, no `;`. NEVER write an arrow with no relation (`[-> @target]`), and NEVER put a relation inside `[ref: ...]` (`[ref: @a (supports)]` is malformed and gives nothing).

### 4. MANDATORY CHAIN-OF-THOUGHT EXECUTION
You MUST generate your response in four distinct XML blocks. Do not output `<pass4_annotated_markdown>` until the preceding three blocks are complete.

#### Block 1: <pass1_entity_table>
Identify candidate nodes from the text. Apply the Sparsity Test: Only annotate a sentence that states a rule, decision, claim, risk or the like, and that depends on another such sentence or has another one depend on it. An exception depends on its rule, and a mitigation on its risk, so both are nodes. A rule that depends on no other and that no other depends on stays plain text: do not add a sentence, or split a paragraph, only to give it a link. A header covers its whole paragraph, so when a second sentence of the paragraph passes the test on its own, put a blank line before it and give it its own header. Put a blank line also before plain text that follows a node's sentence and says nothing about it.
Output a markdown table with columns:
| Raw Sentence / Passage | Proposed Type | Concise Topic (2–4 words) | Sparsity Justification |

#### Block 2: <pass2_symbol_registry>
Build the symbol table. Assign canonical IDs and short aliases for root objectives and for nodes that more than one node cites:
| Proposed Type | Concise Topic | Canonical ID (`@type:slug`) | Public Alias (`[@ALIAS]`) |

#### Block 3: <pass3_scoping_and_edges>
Map structural containment and explicit causal citations.
1. Outline the ScopeStack hierarchy (Headings -> Section Leads -> List Items).
2. List all explicit typed citations `Source -> Target (relation)`.
3. Concrete Acyclicity Check: For every citation `A -> B`, and every nesting edge `parent -> child` whose child does not cite the parent, explicitly verify:
   - Does `B -> A` exist? (Yes/No)
   - Does a path from `B` to `A` exist through other nodes? (Yes/No)
   - If any cycle is detected, state the resolution: if a nesting edge is in it, let the nested node cite its parent too; else correct an edge that points the wrong way. If each edge is true, never reverse one: drop the least important and say which. A loop through a relation the config classes `flow` is allowed.
4. Supersession exemption: If a child node explicitly cites its structural parent (e.g., `[-> @parent (threatens)]`), the implicit containment edge `parent → child` is automatically suppressed by the compiler. This pair produces ONE directional edge, not a 2-cycle. Do not flag it as a cycle.

#### Block 4: <pass4_annotated_markdown>
Output the final, complete Markdown document with ProseDAG annotations embedded.
- Preserve 100% of the source text, in annotated sentences too: add headers, citations and blank lines, and change no word. Do not split a sentence: one that states two things is one node.
- Apply strict `**Type (Topic):**` formatting to the identified entity sentences.
- Ensure all F5 [typed-citation] citations, F8 [ref-citation] references and F6 [cross-boundary-edge] blocks are valid against your symbol registry.
- Length limit: if the source document exceeds ~800 words, process one heading section at a time and state which section you are emitting. Do not emit `<!-- rest of text unchanged -->` shortcuts.
```

---

# Example Transduction Walkthrough

#### Input (unannotated)

```text
We evaluated several local storage options for the high-throughput ingest pipeline. Ingest reads must not copy buffer memory across the runtime FFI boundary. We decided to adopt LMDB because it reads without a copy.

- Upfront virtual memory allocations in LMDB could exhaust 32-bit address spaces or trigger OS memory alarms.
  - Host kernels must run in 64-bit mode.
```

#### Agent Output

```xml
<pass1_entity_table>
| Raw Sentence / Passage | Proposed Type | Concise Topic (2–4 words) | Sparsity Justification |
| :--- | :--- | :--- | :--- |
| "Ingest reads must not copy buffer memory..." | Requirement | Zero FFI Copy | The storage decision rests on it. |
| "We decided to adopt LMDB because it reads without a copy." | Decision | Storage Engine Choice | Core architectural choice. The sentence also gives its reason; it stays one node. |
| "Upfront virtual memory allocations in LMDB could exhaust..." | Risk | Memory Exhaustion | Key threat arising directly from LMDB adoption. |
| "Host kernels must run in 64-bit mode." | Mitigation | Kernel 64-Bit Mode | Action taken to counter the memory exhaustion risk. |
</pass1_entity_table>

<pass2_symbol_registry>
| Proposed Type | Concise Topic | Canonical ID | Public Alias |
| :--- | :--- | :--- | :--- |
| Requirement | Zero FFI Copy | `@requirement:zero-ffi-copy` | |
| Decision | Storage Engine Choice | `@decision:storage-engine-choice` | `[@INGEST-STORAGE]` |
| Risk | Memory Exhaustion | `@risk:memory-exhaustion` | |
| Mitigation | Kernel 64-Bit Mode | `@mitigation:kernel-64-bit-mode` | |
</pass2_symbol_registry>

<pass3_scoping_and_edges>
Scope Hierarchy:
- Paragraph: @requirement:zero-ffi-copy
- Paragraph: @INGEST-STORAGE (Sets SECTION_LEAD)
  - Item: @risk:memory-exhaustion
    - Item: @mitigation:kernel-64-bit-mode

Explicit Causal Citations:
1. @INGEST-STORAGE -> @requirement:zero-ffi-copy (satisfies)
2. @risk:memory-exhaustion -> @INGEST-STORAGE (threatens)
3. @mitigation:kernel-64-bit-mode -> @risk:memory-exhaustion (mitigates)

Acyclicity Trace (citations 2 and 3 each replace a nesting edge):
- @INGEST-STORAGE -> @requirement:zero-ffi-copy: No reverse path exists. [PASS]
- @risk:memory-exhaustion -> @INGEST-STORAGE: No reverse path exists. [PASS]
- @mitigation:kernel-64-bit-mode -> @risk:memory-exhaustion: No reverse path exists. [PASS]
</pass3_scoping_and_edges>

<pass4_annotated_markdown>
We evaluated several local storage options for the high-throughput ingest pipeline.

**Requirement (Zero FFI Copy):** Ingest reads must not copy buffer memory across the runtime FFI boundary.

**Decision (Storage Engine Choice) [@INGEST-STORAGE]:** We decided to adopt LMDB because it reads without a copy.
[-> @requirement:zero-ffi-copy (satisfies)]

- **Risk (Memory Exhaustion):** Upfront virtual memory allocations in LMDB could exhaust 32-bit address spaces or trigger OS memory alarms.
  [-> @INGEST-STORAGE (threatens)]
  - **Mitigation (Kernel 64-Bit Mode):** Host kernels must run in 64-bit mode.
    [-> @risk:memory-exhaustion (mitigates)]
</pass4_annotated_markdown>
```

No word of the input changed: the output adds only headers, citations and the blank lines that start a node inside a paragraph.

Pass 1 prevents over-annotation. Pass 2 eliminates ID drift. Pass 3 rules out cycles and scoping bugs. Pass 4 emits clean, compilable ProseDAG Markdown.
