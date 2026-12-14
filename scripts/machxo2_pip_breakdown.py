#!/usr/bin/env python3.15t
"""Break non-MATCH pips down by verdict:reason x wire class from per-target compare.json.
Usage: machxo2_pip_breakdown.py [--corpus DIR] [--sets old=diamond-fuzz,constructs,coverage,globals] [--top N]
Log: ./tmp/logs/machxo2_pip_breakdown.log.  No tile-type axis: pip_detail does not carry one."""
import argparse, json, os, re, sys
from collections import Counter, defaultdict

REPO = os.environ.get("PLURIBUS_REPO") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAM = [("global", r"^(G|BRANCH|L|R|VPTX|VPRX|HPBX|HPSX|HSBX|CLK[OI]\d[TB]_DCC|JLPLLCLK|JCLKO)"),
       ("H01/H02/H06", r"^H\d\d[EW]"), ("V01/V02/V06", r"^V\d\d[NS]"),
       ("pad/IO", r"PAD|PIO|IOLOGIC|^JDI[A-D]$"), ("PLL", r"PLL|CLKFB|CLKINTFB|ECLK"),
       ("EBR", r"EBR"), ("slice-pin", r"^(J?[A-D]\d|J?F\d|J?Q\d|M\d|CLK\d|LSR\d|CE\d|DI\d|OFX\d|FCI|FCO)"),
       ]


def fam(w):
    for n, rx in FAM:
        if re.search(rx, w):
            return n
    return "other"


def wire_class(cls):
    a, _, b = cls.partition(">")
    return f"{fam(a)} > {fam(b)}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", default=os.path.join(REPO, "corpus/machxo2"))
    ap.add_argument("--sets", default="old=diamond-fuzz,constructs,coverage,globals")
    ap.add_argument("--top", type=int, default=40)
    a = ap.parse_args()
    os.makedirs(os.path.join(REPO, "tmp/logs"), exist_ok=True)
    out = []
    P = out.append
    for spec in a.sets.split(","):
        label, _, d = spec.partition("=")
        d = d or label
        base = os.path.join(a.corpus, d)
        match = 0
        by_reason = Counter()
        by_class = defaultdict(Counter)
        by_wire = defaultdict(Counter)
        n = 0
        for t in sorted(os.listdir(base)):
            p = os.path.join(base, t, "compare.json")
            if not os.path.exists(p):
                continue
            n += 1
            for k, cs in json.load(open(p))["pip_detail"].items():
                v = k.split(":")[0]
                for cls, c in cs.items():
                    if v == "MATCH":
                        match += c
                        continue
                    by_reason[k] += c
                    by_class[k][wire_class(cls)] += c
                    by_wire[k][cls] += c
        bad = sum(by_reason.values())
        P(f"== {label} ({n} targets): matched {match} / {match+bad} = {100*match/max(1,match+bad):.2f}%  non-match {bad}")
        vt = Counter()
        for k, c in by_reason.items():
            vt[k.split(":")[0]] += c
        P("  verdicts: " + ", ".join(f"{k} {v}" for k, v in vt.most_common()))
        rows = [(c, k, wc) for k, cc in by_class.items() for wc, c in cc.items()]
        rows.sort(reverse=True)
        P(f"  {'count':>7}  {'verdict:reason':<42} wire class (fam>fam)   top wires")
        for c, k, wc in rows[:a.top]:
            tops = [w for w, _ in by_wire[k].most_common() if wire_class(w) == wc][:3]
            P(f"  {c:>7}  {k:<42} {wc:<28} {', '.join(tops)}")
        P("")
    s = "\n".join(out)
    print(s)
    open(os.path.join(REPO, "tmp/logs/machxo2_pip_breakdown.log"), "w").write(s + "\n")


if __name__ == "__main__":
    main()
