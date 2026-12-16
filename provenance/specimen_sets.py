"""specimen_sets registry (#235): one row per specimen / twin / fuzz set; the gate's set list is read from it.

  seed(conn, commit)        insert any SEED row not yet present (never overwrites an edited row)
  rows(conn, family, gate_only=False)   [dict] ordered gate members first (gate_order), then the rest
  gate_dirs(conn, family)   {name: (targets_dir, corpus_dir)} of the gate members, in gate order

SEED is the one-time import of the pre-#235 code constants (machxo2_gate.DIRS, corpus_register extras); after seeding
the DB table is the only copy. Add a set with `./dev.py specimen add`, not by editing SEED.
"""
from sqlalchemy import insert, select

import db
import schema as S

M = "corpus/machxo2/"


def _g(name, gen=None, params=None, out_flag=True, issue=None, order=None, targets=None, corpus=None, kind="specimen"):
    p = dict(params or {})
    if gen and not out_flag:
        p["out_flag"] = False
    return dict(name=name, kind=kind, generator=gen, params=p or None, targets_dir=targets or M + name,
                corpus_dir=corpus or M + name, gate_member=order is not None, gate_order=order, issue=issue)


_C = "machxo2_coverage_specimens:main"
SEED = [
    _g("old", None, order=0, targets="diamond-fuzz/targets", corpus=M + "diamond-fuzz", kind="fuzz"),
    _g("constructs", "machxo2_construct_gen:main", out_flag=False, order=1),
    _g("coverage", "machxo2_coverage_gen:main", out_flag=False, order=2),
    _g("globals", "machxo2_globals_gen:main", out_flag=False, order=3),
    _g("coverage2", _C, {"args": ["--profile", "coverage2"]}, order=4),
    _g("coverage3", _C, {"args": ["--profile", "turn"]}, order=5),
    _g("globals2", "machxo2_globals2_gen:main", out_flag=False, order=6),
    _g("coverage4", "machxo2_iolpin_specimens:main", issue="#205", order=7),
    _g("coverage5", "machxo2_pio_pair_specimens:main", issue="#204", order=8),
    _g("coverage6", "machxo2_coverage6_specimens:main", issue="#204", order=9),
    _g("coverage7", "machxo2_pio_clamp_specimens:main", order=10),
    _g("coverage8", "machxo2_coverage8_specimens:main", order=11),
    _g("bankvccio", "machxo2_bank_vccio_specimens:main", order=12),
    _g("coverage9", "machxo2_coverage9_specimens:main", order=13),
    _g("coverage10", "machxo2_coverage10_specimens:main", order=14),
    _g("coverage11", "machxo2_coverage11_specimens:main", order=15),
    _g("wre1", "machxo2_wre_specimens:main", issue="#227", order=16),
    _g("efbpad1", "machxo2_efbpad_specimens:main", issue="#228", order=17),
    _g("delaye1", "machxo2_delaye1_specimens:main", issue="#244", order=18),
    # not gate members: proof builds (registered in corpus_builds) and twins
    _g("eclkiso", "machxo2_eclkiso_specimens:main", out_flag=False, issue="#216"),
    _g("eclkiso2", "machxo2_eclkiso2_specimens:main", out_flag=False, issue="#216"),
    _g("eclkiso3", "machxo2_eclkiso3_specimens:main", out_flag=False, issue="#216"),
    _g("iologic", "machxo2_iologic_specimens:main"),
    _g("twins/cell", "machxo2_cell_twins:main", kind="twin", issue="#232"),
    _g("twins/tie", "machxo2_tie_twins:main", kind="twin", issue="#232"),
    _g("twins/efb", "efb_oracle:main", kind="twin", issue="#232"),
    _g("twins/pio", None, kind="twin"),
    _g("twins/jtag", None, kind="twin"),
]


def seed(conn, commit, family="machxo2", device="LCMXO2-1200"):
    have = {r[0] for r in conn.execute(select(S.specimen_sets.c.name).where(S.specimen_sets.c.family == family))}
    new = [dict(r, family=family, device=device, commit=commit) for r in SEED if r["name"] not in have]
    if new:
        conn.execute(insert(S.specimen_sets), new)
    return len(new)


def rows(conn, family="machxo2", gate_only=False):
    t = S.specimen_sets
    q = select(t).where(t.c.family == family).order_by(t.c.gate_member.desc(), t.c.gate_order, t.c.name)
    if gate_only:
        q = q.where(t.c.gate_member == True)  # noqa: E712
    return [dict(r._mapping) for r in conn.execute(q)]


def gate_dirs(conn, family="machxo2"):
    got = {r["name"]: (r["targets_dir"], r["corpus_dir"]) for r in rows(conn, family, gate_only=True)}
    if not got:
        db.die(f"specimen_sets has no gate members for {family}: run `./dev.py specimen seed`")
    return got


def load_gate_dirs(family="machxo2"):
    """Read-only gate set list from the family DB (dies when the table is empty or absent)."""
    import dbtools
    con = dbtools.open_ro(dbtools.family_db(family))
    try:
        cur = con.execute("select name, targets_dir, corpus_dir from specimen_sets where family=? and gate_member "
                          "order by gate_order", (family,))
        got = {n: (t, c) for n, t, c in cur}
    except Exception as e:      # no such table
        db.die(f"specimen_sets unreadable ({e}): run `./dev.py specimen seed`")
    finally:
        con.close()
    if not got:
        db.die(f"specimen_sets has no gate members for {family}: run `./dev.py specimen seed`")
    return got


def load_rows(family="machxo2"):
    """Every set of a family, read-only from the family DB: [dict]."""
    import dbtools
    con = dbtools.open_ro(dbtools.family_db(family))
    con.row_factory = __import__("sqlite3").Row
    try:
        got = [dict(r) for r in con.execute("select * from specimen_sets where family=? order by gate_member desc, gate_order, name", (family,))]
    except Exception as e:
        db.die(f"specimen_sets unreadable ({e}): run `./dev.py specimen seed`")
    finally:
        con.close()
    if not got:
        db.die(f"specimen_sets empty for {family}: run `./dev.py specimen seed`")
    return got
