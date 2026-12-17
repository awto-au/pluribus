#!/usr/bin/env python3.15t
"""V07: trace a CTRL (0xc8) SPI frame through the lifted fabric, and the capture strobe rate (#246).

- CTRL frame [0xc8][A][D] -> fabric WB master writes EFB address A with data D (A=0x07: PLL0 reg 7).
- clk_main follows the write: VCO / (arm+1) (EFB PLL bridge + EHXPLLJ model, scripts/pll_model.v).
- Strobe check: strobes and ring write-address advance over a window at REG 0x0f = --div.
- Trigger check: ADC step 0x00 -> 0x90 across the REG 0x03 window after the pre-fill; TRG (r10c9_7) must
  pulse iff REG 0x02 bit 1 is clear (bit 1 = trigger inhibit: holds r3c6_4, the edge-path entry, in reset).
- Register-bit checks (#251), each against its bit-clear run:
  REG 0x0e b0|b2 -> ADC_ENCA toggles, b0|b3 -> ADC_ENCB toggles (ODDR RST release);
  capture FSM {P,Q,C}: 111 = wait trigger. REG 0x17 b1 (hold) -> never leaves 111;
  REG 0x02 b2 (force) -> leaves 111 with no ADC step (--no-step).
- Needs tmp/sim/V07_spireg/tb.v (run scripts/spi_reg_check.py first) and tmp/stage/V07/V07_rtl.v.
Usage: python3.15t scripts/v07_ctrl_trace.py [--arm 0x09] [--div 4] [--window-us 10] [--reg02 0x01] [--reg0e 0x0c] [--reg17 0] [--no-step]
"""
import argparse
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ff_names  # noqa: E402
import heavy_guard  # noqa: E402
import sim_no_ip  # noqa: E402
import toolchain  # noqa: E402
from lifters import machxo2_inst_names  # noqa: E402

REPO = sim_no_ip.REPO
WORK = (REPO / (os.environ.get("V07_SIM_WORK") or "tmp/sim/V07_ctrl")).resolve()  # $V07_SIM_WORK: one dir per parallel run
LOG = REPO / "tmp" / "logs" / "v07_ctrl_trace.log"
VCO_MHZ = 500.0  # V07 PLL: 25 MHz x CLKFB_DIV 10 x CLKOS3_DIV 2 (INT_DIVD feedback)
PRE = 288  # REG 06 pre-trigger fill (strobes); --pre overrides
POST = 288  # REG 08 written below; --post overrides


def waits_ns(arm, div):
    """Pre-fill and trigger waits, 1.25x worst case: PRE strobes; one strobe + 8 clk_main (comparator -> TRG = 6 regs)."""
    clk = 1000.0 / (VCO_MHZ / (arm % 128 + 1))
    return int(1.25 * PRE * clk * (div + 1)), int(1.25 * (clk * (div + 1) + 8 * clk))

# positional FF names (tile rRcC_idx); resolved to the emitted identifier by ff_names (names TSV / report) in build_tb (fabric WB master -> EFB ports, ring write address)
WADR = "r3c5_5 r3c5_4 r3c5_3 r3c5_2 r3c7_1 r3c7_0 r3c6_7 r3c6_6"
WDAT = "r3c15_7 r3c15_6 r2c3_5 r2c3_4 r3c6_1 r3c6_0 r3c5_7 r3c5_6"
WA = "r3c19_1 r3c19_0 r3c20_7 r3c20_6 r4c20_7 r4c20_6 r3c19_7 r3c19_6 r3c19_5 r3c19_4 r3c20_1 r3c20_0"


RESOLVE = None


def ff(b):
    """Hierarchical reference of positional FF `rRcC_i` in the simplified RTL."""
    r = RESOLVE("reg_" + b)
    if r is None:
        sys.exit(f"FF reg_{b} not found in the emitted RTL (ff_names)")
    return "dut." + r


def vec(bits):
    return "{" + ",".join(ff(b) for b in bits.split()) + "}"


def frame(*b):
    return "spi_begin; " + " ".join(f"spi_byte(8'h{x:02x});" for x in b) + " spi_end;"


READ_STATUS = frame(0xA0, 0x00, 0xA0, 0xFF)  # READ bank reg 0x00; spi_rx = last byte


def read16(reg, tag):
    """READ bank 16-bit LE register (REG01 trigger addr, REG03 end addr; aw2-spi-registers.tsv): PTR <tag>=<hex>."""
    return ("spi_begin; spi_byte(8'ha0); " f"spi_byte(8'h{reg:02x}); spi_byte(8'ha0); spi_byte(8'hff); lo = spi_rx; "
            f'spi_byte(8\'hff); spi_end; $display("PTR {tag}=%04h sm=%b wa=%0d", {{spi_rx, lo}}, sm, wa);')


RING_EBR = ("ebr_r6c1", "ebr_r6c4", "ebr_r6c7", "ebr_r6c10", "ebr_r6c14", "ebr_r6c17")  # capture ring: 4-bit bank 0..2047 + 9-bit bank 2048..3071 (CS decode)


def ring_monitor(n, rtl):
    """Log the first n SELECTED port-A writes (WEA & CEA & CSA == CSDECODE_A): RW <ebr> ada dia a b wa.
    Also RINGSEL: per clk_main edge with WEA, which banks the chip selects enable (a word in both banks = duplicate)."""
    ebrs = [machxo2_inst_names.lookup(rtl, e) for e in RING_EBR]    # positional -> current instance names
    def param(e, k):
        return re.match(rf'{k}\("?(?:0b)?(\w+)"?\)', rtl[rtl.rindex(k, 0, rtl.index(f") {e} (")):]).group(1)
    dec = {e: int(param(e, "CSDECODE_A"), 2) for e in ebrs}
    wide = {e: param(e, "DATA_WIDTH_A") == "9" for e in ebrs}  # bank9 = 9-bit EBRs, bank4 = 4-bit
    sel = {e: f"(dut.{e}.WEA && dut.{e}.CEA && {{dut.{e}.CSA2,dut.{e}.CSA1,dut.{e}.CSA0}} == 3'd{dec[e]})" for e in ebrs}
    L = ["    integer nrw = 0;"]
    for e in ebrs:
        ada = "{" + ",".join(f"dut.{e}.ADA{i}" for i in range(12, -1, -1)) + "}"
        dia = "{" + ",".join(f"dut.{e}.DIA{i}" for i in range(8, -1, -1)) + "}"
        L.append(f"    always @(posedge dut.{e}.CLKA) if (cfg_done && {sel[e]} && nrw < {n * len(ebrs)}) begin")
        L.append(f'      nrw = nrw + 1; $display("RW t=%0t {e} ada=%h dia=%h a=%h b=%h wa=%0d", $realtime, {ada}, {dia}, adc_a, adc_b, wa); end')
    b4 = " || ".join(sel[e] for e in ebrs if not wide[e])
    b9 = " || ".join(sel[e] for e in ebrs if wide[e])
    we = f"dut.{ebrs[0]}.WEA"
    L.append("    integer nsel4 = 0, nsel9 = 0, nboth = 0, nnone = 0, wamax = 0;")
    L.append(f"    always @(posedge dut.{ebrs[0]}.CLKA) if (cfg_done && {we}) begin")
    L.append(f"      if (({b4}) && ({b9})) nboth = nboth + 1; else if ({b4}) nsel4 = nsel4 + 1; else if ({b9}) nsel9 = nsel9 + 1; else nnone = nnone + 1;")
    L.append("      if (wa > wamax) wamax = wa; end")
    L.append('    final $display("RINGSEL bank4=%0d bank9=%0d both=%0d none=%0d wa_max=%0d", nsel4, nsel9, nboth, nnone, wamax);')
    return "\n".join(L)


def build_tb(head_tb, arm, div, window_ns, reg02, reg0e=0x0c, reg17=0, step=True, ring=0, rtl="", ptrs=False, extra_ns=0, probes=(), rearm_auto=False):
    prefill_ns, trig_wait_ns = waits_ns(arm, div)
    strobe_ns = 1000.0 / (VCO_MHZ / (arm % 128 + 1)) * (div + 1)
    post_ns = int(2 * 1.25 * POST * strobe_ns)  # single channel: 2 strobes per word
    # --rearm-auto: drop REG02 force, re-arm via a REG17 write with AUTO; short-path timeout = 2047 strobes (#254)
    rearm = (f"      #{int(1.25 * POST * strobe_ns)}; wait (sm == 3'b000);  // first capture done (post-fill) before re-arm\n"
             f"      {frame(0xA8, 0x02, reg02 & ~0x04)}\n      {frame(0xA8, 0x17, 0x01)}\n"
             f"      #{int(1.25 * (2050 + PRE + POST) * strobe_ns)};\n") if rearm_auto else ""
    ptrs = (f"      #{post_ns}; {READ_STATUS} $display(\"STATUS done=%02x sm=%b wa=%0d\", spi_rx, sm, wa);\n"
            f"      {read16(0x01, 'trig')}\n      {read16(0x03, 'end')}\n") if ptrs else ""
    s = head_tb.read_text()
    head = s[:s.index("    initial begin\n        $dumpfile")]
    head = head.replace("always @(posedge XTAL_IN) adc_ramp <= adc_ramp + 8'd1;", "")
    head = re.sub(r"always @\* (ADC_D(\d)([AB])) = adc_ramp\[\d\];", lambda m: f"always @* {m.group(1)} = adc_{m.group(3).lower()}[{m.group(2)}];", head)  # D7 = MSB
    adc_decl = ("    reg [7:0] cnt_a, cnt_b;\n"
                "    reg [7:0] hold_a = 8'h93, hold_b = 8'h93;  // real ADC: output only moves on its encode edge (bench 0x0e=00 -> 0x93)\n"
                "    always @(posedge ADC_ENCA) hold_a <= adc_ramp;\n    always @(posedge ADC_ENCB) hold_b <= adc_ramp;\n"
                f"    wire [7:0] adc_a = {'cnt_a' if ring else 'hold_a'}, adc_b = {'cnt_b' if ring else 'hold_b'};\n")
    i = head.index("    always @* ADC_D")
    head = head[:i] + adc_decl + head[i:]  # declared before the pin assigns use them
    tasks = "\n".join(re.findall(r"^    task spi_\w+.*?endtask$", s, re.M | re.S))
    cfg = [(0x00, [1]), (0x01, [1]), (0x02, [reg02]), (0x03, [0x76, 0x80, 0x8a]), (0x06, [PRE & 0xff, PRE >> 8]), (0x08, [POST & 0xff, POST >> 8]),
           (0x0e, [reg0e]), (0x0f, list(div.to_bytes(4, "little"))), (0x17, [reg17])]
    stim = "\n".join("  " + frame(0xA8, a, *d) for a, d in cfg)
    return f"""{head}
    wire [7:0] wadr = {vec(WADR)};
    wire [7:0] wdat = {vec(WDAT)};
    wire [11:0] wa = {vec(WA)};
    // ADC model: --ring -> A/B independent LCG bytes per encode edge; else adc_ramp sampled on each encode edge
    reg [31:0] lf_a = 32'h0000ace1, lf_b = 32'h12345678;  // --ring: independent LCGs (no shift structure); bits 23:16 = sample
    always @(posedge ADC_ENCA) lf_a <= lf_a * 32'd1103515245 + 32'd12345;
    always @(posedge ADC_ENCB) lf_b <= lf_b * 32'd1664525 + 32'd1013904223;
    always @* begin cnt_a = lf_a[23:16]; cnt_b = lf_b[23:16]; end
    reg ctrl = 0; integer nstb = 0, nclk = 0, nenca = 0, nencb = 0; realtime t_step = 0, t_trg = 0, t_q = 0, w_in = 0; integer s_in = 0; reg cfg_done = 0;
    always @(posedge ADC_ENCA) nenca <= nenca + 1;
    always @(posedge ADC_ENCB) nencb <= nencb + 1;
    // capture FSM {{P,Q,C}}: 111 = wait trigger -> 001 post-fill -> 000 done (trace, #251)
    wire [2:0] sm = {{{ff('r7c19_6')}, {ff('r7c18_6')}, {ff('r5c19_4')}}};
    reg [2:0] sm_prev = 3'b000;
    always @(sm) begin
      $display("SM t=%0t pqc=%b", $realtime, sm);
      if (cfg_done && t_q == 0 && sm_prev == 3'b111) t_q = $realtime;  // left wait-trigger = capture triggered
      if (sm == 3'b111 && sm_prev != 3'b111) begin w_in = $realtime; s_in = nstb; end
      if (sm_prev == 3'b111 && sm != 3'b111) $display("WAIT111 in=%0t out=%0t strobes=%0d b0hist=%b", w_in, $realtime, nstb - s_in, {ff('r5c19_2')});
      sm_prev = sm;
    end
    initial adc_ramp = 8'h00;
    always @(posedge {ff('r10c9_7')}) if (t_step > 0 && t_trg == 0) t_trg = $realtime;
    always @(posedge dut.spec_clk_main) begin nclk <= nclk + 1; if ({ff('r4c18_7')}) nstb <= nstb + 1; end
    always @(posedge dut.CLK_62M5_WB) if (ctrl && {ff('r2c12_0')} && {ff('r2c12_2')} && dut.WB_ACK)
      $display("WBWR adr=%02x dat=%02x", wadr, wdat);
{ring_monitor(ring, rtl) if ring else ""}
{"".join(f'    always @(dut.{x}) if (cfg_done) $display("PROBE t=%0t {x}=%h", $realtime, dut.{x});' + chr(10) for x in probes)}
{tasks}
    initial begin : stim
      integer n0, w0, c0, ea, eb; reg [7:0] lo;
      #5000;
{stim}
      ctrl = 1;
      {frame(0xC8, 0x07, arm)}
      ctrl = 0; cfg_done = 1;
      #3000; n0 = nstb; w0 = wa; c0 = nclk; ea = nenca; eb = nencb; #{window_ns};
      $display("RATE div=%0d clk_main=%0d strobes=%0d wa_adv=%0d", {div}, nclk - c0, nstb - n0, (wa - w0 + 3072) % 3072);
      $display("ENC reg0e=%02x enca=%0d encb=%0d", {reg0e}, nenca - ea, nencb - eb);
      #{prefill_ns}; {READ_STATUS} $display("STATUS pre=%02x", spi_rx);
      t_step = $realtime; adc_ramp = {"8'h90" if step else "8'h00"}; #{trig_wait_ns + extra_ns};
      $display("TRIG reg02=%02x fired=%0d latency_ns=%0d", {reg02}, t_trg > 0, t_trg > 0 ? t_trg - t_step : -1);
      #{prefill_ns}; {READ_STATUS} $display("STATUS post=%02x", spi_rx);
      $display("CAPQ left_wait=%0d rel_step_ns=%0d", t_q > 0, t_q > 0 ? t_q - t_step : 0);
{ptrs}{rearm}      $finish;
    end
endmodule
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--arm", type=lambda x: int(x, 0), default=0x09)
    ap.add_argument("--div", type=int, default=4)
    ap.add_argument("--window-us", type=float, default=10.0)
    ap.add_argument("--reg02", type=lambda x: int(x, 0), default=0x01, help="TRIG_MODE_AWG (bit0 CH1 source)")
    ap.add_argument("--reg0e", type=lambda x: int(x, 0), default=0x0c, help="TIMEBASE_MODE (b0 interleave, b2/b3 CH on)")
    ap.add_argument("--reg17", type=lambda x: int(x, 0), default=0, help="TRIG_EDGE (b1 capture hold)")
    ap.add_argument("--no-step", action="store_true", help="hold the ADC at 0x00 (force-trigger check)")
    ap.add_argument("--ring", type=int, default=0, help="log the first N writes per ring EBR (ADC A/B = independent LCG bytes)")
    ap.add_argument("--pre", type=int, default=PRE, help="REG 06 pre-trigger fill (strobes)")
    ap.add_argument("--post", type=int, default=POST, help="REG 08 (post-trigger count)")
    ap.add_argument("--rearm-auto", action="store_true", help="after the first capture: clear REG02 force, write REG17=01 (re-arm, AUTO) and time the wait (WAIT111)")
    ap.add_argument("--probe", default="", help="comma list of RTL signals: PROBE line on every change after config")
    ap.add_argument("--extra-us", type=float, default=0, help="extra wait after the trigger step (REG17 AUTO timeout runs)")
    ap.add_argument("--ptrs", action="store_true", help="after the post-fill, read REG01 trigger / REG03 end address (PTR lines)")
    ap.add_argument("--rtl", default=str(REPO / "tmp/stage/V07/V07_rtl.v"))
    ap.add_argument("--head-tb", default=str(REPO / "tmp/sim/V07_spireg/tb.v"))
    a = ap.parse_args()
    global RESOLVE
    globals().update(PRE=a.pre, POST=a.post)
    RESOLVE = ff_names.load("V07", report=Path(a.rtl).with_name("V07_rtl_report.json"))
    LOG.parent.mkdir(parents=True, exist_ok=True)
    log = sim_no_ip.setup_logging()
    log.addHandler(__import__("logging").FileHandler(LOG))
    for p in (a.rtl, a.head_tb):
        if not Path(p).exists():
            sys.exit(f"missing {p} (stage: run_pipeline / machxo2_simplify; tb: spi_reg_check.py)")
    WORK.mkdir(parents=True, exist_ok=True)
    (WORK / "sim.out").unlink(missing_ok=True)  # a failed run must not leave the previous run's output to be read
    rtl = Path(a.rtl).read_text()
    (WORK / "rtl.v").write_text(rtl[:rtl.index("\nendmodule\n") + 11])  # aw2 only; stubs replaced by models
    (WORK / "tb.v").write_text(build_tb(Path(a.head_tb), a.arm, a.div, int(a.window_us * 1000), a.reg02, a.reg0e, a.reg17, not a.no_step, a.ring, rtl, a.ptrs, int(a.extra_us * 1000), [x for x in a.probe.split(',') if x], a.rearm_auto))
    vlib = Path(toolchain.diamond_root()) / "cae_library/simulation/verilog/machxo2"
    r = heavy_guard.guarded(["iverilog", "-g2012", "-y", str(vlib), "-Y", ".v", "-o", str(WORK / "sim.vvp"),
                             "-s", "aw2_tb", str(WORK / "rtl.v"), str(REPO / "scripts/efb_open_model.v"),
                             str(REPO / "scripts/pll_model.v"), str(WORK / "tb.v")], "iverilog", log)
    if r.returncode != 0:
        sys.exit(f"compile failed: {(r.stderr or r.stdout)[-2000:]}")
    out = sim_no_ip.run_vvp(WORK / "sim.vvp", WORK, 7000 + a.window_us + sum(waits_ns(a.arm, a.div)) / 1000 + a.ptrs * 2.5 * POST * 1000.0 / (VCO_MHZ / (a.arm % 128 + 1)) * (a.div + 1) / 1000 + a.extra_us * 1.25 + a.rearm_auto * 1.25 * (2050 + 2 * PRE + 2 * POST) * 1000.0 / (VCO_MHZ / (a.arm % 128 + 1)) * (a.div + 1) / 1000, log)
    if out is None:
        sys.exit("vvp timed out")
    (WORK / "sim.out").write_text(out)
    wr = sorted(set(re.findall(r"^WBWR adr=(\w+) dat=(\w+)", out, re.M)))
    rate = re.search(r"^RATE .*", out, re.M)
    log.info("CTRL [c8][07][%02x] WB writes (adr, dat): %s", a.arm, wr)
    log.info("%s", rate.group(0) if rate else "RATE missing")
    ok = ("07", f"{a.arm:02x}") in wr and rate is not None
    if rate:
        m = dict(kv.split("=") for kv in rate.group(0).split()[1:])
        stb, clk = int(m["strobes"]), int(m["clk_main"])
        want = round(a.window_us * VCO_MHZ / (a.arm % 128 + 1))  # clk_main = CLKOS = VCO / (PLL reg 7 + 1)
        log.info("clk_main %d cycles, expected %d (%g MHz)", clk, want, VCO_MHZ / (a.arm % 128 + 1))
        ok &= abs(clk - want) <= 1
        ok &= abs(stb * (a.div + 1) - clk) <= a.div + 1  # window phase: +-1 strobe
        if (a.reg0e & 0x0c) == 0x0c or a.reg0e & 0x01:  # both CH on / interleave: 1 ring pair per strobe (#246)
            ok &= stb == int(m["wa_adv"])
        else:  # single/no CH: observed 1 ring advance per 2 strobes (#251), logged not asserted
            log.info("ring advance per strobe %.2f (REG 0x0e=%02x)", int(m["wa_adv"]) / max(stb, 1), a.reg0e)
    if a.ring:  # every ring write selects exactly one bank (4-bit 0..2047 / 9-bit 2048..3071): no duplicate storage (#253)
        rs = re.search(r"^RINGSEL bank4=(\d+) bank9=(\d+) both=(\d+) none=(\d+) wa_max=(\d+)", out, re.M)
        log.info("%s (expect both=0 none=0)", rs.group(0) if rs else "RINGSEL missing")
        ok &= rs is not None and rs.group(3) == "0" and rs.group(4) == "0"
    trg = re.search(r"^TRIG reg02=\w+ fired=(\d) latency_ns=(-?\d+)", out, re.M)
    src_clocked = bool(a.reg0e & (0x05 if a.reg02 & 0x01 else 0x09))  # REG02 b0: CH1 source; a stopped ADC holds its output
    want_trg = not (a.reg02 & 0x02) and not a.no_step and src_clocked
    log.info("%s (expect fired=%d)", trg.group(0) if trg else "TRIG missing", want_trg)
    ok &= trg is not None and int(trg.group(1)) == want_trg
    enc = re.search(r"^ENC reg0e=\w+ enca=(\d+) encb=(\d+)", out, re.M)
    want_enc = (bool(a.reg0e & 0x05), bool(a.reg0e & 0x09))  # b0 interleave or CH on -> ODDR RST released
    log.info("%s (expect ENCA %s ENCB %s toggling)", enc.group(0) if enc else "ENC missing", *want_enc)
    ok &= enc is not None and (int(enc.group(1)) > 0, int(enc.group(2)) > 0) == want_enc
    capq = re.search(r"^CAPQ left_wait=(\d)", out, re.M)
    if a.rearm_auto:  # short-path AUTO timeout: 2047 ticks, 1 per strobe -> leaves 111 after 2048 strobes (#254)
        w = re.findall(r"^WAIT111 in=(\d+) out=(\d+) strobes=(\d+) b0hist=(\w)", out, re.M)
        log.info("AUTO wait (last capture): %s (expect strobes=2048, b0hist=0)", w[-1] if w else "missing")
        ok &= bool(w) and w[-1][2] == "2048" and w[-1][3] == "0"
    if a.ptrs:  # STATUS b0 = r5c5_D0: entered post-fill on a real trigger (not force / TRIG_FORCE_LATCH); held after done
        st = re.search(r"^STATUS done=\w?([0-9a-fx])", out, re.M)
        want_b0 = want_trg and not (a.reg17 & 0x02)
        log.info("STATUS done low nibble %s (expect b0=%d)", st.group(1) if st else "missing", want_b0)
        ok &= st is not None and st.group(1) != "x" and (int(st.group(1), 16) & 1) == want_b0
    want_q = not (a.reg17 & 0x02) and (want_trg or bool(a.reg02 & 0x04))  # hold blocks; real trigger or force
    log.info("%s (expect left_wait=%d)", capq.group(0) if capq else "CAPQ missing", want_q)
    ok &= capq is not None and int(capq.group(1)) == want_q
    for k, v in re.findall(r"^STATUS (pre|post)=(\w+)", out, re.M):
        log.info("STATUS %s-step: %s (logged only; bit meanings unverified)", k, v)
    log.info("RESULT %s", "PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
