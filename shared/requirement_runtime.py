"""Same-launch readiness and dispatch checks for the optional Requirement workers."""
from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from threading import Event


MANAGED_RUNTIME_ENV = "SRAF_MANAGED_REQUIREMENT_RUNTIME"


def requirement_enabled(environ: Mapping[str, str], name: str) -> bool:
    return environ.get(name, "false").strip().lower() in {"1", "true", "yes", "on"}


def dispatch_allowed(runtime: str) -> bool:
    if not runtime:
        return True  # Existing standalone API and worker deployments use their own supervision.
    if runtime == "blocked":
        return False
    try:
        rows = (Path(runtime) / "dispatch").read_text(encoding="ascii").splitlines()
        if len(rows) != 4:
            return False
        pids = set()
        launcher_pid = None
        for row in rows:
            pid, start_tick = map(int, row.split())
            if pid < 2 or pid in pids or start_tick < 1:
                return False
            pids.add(pid)
            fields = Path(f"/proc/{pid}/stat").read_text().rsplit(") ", 1)[1].split()
            if fields[0] in {"Z", "X"} or int(fields[19]) != start_tick:
                return False
            if launcher_pid is None:
                launcher_pid = pid
            elif int(fields[1]) != launcher_pid:
                return False
        return True
    except (OSError, ValueError, IndexError):
        return False


def wait_for_dispatch(runtime: str, role: str, stop: Event) -> bool:
    if not runtime:
        return not stop.is_set()
    if runtime == "blocked":
        return False
    launcher_pid = int(os.environ["SRAF_REQUIREMENT_LAUNCHER_PID"])
    (Path(runtime) / f"{role}.ready").touch(exist_ok=False)
    while not stop.is_set() and os.getppid() == launcher_pid:
        if dispatch_allowed(runtime):
            return True
        stop.wait(0.05)
    return False
