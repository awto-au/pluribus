#!/usr/bin/env python3.15t
"""Cell-present vs cell-absent Diamond twin builds (MachXO2): is DCCA / ECLKSYNCA visible in the bitstream?

    python3.15t scripts/machxo2_cell_twins.py [--only NAME ...] [--rebuild]

Each specimen's RTL is copied with the cell replaced by an assign; same LPF.  Compares the two
.bit files byte-wise (the 4 header-timestamp bytes are the only expected difference).
Work dir tmp/twins/<name>/; log tmp/logs/machxo2_cell_twins.log; result tmp/twins/result.json (#216, #206).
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

os.environ.setdefault("TRELLIS_DBROOT", toolchain.trellis_dbroot())

LOG = REPO / "tmp" / "logs" / "machxo2_cell_twins.log"
MAIN = Path("/mnt/2tb/git/pluribus")
# name: (source dir, rtl path inside it, bit path inside it)
SPECS = {
    "old_dcca": (MAIN / "diamond-fuzz/targets/dcca", "fuzz.v", "impl1/fuzz_impl1.bit"),
    "old_eclksynca": (MAIN / "diamond-fuzz/targets/eclksynca", "fuzz.v", "impl1/fuzz_impl1.bit"),
    "old_eclksynca_stop0": (MAIN / "diamond-fuzz/targets/eclksynca_stop0", "fuzz.v", "impl1/fuzz_impl1.bit"),
    "g2_ecs_sync": (REPO / "corpus/machxo2/globals2/ecs_sync", "src/top.v", "impl1/fuzz_impl1.bit"),
    "c6_dll_eclk": (REPO / "corpus/machxo2/coverage6/dll_eclk", "src/top.v", "impl1/fuzz_impl1.bit"),
    "c6_dll_eclkclk_p86": (REPO / "corpus/machxo2/coverage6/dll_eclkclk_p86", "src/top.v", "impl1/fuzz_impl1.bit"),
    "c6_dll_eclkclk_p88": (REPO / "corpus/machxo2/coverage6/dll_eclkclk_p88", "src/top.v", "impl1/fuzz_impl1.bit"),
}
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
    w = REPO / "tmp" / "twins" / name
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
        if n1 + n2 != 1:
            sys.exit(f"{name}: expected one cell replaced, got {n1 + n2}")
        if name in LPF_EXTRA:    # no cell: ask for the same global net by preference
            lpf = w / "fuzz.lpf"
            lpf.write_text(lpf.read_text().rstrip("\n") + "\n" + LPF_EXTRA[name] + "\n")
        (w / rtl).parent.mkdir(exist_ok=True)
        (w / rtl).write_text(new)
    twin_bit = w / bit
    if not twin_bit.exists():
        ok, el, detail = efb_oracle.run_diamond(w, _L)
        log(f"{name}: twin build ok={ok} {el:.0f}s {detail}")
        if not ok:
            return None
    a, b = (src / bit).read_bytes(), twin_bit.read_bytes()
    diff = [i for i in range(min(len(a), len(b))) if a[i] != b[i]]
    cfg = {}
    for tag, bp in (("cell", src / bit), ("twin", twin_bit)):
        text, _pb, _bram = native_config.config_from_file(str(bp), device="LCMXO2-1200", db_root=os.environ["TRELLIS_DBROOT"])
        cfg[tag] = [ln for ln in text.splitlines() if not ln.startswith(".") or True]
    only_cell = sorted(set(cfg["cell"]) - set(cfg["twin"]))
    only_twin = sorted(set(cfg["twin"]) - set(cfg["cell"]))
    return {"config_identical": cfg["cell"] == cfg["twin"], "config_only_cell": only_cell[:30], "config_only_twin": only_twin[:30],
            "len_cell": len(a), "len_twin": len(b), "differing_bytes": diff[:40], "n_diff": len(diff)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--rebuild", action="store_true")
    a = ap.parse_args()
    out = {}
    for n in a.only or SPECS:
        out[n] = build(n, a.rebuild)
        log(f"{n}: {out[n]}")
    (REPO / "tmp" / "twins" / "result.json").write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
