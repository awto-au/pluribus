#!/usr/bin/env python3.15t
"""MachXO2 gate report and run diff, read from the family DB (gate_runs / gate_results / gate_verdicts, #234).

    python3.15t scripts/machxo2_report.py                  # headline of the latest FULL gate run
    python3.15t scripts/machxo2_report.py --run 41 --by-set
    python3.15t scripts/machxo2_report.py --diff batch48-20261216 batch49-20261216   # tags or run ids

Headline = the text CLAUDE.md's "Latest vendor-oracle numbers" bullet is generated from.
Denominator rule (provenance/corpus.py): matched / (matched + missing + extra + wrong + proven-absent);
proven-absent (NOT_IN_BITSTREAM, BIT_IDENTICAL, UNDECIDABLE) stays in the denominator, shown separately;
'unproven faults' = missing + extra + wrong.
Log: tmp/logs/machxo2_report.log
"""
import argparse
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
LOG = os.path.join(REPO, "tmp", "logs", "machxo2_report.log")
FIRST = ("pips", "nets", "reg_clock", "reg_ce", "reg_lsr", "reg_d")
BUCKETS = ("missing", "extra", "wrong", "not_in_bitstream", "bit_identical", "undecidable")


def _out(msg=""):
    print(msg)
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    with open(LOG, "a") as fh:
        fh.write(msg + "\n")


def _engine():
    import dbtools
    os.environ["PLURIBUS_SQLITE_PATH"] = dbtools.family_db("machxo2")
    import db
    return db.engine()


def _runs(conn):
    import schema as S
    from sqlalchemy import select
    return list(conn.execute(select(S.gate_runs).where(S.gate_runs.c.family == "machxo2").order_by(S.gate_runs.c.id.desc())))


def resolve(conn, ref=None):
    """Run row for an id, a params.tag, or (None) the latest full run."""
    for r in _runs(conn):
        p = r.params or {}
        if ref is None and p.get("scope") != "partial":
            return r
        if ref is not None and (str(r.id) == str(ref) or p.get("tag") == ref):
            return r
    raise SystemExit(f"machxo2_report: no gate run for {ref or 'latest full run'}")


def totals(conn, run_id, by_set=False):
    """{category (or (set, category)): {matched, missing, extra, wrong, not_in_bitstream, bit_identical, undecidable}}"""
    import schema as S
    from sqlalchemy import func, select
    g, m = S.gate_results.c, S.corpus_members.c
    cols = ("matched",) + BUCKETS
    q = select(m.name, g.category, *[func.sum(g[c]) for c in cols]).join(
        S.corpus_members, g.member_id == m.id).where(g.run_id == run_id).group_by(m.name, g.category)
    out = {}
    for r in conn.execute(q):
        key = (r[0], r[1]) if by_set else r[1]
        d = out.setdefault(key, dict.fromkeys(cols, 0))
        for c, v in zip(cols, r[2:]):
            d[c] += int(v)
    return out


def total(d):
    return d["matched"] + sum(d[b] for b in BUCKETS)


def cat_text(name, d):
    t = total(d)
    parts = [f"{d[b]:,} {b.replace('_', ' ')}" for b in BUCKETS if d[b]]
    return f"{name} {d['matched']:,} / {t:,}" + (f" ({', '.join(parts)})" if parts else "")


def headline_text(tot):
    names = [c for c in FIRST if c in tot] + sorted(c for c in tot if c not in FIRST)
    return "; ".join(cat_text(n, tot[n]) for n in names)


def print_run(conn, run, by_set=False):
    p = run.params or {}
    _out(f"== machxo2 gate run {run.id} tag={p.get('tag')} scope={p.get('scope', 'full')} commit={run.commit[:9]} {run.ts}")
    if by_set:
        sets = totals(conn, run.id, by_set=True)
        for s in sorted({k[0] for k in sets}):
            _out(f"  {s:11s} " + "  ".join(cat_text(c, sets[(s, c)]) for (n, c) in sorted(sets, key=lambda k: (k[1] not in FIRST, k[1]))
                                           if n == s))
    tot = totals(conn, run.id)
    _out("HEADLINE " + headline_text(tot))
    unproven = {c: d["missing"] + d["extra"] + d["wrong"] for c, d in tot.items()}
    _out("UNPROVEN FAULTS (missing + extra + wrong) " + "  ".join(f"{c} {n:,}" for c, n in sorted(unproven.items()) if n)
         + ("" if any(unproven.values()) else "none"))
    return tot


def diff(conn, a, b):
    """gate_verdicts over two runs, one SQL: every (member, design, section, field, verdict) whose count differs."""
    from sqlalchemy import text
    ra, rb = resolve(conn, a), resolve(conn, b)
    _out(f"== diff run {ra.id} ({(ra.params or {}).get('tag')}) -> run {rb.id} ({(rb.params or {}).get('tag')})")
    ta, tb = totals(conn, ra.id), totals(conn, rb.id)
    for c in sorted(set(ta) | set(tb)):
        da, db_ = ta.get(c), tb.get(c)
        if da != db_:
            _out(f"  category {c}: {cat_text(c, da) if da else 'absent'} -> {cat_text(c, db_) if db_ else 'absent'}")
    rows = conn.execute(text(
        "SELECT * FROM (SELECT m.name AS member, v.design, v.section, v.field, v.verdict, "
        "SUM(CASE WHEN v.run_id = :a THEN v.count ELSE 0 END) AS ca, "
        "SUM(CASE WHEN v.run_id = :b THEN v.count ELSE 0 END) AS cb "
        "FROM gate_verdicts v JOIN corpus_members m ON m.id = v.member_id "
        "WHERE v.run_id IN (:a, :b) GROUP BY m.name, v.design, v.section, v.field, v.verdict) x "
        "WHERE ca <> cb ORDER BY member, design, section, field, verdict"), {"a": ra.id, "b": rb.id}).fetchall()
    for r in rows[:500]:
        _out(f"  {r.member:11s} {r.design} {r.section}.{r.field}:{r.verdict}  {r.ca} -> {r.cb}")
    _out(f"  {len(rows)} per-design verdict rows differ" + (" (first 500 shown)" if len(rows) > 500 else ""))
    return len(rows)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", help="gate_runs id or params.tag (default: latest full run)")
    ap.add_argument("--by-set", action="store_true")
    ap.add_argument("--diff", nargs=2, metavar=("A", "B"))
    a = ap.parse_args()
    with _engine().connect() as conn:
        if a.diff:
            diff(conn, *a.diff)
        else:
            print_run(conn, resolve(conn, a.run), a.by_set)
    return 0


if __name__ == "__main__":
    sys.exit(main())
