import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.join(REPO, "scripts"))
from lifters import machxo2_template as T
import machxo2_template_match as M

MUX = int("1100101011001010", 2)      # Z = C ? B : A (lifter MUX2_INIT)
XOR = int("0110011001100110", 2)      # Z = A ^ B


def L(name, init, pins, z):
    p = list(pins) + [None] * (4 - len(pins))
    return dict(name=name, init=init, a=p[0], b=p[1], c=p[2], d=p[3], z=z)


def adder(pfx, w, a, b):
    """w-bit ripple adder as the lifter emits CCU2: l4 (A^B, INIT 0x6666 here), sum, gen, fco mux."""
    luts, ffs, cin = [], [], "1'b0"
    for i in range(w):
        p = f"{pfx}{i}"
        luts += [L(p + "_l4", XOR, [a[i], b[i]], p + "_x"),
                 L(p + "_sum", XOR, [p + "_x", cin], p + "_s"),
                 L(p + "_gen", 0x8888, [a[i], b[i]], p + "_g"),
                 L(p + "_fco", MUX, [p + "_g", cin, p + "_x"], p + "_c")]
        ffs.append(dict(name=p + "_ff", d=p + "_s", q=p + "_q"))
        cin = p + "_c"
    return luts, ffs


def graph(luts, ffs, pads):
    return T.LutGraph(luts, ffs, classify=lambda n: "pad" if n in pads else "other")


def test_adder_template_matches_inside_bigger_design():
    sa, sb = [f"a{i}" for i in range(3)], [f"b{i}" for i in range(3)]
    luts, ffs = adder("s", 3, sa, sb)
    spec = graph(luts, ffs, set(sa + sb))
    raw, skip = T.strip_specimen(spec, "add_w3", "arith")
    assert [r["n_leaves"] for r in raw] == [2, 4, 6]
    lib = T.Library.from_raw(raw)
    # same adder with scrambled operand order, its inputs being FF outputs (not pads), plus unrelated logic
    qa, qb = ["r2", "r0", "r1"], ["t1", "t2", "t0"]
    luts2, ffs2 = adder("x", 3, qa, qb)
    regs = [dict(name=f"reg_{n}", d="in_" + n, q=n) for n in qa + qb]
    luts2.append(L("noise", int("0111011101110111", 2), ["r0", "t0"], "nz"))
    ffs2.append(dict(name="nz_ff", d="nz", q="nzq"))
    big = graph(luts2, ffs2 + regs, {"in_" + n for n in qa + qb})
    res = {r["ff"]: r for r in T.scan(big, lib, workers=2)}
    assert [res[f"x{i}_ff"]["status"] for i in range(3)] == ["matched"] * 3
    assert all(res[f"x{i}_ff"]["verified"] for i in range(3))
    assert res["nz_ff"]["status"] == "unmatched"
    cl, cf, by = T.coverage(list(res.values()))
    assert len(cl) == 10 and set(cf) == {"x0_ff", "x1_ff", "x2_ff"}


def test_selfcheck_headline_and_mutation_control():
    sa, sb = [f"a{i}" for i in range(3)], [f"b{i}" for i in range(3)]
    luts, ffs = adder("s", 3, sa, sb)
    spec = graph(luts, ffs, set(sa + sb))
    xl = [L("g", int("1000100010001000", 2), ["p", "q"], "o")]
    xor = graph(xl, [dict(name="gff", d="o", q="oq")], {"p", "q"})
    specs = {"add_w3": ("arith", spec), "and2": ("logic", xor)}
    raw = []
    for n, (k, g) in specs.items():
        raw += T.strip_specimen(g, n, k)[0]
    lib = T.Library.from_raw(raw)
    out = M.selfcheck_graphs(specs, lib)
    assert out["tally"]["matched"] == 4 and out["missing_total"] == 0
    assert out["tally"].get("wrong", 0) == 0 and out["tally"].get("extra", 0) == 0
    assert out["mutation"]["mutants"] > 0 and out["mutation"].get("false_match_own", 0) == 0
    assert out["headline"].startswith("4 / (4 + 0 + 0 + 0)")
