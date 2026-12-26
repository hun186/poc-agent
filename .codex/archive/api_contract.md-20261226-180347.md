# API Contract

## Current Summary

- FastAPI routes live in `sra_api/routers/`; `api/` is a compatibility namespace. Public/report surfaces include `GET /healthz`, `GET /v1/models`, `POST /v1/chat/completions`, document retrieval, synchronous Word export, and owner-scoped `POST /v1/report/jobs`, `GET /v1/report/jobs/{job_id}`, `GET /v1/report/jobs/{job_id}/word`. Published artifacts require path confinement, valid DOCX and digest/provenance.
- Authenticated Requirement Import/Schedule APIs expose immutable source Set/Version/Snapshot authority, profiles, Run/Batch Item histories and authorized Handoff-published artifacts. Product schema-v4 operations use superuser-only provision/activation, canonical principal+operation+route/target+payload digest `Idempotency-Key` and CAS revision/ownership fences. Do not assert old P2.1 PR #288 endpoints or later UI are merged without latest GitHub verification.
- The superuser `GET /v1/operator-e2e/runtime-evidence?verification=release|functional` returns existing schema `requirement_e2e_runtime_evidence_v1` with deployment provenance, Worker identities, output-root fingerprint and local E2E capability evidence. Operator-only plan checks are deferred from API startup; normal production jobs are unaffected.
- `GET /v1/operator-e2e/runtime-evidence/status` is superuser-only, schema `sraf_operator_preflight_status_v1`. Fields: `state`, `generation`, `elapsed_seconds`, `scope`. Process-local states include `NOT_STARTED`, `RUNNING`, `RUNNING_OVERDUE`, `COMPLETED`, `FAILED`, `TIMEOUT`. On Linux another process holding the same-host lock may appear as `HOST_LOCK_HELD` with zero generation/elapsed and `linux_same_host_lock_observation_only` scope. This endpoint **never** reports cross-process Plan acceptance or owner/PID/credentials.
- Overlapping operator E2E preflight => HTTP **409** `external_e2e_preflight_in_progress`; cooperative deadline expiry after provider unwind => HTTP **503** `external_e2e_preflight_deadline_exceeded`; unavailable/unsafe lock => sanitized HTTP **503** `external_e2e_host_guard_unavailable`.
- A new E2E Job without its **local** authorized Plan => `external_capability_plan_unresolved`. A new Job during/after a failed/suspended plan recheck => `external_capability_plan_revalidation_required`. An operator re-probe returning a different immutable backend/probe classification => `external_capability_plan_drift`. Only a complete timely matching recheck restores local admission. An already-admitted verified E2E Job retains its pinned immutable Plan through the execution and tool-worker threads.
- **PR #328 pending:** on Linux a new verified E2E Job with an operator-published local Plan must read the same-host opaque generation via nonblocking shared lock. Mismatch, missing/corrupt/unsafe lock or concurrent exclusive operator lock fails closed with `external_capability_plan_revalidation_required`. This does not transfer authorization to other Workers or hosts and adds **no public API field/route**.
- Superuser `GET /v1/operator-e2e/batches/{batch_run_id}/items/{run_item_id}/artifact` uses durable Handoff metadata, fingerprinted output root, confinement and DOCX bytes/ZIP/SHA; no caller-supplied filesystem path. Source failure categories include `release_provenance_missing`, `release_provenance_invalid`, `active_runtime_source_mismatch`, `unexpected_active_runtime_module`, `runtime_module_shadowing` and `unexpected_runtime_input`; never expose SQL registry secrets/paths/queries.
- Signed browser resource URLs reject duplicate/unsupported query keys, bind intended action/representation and set no-store/no-referrer/nosniff headers. Production v1 Report Job and Requirement API RBAC/audit/owner isolation are unchanged.

## Operator OFF-1 CLI Contracts (not API routes)

- OFF-0's 19 schema-only checks do not attest services. OFF-1A/B/T etc. emit fixed redacted `PARTIAL_ONLY_NOT_ACCEPTANCE` and SKIP/NOT_TESTED as appropriate.
- OFF-1B ES uses private numeric IPv4 HTTPS and fixed CA; strict IP SAN is required for authoritative identity. Quick/Docker warning-only mode preserves WARN and may send Basic credentials to a CA-signed but IP-unverified peer; must not be treated as release PASS. Explicit wrong-password challenge may create account audit/lockout side effects. Mapping structural checks and transport framing limits remain bounded.
- Progressive OFF-1G–R flags check actual read-only SQL/Worker/Schedule/Handoff/same-item Report Job/DOCX in order after earlier prerequisites; OFF-1S protects token-bearing localhost GET by verifying listener/process FDs before bearer send. Every check is independently partial and requires separately authorized private deployment execution.

## Recent Changes and Archive

- 2026-10-30 #323–327 re-entry/status, cooperative deadline, host guard, staged publication, revalidation and pinned job scope already merged. #328 generation-fenced new admissions proposed and not merged; current tests use synthetic processes.
- `.codex/archive/api_contract.md-20261030-101300.md` — byte-identical full original active contract before compaction (Git blob `da9fb52b28dc2effe5d2a8c903a4d915dfcfd04c`, 19,060 characters).
- `.codex/archive/api_contract.md-20261021-165000.md` — earlier complete version, including detailed Product/ES/operator response classifications.
- 2026-10-30 compacted under AGENTS.md >20 work records, archive SHA and bytes independently re-fetched before changing active file.


- 2026-10-30: no HTTP API changes. OFF-1U operator CLI `python tools/sraf_linux_load_topology_readonly.py --project-root "$PWD" --api-port 9002 [--samples 2..5] [--interval 0..20]` prints one fixed redacted `sraf_linux_load_topology_readonly_v1` JSON with `mode=PARTIAL_ONLY_NOT_ACCEPTANCE`, `feature_acceptance=NOT_TESTED`, per-check `OBSERVED/SKIP/NOT_TESTED` and numeric only `rss_mib`/thread samples. Exit 0 means `PARTIAL_OBSERVATION` only; 2 means `INCOMPLETE`. No network or API interaction.




- 2026-10-30 OFF-1U diagnostic schema v1 additive change (not HTTP): when no-credential sampling has established only local launcher/PID/socket correlation, `API-LISTENER` is `OBSERVED/launcher_listener_for_local_sampling_only` with a new `SOCKET-EXCLUSIVITY=NOT_TESTED/global_fd_scan_intentionally_not_run`; this is **not** OFF-1S security attestation and must never authorize Bearer. Existing ID/port/socket drift rejects all samples. OFF-1V offline parser accepts either exact original `API-LISTENER=OBSERVED/listener_identity_observed` with original checks or new pair with the additive NOT_TESTED field; mixed claims fail closed. Normal API routes and OFF-1S authentication unchanged.



- 2026-10-30: No new HTTP routes or changed response shape. Existing call_llm now emits fixed log fields stage/router|query_refiner|report|pure_llm|unspecified, outcome, classified error_category or none, elapsed_sec and requests_timeout_sec (setting, NOT hard end-to-end deadline). On error original RuntimeError(llm_runtime_failure) or authorized E2E live RuntimeError(e2e_live_llm_runtime_failure) preserved, no fallback fake success; DEBUG_CALL_LLM=1 only logs system/user char counts. No Prompt/model/endpoint/raw exception logging. DataAgent smolagents path is outside this contract; GPU/queue/client cancellation NOT TESTED.

- 2026-10-30 DataAgent internal log contract only: `[llm_call] stage=data_agent outcome=success|error|not_observed category=<allowlist> elapsed_sec=<monotonic total call seconds> requests_timeout_sec=unknown` (elapsed/timeout omitted on not_observed). No new API routes/body/response fields. Smolagents `LiteLLMModel.generate` retains original return values and propagated exceptions; E2E semantic mock remains unchanged, no effective timeout, retries or production Report Job status modified.

- 2026-10-30 additive to GET /v1/report/jobs/{job_id}, same REPORT_JOB_READ scope and owner/admin 404 isolation: durable outer phase, phase_updated_at, failure_category; progress={phase,elapsed_seconds,long_running,observation,failure_category}, observation active|long_running|duration_unavailable|terminal. elapsed_seconds only for queued/running UTC phase-time difference, not a provider latency nor actual monotonic network timeout. long_running threshold 30s ONLY an attention hint. failure_category on failed only uses bounded exception-type classification timeout|rate_limited|provider_unavailable|execution_error; unknown != timeout. Status/Word schemas/worker queue unchanged.

- 2026-10-30 browser progress presentation: static GET /report-jobs, GET /static/report_jobs_ui.js, GET /static/report_jobs_ui.css and link from /editor. **No new /v1 JSON API** or changes to Report Job POST/GET/download, scopes, status shape or idempotency. Frontend consumes existing progress.phase/elapsed_seconds/long_running/observation/failure_category and terminal status; only completed jobs expose downloadable button after an authorized status read, and GET /word still reauthorizes. No client cancellation endpoint, persistent token or resume across refresh.

- **2026-11-08 SQL source statistics optional numeric API (candidate):** Existing `GET /v1/excel-to-sql/source-stats` accepts opt-in `include_numeric_summaries: bool=false`; only allowed data editors/configured Excel→SQL task destination tables. When false, **no additional numeric aggregation SQL** is executed. When true, run at most one filtered, read-only aggregate SQL statement for the first six eligible numeric destination columns (excluding hash/system columns). Response adds `numeric_summaries` array entries `{column,count,min,max,average,sum,approximate}`, `numeric_summaries_enabled`, `numeric_summary_available_columns`, `numeric_summary_limit=6`. Counts are non-null values; min/max use native SQL values (serialized safely); average/sum use FLOAT approximate values, not exact decimal accounting totals. Existing groups, import time series, filters and permissions preserved. Exact-head CI/Review and live SQL performance/function acceptance pending.

## 2026-11-08 Product read-only browser (candidate)

- `GET /requirement-product` serves an HTML browser for existing authenticated P2.1 read routes only: `GET /v1/requirement-tasks`, `GET /v1/requirement-tasks/{task_id}/runs`, `GET /v1/requirement-runs/{run_id}/items`. No new JSON API, create/update/activate/run trigger, artifact or SQL writer is introduced. Client uses the existing current-user API authorization, bounded limit=20/offset pagination, text-only DOM insertion, nonpersistent bearer token, no URL credentials or automatic requests. Data shown are API-reported metadata, not proof of actual private Linux execution or DOCX validity. Hosted synthetic/static checks and Node DOM flow do not count as real UI visual or live SQL acceptance.

- **2026-11-08 Product read-only detail page (candidate):** no new API or altered JSON schema; browser adds on-demand `GET /v1/requirement-tasks/{task_id}` and `GET /v1/requirement-runs/{run_id}`, alongside existing paged list endpoints. Both remain authorized by existing `current_user` and product service; HTML uses known scalar metadata keys only, no arbitrary query/SQL/mutations. Exact Hosted/UI tests and real Linux acceptance independent.

- **2026-11-08 Report Job UI idempotency (candidate):** Existing `POST /v1/report/jobs` already accepts optional `Idempotency-Key`, scoped to authenticated owner and canonical request digest; matching replay returns the previously created Job with 202, changed semantic payload with same key returns 409. Browser now always sends a cryptographically generated per-attempt key; for ambiguous outcomes only, a user-triggered retry uses the *identical serialized request body and key*. No new HTTP endpoint, response schema or API timeout contract. No automatic POST retransmission; client keeps pending request in memory and clears on token change/pagehide. Hosted TestClient proof does not establish cross-host SQLite consistency.

- **2026-11-08 Product preview UI (candidate; no JSON API changes):** browser POST `/v1/requirement-task-previews` requires existing `db_operator` authorization and `multipart/form-data`: string `task` JSON `{"profile_version_id":"..."}`, and *exactly one* of `file` (.csv/.json/.xlsx <=10 MiB) or `requirements_json` (JSON array <=1 MiB UTF-8); backend also enforces 11 MiB framed body, max 5000 decoded source rows and 100 preview sample results. Response includes `profile.profile_version_id`, `row_count`, `accepted_count`, `rejected_count`, `normalized_preview`, `errors`, `warnings`, `preview_truncated` and SHA-256. This endpoint is a normalization preview only and persists nothing; browser never claims Task activation or live Agent/SQL validation.

- **2026-11-08 Profile picker (candidate, no HTTP contract changes):** existing `GET /v1/requirement-import-profiles` returns `{items: [...profiles]}` to authenticated `current_user`; profile rows include `profile_id`, `name`, `enabled`, `active_version_id`. Browser lists up to 100 enabled/active candidates on explicit click, preserving manual `profile_version_id` input. Selection does **not** guarantee approval or live store validity; existing `POST /v1/requirement-task-previews` remains final validator and requires db_operator.

- **2026-11-08 owner-scoped Report Job list candidate:** new `GET /v1/report/jobs?limit=20&offset=0` gated by existing `REPORT_JOB_READ` and owner-kind+owner-id principal. Limit 1–100, offset 0–10000; response `{items:[{job_id,status,filename,created_at,started_at,finished_at,phase,phase_updated_at,failure_category}], limit,offset}`; no total. **No** prompt/metadata/session/idempotency/hash/backend errors/owner identifiers. No privileged global enumeration, even for `report:job:admin`; legacy missing-owner rows excluded. No new database schema, write, API token or job trigger. Old `GET /v1/report/jobs/{job_id}` owner/admin authorization and download unchanged. Hosted live SQLite TestClient and Node GUI simulation do not certify private Linux worker/DOCX.

- **2026-11-09 global Run browser candidate (no API changes):** `GET /v1/requirement-runs` already returns bounded paged `{items:[{run_id,task_id,status,trigger,counts,...}],limit,offset}` requiring `current_user`; UI now uses it directly. The selection to `GET /v1/requirement-runs/{run_id}/items` and `GET /v1/requirement-runs/{run_id}` verifies matching task ID. No new Product endpoint, write operation or total-count claim.

- **2026-11-09 Report Job history filter candidate:** `GET /v1/report/jobs?limit=20&offset=0&status=failed` accepts only optional `status ∈ {queued,running,completed,failed,interrupted}`; other values are HTTP 422. Response adds `status: <selected enum|null>` and retains owner-scoped `items/limit/offset` safe summary projection, no total. Filter applies to owner's database query before page window. No new privilege, cross-owner admin listing, write, SQL migration or mutable job action.

- **2026-11-09 Product manual Run lookup candidate (no new API):** authorized browser reads existing `GET /v1/requirement-runs/{run_id}` where server presenter returns `run_id, task_id`; only after matching requested ID and checking safe task ID does browser read `GET /v1/requirement-runs/{run_id}/items?limit=20&offset=0`. No direct arbitrary task binding, new route, write or scheduler trigger. Token changes drop in-flight lookup and clear query input.

## Keyword equivalence (internal, no API surface changed)

- SRAF official/common synonym coalescence in `agent/es/query_terms.py` alters only the internal keyword group to Evidence topic matcher handoff. It does not change any public route, Product/Preview contracts, Excel→SQL source-stats, Report Job auth/idempotency/list, SQLite/SQL/ES writes, date handling, or LLM call count. This candidate remains unmerged pending latest-head CI/Review and user confirmation.


## 2026-11-15 #397 — Report Evidence count-only Word/OpenWebUI visibility (CANDIDATE, NOT MERGED)
- Optional top-level `evidence_usage` in structured SRA_REPORT results (and thus JSON-format chat output) is `sraf_report_evidence_usage_v1`: fixed enum selection mode (`source_diverse|strong_first`), boolean `llm_skipped_incomplete`, allowlisted nonnegative counters `incoming, strong, weak, picked, compressed, llm_input`, known document source counts at incoming/picked/LLM input, max_for_llm, prompt_chars, truncated notes/titles. No user content, document IDs, tokens or new routes; default Markdown and Word Data Agent section show identically formatted count lines. Older snapshots without field remain unchanged.

## 2026-11-15 #413 internal ES page admission candidate (NOT MERGED)
- Internal-only refill_date_filtered_evidence gains optional callable admit_next_page, default None. With None, output and query_meta remain unchanged. If a future trusted caller injects a policy and rejects additional pages, the returned date_candidate_refill metadata contains incomplete_due_to_page_admission=true and note=additional_page_admission_denied; search_news preserves result_incomplete=true on this signal. No public HTTP route, request-schema, auth, report result, or source/LLM semantics are intentionally changed by this candidate. Such injection is NOT enabled in current production tool routing.

## 2026-11-15 #413 B0 — internal planner types only (NOT MERGED)
- No public HTTP API or existing request/response change. Internal `QueryConstraints` carries server-owned frozen user question, separate event/analysis DateWindow, indexes, field filters, entities, core terms and user-locked keyword policy.
- `RoundEvidenceSummary` is strictly request-wide, not #414 slice health. `AdaptiveRetrievalPlanner.propose_next(constraints, history, budget)` accepts an externally injected callable and returns a bounded internal `PlannerDecision`: stop / date_recheck / search with only candidate optional terms and target aspects. No direct ES call, LLM runtime wiring or automatic Chat/Job dispatch.

## 2026-11-15 #413 Report Job queue-control candidate (NOT MERGED)
- POST /v1/report/jobs: unchanged request and 202 response. Optional internal REPORT_JOBS_MAX_ACTIVE=N (1..10000, default 0/unlimited); if N active queued+running jobs already exist, return 429 with Retry-After: 30. Exact owner/idempotency-key replay of an existing job still returns 202; hash mismatch remains 409.
- POST /v1/report/jobs/{job_id}/cancel: requires REPORT_JOB_CREATE plus same owner (or REPORT_JOB_ADMIN); only queued jobs CAS to cancelled and return {job_id,status:"cancelled"}. Missing/cross-owner returns 404; running/completed/other terminal returns 409. NOT a running-job abort endpoint.
- GET /v1/report/jobs?status=cancelled: additional allowed filter; GET status shows cancelled terminal; GET /word returns 409 (no DOCX). Existing endpoints, response keys and permissions otherwise unchanged.

## 2026-11-15 #417 cancelled Report Job -> Requirement Handoff terminal mapping
- Existing Requirement execution schema does not have a neutral cancelled state. Gateway translates a cancelled queued Report Job to terminal FAILED with REMOTE_EXECUTION_FAILED category and a sanitized remote_execution_cancelled reason. The reconciler closes the Requirement item, updates failure count and does not download an artifact or keep polling indefinitely. Queued-only cancellation remains owner/administrator authorized; running jobs cannot be cancelled through this route. Offline reconciliation tests, not private SQL/ES/DOCX live acceptance.


## 2026-11-15 #413 B3 — optional authenticated browser prefill URL (PR CANDIDATE)
- On successful `POST /v1/report/jobs`, the existing 202 response gains additive `browser_status_url: "/report-jobs#job=<opaque_id>"` for a generated safe ID. Authorized `GET /v1/report/jobs/{job_id}` also gains this field; for a malformed legacy ID it is `null` rather than an unsafe fragment.
- This URL is NOT an unauthenticated signed link or direct `.docx` download. The page only pre-fills an ID. Its user must supply their own `report:job:read` Bearer and explicitly track; Word still requires owner/`report:job:download` plus status=completed. No automatic deep Job dispatch or Chat API response change in this PR.

## 2026-11-24 #413 — owner-only N-round progress candidate
- GET `/v1/report/jobs/{job_id}/nround-progress` uses existing REPORT_JOB_READ and exact authenticated owner kind/subject (admin does not bypass). 200 fixed count-only checkpoint projection, 404 for absent/foreign/ordinary, 503 redacted storage failure. No new write, credential, Word grant, or inference of completion. Existing status and Word routes remain authoritative; Status supplies `nround_progress_available` from the verified exact-owner checkpoint projection; false for absent, foreign or unavailable checkpoints. UI polls only on true, never exposes private fields.


## 2026-11-24 #413 — authenticated explicit deep admission candidate
- POST `/v1/report/jobs/deep` accepts only prompt/filename, mandatory bounded Idempotency-Key, actual user with current required scopes and configured per-account grant. Returns 202 only after atomic Job + checkpoint persistence; no owner/index/model/options inputs, no shared service impersonation. Requires exact server-composed scope policy on the same existing Worker/store; otherwise 503. Initial explicit three-field contract only; arbitrary natural language remains unsupported. No startup activation yet.
- Adaptive Job status/cancel/Word and list require same active account generation, no cross-owner admin bypass. Progress projection enforces same binding in its read transaction. Existing ordinary Job behavior unchanged. List filter runs in SQLite before pagination (SQLite JSON functions required); deep options/binding never returned. Completed Word requires original authenticated account and existing download scope; no new public URL capability. No actual private deployment or live provider acceptance.


## 2026-11-25 #413 — reserved internal chat key candidate
- Ordinary POST /v1/report/jobs rejects the reserved sraf-auto-chat-v1: Idempotency-Key prefix with 400. Explicit deep POST retains its deep-v1 namespace, current request/response and exact composed admission gate. No public chat replay or automatic admission endpoint yet. Client adapter must provide a stable unique per-turn token (not a conversation ID); it is not an authentication credential.


## 2026-11-25 #413 — candidate optional Chat dual-track admission
- SRAF_DEEP_CHAT_AUTO_ENABLED=1 with existing SRAF_DEEP_REPORT_ENABLED=1 and validated explicit PUBLIC_API_BASE enables the candidate nonstream Markdown chat branch for authenticated authorized users and exactly one stable Idempotency-Key header. Default off; ordinary/service/META/JSON response unchanged. After ordinary persistence and exact scope match, use existing SQLite admission. Successful persisted Job adds content status link and context.deep_report {job_id,status,browser_status_url}; same-key same-prompt replay returns the same Job, not a new task. Failure adds a fixed non-secret note only for an eligible attempted report, ordinary Word unaffected. Browser URL requires same SRAF login; no direct token/link bypass.


## 2026-11-25 #413 — scoped adapter header candidate
- Optional X-SRAF-OpenWebUI-Chat-Id on Chat only: one bounded ID plus actual user authentication derives reserved server-side storage ID; service credentials denied. Same account generation/chat stable, other accounts distinct. Reserved IDs rejected as legacy Chat/Word or ordinary Job inputs. Scoped legacy Word signed capability unchanged; direct bearer requires matching account generation. Legacy unscoped contracts unchanged; this does not migrate old sessions or establish global tenant isolation.


## 2026-11-25 #413 — absolute date grammar expansion candidate
- Deep explicit/auto natural scope accepts additional complete forms such as 請分析2023年8月聯合國的外交回應 and 聯合國於2023年8月的外交回應為何？; closed explicit same-precision year/month/day ranges. Existing structured grammar and persisted intent unchanged. Other syntax remains fail-closed.


## 2026-11-25 #413 — portable deep runtime / ordinary-only isolation candidate
- Optional SRAF_DEEP_ES_URL overrides ES_URL only in deep SDK setup. Empty/invalid override rejects without fallback. SRAF_DEEP_STARTUP_FAILURE_POLICY accepts fail_startup (default) or ordinary_only. In ordinary_only on typed deep config/ES setup failure, deep POST returns 503, auto admission disabled, existing ordinary Worker still starts and queued deep jobs are held, not reinterpreted or deleted. Startup logs fixed reason, no secrets. CONFIGURED is local composition, not live readiness. Other failures unchanged.


## 2026-11-25 #413 — private assertion candidate (not API)
- Internal sign/verify contract for future trusted backend adapter; HMAC-SHA256, dedicated keys, exact logical issuer/audience, short expiry, random nonce, signed chat/message and body bytes digest bound to POST /v1/chat/completions. Not a bearer credential or registered route. No automatic role/account, no nonce consumption or mapping yet; prohibit use until all gates in docs/operations/sraf_backend_identity_handoff.md are implemented/reviewed.


- Candidate internal adaptive startup opt-in: no HTTP request schema change; explicit invalid adaptive configuration in ordinary_only returns existing deep HTTP503 and holds deep queue, status DEGRADED_ADAPTIVE_CONFIG for typed composition failure. CONFIGURED means local composition, not live readiness. File grants govern preparation/batch, not all planner/report IO.


- Candidate GET /v1/report/jobs/{job_id}/initial-word: exact bound deep owner, REPORT_JOB_DOWNLOAD and REPORT_LEGACY_DOWNLOAD, 200 DOCX from exact bounded archived initial snapshot independently of deep status; missing/unverified/non-owner 404, insufficient scopes 403, export failure 500, no-store/no-referrer. No public archive creation, no legacy signed URL changes, no status schema change. CI/review pending.

- Candidate GET /v1/report/jobs/{job_id}/initial-report: exact bound owner + REPORT_JOB_READ, REPORT_JOB_DOWNLOAD, REPORT_LEGACY_DOWNLOAD, verifies bounded original archive; 200 {available:boolean}, 403 insufficient scope, 404 missing/wrong owner, no-store/no-referrer; not a capability or guarantee. Separate selected-job request, no change to recurring status shape. CI/review pending.

- Candidate additive GET /v1/report/jobs/{job_id} progress.timing (queue_elapsed_seconds, execution_elapsed_seconds, total_elapsed_seconds; nonnegative observed UTC clock differences or null) and progress.eta (sraf_word_eta_status_v1, unknown/not_applicable, fixed reason, word_completion, null bounds, completion_guaranteed=false). Existing authorization and audit unchanged; no extra queries or cohort disclosure, no runtime estimator. Future/inconsistent time abstains. Existing UI handles missing fields. Exact CI/review pending.

- Candidate optional GET /v1/report/jobs/{job_id}/initial-report?detail=true returns existing available boolean plus retention enum retained/reference_only/no_verified_reference/unverified; unchanged default shape, auth/scopes/recheck and no-store, no implied capability or cause. CI/review pending.

- Candidate exact-owner standalone initial history GET /v1/report/jobs/initial-reports and /initial-reports/{report_id}/word. Existing read/download/legacy scopes and current user role/credential/generation rechecks; no admin/service bypass, no public raw snapshot, session/hash/binding or global totals. Bounded deterministic metadata-only page (20 default, max100, offset<=65535), no BLOB loading; metadata is not content verification. Download verifies exact archived bytes and rechecks auth after Word export; no provider, fake job, latest session, or new retention activation. Controlled HTTP/SQLite/Word tests pending. UI and operational policy still open; no atomic auth/store transaction.

- Candidate title projection: only first bounded literal report heading or labelled existing structured core terms from already verified canonical initial snapshot, no raw question/prompt/source/citation/reasoning or new model calls. Optional insert-only digest-bound title sidecar in same archive transaction; savepoint suppresses optional schema/insert error, no backfill/overwrite; old records use existing filename/ID. Opt-in include_titles=true on both histories, standalone existing scopes, paired only current exact user with dual download/read scopes and matching ref/archive metadata; default API shapes unchanged, no BLOB load, no content verification by title. Plain text UI, existing ID retained. Controlled tests pending. No activation, title completeness guarantee, unified search or retention policy.

- Candidate literal case-sensitive metadata history search: explicit read-only POST /v1/report/jobs/history-search and /initial-reports/search, bounded keyword 1–100 and existing pages/status; no keyword URL or echo, no full text/prompt/LLM/ES, no wildcard syntax. Filter owner/generation and eligible title metadata before SQL pagination, paired title uses same exact existing read/download scopes and ref/digest check as projection, unauthorized title cannot affect matches. Standalone titles exact digest/safe metadata, no title means ID only; old API unchanged, UI explicit search_applied marker avoids unfiltered fallback, clears keyword on auth change. No cross-mode unified search, indexing/performance validation at production scale, body-log suppression guarantee, automatic retention activation or migration. Controlled HTTP/SQLite/Node tests pending.

- #813 reviewed first SQL import candidate: POST /v1/requirement-sources/{source_id}/first-sql-import (db_operator), body exact preview profile_version_id/profile_sha256/source_sha256/source_config_sha256. SQL preview adds latter profile/config digests. Requires enabled approved source/profile, nonempty fully valid reread, no existing set; 409 preview change/existing set; no automatic schedule/worker activation; legacy import unchanged.

- #813 reviewed first SQL Profile approval candidate: superuser-only GET `/v1/requirement-import-profiles/{profile_id}/versions/{profile_version_id}/review` returns actual canonical document, version/status/digest after exact profile binding and recomputed digest; POST same resource `/approve-reviewed` with `{"profile_sha256": "<reviewed digest>"}` locks version then profile, requires unchanged SQL authoritative draft and disabled profile without active version, sets exact active version without enabling. 409 changed/ineligible, 404 missing, existing legacy routes unchanged. No source or schedule mutation; explicit activation remains separate.

- #813 Profile enablement candidate: superuser POST /v1/requirement-import-profiles/{profile_id}/versions/{profile_version_id}/enable-reviewed with exact profile_sha256 only; 404 missing/mismatched identity, 409 stale/ineligible state, 500 sanitized persistence failure. Locks actual version and Profile, checks approved active disabled SQL authoritative document/digest, sets enabled=true without changing active version. No source or schedule activation; legacy APIs unchanged.

- #813 first SQL source enable candidate: superuser GET /v1/requirement-sources/{source_id}/enable-review returns exact source metadata/named refs, approved active enabled SQL Profile mapping/digest and canonical review_sha256. POST /enable-reviewed accepts only review_sha256, rechecks under locks and sets enabled=true; 404 missing source, 409 stale/ineligible/registry/Product conflict, sanitized 500. No import/schedule; legacy APIs unchanged.

- #813 candidate GET /v1/requirement-schedules/{schedule_id}/versions/{schedule_version_id}: existing authenticated read role, exact store version identity and canonical config verification; returns IDs, version_number, status, config_sha256, timezone, recurrence, run_policy, model. Missing 404, invalid persisted config 409, sanitized failure 500. No write. Existing schedule list/detail/runs unchanged.

- #813 candidate POST /v1/requirement-schedules/drafts (db_operator): name, requirement_set_id, source_id, snapshot_id only. Requires disabled draft creation against exact active snapshot of enabled SQL authoritative non-Product source, transaction ownership/reservation and membership rechecks; stale/ineligible/owned 409, missing Set 404. Returns existing schedule metadata; no version/run/activation. Legacy create unchanged.

- #813 candidate POST /v1/requirement-schedules/{schedule_id}/versions/drafts (db_operator): existing ScheduleVersionBody plus requirement_set_id, required expected_active_version_id (nullable), latest_version_number (strict nonnegative integer). Product-owned or changed/active basis 409; existing recurrence validation and draft response; no approval/activation. Legacy unchanged.

- #813 candidate POST /v1/requirement-schedules/{schedule_id}/versions/{schedule_version_id}/approve-reviewed (superuser): config_sha256, required nullable expected_active_version_id only. Disabled/no-due, exact draft/digest/active and Product guard; stale 409. Returns approved identity, digest, enabled=false and next_run_at=null. No activation.

- #813 candidate superuser GET /v1/requirement-schedules/{schedule_id}/enable-review and POST /enable-reviewed (review_sha256 only). Locked exact approved version/SQL source/Set/active snapshot/Profile/registry refs, disabled/no-due and Product guard; recompute digest and set enabled/next_run_at, no immediate run. Stale/ineligible 409; legacy API unchanged.

- #813 candidate POST /v1/requirement-schedules/{schedule_id}/disable-reviewed (superuser) and /rename-reviewed (db_operator), required requirement_set_id, expected_name, expected_active_version_id (nullable); rename additionally new_name. Stale/owned/state conflict 409; returns disabled metadata. No batch cancellation or recurrence changes; legacy unchanged.

- #813 candidate authenticated GET /v1/requirement-schedules/{schedule_id}/runs/{batch_run_id}/summary and /items?limit=20&offset=0. Validate scope, bounded item page and explicit projections; artifact_evidence_recorded only, no path/hash/remote job ID. Missing 404, sanitized failure 500. Legacy detail unchanged.

- #813 monitor summary/items candidate additive operator_triage enum from stored states, selection reason, error category and evidence metadata; unknown/inconsistent -> manual_evidence_review. No new endpoints or mutation authority.

- #813 read-only SQL observed verifier is a CLI consumer of existing authenticated GET APIs, no endpoint or schema change. Strict HTTPS except loopback, no redirect/retry/login; fresh local evidence directory, receipt scope OBSERVED_BATCH_ONLY.

- #813 reviewed enable-review and enable-reviewed require API REQUIREMENT_SCHEDULE_SQL_REFRESH_ENABLED=true and nonempty REQUIREMENT_SOURCE_CONFIG_FILE; 409 schedule_refresh_not_configured or schedule_refresh_config_invalid before store call. GET adds api_refresh_configured=true (local declaration, not digest). Legacy/disable routes unchanged.

- #813 CLI check_requirement_demo_source --strict-reader: requires encrypted connection with certificate validation configured, conservative scoped effective-permission metadata, then existing three-row parity. Exit failure before data read on failed metadata. No API change.

- #813 reviewed SQL enable GET/POST additionally requires local_worker_refresh_observed startup observation; 409 schedule_refresh_worker_unverified before store call when absent/off/stale. GET adds boolean; no PID/paths. Existing legacy/disable routes unchanged.

- #813 capture_sql_schedule_baseline CLI emits DISABLED_UNUSED_BASELINE_ONLY receipt; explicit schedule/source/model, repeated reviewed enable and empty runs, pinned demo IDs/no deadline. No API change or activation permission.

- #813 verify_sql_schedule_batch --baseline adds OBSERVED_STOPPED_UNCHANGED_DEMO receipt and baseline bytes SHA; exact stopped single batch, unchanged source/version and baseline bindings. No new API or authorization.

- #840 authenticated legacy batch detail GET now includes existing persisted created_by/run_policy from the same scoped run SELECT; bounded monitor projections unchanged. Real-store/route DB-API projection regression added for baseline verification contract.

- #813 verify_sql_schedule_batch optional --discover-batch with --baseline and required --scheduled-for, rejects mixed explicit IDs; resolves exact stopped single completed batch, then unchanged full verifier. No endpoint or write change.

- GET /v1/requirement-sources/{source_id}/live-preview (db_operator): enabled SQL + approved active SQL profile, named read only; observed time, row/accepted/diagnostic counts, has_errors, returned_count/truncated and normalized item projection (100 rows, 256 KiB item budget). Cache-Control no-store, no import or snapshot mutation, sanitized failures. Saved snapshot routes unchanged.

- #852 authenticated GET `/v1/requirement-sources` (each item), `/v1/requirement-sources/{source_id}` and `/v1/requirement-sets` (each item) add `inventory_origin` values `production`, `test` or `unknown`. Source origin binds the stored definition and ID; package origin binds the source ID, Set ID and active snapshot ID. Unavailable evidence yields `unknown`. Request bodies, RBAC, reviewed SQL endpoints and scheduling contracts retain their existing shapes.

- #853 schedule version POST (including /versions/drafts) accepts optional common_instruction. Exact version GET and creation return it with config_schema_version and activation_blocked_reason. Schema 2 is draft-only. Approval returns 409 schedule_common_instruction_worker_unverified. See docs/operations/requirement-schedule-common-instruction.md.

- #856 authenticated GET /v1/requirement-schedules/sql-refresh-status exposes local_sql_refresh_ready and reason. Reviewed draft and approval accept optional sql_snapshot {source_id,snapshot_id}, checked in the write transaction. Guided approval requires the latest draft. Reviewed schedule creation rejects same-name Set duplicates with 409 schedule_draft_name_exists.
- #856 archive-first: full pre-edit text at `.codex/archive/api_contract.md-20261218-015600.md` (verified against main baseline).

## #858 SQL Demo v2 and recurring deadline safety

- #858 authenticated exact-version `GET .../versions/{id}/selection-preview?source_id=...&snapshot_id=...` returns a saved snapshot observation, policy, next occurrence and deadline/selected counts. Reviewed SQL enable binds that basis under locks and returns 409 `schedule_no_selectable_occurrence` for zero selections. Batch summary adds eligible, missing-deadline exclusions and expiry counts based on persisted selection; item reasons include `missing_deadline` and completed empty occurrences report `no_selectable_items`. OFF-1V compares bounded idle/busy partial JSON offline with tools/sraf_linux_load_compare_offline.py. OFF-1W observes the current namespace with tools/sraf_ollama_proc_passive.py. Both retain partial-only status; full CLI contracts are in this file’s exact archive.

Exact pre-update active file: `.codex/archive/api_contract.md-20261218-075246.md`.

- #860 GET /v1/requirement-schedules?overview=true&search=… adds package/name search before pagination, source, ownership, cadence, latest batch and in-progress hints. Monitor items add title, external_item_id and optional word_job_id only on recorded completion with Report Job download scope and matching authorization. GET /v1/report/jobs/{id}/word reauthorizes. No artifact path or new download route.
- 2026-12-23 `ChatMessage.content` (public `POST /v1/chat/completions`, `POST /v1/report/word`): accepts `str`, `None`/omitted (`""`), or OpenAI content-part `list` (extracts `text`/`input_text`/`output_text`/bare `text` or `str` joined by `"\n"`); invalid types stay HTTP 422. Private handoff ingress strict `str` check unchanged.


## #864 optional Requirement runtime

- Core /healthz keeps its existing response. Requirement and schedule routes return 503 with their disabled or unavailable code. Managed schedule and Product dependencies require live peer identities.
