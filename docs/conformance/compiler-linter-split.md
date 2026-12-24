# S5 [`compiler-linter-split`] - Compiler vs. Linter Decoupling

Conformance examples for S5 [`compiler-linter-split`] in the [ProseDAG specification](../specification.md). The spec shows the plain case, `compiler-linter-split-1`; this file holds the others, from `compiler-linter-split-2`. Each example is an input, an optional config and the output a conforming implementation produces; [README.md](README.md) explains the format.

An unknown type far from every configured type produces neither a node nor a warning (S5 [compiler-linter-split]).

```markdown
**Banana (auth):** Not a type at all.
```

```json expected
{
  "nodes": {}
}
```

A `Strong` span of shape `Type (Topic)` with a configured type but no terminal colon is prose, with `W_MISSING_COLON` (S5 [compiler-linter-split]).

```markdown
**Claim (thesis)** is bold but has no colon.
```

```json expected
{
  "nodes": {},
  "lint": ["W_MISSING_COLON"]
}
```

A header in emphasis (single underscores here) with a configured type and a colon declares no node and lints `W_EMPHASIS_HEADER` (S5 [compiler-linter-split]).

```markdown
_Decision (auth):_ Emphasis, not strong.
```

```json expected
{
  "nodes": {},
  "lint": ["W_EMPHASIS_HEADER"]
}
```

A blank topic with a configured type and terminal colon declares no node and lints `W_MALFORMED_HEADER` (S4 [header-grammar], the balanced scan; S5 [compiler-linter-split]).

```markdown
**Decision ( ):** Blank topic.
```

```json expected
{
  "nodes": {},
  "lint": ["W_MALFORMED_HEADER"]
}
```

A list item that holds a typo of a configured type, with a qualifier, lints `W_SUSPECTED_TYPO` and declares no node (S5 [compiler-linter-split]).

```markdown
- **Sub-questoin [Empirical] (Threshold):** Does it scale?
```

```json expected
{
  "nodes": {},
  "lint": ["W_SUSPECTED_TYPO"]
}
```

A broken alias tag does not hide the other header warnings. An unlisted qualifier on a configured type also lints `W_UNKNOWN_QUALIFIER`, beside `W_MALFORMED_HEADER`, and the node is not declared (S5 [compiler-linter-split]; S12 [qualifier-policy]).

```markdown
**Requirement [Zzz] (E) [@a#]:** e.
```

```json expected
{
  "nodes": {},
  "lint": ["W_MALFORMED_HEADER", "W_UNKNOWN_QUALIFIER"]
}
```

A broken alias tag that is a bare tag, not an `@` tag, keeps the other warnings: the header is malformed and its unlisted qualifier is reported, and no node is declared (S5 [compiler-linter-split]; S12 [qualifier-policy]).

```markdown
**Requirement [Zzz] (E) [REQ]:** e.
```

```json expected
{
  "nodes": {},
  "lint": ["W_MALFORMED_HEADER", "W_UNKNOWN_QUALIFIER"]
}
```

A typo of a configured type with a broken alias tag and a colon lints `W_SUSPECTED_TYPO` alone (S5 [compiler-linter-split]).

```markdown
**Claimm (A) [@REQ#3]:** a.
```

```json expected
{
  "nodes": {},
  "lint": ["W_SUSPECTED_TYPO"]
}
```

A configured type with a broken alias tag and no colon lints `W_MISSING_COLON` (S5 [compiler-linter-split]).

```markdown
**Claim (A) [@REQ#3]** a.
```

```json expected
{
  "nodes": {},
  "lint": ["W_MISSING_COLON"]
}
```

A typo of a configured type with a broken alias tag and no colon lints `W_MISSING_COLON` (S5 [compiler-linter-split]; S4 [header-grammar]).

```markdown
**Claimm (A) [@REQ#3]** a.
```

```json expected
{
  "nodes": {},
  "lint": ["W_MISSING_COLON"]
}
```

A typo of a configured type with brackets after the topic that are no alias run lints `W_SUSPECTED_TYPO` (S5 [compiler-linter-split]).

```markdown
**Claimm (A) [@a[b]]:** a.
```

```json expected
{
  "nodes": {},
  "lint": ["W_SUSPECTED_TYPO"]
}
```

A configured type with brackets after the topic that are no alias run, and no colon, lints `W_MISSING_COLON` (S5 [compiler-linter-split]).

```markdown
**Claim (A) [@a[b]]** a.
```

```json expected
{
  "nodes": {},
  "lint": ["W_MISSING_COLON"]
}
```

An unconfigured type with a broken alias tag is prose, and lints nothing (S5 [compiler-linter-split]).

```markdown
**Note (D) [@REQ#9]:** x.
```

```json expected
{
  "nodes": {}
}
```

A header in emphasis that holds emphasis ends at its own closer, so one `W_EMPHASIS_HEADER` covers it, whichever delimiter is outer, and it declares no node (S5 [compiler-linter-split]).

```markdown
_*Decision (nest):*_ x.

_*Decision (a)*_: x.

*_Decision (a)_*: x.

*Decision (a *b* c):* x.
```

```json expected
{
  "nodes": {},
  "lint": ["W_EMPHASIS_HEADER", "W_EMPHASIS_HEADER", "W_EMPHASIS_HEADER", "W_EMPHASIS_HEADER"]
}
```

Emphasis headers whose topic holds escapes, entities or a code span lint one `W_EMPHASIS_HEADER` each and declare no node: the escapes are part of the header as written (S5 [compiler-linter-split]).

```markdown
*Decision (a\*b\*c):* x.

***Decision (a\*b\*c):*** x.

_Decision (a\*b\*c):_ x.

*Decision (a\`b\`c):* x.

*Decision (a\<b\>c):* x.

*Decision (a &amp;amp; b):* x.

*Decision (a \*\*b\*\* c):* x.

*Decision (a \_\_b\_\_ c):* x.

_Decision (a\_b\_c):_ x.

*Decision (\*auth\*):* x.

*Decision (a\\b):* x.

*Decision (a \[x\] b):* x.

*Decision (a\_b):* x.

*Decision (R&D):* x.
```

```json expected
{
  "nodes": {},
  "lint": [
    "W_EMPHASIS_HEADER", "W_EMPHASIS_HEADER", "W_EMPHASIS_HEADER", "W_EMPHASIS_HEADER",
    "W_EMPHASIS_HEADER", "W_EMPHASIS_HEADER", "W_EMPHASIS_HEADER", "W_EMPHASIS_HEADER",
    "W_EMPHASIS_HEADER", "W_EMPHASIS_HEADER", "W_EMPHASIS_HEADER", "W_EMPHASIS_HEADER",
    "W_EMPHASIS_HEADER", "W_EMPHASIS_HEADER"
  ]
}
```

An entity-encoded line break in a header keeps the header's own shape: each of these declares no node and lints the code of its shape, as the source text (S5 [compiler-linter-split]; S4 [header-grammar]).

```markdown
# D

*Decision (a&#10;b):* x.

**Decisoin (a&#10;b):** x.

**Claim (a&#10;b)** x.

*Decision (a&#13;b):* x.

**Decisoin (a&#13;b):** x.

**Claim (a&#13;b)** x.

*Decision (a&#12;b):* x.

**Decisoin (a&#12;b):** x.

**Claim (a&#12;b)** x.

*Decision (a&#x2028;b):* x.

**Decisoin (a&#x2028;b):** x.

**Claim (a&#x2028;b)** x.
```

```json expected
{
  "nodes": {},
  "lint": [
    "W_EMPHASIS_HEADER", "W_SUSPECTED_TYPO", "W_MISSING_COLON",
    "W_EMPHASIS_HEADER", "W_SUSPECTED_TYPO", "W_MISSING_COLON",
    "W_EMPHASIS_HEADER", "W_SUSPECTED_TYPO", "W_MISSING_COLON",
    "W_EMPHASIS_HEADER", "W_SUSPECTED_TYPO", "W_MISSING_COLON"
  ]
}
```

An emphasis header with brackets after the topic that are no alias run lints `W_EMPHASIS_HEADER` and declares no node (S5 [compiler-linter-split]).

```markdown
*Claim (A) [@a[b]]:* a.
```

```json expected
{
  "nodes": {},
  "lint": ["W_EMPHASIS_HEADER"]
}
```

Brackets with no space before them, in underscore emphasis, get the same warning (S5 [compiler-linter-split]).

```markdown
_Claim (A)[@x]:_ a.
```

```json expected
{
  "nodes": {},
  "lint": ["W_EMPHASIS_HEADER"]
}
```

Text after an alias tag, in emphasis, gets `W_EMPHASIS_HEADER` (S5 [compiler-linter-split]).

```markdown
*Claim (A) [@a] x:* a.
```

```json expected
{
  "nodes": {},
  "lint": ["W_EMPHASIS_HEADER"]
}
```

An unconfigured type in emphasis lints nothing, even with broken brackets after its topic (S5 [compiler-linter-split]).

```markdown
*Foo (A) [@a[b]]:* a.
```

```json expected
{
  "nodes": {}
}
```

A header that is prose skips only its own line. The other headers of the document still lint their own codes, and the declared node carries its unlisted qualifier (S5 [compiler-linter-split]; S12 [qualifier-policy]).

```markdown
# Doc

**Note (aside):** just prose, not a node.

**Claim (thesis)**
Missing colon.

**Claimm (typo):** typo here.

**Claim (second)**
Missing colon.

**Sub-question [Typo] (later):** Unknown qualifier after a typo line.
```

```json expected
{
  "nodes": {
    "@sub-question:later": {"type": "Sub-question", "topic": "later", "qualifier": "Typo", "line": 13}
  },
  "check": ["E_ORPHAN_NODE"],
  "lint": ["W_MISSING_COLON", "W_SUSPECTED_TYPO", "W_MISSING_COLON", "W_UNKNOWN_QUALIFIER"]
}
```

A one-letter configured type in emphasis lints `W_EMPHASIS_HEADER` on its own line, and the Strong header beside it declares its node (S5 [compiler-linter-split]; S4 [header-grammar], TypeName).

```markdown
**A (x):** a.

*A (z):* z.
```

```json config
{"types": ["A"]}
```

```json expected
{
  "nodes": {
    "@a:x": {"type": "A", "topic": "x", "line": 1}
  },
  "check": ["E_ORPHAN_NODE"],
  "lint": ["W_EMPHASIS_HEADER"]
}
```

A typo of a configured type whose Strong span holds a nested Strong span lints `W_SUSPECTED_TYPO` and declares no node (S5 [compiler-linter-split]).

```markdown
**Claimm (a __b__ c):** x.
```

```json expected
{
  "nodes": {},
  "lint": ["W_SUSPECTED_TYPO"]
}
```

A declaration header in single asterisks declares no node and lints `W_EMPHASIS_HEADER` (S5 [compiler-linter-split]).

```markdown
*Decision (auth6):* a.
```

```json expected
{
  "nodes": {},
  "lint": ["W_EMPHASIS_HEADER"]
}
```

A header in emphasis around a Strong span, with three asterisks, lints `W_EMPHASIS_HEADER` (S5 [compiler-linter-split]).

```markdown
***Decision (auth6):*** a.
```

```json expected
{
  "nodes": {},
  "lint": ["W_EMPHASIS_HEADER"]
}
```

A header in underscores around a Strong span lints `W_EMPHASIS_HEADER` (S5 [compiler-linter-split]).

```markdown
_**Decision (auth6):**_ a.
```

```json expected
{
  "nodes": {},
  "lint": ["W_EMPHASIS_HEADER"]
}
```

A header in triple underscores lints `W_EMPHASIS_HEADER` (S5 [compiler-linter-split]).

```markdown
___Decision (auth6):___ a.
```

```json expected
{
  "nodes": {},
  "lint": ["W_EMPHASIS_HEADER"]
}
```

A header in single asterisks around a Strong span with underscores lints `W_EMPHASIS_HEADER` (S5 [compiler-linter-split]).

```markdown
*__Decision (auth6):__* a.
```

```json expected
{
  "nodes": {},
  "lint": ["W_EMPHASIS_HEADER"]
}
```

A header in emphasis with the colon outside the emphasis lints `W_EMPHASIS_HEADER` (S5 [compiler-linter-split]).

```markdown
*Decision (auth6)*: a.
```

```json expected
{
  "nodes": {},
  "lint": ["W_EMPHASIS_HEADER"]
}
```

A header in underscore emphasis with the colon outside the emphasis lints `W_EMPHASIS_HEADER` (S5 [compiler-linter-split]).

```markdown
_Decision (auth6)_: a.
```

```json expected
{
  "nodes": {},
  "lint": ["W_EMPHASIS_HEADER"]
}
```

A header in three asterisks with the colon outside lints `W_EMPHASIS_HEADER` (S5 [compiler-linter-split]).

```markdown
***Decision (auth6)***: a.
```

```json expected
{
  "nodes": {},
  "lint": ["W_EMPHASIS_HEADER"]
}
```

A header in underscores around a Strong span with the colon outside lints `W_EMPHASIS_HEADER` (S5 [compiler-linter-split]).

```markdown
_**Decision (auth6)**_: a.
```

```json expected
{
  "nodes": {},
  "lint": ["W_EMPHASIS_HEADER"]
}
```

A colon between the closing delimiters of nested emphasis still makes an emphasis header (S5 [compiler-linter-split]).

```markdown
***Decision (auth6)**:* a.
```

```json expected
{
  "nodes": {},
  "lint": ["W_EMPHASIS_HEADER"]
}
```

A soft break inside an emphasis header is one space, and the header lints `W_EMPHASIS_HEADER` (S5 [compiler-linter-split]; S4 [header-grammar], softbreak normalization).

```markdown
*Decision
(auth6):* a.
```

```json expected
{
  "nodes": {},
  "lint": ["W_EMPHASIS_HEADER"]
}
```

A code span in the topic of an emphasis header lints `W_EMPHASIS_HEADER` (S5 [compiler-linter-split]).

```markdown
*Decision (`a`):* a.
```

```json expected
{
  "nodes": {},
  "lint": ["W_EMPHASIS_HEADER"]
}
```

A balanced nested topic in an emphasis header lints `W_EMPHASIS_HEADER` (S5 [compiler-linter-split]; S4 [header-grammar], the balanced scan).

```markdown
*Decision (a (b)):* a.
```

```json expected
{
  "nodes": {},
  "lint": ["W_EMPHASIS_HEADER"]
}
```

An emphasis header that opens a list item lints `W_EMPHASIS_HEADER` (S5 [compiler-linter-split]).

```markdown
- *Claim (thesis):* In a list item.
```

```json expected
{
  "nodes": {},
  "lint": ["W_EMPHASIS_HEADER"]
}
```

An emphasis header with a valid alias tag lints `W_EMPHASIS_HEADER` (S5 [compiler-linter-split]).

```markdown
*Claim (A) [@ok]:* a.
```

```json expected
{
  "nodes": {},
  "lint": ["W_EMPHASIS_HEADER"]
}
```

An emphasis header that opens the second list item lints `W_EMPHASIS_HEADER` on its own line (S5 [compiler-linter-split]).

```markdown
- One.
- *Claim (second):* b.
```

```json expected
{
  "nodes": {},
  "lint": ["W_EMPHASIS_HEADER"]
}
```

An emphasis header with an unbalanced topic lints `W_EMPHASIS_HEADER` (S5 [compiler-linter-split]; S4 [header-grammar], the balanced scan).

```markdown
*Decision (a(b):* a.
```

```json expected
{
  "nodes": {},
  "lint": ["W_EMPHASIS_HEADER"]
}
```

An emphasis header with a blank topic lints `W_EMPHASIS_HEADER` (S5 [compiler-linter-split]; S4 [header-grammar], the balanced scan).

```markdown
*Decision ( ):* a.
```

```json expected
{
  "nodes": {},
  "lint": ["W_EMPHASIS_HEADER"]
}
```

An emphasis header with a topic of several parenthesised groups lints `W_EMPHASIS_HEADER` (S5 [compiler-linter-split]; S4 [header-grammar], the balanced scan).

```markdown
*Decision (a) (b):* a.
```

```json expected
{
  "nodes": {},
  "lint": ["W_EMPHASIS_HEADER"]
}
```

An emphasis header with a malformed alias tag lints `W_EMPHASIS_HEADER`, and not `W_MALFORMED_HEADER` (S5 [compiler-linter-split]).

```markdown
*Claim (A) [@REQ#3]:* a.
```

```json expected
{
  "nodes": {},
  "lint": ["W_EMPHASIS_HEADER"]
}
```

An emphasis header with a malformed alias tag, in underscores, lints `W_EMPHASIS_HEADER`, and not `W_MALFORMED_HEADER` (S5 [compiler-linter-split]).

```markdown
_Claim (A) [@REQ#3]:_ a.
```

```json expected
{
  "nodes": {},
  "lint": ["W_EMPHASIS_HEADER"]
}
```

An emphasis header with a malformed alias tag, in three asterisks around a Strong span, lints `W_EMPHASIS_HEADER` (S5 [compiler-linter-split]).

```markdown
***Claim (A) [@REQ#3]:*** a.
```

```json expected
{
  "nodes": {},
  "lint": ["W_EMPHASIS_HEADER"]
}
```

An emphasis header with a malformed alias tag and the colon outside the emphasis lints `W_EMPHASIS_HEADER` (S5 [compiler-linter-split]).

```markdown
*Claim (A) [@REQ#3]*: a.
```

```json expected
{
  "nodes": {},
  "lint": ["W_EMPHASIS_HEADER"]
}
```

An emphasis span with a typo'd type lints nothing: the typo warning is for Strong headers (S5 [compiler-linter-split]).

```markdown
*Decisoin (auth6):* a.
```

```json expected
{
  "nodes": {}
}
```

An emphasis span with an unconfigured type lints nothing (S5 [compiler-linter-split]).

```markdown
*Note (aside):* unconfigured type is prose.
```

```json expected
{
  "nodes": {}
}
```

An emphasis span with an unconfigured type and a broken alias tag lints nothing (S5 [compiler-linter-split]).

```markdown
*Note (D) [@REQ#9]:* d.
```

```json expected
{
  "nodes": {}
}
```

An emphasis span with a bad alias and no colon is prose, and lints nothing (S5 [compiler-linter-split]).

```markdown
*Claim (A) [@REQ#3]* a.
```

```json expected
{
  "nodes": {}
}
```

An emphasis span with no colon is prose, and lints nothing (S5 [compiler-linter-split]).

```markdown
*Decision (auth6)* prose.
```

```json expected
{
  "nodes": {}
}
```

An emphasis span that is not the first child of its block is not a header, and lints nothing (S5 [compiler-linter-split]; F1 [node-declaration]).

```markdown
Prose with *Decision (auth):* mid-paragraph.
```

```json expected
{
  "nodes": {}
}
```

Emphasis with no type and no parenthesised group lints nothing (S5 [compiler-linter-split]).

```markdown
*just emphasis:* text.
```

```json expected
{
  "nodes": {}
}
```

The qualified form with the qualifier first, in parentheses, is prose and lints nothing (S5 [compiler-linter-split]; F2 [qualified-declaration]).

```markdown
*(Decision — Core) Auth:* f.
```

```json expected
{
  "nodes": {}
}
```

The same qualified form in underscores is prose and lints nothing (S5 [compiler-linter-split]; F2 [qualified-declaration]).

```markdown
_(Decision — Core) Auth:_ f.
```

```json expected
{
  "nodes": {}
}
```

The same qualified form in a list item is prose and lints nothing (S5 [compiler-linter-split]; F2 [qualified-declaration]).

```markdown
- *(Sub-question — Empirical) Hit rate:* y.
```

```json expected
{
  "nodes": {}
}
```

One other punctuation mark in the colon's place, inside the span, declares no node and lints `W_MISSING_COLON`: `.`, `,`, `;`, `!`, `?`, and the fullwidth `：` and `；` (S5 [compiler-linter-split]).

```markdown
**Claim (A).** x.

**Claim (B),** x.

**Claim (C);** x.

**Claim (D)!** x.

**Claim (E)?** x.

**Claim (F)：** x.

**Claim (G)；** x.
```

```json expected
{
  "nodes": {},
  "lint": ["W_MISSING_COLON", "W_MISSING_COLON", "W_MISSING_COLON", "W_MISSING_COLON", "W_MISSING_COLON", "W_MISSING_COLON", "W_MISSING_COLON"]
}
```

The same for a type within Levenshtein 2 of a configured type (S5 [compiler-linter-split]).

```markdown
**Claimm (A).** a.
```

```json expected
{
  "nodes": {},
  "lint": ["W_MISSING_COLON"]
}
```

More than one punctuation character in the colon's place is prose with no warning (S5 [compiler-linter-split]).

```markdown
**Claim (A)...** a.
```

```json expected
{
  "nodes": {}
}
```

Punctuation in the colon's place, followed by the colon, gets no header warning (S5 [compiler-linter-split]).

```markdown
**Claim (A).**: a.
```

```json expected
{
  "nodes": {}
}
```

A span with punctuation after the topic, of a type far from every configured one, is prose (S5 [compiler-linter-split]).

```markdown
**Note (see below).** a.
```

```json expected
{
  "nodes": {}
}
```

A header with a colon and no space before its topic declares no node and lints `W_MALFORMED_HEADER` (S5 [compiler-linter-split]).

```markdown
**Claim(A):** a.
```

```json expected
{
  "nodes": {},
  "lint": ["W_MALFORMED_HEADER"]
}
```

Without the space, a typo of a configured type lints `W_SUSPECTED_TYPO`, as with it (S5 [compiler-linter-split]).

```markdown
**Claimm(A):** a.
```

```json expected
{
  "nodes": {},
  "lint": ["W_SUSPECTED_TYPO"]
}
```

A qualifier written against its topic is a CommonMark link; the header declares no node and lints `W_MALFORMED_HEADER` (S5 [compiler-linter-split]).

```markdown
**Claim [Formal](A):** a.
```

```json expected
{
  "nodes": {},
  "lint": ["W_MALFORMED_HEADER"]
}
```

A qualifier or an alias tag that a link reference definition makes a link declares no node and lints `W_MALFORMED_HEADER`, also without the space before the topic (S5 [compiler-linter-split]).

```markdown
**Claim [Formal] (A):** a.

**Claim (B) [@b]:** b.

**Claim [Formal](C):** c.

[Formal]: /u
[@b]: /u
```

```json expected
{
  "nodes": {},
  "lint": ["W_MALFORMED_HEADER", "W_MALFORMED_HEADER", "W_MALFORMED_HEADER"]
}
```

A shortcut link in the topic is part of it, and a bold label that is no header gets no warning beside its definition (S5 [compiler-linter-split]).

```markdown
**Claim (a [l] b):** a.

**Note [l]:** b.

[l]: /u
```

```json expected
{
  "nodes": {"@claim:a-l-b": {"type": "Claim", "topic": "a l b", "line": 1}},
  "check": ["E_ORPHAN_NODE"]
}
```

White space written as a character reference before such a link counts as white space: the header lints `W_MALFORMED_HEADER` too (S4 [header-grammar]; S5 [compiler-linter-split]).

```markdown
**Claim&#32;[Formal](A):** a.
```

```json expected
{
  "nodes": {},
  "lint": ["W_MALFORMED_HEADER"]
}
```

A link that leads somewhere, or that stands after the topic, is no qualifier and topic: the span is prose with no warning (S5 [compiler-linter-split]).

```markdown
**Claim [the RFC](https://example.org):** a.

**Claim (A) [docs](u):** b.
```

```json expected
{
  "nodes": {}
}
```

Without the space and the colon, the span reads as a function call and gets no warning (S5 [compiler-linter-split]).

```markdown
**Claim(A)** a.
```

```json expected
{
  "nodes": {}
}
```

A declaration after a clause label declares no node and lints `W_HEADER_NOT_FIRST`; its typed citation gives its edge to the node above (S5 [compiler-linter-split]).

```markdown
**Goal (Uptime) [@UP]:** base.

**Claim (Prior):** prior. [-> @UP (supports)]

(a) **Constraint (Limit):** five. [-> @UP (constrains)]
```

```json expected
{
  "nodes": {"@goal:uptime": {"type": "Goal", "topic": "Uptime", "line": 1, "aliases": ["@UP"]}, "@claim:prior": {"type": "Claim", "topic": "Prior", "line": 3}},
  "edges": [["@claim:prior", "@goal:uptime", "supports"], ["@claim:prior", "@goal:uptime", "constrains"]],
  "refs": {"@goal:uptime": [[3, "@claim:prior"], [5, "@claim:prior"]]},
  "lint": ["W_HEADER_NOT_FIRST"]
}
```

With the label after the colon, the same clause declares its node, which is the edge's source (S5 [compiler-linter-split]).

```markdown
**Goal (Uptime) [@UP]:** base.

**Claim (Prior):** prior. [-> @UP (supports)]

- **Constraint (Limit):** (a) five. [-> @UP (constrains)]
```

```json expected
{
  "nodes": {"@goal:uptime": {"type": "Goal", "topic": "Uptime", "line": 1, "aliases": ["@UP"]}, "@claim:prior": {"type": "Claim", "topic": "Prior", "line": 3}, "@constraint:limit": {"type": "Constraint", "topic": "Limit", "line": 5, "parent": "@claim:prior"}},
  "edges": [["@claim:prior", "@goal:uptime", "supports"], ["@constraint:limit", "@goal:uptime", "constrains"], ["@claim:prior", "@constraint:limit", "contains"]],
  "refs": {"@goal:uptime": [[3, "@claim:prior"], [5, "@constraint:limit"]]}
}
```

A declaration right after a table cell's `|` declares no node (S5 [compiler-linter-split]).

```markdown
**Goal (Uptime) [@UP]:** base.

**Claim (Prior):** prior. [-> @UP (supports)]

| Rule | Text |
|---|---|
| 1 | **Constraint (Limit):** five. [-> @UP (constrains)] |
```

```json expected
{
  "nodes": {"@goal:uptime": {"type": "Goal", "topic": "Uptime", "line": 1, "aliases": ["@UP"]}, "@claim:prior": {"type": "Claim", "topic": "Prior", "line": 3}},
  "edges": [["@claim:prior", "@goal:uptime", "supports"], ["@claim:prior", "@goal:uptime", "constrains"]],
  "refs": {"@goal:uptime": [[3, "@claim:prior"], [7, "@claim:prior"]]},
  "lint": ["W_HEADER_NOT_FIRST"]
}
```

In a row of a GFM table the label is read from the last `|` before the header, so words in an earlier cell do not hide it (S5 [compiler-linter-split]).

```markdown
**Goal (Uptime) [@UP]:** base.

**Claim (Prior):** prior. [-> @UP (supports)]

| Rule | Text |
|---|---|
| Limits | (c) **Constraint (Limit):** five. |
```

```json expected
{
  "nodes": {"@goal:uptime": {"type": "Goal", "topic": "Uptime", "line": 1, "aliases": ["@UP"]}, "@claim:prior": {"type": "Claim", "topic": "Prior", "line": 3}},
  "edges": [["@claim:prior", "@goal:uptime", "supports"]],
  "refs": {"@goal:uptime": [[3, "@claim:prior"]]},
  "lint": ["W_HEADER_NOT_FIRST"]
}
```

With no table, a `|` after words separates nothing, and the line is prose (S5 [compiler-linter-split]).

```markdown
**Goal (Uptime) [@UP]:** base.

**Claim (Prior):** prior. [-> @UP (supports)]

Limits of the norm |x| (c) **Constraint (Limit):** five.
```

```json expected
{
  "nodes": {"@goal:uptime": {"type": "Goal", "topic": "Uptime", "line": 1, "aliases": ["@UP"]}, "@claim:prior": {"type": "Claim", "topic": "Prior", "line": 3}},
  "edges": [["@claim:prior", "@goal:uptime", "supports"]],
  "refs": {"@goal:uptime": [[3, "@claim:prior"]]}
}
```

A number before a header in a heading is a label: the heading declares no node and closes the lead above, so the edge has no source node (S5 [compiler-linter-split]).

```markdown
**Goal (Uptime) [@UP]:** base.

**Claim (Prior):** prior. [-> @UP (supports)]

## 4.2 **Constraint (Limit):** five. [-> @UP (constrains)]
```

```json expected
{
  "nodes": {"@goal:uptime": {"type": "Goal", "topic": "Uptime", "line": 1, "aliases": ["@UP"]}, "@claim:prior": {"type": "Claim", "topic": "Prior", "line": 3}},
  "edges": [["@claim:prior", "@goal:uptime", "supports"], [null, "@goal:uptime", "constrains"]],
  "refs": {"@goal:uptime": [[3, "@claim:prior"], [5, null]]},
  "check": ["E_ORPHAN_EDGE"],
  "lint": ["W_HEADER_NOT_FIRST"]
}
```

A task box is a label (S5 [compiler-linter-split]).

```markdown
- [ ] **Risk (Disk):** full.
```

```json expected
{
  "nodes": {},
  "lint": ["W_HEADER_NOT_FIRST"]
}
```

Two clauses on two lines of one paragraph each lint, and so does a label in bold with a dash (S5 [compiler-linter-split]).

```markdown
**(a)** **Claim (A):** a.
– b) **Claim (B):** b.
```

```json expected
{
  "nodes": {},
  "lint": ["W_HEADER_NOT_FIRST", "W_HEADER_NOT_FIRST"]
}
```

A line that starts with words is prose, and so is a line that starts with a code span or holds a near miss after a label (S5 [compiler-linter-split]).

```markdown
See **Claim (A):** a.

`(b)` **Claim (B):** b.

(c) **Claim (C)** c.

e.g. **Claim (D):** d.
```

```json expected
{
  "nodes": {}
}
```

A line that continues a paragraph lints `W_CONTINUATION_HEADER` only (S5 [compiler-linter-split]).

```markdown
Text.
2. **Claim (A):** a.
```

```json expected
{
  "nodes": {},
  "lint": ["W_CONTINUATION_HEADER"]
}
```
