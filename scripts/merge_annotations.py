#!/usr/bin/env python3.15t
"""Merge analyst annotation TSVs (anchor, name, desc, evidence) into one; die on a duplicate anchor or name.

Usage: python3.15t scripts/merge_annotations.py OUT IN1 [IN2 ...]   (first input's comment lines are kept)
Log: tmp/logs/merge_annotations.log
"""
import logging
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import db  # noqa: E402

HDR = ["anchor", "name", "desc", "evidence"]


def main(out, ins):
    (REPO / "tmp/logs").mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(message)s",
                        handlers=[logging.FileHandler(REPO / "tmp/logs/merge_annotations.log", "w"), logging.StreamHandler()])
    comments, rows, by_anchor, by_name = [], [], {}, {}
    for i, f in enumerate(ins):
        n = 0
        for ln in Path(f).read_text().splitlines():
            if not ln.strip():
                continue
            if ln.startswith("#"):
                if i == 0:
                    comments.append(ln)
                continue
            c = ln.split("\t")
            if c[:2] == HDR[:2]:
                continue
            if len(c) != 4 or not all(c[:2]):
                db.die(f"{f}: bad row (need 4 columns, anchor+name): {ln[:120]!r}")
            a, nm = c[0], c[1]
            if a in by_anchor:
                db.die(f"duplicate anchor {a}: {by_anchor[a]} and {f}")
            if nm in by_name:
                db.die(f"duplicate name {nm}: {by_name[nm]} and {f}")
            by_anchor[a], by_name[nm] = f, f
            rows.append(c)
            n += 1
        logging.info("%s: %d rows", f, n)
    Path(out).write_text("\n".join(comments + ["\t".join(HDR)] + ["\t".join(r) for r in rows]) + "\n")
    logging.info("wrote %s: %d rows", out, len(rows))


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2:])
