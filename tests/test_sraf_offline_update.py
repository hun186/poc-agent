"""Exercise an offline Git delta against private, synthetic deployment copies."""
from contextlib import closing
from io import BytesIO
import json
import os
import secrets
import shutil
import site
import socket
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
import zipfile

import pytest
import requests

from tools import sraf_offline_update as update
from tools.deployment_manifest import ManifestError, sha256_bytes
from sra_api.services.report_job_store import ReportJobStore

CLI_ROOT = Path(__file__).resolve().parents[1]
STATIC = "sra_api/static/system_settings.js"
ADDED = "sra_api/static/extra.css"
REMOVED = "sra_api/static/legacy.css"


def commit(repo, message):
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "--quiet", "-m", message], check=True)
    return subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()


@pytest.fixture
def package(tmp_path, monkeypatch):
    monkeypatch.delenv("LOCK_FILE", raising=False)
    for key in (*update.OPTIONAL_SERVICES, *update.STATE_KEYS, "APP_ENV"):
        monkeypatch.delenv(key, raising=False)
    repo = tmp_path / "reviewed"
    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    for key, value in (("user.name", "Fixture"), ("user.email", "fixture@example.invalid")):
        subprocess.run(["git", "-C", str(repo), "config", key, value], check=True)
    paths = {
        STATIC: b"const fixture = 1;\n", REMOVED: b".fixture {color: black}\n",
        "requirements.txt": b"requests>=2.31.0\nidna>=2\n",
        "config/auth/bootstrap_superusers.example.json": b'{"synthetic":"local example protection"}',
        "run_sra_api.sh": b"#!/usr/bin/env bash\n",
    }
    for name, content in paths.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    base = commit(repo, "fixture base")
    (repo / STATIC).write_text("const fixture = 2;\n")
    (repo / REMOVED).unlink()
    (repo / ADDED).write_text(".fixture {color: green}\n")
    target = commit(repo, "fixture target")
    archive = tmp_path / "reviewed.zip"
    result = update.build(repo, base, target, archive)
    assert result["base"] == base and result["target"] == target
    deployment = tmp_path / "deployment"
    deployment.mkdir(mode=0o700)
    for name, content in paths.items():
        path = deployment / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    (deployment / update.LOCK).touch()
    synthetic_state = {
        ".env.local": b"MODEL_ID=fixture\nREQUIREMENT_PIPELINE_ENABLED=false\n",
        ".sra_users.json": b'{"fixture":"owner"}',
        ".sra_users.json.report-writing/preferences.json": b'{"style":"fixture"}',
        ".api_jobs/reports/preserved.docx": b"word fixture",
        ".agent_sessions/fixture.json": b'{"messages":[]}',
        "config/requirements/private/source.json": b'{"local":"preserved"}',
        "state/scheduled-history.json": b'{"status":"completed"}',
    }
    for name, content in synthetic_state.items():
        path = deployment / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    db = deployment / ".api_jobs/jobs.sqlite3"
    ReportJobStore(db).initialize()
    with closing(sqlite3.connect(db)) as con, con:
        con.execute("CREATE TABLE sraf_report_job_inputs (fixture BLOB)")
        con.execute("INSERT INTO sraf_report_job_inputs VALUES (?)", (b"preserve-fixed-evidence",))
    synthetic_state[".api_jobs/jobs.sqlite3"] = db.read_bytes()
    return repo, base, target, archive, result["package_sha256"], deployment, synthetic_state


def invoke(package, source=None, *args):
    _, _, _, archive, pin, deployment, _ = package
    result = subprocess.run([
        sys.executable, "-B", "-m", "tools.sraf_offline_update", "preflight",
        "--deployment", str(source or deployment), "--package", str(archive),
        "--sha256", pin, *args,
    ], cwd=CLI_ROOT, capture_output=True, text=True)
    assert not result.stderr, result.stderr
    return result.returncode, json.loads(result.stdout)


def test_delta_stages_update_and_rollback_while_preserving_current_data(package, tmp_path):
    repo, base, target, archive, pin, deployment, state = package
    duplicate = tmp_path / "duplicate.zip"
    assert update.build(repo, base, target, duplicate)["package_sha256"] == pin
    assert archive.read_bytes() == duplicate.read_bytes()
    with zipfile.ZipFile(archive) as z:
        assert set(z.namelist()) == {update.MANIFEST, "before/" + STATIC, "after/" + STATIC,
                                    "before/" + REMOVED, "after/" + ADDED}
        assert b"local example protection" not in z.read(update.MANIFEST)
    status, plan = invoke(package)
    assert status == 0 and plan["status"] == "ready_to_stage" and plan["installed_baseline_verified"], plan
    assert plan["current"] == base and plan["target"] == target
    assert plan["program"] == {STATIC: "update", REMOVED: "delete", ADDED: "add"}
    assert not (deployment / ADDED).exists()
    staged = tmp_path / "staged"
    status, plan = invoke(package, deployment, "--stage", str(staged))
    assert status == 0 and plan["status"] == "staged", plan
    assert not (staged / REMOVED).exists() and (deployment / REMOVED).exists()
    assert (staged / STATIC).read_bytes() != (deployment / STATIC).read_bytes()
    assert staged.stat().st_mode & 0o777 == 0o700
    for name, data in state.items():
        assert (deployment / name).read_bytes() == (staged / name).read_bytes() == data
    assert (deployment / ".env.local").stat().st_ino != (staged / ".env.local").stat().st_ino

    # Rollback stages the old program with the latest data from the updated site.
    fresh = b"created after update"
    (staged / ".api_jobs/reports/new.docx").write_bytes(fresh)
    restored = tmp_path / "restored"
    status, plan = invoke(package, staged, "--rollback", "--stage", str(restored))
    assert status == 0 and plan["status"] == "staged"
    assert plan["current"] == target and plan["target"] == base
    assert (restored / STATIC).read_bytes() == (deployment / STATIC).read_bytes()
    assert (restored / REMOVED).is_file() and not (restored / ADDED).exists()
    assert (restored / ".api_jobs/reports/new.docx").read_bytes() == fresh
    for name, data in state.items():
        assert (restored / name).read_bytes() == data


@pytest.mark.parametrize("problem,reason", [
    ("digest", "package_digest_or_size"),
    ("mixed", "installed_program_drift"),
    ("extra", "installed_program_drift"),
    ("extra_root_program", "installed_program_drift"),
    ("schema", "report_schema_migration_or_incompatible"),
    ("wal", "sqlite_journal_unverified"),
    ("active", "report_jobs_active"),
    ("sql", "optional_worker_state_unverified"),
    ("home_state_path", "external_state_path"),
    ("absolute_original_state_path", "external_state_path"),
    ("symlink_state_path", "external_state_path"),
    ("lock", "runtime_lock_busy"),
    ("process", "runtime_process_active"),
    ("symlink", "deployment_copy_unsafe"),
])
def test_preflight_and_staging_fail_closed_with_source_intact(package, tmp_path, problem, reason):
    _, _, _, archive, _, root, _ = package
    db = root / ".api_jobs/jobs.sqlite3"
    process = None
    lock = None
    if problem == "digest":
        archive.write_bytes(archive.read_bytes() + b"damage")
    if problem == "mixed":
        (root / STATIC).write_text("const fixture = 2;\n")
    if problem == "extra":
        (root / ADDED).write_text(".stale {}")
    if problem == "extra_root_program":
        (root / "requests.py").write_text("# unmanaged fixture file\n")
    if problem == "schema":
        with closing(sqlite3.connect(db)) as con, con:
            con.execute("PRAGMA user_version=3")
    if problem == "wal":
        Path(str(db) + "-wal").touch()
    if problem == "active":
        with closing(sqlite3.connect(db)) as con, con:
            con.execute("""INSERT INTO report_jobs
                (job_id,status,prompt,filename,session_id,model,options_json,metadata_json,request_hash,created_at,updated_at)
                VALUES ('fixture','queued','fixture','fixture','fixture','fixture','{}','{}','fixture','0','0')""")
    if problem == "sql":
        (root / ".env.local").write_text("REQUIREMENT_SCHEDULER_ENABLED=true\n")
    if problem == "home_state_path":
        (root / ".env.local").write_text("SRA_AUTH_USERS_FILE='  ~/.sra_users.json  '\n")
    if problem == "absolute_original_state_path":
        (root / ".env.local").write_text(f"SRA_AUTH_USERS_FILE={root / '.sra_users.json'}\n")
    if problem == "symlink_state_path":
        (root / "external-state").symlink_to(tmp_path, target_is_directory=True)
        (root / ".env.local").write_text("SRA_AUTH_USERS_FILE=external-state/users.json\n")
    if problem == "lock":
        import fcntl

        lock = (root / update.LOCK).open("rb")
        fcntl.flock(lock, fcntl.LOCK_EX)
    if problem == "process":
        process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)"], cwd=root)
    if problem == "symlink":
        (root / "state/link").symlink_to(tmp_path)
    original = (root / STATIC).read_bytes()
    output = tmp_path / "blocked-stage"
    try:
        status, plan = invoke(package, root, "--stage", str(output))
    finally:
        if process is not None:
            process.terminate()
            process.wait(timeout=5)
        if lock is not None:
            lock.close()
    assert status == 2 and reason in plan["blockers"], plan
    assert not output.exists()
    if problem == "lock":
        assert not plan["installed_baseline_verified"]
        assert plan["program"][STATIC] == "update"
        assert plan["missing_dependencies"] is None
    assert (root / STATIC).read_bytes() == original


def test_dependency_changes_are_explicit_and_no_remote_reference_is_archived(package, tmp_path):
    repo, base, _, _, _, root, _ = package
    (repo / "requirements.txt").write_text("requests>=99\nsraf-fixture-missing==1\n")
    target = commit(repo, "declare changed dependency")
    archive = tmp_path / "deps.zip"
    result = update.build(repo, base, target, archive)
    pin = result["package_sha256"]
    assert result["dependency_changes"] == {
        "added": {"sraf-fixture-missing": "==1"}, "removed": {"idna": ">=2"},
        "changed": {"requests": [">=2.31.0", ">=99"]},
    }
    status, plan = invoke((repo, base, target, archive, pin, root, None))
    assert status == 2, plan
    assert plan["missing_dependencies"] == ["sraf-fixture-missing"]
    assert plan["incompatible_dependencies"] == ["requests"]
    assert "dependency_review_required" in plan["blockers"]

    (repo / "requirements.txt").write_text("requests @ https://fixture.invalid/private\n")
    target = commit(repo, "unsupported direct reference")
    untrusted = tmp_path / "untrusted.zip"
    result = update.build(repo, base, target, untrusted)
    with zipfile.ZipFile(untrusted) as content:
        assert b"fixture.invalid" not in content.read(update.MANIFEST)
    assert result["dependency_changes"] is None


def test_approved_digest_alone_does_not_enable_extra_archive_member(package):
    _, _, _, archive, _, _, _ = package
    buffer = BytesIO(archive.read_bytes())
    with zipfile.ZipFile(buffer, "a", zipfile.ZIP_DEFLATED) as z:
        z.writestr("../unexpected.txt", b"synthetic")
    with pytest.raises(ManifestError, match="path_invalid"):
        update.read_bundle(buffer.getvalue(), sha256_bytes(buffer.getvalue()))


def test_stage_rollback_refuses_incompatible_updated_job(package, tmp_path):
    stage = tmp_path / "staged"
    assert invoke(package, None, "--stage", str(stage))[0] == 0
    with closing(sqlite3.connect(stage / ".api_jobs/jobs.sqlite3")) as con, con:
        con.execute("PRAGMA user_version=5")
    output = tmp_path / "rejected-rollback"
    status, plan = invoke(package, stage, "--rollback", "--stage", str(output))
    assert status == 2 and "report_schema_migration_or_incompatible" in plan["blockers"]
    assert not output.exists()


def test_bundle_and_preflight_execute_with_socket_creation_disabled(package, tmp_path, monkeypatch):
    policy = tmp_path / "no-network"
    policy.mkdir()
    (policy / "sitecustomize.py").write_text(
        "import socket\ndef denied(*a, **k): raise AssertionError('fixture forbids sockets')\n"
        "socket.socket = socket.create_connection = denied\n")
    monkeypatch.setenv("PYTHONPATH", str(policy))
    assert invoke(package)[0] == 0
    repo, base, target, _, _, _, _ = package
    command = [sys.executable, "-B", "-m", "tools.sraf_offline_update", "build", "--repo", str(repo),
               "--base", base, "--target", target, "--output", str(tmp_path / "without-network.zip")]
    assert subprocess.run(command, cwd=CLI_ROOT).returncode == 0


@pytest.mark.skipif(sys.platform != "linux" or not shutil.which("lsof"), reason="real launcher requires Linux and lsof")
def test_staged_runtime_starts_actual_launcher_without_sql_or_egress(tmp_path, monkeypatch):
    for key in (*update.OPTIONAL_SERVICES, *update.STATE_KEYS, "APP_ENV", "LOCK_FILE"):
        monkeypatch.delenv(key, raising=False)
    fixture = tmp_path / "fixture"
    fixture.mkdir(mode=0o700)
    selected = [
        "agent", "api", "batch_scheduler", "config", "data_ingestion", "requirement_scheduler",
        "shared", "sra_api", "app.py", "__init__.py", "python_compat.py", "requirements.txt",
        "run_sra_api.sh", "telemetry.py", "operator_e2e/requirement_e2e_support.py",
    ]
    archive = subprocess.check_output(["git", "archive", "HEAD", "--", *selected], cwd=CLI_ROOT)
    subprocess.run(["tar", "-x", "-C", str(fixture)], input=archive, check=True)
    subprocess.run(["git", "init", "-q", str(fixture)], check=True)
    for key, value in (("user.name", "Fixture"), ("user.email", "fixture@example.invalid")):
        subprocess.run(["git", "-C", str(fixture), "config", key, value], check=True)
    base = commit(fixture, "actual runtime fixture")
    original = (fixture / STATIC).read_bytes()
    marker = b"\n// staged update fixture\n"
    (fixture / STATIC).write_bytes(original + marker)
    target = commit(fixture, "update UI fixture")
    bundle = tmp_path / "actual-runtime.zip"
    pin = update.build(fixture, base, target, bundle)["package_sha256"]
    shutil.rmtree(fixture / ".git")
    (fixture / STATIC).write_bytes(original)
    (fixture / update.LOCK).touch()
    (fixture / ".env.local").write_text("REPORT_MAX_EVIDENCE_SNIPS=250\n")
    ReportJobStore(fixture / ".api_jobs/jobs.sqlite3").initialize()
    package = None, base, target, bundle, pin, fixture, None
    stage = tmp_path / "updated"
    status, plan = invoke(package, fixture, "--stage", str(stage))
    assert status == 0, plan
    assert (stage / STATIC).read_bytes() == original + marker
    assert (stage / ".env.local").read_text() == "REPORT_MAX_EVIDENCE_SNIPS=250\n"

    shim = tmp_path / "egress-fence"
    shim.mkdir()
    (shim / "sitecustomize.py").write_text("""import socket
import pyodbc

original_connect = socket.socket.connect
original_connect_ex = socket.socket.connect_ex
def permit(address):
    if not (isinstance(address, tuple) and address[0] == "127.0.0.1"):
        raise AssertionError("fixture denies external network")

def local_connect(self, address):
    permit(address)
    return original_connect(self, address)
def local_connect_ex(self, address):
    permit(address)
    return original_connect_ex(self, address)
def deny_sql(*args, **kwargs):
    raise AssertionError("fixture denies SQL")
socket.socket.connect = local_connect
socket.socket.connect_ex = local_connect_ex
pyodbc.connect = deny_sql
""")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    # Keep launcher PATH aligned to the interpreter running the fixture.
    # Ubuntu 22.04 installs with /usr/bin/python3.10, while its unqualified
    # python/uvicorn may point at a different interpreter or user site.
    launcher_bin = tmp_path / "launcher-bin"
    launcher_bin.mkdir()
    (launcher_bin / "python").symlink_to(sys.executable)
    uvicorn = launcher_bin / "uvicorn"
    uvicorn.write_text(f"#!{sys.executable}\nfrom uvicorn.main import main\nraise SystemExit(main())\n")
    uvicorn.chmod(0o700)
    password = secrets.token_urlsafe(24)
    import_paths = [str(shim), str(stage)]
    if site.ENABLE_USER_SITE:
        import_paths.append(site.getusersitepackages())
    env = {
        "PATH": os.pathsep.join((str(launcher_bin), os.environ["PATH"])),
        "HOME": str(tmp_path),
        "PYTHONPATH": os.pathsep.join(import_paths),
        "BASE_DIR": str(stage), "PORT": str(port), "APP_ENV": "test",
        "ES_STARTUP_MAPPING_CHECK": "0",
        "SRA_BOOTSTRAP_SUPERUSER_USERNAME": "fixture-owner",
        "SRA_BOOTSTRAP_SUPERUSER_PASSWORD": password,
    }
    process = subprocess.Popen(["bash", str(stage / "run_sra_api.sh")], cwd=stage,
                               env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    try:
        url = f"http://127.0.0.1:{port}"
        with requests.Session() as client:
            client.trust_env = False
            deadline = time.monotonic() + 25
            while time.monotonic() < deadline and process.poll() is None:
                try:
                    if client.get(url + "/healthz", timeout=2).json() == {"ok": True}:
                        break
                except requests.ConnectionError:
                    time.sleep(0.1)
            else:
                pytest.fail("staged launcher did not start: " + str(process.poll()))
            login = client.post(url + "/v1/auth/login", timeout=2,
                                json={"username": "fixture-owner", "password": password})
            assert login.status_code == 200
            auth = {"Authorization": "Bearer " + login.json()["access_token"]}
            settings = client.get(url + "/v1/system-settings", headers=auth, timeout=2)
            assert settings.json()["report_counts"]["ordinary"] == 250
            assert client.get(url + "/static/system_settings.js", timeout=2).content.endswith(marker)
            assert client.get(url + "/v1/requirement-schedules", headers=auth, timeout=2).status_code == 503
            assert not (stage / ".run_sra_api_handoff.identity").exists()
            code, blocked = invoke(package, stage, "--rollback")
            assert code == 2 and blocked["blockers"] == ["runtime_lock_busy"]
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
