#!/usr/bin/env python3.15t
"""Generate coverage7 MachXO2 PIO specimens (#204): corpus/machxo2/coverage7/<name>/.

  clamp_*  : explicit CLAMP ON/OFF on PCI33 / LVCMOS33 outputs and inputs (pad 36 out, pad 37 in)
  od_*     : OPENDRAIN=ON at DRIVE 4/8/12 (LVCMOS33, LVCMOS18) and OPENDRAIN=OFF DRIVE 16
Build: python3.15t scripts/machxo2_construct_build.py --dir corpus/machxo2/coverage7
Usage: python3.15t scripts/machxo2_pio_clamp_specimens.py [--out DIR]     Log: tmp/logs/machxo2_pio_clamp_specimens.log
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from machxo2_pio_pair_specimens import bus, lpf, write  # noqa: E402

REPO = os.path.dirname(HERE)
LOG = os.path.join(REPO, "tmp", "logs", "machxo2_pio_clamp_specimens.log")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=os.path.join(REPO, "corpus", "machxo2", "coverage7"))
    a = ap.parse_args()
    names = []
    for t in ("PCI33", "LVCMOS33"):
        for cl in ("ON", "OFF", None):
            suf = cl or "DEF"
            names.append(write(a.out, f"clamp_out_{t}_{suf}", bus(1),
                               lpf([("d0", "36", f"IO_TYPE={t} PULLMODE=NONE DRIVE=8" + (f" CLAMP={cl}" if cl else ""))]),
                               f"{t} output CLAMP={suf}"))
            names.append(write(a.out, f"clamp_in_{t}_{suf}", bus(1, 1),
                               lpf([("d0", "36", "IO_TYPE=LVCMOS33 PULLMODE=NONE DRIVE=8"),
                                    ("i0", "37", f"IO_TYPE={t} PULLMODE=NONE" + (f" CLAMP={cl}" if cl else "")),
                                    ("q0", "35", "IO_TYPE=LVCMOS33")]),
                               f"{t} input CLAMP={suf}"))
    for t in ("LVCMOS33", "LVCMOS18"):
        for d in ("4", "8", "12"):
            names.append(write(a.out, f"od_{t}_d{d}", bus(1),
                               lpf([("d0", "36", f"IO_TYPE={t} PULLMODE=NONE DRIVE={d} OPENDRAIN=ON")]), f"{t} OPENDRAIN=ON DRIVE={d}"))
    names.append(write(a.out, "od_LVCMOS33_d16_off", bus(1),
                       lpf([("d0", "36", "IO_TYPE=LVCMOS33 PULLMODE=NONE DRIVE=16 OPENDRAIN=OFF")]), "LVCMOS33 DRIVE=16 OPENDRAIN=OFF"))
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    open(LOG, "w").write("\n".join(names) + "\n")
    print(f"{len(names)} specimens in {a.out}")


if __name__ == "__main__":
    main()
