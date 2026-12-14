#!/usr/bin/env python3.15t
"""Diamond oracle for MachXO2 IOLOGIC DDR enums: input (IDDRXE) vs output (ODDRXE), clock inversion, reset (#127).

Each variant is one minimal Diamond build; the native decode of its bitstream gives the
IOLOGIC / PIO enum lines.  The table of decoded enums goes to tmp/iddr_oracle/results.json
and the log; findings are recorded in issue #127.

    python3.15t scripts/iddr_oracle.py [--force]

Work dir tmp/iddr_oracle/<variant>/ ; log tmp/logs/iddr_oracle.log.
Diamond is single-seat: heavy_guard lock + RAM gate before every build; stall/overall limits
are efb_oracle's (measured 5-6 s per PAR+Bitgen of a one-primitive design).
"""
import argparse
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))
import efb_oracle as E  # noqa: E402
import heavy_guard  # noqa: E402
import native_config  # noqa: E402
import toolchain  # noqa: E402

WORK = REPO / "tmp" / "iddr_oracle"
LOG = REPO / "tmp" / "logs" / "iddr_oracle.log"
E.LOG = LOG

IN_PINS = [("clk", 88), ("d0", 87), ("rst", 85)]
OUT_PINS = [("out0", 84), ("out1", 83)]

# name -> (module body).  gnd/vcc wires are available.
VARIANTS = {
    "iddr_plain": "IDDRXE u0 (.D(d0), .SCLK(clk), .RST(gnd), .Q0(q0), .Q1(q1));",
    "iddr_nclk": "IDDRXE u0 (.D(d0), .SCLK(~clk), .RST(gnd), .Q0(q0), .Q1(q1));",
    "iddr_rst": "IDDRXE u0 (.D(d0), .SCLK(clk), .RST(rst), .Q0(q0), .Q1(q1));",
    "oddr_plain": "ODDRXE u0 (.D0(d0), .D1(rst), .SCLK(clk), .RST(gnd), .Q(q0));",
    "oddr_nclk": "ODDRXE u0 (.D0(d0), .D1(rst), .SCLK(~clk), .RST(gnd), .Q(q0));",
    "oddr_rst": "ODDRXE u0 (.D0(d0), .D1(rst), .SCLK(clk), .RST(rst), .Q(q0));",
}


def verilog(body):
    is_iddr = body.startswith("IDDR")
    out = "assign out0 = r0; assign out1 = r1;" if is_iddr else "assign out0 = q0; assign out1 = 1'b0;"
    reg = ("reg r0, r1; always @(posedge clk) begin r0 <= q0; r1 <= q1; end" if is_iddr else "")
    return f"""module fuzz (input wire clk, input wire d0, input wire rst, output wire out0, output wire out1);
wire gnd = 1'b0;
wire q0, q1;
{body}
{reg}
{out}
endmodule
"""


def lpf():
    t = "BLOCK RESETPATHS;\nBLOCK ASYNCPATHS;\n\n"
    for p, s in IN_PINS + OUT_PINS:
        t += f'LOCATE COMP "{p}" SITE "{s}";\nIOBUF PORT "{p}" IO_TYPE=LVCMOS33;\n\n'
    return t + 'FREQUENCY PORT "clk" 100.000000 MHz;\n'


def iolog_lines(text):
    return sorted(ln for ln in text.splitlines() if re.match(r"enum: (IOLOGIC\w\.|PIO\w\.DATAMUX)", ln))


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    log = E.setup_logging()
    results = {}
    for name, body in VARIANTS.items():
        d = WORK / name
        d.mkdir(parents=True, exist_ok=True)
        (d / "fuzz.v").write_text(verilog(body))
        (d / "fuzz.lpf").write_text(lpf())
        (d / "fuzz.ldf").write_text(E.LDF % E.STY)
        (d / "run.tcl").write_text(E.TCL)
        bit = d / "impl1" / "fuzz_impl1.bit"
        if a.force or not bit.exists():
            heavy_guard.wait_available(log, f"diamond iddr {name}")
            with heavy_guard.heavy_lock(f"iddr_oracle {name}", log):
                ok, el, detail = E.run_diamond(d, log)
            log.info("build %s: ok=%s took %.1fs %s", name, ok, el, detail)
            if not ok:
                continue
        text, _pb, _b = native_config.config_from_file(
            str(bit), device=E.DEVICE, db_root=toolchain.trellis_dbroot())
        results[name] = iolog_lines(text)
        log.info("%s: %s", name, results[name])
    base = {k: set(v) for k, v in results.items()}
    for name in results:
        ref = "iddr_plain" if name.startswith("iddr") else "oddr_plain"
        if name != ref and ref in base:
            log.info("%s vs %s: only-here %s only-ref %s", name, ref,
                     sorted(base[name] - base[ref]), sorted(base[ref] - base[name]))
    WORK.mkdir(parents=True, exist_ok=True)
    (WORK / "results.json").write_text(json.dumps(results, indent=1, sort_keys=True))
    return 0 if len(results) == len(VARIANTS) else 1


if __name__ == "__main__":
    sys.exit(main())
