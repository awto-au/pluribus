"""EBR-row CIB fast-connect (HF) wires: JF -> HF0W0000 -> JB5 feedback of an EBR DO (#237)."""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.join(REPO, "scripts"))
import db_overrides  # noqa: E402
from native_trellis import tiledb  # noqa: E402

DB = os.path.join(REPO, "device-db")
TILES = ("CIB_EBR0", "CIB_EBR1", "CIB_EBR2")


def test_fixed_conns_match_the_pic_cib():
    pic = tiledb.load_tiletype(DB, "MachXO2", "CIB_PIC_B0")[1]
    for t in TILES:
        fixed = tiledb.load_tiletype(DB, "MachXO2", t)[1]
        assert ("HF0W0000", "JF0") in fixed
        assert {p for p in pic if "HF" in p[0]} <= set(fixed)


def test_jb5_gains_the_hf_source_with_the_unknown_bits():
    for t in TILES:
        assert db_overrides.mux_corrections("MachXO2", t)["JB5"]["E1_HF0W0000"] == "F17B22 F19B20"
        assert "E1_HF0W0000" in tiledb.load_tiletype(DB, "MachXO2", t)[0]["JB5"]


def test_untouched_tile_type_keeps_the_raw_db():
    muxes, fixed = tiledb.load_tiletype(DB, "MachXO2", "PLC")
    assert ("HF0W0000", "F0") in fixed and db_overrides.fixed_corrections("MachXO2", "PLC") == []
