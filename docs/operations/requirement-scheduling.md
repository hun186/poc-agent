# Requirement scheduling control plane (Phase 1C-A)

Phase 1C-A provides the `sra_schedule` SQL Server control plane, structured `daily`, `weekly`, `monthly`, and elapsed-duration `interval` recurrence, and `coalesce_latest` for downtime while a schedule remains enabled. Disable is an intentional pause and clears `next_run_at`; re-enable starts strictly after server transaction UTC.

## Deployment settings

For the core agent, leave `REQUIREMENT_PIPELINE_ENABLED` and `REQUIREMENT_SCHEDULER_ENABLED` unset or `false`. The launcher skips Requirement SQL configuration and both workers. Login, OpenWebUI, ES/LLM retrieval and Word reports use the existing core configuration and local JSON, SQLite and files. The existing Excel→SQL and SQL→ES text jobs use their own configuration and can run independently.

To use Requirement management, set `REQUIREMENT_PIPELINE_ENABLED=true` and copy `config/requirements/sql_registry.example.json` to the ignored `config/requirements/sql_registry.json` (or set `REQUIREMENT_SQL_REGISTRY_FILE`). Fill the `requirement_control` entry with the SRAF-owned database and account. Set `REQUIREMENT_SCHEDULER_ENABLED=true` when using automated reports. The launcher provisions the scoped Handoff key using the existing local state. Existing installations with the scheduler flag enabled keep that startup path.

The control account owns the required DDL/DML in the `sra_requirement` and `sra_schedule` control schemas. You can use an existing SRAF-owned database on the same SQL Server. The schema names and control connection ref can be overridden with `REQUIREMENT_DB_SCHEMA`, `REQUIREMENT_SCHEDULE_DB_SCHEMA` and `REQUIREMENT_CONTROL_DB_CONNECTION`. Existing schema validation and transactional migrations apply, including validation of the published schema version.

For external SQL import, set `REQUIREMENT_SOURCE_CONFIG_FILE` to a private copy of `config/requirements/requirement_source.example.json`. Set `table_name` to the existing `schema.table` or `schema.View` and use an account with `SELECT` on that object. The reader selects the mapped columns and keeps the existing row and timeout limits. Keep that account separate from the control login. `tools/seed_requirement_demo.py` is a separate, explicitly invoked PoC data preparation tool. Import, refresh and normal startup perform no seed operation. Automatic source refresh uses the existing `REQUIREMENT_SCHEDULE_SQL_REFRESH_ENABLED=true` setting and reviewed enablement requirements.

Authenticated readers may inspect schedules. `db_operator` creates disabled schedules, renames disabled metadata, and creates immutable draft versions. `superuser` approves/activates versions and enables/disables automation. Successful lifecycle mutations enqueue immutable evidence in the same SQL transaction; the bounded projector forwards it to the canonical JSONL audit sink at least once. Projection uses the outbox creation instant as `ts`, and both success and failure delivery updates compare-and-set only pending rows. Authorization denial continues to use the canonical direct audit path.

SQL and filesystem writes are not atomic, and JSONL delivery is not exactly once. A sink failure after SQL commit leaves the domain mutation and outbox row committed and pending; retries preserve the stable event ID and lifecycle timestamp.

The repository launcher is the single operator-facing startup command:

```bash
./run_sra_api.sh
```

The launcher runs the core API in the foreground and starts the optional `schedule-worker` and `handoff-worker` after the API's control store is ready. Both workers initialize before managed dispatch opens. The Report Job Worker stays in the API process. Core API exit shuts down the managed workers. If either optional worker exits, the launcher closes scheduling admission, stops the peer, reports the failure in the launcher and worker logs, and leaves the core API running. Correct the cause and use the same launcher to restart. Previously accepted Report Jobs and durable SQL intents retain their existing recovery semantics.

`/healthz` reports core liveness. Requirement APIs return HTTP 503 while disabled or unavailable. Inspect `SRA-API_output.txt` for `requirement_control_*` initialization errors and `requirement_source_config_*` source configuration errors. External read failures appear as `sql_read_error`. The refresh worker defers the affected occurrence without dispatching from an older snapshot. The same-launch worker check applies to this launcher and leaves existing leases, authorization, version fences and #853/#856 restrictions in force.

`schedule-worker` only initializes and validates `ScheduleStore`, then calls its
existing due-claim boundary. It performs no HTTP, Report Job, Agent,
Elasticsearch, rendering, artifact, or handoff work. `handoff-worker` remains
the independent execution-side coordinator process supervised by the launcher.

## Shared sign-in and scheduled Word

For an HTTP-only deployment on a trusted LAN, the deployment owner can set `SRAF_TRUSTED_LAN_HTTP=true`. The shared sign-in and account pages then use the normal login flow without the HTTP confirmation. The default keeps confirmation on other non-loopback HTTP deployments. HTTPS and loopback behavior stay the same. HTTP carries credentials without transport encryption.

Readers can open **執行紀錄**, choose a schedule and download **下載 Word** next to a completed item. Stopped schedules retain their historical results. The download uses the schedule's existing read access and checks the exact batch, item, Handoff submission, completed Report Job and saved artifact digest on each request. It applies to scheduled Word only. Private and adaptive Report Job access and schedule management roles retain their existing rules.

The history lists reports with file and metadata checks. The download verifies that the bytes match the stored digest and a readable Word package. The interface distinguishes reports that were never produced, missing or invalid files and denied access. Core-only installations show that Requirement SQL or scheduling is unconfigured, and an enabled service outage shows it is unavailable.

## Schedule worker configuration and behavior

`REQUIREMENT_SCHEDULE_WORKER_POLL_INTERVAL` is the schedule worker's only new
setting. It defaults to `2.0` seconds and must be a finite float in the inclusive
range `0.1` through `300.0`. Invalid values fail startup before registry/store
construction. Do not substitute `REQUIREMENT_HANDOFF_POLL_INTERVAL`.

Claims always use the non-configurable system actor
`requirement-schedule-worker`. The normal worker claims at most one occurrence
per outer iteration. A successful claim may proceed to the next iteration;
no-due and safe `persistence_error` outcomes wait interruptibly for the poll
interval. Other invariant failures are fatal so the supervisor can alert and
restart. Logs expose only safe categories and must not contain SQL errors,
connection strings, credentials, headers, or tracebacks.

For a deterministic startup/operator diagnostic, run:

```bash
python -m requirement_scheduler schedule-worker --once
```

`--once` initializes the store, obtains one aware UTC time, performs exactly one
claim, and exits without waiting or retrying. No due item and one successful
claim both exit zero. Configuration, initialization, `persistence_error`, and
unexpected failures exit nonzero.

SIGTERM and KeyboardInterrupt set the schedule worker stop event. An in-flight
claim is allowed to finish its current SQL transaction; it is never
force-cancelled. All idle/retry waits use the interruptible stop event.

## Live acceptance gate

Live/deployment acceptance requires **separate authorization** and must not be
self-run as part of repository verification. The authorized sequence is:

```text
import >= 3 active Requirements
→ approved/enabled schedule
→ wait for next_run_at
→ schedule-worker automatically materializes ONE scheduled Batch Run
→ 3 selected Run Items
→ handoff-worker automatically submits them
→ 3 Report Jobs → 3 DOCX → automatic reconciliation
→ Batch completed; success_count = 3; failure_count = 0
```

Do not use a manual schedule trigger or manually invoke a coordinator
`run_once()` during that acceptance. Phase 1C live SQL Server acceptance remains
**NOT EXECUTED** in repository-only environments without explicit authorization.
