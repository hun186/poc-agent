import json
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
