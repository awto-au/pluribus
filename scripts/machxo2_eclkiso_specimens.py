#!/usr/bin/env python3.15t
"""Generate corpus/machxo2/eclkiso/<name>/: ONE ECLKSYNCA -> CLKDIVC chain per specimen (#216).

Each specimen reproduces one (ECLKSYNC site, pad, CLKDIV site) shape that coverage10 clkm_* uses; everything else is
2 LOCATEd FFs + 2 LOCATEd pads, so removing the ECLKSYNCA (cell_twins) cannot re-route unrelated tiles.
Build: python3.15t scripts/machxo2_construct_build.py --dir corpus/machxo2/eclkiso
Twin:  python3.15t scripts/machxo2_cell_twins.py --only <eclkiso_*> --record
Log:   tmp/logs/machxo2_eclkiso_specimens.log
"""
import os

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(REPO, "corpus", "machxo2", "eclkiso")
# (ECLKSYNC site, pad pin): side T = top (fabric route JECLKCIB*), B = bottom (pad route JINECK*)
SHAPES = [("BECLKSYNC0", "34"), ("BECLKSYNC1", "38"), ("TECLKSYNC0", "12"), ("TECLKSYNC0", "20"),
          ("TECLKSYNC0", "63"), ("TECLKSYNC1", "12"), ("TECLKSYNC1", "20"),
          ("TECLKSYNC1", "63")]   # TE1 pad63: coverage11 pcx_30_3/pcx_36_3 chain 1
V = """module top (ec0, din, q);
  input ec0, din;
  output q;
  wire gnd_0; assign gnd_0 = 1'b0; wire eo0, dv0, dx0;
  ECLKSYNCA ue0 (.ECLKI(ec0), .STOP(gnd_0), .ECLKO(eo0));
  CLKDIVC #(.DIV("4.0"), .GSR("ENABLED")) uc0 (.CLKI(eo0), .RST(gnd_0), .CDIV1(dv0), .CDIVX(dx0));
  wire a, b;
  FD1S3AX #(.GSR("DISABLED")) s0_1 (.D(din), .CK(dx0), .Q(a));
  FD1S3AX #(.GSR("DISABLED")) s0_2 (.D(a), .CK(dx0), .Q(b));
  assign q = b;
endmodule
"""


def main():
    for esite, pad in SHAPES:
        name = f"eclkiso_{esite[:2]}{esite[-1]}_pad{pad}".replace("ECLKSYNC", "")
        d = os.path.join(OUT, name)
        os.makedirs(os.path.join(d, "src"), exist_ok=True)
        open(os.path.join(d, "src", "top.v"), "w").write(V)
        cd = esite.replace("ECLKSYNC", "CLKDIV")
        lp = [f'LOCATE COMP "{p}" SITE "{s}";\nIOBUF PORT "{p}" IO_TYPE=LVCMOS33;' for p, s in
              (("ec0", pad), ("din", "66"), ("q", "87"))]
        lp += ['LOCATE COMP "s0_1" SITE "R5C10A";', 'LOCATE COMP "s0_2" SITE "R5C10B";',
               f'LOCATE COMP "ue0" SITE "{esite}";', f'LOCATE COMP "uc0" SITE "{cd}";']
        open(os.path.join(d, "placement.lpf"), "w").write("\n".join(lp) + "\n")
        open(os.path.join(d, "design.toml"), "w").write(
            f'top = "top"\npurpose = "isolated ECLKSYNCA {esite} (pad {pad}) -> CLKDIVC {cd}, 2 FFs (#216)"\nprofile = "eclkiso"\n')
        print(name)


if __name__ == "__main__":
    main()
