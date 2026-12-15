#!/usr/bin/env python3
"""MachXO2 pad-side IOLOGIC input mux evidence (#105): is JDIx>JQ#/DIx_IOLOGIC bit-controlled?

For every corpus target with an oracle.json, per edge PIC tile and pad A-D:
  * Diamond arcs leaving JDIx (dest class), and arcs into JDIx (source class)
  * the state of the bit the device DB assigns to `JDIx <- INDDx` (the shared
    select bit that the DB also hangs on JQ#<-JDIx and DIx_IOLOGIC<-JDIx)
Output: table (tile type, pad, dest class, INDD bit) -> count.  Pairs where the
Diamond arc is present with bit 0 prove the pip is not gated by that bit.
Usage: python3.15t scripts/machxo2_iologic_evidence.py <set dir> [<set dir> ...]
Log:   tmp/logs/machxo2_iologic_evidence.log
"""
import json
import os
import re
import sys
from collections import Counter

SCRIPTS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, os.path.dirname(SCRIPTS))
import toolchain  # noqa: E402
import native_tile_decode as NT  # noqa: E402
import diamond_oracle_parse as P  # noqa: E402

DEVICE = "LCMXO2-1200"
LOG = os.path.join(os.path.dirname(SCRIPTS), "tmp", "logs", "machxo2_iologic_evidence.log")


def pad_tile(r, c, maxr, maxc):
    if c == 0:
        return f"PL{r}"
    if c == maxc:
        return f"PR{r}"
    if r == 0:
        return f"PT{c}"
    if r == maxr:
        return f"PB{c}"
    return None


def main():
    os.environ.setdefault("TRELLIS_DBROOT", toolchain.trellis_dbroot())
    dbroot = os.environ["TRELLIS_DBROOT"]
    tg = {k.split(':')[0]: v for k, v in NT.load_tilegrid(DEVICE, dbroot).items()}
    maxc = 23
    maxr = 12
    tally = Counter()
    ndes = 0
    for sdir in sys.argv[1:]:
        for t in sorted(os.listdir(sdir)):
            op = os.path.join(sdir, t, "oracle.json")
            bp = os.path.join(sdir, t, "impl1", "fuzz_impl1.bit")
            if not (os.path.exists(op) and os.path.exists(bp)):
                continue
            ndes += 1
            _dec, pb = NT.decode_file(bp, DEVICE, dbroot, workers=1)
            O = json.load(open(op))
            for n in O["nets"]:
                for a, b in n["arcs"]:
                    ra, ca, na = P.split_wire(a)
                    m = re.match(r"^JDI([A-D])$", na)
                    if not m:
                        continue
                    tn = pad_tile(ra, ca, maxr, maxc)
                    if tn is None or tn not in tg:
                        continue
                    meta = tg[tn]
                    tt = NT.get_tile_type(meta["type"], dbroot)
                    mux = tt.muxes.get("JDI" + m.group(1)) or tt.muxes.get("W1_JDI" + m.group(1)) \
                        or tt.muxes.get("E1_JDI" + m.group(1))
                    bits = [bg for src, bg in mux if "INDD" in src][0]
                    on = all((pb.cram[meta["start_frame"] + f][meta["start_bit"] + bb] != 0) != inv
                             for (f, bb, inv) in bits)
                    rb, cb, nb = P.split_wire(b)
                    cls = re.sub(r"\d", "#", nb)
                    tally[(meta["type"], tn[:2], "JDI" + m.group(1), cls, int(on))] += 1
    with open(LOG, "w") as fh:
        fh.write(f"{ndes} designs\n")
        for k, v in sorted(tally.items()):
            fh.write(f"{k} {v}\n")
    print(f"{ndes} designs; see {LOG}")
    agg = Counter()
    for (tt, edge, pad, cls, on), v in tally.items():
        agg[(tt, cls, on)] += v
    for k, v in sorted(agg.items()):
        print(k, v)


if __name__ == "__main__":
    main()
