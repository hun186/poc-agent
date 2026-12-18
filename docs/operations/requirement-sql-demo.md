# Demo SQL requirement source — P0 #813

This is a test-only upstream source, not the existing Requirement control database schema or a production migration.

1. **Recommended: actual three Excel demo requirements.** With project dependencies and ODBC driver installed, copy `requirement_source.example.json` to `config/requirements/private/demo_seed.json` and fill the authorized test DB creator credentials (separate from the runtime SELECT-only user). Run `python -m tools.seed_requirement_demo` for a local no-connection dry-run. Then explicitly run `python -m tools.seed_requirement_demo --apply --confirm-database YOUR_TEST_DATABASE`. The tool validates the pinned canonical workbook, creates only the fixed demo table, parameterizes all three inserts, and validates canonical hashes on readback before committing. It refuses existing objects and system databases. No auto-overwrite/reseed; preserve original source timestamps and deadlines. Remove/secure the temporary creator config afterward. **Alternative synthetic fixture:** in SSMS or another SQL Server client, select an explicitly authorized **test database**. Execute `config/requirements/demo/create_requirement_demo.sql` once using an authorized DDL identity. It creates only `dbo.SRAF_Requirement_Demo` with five synthetic rows, in a transaction. Existing object: fail closed; no drop, overwrite or reseed. The final count must be five. Do not run against the production upstream database.
2. Use a separate SQL principal with SELECT on this table only for SRAF. Do not give the import identity DDL/DML privileges. Never publish the connection values, business rows or raw ODBC errors.
3. Copy `config/requirements/requirement_source.example.json` to `config/requirements/private/requirement_source.json` and fill the six local values: server, username, password, database_name, table_name and primary_key. Set `REQUIREMENT_SOURCE_CONFIG_FILE=config/requirements/private/requirement_source.json` in the local deployment environment and restart the affected Requirement processes under normal operator procedures. Keep the existing control registry and `REQUIREMENT_SQL_REGISTRY_FILE` unchanged. No manual merging is needed. The optional loader adds the fixed internal refs requirement_upstream and requirement_upstream_all in memory only; no SQL executes at config load. Table name accepts one or two simple ASCII identifiers, default dbo, and ITEMNO is mandatory. Fixed eight-column SELECT only; TLS validation enabled, no automatic downgrade. Missing/invalid explicit file or alias collision fails closed. Legacy advanced operators may use the registry fragment instead (never both); no changes to SQL-to-ES or Excel-to-SQL. Never use this setting to redirect the control connection. Both files are deployment-local and the private directory is Git-ignored.
4. Create a separate import profile using `import_profile.requirement_demo.sql_rows.v1.example.json`. It uses the eight-column Excel mapping verbatim, except format=sql_rows and no worksheet. SQL DATETIME2 is interpreted as Asia/Taipei local time and normalized to UTC, as for the existing business Excel profile.
5. Use the existing authenticated Requirement APIs: create profile, create version, approve/enable under the existing superuser gate; create a disabled SQL source using `source.requirement_demo.example.json` after replacing the profile ID. Preview through the source preview API with no uploaded file. Review three accepted rows (five for the alternative synthetic fixture) and zero rejected rows before explicitly enabling and committing. No automatic activation or scheduled execution from this setup. Use a dedicated test source/Requirement Set, never the live membership.
6. Compare the resulting canonical snapshot against the same rows exported to XLSX. SQL registry SELECT uses the full demo table, in stable ITEMNO order. For real upstream data, separately verify schema, timezone, full-snapshot versus delta policy, row and byte bounds, source-read timeout and failure handling. Never silently truncate an authoritative snapshot or interpret a failed read as an empty set.

## Go-live order

- Demo real SQL acceptance; bounded read and failure handling; refresh/import before scheduled execution with immutable snapshot binding.
- Product P2.2 source/preview/commit and schedule configuration; preserve existing Worker and authorization contracts.
- Minimal authorized control panel and scheduled Word output monitoring.
- Multi-item unattended FULL_LIVE E2E, recovery, retry policy and separate go-live authorization. ARC remains in maintenance; all #614 and deployment gates retained.

The regression exercises mapping and SQL adapter contract using synthetic DB-API rows; it is not a live SQL test, a deployment, or proof of automated report completion.

## Windows incremental package troubleshooting

SQL scripts use exact reviewed LF bytes, just like shell scripts. Git text normalization can leave a clean status even when an old Windows checkout contains CRLF. Do not disable provenance or accept an arbitrary source difference. For the reported `config/requirements/demo/create_requirement_demo.sql` mismatch, compare raw bytes with the exact reviewed Git blob; restore only when the sole difference is CRLF-to-LF normalization. Existing worktrees may need this once even after the attributes fix. Rebuild the archive after repair; a failed build can leave an older archive at the output path. Robocopy does not honor `.gitignore`: explicitly exclude the private Requirement directory and credential files from staging. Ensure the canonical three-item workbook and seed tool are included regardless of age. No live deployment acceptance is implied.

## SQL TLS and safe diagnostics

Both private JSON files accept optional JSON booleans `encrypt` (default true; false is rejected) and `trust_server_certificate` (default false). No retry or automatic fallback weakens TLS. Prefer a trusted CA in the Linux container and a matching DNS/IP SAN. Only for an explicitly authorized isolated test network, an operator may set `trust_server_certificate: true` locally; encryption remains enabled but server identity is not verified. Never use this for an untrusted network or routine production. The control registry is unchanged. Run `python -m tools.seed_requirement_demo --check-connection` before apply: reads DB name, create/alter permissions and table existence only. Failures report controlled stage, SQLSTATE and category without raw ODBC messages. A failed COMMIT may have uncertain outcome; inspect existing table read-only before retrying. Do not include private files in update archives.

## Actual adapter parity before enabling synchronization

Use a separate SQL principal with SELECT on the demo table. Create the private `requirement_source.json` using the authorized reader credentials (do not copy the seed creator's privileges into runtime). Run `python -m tools.check_requirement_demo_source`. This uses the actual SRAF adapter and SQL profile to compare all three canonical row hashes to the pinned workbook, without a control database or report execution. It does not verify the account's absence of write permissions; the operator must enforce that on SQL Server. All SQL adapter reads use 10s login / 30s driver query timeouts, 10,000 rows, 128 columns, 1 MiB canonical row, 32 MiB total canonical rows, and a stricter caller limit where supplied. Fetch one row at a time; reject overflow rather than truncate. Duplicate normalized headers fail closed. These are application retention bounds after DB-API decoding, not SQL server execution/driver allocation limits or a hard wall-clock deadline. SQL read error public contract unchanged. Empty results are not interpreted as connection failure; automatic refresh policy must separately address empty authoritative snapshots before enabling scheduling.

## Guarded refresh foundation (internal; not scheduled yet)

The existing RequirementImportService refresh_sql_source reads a single already enabled authoritative SQL source against its approved SQL profile and captures the existing base snapshot before the upstream read. No first-import bootstrap, Product-owned source mutation, API or worker activation. Invalid/empty reads fail before commit; the existing control transaction rechecks profile, source configuration, active snapshot CAS and membership before writing. Missing previous members block refresh for operator review, rather than silently deleting or using stale input. Fresh successful snapshots record each observed import; unchanged versions are reused. Future schedule binding must fence the exact fresh snapshot, handle retry/coalescing and isolate failures without changing other schedule behavior. This is not a scheduler or full live acceptance.

## Exact refreshed occurrence admission (internal candidate)

A guarded refresh returns committed snapshot/import IDs, source ID, approved profile ID/digest and source-config digest. A trusted internal caller can supply a RefreshedOccurrence to ScheduleStore.claim_due. The existing claim transaction checks the exact due identity and coalesced occurrence, locks the current source/profile/set/snapshot/import binding, verifies active approved SQL configuration, rejects Product ownership, and materializes only the expected active snapshot. Conflict (including an existing occurrence) rolls back without advancing due time; the explicit path never uses generic duplicate-race recovery. This expectation is not a cryptographic freshness attestation, and the legacy claim path is unchanged. No worker selects or constructs this expectation yet; the next stage must integrate fresh acquisition, fail-closed admission, isolated retry and rollout policy. No public API or automatic activation.

## Default-off schedule worker integration pilot

`REQUIREMENT_SCHEDULE_SQL_REFRESH_ENABLED=false` (default) retains the original worker. The explicit `true` pilot requires a configured private source file and existing control schema, approved SQL source/profile/base snapshot and authorized read-only runtime identity. Do not enable on an active deployment until separately approved and verified; all schedule-worker processes must be upgraded and use the same mode (mixed legacy workers can bypass the opt-in freshness path). No API or handoff changes. The pilot scans up to eight due schedules in keyset order, releases the scan connection, refreshes SQL outside schedule locks, and uses targeted claim with locked due/source identity and exact refresh expectation. Non-SQL sources preserve existing snapshot materialization. Recognized source-local failures are logged as safe categories and deferred without old-snapshot fallback or advancing their due; scan cursor progresses past failed candidates and wraps, so later schedules can run. A failed page returns sql_refresh_deferred (nonzero --once); continuous mode waits the existing poll interval. Control DB/invariant failure is not treated as source failure. Scan position is process-local and not a new queue or distributed backoff; cycle uses start UTC for occurrence coalescing; concurrent refresh attempts can produce extra snapshots before a rejected claim. No hard IO deadline or guarantee under persistent control DB failure. Real multi-worker, failure retry/backoff, operational provisioning and full Word E2E remain pending.

## Reviewed first SQL import API (candidate)

For a new enabled authoritative SQL source with an enabled approved SQL profile, use the existing preview endpoint with no upload. Its SQL response additionally contains profile_sha256 and source_config_sha256. Review positive accepted count, zero rejected and no errors. POST /v1/requirement-sources/{source_id}/first-sql-import with JSON containing profile_version_id, profile_sha256, source_sha256 and source_config_sha256 from that preview. Existing db_operator authorization and superuser enablement/approval remain in force. The server rereads the source; mismatch returns 409 and requires a new preview. Empty/invalid rows fail. Transaction rechecks source, profile and absence of a set under locks; no overwrite or retry-as-new after commit. A repeat returns 409; read existing set/snapshot to inspect outcome. No schedule creation, worker activation or upstream write. Existing generic import route remains unchanged for legacy operators; this is the explicit reviewed bootstrap path for the SQL pilot.

## Product browser first-import panel (candidate)

Open `/requirement-product` and follow the SRAF account link if you need to sign in. The SQL panel accepts an existing enabled SQL source ID, verifies source metadata, requests a preview, and renders counts and up to 100 classification rows as text. Only a nonempty all-new zero-error preview allows a separate confirmation and one explicit first-sql-import POST. Token/source changes invalidate the preview, and the UI consumes the review on submission even if the result is uncertain; do not retry automatically. The server independently verifies all binding digests and absent-set transaction. No DB credentials, source creation, approval, schedule mutation, polling, or upstream write in this panel. Existing setup APIs are still required for initial source/profile provisioning. Simulated browser regression is not a live screenshot or live SQL acceptance.


## Product browser draft provisioning (candidate)

Explicitly load existing source/Profile lists. The draft-only panel creates disabled Profile metadata, a separate canonical eight-column SQL mapping draft, or a disabled SQL source linked to a selected Profile and preconfigured named connection/query. Each POST requires confirmation; after any attempt, reload and reconcile before another write. No credentials, arbitrary SQL, automatic retry, approval, enablement or schedule actions. The authoritative SQL source list includes disabled sources for post-create reconciliation, with name, ID, Profile when returned, and explicit enabled/disabled/unknown status. After a lost response, inspect the refreshed list before considering any new create; no automatic deduplication or retry is implied. Only a source whose returned enabled flag is strictly true can be passed to the separate first-import preview without triggering it. The fixed mapping is tested against the checked-in SQL Profile example. Existing superuser approval and enablement APIs remain required; a reviewed exact-version approval UI is a separate follow-up. Simulated browser coverage is not live acceptance.

## Reviewed first SQL Profile approval (candidate)

The superuser review endpoint returns the actual persisted SQL authoritative mapping and recomputes its canonical digest; it does not substitute the static demo template. Select the exact Profile/version ID and review the full JSON before posting the reviewed digest to the separate approve-reviewed endpoint. Under control DB locks it requires an unchanged draft and a disabled Profile with no active version. The operation sets that exact active version but does not enable the Profile or source; a repeat or stale approval returns 409, requiring readback rather than retry. Legacy approval remains available and is not changed by this first-approval pilot. No upstream SQL, schedule or production activation is performed.

In `/requirement-product`, use the new superuser first-approval panel: load Profiles, load the selected Profile's versions, select the exact SQL version and read its actual document, then check the review confirmation. The UI consumes its review before the single approval POST, clears state on token/selection change, and requires a fresh read after success or uncertainty. Already approved/active/enabled Profiles can be inspected but are not eligible for this first-approval operation. Simulated DOM coverage is not actual browser acceptance.

## Reviewed SQL Profile enablement (candidate)

After first approval, reload the Profile and its versions, read the exact approved Active Version, and use the separate Profile-only enable confirmation. The superuser-only enable-reviewed POST binds the displayed version ID and canonical digest; the control store locks version then Profile, validates the actual persisted SQL authoritative mapping, requires approved/active/disabled state, and updates only Profile enabled metadata. A stale or repeated attempt is rejected; read back after any attempt. No SQL source enablement, schedule activation, import, upstream connection or deployment is performed by this operation. Existing legacy APIs are unchanged; this is a narrowly guarded UI path, not a universal restriction on legacy administration. Hosted and live acceptance remain pending.

## Reviewed first SQL source enablement (candidate)

After separately enabling the approved Profile, reload the source list, select a disabled SQL authoritative source, read its actual first-enablement review (superuser), inspect its named references, complete Profile mapping and review digest, and confirm once. The control-store transaction rechecks Product ownership/reservation using the existing configured schedule-schema fence, source identity/configuration, deterministic registry reference resolution, enabled/approved exact active Profile with canonical document digest, and absent Requirement Set under locks. Only the source flag changes. No upstream connection/query execution, import or schedule mutation; reload the list and use the existing first-import handoff. The digest binds persisted reference names and the reviewed Profile/source metadata, not the secret registry contents or TLS/SELECT-only attestation. Existing legacy APIs remain unchanged. Live SQL, real browser and scheduler acceptance remain pending.

## Schedule inventory Web (candidate)

The new read-only section in /requirement-product reads the existing authenticated schedule list (including low-level/non-Product schedules), filtered by enabled state and optional Set ID, with 20-row paging. Select a schedule, inspect its actual metadata and version list, then explicitly read a saved version using the store's canonical configuration validation and view timezone, recurrence, model and run policy. Separately read bounded batch pages for that schedule. No automatic requests, polling, credential persistence or write/activation controls. The separate reads are not a transactional snapshot or Worker-health proof; timestamps retain the API representation. Draft creation, guarded approval/enablement and actual scheduled report validation remain separate.

## Disabled SQL schedule draft (candidate)

Load the existing Set and source lists and select an enabled authoritative SQL source with an active snapshot. Confirm its Set, snapshot and schedule name. The new guarded draft route binds the reviewed source/snapshot to the Set under SQL locks, rejects Product-owned/reserved sources, and creates only a disabled schedule with no active version or next run. The existing create audit outbox is retained. The snapshot check is an initial review fence, not a permanent pin or runtime readiness guarantee. Reload the schedule inventory after any attempt; no automatic retry, version, approval or execution. Legacy create API is unchanged.

## Schedule recurrence version draft (candidate)

Read a disabled schedule and its saved versions, then set IANA timezone, model, run policy and daily/weekly/monthly/interval recurrence. Monthly missing dates use last_day; interval anchor requires explicit UTC offset. Confirm the payload once. The reviewed draft POST binds Set, active version (including null), disabled state and latest version number under the existing Product ownership and schedule/version locks. It inserts a draft and existing audit outbox only; a changed basis is rejected. No approval, activation, run or model-provider call. Re-read actual saved version after every attempt; existing legacy draft endpoint unchanged.

## Reviewed schedule version approval (candidate)

Choose the draft in schedule inventory and explicitly reread the actual schedule and saved version. The separate superuser approval binds the version identity/digest and previously active version, and rechecks disabled/no-due state, draft status, Product ownership and canonical persisted configuration under the existing lock order. Approval follows existing retirement and audit behavior, leaves schedule disabled with no next run. No automatic activation or execution; reload after every attempt. Legacy approval API remains unchanged.

## Reviewed SQL schedule enablement (candidate)

Select the approved Active Version and read a separate superuser enablement review. The store locks and checks the disabled schedule, exact canonical approved config, non-Product source/Set/active snapshot, enabled authoritative SQL source and active approved SQL Profile, deterministic named registry references, then returns a digest over actual reviewed metadata. The enable POST recomputes this digest under locks and sets enabled/next_run_at using the existing recurrence and audit logic. No manual run or upstream query; once a real operator enables it, the existing Worker may claim due occurrences. Snapshot is not a permanent pin. Real TLS/SELECT-only identity, registry contents, Worker health and browser acceptance are not certified; legacy API unchanged.

## Reviewed disable and rename (candidate)

Read current selected schedule and confirm separately. Superuser disable stops future automatic claims by clearing enabled and next_run_at; already materialized, dispatched or running batches are not cancelled. No upstream connectivity required to stop. DB operator rename is limited to disabled/no-due schedules. Both bind Set/name/active version and check Product ownership under existing transaction locks. Due time is deliberately not a disable CAS field because an in-progress claim can advance it. Reread after every attempt; no automatic retry. Modify recurrence using a new draft followed by separate approval and enablement. Legacy routes remain unchanged.

## Bounded batch and requirement monitoring (candidate)

From the schedule batch page select a batch, read its scoped summary and explicitly load requirement execution pages (20 rows in UI). Shows persisted version/snapshot, lifecycle timestamps, selection and execution/remote states, deadline flags, error category and recorded artifact-evidence presence. No full unbounded detail query, file paths, raw artifact hashes or download authority on these routes. Evidence presence is metadata only, not file verification. No automatic poll, retry, recovery or cancellation; separate reads are not atomic.

## Failure triage and recovery boundary (candidate)

The monitor provides fixed advisory codes for the actual stored batch/item states. A selected item in handoff_pending/submitting/pending/running/reconciling may still be under the existing lease-fenced Worker; inspect the original work, not a replacement. Terminal recovery_required or failed is not automatically eligible for retry: inspect original handoff/remote job identity, service authorization, semantic contract, deadline, persistence or artifact evidence according to the error category. Unknown or inconsistent states remain manual evidence review. A policy skip is not failure; changed_only uses last-seen version and new_or_changed uses last-successful version, so a future scheduled run is not equivalent to recovering the original one. Blocked-no-snapshot requires actual source/snapshot review, never stale fallback. Preserve schedule, batch, run item and Requirement Version IDs. Completed metadata does not validate the Word file. The UI provides no mutation, replay, reset, cancellation or new authorization; an actual recovery operation requires separately reviewed identity/lease/checkpoint/artifact semantics and operator authorization.

## Read-only SQL demo observed-batch verification (candidate)

The existing automatic operator harness starts from XLSX; do not label it SQL refresh acceptance. For an independently authorized three-item SQL demo, retain the actual before-snapshot ID, schedule/Set/source/approved profile and schedule version IDs, exact scheduled-for time and resulting batch ID. After the existing Worker runs automatically, use:

```bash
python -m operator_e2e.verify_sql_schedule_batch \
  --schedule-id SCHEDULE --batch-id BATCH --set-id SET --source-id SOURCE \
  --schedule-version-id VERSION --profile-version-id PROFILE_VERSION \
  --before-snapshot-id BEFORE_SNAPSHOT --scheduled-for '2027-01-01T08:00:00+08:00' \
  --output-dir operator_e2e/output/sql-observed-unique
```

Use the actual identifiers, not the placeholders. The existing ignored e2e.env.local must contain a valid superuser Editor bearer token (SRA_E2E_EDITOR_TOKEN) and authorized SRA_E2E_BASE_URL. Remote HTTPS certificate validation is mandatory; provide --ca-bundle for a trusted private CA. HTTP is loopback only; no redirect, login, automatic retry or proxy environment use. Existing output path is rejected; failed artifact checks may leave partial local evidence but no PASS receipt. Verify exact persisted scheduled occurrence, new committed SQL import/snapshot identity and worker actor marker, three accepted rows, exact selected membership/version pairs, three distinct completed remote jobs and downloaded DOCX integrity/hash via existing authorized artifact GET. Evidence is retrospective, not proof of exclusive automatic causation, prior active state, source parity, strict SQL permissions, trusted release, real provider quality, worker history or FULL_LIVE. Do not run against unauthorized live sources; the tool has no control-plane mutations and does not stop an enabled schedule.

## SQL reviewed enablement configuration fence

The reviewed SQL schedule enable-review and enable-reviewed routes now require the API process to have REQUIREMENT_SCHEDULE_SQL_REFRESH_ENABLED=true and a nonempty REQUIREMENT_SOURCE_CONFIG_FILE, matching the schedule Worker pilot's explicit configuration prerequisites. Otherwise return 409 before store review/activation. The review adds api_refresh_configured=true, which is only an API-process declaration, not part of the persisted configuration digest or proof of a running Worker. It does not change legacy schedule APIs or default-off Worker behavior. Independently confirm every actual schedule Worker is upgraded and configured consistently, with the same authorized private source and control registry, before any enablement. An old/mixed/default-off Worker could still claim stale data; do not enable until that operational gate passes. Stop remains available even when refresh configuration is missing. No automatic configuration change or restart.

## Strict demo reader preflight

For the authorized dedicated demo reader, use `python -m tools.check_requirement_demo_source --config config/requirements/private/requirement_source.json --strict-reader`. The strict option first rejects certificate bypass before any connection. With the same private configuration, it performs bounded read-only SQL Server effective-permission metadata checks at server/database/dbo schema/fixed demo object scopes using sys.fn_my_permissions, then runs the unchanged canonical three-row adapter parity check. Conservative allowlists accept only expected connection/public metadata rights and object SELECT; broad database/schema SELECT, DDL/DML, unknown/missing evidence fail. See Microsoft SQL Server sys.fn_my_permissions documentation: https://learn.microsoft.com/en-us/sql/relational-databases/system-functions/sys-fn-my-permissions-transact-sql. No permission modification, write probe, control DB or model call. The screen is scoped and point-in-time; separate DBA review of all grants/roles, other objects/databases, ownership chains/impersonation, actual Worker identity and trusted certificate deployment remain mandatory. Some deployments may have extra harmless permissions and fail conservatively; do not weaken the screen to force PASS. Existing non-strict parity command is unchanged.

## Managed same-host Worker startup mode observation

A continuous schedule-worker publishes a private local startup marker after actual store/importer initialization, recording only boot/process identity and actual sql_refresh or legacy_snapshot mode. One-shot --once never publishes it. The reviewed SQL enable endpoints require the existing launcher-managed worker identity, matching current boot/PID/start tick, safe bounded marker and actual refresh mode; unavailable, old, mismatched or default-off worker returns 409 before review/activation. The API response adds local_worker_refresh_observed=true. This intentionally limits the reviewed Web path to the supported same-host Linux launcher; remote-only/custom worker arrangements must be independently designed, not silently accepted. No secret, path, PID or raw OS error is returned to the UI. Exclude the local marker from packages. This is startup observation, not heartbeat, process-code attestation, source config equality, cross-host inventory or lease proof. Independently confirm all other workers are absent or upgraded consistently; an old mixed worker can still use legacy claim. Marker publication failure logs a fixed safe category and leaves existing worker behavior unchanged; reviewed enable remains blocked. No auto restart, activation or legacy API change.

## Current integrated SQL demo test sequence (after #838)

Only on a separately authorized isolated deployment: first establish trusted package inventory, strict reader parity and independent DBA/Worker identity checks. Provision the dedicated SQL Profile/source and import three canonical rows through the reviewed Web path. Create a new disabled standalone schedule, choose all_active, actual configured model and approved version. Do not enable yet. Capture the actual before-state:

```bash
mkdir -p sraf-acceptance-results
python -m operator_e2e.capture_sql_schedule_baseline \
  --schedule-id ACTUAL_SCHEDULE --source-id ACTUAL_SOURCE \
  --expected-model ACTUAL_MODEL \
  --output sraf-acceptance-results/sql-demo-baseline-unique.json
```

The same existing ignored e2e.env.local bearer/base URL settings and optional --ca-bundle apply. GET-only; verifies review gate including local Worker startup mode, pinned named refs, disabled and unused schedule, matching committed initial snapshot/import, three pinned external IDs without deadlines, and repeats run-history/review observations. Does not assert exact row content parity (run strict reader parity separately), continuous state, exclusive causation, trusted package or live readiness. Retain the receipt locally; no token, raw source content or credentials. After explicit independent authorization use Web reviewed enablement and record actual server next_run_at. Wait for automatic scheduled batch (no --once, manual run, or retry); observe individual results, disable future claims using reviewed stop, and run verify_sql_schedule_batch with the captured before_snapshot_id and actual occurrence/batch. Do not cancel existing work; ensure no further claims before final evidence. A PASS baseline or observed batch is not FULL_LIVE. Missing evidence, drift, extra batch, stale source, failure or uncertain operation stops acceptance pending independent review.

## Bind final observed demo verification to the saved baseline

Add `--baseline sraf-acceptance-results/sql-demo-baseline-unique.json` to the existing observed-batch verifier after the authorized run and reviewed stop. This stricter opt-in mode requires the exact baseline identities, later scheduled occurrence, unchanged approved model/config, worker actor markers, identical source fingerprint and exact three before/after member versions (the fixed unchanged demo), and exactly one completed scheduled batch with schedule disabled/no next due. Rechecks stop and bounded run history after actual DOCX verification. Records SHA-256 of the supplied baseline bytes; not a signature or independent attestation. Receipt scope OBSERVED_STOPPED_UNCHANGED_DEMO remains retrospective and never FULL_LIVE. If the demo source intentionally changes, this strict unchanged-demo mode fails; do not modify a real source to make it pass. Existing standalone verifier remains available with its narrower scope. No enable, disable, run, replay or reset is performed by either mode.

## Simplified final verifier input (candidate)

After the authorized run and reviewed stop, use the saved baseline and **actual server next_run_at recorded at enablement**, with its explicit UTC offset:

```bash
python -m operator_e2e.verify_sql_schedule_batch \
  --discover-batch --baseline sraf-acceptance-results/sql-demo-baseline-unique.json \
  --scheduled-for 'ACTUAL_SERVER_OCCURRENCE_WITH_OFFSET' \
  --output-dir sraf-acceptance-results/sql-demo-observed-unique
```

No manual ID transcription. Only the exact saved schedule/Set/version is read; a bounded two-row history must contain exactly one completed scheduled batch matching the recorded time. This does not choose the latest batch or infer a due time, poll, stop or execute anything. Existing full verification rechecks the same batch, identities, source and DOCX evidence, and the stopped single-run condition before and after download. Explicit-ID mode remains compatible; discovery rejects mixed ID arguments. A second run or mismatched occurrence fails closed; do not change the expected time merely to force PASS.

## Operator-directed upstream compatibility and shared Web login

For externally administered upstream SQL, ordinary functional acceptance uses the existing encrypted SELECT and canonical parity probe without --strict-reader. An explicit local trust_server_certificate=true is supported on the authorized managed network if the deployment's security policy permits it; this does not authenticate the SQL server. No automatic fallback. Strict certificate/effective-permission screening remains an optional independent security assessment; record FAIL or NOT_RUN rather than claim strict acceptance. No upstream certificate administration is required for ordinary functionality. Preserve local credential protection, read-only query contract, source failure isolation and all control-plane and schedule gates. This supersedes earlier mandatory strict-reader language for ordinary functional acceptance, not any formal security policy. Actual operator #840 three-row parity PASS and bootstrap settings PASS; strict TLS failed on self-signed certificate.

The Requirement and Report pages reuse the existing same-origin Editor session (validated by /v1/auth/me), show the username and role in the header, and use the existing logout. No manual bearer entry, second identity store, or changes to backend authorization. Login only if no verified session; switching accounts invalidates local review state. Hosted regression is not actual browser proof; recheck the live pages after an authorized update.

## Requirement workspace (candidate)

The initial workspace shows SQL source inventory and saved imported requirement titles/content. The default filter hides disabled/unknown sources; enabling the filter does not imply legacy or test status. Select a source and explicitly read its saved active snapshot; if no Set exists, proceed to the setup workspace, not a fabricated live preview. The snapshot read uses existing authenticated GET routes and displays 20 items per client page; the existing endpoint returns the complete snapshot, not server-side paging. It is a point-in-time observation of saved data, not live SQL freshness. Existing source setup, schedule management, execution history and advanced upload preview are separate workspace panels with the same explicit mutation confirmations. No deletion, automatic import or activation. HTTP consent is aligned and hidden after authenticated login; the existing transport warning remains required for new plaintext LAN login.

## Finding a source for its first SQL import

In the source inventory, use the import-status filter to find sources without an active snapshot. An enabled authoritative SQL source with no registered Requirement Set shows a shortcut to the first-import form. The shortcut fills in the source ID and clears any previous preview and confirmation. Run the preview and confirm the import explicitly in that form. For new sources, expand the draft and Profile approval sections to follow the setup steps in order.

## Requirement package table
The saved item workspace includes SQL and file/Excel sources, with source type and enabled-state filters. Select by saved package name, source type and status; view the current active snapshot's item number, title, complete content, update time and deadline in a 20-row client-paged table. It does not read the upstream source or alter data. E2E historical uploads are discoverable via the file-source filter; names are not proof of test origin, and no history is deleted. Existing full-snapshot endpoint is not server-paginated.

To check a source's schedule dependencies, select the source and choose **查詢關聯排程**. The authenticated read verifies the source's Requirement Set, then displays one matching schedule, with enabled schedules checked first. An empty result reflects the current lookup. Connection, scope or response errors display an unconfirmed state. Use the schedule inventory for the full list and run history.

## Immediate SQL preview
Use the source workspace's explicit 即時 SQL 預覽（不匯入） button for an enabled SQL source with an approved active SQL Profile and db_operator privileges. It reads the configured named query through the existing bounded adapter, normalizes and returns at most 100 complete accepted rows within a 256 KiB item budget. Counts describe the acquired input; if errors or truncation are indicated, do not interpret the table as complete. The saved snapshot and immediate preview are separate modes. No import run, snapshot, or schedule is created. Hosted tests use synthetic input; real operator SQL/browser test remains necessary.

## Source inventory empty-state and verified-login load (candidate)
After successful shared login, the Requirement workspace requests its existing authenticated source and Set lists. Manual reload remains available. Successful empty SQL inventory, hidden/filter-excluded rows, expired session, denied access and failed reads have separate messages. A successful inventory with no registered SQL source can open the existing setup tab without any mutation. An upstream table or local registry file alone does not create a control-plane source/Profile/Set; no automatic registration or schedule activation. Real browser evidence remains pending.

## Guided SQL setup (candidate)
The setup workspace now offers a single next-action panel: enter the source/package name and select the existing Profile if creating a source. A registered source uses its persisted Profile ID and named connection/query by default. Advanced references can be inspected or supplied explicitly. Read current metadata, show the canonical eight fields in a table, and use existing draft, digest-bound approval, enablement and first-import endpoints. Each mutation needs a separate explicit confirmation; successful responses are reconciled with new GETs; uncertain/failed results stop and require manual readback. Exact-name ambiguity, nonstandard existing mappings, identity mismatch and existing incomplete Sets stop; no automatic retries, old profile overwrite or schedule creation. This is not an atomic multi-resource transaction and does not prevent independently concurrent same-name creations; duplicates detected on readback stop the wizard. Existing advanced panels remain available. SQL POST preview adds bounded sql_content_preview from the same acquired normalized candidate and existing source digest (100 complete rows / 256 KiB); guided import requires complete, nonempty all-new zero-error content and the existing exact reviewed digest. For larger inputs use separate reviewed advanced workflow. No full live SQL or real browser acceptance until operator evidence.

The guided panel reads enabled mappings through a separate db_operator-accessible active-mapping GET, limited to the exact enabled, approved SQL version with digest validation and active-pointer reobservation. Draft review and all approval/enable mutations retain superuser gates. Reads are not atomic or a replacement for the mutation-time fences. An operator can resume after the superuser enables the mapping/source.


## SRAF sign-in and inventory labels

Open **報告任務進度** or **需求任務與執行紀錄**. The page checks the existing same-origin SRAF session and shows the verified account and role. When sign-in is needed, follow **前往 SRAF 登入** and use the return link after sign-in. Non-loopback HTTP requires an explicit acknowledgement in the current tab before credentials or a previously shared bearer are sent. An expired bearer is cleared; sign in again to resume. A role denial leaves the session available for operations that role can perform.

In **新增及設定來源**, select the registered Profile or let the wizard use the source's saved Profile. If the source and its default Profile name are both unused, the wizard offers a disabled Profile and shows the standard mapping before any write. For saved mappings, the table comes from the reviewed version. Open the mapping disclosure for canonical JSON, version ID and digest. After a committed first import, the wizard verifies the active snapshot and offers **回到要項列表** and **前往報告排程**. Opening either page performs zero schedule mutations.

Open **查看來源與要項包管理表** to see origin, enablement and import status together. The **溯源標籤** filter can select formal, test or unknown separately for a source or saved package. A source label does not carry over to later imports or its current package.

Only the deployment owner can supply attestations, by maintaining a service-readable local file outside version control. Set `REQUIREMENT_INVENTORY_ATTESTATIONS_FILE` to the file's path in the API process environment. Keep the referenced review records available for independent audit. For a test source, the referenced record must substantiate its provisioning as a fixture and establish the exact persisted definition. For a test package, the referenced receipt must identify the committed source, Set and snapshot from the test. Formal inventory entries require an equivalent deployment approval record. A display name, enabled flag or SQL reference alone supplies no evidence. Re-verify source attestations if named references are repointed in their private registry.

An attestation file has this shape. Angle-bracketed values below are placeholders; `evidence_ref` is the local review or receipt identifier.

```json
{
  "version": 1,
  "sources": [
    {
      "source_id": "<source-id>",
      "definition_sha256": "<64 lowercase hex characters>",
      "classification": "production",
      "evidence_ref": "<change-record-id>"
    }
  ],
  "packages": [
    {
      "source_id": "<source-id>",
      "requirement_set_id": "<set-id>",
      "snapshot_id": "<active-snapshot-id>",
      "classification": "test",
      "evidence_ref": "<fixture-receipt-id>"
    }
  ]
}
```

For the source digest, apply `source_definition_sha256` from `sra_api.services.requirement_inventory_provenance` to the authorized GET source response. The function hashes the stored type, mode, source configuration and Profile ID. Use the existing authenticated inventory to obtain the exact identifiers. An absent, invalid, ambiguous, stale or unconfigured attestation displays **未知** for the affected records. The API exposes only the label. These labels support display and filtering. They confer no scheduling, archiving or data-operation permissions.

## #858 期限感知 Demo v2

新版維持 v1 工作簿、歷史來源與驗收證據。期限政策、隔離部署前置檢查、v2 專屬建表、實際查詢讀回、快照回讀、只讀 baseline 與 DOCX 最終驗證見 [SQL Demo v2 實機驗收](requirement-deadline-acceptance.md)。
