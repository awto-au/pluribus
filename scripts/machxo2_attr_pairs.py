#!/usr/bin/env python3.15t
"""One-knob attribute pairs outside EFB: Diamond builds differing only in an attribute (twin-attr proofs, #233).

    python3.15t scripts/machxo2_attr_pairs.py [--record]

Pair = two registered corpus builds with identical .bit payload and decode; the claim `field|<Class.field>`
(NOT_IN_BITSTREAM) is derived by provenance/proof_kinds.py. EFB pairs: scripts/efb_oracle.py bitdiff.
Log: tmp/logs/machxo2_attr_pairs.log
"""
import argparse
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import machxo2_twin_common as TC  # noqa: E402

LOG = REPO / "tmp/logs/machxo2_attr_pairs.log"
# (build a, build b, attribute that differs, scorer fields it proves absent); builds are corpus_builds designs
PAIRS = [("coverage6/dll_def", "coverage6/dll_fin25", "DQSDLLC FIN 100 vs 25", ["HIP.DQSDLL.FIN"])]


def log(m):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a") as f:
        f.write(m + "\n")
    print(m, flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--record", action="store_true")
    a = ap.parse_args()
    for x, y, what, fields in PAIRS:
        bx, by = (TC.MAIN / "corpus/machxo2" / n / "impl1/fuzz_impl1.bit" for n in (x, y))
        res = TC.identity(bx, by)
        log(f"{x} vs {y} [{what}]: identical={res['identical']} payload diff {res['n_payload_diff']}")
        if a.record:
            with TC.engine_conn() as conn:
                eid = TC.record_pair(conn, f"{x}|{y}", f"scripts/machxo2_attr_pairs.py:{x}|{y}", "scripts/machxo2_attr_pairs.py",
                                     x, y, res, {"pair": "attribute pair", "differs": what, "fields": fields})
            log(f"  evidence {eid}")
    if a.record:
        TC.rebuild_claims(log)


if __name__ == "__main__":
    main()
