#!/usr/bin/env python3.15t
"""Structural register correspondence A<->B of the cut netlists (#135): partition refinement (bisimulation).

Gate-level (yosys techmap) netlists A and B; a register's class = hash(type, init, classes/cones of D, CLK, EN, SRST).
Refined to a fixpoint; classes holding registers of both sides are a proved correspondence (same cone over matched
state, same init).  Output cone signatures equal in A and B => outputs proved equal (sufficient, not necessary).
"""
import json
import sys
from collections import defaultdict

COMM = {"$_AND_", "$_OR_", "$_XOR_", "$_NAND_", "$_NOR_", "$_XNOR_"}
SEQ = ("$_DFF", "$_SDFF", "$_DLATCH", "$_ALDFF", "$_DFFSR")


def load(path):
    m = json.load(open(path))["modules"]["aw2"]
    init = {}
    for nn, v in m["netnames"].items():
        iv = v["attributes"].get("init")
        if iv:
            for b, ch in zip(v["bits"], reversed(iv)):
                if isinstance(b, int):
                    init[b] = ch
    cells, drv = {}, {}
    for n, c in m["cells"].items():
        if c["type"] == "$scopeinfo":
            continue
        cells[n] = c
        for p, d in c["port_directions"].items():
            if d == "output":
                for i, b in enumerate(c["connections"][p]):
                    drv[b] = (n, p)
    ports = {n: p for n, p in m["ports"].items()}
    names = {}
    pin = {}
    for pn, pv in ports.items():
        for i, b in enumerate(pv["bits"]):
            if isinstance(b, int):
                pin[b] = f"{pn}[{i}]"
    for nn, v in m["netnames"].items():
        for i, b in enumerate(v["bits"]):
            if isinstance(b, int) and (b not in names or not nn.startswith("$")):
                if b not in names or names[b].startswith("$"):
                    names[b] = f"{nn}[{i}]" if len(v["bits"]) > 1 else nn
    names.update(pin)
    return {"cells": cells, "drv": drv, "ports": ports, "init": init, "names": names}


def is_seq(t):
    return t.startswith(SEQ)


NBITS = 2048
MASK = (1 << NBITS) - 1


def _rv(key):
    import hashlib
    import random
    return random.Random(hashlib.sha256(repr(key).encode()).digest()).getrandbits(NBITS)


def gate(t, v):
    g = {"$_AND_": lambda a, b: a & b, "$_OR_": lambda a, b: a | b, "$_XOR_": lambda a, b: a ^ b,
         "$_NAND_": lambda a, b: ~(a & b) & MASK, "$_NOR_": lambda a, b: ~(a | b) & MASK,
         "$_XNOR_": lambda a, b: ~(a ^ b) & MASK}
    if t in g:
        return g[t](v["A"], v["B"])
    if t == "$_NOT_":
        return ~v["A"] & MASK
    if t == "$_MUX_":
        return (v["A"] & ~v["S"] | v["B"] & v["S"]) & MASK
    raise SystemExit(f"unmodelled gate {t}")


def simulate(d, leaf):
    """{bit: vector} for every bit reachable; leaf(bit_kind, ...) supplies undriven bits and register Q."""
    val = {}

    def get(b):
        if b in val:
            return val[b]
        stack = [b]
        while stack:
            x = stack[-1]
            if x in val:
                stack.pop()
                continue
            if x in ("0", 0) and not isinstance(x, int):
                pass
            if not isinstance(x, int):
                val[x] = MASK if x == "1" else (0 if x == "0" else _rv(("x", x)))
                stack.pop()
                continue
            if x not in d["drv"]:
                val[x] = _rv(("in", d["names"].get(x, x)))
                stack.pop()
                continue
            n, p = d["drv"][x]
            c = d["cells"][n]
            if is_seq(c["type"]):
                val[x] = leaf(n)
                stack.pop()
                continue
            ins = {pp: c["connections"][pp][0] for pp, dd in c["port_directions"].items() if dd == "input"}
            pend = [y for y in ins.values() if y not in val]
            if pend:
                stack.extend(pend)
                continue
            val[x] = gate(c["type"], {k: val[y] for k, y in ins.items()})
            stack.pop()
        return val[b]
    return get


def analyse(A, B, rounds=100):
    side = {"A": A, "B": B}
    regs = {s: [n for n, c in d["cells"].items() if is_seq(c["type"])] for s, d in side.items()}
    ids = {}
    cls = {s: {} for s in side}
    for s, d in side.items():
        for n in regs[s]:
            c = d["cells"][n]
            cls[s][n] = ids.setdefault(("r0", c["type"], d["init"].get(c["connections"]["Q"][0], "x")), len(ids))
    for it in range(rounds):
        new = {s: {} for s in side}
        for s, d in side.items():
            get = simulate(d, lambda n, s=s: _rv(("cls", cls[s][n])))
            for n in regs[s]:
                c = d["cells"][n]
                sig = [cls[s][n]] + [get(x) for pp, dd in sorted(c["port_directions"].items()) if dd == "input"
                                     for x in c["connections"][pp]]
                new[s][n] = ids.setdefault(("r", tuple(sig)), len(ids))
        ncls = len(set(new["A"].values()) | set(new["B"].values()))
        old = len(set(cls["A"].values()) | set(cls["B"].values()))
        cls = new
        if ncls == old:
            break
    return cls, regs, side, it


def matched_classes(cls):
    both = defaultdict(lambda: {"A": [], "B": []})
    for s in "AB":
        for n, c in cls[s].items():
            both[c][s].append(n)
    return both, {c for c, x in both.items() if x["A"] and x["B"]}


def write_cut(src_json, out_json, side, cls, both, matched, mode):
    """Matched registers -> shared free input ports `corr_<class>`; `obl` mode keeps only the proof obligations
    (D/C/E/R of every matched register equal A vs B) as outputs, `out` mode only the real outputs."""
    j = json.load(open(src_json))
    m = j["modules"]["aw2"]
    first_q = {}
    for n, c in m["cells"].items():
        k = cls[side].get(n)
        if k in matched and both[k][side][0] == n:
            first_q[k] = c["connections"]["Q"][0]
    obl = defaultdict(dict)
    for n, c in list(m["cells"].items()):
        k = cls[side].get(n)
        if k not in matched:
            continue
        idx = both[k][side].index(n)
        q = c["connections"]["Q"][0]
        del m["cells"][n]
        if idx == 0:
            m["ports"][f"corr_{k}"] = {"direction": "input", "bits": [q]}
        else:
            m["cells"][f"corr_buf_{k}_{idx}"] = {"hide_name": 0, "type": "$_BUF_", "parameters": {}, "attributes": {},
                                                 "port_directions": {"A": "input", "Y": "output"},
                                                 "connections": {"A": [first_q[k]], "Y": [q]}}
        for pp, dd in c["port_directions"].items():
            if dd == "input":
                obl[k][(idx, pp)] = c["connections"][pp][0]
    if mode == "obl":
        for pn in [p for p, v in m["ports"].items() if v["direction"] != "input"]:
            del m["ports"][pn]
        for k, dct in obl.items():
            n_ = len(both[k][side])
            nmax = max(len(both[k]["A"]), len(both[k]["B"]))
            for jx in range(nmax):
                for pp in {pp for (_i, pp) in dct}:
                    m["ports"][f"obl_{k}_{jx}_{pp}"] = {"direction": "output", "bits": [dct[(min(jx, n_ - 1), pp)]]}
    json.dump(j, open(out_json, "w"))
    return sum(len(v) for v in obl.values())


def merged_miter(a_json, b_cut_json, out_json, cls, both, matched, outs=None, skip=()):
    """One module: A in full, B with every matched register replaced by A's register of the same class (shared state);
    shared inputs tied; single output `diff` = OR of (A_out xor B_out) over `outs` (default every output bit)."""
    ja, jb = json.load(open(a_json)), json.load(open(b_cut_json))
    ma, mb = ja["modules"]["aw2"], jb["modules"]["aw2"]
    off = 1 + max(b for c in ma["cells"].values() for v in c["connections"].values() for b in v if isinstance(b, int))
    off = max(off, 1 + max(b for pv in ma["ports"].values() for b in pv["bits"] if isinstance(b, int)))
    qa = {}
    for n, c in ma["cells"].items():
        k = cls["A"].get(n)
        if k in matched and both[k]["A"][0] == n:
            qa[k] = c["connections"]["Q"][0]
    driven = {b for c in ma["cells"].values() for p, d in c["port_directions"].items() if d == "output"
              for b in c["connections"][p]}
    remap = {}
    free_io = set()
    for pn, pv in mb["ports"].items():
        if pv["direction"] == "inout" and not any(b in driven for b in ma["ports"][pn]["bits"]):
            free_io.add(pn)                      # undriven pad net = external input, shared
            for i, bb in enumerate(pv["bits"]):
                remap[bb] = ma["ports"][pn]["bits"][i]
            ma["ports"][pn] = dict(ma["ports"][pn], direction="input")
        if pv["direction"] == "input":
            for i, bb in enumerate(pv["bits"]):
                if pn.startswith("corr_"):
                    remap[bb] = qa[int(pn[5:])]
                else:
                    remap[bb] = ma["ports"][pn]["bits"][i]
    def rb(b):
        return b if not isinstance(b, int) else remap.get(b, b + off)
    for n, c in mb["cells"].items():
        ma["cells"]["B_" + n] = dict(c, connections={k: [rb(x) for x in v] for k, v in c["connections"].items()})
    for nn, v in mb["netnames"].items():
        ma["netnames"]["B_" + nn] = dict(v, bits=[rb(x) for x in v["bits"]])
    nxt = [off + 1 + max((b for v in mb["netnames"].values() for b in v["bits"] if isinstance(b, int)), default=0)]
    def fresh():
        nxt[0] += 1
        return nxt[0]
    diffs = []
    for pn, pv in sorted(mb["ports"].items()):
        if pv["direction"] == "input" or pn in free_io or pn.startswith(tuple(skip)) or (outs and not any(pn.startswith(o) for o in outs)):
            continue
        for i, bb in enumerate(pv["bits"]):
            x = fresh()
            ma["cells"][f"diffx_{pn}_{i}"] = {"hide_name": 0, "type": "$_XOR_", "parameters": {}, "attributes": {},
                "port_directions": {"A": "input", "B": "input", "Y": "output"},
                "connections": {"A": [ma["ports"][pn]["bits"][i]], "B": [rb(bb)], "Y": [x]}}
            diffs.append(x)
    acc = diffs[0]
    for d in diffs[1:]:
        y = fresh()
        ma["cells"][f"diffo_{y}"] = {"hide_name": 0, "type": "$_OR_", "parameters": {}, "attributes": {},
            "port_directions": {"A": "input", "B": "input", "Y": "output"}, "connections": {"A": [acc], "B": [d], "Y": [y]}}
        acc = y
    for pn in [p for p, v in ma["ports"].items() if v["direction"] != "input"]:
        del ma["ports"][pn]
    ma["ports"]["diff"] = {"direction": "output", "bits": [acc]}
    json.dump(ja, open(out_json, "w"))
    return len(diffs)


def main():
    A, B = load(sys.argv[1]), load(sys.argv[2])
    cls, regs, side, it = analyse(A, B)
    byc = defaultdict(lambda: {"A": [], "B": []})
    for s in "AB":
        for n, c in cls[s].items():
            byc[c][s].append(n)
    both = sum(1 for v in byc.values() if v["A"] and v["B"])
    print(f"rounds={it+1} regs A={len(regs['A'])} B={len(regs['B'])} classes={len(byc)} both-sided={both}")
    ua = [n for v in byc.values() if not v["B"] for n in v["A"]]
    ub = [n for v in byc.values() if not v["A"] for n in v["B"]]
    print("A unmatched", len(ua), [side["A"]["names"].get(side["A"]["cells"][n]["connections"]["Q"][0], n) for n in ua][:60])
    print("B unmatched", len(ub), [side["B"]["names"].get(side["B"]["cells"][n]["connections"]["Q"][0], n) for n in ub][:60])
    imb = [(len(v["A"]), len(v["B"])) for v in byc.values() if v["A"] and v["B"] and len(v["A"]) != len(v["B"])]
    print("count-imbalanced classes", len(imb), imb[:20])


if __name__ == "__main__":
    main()
