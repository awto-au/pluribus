#!/usr/bin/env python3.15t
"""V07: trace a CTRL (0xc8) SPI frame through the lifted fabric, and the capture strobe rate (#246).

- CTRL frame [0xc8][A][D] -> fabric WB master writes EFB address A with data D (A=0x07: PLL0 reg 7).
- clk_main follows the write: VCO / (arm+1) (EFB PLL bridge + EHXPLLJ model, scripts/pll_model.v).
- Strobe check: strobes and ring write-address advance over a window at REG 0x0f = --div.
- Trigger check: ADC step 0x00 -> 0x90 across the REG 0x03 window after the pre-fill; TRG (r10c9_7) must
  pulse iff REG 0x02 bit 1 is clear (bit 1 = trigger inhibit: holds r3c6_4, the edge-path entry, in reset).
- Needs tmp/sim/V07_spireg/tb.v (run scripts/spi_reg_check.py first) and tmp/stage/V07/V07_rtl.v.
Usage: python3.15t scripts/v07_ctrl_trace.py [--arm 0x09] [--div 4] [--window-us 10] [--reg02 0x01]
"""
import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ff_names  # noqa: E402
import heavy_guard  # noqa: E402
import sim_no_ip  # noqa: E402
import toolchain  # noqa: E402

REPO = sim_no_ip.REPO
WORK = REPO / "tmp" / "sim" / "V07_ctrl"
LOG = REPO / "tmp" / "logs" / "v07_ctrl_trace.log"
VCO_MHZ = 500.0  # V07 PLL: 25 MHz x CLKFB_DIV 10 x CLKOS3_DIV 2 (INT_DIVD feedback)
PRE = 288  # REG 06 pre-trigger fill written below (0x0120 strobes)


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


def build_tb(head_tb, arm, div, window_ns, reg02):
    prefill_ns, trig_wait_ns = waits_ns(arm, div)
    s = head_tb.read_text()
    head = s[:s.index("    initial begin\n        $dumpfile")]
    head = head.replace("always @(posedge XTAL_IN) adc_ramp <= adc_ramp + 8'd1;", "")
    head = re.sub(r"always @\* (ADC_D(\d)[AB]) = adc_ramp\[\d\];", r"always @* \1 = adc_ramp[\2];", head)  # D7 = MSB
    tasks = "\n".join(re.findall(r"^    task spi_\w+.*?endtask$", s, re.M | re.S))
    cfg = [(0x00, [1]), (0x01, [1]), (0x02, [reg02]), (0x03, [0x76, 0x80, 0x8a]), (0x06, [PRE & 0xff, PRE >> 8]), (0x08, [0x20, 1]),
           (0x0e, [0x0c]), (0x0f, list(div.to_bytes(4, "little"))), (0x17, [0])]
    stim = "\n".join("  " + frame(0xA8, a, *d) for a, d in cfg)
    return f"""{head}
    wire [7:0] wadr = {vec(WADR)};
    wire [7:0] wdat = {vec(WDAT)};
    wire [11:0] wa = {vec(WA)};
    reg ctrl = 0; integer nstb = 0, nclk = 0; realtime t_step = 0, t_trg = 0;
    initial adc_ramp = 8'h00;
    always @(posedge {ff('r10c9_7')}) if (t_step > 0 && t_trg == 0) t_trg = $realtime;
    always @(posedge dut.spec_clk_main) begin nclk <= nclk + 1; if ({ff('r4c18_7')}) nstb <= nstb + 1; end
    always @(posedge dut.n3213) if (ctrl && {ff('r2c12_0')} && {ff('r2c12_2')} && dut.n84)
      $display("WBWR adr=%02x dat=%02x", wadr, wdat);
{tasks}
    initial begin : stim
      integer n0, w0, c0;
      #5000;
{stim}
      ctrl = 1;
      {frame(0xC8, 0x07, arm)}
      ctrl = 0;
      #3000; n0 = nstb; w0 = wa; c0 = nclk; #{window_ns};
      $display("RATE div=%0d clk_main=%0d strobes=%0d wa_adv=%0d", {div}, nclk - c0, nstb - n0, (wa - w0 + 4096) % 4096);
      #{prefill_ns}; {READ_STATUS} $display("STATUS pre=%02x", spi_rx);
      t_step = $realtime; adc_ramp = 8'h90; #{trig_wait_ns};
      $display("TRIG reg02=%02x fired=%0d latency_ns=%0d", {reg02}, t_trg > 0, t_trg > 0 ? t_trg - t_step : -1);
      #{prefill_ns}; {READ_STATUS} $display("STATUS post=%02x", spi_rx);
      $finish;
    end
endmodule
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--arm", type=lambda x: int(x, 0), default=0x09)
    ap.add_argument("--div", type=int, default=4)
    ap.add_argument("--window-us", type=float, default=10.0)
    ap.add_argument("--reg02", type=lambda x: int(x, 0), default=0x01, help="TRIG_MODE_AWG (bit0 CH1 source)")
    ap.add_argument("--rtl", default=str(REPO / "tmp/stage/V07/V07_rtl.v"))
    ap.add_argument("--head-tb", default=str(REPO / "tmp/sim/V07_spireg/tb.v"))
    a = ap.parse_args()
    global RESOLVE
    RESOLVE = ff_names.load("V07", report=Path(a.rtl).with_name("V07_rtl_report.json"))
    LOG.parent.mkdir(parents=True, exist_ok=True)
    log = sim_no_ip.setup_logging()
    log.addHandler(__import__("logging").FileHandler(LOG))
    for p in (a.rtl, a.head_tb):
        if not Path(p).exists():
            sys.exit(f"missing {p} (stage: run_pipeline / machxo2_simplify; tb: spi_reg_check.py)")
    WORK.mkdir(parents=True, exist_ok=True)
    rtl = Path(a.rtl).read_text()
    (WORK / "rtl.v").write_text(rtl[:rtl.index("\nendmodule\n") + 11])  # aw2 only; stubs replaced by models
    (WORK / "tb.v").write_text(build_tb(Path(a.head_tb), a.arm, a.div, int(a.window_us * 1000), a.reg02))
    vlib = Path(toolchain.diamond_root()) / "cae_library/simulation/verilog/machxo2"
    r = heavy_guard.guarded(["iverilog", "-g2012", "-y", str(vlib), "-Y", ".v", "-o", str(WORK / "sim.vvp"),
                             "-s", "aw2_tb", str(WORK / "rtl.v"), str(REPO / "scripts/efb_open_model.v"),
                             str(REPO / "scripts/pll_model.v"), str(WORK / "tb.v")], "iverilog", log)
    if r.returncode != 0:
        sys.exit(f"compile failed: {(r.stderr or r.stdout)[-2000:]}")
    out = sim_no_ip.run_vvp(WORK / "sim.vvp", WORK, 7000 + a.window_us + sum(waits_ns(a.arm, a.div)) / 1000, log)
    if out is None:
        sys.exit("vvp timed out")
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
        ok &= abs(stb * (a.div + 1) - clk) <= a.div + 1 and stb == int(m["wa_adv"])  # window phase: +-1 strobe
    trg = re.search(r"^TRIG reg02=\w+ fired=(\d) latency_ns=(-?\d+)", out, re.M)
    want_trg = not (a.reg02 & 0x02)
    log.info("%s (expect fired=%d)", trg.group(0) if trg else "TRIG missing", want_trg)
    ok &= trg is not None and int(trg.group(1)) == want_trg
    for k, v in re.findall(r"^STATUS (pre|post)=(\w+)", out, re.M):
        log.info("STATUS %s-step: %s (logged only; bit meanings unverified)", k, v)
    log.info("RESULT %s", "PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
