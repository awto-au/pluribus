#!/usr/bin/env python3.15t
"""Decode every fuzz-corpus .bit natively (device auto-detected) vs ecpunpack.

    python3.15t scripts/native_corpus_oracle.py --glob 'sedga_*' [--sample N] [--workers N]

Counts: decoded (native raised nothing) / identical (== ecpunpack, .comment ignored).
Logs to ./tmp/logs/native_corpus_oracle.log.
"""
import argparse
import concurrent.futures
import glob
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
import decode_oracle_check as D  # noqa: E402
import native_bitstream as NB  # noqa: E402

DEFAULT_TARGETS = os.path.join(os.path.dirname(HERE), "diamond-fuzz", "targets")


def one(label, bit, log):
    dev = NB.device_for_bitfile(bit)
    try:
        _, ok, note = D.check_one(label, bit, dev, log)
    except Exception as e:  # noqa: BLE001
        return label, False, False, f"{type(e).__name__}: {e}"
    decoded = not note.startswith("native decode raised")
    return label, decoded, bool(ok), note


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--targets", default=DEFAULT_TARGETS)
    ap.add_argument("--glob", default="sedga_*")
    ap.add_argument("--exclude", default=None, help="glob of targets to skip")
    ap.add_argument("--sample", type=int, default=0)
    ap.add_argument("--workers", type=int, default=8)
    a = ap.parse_args()
    log = D.setup_logging("native_corpus_oracle")
    bits = sorted(glob.glob(os.path.join(a.targets, a.glob, "impl1", "*.bit")))
    if a.exclude:
        bits = [b for b in bits if not glob.fnmatch.fnmatch(b.split("/")[-3], a.exclude)]
    if a.sample:
        bits = random.Random(0).sample(bits, min(a.sample, len(bits)))
    log.info("%d bitstreams", len(bits))
    with concurrent.futures.ThreadPoolExecutor(a.workers) as ex:
        res = list(ex.map(lambda b: one(b.split("/")[-3], b, log), bits))
    dec = sum(r[1] for r in res)
    ident = sum(r[2] for r in res)
    for r in res:
        if not r[2]:
            log.error("FAIL %s %s", r[0], r[3])
    log.info("total %d decoded %d identical %d", len(res), dec, ident)
    return 0 if ident == len(res) else 1


if __name__ == "__main__":
    sys.exit(main())
