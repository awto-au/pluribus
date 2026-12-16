#!/usr/bin/env python3.15t
"""Cell-present vs cell-absent Diamond twin builds (MachXO2): is DCCA / ECLKSYNCA visible in the bitstream?

    python3.15t scripts/machxo2_cell_twins.py [--only NAME ...] [--rebuild] [--record]
    --record: proof JSON rows + twin-identity evidence (PLURIBUS_SQLITE_PATH set; builds registered by corpus_register.py)

Each specimen's RTL is copied with the cell replaced by an assign; same LPF.  Compares the two
.bit files byte-wise (the 4 header-timestamp bytes are the only expected difference).
Work dir corpus/machxo2/twins/cell/<name>/ (sources tracked, outputs gitignored); log tmp/logs/machxo2_cell_twins.log;
result tmp/twins/result.json (#216, #206, #232).
"""
import argparse
import os
import json
import re
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import efb_oracle  # noqa: E402
import native_config  # noqa: E402
import toolchain  # noqa: E402
import machxo2_eclk_shapes as eclk_shapes  # noqa: E402
import machxo2_twin_common as TC  # noqa: E402

os.environ.setdefault("TRELLIS_DBROOT", toolchain.trellis_dbroot())

LOG = REPO / "tmp" / "logs" / "machxo2_cell_twins.log"
MAIN = Path("/mnt/2tb/git/pluribus")
# name: (source dir, rtl path inside it, bit path inside it)
SPECS = {
    "old_dcca": (MAIN / "diamond-fuzz/targets/dcca", "fuzz.v", "impl1/fuzz_impl1.bit"),
    "old_eclksynca": (MAIN / "diamond-fuzz/targets/eclksynca", "fuzz.v", "impl1/fuzz_impl1.bit"),
    "old_eclksynca_stop0": (MAIN / "diamond-fuzz/targets/eclksynca_stop0", "fuzz.v", "impl1/fuzz_impl1.bit"),
    "g2_ecs_sync": (MAIN / "corpus/machxo2/globals2/ecs_sync", "src/top.v", "impl1/fuzz_impl1.bit"),
    "c6_dll_eclk": (MAIN / "corpus/machxo2/coverage6/dll_eclk", "src/top.v", "impl1/fuzz_impl1.bit"),
    "c6_dll_eclkclk_p86": (MAIN / "corpus/machxo2/coverage6/dll_eclkclk_p86", "src/top.v", "impl1/fuzz_impl1.bit"),
    "c6_dll_eclkclk_p88": (MAIN / "corpus/machxo2/coverage6/dll_eclkclk_p88", "src/top.v", "impl1/fuzz_impl1.bit"),
}
C8 = MAIN / "corpus/machxo2/coverage8"
for _d in sorted(C8.glob("cdiv_*")):    # 20 cdiv_* designs: every one is twinned, not inferred from a sibling (#216)
    SPECS["c8_" + _d.name] = (_d, "src/top.v", "impl1/fuzz_impl1.bit")
C10 = MAIN / "corpus/machxo2/coverage10"
for _d in sorted(C10.glob("clkm_*")):   # clkm_* with an ECLKSYNCA -> CLKDIVC chain (1 or 2 cells, all removed in the twin)
    if "ECLKSYNCA" in (_d / "src/top.v").read_text():
        SPECS["c10_" + _d.name] = (_d, "src/top.v", "impl1/fuzz_impl1.bit")
ISO = MAIN / "corpus/machxo2/eclkiso"
for _d in sorted(ISO.glob("eclkiso_*")):   # isolated single-chain specimens (#216): the shape proofs
    SPECS["iso_" + _d.name] = (_d, "src/top.v", "impl1/fuzz_impl1.bit")
ISO2 = MAIN / "corpus/machxo2/eclkiso2"
for _d in sorted(ISO2.glob("iso2_*")):   # ECLKSYNCA -> CLKDIVC + FF/DQSDLLC.CLK specimens (#216 lever: CLKDIVC pins the twin on ECLKI)
    SPECS["iso2_" + _d.name[5:]] = (_d, "src/top.v", "impl1/fuzz_impl1.bit")
# name -> (scorer set = out-dir basename, design); proof rows are keyed by this
SETINFO = {n: ("coverage8", n[3:]) for n in SPECS if n.startswith("c8_")}
SETINFO.update({n: ("coverage10", n[4:]) for n in SPECS if n.startswith("c10_")})
SETINFO.update({n: ("eclkiso", n[4:]) for n in SPECS if n.startswith("iso_")})
SETINFO.update({n: ("eclkiso2", n[5:]) for n in SPECS if n.startswith("iso2_")})
SETINFO.update({"old_dcca": ("diamond-fuzz", "dcca"), "old_eclksynca": ("diamond-fuzz", "eclksynca"),
                "old_eclksynca_stop0": ("diamond-fuzz", "eclksynca_stop0"), "g2_ecs_sync": ("globals2", "ecs_sync"),
                "c6_dll_eclk": ("coverage6", "dll_eclk"), "c6_dll_eclkclk_p86": ("coverage6", "dll_eclkclk_p86"),
                "c6_dll_eclkclk_p88": ("coverage6", "dll_eclkclk_p88")})
PROOFS = REPO / "tests" / "baselines" / "machxo2_cell_twin_proofs.json"
# a twin proves "cell not in bitstream" only if the .bit differs in the ASCII header (Date: stamp) alone;
# the header ends at the 0xBDB3 preamble
LPF_EXTRA = {"old_dcca": 'USE PRIMARY NET "clk_c";'}
ECS = re.compile(r"ECLKSYNCA\s+\w+\s*\(\s*\.ECLKI\((\w+)\)\s*,\s*\.STOP\([^)]*\)\s*,\s*\.ECLKO\((\w+)\)\s*\)\s*;")
DCC = re.compile(r"DCCA\s+\w+\s*\(\s*\.CLKI\((\w+)\)\s*,\s*\.CE\([^)]*\)\s*,\s*\.CLKO\((\w+)\)\s*\)\s*;")


def log(msg):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a") as fh:
        fh.write(msg + "\n")
    print(msg, flush=True)


class _L:   # heavy_guard logger shim
    info = staticmethod(lambda fmt, *a: log(fmt % a))


def build(name, rebuild):
    src, rtl, bit = SPECS[name]
    if not (src / bit).exists():
        log(f"{name}: cell build has no .bit ({src / bit}); skipped")
        return None
    w = TC.twin_dir("cell", name)
    if w.exists() and rebuild:
        shutil.rmtree(w)
    if not w.exists():
        w.mkdir(parents=True)
        for f in ("fuzz.ldf", "fuzz.lpf", "run.tcl"):
            if (src / f).exists():
                shutil.copy(src / f, w / f)
        (w / "src").mkdir()
        txt = (src / rtl).read_text()
        new, n1 = ECS.subn(r"assign \2 = \1;", txt)
        new, n2 = DCC.subn(r"assign \2 = \1;", new)
        if n1 + n2 != (txt.count("ECLKSYNCA ") + txt.count("DCCA ")) or not n1 + n2 or (n1 + n2 > 1 and not name.startswith("c10_")):
            sys.exit(f"{name}: cell replace count {n1 + n2} does not cover every cell")
        if name.startswith(("iso_", "iso2_")):    # the removed cell's LOCATE has no comp in the twin
            tcl = w / "run.tcl"
            tcl.write_text("".join(ln for ln in tcl.read_text().splitlines(True) if 'LOCATE COMP "ue0"' not in ln))
        if name in LPF_EXTRA:    # no cell: ask for the same global net by preference
            lpf = w / "fuzz.lpf"
            lpf.write_text(lpf.read_text().rstrip("\n") + "\n" + LPF_EXTRA[name] + "\n")
        (w / rtl).parent.mkdir(exist_ok=True)
        (w / rtl).write_text(new)
        TC.write_design_toml(w, f"cell twin of {SETINFO[name][0]}/{SETINFO[name][1]}: cells replaced by assign, same LPF (#232)")
    twin_bit = w / bit
    if not twin_bit.exists():
        ok, el, detail = efb_oracle.run_diamond(w, _L)
        log(f"{name}: twin build ok={ok} {el:.0f}s {detail}")
        if not ok:
            return None
    ident = TC.identity(src / bit, twin_bit)
    a, b = (src / bit).read_bytes(), twin_bit.read_bytes()
    diff = [i for i in range(min(len(a), len(b))) if a[i] != b[i]]
    cfg = {}
    for tag, bp in (("cell", src / bit), ("twin", twin_bit)):
        text, _pb, _bram = native_config.config_from_file(str(bp), device="LCMXO2-1200", db_root=os.environ["TRELLIS_DBROOT"])
        cfg[tag] = [ln for ln in text.splitlines() if not ln.startswith(".") or True]
    only_cell = sorted(set(cfg["cell"]) - set(cfg["twin"]))
    only_twin = sorted(set(cfg["twin"]) - set(cfg["cell"]))
    return {"config_identical": cfg["cell"] == cfg["twin"], "config_only_cell": only_cell[:30], "config_only_twin": only_twin[:30],
            "header_end": a.find(b"\xbd\xb3"), "len_cell": len(a), "len_twin": len(b), "differing_bytes": diff[:40], "n_diff": len(diff), "ident": ident}


def fused_pairs(name):
    """Fused MISMATCH/UNDECIDABLE net pairs of the cell design, from its compare.json (one pair per removed cell)."""
    st, design = SETINFO[name]
    if st == "eclkiso":
        return [tuple(sorted(c["pair"])) for c in sorted(_chains(name).values(), key=lambda c: c["pair"])]
    cj = MAIN / "corpus/machxo2" / st / design / "compare.json"
    return sorted({tuple(sorted([n["net"], *n.get("merged_with", [])])) for n in json.loads(cj.read_text())["nets"]
                   if n["verdict"] in ("MISMATCH", "UNDECIDABLE")})


def _chains(name):
    st, design = SETINFO[name]
    return eclk_shapes.chains(json.loads((SPECS[name][0] / "oracle.json").read_text()))


def record(name, res):
    """Twin-identity evidence for name; add/replace the proof row (with evidence_id) when the twin proves the bitstream identical."""
    if not res:
        log(f"{name}: no build, nothing recorded")
        return
    ok = bool(res["config_identical"] and res["len_cell"] == res["len_twin"]
              and res["header_end"] > 0 and all(i < res["header_end"] for i in res["differing_bytes"]) and res["n_diff"] == len(res["differing_bytes"]))
    st, design = SETINFO[name]
    with TC.engine_conn() as conn:
        eid = TC.record_pair(conn, f"{st}/{design}|{name}", f"{PROOFS.relative_to(REPO)}:{st}/{design}", "scripts/machxo2_cell_twins.py",
                             f"{st}/{design}", f"twins/cell/{name}", {**res["ident"], "identical": ok},
                             {"pair": "cell vs twin (cells replaced by assign)", "twin": name})
    log(f"{name}: evidence {eid} identical={ok}")
    if not ok:
        log(f"{name}: NOT proven (no proof row)")
        return
    rows = json.loads(PROOFS.read_text())["proofs"] if PROOFS.exists() else []
    rows = [r for r in rows if (r["set"], r["design"]) != (st, design)]
    rows.append({"set": st, "design": design, "cell": "DCCA" if name == "old_dcca" else "ECLKSYNCA",
                 "nets": [x for pr in fused_pairs(name) for x in pr], "pairs": [list(pr) for pr in fused_pairs(name)],
                 "n_cells": len(fused_pairs(name)), "twin": "cell replaced by assign, same LPF",
                 "config_identical": True, "n_bytes_differ": res["n_diff"], "differing_bytes": res["differing_bytes"],
                 "evidence_id": eid, "date": "2026-12-16"})
    if st == "eclkiso":    # shape proof: applies to any design chain with exactly this footprint (scorer, #216)
        rows[-1]["shape_proof"] = True
        rows[-1]["chains"] = [{k: v for k, v in c.items() if k != "pair"} for c in _chains(name).values()]
    rows.sort(key=lambda r: (r["set"], r["design"]))
    PROOFS.parent.mkdir(exist_ok=True)
    PROOFS.write_text(json.dumps({"_doc": "scripts/machxo2_cell_twins.py --record; read by machxo2_oracle_compare.py (#216)",
                                  "proofs": rows}, indent=1) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--rebuild", action="store_true")
    ap.add_argument("--record", action="store_true", help="write proof rows to " + str(PROOFS.relative_to(REPO)))
    a = ap.parse_args()
    out = {}
    for n in a.only or SPECS:
        out[n] = build(n, a.rebuild)
        log(f"{n}: {out[n]}")
        if a.record:
            record(n, out[n])
    (REPO / "tmp" / "twins").mkdir(parents=True, exist_ok=True)
    (REPO / "tmp" / "twins" / "result.json").write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
