#!/usr/bin/env python3.15t
"""V07 SPI-path check after a lift (replaces `grep -c SPI V07.v`, which counted stale overlay names; #210).

    python3.15t scripts/v07_spi_check.py [--db tmp/board_loop/V07/pluribus.db] [--v tmp/board_loop/V07/V07.v]

Fails (exit 1) unless: every EFB fabric input the SPI/WISHBONE path uses has a net, the SPI pad ports are
named in V07.v, the EFB SPI block (sel 0x54) is decoded, and the EHXPLLJ that clocks the WISHBONE
master (CLKOS2) is a cell, not an off-fabric input port. Log: tmp/logs/v07_spi_check.log.
"""
import argparse
import logging
import os
import re
import sqlite3
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EFB_INPUTS = (["SPISCSN", "WBCLKI", "WBSTBI", "WBCYCI", "WBWEI"]
              + [f"WBADRI{i}" for i in range(8)] + [f"WBDATI{i}" for i in range(8)])
EFB_OUTPUTS = ["WBACKO"] + [f"WBDATO{i}" for i in range(8)]
PAD_PORTS = ["spi_cs_n", "spi_sck", "spi_miso", "spi_mosi"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.path.join(REPO, "tmp/board_loop/V07/pluribus.db"))
    ap.add_argument("--v", default=os.path.join(REPO, "tmp/board_loop/V07/V07.v"))
    a = ap.parse_args()
    os.makedirs(os.path.join(REPO, "tmp/logs"), exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                        handlers=[logging.FileHandler(os.path.join(REPO, "tmp/logs/v07_spi_check.log")),
                                  logging.StreamHandler(sys.stdout)])
    log = logging.getLogger()
    c = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
    ports = {re.sub(r"^J", "", p): n for p, n in c.execute("SELECT port, net FROM hard_cell_ports WHERE cell='EFB'")}
    fails = [f"EFB {p}: no net" for p in EFB_INPUTS + EFB_OUTPUTS if not ports.get(p)]
    v = open(a.v).read()
    fails += [f"V07.v: port {p} missing" for p in PAD_PORTS if not re.search(rf"\b{p}\b", v)]
    if not re.search(r"EFB_SPI\s*\(\s*\"ENABLED\"", v):
        fails.append("V07.v: EFB_SPI not ENABLED")
    # #221 regression: an INT_DIVD PLL lifted as route-through turned its clocks into input ports
    if not c.execute("SELECT 1 FROM hard_ip WHERE prim='EHXPLLJ'").fetchone() or not re.search(r"\bEHXPLLJ\b", v):
        fails.append("EHXPLLJ: PLL cell missing (WB clock CLKOS2 unsourced)")
    n_ok = len(EFB_INPUTS) + len(EFB_OUTPUTS) + len(PAD_PORTS) + 2 - len(fails)
    log.info("V07 SPI path: %d / %d checks pass", n_ok, n_ok + len(fails))
    for f in fails:
        log.error("FAIL %s", f)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
