#!/usr/bin/env python3.15t
"""Corpus-sample evidence for the scorer rules (provenance/proof_kinds.RULES): which corpus designs each rule fired on (#233).

    python3.15t scripts/machxo2_rule_samples.py [--data-repo DIR] [--record]

Scans <data-repo>/corpus/machxo2/<set>/*/compare.json (the last gate's per-design results; `old` = diamond-fuzz).
Per rule: designs where its verdict was emitted, and how many same-field records took another verdict.
--record upserts evidence(kind='corpus-sample'), then re-derives the oracle-verdict claims. Log: tmp/logs/machxo2_rule_samples.log
"""
import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO))
import machxo2_twin_common as TC  # noqa: E402
from provenance import proof_kinds as PK  # noqa: E402

LOG = REPO / "tmp/logs/machxo2_rule_samples.log"
# rule -> (field, predicate on a field record); the record shapes are those machxo2_oracle_fields emits
MATCHERS = {
    "pio-drive-fixed": ("PIO.DRIVE", lambda r: r["verdict"] == "MATCH" and r["pluribus"] == "(fixed by IO_TYPE)"),
    "pio-drive-input-no-oe": ("PIO.DRIVE", lambda r: r["verdict"] == "NOT_IN_BITSTREAM" and str(r["pluribus"]).startswith("INPUT_")),
    "pio-drive-od16": ("PIO.DRIVE", lambda r: r["verdict"] == "NOT_IN_BITSTREAM" and r["pluribus"] == "(encoded as OPENDRAIN ON)"),
    "pio-opendrain-off": ("PIO.OPENDRAIN", lambda r: r["verdict"] == "MATCH" and r["pluribus"] == "(no ON option decoded)"),
    "pio-clamp-output-only": ("PIO.CLAMP", lambda r: r["verdict"] == "NOT_IN_BITSTREAM"),
    "pio-iotype-failsafe": ("PIO.IO_TYPE", lambda r: r["verdict"] == "NOT_IN_BITSTREAM"),
    "pio-dir-failsafe": ("PIO.dir", lambda r: r["verdict"] == "MATCH" and r["pluribus"] == "FAILSAFE_RCV"),
    "pio-dir-persistent": ("PIO.dir", lambda r: r["verdict"] == "NOT_IN_BITSTREAM"),
    "pio-odmux-persistent": ("PIO.ODMUX", lambda r: r["verdict"] == "NOT_IN_BITSTREAM"),
    "hip-jtag-tie-unrouted": ("HIP.JTAG.tie", lambda r: r["verdict"] == "MATCH"),
    "clkprim-tsall-tied0": ("HIP.TSALL.present", lambda r: r["verdict"] == "UNDECIDABLE"),
    "clkprim-dcc-ce1": ("HIP.DCC.present", lambda r: r["verdict"] == "UNDECIDABLE"),
    "clkprim-eclksync-bridge-stop0": ("HIP.ECLKSYNC.present",
                                      lambda r: r["verdict"] == "UNDECIDABLE" and str(r["pluribus"]).startswith("ECLKSYNCA fed by ECLKBRIDGECS")),
}


def log(m):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a") as f:
        f.write(m + "\n")
    print(m, flush=True)


def scan(root):
    hit = defaultdict(list)         # rule -> [set/design]
    other = Counter()               # rule -> same-field records that took another verdict
    for cj in sorted((root / "corpus/machxo2").glob("*/*/compare.json")):
        st, design = cj.parent.parent.name, cj.parent.name
        for s in json.loads(cj.read_text())["sites"]:
            for r in s["fields"]:
                for rule, (fld, pred) in MATCHERS.items():
                    if r["field"] == fld:
                        if pred(r):
                            if not hit[rule] or hit[rule][-1] != f"{st}/{design}":
                                hit[rule].append(f"{st}/{design}")
                        else:
                            other[rule] += 1
    return hit, other


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data-repo", default=str(TC.MAIN))
    ap.add_argument("--record", action="store_true")
    a = ap.parse_args()
    assert set(MATCHERS) == set(PK.RULES), "MATCHERS and proof_kinds.RULES must list the same rules"
    hit, other = scan(Path(a.data_repo))
    for rule in PK.RULES:
        sets = Counter(d.split("/", 1)[0] for d in hit[rule])
        log(f"{rule}: {len(hit[rule])} designs {dict(sets)}; same-field records with another verdict: {other[rule]}")
    if not a.record:
        return
    import db
    import schema as S
    from sqlalchemy import select
    from provenance import evidence_io as E
    with TC.engine_conn() as conn:
        for rule in PK.RULES:
            if not hit[rule]:
                log(f"{rule}: no hits, no evidence (becomes an unknown)")
                continue
            sets = Counter(d.split("/", 1)[0] for d in hit[rule])
            first = conn.execute(select(S.corpus_builds.c.id).where(S.corpus_builds.c.design == hit[rule][0])).scalar()
            result = {"rule": rule, "field": PK.RULES[rule][0], "n_designs": len(hit[rule]), "by_set": dict(sets),
                      "n_same_field_other_verdict": other[rule], "designs": hit[rule][:60]}
            where = (S.evidence.c.family == TC.FAMILY, S.evidence.c.device == TC.DEVICE, S.evidence.c.kind == "corpus-sample",
                     S.evidence.c.name == rule, S.evidence.c.source_ref == "corpus/machxo2/*/*/compare.json")
            vals = dict(generator="scripts/machxo2_rule_samples.py", build_base=first, result=result, n_objects=len(hit[rule]),
                        commit=E.git_head(REPO), stable=None)
            if conn.execute(select(S.evidence.c.id).where(*where)).fetchone():
                conn.execute(S.evidence.update().where(*where).values(**vals))
            else:
                conn.execute(S.evidence.insert().values(kind="corpus-sample", family=TC.FAMILY, device=TC.DEVICE, name=rule,
                                                        source_ref="corpus/machxo2/*/*/compare.json", **vals))
        n, u = PK.rebuild(conn, E.git_head(REPO))
        log(f"oracle-verdict claims {n}, unknowns {u}")


if __name__ == "__main__":
    main()
