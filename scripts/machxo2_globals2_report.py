#!/usr/bin/env python3.15t
"""Before/after table of oracle-compare verdicts per corpus set (#109).

Usage: python3.15t scripts/machxo2_globals2_report.py BEFORE_DIR AFTER_DIR
Each DIR holds <set>__<target>/compare.json (prefixes g globals, x globals2, c constructs,
v coverage, w coverage2, o old sample).  Log: tmp/logs/machxo2_globals2_report.log
"""
import glob
import json
import os
import sys
from collections import Counter

SETS = {"g": "globals", "x": "globals2", "c": "constructs", "v": "coverage", "w": "coverage2", "o": "old"}


def load(d):
    out = {}
    for f in glob.glob(os.path.join(d, "*", "compare.json")):
        name = os.path.basename(os.path.dirname(f))
        try:
            out[name] = json.load(open(f))
        except json.JSONDecodeError:
            pass
    return out


def tally(res):
    t = {s: Counter() for s in SETS.values()}
    for name, r in res.items():
        s = SETS[name.split("__")[0]]
        c = t[s]
        c["targets"] += 1
        for k, v in r["pips"].items():
            c["pips " + k] += v
        for k, v in r["net_verdicts"].items():
            c["nets " + k] += v
        for k, v in r["site_field_verdicts"].items():
            if k.startswith("FF#.lift.clk:"):
                c["regclk " + k.split(":")[1]] += v
        for k, v in r["gkey_verdicts"].items():
            c["gkey " + k] += v
        fused = sum(1 for n in r["nets"] if n["verdict"] == "MISMATCH" and n["merged_with"])
        c["nets fused(MISMATCH, merged)"] += fused
        c["nets split(MISMATCH, 2+ classes)"] += sum(1 for n in r["nets"] if n["verdict"] == "MISMATCH" and n["lift_classes"] > 1)
    return t


def main():
    b, a = tally(load(sys.argv[1])), tally(load(sys.argv[2]))
    lines = []
    for s in SETS.values():
        keys = sorted(set(b[s]) | set(a[s]))
        lines.append(f"== {s} ({b[s]['targets']} -> {a[s]['targets']} targets)")
        for k in keys:
            if k == "targets":
                continue
            flag = "" if a[s][k] == b[s][k] else ("   <-- changed")
            lines.append(f"  {k:42s} {b[s][k]:>8} -> {a[s][k]:>8}{flag}")
    text = "\n".join(lines)
    print(text)
    os.makedirs("tmp/logs", exist_ok=True)
    open("tmp/logs/machxo2_globals2_report.log", "w").write(text + "\n")


if __name__ == "__main__":
    main()
