#!/usr/bin/env python3.15t
"""One command: regenerate the whole deliverable set of a board bitstream from the bitstream + board files (#248 item 4).

  python3.15t scripts/board_regen.py --board boards/aw2-2d82auto --label V07 [--skip-lift] [--release] [--control] [--no-dana]

Stages, in order (each a subprocess; fail fast on the first error):
  lift      board_loop.py (decode, load, annotate, auto_name, verilog, naming + template coverage); --skip-lift reuses the DB
  names     name_cones.py (--annotations, else board.toml [files] annotations when set)
  verilog   verilog.py -> tmp/board_loop/<label>/<label>.v (DB-driven names)
  dana      hal_prep.py + hal_run.py (HAL venv) -> word groups stored beside the DB (dbtools.board_words); --no-dana skips
  simplify  machxo2_simplify.py (words file from the DB sibling), yosys equivalence
  spi       spi_reg_check.py (per-bit SPI register sim)
  pins      pins_audit.py
  doc       design_doc.py
  release   board_release.py, only with --release (writes a versioned pack into the board's [release] dir)
DB: databases/<family>/board_<label>.db (dbtools.board_db), never tmp/.  Work files tmp/ of this checkout.
Stall: a stage whose log does not grow for its stall limit is killed (CLAUDE.md host-process rule: 60 s default).
Log tmp/logs/board_regen_<label>.log + one tmp/logs/board_regen_<label>_<stage>.log per stage; summary tmp/board_regen/<label>/summary.json.
"""
import argparse
import json
import logging
import os
import re
import subprocess
import sys
import time
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
PY = os.environ.get("PLURIBUS_PYTHON", "python3.15t")
log = logging.getLogger("board_regen")

# stage -> (stall limit s, overall limit s).  Stall = log silence.  Overall = 3x the slowest run of 2026-12-17 (#248):
# lift 81 s, dana 6, simplify 79, spi 170 (sim, quiet), the rest <= 5 s.
LIMITS = {"lift": (120, 300), "names": (60, 60), "verilog": (60, 60), "dana": (60, 60), "simplify": (120, 240),
          "spi": (300, 510), "pins": (60, 60), "doc": (60, 60), "release": (60, 60)}


class StageError(Exception):
    pass


def run_stage(name, cmd, label, watch=(), env=None):
    """Run cmd, stdout+stderr -> tmp/logs/board_regen_<label>_<name>.log.  Kill on stall / overall limit.  Returns (log path, seconds)."""
    stall_s, overall_s = LIMITS[name]
    lf = REPO / "tmp" / "logs" / f"board_regen_{label}_{name}.log"
    lf.unlink(missing_ok=True)
    log.info("[%s] %s", name, " ".join(map(str, cmd)))
    t0 = time.monotonic()

    def size():
        extra = list((REPO / "tmp").glob(f"pipeline_{label}_*.log")) if name == "lift" else []   # run_pipeline's per-stage logs
        return lf.stat().st_size + sum(w.stat().st_size for w in (*watch, *extra) if w.exists())

    with open(lf, "wb") as fh:
        p = subprocess.Popen(cmd, cwd=REPO, env=env, stdout=fh, stderr=subprocess.STDOUT)
        last, last_t = -1, t0
        while p.poll() is None:
            time.sleep(1)
            now, sz = time.monotonic(), size()
            if sz != last:
                last, last_t = sz, now
                continue
            if now - last_t > stall_s or now - t0 > overall_s:
                p.kill()
                why = f"no output for {now - last_t:.0f} s (limit {stall_s})" if now - last_t > stall_s \
                    else f"overall limit {overall_s} s"
                tail = lf.read_text(errors="replace").strip().splitlines()[-1:]
                raise StageError(f"{name}: killed, {why}, elapsed {now - t0:.0f} s, loadavg {os.getloadavg()[0]:.1f}; "
                                 f"last line {tail}; {lf}")
    secs = time.monotonic() - t0
    if p.returncode != 0:
        tail = lf.read_text(errors="replace").strip().splitlines()[-5:]
        raise StageError(f"{name}: rc={p.returncode} after {secs:.0f} s; {lf}; tail {tail}")
    log.info("[%s] ok in %.0f s", name, secs)
    return lf, secs


def rj(p):
    return json.loads(Path(p).read_text())


def hl_lift(label, lf):
    n = rj(REPO / "tmp" / "board_loop" / label / "summary.json")["naming"]
    return (f"nets named {n['nets_named']}/{n['nets_total']}, FF q {n['ff_q_named']}/{n['ff_q_total']}, "
            f"LUT z {n['lut_z_named']}/{n['lut_z_total']}, spi_registers {n['spi_registers']}")


def hl_simplify(label, lf):
    r = rj(REPO / "tmp" / "stage" / label / f"{label}_rtl_report.json")
    e = r["equiv"]
    nm = r["naming"]["after"]
    om = r["out_metrics"]
    wv = r["word_vectors"]
    return (f"equiv {e['proven']}/{e['total']} proven (all_proven={e['all_proven']}); vectors {wv['vectors']}/{wv['bits']} bits "
            f"{wv['by_kind']}; fsms {len(r['fsms'])}; naming meaning-bearing {nm['meaning_bearing']}/{nm['total']} FFs "
            f"(analyst {nm['by_source_analyst']}, board {nm['by_source_board']}, spi {nm['by_source_spi']}, pads {nm['by_source_pads']}) "
            f"structure {nm['structure']} llm {nm['llm']} positional {nm['positional']}; simplified metrics {om}")


def hl_spi(label, lf):
    r = rj(REPO / "tmp" / "spi_reg_check" / label / "report.json")
    c = r["counts"]
    return f"PASS {c['PASS']} / FAIL {c['FAIL']} / X {c['X']} of {sum(c.values())}; {r.get('efb_activity', '')}"


def grep_last(pattern):
    def f(label, lf):
        m = [ln for ln in lf.read_text(errors="replace").splitlines() if re.search(pattern, ln)]
        return m[-1].split(" ", 2)[-1] if m else "(headline line not found)"
    return f


def hl_names(label, lf):
    m = [ln for ln in lf.read_text(errors="replace").splitlines() if '"after"' in ln]
    if not m:
        return "(headline line not found)"
    j = re.search(r'"before": (\{.*?\}), "after": (\{.*?\})', m[-1])
    return f"before {j.group(1)} -> after {j.group(2)}" if j else m[-1][-300:]


def hl_dana(label, lf):
    g = rj(Path(__import__("dbtools").board_words(label)))
    return f"{len(g)} groups, {sum(1 for x in g if len(x) >= 2)} words (>=2 bits) -> {__import__('dbtools').board_words(label)}"


def hl_verilog(label, lf):
    v = REPO / "tmp" / "board_loop" / label / f"{label}.v"
    txt = v.read_text()
    m = re.search(r"Named nets: (\d+)/(\d+)\s+Named cells: (\d+)/(\d+)", txt)
    return f"{v.name} {len(txt.splitlines())} lines" + (f"; named nets {m.group(1)}/{m.group(2)}, cells {m.group(3)}/{m.group(4)}" if m else "")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--board", required=True)
    ap.add_argument("--label", required=True)
    ap.add_argument("--skip-lift", action="store_true", help="reuse the board DB (databases/<family>/board_<label>.db)")
    ap.add_argument("--release", action="store_true", help="also write a release pack (board_release.py)")
    ap.add_argument("--control", action="store_true", help="simplify: also prove a mutated copy is rejected")
    ap.add_argument("--no-dana", action="store_true", help="skip the DANA word-group stage (FSM extraction then needs an existing words file)")
    ap.add_argument("--workers", type=int, default=0)
    ap.add_argument("--annotations", help="analyst annotation TSV for names + doc (overrides board.toml [files] annotations)")
    a = ap.parse_args()
    L = a.label
    for d in ("tmp/logs", f"tmp/board_regen/{L}", f"tmp/board_loop/{L}"):
        (REPO / d).mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                        handlers=[logging.StreamHandler(), logging.FileHandler(REPO / "tmp" / "logs" / f"board_regen_{L}.log")])
    import dbtools
    import fcntl
    # One run per label: a lift rewrites every row, so a concurrent run reads a half-built DB (orphaned annotations).
    lockf = Path(dbtools.MAIN) / "databases" / "machxo2" / f"board_{L}.regen.lock"
    lock = open(lockf, "a+")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock.seek(0)
        sys.exit(f"board_regen {L}: another run holds {lockf} ({lock.read().strip() or 'pid unknown'}); not starting")
    lock.seek(0); lock.truncate(); lock.write(f"pid {os.getpid()} started {time.strftime('%Y-%m-%dT%H:%M:%S%z')}\n"); lock.flush()
    board = Path(a.board).resolve()
    toml = tomllib.loads((board / "board.toml").read_text())
    if toml["board"].get("lifter", "machxo2") != "machxo2":
        sys.exit("board_regen: machxo2 boards only")
    env = {k: v for k, v in os.environ.items() if k != "PLURIBUS_SQLITE_PATH"}   # each tool resolves the board DB itself
    raw = REPO / "tmp" / "board_loop" / L / f"{L}.v"
    cfg_rel = toml["bitstreams"][L]["config"]
    cfg = (board / cfg_rel).resolve()
    if not cfg.exists():                    # worktree without tmp/: fall back to the main checkout's decoded config
        alt = (Path(dbtools.MAIN) / os.path.relpath(board, REPO) / cfg_rel).resolve()
        cfg = alt if alt.exists() else cfg
    vcmd = [PY, "verilog.py", "--bitstream", L, "--out", str(raw), "--top", toml["board"].get("top", "top")]
    hdr = board / "verilog_header.txt"
    if hdr.exists():
        vcmd += ["--header-note", str(hdr)]
    if toml.get("pll", {}).get("fin_mhz"):
        vcmd += ["--pll-fin", str(toml["pll"]["fin_mhz"])]
    hal = Path(dbtools.MAIN) / "tmp" / "tools" / "hal"
    hal = hal if hal.exists() else REPO / "tmp" / "tools" / "hal"

    ann = ["--annotations", str(Path(a.annotations).resolve())] if a.annotations else []
    loop = [PY, "scripts/board_loop.py", "--board", str(board), "--label", L] + (["--skip-lift"] if a.skip_lift else []) \
        + (["--workers", str(a.workers)] if a.workers else [])
    stages = [("lift", loop, hl_lift, [REPO / "tmp" / "logs" / f"board_loop_{L}.log"]),
              ("names", [PY, "scripts/name_cones.py", "--bitstream", L, "--board", str(board)] + ann,
hl_names, [REPO / "tmp" / "logs" / "name_cones.log"]),
              ("verilog", vcmd, hl_verilog, [])]
    if not a.no_dana:
        stages += [("dana", [PY, "scripts/hal_prep.py", "--label", L, "--top", toml["board"].get("top", "top")], None, []),
                   ("dana", [str(hal / "venv/bin/python"), "scripts/hal_run.py", "--label", L, "--hal", str(hal),
                             "--groups-out", dbtools.board_words(L)], hl_dana, [])]
    stages += [("simplify", [PY, "scripts/machxo2_simplify.py", "--board", str(board), "--label", L] + (["--control"] if a.control else []),
                hl_simplify, [REPO / "tmp" / "logs" / "machxo2_simplify.log"]),
               ("spi", [PY, "scripts/spi_reg_check.py", "--board", str(board), "--label", L, "--config", str(cfg)], hl_spi,
                [REPO / "tmp" / "logs" / "spi_reg_check.log"]),
               ("pins", [PY, "scripts/pins_audit.py", "--board", str(board), "--label", L, "--loop-dir", str(raw.parent),
                         "--out", str(REPO / "tmp" / "stage" / L)], grep_last(r"pins audit"), []),
               ("doc", [PY, "scripts/design_doc.py", "--board", str(board), "--label", L] + ann, grep_last(r"^wrote "), [])]
    if a.release:
        stages.append(("release", [PY, "scripts/board_release.py", "--board", str(board), "--label", L, "--loop-dir", str(raw.parent),
                                   "--stage-dir", str(REPO / "tmp" / "stage" / L)], grep_last(r"release "), []))
    summary, t_all = [], time.monotonic()
    sumf = REPO / "tmp" / "board_regen" / L / "summary.json"
    try:
        for name, cmd, hl, watch in stages:
            lf, secs = run_stage(name, cmd, L if name != "dana" else L + ("_prep" if "hal_prep" in cmd[1] else "_run"), watch, env)
            if hl:
                summary.append(dict(stage=name, seconds=round(secs), headline=hl(L, lf)))
            else:
                summary.append(dict(stage=name + "(prep)", seconds=round(secs), headline="ok"))
    except StageError as e:
        log.error("FAILED %s", e)
        summary.append(dict(stage="FAILED", headline=str(e)))
        sumf.write_text(json.dumps(summary, indent=1))
        return 1
    sumf.write_text(json.dumps(summary, indent=1))
    out = [f"== board_regen {L} ({board.name}) {'skip-lift ' if a.skip_lift else ''}total {time.monotonic() - t_all:.0f} s =="]
    out += [f"{s['stage']:<9} {s['seconds']:>5} s  {s['headline']}" for s in summary]
    log.info("\n".join(out))
    print("\n".join(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
