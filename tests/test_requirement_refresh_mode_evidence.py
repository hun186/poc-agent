import json
import os
import sys

import pytest

from shared import requirement_refresh_mode as mode
from sra_api.services import requirement_schedule_refresh_evidence as evidence

pytestmark=pytest.mark.skipif(not sys.platform.startswith("linux"),reason="Linux launcher observation")


def test_atomic_private_marker_and_observation(tmp_path,monkeypatch):
    mode.publish_refresh_mode(tmp_path,sql_refresh=True)
    path=tmp_path/mode.MARKER
    marker=mode.read_refresh_mode(tmp_path)
    assert marker["pid"]==os.getpid() and marker["mode"]=="sql_refresh"
    assert path.stat().st_mode & 0o077==0
    identity={"role":"schedule","pid":marker["pid"],"process_start_time":marker["process_start_time"],"alive":True}
    monkeypatch.setattr(evidence,"verify_worker_identity",lambda *a:identity.copy())
    assert evidence.local_sql_refresh_worker_observed(tmp_path) is True
    mode.publish_refresh_mode(tmp_path,sql_refresh=False)
    assert evidence.local_sql_refresh_worker_observed(tmp_path) is False


@pytest.mark.parametrize("change",["pid","process_start_time","boot_id","mode","extra"])
def test_changed_identity_or_invalid_marker_rejected(tmp_path,monkeypatch,change):
    mode.publish_refresh_mode(tmp_path,sql_refresh=True)
    marker=mode.read_refresh_mode(tmp_path)
    identity={"pid":marker["pid"],"process_start_time":marker["process_start_time"],"alive":True}
    monkeypatch.setattr(evidence,"verify_worker_identity",lambda *a:identity.copy())
    marker[change]={"pid":2 if marker["pid"]!=2 else 3,"process_start_time":"0","boot_id":"old","mode":"unknown","extra":True}[change]
    (tmp_path/mode.MARKER).write_text(json.dumps(marker)+"\n",encoding="ascii")
    assert not evidence.local_sql_refresh_worker_observed(tmp_path)


def test_raced_identity_missing_symlink_and_insecure_marker_fail_closed(tmp_path,monkeypatch):
    mode.publish_refresh_mode(tmp_path,sql_refresh=True)
    marker=mode.read_refresh_mode(tmp_path)
    identity={"pid":marker["pid"],"process_start_time":marker["process_start_time"],"alive":True}
    values=iter([identity,{**identity,"process_start_time":"0"}])
    monkeypatch.setattr(evidence,"verify_worker_identity",lambda *a:next(values))
    assert not evidence.local_sql_refresh_worker_observed(tmp_path)
    monkeypatch.setattr(evidence,"verify_worker_identity",lambda *a:identity.copy())
    path=tmp_path/mode.MARKER;path.chmod(0o644)
    assert not evidence.local_sql_refresh_worker_observed(tmp_path)
    path.unlink()
    assert not evidence.local_sql_refresh_worker_observed(tmp_path)
    target=tmp_path/"target";target.write_text("preserve",encoding="ascii")
    path.symlink_to(target)
    assert not evidence.local_sql_refresh_worker_observed(tmp_path)
    mode.publish_refresh_mode(tmp_path,sql_refresh=True)
    assert target.read_text()=="preserve" and not path.is_symlink()
