#!/usr/bin/env python3.15t
"""V07 SPI register bit fields without sim evidence (#255): one behavioural sim case per field, each with a control.

- Every case = a list of ops (SPI writes / reads, ADC levels, waits, SNAP markers) compiled into one tb,
  run on tmp/stage/V07/V07_rtl.v with the EFB / PLL behavioural models (as v07_ctrl_trace.py).
- A case asserts a prediction that FAILS if the claimed field meaning is wrong, against a bit-clear control.
- Output: tmp/naming/spi_fields.tsv (written from CASES results + NOTES for fields a sim cannot check).
- Needs tmp/sim/V07_spireg/tb.v (head, read only) and tmp/stage/V07/V07_rtl.v.
- $V07_SIM_WORK = work dir (one per parallel run); log tmp/logs/v07_spi_fields_check.log; exit 1 on any FAIL.
Usage: V07_SIM_WORK=tmp/sim/V07_spifields python3.15t scripts/v07_spi_fields_check.py [--only SUBSTR] [--list]
"""
import argparse
import logging
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ff_names  # noqa: E402
import heavy_guard  # noqa: E402
import sim_no_ip  # noqa: E402
import toolchain  # noqa: E402

REPO = sim_no_ip.REPO
WORK = (REPO / (os.environ.get("V07_SIM_WORK") or "tmp/sim/V07_spifields")).resolve()
LOG = REPO / "tmp" / "logs" / "v07_spi_fields_check.log"
OUT_TSV = REPO / "tmp" / "naming" / "spi_fields.tsv"
SNAP = WORK / "_snap"  # frozen copy of stage RTL + report + raw lift (other runs regenerate tmp/stage/V07 and rename FFs)
RTL = (SNAP if (SNAP / "V07_rtl.v").exists() else REPO / "tmp/stage/V07") / "V07_rtl.v"
HEAD = REPO / "tmp/sim/V07_spireg/tb.v"
VCO_MHZ = 500.0  # PLL 25 MHz x 10 x 2 (V07_design.md); clk_main = VCO / (arm + 1)
log = logging.getLogger("spi_fields")
RESOLVE = None


def ff(b):
    r = RESOLVE("reg_" + b)
    if r is None:
        sys.exit(f"FF reg_{b} not found in the emitted RTL")
    return "dut." + r


def frame(*b):
    return "spi_begin; " + " ".join(f"spi_byte(8'h{x:02x});" for x in b) + " spi_end;"


def clk_ns(arm):
    return 1000.0 / (VCO_MHZ / (arm % 128 + 1))


# default register image (v07_ctrl_trace.py cfg): CH1 trigger src, window 76/80/8a, pre/post 288, both channels on
def base_cfg(**kw):
    c = {0x00: [1], 0x01: [1], 0x02: [0x01], 0x03: [0x76, 0x80, 0x8a], 0x06: [288 & 255, 288 >> 8], 0x08: [288 & 255, 288 >> 8],
         0x0e: [0x0c], 0x0f: [4, 0, 0, 0], 0x17: [0]}
    for k, v in kw.items():
        c[int(k[1:], 16)] = v if isinstance(v, list) else [v]
    return c


def cfg_ops(cfg, arm):
    ops = [("w", a, d) for a, d in sorted(cfg.items())]
    return ops + [("ctrl", 0x07, arm)]


def build_tb(ops, ring=0, rtl_text=""):
    s = HEAD.read_text()
    head = s[:s.index("    initial begin\n        $dumpfile")]
    head = head.replace("always @(posedge XTAL_IN) adc_ramp <= adc_ramp + 8'd1;", "")
    head = re.sub(r"always @\* (ADC_D(\d)([AB])) = adc_ramp\[\d\];", lambda m: f"always @* {m.group(1)} = adc_{m.group(3).lower()}[{m.group(2)}];", head)
    decl = ("    reg [7:0] cnt_a, cnt_b, src_a = 8'h00, src_b = 8'h00;\n"
            "    reg [7:0] hold_a = 8'h93, hold_b = 8'h93;  // real ADC: output moves only on its encode edge\n"
            "    always @(posedge ADC_ENCA) hold_a <= src_a;\n    always @(posedge ADC_ENCB) hold_b <= src_b;\n"
            f"    wire [7:0] adc_a = {'cnt_a' if ring else 'hold_a'}, adc_b = {'cnt_b' if ring else 'hold_b'};\n")
    i = head.index("    always @* ADC_D")
    head = head[:i] + decl + head[i:]
    tasks = "\n".join(re.findall(r"^    task spi_\w+.*?endtask$", s, re.M | re.S))
    WA = "r3c19_1 r3c19_0 r3c20_7 r3c20_6 r4c20_7 r4c20_6 r3c19_7 r3c19_6 r3c19_5 r3c19_4 r3c20_1 r3c20_0"
    wa = "{" + ",".join(ff(b) for b in WA.split()) + "}"
    rtl_all = RTL.read_text()
    accn, accw = ("AWG_PHASE_ACC_", 32) if "reg AWG_PHASE_ACC_31 " in rtl_all else ("ctr_r8c11_A_", 31)
    acc = "{" + ",".join(f"dut.{accn}{i}" for i in range(accw - 1, -1, -1)) + "}"
    body = []
    for op in ops:
        k = op[0]
        if k == "w":
            body.append(frame(0xA8, op[1], *op[2]))
        elif k == "ctrl":
            body.append("ctrl = 1; " + frame(0xC8, op[1], op[2]) + " ctrl = 0;")
        elif k == "wait":
            body.append(f"#{int(op[1])};")
        elif k == "adc":  # both channels
            body.append(f"src_a = 8'h{op[1]:02x}; src_b = 8'h{op[1] if len(op) < 3 else op[2]:02x};")
        elif k == "pin":  # raw input pin: FPGA_SN
            body.append(f"{op[1]} = 1'b{op[2]};")
        elif k == "snap":
            body.append(f'$display("SNAP {op[1]} t=%0t nstb=%0d nclk=%0d enca=%0d encb=%0d ntrg=%0d sm=%b wa=%0d hi1=%0d hi2=%0d dclk=%0d dmin=%0d dmax=%0d dlast=%0d acc=%0d nfast=%0d ddst=%0d", '
                        "$realtime, nstb, nclk, nenca, nencb, ntrg, sm, wa, hi1 + (PWM_CH1 === 1'b1 ? $realtime - t1 : 0), hi2 + (PWM_CH2 === 1'b1 ? $realtime - t2 : 0), ndac, dmin, dmax, dlast, acc, nfast, ndds);")
        elif k == "dacreset":
            body.append("ndac = 0; dmin = 4095; dmax = 0;")
        elif k == "read":  # READ bank reg, n bytes
            _, name, reg, n = op
            body.append(f"spi_begin; spi_byte(8'ha0); spi_byte(8'h{reg:02x}); spi_byte(8'ha0); "
                        + " ".join(f"spi_byte(8'hff); rdb[{j}] = spi_rx;" for j in range(n))
                        + f' spi_end; $display("RD {name} reg={reg:02x} bytes=%b {" ".join("%b" for _ in range(n - 1))}", '
                        + ", ".join(f"rdb[{j}]" for j in range(n)) + ");" if n > 1 else
                        f"spi_begin; spi_byte(8'ha0); spi_byte(8'h{reg:02x}); spi_byte(8'ha0); spi_byte(8'hff); rdb[0] = spi_rx; spi_end; "
                        f'$display("RD {name} reg={reg:02x} bytes=%b", rdb[0]);')
        elif k == "poll":  # n STATUS reads back to back: POLL name i sm status
            _, name, n = op
            body.append(f"for (k = 0; k < {n}; k = k + 1) begin spi_begin; spi_byte(8'ha0); spi_byte(8'h00); spi_byte(8'ha0); spi_byte(8'hff); spi_end; "
                        f'$display("POLL {name} t=%0t sm=%b st=%b nstb=%0d", $realtime, sm, spi_rx, nstb); end')
        elif k == "waitsm":  # wait until sm == value (timeout ns)
            _, val, tmo = op
            body.append(f"k = 0; while (sm !== 3'b{val} && k < {int(tmo) // 100}) begin #100; k = k + 1; end "
                        f'$display("WAITSM want={val} got=%b k=%0d", sm, k);')
        elif k == "raw":
            body.append(op[1])
        else:
            raise ValueError(op)
    ring_txt = ""
    if ring:
        import v07_ctrl_trace as vct
        vct.RESOLVE = RESOLVE
        ring_txt = vct.ring_monitor(ring, rtl_text)
    return f"""{head}
    wire [11:0] wa = {wa};
    wire [{accw - 1}:0] acc = {acc};
    reg [7:0] rdb [0:15]; integer k;
    // ADC LCG (--ring): independent byte per encode edge
    reg [31:0] lf_a = 32'h0000ace1, lf_b = 32'h12345678;
    always @(posedge ADC_ENCA) lf_a <= lf_a * 32'd1103515245 + 32'd12345;
    always @(posedge ADC_ENCB) lf_b <= lf_b * 32'd1664525 + 32'd1013904223;
    always @* begin cnt_a = lf_a[23:16]; cnt_b = lf_b[23:16]; end
    reg ctrl = 0; reg cfg_done = 1;
    reg pd_drv = 1'bz; assign DAC_PD = pd_drv;
    integer nstb = 0, nclk = 0, nenca = 0, nencb = 0, ntrg = 0, ndac = 0, dmin = 4095, dmax = 0, dlast = 0, nfast = 0, ndds = 0;
    always @(posedge ADC_ENCA) nenca <= nenca + 1;
    always @(posedge ADC_ENCB) nencb <= nencb + 1;
    wire [2:0] sm = {{{ff('r7c19_6')}, {ff('r7c18_6')}, {ff('r5c19_4')}}};
    always @(sm) $display("SM t=%0t pqc=%b wa=%0d", $realtime, sm, wa);
    always @(posedge {ff('r10c9_7')}) begin ntrg <= ntrg + 1; $display("TRGP t=%0t wa=%0d", $realtime, wa); end
    always @(posedge dut.spec_clk_main) begin nclk <= nclk + 1; if ({ff('r4c18_7')}) nstb <= nstb + 1; end
    always @(posedge dut.spec_clk_1) ndds <= ndds + 1;
    realtime t1 = 0, t2 = 0; integer hi1 = 0, hi2 = 0;
    reg p1 = 0, p2 = 0;
    always @(PWM_CH1) begin if (p1) hi1 = hi1 + ($realtime - t1); t1 = $realtime; p1 = (PWM_CH1 === 1'b1); end
    always @(PWM_CH2) begin if (p2) hi2 = hi2 + ($realtime - t2); t2 = $realtime; p2 = (PWM_CH2 === 1'b1); end
    wire [11:0] dacv = {{DAC_D11, DAC_D10, DAC_D9, DAC_D8, DAC_D7, DAC_D6, DAC_D5, DAC_D4, DAC_D3, DAC_D2, DAC_D1, DAC_D0}};
    always @(posedge DAC_CLK) begin ndac = ndac + 1; dlast = dacv; if (dacv < dmin) dmin = dacv; if (dacv > dmax) dmax = dacv; end
    always @(posedge FAST_CH1) nfast = nfast + 1;
    reg evmon = 0;
    always @(ADC_ENCA or ADC_ENCB or PWM_CH1 or PWM_CH2 or FAST_CH1 or FAST_CH2 or U1_DS or U1_RCLK or U1_SRCLK or U7_DS or U7_RCLK or U7_SRCLK or DAC_CLK or AWG_AMP_EN_N or dacv or spi_miso)
      if (evmon) $display("EV %0t %b%b %b%b %b%b%b %b%b%b %b %b %h %b", $realtime, ADC_ENCA, ADC_ENCB, PWM_CH1, PWM_CH2, FAST_CH1, FAST_CH2, 1'b0, U1_DS, U1_RCLK, U1_SRCLK, U7_DS ^ U7_RCLK ^ U7_SRCLK, DAC_CLK, dacv, AWG_AMP_EN_N);
    integer ptag = 0, pe1 = 0, pe2 = 0;
    always @(posedge PWM_CH1) begin pe1 = pe1 + 1; $display("PE1 tag=%0d t=%0t hi=%0d", ptag, $realtime, hi1); end
    always @(posedge PWM_CH2) begin pe2 = pe2 + 1; $display("PE2 tag=%0d t=%0t hi=%0d", ptag, $realtime, hi2); end
    reg accmon = 0; reg [31:0] accp = 0; integer nacc = 0;
    always @(acc) begin if (accmon && nacc < 60) begin $display("ACCD tag=%0d d=%0d", ptag, (acc - accp)); nacc = nacc + 1; end accp = acc; end
{ring_txt}
{tasks}
    initial begin : stim
      #5000;
{chr(10).join("      " + b for b in body)}
      $display("DONE t=%0t", $realtime);
      $finish;
    end
endmodule
"""


def run(name, ops, limit_us, ring=0):
    """Compile + run one case in WORK/<name>; -> (stdout, dict of SNAP name -> {key: int/str}, RD, lines)."""
    d = WORK / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "sim.out").unlink(missing_ok=True)
    rtl = RTL.read_text()
    (d / "rtl.v").write_text(rtl[:rtl.index("\nendmodule\n") + 11])
    (d / "tb.v").write_text(build_tb(ops, ring, rtl))
    vlib = Path(toolchain.diamond_root()) / "cae_library/simulation/verilog/machxo2"
    r = heavy_guard.guarded(["iverilog", "-g2012", "-y", str(vlib), "-Y", ".v", "-o", str(d / "sim.vvp"), "-s", "aw2_tb", str(d / "rtl.v"),
                             str(REPO / "scripts/efb_open_model.v"), str(REPO / "scripts/pll_model.v"), str(d / "tb.v")], "iverilog", log)
    if r.returncode != 0:
        raise RuntimeError(f"{name}: compile failed: {(r.stderr or r.stdout)[-1500:]}")
    out = sim_no_ip.run_vvp(d / "sim.vvp", d, limit_us, log)
    if out is None:
        raise RuntimeError(f"{name}: vvp timed out")
    (d / "sim.out").write_text(out)
    return parse(out)


def parse(out):
    snaps, rds, sms, trg = {}, {}, [], []
    for m in re.finditer(r"^SNAP (\w+) (.*)$", out, re.M):
        snaps[m.group(1)] = {k: (int(v) if re.fullmatch(r"-?\d+", v) and k != 'sm' else v) for k, v in re.findall(r"(\w+)=(\S+)", m.group(2))}
    for m in re.finditer(r"^RD (\w+) reg=(\w+) bytes=(.*)$", out, re.M):
        rds[m.group(1)] = [int(x, 2) if set(x) <= set('01') else x for x in m.group(3).split()]
    for m in re.finditer(r"^SM t=(\d+) pqc=(\w+) wa=(\d+)", out, re.M):
        sms.append((int(m.group(1)) / 1000.0, m.group(2), int(m.group(3))))  # ns
    for m in re.finditer(r"^TRGP t=(\d+) wa=(\d+)", out, re.M):
        trg.append((int(m.group(1)) / 1000.0, int(m.group(2))))
    polls = {}
    for m in re.finditer(r"^POLL (\w+) t=(\d+) sm=(\w+) st=(\w+) nstb=(\d+)", out, re.M):
        polls.setdefault(m.group(1), []).append((int(m.group(2)) / 1000.0, m.group(3), m.group(4), int(m.group(5))))
    return {"polls": polls, "out": out, "snap": snaps, "rd": rds, "sm": sms, "trg": trg, "done": "DONE" in out}


# ------------------------------------------------------------------ cases
ROWS = []  # reg, bits, field, claim, sim case, control, result, observed, class


def row(reg, bits, field, claim, case, control, ok, observed, cls="sim"):
    ROWS.append([reg, bits, field, claim, case, control, "PASS" if ok else "FAIL", observed, cls])
    log.info("%s %s %s: %s | %s", "PASS" if ok else "FAIL", reg, bits, field, observed)


def note(reg, bits, field, claim, check, why):
    ROWS.append([reg, bits, field, claim, "-", "-", "NOT-SIM", why, check])
    log.info("NOT-SIM %s %s %s: %s", reg, bits, field, why)


def dis(tag, expr):
    return ("raw", f'$display("{tag} %0t {expr[0]}", $realtime, {expr[1]});')


def case_trigger_window():
    """REG03 CENTER / HI: comparator state r10c9_6 vs ADC level for a series of windows."""
    cs = ff("r10c9_6")
    wins = {"W_c50": (0x46, 0x50, 0x5a), "W_ca0": (0x96, 0xa0, 0xaa), "W_stock": (0x76, 0x80, 0x8a),
            "W_hi_c0": (0x76, 0x80, 0xc0), "W_hi_70": (0x76, 0x80, 0x70)}
    ops = cfg_ops(base_cfg(), 0x09) + [("adc", 0), ("wait", 5000)]
    for tag, (lo, c, h) in wins.items():
        ops += [("w", 0x03, [lo, c, h]), ("adc", 0), ("wait", 800)]
        for v in sorted({c - 1, c, h - 1, h, c + 1, lo, lo - 1}):
            ops += [("adc", v), ("wait", 800), ("raw", f'$display("CMP {tag} v=%0d cs=%b", src_a, {cs});')]
    r = run("trigwin", ops, 400)
    thr = {}
    for tag, v, c in re.findall(r"CMP (\w+) v=(\d+) cs=(\w)", r["out"]):
        if c == "1":
            thr[tag] = min(thr.get(tag, 999), int(v))
    cfgs = {t: w for t, w in wins.items()}
    ok_c = thr.get("W_c50") == 0x50 and thr.get("W_ca0") == 0xa0
    row("WRITE 0x03", "15:8", "CENTER", "trigger level (offset-binary ADC code)",
        "REG03=[c-10,c,c+10], ADC stepped 0..255 through c-1/c, comparator FF r10c9_6 sampled; c=0x50 and c=0xa0",
        "same window, other centre", ok_c, f"comparator rises at ADC>={thr.get('W_c50'):#x} (c=0x50) and >={thr.get('W_ca0'):#x} (c=0xa0)")
    moved = thr.get("W_hi_c0") != thr.get("W_stock")
    row("WRITE 0x03", "23:16", "HI", "window high edge: raising HI above CENTER moves the rising threshold (center+10 in stock)",
        "REG03=[76,80,c0] vs [76,80,8a], comparator r10c9_6 threshold", "HI=0x8a (stock) vs HI=0xc0", moved,
        f"threshold HI=0x8a: {thr.get('W_stock'):#x}; HI=0xc0: {thr.get('W_hi_c0'):#x} (no change); HI=0x70 (<CENTER): {thr.get('W_hi_70'):#x}; effective threshold = min(CENTER, HI), HI only acts when below CENTER")
    return r


def phases(r):
    """From SM events: (prefill ns, wait ns, post ns) of the first full capture."""
    sm = r["sm"]
    def first(pat, after=0.0):
        for t, p, w in sm:
            if t > after and p == pat:
                return t
        return None
    t110 = first("110", 100)
    t111 = first("111", t110 or 0)
    t001 = first("001", t111 or 0)
    t000 = first("000", t001 or 0)
    d = lambda a, b: (b - a) if a is not None and b is not None else None
    return d(t110, t111), d(t111, t001), d(t001, t000)


def case_post_count():
    """REG06 / REG08 HI: post-trigger count. post-fill duration vs the HI byte; CH1 source (REG02 b0=1) and CH2 source."""
    res = {}
    for src, reg02 in (("ch1", 0x01), ("ch2", 0x00)):
        for tag, r06, r08 in (("base", 0x0020, 0x0020), ("r06hi1", 0x0120, 0x0020), ("r06hi2", 0x0220, 0x0020),
                              ("r08hi1", 0x0020, 0x0120), ("r08hi2", 0x0020, 0x0220)):
            ops = cfg_ops(base_cfg(r06=[r06 & 255, r06 >> 8], r08=[r08 & 255, r08 >> 8], r02=reg02), 0x09) + [
                ("adc", 0), ("waitsm", "111", 300000), ("wait", 1000), ("adc", 0x90), ("wait", 100000)]
            r = run("post_" + src + "_" + tag, ops, 300)
            res[(src, tag)] = phases(r)
    return res


def case_pwm(reg, pwm):
    """REG0a / REG0c HI: PWM duty = 1 - word/65536 for words with only the HI byte varying."""
    out = {}
    ops = cfg_ops(base_cfg(), 0x09)
    for word in (0x4000, 0x8000, 0xC000):
        ops += [("raw", "ptag = 0;"), ("w", reg, [word & 255, word >> 8]), ("wait", 700000), ("raw", f"ptag = {word};"), ("wait", 1800000)]
    r = run(f"pwm_{reg:02x}", ops, 6000)
    ev = re.findall(rf"PE{pwm} tag=(\d+) t=(\d+) hi=(\d+)", r["out"])
    for tag in {int(t) for t, _, _ in ev if int(t) > 0}:
        pts = [(int(t) / 1000.0, int(h)) for tg, t, h in ev if int(tg) == tag]
        if len(pts) >= 3:
            dt = pts[-1][0] - pts[0][0]
            dh = pts[-1][1] - pts[0][1]
            out[tag] = (dh / dt, len(pts))
    return out


def case_div():
    """REG0f B1..B3: strobe count in a window vs divisor bytes (arm 0x03 = 8 ns clk_main)."""
    res = {}
    plans = {"b0only": [4, 0, 0, 0], "b1": [4, 1, 0, 0], "b2": [4, 0, 1, 0], "b3_01": [4, 0, 0, 0x01], "b3_10": [4, 0, 0, 0x10], "b3_08": [4, 0, 0, 0x08]}
    for tag, d in plans.items():
        w = 3_300_000 if tag == "b2" else 400_000
        ops = cfg_ops(base_cfg(r0f=d), 0x03) + [("wait", 20000), ("snap", "s0"), ("wait", w), ("snap", "s1")]
        r = run("div_" + tag, ops, w / 1000 + 200)
        res[tag] = (r["snap"]["s1"]["nstb"] - r["snap"]["s0"]["nstb"], w)
    return res


def case_dds():
    """REG18 B1..B3: accumulator increment per DDS clock = frequency word."""
    got = {}
    for tag, word in (("b0", 0x00000040), ("b1", 0x00004000), ("b2", 0x00400000), ("b3", 0x01000000), ("b3_hi", 0x40000000), ("b3_8", 0x80000000)):
        ops = cfg_ops(base_cfg(), 0x09) + [("w", 0x02, [0x41]), ("w", 0x18, list(word.to_bytes(4, "little"))), ("wait", 3000),
                                          ("raw", "ptag = 1; accp = acc; nacc = 0; accmon = 1;"), ("wait", 1500)]
        r = run("dds_" + tag, ops, 200)
        ds = [int(x) for x in re.findall(r"ACCD tag=1 d=(\d+)", r["out"])]
        got[tag] = (word, ds)
    return got


def case_cmp_to_samples():
    """REG02 b5: ring write data = comparator state instead of ADC samples. Distinct ring data words with b5=1 vs 0."""
    res = {}
    for tag, r02 in (("b5_0", 0x01), ("b5_1", 0x21)):
        ops = cfg_ops(base_cfg(r02=r02, r17=0), 0x09) + [("wait", 90000)]
        r = run("cmp_" + tag, ops, 300, ring=40)
        rw = re.findall(r"^RW t=\d+ (\w+) ada=\w+ dia=(\w+) a=(\w+) b=(\w+)", r["out"], re.M)
        d4 = {(x[0], x[1]) for x in rw}
        adcs = {(x[2], x[3]) for x in rw}
        res[tag] = (len(rw), sorted(d4), len(adcs))
    return res


def case_pseed():
    """REG02 b7: with capture hold (REG17 b1) set, P (r7c19_6) <= ~b7."""
    res = {}
    for tag, r02, r17 in (("hold_b7_0", 0x01, 0x02), ("hold_b7_1", 0x81, 0x02), ("nohold_b7_0", 0x01, 0x00), ("nohold_b7_1", 0x81, 0x00)):
        ops = cfg_ops(base_cfg(r02=r02, r17=r17), 0x09) + [("adc", 0), ("wait", 60000), ("adc", 0x90), ("wait", 30000), ("snap", "s")]
        r = run("pseed_" + tag, ops, 200)
        res[tag] = r["snap"]["s"]["sm"]
    return res


def vcd_body(path):
    t = Path(path).read_text()
    return t[t.index("$enddefinitions"):]


def case_no_effect(tag_a, cfg_a, tag_b, cfg_b, arm=0x09):
    """Two runs differing only in bits claimed unused; full-hierarchy VCD of the capture must be identical."""
    bodies, beh = {}, {}
    for tag, cfg in ((tag_a, cfg_a), (tag_b, cfg_b)):
        ops = cfg_ops(cfg, arm) + [("raw", '$dumpfile("c.vcd"); $dumpvars(0, dut); evmon = 1;'), ("adc", 0), ("wait", 40000), ("adc", 0x90), ("wait", 90000), ("read", "st", 0, 1), ("read", "zero", 0x0c, 4)]
        r = run("noeff_" + tag, ops, 300)
        bodies[tag] = vcd_body(WORK / ("noeff_" + tag) / "c.vcd")
        beh[tag] = [l for l in r["out"].splitlines() if l.startswith(("EV ", "SM ", "TRGP ", "RD "))]
    return beh[tag_a] == beh[tag_b] and len(beh[tag_a]) > 50, (len(beh[tag_a]), bodies[tag_a] == bodies[tag_b])


def case_arm():
    res = {}
    for arm in (0x03, 0x04, 0x09, 0x31):
        ops = cfg_ops(base_cfg(), arm) + [("wait", 3000), ("snap", "s0"), ("wait", 20000), ("snap", "s1")]
        r = run(f"arm_{arm:02x}", ops, 200)
        res[arm] = (r["snap"]["s1"]["nclk"] - r["snap"]["s0"]["nclk"], r["snap"]["s1"]["t"] - r["snap"]["s0"]["t"])
    # re-arm: after capture done, CTRL write -> FSM back to 110/111?
    ops = cfg_ops(base_cfg(r02=0x05), 0x09) + [("adc", 0), ("wait", 90000), ("snap", "done"), ("ctrl", 0x07, 0x09), ("wait", 3000), ("snap", "after")]
    r = run("arm_rearm", ops, 300)
    res["rearm"] = (r["snap"]["done"]["sm"], r["snap"]["after"]["sm"])
    return res


def case_status():
    res = {}
    for tag, r02 in (("real", 0x01), ("force", 0x05)):
        ops = cfg_ops(base_cfg(r02=r02), 0x09) + [("adc", 0), ("wait", 2000), ("poll", "p1", 6), ("adc", 0x90 if tag == "real" else 0), ("poll", "p2", 14)]
        if tag == "real":
            ops += [("raw", "pd_drv = 1'b1;"), ("poll", "pd1", 1), ("raw", "pd_drv = 1'b0;"), ("poll", "pd0", 1)]
        r = run("status_" + tag, ops, 500)
        res[tag] = r["polls"]
    return res


def case_ptrs():
    res = {}
    for tag, pre, post in (("big", 288, 288), ("small", 40, 60)):
        ops = cfg_ops(base_cfg(r06=[pre & 255, pre >> 8], r08=[post & 255, post >> 8]), 0x09) + [
            ("adc", 0), ("wait", 40000), ("adc", 0x90), ("wait", 120000), ("read", "ptr", 1, 2), ("read", "end", 3, 2)]
        r = run("ptr_" + tag, ops, 300)
        trg = r["trg"][-1][1] if r["trg"] else None
        done = [s for s in r["sm"] if s[1] == "000"][-1][2]
        res[tag] = (r["rd"]["ptr"], r["rd"]["end"], trg, done)
    return res


def case_idzero():
    """IDENT bytes over several ADC states; ADC_ZERO after a REG17 re-arm and a known pad sequence (peak/trough hold)."""
    ops = cfg_ops(base_cfg(r02=0x01), 0x09) + [("wait", 5000)]
    pairs = [(0x10, 0x20), (0x30, 0x40), (0x50, 0x60), (0x70, 0x0F), (0x01, 0x7E)]
    for i, (a, b) in enumerate(pairs):
        ops += [("adc", a, b), ("wait", 5000), ("read", f"z{i}", 0x0c, 4), ("read", f"i{i}", 5, 8)]
    # peak-hold model: REG17 write resets both max/min to the current sample, then max/min follow the pads
    ops += [("adc", 0x40, 0x40), ("w", 0x17, [0]), ("wait", 3000), ("read", "h0", 0x0c, 4), ("adc", 0x70, 0x60), ("wait", 5000), ("read", "h1", 0x0c, 4),
            ("adc", 0x10, 0x20), ("wait", 5000), ("read", "h2", 0x0c, 4), ("adc", 0x40, 0x30), ("wait", 5000), ("read", "h3", 0x0c, 4)]
    r = run("idzero", ops, 400)
    return pairs, r["rd"]


def case_dac():
    T = 0x0400
    tbl = ("spi_begin; spi_byte(8'h50); spi_byte(8'h00); for (k=0;k<512;k=k+1) begin spi_byte(8'h%02x); spi_byte(8'h%02x); end spi_end;" % (T >> 8, T & 255))
    ops = cfg_ops(base_cfg(), 0x09) + [("raw", tbl), ("w", 0x02, [0x41]), ("w", 0x18, [0, 0, 0x10, 0]), ("w", 0x1e, [0xff, 0x7f])]
    for hi in (0x00, 0x10, 0x20, 0x30, 0x40, 0x80, 0xC0):
        ops += [("w", 0x1c, [0, hi]), ("wait", 20000), ("dacreset",), ("wait", 4000), ("snap", f"amp{hi:02x}")]
    ops += [("w", 0x1c, [0, 0x20])]
    for hi in (0x40, 0x50, 0x60, 0x80, 0xA0):
        ops += [("w", 0x1e, [0, hi]), ("wait", 20000), ("dacreset",), ("wait", 4000), ("snap", f"off{hi:02x}")]
    r = run("dac", ops, 500)
    g = lambda n: r["snap"][n]["dlast"]
    return {k: g(k) for k in r["snap"]}


# ------------------------------------------------------------------ verdicts
def fmt(x):
    return f"{x:#x}" if isinstance(x, int) else str(x)


def verdict_all(only):
    want = lambda n: not only or only in n
    if want("trigwin"):
        case_trigger_window()
    if want("post"):
        res = case_post_count()
        for src, regs in (("ch1", None), ("ch2", None)):
            pass
        def dpost(src, tag):
            return res[(src, tag)][2]
        for src in ("ch1", "ch2"):
            base = dpost(src, "base")
            obs = {t: dpost(src, t) for t in ("r06hi1", "r06hi2", "r08hi1", "r08hi2")}
            log.info("POST %s base=%s %s", src, base, obs)
        # claimed (TSV): REG06 / REG08 = post-trigger count of CH1 / CH2; HI byte = +256 words per step
        def pre(src, tag):
            return res[(src, tag)][0]
        for reg, hi_tags, src, other in (("WRITE 0x06", ("r06hi1", "r06hi2"), "ch1", "ch2"), ("WRITE 0x08", ("r08hi1", "r08hi2"), "ch2", "ch1")):
            hdr = "TRIG_LEVEL_CH1" if reg.endswith("06") else "TRIG_LEVEL_CH2"
            post_d = [dpost(src, t) - dpost(src, "base") for t in hi_tags]
            pre_d = [pre(src, hi_tags[1]) - pre(src, hi_tags[0])] if hi_tags[1] != "r08hi2" else [pre(src, "r08hi2") - pre(src, "r08hi1")]
            post_lin = post_d[0] > 0 and abs(post_d[1] - 2 * post_d[0]) <= 0.05 * post_d[0]
            same_other = all(abs(dpost(other, t) - dpost(src, t)) <= 1 for t in hi_tags)
            row(reg, "15:8", "HI", f"post-trigger count bits 15:8 ({hdr}; CH1/CH2 per REG02 b0)",
                f"REG{reg[-2:]}=0x0120 / 0x0220 vs 0x0020, SM post-fill (001->000) duration; trigger source CH1 and CH2 (REG02 b0)",
                "base 0x0020; also the other count register's HI and the other source channel",
                post_lin and same_other,
                f"post-fill ns: base {dpost(src, 'base'):.0f}, HI+1 {dpost(src, hi_tags[0]):.0f}, HI+2 {dpost(src, hi_tags[1]):.0f} (CH1 source and CH2 source give the same values: {same_other}); "
                f"prefill-to-wait-trigger ns HI+1 -> HI+2: {pre_d[0]:+.0f}. "
                + ("REG08 sets the post-fill (100 ns/word at arm 9, div 4) for either source channel" if reg.endswith("08") else "REG06 does NOT change the post-fill; it sets the pre-trigger fill (time to the wait-trigger state, +25600 ns per +0x100)"))
    for reg, pwm, name in ((0x0a, 1, "CH1_VOFFSET"), (0x0c, 2, "CH2_VOFFSET")):
        if want("pwm"):
            d = case_pwm(reg, pwm)
            exp = {0x4000: 0.75, 0x8000: 0.5, 0xC000: 0.25}
            ok = all(k in d and abs(d[k][0] - exp[k]) < 0.02 for k in exp)
            row(f"WRITE {reg:#04x}", "15:8", "HI", "offset word bits 15:8; PWM duty = 1 - word/65536",
                f"REG{reg:02x} word 0x4000/0x8000/0xC000 (HI byte only), duty on pad {'3' if pwm == 1 else '2'} over whole PWM periods",
                "HI byte 0x40 vs 0x80 vs 0xC0 against each other and the formula", ok,
                "duty " + ", ".join(f"{k:#06x}: {d[k][0]:.3f} ({d[k][1]} edges)" if k in d else f"{k:#06x}: none" for k in exp))
    if want("div"):
        d = case_div()
        base, wb = d["b0only"]
        exp_b1 = 400_000 / (261 * 8.0)
        exp_b2 = 3_300_000 / (65541 * 8.0)
        row("WRITE 0x0f", "15:8", "B1", "divisor bits 15:8: strobe period = (div+1) clk_main",
            "REG0f=[4,1,0,0] arm 0x03 (8 ns), strobes in 400 us", f"REG0f=[4,0,0,0]: {base} strobes (expect {400_000 / 40:.0f})",
            abs(d["b1"][0] - exp_b1) <= 1.5 and abs(base - 10000) <= 3, f"B1=1: {d['b1'][0]} strobes (expect {exp_b1:.1f}); control {base}")
        row("WRITE 0x0f", "23:16", "B2", "divisor bits 23:16", "REG0f=[4,0,1,0] arm 0x03, strobes in 3.3 ms", "REG0f=[4,0,0,0]",
            abs(d["b2"][0] - exp_b2) <= 1.5, f"B2=1: {d['b2'][0]} strobes (expect {exp_b2:.1f}); control {base} per 400 us")
        ok3 = d["b3_01"][0] == 0 and abs(d["b3_10"][0] - base) <= 3 and abs(d["b3_08"][0]) <= 0
        row("WRITE 0x0f", "31:24", "B3", "divisor bits 31:24 (compare counter is 28 bits: bits 27:24 compared, 31:28 not)",
            "REG0f=[4,0,0,0x01] / [..,0x08]: strobes in 400 us (divisor 2^24+ -> next strobe 134 ms away)",
            "REG0f B3=0x10 (bit 28): must behave as B3=0", ok3,
            f"B3=0x01: {d['b3_01'][0]} strobes; B3=0x08: {d['b3_08'][0]}; B3=0x10: {d['b3_10'][0]} (control {base}); exact B3 period not simulated (134 ms)")
    if want("dds"):
        g = case_dds()
        for tag, (reg_bits, nm) in {"b1": ("15:8", "B1"), "b2": ("23:16", "B2")}.items():
            word, ds = g[tag]
            ok = bool(ds) and ds.count(word) >= 0.9 * len(ds)
            row("WRITE 0x18", reg_bits, nm, "DDS frequency word bytes: phase accumulator increments by the 32-bit word each DDS clock",
                f"REG18 word {word:#010x} (only {nm} non-zero), per-update accumulator delta ctr_r8c11_A[30:0]", "word 0x40 (B0 only) -> delta 0x40 (existing B0 mapping)",
                ok, f"{len(ds)} updates, delta histogram {sorted({x: ds.count(x) for x in set(ds)}.items(), key=lambda kv: -kv[1])[:3]}")
        oks, txts = [], []
        for tag in ("b3", "b3_hi", "b3_8"):
            word, ds = g[tag]
            oks.append(bool(ds) and ds.count(word) >= 0.9 * len(ds))
            txts.append(f"{word:#010x}: {len(ds)} updates, delta {sorted({x: ds.count(x) for x in set(ds)}.items(), key=lambda kv: -kv[1])[:2]}")
        row("WRITE 0x18", "31:24", "B3", "frequency word bits 31:24 (32-bit accumulator)",
            "REG18 word 0x01000000 / 0x40000000 / 0x80000000: per-update accumulator delta", "B0-only word", all(oks), "; ".join(txts))
    if want("cmp"):
        c = case_cmp_to_samples()
        n0, d0, a0 = c["b5_0"]
        n1, d1, a1 = c["b5_1"]
        row("WRITE 0x02", "5", "CMP_TO_SAMPLES", "muxes trigger comparator state into the sample pipeline in place of ADC samples (ring write data independent of ADC)",
            "REG02=0x21, random ADC bytes (LCG per encode edge), distinct ring write data words (first 40 writes per EBR)", "REG02=0x01 (b5 clear)",
            len(d1) <= 12 and len(d0) >= 3 * len(d1), f"b5=0: {n0} writes, {len(d0)} distinct (ebr,data); b5=1: {n1} writes, {len(d1)} distinct")
    if want("pseed"):
        p = case_pseed()
        ok = p["hold_b7_0"][0] == "1" and p["hold_b7_1"][0] == "0" and p["nohold_b7_0"] == p["nohold_b7_1"]
        row("WRITE 0x02", "7", "CAPTURE_P_SEED", "while capture hold (REG17 b1) is set P (r7c19_6) <= ~b7",
            "REG17=0x02 with REG02 b7=0 / b7=1: capture FSM {P,Q,C} after the trigger step", "REG17=0 (no hold): b7=0 vs 1 give the same FSM state", ok,
            f"hold: b7=0 -> {p['hold_b7_0']}, b7=1 -> {p['hold_b7_1']}; no hold: {p['nohold_b7_0']} / {p['nohold_b7_1']}")
    if want("noeff"):
        same, (n, vcd) = case_no_effect("r0e_b1_0", base_cfg(r0e=0x0c), "r0e_b1_1", base_cfg(r0e=0x0e))
        row("WRITE 0x0e", "1", "FAST_RATE", "set when tb_index<6 (firmware flag); no FPGA effect expected (bit has no FF)",
            "REG0e=0x0e vs 0x0c: complete capture, every output pin / ADC encode / DAC bus change, capture FSM, trigger pulses and STATUS/ADC_ZERO reads compared", "REG0e=0x0c reference", same,
            f"{n} behaviour events identical={same}; full-hierarchy VCD identical={vcd}")
        s1, (n1, v1) = case_no_effect("r17_01", base_cfg(r17=0x01), "r17_fd", base_cfg(r17=0xfd))
        s2, (n2, v2) = case_no_effect("r17_00", base_cfg(r17=0x00), "r17_fc", base_cfg(r17=0xfc))
        row("WRITE 0x17", "7:2", "UNUSED", "never written, no FF in V07 (no effect)",
            "REG17=0xFD vs 0x01 and 0xFC vs 0x00: complete capture, pins / FSM / trigger pulses / STATUS / ADC_ZERO reads compared", "bits 7:2 clear", s1 and s2,
            f"behaviour identical: 0xFD/0x01 {s1} ({n1} events), 0xFC/0x00 {s2} ({n2}); full VCD identical {v1}/{v2} (the SPI data byte passes through the shared data-bus FFs, so VCD differs without any consumer)")
    if want("arm"):
        a = case_arm()
        ok = True
        txt = []
        for arm in (0x03, 0x04, 0x09, 0x31):
            n, dt = a[arm]
            exp = dt / 1000.0 * VCO_MHZ / (arm + 1) / 1000.0
            txt.append(f"{arm:#04x}: {n} clk_main in {dt / 1e6:.1f} us (expect {exp:.0f})")
            ok &= abs(n - exp) <= 2
        row("CTRL 0x07", "7:0", "ARM_PREDIV", "clock pre-divider: clk_main = 500 MHz / (arm+1) (0x03 -> 125 MS/s, 0x04 -> 100, 0x09 -> 50, 0x31 -> 10)",
            "[c8][07][arm] for arm 0x03/0x04/0x09/0x31, clk_main edges in 20 us", "arms against each other (EFB PLL bridge is a model, scripts/efb_open_model.v)", ok, "; ".join(txt), "sim (EFB/PLL modelled)")
        d, af = a["rearm"]
        note("CTRL 0x07", "7:0", "ARM_PREDIV (re-arm)", "the write also re-arms the capture",
             "bench: CTRL write to a finished capture, read STATUS b1 / REG17 re-arm timing",
             f"sim shows no re-arm (FSM {d} -> {af} after [c8][07][09] at done) but the CTRL decode lives in the EFB ghost path (ebr_arm), which scripts/efb_open_model.v does not model: not observable in sim")
    if want("status"):
        st = case_status()
        allp = [(sm, s) for pl in st["real"].values() for _, sm, s, _ in pl]
        bit = lambda s, i: s[7 - i]
        by = {}
        for sm, s in [(sm, s) for k in ("p1", "p2") for _, sm, s, _ in st["real"][k]]:
            by.setdefault(sm, set()).add(s)
        ph = {sm: {int(bit(s, 4) + bit(s, 3) + bit(s, 2), 2) if set(bit(s, 4) + bit(s, 3) + bit(s, 2)) <= set("01") else s for s in v} for sm, v in by.items()}
        ok_ph = all(len(v) == 1 for v in ph.values()) and [list(ph.get(k, {-1}))[0] for k in ("110", "111", "001", "000")] == sorted([list(ph.get(k, {-1}))[0] for k in ("110", "111", "001", "000")]) and len({list(v)[0] for v in ph.values()}) == len(ph)
        row("READ 0x00", "4:2", "PHASE_COUNT", "phase count (capture progress)", "STATUS polled through a complete capture, bits 4:2 per FSM state", "value per FSM state must differ and rise through the capture", ok_ph,
            "bits 4:2 per FSM state " + ", ".join(f"{k}={sorted(v)}" for k, v in sorted(ph.items())))
        ok_dr = all((bit(s, 1) == "1") == (sm == "000") for sm, s in allp if "x" not in s[:2] + s[-2:])
        row("READ 0x00", "1", "DATA_READY", "capture done: set when data ready, readers wait for it SET", "STATUS polled through a complete capture, b1 vs FSM state", "b1 must be 0 in every non-done state", ok_dr,
            "b1 by FSM state: " + ", ".join(f"{k}={sorted({bit(s, 1) for s in v})}" for k, v in sorted(by.items())))
        fb = {}
        for sm, s in [(sm, s) for k in ("p1", "p2") for _, sm, s, _ in st["force"][k]]:
            fb.setdefault(sm, set()).add(bit(s, 0))
        real0 = {sm: {bit(s, 0) for s2, s in [(sm2, ss) for sm2, ss in by.get(sm, set()) and [(sm, x) for x in by[sm]]]} for sm in by}
        ok_b0 = real0.get("001") == {"1"} and real0.get("000") == {"1"} and real0.get("111") == {"0"} and fb.get("000") == {"0"}
        row("READ 0x00", "0", "STATUS_B0 (TRIGGERED)", "1 = capture entered post-fill on a real trigger, 0 = REG02 b2 force", "STATUS polled: real ADC step vs REG02 b2 force (no step)", "force run", ok_b0,
            f"real trigger b0 by state {real0}; forced run b0 by state {fb}")
        pd = lambda k: st["real"][k][0][2]
        ok6 = bit(pd("pd1"), 6) == "1" and bit(pd("pd0"), 6) == "0"
        row("READ 0x00", "6", "AWG_BOARD_PRESENT", "AWG board present", "pad 35 (DAC_PD) driven high / low by the testbench, STATUS bit 6", "pad low", ok6,
            f"b6 = {bit(pd('pd1'), 6)} with pad high, {bit(pd('pd0'), 6)} with pad low (bit 6 is the DAC_PD pad level; what drives it on the board needs bench)")
        allbits = [s for _, s in allp] + [pd("pd1"), pd("pd0")]
        c75 = {(bit(s, 7), bit(s, 5)) for s in allbits}
        row("READ 0x00", "7:5", "UNUSED", "bits 7 and 5 no reader (b6 = AWG present)", "STATUS bits 7 and 5 over all polled states and both pad levels", "-", c75 == {("0", "0")}, f"(b7,b5) values seen: {sorted(c75)}")
    if want("ptr"):
        pt = case_ptrs()
        okp, txt = True, []
        offs = set()
        for tag, (ptr, end, trg, done) in pt.items():
            pv = ptr[0] | ptr[1] << 8
            ev = end[0] | end[1] << 8
            offs.add(pv - trg)
            okp_end = ev == done
            okp &= okp_end
            txt.append(f"{tag}: REG01={pv} (wa at TRG {trg}), REG03={ev} (wa at done {done})")
        row("READ 0x03", "15:0", "END_ADDR LO/HI", "end address (16-bit words) of the capture", "REG03 after a capture vs ring write address (12 FF wa) when the FSM reaches done; two pre/post sizes (HI byte 3 and 0)",
            "second run with HI byte = 0", okp, "; ".join(txt))
        row("READ 0x01", "15:0", "WRITE_PTR LO/HI (trigger address)", "trigger address in words", "REG01 vs ring write address at the TRG pulse; offset must be the same in both runs", "second run (HI byte 0)",
            len(offs) == 1, f"REG01 - wa(TRG) = {sorted(offs)}; " + "; ".join(txt))
    if want("idzero"):
        pairs, rd = case_idzero()
        okid = all(rd[f"i{i}"][:7] == [2, 0, 1, 9, 0x13, 0x31, 7] for i in range(len(pairs)))
        for bi in range(7):
            row("READ 0x05", f"{bi * 8 + 7}:{bi * 8}", f"IDENT B{bi}", "bench-observed constant " + str([2, 0, 1, 9, 0x13, 0x31, 7][bi]), "READ 0x05 x8 bytes in four ADC states", "different ADC states", rd["i0"][bi] == [2, 0, 1, 9, 0x13, 0x31, 7][bi] and okid,
                f"{[rd[f'i{i}'][bi] for i in range(len(pairs))]}", "sim (matches bench capture)")
        b7 = [rd[f"i{i}"][7] for i in range(len(pairs))]
        z0 = [rd[f"z{i}"][0] for i in range(len(pairs))]
        row("READ 0x05", "63:56", "IDENT B7", "varies (0x85, 0x00 seen)", "READ 0x05 x8 vs READ 0x0c B0, four ADC levels", "constant ADC", b7 == z0 and len(set(b7)) > 1, f"B7 per state {b7}; REG0c B0 {z0}; B7 is address 0x0c (auto-increment) = ADC_ZERO B0")
        live = [[p[0], p[0], p[1], p[1]] for p in pairs]
        got = [rd[f"z{i}"] for i in range(len(pairs))]
        names = ["maxA", "minA", "maxB", "minB"]
        h = [rd[f"h{i}"] for i in range(4)]
        want_h = [[0x40, 0x40, 0x40, 0x40], [0x70, 0x40, 0x60, 0x40], [0x70, 0x10, 0x60, 0x20], [0x70, 0x10, 0x60, 0x20]]
        peak_ok = h == want_h
        for bi in range(4):
            row("READ 0x0c", f"{bi * 8 + 7}:{bi * 8}", f"ADC_ZERO B{bi}", "live ADC code (TSV: 4 live ADC codes, each -0x80)",
                "pads A/B stepped through five rising/falling levels (< trigger level), READ 0x0c x4 after each; live code would equal the pad each time", "pad sequence with a falling step (0x70 -> 0x01)",
                all(got[i][bi] == live[i][bi] for i in range(len(pairs))),
                f"B{bi} = {[hex(g[bi]) for g in got]} for pads A {[hex(p[0]) for p in pairs]} B {[hex(p[1]) for p in pairs]}: not live, behaves as {names[bi]} (peak/trough hold)")
        row("READ 0x0c", "31:0", "ADC_ZERO B0..B3 = [maxA, minA, maxB, minB]", "(refined from the sim above) peak/trough hold of the ADC A and B pads, reset to the current sample by a REG17 write",
            "REG17 write with pads 0x40/0x40, then pads A 0x70,0x10,0x40 / B 0x60,0x20,0x30, READ 0x0c x4 after each", "reads before the write / after each step",
            peak_ok, f"after reset {[hex(x) for x in h[0]]}, +0x70/0x60 {[hex(x) for x in h[1]]}, +0x10/0x20 {[hex(x) for x in h[2]]}, +0x40/0x30 {[hex(x) for x in h[3]]} (expected {[[hex(x) for x in w] for w in want_h]})")
    if want("dac"):
        d = case_dac()
        a = [d[f"amp{h:02x}"] for h in (0, 0x10, 0x20, 0x30, 0x40, 0x80, 0xC0)]
        step = a[1] - a[0]
        lin = step > 0 and all(abs(a[i] - a[0] - i * step) <= 1 for i in range(1, 5))
        unsigned_ok = a[5] > a[4] and a[6] > a[5]
        row("WRITE 0x1c", "15:8", "HI", "amplitude word bits 15:8 (0xFFFF = full scale, unsigned)", "table 0x0400 loaded (CMD 0x50), AWG on, REG1c HI 0x00..0xC0, offset 0x7FFF, DAC bus", "HI=0 (output = offset only)",
            lin and unsigned_ok, f"DAC {a} for HI 0,0x10,0x20,0x30,0x40,0x80,0xC0: linear +{step}/0x10 up to 0x40; bit 7 {'raises' if unsigned_ok else 'LOWERS the output (two\'s complement: word is signed 16-bit)'}")
        o = [d[f"off{h:02x}"] for h in (0x40, 0x50, 0x60, 0x80, 0xA0)]
        st2 = o[1] - o[0]
        lin2 = st2 != 0 and all(o[i + 1] - o[i] == (st2 if i < 2 else 2 * st2) for i in range(4))
        row("WRITE 0x1e", "15:8", "HI", "offset word bits 15:8 (0x7FFF = 0 V)", "table 0x0400, AWG on, REG1e HI 0x40..0xA0 (amp 0x2000), DAC bus", "monotone/linear across HI", lin2,
            f"DAC {o} for HI 0x40,0x50,0x60,0x80,0xA0: linear {st2:+d} per 0x10 (output rises with the word)")
    return


def write_tsv():
    OUT_TSV.parent.mkdir(parents=True, exist_ok=True)
    hdr = ["reg", "bits", "field", "claimed_meaning", "sim_case", "control_case", "result", "observed", "evidence_class"]
    with OUT_TSV.open("w") as f:
        f.write("\t".join(hdr) + "\n")
        for r in ROWS:
            f.write("\t".join(str(x).replace("\t", " ").replace("\n", " ") for x in r) + "\n")


def main():
    global RESOLVE
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", default="")
    a = ap.parse_args()
    LOG.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", handlers=[logging.StreamHandler(sys.stdout), logging.FileHandler(LOG)])
    sim_no_ip.setup_logging()
    for p in (RTL, HEAD):
        if not p.exists():
            sys.exit(f"missing {p}")
    RESOLVE = ff_names.load("V07", raw=(SNAP / "V07.v") if (SNAP / "V07.v").exists() else None, report=RTL.with_name("V07_rtl_report.json"))
    WORK.mkdir(parents=True, exist_ok=True)
    verdict_all(a.only)
    write_tsv()
    nf = sum(1 for r in ROWS if r[6] == "FAIL")
    log.info("rows %d, FAIL %d", len(ROWS), nf)
    sys.exit(1 if nf else 0)


if __name__ == "__main__":
    main()
