#!/usr/bin/env python3.15t
"""Generate corpus/machxo2/eclkiso2/<name>/: ECLKSYNCA -> {CLKDIVC + same sink as a target design} specimens (#216).

Lever: the CLKDIVC on ECLKO makes the no-cell twin keep the signal on ECLKI, so the router may also take
ECLKI -> JQ4/5 to the FF / DQSDLLC.CLK sink (the plain no-cell twin routes pad -> JQ0/JQ2 -> fabric instead).
Variants per footprint: 'div' = FF + CLKDIVC (+2 FFs on CDIVX); 'nodiv' = sink only (control).
Build: python3.15t scripts/machxo2_construct_build.py --dir corpus/machxo2/eclkiso2
Twin:  python3.15t scripts/machxo2_cell_twins.py --only <iso2_*> --record
Log:   tmp/logs/machxo2_eclkiso2_specimens.log
"""
import os

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(REPO, "corpus", "machxo2", "eclkiso2")
# (tag, ECLKSYNC site, source kind, pad, sink kind)
SHAPES = [("TE1_pad88_ff", "TECLKSYNC1", "pad", "88", "ff"),
          ("TE0_pad86_dll", "TECLKSYNC0", "pad", "86", "dll"),
          ("TE1_pad88_dll", "TECLKSYNC1", "pad", "88", "dll"),
          ("TE0_bridge_ff", "TECLKSYNC0", "bridge", None, "ff")]
HEAD = "module top (ec0, din, q, lock, oclk, ck2);\n  input ec0, din, ck2;\n  output q, lock, oclk;\n"
GND = "  wire gnd_0; assign gnd_0 = 1'b0; wire vcc_0; assign vcc_0 = 1'b1; wire eo0, dv0, dx0, src;\n"
SRC = {"pad": "  assign src = ec0;\n",
       "bridge": "  ECLKBRIDGECS ub (.CLK0(ec0), .CLK1(ec0), .SEL(gnd_0), .ECSOUT(src));\n"}
ECS = "  ECLKSYNCA ue0 (.ECLKI(src), .STOP(gnd_0), .ECLKO(eo0));\n"
DIV = ("  CLKDIVC #(.DIV(\"4.0\"), .GSR(\"ENABLED\")) uc0 (.CLKI(eo0), .RST(gnd_0), .CDIV1(dv0), .CDIVX(dx0));\n"
       "  wire a, b;\n  FD1S3AX #(.GSR(\"DISABLED\")) s1_1 (.D(din), .CK(dx0), .Q(a));\n"
       "  FD1S3AX #(.GSR(\"DISABLED\")) s1_2 (.D(a), .CK(dx0), .Q(b));\n")
SINK = {"ff": "  wire qr;\n  FD1S3AX #(.GSR(\"DISABLED\")) s2_1 (.D(din), .CK(eo0), .Q(qr));\n  assign q = qr ^ b;\n  assign lock = 1'b0; assign oclk = 1'b0;\n",
        "dll": "  wire del;\n  DQSDLLC u_dll (.CLK(eo0), .RST(gnd_0), .UDDCNTLN(vcc_0), .FREEZE(gnd_0), .DQSDEL(del), .LOCK(lock));\n"
               "  DLLDELC u_del (.CLKI(ck2), .DQSDEL(del), .CLKO(oclk));\n  assign q = b;\n"}
NODIV = "  wire b; assign b = din;\n"


def main():
    for tag, esite, srck, pad, sink in SHAPES:
        for var in ("div", "nodiv"):
            name = f"iso2_{tag}_{var}"
            d = os.path.join(OUT, name)
            os.makedirs(os.path.join(d, "src"), exist_ok=True)
            v = HEAD + GND + SRC[srck] + ECS + (DIV if var == "div" else NODIV) + SINK[sink] + "endmodule\n"
            open(os.path.join(d, "src", "top.v"), "w").write(v)
            lp = []
            for p, s in (("ec0", pad or "86"), ("din", "66"), ("q", "87"), ("lock", "1"), ("oclk", "2")):
                lp.append(f'LOCATE COMP "{p}" SITE "{s}";\nIOBUF PORT "{p}" IO_TYPE=LVCMOS33;')
            lp.append('IOBUF PORT "ck2" IO_TYPE=LVCMOS33;' if sink == "dll" else 'LOCATE COMP "ck2" SITE "38";\nIOBUF PORT "ck2" IO_TYPE=LVCMOS33;')
            if var == "div":
                lp += ['LOCATE COMP "s1_1" SITE "R5C10A";', 'LOCATE COMP "s1_2" SITE "R5C10B";',
                       f'LOCATE COMP "uc0" SITE "{esite.replace("ECLKSYNC", "CLKDIV")}";']
            if sink == "ff":
                lp.append('LOCATE COMP "s2_1" SITE "R5C12A";')
            lp.insert(1, f'LOCATE COMP "ue0" SITE "{esite}";')   # not first/last: twin drops this line from run.tcl
            open(os.path.join(d, "placement.lpf"), "w").write("\n".join(lp) + "\n")
            open(os.path.join(d, "design.toml"), "w").write(
                f'top = "top"\npurpose = "ECLKSYNCA {esite} {srck} {pad} -> {sink}, {var} CLKDIVC (#216)"\nprofile = "eclkiso2"\n')
            print(name)


if __name__ == "__main__":
    main()
