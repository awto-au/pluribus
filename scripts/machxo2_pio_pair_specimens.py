#!/usr/bin/env python3.15t
"""Generate coverage5 MachXO2 PIO specimens (#204): corpus/machxo2/coverage5/<name>/.

  pair_<a>-<b> : LVCMOS33 PULLMODE=NONE DRIVE=8 on the same pad window as each re_edgehs_SSTL25_I window
                 that scores MISMATCH (same-slot pair for the BIT_IDENTICAL table)
  mipi_*       : pad 36 (MIPI slot) as LVCMOS33 NONE with partner pad 37 as NONE output / NONE input
  lvdrive_*    : low-voltage DRIVE 2/6/24 (no specimens before)
  od16_*       : explicit 3.3 V OPENDRAIN=ON DRIVE=16
Build: python3.15t scripts/machxo2_construct_build.py --dir corpus/machxo2/coverage5
Usage: python3.15t scripts/machxo2_pio_pair_specimens.py [--out DIR]     Log: tmp/logs/machxo2_pio_pair_specimens.log
"""
import argparse
import os

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG = os.path.join(REPO, "tmp", "logs", "machxo2_pio_pair_specimens.log")
WINDOWS = ["2-4", "3-4", "42-43", "60-63", "61-63", "61-64", "62-63", "62-64", "62-65", "63-65", "63-66",
           "64-65", "64-66", "64-67", "65-67", "66-67", "8-10", "9-10"]
LV_DRIVE = [("LVCMOS12", ("2", "6")), ("LVCMOS15", ("2", "6")), ("LVCMOS18", ("2", "6")),
            ("LVCMOS25", ("2", "6", "24")), ("LVCMOS33", ("2", "6", "24"))]


def bus(n_out, n_in=0):
    outs = [f"output d{i}" for i in range(n_out)] + [f"output q{i}" for i in range(n_in)]
    ins = ["input clk"] + [f"input i{i}" for i in range(n_in)]
    body = "".join(f"  reg t{i}; always @(posedge clk) t{i} <= ~t{i}; assign d{i} = t{i};\n" for i in range(n_out))
    body += "".join(f"  reg r{i}; always @(posedge clk) r{i} <= i{i}; assign q{i} = r{i};\n" for i in range(n_in))
    return f"module top ({', '.join(ins + outs)});\n{body}endmodule\n"


def lpf(items):
    """items: (port, site, attrs); clk on 88 as in re_edge*."""
    out = ['LOCATE COMP "clk" SITE "88";', 'IOBUF PORT "clk" IO_TYPE=LVCMOS33;']
    for p, s, a in items:
        out += [f'LOCATE COMP "{p}" SITE "{s}";', f'IOBUF PORT "{p}" {a};']
    return "\n".join(out) + "\n"


def write(out, name, v, lp, note):
    d = os.path.join(out, name)
    os.makedirs(os.path.join(d, "src"), exist_ok=True)
    open(os.path.join(d, "src", "top.v"), "w").write(v)
    open(os.path.join(d, "placement.lpf"), "w").write(lp)
    open(os.path.join(d, "design.toml"), "w").write(f'top = "top"\npurpose = "coverage5 PIO specimen: {note} (#204)"\nprofile = "pio"\n')
    return name


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=os.path.join(REPO, "corpus", "machxo2", "coverage5"))
    a = ap.parse_args()
    names = []
    nn = "IO_TYPE=LVCMOS33 PULLMODE=NONE DRIVE=8"
    for w in WINDOWS:
        lo, hi = map(int, w.split("-"))
        pins = [str(p) for p in range(lo, hi + 1)]
        names.append(write(a.out, f"pair_{w}", bus(len(pins)), lpf([(f"d{i}", p, nn) for i, p in enumerate(pins)]),
                           f"LVCMOS33 NONE d8 on pads {w}, same slots as re_edgehs_SSTL25_I_{w}"))
    names.append(write(a.out, "mipi_p36_p37_out", bus(2), lpf([("d0", "36", nn), ("d1", "37", nn)]),
                       "pad 36 + partner 37 both LVCMOS33 NONE outputs"))
    names.append(write(a.out, "mipi_p36_p37_in", bus(1, 1), lpf([("d0", "36", nn), ("i0", "37", "IO_TYPE=LVCMOS33 PULLMODE=NONE"),
                                                                 ("q0", "35", "IO_TYPE=LVCMOS33")]),
                       "pad 36 LVCMOS33 NONE output, partner 37 LVCMOS33 NONE input"))
    for t, ds in LV_DRIVE:
        for d in ds:
            names.append(write(a.out, f"lvdrive_{t}_d{d}", bus(1), lpf([("d0", "36", f"IO_TYPE={t} PULLMODE=NONE DRIVE={d}")]),
                               f"{t} DRIVE={d}"))
    for d in ("16",):
        names.append(write(a.out, f"od16_LVCMOS33_d{d}", bus(1),
                           lpf([("d0", "36", f"IO_TYPE=LVCMOS33 PULLMODE=NONE DRIVE={d} OPENDRAIN=ON")]), "3.3 V OPENDRAIN=ON DRIVE=16"))
        names.append(write(a.out, f"od16_LVTTL33_d{d}", bus(1),
                           lpf([("d0", "36", f"IO_TYPE=LVTTL33 PULLMODE=NONE DRIVE={d} OPENDRAIN=ON")]), "LVTTL33 OPENDRAIN=ON DRIVE=16"))
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    open(LOG, "w").write("\n".join(names) + "\n")
    print(f"{len(names)} specimens in {a.out}")


if __name__ == "__main__":
    main()
