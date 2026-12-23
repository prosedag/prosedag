# S8 [`scope-stack`] - Architecture

Conformance examples for S8 [`scope-stack`] in the [ProseDAG specification](../specification.md). The spec shows the plain case, `scope-stack-1`, a thematic break that closes a lead, `scope-stack-2`, and `W_SETEXT_DECLARATION`, `scope-stack-3`; this file holds the others, from `scope-stack-4`. Each example is an input, an optional config and the output a conforming implementation produces; [README.md](README.md) explains the format.

An untyped heading closes the SECTION_LEAD frame but not a heading of a lower level (a heading with more `#` marks does not close a shallower one), so the next item is a child of the Goal heading (S8 [scope-stack]; *Architecture*, *State Machine Implementation* `on_heading`).

```markdown
# **Goal (G):** g.

**Claim (A):** a.

## Notes

* **Evidence (E):** e.
```

```json expected
{
  "nodes": {
    "@goal:g": {"type": "Goal", "topic": "G", "line": 1},
    "@claim:a": {"type": "Claim", "topic": "A", "parent": "@goal:g", "line": 3},
    "@evidence:e": {"type": "Evidence", "topic": "E", "parent": "@goal:g", "line": 7}
  },
  "edges": [
    ["@goal:g", "@claim:a", "supported_by"],
    ["@goal:g", "@evidence:e", "contains"]
  ]
}
```

A heading scope runs until a later heading of its level or above: a level-2 heading closes the previous level-2 and level-3 headings, so the second Goal has no parent and owns the next paragraph (S8 [scope-stack]; *Architecture* "until a later heading of its level or above").

```markdown
## **Goal (G):** g.

### **Claim (A):** a.

## **Goal (H):** h.

**Claim (B):** b.
```

```json expected
{
  "nodes": {
    "@goal:g": {"type": "Goal", "topic": "G", "line": 1},
    "@claim:a": {"type": "Claim", "topic": "A", "parent": "@goal:g", "line": 3},
    "@goal:h": {"type": "Goal", "topic": "H", "line": 5},
    "@claim:b": {"type": "Claim", "topic": "B", "parent": "@goal:h", "line": 7}
  },
  "edges": [
    ["@goal:g", "@claim:a", "supported_by"],
    ["@goal:h", "@claim:b", "supported_by"]
  ]
}
```

Nested list items: a nested item is a child of its enclosing item, and a later item at the outer depth pops the inner frames and returns to the lead's scope (S8 [scope-stack]; *State Machine Implementation* `on_enter_list_item`, list-item rule 1).

```markdown
**Goal (G):** g.

- **Decision (D):** d.
  - **Risk (R):** r.
- **Claim (C):** c.
```

```json expected
{
  "nodes": {
    "@goal:g": {"type": "Goal", "topic": "G", "line": 1},
    "@decision:d": {"type": "Decision", "topic": "D", "parent": "@goal:g", "line": 3},
    "@risk:r": {"type": "Risk", "topic": "R", "parent": "@decision:d", "line": 4},
    "@claim:c": {"type": "Claim", "topic": "C", "parent": "@goal:g", "line": 5}
  },
  "edges": [
    ["@goal:g", "@decision:d", "realized_by"],
    ["@decision:d", "@risk:r", "threatened_by"],
    ["@goal:g", "@claim:c", "supported_by"]
  ]
}
```

Negative: a declaration paragraph after a list closes the list's frames and the previous lead, so it is not a child of anything; no containment edge is created (S8 [scope-stack]; *State Machine Implementation* `on_paragraph_node`, SECTION_LEAD Lifecycle item 1). The node with no edge is reported as `E_ORPHAN_NODE` (S21 [diagnostic-reporting]).

```markdown
**Decision (D):** d.

- **Risk (R):** r.

**Claim (C):** c.
```

```json expected
{
  "nodes": {
    "@decision:d": {"type": "Decision", "topic": "D", "line": 1},
    "@risk:r": {"type": "Risk", "topic": "R", "parent": "@decision:d", "line": 3},
    "@claim:c": {"type": "Claim", "topic": "C", "line": 5}
  },
  "edges": [
    ["@decision:d", "@risk:r", "threatened_by"]
  ],
  "check": ["E_ORPHAN_NODE"]
}
```

Sibling paragraphs under a heading share the heading as parent, and a list after a declaration attaches to the declaration just before it (S8 [scope-stack], section lead; S13 [containment-precedence]).

````markdown
## **Goal (Latency):** System SLA.

**Decision (Cache):** Cache in memory.

**Claim (Eviction):** Negligible overhead.

* **Risk (Memory):** Exhaustion risk.
````

```json expected
{
  "nodes": {
    "@goal:latency": {"type": "Goal", "topic": "Latency", "line": 1},
    "@decision:cache": {"type": "Decision", "topic": "Cache", "parent": "@goal:latency", "line": 3},
    "@claim:eviction": {"type": "Claim", "topic": "Eviction", "parent": "@goal:latency", "line": 5},
    "@risk:memory": {"type": "Risk", "topic": "Memory", "parent": "@claim:eviction", "line": 7}
  },
  "edges": [
    ["@claim:eviction", "@risk:memory", "contains"],
    ["@goal:latency", "@claim:eviction", "supported_by"],
    ["@goal:latency", "@decision:cache", "realized_by"]
  ]
}
```

A list item whose first block is a heading, as in `- ## **Claim (X):** body`, declares the node: X has no parent, and a later paragraph outside the list cites it and makes the edge (S8 [scope-stack], list-item rule 2).

````markdown
# Doc

- ## **Claim (X):** body

**Claim (Y):** cites. [-> @claim:x (supports)]
````

```json expected
{
  "nodes": {
    "@claim:x": {"type": "Claim", "topic": "X", "line": 3},
    "@claim:y": {"type": "Claim", "topic": "Y", "line": 5}
  },
  "edges": [
    ["@claim:y", "@claim:x", "supports"]
  ],
  "refs": {
    "@claim:x": [[5, "@claim:y"]]
  }
}
```

A nested item whose first block is a declaration on the same line, as in `- - **Claim (X):** body`, declares one node, with no parent (S8 [scope-stack], list-item rule 2).

````markdown
# Doc

- - **Claim (X):** body

**Claim (Y):** cites. [-> @claim:x (supports)]
````

```json expected
{
  "nodes": {
    "@claim:x": {"type": "Claim", "topic": "X", "line": 3},
    "@claim:y": {"type": "Claim", "topic": "Y", "line": 5}
  },
  "edges": [
    ["@claim:y", "@claim:x", "supports"]
  ],
  "refs": {
    "@claim:x": [[5, "@claim:y"]]
  }
}
```

A nested item whose declaration is on the line after its bare outer marker declares one node, and its line is the line of the declaration (S8 [scope-stack], list-item rule 2; S15 [data-model], `line`).

````markdown
# Doc

-
  - **Claim (X):** body

**Claim (Y):** cites. [-> @claim:x (supports)]
````

```json expected
{
  "nodes": {
    "@claim:x": {"type": "Claim", "topic": "X", "line": 4},
    "@claim:y": {"type": "Claim", "topic": "Y", "line": 6}
  },
  "edges": [
    ["@claim:y", "@claim:x", "supports"]
  ],
  "refs": {
    "@claim:x": [[6, "@claim:y"]]
  }
}
```

An ordered list nested in a bullet item, as in `- 1. **Claim (X):** body`, declares one node (S8 [scope-stack], list-item rule 2).

````markdown
# Doc

- 1. **Claim (X):** body

**Claim (Y):** cites. [-> @claim:x (supports)]
````

```json expected
{
  "nodes": {
    "@claim:x": {"type": "Claim", "topic": "X", "line": 3},
    "@claim:y": {"type": "Claim", "topic": "Y", "line": 5}
  },
  "edges": [
    ["@claim:y", "@claim:x", "supports"]
  ],
  "refs": {
    "@claim:x": [[5, "@claim:y"]]
  }
}
```

A blockquote that opens a nested list item holds that item's own declaration, whose parent is the enclosing item's node (S8 [scope-stack], list-item rule 2).

````markdown
# Doc

- **Claim (Parent):** p.
  - > **Claim (Quoted):** q.
````

```json expected
{
  "nodes": {
    "@claim:parent": {"type": "Claim", "topic": "Parent", "line": 3},
    "@claim:quoted": {"type": "Claim", "topic": "Quoted", "parent": "@claim:parent", "line": 4}
  },
  "edges": [
    ["@claim:parent", "@claim:quoted", "contains"]
  ]
}
```

A list nested in an item closes without closing the item: a later sibling of the nested item keeps the outer item as its parent, and its typed citation has that sibling as its source (S8 [scope-stack], list-item rule 1; S9 [supersession]).

````markdown
# Doc

- **Goal (P):** p.
  - **Claim (A):** a.
    - **Claim (B):** b.
  - **Claim (W):** w. [-> @claim:b (supports)]
````

```json expected
{
  "nodes": {
    "@goal:p": {"type": "Goal", "topic": "P", "line": 3},
    "@claim:a": {"type": "Claim", "topic": "A", "parent": "@goal:p", "line": 4},
    "@claim:b": {"type": "Claim", "topic": "B", "parent": "@claim:a", "line": 5},
    "@claim:w": {"type": "Claim", "topic": "W", "parent": "@goal:p", "line": 6}
  },
  "edges": [
    ["@claim:a", "@claim:b", "contains"],
    ["@claim:w", "@claim:b", "supports"],
    ["@goal:p", "@claim:a", "supported_by"],
    ["@goal:p", "@claim:w", "supported_by"]
  ],
  "refs": {
    "@claim:b": [[6, "@claim:w"]]
  }
}
```

An item that holds only a nested list does not end its outer item: the declaration in the nested list and the later sibling both take the outer item as parent (S8 [scope-stack], list-item rule 1).

````markdown
# Doc

- **Goal (P):** p.
  - - **Claim (X):** x.
  - **Claim (W):** w.
````

```json expected
{
  "nodes": {
    "@goal:p": {"type": "Goal", "topic": "P", "line": 3},
    "@claim:x": {"type": "Claim", "topic": "X", "parent": "@goal:p", "line": 4},
    "@claim:w": {"type": "Claim", "topic": "W", "parent": "@goal:p", "line": 5}
  },
  "edges": [
    ["@goal:p", "@claim:w", "supported_by"],
    ["@goal:p", "@claim:x", "supported_by"]
  ]
}
```

A heading that opens a list item is that item's declaration: the items after it are its siblings, and a later paragraph cites the outer item (S8 [scope-stack], list-item rule 2).

````markdown
# Doc

- **Goal (P):** p.
  - ## **Claim (X):** x.
  - **Claim (W):** w.

**Claim (Y):** y. [-> @goal:p (supports)]
````

```json expected
{
  "nodes": {
    "@goal:p": {"type": "Goal", "topic": "P", "line": 3},
    "@claim:x": {"type": "Claim", "topic": "X", "parent": "@goal:p", "line": 4},
    "@claim:w": {"type": "Claim", "topic": "W", "parent": "@goal:p", "line": 5},
    "@claim:y": {"type": "Claim", "topic": "Y", "line": 7}
  },
  "edges": [
    ["@claim:y", "@goal:p", "supports"],
    ["@goal:p", "@claim:w", "supported_by"],
    ["@goal:p", "@claim:x", "supported_by"]
  ],
  "refs": {
    "@goal:p": [[7, "@claim:y"]]
  }
}
```

A declaration in an item that holds no declaration of its own takes the nearest declared ancestor as parent (S8 [scope-stack], list-item rule 3).

````markdown
# Doc

- **Goal (P):** p.
  - plain text

    **Claim (X):** x.

**Claim (Y):** y. [-> @claim:x (supports)]
````

```json expected
{
  "nodes": {
    "@goal:p": {"type": "Goal", "topic": "P", "line": 3},
    "@claim:x": {"type": "Claim", "topic": "X", "parent": "@goal:p", "line": 6},
    "@claim:y": {"type": "Claim", "topic": "Y", "line": 8}
  },
  "edges": [
    ["@claim:y", "@claim:x", "supports"],
    ["@goal:p", "@claim:x", "supported_by"]
  ],
  "refs": {
    "@claim:x": [[8, "@claim:y"]]
  }
}
```

Declaration paragraphs in one item are siblings under the item, and a nested list attaches to the paragraph before it (S8 [scope-stack], list-item rule 3; S13 [containment-precedence]).

````markdown
# Doc

- **Goal (P):** p.

  **Claim (A):** a.

  **Claim (B):** b.

  - **Claim (C):** c.
````

```json expected
{
  "nodes": {
    "@goal:p": {"type": "Goal", "topic": "P", "line": 3},
    "@claim:a": {"type": "Claim", "topic": "A", "parent": "@goal:p", "line": 5},
    "@claim:b": {"type": "Claim", "topic": "B", "parent": "@goal:p", "line": 7},
    "@claim:c": {"type": "Claim", "topic": "C", "parent": "@claim:b", "line": 9}
  },
  "edges": [
    ["@claim:b", "@claim:c", "contains"],
    ["@goal:p", "@claim:a", "supported_by"],
    ["@goal:p", "@claim:b", "supported_by"]
  ]
}
```

A typed heading in a list item, after a declaration paragraph of that item, is declared, and the paragraph's item is its parent (S8 [scope-stack], list-item rule 3).

````markdown
# Doc

- **Goal (P):** p.

  ## **Claim (X):** x.
````

```json expected
{
  "nodes": {
    "@goal:p": {"type": "Goal", "topic": "P", "line": 3},
    "@claim:x": {"type": "Claim", "topic": "X", "parent": "@goal:p", "line": 5}
  },
  "edges": [
    ["@goal:p", "@claim:x", "supported_by"]
  ]
}
```

A declaration in a later item is not a child of the lead of the item before it, which has closed (S8 [scope-stack], list-item rule 1: closing an item closes its frames).

````markdown
# Doc

- **Goal (P):** p.

  **Claim (A):** a.
- **Claim (B):** b.
````

```json expected
{
  "nodes": {
    "@goal:p": {"type": "Goal", "topic": "P", "line": 3},
    "@claim:a": {"type": "Claim", "topic": "A", "parent": "@goal:p", "line": 5},
    "@claim:b": {"type": "Claim", "topic": "B", "line": 6}
  },
  "edges": [
    ["@goal:p", "@claim:a", "supported_by"]
  ],
  "check": ["E_ORPHAN_NODE"]
}
```

A declaration inside a nested list item that has no declaration of its own takes the lead before the list, A, as its parent, not the outer item (S8 [scope-stack], list-item rules 1 and 3).

````markdown
# Doc

- **Goal (P):** p.

  **Claim (A):** a.

  - plain

    **Claim (X):** x.
````

```json expected
{
  "nodes": {
    "@goal:p": {"type": "Goal", "topic": "P", "line": 3},
    "@claim:a": {"type": "Claim", "topic": "A", "parent": "@goal:p", "line": 5},
    "@claim:x": {"type": "Claim", "topic": "X", "parent": "@claim:a", "line": 9}
  },
  "edges": [
    ["@claim:a", "@claim:x", "contains"],
    ["@goal:p", "@claim:a", "supported_by"]
  ]
}
```

A fenced code block before the declaration in a list item does not stop the declaration, which is the item's own (S8 [scope-stack], list-item rule 2): one node, and it is isolated.

````markdown
# Doc

- ```
  code
  ```

  **Claim (X):** x.
````

```json expected
{
  "nodes": {
    "@claim:x": {"type": "Claim", "topic": "X", "line": 7}
  },
  "check": ["E_ORPHAN_NODE"]
}
```

An HTML block before the declaration in a list item does not stop the declaration: one node, and it is isolated (S8 [scope-stack], list-item rule 2).

````markdown
# Doc

- <div>x</div>

  **Claim (X):** x.
````

```json expected
{
  "nodes": {
    "@claim:x": {"type": "Claim", "topic": "X", "line": 5}
  },
  "check": ["E_ORPHAN_NODE"]
}
```

A thematic break before the declaration in a list item does not stop the declaration: one node, and it is isolated (S8 [scope-stack], list-item rule 2).

````markdown
# Doc

-
  ***

  **Claim (X):** x.
````

```json expected
{
  "nodes": {
    "@claim:x": {"type": "Claim", "topic": "X", "line": 6}
  },
  "check": ["E_ORPHAN_NODE"]
}
```

A thematic break in a list item closes the lead declared in that item, not the item: the nested list after the break goes to the item's node (S8 [scope-stack], *Thematic break*: in a list item, the leads declared in that item; no list item).

```markdown
- **Goal (G):** g.

  **Claim (A):** a.

  ---

  - **Risk (R):** r.
```

```json expected
{
  "nodes": {
    "@goal:g": {"type": "Goal", "topic": "G", "line": 1},
    "@claim:a": {"type": "Claim", "topic": "A", "parent": "@goal:g", "line": 3},
    "@risk:r": {"type": "Risk", "topic": "R", "parent": "@goal:g", "line": 7}
  },
  "edges": [
    ["@goal:g", "@claim:a", "supported_by"],
    ["@goal:g", "@risk:r", "contains"]
  ]
}
```

A thematic break between two lists after a lead: the first list is the lead's, the second is not (S8 [scope-stack], *Thematic break*).

```markdown
**Claim (A):** a.

- **Risk (R1):** r1.

---

- **Risk (R2):** r2.
```

```json expected
{
  "nodes": {
    "@claim:a": {"type": "Claim", "topic": "A", "line": 1},
    "@risk:r1": {"type": "Risk", "topic": "R1", "parent": "@claim:a", "line": 3},
    "@risk:r2": {"type": "Risk", "topic": "R2", "line": 7}
  },
  "edges": [
    ["@claim:a", "@risk:r1", "contains"]
  ],
  "check": ["E_ORPHAN_NODE"]
}
```

A `---` right under an untyped paragraph is a setext underline, not a thematic break: the paragraph is an untyped heading, which closes the lead as any heading does. Lint reports it, since it closes a lead (S8 [scope-stack], *Thematic break* and *Advisory (lint)*, `W_SETEXT_HEADING`).

```markdown
**Claim (A):** a.

Some text.
---

- **Risk (R):** r.
```

```json expected
{
  "nodes": {
    "@claim:a": {"type": "Claim", "topic": "A", "line": 1},
    "@risk:r": {"type": "Risk", "topic": "R", "line": 6}
  },
  "check": ["E_ORPHAN_NODE", "E_ORPHAN_NODE"],
  "lint": ["W_SETEXT_HEADING"]
}
```

A typed citation after a thematic break, outside any heading, has no enclosing node: it is an orphan edge, and the lead before the break is not its source (S8 [scope-stack], *Thematic break*; EC1 [root-level-citation], second bullet).

```markdown
**Claim (A):** a.

**Claim (B):** b.

---

After the break [-> @claim:a (supports)].
```

```json expected
{
  "nodes": {
    "@claim:a": {"type": "Claim", "topic": "A", "line": 1},
    "@claim:b": {"type": "Claim", "topic": "B", "line": 3}
  },
  "edges": [
    [null, "@claim:a", "supports"]
  ],
  "refs": {
    "@claim:a": [[7, null]]
  },
  "check": ["E_ORPHAN_EDGE", "E_ORPHAN_NODE"]
}
```

An F7 [metadata-line] line after a thematic break, outside any heading, has no node to set: the lead before the break keeps no metadata, and lint reports the line (S8 [scope-stack], *Thematic break*; S18 [metadata-grammar] item 4 and *Advisory (lint)*).

```markdown
**Claim (A):** a.

---

> [meta: status] open
```

```json expected
{
  "nodes": {
    "@claim:a": {"type": "Claim", "topic": "A", "line": 1}
  },
  "check": ["E_ORPHAN_NODE"],
  "lint": ["W_MALFORMED_METADATA"]
}
```

A thematic break closes no heading's scope: under a typed heading, the break closes the lead, and the list after it goes to the heading (S8 [scope-stack], *Thematic break*).

```markdown
## **Goal (G):** g.

**Claim (A):** a.

---

- **Risk (R):** r.
```

```json expected
{
  "nodes": {
    "@goal:g": {"type": "Goal", "topic": "G", "line": 1},
    "@claim:a": {"type": "Claim", "topic": "A", "parent": "@goal:g", "line": 3},
    "@risk:r": {"type": "Risk", "topic": "R", "parent": "@goal:g", "line": 7}
  },
  "edges": [
    ["@goal:g", "@claim:a", "supported_by"],
    ["@goal:g", "@risk:r", "contains"]
  ]
}
```

A spaced `* * *` is a thematic break, not a list item, and closes the lead like `---` (S8 [scope-stack], *Thematic break*: CommonMark's thematic break and its spaced forms).

```markdown
**Claim (A):** a.

* * *

- **Risk (R):** r.
```

```json expected
{
  "nodes": {
    "@claim:a": {"type": "Claim", "topic": "A", "line": 1},
    "@risk:r": {"type": "Risk", "topic": "R", "line": 5}
  },
  "check": ["E_ORPHAN_NODE", "E_ORPHAN_NODE"]
}
```

A thematic break in a blockquote outside a list closes the lead too (S8 [scope-stack], *Thematic break*: "a thematic break in a blockquote included").

```markdown
**Claim (A):** a.

> ---

- **Risk (R):** r.
```

```json expected
{
  "nodes": {
    "@claim:a": {"type": "Claim", "topic": "A", "line": 1},
    "@risk:r": {"type": "Risk", "topic": "R", "line": 5}
  },
  "check": ["E_ORPHAN_NODE", "E_ORPHAN_NODE"]
}
```

Negative: a thematic break in a list item closes only the leads declared in that item, so a lead declared outside the list stays open, and the declaration nested in the item after the break is its child (S8 [scope-stack], *Thematic break*; list-item rule 3).

```markdown
**Claim (A):** a.

- Plain item.

  ---

  - **Risk (R):** r.
```

```json expected
{
  "nodes": {
    "@claim:a": {"type": "Claim", "topic": "A", "line": 1},
    "@risk:r": {"type": "Risk", "topic": "R", "parent": "@claim:a", "line": 7}
  },
  "edges": [
    ["@claim:a", "@risk:r", "contains"]
  ]
}
```

A `===` right under a declaration line makes it a typed level-1 heading: it closes the level-2 section above it, so the claim has no parent, and its own scope holds the list. Lint reports the underline (S8 [scope-stack], *Advisory (lint)*).

```markdown
## **Goal (G):** g.

**Claim (A):** a.
===

- **Risk (R):** r.
```

```json expected
{
  "nodes": {
    "@goal:g": {"type": "Goal", "topic": "G", "line": 1},
    "@claim:a": {"type": "Claim", "topic": "A", "line": 3},
    "@risk:r": {"type": "Risk", "topic": "R", "parent": "@claim:a", "line": 6}
  },
  "edges": [
    ["@claim:a", "@risk:r", "contains"]
  ],
  "check": ["E_ORPHAN_NODE"],
  "lint": ["W_SETEXT_DECLARATION"]
}
```

Every spelling of a thematic break closes the lead: `***`, `___`, `- - -`, a longer indented run, a `***` right under the declaration line (it interrupts the paragraph, so it is no setext underline), and a break after prose, in the blockquote that holds the lead, in a nested blockquote after a lead outside it, or before a list in a blockquote. No risk has a parent (S8 [scope-stack], *Thematic break*).

```markdown
**Claim (A):** a.

***

- **Risk (R1):** r.

**Claim (B):** b.

___

- **Risk (R2):** r.

**Claim (C):** c.

Prose.

   ------

- **Risk (R3):** r.

**Claim (D):** d.
***

- **Risk (R4):** r.

**Claim (E):** e.
___

- **Risk (R5):** r.

**Claim (F):** f.
- - -

- **Risk (R6):** r.

> **Claim (H):** h.
>
> ---
>
> - **Risk (R7):** r.

**Claim (I):** i.

> > ***

- **Risk (R8):** r.

**Claim (J):** j.

- - -

> - **Risk (R9):** r.
```

```json expected
{
  "nodes": {
    "@claim:a": {"type": "Claim", "topic": "A", "line": 1},
    "@risk:r1": {"type": "Risk", "topic": "R1", "line": 5},
    "@claim:b": {"type": "Claim", "topic": "B", "line": 7},
    "@risk:r2": {"type": "Risk", "topic": "R2", "line": 11},
    "@claim:c": {"type": "Claim", "topic": "C", "line": 13},
    "@risk:r3": {"type": "Risk", "topic": "R3", "line": 19},
    "@claim:d": {"type": "Claim", "topic": "D", "line": 21},
    "@risk:r4": {"type": "Risk", "topic": "R4", "line": 24},
    "@claim:e": {"type": "Claim", "topic": "E", "line": 26},
    "@risk:r5": {"type": "Risk", "topic": "R5", "line": 29},
    "@claim:f": {"type": "Claim", "topic": "F", "line": 31},
    "@risk:r6": {"type": "Risk", "topic": "R6", "line": 34},
    "@claim:h": {"type": "Claim", "topic": "H", "line": 36},
    "@risk:r7": {"type": "Risk", "topic": "R7", "line": 40},
    "@claim:i": {"type": "Claim", "topic": "I", "line": 42},
    "@risk:r8": {"type": "Risk", "topic": "R8", "line": 46},
    "@claim:j": {"type": "Claim", "topic": "J", "line": 48},
    "@risk:r9": {"type": "Risk", "topic": "R9", "line": 52}
  },
  "check": ["E_ORPHAN_NODE", "E_ORPHAN_NODE", "E_ORPHAN_NODE", "E_ORPHAN_NODE", "E_ORPHAN_NODE", "E_ORPHAN_NODE", "E_ORPHAN_NODE", "E_ORPHAN_NODE", "E_ORPHAN_NODE", "E_ORPHAN_NODE", "E_ORPHAN_NODE", "E_ORPHAN_NODE", "E_ORPHAN_NODE", "E_ORPHAN_NODE", "E_ORPHAN_NODE", "E_ORPHAN_NODE", "E_ORPHAN_NODE", "E_ORPHAN_NODE"]
}
```

Negative: no thematic break in frontmatter, fenced code, indented code, an HTML block or the text of a paragraph, so the lead stays open (S8 [scope-stack], *Thematic break*).

````markdown
---
**Claim (X):** x.
---
**Claim (A):** a, and --- is a dash.

```
**Claim (X):** x.
---
```

    ---

<div>
**Claim (X):** x.
---
</div>

- **Risk (R):** r.
````

```json expected
{
  "nodes": {
    "@claim:a": {"type": "Claim", "topic": "A", "line": 4},
    "@risk:r": {"type": "Risk", "topic": "R", "parent": "@claim:a", "line": 18}
  },
  "edges": [
    ["@claim:a", "@risk:r", "contains"]
  ]
}
```

A thematic break closes no heading's scope and no list item, and one with nothing open (here at the top) closes nothing. After it, an F6 line, an F7 line or a typed citation takes its source from the typed heading (here one in a blockquote) or the item, not from the closed lead; in an item without a lead the break closes nothing (S8 [scope-stack], *Thematic break*).

```markdown
***

> ## **Goal (G):** g.

**Claim (B):** b.

---

> [edge: supports] -> @claim:b
> [meta: status] open

- **Decision (D):** d.

  **Claim (C):** c.

  ---

  See [-> @claim:b (refutes)].

- **Decision (E):** e.

  ---

  - **Risk (R):** r.
```

```json expected
{
  "nodes": {
    "@goal:g": {"type": "Goal", "topic": "G", "metadata": {"status": "open"}, "line": 3},
    "@claim:b": {"type": "Claim", "topic": "B", "parent": "@goal:g", "line": 5},
    "@decision:d": {"type": "Decision", "topic": "D", "parent": "@goal:g", "line": 12},
    "@claim:c": {"type": "Claim", "topic": "C", "parent": "@decision:d", "line": 14},
    "@decision:e": {"type": "Decision", "topic": "E", "parent": "@goal:g", "line": 20},
    "@risk:r": {"type": "Risk", "topic": "R", "parent": "@decision:e", "line": 24}
  },
  "edges": [
    ["@goal:g", "@claim:b", "supports"],
    ["@decision:d", "@claim:b", "refutes"],
    ["@goal:g", "@decision:d", "realized_by"],
    ["@decision:d", "@claim:c", "contains"],
    ["@goal:g", "@decision:e", "realized_by"],
    ["@decision:e", "@risk:r", "threatened_by"]
  ],
  "refs": {"@claim:b": [[18, "@decision:d"]]}
}
```

Which leads a break in a list item closes: those of that item, a lead in a blockquote and a break in a blockquote included, also in an undeclared item and after an untyped heading in the item. A lead of an enclosing item and a lead outside the list stay open (S8 [scope-stack], *Thematic break*).

```markdown
- Plain.

  **Claim (A):** a.

  ---

  - **Risk (R1):** r.

- **Goal (G):** g.

  **Claim (B):** b.

  > ---

  - **Risk (R2):** r.

  > **Claim (C):** c.

  ---

  - **Risk (R3):** r.

  **Claim (D):** d.

  - Plain.

    ---

  - **Risk (R4):** r.

  - Plain.

    **Claim (E):** e.

    ---

    - **Risk (R5):** r.

  ## Notes

  **Claim (F):** f.

  ---

  - **Risk (R6):** r.

**Claim (H):** h.

- **Goal (I):** i.

  ---

- **Risk (R7):** r.
```

```json expected
{
  "nodes": {
    "@claim:a": {"type": "Claim", "topic": "A", "line": 3},
    "@risk:r1": {"type": "Risk", "topic": "R1", "line": 7},
    "@goal:g": {"type": "Goal", "topic": "G", "line": 9},
    "@claim:b": {"type": "Claim", "topic": "B", "parent": "@goal:g", "line": 11},
    "@risk:r2": {"type": "Risk", "topic": "R2", "parent": "@goal:g", "line": 15},
    "@claim:c": {"type": "Claim", "topic": "C", "parent": "@goal:g", "line": 17},
    "@risk:r3": {"type": "Risk", "topic": "R3", "parent": "@goal:g", "line": 21},
    "@claim:d": {"type": "Claim", "topic": "D", "parent": "@goal:g", "line": 23},
    "@risk:r4": {"type": "Risk", "topic": "R4", "parent": "@claim:d", "line": 29},
    "@claim:e": {"type": "Claim", "topic": "E", "parent": "@claim:d", "line": 33},
    "@risk:r5": {"type": "Risk", "topic": "R5", "parent": "@claim:d", "line": 37},
    "@claim:f": {"type": "Claim", "topic": "F", "line": 41},
    "@risk:r6": {"type": "Risk", "topic": "R6", "line": 45},
    "@claim:h": {"type": "Claim", "topic": "H", "line": 47},
    "@goal:i": {"type": "Goal", "topic": "I", "parent": "@claim:h", "line": 49},
    "@risk:r7": {"type": "Risk", "topic": "R7", "parent": "@claim:h", "line": 53}
  },
  "edges": [
    ["@goal:g", "@claim:b", "supported_by"],
    ["@goal:g", "@risk:r2", "contains"],
    ["@goal:g", "@claim:c", "supported_by"],
    ["@goal:g", "@risk:r3", "contains"],
    ["@goal:g", "@claim:d", "supported_by"],
    ["@claim:d", "@risk:r4", "contains"],
    ["@claim:d", "@claim:e", "contains"],
    ["@claim:d", "@risk:r5", "contains"],
    ["@claim:h", "@goal:i", "contains"],
    ["@claim:h", "@risk:r7", "contains"]
  ],
  "check": ["E_ORPHAN_NODE", "E_ORPHAN_NODE", "E_ORPHAN_NODE", "E_ORPHAN_NODE"]
}
```

A setext underline under untyped text makes an untyped heading, which closes the lead. Text that declares no node draws no `W_SETEXT_DECLARATION` when underlined: an unconfigured type, a `Strong` span that is not first, a header without its colon. Only `Some text.` ends a scope, so only it draws `W_SETEXT_HEADING`; the underlines after it close nothing, and an ATX heading draws neither (S8 [scope-stack], *Thematic break* and *Advisory (lint)*).

```markdown
**Claim (A):** a.

Some text.
===

- **Risk (R):** r.

**Note (B):** b.
---

See **Claim (C):** c.
---

**Claim (D)** d.
---

## **Claim (E):** e.
```

```json expected
{
  "nodes": {
    "@claim:a": {"type": "Claim", "topic": "A", "line": 1},
    "@risk:r": {"type": "Risk", "topic": "R", "line": 6},
    "@claim:e": {"type": "Claim", "topic": "E", "line": 17}
  },
  "check": ["E_ORPHAN_NODE", "E_ORPHAN_NODE", "E_ORPHAN_NODE"],
  "lint": ["W_SETEXT_HEADING", "W_MISSING_COLON"]
}
```

A declaration underlined inside another declaration's reach, or in a list item, is a typed heading there: its own scope holds what follows, a later declaration paragraph included, and lint reports each underline (S8 [scope-stack], *Advisory (lint)*).

```markdown
## **Goal (G):** g.

**Constraint (T):** t.
---

- **Risk (R1):** r.

**Claim (B):** b.

- **Decision (D):** d.

  **Claim (A):** a.
  ---

  - **Risk (R2):** r.
```

```json expected
{
  "nodes": {
    "@goal:g": {"type": "Goal", "topic": "G", "line": 1},
    "@constraint:t": {"type": "Constraint", "topic": "T", "line": 3},
    "@risk:r1": {"type": "Risk", "topic": "R1", "parent": "@constraint:t", "line": 6},
    "@claim:b": {"type": "Claim", "topic": "B", "parent": "@constraint:t", "line": 8},
    "@decision:d": {"type": "Decision", "topic": "D", "parent": "@claim:b", "line": 10},
    "@claim:a": {"type": "Claim", "topic": "A", "parent": "@decision:d", "line": 12},
    "@risk:r2": {"type": "Risk", "topic": "R2", "parent": "@claim:a", "line": 15}
  },
  "edges": [
    ["@constraint:t", "@risk:r1", "contains"],
    ["@constraint:t", "@claim:b", "contains"],
    ["@claim:b", "@decision:d", "contains"],
    ["@decision:d", "@claim:a", "contains"],
    ["@claim:a", "@risk:r2", "contains"]
  ],
  "check": ["E_ORPHAN_NODE"],
  "lint": ["W_SETEXT_DECLARATION", "W_SETEXT_DECLARATION"]
}
```

A typed heading in a list item, other than the item's own declaration, is a declaration in that item, whatever its level. A thematic break in the item closes it like any lead, so the risk has no parent; a typed heading outside a list would stay open (S8 [scope-stack], *Thematic break*).

```markdown
- Notes.

  # **Goal (H):** h.

  ---

  - **Risk (R):** r.
```

```json expected
{
  "nodes": {
    "@goal:h": {"type": "Goal", "topic": "H", "line": 3},
    "@risk:r": {"type": "Risk", "topic": "R", "line": 7}
  },
  "check": ["E_ORPHAN_NODE", "E_ORPHAN_NODE"]
}
```

A heading in a blockquote outside a list closes what any heading of its level closes: here the claim's lead and the goal's `##` section, so the risk has no parent (S8 [scope-stack]).

```markdown
## **Goal (G):** g.

**Claim (A):** a.

> ## Notes

- **Risk (R):** r.
```

```json expected
{
  "nodes": {
    "@goal:g": {"type": "Goal", "topic": "G", "line": 1},
    "@claim:a": {"type": "Claim", "topic": "A", "parent": "@goal:g", "line": 3},
    "@risk:r": {"type": "Risk", "topic": "R", "line": 7}
  },
  "edges": [
    ["@goal:g", "@claim:a", "supported_by"]
  ],
  "check": ["E_ORPHAN_NODE"]
}
```

Tests `W_SETEXT_HEADING` with no lead open: a `---` under untyped text makes a level-2 heading, which closes the section of the typed `##` heading above it, so the list after it has no parent (S8 [scope-stack], *Advisory (lint)*).

```markdown
## **Goal (G):** g.

Notes
---

- **Risk (R):** r.
```

```json expected
{
  "nodes": {
    "@goal:g": {"type": "Goal", "topic": "G", "line": 1},
    "@risk:r": {"type": "Risk", "topic": "R", "line": 6}
  },
  "check": ["E_ORPHAN_NODE", "E_ORPHAN_NODE"],
  "lint": ["W_SETEXT_HEADING"]
}
```

Negative: under a typed `#` heading, a `---` under untyped text makes a level-2 heading, which closes no section of a higher level. It ends no scope, so lint reports nothing, and the list stays in the goal's section (S8 [scope-stack], *Advisory (lint)*, `W_SETEXT_HEADING`).

```markdown
# **Goal (G):** g.

Notes
---

- **Risk (R):** r.
```

```json expected
{
  "nodes": {
    "@goal:g": {"type": "Goal", "topic": "G", "line": 1},
    "@risk:r": {"type": "Risk", "topic": "R", "parent": "@goal:g", "line": 6}
  },
  "edges": [
    ["@goal:g", "@risk:r", "contains"]
  ]
}
```

A `===` under untyped text makes a level-1 heading, which closes the section of any typed heading above it, a `#` one included (S8 [scope-stack], *Advisory (lint)*, `W_SETEXT_HEADING`).

```markdown
# **Goal (G):** g.

Notes
===

- **Risk (R):** r.
```

```json expected
{
  "nodes": {
    "@goal:g": {"type": "Goal", "topic": "G", "line": 1},
    "@risk:r": {"type": "Risk", "topic": "R", "line": 6}
  },
  "check": ["E_ORPHAN_NODE", "E_ORPHAN_NODE"],
  "lint": ["W_SETEXT_HEADING"]
}
```

In a list item, a `---` indented to the item's text, under untyped text, makes an untyped heading in the item. It hides the item's node until the item ends, so the list nested after it has no parent, and lint reports it (S8 [scope-stack], *Advisory (lint)*, `W_SETEXT_HEADING`; list-item rule 2; EC2 [nested-typed-citation]).

```markdown
- **Claim (B):** b.

  Notes
  ---

  - **Risk (R):** r.
```

```json expected
{
  "nodes": {
    "@claim:b": {"type": "Claim", "topic": "B", "line": 1},
    "@risk:r": {"type": "Risk", "topic": "R", "line": 6}
  },
  "check": ["E_ORPHAN_NODE", "E_ORPHAN_NODE"],
  "lint": ["W_SETEXT_HEADING"]
}
```

Negative: an untyped heading in a list item does not hide a typed heading outside the list. With no lead and no declared item around it, it ends no scope, and lint reports nothing (S8 [scope-stack], *Advisory (lint)*, `W_SETEXT_HEADING`; EC2 [nested-typed-citation]).

```markdown
## **Goal (G):** g.

- Notes
  ---

  - **Risk (R):** r.
```

```json expected
{
  "nodes": {
    "@goal:g": {"type": "Goal", "topic": "G", "line": 1},
    "@risk:r": {"type": "Risk", "topic": "R", "parent": "@goal:g", "line": 6}
  },
  "edges": [
    ["@goal:g", "@risk:r", "contains"]
  ]
}
```

Tests list-item rule 2 with a code block first: the item's first block holds no inline, so the item is named by the declaration paragraph after it. That node is the item's frame, not a lead: the thematic break in the item does not close it, and the list after the break is its child (S8 [scope-stack], list-item rule 2 and *Thematic break*).

````markdown
**Claim (A):** a.

- ```
  x
  ```

  **Claim (B):** b.

  ---

  - **Risk (R):** r.
````

```json expected
{
  "nodes": {
    "@claim:a": {"type": "Claim", "topic": "A", "line": 1},
    "@claim:b": {"type": "Claim", "topic": "B", "parent": "@claim:a", "line": 7},
    "@risk:r": {"type": "Risk", "topic": "R", "parent": "@claim:b", "line": 11}
  },
  "edges": [
    ["@claim:a", "@claim:b", "contains"],
    ["@claim:b", "@risk:r", "contains"]
  ]
}
```

A thematic break as an item's first block: the declaration paragraph after it names the item, so an F6 line after a later break in the item takes the item's node as its source, not the lead outside the list. The explicit edge supersedes the containment edge between the two (S8 [scope-stack], list-item rule 2; S9 [supersession]).

```markdown
**Claim (A):** a.

- ***

  **Claim (B):** b.

  ---

  > [edge: supports] -> @claim:a
```

```json expected
{
  "nodes": {
    "@claim:a": {"type": "Claim", "topic": "A", "line": 1},
    "@claim:b": {"type": "Claim", "topic": "B", "parent": "@claim:a", "line": 5}
  },
  "edges": [
    ["@claim:b", "@claim:a", "supports"]
  ]
}
```

An HTML block as an item's first block: the declaration paragraph after it names the item, so a typed citation after a later break in the item takes the item's node as its source (S8 [scope-stack], list-item rule 2; S9 [supersession]).

```markdown
**Claim (A):** a.

- <div>x</div>

  **Claim (B):** b.

  ---

  See [-> @claim:a (supports)].
```

```json expected
{
  "nodes": {
    "@claim:a": {"type": "Claim", "topic": "A", "line": 1},
    "@claim:b": {"type": "Claim", "topic": "B", "parent": "@claim:a", "line": 5}
  },
  "edges": [
    ["@claim:b", "@claim:a", "supports"]
  ],
  "refs": {
    "@claim:a": [[9, "@claim:b"]]
  }
}
```

A blockquote as an item's first block is read into: the declaration paragraph in it names the item, and the break later in the item does not close it (S8 [scope-stack], list-item rule 2).

```markdown
**Claim (A):** a.

- > **Claim (B):** b.

  ---

  - **Risk (R):** r.
```

```json expected
{
  "nodes": {
    "@claim:a": {"type": "Claim", "topic": "A", "line": 1},
    "@claim:b": {"type": "Claim", "topic": "B", "parent": "@claim:a", "line": 3},
    "@risk:r": {"type": "Risk", "topic": "R", "parent": "@claim:b", "line": 7}
  },
  "edges": [
    ["@claim:a", "@claim:b", "contains"],
    ["@claim:b", "@risk:r", "contains"]
  ]
}
```

A typed heading that the item's reading reaches past a code block names the item, as a declaration paragraph there does: its `line` is the heading's, and the break later in the item does not close it (S8 [scope-stack], list-item rule 2).

````markdown
**Claim (A):** a.

- ```
  x
  ```

  ## **Claim (B):** b.

  ---

  - **Risk (R):** r.
````

```json expected
{
  "nodes": {
    "@claim:a": {"type": "Claim", "topic": "A", "line": 1},
    "@claim:b": {"type": "Claim", "topic": "B", "parent": "@claim:a", "line": 7},
    "@risk:r": {"type": "Risk", "topic": "R", "parent": "@claim:b", "line": 11}
  },
  "edges": [
    ["@claim:a", "@claim:b", "contains"],
    ["@claim:b", "@risk:r", "contains"]
  ]
}
```

A typed heading in a blockquote that opens an item names the item, so the declaration paragraph after it in the item is its child (S8 [scope-stack], list-item rules 2 and 3).

```markdown
**Claim (A):** a.

- > ## **Claim (B):** b.

  **Claim (C):** c.
```

```json expected
{
  "nodes": {
    "@claim:a": {"type": "Claim", "topic": "A", "line": 1},
    "@claim:b": {"type": "Claim", "topic": "B", "parent": "@claim:a", "line": 3},
    "@claim:c": {"type": "Claim", "topic": "C", "parent": "@claim:b", "line": 5}
  },
  "edges": [
    ["@claim:a", "@claim:b", "contains"],
    ["@claim:b", "@claim:c", "contains"]
  ]
}
```

Two declarations after a code block: the first names the item, and the second is a declaration in that item, so its child; the nested list goes to the second, the item's lead (S8 [scope-stack], list-item rules 2 and 3).

````markdown
**Claim (A):** a.

- ```
  x
  ```

  **Claim (B):** b.

  **Claim (C):** c.

  - **Risk (R):** r.
````

```json expected
{
  "nodes": {
    "@claim:a": {"type": "Claim", "topic": "A", "line": 1},
    "@claim:b": {"type": "Claim", "topic": "B", "parent": "@claim:a", "line": 7},
    "@claim:c": {"type": "Claim", "topic": "C", "parent": "@claim:b", "line": 9},
    "@risk:r": {"type": "Risk", "topic": "R", "parent": "@claim:c", "line": 11}
  },
  "edges": [
    ["@claim:a", "@claim:b", "contains"],
    ["@claim:b", "@claim:c", "contains"],
    ["@claim:c", "@risk:r", "contains"]
  ]
}
```

Negative: untyped prose is the first paragraph the item's reading reaches, so the item is undeclared. The declaration after it is a lead in the item, which the break closes: the list after the break goes to the lead outside the list (S8 [scope-stack], list-item rules 2 and 3, *Thematic break*).

````markdown
**Claim (A):** a.

- ```
  x
  ```

  Prose.

  **Claim (B):** b.

  ---

  - **Risk (R):** r.
````

```json expected
{
  "nodes": {
    "@claim:a": {"type": "Claim", "topic": "A", "line": 1},
    "@claim:b": {"type": "Claim", "topic": "B", "parent": "@claim:a", "line": 9},
    "@risk:r": {"type": "Risk", "topic": "R", "parent": "@claim:a", "line": 13}
  },
  "edges": [
    ["@claim:a", "@claim:b", "contains"],
    ["@claim:a", "@risk:r", "contains"]
  ]
}
```

Negative: an untyped heading that the item's reading reaches leaves the item undeclared, and it cuts the lead outside the list until the item ends, so the declaration after it has no parent (S8 [scope-stack], list-item rule 2; EC2 [nested-typed-citation]).

````markdown
**Claim (A):** a.

- ```
  x
  ```

  ## Notes

  **Claim (B):** b.
````

```json expected
{
  "nodes": {
    "@claim:a": {"type": "Claim", "topic": "A", "line": 1},
    "@claim:b": {"type": "Claim", "topic": "B", "line": 9}
  },
  "check": ["E_ORPHAN_NODE", "E_ORPHAN_NODE"]
}
```

Negative: the item's reading stops at a nested list, whose items declare their own nodes, so the item is undeclared and the declaration after the nested list is a lead in the item (S8 [scope-stack], list-item rules 2 and 3).

````markdown
**Claim (A):** a.

- ```
  x
  ```

  - **Risk (R):** r.

  **Claim (B):** b.
````

```json expected
{
  "nodes": {
    "@claim:a": {"type": "Claim", "topic": "A", "line": 1},
    "@risk:r": {"type": "Risk", "topic": "R", "parent": "@claim:a", "line": 7},
    "@claim:b": {"type": "Claim", "topic": "B", "parent": "@claim:a", "line": 9}
  },
  "edges": [
    ["@claim:a", "@risk:r", "contains"],
    ["@claim:a", "@claim:b", "contains"]
  ]
}
```

In a nested item, a thematic break first: the declaration after it names the nested item, whose node is the child of the enclosing item's node; the break later in the nested item does not close it (S8 [scope-stack], list-item rules 1 to 3).

```markdown
- **Claim (O):** o.

  - ***

    **Claim (B):** b.

    ---

    - **Risk (R):** r.
```

```json expected
{
  "nodes": {
    "@claim:o": {"type": "Claim", "topic": "O", "line": 1},
    "@claim:b": {"type": "Claim", "topic": "B", "parent": "@claim:o", "line": 5},
    "@risk:r": {"type": "Risk", "topic": "R", "parent": "@claim:b", "line": 9}
  },
  "edges": [
    ["@claim:o", "@claim:b", "contains"],
    ["@claim:b", "@risk:r", "contains"]
  ]
}
```

Every block without inline text is passed over, and a blockquote is read into: indented code, a blockquote that holds only a break, a link reference definition, a tilde fence followed by `___`, and an HTML comment. The declaration can also be a setext heading, or stand in a nested blockquote. Each item is named by it, so the declaration after it in the same item is its child (S8 [scope-stack], list-item rules 2 and 3).

```markdown
**Claim (A):** a.

-     code

  **Claim (B):** b.

  **Claim (B2):** b2.

- > ***

  > > **Claim (C):** c.

  **Claim (C2):** c2.

- [x]: /u

  **Claim (D):** d.

  **Claim (D2):** d2.

- ~~~
  x
  ~~~

  ___

  **Claim (E):** e.
  ===

  **Claim (E2):** e2.

- <!-- c -->

  **Claim (F):** f.

  **Claim (F2):** f2.
```

```json expected
{
  "nodes": {
    "@claim:a": {"type": "Claim", "topic": "A", "line": 1},
    "@claim:b": {"type": "Claim", "topic": "B", "parent": "@claim:a", "line": 5},
    "@claim:b2": {"type": "Claim", "topic": "B2", "parent": "@claim:b", "line": 7},
    "@claim:c": {"type": "Claim", "topic": "C", "parent": "@claim:a", "line": 11},
    "@claim:c2": {"type": "Claim", "topic": "C2", "parent": "@claim:c", "line": 13},
    "@claim:d": {"type": "Claim", "topic": "D", "parent": "@claim:a", "line": 17},
    "@claim:d2": {"type": "Claim", "topic": "D2", "parent": "@claim:d", "line": 19},
    "@claim:e": {"type": "Claim", "topic": "E", "parent": "@claim:a", "line": 27},
    "@claim:e2": {"type": "Claim", "topic": "E2", "parent": "@claim:e", "line": 30},
    "@claim:f": {"type": "Claim", "topic": "F", "parent": "@claim:a", "line": 34},
    "@claim:f2": {"type": "Claim", "topic": "F2", "parent": "@claim:f", "line": 36}
  },
  "edges": [
    ["@claim:a", "@claim:b", "contains"],
    ["@claim:b", "@claim:b2", "contains"],
    ["@claim:a", "@claim:c", "contains"],
    ["@claim:c", "@claim:c2", "contains"],
    ["@claim:a", "@claim:d", "contains"],
    ["@claim:d", "@claim:d2", "contains"],
    ["@claim:a", "@claim:e", "contains"],
    ["@claim:e", "@claim:e2", "contains"],
    ["@claim:a", "@claim:f", "contains"],
    ["@claim:f", "@claim:f2", "contains"]
  ],
  "lint": ["W_SETEXT_DECLARATION"]
}
```

Negative: untyped prose in a blockquote and a nested list in a blockquote stop the reading, so two declarations after either are siblings. The item's end stops it too: the item that holds only a break does not take the declaration of the next one. An HTML block that holds the declaration's line declares nothing (S8 [scope-stack], list-item rules 2 and 3).

```markdown
**Claim (A):** a.

- > Quoted.

  **Claim (B):** b.

  **Claim (B2):** b2.

- > - **Risk (R):** r.

  **Claim (C):** c.

  **Claim (C2):** c2.

- ***
- **Claim (D):** d.
- <div>
  **Claim (H):** h.
```

```json expected
{
  "nodes": {
    "@claim:a": {"type": "Claim", "topic": "A", "line": 1},
    "@claim:b": {"type": "Claim", "topic": "B", "parent": "@claim:a", "line": 5},
    "@claim:b2": {"type": "Claim", "topic": "B2", "parent": "@claim:a", "line": 7},
    "@risk:r": {"type": "Risk", "topic": "R", "parent": "@claim:a", "line": 9},
    "@claim:c": {"type": "Claim", "topic": "C", "parent": "@claim:a", "line": 11},
    "@claim:c2": {"type": "Claim", "topic": "C2", "parent": "@claim:a", "line": 13},
    "@claim:d": {"type": "Claim", "topic": "D", "parent": "@claim:a", "line": 16}
  },
  "edges": [
    ["@claim:a", "@claim:b", "contains"],
    ["@claim:a", "@claim:b2", "contains"],
    ["@claim:a", "@risk:r", "contains"],
    ["@claim:a", "@claim:c", "contains"],
    ["@claim:a", "@claim:c2", "contains"],
    ["@claim:a", "@claim:d", "contains"]
  ]
}
```
