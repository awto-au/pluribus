#!/usr/bin/env python3.15t
"""Generate coverage10 MachXO2 specimens: corpus/machxo2/coverage10/<name>/ (gitignored, built by Diamond).

Real-design style constructs (LCMXO2-1200 TQFP100) aimed at hidden faults, not pair counts. Every hard-block pin is
driven from / observed by a randomly LOCATEd fabric FF (long, unusual routes) instead of tied to gnd:
  ebf_*   EBR in DP8KC / PDPW8KC / SP8KC / FIFO8KB, all widths, every EBR site, all pins fabric-driven
  dram_*  DPR16X4C / SPR16X4C (1-4 instances), all pins fabric-driven
  dense_* 300-1200 LUT4+FF random networks (up to 94 % of the 1280 slices), global / local / 4 CE + 4 LSR nets / 2 clocks
  mix_*   behavioural UART / SPI / FIFO / PWM / CRC / FSM / I2C-bitbang blocks, LSE
  clkm_*  5-8 clock sources (pad, PLL, CLKDIVC, OSCH, DCCA, DCMA) each used as clock, CE, LSR or data
  efb_*   EFB (I2C1/I2C2/SPI/TC/UFM) with fabric-driven wishbone / PLL / TC pins
  misc_*  GSR / SGSR / TSALL / PUR / OSCH STDBY / JTAGF with fabric-driven pins, mixed with clock chains
Steering = LOCATE only; Diamond picks routes.
Build: python3.15t scripts/machxo2_construct_build.py --dir corpus/machxo2/coverage10
Usage: python3.15t scripts/machxo2_coverage10_specimens.py [--out DIR] [--only ebf dram dense mix clkm efb misc]
Log:   tmp/logs/machxo2_coverage10_specimens.log
"""
import argparse
import os
import random
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import machxo2_coverage_specimens as CS  # noqa: E402
import machxo2_coverage8_specimens as C8  # noqa: E402

LOG = os.path.join(REPO, "tmp", "logs", "machxo2_coverage10_specimens.log")
PCLK, FREE, FF = C8.PCLK, C8.FREE, C8.FF
FFP = 'FD1P3AX #(.GSR("DISABLED")) %s (.D(%s), .SP(%s), .CK(%s), .Q(%s));'
FFI = 'FD1P3IX #(.GSR("DISABLED")) %s (.D(%s), .SP(1\'b1), .CD(%s), .CK(%s), .Q(%s));'
EBR_COLS = [1, 4, 7, 10, 14, 17, 20]
ALLSL = [(t, ch) for t in CS.PLC for ch in "ABCD"]
PLLV = ("  wire gnd; assign gnd = 1'b0;\n  wire vcc; assign vcc = 1'b1;\n  wire p0, p1, p2, p3, lk, il, rf, fb;\n"
        "  EHXPLLJ #(.CLKI_DIV(1), .CLKFB_DIV(1), .CLKOP_DIV(1), .CLKOP_ENABLE(\"ENABLED\"), .FEEDBK_PATH(\"CLKOP\"),"
        " .CLKOS_DIV(4), .CLKOS_ENABLE(\"ENABLED\"), .CLKOS2_DIV(2), .CLKOS2_ENABLE(\"ENABLED\"),"
        " .CLKOS3_DIV(8), .CLKOS3_ENABLE(\"ENABLED\")) u_pll (\n"
        "    .CLKI(clk), .CLKFB(p0), .RST(gnd), .STDBY(gnd), .PLLWAKESYNC(gnd), .PHASESEL1(gnd), .PHASESEL0(gnd),"
        " .PHASEDIR(gnd), .PHASESTEP(gnd), .LOADREG(gnd), .RESETM(gnd), .RESETC(gnd), .RESETD(gnd),\n"
        "    .ENCLKOP(vcc), .ENCLKOS(vcc), .ENCLKOS2(vcc), .ENCLKOS3(vcc), .PLLCLK(gnd), .PLLRST(gnd), .PLLSTB(gnd), .PLLWE(gnd),"
        " .PLLADDR4(gnd), .PLLADDR3(gnd), .PLLADDR2(gnd), .PLLADDR1(gnd), .PLLADDR0(gnd),\n"
        "    .PLLDATI7(gnd), .PLLDATI6(gnd), .PLLDATI5(gnd), .PLLDATI4(gnd), .PLLDATI3(gnd), .PLLDATI2(gnd),"
        " .PLLDATI1(gnd), .PLLDATI0(gnd),\n"
        "    .CLKOP(p0), .CLKOS(p1), .CLKOS2(p2), .CLKOS3(p3), .LOCK(lk), .INTLOCK(il), .REFCLK(rf), .CLKINTFB(fb));\n")


class D:
    """One design: Verilog lines, LPF lines, ports, pad pool, unique slice pool."""

    def __init__(self, rng, clkpads=(), auto=False):
        self.auto = auto
        self.rng, self.v, self.lp, self.ins, self.outs = rng, [], [], [], []
        self.pool = list(FREE)
        rng.shuffle(self.pool)
        self.slices = list(ALLSL)
        rng.shuffle(self.slices)
        self.n = 0
        self.head = ""
        self.fixed = [("clk", "88")] + list(clkpads)   # (port, pad): always-constrained

    def pad(self):
        return None if self.auto else self.pool.pop()

    def inp(self, name, constrain=True):
        self.ins.append((name, self.pad() if constrain else None))
        return name

    def loc(self, comp):
        t, ch = self.slices.pop()
        self.lp.append(f'LOCATE COMP "{comp}" SITE "R{t[0]}C{t[1]}{ch}";')

    def wire(self, n):
        self.v.append(f"  wire {n};")
        return n

    def ff(self, d, clk="clk", q=None, loc=True, tag="f"):
        self.n += 1
        q = q or self.wire(f"{tag}{self.n}_q")
        self.v.append("  " + FF % (f"{tag}{self.n}", d, clk, q))
        if loc:
            self.loc(f"{tag}{self.n}")
        return q

    def bank(self, n, din, clk="clk", loc=True, tag="b"):
        """n-FF shift chain, each FF on a random unique slice; returns the Q names."""
        qs, prev = [], din
        for _ in range(n):
            prev = self.ff(prev, clk, loc=loc, tag=tag)
            qs.append(prev)
        return qs

    def lfsr_bank(self, n, din, clk="clk", tag="b", loc=True):
        """Shift chain with taps folded into D so every FF has a distinct, non-mergeable input."""
        qs, prev = [], din
        for i in range(n):
            d = self.wire(f"{tag}{self.n + 1}_d")
            src = qs[(i * 7) % i] if i > 3 else prev
            self.v.append(f"  assign {d} = {prev} ^ {src};" if i > 3 else f"  assign {d} = {prev};")
            prev = self.ff(d, clk, tag=tag, loc=loc)
            qs.append(prev)
        return qs

    def sink(self, sigs, clk="clk", port="q"):
        """XOR-reduce `sigs` into one registered output."""
        e = " ^ ".join(sigs) if sigs else "1'b0"
        r = self.wire("r_out")
        self.v.append(f"  reg r_out_r; always @(posedge {clk}) r_out_r <= {e};\n  assign {r} = r_out_r;")
        self.outs.append((port, self.pad()))
        self.v.append(f"  assign {port} = {r};")

    def write(self, out, name, note):
        d = os.path.join(out, name)
        os.makedirs(os.path.join(d, "src"), exist_ok=True)
        ports = ["clk"] + [p for p, _ in self.ins] + [p for p, _ in self.outs]
        decl = (f"module top ({', '.join(ports)});\n  input {', '.join(['clk'] + [p for p, _ in self.ins])};\n"
                f"  output {', '.join(p for p, _ in self.outs)};\n")
        v = decl + self.head + "\n".join(self.v) + "\nendmodule\n"
        open(os.path.join(d, "src", "top.v"), "w").write(v)
        pairs = self.fixed + [(p, s) for p, s in self.ins + self.outs if s]
        free = [f'IOBUF PORT "{p}" IO_TYPE=LVCMOS33;' for p, s in self.ins + self.outs if not s and p not in dict(self.fixed)]
        open(os.path.join(d, "placement.lpf"), "w").write("\n".join(C8.lp_pads(pairs) + free + self.lp) + "\n")
        open(os.path.join(d, "design.toml"), "w").write(
            f'top = "top"\npurpose = "coverage10 specimen: {note}"\nprofile = "coverage10"\n')
        return name


def pins(prefix, n, sigs, off=0):
    """.PREFIX0(s), ... taking consecutive bank signals."""
    return ", ".join(f".{prefix}{i}({sigs[(off + i) % len(sigs)]})" for i in range(n))


# ---------------------------------------------------------------------------------------------------- EBR
def ebf_specimens(out):
    names = []
    k = 0
    cfgs = []
    for w in (1, 2, 4, 9):
        cfgs.append(("dp", dict(w=w, reg="NOREG", wm="NORMAL")))
    cfgs += [("dp", dict(w=9, reg="OUTREG", wm="WRITETHROUGH")), ("dp", dict(w=4, reg="OUTREG", wm="READBEFOREWRITE")),
             ("dp", dict(w=2, reg="NOREG", wm="WRITETHROUGH", rst="ASYNC")), ("dp", dict(w=1, reg="OUTREG", wm="NORMAL", rst="ASYNC"))]
    for ww in (18,):
        for wr in (1, 2, 4, 9, 18):
            if True:
                cfgs.append(("pdpw", dict(ww=ww, wr=wr, reg="NOREG" if (ww + wr) % 2 else "OUTREG")))
    for w in (1, 2, 4, 9):
        for reg in ("NOREG", "OUTREG"):
            cfgs.append(("sp", dict(w=w, reg=reg, wm="NORMAL" if reg == "NOREG" else "WRITETHROUGH")))
    for ww, wr in ((1, 1), (2, 2), (4, 4), (9, 9), (18, 18), (9, 18), (18, 9), (1, 9), (4, 18)):
        cfgs.append(("fifo", dict(ww=ww, wr=wr, reg="NOREG" if ww <= wr else "OUTREG")))
    for k, (kind, kw) in enumerate(cfgs):
        rng = random.Random(10000 + k)
        d = D(rng)
        site = EBR_COLS[k % len(EBR_COLS)]
        din = d.inp("din")
        b = d.lfsr_bank(70, din)
        gnd = "1'b0"
        if kind == "dp":
            pm = (f'.DATA_WIDTH_A({kw["w"]}), .DATA_WIDTH_B({kw["w"]}), .REGMODE_A("{kw["reg"]}"), .REGMODE_B("{kw["reg"]}"), '
                  f'.CSDECODE_A("0b000"), .CSDECODE_B("0b000"), .WRITEMODE_A("{kw["wm"]}"), .WRITEMODE_B("{kw["wm"]}"), '
                  f'.RESETMODE("{kw.get("rst", "SYNC")}"), .GSR("DISABLED")')
            o = [d.wire(f"oa{i}") for i in range(9)] + [d.wire(f"ob{i}") for i in range(9)]
            d.v.append(f"  DP8KC #({pm}) u0 (.CEA({b[1]}), .OCEA({b[2]}), .CLKA(clk), .WEA({b[3]}), .CSA0({b[4]}), .CSA1({b[5]}), .CSA2({b[6]}), .RSTA({b[7]}),"
                       f" .CEB({b[8]}), .OCEB({b[9]}), .CLKB(clk), .WEB({b[10]}), .CSB0({b[11]}), .CSB1({b[12]}), .CSB2({b[13]}), .RSTB({b[14]}),"
                       f" {pins('DIA', 9, b, 15)}, {pins('DIB', 9, b, 24)}, {pins('ADA', 13, b, 33)}, {pins('ADB', 13, b, 46)},"
                       f" {', '.join(f'.DOA{i}({o[i]})' for i in range(9))}, {', '.join(f'.DOB{i}({o[9 + i]})' for i in range(9))});")
        elif kind == "pdpw":
            o = [d.wire(f"o{i}") for i in range(18)]
            d.v.append(f'  PDPW8KC #(.DATA_WIDTH_W({kw["ww"]}), .DATA_WIDTH_R({kw["wr"]}), .REGMODE("{kw["reg"]}"), .CSDECODE_W("0b000"),'
                       f' .CSDECODE_R("0b000"), .GSR("DISABLED"), .RESETMODE("SYNC")) u0 ('
                       f".CLKW(clk), .CEW({b[0]}), .CSW0({b[1]}), .CSW1({b[2]}), .CSW2({b[3]}), .RST({b[4]}), .BE0({b[5]}), .BE1({b[6]}),"
                       f" .CLKR(clk), .CER({b[7]}), .OCER({b[8]}), .CSR0({b[9]}), .CSR1({b[10]}), .CSR2({b[11]}),"
                       f" {pins('DI', 18, b, 12)}, {pins('ADW', 9, b, 30)}, {pins('ADR', 13, b, 39)}, {', '.join(f'.DO{i}({o[i]})' for i in range(18))});")
        elif kind == "sp":
            o = [d.wire(f"o{i}") for i in range(9)]
            d.v.append(f'  SP8KC #(.DATA_WIDTH({kw["w"]}), .REGMODE("{kw["reg"]}"), .CSDECODE("0b000"), .WRITEMODE("{kw["wm"]}"), .GSR("DISABLED"),'
                       f' .RESETMODE("SYNC")) u0 (.CLK(clk), .CE({b[0]}), .OCE({b[1]}), .WE({b[2]}), .CS0({b[3]}), .CS1({b[4]}), .CS2({b[5]}), .RST({b[6]}),'
                       f" {pins('DI', 9, b, 7)}, {pins('AD', 13, b, 16)}, {', '.join(f'.DO{i}({o[i]})' for i in range(9))});")
        else:
            o = [d.wire(f"o{i}") for i in range(18)] + [d.wire(n) for n in ("ef", "aef", "aff", "ff")]
            d.v.append(f'  FIFO8KB #(.DATA_WIDTH_W({kw["ww"]}), .DATA_WIDTH_R({kw["wr"]}), .REGMODE("{kw["reg"]}"), .GSR("DISABLED"), .RESETMODE("ASYNC"),'
                       f' .CSDECODE_W("0b00"), .CSDECODE_R("0b00"), .ASYNC_RESET_RELEASE("SYNC")) u0 ('
                       f".CLKW(clk), .CLKR(clk), .WE({b[0]}), .RE({b[1]}), .ORE({b[2]}), .RST({b[3]}), .RPRST({b[4]}), .FULLI({b[5]}), .EMPTYI({b[6]}),"
                       f" .CSW0({b[7]}), .CSW1({b[8]}), .CSR0({b[9]}), .CSR1({b[10]}), {pins('DI', 18, b, 11)},"
                       f" {', '.join(f'.DO{i}({o[i]})' for i in range(18))}, .EF(ef), .AEF(aef), .AFF(aff), .FF(ff));")
        outq = [d.ff(x, tag="o") for x in o]
        d.sink(outq)
        d.lp.append(f'LOCATE COMP "u0" SITE "EBR_R6C{site}";')
        tag = "_".join(f"{a}{v}" for a, v in kw.items())
        names.append(d.write(out, f"ebf_{kind}_{tag}_c{site}", f"{kind} {kw} at EBR_R6C{site}, all pins fabric"))
    return names


# ---------------------------------------------------------------------------------------------------- distributed RAM
def dram_specimens(out):
    names = []
    for k in range(16):
        rng = random.Random(10500 + k)
        d = D(rng)
        n = 1 + k % 4
        dual = k % 2 == 0
        b = d.lfsr_bank(60, d.inp("din"), loc=False)
        o = []
        for i in range(n):
            q = [d.wire(f"r{i}_{j}") for j in range(4)]
            o += q
            off = 12 * i
            if dual:
                d.v.append(f'  DPR16X4C u{i} (.DI3({b[off]}), .DI2({b[off + 1]}), .DI1({b[off + 2]}), .DI0({b[off + 3]}),'
                           f' .WAD3({b[off + 4]}), .WAD2({b[off + 5]}), .WAD1({b[off + 6]}), .WAD0({b[off + 7]}), .WRE({b[off + 8]}), .WCK(clk),'
                           f' .RAD3({b[off + 9]}), .RAD2({b[off + 10]}), .RAD1({b[off + 11]}), .RAD0({b[(off + 12) % 60]}),'
                           f' .DO3({q[3]}), .DO2({q[2]}), .DO1({q[1]}), .DO0({q[0]}));')
            else:
                d.v.append(f'  SPR16X4C u{i} (.DI3({b[off]}), .DI2({b[off + 1]}), .DI1({b[off + 2]}), .DI0({b[off + 3]}),'
                           f' .AD3({b[off + 4]}), .AD2({b[off + 5]}), .AD1({b[off + 6]}), .AD0({b[off + 7]}), .WRE({b[off + 8]}), .CK(clk),'
                           f' .DO3({q[3]}), .DO2({q[2]}), .DO1({q[1]}), .DO0({q[0]}));')
        d.sink([d.ff(x, tag="o", loc=False) for x in o])
        for i in range(n):   # RAM slice pair LOCATEd on a random tile (par: group must sit on A/B of one tile)
            t = rng.choice(CS.PLC)
            d.lp.append(f'LOCATE COMP "u{i}" SITE "R{t[0]}C{t[1]}A";')
        names.append(d.write(out, f"dram_{'dpr' if dual else 'spr'}_x{n}_{k}", f"{n} x {'DPR16X4C' if dual else 'SPR16X4C'}, pins fabric-driven"))
    return names


# ---------------------------------------------------------------------------------------------------- dense random logic
def lut_init(rng):
    while True:
        v = rng.getrandbits(16)
        if all(any(((v >> m) & 1) != ((v >> (m ^ (1 << i))) & 1) for m in range(16)) for i in range(4)):
            return v


def dense_design(out, name, nlut, seed, local=False, ctl=False, two_clk=False):
    rng = random.Random(seed)
    d = D(rng, clkpads=[("gc", PCLK["T2_0"])] if two_clk else [])
    din = d.inp("din")
    ces = [d.inp(f"ce{i}") for i in range(4)] if ctl else []
    rss = [d.inp(f"rs{i}") for i in range(4)] if ctl else []
    q = [f"q{i}" for i in range(nlut)]
    d.head = f"  wire {', '.join(q)};\n"
    for i in range(nlut):
        def pick():
            return rng.randrange(max(0, i - 40), min(nlut, i + 40)) if local else rng.randrange(nlut)
        a = q[i - 1] if i else din
        z = d.wire(f"z{i}")
        d.v.append(f"  LUT4 #(.init(16'h{lut_init(rng):04x})) l{i} (.A({a}), .B({q[pick()]}), .C({q[pick()]}), .D({q[pick()]}), .Z({z}));")
        ck = "gc" if two_clk and i % 2 else "clk"
        if ctl:
            kind = i % 3
            if kind == 0:
                d.v.append("  " + FFP % (f"f{i}", z, ces[i % 4], ck, q[i]))
            elif kind == 1:
                d.v.append("  " + FFI % (f"f{i}", z, rss[i % 4], ck, q[i]))
            else:
                d.v.append("  " + FF % (f"f{i}", z, ck, q[i]))
        else:
            d.v.append("  " + FF % (f"f{i}", z, ck, q[i]))
    if two_clk:
        d.ins.append(("gc", None))
    d.sink([q[-1], q[nlut // 2]])
    return d.write(out, name, f"{nlut} LUT4+FF random network seed {seed} local={local} ctl={ctl} two_clk={two_clk}")


def dense_specimens(out):
    names = []
    for n in (300, 600, 900, 1100, 1150):
        for s in range(2):
            names.append(dense_design(out, f"dense_{n}_g{s}", n, 11000 + n + s, local=False))
    for n in (600, 1000, 1200):
        names.append(dense_design(out, f"dense_{n}_loc", n, 11100 + n, local=True))
    for n in (400, 500, 600):
        names.append(dense_design(out, f"dense_{n}_ctl", n, 11200 + n, ctl=True))
    for n in (400, 600):
        names.append(dense_design(out, f"dense_{n}_2clk", n, 11300 + n, two_clk=True))
    return names


# ---------------------------------------------------------------------------------------------------- behavioural mix
BLK = {
    "uart_tx": """
module uart_tx #(parameter DIV = 8) (input clk, input [7:0] d, input go, output reg tx, output reg busy);
  reg [15:0] cnt = 0; reg [3:0] n = 0; reg [9:0] sh = 10'h3ff;
  always @(posedge clk) begin
    if (!busy) begin tx <= 1; if (go) begin sh <= {1'b1, d, 1'b0}; busy <= 1; n <= 0; cnt <= 0; end end
    else if (cnt == DIV - 1) begin cnt <= 0; tx <= sh[0]; sh <= {1'b1, sh[9:1]}; n <= n + 1; if (n == 10) busy <= 0; end
    else cnt <= cnt + 1;
  end
endmodule""",
    "uart_rx": """
module uart_rx #(parameter DIV = 8) (input clk, input rx, output reg [7:0] d, output reg v);
  reg [15:0] cnt = 0; reg [3:0] n = 0; reg run = 0; reg [7:0] sh = 0;
  always @(posedge clk) begin
    v <= 0;
    if (!run) begin if (!rx) begin run <= 1; cnt <= DIV / 2; n <= 0; end end
    else if (cnt == DIV - 1) begin cnt <= 0; n <= n + 1; if (n == 9) begin run <= 0; d <= sh; v <= 1; end else sh <= {rx, sh[7:1]}; end
    else cnt <= cnt + 1;
  end
endmodule""",
    "spi_m": """
module spi_m (input clk, input [7:0] d, input go, input miso, output reg sck, output reg mosi, output reg cs, output reg [7:0] q);
  reg [3:0] n = 0; reg [7:0] sh = 0; reg [2:0] dv = 0; reg run = 0;
  always @(posedge clk) begin
    dv <= dv + 1;
    if (!run) begin cs <= 1; sck <= 0; if (go) begin run <= 1; sh <= d; n <= 0; cs <= 0; end end
    else if (dv == 7) begin sck <= ~sck; if (!sck) begin mosi <= sh[7]; end else begin sh <= {sh[6:0], miso}; n <= n + 1; if (n == 7) begin run <= 0; q <= {sh[6:0], miso}; end end end
  end
endmodule""",
    "fifo": """
module fifo #(parameter AW = 6) (input clk, input [7:0] di, input we, input re, output reg [7:0] dout, output full, output empty);
  reg [7:0] mem [0:(1<<AW)-1]; reg [AW:0] wp = 0, rp = 0;
  assign full = (wp[AW-1:0] == rp[AW-1:0]) && (wp[AW] != rp[AW]); assign empty = (wp == rp);
  always @(posedge clk) begin
    if (we && !full) begin mem[wp[AW-1:0]] <= di; wp <= wp + 1; end
    if (re && !empty) begin dout <= mem[rp[AW-1:0]]; rp <= rp + 1; end
  end
endmodule""",
    "pwm": """
module pwm (input clk, input [7:0] duty, output reg o);
  reg [7:0] c = 0; always @(posedge clk) begin c <= c + 1; o <= (c < duty); end
endmodule""",
    "crc16": """
module crc16 (input clk, input [7:0] d, input v, output reg [15:0] crc);
  integer i; reg [15:0] c;
  always @(posedge clk) if (v) begin c = crc; for (i = 0; i < 8; i = i + 1) c = (c[15] ^ d[i]) ? {c[14:0], 1'b0} ^ 16'h1021 : {c[14:0], 1'b0}; crc <= c; end
endmodule""",
    "fsm": """
module fsm (input clk, input a, input b, output reg [2:0] st, output y);
  always @(posedge clk) case (st)
    0: st <= a ? 1 : 0; 1: st <= b ? 2 : (a ? 1 : 0); 2: st <= a ? 3 : 4; 3: st <= b ? 5 : 2; 4: st <= a ^ b ? 5 : 0; 5: st <= 6; 6: st <= a ? 7 : 0; default: st <= 0;
  endcase
  assign y = (st == 5) | (st == 7);
endmodule""",
    "i2c_bb": """
module i2c_bb (input clk, input [7:0] d, input go, input sdai, output reg scl, output reg sdao, output reg [7:0] q);
  reg [5:0] c = 0; reg [3:0] n = 0; reg [1:0] s = 0; reg [7:0] sh = 0;
  always @(posedge clk) begin
    c <= c + 1;
    if (c == 0) case (s)
      0: begin scl <= 1; sdao <= 1; if (go) begin sh <= d; n <= 0; s <= 1; end end
      1: begin sdao <= 0; s <= 2; end
      2: begin scl <= 0; sdao <= sh[7]; s <= 3; end
      3: begin scl <= 1; sh <= {sh[6:0], sdai}; n <= n + 1; s <= (n == 7) ? 0 : 2; if (n == 7) q <= {sh[6:0], sdai}; end
    endcase
  end
endmodule""",
    "bin2bcd": """
module bin2bcd (input clk, input [7:0] b, output reg [11:0] bcd);
  integer i; reg [19:0] t;
  always @(posedge clk) begin t = {12'b0, b}; for (i = 0; i < 8; i = i + 1) begin
    if (t[11:8] >= 5) t[11:8] = t[11:8] + 3; if (t[15:12] >= 5) t[15:12] = t[15:12] + 3; if (t[19:16] >= 5) t[19:16] = t[19:16] + 3; t = t << 1; end bcd <= t[19:8]; end
endmodule""",
}


def mix_specimens(out):
    names = []
    rng0 = random.Random(12000)
    combos = [
        ("uart_tx", "uart_rx", "fsm"), ("spi_m", "fifo", "crc16"), ("uart_rx", "fifo", "pwm", "bin2bcd"),
        ("i2c_bb", "spi_m", "uart_tx"), ("crc16", "fsm", "pwm"), ("fifo", "uart_tx", "uart_rx", "spi_m"),
        ("bin2bcd", "i2c_bb", "fifo", "crc16"), ("uart_tx", "uart_rx", "spi_m", "i2c_bb", "fifo", "pwm", "crc16", "fsm", "bin2bcd"),
    ]
    for k, combo in enumerate(combos):
        for rep in (1, 3):
            if rep == 3 and k % 2:
                continue
            rng = random.Random(12000 + 10 * k + rep)
            nin = 3
            ins = [f"i{j}" for j in range(nin)]
            pads = list(FREE)
            rng.shuffle(pads)
            body, mods, outs = [], [], []
            for blk in combo:
                mods.append(BLK[blk])
            ports_out = []
            for r in range(rep):
                prev = f"base{r}"
                body.append(f"  wire [7:0] {prev}; assign {prev} = {{i0,i1,i2,i0,i1,i2,i0,i1}};")
                for bi, blk in enumerate(combo):
                    p = f"{blk}{r}"
                    prev8 = f"w{p}_in"
                    body.append(f"  wire [7:0] {prev8}; assign {prev8} = {prev} ^ {{8{{i{(bi + r) % nin}}}}};")
                    if blk == "uart_tx":
                        body.append(f"  wire {p}_o, {p}_b; uart_tx #(.DIV({4 + 4 * r})) {p} (.clk(clk), .d({prev8}), .go(i{bi % nin}), .tx({p}_o), .busy({p}_b));")
                        outs += [f"{p}_o", f"{p}_b"]
                        body.append(f"  wire [7:0] {p}_n; assign {p}_n = "+f"{{{p}_o,{p}_b,{prev8}[5:0]}}"+";"); prev = f"{p}_n"
                    elif blk == "uart_rx":
                        body.append(f"  wire [7:0] {p}_d; wire {p}_v; uart_rx #(.DIV({4 + 4 * r})) {p} (.clk(clk), .rx(i{(bi + 1) % nin}), .d({p}_d), .v({p}_v));")
                        outs += [f"{p}_v"]
                        body.append(f"  wire [7:0] {p}_n; assign {p}_n = "+f"{p}_d"+";"); prev = f"{p}_n"
                    elif blk == "spi_m":
                        body.append(f"  wire {p}_s, {p}_m, {p}_c; wire [7:0] {p}_q; spi_m {p} (.clk(clk), .d({prev8}), .go(i{bi % nin}), .miso(i{(bi + 2) % nin}), .sck({p}_s), .mosi({p}_m), .cs({p}_c), .q({p}_q));")
                        outs += [f"{p}_s", f"{p}_m", f"{p}_c"]
                        body.append(f"  wire [7:0] {p}_n; assign {p}_n = "+f"{p}_q"+";"); prev = f"{p}_n"
                    elif blk == "fifo":
                        body.append(f"  wire [7:0] {p}_d; wire {p}_f, {p}_e; fifo #(.AW({6 + r})) {p} (.clk(clk), .di({prev8}), .we(i{bi % nin}), .re(i{(bi + 1) % nin}), .dout({p}_d), .full({p}_f), .empty({p}_e));")
                        outs += [f"{p}_f", f"{p}_e"]
                        body.append(f"  wire [7:0] {p}_n; assign {p}_n = "+f"{p}_d"+";"); prev = f"{p}_n"
                    elif blk == "pwm":
                        body.append(f"  wire {p}_o; pwm {p} (.clk(clk), .duty({prev8}), .o({p}_o));")
                        outs += [f"{p}_o"]
                        body.append(f"  wire [7:0] {p}_n; assign {p}_n = "+f"{{8{{{p}_o}}}}^{prev8}"+";"); prev = f"{p}_n"
                    elif blk == "crc16":
                        body.append(f"  wire [15:0] {p}_c; crc16 {p} (.clk(clk), .d({prev8}), .v(i{bi % nin}), .crc({p}_c));")
                        outs += [f"{p}_c[0]", f"{p}_c[7]", f"{p}_c[15]"]
                        body.append(f"  wire [7:0] {p}_n; assign {p}_n = "+f"{p}_c[7:0]"+";"); prev = f"{p}_n"
                    elif blk == "fsm":
                        body.append(f"  wire [2:0] {p}_st; wire {p}_y; fsm {p} (.clk(clk), .a({prev8}[0]), .b({prev8}[1]), .st({p}_st), .y({p}_y));")
                        outs += [f"{p}_y"]
                        body.append(f"  wire [7:0] {p}_n; assign {p}_n = "+f"{{{p}_st,{prev8}[4:0]}}"+";"); prev = f"{p}_n"
                    elif blk == "i2c_bb":
                        body.append(f"  wire {p}_scl, {p}_sda; wire [7:0] {p}_q; i2c_bb {p} (.clk(clk), .d({prev8}), .go(i{bi % nin}), .sdai(i{(bi + 1) % nin}), .scl({p}_scl), .sdao({p}_sda), .q({p}_q));")
                        outs += [f"{p}_scl", f"{p}_sda"]
                        body.append(f"  wire [7:0] {p}_n; assign {p}_n = "+f"{p}_q"+";"); prev = f"{p}_n"
                    else:
                        body.append(f"  wire [11:0] {p}_bcd; bin2bcd {p} (.clk(clk), .b({prev8}), .bcd({p}_bcd));")
                        outs += [f"{p}_bcd[0]", f"{p}_bcd[5]", f"{p}_bcd[11]"]
                        body.append(f"  wire [7:0] {p}_n; assign {p}_n = "+f"{p}_bcd[7:0]"+";"); prev = f"{p}_n"
            # outputs: each block output to its own pad where pads last, remaining XORed
            nout = min(len(outs), 12)
            direct, rest = outs[:nout - 1], outs[nout - 1:]
            oports = [f"o{j}" for j in range(nout)]
            assigns = "".join(f"  assign {o} = {s};\n" for o, s in zip(oports, direct))
            assigns += f"  assign {oports[-1]} = {' ^ '.join(rest) if rest else chr(49) + chr(39) + 'b0'};\n"
            v = (f"module top (clk, {', '.join(ins + oports)});\n  input clk, {', '.join(ins)};\n  output {', '.join(oports)};\n"
                 + "\n".join(body) + "\n" + assigns + "endmodule\n" + "\n".join(dict.fromkeys(mods)) + "\n")
            nm = f"mix_{k}_x{rep}"
            d = os.path.join(out, nm)
            os.makedirs(os.path.join(d, "src"), exist_ok=True)
            open(os.path.join(d, "src", "top.v"), "w").write(v)
            pr = [("clk", "88")] + [(p, pads.pop()) for p in ins + oports]
            open(os.path.join(d, "placement.lpf"), "w").write("\n".join(C8.lp_pads(pr)) + "\n")
            open(os.path.join(d, "design.toml"), "w").write(f'top = "top"\npurpose = "coverage10 specimen: behavioural {combo} x{rep}"\nprofile = "coverage10"\n')
            names.append(nm)
    return names


# ---------------------------------------------------------------------------------------------------- clock mixes
def clkm_specimens(out):
    names = []
    padk = [k for k in PCLK if PCLK[k] != "88"]
    for k in range(24):
        rng = random.Random(13000 + k)
        d = D(rng)
        srcs = []     # (net name, label)
        head = ""
        ecp = rng.sample(["T2_0", "T2_1", "T1_0", "T3_1", "T3_0"], 2)
        want = rng.sample(["pad", "pll", "cdiv", "osch", "dcca", "dcma"], 3 + k % 3)
        for w in want:
            if w == "pad":
                for i, pk in enumerate(rng.sample([p for p in padk if p not in ecp], 2)):
                    d.fixed.append((f"gc{i}", PCLK[pk]))
                    d.ins.append((f"gc{i}", None))
                    srcs.append(f"gc{i}")
            elif w == "pll":
                head += PLLV
                srcs += rng.sample(["p0", "p1", "p2", "p3"], 2)
            elif w == "cdiv":
                for i, pk in enumerate(ecp[:1 + k % 2]):
                    d.fixed.append((f"ec{i}", PCLK[pk]))
                    d.ins.append((f"ec{i}", None))
                    div = rng.choice(["2.0", "3.5", "4.0"])
                    head += (f"  wire gnd_{i}; assign gnd_{i} = 1'b0; wire eo{i}, dv{i}, dx{i};\n  ECLKSYNCA ue{i} (.ECLKI(ec{i}), .STOP(gnd_{i}), .ECLKO(eo{i}));\n"
                             f"  CLKDIVC #(.DIV(\"{div}\"), .GSR(\"ENABLED\")) uc{i} (.CLKI(eo{i}), .RST(gnd_{i}), .CDIV1(dv{i}), .CDIVX(dx{i}));\n")
                    srcs += [f"dv{i}", f"dx{i}"]
            elif w == "osch":
                head += f"  wire osc; OSCH #(.NOM_FREQ(\"{rng.choice(['2.08', '12.09', '53.20', '133.00'])}\")) u_osc (.STDBY(1'b0), .OSC(osc));\n"
                srcs.append("osc")
            elif w == "dcca":
                head += "  wire dcc; DCCA u_dcca (.CLKI(clk), .CE(dccen), .CLKO(dcc));\n"
                d.ins.append(("dccen", d.pad()))
                srcs.append("dcc")
            else:
                head += "  wire dcm; DCMA u_dcma (.CLK0(clk), .CLK1(gc_alt), .SEL(dcmsel), .DCMOUT(dcm));\n"
                d.fixed.append(("gc_alt", PCLK[rng.choice([p for p in padk if p not in ecp])]))
                d.ins += [("gc_alt", None), ("dcmsel", d.pad())]
                srcs.append("dcm")
        d.head = head
        srcs = list(dict.fromkeys(srcs))
        rng.shuffle(srcs)
        outs = []
        data = [d.inp("din")]
        for i, s in enumerate(srcs[:8]):
            use = ["clk", "ce", "lsr", "data"][(i + k) % 4] if i > 1 else "clk"
            depth = rng.choice([14, 30, 54])
            prev = data[0]
            for j in range(depth):
                dd = d.wire(f"c{i}_{j}")
                d.v.append(f"  assign {dd} = {prev};")
                if use == "clk":
                    q = d.ff(dd, s, tag=f"s{i}_")
                elif use == "ce":
                    q = d.wire(f"s{i}_{j}q")
                    d.n += 1
                    d.v.append("  " + FFP % (f"s{i}c{d.n}", dd, s, "clk", q))
                    d.loc(f"s{i}c{d.n}")
                elif use == "lsr":
                    q = d.wire(f"s{i}_{j}q")
                    d.n += 1
                    d.v.append("  " + FFI % (f"s{i}l{d.n}", dd, s, "clk", q))
                    d.loc(f"s{i}l{d.n}")
                else:
                    x = d.wire(f"s{i}_{j}x")
                    d.v.append(f"  assign {x} = {dd} ^ {s};")
                    q = d.ff(x, "clk", tag=f"s{i}_")
                prev = q
            outs.append(prev)
        d.sink(outs)
        names.append(d.write(out, f"clkm_{k}_{'_'.join(want)}", f"clock sources {srcs} uses mixed (clock/CE/LSR/data)"))
    return names


# ---------------------------------------------------------------------------------------------------- EFB
def efb_specimens(out):
    names = []
    feats = [("i2c1",), ("i2c2",), ("spi",), ("tc",), ("ufm",), ("i2c1", "i2c2"), ("i2c1", "spi"), ("i2c2", "tc"), ("spi", "tc"), ("tc", "ufm"),
             ("i2c1", "ufm"), ("spi", "ufm"), ("i2c1", "i2c2", "spi"), ("i2c1", "spi", "tc", "ufm"), ("i2c1", "i2c2", "spi", "tc", "ufm")]
    for k, fs in enumerate(feats):
        for var in (0, 1):
            rng = random.Random(14000 + 10 * k + var)
            d = D(rng, auto=True)
            b = d.lfsr_bank(60, d.inp("din"))
            en = lambda f: "ENABLED" if f in fs else "DISABLED"
            ext = []
            def ex(n):
                d.ins.append((n, None))
                return n
            pm = (f'.EFB_I2C1("{en("i2c1")}"), .EFB_I2C2("{en("i2c2")}"), .EFB_SPI("{en("spi")}"), .EFB_TC("{en("tc")}"), .EFB_UFM("{en("ufm")}"),'
                  f' .SPI_MODE("SLAVE"), .EFB_WB_CLK_FREQ("100.0"), .DEV_DENSITY("1200L")')
            if var:
                pm += ', .I2C1_BUS_PERF("400kHz"), .I2C1_ADDRESSING("10BIT"), .I2C1_SLAVE_ADDR("0b1000000001"), .I2C2_ADDRESSING("10BIT"), .I2C2_SLAVE_ADDR("0b1000000010"), .SPI_LSB_FIRST("ENABLED"), .SPI_CLK_INV("ENABLED")'
            if "tc" in fs:
                pm += f', .TC_MODE("{"CTCM" if var else "FASTPWM"}"), .TC_TOP_SET(65535), .TC_OCR_SET(32767)'
            wb = ", ".join(f".WBADRI{i}({b[i]})" for i in range(8)) + ", " + ", ".join(f".WBDATI{i}({b[8 + i]})" for i in range(8))
            plli = ', '.join(f'.PLL0DATI{i}(1\'b0)' for i in range(8)) + ', .PLL0ACKI(1\'b0), ' + ', '.join(f'.PLL1DATI{i}(1\'b0)' for i in range(8)) + ', .PLL1ACKI(1\'b0)'
            o = [d.wire(n) for n in [f"wo{i}" for i in range(8)] + ["wack", "i1irq", "i2irq", "spirq", "tcint", "tcoc", "ufmirq"]]
            tc = (f".TCCLKI({b[34]}), .TCRSTN({b[35]}), .TCIC({b[36]})") if "tc" in fs else ".TCCLKI(1'b0), .TCRSTN(1'b0), .TCIC(1'b0)"
            d.v.append(
                f"  EFB #({pm}) u_efb (.WBCLKI(clk), .WBRSTI({b[37]}), .WBCYCI({b[38]}), .WBSTBI({b[39]}), .WBWEI({b[40]}), {wb}, {plli},"
                f" .I2C1SCLI({ex('i1scl')}), .I2C1SDAI({ex('i1sda')}), .I2C2SCLI({ex('i2scl')}), .I2C2SDAI({ex('i2sda')}),"
                f" .SPISCKI({ex('spisck')}), .SPIMISOI({ex('spimiso')}), .SPIMOSII({ex('spimosi')}), .SPISCSN({ex('spiscsn')}), {tc}, .UFMSN({ex('ufmsn')}),"
                f" {', '.join(f'.WBDATO{i}({o[i]})' for i in range(8))}, .WBACKO({o[8]}), .I2C1IRQO({o[9]}), .I2C2IRQO({o[10]}), .SPIIRQO({o[11]}),"
                f" .TCINT({o[12]}), .TCOC({o[13]}), .WBCUFMIRQ({o[14]}));")
            d.sink([d.ff(x, tag="o") for x in o])
            names.append(d.write(out, f"efb_{'_'.join(fs)}_v{var}", f"EFB {fs} variant {var}, wishbone / PLL / TC / UFM pins fabric-driven"))
    return names


# ---------------------------------------------------------------------------------------------------- misc hard pins
def misc_specimens(out):
    names = []
    for k in range(20):
        rng = random.Random(15000 + k)
        d = D(rng)
        b = d.lfsr_bank(30, d.inp("din"))
        use = rng.sample(["gsr" if k % 2 else "sgsr", "tsall", "pur", "osch", "jtag"], 2 + k % 4)
        head = ""
        o = []
        i = 0
        if "gsr" in use:
            head += f"  GSR u_gsr (.GSR({b[i]}));\n"
            i += 1
        if "sgsr" in use:
            head += f"  SGSR u_sgsr (.GSR({b[i]}), .CLK(clk));\n"
            i += 1
        if "tsall" in use:
            head += f"  TSALL u_tsall (.TSALL({b[i]}));\n"
            i += 1
        if "pur" in use:
            head += f"  PUR #(.RST_PULSE(\"SYNC\")) u_pur (.PUR({b[i]}));\n"
            i += 1
        osc = "clk"
        if "osch" in use:
            head += f"  wire osc; OSCH #(.NOM_FREQ(\"{rng.choice(['2.08', '4.16', '24.18', '88.67'])}\")) u_osc (.STDBY({b[i]}), .OSC(osc));\n"
            osc = "osc"
        if "jtag" in use:
            head += (f"  wire jtck, jtdi, jshift, jupd, jrstn, jce1, jce2, jrti1, jrti2, jtdo;\n"
                     f"  JTAGF #(.ER1(\"ENABLED\"), .ER2(\"ENABLED\")) u_jt (.TCK(1'b0), .TMS(1'b0), .TDI(1'b0), .JTDO1({b[i + 1]}), .JTDO2({b[i + 2]}),"
                     f" .TDO(jtdo), .JTCK(jtck), .JTDI(jtdi), .JSHIFT(jshift), .JUPDATE(jupd), .JRSTN(jrstn), .JCE1(jce1), .JCE2(jce2), .JRTI1(jrti1), .JRTI2(jrti2));\n")
            o += ["jtck", "jtdi", "jshift", "jupd", "jrstn", "jce1", "jce2", "jrti1", "jrti2"]
        d.head = head
        chain = d.bank(40, b[-1], osc if osc != "clk" else "clk", tag="m")
        d.sink([d.ff(x, tag="o") for x in o] + [chain[-1], b[-1]])
        names.append(d.write(out, f"misc_{k}_{'_'.join(use)}", f"hard pins {use} fabric-driven"))
    return names


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=os.path.join(REPO, "corpus", "machxo2", "coverage10"))
    ap.add_argument("--only", nargs="*", help="groups: ebf dram dense mix clkm efb misc")
    a = ap.parse_args()
    groups = {"ebf": ebf_specimens, "dram": dram_specimens, "dense": dense_specimens, "mix": mix_specimens,
              "clkm": clkm_specimens, "efb": efb_specimens, "misc": misc_specimens}
    names = []
    for g, f in groups.items():
        if not a.only or g in a.only:
            names += f(a.out)
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    open(LOG, "w").write("\n".join(names) + "\n")
    print(f"{len(names)} specimens in {a.out}")


if __name__ == "__main__":
    main()
