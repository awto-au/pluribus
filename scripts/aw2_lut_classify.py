#!/usr/bin/env python3.15t
"""Classify missing/extra LUT INITs of an aw2 Diamond rebuild by root cause (#135).

    python3.15t scripts/aw2_lut_classify.py --orig tmp/v7/FPGA_V07.bin.config --work tmp/rt/V07

Needs <work>/fuzz.v, impl1/fuzz_impl1.ncd, new.config (aw2_roundtrip.py output).
Classes: CCU2D instances Diamond removed (instance names survive in the NCD, so the
words are exact), plain LUTs identified by their F net name, remainder by canonical deficit.
Lifted coordinates: tile column = lifted c + 1.  Log: tmp/logs/aw2_lut_classify.log.
"""
import argparse
import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))
import compare_config as C  # noqa: E402
import diamond_oracle_parse as P  # noqa: E402
from diamond_roundtrip import canonical_lut  # noqa: E402

NCDREAD_TIMEOUT_S = 60   # ncdread on a 600-comp NCD takes ~1 s; 60x margin is for a loaded box


def words(cfg):
    t = C.parse_config(cfg)
    return t, {(tn, k): v for tn, td in t.items() if tn != "_meta"
               for k, v in td.words.items() if "INIT" in k}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--orig", required=True)
    ap.add_argument("--work", required=True)
    a = ap.parse_args()
    work = Path(a.work)
    import machxo2_diamond_oracle as M
    d, env = M.diamond_env()
    txt = work / "ncdread.txt"
    subprocess.run([os.path.join(d, "ispfpga", "bin", "lin64", "ncdread"), "-o", str(txt),
                    str(work / "impl1" / "fuzz_impl1.ncd")], env=env, check=True,
                   capture_output=True, timeout=NCDREAD_TIMEOUT_S)
    ncd = P.parse_ncdread(txt.read_text())
    ot, ow = words(a.orig)
    nt, nw = words(str(work / "new.config"))
    co = Counter(canonical_lut(v) for v in ow.values())
    cn = Counter(canonical_lut(v) for v in nw.values())
    deficit = Counter({c: co[c] - cn[c] for c in co if co[c] > cn[c]})
    extra = Counter({c: cn[c] - co[c] for c in cn if cn[c] > co[c]})
    matched = sum(min(co[c], cn[c]) for c in co)
    nm, ne = sum(deficit.values()), sum(extra.values())
    print(f"LUT INIT matched {matched} / ({matched} + {nm} missing + {ne} extra + 0 wrong) "
          f"= {100 * matched / (matched + nm + ne):.2f}%")

    # CCU2D instances: lifted vs placed
    fz = (work / "fuzz.v").read_text()
    inst = {m.group(1): (m.group(2), m.group(3), m.group(4).upper()) for m in re.finditer(
        r"CCU2D #\(.*?\) (ccu2_r(\d+)c(\d+)_(\w)_ccu2) ", fz)
        for m in [re.match(r"(.*)", m.group(0)) and
                  re.search(r"(ccu2_r(\d+)c(\d+)_(\w)_ccu2) ", m.group(0))]}
    placed = {x["prims"]["CCU2"]: x["site"] for x in ncd["comps"] if "CCU2" in x["prims"] and x["site"]}
    removed = [n for n in inst if n not in placed]
    rw = Counter()
    for n in removed:
        r, c, sl = inst[n]
        for k in (0, 1):
            v = ow.get((f"R{r}C{int(c) + 1}", f"SLICE{sl}.K{k}.INIT"))
            if v is not None:
                rw[canonical_lut(v)] += 1
    mism = 0
    for n, s in placed.items():
        r, c, sl = inst[n]
        m = re.match(r"R(\d+)C(\d+)([A-D])", s)
        for k in (0, 1):
            ov = ow.get((f"R{r}C{int(c) + 1}", f"SLICE{sl}.K{k}.INIT"))
            nv = nw.get((f"R{m.group(1)}C{m.group(2)}", f"SLICE{m.group(3)}.K{k}.INIT"))
            if ov is not None and (nv is None or canonical_lut(ov) != canonical_lut(nv)):
                mism += 1
    print(f"CCU2D instances lifted {len(inst)}, placed {len(placed)}, removed by Diamond {len(removed)}"
          f" ({sum(rw.values())} INIT words); placed halves with differing INIT: {mism}")
    expl = sum(min(deficit[c], rw[c]) for c in rw)
    print(f"missing explained by removed CCU2D chains: {expl}")

    # plain LUTs identified by F net name
    same = differ = unident = 0
    for x in ncd["comps"]:
        if not x["name"].startswith("SLICE_") or {"CCU2", "DPRAM"} & set(x["prims"]):
            continue
        ms = re.match(r"R(\d+)C(\d+)([A-D])", x["site"])
        for k in (0, 1):
            if f"K{k}" not in x["prims"]:
                continue
            m = re.search(r"(?:lut|spec_\w+?)_r(\d+)c(\d+)_([A-D])k([01])$", x["pins"].get(f"F{k}", ""))
            if not m:
                unident += 1
                continue
            ov = ow.get((f"R{m.group(1)}C{int(m.group(2)) + 1}", f"SLICE{m.group(3)}.K{m.group(4)}.INIT"))
            nv = nw.get((f"R{ms.group(1)}C{ms.group(2)}", f"SLICE{ms.group(3)}.K{k}.INIT"))
            if ov is None or (nv is not None and canonical_lut(ov) == canonical_lut(nv)):
                same += 1
            else:
                differ += 1
    print(f"plain LUTs identified by F net: same {same}, differ {differ}; F net unnamed {unident}")
    rest = deficit - rw
    print(f"remaining missing {sum(rest.values())}: zero-INIT {rest[0]}, other {sum(rest.values()) - rest[0]}")
    print("top remaining canon:", [(f"{c:04x}", n) for c, n in rest.most_common(8)])
    print("extra canon:", [(f"{c:04x}", n) for c, n in extra.most_common(12)])


if __name__ == "__main__":
    main()
