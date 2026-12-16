#!/usr/bin/env python3.15t
"""One front door for the per-family tooling (#235); `./dev.py <group> ...` forwards here.

    specimen list|seed|add|gen SET|build SET     specimen_sets registry (family DB), generators, Diamond builds
    db init|register-corpus                       schema.init on the family DB / corpus_builds registration
    proof list|rebuild|export                     proof-kind registry (machxo2)
    gate [gate args]                              family gate (machxo2: scripts/machxo2_gate.py)
    report [report args]                          gate_runs report / diff (machxo2)
    export                                        TSV text copy of the family DB (provenance-export/)

Options before the group: --family F (default machxo2). Everything after the sub-command goes to the target script.
Log: tmp/logs/pluribus_cli.log
"""
import argparse
import json
import os
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.join(REPO, "scripts"))
import dbtools  # noqa: E402

PY = "python3.15t"
LOG = os.path.join(REPO, "tmp", "logs", "pluribus_cli.log")
# family -> script per group; a missing entry means that family has no such tool yet
TOOLS = {
    "machxo2": {"gate": "machxo2_gate.py", "report": "machxo2_report.py", "proof": "machxo2_proofs.py",
                "build": "machxo2_construct_build.py"},
}


def log(msg):
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    with open(LOG, "a") as fh:
        fh.write(msg + "\n")
    print(msg, flush=True)


def run(argv):
    log("run: " + " ".join(argv))
    rc = subprocess.call(argv, cwd=REPO)
    log(f"rc={rc}")
    return rc


def tool(family, group):
    t = TOOLS.get(family, {}).get(group)
    if not t:
        sys.exit(f"family {family!r} has no {group!r} tool (scripts/pluribus_cli.py TOOLS)")
    return os.path.join(REPO, "scripts", t)


def _conn_ctx(family):
    os.environ["PLURIBUS_SQLITE_PATH"] = dbtools.family_db(family)
    import db
    import schema
    schema.init()
    return db.engine()


def cmd_specimen(a, rest):
    op = rest[0] if rest else "list"
    rest = rest[1:]
    from provenance import evidence_io as E
    from provenance import specimen_sets as SP
    eng = _conn_ctx(a.family)
    with eng.begin() as conn:
        if op == "seed":
            from provenance import evidence_io as E2
            E2.ensure_family(conn, a.family)
            log(f"seeded {SP.seed(conn, E.git_head(REPO), a.family)} new set(s)")
            return 0
        rows = SP.rows(conn, a.family)
    if op == "list":
        for r in rows:
            log(f"{r['name']:12s} {r['kind']:9s} gate={'#%-2s' % r['gate_order'] if r['gate_member'] else ' - '} "
                f"{(r['generator'] or '-'):42s} {r['corpus_dir']}")
        return 0
    if op == "add":
        ap = argparse.ArgumentParser(prog="specimen add")
        ap.add_argument("name")
        ap.add_argument("--kind", default="specimen", choices=("specimen", "fuzz", "twin"))
        ap.add_argument("--generator", help="<module>:<function> under scripts/")
        ap.add_argument("--params", help="JSON")
        ap.add_argument("--corpus-dir")
        ap.add_argument("--targets-dir")
        ap.add_argument("--gate", action="store_true", help="make it a gate member (appended to the gate order)")
        ap.add_argument("--issue")
        x = ap.parse_args(rest)
        import schema as S
        from sqlalchemy import insert
        cd = x.corpus_dir or f"corpus/{a.family}/{x.name}"
        order = max([r["gate_order"] for r in rows if r["gate_member"]] or [-1]) + 1 if x.gate else None
        with eng.begin() as conn:
            conn.execute(insert(S.specimen_sets).values(
                family=a.family, name=x.name, kind=x.kind, device=rows[0]["device"] if rows else None, generator=x.generator,
                params=json.loads(x.params) if x.params else None, targets_dir=x.targets_dir or cd, corpus_dir=cd,
                gate_member=x.gate, gate_order=order, issue=x.issue, commit=E.git_head(REPO)))
        log(f"added {x.name}")
        return 0
    if op in ("gen", "build"):
        if not rest:
            sys.exit(f"specimen {op} SET [extra args]")
        by = {r["name"]: r for r in rows}
        if rest[0] not in by:
            sys.exit(f"unknown set {rest[0]!r}; known: {' '.join(by)}")
        r, extra = by[rest[0]], rest[1:]
        if op == "build":
            if r["kind"] != "specimen":
                sys.exit(f"{r['name']}: kind {r['kind']} is built by its own script ({r['generator']})")
            d = os.path.join(dbtools.MAIN, r["corpus_dir"])   # Diamond outputs live in the main checkout only
            return run([PY, tool(a.family, "build"), "--dir", d] + extra)
        if not r["generator"]:
            sys.exit(f"{r['name']}: no generator (design sources are not generated)")
        p = r["params"] or {}
        rc = 0
        for gen in [r["generator"]] + ([p["also"]] if p.get("also") else []):
            mod, _, fn = gen.partition(":")
            argv = [PY, os.path.join(REPO, "scripts", mod + ".py")] + p.get("args", [])
            if r["kind"] == "specimen" and p.get("out_flag", True):
                argv += ["--out", os.path.join(REPO, r["corpus_dir"])]
            rc = run(argv + extra) or rc
        return rc
    sys.exit("specimen list|seed|add|gen SET|build SET")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--family", default="machxo2")
    ap.add_argument("group", choices=("specimen", "db", "proof", "gate", "report", "export"))
    a, rest = ap.parse_known_args()
    if a.group == "specimen":
        return cmd_specimen(a, rest)
    if a.group == "db":
        op = rest[0] if rest else ""
        if op == "init":
            _conn_ctx(a.family)
            log(f"schema.init ok on {dbtools.family_db(a.family)}")
            return 0
        if op == "register-corpus":
            return run([PY, os.path.join(REPO, "scripts", "corpus_register.py"), "--family", a.family] + rest[1:])
        sys.exit("db init|register-corpus")
    if a.group == "export":
        return run([PY, os.path.join(REPO, "scripts", "provenance_export.py"), "--family", a.family] + rest)
    return run([PY, tool(a.family, a.group)] + rest)


if __name__ == "__main__":
    sys.exit(main())
