#!/usr/bin/env python3.15t
"""Generate MachXO2 WRE-polarity specimens: corpus/machxo2/wre1/<name>/ (gitignored, built by Diamond), #227.

One DPR16X4C / SPR16X4C per design, WRE driven by a fabric function of FFs b[8], b[9]:
  straight | inverted in RTL | AND | NAND | XOR | const 1 | const 0 | FF with inverted-sense (~q via LUT then FF)
Build: python3.15t scripts/machxo2_construct_build.py --dir corpus/machxo2/wre1
Usage: python3.15t scripts/machxo2_wre_specimens.py [--out DIR]
"""
import argparse
import os
import random
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import machxo2_coverage_specimens as CS  # noqa: E402
import machxo2_coverage10_specimens as C10  # noqa: E402

WRE_FUNCS = {
    "straight": "{a}", "inv": "~{a}", "and": "{a} & {b}", "nand": "~({a} & {b})", "xor": "{a} ^ {b}",
    "nor": "~({a} | {b})", "one": "1'b1", "zero": "1'b0",
}


def specimens(out):
    names = []
    k = 0
    for dual in (True, False):
        for fn, expr in WRE_FUNCS.items():
            rng = random.Random(22700 + k)
            d = C10.D(rng)
            b = d.lfsr_bank(24, d.inp("din"), loc=False)
            q = [d.wire(f"r_{j}") for j in range(4)]
            w = d.wire("wre")
            d.v.append(f"  assign {w} = {expr.format(a=b[8], b=b[9])};")
            if dual:
                d.v.append(f'  DPR16X4C u0 (.DI3({b[0]}), .DI2({b[1]}), .DI1({b[2]}), .DI0({b[3]}),'
                           f' .WAD3({b[4]}), .WAD2({b[5]}), .WAD1({b[6]}), .WAD0({b[7]}), .WRE({w}), .WCK(clk),'
                           f' .RAD3({b[10]}), .RAD2({b[11]}), .RAD1({b[12]}), .RAD0({b[13]}),'
                           f' .DO3({q[3]}), .DO2({q[2]}), .DO1({q[1]}), .DO0({q[0]}));')
            else:
                d.v.append(f'  SPR16X4C u0 (.DI3({b[0]}), .DI2({b[1]}), .DI1({b[2]}), .DI0({b[3]}),'
                           f' .AD3({b[4]}), .AD2({b[5]}), .AD1({b[6]}), .AD0({b[7]}), .WRE({w}), .CK(clk),'
                           f' .DO3({q[3]}), .DO2({q[2]}), .DO1({q[1]}), .DO0({q[0]}));')
            d.sink([d.ff(x, tag="o", loc=False) for x in q])
            t = rng.choice(CS.PLC)
            d.lp.append(f'LOCATE COMP "u0" SITE "R{t[0]}C{t[1]}A";')
            names.append(d.write(out, f"wre_{'dpr' if dual else 'spr'}_{fn}", f"{'DPR' if dual else 'SPR'}16X4C WRE = {expr}"))
            k += 1
    return names


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=os.path.join(REPO, "corpus", "machxo2", "wre1"))
    a = ap.parse_args()
    names = specimens(a.out)
    print(f"{len(names)} specimens in {a.out}")


if __name__ == "__main__":
    main()
