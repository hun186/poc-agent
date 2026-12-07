"""Offline operator acceptance checks; no network/LLM/production services in CI."""
import io
import json
import os
from pathlib import Path
import zipfile
import zlib

import pytest

from tools import sraf_airgap_report_jobs_acceptance as a


def _docx():
    from docx import Document
    buffer = io.BytesIO()
    doc = Document()
    doc.add_heading("SRAF 測試報告", level=1)
    doc.add_paragraph("此為 Report Job 合成測試中的可閱讀文字，不代表真實 LLM 生成。")
    doc.save(buffer)
    return buffer.getvalue()


def _with_part(base: bytes, member: str, replacement: bytes | None) -> bytes:
    """Change/remove exactly one file without leaking Word content to logs."""
    result = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(base)) as original:
        with zipfile.ZipFile(result, "w") as output:
            for info in original.infolist():
                if info.filename == member:
                    if replacement is not None:
                        output.writestr(info, replacement)
                else:
                    output.writestr(info, original.read(info.filename))
    return result.getvalue()


def test_valid_docx_and_negative_zip():
    assert a._validate_docx(_docx())
    assert not a._validate_docx(b"not-a-zip")
    bad = io.BytesIO()
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("../escape", "x")
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", "<document/>")
    assert not a._validate_docx(bad.getvalue())


def test_public_quick_probe_no_credentials_no_models(monkeypatch):
    called = []
    monkeypatch.setattr(a, "api_health_observe", lambda c, no_network: {
        "http_probe": "PASS", "reason": "healthz_http_200"})
    def fake_get(port, path):
        called.append(path)
        return 200, b"report_jobs_ui.js /v1/report/jobs"
    monkeypatch.setattr(a, "_http_get", fake_get)
    monkeypatch.setattr(a, "attest_api_listener", lambda root, port: None)
    rows = []
    proof = a._quick(9002, {}, rows, "quick", no_network=False)
    assert proof is None
    assert called == ["/report-jobs", "/static/report_jobs_ui.js",
                      "/static/report_jobs_ui.css"]
    assert [x["status"] for x in rows] == ["PASS"] * 4 + ["SKIP"]
    assert all("token" not in json.dumps(row).lower() for row in rows)


def test_quick_no_network_sends_nothing(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("no network or listener attestation in config-only mode")
    monkeypatch.setattr(a, "_http_get", forbidden)
    monkeypatch.setattr(a, "attest_api_listener", forbidden)
    monkeypatch.setattr(a, "tcp_observe", lambda name, cfg, no_network: {
        "tcp_probe": "SKIP", "reason": "network_disabled"})
    monkeypatch.setattr(a, "api_health_observe", lambda cfg, no_network: {
        "http_probe": "SKIP", "reason": "network_disabled"})
    rows = []
    assert a._quick(9002, {}, rows, "diagnose", no_network=True) is None
    assert len(rows) == 8
    assert all(r["status"] == "SKIP" for r in rows)


def test_live_requires_verified_listener_before_any_login_or_network(monkeypatch, tmp_path):
    monkeypatch.setattr(a, "_bounded_http", lambda *a, **kw: (_ for _ in ()).throw(
        AssertionError("no authenticated request allowed")))
    rows = []
    args = type("Args", (), {"token_env": None})()
    assert a._live(9002, None, args, rows, tmp_path) == 2
    assert rows == [a._row("live_report", "SKIP", "listener_unverified_no_credentials_sent")]


def test_real_job_uses_one_post_polls_and_checks_docx_without_secrets(monkeypatch, tmp_path):
    calls = []
    token = "private-TEST-TOKEN"
    monkeypatch.setenv("SRAF_ACCEPTANCE_TOKEN_TEST", token)
    job_id = "rpt_" + "a" * 32
    docx = _docx()
    def fake_http(port, method, path, **kwargs):
        calls.append((method, path, kwargs.get("token")))
        if path == "/v1/report/jobs":
            assert kwargs["payload"]["filename"] == "SRAF_部署驗收.docx"
            return 202, {b"content-type": b"application/json"}, json.dumps({
                "job_id": job_id, "status": "queued"}).encode()
        if path.endswith("/word"):
            return 200, {b"content-type":
                b"application/vnd.openxmlformats-officedocument.wordprocessingml.document"}, docx
        if path.endswith(job_id) and len([c for c in calls if c[1] == path]) == 1:
            data = {"job_id": job_id, "status": "running",
                    "progress": {"phase": "agent_execution"}}
        else:
            data = {"job_id": job_id, "status": "completed",
                    "progress": {"phase": "completed"}}
        return 200, {b"content-type": b"application/json"}, json.dumps(data).encode()
    monkeypatch.setattr(a, "_bounded_http", fake_http)
    monkeypatch.setattr(a.time, "sleep", lambda n: None)
    args = type("Args", (), {"token_env": "SRAF_ACCEPTANCE_TOKEN_TEST", "max_seconds": 60})()
    rows = []
    result_fd = a._secure_output_dir(tmp_path)
    try:
        assert a._live(9002, object(), args, rows, result_fd) == 0
    finally:
        os.close(result_fd)
    assert [r["check"] for r in rows] == [
        "authentication", "report_create", "report_progress", "report_docx", "report_content"]
    assert rows[-2]["sha256"]
    assert rows[-1] == a._row("report_content", "SKIP", "semantic_grounding_not_verified")
    saved = list(tmp_path.glob("report-*.docx"))
    assert len(saved) == 1 and saved[0].read_bytes() == docx
    assert saved[0].stat().st_mode & 0o777 == 0o600
    assert [x[:2] for x in calls] == [
        ("POST", "/v1/report/jobs"),
        ("GET", "/v1/report/jobs/" + job_id),
        ("GET", "/v1/report/jobs/" + job_id),
        ("GET", "/v1/report/jobs/" + job_id + "/word")]
    assert all(t == token for _, _, t in calls)
    report_text = json.dumps(rows, ensure_ascii=False)
    assert token not in report_text and job_id not in report_text


def test_no_duplicate_submission_when_first_post_fails(monkeypatch, tmp_path):
    count = 0
    monkeypatch.setenv("SRAF_ACCEPTANCE_TOKEN_TEST", "secret")
    def fail(*args, **kwargs):
        nonlocal count
        count += 1
        raise a.ObservationError("http_deadline")
    monkeypatch.setattr(a, "_bounded_http", fail)
    args = type("Args", (), {"token_env": "SRAF_ACCEPTANCE_TOKEN_TEST", "max_seconds": 60})()
    with pytest.raises(a.ObservationError, match="http_deadline"):
        a._live(9002, object(), args, [], tmp_path)
    assert count == 1


def test_evidence_mode_0600_and_refuses_existing_file(tmp_path):
    folder = tmp_path / "output"
    result_fd = a._secure_output_dir(folder)
    try:
        assert folder.stat().st_mode & 0o777 == 0o700
        file = folder / "evidence.json"
        a._secure_write(file.name, b'{"result":"PASS_PARTIAL"}', result_fd)
        assert file.stat().st_mode & 0o777 == 0o600
        with pytest.raises(FileExistsError):
            a._secure_write(file.name, b"overwrite", result_fd)
        assert file.read_bytes() == b'{"result":"PASS_PARTIAL"}'
    finally:
        os.close(result_fd)


def test_listener_guard_fail_closed(monkeypatch):
    monkeypatch.setattr(a, "listener_still_expected", lambda root, proof: False)
    proof = type("Proof", (), {"port": 9002})()
    with pytest.raises(a.ObservationError, match="listener_identity_changed"):
        a._guard(proof, 9002)


def _account_home(monkeypatch, home):
    import pwd
    from types import SimpleNamespace
    monkeypatch.setattr(pwd, "getpwuid", lambda uid: SimpleNamespace(pw_dir=str(home)))


def test_default_cli_no_llm_and_redacted_output(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(a, "ROOT", tmp_path)
    home = tmp_path / "operator-home"
    home.mkdir(mode=0o700)
    _account_home(monkeypatch, home)
    monkeypatch.setenv("HOME", str(tmp_path / "untrusted-home"))
    monkeypatch.setattr(a, "_effective_runtime_config", lambda root: {})
    monkeypatch.setattr(a, "_api_bind_endpoint", lambda cfg: (
        {"configuration": "RESOLVED", "port": 9002}, "127.0.0.1"))
    def fake_quick(port, cfg, rows, suite, no_network):
        rows.extend([a._row(x, "PASS", "asset_observed") for x in
                     ("api_health", "ui_page", "ui_javascript", "ui_stylesheet")])
        return None
    monkeypatch.setattr(a, "_quick", fake_quick)
    assert a.main([]) == 0
    output = capsys.readouterr().out
    assert "SRAF_REPORT_JOBS_ACCEPTANCE=PASS_PARTIAL" in output
    folder = home / ".sraf-acceptance-results"
    files = list(folder.glob("*.json"))
    assert len(files) == 1
    assert folder.stat().st_mode & 0o777 == 0o700
    assert files[0].stat().st_mode & 0o777 == 0o600
    assert not (tmp_path / "sraf-acceptance-results").exists()
    assert not (tmp_path / "untrusted-home").exists()
    report = json.loads(files[0].read_text())
    assert report["live_report_requested"] is False
    assert report["full_airgap_acceptance"] == "NOT_TESTED"


@pytest.mark.parametrize("diagnostic,expected_code,expected_result", [
    ("FAIL", 1, "FAIL"),
    ("SKIP", 2, "INCOMPLETE"),
    ("PASS", 0, "PASS_PARTIAL"),
])
def test_diagnose_status_includes_requested_tcp_probes(
        monkeypatch, tmp_path, diagnostic, expected_code, expected_result):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(a, "ROOT", tmp_path)
    _account_home(monkeypatch, tmp_path)
    monkeypatch.setattr(a, "_effective_runtime_config", lambda root: {})
    monkeypatch.setattr(a, "_api_bind_endpoint", lambda cfg: (
        {"configuration": "RESOLVED", "port": 9002}, "127.0.0.1"))
    def fake_quick(port, cfg, rows, suite, no_network):
        rows.extend(a._row(key, "PASS", "asset_observed") for key in
                    ("api_health", "ui_page", "ui_javascript", "ui_stylesheet"))
        rows.append(a._row("tcp_es", diagnostic, "synthetic_probe"))
        rows.append(a._row("tcp_llm", "PASS", "synthetic_probe"))
        return None
    monkeypatch.setattr(a, "_quick", fake_quick)
    assert a.main(["--suite", "diagnose"]) == expected_code
    saved = list((tmp_path / ".sraf-acceptance-results").glob("*.json"))
    assert len(saved) == 1
    evidence = json.loads(saved[0].read_text())
    assert evidence["result"] == expected_result
    assert evidence["exit_code"] == expected_code


def test_output_dir_rejects_symlinks_without_writing_error_evidence(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(a, "ROOT", tmp_path)
    target = tmp_path / "outside"
    target.mkdir()
    link = tmp_path / "rejected"
    link.symlink_to(target, target_is_directory=True)
    assert a.main(["--output-dir", str(link), "--no-network"]) == 2
    assert list(target.iterdir()) == []
    other = tmp_path / "linked-parent"
    other.symlink_to(target, target_is_directory=True)
    with pytest.raises(OSError):
        a._secure_output_dir(other / "child")


def test_pinned_output_fd_is_not_redirected_by_parent_symlink_swap(tmp_path):
    parent = tmp_path / "movable"
    folder = parent / "output"
    parent.mkdir(mode=0o700)
    result_fd = a._secure_output_dir(folder)
    displaced = tmp_path / "old-parent"
    outsider = tmp_path / "outside"
    outsider.mkdir(mode=0o700)
    try:
        parent.rename(displaced)
        parent.symlink_to(outsider, target_is_directory=True)
        a._secure_write("receipt.json", b"safe", result_fd)
        assert (displaced / "output" / "receipt.json").read_bytes() == b"safe"
        assert not (outsider / "output" / "receipt.json").exists()
    finally:
        os.close(result_fd)


def test_rejects_nonsticky_writable_ancestor(tmp_path):
    parent = tmp_path / "untrusted-parent"
    parent.mkdir(mode=0o700)
    parent.chmod(0o777)
    try:
        with pytest.raises(a.ObservationError, match="output_ancestor_writable"):
            a._secure_output_dir(parent / "output")
    finally:
        parent.chmod(0o700)


def test_http_deadline_after_listener_proof_never_sends_live_post(monkeypatch):
    """A slow OFF-1S proof cannot allow an already expired Job POST."""
    clock = [100.0]
    sent = []
    closed = []
    class Socket:
        def settimeout(self, seconds):
            assert seconds > 0
        def connect(self, addr):
            assert addr == ("127.0.0.1", 9002)
        def sendall(self, packet):
            sent.append(packet)
        def close(self):
            closed.append(True)
    monkeypatch.setattr(a.socket, "socket", lambda *args, **kwargs: Socket())
    monkeypatch.setattr(a.time, "monotonic", lambda: clock[0])
    def slow_attestation(proof, port):
        assert port == 9002
        clock[0] += 13.0
    monkeypatch.setattr(a, "_guard", slow_attestation)
    with pytest.raises(a.ObservationError, match="http_deadline"):
        a._bounded_http(9002, "POST", "/v1/report/jobs",
                        payload={"prompt": "test"},
                        token="secret", proof=object())
    assert sent == []
    assert closed == [True]


def test_deflate_corruption_returns_failed_docx_validation():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", "<document>" + "test" * 1024 + "</document>")
    raw = bytearray(buffer.getvalue())
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        member = archive.getinfo("word/document.xml")
        start = member.header_offset + 30 + len(member.filename.encode()) + len(member.extra)
    # Raw DEFLATE low bits 110/111 specify the invalid block type 3.
    raw[start] = (raw[start] & ~0x06) | 0x06
    with pytest.raises((zlib.error, zipfile.BadZipFile)):
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            archive.testzip()
    assert not a._validate_docx(bytes(raw))



@pytest.mark.parametrize("member,bad", [
    ("word/document.xml", b"<document/>"),
    ("word/document.xml", b"<document><body>fake Word</body></document>"),
    ("word/document.xml", b'<?xml version="1.0"?><!DOCTYPE w [<!ENTITY x "bad">]><document/>'),
    ("word/document.xml", b"<broken"),
    ("[Content_Types].xml", b"<Types/>"),
    ("_rels/.rels", b"<Relationships/>"),
    ("_rels/.rels", b"<invalid"),
])
def test_crc_valid_but_not_wordprocessingml_is_rejected(member, bad):
    # All variants are structurally valid ZIP containers with successful CRC.
    damaged = _with_part(_docx(), member, bad)
    with zipfile.ZipFile(io.BytesIO(damaged)) as z:
        assert z.testzip() is None
    assert not a._validate_docx(damaged)


@pytest.mark.parametrize("member", [
    "[Content_Types].xml", "word/document.xml", "_rels/.rels",
])
def test_missing_opc_part_fails_even_when_zip_is_valid(member):
    invalid = _with_part(_docx(), member, None)
    with zipfile.ZipFile(io.BytesIO(invalid)) as z:
        assert z.testzip() is None
    assert not a._validate_docx(invalid)


def test_empty_wordprocessingml_report_is_not_a_successful_docx():
    from docx import Document
    b = io.BytesIO()
    Document().save(b)
    assert not a._validate_docx(b.getvalue())
    assert a._validate_docx(_docx())


def test_wrong_root_relationship_or_content_type_fails():
    original = _docx()
    with zipfile.ZipFile(io.BytesIO(original)) as z:
        ct = z.read("[Content_Types].xml")
        rel = z.read("_rels/.rels")
    altered_ct = ct.replace(
        b"application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml",
        b"application/octet-stream",
    )
    assert altered_ct != ct
    assert not a._validate_docx(_with_part(original, "[Content_Types].xml", altered_ct))
    altered_rel = rel.replace(b"word/document.xml", b"word/missing.xml")
    assert altered_rel != rel
    assert not a._validate_docx(_with_part(original, "_rels/.rels", altered_rel))


def test_document_text_must_really_be_wordprocessingml_not_zip_named_docx():
    from docx import Document
    b = io.BytesIO()
    doc = Document()
    doc.add_paragraph("")  # A Word paragraph element exists, but no report body.
    doc.save(b)
    assert not a._validate_docx(b.getvalue())



def test_unknown_xml_encoding_is_invalid_without_exception():
    original = _docx()
    content = (
        b'<?xml version="1.0" encoding="not-an-encoding"?>'
        b'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>'
    )
    altered = _with_part(original, "[Content_Types].xml", content)
    with zipfile.ZipFile(io.BytesIO(altered)) as archive:
        assert archive.testzip() is None
    assert a._validate_docx(altered) is False


def test_utf16_entity_declarations_cannot_bypass_xml_guard():
    original = _docx()
    doc_xml = (
        '<?xml version="1.0" encoding="utf-16"?>'
        '<!DOCTYPE w:document [<!ENTITY injected "danger">]>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:body><w:p><w:r><w:t>&injected;</w:t></w:r></w:p></w:body>'
        '</w:document>'
    ).encode("utf-16")
    altered = _with_part(original, "word/document.xml", doc_xml)
    with zipfile.ZipFile(io.BytesIO(altered)) as archive:
        assert archive.testzip() is None
    assert a._validate_docx(altered) is False


def test_non_utf8_wordprocessingml_is_not_authorized_even_without_dtd():
    original = _docx()
    doc_xml = (
        '<?xml version="1.0" encoding="utf-16"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:body><w:p><w:r><w:t>visible</w:t></w:r></w:p></w:body>'
        '</w:document>'
    ).encode("utf-16")
    assert not a._validate_docx(_with_part(original, "word/document.xml", doc_xml))

def test_sraf_smoke_prompt_is_explicitly_synthetic_and_disambiguated():
    prompt = a.PROMPT
    assert "本專案" in prompt and "資料檢索" in prompt
    assert "不是半導體光罩" in prompt
    assert "合成測試樣本，非實機驗收結果" in prompt
    assert "不要虛構" in prompt
    assert "尚未驗證" in prompt
    assert "請以繁體中文" in prompt
    assert "98.5%" not in prompt and "127" not in prompt

def test_resume_completed_owned_job_reads_and_downloads_without_post(monkeypatch, tmp_path):
    token = "SECRET_RESUME_TOKEN"
    job_id = "rpt_" + "c" * 32
    docx = _docx()
    monkeypatch.setenv("SRAF_ACCEPTANCE_TOKEN_TEST", token)
    calls = []

    def fake_http(port, method, path, **kwargs):
        calls.append((method, path, kwargs.get("token")))
        assert method == "GET", "resuming an existing Job must never POST"
        if path.endswith("/word"):
            return 200, {b"content-type":
                b"application/vnd.openxmlformats-officedocument.wordprocessingml.document"}, docx
        assert path == "/v1/report/jobs/" + job_id
        return 200, {b"content-type": b"application/json"}, json.dumps({
            "job_id": job_id, "status": "completed",
            "progress": {"phase": "completed"},
        }).encode()

    monkeypatch.setattr(a, "_bounded_http", fake_http)
    args = type("Args", (), {
        "token_env": "SRAF_ACCEPTANCE_TOKEN_TEST",
        "max_seconds": 30, "resume_job": job_id,
    })()
    rows = []
    fd = a._secure_output_dir(tmp_path)
    try:
        assert a._live(9002, object(), args, rows, fd) == 0
    finally:
        os.close(fd)
    assert [row["check"] for row in rows] == [
        "authentication", "report_resume", "report_progress", "report_docx", "report_content"
    ]
    assert rows[1]["reason"] == "existing_job_selected_no_post"
    assert rows[-1]["reason"] == "semantic_grounding_not_verified"
    assert calls == [
        ("GET", "/v1/report/jobs/" + job_id, token),
        ("GET", "/v1/report/jobs/" + job_id + "/word", token),
    ]
    assert len(list(tmp_path.glob("report-*.docx"))) == 1
    assert job_id not in json.dumps(rows, ensure_ascii=False)
    assert token not in json.dumps(rows, ensure_ascii=False)


def test_resume_job_inaccessible_owner_never_downloads_or_posts(monkeypatch, tmp_path):
    token = "SECRET_OTHER_OWNER"
    job_id = "rpt_" + "b" * 32
    monkeypatch.setenv("SRAF_ACCEPTANCE_TOKEN_TEST", token)
    calls = []

    def fake_http(port, method, path, **kwargs):
        calls.append((method, path))
        assert method == "GET" and path == "/v1/report/jobs/" + job_id
        return 404, {b"content-type": b"application/json"}, b'{"detail":"not found"}'
    monkeypatch.setattr(a, "_bounded_http", fake_http)
    args = type("Args", (), {
        "token_env": "SRAF_ACCEPTANCE_TOKEN_TEST",
        "max_seconds": 30, "resume_job": job_id,
    })()
    with pytest.raises(a.ObservationError):
        a._live(9002, object(), args, [], tmp_path)
    assert calls == [("GET", "/v1/report/jobs/" + job_id)]


@pytest.mark.parametrize("argv", [
    ["--resume-job", "rpt_123"],
    ["--resume-job", ""],
    ["--resume-job", "rpt_" + "A" * 32],
    ["--resume-job", "rpt_" + "a" * 32, "--live-report"],
    ["--resume-job", "rpt_" + "a" * 32, "--no-network"],
])
def test_resume_mode_invalid_arguments_rejected_before_io(argv, monkeypatch):
    monkeypatch.setattr(a, "_secure_output_dir", lambda path: (_ for _ in ()).throw(
        AssertionError("must not open output before invalid args are rejected")))
    with pytest.raises(SystemExit) as exc:
        a.main(argv)
    assert exc.value.code == 2

def test_resume_cancelled_job_is_terminal_and_never_downloads(monkeypatch, tmp_path):
    token = "SECRET_CANCELLED"
    job_id = "rpt_" + "d" * 32
    monkeypatch.setenv("SRAF_ACCEPTANCE_TOKEN_TEST", token)
    calls = []
    def fake_http(port, method, path, **kwargs):
        calls.append((method, path))
        assert method == "GET" and path == "/v1/report/jobs/" + job_id
        return 200, {b"content-type": b"application/json"}, json.dumps({
            "job_id": job_id, "status": "cancelled",
            "progress": {"phase": "cancelled"},
        }).encode()
    monkeypatch.setattr(a, "_bounded_http", fake_http)
    monkeypatch.setattr(a.time, "sleep", lambda seconds: (
        (_ for _ in ()).throw(AssertionError("cancelled must not sleep"))))
    args = type("Args", (), {
        "token_env": "SRAF_ACCEPTANCE_TOKEN_TEST",
        "max_seconds": 30, "resume_job": job_id,
    })()
    rows = []
    assert a._live(9002, object(), args, rows, tmp_path) == 1
    assert calls == [("GET", "/v1/report/jobs/" + job_id)]
    assert rows[-1]["check"] == "report_progress"
    assert rows[-1]["status"] == "FAIL"


@pytest.mark.parametrize("case", ["missing_account", "relative_home", "root_home", "missing_home",
                                 "symlink_home", "writable_home", "unsafe_existing_output"])
def test_default_home_rejection_precedes_configuration_and_live_io(monkeypatch, tmp_path, capsys, case):
    import pwd
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(a, "ROOT", tmp_path)
    home = tmp_path / "home"
    if case == "missing_account":
        def missing(_):
            raise KeyError("private account")
        monkeypatch.setattr(pwd, "getpwuid", missing)
    elif case == "relative_home":
        _account_home(monkeypatch, "relative")
    elif case == "root_home":
        _account_home(monkeypatch, "/")
    else:
        _account_home(monkeypatch, home)
        if case == "symlink_home":
            outside = tmp_path / "outside"
            outside.mkdir()
            home.symlink_to(outside, target_is_directory=True)
        elif case != "missing_home":
            home.mkdir(mode=0o700)
            if case == "writable_home":
                home.chmod(0o777)
            elif case == "unsafe_existing_output":
                (home / ".sraf-acceptance-results").mkdir(mode=0o755)
    def forbid(*args, **kwargs):
        pytest.fail("configuration or network attempted before output authorization")
    monkeypatch.setattr(a, "_effective_runtime_config", forbid)
    monkeypatch.setattr(a, "_quick", forbid)
    monkeypatch.setattr(a, "_live", forbid)
    try:
        assert a.main(["--live-report"]) == 2
        output = capsys.readouterr().out
        assert "reason=output_dir_unverified" in output
        assert "--output-dir" in output
        assert str(tmp_path) not in output
        assert not list(tmp_path.rglob("*.json"))
        assert not list(tmp_path.rglob("*.docx"))
        assert not (tmp_path / "sraf-acceptance-results").exists()
        if case == "unsafe_existing_output":
            assert (home / ".sraf-acceptance-results").stat().st_mode & 0o777 == 0o755
        if case == "symlink_home":
            assert list(outside.iterdir()) == []
    finally:
        if case == "writable_home":
            home.chmod(0o700)


def test_explicit_output_override_does_not_lookup_account_home(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(a, "ROOT", tmp_path)
    def forbid():
        pytest.fail("explicit path must not resolve account home")
    monkeypatch.setattr(a, "_default_output_dir", forbid)
    monkeypatch.setattr(a, "_effective_runtime_config", lambda root: {})
    monkeypatch.setattr(a, "_api_bind_endpoint", lambda cfg: (
        {"configuration": "RESOLVED", "port": 9002}, "127.0.0.1"))
    def quick(port, cfg, rows, suite, no_network):
        assert no_network is True
        rows.extend(a._row(key, "PASS", "synthetic") for key in
                    ("api_health", "ui_page", "ui_javascript", "ui_stylesheet"))
        return None
    monkeypatch.setattr(a, "_quick", quick)
    folder = tmp_path / "explicit-private"
    assert a.main(["--output-dir", str(folder), "--no-network"]) == 0
    assert len(list(folder.glob("*.json"))) == 1
    assert not (tmp_path / ".sraf-acceptance-results").exists()


def test_help_never_resolves_account_home(monkeypatch, capsys):
    def forbid():
        pytest.fail("help must not resolve account home")
    monkeypatch.setattr(a, "_default_output_dir", forbid)
    with pytest.raises(SystemExit) as err:
        a.main(["--help"])
    assert err.value.code == 0
    assert ".sraf-acceptance-results" in capsys.readouterr().out
