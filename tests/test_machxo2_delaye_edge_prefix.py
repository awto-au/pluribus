"""DELAYE on L/R edge PICs is recognised: INDD arcs there carry E1_/W1_ wire prefixes (#205, coverage11 dly_e_L/R)."""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from lifters import machxo2_ioddr as IO


class _PC:
    words = {(5, 0): {"IOLOGICA.DELAY.DEL_VALUE": "00111"}}


def _cell(sc, r=5, c=0, L="A"):
    srcs = {(r, c, sc)}
    return IO._delay_cell(_PC, r, c, L, srcs, lambda *a: 7, lambda *a: "n")


def test_indd_names_all_edges():
    for sc in ("INDDA_TIOLOGIC", "INDDA_BIOLOGIC", "INDDA_IOLOGIC", "W1_INDDA_IOLOGIC", "E1_INDDA_RIOLOGIC"):
        cell = _cell(sc)
        assert cell and cell["params"]["DEL_VALUE"] == 7, sc


def test_indd_wrong_slot_or_name_is_no_cell():
    assert _cell("E1_INDDB_RIOLOGIC") is None
    assert _cell("E1_INDDA_XIOLOGIC") is None


def test_s_tiles_carry_del_value_words():
    """PIC_RS0 / PIC_LS0 DEL_VALUE words come from db_overrides and equal PIC_R0 / PIC_L0 bits."""
    import toolchain
    import native_tile_decode as N
    root = toolchain.trellis_dbroot()
    for s_t, full in (("PIC_RS0", "PIC_R0"), ("PIC_LS0", "PIC_L0")):
        a = N.get_tile_type(s_t, root, "MachXO2")
        b = N.get_tile_type(full, root, "MachXO2")
        for L in "AB":
            n = f"IOLOGIC{L}.DELAY.DEL_VALUE"
            assert n in a.words, (s_t, n)
            assert a.words[n][1] == b.words[n][1], (s_t, n)


def test_s_tile_del_value_bit_order_is_oracle_proven():
    """#244: delaye1 one-hot specimens proved the override bit order (4 words); claims live in the family DB, bits in db_overrides."""
    import db_overrides as O
    for t in ("PIC_RS0", "PIC_LS0"):
        w = O.OVERRIDES["MachXO2"][t]["words"] if hasattr(O, "OVERRIDES") else None
        assert w and all(len(v.split()) == 5 for v in w.values()), t
    import dbtools
    con = dbtools.open_ro(dbtools.family_db("machxo2"))
    try:
        rows = con.execute("select subject_key, meaning from claims where space='oracle-verdict' and subject_key like 'words|%'").fetchall()
    finally:
        con.close()
    import json
    got = {k: json.loads(m) for k, m in rows}
    for t in ("PIC_RS0", "PIC_LS0"):
        for L in "AB":
            m = got[f"words|{t}|IOLOGIC{L}.DELAY.DEL_VALUE"]
            assert m["word_by_delay"] == {"0": "absent", "1": "00001", "2": "00010", "4": "00100", "8": "01000", "16": "10000"}, (t, L)
