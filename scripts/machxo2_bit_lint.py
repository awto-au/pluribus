#!/usr/bin/env python3.15t
"""MachXO2 bitstream safety lint (pluribus#100).

Usage: machxo2_bit_lint.py FILE.config|FILE.bit [...] [--device D] [--package P]
Exit 0 clean, 1 with one line per violation.

Rules (bench-proven on Hantek 2D82, LCMXO2-1200HC, 2026-12-15):
  1. SYSCONFIG.SLAVE_SPI_PORT must be ENABLE (missing = violation).
  2. No IOLOGIC<x>.TSMUX INV on the pads hard-wired to the EFB user SPI.
"""
import argparse
import json
import logging
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.join(REPO, "scripts"))

# EFB SPI slave pads (MCLK/CCLK, SO, SI, chip select SN). CSSPIN is the
# config-master CS to external flash, not an EFB slave pad: excluded.
SPI_FUNCS = {"MCLK/CCLK", "SO/SPISO", "SI/SISPI", "SN"}

TILE_RE = re.compile(r"^\.tile\s+(\S+)")
ENUM_RE = re.compile(r"^\s*enum:\s+(\S+)\s+(\S+)")


def parse_enums(text):
    """Return {tile_name: {prop: value}} from decoded .config text."""
    tiles, cur = {}, None
    for line in text.splitlines():
        m = TILE_RE.match(line)
        if m:
            cur = tiles.setdefault(m.group(1), {})
            continue
        e = ENUM_RE.match(line)
        if e and cur is not None:
            cur[e.group(1)] = e.group(2)
    return tiles


def spi_pads(device, package):
    """Return [(function, pin, tile_name, letter)] for the EFB SPI pads."""
    import fpga_iomap
    with open(os.path.join(REPO, "device-db", "MachXO2", device, "iodb.json")) as fh:
        db = json.load(fh)
    if package not in db["packages"]:
        sys.exit(f"machxo2_bit_lint: package {package} not in {device} iodb")
    cache = os.path.join(REPO, "tmp", f"{device}_tile_rowcol.json")
    rc2tile = {}
    for name, rc in fpga_iomap.tile_grid_map(cache=cache).items():
        if ":PIC_" in name:
            rc2tile[tuple(rc)] = name
    pin_of = {(v["row"], v["col"], v["pio"]): p for p, v in db["packages"][package].items()}
    out = []
    for m in db["pio_metadata"]:
        if m.get("function") not in SPI_FUNCS:
            continue
        key = (m["row"], m["col"], m["pio"])
        tile = rc2tile.get((m["row"], m["col"]))
        if tile is None:
            sys.exit(f"machxo2_bit_lint: no PIC tile at R{m['row']}C{m['col']} for {m['function']}")
        out.append((m["function"], pin_of.get(key, "-"), tile, m["pio"]))
    if not out:
        sys.exit(f"machxo2_bit_lint: no SPI pads found for {device}")
    return out


def lint(text, device, package):
    """Return list of violation strings for decoded config text."""
    tiles = parse_enums(text)
    v = []
    val = next((t["SYSCONFIG.SLAVE_SPI_PORT"] for t in tiles.values()
                if "SYSCONFIG.SLAVE_SPI_PORT" in t), None)
    if val != "ENABLE":
        v.append(f"SYSCONFIG.SLAVE_SPI_PORT is {val or 'missing (default DISABLE)'}, "
                 "must be ENABLE: config SPI port dies in user mode")
    for func, pin, tile, letter in spi_pads(device, package):
        if tiles.get(tile, {}).get(f"IOLOGIC{letter}.TSMUX") == "INV":
            v.append(f"{tile} IOLOGIC{letter}.TSMUX INV on EFB SPI pad "
                     f"{func} (pin {pin}): breaks EFB SPI slave")
    return v


def load_text(path, device):
    if path.endswith(".bit"):
        import native_config
        import toolchain
        text, _pb, _b = native_config.config_from_file(
            path, device=device, db_root=toolchain.trellis_dbroot())
        return text
    with open(path) as fh:
        return fh.read()


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("files", nargs="+")
    ap.add_argument("--device", default="LCMXO2-1200")
    ap.add_argument("--package", default="TQFP100")
    a = ap.parse_args()
    os.makedirs(os.path.join(REPO, "tmp", "logs"), exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(message)s", handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(os.path.join(REPO, "tmp", "logs", "machxo2_bit_lint.log"), "a")])
    bad = 0
    for f in a.files:
        viol = lint(load_text(f, a.device), a.device, a.package)
        if not viol:
            logging.info("PASS %s", f)
        for line in viol:
            logging.info("FAIL %s: %s", f, line)
        bad += bool(viol)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
