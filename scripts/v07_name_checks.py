#!/usr/bin/env python3.15t
"""V07 analyst-name checks (#255): every `sim:` evidence cell of the aw2 annotations points at one named check here.
Each check asserts a named meaning against tmp/stage/V07/V07_rtl.v (static) or a sim of it; a mutated expectation must FAIL.

Usage: python3.15t scripts/v07_name_checks.py [--only a,b] [--no-neg] [--list] [-j N]
  --list  prints `<RTL name>\t<check>` for every name a static check covers.
Sims use $V07_SIM_WORK (default tmp/sim/V07_namechk), one subdir per run; log tmp/logs/v07_name_checks.log.
"""
import argparse
import itertools
import os
import re
import subprocess
import sys
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import rtl_eval  # noqa: E402

REPO = HERE.parent
RTL = REPO / "tmp/stage/V07/V07_rtl.v"
HEAD_TB = REPO / "tmp/sim/V07_spireg/tb.v"
LOG = REPO / "tmp/logs/v07_name_checks.log"
WORK = REPO / (os.environ.get("V07_SIM_WORK") or "tmp/sim/V07_namechk")
CLK = 16000  # CLK_62M5_WB period in sim time units (ps)
START_PS = 5_000_000  # sim time after which SPI frames are in flight (head tb settles for 5 us)
CHECKS = {}  # name -> (func, family)
G = None  # rtl_eval.Graph, set in main
DECL = (set(), {})  # (declared names, bit-name -> vec[i]), set in main
RTL_TEXT = ""


def check(name, family):
    def deco(f):
        CHECKS[name] = (f, family)
        return f
    return deco


class R:
    """One result row: ident (RTL name covered), ok, message."""

    def __init__(self, ident, ok, msg):
        self.ident, self.ok, self.msg = ident, bool(ok), msg


# ---------------------------------------------------------------- RTL declarations (names -> sim expressions)
def decls():
    """Declared names, and `bits=` lists mapping a bit name to vec[i] (fsm / shift vectors)."""
    declared, bitmap = set(), {}
    for line in RTL_TEXT.splitlines():
        m = re.match(r"\s*(?:reg|wire|(?:input|output|inout)\s+wire)(?:\s+\[\d+:\d+\])?\s+([A-Za-z_]\w*)", line)
        if m:
            declared.add(m.group(1))
            b = re.search(r"\bbits=([\w,]+)", line)
            if b:
                for i, n in enumerate(b.group(1).split(",")):
                    bitmap[n] = f"{m.group(1)}[{i}]"
    return declared, bitmap


def ref(name):
    """Sim expression for a name: declared net, fsm bit, or concatenation of `name_<i>` bits (MSB first)."""
    declared, bitmap = DECL
    if name in declared:
        return f"dut.{name}"
    if name in bitmap:
        return f"dut.{bitmap[name]}"
    idx = {}
    for n in itertools.chain(declared, bitmap):
        m = re.fullmatch(re.escape(name) + r"_(\d+)", n)
        if m:
            idx[int(m.group(1))] = ref(n)
    if not idx:
        raise KeyError(f"{name}: not in RTL")
    return "{" + ",".join(idx[i] for i in sorted(idx, reverse=True)) + "}"


# ---------------------------------------------------------------- static helpers
def rand_env(leaves, rng):
    return {n: rng.getrandbits(1) for n in leaves}


def exhaust(w, fixed_ok, free):
    """Count assignments of `free` leaves where val(w) != expected(env); other leaves must be absent."""
    bad = 0
    for v in range(1 << len(free)):
        env = {n: (v >> i) & 1 for i, n in enumerate(free)}
        bad += G.val(w, env) != fixed_ok(env)
    return bad


# ================================================================ adc_peak_cmp
def pk_leaf(ch, kind, i):
    """Peak-hold bit leaf token as it appears in assigns (bits 3 and 7 live in fsm_ADC_<ch>_PK<kind>)."""
    n = f"ADC_{ch}_PK{kind}_{i}"
    if n in DECL[0]:
        return n
    return f"fsm_ADC_{ch}_PK{kind}[{DECL[1][n].split('[')[1].rstrip(']')}]"


@check("adc_peak_cmp", "adc")
def adc_peak_cmp(mut=False):
    out, rng = [], __import__("random").Random(7)
    for ch in "AB":
        for kind in ("MIN", "MAX"):
            tag = f"ADC_{ch}_{kind}"
            buf = lambda i: f"ADC_D{i}{ch}_buf"  # noqa: E731
            cap = lambda i: pk_leaf(ch, f"{'MIN' if kind == 'MIN' else 'MAX'}", i)  # noqa: E731
            # new min: held cap > buf; new max: buf > cap (unsigned); `mut` swaps the sense
            new_min = (kind == "MIN") != mut
            hyp = (lambda b, c: c > b) if new_min else (lambda b, c: b > c)
            new = f"{tag}_NEW"
            free = [buf(i) for i in range(8)] + [cap(i) for i in range(8)]
            extra = G.leaves(new) - set(free)
            bad = 0
            for b in range(256):
                for c in range(256):
                    env = {buf(i): (b >> i) & 1 for i in range(8)}
                    env.update({cap(i): (c >> i) & 1 for i in range(8)})
                    bad += G.val(new, env) != int(hyp(b, c))
            out.append(R(new, bad == 0 and not extra, f"{new} == unsigned {'cap>buf' if new_min else 'buf>cap'} over 65536 pairs, mismatches {bad}, stray leaves {sorted(extra)}"))
            ce = f"{tag}_CAP_CE"
            rb = sum(G.val(ce, e) != (e["REARM_PULSE_B"] | G.val(new, e)) for e in (rand_env(G.leaves(ce), rng) for _ in range(200)))
            out.append(R(ce, rb == 0, f"{ce} == REARM_PULSE_B | {new} over 200 random envs, mismatches {rb}"))
            # reset value and load source of each peak-hold bit (RTL always block)
            rst = 1 if kind == "MIN" else 0
            for i in range(8):
                n = f"ADC_{ch}_PK{kind}_{i}"
                if n not in DECL[0]:  # bit fused into fsm_ADC_<ch>_PK<kind>: checked as the cap operand of the exhaustive compare
                    out.append(R(n, bad == 0 and cap(i) in G.leaves(new), f"{n} is cap[{i}] ({cap(i)}) of {new}, whose exhaustive compare passes"))
                    continue
                pat = (rf"if \(REARM_PULSE\) {n} <= 1'b{rst};\s*else if \({ce}\) {n} <= ADC_D{i}{ch}_buf;")
                out.append(R(n, re.search(pat, RTL_TEXT), f"{n}: reset to {rst} on REARM_PULSE, else load ADC_D{i}{ch}_buf at {ce}"))
        # per-channel helper wires (slice compares, bit differences, update muxes)
        for kind in ("MIN", "MAX"):
            out += _adc_helpers(ch, kind, mut)
    return out


def _slice_match(tt, dep, cmpf, hi):
    """Find lo and forced consts for non-dep bits so tt == cmpf over bits [hi:lo]."""
    for lo in range(hi, -1, -1):
        missing = [(x, i) for i in range(lo, hi + 1) for x in "bc" if (x, i) not in dep]
        if len(missing) > 3:
            continue
        m = ((1 << (hi + 1)) - 1) & ~((1 << lo) - 1)
        for vals in itertools.product((0, 1), repeat=len(missing)):
            force = dict(zip(missing, vals))
            ok = True
            for (b, c), v in tt.items():
                bb, cc = b & m, c & m
                for (x, i), val in force.items():
                    if x == "b":
                        bb = (bb & ~(1 << i)) | (val << i)
                    else:
                        cc = (cc & ~(1 << i)) | (val << i)
                if v != int(cmpf(bb, cc)):
                    ok = False
                    break
            if ok:
                return lo, force
    return None


def _adc_helpers(ch, kind, mut):
    out = []
    pre = f"ADC_{ch}_PK{kind}_"
    buf = lambda i: f"ADC_D{i}{ch}_buf"  # noqa: E731
    cap = lambda i: pk_leaf(ch, kind, i)  # noqa: E731
    names = sorted(n for n in G.assigns if n.startswith(pre))
    for w in names:
        suf = w[len(pre):]
        L = G.leaves(w)
        bits = {}  # leaf -> ("b"|"c", i)
        for i in range(8):
            bits[buf(i)] = ("b", i)
            bits[cap(i)] = ("c", i)
        sup = sorted(L)
        if any(n not in bits for n in sup):
            continue  # not a pure buf/cap function (e.g. status wires): not this family
        m = re.fullmatch(r"(LT|GT)_(\d)(\d)", suf)
        if m:
            op, hi = m.group(1), int(m.group(2))
            if mut:
                op = "GT" if op == "LT" else "LT"
            tt = {}
            for v in range(1 << len(sup)):
                env = {n: (v >> k) & 1 for k, n in enumerate(sup)}
                b = sum(env.get(buf(i), 0) << i for i in range(8))
                c = sum(env.get(cap(i), 0) << i for i in range(8))
                tt[(b, c)] = G.val(w, env)
            dep = set()
            for k, n in enumerate(sup):
                if any(G.val(w, {x: ((v >> j) & 1) ^ (j == k) for j, x in enumerate(sup)}) != G.val(w, {x: (v >> j) & 1 for j, x in enumerate(sup)}) for v in range(1 << len(sup))):
                    dep.add(bits[n])
            f = (lambda b, c: b < c) if op == "LT" else (lambda b, c: b > c)
            r = _slice_match(tt, dep, f, hi)
            out.append(R(w, r, f"{w} == buf {'<' if op == 'LT' else '>'} cap over bits [{hi}:{r[0] if r else '?'}], other bits forced {r[1] if r else None}"))
            continue
        m = re.fullmatch(r"NE(\d)", suf)
        if m:
            i = int(m.group(1))
            bad = exhaust(w, lambda e: e[buf(i)] ^ e[cap(i)] ^ int(mut), sup)
            out.append(R(w, bad == 0, f"{w} == buf[{i}] ^ cap[{i}], mismatches {bad}"))
            continue
        if suf == "EQ65":
            bad = exhaust(w, lambda e: int(e[buf(6)] == e[cap(6)] and e[buf(5)] == e[cap(5)]) ^ int(mut), sup)
            out.append(R(w, bad == 0, f"{w} == (buf[6:5] == cap[6:5]), mismatches {bad}"))
    # SEL_UP / MUX_UP: x = ne6 | ne5 | (buf[4:2] == cap[4:2]); MUX_UP = x | ne7 (bits 1:0 not inputs)
    for w, with7 in ((pre + "SEL_UP", False), (pre + "MUX_UP", True)):
        if w not in G.assigns:
            continue
        free = [buf(i) for i in range(2, 8)] + [cap(i) for i in range(2, 8)]
        if G.leaves(w) - set(free):
            out.append(R(w, False, f"{w} depends on bits outside [7:2]"))
            continue

        def exp(e):
            ne = lambda i: e[buf(i)] != e[cap(i)]  # noqa: E731
            x = ne(6) or ne(5) or all(e[buf(i)] == e[cap(i)] for i in (2, 3, 4))
            return int((x or (ne(7) if with7 else False)) != mut)
        bad = exhaust(w, exp, free)
        out.append(R(w, bad == 0, f"{w} == ne6|ne5|(buf[4:2]==cap[4:2]){' | ne7' if with7 else ''} over 4096 combos, mismatches {bad}"))
    # 2-bit partial compares in ADC_<ch>_<MIN|MAX>_CMP_B10
    w = f"ADC_{ch}_{kind}_CMP_B10"
    if w in G.assigns:
        free = [buf(0), buf(1), cap(0), cap(1)]
        gt = (kind == "MIN") != mut
        bad = exhaust(w, lambda e: int((e[cap(0)] + 2 * e[cap(1)] > e[buf(0)] + 2 * e[buf(1)]) if gt else (e[buf(0)] + 2 * e[buf(1)] > e[cap(0)] + 2 * e[cap(1)])), free)
        out.append(R(w, bad == 0 and not (G.leaves(w) - set(free)), f"{w} == 2-bit {'cap>buf' if gt else 'buf>cap'}, mismatches {bad}"))
    return out


# ================================================================ wr_decode
def addr_set(w, pre, n):
    return [a for a in range(1 << n) if G.val(w, {f"{pre}{i}": (a >> i) & 1 for i in range(n)})]


@check("wr_decode", "decode")
def wr_decode(mut=False):
    out = []
    for w, a0 in {"TRIG_HYST_LO_WR_CE": 0x03, "AWG_AMPLITUDE_HI_WR_CE": 0x1D, "TIMEBASE_DIV_B0_WR_CE": 0x0F, "AWG_FREQ_B2_WR_CE": 0x1A}.items():
        s = addr_set(w, "SPI_WR_ADDR_", 8)
        out.append(R(w, s == [a0 + mut + k * 0x40 for k in range(4)], f"{w} true only for WR_ADDR[5:0]=={a0 + mut:#04x}; set {[hex(x) for x in s]}"))
    pred = {"SPI_WR_ADDR_LO2_IS3": lambda a: (a & 3) == 3, "SPI_WR_ADDR_LO2_NOT1": lambda a: (a & 3) != 1,
            "SPI_WR_ADDR_LO2_NOT2": lambda a: (a & 3) != 2, "SPI_WR_ADDR_MID2_IS3": lambda a: ((a >> 2) & 3) == 3,
            "SPI_WR_ADDR_MID2_IS2": lambda a: ((a >> 2) & 3) == 2, "SPI_WR_ADDR_A1_NOT_A3": lambda a: bool((a >> 1) & 1) and not (a >> 3) & 1,
            "SPI_WR_ADDR_HI_NZ": lambda a: ((a >> 4) & 3) != 0, "SPI_WR_ADDR_IN_0C_12": lambda a: (a & 0x1F) in range(0x0C, 0x13)}
    for w, f in pred.items():
        s = addr_set(w, "SPI_WR_ADDR_", 8)
        out.append(R(w, s == [a for a in range(256) if f(a) != (mut and a == 0)], f"{w} decode term matches the claimed predicate ({len(s)} of 256)"))
    s = [a for a in range(1 << 13) if G.val("SPI_BURST_ADDR_CLR", {f"SPI_BURST_ADDR_{i}": (a >> i) & 1 for i in range(13)})]
    out.append(R("SPI_BURST_ADDR_CLR", s == list(range(0x17FF + mut, 0x2000)), f"SPI_BURST_ADDR_CLR true exactly for SPI_BURST_ADDR >= {0x17FF + mut:#x}"))
    ok = all(G.val("SPI_REG_ADDR_LO2_IS0", {"SPI_REG_ADDR[0]": a & 1, "SPI_REG_ADDR[1]": a >> 1}) == int(a == mut) for a in range(4))
    out.append(R("SPI_REG_ADDR_LO2_IS0", ok, f"SPI_REG_ADDR_LO2_IS0 true only for REG_ADDR[1:0]=={mut}"))
    return out


@check("hdr_cnt_msb", "decode")
def hdr_cnt_msb(mut=False):
    """SPI_BURST_HDR_CNT_2 is bit 2 of the saturating burst-header counter: D = q ^ (b0 & b1), CE gated by ~(b0 & b1) & ~q => stays 0 (#258)."""
    rtl_d = "SPI_BURST_HDR_CNT_2 <= SPI_BURST_HDR_CNT_2 ^ fsm_SPI_BURST_HDR_CNT[0] & fsm_SPI_BURST_HDR_CNT[1];" in RTL_TEXT
    bad, n = 0, 0
    for v in range(1 << 6):
        b0, b1, q, dp, ack, cb = ((v >> i) & 1 for i in range(6))
        is3 = (b0 & b1) ^ int(mut)  # mutation: counter-terminal term inverted in the CE LUT
        env = {"SPI_RXRD_ADR_ACK": 0, "SPI_BURST_HDR_CNT_IS3": is3, "SPI_BURST_HDR_CNT_2": q, "SPI_RXRD_DAT_PEND": dp, "WB_ACK": ack, "SPI_CMD_BURST": cb}
        ce = G.val("SPI_BURST_HDR_CNT_2_CE", env)
        nxt = (q ^ (b0 & b1)) if ce else q
        bad += q == 0 and nxt == 1
        n += q == 0
    return [R("SPI_BURST_HDR_CNT_2", rtl_d and bad == 0 and n > 0, f"from q=0 the CE/D logic never sets bit 2 over {n} states ({bad} violations); D = q ^ (b0&b1) in RTL: {rtl_d}")]


# ================================================================ cap_fsm
@check("cap_fsm", "fsm")
def cap_fsm(mut=False):
    import random
    rng = random.Random(7)
    out = []

    def states(w, extra=None):
        res = []
        for s in range(8):
            vals = set()
            for _ in range(16):
                env = rand_env(G.leaves(w), rng)
                env.update({f"fsm_CAP_FSM[{i}]": (s >> i) & 1 for i in range(3)})
                vals.add(G.val(w, env))
            res.append(vals)
        return [s for s, v in enumerate(res) if v == {1}], all(len(v) == 1 for v in res)
    for w, exp in (("CAP_STATE_POSTFILL", [2 + mut]), ("CAP_STATE_IDLE_DEC", [0 + mut]), ("CAP_FSM_REACHABLE", [0, 1, 2, 5, 7] if not mut else [0, 1, 2, 5, 6])):
        s, det = states(w)
        out.append(R(w, s == exp and det, f"{w} true exactly for fsm_CAP_FSM in {exp}, got {s}"))
    w = "CAP_TRIG_ACCEPT"
    bad = 0
    for _ in range(300):
        e = rand_env(G.leaves(w), rng)
        bad += G.val(w, e) != ((e["fsm_CAP_FSM[1]"] & (e["TRIG_FORCE_LATCH"] | e["TRIG_EVENT"])) ^ int(mut))
    out.append(R(w, bad == 0, f"{w} == fsm_CAP_FSM[1] & (TRIG_FORCE_LATCH | TRIG_EVENT), mismatches {bad}"))
    return out


# ================================================================ read_mux
def _passes(w, addr, rng, trials=24):
    """Which leaf (or constant) the read-mux wire passes for REG_ADDR == addr."""
    L = sorted(G.leaves(w))
    cand, consts = None, set()
    for _ in range(trials):
        env = {n: rng.getrandbits(1) for n in L}
        for i in range(4):
            env[f"SPI_REG_ADDR[{i}]"] = (addr >> i) & 1
        v = G.val(w, env)
        eq = {n for n in L if not n.startswith("SPI_REG_ADDR") and env[n] == v}
        cand = eq if cand is None else cand & eq
        consts.add(v)
    if consts == {0}:
        return 0
    if consts == {1}:
        return 1
    return sorted(cand)[0] if cand and len(cand) == 1 else (sorted(cand) if cand else "?")


def _pk(ch, kind, i):
    return f"ADC_{ch}_PK{kind}_{i}_SYNC2"


@check("read_mux", "mux")
def read_mux(mut=False):
    import random
    rng = random.Random(7)
    out = []
    A = lambda a, b, c, d: {0: a, 1: b, 2: c, 3: d}  # noqa: E731
    ta = lambda lo: [f"TRIG_ADDR_{k}_SYNC2" for k in lo]  # noqa: E731
    ring = lambda k: f"RING_WADDR_D1_{k}_SYNC2"  # noqa: E731
    claims = {
        "SPI_RD_B0_ADDR0_3": A("TRIGGERED_SYNC2", "TRIG_ADDR_0_SYNC2", "TRIG_ADDR_8_SYNC2", ring(0)),
        "SPI_RD_B1_ADDR0_3": A("CAP_IDLE_SYNC2", "TRIG_ADDR_1_SYNC2", "TRIG_ADDR_9_SYNC2", ring(1)),
        "SPI_RD_B2_ADDR0_3": A("CAP_PHASE_0_SYNC2", "TRIG_ADDR_2_SYNC2", "TRIG_ADDR_10_SYNC2", ring(2)),
        "SPI_RD_B3_ADDR0_3": A("CAP_PHASE_1_SYNC2", "TRIG_ADDR_3_SYNC2", "TRIG_ADDR_11_SYNC2", ring(3)),
        "SPI_RD_B6_ADDR0_3": A("DAC_PD_RB", "TRIG_ADDR_6_SYNC2", 0, ring(6)),
    }
    claims["SPI_RD_B0_ADDR0_7"] = {**claims["SPI_RD_B0_ADDR0_3"], 4: ring(8), 5: 0, 6: 0, 7: 1}
    claims["SPI_RD_B1_ADDR0_7"] = {**claims["SPI_RD_B1_ADDR0_3"], 4: ring(9), 5: 1, 6: 0, 7: 0}
    claims["SPI_RD_B2_ADDR0_7"] = {**claims["SPI_RD_B2_ADDR0_3"], 4: ring(10), 5: 0, 6: 0, 7: 0}
    claims["SPI_RD_B3_ADDR0_7"] = {**claims["SPI_RD_B3_ADDR0_3"], 4: ring(11), 5: 0, 6: 0, 7: 0}
    claims["SPI_RD_B4_EVEN"] = {0: "CAP_IDLE_COPY_SYNC2", 2: 0, 4: 0, 6: 0, 8: 0, 0xA: 1, 0xC: _pk("A", "MAX", 4), 0xE: _pk("B", "MAX", 4)}
    claims["SPI_RD_B4_ODD"] = {1: "TRIG_ADDR_4_SYNC2", 3: ring(4), 5: 0, 7: 0, 9: 1, 0xB: 0, 0xD: _pk("A", "MIN", 4), 0xF: _pk("B", "MIN", 4)}
    claims["SPI_RD_B5_EVEN"] = {0: "RING_WRAPPED_SYNC2", 2: 0, 4: 0, 6: 0, 8: 0, 0xA: 1, 0xC: _pk("A", "MAX", 5), 0xE: _pk("B", "MAX", 5)}
    claims["SPI_RD_B5_ODD"] = {1: "TRIG_ADDR_5_SYNC2", 3: ring(5), 5: 0, 7: 0, 9: 0, 0xB: 0, 0xD: _pk("A", "MIN", 5), 0xF: _pk("B", "MIN", 5)}
    claims["SPI_RD_B6_ADCZ"] = {8: 0, 9: 0, 0xA: 0, 0xB: 0, 0xC: _pk("A", "MAX", 6), 0xD: _pk("A", "MIN", 6), 0xE: _pk("B", "MAX", 6), 0xF: _pk("B", "MIN", 6)}
    if mut:
        k = "SPI_RD_B0_ADDR0_3"
        claims[k] = {**claims[k], 1: claims[k][2], 2: claims[k][1]}  # swapped sources
    for w, table in claims.items():
        got = {a: _passes(w, a, rng) for a in table}
        bad = {a: (got[a], table[a]) for a in table if got[a] != table[a]}
        out.append(R(w, not bad, f"{w} read mux sources {len(table)} addresses " + (f"MISMATCH {bad}" if bad else "match")))
    # ADC_ZERO bit k: REG_ADDR 0xC..0xF pass PKMAX_A, PKMIN_A, PKMAX_B, PKMIN_B bit k
    order = [("A", "MAX"), ("A", "MIN"), ("B", "MAX"), ("B", "MIN")]
    for k in (0, 1, 2, 3, 7):
        w = f"SPI_RD_B{k}_ADCZ"
        got = [_passes(w, 0xC + j, rng) for j in range(4)]
        exp = [_pk(c, kd, k) for c, kd in (order[::-1] if mut else order)]
        out.append(R(w, got == exp, f"{w}: REG_ADDR 0xC..0xF pass {got}, expected {exp}"))
    return out


# ================================================================ cmd_terms
@check("cmd_terms", "terms")
def cmd_terms(mut=False):
    import random
    rng = random.Random(7)

    def fn(w, f):
        bad = 0
        for _ in range(400):
            e = rand_env(G.leaves(w), rng)
            bad += G.val(w, e) != (int(f(e)) ^ int(mut))
        return bad
    out = []
    cmd = lambda e, hi: all(e[f"SPI_CMD_{i}"] == ((hi >> (i - 4)) & 1) for i in (4, 5, 6, 7))  # noqa: E731
    for w, f, d in (
        ("RING_WADDR_CE", lambda e: e["REARM_PULSE_B"] | (e["shift_RING_WE_PIPE_0[0]"] & e["RING_WR_STROBE_D1"]), "REARM_PULSE_B | RING_WE_PIPE_0[0] & RING_WR_STROBE_D1"),
        ("SPI_WR_STROBE", lambda e: e["SPI_RXB_VALID_D1"] & e["SPI_IS_WRITE"] & cmd(e, 0xA), "RXB_VALID_D1 & IS_WRITE & SPI_CMD[7:4]==0xA"),
        ("SPI_CMD_IS_CTRL_D", lambda e: cmd(e, 0xC), "SPI_CMD[7:4]==0xC"),
        ("SER595_START_EDGE", lambda e: e["shift_SPI_WR_SEL_REG01_SYNC2[0]"] & (1 - e["shift_SPI_WR_SEL_REG01_SYNC2[2]"]), "rising edge of synchronised REG01 write"),
    ):
        out.append(R(w, fn(w, f) == 0, f"{w} == {d}"))
    return out


# ================================================================ sims
_counter = itertools.count()
_lock = threading.Lock()
_cache = {}


def _uniq(tag):
    with _lock:
        return WORK / f"{tag}_{next(_counter)}"


def run_worker(mode, args, env_extra=None, tag="ctrl"):
    """Run scripts/v07_ctrl_trace.py main() with a patch (mode) in a subprocess; return sim.out text."""
    key = (mode, tuple(args), tuple(sorted((env_extra or {}).items())))
    with _lock:
        fut = _cache.get(key)
        mine = fut is None
        if mine:
            fut = _cache[key] = Future()
    if mine:
        work = _uniq(tag)
        env = {**os.environ, "V07_SIM_WORK": str(work), **(env_extra or {})}
        if "STEP" not in (env_extra or {}):
            env.pop("STEP", None)
        subprocess.run(["python3.15t", str(HERE / "v07_name_checks.py"), "--_worker", mode, "--", *args], env=env, cwd=REPO,
                       capture_output=True, text=True)
        f = work / "sim.out"
        fut.set_result(f.read_text() if f.exists() else "")
    return fut.result()


def _worker(mode, args):
    import v07_ctrl_trace as t
    orig_build, orig_read = t.build_tb, t.read16
    if mode in ("early", "step"):
        step = os.environ.get("STEP")
        def build(*a, **k):
            s = orig_build(*a, **k).replace('if (cfg_done) $display("PROBE', 'if (1) $display("PROBE')  # log from t=0
            return s.replace("adc_ramp = 8'h90", f"adc_ramp = 8'h{step}") if step else s
        t.build_tb = build
    if mode == "snap":
        buses = {"TRIG_ADDR": "TRIG_ADDR", "WADDR_D1": "RING_WADDR_D1", "WADDR_D2": "RING_WADDR_D2", "WADDR": "RING_WADDR"}
        def read16(reg, tag):
            s = orig_read(reg, tag)
            for k, stem in buses.items():
                s += f' $display("SNAP {tag} {k}=%04h", {{4\'b0,{ref(stem)}}});'
            return s
        t.read16 = read16
    sys.argv = ["v07_ctrl_trace", *args]
    try:
        t.main()
    except SystemExit:
        pass


@check("ring_ptrs", "ctrl")
def ring_ptrs(mut=False):
    out = run_worker("snap", ["--div", "4", "--ptrs"], tag="ptrs")
    ptr = {m.group(1): (int(m.group(2), 16), int(m.group(3))) for m in re.finditer(r"^PTR (\w+)=([0-9a-fA-F]{4}) sm=\w+ wa=(\d+)", out, re.M)}
    snap = {(m.group(1), m.group(2)): int(m.group(3), 16) for m in re.finditer(r"^SNAP (\w+) (\w+)=([0-9a-fA-F]{4})", out, re.M)}
    r = []
    if "trig" not in ptr or "end" not in ptr:
        return [R("TRIG_ADDR_0", False, "no PTR lines in sim output")]
    off = 1 if mut else 0
    r.append(R("TRIG_ADDR_0", snap.get(("trig", "TRIG_ADDR")) == ptr["trig"][0] + off, f"SNAP TRIG_ADDR {snap.get(('trig', 'TRIG_ADDR'))} == REG01 readback {ptr['trig'][0]:#06x}"))
    for k in ("WADDR_D1", "WADDR_D2", "WADDR"):
        v = snap.get(("end", k))
        r.append(R({"WADDR_D1": "RING_WADDR_D1_0", "WADDR_D2": "RING_WADDR_D2_0", "WADDR": "RING_WADDR_0"}[k], v == ptr["end"][0] + off, f"SNAP {k} {v} == REG03 readback {ptr['end'][0]:#06x}"))
    r.append(R("RING_WADDR_0", ptr["end"][0] == ptr["end"][1] + off, f"REG03 readback {ptr['end'][0]:#06x} == ring wa {ptr['end'][1]} (ctrl_trace wa bus)"))
    r.append(R("TRIG_ADDR_LATCH_0", ptr["trig"][0] != ptr["end"][0] and ptr["trig"][0] != 0, "trigger snapshot is distinct from end address and non-zero"))
    return r


def probe_events(out):
    ev = {}
    for m in re.finditer(r"^PROBE t=(\d+) (\S+)=(\S+)", out, re.M):
        ev.setdefault(m.group(2), []).append((int(m.group(1)), int(m.group(3), 16) if re.fullmatch(r"[0-9a-fA-F]+", m.group(3)) else -1))
    return ev


def val_at(ev, name, t, default=None):
    v = default
    for tt, x in ev.get(name, []):
        if tt <= t:
            v = x
        else:
            break
    return v


@check("trig_window", "ctrl")
def trig_window(mut=False):
    lo, ce, hi = 0x76, 0x80, 0x8A  # REG03 window written by v07_ctrl_trace cfg
    probes = ",".join(["TRIG_GE_LO", "TRIG_GE_CENTER", "TRIG_GE_HI", "TRIG_EVENT", "fsm_TRIG_HYST_FSM"] + [f"TRIG_SAMPLE_{i}" for i in range(8)])
    steps = ["78", "85", "90", "a5"]
    with ThreadPoolExecutor(len(steps)) as ex:
        outs = list(ex.map(lambda s: run_worker("step", ["--div", "4", "--probe", probes], {"STEP": s}, "step"), steps))
    r = []
    fsm_exp = {0x78: 0, 0x85: 3, 0x90: 1, 0xA5: 1}  # observed state after the step, deterministic for the lifted FSM
    for s, o in zip(steps, outs):
        ev, v = probe_events(o), int(s, 16)
        fin = lambda n: val_at(ev, n, 1 << 62, 0)  # noqa: E731
        want = [int(v >= lo), int(v >= ce), int(v >= hi)] if not mut else [int(v >= hi), int(v >= ce), int(v >= lo)]
        got = [fin("TRIG_GE_LO"), fin("TRIG_GE_CENTER"), fin("TRIG_GE_HI")]
        for n, g, w in zip(("TRIG_GE_LO", "TRIG_GE_CENTER", "TRIG_GE_HI"), got, want):
            r.append(R(n, g == w, f"STEP={s}: {n}={g} expected {w} (sample {v:#04x} vs window {lo:#04x}/{ce:#04x}/{hi:#04x})"))
        if s == "a5":
            for i in range(8):
                r.append(R(f"TRIG_SAMPLE_{i}", fin(f"TRIG_SAMPLE_{i}") == ((v >> i) & 1) ^ int(mut), f"STEP=a5: TRIG_SAMPLE_{i} == sample bit {i}"))
        t_step = max((t for n in ev for t, _ in ev[n] if n.startswith("TRIG_SAMPLE_")), default=0)  # step lands when the sample bits move
        fired = any(x == 1 and t >= t_step for t, x in ev.get("TRIG_EVENT", []))
        r.append(R("TRIG_GE_CENTER", fired == (v >= ce), f"STEP={s}: TRIG_EVENT after the step {fired}, expected {v >= ce}"))
        f = fin("fsm_TRIG_HYST_FSM")
        for n in ("TRIG_HYST_FSM_0", "TRIG_HYST_FSM_1"):
            r.append(R(n, f == fsm_exp[v] + int(mut), f"STEP={s}: fsm_TRIG_HYST_FSM={f}, expected {fsm_exp[v] + int(mut)}"))
    return r


@check("ser595_shift", "ctrl")
def ser595_shift(mut=False):
    probes = "SER595_START_0,SER595_IDLE,SER595_ACTIVE,SER595_DONE,U7_SHIFT_SEL,U1_SHIFT_SEL,U7_RCLK_n851,U1_RCLK_n854,U7_SRCLK_n752"
    ev = probe_events(run_worker("early", ["--div", "4", "--probe", probes], tag="ser595"))
    starts = [t for t, x in ev.get("SER595_START_0", []) if x == 1 and t >= START_PS]
    dones = [t for t, x in ev.get("SER595_DONE", []) if x == 1 and t >= START_PS]
    r = []
    if len(starts) < 2 or len(dones) < 2:
        return [R("SER595_DONE", False, f"expected >=2 shifts after cfg start, starts {len(starts)} dones {len(dones)}")]
    sel_seen = set()
    for t0, td in zip(starts, dones):
        mid = (t0 + td) // 2
        rises = sum(1 for t, x in ev.get("U7_SRCLK_n752", []) if t0 < t <= td and x == 1)
        sel = "U7" if val_at(ev, "U7_SHIFT_SEL", t0) == 1 else "U1" if val_at(ev, "U1_SHIFT_SEL", t0) == 1 else "?"
        sel_seen.add(sel)
        rc = {"U7": "U7_RCLK_n851", "U1": "U1_RCLK_n854"}
        other = {"U7": "U1_RCLK_n854", "U1": "U7_RCLK_n851"}
        ok_rclk = sel in rc and val_at(ev, rc[sel], mid, 1) == 0 and val_at(ev, rc[sel], td + 2 * CLK, 1) == 1 and val_at(ev, other[sel], mid, 1) == 1
        ok_state = val_at(ev, "SER595_IDLE", mid) == 0 and val_at(ev, "SER595_ACTIVE", mid) == 1 and val_at(ev, "SER595_IDLE", td + 2 * CLK) == 1 and val_at(ev, "SER595_ACTIVE", td + 2 * CLK) == 0
        r.append(R("SER595_DONE", rises == 8 + int(mut) and ok_rclk and ok_state, f"shift@{t0}: {rises} SRCLK rises (expect {8 + int(mut)}), {sel} RCLK low during shift and high after, other RCLK high, IDLE/ACTIVE swap {ok_state}"))
    r.append(R("U1_SHIFT_SEL", sel_seen == {"U7", "U1"}, f"shift selects seen after cfg start: {sorted(sel_seen)} (REG00 -> U7, REG01 -> U1)"))
    return r


# ---------------------------------------------------------------- SPI-domain frame sim (port of the scratch SPI-domain verifier)
def sim_frames(frames, names, tail_ns=3000, gap_ns=3000):
    """Drive SPI frames through the full RTL; return (signals{name:[(t,val)]}, wb[(t,kind,adr,data)], frame_starts[(t,frame)])."""
    key = (tuple(frames), tuple(names), tail_ns)
    with _lock:
        fut = _cache.get(key)
        mine = fut is None
        if mine:
            fut = _cache[key] = Future()
    if not mine:
        return fut.result()
    try:
        fut.set_result(_sim_frames(frames, names, tail_ns, gap_ns))
    except BaseException as e:  # noqa: BLE001
        fut.set_exception(e)
    return fut.result()


def _sim_frames(frames, names, tail_ns, gap_ns):
    import heavy_guard, sim_no_ip, toolchain  # noqa: E401
    work = _uniq("spi")
    work.mkdir(parents=True, exist_ok=True)
    s = HEAD_TB.read_text()
    head = s[:s.index("    initial begin\n        $dumpfile")]
    head = head.replace("always @(posedge XTAL_IN) adc_ramp <= adc_ramp + 8'd1;", "")
    head = re.sub(r"always @\* (ADC_D(\d)([AB])) = adc_ramp\[\d\];", "", head)
    tasks = "\n".join(re.findall(r"^    task spi_\w+.*?endtask$", s, re.M | re.S))
    pr = "    reg started = 0;\n"
    for n in names:
        e = ref(n)
        pr += (f"    reg [31:0] v_{n} = 32'hx; always @(posedge dut.CLK_62M5_WB) if (started) begin v_{n} <= {e}; "
               f"if ({e} !== v_{n}) $display(\"P t=%0t {n}=%0h\", $realtime, {e}); end\n")
    stim = ""
    for i, f in enumerate(frames):
        bs = [int(b, 16) for b in f.split(":")]
        stim += f'      $display("F start {i} {f} t=%0t", $realtime); started = 1;\n'
        stim += "      spi_begin; " + " ".join(f"spi_byte(8'h{b:02x});" for b in bs) + " spi_end;\n"
        stim += f"      #{gap_ns};\n"
    (work / "tb.v").write_text(f"{head}\n{pr}{tasks}\n    initial begin\n      #5000;\n{stim}      #{tail_ns}; $finish;\n    end\nendmodule\n")
    (work / "rtl.v").write_text(RTL_TEXT[:RTL_TEXT.index("\nendmodule\n") + 11])
    log = sim_no_ip.setup_logging()
    vlib = Path(toolchain.diamond_root()) / "cae_library/simulation/verilog/machxo2"
    r = heavy_guard.guarded(["iverilog", "-g2012", "-y", str(vlib), "-Y", ".v", "-o", str(work / "sim.vvp"), "-s", "aw2_tb", str(work / "rtl.v"),
                             str(REPO / "scripts/efb_open_model.v"), str(REPO / "scripts/pll_model.v"), str(work / "tb.v")], "iverilog", log)
    if r.returncode != 0:
        raise RuntimeError(f"compile failed: {(r.stderr or r.stdout)[-1500:]}")
    run_us = 5 + len(frames) * (gap_ns / 1000 + 20) + tail_ns / 1000
    out = sim_no_ip.run_vvp(work / "sim.vvp", work, run_us, log)
    if out is None:
        raise RuntimeError("vvp timed out")
    sig, wb, fr = {}, [], []
    for ln in out.splitlines():
        m = re.match(r"P t=(\d+) (\S+)=(\S+)", ln)
        if m:
            sig.setdefault(m.group(2), []).append((int(m.group(1)), int(m.group(3), 16) if re.fullmatch(r"[0-9a-fA-F]+", m.group(3)) else -1))
        m = re.match(r"WB t=(\d+) (RD|WR|PLL WR|PLL RD) a=(\w+) d=(\w+)", ln)
        if m:
            wb.append((int(m.group(1)), m.group(2), int(m.group(3), 16), m.group(4)))
        m = re.match(r"F start (\d+) (\S+) t=(\d+)", ln)
        if m:
            fr.append((int(m.group(3)), m.group(2)))
    return sig, wb, fr


def vals(sig, n):
    return [x for _, x in sig.get(n, [])]


def at(sig, n, t):
    return val_at(sig, n, t)


def edges(sig, n, v):
    s = sig.get(n, [])
    return [t for (t, x), (_, x0) in zip(s[1:], s[:-1]) if x == v and x0 != v]


SPI = {}  # check name -> (func, [idents]); filled by spi()


def spi(cid, idents):
    def deco(f):
        name = "spi_" + cid.lower()
        SPI[name] = idents
        CHECKS[name] = (lambda mut=False, f=f: [R(i, ok, msg) for i, ok, msg in f(mut)], "spi")
        return f
    return deco


def one(ident, ok, msg):
    return [(ident, ok, msg)]


@spi("wb", ["WB_ADR_0", "WB_DAT_0", "WB_STB", "WB_WE"])
def c_wb(mut):
    sig, wb, _ = sim_frames(["a0:05:a0:ff:ff", "c8:07:09", "a8:0e:0c"], ["WB_ADR", "WB_DAT", "WB_STB", "WB_WE"])
    bad, n = 0, 0
    for t, kind, a, d in wb:
        if t < START_PS:
            continue
        n += 1
        bad += at(sig, "WB_ADR", t) != a + mut
        wr = kind in ("WR", "PLL WR")
        bad += wr and "x" not in d.lower() and at(sig, "WB_DAT", t) != int(d, 16)
        bad += (at(sig, "WB_WE", t) == 1) != wr
        bad += at(sig, "WB_STB", t) != 1
    return one("WB_ADR_0", n > 40 and bad == 0, f"{n} WB cycles vs WB_ADR/WB_DAT/WB_WE/WB_STB, mismatches {bad}")


@spi("ctrl", ["SPI_CTRL_ADR_0", "SPI_CTRL_DATA_0"])
def c_ctrl(mut):
    sig, wb, _ = sim_frames(["c8:58:a7"], ["SPI_CTRL_ADR", "SPI_CTRL_DATA", "WB_ADR_NEXT", "WB_DAT_NEXT"])
    ok = vals(sig, "SPI_CTRL_ADR")[-1:] == [0x58 + mut] and vals(sig, "SPI_CTRL_DATA")[-1:] == [0xA7]
    w = [(a, d) for t, k, a, d in wb if k == "WR" and a == 0x58 and t > START_PS]
    return one("SPI_CTRL_ADR_0", ok and w and w[0][1] == "a7", f"C8 58 A7: CTRL_ADR {vals(sig, 'SPI_CTRL_ADR')[-1:]} CTRL_DATA {vals(sig, 'SPI_CTRL_DATA')[-1:]} WB WR(a=58) {w[:2]}")


@spi("rxb", ["SPI_RXB_0", "SPI_RXB_DUP_0", "SPI_RXB_PREV_0"])
def c_rxb(mut):
    sig, _, _ = sim_frames(["a8:0e:0c:33"], ["SPI_RXB", "SPI_RXB_DUP", "SPI_RXB_PREV"])
    v1, v2, v3 = vals(sig, "SPI_RXB"), vals(sig, "SPI_RXB_DUP"), vals(sig, "SPI_RXB_PREV")
    return one("SPI_RXB_0", v1 == [0, 0x0C, 0x33 + mut] and v2 == v1 and v3 == [0, 0x0C], f"RXB {[hex(x) for x in v1]} DUP==RXB {v2 == v1} PREV {[hex(x) for x in v3]}")


@spi("wrreg", ["SPI_WR_DATA_0", "SPI_WR_ADDR_0", "TIMEBASE_DIV_B1_0", "TIMEBASE_DIV_B2_0", "AWG_FREQ_B1_0", "AWG_FREQ_B2_0", "AWG_FREQ_B3_0"])
def c_wrreg(mut):
    names = ["SPI_WR_DATA", "SPI_WR_ADDR", "TIMEBASE_DIV_B1", "TIMEBASE_DIV_B2", "AWG_FREQ_B1", "AWG_FREQ_B2", "AWG_FREQ_B3"]
    sig, _, _ = sim_frames(["a8:0f:11:22:33:44", "a8:18:55:66:77:88"], names)
    ok = (vals(sig, "TIMEBASE_DIV_B1")[-1] == 0x22 + mut and vals(sig, "TIMEBASE_DIV_B2")[-1] == 0x33 and vals(sig, "AWG_FREQ_B1")[-1] == 0x66
          and vals(sig, "AWG_FREQ_B2")[-1] == 0x77 and vals(sig, "AWG_FREQ_B3")[-1] == 0x88)
    wa = [x for x in vals(sig, "SPI_WR_ADDR") if x in (0x0F, 0x10, 0x11, 0x12, 0x18, 0x19, 0x1A, 0x1B)]
    ok &= {0x11, 0x22, 0x33, 0x44, 0x55, 0x66, 0x77, 0x88} <= set(vals(sig, "SPI_WR_DATA"))
    return one("SPI_WR_ADDR_0", ok and wa == [0x0F, 0x10, 0x11, 0x12, 0x18, 0x19, 0x1A, 0x1B], f"B1/B2 {[hex(vals(sig, k)[-1]) for k in names[2:]]} WR_ADDR seq {[hex(x) for x in wa]}")


@spi("wrsel01", ["SPI_WR_SEL_REG00", "SPI_WR_SEL_REG01", "SPI_WR_SEL_REG12"])
def c_wrsel(mut):
    # REG00/01: LSR = ~nCS (LSRMUX INV, #258) -> select held 0 in-frame, latches last WR_ADDR once CS rises
    sig, _, fr = sim_frames(["a8:00:01", "a8:01:01", "a8:12:01", "a8:05:01"], ["SPI_WR_SEL_REG00", "SPI_WR_SEL_REG01", "SPI_WR_SEL_REG12", "SPI_WR_ADDR", "FPGA_nCS"])
    bad, cnt, gap = {0: 0, 1: 0, 0x12: 0}, 0, 0
    starts = [ft for ft, _f in fr]
    for i, ft in enumerate(starts):
        end = starts[i + 1] if i + 1 < len(starts) else ft + 400 * CLK
        for k in range(10, int((end - ft) // CLK) - 2):
            t = ft + k * CLK
            a, ncs = at(sig, "SPI_WR_ADDR", t), at(sig, "FPGA_nCS", t)
            for key, nm in ((0, "SPI_WR_SEL_REG00"), (1, "SPI_WR_SEL_REG01"), (0x12, "SPI_WR_SEL_REG12")):
                want = (a == key + mut) and (key == 0x12 or ncs == 1)
                bad[key] += (at(sig, nm, t + CLK) == 1) != want
            cnt += 1
            gap += ncs == 1
    return one("SPI_WR_SEL_REG01", cnt > 500 and gap > 50 and sum(bad.values()) == 0,
               f"REG12 == (WR_ADDR==k); REG00/01 == nCS & (WR_ADDR==k) at {cnt} samples ({gap} CS-high), mismatches {bad}")


@spi("regaddr", ["SPI_REG_ADDR_LO2_IS0"])
def c_regaddr(mut):
    sig, _, _ = sim_frames(["a0:05:a0:ff:ff:ff"], ["SPI_REG_ADDR", "SPI_BYTE_CNT"])
    ra = vals(sig, "SPI_REG_ADDR")
    return one("SPI_REG_ADDR_LO2_IS0", [x for x in ra if 4 < x < 12][:5] == [5, 6, 7, 8, 9 + mut], f"REG_ADDR {ra[:8]}")


def _cmd(cmd, mut):
    sig, _, _ = sim_frames([f"{cmd:02x}:00:00"], ["SPI_CMD", "SPI_CMD_IS_CTRL", "AWG_TBL_WR_SEL", "SPI_CMD_BURST", "SPI_IS_WRITE"])
    c = vals(sig, "SPI_CMD")
    ok = (cmd >> 2) in c and (vals(sig, "SPI_CMD_IS_CTRL").count(1) >= 1) == (cmd == 0xC8) and (vals(sig, "AWG_TBL_WR_SEL").count(1) >= 1) == (cmd == 0x50)
    ok &= (1 in vals(sig, "SPI_CMD_BURST")) == (cmd == 0xA4) and (1 in vals(sig, "SPI_IS_WRITE")) == (cmd in (0xA8, 0xC8))
    ok = ok and not mut
    return ok, f"cmd {cmd:02x}: SPI_CMD {[hex(x) for x in c[-2:]]} IS_CTRL {1 in vals(sig, 'SPI_CMD_IS_CTRL')} AWG_SEL {1 in vals(sig, 'AWG_TBL_WR_SEL')} BURST {1 in vals(sig, 'SPI_CMD_BURST')} IS_WRITE {1 in vals(sig, 'SPI_IS_WRITE')}"


for _c in (0xA0, 0xA4, 0xA8, 0xC8, 0x50):
    spi(f"cmd_{_c:02x}", ["SPI_CMD_IS_CTRL" if _c == 0xC8 else "SPI_CMD_BURST" if _c == 0xA4 else "SPI_IS_WRITE"] + (["AWG_TBL_WR_SEL"] if _c == 0x50 else []))(
        lambda mut, _c=_c: one("SPI_CMD_2", *_cmd(_c, mut)))


@spi("burst", ["SPI_BURST_LO_0", "SPI_BURST_HI_0", "SPI_BURST_ADDR_0", "SPI_BURST_HDR_CNT_0", "SPI_BURST_HDR_CNT_1"])
def c_burst(mut):
    sig, _, _ = sim_frames(["a4:01:34:12:a4:01:ff:ff:ff:ff"], ["SPI_BURST_LO", "SPI_BURST_HI", "SPI_BURST_ADDR", "SPI_BURST_HDR_CNT_0", "SPI_BURST_HDR_CNT_1"])
    ba = vals(sig, "SPI_BURST_ADDR")
    ts = sorted({t for t, _ in sig.get("SPI_BURST_HDR_CNT_0", [])} | {t for t, _ in sig.get("SPI_BURST_HDR_CNT_1", [])})
    hdr = [(at(sig, "SPI_BURST_HDR_CNT_1", t) or 0) * 2 + (at(sig, "SPI_BURST_HDR_CNT_0", t) or 0) for t in ts]
    ok = bool(hdr) and 0x34 in vals(sig, "SPI_BURST_LO") and 0x12 in vals(sig, "SPI_BURST_HI") and 0x1234 + 16 * mut in ba and 0x1235 in ba and 0x1236 in ba and hdr[-4:] == [0, 1, 2, 3]
    return one("SPI_BURST_ADDR_0", ok, f"LO {[hex(x) for x in vals(sig, 'SPI_BURST_LO')]} HI {[hex(x) for x in vals(sig, 'SPI_BURST_HI')]} ADDR {[hex(x) for x in ba[:4]]} hdr {hdr}")


@spi("burst12", ["SPI_BURST_ADDR_12", "SPI_BURST_ADDR_12_D1", "SPI_BURST_ADDR_12_D2"])
def c_burst12(mut):
    sig, _, _ = sim_frames(["a4:01:34:12:a4:01:ff:ff:ff:ff"], ["SPI_BURST_ADDR", "SPI_BURST_ADDR_12_D1", "SPI_BURST_ADDR_12_D2"])
    d1 = [t for t, x in sig["SPI_BURST_ADDR_12_D1"] if x == 1]
    d2 = [t for t, x in sig["SPI_BURST_ADDR_12_D2"] if x == 1]
    a12 = [t for t, x in sig["SPI_BURST_ADDR"] if x & 0x1000]
    return one("SPI_BURST_ADDR_12_D1", a12 and d1 and d2 and d1[0] - a12[0] == CLK + mut and d2[0] - d1[0] == CLK, f"ADDR[12] at {a12[:1]} D1 {d1[:1]} D2 {d2[:1]}")


@spi("awg", ["AWG_TBL_WDATA_0", "AWG_TBL_WADDR_0"])
def c_awg(mut):
    sig, _, _ = sim_frames(["50:00:12:34:56:78:9a:bc:de:f0"], ["AWG_TBL_WDATA", "AWG_TBL_WADDR", "SPI_BYTE_CNT"])
    wd, wa = vals(sig, "AWG_TBL_WDATA"), vals(sig, "AWG_TBL_WADDR")
    ok = all(x in wd for x in (0x123 + mut, 0x567, 0x9AB, 0xDEF)) and all(x in wa for x in (0, 1, 2, 3))
    return one("AWG_TBL_WDATA_0", ok, f"WDATA {[hex(x) for x in wd]} WADDR {wa}")


@spi("reg17", ["SPI_REG17_ADDR_HIT"])
def c_reg17(mut):
    sig, _, _ = sim_frames(["a8:17:01", "a8:16:01"], ["SPI_REG17_ADDR_HIT"])
    h = [(t, x) for t, x in sig["SPI_REG17_ADDR_HIT"] if t > START_PS + 500_000]
    return one("SPI_REG17_ADDR_HIT", len(h) == 2 and h[0][1] == 1 - mut and h[1][1] == 0, f"REG17_ADDR_HIT only for the 0x17 frame: {h}")


@spi("dly", ["SPI_DLY_PTR_0", "SPI_DLY_PTR_1"])
def c_dly(mut):
    sig, _, _ = sim_frames(["a0:00:a0:ff"], ["SPI_DLY_PTR_0", "SPI_DLY_PTR_1"])
    ts = sorted({t for t, _ in sig["SPI_DLY_PTR_0"]} | {t for t, _ in sig["SPI_DLY_PTR_1"]})
    q = [(at(sig, "SPI_DLY_PTR_0", t) or 0) * 2 + (at(sig, "SPI_DLY_PTR_1", t) or 0) for t in ts][:12]
    return one("SPI_DLY_PTR_0", q[:8] == [q[0], (q[0] + 1 + mut) % 4, (q[0] + 2) % 4, (q[0] + 3) % 4] * 2, f"pointer seq {q[:8]}")


_FLOW = ["SPI_RXRD_CMD_PEND", "SPI_RXRD_ADR_PEND", "SPI_RXRD_DAT_PEND", "SPI_RXRD_FLUSH_PEND", "WB_POLL_PEND_0", "WB_POLL_PEND_1", "WB_POLL_PEND_2",
         "WB_TXWR_PEND_0", "WB_TXWR_PEND_1", "WB_TXWR_PEND_2", "WB_TXWR_PEND_3"]


@spi("flow_rxrd", ["SPI_RXRD_CMD_PEND", "SPI_RXRD_ADR_PEND", "SPI_RXRD_DAT_PEND", "SPI_RXRD_FLUSH_PEND"])
def c_flow_rxrd(mut):
    sig, wb, fr = sim_frames(["a0:05:a0:ff:ff"], _FLOW)
    names = _FLOW[:4]
    got = [([i for i, n in enumerate(names) if at(sig, n, t) == 1], int(d, 16)) for t, k, a, d in wb if k == "RD" and a == 0x5B and t >= fr[0][0]]
    exp = [([3], None), ([0], 0xA0 + mut), ([1], 0x05), ([2], 0xA0), ([2], 0xFF), ([2], 0xFF)]
    return one("SPI_RXRD_CMD_PEND", len(got) >= 6 and all(g[0] == e[0] and (e[1] is None or g[1] == e[1]) for g, e in zip(got, exp)), f"RD 0x5B cycles (pending flag idx, data): {got[:7]}")


@spi("flow_poll", ["WB_POLL_PEND_0", "WB_POLL_PEND_1", "WB_POLL_PEND_2"])
def c_flow_poll(mut):
    sig, wb, fr = sim_frames(["a0:05:a0:ff:ff"], _FLOW)
    t0 = fr[0][0]
    rd5b = [(t, d) for t, k, a, d in wb if k == "RD" and a == 0x5B and t >= t0]
    t_cmd, t_adr = [t for t, d in rd5b if d == "a0"][0], [t for t, d in rd5b if d == "05"][0]
    st = [(t, [at(sig, f"WB_POLL_PEND_{i}", t) for i in range(3)]) for t, k, a, d in wb if k == "RD" and a == 0x5A and t >= t0]
    one_hot = all(sum(1 for x in p if x == 1) == 1 for t, p in st)
    seq = all(p[0 + mut] == 1 for t, p in st if t < t_cmd) and all(p[1] == 1 for t, p in st if t_cmd < t < t_adr) and all(p[2] == 1 for t, p in st if t > t_adr)
    return one("WB_POLL_PEND_0", one_hot and seq and len(st) > 10, f"{len(st)} SPISR reads, one POLL_PEND each {one_hot}; A before cmd, B before addr, C after: {seq}")


@spi("flow_txwr", ["WB_TXWR_PEND_0", "WB_TXWR_PEND_1", "WB_TXWR_PEND_2", "WB_TXWR_PEND_3"])
def c_flow_txwr(mut):
    sig, wb, fr = sim_frames(["a0:05:a0:ff:ff"], _FLOW)
    tx = [[i for i in range(4) if at(sig, f"WB_TXWR_PEND_{i}", t) == 1] for t, k, a, d in wb if k == "WR" and a == 0x59 and t >= fr[0][0]]
    return one("WB_TXWR_PEND_0", len(tx) >= 5 and all(len(x) == 1 for x in tx) and tx[1] == [0 + mut], f"TXDR writes pending-flag idx {tx}")


@spi("ctrlflow", ["SPI_CTRL_RX_PEND", "SPI_CTRL_FIRE", "SPI_CTRL_WR_BUSY"])
def c_ctrlflow(mut):
    sig, wb, _ = sim_frames(["c8:07:09"], ["SPI_CTRL_RX_PEND", "SPI_CTRL_FIRE", "SPI_CTRL_WR_BUSY", "WB_WR_REQ", "SPI_FLUSH_ARM", "SPI_RXRD_FLUSH_REQ"])
    tf, tb = [t for t, x in sig["SPI_CTRL_FIRE"] if x == 1], [t for t, x in sig["SPI_CTRL_RX_PEND"] if x == 1]
    tw = [t for t, k, a, d in wb if k == "PLL WR"]
    return one("SPI_CTRL_FIRE", tf and tw and tb and (tb[0] < tf[0] < tw[0]) != mut and tw[0] - tf[0] <= 4 * CLK, f"RX_PEND {tb[:1]} FIRE {tf[:1]} PLL WR at {tw[:1]}")


_PAIRS = [("WB_POLL_A_REQ", "WB_POLL_PEND_0"), ("WB_POLL_B_REQ", "WB_POLL_PEND_1"), ("WB_POLL_C_REQ", "WB_POLL_PEND_2"), ("SPI_RXRD_CMD_REQ", "SPI_RXRD_CMD_PEND"),
          ("SPI_RXRD_ADR_REQ", "SPI_RXRD_ADR_PEND"), ("SPI_RXRD_DAT_REQ", "SPI_RXRD_DAT_PEND"), ("SPI_RXRD_FLUSH_REQ", "SPI_RXRD_FLUSH_PEND"),
          ("WB_TXWR0_REQ", "WB_TXWR_PEND_0"), ("WB_TXWR1_REQ", "WB_TXWR_PEND_1"), ("WB_TXWR2_REQ", "WB_TXWR_PEND_2")]  # TXWR3 not exercised (TRDY=0 when idle)
_DONES = [("WB_POLL_PEND_0", "WB_POLL_A_DONE"), ("WB_POLL_PEND_1", "WB_POLL_B_DONE"), ("WB_POLL_PEND_2", "WB_POLL_C_DONE"), ("SPI_RXRD_DAT_PEND", "SPI_RXB_VALID_D1"), ("SPI_RXRD_ADR_PEND", "SPI_ADR_LOAD_D1")]
_REQ_NAMES = sorted({x for p in _PAIRS + _DONES for x in p} | {"SPI_RD_SNAP_EN_A", "SPI_RD_SNAP_EN_B", "SPI_SR_TRDY", "SPI_SR_RRDY"})
_REQ_FRAMES = ["a0:05:a0:ff:ff", "a8:0e:0c", "c8:07:09"]


@spi("flow_req", [r for r, _ in _PAIRS])
def c_flow_req(mut):
    sig, _, _ = sim_frames(_REQ_FRAMES, _REQ_NAMES)
    res, ok = [], True
    for rq, pd in _PAIRS:
        r = [t for t in edges(sig, rq, 1) if t > START_PS]
        pr = [t for t in edges(sig, pd, 1) if t > START_PS]
        good = len(pr) > 0 and all((t - CLK * (1 + mut)) in r for t in pr)
        ok &= good
        res.append(f"{pd}:{len(pr)}{'ok' if good else 'BAD'}")
    return one("WB_POLL_A_REQ", ok, "REQ pulse 1 clk before PEND rise: " + " ".join(res))


@spi("flow_done", [d for _, d in _DONES])
def c_flow_done(mut):
    sig, _, _ = sim_frames(_REQ_FRAMES, _REQ_NAMES)
    res, ok = [], True
    for pd, dn in _DONES:
        f = [t + mut * CLK for t in edges(sig, pd, 0) if t > START_PS]
        d = [t for t in edges(sig, dn, 1) if t > START_PS]
        good = len(d) > 0 and all(t in f for t in d)
        ok &= good
        res.append(f"{dn}:{len(d)}{'ok' if good else 'BAD'}")
    return one("WB_POLL_A_DONE", ok, "DONE rises with PEND fall: " + " ".join(res))


@spi("repl", ["SPI_RD_SNAP_EN_A", "SPI_RD_SNAP_EN_B"])
def c_repl(mut):
    sig, _, _ = sim_frames(_REQ_FRAMES, _REQ_NAMES)
    a = sig.get("SPI_RXRD_ADR_REQ", [])
    ea = sig.get("SPI_RD_SNAP_EN_A", [])
    return one("SPI_RD_SNAP_EN_A", len(ea) > 4 and ea == sig.get("SPI_RD_SNAP_EN_B", []) and ea[1:] == a[1 + mut:], f"SNAP_EN_A/B == ADR_REQ ({len(a)} edges)")


@spi("sr", ["SPI_SR_TRDY", "SPI_SR_RRDY"])
def c_sr(mut):
    sig, wb, _ = sim_frames(_REQ_FRAMES, _REQ_NAMES)
    rd = [(t, int(d, 16)) for t, k, ad, d in wb if k == "RD" and ad == 0x5A and t > START_PS and "x" not in d.lower()]
    m = sum(at(sig, "SPI_SR_TRDY", t + 2 * CLK) == ((d >> 4) & 1) and at(sig, "SPI_SR_RRDY", t + 2 * CLK) == ((d >> (3 + mut)) & 1) for t, d in rd)
    return one("SPI_SR_TRDY", len(rd) > 30 and m >= len(rd) - 2, f"SPI_SR_TRDY/RRDY (t+2clk) == SPISR[4]/[3] for {m}/{len(rd)} reads")


@spi("bytecnt", ["SPI_BYTE_CNT_1_D1", "SPI_BYTE_CNT_1_D2"])
def c_bytecnt(mut):
    sig, _, _ = sim_frames(["50:00:12:34:56:78:9a:bc"], ["SPI_BYTE_CNT", "SPI_BYTE_CNT_1_D1", "SPI_BYTE_CNT_1_D2"])
    ts = sorted({t for n in sig for t, _ in sig[n]})
    bad = sum(1 for t in ts if ((at(sig, "SPI_BYTE_CNT", t) >> (1 + mut)) & 1) != at(sig, "SPI_BYTE_CNT_1_D1", t + CLK) or at(sig, "SPI_BYTE_CNT_1_D1", t) != at(sig, "SPI_BYTE_CNT_1_D2", t + CLK))
    return one("SPI_BYTE_CNT_1_D1", bad == 0 and max(vals(sig, "SPI_BYTE_CNT")) >= 6, f"cnt bit1 -> D1 -> D2 delay mismatches {bad}")


@spi("burststb", ["SPI_BURST_HI_STB", "SPI_BURST_HI_STB_D1", "SPI_BURST_LOAD", "SPI_BURST_INC_REQ"])
def c_burststb(mut):
    sig, _, _ = sim_frames(["a4:01:34:12:a4:01:ff:ff:ff"], ["SPI_BURST_HI_STB", "SPI_BURST_HI_STB_D1", "SPI_BURST_LOAD", "SPI_BURST_ADDR", "SPI_BURST_INC_REQ"])
    hs = [t for t, x in sig["SPI_BURST_HI_STB"] if x == 1 and t > START_PS]
    lo = [t for t, x in sig["SPI_BURST_LOAD"] if x == 1]
    ad = [t for t, x in sig["SPI_BURST_ADDR"] if x == 0x1234]
    inc = [t for t, x in sig["SPI_BURST_INC_REQ"] if x == 1]
    ba = [t for t, x in sig["SPI_BURST_ADDR"] if x in (0x1235, 0x1236)]
    return one("SPI_BURST_LOAD", hs and lo and ad and hs[0] + CLK * (1 + mut) == lo[0] and lo[0] + CLK == ad[0] and len(inc) >= 2 and ba and ba[0] > inc[0], f"HI_STB {hs[:1]} -> LOAD {lo[:1]} -> ADDR=0x1234 {ad[:1]}; INC_REQ {len(inc)}")


@spi("wbreq", ["WB_BUSY", "WB_RD_REQ", "WB_WR_REQ"])
def c_wbreq(mut):
    sig, wb, _ = sim_frames(["a0:05:a0:ff:ff", "c8:07:09"], ["WB_STB", "WB_BUSY", "WB_RD_REQ", "WB_WR_REQ"])
    bad, n = 0, 0
    for t, k, a, d in wb:
        if t < START_PS or k.startswith("PLL"):
            continue
        n += 1
        wr = k == "WR"
        req, other = ("WB_WR_REQ", "WB_RD_REQ") if wr else ("WB_RD_REQ", "WB_WR_REQ")
        bad += not (at(sig, "WB_BUSY", t) == 1 and at(sig, req, t - CLK * (1 + mut)) == 1 and at(sig, other, t - CLK) == 0 and at(sig, "WB_BUSY", t + 2 * CLK) == 0 and at(sig, "WB_BUSY", t - CLK) == 0)
    return one("WB_BUSY", n > 40 and bad == 0, f"{n} WB cycles: BUSY=1 at STB, 0 one clk before / 2 after, REQ pulse 1 clk before; violations {bad}")


_NEXT_FRAMES = ["a0:05:a0:ff:ff:ff", "a0:00:a0:ff", "c8:58:a7", "a4:01:34:12:a4:01:ff:ff:ff"]
_NEXT_NAMES = ["WB_ADR", "WB_DAT", "WB_ADR_NEXT", "WB_DAT_NEXT", "SPI_RDREG", "SPI_CMD_BURST", "SPI_IS_WRITE"]


@spi("next", ["WB_ADR_NEXT_0", "WB_DAT_NEXT_0"])
def c_next(mut):
    sig, wb, _ = sim_frames(_NEXT_FRAMES, _NEXT_NAMES)
    n = badA = badD = 0
    for t, k, a, d in wb:
        if t < START_PS or k.startswith("PLL"):
            continue
        n += 1
        badA += at(sig, "WB_ADR_NEXT", t - CLK * (1 + mut)) != at(sig, "WB_ADR", t)
        if k == "WR":
            badD += at(sig, "WB_DAT_NEXT", t - CLK) != at(sig, "WB_DAT", t)
    return one("WB_ADR_NEXT_0", n > 100 and badA == 0 and badD == 0, f"NEXT(t-1clk)==WB_ADR/WB_DAT over {n} cycles: mismatches adr {badA} dat {badD}")


@spi("rdreg", ["SPI_RDREG_0"])
def c_rdreg(mut):
    sig, wb, _ = sim_frames(_NEXT_FRAMES, _NEXT_NAMES)
    rd_ok = rd_n = burst_diff = 0
    for t, k, a, d in wb:
        if t < START_PS or k != "WR" or a != 0x59:
            continue
        if at(sig, "SPI_CMD_BURST", t - CLK) == 0:
            rd_n += 1
            rd_ok += at(sig, "SPI_RDREG", t - CLK) == at(sig, "WB_DAT", t)
        else:
            burst_diff += at(sig, "SPI_RDREG", t - CLK) != at(sig, "WB_DAT", t)
    return one("SPI_RDREG_0", rd_n > 8 and rd_ok >= rd_n - 3 - 100 * mut and burst_diff >= 1 + 100 * mut, f"non-burst TXDR writes WB_DAT==SPI_RDREG {rd_ok}/{rd_n}; burst TXDR writes differing {burst_diff}")


# ================================================================ driver
NEG_FAMILIES = {}  # family -> first check of that family (its mutated expectation must FAIL)


def run_check(name, mut=False):
    f, fam = CHECKS[name]
    try:
        return f(mut)
    except Exception as e:  # noqa: BLE001
        return [R(name, False, f"check raised {type(e).__name__}: {e}")]


def main():
    global G, RTL_TEXT, DECL
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", default="", help="comma list of check names")
    ap.add_argument("--no-neg", action="store_true", help="skip the negative controls")
    ap.add_argument("--list", action="store_true", help="print `<RTL name>\\t<check>` for static checks and exit")
    ap.add_argument("-j", type=int, default=4, help="parallel checks (sims are subprocesses)")
    ap.add_argument("--_worker", default="")
    ap.add_argument("rest", nargs="*")
    a = ap.parse_args()
    RTL_TEXT = RTL.read_text()
    G = rtl_eval.Graph(RTL_TEXT)
    DECL = decls()
    if a._worker:
        _worker(a._worker, a.rest)
        return
    LOG.parent.mkdir(parents=True, exist_ok=True)
    WORK.mkdir(parents=True, exist_ok=True)
    allc = list(CHECKS)
    if a.list:
        for n in allc:
            if CHECKS[n][1] in ("spi", "ctrl"):
                for i in SPI.get(n, []):
                    print(f"{i}\t{n}")
                continue
            for r in run_check(n):
                print(f"{r.ident}\t{n}")
        return
    names = [x for x in a.only.split(",") if x] or allc
    for n in names:
        if n not in CHECKS:
            sys.exit(f"unknown check {n}; have {', '.join(allc)}")
    lines, fails = [], 0

    def say(s):
        print(s, flush=True)
        lines.append(s)
    jobs = [(n, False) for n in names]
    if not a.no_neg:  # every check re-run with a mutated expectation (sims are cached, so this is cheap)
        jobs += [(n, True) for n in names]
    with ThreadPoolExecutor(a.j) as ex:
        results = list(ex.map(lambda j: run_check(*j), jobs))
    for (n, mut), res in zip(jobs, results):
        if not mut:
            for r in res:
                say(f"{'PASS' if r.ok else 'FAIL'} {n} {r.ident} {r.msg}")
                fails += not r.ok
            say(f"CHECK {n} {'PASS' if all(r.ok for r in res) and res else 'FAIL'} ({len(res)} assertions)")
            fails += not res
        else:
            failed = [r for r in res if not r.ok]
            ok = bool(failed)
            say(f"NEG {n} {'OK' if ok else 'BAD'} mutated expectation {'failed as required' if ok else 'still PASSED'} ({len(failed)}/{len(res)} assertions failed)")
            fails += not ok
    say(f"RESULT {'PASS' if not fails else 'FAIL'} ({fails} failures)")
    LOG.write_text("\n".join(lines) + "\n")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
