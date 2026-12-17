#!/usr/bin/env python3.15t
"""V07: map every capture-ring EBR data bit to an ADC channel/bit/latency, from a v07_ctrl_trace --ring sim.

  python3.15t scripts/v07_ring_map.py [--writes 300] [--reg0e 0x0c] [--trace-args ...]

- ADC A/B are independent LCG bytes per encode edge (v07_ctrl_trace --ring), so a bit can match one source only.
- Per ring EBR write: (ebr, ada, dia, a, b).  Only the LAST write before the address changes is what the ring stores.
- Bit (ebr, DIA k) is mapped to (chan, bit j, lag L) iff it equals chan[j] delayed L writes on EVERY stored word
  (lag 0..MAX_LAG).  Unmapped or ambiguous bits are listed: an unexplained data bit is a fault, not noise.
Log: tmp/logs/v07_ring_map.log
"""
import argparse
import logging
import os
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
OUT = (REPO / (os.environ.get("V07_SIM_WORK") or "tmp/sim/V07_ctrl")).resolve() / "sim.out"  # same dir as v07_ctrl_trace
LOG = REPO / "tmp" / "logs" / "v07_ring_map.log"
RW = re.compile(r"^RW t=(\d+) (\w+) ada=(\w+) dia=(\w+) a=(\w+) b=(\w+)", re.M)
MAX_LAG = 40  # writes; covers the DPR16X4C delay line (16 deep) + pipeline


def stored_words(rows):
    """{ebr: (ws, keep)}: ws = global write timeline [(ada, dia, a, b)] with this EBR's dia (None when another bank
    was written); keep = this EBR's stored indices (last write of each address run). Lag counts global writes:
    the two ring banks (CS decode) take turns, so a per-EBR history would skip the other bank's words."""
    times = sorted({int(t) for t, *_ in rows})
    pos = {t: i for i, t in enumerate(times)}
    ab = {}
    for t, e, ada, dia, a, b in rows:
        ab[pos[int(t)]] = (int(a, 16), int(b, 16))
    by = defaultdict(dict)
    for t, e, ada, dia, a, b in rows:
        by[e][pos[int(t)]] = (int(ada, 16), int(dia, 16))
    out = {}
    for e, w in by.items():
        ws = [(*w.get(i, (None, None)), *ab[i]) for i in range(len(times))]
        idx = sorted(w)
        keep = [i for n, i in enumerate(idx[:-1]) if idx[n + 1] != i + 1 or w[idx[n + 1]][0] != w[i][0]]  # final write cut by log limit
        out[e] = (ws, keep)
    return out


def src_val(ws, i, ci, lag, fn, win):
    """Source value for kept write i: sample at lag, or min/max over `win` samples ending at lag."""
    if fn == "s":
        return ws[i - lag][ci]
    vals = [ws[i - lag - d][ci] for d in range(win)]
    return min(vals) if fn == "min" else max(vals)


def map_bits(ws, keep, win=1):
    """{dia bit k: [(chan[:fn], j, lag)]} candidates consistent with every kept word (lag in writes).
    fn: sample, or min/max over the `win` samples per stored word (div+1)."""
    res = {}
    fns = ("s",) if win == 1 else ("s", "min", "max")
    for k in range(9):
        cands = []
        for ci, chan in ((2, "A"), (3, "B")):
            for fn in fns:
                for lag in range(MAX_LAG + 1):
                    idx = [i for i in keep if i - lag - win + 1 >= 0]
                    if len(idx) < 8:
                        continue
                    sv = {i: src_val(ws, i, ci, lag, fn, win) for i in idx}
                    for j in range(8):
                        if all(((ws[i][1] >> k) & 1) == ((sv[i] >> j) & 1) for i in idx):
                            cands.append((chan if fn == "s" else f"{chan}:{fn}", j, lag))
        vals = {(ws[i][1] >> k) & 1 for i in keep}
        res[k] = cands if len(vals) > 1 else [("const", vals.pop() if vals else None, None)]
    return res


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--writes", type=int, default=300, help="writes logged per EBR")
    ap.add_argument("--reg0e", default="0x0c")
    ap.add_argument("--div", type=int, default=4, help="REG 0x0f strobe divider; window = div+1 samples per word")
    a, extra = ap.parse_known_args()
    LOG.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                        handlers=[logging.FileHandler(LOG, mode="w"), logging.StreamHandler()])
    log = logging.getLogger("v07_ring_map")
    r = subprocess.run([sys.executable, str(REPO / "scripts/v07_ctrl_trace.py"), "--ring", str(a.writes),
                        "--reg0e", a.reg0e, "--div", str(a.div), *extra], capture_output=True, text=True, cwd=REPO)
    rows = RW.findall(OUT.read_text()) if OUT.exists() else []
    if not rows:
        sys.exit(f"no RW lines in {OUT} (trace rc={r.returncode}): {(r.stderr or r.stdout)[-600:]}")
    unexplained = 0
    for e, (ws, keep) in sorted(stored_words(rows).items()):
        log.info("== %s: %d stored words, ada range %#x..%#x", e, len(keep), min(ws[i][0] for i in keep), max(ws[i][0] for i in keep))
        for k, c in map_bits(ws, keep, a.div + 1).items():
            if c and c[0][0] == "const":
                log.info("  DIA%d const %s", k, c[0][1])
                continue
            if len(c) != 1:
                unexplained += 1
            log.info("  DIA%d -> %s", k, c if c else "UNEXPLAINED")
    log.info("RESULT %s: %d data bits unexplained or ambiguous (REG 0x0e=%s)",
             "PASS" if not unexplained else "FAIL", unexplained, a.reg0e)
    sys.exit(1 if unexplained else 0)


if __name__ == "__main__":
    main()
