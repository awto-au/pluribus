#!/usr/bin/env python3.15t
"""Generate MachXO2 pad-input IOLOGIC minimal-pair specimens (#105): corpus/machxo2/iologic/<name>/.

Per edge E in LRTB, 4 input pads of distinct PIO letters (A-D where the edge has them):
  iol_plain_E : din -> FD1S3AX            (pad -> JDIx -> JQ# fabric path, INDD select clear)
  iol_dly_E   : din -> DELAYE -> FD1S3AX  (IOLOGIC delay output INDDx drives JDIx, INDD select set)
Same pads/sites in both members of a pair, so the only difference is the DELAYE.
Usage: python3.15t scripts/machxo2_iologic_specimens.py [--out DIR]
Log:   tmp/logs/machxo2_iologic_specimens.log
"""
import argparse
import json
import os

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(REPO, "device-db", "MachXO2", "LCMXO2-1200")
CLK_PIN = "88"
JTAG = {"90", "91", "94", "95"}  # TMS TCK TDI TDO: reserved by sysCONFIG
LOG = os.path.join(REPO, "tmp", "logs", "machxo2_iologic_specimens.log")

pins = json.load(open(os.path.join(DB, "iodb.json")))["packages"]["TQFP100"]
PADMAXC = max(p["col"] for p in pins.values())


def edge(p):
    if p["col"] == 0:
        return "L"
    if p["col"] >= PADMAXC - 1:
        return "R"
    return "T" if p["row"] == 0 else "B"


def pick(e):
    """One pad per PIO letter on edge e, lowest pin number first (deterministic)."""
    got = {}
    for k in sorted(pins, key=int):
        p = pins[k]
        if k != CLK_PIN and k not in JTAG and edge(p) == e and p["pio"] not in got:
            got[p["pio"]] = k
    return [got[x] for x in sorted(got)]


def emit(out, name, dly, ins, outs):
    d = os.path.join(out, name)
    os.makedirs(os.path.join(d, "src"), exist_ok=True)
    pi = [f"din_{i}" for i in range(len(ins))]
    po = [f"dout_{i}" for i in range(len(ins))]
    body, lp = [], [f'LOCATE COMP "clk" SITE "{CLK_PIN}";', 'IOBUF PORT "clk" IO_TYPE=LVCMOS33;']
    for i in range(len(ins)):
        src = pi[i]
        if dly:
            body.append(f"  wire dly_{i};")
            body.append(f'  DELAYE #(.DEL_MODE("USER_DEFINED"), .DEL_VALUE("DELAY3")) u_{i} (.A({pi[i]}), .Z(dly_{i}));')
            src = f"dly_{i}"
        body.append(f'  FD1S3AX #(.GSR("DISABLED")) f_{i} (.D({src}), .CK(clk), .Q({po[i]}));')
        lp += [f'LOCATE COMP "{pi[i]}" SITE "{ins[i]}";', f'IOBUF PORT "{pi[i]}" IO_TYPE=LVCMOS33;',
               f'LOCATE COMP "{po[i]}" SITE "{outs[i]}";', f'IOBUF PORT "{po[i]}" IO_TYPE=LVCMOS33;']
    v = ["module top (clk, " + ", ".join(pi + po) + ");", "  input clk;",
         "  input " + ", ".join(pi) + ";", "  output " + ", ".join(po) + ";"] + body + ["endmodule"]
    open(os.path.join(d, "src", "top.v"), "w").write("\n".join(v) + "\n")
    open(os.path.join(d, "placement.lpf"), "w").write("\n".join(lp) + "\n")
    open(os.path.join(d, "design.toml"), "w").write(
        f'top = "top"\npurpose = "pad-input IOLOGIC minimal pair, {"DELAYE" if dly else "plain"} (#105)"\n'
        f'profile = "iologic_{"dly" if dly else "plain"}"\n')


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=os.path.join(REPO, "corpus", "machxo2", "iologic"))
    a = ap.parse_args()
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    names = []
    for e in "LRTB":
        ins = pick(e)
        # outputs on the opposite side so they never share a PIC tile with the inputs
        opp = {"L": "R", "R": "L", "T": "B", "B": "T"}[e]
        outs = [k for k in sorted(pins, key=int)
                if edge(pins[k]) == opp and k != CLK_PIN and k not in JTAG][:len(ins)]
        for dly in (False, True):
            n = f"iol_{'dly' if dly else 'plain'}_{e}"
            emit(a.out, n, dly, ins, outs)
            names.append(n)
    with open(LOG, "w") as fh:
        fh.write("\n".join(names) + "\n")
    print(f"{len(names)} specimens in {a.out}")


if __name__ == "__main__":
    main()
