#!/usr/bin/env python3.15t
"""List the (dest,src) routing pairs of LCMXO2-1200 that no oracle-corpus design exercises.

Coverage is computed exactly as the gate's COVERAGE line (machxo2_gate.coverage_lines): pairs defined in the
`.mux` blocks of device-db tiledata bits.db for tile types on the device; exercised = an `arc:` line in any
set's decoded.config. Output: per-tile-type and per-wire-class tables of never-exercised distinct pairs.
Wire class = wire name with digit runs replaced by `#` (N1_V02N0701 -> N#_V#N#), plus the dest/src class pair.

Usage: python3.15t scripts/machxo2_coverage_gaps.py [--sets coverage6 ...] [--dump FILE.tsv] [--top 40]
Log:   tmp/logs/machxo2_coverage_gaps.log (stdout is mirrored)
"""
import argparse
import collections
import glob
import logging
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import machxo2_gate as G  # noqa: E402
import machxo2_oracle_coverage as C  # noqa: E402


def wclass(w):
    return re.sub(r"\d+", "#", w)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--sets", nargs="*", default=list(G.dirs()))
    ap.add_argument("--corpus-root", default=REPO, help="dir holding corpus/machxo2/<set> (a worktree lacks built outputs)")
    ap.add_argument("--dump", help="write every never-exercised (type, dest, src) as TSV")
    ap.add_argument("--top", type=int, default=30)
    a = ap.parse_args()
    os.makedirs(os.path.join(REPO, "tmp", "logs"), exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(message)s", handlers=[
        logging.FileHandler(os.path.join(REPO, "tmp", "logs", "machxo2_coverage_gaps.log"), "w"),
        logging.StreamHandler(sys.stdout)])
    log = logging.getLogger("gaps")
    db = C.restrict(C.load_db(os.path.join(REPO, "device-db", "MachXO2")), G.DEVICE)
    cfgs = []
    for n in a.sets:
        cfgs += glob.glob(os.path.join(a.corpus_root, G.dirs()[n][1], "*", "decoded.config"))
    used, unknown = C.exercised(cfgs, db)
    anyused = set().union(*used.values()) if used else set()
    typed = sorted(t for t in db if db[t])
    allpairs = set().union(*db.values())
    gap = sorted(allpairs - anyused)
    log.info("%d designs; distinct pairs %d, exercised %d, never exercised %d", len(cfgs), len(allpairs),
             len(anyused), len(gap))
    log.info("connections (per tile type): %d / %d", sum(len(used[t]) for t in typed), sum(len(db[t]) for t in typed))

    # which tile types define each never-exercised pair
    owners = collections.defaultdict(list)
    for t in typed:
        for p in db[t]:
            if p in set(gap):
                owners[p].append(t)
    by_type = collections.Counter()
    for p, ts in owners.items():
        for t in ts:
            by_type[t] += 1
    log.info("\n== never-exercised distinct pairs by tile type (type: gap / defined, share of type's pairs never used anywhere)")
    for t, n in sorted(by_type.items(), key=lambda x: -x[1]):
        log.info("  %-22s %5d / %5d  type-local exercised %5d", t, n, len(db[t]), len(used[t]))

    by_cls = collections.Counter(), collections.Counter(), collections.Counter()
    for (d, s) in gap:
        by_cls[0][wclass(d)] += 1
        by_cls[1][wclass(s)] += 1
        by_cls[2][(wclass(d), wclass(s))] += 1
    for title, c in zip(("dest wire class", "source wire class", "dest <- source class"), by_cls):
        log.info("\n== never-exercised pairs by %s (top %d of %d)", title, a.top, len(c))
        for k, n in c.most_common(a.top):
            log.info("  %5d  %s", n, k if isinstance(k, str) else " <- ".join(k))

    log.info("\n== type x dest class (top %d)", a.top)
    tc = collections.Counter()
    for p, ts in owners.items():
        for t in ts:
            tc[(t, wclass(p[0]))] += 1
    for (t, c), n in tc.most_common(a.top):
        log.info("  %5d  %-22s %s", n, t, c)
    log.info("\n== tile types with unknown arcs (arc not in db; should be 0): %d", sum(unknown.values()))
    if a.dump:
        with open(a.dump, "w") as f:
            for (d, s) in gap:
                f.write(f"{','.join(owners[(d, s)])}\t{d}\t{s}\t{wclass(d)}\t{wclass(s)}\n")
        log.info("dumped %d pairs to %s", len(gap), a.dump)


if __name__ == "__main__":
    main()
