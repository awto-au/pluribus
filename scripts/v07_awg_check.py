#!/usr/bin/env python3.15t
"""V07: AWG data-path sim check (#255): table (CMD 0x50) x amplitude (0x1c) + offset (0x1e), phase step from AWG_FREQ (0x18).

- Stimulus: REG02 b6 AWG_ENABLE, CMD 0x50 table write (512 x int16 BE, random incl. low nibble), phases of (amp, offset, freq).
- Monitor (every spec_clk_1 edge): phase accumulator, EBR read address, table data taps, product regs, DAC_D pads.
- Checks (each FAILS if the model is wrong; per-phase DAC compared sample-by-sample against the model):
  A. table: EBR read data == table[addr] >> 4 (low nibble ignored), at one fixed latency
  B. phase: acc[k+1] - acc[k] == AWG_FREQ (mod 2^32); address == acc[31:23]
  C. DAC == (OFFSET[15:4] + (signed12(T) * signed12(AMP[15:4])) >> 11) mod 4096 at one fixed latency per phase (T12 = table>>4); latency must agree across phases
  E. prescaler PRESCALE_CNT: +1 per spec_clk_1, PWM_CH1/CH2 duty = 1 - REG 0x0a/0x0c / 65536, bit 15 falls once per 65536
  D. amplitude 0 -> DAC == OFFSET[15:4]; offset sweep shifts DAC 1:1
- Env: $V07_SIM_WORK (sim dir). Log: tmp/logs/v07_awg_check.log. Needs tmp/sim/V07_spireg/tb.v (head testbench, read only).
Usage: V07_SIM_WORK=tmp/sim/V07_clk1 python3.15t scripts/v07_awg_check.py [--explore]
"""
import argparse
import logging
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import heavy_guard  # noqa: E402
import sim_no_ip  # noqa: E402
import toolchain  # noqa: E402
from lifters import machxo2_inst_names  # noqa: E402
import rtl_names  # noqa: E402
import rtl_names  # noqa: E402

REPO = sim_no_ip.REPO
WORK = (REPO / (os.environ.get("V07_SIM_WORK") or "tmp/sim/V07_awg")).resolve()
LOG = REPO / "tmp" / "logs" / "v07_awg_check.log"
SPI_HALF_NS = 55  # head tb spi_byte half period (tmp/sim/V07_spireg/tb.v)

# probes by analyst name (aw2-annotations), resolved to the current RTL by rtl_names.ref_map in build_tb
ACC = [f"AWG_PHASE_ACC_{k}" for k in range(32)]                     # acc[0..31]
ADDR = [f"AWG_TABLE_RADDR_{k}" for k in range(9)]                   # EBR ADR4..ADR12 = acc[31:23] delayed
HEAD = [f"AWG_TABLE_Q_{k}" for k in range(11)] + ["spec_AWG_EBR_DO2_OUT"]          # table data bit k, head stage
T2 = [f"AWG_TABLE_Q_{k}_D2" for k in range(11)] + ["AWG_EBR_DO2_OUT_D2"]           # same, 2 stages later
PROD = [f"AWG_PROD_{k}" for k in range(3, 16)]                     # add_25[3..15]
PRESC = [f"PRESCALE_CNT_{k}" for k in range(16)]                     # prescaler / PWM sawtooth
AMPC = [f"AWG_AMP_LO_CLK1_{k}" for k in range(4, 8)] + [f"AWG_AMP_HI_CLK1_{k}" for k in range(8)]  # amp12 = {HI[7:0], LO[7:4]}
DAC = [f"DAC_D{i}" for i in range(12)]


def cat(sigs, dut=True):
    return "{" + ",".join(("dut." if dut else "") + s for s in reversed(sigs)) + "}"


def frame(*b):
    return "spi_begin; " + " ".join(f"spi_byte(8'h{x:02x});" for x in b) + " spi_end;"


def table_words():
    """512 deterministic int16 words (LCG): all 16 bits exercised, low nibble random (must be ignored)."""
    x, out = 0x1234567, []
    for _ in range(512):
        x = (x * 1103515245 + 12345) & 0x7FFFFFFF
        out.append((x >> 8) & 0xFFFF)
    return out


# (tag, amp, offset, freq, clocks): window = clocks spec_clk_1 edges after the register frames
PHASES = ([
    ("p0_neg1", 0xFFF0, 0x8000, 0x00800000, 700),
    ("p1_half", 0x8000, 0x8000, 0x00800000, 700),
    ("p2_q_off", 0x4000, 0x2340, 0x00800000, 700),
    ("p3_amp0", 0x0000, 0x5670, 0x00800000, 300),
    ("p6_max", 0x7FF0, 0x8000, 0x00800000, 700),
    ("p4_f2", 0xA5A0, 0x1000, 0x01000000, 400),
    ("p5_f3", 0x3330, 0xC000, 0x00400000, 600),
    ("p7_frnd", 0x5A50, 0x8000, 0x9D2E6B5B, 400),  # freq bits and their complement: every accumulator / FREQ bit seen 0 and 1
    ("p8_fcmp", 0x5A50, 0x8000, 0x62D194A4, 400),
] + [(f"e{k}", 1 << (4 + k), 0x8000, 0x00800000, 80) for k in range(12)])  # one-hot amplitude: each amp bit alone
PWM_WORDS = (0x4000, 0xC000)  # CH1, CH2 VOFFSET for the PWM/prescaler window
PWM_CLKS = 2 * 65536 + 64


def build_tb(head_tb, words, phases=None, rtl=""):
    tbl_ebr = machxo2_inst_names.lookup(rtl, "ebr_r6c20")   # AWG table EBR, positional name -> current
    refs = rtl_names.ref_map(rtl)
    miss = [n for n in ACC + ADDR + HEAD + T2 + PROD + AMPC + PRESC if n not in refs]
    if miss:
        sys.exit(f"probe names not in the RTL: {miss[:6]} ({len(miss)})")
    r = lambda ns: [refs[n] for n in ns]   # noqa: E731
    phases = phases or PHASES
    s = head_tb.read_text()
    head = s[:s.index("    initial begin\n        $dumpfile")]
    tasks = "\n".join(re.findall(r"^    task spi_\w+.*?endtask$", s, re.M | re.S))
    tbl = " ".join(f"spi_byte(8'h{w >> 8:02x}); spi_byte(8'h{w & 255:02x});" for w in words)
    stim = [f"      {frame(0xA8, 0x02, 0x40)}  // AWG_ENABLE", f"      spi_begin; spi_byte(8'h50); spi_byte(8'h00); {tbl} spi_end;  // CMD_AWG_TABLE",
            '      $display("MARK table_done %0t", $realtime);', "      #5000;  // CS-high gap before the next frame (word 0 is still overwritten, logged by check A)"]
    if os.environ.get("V07_AWG_CLR_CMD"):   # control (#257): clear the stale SPI_CMD during the CS-high gap; word 0 must then survive
        stim.insert(3, f"      dut.{refs['SPI_CMD_4']} = 1'b0;")
    for tag, amp, off, freq, n in phases:
        stim.append(f"      {frame(0xA8, 0x1c, amp & 255, amp >> 8)}")
        stim.append(f"      {frame(0xA8, 0x1e, off & 255, off >> 8)}")
        stim.append(f"      {frame(0xA8, 0x18, *(freq >> (8 * i) & 255 for i in range(4)))}")
        stim.append(f'      mon = 1; $display("MARK {tag} S %0t amp=%04x off=%04x freq=%08x", $realtime, 16\'h{amp:04x}, 16\'h{off:04x}, 32\'h{freq:08x});')
        stim.append(f"      repeat ({n}) @(posedge dut.spec_clk_1);")
        stim.append(f'      mon = 0; $display("MARK {tag} E %0t", $realtime);')
    stim.append(f"      {frame(0xA8, 0x0a, PWM_WORDS[0] & 255, PWM_WORDS[0] >> 8)}")
    stim.append(f"      {frame(0xA8, 0x0c, PWM_WORDS[1] & 255, PWM_WORDS[1] >> 8)}")
    stim.append(f"      {frame(0xA8, 0x18, 0, 0, 0, 0)}")
    stim.append('      mon2 = 1; $display("MARK pwm S %0t", $realtime);')
    stim.append(f"      repeat ({PWM_CLKS}) @(posedge dut.spec_clk_1);")
    stim.append('      mon2 = 0; $display("MARK pwm E %0t", $realtime);')
    dacv = "{" + ",".join(DAC[::-1]) + "}"
    return f"""{head}
    reg mon = 0, mon2 = 0;
    always @(posedge dut.spec_clk_1) if (mon2) $display("P cnt=%h pwm=%b%b", {cat(r(PRESC))}, PWM_CH2, PWM_CH1);
    wire [11:0] dacv = {dacv};
    always @(posedge dut.spec_clk_1) if (mon)
      $display("S %0t acc=%h adr=%h q=%h t2=%h prod=%h amp=%h dac=%h", $realtime, {cat(r(ACC))}, {cat(r(ADDR))}, {cat(r(HEAD))},
               {cat(r(T2))}, {cat(r(PROD))}, {cat(r(AMPC))}, dacv);
    integer nw = 0;
    always @(posedge dut.spec_clk_main) if (dut.{tbl_ebr}.CSW0) begin nw = nw + 1;
      $display("W %0t n=%0d adw=%h di=%h", $realtime, nw, {{dut.{tbl_ebr}.ADW8,dut.{tbl_ebr}.ADW7,dut.{tbl_ebr}.ADW6,dut.{tbl_ebr}.ADW5,dut.{tbl_ebr}.ADW4,dut.{tbl_ebr}.ADW3,dut.{tbl_ebr}.ADW2,dut.{tbl_ebr}.ADW1,dut.{tbl_ebr}.ADW0}},
        {{dut.{tbl_ebr}.DI11,dut.{tbl_ebr}.DI10,dut.{tbl_ebr}.DI9,dut.{tbl_ebr}.DI8,dut.{tbl_ebr}.DI7,dut.{tbl_ebr}.DI6,dut.{tbl_ebr}.DI5,dut.{tbl_ebr}.DI4,dut.{tbl_ebr}.DI3,dut.{tbl_ebr}.DI2,dut.{tbl_ebr}.DI1,dut.{tbl_ebr}.DI0}}); end
{tasks}
    initial begin
      #5000;
{chr(10).join(stim)}
      $finish;
    end
endmodule
"""


def parse(out):
    marks, samples, ph = {}, {}, None
    pwm = []
    for ln in out.splitlines():
        m = re.match(r"MARK (\w+) S \d+ amp=(\w+) off=(\w+) freq=(\w+)", ln)
        if m:
            ph = m.group(1)
            marks[ph] = tuple(int(m.group(i), 16) for i in (2, 3, 4))
            samples[ph] = []
            continue
        if ln.startswith("MARK pwm S"):
            ph = "pwm"
            continue
        if ln.startswith("P cnt=") and ph == "pwm":
            pwm.append((int(ln[6:10], 16), int(ln[16], 2), int(ln[15], 2)))
            continue
        if ln.startswith("MARK") and " E " in ln:
            ph = None
            continue
        m = re.match(r"S \d+ acc=(\w+) adr=(\w+) q=(\w+) t2=(\w+) prod=(\w+) amp=(\w+) dac=(\w+)", ln)
        if m and ph and "x" not in ln.lower().split("acc=")[1]:
            samples[ph].append(tuple(int(m.group(i), 16) for i in range(1, 8)))
    return marks, samples, pwm


def sg12(x):
    return x - 4096 if x & 0x800 else x


def model_dac(t12, amp, off):
    """signed12 table x signed12 amplitude (Baugh-Wooley rows in the lift), >> 11, + OFFSET[15:4], 12-bit wrap."""
    return ((off >> 4) + ((sg12(t12) * sg12(amp >> 4)) >> 11)) & 0xFFF


def check(marks, samples, words, log, pwm=()):
    ok = True
    t12 = [w >> 4 for w in words]
    # B: phase
    for ph, (amp, off, freq) in marks.items():
        s = samples[ph]
        d = {(b[0] - a[0]) & 0xFFFFFFFF for a, b in zip(s, s[1:])}
        good = d == {freq} and all(b[1] == a[0] >> 23 for a, b in zip(s, s[1:]))  # address regs = acc[31:23] one clock later
        log.info("B %s phase step %s (want %08x), adr == acc[31:23]: %s", ph, sorted(f"{x:08x}" for x in d)[:3], freq, good)
        ok &= good
    # A: table read: q (EBR output, sr0 head) == t12[addr_prev]; find latency L over all phases
    allsm = [x for ph in samples for x in samples[ph]]
    # table word 0 is overwritten by the first data bytes of the next SPI frame (observed, logged below): samples sourced from address 0 are excluded
    lat_a = [L for L in range(0, 6) if all(s[2] == t12[samples[ph][i - L][1]] for ph in samples for i, s in enumerate(samples[ph]) if i >= L and samples[ph][i - L][1] != 0)]
    w0 = sorted({f"{samples[ph][i][2]:03x}" for ph in samples for i in range(3, len(samples[ph])) if samples[ph][i - 3][1] == 0})
    log.info("A observation: table word 0 reads back %s, written %03x (overwritten by the first data bytes of the next SPI frame; excluded from A/C)", w0, t12[0])
    log.info("A table read latency (clk, adr -> q head): %s over %d samples", lat_a, len(allsm))
    ok &= len(lat_a) == 1
    # C: DAC vs model at a fixed latency from adr
    lat_c = None
    for L in range(0, 24):
        res = {}
        for ph, (amp, off, freq) in marks.items():
            s = samples[ph]
            n = sum(1 for i in range(L, len(s)) if s[i][6] == model_dac(t12[s[i - L][1]], amp, off) or s[i - L][1] == 0)
            res[ph] = (n, len(s) - L)
        if all(a == b for a, b in res.values()):
            lat_c = L
            break
    log.info("C DAC == off12 + (sgn12(T)*sgn12(amp12))>>11, adr -> DAC latency: %s", lat_c)
    ok &= lat_c is not None
    if lat_c is None:
        for L in range(0, 24):
            log.info("   L=%d match %s", L, {ph: f"{sum(1 for i in range(L, len(s)) if s[i][6] == model_dac(t12[s[i - L][1]], *marks[ph][:2]))}/{len(s) - L}" for ph, s in samples.items()})
    # D: amp 0
    s = samples.get("p3_amp0", [])
    z = [x[6] for x in s[30:]]
    good = bool(z) and set(z) == {marks["p3_amp0"][1] >> 4}
    log.info("D amp=0: DAC constant %s (want %03x)", sorted(set(f"{v:03x}" for v in z))[:4], marks["p3_amp0"][1] >> 4)
    ok &= good
    # E: prescaler / PWM: 16-bit counter +1 per clock; PWM high fraction = 1 - word/65536 (aw2-spi-registers.tsv REG 0x0a/0x0c)
    steps = {(b[0] - a_[0]) & 0xFFFF for a_, b in zip(pwm, pwm[1:])}
    log.info("E prescaler cnt step per spec_clk_1: %s over %d samples (want {1})", sorted(steps)[:3], len(pwm))
    ok &= steps == {1} and len(pwm) > 65536
    for ch, word in zip((1, 2), PWM_WORDS):
        hi = sum(p[ch] for p in pwm[:65536])
        want = 65536 - word
        good = abs(hi - want) <= 4
        log.info("E PWM_CH%d high %d / 65536 clocks (want %d +-4, word %04x)", ch, hi, want, word)
        ok &= good
    wraps = sum(1 for a_, b in zip(pwm, pwm[1:]) if (a_[0] >> 15) == 1 and (b[0] >> 15) == 0)
    log.info("E cnt bit15 falling edges %d in %d clocks (want 2)", wraps, len(pwm))
    ok &= wraps == 2
    return ok


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rtl", default=str(REPO / "tmp/stage/V07/V07_rtl.v"))
    ap.add_argument("--head-tb", default=str(REPO / "tmp/sim/V07_spireg/tb.v"))
    ap.add_argument("--mutate", choices=["shift12", "unsigned_amp", "unsigned_table", "off_lo", "freq"], help="deliberately wrong model: the check must FAIL")
    ap.add_argument("--no-run", action="store_true", help="reuse WORK/sim.out")
    a = ap.parse_args()
    LOG.parent.mkdir(parents=True, exist_ok=True)
    log = sim_no_ip.setup_logging()
    log.addHandler(logging.FileHandler(LOG))
    words = table_words()
    WORK.mkdir(parents=True, exist_ok=True)
    if not a.no_run:
        (WORK / "sim.out").unlink(missing_ok=True)
        rtl = Path(a.rtl).read_text()
        (WORK / "rtl.v").write_text(rtl[:rtl.index("\nendmodule\n") + 11])
        (WORK / "tb.v").write_text(build_tb(Path(a.head_tb), words, rtl=rtl))
        vlib = Path(toolchain.diamond_root()) / "cae_library/simulation/verilog/machxo2"
        r = heavy_guard.guarded(["iverilog", "-g2012", "-y", str(vlib), "-Y", ".v", "-o", str(WORK / "sim.vvp"), "-s", "aw2_tb",
                                 str(WORK / "rtl.v"), str(REPO / "scripts/efb_open_model.v"), str(REPO / "scripts/pll_model.v"), str(WORK / "tb.v")], "iverilog", log)
        if r.returncode != 0:
            sys.exit(f"compile failed: {(r.stderr or r.stdout)[-2000:]}")
        spi_us = (1026 * 16 * SPI_HALF_NS) / 1000 + (len(PHASES) + 1) * 3 * 20 * 1.0
        total_us = 5 + spi_us + (sum(p[4] for p in PHASES) + PWM_CLKS) * 0.004 * 1.25 + 40
        out = sim_no_ip.run_vvp(WORK / "sim.vvp", WORK, total_us, log)
        if out is None:
            sys.exit("vvp timed out")
        (WORK / "sim.out").write_text(out)
    out = (WORK / "sim.out").read_text()
    marks, samples, pwm = parse(out)
    log.info("phases %s samples %s", list(marks), {k: len(v) for k, v in samples.items()})
    if not marks or not pwm or any(len(v) < 50 for v in samples.values()):
        log.error("RESULT FAIL (no samples)")
        sys.exit(1)
    global model_dac
    if a.mutate == "shift12":
        model_dac = lambda t, am, of: ((of >> 4) + ((sg12(t) * sg12(am >> 4)) >> 12)) & 0xFFF  # noqa: E731
    elif a.mutate == "unsigned_amp":
        model_dac = lambda t, am, of: ((of >> 4) + ((sg12(t) * (am >> 4)) >> 11)) & 0xFFF  # noqa: E731
    elif a.mutate == "unsigned_table":
        model_dac = lambda t, am, of: ((of >> 4) + ((t * sg12(am >> 4)) >> 11)) & 0xFFF  # noqa: E731
    elif a.mutate == "off_lo":
        model_dac = lambda t, am, of: ((of >> 3) + ((sg12(t) * sg12(am >> 4)) >> 11)) & 0xFFF  # noqa: E731
    elif a.mutate == "freq":
        marks = {k: (v[0], v[1], v[2] + 1) for k, v in marks.items()}
    ok = check(marks, samples, words, log, pwm)
    log.info("RESULT %s", "PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
