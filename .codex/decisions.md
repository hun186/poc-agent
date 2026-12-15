# Architecture and Engineering Decisions — SRAF (compacted 2026-12-14)


- #813: retain existing SQL_QUERY adapter and named reviewed registry; source principal SELECT-only, private local registry ignored; demo DDL manual and separate from control store. Preserve authoritative snapshot semantics, no silent stale or partial source on refresh failure. No production activation.
- Exact prior active file preserved at `.codex/archive/decisions.md-20261215-pr812-pre-priority.md` (`0e0239d04bf0e1d6c5db91ddb72b55ffd4f0406b`); verified blob and decoded-content equality.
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





## Retained earlier decisions
- #397 source-diverse selection explicit default-off; preserve verified strict-first source grouping, original report limit and count-only ref_no reconciliation, no new trace channel or raw content. Shared structured parser bounded inner/source union preserves numeric IDs and one-item text arrays, 2048 scans/1MiB/1024 valid selections; fair text reserve and transfer only unused actual quota, two opt-in flags, default path unchanged. No claim of exhaustive recall or token calibration.
- #406 original question independent of LLM terms; conservative explicit subject marker unique semantic axis, trace-only until independently verified real quality; same structured Event/block source-hit identity and date gate, no inferred mandatory NER or automatic 3→2 admission.
- #413 one existing queue, immutable original scope, canonical ES/Evidence, bounded optional planner axes and generation reserve. Partial verified evidence explicitly incomplete rather than fake no-evidence; actual cancellation and proxy deadlines separate. Ordinary response saved before background deep admission, owner/tenant/idempotency and budget gates; queued-only cancellation. Date repair requires trusted reparse/versioning, never direct planner mutation. Explicit portable topology and strict TLS, typed ordinary-only isolation, #505 personal-token Pipe HOLD until stable server-side identity exchange. No default enabling or auth bypass.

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

- Comparative pressure preference: separate default-off opt-in depends on #659, only validated same-gap, independently eligible A5 and A6, both observed progress and facet support, all missing facets evaluated; A6 must be no worse on all measured gain dimensions and counted resource dimensions, strictly lower in one counted cost. No weighted score, elapsed-only ranking, monetary cost inference, or causal claim. Preserve previous zero-gain switch and original default; recheck exact reason at admission and cost-specific scope at DSL.

- P1 correction supersedes equal post-gap requirement for positive cost comparison: compare only adjacent measured same-target transitions with actual evidence deficit reduction, reconstructed consecutive boundaries, unchanged target membership, global deficit reconciliation and independent eligibility. Keep #658 same-gap memory unchanged for zero-gain decisions. Distinct bounded comparison sidecar; no fixed-snapshot or causal inference.

- Once-per-request default-off stagnation reconsideration coordinates #657 and existing history-aware strategy choice without changing the stop criterion itself. Use exact same-gap observed window, independently eligible selected A5/A6 absent from that window, positive evidence deficits and existing ES/planner/time capacity. Consume chance before planner admission, require same advertised strategy and memory, revalidate after callback and gate; ordinary post-admission scope fallback remains. No additional quota or claim of untried over entire request.

- Dynamic A6 optional semantic allocation: separate default-off coordinator opt-in with existing relax authorization. Use existing exact entity AND intended-facet admission predicate to order decisive checks, skip irrelevant callbacks only after explicit rejection; never change accepted witnesses or strict/low-count path, no fabricated negatives, original quota and canonical replay intact. Current A6 scope recheck before callbacks; conditional revocation disables short circuit. Counts not provider cost proof.

- Conditional A6 omission measurement uses actual skipped witness opportunities, not counterfactual provider billing. Preserve positive gains; a zero-gain facet with omissions is partially observed (or unobserved if no actual assessment/reuse), cannot serve as complete zero-gain input; observed cost choice abstains if compared missing facets have omissions. Exact evaluator positions, completed checkpoint boundary, existing scope and legacy payload parity.

- Deep A/B evaluation: use actual trusted-loop count-only observations and explicit paired inventory, not fixed synthetic outcomes as live proof; reconcile complete round/coverage/resource chains and final stop planner. Freeze declared common snapshot/config, distinct policies and case/arm/run identity; intent before dispatch is not authority. Private exclusive journal writes once, bounded quiescent POSIX input and exact raw-log digest, reject extra/torn/duplicate/wrong-arm records, retain explicit absent/unknown/raised partial costs, no raw log persistence, retry/resume or inferred result/provenance. Direct attempts require explicit trusted grants around one-time intent, exact measurement attachment and safe audit; alternate A/B dispatch, distinct mutable request states, compare same-case local limits, monotonic admission cutoff not hard runtime deadline, stop on invalid/denied/unknown/raised/nonrecoverable; preserve incomplete denominator. Actual common data/model/time/source identity, factuality, provider usage and authorization remain independent operator obligations. Isolated real ES fixture benchmark measures document retrieval/canonical precision, recall/MRR separately; no committed corpus, production connection or live Mapping proof. Paired engine holds vocabulary/planner/truth callbacks and configured budgets equal, complete page chains and common read-only index with distinct PITs per round, four positive sources/target, comparable observations not required positive gain; no true model quality/cost or same-snapshot proof.

- Owner direction 2026-12-05: freeze unrelated new isolated optimization components; prioritize end-to-end existing capability integration and stage receipts. Component benchmark does not attest full report pipeline. Compare genuine original A, integrated base multi-round B, integrated advanced C; no new public mode/API requirement or production authorization. See docs/operations/sraf_intelligent_retrieval_architecture.md.

- Owner decision: AI-derived lexical strategy must adapt to database composition, question quality, model hypotheses and actual evidence feedback. Preserve original question, explicit hard constraints/locked keywords, semantic relevance, existing authorization and budgets; first preparation result is a historical snapshot, not immutable search terms for all rounds. Reuse A1–A9 as conditional capabilities, not a fixed sequence. Prioritize coordinated ES and Evidence strategy admission and execution over isolated new optimizations. See architecture §6.

- Owner 2026-12-06: prioritize bounded batched multi-target semantic witness transport over scalar model calls. Target ceil(configured report Evidence cap/4), dynamically split by full encoded input + output + context reserve; no silent truncation or four-call guarantee. Preserve exact local evidence/source binding; normal compact complete ordinal+target decisions, optional verified original short quotes only for focused review. Failed batch is unknown, not negative; only authorized bounded recovery, hard security failures stop. Passive vs active shadow, per-stage/round/batch resource and fallback receipts, sanitized Word appendix required for integrated acceptance. Do not increase actual report cap by implication. Defer multi-round report synthesis as future design until retrieval complete.

- Owner 2026-12-06: automatically discover model context at explicit trusted composition; distinguish advertised native, model-file default, currently loaded context and operator cap. Use minimum of configured cap, native and loaded (or default when unloaded); defaults/observations are conservative, not hard proof. Missing metadata retains explicit configured cap and logs unknowns; never raise a confirmed lower cap. Separate planner/semantic/report roles. No implicit activation, live host query or new provider authority in development. Next: dynamically calculate each batch's output budget from actual all-positive JSON shape and context/response limits; quarter is a quality/size target, not hard forced call count. Borrow GLM task-setting principles without importing its queue or changing GLM.

- #698–702 verified: one attested completed-round planner hint, distinct callback versus logical costs; same-mode adjacent comparison only, fresh checks for every missing facet before zero-gain inference, unknown cost abstains. Preserve hard scope/budget and one-shot rescue. A4 immutable dispatch order with revocation fallback; A6 strict-first shared cap and AND admission, omitted work not negative. Unified count-only report receipt never grants authority. Full prior decisions archived at .codex/archive/decisions.md-20261206-job-stage-receipt.md.

- Stage timing: measure within existing claimed runner, preparation claims are not provider calls; report callback boundaries and generation wall time separately. Word shows only pre-export facts; log actual build/commit and runner-to-commit elapsed after successful publication, no second export or changed commit behavior. Missing/invalid optional stages never erase a valid retrieval receipt.

- Completed batch dispatch/fallback counters supplement the existing receipt; no log scraping, no new authority, no change to inference or recovery policy. Missing optional details do not invalidate core receipt.

- Candidate independent index grant: permit auto-discovered document identities only under explicitly approved whole-index dataset policy, separately from read RBAC, default off, no ambiguous document/index union. Keep document-only mode for mixed or non-certified datasets; startup/provisioning and operational certification separate.

- Operator direct report evidence default belongs under effective account home; keep existing no-follow guard, explicit override, no auto migration or changed formal report storage. Do not enable deep mode just for smoke test.

- Owner 2026-12-07 product decision: after ordinary report rendering and successful save, evaluate necessary deep work from bounded captured facts and dispatch low-priority background only if needed; do not make model/ES calls to block initial answer. Keep independent Word versions, owner-scoped stable link and authoritative checkpoint UI; no fabricated ETA or automatic history overwrite. Stage 2 active Pipe status and Stage 3 version switching require actual OpenWebUI validation. Existing security/deployment gates unchanged.

- Initial report association: only a matched persisted exact snapshot, no last-turn fallback. Same SQLite transaction as deep job/checkpoint; retain first relation, never rebind on retry. Optional absence preserves current admission and is not paired; retention, read-time revalidation and real first-round reuse separate. No public authority or duplicate storage of sensitive report text.


- Initial retention candidate: canonical bytes from already observed exact snapshot, immutable bounded private archive in existing SQLite transaction; no automatic eviction, no latest-turn fallback or LLM reexecution. Read-time hash and current generation checks, dual existing scopes. Keep old reference-only rows honest. Capacity/retention lifecycle and UI availability separately designed; no deployment.

- Selected-job paired UI: separately verify initial archive once per watch; no repeated large BLOB verification per poll. Initial and deep download have independent conditions but shared controller/authorization fencing. Original link and legacy UI remain unchanged; no fabricated availability, no new credentials. Download revalidates.


- ETA policy: #762–768 exact phase/mode, immutable model/runtime/release, workload/load schema and bucket identity; pre-phase measurement and frozen schema, reject missing/stale/future; no guessed thresholds or live attestation by bool. Real sample provenance, persistence, completeness and holdout required before runtime. No numeric ETA on insufficient data.



## Archived History (2026-12-13)
- `.codex/archive/memory.md-20261213-bucket-review-compaction.md` — exact pre-compaction content and blob `fa5d9448f05b3a2272c28c7b02978f0b93806199`.
- `.codex/archive/backlog.md-20261213-bucket-review-compaction.md` — exact pre-compaction content and blob `7d574aaceaa944d70c1ff7b0c7cac3b2357c54a7`.
- `.codex/archive/architecture.md-20261213-bucket-review-compaction.md` — exact pre-compaction content and blob `b173070fcd9139c4bc7e88a7589a3bbcaf45659d`.
- `.codex/archive/decisions.md-20261213-bucket-review-compaction.md` — exact pre-compaction content and blob `d124f8736bee2923d1387e80ddca98a055ef0d7b`.
Archive commit `21d3b4734c5c2c430fa909c9f5fc6a09b285c5a7`; all four archived files were fetched back and exact blob SHA and decoded content matched before active rewrite. Prior archive links and full historical receipts are retained in these snapshots. Read archived material only for specific historical investigation; current code and exact-head receipts supersede old candidate status.

- ETA ledger design: one exact cohort per explicit private database, append-only via supported API, independent plan fingerprint and complete-roster check. Never replace a failure with success. Do not conflate local database completeness with independent attestation, live calibration or runtime permission.

- Recovery must not infer termination from restart/timeout; independent closed-attempt evidence and latest persisted positive lower bound only for censoring, no automatic fallback to failure/success or guessed duration.

- Start with explicit one-claim terminal collection using existing Worker, never a second queue or automatic provider admission. Observer failures do not affect report completion.

- Progress observation only under explicit interval and separate exclusive connection; preserve independent feature/attempt validation and stop before terminal write. No hard wall-clock guarantee for stalled filesystem.

- Owner direction 2026-12-13 supersedes ETA/interop expansion: prioritize core ordinary/deep report delivery, retrieval and usability; park ETA after #773 and GLM #506 shared resource coordination as auxiliary later work. Preserve all evidence and HOLD/live/security gates. Both projects independently install/run/update without fixed repo path/start order or mandatory peer service. No automatic runtime ETA or cross-project integration; return only after core maturity and actual need/evidence. No GLM repo mutation in this SRAF task.
- Paired report retention visibility before any destructive lifecycle; preserve legacy boolean and one selected-job probe.

- Ordinary-only snapshots must not create a fake Job. Explicit scoped retention and same logical paired cap, no automatic migration or activation; keep exact observed turn identity instead of prompt/client-key dedup.

- List only owner/generation metadata, no BLOB reads or global totals; existing export and revalidation on selected download. Separate history route before generic Job ID; preserve existing endpoints.

- Separate archive and Job history pages avoid ambiguous merged pagination; one existing owner-fenced download controller and no new credentials. No fabricated title or availability.

- Title projection derives only explicit heading or labelled core terms from verified archive, optional read scopes and no prompt exposure. No auto migration or extra provider calls.

- Read-only POST search to avoid keyword in URL, scope-fenced metadata only, exact title validation before pagination; no silent old-backend fallback.

## #781 high rejection confirmation (candidate)
- Keep >20% guard default; only an explicitly composed private callback with distinct model/callback identity, independent caller authorization and exact payload capacity, before/after checks, one remaining original call and wall/character budgets, can confirm the entire proposed subset. No partial commit or all-negative deletion; do not use weak flags or zero aggregate documents as authority. Shadow never deletes. On is candidate-only; no production composition or new permission. Different identifiers do not attest provider independence; real fixed-input labels and scope checks remain mandatory.

- #781 P0-C: keep structured interval-overlap recall (including Event without Timeline). Preserve existing weak/meta/mixed provenance through selector; report/reviewer must not promote metadata alone or coarse time overlap to an in-window event. Prompt/packing safeguard only, not deterministic semantic adjudication or live acceptance. No automatic deletion, new public API or external transport.

- #781 window-relation candidate: classify canonical supplied structured intervals against actual report t as contained/overlap_only/outside/mixed/unknown. Unknown for legacy, invalid or inconsistent precision; invalid query/duplicate refs abstain. Add top-level advisory only on ordinary final post-review payload; no Evidence row, citation, recall, deletion, restricted replay or provider call changes. Not a truth/semantic judgment; live quality pending.

- #785 verified merged 538cba251bee654dd437d4868f2832219d53e8cb, 12/12 Hosted, 362 report and 211 date pytest per Python version, clean receipt 7686477870. #781 candidate final-row limitations notice: count union of meta-only scope and overlap-only/outside intervals; validate exact ref partition; qualify only all-limited sets, not mixed/unknown by default. No semantic rejection, retrieval, extra model call, stop or restricted replay change; synthetic CI/review pending.

- #781 private ordinary report confirmation composition: #783 typed HighRejectionPilot now candidate private keyword passed from ask_with_report to synthesis, only when ordinary, no capture/joint, no incomplete search, no verified E2E scope. Default no pilot; no request/env/transport binding. Existing reviewer on applies confirmed partial removals to actual final prompt/citations/ref map; shadow preserves; all-negative, revoked/absent, invalid or timed-out remain fallback. Restricted deep/frozen paths retain off review. Integration tests submitted; CI/formal review, independent actual model authorization and private quality/latency acceptance pending. No automatic stop or deployment grant.

- #800–#802 preserve actual receipt owner/phase/lexical/raw-digest binding, bounded unknown-total strict canonical replay, single-use capture, independent exact model/prompt/source/destination/time grants, existing parent/ARC budgets, advisory only for independently missing mapped facets. No Evidence promotion, new quota, default production caller, deep hint mixing or stop override.

- #803 real disposable ES paired evidence shows changed decisions without final support/round/SDK improvement and extra callbacks. Retain optional private pilot for experiments, do not activate by default. First remove demonstrated wasted review when all targets are already canonically sufficient from the current grant alone. Preserve canonical verifier/ledger/commit and all authorization; do not infer provider quality/cost or broader ineffectiveness from this fixture. No API changes. Subsequent cumulative/zero/uncertain review suppression requires independent paired evidence and regression.



- #808 confirms bounded dual entity/facet synthetic approvals, no baseline loss. Preserve strict evidence; experiment only with request-local exact verdict reuse in benchmark, never assume live model verdict equivalence or skip authority checks.


- #809: exact controlled verdict reuse measured 30% fewer fresh verdicts with full pair/witness parity. Explore bounded local facet prefix, never conflate minimum coverage with exhaustive evidence or full-report quality. No live cache or stop authorization.
- Exact pre-compaction decisions (including earlier archive links and historical integration references): `.codex/archive/decisions.md-20261215-pr809-pre-compaction.md`, commit `a4831a5006f3726a67b5192b8d725b89aa9a5029`, blob `2283a9b449c4d26d6f18569169f6ebc37eca2dfe`; verified exact SHA and content before rewrite.

- #810: minimum-only stop is not a production recommendation; maintain bounded exhaustive reference, separately measure omitted facts/quality with authorized actual models before rollout. Consolidate matched policy receipts instead of adding speculative runtime mechanisms.

- Reuse existing private citation review/evaluation; direct input-bound aggregate path avoids intermediate annotation. No rollout from offline screen or synthetic tradeoffs.

- #813 upstream source configuration is independent of control registry; explicit opt-in, fixed ITEMNO and eight columns, validated table identifiers, no generated SQL from API input, collision rejection, no implicit activation.
