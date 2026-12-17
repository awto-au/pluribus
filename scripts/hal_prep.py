#!/usr/bin/env python3.15t
"""V07 lift -> generic gate netlist + HAL gate library (#245 tool trial).

Cuts hard cells (v07_equiv.cut), flattens/techmaps with yosys, legalises FFs, abc to simple gates,
writes tmp/hal_trial/<label>/<label>_gates.v + pluribus_generic.hgl.
  python3.15t scripts/hal_prep.py [--label V07] [--top aw2]
Log: tmp/logs/hal_prep.log
"""
import argparse
import json
import logging
import re
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import v07_equiv as ve  # noqa: E402

OUT = REPO / "tmp" / "hal_trial"     # per-label subdir set in main()
LOG = REPO / "tmp" / "logs" / "hal_prep.log"
YOSYS_OVERALL_S = 300   # 3x a cold run of ~100 s on this box (stall guard in ve.run is primary)
log = logging.getLogger("hal_prep")

GATES2 = {"AND": "A & B", "NAND": "!(A & B)", "OR": "A | B", "NOR": "!(A | B)", "XOR": "A ^ B",
          "XNOR": "!(A ^ B)", "ANDNOT": "A & !B", "ORNOT": "A | !B"}
GTYPE = {"AND": "c_and", "NAND": "c_nand", "OR": "c_or", "NOR": "c_nor", "XOR": "c_xor", "XNOR": "c_xnor"}
# yosys cell -> (hal name, [(pin, kind)])  kind: clock/enable/data/set/reset
FFS = {
    "$_DFFE_PP_": ("DFFE", [("C", "clock"), ("D", "data"), ("E", "enable")], {}),
    "$_DFFE_PP0P_": ("DFFE_R", [("C", "clock"), ("D", "data"), ("E", "enable"), ("R", "reset")], {"clear_on": "R"}),
    "$_DFFE_PP1P_": ("DFFE_S", [("C", "clock"), ("D", "data"), ("E", "enable"), ("S", "reset")], {"preset_on": "S"}),
    "$_DFFSRE_PPPP_": ("DFFE_SR", [("C", "clock"), ("D", "data"), ("E", "enable"), ("S", "reset"), ("R", "reset")],
                       {"preset_on": "S", "clear_on": "R"}),
}


def pin(name, d, typ, func=None):
    p = {"name": name, "direction": d, "type": typ}
    if func:
        p["function"] = func
    return {"name": name, "direction": d, "type": typ, "ascending": False, "start_index": 0, "ordered": False,
            "pins": [p]}


def make_hgl():
    cells = []
    for g, f in GATES2.items():
        cells.append({"name": f"HAL_{g}", "types": ["combinational"] + ([GTYPE[g]] if g in GTYPE else []),
                      "pin_groups": [pin("A", "input", "none"), pin("B", "input", "none"), pin("Y", "output", "none", f)]})
    cells.append({"name": "HAL_NOT", "types": ["combinational", "c_inverter"],
                  "pin_groups": [pin("A", "input", "none"), pin("Y", "output", "none", "!A")]})
    cells.append({"name": "HAL_BUF", "types": ["combinational", "c_buffer"],
                  "pin_groups": [pin("A", "input", "none"), pin("Y", "output", "none", "A")]})
    cells.append({"name": "HAL_MUX", "types": ["combinational", "c_mux"],
                  "pin_groups": [pin("A", "input", "data"), pin("B", "input", "data"), pin("S", "input", "select"),
                                 pin("Y", "output", "data", "(A & !S) | (B & S)")]})
    cells.append({"name": "HAL_VCC", "types": ["combinational", "power"],
                  "pin_groups": [pin("P", "output", "power", "0b1")]})
    cells.append({"name": "HAL_GND", "types": ["combinational", "ground"],
                  "pin_groups": [pin("G", "output", "ground", "0b0")]})
    for _y, (name, pins, extra) in FFS.items():
        cfg = {"state": "IQ", "neg_state": "IQN", "data_category": "generic", "data_identifier": "INIT",
               "next_state": "(D & E) | (IQ & !E)", "clocked_on": "C"}
        cfg.update(extra)
        groups = [pin(p, "input", k) for p, k in pins] + [pin("Q", "output", "state", "IQ")]
        cells.append({"name": f"HAL_{name}", "types": ["sequential", "ff"], "ff_config": cfg, "pin_groups": groups})
    return {"version": 4, "library": "PLURIBUS_GENERIC",
            "gate_locations": {"data_category": "generic", "data_x_identifier": "X", "data_y_identifier": "Y"},
            "cells": cells}


def main():
    global OUT
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", default="V07")
    ap.add_argument("--top", default="aw2")
    a = ap.parse_args()
    L = a.label
    OUT = OUT / L
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                        handlers=[logging.FileHandler(LOG, mode="w"), logging.StreamHandler()])
    OUT.mkdir(parents=True, exist_ok=True)
    ve.WORK = OUT
    src = (REPO / "tmp/board_loop" / L / f"{L}.v").read_text()
    cutv, info = ve.cut(src, L)
    (OUT / f"{L}_cut.v").write_text(cutv)
    log.info("hard cells cut: %d", len(info))
    (OUT / "pluribus_generic.hgl").write_text(json.dumps(make_hgl(), indent=1))
    ffcells = " ".join(f"-cell {y} 01" for y in FFS)
    ys = f"""read_verilog -sv {OUT}/{L}_cut.v
hierarchy -top {a.top}
proc; flatten; opt_clean
memory_map
opt -fast
techmap
opt -fast
dfflegalize {ffcells}
abc -g AND,NAND,OR,NOR,XOR,XNOR,ANDNOT,ORNOT,MUX
opt_clean
tee -o {OUT}/{L}_gates.stat stat
write_verilog -noattr -noexpr -nohex -nodec {OUT}/{L}_gates_raw.v
"""
    (OUT / "prep.ys").write_text(ys)
    t0 = time.monotonic()
    rc, _ = ve.run(["yosys", "-q", "-l", str(OUT / "prep_yosys.log"), str(OUT / "prep.ys")], "yosys prep", YOSYS_OVERALL_S,
                   logfile=OUT / "prep_yosys.out")
    log.info("yosys rc=%s took %.0fs", rc, time.monotonic() - t0)
    if rc:
        raise SystemExit(f"yosys failed; see {OUT}/prep_yosys.log")
    txt = (OUT / f"{L}_gates_raw.v").read_text()
    names = {"$_" + g + "_": "HAL_" + g for g in GATES2}
    names.update({"$_NOT_": "HAL_NOT", "$_MUX_": "HAL_MUX", "$_BUF_": "HAL_BUF"})
    names.update({y: "HAL_" + v[0] for y, v in FFS.items()})
    for y, h in names.items():
        txt = txt.replace("\\" + y + " ", h + " ")
    left = sorted(set(re.findall(r"\\\$[A-Za-z_0-9]+", txt)))
    log.info("unmapped cell types left: %s", left)
    (OUT / f"{L}_gates.v").write_text(txt)
    log.info("wrote %s", OUT / f"{L}_gates.v")


if __name__ == "__main__":
    main()
