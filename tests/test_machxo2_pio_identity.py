"""MachXO2 PIO decode guards and bit-identical verdicts (#204).  No Diamond: DB parse + synthetic CRAM.

Pad bits (PIC_B0 PIOC) from re_iostd_* Diamond specimens; F2B36 = output enable, F4B25/F4B17 = pull NONE/UP.
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))


def _decode(bits):
    try:
        import toolchain
        import native_tile_decode as ntd
        tt = ntd.get_tile_type("PIC_B0", toolchain.trellis_dbroot(), "MachXO2")
    except Exception as exc:
        pytest.skip(f"trellis database unavailable: {exc}")
    cram = [[0] * 64 for _ in range(8)]
    for f, b in bits:
        cram[f][b] = 1
    return dict(ntd.decode_tile(tt, cram, 0, 0)["enums"])


def test_output_drive4_not_input_pci33():
    # LVTTL33 DRIVE 4: F2B36 + DRIVE 4 bits; INPUT_PCI33 (F4B13,F4B21) used to out-rank OUTPUT_LVTTL33
    en = _decode([(2, 36), (4, 11), (4, 13), (4, 19), (4, 21)])
    assert en["PIOC.BASE_TYPE"] == "OUTPUT_LVTTL33"
    assert en["PIOC.DRIVE"] == "4"


def test_input_still_decodes():
    assert _decode([(4, 13), (4, 21), (4, 39)])["PIOC.BASE_TYPE"] == "INPUT_LVTTL33"


@pytest.mark.parametrize("pull", [(4, 25), (4, 17)])
def test_drive16_is_not_open_drain(pull):
    bits = [(2, 36)] + [(4, b) for b in (11, 13, 15, 19, 21, 23)] + [(4, 25)] + ([pull] if pull != (4, 25) else [])
    en = _decode(bits)
    assert en.get("PIOC.OPENDRAIN", "OFF") != "ON"
    assert en["PIOC.DRIVE"] == "16"


def test_open_drain_on_still_decodes():
    en = _decode([(2, 36), (4, 15), (4, 21), (4, 25)])
    assert en["PIOC.OPENDRAIN"] == "ON"


@pytest.mark.parametrize("pm", ["NONE", "UP"])
def test_ghost_base_type_is_lvttl33(pm):
    # PULLMODE UP sets F4B25 too: LVTTL33 + UP decoded as OUTPUT_SSTL25_I (24 re_iostd specimens)
    from lifters import machxo2_lift as ML
    out = ML._correct_pio_iostandard({"PIOC.BASE_TYPE": "OUTPUT_SSTL25_I", "PIOC.PULLMODE": pm})
    assert out["PIOC.BASE_TYPE"] == "OUTPUT_LVTTL33"


def test_pci33_drive_fixed_and_rule_claims(oracle_verdicts):
    import machxo2_oracle_fields as XF
    assert XF._FIXED_DRIVE["OUTPUT_PCI33"] == "24"
    assert XF.R("pio-clamp-output-only") == "NOT_IN_BITSTREAM"
    assert XF.R("pio-drive-fixed") == "NOT_IN_BITSTREAM"       # LPF DRIVE 4 vs 16 bit-identical (#239)
    assert XF.R("pio-opendrain-off") == "MATCH" and XF.R("pio-opendrain-input") == "NOT_IN_BITSTREAM"
    assert XF.R("pio-dir-failsafe") is None and XF.R("pio-drive-od16") is None      # retired: no pair


@pytest.mark.parametrize("tile,letter,types", [("PIC_B0", "C", {"MIPI", "LVCMOS33"}), ("PIC_L0", "A", {"SSTL25_I", "LVCMOS33"})])
def test_same_slot_pair_recorded(oracle_verdicts, tile, letter, types):
    # coverage5 specimens: same raw pad CRAM bits under both Diamond IO_TYPEs (#204); keyed on bits, not decoder enums
    hit = [m for k, m in oracle_verdicts.rows if m["proof_kind"] == "pio-identity" and m["tile_type"] == tile and types <= set(m["io_types"])]
    assert hit and all(m["pad_bits"].startswith("F") and m["verdict"] == "BIT_IDENTICAL" for m in hit)


# bidir pad = OE F2B36 + RCV F4B39; Diamond OD ON sets F4B21, clears F4B19 / F4B23 / PCI clamp F4B41 (#240, twins/pio od_bi_*)
_BI = [(2, 36), (4, 25), (4, 39)]


@pytest.mark.parametrize("drive,bits", [("8", [(4, 21)]), ("12", [(4, 11), (4, 21)]), ("4", [(4, 11), (4, 13), (4, 21)]),
                                        ("16", [(4, 11), (4, 13), (4, 15), (4, 21)])])
def test_bidir_open_drain_on_decodes(drive, bits):
    en = _decode(_BI + bits)
    assert en["PIOC.OPENDRAIN"] == "ON_BIDIR"
    assert en["PIOC.DRIVE"] == "OD" + drive
    from lifters import machxo2_lift as ML
    out = ML._correct_pio_iostandard(en)
    assert out["PIOC.OPENDRAIN"] == "ON" and out["PIOC.DRIVE"] == drive


@pytest.mark.parametrize("bits", [[(4, 41)], [(4, 41), (4, 11), (4, 13), (4, 19), (4, 21)], []])
def test_bidir_open_drain_off_not_on(bits):
    # OD OFF: PCI clamp F4B41 set (Diamond default) / DRIVE 4 keeps F4B19
    assert _decode(_BI + bits).get("PIOC.OPENDRAIN") != "ON_BIDIR"


def test_input_and_output_never_bidir_od():
    assert _decode([(4, 13), (4, 21), (4, 39)]).get("PIOC.OPENDRAIN") != "ON_BIDIR"       # INPUT_LVTTL33
    assert _decode([(2, 36), (4, 25), (4, 21)]).get("PIOC.OPENDRAIN") != "ON_BIDIR"       # output, no RCV bit
