#!/usr/bin/env python3.15t
"""Generate MachXO2 gearing specimens (#205): corpus/machxo2/coverage7-scratch/<name>/.

Matrix: {ODDRX2E, ODDRX4B, ODDRX71A, IDDRX2E, IDDRX4B, IDDRX71A} x edge {T,B,L,R} x pad slot {A,C},
every lane on a DISTINCT net (output: shift chain per lane; input: one registered output pad per lane).
Result (Diamond par, 2026-12-15, #205): only ODDRX2E/4B/71A on T and IDDRX2E/4B/71A on B place (slot C: x2 only, ODDR2/IDDR2).
Every other edge/slot is rejected by par (IOLOGIC site type TIOLOGIC/TSIOLOGIC=output gearing, BIOLOGIC/BSIOLOGIC=input
gearing; L/R sites are IOLOGIC/RIOLOGIC with no gearing). The 8 legal ones equal coverage4's gear_* set, so no coverage7 gate set.
Build: python3.15t scripts/machxo2_construct_build.py --dir corpus/machxo2/coverage7-scratch
Usage: python3.15t scripts/machxo2_gearing_specimens.py [--out DIR]     Log: tmp/logs/machxo2_gearing_specimens.log
"""
import argparse
import os

import machxo2_iolpin_specimens as S

LOG = os.path.join(S.REPO, "tmp", "logs", "machxo2_gearing_specimens.log")
OUT = {"ODDRX2E": (4, "2.0"), "ODDRX4B": (8, "4.0"), "ODDRX71A": (7, "3.5")}
INP = {"IDDRX2E": (4, "2.0"), "IDDRX4B": (8, "4.0"), "IDDRX71A": (7, "3.5")}


def clkpad(e):
    return S.CLK[e] or S.pads(e)[0]


def spec(out, kind, letter, e):
    n, div = (OUT.get(kind) or INP[kind])
    clk = clkpad(e)
    gp = S.pads(e, letter, skip=(clk,))
    if not gp:
        return None
    g = gp[0]
    far = S.other_pads(e, n + 1)
    if kind in OUT:
        lanes = ", ".join(f".D{i}(s[{i}])" for i in range(n))
        body = f"""  reg [{n - 1}:0] s;
  always @(posedge clk) s <= {{s[{n - 2}:0], din}};
  {kind} u0 ({lanes}, .ECLK(eclk_w), .SCLK(sclk_w), .RST(gnd), .Q(dout));"""
        v = f"""module top (clk, din, dout);
  input clk, din;
  output dout;
  wire gnd = 1'b0;
  wire eclk_w, sclk_w;
  ECLKSYNCA u_eclk (.ECLKI(clk), .STOP(gnd), .ECLKO(eclk_w));
  CLKDIVC #(.DIV("{div}"), .GSR("ENABLED")) u_div (.CLKI(eclk_w), .RST(gnd), .CDIV1(), .CDIVX(sclk_w));
{body}
endmodule
"""
        lp = [("clk", clk), ("din", far[0]), ("dout", g)]
    else:
        outs = [f"out{i}" for i in range(n)]
        qs = ", ".join(f".Q{i}(q{i})" for i in range(n))
        v = f"""module top (clk, din, {", ".join(outs)});
  input clk, din;
  output {", ".join(outs)};
  wire gnd = 1'b0;
  wire eclk_w, sclk_w;
  wire {", ".join(f"q{i}" for i in range(n))};
  ECLKSYNCA u_eclk (.ECLKI(clk), .STOP(gnd), .ECLKO(eclk_w));
  CLKDIVC #(.DIV("{div}"), .GSR("ENABLED")) u_div (.CLKI(eclk_w), .RST(gnd), .CDIV1(), .CDIVX(sclk_w));
  {kind} u0 (.D(din), .ECLK(eclk_w), .SCLK(sclk_w), .RST(gnd), .ALIGNWD(gnd), {qs});
  reg [{n - 1}:0] q;
  always @(posedge sclk_w) q <= {{{", ".join(f"q{i}" for i in reversed(range(n)))}}};
  assign {{{", ".join(reversed(outs))}}} = q;
endmodule
"""
        lp = [("clk", clk), ("din", g)] + [(f"out{i}", far[i]) for i in range(n)]
    return S.write(out, f"gear7_{kind.lower()}_{letter}_{e}", v, lp, f"{kind} slot {letter} edge {e}, distinct net per lane")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=os.path.join(S.REPO, "corpus", "machxo2", "coverage7"))
    a = ap.parse_args()
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    names = [x for k in list(OUT) + list(INP) for e in "TBLR" for l in "AC" if (x := spec(a.out, k, l, e))]
    for nm in names:   # S.write labels the purpose coverage4
        p = os.path.join(a.out, nm, "design.toml")
        t = open(p).read().replace("coverage4", "coverage7")
        open(p, "w").write(t)
    open(LOG, "w").write("\n".join(names) + "\n")
    print(f"{len(names)} specimens in {a.out}")


if __name__ == "__main__":
    main()
