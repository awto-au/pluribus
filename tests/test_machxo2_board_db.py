"""dbtools.board_db: the per-board loop DB lives in <main checkout>/databases/<family>/, never tmp/ (#248)."""
import os

import pytest

import dbtools


def test_board_db_path_in_databases(monkeypatch):
    monkeypatch.delenv("PLURIBUS_SQLITE_PATH", raising=False)
    p = dbtools.board_db("ZZTEST", create=True)
    assert p == os.path.join(dbtools.DB_DIR, "machxo2", "board_ZZTEST.db")
    assert "/tmp/" not in p and os.path.isdir(os.path.dirname(p))
    assert dbtools.board_words("ZZTEST") == os.path.join(dbtools.DB_DIR, "machxo2", "board_ZZTEST.dana_groups.json")


def test_board_db_env_wins(monkeypatch):
    monkeypatch.setenv("PLURIBUS_SQLITE_PATH", "/x/y.db")
    assert dbtools.board_db("ZZTEST") == "/x/y.db"


def test_board_db_absent_dies(monkeypatch):
    monkeypatch.delenv("PLURIBUS_SQLITE_PATH", raising=False)
    with pytest.raises(SystemExit):
        dbtools.board_db("ZZ_NO_SUCH_LABEL")
