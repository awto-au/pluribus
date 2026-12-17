"""MachXO2 RTL raising (lifters/machxo2_rtl.py, scripts/machxo2_simplify.py; #245 track 2)."""
import random
import shutil
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))
from lifters import machxo2_rtl as m  # noqa: E402


def _roundtrip(tt, k):
    names = [f"v{i}" for i in range(k)]
    ex = m.render(tt, names).s
    leaves, tt2 = m.parse_expr(ex, {}, {})
    # evaluate parsed tt back over the original variable order
    got = 0
    for a in range(1 << k):
        idx = 0
        for i, lf in enumerate(leaves):
            idx |= ((a >> int(lf[1:])) & 1) << i
        got |= ((tt2 >> idx) & 1) << a
    return ex, got


@pytest.mark.parametrize("k", [1, 2, 3, 4])
def test_render_exhaustive_or_random(k):
    rng = random.Random(k)
    space = range(1 << (1 << k)) if k <= 3 else (rng.getrandbits(16) for _ in range(3000))
    for tt in space:
        ex, got = _roundtrip(tt, k)
        assert got == tt, (tt, ex)


def test_render_known_forms():
    assert m.render(0b1000, ["a", "b"]).s in ("a & b", "b & a")
    assert "?" in m.render(0b11001010, ["a", "b", "s"]).s          # 2:1 mux
    assert m.render(0b0110, ["a", "b"]).s in ("a ^ b", "b ^ a")


def _ccu_model(init, a, b, c, d, cin):
    prop = (init >> (a | b << 1 | c << 2 | d << 3)) & 1
    gen = 1 ^ ((init >> (12 | a | b << 1)) & 1)
    return prop ^ cin, (cin if prop else gen)


def test_ccu2_half_is_full_adder_for_any_init():
    rng = random.Random(7)
    for _ in range(300):
        init = rng.getrandbits(16)
        pins = {"A0": "pa", "B0": "pb", "C0": "pc", "D0": "pd"}
        x, y = m.classify_half(init, "NO", pins, "0")
        for a in range(32):
            va = {"pa": a & 1, "pb": a >> 1 & 1, "pc": a >> 2 & 1, "pd": a >> 3 & 1}
            cin = a >> 4 & 1

            def sv(sg):
                if sg[0] == "c":
                    return sg[1]
                if sg[0] == "n":
                    return va[sg[1]] ^ sg[2]
                leaves, tt = m.parse_expr(sg[1], {}, {})
                return (tt >> sum(va[l] << i for i, l in enumerate(leaves))) & 1
            xs, ys = sv(x), sv(y)
            s, co = _ccu_model(init, va["pa"], va["pb"], va["pc"], va["pd"], cin)
            assert s == xs ^ ys ^ cin
            assert co == (xs & ys | xs & cin | ys & cin)


NETLIST = """module aw2 (
    input  wire clk,
    input  wire rst,
    input  wire en,
    input  wire a,
    input  wire b,
    output wire y,
    output wire z,
    output wire gt
);
    wire NC = 1'b0;
    wire n1, n2, n3, n4, n5, c0, c1, c2, s1, s2, s3, s4, q_alias;
    reg r0 = 1'b0;
    reg r1 = 1'b0;
    reg r2 = 1'b0;
    reg r3 = 1'b0;
    reg sh0 = 1'b0;
    reg sh1 = 1'b0;
    reg sh2 = 1'b0;
    reg ra = 1'b0;
    reg rb = 1'b0;
    localparam [15:0] _lut_a = 16'b1110111011101110;
    assign n1 = _lut_a[{NC, NC, a, b}];
    assign n2 = (a ? n1 : b);
    assign n3 = ~(n1 & n2);
    assign q_alias = r0;
    assign y = n3;
    assign z = sh2 ^ q_alias;
    CCU2D #(.INIT0(16'b1111000000000000), .INIT1(16'b0000010101010101), .INJECT1_0("NO"), .INJECT1_1("NO")) ccu2_a (.CIN(1'b0), .A0(1'b0), .B0(1'b0), .C0(1'b0), .D0(1'b0), .A1(r0), .B1(1'b0), .C1(1'b0), .D1(1'b0), .S1(s1), .COUT(c0));
    CCU2D #(.INIT0(16'b1111101010101010), .INIT1(16'b1111101010101010), .INJECT1_0("NO"), .INJECT1_1("NO")) ccu2_b (.CIN(c0), .A0(r1), .B0(1'b0), .C0(1'b0), .D0(1'b0), .A1(r2), .B1(1'b0), .C1(1'b0), .D1(1'b0), .S0(s2), .S1(s3), .COUT(c1));
    CCU2D #(.INIT0(16'b0101100110011001), .INIT1(16'b0101100110011001), .INJECT1_0("NO"), .INJECT1_1("NO")) ccu2_c (.CIN(1'b1), .A0(ra), .B0(rb), .C0(1'b0), .D0(1'b0), .A1(r3), .B1(a), .C1(1'b0), .D1(1'b0), .S0(s4), .S1(), .COUT(c2));
    assign gt = c2;
    // 4 FFs
    always @(posedge clk) begin
        if (rst) r0 <= 1'b0;
        else if (en) r0 <= s1;
        if (rst) r1 <= 1'b0;
        else if (en) r1 <= s2;
        if (rst) r2 <= 1'b0;
        else if (en) r2 <= s3;
    end
    always @(posedge clk) begin
        sh0 <= n3;
        sh1 <= sh0;
        sh2 <= sh1;
        r3 <= s4;
        ra <= n2;
        rb <= a;
    end
endmodule
"""


def test_end_to_end_equivalence_on_synthetic_netlist(tmp_path):
    if shutil.which("yosys") is None:
        pytest.skip("yosys not installed")
    import machxo2_simplify as ms
    body, st, chains = m.emit(NETLIST)
    assert st["shift_regs"] == 1
    assert st["counters"] == 1
    assert any(c.kind in ("compare", "sub") for c in chains) or st["chains"] >= 2
    assert "localparam" not in body
    eq = ms.check_equiv(NETLIST, body, tmp_path, "t_equiv", vecs=ms.vec_list(st))
    assert eq["all_proven"], eq
    # negative control: a mutated copy must be rejected
    bad = body.replace("assign y =", "assign y = ~").replace("assign y = ~", "assign y = ~", 1)
    ctl = ms.check_equiv(NETLIST, bad, tmp_path, "t_ctl")
    assert not ctl["all_proven"]


NETLIST_VEC = """module aw2 (
    input  wire clk,
    input  wire x,
    input  wire y,
    input  wire l0,
    input  wire l1,
    output wire o,
    output wire q
);
    wire n1, n2;
    reg f0 = 1'b0;
    reg f1 = 1'b1;
    reg p0 = 1'b0;
    reg p1 = 1'b0;
    reg c0 = 1'b0;
    reg c1 = 1'b0;
    assign n1 = f1 ^ x;
    assign n2 = ~f0 & y;
    assign o = f0 & c1;
    assign q = c0;
    always @(posedge clk) begin
        f0 <= n1;
        f1 <= n2;
        p0 <= l0;
        p1 <= l1;
        c0 <= p0;
        c1 <= p1;
    end
endmodule
"""
VEC_WORDS = {"f0": (0, 2), "f1": (0, 2)}
VEC_LANES = [("spi_lane", ["p0", "p1"])]


def test_vector_map_uses_and_concat_merge():
    vm = m._VecMap([dict(name="v", kind="cnt", bits=["a", "b", "c"])])
    assert vm.line("    {c, b, a} <= {c, b, x};  // keep a") == "    v <= {v[2:1], x};  // keep a"
    assert vm.line("    assign y = b & z;") == "    assign y = v[1] & z;"
    assert vm.line("    assign y = ab & z;") == "    assign y = ab & z;"


def test_lane_copy_and_fsm_extraction():
    body, st, _ = m.emit(NETLIST_VEC, words=VEC_WORDS, lanes=VEC_LANES)
    kinds = {v["name"]: v["kind"] for v in st["vectors"]}
    assert kinds == {"spi_lane": "spi", "w_c0": "copy"}
    assert "reg [1:0] spi_lane" in body and "w_c0 <= spi_lane;" in body
    (fs,) = st["fsms"]
    assert fs["bits"] == ["f0", "f1"] and fs["init_state"] == 2
    assert "case (fsm_f0)" in body and body.count(": begin") + body.count(": ;") == 4
    # y free, x free: from 2'b10 the machine can reach every state
    assert fs["reachable"] == [0, 1, 2, 3]
    # without words / lanes nothing is vectorised or extracted
    body0, st0, _ = m.emit(NETLIST_VEC)
    assert not st0["vectors"] and not st0["fsms"] and "case" not in body0


def test_vector_and_fsm_output_proven_and_control_detected(tmp_path):
    if shutil.which("yosys") is None:
        pytest.skip("yosys not installed")
    import machxo2_simplify as ms
    body, st, _ = m.emit(NETLIST_VEC, words=VEC_WORDS, lanes=VEC_LANES)
    vecs = ms.vec_list(st)
    assert ms.check_equiv(NETLIST_VEC, body, tmp_path, "t_vec", vecs=vecs)["all_proven"]
    # wrong bit index inside a vector must be rejected
    bad = body.replace("assign o = fsm_f0[0] & w_c0[1];", "assign o = fsm_f0[0] & w_c0[0];")
    assert bad != body
    assert not ms.check_equiv(NETLIST_VEC, bad, tmp_path, "t_vec_bad", vecs=vecs)["all_proven"]
    # one wrong FSM arm must be rejected
    bad2 = body.replace("case (fsm_f0)\n", "case (fsm_f0)\n            2'd3: fsm_f0[1] <= 1'b1;\n", 1)
    assert not ms.check_equiv(NETLIST_VEC, bad2, tmp_path, "t_fsm_bad", vecs=vecs)["all_proven"]


NETLIST_NAMED = """module aw2 (
    input  wire clk,
    input  wire x,
    output wire o
);
    wire REGA_0_q;  // [spi] REG WRITE 0x01 REGA bit 0
    wire REGA_1_q;  // [spi] REG WRITE 0x01 REGA bit 1
    wire plain_q;  // Q output of ff
    wire tmp;  // [llm] guess gpt-oss:20b: nothing
    reg ff_r1c1_A0 = 1'b0;  // [llm] guess gpt-oss:20b: x  clk=clk
    reg ff_r1c1_A1 = 1'b0;  // clk=clk
    reg REGA_2 = 1'b0;  // [spi] REG WRITE 0x01 REGA bit 2  clk=clk
    assign REGA_0_q = ff_r1c1_A0;  // Q output
    assign REGA_1_q = ff_r1c1_A1;  // Q output
    assign plain_q = REGA_2;  // Q output
    assign tmp = REGA_0_q ^ x;
    assign o = tmp & REGA_1_q & plain_q;
    always @(posedge clk) begin
        ff_r1c1_A0 <= tmp;
        ff_r1c1_A1 <= REGA_0_q;
        REGA_2 <= REGA_1_q;
    end
endmodule
"""


def test_names_not_spelling_drive_alias_and_handover():
    text, ren = m.prefer_net_names(NETLIST_NAMED)
    assert ren == {"ff_r1c1_A0": "REGA_0_q", "ff_r1c1_A1": "REGA_1_q"}      # tagged net outranks untagged/llm reg
    assert "ff_r1c1_A0" not in text and "assign REGA_0_q = REGA_0_q" not in text
    body, st, _ = m.emit(NETLIST_NAMED, lanes=[("L", ["ff_r1c1_A0", "ff_r1c1_A1", "REGA_2"])])
    assert st["unparsed_assigns"] == 0 and st["unparsed_always"] == 0
    assert st["ff_renames"] == ren
    assert "plain_q" not in body                                              # untagged Q alias collapsed
    (v,) = st["vectors"]
    assert v["bits"] == ["REGA_0_q", "REGA_1_q", "REGA_2"]
    assert "reg [2:0]" in body and "src=spi,spi,spi" in body


def test_vector_named_by_shared_meaning_stem():
    tags = {"CH1_VOFFSET_LO_0": "spi", "CH1_VOFFSET_LO_1": "spi", "x_0": "structure", "x_1": "spi"}
    assert m.stem_of(["CH1_VOFFSET_LO_0", "CH1_VOFFSET_LO_1"], tags) == "CH1_VOFFSET_LO"
    assert m.stem_of(["x_0", "x_1"], tags) is None                            # structure is not meaning-bearing
    assert m.stem_of(["CH1_VOFFSET_LO_0", "x_1"], tags) is None


def test_ff_names_chain(tmp_path):
    import ff_names
    assert ff_names.key_of("spec_reg_r5c6_5_reg") == "reg_r5c6_5" and ff_names.key_of("reg_r5c6[5]") == "reg_r5c6_5"
    assert ff_names.key_of_cell("ff_r10c11_C1") == "reg_r10c11_5"
    raw = tmp_path / "X.v"
    raw.write_text("")
    raw.with_suffix(".ffs.tsv").write_text("ff_r10c11_C1\tfoo\n")
    (tmp_path / "rep.json").write_text('{"emit_stats": {"ff_renames": {"foo": "BAR_1"}, "vectors": '
                                       '[{"name": "BAR", "bits": ["BAR_0", "BAR_1"]}], "fsms": []}}')
    r = ff_names.load("X", raw=raw, report=tmp_path / "rep.json")
    assert r("spec_reg_r10c11_5") == "BAR[1]" and r("reg_r1c1_0") is None


def test_order_evidence_counter_and_copy_reversed_control_fails(tmp_path):
    if shutil.which("yosys") is None:
        pytest.skip("yosys not installed")
    import machxo2_simplify as ms
    body, st, _ = m.emit(NETLIST)
    (cv,) = [v for v in st["vectors"] if v["kind"] == "cnt"]
    assert "order=formal-arith" in body and cv["order"] == "formal-arith"
    demote, ctl = ms.order_checks(NETLIST, body, tmp_path, st)
    assert not demote and ctl[cv["name"]]["arith"] and ctl[cv["name"]]["reversed_fails"]
    # the same property on the bit-reversed vector must fail
    rv = [dict(name=cv["name"], bits=cv["bits"][::-1])] + [dict(name=f["name"], bits=f["bits"]) for f in st["fsms"]]
    (tmp_path / "x").mkdir()
    assert not ms.check_equiv(NETLIST, body, tmp_path / "x", "rev", vecs=rv)["all_proven"]
    # copy: src is a spi lane; dst order is bound to it, reversed wrapper fails
    body2, st2, _ = m.emit(NETLIST_VEC, words=VEC_WORDS, lanes=VEC_LANES)
    d2, c2 = ms.order_checks(NETLIST_VEC, body2, tmp_path, st2)
    assert not d2 and c2["w_c0"]["reversed_fails"]
    assert [v["order"] for v in st2["vectors"] if v["kind"] == "copy"] == ["copy-of:spi_lane+0(sim-spi)"]


def test_unchecked_vectors_demoted_to_scalar():
    import machxo2_simplify as ms
    assert not ms.is_arith("    v <= {a, b};\n    v <= w;", "v")
    assert ms.is_arith("    if (r) v <= 4'd0;\n    else v <= v + 4'd1;", "v")
    assert ms.is_arith("    v <= {a, b} + {c,\n d};", "v")
    assert not ms.is_arith("    v <= {a + b, c};", "v")
    body, st, _ = m.emit(NETLIST_VEC, words=VEC_WORDS, lanes=VEC_LANES, demote={"spi_lane"})
    assert not st["vectors"] and "reg [1:0] spi_lane" not in body      # copy follows its demoted source
