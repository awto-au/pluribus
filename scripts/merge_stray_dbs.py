#!/usr/bin/env python3.15t
"""Reconcile the two stray cycloneiv DBs into databases/cycloneiv/gx150.db (#231).

  python3.15t scripts/merge_stray_dbs.py            # dry run: report every disagreement
  python3.15t scripts/merge_stray_dbs.py --apply    # backup gx150.db, merge, verify

Strays (main checkout): scripts/pluribus.db (corpus_members, done_criteria) and ./pluribus.db (corpus_builds).
Rules (nothing is picked silently; every disagreement is logged):
- corpus_members: gx150 wins where it is later. A stray `required=1` member that gx150 marks
  `deleted-design`/required=0 is accepted only if its source_ref dir is gone from disk (the evidence
  cycloneiv_retire_deleted_designs.py used). A required member with its dir still present = UNRESOLVED: exit 2, no write.
- corpus_builds: same design -> gx150 row kept when its built_at is newer; an older/equal gx150 row, or any
  other field disagreement beyond built_at/status/toolchain, is UNRESOLVED. Designs only in the stray are inserted.
- done_criteria / families: compared, never overwritten.
Backup: databases/cycloneiv/backup/gx150-<ts>-pre-merge-strays.db. Strays are NOT moved here (wastebasket step is manual after verify).
Log: tmp/logs/merge_stray_dbs.log
"""
import argparse
import datetime
import logging
import os
import sqlite3
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
import dbtools  # noqa: E402

log = logging.getLogger("merge_stray_dbs")
MEM_COLS = "family,name,kind,device,build_id,source_ref,sha256,gate_script,required,expected,added_commit"
BLD_COLS = "design,family,device,top,toolchain,src_sha256,qsf,purpose,exercises,built_at,out_dir,lift_label,status"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--target", default=dbtools.family_db("cycloneiv"))
    ap.add_argument("--stray-members", default=os.path.join(dbtools.MAIN, "scripts", "pluribus.db"))
    ap.add_argument("--stray-builds", default=os.path.join(dbtools.MAIN, "pluribus.db"))
    a = ap.parse_args()
    os.makedirs(os.path.join(REPO, "tmp", "logs"), exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(message)s", handlers=[
        logging.StreamHandler(), logging.FileHandler(os.path.join(REPO, "tmp", "logs", "merge_stray_dbs.log"))])
    log.info("=== %s apply=%s target=%s", datetime.datetime.now().astimezone().isoformat(timespec="seconds"), a.apply, a.target)

    g = sqlite3.connect(a.target)
    sm = dbtools.open_ro(a.stray_members)
    sb = dbtools.open_ro(a.stray_builds)
    unresolved = []

    # ---- corpus_members --------------------------------------------------------------------
    G = {r[1]: r for r in g.execute(f"SELECT id,name,{MEM_COLS} FROM corpus_members")}
    cols = ["id", "name"] + MEM_COLS.split(",")
    S = {r[1]: r for r in sm.execute(f"SELECT id,name,{MEM_COLS} FROM corpus_members")}
    only_s = [n for n in S if n not in G]
    log.info("corpus_members: stray %d, gx150 %d, stray-only %d", len(S), len(G), len(only_s))
    for n in only_s:
        unresolved.append(f"member {n} only in stray (would need insert; not auto-merged)")
    diffs = {}
    for n, s in S.items():
        if n in G:
            for i, c in enumerate(cols):
                if c not in ("id", "added_commit") and s[i] != G[n][i]:
                    diffs.setdefault(c, []).append(n)
    for c, ns in diffs.items():
        log.info("  field %-10s differs on %d members", c, len(ns))
    req_s = {n for n, s in S.items() if s[cols.index("required")]}
    req_g = {n for n, r in G.items() if r[cols.index("required")]}
    log.info("required: stray %d, gx150 %d; stray-only-required %s; gx-only-required %s",
             len(req_s), len(req_g), sorted(req_s - req_g), sorted(req_g - req_s))
    for n in sorted(req_s - req_g):
        g_row = G.get(n)
        sref = S[n][cols.index("source_ref")]
        on_disk = os.path.isdir(os.path.join(dbtools.MAIN, sref)) if sref else None
        kind = g_row[cols.index("kind")] if g_row else None
        ok = g_row is not None and kind == "deleted-design" and on_disk is False
        log.info("  %s: gx150 kind=%s required=%s; source_ref %s on disk=%s -> %s", n, kind,
                 g_row[cols.index("required")] if g_row else None, sref, on_disk,
                 "gx150 stands (retired design, dir gone)" if ok else "UNRESOLVED")
        if not ok:
            unresolved.append(f"required member {n}: stray=1, gx150 kind={kind}, dir on disk={on_disk}")
    for n in sorted(req_g - req_s):
        unresolved.append(f"member {n} required in gx150 but not in stray")

    # ---- done_criteria / families (compare only) --------------------------------------------
    for t, c in (("done_criteria", "family,criterion,state,met_run,met_commit"),
                 ("families", "id,vendor,name,lut_inputs,bit_model,device_db")):
        gs = g.execute(f"SELECT {c} FROM {t}").fetchall()
        for src, name in ((sm, "scripts/pluribus.db"), (sb, "pluribus.db")):
            ss = src.execute(f"SELECT {c} FROM {t}").fetchall()
            log.info("%s vs %s: %s", t, name, "identical" if gs == ss else f"DIFFER gx={gs} stray={ss}")
    n_req = len(req_g)
    crit = g.execute("SELECT criterion FROM done_criteria WHERE family='cycloneiv'").fetchone()
    if crit and f'"required_members": {n_req}' not in crit[0]:
        log.info("NOTE gx150 done_criteria text says %s but %d members are required (stale text, not rewritten here)", crit[0], n_req)

    # ---- corpus_builds ----------------------------------------------------------------------
    bc = BLD_COLS.split(",")
    GB = {r[0]: r for r in g.execute(f"SELECT {BLD_COLS} FROM corpus_builds")}
    SB = {r[0]: r for r in sb.execute(f"SELECT {BLD_COLS} FROM corpus_builds")}
    overlap = sorted(set(GB) & set(SB))
    new = sorted(set(SB) - set(GB))
    log.info("corpus_builds: stray %d, gx150 %d, overlap %d, stray-only %d, gx150-only %d",
             len(SB), len(GB), len(overlap), len(new), len(set(GB) - set(SB)))
    fdiff = {}
    for n in overlap:
        for i, c in enumerate(bc):
            if GB[n][i] != SB[n][i]:
                fdiff.setdefault(c, []).append(n)
    for c, ns in fdiff.items():
        log.info("  field %-10s differs on %d overlapping designs", c, len(ns))
    for c in fdiff:
        if c not in ("built_at", "status", "toolchain"):
            unresolved.append(f"corpus_builds field {c} differs on {len(fdiff[c])} designs: {fdiff[c][:5]}")
    older = [n for n in overlap if (GB[n][bc.index("built_at")] or "") <= (SB[n][bc.index("built_at")] or "")]
    log.info("  overlap where gx150 built_at is NOT newer than stray: %d", len(older))
    for n in older:
        unresolved.append(f"build {n}: gx150 built_at {GB[n][9]} not newer than stray {SB[n][9]}")
    # status moves in the overlap, for the record
    trans = {}
    for n in overlap:
        k = (SB[n][bc.index("status")], GB[n][bc.index("status")])
        trans[k] = trans.get(k, 0) + 1
    log.info("  overlap status (stray -> gx150): %s", trans)
    st = {}
    for n in new:
        k = SB[n][bc.index("status")]
        st[k] = st.get(k, 0) + 1
    log.info("  stray-only status: %s", st)

    if unresolved:
        log.error("UNRESOLVED (%d), no write:", len(unresolved))
        for u in unresolved:
            log.error("  %s", u)
        return 2
    log.info("no unresolved disagreements")
    if not a.apply:
        log.info("dry run: would insert %d stray-only corpus_builds, 0 members; gx150 required stays %d", len(new), n_req)
        return 0

    bdir = os.path.join(os.path.dirname(a.target), "backup")
    os.makedirs(bdir, exist_ok=True)
    bak = os.path.join(bdir, f"gx150-{datetime.datetime.now():%Y%m%d-%H%M%S}-pre-merge-strays.db")
    dst = sqlite3.connect(bak)
    g.backup(dst)
    dst.close()
    log.info("backup %s (%d bytes)", bak, os.path.getsize(bak))
    q = ",".join("?" * len(bc))
    with g:
        g.executemany(f"INSERT INTO corpus_builds ({BLD_COLS}) VALUES ({q})", [SB[n] for n in new])
    # verify
    after = g.execute("SELECT COUNT(*) FROM corpus_builds").fetchone()[0]
    req_after = g.execute("SELECT COUNT(*) FROM corpus_members WHERE required=1").fetchone()[0]
    ok = after == len(GB) + len(new) and req_after == n_req
    ver = {n: g.execute(f"SELECT {BLD_COLS} FROM corpus_builds WHERE design=?", (n,)).fetchone() for n in new}
    ok = ok and all(ver[n] == SB[n] for n in new)
    ok = ok and g.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    log.info("verify: corpus_builds %d (expect %d), required members %d (expect %d), rows identical, integrity -> %s",
             after, len(GB) + len(new), req_after, n_req, "OK" if ok else "FAIL")
    return 0 if ok else 3


if __name__ == "__main__":
    sys.exit(main())
