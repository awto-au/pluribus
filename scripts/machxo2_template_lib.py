#!/usr/bin/env python3.15t
"""MachXO2 template library (#203): same construct set as the Cyclone IV library (#188), built with Diamond.

  gen    write corpus/machxo2/tlib_<name>/{src/top.v,design.toml} (tracked sources)
  build  Diamond via scripts/machxo2_construct_build.py (single seat, heavy_guard lock inside it)
  strip  decode + lift each bitstream, strip the harness, write reference/machxo2_template_library.json
Specimen definitions come from cycloneiv_clean_template_library_build.all_specimens() (one source).
Usage: python3.15t scripts/machxo2_template_lib.py {gen|build|strip|all} [--match SUBSTR]
Log: tmp/logs/machxo2_template_lib.log
"""
import argparse
import json
import logging
import os
import subprocess
import sys

SCRIPTS = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(SCRIPTS)
sys.path.insert(0, REPO)
sys.path.insert(0, SCRIPTS)
CORPUS = os.path.join(REPO, "corpus", "machxo2")
LIB = os.path.join(REPO, "reference", "machxo2_template_library.json")
DEVICE = "LCMXO2-1200"
log = logging.getLogger("machxo2_template_lib")


def specimens():
    import cycloneiv_clean_template_library_build as CB
    return CB.all_specimens()


def gen(match=None):
    n = 0
    for s in specimens():
        if match and not any(m in s["name"] for m in match):
            continue
        d = os.path.join(CORPUS, f"tlib_{s['name']}")
        os.makedirs(os.path.join(d, "src"), exist_ok=True)
        open(os.path.join(d, "src", "top.v"), "w").write(s["rtl"])
        open(os.path.join(d, "design.toml"), "w").write(
            f'top = "top"\npurpose = "#203 template library: {s["name"]}"\nconstruct = "{s["kind"]}"\n'
            f'variant = "tlib"\nlang = "verilog-2001"\nn_inputs = {s["n_inputs"]}\n')
        n += 1
    log.info("gen: %d specimens", n)


def build(match=None):
    cmd = [sys.executable, os.path.join(SCRIPTS, "machxo2_construct_build.py"), "--dir", CORPUS,
           "--match"] + (match or ["tlib_"])
    log.info("build: %s", " ".join(cmd))
    rc = subprocess.run(cmd).returncode
    if rc:
        raise SystemExit(f"build rc={rc}")


def graph_from_design(design, classify=None):
    from lifters import template_match as T
    return T.LutGraph(design.luts, design.ffs, classify=classify)


def lift_bit(L, bitpath):
    """Native decode + lift (L = MachXO2Lift, reusable).  Returns the lifted Design."""
    import native_config
    text, _pb, _bram = native_config.config_from_file(bitpath, device=DEVICE, db_root=os.environ["TRELLIS_DBROOT"])
    cfg = bitpath + ".tmpcfg"
    open(cfg, "w").write(text)
    try:
        return L.recover_netlist(L.parse_config(cfg))
    finally:
        os.remove(cfg)


def specimen_graphs(match=None):
    """{name: (kind, LutGraph)} for every built tlib specimen (leaves undriven by LUT/FF are pads)."""
    import toolchain
    os.environ.setdefault("TRELLIS_DBROOT", toolchain.trellis_dbroot())
    from lifters import machxo2_lift as ML
    L = ML.MachXO2Lift(DEVICE)
    out = {}
    kinds = {f"tlib_{s['name']}": s["kind"] for s in specimens()}
    for n in sorted(os.listdir(CORPUS)):
        if not n.startswith("tlib_") or (match and not any(m in n for m in match)):
            continue
        b = os.path.join(CORPUS, n, "bitstream.bit")
        bj = os.path.join(CORPUS, n, "build.json")
        if not os.path.exists(b) or json.load(open(bj)).get("status") != "ok":
            log.warning("%s: no ok build, skipped", n)
            continue
        out[n[5:]] = (kinds.get(n, "?"), graph_from_design(lift_bit(L, b)))
        log.info("%s lifted: %d LUT cells, %d FFs", n, len(out[n[5:]][1].node), len(out[n[5:]][1].ff))
    return out


def strip(match=None):
    from lifters import template_match as T
    raw, skips, failed = [], {}, []
    for name, (kind, g) in specimen_graphs(match).items():
        r, sk = T.strip_specimen(g, name, kind)
        if not r:
            failed.append(name)
            log.warning("%s: no template (skips %s)", name, sk)
        skips[name] = sk
        raw += r
    lib = T.Library.from_raw(raw, dict(family="machxo2", device=DEVICE, toolchain="Diamond",
                                       n_raw=len(raw), no_template=failed))
    os.makedirs(os.path.dirname(LIB), exist_ok=True)
    lib.save(LIB)
    log.info("strip: %d raw -> %d unique templates, %d specimens without a template -> %s",
             len(raw), len(lib.templates), len(failed), LIB)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("step", choices=["gen", "build", "strip", "all"])
    ap.add_argument("--match", nargs="*")
    a = ap.parse_args()
    os.makedirs(os.path.join(REPO, "tmp", "logs"), exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                        handlers=[logging.StreamHandler(),
                                  logging.FileHandler(os.path.join(REPO, "tmp", "logs", "machxo2_template_lib.log"))])
    for st in (["gen", "build", "strip"] if a.step == "all" else [a.step]):
        {"gen": gen, "build": build, "strip": strip}[st](a.match)


if __name__ == "__main__":
    main()
