#!/usr/bin/env python3.15t
"""Generate coverage2 MachXO2 specimens (tracked): corpus/machxo2/coverage2/<name>/{src/top.v,design.toml,placement.lpf}.

Targets what corpus coverage leaves untouched (issue #105): corner tiles, H06/V06 spans across the die,
edge stubs (first/last PLC columns), pad-relative placement at fixed offsets, and IO-logic (IDDRXE/ODDRXE)
on each edge so PIC_*0 IOLOGIC muxes are routed.  Placement forcing only (LOCATE), no route constraints.
Profiles: corner span_h6 span_h12 span_v6 stub radial ddr_in ddr_out; --profile turn adds coverage3 (turn_v*/turn_h*).  Deterministic per seed.
Usage: python3.15t scripts/machxo2_coverage_specimens.py [--out DIR]
Log:   tmp/logs/machxo2_coverage_specimens.log
"""
import argparse
import json
import logging
import os
import random
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(REPO, "device-db", "MachXO2", "LCMXO2-1200")
CLK_PIN = "88"
JTAG = {"90", "91", "94", "95"}  # TMS TCK TDI TDO: reserved by sysCONFIG

pins = json.load(open(os.path.join(DB, "iodb.json")))["packages"]["TQFP100"]
grid = json.load(open(os.path.join(DB, "tilegrid.json")))
PLC = sorted({tuple(map(int, k.split(":")[0][1:].split("C"))) for k, v in grid.items() if v["type"] == "PLC"})
PLCSET = set(PLC)
MINR, MAXR_ = min(r for r, c in PLC), max(r for r, c in PLC)
MINC, MAXC_ = min(c for r, c in PLC), max(c for r, c in PLC)
PADMAXC = max(p["col"] for p in pins.values())
USABLE = sorted(k for k in pins if k != CLK_PIN and k not in JTAG)


def site(rc, rng):
    return f"R{rc[0]}C{rc[1]}{rng.choice('ABCD')}"


def pad_edge(p):
    if p["col"] == 0:
        return "L"
    if p["col"] >= PADMAXC - 1:
        return "R"
    return "T" if p["row"] == 0 else "B"


def on_edge(e, pool=None):
    return [k for k in (pool or USABLE) if pad_edge(pins[k]) == e]


def near(rc, rad):
    """PLC tiles within Chebyshev radius of rc (rc may lie off the PLC grid)."""
    return [t for t in PLC if max(abs(t[0] - rc[0]), abs(t[1] - rc[1])) <= rad]


def nearest(rc, k):
    return sorted(PLC, key=lambda t: (abs(t[0] - rc[0]) + abs(t[1] - rc[1]), t))[:k]


def pad_rc(k):
    p = pins[k]
    return (min(max(p["row"], MINR), MAXR_), min(max(p["col"], MINC), MAXC_))


def clampt(r, c):
    return (min(max(r, MINR), MAXR_), min(max(c, MINC), MAXC_))


def take(pool, rng, n):
    pool = list(pool)
    rng.shuffle(pool)
    return pool[:n]


def emit(out, name, profile, seed, lanes):
    """lane = (kind, ins, outs, sites); kind ff: 1 in/1 out/2 FF; ddr_in: 1 in/2 out/2 FF; ddr_out: 2 in/1 out/2 FF."""
    d = os.path.join(out, name)
    os.makedirs(os.path.join(d, "src"), exist_ok=True)
    ports_in, ports_out, body, lp = [], [], [], [f'LOCATE COMP "clk" SITE "{CLK_PIN}";',
                                                  'IOBUF PORT "clk" IO_TYPE=LVCMOS33;']
    ff = 'FD1S3AX #(.GSR("DISABLED")) %s (.D(%s), .CK(clk), .Q(%s));'
    for i, (kind, ins, outs, sites) in enumerate(lanes):
        di = [f"din_{i}_{j}" for j in range(len(ins))]
        do = [f"dout_{i}_{j}" for j in range(len(outs))]
        ports_in += di
        ports_out += do
        body.append(f"  wire m_{i}_0, m_{i}_1;")
        if kind == "ff":
            body += ["  " + ff % (f"f1_{i}", di[0], f"m_{i}_0"), "  " + ff % (f"f2_{i}", f"m_{i}_0", do[0])]
        elif kind == "ddr_in":
            body += [f"  IDDRXE u_{i} (.D({di[0]}), .SCLK(clk), .RST(1'b0), .Q0(m_{i}_0), .Q1(m_{i}_1));",
                     "  " + ff % (f"f1_{i}", f"m_{i}_0", do[0]), "  " + ff % (f"f2_{i}", f"m_{i}_1", do[1])]
        else:  # ddr_out
            body += ["  " + ff % (f"f1_{i}", di[0], f"m_{i}_0"), "  " + ff % (f"f2_{i}", di[1], f"m_{i}_1"),
                     f"  ODDRXE u_{i} (.D0(m_{i}_0), .D1(m_{i}_1), .SCLK(clk), .RST(1'b0), .Q({do[0]}));"]
        for nm, pn in list(zip(di, ins)) + list(zip(do, outs)):
            lp += [f'LOCATE COMP "{nm}" SITE "{pn}";', f'IOBUF PORT "{nm}" IO_TYPE=LVCMOS33;']
        lp += [f'LOCATE COMP "f1_{i}" SITE "{sites[0]}";', f'LOCATE COMP "f2_{i}" SITE "{sites[1]}";']
    v = ["module top (clk,", "  " + ", ".join(ports_in) + ",", "  " + ", ".join(ports_out) + ");",
         "  input clk;", "  input " + ", ".join(ports_in) + ";", "  output " + ", ".join(ports_out) + ";"]
    open(os.path.join(d, "src", "top.v"), "w").write("\n".join(v + body + ["endmodule"]) + "\n")
    open(os.path.join(d, "placement.lpf"), "w").write("\n".join(lp) + "\n")
    open(os.path.join(d, "design.toml"), "w").write(
        f'top = "top"\npurpose = "coverage2 specimen, profile {profile}"\nprofile = "{profile}"\n'
        f'seed = {seed}\nlanes = {len(lanes)}\n')
    return name


def ff_lanes(ins, outs, s1, s2):
    n = min(len(ins), len(outs), len(s1), len(s2))
    return [("ff", [ins[i]], [outs[i]], (s1[i], s2[i])) for i in range(n)]


def profile_corner(out, log):
    names = []
    corners = {"ul": (MINR, MINC, "T", "L"), "ur": (MINR, MAXC_, "T", "R"),
               "ll": (MAXR_, MINC, "B", "L"), "lr": (MAXR_, MAXC_, "B", "R")}
    for k, (name, (r, c, ea, eb)) in enumerate(corners.items()):
        rng = random.Random(1000 + k)
        corner_pad = (0 if ea == "T" else 12, 0 if eb == "L" else 21)
        dist = lambda p: abs(pins[p]["row"] - corner_pad[0]) + abs(pins[p]["col"] - corner_pad[1])
        pa = sorted(on_edge(ea) + on_edge(eb), key=dist)[:24]
        rng.shuffle(pa)
        n = min(12, len(pa) // 2)
        tiles = near((r, c), 3)
        s = [site(rng.choice(tiles), rng) for _ in range(2 * n)]
        names.append(emit(out, f"corner_{name}", "corner", 1000 + k, ff_lanes(pa[:n], pa[n:2 * n], s[:n], s[n:])))
    return names


def profile_span(out, log, span, axis, tag):
    names = []
    for k in range(4):
        rng = random.Random(2000 + 10 * span + k + (0 if axis == "h" else 500))
        lanes = []
        ins_pool = on_edge("L" if k % 2 == 0 else "R")
        outs_pool = on_edge("R" if k % 2 == 0 else "L") if axis == "h" else on_edge("B" if k % 2 == 0 else "T")
        rng.shuffle(ins_pool)
        rng.shuffle(outs_pool)
        # pairs: f1 at the die edge region, f2 `span` tiles away, same row (h) or same column (v)
        edge_first = [MINC, MAXC_] if axis == "h" else [MINR, MAXR_]
        cand = []
        for r, c in PLC:
            for sgn in (1, -1):
                r2, c2 = (r, c + sgn * span) if axis == "h" else (r + sgn * span, c)
                if (r2, c2) in PLCSET:
                    if (axis == "h" and (c in edge_first or c2 in edge_first)) or \
                       (axis == "v" and (r in edge_first or r2 in edge_first)):
                        cand.append(((r, c), (r2, c2)))
        pairs = take(cand, rng, 14)
        n = min(len(pairs), len(ins_pool), len(outs_pool))
        s1 = [site(p[0], rng) for p in pairs]
        s2 = [site(p[1], rng) for p in pairs]
        lanes = ff_lanes(ins_pool, outs_pool, s1, s2)
        names.append(emit(out, f"span_{tag}_{k}", f"span_{tag}", 2000 + k, lanes[:n]))
    return names


def profile_stub(out, log):
    names = []
    for k in range(4):
        rng = random.Random(3000 + k)
        left = k < 2
        cols = [MINC, MINC + 1] if left else [MAXC_ - 1, MAXC_]
        tiles = [t for t in PLC if t[1] in cols]
        ins = on_edge("L" if left else "R")
        outs = on_edge("L" if left else "R") if k % 2 else on_edge("B" if left else "T")
        rng.shuffle(ins)
        outs = [o for o in outs if o not in ins[:10]]
        rng.shuffle(outs)
        s1 = [site(rng.choice(tiles), rng) for _ in range(16)]
        s2 = [site(rng.choice(tiles), rng) for _ in range(16)]
        names.append(emit(out, f"stub_{'L' if left else 'R'}{k % 2}", "stub", 3000 + k,
                          ff_lanes(ins[:10], outs, s1, s2)))
    return names


OFFSETS = [(0, 0), (1, 0), (0, 1), (-1, 0), (0, -1), (2, 2), (-2, 2), (2, -2), (-2, -2),
           (6, 0), (-6, 0), (0, 6), (0, -6), (0, 12), (0, -12), (6, 6), (-6, -6)]


def profile_radial(out, log):
    names = []
    for k in range(6):
        rng = random.Random(4000 + k)
        p = USABLE[:]
        rng.shuffle(p)
        n = len(p) // 2
        ins, outs = p[:n], p[n:2 * n]
        s1, s2 = [], []
        for pi, po in zip(ins, outs):
            for pad, acc in ((pi, s1), (po, s2)):
                dr, dc = rng.choice(OFFSETS)
                r, c = pad_rc(pad)
                acc.append(site(clampt(r + dr, c + dc), rng))
        names.append(emit(out, f"radial_{k}", "radial", 4000 + k, ff_lanes(ins, outs, s1, s2)))
    return names


def profile_ddr(out, log):
    names = []
    for e in "LRTB":
        for kind in ("ddr_in", "ddr_out"):
            rng = random.Random(5000 + ord(e) + len(kind))
            pe = on_edge(e)
            rng.shuffle(pe)
            other = [x for x in USABLE if x not in pe]
            rng.shuffle(other)
            lanes = []
            for i in range(min(len(pe), 8) if kind == "ddr_in" else min(len(pe), 8)):
                s = [site(clampt(*pad_rc(pe[i])), rng), site(rng.choice(PLC), rng)]
                if kind == "ddr_in":
                    if len(other) < 2:
                        break
                    lanes.append((kind, [pe[i]], [other.pop(), other.pop()], s))
                else:
                    if len(other) < 2:
                        break
                    lanes.append((kind, [other.pop(), other.pop()], [pe[i]], s))
            names.append(emit(out, f"{kind}_{e}", kind, 5000, lanes))
    return names


def profile_turn(out, log):
    """Minimal pairs for the die-edge turnaround rules (#105): FF pairs `span` apart whose near end sits 1 or 2
    tiles from an edge, spans 2/4/5/7 (not the 6/12 of span_*), so every overshoot/tap offset is exercised."""
    names = []
    for axis in "vh":
        for k, span in enumerate((2, 4, 5, 7)):
            rng = random.Random(6000 + 10 * span + (0 if axis == "h" else 500))
            lo, hi = (MINC, MAXC_) if axis == "h" else (MINR, MAXR_)
            cand = []
            for r, c in PLC:
                for sgn in (1, -1):
                    r2, c2 = (r, c + sgn * span) if axis == "h" else (r + sgn * span, c)
                    near_edge = min(abs((c if axis == "h" else r) - e) for e in (lo, hi)) <= 1
                    if (r2, c2) in PLCSET and near_edge:
                        cand.append(((r, c), (r2, c2)))
            pairs = take(cand, rng, 14)
            ins_pool = on_edge("L" if k % 2 == 0 else "R")
            outs_pool = on_edge("R" if k % 2 == 0 else "L") if axis == "h" else on_edge("B" if k % 2 == 0 else "T")
            rng.shuffle(ins_pool)
            rng.shuffle(outs_pool)
            lanes = ff_lanes(ins_pool, outs_pool, [site(p[0], rng) for p in pairs], [site(p[1], rng) for p in pairs])
            names.append(emit(out, f"turn_{axis}{span}", f"turn_{axis}", 6000 + k, lanes))
    return names


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=os.path.join(REPO, "corpus", "machxo2", "coverage2"))
    ap.add_argument("--profile", choices=("coverage2", "turn"), default="coverage2",
                    help="turn -> coverage3 specimens (use --out corpus/machxo2/coverage3)")
    a = ap.parse_args()
    os.makedirs(os.path.join(REPO, "tmp", "logs"), exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", handlers=[
        logging.FileHandler(os.path.join(REPO, "tmp", "logs", "machxo2_coverage_specimens.log")),
        logging.StreamHandler(sys.stdout)])
    log = logging.getLogger("cov2")
    os.makedirs(a.out, exist_ok=True)
    if a.profile == "turn":
        log.info("%d specimens in %s", len(profile_turn(a.out, log)), a.out)
        return
    names = (profile_corner(a.out, log) + profile_span(a.out, log, 6, "h", "h6")
             + profile_span(a.out, log, 12, "h", "h12") + profile_span(a.out, log, 6, "v", "v6")
             + profile_stub(a.out, log) + profile_radial(a.out, log) + profile_ddr(a.out, log))
    log.info("%d specimens in %s", len(names), a.out)


if __name__ == "__main__":
    main()
