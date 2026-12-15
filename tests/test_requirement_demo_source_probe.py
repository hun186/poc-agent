import json
import pytest
from tools import check_requirement_demo_source as probe
from tools import seed_requirement_demo as seed
from data_ingestion.requirements import connections


def test_demo_probe_uses_pinned_rows_and_read_only_adapter(tmp_path, monkeypatch, capsys):
    _, values, _ = seed.load_fixture()
    path = tmp_path / "reader.json"
    path.write_text(json.dumps(dict(server="sql.example.invalid", username="reader",
        password="secret-example", database_name="demo", table_name=seed.TABLE,
        primary_key="ITEMNO")), encoding="utf-8")
    class Cursor:
        description = [(name,) for name in seed.COLUMNS]
        def __init__(self):
            self.pending = iter(values)
        def execute(self, sql):
            assert sql == seed.SELECT
        def fetchone(self):
            return next(self.pending, None)
        def close(self):
            pass
    class Connection:
        def cursor(self):
            assert self.timeout == 30
            return Cursor()
        def add_output_converter(self, *args):
            pass
        def close(self):
            pass
    monkeypatch.setattr(connections, "detect_odbc_driver", lambda *a, **kw: "ODBC Driver 18 for SQL Server")
    calls = []
    def connect(cs, **kw):
        calls.append(kw)
        assert "TrustServerCertificate=no" in cs
        return Connection()
    monkeypatch.setattr(connections.pyodbc, "connect", connect)
    assert probe.main(["--config", str(path)]) == 0
    assert calls == [{"autocommit": False, "timeout": 10}]
    out = capsys.readouterr().out
    assert "canonical Excel/SQL parity verified" in out and "secret-example" not in out

def _strict_fixture(tmp_path, monkeypatch, *, trust=False, override=None):
    _, values, _ = seed.load_fixture()
    path=tmp_path/"reader.json"
    path.write_text(json.dumps(dict(server="sql.example.invalid",username="reader",
        password="secret-example",database_name="demo",table_name=seed.TABLE,primary_key="ITEMNO",
        trust_server_certificate=trust)),encoding="utf-8")
    rows={sql:[(p,) for p in sorted(required)] for _,sql,_,required in probe._PERMISSION_SCOPES}
    rows[probe._PERMISSION_SCOPES[0][1]].append(("VIEW ANY DATABASE",))
    if override is not None:
        scope, payload=override
        rows[next(sql for s,sql,_,_ in probe._PERMISSION_SCOPES if s==scope)]=payload
    calls=[];closed=[]
    class Cursor:
        description=[(name,) for name in seed.COLUMNS]
        def execute(self,sql):
            assert sql in rows or sql==seed.SELECT
            calls.append(sql);self.pending=iter(values if sql==seed.SELECT else rows[sql])
        def fetchone(self):return next(self.pending,None)
        def close(self):pass
    class Connection:
        def cursor(self):
            assert self.timeout==30
            return Cursor()
        def add_output_converter(self,*args):pass
        def close(self):closed.append(True)
    monkeypatch.setattr(connections,"detect_odbc_driver",lambda *a,**kw:"ODBC Driver 18 for SQL Server")
    def connect(cs,**kw):
        assert "Encrypt=yes" in cs and "TrustServerCertificate=no" in cs
        assert kw=={"autocommit":False,"timeout":10}
        return Connection()
    monkeypatch.setattr(connections.pyodbc,"connect",connect)
    return path,calls,closed


def test_strict_reader_success_uses_only_metadata_and_adapter_select(tmp_path,monkeypatch,capsys):
    path,calls,closed=_strict_fixture(tmp_path,monkeypatch)
    assert probe.main(["--config",str(path),"--strict-reader"])==0
    assert calls==[sql for _,sql,_,_ in probe._PERMISSION_SCOPES]+[seed.SELECT]
    assert len(closed)==2
    out=capsys.readouterr().out
    assert "STRICT_READER_SCREEN: PASS" in out and "separate DBA" in out
    assert "secret-example" not in out and "sql.example.invalid" not in out


@pytest.mark.parametrize("scope,rows",[
    ("SERVER",[("CONNECT SQL",),("CONTROL SERVER",)]),
    ("DATABASE",[("CONNECT",),("CREATE TABLE",)]),
    ("DATABASE",[("CONNECT",),("SELECT",)]),
    ("SCHEMA",[("ALTER",)]),
    ("OBJECT",[("SELECT",),("UPDATE",)]),
    ("OBJECT",[("SELECT",),("INSERT",)]),
    ("OBJECT",[]),
    ("OBJECT",[(None,)]),
    ("OBJECT",[("SELECT",)]*257),
])
def test_strict_reader_blocks_broad_or_missing_permissions_before_data_read(tmp_path,monkeypatch,capsys,scope,rows):
    path,calls,closed=_strict_fixture(tmp_path,monkeypatch,override=(scope,rows))
    assert probe.main(["--config",str(path),"--strict-reader"])==1
    assert seed.SELECT not in calls and len(closed)==1
    out=capsys.readouterr().out
    assert "READER_PERMISSIONS" in out and "STRICT_READER_SCREEN: PASS" not in out and "secret-example" not in out


def test_strict_reader_rejects_certificate_bypass_before_connection(tmp_path,monkeypatch,capsys):
    path,calls,closed=_strict_fixture(tmp_path,monkeypatch,trust=True)
    assert probe.main(["--config",str(path),"--strict-reader"])==1
    assert calls==[] and closed==[]
    assert "STRICT_TLS" in capsys.readouterr().out
