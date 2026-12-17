from fastapi import FastAPI
from fastapi.testclient import TestClient
from api.routers.editor_dependencies import current_user, require_db_operator, require_superuser
from api.services.auth_store import AuthUser
from sra_api.routers.requirements import requirement_service, router
from data_ingestion.requirements.service import RequirementImportService
from tests.requirement_test_support import MemoryStore, sample_profile, sample_row
import json

def app(role="superuser"):
    value=FastAPI(); value.include_router(router); store=MemoryStore(); service=RequirementImportService(store); user=AuthUser(username="u",role=role,status="active")
    value.dependency_overrides[requirement_service]=lambda:service; value.dependency_overrides[current_user]=lambda:user; return value
def test_management_crud_and_safe_models():
    client=TestClient(app()); response=client.post("/v1/requirement-import-profiles",json={"name":"p","description":"d","enabled":True}); assert response.status_code==201; pid=response.json()["profile_id"]
    source=client.post("/v1/requirement-sources",json={"name":"s","source_type":"sql_query","source_mode":"authoritative_snapshot","source_config":{"connection_ref":"safe","query_ref":"reviewed"},"import_profile_id":pid,"enabled":True}); assert source.status_code==201 and "password" not in source.text.casefold()
    assert client.get("/v1/requirement-sources").status_code==200
def test_disabled_dependency_is_503():
    value=FastAPI(); value.include_router(router)
    user=AuthUser(username="u",role="superuser",status="active"); value.dependency_overrides[current_user]=lambda:user
    assert TestClient(value).get("/v1/requirement-sources").status_code==503

def test_unauthenticated_and_underprivileged_requests_use_dependency_rbac():
    unauth=FastAPI(); unauth.include_router(router); unauth.dependency_overrides[requirement_service]=lambda:RequirementImportService(MemoryStore())
    assert TestClient(unauth).get("/v1/requirement-sources").status_code == 401
    reader=TestClient(app("data_reader"))
    assert reader.get("/v1/requirement-sources").status_code == 200
    assert reader.post("/v1/requirement-import-profiles",json={"name":"p","description":"d"}).status_code == 403
    protected = [
        ("post", "/v1/requirement-sources", {"json": {"name":"s","source_type":"manual_upload","source_mode":"authoritative_snapshot","source_config":{},"import_profile_id":"p"}}),
        ("patch", "/v1/requirement-sources/s", {"json": {"name":"x"}}),
        ("post", "/v1/requirement-import-profiles/p/versions", {"json": {"profile": sample_profile()}}),
        ("post", "/v1/requirement-sources/s/preview", {}),
        ("post", "/v1/requirement-sources/s/import", {}),
    ]
    for method,path,kwargs in protected:
        assert getattr(reader,method)(path,**kwargs).status_code == 403

def test_operator_can_create_drafts_and_preview_but_cannot_enable_or_approve():
    client=TestClient(app("db_operator"))
    profile=client.post("/v1/requirement-import-profiles",json={"name":"p","description":"d"})
    assert profile.status_code == 201
    pid=profile.json()["profile_id"]
    assert client.patch(f"/v1/requirement-import-profiles/{pid}",json={"enabled":True}).status_code == 403
    assert client.post(f"/v1/requirement-import-profiles/{pid}/versions/1/approve").status_code == 403
    source=client.post("/v1/requirement-sources",json={"name":"s","source_type":"manual_upload","source_mode":"authoritative_snapshot","source_config":{},"import_profile_id":pid})
    assert source.status_code == 201
    assert client.patch(f"/v1/requirement-sources/{source.json()['source_id']}",json={"enabled":True}).status_code == 403
    version=client.post(f"/v1/requirement-import-profiles/{pid}/versions",json={"profile":sample_profile()})
    assert version.status_code == 201 and version.json()["status"] == "draft"
    preview=client.post(f"/v1/requirement-sources/{source.json()['source_id']}/preview?profile_version_id={version.json()['profile_version_id']}",files={"file":("x.json",json.dumps([sample_row()]),"application/json")})
    assert preview.status_code == 200

def test_superuser_can_enable_and_approve_profile_configuration():
    client=TestClient(app("superuser"))
    profile=client.post("/v1/requirement-import-profiles",json={"name":"p","description":"d"}).json(); pid=profile["profile_id"]
    version=client.post(f"/v1/requirement-import-profiles/{pid}/versions",json={"profile":sample_profile()}).json()
    assert client.post(f"/v1/requirement-import-profiles/{pid}/versions/{version['version_number']}/approve").status_code == 200
    assert client.patch(f"/v1/requirement-import-profiles/{pid}",json={"enabled":True}).status_code == 200
    source=client.post("/v1/requirement-sources",json={"name":"s","source_type":"manual_upload","source_mode":"authoritative_snapshot","source_config":{},"import_profile_id":pid}).json()
    assert client.patch(f"/v1/requirement-sources/{source['source_id']}",json={"enabled":True}).status_code == 200

def test_operator_activation_denials_use_canonical_authz_audit(monkeypatch):
    events=[]
    monkeypatch.setattr("api.routers.editor_dependencies.append_audit_event",events.append)
    client=TestClient(app("db_operator"))
    response=client.post("/v1/requirement-import-profiles",json={"name":"p","description":"d","enabled":True})
    assert response.status_code == 403
    assert events and events[-1]["action"] == "authz.denied"

def test_multipart_upload_is_confined_to_manual_upload_sources():
    value=app("superuser"); service=value.dependency_overrides[requirement_service](); store=service.store
    profile=store.create_profile("p","","admin",enabled=True); version=store.create_profile_version(profile["profile_id"],sample_profile(),"admin"); store.approve_profile_version(profile["profile_id"],1,"admin")
    manual=store.create_source("manual","manual_upload","authoritative_snapshot",{},profile["profile_id"],"admin",enabled=True)
    client=TestClient(value); upload={"file":("x.json",json.dumps([sample_row()]),"application/json")}
    assert client.post(f"/v1/requirement-sources/{manual['source_id']}/preview",files=upload).status_code == 200
    for kind,config in (("file_path",{"path":"x.json"}),("sql_query",{"connection_ref":"safe","query_ref":"reviewed"})):
        source=store.create_source(kind,kind,"authoritative_snapshot",config,profile["profile_id"],"admin",enabled=True)
        response=client.post(f"/v1/requirement-sources/{source['source_id']}/preview",files=upload)
        assert response.status_code == 400 and response.json()["detail"]["code"] == "upload_not_allowed"

def test_http_error_taxonomy_matrix():
    for code,status in (("sql_read_error",503),("persistence_error",500),("stale_source_version",409),("source_version_anomaly",409)):
        class FailingStore(MemoryStore):
            def list_sources(self): raise RuntimeError(code) from RuntimeError("DRIVER=secret;PWD=hidden")
        value=app(); value.dependency_overrides[requirement_service]=lambda store=FailingStore():RequirementImportService(store)
        response=TestClient(value).get("/v1/requirement-sources")
        assert response.status_code == status and response.json() == {"detail":{"code":code}}
        assert "secret" not in response.text and "hidden" not in response.text

def test_unknown_http_error_is_safe_internal_failure():
    class FailingStore(MemoryStore):
        def list_sources(self): raise RuntimeError("ODBC DRIVER=secret;PWD=hidden")
    value=app(); value.dependency_overrides[requirement_service]=lambda:RequirementImportService(FailingStore())
    response=TestClient(value).get("/v1/requirement-sources")
    assert response.status_code == 500 and response.json() == {"detail":{"code":"persistence_error"}}

def test_safe_infrastructure_error_mapping_does_not_leak_driver_detail():
    class FailingStore(MemoryStore):
        def list_sources(self): raise RuntimeError("persistence_error") from RuntimeError("PWD=secret")
    value=app(); value.dependency_overrides[requirement_service]=lambda:RequirementImportService(FailingStore())
    # List routes now also need the common safe boundary.
    response=TestClient(value).get("/v1/requirement-sources")
    assert response.status_code == 500
    assert response.json() == {"detail":{"code":"persistence_error"}}

def test_product_owned_source_low_level_patch_and_import_are_409(monkeypatch):
    value = app("superuser")
    service = value.dependency_overrides[requirement_service]()
    store = service.store
    profile = store.create_profile("p", "", "admin", enabled=True)
    version = store.create_profile_version(
        profile["profile_id"], sample_profile(), "admin"
    )
    store.approve_profile_version(profile["profile_id"], version["version_number"], "admin")
    source = store.create_source(
        "manual",
        "manual_upload",
        "authoritative_snapshot",
        {},
        profile["profile_id"],
        "admin",
        enabled=True,
    )

    def deny_patch(*_args, **_kwargs):
        raise ValueError("requirement_product_owned_source")

    def deny_import(*_args, **_kwargs):
        raise ValueError("requirement_product_owned_source")

    monkeypatch.setattr(store, "guarded_patch_source", deny_patch)
    monkeypatch.setattr(store, "guarded_commit_candidate", deny_import)

    client = TestClient(value)
    patch = client.patch(
        f"/v1/requirement-sources/{source['source_id']}",
        json={"name": "blocked"},
    )
    upload = {
        "file": (
            "x.json",
            json.dumps([sample_row()]),
            "application/json",
        )
    }
    commit = client.post(
        f"/v1/requirement-sources/{source['source_id']}/import",
        files=upload,
    )

    assert patch.status_code == 409
    assert patch.json()["detail"]["code"] == "requirement_product_owned_source"
    assert commit.status_code == 409
    assert commit.json()["detail"]["code"] == "requirement_product_owned_source"


def test_reviewed_sql_profile_api_reads_exact_document_and_delegates_digest_bound_approval(monkeypatch):
    from data_ingestion.requirements.hashing import canonical_sha256
    value = app()
    service = value.dependency_overrides[requirement_service]()
    store = service.store
    profile = store.create_profile("p", "", "admin")
    pid = profile["profile_id"]
    version = store.create_profile_version(pid, sample_profile("sql_rows"), "admin")
    vid = version["profile_version_id"]
    digest = canonical_sha256(version["profile"].model_dump(mode="json"))
    version["profile_sha256"] = digest
    path = f"/v1/requirement-import-profiles/{pid}/versions/{vid}"
    client = TestClient(value)
    response = client.get(path + "/review")
    assert response.status_code == 200
    assert response.json()["profile"] == version["profile"].model_dump(mode="json")
    assert response.json()["profile_sha256"] == digest
    assert response.json()["status"] == "draft"
    assert store.get_profile(pid)["active_version_id"] is None
    assert client.get(f"/v1/requirement-import-profiles/other/versions/{vid}/review").status_code == 404
    called = []
    def approve(p, v, sha, actor):
        called.append((p, v, sha, actor))
        return {"profile_id": p, "profile_version_id": v, "status": "approved",
                "profile_sha256": sha, "active_version_id": v, "enabled": False}
    monkeypatch.setattr(store, "approve_reviewed_first_sql_profile", approve, raising=False)
    assert client.post(path + "/approve-reviewed", json={"profile_sha256": digest, "enabled": True}).status_code == 422
    assert not called
    assert client.post(path + "/approve-reviewed", json={"profile_sha256": digest}).status_code == 200
    assert called == [(pid, vid, digest, "u")]
    version["profile_sha256"] = "b" * 64
    assert client.get(path + "/review").status_code == 409
    def reject(*args):
        raise ValueError("sql_profile_review_changed")
    monkeypatch.setattr(store, "approve_reviewed_first_sql_profile", reject)
    assert client.post(path + "/approve-reviewed", json={"profile_sha256": digest}).status_code == 409


def test_reviewed_sql_profile_api_requires_superuser():
    path = "/v1/requirement-import-profiles/p/versions/pv"
    for role in ("db_operator", "data_reader"):
        client = TestClient(app(role))
        assert client.get(path + "/review").status_code == 403
        assert client.post(path + "/approve-reviewed", json={"profile_sha256": "a" * 64}).status_code == 403

def test_enable_reviewed_sql_profile_api_requires_superuser_and_exact_digest(monkeypatch):
    path = "/v1/requirement-import-profiles/p/versions/pv/enable-reviewed"
    digest = "a" * 64
    for role in ("db_operator", "data_reader"):
        assert TestClient(app(role)).post(path, json={"profile_sha256": digest}).status_code == 403
    value = app()
    service = value.dependency_overrides[requirement_service]()
    calls = []
    def enable(p, v, sha, actor):
        calls.append((p, v, sha, actor))
        return {"profile_id": p, "profile_version_id": v, "profile_sha256": sha,
                "version_number": 1, "status": "approved", "active_version_id": v, "enabled": True}
    monkeypatch.setattr(service.store, "enable_reviewed_sql_profile", enable, raising=False)
    client = TestClient(value)
    assert client.post(path, json={"profile_sha256": digest, "source_id": "s"}).status_code == 422
    assert client.post(path, json={"profile_sha256": "bad"}).status_code == 422
    assert not calls
    result = client.post(path, json={"profile_sha256": digest})
    assert result.status_code == 200 and result.json()["enabled"] is True
    assert calls == [("p", "pv", digest, "u")]
    def reject(*args):
        raise ValueError("sql_profile_review_changed")
    monkeypatch.setattr(service.store, "enable_reviewed_sql_profile", reject)
    assert client.post(path, json={"profile_sha256": digest}).status_code == 409

def test_reviewed_sql_source_enable_api_rbac_and_digest(monkeypatch):
    path = "/v1/requirement-sources/s"
    digest = "a"*64
    for role in ("db_operator", "data_reader"):
        client = TestClient(app(role))
        assert client.get(path + "/enable-review").status_code == 403
        assert client.post(path + "/enable-reviewed", json={"review_sha256": digest}).status_code == 403
    value = app()
    service = value.dependency_overrides[requirement_service]()
    calls = []
    review = {"source_id":"s", "profile_version_id":"pv", "review_sha256":digest, "enabled":False}
    monkeypatch.setattr(service.store, "review_sql_source_enable", lambda s: review, raising=False)
    def enable(s, sha, actor):
        calls.append((s, sha, actor))
        return {**review, "enabled":True}
    monkeypatch.setattr(service.store, "enable_reviewed_sql_source", enable, raising=False)
    client = TestClient(value)
    assert client.get(path + "/enable-review").json() == review
    assert client.post(path + "/enable-reviewed", json={"review_sha256":digest,"enabled":True}).status_code == 422
    assert client.post(path + "/enable-reviewed", json={"review_sha256":"bad"}).status_code == 422
    assert not calls
    assert client.post(path + "/enable-reviewed", json={"review_sha256":digest}).json()["enabled"] is True
    assert calls == [("s",digest,"u")]
    def reject(*args):
        raise ValueError("sql_source_registry_invalid")
    monkeypatch.setattr(service.store, "enable_reviewed_sql_source", reject)
    assert client.post(path + "/enable-reviewed", json={"review_sha256":digest}).status_code == 409
    def hidden(*args):
        raise RuntimeError("private driver details")
    monkeypatch.setattr(service.store, "review_sql_source_enable", hidden)
    assert client.get(path + "/enable-review").json() == {"detail":{"code":"persistence_error"}}

def test_live_sql_preview_requires_operator_and_redacts_errors(monkeypatch):
    path = "/v1/requirement-sources/s/live-preview"
    assert TestClient(app("data_reader")).get(path).status_code == 403
    value = app("db_operator")
    importer = value.dependency_overrides[requirement_service]()
    def ok(sid):
        assert sid == "s"
        return {"source_id": sid, "items": []}
    monkeypatch.setattr(importer, "preview_live_sql_rows", ok)
    client = TestClient(value)
    result = client.get(path)
    assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
    def fail(sid):
        raise RuntimeError("DRIVER=secret;PWD=hidden")
    monkeypatch.setattr(importer, "preview_live_sql_rows", fail)
    result = client.get(path)
    assert result.status_code == 500 and result.json() == {"detail": {"code": "sql_preview_failed"}}
    assert "secret" not in result.text and "hidden" not in result.text


def test_active_sql_mapping_operator_read_is_limited_to_enabled_approved_identity(monkeypatch):
    from data_ingestion.requirements.hashing import canonical_sha256
    value = app("db_operator")
    store = value.dependency_overrides[requirement_service]().store
    p = store.create_profile("p", "", "admin")
    pid = p["profile_id"]
    version = store.create_profile_version(pid, sample_profile("sql_rows"), "admin")
    vid = version["profile_version_id"]
    version["profile_sha256"] = canonical_sha256(version["profile"].model_dump(mode="json"))
    path = f"/v1/requirement-import-profiles/{pid}/versions/{vid}"
    client = TestClient(value)
    assert TestClient(app("data_reader")).get(path + "/active-mapping").status_code == 403
    assert client.get(path + "/review").status_code == 403
    assert client.get(path + "/active-mapping").status_code == 409
    store.approve_profile_version(pid, 1, "admin")
    assert client.get(path + "/active-mapping").status_code == 409
    store.patch_profile(pid, "admin", enabled=True)
    result = client.get(path + "/active-mapping")
    assert result.status_code == 200
    assert result.headers["cache-control"] == "no-store"
    assert result.json()["profile"] == version["profile"].model_dump(mode="json")
    assert result.json()["status"] == "approved"
    assert client.post(path + "/enable-reviewed", json={"profile_sha256": version["profile_sha256"]}).status_code == 403
    assert client.post(path + "/approve-reviewed", json={"profile_sha256": version["profile_sha256"]}).status_code == 403
    version["status"] = "draft"
    assert client.get(path + "/active-mapping").status_code == 409
    version["status"] = "approved"
    version["profile_sha256"] = "c" * 64
    assert client.get(path + "/active-mapping").status_code == 409
    version["profile_sha256"] = canonical_sha256(version["profile"].model_dump(mode="json"))
    original = store.get_profile
    reads = []
    def drifting(profile_id):
        reads.append(profile_id)
        result = dict(original(profile_id))
        if len(reads) == 2:
            result["active_version_id"] = "other"
        return result
    monkeypatch.setattr(store, "get_profile", drifting)
    assert client.get(path + "/active-mapping").status_code == 409


def test_inventory_origin_requires_exact_deployment_evidence(tmp_path, monkeypatch):
    from sra_api.services.requirement_inventory_provenance import source_definition_sha256

    app_value = app("data_reader")
    store = app_value.dependency_overrides[requirement_service]().store
    source = store.create_source(
        name="E2E Fixture", source_type="manual_upload", source_mode="authoritative_snapshot",
        source_config={}, import_profile_id="profile", enabled=False, actor="reader",
    )
    similar = store.create_source(
        name="E2E Fixture", source_type="manual_upload", source_mode="authoritative_snapshot",
        source_config={}, import_profile_id="profile", enabled=True, actor="reader",
    )
    source_id = source["source_id"]
    package = {"source_id": source_id, "requirement_set_id": "set", "active_snapshot_id": "reviewed"}
    monkeypatch.setattr(store, "list_requirement_sets", lambda: [package])
    evidence_path = tmp_path / "inventory.json"
    monkeypatch.setenv("REQUIREMENT_INVENTORY_ATTESTATIONS_FILE", str(evidence_path))
    client = TestClient(app_value)

    def source_labels():
        result = client.get("/v1/requirement-sources")
        assert result.status_code == 200
        return {row["source_id"]: row["inventory_origin"] for row in result.json()["items"]}

    def package_label():
        return client.get("/v1/requirement-sets").json()["items"][0]["inventory_origin"]

    assert source_labels() == {source_id: "unknown", similar["source_id"]: "unknown"}
    assert package_label() == "unknown"
    evidence = {
        "version": 1,
        "sources": [{"source_id": source_id, "definition_sha256": source_definition_sha256(source),
                     "classification": "production", "evidence_ref": "change_record_1"}],
        "packages": [{"source_id": source_id, "requirement_set_id": "set", "snapshot_id": "reviewed",
                      "classification": "test", "evidence_ref": "fixture_receipt_1"}],
    }
    evidence_path.write_text(json.dumps(evidence))
    assert source_labels() == {source_id: "production", similar["source_id"]: "unknown"}
    detail = client.get(f"/v1/requirement-sources/{source_id}").json()
    assert detail["inventory_origin"] == "production"
    assert "definition_sha256" not in detail
    assert "evidence_ref" not in detail
    assert package_label() == "test"

    package["active_snapshot_id"] = "subsequent"
    assert package_label() == "unknown"
    evidence["sources"][0]["definition_sha256"] = "0" * 64
    evidence_path.write_text(json.dumps(evidence))
    assert source_labels()[source_id] == "unknown"

    package["active_snapshot_id"] = "reviewed"
    evidence["packages"].append({**evidence["packages"][0], "classification": "production"})
    evidence_path.write_text(json.dumps(evidence))
    assert package_label() == "unknown"
    evidence_path.write_text("!")
    assert source_labels()[source_id] == "unknown"
    assert client.post("/v1/requirement-sources", json={
        "name": "test", "source_type": "manual_upload", "source_mode": "authoritative_snapshot",
        "source_config": {}, "import_profile_id": "profile", "inventory_origin": "production",
    }).status_code in (403, 422)
