#!/usr/bin/env python3.15t
"""Generate corpus/machxo2/eclkiso3/<name>/: ECLKSYNCA -> {sink + DLLDELC.CLKI on the same pad} specimens (#216).

Lever: DLLDELC.CLKI on the same pad as ECLKSYNCA.ECLKI keeps the no-cell twin's signal on ECLKI, so the
FF / DQSDLLC.CLK sink may also take ECLKI -> JQ (iso2 used CLKDIVC; Diamond still routed the sink via fabric).
Build (main checkout): python3.15t scripts/machxo2_construct_build.py --dir corpus/machxo2/eclkiso3
Twin:  python3.15t scripts/machxo2_cell_twins.py --only <iso3_*> --record
Log:   tmp/logs/machxo2_eclkiso3_specimens.log
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(REPO, "corpus", "machxo2", "eclkiso3")
# (tag, ECLKSYNC site, source kind, pad, sink kind)
SHAPES = [("TE1_pad88_ff", "TECLKSYNC1", "pad", "88", "ff"),
          ("TE0_pad86_dll", "TECLKSYNC0", "pad", "86", "dll"),
          ("TE1_pad88_dll", "TECLKSYNC1", "pad", "88", "dll"),
          ("TE0_bridge_ff", "TECLKSYNC0", "bridge", None, "ff")]
HEAD = "module top (ec0, ck2, q, lock, oclk);\n  input ec0, ck2;\n  output q, lock, oclk;\n"
GND = "  wire gnd_0; assign gnd_0 = 1'b0; wire vcc_0; assign vcc_0 = 1'b1; wire eo0, src, del, dq;\n"
SRC = {"pad": "  assign src = ec0;\n",
       "bridge": "  ECLKBRIDGECS ub (.CLK0(ec0), .CLK1(ec0), .SEL(gnd_0), .ECSOUT(src));\n"}
ECS = "  ECLKSYNCA ue0 (.ECLKI(src), .STOP(gnd_0), .ECLKO(eo0));\n"
DEL = ("  DLLDELC u_del (.CLKI(ec0), .DQSDEL(del), .CLKO(dq));\n"
       "  FD1S3AX #(.GSR(\"DISABLED\")) s3_1 (.D(ck2), .CK(dq), .Q(oclk));\n")
SINK = {"ff": "  FD1S3AX #(.GSR(\"DISABLED\")) s2_1 (.D(ck2), .CK(eo0), .Q(q));\n"
              "  DQSDLLC u_dll (.CLK(ck2), .RST(gnd_0), .UDDCNTLN(vcc_0), .FREEZE(gnd_0), .DQSDEL(del), .LOCK(lock));\n",
        "dll": "  DQSDLLC u_dll (.CLK(eo0), .RST(gnd_0), .UDDCNTLN(vcc_0), .FREEZE(gnd_0), .DQSDEL(del), .LOCK(lock));\n"
               "  assign q = ck2;\n"}


def main():
    for tag, esite, srck, pad, sink in SHAPES:
        name = f"iso3_{tag}"
        d = os.path.join(OUT, name)
        os.makedirs(os.path.join(d, "src"), exist_ok=True)
        open(os.path.join(d, "src", "top.v"), "w").write(HEAD + GND + SRC[srck] + ECS + SINK[sink] + DEL + "endmodule\n")
        lp = []
        for p, s in (("ec0", pad or "86"), ("q", "87"), ("lock", "1"), ("ck2", "38")):
            lp.append(f'LOCATE COMP "{p}" SITE "{s}";\nIOBUF PORT "{p}" IO_TYPE=LVCMOS33;')
        lp.append('IOBUF PORT "oclk" IO_TYPE=LVCMOS33;')   # oclk site left to the router
        if sink == "ff":
            lp.append('LOCATE COMP "s2_1" SITE "R5C12A";')
        lp.insert(1, f'LOCATE COMP "ue0" SITE "{esite}";')   # not first/last: twin drops this line from run.tcl
        open(os.path.join(d, "placement.lpf"), "w").write("\n".join(lp) + "\n")
        open(os.path.join(d, "design.toml"), "w").write(
            f'top = "top"\npurpose = "ECLKSYNCA {esite} {srck} {pad} -> {sink} + DLLDELC.CLKI (#216)"\nprofile = "eclkiso3"\n')
        print(name)


if __name__ == "__main__":
    main()
