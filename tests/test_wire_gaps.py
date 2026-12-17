"""wire: analyst anchor + wire-gap classifier (naming_gaps --wires) on synthetic input (#255)."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import analyst_anchors as AA  # noqa: E402
import name_cones as N  # noqa: E402
import naming_gaps as G  # noqa: E402


def lift():
    L = N.Lift()
    L.wire_nets = {"R1C5_E1_H01E0101": {"n172"}, "R2C2_X": {"n1", "n2"}}
    return L.index()


def test_wire_anchor_resolves_orphans_and_ambiguity():
    L = lift()
    r = AA.resolve_one(L, {}, "wire:R1C5_E1_H01E0101")
    assert (r["status"], r["kind"], r["target"]) == ("resolved", "net", "n172")
    assert AA.resolve_one(L, {}, "wire:R9C9_NOPE")["status"] == "orphan"
    assert AA.resolve_one(L, {}, "wire:R2C2_X")["status"] == "ambiguous"
    assert AA.resolve_one(L, {}, "wire:bad")["status"] == "orphan"
    assert AA.version_local("wire:R1C5_E1_H01E0101")


RTL = """module top (
    input  wire clk
);
    wire [9:0] add_3;
    wire lut_r1c1_Ak0;  // lut_r1c1_Ak0
    wire n7;  // (unnamed)
    wire named_a;  // [analyst] meaning
    wire derived_b;  // [derived] meaning
    wire ebr_x;  // [structure] EBR
    wire ofx0_r1c1_B;  // ofx0_r1c1_B
    wire spec_and4_r1c1_bk0;  // AI
    wire u, v;
    assign add_3 = {a,
        b};
    assign lut_r1c1_Ak0 = a & b;
    assign ofx0_r1c1_B = lut_r1c1_Ak0 ? a : b;
    assign x = add_3[0] ^ lut_r1c1_Ak0 ^ n7;
    EFB #(.P(1)) efb_i (.WBDATO0(n7), .CLK(clk));
endmodule
"""


def test_wire_gap_classifier():
    seen = []

    def resolve(ident, kind, sums):
        seen.append((ident, kind, sums))
        return ("nX", f"{ident}.F") if kind == "lut" else (None, None)
    rows = {r["ident"]: r for r in G.wire_gaps(RTL, resolve, {"add_3": ["n5", "n6"]})}
    assert set(rows) == {"add_3", "lut_r1c1_Ak0", "n7", "ebr_x", "ofx0_r1c1_B", "spec_and4_r1c1_bk0", "u", "v"}
    assert [r["kind"].split(" ")[0] for r in (rows[k] for k in ("add_3", "lut_r1c1_Ak0", "n7", "ofx0_r1c1_B", "spec_and4_r1c1_bk0", "u"))] == \
        ["arith", "lut", "net", "ofx", "spec", "other"]
    assert "vector name applies" in rows["add_3"]["kind"]
    assert ("add_3", "arith", ["n5", "n6"]) in seen
    assert rows["lut_r1c1_Ak0"]["anchor"] == "lut_r1c1_Ak0.F"
    assert rows["lut_r1c1_Ak0"]["expr"] == "a & b" and rows["lut_r1c1_Ak0"]["readers"] == 2
    assert rows["n7"]["expr"] == "EFB.WBDATO0 of efb_i" and rows["n7"]["readers"] == 2
    assert rows["add_3"]["expr"] == "{a, b}"


def test_wire_gap_meaning_tags_pass():
    rows = G.wire_gaps(RTL, lambda *a: (None, None))
    assert not {"named_a", "derived_b"} & {r["ident"] for r in rows}


def test_chain_wire_named_from_lsb_sum_net():
    sys.path.insert(0, str(ROOT / "lifters"))
    import machxo2_rtl as R
    ch = R.Chain(idx=4, ccus=[], bits=[{"s": None}, {"s": "GATE_NEXT_1"}, {"s": "GATE_NEXT_2"}], kind="add", wire="add_4")
    taken = {"GATE_NEXT_1"}
    R._name_chain(ch, {"GATE_NEXT_1": "analyst"}, taken)
    assert (ch.wire, ch.tag) == ("GATE_NEXT", "analyst") and "GATE_NEXT" in taken
    ch2 = R.Chain(idx=5, ccus=[], bits=[{"s": "sumx"}], kind="sub", wire="sub_5")
    R._name_chain(ch2, {"sumx": "analyst"}, {"sumx"})
    assert ch2.wire == "sumx_vec"
    for tag in ("structure", None):                       # not meaning-bearing: keep the positional name
        ch3 = R.Chain(idx=6, ccus=[], bits=[{"s": "q"}], kind="add", wire="add_6")
        R._name_chain(ch3, {"q": tag} if tag else {}, {"q"})
        assert ch3.wire == "add_6" and ch3.tag is None
    ch4 = R.Chain(idx=7, ccus=[], bits=[{"s": "z_0"}], kind="add", wire="add_7")
    R._name_chain(ch4, {"z_0": "board"}, {"z_0", "z"})   # collision: keep add_7
    assert ch4.wire == "add_7"


def test_spec_names_map_to_db_net_and_tags_are_meaning():
    by_name = {"and4_r2c17_bk1": "n186", "mux_n555_n556": "n551", "clk_main": "n3208"}
    luts = {"lut_r2c17_Bk1": {"z": "n186"}}
    look = lambda i: G.net_lookup(i, luts, by_name, {"n9"})
    assert look("spec_and4_r2c17_bk1") == "n186" and look("spec_mux_n555_n556") == "n551"
    assert look("spec_clk_main") == "n3208" and look("lut_r2c17_Bk1") == "n186"
    assert look("n77") == "n77" and look("spec_nope") is None
    import naming
    import rtl_names
    from lifters import machxo2_rtl as R
    assert naming.source_tag("auto_clock") == "clock" and naming.source_tag("auto") == "auto"
    assert naming.ident_for("clk_main", "clock", "estimate") == "spec_clk_main"    # identifier kept, tag changes
    for tag in ("clock", "prim"):
        assert tag in rtl_names.MEANING and tag in R.MEANING_TAGS and tag in R.RANK and tag in naming.MEANING


def test_prim_tagged_wires_leave_the_wire_gaps():
    rtl = """module top (
    input wire clk
);
    wire efb_spisck_o, efb_spisck_en;  // [prim] EFB.SPISCKO -> BB.I, EFB.SPISCKEN -> BB.T
    wire spec_clk_main;  // [clock] clk_main
    wire ADC_ENCB_oddr_q;  // [pads] ODDR Q -> pad
    wire untagged;
endmodule
"""
    assert [r["ident"] for r in G.wire_gaps(rtl, lambda *a: (None, None))] == ["untagged"]


def test_inv_wire_follows_its_base():
    rtl = RTL.replace("    wire u, v;", "    wire clk__inv;\n    wire named_a__inv;\n    wire n7__inv;\n    wire u, v;").replace(
        "endmodule", "    assign clk__inv = ~clk;\n    assign named_a__inv = ~named_a;\n    assign n7__inv = ~n7;\nendmodule")
    got = {r["ident"] for r in G.wire_gaps(rtl, lambda *a: (None, None))}
    assert "n7__inv" in got and not {"clk__inv", "named_a__inv"} & got
