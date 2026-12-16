#!/usr/bin/env python3.15t
"""Generate bankvccio MachXO2 specimens (#218): corpus/machxo2/bankvccio/<name>/ (gitignored, Diamond-built).

  <edge>_v<V>      : bank VCCIO V (BANK n VCCIO V V;) with 2 outputs + 2 inputs of the matching LVCMOS type
  <edge>_nopref_*  : same without the BANK preference (2.5 / 3.3)
  x_<edge>_in<T>_v<V> : input of IO_TYPE T in a bank forced to V (VCCIO and IO_TYPE decoupled)
  fbo/fbi/fbb_<edge>_{25_v2.5,33_v3.3} : every plain pad of the bank as output / input / BB bidir, LVCMOS25 @ 2.5 vs LVCMOS33 @ 3.3
  ilvds_T_v{2.5,3.3} : ILVDS pair on the top bank, LVDS25 input
  fbi_<E>_25_v3.3 / fbi_<E>_33_v2.5 : every plain pad as input, IO_TYPE and bank VCCIO mismatched (pad-tile VCCIO bits)
  fbo_<E>_12_v1.2 / fbo_<E>_S18_v1.8 : every plain pad as LVCMOS12 @ 1.2 V vs SSTL18_I @ 1.8 V output
Edges: L = bank 3, T = bank 0, R = bank 1, B = bank 2 (control: the one edge known to encode 2.5 vs 3.3).
Build: python3.15t scripts/machxo2_construct_build.py --dir corpus/machxo2/bankvccio
Usage: python3.15t scripts/machxo2_bank_vccio_specimens.py [--out DIR]   Log: tmp/logs/machxo2_bank_vccio_specimens.log
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from machxo2_pio_pair_specimens import bus, write  # noqa: E402

REPO = os.path.dirname(HERE)
LOG = os.path.join(REPO, "tmp", "logs", "machxo2_bank_vccio_specimens.log")
# edge: (bank, 2 output pads, 2 input pads); TQFP100 pad -> bank from device-db iodb.json
EDGES = {"L": (3, ("7", "8"), ("9", "10")), "T": (0, ("96", "97"), ("98", "99")),
         "R": (1, ("57", "58"), ("59", "60")), "B": (2, ("40", "41"), ("42", "43"))}
VTYPE = {"1.2": "LVCMOS12", "1.5": "LVCMOS15", "1.8": "LVCMOS18", "2.5": "LVCMOS25", "3.3": "LVCMOS33"}
AUX = {"clk": "3", "q": "7"}      # aux pads on the L edge (bank 3, default 3.3 V) for tests not on L
AUX_L = {"clk": "88", "q": "83"}  # aux pads on the T edge for tests on L


def lpf(edge, bank_vccio, outs, ins, aux_out=False):
    a = AUX_L if edge == "L" else AUX
    o = [f'LOCATE COMP "clk" SITE "{a["clk"]}";', 'IOBUF PORT "clk" IO_TYPE=LVCMOS33;']
    if bank_vccio:
        o.append(f"BANK {EDGES[edge][0]} VCCIO {bank_vccio} V;")
    for p, s, t in outs:
        o += [f'LOCATE COMP "{p}" SITE "{s}";', f'IOBUF PORT "{p}" IO_TYPE={t} PULLMODE=NONE;']
    for p, s, t in ins:
        o += [f'LOCATE COMP "{p}" SITE "{s}";', f'IOBUF PORT "{p}" IO_TYPE={t} PULLMODE=NONE;']
    if aux_out:
        o += [f'LOCATE COMP "q0" SITE "{a["q"]}";', 'IOBUF PORT "q0" IO_TYPE=LVCMOS33;']
    return "\n".join(o) + "\n"


# every function-less pad of each bank (device-db iodb.json, TQFP100)
BANKPADS = {"L": "7 8 9 10 14 15 16 17 18 19 24 25", "T": "78 83 84 96 97 98 99",
            "R": "51 52 53 54 57 58 59 60 64 65 66 67 68 69 70 71 74 75"}


BOTTOM_PADS = "40 41 42 43 45 47 48 49"   # bank 2, one pad per PIC_B0 slot; only the mismatch / LVCMOS12 sets use it


def fb_design(kind, pads):
    n = len(pads)
    if kind == "fbo":
        ports = ["input clk", "output q0"] + [f"output d{i}" for i in range(n)]
        body = "".join(f"  reg t{i}; always @(posedge clk) t{i} <= ~t{i}; assign d{i} = t{i};\n" for i in range(n))
        body += "  assign q0 = clk;\n"
    elif kind == "fbi":
        ports = ["input clk", "output q0"] + [f"input i{i}" for i in range(n)]
        body = "  reg r; always @(posedge clk) r <= " + " ^ ".join(f"i{i}" for i in range(n)) + ";\n  assign q0 = r;\n"
    else:
        ports = ["input clk", "output q0"] + [f"inout b{i}" for i in range(n)]
        body = "".join(f"  wire o{i}; reg t{i}; always @(posedge clk) t{i} <= ~t{i};\n"
                       f"  BB u{i} (.I(t{i}), .T(t{(i + 1) % n}), .O(o{i}), .B(b{i}));\n" for i in range(n))
        body += "  reg r; always @(posedge clk) r <= " + " ^ ".join(f"o{i}" for i in range(n)) + ";\n  assign q0 = r;\n"
    return f"module top ({', '.join(ports)});\n{body}endmodule\n"


def fb_lpf(edge, vccio, itype, kind, pads):
    a = AUX_L if edge == "L" else AUX
    o = [f'LOCATE COMP "clk" SITE "{a["clk"]}";', 'IOBUF PORT "clk" IO_TYPE=LVCMOS33;',
         f'LOCATE COMP "q0" SITE "{a["q"]}";', 'IOBUF PORT "q0" IO_TYPE=LVCMOS33;', f"BANK {EDGES[edge][0]} VCCIO {vccio} V;"]
    nm = {"fbo": "d", "fbi": "i", "fbb": "b"}[kind]
    for i, p in enumerate(pads):
        o += [f'LOCATE COMP "{nm}{i}" SITE "{p}";', f'IOBUF PORT "{nm}{i}" IO_TYPE={itype}' + ("" if kind == "fbb" else " PULLMODE=NONE") + ';']   # fbb: default pull, as bb_bank0
    return "\n".join(o) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=os.path.join(REPO, "corpus", "machxo2", "bankvccio"))
    a = ap.parse_args()
    names = []
    for e, (bank, po, pi) in EDGES.items():
        for v, t in VTYPE.items():
            outs = [(f"d{i}", p, t) for i, p in enumerate(po)]
            ins = [(f"i{i}", p, t) for i, p in enumerate(pi)]
            names.append(write(a.out, f"{e}_v{v}", bus(2, 2), lpf(e, v, outs, ins), f"{e} bank {bank} VCCIO {v} {t} 2 out + 2 in"))
        for v in ("2.5", "3.3"):
            t = VTYPE[v]
            outs = [(f"d{i}", p, t) for i, p in enumerate(po)]
            ins = [(f"i{i}", p, t) for i, p in enumerate(pi)]
            names.append(write(a.out, f"{e}_nopref_v{v}", bus(2, 2), lpf(e, None, outs, ins), f"{e} no BANK pref, {t} 2 out + 2 in"))
        for ti, v in (("LVCMOS25", "3.3"), ("LVCMOS33", "2.5"), ("LVCMOS25", "2.5"), ("LVCMOS33", "3.3")):
            names.append(write(a.out, f"x_{e}_in{ti[-2:]}_v{v}", bus(0, 1),
                               lpf(e, v, [], [("i0", pi[0], ti)], aux_out=True), f"{e} input {ti} in bank VCCIO {v}"))
    for e, pads in BANKPADS.items():
        pads = pads.split()
        for kind in ("fbo", "fbi", "fbb"):
            for v, t in (("2.5", "LVCMOS25"), ("3.3", "LVCMOS33")):
                names.append(write(a.out, f"{kind}_{e}_{t[-2:]}_v{v}", fb_design(kind, pads), fb_lpf(e, v, t, kind, pads),
                                   f"{e} bank, all {len(pads)} plain pads {kind}, {t} @ {v}"))
    for e, pads in {**BANKPADS, "B": BOTTOM_PADS}.items():
        pads = pads.split()
        for kind, v, t, tag in (("fbi", "3.3", "LVCMOS25", "25"), ("fbi", "2.5", "LVCMOS33", "33"),
                                ("fbo", "1.2", "LVCMOS12", "12"), ("fbo", "1.8", "SSTL18_I", "S18")):
            names.append(write(a.out, f"{kind}_{e}_{tag}_v{v}", fb_design(kind, pads), fb_lpf(e, v, t, kind, pads),
                               f"{e} bank, all {len(pads)} plain pads {kind}, {t} @ {v}"))
    for v in ("2.5", "3.3"):
        lp = (f'LOCATE COMP "clk" SITE "{AUX["clk"]}";\nIOBUF PORT "clk" IO_TYPE=LVCMOS33;\nBANK 0 VCCIO {v} V;\n'
              'LOCATE COMP "pad_p" SITE "97";\nIOBUF PORT "pad_p" IO_TYPE=LVDS25;\n'
              'LOCATE COMP "pad_n" SITE "96";\nIOBUF PORT "pad_n" IO_TYPE=LVDS25;\n'
              f'LOCATE COMP "out0" SITE "{AUX["q"]}";\nIOBUF PORT "out0" IO_TYPE=LVCMOS33;\n')
        names.append(write(a.out, f"ilvds_T_v{v}",
                           "module top (input clk, input pad_p, input pad_n, output out0);\n  wire rx;\n"
                           "  ILVDS u0 (.A(pad_p), .AN(pad_n), .Z(rx));\n  reg r; always @(posedge clk) r <= rx;\n"
                           "  assign out0 = r;\nendmodule\n", lp, f"top bank VCCIO {v}, LVDS25 ILVDS pair 97/96"))
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    open(LOG, "w").write("\n".join(names) + "\n")
    print(f"{len(names)} specimens in {a.out}")


if __name__ == "__main__":
    main()
