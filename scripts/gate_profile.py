#!/usr/bin/env python3.15t
"""Profile one oracle compare per gate set: wall (lock wait split out), peak RSS, CPU utilisation.

    python3.15t scripts/gate_profile.py --sets coverage3 coverage [--workers 4]
Log: tmp/logs/gate_profile.log.  Compare child takes the heavy lock itself.
"""
import argparse
import os
import re
import subprocess
import sys
import time

import psutil

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "scripts"))
import machxo2_gate as G  # noqa: E402

LOG = os.path.join(REPO, "tmp", "logs", "gate_profile.log")


def say(msg):
    print(msg, flush=True)
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    with open(LOG, "a") as fh:
        fh.write(msg + "\n")


def profile(name, workers, extra=()):
    tdir, out = G.dirs()[name]
    cmd = [sys.executable, os.path.join(REPO, "scripts", "machxo2_oracle_compare.py"),
           "--targets-dir", os.path.join(REPO, tdir), "--out", os.path.join(REPO, out),
           "--workers", str(workers), *extra]
    t0 = time.monotonic()
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    ps = psutil.Process(p.pid)
    peak, cpu, last = 0, 0.0, 0.0
    lines = []
    import threading

    def rd():
        for ln in p.stdout:
            lines.append(ln)
    th = threading.Thread(target=rd)
    th.start()
    while p.poll() is None:
        try:
            procs = [ps, *ps.children(recursive=True)]
            peak = max(peak, sum(q.memory_info().rss for q in procs if q.is_running()))
            cpu = max(cpu, sum(sum(q.cpu_times()[:2]) for q in procs if q.is_running()))
        except psutil.Error:
            pass
        time.sleep(0.5)
    th.join()
    wall = time.monotonic() - t0
    txt = "".join(lines)
    m = re.search(r"done in ([\d.]+)s", txt)
    run = float(m.group(1)) if m else float("nan")
    n = re.search(r"(\d+) targets", txt)
    say(f"{name:11s} rc={p.returncode} targets={n.group(1) if n else '?'} wall={wall:.1f}s compare_run={run:.1f}s "
        f"lock_wait+startup={wall - run:.1f}s peak_rss={peak / 2**30:.2f}GB cpu={cpu:.1f}s "
        f"util={cpu / run if run == run and run else 0:.2f} cores workers={workers} load={os.getloadavg()[0]:.1f}")
    return wall


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sets", nargs="*", default=list(G.dirs()))
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()
    say(f"== {time.strftime('%Y-%m-%dT%H:%M:%S%z')} profile sets={a.sets}")
    for s in a.sets:
        profile(s, a.workers)


if __name__ == "__main__":
    main()
