# Ordinary PIT facet policy: evidence, tradeoffs and real-model validation

Status: isolated benchmark only; no new runtime authorization, default, live cache, or stop rule. Issue #781. Keep existing #614 security HOLD and other release gates.

## Observed evidence through #810

- #803/#805: guided replan changes did not increase canonical support on the fixed paired fixtures; optional guidance remains private/default-off.
- #806: both authored positive lexical singleton texts were returned and parser-replayed, neither assessed.
- #807: grouped aliases alone did not recover them; entity/export facet replay added four exact canonical pairs per case. Positive case +4 support; negative +1 support/+3 not, according to separate authored labels.
- #808: real private semantic binding with controlled callbacks gave the same dual entity+facet approvals, no baseline loss. Not real model accuracy.
- #809: same-scope exact deterministic verdict reuse retained full canonical and witness identities. Per case 20 -> 14 controlled checks including original, with 14 binding callbacks still executed on the facet pool.
- #810: positive two-evidence/two-source minimum after 2 of 4 new pairs, leaving two positive pairs unassessed; negative exhausted all four pairs and remained insufficient. One-pair cap missed an attainable positive minimum.

Receipts: #808 [run](https://github.com/hun186/poc-agent/actions/runs/49420204309/job/152118305098), #809 [run](https://github.com/hun186/poc-agent/actions/runs/49422102550/job/152124914331), #810 [run](https://github.com/hun186/poc-agent/actions/runs/49423382362/job/152129321013). Same lexical-v1 digest 88ee29dec8f1e1a5a456fb0bf9408f4bb075ba7b55d09e3e7f57fc5986c844c2, 16 documents, 2 cases; don't count both outer PIT arms as independent cases.

| Policy | Total controlled checks, incl original | New approved pairs | Positive pairs left unassessed |
|---|---:|---:|---:|
| Full original + full facet replay | 40 | 5 | 0 |
| Exact deterministic reuse | 28 | 5 | 0 |
| Reuse + local two-evidence/two-source prefix (arithmetic) | 24 | 3 | 2 |
| Reuse + one-pair budget (arithmetic) | 16 | 1 | 4 |

These totals combine separate measured replays, not an end-to-end integrated runtime measurement. No provider calls, token savings, actual LLM accuracy, report quality, or latency claims. A missed local minimum and a lack of corpus support are different. Unassessed is not negative.

## Decision and next acceptance

Prefer exhaustive bounded candidate assessment and exact-input reuse as research reference; do not enable minimum-only stopping or an actual provider cache from these observations. Preserve strict original evidence and all date, source, owner, scope, provenance, independent semantic, deadline and budget constraints.

Before a real-model experiment, obtain authorization for exact provider/model, source data, endpoint, egress and resource budget; use an isolated read-only authorized index and nonproduction outputs. No live execution is implied by this document. Use fixed question, dates, same PIT source/text identities, model revision, prompt/schema, decoding, policy minima and budgets in paired arms; capture exact run IDs and environment. Independent human/held-out adjudication must not be the same model's answers. Include positive, negative, ambiguous, multi-aspect, multilingual, wrong-date, sparse, already sufficient and overlapping-source cases, and enough independently sourced samples to estimate uncertainty.

Compare original full path, bounded full facet candidates, exact reuse only if model input and authority truly identical, and optional local stop. Measure per-target evidence/source recall and precision, false support, unresolved/unassessed counts, source diversity, independent report claim/citation support and omitted material facts; actual provider requests/tokens, elapsed/P95, failures/timeouts, hardware and memory. Compare complete matched attempts only; record failures separately, don't silently exclude them or infer zero cost. Report effect by case and aggregate with denominators.

No production change until representative evidence, full regression, existing security/ownership and operator acceptance gates, and explicit rollout authorization. Stop or abstain on scope mismatch, expired grant, incomplete input, invalid verdict, insufficient budget or missing independent adjudication. Minimum attainment alone is not a report-readiness criterion.
