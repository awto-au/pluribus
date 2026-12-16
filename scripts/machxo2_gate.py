#!/usr/bin/env python3.15t
"""Run the MachXO2 Diamond-oracle comparison over every corpus set, serially, and print one headline.

    python3.15t scripts/machxo2_gate.py --tag base [--workers 4] [--sets old constructs coverage globals]
    python3.15t scripts/machxo2_gate.py --diff base after    # SQL over two recorded runs

Sets: old = diamond-fuzz (2779), constructs, coverage, globals (multi-clock / secondary-control designs),
coverage2 (scripts/machxo2_coverage_specimens.py: corners, H06/V06 spans, edge stubs, IOLOGIC).
The record is the family DB (gate_runs / gate_results / gate_verdicts, #234); tmp/ocmp/<tag>/ is a disposable cache.
A --sets subset is recorded params.scope='partial' and skips done-criteria evaluation. Report and run diff:
scripts/machxo2_report.py. Headline counts every non-MATCH as a fault; proven-absent verdicts are separate columns.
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


# verdict -> scoring-faults bucket. ONE rule (docs: provenance/corpus.py headline): proven-absent verdicts are kept
# apart from real faults but are not matches, so they stay in the denominator.
ABSENT = {"NOT_IN_BITSTREAM": "not_in_bitstream", "BIT_IDENTICAL": "bit_identical", "UNDECIDABLE": "undecidable"}
MATCHED = ("MATCH", "AGREE")
WRONG = ("MISMATCH", "DISAGREE")
REG = {"FF#.lift.clk": "reg_clock", "FF#.lift.ce": "reg_ce", "FF#.lift.lsr": "reg_lsr", "FF#.lift.d": "reg_d"}


def bucket(verdict):
    if verdict in MATCHED:
        return "matched"
    if verdict in ABSENT:
        return ABSENT[verdict]
    if verdict in WRONG:
        return "wrong"
    if "LIFT_ONLY" in verdict or "EXTRA" in verdict:
        return "extra"
    return "missing"      # LIFT_MISSING, ORACLE_ONLY, ...: the oracle has it, the lift does not


def categories(section, field):
    """gate_results categories a verdict row counts toward (gkey rows are recorded, not headline)."""
    if section in ("pips", "nets"):
        return [section]
    if section != "site":
        return []
    out = [REG[field]] if field in REG else []
    out += [cls.rstrip(".") for cls in XF.CLASSES if field.startswith(cls)]
    return out


def split_key(k):
    f, _, v = k.rpartition(":")
    return f, v


def design_rows(cj):
    """[(section, field, verdict, count)] from one design's compare.json."""
    rows = [("pips", "pips", v, n) for v, n in cj["pips"].items()]
    rows += [("nets", "nets", v, n) for v, n in cj["net_verdicts"].items()]
    rows += [("site",) + split_key(k) + (n,) for k, n in cj["site_field_verdicts"].items()]
    rows += [("gkey",) + split_key(k) + (n,) for k, n in cj["gkey_verdicts"].items()]
    return rows


def set_rows(root, name, summary):
    """Per-design verdict rows of one set (corpus/machxo2/<set>/*/compare.json written by the compare run)."""
    from concurrent.futures import ThreadPoolExecutor
    out_dir = os.path.join(root, DIRS[name][1])
    failed = {t for t, _ in summary["failed"]}
    names = sorted(d for d in os.listdir(out_dir) if os.path.exists(os.path.join(out_dir, d, "compare.json")) and d not in failed)

    def one(d):
        with open(os.path.join(out_dir, d, "compare.json")) as fh:
            return d, design_rows(json.load(fh))
    with ThreadPoolExecutor(8) as ex:
        per = list(ex.map(one, names))
    if len(per) != summary["targets"] - len(failed):
        raise SystemExit(f"{name}: {len(per)} compare.json vs summary {summary['targets']} targets - {len(failed)} failed")
    return per


def aggregate(per_set):
    """{set: [(design, rows)]} -> (gate_results {set: {cat: counts}}, verdict rows for gate_verdicts)."""
    results, verdicts = {}, []
    for name, per in per_set.items():
        r = results[name] = {}
        for design, rows in per:
            for section, field, verdict, n in rows:
                verdicts.append({"member": name, "design": design, "section": section, "field": field,
                                 "verdict": verdict, "count": n})
                for cat in categories(section, field):
                    c = r.setdefault(cat, dict.fromkeys(("matched", "missing", "extra", "wrong") + tuple(ABSENT.values()), 0))
                    c[bucket(verdict)] += n
    return results, verdicts


def check_against_summary(per, summary, name):
    """The per-design rows must add up to the compare run's own set summary (guards stale compare.json)."""
    for sec, key in (("pips", "pips"), ("nets", "net_verdicts"), ("site", "site_field_verdicts"), ("gkey", "gkey_verdicts")):
        acc = {}
        for _, rows in per:
            for s, f, v, n in rows:
                if s == sec:
                    k = v if sec in ("pips", "nets") else f"{f}:{v}"
                    acc[k] = acc.get(k, 0) + n
        if acc != summary[key]:
            raise SystemExit(f"{name}: per-design {sec} verdicts do not sum to _compare_summary.json {key}")


def coverage_lines(sets=None, root=REPO):
    """Routing-connection coverage of the oracle corpus: 'no fault' outside this set means untested."""
    sys.path.insert(0, os.path.join(REPO, "scripts"))
    import machxo2_oracle_coverage as C
    db = C.restrict(C.load_db(os.path.join(REPO, "device-db", "MachXO2")), DEVICE)
    cfgs = []
    for n in sets or DIRS:
        cfgs += glob.glob(os.path.join(root, DIRS[n][1], "*", "decoded.config"))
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


def record(tag, root, per_set, summaries, partial):
    """Write this run (gate_runs, per-set gate_results, per-design gate_verdicts) to the machxo2 family DB
    (dbtools.family_db). The sets must be declared corpus members; ensure_member adds a new DIRS set on its first run."""
    sys.path.insert(0, REPO)
    import dbtools
    os.environ["PLURIBUS_SQLITE_PATH"] = dbtools.family_db("machxo2")
    import db
    import schema
    from provenance import corpus as C
    from provenance import evidence_io as E
    results, verdicts = aggregate(per_set)
    schema.init()
    with db.engine().begin() as conn:
        E.ensure_family(conn, "machxo2")
        for n in per_set:
            rel = DIRS[n][1]
            C.ensure_member(conn, "machxo2", n, "oracle-build", E.git_head(REPO), device=DEVICE, source_ref=rel,
                            gate_script="scripts/machxo2_gate.py", required=True,
                            expected={"headline": 100, "wrong": 0,
                                      "designs": sum(1 for p in glob.glob(os.path.join(root, rel, "*")) if os.path.isdir(p))})
        return C.record_gate_run(conn, "machxo2", "scripts/machxo2_gate.py", E.git_head(REPO), results,
                                 params={"tag": tag, "sets": sorted(per_set)}, partial=partial, verdicts=verdicts,
                                 summary={"failed": {n: len(sm["failed"]) for n, sm in summaries.items()}})


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tag")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--sets", nargs="*", default=list(DIRS))
    ap.add_argument("--old-targets", help="dir holding the old fuzz targets' impl1/*.bit (untracked; "
                    "a worktree lacks them: point at the main checkout)")
    ap.add_argument("--corpus-root", default=REPO,
                    help="checkout holding the untracked corpus outputs (oracle.json, bitstreams); a worktree points at the main checkout")
    ap.add_argument("--no-cache", action="store_true",
                    help="recompute every design (default reuses results whose design, code and data inputs are unchanged: tmp/gatecache)")
    ap.add_argument("--diff", nargs=2, metavar=("A", "B"), help="SQL diff of two recorded runs (tag or run id): scripts/machxo2_report.py")
    a = ap.parse_args()
    import machxo2_report as RP
    if a.diff:
        with RP._engine().connect() as conn:
            RP.diff(conn, *a.diff)
        return 0
    if not a.tag:
        ap.error("--tag is required for a run")
    root = os.path.abspath(a.corpus_root)
    partial = set(a.sets) != set(DIRS)     # a subset never evaluates the done criterion
    od = os.path.join(REPO, "tmp", "ocmp", a.tag)     # disposable cache of the set summaries, not the record
    os.makedirs(od, exist_ok=True)
    per_set, summaries = {}, {}
    for n in a.sets:
        tdir, out = DIRS[n]
        if n == "old" and a.old_targets:
            tdir = a.old_targets
        cmd = [sys.executable, os.path.join(REPO, "scripts", "machxo2_oracle_compare.py"),
               "--targets-dir", tdir if os.path.isabs(tdir) else os.path.join(root, tdir), "--out", os.path.join(root, out),
               "--workers", str(a.workers)] + ([] if a.no_cache else ["--cache"])
        with open(os.path.join(od, n + ".log"), "w") as fh:
            rc = subprocess.run(cmd, stdout=fh, stderr=subprocess.STDOUT).returncode
        if rc:
            print(f"compare {n} exit {rc}; see {od}/{n}.log")
            return 1
        shutil.copy(os.path.join(root, out, "_compare_summary.json"), os.path.join(od, n + ".json"))
        with open(os.path.join(od, n + ".json")) as fh:
            summaries[n] = json.load(fh)
        per_set[n] = set_rows(root, n, summaries[n])
        check_against_summary(per_set[n], summaries[n], n)
    run_id = None
    try:
        run_id = record(a.tag, root, per_set, summaries, partial)
        print(f"provenance gate_run {run_id} scope={'partial' if partial else 'full'}")
        with RP._engine().connect() as conn:
            RP.print_run(conn, RP.resolve(conn, run_id), by_set=True)
    except SystemExit as e:
        print(f"provenance NOT recorded ({e}); fix the DB, then re-run the gate (cached designs are reused)")
    print("\n".join(coverage_lines(a.sets, root)))
    sys.path.insert(0, REPO)
    from provenance import corpus as C
    return C.gate_exit_code(run_id, "scripts/machxo2_gate.py")


if __name__ == "__main__":
    sys.exit(main())
