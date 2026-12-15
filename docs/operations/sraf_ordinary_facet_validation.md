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


## Operator-side reuse of existing evaluation tools

This procedure evaluates already collected paired report citations and measured
resources. It does not execute the proposed facet policy, obtain model output,
capture PIT hits or independently verify the operator's sampling. Collect
those only with separate explicit authorization. A model availability probe
is not a paired quality run. See [OFF-1F](sraf_airgap_off1f_llm_inference.md)
and [local model transport](sraf_nround_local_models.md) for their limits.

From the deployed repository root, after dependency installation, create an
operator-owned private directory (Linux example: `umask 077; mkdir -p "$HOME/sraf-private-review"`).
Keep all question/text/identifiers/raw model responses, intermediate packets
and actual measurements there, never in Git or Hosted CI.

Prepare `PRIVATE_INPUT.json` as an object with `reports` (object containing
`policy` and `cases`) and `facet_names` (one ordered array of facet names
per case). Each case has exactly `facet_count`, `min_evidence`, `min_sources`,
`baseline`, `candidate`, and `resources`. The two report objects must be
actual saved complete report results, including the same question,
`evidence_usage` and ordered `citations` (matching source_id/uuid, ref_no/
snippet_index, text and date provenance). Do not fabricate a report for
failed attempts or infer citations from count-only logs. The current
projection rejects incomplete reports. Record failures separately and run
the existing resources evaluator across **all** attempts, including failed
pairs. Resources: baseline/candidate each with status, elapsed_ms, es_calls,
llm_calls, prompt_tokens, completion_tokens. Use observed values, null if
unavailable. Policy fields and bounds: [acceptance screen](sraf_arc_acceptance_screen.md).
Set them before observing results; no default rollout thresholds. Up to 32
cases, 256 union rows per case, 4096 rows overall, local 2 MiB input bound.

```bash
# Input and output paths are examples, not supplied data.
python -m agent.es.evidence_core.arc_facet_review_packet prepare PRIVATE_INPUT.json PRIVATE_PACKET.json
# Independent reviewer copies to LABELED_PACKET.json and fills ONLY
# gold (relevant/uncertain/unrelated), direct_anchor, strong, facet_gold
# (supports/not_support/uncertain for each ordered facet). Leave all metadata unchanged.
python -m agent.es.evidence_core.arc_facet_review_packet evaluate PRIVATE_INPUT.json LABELED_PACKET.json
# Optional existing path if retaining an intermediate private annotation is needed:
python -m agent.es.evidence_core.arc_facet_review_packet apply PRIVATE_INPUT.json LABELED_PACKET.json PRIVATE_ANNOTATION.json
python -m agent.es.evidence_core.arc_facet_annotation_cli evaluate PRIVATE_ANNOTATION.json
# Independent all-attempt resources array, including failed pairs:
python -m agent.es.evidence_core.arc_eval_cli resources PRIVATE_RESOURCE_CASES.json
```

The direct evaluate command rebuilds the exact packet from the original local
input, checks the input digest and immutable metadata, then delegates to the
existing acceptance screen in memory. It emits only count-based statistics
and does not write a private annotation. The packet hides arm membership
and rank, but retains question and citation text; deterministic order is not
double blinding. Input digest is not an authentication signature. Exit 0
means evaluation performed, not a positive screen. A BLOCKED or INCOMPLETE
screen remains so; MEETS_OFFLINE_THRESHOLDS never grants production authority.
This citation-union screen cannot measure omitted facts absent from both
arms, factuality of generated report prose, or actual prompt equivalence;
independent adjudication of those remains required.
