"""Local startup observation, not a worker lease, heartbeat or security attestation."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import stat
import tempfile

MARKER = ".run_sra_api_schedule.refresh-mode.json"
_MAX = 2048


def _boot_id():
    value = Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip()
    if not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", value):
        raise ValueError("worker_mode_identity_invalid")
    return value


def _start_tick(pid):
    # Field 22 of Linux /proc/PID/stat; comm can contain spaces or parentheses.
    value = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8").rsplit(")", 1)[1].split()[19]
    if not re.fullmatch(r"[0-9]{1,24}", value):
        raise ValueError("worker_mode_identity_invalid")
    return value


def publish_refresh_mode(root: Path, *, sql_refresh: bool) -> None:
    if type(sql_refresh) is not bool:
        raise ValueError("worker_mode_invalid")
    pid = os.getpid()
    document = {"schema_version": 1, "pid": pid, "process_start_time": _start_tick(pid),
                "boot_id": _boot_id(), "mode": "sql_refresh" if sql_refresh else "legacy_snapshot"}
    # mkstemp creates a new 0600 regular file. Replace the directory entry,
    # never open or follow an existing marker path for writing.
    fd, temporary = tempfile.mkstemp(prefix=MARKER + ".", dir=root)
    try:
        with os.fdopen(fd, "w", encoding="ascii") as stream:
            json.dump(document, stream, separators=(",", ":"))
            stream.write("\n")
        os.replace(temporary, root / MARKER)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def read_refresh_mode(root: Path) -> dict:
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        fd = os.open(MARKER, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=directory)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                    or info.st_mode & 0o077 or info.st_nlink != 1 or not 0 < info.st_size <= _MAX):
                raise ValueError("worker_mode_marker_invalid")
            data = os.read(fd, _MAX + 1)
            if len(data) != info.st_size or not data.endswith(b"\n"):
                raise ValueError("worker_mode_marker_invalid")
        finally:
            os.close(fd)
    finally:
        os.close(directory)
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("worker_mode_marker_invalid")
            result[key] = value
        return result
    value = json.loads(data.decode("ascii"), object_pairs_hook=unique)
    if (not isinstance(value, dict) or set(value) != {"schema_version","pid","process_start_time","boot_id","mode"}
            or type(value["schema_version"]) is not int or value["schema_version"] != 1
            or type(value["pid"]) is not int or not 2 <= value["pid"] <= 4194304
            or not isinstance(value["process_start_time"], str)
            or not re.fullmatch(r"[0-9]{1,24}", value["process_start_time"])
            or value["boot_id"] != _boot_id() or value["mode"] not in ("sql_refresh","legacy_snapshot")):
        raise ValueError("worker_mode_marker_invalid")
    return value
