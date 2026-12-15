#!/usr/bin/env python3.15t
"""Generate coverage8 MachXO2 specimens: corpus/machxo2/coverage8/<name>/ (gitignored, built by Diamond).

Targets the classes scripts/machxo2_coverage_gaps.py reports as never exercised (LCMXO2-1200 TQFP100):
  gclk_*  G_VPRXCLKI <- G_JPCLKT*     one pad clock (each PCLK pad) driving FF chains in chosen regions; mclk_* = 2-4 pad clocks
  pll_*   G_VPRXCLKI <- G_JLPLLCLK*   EHXPLLJ outputs CLKOP/OS/OS2/OS3 each into a region chain
  cdiv_*  G_VPRXCLKI <- G_J[TB]CDIV*  ECLKSYNCA(pad) -> CLKDIVC -> CDIV1 / CDIVX -> fabric FF chain (top and bottom)
  fan_*   OFX/F/Q -> wires            one source (LUT4, PFUMX=OFX0, L6MUX21=OFX1, FF Q) fanning out to FFs at LOCATEd offsets
Steering = LOCATE only (placement); Diamond picks the route, so the target arc is reached by geometry, not forced.
Each design = one construct. Build: python3.15t scripts/machxo2_construct_build.py --dir corpus/machxo2/coverage8
Usage: python3.15t scripts/machxo2_coverage8_specimens.py [--out DIR] [--only gclk mclk pll cdiv fan]
Log:   tmp/logs/machxo2_coverage8_specimens.log
"""
import argparse
import os
import random
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import machxo2_coverage_specimens as CS  # noqa: E402

LOG = os.path.join(REPO, "tmp", "logs", "machxo2_coverage8_specimens.log")
# PCLK pads of LCMXO2-1200 TQFP100 (iodb.json pio_metadata function -> pin); PCLKT0_0/4_*/5_* have no pin here
PCLK = {"T3_2": "3", "T3_1": "12", "T3_0": "20", "T2_0": "34", "T2_1": "38", "T1_0": "63", "T0_1": "88"}
FREE = [p for p in CS.USABLE if p not in PCLK.values()]
RC = [(r, c) for r, c in CS.PLC]
MR, MC = (CS.MINR + CS.MAXR_) // 2, (CS.MINC + CS.MAXC_) // 2
REGION = {"ul": [t for t in RC if t[0] <= MR and t[1] <= MC], "ur": [t for t in RC if t[0] <= MR and t[1] > MC],
          "ll": [t for t in RC if t[0] > MR and t[1] <= MC], "lr": [t for t in RC if t[0] > MR and t[1] > MC],
          "all": RC}
FF = "FD1S3AX #(.GSR(\"DISABLED\")) %s (.D(%s), .CK(%s), .Q(%s));"


def write(out, name, v, lp, note):
    d = os.path.join(out, name)
    os.makedirs(os.path.join(d, "src"), exist_ok=True)
    open(os.path.join(d, "src", "top.v"), "w").write(v)
    open(os.path.join(d, "placement.lpf"), "w").write("\n".join(lp) + "\n")
    open(os.path.join(d, "design.toml"), "w").write(
        f'top = "top"\npurpose = "coverage8 specimen: {note}"\nprofile = "coverage8"\n')
    return name


def lp_pads(pairs):
    out = []
    for p, s in pairs:
        out += [f'LOCATE COMP "{p}" SITE "{s}";', f'IOBUF PORT "{p}" IO_TYPE=LVCMOS33;']
    return out


def chains(clks, regions, rng, depth=48):
    """One FF shift chain per (clock, region); FFs LOCATEd on random PLC tiles of the region. Returns (verilog, lpf, port pads)."""
    v, lp, pads, outs = [], [], [], []
    for ci, (clk, reg) in enumerate(zip(clks, regions)):
        tiles = REGION[reg]
        din, nm = f"d{ci}", f"c{ci}"
        v.append(f"  wire {nm}_0;")
        v.append(f"  assign {nm}_0 = {din};")
        pads.append((din, FREE[(3 * ci) % len(FREE)]))
        slices = rng.sample([(t, ch) for t in tiles for ch in "ABCD"], depth)   # unique slices: fanout >= 48 pulls the clock onto a primary
        for k in range(depth):
            t, ch = slices[k]
            s = f"R{t[0]}C{t[1]}{ch}"
            v.append(f"  wire {nm}_{k + 1};")
            v.append("  " + FF % (f"f{ci}_{k}", f"{nm}_{k}", clk, f"{nm}_{k + 1}"))
            lp.append(f'LOCATE COMP "f{ci}_{k}" SITE "{s}";')
        outs.append(f"{nm}_{depth}")
    return v, lp, pads, outs


def build_chain_design(out, name, ports_in_extra, head, clks, regions, seed, note, clkpads, ctl=""):
    rng = random.Random(seed)
    v, lp, pads, outs = chains(clks, regions, rng)
    din = [p for p, _ in pads]
    ins = ", ".join(["clk"] + ports_in_extra + din)
    mod = (f"module top ({ins}, q);\n  input {ins};\n  output q;\n{head}" + "\n".join(v) +
           f"\n  reg r; always @(posedge clk) r <= ^{{{', '.join(outs)}}};\n  assign q = r;\nendmodule\n")
    pairs = [("clk", "88")] + clkpads + [(p, s) for p, s in pads] + [("q", FREE[-1])]
    return write(out, name, mod, lp_pads(pairs) + lp, note)


# ---- primary clocks from each PCLK pad -------------------------------------------------------------
def gclk_specimens(out):
    names = []
    for pk, pin in PCLK.items():
        if pin == "88":
            continue    # 88 is the common clock pad of every design
        for reg in ("ul", "ur", "ll", "lr", "all"):
            # fabric-domain clock `gc` on the PCLK pad; chain data from fabric pad din
            names.append(build_chain_design(
                out, f"gclk_{pk}_{reg}", ["gc"], "", ["gc"], [reg], 8000 + int(pin) + len(reg),
                f"PCLK{pk} (pad {pin}) clocking a chain in {reg}", [("gc", pin)]))
    return names


def mclk_specimens(out):
    names = []
    pads = [p for p in PCLK.items() if p[1] != "88"]
    rng = random.Random(8100)
    for k in range(10):
        n = 2 + k % 3
        sel = rng.sample(pads, n)
        regs = [rng.choice(["ul", "ur", "ll", "lr", "all"]) for _ in sel]
        nm = [f"gc{i}" for i in range(n)]
        names.append(build_chain_design(out, f"mclk_{k}_{'_'.join(s[0] for s in sel)}", nm, "", nm, regs, 8100 + k,
                                        f"{n} PCLK pad clocks {','.join(s[0] for s in sel)} regions {','.join(regs)}",
                                        [(c, s[1]) for c, s in zip(nm, sel)]))
    return names


# ---- PLL outputs -----------------------------------------------------------------------------------
def pll_specimens(out):
    names = []
    outs = ["CLKOP", "CLKOS", "CLKOS2", "CLKOS3"]
    combos = [(0,), (1,), (2,), (3,), (0, 1), (2, 3), (0, 1, 2), (0, 1, 2, 3), (1, 3), (0, 2, 3)]
    for k, cb in enumerate(combos):
        en = {o: ("ENABLED" if i in cb else "DISABLED") for i, o in enumerate(outs)}
        head = ("  wire gnd; assign gnd = 1'b0;\n  wire vcc; assign vcc = 1'b1;\n  wire p0, p1, p2, p3, lk, il, rf, fb;\n"
                f"  EHXPLLJ #(.CLKI_DIV(1), .CLKFB_DIV(1), .CLKOP_DIV(1), .CLKOP_ENABLE(\"ENABLED\"), .FEEDBK_PATH(\"CLKOP\"),"
                f" .CLKOS_DIV(4), .CLKOS_ENABLE(\"{en['CLKOS']}\"), .CLKOS2_DIV(2), .CLKOS2_ENABLE(\"{en['CLKOS2']}\"),"
                f" .CLKOS3_DIV(8), .CLKOS3_ENABLE(\"{en['CLKOS3']}\")) u0 (\n"
                "    .CLKI(clk), .CLKFB(p0), .RST(gnd), .STDBY(gnd), .PLLWAKESYNC(gnd), .PHASESEL1(gnd), .PHASESEL0(gnd),"
                " .PHASEDIR(gnd), .PHASESTEP(gnd), .LOADREG(gnd), .RESETM(gnd), .RESETC(gnd), .RESETD(gnd),\n"
                "    .ENCLKOP(vcc), .ENCLKOS(vcc), .ENCLKOS2(vcc), .ENCLKOS3(vcc), .PLLCLK(gnd), .PLLRST(gnd), .PLLSTB(gnd), .PLLWE(gnd),"
                " .PLLADDR4(gnd), .PLLADDR3(gnd), .PLLADDR2(gnd), .PLLADDR1(gnd), .PLLADDR0(gnd),\n"
                "    .PLLDATI7(gnd), .PLLDATI6(gnd), .PLLDATI5(gnd), .PLLDATI4(gnd), .PLLDATI3(gnd), .PLLDATI2(gnd),"
                " .PLLDATI1(gnd), .PLLDATI0(gnd),\n"
                "    .CLKOP(p0), .CLKOS(p1), .CLKOS2(p2), .CLKOS3(p3), .LOCK(lk), .INTLOCK(il), .REFCLK(rf), .CLKINTFB(fb));\n")
        regs = [["ul", "lr", "ur", "ll"][i] if k % 2 == 0 else ["lr", "ul", "ll", "ur"][i] for i in cb]
        names.append(build_chain_design(out, f"pll_{''.join(map(str, cb))}", [], head, [f"p{i}" for i in cb], regs, 8200 + k,
                                        f"EHXPLLJ outputs {[outs[i] for i in cb]} into regions {regs}", []))
    return names


# ---- CLKDIVC fabric outputs ------------------------------------------------------------------------
def cdiv_specimens(out):
    names = []
    for pk in ("T2_0", "T2_1", "T1_0", "T3_1", "T3_0"):
        pin = PCLK[pk]
        for div, port in (("2.0", "CDIV1"), ("4.0", "CDIVX"), ("3.5", "CDIVX"), ("2.0", "CDIVX")):
            head = ("  wire gnd; assign gnd = 1'b0;\n  wire e0, dv, dx;\n"
                    "  ECLKSYNCA u_e (.ECLKI(ec), .STOP(gnd), .ECLKO(e0));\n"
                    f"  CLKDIVC #(.DIV(\"{div}\"), .GSR(\"ENABLED\")) u_c (.CLKI(e0), .RST(gnd), .CDIV1(dv), .CDIVX(dx));\n")
            sel = "dv" if port == "CDIV1" else "dx"
            nm = f"cdiv_{pk}_{port.lower()}_{div.replace('.', 'p')}"
            names.append(build_chain_design(out, nm, ["ec"], head, [sel], ["all"], 8300 + int(pin) + len(nm),
                                            f"ECLKSYNCA pad {pin} -> CLKDIVC DIV {div} -> {port} to fabric", [("ec", pin)]))
    return names


# ---- source fan-out: one LUT / wide mux / FF driving FFs at offsets -------------------------------------
DIRS = {"e": (0, 1), "w": (0, -1), "s": (1, 0), "n": (-1, 0)}


def fan_targets(src, rng, dists, k):
    out = []
    for dn, (dr, dc) in DIRS.items():
        for d in dists:
            t = (src[0] + dr * d, src[1] + dc * d)
            if t in CS.PLCSET:
                out.append(t)
    rng.shuffle(out)
    return out[:k]


def fan_specimens(out):
    names = []
    kinds = ["lut4", "pfumx", "l6mux", "ffq"]
    srcs = [(MR, MC), (MR + 3, MC - 4), (CS.MINR + 1, CS.MINC + 2), (CS.MAXR_ - 1, CS.MAXC_ - 2), (MR - 2, CS.MAXC_ - 3), (MR + 1, CS.MINC + 3)]
    dsets = [(1, 2), (3, 4, 5), (6, 7), (2, 5, 8)]
    for kind in kinds:
        for si, src in enumerate(srcs):
            for di, ds in enumerate(dsets):
                if (si + di) % 2:        # thin the cross product: half of it
                    continue
                rng = random.Random(8400 + 100 * kinds.index(kind) + 10 * si + di)
                tg = fan_targets(src, rng, ds, 10)
                if len(tg) < 4:
                    continue
                ins = ["a", "b", "c", "d", "e", "f", "g"]
                ssite = f"R{src[0]}C{src[1]}A"
                if kind == "lut4":
                    sv = ("  LUT4 #(.init(16'h6996)) u_s (.A(a), .B(b), .C(c), .D(d), .Z(sig));\n")
                    lp_s = [f'LOCATE COMP "u_s" SITE "{ssite}";']
                elif kind == "pfumx":
                    sv = ("  wire za, zb;\n  LUT4 #(.init(16'h6996)) u_a (.A(a), .B(b), .C(c), .D(d), .Z(za));\n"
                          "  LUT4 #(.init(16'h9669)) u_b (.A(b), .B(c), .C(d), .D(f), .Z(zb));\n"
                          "  PFUMX u_s (.ALUT(za), .BLUT(zb), .C0(e), .Z(sig));\n")
                    lp_s = [f'LOCATE COMP "u_s" SITE "{ssite}";']
                elif kind == "l6mux":
                    sv = ("  wire za, zb, zc, zd, y0, y1;\n"
                          "  LUT4 #(.init(16'h6996)) u_a (.A(a), .B(b), .C(c), .D(d), .Z(za));\n"
                          "  LUT4 #(.init(16'h9669)) u_b (.A(b), .B(c), .C(d), .D(f), .Z(zb));\n"
                          "  LUT4 #(.init(16'h6996)) u_c (.A(c), .B(d), .C(f), .D(g), .Z(zc));\n"
                          "  LUT4 #(.init(16'h9669)) u_d (.A(d), .B(f), .C(g), .D(a), .Z(zd));\n"
                          "  PFUMX u_p0 (.ALUT(za), .BLUT(zb), .C0(e), .Z(y0));\n"
                          "  PFUMX u_p1 (.ALUT(zc), .BLUT(zd), .C0(e), .Z(y1));\n"
                          "  L6MUX21 u_s (.D0(y0), .D1(y1), .SD(g), .Z(sig));\n")
                    lp_s = []    # L6MUX21 spans a slice pair: a slice-letter LOCATE is rejected by par
                else:
                    sv = ("  wire sd;\n  LUT4 #(.init(16'h6996)) u_a (.A(a), .B(b), .C(c), .D(d), .Z(sd));\n"
                          f"  {FF % ('u_s', 'sd', 'clk', 'sig')}\n")
                    lp_s = [f'LOCATE COMP "u_s" SITE "{ssite}";']
                body, lp_f, qs = [], [], []
                for i, t in enumerate(tg):
                    s = f"R{t[0]}C{t[1]}{'BCD'[i % 3]}"
                    # D = sig ^ previous sink Q: distinct D per FF, else LSE removes duplicate registers
                    prev = f"q{i - 1}" if i else "a"
                    body.append(f"  wire q{i}, dd{i};\n  assign dd{i} = sig ^ {prev};\n  {FF % (f'f{i}', f'dd{i}', 'clk', f'q{i}')}")
                    lp_f.append(f'LOCATE COMP "f{i}" SITE "{s}";')
                    qs.append(f"q{i}")
                outs = [f"o{i}" for i in range(len(qs))]
                assigns = "".join(f"  assign {o} = {q};\n" for o, q in zip(outs, qs))
                v = (f"module top (clk, {', '.join(ins)}, {', '.join(outs)});\n  input clk, {', '.join(ins)};\n"
                     f"  output {', '.join(outs)};\n  wire sig;\n" + sv + "\n".join(body) + "\n" + assigns + "endmodule\n")
                pairs = [("clk", "88")] + [(p, FREE[i]) for i, p in enumerate(ins)] + [(o, FREE[len(ins) + i]) for i, o in enumerate(outs)]
                nm = f"fan_{kind}_s{si}_d{''.join(map(str, ds))}"
                names.append(write(out, nm, v, lp_pads(pairs) + lp_s + lp_f,
                                   f"{kind} at R{src[0]}C{src[1]} fanning out to {len(tg)} FFs at distances {ds}"))
    return names


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=os.path.join(REPO, "corpus", "machxo2", "coverage8"))
    ap.add_argument("--only", nargs="*", help="groups: gclk mclk pll cdiv fan")
    a = ap.parse_args()
    groups = {"gclk": gclk_specimens, "mclk": mclk_specimens, "pll": pll_specimens, "cdiv": cdiv_specimens, "fan": fan_specimens}
    names = []
    for g, f in groups.items():
        if not a.only or g in a.only:
            names += f(a.out)
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    open(LOG, "w").write("\n".join(names) + "\n")
    print(f"{len(names)} specimens in {a.out}")


if __name__ == "__main__":
    main()
