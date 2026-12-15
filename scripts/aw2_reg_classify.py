#!/usr/bin/env python3.15t
"""Classify registers lost between a lifted netlist and its Diamond rebuild (#127, #135).

    python3.15t scripts/aw2_reg_classify.py --verilog out/V07.v --orig tmp/v7/FPGA_V07.bin.config \
        --new tmp/rt/V07/new.config [--top aw2]

Classes: (1) FFs with no path to an output/blackbox input (LSE removes them; yosys opt_clean
emulates it), split by the unread terminal nets of their cone; (2) FFs removed by constant/
duplicate folding; (3) register-fingerprint residual: slice LSR use (SRMODE '' = LSR used,
ASYNC = LSR unused) is a packing property, not a lift fault.  Log: tmp/logs/aw2_reg_classify.log.
"""
import argparse
import collections
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import heavy_guard  # noqa: E402
LOG = REPO / "tmp" / "logs" / "aw2_reg_classify.log"
FF = re.compile(r"\$(a|s)?dff|\$dlatch")


def yosys_json(verilog, top, work):
    work.mkdir(parents=True, exist_ok=True)
    out = {}
    script = f"read_verilog -sv {verilog}\nhierarchy -top {top}\nproc\nflatten\nwrite_json {work/'j0.json'}\n" \
             f"opt_clean -purge\nwrite_json {work/'j1.json'}\nopt -full\nopt_clean -purge\nwrite_json {work/'j2.json'}\n"
    (work / "y.ys").write_text(script)
    heavy_guard.guarded(["yosys", "-q", str(work / "y.ys")], "yosys reg classify")
    for k in ("j0", "j1", "j2"):
        out[k] = json.loads((work / f"{k}.json").read_text())["modules"][top]
    return out


def terminal_class(m0, dead, n0):
    readers, drivers = collections.defaultdict(list), {}
    for cn, c in m0["cells"].items():
        for p, bits in c["connections"].items():
            for b in bits:
                if isinstance(b, int):
                    (drivers.__setitem__(b, cn) if c.get("port_directions", {}).get(p) == "output" else readers[b].append(cn))
    for pi in m0["ports"].values():
        for b in pi["bits"]:
            if pi["direction"] == "output":
                readers[b].append("PORT")
    memo = {}

    def terms(cn):
        if cn in memo:
            return memo[cn]
        memo[cn] = set()
        c, res = m0["cells"][cn], set()
        for p, bits in c["connections"].items():
            if c.get("port_directions", {}).get(p) != "output":
                continue
            for b in bits:
                if not isinstance(b, int):
                    continue
                if not readers.get(b):
                    nm = ([x for x in n0.get(b, []) if not x.startswith("$")] or ["?"])[0]
                    res.add("CCU2D." + p if c["type"] == "CCU2D" else "ofx" if nm.startswith("ofx") else c["type"])
                for r in readers.get(b, []):
                    if r != "PORT":
                        res |= terms(r)
        memo[cn] = res
        return res
    cls = collections.Counter()
    for cn in dead:
        t = terms(cn)
        key = tuple(sorted({x.split(".")[0] for x in t})) or ("closed loop, no unread output",)
        cls[key] += 1
    return cls


def main():
    sys.setrecursionlimit(1_000_000)
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--verilog", required=True)
    ap.add_argument("--orig", required=True)
    ap.add_argument("--new", required=True)
    ap.add_argument("--top", default="aw2")
    ap.add_argument("--work", default=str(REPO / "tmp" / "cls"))
    a = ap.parse_args()
    LOG.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    emit = lambda s: (print(s), lines.append(s))
    j = yosys_json(a.verilog, a.top, Path(a.work))
    ffs = lambda m: {cn for cn, c in m["cells"].items() if FF.match(c["type"])}
    f0, f1, f2 = (ffs(j[k]) for k in ("j0", "j1", "j2"))
    names = collections.defaultdict(list)
    for n, i in j["j0"]["netnames"].items():
        for b in i["bits"]:
            if isinstance(b, int):
                names[b].append(n)
    dead = sorted(f0 - f1)
    emit(f"lifted FFs {len(f0)}; unobservable (no path to output/blackbox) {len(dead)}; "
         f"removed by const/duplicate folding {len(f1) - len(f2)}; survive {len(f2)}")
    for k, v in terminal_class(j["j0"], dead, names).most_common():
        emit(f"  dead cone ends in unread {k}: {v} FFs")
    import aw2_roundtrip as A
    import compare_config
    for tag, p in (("orig", a.orig), ("new", a.new)):
        c = collections.Counter()
        for name, td in compare_config.parse_config(p).items():
            if name == "_meta":
                continue
            for k in td.enums:
                m = re.fullmatch(r"SLICE(\w)\.REG\d\.REGSET", k)
                if m:
                    c[td.enums.get(f"LSR{'ABCD'.index(m.group(1))}.SRMODE", "") or "LSR used"] += 1
        emit(f"{tag}: registers by slice LSR use {dict(c)}")
    m, miss, extra = A.register_headline(a.orig, a.new)
    emit(f"fingerprint: matched {m} / (matched {m} + missing {miss} + extra {extra} + wrong 0) = "
         f"{100.0 * m / (m + miss + extra):.2f}%")
    mo, mn = A.register_multiset(a.orig), A.register_multiset(a.new)
    emit(f"  missing {dict((mo - mn))}")
    emit(f"  extra   {dict((mn - mo))}")
    LOG.write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
