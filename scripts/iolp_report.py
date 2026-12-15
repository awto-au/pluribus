#!/usr/bin/env python3.15t
"""List IOLP.pin (IOLOGIC pin wiring, #205) non-MATCH records from compare outputs.

    python3.15t scripts/iolp_report.py corpus/machxo2/diamond-fuzz [more dirs]   -> ./tmp/logs/iolp_report.log
"""
import collections
import glob
import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main(dirs):
    lines, tally = [], collections.Counter()
    for d in dirs:
        for p in sorted(glob.glob(os.path.join(d, "*", "compare.json"))):
            r = json.load(open(p))
            for s in r["sites"]:
                for f in s["fields"]:
                    if f["field"] == "IOLP.pin":
                        tally[f["verdict"]] += 1
                        if f["verdict"] != "MATCH":
                            lines.append(f"{r['target']:24s} {s['site']:10s} {f['verdict']:12s} {f['diamond']} | {f['pluribus']}")
    out = os.path.join(REPO, "tmp", "logs", "iolp_report.log")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    txt = "\n".join(lines) + f"\n{dict(tally)}\n"
    open(out, "w").write(txt)
    print(txt)


if __name__ == "__main__":
    main(sys.argv[1:] or [os.path.join(REPO, "corpus/machxo2/diamond-fuzz")])
