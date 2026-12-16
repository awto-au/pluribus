#!/usr/bin/env python3.15t
"""For each BIT_IDENTICAL group (evidence kind 'bit-group' in the machxo2 family DB, written by machxo2_pio_identity.py),
diff the CRAM of the group's specimens over every tile except CIB/routing-only ones, and print the differing bits per
tile (#204).  A group where no non-CIB bit differs is undecidable from the bitstream.
Usage: python3.15t scripts/machxo2_pio_group_diff.py
Log:   tmp/logs/machxo2_pio_group_diff.log
"""
import json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
import machxo2_pio_bank_diff as D  # noqa: E402
from machxo2_pio_bank_bits import tile_of  # noqa: E402

REPO = D.REPO
DIRS = [os.path.join(D.MAIN, "diamond-fuzz", "targets"), os.path.join(D.MAIN, "corpus", "machxo2", "coverage5")]


def bitpath(t):
    for d in DIRS:
        p = os.path.join(d, t, "impl1", "fuzz_impl1.bit")
        if os.path.exists(p):
            return p


def groups():
    import dbtools
    con = dbtools.open_ro(dbtools.family_db("machxo2"))
    try:
        return {k: json.loads(r) for k, r in con.execute("select name, result from evidence where kind='bit-group'")}
    finally:
        con.close()


def main():
    tab = groups()
    n = 0
    for key, g in sorted(tab.items()):
        if len(g["io_types"]) < 2:
            continue
        n += 1
        print("==", key, g["io_types"])
        ts = sorted((t, d.split("/", 1)[1]) for t, d in g["specimens"].items())
        for i in range(len(ts)):
            for j in range(i + 1, len(ts)):
                (ia, a), (ib, b) = ts[i], ts[j]
                pa, pb = bitpath(a), bitpath(b)
                if not (pa and pb):
                    print(f"   {ia}:{a} | {ib}:{b}  (no .bit)")
                    continue
                ca, cb = D.cram(pa), D.cram(pb)
                per = {}
                for f in range(len(ca)):
                    if ca[f] != cb[f]:
                        for k in range(len(ca[f])):
                            if ca[f][k] != cb[f][k]:
                                r = tile_of(f, k)
                                if r and not r[1].startswith(("CIB", "CENTER")):
                                    per.setdefault(f"{r[0]}:{r[1]}", []).append(f"F{r[2]}B{r[3]}={cb[f][k]}")
                print(f"   {ia}:{a} | {ib}:{b}")
                for t, v in sorted(per.items()):
                    print(f"      {t}: {' '.join(v)}")
    print(n, "groups")


if __name__ == "__main__":
    main()
