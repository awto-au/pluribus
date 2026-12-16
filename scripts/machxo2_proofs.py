#!/usr/bin/env python3.15t
"""MachXO2 proof registry CLI (#233): oracle-verdict claims derived from evidence (provenance/proof_kinds.py).

    python3.15t scripts/machxo2_proofs.py list      # claims per proof kind / tier / status, unbacked rules
    python3.15t scripts/machxo2_proofs.py rebuild   # re-derive every oracle-verdict claim from evidence
    python3.15t scripts/machxo2_proofs.py export    # reviewable text copy: provenance-export/machxo2 (scripts/provenance_export.py)
Proof recorders (each writes evidence, then rebuilds): machxo2_cell_twins.py, machxo2_tie_twins.py, machxo2_bank_vccio_pairs.py,
efb_oracle.py bitdiff, machxo2_attr_pairs.py (--record), machxo2_pio_identity.py, machxo2_rule_samples.py (--record), machxo2_rule_pairs.py (check --record).
Log: tmp/logs/machxo2_proofs.log
"""
import json
import os
import subprocess
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))
import dbtools  # noqa: E402

os.environ.setdefault("PLURIBUS_SQLITE_PATH", dbtools.family_db("machxo2"))
LOG = REPO / "tmp/logs/machxo2_proofs.log"


def log(m):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a") as f:
        f.write(m + "\n")
    print(m, flush=True)


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "list"
    from provenance import proof_kinds as PK
    if cmd == "rebuild":
        import machxo2_twin_common as TC
        TC.rebuild_claims(log)
    elif cmd == "list":
        con = dbtools.open_ro(os.environ["PLURIBUS_SQLITE_PATH"])
        c = Counter()
        for k, m, tier, status in con.execute("select subject_key, meaning, tier, status from claims where space=?", (PK.SPACE,)):
            c[(json.loads(m)["proof_kind"], tier, status)] += 1
        for key, n in sorted(c.items()):
            log(f"{key[0]:13s} {key[1]:18s} {key[2]:10s} {n}")
        for k, note in con.execute("select subject_key, note from unknowns where space=?", (PK.SPACE,)):
            log(f"UNKNOWN {k}: {note}")
        log(f"fingerprint {PK.load().fingerprint()}")
    elif cmd == "export":
        sys.exit(subprocess.run([sys.executable, str(REPO / "scripts/provenance_export.py"), "--family", "machxo2"]).returncode)
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
