"""Config-block primitives OSCH/PCNTR/SED/JTAGF: absent decoded enum = bits.db default (#204).

Specimens (Diamond fuzz, decoded enums only): osch_freq_2p08 / osch_freq_10p23, pcntr_inst /
pcntr_*_portrue, sedfb_inst, jtagf (ER2 DISABLED omitted from ncd) / re_jtag_er1er2.  No Diamond needed.
"""
import os
import sys
import types

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
DB = os.path.join(ROOT, "device-db")

pytestmark = pytest.mark.skipif(not os.path.isdir(os.path.join(DB, "MachXO2")), reason="no device-db")
from lifters import machxo2_cfgprims as C  # noqa: E402
import verilog  # noqa: E402


def pc(**en):
    return types.SimpleNamespace(enums={(1, 1): {k.replace("_", ".", 1): v for k, v in en.items()}})


def by(cells):
    return {c["prim"]: c for c in cells}


def test_defaults_come_from_bits_db():
    d = C.enum_defaults(DB)
    assert (d["OSCH.NOM_FREQ"], d["PCNTR.POROFF"], d["PCNTR.TIMEOUT"]) == ("2.08", "FALSE", "COUNTER")
    assert (d["SED.CLK_FREQ"], d["JTAG.ER2"]) == ("2.08", "DISABLED")


def test_osch_default_and_set():
    assert by(C.cells(pc(OSCH_MODE="OSCH"), DB))["OSCH"]["params"] == {"NOM_FREQ": "2.08"}
    assert by(C.cells(pc(OSCH_MODE="OSCH", OSCH_NOM_FREQ="10.23"), DB))["OSCH"]["params"]["NOM_FREQ"] == "10.23"
    assert C.cells(pc(), DB) == []


def test_pcntr_absent_enums_are_default():
    p = by(C.cells(pc(PCNTR_STDBYOPT="USER_CFG", PCNTR_WAKEUP="USER"), DB))["PCNTR"]["params"]
    assert p["POROFF"] == "FALSE" and p["TIMEOUT"] == "COUNTER" and p["BGOFF"] == "FALSE"
    p = by(C.cells(pc(PCNTR_STDBYOPT="CFG", PCNTR_WAKEUP="CFG", PCNTR_TIMEOUT="BYPASS", PCNTR_POROFF="TRUE"), DB))
    assert p["PCNTR"]["params"]["POROFF"] == "TRUE" and p["PCNTR"]["params"]["TIMEOUT"] == "BYPASS"


def test_sed_and_jtag():
    assert by(C.cells(pc(SED_MODE="SEDFB"), DB))["SEDFB"]["params"] == {}
    sa = by(C.cells(pc(SED_MODE="SEDFA"), DB))["SEDFA"]["params"]
    assert sa["SED_CLK_FREQ"] == "2.08"
    j = by(C.cells(pc(JTAG_ER1="ENABLED"), DB))["JTAGF"]["params"]
    assert j == {"ER1": "ENABLED", "ER2": "DISABLED"}


def test_verilog_emits_params():
    data = {"hard_ip": [(c["name"], c["prim"], c["params"], c["pins"], c["not_lifted"])
                        for c in C.cells(pc(OSCH_MODE="OSCH", OSCH_NOM_FREQ="10.23", JTAG_ER1="ENABLED"), DB)]}
    txt = "\n".join(verilog.emit_cfg_prims(data) + verilog.emit_cfg_prim_modules(data))
    assert 'OSCH #(.NOM_FREQ("10.23")) osch_inst ();' in txt
    assert 'JTAGF #(.ER1("ENABLED"), .ER2("DISABLED")) jtag_inst ();' in txt
    assert "module OSCH #(parameter NOM_FREQ" in txt
