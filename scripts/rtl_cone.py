#!/usr/bin/env python3.15t
"""Fan-in / fan-out / path queries on a simplified RTL file (machxo2_simplify output, e.g. tmp/stage/V07/V07_rtl.v).

  python3.15t scripts/rtl_cone.py fanout spec_reg_r10c5_2 [--depth 2]
  python3.15t scripts/rtl_cone.py fanin  spec_reg_r10c9_7 [--depth 4]
  python3.15t scripts/rtl_cone.py path   spec_reg_r10c9_7 spec_reg_r4c10_6     # shortest fan-in path
- Graph: `assign x = ...;` and `x <= ...;` (with its if-condition) inside `always @(posedge clk)` blocks.
- Signals: any identifier; clocks are dropped from fan-in. Prints each node's defining statement.
- Log: tmp/logs/rtl_cone.log.
"""
import argparse
import logging
import re
import signal
import sys
from collections import deque
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
LOG = REPO / "tmp" / "logs" / "rtl_cone.log"
ID = re.compile(r"[A-Za-z_]\w*")
KEYWORDS = {"if", "else", "begin", "end", "assign", "posedge", "negedge"}


def parse(path):
    """-> (deps: sig -> set(sigs), stmt: sig -> defining text, users: sig -> set(sigs))."""
    txt = re.sub(r"//[^\n]*", "", Path(path).read_text())
    deps, stmt = {}, {}
    for m in re.finditer(r"assign\s+(\w+)\s*=\s*(.*?);", txt, re.S):
        deps.setdefault(m.group(1), set()).update(ID.findall(m.group(2)))
        stmt[m.group(1)] = " ".join(m.group(0).split())
    for blk in re.finditer(r"always @\(posedge (\w+)\) begin(.*?)\n    end", txt, re.S):
        for st in re.finditer(r"(?:(?:else\s+)?if \(([^;]*?)\)\s*)?(\w+) <= (.*?);", blk.group(2), re.S):
            tgt = st.group(2)
            deps.setdefault(tgt, set()).update(ID.findall((st.group(1) or "") + " " + st.group(3)))
            stmt[tgt] = (stmt.get(tgt, "") + " | " if tgt in stmt else f"@{blk.group(1)}: ") + " ".join(st.group(0).split())
    clocks = set(re.findall(r"always @\(posedge (\w+)\)", txt))
    for k in deps:
        deps[k] -= KEYWORDS | clocks | {k}
        deps[k] = {d for d in deps[k] if not re.fullmatch(r"\d+'?[bhd]?\w*", d)}
    users = {}
    for k, v in deps.items():
        for d in v:
            users.setdefault(d, set()).add(k)
    return deps, stmt, users


def walk(start, edges, stmt, depth, out):
    seen, q = {start}, deque([(start, 0)])
    while q:
        n, d = q.popleft()
        out(f"{'  ' * d}{n}: {stmt.get(n, '(input / hard-IP / undriven)')[:220]}")
        if d < depth:
            for m in sorted(edges.get(n, ())):
                if m not in seen:
                    seen.add(m)
                    q.append((m, d + 1))


def path(a, b, deps):
    prev, q = {a: None}, deque([a])
    while q:
        n = q.popleft()
        if n == b:
            p = []
            while n:
                p.append(n)
                n = prev[n]
            return p
        for d in deps.get(n, ()):
            if d not in prev:
                prev[d] = n
                q.append(d)
    return None


def main():
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)  # piping into head is normal use
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=["fanin", "fanout", "path"])
    ap.add_argument("sig", nargs="+")
    ap.add_argument("--depth", type=int, default=1)
    ap.add_argument("--rtl", default=str(REPO / "tmp/stage/V07/V07_rtl.v"))
    a = ap.parse_args()
    LOG.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(message)s",
                        handlers=[logging.StreamHandler(sys.stdout), logging.FileHandler(LOG)])
    log = logging.getLogger("rtl_cone")
    deps, stmt, users = parse(a.rtl)
    if a.mode == "path":
        p = path(a.sig[0], a.sig[1], deps)
        log.info(" <- ".join(p) if p else f"no fan-in path {a.sig[0]} -> {a.sig[1]}")
        for n in p or ():
            log.info("  %s: %s", n, stmt.get(n, "")[:220])
        return
    for s in a.sig:
        if s not in deps and s not in users:
            log.error("%s: not in %s", s, a.rtl)
            continue
        walk(s, deps if a.mode == "fanin" else users, stmt, a.depth, log.info)


if __name__ == "__main__":
    main()
