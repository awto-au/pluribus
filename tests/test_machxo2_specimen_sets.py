"""specimen_sets registry (#235): seed is idempotent, the gate set list comes from the table, worktree corpus guard."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

GATE = ["old", "constructs", "coverage", "globals", "coverage2", "coverage3", "globals2", "coverage4", "coverage5",
        "coverage6", "coverage7", "coverage8", "bankvccio", "coverage9", "coverage10", "coverage11", "wre1", "efbpad1", "delaye1"]


@pytest.fixture
def conn(tmp_path, monkeypatch):
    db_path = str(tmp_path / "prov.db")
    monkeypatch.setenv("PLURIBUS_DB_BACKEND", "sqlite")
    monkeypatch.setenv("PLURIBUS_SQLITE_PATH", db_path)
    import db
    db.BACKEND, db._SQPATH, db._engine = "sqlite", db_path, None
    import schema
    schema.init()
    from provenance import evidence_io as E
    with db.engine().begin() as c:
        E.ensure_family(c, "machxo2")
        yield c
    db._engine = None


def test_seed_idempotent_and_gate_order(conn):
    from provenance import specimen_sets as SP
    assert SP.seed(conn, "deadbeef") == len(SP.SEED)
    assert SP.seed(conn, "deadbeef") == 0
    assert list(SP.gate_dirs(conn)) == GATE
    assert SP.gate_dirs(conn)["old"] == ("diamond-fuzz/targets", "corpus/machxo2/diamond-fuzz")
    names = {r["name"] for r in SP.rows(conn)}
    assert {"eclkiso", "eclkiso2", "eclkiso3", "iologic", "twins/cell"} <= names
    assert all(not r["gate_member"] for r in SP.rows(conn) if r["name"] in ("eclkiso", "iologic", "twins/tie"))


def test_every_generator_exists(conn):
    from provenance import specimen_sets as SP
    for r in SP.SEED:
        for gen in ([r["generator"]] if r["generator"] else []) + ([r["params"]["also"]] if r["params"] and "also" in r["params"] else []):
            mod, _, fn = gen.partition(":")
            assert os.path.exists(os.path.join(os.path.dirname(__file__), "..", "scripts", mod + ".py")), gen


def test_worktree_corpus_guard(tmp_path, monkeypatch):
    import dbtools
    main, wt = tmp_path / "main", tmp_path / "wt"
    (main / "corpus").mkdir(parents=True)
    (wt / "corpus").mkdir(parents=True)
    monkeypatch.setattr(dbtools, "MAIN", str(main))
    monkeypatch.setattr(dbtools, "REPO", str(wt))
    with pytest.raises(SystemExit):
        dbtools.refuse_worktree_corpus(str(wt / "corpus" / "machxo2" / "x"))
    assert dbtools.refuse_worktree_corpus(str(main / "corpus" / "machxo2" / "x"))
    assert dbtools.refuse_worktree_corpus(str(wt / "tmp" / "x"))
    monkeypatch.setattr(dbtools, "REPO", str(main))
    assert dbtools.refuse_worktree_corpus(str(main / "corpus" / "x"))
