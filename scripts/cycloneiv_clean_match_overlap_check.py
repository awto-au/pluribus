#!/usr/bin/env python3.15t
"""#188: hop-depth generalization correctness check, requested by Dan after the stripper/matcher were
extended to resolve cones through register stages (support(sig, hops>0)) instead of requiring all-pad
leaves at hops=0.  Two things hop>0 makes possible that hops=0 structurally could not:

  1. Multiple templates matching the SAME FF's cone (the matcher currently takes the first hit in
     iteration order, not the most specific/largest) -- checked by re-scanning with NO early break and
     recording every template that matches each FF, not just the first.
  2. Two DIFFERENT FFs' matched cones sharing internal LUTs/FFs (at hops=0 each FF's cone leaves were
     necessarily disjoint from how the cone was built; at hops>0, FF A's cone can walk back through FF B,
     and FF B can independently match some other template too) -- checked by walking each MATCHED FF's
     cone down to every internal lc_*/ff_* node it passes through (not just its leaf set, which support()
     already gives), then checking for overlap between different matched FFs' node sets.

Read-only on the netlist/pattern-matching code; reimplements a node-collecting cone walk (patterns.py's
support()/comb() only return the LEAF set, discarding the internal nodes -- this script needs those to
check overlap, so it duplicates comb()'s traversal shape with a visited-set side effect, not its logic).

  python3.15t scripts/cycloneiv_clean_match_overlap_check.py [--nl PATH] [--library PATH]
Log tmp/logs/cycloneiv_clean_match_overlap_check.log.
"""
import argparse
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

log = logging.getLogger("match_overlap_check")


def cone_nodes(D, sig, hops):
    """Every lc_*/ff_* node the cone of `sig` passes through at the given hop depth -- support()'s own
    traversal, but keeping the visited internal nodes instead of only the final leaves."""
    # Iterative, not recursive (same reason cone_has_cycle's docstring gives: cones up to 651 leaves
    # were observed in this design, deep enough to risk Python's default 1000-frame recursion limit).
    nodes = set()

    def walk_comb(start):
        comb_stack = [start]
        while comb_stack:
            s = comb_stack.pop()
            if s in PT.CONSTV or s in nodes:
                continue
            cb = D.comb(s)
            if cb is None:
                continue    # a leaf (pad/ff/m9k/mac/co) -- not a comb node, nothing to record here
            nodes.add(s)
            comb_stack.extend(cb[2])

    seen_ff, stack = set(), [(sig, hops)]
    while stack:
        s, h = stack.pop()
        if s in PT.CONSTV:
            continue
        cb = D.comb(s)
        if cb is not None:
            walk_comb(s)
            continue
        F = D.ff.get(s)
        if F is not None:
            if h > 0 and F["d"] is not None and s not in seen_ff:
                seen_ff.add(s)
                nodes.add(s)
                stack.append((F["d"], h - 1))
            # else: this FF is a LEAF of the cone (hop budget spent, or h==0) -- it is NOT "inside" the
            # cone, support() reports it as a boundary leaf, so it is not added to `nodes` here.
    return nodes


def check_design(name, nl_path, lib_default, by_leaves_default, max_leaves_exact):
    nl = pickle.load(open(nl_path, "rb"))
    D = PT.Design(nl)
    max_hops = max((h for _, h in by_leaves_default), default=0)

    all_matches = []        # every (ff, hops, template_tt_hex, n_leaves) that matches -- NOT first-only
    first_hit_matches = []  # what the current committed matcher logic would report (first hit, hops asc)

    for F in D.clocked:
        if F["d"] is None:
            continue
        leaves0 = sorted(D.support(F["d"]))
        if len(leaves0) == 0:
            continue
        if TM.cone_has_cycle(D, F["d"]):
            continue
        ff_matches = []
        for hops in range(max_hops + 1):
            leaves = sorted(D.support(F["d"], hops))
            k = len(leaves)
            if k > max_leaves_exact:
                continue
            candidates = by_leaves_default.get((k, hops))
            if not candidates:
                continue
            tt = PT.cone_tt(D, F["d"], leaves)
            for cand in candidates:
                if tt in TM.permutation_tts(cand["tt"], k):
                    ff_matches.append(dict(ff=F["name"], hops=hops, n_leaves=k, template_tt_hex=cand["tt_hex"]))
        if ff_matches:
            all_matches.extend(ff_matches)
            first_hit_matches.append(ff_matches[0])   # list is hops-ascending by construction above

    # Issue 1: does any FF have more than one matching template (across all hops, not just the first)?
    by_ff = {}
    for m in all_matches:
        by_ff.setdefault(m["ff"], []).append(m)
    multi_template_ffs = {ff: ms for ff, ms in by_ff.items() if len(ms) > 1}

    # Issue 2: do different FFs' matched cones (using the FIRST-HIT hop depth, i.e. what the committed
    # matcher actually reports) share any internal lc_*/ff_* node?
    node_owner = {}   # node name -> list of FF names whose matched cone passes through it
    for m in first_hit_matches:
        nodes = cone_nodes(D, D.ff[m["ff"]]["d"], m["hops"])
        for n in nodes:
            node_owner.setdefault(n, []).append(m["ff"])
    overlapping_nodes = {n: ffs for n, ffs in node_owner.items() if len(set(ffs)) > 1}
    all_matched_nodes = set(node_owner)
    # unique-node coverage: count every distinct node any matched cone passes through, ONCE, regardless
    # of how many FFs' cones reached it -- the de-duplicated "how much of the design is explained" number.
    n_unique_nodes_covered = len(all_matched_nodes)
    n_ff_level_matches = len(first_hit_matches)

    return dict(
        n_ff_matches=n_ff_level_matches,
        n_ffs_with_multiple_template_matches=len(multi_template_ffs),
        multi_template_sample=[dict(ff=ff, n_templates=len(ms), hops_tried=[m["hops"] for m in ms]) for ff, ms in list(multi_template_ffs.items())[:10]],
        n_unique_nodes_covered=n_unique_nodes_covered,
        n_overlapping_nodes=len(overlapping_nodes),
        overlap_sample=[dict(node=n, ffs=list(set(ffs))) for n, ffs in list(overlapping_nodes.items())[:10]],
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--library", default=None)
    ap.add_argument("--max-leaves-exact", type=int, default=TM.MAX_LEAVES_EXACT)
    a = ap.parse_args()
    os.makedirs(os.path.join(REPO, "tmp", "logs"), exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                         handlers=[logging.StreamHandler(),
                                   logging.FileHandler(os.path.join(REPO, "tmp", "logs", "cycloneiv_clean_match_overlap_check.log"))])
    lib, by_leaves = TM.load_library(a.library)
    log.info("library: %d templates, (leaves,hops) groups: %s", len(lib["templates"]), sorted(by_leaves))
    # Smallest first: this script is single-threaded (one-off correctness check, not a production
    # path worth the real matcher's ThreadPoolExecutor plumbing) -- the 3 real-design corpus specimens
    # (<=1257 FFs) finish in seconds each; the DJI image (35,873 FFs) alone takes long enough to need
    # its own run, so it goes last and a partial result from the 3 small designs is still useful if it
    # is the one that gets cut off by a timeout.
    designs = {
        "sha1": str(Path(REPO) / "corpus" / "cycloneiv" / "real_sha1" / "nl.pkl"),
        "picorv32": str(Path(REPO) / "corpus" / "cycloneiv" / "real_picorv32" / "nl.pkl"),
        "vexiiriscv": str(Path(REPO) / "corpus" / "cycloneiv" / "real_vexiiriscv" / "nl.pkl"),
        "dji": str(Path(REPO) / "tmp" / "image_sim_dji_push" / "nl.pkl"),
    }
    out = {}
    for name, path in designs.items():
        if not os.path.exists(path):
            log.warning("%s: missing %s, skipping", name, path)
            continue
        log.info("=== %s ===", name)
        out[name] = check_design(name, path, lib, by_leaves, a.max_leaves_exact)
        r = out[name]
        log.info("%s: ff_matches=%d unique_nodes=%d multi_template_ffs=%d overlapping_nodes=%d",
                  name, r["n_ff_matches"], r["n_unique_nodes_covered"], r["n_ffs_with_multiple_template_matches"], r["n_overlapping_nodes"])
        # Written after EVERY design, not once at the end: DJI (35,873 FFs, single-threaded) is slow
        # enough that a timeout on it must not lose the smaller designs' already-complete results.
        result_path = Path(REPO) / "tmp" / "logs" / "cycloneiv_clean_match_overlap_check_result.json"
        json.dump(out, open(result_path, "w"), indent=1)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
