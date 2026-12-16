#!/usr/bin/env python3.15t
"""X-source tracer for a lifted rtl.v: fan-in cone of a signal + testbench monitor that prints the
first time each cone signal goes X.  Usage: x_cone_trace.py rtl.v SIGNAL [--depth N] [--emit monitor.vh]
Logs to ./tmp/logs/x_cone_trace.log."""
import argparse
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
ID = re.compile(r"[A-Za-z_]\w*")


def graph(text):
    """{lhs: set(rhs idents)} from 'assign' and non-blocking 'reg <= expr' lines."""
    g = {}
    for m in re.finditer(r"^\s*assign\s+(\w+)\s*=\s*(.*?);", text, re.M):
        g.setdefault(m.group(1), set()).update(ID.findall(m.group(2)))
    for m in re.finditer(r"^\s*(?:if\s*\(([^)]*)\)\s*|else\s+)?(\w+)\s*<=\s*([^;]*);", text, re.M):
        g.setdefault(m.group(2), set()).update(ID.findall(m.group(3)) + ID.findall(m.group(1) or ""))
    for m in re.finditer(r"^\s*else if\s*\(([^)]*)\)\s*(\w+)\s*<=", text, re.M):
        g.setdefault(m.group(2), set()).update(ID.findall(m.group(1)))
    return g


def cone(g, root, depth):
    seen, front = {root: 0}, [root]
    while front:
        n = front.pop()
        if seen[n] >= depth:
            continue
        for d in g.get(n, ()):
            if d not in seen and (d in g or d.startswith(("n", "pad", "FPGA"))):
                seen[d] = seen[n] + 1
                front.append(d)
    return seen


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("rtl")
    ap.add_argument("signal")
    ap.add_argument("--depth", type=int, default=12)
    ap.add_argument("--emit", help="write Verilog monitor block here (include inside aw2_tb)")
    a = ap.parse_args()
    text = Path(a.rtl).read_text()
    g = graph(text)
    c = cone(g, a.signal, a.depth)
    decl = set(re.findall(r"^\s*(?:reg|wire)\s+(?:\[[^\]]+\]\s*)?(\w+)", text, re.M))
    names = sorted(n for n in c if n in decl)
    log = REPO / "tmp" / "logs" / "x_cone_trace.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("\n".join(f"{c[n]} {n}" for n in sorted(names, key=lambda n: c[n])) + "\n")
    print(f"{len(names)} cone signals (depth <= {a.depth}) -> {log}")
    if a.emit:
        lines = ["    // x_cone_trace monitor"]
        for n in names:
            lines.append(f"    always @(dut.{n}) if (^dut.{n} === 1'bx) $display(\"XSET %0t {n}\", $time);")
        Path(a.emit).write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    sys.exit(main())
