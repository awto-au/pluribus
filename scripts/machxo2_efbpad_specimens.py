#!/usr/bin/env python3.15t
"""Generate MachXO2 EFB-pad specimens: corpus/machxo2/efbpad1/<name>/ (gitignored, built by Diamond), #228.

Question: does an input pad on an EFB pad site with NO EFB and no fabric load lift a false EFB connection
(lifters/machxo2_lift.py `_pad_feeds_only_hard_ip`, #223)?
Pad-hardwired EFB inputs (LCMXO2-1200 TQFP100): SPISCK 31, SPIMISO 32, SPIMOSI 49, UFMSN 48, I2C1SCL 86, I2C1SDA 85.
  noefb_<pad>_<keep>  no EFB; unloaded input LOCed on the site, kept by <keep> (plain|skeep|ib|ff|load|pass)
  noefb_all_<keep>    all six sites at once
  ufm_<mode>          UFM-only EFB (control): all six pads LOCed, EFB inputs pad-driven, no fabric load
  ufmload_<pad>       UFM-only EFB, one pad also loaded into a fabric FF (6 ORACLE_ONLY pips before the #228 lift fix)
  ufmconst_noout/out  UFM-only EFB, WB tied 0, six pads loaded; noout: Diamond removes the EFB, out: WBACKO read
Build: python3.15t scripts/machxo2_construct_build.py --dir corpus/machxo2/efbpad1
Usage: python3.15t scripts/machxo2_efbpad_specimens.py [--out DIR] [--keeps plain skeep ib ff]
"""
import argparse
import os
import random
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import machxo2_coverage10_specimens as C10  # noqa: E402

PADS = {"sck": "31", "miso": "32", "mosi": "49", "ufmsn": "48", "i1scl": "86", "i1sda": "85"}
EFB_PORT = {"sck": "SPISCKI", "miso": "SPIMISOI", "mosi": "SPIMOSII", "ufmsn": "UFMSN", "i1scl": "I2C1SCLI", "i1sda": "I2C1SDAI"}
KEEPS = ("plain", "skeep", "ib", "ff")   # Diamond clips all four (no pad configured); kept as evidence, all-pads only
LOADS = ("load", "pass")   # pad IS loaded (fabric FF / output pad): JQ routed, must lift no EFB join
FFK = 'FD1S3AX #(.GSR("DISABLED")) %s (.D(%s), .CK(clk), .Q(%s)) /* synthesis syn_preserve=1 */;'


def design(seed, pads):
    d = C10.D(random.Random(seed), auto=False)
    d.loads = []
    d.pool = [p for p in d.pool if p not in PADS.values()]
    return d


def keep_lines(d, port, keep):
    if keep == "plain":
        return
    if keep == "load":
        d.loads.append(d.ff(port, tag=f"ld_{port}", loc=False))
        return
    if keep == "pass":
        d.outs.append((f"o_{port}", None))
        d.v.append(f"  assign o_{port} = {port};")
        return
    if keep == "skeep":
        d.v.append(f"  wire k_{port} /* synthesis syn_keep=1 */; assign k_{port} = {port};")
    elif keep == "ib":
        d.v.append(f"  wire k_{port}; IB ib_{port} (.I({port}), .O(k_{port})) /* synthesis syn_noprune=1 */;")
    elif keep == "ff":
        d.v.append(f"  wire q_{port}; " + FFK % (f"kf_{port}", port, f"q_{port}"))


def noefb(out, pads, keep, name):
    d = design(23000 + len(name), pads)
    b = d.lfsr_bank(24, d.inp("din"), loc=False)
    for p in pads:
        d.ins.append((p, PADS[p]))
        keep_lines(d, p, keep)
    d.sink([d.ff(x, tag="o", loc=False) for x in b[-4:]] + d.loads)
    return d.write(out, name, f"no EFB, unloaded input pads {pads} on EFB sites, keep={keep}")


def ufm(out, name, loaded=()):
    d = design(23100 + len(name), list(PADS))
    b = d.lfsr_bank(60, d.inp("din"), loc=False)
    for p in PADS:
        d.ins.append((p, PADS[p]))
    ld = [d.ff(p, tag="ld", loc=False) for p in loaded]
    o = [d.wire(f"wo{i}") for i in range(8)] + [d.wire(n) for n in ("wack", "i1irq", "i2irq", "spirq", "tcint", "tcoc", "ufmirq")]
    wb = ", ".join(f".WBADRI{i}({b[i]})" for i in range(8)) + ", " + ", ".join(f".WBDATI{i}({b[8 + i]})" for i in range(8))
    plli = ", ".join(f".PLL0DATI{i}(1'b0)" for i in range(8)) + ", .PLL0ACKI(1'b0), " + \
        ", ".join(f".PLL1DATI{i}(1'b0)" for i in range(8)) + ", .PLL1ACKI(1'b0)"
    pm = ('.EFB_I2C1("DISABLED"), .EFB_I2C2("DISABLED"), .EFB_SPI("DISABLED"), .EFB_TC("DISABLED"), .EFB_UFM("ENABLED"),'
          ' .SPI_MODE("SLAVE"), .EFB_WB_CLK_FREQ("100.0"), .DEV_DENSITY("1200L")')
    d.ins.append(("i2scl", None))
    d.ins.append(("i2sda", None))
    d.ins.append(("spiscsn", None))
    d.v.append(
        f"  EFB #({pm}) u_efb (.WBCLKI(clk), .WBRSTI({b[37]}), .WBCYCI({b[38]}), .WBSTBI({b[39]}), .WBWEI({b[40]}), {wb}, {plli},"
        f" .I2C1SCLI(i1scl), .I2C1SDAI(i1sda), .I2C2SCLI(i2scl), .I2C2SDAI(i2sda),"
        f" .SPISCKI(sck), .SPIMISOI(miso), .SPIMOSII(mosi), .SPISCSN(spiscsn), .TCCLKI(1'b0), .TCRSTN(1'b0), .TCIC(1'b0), .UFMSN(ufmsn),"
        f" {', '.join(f'.WBDATO{i}({o[i]})' for i in range(8))}, .WBACKO({o[8]}), .I2C1IRQO({o[9]}), .I2C2IRQO({o[10]}),"
        f" .SPIIRQO({o[11]}), .TCINT({o[12]}), .TCOC({o[13]}), .WBCUFMIRQ({o[14]}));")
    d.sink([d.ff(x, tag="o", loc=False) for x in o] + ld)
    return d.write(out, name, f"UFM-only EFB, all six EFB input pads LOCed, loaded into fabric: {list(loaded)}")


def ufmconst(out, name, efb=True, use_out=False):
    """Six EFB pads loaded into fabric FFs; EFB (UFM only) has every WB / PLL / TC input tied 0; use_out reads WBACKO.
    With no output used Diamond removes the EFB ("EFB used: No"); efb=False is the no-EFB reference."""
    d = design(23200, list(PADS))
    b = d.lfsr_bank(24, d.inp("din"), loc=False)
    for p in PADS:
        d.ins.append((p, PADS[p]))
    d.ins.append(("i2scl", None))
    d.ins.append(("i2sda", None))
    d.ins.append(("spiscsn", None))
    ld = [d.ff(p, tag=f"ld_{p}", loc=False) for p in PADS]
    ack = d.wire("wack")
    if efb:
        z = "1'b0"
        pm = ('.EFB_I2C1("DISABLED"), .EFB_I2C2("DISABLED"), .EFB_SPI("DISABLED"), .EFB_TC("DISABLED"), .EFB_UFM("ENABLED"),'
              ' .SPI_MODE("SLAVE"), .EFB_WB_CLK_FREQ("100.0"), .DEV_DENSITY("1200L")')
        wb = ", ".join(f".WBADRI{i}({z})" for i in range(8)) + ", " + ", ".join(f".WBDATI{i}({z})" for i in range(8))
        plli = ", ".join(f".PLL0DATI{i}({z})" for i in range(8)) + f", .PLL0ACKI({z}), " + \
            ", ".join(f".PLL1DATI{i}({z})" for i in range(8)) + f", .PLL1ACKI({z})"
        d.v.append(
            f"  EFB #({pm}) u_efb (.WBCLKI(clk), .WBRSTI({z}), .WBCYCI({z}), .WBSTBI({z}), .WBWEI({z}), {wb}, {plli},"
            f" .I2C1SCLI(i1scl), .I2C1SDAI(i1sda), .I2C2SCLI(i2scl), .I2C2SDAI(i2sda),"
            f" .SPISCKI(sck), .SPIMISOI(miso), .SPIMOSII(mosi), .SPISCSN(spiscsn), .TCCLKI({z}), .TCRSTN({z}), .TCIC({z}), .UFMSN(ufmsn){', .WBACKO(' + ack + ')' if use_out else ''});")
    d.sink([d.ff(x, tag="o", loc=False) for x in b[-4:]] + ld + ([d.ff(ack, tag="ak", loc=False)] if use_out else []))
    return d.write(out, name, f"{'UFM-only EFB, WB tied 0' if efb else 'no EFB'}, six EFB pads also loaded into fabric, out used: {use_out}")


def specimens(out, keeps):
    names = []
    for keep in keeps:
        if keep in LOADS:
            for p in PADS:
                names.append(noefb(out, [p], keep, f"noefb_{p}_{keep}"))
        names.append(noefb(out, list(PADS), keep, f"noefb_all_{keep}"))
    names.append(ufm(out, "ufm_unloaded"))
    names.append(ufmconst(out, "ufmconst_noout"))
    names.append(ufmconst(out, "ufmconst_out", use_out=True))
    for p in PADS:
        names.append(ufm(out, f"ufmload_{p}", [p]))
    return names


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=os.path.join(REPO, "corpus", "machxo2", "efbpad1"))
    ap.add_argument("--keeps", nargs="*", default=list(KEEPS + LOADS))
    a = ap.parse_args()
    names = specimens(a.out, a.keeps)
    print(f"{len(names)} specimens in {a.out}")


if __name__ == "__main__":
    main()
