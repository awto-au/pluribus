"""EBR constant ties from the CE/RST/WE/AD muxes (#219); proof rows exist.  Stub tile config, no bitstreams."""
import json
import os
import sys
from types import SimpleNamespace

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
from lifters import machxo2_ebr  # noqa: E402


def _pins(en0, en1, en2=None):
    pc = SimpleNamespace(tile_type={(6, 20): "EBR1"}, words={},
                         enums={(6, 19): en0, (6, 20): en1, (6, 21): en2 or {}})
    lift = SimpleNamespace(tile_rc={"EBR_R6C19:EBR0": (6, 19)})
    return machxo2_ebr.blocks(pc, lift, lambda r, c, w: None, os.path.join(REPO, "device-db"))[0]["pins"]


def test_ce_unrouted_one_unless_inv():
    p = _pins({}, {})
    assert (p["CEA"]["const"], p["OCEA"]["const"], p["CEB"]["const"]) == (1, 1, 1)
    p = _pins({"EBR.OCEAMUX": "INV"}, {"EBR.CEAMUX": "INV", "EBR.OCEBMUX": "INV"}, {"EBR.CEBMUX": "INV"})
    assert [p[k]["const"] for k in ("CEA", "OCEA", "CEB", "OCEB")] == [0, 0, 0, 0]


def test_rst_we_unrouted_zero_unless_inv():
    p = _pins({}, {})
    assert (p["RSTA"]["const"], p["WEB"]["const"]) == (0, 0)
    p = _pins({}, {"EBR.RSTAMUX": "INV", "EBR.WEBMUX": "INV"})
    assert (p["RSTA"]["const"], p["WEB"]["const"], p["RSTB"]["const"]) == (1, 1, 0)


def test_data_address_unrouted_zero_cs_undetermined():
    p = _pins({}, {})
    assert p["DIA3"]["const"] == p["ADB7"]["const"] == p["ADA0"]["const"] == 0
    assert p["CSA0"]["const"] is None      # tie folded into CSDECODE


def test_pair_proofs_are_claims(oracle_verdicts):
    have = {m["class"] for k, m in oracle_verdicts.rows if m["proof_kind"] == "twin-tie"}
    assert {"EBR.CS", "EBR.CE", "EBR.AD", "CCU2"} <= have
    assert oracle_verdicts.tie_folded("EBR.CS") and oracle_verdicts.tie_folded("EBR.CS.FIFO8KB")
    assert not oracle_verdicts.tie_folded("EBR.CE")


def test_prim_pin_maps():
    pd, sp = machxo2_ebr.prim_pin_map("PDPW8KC"), machxo2_ebr.prim_pin_map("SP8KC")
    assert (pd["CEW"], pd["CER"], pd["OCER"], pd["RST"], pd["BE0"], pd["ADW0"], pd["DI9"]) == \
        ("CEA", "CEB", "OCEB", "RSTB", "ADA0", "ADA4", "DIB0")
    assert (sp["CE"], sp["OCE"], sp["WE"], sp["RST"], sp["CS2"], sp["AD12"]) == \
        ("CEA", "OCEA", "WEA", "RSTA", "CSA2", "ADA12")
    assert machxo2_ebr.prim_pin_map("DP8KC") == {}


def test_fifo_flag_ties_read_cs_word_bit2():
    pc = SimpleNamespace(tile_type={(6, 20): "EBR1"}, enums={(6, 19): {}, (6, 20): {"EBR.MODE": "FIFO8KB"}, (6, 21): {}},
                         words={(6, 20): {"EBR.CSDECODE_A": "001", "EBR.CSDECODE_B": "000"}})
    lift = SimpleNamespace(tile_rc={"EBR_R6C19:EBR0": (6, 19)})
    p = machxo2_ebr.blocks(pc, lift, lambda r, c, w: None, os.path.join(REPO, "device-db"))[0]["pins"]
    assert (p["FULLI"]["const"], p["EMPTYI"]["const"]) == (1, 0)
    assert machxo2_ebr.fifo_tie_hw("ORE") == ("OCEA", "OCEB") and machxo2_ebr.fifo_tie_hw("DI10") == ("DIB1",)
