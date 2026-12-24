# S4 [`header-grammar`] - Node Declaration Header Grammar (Forms F1 [node-declaration] & F2 [qualified-declaration])

Conformance examples for S4 [`header-grammar`] in the [ProseDAG specification](../specification.md). The spec shows the plain case, `header-grammar-1`; this file holds the others, from `header-grammar-2`. Each example is an input, an optional config and the output a conforming implementation produces; [README.md](README.md) explains the format.

The colon may be the leading character of the adjacent text sibling instead of the last character inside the `Strong` span (S4 [header-grammar], rule 4 and the delimiter check).

```markdown
**Claim (Latency)**: Body after an outside colon.
```

```json expected
{
  "nodes": {
    "@claim:latency": {"type": "Claim", "topic": "Latency", "line": 1}
  },
  "check": ["E_ORPHAN_NODE"]
}
```

A header that wraps across lines is normalized to one space per line break (S4 [header-grammar], softbreak normalization); `line` is the line on which the header text starts (S15 [data-model]).

```markdown
**Decision (Primary Storage
Architecture):** Body.
```

```json expected
{
  "nodes": {
    "@decision:primary-storage-architecture": {"type": "Decision", "topic": "Primary Storage Architecture", "line": 1}
  },
  "check": ["E_ORPHAN_NODE"]
}
```

Negative: an alias tag that breaks the `Alias` grammar means the header declares no node, and lint reports `W_MALFORMED_HEADER` (S4 [header-grammar], rule 3; S5 [compiler-linter-split]).

```markdown
**Claim (A) [@REQ#3]:** Bad alias.
```

```json expected
{
  "nodes": {},
  "lint": ["W_MALFORMED_HEADER"]
}
```

Negative: a topic of several parenthesised groups is not a `TopicName`, so no node and `W_MALFORMED_HEADER` (S4 [header-grammar], the balanced scan; S5 [compiler-linter-split]).

```markdown
**Decision (a) (b):** Two groups.
```

```json expected
{
  "nodes": {},
  "lint": ["W_MALFORMED_HEADER"]
}
```

A declaration header whose topic has unbalanced parentheses declares no node and lints `W_MALFORMED_HEADER` (S4 [header-grammar], the balanced scan; S5 [compiler-linter-split]).

```markdown
**Decision (a(b):** z.
```

```json expected
{
  "nodes": {},
  "lint": ["W_MALFORMED_HEADER"]
}
```

A close parenthesis that no open one balances makes the topic malformed: no node, and `W_MALFORMED_HEADER` (S4 [header-grammar], the balanced scan).

```markdown
**Decision (a) b):** z.
```

```json expected
{
  "nodes": {},
  "lint": ["W_MALFORMED_HEADER"]
}
```

Two parenthesised groups with no space between them are not one TopicName: no node, and `W_MALFORMED_HEADER` (S4 [header-grammar], the balanced scan).

```markdown
**Decision (a)(b):** z.
```

```json expected
{
  "nodes": {},
  "lint": ["W_MALFORMED_HEADER"]
}
```

A soft break between the type and the topic reads as one space, so the header declares its node on the line where it starts (S4 [header-grammar], softbreak normalization).

```markdown
**Claim
(A):** a.
```

```json expected
{
  "nodes": {
    "@claim:a": {"type": "Claim", "topic": "A", "line": 1}
  },
  "check": ["E_ORPHAN_NODE"]
}
```

A backslash hard break between the type and the topic also reads as one space (S4 [header-grammar], softbreak normalization).

```markdown
**Claim\
(A):** a.
```

```json expected
{
  "nodes": {
    "@claim:a": {"type": "Claim", "topic": "A", "line": 1}
  },
  "check": ["E_ORPHAN_NODE"]
}
```

A header split by a soft break with no colon is prose, and lints `W_MISSING_COLON` (S4 [header-grammar]; S5 [compiler-linter-split]).

```markdown
**Decision
(auth)** no colon.
```

```json expected
{
  "nodes": {},
  "lint": ["W_MISSING_COLON"]
}
```

A typo of a configured type, split by a soft break and with a colon, declares no node and lints `W_SUSPECTED_TYPO` (S5 [compiler-linter-split]; S4 [header-grammar], softbreak normalization).

```markdown
**Decisoin
(auth):** typo.
```

```json expected
{
  "nodes": {},
  "lint": ["W_SUSPECTED_TYPO"]
}
```

An emphasis header split by a soft break is still an emphasis header: no node, and `W_EMPHASIS_HEADER` (S5 [compiler-linter-split]; S4 [header-grammar], softbreak normalization).

```markdown
*Decision
(auth):* emphasis.
```

```json expected
{
  "nodes": {},
  "lint": ["W_EMPHASIS_HEADER"]
}
```

A backslash hard break in a header with no colon lints `W_MISSING_COLON` (S4 [header-grammar]).

```markdown
**Decision\
(auth)** no colon.
```

```json expected
{
  "nodes": {},
  "lint": ["W_MISSING_COLON"]
}
```

A typo of a configured type, split by a backslash hard break and with a colon, lints `W_SUSPECTED_TYPO` (S5 [compiler-linter-split]; S4 [header-grammar], softbreak normalization).

```markdown
**Decisoin\
(auth):** typo.
```

```json expected
{
  "nodes": {},
  "lint": ["W_SUSPECTED_TYPO"]
}
```

An emphasis header split by a backslash hard break lints `W_EMPHASIS_HEADER` (S5 [compiler-linter-split]; S4 [header-grammar], softbreak normalization).

```markdown
*Decision\
(auth):* emphasis.
```

```json expected
{
  "nodes": {},
  "lint": ["W_EMPHASIS_HEADER"]
}
```

A malformed topic in a Strong span with no colon, for a type within Levenshtein 2 of a configured type, lints `W_MISSING_COLON`. The malformed topic hides no other header warning (S4 [header-grammar]; S5 [compiler-linter-split]).

```markdown
**Decisoin (a(b)** z.
```

```json expected
{
  "nodes": {},
  "lint": ["W_MISSING_COLON"]
}
```

A blank topic in a Strong span with no colon lints `W_MISSING_COLON` (S4 [header-grammar]; S5 [compiler-linter-split]).

```markdown
**Decision ( )** z.
```

```json expected
{
  "nodes": {},
  "lint": ["W_MISSING_COLON"]
}
```

A malformed topic in emphasis with a colon lints `W_EMPHASIS_HEADER`, and declares no node (S5 [compiler-linter-split]; S4 [header-grammar], the balanced scan).

```markdown
*Decision (a(b):* z.
```

```json expected
{
  "nodes": {},
  "lint": ["W_EMPHASIS_HEADER"]
}
```

A Strong span whose type is not configured, and is not within Levenshtein 2 of a configured type, is prose with no warning (S4 [header-grammar], Core Compiler Pass; S5 [compiler-linter-split]).

```markdown
**Note ( ):** unconfigured type is prose.
```

```json expected
{
  "nodes": {}
}
```

A topic of several parenthesised groups with no terminal colon is prose, with no header warning (S4 [header-grammar]; S5 [compiler-linter-split]).

```markdown
**Claim (1) and Claim (2)** prose.
```

```json expected
{
  "nodes": {}
}
```

Three parenthesised groups with no terminal colon are prose, with no header warning (S4 [header-grammar]; S5 [compiler-linter-split]).

```markdown
**Risk (a) (b) (c)** text.
```

```json expected
{
  "nodes": {}
}
```

With the colon, a topic of several groups is not a TopicName: no node, and `W_MALFORMED_HEADER` (S4 [header-grammar], the balanced scan).

```markdown
**Claim (1) and Claim (2):** z.
```

```json expected
{
  "nodes": {},
  "lint": ["W_MALFORMED_HEADER"]
}
```

An alias run with one invalid tag declares no node, and lints `W_MALFORMED_HEADER` (S4 [header-grammar], rule 3).

```markdown
**Claim (C) [@ok] [@REQ!4]:** c.
```

```json expected
{
  "nodes": {},
  "lint": ["W_MALFORMED_HEADER"]
}
```

An alias tag with a space inside it breaks the Alias grammar: no node, and `W_MALFORMED_HEADER` (S4 [header-grammar], rule 3).

```markdown
**Claim (D) [@a b]:** d.
```

```json expected
{
  "nodes": {},
  "lint": ["W_MALFORMED_HEADER"]
}
```

An empty alias tag breaks the Alias grammar: no node, and `W_MALFORMED_HEADER` (S4 [header-grammar], rule 3). The qualifier before the topic is accepted, since its type has no `qualifiers` entry (S12 [qualifier-policy]).

```markdown
**Decision [Q-x] (E) [@]:** e.
```

```json expected
{
  "nodes": {},
  "lint": ["W_MALFORMED_HEADER"]
}
```

A bracket after the topic that does not start with `@` is no Alias: no node, and `W_MALFORMED_HEADER` (S4 [header-grammar], rule 3).

```markdown
**Claim (F) [REQ]:** f.
```

```json expected
{
  "nodes": {},
  "lint": ["W_MALFORMED_HEADER"]
}
```

A valid alias tag declares the node with that alias, and lints nothing (S4 [header-grammar], rule 3; S3 [alias-resolution]).

```markdown
**Claim (G) [@REQ_3]:** g.
```

```json expected
{
  "nodes": {
    "@claim:g": {"type": "Claim", "topic": "G", "aliases": ["@REQ_3"], "line": 1}
  },
  "check": ["E_ORPHAN_NODE"]
}
```

A run of valid alias tags declares the node with all of them, in declaration order (S4 [header-grammar], rule 3; S3 [alias-resolution]).

```markdown
**Claim (H) [@x.y:z-1] [@W2]:** h.
```

```json expected
{
  "nodes": {
    "@claim:h": {"type": "Claim", "topic": "H", "aliases": ["@x.y:z-1", "@W2"], "line": 1}
  },
  "check": ["E_ORPHAN_NODE"]
}
```

An unconfigured type with a broken alias tag is prose, and lints nothing (S4 [header-grammar], Core Compiler Pass; S5 [compiler-linter-split]).

```markdown
**Note (D) [@REQ#9]:** unconfigured type is prose.
```

```json expected
{
  "nodes": {}
}
```

Brackets after the topic that hold a nested bracket are no run of alias tags: no node, and `W_MALFORMED_HEADER` (S4 [header-grammar], rule 3).

```markdown
**Claim (A) [@a[b]]:** a.
```

```json expected
{
  "nodes": {},
  "lint": ["W_MALFORMED_HEADER"]
}
```

A doubled bracket after the topic is no alias tag: no node, and `W_MALFORMED_HEADER` (S4 [header-grammar], rule 3).

```markdown
**Claim (A) [[@a]]:** a.
```

```json expected
{
  "nodes": {},
  "lint": ["W_MALFORMED_HEADER"]
}
```

A stray closing bracket after an alias tag breaks the alias run: no node, and `W_MALFORMED_HEADER` (S4 [header-grammar], rule 3).

```markdown
**Claim (A) [@a]]:** a.
```

```json expected
{
  "nodes": {},
  "lint": ["W_MALFORMED_HEADER"]
}
```

Two alias tags with no space between them, the second one invalid, break the alias run: no node, and `W_MALFORMED_HEADER` (S4 [header-grammar], rule 3).

```markdown
**Claim (A) [@ok][@b#]:** a.
```

```json expected
{
  "nodes": {},
  "lint": ["W_MALFORMED_HEADER"]
}
```

An alias tag with no space before it, and an invalid tag, make the header malformed: no node, and `W_MALFORMED_HEADER` (S4 [header-grammar], rule 3).

```markdown
**Claim (A)[@REQ#3]:** a.
```

```json expected
{
  "nodes": {},
  "lint": ["W_MALFORMED_HEADER"]
}
```

Text after an alias tag, before the colon, makes the alias run malformed: no node, and `W_MALFORMED_HEADER` (S4 [header-grammar], rule 3).

```markdown
**Claim (A) [@a#] x:** a.
```

```json expected
{
  "nodes": {},
  "lint": ["W_MALFORMED_HEADER"]
}
```

Text after the topic that is not bracketed makes the Strong span ordinary prose: no node, and no warning (S4 [header-grammar]; S5 [compiler-linter-split]).

```markdown
**Claim (A) and more:** x.
```

```json expected
{
  "nodes": {}
}
```

A run of valid alias tags after the topic declares the node, and lints nothing (S4 [header-grammar], rule 3).

```markdown
**Claim (A) [@ok] [@b]:** x.
```

```json expected
{
  "nodes": {
    "@claim:a": {"type": "Claim", "topic": "A", "aliases": ["@ok", "@b"], "line": 1}
  },
  "check": ["E_ORPHAN_NODE"]
}
```

A bracket in the body, with no citation target inside it, leaves the declaration a node and lints nothing (S4 [header-grammar]; S6 [citation-grammar]).

```markdown
**Claim (A):** [x] y.
```

```json expected
{
  "nodes": {
    "@claim:a": {"type": "Claim", "topic": "A", "line": 1}
  },
  "check": ["E_ORPHAN_NODE"]
}
```

An unconfigured type with broken brackets after the topic is prose, and lints nothing (S4 [header-grammar], Core Compiler Pass).

```markdown
**Foo (A) [@a[b]]:** a.
```

```json expected
{
  "nodes": {}
}
```

A topic that holds a nested Strong span is read as one header. Its unbalanced topic is malformed: no node, and `W_MALFORMED_HEADER` (S4 [header-grammar], the balanced scan).

```markdown
**Claim (a __b__ c(d):** x.
```

```json expected
{
  "nodes": {},
  "lint": ["W_MALFORMED_HEADER"]
}
```

A near miss whose Strong span holds a nested Strong span, with no colon, lints `W_MISSING_COLON` (S4 [header-grammar]).

```markdown
**Claim (a __b__ c)** x.
```

```json expected
{
  "nodes": {},
  "lint": ["W_MISSING_COLON"]
}
```

Two closing parentheses before any opening one break the balance rule: no node, and `W_MALFORMED_HEADER` (S4 [header-grammar], the balanced scan).

```markdown
**Decision (a)) ((b):** x.
```

```json expected
{
  "nodes": {},
  "lint": ["W_MALFORMED_HEADER"]
}
```

A one-letter type name is a TypeName when it is configured (S4 [header-grammar], TypeName). Each of the three declarations is a node, and the citation of the third gives its edge (F1 [node-declaration]).

```markdown
# Doc

**A (x):** single.

**Ab (y):** two.

**Claim (B):** b [-> @a:x (supports)]
```

```json config
{"types": ["A", "Ab", "Claim"]}
```

```json expected
{
  "nodes": {
    "@a:x": {"type": "A", "topic": "x", "line": 3},
    "@ab:y": {"type": "Ab", "topic": "y", "line": 5},
    "@claim:b": {"type": "Claim", "topic": "B", "line": 7}
  },
  "edges": [["@claim:b", "@a:x", "supports"]],
  "refs": {"@a:x": [[7, "@claim:b"]]},
  "check": ["E_ORPHAN_NODE"]
}
```

With three configured types `A`, `Ab` and `Claim`, an emphasis header of the one-letter type `A` lints `W_EMPHASIS_HEADER` on its own line and declares no node, while the Strong headers around it declare their nodes (S5 [compiler-linter-split]; S4 [header-grammar], TypeName).

```markdown
# Doc

**A (x):** single.

**Ab (y):** two.

**Claim (B):** b [-> @a:x (supports)]

*A (z):* emphasis.
```

```json config
{"types": ["A", "Ab", "Claim"]}
```

```json expected
{
  "nodes": {
    "@a:x": {"type": "A", "topic": "x", "line": 3},
    "@ab:y": {"type": "Ab", "topic": "y", "line": 5},
    "@claim:b": {"type": "Claim", "topic": "B", "line": 7}
  },
  "edges": [["@claim:b", "@a:x", "supports"]],
  "refs": {"@a:x": [[7, "@claim:b"]]},
  "check": ["E_ORPHAN_NODE"],
  "lint": ["W_EMPHASIS_HEADER"]
}
```

Of five declaration-shaped lines, only the balanced topic declares a node. The malformed topics, the header with no colon and the emphasis header lint, each by its own code (S4 [header-grammar]; S5 [compiler-linter-split]).

```markdown
# Doc

**Decision (c (d)):** v.

**Decision ( ):** z.

**Decision (a(b):** z.

**Decisoin (a(b)** z.

*Decision (a(b):* z.
```

```json expected
{
  "nodes": {
    "@decision:c-d": {"type": "Decision", "topic": "c (d)", "line": 3}
  },
  "check": ["E_ORPHAN_NODE"],
  "lint": ["W_MALFORMED_HEADER", "W_MALFORMED_HEADER", "W_MISSING_COLON", "W_EMPHASIS_HEADER"]
}
```

Eleven declaration-shaped headers in separate paragraphs: each declares no node, and lints the one code its shape gets. A malformed topic or alias gets `W_MALFORMED_HEADER`, a typo of a configured type gets `W_SUSPECTED_TYPO`, and a span with no colon gets `W_MISSING_COLON` (S4 [header-grammar]; S5 [compiler-linter-split]).

```markdown
__Decision (a(b):__ x.

**Decision (a(b)**: x.

__Decision ( )__: x.

**Decision (a) (b)**: x.

**Claim (A) [@REQ#3]**: x.

__Claim (A) [@REQ#3]:__ x.

**Decisoin ( ):** x.

**Decisoin [Core] (a):** x.

**Decisoin (a) [@x]:** x.

__Decisoin (a)__: x.

__Decision (a)__ x.
```

```json expected
{
  "nodes": {},
  "lint": [
    "W_MALFORMED_HEADER", "W_MALFORMED_HEADER", "W_MALFORMED_HEADER",
    "W_MALFORMED_HEADER", "W_MALFORMED_HEADER", "W_MALFORMED_HEADER",
    "W_SUSPECTED_TYPO", "W_SUSPECTED_TYPO", "W_SUSPECTED_TYPO", "W_SUSPECTED_TYPO",
    "W_MISSING_COLON"
  ]
}
```

Five headers with a line break or a code span in them: a soft or backslash break in a header is one space, and a code span keeps its backticks. Each declares no node and lints its own shape's code (S4 [header-grammar], softbreak normalization; S5 [compiler-linter-split]).

```markdown
**Decisoin
(a):** x.

**Decisoin\
(a):** x.

**Decisoin (`a`):** x.

*Decision
(auth6):* x.

*Decision (`a`):* x.
```

```json expected
{
  "nodes": {},
  "lint": ["W_SUSPECTED_TYPO", "W_SUSPECTED_TYPO", "W_SUSPECTED_TYPO", "W_EMPHASIS_HEADER", "W_EMPHASIS_HEADER"]
}
```

Spaces may stand before the terminal colon, also after an alias tag (S4 [header-grammar], `HeaderWs?` before `':'`).

```markdown
**Claim (X) [@X1] :** x.
```

```json expected
{
  "nodes": {
    "@claim:x": {
      "type": "Claim",
      "topic": "X",
      "line": 1,
      "aliases": [
        "@X1"
      ]
    }
  },
  "check": [
    "E_ORPHAN_NODE"
  ]
}
```

A line break before the terminal colon is normalised to a space, which the grammar allows there (S4 [header-grammar], *Softbreak normalization*).

```markdown
**Decision (A)
:** z.
```

```json expected
{
  "nodes": {
    "@decision:a": {
      "type": "Decision",
      "topic": "A",
      "line": 1
    }
  },
  "check": [
    "E_ORPHAN_NODE"
  ]
}
```

A character reference that decodes to whitespace before the `Strong` span is whitespace, so the span is still the first non-whitespace child (S4 [header-grammar], pre-filter).

```markdown
&nbsp;**Claim (X):** x.
```

```json expected
{
  "nodes": {
    "@claim:x": {
      "type": "Claim",
      "topic": "X",
      "line": 1
    }
  },
  "check": [
    "E_ORPHAN_NODE"
  ]
}
```

An escaped or entity colon after the span is the terminal colon: the colon is judged decoded (S4 [header-grammar], delimiter check).

```markdown
**Requirement (A)**\: a.

**Requirement (B)**&#58; b.
```

```json expected
{
  "nodes": {
    "@requirement:a": {
      "type": "Requirement",
      "topic": "A",
      "line": 1
    },
    "@requirement:b": {
      "type": "Requirement",
      "topic": "B",
      "line": 3
    }
  },
  "check": [
    "E_ORPHAN_NODE",
    "E_ORPHAN_NODE"
  ]
}
```

Inline HTML tags drop out of the payload and the text between them stays (S4 [header-grammar], *Payload text*).

```markdown
**Claim (a <span>h</span> b):** x.
```

```json expected
{
  "nodes": {
    "@claim:a-h-b": {
      "type": "Claim",
      "topic": "a h b",
      "line": 1
    }
  },
  "check": [
    "E_ORPHAN_NODE"
  ]
}
```

An image drops out of the payload; emphasis and link text stay without their markers and destination; a character reference decodes (S4 [header-grammar], *Payload text*).

```markdown
**Claim (a ![i](p.png) b):** x.

**Claim (c *e* [l](u) &amp; d):** y.
```

```json expected
{
  "nodes": {
    "@claim:a-b": {
      "type": "Claim",
      "topic": "a  b",
      "line": 1
    },
    "@claim:c-e-l-d": {
      "type": "Claim",
      "topic": "c e l & d",
      "line": 3
    }
  },
  "check": [
    "E_ORPHAN_NODE",
    "E_ORPHAN_NODE"
  ]
}
```

Any whitespace may stand before the terminal colon, judged on the decoded text: a no-break space written as a character reference counts (S4 [header-grammar], `ColonWs`).

```markdown
**Claim (X)&nbsp;:** x.
```

```json expected
{
  "nodes": {
    "@claim:x": {"type": "Claim", "topic": "X", "line": 1}
  },
  "check": ["E_ORPHAN_NODE"]
}
```

A line feed that a character reference writes into the topic is one space, as a soft break is (S4 [header-grammar], *Softbreak normalization*).

```markdown
**Claim (A&#10;b):** x.

**Claim (C&NewLine;d):** y.
```

```json expected
{
  "nodes": {
    "@claim:a-b": {"type": "Claim", "topic": "A b", "line": 1},
    "@claim:c-d": {"type": "Claim", "topic": "C d", "line": 3}
  },
  "check": ["E_ORPHAN_NODE", "E_ORPHAN_NODE"]
}
```

So is a carriage return, and each of the two characters is one space of its own.

```markdown
**Claim (A&#13;b):** x.

**Claim (C&#13;&#10;d):** y.
```

```json expected
{
  "nodes": {
    "@claim:a-b": {"type": "Claim", "topic": "A b", "line": 1},
    "@claim:c-d": {"type": "Claim", "topic": "C  d", "line": 3}
  },
  "check": ["E_ORPHAN_NODE", "E_ORPHAN_NODE"]
}
```

The rule holds for the whole header, before the grammar is applied: here between the type and the topic.

```markdown
**Claim&#10;(A):** x.
```

```json expected
{
  "nodes": {
    "@claim:a": {"type": "Claim", "topic": "A", "line": 1}
  },
  "check": ["E_ORPHAN_NODE"]
}
```

It holds in and before a qualifier too.

```markdown
**Claim&#10;[Speculative&#10;Speculative] (A):** x.
```

```json expected
{
  "nodes": {
    "@claim:a": {"type": "Claim", "topic": "A", "qualifier": "Speculative Speculative", "line": 1}
  },
  "check": ["E_ORPHAN_NODE"]
}
```

And before an alias tag.

```markdown
**Claim (A)&#10;[@x]:** y.
```

```json expected
{
  "nodes": {
    "@claim:a": {"type": "Claim", "topic": "A", "aliases": ["@x"], "line": 1}
  },
  "check": ["E_ORPHAN_NODE"]
}
```

Inside an alias it is a space, so the tag is malformed and the header declares nothing.

```markdown
**Claim (A) [@x&#10;y]:** z.
```

```json expected
{
  "nodes": {},
  "check": [],
  "lint": ["W_MALFORMED_HEADER"]
}
```

A code span has no character references, so this one stays as written.

```markdown
**Claim (`a&#10;b`):** x.
```

```json expected
{
  "nodes": {
    "@claim:a-10-b": {"type": "Claim", "topic": "a&#10;b", "line": 1}
  },
  "check": ["E_ORPHAN_NODE"]
}
```

Whitespace at the start of the span is stripped, also a space, a tab or a line break that a character reference writes. The header's line does not move.

```markdown
**&nbsp;Claim (a):** x.

**&#32;&#9;Claim (b):** y.

**&#10;Claim (c):** z.

**&nbsp;Claim (d)**: the colon after the span.
```

```json expected
{
  "nodes": {
    "@claim:a": {"type": "Claim", "topic": "a", "line": 1},
    "@claim:b": {"type": "Claim", "topic": "b", "line": 3},
    "@claim:c": {"type": "Claim", "topic": "c", "line": 5},
    "@claim:d": {"type": "Claim", "topic": "d", "line": 7}
  },
  "check": ["E_ORPHAN_NODE", "E_ORPHAN_NODE", "E_ORPHAN_NODE", "E_ORPHAN_NODE"]
}
```

So is any other Unicode whitespace, such as an ideographic space.

```markdown
**&#x3000;Claim (a):** x.
```

```json expected
{
  "nodes": {
    "@claim:a": {"type": "Claim", "topic": "a", "line": 1}
  },
  "check": ["E_ORPHAN_NODE"]
}
```

A tag drops out and leaves the space after it at the start of the payload, where it is stripped too.

```markdown
**<b> Claim</b> (a):** x.
```

```json expected
{
  "nodes": {
    "@claim:a": {"type": "Claim", "topic": "a", "line": 1}
  },
  "check": ["E_ORPHAN_NODE"]
}
```

A zero-width space is no whitespace, so it stays before the type and the header declares nothing.

```markdown
**&#x200B;Claim (a):** x.
```

```json expected
{
  "nodes": {},
  "check": []
}
```

Whitespace after the colon inside the span is skipped, also a space, a tab or a line break that a character reference writes, and in underscore bold (S4 [header-grammar], `TailWs`).

```markdown
**Claim (a):&nbsp;** x.

**Claim (b):&#32;&#9;** y.

**Claim (c):&#10;** z.

__Claim (d):&#x3000;__ u.
```

```json expected
{
  "nodes": {
    "@claim:a": {"type": "Claim", "topic": "a", "line": 1},
    "@claim:b": {"type": "Claim", "topic": "b", "line": 3},
    "@claim:c": {"type": "Claim", "topic": "c", "line": 5},
    "@claim:d": {"type": "Claim", "topic": "d", "line": 7}
  },
  "check": ["E_ORPHAN_NODE", "E_ORPHAN_NODE", "E_ORPHAN_NODE", "E_ORPHAN_NODE"]
}
```

A tag or an image drops out and leaves its space at the end of the payload, where it is skipped too.

```markdown
**Claim (a): <b></b>** x.

**Claim (b): ![i](u.png)** y.
```

```json expected
{
  "nodes": {
    "@claim:a": {"type": "Claim", "topic": "a", "line": 1},
    "@claim:b": {"type": "Claim", "topic": "b", "line": 3}
  },
  "check": ["E_ORPHAN_NODE", "E_ORPHAN_NODE"]
}
```

The colon inside the span is the header's colon, so one right after the closing marker is body text.

```markdown
**Claim (a):&nbsp;**: x.
```

```json expected
{
  "nodes": {
    "@claim:a": {"type": "Claim", "topic": "a", "line": 1}
  },
  "check": ["E_ORPHAN_NODE"]
}
```

Negative: whitespace between the closing marker and a colon declares nothing.

```markdown
**Claim (a)** : x.

**Claim (b)**&nbsp;: y.
```

```json expected
{
  "nodes": {},
  "check": [],
  "lint": ["W_MISSING_COLON", "W_MISSING_COLON"]
}
```
