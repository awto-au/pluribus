#!/usr/bin/env python3.15t
"""Score HAL DANA word groups against the SPI register map (#245).

  PLURIBUS_SQLITE_PATH=<unnamed lift DB> python3.15t scripts/dana_score.py --groups dana_groups.json [--bitstream V07]

Groups: JSON list of lists of gate names (<positional name>_reg, optional spec_ prefix).  Run on a lift BEFORE
name_cones.py, so positional cell names still resolve.  Truth = FFs per SPI register lane (name_cones.collect_spi).
  matched  lane FFs all in one group and the group holds nothing else
  split    lane FFs spread over several groups
  merged   lane FFs in one group that also holds other lanes' or unrelated FFs
Log: tmp/logs/dana_score.log.
"""
import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))
import name_cones as N  # noqa: E402


def lanes(lift):
    """{(reg, field-ish lane key): {ff cells}} from the SPI names name_cones would apply."""
    out = defaultdict(set)
    for p in N.collect_spi(lift):
        if p.kind == "cell":
            out[re.sub(r"_\d+$", "", p.name)].add(p.target)
    return out


def score(groups, lanes_, by_key):
    cell_group = {}
    for gi, g in enumerate(groups):
        for n in g:
            k = N.old_key(re.sub(r"_reg$", "", n))
            if k in by_key:
                cell_group[by_key[k]] = gi
    members = defaultdict(set)
    for c, gi in cell_group.items():
        members[gi].add(c)
    res = {"matched": [], "split": [], "merged": [], "uncovered": []}
    for lane, cells in sorted(lanes_.items()):
        gs = {cell_group[c] for c in cells if c in cell_group}
        if not gs:
            res["uncovered"].append(lane)
        elif len(gs) > 1:
            res["split"].append(lane)
        elif members[next(iter(gs))] == cells:
            res["matched"].append(lane)
        else:
            res["merged"].append(lane)
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--groups", required=True)
    ap.add_argument("--bitstream", default="V07")
    a = ap.parse_args()
    import db
    import schema
    from sqlalchemy import text
    schema.init()   # adds name_anchors to a pre-#245 lift DB
    with db.engine().connect() as c:
        bs = c.execute(text("select id from bitstreams where label=:l"), {"l": a.bitstream}).scalar()
        L = N.load_lift(c, bs)
    by_key = {N.old_key(n): c for c, n in L.cell_names.items()}
    r = score(json.load(open(a.groups)), lanes(L), by_key)
    line = {k: len(v) for k, v in r.items()}
    (REPO / "tmp/logs").mkdir(parents=True, exist_ok=True)
    (REPO / "tmp/logs/dana_score.log").write_text(json.dumps({"counts": line, **r}, indent=1))
    print(line)


if __name__ == "__main__":
    main()
