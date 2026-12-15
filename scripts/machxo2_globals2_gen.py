#!/usr/bin/env python3.15t
"""Generate MachXO2 specimens for the global clock network faults (#109).

    python3.15t scripts/machxo2_globals2_gen.py
    python3.15t scripts/machxo2_construct_build.py --dir corpus/machxo2/globals2

Minimal pairs (LCMXO2-1200HC-5TG100C, pads LOCATEd; clkN = N independent pad clock domains):
  clk1 clk2 clk3 clk5 clk8  spine usage ladder: which spines/taps carry config bits
  noclk                     negative control: no clock anywhere (is the tap enable bit clear?)
  ecs_sync                  ECLKBRIDGECS -> ECLKSYNCA(STOP=0) -> FF (cell instantiated)
  dcca_ce                   DCCA with a pad CE (vs CE=1 in old target dcca)
  pllrefcs_same             PLLREFCS with CLK1 tied to the same pad (is the REFCLK1 arc still present?)
"""
import os
import sys

REPO = os.environ.get("PLURIBUS_REPO") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(REPO, "corpus", "machxo2", "globals2")
PINS = [48, 30, 77, 84, 47, 49, 51, 52, 53, 54, 57, 58, 59, 60, 61, 62, 63, 64, 65, 66, 67, 68, 69, 70]


def clkn(n):
    ports = ["input wire clk"] + [f"input wire clk{i}" for i in range(1, n)] + [
        "input wire rst", "input wire ce", "input wire d", "output wire q"]
    names = [("clk", 88)] + [(f"clk{i}", PINS[i - 1]) for i in range(1, n)]
    k = len(names) - 1
    names += [("rst", PINS[k]), ("ce", PINS[k + 1]), ("d", PINS[k + 2]), ("q", PINS[k + 3])]
    body = ""
    for i in range(n):
        c = "clk" if i == 0 else f"clk{i}"
        body += (f"reg [99:0] r{i};\nalways @(posedge {c}) if (rst) r{i} <= 0; "
                 f"else if (ce) r{i} <= {{r{i}[98:0], d}};\n")
    body += "reg qr; always @(posedge clk) qr <= ^{" + ", ".join(f"r{i}[99]" for i in range(n)) + "};\nassign q = qr;\n"
    return ports, names, body


def noclk():
    ports = [f"input wire a{i}" for i in range(6)] + ["output wire q0", "output wire q1"]
    names = [(f"a{i}", PINS[i]) for i in range(6)] + [("q0", PINS[6]), ("q1", PINS[7])]
    body = "assign q0 = ^{a0, a1, a2, a3} & a4;\nassign q1 = (a0 & a5) | (a1 ^ a2);\n"
    return ports, names, body


def ecs_sync():
    ports = ["input wire clk", "output wire q"]
    names = [("clk", 88), ("q", PINS[0])]
    body = ("wire gnd = 1'b0;\nwire ecs, eclk;\n"
            "ECLKBRIDGECS u0 (.CLK0(clk), .CLK1(clk), .SEL(gnd), .ECSOUT(ecs));\n"
            "ECLKSYNCA u1 (.ECLKI(ecs), .STOP(gnd), .ECLKO(eclk));\n"
            "reg qr; always @(posedge eclk) qr <= ~qr;\nassign q = qr;\n")
    return ports, names, body


def dcca_ce():
    ports = ["input wire clk", "input wire en", "output wire q"]
    names = [("clk", 88), ("en", PINS[0]), ("q", PINS[1])]
    body = ("wire clko;\nDCCA u0 (.CLKI(clk), .CE(en), .CLKO(clko));\n"
            "reg qr; always @(posedge clko) qr <= ~qr;\nassign q = qr;\n")
    return ports, names, body


def pllrefcs_same():
    ports = ["input wire clk", "output wire q"]
    names = [("clk", 88), ("q", PINS[0])]
    body = ("wire gnd = 1'b0, vcc = 1'b1;\nwire ref, op, lk;\n"
            "PLLREFCS u_ref (.CLK0(clk), .CLK1(clk), .SEL(gnd), .PLLCSOUT(ref));\n"
            "EHXPLLJ #(.CLKOP_DIV(1), .CLKFB_DIV(1), .CLKI_DIV(1), .FEEDBK_PATH(\"CLKOP\"), .CLKOP_ENABLE(\"ENABLED\")) u_pll (\n"
            "    .CLKI(ref), .CLKFB(op), .RST(gnd), .STDBY(gnd), .RESETM(gnd), .RESETC(gnd), .RESETD(gnd),\n"
            "    .PHASESEL1(gnd), .PHASESEL0(gnd), .PHASEDIR(gnd), .PHASESTEP(gnd), .LOADREG(gnd),\n"
            "    .PLLWAKESYNC(gnd), .ENCLKOP(vcc), .ENCLKOS(gnd), .ENCLKOS2(gnd), .ENCLKOS3(gnd),\n"
            "    .CLKOP(op), .LOCK(lk));\n"
            "reg qr; always @(posedge clk) qr <= lk;\nassign q = qr;\n")
    return ports, names, body


KINDS = {"pllrefcs_same": pllrefcs_same, "clk1": lambda: clkn(1), "clk2": lambda: clkn(2), "clk3": lambda: clkn(3), "clk5": lambda: clkn(5),
         "clk8": lambda: clkn(8), "noclk": noclk, "ecs_sync": ecs_sync, "dcca_ce": dcca_ce}


def main():
    for kind in sys.argv[1:] or KINDS:
        ports, names, body = KINDS[kind]()
        d = os.path.join(OUT, kind)
        os.makedirs(os.path.join(d, "src"), exist_ok=True)
        with open(os.path.join(d, "src", "top.v"), "w") as fh:
            fh.write("module top (\n    " + ",\n    ".join(ports) + "\n);\n" + body + "endmodule\n")
        with open(os.path.join(d, "placement.lpf"), "w") as fh:
            fh.write("".join(f'LOCATE COMP "{n}" SITE "{s}";\nIOBUF PORT "{n}" IO_TYPE=LVCMOS33;\n' for n, s in names))
        with open(os.path.join(d, "design.toml"), "w") as fh:
            fh.write(f'top = "top"\npurpose = "global network: {kind}"\nconstruct = "globals2"\nvariant = "{kind}"\n')
        print("wrote", d)


if __name__ == "__main__":
    main()
