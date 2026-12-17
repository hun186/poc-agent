import json

import pytest
from data_ingestion.requirements.service import RequirementImportService
from tests.requirement_test_support import MemoryStore, sample_profile, sample_row

def setup_service():
    store=MemoryStore(); p=store.create_profile("p","","admin",enabled=True); v=store.create_profile_version(p["profile_id"],sample_profile(),"op"); store.approve_profile_version(p["profile_id"],1,"admin"); s=store.create_source("s","manual_upload","authoritative_snapshot",{},p["profile_id"],"admin",enabled=True); return store,s,RequirementImportService(store)
def blob(rows): return json.dumps(rows).encode()
def test_preview_is_side_effect_free_and_commit_activates_snapshot():
    store,source,service=setup_service(); preview=service.preview(source["source_id"],upload_bytes=blob([sample_row()]),upload_filename="x.json"); assert preview["counts"]=={"new":1} and not store.snapshots
    result=service.commit(source["source_id"],actor="op",upload_bytes=blob([sample_row()]),upload_filename="x.json"); assert result["status"]=="committed" and len(store.list_snapshot_items(result["snapshot_id"]))==1
def test_anomaly_and_stale_never_switch_snapshot():
    store,source,service=setup_service(); first=service.commit(source["source_id"],actor="op",upload_bytes=blob([sample_row()]),upload_filename="x.json"); active=store.sets[source["source_id"]]["active_snapshot_id"]
    anomaly=service.preview(source["source_id"],upload_bytes=blob([sample_row(**{"CONTENT ":"changed"})]),upload_filename="x.json"); assert anomaly["has_errors"] and anomaly["diagnostics"][0]["code"]=="source_version_anomaly" and store.sets[source["source_id"]]["active_snapshot_id"]==active
    stale=service.preview(source["source_id"],upload_bytes=blob([sample_row(UPDT="2020-01-01")]),upload_filename="x.json"); assert stale["diagnostics"][0]["code"]=="stale_source_version"


def test_preallocated_terminal_replay_returns_before_prepare(monkeypatch):
    class ReplayStore:
        def recover_preallocated_import_result(self, source_id, import_run_id, snapshot_id):
            assert (source_id, import_run_id, snapshot_id) == (
                "source-1", "run-1", "snap-1"
            )
            return {
                "import_run_id": "run-1",
                "snapshot_id": "snap-1",
                "status": "committed",
                "accepted_count": 1,
                "rejected_count": 0,
            }

    service = RequirementImportService(ReplayStore())
    monkeypatch.setattr(
        service,
        "_prepare",
        lambda *_args, **_kwargs: pytest.fail("_prepare must not run on terminal replay"),
    )
    result = service.commit(
        "source-1",
        actor="operator",
        upload_bytes=b"old-payload",
        upload_filename="old.json",
        import_run_id="run-1",
        snapshot_id="snap-1",
        expected_base_snapshot_id="snap-0",
    )
    assert result["snapshot_id"] == "snap-1"


def test_preallocated_first_commit_forwards_ids_and_snapshot_cas(monkeypatch):
    class FirstCommitStore:
        def __init__(self):
            self.kwargs = None

        def recover_preallocated_import_result(self, source_id, import_run_id, snapshot_id):
            return None

        def commit_candidate(self, *args, **kwargs):
            self.kwargs = kwargs
            return {
                "import_run_id": kwargs["import_run_id"],
                "snapshot_id": kwargs["snapshot_id"],
                "status": "committed",
                "accepted_count": 0,
                "rejected_count": 0,
            }

    store = FirstCommitStore()
    service = RequirementImportService(store)
    monkeypatch.setattr(
        service,
        "_prepare",
        lambda *_args, **_kwargs: (
            {"source_id": "source-1"},
            {"profile_version_id": "profile-1"},
            object(),
            object(),
            [],
        ),
    )
    result = service.commit(
        "source-1",
        actor="operator",
        import_run_id="run-fixed",
        snapshot_id="snap-fixed",
        expected_base_snapshot_id="base-snap",
    )
    assert result["snapshot_id"] == "snap-fixed"
    assert store.kwargs == {
        "import_run_id": "run-fixed",
        "snapshot_id": "snap-fixed",
        "expected_base_snapshot_id": "base-snap",
        "expected_profile_version_id": None,
        "expected_profile_sha256": None,
    }



def test_expected_profile_commit_prepares_exact_version_and_forwards_binding(monkeypatch):
    class BoundStore:
        def __init__(self):
            self.kwargs = None

        def recover_preallocated_import_result(
            self,
            source_id,
            import_run_id,
            snapshot_id,
            *,
            expected_profile_version_id=None,
            expected_profile_sha256=None,
        ):
            assert expected_profile_version_id == "pv-expected"
            assert expected_profile_sha256 == "a" * 64
            return None

        def commit_candidate(self, *args, **kwargs):
            self.kwargs = kwargs
            return {
                "import_run_id": kwargs["import_run_id"],
                "snapshot_id": kwargs["snapshot_id"],
                "status": "committed",
                "accepted_count": 0,
                "rejected_count": 0,
            }

    store = BoundStore()
    service = RequirementImportService(store)
    observed = {}

    def prepare(source_id, **kwargs):
        observed.update(kwargs)
        return (
            {"source_id": source_id},
            {
                "profile_version_id": "pv-expected",
                "profile_sha256": "a" * 64,
                "status": "approved",
            },
            object(),
            object(),
            [],
        )

    monkeypatch.setattr(service, "_prepare", prepare)
    result = service.commit(
        "source-1",
        actor="operator",
        import_run_id="run-1",
        snapshot_id="snap-1",
        expected_profile_version_id="pv-expected",
        expected_profile_sha256="a" * 64,
    )

    assert result["snapshot_id"] == "snap-1"
    assert observed["profile_version_id"] == "pv-expected"
    assert store.kwargs["expected_profile_version_id"] == "pv-expected"
    assert store.kwargs["expected_profile_sha256"] == "a" * 64


def test_preallocated_terminal_replay_validates_expected_profile_before_prepare(monkeypatch):
    class ReplayStore:
        def recover_preallocated_import_result(
            self,
            source_id,
            import_run_id,
            snapshot_id,
            *,
            expected_profile_version_id=None,
            expected_profile_sha256=None,
        ):
            assert (source_id, import_run_id, snapshot_id) == (
                "source-1",
                "run-1",
                "snap-1",
            )
            assert expected_profile_version_id == "pv-expected"
            assert expected_profile_sha256 == "b" * 64
            return {
                "import_run_id": "run-1",
                "snapshot_id": "snap-1",
                "status": "committed",
                "accepted_count": 1,
                "rejected_count": 0,
            }

    service = RequirementImportService(ReplayStore())
    monkeypatch.setattr(
        service,
        "_prepare",
        lambda *_args, **_kwargs: pytest.fail(
            "_prepare must not run on bound terminal replay"
        ),
    )

    result = service.commit(
        "source-1",
        actor="operator",
        import_run_id="run-1",
        snapshot_id="snap-1",
        expected_profile_version_id="pv-expected",
        expected_profile_sha256="b" * 64,
    )

    assert result["snapshot_id"] == "snap-1"


def test_delayed_preallocated_replay_after_newer_active_snapshot_skips_prepare(monkeypatch):
    class SnapshotProgressStore:
        active = "S2"

        def recover_preallocated_import_result(self, source_id, import_run_id, snapshot_id):
            assert self.active == "S2"
            assert (source_id, import_run_id, snapshot_id) == (
                "src-1", "run-A", "S1"
            )
            return {
                "import_run_id": "run-A", "snapshot_id": "S1",
                "status": "committed", "accepted_count": 1, "rejected_count": 0,
            }

    store = SnapshotProgressStore()
    service = RequirementImportService(store)
    monkeypatch.setattr(
        service, "_prepare",
        lambda *_args, **_kwargs: pytest.fail(
            "delayed Product replay must not normalize against newer S2 versions"
        ),
    )
    replay = service.commit(
        "src-1", actor="alice", import_run_id="run-A", snapshot_id="S1",
        expected_base_snapshot_id="S0",
        upload_bytes=b"obsolete-first-input", upload_filename="old.json",
    )
    assert replay["snapshot_id"] == "S1"
    assert store.active == "S2"

def test_live_sql_preview_reads_named_query_without_import(monkeypatch):
    from data_ingestion.requirements import service as module
    from tests.test_requirement_sql_refresh import SOURCE, VERSION, acquired
    calls = []
    class Store:
        def get_source(self, sid):
            assert sid == "s"
            return dict(SOURCE)
        def get_active_profile_version(self, pid):
            assert pid == "p"
            return VERSION
    def read(source, profile, **kwargs):
        assert source["source_config"] == SOURCE["source_config"]
        calls.append("read")
        return acquired([sample_row(ITEMNO=str(i)) for i in range(101)])
    monkeypatch.setattr(module, "acquire_source", read)
    result = RequirementImportService(Store()).preview_live_sql_rows("s")
    assert calls == ["read"]
    assert result["row_count"] == result["accepted_count"] == 101
    assert result["returned_count"] == 100 and result["truncated"] is True
    assert result["items"][0]["prompt_content"] == "prompt body"
    assert set(result["items"][0]) == {"external_item_id", "title", "prompt_content", "source_updated_at", "expires_at"}

def test_live_sql_preview_blocks_disabled_or_non_sql_before_read(monkeypatch):
    from data_ingestion.requirements import service as module
    from tests.test_requirement_sql_refresh import SOURCE
    class Store:
        def get_source(self, sid):
            return {**SOURCE, **change}
    monkeypatch.setattr(module, "acquire_source", lambda *a, **k: pytest.fail("must not read"))
    for change in ({"enabled": False}, {"source_type": "manual_upload"}):
        with pytest.raises(ValueError, match="sql_preview_source_ineligible"):
            RequirementImportService(Store()).preview_live_sql_rows("s")


def test_sql_import_preview_content_is_bounded_from_same_candidate(monkeypatch):
    from data_ingestion.requirements import service as module
    from tests.test_requirement_sql_refresh import SOURCE, VERSION, acquired
    from data_ingestion.requirements.profile import normalize_rows
    data = acquired([sample_row(ITEMNO=str(i)) for i in range(101)])
    candidate = normalize_rows(data.rows, VERSION["profile"], data.source_row_numbers)
    importer = RequirementImportService(object())
    calls = []
    def prepare(*args, **kwargs):
        calls.append("acquisition")
        return SOURCE, VERSION, data, candidate, [{"external_item_id": row.external_item_id, "classification": "new"} for row in candidate.rows]
    monkeypatch.setattr(importer, "_prepare", prepare)
    result = importer.preview("s")
    assert calls == ["acquisition"]
    assert result["source_sha256"] == data.source_sha256
    assert result["accepted_count"] == 101
    content = result["sql_content_preview"]
    assert content["returned_count"] == 100 and content["truncated"]
    assert content["items"][0]["prompt_content"] == "prompt body"
