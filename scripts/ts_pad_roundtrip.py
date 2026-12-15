#!/usr/bin/env python3.15t
"""Tristate-pad Diamond round trip on the coverage4 both_{L,R,T,B} specimens (#208).

  specimen decoded.config -> load (scratch DB) -> verilog.py [--prim-netlist] -> Diamond -> new .bit
  -> native decode -> compare TS bits against the specimen: IOLOGIC<x>.TSMUX values and the
  TS route (arc whose sink is JC<n> in a PIC tile).

  python3.15t scripts/ts_pad_roundtrip.py [--targets both_L,both_R] [--prim] [--prep-only]

Work dir tmp/rt_ts/<target>[_prim]/ ; log tmp/logs/ts_pad_roundtrip.log ; result.json beside the work dir.
Specimens are gitignored corpus (symlink corpus/machxo2/coverage4 from the main checkout).
Diamond is single-seat: heavy_guard lock (shared_lock inside efb_oracle.run_diamond).
"""
import argparse
import json
import logging
import os
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))
import efb_oracle as E  # noqa: E402

LOG = REPO / "tmp" / "logs" / "ts_pad_roundtrip.log"
E.LOG = LOG
E.STALL_S = 120      # Diamond log silent for 2 min = hung (no measured cold run for these tiny designs yet)
E.OVERALL_S = 900
DEVICE, PACKAGE = "LCMXO2-1200", "TQFP100"
CORPUS = Path(os.environ.get("TS_CORPUS", REPO / "corpus/machxo2/coverage4"))


def ts_bits(cfg_text):
    """([(tile, enum, value)] TSMUX lines, [(tile, sink, src)] TS routes) of a decoded config."""
    tsmux, routes, tile = [], [], None
    for ln in cfg_text.splitlines():
        if ln.startswith(".tile"):
            tile = ln.split(":")[-1]
            continue
        if tile is None or "PIC_" not in tile:
            continue
        if ln.startswith("enum:") and ".TSMUX" in ln:
            _, k, v = ln.split(None, 2)
            tsmux.append((k, v.strip()))
        elif ln.startswith("arc:"):
            _, sink, src = ln.split()
            if re.fullmatch(r"JC\d", sink):
                routes.append(sink)
    return sorted(tsmux), sorted(routes)


def run(cmd, env, log, tag):
    r = subprocess.run(cmd, cwd=REPO, env=env, capture_output=True, text=True, timeout=900)
    LOGF = REPO / "tmp" / "logs" / f"ts_pad_roundtrip_{tag}.log"
    LOGF.write_text(r.stdout + r.stderr)
    if r.returncode:
        log.error("%s failed rc=%d (see %s)", tag, r.returncode, LOGF)
    return r.returncode == 0


def one(target, prim, prep_only, log):
    import aw2_roundtrip as A
    import native_config
    import toolchain
    work = REPO / "tmp" / "rt_ts" / (target + ("_prim" if prim else ""))
    work.mkdir(parents=True, exist_ok=True)
    cfg = work / "orig.config"
    src = CORPUS / target / "decoded.config"
    cfg.write_text(src.read_text())
    for stale in (work / "pluribus.db", Path(str(cfg) + ".iomap.tsv")):
        stale.unlink(missing_ok=True)
    env = dict(os.environ, PLURIBUS_SQLITE_PATH=str(work / "pluribus.db"), PLURIBUS_DB_BACKEND="sqlite",
               TRELLIS_PACKAGE=PACKAGE)
    py = sys.executable
    pins = work / "pins.tsv"
    pins.write_text(f"# device: {DEVICE}\n# package: {PACKAGE}\n")
    res = {"target": target, "prim": prim}
    steps = [("iomap", [py, "scripts/fpga_iomap.py", str(cfg)]),
             ("load", [py, "load.py", "--label", target, "--config", str(cfg), "--device", DEVICE,
                       "--package", PACKAGE, "--fuzz", "--pins", str(pins)]),
             ("verilog", [py, "verilog.py", "--bitstream", target, "--top", "top", "--out", str(work / "lifted.v")]
              + (["--prim-netlist"] if prim else []))]
    for tag, cmd in steps:
        if not run(cmd, env, log, f"{target}_{tag}"):
            res["failed"] = tag
            return res
    v = A.prep_verilog((work / "lifted.v").read_text())
    (work / "fuzz.v").write_text(v)
    # lpf_for reads the DB through db.engine(), cached per process: one subprocess per target DB
    r = subprocess.run([py, "-c", "import sys; sys.path.insert(0, 'scripts'); import aw2_roundtrip as A; "
                        "print(A.lpf_for(sys.argv[1], open(sys.argv[2]).read(), sys.argv[3], sys.argv[4]), end='')",
                        target, str(work / "fuzz.v"), DEVICE, PACKAGE],
                       cwd=REPO, env=env, capture_output=True, text=True)
    if r.returncode:
        log.error("lpf_for failed: %s", r.stderr[-400:])
        res["failed"] = "lpf"
        return res
    (work / "fuzz.lpf").write_text(r.stdout)
    (work / "fuzz.ldf").write_text(E.LDF % E.STY)
    (work / "run.tcl").write_text(E.TCL)
    res["ts_lines"] = [ln.strip() for ln in v.splitlines() if "TS pad" in ln]
    if prep_only:
        return res
    ok, el, detail = E.run_diamond(work, log)
    res.update(diamond_ok=ok, seconds=round(el, 1), detail=detail)
    if not ok:
        return res
    text, _pb, _b = native_config.config_from_file(str(work / "impl1" / "fuzz_impl1.bit"), device=DEVICE,
                                                   db_root=toolchain.trellis_dbroot())
    (work / "new.config").write_text(text)
    o_ts, o_rt = ts_bits(cfg.read_text())
    n_ts, n_rt = ts_bits(text)
    res.update(orig_tsmux=o_ts, new_tsmux=n_ts, orig_ts_routes=o_rt, new_ts_routes=n_rt,
               tsmux_match=[v for _k, v in o_ts] == [v for _k, v in n_ts], ts_route_match=o_rt == n_rt)
    return res


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--targets", default="both_L,both_R,both_T,both_B")
    ap.add_argument("--prim", action="store_true", help="verilog.py --prim-netlist (OBZ primitive)")
    ap.add_argument("--prep-only", action="store_true")
    a = ap.parse_args()
    LOG.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                        handlers=[logging.FileHandler(LOG), logging.StreamHandler()])
    log = logging.getLogger("ts_rt")
    out = [one(t, a.prim, a.prep_only, log) for t in a.targets.split(",")]
    for r in out:
        log.info("%s", json.dumps(r, sort_keys=True))
    (REPO / "tmp" / "rt_ts" / ("result_prim.json" if a.prim else "result.json")).write_text(
        json.dumps(out, indent=1, sort_keys=True))
    return 0 if all(r.get("tsmux_match") and r.get("ts_route_match") or a.prep_only for r in out) else 1


if __name__ == "__main__":
    sys.exit(main())
