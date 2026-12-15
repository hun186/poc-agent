from datetime import datetime
import pytest
from tools import seed_requirement_demo as demo


def test_canonical_excel_fixture_and_typed_rows():
    profile, values, expected = demo.load_fixture()
    assert len(values) == len(expected) == 3
    assert all(isinstance(row[3], datetime) and row[3].tzinfo is None for row in values)
    demo.verify_rows(profile, values, expected)


class FakeCursor:
    def __init__(self, existing=None, corrupt=False):
        self.existing = existing
        self.corrupt = corrupt
        self.rows = []
        self.commands = []
    def execute(self, sql, *params):
        self.commands.append(sql)
        if sql == demo.INSERT:
            self.rows.append(params)
    def fetchone(self):
        return ("DemoDB", self.existing)
    def fetchall(self):
        return self.rows[:-1] if self.corrupt else self.rows
    def close(self):
        pass


class FakeConnection:
    def __init__(self, **kw):
        self.cur = FakeCursor(**kw)
        self.committed = self.rolled_back = False
    def cursor(self):
        return self.cur
    def commit(self):
        self.committed = True
    def rollback(self):
        self.rolled_back = True


def test_seed_is_transactional_and_uses_parameterized_insert():
    profile, values, expected = demo.load_fixture()
    conn = FakeConnection()
    demo.seed(conn, "DemoDB", profile, values, expected)
    assert conn.committed and not conn.rolled_back
    assert conn.cur.commands.count(demo.INSERT) == 3
    assert conn.cur.rows == values


@pytest.mark.parametrize("kwargs,error", [
    ({"existing": 12}, "demo_table_already_exists"),
    ({"corrupt": True}, "demo_readback_mismatch"),
])
def test_existing_or_bad_readback_rolls_back(kwargs, error):
    profile, values, expected = demo.load_fixture()
    conn = FakeConnection(**kwargs)
    with pytest.raises(demo.SeedError, match=error):
        demo.seed(conn, "DemoDB", profile, values, expected)
    assert not conn.committed and conn.rolled_back
    if kwargs.get("existing"):
        assert demo.DDL not in conn.cur.commands


def test_dry_run_does_not_connect(monkeypatch):
    def blocked(*args, **kwargs):
        pytest.fail("dry run attempted SQL connection")
    monkeypatch.setattr(demo.pyodbc, "connect", blocked)
    assert demo.main([]) == 0
