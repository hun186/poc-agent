"""Build, preflight and stage a Git-anchored SRAF code delta without deployment."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from importlib import metadata
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import tempfile
import zipfile

from tools.deployment_manifest import (
    ManifestError, canonical_json_bytes, git_file_map, load_policy,
    normalize_manifest_path, read_regular_beneath_root, require_ancestor, require_mode_semantics,
    require_known_root_program_files,
    resolve_commit, sha256_bytes, source_tree_sha, validate_unique_paths,
)
from tools.sraf_airgap_off2_requirements_audit import _LITERAL_REQUIREMENT

POLICY = Path(__file__).with_name("deployment_manifest_policy.json")
MANIFEST = "SRAF_CODE_UPDATE.json"
MAX_ARCHIVE = 32 * 1024 * 1024
MAX_MEMBER = 4 * 1024 * 1024
MAX_FILES = 3000
REQUIREMENTS = "requirements.txt"
LOCK = ".run_sra_api.lock"
# #878 was reviewed as configuration presentation and parser refactoring;
# bind that exception to its exact merged pair, not to writable file names.
REVIEWED_PROGRAM_PAIRS = {
    ("cd148ea95ab01e6f79c90993c669da084af42423", "7235107878bcf7139b6d6535843fdecb22c0c3a6"),
}
STATIC = frozenset({".html", ".js", ".css", ".map", ".png", ".svg"})
SHELL_FILES = frozenset({"run_sra_api.sh"})
STATE_KEYS = (
    "REPORT_JOBS_DB_PATH", "REPORT_JOBS_REPORTS_ROOT", "SESSION_STORE_DIR",
    "SRA_AUTH_USERS_FILE", "SRA_BOOTSTRAP_SUPERUSERS_FILE", "SRA_LOGIN_AUDIT_FILE",
    "SRA_SERVICE_KEYS_FILE", "SRA_DEPLOYMENT_STATE_DIR", "SRA_EDITOR_AUDIT_LOG",
    "API_STORE_DIR", "API_STORE_FILE", "MANUAL_SYNONYMS_DIR", "SRA_EDITOR_FORM_CONFIG",
    "REQUIREMENT_SQL_REGISTRY_FILE", "REQUIREMENT_SOURCE_CONFIG_FILE",
    "REQUIREMENT_INVENTORY_ATTESTATIONS_FILE", "REQUIREMENT_HANDOFF_OUTPUT_ROOT",
)
OPTIONAL_SERVICES = (
    "REQUIREMENT_PIPELINE_ENABLED", "REQUIREMENT_SCHEDULER_ENABLED", "SRAF_HANDOFF_ENABLED",
)
PRESERVED = [
    "本機環境檔、部署連線設定及自訂配置",
    "帳號、權限、個人報告偏好及工作階段",
    "SQLite、JSON、報告、證據快照及排程檔案",
]


def _policy():
    policy = load_policy(POLICY)
    # Core imports this helper even when optional SQL stays disabled. Its
    # neighboring acceptance documents and input fixtures are outside the delta.
    policy["managed_files"].append("operator_e2e/requirement_e2e_support.py")
    return policy


def _hex(value, size):
    return isinstance(value, str) and re.fullmatch(f"[0-9a-f]{{{size}}}", value) is not None


def _program_path(path, policy):
    normalize_manifest_path(path)
    parts = path.split("/")
    if any(not re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]*", part) for part in parts):
        return False
    if any(part.lower() in {"private", "reports", "__pycache__", "state"} for part in parts):
        return False
    suffix = Path(path).suffix
    if path in policy["managed_files"]:
        return suffix == ".py" or path in SHELL_FILES
    if len(parts) == 1:
        return False
    if path.startswith("sra_api/static/"):
        return suffix in STATIC
    return parts[0] in policy["managed_roots"] and suffix == ".py"


def _requirements(raw):
    """Use the existing OFF-2 literal subset; never export URLs or pip options."""
    try:
        encoding = raw.decode("utf-8")
    except UnicodeError:
        return None
    items = {}
    for line in encoding.splitlines():
        row = line.strip()
        if not row or row.startswith("#"):
            continue
        match = _LITERAL_REQUIREMENT.fullmatch(row)
        if not match:
            return None
        name = re.sub(r"[-_.]+", "-", match["name"].lower())
        if name in items:
            return None
        items[name] = match["operator"] + match["version"]
    return items or None


def _dependencies(old, new):
    if old is None or new is None:
        return None
    return {
        "added": {key: new[key] for key in sorted(new.keys() - old.keys())},
        "removed": {key: old[key] for key in sorted(old.keys() - new.keys())},
        "changed": {key: [old[key], new[key]] for key in sorted(old.keys() & new.keys())
                    if old[key] != new[key]},
    }


def _entries(files, policy):
    return {
        path: [item.mode, len(item.data), sha256_bytes(item.data)]
        for path, item in files.items() if _program_path(path, policy)
    }


def _changes(before, after):
    return sorted(path for path in before.keys() | after.keys() if before.get(path) != after.get(path))


def _member(side, path):
    return f"{side}/{path}"


def _write_member(archive, name, content):
    archive.writestr(zipfile.ZipInfo(name), content, compress_type=zipfile.ZIP_DEFLATED)


def build(repo, base, target, output):
    policy = _policy()
    base, target = resolve_commit(repo, base), resolve_commit(repo, target)
    require_ancestor(repo, base, target, reason="base_not_ancestor")
    source = git_file_map(repo, base, policy, file_class="runtime")
    destination = git_file_map(repo, target, policy, file_class="runtime")
    before, after = _entries(source, policy), _entries(destination, policy)
    changed = _changes(before, after)
    if base == target or not before or not after:
        raise ManifestError("no_distinct_runtime_versions")
    old_req, new_req = source[REQUIREMENTS].data, destination[REQUIREMENTS].data
    retained_changes = [path for path in sorted(source.keys() | destination.keys())
                        if path not in before and path not in after and path != REQUIREMENTS
                        and source.get(path) != destination.get(path)]
    manifest = {
        "schema": 1, "repository": policy["repository"],
        "base_commit": base, "target_commit": target,
        "base_tree": source_tree_sha(repo, base), "target_tree": source_tree_sha(repo, target),
        "before": before, "after": after,
        "requirements_before": _requirements(old_req), "requirements_after": _requirements(new_req),
        "requirements_sha256": [sha256_bytes(old_req), sha256_bytes(new_req)],
        "review_only_changes": retained_changes,
        "instructions": "以可信 SHA-256 執行預檢，停止原服務後才準備獨立副本。正式操作依既有安裝與回退規範。",
    }
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        _write_member(archive, MANIFEST, canonical_json_bytes(manifest))
        for path in changed:
            for side, files, entries in (("before", source, before), ("after", destination, after)):
                if path in entries:
                    _write_member(archive, _member(side, path), files[path].data)
    raw = buffer.getvalue()
    pin = sha256_bytes(raw)
    read_bundle(raw, pin)
    with output.open("xb") as file:
        file.write(raw)
    return {"base": base, "target": target, "package_sha256": pin, "program_changes": len(changed),
            "dependency_changes": _dependencies(manifest["requirements_before"], manifest["requirements_after"])}


def _validate_inventory(entries, policy):
    if not isinstance(entries, dict) or not 1 <= len(entries) <= MAX_FILES:
        raise ManifestError("update_inventory_invalid")
    for path, entry in entries.items():
        if (not _program_path(path, policy) or type(entry) is not list or len(entry) != 3
                or entry[0] not in {"100644", "100755"} or type(entry[1]) is not int
                or not 0 <= entry[1] <= MAX_MEMBER or not _hex(entry[2], 64)):
            raise ManifestError("update_inventory_invalid")


def read_bundle(raw, pin):
    if not _hex(pin, 64) or not 0 < len(raw) <= MAX_ARCHIVE or sha256_bytes(raw) != pin:
        raise ManifestError("package_digest_or_size")
    policy = _policy()
    with zipfile.ZipFile(BytesIO(raw)) as archive:
        members = archive.infolist()
        paths = [item.filename for item in members]
        validate_unique_paths(paths)
        if (len(paths) > MAX_FILES * 2 + 1 or any(item.file_size > MAX_MEMBER
                or item.flag_bits & 1 or item.compress_type != zipfile.ZIP_DEFLATED for item in members)
                or sum(item.file_size for item in members) > MAX_ARCHIVE * 2 or MANIFEST not in paths):
            raise ManifestError("package_inventory_invalid")
        manifest_raw = archive.read(MANIFEST)
        value = json.loads(manifest_raw)
        if (type(value) is not dict or canonical_json_bytes(value) != manifest_raw or value.get("schema") != 1
                or value.get("repository") != policy["repository"] or not all(_hex(value[key], 40)
                for key in ("base_commit", "target_commit", "base_tree", "target_tree"))):
            raise ManifestError("update_manifest_invalid")
        for name in ("requirements_before", "requirements_after"):
            requirement = value[name]
            if requirement is not None and (type(requirement) is not dict or _requirements(
                "\n".join(key + spec for key, spec in requirement.items()).encode()
            ) != requirement):
                raise ManifestError("update_manifest_invalid")
        if (type(value["requirements_sha256"]) is not list or len(value["requirements_sha256"]) != 2
                or not all(_hex(item, 64) for item in value["requirements_sha256"])
                or type(value["review_only_changes"]) is not list):
            raise ManifestError("update_manifest_invalid")
        validate_unique_paths(value["review_only_changes"])
        before, after = value["before"], value["after"]
        _validate_inventory(before, policy)
        _validate_inventory(after, policy)
        validate_unique_paths(list(before.keys() | after.keys()))
        changed = _changes(before, after)
        expected = {_member(side, path): entries[path]
                    for side, entries in (("before", before), ("after", after))
                    for path in changed if path in entries}
        if set(paths) != set(expected) | {MANIFEST}:
            raise ManifestError("package_inventory_invalid")
        data = {}
        for name, (_, size, digest) in expected.items():
            contents = archive.read(name)
            if len(contents) != size or sha256_bytes(contents) != digest:
                raise ManifestError("package_file_digest")
            data[name] = contents
    return value, data


def _read(root, name, limit=MAX_MEMBER):
    return read_regular_beneath_root(root, name, reason="local_file_unverifiable", max_bytes=limit)[0]


def _verify_program(root, expected):
    for path, (mode, size, digest) in expected.items():
        try:
            content = _read(root, path)
            require_mode_semantics(mode, (root / path).lstat().st_mode)
        except (ManifestError, OSError):
            return False
        if len(content) != size or sha256_bytes(content) != digest:
            return False
    policy = _policy()
    for managed in policy["managed_roots"]:
        folder = root / managed
        if folder.is_symlink():
            return False
        for current, directories, files in os.walk(folder, followlinks=False):
            relative = Path(current).relative_to(root)
            for child in directories:
                if (Path(current) / child).is_symlink():
                    return False
            for child in files:
                path = (relative / child).as_posix()
                if _program_path(path, policy) and path not in expected:
                    return False
    for path in policy["managed_files"]:
        if _program_path(path, policy) and path not in expected and os.path.lexists(root / path):
            return False
    # Admin tools listed by the release policy are preserved outside the
    # program delta. Unknown root programs must not cross into a staged copy.
    preserved = {path for path in policy["managed_files"] if not _program_path(path, policy)}
    try:
        require_known_root_program_files(root, set(expected) | preserved, policy)
    except (ManifestError, OSError):
        return False
    return True


def _local_environment(root):
    from dotenv import dotenv_values
    from dotenv.parser import parse_stream

    profile = (os.getenv("APP_ENV") or "dev").strip().lower()
    if not re.fullmatch(r"[a-z0-9_-]+", profile):
        raise ManifestError("configuration_unverified")
    values = {}
    for name in (".env", f".env.{profile}", ".env.local"):
        if os.path.lexists(root / name):
            raw = _read(root, name, limit=256 * 1024).decode("utf-8")
            if any(row.error for row in parse_stream(StringIO(raw))):
                raise ManifestError("configuration_unverified")
            values.update({key: value for key, value in dotenv_values(stream=StringIO(raw)).items()
                           if value is not None})
    return {**values, **os.environ}


def _external_state_path(root, env):
    for key in STATE_KEYS:
        raw = env.get(key, "")
        # Some consumers strip and expand an account-home prefix, while
        # others use the configured spelling literally. Check both views.
        for value in {raw, raw.strip()}:
            try:
                path = Path(value).expanduser()
                # Even absolute paths inside the current root would still
                # point at that original deployment after staging a copy.
                if path.is_absolute() or ".." in path.parts:
                    return True
                if not (root / path).resolve().is_relative_to(root):
                    return True
            except (RuntimeError, ValueError, OSError):
                return True
    return False


def _database(root, env):
    name = env.get("REPORT_JOBS_DB_PATH", ".api_jobs/jobs.sqlite3")
    relative = Path(name)
    if relative.is_absolute() or ".." in relative.parts or not relative.parts:
        return "external_state_path"
    db = root / relative
    if any(os.path.lexists(str(db) + suffix) for suffix in ("-wal", "-shm", "-journal")):
        return "sqlite_journal_unverified"
    if not os.path.lexists(db):
        return None
    if not stat.S_ISREG(db.lstat().st_mode) or db.resolve() != db:
        return "sqlite_data_unverified"
    connection = sqlite3.connect(db.as_uri() + "?mode=ro&immutable=1", uri=True)
    try:
        if connection.execute("PRAGMA user_version").fetchone()[0] != 2:
            return "report_schema_migration_or_incompatible"
        columns = {row[1] for row in connection.execute("PRAGMA table_info(report_jobs)")}
        if not {"job_id", "status", "owner_kind", "owner_id", "phase", "options_json"} <= columns:
            return "report_schema_migration_or_incompatible"
        if connection.execute("SELECT 1 FROM report_jobs WHERE status IN ('queued','running') LIMIT 1").fetchone():
            return "report_jobs_active"
        return None
    finally:
        connection.close()


def _runtime_in_use(root):
    for item in Path("/proc").iterdir():
        if not item.name.isascii() or not item.name.isdecimal() or int(item.name) == os.getpid():
            continue
        try:
            if item.stat().st_uid != os.geteuid():
                continue
            cwd = Path(os.readlink(item / "cwd"))
        except PermissionError:
            try:
                command = (item / "comm").read_text().strip()
            except FileNotFoundError:
                continue
            if command.startswith(("python", "uvicorn", "gunicorn", "run_sra_api", "sraf")):
                raise ManifestError("runtime_process_unverified") from None
            continue
        except FileNotFoundError:
            continue
        if cwd == root or root in cwd.parents:
            return True
    return False


@contextmanager
def _launcher_lock(root):
    import fcntl

    if os.getenv("LOCK_FILE") not in (None, "", str(root / LOCK)):
        raise ManifestError("launcher_lock_unverified")
    try:
        fd = os.open(root / LOCK, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        raise ManifestError("launcher_lock_unverified") from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_nlink != 1:
            raise ManifestError("launcher_lock_unverified")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ManifestError("runtime_lock_busy") from None
        yield
    finally:
        os.close(fd)


def _installed(requirements):
    from packaging.specifiers import InvalidSpecifier, SpecifierSet
    from packaging.version import InvalidVersion

    missing, incompatible = [], []
    for name, spec in (requirements or {}).items():
        try:
            if not SpecifierSet(spec).contains(metadata.version(name)):
                incompatible.append(name)
        except metadata.PackageNotFoundError:
            missing.append(name)
        except (InvalidSpecifier, InvalidVersion):
            incompatible.append(name)
    return missing, incompatible


def _preview(manifest, roll_back):
    first, last = ("after", "before") if roll_back else ("before", "after")
    expected, target = manifest[first], manifest[last]
    current, next_commit = manifest["base_commit"], manifest["target_commit"]
    old_req, new_req = manifest["requirements_before"], manifest["requirements_after"]
    if roll_back:
        current, next_commit = next_commit, current
        old_req, new_req = new_req, old_req
    return {
        "current": current, "target": next_commit,
        "current_version": current[:12], "target_version": next_commit[:12],
        "installed_baseline_verified": False,
        "program": {path: "delete" if path not in target else "add" if path not in expected else "update"
                    for path in _changes(expected, target)},
        "preserve": PRESERVED, "dependency_changes": _dependencies(old_req, new_req),
        "missing_dependencies": None, "incompatible_dependencies": None,
        "review_only_changes": manifest["review_only_changes"],
        "services": "先停止 API／Report Job Worker。排程或 Handoff 啟用時走既有移轉流程。工具不啟動服務。",
    }


def _plan(root, manifest, roll_back, result):
    expected = manifest["after" if roll_back else "before"]
    new_req = manifest["requirements_before" if roll_back else "requirements_after"]
    changed = result["program"]
    absent = [path for path in changed if path not in expected]
    blockers = []
    result["installed_baseline_verified"] = (
        _verify_program(root, expected) and not any(os.path.lexists(root / path) for path in absent)
    )
    if not result["installed_baseline_verified"]:
        blockers.append("installed_program_drift")
    if not changed:
        blockers.append("no_program_changes")
    if manifest["requirements_sha256"][0] != manifest["requirements_sha256"][1] or new_req is None:
        blockers.append("dependency_review_required")
    pair = (manifest["base_commit"], manifest["target_commit"])
    if pair not in REVIEWED_PROGRAM_PAIRS and any(not path.startswith("sra_api/static/") for path in changed):
        blockers.append("code_compatibility_review_required")
    if manifest["review_only_changes"]:
        blockers.append("configuration_or_migration_review_required")
    required_prev = manifest["requirements_sha256"][1 if roll_back else 0]
    if sha256_bytes(_read(root, REQUIREMENTS, limit=65536)) != required_prev:
        blockers.append("installed_requirements_drift")
    if os.path.lexists(root / ".git"):
        blockers.append("use_exported_deployment")
    try:
        missing, incompatible = _installed(new_req)
    except ImportError:
        missing, incompatible = [], []
        blockers.append("dependency_metadata_unverified")
    if missing or incompatible:
        blockers.append("installed_dependencies_unavailable")
    try:
        env = _local_environment(root)
        if any(env.get(key, "").strip().lower() not in {"", "0", "false", "off", "no"}
               for key in OPTIONAL_SERVICES):
            blockers.append("optional_worker_state_unverified")
        if _external_state_path(root, env):
            blockers.append("external_state_path")
        else:
            db_status = _database(root, env)
            if db_status:
                blockers.append(db_status)
    except (OSError, ManifestError, UnicodeError, ImportError, sqlite3.Error):
        blockers.append("configuration_or_sqlite_unverified")
    if _runtime_in_use(root):
        blockers.append("runtime_process_active")
    result.update(
        status="blocked" if blockers else "ready_to_stage",
        missing_dependencies=missing, incompatible_dependencies=incompatible,
        blockers=list(dict.fromkeys(blockers)),
        existing_release_provenance=any(os.path.lexists(root / name) for name in (
            "DEPLOYMENT_MANIFEST.json", "REQUIREMENT_E2E_PROVENANCE.json")),
    )
    return result


def _stage(root, output, manifest, data, plan, roll_back):
    if output == root or root in output.parents or os.path.lexists(output):
        raise ManifestError("stage_destination_invalid")
    parent = output.parent.stat()
    if output.parent.resolve() != output.parent or parent.st_uid != os.geteuid() or parent.st_mode & 0o022:
        raise ManifestError("stage_destination_not_private")
    target_side = "before" if roll_back else "after"
    target = manifest[target_side]
    device = root.stat().st_dev

    def snapshot():
        def fail(error):
            raise error

        observed = {}
        for directory, folders, files in os.walk(root, followlinks=False, onerror=fail):
            for name in (*folders, *files):
                path = Path(directory) / name
                info = path.lstat()
                if (info.st_dev != device or info.st_uid != os.geteuid()
                        or not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode))):
                    raise ManifestError("deployment_copy_unsafe")
                observed[path.relative_to(root)] = (
                    info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns,
                )
        return observed

    before = snapshot()
    with tempfile.TemporaryDirectory(prefix=".sraf-stage-", dir=output.parent) as work:
        candidate = Path(work) / "candidate"
        shutil.copytree(root, candidate, symlinks=True,
                        ignore=lambda _, names: {"__pycache__"} & set(names))
        candidate.chmod(0o700)
        for path, operation in plan["program"].items():
            staged = candidate / path
            if operation == "delete":
                staged.unlink()
            else:
                staged.parent.mkdir(parents=True, exist_ok=True)
                staged.write_bytes(data[_member(target_side, path)])
                staged.chmod(0o755 if target[path][0] == "100755" else 0o644)
        if (snapshot() != before or _runtime_in_use(root)
                or not _verify_program(candidate, target)):
            raise ManifestError("stage_verification_failed")
        candidate.rename(output)


def _parser():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    pack = commands.add_parser("build")
    pack.add_argument("--repo", type=Path, default=Path.cwd())
    pack.add_argument("--base", required=True)
    pack.add_argument("--target", required=True)
    pack.add_argument("--output", type=Path, required=True)
    verify = commands.add_parser("preflight")
    verify.add_argument("--deployment", type=Path, required=True)
    verify.add_argument("--package", type=Path, required=True)
    verify.add_argument("--sha256", required=True)
    verify.add_argument("--rollback", action="store_true")
    verify.add_argument("--stage", type=Path, help="Prepare a separate private copy after preflight")
    return parser


def main(argv=None):
    args = _parser().parse_args(argv)
    try:
        if args.command == "build":
            result = build(args.repo, args.base, args.target, args.output)
        else:
            root = args.deployment.absolute()
            info = root.lstat()
            if (root.resolve() != root or not stat.S_ISDIR(info.st_mode)
                    or info.st_uid != os.geteuid() or info.st_mode & 0o022):
                raise ManifestError("deployment_root_unverified")
            package = args.package.absolute()
            manifest, data = read_bundle(_read(package.parent, package.name, MAX_ARCHIVE), args.sha256)
            result = _preview(manifest, args.rollback)
            try:
                with _launcher_lock(root):
                    _plan(root, manifest, args.rollback, result)
                    if args.stage and not result["blockers"]:
                        _stage(root, args.stage.absolute(), manifest, data, result, args.rollback)
                        result["status"] = "staged"
            except ManifestError as exc:
                result.update(status="blocked", blockers=[str(exc)])
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        return 2 if result.get("status") == "blocked" else 0
    except ManifestError as exc:
        reason = str(exc)
    except (OSError, zipfile.BadZipFile, ValueError, KeyError, TypeError, ImportError):
        reason = "input_or_local_state_unverifiable"
    print(json.dumps({"status": "blocked", "blockers": [reason]}))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
