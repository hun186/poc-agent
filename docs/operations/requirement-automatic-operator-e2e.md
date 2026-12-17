# Requirement automatic operator E2E harness

## Before first run

1. Copy `operator_e2e/e2e.env.example` to `operator_e2e/e2e.env.local`.
2. Edit only the local file with real deployment values and credentials.
3. Never commit `e2e.env.local`; it is intentionally ignored by Git.
4. The same local file may contain the optional Phase 0 Service Keys used by
   `test_phase0_api_routing_evidence.py`: `SRA_E2E_OPENWEBUI_KEY`,
   `SRA_E2E_READ_ONLY_KEY`, and `SRA_E2E_REPORT_KEY`.
5. Requirement Editor authentication and Phase 0 routing/authorization Service Keys are
   separate roles and must not be assumed interchangeable. In particular, do not alias
   `SRA_E2E_EDITOR_TOKEN` to `SRA_E2E_REPORT_KEY` unless the operator independently provisioned
   that credential with every required Requirement control-plane scope. Requirement acceptance
   needs an identity authorized for fixture creation/import and Schedule approval/enablement.
   Remote mode additionally requires a **superuser** Editor user session because its runtime and
   artifact evidence routes are superuser-only; an ordinary Editor is not sufficient.
6. Use the Linux deployment host for local mode. Windows/Spyder is supported only as the remote
   operator client described below.

Windows/Spyder is not a supported local-mode acceptance runtime, but it is supported as the
remote-mode operator client. An `unsupported_platform` result on Windows is a local preflight
result and does **not** prove that the production deployment failed.

## Purpose and boundary

This deployment-host harness proves or diagnoses the complete XLSX Requirement path through
automatic scheduling, Handoff, Report Jobs, Agent execution, DOCX publication, reconciliation,
and durable terminal state. It stimulates the public HTTP control plane and only observes the
already-running production workers. An HTTP success response alone is never considered a pass.

The harness does **not** start or signal workers, invoke coordinator internals, access SQL
directly, repair durable state, or call the manual `POST /v1/requirement-schedules/{id}/runs`
route. It has no Internet dependency at runtime.

## Configuration

Start from the tracked, credential-free `operator_e2e/e2e.env.example` and create the ignored
`operator_e2e/e2e.env.local`. Every entry must begin with `SRA_E2E_`.
Configure exactly one editor authentication mode:

```dotenv
SRA_E2E_EDITOR_USERNAME=acceptance-superuser
SRA_E2E_EDITOR_PASSWORD=<managed secret>
# Or use SRA_E2E_EDITOR_TOKEN instead of both fields above.

SRA_E2E_MODEL=SRA-Structured Retrieval Agent
SRA_E2E_REQUIREMENT_ARTIFACT_ROOT=/absolute/production/requirement/artifact/root
SRA_E2E_BASE_URL=http://127.0.0.1:9002
SRA_E2E_EXPECTED_SOURCE_SHA=fa5171dce02630ace09b042be3b490995bdedf0152bf9b61af30ba1fe682843d
```

Authentication is mode-specific. Local mode uses an authorized control-plane identity according
to the existing local contract. Remote mode requires a superuser Editor session/token, both for
the same fixture/Schedule operations and for the superuser-only operator evidence surfaces. When
`SRA_E2E_EDITOR_TOKEN` is used remotely, it means a valid superuser user-session bearer token—not
an arbitrary Phase 0 Service Key. An ordinary Editor cannot produce a remote PASS.
Do not provide a SQL connection string, Handoff Service Key, signing secret, or credential-store
contents. Optional timeout and path settings are documented by `--help` and the Design; defaults
are bounded and suitable for the normal deployment.

The optional expected hash and release provenance bind different inputs:

* `SRA_E2E_EXPECTED_SOURCE_SHA` is the 64-character lowercase SHA-256 of the XLSX input bytes.
  Input validation compares it only with the actual uploaded workbook digest.
* Repository-root `REQUIREMENT_E2E_PROVENANCE.json` is the release authority. Schema v2 carries the
  reviewed Git identity as audit metadata and SHA-256 of every exact package byte. The normal operator
  does not enter a SHA and neither `.git` nor GitHub access is required. The deprecated
  `SRA_E2E_EXPECTED_RUNTIME_SHA`, when supplied, is only an additional consistency assertion and a
  disagreement with provenance fails before mutation.

Generate provenance on the external reviewed source/release machine and copy it with the package:

```bash
python tools/requirement_e2e_provenance.py \
  --reviewed-sha <reviewed-hosted-main-sha> \
  --output REQUIREMENT_E2E_PROVENANCE.json
```

Generation accepts exact source bytes or, for eligible text only, the complete LF-to-CRLF checkout
transformation, and records SHA-256 of the actual package bytes. `.py`, `.json`, `.yaml`, `.yml`,
`.toml`, `.ini`, `.cfg`, `.txt`, `.md`, `.html`, `.css`, and `.js` are EOL-eligible. Shell scripts,
Office files, images, archives, and unknown formats remain exact-only. Deployment verification never
normalizes bytes. Generated output remains excluded; inactive Python residue remains warning-only,
while loaded/discovered/shadowing modules and managed-byte drift fail closed.

## Canonical XLSX expiry and source integrity (2026-11-01)

The canonical three-item workbook was corrected in Issue #354 by clearing only the three expired October 2026 `DeadlineDT` cells. Its original `ITEMNO`, `TITLE`, `CONTENT `, timestamps, and other fields are unchanged and are checked against the original historical source workbook by Hosted regression tests. The import profile already maps empty `DeadlineDT` to an optional null `expires_at`, so the corrected fixture remains reusable instead of expiring on a fixed date.

The harness still validates the exact pinned XLSX SHA and all three canonical deadlines **locally before network login, authenticated preflight or any fixture import/write**. An expired or malformed canonical deadline fails closed with `canonical_fixture_deadline_expired` or `canonical_fixture_deadline_invalid` at `INPUT_VALIDATION`. An explicitly supplied `--excel` override retains its separately provided SHA and downstream import/snapshot checks.

**This is not FULL_LIVE or release acceptance.** The source workbook hash is distinct from runtime provenance and from an independently trusted release package signature. The current deployment provenance must be rebuilt against a separately reviewed release/source commit, with an out-of-band trusted digest and complete package inventory, **before** any formal `--verification release` acceptance; do not self-pin the current checkout, weaken provenance, or repair preexisting durable Requirement sets automatically.

### Fixture namespace lifecycle and preview failure evidence

The November 2026 deadline correction preserved source timestamps, so importing
the corrected workbook into a historical v2 source can legitimately return
`source_version_anomaly`. The operator's 2026-12-17 v3 isolated functional run
completed three reports, with DOCX integrity and SHA256 checks passing; formal
deployment acceptance was not established.

Default fixture names now select the reviewed current workbook and mapping
document pair: Profile v2, Source v3, Schedule v3. Future pinned workbook or
mapping changes select stable digest-derived names; unchanged pairs reuse their
namespace, not a new source per invocation. The source pin is validated before
network activity, the mapping document is checked again before fixture writes,
and the existing persisted profile/source/schedule drift and preview guards
remain authoritative. No automatic fallback to a fresh namespace after a
conflict, and no deletion or rewrite of historical data. The explicit
`SRA_E2E_PROFILE_NAME`, `SRA_E2E_SOURCE_NAME`, and `SRA_E2E_SCHEDULE_NAME`
overrides remain supported. Unpinned custom XLSX inputs retain the legacy
defaults; use an independently pinned SHA and/or explicitly dedicated names.

On preview failure, console and result stage evidence report normalized
accepted count, server diagnostic count (legacy rejected_count), expired count,
known classifications and allowlisted diagnostic-code totals. The server's
accepted and rejected fields are not disjoint row populations. No raw row,
diagnostic message, external item ID or unknown diagnostic label is emitted.
A genuine same-version anomaly still fails closed.

## Input and invocation

### Verification policy

`--verification release|functional` controls source attestation without changing
the production workflow (default: `release`). `release` is formal deployment
acceptance and preserves exact package/provenance equality as a prerequisite.
Missing or malformed provenance, byte drift, unexpected runtime inputs, active
module mismatches, module shadowing, and operator/deployment provenance identity
mismatches remain fatal.

`functional` is for iterative testing of an intentionally updated deployed
runtime before a new release manifest is generated. It still loads and validates
the manifest, attempts every package hash, checks discovered runtime inputs, and
checks active module identity. Only ordinary `active_runtime_source_mismatch`
(missing or changed provenance-managed bytes) is advisory. Unexpected runtime
inputs, unexpected active modules, module shadowing, malformed/missing
provenance, worker identity failure, artifact-root mismatch, DOCX validation,
and artifact SHA/identity failures remain fatal.

The authenticated deployment runtime-evidence endpoint remains authoritative in
both policies. In functional mode it returns the frozen capability plan, worker
identity, artifact-root fingerprint, and an explicit unverified source result
instead of hiding those facts behind an ordinary byte-drift error. A successful
functional run reports `FUNCTIONAL_RESULT = PASS`, `SOURCE_ATTESTATION =
MISMATCH`, and `DEPLOYMENT_ACCEPTANCE = NOT_ESTABLISHED`; external capability
classification remains separate and does not imply release acceptance.

For iterative deployment testing, the external mode may be omitted to follow the
mode already frozen in the deployment:

```bash
python operator_e2e/test_requirement_schedule_e2e.py \
  --mode local \
  --verification functional
```

Use an explicit `--external-mode` only when you want the operator command to
assert a specific deployed mode, for example strict `live` acceptance.

Formal release/deployment acceptance requires `--verification release` (or
omitting `--verification`, because `release` is its default). This requirement
is independent of whether `--external-mode` is omitted or supplied. A
`--verification functional` run can prove functional workflow behavior, but it
always reports `DEPLOYMENT_ACCEPTANCE = NOT_ESTABLISHED`.

### External capability policy

`--external-mode live|auto|offline` is an optional assertion for an
**Operator E2E test policy only**. When the option is omitted, the harness adopts
the mode reported by authenticated runtime evidence from the already-running
deployment. When the option is explicitly supplied, it must match the deployed
mode or the harness fails closed before mutation. This setting does not select a
fallback policy for ordinary production/user reports. A normal Report Job —
including a normal Requirement -> Schedule -> Handoff job — always stays on the
ordinary real LLM and production Elasticsearch paths. E2E semantic mocks and
the dedicated E2E fixture index are available only inside a verified E2E
test-job execution scope.

The deployment must have `REQUIREMENT_E2E_EXTERNAL_MODE` configured before the
API and workers start. The API process that owns `ReportJobWorker` resolves the
E2E plan during lifespan startup, before a Report Job can be claimed. Both local
and remote harnesses read that process's authenticated runtime evidence; they
never mutate their own environment as a substitute for configuring the running
deployment. Omitting the CLI option follows that frozen mode; explicitly
supplying a different mode remains a fail-closed mismatch.

For `live` and `auto`, Elasticsearch acceptance uses the real configured ES
transport but an acceptance-only index selected by `REQUIREMENT_E2E_ES_INDEX`
(default `requirement_e2e_semantic`). The name must stay in the
`requirement_e2e_` namespace and must not overlap any configured production
topic/default index or the runtime `ES_INDEX` override. Before any fixture
mutation, production selectors are checked fail-closed: `_all`, `*`, and
`?` wildcard selectors are rejected, while concrete selectors and existing
aliases are resolved through Elasticsearch so an alias cannot hide an overlap
with the acceptance index. On process startup the capability boundary creates
that index only when absent, with
`mappings._meta.requirement_e2e_fixture=v1` as an ownership marker. An existing
index must have that exact marker and the committed Requirement mapping before
any fixture write occurs; a same-named unowned index or alias fails closed.
The boundary then deterministically upserts the three canonical fixtures by
stable document ID. It never deletes or recreates an existing index. Any mapping
incompatibility, missing ownership marker, or unexpected extra document fails
closed; the dedicated index is intentionally retained across acceptance runs.
Production topic indexes are therefore not reindexed or mutated for Requirement
acceptance.

The harness marks only its Schedule Version model with the
`requirement-e2e:` prefix, but that prefix is treated only as an untrusted
request marker. The Report Job worker enables acceptance routing only when the
persisted job also proves canonical Requirement Handoff provenance: the
server-derived owner must be the configured Handoff service principal, the
idempotency key must use the `rhsub_` contract, the session must be bound to
that submission, and persisted metadata must carry the same submission ID and
`report_v1` workflow. A caller that merely supplies the model prefix therefore
fails closed. Only when the reserved E2E marker and canonical persisted Handoff
provenance agree does the worker classify the work as a **verified E2E test
job**. The worker then removes the prefix before Agent execution and opens a
context-local acceptance scope for that one job.

This distinction is important: canonical Handoff provenance by itself does not
make a job an E2E test. Future production Requirement schedules also use the
same Schedule -> Handoff -> Report Job path. Without the reserved E2E marker
they remain production jobs and must use real production dependencies.

Inside the verified E2E scope, a frozen live plan forces both default and
explicitly hinted searches onto the dedicated index. If the E2E plan selected a
semantic mock, that mock is also scoped to this one verified E2E execution and
is never stored in the process-wide production client/model cache. Ordinary
Report Jobs in the same API process retain their production index hints and real
LLM/Elasticsearch clients regardless of whether the E2E plan is `live`,
`auto`, or `offline`. The scope is reset after the E2E job completes or
fails.

Thus `FULL_LIVE` means real Elasticsearch transport, the production query DSL,
real Elasticsearch search, and the production parser/Agent path over the
canonical acceptance dataset; it does not require those fixtures to live in
business production indexes. `SRA_E2E_MODEL` remains the ordinary model value
configured by the operator; the harness adds the durable prefix itself.

For a verified E2E test job, `live` fails if the model is not callable, the
dedicated index cannot be created/accessed, its live mapping lacks the
query/runtime-required nested subset, its dataset drifts, or the canonical
retrieval phrases do not produce hits. `auto` records the stable probe category
and may use a semantic boundary mock only inside that verified E2E scope when an
E2E dependency is unsuitable. `offline` skips both network probes and uses the
semantic E2E boundaries only inside that scope. No E2E mode replaces Requirement
import, scheduling, claiming, handoff, Agent orchestration, report/DOCX
generation, reconciliation, or durable terminal checks.

Production/user jobs do not inherit `auto` or `offline` fallback behavior.
They never read the semantic E2E fixture or deterministic E2E LLM/model
adapters; a real production dependency failure remains a production failure
rather than being converted into an apparently successful mock report.

Successful evidence is always explicit: `PASS / FULL_LIVE`, `PASS / HYBRID`, or
`PASS / OFFLINE`. `FULL_LIVE` additionally depends on the unchanged downstream
retrieval, artifact, reconciliation, and terminal acceptance checks; a ping by
itself cannot earn that classification. A later runtime failure never changes
the frozen backend and remains `FAIL / <category>`.

The live `indices.get_mapping()` response remains full index mapping authority.
The committed Requirement fixture has a dedicated root retrieval subset and a
separate czjLLM MultiDim writeback subtree (`nested`, `dynamic: strict`); that
subtree is not represented as a complete SRA root mapping. The probe checks only
the E2E-required paths, configured `SRA_REFERENCE_TEXT_FIELD`, and required
multifields through their Elasticsearch `fields` definitions.
`docs/taskSetting_Enrichment.py` supplies semantic/output rules, not type
authority. The fixtures cover Gaza humanitarian access, Taiwan Strait gray-zone
activity, and US-China/Indo-Pacific strategic competition with native `Event[]`,
referential `event_ids`, date-only `article_date_iso`, and verbatim evidence.
The bounded semantic backend evaluates the production query builder's required
`function_score`/bool/term/text/nested/range subset and fails visibly for an
unsupported query rather than returning every document.

The deterministic direct-LLM boundary models every `SRA_REPORT` caller contract
explicitly and fails as `unsupported_e2e_llm_contract` for an unknown system
prompt. The audited contracts are:

| Stage | Production prompt/caller | Raw response contract | Conditional |
| --- | --- | --- | --- |
| Router | `routing.TASK_ROUTER_SYSTEM` | JSON object with `mode`, `reason`, and configured `topic` | No |
| Query refiner | `query_refiner.REFINER_SYSTEM_PROMPT` plus time context | JSON object with semantics-preserving `refined_question` | `QUERY_REFINER_REPORT_ENABLED=1` |
| Topic extractor | `query_terms.extract_topic_terms_llm` | JSON string array | `TOPIC_LLM_URL` configured |
| Synonym expander | `query_terms.expand_synonyms_grouped_llm` | JSON object mapping terms to string arrays | `TOPIC_LLM_URL` configured and core terms present |
| Evidence field selector | `evidence_pack.LLM_FIELD_SELECTOR_SYSTEM` | JSON `fields` containing mandatory `ref_no` and `note` | selector mode `llm`/`hybrid` |
| Report writer | `report_prompt.REPORT_SYSTEM_PROMPT` | Evidence-grounded Markdown from the production `q/q0/t/agg/ev` JSON | No |

The smolagents DataAgent model is a separate boundary: its deterministic model
derives a business-theme query and instructs the real `CodeAgent` to invoke
`es_search_news`; it does not construct final evidence itself.

The canonical XLSX mirrors the production business export and contains exactly
three rows using these source headers (the committed workbook preserves the
historical trailing space on `CONTENT `):

```text
ITEMNO, TITLE, CONTENT , UPDT, DeadlineDT, CreateApeno, UpdateApeno, CrtDT
```

The Harness uses
`config/requirements/import_profile.taiwan-investment-security.v1.example.json`;
it maps `ITEMNO` to `external_item_id` and `CONTENT`/`CONTENT ` to
`prompt_content`. After import, the Harness compares the complete canonical
`ITEMNO -> CONTENT` map with Snapshot `external_item_id -> prompt_content`
without logging prompt bodies. Any drift fails at `REQUIREMENT_ITEMS` as
`prompt_content_mismatch`.

Then run from the repository root:

```bash
python operator_e2e/test_requirement_schedule_e2e.py \
  --excel operator_e2e/input/requirement_e2e_3items.xlsx
```

Production Preview is authoritative. The workbook must yield exactly three accepted and zero
rejected rows, and the committed Snapshot must independently contain exactly three active items.

## Evidence and interpretation

Each invocation gets a unique directory under
`operator_e2e/output/requirement_e2e/<e2e_run_id>/` containing:

* `result.json` — schema `requirement_e2e_result_v1`, safe durable identities, stages, counts,
  timestamps, states, and SHA-256 evidence.
* `summary.txt` — concise PASS/FAIL, exit code, and failing stage/category.
* `diagnostics.json` — empty/minimal on success; bounded, redacted API/Schedule/Handoff log tails
  on failure.
* `artifacts/` — copies of only the three independently verified DOCX files. Production files
  remain untouched.

Stages are `PASS`, `FAIL`, or `NOT_REACHED`. In particular, `AUTO_CLAIM` proves that the existing
schedule-worker created exactly one new `scheduled` Batch for this invocation's immutable
Schedule Version, occurrence, and Snapshot. `REPORT_JOBS` proves three distinct durable remote
job IDs. `DOCX_INTEGRITY` and `SHA256_MATCH` independently validate the ZIP package and persisted
digest.

Exit codes are:

| Code | Meaning |
| ---: | --- |
| 0 | Complete semantic PASS |
| 2 | Configuration, preflight, authentication, authorization, or input failure |
| 3 | Functional-chain failure or timeout |
| 4 | Internal harness or evidence-write failure |
| 5 | Schedule cleanup safety failure |

## Failure handling and cleanup

Fix the reported stage rather than inferring success from earlier stages. Diagnostics never
intentionally include credentials or Requirement prompt content. The harness always attempts to
disable the exact schedule it enabled through the normal API; failure to do so forces exit 5.

Do not delete or update SQL rows, rewrite Snapshots, reset checkpoints, change Batch state, kill
workers, or delete production artifacts. Historical Import Runs, Snapshots, Schedule Versions,
Batches, Run Items, Report Job identities, and artifacts are retained as durable evidence.

## Harness v2 local and remote acceptance

Harness v2 has two explicit complete modes and no automatic detection or fallback. `local` is the
default and remains Linux deployment-host only. Windows/Spyder is supported for remote-operator
acceptance; use `--mode remote`. A remote PASS is complete acceptance and does not normally need a
local rerun. A local PASS is also complete and does not need a remote run. On remote FAIL/BLOCKED,
inspect the preserved stage/evidence; a separate local run may be used for diagnosis. Operators may
intentionally run both after major deployment/bootstrap/worker/security changes.

The canonical `operator_e2e/input/requirement_e2e_3items.xlsx` is resolved relative to the script
and used by default with its known SHA-256 enforced automatically:

```bash
# Linux deployment host (equivalent to --mode local)
python operator_e2e/test_requirement_schedule_e2e.py
```

```powershell
# Windows remote operator
python operator_e2e/test_requirement_schedule_e2e.py `
  --mode remote
```

A custom workbook uses `--excel /path/to/custom.xlsx` and its actual digest is recorded. Remote mode
does not require `SRA_E2E_REQUIREMENT_ARTIFACT_ROOT`; the authenticated, superuser-only read-only
`GET /v1/operator-e2e/runtime-evidence` route proves deployment source, both launcher-managed worker
identities, and the configured Handoff artifact-root fingerprint without returning paths, PIDs,
cmdlines, credentials, or environment values. For each durable Batch/Run Item identity, the
superuser-only `GET /v1/operator-e2e/batches/{batch_run_id}/items/{run_item_id}/artifact` route
looks up (never accepts from the client) the durable relative path and SHA, validates the configured
Handoff root fingerprint, confinement, DOCX ZIP, and SHA, and returns the exact Requirement artifact
published under `REQUIREMENT_HANDOFF_OUTPUT_ROOT`. The upstream Report Job `/word` copy is not Remote
PASS artifact authority. The operator independently repeats DOCX ZIP and SHA validation before
retaining the bytes under the invocation's `artifacts/` directory.

Both remote evidence routes require a superuser Editor user session. HTTP 401 and 403 are reported
as remote evidence authentication and authorization failures rather than network unavailability.

The local provenance defaults to repository-root `REQUIREMENT_E2E_PROVENANCE.json`; `--provenance`
selects an explicit path. Operator and deployment compare SHA-256 of canonical validated provenance
JSON, so equal reviewed Git metadata with different package maps cannot pass. Results use
`requirement_e2e_result_v2`; `summary.txt` always includes `ACCEPTANCE_MODE` and sets
`FRESH_LIVE_REQUIREMENT_E2E_PASS` to `YES` only on complete PASS.

The operator-process lock is checkout/output-local (`fcntl` on POSIX, `msvcrt` for remote Windows),
not a distributed global lock. Immutable fixture/run identity and drift detection remain the safe
interference boundary. The Harness never launches the other mode automatically.
If authenticated runtime evidence does not contain a valid frozen
`live`/`auto`/`offline` mode, omission does not weaken validation: the
harness still fails closed at `RUNTIME_WORKERS` and requires deployment
configuration/restart.

