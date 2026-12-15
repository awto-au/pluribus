import itertools
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from lifters import machxo2_template as T


def rand_perm_tt(tt, k, rng):
    order = list(range(k))
    rng.shuffle(order)
    return T.apply_order(tt, k, order)


def test_swap_matches_bruteforce():
    rng = random.Random(1)
    for k in (2, 3, 4, 5):
        for _ in range(20):
            tt = rng.getrandbits(1 << k)
            order = list(range(k))
            rng.shuffle(order)
            assert T.verify_perm(tt, T.apply_order(tt, k, order), k, order)


def test_canonical_invariant_under_permutation():
    rng = random.Random(2)
    for k in (2, 3, 4, 5, 6):
        for _ in range(25):
            tt = rng.getrandbits(1 << k)
            c0 = T.canonical_tt(tt, k)
            assert c0 is not None
            for _ in range(4):
                assert T.canonical_tt(rand_perm_tt(tt, k, rng), k)[0] == c0[0]
            assert T.apply_order(tt, k, c0[1]) == c0[0]


def test_canonical_separates_inequivalent():
    # exhaustive k=3: classes under permutation must equal the brute-force class count
    k = 3
    canon = {T.canonical_tt(tt, k)[0] for tt in range(1 << 8)}
    brute = {min(T.permutation_tts(tt, k)) for tt in range(1 << 8)}
    assert len(canon) == len(brute) == 80


def test_symmetric_wide_function():
    k = 8
    and8 = 1 << ((1 << k) - 1)
    assert T.canonical_tt(and8, k)[0] == and8
    xor8 = sum(1 << r for r in range(1 << k) if bin(r).count("1") & 1)
    assert T.canonical_tt(xor8, k)[0] == xor8


def test_reduce_tt():
    # f(a,b,c) = a ^ c  -> depends on leaves 0 and 2
    tt = sum(1 << r for r in range(8) if ((r & 1) ^ (r >> 2)) & 1)
    r, keep = T.reduce_tt(tt, 3)
    assert keep == [0, 2] and r == 0b0110


def test_has_cycle():
    g = {"a": ["b"], "b": ["c", "d"], "c": ["d"], "d": []}
    assert not T.has_cycle(lambda n: g[n], "a")      # diamond, not a cycle
    g["d"] = ["a"]
    assert T.has_cycle(lambda n: g[n], "a")


def lut(name, init, pins, z):
    pins = list(pins) + [None] * (4 - len(pins))
    return dict(name=name, init=init, a=pins[0], b=pins[1], c=pins[2], d=pins[3], z=z)


def init_of(fn, n):
    v = 0
    for r in range(16):
        bits = [(r >> i) & 1 for i in range(4)]
        if fn(*bits[:n]):
            v |= 1 << r
    return v


def test_lutgraph_cone_and_match():
    # two-LUT cone: q = (a & b) | (c ^ d), built twice with scrambled pin order
    def build(pin_order, pfx):
        pa, pb, pc, pd = [pfx + x for x in pin_order]
        luts = [lut(pfx + "l1", init_of(lambda x, y: x & y, 2), [pa, pb], pfx + "t1"),
                lut(pfx + "l2", init_of(lambda x, y, z, w: x | (y ^ z) if False else 0, 4), [], pfx + "dead"),
                lut(pfx + "l3", init_of(lambda t, c, d: t | (c ^ d), 3), [pfx + "t1", pc, pd], pfx + "y")]
        luts.pop(1)
        ffs = [dict(name=pfx + "ff", d=pfx + "y", q=pfx + "q")]
        return T.LutGraph(luts, ffs)

    g1, g2 = build("abcd", "x"), build("dcba", "y")
    for g, pfx in ((g1, "x"), (g2, "y")):
        leaves = sorted(g.support(pfx + "y"))
        assert len(leaves) == 4
        assert g.kind(leaves[0]) == "pad"
    raw, _ = T.strip_specimen(g1, "spec", "logic")
    assert len(raw) == 1 and raw[0]["n_leaves"] == 4
    lib = T.Library.from_raw(raw)
    r = T.match_ff(g2, lib, "yq")
    assert r["status"] == "matched" and r["verified"] and r["n_leaves"] == 4
    assert r["luts"] == ["yl1", "yl3"]
    # a different function must not match
    g3 = T.LutGraph([lut("m", init_of(lambda a, b, c, d: a & b & c & d, 4), ["p", "q", "r", "s"], "o")],
                    [dict(name="f", d="o", q="fq")])
    assert T.match_ff(g3, lib, "fq")["status"] == "unmatched"


def test_const_pin_folding_and_ff_hops():
    # q1 <= a & 1'b1 ; q2 <= q1 ^ b : hop 0 cone leaves {q1,b}, hop 1 leaves {a,b}
    luts = [lut("l1", init_of(lambda x, y: x & y, 2), ["a", "1'b1"], "w1"),
            lut("l2", init_of(lambda x, y: x ^ y, 2), ["q1", "b"], "w2")]
    ffs = [dict(name="f1", d="w1", q="q1"), dict(name="f2", d="w2", q="q2")]
    g = T.LutGraph(luts, ffs, classify=lambda n: "pad" if n in ("a", "b") else "other")
    assert g.support("w2", 0) == {"q1", "b"}
    assert g.support("w2", 1) == {"a", "b"}
    raw, _ = T.strip_specimen(g, "s", "k")
    assert [(r["ff"], r["hops"]) for r in raw] == [("f2", 1)]      # f1 is 1-leaf: trivial
    lib = T.Library.from_raw(raw)
    r = T.match_ff(g, lib, "q2")
    assert r["status"] == "matched" and r["hops"] == 1 and r["ffs"] == ["f1", "f2"]


def test_cyclic_cone_reported():
    luts = [lut("l1", init_of(lambda x, y: x ^ y, 2), ["a", "w2"], "w1"),
            lut("l2", init_of(lambda x: x, 1), ["w1"], "w2")]
    g = T.LutGraph(luts, [dict(name="f", d="w1", q="q")])
    assert T.match_ff(g, T.Library([]), "q")["status"] == "cyclic"
