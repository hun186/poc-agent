"""Atomically maintain an integer-only suffix in the existing local dotenv layer."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from io import StringIO
import os
from pathlib import Path
import stat
from tempfile import NamedTemporaryFile

from dotenv.parser import parse_stream

from config.report_evidence import REPORT_EVIDENCE_DEFAULTS

if os.name == "posix":
    import fcntl

_START = b"# BEGIN SRAF report evidence settings"
_END = b"# END SRAF report evidence settings"
_MAX_BYTES = 1_048_576
_BROWSER_MAX = 2**53 - 1


class EvidenceFileConflict(Exception):
    """Another administrator or deployment changed the file."""


class EvidenceFileUnavailable(Exception):
    """The file cannot safely be inspected or updated."""


@dataclass(frozen=True)
class EvidenceFile:
    content: bytes
    prefix: bytes
    managed: dict[str, int]
    saved: dict[str, int | None]
    revision: str
    info: os.stat_result | None
    newline: bytes


def _integer(raw: str | bytes) -> int | None:
    try:
        value = int(raw)
    except (ValueError, TypeError):
        return None
    return value if abs(value) <= _BROWSER_MAX else None


def _bindings(content: bytes) -> dict[str, str]:
    # Preserve the file byte-for-byte. dotenv is used only to validate boundaries
    # and to project literal allowlisted keys; arbitrary interpolation is avoided.
    try:
        bindings = list(parse_stream(StringIO(content.decode("utf-8"), newline=None)))
    except UnicodeError as exc:
        raise EvidenceFileUnavailable from exc
    if any(binding.error for binding in bindings):
        raise EvidenceFileUnavailable
    values = {binding.key: binding.value for binding in bindings
              if binding.key in REPORT_EVIDENCE_DEFAULTS}
    return {name: value for name, value in values.items() if value is not None}


def _fingerprint(info: os.stat_result) -> str:
    # Derive the concurrency token from file metadata, never from secrets.
    return sha256(str((info.st_dev, info.st_ino, info.st_size,
                       info.st_mtime_ns, info.st_ctime_ns)).encode()).hexdigest()


def _read(path: Path) -> tuple[bytes, os.stat_result | None]:
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            raise EvidenceFileUnavailable
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    except FileNotFoundError:
        return b"", None
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        entry = path.lstat()
        if not stat.S_ISREG(entry.st_mode) or (info.st_dev, info.st_ino) != (entry.st_dev, entry.st_ino):
            raise EvidenceFileUnavailable
        content = handle.read(_MAX_BYTES + 1)
        if len(content) > _MAX_BYTES or _fingerprint(os.fstat(handle.fileno())) != _fingerprint(info):
            raise EvidenceFileUnavailable
    return content, info


def read_evidence_file(path: Path) -> EvidenceFile:
    content, info = _read(path)
    bindings = _bindings(content)
    lines = content.splitlines(keepends=True)
    starts = [i for i, line in enumerate(lines) if line.rstrip(b"\r\n") == _START]
    ends = [i for i, line in enumerate(lines) if line.rstrip(b"\r\n") == _END]
    managed: dict[str, int] = {}
    prefix = content
    if starts or ends:
        if len(starts) != 1 or len(ends) != 1 or not starts[0] < ends[0] == len(lines) - 1:
            raise EvidenceFileUnavailable
        for line in lines[starts[0]+1:ends[0]]:
            name, _, raw = line.rstrip(b"\r\n").partition(b"=")
            decoded = name.decode("utf-8")
            value = _integer(raw)
            if (decoded not in REPORT_EVIDENCE_DEFAULTS or value is None or decoded in managed
                    or raw != str(value).encode() or bindings.get(decoded) != str(value)):
                raise EvidenceFileUnavailable
            managed[decoded] = value
        prefix = b"".join(lines[:starts[0]])
        _bindings(prefix)
    return EvidenceFile(content, prefix, managed, {k: _integer(v) for k, v in bindings.items()},
                        _fingerprint(info) if info else "missing", info,
                        b"\r\n" if b"\r\n" in content else b"\n")


def evidence_file_writable(path: Path, current: EvidenceFile) -> bool:
    return (os.name == "posix" and os.access(path.parent, os.W_OK | os.X_OK)
            and (current.info is None or
                 (current.info.st_uid == os.geteuid() and current.info.st_nlink == 1
                  and os.access(path, os.W_OK))))


def save_evidence_file(path: Path, changes: dict[str, int], revision: str) -> None:
    # Only this endpoint's writers share the lock. The stat revision also
    # detects a manual edit before the final rename.
    if os.name != "posix":
        raise EvidenceFileUnavailable
    if not changes or not changes.keys() <= REPORT_EVIDENCE_DEFAULTS.keys() or any(
            type(value) is not int or abs(value) > _BROWSER_MAX for value in changes.values()):
        raise ValueError("invalid_report_evidence_changes")
    lock = path.with_name(".env.local.sraf-report.lock")
    fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(fd, "rb") as guard:
        lock_info = os.fstat(guard.fileno())
        if not stat.S_ISREG(lock_info.st_mode) or lock_info.st_uid != os.geteuid() or lock_info.st_nlink != 1:
            raise EvidenceFileUnavailable
        try:
            fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise EvidenceFileConflict from exc
        current = read_evidence_file(path)
        if current.revision != revision:
            raise EvidenceFileConflict
        if not evidence_file_writable(path, current):
            raise EvidenceFileUnavailable
        managed = {**current.managed, **changes}
        lines = [_START, *(f"{name}={managed[name]}".encode()
                 for name in REPORT_EVIDENCE_DEFAULTS if name in managed), _END, b""]
        separator = current.newline if current.prefix and not current.prefix.endswith(b"\n") else b""
        payload = current.prefix + separator + current.newline.join(lines)
        if len(payload) > _MAX_BYTES:
            raise EvidenceFileUnavailable
        bindings = _bindings(payload)
        if any(bindings.get(name) != str(value) for name, value in managed.items()):
            raise EvidenceFileUnavailable
        with NamedTemporaryFile(dir=path.parent, prefix=".env.local.sraf-", delete=False) as output:
            temp = Path(output.name)
            try:
                if current.info is not None:
                    if os.fstat(output.fileno()).st_gid != current.info.st_gid:
                        os.fchown(output.fileno(), -1, current.info.st_gid)
                    os.fchmod(output.fileno(), stat.S_IMODE(current.info.st_mode))
                output.write(payload)
                output.flush()
                os.fsync(output.fileno())
                output.close()
                if read_evidence_file(path).revision != revision:
                    raise EvidenceFileConflict
                os.replace(temp, path)
                directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
                if read_evidence_file(path).managed != managed:
                    raise EvidenceFileUnavailable
            finally:
                temp.unlink(missing_ok=True)
