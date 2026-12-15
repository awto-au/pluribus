#!/usr/bin/env python3.15t
"""Per-IO_TYPE CRAM bit signature vs LVCMOS33 on the same pad/pull/drive (#204).

For every re_iostd_<TYPE>_<PULL>_d<N> target, diff its CRAM against re_iostd_LVCMOS33_<PULL>_d<N>
(same design, only IO_TYPE differs). Output per TYPE: {tile-type:(frame_off,bit_off)=value} with
the count of variants where the bit differs / total.  A bit differing in all variants with a fixed
value is an IO_TYPE bit outside the already-decoded pad fields.
Usage: python3.15t scripts/machxo2_pio_bank_bits.py [--root DIR]
Log:   tmp/logs/machxo2_pio_bank_bits.log
"""
import json, os, re, sys
from collections import defaultdict
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import machxo2_pio_bank_diff as D  # noqa: E402

ROOT = os.path.join(D.MAIN, "diamond-fuzz", "targets")


def tile_of(f, j):
    for nm, m in D._env()["tg"].items():
        if m["start_frame"] <= f < m["start_frame"] + m["cols"] and m["start_bit"] <= j < m["start_bit"] + m["rows"]:
            return nm, m["type"], f - m["start_frame"], j - m["start_bit"]
    return None


def pair_main(ta, tb):
    """Same-design diff of IO_TYPE ta vs tb for every PULL/drive variant; PIC/bank tiles only."""
    out = {}
    for pull in ("NONE", "UP", "DOWN", "FAILSAFE"):
        for d in (4, 8, 12, 16):
            pa, pb = (os.path.join(ROOT, f"re_iostd_{t}_{pull}_d{d}", "impl1", "fuzz_impl1.bit") for t in (ta, tb))
            if not (os.path.exists(pa) and os.path.exists(pb)):
                continue
            ca, cb = D.cram(pa), D.cram(pb)
            ds = []
            for f in range(len(ca)):
                for j in range(len(ca[f])):
                    if ca[f][j] != cb[f][j]:
                        r = tile_of(f, j)
                        ds.append(f"{r[0]}:F{r[2]}B{r[3]}={cb[f][j]}" if r else f"?F{f}B{j}")
            print(f"{ta} vs {tb} {pull} d{d}: {' '.join(ds) if ds else 'IDENTICAL'}")
            out[(pull, d)] = ds
    return out


def main():
    if len(sys.argv) == 4 and sys.argv[1] == "--pair":
        return pair_main(sys.argv[2], sys.argv[3])
    names = [n for n in os.listdir(ROOT) if n.startswith("re_iostd_")]
    ref = {}
    for n in names:
        m = re.match(r"re_iostd_(.+)_(NONE|UP|DOWN|FAILSAFE)_d(\d+)$", n)
        if m and m.group(1) == "LVCMOS33":
            ref[m.group(2) + m.group(3)] = n
    res = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    nvar = defaultdict(int)
    for n in sorted(names):
        m = re.match(r"re_iostd_(.+)_(NONE|UP|DOWN|FAILSAFE)_d(\d+)$", n)
        if not m or m.group(1) == "LVCMOS33" or m.group(2) + m.group(3) not in ref:
            continue
        t = m.group(1)
        pb = os.path.join(ROOT, n, "impl1", "fuzz_impl1.bit")
        if not os.path.exists(pb):
            continue
        a = D.cram(os.path.join(ROOT, ref[m.group(2) + m.group(3)], "impl1", "fuzz_impl1.bit"))
        b = D.cram(os.path.join(ROOT, n, "impl1", "fuzz_impl1.bit"))
        nvar[t] += 1
        for f in range(len(a)):
            if a[f] != b[f]:
                for j in range(len(a[f])):
                    if a[f][j] != b[f][j]:
                        r = tile_of(f, j)
                        res[t][(r[0], r[1], r[2], r[3], b[f][j])][0] += 1
    for t in sorted(res):
        print(f"== {t} (variants {nvar[t]})")
        for k, (c, _) in sorted(res[t].items()):
            print(f"   {k[0]}:{k[1]} frame+{k[2]} bit+{k[3]} -> {k[4]}  in {c}/{nvar[t]}")


if __name__ == "__main__":
    main()
