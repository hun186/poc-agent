# Architecture and Engineering Decisions — SRAF (compacted 2026-11-12)

## Current Summary
### Core authority and trust

- Keep existing `sra_api/` and `api/` compatibility, real Agent/LLM/ES/DOCX, Auth/RBAC/owner isolation and audit. Do not create replacement auth, scheduler, Report Job queue or mocked production authority.
- SQL Server Requirement Set/Version/Snapshot is authoritative; `sra_schedule` versions, Handoff leases and fencing own recurring execution; API-lifespan Report Job Worker owns reporting. SQL transactions do **not** atomically encompass external HTTP, Elasticsearch or filesystem writes.
- Product v4 Tasks require superuser provisioning/activation and owner/CAS-revision fencing. Service keys only use permitted provisioned operations; idempotency binds principal, route/target and canonical semantic payload (including empty-body Run). Draft changes require independent authorization.
- Deployment provenance must have independently reviewed source/manifest policy identity, exactly hashed managed release inputs and strict active module/path checks. Deployment-local SQL registry/credentials are never included, printed or automatically uploaded. `release` fails closed on drift; `functional` tolerates only specifically allowed ordinary runtime-byte drift and **cannot** establish release acceptance.
- OFF-0/1/2/3 and Hosted tests are `PARTIAL_ONLY_NOT_ACCEPTANCE`. Strict TLS CA+IP SAN required before any authenticated private ES/SQL request; SAN WARN and no-network/anonymous TCP are not release trust.
- Operator E2E preflight occurs **only** on authorized operator request, never ordinary API startup (#319). The server's 540s cooperative limit and Linux client's bounded 600s GET timer are not SDK/ES cancellation. On timer conflict or untrusted API socket, fail closed before credentials.
- Dedicated ES E2E fixture uses exact owned index/IDs/full source and create-only missing-doc recovery, no auto-delete/rollback. Operator E2E capability Plan is process-local and immutable, published only after whole successful preflight; rerun suspends new admission on failure/drift; in-flight verified jobs keep pinned Plan including their tool threads. Production reports always use real LLM/ES.
- Linux same-UID/project private flock and opaque epoch can revoke stale local plan admissions; this is neither distributed lock nor peer Worker Plan authorization. Future distributed guarantees require separate design and approval.
- Preserve staged real Report Job progress in existing SQLite v2 and existing owner-scoped status/download API; no invented percentage, GPU attribution, hidden timeout or new queue. Browser keeps bearer in memory, same-origin HTTPS and no blind POST retry.

### Operator and release design

- Reuse canonical OFF-1 probes via a conservative root shell dispatcher. `quick` is anonymous and read-only; `diagnose` can opt into bounded TCP; `no-network` never opens sockets; authenticated ES/ODBC tests and Report Job execution remain separately selected. OFF-1S listener proof is mandatory before bearer and is not equivalent to passive process observation.
- SQL OFF-1G executes only a fixed least-privilege ODBC18 TLS-authenticated `SELECT CAST(1 AS int)`, not SRAF production SQL registry operations. ES OFF-1B checks strict TLS/IP SAN and bounded literal configured index reads; do not weaken identity requirements or test invalid credentials in routine quick checks.
- Evidence output remains under an existing checked private no-follow dirfd tree; optional absolute operator-selected path is subject to the same rules. OFF-4 diagnostic TXT uses fixed allowlisted cause/remediation tuples; no raw error, prompt, model, SQLSTATE, host path or secrets.
- OFF-2 release selection uses nine **explicit** existing operator root Shell/Python paths, not blanket trust of `tools/`. List-only hash checks require a separately trusted SHA-256 of the manifest and are always partial; no implicit pin calculation, wheelhouse, OS/ODBC/model transitive dependency claim, generated signatures or migration. OFF-5 real restore remains separate.
- **Issue #354 canonical real E2E input:** use null `DeadlineDT` (existing `empty_to_null` optional `expires_at`) rather than arbitrary far-future date or runtime mutation. Preserve all three real ITEMNO/TITLE/CONTENT and non-expiration cells; keep historical workbook unchanged for exact data comparison. New canonical SHA `fa5171dce02630ace09b042be3b490995bdedf0152bf9b61af30ba1fe682843d` is a source-file pin **not** an attested/signatured release manifest. A reviewed build and private Linux `FULL_LIVE` remain mandatory.

## Recent Decisions
- **2026-11-12 synonym alias precision:** Limit equivalence-class union to explicit LLM synonym links between actual input *core terms*; use earliest input representative, do not union on mere substring matching or noncore overlap. Remove shared ambiguous noncore aliases instead of letting them satisfy unrelated required axes. Expand traditional/simplified variants after stable grouping; keep the same single synonym LLM call and date-safe Evidence contract. Prompt checks official↔common names only for confirmed identical referents and forbids nearby/related entities. Synthetic-only verification; no implicit live ES accuracy guarantee.
- **2026-11-12 merge gate:** user requested reviewable before/after; hold merge until their confirmation, independent final-head CI/Review and `.codex` reconciliation with other open PRs. No production deployment or credentialed tests.

## Archived History
- Full pre-compaction decisions: `.codex/archive/decisions.md-20261112-103600.md`, verified source SHA `723b3602d143d5df5d15f773d23e43dbdebb6db2`.


- **2026-11-12 #397 P1-b design (not merged):** To avoid unsafe broadening, default `SRAF_EVIDENCE_RESCUE` OFF. Opt-in eligible only when 1-2 strict citations exist, ≥2 topic groups, strong strict Evidence-text anchor in same ES source-hit ordinal, canonical Event/Timeline date validator passes and candidate has a topic **text** match. Mark rescued citations weak, deterministically prefer topic-group count and ES relevance; skip oversized text, cap candidates/characters/inspected citations/documents. No model/ES calls, no cross-doc UUID correlation, no relaxation of zero-count existing fallback. Leave global adaptive P1-c and token-budget P1-d separate.

- **2026-11-12 #397 P1-c conservative design (candidate):** the source-only stage requires the prior #404 flag and new independent `SRAF_EVIDENCE_SOURCE_REFILL` opt-in. Restrict to strict Evidence-text anchored ordinal; inspect only existing ES response `_source` with hard per-doc/event/JSON/text caps, and reparse an allowlisted source-only structured projection rather than creating a second date linker. Require complete local Event/Timeline links, canonical date validation, at least one literal text topic-axis match, no metadata-only rescue. Keep original strict before new source strict and weak, never cross-doc UUID match, no LLM/ES/SQL calls, default results unchanged, and no auto-deploy without operator acceptance.

- **2026-11-12 #401 merge strategy:** preserve full current main (merged #403–#405) and old #401 history with a two-parent integration commit, then reapply reviewed trace-only parser/snippet modules and explicitly integrate count-only instrumentation around both #404/#405 rescue branches. Never replay stale `.codex` snapshots or roll back source date guards. Trace stage key allowlist and bounded integer values protect privacy; record only candidates/selected counts with no raw text, identities, dates, Event IDs, or source paths. No new API/LLM/ES calls. Final exact-head CI and independent Codex Review are merge prerequisites.

- **2026-11-12 #402 integration decision:** preserve all current #401 retrieval trace, #403 alias grouping, #404/#405 bounded date-safe Evidence rescues and still-valid Product/Excel/Report API contracts. Reapply previously reviewed #402 count-only report boundary with its existing `SRAF_EVIDENCE_TRACE=1` opt-in, remove unconditional raw Evidence preview logging rather than moving secrets behind a flag, and keep a separate schema from retrieval. Do not invent cross-stage correlation or token accuracy; validate new exact-head Python3.10/3.11 Hosted CI and independent formal Codex Review before merge.


## 2026-11-15 #397 P1-d — source-diverse report Evidence candidate (NOT MERGED)
- Preserve default strict-first report Evidence selection; alternative is explicit opt-in `SRAF_REPORT_DIVERSE_EVIDENCE=1`, round-robin among prevalidated source IDs within strong/weak classes. Unknown IDs are separate groups; no data mutation/ES fetch/LLM call. Deterministic count coverage is preferable to silently promising semantic ranking or a token limit. Keep feature off for live use until separately approved evidence.


## 2026-11-15 #397 P1-a — identified source coverage counters (NOT MERGED)
- Reuse existing opt-in `SRAF_EVIDENCE_TRACE=1` and emit numeric identified-source coverage for incoming/picked/actual LLM-input rows; no independent second trace channel or ID hashes. Reconcile post-field-selector rows by existing `ref_no` instead of requiring the LLM to receive UUIDs. Keep additive v1 count-only log schema, no HTTP/API response change.


## 2026-11-15 #397 P1-e — offline source-coverage comparison candidate (NOT MERGED)
- Prefer one opt-in offline stdlib compare CLI over collecting private report/ES content or adding live API probes. Strict read-only bounded regular input, one record per file, numeric allowlist output, generic INCOMPLETE error with no local paths/raw payload. Comparison success is `PASS_PARTIAL`, never full report or token acceptance.


## 2026-11-15 #397 — Report Evidence count-only Word/OpenWebUI visibility (CANDIDATE, NOT MERGED)
- Use shared strict numeric-only Evidence usage contract and one common display formatter for Word/OpenWebUI; no direct ingestion of arbitrary logs into DOCX or browser, and no IDs/prompts in added count metrics. Preserve existing `SRAF_EVIDENCE_TRACE` logger and default-OFF source-diverse choice independently. Explicitly distinguish known-source retention from topic coverage and whole-corpus completeness.


## 2026-11-15 #397 — Experimental request-shared structured Evidence candidate budget (CANDIDATE)
- Never remove parser limits wholesale. Opt-in source preference only for documents with structured Event/Timeline, with a shared 1024 candidate and separate 2048 source-row/1MiB text ceilings; no additional ES round trip or automatic live enablement. Retain Event IDs & block-local date guard before Evidence survives, and leave unstructured/default-off path stable. Production activation requires operator acceptance/reversal.

- **Codex #411 P2 fix at new HEAD (recheck pending):** preserve inner-hit citations by deduplicated, bounded union with source citations even if 1MiB source scan cuts off before a date-valid tail match; restore exact default-OFF parsed-before-selected trace count semantics; preserve numeric string paragraph/source IDs after JSON normalization. Added partial-source and numeric-ID regressions. Latest-head full Hosted CI/formal independent Codex re-review remain required before merge.

- **2026-11-15 PR #411 latest Codex P2 array-text follow-up:** preserve existing one-element list-valued `text` (e.g. `['內容']`) under opt-in shared-source scan by bounding the one-item container then validating the inner string against original 4096-char and 1MiB request ceilings; reject nested/multi-valued arrays. Regression covers default OFF vs ON, four date-valid rows and oversized input rejection. Exact-head Python3.10/3.11 CI and fresh formal Codex Review still required; no private ES/LLM/DOCX claim.

- **2026-11-15 PR #411 Codex P3 Trace fix (pending latest-head re-review):** add fixed `inner+source` parser-mode enum to `EvidenceTrace.parsed_hit` allowlist (previously silently downgraded to `none`). Add default-OFF `inner` versus opt-in `inner+source` diagnostic count/absence-of-private-text regression to existing Python3.10/3.11 Evidence Trace workflow. Still no private ES/report/latency acceptance.


## 2026-11-15 — #397 P1-d / postfilter Evidence fairness (CANDIDATE, NOT MERGED)
- Created separate double opt-in `SRAF_EVIDENCE_SHARED_SOURCE_BUDGET=1` AND `SRAF_EVIDENCE_VALID_FAIR_BUDGET=1`, leaving main/#411 shared-source mode and default OFF untouched. Pre-source parser quotas water-filled by original ES hit ordinal within 2048 scanned/parsed citations and 1MiB shared source text; a deterministic strong-first round robin limits only date/topic-validated Evidence to 1024. Fixed count-only trace records eligible/selected/not_selected. No ES re-query/LLM/SQL/auth changes. 
- Synthetic 500+12 structured records, 980 wrong-date then 120 valid, invalid topic, later valid doc rescue, same UUID across indices, long text budget, and trace privacy tests. Hosted Python3.10/3.11 exact-head CI, formal Codex Review and real private ES/LLM/DOCX/performance acceptance are PENDING. Candidate quotas can still scan a bounded prefix and cannot prove exhaustive recall, perfect fairness or token budgets.

- **Follow-up before formal review:** source text quota now reserves an up-to-4096-char minimum per active ES source when total shared 1MiB can support it, so a single later long valid record is not starved by an early 2000-row source; strict global budget remains. Demand planner also counts returned direct named `evi` inner hits when `_source` snippets are absent, maintaining 3 verified inner hits in that scenario. Added dual-Python synthetic regression, still no live acceptance.

- **2026-11-15 extra fairness regression:** parser transfers only *unused actual* source-character budget from earlier ES hits to later hits; retains every later hit's reserved text share plus global 1,048,576-character ceiling. Prevents a legitimate 3996-character last hit from being dropped after 300 short prior documents despite unused budget. Python3.10/3.11 exact-HEAD CI and fresh independent Review mandatory.

## 2026-11-15 #413 — partial Evidence is preferable to silent timeout (CANDIDATE)
- Add an optional trusted-internal next-ES-page admission hook before enabling adaptive rounds, with a monotonic deadline and reserved generation time, no user-facing algorithm feature flag. If denied, retain only canonical date/topic-validated Evidence and explicitly mark search incomplete; never silently return no relevant articles or fabricate unexamined citations. In-flight ES/network cancellation and end-to-end OpenWebUI/proxy deadline are separate obligations and require independent validation.

## 2026-11-15 #413 B0 — user-approved two-agent strategy (CANDIDATE)
- Keep original first-round keyword extraction/prompt. Build a **separate round-2..N AdaptiveRetrievalPlanner** using prior search history, verified Evidence coverage gaps and cumulative budget to propose new optional semantic search axes. Both agents must reuse the same canonical ES, Event/Timeline date verifier, Evidence filtering and report modules; no second retrieval stack.
- Hard date/analysis periods, index, fields, core entities and manual-only keywords remain frozen in trusted server-owned QueryConstraints. Search result shortage never relaxes date. If original date parsing is demonstrably wrong, planner may only request trusted automated reparse (no human approval); revalidated versioned scope/checkpoint is later work, never direct LLM date mutation.
- No production integration before #397 single-round verified health, query-plan adapter, long Job budget/cancel and private acceptance.

## 2026-11-15 #413 long-report execution decision (PR CANDIDATE)
- Build future adaptive N-round retrieval inside the existing Report Job Worker/Agent; do not keep a Chat Completions HTTP connection open for 30m retrieval+10m generation. Preserve standard single-round Chat response, optionally submit a durable deep Job after single-round results only when verified user/tenant ownership, idempotency and resource admission are established; return a status link, not a promised completed DOCX.
- First narrow foundation: optional transactional bounded queue admission and queued-only cancellation, default preserving existing HTTP behavior. No unreviewed mode flag enables a fake adaptive job. Browser capability links, per-round canonical verified Evidence checkpoints, request-wide budget/stop and final OpenWebUI opt-in remain separate gates.


## 2026-11-15 #406 conservative question-subject semantics
- Distinguish request-local *original question* (#425) from LLM-refined/Data Agent core search terms. For first-stage offline subject-anchor policy use one explicit first-line user-written subject marker and exact unique semantic-axis membership; no generic NER heuristics or LLM-generated aliases are allowed to become mandatory without independent verification. This introduces a fail-closed optional candidate for subsequent shadow diagnostics only; it does not infer that ordinary unlabeled questions have no needed topic, nor does it authorize 3→2 Evidence admission. Real original-question disambiguation and precision/recall validation are separate gated work.


## 2026-11-25 #413 — portable deep runtime / ordinary-only isolation candidate
- Prefer portable explicit endpoints, DNS/loopback where identity matches and strict HTTPS, not blanket trust of private addresses. Keep ordinary-only opt-in isolation independent of authorization. Hold personal-token Pipe #505 pending service-side identity exchange design. No mandatory secret rotation or forced HTTPS change to existing OpenWebUI, no unreviewed bypass for credential-bearing transport.

- ARC A8b: use a dedicated TLS-verified operator-approved endpoint/model/index instead of the mutable default LLM singleton, disable environment proxies/netrc and redirects, and refuse oversized/incomplete responses. Operator egress attestation and ARC reservation are necessary but not owner/source authorization. No model verdict can remove Evidence.

- ARC deep DF: use same-round existing PIT only after canonical pages, never a separate snapshot or a query-page admission. Explicit operator concrete-index mapping attestation plus independent owner frequency permission. Malformed replacement PIT identity/failed close fail technical receipt; ordinary optional count failure abstains. No count-based Evidence changes without A/B.


- 2026-11-30 ARC direction: legacy zero-only relaxation is compatibility fallback, not target architecture. Avoid count-cliff by separating necessary entities from independent analysis facets, measure per-facet source/evidence and date coverage, allow simultaneous bounded tightening/expansion across facets, use actual marginal gain and shared time/cost budgets, preserve canonical scope and verified evidence. Initial A6 1–2 / max2 is safety pilot not final spec; no blanket threshold change, no automatic production enable until fixed-input replay and live quality/cost gates. Raw current-turn provenance for shadow must never be reconstructed from history or model rewrites.

- Candidate query expansion must not depend solely on the number of strict snippets: use attested semantic facet deficits for existing private A6 query Pilot; local counterfactuals and explicit hard constraints remain distinct. Model-proposed target labels must exactly match current missing labels before applying pressure strategy; no extra queries, no automatic evidence admission. Baseline remains default.

- A5 report input pilot: never reduce to a global top K without target/source/time witnesses; preserve exact support signature representatives, each target's source set and evidence floors, conservative max25% and 20-row floor. Different prose may have distinct information even within one signature, so require private quality A/B before broader or default deployment. Ledger and checkpoint unaffected.

- Actual deep A6 promotion Pilot requires same sole explicit required entity and linked two-axis candidate plus trusted semantic entity AND facet verification; canonical candidates distinct from semantic support. Atomic dual scan reservation prevents unrelated diagnostics starving verification; original scope, legacy zero fallback and strict evidence stay unchanged. Initial cap 2 only, not final adaptive specification.

- A6 prior-round deficit pilot uses bounded max8 total, round-robin uniquely mapped missing facets, new-source preference and per-facet max(evidence,source gap). Actual semantic entity + intended target required. Do not infer a facet axis from arbitrary model synonyms or claim prior deficits equal current gaps. Baseline remains default; zero fallback and real quality gates unchanged.

- A6 dynamic allocation should not buy semantic checks solely from stale prior gaps. Test all original pairs first, then check each prepared optional candidate only if it could repair a still-missing intended-facet or entity evidence/source threshold, stage accepted support locally; independent replay and evaluator remain sole commitment. Preserve conservative all-pair admission cap and count skipped vs tested separately.

- A6 reallocation: keep optional candidate pool bounded by existing all-pair capacity, permit alternatives after initial quotas, paid attempts capped by prior deficit sum; allocate only to currently useful candidates, prefer missing facets and novel sources, retain entity+intended semantic verification. Differentiate budget-skipped vs no-current-gain, never equate canonical candidates to verified semantic support.

- A6 candidate ranking retains novel-source preference even after the source minimum is satisfied while an evidence deficit remains. This is a tie-break among useful candidates, not permission to buy checks solely for diversity or exceed budget.

- Zero-strict A6 pilot: distinguish first-round zero from later verified-subject zero. Only replace legacy in a later complete bounded batch with prior entity support, exact mapped deficits and eligible direct subject/facet linked candidates; otherwise legacy unchanged. Reject candidates without entity+intended semantic support, try baseline next normally admitted round if none approved. Never force another round or claim legacy recall equivalence; require private A/B.

- First-round zero-strict pilot requires stronger candidate-pool eligibility than later-round takeover: pristine support, complete unique aspect mapping, direct subject+facet linked candidates for each mapped facet and at least two source identities. Candidate eligibility never implies semantic sufficiency; retain full semantic gates, exact replay and normal next-round recovery; no forced ES/LLM spend or live rollout.

- A9 compare human-labeled facet support and unique source counts per case/facet, with explicit uncertain labels and full/top20 boundaries. Zero baseline is a valid diagnostic; do not let overall row gains hide facet deficit regression or treat undefined precision as pass. Keep resource evaluator separate, no automatic rollout.

- Ordinary A6 final binding: require exact retained strict output of the existing bounded canonical parser, not an inferred UUID join, caller-supplied counts or a second selection policy. Revalidate private receipt and live feature state before/after assessment, keep original rows on abstention, reserve replay scan separately. This binding is not owner/egress authorization or proof of immutable ES snapshot; leave actual transport and runtime opt-in unwired until independently validated.

- Explicit private ordinary A6 request selection uses the existing report/tool lifetime and shared budget. Do not convert A8 grants into A6, silently fall back to competing optional model work or spend the A6 replay allowance on baseline shadow scans. Append only approved private same-source suffix after canonical refill, strip new private ordinals and preserve original retained hits/metadata. Existing public caller remains unchanged; independently authorized owner/egress policy and real A/B still required.

- Existing opt-in deep feedback should not classify canonical-only row/source accumulation as useful marginal semantic progress. With a complete attested round, zero semantic evidence/source/target gains and known zero deficit reduction, avoid immediate repeat of the same optional A2/A5/A6 strategy; allow ordinary admission/alternative strategy as before. Unknown or partial progress never triggers this suppression. No causal inference, new budget, default activation, security-policy change or forced stop.

- With complete semantic facet deficits, if every missing facet has zero evidence deficit but a positive independent-source deficit, prioritize existing opt-in candidate expansion over a local high-volume focus signal. Preserve original priority for mixed/unknown deficits and when expansion is disabled or immediately stalled. This is a bounded strategy heuristic, not new-source targeting or proof of gain; no authority or default change.

- Mixed-deficit pressure choice: use the same existing admitted planner call and exact facet positions to offer a source-only expansion alternative to focus. Only all-selected source-only labels may bind that alternative after fresh scope and feedback validation; otherwise preserve focus or baseline on revocation. Single strategy per round remains; no new caller authority, query DSL, or verified evidence change.

- Revalidate selected-facet strategy consistently at next-round admission, not global pressure mode alone; use same opt-in/feedback scope as planner. Ambiguous label shared by source-only and other targets is not eligible for the alternative. No widening of hard constraints or additional call allocation.

- Same-round mixed strategy foundation uses an optional aligned integer position per existing optional term, not separate unbounded query lists or model-selected modes. Private explicit opt-in and pre-advertised mixed deficit alternative only; every selected facet must have a term, unknown or ambiguous labels rejected, legacy reply remains valid. Revalidate at admission, discard association when scope no longer applies. No new authority/calls; mixed DSL and runtime strategy feedback are separate work.

- Mixed query execution: admission derives expansion term positions from exact trusted missing-facet assessment and validated model mapping; only existing admitted bound plan is executable. Existing private default-off opt-in and both scopes required. One frozen query/PIT, expansion subset as syn_terms, focus complement as bounded score bonus, all terms retain legacy candidate path. Revoked bound mixed plan uses baseline. Joint observed feedback cannot be attributed to individual arms; suppress only immediate mixed repeat when known zero semantic and deficit gain.

- Facet marginal measurement: use evaluator's immutable target order and count-only current support snapshot, pristine prior counts, actual callback object identity, and post-checkpoint observation. Each facet has independently deduplicated support; overlapping evidence not additive across targets. ES/planner elapsed cost remains joint, no arm causality. Observer abstains on mismatched counts and does not alter existing strategy, public audit or admissions.

- Facet cost/gain feedback remains advisory, not authorization: use current missing positions from exact evaluator/ledger, no duplicate labels or stale rows, no causal arm attribution, distinguish zero gain after actual work from unobserved/reuse-only. Private separate opt-in depends on existing feedback scope; preserve old response schema and prompt cap, share resource snapshot, no forced exclusion or new call allocation.

- Semantic stall rescue policy is a narrowly bounded opt-in exception to legacy canonical-only stop, not a blanket semantic gain override: exactly two trailing canonical-zero rounds following a positive canonical round, positive verified latest deficit reduction, valid facet advisory and remaining existing resources. Third consecutive canonical-zero stops; unknown or revoked feedback cannot authorize extra work. Existing planner may still stop; all execution and report gates remain.

- Operator E2E dependency compatibility: pin only the observed last-passing OpenTelemetry API version in a workflow-specific pip constraint; use resolver and pip check, preserve existing endpoint assertions and CI permissions. No production dependency pin or security assurance implied. Remove/upgrade the constraint only after compatible full operator E2E evidence, then separately validate production dependency closure.

- Separate default-off stagnation stop requires adjacent complete positive-canonical rounds with unchanged missing targets/deficits, known zero global semantic gain, actual assessments of every missing facet and observed ES/planner attempts. Stop before planner claim using existing NO_EXPECTED_GAIN; absent/invalid feedback abstains, bounded prior hint cleared at terminal. No causal cost or future-gain guarantee.

- Strategy memory is private request-local advisory only, maximum two plain prior hints plus current, contiguous same-gap observations with known gain and real cost. Newer positive observation supersedes older zero by strategy class; unknown breaks window. Mixed class stays joint, no raw data or new authority, existing prompt cap and default behavior preserved.

- Separate default-off history switch only prefers independently eligible A6 when current policy favors A5 and same-gap observed A5 zero/A6 not observed zero; all missing facets still need evidence. No permanent exclusion, no mixed-arm attribution, preserve source-only and original budget. Planner advertises switch only with memory present, then gate revalidates exact history; pre-DSL scope recheck degrades revoked preference to ordinary terms. No live promotion.
