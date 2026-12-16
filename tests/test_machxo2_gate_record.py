"""MachXO2 gate recording (#234): proven-absent split, one denominator, partial runs, SQL diff. Temp SQLite, no corpus."""
import os
import sys

import pytest
from sqlalchemy import insert, select

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

COMMIT = "deadbeef"


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = str(tmp_path / "prov.db")
    monkeypatch.setenv("PLURIBUS_DB_BACKEND", "sqlite")
    monkeypatch.setenv("PLURIBUS_SQLITE_PATH", db_path)
    import db
    db.BACKEND, db._SQPATH, db._engine = "sqlite", db_path, None
    import schema
    schema.init()
    yield
    db._engine = None


def _members(conn):
    import schema as S
    from provenance import corpus as C
    conn.execute(insert(S.families).values(id="machxo2", vendor="v", name="F", lut_inputs=4, bit_model="frame,v"))
    for n in ("s1", "s2"):
        C.ensure_member(conn, "machxo2", n, "oracle-build", COMMIT)


def test_bucket_one_rule():
    import machxo2_gate as G
    assert [G.bucket(v) for v in ("MATCH", "AGREE", "MISMATCH", "NOT_IN_BITSTREAM", "BIT_IDENTICAL", "UNDECIDABLE",
                                  "LIFT_MISSING", "ORACLE_ONLY", "LIFT_ONLY")] == [
        "matched", "matched", "wrong", "not_in_bitstream", "bit_identical", "undecidable",
        "missing", "missing", "extra"]
    assert G.categories("site", "FF#.lift.clk") == ["reg_clock"] and G.categories("site", "LUT.INIT") == ["LUT"]
    assert G.categories("gkey", "x") == []


def test_absent_stays_in_denominator_and_unproven_is_a_query():
    import schema as S
    from provenance import corpus as C
    c = {"matched": 90, "missing": 0, "extra": 0, "wrong": 0, "not_in_bitstream": 10}
    assert C.headline(c) == 90.0
    with __import__("db").engine().begin() as conn:
        _members(conn)
        r = {"EBR": dict(c), "pips": {"matched": 5, "missing": 1, "extra": 0, "wrong": 0}}
        run = C.record_gate_run(conn, "machxo2", "g.py", COMMIT, {"s1": r, "s2": r})
        row = conn.execute(select(S.gate_results).where(S.gate_results.c.run_id == run,
                                                        S.gate_results.c.category == "EBR")).fetchone()
        assert row.not_in_bitstream == 10 and row.headline == 90.0 and not row.passed


def test_partial_run_skips_done_criteria_and_is_not_latest_full():
    import schema as S
    from provenance import corpus as C
    from provenance import queries as Q
    ok = {"pips": {"matched": 3}}
    with __import__("db").engine().begin() as conn:
        _members(conn)
        full = C.record_gate_run(conn, "machxo2", "g.py", COMMIT, {"s1": ok, "s2": ok})
        assert Q.done_state(conn, "machxo2")["state"] == "met"
        part = C.record_gate_run(conn, "machxo2", "g.py", COMMIT, {"s1": {"pips": {"matched": 1, "wrong": 1}}},
                                 partial=True)
        p = conn.execute(select(S.gate_runs.c.params, S.gate_runs.c.passed).where(S.gate_runs.c.id == part)).fetchone()
        assert p.params["scope"] == "partial" and p.passed is None
        assert Q.done_state(conn, "machxo2")["state"] == "met"          # untouched
        assert Q.last_gate_run(conn, "machxo2")["id"] == full


def test_verdict_rows_and_sql_diff():
    import machxo2_report as RP
    from provenance import corpus as C
    ok = {"pips": {"matched": 3}}
    v = lambda n: [{"member": "s1", "design": "d1", "section": "pips", "field": "pips", "verdict": "MATCH", "count": n}]  # noqa: E731
    with __import__("db").engine().begin() as conn:
        _members(conn)
        a = C.record_gate_run(conn, "machxo2", "g.py", COMMIT, {"s1": ok, "s2": ok}, params={"tag": "A"}, verdicts=v(3))
        b = C.record_gate_run(conn, "machxo2", "g.py", COMMIT, {"s1": ok, "s2": ok}, params={"tag": "B"}, verdicts=v(3))
        c = C.record_gate_run(conn, "machxo2", "g.py", COMMIT, {"s1": ok, "s2": ok}, params={"tag": "C"}, verdicts=v(2))
        assert RP.diff(conn, "A", "B") == 0
        assert RP.diff(conn, "A", "C") == 1
        assert RP.resolve(conn).id == c and a != b
