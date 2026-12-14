#!/usr/bin/env python3.15t
"""#188 library-widening prep: sample which real-design cones the template library does NOT match, with
enough detail (FF name, leaf count, leaf kinds, truth table) to trace a handful back to the known RTL
source (SHA-1/PicoRV32/VexiiRiscv) and identify genuine structural gaps -- not just a leaf-count
histogram like cycloneiv_clean_template_match.py's own result.json keeps. Read-only on the netlist/
library/pattern-matching code; reimplements the SAME check_one logic inline (small enough not to be
worth refactoring the matcher itself for this one-off inspection).

  python3.15t scripts/cycloneiv_clean_unmatched_cone_sample.py [--sample-per-leaf-count N]
Log tmp/logs/cycloneiv_clean_unmatched_cone_sample.log.  Writes tmp/logs/cycloneiv_clean_unmatched_cone_sample_result.json.
"""
import json
import logging
import os
import pickle
import sys
from pathlib import Path

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.join(REPO, "scripts"))
from lifters.cycloneiv_clean import patterns as PT
import cycloneiv_clean_template_match as TM

log = logging.getLogger("unmatched_cone_sample")
DESIGNS = {
    "sha1": "corpus/cycloneiv/real_sha1/nl.pkl",
    "picorv32": "corpus/cycloneiv/real_picorv32/nl.pkl",
    "vexiiriscv": "corpus/cycloneiv/real_vexiiriscv/nl.pkl",
}


def sample_design(name, nl_path, lib, by_leaves, sample_per_leaf_count):
    nl = pickle.load(open(nl_path, "rb"))
    D = PT.Design(nl)
    by_lc = {}
    n_matched = n_unmatched = n_skipped = 0
    for F in D.clocked:
        if F["d"] is None:
            continue
        leaves = sorted(D.support(F["d"]))
        k = len(leaves)
        if k == 0 or k > TM.MAX_LEAVES_EXACT:
            n_skipped += 1
            continue
        candidates = by_leaves.get(k)
        if TM.cone_has_cycle(D, F["d"]):
            n_skipped += 1
            continue
        tt = PT.cone_tt(D, F["d"], leaves)
        hit = None
        if candidates:
            for cand in candidates:
                if tt in TM.permutation_tts(cand["tt"], k):
                    hit = cand
                    break
        if hit is not None:
            n_matched += 1
            continue
        n_unmatched += 1
        bucket = by_lc.setdefault(k, [])
        if len(bucket) < sample_per_leaf_count:
            kinds = [D.kind(s) for s in leaves]
            bucket.append(dict(ff=F["name"], n_leaves=k, leaf_kinds=kinds, leaves=leaves, tt_hex=f"{tt:x}"))
    return dict(n_matched=n_matched, n_unmatched=n_unmatched, n_skipped=n_skipped,
                unmatched_samples_by_leaf_count={str(k): v for k, v in sorted(by_lc.items())})


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample-per-leaf-count", type=int, default=5)
    a = ap.parse_args()
    os.makedirs(os.path.join(REPO, "tmp", "logs"), exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                         handlers=[logging.StreamHandler(),
                                   logging.FileHandler(os.path.join(REPO, "tmp", "logs", "cycloneiv_clean_unmatched_cone_sample.log"))])
    lib, by_leaves = TM.load_library()
    log.info("library: %d templates, leaf counts %s", len(lib["templates"]), sorted(by_leaves))
    out = {}
    for name, rel in DESIGNS.items():
        path = Path(REPO) / rel
        if not path.exists():
            log.error("%s: missing %s", name, path)
            continue
        log.info("=== %s ===", name)
        out[name] = sample_design(name, path, lib, by_leaves, a.sample_per_leaf_count)
        log.info("%s: matched=%d unmatched=%d skipped=%d", name, out[name]["n_matched"], out[name]["n_unmatched"], out[name]["n_skipped"])
    result_path = Path(REPO) / "tmp" / "logs" / "cycloneiv_clean_unmatched_cone_sample_result.json"
    json.dump(out, open(result_path, "w"), indent=1)
    log.info("wrote %s", result_path)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
