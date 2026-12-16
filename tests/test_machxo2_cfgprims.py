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
    assert 'OSCH #(.NOM_FREQ("10.23")) osch_inst (.STDBY(1\'b0), .OSC(), .SEDSTDBY());' in txt
    assert 'JTAGF #(.ER1("ENABLED"), .ER2("DISABLED")) jtag_inst (' in txt
    assert "module OSCH #(parameter NOM_FREQ" in txt


# --- pin nets (#206): Diamond fuzz specimens, decoded config kept as fixtures; expected pins from the ncd nets
FIX = os.path.join(ROOT, "tests", "fixtures")


@pytest.fixture(scope="module")
def lifted():
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    try:
        import toolchain
        os.environ.setdefault("TRELLIS_DBROOT", toolchain.trellis_dbroot())
        from lifters import machxo2_lift as ML
        lift = ML.MachXO2Lift("LCMXO2-1200")
    except Exception as exc:
        pytest.skip(f"trellis routing graph unavailable: {exc}")

    def run(name):
        pcx = lift.parse_config(os.path.join(FIX, f"machxo2_cfgprim_{name}.config"))
        d = lift.recover_netlist(pcx)

        def res(r, c, w):
            k = lift.gkey(r, c, w)
            return d.net_name.get(d.dsu.find(k)) if k is not None and k in d.dsu.p else None
        return by(C.cells(pcx, DB, resolve=res))
    return run


def routed(cell):
    return {k for k, v in cell["pins"].items() if v["net"]}


def test_pins_osch(lifted):          # oracle osc_w: OSC only
    assert routed(lifted("osch_freq_2p08")["OSCH"]) == {"OSC"}


def test_pins_pcntr(lifted):         # oracle: CLK, USERSTDBY in; STDBY, STOP, SFLAG out (CLK via CFG3 JCLK1)
    assert routed(lifted("pcntr_inst")["PCNTR"]) == {"CLK", "USERSTDBY", "STDBY", "STOP", "SFLAG"}


def test_pins_sedfa(lifted):         # oracle: SEDERR, SEDDONE, SEDINPROG
    assert routed(lifted("sedfa_inst")["SEDFA"]) == {"SEDERR", "SEDDONE", "SEDINPROG"}


def test_pins_jtagf(lifted):         # oracle: JTCK JTDI JSHIFT JUPDATE JRSTN JCE1; pad pins stay unlifted
    c = lifted("re_jtag_er1er2")["JTAGF"]
    assert routed(c) == {"JTCK", "JTDI", "JSHIFT", "JUPDATE", "JRSTN", "JCE1"}
    assert any(n.startswith("TCK:") for n in c["not_lifted"])


def test_verilog_connects_pins(lifted):
    cell = lifted("pcntr_inst")["PCNTR"]
    nets = {v["net"] for v in cell["pins"].values() if v["net"]}
    data = {"hard_ip": [(cell["name"], cell["prim"], cell["params"], cell["pins"], cell["not_lifted"])],
            "net_name_map": {n: n for n in nets}, "const_net_map": {}}
    txt = "\n".join(verilog.emit_cfg_prims(data))
    assert f".CLK({cell['pins']['CLK']['net']})" in txt and ".CLRFLAG(1'b0)" in txt and ".SFLAG(" in txt


def test_config_pad_dir_241():
    """#241: FAILSAFE_RCV pad of an enabled sysCONFIG SPI port = BIDIR; other pads/types/disabled ports = None."""
    on, off = pc(SYSCONFIG_SLAVE_SPI_PORT="ENABLE"), pc()
    d = lambda p, rc, bt="FAILSAFE_RCV": C.config_pad_dir(p, DB, "LCMXO2-1200", rc, bt)
    assert [d(on, rc) for rc in ((12, 5, "C"), (12, 5, "D"), (12, 19, "D"), (12, 19, "C"))] == ["BIDIR"] * 4
    assert d(on, (12, 3, "C")) is None                          # CSSPIN: not a slave-port pad
    assert d(off, (12, 5, "C")) is None                         # port disabled
    assert d(on, (12, 5, "C"), "INPUT_LVTTL33") is None         # standard bits present: plain decode
