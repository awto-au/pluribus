#!/usr/bin/env python3.15t
"""Where does a hand-written replacement RTL (C) diverge from the lifted design (A)?  (#245 track 3)

    python3.15t scripts/replacement_diff.py --board boards/aw2-2d82auto \
        --c-src /mnt/2tb/git/awto-2000/fpga/hantek/replacement/aw2_scope.v [--stages map,dac,probe,reads,report]

  A  = lift of the vendor bitstream (tmp/board_loop/V07/V07.v), top `aw2`
  C  = the replacement; copied to tmp/replacement_diff/src/ (the source repo is never touched)
  map    port table C <-> A pads from <board>/replacement_map.toml + V07.v header + aw2-pins.tsv
  dac    one long run (AWG table upload + DAC sweep, v07_equiv.dac_scenario): DAC bus word stream, per-pad
         first divergence on a 1 ns grid, DAC lag analysis, toggle counts of every A output pad
  probe  one short run per WRITE/CTRL register (pre window, then the register written FF/55/AA/00): which A pads
         and which C outputs react (toggle rate change vs the pre window)
  reads  READ registers: bytes A returns on MISO (C has no MISO pad)
Hard IP: PLL outputs of A are tapped as C's clock rails; the EFB is a black box at the SPI pads; EBRs are
simulated on both sides and compared at the pads only.  Verdict classes (nothing here is a formal proof):
DIVERGES / EQUAL-OBSERVED (no difference seen, and the pad moved) / NOT-OBSERVED (nothing moved on either side).
Work dir tmp/replacement_diff/ ; log tmp/logs/replacement_diff.log ; result tmp/replacement_diff/result.json, report.md.
"""
import argparse
import concurrent.futures as cf
import json
import logging
import re
import shutil
import subprocess
import sys
import time
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))
WORK = REPO / "tmp" / "replacement_diff"
LOG = REPO / "tmp" / "logs" / "replacement_diff.log"
log = logging.getLogger("replacement_diff")

HOLD_HIGH = ("FPGA_SN",)        # inputs held at 1 (sysCONFIG slave-enable, pulled up), never randomised
SPI_PADS = {"spi_sck": "spi_sck_d", "spi_mosi": "spi_mosi_d"}
POWER_UP_NS = 3000              # PLL lock + GSR idle before any stimulus (as v07_equiv.cosim_tb)
RESET_RELEASE_NS = 1000         # C rst_n released before the first SPI frame (POWER_UP_NS); the PLL rails run from t=0
PROBE_VALUES = (0xFF, 0x55, 0xAA, 0x00)
PROBE_PRE_US = 6                # idle window the reaction rates are measured against
PROBE_WARM_US = 10              # PLL lock + EFB start before the reference window
PROBE_GAP_US = 6                # settle after each probe write (3 us SPI frame + >> 3 slowest-clock periods)
PROBE_CTX = {0x18: [[0xA8, 0x02, 0x40]], 0x1C: [[0xA8, 0x02, 0x40]], 0x1E: [[0xA8, 0x02, 0x40]]}  # AWG on first
VVP_S_PER_US = 1.0              # measured 0.32 s per simulated us (v07_equiv); backstop 3x
STALL_S = 120
MAX_LAG = 64                    # DAC clock cycles of latency tolerated by the lag analysis
WARMUP_NS = 1500                # stream samples before this (C in reset) are not compared


# --------------------------------------------------------------------------- map

_CNAME = re.compile(r"^(\w+)(?:\[(?:\{i\}|(\d+):(\d+))\])?$")


def split_cname(c):
    """'adc_a[{i}]' -> ('adc_a', None), 'phase_inc[23:0]' -> ('phase_inc', 24), 'rst_n' -> ('rst_n', 1)."""
    m = _CNAME.match(c)
    if not m:
        raise ValueError(f"bad C port name {c!r}")
    return m.group(1), (int(m.group(2)) + 1 if m.group(2) is not None else 1)


def load_map(path):
    m = tomllib.loads(Path(path).read_text())
    ports = []
    for p in m["port"]:
        root, w = split_cname(p["c"])
        if "{i}" in p["c"]:
            for i in range(p["width"]):
                ports.append(dict(p, croot=root, cbit=i, c=p["c"].format(i=i), a=p["a"].format(i=i), cwidth=p["width"]))
        else:
            ports.append(dict(p, croot=root, cbit=None, cwidth=w))
    return ports, m.get("block", [])


def c_roots(ports):
    """{root: width} in map order."""
    out = {}
    for p in ports:
        out[p["croot"]] = p["cwidth"]
    return out


def module_ports(src, name):
    """{port: direction} of module `name` (ANSI header, optional #(...) parameter list)."""
    import v07_equiv as ve
    m = re.search(r"^\s*module\s+%s\b" % re.escape(name), src, re.M)
    if not m:
        raise ValueError(f"module {name} not found")
    body = re.sub(r"//[^\n]*", "", src)
    m = re.search(r"^\s*module\s+%s\b" % re.escape(name), body, re.M)
    i = m.end()
    j = body.index("(", i)
    if body[i:j].strip().startswith("#"):
        j = body.index("(", ve._match(body, j) + 1)
    hdr = body[j:ve._match(body, j) + 1]
    hdr = re.sub(r"\[[^\]]*\]", " ", hdr)
    return {n: d for d, n in re.findall(r"\b(input|output|inout)\s+(?:wire\s+|reg\s+)?(\w+)", hdr)}


def check_map(ports, c_src, top="aw2_scope"):
    """Every C port is mapped exactly once; every mapped name exists in C."""
    cp = module_ports(c_src, top)
    mapped = set(c_roots(ports))
    if mapped != set(cp):
        raise SystemExit(f"map vs C ports differ: only in map {sorted(mapped - set(cp))}, "
                         f"only in C {sorted(set(cp) - mapped)}")
    for p in ports:
        if p["kind"] == "pad" and (cp[p["croot"]] == "output") != (p["dir"] == "out"):
            raise SystemExit(f"map direction of {p['c']} disagrees with C ({cp[p['croot']]})")
        if p["kind"] != "pad" and cp[p["croot"]] != "input":
            raise SystemExit(f"{p['c']}: kind {p['kind']} must be a C input")
    return cp


def a_header(a_src):
    """{port: (dir, pin|None, comment)} from the lift's `module aw2 (` header."""
    head = a_src[a_src.index("module aw2 ("):]
    head = head[:head.index(");")]
    out = {}
    for m in re.finditer(r"^\s+(input|output|inout)\s+wire\s+(\w+),?\s*//\s*(?:pin\s+(\d+))?\s*(.*)$", head, re.M):
        out[m.group(2)] = (m.group(1), int(m.group(3)) if m.group(3) else None, m.group(4).strip())
    return out


def pins_tsv(path):
    """{pin: (label, function)} from aw2-pins.tsv."""
    out = {}
    for ln in Path(path).read_text().splitlines():
        if ln.startswith("#") or not ln.strip():
            continue
        f = ln.split("\t")
        if f[0].isdigit() and len(f) > 6:
            out[int(f[0])] = (f[5], f[6])
    return out


def pad_table(ports, hdr, tsv):
    """Markdown table: one row per C port bit."""
    rows = ["| C port | dir | kind | A signal | pin | pin label (aw2-pins.tsv) | note |", "|---|---|---|---|---|---|---|"]
    for p in ports:
        a = p.get("a", "")
        pin, label = "", ""
        if a in hdr and hdr[a][1] is not None:
            pin = str(hdr[a][1])
            label = tsv.get(hdr[a][1], ("", ""))[0]
        note = p.get("note") or p.get("reg") or p.get("value") or ""
        d = p.get("dir") or {"tap": "in", "reg": "in", "tb": "in", "a_out": "in"}[p["kind"]]
        rows.append(f"| {p['c']} | {d} | {p['kind']} | {a or '-'} | {pin or '-'} | {label or '-'} | {note} |")
    return "\n".join(rows)


def unmapped_a_pads(ports, hdr, tsv):
    used = {p.get("a") for p in ports}
    return [(n, d, pin, tsv.get(pin, ("", ""))[0] if pin else "") for n, (d, pin, _c) in hdr.items() if n not in used]


# --------------------------------------------------------------------------- register adapter

def adapter_events(frames, ports):
    """Shadow of the SPI register file: after each frame, the new values of the C inputs that mirror a register.
    frames: [(label, bytes, gap)]; returns {frame_idx: [(c_root, value)]}."""
    regs = [p for p in ports if p["kind"] == "reg"]
    shadow, out = {}, {}
    for i, (_l, b, _g) in enumerate(frames):
        if len(b) < 3 or b[0] not in (0xA8, 0xC8):
            continue
        for k, v in enumerate(b[2:]):
            shadow[(b[0], b[1] + k)] = v
        ev = []
        for p in regs:
            span = 4 if "le32" in p["expr"] else 1
            if p["lead"] != b[0] or not (b[1] < p["addr"] + span and p["addr"] < b[1] + len(b) - 2):
                continue
            env = {"byte0": shadow.get((p["lead"], p["addr"]), 0),
                   "le32": sum(shadow.get((p["lead"], p["addr"] + k), 0) << (8 * k) for k in range(4))}
            val = int(eval(p["expr"], {"__builtins__": {}}, env))        # map-file expression, arithmetic only
            ev.append((p["croot"], val & ((1 << p["cwidth"]) - 1)))
        if ev:
            out[i] = ev
    return out


# --------------------------------------------------------------------------- testbench

def build_tb(a_ports, ports, frames, seed, fin_mhz, tbval=None):
    """Testbench `ac_tb`: A (aw2_a) and C (aw2_scope) on shared pads; windows per frame, per-pad first divergence,
    one word stream per C output bus."""
    ev = adapter_events(frames, ports)
    roots = c_roots(ports)
    ins = [n for d, n in a_ports if d == "input" and n != "XTAL_IN"]
    rnd_in = [n for n in ins if n != "FPGA_nCS" and n not in HOLD_HIGH]
    ext_io = [n for d, n in a_ports if d == "inout" and n not in SPI_PADS]
    a_out = [n for d, n in a_ports if d in ("output", "inout") and n not in SPI_PADS]
    L = ["`timescale 1ns/1ps", "module ac_tb;", "    GSR GSR_INST (.GSR(1'b1));", "    PUR PUR_INST (.PUR(1'b1));",
         f"    reg XTAL_IN = 1'b0; always #{500.0 / fin_mhz:.4f} XTAL_IN = ~XTAL_IN;",
         f"    integer seed = {seed}; integer spi_i, k; reg [7:0] spi_rx; integer cur = -1; reg rnd_adc = 1'b0;",
         "    reg spi_sck_d = 1'b0, spi_mosi_d = 1'b0, FPGA_nCS = 1'b1;"]
    for n in rnd_in:
        L.append(f"    reg {n} = 1'b0;")
    for n in HOLD_HIGH:
        if n in ins:
            L.append(f"    reg {n} = 1'b1;")
    for n in ext_io:
        L.append(f"    reg ext_{n} = 1'b0;")
    for d, n in a_ports:
        if n != "XTAL_IN" and d != "input":
            L.append(f"    wire a_{n};")
    for n, drv in SPI_PADS.items():
        L.append(f"    assign a_{n} = {drv};")
    for n in ext_io:
        L.append(f"    assign (weak1, weak0) a_{n} = ext_{n};")
    conns = []
    for d, n in a_ports:
        conns.append(f".{n}({n})" if (n == "XTAL_IN" or d == "input") else f".{n}(a_{n})")
    L.append(f"    aw2_a dut_a ({', '.join(conns)});")
    # C side: one expression per root
    cexpr, cregs, couts = {}, [], []
    for root, w in roots.items():
        bits = sorted((p for p in ports if p["croot"] == root), key=lambda q: q["cbit"] or 0)
        p0 = bits[0]
        if p0["kind"] == "tap":
            cexpr[root] = f"dut_a.{p0['a']}"
        elif p0["kind"] == "a_out":
            cexpr[root] = f"a_{p0['a']}"
        elif p0["kind"] == "pad" and p0.get("dir") == "in":
            names = [SPI_PADS.get(p["a"], p["a"]) for p in bits]
            cexpr[root] = names[0] if len(names) == 1 else "{" + ", ".join(reversed(names)) + "}"
        elif p0["kind"] == "pad":
            couts.append((root, w, bits))
            cexpr[root] = f"c_{root}"
        else:                                    # reg / tb: testbench-driven
            init = {"rst_n": "1'b0", "play_en": "1'b1", **(tbval or {})}.get(root, "0")
            cregs.append((root, w, init))
            cexpr[root] = f"c_{root}"
    for root, w, init in cregs:
        L.append(f"    reg [{w - 1}:0] c_{root} = {init};")
    for root, w, _b in couts:
        L.append(f"    wire [{w - 1}:0] c_{root};")
    L.append("    aw2_scope dut_c (" + ", ".join(f".{r}({e})" for r, e in cexpr.items()) + ");")
    # observation vector: A output pads, then C output bits
    cols = [(f"A.{n}", f"a_{n}") for n in a_out]
    for root, w, bits in couts:
        cols += [(f"C.{root}[{i}]", f"c_{root}[{i}]") for i in range(w)]
    K = len(cols)
    L.append(f"    localparam K = {K};")
    L.append("    wire [K-1:0] v = {" + ", ".join(e for _n, e in reversed(cols)) + "};")
    L.append("    reg [K-1:0] vp = {K{1'bx}}; integer tog [0:K-1]; initial for (k = 0; k < K; k = k + 1) tog[k] = 0;")
    pairs = [(p["a"], f"{p['croot']}[{p['cbit'] or 0}]", p) for p in ports if p["kind"] == "pad" and p.get("dir") == "out"]
    L.append(f"    localparam NP = {len(pairs)};")
    L.append("    integer pdiv [0:NP-1]; integer pfirst [0:NP-1]; integer pframe [0:NP-1]; integer pdw [0:NP-1];")
    L.append("    initial for (k = 0; k < NP; k = k + 1) begin pdiv[k] = 0; pdw[k] = 0; pfirst[k] = -1; pframe[k] = -1; end")
    L.append("    task pcmp(input integer i, input a, input c); begin")
    L.append("        if ((a === 1'b0 || a === 1'b1) && (c === 1'b0 || c === 1'b1) && a !== c) begin")
    L.append("            if (pdiv[i] == 0) begin pfirst[i] = $rtoi($realtime); pframe[i] = cur; end pdiv[i] = pdiv[i] + 1; pdw[i] = pdw[i] + 1; end end endtask")
    L.append("    always #1 begin")
    L.append("        for (k = 0; k < K; k = k + 1) if (v[k] !== vp[k] && vp[k] !== 1'bx) tog[k] = tog[k] + 1;")
    L.append("        vp = v;")
    for i, (a, c, _p) in enumerate(pairs):
        L.append(f"        pcmp({i}, a_{a}, c_{c});")
    L.append("    end")
    L.append("    integer t0w = 0;")
    L.append("    task win_end; begin")
    L.append("        if (cur >= 0) begin $write(\"WIN %0d %0d %0d %0d %0d\", cur, t0w, $rtoi($realtime), K, NP);")
    L.append("            for (k = 0; k < K; k = k + 1) begin $write(\" %0d\", tog[k]); tog[k] = 0; end")
    L.append("            for (k = 0; k < NP; k = k + 1) begin $write(\" %0d\", pdw[k]); pdw[k] = 0; end $write(\"\\n\"); $fflush; end")
    L.append("        t0w = $rtoi($realtime); end endtask")
    L.append("    task win_start(input integer i); begin win_end; cur = i; end endtask")
    L.append("    always #50000 begin $display(\"PROG t=%0d ns frame=%0d\", $rtoi($realtime), cur); $fflush; end")
    for root, w, bits in couts:
        if w > 1:
            ab = ", ".join(f"a_{p['a']}" for p in reversed(bits))
            L.append(f"    integer fs_{root}; initial fs_{root} = $fopen(\"stream_{root}.txt\");")
            L.append(f"    always @(negedge dut_a.spec_clk_1) $fwrite(fs_{root}, \"%0d %h %h %0d\\n\", $rtoi($realtime), {{{ab}}}, c_{root}, cur);")
    L.append("    task rflip; begin")
    for n in rnd_in:          # released (inout) pads keep a constant weak board-side level, so a toggle there is A's own
        L.append(f"        if (($random(seed) & 3) == 0) {n} = ~{n};")
    L.append("        end endtask")
    L.append("    integer nvec = 0;")
    L.append("    always begin #(1 + ({$random(seed)} % 60)); if (rnd_adc) begin rflip; nvec = nvec + 1; end end")
    L.append(f"    task spi_begin; begin FPGA_nCS = 1'b0; #{SPI_HALF_NS}; end endtask")
    L.append("    task spi_byte(input integer fi, input integer bi, input [7:0] b); begin")
    L.append("        for (spi_i = 7; spi_i >= 0; spi_i = spi_i - 1) begin")
    L.append(f"            spi_mosi_d = b[spi_i]; #{SPI_HALF_NS};")
    L.append(f"            spi_rx[spi_i] = a_spi_miso; spi_sck_d = 1'b1; #{SPI_HALF_NS}; spi_sck_d = 1'b0;")
    L.append("        end $display(\"RX %0d %0d %02h\", fi, bi, spi_rx); end endtask")
    L.append("    task spi_end; begin #1000; FPGA_nCS = 1'b1; spi_mosi_d = 1'b0; #200; end endtask")
    L.append("    initial begin")
    L.append(f"        #{RESET_RELEASE_NS}; c_rst_n = 1'b1; end")
    L.append("    initial begin")
    L.append(f"        #{POWER_UP_NS}; rnd_adc = 1;")
    for i, (lab, byts, gap) in enumerate(frames):
        L.append(f"        win_start({i});")
        if byts:
            L.append("        spi_begin; " + " ".join(f"spi_byte({i}, {bi}, 8'h{b:02x});" for bi, b in enumerate(byts))
                     + " spi_end;")
        for root, val in ev.get(i, []):
            L.append(f"        c_{root} = {val};")
        L.append(f"        #{gap * 1000};   // {lab}")
    L.append("        win_end;")
    L.append("        for (k = 0; k < NP; k = k + 1) $display(\"PAIR %0d first=%0d frame=%0d n=%0d\", k, pfirst[k], pframe[k], pdiv[k]);")
    L.append("        $display(\"ACSIM time_ns=%0d vectors=%0d frames=%0d K=%0d\", $rtoi($realtime), nvec, " + str(len(frames)) + ", K);")
    L.append("        $finish;")
    L.append("    end")
    L.append("endmodule")
    meta = {"cols": [n for n, _e in cols] + [f"DIV.{a}" for a, _c, _p in pairs], "tbval": tbval or {}, "pairs": [(a, f"C.{c}") for a, c, _p in pairs],
            "buses": [(r, w) for r, w, _b in couts if w > 1], "frames": [(l, b, g) for l, b, g in frames]}
    return "\n".join(L) + "\n", meta


SPI_HALF_NS = 55        # STM32 SPI1 72 MHz / 8 = 9 MHz (v07_equiv.SPI_HALF_NS)


# --------------------------------------------------------------------------- analysis (pure)

def lag_analysis(a_seq, c_seq, maxlag=MAX_LAG):
    """Compare two equal-length per-clock sequences (None = unknown) over lags -maxlag..maxlag
    (positive: C's sample k matches A's sample k+lag).  Returns {lag: (mismatches, compared)}."""
    out = {}
    n = len(a_seq)
    for lag in range(-maxlag, maxlag + 1):
        mis = tot = 0
        for k in range(max(0, -lag), min(n, n - lag)):
            a, c = a_seq[k + lag], c_seq[k]
            if a is None or c is None:
                continue
            tot += 1
            mis += a != c
        out[lag] = (mis, tot)
    return out


def best_lag(res):
    ok = [(m / t, abs(l), l) for l, (m, t) in res.items() if t]
    if not ok:
        return None
    r, _a, l = min(ok)
    return {"lag": l, "mismatch_rate": r, "mismatches": res[l][0], "compared": res[l][1]}


def reacts(pre_rate, win_rate):
    """A pad/output reacts when its toggle rate (per us) leaves the pre-window rate by > 20% and > 0.2 toggles/us."""
    return abs(win_rate - pre_rate) > max(0.2 * pre_rate, 0.2)


def parse_stream(path, warmup_ns=WARMUP_NS):
    """[(t_ns, a_word|None, c_word|None, frame)] ; x/z words -> None."""
    out = []
    for ln in Path(path).read_text().splitlines():
        f = ln.split()
        if len(f) != 4 or int(f[0]) < warmup_ns:
            continue
        cv = lambda s: None if re.search(r"[xz]", s, re.I) else int(s, 16)
        out.append((int(f[0]), cv(f[1]), cv(f[2]), int(f[3])))
    return out


def bus_report(stream, width, labels):
    """Per-bit and whole-word divergence of a word stream: first lag-0 divergence (time, frame label, values),
    mismatch counts, best-lag analysis."""
    rep = {"samples": len(stream), "bits": {}}
    first = None
    for t, a, c, fr in stream:
        if a is not None and c is not None and a != c:
            first = (t, a, c, fr)
            break
    rep["word_first"] = None if not first else {"t_ns": first[0], "A": f"{first[1]:0{(width + 3) // 4}x}",
                                                 "C": f"{first[2]:0{(width + 3) // 4}x}", "frame": first[3],
                                                 "stimulus": labels[first[3]] if 0 <= first[3] < len(labels) else "?"}
    rep["word_mismatch_samples"] = sum(1 for _t, a, c, _f in stream if a is not None and c is not None and a != c)
    rep["word_unknown_samples"] = sum(1 for _t, a, c, _f in stream if a is None or c is None)
    for b in range(width):
        sa = [None if a is None else (a >> b) & 1 for _t, a, _c, _f in stream]
        sc = [None if c is None else (c >> b) & 1 for _t, _a, c, _f in stream]
        fb = next(((t, fr) for (t, a, c, fr), x, y in zip(stream, sa, sc) if x is not None and y is not None and x != y), None)
        ones_a = sum(1 for x in sa if x)
        ones_c = sum(1 for x in sc if x)
        tg_a = sum(1 for x, y in zip(sa, sa[1:]) if x is not None and y is not None and x != y)
        tg_c = sum(1 for x, y in zip(sc, sc[1:]) if x is not None and y is not None and x != y)
        rep["bits"][b] = {"first_t_ns": fb[0] if fb else None,
                          "stimulus": (labels[fb[1]] if fb and 0 <= fb[1] < len(labels) else None),
                          "mismatch_samples": sum(1 for x, y in zip(sa, sc) if x is not None and y is not None and x != y),
                          "toggles_A": tg_a, "toggles_C": tg_c, "ones_A": ones_a, "ones_C": ones_c,
                          "best_lag": best_lag(lag_analysis(sa, sc))}
    return rep


def parse_out(text):
    wins = []
    for m in re.finditer(r"^WIN (\d+) (\d+) (\d+) (\d+) (\d+)((?: \d+)+)$", text, re.M):
        wins.append({"frame": int(m.group(1)), "t0": int(m.group(2)), "t1": int(m.group(3)),
                     "tog": [int(x) for x in m.group(6).split()]})     # K toggle counts then NP divergence counts
    pairs = [{"idx": int(i), "first_ns": int(f), "frame": int(fr), "n": int(n)}
             for i, f, fr, n in re.findall(r"^PAIR (\d+) first=(-?\d+) frame=(-?\d+) n=(\d+)", text, re.M)]
    rx = {}
    for fi, bi, v in re.findall(r"^RX (\d+) (\d+) ([0-9a-fA-FxXzZ]{2})", text, re.M):
        rx.setdefault(int(fi), {})[int(bi)] = v
    m = re.search(r"ACSIM time_ns=(\d+) vectors=(\d+) frames=(\d+) K=(\d+)", text)
    return {"windows": wins, "pairs": pairs, "rx": rx, "done": bool(m), "time_ns": int(m.group(1)) if m else None}


def reaction(wins, cols, pre_frame, probe_frames):
    """Which columns change toggle rate in any probe window vs the pre window.  -> {col: (pre_rate, max_dev_rate)}"""
    by = {w["frame"]: w for w in wins}
    pre = by[pre_frame]
    pre_us = max((pre["t1"] - pre["t0"]) / 1000.0, 1e-9)
    out = {}
    for k, name in enumerate(cols):
        pr = pre["tog"][k] / pre_us
        worst = None
        for f in probe_frames:
            w = by.get(f)
            if not w:
                continue
            r = w["tog"][k] / max((w["t1"] - w["t0"]) / 1000.0, 1e-9)
            if reacts(pr, r) and (worst is None or abs(r - pr) > abs(worst - pr)):
                worst = r
        if worst is not None:
            out[name] = (round(pr, 3), round(worst, 3))
    return out


# --------------------------------------------------------------------------- frames

def reg_rows(board, cfg_files_key="spi_registers"):
    """[(bank, addr, name, width_bytes)] from the board's spi register table."""
    from boardpath import resolve_board_path
    cfg = tomllib.loads((Path(board) / "board.toml").read_text())
    path = resolve_board_path(board, cfg["files"][cfg_files_key])
    rows = []
    for ln in Path(path).read_text().splitlines():
        if ln.startswith("#") or ln.startswith("bank") or not ln.strip():
            continue
        f = ln.split("\t")
        try:
            addr = int(f[1], 0)
        except ValueError:
            continue
        mw = re.match(r"\s*(\d+)", f[6]) if len(f) > 6 else None
        rows.append((f[0], addr, f[2], int(mw.group(1)) if mw else 1))
    return rows


def probe_frames(bank, addr, width):
    """Frames of one register probe; returns (frames, pre_index, probe_indices)."""
    lead = {"WRITE": 0xA8, "CTRL": 0xC8}[bank]
    fr = [(f"ctx {bank} 0x{addr:02x}: " + " ".join(f"{x:02x}" for x in c), c, PROBE_GAP_US) for c in PROBE_CTX.get(addr, [])] \
        if bank == "WRITE" else []
    fr.insert(0, ("power-up settle (not measured)", [], PROBE_WARM_US))
    pre = len(fr)
    fr.append(("pre (idle)", [], PROBE_PRE_US))
    idx = []
    for v in PROBE_VALUES:
        idx.append(len(fr))
        fr.append((f"{bank} 0x{addr:02x} <= {v:02x} x{width}", [lead, addr] + [v] * width, PROBE_GAP_US))
    idx.append(len(fr))
    fr.append(("post (idle)", [], PROBE_PRE_US))
    return fr, pre, idx


def read_frames(rows):
    fr = [("settle", [], PROBE_PRE_US)]
    meta = {}
    for bank, addr, name, w in rows:
        if bank == "READ":
            meta[len(fr)] = (name, addr, w)
            fr.append((f"READ {name}", [0xA0, addr, 0xA0] + [0xFF] * w, PROBE_GAP_US))
    return fr, meta


# --------------------------------------------------------------------------- run

def main_checkout():
    common = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--path-format=absolute", "--git-common-dir"],
                            capture_output=True, text=True).stdout.strip()
    return Path(common).parent


def find_a_src(arg):
    for p in ([Path(arg)] if arg else []) + [REPO / "tmp/board_loop/V07/V07.v", main_checkout() / "tmp/board_loop/V07/V07.v"]:
        if p.exists():
            return p
    raise SystemExit("no lift of V07 found (tmp/board_loop/V07/V07.v); run board_loop.py first or pass --a-src")


def compile_run(name, a_v, c_v, tb, meta, limit_s, ylibs):
    """iverilog + vvp of one testbench in WORK/<name>/ ; returns parse_out() of the vvp output."""
    import v07_equiv as ve
    d = WORK / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "tb.v").write_text(tb)
    (d / "meta.json").write_text(json.dumps(meta))
    rc, out = ve.run(["iverilog", "-g2012", *ylibs, "-Y", ".v", "-o", str(d / "sim.vvp"), "-s", "ac_tb", str(a_v),
                      str(REPO / "scripts/efb_open_model.v"), str(c_v), str(d / "tb.v")],
                     f"iverilog {name}", 300, logfile=d / "iverilog.out")
    if rc:
        raise SystemExit(f"iverilog failed ({name}):\n" + out[-3000:])
    t0 = time.monotonic()
    rc, out = ve.run(["vvp", str(d / "sim.vvp")], f"vvp {name}", limit_s, cwd=str(d), logfile=d / "vvp.out", stall_s=STALL_S)
    if rc:
        raise SystemExit(f"vvp {name} rc={rc} after {time.monotonic() - t0:.0f} s; {d}/vvp.out")
    res = parse_out(out)
    if not res["done"]:
        raise SystemExit(f"vvp {name}: no ACSIM line; {d}/vvp.out")
    res["vvp_s"] = round(time.monotonic() - t0, 1)
    return res


def total_us(frames):
    return POWER_UP_NS / 1000 + sum(((len(b) * 16 + 2) * SPI_HALF_NS + 1200) / 1000 + g for _l, b, g in frames)


def main():
    import random
    import toolchain
    import v07_equiv as ve
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--board", required=True)
    ap.add_argument("--c-src", required=True, help="replacement RTL (read only; copied to tmp/replacement_diff/src/)")
    ap.add_argument("--a-src", help="lift of V07 (default tmp/board_loop/V07/V07.v)")
    ap.add_argument("--c-top", default="aw2_scope")
    ap.add_argument("--map", help="default <board>/replacement_map.toml")
    ap.add_argument("--stages", default="map,dac,probe,reads,report")
    ap.add_argument("--seed", type=int, default=20261216)
    ap.add_argument("--workers", type=int, default=3)
    a = ap.parse_args()
    stages = a.stages.split(",")
    LOG.parent.mkdir(parents=True, exist_ok=True)
    WORK.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                        handlers=[logging.FileHandler(LOG, "a"), logging.StreamHandler()])
    board = Path(a.board).resolve()
    cfg = tomllib.loads((board / "board.toml").read_text())
    fin = float(cfg.get("pll", {}).get("fin_mhz", 25.0))
    (WORK / "src").mkdir(exist_ok=True)
    c_v = WORK / "src" / Path(a.c_src).name
    shutil.copyfile(a.c_src, c_v)
    c_src = c_v.read_text()
    a_path = find_a_src(a.a_src)
    ports, blocks = load_map(a.map or board / "replacement_map.toml")
    check_map(ports, c_src, a.c_top)
    ra = ve.cosim_rtl("V07", "aw2_a", a_path)
    (WORK / "A.v").write_text(ra)
    a_ports = ve.port_list(ra)
    hdr = a_header(a_path.read_text())
    from boardpath import resolve_board_path
    tsv = pins_tsv(resolve_board_path(board, cfg["files"]["pins_tsv"]))
    resf = WORK / "result.json"
    res = json.loads(resf.read_text()) if resf.exists() else {}
    res["a_src"], res["c_src"] = str(a_path), str(a.c_src)
    res["pad_table"] = pad_table(ports, hdr, tsv)
    res["a_pads_without_c"] = unmapped_a_pads(ports, hdr, tsv)
    res["blocks"] = blocks
    res["a_header"] = {n: list(v[:2]) for n, v in hdr.items()}
    res["mapped_inputs"] = sorted({p["a"] for p in ports if p["kind"] == "pad" and p["dir"] == "in"})
    vlib = Path(toolchain.diamond_root()) / "cae_library" / "simulation" / "verilog" / "machxo2"
    pl = WORK / "vlib"
    pl.mkdir(exist_ok=True)
    for f in ("DP8KC.v", "PDPW8KC.v"):          # EBR collisions -> 0 (v07_equiv --ebr-x-policy zero)
        (pl / f).write_text(re.sub(r"1'b[xX]", "1'b0", (vlib / f).read_text()))
    ylibs = ["-y", str(pl), "-y", str(vlib)]
    rng = random.Random(a.seed)
    jobs = {}

    def submit(ex, name, frames, tbval=None):
        tb, meta = build_tb(a_ports, ports, frames, a.seed, fin, tbval)
        return ex.submit(compile_run, name, WORK / "A.v", c_v, tb, meta, max(60, VVP_S_PER_US * total_us(frames) * 3), ylibs)

    rows = reg_rows(board)
    with cf.ThreadPoolExecutor(a.workers) as ex:
        if "dac" in stages:
            fr = ve.dac_scenario(rng, table=True, short=True)
            jobs["dac"] = (submit(ex, "dac", fr), fr)                                  # C as its own testbench runs it
            jobs["dac_np"] = (submit(ex, "dac_np", fr, {"play_en": "1'b0"}), fr)       # scope playback off: AWG path only
        if "probe" in stages:
            for bank, addr, name, w in rows:
                if bank in ("WRITE", "CTRL"):
                    fr, pre, idx = probe_frames(bank, addr, w)
                    jobs[f"probe_{bank}_{addr:02x}"] = (submit(ex, f"probe_{bank}_{addr:02x}", fr, {"play_en": "1'b0"}), fr,
                                                        (bank, addr, name, w, pre, idx))
        if "reads" in stages:
            fr, rmeta = read_frames(rows)
            jobs["reads"] = (submit(ex, "reads", fr), fr, rmeta)
        for k, v in jobs.items():
            r = v[0].result()
            log.info("%s: %d windows, sim %d ns, vvp %.1f s", k, len(r["windows"]), r["time_ns"], r["vvp_s"])
            res.setdefault("runs", {})[k] = {"time_ns": r["time_ns"], "vvp_s": r["vvp_s"]}
            meta = json.loads((WORK / k / "meta.json").read_text())
            if k.startswith("dac"):
                labels = [l for l, _b, _g in v[1]]
                res["pair_map"] = {c: f"A.{a}" for a, c in meta["pairs"]}
                res[k] = {"pairs": [dict(p, a=meta["pairs"][p["idx"]][0], c=meta["pairs"][p["idx"]][1],
                                             stimulus=labels[p["frame"]] if 0 <= p["frame"] < len(labels) else None)
                                        for p in r["pairs"]],
                              "toggles": {n: sum(w["tog"][i] for w in r["windows"]) for i, n in enumerate(meta["cols"])}}
                for root, w in meta["buses"]:
                    st = parse_stream(WORK / k / f"stream_{root}.txt")
                    res[k]["bus_" + root] = bus_report(st, w, labels)
            elif k.startswith("probe_"):
                bank, addr, name, w, pre, idx = v[2]
                labels = [l for l, _b, _g in v[1]]
                res.setdefault("probe", {})[f"{bank} 0x{addr:02x} {name}"] = {
                    "reacting": reaction(r["windows"], meta["cols"], pre, idx),
                    "stimulus": [labels[i] for i in idx[:-1]]}
            elif k == "reads":
                res["reads"] = {f"READ 0x{addr:02x} {name}": [r["rx"].get(i, {}).get(b) for b in range(3, len(v[1][i][1]))]
                                for i, (name, addr, _w) in v[2].items()}
        resf.write_text(json.dumps(res, indent=1, default=str))
    if "report" in stages:
        (WORK / "report.md").write_text(render_report(res, ports))
        log.info("report: %s", WORK / "report.md")


# --------------------------------------------------------------------------- report

def _first(p):
    return f"first {p['first_ns']} ns ('{p['stimulus'] or 'power-up, before the first frame'}'), {p['n']} samples differ"


def pad_verdicts(res):
    """Per A output pad: (name, pin, verdict, evidence) from the two dac runs (C scope playback off / on) and the probes."""
    runs = {k: res[k] for k in ("dac_np", "dac") if k in res}
    tog = (runs.get("dac_np") or runs.get("dac") or {}).get("toggles", {})
    out = []
    for name, (d, pin) in res["a_header"].items():
        if d == "input" or name in res.get("mapped_inputs", ()):
            continue
        t = tog.get(f"A.{name}")
        movers = sorted(k for k, v in res.get("probe", {}).items() if f"A.{name}" in v["reacting"])
        pp = {k: {p["a"]: p for p in r["pairs"]}.get(name) for k, r in runs.items()}
        if not any(pp.values()):
            moved = (t and t > 1) or movers
            v = "DIVERGES (no C output)" if moved else "NOT-OBSERVED (no C output; A did not move)"
            out.append((name, pin, v, f"A toggles {t} in the AWG run; reacts to: {', '.join(movers) or 'no probed register'}"))
            continue
        ev = "; ".join(f"play_en={'0' if k == 'dac_np' else '1'}: " + (_first(p) if p["n"] else "0 differences")
                       for k, p in pp.items() if p)
        bad = any(p["n"] for p in pp.values() if p)
        v = "DIVERGES" if bad else ("EQUAL-OBSERVED" if t and t > 1 else "NOT-OBSERVED")
        out.append((name, pin, v, f"{ev}; A toggles {t}"))
    return out


def register_verdict(v, pair_map):
    """(verdict, detail) of one probed register from its reacting columns (A pad / C output / pad-pair divergence rate)."""
    ra = {x[2:] for x in v["reacting"] if x.startswith("A.")}
    rc = {pair_map.get(x, x)[2:] for x in v["reacting"] if x.startswith("C.")}
    dv = {x[4:] for x in v["reacting"] if x.startswith("DIV.")}
    if not (ra or rc or dv):
        return "NOT-OBSERVED", "no pad moves on either side"
    only_a, only_c = sorted(ra - rc), sorted(rc - ra)
    if only_a or only_c or dv:
        d = []
        if only_a:
            d.append("only A moves: " + ", ".join(only_a))
        if only_c:
            d.append("only C moves: " + ", ".join(only_c))
        if dv:
            d.append("A and C differ on: " + ", ".join(sorted(dv)))
        return "DIVERGES", "; ".join(d)
    return "EQUAL-OBSERVED", "same pads move, no value difference"


def _bus_md(title, bus):
    L = ["", title, "", f"- samples {bus['samples']}, word mismatches {bus['word_mismatch_samples']}, unknown {bus['word_unknown_samples']}",
         f"- first word divergence: {bus['word_first']}", "",
         "| bit | first diff ns | stimulus | mismatch samples | toggles A/C | best lag (cycles) |", "|---|---|---|---|---|---|"]
    for b, v in bus["bits"].items():
        bl = v["best_lag"]
        L.append(f"| {b} | {v['first_t_ns']} | {v['stimulus']} | {v['mismatch_samples']} | {v['toggles_A']}/{v['toggles_C']} | "
                 + (f"{bl['lag']} ({bl['mismatches']}/{bl['compared']})" if bl else "-") + " |")
    return L


def render_report(res, ports):
    L = ["# A (V07 lift) vs C (replacement) divergence report", "",
         f"- A: `{res['a_src']}`", f"- C: `{res['c_src']}` (copied, never edited)", "", "## Port map", "", res["pad_table"], "",
         "## Hard IP / blocks", ""]
    for b in res.get("blocks", []):
        L.append(f"- A {b['a']} | C {b['c']} | {b['policy']}")
    L += ["", "## A pads with no C counterpart", ""]
    for n, d, pin, lab in res.get("a_pads_without_c", []):
        L.append(f"- {n} ({d}, pin {pin}, {lab})")
    L += ["", "## Per output pad", "", "| pad | pin | verdict | evidence |", "|---|---|---|---|"]
    for n, pin, v, e in pad_verdicts(res):
        L.append(f"| {n} | {pin} | {v} | {e} |")
    for k, t in (("dac_np", "## DAC bus, C scope playback off (play_en=0)"), ("dac", "## DAC bus, C scope playback on (play_en=1, ring_sel=0)")):
        if "bus_dac" in res.get(k, {}):
            L += _bus_md(t, res[k]["bus_dac"])
    L += ["", "## Per SPI register (write/ctrl probes, play_en=0)", "",
          "| register | A pads that react | C outputs that react | verdict | detail |", "|---|---|---|---|---|"]
    for k, v in res.get("probe", {}).items():
        ra = sorted(x[2:] for x in v["reacting"] if x.startswith("A."))
        rc = sorted(x[2:] for x in v["reacting"] if x.startswith("C."))
        vd, dt = register_verdict(v, res.get("pair_map", {}))
        L.append(f"| {k} | {', '.join(ra) or '-'} | {', '.join(rc) or '-'} | {vd} | {dt} |")
    L += ["", "## READ registers (data bytes A returns on MISO after the 3 command bytes; C has no MISO)", ""]
    for k, v in res.get("reads", {}).items():
        L.append(f"- {k}: {' '.join(str(x) for x in v)}")
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    main()
