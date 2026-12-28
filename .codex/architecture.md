# System Architecture — SRAF (compacted 2026-12-14)

## Current Summary
- **Core and boundaries:** Production FastAPI ASGI `app.py` / `sra_api/` (`api/` compatibility namespace), real Agent/LLM, Elasticsearch, SQL Server, DOCX/Word. `agent/` owns routing/retrieval/refinement/report generation; `data_ingestion/` owns ingest. This is real production code, not a mocked/demo API.
- **Source authority:** Requirement SQL Server immutable Set/Version/Snapshot/Import Run authority; `requirement_scheduler/` and `sra_schedule` own versioned Schedule/Handoff leases. API lifespan Report Job Worker and launcher-managed Schedule/Handoff Workers are distinct. Durable report phases remain in the existing SQLite ReportJobStore, **not** a new queue. Product Task integration reuses existing Requirement/Agent/Handoff/Report Job/RBAC/audit with schema-v4 and CAS/idempotency boundaries; do not infer live success from CI.
- **Privileged surfaces:** `data_reader`, `data_editor`, `db_operator`, `superuser` and Service Keys are distinct. Browser signed resource capabilities enforce representation/action; owner scoping, SQL/ES ACL and transport/TLS identity are security boundaries. No production SQL registry, credentials, host paths or model prompts in offline release evidence.
- **Release provenance:** `shared/runtime_provenance.py` plus schema-v2 `REQUIREMENT_E2E_PROVENANCE.json` govern reviewed runtime-file identities. Deployment-local Requirement SQL registry is excluded from release manifests; any selected identity is verified internally without printing registry path/contents/hash. OFF-2 verified file/Wheel byte lists require independently obtained external manifest digest; these are not themselves signed or a complete dependency inventory.
- **Operator E2E:** Superuser-only runtime evidence is separate from normal startup. Cooperative 540s preflight (not hard LLM/ES cancellation) stages an immutable E2E Plan only after all checks succeed; re-probe/failure/drift prevents new admission, while in-flight verified jobs retain their pinned Plan. Linux private same-UID no-follow lock/opaque generation fence is same-host scope, **not** cross-host distributed authorization. Real SQL/ES/LLM/Handoff/Word require explicitly authorized separate FULL_LIVE acceptance.
- **Report Job and diagnostics:** Real Agent/LLM/ES/DOCX pipeline retains owner-scoped status/download; phase timestamps and classified duration are observed at real steps, not estimated GPU throughput. Existing same-origin `/report-jobs` UI keeps bearer only in memory. OFF-1U/V/W `/proc` process/RSS snapshots have bounded, non-exclusive or observational scope and cannot authorize bearer calls; OFF-1S strict listener identity is still required. LLM and DataAgent timing instrumentation excludes prompts/secrets, cannot identify queue-vs-compute time and never replaces live behavior.
- **OFF-1 and OFF-3 operator dispatch:** `tools/sraf_airgap_off1_hub.py` reuses canonical OFF-1 diagnostics. `run_sraf_airgap_offline.sh` accepts only explicit allowlisted modes: quick, diagnose, no-network, release-files, release-policy, release-deps, wheel-files, target-platform. Quick/default does not run live Report Jobs, SQL/ES authenticated probes or model generation. Privileged SQL/ES probes and Report Job execution require separate opt-in and identity checks; the root dispatcher rejects implicit acceptance/upgrade/restore. Evidence output uses private no-follow directories, redacted enums and limited counters.
- **OFF-2 release partial checks:** `tools/sraf_airgap_off2_manifest_check.py` hashes externally pinned listed runtime files; `tools/sraf_airgap_off2_requirements_audit.py` detects unpinned direct requirements without claiming transitive lock; `tools/sraf_airgap_off2_wheel_files.py` checks externally pinned Wheel bytes, bounded ZIP metadata and RECORD contents with strict resource caps. `tools/deployment_manifest_policy.json` enumerates required release entrypoints/tools, not proof that a complete Wheelhouse exists. Invalid, unsupported, unsafe inputs fail closed; all positive statuses remain `PASS_PARTIAL`.
- **OFF-2 local target identity:** `tools/sraf_airgap_off2_linux_target.py` under `target-platform` reads bounded, no-follow Linux distro, selected CPython SOABI/libc and ODBC18 default registration. v2 checks only vendor ELF64 header on the **same** no-follow FD. v3 candidate delegates bounded static PT_LOAD/PT_DYNAMIC/DT_NEEDED name-reference parsing to `tools/sraf_airgap_off2_elf_needed.py`; it returns only an enum and count and never loads .so, resolves native libraries or outputs names/paths. A matching ELF64/DT_NEEDED subset does **not** establish loader/pyodbc ABI/TLS/SQL compatibility, signed wheelhouse, physical airgap or live system acceptance.
- **Truth boundary:** 19 OFF-0 schema checks, synthetic Hosted OFF-1/2 and operator E2E, local `PASS_PARTIAL` observations, target ABI read-only and accurate resource evidence cannot attest SQL/ES identities, live report fidelity, signed complete artifacts, fully disconnected installation/upgrade or OFF-5 restore. Keep `full_live`, unresolved ODBC native load/dependency resolution, `wheelhouse_compatibility` and `production_release_ready` explicitly **NOT_TESTED/false** until real independent proof.

## Open Handoffs / No Inferred Acceptance
- Run the latest operator `target-platform` on the real SRAF CPython3.10 Linux host only after merged deployment, obtain one-line sanitized v3 JSON, and do not interpret static DT_NEEDED references as dynamic-library load or dependency resolution.
- Independently review full target CPython3.10 x86_64 transitive lock, actual Wheelhouse/native ODBC18/pyodbc and model assets, provenance/signatures/licensing; conduct disconnected installation, upgrade and OFF-5 restore; separately authorized SQL/ES/LLM/Agent/Handoff/Word FULL_LIVE and browser acceptance. No credentials, hidden live probes or production changes through ordinary quick/diagnostic mode.

## Recent Changes
- **2026-11-12 pending alias-group change:** ES retrieval still uses existing `agent/es/query_body.py` nested clauses and Evidence matcher. `compute_effective_terms` first coalesces LLM-explicit equivalent *core* names into exactly one semantic axis, drops noncore ambiguous aliases shared by distinct axes, then applies `expand_zh_script_variants`. Neither ES Mapping/Analyzer, date-guard logic nor Agent/Report Job contract changes. Synthetic-only CI; live `news_test` still unverified.

## Archived History
- Full pre-compaction architecture: `.codex/archive/architecture.md-20261112-103600.md`, verified source SHA `f4637f782b33c39c410eff822fd1bc6a44d6c80b`.


- Earlier #397–402 preserve default-off bounded same-hit rescue, source-only refill with both flags, canonical Event/Timeline and date fences, and count-only traces. Full constraints and prior trace contract are in the archive.

## Retained earlier retrieval and job architecture
- #397 optional source-diverse report selection only between verified Evidence and compression; preserve canonical pick_doc_id/ref_no, strong-first, default-OFF and existing report caps. Count-only evidence_usage validated once for Word/Markdown; existing opt-in trace and offline numeric comparison independent of live queries. Shared source parser budget and fairness double opt-in preserve inner/source bounded union, numeric IDs and one-item text arrays; global 2048 scanned/parsed, 1 MiB, 1024 valid selected limits, structured block and date/source-hit identity, legacy unchanged. Not exhaustive recall or token budget.
- #406 original question ContextVar captured across Tool.forward thread lifetime and reset; separate from refined terms. Trace-only explicit subject marker, direct strict text anchor and same structured Event/source-hit/block/intersecting IDs for weak borrowing; no new authority or query-level NER; legacy same-hit unchanged. No automatic subject admission.
- #413 existing SQLite v2 only, atomic idempotency/active cap/queued insert, owner-scoped queued cancel; not GPU quota or hard in-flight cancel/resume. Deep planner proposes optional axes under frozen original hard scope; same canonical ES/Date/Evidence, checkpoint and bounded generation reserve. Exact owner generation and stable per-turn retry, after persisted ordinary result, exact compile/scope and policy checks, atomic adaptive insert or verified replay. Default off; no public header trust, TLS downgrade, implicit endpoints or separate queue. Explicit typed ordinary-only isolation holds existing queued deep jobs; unexpected shared failures fail startup. Exact prior implementation details archived.

## #413 — optional private listener candidate
- Main API owns state and Worker; one explicit private Uvicorn server task shares event loop without lifespan/signal ownership. Launcher actual public port fences collision. Default disabled, expected config/bind faults isolated, stop admission/drain before shared resource shutdown. No public route/auth downgrade.

- ARC A8b candidate: `agent/es/arc_semantic_review_transport.py` separates explicitly approved semantic-review HTTPS transport from the ordinary LLM singleton. It consumes only a private A8 batch and returns count-only observation through logging. No production call site; actual authorized final Evidence binding remains a distinct gate.

- ARC deep frequency candidate: `arc_deep_frequency_transport.py` invoked by the strict adapter only after consumed canonical fence; same PIT, immutable date/entity filters, original groups, independent owner frequency policy, dual budget, updated PIT cleanup, count-only logs after policy recheck. Trusted loop binds request-shared ARC budget; production policy not installed.

- ARC deep common time fence: trusted N-round execution binds the parent RequestAdmissionBudget read-only optional-model window to its one request-shared ArcRequestBudget. The parent uses the original monotonic clock and generation-reserved retrieval cutoff; the child preserves round/request model ceilings and no refunds. Lock ordering is child→parent only, no parent callback into child. This is not owner permission, hard cancellation or a shared quota for main planner/semantic witness/generation calls.

- Deep ARC pilot: trusted internal AdaptiveJobRuntime construction can explicitly opt into the A7 planner hint bridge; startup composition and Job intent remain default-off. Actual Worker uses existing guarded planner with identical owner/branch checks and budget; only fixed advisory data is added when existing strategy shadow is active. The normal next-round gate and frozen query adapter remain the only ES admission. No public option, new env or automatic production enable.


- ARC ordinary live anchor repair candidate: routed user_msg is independent of context-enriched/refined report input; separate request-local bounded ARC diagnostic question is captured on per-Agent ES tool instances and restored/reset in worker threads. Existing legacy and A8 contexts stay unchanged. A5/A6 shadow only; first-primary builder decision summary records actual legacy threshold and post-budget builder counts separately from final report. No new network/public field.

- Deep ARC candidate expansion candidate: after real attested semantic coverage evaluation, existing trusted planner pressure pilot may choose A6 candidate expansion on a verified facet deficit even when bounded local relaxation does not apply. Zero canonical or nonzero cumulative semantic support, nonempty candidates, original flag/repeat/budget gates, exact current missing label at planner and next-round admission; actual optional OR query only. No new provider call or canonical policy change.

- A5 deep private report selection candidate runs at existing claimed Job generation boundary after terminal policy/revision and all original doc/source checks. Evaluator lock reuses exact cumulative semantic pair support; bounded signature-preserving subset only, preserves complete retrieval receipt and original report generation/publish authorization. New private runtime flag default false; no public schema or env.

- Deep A6 candidate admission: private trusted loop reserves two bounded scans in parent budget, child scope for existing low-count preparation and independent canonical replay. Complete PIT scope != exact corpus total. Exact replay of observation and candidate identities; candidate entity+facet positive required for semantic support/report, full original owner/time/checkpoint gates retained. No public config or new transport.

- Dynamic deep A6 candidate: evaluator derives immutable private facet allocation from prior attested semantic ledger, bound to exact returned ES source ordinals and existing all-pair capacity. Existing child two-scan scope carries allocation; canonical replay rederives same plan. No new external API or env; private target/source indices not logged.

- Dynamic A6 current-round candidate suppression uses prior immutable semantic support and locally staged positive baseline/candidate verdicts. Only optional candidate callbacks can be skipped; all baseline pairs checked, complete canonical replay unchanged, skipped pair never produces witness or report row. No new env/API/IO.

- A6 dynamic reallocation candidate separates bounded canonical alternative pool from paid candidate-check allowance. Prior gap sum caps actual attempts; current staged support drives balanced candidate choice. Canonical replay remains exact full pool, untested candidates no witnesses. No new public config or IO.

- Deep zero-strict takeover candidate extends prior-attested dynamic facet plan only with existing entity semantic support. Builder marks actual zero replacement in private canonical observation, requires all selected rows to be verified A6 pairs without fallback and exact independent replay. Request-local next-round baseline recovery if no semantic approval, only via existing planner/budget. No new public configuration or transport.

- Initial zero-strict A6 candidate uses pristine evaluator round-zero deficits, all aspect axes mapped and at least two candidate source identities plus all mapped facets in bounded pool. Plan is zero-only; first-round nonzero uses existing low-count pilot. Exact replay derives same initial plan; semantic support starts empty, no fabricated prior witness. Original report readiness unchanged.

- A9 offline selection/annotation and resource comparison: explicit operator facet floors/labels, existing report citation projection (not exact prompt bytes), explicit local Chat manifests, sealed count-only sidecars and per-arm ordering. Keep partial observations separate from full-resource acceptance; no synthesized metric or live capture. Frozen builder/refill baseline and candidate subprocesses use bounded timeout, parity checks, private IPC and aggregate-only CLI; startup/validation/IPC time is not live retrieval or full report cost. No session-store access, env/service changes or deep authority.

- Ordinary A6 same-round selection core (private, not wired to live report): reuse canonical low-volume pilot on the complete exhausted primary parser slice; append at most two candidates only within already retained source ordinals, require independent trusted batch entity AND intended facet approval. Preserve original baseline on absent/invalid scope, no positive verdict, authorization denial/revocation, timeout, budget exhaustion or callback failure. Shared budget reserves one optional model call. No new endpoint, env or production authority.

- Ordinary A6 private final-refill binding: reuse existing PrimaryReviewReceipt / FinalReviewInput, validate single exhausted concrete-index page and original response/raw object identity, replay bounded default canonical parser and strict selection, compare exact existing serialized rows and retained source order, reserve replay slice and recheck bounded private mutation fingerprint/feature scope before and after callback. Shared builder serializer retains existing output contract; private adapter returns original list on mismatch, otherwise append only approved same-source rows. No production caller or authority.

- Ordinary A6 private HTTPS adapter composes final receipt binding and same-round append-only core with the shared bounded A8 HTTP envelope reader but a separate dual-boolean entity/facet prompt and response parser. Exact task-specific live owner/source/endpoint/model/CA callback, same endpoint and batch identity, one call reserved by selection core, no retries. A8 remains aggregate-only. No public call site, env or production authority.

- Ordinary A6 private runtime composition: explicit Python-only `_arc_a6_policy` and generation-reserved cutoff through ask_with_report/run_data_agent, existing per-tool `_ReviewExecution` lifetime bridge. Exact task and question, no reuse of A8 grant; explicit A6 selection suppresses competing A2/A7/A8 model observations and optional baseline scan reservations to preserve two bounded replay scans. Actual date-refill observer applies bound HTTPS adapter and returns only approved append-only suffix with private source/block ordinals stripped; recomputes synonym count without changing original retained hits or refill metadata. No public option or installed authenticated owner policy.

- A9 resource and independent evaluation: collector v2 separates actual A6/A8 bounded HTTPS attempts and decoded provider counts from reservations; do not mix schema versions or infer full totals. Private human annotation packet uses minimized report citation projection, source group ordinals and deterministic independent order (not guaranteed double blinding); no arm/rank/resource/raw source identifiers, exact original digest and complete labels required, private output and aggregate stdout only. Chat packet binds explicitly named files and exact manifest/annotation, no capture. Frozen report pair reuses actual report selection/compression/rules-only packing/citation audit/synthesis, private exact per-arm report grants and deadlines, no nround/optional review/aggregate stats or default provider. Dual-verdict arm requires exact strict replay, same index/source IDs, bounded shared call budget and exact batch grant; valid negative may yield identical arms, denied/revoked/invalid/incomplete yields no pair. Zero-strict private frozen review requires exact canonical fixture/packet digest, all mapped facets, at least two source UUIDs, one-per-facet then round robin cap eight, independent entity AND facet verdict, separate post-verdict coverage gate, one reserved offline task call and pre/post/final grant. Only coverage-sufficient approved weak adaptive_two_axis rows; valid insufficient empty, invalid None. Isolated zero baseline runs actual legacy Builder/Refill with digest-bound private result and separate worker wall time. No runtime takeover, provider, public route, automatic publication or real quality/cost acceptance.


## Zero-strict A/B report synthesis

- `arc_a9_zero_strict_report_pair` composes the existing isolated legacy zero-strict Builder/Refill replay, frozen ordinary dual-verdict semantic executor, and the established report selection/synthesis/citation audit path. The report pair is private and callback-authorized; it has no retrieval, provider default, CLI, public endpoint, or production activation.
- A complete negative coverage verdict is preserved as the candidate arm's standard no-evidence abstention, with zero candidate report-model calls. Invalid, incomplete, denied, revoked, or changed-config experiments return no pair. Baseline and candidate report grants remain separate from the semantic grant.

- Deep controlled evaluation: private single-use coordinator-bound aggregate journal capture, exact fresh paired inventory, distinct arm coordinator/evaluator/budget/planner, deterministic alternating order, independent grants and one deadline, fail-stop no retries/resume. Isolated real ES benchmark uses deterministic synthetic documents, independent relevance oracle, write-blocked fixture index, same PIT/compiler/builder and actual N-round engine with scripted history-aware planner, per-arm observed strategy/terminal/recall/resource reconciliation. No provider defaults, committed generated artifacts, production route, shared snapshot proof, real model quality or inference that every flag triggers.

- Integration-first target architecture: [完整智慧檢索架構與整合路線](../docs/operations/sraf_intelligent_retrieval_architecture.md). Preserve original ordinary full keyword/report pipeline and independent hard scope; reuse preparation and reporting capabilities for controlled adaptive modes rather than diverging from original workflow. Existing deep grammar and incomplete runtime flag wiring are integration gaps, not final architecture.

- Shared lexical preparation: existing query_terms extraction/grouped synonyms via explicit trusted callback, same manual families/equivalent-axis/script handling; ordinary no-argument path unchanged. Private opt-in 0–2 pre-round calls consume existing planner allowance, nonrefundable capped timeout, no fabricated round. Guarded immutable lexical proposal binds exact QueryConstraints and prompt before/after each IO and final return; response/term caps, no partial adoption/locked-scope change or fallback provider. Trusted sequential caller owns actual owner/egress transport and budget; Worker adoption separate, default off.

- Owner-directed cooperative adaptive retrieval (§6 of docs/operations/sraf_intelligent_retrieval_architecture.md): immutable original task scope and immutable historical snapshots, not permanently fixed AI vocabulary. Current planner forbids core replacement, ES compiler retains original_core_terms, Evidence grant/replay use initial groups/effective terms. Integrate versioned admitted strategy across existing planner/compiler/PIT/coordinator/builder and semantic validation, preserve hard authorization and prior evidence. Baseline executable regression candidate only; no activation.

- Private Worker cooperative lexical candidate: pass existing `_cooperative_lexical_enabled` from trusted AdaptiveJobRuntime to the existing planner, default false and incompatible with candidate expansion/pressure until composition is validated. Existing persisted intent and owner/branch/lease gates remain intact. No production composition, public flag or new authority; actual Worker/PIT/Evidence/Word regression requires exact-head CI. Initial original query preparation adoption and independently authorized model transport remain open.

- Initial preparation adoption candidate: private coordinator accepts the exact PreparedQueryTerms for the same immutable scope and same pre-round request budget, only with cooperative planner enabled, validates complete bounded core/synonym/group inputs, then binds first-round compiler and Evidence to one snapshot. Historical ledger search_terms remain core-only (existing eight-core cap), full effective terms and groups retained in executed lexical history; replacement clears the initial preparation reference. Explicitly no silent truncation, no persisted intent change, Worker model transport, scope or deployment. Controlled actual-loop tests pending hosted review/CI.

- #688–704 verified integration: preparation, batch/reuse/recovery/capacity, strategy decisions, A4/A6, unified stage/dispatch receipts. #705 actual default B/C Worker/Word verified; candidate four-source benchmark-only stress profile, see §§7.15–7.16. No production activation. Prior full architecture archived at .codex/archive/architecture.md-20261206-ranked-receipt.md.

- #730–733 deliver owner-bound progress and paired initial Word discovery. Initial availability verifies archived JSON without polling BLOBs; independent initial and completed deep downloads use the existing auth/account/job fences. Historical candidate details are archived.


## Current integrated delivery and outstanding limits
- ARC #648–670 semantic marginal gains, bounded stagnation rescue/reconsideration, per-facet strategy, conditional omission and paired resource observation merged; #671–729 integrated guarded original lexical preparation, actual isolated ES/Worker/Word controlled A/B/C, batch recovery/reuse/differential masks, A4/A6 selection and count-only receipts. See `docs/operations/sraf_intelligent_retrieval_architecture.md` §§6–7 for exact receipts and current compatibility. Controlled natural, sparse, two-aspect and signed-bearer ASGI tests are not actual model quality, private network/TLS or production. Cooperative lexical remains incompatible with pressure/candidate expansion unless separately validated. Keep independent planner/report/source egress grants, verified tokenizer/model context, source provenance, actual model and operational acceptance open. No actual provider enablement.
- Ordinary #729 private default and user Word delivery observed; listener diagnostic still unreliable, date projection/statistics remain open. #730–733 true status, paired owner reference, bounded initial archive/download and selected-job paired GUI merged. #734–754 first-round handoff/reuse, necessity shadow and paired controlled benefit/cost code merged; actual retention, gain/cost, grants, full paired E2E and ordinary-only history still open. See `docs/operations/sraf_report_job_progress.md` and current architecture for precise defaults.
- #755–761 queue priority/aging and process-local/pinned GLM lease interop code accepted; HOLD production shared provider authority pending GLM #506 strict shared priority, legacy migration, uncertain terminal quarantine/reconciliation and topology; no substitute local TTL arbiter. Real provider fairness, post-wait grants and integration open.
- #762–767 truthful phase/status/unknown ETA, offline cohort estimator/completeness, ordinary/deep private monotonic captures, exact mode/model/workload/load identity merged. No default capture, collector, runtime ETA, independent attestation or live calibration. #768 candidate offline frozen schema workload/load classifier; still needs latest exact-head review. No numeric ETA until authorized complete cohort and exact comparable current profile. Retain clock consistency, real workload/load observations, persistence, interruption/censoring, live holdout, OpenWebUI active progress/version switching and full E2E.
- A2c #766 merged prompt-only region-aware language selection, unchanged call count/JSON; user observed possible Arabic terms without raw log, defers actual multilingual analyzer, foreign-script/OpenCC, recall/precision, source identity and cost tests until machine available. Do not tune further without live evidence.

## Archived History (2026-12-13)
- `.codex/archive/memory.md-20261213-bucket-review-compaction.md` — exact pre-compaction content and blob `fa5d9448f05b3a2272c28c7b02978f0b93806199`.
- `.codex/archive/backlog.md-20261213-bucket-review-compaction.md` — exact pre-compaction content and blob `7d574aaceaa944d70c1ff7b0c7cac3b2357c54a7`.
- `.codex/archive/architecture.md-20261213-bucket-review-compaction.md` — exact pre-compaction content and blob `b173070fcd9139c4bc7e88a7589a3bbcaf45659d`.
- `.codex/archive/decisions.md-20261213-bucket-review-compaction.md` — exact pre-compaction content and blob `d124f8736bee2923d1387e80ddca98a055ef0d7b`.
Archive commit `21d3b4734c5c2c430fa909c9f5fc6a09b285c5a7` retains the prior exact source, constraints and receipts.

- Core priority resumed; ETA/GLM interop parked. Paired-report selected-job retention detail reuses exact owner-bound read, no new queue/schema or service dependency.

- Ordinary-only archive candidate: explicit private server pilot, no fake job; shared paired/standalone initial byte cap in existing SQLite transaction, separate immutable turn identity. No public API/activation.

- Standalone initial history uses owner-bound metadata-only pages and independently verified exact snapshot Word, no new queue or table.

- #768–773 verified merged exact cohort, immutable terminal outcomes, attested checkpoints/censoring and explicit private Worker progress. External provenance/custody required; no automatic closure, provider liveness inference or runtime ETA. Park ETA/GLM; details in exact archive. 
- Candidate existing report manager history selector: Report Job/paired vs independent ordinary archive, explicit owner-scoped separate 20-row pages, status filter only for Jobs, no cross-list merge or title extraction. Strict standalone ID/metadata validation, selected exact Word via existing shared download controller with auth/token/history generation fence; switching view/account clears rows and aborts archive download. No new API/schema/model/ES calls or activation. Old backend fails standalone view safely; no proof that metadata is valid report content. Node and existing HTTP regressions pending. Retention pilot remains off; actual startup/config, titles, unified cross-mode search/order/dedup, browser and private E2E open.

- Optional initial title projection insert-only with exact snapshot digest, no prompt or BLOB list reads; fallback filename/ID, no new runtime activation.

- Metadata-only history search uses literal parameterized SQL before pagination and existing title validation; no corpus index or provider call.

- Private ordinary facet label producer candidate: one immutable request with exact baseline digest, separate source authorization scope, bounded text-only prompt and strict ordered JSON label matrix. Recheck authorization, exact input and shared time fence before/after; nonrefundable existing ARC call reservation. No transport or production caller; no second A6 call in the same round. Actual model adapter and composed gain evaluation separate.

- Private joint ordinary facet candidate reuses A6 bounded allocator through explicit speculative probe axes distinct from attested gaps. Exact baseline and candidate projection bound to one request, complete matrix, append-only positive assigned-facet support for confirmed baseline gaps, novel normalized text, existing date/source and ARC limits. No default caller, new transport, scope expansion or extra model slot.

- Joint ordinary facet gain candidate shares baseline support accounting with deficit evaluator. Optional private empty list obtains immutable count-only receipt only after complete final authorization and unchanged binding; assigned-facet accepted rows only. Explicit valid zero vs absent; local callback elapsed/UTF-8 bytes and existing reservation, not actual provider time/tokens. Existing selection/default behavior and budgets retained.

- Private ordinary gain advisory candidate consumes validated count-only joint receipt including ordered local axes and floors. Existing parent RequestAdmissionBudget checks availability and generation time reserve; no new budget class or reservation. Positive remaining-gap progress prioritizes those axes; zero/other gaps suggest changing approach, unknown separate. Advisory not a causal benefit or corpus verdict; trusted exact request/round adoption still required.

- Private bound ordinary gain coordinator: same-invocation joint producer and local receipt, ordered exact frozen input, parent/ARC identity and current round, one nonrefundable observation attempt per parent round, final authorization and clock/round/strategy/report checks. No new model slot, planner/ES execution, public route, stop authority or production adoption. Trusted parent/child ownership and canonical source selection remain caller obligations; advice can become stale. Synthetic regression submitted; Hosted CI and formal review pending.

## Archived History (2026-12-14 PR #797)
- Exact full prior architecture: `.codex/archive/architecture.md-20261214-pr797-pre-compaction.md`, archive commit `ecd0cc3bf297307b47ee6922afdc685b92ef60ca`, original and archived blob `f8c0fdc31bd9020cd5150ee76f6a311ddd72afa2`. Exact decoded content and blob verified at pinned refs before active rewrite. Earlier archive links, unresolved authority/deployment/quality gates and current interfaces retained. Candidate correction: recheck both existing ARC and parent admission margins immediately before model callback; completion uses the weaker positive-time fence. No new quota, transport or live activation.

- #797–#802 ordinary PIT private chain: bounded single-use owner/current-round/lexical and raw digest attestation -> independent canonical parser/builder replay (unknown corpus total) -> joint retained-source review with exact separate model egress/time/budget grant -> count-only local advice -> independently missing mapped aspects -> existing coordinator-owned planning and frozen PIT. No new quota, transport/default activation, local Evidence/ledger promotion or stop override; no deep/cooperative hint mixing. Actual real grants and quality/cost remain open.

- #803 disposable real ES ordinary PIT paired benchmark merged; independent truth and controlled callbacks, unchanged corpus, no actual provider. New candidate keeps this entire chain but short-circuits the optional joint review on current canonical grant sufficient per target (distinct evidence and distinct sources); no new component/phase or ledger mutation. Owner/raw integrity/remaining-time rechecks, canonical replay and actual commit unchanged. Current-round-only proof intentionally ignores prior support, so may conservatively still review in some cases. No API or default change.


- #813 Product Web reviewed SQL Profile approval uses a separate explicit panel and existing control store, not a new queue or identity authority. Actual canonical JSON/digest read and version/profile locked write are separate; no SQL upstream or schedule action.

- #813 separate Profile enablement candidate uses existing superuser identity and control SQL store; version/Profile lock order as approval, actual mapping/digest and approved active disabled state validated under transaction, Profile metadata update only. No source, import, scheduler or worker mutation.

- #813 first source enablement uses existing control store and registry, Product guard then source/Profile/Set lock checks; review rolls back read transaction, enable recomputes review and changes only source flag. No actual upstream connection or schedule write; registry content/TLS/permissions not attested.

- #813 schedule management inventory reuses low-level scheduler store and authenticated routes; exact version GET delegates existing canonical config validation, explicit bounded list/run pages and separate version reads. Product and low-level reads remain distinct; no new engine, mutation or authority.

- #813 SQL schedule draft reuses existing schedule create transaction/audit, adds source ownership and exact Set/snapshot admission for the distinct Web path. No Phase 1B data writes; no active version/next run. Legacy creation unchanged.

- #813 reviewed recurrence draft path adds locked disabled/Set/active/latest CAS to existing guarded version creation. No new recurrence engine or scheduler execution.

- #813 reviewed schedule approval extends existing locked approval helper with disabled/no-due/active and exact draft digest CAS; existing canonical validator and audit unchanged.

- #813 reviewed schedule enable reuses canonical config, source/Set fence, Profile document validator and next_occurrence/audit; digest binds persisted reviewed metadata, not private registry contents or permanent snapshot.

- #813 maintenance uses locked schedule identity/Set/name/active state and existing Product fence/audit. Disable clears future due only, not batches; rename disabled/no-due only.

- #813 monitor uses existing batch identity and paged item store, explicit safe projections and no unbounded items on summary; no runtime mutation or file authority.

- #813 recovery guidance is an advisory projection of stored batch/item state only; existing fenced reconciler retains authority for unfinished work; terminal states not reopened.

- #813 observed SQL batch verifier reuses existing schedule/import/snapshot and operator artifact routes; validates exact expected identities and three actual DOCX bytes, no new server authority or queue.

- #813 reviewed SQL enable adds local API configuration fence using the existing worker flag parser; not a cross-process worker attestation or durable per-schedule refresh fence.

- #813 strict demo reader preflight uses the existing private registry and canonical adapter; separate scoped metadata read with fixed SQL, no control DB, no change to normal acquisition.

- #813 actual continuous worker startup mode writes a private local identity-bound marker after construction; reviewed enable observes existing same-host managed worker identity plus marker, no new lease or cross-host attestation.

- #813 baseline CLI reuses exact reviewed enable GET, bounded run list, snapshot/import reads and pinned workbook IDs; no new authority or control mutation.

- #813 optional baseline-bound verifier reuses existing read-only paths; exact unchanged demo evidence and stopped single-batch observation around artifact GET, no queue mutation.

- #852 Web session transport is shared by Editor, Report Jobs and Requirement Product. Editor is the account entry and links back to fixed destinations after identity verification. The Requirement inventory projects deployment-local exact source and snapshot attestations at the authenticated read boundary.

- #853 Handoff joins the batch's ScheduleVersion and item's RequirementVersion, freezes the prefixed prompt plus canonical config digest in manifest v2, and validates persisted bytes on replay. The runtime gates keep v2 drafts out of mixed Worker fleets.

- #856 connects the saved SQL Set and snapshot to a single reviewed schedule workflow. Reviewed version draft and approval can validate the snapshot with the existing source/Set locks. Enablement uses the existing independent review digest.
- #856 archive-first: full pre-edit text at `.codex/archive/architecture.md-20261218-015600.md` (verified against main baseline).

## #858 SQL Demo v2 and recurring deadline safety

- #858 retains one Schedule/Handoff chain. Scheduled selection requires finite source expiry in the immutable refreshed snapshot at the occurrence timestamp; prepare uses locked SQL UTC and the gateway fences every POST attempt. Frozen in-flight work and original submissions retain identity. NULL one-time request behavior stays compatible. See docs/operations/requirement-deadline-acceptance.md.

Exact pre-update active file: `.codex/archive/architecture.md-20261218-075246.md`.

- #860 Schedule and History share one paged inventory. Product task reads alone omit independent SQL schedules. Use persisted version time zones and historical requirement versions. Reviewed maintenance verifies the GET after POST. Keep the LAN connection policy, refresh and deployment fences unchanged.

## #864 optional Requirement runtime

- Core startup uses JSON, SQLite, files and the existing ES/LLM path. Requirement control SQL and supervised scheduling are opt-in. Handoff and Schedule open dispatch after both initialize under the same launcher. External table/View reads use a dedicated SELECT-only login.

## #862/#863 and #860 schedule experience

- The server-selected LAN script setting controls shared sign-in presentation. Schedule Word resolves the exact batch item and Handoff-owned job, then verifies local bytes against the receipt. Existing private/deep ownership and scheduling authority remain separate. Pre-edit main bytes verified in `.codex/archive/architecture.md-20261226-180347.md`.

## #849 Report writing

- Append writing options after Evidence selection and review. Account defaults use private JSON; ordinary queued Jobs snapshot effective options in existing SQLite. Deep and scheduled reports use the shared default prompt and retain their own execution fences.

- #869: use the parameter contract.
