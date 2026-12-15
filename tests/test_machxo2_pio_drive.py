"""MachXO2 low-voltage output drive decode (#204).  No Diamond: DB parse + synthetic CRAM.

Pad bits per (IO_TYPE, DRIVE) are from re_iostd_* Diamond specimens (PIC_B0 PIOC, drive bits
F4B11/13/15/19/21/23/37); the base DRIVE enum only knows the 3.3/2.5 V code table.
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

# (bank VCCIO, Diamond DRIVE) -> set bits of PIOC (output, pull NONE would add F4B25; omitted)
SPECIMENS = {
    ("1.8", "4"): {37}, ("1.8", "8"): {11, 19, 21, 23, 37}, ("1.8", "12"): {11, 13, 15, 23, 37},
    ("1.5", "4"): {19, 37}, ("1.5", "8"): {11, 13, 15, 23, 37}, ("1.5", "12"): {11, 13, 15, 21, 37},
    ("1.2", "4"): {11, 21, 37}, ("1.2", "8"): {11, 15, 21, 37},
}


def _tt():
    try:
        import toolchain
        import native_tile_decode as ntd
        return ntd.get_tile_type("PIC_B0", toolchain.trellis_dbroot(), "MachXO2"), ntd
    except Exception as exc:
        pytest.skip(f"trellis database unavailable: {exc}")


def _decode(bits):
    tt, ntd = _tt()
    cram = [[0] * 64 for _ in range(8)]
    cram[2][36] = 1
    for b in bits:
        cram[4][b] = 1
    return dict(ntd.decode_tile(tt, cram, 0, 0)["enums"])


@pytest.mark.parametrize("key", sorted(SPECIMENS))
def test_lv_drive_resolves(key):
    from lifters import machxo2_lift as ML
    vccio, drive = key
    en = _decode(SPECIMENS[key])
    out = ML._correct_pio_iostandard(en, vccio)
    assert out["PIOC.DRIVE"] == drive
    assert out["PIOC.BASE_TYPE"] == "OUTPUT_LVCMOS" + vccio.replace(".", "")


def test_lv12_is_open_drain():
    from lifters import machxo2_lift as ML
    out = ML._correct_pio_iostandard(_decode(SPECIMENS[("1.2", "4")]), "1.2")
    assert out["PIOC.OPENDRAIN"] == "ON"


def test_33v_drive_unchanged():
    from lifters import machxo2_lift as ML
    en = _decode({11, 13, 19, 21})          # DRIVE 4 of the base table
    assert ML._correct_pio_iostandard(en, "3.3")["PIOC.DRIVE"] == "4"
    assert ML._correct_pio_iostandard(en)["PIOC.DRIVE"] == "4"


def test_bidir_direction_kept():
    from lifters import machxo2_lift as ML
    out = ML._correct_pio_iostandard({"PIOC.BASE_TYPE": "BIDIR_LVCMOS15", "PIOC.DRIVE": "LV_F"}, "1.8")
    assert out["PIOC.BASE_TYPE"] == "BIDIR_LVCMOS18" and out["PIOC.DRIVE"] == "12"


def test_bank_vccio_by_edge():
    from lifters import machxo2_lift as ML
    tt = {(r, c): "X" for r in range(13) for c in range(22)}
    en = {(12, 9): {"BANK.VCCIO": "1.8"}, (0, 13): {"BANK.VCCIO": "2.5"}}
    assert ML.bank_vccio(en, tt, 12, 11) == "1.8"
    assert ML.bank_vccio(en, tt, 0, 5) == "2.5"
    assert ML.bank_vccio(en, tt, 6, 0) is None


def test_bottom_edge_33_from_absent_bank_bits():
    # 3.3 V sets no bank bits, so only the bottom edge (F5B14 = 2.5 V) lets "absent" mean 3.3 (#204)
    from lifters import machxo2_lift as ML
    tt = {(12, 11): "PIC_B0", (6, 0): "PIC_L0"}
    assert ML.bank_vccio_exact({}, tt, 12, 11) == "3.3"
    assert ML.bank_vccio_exact({}, tt, 6, 0) is None
    assert ML.bank_vccio_exact({(12, 9): {"BANK.VCCIO": "2.5"}}, {**tt, (12, 9): "PIC_B_DUMMY_VREF"}, 12, 11) == "2.5"


def test_mlvds25e_d16_at_33v_is_lvcmos33d():
    from lifters import machxo2_lift as ML
    en = {"PIOC.BASE_TYPE": "OUTPUT_MLVDS25E", "PIOC.DRIVE": "16", "PIOC.PULLMODE": "NONE"}
    assert ML._correct_pio_iostandard(en, "3.3")["PIOC.BASE_TYPE"] == "OUTPUT_LVCMOS33D"
    assert ML._correct_pio_iostandard(en, "2.5")["PIOC.BASE_TYPE"] == "OUTPUT_MLVDS25E"
    assert ML._correct_pio_iostandard(en)["PIOC.BASE_TYPE"] == "OUTPUT_MLVDS25E"
