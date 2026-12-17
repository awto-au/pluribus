"""Primitive instance naming from connected nets (lifters/machxo2_inst_names.py, #255)."""
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from lifters import machxo2_inst_names as m  # noqa: E402

RTL = """module t (input a);
    wire BUS_0;  // [analyst] bus bit
    wire BUS_1;  // [analyst] bus bit
    wire BUS_2;  // [analyst] bus bit
    wire BUS_3;  // [analyst] bus bit
    wire n_77;  // [structure] no meaning
    wire ADC_ENCA_oddr_q;  // [pads] pad
    wire X_IN_0;  // [analyst] in
    wire X_IN_1;  // [analyst] in
    DPR16X4C #(.initval("0x0")) dpram_r1c1_dpram (
        .DI0(a), .DO3(BUS_3), .DO2(BUS_2), .DO1(BUS_1), .DO0(BUS_0)
    );
    DPR16X4C #(.initval("0x0")) dpram_r1c2_dpram (.DI0(X_IN_0), .DI1(X_IN_1), .DO0(n_77), .DO1(1'b0));
    DPR16X4C #(.initval("0x0")) dpram_r1c3_dpram (.DI0(n_77), .DO0(n_77));
    DPR16X4C #(.initval("0x0")) dpram_r1c4_dpram (.DO1(BUS_1), .DO0(BUS_0));
    DP8KC #(.A(1)) ebr_r2c1 (.DOA0(BUS_0), .DOA1(BUS_1));
    ODDRXE #(.GSR("DISABLED")) oddr_r0c8_iologica (.D0(1'b1), .Q(ADC_ENCA_oddr_q));
    EHXPLLJ #(.CLKI_DIV(1)) pll_r0c0 (.CLKOP(a));
endmodule
"""


def test_stem_rules():
    assert m.stem(["BUS_0", "BUS_3", "BUS_2"]) == ("BUS", "0_3")
    assert m.stem(["RING_L0_0", "RING_L0_1"]) == ("RING_L0", "0_1")
    assert m.stem(["RING_L0_0", "RING_L1_1"])[0] == "RING_L"
    assert m.stem(["ab_1", "cd_1"]) == (None, "")          # no shared stem
    assert m.stem(["SOLO_3"]) == ("SOLO_3", "")


def test_outputs_then_inputs_then_keep():
    out, mp = m.rename_instances(RTL)
    assert mp["dpram_r1c1_dpram"].startswith("u_BUS_") and "dly" in mp["dpram_r1c1_dpram"]   # output stem
    assert mp["dpram_r1c2_dpram"] == "u_X_IN_dly"             # outputs not meaningful -> input stem
    assert "dpram_r1c3_dpram" not in mp                        # nothing meaningful -> positional kept
    assert "dpram_r1c3_dpram (" in out
    assert mp["ebr_r2c1"] == "u_BUS_ebr"
    assert mp["oddr_r0c8_iologica"] == "u_ADC_ENCA_oddr"
    assert mp["pll_r0c0"] == "u_pll"


def test_collisions_unique_deterministic_and_traceable():
    out, mp = m.rename_instances(RTL)
    assert len(set(mp.values())) == len(mp)
    assert mp["dpram_r1c1_dpram"] != mp["dpram_r1c4_dpram"]    # same stem: digit ranges split them
    assert m.rename_instances(RTL) == (out, mp)
    assert "// was dpram_r1c1_dpram" in out
    assert m.lookup(out, "ebr_r2c1") == "u_BUS_ebr"
    assert m.lookup(out, "dpram_r1c3_dpram") == "dpram_r1c3_dpram"
    # same stem and same range -> numeric suffix
    two = RTL.replace("dpram_r1c4_dpram (.DO1(BUS_1), .DO0(BUS_0))", "dpram_r1c4_dpram (.DO3(BUS_3), .DO2(BUS_2), .DO1(BUS_1), .DO0(BUS_0))")
    mp2 = m.rename_instances(two)[1]
    assert sorted(mp2[k] for k in ("dpram_r1c1_dpram", "dpram_r1c4_dpram"))[1].endswith("_2")


def test_rename_touches_only_instance_names():
    out, mp = m.rename_instances(RTL)
    for old, new in mp.items():
        out = out.replace(f"{new}", old).replace(f"  // was {old}", "")
    assert out == RTL
