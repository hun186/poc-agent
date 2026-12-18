import json
from urllib.parse import urlsplit

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
import requests

from api.routers.editor_dependencies import current_user
from api.services.auth_store import AuthUser
from api.services.report_job_store import ReportJobStore
from api.services.report_job_worker import ReportJobWorker
from requirement_scheduler import legacy_report_job_gateway, store as schedule_store_module
from requirement_scheduler.config import RequirementHandoffConfig
from requirement_scheduler.execution import ExecutionFailure, build_execution_manifest
from requirement_scheduler.handoff import RequirementHandoffService, prepared_handoff
from requirement_scheduler.models import (
    COMMON_INSTRUCTION_BLOCKED, RecurrenceSpec, RunPolicy, ScheduleVersionCreate, TriggerIdentity,
)
from requirement_scheduler.reconciliation import RequirementReconciler
from requirement_scheduler.service import ScheduleService
from requirement_scheduler.store import ScheduleStore
from sra_api.routers import report_jobs, requirement_schedules
from tests.requirement_handoff_stateful_dbapi import NOW, StatefulDatabase, initial_state, lease
from tests.requirement_test_support import ScriptedConnection, ScriptedRegistry
from tests.security_test_utils import bearer
from tests.test_requirement_handoff_manifest import source
from tests.test_requirement_schedule_transactions import TxConnection, Registry, version_columns

RECURRENCE = {"kind": "daily", "local_time": "12:00:00"}
FIRST = "請使用慧雲資料庫"
SECOND = "請使用另一個資料庫"
V1_CONFIG = '{"model":"approved-model","recurrence":{"kind":"daily","local_time":"12:00:00"},"run_policy":"all_active","schema_version":1,"timezone":"UTC"}'
V1_CONFIG_DIGEST = "77e5db5cd84f980eeb35bcf30fe99fe64e98ee73ee5aa252fb8a6f8a4db7790d"
V1_SUBMISSION = "rhsub_d80dd64e5b2ce16631f8d1ecc4d294c0855cebef77690833"
V1_MANIFEST = (
    '{"contract_version":1,"execution_input":{"logical_filename":"requirement-req-1-v2.docx",'
    '"output_contract":"docx_v1","resolved_model":"m","resolved_prompt":"內容"},'
    '"execution_policy":{"deadline_at":"2026-01-01T00:00:00Z",'
    f'"legacy_session_id":"requirement-handoff:{V1_SUBMISSION}"'
    '},"source_identity":{"batch_run_id":"b","requirement_id":"req/1","requirement_version_id":"rv",'
    '"requirement_version_number":2,"run_item_id":"i","schedule_id":"s","schedule_version_id":"sv",'
    '"snapshot_id":"snap"},"workflow_id":"report_v1"}'
)


def config(instruction=None):
    return ScheduleVersionCreate("UTC", RecurrenceSpec.validate(RECURRENCE),
                                 RunPolicy.ALL_ACTIVE, "approved-model", instruction)


@pytest.mark.parametrize("instruction", [None, "", " \t\r\n　 "])
def test_legacy_config_and_manifest_match_the_base_commit_byte_for_byte(instruction):
    # Golden bytes and digests from the base implementation before #853.
    schedule_config = config(instruction)
    assert ScheduleStore.canonical_config(schedule_config) == (V1_CONFIG, V1_CONFIG_DIGEST)
    manifest = build_execution_manifest(source(), schedule_config=schedule_config,
                                        schedule_config_sha256=V1_CONFIG_DIGEST)
    prepared = prepared_handoff("i", manifest)
    assert prepared.semantic_manifest_json == V1_MANIFEST
    assert prepared.semantic_fingerprint == "4a979825ed1972d9141cefd83a661a03a082de439789cef3dcfa1b9f14bdeb45"
    assert prepared.submission_id == V1_SUBMISSION


@pytest.mark.parametrize("instruction", [4, False, b"abc", [], "字" * 2001, "\0text", "\ud800"])
def test_instruction_has_strict_type_length_and_unicode_contract(instruction):
    with pytest.raises(ValueError, match="^schedule_common_instruction_invalid$"):
        config(instruction)


def test_schema_two_is_canonical_digest_bound_and_unreadable_by_legacy_recurrence_reader():
    schedule_config = config("  " + FIRST + "\n下一行　")
    encoded, digest = ScheduleStore.canonical_config(schedule_config)
    assert schedule_config.common_instruction == FIRST + "\n下一行"
    assert len(config("字" * 2000).common_instruction) == 2000
    assert ScheduleStore._validate_persisted_config("UTC", encoded, "all_active", "approved-model", digest) == schedule_config
    assert digest != ScheduleStore.canonical_config(config(SECOND))[1]
    document = json.loads(encoded)
    assert document["schema_version"] == 2
    # Old claim extracted a flat recurrence without checking the config digest.
    with pytest.raises(ValueError, match="recurrence_invalid"):
        RecurrenceSpec.validate(document.get("recurrence", document))
    for raw, persisted_digest in ((encoded.replace(FIRST, SECOND), digest),
                                  (encoded, V1_CONFIG_DIGEST), (encoded, None),
                                  (encoded.replace('"schema_version":2', '"schema_version":3'), digest)):
        with pytest.raises(ValueError, match="^recurrence_invalid$"):
            ScheduleStore._validate_persisted_config("UTC", raw, "all_active", "approved-model", persisted_digest)


def test_api_creates_reads_and_refuses_to_activate_the_exact_draft(monkeypatch):
    encoded, digest = ScheduleStore.canonical_config(config(FIRST))
    create = ScriptedConnection(one=[None, None, ("s", "set", False, None), (1,)])
    approve = ScriptedConnection(one=[None, None, (False, None, None),
                                     (1, "draft", "UTC", encoded, "all_active", "approved-model", digest)])
    store = ScheduleStore(ScriptedRegistry(create, approve), "control")
    monkeypatch.setattr(store, "_drain_best_effort", lambda: None)
    api = FastAPI()
    api.include_router(requirement_schedules.router)
    api.dependency_overrides[requirement_schedules.schedule_service] = lambda: ScheduleService(store)
    api.dependency_overrides[current_user] = lambda: AuthUser(username="u", role="superuser", status="active")
    client = TestClient(api)
    path = "/v1/requirement-schedules/s/versions"
    body = dict(timezone="UTC", recurrence=RECURRENCE, run_policy="all_active", model="approved-model",
                requirement_set_id="set", expected_active_version_id=None, latest_version_number=0)
    for invalid in (True, 1, {"text": FIRST}, "字" * 2001):
        assert client.post(path + "/drafts", json={**body, "common_instruction": invalid}).status_code == 422
    created = client.post(path + "/drafts", json={**body, "common_instruction": " " + FIRST + " "})
    assert created.status_code == 201
    draft = created.json()
    assert draft["common_instruction"] == FIRST and draft["config_schema_version"] == 2
    assert draft["activation_blocked_reason"] == COMMON_INSTRUCTION_BLOCKED
    assert draft["status"] == "draft" and draft["config_sha256"] == digest
    _, inserted = next((sql, params) for sql, params in create.cursor_value.calls
                       if sql.startswith("INSERT") and "requirement_schedule_versions" in sql)
    assert inserted[4] == encoded and inserted[7] == digest
    version = dict(draft, recurrence_json=inserted[4])
    monkeypatch.setattr(store, "_query", lambda *_: [version])
    assert client.get(path + "/" + draft["schedule_version_id"]).json() == {
        key: value for key, value in draft.items() if key not in {"created_by", "created_at"}
    }
    blocked = client.post(path + "/" + draft["schedule_version_id"] + "/approve-reviewed",
                          json={"config_sha256": digest, "expected_active_version_id": None})
    assert blocked.status_code == 409 and blocked.json()["detail"]["code"] == COMMON_INSTRUCTION_BLOCKED
    assert create.commits == 1 and approve.commits == 0 and approve.rollbacks == 1
    assert all(not sql.startswith("UPDATE") for sql, _ in approve.cursor_value.calls)


@pytest.mark.parametrize("operation", ["legacy-approve", "enable", "review-enable", "manual", "scheduled"])
def test_store_blocks_schema_two_before_any_writes_even_if_presented_as_active(operation):
    encoded, digest = ScheduleStore.canonical_config(config(FIRST))
    active = ("approved", "UTC", encoded, "all_active", "approved-model", digest)
    cases = {
        "legacy-approve": [("sv",), (True, "old", NOW), (2, "draft", *active[1:])],
        "enable": [(False, "sv", None), active],
        "review-enable": [None, None, ("s", "name", "set", False, "sv", None), ("sv", 2, *active)],
        "manual": [("sv",), ("all_active", "approved", "UTC", encoded, "approved-model", digest)],
        "scheduled": [("s", "sv", NOW, "UTC", encoded, "all_active", "approved-model", digest)],
    }
    connection = ScriptedConnection(one=cases[operation])
    store = ScheduleStore(ScriptedRegistry(connection), "control")
    actions = {
        "legacy-approve": lambda: store.approve_version(schedule_id="s", version_number=2, actor="u", now_utc=NOW),
        "enable": lambda: store.set_enabled(schedule_id="s", enabled=True, actor="u", now_utc=NOW),
        "review-enable": lambda: store.review_sql_schedule_enable("s"),
        "manual": lambda: store.materialize_run(schedule_id="s", trigger=TriggerIdentity("manual", trigger_request_id="m"),
                                               now_utc=NOW, actor="u"),
        "scheduled": lambda: store.claim_due(now_utc=NOW, actor="worker"),
    }
    with pytest.raises(ValueError, match=COMMON_INSTRUCTION_BLOCKED):
        actions[operation]()
    assert connection.commits == 0 and connection.rollbacks == 1
    assert all(not sql.startswith(("INSERT", "UPDATE", "MERGE")) for sql, _ in connection.cursor_value.calls)


def _state_with_instruction(instruction=FIRST):
    state = initial_state()
    state["schedule_versions"][("schedule-1", "sv-1")] = ScheduleStore.canonical_config(config(instruction))
    return state


def test_handoff_prepare_and_replay_gateway_gate_precede_external_io(tmp_path):
    db = StatefulDatabase(_state_with_instruction())
    store = ScheduleStore(db, "control")
    with pytest.raises(ValueError, match=COMMON_INSTRUCTION_BLOCKED):
        store.prepare_next_handoff(lease=lease(), output_root_fingerprint="a" * 64)
    assert db.state["submission"] is None and db.state["run"]["root"] is None
    schedule_config = config(FIRST)
    manifest = build_execution_manifest(source(), schedule_config=schedule_config,
                                        schedule_config_sha256=ScheduleStore.canonical_config(schedule_config)[1])
    gateway = legacy_report_job_gateway.LegacyReportJobGateway(RequirementHandoffConfig(
        "https://reports.test", "scheduler", lambda _: pytest.fail("credentials read before gate"), tmp_path))
    with pytest.raises(ExecutionFailure, match=COMMON_INSTRUCTION_BLOCKED):
        gateway.submit(manifest, idempotency_key=V1_SUBMISSION)


def test_prepare_uses_frozen_schedule_version_through_switch_and_replays_only_exact_bytes(monkeypatch):
    # Open the gate only in this process to test the eventual supported deployment path.
    monkeypatch.setattr(schedule_store_module, "require_runnable_config_version", lambda _: None)
    db = StatefulDatabase(_state_with_instruction())
    store = ScheduleStore(db, "control")
    first = store.prepare_next_handoff(lease=lease(), output_root_fingerprint="a" * 64)
    db.state["schedule_versions"][("schedule-1", "sv-2")] = ScheduleStore.canonical_config(config(SECOND))
    db.state["active_schedule_version"] = "sv-2"
    db.state["item"]["state"] = "handoff_pending"
    replay = store.prepare_next_handoff(lease=lease(), output_root_fingerprint="a" * 64)
    assert replay == first
    assert first.manifest.contract_version == 2
    assert first.manifest.source_identity["schedule_config_sha256"] == db.state["schedule_versions"][("schedule-1", "sv-1")][1]
    assert first.manifest.execution_input["resolved_prompt"] == FIRST + "\n\nprivate requirement prompt"
    assert first.manifest.source_identity["requirement_version_id"] == "rv-1"
    for schedule_id, version_id in (("schedule-1", "sv-2"), ("schedule-2", "sv-3")):
        state = _state_with_instruction()
        state["schedule_versions"][(schedule_id, version_id)] = ScheduleStore.canonical_config(config(SECOND))
        state["run"].update(schedule_id=schedule_id, schedule_version_id=version_id)
        state["item"]["run_item_id"] = "item-" + version_id
        switched = ScheduleStore(StatefulDatabase(state), "control").prepare_next_handoff(
            lease=lease(), output_root_fingerprint="a" * 64)
        assert switched.manifest.execution_input["resolved_prompt"] == SECOND + "\n\nprivate requirement prompt"
        assert switched.semantic_fingerprint != first.semantic_fingerprint
        assert switched.submission_id != first.submission_id
    db.state["submission"]["fingerprint"] = "0" * 64
    with pytest.raises(RuntimeError, match="submission_semantic_drift"):
        store.list_unfinished_handoffs(lease=lease(), limit=1)


@pytest.mark.parametrize(("policy", "reason"), [
    (RunPolicy.ALL_ACTIVE, "all_active"),
    (RunPolicy.NEW_OR_CHANGED, "unchanged_since_success"),
    (RunPolicy.CHANGED_ONLY, "unchanged_since_seen"),
])
def test_instruction_edit_alone_preserves_requirement_checkpoint_policy(monkeypatch, policy, reason):
    monkeypatch.setattr(schedule_store_module, "require_runnable_config_version", lambda _: None)

    class ApprovedVersion(TxConnection):
        def execute(self, sql, *params):
            super().execute(sql, *params)
            if "SELECT run_policy,status" in sql:
                self.current = (policy.value, "approved", *version_columns(policy, SECOND))
            return self

    connection = ApprovedVersion(checkpoints={"internal-1": ("rv-2", 2, "rv-2", 2)}, deadline=None)
    run = ScheduleStore(Registry([connection]), "control").materialize_run(
        schedule_id="s", trigger=TriggerIdentity("manual", trigger_request_id="m"), now_utc=NOW, actor="u")
    assert run.items[0]["selection_reason"] == reason
    assert run.run["selected_count"] == int(policy is RunPolicy.ALL_ACTIVE)


def test_lost_response_reconcile_delivers_full_instruction_to_the_agent_router(tmp_path, monkeypatch):
    monkeypatch.setattr(schedule_store_module, "require_runnable_config_version", lambda _: None)
    monkeypatch.setattr(legacy_report_job_gateway, "require_runnable_config_version", lambda _: None)
    instruction = FIRST + "\n另請保留　兩個  空格。" + "字" * 1700
    expected = instruction + "\n\nprivate requirement prompt"
    control = ScheduleStore(StatefulDatabase(_state_with_instruction(instruction)), "control")
    report_store = ReportJobStore(tmp_path / "jobs.db")
    report_store.initialize()
    app = FastAPI()
    app.include_router(report_jobs.router)
    app.state.report_job_store = report_store
    client = TestClient(app)
    credential = bearer(monkeypatch, tmp_path, ["report:job:create"])["Authorization"].removeprefix("Bearer ")

    class InProcessTransport:
        def __init__(self):
            self.submissions = []

        def request(self, method, url, *, timeout, **kwargs):
            response = client.request(method, urlsplit(url).path, **kwargs)
            self.submissions.append((kwargs["headers"]["Idempotency-Key"], kwargs["json"]["prompt"],
                                     response.status_code, response.json()["job_id"]))
            if len(self.submissions) == 1:
                raise requests.Timeout()
            return response

    transport = InProcessTransport()
    gateway = legacy_report_job_gateway.LegacyReportJobGateway(
        RequirementHandoffConfig("https://reports.test", "scheduler", lambda _: credential,
                                 tmp_path, request_retries=1), session=transport, clock=lambda: NOW)
    service = RequirementHandoffService(control, gateway, tmp_path)
    prepared = service.prepare_next(lease())
    with pytest.raises(ExecutionFailure, match="remote_transport_ambiguous"):
        service.submit_prepared(prepared, lease())
    # The first call committed SQLite. Reconciliation loads the durable SQL intent.
    assert RequirementReconciler(control, service).reconcile_batch(lease(), 4, now_utc=NOW).processed == 1
    assert len(transport.submissions) == 2 and transport.submissions[0] == transport.submissions[1]
    job_id = transport.submissions[0][3]
    assert transport.submissions[0][:3] == (prepared.submission_id, expected, 202)
    job = report_store.claim_next()
    assert job.job_id == job_id and job.prompt == expected and report_store.claim_next() is None

    routed = []
    monkeypatch.setattr("api.services.turn_execution.answer_with_routing",
                        lambda **kwargs: routed.append(kwargs["user_msg"]) or {"answer": "fixture report"})
    ReportJobWorker(report_store, tmp_path / "reports").execute(job)
    assert routed == [expected]
    assert report_store.get(job_id).status == "completed"
