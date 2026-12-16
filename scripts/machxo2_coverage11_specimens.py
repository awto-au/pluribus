#!/usr/bin/env python3.15t
"""Generate coverage11 MachXO2 specimens: corpus/machxo2/coverage11/<name>/ (gitignored, built by Diamond).

Aimed at the never-exercised (dest,src) pairs listed by scripts/machxo2_coverage_gaps.py (LCMXO2-1200 TQFP100).
Each group targets one gap class; steering = LOCATE / USE SECONDARY NET / clock-source mix, Diamond picks routes.
  pcx_*   G_VPRXCLKI#<-{JPCLKT,JLPLLCLK,J[TB]CDIV[X]} index combos, JCLK<-BRANCH_HPBX: 3-8 primary clocks (pad / PLL /
          ECLKSYNCA+CLKDIVC top+bottom), random source order and fabric regions, some clocks also on SP8KC EBR CLK
  ofx_*   <wire><-OFX#: PFUMX / L6MUX21 / LUT4 / FF sources, 24 sinks (LUT input, FF D, CE, LSR) at weighted 2-D offsets
  ebl_*   JC/JD<-JF, JA..JD<-JQ in CIB_EBR*: EBR DO fed straight back to own / next EBR inputs by random permutation
  iof_*   JCE/JLSR/JCLK<-G_HSBX in PIC_*: IFS1P3DX / OFS1P3DX (CE, CD, SCLK) on secondary nets, per pad edge
  sec_*   JCE/JLSR<-G_HSBX in CIB_EBR*: EBR CE / RST / CLK pins on secondary nets
  dly_*   JM# in non-PLC: DELAYD (fabric DEL0-4) / DELAYE / IDDRX2E (fabric ALIGNWD, RST) per pad edge
  syn_*   same constructs as ofx / ebl / pcx, synthesised by Synplify (design.toml synth = "synplify")
Build: python3.15t scripts/machxo2_construct_build.py --dir corpus/machxo2/coverage11
Usage: python3.15t scripts/machxo2_coverage11_specimens.py [--out DIR] [--only pcx ofx ebl iof sec dly syn]
Log:   tmp/logs/machxo2_coverage11_specimens.log
"""
import argparse
import os
import random
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import machxo2_coverage_specimens as CS  # noqa: E402
import machxo2_coverage8_specimens as C8  # noqa: E402
import machxo2_coverage9_specimens as C9  # noqa: E402
import machxo2_coverage10_specimens as C10  # noqa: E402

LOG = os.path.join(REPO, "tmp", "logs", "machxo2_coverage11_specimens.log")
PCLK, FREE, FF, REGION = C8.PCLK, C8.FREE, C8.FF, C8.REGION
FFP, FFI, PLLV, EBR_COLS = C10.FFP, C10.FFI, C10.PLLV, C10.EBR_COLS
REGS = ["ul", "ur", "ll", "lr", "all"]
SYN = set()   # design names written with synth = "synplify"


class D(C10.D):
    """coverage10 design builder; write() stamps profile coverage11 (+ synth)."""

    def write(self, out, name, note):
        super().write(out, name, note)
        p = os.path.join(out, name, "design.toml")
        t = open(p).read().replace("coverage10", "coverage11")
        if name in SYN or name.startswith("syn_"):
            t += 'synth = "synplify"\n'
        open(p, "w").write(t)
        return name

    def chain(self, n, din, clk, region="all", tag="c"):
        """n-FF chain clocked by `clk`, slices drawn from `region`; returns last Q."""
        prev = din
        for _ in range(n):
            cand = [s for s in self.slices if s[0] in REGION[region]]
            if not cand:
                cand = self.slices
            s = self.rng.choice(cand)
            self.slices.remove(s)
            self.n += 1
            q = self.wire(f"{tag}{self.n}_q")
            self.v.append("  " + FF % (f"{tag}{self.n}", prev, clk, q))
            self.lp.append(f'LOCATE COMP "{tag}{self.n}" SITE "R{s[0][0]}C{s[0][1]}{s[1]}";')
            prev = q
        return prev


# ------------------------------------------------------------------------------------------ clock-index combos
def pcx_design(out, k, synth=False):
    rng = random.Random(21000 + k)
    d = D(rng)
    padk = [p for p in PCLK if PCLK[p] != "88"]
    ecp = rng.sample(["T2_0", "T2_1", "T1_0", "T3_1", "T3_0"], rng.choice([1, 2, 2]))
    n = 3 + k % 6
    srcs, head = [], ""
    for i, pk in enumerate(rng.sample([p for p in padk if p not in ecp], rng.randint(1, min(4, n - 1)))):
        d.fixed.append((f"gc{i}", PCLK[pk]))
        d.ins.append((f"gc{i}", None))
        srcs.append(f"gc{i}")
    if rng.random() < 0.7:
        head += PLLV
        srcs += rng.sample(["p0", "p1", "p2", "p3"], rng.randint(1, 3))
    for i, pk in enumerate(ecp):
        if rng.random() < 0.85:
            d.fixed.append((f"ec{i}", PCLK[pk]))
            d.ins.append((f"ec{i}", None))
            div = rng.choice(["2.0", "3.5", "4.0"])
            head += (f"  wire gnd_{i}; assign gnd_{i} = 1'b0; wire eo{i}, dv{i}, dx{i};\n"
                     f"  ECLKSYNCA ue{i} (.ECLKI(ec{i}), .STOP(gnd_{i}), .ECLKO(eo{i}));\n"
                     f"  CLKDIVC #(.DIV(\"{div}\"), .GSR(\"ENABLED\")) uc{i} (.CLKI(eo{i}), .RST(gnd_{i}), .CDIV1(dv{i}), .CDIVX(dx{i}));\n")
            srcs += rng.sample([f"dv{i}", f"dx{i}"], rng.choice([1, 2]))
    srcs = list(dict.fromkeys(srcs))
    rng.shuffle(srcs)
    srcs = srcs[:max(n, 3)]
    d.head = head
    din = d.inp("din")
    outs = []
    for i, s in enumerate(srcs):
        outs.append(d.chain(rng.choice([20, 32, 48]), din, s, rng.choice(REGS), tag=f"s{i}_"))
    # a few clocks also drive SP8KC EBR CLK (JCLK <- BRANCH_HPBX, G_EBRG*CLK)
    cols = rng.sample(EBR_COLS, min(len(EBR_COLS), rng.randint(1, 4)))
    for j, col in enumerate(cols):
        s = srcs[j % len(srcs)]
        b = d.lfsr_bank(24, din, clk=s, loc=False, tag=f"e{j}_")
        o = [d.wire(f"eo{j}_{i}") for i in range(9)]
        d.v.append(f'  SP8KC #(.DATA_WIDTH(9), .REGMODE("NOREG"), .CSDECODE("0b000"), .WRITEMODE("NORMAL"), .GSR("DISABLED"),'
                   f' .RESETMODE("SYNC")) eb{j} (.CLK({s}), .CE({b[0]}), .OCE({b[1]}), .WE({b[2]}), .CS0({b[3]}), .CS1({b[4]}), .CS2({b[5]}), .RST({b[6]}),'
                   f" {C10.pins('DI', 9, b, 7)}, {C10.pins('AD', 13, b, 11)}, {', '.join(f'.DO{i}({o[i]})' for i in range(9))});")
        d.lp.append(f'LOCATE COMP "eb{j}" SITE "EBR_R6C{col}";')
        outs.append(d.chain(2, o[0], s, "all", tag=f"eq{j}_"))
        outs += o[1:3]
    d.sink(outs)
    nm = f"{'syn_' if synth else ''}pcx_{k}_{len(srcs)}"
    return d.write(out, nm, f"{len(srcs)} clock sources {srcs}; {len(cols)} EBR on clock")


def pcx_specimens(out):
    return [pcx_design(out, k) for k in range(96)]


# ------------------------------------------------------------------------------------------ OFX / source fan-out
def ofx_design(out, name, kind, letter, src, seed, nsink=24):
    rng = random.Random(seed)
    tg = C9.offsets(rng, src, nsink, rmax=7)
    ins = ["a", "b", "c", "d", "e", "f", "g"]
    sv, lp_s = C9.source_vlog(kind, letter, src)
    body, lp_f, qs = [], [], []
    for i, t in enumerate(tg):
        prev = f"q{i - 1}" if i else "a"
        style = (i + seed) % 4
        if kind == "l6mux":
            style = 0      # LSE drops the whole L6MUX21 cone when sinks use sig as D / CE / CD
        if style == 0:      # sig into LUT input
            body.append(f"  wire q{i}, dd{i};\n  assign dd{i} = sig ^ {prev};\n  {FF % (f'f{i}', f'dd{i}', 'clk', f'q{i}')}")
        elif style == 1:    # sig straight to FF D (DI / M path)
            body.append(f"  wire q{i};\n  {FF % (f'f{i}', 'sig', 'clk', f'q{i}')}")
        elif style == 2:    # sig as CE
            body.append(f"  wire q{i};\n  {FFP % (f'f{i}', prev, 'sig', 'clk', f'q{i}')}")
        else:               # sig as sync clear
            body.append(f"  wire q{i};\n  {FFI % (f'f{i}', prev, 'sig', 'clk', f'q{i}')}")
        lp_f.append(f'LOCATE COMP "f{i}" SITE "R{t[0]}C{t[1]}{rng.choice("ABCD")}";')
        qs.append(f"q{i}")
    outs = [f"o{i}" for i in range(len(qs))]
    assigns = "".join(f"  assign {o} = {q};\n" for o, q in zip(outs, qs))
    v = (f"module top (clk, {', '.join(ins)}, {', '.join(outs)});\n  input clk, {', '.join(ins)};\n"
         f"  output {', '.join(outs)};\n  wire sig;\n" + sv + "\n".join(body) + "\n" + assigns + "endmodule\n")
    pairs = [("clk", "88")] + [(p, FREE[i]) for i, p in enumerate(ins)] + [(o, FREE[len(ins) + i]) for i, o in enumerate(outs)]
    C9.write(out, name, v, C9.lp_pads(pairs) + lp_s + lp_f, f"{kind} at R{src[0]}C{src[1]}{letter}, {len(tg)} mixed sinks")
    p = os.path.join(out, name, "design.toml")
    t = open(p).read().replace("coverage9", "coverage11")
    if name.startswith("syn_"):
        t += 'synth = "synplify"\n'
    open(p, "w").write(t)
    return name


def ofx_specimens(out, prefix="ofx", per=2, seed0=22000):
    names = []
    rng = random.Random(seed0)
    for kind, letters in (("pfumx", "ABCD"), ("l6mux", "BD")):
        for L in letters:
            for k, src in enumerate(C9.src_tiles(rng, per + 1)):
                names.append(ofx_design(out, f"{prefix}_{kind}_{L}_s{k}", kind, L, src, seed0 + 17 * k + ord(L) + len(kind)))
    return names


# ------------------------------------------------------------------------------------------ EBR output loopback
def ebl_design(out, name, kind, seed, nebr=1, sites=None):
    rng = random.Random(seed)
    d = D(rng)
    din = d.inp("din")
    b = d.lfsr_bank(70, din, loc=False)
    sites = sites or rng.sample(EBR_COLS, nebr)
    prev_o = None
    allo = []
    for j in range(nebr):
        o = [d.wire(f"o{j}_{i}") for i in range(9)] + [d.wire(f"p{j}_{i}") for i in range(9)]
        feed = (prev_o or o)[:]            # chain: previous EBR DO, else own DO (loopback)
        rng.shuffle(feed)
        src = lambda i: feed[i % len(feed)]
        if kind == "sp":
            d.v.append(f'  SP8KC #(.DATA_WIDTH(9), .REGMODE("NOREG"), .CSDECODE("0b000"), .WRITEMODE("NORMAL"), .GSR("DISABLED"),'
                       f' .RESETMODE("SYNC")) u{j} (.CLK(clk), .CE({b[0]}), .OCE({b[1]}), .WE({b[2]}), .CS0({b[3]}), .CS1({b[4]}), .CS2({b[5]}), .RST({b[6]}),'
                       f" {C10.pins('DI', 9, [src(i) for i in range(9)])}, {C10.pins('AD', 13, [src(i) for i in range(9, 22)] )},"
                       f" {', '.join(f'.DO{i}({o[i]})' for i in range(9))});")
        elif kind == "dp":
            d.v.append(f'  DP8KC #(.DATA_WIDTH_A(9), .DATA_WIDTH_B(9), .REGMODE_A("NOREG"), .REGMODE_B("NOREG"), .CSDECODE_A("0b000"), .CSDECODE_B("0b000"),'
                       f' .WRITEMODE_A("NORMAL"), .WRITEMODE_B("NORMAL"), .RESETMODE("SYNC"), .GSR("DISABLED")) u{j} ('
                       f".CEA({b[1]}), .OCEA({b[2]}), .CLKA(clk), .WEA({src(0)}), .CSA0({b[4]}), .CSA1({b[5]}), .CSA2({b[6]}), .RSTA({src(1)}),"
                       f" .CEB({b[8]}), .OCEB({b[9]}), .CLKB(clk), .WEB({src(2)}), .CSB0({b[11]}), .CSB1({b[12]}), .CSB2({b[13]}), .RSTB({src(3)}),"
                       f" {C10.pins('DIA', 9, [src(i + 4) for i in range(9)])}, {C10.pins('DIB', 9, [src(i + 13) for i in range(9)])},"
                       f" {C10.pins('ADA', 13, [src(i + 2) for i in range(13)])}, {C10.pins('ADB', 13, [src(i + 7) for i in range(13)])},"
                       f" {', '.join(f'.DOA{i}({o[i]})' for i in range(9))}, {', '.join(f'.DOB{i}({o[9 + i]})' for i in range(9))});")
        else:   # pdpw
            d.v.append(f'  PDPW8KC #(.DATA_WIDTH_W(18), .DATA_WIDTH_R(18), .REGMODE("NOREG"), .CSDECODE_W("0b000"),'
                       f' .CSDECODE_R("0b000"), .GSR("DISABLED"), .RESETMODE("SYNC")) u{j} ('
                       f".CLKW(clk), .CEW({src(0)}), .CSW0({b[1]}), .CSW1({b[2]}), .CSW2({b[3]}), .RST({src(1)}), .BE0({b[5]}), .BE1({b[6]}),"
                       f" .CLKR(clk), .CER({src(2)}), .OCER({b[8]}), .CSR0({b[9]}), .CSR1({b[10]}), .CSR2({b[11]}),"
                       f" {C10.pins('DI', 18, [src(i) for i in range(18)])}, {C10.pins('ADW', 9, [src(i + 3) for i in range(9)])},"
                       f" {C10.pins('ADR', 13, [src(i + 5) for i in range(13)])}, {', '.join(f'.DO{i}({o[i]})' for i in range(18))});")
        d.lp.append(f'LOCATE COMP "u{j}" SITE "EBR_R6C{sites[j]}";')
        prev_o = o
        allo += o
    d.sink([d.ff(x, tag="o") for x in allo[:18]])
    return d.write(out, name, f"{kind} x{nebr} at EBR cols {sites}: DO fed to inputs {'of next EBR' if nebr > 1 else 'of itself'}")


def ebl_specimens(out, prefix="ebl", seed0=23000):
    names = []
    k = 0
    for kind in ("sp", "dp", "pdpw"):
        for rep in range(6):
            k += 1
            names.append(ebl_design(out, f"{prefix}_{kind}_loop{rep}", kind, seed0 + k))
    for kind in ("sp", "dp", "pdpw"):
        for nebr in (2, 3, 4):
            for rep in range(2):
                k += 1
                names.append(ebl_design(out, f"{prefix}_{kind}_x{nebr}_{rep}", kind, seed0 + k, nebr=nebr))
    return names


# ------------------------------------------------------------------------------------------ IO registers, secondary
def io_reg_design(out, name, edge, mode, seed):
    """IFS1P3DX / OFS1P3DX x4: CE / CD / SCLK from secondary nets (mode bits: 1 CE, 2 CD, 4 SCLK)."""
    rng = random.Random(seed)
    pool = CS.on_edge(edge, FREE)
    other = [p for p in FREE if p not in pool]
    v, pairs = [], [("clk", "88")]
    ins = ["ce", "cd", "sc"] + [f"d{i}" for i in range(4)]
    outs = [f"q{i}" for i in range(4)]
    pads = rng.sample(pool, 8) if len(pool) >= 8 else pool
    ce, cd, sc = ("ce", "cd", "sc")
    for i in range(4):
        sck = "sc" if mode & 4 else "clk"
        if i % 2 == 0:
            v.append(f"  wire m{i};\n  IFS1P3DX u{i} (.D(d{i}), .SP({ce}), .SCLK({sck}), .CD({cd}), .Q(m{i}));\n"
                     f"  OFS1P3DX w{i} (.D(m{i}), .SP({ce}), .SCLK({sck}), .CD({cd}), .Q(q{i}));")
        else:
            v.append(f"  OFS1P3DX w{i} (.D(d{i}), .SP({ce}), .SCLK({sck}), .CD({cd}), .Q(q{i}));")
    pairs += list(zip([f"d{i}" for i in range(4)], pads[:4])) + list(zip(outs, pads[4:8]))
    pairs += list(zip(["ce", "cd", "sc"], other[:3]))
    vv = (f"module top (clk, {', '.join(ins + outs)});\n  input clk, {', '.join(ins)};\n  output {', '.join(outs)};\n"
          + "\n".join(v) + "\nendmodule\n")
    lp = C8.lp_pads(pairs)
    if mode & 1:
        lp.append('USE SECONDARY NET "ce";')
    if mode & 2:
        lp.append('USE SECONDARY NET "cd";')
    if mode & 4:
        lp.append('USE SECONDARY NET "sc";')
    C9.write(out, name, vv, lp, f"IFS/OFS x4 on edge {edge}, secondary mode {mode}")
    p = os.path.join(out, name, "design.toml")
    open(p, "w").write(open(p).read().replace("coverage9", "coverage11"))
    return name


def iof_specimens(out):
    names = []
    for e in "LRTB":
        for mode in range(1, 8):
            names.append(io_reg_design(out, f"iof_{e}_m{mode}", e, mode, 24000 + ord(e) * 10 + mode))
    return names


# ------------------------------------------------------------------------------------------ EBR on secondary nets
def sec_specimens(out):
    names = []
    for k in range(24):
        rng = random.Random(25000 + k)
        d = D(rng)
        d.fixed.append(("ce", FREE[0]))
        d.fixed.append(("rs", FREE[1]))
        d.fixed.append(("gc", PCLK["T2_0"]))
        d.ins += [("ce", None), ("rs", None), ("gc", None)]
        b = d.lfsr_bank(60, d.inp("din"), loc=False)
        n = 1 + k % 4
        o, cols = [], rng.sample(EBR_COLS, n)
        useclk = k % 3 == 0
        for j in range(n):
            q = [d.wire(f"o{j}_{i}") for i in range(9)]
            o += q
            ck = "gc" if useclk and j % 2 == 0 else "clk"
            d.v.append(f'  SP8KC #(.DATA_WIDTH(9), .REGMODE("NOREG"), .CSDECODE("0b000"), .WRITEMODE("NORMAL"), .GSR("DISABLED"),'
                       f' .RESETMODE("SYNC")) u{j} (.CLK({ck}), .CE(ce), .OCE({b[1]}), .WE({b[2]}), .CS0({b[3]}), .CS1({b[4]}), .CS2({b[5]}), .RST(rs),'
                       f" {C10.pins('DI', 9, b, 7 + j)}, {C10.pins('AD', 13, b, 16 + j)}, {', '.join(f'.DO{i}({q[i]})' for i in range(9))});")
            d.lp.append(f'LOCATE COMP "u{j}" SITE "EBR_R6C{cols[j]}";')
        d.sink([d.ff(x, tag="o") for x in o])
        d.lp.append('USE SECONDARY NET "ce";')
        if k % 2 == 0:
            d.lp.append('USE SECONDARY NET "rs";')
        if useclk:
            d.lp.append('USE SECONDARY NET "gc";')
        names.append(d.write(out, f"sec_ebr_{k}_x{n}", f"{n} SP8KC with CE/RST{'/CLK' if useclk else ''} on secondary nets"))
    return names


# ------------------------------------------------------------------------------------------ DELAYF / DELAYG
def dly_design(out, name, edge, kind, seed):
    """kind d = DELAYD (DEL0-4 fabric), e = DELAYE, x = IDDRX2E/ODDRX2E with fabric ALIGNWD/RST + ECLKSYNCA."""
    rng = random.Random(seed)
    pool = CS.on_edge(edge, FREE)
    other = [p for p in FREE if p not in pool]
    pads = rng.sample(pool, 8)
    v, outs, ctl = [], [], []
    extra = []
    for i in range(4):
        if kind == "d":
            pass
        elif kind == "e":
            v.append(f'  wire z{i};\n  DELAYE #(.DEL_MODE("USER_DEFINED"), .DEL_VALUE("DELAY{rng.choice([0, 1, 7, 15, 31])}")) u{i} (.A(d{i}), .Z(z{i}));\n'
                     f"  {FF % (f'f{i}', f'z{i}', 'clk', f'q{i}')}")
            outs.append(f"q{i}")
    if kind in "xd":
        ctl = ["aw", "rs", "ec"] + ([f"dl{j}" for j in range(5)] if kind == "d" else [])
        extra = [("ec", PCLK[rng.choice(["T2_0", "T2_1", "T1_0", "T3_1", "T3_0"])])]
        v.append("  wire gnd; assign gnd = 1'b0; wire eo, dv, dx;\n  ECLKSYNCA ue (.ECLKI(ec), .STOP(gnd), .ECLKO(eo));\n"
                 "  CLKDIVC #(.DIV(\"4.0\"), .GSR(\"ENABLED\")) uc (.CLKI(eo), .RST(gnd), .CDIV1(dv), .CDIVX(dx), .ALIGNWD(aw));")
        for i in range(2):
            dd = f"d{i}"
            if kind == "d":
                dd = f"z{i}"
                v.append(f"  wire z{i};\n  DELAYD ud{i} (.A(d{i}), .DEL0(dl0), .DEL1(dl1), .DEL2(dl2), .DEL3(dl3), .DEL4(dl4), .Z(z{i}));")
            v.append(f"  wire a{i}, b{i}, c{i}, e{i};\n  IDDRX2E u{i} (.D({dd}), .ECLK(eo), .SCLK(dx), .RST(rs), .ALIGNWD(aw), .Q0(a{i}), .Q1(b{i}), .Q2(c{i}), .Q3(e{i}));\n"
                     f"  {FF % (f'f{i}', f'a{i}^b{i}^c{i}^e{i}', 'clk', f'q{i}')}")
            outs.append(f"q{i}")
    ins = [f"d{i}" for i in range(4 if kind == "e" else 2)] + ctl
    pairs = [("clk", "88")] + (list(zip([f"d{i}" for i in range(4)], pads[:4])) if kind == "e" else [])   # x/d: Diamond places the IDDR2 pads
    free_o = pads[4:] + other
    pairs += list(zip([c for c in ctl if c != "ec"], other[:8])) + list(zip(outs, free_o[8:8 + len(outs)]))
    pairs += extra
    vv = (f"module top (clk, {', '.join(ins + outs)});\n  input clk, {', '.join(ins)};\n  output {', '.join(outs)};\n"
          + "\n".join(v) + "\nendmodule\n")
    C9.write(out, name, vv, C8.lp_pads(pairs), f"DELAY kind {kind} on edge {edge}, controls from fabric")
    p = os.path.join(out, name, "design.toml")
    open(p, "w").write(open(p).read().replace("coverage9", "coverage11"))
    return name


def dly_specimens(out):
    return [dly_design(out, f"dly_{k}_{e}", e, k, 26000 + ord(e) + ord(k)) for e in "LRTB" for k in ("e",)]   # d/x (DELAYD + IDDRX2E) fail par: pad / ECLK pin rules, see docs


# ------------------------------------------------------------------------------------------ Synplify twins
def syn_specimens(out):
    names = []
    SYN.add("syn_")
    names += [n for n in ebl_specimens(out, prefix="syn_ebl", seed0=27000) if "x3" in n or "loop0" in n or "x2_0" in n]
    names += [n for n in ofx_specimens(out, prefix="syn_ofx", per=1, seed0=28000)]
    names += [pcx_design(out, 200 + k, synth=True) for k in range(12)]
    return names


def prune_syn(out, keep):
    """ebl_specimens writes every variant; remove the unselected syn_ebl directories."""
    import shutil
    for n in os.listdir(out):
        if n.startswith("syn_ebl") and n not in keep:
            shutil.rmtree(os.path.join(out, n))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=os.path.join(REPO, "corpus", "machxo2", "coverage11"))
    ap.add_argument("--only", nargs="*", help="groups: pcx ofx ebl iof sec dly syn")
    a = ap.parse_args()
    groups = {"pcx": pcx_specimens, "ofx": lambda o: ofx_specimens(o, "ofx", 3, 22000), "ebl": ebl_specimens,
              "iof": iof_specimens, "sec": sec_specimens, "dly": dly_specimens, "syn": syn_specimens}
    names = []
    for g, f in groups.items():
        if not a.only or g in a.only:
            r = f(a.out)
            if g == "syn":
                prune_syn(a.out, set(r))
            names += r
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    open(LOG, "w").write("\n".join(names) + "\n")
    print(f"{len(names)} specimens in {a.out}")


if __name__ == "__main__":
    main()
