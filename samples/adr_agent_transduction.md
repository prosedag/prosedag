---
title: ADR 0012 — LLM Agent Transduction Pipeline & CoT Scaffolding
status: Accepted
date: 2026-10-15
---

# ADR 0012: LLM Agent Transduction Architecture

Design of the prompt scaffolding, state machine invariants, and sparsity heuristics
for automated prose-to-ProseDAG transduction.

Validate with the default Markdown parser:
```bash
prosedag samples/adr_agent_transduction.md \
  --config samples/adr_agent_transduction_config.json \
  check
# === Audit (9 nodes, 11 edges) ===
# Cycles:        [PASS] 0
# Orphans:       [PASS] 0
# Citations:     [INFO] 3 sites, 3 resolved (refs --json lists each)
```

---

**Goal (Reliable Agent Transduction):** Enable zero-shot and few-shot LLMs to transduce
arbitrary technical prose into compilable ProseDAG Markdown.

* **Risk (Single-Pass Scan Collapse):** LLMs generating annotations in a single forward
  pass hallucinate causal relations, miss cyclic dependencies, and drop terminal colons.

* **Risk (Char-Offset Truncation Drift):** LLM tokenizers cannot compute exact byte
  boundaries at character offsets 32/64, causing citation target ID mismatches.

* **Risk (ScopeStack Desync):** LLMs unaware of CommonMark AST scoping rules attach
  list nodes to outer headings or emit orphaned F6 [cross-boundary-edge] blocks.

* **Decision (Four-Pass XML Scaffolding):** Enforce multi-stage chain-of-thought
  generation requiring Pass 1 (Entities), Pass 2 (Symbols), Pass 3 (Edges) before
  emitting the annotated document.
  [-> @risk:single-pass-scan-collapse (mitigates)]

  * **Mitigation (Short Topic Rule):** Constrain node topics to 2–4 words and under
    30 characters, bypassing CommonMark slug truncation edge cases entirely.
    [-> @risk:char-offset-truncation-drift (mitigates)]

  * **Mitigation (ScopeStack Injection):** Inject four explicit scoping axioms into
    prompt context: untyped heading severing, paragraph lead persistence, loose list
    encapsulation, F6 [cross-boundary-edge] error boundary.
    [-> @risk:scopestack-desync (mitigates)]

  * **Mitigation (Downstream Invalidation Heuristic):** Operationalize sparsity by
    restricting annotation to sentences whose removal disconnects or invalidates a
    downstream node.

  * **Evidence (Pipeline Transduction Test):** Reference GPT-4o run successfully
    transduced a 4-node distributed storage memo into compilable ProseDAG Markdown
    without syntax errors, cycles, or orphan edges.
