#!/usr/bin/env python3.15t
"""MachXO2 template matcher (#203): self-check against the library's own specimens, and coverage of a lifted DB.

  selfcheck   every FF of every tlib specimen vs the library (confusion table + mutation control)
  db          LUT/FF coverage of a lifted label (luts/ffs tables), by template
Usage: python3.15t scripts/machxo2_template_match.py selfcheck [--match S ...]
       PLURIBUS_SQLITE_PATH=databases/v07_tmpl.db python3.15t scripts/machxo2_template_match.py db --label V07
Out: tmp/logs/machxo2_template_{selfcheck,coverage_<label>}.json; log tmp/logs/machxo2_template_match.log
Headline per FF: matched / (matched + missing + extra + wrong); wide (>8 leaf) cones are missing.
"""
import argparse
import collections
import json
import logging
import os
import sys

SCRIPTS = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(SCRIPTS)
sys.path.insert(0, REPO)
sys.path.insert(0, SCRIPTS)
from lifters import machxo2_template as T  # noqa: E402

LIB = os.path.join(REPO, "reference", "machxo2_template_library.json")
OUT = os.path.join(REPO, "tmp", "logs")
log = logging.getLogger("machxo2_template_match")
MAX_MUTANTS_PER_SPECIMEN = 6      # one INIT-bit flip per cone LUT, capped (cost, not coverage)


def mutate_graph(g, z, row):
    """Copy of g with INIT bit `row` of the LUT driving net z flipped."""
    h = T.LutGraph([], [], classify=g.classify)
    h.node = dict(g.node)
    name, pins, tt = g.node[z]
    h.node[z] = (name, pins, tt ^ (1 << row))
    h.ff = g.ff
    return h


def selfcheck(match=None):
    import machxo2_template_lib as TL
    return selfcheck_graphs(TL.specimen_graphs(match), T.Library.load(LIB), write=True)


def selfcheck_graphs(specs, lib, write=False):
    """specs {name: (kind, LutGraph)}; every FF of every specimen vs lib."""
    tally = collections.Counter()
    per_spec, cross = {}, collections.Counter()
    mut = collections.Counter()
    for name, (kind, g) in specs.items():
        raw, skip = T.strip_specimen(g, name, kind)
        own = {r["ff"]: r for r in raw}
        res = {r["ff"]: r for r in T.scan(g, lib, workers=4)}
        c = collections.Counter()
        for ff, r in res.items():
            if ff in own:
                if r["status"] == "matched" and r["verified"] and name in r["sources"]:
                    c["matched"] += 1
                elif r["status"] == "matched":
                    c["wrong"] += 1
                    cross[(name, tuple(r["sources"][:3]))] += 1
                else:
                    c["missing_" + r["status"]] += 1
            else:
                why = skip["detail"].get(ff, "?")
                if why == "trivial":
                    c["trivial"] += 1          # <2 leaves: wire / inverter, no function to recognise
                elif r["status"] == "matched":
                    c["extra"] += 1
                    cross[(name + ":" + why, tuple(r["sources"][:3]))] += 1
                else:
                    c["missing_" + why] += 1
            if r["status"] == "matched" and ff in own and r["sources"] != [name] and r["verified"]:
                c["shared_template"] += 1      # function also built by another specimen: legitimate
        # mutation control: flip one INIT bit in LUTs of an own-template cone, expect the match to vanish
        n = 0
        for ff, rr in own.items():
            if n >= MAX_MUTANTS_PER_SPECIMEN:
                break
            F = next(F for F in g.ff.values() if F["name"] == ff)
            luts, _ = g.cone_nodes(F["d"], rr["hops"])
            zs = [z for z, v in g.node.items() if v[0] in luts]
            for z in zs[:1]:
                for row in range(1 << len(g.node[z][1])):
                    h = mutate_graph(g, z, row)
                    leaves = sorted(h.support(F["d"], rr["hops"]))
                    tt = h.cone_tt(F["d"], leaves, rr["hops"])
                    tt, _ = T.reduce_tt(tt, len(leaves))
                    if tt == rr["tt"]:
                        continue            # same function (don't-care row): not a mutant
                    m = T.match_ff(h, lib, F["q"])
                    n += 1
                    mut["mutants"] += 1
                    if m["status"] == "matched" and name in m["sources"] and m["n_leaves"] == rr["n_leaves"]:
                        mut["false_match_own"] += 1
                    elif m["status"] == "matched":
                        mut["matches_other_template"] += 1
                    break
        per_spec[name] = dict(c)
        tally.update(c)
    miss = sum(v for k, v in tally.items() if k.startswith("missing_"))
    den = tally["matched"] + miss + tally["extra"] + tally["wrong"] + mut["false_match_own"]
    out = dict(tally=dict(tally), missing_total=miss, mutation=dict(mut),
               headline=f"{tally['matched']} / ({tally['matched']} + {miss} + {tally['extra']} + "
                        f"{tally['wrong'] + mut['false_match_own']}) = {100 * tally['matched'] / max(den, 1):.1f}%",
               per_specimen=per_spec, cross={f"{a}->{b}": v for (a, b), v in cross.items()})
    if write:
        os.makedirs(OUT, exist_ok=True)
        json.dump(out, open(os.path.join(OUT, "machxo2_template_selfcheck.json"), "w"), indent=1)
    log.info("SELFCHECK %s", json.dumps({k: v for k, v in out.items() if k not in ("per_specimen", "cross")}))
    return out


def db_graph(label):
    from sqlalchemy import text
    import db
    with db.engine().connect() as c:
        bs = c.execute(text("select id from bitstreams where label=:l"), {"l": label}).scalar()
        if bs is None:
            db.die(f"label {label} not in DB")
        luts = [dict(name=r[0], init=r[1], a=r[2], b=r[3], c=r[4], d=r[5], z=r[6]) for r in c.execute(
            text("select cell,init,a,b,c,d,z from luts where bitstream=:b"), {"b": bs})]
        ffs = [dict(name=r[0], d=r[1], q=r[2]) for r in c.execute(
            text("select cell,d,q from ffs where bitstream=:b"), {"b": bs})]
        pads = {r[0] for r in c.execute(text("select net_in from pad_map where bitstream=:b and net_in is not null"), {"b": bs})}
        hard = {r[0] for r in c.execute(text(
            "select net from hard_cell_ports where bitstream=:b and net is not null"), {"b": bs})}
        hard |= {r[0] for r in c.execute(text("select net from ebr_pins where bitstream=:b and net is not null"), {"b": bs})}
    return T.LutGraph(luts, ffs, classify=lambda n: "pad" if n in pads else "hard" if n in hard else "undriven")


def coverage_report(label, workers):
    lib = T.Library.load(LIB)
    g = db_graph(label)
    res = T.scan(g, lib, workers=workers)
    st = collections.Counter(r["status"] for r in res)
    cl, cf, by = T.coverage(res)
    pseudo = lambda n: n.startswith(("ccu2_", "ofx", "dpram"))     # noqa: E731
    n_luts = len(g.node)
    tinfo = {t["canon_hex"] + f"/{t['n_leaves']}": t for t in lib.templates}
    rows = []
    for tkey, v in by.items():
        t = next(t for t in lib.templates if t["canon_hex"] == tkey and (t["n_leaves"], t["hops"]) in
                 {(r["n_leaves"], r["hops"]) for r in res if r.get("template") == tkey})
        rows.append(dict(template=tkey, n_leaves=t["n_leaves"], hops=t["hops"], luts=v["luts"], ffs=v["ffs"],
                         sources=sorted({s["source"] for s in t["sources"]})[:6], kinds=sorted({s["kind"] for s in t["sources"]})))
    rows.sort(key=lambda r: -r["luts"])
    by_kind = collections.Counter()
    for r in rows:
        by_kind[r["kinds"][0] if len(r["kinds"]) == 1 else "+".join(r["kinds"])] += r["luts"]
    out = dict(label=label, n_luts=n_luts, n_luts_real=sum(1 for v in g.node.values() if not pseudo(v[0])),
               n_ffs=len(g.ff), ff_status=dict(st), luts_covered=len(cl),
               luts_covered_real=sum(1 for n in cl if not pseudo(n)), ffs_covered=len(cf),
               unverified=sum(1 for r in res if r["status"] == "matched" and not r["verified"]),
               luts_by_kind=dict(by_kind), by_template=rows[:60], n_templates_used=len(rows))
    os.makedirs(OUT, exist_ok=True)
    json.dump(out, open(os.path.join(OUT, f"machxo2_template_coverage_{label}.json"), "w"), indent=1)
    log.info("COVERAGE %s", json.dumps({k: v for k, v in out.items() if k != "by_template"}))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["selfcheck", "db"])
    ap.add_argument("--match", nargs="*")
    ap.add_argument("--label", default="V07")
    ap.add_argument("--workers", type=int, default=8)
    a = ap.parse_args()
    os.makedirs(OUT, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                        handlers=[logging.StreamHandler(),
                                  logging.FileHandler(os.path.join(OUT, "machxo2_template_match.log"))])
    if not os.path.exists(LIB):
        raise SystemExit(f"library missing: {LIB} (run machxo2_template_lib.py strip)")
    print(json.dumps(selfcheck(a.match) if a.mode == "selfcheck" else coverage_report(a.label, a.workers), indent=1)[:6000])


if __name__ == "__main__":
    main()
