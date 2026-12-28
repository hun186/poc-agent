# Architecture and Engineering Decisions — SRAF (compacted 2026-12-15)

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

- **2026-11-12 #397 P1-b design (not merged):** To avoid unsafe broadening, default `SRAF_EVIDENCE_RESCUE` OFF. Opt-in eligible only when 1-2 strict citations exist, ≥2 topic groups, strong strict Evidence-text anchor in same ES source-hit ordinal, canonical Event/Timeline date validator passes and candidate has a topic **text** match. Mark rescued citations weak, deterministically prefer topic-group count and ES relevance; skip oversized text, cap candidates/characters/inspected citations/documents. No model/ES calls, no cross-doc UUID correlation, no relaxation of zero-count existing fallback. Leave global adaptive P1-c and token-budget P1-d separate.

- **2026-11-12 #397 P1-c conservative design (candidate):** the source-only stage requires the prior #404 flag and new independent `SRAF_EVIDENCE_SOURCE_REFILL` opt-in. Restrict to strict Evidence-text anchored ordinal; inspect only existing ES response `_source` with hard per-doc/event/JSON/text caps, and reparse an allowlisted source-only structured projection rather than creating a second date linker. Require complete local Event/Timeline links, canonical date validation, at least one literal text topic-axis match, no metadata-only rescue. Keep original strict before new source strict and weak, never cross-doc UUID match, no LLM/ES/SQL calls, default results unchanged, and no auto-deploy without operator acceptance.

## Retained earlier decisions
- #397 source-diverse selection explicit default-off; preserve verified strict-first source grouping, original report limit and count-only ref_no reconciliation, no new trace channel or raw content. Shared structured parser bounded inner/source union preserves numeric IDs and one-item text arrays, 2048 scans/1MiB/1024 valid selections; fair text reserve and transfer only unused actual quota, two opt-in flags, default path unchanged. No claim of exhaustive recall or token calibration.
- #406 original question independent of LLM terms; conservative explicit subject marker unique semantic axis, trace-only until independently verified real quality; same structured Event/block source-hit identity and date gate, no inferred mandatory NER or automatic 3→2 admission.
- #413 one existing queue, immutable original scope, canonical ES/Evidence, bounded optional planner axes and generation reserve. Partial verified evidence explicitly incomplete rather than fake no-evidence; actual cancellation and proxy deadlines separate. Ordinary response saved before background deep admission, owner/tenant/idempotency and budget gates; queued-only cancellation. Date repair requires trusted reparse/versioning, never direct planner mutation. Explicit portable topology and strict TLS, typed ordinary-only isolation, #505 personal-token Pipe HOLD until stable server-side identity exchange. No default enabling or auth bypass.

- ARC A8b: use a dedicated TLS-verified operator-approved endpoint/model/index instead of the mutable default LLM singleton, disable environment proxies/netrc and redirects, and refuse oversized/incomplete responses. Operator egress attestation and ARC reservation are necessary but not owner/source authorization. No model verdict can remove Evidence.

- ARC deep DF: use same-round existing PIT only after canonical pages, never a separate snapshot or a query-page admission. Explicit operator concrete-index mapping attestation plus independent owner frequency permission. Malformed replacement PIT identity/failed close fail technical receipt; ordinary optional count failure abstains. No count-based Evidence changes without A/B.

- 2026-11-30 ARC direction: legacy zero-only relaxation is compatibility fallback, not target architecture. Avoid count-cliff by separating necessary entities from independent analysis facets, measure per-facet source/evidence and date coverage, allow simultaneous bounded tightening/expansion across facets, use actual marginal gain and shared time/cost budgets, preserve canonical scope and verified evidence. Initial A6 1–2 / max2 is safety pilot not final spec; no blanket threshold change, no automatic production enable until fixed-input replay and live quality/cost gates. Raw current-turn provenance for shadow must never be reconstructed from history or model rewrites.

- A5/A6: attested semantic facet deficits, exact missing labels, immutable hard constraints, no added query/admission authority. A5 retains exact target/source/time signatures and per-target source/evidence floors, max25% and 20-row floor; semantic nuance needs private A/B, ledger unchanged. Deep A6 same sole explicit entity + linked two-axis candidate + trusted entity AND intended-facet approval, atomic dual scan reservation, initial cap2; prior-gap max8 total round-robin unique facets, max(evidence,source gap), novel-source preference only among useful candidates. Test all original pairs first; optional candidates only if current gaps can be repaired, alternatives within all-pair cap/paid attempts ≤ prior deficit sum. Local staged support never committed except independent replay/evaluator. Distinguish no-current-gain vs budget/conditional skipped; no canonical-as-semantic inference. Dynamic opt-in short-circuit only decisive rejection; preserve accepted witnesses, strict/low-count path, original quota/replay, scope rechecks; revocation disables shortcut, no fabricated negatives. Omitted zero-gain facets are partial/unobserved, cost comparison abstains; no provider billing claim.
- Zero strict: later takeover only prior entity support, exact mapped deficits and complete bounded direct linked candidates; first-round stricter pristine support, complete unique mapping, each facet linked and ≥2 sources. Full entity/facet semantic gates, exact replay and normal baseline recovery; no forced round/spend, legacy recall equivalence or rollout. Ordinary A6 requires exact retained canonical parser output, private receipt and feature before/after, preserve baseline on abstention, separate replay scan, same report/tool lifetime/shared budget, no A8 grant conversion or competing work, append only approved same-source suffix with private ordinals stripped. Public caller unchanged; owner/egress and real A/B separate.
- A9 human review: per-case/facet support and unique sources, explicit uncertain labels/full vs top20, zero baseline valid diagnostic, undefined precision not pass, no overall gains hiding deficits; separate resource screen.
- Deep feedback: complete attested zero semantic evidence/source/target and deficit reduction may suppress immediate same optional strategy only; unknown/partial abstains, no forced stop. All missing facets source-only (zero evidence deficit/positive independent source deficit) prefer eligible expansion unless disabled/stalled; mixed/unknown preserve ordinary priority. Same admitted planner call, exact selected labels/positions, all-selected source-only for single alternative; ambiguous labels rejected, fresh scope/feedback at admission. Mixed opt-in aligned integer per term, every selected facet covered, legacy reply valid, only frozen admitted PIT/query; syn_terms expansion subset/focus complement score bonus, preserve legacy path, revoke to baseline. Mixed feedback joint only; suppress immediate repeat on known zero semantic/deficit gain.
- Facet observations: immutable target order, pristine counts, actual callback identity and completed checkpoint, independently deduped support not additive, joint ES/planner cost not arm causality. Mismatch/unknown/reuse-only abstains. Current missing positions, no duplicates/stale rows, existing feedback scope/prompt cap/resource snapshot; advisory only, no allocation or audit/admission changes.
- Default-off stall rescue exactly two canonical-zero rounds after positive with verified latest deficit reduction, valid advisory/resources; third stops, unknown/revoked denies, planner may stop. Default-off stagnation stop adjacent complete positive-canonical rounds, unchanged targets/deficits, zero global semantic gain, all missing facets assessed and ES/planner attempts observed; before planner claim NO_EXPECTED_GAIN, clear hint terminal, unknown abstains. Strategy memory current plus max2 contiguous same-gap known gain/cost, newer positive supersedes older zero, unknown breaks, joint mixed. History A5→A6 only if A5 favored but observed zero and eligible A6 not observed zero, all missing need evidence; advertise/recheck exact history, revoke pre-DSL to ordinary. Comparative default-off positive preference: both eligible/progress/support, all missing assessed; adjacent same-target transitions with actual evidence deficit reduction, reconstructed consecutive boundaries/global reconciliation, no worse every gain/count cost and strictly lower one counted cost; no weighted/elapsed-only/money/causal ranking, separate bounded comparison sidecar. Once-per-request reconsideration at verified stagnation only eligible A5/A6 absent in same-gap window with positive deficit and remaining capacity, consume before planner, revalidate advertised choice after callback/gate, no added quota. All defaults, original scope, independent authority and real-model gates retained.

- Operator E2E dependency compatibility: pin only the observed last-passing OpenTelemetry API version in a workflow-specific pip constraint; use resolver and pip check, preserve existing endpoint assertions and CI permissions. No production dependency pin or security assurance implied. Remove/upgrade the constraint only after compatible full operator E2E evidence, then separately validate production dependency closure.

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

- #785/#786 report limitations: exact ref partition, union meta-only and overlap-only/outside, qualify only all-limited sets; no semantic rejection, retrieval/model/stop change.

- #781 private ordinary report confirmation composition: #783 typed HighRejectionPilot now candidate private keyword passed from ask_with_report to synthesis, only when ordinary, no capture/joint, no incomplete search, no verified E2E scope. Default no pilot; no request/env/transport binding. Existing reviewer on applies confirmed partial removals to actual final prompt/citations/ref map; shadow preserves; all-negative, revoked/absent, invalid or timed-out remain fallback. Restricted deep/frozen paths retain off review. Integration tests submitted; CI/formal review, independent actual model authorization and private quality/latency acceptance pending. No automatic stop or deployment grant.

- #800–#802 preserve actual receipt owner/phase/lexical/raw-digest binding, bounded unknown-total strict canonical replay, single-use capture, independent exact model/prompt/source/destination/time grants, existing parent/ARC budgets, advisory only for independently missing mapped facets. No Evidence promotion, new quota, default production caller, deep hint mixing or stop override.

- #803 real disposable ES paired evidence shows changed decisions without final support/round/SDK improvement and extra callbacks. Retain optional private pilot for experiments, do not activate by default. First remove demonstrated wasted review when all targets are already canonically sufficient from the current grant alone. Preserve canonical verifier/ledger/commit and all authorization; do not infer provider quality/cost or broader ineffectiveness from this fixture. No API changes. Subsequent cumulative/zero/uncertain review suppression requires independent paired evidence and regression.

- #808 confirms bounded dual entity/facet synthetic approvals, no baseline loss. Preserve strict evidence; experiment only with request-local exact verdict reuse in benchmark, never assume live model verdict equivalence or skip authority checks.

- #809: exact controlled verdict reuse measured 30% fewer fresh verdicts with full pair/witness parity. Explore bounded local facet prefix, never conflate minimum coverage with exhaustive evidence or full-report quality. No live cache or stop authorization.

- #810: minimum-only stop is not a production recommendation; maintain bounded exhaustive reference, separately measure omitted facts/quality with authorized actual models before rollout. Consolidate matched policy receipts instead of adding speculative runtime mechanisms.

- Reuse existing private citation review/evaluation; direct input-bound aggregate path avoids intermediate annotation. No rollout from offline screen or synthetic tradeoffs.

- #813 upstream source configuration is independent of control registry; explicit opt-in, fixed ITEMNO and eight columns, validated table identifiers, no generated SQL from API input, collision rejection, no implicit activation.

- #813/#823 Web drafts use existing server RBAC, canonical eight columns and named private registry refs only; disabled creation, separate explicit confirm and reread after attempt, auth changes invalidate, no automatic retry/approval/activation. Approval and enablement must bind actual reviewed version and remain separately authorized; never accept arbitrary SQL/credentials from UI.

## Archived History (2026-12-15)

- Exact pre-compaction decisions: `.codex/archive/decisions.md-20261215-pr822-pre-compaction.md` at archive commit `8f9acf6d9e5063ec85665ff661130efa9b6cc296`, blob `59b5822a5d564180a63bd68052a52cb90ab97322`; decoded text and Git blob equality independently verified before rewrite. Earlier archive links and full receipts remain inside this exact archive.

- #813 first approval: superuser actual document read and canonical digest; lock version then profile, require draft and disabled/no active, set exact active version only. No legacy approval change, source/Profile enablement or schedule coupling. Readback after uncertain result, no blind retry.

- #813 split Profile/source enablement to keep independently reviewed operations; Profile enable only approved exact Active Version with recomputed canonical digest and locked disabled state, separate explicit confirmation and no retry. Source configuration, Product ownership, registry reference checks and schedule effects remain separate. Do not claim universal enforcement over legacy APIs.

- #813 first source enable restricted to disabled authoritative SQL with absent Set, exact active approved enabled Profile, canonical review digest and existing Product ownership guard; deterministic named registry validation is not upstream execution or credential/SQL content attestation. Independent explicit confirmation, reread after attempt, no retry/import/schedule.

- #813 schedule UI first exposes explicit read-only inventory/versions/batches using existing scheduler, not parallel scheduling machinery. Exact persisted version content read through existing digest validator; no auto polling or writes. Next independent draft and guarded activation steps; preserve Product ownership boundaries.

- Owner 2026-12-15 increases per-turn PR cap to 10; do not force 10 or bypass any exact-head, review, external/live or deployment gate. #813 separate reviewed SQL schedule draft path binds Set/source/active snapshot, rejects Product ownership/reservation, disabled only; no legacy API change or execution.

- #813 reviewed recurrence draft: disabled schedule, exact Set/active/latest version state and Product guard, existing four recurrence modes and canonical digest, separate confirmation; no approval or activation.

- #813 reviewed schedule approval restricted to disabled/no-due state and exact draft digest/prior active ID; existing Product ownership, canonical validation and audit; separate activation still required.

- #813 separate schedule enable review binds exact approved version, current SQL source/Set/snapshot/Profile and refs; explicit superuser confirmation, no retry or manual run. Existing legacy APIs unchanged; independent disablement and live gates remain.

- #813 reviewed disable and rename distinct permissions/actions; no cancellation, no need for healthy upstream to disable. Exact Set/name/active state and Product guard; recurrence edits via separate draft/approval.

- #813 scoped batch/item monitor read-only, bounded pages and metadata-only artifact evidence; avoid unbounded legacy run detail and exposing storage paths.

- #813 use read-only recovery triage first; preserve original identities and evidence, no automatic reset/replay or changed-only checkpoint alteration. Actual recovery requires independent safety design/authorization.

- #813 prepare retrospective SQL batch identity/artifact verification using existing authorized reads; do not replace live automatic claim, provenance, source parity or operator approval gates. No actual mutation or retry.

- #813 fail closed at reviewed SQL enable when API refresh pilot configuration absent/invalid; retain legacy default-off behavior and explicitly require independent real Worker consistency. Durable per-schedule freshness enforcement remains a separate design question.

- #813 strict demo reader probe is opt-in, no unsafe write-test or automatic privilege changes; fixed effective-permission scopes with conservative allowlists and canonical parity. Keep non-strict test compatibility.

- #813 observe actual managed continuous worker initialized mode, not /proc environment or API flag inference; boot/PID/start fence with safe marker, no automatic changes, legacy claims unchanged.

- #813 capture disabled unused demo baseline before any independently authorized enablement, preserve before snapshot/import/config/member identities; no automatic run or activation from verification.

- #813 optional strict unchanged-demo final verification binds baseline and checks stop/single run before/after artifact reads; fail on drift, no automatic retry or stop.

- #852 Treat the deployment owner's reviewed local inventory attestations as the source of display labels. Match a source's immutable identifier and current stored definition digest, or match a package's exact active snapshot identity. Require an independent evidence reference and leave legacy names and unmatched revisions unknown. Classification grants no operational authority.

- #853 empty common_instruction retains config and manifest v1 bytes and submission identity. A separate v2 envelope is unreadable to old recurrence readers. Block approval because approval changes the active version and the manual path can run a disabled schedule. A change of instruction leaves Requirement checkpoints intact.

- #856 retained the schema 2 runnable fence. A same-host startup marker and the existing Handoff owner lease lack release admission authority over control DB clients or the Report Job spool. The deployment conditions and restart/rollback test matrix are in docs/operations/requirement-schedule-common-instruction.md.

## #858 recurring deadline policy

- Keep source deadlines immutable and nullable. Exclude NULL from all scheduled policies and preserve explicit one-shot compatibility. Hold finite overrides until they can be enforced across the entire handoff chain. Cutoff is exclusive at schedule selection, DB-time prepare and each outbound POST. Preserve in-flight identity and separate historical NULL/expired outcomes.
- Demo v2 layers explicit near/later deadlines on the pinned three canonical business rows and uses a separate table and isolated control/spool. v1 historical tools keep their original membership contract. Snapshot provenance remains owner-attested for exact scope.

- #860 Use the configured SRAF logical default for new drafts. Preserve existing models on edit. Disabled alone cannot prove activation history. Separate confirmations remain for draft, approval, enable and stop. A report record does not prove current file integrity.

## #864 optional Requirement runtime

- Separate core startup, SRAF-owned control schemas and the external SELECT-only source. Keep the existing Handoff key, leases, SQL transactions and SQLite Report Job Worker. Withdraw managed dispatch on worker exit and recover durable intents through the existing reconciliation path.

## #862/#863 and #860 schedule experience

- #862 uses one explicit default-off deployment flag. #863 shares the exact persisted schedule item via a dedicated read route and validates immutable Handoff metadata and artifact bytes without granting Report Job admin.

## #849 Report writing preferences

- #849 keeps token budgets and Evidence selection, adds allowlisted provider completion metadata and prompt-revision observability, and isolates writing-only choices from grounding rules. Freeze accepted ordinary Job preferences in its existing options, and hash only the explicit request for idempotent replay.

- #869 reads current process settings through allowlisted safe projections. Preview preserves dotenv precedence and performs no writes. Profile editing stays on the existing Report Jobs page.
- #869 saves a guarded integer-only suffix in existing .env.local. Live environment stays unchanged; use the startup source and same-process worker state for readback.
