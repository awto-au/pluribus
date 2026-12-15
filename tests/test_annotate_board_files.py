"""annotate.py reads layer sources from board.toml [files] (no vendor data; synthetic TSVs).

Run with: python3 -m pytest tests/test_annotate_board_files.py -v
"""
import os
import sys

import pytest
from sqlalchemy import text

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
    with db.engine().begin() as c:
        c.execute(text("INSERT INTO bitstreams (label, filename, device, package, family) "
                       "VALUES ('T','t.config','LCMXO2-1200','TQFP100','machxo2')"))
    yield
    db._engine = None


def _board(tmp_path, files_toml, extra=None):
    b = tmp_path / "boards" / "x"
    b.mkdir(parents=True)
    (b / "board.toml").write_text('[board]\ndevice = "D"\n[files]\n' + files_toml)
    for rel, body in (extra or {}).items():
        p = b / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body)
    return str(b)


SPI = "bank\taddress\tname\tdescription\tbit_fields\nWRITE\t0x01\tREG1\td\t[]\n"
CELLS = "cell\tname\tdescription\tconfidence\nff_a\tcnt_lo\tx\tinferred\nff_b\tcnt_hi\t\t\n"


def _count(table):
    import db
    with db.engine().connect() as c:
        return c.execute(text(f"select count(*) from {table}")).scalar()


def test_files_keys_outside_board_dir(tmp_path):
    import annotate
    (tmp_path / "ext").mkdir()
    (tmp_path / "ext" / "aw2-spi.tsv").write_text(SPI)
    (tmp_path / "ext" / "names.tsv").write_text(CELLS)
    b = _board(tmp_path, 'spi_registers = "../../ext/aw2-spi.tsv"\ncell_names = "../../ext/names.tsv"\n')
    assert annotate.annotate("T", board=b) == 3
    assert _count("spi_registers") == 1 and _count("cell_names") == 2


def test_default_name_in_board_dir_still_works(tmp_path):
    import annotate
    b = _board(tmp_path, 'pins_tsv = "p.tsv"\n', {"spi_registers.tsv": SPI})
    assert annotate.layer_paths(b) == {"spi_registers.tsv": os.path.join(b, "spi_registers.tsv")}
    assert annotate.annotate("T", board=b) == 1


def test_files_key_beats_default_name(tmp_path):
    import annotate
    b = _board(tmp_path, 'spi_registers = "alt/s.tsv"\n',
               {"spi_registers.tsv": SPI + "WRITE\t0x02\tOLD\t\t[]\n", "alt/s.tsv": SPI})
    assert annotate.annotate("T", board=b) == 1


def test_explicit_path_beats_files_key(tmp_path):
    import annotate
    b = _board(tmp_path, 'spi_registers = "s.tsv"\n', {"s.tsv": SPI})
    p = tmp_path / "explicit.tsv"
    p.write_text(SPI + "WRITE\t0x02\tTWO\t\t[]\n")
    assert annotate.annotate("T", board=b, paths={"spi_registers.tsv": str(p)}) == 2


def test_files_key_to_missing_file_dies(tmp_path):
    import annotate
    b = _board(tmp_path, 'cell_names = "nope.tsv"\n')
    with pytest.raises(SystemExit):
        annotate.layer_paths(b)


def test_board_without_layers_imports_nothing(tmp_path):
    import annotate
    assert annotate.layer_paths(_board(tmp_path, 'pins_tsv = "p.tsv"\n')) == {}
    assert annotate.annotate("T", board=_board(tmp_path / "o", 'pins_tsv = "p.tsv"\n')) == 0
