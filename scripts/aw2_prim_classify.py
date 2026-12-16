#!/usr/bin/env python3.15t
"""Classify the residual of an aw2 primitive-flow Diamond rebuild (#135): zero-INIT LUT words,
extra GATE LUT4s (MUX21), and register SD differences, per cell.

    python3.15t scripts/aw2_prim_classify.py --orig tmp/v7/FPGA_V07.bin.config --work tmp/rt/V07_prim

Needs <work>/ncdread.txt (written by aw2_lut_classify.py), fuzz.v, new.config.  Log: tmp/logs/aw2_prim_classify.log.
Cell names: lifted rRcC = tile R<r>C<c+1>.
"""
import argparse
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))
import diamond_oracle_parse as P  # noqa: E402


def slices(path):
    out, tile = defaultdict(dict), None
    for ln in Path(path).read_text().splitlines():
        if ln.startswith(".tile"):
            tile = ln.split()[1].split(":")[0]
        m = re.match(r"(?:word|enum): SLICE([A-D])\.(\S+) (\S+)", ln)
        if m and tile:
            out[(tile, m.group(1))][m.group(2)] = m.group(3)
    return out


def zero(d, k):
    v = d.get(k + ".INIT")
    return v is not None and set(v) == {"0"}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--orig", required=True)
    ap.add_argument("--work", required=True)
    a = ap.parse_args()
    work = Path(a.work)
    out = []
    pr = lambda s="": (print(s), out.append(s))  # noqa: E731
    o, n = slices(a.orig), slices(work / "new.config")
    ncd = P.parse_ncdread((work / "ncdread.txt").read_text())
    ff, comps = {}, {}
    for x in ncd["comps"]:
        if x["name"].startswith("SLICE_"):
            comps[x["site"]] = x
            sd = dict(re.findall(r"REG(\d)::::SD=(\d)", x["config"]))
            for k, v in x["prims"].items():
                if k.startswith("REG"):
                    ff[v] = (x, sd.get(k[3], "1"), k)

    def sig(d):
        k = lambda s: "abs" if d.get(s + ".INIT") is None else ("Z" if zero(d, s) else "L")  # noqa: E731
        return (k("K0"), k("K1"), d.get("REG0.SD", "-"), d.get("REG1.SD", "-"), d.get("MODE", "-"))
    co, cn = Counter(sig(d) for d in o.values()), Counter(sig(d) for d in n.values())
    zo = sum(zero(d, k) for d in o.values() for k in ("K0", "K1"))
    zn = sum(zero(d, k) for d in n.values() for k in ("K0", "K1"))
    pr(f"slices orig {len(o)} new {len(n)}; zero-INIT words orig {zo} new {zn}")
    pr("slice signatures (K0, K1, REG0.SD, REG1.SD, MODE) that differ:")
    for s in sorted(set(co) | set(cn)):
        if co[s] != cn[s]:
            pr(f"  {s} orig {co[s]} new {cn[s]}")

    pr("\nREG-only orig slices (both LUT words zero) whose FFs are not together and LUT-less in the rebuild:")
    for (t, s), d in sorted(o.items()):
        m = re.match(r"R(\d+)C(\d+)", t)
        if d.get("MODE") or not (zero(d, "K0") and zero(d, "K1")) or not m:
            continue
        regs = [i for i in (0, 1) if f"REG{i}.REGSET" in d]
        xs = [ff.get(f"u_ff_r{m.group(1)}c{int(m.group(2)) - 1}_{s}{i}") for i in regs]
        if None in xs or not xs:
            continue
        luts = [v for x in xs for kk, v in x[0]["prims"].items() if kk.startswith("K")]
        if len({x[0]["site"] for x in xs}) > 1 or luts:
            pr(f"  {t}{s} -> " + ", ".join(f"{x[0]['site']}{'+LUT' if any(k.startswith('K') for k in x[0]['prims']) else ''}"
                                             for x in xs))

    pr("\nregister SD differences (orig -> rebuild):")
    for (t, s), d in sorted(o.items()):
        m = re.match(r"R(\d+)C(\d+)", t)
        for i in (0, 1):
            if m and f"REG{i}.REGSET" in d:
                nm = f"u_ff_r{m.group(1)}c{int(m.group(2)) - 1}_{s}{i}"
                x, sd, k = ff[nm]
                if sd != d.get(f"REG{i}.SD", "1"):
                    pr(f"  {nm} tile {t}{s} mode {d.get('MODE', 'LOGIC')}: SD {d.get(f'REG{i}.SD', '1')} -> {sd}, "
                       f"rebuilt at {x['site']}")

    pr("\nextra GATE LUT4s (generic MUX21 or other synthesis-created cells):")
    for site, x in sorted(comps.items()):
        for k, v in x["prims"].items():
            if k.startswith("K") and re.fullmatch(r"i\d+/GATE", v):
                pr(f"  {v} at {site}")
    log = REPO / "tmp" / "logs" / "aw2_prim_classify.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("\n".join(out) + "\n")


if __name__ == "__main__":
    main()
