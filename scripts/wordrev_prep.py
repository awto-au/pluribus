#!/usr/bin/env python3
"""V07 generic gates (tmp/hal_trial/V07_gates.v, from hal_prep.py) -> ISCAS .bench for WordRev (#245).

WordRev's word_finder accepts only AND/NAND/OR/NOR/NOT/DFF; XOR/XNOR/MUX/ANDNOT/ORNOT and DFF enable/reset
are expanded to those. Writes tmp/wordrev_trial/V07.bench, V07.map.json (bench signal -> netlist net),
V07.words (reference words = SPI register byte lanes, one per line, FF Q signals).
Log: tmp/logs/wordrev_prep.log
"""
import json
import logging
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
HAL = REPO / "tmp/hal_trial"
OUT = REPO / "tmp/wordrev_trial"
SPI_TSV = Path("/mnt/2tb/git/awto-2000/fpga/hantek/aw2/aw2-spi-registers.tsv")  # read only
log = logging.getLogger("wordrev_prep")
INST = re.compile(r"^\s*(HAL_\w+)\s+(\\\S+|\w+)\s*(?:/\*.*?\*/)?\s*\(\s*(.*?)\);", re.S | re.M)
PIN = re.compile(r"\.(\w+)\(\s*(\\\S+(?:\s+\[\d+\])?|[^\s)]+)\s*\)")


def ff_ground_truth():
    """SPI register byte lanes -> list of FF Q net names (from ff_level expects)."""
    import csv
    lanes = {}
    rows = [r for r in csv.reader((l for l in SPI_TSV.open() if not l.startswith("#")), delimiter="\t")]
    hdr = rows[0]
    for r in rows[1:]:
        d = dict(zip(hdr, r))
        try:
            fields = json.loads(d["bit_fields"])
        except ValueError:
            continue
        for f in fields:
            for e in f.get("expect", []):
                if e.get("kind") == "ff_level" and e.get("ffs"):
                    key = f"{d['bank']}_{f.get('addr', d['address'])}_{d['name']}"
                    lanes.setdefault(key, {}).update({int(b): "spec_" + n for b, n in e["ffs"].items()})
    return lanes


def main():
    # --drop-enable: DFF D used as-is (enable/reset ignored) instead of the feedback mux; output V07_noen.*
    drop = "--drop-enable" in sys.argv
    stem = "V07_noen" if drop else "V07"
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                        handlers=[logging.FileHandler(REPO / "tmp/logs/wordrev_prep.log", mode="w"),
                                  logging.StreamHandler()])
    OUT.mkdir(parents=True, exist_ok=True)
    txt = (HAL / "V07_gates.v").read_text()
    body = txt[txt.index(");") + 2:]
    ins, outs = set(), set()
    for m in re.finditer(r"^\s*(input|output)\s+(\\\S+|\w+)\s*;", body, re.M):
        (ins if m.group(1) == "input" else outs).add(m.group(2).lstrip("\\"))
    cells = []
    for m in INST.finditer(body):
        pins = {p: re.sub(r"\s+", "", n.lstrip("\\")) for p, n in PIN.findall(m.group(3))}
        cells.append((m.group(1)[4:], m.group(2).lstrip("\\"), pins))
    log.info("module: %d cells, %d in ports, %d out ports", len(cells), len(ins), len(outs))

    ids, rev = {}, {}

    def sig(net):
        if net not in ids:
            ids[net] = f"s{len(ids)}"
            rev[ids[net]] = net
        return ids[net]

    lines, nfresh = [], [0]
    inv_cache = {}

    def fresh():
        nfresh[0] += 1
        return f"t{nfresh[0]}"

    def emit(op, *a):
        o = fresh()
        lines.append(f"{o} = {op}({', '.join(a)})")
        return o

    def inv(a):
        if a not in inv_cache:
            inv_cache[a] = emit("NOT", a)
        return inv_cache[a]

    consts = set()

    def S(net):
        if net in ("1'b1", "1'b0"):
            consts.add(net)
            return "c1" if net.endswith("1") else "c0"
        return sig(net)

    ffq, driven = {}, set()
    for typ, name, p in cells:
        y = p.get("Y") or p.get("Q")
        if typ.startswith("DFF"):
            q = sig(p["Q"])
            ffq[q] = name
            d, e = S(p["D"]), S(p["E"])
            if e != "c1" and not drop:
                d = emit("OR", emit("AND", d, e), emit("AND", q, inv(e)))
            if "R" in p and not drop:
                d = emit("AND", d, inv(S(p["R"])))
            lines.append(f"{q} = DFF({d})")
            driven.add(q)
            continue
        o = sig(y)
        driven.add(o)
        a = S(p["A"]) if "A" in p else None
        b = S(p["B"]) if "B" in p else None
        if typ in ("AND", "NAND", "OR", "NOR"):
            lines.append(f"{o} = {typ}({a}, {b})")
        elif typ == "NOT":
            lines.append(f"{o} = NOT({a})")
        elif typ == "ANDNOT":
            lines.append(f"{o} = AND({a}, {inv(b)})")
        elif typ == "ORNOT":
            lines.append(f"{o} = OR({a}, {inv(b)})")
        elif typ == "XOR":
            lines.append(f"{o} = OR({emit('AND', a, inv(b))}, {emit('AND', inv(a), b)})")
        elif typ == "XNOR":
            lines.append(f"{o} = OR({emit('AND', a, b)}, {emit('AND', inv(a), inv(b))})")
        elif typ == "MUX":
            s = S(p["S"])
            lines.append(f"{o} = OR({emit('AND', a, inv(s))}, {emit('AND', b, s)})")
        else:
            raise SystemExit(f"unhandled cell type {typ}")
    used = set(re.findall(r"\b[st]\d+\b|\bc[01]\b", "\n".join(l.split("=", 1)[1] for l in lines)))
    primary = sorted(s for s in (used - driven) if s in rev or s in ("c1", "c0"))
    out_sigs = sorted(ids[n] for n in outs if n in ids and ids[n] in driven)
    dangling = sorted(s for s in driven if s not in used and s not in out_sigs)
    head = [f"INPUT({s})" for s in primary] + [f"OUTPUT({s})" for s in out_sigs + dangling]
    (OUT / f"{stem}.bench").write_text("\n".join(head + lines) + "\n")
    json.dump({"sig": rev, "ff": {q: n for q, n in ffq.items()}}, open(OUT / f"{stem}.map.json", "w"))
    log.info("bench: %d inputs, %d outputs (%d dangling), %d assignments, %d FFs",
             len(primary), len(out_sigs) + len(dangling), len(dangling), len(lines), len(ffq))

    lanes = ff_ground_truth()
    net2sig = ids
    words, missing = {}, 0
    for k, bits in lanes.items():
        w = [net2sig[n] for _, n in sorted(bits.items()) if n in net2sig and net2sig[n] in ffq]
        missing += len(bits) - len(w)
        if len(w) >= 2:
            words[k] = w
    (OUT / f"{stem}.words").write_text("\n".join(" ".join(w) for w in words.values()) + "\n")
    json.dump({k: [rev[s] for s in w] for k, w in words.items()}, open(OUT / f"{stem}.truth.json", "w"), indent=1)
    log.info("reference words: %d lanes (%d bits unresolved to FFs)", len(words), missing)


if __name__ == "__main__":
    main()
