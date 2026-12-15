#!/usr/bin/env python3.15t
"""Before/after table of machxo2_oracle_compare results (#105): pips, nets, FF fields, gkey verdicts.

Usage: python3.15t scripts/machxo2_compare_diff.py <before-root> <after-root> set [set ...]
Each root holds <set>/<target>/compare.json.  Every non-MATCH verdict is a fault; a rise is flagged.
"""
import json
import os
import sys
from collections import Counter

OK = {"MATCH", "AGREE"}


def load(root, st):
    d = os.path.join(root, st)
    tot = {k: Counter() for k in ("pips", "nets", "fields", "gkey")}
    for t in sorted(os.listdir(d)):
        p = os.path.join(d, t, "compare.json")
        if not os.path.exists(p):
            continue
        r = json.load(open(p))
        tot["pips"].update(r["pips"])
        tot["nets"].update(r["net_verdicts"])
        for k, v in r["site_field_verdicts"].items():
            if k.startswith(("FF#.lift.", "REG")) or ".lift." in k:
                tot["fields"][k] += v
        tot["gkey"].update(r["gkey_verdicts"])
    return tot


def main():
    before, after, sets = sys.argv[1], sys.argv[2], sys.argv[3:]
    for st in sets:
        b, a = load(before, st), load(after, st)
        print(f"== {st}")
        for grp in ("pips", "nets", "fields", "gkey"):
            keys = sorted(set(b[grp]) | set(a[grp]))
            tb, ta = sum(b[grp].values()), sum(a[grp].values())
            mb = sum(v for k, v in b[grp].items() if k.split(":")[-1] in OK)
            ma = sum(v for k, v in a[grp].items() if k.split(":")[-1] in OK)
            print(f" {grp}: matched {mb}/{tb} -> {ma}/{ta}")
            for k in keys:
                x, y = b[grp][k], a[grp][k]
                if x != y:
                    bad = k.split(":")[-1] not in OK
                    print(f"    {k:55s} {x:7d} -> {y:7d}{'  RISE' if bad and y > x else ''}")


if __name__ == "__main__":
    main()
