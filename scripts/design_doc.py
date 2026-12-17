#!/usr/bin/env python3.15t
"""Generate tmp/stage/<label>/<label>_design.md from the lift DB, the RTL report and the board's data files (#249).

- Board-agnostic: board facts come from the DB, <stage>/<label>_rtl_report.json, board.toml, and
  <board>/design_doc.toml (static claims, each tagged with an evidence class and a source).
- Evidence classes: formal | sim | structural | TSV-only | llm-speculative.  Taken from the data's own tags;
  sim/formal results are quoted from stored reports, not re-run here.
- A claim whose `needs` anchors do not resolve on this label prints as "not verified on this label".
- Log: tmp/logs/design_doc.log.
"""
import argparse
import collections
import hashlib
import json
import os
import re
import sys
import tomllib
from pathlib import Path

REPO = Path(os.environ.get("PLURIBUS_REPO") or Path(__file__).resolve().parents[1])
sys.path.insert(0, str(REPO))

CLASSES = ("bench", "formal", "sim", "structural", "TSV-only", "llm-speculative")  # bench = hardware-confirmed
ORDER_CLASS = {  # vector order evidence (rtl_report order_evidence) -> evidence class
    "formal-arith": "formal", "sim-spi": "sim", "stage": "structural", "copy": "structural"}


class Doc:
    def __init__(self):
        self.out, self.claims, self.gaps = [], [], []

    def w(self, *lines):
        self.out.extend(lines)

    def h(self, level, title):
        self.w("", "#" * level + " " + title, "")

    def claim(self, section, cls, n=1):
        assert cls in CLASSES or cls.startswith("unclassified"), cls
        self.claims.extend([(section, cls)] * n)

    def table(self, head, rows):
        if self.out and self.out[-1].strip():
            self.w("")
        self.w("| " + " | ".join(head) + " |", "|" + "|".join("---" for _ in head) + "|")
        for r in rows:
            self.w("| " + " | ".join(str(c).replace("|", "\\|").replace("\n", " ") for c in r) + " |")
        self.w("")

    def gap(self, text):
        self.gaps.append(text)


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()[:12] if p and Path(p).exists() else "absent"


def bits_of(spec, byte=None):
    """'7:5' | 3 | None -> list of ints; multi-byte lanes offset by 8*byte."""
    if spec is None:
        return []
    off = 8 * int(byte) if byte is not None else 0
    s = str(spec)
    if ":" in s:
        hi, lo = (int(x) for x in s.split(":"))
        return [off + b for b in range(lo, hi + 1)]
    return [off + int(s)]


class Data:
    def __init__(self, a):
        self.label = a.label
        board = Path(a.board) if a.board else None
        if board is None:
            for b in sorted((REPO / "boards").glob("*/board.toml")):
                if a.label in tomllib.loads(b.read_text()).get("bitstreams", {}):
                    board = b.parent
                    break
        if board is None:
            sys.exit(f"FATAL: no board with bitstream label {a.label}; pass --board")
        self.board = (REPO / board).resolve() if not Path(board).is_absolute() else Path(board)
        self.toml = tomllib.loads((self.board / "board.toml").read_text())
        dd = self.board / "design_doc.toml"
        self.cfg = tomllib.loads(dd.read_text()) if dd.exists() else {}
        self.stage = Path(a.stage_dir) if a.stage_dir else REPO / "tmp" / "stage" / a.label
        self.out = Path(a.out) if a.out else self.stage / f"{a.label}_design.md"
        rp = self.stage / f"{a.label}_rtl_report.json"
        self.report_path = rp
        self.report = json.loads(rp.read_text()) if rp.exists() else {}
        self.rtl_path = self.stage / f"{a.label}_rtl.v"
        files = self.toml.get("files", {})
        ann = a.annotations or (self.board / files["annotations"] if "annotations" in files else None)
        if ann is None or not Path(ann).exists():
            guess = REPO / "tmp" / "analyst" / f"{a.label.lower()}_annotations.tsv"
            ann = guess if guess.exists() else None
        self.ann_path = Path(ann) if ann else None
        self.res_path = self.stage / "annotations.resolution.json"
        self.resolution = json.loads(self.res_path.read_text()) if self.res_path.exists() else None
        self.pins_audit = Path(a.pins_audit) if a.pins_audit else self.stage / "pins_audit.tsv"
        sp = (self.board / files["spi_registers"]) if "spi_registers" in files else None
        self.spi_tsv = sp if sp and sp.exists() else None
        rc = self.cfg.get("doc", {}).get("spi_reg_check_report", "tmp/spi_reg_check/{label}/report.json")
        rcp = REPO / rc.format(label=a.label)
        self.regcheck_path = rcp
        self.regcheck = json.loads(rcp.read_text()) if rcp.exists() else None
        if a.db:
            os.environ["PLURIBUS_SQLITE_PATH"] = a.db
        else:
            import dbtools
            dbtools.use_board_db(a.label)
        os.environ.setdefault("PLURIBUS_DB_BACKEND", "sqlite")
        import db
        if db.BACKEND != "sqlite":
            db.die("design_doc.py supports the sqlite backend only")
        self.con = db.connect_threadsafe()
        self.con.row_factory = __import__("sqlite3").Row
        self.db_path = os.environ.get("PLURIBUS_SQLITE_PATH", "")
        r = self.q("select id, device, package from bitstreams where label=?", a.label)
        if not r:
            db.die(f"label {a.label} not in {self.db_path}")
        self.bs, self.device, self.package = r[0]["id"], r[0]["device"], r[0]["package"]

    def q(self, sql, *args):
        return [dict(r) for r in self.con.execute(sql, args)]

    def qb(self, sql, *args):
        """query with the bitstream id as first parameter."""
        return self.q(sql, self.bs, *args)


# ---------------------------------------------------------------- sections

def clock_info(d):
    """-> (pll params, pll pins, {net: dict(output, mhz, ffs)}); frequencies from board.toml [pll] fin_mhz."""
    pll = d.qb("select name, params, pins from hard_ip where bitstream=? and prim='EHXPLLJ'")
    if not pll:
        return None, None, {}
    P, pins = json.loads(pll[0]["params"]), json.loads(pll[0]["pins"])
    fin = d.toml.get("pll", {}).get("fin_mhz")
    vco = fin / P["CLKI_DIV"] * P["CLKFB_DIV"] * P["CLKOP_DIV"] if fin else None
    div = {"CLKOP": P["CLKOP_DIV"], "CLKOS": P["CLKOS_DIV"], "CLKOS2": P["CLKOS2_DIV"], "CLKOS3": P["CLKOS3_DIV"]}
    ffs = {r["clk_net"]: r["ff_count"] for r in d.qb("select clk_net, ff_count from clock_domain_summary where bitstream=?")}
    out = {}
    for port, dv in div.items():
        net = (pins.get(port) or {}).get("net")
        out[port] = {"net": net, "div": dv, "mhz": (vco / dv if vco else None), "ffs": ffs.get(net, 0),
                     "enabled": P.get(port + "_ENABLE")}
    return P, {"vco": vco, "fin": fin, "pins": pins, "name": pll[0]["name"]}, out


def sec_inputs(D, d):
    D.h(2, "Inputs")
    rows = [("DB", d.db_path, sha(d.db_path)), ("RTL report", d.report_path, sha(d.report_path)),
            ("RTL", d.rtl_path, sha(d.rtl_path)), ("annotations", d.ann_path, sha(d.ann_path)),
            ("annotation resolution", d.res_path, sha(d.res_path)),
            ("SPI register TSV", d.spi_tsv, sha(d.spi_tsv)), ("spi_reg_check report", d.regcheck_path, sha(d.regcheck_path)),
            ("pins audit", d.pins_audit, sha(d.pins_audit)), ("board data", d.board / "design_doc.toml", sha(d.board / "design_doc.toml"))]
    def rel(p):
        try:
            return str(Path(p).resolve().relative_to(REPO))
        except (ValueError, TypeError):
            return str(p) if p else "none"
    D.table(["input", "path", "sha256[:12]"], [(a, rel(b), c) for a, b, c in rows])
    D.w("Evidence classes: **formal** (equivalence/property check that fails on a wrong claim), **sim** (stored simulation check), "
        "**structural** (read off the lifted netlist/cone), **TSV-only** (board data file, nothing checks it), "
        "**llm-speculative** (model-suggested name or role). sim/formal are quoted from stored reports, not re-run by this generator. "
        "Yosys equivalence between lift and RTL is rename/order-blind and is never used as proof of a name or bit order.")


def sec_blocks(D, d, clk):
    D.h(2, "Block diagram")
    P, info, outs = clk
    cdc = d.qb("select src_clk, dst_clk, count(*) n from cdc_synchronisers where bitstream=? group by 1,2")
    ebr = d.qb("select block, prim, params from ebr_cells where bitstream=? order by block")
    dpr = d.qb("select count(*) n from hard_ip where bitstream=? and prim='DPR16X4C'")[0]["n"]
    oddr = d.qb("select name, params, pins from hard_ip where bitstream=? and prim='ODDRXE'")
    efb = d.qb("select kind, length from efb_config where bitstream=?")
    chips = collections.OrderedDict()
    for r in d.qb("select coalesce(chip_ref,'(none)') c, label, direction from pad_map where bitstream=? order by pin desc"):
        chips.setdefault(r["c"], []).append(r)
    L = ["```mermaid", "flowchart LR"]
    L.append('  CLKI["CLKI pad"] --> PLL')
    if P:
        wb = " + WB" if P.get("PLL_USE_WB") == "ENABLED" else ""
        L.append(f'  PLL["EHXPLLJ{wb}<br/>VCO {info["vco"]:.0f} MHz"]' if info["vco"] else '  PLL["EHXPLLJ"]')
        for port, o in outs.items():
            mhz = f'{o["mhz"]:g} MHz' if o["mhz"] else "?"
            L.append(f'  PLL -->|"{port} {mhz}"| C_{port}(("{o["net"]}<br/>{o["ffs"]} FFs"))')
    if efb:
        L.append('  SPIPADS["SPI pads"] <--> EFB["EFB (SPI slave' + (", WB->PLL" if P and P.get("PLL_USE_WB") == "ENABLED" else "") + ')"]')
        if P and P.get("PLL_USE_WB") == "ENABLED":
            L.append("  EFB -->|WB regs| PLL")
    kinds = collections.Counter((r["prim"], json.loads(r["params"]).get("DATA_WIDTH_A", json.loads(r["params"]).get("DATA_WIDTH_W")),
                                 json.loads(r["params"]).get("DATA_WIDTH_B", json.loads(r["params"]).get("DATA_WIDTH_R"))) for r in ebr)
    for i, ((prim, wa, wb_), n) in enumerate(kinds.items()):
        L.append(f'  EBR{i}["{n} x {prim} {wa}/{wb_} bit"]')
    if dpr:
        L.append(f'  DPR["{dpr} x DPR16X4C (distributed RAM)"]')
    if oddr:
        L.append(f'  ODDR["{len(oddr)} x ODDRXE"]')
    for c, rows in chips.items():
        role = D_chip(d, c)
        L.append(f'  IO_{re.sub("[^A-Za-z0-9]", "_", c)}["{c}: {role}<br/>{len(rows)} pads"]')
    nets = {o["net"]: p for p, o in outs.items()}
    for r in cdc:
        s, t = nets.get(r["src_clk"], r["src_clk"]), nets.get(r["dst_clk"], r["dst_clk"])
        L.append(f'  C_{s} -.->|"CDC x{r["n"]}"| C_{t}')
    L = [x for x in L if x]
    L.append("```")
    D.w(*L)
    D.w("")
    D.w("Edges and node labels: structural (hard_ip / ebr_cells / cdc_synchronisers / clock_domain_summary / pad_map). "
        "Which EBR/DPR/ODDR attaches to which clock or pad is in the tables below; the diagram does not assert block roles.")
    D.claim("blocks", "structural", 3)
    D.w("", "**Hard cells**", "")
    D.table(["class", "count", "detail"],
            [("EHXPLLJ", 1 if P else 0, info["name"] if P else ""), ("EFB", len(efb) and 1,
             ", ".join(f'{r["kind"]} ({r["length"]} B)' for r in efb)),
             ("EBR", len(ebr), "; ".join(f"{n} x {p} {a}/{b}" for (p, a, b), n in kinds.items())),
             ("DPR16X4C", dpr, ""), ("ODDRXE", len(oddr), "")])
    D.w("", "**IO by chip** (pad_map; role is a board-data statement)", "")
    rows = []
    for c, rr in chips.items():
        ch = d.cfg.get("chip", {}).get(c, {})
        rows.append((c, len(rr), ", ".join(x["label"] or "?" for x in rr[:6]) + (" ..." if len(rr) > 6 else ""),
                     ch.get("role", "no role in board data"), ch.get("evidence", "-"), ch.get("source", "-")))
        if ch:
            D.claim("blocks", ch.get("evidence", "TSV-only"))
        elif c not in ("(none)", "?"):
            D.gap(f"chip {c} has no role in boards/{d.board.name}/design_doc.toml")
    D.table(["chip", "pads", "pad labels", "role", "evidence", "source"], rows)


def D_chip(d, c):
    ch = d.cfg.get("chip", {}).get(c)
    return (ch["role"].split("(")[0].strip() if ch else "pads")


def sec_clocks(D, d, clk):
    D.h(2, "Clock domains, PLL, CDC")
    P, info, outs = clk
    if not P:
        D.w("No EHXPLLJ in this lift."); D.gap("no PLL lifted (clock section empty)"); return
    D.w(f"PLL `{info['name']}`: CLKI_DIV {P['CLKI_DIV']}, CLKFB_DIV {P['CLKFB_DIV']}, CLKOP_DIV {P['CLKOP_DIV']}, "
        f"FEEDBK_PATH {P['FEEDBK_PATH']}, PLL_USE_WB {P['PLL_USE_WB']}. Params decoded from the GPLL tile (structural). "
        f"Fin = {info['fin']} MHz is off-chip: from board.toml [pll] (TSV-only); VCO = Fin / CLKI_DIV x CLKFB_DIV x CLKOP_DIV = "
        f"{info['vco']:g} MHz.")
    D.claim("clocks", "structural"); D.claim("clocks", "TSV-only")
    sm = {r["clk_net"]: r for r in d.qb("select clk_net, ff_count, hpbx_track from clock_domain_summary where bitstream=?")}
    D.table(["PLL port", "enabled", "divider", "MHz (from Fin)", "net", "FFs", "HPBX track"],
            [(p, o["enabled"], o["div"], f'{o["mhz"]:g}' if o["mhz"] else "?", o["net"], o["ffs"],
              (sm.get(o["net"]) or {}).get("hpbx_track")) for p, o in outs.items()])
    D.claim("clocks", "structural", len(outs))
    cdc = d.qb("select src_clk, dst_clk, count(*) n from cdc_synchronisers where bitstream=? group by 1,2 order by n desc")
    nets = {o["net"]: p for p, o in outs.items()}
    D.w("**CDC two-FF synchronisers** (cdc_synchronisers: src FF -> stage1 -> stage2 in the destination domain; structural)", "")
    D.table(["from", "to", "count"], [(f'{nets.get(r["src_clk"], "?")} ({r["src_clk"]})', f'{nets.get(r["dst_clk"], "?")} ({r["dst_clk"]})', r["n"]) for r in cdc])
    D.claim("clocks", "structural", len(cdc))
    trk = d.toml.get("sim", {}).get("pll_tracks", {})
    for port, tr in trk.items():
        got = (sm.get((outs.get(port) or {}).get("net")) or {}).get("hpbx_track")
        if got != tr:
            D.w(f"Mismatch: board.toml [sim.pll_tracks] puts {port} on {tr}; the lift's clock_domain_summary has {got}.")
            D.gap(f"HPBX track for {port}: board.toml says {tr}, DB says {got} (one of them is wrong)")
    xs = d.qb("select count(*) n from clock_crossings where bitstream=?")
    if xs and xs[0]["n"]:
        D.w(f"clock_crossings rows (all crossing FFs, incl. unsynchronised): {xs[0]['n']}; synchronised: {sum(r['n'] for r in cdc)}. "
            "The difference is a list of crossings with no two-FF synchroniser (open item, not asserted safe).")
        D.gap(f"{xs[0]['n'] - sum(r['n'] for r in cdc)} clock_crossings rows are not two-FF synchronisers (inspect clock_crossings)")


def sec_spi(D, d):
    D.h(2, "SPI protocol and register map")
    regs = d.qb("select bank, address, name, direction, width, frame, status, bit_fields from spi_registers where bitstream=? "
                "order by case bank when 'CMD' then 0 when 'WRITE' then 1 when 'CTRL' then 2 else 3 end, address")
    efb = d.qb("select kind, payload from efb_config where bitstream=?")
    if efb:
        D.w(f"EFB SPI hard block: {', '.join(e['kind'] for e in efb)} config present (structural). Frames below come from the board "
            "register TSV (TSV-only) unless a bit row says otherwise.")
    cmds = [r for r in regs if r["bank"] == "CMD"]
    D.w("", "**Commands**", "")
    D.table(["cmd", "name", "frame", "evidence"], [(f'0x{r["address"]:02x}', r["name"], r["frame"], "TSV-only") for r in cmds])
    D.claim("spi", "TSV-only", len(cmds))
    rc = d.regcheck
    res = collections.defaultdict(list)
    if rc:
        for x in rc["results"]:
            res[(int(x["reg"], 16), x["name"])].append(x)
        D.w(f"spi_reg_check (stored report, label {rc.get('label')}): {rc['counts']}; {rc.get('efb_activity','')}. "
            f"lift_faults: {rc.get('lift_faults')}.")
    else:
        D.w("spi_reg_check report not found: no register bit has sim evidence in this document.")
        D.gap("spi_reg_check report absent: all register bits fall back to structural / TSV-only")
    ann = {}
    for a in (d.resolution or {}).get("annotations", []):
        m = re.match(r"^spi:(?:\w+:)?(?:REG|0x)?([0-9A-Fa-f]+)\.bit(\d+)$", a["anchor"])
        if m and a["status"] == "resolved" and ">" not in a["anchor"]:
            ann[(int(m.group(1), 16), int(m.group(2)))] = a
    acls = d.cfg.get("annotation_class", {})
    tally = collections.Counter()
    for bank in ("WRITE", "CTRL", "READ"):
        rr = [r for r in regs if r["bank"] == bank]
        if not rr:
            continue
        D.w("", f"**{bank} bank**", "")
        rows = []
        for r in rr:
            bf = json.loads(r["bit_fields"]) if r["bit_fields"] else []
            mine = res.get((r["address"], r["name"]), [])
            if not bf:
                rows.append((f'0x{r["address"]:02x}', r["name"], "-", "(no bit_fields)", r["status"], "TSV-only", ""))
                tally["TSV-only"] += 1
                continue
            for f in bf:
                bits = bits_of(f.get("bits", f.get("bit")), f.get("byte"))
                name = f.get("name", "")
                override = next((ann[(r["address"], b)] for b in bits if (r["address"], b) in ann), None)
                chk = [x for x in mine if x["bit"] in bits and x["status"] in ("PASS", "FAIL", "X")]
                kinds = sorted({x["kind"] for x in chk})
                fails = [x for x in chk if x["status"] != "PASS"]
                if fails:
                    cls = "sim"; why = f"FAIL: {fails[0]['detail']}"
                elif chk and len({x["bit"] for x in chk if x["kind"] == "ff_level"}) >= len(bits) or (chk and not bits):
                    cls = "sim"; why = f"{len(chk)} PASS ({', '.join(kinds)})"
                elif chk:
                    cls = "sim"; why = f"{len(chk)} PASS ({', '.join(kinds)}), {len(bits)-len({x['bit'] for x in chk})} bit(s) unchecked"
                elif f.get("expect"):
                    cls = "structural"; why = "lift FF mapping in TSV expect; no sim result"
                elif override:
                    cls = acls.get(override["anchor"], "unclassified-annotation"); why = ""
                else:
                    cls = "TSV-only"; why = ""
                if override:
                    ocl = acls.get(override["anchor"], "unclassified-annotation")
                    name = f'{override["name"]} (analyst; TSV: {name})'
                    why = (why + "; " if why else "") + f'annotation {override["anchor"]} = {ocl} [{override["evidence"]}]'
                    if cls == "TSV-only" or cls == "structural":
                        cls = ocl
                ranges = f"{max(bits)}:{min(bits)}" if len(bits) > 1 else str(bits[0]) if bits else f.get("bits", "?")
                tally[cls if cls in CLASSES else "unclassified"] += 1
                rows.append((f'0x{r["address"]:02x}', r["name"], ranges, name, f.get("status", r["status"]), cls, why))
        D.table(["reg", "register", "bits", "field", "TSV status", "evidence", "detail"], rows)
    for k, n in tally.items():
        D.claim("spi", k if k in CLASSES else "unclassified-annotation", n)
    D.w("Bit-field rows by evidence class: " + ", ".join(f"{k} {tally[k]}" for k in sorted(tally)) + ".")
    for k in ("TSV-only", "structural", "unclassified"):
        if tally.get(k):
            D.gap(f"{tally[k]} SPI bit-field rows are {k} (no sim check): see SPI tables")


def sec_capture(D, d, clk):
    D.h(2, "Capture pipeline")
    P, info, outs = clk
    ebr = d.qb("select block, prim, params from ebr_cells where bitstream=? order by block")
    pins = collections.defaultdict(dict)
    for r in d.qb("select block, pin, net from ebr_pins where bitstream=? and pin like 'CLK%'"):
        pins[r["block"]][r["pin"]] = r["net"]
    nets = {o["net"]: p for p, o in outs.items()}
    roles = {k.upper(): (v["role"], v["evidence"], v["source"]) for k, v in d.cfg.get("ebr", {}).items()}
    for x in (d.regcheck or {}).get("results", []):
        if x["kind"] == "dds_freq":
            for m in re.finditer(r"ebr_(r\d+c\d+)_", x["detail"]):
                roles[m.group(1).upper()] = ("AWG phase-accumulator / table address", "sim", f'spi_reg_check dds_freq {x["status"]} (reg {x["reg"]})')
    rows = []
    for e in ebr:
        p = json.loads(e["params"])
        w = p.get("DATA_WIDTH_A", p.get("DATA_WIDTH_W")); r_ = p.get("DATA_WIDTH_B", p.get("DATA_WIDTH_R"))
        clks = ", ".join(f"{k}={nets.get(v, v)}" for k, v in sorted(pins[e["block"]].items()) if k.startswith("CLK"))
        role = roles.get(e["block"], ("unassigned (no role source)", "structural", "ebr_cells"))
        rows.append((e["block"], e["prim"], f"{w}/{r_}", clks or "-", role[0], role[1], role[2]))
        D.claim("capture", role[1])
        if role[0].startswith("unassigned"):
            D.gap(f"EBR {e['block']} has no role source (structural params only)")
    D.table(["EBR", "prim", "port widths", "clock pins -> PLL port", "role", "evidence", "source"], rows)
    dpr = d.qb("select count(*) n from hard_ip where bitstream=? and prim='DPR16X4C'")[0]["n"]
    wck = collections.Counter()
    for r in d.qb("select pins from hard_ip where bitstream=? and prim='DPR16X4C'"):
        pp = json.loads(r["pins"]); wck[(nets.get((pp.get("WCK") or {}).get("net"), (pp.get("WCK") or {}).get("net")))] += 1
    D.w(f"Distributed RAM: {dpr} x DPR16X4C (4-bit x 16 deep), write clock domain(s): "
        + ", ".join(f"{k} x{v}" for k, v in wck.items()) + " (structural). Delay-line role is not asserted by any data source.")
    D.claim("capture", "structural")
    adc = d.qb("select label, direction from pad_map where bitstream=? and label like 'ADC%'")
    if adc:
        D.w(f"ADC pads in pad_map: {len(adc)} ({sum(a['direction']=='in' for a in adc)} in, {sum(a['direction']=='out' for a in adc)} out): "
            "data bits 7:0 per channel in, encode clock per channel out via ODDR (pad_map / hard_ip; structural).")
        D.claim("capture", "structural")
    D.w("", "**PLL CTRL write [c8][A][D] and clk_main arithmetic**", "")
    pc = d.cfg.get("pll_ctrl", {})
    if P and info["vco"] and pc:
        key = pc["out_div_key"]
        D.w(f"Bitstream {key} = {P[key]} -> arm byte {P[key]-1:#04x} reproduces the lifted PLL output "
            f"({info['vco']/P[key]:g} MHz). Computed (structural). Strobe period = (arm+1)(div+1) x {1000/info['vco']:g} ns (computed from VCO).")
        rr = []
        for arm in pc["sample_arms"]:
            for dv in pc["sample_div"]:
                rr.append((f"{arm:#04x}", dv, f"{info['vco']/(arm+1):g}", f"{(arm+1)*(dv+1)*1000/info['vco']:g}"))
        D.table(["arm byte", "div", "clk_main MHz", "strobe ns"], rr)
        D.claim("capture", "structural")
    claims_for(D, d, "capture")
    D.w("", "Capture-state FSM candidates: see the FSMs section (reachable-state tables, structural).")


def claims_for(D, d, section):
    anchors = {a["anchor"]: a["status"] for a in (d.resolution or {}).get("annotations", [])}
    cs = [c for c in d.cfg.get("claim", []) if c["section"] == section]
    if not cs:
        return
    D.w("")
    rows = []
    for c in cs:
        need = c.get("needs", [])
        bad = [n for n in need if anchors.get(n) != "resolved"]
        ev = c["evidence"] if not bad else f'{c["evidence"]} (not verified on this label: {", ".join(bad)} unresolved)'
        rows.append((c["text"], ev, c["source"]))
        D.claim(section, c["evidence"])
        if bad:
            D.gap(f"claim not verified on {d.label} ({', '.join(bad)} unresolved): {c['text'][:70]}")
    D.table(["claim", "evidence", "source"], rows)


def sec_trigger(D, d):
    D.h(2, "Trigger path")
    claims_for(D, d, "trigger")
    claims_for(D, d, "timebase")


def vec_table(rep):
    return rep.get("order_evidence", {}).get("vectors", [])


def sec_fsm(D, d):
    D.h(2, "FSMs")
    rep = d.report
    fs = rep.get("fsms", [])
    if not fs:
        D.w("No FSMs in the RTL report."); D.gap("rtl report has no fsms (run machxo2_simplify with --words)"); return
    D.w("State sets are enumerated from the lifted next-state logic (structural). They say which encodings are reachable, "
        "not what a state means. Names are the simplifier's; the per-bit name source is from name_anchors.")
    for f in fs:
        srcs = []
        for b in f["bits"]:
            r = d.qb("select source, name from name_anchors where bitstream=? and name=? and kind='cell' order by id limit 1", b)
            m = None if r else re.search(r"(r\d+c\d+_[A-Za-z0-9]+)", b)
            cell = "ff_" + m.group(1) if m else None
            r = r or (d.qb("select source, name from name_anchors where bitstream=? and target=? and kind='cell' order by id limit 1", cell) if cell else [])
            srcs.append(r[0]["source"] if r else "positional")
        D.h(3, f"{f['name']} (clk {f['clk']}, {len(f['bits'])} state bits)")
        D.w(f"- state bits: {', '.join(f['bits'])}; bit-name source: {', '.join(srcs)}",
            f"- init state {f['init_state']}; reachable {f['reachable']}; guard conditions {f['n_conditions']}; evidence: structural"
            + ("; names llm-only (llm-speculative)" if all(s == "llm" for s in srcs) else ""), "")
        D.table(["state", "next states"], [(k, ", ".join(map(str, v))) for k, v in sorted(f["transitions"].items(), key=lambda kv: int(kv[0]))])
        D.claim("fsm", "structural")
        if all(s in ("llm", "positional") for s in srcs):
            D.gap(f"FSM {f['name']}: state bits have only llm/positional names")


def sec_arith(D, d):
    D.h(2, "Arithmetic blocks")
    rep = d.report
    vs = [v for v in vec_table(rep) if v["kind"] in ("cnt", "sum")]
    oe = rep.get("order_evidence", {})
    if not vs:
        D.w("No counter/adder vectors in the RTL report."); return
    nc = oe.get("negative_controls", {})

    def vcls(v):
        c = ORDER_CLASS.get(v["order"].split(":")[0], "structural")
        if c == "formal" and not (nc.get(v["name"], {}).get("arith") and nc[v["name"]].get("reversed_fails")):
            return "structural"  # no failing negative control -> order not proven
        return c
    D.w("A vector is a counter/adder when its output is assigned as a whole word by `+`/`-`; the lift-vs-RTL equivalence is then "
        "order-sensitive. Class **formal** is granted only when the RTL report's negative control (bit-reversed wrapper) FAILS the "
        "equivalence for that vector; otherwise structural. The block's role is not claimed.")
    D.table(["vector", "kind", "bits", "order evidence", "negative control (reversed fails / unproven cells)", "class"],
            [(v["name"], v["kind"], v["bits"], v["order"],
              (f'{nc[v["name"]]["reversed_fails"]} / {nc[v["name"]]["unproven"]}' if v["name"] in nc else "none"), vcls(v)) for v in vs])
    D.claim("arith", "formal", sum(1 for v in vs if vcls(v) == "formal"))
    D.claim("arith", "structural", sum(1 for v in vs if vcls(v) != "formal"))
    ch = rep.get("chains", [])
    c = collections.Counter((x["kind"], x["bits"]) for x in ch)
    D.w(f"CCU2 carry chains recovered: {len(ch)} (structural): " + ", ".join(f"{k}/{b} bit x{n}" for (k, b), n in sorted(c.items())) + ".")
    D.claim("arith", "structural", len(ch))
    D.w("", "**All vectors by order evidence**", "")
    D.table(["evidence", "vectors", "bits", "class"],
            [(k, v["vectors"], v["bits"], ORDER_CLASS.get(k.split(":")[0], "structural")) for k, v in sorted(oe.get("classes", {}).items())])
    if "copy" in oe.get("classes", {}):
        D.gap("copy vectors: order inherited from the source vector, no independent check")
    if "stage" in oe.get("classes", {}):
        D.gap("shift registers: stage order only (MSB/LSB direction is a convention, not checked)")
    dem = rep.get("spi_lanes_demoted", {}).get("lanes", [])
    D.w(f"SPI lanes demoted to scalar for missing ff_level PASS: {len(dem)}.")


def sec_awg(D, d):
    D.h(2, "AWG / DDS")
    regs = d.qb("select address, name, width from spi_registers where bitstream=? and bank='WRITE' and name like 'AWG%' order by address")
    D.table(["reg", "name", "width"], [(f"0x{r['address']:02x}", r["name"], r["width"]) for r in regs])
    D.claim("awg", "TSV-only", len(regs))
    dds = [x for x in (d.regcheck or {}).get("results", []) if x["kind"] == "dds_freq"]
    for x in dds:
        D.w(f"- dds_freq {x['status']} (reg {x['reg']} {x['name']}): {x['detail']} (sim)")
        D.claim("awg", "sim")
    if not dds:
        D.gap("no dds_freq sim result: AWG frequency path unchecked")
    pw = [x for x in (d.regcheck or {}).get("results", []) if x["kind"] == "pwm_duty"]
    for x in pw:
        D.w(f"- pwm_duty {x['status']} (reg {x['reg']} {x['name']}): {x['detail']} (sim)")
        D.claim("awg", "sim")
    dac = d.qb("select label from pad_map where bitstream=? and label like 'DAC%' or (bitstream=? and label like 'AWG%')", d.bs)
    D.w(f"DAC / AWG pads: {', '.join(x['label'] for x in dac) or 'none'} (structural, pad_map)."); D.claim("awg", "structural")
    D.w("The 1024-byte AWG table is written by CMD 0x50 (TSV-only); which EBR holds it is in the Capture section role column.")
    if not any(c["section"] == "awg" for c in d.cfg.get("claim", [])):
        D.gap("AWG amplitude/offset/table data paths: no sim check beyond ff_level and dds_freq")
    claims_for(D, d, "awg")


def sec_595(D, d):
    D.h(2, "595 front-end")
    pads = d.qb("select chip_ref, label from pad_map where bitstream=? and (label like '%SRCLK' or label like '%RCLK' or label like '%_DS') order by label")
    D.table(["chip", "pad"], [(p["chip_ref"], p["label"]) for p in pads])
    D.claim("595", "TSV-only", len(pads))
    sh = [x for x in (d.regcheck or {}).get("results", []) if x["kind"] == "595_shift"]
    by = collections.Counter(x["status"] for x in sh)
    if sh:
        D.w(f"595_shift checks (stored spi_reg_check): {dict(by)}; each runs two bytes through the serial sequence and compares DS bits, "
            "latch count and clock count. Example: " + sh[0]["detail"] + " (sim)")
        D.claim("595", "sim", len(sh))
    else:
        D.gap("no 595_shift sim result")
    n = d.qb("select count(*) n from shift_reg_bits s join netlist_patterns p on p.id=s.pattern_id where p.bitstream=?")[0]["n"]
    D.w(f"Shift-register FFs recovered in the lift (shift_reg_bits, structural): {n} bits.")
    D.claim("595", "structural")


def sec_readback(D, d):
    D.h(2, "Read-back paths")
    regs = d.qb("select address, name, width, frame, status from spi_registers where bitstream=? and bank='READ' order by address")
    res = (d.regcheck or {}).get("results", [])
    rows = []
    for r in regs:
        rr = [x for x in res if x["kind"] == "read" and x["name"] == r["name"]]
        ev = "sim" if rr and all(x["status"] == "PASS" for x in rr) else "TSV-only"
        rows.append((f"0x{r['address']:02x}", r["name"], r["width"], r["status"], ev,
                     rr[0]["detail"] if rr else "no sim read result"))
        D.claim("readback", ev)
        if ev != "sim":
            D.gap(f"read register {r['name']} has no sim read check")
    D.table(["reg", "name", "width", "TSV status", "evidence", "detail"], rows)
    D.w("A 'read' sim result checks that the SPI byte on MISO equals the fabric value written to the EFB TXDR for that register; "
        "it does not check what the register value means.")
    eb = d.qb("select block, bus_role, count(*) n from ebr_buses where bitstream=? and bus_role like 'read%' group by 1,2 order by 1,2")
    D.w(f"EBR read buses: {len(eb)} (block, role) groups (structural, ebr_buses).")


def sec_naming(D, d):
    D.h(2, "Naming coverage")
    nm = d.report.get("naming", {})
    if nm:
        a = nm.get("after", nm)
        D.table(["measure", "FFs"], [(k, v) for k, v in a.items()])
        D.w("Measured on the emitted RTL file. meaning-bearing = analyst + board + spi + pads sources; structure names come from "
            "cell structure; llm names are comments only (llm-speculative); positional = no name.")
        D.claim("naming", "structural")
        if a.get("positional"):
            D.gap(f"{a['positional']} FFs positional")
        if a.get("llm"):
            D.gap(f"{a['llm']} FFs have only llm (speculative) names")
    anc = d.qb("select kind, source, count(*) n from name_anchors where bitstream=? group by 1,2 order by 1,2")
    D.table(["kind", "source", "anchors"], [(r["kind"], r["source"], r["n"]) for r in anc])


def evidence_class(ev):
    """Strongest class named in an annotation's evidence column (`sim: ...`, `structural: ...`, `bench: ...`, `|`-joined)."""
    tags = {part.strip().split(":", 1)[0].strip() for part in ev.split("|")}
    return next((c for c in ("bench", "formal", "sim", "structural") if c in tags), None)


def sec_annotations(D, d):
    D.h(2, "Analyst annotations")
    if not d.resolution:
        D.w("annotation resolution report not found."); D.gap("no annotations.resolution.json in the stage dir"); return
    s = d.resolution["summary"]
    D.w(f"Resolved {s['resolved']}, ambiguous {s['ambiguous']}, orphan {s['orphan']} (file {d.ann_path.name if d.ann_path else None}). "
        "Evidence class: design_doc.toml [annotation_class], else the strongest class named in the evidence column.")
    acls = d.cfg.get("annotation_class", {})
    rows = []
    for a in d.resolution["annotations"]:
        cls = acls.get(a["anchor"]) or evidence_class(a["evidence"]) or "unclassified-annotation"
        rows.append((a["anchor"], a["name"], a["status"], a.get("target") or "", a["desc"], cls, a["evidence"]))
        D.claim("annotations", cls if cls in CLASSES else "unclassified-annotation")
        if cls not in CLASSES:
            D.gap(f"annotation {a['anchor']} has no evidence class (evidence column or design_doc.toml [annotation_class])")
        if a["status"] != "resolved":
            D.gap(f"annotation {a['anchor']} is {a['status']} on {d.label}")
    D.table(["anchor", "name", "status", "resolved to", "meaning", "evidence", "source"], rows)


def sec_pins(D, d):
    D.h(2, "Pins audit")
    p = d.pins_audit
    if not p.exists():
        D.w("not generated (no pins_audit.tsv in the stage dir)."); D.gap("pins audit not generated"); return
    lines = [ln for ln in p.read_text().splitlines() if ln.strip() and not ln.startswith("#")]
    head = lines[0].split("\t")
    rows = [ln.split("\t") for ln in lines[1:]]
    D.w(f"{len(rows)} rows from {p.name}.")
    for col in ("status", "verdict", "result", "class", "evidence"):
        if col in head:
            i = head.index(col)
            D.w(f"By `{col}`: " + ", ".join(f"{k} {v}" for k, v in collections.Counter(r[i] if i < len(r) else "" for r in rows).most_common()) + ".")
    D.table(head, [r + [""] * (len(head) - len(r)) for r in rows[:200]])
    if len(rows) > 200:
        D.w(f"... {len(rows) - 200} more rows in the file.")


def sec_open(D, d):
    D.h(2, "Open questions and gaps")
    D.w("**From board data**", "")
    for o in d.cfg.get("open", []):
        D.w(f"- {o['text']} (source: {o['source']})")
    D.w("", "**Computed while generating this document**", "")
    seen = set()
    for g in D.gaps:
        if g not in seen:
            seen.add(g); D.w(f"- {g}")
    oq = d.qb("select issue_num, title, status from open_questions where bitstream=?")
    if oq:
        D.w("", "**DB open_questions**", "")
        for r in oq:
            D.w(f"- #{r['issue_num']} {r['title']} ({r['status']})")


def sec_summary(D, d, clk, body):
    P, info, outs = clk
    rep = d.report
    ffs = sum(o["ffs"] for o in outs.values())
    cells = d.qb("select count(*) n from hard_cells where bitstream=?")[0]["n"]
    eq = rep.get("equiv", {})
    t = collections.Counter(c for _, c in D.claims)
    lines = [f"# {d.label}: {d.cfg.get('doc', {}).get('title_suffix', 'design document (generated)')}", "",
             f"Generated by `scripts/design_doc.py --label {d.label}` from the lift DB and stored reports. Regenerate per bitstream version; "
             "no hand-written text except the tagged claims in the board data file.", "", "## Summary", ""]
    rows = [("board / device", f"{d.toml['board']['name']} / {d.device} {d.package}"),
            ("clock domains (FFs)", ", ".join(f"{p} {o['mhz']:g} MHz: {o['ffs']}" for p, o in outs.items() if o["ffs"] and o["mhz"]) or "n/a"),
            ("flip-flops (summed over domains)", ffs), ("hard cells in hard_cells", cells),
            ("lift == RTL equivalence (rename/order-blind)", f"{eq.get('proven','?')}/{eq.get('total','?')} outputs proven" if eq else "no RTL report"),
            ("SPI sim checks (stored)", json.dumps(d.regcheck["counts"]) if d.regcheck else "no report"),
            ("FSMs / vectors / chains", f"{len(rep.get('fsms', []))} / {rep.get('word_vectors', {}).get('vectors','?')} / {len(rep.get('chains', []))}"),
            ("analyst annotations", json.dumps(d.resolution["summary"]) if d.resolution else "none")]
    D.out, saved = lines, D.out
    D.table(["item", "value"], rows)
    D.w("**Claims by evidence class** (each table row above/below that carries a class is counted once)", "")
    D.table(["class", "claims"], [(c, t.get(c, 0)) for c in CLASSES] + [("unclassified", sum(v for k, v in t.items() if k not in CLASSES))])
    D.w("Sections: block diagram; clock domains/PLL/CDC; SPI protocol and register map; capture pipeline; trigger path; FSMs; "
        "arithmetic blocks; AWG/DDS; 595 front-end; read-back paths; naming coverage; pins audit; open questions and gaps.")
    D.out = lines + saved
    return D.out


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--label", required=True)
    ap.add_argument("--board", help="board dir (default: the boards/* whose board.toml lists the label)")
    ap.add_argument("--db"); ap.add_argument("--stage-dir"); ap.add_argument("--out")
    ap.add_argument("--annotations"); ap.add_argument("--pins-audit")
    a = ap.parse_args()
    d = Data(a)
    D = Doc()
    clk = clock_info(d)
    body = Doc()
    # body sections write into D; summary is prepended last (it needs the claim tally)
    for fn in (lambda: sec_blocks(D, d, clk), lambda: sec_clocks(D, d, clk), lambda: sec_spi(D, d), lambda: sec_capture(D, d, clk),
               lambda: sec_trigger(D, d), lambda: sec_fsm(D, d), lambda: sec_arith(D, d), lambda: sec_awg(D, d), lambda: sec_595(D, d),
               lambda: sec_readback(D, d), lambda: sec_naming(D, d), lambda: sec_annotations(D, d), lambda: sec_pins(D, d), lambda: sec_open(D, d)):
        fn()
    sec_inputs(D, d)
    sec_summary(D, d, clk, None)
    d.out.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join(D.out).rstrip() + "\n"
    d.out.write_text(text)
    (REPO / "tmp" / "logs").mkdir(parents=True, exist_ok=True)
    with open(REPO / "tmp" / "logs" / "design_doc.log", "a") as lg:
        lg.write(f"{d.label}: wrote {d.out} ({len(text.splitlines())} lines, {len(D.claims)} claims, {len(D.gaps)} gaps)\n")
    print(f"wrote {d.out}: {len(text.splitlines())} lines, {len(D.claims)} claims, {len(D.gaps)} gaps")


if __name__ == "__main__":
    main()
