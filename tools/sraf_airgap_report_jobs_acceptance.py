#!/usr/bin/env python3
"""Operator-run, offline-capable Report Job deployment acceptance.

Default: read-only local API/static and bounded network diagnostics; never login,
invoke a model, create a Job, import the API, or require Node.js.
--live-report: explicit authorized production Job (one POST, polling, DOCX).
Use the *deployed SRAF application's Python interpreter* with its existing
requirements installed (dotenv, pyodbc etc. imported by reused OFF-1 probes).
Offline operation needs no pip, internet, Node.js, proxies, or new packages;
this CLI is NOT an independent stdlib-only tool. No telemetry or retries.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import getpass
import hashlib
import io
import json
import os
from pathlib import Path
import re
import socket
import stat
import sys
import time
import zipfile
import zlib
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.sraf_private_report_store import ObservationError, _secure_output_dir, _secure_write
from tools.sraf_airgap_off1_probes import _http_get
from tools.sraf_airgap_off1b_api_http import _observe as api_health_observe
from tools.sraf_airgap_off1b_auto import (
    _api_bind_endpoint, _effective_runtime_config, _observe as tcp_observe,
)
from tools.sraf_airgap_off1s_api_listener import (
    attest_api_listener, listener_still_expected,
)

SCHEMA = "sraf_airgap_report_jobs_acceptance_v1"
MODE = "PARTIAL_ONLY_NOT_AIRGAP_CERTIFICATION"
MAX_JSON = 32768
MAX_DOCX = 16 * 1024 * 1024
# Synthetic smoke request, NOT evidence of a real deployment acceptance.
# Context must disambiguate this system from semiconductor lithography SRAF.
# Never supply fabricated metrics that could be mistaken for operator results.
PROMPT = (
    "請以繁體中文產生一份『SRAF 核心報告系統：文件產製功能的合成測試樣本』。"
    "本題的 SRAF 專指本專案的資料檢索、Agent 分析及 Word 報告系統，"
    "不是半導體光罩的 Sub-Resolution Assist Feature。"
    "目前沒有提供任何實際部署環境的測試紀錄、數據或可查證的來源。"
    "本文只供 Report Job 與 DOCX 結構連通性測試，不代表正式驗收；"
    "請在標題、摘要與結論明確註明『合成測試樣本，非實機驗收結果』。"
    "不要虛構案例數、通過率、執行日期、版本、效能、授權、上線或合格結論，"
    "也不要聲稱已查詢 Elasticsearch、SQL、LLM 日誌、CI 或實機。"
    "可列出待驗證項目（API/healthz、ES TLS、SQL、LLM、Report Job、DOCX），"
    "所有未提供證據的項目均標註『尚未驗證』，不得自行填入 PASS。"
)
PHASES = frozenset(("queued", "unobserved", "agent_execution", "docx_export",
                    "finalizing", "completed", "failed", "interrupted", "cancelled"))
STATES = frozenset(("queued", "running", "completed", "failed", "interrupted", "cancelled"))
FAILURES = frozenset(("timeout", "rate_limited", "provider_unavailable", "execution_error",
                      "ollama_code_output_stalled"))
STATIC = (
    ("ui_page", "/report-jobs", b'report_jobs_ui.js'),
    ("ui_javascript", "/static/report_jobs_ui.js", b'/v1/report/jobs'),
    ("ui_stylesheet", "/static/report_jobs_ui.css", b''),
)


def _row(name: str, status: str, reason: str, **values):
    return {"check": name, "status": status, "reason": reason, **values}


def _guard(proof, port: int):
    if proof is None or proof.port != port or not listener_still_expected(ROOT, proof):
        raise ObservationError("listener_identity_changed")


def _bounded_http(port: int, method: str, path: str, *, payload=None, token=None,
                  proof=None, max_body=MAX_JSON, timeout=12.0):
    """Strict numeric-loopback HTTP/1.1 with single absolute monotonic deadline.

    Check OFF-1S process/socket identity on an ALREADY CONNECTED socket before
    sending any credential (including login password) and again after reading.
    No urllib, DNS, redirects, proxy, netrc, chunked/decompression or retry.
    """
    if method not in ("POST", "GET") or not path.startswith("/") or re.fullmatch(
        r"/[A-Za-z0-9/_-]+", path
    ) is None:
        raise ObservationError("request_shape_invalid")
    if not isinstance(port, int) or not 1 <= port <= 65535:
        raise ObservationError("port_invalid")
    if proof is None:
        raise ObservationError("listener_unverified")
    body = b"" if payload is None else json.dumps(
        payload, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    if len(body) > 8192:
        raise ObservationError("request_too_large")
    if token is not None and (
        not isinstance(token, str) or len(token) > 4096
        or not all(33 <= ord(ch) <= 126 for ch in token)
    ):
        raise ObservationError("credential_invalid")
    header = (
        f"{method} {path} HTTP/1.1\r\n"
        f"Host: 127.0.0.1:{port}\r\n"
        "Accept: application/json\r\n"
        "Accept-Encoding: identity\r\n"
        "Connection: close\r\n"
    )
    if method == "POST":
        header += f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n"
    if token is not None:
        header += f"Authorization: Bearer {token}\r\n"
    packet = header.encode("ascii") + b"\r\n" + body
    deadline = time.monotonic() + timeout
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.settimeout(timeout)
        sock.connect(("127.0.0.1", port))
        _guard(proof, port)
        # OFF-1S verification is itself bounded but can consume the HTTP
        # budget. Never send credentials or a non-idempotent Job POST after
        # the absolute deadline: there must be positive time remaining.
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ObservationError("http_deadline")
        sock.settimeout(remaining)
        sock.sendall(packet)
        frame = bytearray()
        while b"\r\n\r\n" not in frame:
            left = deadline - time.monotonic()
            if left <= 0:
                raise ObservationError("http_deadline")
            sock.settimeout(left)
            part = sock.recv(min(4096, max_body + 4100 - len(frame)))
            if not part:
                raise ObservationError("http_incomplete")
            frame.extend(part)
            if len(frame) > max_body + 4100:
                raise ObservationError("http_oversized")
        raw_header, rest = bytes(frame).split(b"\r\n\r\n", 1)
        if len(raw_header) > 4096:
            raise ObservationError("http_header_oversized")
        lines = raw_header.split(b"\r\n")
        if re.fullmatch(rb"HTTP/1\.[01] [1-5][0-9]{2}(?: [\x20-\x7e]{0,100})?", lines[0]) is None:
            raise ObservationError("http_status_invalid")
        status = int(lines[0][9:12])
        headers = {}
        for line in lines[1:]:
            if b":" not in line:
                raise ObservationError("http_header_invalid")
            name, value = line.split(b":", 1)
            if re.fullmatch(rb"[A-Za-z0-9-]+", name) is None:
                raise ObservationError("http_header_invalid")
            key = name.lower()
            if key in headers or b"\x00" in value or b"\r" in value or b"\n" in value:
                raise ObservationError("http_header_invalid")
            headers[key] = value.strip()
        if b"transfer-encoding" in headers or b"content-encoding" in headers:
            raise ObservationError("http_encoding_unsupported")
        length = headers.get(b"content-length", b"")
        if re.fullmatch(rb"[0-9]{1,8}", length) is None or int(length) > max_body:
            raise ObservationError("http_length_invalid")
        expected = int(length)
        if len(rest) > expected:
            raise ObservationError("http_extra_bytes")
        chunks = [rest]
        count = len(rest)
        while count < expected:
            left = deadline - time.monotonic()
            if left <= 0:
                raise ObservationError("http_deadline")
            sock.settimeout(left)
            part = sock.recv(min(65536, expected - count))
            if not part:
                raise ObservationError("http_incomplete")
            chunks.append(part)
            count += len(part)
        _guard(proof, port)
        if time.monotonic() >= deadline:
            raise ObservationError("http_deadline")
        return status, headers, b"".join(chunks)
    except (TimeoutError, socket.timeout):
        raise ObservationError("http_deadline") from None
    except OSError:
        raise ObservationError("http_transport_unavailable") from None
    finally:
        sock.close()


def _json_response(status, headers, raw, expected_status):
    if status != expected_status:
        raise ObservationError("http_status_" + str(status))
    if headers.get(b"content-type", b"").split(b";", 1)[0].strip().lower() != b"application/json":
        raise ObservationError("http_media_invalid")
    try:
        result = json.loads(raw.decode("utf-8"))
    except (UnicodeError, ValueError, RecursionError):
        raise ObservationError("http_json_invalid") from None
    if not isinstance(result, dict):
        raise ObservationError("http_json_invalid")
    return result


# These namespaces are standard WordprocessingML/OPC names, not LLM output.
_WORD_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
_RELS_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_OFFICE_REL = ("http://schemas.openxmlformats.org/"
               "officeDocument/2006/relationships/officeDocument")
_DOC_CONTENT_TYPE = (
    "application/vnd.openxmlformats-officedocument."
    "wordprocessingml.document.main+xml"
)
_MAX_DOCUMENT_XML = 16 * 1024 * 1024
_MAX_META_XML = 512 * 1024


def _ooxml_report_content_is_valid(z: zipfile.ZipFile) -> bool:
    """Basic OPC linkage, Word XML shape and nonempty report paragraph.

    This is stronger than ZIP+CRC but NOT a guarantee of MS Word rendering,
    report meaning or source correctness. Never expose XML in diagnostics.
    """
    def load_xml(name: str, bound: int):
        info = z.getinfo(name)
        if not 0 < info.file_size <= bound:
            return None
        raw = z.read(name)
        # The SRAF Word exporter emits UTF-8 OOXML. Reject UTF-16 and
        # alternate byte encodings before searching for XML markup: otherwise
        # UTF-16 NUL interleaving can hide <!DOCTYPE / <!ENTITY from a byte
        # scan, and ElementTree may expand internal entities.
        if b"\x00" in raw or raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            return None
        try:
            raw.decode("utf-8")
        except UnicodeError:
            return None
        declaration = re.match(rb"\s*<\?xml\b[^>]{0,256}\?>", raw, re.IGNORECASE)
        if declaration:
            encoding = re.search(
                rb"\bencoding\s*=\s*['\"]([^'\"]+)['\"]",
                declaration.group(0), re.IGNORECASE,
            )
            if encoding and encoding.group(1).lower() not in (
                b"utf-8", b"us-ascii",
            ):
                return None
        # Valid XML DTD markup has ASCII delimiter bytes under UTF-8/ASCII.
        if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
            return None
        try:
            return ET.fromstring(raw)
        except (ET.ParseError, ValueError, RecursionError, LookupError):
            return None

    try:
        ct = load_xml("[Content_Types].xml", _MAX_META_XML)
        rels = load_xml("_rels/.rels", _MAX_META_XML)
        doc = load_xml("word/document.xml", _MAX_DOCUMENT_XML)
    except (KeyError, ValueError, RuntimeError, OSError,
            EOFError, zlib.error, zipfile.BadZipFile):
        return False
    if ct is None or rels is None or doc is None:
        return False
    if ct.tag != f"{{{_CT_NS}}}Types" or rels.tag != f"{{{_RELS_NS}}}Relationships":
        return False
    if doc.tag != f"{{{_WORD_NS}}}document":
        return False
    content_type = any(
        child.tag == f"{{{_CT_NS}}}Override"
        and child.get("PartName") == "/word/document.xml"
        and child.get("ContentType") == _DOC_CONTENT_TYPE
        for child in ct
    )
    office_target = any(
        child.tag == f"{{{_RELS_NS}}}Relationship"
        and child.get("Type") == _OFFICE_REL
        and child.get("Target") in ("word/document.xml", "/word/document.xml")
        and child.get("TargetMode") != "External"
        for child in rels
    )
    body = doc.find(f"{{{_WORD_NS}}}body")
    if not content_type or not office_target or body is None:
        return False
    # A completed SRAF report must have at least one nonblank text run in a
    # paragraph (including one inside a table). Empty/skeleton DOCX is FAIL.
    return any(
        run.text and run.text.strip()
        for para in body.iter(f"{{{_WORD_NS}}}p")
        for run in para.iter(f"{{{_WORD_NS}}}t")
    )


def _validate_docx(raw: bytes):
    if not 0 < len(raw) <= MAX_DOCX:
        return False
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            names = z.namelist()
            if not 2 <= len(names) <= 1000 or len(names) != len(set(names)):
                return False
            if not {"[Content_Types].xml", "word/document.xml"} <= set(names):
                return False
            total = 0
            for info in z.infolist():
                parts = info.filename.split("/")
                if (info.filename.startswith("/") or "\\" in info.filename
                        or ".." in parts or "." in parts
                        or stat.S_IFMT(info.external_attr >> 16) == stat.S_IFLNK):
                    return False
                total += info.file_size
                if total > 64 * 1024 * 1024:
                    return False
            return (z.testzip() is None and
                    _ooxml_report_content_is_valid(z))
    except (OSError, ValueError, RuntimeError, EOFError, zlib.error, zipfile.BadZipFile):
        return False


def _quick(port: int, cfg: dict, rows: list, suite: str, no_network: bool):
    health = api_health_observe(cfg, no_network=no_network)
    hstat = health["http_probe"]
    rows.append(_row("api_health", hstat, str(health["reason"])))
    for name, path, marker in STATIC:
        if no_network:
            rows.append(_row(name, "SKIP", "network_disabled"))
            continue
        status, raw = _http_get(port, path)
        valid = status == 200 and raw is not None and (not marker or marker in raw)
        rows.append(_row(name, "PASS" if valid else "FAIL",
                         "asset_observed" if valid else "asset_unavailable"))
    if suite == "diagnose":
        for service in ("api", "es", "llm"):
            observed = tcp_observe(service, cfg, no_network=no_network)
            rows.append(_row("tcp_" + service, observed["tcp_probe"],
                             str(observed["reason"])))
    proof = None if no_network else attest_api_listener(ROOT, str(port))
    rows.append(_row("api_listener", "PASS" if proof else "SKIP",
                     "api_listener_attested" if proof else
                     "network_disabled" if no_network else "api_listener_unverified"))
    return proof


def _live(port: int, proof, args, rows: list, result_fd: int):
    if proof is None:
        rows.append(_row("live_report", "SKIP", "listener_unverified_no_credentials_sent"))
        return 2
    token = None
    if args.token_env:
        token = os.environ.get(args.token_env, "")
        if not token:
            rows.append(_row("authentication", "SKIP", "token_env_missing"))
            return 2
        rows.append(_row("authentication", "PASS", "operator_token_supplied"))
    else:
        if not sys.stdin.isatty():
            rows.append(_row("authentication", "SKIP", "interactive_login_required"))
            return 2
        username = args.username or input("SRAF username: ").strip()
        password = getpass.getpass("SRAF password: ")
        if not username or not password:
            rows.append(_row("authentication", "FAIL", "login_input_empty"))
            return 1
        try:
            response = _bounded_http(port, "POST", "/v1/auth/login",
                                     payload={"username": username, "password": password},
                                     proof=proof)
            login = _json_response(*response, expected_status=200)
            token = login.get("access_token")
            if not isinstance(token, str) or not token:
                raise ObservationError("login_token_invalid")
            rows.append(_row("authentication", "PASS", "login_authenticated"))
        finally:
            password = None
    existing = getattr(args, "resume_job", None)
    if existing is not None:
        # Exact operator-supplied ID, independently validated by CLI parser.
        # Never POST a second Job; always enforce owner-scoped GET afterward.
        if not isinstance(existing, str) or re.fullmatch(r"rpt_[0-9a-f]{32}", existing) is None:
            raise ObservationError("resume_job_id_invalid")
        job_id = existing
        rows.append(_row("report_resume", "PASS", "existing_job_selected_no_post"))
    else:
        payload = {"prompt": PROMPT, "filename": "SRAF_部署驗收.docx"}
        job = _json_response(*_bounded_http(
            port, "POST", "/v1/report/jobs", payload=payload, token=token, proof=proof
        ), expected_status=202)
        job_id = job.get("job_id")
        if not isinstance(job_id, str) or re.fullmatch(r"rpt_[0-9a-f]{32}", job_id) is None:
            raise ObservationError("job_create_shape_invalid")
        rows.append(_row("report_create", "PASS", "job_created"))
    start = time.monotonic()
    phases = []
    state = "running"
    while time.monotonic() - start < args.max_seconds:
        response = _bounded_http(port, "GET", "/v1/report/jobs/" + job_id,
                                 token=token, proof=proof)
        info = _json_response(*response, expected_status=200)
        if info.get("job_id") != job_id:
            raise ObservationError("job_owner_identity_mismatch")
        state = info.get("status")
        progress = info.get("progress")
        if state not in STATES or not isinstance(progress, dict):
            raise ObservationError("job_progress_invalid")
        phase = progress.get("phase")
        if phase not in PHASES:
            raise ObservationError("job_phase_unknown")
        if not phases or phases[-1] != phase:
            phases.append(phase)
            if len(phases) > 32:
                raise ObservationError("job_phase_sequence_unbounded")
        if state in ("completed", "failed", "interrupted", "cancelled"):
            break
        time.sleep(3)
    else:
        rows.append(_row("report_progress", "SKIP", "observation_budget_exceeded",
                         phases=phases, duration_seconds=round(time.monotonic() - start)))
        return 2
    failure = progress.get("failure_category")
    rows.append(_row("report_progress", "PASS" if state == "completed" else "FAIL",
                     "job_completed" if state == "completed" else "job_terminal_failure",
                     phases=phases, duration_seconds=round(time.monotonic() - start),
                     failure_category=(
                         failure if state == "failed" and isinstance(failure, str)
                         and failure in FAILURES else None
                     )))
    if state != "completed":
        return 1
    http_status, headers, word = _bounded_http(
        port, "GET", "/v1/report/jobs/" + job_id + "/word", token=token,
        proof=proof, max_body=MAX_DOCX, timeout=60.0
    )
    valid = (http_status == 200 and
             headers.get(b"content-type", b"").split(b";", 1)[0].lower() ==
             b"application/vnd.openxmlformats-officedocument.wordprocessingml.document"
             and _validate_docx(word))
    if not valid:
        rows.append(_row("report_docx", "FAIL", "docx_invalid"))
        return 1
    filename = ("report-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                + "-" + os.urandom(5).hex() + ".docx")
    _secure_write(filename, word, result_fd)
    rows.append(_row("report_docx", "PASS", "docx_integrity_checked",
                     size_bytes=len(word), sha256=hashlib.sha256(word).hexdigest()))
    # Content provenance is not established by successful OOXML verification.
    rows.append(_row("report_content", "SKIP", "semantic_grounding_not_verified"))
    return 0


def _default_output_dir() -> Path:
    """Use the effective account's home, never CWD, ROOT or inherited HOME."""
    if os.name != "posix":
        raise ObservationError("account_home_unverified")
    import pwd

    try:
        home = Path(pwd.getpwuid(os.geteuid()).pw_dir)
    except (KeyError, OSError, TypeError, ValueError):
        raise ObservationError("account_home_unverified") from None
    if not home.is_absolute() or ".." in home.parts or home == Path("/") or str(home).startswith("//"):
        raise ObservationError("account_home_unverified")
    # Do not resolve symlinks: the existing dirfd guard must inspect every
    # original path component. It creates only this final private directory.
    return home / ".sraf-acceptance-results"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=("quick", "diagnose"), default="quick")
    parser.add_argument("--no-network", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--live-report", action="store_true",
                      help="EXPLICIT permission: create one real LLM/Agent job")
    mode.add_argument("--resume-job", metavar="rpt_ID", default=None,
                      help="Read/poll/download an EXISTING owned Job; never create a Job")
    parser.add_argument("--username", default=None, help="SRAF username; password prompted")
    parser.add_argument("--token-env", default=None,
                        help="Name of environment variable holding existing scoped token")
    parser.add_argument("--max-seconds", type=int, default=1200)
    parser.add_argument("--output-dir", type=Path, default=None,
                        help="Trusted private evidence directory (default: effective Unix account home/.sraf-acceptance-results)")
    args = parser.parse_args(argv)
    if (args.live_report or args.resume_job is not None) and args.no_network:
        parser.error("authenticated Report Job observation is incompatible with --no-network")
    if args.resume_job is not None and re.fullmatch(r"rpt_[0-9a-f]{32}", args.resume_job) is None:
        parser.error("invalid --resume-job: expected rpt_ followed by 32 lowercase hex characters")
    if args.token_env and re.fullmatch(r"[A-Z_][A-Z0-9_]{0,63}", args.token_env) is None:
        parser.error("invalid --token-env NAME")
    if not 30 <= args.max_seconds <= 3600:
        parser.error("--max-seconds must be between 30 and 3600")
    if Path.cwd().resolve() != ROOT:
        print("SRAF_ACCEPTANCE=INCOMPLETE reason=run_from_repository_root")
        return 2
    rows = []
    report = {"schema": SCHEMA, "mode": MODE, "suite": args.suite,
              "live_report_requested": args.live_report, "resume_report_requested": bool(args.resume_job), "checks": rows,
              "full_airgap_acceptance": "NOT_TESTED",
              "browser_visual_acceptance": "NOT_TESTED",
              "es_sql_provider_provenance": "NOT_TESTED",
              "report_content_grounding": "NOT_TESTED"}
    code = 2
    result_fd = None
    try:
        if args.output_dir is None:
            args.output_dir = _default_output_dir()
        result_fd = _secure_output_dir(args.output_dir)
        cfg = _effective_runtime_config(ROOT)
        endpoint, host = _api_bind_endpoint(cfg)
        if endpoint["configuration"] != "RESOLVED" or host != "127.0.0.1":
            raise ObservationError("api_port_invalid")
        port = int(endpoint["port"])
        proof = _quick(port, cfg, rows, args.suite, args.no_network)
        required = [r for r in rows if r["check"] in
                    ("api_health", "ui_page", "ui_javascript", "ui_stylesheet")
                    or (args.suite == "diagnose" and r["check"].startswith("tcp_"))]
        code = (1 if any(r["status"] == "FAIL" for r in required) else
                2 if any(r["status"] != "PASS" for r in required) else 0)
        if (args.live_report or args.resume_job is not None) and code == 0:
            code = _live(port, proof, args, rows, result_fd)
        elif args.live_report or args.resume_job is not None:
            rows.append(_row("live_report" if args.live_report else "report_resume",
                             "SKIP", "quick_checks_not_passed"))
    except ObservationError as exc:
        rows.append(_row("operator", "SKIP" if "unverified" in exc.code else "FAIL", exc.code))
        code = 2 if "unverified" in exc.code else 1
    except (OSError, ValueError, RuntimeError, EOFError, KeyboardInterrupt):
        rows.append(_row("operator", "SKIP", "operator_environment_or_transport_unavailable"))
        code = 2
    if result_fd is None:
        # Never follow a rejected --output-dir on the error/evidence path.
        print("SRAF_REPORT_JOBS_ACCEPTANCE=INCOMPLETE reason=output_dir_unverified")
        print("Use a trusted private account-home directory or explicitly specify --output-dir; do not relax permissions.")
        return 2
    report["result"] = "PASS_PARTIAL" if code == 0 else "FAIL" if code == 1 else "INCOMPLETE"
    report["exit_code"] = code
    report["completed_at_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    try:
        name = "report-jobs-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + os.urandom(3).hex() + ".json"
        _secure_write(name, json.dumps(
            report, ensure_ascii=False, indent=2, sort_keys=True
        ).encode("utf-8"), result_fd)
        print("SRAF_REPORT_JOBS_ACCEPTANCE=" + report["result"])
        for r in rows:
            print(r["check"] + "=" + r["status"] + " reason=" + r["reason"])
            failure = r.get("failure_category")
            if r["check"] == "report_progress" and r["status"] == "FAIL" and failure in FAILURES:
                print("REPORT_JOB_FAILURE_CATEGORY=" + failure)
        print("EVIDENCE_FILE=" + str(args.output_dir / name))
    except (OSError, ObservationError):
        print("SRAF_REPORT_JOBS_ACCEPTANCE=INCOMPLETE reason=evidence_write_unavailable")
        return 2
    finally:
        os.close(result_fd)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
