#!/usr/bin/env python3.15t
"""MachXO2 delaye1 specimens (#244): one-hot DELAYE DEL_VALUE on the edge S tiles PIC_RS0 (PR3) / PIC_LS0 (PL9), slots A and B.

LCMXO2-1200 TQFP100: PR3 = pads 71 (A) / 70 (B); PL9 = pads 20 (A) / 21 (B).
Per edge, values 0,1,2,4,8,16 -> one design each, both slots carry the same DEL_VALUE.
Usage: python3.15t scripts/machxo2_delaye1_specimens.py [--out DIR]
"""
import argparse
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import machxo2_coverage8_specimens as C8  # noqa: E402
import machxo2_specimen_common as SC  # noqa: E402

PADS = {"R": ("71", "70"), "L": ("20", "21")}   # (slot A, slot B)
VALUES = (0, 1, 2, 4, 8, 16)


def design(out, edge, val):
    v = []
    for i in range(2):
        v.append(f'  wire z{i};\n  DELAYE #(.DEL_MODE("USER_DEFINED"), .DEL_VALUE("DELAY{val}")) u{i} (.A(d{i}), .Z(z{i}));\n'
                 f"  {C8.FF % (f'f{i}', f'z{i}', 'clk', f'q{i}')}")
    vv = ("module top (clk, d0, d1, q0, q1);\n  input clk, d0, d1;\n  output q0, q1;\n" + "\n".join(v) + "\nendmodule\n")
    pairs = [("clk", "88"), ("d0", PADS[edge][0]), ("d1", PADS[edge][1]), ("q0", "30"), ("q1", "31")]
    return SC.write(out, f"dlye_{edge}_{val}", vv, C8.lp_pads(pairs),
                    f"delaye1 specimen: DELAYE DEL_VALUE DELAY{val} on {edge} edge S tile, slots A/B", "delaye1")


def specimens(out):
    return [design(out, e, v) for e in "RL" for v in VALUES]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=os.path.join(REPO, "corpus", "machxo2", "delaye1"))
    a = ap.parse_args()
    print(f"{len(specimens(a.out))} specimens in {a.out}")


if __name__ == "__main__":
    main()
