"""Clock hard-IP primitives recovered from the decode (#204); synthetic configs, no Diamond.

Evidence for each rule: docs/lattice/machxo2/machxo2-diamond-oracle.md "Round 3".
"""
import os
import sys
from collections import defaultdict
from types import SimpleNamespace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))


@pytest.fixture(scope="module")
def dbroot():
    try:
        import toolchain
        return toolchain.trellis_dbroot()
    except Exception as exc:
        pytest.skip(f"trellis db unavailable: {exc}")


def pc_of(tiles, arcs=(), enums=None):
    pc = SimpleNamespace(tile_type=dict(tiles), arcs=list(arcs), enums=defaultdict(dict))
    for k, v in (enums or {}).items():
        pc.enums[k] = dict(v)
    return pc


def cells(dbroot, *a, **k):
    from lifters import machxo2_clkprim as K
    return K.cells(pc_of(*a, **k), None, dbroot)


def test_empty_design_has_no_clock_prims(dbroot):
    assert cells(dbroot, {(1, 4): "CIB_CFG0", (0, 13): "PIC_T_DUMMY_VIQ", (5, 5): "CENTER4"}) == []


def test_tsall_needs_mode_bit_tied0_is_absent(dbroot):
    t = {(0, 3): "CFG0"}
    assert cells(dbroot, t, enums={(0, 3): {}}) == []
    r = cells(dbroot, t, enums={(0, 3): {"TSALL.MODE": "TSALL", "TSALL.TSALL": "INV"}})
    assert [x["prim"] for x in r] == ["TSALL"]
    assert r[0]["pins"]["TSALL"]["const"] == 1


def test_start_is_the_jclk0_sink_of_the_cfg_tile(dbroot):
    t = {(1, 4): "CIB_CFG0"}
    assert cells(dbroot, t, arcs=[(1, 4, "JCLK1", "V00B0100")]) == []
    r = cells(dbroot, t, arcs=[(1, 4, "JCLK0", "V00B0100")])
    assert [x["prim"] for x in r] == ["START"]


def test_dcc_and_dcm_mode_bits(dbroot):
    t = {(6, 6): "CENTER4"}
    assert cells(dbroot, t) == []
    r = cells(dbroot, t, enums={(6, 6): {"DCC0.MODE": "DCCA", "DCM6.MODE": "DCMA"}})
    assert sorted(x["name"] for x in r) == ["DCC0", "DCM6"]


def test_dcm_from_routed_clki_input(dbroot):
    t = {(5, 5): "CENTER5"}
    assert cells(dbroot, t, arcs=[(5, 5, "G_VPRXCLKI5", "G_JPCLKT01")]) == []
    r = cells(dbroot, t, arcs=[(5, 5, "G_VPRXCLKI60", "G_JPCLKT01"), (5, 5, "G_VPRXCLKI61", "G_JPCLKT01")])
    assert [(x["name"], x["prim"]) for x in r] == [("DCM6", "DCMA")]


def test_eclksync_from_mode_or_eclki_mux(dbroot):
    t = {(0, 13): "PIC_T_DUMMY_VIQ"}
    assert cells(dbroot, t) == []
    # bridge-fed ECLKI mux: identical with and without the cell (ecs_sync == eclkbridgecs)
    assert cells(dbroot, t, arcs=[(0, 13, "S1_ECLKI0", "S1_JECLKBRG0")]) == []
    r = cells(dbroot, t, arcs=[(0, 13, "S1_ECLKI1", "S1_JINECK1")])
    assert [(x["name"], x["params"]["STOP"]) for x in r] == [("TECLKSYNC1", "0")]
    r = cells(dbroot, t, enums={(0, 13): {"TECLKSYNC1.MODE": "ECLKSYNCA"}})
    assert [(x["name"], x["params"]["STOP"]) for x in r] == [("TECLKSYNC1", "1")]


def test_eclkbridgecs_output_wire_is_a_source(dbroot):
    t = {(5, 7): "CENTER_EBR_CIB"}
    r = cells(dbroot, t, arcs=[(5, 7, "1200_N5_JECLKBRG0", "G_JECSOUT0_ECLKBRIDGECS")])
    assert [x["name"] for x in r] == ["ECLKBRIDGECS0"]


def test_pllrefcs_needs_refclk1_mux_and_clkfbbuf_its_source(dbroot):
    t = {(0, 0): "GPLL_L0", (11, 3): "PIC_B_DUMMY_VIQ"}
    en = {(0, 0): {"MODE": "EHXPLLJ"}}
    plain = [(0, 0, "S1E1_REFCLK0", "S1E1_JREFCLK5")]
    assert cells(dbroot, t, arcs=plain, enums=en) == []
    r = cells(dbroot, t, arcs=plain + [(0, 0, "S1E1_REFCLK1", "S1E1_JREFCLK5")], enums=en)
    assert [x["prim"] for x in r] == ["PLLREFCS"]
    r = cells(dbroot, t, arcs=[(11, 3, "N1_JPLLCLKFB0", "N1_CLKFBBUF0")])
    assert [x["prim"] for x in r] == ["CLKFBBUFA"]


def test_undecidable_classes_are_only_the_bit_identical_ones(oracle_verdicts):
    from lifters import machxo2_clkprim as K
    assert K.undecidable("TSALL", "TSALL::::TSALL=0", None, [])
    assert K.undecidable("DCC", "DCCA::::CE=1", None, [])
    assert not K.undecidable("DCM", "DCMA::::SEL=0", None, [])
    assert K.undecidable("ECLKSYNC", "ECLKSYNCA::::STOP=0", None, [])
    assert not K.undecidable("ECLKSYNC", "ECLKSYNCA::::STOP=0", None, [{"prim": "ECLKSYNCA"}])
    assert not K.undecidable("DCC", "DCCA:#ON", None, [])
    assert not K.undecidable("START", "START:#ON", None, [])


def test_undecidable_without_rule_claims_is_none():
    # the relabel policy is data: no rule claim, no UNDECIDABLE
    from lifters import machxo2_clkprim as K
    from provenance import proof_kinds as PK
    PK.set_verdicts(PK.Verdicts([("rule|clkprim-dcc-ce1", {"proof_kind": "rule", "rule": "clkprim-dcc-ce1", "verdict": "UNDECIDABLE", "premise": "p"})]))
    try:
        assert K.undecidable("DCC", "DCCA::::CE=1", None, []) == "p"
        assert K.undecidable("TSALL", "TSALL::::TSALL=0", None, []) is None
    finally:
        PK.set_verdicts(None)


def test_scorer_verdicts(dbroot, oracle_verdicts):
    os.environ["TRELLIS_DBROOT"] = dbroot
    import machxo2_oracle_fields as XF
    pc = pc_of({(5, 5): "CENTER4"})
    comp = {"type": "DCC", "site": "DCC0", "config": "MODE:DCCA DCCA::::CE=1"}
    assert XF.hip_fields(comp, pc)[0]["verdict"] == "UNDECIDABLE"
    comp = {"type": "DCC", "site": "DCC0", "config": "MODE:DCCA DCCA:#ON"}
    assert XF.hip_fields(comp, pc)[0]["verdict"] == "LIFT_MISSING"
    pc = pc_of({(5, 5): "CENTER4"}, enums={(5, 5): {"DCC0.MODE": "DCCA"}})
    assert XF.hip_fields(comp, pc)[0]["verdict"] == "MATCH"


def test_eclksync_twin_proven_site_is_undecidable_not_missing(dbroot, oracle_verdicts):
    os.environ["TRELLIS_DBROOT"] = dbroot
    import machxo2_oracle_fields as XF
    pc = pc_of({(5, 5): "CENTER4"})
    comp = {"type": "ECLKSYNC", "site": "TECLKSYNC0", "config": "MODE:ECLKSYNCA ECLKSYNCA::::STOP=0"}
    assert XF.hip_fields(comp, pc, twin_proven=True)[0]["verdict"] == "UNDECIDABLE"
    comp["config"] = "MODE:ECLKSYNCA ECLKSYNCA::::STOP=1"
    assert XF.hip_fields(comp, pc, twin_proven=True)[0]["verdict"] == "LIFT_MISSING"


def test_emit_clkprims_local_wires_for_fused_outputs():
    import verilog
    pins = {"ECLKI": {"dir": "in", "net": "n3"}, "STOP": {"dir": "in", "net": None},
            "ECLKO": {"dir": "out", "net": "n3"}}
    data = {"hard_ip": [("TECLKSYNC1", "ECLKSYNCA", {"STOP": "1"}, pins, [])],
            "net_name_map": {}, "const_net_map": {}, "clk_unify": {}}
    text = "\n".join(verilog.emit_clkprims(data))
    assert "ECLKSYNCA teclksync1_i (.ECLKI(n3), .STOP(1'b1), .ECLKO(cp_teclksync1_eclko))" in text
    assert verilog.clkprim_output_nets(data) == {}
    assert "module ECLKSYNCA" in "\n".join(verilog.emit_clkprim_modules(data))
