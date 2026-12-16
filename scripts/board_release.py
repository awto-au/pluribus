#!/usr/bin/env python3.15t
"""Release pack for a lifted board: pinout + cross-check + lifted Verilog + manifest (MachXO2 boards).

    python3.15t scripts/board_release.py --board boards/aw2-2d82auto --label V07 [--out DIR]

Writes (default DIR = board.toml [release] dir / <label> / <YYYYMMDD-HHMMSS>-<commit>/, a new versioned dir each run):
  pinout.tsv        one row per package pin: site, bank, status, direction, IO attrs, lifted net, role,
                    plus a provenance column per field (proven | not-in-bitstream | statistical | unscored)
  pinout_xcheck.tsv disagreements vs the board's annotation file ([files] pins_tsv): direction, site, IO type,
                    net id, label, and pins present on one side only
  <label>.v, <label>_prim.v   lifted Verilog (+ the primitive netlist used for the Diamond rebuild, if present)
  <label>_rtl.v, <label>_rtl_report.json, names.anchored.tsv, nets.anchored.tsv   from staging tmp/stage/<label>/
                    (machxo2_simplify.py, name_cones.py), when present; replacement_diff report/result likewise
  manifest.json     commit, gate run + headline, check results, equivalence status, notes
Inputs: loop dir <main checkout>/tmp/board_loop/<label>/ (pluribus.db, <label>.v, summary.json), the board's
decoded .config, the machxo2 gate DB (dbtools.family_db).  Notes: board.toml [release.<label>] notes = [...].
Provenance rules: gate verdicts of the latest full run (scripts/machxo2_report.resolve) + provenance/proof_kinds.RULES.
Log: tmp/logs/board_release.log
"""
import argparse
import csv
import fpga_iomap as IO
import json
import logging
import os
import re
import sqlite3
import subprocess
import sys
import tomllib
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))
log = logging.getLogger("board_release")

PIN_COLS = ["pin", "pad_site", "bank", "status", "direction", "IO_TYPE", "DRIVE", "PULLMODE", "SLEWRATE",
            "OPENDRAIN", "HYSTERESIS", "CLAMP", "BANK_VCCIO", "lifted_net", "lifted_net_name", "role", "label"]
PROV_FIELDS = ["direction", "IO_TYPE", "DRIVE", "PULLMODE", "SLEWRATE", "OPENDRAIN", "HYSTERESIS", "CLAMP", "BANK_VCCIO"]
GATE_FIELD = {"direction": "PIO.dir", "IO_TYPE": "PIO.IO_TYPE", "DRIVE": "PIO.DRIVE", "PULLMODE": "PIO.PULLMODE",
              "SLEWRATE": "PIO.SLEWRATE", "OPENDRAIN": "PIO.OPENDRAIN", "HYSTERESIS": "PIO.HYSTERESIS",
              "CLAMP": "PIO.CLAMP", "BANK_VCCIO": "PIO.BANK_VCCIO"}
XCHECK_COLS = ["pin", "kind", "annotation", "lifted", "detail"]
OK_VERDICTS = {"MATCH", "NOT_IN_BITSTREAM", "BIT_IDENTICAL", "UNDECIDABLE"}
PROVEN, NIB, STAT, UNSC = "proven", "not-in-bitstream", "statistical", "unscored"


# ---------------------------------------------------------------- generic parts (unit-tested) ----
def field_provenance(counts):
    """{verdict: n} of one gate field in the latest full run -> label.  No rows = unscored; any fault = statistical."""
    if not counts:
        return UNSC
    if any(v not in OK_VERDICTS and n for v, n in counts.items()):
        return STAT
    if counts.get("MATCH", 0) or counts.get("BIT_IDENTICAL", 0):
        return PROVEN
    return NIB


def pad_provenance(field, direction, props, side, field_prov, rules, special=""):
    """Per-pad provenance of one field.  field_prov: field -> label (gate level); rules: rule id -> tier or None.

    Rule ids / meanings: provenance/proof_kinds.RULES.  Returns (label, rule id or '').
    Inputs (INPUT_* BASE_TYPE or direction in) carry no drive/slew/opendrain bits worth scoring; sysCONFIG- or
    hard-IP-owned pads (no BASE_TYPE, PERSISTENT=ON / FAILSAFE_RCV) have no standard bits.
    """
    base = field_prov.get(field, UNSC)
    bt = props.get("BASE_TYPE")
    is_in = direction == "in"
    owned = bt is None or bt == "FAILSAFE_RCV"

    def rule(rid, label=NIB):
        tier = rules.get(rid)
        return (label if tier is not None or rid in rules else base), (rid if rid in rules else "")

    if field == "IO_TYPE" and bt == "FAILSAFE_RCV":
        return rule("pio-iotype-failsafe")
    if field == "direction" and ((bt is None and props.get("PERSISTENT") == "ON")
                                 or (special == "config" and bt != "FAILSAFE_RCV")):
        return rule("pio-dir-persistent")     # sysCONFIG-owned pad: direction is not a PIO-standard bit
    if field == "DRIVE" and is_in:
        return rule("pio-drive-input-no-oe")
    if field == "OPENDRAIN":
        if is_in:
            return rule("pio-opendrain-input")
        return rule("pio-opendrain-off", PROVEN)
    if field == "SLEWRATE" and is_in:
        return UNSC, ""
    if field == "CLAMP" and direction == "out" and props.get("CLAMP") in ("ON", "PCI"):
        return rule("pio-clamp-output-only")
    if field == "HYSTERESIS" and props.get("HYSTERESIS", "NA") == "NA":
        return UNSC, ""      # the gate scores HYSTERESIS only when != NA (machxo2_unscored_fields.NOTES)
    if field == "BANK_VCCIO":
        if side == "bottom":
            return base, ""
        return NIB, "bank-vccio"     # L/T/R banks encode 2.5 V == 3.3 V (#218)
    if field in ("IO_TYPE", "direction", "DRIVE", "SLEWRATE", "CLAMP", "PULLMODE") and owned and not props:
        return UNSC, ""
    return base, ""


def norm_dir(d):
    d = (d or "").strip().lower()
    return {"inout": "bidir", "io": "bidir"}.get(d, d)


def parse_annotation(path):
    """aw2-pins.tsv style: '#' comments, tab columns pin row col pio dir label function conf chip_ref chip_pin
    chip_signal net_in net_out note.  -> {pin: dict}."""
    out = {}
    for line in Path(path).read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        c = (line.split("\t") + [""] * 14)[:14]
        out[int(c[0])] = dict(row=c[1], col=c[2], pio=c[3], dir=c[4], label=c[5], function=c[6],
                              net_in=c[11].strip(), net_out=c[12].strip(), note=c[13])
    return out


_IOT = re.compile(r"\b((?:INPUT|OUTPUT|BIDIR)_[A-Z0-9_]+)\b")


def xcheck(lifted, ann):
    """lifted: {pin: pinout row dict (str values) incl 'used'}; ann: parse_annotation().  -> [xcheck row dicts].

    Pins not lifted-used and not annotated are ignored; used-vs-annotated asymmetry is reported."""
    rows = []

    def add(pin, kind, a, l, detail=""):
        rows.append(dict(pin=pin, kind=kind, annotation=a, lifted=l, detail=detail))
    for pin in sorted(set(ann) | {p for p, r in lifted.items() if r["used"]}):
        a, r = ann.get(pin), lifted.get(pin)
        used = bool(r and r["used"])
        if a and not used:
            add(pin, "annotation-only", a["label"], "", "annotated, not lifted as used")
            continue
        if used and not a:
            add(pin, "lift-only", "", r["label"] or r["role"], "lifted as used, not in annotation file")
            continue
        ld, ad = norm_dir(r["direction"]), norm_dir(a["dir"])
        if ld == "tristate" and ad == "out":
            add(pin, "direction", ad, ld, "lift sees a tri-state output (TS pad), annotation says plain out")
        elif ld != ad:
            add(pin, "direction", ad, ld)
        site = f"R{a['row']}C{a['col']}:PIO{a['pio']}"
        if r["pad_site"] and site != r["pad_site"]:
            add(pin, "site", site, r["pad_site"])
        want = _IOT.findall(a["function"] + " " + a["note"])
        if want and r["IO_TYPE"] and r["IO_TYPE"] not in want:
            add(pin, "io_type", "/".join(want), r["IO_TYPE"])
        anet = a["net_in"] or a["net_out"]
        if anet and r["lifted_net"] and anet != r["lifted_net"]:
            add(pin, "net", anet, r["lifted_net"], "net ids are per-lift numbering; compare names")
        if a["label"] and r["label"] and a["label"] != r["label"]:
            add(pin, "label", a["label"], r["label"])
    return rows


def write_tsv(path, cols, rows):
    with open(path, "w", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(cols)
        for r in rows:
            w.writerow([("" if r.get(c) is None else r.get(c)) for c in cols])


# -------------------------------------------------------------------------------- data access ----
def gate_info(gate_db):
    """Latest full gate run, headline, per-PIO-field verdict counts, tier of every rule claim."""
    import machxo2_report as R
    from sqlalchemy import create_engine
    eng = create_engine(f"sqlite:///{gate_db}")
    with eng.connect() as conn:
        run = R.resolve(conn)
        head = R.headline_text(R.totals(conn, run.id))
    c = sqlite3.connect(f"file:{gate_db}?mode=ro", uri=True)
    counts = {}
    for f, v, n in c.execute("select field, verdict, sum(count) from gate_verdicts where run_id=? and field like 'PIO.%' "
                             "group by field, verdict", (run.id,)):
        counts.setdefault(f, {})[v] = n
    rules = {}
    for key, tier in c.execute("select subject_key, tier from claims where space='oracle-verdict' and subject_key like 'rule|%'"):
        rules[key.split("|", 1)[1]] = tier
    lut = c.execute("select meaning, tier from claims where subject_key like '%SLICE.K.INIT|absent' limit 1").fetchone()
    return dict(run=run, headline=head, counts=counts, rules=rules, lut_default=lut, conn=c)


def device_pins(c, device, package):
    c.row_factory = sqlite3.Row
    rows = c.execute("select * from device_pins where device=? and package=? order by cast(pin as int)",
                     (device, package)).fetchall()
    if not rows:
        sys.exit(f"board_release: no device_pins rows for {device}/{package} in the gate DB")
    return {int(r["pin"]): dict(r) for r in rows}


def verilog_ports(text):
    """{pin: (dir, name, comment)} from the module port list comments '// pin N ...'."""
    out = {}
    for m in re.finditer(r"^\s*(input|output|inout)\s+wire\s+(?:\[[^\]]*\]\s*)?(\w+)\s*,?\s*//\s*pin (\d+)\s*(.*)$", text, re.M):
        out[int(m.group(3))] = (m.group(1), m.group(2), m.group(4).strip())
    return out


def resolve_path(board_dir, rel, main):
    """board.toml-relative path; from a worktree, falls back to the same path under the main checkout."""
    p = (board_dir / rel).resolve()
    if p.exists():
        return p
    alt = (main / os.path.relpath(board_dir, REPO) / rel).resolve()
    if alt.exists():
        return alt
    sys.exit(f"board_release: not found: {p} (also tried {alt})")


def config_path(board_dir, cfg, label, main):
    return resolve_path(board_dir, cfg["bitstreams"][label]["config"], main)


def config_pads(cfgp, device):
    """{(row,col,pio): corrected props}, pc_lift  — via the lifter's own corrections (as fpga_iomap.py)."""
    from lifters.machxo2_lift import (DEF_DBROOT, MachXO2Lift, _correct_pio_iostandard, bank_vccio_exact)
    from native_trellis.geometry import ChipGeometry
    tile_rc = dict(ChipGeometry(device, DEF_DBROOT).tile_rc)
    sites = IO.parse_config(str(cfgp), tile_rc)
    pc = MachXO2Lift(device).parse_config(str(cfgp))
    out = {}
    for (r, c, p), props in sites.items():
        cor = _correct_pio_iostandard(props, bank_vccio_exact(pc.enums, pc.tile_type, r, c))
        cor["_vccio"] = bank_vccio_exact(pc.enums, pc.tile_type, r, c) or ""
        out[(r, c, p)] = cor
    return out


def build_pinout(dpins, padmap, tri, netname, ports, pll_pins, cfgpads, gate, hips_note=None):
    rows, lifted = [], {}
    fprov = {f: field_provenance(gate["counts"].get(GATE_FIELD[f])) for f in PROV_FIELDS}
    for pin, d in dpins.items():
        site = d["io_site"] or ""
        m = re.match(r"R(\d+)C(\d+):PIO(\w)", site)
        key = (int(m.group(1)), int(m.group(2)), m.group(3)) if m else None
        props = dict(cfgpads.get(key, {})) if key else {}
        pm, port = padmap.get(pin), ports.get(pin)
        special = json.loads(d["func_names"] or "[]") if isinstance(d["func_names"], str) else (d["func_names"] or [])
        label = pm["label"] if pm else (port[1] if port else "")
        role_parts = []
        direction, net = "", ""
        if pm:
            direction = norm_dir(pm["direction"])
            if pin in tri and direction == "out":
                direction = "tristate"
            net = pm["net_in"] or pm["net_out"] or ""
            role_parts.append({"fabric": "fabric I/O", "pll": "PLL ref clock", "spi_cfg": ""}.get(
                pm["conn_class"], pm["conn_class"] or "fabric I/O"))
        elif port:
            direction = norm_dir(port[0])
            net = port[1]
            if re.search(r"EFB (SPI|I2C)", port[2]):
                role_parts.append("EFB " + re.search(r"EFB (SPI|I2C)", port[2]).group(1) + " pin")
            else:
                role_parts.append("fabric I/O")
        if pin in pll_pins and "PLL ref clock" not in role_parts:
            role_parts.append("PLL ref clock")
        if d["special"] in ("config", "jtag") and special:
            role_parts.append(("sysCONFIG pin " if d["special"] == "config" else "JTAG pin ") + "/".join(special))
        used = bool(pm or port or pin in pll_pins)
        if not used and props and key and IO.is_configured({k: v for k, v in props.items() if not k.startswith("_")}):
            status = "configured-unrouted"
            direction = direction or ({"in": "in", "out": "out", "inout": "bidir"}.get(
                "in" if props.get("BASE_TYPE", "").startswith("INPUT") else "out" if props.get("BASE_TYPE", "").startswith("OUTPUT")
                else "inout" if props.get("BASE_TYPE") else "", ""))
        else:
            status = "used" if used else "unused"
        if not used and not role_parts:
            role_parts.append("no site (power/ground/NC)" if not site else
                              ("sysCONFIG pin " + "/".join(special) if d["special"] == "config" else "unused"))
        side = d["side"] or ""
        row = dict(pin=pin, pad_site=site, bank=d["bank"] if d["bank"] is not None else "", status=status,
                   direction=direction, IO_TYPE=(pm["iostd"] if pm and pm["iostd"] else props.get("BASE_TYPE", "")),
                   DRIVE=(pm["drive"] if pm and pm["drive"] else props.get("DRIVE", "")) if direction != "in" else "",
                   PULLMODE=(pm["pull"] if pm and pm["pull"] else props.get("PULLMODE", "")),
                   SLEWRATE=props.get("SLEWRATE", ""), OPENDRAIN=props.get("OPENDRAIN", ""),
                   HYSTERESIS=props.get("HYSTERESIS", ""), CLAMP=props.get("CLAMP", ""),
                   BANK_VCCIO=props.get("_vccio", ""), lifted_net=net, lifted_net_name=netname.get(net, ""),
                   role="; ".join(x for x in role_parts if x), label=label)
        pprops = dict(props)
        if "BASE_TYPE" not in pprops and row["IO_TYPE"] and pm:
            pprops["BASE_TYPE"] = row["IO_TYPE"]
        notes = []
        for f in PROV_FIELDS:
            if status == "unused" or not site:
                row["prov_" + f] = ""
                continue
            lab, rid = pad_provenance(f, direction if direction != "tristate" else "out", pprops, side, fprov, gate["rules"], d["special"] or "")
            row["prov_" + f] = lab
            if rid:
                notes.append(f"{f}:{rid}")
        row["prov_rules"] = ",".join(notes)
        rows.append(row)
        lifted[pin] = dict(row, used=status == "used")
    return rows, lifted


def git_head():
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True).stdout.strip()


def stage_dir(main_co, label):
    return main_co / "tmp" / "stage" / label


def copy_staged(stage, out, label):
    """Copy the optional staged artefacts into the pack.  -> {name: True/False} (present)."""
    names = [f"{label}_rtl.v", f"{label}_rtl_report.json", "names.anchored.tsv", "nets.anchored.tsv"]
    got = {}
    for n in names:
        src = stage / n
        got[n] = src.exists()
        if src.exists():
            (out / n).write_bytes(src.read_bytes())
    return got


def copy_replacement_diff(main_co, stage, out):
    """Latest replacement_diff report (staging first, then its default work dir) -> out/replacement_diff/."""
    for d in (stage / "replacement_diff", main_co / "tmp" / "replacement_diff"):
        if (d / "report.md").exists():
            (out / "replacement_diff").mkdir(exist_ok=True)
            for n in ("report.md", "result.json"):
                if (d / n).exists():
                    (out / "replacement_diff" / n).write_bytes((d / n).read_bytes())
            return str(d)
    return None


def simplify_summary(rep):
    """Proof result of the simplify pass from <label>_rtl_report.json (formal + cosim)."""
    if not rep:
        return None
    eq = rep.get("equiv") or {}
    po = rep.get("per_output") or {}
    cos = rep.get("cosim") or rep.get("cosim_result") or {}
    return dict(
        verdict=rep.get("verdict"), transforms=rep.get("transforms"),
        formal=dict(proven=po.get("proven", eq.get("proven")), undecided=po.get("undecided", eq.get("n_unproven")),
                    diverging=po.get("diverges"), total=po.get("total", eq.get("total")),
                    all_proven=eq.get("all_proven")),
        cosim=dict(samples=cos.get("samples"), divergences=cos.get("divergences", cos.get("known_value_divergences")),
                   raw=cos or None),
        negative_control=rep.get("negative_control"),
        out_metrics=rep.get("out_metrics"))


def naming_counts(lc, bs):
    """{source: {confidence: n}} from name_anchors; llm names are speculative."""
    out = {}
    for src, conf, n in lc.execute("select source, confidence, count(*) from name_anchors where bitstream=? "
                                   "group by source, confidence", (bs,)):
        out.setdefault(src, {})[conf] = n
    return dict(by_source_confidence=out, total=sum(n for d in out.values() for n in d.values()),
                speculative_sources=["llm"] if "llm" in out else [],
                note="llm names are speculative (cached model output, unverified); spi/pads/structure are evidence-derived")


def read_json(p):
    p = Path(p)
    return json.loads(p.read_text()) if p.exists() else None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--board", required=True)
    ap.add_argument("--label", required=True)
    ap.add_argument("--out")
    ap.add_argument("--loop-dir", help="board_loop output dir (default <main checkout>/tmp/board_loop/<label>)")
    ap.add_argument("--gate-db", help="machxo2 gate DB (default dbtools.family_db('machxo2'))")
    a = ap.parse_args()
    (REPO / "tmp" / "logs").mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                        handlers=[logging.FileHandler(REPO / "tmp" / "logs" / "board_release.log"), logging.StreamHandler()])
    import dbtools
    main_co = Path(dbtools.MAIN)
    board_dir = Path(a.board).resolve()
    cfg = tomllib.loads((board_dir / "board.toml").read_text())
    b = cfg["board"]
    if b.get("lifter") != "machxo2":
        sys.exit(f"board_release: lifter {b.get('lifter')!r} unsupported (machxo2 only)")
    loop = Path(a.loop_dir) if a.loop_dir else main_co / "tmp" / "board_loop" / a.label
    if a.out:
        out = Path(a.out)
    else:   # durable, versioned, in the board owner's tree; never tmp/ (Dan 2026-12-16)
        rdir = cfg.get("release", {}).get("dir") or sys.exit("board_release: board.toml [release] dir unset; pass --out")
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        base = (main_co / os.path.relpath(board_dir, REPO) / rdir).resolve()   # main-checkout relative, may not exist yet
        out = base / a.label / f"{stamp}-{git_head()[:9]}"
    out.mkdir(parents=True, exist_ok=False)
    gate_db = a.gate_db or dbtools.family_db("machxo2")

    gate = gate_info(gate_db)
    dpins = device_pins(gate["conn"], b["device"], b["package"])
    cfgp = config_path(board_dir, cfg, a.label, main_co)
    cfgpads = config_pads(cfgp, b["device"])

    lc = sqlite3.connect(f"file:{loop / 'pluribus.db'}?mode=ro", uri=True)
    lc.row_factory = sqlite3.Row
    bs = lc.execute("select id from bitstreams where label=?", (a.label,)).fetchone()
    if not bs:
        sys.exit(f"board_release: label {a.label} not in {loop / 'pluribus.db'}")
    bs = bs[0]
    padmap = {r["pin"]: dict(r) for r in lc.execute("select * from pad_map where bitstream=?", (bs,))}
    tri = {r["pin"] for r in lc.execute("select pin from pad_tristate where bitstream=?", (bs,))}
    netname = {r["net"]: r["name"] for r in lc.execute("select net, name from net_names where bitstream=?", (bs,))}
    pll_pins = set()
    for r in lc.execute("select pins from hard_ip where bitstream=? and prim='EHXPLLJ'", (bs,)):
        pp = json.loads(r["pins"]).get("CLKI") or {}
        if pp.get("pad_pin"):
            pll_pins.add(int(pp["pad_pin"]))
    vtext = (loop / f"{a.label}.v").read_text()
    ports = verilog_ports(vtext)

    rows, lifted = build_pinout(dpins, padmap, tri, netname, ports, pll_pins, cfgpads, gate)
    write_tsv(out / "pinout.tsv", PIN_COLS + ["prov_" + f for f in PROV_FIELDS] + ["prov_rules"], rows)

    ann_path = resolve_path(board_dir, cfg["files"]["pins_tsv"], main_co)
    xrows = xcheck(lifted, parse_annotation(ann_path))
    write_tsv(out / "pinout_xcheck.tsv", XCHECK_COLS, xrows)

    (out / f"{a.label}.v").write_text(vtext)
    prim = main_co / "tmp" / "rt" / f"{a.label}_prim" / "lifted_prim.v"
    if prim.exists():
        (out / f"{a.label}_prim.v").write_text(prim.read_text())

    stage = stage_dir(main_co, a.label)
    staged = copy_staged(stage, out, a.label)
    rdiff = copy_replacement_diff(main_co, stage, out)
    simp = simplify_summary(read_json(stage / f"{a.label}_rtl_report.json"))
    try:
        names = naming_counts(lc, bs)
    except sqlite3.OperationalError:
        names = None

    prov_counts = {f: {} for f in PROV_FIELDS}
    for r in rows:
        for f in PROV_FIELDS:
            if r["prov_" + f]:
                prov_counts[f][r["prov_" + f]] = prov_counts[f].get(r["prov_" + f], 0) + 1
    kinds = {}
    for x in xrows:
        kinds[x["kind"]] = kinds.get(x["kind"], 0) + 1
    head = re.search(r"Named nets: (\d+)/(\d+)\s+Named cells: (\d+)/(\d+)", vtext)
    run = gate["run"]
    rt = read_json(main_co / "tmp" / "rt" / f"{a.label}_prim" / "result.json")
    equiv = read_json(main_co / "tmp" / "v07_equiv" / "result.json")
    equiv_kc = read_json(main_co / "tmp" / "v07_equiv_keepconst" / "result.json")
    lut = gate["lut_default"]
    manifest = dict(
        label=a.label, board=str(board_dir), pluribus_commit=git_head(),
        gate=dict(run_id=run.id, tag=(run.params or {}).get("tag"), commit=run.commit, headline=gate["headline"]),
        loop_summary=read_json(loop / "summary.json"),
        verilog=dict(named_nets=head and [int(head.group(1)), int(head.group(2))],
                     named_cells=head and [int(head.group(3)), int(head.group(4))],
                     file=f"{a.label}.v", prim_file=f"{a.label}_prim.v" if prim.exists() else None),
        diamond_rebuild=rt and rt.get("stages"),
        staged_files=staged, replacement_diff_from=rdiff,
        simplification=simp, naming=names,
        equivalence=dict(recorded=bool(equiv or equiv_kc), result=equiv, keepconst_result=equiv_kc,
                         lut_default_claim=lut and dict(meaning=json.loads(lut[0]), tier=lut[1])),
        pinout=dict(pins=len(rows), by_status={s: sum(1 for r in rows if r["status"] == s)
                                              for s in sorted({r["status"] for r in rows})},
                    field_provenance=prov_counts),
        xcheck=dict(annotation=str(ann_path), rows=len(xrows), by_kind=kinds),
        notes=(cfg.get("release", {}).get(a.label, {}).get("notes", [])),
    )
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1, default=str) + "\n")
    log.info("release %s -> %s: %d pins, xcheck %s, provenance %s", a.label, out, len(rows), kinds, prov_counts)
    return 0


if __name__ == "__main__":
    sys.exit(main())
