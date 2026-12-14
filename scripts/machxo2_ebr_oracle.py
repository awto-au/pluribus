#!/usr/bin/env python3.15t
"""Diamond oracle for MachXO2 EBR init placement in the bitstream (#102).

Builds one-EBR LCMXO2-1200 designs with known INITVAL contents (base / one word changed /
other site / widths), then compares the decoded `.bram_init` data against the vendor-model
word layout (lifters.machxo2_ebr.initvals).

    python3.15t scripts/machxo2_ebr_oracle.py build [--only NAME ...] [--force]
    python3.15t scripts/machxo2_ebr_oracle.py compare

Work dir tmp/machxo2_ebr_oracle/<variant>/ ; log tmp/logs/machxo2_ebr_oracle.log.
Diamond is single-seat: heavy_guard lock + RAM gate before every build; stall/overall
timeouts are efb_oracle's (measured 5 s per build).
"""
import argparse
import json
import random
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))
import efb_oracle as E  # noqa: E402
import heavy_guard  # noqa: E402

WORK = REPO / "tmp" / "machxo2_ebr_oracle"
LOG = REPO / "tmp" / "logs" / "machxo2_ebr_oracle.log"
E.LOG = LOG
E.OVERALL_S = 60     # EBR designs place+route slower than the one-PLL baseline; stall guard stays 30 s

# name -> [(instance, primitive, width, seed, changed word or None, site or None), ...]
VARIANTS = {
    "dp9_base": [("u0", "DP8KC", 9, 1, None, None)],
    "dp9_chg":  [("u0", "DP8KC", 9, 1, 5, None)],
    "dp9_c0": [("u0", "DP8KC", 9, 1, 0, None)],
    "dp9_c1": [("u0", "DP8KC", 9, 1, 1, None)],
    "dp9_c2": [("u0", "DP8KC", 9, 1, 2, None)],
    "dp9_c1022": [("u0", "DP8KC", 9, 1, 1022, None)],
    "dp9_c1023": [("u0", "DP8KC", 9, 1, 1023, None)],
    "dp9_loc":  [("u0", "DP8KC", 9, 1, None, "EBR_R6C10")],
    "dp1": [("u0", "DP8KC", 1, 1, None, None)],
    "dp2": [("u0", "DP8KC", 2, 1, None, None)],
    "dp4": [("u0", "DP8KC", 4, 1, None, None)],
    "pd18_base": [("u0", "PDPW8KC", 18, 1, None, None)],
    "pd18_chg":  [("u0", "PDPW8KC", 18, 1, 7, None)],
    "two_ab": [("u0", "DP8KC", 9, 1, None, "EBR_R6C10"), ("u1", "DP8KC", 9, 2, None, "EBR_R6C14")],
    "two_ba": [("u0", "DP8KC", 9, 1, None, "EBR_R6C14"), ("u1", "DP8KC", 9, 2, None, "EBR_R6C10")],
    "z_u1": [("u0", "DP8KC", 9, 1, None, "EBR_R6C10"), ("u1", "DP8KC", 9, None, None, "EBR_R6C14")],
    "z_u0": [("u0", "DP8KC", 9, None, None, "EBR_R6C10"), ("u1", "DP8KC", 9, 2, None, "EBR_R6C14")],
    "two_chg": [("u0", "DP8KC", 9, 1, None, "EBR_R6C10"), ("u1", "DP8KC", 9, 2, 100, "EBR_R6C14")],
    "pd18_two": [("u0", "PDPW8KC", 18, 1, None, "EBR_R6C10"), ("u1", "PDPW8KC", 18, 2, None, "EBR_R6C14")],
    "pd18_two_chg": [("u0", "PDPW8KC", 18, 1, None, "EBR_R6C10"), ("u1", "PDPW8KC", 18, 2, 300, "EBR_R6C14")],
}


def words_for(seed, chg):
    if seed is None:
        return [0] * 1024
    rnd = random.Random(seed)
    w = [rnd.randrange(1, 512) for _ in range(1024)]
    if chg is not None:
        w[chg] ^= 0x1FF
    return w


def instance(u, prim, width, words, c):
    from lifters import machxo2_ebr
    iv = machxo2_ebr.initvals(words)
    init = ",\n".join(f'    .{k}("{v}")' for k, v in iv.items())
    if prim == "DP8KC":
        tied = {1: 0, 2: 1, 4: 2, 9: 3}[width]
        ad = ", ".join(f".ADA{i}({'gnd' if i < tied else f'{c}[{i}]'})" for i in range(13))
        adb = ", ".join(f".ADB{i}({'gnd' if i < tied else f'{c}[{i}]'})" for i in range(13))
        dis = ", ".join(f".DIA{i}(gnd)" for i in range(9)) + ", " + ", ".join(f".DIB{i}(gnd)" for i in range(9))
        dos = ", ".join(f".DOA{i}({u}_d[{i}])" for i in range(9)) + ", " + ", ".join(f".DOB{i}()" for i in range(9))
        return f"""DP8KC #(.DATA_WIDTH_A({width}), .DATA_WIDTH_B({width}), .CSDECODE_A("0b000"), .CSDECODE_B("0b000"),
    .REGMODE_A("NOREG"), .REGMODE_B("NOREG"), .WRITEMODE_A("NORMAL"), .WRITEMODE_B("NORMAL"),
    .RESETMODE("SYNC"), .GSR("DISABLED"),
{init}
) {u} (.CLKA(clk), .CEA(vcc), .OCEA(vcc), .WEA(gnd), .CSA2(gnd), .CSA1(gnd), .CSA0(gnd), .RSTA(gnd),
    .CLKB(clk), .CEB(vcc), .OCEB(vcc), .WEB(gnd), .CSB2(gnd), .CSB1(gnd), .CSB0(gnd), .RSTB(gnd),
    {ad}, {adb}, {dis}, {dos});
"""
    tied = 4 if width == 18 else 3
    adr = ", ".join(f".ADR{i}({'gnd' if i < tied else f'{c}[{i}]'})" for i in range(13))
    adw = ", ".join(f".ADW{i}({c}[{i}])" for i in range(9))
    di = ", ".join(f".DI{i}(gnd)" for i in range(18))
    do = ", ".join(f".DO{i}({u}_d[{i % 9}])" if i < 9 else f".DO{i}()" for i in range(18))
    return f"""PDPW8KC #(.DATA_WIDTH_W({width}), .DATA_WIDTH_R({width}), .CSDECODE_W("0b000"), .CSDECODE_R("0b000"),
    .REGMODE("NOREG"), .RESETMODE("SYNC"), .GSR("DISABLED"),
{init}
) {u} (.CLKW(clk), .CEW(gnd), .CSW2(gnd), .CSW1(gnd), .CSW0(gnd), .BE1(gnd), .BE0(gnd),
    .CLKR(clk), .CER(vcc), .OCER(vcc), .CSR2(gnd), .CSR1(gnd), .CSR0(gnd), .RST(gnd),
    {adw}, {adr}, {di}, {do});
"""


def verilog(insts):
    body = "wire gnd = 1'b0; wire vcc = 1'b1;\nreg [12:0] c; always @(posedge clk) c <= c + 13'd1;\n"
    xs = []
    for u, prim, width, seed, chg, _site in insts:
        body += f"wire [8:0] {u}_d;\n" + instance(u, prim, width, words_for(seed, chg), "c")
        xs.append(f"^{u}_d")
    return (f"module fuzz (input wire clk, output wire out0);\n{body}"
            f"reg r; always @(posedge clk) r <= {' ^ '.join(xs)}; assign out0 = r;\nendmodule\n")


def build(name, log, force=False):
    insts = VARIANTS[name]
    d = WORK / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "fuzz.v").write_text(verilog(insts))
    lpf = E.lpf("pll") + "".join(f'LOCATE COMP "{u}" SITE "{i[5]}";\n'
                                 for u, i in ((i[0], i) for i in insts) if i[5])
    (d / "fuzz.lpf").write_text(lpf)
    (d / "fuzz.ldf").write_text(E.LDF % E.STY)
    (d / "run.tcl").write_text(E.TCL)
    bit = d / "impl1" / "fuzz_impl1.bit"
    if force or not bit.exists():
        heavy_guard.wait_available(log, f"diamond ebr {name}")
        with heavy_guard.heavy_lock(f"machxo2_ebr_oracle {name}", log):
            ok, el, detail = E.run_diamond(d, log)
        log.info("build %s: ok=%s took %.1fs %s", name, ok, el, detail)
        if not ok:
            return None
    return bit


# (base, changed, site): patch base's EBR at site with the contents Diamond built into changed
PATCH_PAIRS = [("dp9_base", "dp9_chg", "EBR_R6C17"), ("two_ab", "two_chg", "EBR_R6C14"),
               ("pd18_two", "pd18_two_chg", "EBR_R6C14")]


def patch_check(log):
    """machxo2_ebr_patch(base) vs the Diamond build of the same change: bytes must be identical."""
    import re
    import machxo2_ebr_patch as P
    import native_bitstream as nb
    ok = True
    for base, chg, site in PATCH_PAIRS:
        bb, cb = (WORK / n / "impl1" / "fuzz_impl1.bit" for n in (base, chg))
        wids = P.tile_wids(bb)
        tile = P.tile_wids.__name__ and f"R6C{int(site.split('C')[1]) + 1}"
        wid = wids[tile]
        want = P.read_words(nb.parse_file(cb), wid)
        out = WORK / f"{base}__patched.bit"
        P.patch_file(str(bb), str(out), wid, want)
        x, y = out.read_bytes(), cb.read_bytes()
        dm = re.search(rb"Date: [^\x00]*\x00", y)       # build timestamp: the only non-content header field
        diff = [i for i in range(len(x)) if x[i] != y[i]]
        same = len(x) == len(y) and all(dm.start() <= i < dm.end() for i in diff)
        log.info("patch %s -> %s at %s (wid %d): %d differing bytes at %s; all inside header Date field: %s",
                 base, chg, site, wid, len(diff), diff, same)
        ok &= same
    # logical-width path: one logical word changed through the CLI entry points
    for base, chg, wd, addr in [("dp9_base", "dp9_chg", 9, 5), ("pd18_base", "pd18_chg", 18, 3)]:
        bb, cb = (WORK / n / "impl1" / "fuzz_impl1.bit" for n in (base, chg))
        wid = next(iter(P.tile_wids(bb).values()))
        lw = P.logical_words(P.read_words(nb.parse_file(cb), wid), wd)
        old = P.logical_words(P.read_words(nb.parse_file(bb), wid), wd)
        changed = [i for i in range(len(lw)) if lw[i] != old[i]]
        out = WORK / f"{base}__logical.bit"
        P.patch_file(str(bb), str(out), wid, P.set_logical(P.read_words(nb.parse_file(bb), wid), wd, addr, lw[addr]))
        x, y = out.read_bytes(), cb.read_bytes()
        dm = re.search(rb"Date: [^\x00]*\x00", y)
        diff = [i for i in range(len(x)) if x[i] != y[i]]
        same = changed == [addr] and all(dm.start() <= i < dm.end() for i in diff)
        log.info("logical x%d word %d: Diamond changed logical words %s; patched vs Diamond: %d differing bytes, "
                 "all in Date field: %s", wd, addr, changed, len(diff), same)
        ok &= same
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["build", "compare", "patch"])
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    log = E.setup_logging()
    names = a.only or list(VARIANTS)
    if a.cmd == "build":
        bad = [n for n in names if build(n, log, a.force) is None]
        return 1 if bad else 0
    if a.cmd == "patch":
        return patch_check(log)
    import re
    import native_config
    import toolchain
    res = {}
    for n in names:
        bit = WORK / n / "impl1" / "fuzz_impl1.bit"
        if not bit.exists():
            continue
        text, pb, _b = native_config.config_from_file(
            str(bit), device=E.DEVICE, db_root=toolchain.trellis_dbroot())
        bram = native_config.build_bram_data(pb, 1024)
        wids = {m.group(1): int(m.group(2), 2) for m in re.finditer(
            r"\.tile (\S+:EBR1)\n(?:.*\n)*?word: EBR\.WID ([01]+)", text)}
        res[n] = {"tiles_wid": wids, "write_indices": sorted(bram), "inst": {}}
        for u, _p, _w, seed, chg, site in VARIANTS[n]:
            want = words_for(seed, chg)
            hit = {i: sum(1 for x, y in zip(b, want) if x == y) for i, b in bram.items()}
            res[n]["inst"][u] = {"site": site, "match": hit}
        log.info("%s: EBR1 tile WIDs %s; write indices %s; per-instance matching words %s", n, wids,
                 sorted(bram), {u: v["match"] for u, v in res[n]["inst"].items()})
    (WORK / "compare.json").write_text(json.dumps(res, indent=1, sort_keys=True))


if __name__ == "__main__":
    sys.exit(main() or 0)
