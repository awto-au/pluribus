#!/usr/bin/env python3.15t
"""V07 register-bit sim matrix (#251): each claimed bit meaning against its bit-clear control, via v07_ctrl_trace.py.

  python3.15t scripts/v07_reg_bits_check.py [--rtl tmp/stage/V07/V07_rtl.v]

Cases: REG 0x0e encode-clock enables (b0/b2/b3), 0x17 b1 capture hold, 0x02 b2 force trigger, 0x02 b1 inhibit.
Exit 0 iff every case PASSes.  Log: tmp/logs/v07_reg_bits_check.log
"""
import argparse
import logging
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
LOG = REPO / "tmp" / "logs" / "v07_reg_bits_check.log"
CASES = {
    "base (CH1+CH2 on, ADC step)": [],
    "0x0e=00 both encode clocks off": ["--reg0e", "0x00"],
    "0x0e=04 ENCA only": ["--reg0e", "0x04"],
    "0x0e=08 ENCB only (CH1 trigger source stopped: no trigger)": ["--reg0e", "0x08"],
    "0x0e=08 ENCB only, 0x02 b0=0 CH2 source: triggers": ["--reg0e", "0x08", "--reg02", "0x00"],
    "0x0e=04 ENCA only, 0x02 b0=0 CH2 source stopped: no trigger": ["--reg0e", "0x04", "--reg02", "0x00"],
    "0x0e=01 interleave: both": ["--reg0e", "0x01"],
    "0x17 b1 hold: no capture": ["--reg17", "0x02"],
    "0x02 b2 force, no ADC step": ["--reg02", "0x05", "--no-step"],
    "control: no force, no step": ["--no-step"],
    "0x02 b1 inhibit": ["--reg02", "0x03"],
    "force under hold": ["--reg02", "0x05", "--no-step", "--reg17", "0x02"],
}
KEEP = re.compile(r"INFO (TRIG |ENC |CAPQ|RATE|ring advance|RESULT)")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rtl", help="passed to v07_ctrl_trace.py")
    a = ap.parse_args()
    LOG.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                        handlers=[logging.FileHandler(LOG, mode="w"), logging.StreamHandler()])
    log = logging.getLogger("v07_reg_bits_check")
    extra = ["--rtl", a.rtl] if a.rtl else []
    fails = []
    for name, args in CASES.items():  # sequential: v07_ctrl_trace uses one work dir
        r = subprocess.run([sys.executable, str(REPO / "scripts/v07_ctrl_trace.py"), *args, *extra],
                           capture_output=True, text=True, cwd=REPO)
        lines = [ln.split(" INFO ", 1)[-1] for ln in (r.stdout + r.stderr).splitlines() if KEEP.search(ln)]
        log.info("== %s %s\n  %s", name, args, "\n  ".join(lines) or (r.stderr or r.stdout)[-800:])
        if r.returncode != 0:
            fails.append(name)
    log.info("RESULT %s: %d/%d cases pass%s", "PASS" if not fails else "FAIL", len(CASES) - len(fails), len(CASES),
             f"; failed: {fails}" if fails else "")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
