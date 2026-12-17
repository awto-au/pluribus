#!/usr/bin/env python3.15t
"""Tally MachXO2 lift arcs skipped (a side failed to globalise), by wire family.

usage: machxo2_skipped_arcs.py [--device LCMXO2-1200] CONFIG...
Log: tmp/logs/machxo2_skipped_arcs.log
"""
import argparse
import collections
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))


def family(name):
    return re.sub(r"\d+", "#", name)


def skipped_arcs(lift, pc):
    """Arcs where gkey fails on both ends or one end (same test as recover_netlist)."""
    out = []
    for (r, c, sink, source) in pc.arcs:
        ks, kd = lift.arc_gkey(r, c, sink), lift.arc_gkey(r, c, source)
        if ks is None or kd is None:
            out.append((r, c, sink, source, ks is None, kd is None))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--device", default="LCMXO2-1200")
    ap.add_argument("configs", nargs="+")
    a = ap.parse_args()
    import toolchain
    os.environ.setdefault("TRELLIS_DBROOT", toolchain.trellis_dbroot())
    from lifters import machxo2_lift as ML
    os.makedirs(os.path.join(ROOT, "tmp", "logs"), exist_ok=True)
    log = open(os.path.join(ROOT, "tmp", "logs", "machxo2_skipped_arcs.log"), "w")

    def p(s):
        print(s)
        log.write(s + "\n")
    lift = ML.MachXO2Lift(a.device)
    tot = collections.Counter()
    fam = collections.Counter()
    ex = {}
    for cfg in a.configs:
        pc = lift.parse_config(cfg)
        sk = skipped_arcs(lift, pc)
        p(f"{cfg}: arcs {len(pc.arcs)} skipped {len(sk)}")
        tot["arcs"] += len(pc.arcs)
        tot["skipped"] += len(sk)
        for r, c, sink, source, sn, sc in sk:
            for nm, bad in ((sink, sn), (source, sc)):
                if bad:
                    fam[family(nm)] += 1
                    ex.setdefault(family(nm), (r, c, nm))
    p(f"TOTAL arcs {tot['arcs']} skipped {tot['skipped']}")
    for f, n in fam.most_common():
        p(f"  {n:7d} {f}   e.g. {ex[f]}")


if __name__ == "__main__":
    main()
