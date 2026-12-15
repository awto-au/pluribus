"""reach3 pass 3 shift-register detector: fixture chain found, near-misses rejected (#150)."""
import os
import sys

import pytest
from sqlalchemy import insert, select

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = str(tmp_path / "pluribus.db")
    monkeypatch.setenv("PLURIBUS_DB_BACKEND", "sqlite")
    monkeypatch.setenv("PLURIBUS_SQLITE_PATH", db_path)
    import db
    db.BACKEND = "sqlite"
    db._SQPATH = db_path
    db._engine = None
    import schema
    schema.init()
    yield
    db._engine = None


def _bitstream():
    import db, schema
    cols = {c.name for c in schema.bitstreams.c}
    vals = {"label": "t"}
    for c in schema.bitstreams.c:
        if not c.nullable and c.name not in vals and c.primary_key is False and c.default is None \
                and c.server_default is None:
            vals[c.name] = "x"
    with db.engine().begin() as conn:
        return conn.execute(insert(schema.bitstreams).values(**vals)).inserted_primary_key[0]


def _ffs(bs, rows):
    import db, schema
    with db.engine().begin() as conn:
        conn.execute(insert(schema.ffs), [
            dict(bitstream=bs, cell=c, clk=clk, ce=ce, d=d, q=q) for c, clk, ce, d, q in rows])


def _chains(bs):
    import db, schema, reach3
    reach3.pass_shift_registers(bs)
    with db.engine().connect() as conn:
        pats = conn.execute(select(schema.netlist_patterns).where(
            schema.netlist_patterns.c.pattern_type == "shift_reg")).fetchall()
        out = []
        for p in pats:
            bits = conn.execute(select(schema.shift_reg_bits.c.ff_cell).where(
                schema.shift_reg_bits.c.pattern_id == p.id)
                .order_by(schema.shift_reg_bits.c.bit_index)).fetchall()
            out.append([b[0] for b in bits])
    return out


def test_three_ff_chain_found():
    bs = _bitstream()
    _ffs(bs, [
        ("ff0", "clk", "ce", "din", "q0"),
        ("ff1", "clk", "ce", "q0", "q1"),
        ("ff2", "clk", "ce", "q1", "q2"),
    ])
    assert _chains(bs) == [["ff0", "ff1", "ff2"]]


def test_clock_mismatch_rejected():
    bs = _bitstream()
    _ffs(bs, [
        ("ff0", "clkA", "ce", "din", "q0"),
        ("ff1", "clkB", "ce", "q0", "q1"),
        ("ff2", "clkB", "ce", "q1", "q2"),
    ])
    # ff1->ff2 share a clock (2-chain), ff0->ff1 crosses domains: never a 3-chain
    assert all(len(c) < 3 for c in _chains(bs))
    assert ["ff0", "ff1", "ff2"] not in _chains(bs)


def test_unrelated_ffs_rejected():
    bs = _bitstream()
    _ffs(bs, [
        ("ff0", "clk", "ce", "a", "q0"),
        ("ff1", "clk", "ce", "b", "q1"),
        ("ff2", "clk", "ce", "c", "q2"),
    ])
    assert _chains(bs) == []


def test_ring_with_one_gated_stage_found():
    bs = _bitstream()
    _ffs(bs, [
        ("ff0", "clk", "ce", "q3", "q0"),
        ("ff1", "clk", "ce", "q0", "q1"),
        ("ff2", "clk", "ceB", "q1", "q2"),
        ("ff3", "clk", "ce", "q2", "q3"),
    ])
    assert _chains(bs) == [["ff0", "ff1", "ff2", "ff3"]]
    import db, schema
    with db.engine().connect() as conn:
        d = conn.execute(select(schema.netlist_patterns.c.detail)).scalar()
    assert d["ring"] is True and d["ce_nets"] == ["ce", "ceB"] and d["length"] == 4


def test_ring_across_clock_domains_rejected():
    bs = _bitstream()
    _ffs(bs, [
        ("ff0", "clkA", "ce", "q2", "q0"),
        ("ff1", "clkA", "ce", "q0", "q1"),
        ("ff2", "clkB", "ce", "q1", "q2"),
    ])
    assert _chains(bs) == []


def test_patterns_stage_keeps_shift_reg_rows(monkeypatch):
    """patterns.py runs after reach3 in the pipeline and used to wipe its shift_reg rows."""
    bs = _bitstream()
    _ffs(bs, [
        ("ff0", "clk", "ce", "din", "q0"),
        ("ff1", "clk", "ce", "q0", "q1"),
    ])
    assert _chains(bs) == [["ff0", "ff1"]]
    import patterns
    monkeypatch.setattr(sys, "argv", ["patterns.py", "--bitstream", "t"])
    patterns.main()
    assert _chains_rows() == 1


def _chains_rows():
    import db, schema
    with db.engine().connect() as conn:
        return len(conn.execute(select(schema.netlist_patterns).where(
            schema.netlist_patterns.c.pattern_type == "shift_reg")).fetchall())
