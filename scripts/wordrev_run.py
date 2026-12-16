#!/usr/bin/env python3
"""Run external WordRev word_finder on the V07 bench (#245). Tool copy: tmp/tools/wordrev/src (gitignored, unlicensed).

    python3 scripts/wordrev_run.py [-g POS+SH] [-d DEPTH] [-c CTRL_DEPTH] [--overall S] [--mem-gb N]

Needs scripts/wordrev_prep.py output. Writes tmp/wordrev_trial/words_<tag>.txt and stdout in the log.
Limits: stall = no CPU progress 60 s (heavy_guard default); overall default 600 s; address-space cap
(--mem-gb, default 16) because the first full-depth run reached 21 GB RSS in 2 min without finishing.
Log: tmp/logs/wordrev_run.log
"""
import argparse
import logging
import resource
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import heavy_guard  # noqa: E402

BIN = REPO / "tmp/tools/wordrev/src/bin/word_finder"
WORK = REPO / "tmp/wordrev_trial"
log = logging.getLogger("wordrev_run")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-g", default="POS+SH")
    ap.add_argument("-d", type=int)
    ap.add_argument("-c", type=int)
    ap.add_argument("--overall", type=int, default=600)
    ap.add_argument("--mem-gb", type=int, default=16)
    ap.add_argument("--bench", default="V07.bench")
    ap.add_argument("--words", default="V07.words")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                        handlers=[logging.FileHandler(REPO / "tmp/logs/wordrev_run.log", mode="a"), logging.StreamHandler()])
    tag = f"{Path(a.bench).stem}_{a.g}_d{a.d}_c{a.c}".replace("+", "")
    out = WORK / f"words_{tag}.txt"
    cmd = [BIN, "-g", a.g, "-o", out]
    for flag, v in (("-d", a.d), ("-c", a.c)):
        if v is not None:
            cmd += [flag, v]
    cmd += [WORK / a.bench, WORK / a.words]
    cap = a.mem_gb << 30
    t0 = time.monotonic()
    r = heavy_guard.guarded(cmd, "wordrev", overall_s=a.overall,
                            preexec_fn=lambda: resource.setrlimit(resource.RLIMIT_AS, (cap, cap)))
    log.info("%s rc=%s timed_out=%s %.1fs\nstdout: %s\nstderr: %s", tag, r.returncode, r.timed_out,
             time.monotonic() - t0, r.stdout[-2000:], r.stderr[-1000:])
    return 0 if r.returncode == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
