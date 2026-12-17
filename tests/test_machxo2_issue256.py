"""#256: FSM groups need mutually-dependent bits; same-D duplicate FFs are reported.  Synthetic netlists, no DB."""
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))
from lifters import machxo2_rtl as m  # noqa: E402

HEAD = """module aw2 (
    input  wire clk,
    input  wire x,
    input  wire y,
    output wire o
);
    wire n1, n2, n3, n4;
%s
%s
    assign o = %s;
    always @(posedge clk) begin
%s
    end
endmodule
"""


def net(regs, assigns, out, body):
    return HEAD % ("\n".join(f"    reg {r} = 1'b0;" for r in regs), "\n".join(f"    assign {a};" for a in assigns), out,
                   "\n".join(f"        {b}" for b in body))


def test_unrelated_ffs_in_one_word_are_not_an_fsm():
    # a toggles on x, b latches y: same DANA word, but neither reads the other
    t = net(["a", "b"], ["n1 = a ^ x", "n2 = b | y"], "a & b", ["a <= n1;", "b <= n2;"])
    _, st, _ = m.emit(t, words={"a": (0, 2), "b": (0, 2)})
    assert not st["fsms"]


def test_one_way_dependency_is_not_an_fsm():
    # b follows a, a never reads b (counter-style carry)
    t = net(["a", "b"], ["n1 = a ^ x", "n2 = b ^ a"], "a & b", ["a <= n1;", "b <= n2;"])
    _, st, _ = m.emit(t, words={"a": (0, 2), "b": (0, 2)})
    assert not st["fsms"]


def test_mutual_pair_plus_unrelated_bit_extracts_only_the_pair():
    t = net(["f0", "f1", "z"], ["n1 = f1 ^ x", "n2 = ~f0 & y", "n3 = z | x"], "f0 & z", ["f0 <= n1;", "f1 <= n2;", "z <= n3;"])
    _, st, _ = m.emit(t, words={"f0": (0, 3), "f1": (0, 3), "z": (0, 3)})
    (fs,) = st["fsms"]
    assert fs["bits"] == ["f0", "f1"]


def test_duplicate_ffs_reported_not_merged():
    t = net(["a", "b", "c", "d"], ["n1 = x & y", "n2 = n1"], "a ^ b ^ c ^ d",
            ["a <= n1;", "b <= n1;", "c <= n2;", "d <= x;"])
    dups = m.duplicate_ffs(t)
    assert [sorted(g["ffs"]) for g in dups] == [["a", "b", "c"]]     # c via buffer alias n2 -> n1
    body, st, _ = m.emit(t)
    assert all(q in body for q in "abcd")                             # RTL untouched


def test_duplicates_need_same_control():
    t = net(["a", "b"], ["n1 = x & y"], "a ^ b", ["if (y) a <= n1;", "if (x) b <= n1;"])
    assert m.duplicate_ffs(t) == []


def test_cdc_sync_needs_direct_stage2_and_private_stage1_q():
    import reach4
    ff = lambda cell, q, d, clk, ce="1'b1": (cell, q, d, clk, ce)   # noqa: E731
    ffs = [ff("src", "qs", "x", "clkA"),
           ff("s1", "q1", "qs", "clkB"), ff("s2", "q2", "q1", "clkB"),            # real 2-FF synchroniser
           ff("c1", "qc1", "qs", "clkB"), ff("c2", "qc2", "qc1", "clkB"),          # stage-1 Q also used as data
           ff("p1", "qp1", "qs", "clkB"), ff("p2", "qp2", "lut_z", "clkB")]        # registered logic after Q: no stage 2
    loads = {"q1": 1, "qc1": 5, "qp1": 1}
    assert reach4.find_synchronisers(ffs, loads) == [("src", "clkA", "s1", "s2", "clkB")]
