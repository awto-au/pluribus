#!/usr/bin/env python3.15t
"""Loop B for any board: lift -> name -> template coverage -> named Verilog -> optional rebuild (#135).

  python3.15t scripts/board_loop.py --board boards/aw2-2d82auto --label V07 [--rebuild] [--skip-lift]

Stages (each a subprocess of the repo's own CLIs; DB databases/machxo2/board_<label>.db (dbtools.board_db)):
  lift      scripts/run_pipeline.py (decode, load + pins/nets TSVs, annotate [files], auto_name, verilog)
  name      naming coverage + TSV entries that do not resolve, read from the DB
  template  scripts/machxo2_template_match.py db (machxo2 boards only)
  rebuild   board.toml [loop] rebuild = "<script>" (e.g. scripts/aw2_roundtrip.py), only with --rebuild
Out: tmp/board_loop/<label>/{summary.json,<label>.v}; log tmp/logs/board_loop_<label>.log
Naming headline: named / total per net, per FF output net, per LUT output net.
"""
import argparse
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
PY = os.environ.get("PLURIBUS_PYTHON", "python3.15t")
log = logging.getLogger("board_loop")
# Stall guard: a stage printing nothing for this long is hung.  The V07 lift writes a stage log
# per step, so the stall watch is on the stage log file size, not stdout.
STALL_S = 600


def sh(stage, cmd, env, logfile):
    """Run cmd, stream into logfile; kill on STALL_S without log growth.  Returns rc."""
    import time
    log.info("[%s] %s", stage, " ".join(map(str, cmd)))
    t0 = time.time()
    with open(logfile, "ab") as fh:
        p = subprocess.Popen(cmd, cwd=REPO, env=env, stdout=fh, stderr=subprocess.STDOUT)
        last, last_t = -1, time.time()
        while p.poll() is None:
            time.sleep(5)
            size = os.path.getsize(logfile) + sum(f.stat().st_size for f in (REPO / "tmp").glob("pipeline_*.log"))
            if size != last:
                last, last_t = size, time.time()
            elif time.time() - last_t > STALL_S:
                p.kill()
                log.error("[%s] stalled: no output for %d s; killed", stage, STALL_S)
                return 124
    log.info("[%s] rc=%d in %.0f s", stage, p.returncode, time.time() - t0)
    return p.returncode


def naming(label, board_cfg):
    """Naming coverage + unresolved TSV entries for one loaded label."""
    from sqlalchemy import text
    import db
    import load
    out = {}
    with db.engine().connect() as c:
        bs = c.execute(text("select id from bitstreams where label=:l"), {"l": label}).scalar()
        if bs is None:
            db.die(f"label {label} not in DB")
        q = lambda s, **k: c.execute(text(s), dict(b=bs, **k))  # noqa: E731
        nets = {r[0] for r in q("select name from nets where bitstream=:b")}
        named = {r[0]: r[1] for r in q("select net, source from net_names where bitstream=:b")}
        by_src = {}
        for n, s in named.items():
            by_src[s or "?"] = by_src.get(s or "?", 0) + 1
        lut_z = {r[0] for r in q("select z from luts where bitstream=:b and z is not null")}
        ff_q = {r[0] for r in q("select q from ffs where bitstream=:b and q is not null")}
        out["nets_total"] = len(nets)
        out["nets_named"] = len(nets & named.keys())
        out["net_names_by_source"] = by_src
        board_named = {n for n, s in named.items() if s in ("fpga_nets_tsv", "pins_tsv")}
        out["nets_named_by_board"] = len(nets & board_named)
        out["ff_q_named_by_board"] = len(ff_q & board_named)
        out["net_names_not_in_nets"] = len(set(named) - nets)
        # meaningful names: not auto_* (board TSV, name_cones anchored sources)
        real = {n for n, s in named.items() if not (s or "").startswith("auto")}
        out["nets_named_non_auto"] = len(nets & real)
        out["ff_q_named_non_auto"] = len(ff_q & real)
        out["cells_named_non_auto"] = q("select count(*) from name_anchors where bitstream=:b and kind='cell'").scalar()
        out["names_by_anchor_source"] = dict(q("select source||':'||kind, count(*) from name_anchors where bitstream=:b group by 1").all())
        out["ff_q_total"], out["ff_q_named"] = len(ff_q), len(ff_q & named.keys())
        out["lut_z_total"], out["lut_z_named"] = len(lut_z), len(lut_z & named.keys())
        out["cell_names"] = q("select count(*) from cell_names where bitstream=:b").scalar()
        out["cells_total"] = q("select count(*) from luts where bitstream=:b").scalar() + \
            q("select count(*) from ffs where bitstream=:b").scalar()
        out["spi_registers"] = q("select count(*) from spi_registers where bitstream=:b").scalar()
        pads = {r[0]: r[1] for r in q("select pin, label from pad_map where bitstream=:b")}
        out["pads_total"] = len(pads)
        out["pads_generic_label"] = sum(1 for lb in pads.values() if lb.startswith("pin") or lb in ("?", ""))
        # TSV entries that do not resolve
        unresolved = {}
        if board_cfg.get("nets_tsv"):
            rows = load.parse_fpga_nets_tsv(board_cfg["nets_tsv"])
            miss = [r[0] for r in rows if re.fullmatch(r"n\d+", r[0]) and r[0] not in nets]
            unresolved["nets_tsv_rows"] = len(rows)
            unresolved["nets_tsv_unresolved"] = len(miss)
            unresolved["nets_tsv_unresolved_sample"] = miss[:15]
        if board_cfg.get("pins_tsv"):
            _, prow = load.parse_pins_tsv(board_cfg["pins_tsv"])
            miss = [r[0] for r in prow if r[0] not in pads]
            unresolved["pins_tsv_rows"] = len(prow)
            unresolved["pins_tsv_pins_not_in_pad_map"] = miss
        out["unresolved"] = unresolved
    return out


def pct(a, b):
    return f"{a}/{b} = {100.0 * a / b:.1f}%" if b else f"{a}/0"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--board", required=True)
    ap.add_argument("--label", required=True)
    ap.add_argument("--skip-lift", action="store_true", help="reuse the DB left by a previous run")
    ap.add_argument("--rebuild", action="store_true", help="run the board's [loop] rebuild script")
    ap.add_argument("--prim", action="store_true",
                    help="with --rebuild: rebuild the primitive-level netlist (rebuild script's --prim; work dir <label>_prim)")
    ap.add_argument("--workers", type=int, default=0, help="reach workers (default: pipeline's)")
    a = ap.parse_args()

    work = REPO / "tmp" / "board_loop" / a.label
    work.mkdir(parents=True, exist_ok=True)
    (REPO / "tmp" / "logs").mkdir(parents=True, exist_ok=True)
    logfile = REPO / "tmp" / "logs" / f"board_loop_{a.label}.log"
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                        handlers=[logging.StreamHandler(), logging.FileHandler(logfile)])
    board = Path(a.board).resolve()
    with open(board / "board.toml", "rb") as fh:
        toml = tomllib.load(fh)
    import dbtools
    os.environ.pop("PLURIBUS_SQLITE_PATH", None)     # the loop DB is the board's own file, never a leaked family DB
    db_path = Path(dbtools.board_db(a.label, create=True))
    env = dict(os.environ, PLURIBUS_DB_BACKEND="sqlite", PLURIBUS_SQLITE_PATH=str(db_path))
    os.environ.update(PLURIBUS_DB_BACKEND="sqlite", PLURIBUS_SQLITE_PATH=str(db_path))
    summary = {"board": str(board), "label": a.label}

    if not a.skip_lift:
        for suffix in ("", "-wal", "-shm"):
            Path(str(db_path) + suffix).unlink(missing_ok=True)
        cmd = [PY, "scripts/run_pipeline.py", "--board", str(board), "--label", a.label]
        if a.workers:
            cmd += ["--workers", str(a.workers)]
        if sh("lift", cmd, env, logfile) != 0:
            log.error("lift failed; see tmp/pipeline_%s_*.log", a.label)
            return 1
    elif not db_path.exists():
        log.error("--skip-lift but %s does not exist", db_path)
        return 1
    v = REPO / "out" / f"{a.label}.v"
    if v.exists():
        shutil.copyfile(v, work / f"{a.label}.v")

    import load
    summary["naming"] = nm = naming(a.label, load.load_board_config(board))
    summary["named_verilog"] = str(work / f"{a.label}.v")

    lifter = toml["board"].get("lifter", "machxo2")
    if lifter == "machxo2":
        if sh("template", [PY, "scripts/machxo2_template_match.py", "db", "--label", a.label], env, logfile) == 0:
            cov = REPO / "tmp" / "logs" / f"machxo2_template_coverage_{a.label}.json"
            if cov.exists():
                summary["template"] = json.loads(cov.read_text())
                summary["template"].pop("by_template", None)
        else:
            summary["template"] = {"error": "template stage failed; see log"}

    rb = (toml.get("loop") or {}).get("rebuild")
    if a.rebuild:
        if not rb:
            summary["rebuild"] = {"error": "board.toml has no [loop] rebuild script"}
        else:
            bs = toml["bitstreams"][a.label]
            cfg = str((board / bs["config"]).resolve())
            extra = ["--prim", "--work", f"{a.label}_prim"] if a.prim else []
            rc = sh("rebuild", [PY, rb, "--board", str(board), "--label", a.label, "--config", cfg] + extra, env, logfile)
            res = REPO / "tmp" / "rt" / (f"{a.label}_prim" if a.prim else a.label) / "result.json"
            summary["rebuild"] = {"rc": rc}
            if res.exists():
                summary["rebuild"]["stages"] = json.loads(res.read_text()).get("stages", {})

    (work / "summary.json").write_text(json.dumps(summary, indent=1, default=str))

    # headline
    L = [f"== board_loop {a.label} ({board.name}) =="]
    L.append(f"named nets      {pct(nm['nets_named'], nm['nets_total'])}")
    L.append(f"  of which from board TSVs {pct(nm['nets_named_by_board'], nm['nets_total'])}")
    L.append(f"non-auto names: nets {pct(nm['nets_named_non_auto'], nm['nets_total'])}, FF q "
             f"{pct(nm['ff_q_named_non_auto'], nm['ff_q_total'])}, cells {pct(nm['cells_named_non_auto'], nm['cells_total'])}; "
             f"anchored by source {nm['names_by_anchor_source']}")
    L.append(f"named FF q nets {pct(nm['ff_q_named'], nm['ff_q_total'])} "
             f"(board TSVs {pct(nm['ff_q_named_by_board'], nm['ff_q_total'])})")
    L.append(f"named LUT z nets {pct(nm['lut_z_named'], nm['lut_z_total'])}")
    L.append(f"net_names by source {nm['net_names_by_source']}; cell_names {nm['cell_names']}/{nm['cells_total']} cells; "
             f"spi_registers {nm['spi_registers']}")
    L.append(f"pads {nm['pads_total']}, generic-labelled {nm['pads_generic_label']}")
    u = nm["unresolved"]
    if "nets_tsv_rows" in u:
        L.append(f"nets.tsv {u['nets_tsv_rows']} rows, unresolved to a net: {u['nets_tsv_unresolved']}")
    if "pins_tsv_rows" in u:
        L.append(f"pins.tsv {u['pins_tsv_rows']} rows, pins not in pad_map: {u['pins_tsv_pins_not_in_pad_map']}")
    t = summary.get("template")
    if t and "ff_status" in t:
        L.append(f"template: LUTs covered {pct(t['luts_covered_real'], t['n_luts_real'])}, "
                 f"FFs covered {pct(t['ffs_covered'], t['n_ffs'])}, templates used {t['n_templates_used']}, "
                 f"FF status {t['ff_status']}")
    r = summary.get("rebuild")
    if r:
        st = r.get("stages", {})
        cmpd = st.get("compare")
        L.append("rebuild: " + (cmpd["headline"] + f"; REGSET enums orig {cmpd['regset_enums_orig']} new "
                                 f"{cmpd['regset_enums_new']}" if cmpd else json.dumps(r)[:300]))
    log.info("\n".join(L))
    print("\n".join(L))
    return 0


if __name__ == "__main__":
    sys.exit(main())
