"""Pinned real GLM code, separate OS processes, isolated temp state; no provider IO."""
import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys
from time import monotonic

import pytest

from agent.llm_utils.model_lease_lifecycle import (
    CallIntent, OwnedLease, TerminalResult, guarded_model_call,
)

GLM_REF = "96667a9dcb49ee06b7371341508692d38c1f9d26"
GLM_BLOBS = {
    "czjLLM/__init__.py": "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391",
    "czjLLM/infrastructure/__init__.py": "a97d1a603965cf7d1fd0d8831fdc45bacde6e3c7",
    "czjLLM/infrastructure/ollama_lb.py": "bfb2a49748425f99c86db7c8d7ab422f4247bfd2",
    "czjLLM/utilities/__init__.py": "b564387d837d2222aa255eef33d57818120d81af",
    "czjLLM/utilities/atomic_io.py": "4025b9d4e87f5ba3e04b08fea3e232792be6aa8e",
    "czjLLM/utilities/slice_merge.py": "3be2bd7050a846e098fbd7dc4ef288292389520c",
}
ENDPOINT = "http://127.0.0.1:1"
SCRIPT = r"""
import json, os, sys
sys.path.insert(0, sys.argv[1])
from czjLLM.infrastructure import ollama_lb as lb
root, endpoint, op, value = sys.argv[2:]
if op in ("acquire", "legacy", "after_expiry"):
    if op == "after_expiry":
        original = lb._now
        lb._now = lambda: original() + lb.LEASE_SECS + 5
    try:
        result = lb.select_idle_ollama_url(
            [endpoint], PGMSubDir=root, return_lease_token=True,
            max_concurrent_per_endpoint=None if op == "legacy" else int(value),
            admission_timeout_sec=0,
        )
    except lb.EndpointCapacityUnavailable:
        result = None
elif op == "renew":
    result = lb.renew_url_load(endpoint, PGMSubDir=root, lease_token=float(value))
elif op == "release":
    lb.release_url_load(endpoint, PGMSubDir=root, lease_token=float(value))
    result = None
else:
    raise AssertionError("unexpected operation")
print("SRAF_INTEROP_RESULT=" + json.dumps({"pid": os.getpid(), "result": result}))
"""


@pytest.fixture(scope="module")
def glm_root():
    raw = os.environ.get("SRAF_GLM_INTEROP_ROOT")
    if not raw:
        if os.environ.get("SRAF_GLM_INTEROP_REQUIRED") == "1":
            pytest.fail("dedicated interop requires a pinned GLM checkout")
        pytest.skip("explicit pinned GLM checkout required; dedicated CI must set it")
    root = Path(raw).resolve(strict=True)
    head = subprocess.check_output(
        ["git", "-C", str(root), "rev-parse", "HEAD"], text=True, timeout=10
    ).strip()
    assert head == GLM_REF
    for path, sha in GLM_BLOBS.items():
        data = (root / path).read_bytes()
        assert len(sha) == 40 and all(c in "0123456789abcdef" for c in sha), path
        actual = hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()
        assert actual == sha, f"{path}: pinned blob mismatch"
    return root


def invoke(glm_root, state, op, value):
    result = subprocess.run(
        [sys.executable, "-I", "-c", SCRIPT, str(glm_root), str(state),
         ENDPOINT, op, str(value)],
        cwd=state, check=True, capture_output=True, text=True, timeout=20,
    )
    lines = [line for line in result.stdout.splitlines()
             if line.startswith("SRAF_INTEROP_RESULT=")]
    assert len(lines) == 1
    return json.loads(lines[0].split("=", 1)[1])


def leases(state):
    return json.loads((state / "logs" / "base_url_load.json").read_text(
        encoding="utf-8"))[ENDPOINT]["leases"]


def test_real_cross_process_cap_and_exact_release(glm_root, tmp_path):
    with ThreadPoolExecutor(max_workers=6) as ex:
        results = list(ex.map(lambda _: invoke(glm_root, tmp_path, "acquire", 2), range(6)))
    assert len({r["pid"] for r in results}) == 6
    tokens = [r["result"][1] for r in results if r["result"] is not None]
    assert len(tokens) == len(set(tokens)) == 2
    assert set(leases(tmp_path)) == set(tokens)
    invoke(glm_root, tmp_path, "release", tokens[0])
    assert leases(tmp_path) == [tokens[1]]
    replacement = invoke(glm_root, tmp_path, "acquire", 2)["result"][1]
    assert replacement not in tokens
    invoke(glm_root, tmp_path, "release", tokens[0])
    assert set(leases(tmp_path)) == {replacement, tokens[1]}


def test_real_renewal_rotates_owner_token(glm_root, tmp_path):
    token = invoke(glm_root, tmp_path, "acquire", 1)["result"][1]
    newer = invoke(glm_root, tmp_path, "renew", token)["result"]
    assert newer > token
    invoke(glm_root, tmp_path, "release", token)
    assert leases(tmp_path) == [newer]
    assert invoke(glm_root, tmp_path, "acquire", 1)["result"] is None
    invoke(glm_root, tmp_path, "release", newer)
    assert leases(tmp_path) == []


def test_legacy_uncapped_call_is_not_global_cap(glm_root, tmp_path):
    first = invoke(glm_root, tmp_path, "acquire", 1)["result"][1]
    second = invoke(glm_root, tmp_path, "legacy", 0)["result"][1]
    assert first != second
    assert len(leases(tmp_path)) == 2
    assert invoke(glm_root, tmp_path, "acquire", 1)["result"] is None


def test_expiry_reuse_without_terminal_evidence(glm_root, tmp_path):
    first = invoke(glm_root, tmp_path, "acquire", 1)["result"][1]
    second = invoke(glm_root, tmp_path, "after_expiry", 1)["result"][1]
    # Isolated clock advance in the second process, no provider is present.
    # This is a negative compatibility demonstration, not proof of a live overrun.
    assert second > first
    assert leases(tmp_path) == [second]


def test_sraf_lifecycle_with_real_glm_lease_known_terminal_only(glm_root, tmp_path):
    intent = CallIntent("fixture_pool", "background")
    auth = []
    disposed = []

    def authorize(candidate):
        assert candidate is intent
        auth.append(candidate)
        return True

    def acquire(candidate, *, deadline, cancel):
        result = invoke(glm_root, tmp_path, "acquire", 1)["result"]
        assert result is not None
        return OwnedLease(candidate, result[1])

    def dispatch(candidate, lease, *, timeout):
        assert candidate is intent and timeout > 0
        # A controlled local operation; this is NOT an actual model or a
        # provider terminal receipt. No HTTP request is performed.
        assert invoke(glm_root, tmp_path, "acquire", 1)["result"] is None
        return TerminalResult("controlled_terminal")

    def finish(lease, *, disposition):
        disposed.append(disposition)
        assert disposition == "terminal"
        invoke(glm_root, tmp_path, "release", lease.handle)
        return lease.handle not in leases(tmp_path)

    assert guarded_model_call(
        intent, deadline=monotonic()+45, authorize=authorize, acquire=acquire,
        is_current=lambda lease: lease.handle in leases(tmp_path),
        dispatch=dispatch, finish=finish,
    ) == "controlled_terminal"
    assert len(auth) == 2 and disposed == ["terminal"]
    assert leases(tmp_path) == []
