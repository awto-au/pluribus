#!/usr/bin/env python3.15t
"""Per-bit SPI register effect check against the lifted netlist (#209).

    python3.15t scripts/spi_reg_check.py --board boards/aw2-2d82auto --label V07 \
        --config tmp/v7/FPGA_V07.bin.config

  - Needs the lifted DB: PLURIBUS_SQLITE_PATH=tmp/board_loop/<label>/pluribus.db
  - Expectations: `expect` JSON-list column + bit_fields[].expect of board.toml [files] spi_registers.
  - Drive: SPI frames on the pads (CS/SCK/MOSI) -> the EFB instance the LIFT emits; the EFB is a
    behavioural model (scripts/efb_open_model.v): every result is a "model check".
  - Kinds: 595_shift, pwm_duty, reset_when, level, ff_level.  Unknown kind -> X with reason.
Out: tmp/spi_reg_check/<label>/report.{md,json}; log tmp/logs/spi_reg_check.log.
"""
import argparse
import csv
import json
import logging
import re
import sys
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))
LOG_DIR = REPO / "tmp" / "logs"
LEAD_FRAME = {"WRITE": 0xA8, "CTRL": 0xC8}
KINDS = ("595_shift", "pwm_duty", "reset_when", "level", "ff_level")
# Window lengths (ns): 595 = 8 clocks at the slowest plausible rate; others = a few settle times.
WIN_SHIFT_NS, WIN_PWM_NS, WIN_LEVEL_NS = 40_000, 80_000, 20_000
PWM_TOL = 0.05
# Last SCK fall -> CS high. Fabric re-starts the 595 shift ~280 ns after CS rises (#214), so CS_H inside the
# 8x64 ns shift glitches DS. 1 us = firmware GPIO CS_H after SPI-busy clear (assumed, no bench value).
CS_HOLD_NS = 1000
SETTLE_NS = 5000   # after the write frames (~3 us each x regs), before measuring
EFB_IN_PORTS = (["SPISCSN", "SPISCKI", "SPIMOSII", "WBCLKI", "WBCYCI", "WBSTBI", "WBWEI"]
                + [f"WBADRI{i}" for i in range(8)] + [f"WBDATI{i}" for i in range(8)])
LIFT_REF = "#100"


def setup_logging():
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log = logging.getLogger("spi_reg_check")
    if not log.handlers:
        log.setLevel(logging.INFO)
        fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
        for h in (logging.StreamHandler(sys.stdout),
                  logging.FileHandler(LOG_DIR / "spi_reg_check.log")):
            h.setFormatter(fmt)
            log.addHandler(h)
    return log


# ---------------------------------------------------------------- expectations

def _bits(spec):
    """'7:5' / 7 / '7' / None -> list of bit numbers (None -> whole register)."""
    if spec is None:
        return None
    if ":" in str(spec):
        hi, lo = (int(x) for x in str(spec).split(":"))
        return list(range(lo, hi + 1))
    return [int(spec)]


def _expects(v):
    """expect value (JSON str / list / dict) -> list of dicts."""
    if isinstance(v, str):
        v = json.loads(v) if v.strip() else []
    return [v] if isinstance(v, dict) else list(v or [])


def load_expectations(tsv_path):
    """Items {bank, base, width, name, bits, expect, source}.

    Board TSV: row-level `expect` column (whole register) + bit_fields[].expect; each is a JSON
    list of dicts.  Fallback (spi_expect.tsv: bank address name bit width expect) only if none.
    """
    def parse(path, fallback):
        items = []
        with open(path) as fh:
            lines = [ln for ln in fh if not ln.startswith("#")]
        for r in csv.DictReader(lines, delimiter="\t"):
            try:
                base = int(r["address"], 0)
            except (ValueError, TypeError, KeyError):
                continue
            m = re.match(r"\d+", r.get("width") or "")
            width = int(m.group()) if m else 1
            common = {"bank": r["bank"], "base": base, "width": width, "name": r["name"]}
            src = "fallback spi_expect.tsv" if fallback else None
            for e in _expects(r.get("expect")):
                bit = (r.get("bit") or "").strip()
                items.append({**common, "bits": _bits(bit) if bit else None, "expect": e,
                              "source": src or "board TSV expect column"})
            try:
                fields = json.loads(r.get("bit_fields") or "[]")
            except json.JSONDecodeError:
                fields = []
            for f in fields:
                for e in _expects(f.get("expect")):
                    items.append({**common, "bits": _bits(f.get("bit", f.get("bits"))), "expect": e,
                                  "source": "board TSV bit_fields.expect"})
        return items
    return parse(tsv_path, False)


def load_pins(pins_tsv):
    """{pin number: port label} from the board pins TSV."""
    out = {}
    with open(pins_tsv) as fh:
        for ln in fh:
            p = ln.rstrip("\n").split("\t")
            if not ln.startswith("#") and len(p) > 5 and p[0].isdigit():
                out[int(p[0])] = p[5]
    return out


# ---------------------------------------------------------------- phases
# Two phases write every register under test with byte pattern P (all lanes) and watch for the
# window; the patterns are bit-complementary so every bit is seen at 0 and at 1.

PATTERNS = (0xB2, 0x4D)
_SAFE = re.compile(r"^[\d.\s+\-*/()]*$")


def duty_formula(expr, value):
    """Evaluate a duty_high formula in `value` (digits/operators only)."""
    e = re.sub(r"\bvalue\b", str(value), expr.replace("^", "**"))
    if not _SAFE.match(e.replace("**", "*")):
        raise ValueError(f"unsafe duty formula {expr!r}")
    return float(eval(e, {"__builtins__": {}}))  # noqa: S307 -- charset-checked above


def phase_window_ns(items):
    """Window per phase: longest PWM period x 3.2, else the shift/level default."""
    w = max([WIN_LEVEL_NS, WIN_SHIFT_NS])
    for it in items:
        e = it["expect"]
        if e.get("kind") == "pwm_duty":
            w = max(w, int(3.2 * e.get("period_clks", 65536) * 4))  # CLKOP 250 MHz = 4 ns
    return w


def phases(items):
    """[(sid, pattern, frames [(label, bytes)])]: one write per distinct register."""
    regs = sorted({(it["bank"], it["base"], it["width"]) for it in items if it["expect"].get("kind") in KINDS})
    out = []
    for pat in PATTERNS:
        frames = [(f"{b} 0x{a:02x}={pat:02x}x{w}", [LEAD_FRAME.get(b, 0xA8), a] + [pat] * w)
                  for b, a, w in regs]
        out.append((f"pat_{pat:02x}", pat, frames))
    return out


# ---------------------------------------------------------------- evaluators (pure)
# events: [(t_ns, '0'|'1'|'x'|'z')] for one pad, in time order, covering the run.

def value_at(events, t):
    v = "x"
    for te, ve in events:
        if te > t:
            break
        v = ve
    return v


def edges(events, t0, t1, kind):
    """Times in [t0, t1] of 'rise' (0->1) or 'fall' (1->0) edges."""
    out, prev = [], value_at(events, t0 - 1e-6)
    for te, ve in events:
        if te < t0 or te > t1:
            continue
        if kind == "rise" and prev == "0" and ve == "1" or kind == "fall" and prev == "1" and ve == "0":
            out.append(te)
        prev = ve
    return out


def eval_595(ds, clk, latch, t0, t1, value, order="msb"):
    """(status, detail, got_bits[0..7 | None]) from DS/CLK/LATCH events in the window."""
    crises = edges(clk, t0, t1, "rise")
    lrise = edges(latch, t0, t1, "rise")
    if not crises:
        return "FAIL", "clk_pad never rose in window", None
    if not lrise:
        return "FAIL", f"{len(crises)} clk rises, latch_pad never rose", None
    pre = [t for t in crises if t < lrise[-1]][-8:]
    if len(pre) < 8:
        return "FAIL", f"only {len(pre)} clk rises before latch (need 8)", None
    sampled = [value_at(ds, t - 1e-3) for t in pre]
    if any(s not in "01" for s in sampled):
        return "FAIL", f"DS sampled {''.join(sampled)} (X/Z)", None
    first_msb = [int(s) for s in sampled]
    want = [(value >> (7 - i)) & 1 for i in range(8)]
    if order != "msb":
        want = want[::-1]
    # got[bit] = value of data bit `bit` as it appeared on the wire
    got = {}
    for i, b in enumerate(first_msb):
        got[7 - i if order == "msb" else i] = b
    ok = first_msb == want
    return ("PASS" if ok else "FAIL",
            f"DS {''.join(map(str, first_msb))} want {''.join(map(str, want))}, "
            f"latch {len(lrise)}x after {len(pre)} clks", got)


def eval_duty(pad, t0, t1, want):
    """(status, detail, measured) duty over the LAST full period in the window (earlier ones may predate the write)."""
    rises = edges(pad, t0, t1, "rise")
    if len(rises) >= 2:
        a, b = rises[-2], rises[-1]
        hi, last, state = 0.0, a, "1"
        for te, ve in pad:
            if te <= a or te > b:
                continue
            if state == "1":
                hi += te - last
            last, state = te, ve
        d = hi / (b - a)
    else:
        v = value_at(pad, t1)
        if v not in "01":
            return "FAIL", f"pad {v} (no PWM edges)", None
        d = float(v)
    ok = abs(d - want) <= PWM_TOL
    return "PASS" if ok else "FAIL", f"duty {d:.3f} want {want:.3f} (+-{PWM_TOL}), {len(rises)} periods", d


def eval_reset_when(pad, held_win, free_win):
    """held_win/free_win = (t0, t1) of the bit==value / bit!=value windows."""
    def n(w):
        return len(edges(pad, w[0], w[1], "rise")) + len(edges(pad, w[0], w[1], "fall"))
    hv = value_at(pad, held_win[1])
    if hv not in "01":
        return "FAIL", f"pad {hv} while bit=value"
    if n(held_win):
        return "FAIL", f"pad toggled {n(held_win)}x while bit=value (should be held)"
    if not n(free_win):
        return "FAIL", "pad never toggled while bit!=value (cannot tell held from dead)"
    return "PASS", f"held at {hv} when bit=value; {n(free_win)} edges when released"


def eval_level(pad, win, bitval):
    v = value_at(pad, win[1])
    return ("PASS" if v == str(bitval) else "FAIL"), f"bit={bitval} pad={v}"


def eval_read(byte, bit, src_val):
    if src_val not in "01":
        return "FAIL", f"src={src_val}"
    got = (byte >> bit) & 1
    return ("PASS" if str(got) == src_val else "FAIL"), f"read bit{bit}={got} src={src_val}"


# ---------------------------------------------------------------- lift preflight

def efb_port_faults(rtl_gen, undriven):
    """[(port, reason)] for EFB input ports unconnected or tied to an undriven net in the lift."""
    m = re.search(r"\bEFB #\(.*?\)\s*efb_inst \((.*?)\n    \);", rtl_gen, re.S)
    if not m:
        return [("EFB instance", "no EFB instance in lifted netlist")]
    conn = dict(re.findall(r"\.(\w+)\(([^)]*)\)", m.group(1)))
    und = set(undriven)
    out = []
    for p in EFB_IN_PORTS:
        net = conn.get(p, "").strip()
        if not net:
            out.append((p, "port not connected in lifted instance"))
        elif net in und:
            out.append((p, f"connected to undriven net {net}"))
    driven = set(re.findall(r"\bassign\s+(\w+)\s*=", rtl_gen)) | {v.strip() for v in conn.values()}
    for g in sorted(set(re.findall(r"^    wire (spec_spi_efb_\w+);", rtl_gen, re.M)) - driven):
        out.append((g, "EFB-output ghost net with no driver (no EFB output port wired to it)"))
    return out


# ---------------------------------------------------------------- lift preflight

def efb_port_faults(rtl_gen, undriven):
    """[(port, reason)] for EFB input ports unconnected or tied to an undriven net in the lift."""
    m = re.search(r"\bEFB #\(.*?\)\s*efb_inst \((.*?)\n    \);", rtl_gen, re.S)
    if not m:
        return [("EFB instance", "no EFB instance in lifted netlist")]
    conn = dict(re.findall(r"\.(\w+)\(([^)]*)\)", m.group(1)))
    und = set(undriven)
    out = []
    for p in EFB_IN_PORTS:
        net = conn.get(p, "").strip()
        if not net:
            out.append((p, "port not connected in lifted instance"))
        elif net in und:
            out.append((p, f"connected to undriven net {net}"))
    driven = set(re.findall(r"\bassign\s+(\w+)\s*=", rtl_gen)) | {v.strip() for v in conn.values()}
    for g in sorted(set(re.findall(r"^    wire (spec_spi_efb_\w+);", rtl_gen, re.M)) - driven):
        out.append((g, "EFB-output ghost net with no driver (no EFB output port wired to it)"))
    return out


# ---------------------------------------------------------------- run

def build_stim(phs, win_ns, ffs, pwm_clk=None, pwm_clks=0):
    """pwm_clk: lifted net of the PWM clock; the window is then 3.2 PWM periods at the SIMULATED clock period."""
    lines = ["        begin : spistim", "        realtime clk_t0, win_dyn;"]
    if not pwm_clk:
        lines.append(f"        win_dyn = {win_ns};")
    if pwm_clk:
        lines.append(f"        @(posedge dut.{pwm_clk}); clk_t0 = $realtime; @(posedge dut.{pwm_clk});")
        lines.append(f"        win_dyn = 3.2 * {pwm_clks} * ($realtime - clk_t0); if (win_dyn < {win_ns}) win_dyn = {win_ns};")
    for sid, _pat, frames in phs:
        lines.append(f'        $display("MK {sid} S %0.3f", $realtime);')
        for lab, byts in frames:
            lines.append("        spi_begin; " + " ".join(f"spi_byte(8'h{b:02x});" for b in byts)
                         + f" spi_end;   // {lab}")
        lines.append("        #(win_dyn);")
        lines.append(f'        $display("MK {sid} E %0.3f", $realtime);')
        lines += [f'        $display("SV {sid} {f} %b", dut.{f});' for f in sorted(ffs)]
    lines.append('        $display("EFBP ' + " ".join(f"{p}=%b" for p in EFB_IN_PORTS) + '", '
                 + ", ".join(f"dut.efb_inst.{p}" for p in EFB_IN_PORTS) + ");")
    lines.append("        end")
    return lines


def resolve_ff(name, rtl):
    """TSV FF name -> declared reg in the lift (name, or spec_<name> for unconfirmed-name FFs)."""
    for c in (name, f"spec_{name}"):
        if re.search(rf"^    reg {re.escape(c)}\b", rtl, re.M):
            return c
    return None


def pad_monitors(pads):
    return "".join(f'    always @({p}) $display("EV %0.3f {p} %b", $realtime, {p});\n' for p in pads)


def parse_out(out):
    ev, mk, sv = {}, {}, {}
    for m in re.finditer(r"^EV (\S+) (\S+) (\S)$", out, re.M):
        ev.setdefault(m.group(2), []).append((float(m.group(1)), m.group(3)))
    for m in re.finditer(r"^MK (\S+) ([SE]) (\S+)$", out, re.M):
        mk.setdefault(m.group(1), {})[m.group(2)] = float(m.group(3))
    for m in re.finditer(r"^SV (\S+) (\S+) (\S)$", out, re.M):
        sv[(m.group(1), m.group(2))] = m.group(3)
    return ev, mk, sv


def evaluate(items, pats, ev, mk, sv, pins, tb_nets, rtl):
    """Per-bit result dicts.  `pats` = [(sid, pattern)]."""
    res = []
    win = {sid: (mk[sid]["S"] + SETTLE_NS, mk[sid]["E"]) for sid, _ in pats if sid in mk}

    def add(it, bit, status, detail):
        res.append({"reg": f"0x{it['base']:02x}", "name": it["name"], "bit": bit,
                    "kind": it["expect"].get("kind"), "status": status, "detail": detail,
                    "source": it["source"]})

    def padnet(n):
        return pins.get(n) if pins.get(n) in tb_nets else None

    for it in items:
        e = it["expect"]
        kind = e.get("kind")
        bits = it["bits"] if it["bits"] is not None else list(range(8))
        if kind not in KINDS:
            add(it, "-", "X", f"kind {kind!r} not implemented: "
                + ("derived function, no exact per-bit effect to assert" if kind == "reset_derived"
                   else "needs spectral/DDS measurement, not a pad level"))
            continue
        if len(win) < len(pats):
            for b in bits:
                add(it, b, "FAIL", "phase window missing from sim output")
            continue
        fr = (" " + e["fault_ref"]) if e.get("fault_ref") else ""
        pad = padnet(e.get("pad"))
        if kind != "ff_level" and pad is None:
            add(it, "-", "X", f"pad {e.get('pad')} not resolvable to a testbench net via pins TSV")
            continue
        if kind == "ff_level":
            for b in bits:
                ff = resolve_ff((e.get("ffs") or {}).get(str(b), ""), rtl)
                if not ff:
                    n = (e.get("ffs") or {}).get(str(b))
                    add(it, b, "X", f"FF {n!r} not in lifted netlist" if n else "no FF listed for this bit")
                    continue
                bad = [f"{pat:02x}: ff={sv.get((sid, ff), '?')} bit={(pat >> b) & 1}"
                       for sid, pat in pats if sv.get((sid, ff)) != str((pat >> b) & 1)]
                add(it, b, "FAIL" if bad else "PASS", "; ".join(bad) or f"{ff} follows bit ({e.get('ce')} CE not checked)")
        elif kind == "level":
            for b in bits:
                bad = []
                for sid, pat in pats:
                    s, d = eval_level(ev.get(pad, []), win[sid], (pat >> b) & 1)
                    if s != "PASS":
                        bad.append(f"{pat:02x}: {d}")
                add(it, b, "FAIL" if bad else "PASS", "; ".join(bad) or "pad follows bit")
        elif kind == "reset_when":
            v = int(e.get("value", 1))
            b = bits[0]
            held = next((w for sid, pat in pats if (pat >> b) & 1 == v for w in [win[sid]]), None)
            free = next((w for sid, pat in pats if (pat >> b) & 1 != v for w in [win[sid]]), None)
            s, d = eval_reset_when(ev.get(pad, []), held, free)
            add(it, b, s, d + ("" if s == "PASS" else fr))
        elif kind == "pwm_duty":
            bad, det = [], []
            for sid, pat in pats:
                value = int.from_bytes(bytes([pat]) * it["width"], "little")
                want = duty_formula(e.get("duty_high", "value/65536"), value)
                s, d, _m = eval_duty(ev.get(pad, []), *win[sid], want)
                det.append(f"{value:04x}: {d}")
                if s != "PASS":
                    bad.append(s)
            add(it, f"{8 * it['width'] - 1}:0", "FAIL" if bad else "PASS", "; ".join(det) + (fr if bad else ""))
        elif kind == "595_shift":
            gots, det = [], []
            for sid, pat in pats:
                # shift happens right after the write frame: window starts at the phase start, not after settle
                s, d, got = eval_595(ev.get(pad, []), ev.get(padnet(e.get("clk_pad")), []),
                                     ev.get(padnet(e.get("latch_pad")), []), mk[sid]["S"], win[sid][1], pat,
                                     e.get("order", "msb"))
                gots.append((pat, got))
                det.append(f"{pat:02x}: {d}")
            for b in bits:
                ok = all(g is not None and g.get(b) == (pat >> b) & 1 for pat, g in gots)
                add(it, b, "PASS" if ok else "FAIL", "; ".join(det) + ("" if ok else fr))
    return res


def to_markdown(label, results, faults, headline):
    L = [f"# SPI register bit check -- {label}", "",
         "- Drive: SPI frames on the CS/SCK/MOSI pads into the lifted EFB instance; the EFB is a "
         "behavioural model (modelled, not recovered): every row is a **model check**.",
         f"- {headline}", ""]
    if faults:
        L += ["## Lift faults (EFB front end)", "", "| port | fault | ref |", "|---|---|---|"]
        L += [f"| {p} | {r} | {LIFT_REF} |" for p, r in faults] + [""]
    L += ["## Per-bit results", "", "| reg | name | bit | kind | status | detail |",
          "|---|---|---|---|---|---|"]
    for r in results:
        L.append(f"| {r['reg']} | {r['name']} | {r['bit']} | {r['kind']} | {r['status']} | "
                 f"{r['detail']} |")
    return "\n".join(L) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--board", required=True)
    ap.add_argument("--label", default="V07")
    ap.add_argument("--config", required=True)
    ap.add_argument("--sck-half-ns", type=int, default=55)
    args = ap.parse_args()
    log = setup_logging()
    import sim_no_ip as sim
    from boardpath import resolve_board_path
    board_dir = Path(args.board)
    cfg = tomllib.loads((board_dir / "board.toml").read_text())
    items = load_expectations(resolve_board_path(board_dir, cfg["files"]["spi_registers"]))
    pins = load_pins(resolve_board_path(board_dir, cfg["files"]["pins_tsv"]))
    log.info("%d expectation items", len(items))
    work = REPO / "tmp" / "sim" / f"{args.label}_spireg"
    pr = sim.prepare(board_dir, args.label, args.config, work, log)
    faults = efb_port_faults((work / "rtl_gen.v").read_text(), pr["undriven"])
    for p, r in faults:
        log.warning("LIFT FAULT %s: %s (%s)", p, r, LIFT_REF)
    tb_nets = set(re.findall(r"^\s*(?:wire|reg)\s+(?:\[[^\]]+\]\s*)?(\w+)", pr["tb_gen"], re.M))
    pads = sorted({pins[n] for it in items for k in ("pad", "clk_pad", "latch_pad")
                   if (n := it["expect"].get(k)) in pins and pins[n] in tb_nets})
    ffs = {resolve_ff(f, pr["rtl"]) for it in items for f in (it["expect"].get("ffs") or {}).values()} - {None}
    phs = phases(items)
    win_ns = phase_window_ns(items)
    pwm = [it["expect"] for it in items if it["expect"].get("kind") == "pwm_duty"]
    pclk = None
    if pwm:
        m = re.search(rf"\.{pwm[0].get('clk', 'CLKOP')}\((\w+)\)", pr["rtl"])
        pclk = m.group(1) if m else None
        if not pclk:
            log.warning("PWM clock %s not found on the lifted PLL; fixed window", pwm[0].get("clk"))
    pper = max((e.get("period_clks", 65536) for e in pwm), default=0)
    stim = build_stim(phs, win_ns, ffs, pclk, pper)
    frames = sim.spi_script(board_dir)
    # frame time = bytes x 8 bits x 2 half-periods (+ CS setup/hold), summed over both phases
    frame_us = sum(((len(b) * 16 + 6) * args.sck_half_ns + CS_HOLD_NS) / 1000 for fr in [f for _s, _p, f in phs] + [frames] for _l, b in fr)
    # run-limit estimate only: PWM window at <= 16 ns per PWM clock (slowest PLL output)
    win_est_ns = max(win_ns, 3.2 * pper * 16 if pclk else 0)
    total_us = 5 + len(phs) * win_est_ns / 1000 + frame_us + 50
    tb = sim.build_tb(pr["tb_gen"], pr["plan"], frames, 1000, pr["ff_names"], args.sck_half_ns,
                      extra_stim=stim, monitors=pad_monitors(pads), cs_hold_ns=CS_HOLD_NS)
    tb = tb.replace("$dumpvars(0, aw2_tb);", "")   # VCD unused here; ~1 GB per 100 us otherwise
    (work / "tb.v").write_text(tb)
    if not sim.compile_sim(work, log):
        return 1
    out = sim.run_vvp(work / "sim.vvp", work, total_us, log)
    if out is None:
        return 1
    (work / "sim.out").write_text(out)
    ev, mk, sv = parse_out(out)
    wb = re.search(r"EFB wb_reads=(\d+) wb_writes=(\d+) spi_bytes=(\d+)", out)
    wb_reads, wb_writes, spi_bytes = (int(x) for x in wb.groups()) if wb else (0, 0, 0)
    ep = re.search(r"^EFBP (.*)$", out, re.M)
    log.info("EFB input ports at end of run: %s", ep.group(1) if ep else "?")
    note = (f"EFB saw {spi_bytes} SPI bytes, {wb_reads} WISHBONE reads, {wb_writes} writes"
            + ("" if wb_reads else f"; fabric never read RXDR so frames do not reach the fabric ({LIFT_REF})"))
    log.info(note)
    results = evaluate(items, [(sid, pat) for sid, pat, _f in phs], ev, mk, sv, pins, tb_nets,
                       pr["rtl"])
    if not wb_reads:
        for r in results:
            if r["status"] == "FAIL":
                r["detail"] += f"; frames do not reach fabric ({LIFT_REF})"
    cnt = {s: sum(1 for r in results if r["status"] == s) for s in ("PASS", "FAIL", "X")}
    headline = f"PASS {cnt['PASS']} / FAIL {cnt['FAIL']} / X {cnt['X']} of {len(results)} results; {note}"
    outdir = REPO / "tmp" / "spi_reg_check" / args.label
    outdir.mkdir(parents=True, exist_ok=True)
    (outdir / "report.json").write_text(json.dumps(
        {"label": args.label, "counts": cnt, "efb_activity": note, "lift_faults": faults,
         "results": results}, indent=1))
    (outdir / "report.md").write_text(to_markdown(args.label, results, faults, headline))
    log.info(headline)
    return 0


if __name__ == "__main__":
    sys.exit(main())
