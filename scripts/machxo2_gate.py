#!/usr/bin/env python3.15t
"""Run the MachXO2 Diamond-oracle comparison over every corpus set, serially, and print one headline.

    python3.15t scripts/machxo2_gate.py --tag base [--workers 4] [--sets old constructs coverage globals]
    python3.15t scripts/machxo2_gate.py --diff base after

Sets: old = diamond-fuzz (2779), constructs, coverage, globals (multi-clock / secondary-control designs),
coverage2 (scripts/machxo2_coverage_specimens.py: corners, H06/V06 spans, edge stubs, IOLOGIC).
Per-set summaries land in tmp/ocmp/<tag>/<set>.json. Headline counts every non-MATCH as a fault.
Each set is one machxo2_oracle_compare.py run (a shared lease, not the exclusive heavy lock; --cache reuses
unchanged per-design results, scripts/gate_cache.py).
"""
import argparse
import glob
import json
import os
import shutil
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import machxo2_oracle_fields as XF  # noqa: E402
DIRS = {
    "old": ("diamond-fuzz/targets", "corpus/machxo2/diamond-fuzz"),
    "constructs": ("corpus/machxo2/constructs",) * 2,
    "coverage": ("corpus/machxo2/coverage",) * 2,
    "globals": ("corpus/machxo2/globals",) * 2,
    "coverage2": ("corpus/machxo2/coverage2",) * 2,
    "coverage3": ("corpus/machxo2/coverage3",) * 2,
    "globals2": ("corpus/machxo2/globals2",) * 2,
    "coverage4": ("corpus/machxo2/coverage4",) * 2,
    "coverage5": ("corpus/machxo2/coverage5",) * 2,
    "coverage6": ("corpus/machxo2/coverage6",) * 2,
    "coverage7": ("corpus/machxo2/coverage7",) * 2,
    "coverage8": ("corpus/machxo2/coverage8",) * 2,
    "bankvccio": ("corpus/machxo2/bankvccio",) * 2,
    "coverage9": ("corpus/machxo2/coverage9",) * 2,
    "coverage10": ("corpus/machxo2/coverage10",) * 2,
    "coverage11": ("corpus/machxo2/coverage11",) * 2,
    "wre1": ("corpus/machxo2/wre1",) * 2,
    "efbpad1": ("corpus/machxo2/efbpad1",) * 2,
}
DEVICE = "LCMXO2-1200"


def _field(s, name):
    r = {}
    for k, v in s["site_field_verdicts"].items():
        if k.startswith(name + ":"):
            r[k.split(":")[1]] = v
    return r


def headline(s):
    pips, nets = s["pips"], s["net_verdicts"]
    out = {"pips": (pips.get("MATCH", 0), sum(pips.values())),
           "nets": (nets.get("MATCH", 0), sum(nets.values()))}
    for key, fld in (("reg_clock", "FF#.lift.clk"), ("reg_ce", "FF#.lift.ce"),
                     ("reg_lsr", "FF#.lift.lsr"), ("reg_d", "FF#.lift.d")):
        f = _field(s, fld)
        out[key] = (f.get("MATCH", 0), sum(f.values()))
    for cls in XF.CLASSES:       # new site-field classes (#105 scoring extension)
        c = {}
        for k, v in s["site_field_verdicts"].items():
            if k.startswith(cls):
                c[k.rsplit(":", 1)[1]] = c.get(k.rsplit(":", 1)[1], 0) + v
        out[cls.rstrip(".")] = (c.get("MATCH", 0), sum(c.values()))
    return out


def load(tag):
    d = os.path.join(REPO, "tmp", "ocmp", tag)
    return {n: json.load(open(os.path.join(d, n + ".json")))
            for n in DIRS if os.path.exists(os.path.join(d, n + ".json"))}


def gate_results(S):
    """{set: {category: {matched, missing, extra, wrong}}} for provenance.corpus.record_gate_run."""
    results = {}
    for name, s in S.items():
        h = headline(s)
        r = results[name] = {k: {"matched": a, "missing": b - a, "extra": 0, "wrong": 0} for k, (a, b) in h.items()}
        # pips/nets verdict split (MISMATCH -> wrong)
        for sec, cat in (("pips", "pips"), ("net_verdicts", "nets")):
            v = s.get(sec, {})
            r[cat] = {"matched": v.get("MATCH", 0), "wrong": v.get("MISMATCH", 0),
                      "missing": sum(n for k, n in v.items() if k not in ("MATCH", "MISMATCH") and "ONLY" not in k and "EXTRA" not in k),
                      "extra": sum(n for k, n in v.items() if "LIFT_ONLY" in k or "EXTRA" in k)}
    return results


def record(tag):
    """Write this tag's results to the machxo2 provenance DB (databases/machxo2/provenance.db unless
    PLURIBUS_SQLITE_PATH is set). Needs the sets declared as corpus members: claims_register.py --family machxo2."""
    os.environ.setdefault("PLURIBUS_SQLITE_PATH", os.path.join(REPO, "databases", "machxo2", "provenance.db"))
    sys.path.insert(0, REPO)
    import db
    import schema
    from provenance import corpus as C
    from provenance import evidence_io as E
    S = load(tag)
    if not S:
        return None
    schema.init()
    with db.engine().begin() as conn:
        E.ensure_family(conn, "machxo2")
        for n in S:   # a new DIRS set is a member from its first gate run
            rel = DIRS[n][1]
            C.ensure_member(conn, "machxo2", n, "oracle-build", E.git_head(REPO), device=DEVICE, source_ref=rel,
                            gate_script="scripts/machxo2_gate.py", required=True,
                            expected={"headline": 100, "wrong": 0,
                                      "designs": sum(1 for p in glob.glob(os.path.join(REPO, rel, "*")) if os.path.isdir(p))})
        return C.record_gate_run(conn, "machxo2", "scripts/machxo2_gate.py", E.git_head(REPO), gate_results(S),
                                 params={"tag": tag}, summary={"note": "per-set aggregate; per-design results in corpus/machxo2/*/_compare_summary.json"})


def coverage_lines(sets=None):
    """Routing-connection coverage of the oracle corpus: 'no fault' outside this set means untested."""
    sys.path.insert(0, os.path.join(REPO, "scripts"))
    import machxo2_oracle_coverage as C
    db = C.restrict(C.load_db(os.path.join(REPO, "device-db", "MachXO2")), DEVICE)
    cfgs = []
    for n in sets or DIRS:
        cfgs += glob.glob(os.path.join(REPO, DIRS[n][1], "*", "decoded.config"))
    if not cfgs:
        return ["  COVERAGE    no decoded.config found: untested"]
    used, _ = C.exercised(cfgs, db)
    typed = sorted(t for t in db if db[t])
    tot, hit = sum(len(db[t]) for t in typed), sum(len(used[t]) for t in typed)
    dp, dh = C.distinct_pairs(db, used)
    never = [t for t in typed if not used[t]]
    low = sorted(((100 * len(used[t]) / len(db[t]), t) for t in typed if used[t]))[:6]
    return [f"  COVERAGE    {DEVICE}, {len(cfgs)} designs: connections {hit}/{tot} = {100 * hit / tot:.1f}%; "
            f"distinct (dest,src) {dh}/{dp} = {100 * dh / dp:.1f}%; tile types exercised {len(typed) - len(never)}/{len(typed)}",
            "  UNTESTED    types never exercised: " + (" ".join(never) or "none"),
            "  LOWEST      " + "  ".join(f"{t} {p:.1f}%" for p, t in low)]


def show(tag):
    S = load(tag)
    tot = {}
    print(f"== {tag}")
    for n, s in S.items():
        h = headline(s)
        print(f"  {n:11s} failed={len(s['failed'])} " + "  ".join(f"{k} {a}/{b}" for k, (a, b) in h.items()))
        for k, (a, b) in h.items():
            t = tot.setdefault(k, [0, 0])
            t[0] += a
            t[1] += b
    print("  ALL         " + "  ".join(f"{k} {a}/{b} = {100.0 * a / b if b else 0:.2f}%"
                                      for k, (a, b) in tot.items()))
    print("\n".join(coverage_lines()))
    return S


def diff(a, b):
    A, B = load(a), load(b)
    for n in A:
        if n not in B:
            continue
        for sec in ("pips", "net_verdicts", "site_field_verdicts", "gkey_verdicts"):
            ka, kb = A[n][sec], B[n][sec]
            for k in sorted(set(ka) | set(kb)):
                if ka.get(k, 0) != kb.get(k, 0):
                    print(f"  {n:11s} {sec}.{k}: {ka.get(k, 0)} -> {kb.get(k, 0)}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tag")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--sets", nargs="*", default=list(DIRS))
    ap.add_argument("--old-targets", help="dir holding the old fuzz targets' impl1/*.bit (untracked; "
                    "a worktree lacks them: point at the main checkout)")
    ap.add_argument("--no-cache", action="store_true",
                    help="recompute every design (default reuses results whose design, code and data inputs are unchanged: tmp/gatecache)")
    ap.add_argument("--diff", nargs=2, metavar=("A", "B"))
    a = ap.parse_args()
    if a.diff:
        show(a.diff[0])
        show(a.diff[1])
        diff(*a.diff)
        return 0
    od = os.path.join(REPO, "tmp", "ocmp", a.tag)
    os.makedirs(od, exist_ok=True)
    for n in a.sets:
        tdir, out = DIRS[n]
        if n == "old" and a.old_targets:
            tdir = a.old_targets
        cmd = [sys.executable, os.path.join(REPO, "scripts", "machxo2_oracle_compare.py"),
               "--targets-dir", os.path.join(REPO, tdir), "--out", os.path.join(REPO, out),
               "--workers", str(a.workers)] + ([] if a.no_cache else ["--cache"])
        with open(os.path.join(od, n + ".log"), "w") as fh:
            rc = subprocess.run(cmd, stdout=fh, stderr=subprocess.STDOUT).returncode
        if rc:
            print(f"compare {n} exit {rc}; see {od}/{n}.log")
            return 1
        shutil.copy(os.path.join(REPO, out, "_compare_summary.json"), os.path.join(od, n + ".json"))
    show(a.tag)
    run_id = None
    try:
        run_id = record(a.tag)
        print(f"provenance gate_run {run_id}")
    except SystemExit as e:   # results stay in tmp/ocmp/<tag>; the exit code still flags the missing record
        print(f"provenance NOT recorded ({e}); fix the DB, then: claims_register.py --family machxo2")
    sys.path.insert(0, REPO)
    from provenance import corpus as C
    return C.gate_exit_code(run_id, "scripts/machxo2_gate.py")


if __name__ == "__main__":
    sys.exit(main())
