import json

import pytest

from data_ingestion.requirements import connections
from data_ingestion.requirements.connections import SqlRegistry


def setup_files(tmp_path, monkeypatch, **changes):
    source = dict(server="sql.example.invalid,1433", username="reader", password=" test;PWD=x} ",
                  database_name="demo", table_name="dbo.SRAF_Requirement_Demo",
                  primary_key="ITEMNO")
    source.update(changes)
    path = tmp_path / "requirement_source.json"
    path.write_text(json.dumps(source), encoding="utf-8")
    base = tmp_path / "registry.json"
    base.write_text(json.dumps({"connections": {"requirement_control": {"server": "control"}},
                                "queries": {"existing": {"sql": "SELECT 1"}}}), encoding="utf-8")
    monkeypatch.setenv("REQUIREMENT_SOURCE_CONFIG_FILE", str(path))
    monkeypatch.delenv("REQUIREMENT_CONTROL_DB_CONNECTION", raising=False)
    return base, path


def test_private_source_is_opt_in_and_control_unchanged(tmp_path, monkeypatch):
    base, path = setup_files(tmp_path, monkeypatch)
    monkeypatch.setattr(connections, "detect_odbc_driver", lambda driver: "ODBC Driver 18 for SQL Server")
    original = base.read_bytes()
    reg = SqlRegistry.load(base)
    assert reg.query("requirement_upstream_all") == {
        "connection_ref": "requirement_upstream",
        "sql": "SELECT [ITEMNO], [TITLE], [CONTENT], [UPDT], [DeadlineDT], [CreateApeno], [UpdateApeno], [CrtDT] FROM [dbo].[SRAF_Requirement_Demo] ORDER BY [ITEMNO]",
    }
    value = reg._connection_string("requirement_upstream")
    assert "PWD={ test;PWD=x}} }" in value
    assert "Encrypt=yes;TrustServerCertificate=no" in value
    assert "SERVER={sql.example.invalid,1433}" in value
    assert "requirement_upstream" not in json.dumps(reg.public_view())
    assert reg.public_view()["connections"]["requirement_control"] == {"server": "control"}
    assert reg.query("existing") == {"sql": "SELECT 1"}
    assert base.read_bytes() == original
    monkeypatch.delenv("REQUIREMENT_SOURCE_CONFIG_FILE")
    with pytest.raises(KeyError):
        SqlRegistry.load(base).query("requirement_upstream_all")


@pytest.mark.parametrize("changes", [
    {"table_name": "dbo.t;DROP TABLE t"}, {"table_name": "other.dbo.table"},
    {"primary_key": "TITLE"}, {"password": ""}, {"sql": "SELECT 1"},
    {"table_name": "dbo.[table]"}, {"username": "x\nsecret"},
])
def test_invalid_source_fails_closed_without_values(tmp_path, monkeypatch, changes):
    base, _ = setup_files(tmp_path, monkeypatch, **changes)
    with pytest.raises(ValueError, match="^requirement_source_config_invalid$"):
        SqlRegistry.load(base)


def test_missing_duplicate_and_conflicting_config(tmp_path, monkeypatch):
    base, path = setup_files(tmp_path, monkeypatch)
    value = path.read_text()
    path.write_text('{"server":"duplicate",' + value[1:], encoding="utf-8")
    with pytest.raises(ValueError, match="^requirement_source_config_invalid$"):
        SqlRegistry.load(base)
    path.write_text(value, encoding="utf-8")
    doc = json.loads(base.read_text())
    doc["connections"]["requirement_upstream"] = {}
    base.write_text(json.dumps(doc))
    with pytest.raises(ValueError, match="^requirement_source_config_conflict$"):
        SqlRegistry.load(base)
    doc["connections"].pop("requirement_upstream")
    base.write_text(json.dumps(doc))
    monkeypatch.setenv("REQUIREMENT_CONTROL_DB_CONNECTION", "requirement_upstream")
    with pytest.raises(ValueError, match="^requirement_source_config_conflict$"):
        SqlRegistry.load(base)
    monkeypatch.delenv("REQUIREMENT_CONTROL_DB_CONNECTION")
    path.unlink()
    with pytest.raises(ValueError, match="^requirement_source_config_invalid$"):
        SqlRegistry.load(base)


def test_table_switch_only_changes_query(tmp_path, monkeypatch):
    base, _ = setup_files(tmp_path, monkeypatch, table_name="business.CurrentItems")
    assert SqlRegistry.load(base).query("requirement_upstream_all")["sql"].endswith(
        "FROM [business].[CurrentItems] ORDER BY [ITEMNO]")


@pytest.mark.parametrize("value", [False, True])
def test_private_tls_policy_is_explicit_and_encrypted(tmp_path, monkeypatch, value):
    base, _ = setup_files(tmp_path, monkeypatch, encrypt=True, trust_server_certificate=value)
    monkeypatch.setattr(connections, "detect_odbc_driver", lambda driver: "ODBC Driver 18 for SQL Server")
    reg = SqlRegistry.load(base)
    expected = "Encrypt=yes;TrustServerCertificate=" + ("yes" if value else "no")
    assert expected in reg._connection_string("requirement_upstream")


@pytest.mark.parametrize("changes", [
    {"encrypt": False}, {"encrypt": "true"}, {"encrypt": 1},
    {"trust_server_certificate": "false"}, {"trust_server_certificate": 1},
    {"trust_server_certificate": None},
])
def test_invalid_tls_flags_rejected(tmp_path, monkeypatch, changes):
    base, _ = setup_files(tmp_path, monkeypatch, **changes)
    with pytest.raises(ValueError, match="^requirement_source_config_invalid$"):
        SqlRegistry.load(base)


@pytest.mark.parametrize("source", ["reserved_ref", "named_query", "copied_login"])
def test_control_registry_rejects_source_identity_before_connect(tmp_path, monkeypatch, source):
    base, _ = setup_files(tmp_path, monkeypatch)
    control = "requirement_upstream" if source == "reserved_ref" else "owned_control"
    document = {"connections": {control: {
        "server": "sql.example.invalid,1433", "database": "demo",
        "user": "reader" if source == "copied_login" else "control",
        "password": "fixture value",
    }}}
    if source == "named_query":
        document["queries"] = {"alias": {"connection_ref": control, "sql": "SELECT 1"}}
    base.write_text(json.dumps(document), encoding="utf-8")
    monkeypatch.setattr(connections, "detect_odbc_driver", lambda _: "fixture")
    monkeypatch.setattr(connections.pyodbc, "connect", lambda *a, **kw: pytest.fail("unexpected SQL connection"))
    with pytest.raises(ValueError, match="^requirement_control_source_conflict$"):
        SqlRegistry.load_control(base, control)


def test_bad_optional_source_does_not_invalidate_control_registry(tmp_path, monkeypatch):
    base, path = setup_files(tmp_path, monkeypatch)
    path.unlink()
    base.write_text(json.dumps({"connections": {"requirement_control": {
        "server": "control", "database": "sraf", "trusted_connection": True,
    }}}), encoding="utf-8")
    monkeypatch.setattr(connections, "detect_odbc_driver", lambda _: "fixture")
    registry = SqlRegistry.load_control(base, "requirement_control")
    registry.validate_named_connection("requirement_control")
    assert registry.external_source_error == "requirement_source_config_invalid"
    with pytest.raises(ValueError, match="^requirement_source_config_invalid$"):
        registry.query("requirement_upstream_all")


def test_select_only_view_and_control_schema_use_different_logins(tmp_path, monkeypatch):
    from data_ingestion.requirements.models import ImportProfileDocument
    from data_ingestion.requirements.source_adapters import acquire_source
    from data_ingestion.requirements.store import RequirementStore
    from tests.requirement_test_support import sample_profile, sample_row
    from tests.test_requirement_store import RecordingConnection

    base, _ = setup_files(tmp_path, monkeypatch, table_name="business.CurrentItems")
    base.write_text(json.dumps({"connections": {"requirement_control": {
        "server": "sql.example.invalid,1433", "database": "demo", "user": "control",
        "password": "fixture value",
    }}}), encoding="utf-8")
    monkeypatch.setattr(connections, "detect_odbc_driver", lambda _: "fixture")
    internal = RecordingConnection()
    internal.add_output_converter = lambda *_: None

    class SelectOnlyView:
        row = sample_row()
        description = [(column,) for column in row]
        closed = False

        def add_output_converter(self, *_):
            pass

        def cursor(self):
            return self

        def execute(self, sql):
            assert sql == SqlRegistry.load(base).query("requirement_upstream_all")["sql"]
            assert sql.startswith("SELECT ") and "FROM [business].[CurrentItems]" in sql

        def fetchone(self):
            if self.row is None:
                return None
            values = tuple(self.row.values())
            self.row = None
            return values

        def close(self):
            self.closed = True

    external = SelectOnlyView()
    logins = []

    def connect(connection_string, *, autocommit, timeout):
        assert not autocommit
        if "UID={reader}" in connection_string:
            logins.append("reader")
            assert timeout == 10
            return external
        assert "UID=control" in connection_string and timeout == 5
        logins.append("control")
        return internal

    monkeypatch.setattr(connections.pyodbc, "connect", connect)
    registry = SqlRegistry.load_control(base, "requirement_control")
    RequirementStore(registry, "requirement_control", schema="sraf_private").initialize()
    profile = ImportProfileDocument.model_validate({**sample_profile("json"), "format": "sql_rows"})
    result = acquire_source({
        "source_type": "sql_query",
        "source_config": {"connection_ref": "requirement_upstream", "query_ref": "requirement_upstream_all"},
    }, profile, registry=registry)
    assert result.rows == [sample_row()]
    assert logins == ["control", "reader"]
    assert internal.commits == 1 and internal.closed and external.closed
    assert any("CREATE TABLE [sraf_private]" in sql for sql, _ in internal.cursor_value.calls)
