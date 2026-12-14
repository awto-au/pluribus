#!/usr/bin/env python3.15t
"""Specimen builds for the Cyclone IV GX hard blocks: MAC (embedded multiplier), PLL, M9K feature pairs (#169).

  python3.15t scripts/cycloneiv_clean_hardblocks_build.py gen   <set>
  python3.15t scripts/cycloneiv_clean_hardblocks_build.py build <set> [--jobs N]     # detached: setsid, log tmp/logs/cycloneiv_clean_hardblocks_build.log
Sets: mac, pll, m9k.  Design prefix gxhb_.  ONE feature per pair; every pair shares the base's top-level ports and (for M9K) the site.
Quartus steps, stall guard (60 s) and overall limits come from cycloneiv_fuzz.build_one (OVERALL_GX_S: 3x worst measured step).
"""
import argparse
import logging
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import cycloneiv_fuzz as fz  # noqa: E402
import cycloneiv_m9k as m9  # noqa: E402

log = logging.getLogger("hb_build")
CORPUS = REPO / "corpus" / "cycloneiv"

# --- MAC: altmult_add, one multiplier per block unless stated; one parameter differs per specimen
MAC_BASE = {"number_of_multipliers": 1, "width_a": 18, "width_b": 18, "width_result": 36, "representation_a": "UNSIGNED",
            "representation_b": "UNSIGNED", "input_register_a0": "UNREGISTERED", "input_register_b0": "UNREGISTERED",
            "multiplier_register0": "UNREGISTERED", "output_register": "UNREGISTERED", "signed_register_a": "UNREGISTERED",
            "signed_register_b": "UNREGISTERED", "port_signa": "PORT_UNUSED", "port_signb": "PORT_UNUSED"}
MAC_SPECS = [
    ("signed_a", {"representation_a": "SIGNED"}),
    ("signed_b", {"representation_b": "SIGNED"}),
    ("signed_ab", {"representation_a": "SIGNED", "representation_b": "SIGNED"}),
    ("in_a_reg", {"input_register_a0": "CLOCK0"}),
    ("in_b_reg", {"input_register_b0": "CLOCK0"}),
    ("mult_reg", {"multiplier_register0": "CLOCK0"}),
    ("out_reg", {"output_register": "CLOCK0"}),
    ("w9", {"width_a": 9, "width_b": 9, "width_result": 18}),
    ("w10", {"width_a": 10, "width_b": 10, "width_result": 20}),
    ("w9x18", {"width_a": 9, "width_b": 18, "width_result": 27}),
    ("w36", {"width_a": 36, "width_b": 36, "width_result": 72}),
    ("dyn_signa", {"port_signa": "PORT_USED"}),
    ("dyn_signb", {"port_signb": "PORT_USED"}),
    ("two_mult_w9", {"number_of_multipliers": 2, "width_a": 9, "width_b": 9, "width_result": 18}),
    ("w9_in_reg", {"width_a": 9, "width_b": 9, "width_result": 18, "input_register_a0": "CLOCK0", "input_register_b0": "CLOCK0"}),
]
MAC_NULL = [("null_seed", {})]

# --- MACX (#169): control-group pairs at one pinned site.  Every design has the same ports (clk, en, rst, sa, sb, da, db); one connection differs per pair.
# Features are expressed as netlist inversions / port connections the fitter may absorb into MAC groups (CLK / CE / CLR invert, IREG_SIGN, clear fast mux, data invert)
MACX_SITE = (103, 87)
MACX_REG = {"input_register_a0": "UNREGISTERED", "output_register": "CLOCK0"}
MACX_SPECS = [   # (name, base name, parameter overrides, connection overrides, extra qsf)
    ("base0", None, MACX_REG, {}, []),
    ("clkinv", "base0", MACX_REG, {"clk": "~clk"}, []),
    ("ena", "base0", dict(MACX_REG), {"ena": "en"}, []),
    ("enainv", "ena", dict(MACX_REG), {"ena": "~en"}, []),
    ("aclr", "base0", dict(MACX_REG, output_aclr="ACLR0"), {"aclr": "rst"}, []),
    ("aclrinv", "aclr", dict(MACX_REG, output_aclr="ACLR0"), {"aclr": "~rst"}, []),
    ("aclrglob", "aclr", dict(MACX_REG, output_aclr="ACLR0"), {"aclr": "rst"}, ["set_instance_assignment -name GLOBAL_SIGNAL GLOBAL_CLOCK -to rst"]),
    ("aclrloc", "aclr", dict(MACX_REG, output_aclr="ACLR0"), {"aclr": "rst"}, ["set_instance_assignment -name GLOBAL_SIGNAL OFF -to rst"]),
    ("dynsab", None, {"port_signa": "PORT_USED", "port_signb": "PORT_USED"}, {"signa": "sa", "signb": "sb"}, []),
    ("sregab", "dynsab", {"port_signa": "PORT_USED", "port_signb": "PORT_USED", "signed_register_a": "CLOCK0", "signed_register_b": "CLOCK0"}, {"signa": "sa", "signb": "sb"}, []),
    ("sregb", "dynsab", {"port_signa": "PORT_USED", "port_signb": "PORT_USED", "signed_register_b": "CLOCK0"}, {"signa": "sa", "signb": "sb"}, []),
    ("plain", None, {}, {}, []),
    ("invda", "plain", {}, {"da": "~da"}, []),
    ("invdb", "plain", {}, {"db": "~db"}, []),
]
# Constant DATAB coefficient (#197): unselected data row, not inverted -> 1 / inverted -> 0; "mix" has both values
MACCONST = {"mix": "18'h2A5A5", "ones": "18'h3FFFF", "zero": "18'h0"}


# M9K write-enable polarity ground truth (#181 item 7): one wren expression differs per specimen, altsyncram at the default site
# (name, mode base, {wren_a / wren_b expression}); bases are the same mode with plain wea / web
M9KWE_SPECS = [
    ("s_inv", "s", {"a": "~wea"}), ("s_c0", "s", {"a": "1'b0"}), ("s_c1", "s", {"a": "1'b1"}),
    ("d_inv", "d", {"a": "~wea"}),
    ("b_inva", "b", {"a": "~wea"}), ("b_invb", "b", {"b": "~web"}), ("b_invab", "b", {"a": "~wea", "b": "~web"}),
    ("b_c0b", "b", {"b": "1'b0"}), ("b_c1b", "b", {"b": "1'b1"}),
    ("b_c0a", "b", {"a": "1'b0"}), ("b_c1a", "b", {"a": "1'b1"}),
]
# other sites for the TDP invert pairs: the WE line allocation (gi 9 / gi 11 per port) is the fitter's choice
M9KWE_SITES = ("M9K_X65_Y7_N0", "M9K_X7_Y10_N0", "M9K_X110_Y90_N0", "M9K_X36_Y40_N0", "M9K_X94_Y60_N0")


def m9kwe_design(bk, ov, site=m9.SITE):
    v, q = m9.mode_design(m9.MODE_BASES[bk], site)
    for p, e in ov.items():
        v = v.replace(f".wren_{p}(we{p})", f".wren_{p}({e})")
    return v, q


# M9K control ground truth (#198): output clear, read enable, address stall, clock enable.  altsyncram via m9.mode_design, one control
# expression / parameter differs per specimen; every design has the same top-level ports (wea web ce0..ce3 ac0 ac1 rea reb sta stb).
M9KCTL_SETS = ("m9kclr", "m9kre", "m9kst", "m9kce")
M9KCTL_SITES = ("M9K_X65_Y7_N0", "M9K_X7_Y10_N0", "M9K_X110_Y90_N0", "M9K_X36_Y40_N0", "M9K_X94_Y60_N0")
M9KCTL_IN = "input ac1, input ce2, input ce3, input rea, input reb, input sta, input stb, "
EXPR = {"r": "{s}", "i": "~{s}", "z": "1'b0", "o": "1'b1"}      # routed | inverted routed | constant 0 | constant 1
CLR_BASE = {"s": {"outdata_reg_a": "CLOCK0"}, "d": {"outdata_reg_b": "CLOCK0"}, "b": {"outdata_reg_a": "CLOCK0", "outdata_reg_b": "CLOCK0"}}
CE_BASE = {"s": {}, "d": {}, "b": {}, "so": {"outdata_reg_a": "CLOCK0"}, "do": {"outdata_reg_b": "CLOCK0"},
           "bo": {"outdata_reg_a": "CLOCK0", "outdata_reg_b": "CLOCK0"},
           "b1o": {"address_reg_b": "CLOCK1", "indata_reg_b": "CLOCK1", "wrcontrol_wraddress_reg_b": "CLOCK1", "byteena_reg_b": "CLOCK1", "outdata_reg_a": "CLOCK0", "outdata_reg_b": "CLOCK1"}, "d1": {"address_reg_b": "CLOCK1", "outdata_reg_b": "CLOCK1"},
           "b1": {"address_reg_b": "CLOCK1", "indata_reg_b": "CLOCK1", "wrcontrol_wraddress_reg_b": "CLOCK1", "byteena_reg_b": "CLOCK1", "outdata_reg_b": "CLOCK1"}}


RD_BASE = {"d": {"rdcontrol_reg_b": "CLOCK0"}}      # SDP rden_b must share the read-address clock (Quartus error 272006 otherwise)


ALT = "ALTERNATE"     # clock_enable_*: ALTERNATE moves the enable from clocken0/1 to clocken2/3
CE_BASE.update({
    "sa": {"clock_enable_input_a": ALT}, "sab": {"outdata_reg_a": "CLOCK0", "clock_enable_output_a": ALT},
    "saab": {"outdata_reg_a": "CLOCK0", "clock_enable_input_a": ALT, "clock_enable_output_a": ALT},
    "da": {"clock_enable_input_b": ALT}, "d1a": {"address_reg_b": "CLOCK1", "outdata_reg_b": "CLOCK1", "clock_enable_input_b": ALT},
    "d1ab": {"address_reg_b": "CLOCK1", "outdata_reg_b": "CLOCK1", "clock_enable_output_b": ALT},
    "ba": {"clock_enable_input_a": ALT, "clock_enable_input_b": ALT},
    "b1a": {"address_reg_b": "CLOCK1", "indata_reg_b": "CLOCK1", "wrcontrol_wraddress_reg_b": "CLOCK1", "byteena_reg_b": "CLOCK1", "outdata_reg_a": "CLOCK0",
            "outdata_reg_b": "CLOCK1", "clock_enable_input_a": ALT, "clock_enable_input_b": ALT, "clock_enable_output_a": ALT, "clock_enable_output_b": ALT}})


def m9kctl_design(bk, params, edits=(), extras=(), site=m9.SITE):
    """edits = [(old, new)] on the mode_design text; extras = port strings appended to the altsyncram port list."""
    v, q = m9.mode_design(dict(m9.MODE_BASES[bk[0]], **params), site)
    v = v.replace(", .aclr0(ac0)", "").replace("input ac0, ", "input ac0, " + M9KCTL_IN, 1)
    for o, n in edits:
        assert o in v, o
        v = v.replace(o, n, 1)
    if extras:
        v = v.replace(");\nendmodule", ", " + ", ".join(extras) + ");\nendmodule")
    return v, q


def m9kctl_spec(which, bk, items):
    """items = [(key, expr code)] -> (params, edits, extras); key per set: clr 'a0' (port, line) | re/st 'a' 'b' | ce '0'..'3'."""
    params, edits, extras, lines = {}, [], [], {}
    for key, code in items:
        if which == "m9kclr":
            port, line = key[0], key[1]
            if port in "AB":                         # address clear (address_aclr_a / _b)
                params[f"address_aclr_{port.lower()}"] = f"CLEAR{line}"
            else:
                params[f"outdata_aclr_{port}"] = f"CLEAR{line}"
            lines[line] = EXPR[code].format(s=f"ac{line}")
        elif which == "m9kre":
            extras.append(f".rden_{key}({EXPR[code].format(s='re' + key)})")
        elif which == "m9kst":
            extras.append(f".addressstall_{key}({EXPR[code].format(s='st' + key)})")
        elif which == "m9kce":
            if code == "n":
                if key == "0":
                    edits.append((".clocken0(ce0), ", ""))
            elif key == "0":
                edits.append((".clocken0(ce0)", f".clocken0({EXPR[code].format(s='ce0')})"))
            else:
                extras.append(f".clocken{key}({EXPR[code].format(s='ce' + key)})")
    extras += [f".aclr{ln}({e})" for ln, e in sorted(lines.items())]
    return params, edits, extras


def m9kctl_items():
    """{set: [(topology, [(key, code)], site-variants?)]}"""
    out = {}
    out["m9kclr"] = [("s", [("a0", c)], False) for c in "rizo"] + [("s", [("a1", c)], False) for c in "ri"] + \
        [("d", [("b0", c)], False) for c in "rizo"] + [("d", [("b1", c)], False) for c in "rizo"] + \
        [("b", [("a0", c)], False) for c in "rizo"] + [("b", [("b1", c)], False) for c in "rizo"] + \
        [("b", [("a0", "r"), ("b0", "r")], False), ("b", [("a0", "r"), ("b0", "i")], False)] + \
        [("b", [("a0", x), ("b1", y)], True) for x in "ri" for y in "ri"] + [("b", [("a1", "r"), ("b0", "r")], True), ("b", [("a1", "i"), ("b0", "r")], True),
                                                                              ("b", [("a1", "r"), ("b0", "i")], True)] + \
        [("b", [("a0", "z"), ("b1", "r")], False), ("b", [("a0", "o"), ("b1", "r")], False), ("b", [("a0", "r"), ("b1", "z")], False), ("b", [("a0", "r"), ("b1", "o")], False)]
    out["m9kclr"] += [("s", [("A0", c)], False) for c in "ri"] + [("d", [("B0", c)], False) for c in "ri"] + [("d", [("B1", "r")], False),
                      ("b", [("A0", "r")], False), ("b", [("B1", "r")], False), ("b", [("A0", "r"), ("B1", "r")], False),
                      ("d", [("b0", "r"), ("B1", "r")], False), ("d", [("b1", "r"), ("B0", "r")], False), ("d", [("b0", "r"), ("B0", "r")], False)]
    for w in ("m9kre", "m9kst"):
        out[w] = [("s", [("a", c)], False) for c in "rizo"] + [("d", [("b", c)], False) for c in "rizo"] + \
            [("b", [("a", c)], False) for c in "rizo"] + [("b", [("b", c)], False) for c in "rizo"] + \
            [("b", [("a", x), ("b", y)], True) for x in "ri" for y in "ri"] + \
            [("b", [("a", "z"), ("b", "r")], False), ("b", [("a", "o"), ("b", "r")], False), ("b", [("a", "r"), ("b", "z")], False), ("b", [("a", "r"), ("b", "o")], False)]
    out["m9kce"] = [(t, [("0", c)], False) for t in ("s", "d", "b") for c in "rizon"] + \
        [("d1", [("0", "r"), ("1", c)], False) for c in "rizo"] + [("d1", [("0", c), ("1", "r")], False) for c in "izo"] + \
        [("b1", [("0", x), ("1", y)], True) for x in "ri" for y in "ri"] + \
        [("b1", [("0", x), ("1", y)], False) for x, y in (("z", "r"), ("o", "r"), ("r", "z"), ("r", "o"), ("n", "r"), ("r", "n"))] + \
        [(t, [("2", c)], False) for t in ("so", "do", "bo", "b1o") for c in "rizo"] + \
        [(t, [("3", c)], False) for t in ("d1", "b1o") for c in "rizo"] + \
        [("b1o", [("2", x), ("3", y)], True) for x in "ri" for y in "ri"] + \
        [(t, [("2", c)], False) for t in ("sa", "sab", "saab", "da", "ba", "b1a") for c in "rizo"] + \
        [(t, [("3", c)], False) for t in ("da", "d1a", "d1ab", "ba", "b1a") for c in "rizo"] + \
        [("saab", [("2", "r"), ("0", c)], False) for c in "izo"] + \
        [("b1a", [("2", x), ("3", y)], True) for x in "ri" for y in "ri"] + [("b1a", [("0", "r"), ("2", "r"), ("3", "r")], False)]
    return out


def m9kctl_specs(which):
    """[(base name, specimen name, (verilog, qsf) base, (verilog, qsf) specimen, purpose)].  Clear specimens also get a `_L` twin with the clear
    input kept off the global network (the fitter promotes a clear input to a clock-control buffer by default)."""
    out = []
    for topo, items, sited in m9kctl_items()[which]:
        tag = "_".join(f"{k}{c}" for k, c in items)
        for st in ((None,) + M9KCTL_SITES if sited else (None,)):
            site = st or m9.SITE
            sx = "" if st is None else "_" + st.replace("M9K_", "").replace("_N0", "").lower()
            base_p = (CLR_BASE if which == "m9kclr" else CE_BASE if which == "m9kce" else RD_BASE).get(topo if which == "m9kce" else topo[0], {})
            sp = m9kctl_spec(which, topo, items)
            for loc in ((False, True) if which == "m9kclr" and not sited and any(c in "ri" for _, c in items) else (False,)):
                lx = "_L" if loc else ""
                xq = [f"set_instance_assignment -name GLOBAL_SIGNAL OFF -to ac{n}" for n in (0, 1)] if loc else []
                vb = m9kctl_design(topo, base_p, site=site)
                vs = m9kctl_design(topo, dict(base_p, **sp[0]), sp[1], sp[2], site)
                out.append((f"gxhb_{which}_base_{topo}{sx}{lx}", f"gxhb_{which}_{topo}_{tag}{sx}{lx}", (vb[0], vb[1] + xq), (vs[0], vs[1] + xq),
                            f"m9k {which} {topo} {tag}{sx}{lx}"))
    return out

def macx_design(prm, conn, seed=1):
    prm = dict(MAC_BASE, **prm)
    pl = ",\n    ".join(f".{k}({v if isinstance(v, int) else chr(34) + v + chr(34)})" for k, v in prm.items())
    pl += ',\n    .intended_device_family("Cyclone IV GX"),\n    .lpm_type("altmult_add")'
    c = {**dict(clk="clk", ena="1'b1", aclr="1'b0", da="da", db="db"), **conn}
    ports = [f".clock0({c['clk']})", f".ena0({c['ena']})", f".aclr0({c['aclr']})", f".dataa({c['da']})", f".datab({c['db']})"]
    if "signa" in c:
        ports.append(f".signa({c['signa']})")
    if "signb" in c:
        ports.append(f".signb({c['signb']})")
    ports.append(".result(r)")
    v = ("module top(input clk, input en, input rst, input sa, input sb, input [17:0] da, input [17:0] db, output [35:0] r);\n"
         f"  altmult_add #(\n    {pl}\n  ) mac (\n    {', '.join(ports)});\nendmodule\n")
    x, y = MACX_SITE
    loc = [f"set_location_assignment DSPMULT_X{x}_Y{y}_N0 -to mac|auto_generated|ded_mult1|mac_mult2",
           f"set_location_assignment DSPOUT_X{x}_Y{y}_N2 -to mac|auto_generated|ded_mult1|mac_out3"]
    return v, [f"set_global_assignment -name SEED {seed}"] + loc


def mac_design(prm, seed=1):
    n, wa, wb, wr = prm["number_of_multipliers"], prm["width_a"], prm["width_b"], prm["width_result"]
    pl = ",\n    ".join(f".{k}({v if isinstance(v, int) else chr(34) + v + chr(34)})" for k, v in prm.items())
    pl += ',\n    .intended_device_family("Cyclone IV GX"),\n    .lpm_type("altmult_add")'
    ports = [".clock0(clk)", ".ena0(1'b1)", ".aclr0(1'b0)"]
    dec = []
    for i in range(n):
        ports += [f".dataa({{{'da' if i == 0 else 'da2'}}})" if n > 1 else ".dataa(da)",
                  f".datab({{{'db' if i == 0 else 'db2'}}})" if n > 1 else ".datab(db)"]
    if n > 1:
        ports = [".clock0(clk)", ".ena0(1'b1)", ".aclr0(1'b0)", ".dataa({da2, da})", ".datab({db2, db})"]
    if prm["port_signa"] == "PORT_USED":
        ports.append(".signa(sa)")
    if prm["port_signb"] == "PORT_USED":
        ports.append(".signb(sb)")
    ports.append(f".result(r)")
    v = (f"module top(input clk, input sa, input sb, input [{wa - 1}:0] da, input [{wb - 1}:0] db, "
         f"input [{wa - 1}:0] da2, input [{wb - 1}:0] db2, output [{wr * n - 1}:0] r);\n"
         f"  altmult_add #(\n    {pl}\n  ) mac (\n    {', '.join(ports)});\nendmodule\n")
    return v, [f"set_global_assignment -name SEED {seed}"]


# --- PLL: altpll megafunction, one parameter differs per specimen
PLL_BASE = {"operation_mode": "NORMAL", "pll_type": "AUTO", "compensate_clock": "CLK0", "inclk0_input_frequency": 20000,
            "clk0_multiply_by": 2, "clk0_divide_by": 1, "clk0_phase_shift": "0", "clk0_duty_cycle": 50, "bandwidth_type": "AUTO"}
PLL_SPECS = [
    ("m3", {"clk0_multiply_by": 3}),
    ("m4", {"clk0_multiply_by": 4}),
    ("m5", {"clk0_multiply_by": 5}),
    ("m8", {"clk0_multiply_by": 8}),
    ("d2", {"clk0_divide_by": 2, "clk0_multiply_by": 2}),
    ("d3", {"clk0_divide_by": 3, "clk0_multiply_by": 2}),
    ("m4d2", {"clk0_multiply_by": 4, "clk0_divide_by": 2}),
    ("m6d3", {"clk0_multiply_by": 6, "clk0_divide_by": 3}),
    ("ph90", {"clk0_phase_shift": "1250"}),
    ("ph180", {"clk0_phase_shift": "2500"}),
    ("duty25", {"clk0_duty_cycle": 25}),
    ("duty75", {"clk0_duty_cycle": 75}),
    ("bw_low", {"bandwidth_type": "LOW"}),
    ("bw_high", {"bandwidth_type": "HIGH"}),
    ("freq25", {"inclk0_input_frequency": 40000}),
    ("freq10", {"inclk0_input_frequency": 10000, "clk0_multiply_by": 2}),
    ("c1", {"clk1_multiply_by": 1, "clk1_divide_by": 2}),
    ("c1m3", {"clk1_multiply_by": 3, "clk1_divide_by": 1}),
    ("src_bypass", {"operation_mode": "SOURCE_SYNCHRONOUS"}),
    ("no_comp", {"operation_mode": "NO_COMPENSATION", "compensate_clock": "UNUSED"}),
    ("zdb", {"operation_mode": "ZERO_DELAY_BUFFER", "compensate_clock": "CLK0"}),
    ("lvds", {"operation_mode": "LVDS", "compensate_clock": "LVDSCLK"}),
]


def pll_design(prm, seed=1):
    pl = ",\n    ".join(f".{k}({v if isinstance(v, int) else chr(34) + v + chr(34)})" for k, v in prm.items())
    pl += ',\n    .intended_device_family("Cyclone IV GX"),\n    .lpm_type("altpll")'
    nclk = 1 + max([int(k[3]) for k in prm if k.startswith("clk") and k.endswith("multiply_by")] + [0])
    outs = " ".join(f"reg q{i}; always @(posedge c[{i}]) q{i} <= ~q{i};" for i in range(nclk))
    v = ("module top(input clk, output [%d:0] q, output l);\n  wire [4:0] c;\n  %s\n  assign q = {%s};\n"
         "  altpll #(\n    %s\n  ) pll (\n    .inclk({1'b0, clk}), .clk(c), .locked(l));\nendmodule\n"
         % (nclk - 1, outs, ", ".join(f"q{i}" for i in reversed(range(nclk))), pl))
    return v, [f"set_global_assignment -name SEED {seed}"]


# --- PLL_6 / PLL_7 (MPLL: no compensation, c0 only) and fabric control ports (areset, pfdena, clkswitch, scan), one port per specimen (#175)
MP_BASE = dict(PLL_BASE, operation_mode="NO_COMPENSATION", compensate_clock="UNUSED")
MP_PORTS = {
    "ar": ({"port_areset": "PORT_USED"}, ["ar"], ".areset(ar)"),
    "pfd": ({"port_pfdena": "PORT_USED"}, ["pf"], ".pfdena(pf)"),
    "sw": ({"port_clkswitch": "PORT_USED", "switch_over_type": "MANUAL", "inclk1_input_frequency": 20000}, ["clk1", "sw"], ".clkswitch(sw)"),
    "scan": ({"port_scanclk": "PORT_USED", "port_scanclkena": "PORT_USED", "port_scandata": "PORT_USED", "port_configupdate": "PORT_USED"},
             ["sck", "sce", "sda", "cfg"], ".scanclk(sck), .scanclkena(sce), .scandata(sda), .configupdate(cfg)"),
}


def pllmp_design(port=None, seed=1, areset_reg=False):
    prm, pins, conn = MP_PORTS[port] if port else ({}, [], "")
    prm = dict(MP_BASE, **prm)
    pl = ",\n    ".join(f".{k}({v if isinstance(v, int) else chr(34) + v + chr(34)})" for k, v in prm.items())
    pl += ',\n    .intended_device_family("Cyclone IV GX"),\n    .lpm_type("altpll")'
    ins = "".join(f", input {p}" for p in pins)
    inclk = "{clk1, clk}" if "clk1" in pins else "{1'b0, clk}"
    v = (f"module top(input clk{ins}, output q0, output l);\n  wire [4:0] c;\n  reg q0r; always @(posedge c[0]) q0r <= ~q0r;\n  assign q0 = q0r;\n"
         f"  altpll #(\n    {pl}\n  ) pll (\n    .inclk({inclk}), .clk(c), .locked(l){', ' + conn if conn else ''});\nendmodule\n")
    return v, [f"set_global_assignment -name SEED {seed}"]


def specs(which):
    """[(base name, specimen name, (verilog, qsf), purpose)]"""
    out = []
    if which == "mac":
        for nm, ov in MAC_SPECS + MAC_NULL:
            base = MAC_BASE
            if nm in ("w9_in_reg",):
                base = dict(MAC_BASE, width_a=9, width_b=9, width_result=18)
            out.append(("gxhb_mac_base" if base is MAC_BASE else "gxhb_mac_base_w9", f"gxhb_mac_{nm}",
                        mac_design(base), mac_design(dict(base, **ov), seed=2 if nm == "null_seed" else 1), f"mac {nm}"))
    elif which == "macpin":
        # fixed MAC site per pair (placement otherwise moves between builds); A/B = two MAC columns
        for tag, x, y in (("a", 103, 87), ("b", 43, 87)):
            loc = [f"set_location_assignment DSPMULT_X{x}_Y{y}_N0 -to mac|auto_generated|ded_mult1|mac_mult2",
                   f"set_location_assignment DSPOUT_X{x}_Y{y}_N2 -to mac|auto_generated|ded_mult1|mac_out3"]
            for nm, ov in MAC_SPECS + MAC_NULL:
                if nm in ("two_mult_w9", "w36", "w9x18", "w9_in_reg"):
                    continue
                vb = mac_design(MAC_BASE)
                vs = mac_design(dict(MAC_BASE, **ov), seed=2 if nm == "null_seed" else 1)
                out.append((f"gxhb_macp{tag}_base", f"gxhb_macp{tag}_{nm}", (vb[0], vb[1] + loc), (vs[0], vs[1] + loc), f"mac {nm} pinned {tag}"))
    elif which == "macx":
        by = {n: (prm, conn, q) for n, _, prm, conn, q in MACX_SPECS}
        for nm, base, prm, conn, q in MACX_SPECS:
            if base is None:
                continue
            bp, bc, bq = by[base]
            vb, vs = macx_design(bp, bc), macx_design(prm, conn)
            out.append((f"gxhb_macx_{base}", f"gxhb_macx_{nm}", (vb[0], vb[1] + bq), (vs[0], vs[1] + q), f"macx {nm} vs {base}"))
        # N1 output / input register of the two-multiplier nine-bit design (unpinned: the base is the existing gxhb_mac_two_mult_w9)
        b2 = dict(MAC_BASE, number_of_multipliers=2, width_a=9, width_b=9, width_result=18)
        for nm, ov in (("two_out_reg", {"output_register": "CLOCK0"}), ("two_in_reg", {"input_register_a0": "CLOCK0", "input_register_b0": "CLOCK0"}),
                       ("two_mult_reg", {"multiplier_register0": "CLOCK0"})):
            out.append(("gxhb_mac_two_mult_w9", f"gxhb_mac_{nm}", mac_design(b2), mac_design(dict(b2, **ov)), f"mac {nm}"))
    elif which == "macconst":
        vb = macx_design({}, {})
        for k, val in MACCONST.items():
            vs = macx_design({}, {"db": val})
            out.append(("gxhb_macx_plain", f"gxhb_macx_constb_{k}", vb, vs, f"macx constant datab {k} vs plain"))
    elif which == "m9kwe":
        for nm, bk, ov in M9KWE_SPECS:
            out.append((f"gxhb_m9kwe_base_{bk}", f"gxhb_m9kwe_{nm}", m9kwe_design(bk, {}), m9kwe_design(bk, ov), f"m9k write enable {nm} vs plain"))
        for st in M9KWE_SITES:
            t = st.replace("M9K_", "").replace("_N0", "").lower()
            for nm, bk, ov in M9KWE_SPECS:
                if nm in ("b_inva", "b_invb", "b_invab"):
                    out.append((f"gxhb_m9kwe_base_{bk}_{t}", f"gxhb_m9kwe_{nm}_{t}", m9kwe_design(bk, {}, st), m9kwe_design(bk, ov, st), f"m9k write enable {nm} at {st}"))
    elif which in M9KCTL_SETS:
        out = m9kctl_specs(which)
    elif which == "pllsite":
        for k in range(1, 9):
            out.append(("gxhb_pll_base", f"gxhb_pllsite_{k}", pll_design(PLL_BASE),
                        (pll_design(PLL_BASE)[0], pll_design(PLL_BASE)[1] + [f"set_location_assignment PLL_{k} -to pll|auto_generated|pll1"]), f"pll at PLL_{k}"))
    elif which == "pllmp":
        loc = lambda k: [f"set_location_assignment PLL_{k} -to pll|auto_generated|pll1"]      # noqa: E731
        vb = pllmp_design()
        for k in (6, 7):
            out.append(("gxhb_pllmp_base", f"gxhb_pllmp_site{k}", (vb[0], vb[1] + loc(1)), (vb[0], vb[1] + loc(k)), f"mpll at PLL_{k}"))
        for port in MP_PORTS:
            vp = pllmp_design(port)
            out.append(("gxhb_pllmp_base", f"gxhb_pllmp_{port}", (vb[0], vb[1] + loc(1)), (vp[0], vp[1] + loc(1)), f"pll port {port}"))
    elif which == "pll":
        for nm, ov in PLL_SPECS:
            out.append(("gxhb_pll_base", f"gxhb_pll_{nm}", pll_design(PLL_BASE), pll_design(dict(PLL_BASE, **ov)), f"pll {nm}"))
        out.append(("gxhb_pll_base", "gxhb_pll_null_seed", pll_design(PLL_BASE), pll_design(PLL_BASE, seed=2), "pll null seed"))
    return out


def write_all(which):
    names = []
    for base, sp, vb, vs, purpose in specs(which):
        for nm, (v, q), pu in ((base, vb, purpose + " (base)"), (sp, vs, purpose)):
            m9.write_design(nm, v, q, pu, m9.mode_mif(m9.MODE_BASE) if which == "m9kwe" or which in M9KCTL_SETS else None)
            names.append(nm)
    return list(dict.fromkeys(names))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("cmd", choices=["gen", "build"])
    ap.add_argument("set", choices=["mac", "macpin", "macx", "macconst", "m9kwe", "m9kclr", "m9kre", "m9kst", "m9kce", "pll", "pllsite", "pllmp"])
    ap.add_argument("--jobs", type=int, default=12)
    ap.add_argument("--match", default="", help="build only designs whose name contains this substring")
    a = ap.parse_args()
    (REPO / "tmp" / "logs").mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                        handlers=[logging.FileHandler(REPO / "tmp" / "logs" / "cycloneiv_clean_hardblocks_build.log"), logging.StreamHandler()])
    names = write_all(a.set)
    if a.cmd == "build":
        todo = [n for n in names if a.match in n and not (CORPUS / n / "bitstream.rbf").exists()]
        res = m9.build(todo, min(a.jobs, 12))
        log.info("built %d, failed %s", len(todo), {n: f for n, f in res.items() if f})


if __name__ == "__main__":
    main()
