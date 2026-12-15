#!/usr/bin/env python3.15t
"""Generate coverage6 MachXO2 specimens (#204): corpus/machxo2/coverage6/<name>/ (gitignored, built by Diamond).

Targets the tile types coverage1-5 left untested or lowest (LCMXO2-1200 TQFP100):
  dll_*    DQSDLL_L / DQSDLL_R   DQSDLLC + DLLDELC (param variants, bottom / top DLLDEL site)
  delay_*  PIC_B0                DELAYE / DELAYD input delay on bottom pads A-D (JDIx<-INDDx select bit)
  eclk_*   PIC_B0                ODDRX2E / ODDRX4B on bottom pads with ECLK0 / ECLK1 (ECLKA/ECLKC <- G_BECLK1)
  ebr_*    CIB_EBR0_END0         one DP8KC per EBR site (R6C1 .. R6C20), width / regmode / writemode variants
  ebrx_*   CIB_EBR_DUMMY         EBR pairs either side of C13 passing data across the dummy CIB
  cnr_*    ULC0 URC0 LLC0 LRC0   corner-hugging FF lanes, variants of coverage2 corner_*
Build: python3.15t scripts/machxo2_construct_build.py --dir corpus/machxo2/coverage6
Usage: python3.15t scripts/machxo2_coverage6_specimens.py [--out DIR]    Log: tmp/logs/machxo2_coverage6_specimens.log
"""
import argparse
import os
import random
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import machxo2_coverage_specimens as CS  # noqa: E402

LOG = os.path.join(REPO, "tmp", "logs", "machxo2_coverage6_specimens.log")
BOTTOM = {"A": ["29", "34", "36", "38", "40", "42", "48"],   # bottom pads by PIO letter (TQFP100, iodb.json)
          "B": ["30", "35", "37", "39", "41", "43", "49"],
          "C": ["27", "31", "36", "45", "48"],
          "D": ["28", "32", "37", "47", "49"]}
EBR_COLS = [1, 4, 7, 10, 14, 17, 20]


def lpf(items, clk="88"):
    out = [f'LOCATE COMP "clk" SITE "{clk}";', 'IOBUF PORT "clk" IO_TYPE=LVCMOS33;']
    for p, s in items:
        out += [f'LOCATE COMP "{p}" SITE "{s}";', f'IOBUF PORT "{p}" IO_TYPE=LVCMOS33;']
    return out


def write(out, name, v, lp, note):
    d = os.path.join(out, name)
    os.makedirs(os.path.join(d, "src"), exist_ok=True)
    open(os.path.join(d, "src", "top.v"), "w").write(v)
    open(os.path.join(d, "placement.lpf"), "w").write("\n".join(lp) + "\n")
    open(os.path.join(d, "design.toml"), "w").write(
        f'top = "top"\npurpose = "coverage6 specimen: {note} (#204)"\nprofile = "coverage6"\n')
    return name


# ---- DQSDLL --------------------------------------------------------------------------------------
def dll_specimens(out):
    """ck2 is left unplaced: par rejects a LOCATE of it on every pad tried (no DLLDEL site), so Diamond picks the pad."""
    names = []
    base = dict(DEL_ADJ="PLUS", DEL_VAL=0, LOCK_SENSITIVITY="LOW", FIN="100", FORCE_MAX_DELAY="NO", GSR="ENABLED")
    variants = [("def", {}), ("minus", dict(DEL_ADJ="MINUS", DEL_VAL=3)), ("val5", dict(DEL_VAL=5)),
                ("val127", dict(DEL_VAL=127)), ("lockhi", dict(LOCK_SENSITIVITY="HIGH")),
                ("maxdel", dict(FORCE_MAX_DELAY="YES")), ("gsroff", dict(GSR="DISABLED")),
                ("minus9_hi", dict(DEL_ADJ="MINUS", DEL_VAL=9, LOCK_SENSITIVITY="HIGH")), ("fin25", dict(FIN="25"))]
    jobs = [(t, ov, "const", False) for t, ov in variants] + [("ctlpads", {}, "pads", False), ("eclk", {}, "const", True)]
    for tag, ov, ctl, eclk in jobs:
        p = dict(base, **ov)
        par = ", ".join(f'.{k}("{v}")' if isinstance(v, str) else f".{k}({v})" for k, v in p.items())
        dpar = f'.DEL_ADJ("{p["DEL_ADJ"]}"), .DEL_VAL({p["DEL_VAL"]})'
        ports = ["clk", "ck2", "lock", "oclk"] + (["rst", "udd", "frz"] if ctl == "pads" else [])
        ctl_w = "" if ctl == "pads" else "  wire rst, udd, frz;\n  assign rst = 1'b0;\n  assign udd = 1'b1;\n  assign frz = 1'b0;\n"
        ins = "input clk, ck2" + (", rst, udd, frz" if ctl == "pads" else "")
        tail = ("  wire gnd; assign gnd = 1'b0;\n  wire e0, s0;\n  ECLKSYNCA u_e (.ECLKI(dq), .STOP(gnd), .ECLKO(e0));\n"
                "  CLKDIVC #(.DIV(\"2.0\"), .GSR(\"ENABLED\")) u_c (.CLKI(e0), .RST(gnd), .CDIV1(), .CDIVX(s0));\n"
                "  assign oclk = s0;\n" if eclk else "  assign oclk = dq;\n")
        v = (f"module top ({', '.join(ports)});\n  {ins};\n  output lock, oclk;\n{ctl_w}  wire del, dq;\n"
             f"  DQSDLLC #({par}) u_dll (.CLK(clk), .RST(rst), .UDDCNTLN(udd), .FREEZE(frz), .DQSDEL(del), .LOCK(lock));\n"
             f"  DLLDELC #({dpar}) u_del (.CLKI(ck2), .DQSDEL(del), .CLKO(dq));\n{tail}endmodule\n")
        lp = lpf([("lock", "1"), ("oclk", "2")] + ([("rst", "3"), ("udd", "4"), ("frz", "7")] if ctl == "pads" else []))
        lp += ['IOBUF PORT "ck2" IO_TYPE=LVCMOS33;']
        names.append(write(out, f"dll_{tag}", v, lp, f"DQSDLLC/DLLDELC {tag} (DLLDELC clock pad auto-placed)"))
    # DQSDLLC.CLK driven by a bottom (PCLKT2_*) or top (PCLKT0_*) ECLKSYNC: N1/S1_DQSDLLCLK <- G_BECLK0/1 / G_TECLK0/1
    for src in ("34", "38", "88", "86"):
        v = ("module top (clk, ck2, lock, oclk);\n  input clk, ck2;\n  output lock, oclk;\n"
             "  wire gnd; assign gnd = 1'b0;\n  wire vcc; assign vcc = 1'b1;\n  wire e0, del;\n"
             "  ECLKSYNCA u_e (.ECLKI(clk), .STOP(gnd), .ECLKO(e0));\n"
             "  DQSDLLC u_dll (.CLK(e0), .RST(gnd), .UDDCNTLN(vcc), .FREEZE(gnd), .DQSDEL(del), .LOCK(lock));\n"
             "  DLLDELC u_del (.CLKI(ck2), .DQSDEL(del), .CLKO(oclk));\nendmodule\n")
        lp = lpf([("lock", "1"), ("oclk", "2")], clk=src) + ['IOBUF PORT "ck2" IO_TYPE=LVCMOS33;']
        names.append(write(out, f"dll_eclkclk_p{src}", v, lp, f"DQSDLLC CLK from ECLKSYNC on pad {src}"))
    return names


# ---- PIC_B0 ---------------------------------------------------------------------------------------
GEAR_PADS = {"A": ["29", "40", "42"], "C": ["27", "31", "45", "48"]}   # true pads; B/D pads of a pair are complements


def _eclk_head(two):
    v = ("  wire gnd; assign gnd = 1'b0;\n  wire e0, s0;\n"
         "  ECLKSYNCA u_e0 (.ECLKI(clk), .STOP(gnd), .ECLKO(e0));\n"
         "  CLKDIVC #(.DIV(\"2.0\"), .GSR(\"ENABLED\")) u_c0 (.CLKI(e0), .RST(gnd), .CDIV1(), .CDIVX(s0));\n")
    if two:
        v += ("  wire e1, s1;\n  ECLKSYNCA u_e1 (.ECLKI(clk2), .STOP(gnd), .ECLKO(e1));\n"
              "  CLKDIVC #(.DIV(\"2.0\"), .GSR(\"ENABLED\")) u_c1 (.CLKI(e1), .RST(gnd), .CDIV1(), .CDIVX(s1));\n")
    return v


def delay_specimens(out):
    names = []
    # static DELAYE on the plain input path of every bottom pad letter
    for letter in "ABCD":
        for k, pad in enumerate(BOTTOM[letter][:3]):
            outp = {"A": "1", "B": "2", "C": "3", "D": "4"}[letter]
            dv = f"DELAY{[0, 7, 31][k]}"
            v = ("module top (clk, din, dout);\n  input clk, din;\n  output dout;\n  wire dz;\n"
                 f'  DELAYE #(.DEL_MODE("USER_DEFINED"), .DEL_VALUE("{dv}")) u_d (.A(din), .Z(dz));\n'
                 "  reg q; always @(posedge clk) q <= dz;\n  assign dout = q;\nendmodule\n")
            names.append(write(out, f"delay_delaye_{letter}{k}", v, lpf([("din", pad), ("dout", outp)]),
                               f"DELAYE {dv} on bottom pad {pad} (PIO {letter})"))
    # dynamic DELAYD only legal in front of IDDRX2/X4 gearing: ECLK from pad 34 as in coverage4 gear_iddr*
    for letter in "AC":
        for k, pad in enumerate(GEAR_PADS[letter][:3]):
            v = ("module top (clk, din, dout);\n  input clk, din;\n  output dout;\n  wire dz;\n" + _eclk_head(False) +
                 f"  DELAYD u_d (.A(din), .DEL0(1'b{k & 1}), .DEL1(1'b{(k >> 1) & 1}), .DEL2(1'b0), .DEL3(1'b0), .DEL4(1'b0), .Z(dz));\n"
                 "  wire [3:0] q;\n  IDDRX2E u_i (.D(dz), .ECLK(e0), .SCLK(s0), .RST(gnd), .ALIGNWD(gnd), .Q0(q[0]), .Q1(q[1]), .Q2(q[2]), .Q3(q[3]));\n"
                 "  reg r; always @(posedge s0) r <= ^q;\n  assign dout = r;\nendmodule\n")
            names.append(write(out, f"delay_delayd_{letter}{k}", v, lpf([("din", pad), ("dout", "1")], clk="34"),
                               f"DELAYD {k & 3} before IDDRX2E on bottom pad {pad} (PIO {letter})"))
    return names


def eclk_specimens(out):
    """Bottom edge has gearing inputs only (ODDR* on a bottom pad is unplaceable); a second ECLKSYNC from another pad -> ECLK1."""
    names = []
    for prim, nq, letters in (("IDDRX2E", 4, "AC"), ("IDDRX4B", 8, "A"), ("IDDRX71A", 7, "A")):
        for letter in letters:
            for c0, e1 in (("34", "38"), ("38", "34")):    # PCLKT2_0 / PCLKT2_1: the two bottom ECLK pads
                p0, p1 = GEAR_PADS[letter][:2]
                qs = lambda u: ", ".join(f".Q{i}({u}q[{i}])" for i in range(nq))
                v = ("module top (clk, clk2, din0, din1, dout);\n  input clk, clk2, din0, din1;\n  output dout;\n"
                     "  wire [7:0] a_q, b_q;\n" + _eclk_head(True) +
                     f"  {prim} u0 (.D(din0), .ECLK(e0), .SCLK(s0), .RST(gnd), .ALIGNWD(gnd), {qs('a_')});\n"
                     f"  {prim} u1 (.D(din1), .ECLK(e1), .SCLK(s1), .RST(gnd), .ALIGNWD(gnd), {qs('b_')});\n"
                     "  reg ra, rb; always @(posedge s0) ra <= ^a_q; always @(posedge s1) rb <= ^b_q;\n"
                     "  assign dout = ra ^ rb;\nendmodule\n")
                names.append(write(out, f"eclk_{prim.lower()}_{letter}_c{c0}", v,
                                   lpf([("clk2", e1), ("din0", p0), ("din1", p1), ("dout", "1")], clk=c0),
                                   f"{prim} bottom pads {p0},{p1}; ECLKSYNC sources pads {c0} + {e1}"))
    return names


# ---- EBR --------------------------------------------------------------------------------------
def ebr_inst(name, site_note, width=9, reg="NOREG", wm="NORMAL", a_src="a", b_src="b", rst="ASYNC", cs="0b000"):
    """DP8KC driven from LFSR vector `l` (fabric registers); returns (verilog lines, XOR-reduced output expr)."""
    pm = (f'.DATA_WIDTH_A({width}), .DATA_WIDTH_B({width}), .REGMODE_A("{reg}"), .REGMODE_B("{reg}"), '
          f'.CSDECODE_A("{cs}"), .CSDECODE_B("{cs}"), .WRITEMODE_A("{wm}"), .WRITEMODE_B("{wm}"), '
          f'.RESETMODE("{rst}"), .GSR("DISABLED")')
    L = lambda i: f"l[{i % 48}]"
    pa = (f".CEA(1'b1), .OCEA(1'b1), .CLKA(clk), .WEA({L(1)}), .CSA0(1'b0), .CSA1(1'b0), .CSA2(1'b0), .RSTA({L(2)}), "
          f".CEB(1'b1), .OCEB(1'b1), .CLKB(clk), .WEB({L(3)}), .CSB0(1'b0), .CSB1(1'b0), .CSB2(1'b0), .RSTB({L(4)}), ")
    dia = ", ".join(f".DIA{i}({L(5 + i)})" for i in range(9))
    dib = ", ".join(f".DIB{i}({L(15 + i)})" for i in range(9))
    ada = ", ".join(f".ADA{i}({L(25 + i)})" for i in range(13))
    adb = ", ".join(f".ADB{i}({L(8 + 2 * i)})" for i in range(13))
    doa = ", ".join(f".DOA{i}({name}_oa[{i}])" for i in range(9))
    dob = ", ".join(f".DOB{i}({name}_ob[{i}])" for i in range(9))
    lines = [f"  wire [8:0] {name}_oa, {name}_ob;",
             f"  DP8KC #({pm}) {name} ({pa}{dia}, {dib}, {ada}, {adb}, {doa}, {dob});"]
    return lines, f"(^{name}_oa) ^ (^{name}_ob)"


def lfsr():
    return ["  reg [47:0] l; always @(posedge clk) l <= {l[46:0], l[47] ^ l[28] ^ l[26] ^ l[0] ^ din};"]


def ebr_specimens(out):
    names = []

    def one(name, insts, note):
        body, outs = [], []
        for nm, site, kw in insts:
            ln, o = ebr_inst(nm, site, **kw)
            body += ln
            outs.append(o)
        v = ("module top (clk, din, dout);\n  input clk, din;\n  output dout;\n" + "\n".join(lfsr()) + "\n" + "\n".join(body) +
             f"\n  reg r; always @(posedge clk) r <= {' ^ '.join(outs)};\n  assign dout = r;\nendmodule\n")
        lp = lpf([("din", "1"), ("dout", "2")]) + [f'LOCATE COMP "{nm}" SITE "EBR_R6C{site}";' for nm, site, _ in insts]
        names.append(write(out, name, v, lp, note))

    for c in EBR_COLS:
        one(f"ebr_site{c}", [("u0", c, {})], f"DP8KC at EBR_R6C{c}")
    for w in (1, 2, 4):
        one(f"ebr_c1_w{w}", [("u0", 1, dict(width=w))], f"DP8KC at EBR_R6C1 width {w}")
    one("ebr_c1_outreg", [("u0", 1, dict(reg="OUTREG"))], "DP8KC at EBR_R6C1 OUTREG")
    one("ebr_c1_wthru", [("u0", 1, dict(wm="WRITETHROUGH"))], "DP8KC at EBR_R6C1 WRITETHROUGH")
    one("ebr_c1_rbw", [("u0", 1, dict(wm="READBEFOREWRITE"))], "DP8KC at EBR_R6C1 READBEFOREWRITE")
    one("ebr_c1_sync", [("u0", 1, dict(rst="SYNC"))], "DP8KC at EBR_R6C1 SYNC reset")
    one("ebr_c1_cs5", [("u0", 1, dict(cs="0b101"))], "DP8KC at EBR_R6C1 CSDECODE 0b101")
    one("ebr_c20_outreg", [("u0", 20, dict(reg="OUTREG"))], "DP8KC at EBR_R6C20 OUTREG")
    # EBR pairs either side of the dummy C13 CIB: second EBR address driven from first's outputs
    for a, b in ((10, 14), (14, 10), (7, 17), (4, 20), (10, 17), (7, 14)):
        body = lfsr()
        la, _ = ebr_inst("u0", a)
        lb, _ = ebr_inst("u1", b)
        lb = [x.replace("l[", "k[") for x in lb]
        v = ("module top (clk, din, dout);\n  input clk, din;\n  output dout;\n" + "\n".join(body) + "\n" + "\n".join(la) +
             "\n  reg [47:0] k; always @(posedge clk) k <= {u0_oa, u0_ob, u0_oa ^ u0_ob, l[47:30]} ^ {u1_ob, 39'b0};\n" +
             "\n".join(lb) + "\n  reg r; always @(posedge clk) r <= (^u1_oa) ^ (^u1_ob) ^ (^u0_ob);\n  assign dout = r;\nendmodule\n")
        lp = lpf([("din", "1"), ("dout", "2")]) + [f'LOCATE COMP "u0" SITE "EBR_R6C{a}";', f'LOCATE COMP "u1" SITE "EBR_R6C{b}";']
        names.append(write(out, f"ebrx_{a}_{b}", v, lp, f"EBR_R6C{a} -> EBR_R6C{b} data crossing C13"))
    return names


# ---- corners --------------------------------------------------------------------------------------
def corner_specimens(out):
    names = []
    corners = {"ul": (CS.MINR, CS.MINC, "T", "L"), "ur": (CS.MINR, CS.MAXC_, "T", "R"),
               "ll": (CS.MAXR_, CS.MINC, "B", "L"), "lr": (CS.MAXR_, CS.MAXC_, "B", "R")}
    opp = {"ul": "lr", "ur": "ll", "ll": "ur", "lr": "ul"}
    for k, (cn, (r, c, ea, eb)) in enumerate(corners.items()):
        for var in range(6):
            rng = random.Random(6000 + 10 * k + var)
            cp = (0 if ea == "T" else 12, 0 if eb == "L" else 21)
            dist = lambda p, cp=cp: abs(CS.pins[p]["row"] - cp[0]) + abs(CS.pins[p]["col"] - cp[1])
            near_pads = sorted(CS.on_edge(ea) + CS.on_edge(eb), key=dist)[:24]
            if var == 0:      # pads of edge A only, FFs hugging the corner
                pa = [p for p in near_pads if CS.pad_edge(CS.pins[p]) == ea][:16]
                tiles = CS.near((r, c), 1)
            elif var == 1:    # pads of edge B only
                pa = [p for p in near_pads if CS.pad_edge(CS.pins[p]) == eb][:16]
                tiles = CS.near((r, c), 1)
            elif var == 2:    # corner pads in, opposite-corner pads out, FFs mid-die
                ocn = opp[cn]
                _, _, oa, ob = corners[ocn]
                ocp = (0 if oa == "T" else 12, 0 if ob == "L" else 21)
                far = sorted(CS.on_edge(oa) + CS.on_edge(ob), key=lambda p: abs(CS.pins[p]["row"] - ocp[0]) + abs(CS.pins[p]["col"] - ocp[1]))[:12]
                pa = near_pads[:10] + far[:10]
                tiles = CS.near(((r + corners[ocn][0]) // 2, (c + corners[ocn][1]) // 2), 4)
            elif var == 3:    # corner pads in/out, FFs at the opposite corner PLCs
                pa = near_pads
                tiles = CS.near(corners[opp[cn]][:2], 2)
            elif var == 4:    # corner pads in, clockwise-neighbour corner pads out, FFs anywhere on the die
                nxt = list(corners)[(k + 1) % 4]
                _, _, na, nb = corners[nxt]
                ncp = (0 if na == "T" else 12, 0 if nb == "L" else 21)
                nxt_pads = sorted(CS.on_edge(na) + CS.on_edge(nb), key=lambda p: abs(CS.pins[p]["row"] - ncp[0]) + abs(CS.pins[p]["col"] - ncp[1]))[:12]
                pa = near_pads[:10] + nxt_pads[:10]
                tiles = CS.PLC
            else:             # corner pads, FFs on the die's far row / far column
                pa = near_pads
                far_r = CS.MAXR_ if ea == "T" else CS.MINR
                far_c = CS.MAXC_ if eb == "L" else CS.MINC
                tiles = [t for t in CS.PLC if t[0] == far_r or t[1] == far_c]
            pa = [p for p in pa if p in CS.USABLE]
            if var not in (2, 4):
                rng.shuffle(pa)
            n = min(10, len(pa) // 2)
            s = [CS.site(rng.choice(tiles), rng) for _ in range(2 * n)]
            nm = CS.emit(out, f"cnr_{cn}_{var}", "coverage6", 6000 + 10 * k + var, CS.ff_lanes(pa[:n], pa[n:2 * n], s[:n], s[n:]))
            tp = os.path.join(out, nm, "design.toml")
            open(tp, "w").write(open(tp).read().replace("coverage2 specimen, profile coverage6", f"coverage6 corner specimen {cn} v{var} (#204)"))
            names.append(nm)
    return names


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=os.path.join(REPO, "corpus", "machxo2", "coverage6"))
    ap.add_argument("--only", nargs="*", help="groups: dll delay eclk ebr cnr")
    a = ap.parse_args()
    groups = {"dll": dll_specimens, "delay": delay_specimens, "eclk": eclk_specimens,
              "ebr": ebr_specimens, "cnr": corner_specimens}
    names = []
    for g, f in groups.items():
        if not a.only or g in a.only:
            names += f(a.out)
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    open(LOG, "w").write("\n".join(names) + "\n")
    print(f"{len(names)} specimens in {a.out}")


if __name__ == "__main__":
    main()
