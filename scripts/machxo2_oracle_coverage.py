#!/usr/bin/env python3
"""Coverage of the MachXO2 Diamond oracle corpus: which routing connections
defined in device-db are exercised by at least one corpus design.

A fault the comparison does not find may simply be untested; this reports how
much is tested.  Connection = (tile type, dest wire, source wire) from the
`.mux` blocks of device-db/MachXO2/tiledata/<type>/bits.db; exercised = an
`arc:` line of that type in any corpus `decoded.config`.

Usage: python3.15t scripts/machxo2_oracle_coverage.py [--corpus DIR]
Log:   tmp/logs/machxo2_oracle_coverage.log
"""
import argparse, collections, glob, logging, os, sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_db(dbroot):
    db = collections.defaultdict(set)
    for d in sorted(glob.glob(os.path.join(dbroot, "tiledata", "*"))):
        f = os.path.join(d, "bits.db")
        if not os.path.exists(f):
            continue
        dst = None
        for line in open(f):
            s = line.strip()
            if s.startswith(".mux "):
                dst = s.split()[1]
            elif s.startswith("."):
                dst = None
            elif dst and s:
                db[os.path.basename(d)].add((dst, s.split()[0]))
    return db


def restrict(db, device):
    import json
    tg = json.load(open(os.path.join(REPO, "device-db", "MachXO2", device, "tilegrid.json")))
    present = {v["type"] for v in tg.values()}
    return {t: v for t, v in db.items() if t in present}


def exercised(cfgs, db):
    """(used[type] = {(dst, src)}, unknown arc count per type) over decoded.config files."""
    used, unknown = collections.defaultdict(set), collections.Counter()
    for f in cfgs:
        t = None
        for line in open(f):
            s = line.strip()
            if s.startswith(".tile"):
                t = s.split(None, 1)[1].split(":")[-1]
            elif s.startswith("arc:") and t:
                _, dst, src = s.split()
                if (dst, src) in db.get(t, ()):
                    used[t].add((dst, src))
                else:
                    unknown[t] += 1
    return used, unknown


def distinct_pairs(db, used):
    """Distinct (dst, src) pairs across tile types: variants of one tile do not inflate the denominator."""
    d = set().union(*db.values())
    return len(d), len(set().union(*used.values())) if used else 0


def per_type_lines(db, used):
    return [f"  {t:22s} defined {len(db[t]):5d}  exercised {len(used[t]):5d}  {100 * len(used[t]) / len(db[t]):5.1f}%"
            for t in sorted(db) if db[t]]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--corpus", nargs="+", default=[os.path.join(REPO, "corpus", "machxo2", "diamond-fuzz")],
                    help="dirs holding <design>/decoded.config (several allowed)")
    ap.add_argument("--device", help="restrict to tile types present in this device's tilegrid (e.g. LCMXO2-1200)")
    ap.add_argument("--per-type", action="store_true", help="list every tile type, not only the 12 largest")
    ap.add_argument("--dbroot", default=os.path.join(REPO, "device-db", "MachXO2"))
    a = ap.parse_args()
    os.makedirs(os.path.join(REPO, "tmp", "logs"), exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", handlers=[
        logging.FileHandler(os.path.join(REPO, "tmp", "logs", "machxo2_oracle_coverage.log")),
        logging.StreamHandler(sys.stdout)])
    log = logging.getLogger("cov")
    db = load_db(a.dbroot)
    cfgs = [f for c in a.corpus for f in glob.glob(os.path.join(c, "*", "decoded.config"))]
    if not cfgs:
        log.error("no decoded.config under %s", a.corpus)
        sys.exit(1)
    if a.device:
        db = restrict(db, a.device)
        log.info("restricted to %d tile types present on %s", len(db), a.device)
    used, unknown = exercised(cfgs, db)
    tot = sum(len(v) for v in db.values())
    hit = sum(len(v) for v in used.values())
    log.info("designs: %d; connections defined: %d; exercised by >=1 design: %d (%.1f%%)",
             len(cfgs), tot, hit, 100 * hit / tot)
    log.info("arcs in configs missing from the db (should be 0): %d", sum(unknown.values()))
    typed = [t for t in db if db[t]]
    log.info("tile types with routing: %d; never exercised: %d", len(typed),
             sum(1 for t in typed if not used[t]))
    log.info("never-exercised types: %s", " ".join(sorted(t for t in typed if not used[t])))
    dp, dh = distinct_pairs(db, used)
    log.info("distinct (dest, source) pairs over all types: %d; exercised in any type: %d (%.1f%%)", dp, dh, 100 * dh / dp)
    lines = per_type_lines(db, used)
    for ln in (lines if a.per_type else sorted(lines, key=lambda x: -int(x.split()[2]))[:12]):
        log.info(ln)


if __name__ == "__main__":
    main()
