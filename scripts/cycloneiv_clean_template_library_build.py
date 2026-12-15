#!/usr/bin/env python3.15t
"""#188: bulk harness-stripped template library -- generalizes cycloneiv_clean_pattern_stripper_poc.py
(one construct) to ~70 small constructs, each built with Quartus, lifted, stripped to a bare template
(leaf count + exact truth table, no pad names/coordinates/instance names -- see the PoC's docstring for
the method). Logic-gate combinations x width, small arithmetic (add/sub/compare), muxes, priority
encoders. Each construct stays small (variety of shape, not individual complexity) so each Quartus
build stays in the PoC's ~10-15s range.

Two separate phases, each with its OWN concurrency cap -- found by measurement (2026-10-31) that fusing
them under one --jobs number overloads the second phase: Quartus BUILD (external subprocess, short CPU +
I/O) and the Python-side STRIP (emit.Builder(...).run(), measured standalone: 27s wall, 1.6 GB RSS for a
single tiny 2-input specimen -- real fixed per-call cost, not negligible, regardless of specimen size)
are fundamentally different workloads and do not share a safe concurrency number.
  Phase 1 (--jobs, default 18): all Quartus builds complete first, via the sanctioned pattern
  (cycloneiv_fuzz.py ~255-266) -- ThreadPoolExecutor of external subprocesses, gated per-task by
  heavy_guard.wait_available, whole batch under heavy_guard.heavy_lock (its own cgroup + hard memory cap,
  #124). Confirmed NOT the bottleneck even at 18-way.
  Phase 2 (--strip-workers, default 6): strip_one runs over the resulting bitstreams afterward, at its
  own smaller cap -- 6 is the one number actually observed fast in practice (run 1, before the two
  phases were fused back together and hit the 56 GB lease budget ceiling at 10 concurrent strip_one
  calls: 10 x the OLD borrowed-from-the-DJI-gate 5.2 GB figure). PER_STRIP_GB below is sized from the
  real measurement instead.
Do NOT raise LEASE_BUDGET_GB or shrink the per-strip GB figure to force more concurrency through the
budget ceiling -- that gate did its job correctly (caught a real oversubscription); the fix is fewer
concurrent strip_one calls, not a bigger or falsely-cheap budget.

  python3.15t scripts/cycloneiv_clean_template_library_build.py [--jobs N] [--strip-workers N] [--resume]
Log tmp/logs/cycloneiv_clean_template_library_build.log. Builds corpus/cycloneiv/tlib_<name>/ per
construct (gitignored like every other cycloneiv fuzz specimen, src/+design.toml tracked). Writes the
stripped library to reference/altera/template_library.json (tracked -- derived-but-small, same role as
reference/*.tsv ledgers, not a multi-MB corpus build output). --resume skips specimens whose dir already
has rebuild.json status=ok (built, not stripped -- the library JSON is always rebuilt from scratch).
"""
import argparse
import itertools
import json
import logging
import os
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.join(REPO, "scripts"))
log = logging.getLogger("template_library_build")
DEVICE = "EP4CGX150DF31C7"
LIMITS = {"quartus_map": 180, "quartus_fit": 600, "quartus_asm": 60, "quartus_cpf": 10}
OUT = Path(REPO) / "reference" / "altera" / "template_library.json"

from lifters.template_match.specimens import (all_specimens, gen_arith_specimens, gen_fsm_specimens,  # noqa: E402,F401
    gen_logic_combo_specimens, gen_mux_specimens, gen_priority_encoder_specimens)


def already_built_ok(name, out_dir=None):
    d = Path(REPO) / "corpus" / "cycloneiv" / (out_dir or f"tlib_{name}")
    rj = d / "rebuild.json"
    if not rj.exists():
        return False
    try:
        return json.load(open(rj)).get("status") == "ok"
    except (json.JSONDecodeError, OSError):
        return False


def build_one(name, rtl, optimization=None, out_dir=None):
    """optimization: None (Quartus default, BALANCED) or e.g. "AREA" -- adds OPTIMIZATION_TECHNIQUE to the
    QSF (#188 AREA-vs-default disambiguation; Dan's hypothesis that DJI's shipped-product build used
    AREA while this library's specimens never set the assignment at all, so no prior comparison on this
    issue controlled for it). out_dir: specimen directory name, defaults to tlib_<name> (AREA builds use
    a SEPARATE directory so the default-settings specimens stay untouched for comparison)."""
    import cycloneiv_fuzz as fz
    import toolchain
    d = Path(REPO) / "corpus" / "cycloneiv" / (out_dir or f"tlib_{name}")
    shutil.rmtree(d, ignore_errors=True)
    (d / "src").mkdir(parents=True)
    q = d / "quartus"
    q.mkdir()
    (d / "src" / "top.v").write_text(rtl)
    qsf = ['set_location_assignment PIN_A11 -to clk', 'set_global_assignment -name AUTO_GLOBAL_CLOCK OFF',
           'set_global_assignment -name SEED 1']
    if optimization:
        qsf.append(f"set_global_assignment -name OPTIMIZATION_TECHNIQUE {optimization}")
    purpose_suffix = f" (OPTIMIZATION_TECHNIQUE {optimization})" if optimization else ""
    (d / "design.toml").write_text(
        f'top = "top"\npurpose = "#188 template library: {name}{purpose_suffix}"\n'
        f'exercises = ["template_library"]\nqsf = {json.dumps(qsf)}\ndevice = "{DEVICE}"\n')
    full = ['set_global_assignment -name FAMILY "Cyclone IV GX"', f"set_global_assignment -name DEVICE {DEVICE}",
            "set_global_assignment -name TOP_LEVEL_ENTITY top", "set_global_assignment -name VERILOG_FILE ../src/top.v",
            'set_global_assignment -name RESERVE_ALL_UNUSED_PINS_WEAK_PULLUP "AS INPUT TRI-STATED"',
            "set_global_assignment -name NUM_PARALLEL_PROCESSORS 1"] + qsf
    (q / "build.qsf").write_text("\n".join(full) + "\n")
    (q / "build.qpf").write_text('QUARTUS_VERSION = "25.1"\nPROJECT_REVISION = "build"\n')
    qb = toolchain.quartus_bin()
    t0 = time.time()
    steps = [("quartus_map", [f"{qb}/quartus_map", "build"]), ("quartus_fit", [f"{qb}/quartus_fit", "build"]),
             ("quartus_asm", [f"{qb}/quartus_asm", "build"]),
             ("quartus_cpf", [f"{qb}/quartus_cpf", "-c", "-o", "bitstream_compression=off", "build.sof", "build.rbf"])]
    for step, cmd in steps:
        if not fz.run(step, cmd, q, d / "logs", LIMITS):
            log.error("%s: %s FAILED, skipping", name, step)
            shutil.rmtree(q, ignore_errors=True)
            return None
    shutil.copyfile(q / "build.rbf", d / "bitstream.rbf")
    json.dump({"status": "ok", "elapsed_s": round(time.time() - t0, 1)}, open(d / "rebuild.json", "w"))
    shutil.rmtree(q)
    log.info("%s build ok %.1fs", name, time.time() - t0)
    return d / "bitstream.rbf"


# Measured 2026-10-31 (python3.15t, one tiny 2-input specimen, zero other load): emit.Builder(...).run()
# standalone RSS 1.6 GB. NOT heavy_guard.JOB_GB["cyc4_clean_gate_base"]+4*["cyc4_clean_gate_worker"] (5.2 GB)
# -- that figure is the DJI-image-scale gate's own sizing, wrong for a specimen this small; using it is
# what let 10 concurrent strip_one calls (10 x 5.2 = 52 GB) hit the 56 GB LEASE_BUDGET_GB ceiling.
PER_STRIP_GB = 2.0   # 1.6 GB measured + headroom, same rounding margin as PER_BUILD_GB


# Strip at the SHALLOWEST hop depth whose leaves are all pads (#188): hops=0 alone collapsed add/sub
# specimens and FF-to-FF pipeline logic to a 2-leaf XOR. hops is recorded per template; the matcher
# compares only at equal hops.
MAX_STRIP_HOPS = 4   # carry stage (1) + short pipelines (2-4); unbounded reaches the reset/clock tree


def strip_one(name, kind, rbf):
    from lifters.cycloneiv_clean import emit, patterns as PT
    import heavy_guard
    with heavy_guard.lease(PER_STRIP_GB, "cyc4_clean_tlib_strip", log):
        cx = emit.Ctx()
        nl = emit.Builder(cx, str(rbf), None).run()
    D = PT.Design(nl)
    out = []
    for F in D.clocked:
        if F["d"] is None:
            continue
        for hops in range(MAX_STRIP_HOPS + 1):
            leaves = sorted(D.support(F["d"], hops))
            kinds = [D.kind(s) for s in leaves]
            if all(k == "pad" for k in kinds):
                break
        else:
            continue       # no hop depth up to MAX_STRIP_HOPS fully resolves to pads -- skip, don't guess
        tt = PT.cone_tt(D, F["d"], leaves)
        out.append(dict(source=name, kind=kind, ff=F["name"], n_leaves=len(leaves), tt=tt, tt_hex=f"{tt:x}", hops=hops))
    return out


# Per-build RAM gate for wait_available (NOT a heavy_guard.JOB_GB key: no key here fits a Quartus
# map/fit/asm/cpf chain on a specimen this small -- "unmeasured jobs are absent on purpose" per this
# project's own rule on JOB_GB).  2.0 GB = docs/performance.md's measured quartus_fit 1.06 GB + quartus_map
# 0.53 GB RSS for a single small design (cyclonev_corpus_build.py row), rounded up for asm/cpf headroom.
PER_BUILD_GB = 2.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--jobs", type=int, default=18,
                     help="concurrent Quartus builds (phase 1) -- confirmed not the bottleneck at this size class, separate from --strip-workers")
    ap.add_argument("--strip-workers", type=int, default=6,
                     help="concurrent strip_one/emit.Builder.run() calls (phase 2) -- 6 is the only number actually observed fast in practice; raising this re-risks the 56 GB lease budget ceiling, see module docstring")
    ap.add_argument("--resume", action="store_true",
                     help="skip specimens whose corpus/cycloneiv/tlib_<name>/rebuild.json already says status=ok (strip_one still re-runs on their existing bitstream.rbf, since the library JSON is rebuilt from scratch every run)")
    ap.add_argument("--optimization", default=None,
                     help="Quartus OPTIMIZATION_TECHNIQUE (e.g. AREA) -- omitted means Quartus default (BALANCED), the setting none of this issue's prior builds ever controlled for (#188)")
    ap.add_argument("--out", default=None,
                     help="override reference/altera/template_library.json output path and corpus/cycloneiv/tlib_<name> directory prefix (default prefix stays 'tlib_'; pass e.g. --out reference/altera/template_library_area.json to build a side-by-side AREA library without touching the default one)")
    a = ap.parse_args()
    out_path = Path(a.out) if a.out else OUT
    dir_prefix = "tlib_area_" if a.optimization else "tlib_"
    os.makedirs(os.path.join(REPO, "tmp", "logs"), exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                         handlers=[logging.StreamHandler(),
                                   logging.FileHandler(os.path.join(REPO, "tmp", "logs", "cycloneiv_clean_template_library_build.log"))])
    import heavy_guard
    specs = all_specimens()
    log.info("built %d specimen definitions, jobs=%d strip_workers=%d resume=%s", len(specs), a.jobs, a.strip_workers, a.resume)
    failed_lock = __import__("threading").Lock()
    failed = []
    t_start = time.time()

    # Phase 1: all Quartus builds (or resume-skips), --jobs concurrency.  No strip_one here -- that was
    # the bug (fusing a cheap-and-fast subprocess phase with an expensive pure-Python phase under one
    # shared concurrency number let phase 2 pile up and hit the lease budget ceiling).
    def build_phase(s):
        out_dir = f"{dir_prefix}{s['name']}"
        if a.resume and already_built_ok(s["name"], out_dir=out_dir):
            rbf = Path(REPO) / "corpus" / "cycloneiv" / out_dir / "bitstream.rbf"
            log.info("%s: resume -- already built, reusing %s", s["name"], rbf)
            return s["name"], s["kind"], rbf
        heavy_guard.wait_available(log, s["name"], PER_BUILD_GB)
        rbf = build_one(s["name"], s["rtl"], optimization=a.optimization, out_dir=out_dir)
        if rbf is None:
            with failed_lock:
                failed.append(s["name"])
            return s["name"], s["kind"], None
        return s["name"], s["kind"], rbf

    with heavy_guard.heavy_lock("cyc4_template_library_build", log):
        with ThreadPoolExecutor(a.jobs) as ex:
            built = list(ex.map(build_phase, specs))
    t_build_done = time.time()
    log.info("phase 1 (build) done: %d specimens, %d failed, %.0fs", len(specs), len(failed), t_build_done - t_start)

    # Phase 2: strip_one over every successfully-built bitstream, --strip-workers concurrency (its own
    # cap, independent of --jobs -- see module docstring for why these must not share one number).
    library_lock = __import__("threading").Lock()
    library = []
    to_strip = [(name, kind, rbf) for name, kind, rbf in built if rbf is not None]

    def strip_phase(item):
        name, kind, rbf = item
        templates = strip_one(name, kind, rbf)
        if not templates:
            log.warning("%s: no all-pad-leaf FF found (harness absorbed the construct or it has >1 FF stage)", name)
        with library_lock:
            library.extend(templates)

    with ThreadPoolExecutor(a.strip_workers) as ex:
        list(ex.map(strip_phase, to_strip))
    elapsed = time.time() - t_start
    log.info("phase 2 (strip) done: %d specimens, %.0fs", len(to_strip), time.time() - t_build_done)
    # de-dup identical (n_leaves, tt) templates from different sources (e.g. AND-combine variants that
    # reduce to the same function) but keep every source label that produced it, for provenance.  Dedup
    # keys internally on the raw int `tt` (fine as a dict/sort key at any size); the JSON OUTPUT carries
    # only tt_hex, not the raw int -- a 16-leaf cone's tt is a 1<<65536-valued int whose decimal repr
    # exceeds CPython's int-to-str digit limit (a deliberate DoS guard) and json.dump crashes trying to
    # serialize it.  tt_hex has no such limit; anything reading this file back parses int(tt_hex, 16).
    by_key = {}
    for t in library:
        key = (t["n_leaves"], t["tt"])
        by_key.setdefault(key, {"n_leaves": t["n_leaves"], "tt_hex": t["tt_hex"], "sources": [], "_sort_tt": t["tt"]})
        by_key[key]["sources"].append({"source": t["source"], "kind": t["kind"], "ff": t["ff"]})
    dedup = sorted(by_key.values(), key=lambda t: (t["n_leaves"], t["_sort_tt"]))
    for t in dedup:
        del t["_sort_tt"]
    result = dict(n_specimens=len(specs), n_failed=len(failed), failed=failed, n_raw_templates=len(library),
                  n_unique_templates=len(dedup), elapsed_s=round(elapsed, 1), templates=dedup)
    out_path.parent.mkdir(exist_ok=True)
    json.dump(result, open(out_path, "w"), indent=1)
    log.info("RESULT specimens=%d failed=%d raw_templates=%d unique_templates=%d elapsed=%.0fs -> %s",
              len(specs), len(failed), len(library), len(dedup), elapsed, out_path)
    print(json.dumps({k: v for k, v in result.items() if k != "templates"}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
