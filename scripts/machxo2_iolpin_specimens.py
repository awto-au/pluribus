#!/usr/bin/env python3.15t
"""Generate coverage4 MachXO2 IOLOGIC pin-wiring specimens (#205): corpus/machxo2/coverage4/<name>/.

Gaps in the existing IOLOGIC targets that these close (no other target covers them):
  gear_*   : ODDRX2E/4B/71A with a DISTINCT net per lane (old targets feed all lanes from 2 nets),
             slot C ODDRX2E / IDDRX2E (old targets: slot A only)
  ifsce_E  : IFS1P3DX / OFS1P3DX with fabric CE (SP from a pad) on every edge, two slots each
  both_E   : one pad with an input AND an output register in the same IOLOGIC slot (inout, tri-state)
Build: python3.15t scripts/machxo2_construct_build.py --dir corpus/machxo2/coverage4
Usage: python3.15t scripts/machxo2_iolpin_specimens.py [--out DIR]     Log: tmp/logs/machxo2_iolpin_specimens.log
"""
import argparse
import json
import os

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(REPO, "device-db", "MachXO2", "LCMXO2-1200")
JTAG = {"90", "91", "94", "95"}  # TMS TCK TDI TDO: reserved by sysCONFIG
CLK = {"T": "88", "B": "34", "L": "12", "R": None}   # clock pad per edge (T/B = the diamond-fuzz bank0/bank2 pads)
LOG = os.path.join(REPO, "tmp", "logs", "machxo2_iolpin_specimens.log")
pins = json.load(open(os.path.join(DB, "iodb.json")))["packages"]["TQFP100"]
PADMAXC = max(p["col"] for p in pins.values())


def edge(p):
    if p["col"] == 0:
        return "L"
    if p["col"] >= PADMAXC - 1:
        return "R"
    return "T" if p["row"] == 0 else "B"


def pads(e, letter=None, skip=()):
    """Usable pads on edge e (optionally one PIO letter), lowest pin first."""
    return [k for k in sorted(pins, key=int) if edge(pins[k]) == e and k not in JTAG and k not in skip
            and (letter is None or pins[k]["pio"] == letter)]


def other_pads(e, n):
    """n pads away from edge e, for ports whose IOLOGIC must stay unused."""
    return [k for k in sorted(pins, key=int) if edge(pins[k]) != e and k not in JTAG
            and k not in ("88", "34", "12")][:n]


def write(out, name, v, lp, note):
    d = os.path.join(out, name)
    os.makedirs(os.path.join(d, "src"), exist_ok=True)
    open(os.path.join(d, "src", "top.v"), "w").write(v)
    open(os.path.join(d, "placement.lpf"), "w").write(
        "\n".join(f'LOCATE COMP "{p}" SITE "{s}";\nIOBUF PORT "{p}" IO_TYPE=LVCMOS33;' for p, s in lp) + "\n")
    open(os.path.join(d, "design.toml"), "w").write(
        f'top = "top"\npurpose = "coverage4 IOLOGIC pin specimen: {note} (#205)"\nprofile = "iolpin"\n')
    return name


def gear_out(out, kind, letter):
    """ODDRX2E (4 lanes) / ODDRX4B (8) / ODDRX71A (7) on the top edge, lanes fed by a shift chain (distinct nets)."""
    n = {"ODDRX2E": 4, "ODDRX4B": 8, "ODDRX71A": 7}[kind]
    div = {"ODDRX2E": "2.0", "ODDRX4B": "4.0", "ODDRX71A": "3.5"}[kind]
    o = pads("T", letter, skip=("88",))[0]
    di = other_pads("T", 1)[0]
    lanes = ", ".join(f".D{i}(s[{i}])" for i in range(n))
    v = f"""module top (clk, din, dout);
  input clk, din;
  output dout;
  wire gnd = 1'b0;
  wire eclk_w, sclk_w;
  reg [{n - 1}:0] s;
  always @(posedge clk) s <= {{s[{n - 2}:0], din}};
  ECLKSYNCA u_eclk (.ECLKI(clk), .STOP(gnd), .ECLKO(eclk_w));
  CLKDIVC #(.DIV("{div}"), .GSR("ENABLED")) u_div (.CLKI(eclk_w), .RST(gnd), .CDIV1(), .CDIVX(sclk_w));
  {kind} u0 ({lanes}, .ECLK(eclk_w), .SCLK(sclk_w), .RST(gnd), .Q(dout));
endmodule
"""
    return write(out, f"gear_{kind.lower()}_{letter}_T", v, [("clk", CLK["T"]), ("din", di), ("dout", o)],
                 f"{kind} slot {letter}, distinct net per lane")


def gear_in(out, kind, letter):
    n = {"IDDRX2E": 4, "IDDRX4B": 8, "IDDRX71A": 7}[kind]
    div = {"IDDRX2E": "2.0", "IDDRX4B": "4.0", "IDDRX71A": "3.5"}[kind]
    d = pads("B", letter, skip=("34",))[0]
    outs = other_pads("B", n)
    qs = ", ".join(f".Q{i}(q{i})" for i in range(n))
    v = f"""module top (clk, din, {", ".join(f"out{i}" for i in range(n))});
  input clk, din;
  output {", ".join(f"out{i}" for i in range(n))};
  wire gnd = 1'b0;
  wire eclk_w, sclk_w;
  wire {", ".join(f"q{i}" for i in range(n))};
  ECLKSYNCA u_eclk (.ECLKI(clk), .STOP(gnd), .ECLKO(eclk_w));
  CLKDIVC #(.DIV("{div}"), .GSR("ENABLED")) u_div (.CLKI(eclk_w), .RST(gnd), .CDIV1(), .CDIVX(sclk_w));
  {kind} u0 (.D(din), .ECLK(eclk_w), .SCLK(sclk_w), .RST(gnd), .ALIGNWD(gnd), {qs});
  reg [{n - 1}:0] q;
  always @(posedge sclk_w) q <= {{{", ".join(f"q{i}" for i in reversed(range(n)))}}};
  assign {{{", ".join(f"out{i}" for i in reversed(range(n)))}}} = q;
endmodule
"""
    lp = [("clk", CLK["B"]), ("din", d)] + [(f"out{i}", outs[i]) for i in range(n)]
    return write(out, f"gear_{kind.lower()}_{letter}_B", v, lp, f"{kind} slot {letter}, distinct net per lane")


def ifs_ce(out, e):
    """IFS1P3DX in two slots and OFS1P3DX in two other slots of edge e, SP driven from a fabric net (pad)."""
    clk = CLK[e] or pads(e)[0]
    free = [k for k in pads(e, skip=(clk,))]
    by = {}
    for k in free:
        by.setdefault(pins[k]["pio"], []).append(k)
    il, ol = sorted(by)[:2], sorted(by)[2:4]   # input regs on the first two letters, output regs on the next two
    if len(ol) < 2:
        ol = il
    ce = other_pads(e, 1)[0]
    pi = [by[x][0] for x in il]
    po = [by[x][1] if x in il else by[x][0] for x in ol]
    qo = other_pads(e, 4)[1:3]
    v = f"""module top (clk, ce, i0, i1, o0, o1, q0, q1, p0, p1);
  input clk, ce, i0, i1, o0, o1;
  output q0, q1, p0, p1;
  wire w0, w1;
  IFS1P3DX a0 (.D(i0), .SP(ce), .SCLK(clk), .CD(1'b0), .Q(w0));
  IFS1P3DX a1 (.D(i1), .SP(ce), .SCLK(clk), .CD(1'b0), .Q(w1));
  reg r0, r1, r2, r3;
  always @(posedge clk) begin r0 <= w0; r1 <= w1; r2 <= o0; r3 <= o1; end
  assign q0 = r0;
  assign q1 = r1;
  OFS1P3DX b0 (.D(r2), .SP(ce), .SCLK(clk), .CD(1'b0), .Q(p0));
  OFS1P3DX b1 (.D(r3), .SP(ce), .SCLK(clk), .CD(1'b0), .Q(p1));
endmodule
"""
    far = other_pads(e, 8)
    lp = [("clk", clk), ("ce", far[0]), ("i0", pi[0]), ("i1", pi[1]), ("o0", far[1]), ("o1", far[2]),
          ("q0", far[3]), ("q1", far[4]), ("p0", po[0]), ("p1", po[1])]
    del qo
    return write(out, f"ifsce_{e}", v, lp, "IFS1P3DX/OFS1P3DX with fabric CE")


def both(out, e):
    """Bidirectional pad: OFS1P3DX drives it (tri-stated by oe), IFS1P3DX reads it, same IOLOGIC slot."""
    clk = CLK[e] or pads(e)[0]
    io = pads(e, skip=(clk,))[0]
    far = other_pads(e, 4)
    v = """module top (clk, d, oe, io, q);
  input clk, d, oe;
  inout io;
  output q;
  reg d_r;
  wire ow, iw;
  always @(posedge clk) d_r <= d;
  OFS1P3DX o0 (.D(d_r), .SP(1'b1), .SCLK(clk), .CD(1'b0), .Q(ow));
  assign io = oe ? ow : 1'bz;
  IFS1P3DX i0 (.D(io), .SP(1'b1), .SCLK(clk), .CD(1'b0), .Q(iw));
  reg q_r;
  always @(posedge clk) q_r <= iw;
  assign q = q_r;
endmodule
"""
    lp = [("clk", clk), ("d", far[0]), ("oe", far[1]), ("io", io), ("q", far[2])]
    return write(out, f"both_{e}", v, lp, "input and output register in one IOLOGIC slot")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=os.path.join(REPO, "corpus", "machxo2", "coverage4"))
    a = ap.parse_args()
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    names = [gear_out(a.out, "ODDRX2E", "A"), gear_out(a.out, "ODDRX2E", "C"),
             gear_out(a.out, "ODDRX4B", "A"), gear_out(a.out, "ODDRX71A", "A"),
             gear_in(a.out, "IDDRX2E", "A"), gear_in(a.out, "IDDRX2E", "C"),
             gear_in(a.out, "IDDRX4B", "A"), gear_in(a.out, "IDDRX71A", "A")]
    names += [ifs_ce(a.out, e) for e in "LRTB"] + [both(a.out, e) for e in "LRTB"]
    with open(LOG, "w") as fh:
        fh.write("\n".join(names) + "\n")
    print(f"{len(names)} specimens in {a.out}")


if __name__ == "__main__":
    main()
