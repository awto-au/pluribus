#!/usr/bin/env python3.15t
"""Generate coverage9 MachXO2 specimens: corpus/machxo2/coverage9/<name>/ (gitignored, built by Diamond).

Targets what scripts/machxo2_coverage_gaps.py still lists as never exercised (LCMXO2-1200 TQFP100) after coverage8:
  ofx_*   <wire> <- OFX#       PFUMX at slice A-D / L6MUX21 (pairs p0=B/p1=A, p0=D/p1=C) LOCATEd, consumer LUTs at random 2-D offsets (incl. diagonals = turns)
  lsrc_*  <wire> <- F#/Q#      LUT4 / FF-Q source at slice A-D, same diagonal fan-out
  slc_*   DI# <- F#            one slice: 2 LUT + 2 FF crossed / straight feeding
  sec_*   CE/LSR/CLK <- G_HSBX FF chains whose CE / sync-clear / clock are USE SECONDARY NET nets (1-4 nets per design)
  pc8_*   G_VPRXCLKI#>=4       5-8 simultaneous primary clocks (pad PCLKs, PLL outs, CLKDIVC) so Diamond allocates mux index >= 4
  iol_*   JLSR <- G_HSBX (PIC)  IDDRXE / ODDRXE with fabric RST on a secondary net, per edge
Each design = one construct; LOCATE / USE SECONDARY NET steer, Diamond routes.
Build: python3.15t scripts/machxo2_construct_build.py --dir corpus/machxo2/coverage9
Usage: python3.15t scripts/machxo2_coverage9_specimens.py [--out DIR] [--only ofx lsrc slc sec pc8 iol]
Log:   tmp/logs/machxo2_coverage9_specimens.log
"""
import argparse
import os
import random
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import machxo2_coverage_specimens as CS  # noqa: E402
import machxo2_coverage8_specimens as C8  # noqa: E402

LOG = os.path.join(REPO, "tmp", "logs", "machxo2_coverage9_specimens.log")
PCLK, FREE, REGION, MR, MC = C8.PCLK, C8.FREE, C8.REGION, C8.MR, C8.MC
FF = C8.FF
FFP = 'FD1P3AX #(.GSR("DISABLED")) %s (.D(%s), .SP(%s), .CK(%s), .Q(%s));'
FFI = 'FD1P3IX #(.GSR("DISABLED")) %s (.D(%s), .SP(1\'b1), .CD(%s), .CK(%s), .Q(%s));'


def write(out, name, v, lp, note):
    d = os.path.join(out, name)
    os.makedirs(os.path.join(d, "src"), exist_ok=True)
    open(os.path.join(d, "src", "top.v"), "w").write(v)
    open(os.path.join(d, "placement.lpf"), "w").write("\n".join(lp) + "\n")
    open(os.path.join(d, "design.toml"), "w").write(
        f'top = "top"\npurpose = "coverage9 specimen: {note}"\nprofile = "coverage9"\n')
    return name


lp_pads = C8.lp_pads


# ---- fan-out with 2-D offsets ----------------------------------------------------------------------
def offsets(rng, src, k, rmax=6):
    pool = [(dr, dc) for dr in range(-rmax, rmax + 1) for dc in range(-rmax, rmax + 1)
            if (dr, dc) != (0, 0) and (src[0] + dr, src[1] + dc) in CS.PLCSET]
    wt = [1.0 / (abs(dr) + abs(dc)) for dr, dc in pool]
    got = []
    while pool and len(got) < k:
        i = rng.choices(range(len(pool)), wt)[0]
        got.append((src[0] + pool[i][0], src[1] + pool[i][1]))
        pool.pop(i)
        wt.pop(i)
    return got


def source_vlog(kind, letter, src):
    """(verilog, lpf) for a signal `sig` produced by `kind` LOCATEd at slice `letter` of tile src."""
    s = lambda comp, l=letter: f'LOCATE COMP "{comp}" SITE "R{src[0]}C{src[1]}{l}";'
    luts = ("  wire za, zb, zc, zd, y0, y1;\n"
            "  LUT4 #(.init(16'h6996)) u_a (.A(a), .B(b), .C(c), .D(d), .Z(za));\n"
            "  LUT4 #(.init(16'h9669)) u_b (.A(b), .B(c), .C(d), .D(f), .Z(zb));\n")
    if kind == "lut4":
        return "  LUT4 #(.init(16'h6996)) u_s (.A(a), .B(b), .C(c), .D(d), .Z(sig));\n", [s("u_s")]
    if kind == "pfumx":
        return luts + "  PFUMX u_s (.ALUT(za), .BLUT(zb), .C0(e), .Z(sig));\n", [s("u_s")]
    if kind == "ffq":
        return ("  wire sd;\n  LUT4 #(.init(16'h6996)) u_a (.A(a), .B(b), .C(c), .D(d), .Z(sd));\n"
                f"  {FF % ('u_s', 'sd', 'clk', 'sig')}\n"), [s("u_s")]
    # l6mux: two PFUMX in slice pair (letter, letter+1)
    nxt = chr(ord(letter) - 1)   # par: legal L6 pairs are (p0,p1) = (B,A), (D,C)
    return (luts + "  LUT4 #(.init(16'h6996)) u_c (.A(c), .B(d), .C(f), .D(g), .Z(zc));\n"
            "  LUT4 #(.init(16'h9669)) u_d (.A(d), .B(f), .C(g), .D(a), .Z(zd));\n"
            "  PFUMX u_p0 (.ALUT(za), .BLUT(zb), .C0(e), .Z(y0));\n"
            "  PFUMX u_p1 (.ALUT(zc), .BLUT(zd), .C0(e), .Z(y1));\n"
            "  L6MUX21 u_s (.D0(y0), .D1(y1), .SD(g), .Z(sig));\n"), [s("u_p0", letter), s("u_p1", nxt)]


def fan_design(out, name, kind, letter, src, seed, note, nsink=12):
    rng = random.Random(seed)
    tg = offsets(rng, src, nsink)
    ins = ["a", "b", "c", "d", "e", "f", "g"]
    sv, lp_s = source_vlog(kind, letter, src)
    body, lp_f, qs = [], [], []
    for i, t in enumerate(tg):
        # D = sig ^ previous sink Q: distinct D per FF, else LSE merges duplicates
        prev = f"q{i - 1}" if i else "a"
        body.append(f"  wire q{i}, dd{i};\n  assign dd{i} = sig ^ {prev};\n  {FF % (f'f{i}', f'dd{i}', 'clk', f'q{i}')}")
        lp_f.append(f'LOCATE COMP "f{i}" SITE "R{t[0]}C{t[1]}{rng.choice("ABCD")}";')
        qs.append(f"q{i}")
    outs = [f"o{i}" for i in range(len(qs))]
    assigns = "".join(f"  assign {o} = {q};\n" for o, q in zip(outs, qs))
    v = (f"module top (clk, {', '.join(ins)}, {', '.join(outs)});\n  input clk, {', '.join(ins)};\n"
         f"  output {', '.join(outs)};\n  wire sig;\n" + sv + "\n".join(body) + "\n" + assigns + "endmodule\n")
    pairs = [("clk", "88")] + [(p, FREE[i]) for i, p in enumerate(ins)] + [(o, FREE[len(ins) + i]) for i, o in enumerate(outs)]
    return write(out, name, v, lp_pads(pairs) + lp_s + lp_f, note)


def src_tiles(rng, n):
    inner = [t for t in CS.PLC if CS.MINR + 1 <= t[0] <= CS.MAXR_ - 1 and CS.MINC + 2 <= t[1] <= CS.MAXC_ - 2]
    return rng.sample(inner, n)


def ofx_specimens(out):
    names = []
    rng = random.Random(9000)
    for kind, letters in (("pfumx", "ABCD"), ("l6mux", "BD")):
        for L in letters:
            for k, src in enumerate(src_tiles(rng, 3)):
                for sd in range(2):
                    names.append(fan_design(out, f"ofx_{kind}_{L}_s{k}{sd}", kind, L, src, 9100 + 10 * k + sd + ord(L) + len(kind),
                                            f"{kind} at R{src[0]}C{src[1]}{L}, 12 sinks at 2-D offsets"))
    return names


def lsrc_specimens(out):
    names = []
    rng = random.Random(9200)
    for kind in ("lut4", "ffq"):
        for L in "ABCD":
            for k, src in enumerate(src_tiles(rng, 3)):
                names.append(fan_design(out, f"lsrc_{kind}_{L}_s{k}", kind, L, src, 9300 + 10 * k + ord(L) + len(kind),
                                        f"{kind} at R{src[0]}C{src[1]}{L}, 12 sinks at 2-D offsets"))
    return names


# ---- single slice: crossed LUT->FF feed ---------------------------------------------------------------
def slc_specimens(out):
    names = []
    rng = random.Random(9400)
    for k in range(16):
        t = rng.choice(CS.PLC)
        L = "ABCD"[k % 4]
        ins = ["a", "b", "c", "d", "e", "f"]
        mode = k // 4     # 0 straight, 1 crossed, 2 one FF fed by both LUT xor, 3 both FFs from one LUT
        v = ["wire x, y, qx, qy;",
             "LUT4 #(.init(16'h6996)) l0 (.A(a), .B(b), .C(c), .D(d), .Z(x));",
             "LUT4 #(.init(16'h9669)) l1 (.A(c), .B(d), .C(e), .D(f), .Z(y));"]
        dx, dy = {0: ("x", "y"), 1: ("y", "x"), 2: ("x", "x"), 3: ("y", "y")}[mode]
        v += [FF % ("g0", dx, "clk", "qx"), FF % ("g1", dy, "clk", "qy")]
        if mode in (2, 3):   # same D on both FFs is merged by LSE: separate clocks via inversion keeps both
            v[-1] = FF % ("g1", dy, "nclk", "qy")
            v.append("wire nclk; assign nclk = ~clk;")
        body = "  " + "\n  ".join(v) + "\n"
        vv = f"module top (clk, {', '.join(ins)}, qx, qy);\n  input clk, {', '.join(ins)};\n  output qx, qy;\n{body}endmodule\n"
        pairs = [("clk", "88")] + [(p, FREE[i]) for i, p in enumerate(ins)] + [("qx", FREE[6]), ("qy", FREE[7])]
        lp = [f'LOCATE COMP "{c}" SITE "R{t[0]}C{t[1]}{L}";' for c in ("l0", "l1", "g0", "g1")]
        names.append(write(out, f"slc_m{mode}_{L}{k}", vv, lp_pads(pairs) + lp, f"one slice R{t[0]}C{t[1]}{L}, mode {mode}"))
    return names


# ---- secondary-net CE / LSR / CLK ------------------------------------------------------------------------
def sec_design(out, name, nets, seed, note, depth=30, use=True):
    """nets: list of (kind, region); kind in ce, lsr, clk. One shift chain per net, unique slices per FF."""
    rng = random.Random(seed)
    used, v, lp, pins_in, outs, sec = set(), [], [], [], [], []
    for ni, (kind, reg) in enumerate(nets):
        nn = f"{kind}{ni}"
        pins_in.append((nn, FREE[(2 * ni) % len(FREE)]))
        pins_in.append((f"dn{ni}", FREE[(2 * ni + 1) % len(FREE)]))
        cands = [(t, ch) for t in REGION[reg] for ch in "ABCD" if (t, ch) not in used]
        pick = rng.sample(cands, depth)
        used.update(pick)
        v.append(f"  wire c{ni}_0;\n  assign c{ni}_0 = dn{ni};")
        for k, (t, ch) in enumerate(pick):
            v.append(f"  wire c{ni}_{k + 1};")
            ck, d = ("clk", f"c{ni}_{k}")
            if kind == "ce":
                v.append("  " + FFP % (f"f{ni}_{k}", d, nn, ck, f"c{ni}_{k + 1}"))
            elif kind == "lsr":
                v.append("  " + FFI % (f"f{ni}_{k}", d, nn, ck, f"c{ni}_{k + 1}"))
            else:
                v.append("  " + FF % (f"f{ni}_{k}", d, nn, f"c{ni}_{k + 1}"))
            lp.append(f'LOCATE COMP "f{ni}_{k}" SITE "R{t[0]}C{t[1]}{ch}";')
        outs.append(f"c{ni}_{depth}")
        if use:
            sec.append(f'USE SECONDARY NET "{nn}";')
    ports = [p for p, _ in pins_in]
    vv = (f"module top (clk, {', '.join(ports)}, q);\n  input clk, {', '.join(ports)};\n  output q;\n" + "\n".join(v) +
          f"\n  reg r; always @(posedge clk) r <= ^{{{', '.join(outs)}}};\n  assign q = r;\nendmodule\n")
    pairs = [("clk", "88")] + pins_in + [("q", FREE[-1])]
    return write(out, name, vv, lp_pads(pairs) + lp + sec, note)


def sec_specimens(out):
    names = []
    regs = ["ul", "ur", "ll", "lr", "all"]
    rng = random.Random(9500)
    for kind in ("ce", "lsr", "clk"):
        for k in range(8):
            n = 1 + k % 4
            nets = [(kind, rng.choice(regs)) for _ in range(n)]
            names.append(sec_design(out, f"sec_{kind}_{k}", nets, 9500 + 10 * k + len(kind),
                                    f"{n} secondary {kind} nets in {[r for _, r in nets]}"))
    for k in range(12):
        n = 2 + k % 3
        nets = [(rng.choice(["ce", "lsr", "clk"]), rng.choice(regs)) for _ in range(n)]
        names.append(sec_design(out, f"sec_mix_{k}", nets, 9600 + k, f"mixed secondary nets {nets}"))
    return names


# ---- 5-8 simultaneous primary clocks -----------------------------------------------------------------
def pc8_specimens(out):
    names = []
    pads = [p for p in PCLK.items() if p[1] != "88"]
    rng = random.Random(9700)
    for k in range(14):
        n = 5 + k % 4
        npad = min(len(pads), n - 1 - (k % 2))      # leave room for PLL / CDIV / common clk
        sel = rng.sample(pads, npad)
        clks, head, extra_in, clkpads = ["clk"], "", [], []
        for i, (pk, pin) in enumerate(sel):
            clks.append(f"gc{i}")
            extra_in.append(f"gc{i}")
            clkpads.append((f"gc{i}", pin))
        if len(clks) < n:     # PLL CLKOP/CLKOS as the remaining primaries
            en = "ENABLED"
            outsel = ["p0", "p1", "p2", "p3"][:n - len(clks)]
            head = ("  wire gnd; assign gnd = 1'b0;\n  wire vcc; assign vcc = 1'b1;\n  wire p0, p1, p2, p3, lk, il, rf, fb;\n"
                    f"  EHXPLLJ #(.CLKI_DIV(1), .CLKFB_DIV(1), .CLKOP_DIV(1), .CLKOP_ENABLE(\"ENABLED\"), .FEEDBK_PATH(\"CLKOP\"),"
                    f" .CLKOS_DIV(4), .CLKOS_ENABLE(\"{en}\"), .CLKOS2_DIV(2), .CLKOS2_ENABLE(\"{en}\"),"
                    f" .CLKOS3_DIV(8), .CLKOS3_ENABLE(\"{en}\")) u0 (\n"
                    "    .CLKI(clk), .CLKFB(p0), .RST(gnd), .STDBY(gnd), .PLLWAKESYNC(gnd), .PHASESEL1(gnd), .PHASESEL0(gnd),"
                    " .PHASEDIR(gnd), .PHASESTEP(gnd), .LOADREG(gnd), .RESETM(gnd), .RESETC(gnd), .RESETD(gnd),\n"
                    "    .ENCLKOP(vcc), .ENCLKOS(vcc), .ENCLKOS2(vcc), .ENCLKOS3(vcc), .PLLCLK(gnd), .PLLRST(gnd), .PLLSTB(gnd), .PLLWE(gnd),"
                    " .PLLADDR4(gnd), .PLLADDR3(gnd), .PLLADDR2(gnd), .PLLADDR1(gnd), .PLLADDR0(gnd),\n"
                    "    .PLLDATI7(gnd), .PLLDATI6(gnd), .PLLDATI5(gnd), .PLLDATI4(gnd), .PLLDATI3(gnd), .PLLDATI2(gnd),"
                    " .PLLDATI1(gnd), .PLLDATI0(gnd),\n"
                    "    .CLKOP(p0), .CLKOS(p1), .CLKOS2(p2), .CLKOS3(p3), .LOCK(lk), .INTLOCK(il), .REFCLK(rf), .CLKINTFB(fb));\n")
            clks += outsel
        regs = [rng.choice(["ul", "ur", "ll", "lr", "all"]) for _ in clks]
        names.append(pc8_chain(out, f"pc8_{k}_{len(clks)}", extra_in, head, clks, regs, 9700 + k, clkpads))
    return names


def pc8_chain(out, name, extra_in, head, clks, regs, seed, clkpads, depth=48):
    """Like coverage8 chains but slices are unique across all chains (clocks share no slice)."""
    rng = random.Random(seed)
    used, v, lp, dins, outs = set(), [], [], [], []
    for ci, (clk, reg) in enumerate(zip(clks, regs)):
        cands = [(t, ch) for t in REGION[reg] for ch in "ABCD" if (t, ch) not in used]
        if len(cands) < depth:
            cands = [(t, ch) for t in CS.PLC for ch in "ABCD" if (t, ch) not in used]
        pick = rng.sample(cands, depth)
        used.update(pick)
        dins.append((f"d{ci}", FREE[(3 * ci) % len(FREE)]))
        v.append(f"  wire c{ci}_0;\n  assign c{ci}_0 = d{ci};")
        for k, (t, ch) in enumerate(pick):
            v.append(f"  wire c{ci}_{k + 1};")
            v.append("  " + FF % (f"f{ci}_{k}", f"c{ci}_{k}", clk, f"c{ci}_{k + 1}"))
            lp.append(f'LOCATE COMP "f{ci}_{k}" SITE "R{t[0]}C{t[1]}{ch}";')
        outs.append(f"c{ci}_{depth}")
    ins = ", ".join(["clk"] + extra_in + [p for p, _ in dins])
    vv = (f"module top ({ins}, q);\n  input {ins};\n  output q;\n{head}" + "\n".join(v) +
          f"\n  reg r; always @(posedge clk) r <= ^{{{', '.join(outs)}}};\n  assign q = r;\nendmodule\n")
    pairs = [("clk", "88")] + clkpads + dins + [("q", FREE[-1])]
    return write(out, name, vv, lp_pads(pairs) + lp, f"{len(clks)} primary clocks {clks} in regions {regs}")


# ---- IOLOGIC RST on a secondary net ----------------------------------------------------------------------
def iol_specimens(out):
    names = []
    for e in "LRTB":
        pool = CS.on_edge(e, FREE)
        ins = pool[:4]
        kinds = ["iddr", "oddr"] if e != "B" else ["iddr"]
        for kind in kinds:
            for use in (True, False):
                v, lp = [], []
                if kind == "iddr":
                    for i in range(4):
                        v.append(f"  wire m{i}a, m{i}b;\n  IDDRXE u{i} (.D(d{i}), .SCLK(clk), .RST(rst), .Q0(m{i}a), .Q1(m{i}b));")
                        v.append("  " + FF % (f"fa{i}", f"m{i}a", "clk", f"oa{i}"))
                        v.append("  " + FF % (f"fb{i}", f"m{i}b", "clk", f"ob{i}"))
                    ports_in = [f"d{i}" for i in range(4)] + ["rst"]
                    ports_out = [f"oa{i}" for i in range(4)] + [f"ob{i}" for i in range(4)]
                    oth = [p for p in FREE if p not in ins]
                    pairs = [(f"d{i}", ins[i]) for i in range(4)] + [("rst", oth[0])] + list(zip(ports_out, oth[1:9]))
                else:
                    for i in range(4):
                        v.append(f"  ODDRXE u{i} (.D0(d{i}), .D1(d{i + 4}), .SCLK(clk), .RST(rst), .Q(o{i}));")
                    ports_in = [f"d{i}" for i in range(8)] + ["rst"]
                    ports_out = [f"o{i}" for i in range(4)]
                    oth = [p for p in FREE if p not in ins]
                    pairs = list(zip(ports_in, oth[:9])) + list(zip(ports_out, ins))
                vv = (f"module top (clk, {', '.join(ports_in + ports_out)});\n  input clk, {', '.join(ports_in)};\n"
                      f"  output {', '.join(ports_out)};\n" + "\n".join(v) + "\nendmodule\n")
                lp = lp_pads([("clk", "88")] + pairs)
                if use:
                    lp.append('USE SECONDARY NET "rst";')
                names.append(write(out, f"iol_{kind}_{e}{'_sec' if use else ''}", vv, lp,
                                   f"{kind} x4 on edge {e}, RST fabric{' secondary' if use else ''}"))
    return names


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=os.path.join(REPO, "corpus", "machxo2", "coverage9"))
    ap.add_argument("--only", nargs="*", help="groups: ofx lsrc slc sec pc8 iol")
    a = ap.parse_args()
    groups = {"ofx": ofx_specimens, "lsrc": lsrc_specimens, "slc": slc_specimens, "sec": sec_specimens,
              "pc8": pc8_specimens, "iol": iol_specimens}
    names = []
    for g, f in groups.items():
        if not a.only or g in a.only:
            names += f(a.out)
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    open(LOG, "w").write("\n".join(names) + "\n")
    print(f"{len(names)} specimens in {a.out}")


if __name__ == "__main__":
    main()
