"""MachXO2 PIO decode of IO_TYPE vs bank VCCIO pairs (#218).  No Diamond: DB parse + synthetic CRAM.

Pad bits are from the Diamond bankvccio specimens (fbi_*_25_v3.3, fbi_*_33_v2.5, fbo_*_12_v1.2, fbo_*_S18_v1.8).
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))


def _decode(tile, bits):
    try:
        import toolchain
        import native_tile_decode as ntd
        tt = ntd.get_tile_type(tile, toolchain.trellis_dbroot(), "MachXO2")
    except Exception as exc:
        pytest.skip(f"trellis database unavailable: {exc}")
    cram = [[0] * 64 for _ in range(32)]
    for f, b in bits:
        cram[f][b] = 1
    return dict(ntd.decode_tile(tt, cram, 0, 0)["enums"])


# PIC_B0 PIOA input pads: LVCMOS25 base F4B12/20/38, pull NONE F4B24, clamp F4B40
B_IN25_25V = [(4, b) for b in (12, 20, 24, 38, 40)]
B_IN25_33V = B_IN25_25V + [(4, 4)]
B_IN33_25V = [(4, b) for b in (8, 12, 20, 24)]
# PIC_L0 PIOC output pads (L bank, pull NONE F12B2): SSTL18_I vs LVCMOS12 (adds the DRIVE 6 bit F5B2)
L_SSTL18 = [(7, 2), (9, 2), (11, 2), (12, 2), (16, 6), (18, 2)]
L_LVCMOS12 = L_SSTL18 + [(5, 2)]


@pytest.mark.parametrize("bits,want", [(B_IN25_25V, ("INPUT_LVCMOS25", "INPUT_LVTTL33")),   # LVCMOS25/33/LVTTL33 share bits
                                       (B_IN25_33V, ("INPUT_LVCMOS25R33",)), (B_IN33_25V, ("INPUT_LVCMOS33R25",))])
def test_input_vccio_mismatch_types(bits, want):
    assert _decode("PIC_B0", bits)["PIOA.BASE_TYPE"] in want


def test_lvcmos12_default_drive():
    from lifters import machxo2_lift as ML
    out = ML._correct_pio_iostandard(_decode("PIC_L0", L_LVCMOS12), "1.2")
    assert (out["PIOC.BASE_TYPE"], out["PIOC.DRIVE"]) == ("OUTPUT_LVCMOS12", "6")


def test_sstl18_output_unchanged():
    from lifters import machxo2_lift as ML
    en = _decode("PIC_L0", L_SSTL18)
    assert "PIOC.DRIVE" not in en
    assert ML._correct_pio_iostandard(en, "1.8")["PIOC.BASE_TYPE"] in ("OUTPUT_SSTL18_I", "OUTPUT_HSTL18_I")   # bit-identical
