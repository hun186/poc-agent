# System Architecture — SRAF (compacted 2026-11-12)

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
- Re-verify PR #362 updated exact HEAD with Hosted Python3.10/3.11 OFF-0/1/2/operator jobs and completed clean formal Codex review; reply/resolve the architecture compaction finding only after exact archive SHA verification, and conditionally merge if fully gated.
- Run the latest operator `target-platform` on the real SRAF CPython3.10 Linux host only after merged deployment, obtain one-line sanitized v3 JSON, and do not interpret static DT_NEEDED references as dynamic-library load or dependency resolution.
- Independently review full target CPython3.10 x86_64 transitive lock, actual Wheelhouse/native ODBC18/pyodbc and model assets, provenance/signatures/licensing; conduct disconnected installation, upgrade and OFF-5 restore; separately authorized SQL/ES/LLM/Agent/Handoff/Word FULL_LIVE and browser acceptance. No credentials, hidden live probes or production changes through ordinary quick/diagnostic mode.

## Recent Changes
- **2026-11-12 pending alias-group change:** ES retrieval still uses existing `agent/es/query_body.py` nested clauses and Evidence matcher. `compute_effective_terms` first coalesces LLM-explicit equivalent *core* names into exactly one semantic axis, drops noncore ambiguous aliases shared by distinct axes, then applies `expand_zh_script_variants`. Neither ES Mapping/Analyzer, date-guard logic nor Agent/Report Job contract changes. Synthetic-only CI; live `news_test` still unverified.

## Archived History
- Full pre-compaction architecture: `.codex/archive/architecture.md-20261112-103600.md`, verified source SHA `f4637f782b33c39c410eff822fd1bc6a44d6c80b`.


- **2026-11-12 unmerged #397 P1-b:** `agent/es/evidence_core/rescue.py` is an isolated opt-in deterministic candidate stage invoked by `builder.py` immediately after nonzero strict Evidence. It does not fetch ES source, call LLM, change `date_refill`, or alter public API shape. A strong Evidence-text strict citation anchors its original source-hit ordinal; rescue may add at most two marked-weak same-hit date-validated citations. Hard per-call doc/citation/text/pool caps and default-off environment gate preserve the production baseline.

- **2026-11-12 unmerged P1-c source refill:** `agent/es/evidence_core/source_refill.py` is a separate default-OFF builder stage after initial strict and before existing #404 weak refill. Both environment flags `SRAF_EVIDENCE_RESCUE=1` and `SRAF_EVIDENCE_SOURCE_REFILL=1` are needed. It projects capped source snippets from existing ES response for *strict-anchored source-hit ordinals only*, calls existing `parse_es_hits` on a minimal source-only projection for block-local Event/Timeline correlation, and re-applies `build_evidence_snippet` date checks. Only selected source citations are added to hit citations and Evidence, never cross-index or UUID-only. No ES/LLM requests, API changes, global budget or live acceptance.

- **2026-11-12 #401 integrated retrieval trace candidate:** `agent/es/evidence_core/trace.py` holds a per-builder, opt-in `EvidenceTrace` with random internal trace_id, numeric hit/citation ordinals, finite records and fixed reason-code / stage-count keys. `parser.py` observes source-vs-inner candidate counts and parser caps; `snippet.py` optionally returns fixed date rejection reasons without changing return data; `builder.py` spans strict/relaxed/fallback and after #404/#405 adds stage counts for selected parsed weak and source-only strict/weak Evidence. The trace is not correlated across `date_refill` builder passes or Report Job LLM input and must not contain original article text or IDs. The #404/#405 opt-in flags and Event-link validation stay independent.

- **2026-11-12 #402 report trace candidate on merged #401 main:** `agent/utils/report_evidence_trace.py` is a fixed-schema count-only logger invoked by `agent/report_agent.py` exactly before report-model call (plus fail-closed incomplete/empty skip branch), recording real memory counts at inbound, strong/weak pick, compression, field-packed Evidence, prompt characters, and existing note/title truncations; no raw Evidence, UUID, dates, prompt or model response. It removes unconditional raw per-Evidence stdout printing. `SRAF_EVIDENCE_TRACE=1` separately affects the retrieval builder and report-stage trace; random IDs are not request-correlated, no new public route, storage, ES/LLM call, queue or token count.


## 2026-11-15 #397 P1-d — source-diverse report Evidence candidate (NOT MERGED)
- Optional report-only selection stage between date/topic-verified Data Agent Evidence and `compress_evidence`: source-diverse, strong-first bounded by existing `REPORT_MAX_EVIDENCE_SNIPS`; default OFF. Reuses canonical `pick_doc_id`; does not change ES, Event/Timeline verification, source ingest, Report Job ownership or API contracts. Existing compression/citation numbering remains authoritative.


## 2026-11-15 #397 P1-e — offline source-coverage comparison candidate (NOT MERGED)
- Ancillary operator-only `tools/sraf_evidence_trace_compare.py` consumes two saved count-only log records with stdlib and emits only numeric deltas; independent of FastAPI, ES, LLM, SQL, Schedule/Handoff, runtime Report Jobs and DOCX. No persistent output or network activity.


## 2026-11-15 #397 — Report Evidence count-only Word/OpenWebUI visibility (CANDIDATE, NOT MERGED)
- Report Agent creates a numeric-only `evidence_usage` after actual field-selection/LLM-input boundary; the presenter validates fixed schema/mode/integer bounds before shared labels feed both `markdown_presenter._render_data_agent` and `docx.data_agent_section.add_data_agent_section`. Source identifiers/notes/prompts stay out; no new external search/LLM call. Raw log `SRAF_EVIDENCE_TRACE=1` remains separately opt-in.


## 2026-11-15 #397 — Experimental request-shared structured Evidence candidate budget (CANDIDATE)
- Evidence builder sets a shared parser budget only with explicit opt-in; parser may favor bounded `_source` for structured Event documents while preserving original within-block Event/Timeline identity, ES-hit ordinal and strict postfilter. Unstructured sources and default-off retain old inner_hits-first/20-per-doc semantics. Fixed whole-builder counts/scanned rows/text chars cap availability; no API or storage change.


## 2026-11-15 — #397 P1-d / postfilter Evidence fairness (CANDIDATE, NOT MERGED)
- Created separate double opt-in `SRAF_EVIDENCE_SHARED_SOURCE_BUDGET=1` AND `SRAF_EVIDENCE_VALID_FAIR_BUDGET=1`, leaving main/#411 shared-source mode and default OFF untouched. Pre-source parser quotas water-filled by original ES hit ordinal within 2048 scanned/parsed citations and 1MiB shared source text; a deterministic strong-first round robin limits only date/topic-validated Evidence to 1024. Fixed count-only trace records eligible/selected/not_selected. No ES re-query/LLM/SQL/auth changes. 
- Synthetic 500+12 structured records, 980 wrong-date then 120 valid, invalid topic, later valid doc rescue, same UUID across indices, long text budget, and trace privacy tests. Hosted Python3.10/3.11 exact-head CI, formal Codex Review and real private ES/LLM/DOCX/performance acceptance are PENDING. Candidate quotas can still scan a bounded prefix and cannot prove exhaustive recall, perfect fairness or token budgets.

## 2026-11-15 #413 B0 — independent multi-round strategy boundary (CANDIDATE)
- Initial Data Agent/keyword extraction and original ES/Evidence/date pipeline are unchanged. New `agent/adaptive_retrieval/{contracts,planner}.py` is a callable, unconnected second-stage strategy planner with distinct Chinese prompt and strict, fail-closed model-output schema.
- Request-wide summaries and immutable, trusted-input original date/analysis-date/index/field/entity/keyword constraints are required before making decisions. The planner cannot execute ES, write Report Jobs, alter server-owned constraints or repair parsed dates by itself. Future adapter must preserve only SHOULD optional semantic terms, canonical date/topic checks and cross-round evidence dedup/monotonic checkpoints.

## 2026-11-15 #413 asynchronous Report Job prerequisite (candidate; NOT MERGED)
- Extend existing SQLite v2 ReportJobStore only; do not create a second queue. Store.create optionally performs one BEGIN IMMEDIATE idempotency/replay + queued/running admission-count + insert. HTTP Report Job submission uses REPORT_JOBS_MAX_ACTIVE (0 = historical unlimited). Worker remains single local daemon; admission is not a distributed GPU quota.
- A new CAS queued→cancelled transition permits immediate queued-job cancellation by its verified owner/admin through existing RBAC. No in-flight cancellation, no cross-restart resume and no adaptive agent execution yet.


## 2026-11-15 #406 candidate: Event-scoped weak rescue origin guard
- Existing opt-in `agent/es/evidence_core/rescue.py` now consults `event_anchor.same_event_as_strict_anchor` after independent linked Event/Timeline date validation. `snippet.py` propagates internal Citation.block_index to EvidenceSnippet.block_index (never serialized in builder public JSON); structured multi-Event weak borrowing requires same source_hit_ordinal, same block_index and intersecting bounded Event IDs, whereas truly legacy nonstructured same-hit rescue remains unchanged. This is a *rescue gate*, not a query-level subject classifier, trusted original-question anchor or live N-round function.


## 2026-11-15 #406 per-request original report question propagation candidate
- ReportAgent already gives DataAgent `question_raw`. DataAgent's `run_data_agent` establishes a bounded ContextVar before creating each fresh CodeAgent/ES tool instance. `bind_requirement_acceptance` now captures that value alongside (not replacing) the existing E2E acceptance scope; decorated Tool.forward restores the question within each worker-thread call, resetting after every call. No service/global state or ES tool-generated arguments are trusted as the original. This is private transport plumbing for future subject shadow, **not** a new permission or a report selection rule.


## 2026-11-15 #406 original subject shadow integration (candidate)
- The existing ReportAgent → DataAgent `question_raw` source is carried to new per-request ES tool instances via #427 scoped worker execution. `ESSearchNews.forward` now passes `get_original_report_question()` through an internal optional `original_question` parameter to canonical `build_hits_and_evidence`. Only under existing Evidence Trace, builder parses the conservative #426 explicit subject marker (not LLM keywords) and injects a value object into `topic_shadow.observe_topic_shadow`. Counts record direct literal subject presence vs not present among date-qualified rejected two-group slices, with no raw content output, no ES/LLM extra call, and no change in report admission. Real multi-Event document-context borrowing remains later work, not implicitly authorized by metadata.


## 2026-11-15 #406 trace-only Event-local subject borrowing (candidate)
- `agent/es/evidence_core/topic_shadow.py` now divides rejected two-group, nonliteral subject passages into (a) same structured Event/block as an already date-validated strict TEXT-only, original-question-subject Evidence source, and (b) no such provable context. Uses the existing `event_anchor.same_event_as_strict_anchor` to preserve ES-hit and per-block Event identity; legacy same-document context intentionally cannot qualify as *same Event*. Per-hit and global anchor caps bound worst-case comparisons. The entire stage is still within `SRAF_EVIDENCE_TRACE=1` and remains outside report Evidence admission and output API.


## 2026-11-24 #413 — deep startup configuration boundary (candidate)
- Server-owned `load_deep_startup_config` parses an explicit environment snapshot into immutable DeepGrantConfig and LocalDeepModels only. Absent/0 flag leaves the existing worker unchanged; no implicit model/index or provider calls. Next composition must validate the real ES transport and construct the live DeepScopePolicy from validated grant data and bind the exact policy/model callbacks to the existing worker before exposing deep admission. This candidate does not mount anything in lifespan.


## 2026-11-25 #413 — chat retry boundary candidate
- Internal sraf_chat_deep_turn shares explicit admission's exact Worker/store/policy resolution; authenticated account generation plus one validated client turn token derives a reserved key. A retry may look up the original accepted Job without re-running deep work, after rechecking current grant, original question, request hash and checkpoint. New admission and public chat response not wired by this candidate.


## 2026-11-25 #413 — candidate real Chat dispatch integration
- Startup freezes explicit auto opt-in and trusted browser base. Non-meta authenticated Markdown Chat gets private identity before ordinary execution, enables request-local ES receipt only for eligible turns, then after ordinary response, snapshot/session persistence and trace, exact compile + receipt/owner/policy comparison → existing atomic adaptive Job insert or verified replay → append status link. No provider calls or separate queue in dispatch. Default off; no actual OpenWebUI deployment tested.


## 2026-11-25 #413 — portable deep runtime / ordinary-only isolation candidate
- Deployment topology is operator-owned config, not a hardcoded endpoint or an implicit trust policy. Dedicated deep ES URL override preserves ordinary and ingestion settings; actual TLS identity always required. Explicit ordinary-only startup isolation disables deep policy/auto dispatch on typed configuration/setup failure and holds queued deep jobs in the existing SQLite queue. Unexpected runtime/shared infrastructure faults still fail startup. A stable server-side identity handoff is future work; no raw user headers or automatic transport downgrade.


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

- A9 private offline facet-selection CLI shares existing selection rank/ordinal contract; additional complete local facet labels and operator floors, aggregate-only results. No runtime integration or external API changes.

- A9 offline annotation uses selected citation identity from the existing report result (not exact prompt bytes). Saved authorized Chat JSON manifest adapter reads only explicit local filenames, extracts inner content and reuses existing projection/acceptance; no service call, session-store access, runtime or API change.

- A9 ordinary resource observation comparison consumes the existing sealed count-only collector record offline, pairs by operator-supplied annotation case order, reuses paired resource arithmetic under explicit adapter metric names. Full-resource acceptance receives the original annotation unchanged; partial observations never fill its metrics. No service, logging or runtime changes.

- A9 paired Chat observation bundle prepares the existing private annotation + sealed ordinary sidecar schema from explicit per-arm local filenames; reuses Chat projection, annotation preparation and ordinary observation validation, preserving separate full-resource metrics and null labels. No live execution or automatic capture.

- A9 isolated offline A6 replay reuses the existing extracted builder/refill arm and parity verifier; launches fixed baseline/candidate subprocesses from one frozen case, bounded per-arm timeout, private IPC, count-only public CLI. Startup/validation/IPC timing is distinct from live/full report resources; no service/env mutation or deep pilot authority.

- Ordinary A6 same-round selection core (private, not wired to live report): reuse canonical low-volume pilot on the complete exhausted primary parser slice; append at most two candidates only within already retained source ordinals, require independent trusted batch entity AND intended facet approval. Preserve original baseline on absent/invalid scope, no positive verdict, authorization denial/revocation, timeout, budget exhaustion or callback failure. Shared budget reserves one optional model call. No new endpoint, env or production authority.

- Ordinary A6 private final-refill binding: reuse existing PrimaryReviewReceipt / FinalReviewInput, validate single exhausted concrete-index page and original response/raw object identity, replay bounded default canonical parser and strict selection, compare exact existing serialized rows and retained source order, reserve replay slice and recheck bounded private mutation fingerprint/feature scope before and after callback. Shared builder serializer retains existing output contract; private adapter returns original list on mismatch, otherwise append only approved same-source rows. No production caller or authority.

- Ordinary A6 private HTTPS adapter composes final receipt binding and same-round append-only core with the shared bounded A8 HTTP envelope reader but a separate dual-boolean entity/facet prompt and response parser. Exact task-specific live owner/source/endpoint/model/CA callback, same endpoint and batch identity, one call reserved by selection core, no retries. A8 remains aggregate-only. No public call site, env or production authority.
