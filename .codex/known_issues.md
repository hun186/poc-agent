# Known Issues — SRAF (compacted 2026-11-12)

## Current Summary
- **Merged advanced launcher move #373 (2026-11-08):** a root-level one-click shortcut remains stable, but custom out-of-repository invocations of the three old advanced root script paths will break after the `scripts/diagnostics/` move. Update custom cron/shell integration to the new path before deploying the reviewed new checkout. This is not a Python/LLM/SQL runtime change; hosted synthetic CI cannot inventory private host cron jobs, package pins or operators' local scripts.

- **Evidence and acceptance:** Hosted CI, 19 OFF-0 schema checks, simulated UI, offline/unit tests, partial Linux diagnostics and `PASS_PARTIAL` are **not** a private Linux `FULL_LIVE` Requirement → Schedule/Handoff → Report Job → Agent/LLM/Elasticsearch → DOCX, signed package, or physical airgap acceptance. Active credentialed probes, live report submission, production migration, service restart and deployment remain separately authorized operator tasks.
- **Deployment provenance:** Git-reviewed runtime inputs, module identity and import shadowing must pass the existing fail-closed checks. OFF-2 checks explicitly selected runtime/tool bytes only with independent trusted out-of-band manifest digest; nine operator entrypoints are now explicitly selected in the policy (#352), **not** an attested transitive dependency closure. The existing `REQUIREMENT_E2E_PROVENANCE.json` may not match a new reviewed source, wheelhouse/ODBC/model inputs or package. Do not silently pin a local manifest or import deployment-local SQL registry/credentials into release. True signed bundle, isolated install, upgrade, rollback and OFF-5 restore remain NOT_TESTED.
- **Issue #354 canonical XLSX:** PR #355 proposes clearing only three expired October 2026 `DeadlineDT` cells in the tracked canonical real-content workbook. New SHA-256 `fa5171dce02630ace09b042be3b490995bdedf0152bf9b61af30ba1fe682843d`; the historical `data/要項excel/requirement_e2e_three.xlsx` is unchanged and validates all other fields. Existing #353 local SHA/deadline fail-fast remains. **PR review/CI and Merge Gate must be verified on final head**; no claim of new release provenance, durable fixture migration or private E2E acceptance.
- **SQL/ES:** Actual Linux SQL Server ODBC18 driver/TLS/permissions/schema/migrations/Requirement authority and Schedule/Handoff leases remain unverified. OFF-1G's single least-privilege constant SELECT only checks narrow connectivity, not principal read-onlyness or schema. Elasticsearch HTTPS IP-SAN mismatch and mapping incompatibility remain unresolved; SAN WARN_ONLY or a narrow mapping probe cannot establish authenticated ES identity. Strict CA/IP-SAN verification required; no relaxation or unapproved ES write/delete.
- **LLM/startup:** #319 removed heavy operator preflight from normal API startup; it did **not** extend ordinary production LLM timeout. Operator-only DataAgent READY is bounded 30s/no-retry; E2E server cooperative 540s budget and Linux client 600s SIGALRM GET deadline do not cancel blocked provider calls, ES side effects or already-admitted jobs. Busy Ollama container /proc, aggregate call duration and exception class cannot prove GPU saturation, model queue or root cause.
- **Report Jobs & browser:** SQLite v2 actual phase checkpoints and owner-scoped Word/DOCX checks exist; `long_running` is not a failure category or hard timeout. Browser monitor requires trusted same-origin HTTPS/loopback and scoped bearer; no token storage or blind retry of POST. Hosted static tests do not establish browser visual correctness, durable retry semantics, or private report production.
- **Security and concurrency:** OFF-1S strict listener, process and socket identity proof before credentials can legitimately fail closed due to procfs/FD limits; passive OFF-1U identity is nonexclusive and never a bearer authorization. Same-host private UID/mount `flock` and opaque plan epoch only revoke stale local E2E admissions; immutable per-Job pinned plans may continue in-flight; no distributed transaction, cross-host Plan trust, hard cancellation, or ES atomic fixture update. SQL Product schema v4 CAS, owner fences, idempotency and service-key least-privilege must remain intact.
- **OFF-1/3/4 scope:** `quick`, `diagnose`, `no-network`, `release-files`, `release-policy` are constrained operator options, not a complete installer or authenticated acceptance runner. Strict ES and SQL probes are explicit opt-ins; `no-network` provides no remote service evidence. OFF-4 Chinese TXT uses closed redacted diagnostic reasons, not raw exceptions, host names or credentials. Output stays no-follow private dirfd and may report INCOMPLETE on shared ancestors; do not bypass safety.
- **Product / quality backlog:** Structured retrieval evidence/exclusion propagation, SQL/Product live behavior, browser screenshots and unresolved P2.1 400/422 edge contract require independent current evidence. No Job Task JT-1, LangGraph or HA workflow registry should be implied by existing code.

## Current Operator Gates
1. Confirm reviewed deployment package, independently trusted manifest digest, active-module identity, API listener/Worker topology and private evidence root **read-only** before any intervention.
2. Obtain explicit operator authorization for strict ES/SQL credentials, ES fixture, real model/Agent activity, Requirement/Schedule/Handoff and owner-scoped Report Job/DOCX; record failures and actual final artifacts without assuming `FULL_LIVE`.
3. Validate browser workflow on real deployment including auth/owner isolation, slow and failed states, exact DOCX and responsive screenshots.
4. Separately complete OFF-2–5 reproducible dependency closure, signed release/airgap install, upgrade and restored rollback. Never convert CI PASS or local `PASS_PARTIAL` into these gates.

## Recent Changes
- **2026-11-12 official/common alias defect:** An LLM-explicit equivalent core term appeared again as its own required strict Evidence axis after Chinese-variant expansion. A paragraph containing just the common name could be excluded even when the LLM correctly identified its official name. Candidate fix and offline regression tests are in an unmerged PR; real private Elasticsearch Analyzer/Mapping, manual-family behavior with LLM disabled, report completeness and live recall remain UNVERIFIED. Overlapping active `.codex` edits in open PRs require explicit reconciliation before merge.

## Archived History
- Full pre-compaction known issues: `.codex/archive/known_issues.md-20261112-103600.md`, verified source SHA `3a5dec9e56b9999c45c5873d7f593b630f4a6358`.


- **2026-11-12 #397 P1-b residual (candidate not merged):** Per-invocation bounded rescue sees only parser-selected citations. When ES returns `inner_hits.size=3`, untouched `_source` Evidence remains unexamined; do not claim full five-candidate recall. A date-scoped `date_refill` can invoke builder repeatedly and this rescue budget is per builder, **not a global ES scan/token/Report Job cap**. Real `news_test` Event/Timeline/Mapping, p50/p95, source diversity, token cost and Guterres sample remain NOT TESTED. Other open #401/#402 may conflict in builder/memory and need deliberate integration.

- **2026-11-12 #397 P1-c still limited (unmerged candidate):** `inner_hits` source omission is addressed only for strongly anchored, small structured documents within per-builder caps (3 docs, 8 blocks, 48 inspected citations/doc, 12 projected/doc, 12 candidate objects, 2048 chars/citation, 32768 chars/doc); extra `_source` is not fetched, 0-strict and legacy unlinked/no-date source are intentionally not rescued. Opt-in does not prove real `news_test` recall, Guterres 2023-08-24 source count, Model/ES latency or Report Job success. Date refill invokes builder per batch; source caps are per builder and not a global request/token cap. Concurrent #401/#402 Evidence Trace and active memory edits need deliberate integration before merge.

- **2026-11-12 #401 trace integration limitations (candidate only):** Count-only source_refill counters are for bounded *eligible* candidates, not exhaustive raw source evidence nor per-omitted citation exclusion reasons. Each `date_refill` builder invocation yields a different opaque trace_id: summing counters across iterations overcounts; neither request-global unique ES doc IDs nor cross-stage Report Job correlation is provided. The original application logger may emit query/body/raw material separately; this PR's privacy-safe trace does **not** eliminate unrelated legacy logging. Private ES/LLM/Report/DOCX acceptance and P1-d token budget remain open.

- **2026-11-12 #402 report trace residual (candidate):** count differences are stage-level only, not per-snippet post-compression reasons. `prompt_chars` is not LLM token usage. Independent retrieval and report trace IDs cannot be safely joined per request; date-refill can evaluate parser multiple times and report input can be further deduped/field-reduced. Other pre-existing logs (including stored `trace["llm"]["report"]` model prompts and ES query logs) may still be sensitive: removing one unconditional per-snippet stdout does not establish whole-system log privacy. No actual private `news_test`, model, Report Job/DOCX, cost, latency or Linux deployment test.


## 2026-11-15 #397 P1-d — source-diverse report Evidence candidate (NOT MERGED)
- Opt-in source-diverse selector is count-bounded only. It cannot infer topical importance, guarantee temporal/issue coverage, ensure true tokenizer-aware whole-prompt budgets or recover missing ES Evidence. Default OFF pending exact-head review/CI and real private precision, coverage, latency and DOCX comparisons. No automatic live enabling or production release acceptance.


## 2026-11-15 #397 P1-a — identified source coverage counters (NOT MERGED)
- Source-coverage counters count only records with canonical doc IDs; missing IDs make totals a lower bound, and the field-selector lineage assumes `ref_no` remains in LLM rows (already required by citation contract). A numeric count does not validate citation/date correctness, topic diversity or private LLM report output; no raw identifiers may be logged.


## 2026-11-15 #397 P1-e — offline source-coverage comparison candidate (NOT MERGED)
- Numeric comparison of independent random trace IDs cannot prove runs share the same question, date range, index or data state. File parser accepts only one schema-v1 count record, fails closed on ambiguous inputs and gives no real prompt/token/source-quality guarantee. Any operator logs beyond the count-only record remain private and should not be passed to GitHub.

- **2026-11-15 #409 input hardening:** POSIX FIFO without a writer can block at `os.open` even if `fstat` would reject the type. PR #409 candidate now opens with `O_NONBLOCK` before regular-file check and tests that case. Review/CI on new HEAD pending; utility still not production/live report validation.


## 2026-11-15 #397 — Report Evidence count-only Word/OpenWebUI visibility (CANDIDATE, NOT MERGED)
- The new reporting counts describe **already returned** Evidence only, not raw `_source`/inner_hits truncation or genuine ES recall. Parser default `citations_per_doc=20`, nested `inner_hits.size=3`, bounded source refill 12 parsed citations (with total/document caps); server-structured single-document 500 daily items can be truncated before Report Agent even when total Report LLM cap=120 has headroom. This needs a separately reviewed retrieval-global-budget design with safe date/topic fidelity, pagination and bounded work, not blind removal of input memory limits. `prompt_chars` is not tokens. No live acceptance.


## 2026-11-15 #397 — Experimental request-shared structured Evidence candidate budget (CANDIDATE)
- Experimental budget cannot guarantee exhaustive recall beyond 1024 citations / 2048 rows / 1MiB source text; global budget consumed in ES hit order may starve later documents, even with date/topic filtering after parsing. `_source` presence/size, nested Event/Timeline identity and private ES Mapping remain unverified. `SRAF_REPORT_DIVERSE_EVIDENCE` changes only downstream report selection; Report LLM 120 count is independent and still not a token limit. Private full E2E and performance gates unresolved.

- **Codex #411 P2 fix at new HEAD (recheck pending):** preserve inner-hit citations by deduplicated, bounded union with source citations even if 1MiB source scan cuts off before a date-valid tail match; restore exact default-OFF parsed-before-selected trace count semantics; preserve numeric string paragraph/source IDs after JSON normalization. Added partial-source and numeric-ID regressions. Latest-head full Hosted CI/formal independent Codex re-review remain required before merge.

- **2026-11-15 PR #411 latest Codex P2 array-text follow-up:** preserve existing one-element list-valued `text` (e.g. `['內容']`) under opt-in shared-source scan by bounding the one-item container then validating the inner string against original 4096-char and 1MiB request ceilings; reject nested/multi-valued arrays. Regression covers default OFF vs ON, four date-valid rows and oversized input rejection. Exact-head Python3.10/3.11 CI and fresh formal Codex Review still required; no private ES/LLM/DOCX claim.

- **2026-11-15 PR #411 Codex P3 Trace fix (pending latest-head re-review):** add fixed `inner+source` parser-mode enum to `EvidenceTrace.parsed_hit` allowlist (previously silently downgraded to `none`). Add default-OFF `inner` versus opt-in `inner+source` diagnostic count/absence-of-private-text regression to existing Python3.10/3.11 Evidence Trace workflow. Still no private ES/report/latency acceptance.


## 2026-11-15 — #397 P1-d / postfilter Evidence fairness (CANDIDATE, NOT MERGED)
- Created separate double opt-in `SRAF_EVIDENCE_SHARED_SOURCE_BUDGET=1` AND `SRAF_EVIDENCE_VALID_FAIR_BUDGET=1`, leaving main/#411 shared-source mode and default OFF untouched. Pre-source parser quotas water-filled by original ES hit ordinal within 2048 scanned/parsed citations and 1MiB shared source text; a deterministic strong-first round robin limits only date/topic-validated Evidence to 1024. Fixed count-only trace records eligible/selected/not_selected. No ES re-query/LLM/SQL/auth changes. 
- Synthetic 500+12 structured records, 980 wrong-date then 120 valid, invalid topic, later valid doc rescue, same UUID across indices, long text budget, and trace privacy tests. Hosted Python3.10/3.11 exact-head CI, formal Codex Review and real private ES/LLM/DOCX/performance acceptance are PENDING. Candidate quotas can still scan a bounded prefix and cannot prove exhaustive recall, perfect fairness or token budgets.

- **2026-11-15 #412 Codex P2 nested inner-hit quota:** Fair-budget demand planner now counts named `evi` hits recursively under returned `event_block.inner_hits` within a bounded traversal, consistent with existing parser's multilevel `inner_hits`. A synthetic 3-inner-hit case, first wrong Event date and later two valid, exercises exact equality with #411-only mode. Latest-head Hosted CI and formal Codex re-review pending; no live ES claims.

## 2026-11-15 #413 A0 — health diagnostics scope (CANDIDATE)
- `health.reason.*` in opt-in retrieval trace describes **one builder evaluation**, not global ES completeness, query drift, document recall, sufficient topic coverage, or permission to spend another LLM/ES round. Known source caps are unknown-uninspected rows, never asserted to be valid Evidence. Strict date eligibility counts apply only to parsed and validated citations.
- No current OpenWebUI Chat Completions SSE/heartbeat integration or hard end-to-end cancellation contract is established; no real ES, private proxy timeout, LLM, Report Job/DOCX, p50/p95 or production enablement acceptance has been performed for #413 A0. Exact-head CI and independent formal Review remain required.

## 2026-11-15 #413 ES stdout privacy boundary (CANDIDATE)
- Search tool unconditionally printed raw queries, ES DSL and error payloads even with ES_TOOLS_DEBUG=0; profiler logged input question and opt-in debug printed query_meta. Narrow candidate redacts those paths only. Other paths (query_terms LLM error, es_client initialization, trace["llm"]["report"], proxies) are NOT audited/cleared by this change; do not claim whole-application log privacy. Hosted exact-head tests, formal Codex review and operator rollout pending.

## 2026-11-15 #413 opt-in ES page admission limitations (CANDIDATE)
- ESPageAdmissionBudget gates only *future additional* date-refill ES calls when a trusted caller explicitly passes it. It cannot cancel an already-running ES transport request, bound the *first* search, account for all Data Agent/Report Agent or LLM calls, prove cross-host budgets, or surface real OpenWebUI streaming progress. Its deadline is only an admission check; a permitted in-flight ES call may overrun a wall-clock limit. Never enable N-round expansion from this alone.
- When admission is denied, previously verified Evidence stays intact, but the answer must be labeled incomplete, never reported as exhaustive ES recall. Default without callback preserves legacy behavior and metadata. Private live verification and latest-HEAD Hosted/Review pending.

## 2026-11-15 #413 B0 — independent planner is NOT an executable deep report
- New planner and prompt enforce only schema/structural immutability and trust separation. DateWindow source_text is **not** proof of actual date intent; caller must derive and verify original date/precision/analysis-period. Request-wide Evidence quality evaluator does not yet exist, nor the trusted index/field/owner adapter, ES query compiler with OPTIONAL/SHOULD semantics, checkpoints, 1800s hard enforcement, cancellation, restart recovery or OpenWebUI UX.
- Planner `BudgetSnapshot` is a preflight hint, not an atomic/provider transport deadline. No runtime integration/production route, no private LLM/ES access; Hosted and CI tests only. See `docs/operations/sraf_adaptive_planner_boundary.md`.

## 2026-11-15 #413 Report Job admission/cancellation candidate limitations
- No verified hard 30-minute adaptive retrieval budget, 10-minute generation reservation, resumable per-round checkpoint, real in-flight cancellation, browser-safe signed status link, Chat API automatic dispatch, or true capacity control for out-of-band Requirement/Handoff submissions. The optional admission cap covers HTTP Report Job creations sharing this one SQLite store, not all GPU/ES workloads or multiple hosts with separate DB files.
- Running Job cancellation intentionally returns 409 because current Agent/ES/LLM calls are not cooperatively cancellable. Startup still marks running→interrupted; no fake continuation. Exact-head Hosted CI and formal Codex review pending; NO private LIVE acceptance.


## 2026-11-15 #413 B1 admission boundary (PR candidate; NOT MERGED)
- `RequestAdmissionBudget` is an isolated fail-closed admission helper for future adaptive retrieval. The default 1800s retrieval cutoff plus 600s reserve controls **new admissions**, not already-running IO, stop signals, prompt tokens, queue waits, worker restarts, or cross-process contention. No production report/Chat path uses it yet; never describe as 30-minute hard cancellation or live multi-round retrieval.
- Full dependencies/runtime tests require Hosted CI; private ES/proxy/LLM/DOCX acceptance remains NOT_TESTED.


## 2026-11-15 #413 Report Job fragment link boundary (PR candidate)
- `/report-jobs#job=<id>` is only a client-side prefill for an already-created Report Job. Authentication remains a manually entered, authorized bearer and status/Word are always owner-checked by the API. It does not grant unauthenticated browser downloads or make OpenWebUI automatically schedule an adaptive job. A private proxy/browser flow still needs live acceptance.


## 2026-11-15 #413 B3 browser URL API boundary (PR CANDIDATE)
- `browser_status_url` is a relative UI fragment prefill, NOT a signed browser-access capability; the user must still authenticate and the server checks owner. Creating a normal Report Job does not mean adaptive multi-round retrieval ran, or that Word is downloadable while QUEUED. Absolute external host/proxy integration and private acceptance are not established.


## 2026-11-15 #406 topic-shadow limits
- New #406 count-only 3→2 shadow is intentionally **not subject anchoring**: two matching auxiliary groups may be unrelated (e.g., generic humanitarian/UN story from another country). Cannot auto-relax or claim extra verified Evidence. Output contains no private terms; only existing SRAF_EVIDENCE_TRACE=1 emits fixed-key counts. Its 256-citation sample sees only already parsed/surfaced citations and has additional caps; ES inner_hits/source omissions and candidate order bias remain unverified. Actual anchor trust, conditional 3→2 selection, token budgeting, private news_test precision/recall and false-positive validation remain blocked on later explicitly accepted steps. Latest HEAD Hosted CI/review pending.


## 2026-11-15 #406 weak rescue same-Event hardening boundary
- Before this candidate, opt-in #404 weak rescue trusts strict Evidence text within the same source-hit ordinal, but not necessarily the same Event within a multi-Event document. Two different events can be simultaneously date-valid, so date validation alone does not prove the weak snippet shares its strong Evidence's topic. Candidate fails closed for structured citations without explicit same-block and overlapping Event IDs; this may conservatively exclude legitimate snippets lacking Event identity. Legacy nonstructured same-hit behavior remains. #405 source-only refill must independently receive matching same-event safeguard; this PR does NOT claim to have changed source_refill or private ES. Run private precision/recall A/B before enabling rescue flags. Latest-head Hosted/Review pending.


## 2026-11-15 #406 source refill Event-scoped rescue limitations
- Pre-change opt-in source refill enforced local Event/Timeline **date** and same ES source-hit ordinal but could accept a weak passage from a different concurrently date-valid Event solely by borrowing an existing strict passage's document-level topic anchor. The candidate uses #423's same block/Event helper for non-independent weak source; strong independent text-strict other Event remains separately valid. Legitimate weak passages lacking clear Event association are conservatively excluded. This is not a trusted original-user entity anchor, does not fix ordinary baseline zero-evidence fallback or ES candidate omissions, and has no private ES A/B verification. Do not enable rescue flags by default based only on synthetic CI.


## 2026-11-15 #406 raw question binding limitations
- The ES tool ordinarily sees a DataAgent-generated query, not necessarily the user's original report question. A new context-scoped channel can carry `question_raw` during synchronous CodeAgent execution without putting it in the tool's generated `query` argument; this does NOT verify identity/authentication, apply subject filters or survive an explicit thread/process boundary. If no authentic original is supplied, future anchors MUST fail closed rather than use the rewritten search prompt. Do not log or add original text to public Evidence Trace; existing higher-level authorized query metadata has separate privacy rules. Hosted only; no private LLM/ES acceptance.


## 2026-11-15 #406 explicit subject interpretation limits
- Exact first-line `主題：實體` is a conservative *candidate* anchor only. Ordinary natural language, compound/overlapping names, comparable entities, unclear exclusions, LLM-only synonyms and unmatched groups intentionally yield no subject guard. Fixed-term exact matching and substring text scan may still produce ambiguity in adversarial terms or text; English ASCII word boundaries are used. This PR does not change Evidence output, report quality, underlying ES retrieval, ownership, event alignment or model token budget. Future shadow must use the verified unrefined report question ContextVar (#425), keep source/Event guards, and never print user text in Trace. No private ES/LLM acceptance.


## 2026-11-15 #406 ContextVar cannot automatically cross smolagents worker threads
- Verified implementation detail in `agent/tools_es/common.py`: tool.forward may run in a worker thread not inheriting ContextVar. #425 scoped question at parent CodeAgent.run but built tools before the scope and did not capture question per tool instance; future ES shadow would see None in a worker thread. Proposed fix scopes both tool construction and run, attaches bounded `question_raw` to each newly constructed ES tool, and re-enters/resets in decorated forward. This follows the pre-existing Requirement E2E cross-thread tool-instance pattern without weakening it. It is unverified against actual private CodeAgent/LLM/executor; synthetic cross-thread tests are not proof of real deployment or secure user/owner binding. Latest-HEAD Hosted and Review pending.


## 2026-11-15 #406 explicit subject two-group shadow limitations
- The new Trace counters measure **literal Evidence-text subject presence** in an already parsed 256-citation prefix. A passage with '加薩' plus unrelated second group can still be off-topic; a legitimate same-Event passage lacking repeated '加薩' is not automatically accepted. General unlabeled user natural-language questions intentionally produce no anchor. Metadata-only subject is not direct proof. Truncated/omitted ES hits, inner_hits, independent page slices, source order and full report token budget remain outside scope. No feature flag enabling 3→2, private ES A/B or automatic N-round output. Never log or return the original subject or question in the fixed-key Trace.


## 2026-11-15 #406 same-Event contextual subject shadow is not approval
- Two-group candidates in the same ES Event as a fully self-contained strict-text subject anchor may still discuss unrelated subtopics. The proposed counter only identifies one necessary context relation; it does not verify passage-level semantic relevance, guarantee full precision/recall, or rescue source omissions. A strict-text anchor can be missing from the capped 256-citation sample, and 16 anchors per hit/128 total can be dropped (counted). Cross-hit, different block, different Event and legacy unstructured same-hit borrow all abstain. The user required side topics/negative constraints may not be represented by the first-line explicit subject parser. Never automatically admit a 2-group candidate based on this count or enable default rescue flags before private news_test assessment.


## 2026-11-16 #406 text-axis shadow is not full passage-quality validation
- Existing `match_topic` reports scope `mixed` when any term occurs both in metadata and text, even if only one semantic axis is in the Evidence text and the other required axis occurs only in title/subject. Consequently `unanchored_text_two_group_only` is an overly broad candidate count; it remains for compatibility and new `text_two_axis_only`/`metadata_assisted_two_axis_only` split makes the distinction explicit. Matching two groups in text is still NOT sufficient on its own for correct original-user subject/entity, negations, all required issue axes, relevant timeframe, source credibility or token size. Date validity remains per Event and all count-only results may be incomplete due to per-builder/256-citation caps. Private same-snapshot A/B and actual report tokenizer budget pending.


## 2026-11-25 #413 — automatic chat retry prerequisites
- The actual OpenWebUI version/header forwarding and unique per-message token remain unverified. Missing/duplicate key fails closed for future auto dispatch; do not substitute random request ID, session header or prompt hash. Hosted tests are synthetic; no live ES/LLM/browser/Word acceptance. Prior #500/#501 independent re-review blocked by review quota, so no bypass merge.


## 2026-11-25 #413 — auto Chat candidate limitations
- Only bounded natural/explicit grammar, exact index set/order, event dates and core terms, no prior context for new admission. OpenWebUI must actually forward an individual SRAF JWT and stable unique per-message Idempotency-Key; shared service keys and raw user/session headers never suffice. Actual private browser/proxy URLs, real ES/LLM, long job resource profile and Word/download verification remain separate. Synthetic CI/review pending.


## 2026-11-25 #413 — import-order regression after #503
- #504 N-round Python 3.10/3.11 failed at collection when importing Worker before routers. Candidate fix submitted independently against main; do not merge dependent scoped-chat and Pipe candidates until the fix passes and they are retargeted/revalidated. Prior #503 green UI suite did not cover this import order. No live acceptance inferred.


## 2026-11-25 #413 — portable deep runtime / ordinary-only isolation candidate
- Co-located loopback validation is bounded and does not attest remote ES host identity. Deep startup SDK construction does not probe TLS/ES or model availability; later provider failure remains isolated to that Job. Explicit ordinary_only startup does not guarantee ordinary queue capacity when global ceiling counts held deep rows; running jobs retain existing restart interruption behavior. No production change.


## #413 — listener candidate limitations
- Private integration only under single-process api.run_api launcher; direct uvicorn/serverless does not start it. Graceful drain waits for synchronous Agent work; no guaranteed bounded cancellation. RUNNING is socket readiness only; actual cross-host TLS, OpenWebUI version, LLM/Word and independent security acceptance remain unverified.


- 2026-11-30 live ordinary ARC: explicit subject in current message hidden by chat wrapper first line; diagnosed at agent routing/report/Data Agent boundary. Candidate fix does not relax anchor grammar. Large candidate set with zero strict falls back to legacy two-axis, no INFO-level final count; new warning count-only summary candidate. Current real selection remains legacy; private same-input A/B and post-deploy verification pending. Connector cannot run private host pytest.

- A5 private candidate only guarantees its selected input preserves bounded support signatures and minima; existing downstream compression/field selection/char caps can still alter actual LLM input, and target-support identity does not guarantee semantic equivalence or absence of lost nuances. Actual report token/quality comparison and private host verification pending; no local pytest capability in connector.

- Deep A6 first candidate selection remains limited to explicit anchors, complete bounded parser sample and nonzero low strict count; candidate preparation is not semantic truth. Added semantic callbacks cost resources; revoked/mismatched replay fails closed. Real data precision/recall/token/latency and general natural-language anchors/deficit-based budgets remain open. No private-host execution from connector.

- Dynamic A6 uses prior-round gaps (not post-strict current-round semantic deficits), only exact uniquely mapped facet labels, complete bounded parser sample and nonzero strict. Candidate checks can still cost resources with no actual gain; max8 is provisional. Natural-question mapping, zero-case replacement, current-round budget recalculation and private A/B remain open.

- Current-round A6 suppression only avoids checks when a prepared candidate cannot improve current intended facet/entity minima; it does not establish semantic equivalence, may omit additional nuance/support to other targets, and does not refill unused quota with other candidates. Prior allocation still limits candidate pool and existing all-pair cap. Private same-input A/B remains required.

- Dynamic A6 reserve pool can increase canonical candidate counts even when callback allowance is unchanged; only semantically approved rows reach report. Reallocation still limited to previously mapped facets, bounded scan and nonzero strict, and may exhaust quota with negative verdicts. Private quality/cost A/B and zero-strict replacement remain pending.

- Zero-strict takeover candidate limited to later deep rounds with prior positive entity support and mapped facet deficits. First-round zero and ordinary report legacy unchanged. Smaller candidate pool may omit useful legacy passages; baseline recovery is only possible if another round is admitted and is not same-round fallback. No real private data recall/quality/cost evidence yet.

- Initial zero-strict Pilot cannot guarantee same-round legacy recall; narrow mapping/complete-sample/two-source/all-facet pool requirement can cause abstention, and semantic rejection may exhaust normal round budget. Ordinary zero path remains untouched. Real private A/B and controlled runtime activation remain open; connector cannot run local/private host tests.

- A9 facet-selection uses operator-supplied labeled evidence union, not full corpus or verified snapshot identity. No production authority; cannot infer provider costs, final report factuality, or source independence beyond paired ordinals. Private-host measurements and human judgment still required; connector cannot run private host tests.

- A9 saved Chat JSON adapter requires format=json nonstream SRA_REPORT, equal original/current agent question and model label, valid inner citation counts. Outer Chat usage is hardcoded zero, not observed resources; adapter accepts explicit measurement or null only. No private host or same-snapshot/actual provider verification; no automatic live export/paired execution.

- A9 ordinary observation pairing is operator-attested, not request-ID/snapshot proof. Returned is not completed; annotation status is independent. Adapter attempt sums are not unique provider calls, token comparisons omit partial coverage, and no observation can certify full transport resources. Deep resource capture and actual paired private runs remain open.

- A9 paired bundle reduces manual positional assembly but filenames and resource records remain operator-attested; no proof of same run/snapshot or hardlink/content identity. No private host execution available via connector; hosted synthetic regressions pending for the new candidate.

- A9 isolated builder pair only executes the existing exhausted nonzero-strict offline A6 pilot. Neither OS network sandbox nor live snapshot, ordinary A6 promotion, deep multiround semantic verification or end-to-end report capture. Parent/child timing includes startup and validation; private host not available via connector. Hosted synthetic regression pending.

- Ordinary A6 same-round append-only core does not replace zero strict legacy fallback or promote new source hits. Caller must still bind real primary/final date-refill receipt, authenticated owner, actual index/source IDs, endpoint/model/egress policy and transport timeout/no retry; no production caller or real transport wired. Synthetic callback tests do not establish semantic truth or live model cost. Private host verification pending.

- Ordinary A6 private final-refill adapter binds exact in-memory receipt and selected Evidence, not immutable ES snapshot/TLS identity or owner authorization; rejects overlapping rescue/adaptive/shared source budget, incomplete/non-single-page, replay mismatch, feature revocation and mutation. Trusted owner/endpoint/model/egress callback, true bounded transport and actual report/refill invocation remain unwired; private host tests unavailable via connector. Existing known-issues/backlog compaction is separately pending; do not drop unresolved items to shorten context.

- A6 private HTTPS composition implements actual Requests transport but synthetic tests do not establish real model support or deployed egress/owner policy. Existing connect/read and elapsed checks are not hard wall-clock cancellation. No production invocation, automatic activation or full observed resource integration. Private host and same-snapshot quality/cost gates remain open.

- Ordinary A6 private report runtime route still requires independently installed trusted authenticated owner/source/endpoint/egress callback and explicit deadline; no production API/job caller provides these. Explicit A6 selection intentionally defers competing optional model/local-budget diagnostics even if it abstains. Narrow single-page nonzero-strict same-source pilot; zero-strict, dynamic ordinary facets, live model resource/correctness and real A/B unverified. Synthetic worker/transport tests not private-host acceptance; existing deadline is cooperative.

- Ordinary resource v2 includes A6/A8 adapter attempts, including transport failure and usage on a valid done envelope even if verdict rejected. Historical v1 excludes those adapters: do not compare mixed versions or infer absent counters as zero. No live provider evidence, full wire totals, or proof of pairing/snapshot. Synthetic tests pending Hosted CI. #614 formal security review receipt still missing despite human conditional approval.

- A9 private human review packet exposes source text locally by design; input, review and annotation must stay in an operator-owned private directory (Windows ACL responsibility). Deterministic ordering hides explicit arm/rank but not all inference or prior knowledge; digest is accidental-mismatch protection, not cryptographic attestation. Selected citation union is not corpus recall or full report factuality; actual independent labels, same-snapshot paired run and private model acceptance remain open. #614 independent formal security review still absent.

- Integrated Chat review packet is local, operator-attested pairing only. Canonical decoded-content digest detects accidental changes even in sidecars, not cryptographic attestation or proof of same run/snapshot; no network or live capture. Aggregate canonical manifest plus loaded files limited to 2 MiB; larger datasets must be divided into independently assessed batches. Missing observations remain null and mixed versions rejected. Source text requires private directory; no automatic labels or full provider totals. #614 formal security review receipt absent on latest synchronized HEAD.

- A9 frozen report pair uses existing narrow exhausted nonzero-strict legacy heuristic pilot, not the production same-round dual-verdict A6 or full Data Agent/ES/report job pipeline. Trusted caller must provide actual independently authorized model/destination transport, enforce deadline/no retry; cooperative checks do not cancel in-flight IO. No default caller or live model test; synthetic callback tests not factuality or provider-cost evidence. #614 remains blocked by formal independent security review and main synchronization. Archive-first compaction still pending.

- Frozen dual-verdict A9 mode retains the existing narrow heuristic parity eligibility prerequisite, so not representative of every live ordinary A6 case. Semantic callback may use synthetic or independently approved real evaluator; adapter does not establish HTTPS/owner authority or live ES receipt. Provider calls/tokens remain unknown, callback counts only; report grants separate, deadline cooperative. No private host acceptance. #614 formal independent security review absent; no activation.
