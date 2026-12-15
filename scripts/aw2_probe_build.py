#!/usr/bin/env python3.15t
"""Build the Hantek 2D82 bench probes (awto-2000#266) with Diamond 3.14, lint and decode-check each .bit.

    python3.15t scripts/aw2_probe_build.py [--only NAME ...] [--force] [--gen-only]

Sources: boards/aw2-2d82auto/probes/<probe>/ ; builds: tmp/aw2_probes/<build>/impl1/probe_impl1.bit
Log: tmp/logs/aw2_probe_build.log ; results: tmp/aw2_probes/results.json
Diamond is single-seat: heavy_guard lock + RAM gate before every build.
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))
import efb_oracle as E  # noqa: E402
import heavy_guard  # noqa: E402
import native_config  # noqa: E402
import toolchain  # noqa: E402

PROBES = REPO / "boards" / "aw2-2d82auto" / "probes"
WORK = REPO / "tmp" / "aw2_probes"
E.LOG = REPO / "tmp" / "logs" / "aw2_probe_build.log"
# stall: no diamond.log growth for 60 s. overall: 3x the measured cold worst case (20.4 s, 2026-12-15) = 60 s
E.STALL_S = 60
E.OVERALL_S = 60
E.POLL_S = 2
BIT = "probe_impl1.bit"
DEVICE, PACKAGE = "LCMXO2-1200", "TQFP100"
CORE_SRC = ["aw2_core.v", "aw2_idle.v"]

PIN_EXCL = {1: "PLL reference / clk_in", 27: "EFB SPI CS (fabric input)", 31: "EFB SPI SCK", 32: "EFB SPI MISO",
            49: "EFB SPI MOSI", 48: "SN (sysCONFIG slave enable)", 76: "DONE", 77: "INITN", 81: "PROGRAMN",
            82: "JTAGENB", 90: "TMS", 91: "TCK", 94: "TDI", 95: "TDO"}


def pin_list():
    import json as j
    db = j.load(open(REPO / "device-db" / "MachXO2" / DEVICE / "iodb.json"))
    return sorted(int(p) for p in db["packages"][PACKAGE] if int(p) not in PIN_EXCL), db


def read(p):
    return (PROBES / p).read_text()


def pin_lpf(pull):
    pins, _ = pin_list()
    pm = {"nopull": "NONE", "up": "UP", "down": "DOWN"}[pull]
    out = [read("common/core.lpf"), f"# pin_reader: {len(pins)} pads as inputs, PULLMODE={pm}"]
    for i, pin in enumerate(pins):
        out.append(f'LOCATE COMP "p[{i}]" SITE "{pin}";')
    for i, pin in enumerate(pins):
        # pin 2 is the crystal XO node: never pulled
        out.append(f'IOBUF PORT "p[{i}]" IO_TYPE=LVTTL33 PULLMODE={"NONE" if pin == 2 else pm};')
    return "\n".join(out) + "\n"


def idle_lpf():
    return read("common/core.lpf") + "\n" + read("common/idle.lpf")


# build -> (probe dir, top module, sources, lpf text, cfg file or None, cfg name)
BUILDS = {
    "pin_reader_nopull": ("pin_reader", "pin_top", ["top.v"], lambda: pin_lpf("nopull"), None, True),
    "pin_reader_up":     ("pin_reader", "pin_top", ["top.v"], lambda: pin_lpf("up"), None, True),
    "pin_reader_down":   ("pin_reader", "pin_top", ["top.v"], lambda: pin_lpf("down"), None, True),
    "oddr_normal":       ("oddr_polarity", "oddr_top", ["top.v"], idle_lpf, ("oddr_normal.vh", "oddr_cfg.vh"), False),
    "oddr_inv":          ("oddr_polarity", "oddr_top", ["top.v"], idle_lpf, ("oddr_inv.vh", "oddr_cfg.vh"), False),
    "dcc_used":          ("dcc_unused", "dcc_top", ["top.v"], idle_lpf, ("dcc_used.vh", "dcc_cfg.vh"), False),
    "dcc_used_dcc1":     ("dcc_unused", "dcc_top", ["top.v"], lambda: idle_lpf() + 'LOCATE COMP "dcc_u" SITE "DCC1";\n', ("dcc_used.vh", "dcc_cfg.vh"), False),
    "dcc_none":          ("dcc_unused", "dcc_top", ["top.v"], idle_lpf, ("dcc_none.vh", "dcc_cfg.vh"), False),
}


def ldf(top, srcs, incdir):
    s = "".join(f'        <Source name="{n}" type="Verilog" type_short="Verilog"><Options/></Source>\n' for n in srcs)
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<BaliProject version="3.2" title="probe" device="LCMXO2-1200HC-4TG100C" default_implementation="impl1">
    <Options/>
    <Implementation title="impl1" dir="impl1" description="impl1" synthesis="lse" default_strategy="Strategy1">
        <Options>
            <Option name="include path" value="{incdir}"/>
            <Option name="top" value="{top}"/>
        </Options>
{s}        <Source name="probe.lpf" type="Logic Preference" type_short="LPF"><Options/></Source>
    </Implementation>
    <Strategy name="Strategy1" file="probe1.sty"/>
</BaliProject>
'''


TCL = ('prj_project open "[file normalize [file join [file dirname [info script]] probe.ldf]]"\n'
       "prj_run PAR    -impl impl1\n"
       "prj_run Export -impl impl1 -task Bitgen\n"
       "prj_project close\n")


def stage(name):
    """Write the committed <build>.lpf/.ldf into the probe dir and a flat build dir under tmp/."""
    pdir, top, srcs, lpf_fn, cfg, _ = BUILDS[name]
    d = WORK / name
    d.mkdir(parents=True, exist_ok=True)
    flat = list(CORE_SRC) if pdir != "pin_reader" else ["aw2_core.v"]
    for f in flat:
        shutil.copy(PROBES / "common" / f, d / f)
    for f in srcs:
        shutil.copy(PROBES / pdir / f, d / f)
    if cfg:
        shutil.copy(PROBES / pdir / cfg[0], d / cfg[1])
    shutil.copy(PROBES / "probe1.sty", d / "probe1.sty")
    lpf = lpf_fn()
    (d / "probe.lpf").write_text(lpf)
    names = srcs + flat
    (d / "probe.ldf").write_text(ldf(top, names, str(d)))
    (d / "run.tcl").write_text(TCL)
    (PROBES / pdir / f"{name}.lpf").write_text(lpf)
    (PROBES / pdir / f"{name}.ldf").write_text(ldf(top, names, "BUILD_DIR"))
    return d


def pad_enums(text, pins):
    """{pin: {prop: value}} for the PIO/IOLOGIC of each pin from decoded config text."""
    import fpga_iomap
    import machxo2_bit_lint as L
    db = json.load(open(REPO / "device-db" / "MachXO2" / DEVICE / "iodb.json"))
    rc2tile = {tuple(rc): n for n, rc in fpga_iomap.tile_grid_map(
        cache=str(REPO / "tmp" / f"{DEVICE}_tile_rowcol.json")).items() if ":PIC_" in n}
    tiles = L.parse_enums(text)
    out = {}
    for pin in pins:
        v = db["packages"][PACKAGE][str(pin)]
        t = tiles.get(rc2tile.get((v["row"], v["col"])), {})
        l = v["pio"]
        out[pin] = {k.split(".", 1)[1]: val for k, val in t.items() if k.startswith(f"PIO{l}.") or k.startswith(f"IOLOGIC{l}.")}
    return out


def checks(name, text, log):
    import pll_decode
    res = {}
    words = pll_decode.parse_pll(text)["words"]
    res["pll"] = {k: words.get(k, 0) for k in ("ICP_CURRENT", "LPF_RESISTOR")}
    res["pll_ok"] = res["pll"] == {"ICP_CURRENT": 7, "LPF_RESISTOR": 8}
    if name.startswith("pin_reader"):
        pins, _ = pin_list()
        pe = pad_enums(text, pins)
        want = {"pin_reader_nopull": "NONE", "pin_reader_up": "UP", "pin_reader_down": "DOWN"}[name]
        bt = {p: e.get("BASE_TYPE") for p, e in pe.items()}
        pm = {p: e.get("PULLMODE", "<absent>") for p, e in pe.items()}
        res["base_type_not_input"] = {p: v for p, v in bt.items() if not (v or "").startswith("INPUT_LVTTL33")}
        res["pullmode_hist"] = {v: sum(1 for x in pm.values() if x == v) for v in set(pm.values())}
        res["pullmode_off"] = {p: v for p, v in pm.items() if v != want and p != 2 and not (want == "NONE" and v == "<absent>")}
        res["any_output"] = {p: e for p, e in pe.items() if any("OUTPUT" in str(v) or "BIDIR" in str(v) for v in e.values())}
        res["pad2"] = pe[2]
    if name.startswith("oddr"):
        pe = pad_enums(text, [65, 98])
        res["pad65"], res["pad98"] = pe[65], pe[98]
    if name.startswith("dcc"):
        res["dcc_enums"] = re.findall(r"^enum: (DCC\d+\.MODE) (\S+)", text, re.M)
        res["dcc_tiles"] = re.findall(r"^\.tile (\S+)", text, re.M)[:0]
    log.info("  checks %s: %s", name, json.dumps(res, sort_keys=True, default=str)[:1500])
    return res


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--gen-only", action="store_true")
    a = ap.parse_args()
    log = E.setup_logging()
    rp = WORK / "results.json"
    results = json.loads(rp.read_text()) if rp.exists() else {}
    for name in a.only or BUILDS:
        d = stage(name)
        if a.gen_only:
            continue
        bit = d / "impl1" / BIT
        if a.force or not bit.exists():
            heavy_guard.wait_available(log, f"diamond {name}")
            with heavy_guard.heavy_lock(f"aw2_probe_build {name}", log):
                ok, el, detail = E.run_diamond(d, log, need_bit=False)
            log.info("build %s: ok=%s took %.1fs %s", name, ok, el, detail)
            if not ok or not bit.exists():
                results[name] = {"built": False, "detail": detail}
                rp.write_text(json.dumps(results, indent=1, sort_keys=True, default=str))
                continue
        text, _pb, _b = native_config.config_from_file(str(bit), device=DEVICE, db_root=toolchain.trellis_dbroot())
        (d / "decoded.config").write_text(text)
        lint = subprocess.run(["python3.15t", str(REPO / "scripts" / "machxo2_bit_lint.py"), str(bit)],
                              capture_output=True, text=True, timeout=120)
        log.info("lint %s: rc=%s %s", name, lint.returncode, lint.stdout.strip()[-300:])
        rec = {"built": True, "bit": str(bit), "lint_rc": lint.returncode, "lint": lint.stdout.strip()[-400:],
               "usercode_ok": bytes.fromhex("41573200") in bit.read_bytes()}
        rec.update(checks(name, text, log))
        results[name] = rec
        rp.write_text(json.dumps(results, indent=1, sort_keys=True, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
