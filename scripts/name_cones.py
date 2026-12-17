#!/usr/bin/env python3.15t
"""Readable names for a lifted netlist, keyed by stable anchors (#245, #210).  No board constants.

  python3.15t scripts/name_cones.py --bitstream V07 [--board boards/<b>] [--out-dir tmp/stage/V07] [--llm [--llm-model M]]

Priority (ONE place, resolve()): analyst > board TSV (pins/nets) > spi > pads > structure > llm.  Only analyst replaces a
board net name (never a pad name); the replaced name goes into the detail.  llm names are comment-only downstream.
Sources:
  spi        spi_registers.bit_fields[].expect: ff_level/level/reset_when FFs -> <REG>_<FIELD>[_<bit>]; CE LUT -> <REG>_WR_EN
  pads       pad_map labels propagated through BUF LUTs, capture FFs, ODDR D0/D1/RST, output drivers
  structure  CDC synchroniser stages, shift chains, CCU2 counters, EBR buses
  llm        local Ollama proposals per unnamed register group; read from a cache file, called only with --llm
  analyst    board file board.toml [files] annotations (analyst_anchors.py): portable anchors, top priority, never replaced.
             Any annotation that is orphan/ambiguous in this lift -> report written, then die() listing them.
Stores: name_anchors (anchor, source, confidence, detail, alias) + net_names/cell_names (what verilog.py reads).
  A replaced auto name is kept in name_anchors.prev and restored on re-run.
Out: <out-dir>/names.anchored.tsv (all rows) and nets.anchored.tsv (nets.tsv format, loader-compatible).
Log: tmp/logs/name_cones.log.  Loader anchors: net_anchor.py.
"""
import argparse
import hashlib
import json
import logging
import re
import sys
import time
import urllib.request
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
log = logging.getLogger("name_cones")

BOARD_SOURCES = ("pins_tsv", "fpga_nets_tsv")        # never replaced
PRIORITY = {"analyst": 100, "spi": 90, "pads": 80, "derived": 70, "structure": 60, "llm": 40}   # board TSV = 95 (resolve)
CONF = {"analyst": "inferred", "spi": "inferred", "pads": "inferred", "derived": "inferred", "structure": "inferred", "llm": "speculative"}
OLLAMA = "http://localhost:11434"
# Per-call limit: cold model load measured 92 s (gpt-oss:20b, 2026-12-16), warm replies are far shorter; x1.6 of cold.
# On expiry the group is logged and skipped (no cache row), the run continues.
LLM_TIMEOUT_S = 150
RE_CELL = re.compile(r"^(ff|lut|ccu2|dpram|spec_carry)_r(\d+)c(\d+)_(\w+)$")
RE_CONST = re.compile(r"^\d+'b[01]$")
RE_BUF = re.compile(r"^BUF\((\w+)\)$")


def ident(s):
    """Verilog-safe identifier body (keeps case)."""
    s = re.sub(r"[^A-Za-z0-9_$]+", "_", s or "").strip("_")
    return s or "unnamed"


def old_key(s):
    """Normalise a positional name: reg_r5c6[5] / spec_reg_r5c6_5 -> reg_r5c6_5."""
    s = re.sub(r"[^A-Za-z0-9_]+", "_", s or "").strip("_")
    return s[5:] if s.startswith("spec_") else s


def tile_of(cell):
    m = re.match(r"^\w+?_r(\d+)c(\d+)_(\w+)$", cell)
    return (int(m.group(1)), int(m.group(2)), m.group(3)) if m else None


def suffix_of(cell):
    return re.sub(r"^[a-z0-9]+_", "", cell)


@dataclass
class Proposal:
    kind: str            # net | cell
    target: str          # net id / cell id in this lift
    name: str
    source: str          # analyst | spi | pads | structure | llm
    detail: str = ""
    alias: str = ""      # lift-time positional name this replaced (set by apply_names)
    replaced: str = ""   # lower-priority names this one outranked ("spi X; board Y"), kept in the declaration comment
    derive: tuple = ()   # ((kind, target, tag), ...) in preference order: name = <name(target)>_<tag>[_q], first meaning-bearing one


@dataclass
class Lift:
    """Read-only snapshot of one lifted bitstream."""
    ffs: dict = field(default_factory=dict)        # cell -> dict(clk, ce, d, q)
    luts: dict = field(default_factory=dict)       # cell -> dict(z, fn, ins=[a,b,c,d])
    pads: list = field(default_factory=list)       # dict(pin, label, direction, net_in, net_out)
    net_names: dict = field(default_factory=dict)  # net -> (name, source)
    cell_names: dict = field(default_factory=dict)   # cell -> name
    aliases: dict = field(default_factory=dict)    # old positional name -> cell (from a previous run)
    spi: list = field(default_factory=list)        # spi_registers rows (dict)
    hard_ip: list = field(default_factory=list)    # dict(name, prim, pins)
    cdc: list = field(default_factory=list)        # dict(src_ff, stage1_ff, stage2_ff)
    shifts: list = field(default_factory=list)     # list of [ff cell] in chain order
    ebr_pins: list = field(default_factory=list)   # dict(block, pin, dir, net)
    ebr_buses: list = field(default_factory=list)  # dict(block, bus_role, bit_index, port, net)
    ffs_by_d: dict = field(default_factory=lambda: defaultdict(list))
    ffs_by_ce: dict = field(default_factory=lambda: defaultdict(list))
    cone_hash: dict = field(default_factory=dict)  # ff cell -> cone hash (cone_hashes)
    luts_by_in: dict = field(default_factory=lambda: defaultdict(list))
    ff_by_q: dict = field(default_factory=dict)
    lut_by_z: dict = field(default_factory=dict)
    exprs: dict = field(default_factory=dict)      # lut cell -> symbolic expr
    wire_nets: dict = field(default_factory=dict)  # RrCc_WIRE -> {nets} (arc sink and source side; wire: anchors)

    def index(self):
        self.ffs_by_d.clear()
        self.ffs_by_ce.clear()
        self.luts_by_in.clear()
        for c, f in self.ffs.items():
            if f["d"]:
                self.ffs_by_d[f["d"]].append(c)
            if f["ce"]:
                self.ffs_by_ce[f["ce"]].append(c)
        for c, f in sorted(self.ffs.items()):
            if f["q"]:
                self.ff_by_q[f["q"]] = c
        for c, l in self.luts.items():
            if l["z"]:
                self.lut_by_z[l["z"]] = c
            for n in l["ins"]:
                if n:
                    self.luts_by_in[n].append(c)
        for v in (*self.ffs_by_d.values(), *self.ffs_by_ce.values()):
            v.sort()
        for v in self.luts_by_in.values():
            v.sort()
        return self

    def is_board(self, net):
        return self.net_names.get(net, ("", ""))[1] in BOARD_SOURCES

    def is_pad_bound(self, net):
        return self.net_names.get(net, ("", ""))[1] == "pins_tsv"

    def is_auto(self, net):
        nm = self.net_names.get(net)
        return nm is None or nm[1].startswith("auto") or nm[1].startswith("name_cones")

    def buf_in(self, lut):
        """Input net if the LUT is a plain buffer, else None."""
        m = RE_BUF.match(self.luts[lut]["fn"] or "")
        if not m:
            return None
        pin = m.group(1)
        return dict(zip("abcd", self.luts[lut]["ins"])).get(pin)


# ── collectors ──────────────────────────────────────────────────────────────

def cell_for_old_name(lift, name, by_key):
    """Cell id a TSV positional FF name (reg_r5c6_5) referred to, or None."""
    k = old_key(name)
    return by_key.get(k) or lift.aliases.get(k)


def collect_spi(lift):
    """FFs/LUTs the SPI register map points at, named after register + field."""
    by_key = {old_key(n): c for c, n in lift.cell_names.items()}
    props, used_ff = [], set()
    ce_users = defaultdict(list)       # (reg, ce cell) -> field names

    def ff_prop(cell, base, detail):
        if cell in used_ff or cell not in lift.ffs:
            return
        used_ff.add(cell)
        props.append(Proposal("cell", cell, base, "spi", detail))
        q = lift.ffs[cell]["q"]
        if q:
            props.append(Proposal("net", q, base + "_q", "spi", detail))

    for r in lift.spi:
        reg = ident(r["name"])
        fields = r["bit_fields"] if isinstance(r["bit_fields"], list) else json.loads(r["bit_fields"] or "[]")
        top = r["expect"] if isinstance(r["expect"], list) else json.loads(r["expect"] or "[]")
        for f in fields + ([{"name": "", "expect": top}] if top else []):
            fname = ident(f.get("name", "")) if f.get("name") else ""
            for e in f.get("expect") or []:
                kind = e.get("kind")
                ffs = {}
                if kind == "ff_level":
                    ffs = {str(b): n for b, n in (e.get("ffs") or {}).items()}
                elif kind in ("level", "reset_when") and e.get("ff"):
                    ffs = {None: e["ff"]}
                for b, old in sorted(ffs.items(), key=lambda kv: str(kv[0])):
                    cell = cell_for_old_name(lift, old, by_key)
                    if cell is None:
                        continue
                    base = "_".join(x for x in (reg, fname) if x) if (b is None or len(ffs) == 1) else "_".join(x for x in (reg, fname, str(b)) if x)
                    ff_prop(cell, base, f"REG {r['bank']} 0x{int(r['address']):02x} {r['name']}.{f.get('name')}"
                            f" bit {b if b is not None else f.get('bit', f.get('bits'))} ({e.get('src', 'spi_registers')})")
                ce = e.get("ce")
                if kind == "ff_level" and ce in lift.luts:
                    ce_users[(reg, ce)].append(fname)
    per_reg = defaultdict(list)
    for (reg, ce), fns in sorted(ce_users.items()):
        per_reg[reg].append((ce, fns[0]))
    for reg, lst in sorted(per_reg.items()):
        for ce, fn0 in lst:
            z = lift.luts[ce]["z"]
            if z:
                nm = f"{reg}_WR_EN" if len(lst) == 1 else f"{reg}_{fn0}_WR_EN"
                props.append(Proposal("net", z, nm, "spi", f"CE of {reg} register FFs (spi_registers expect.ce)"))
    return props


def spi_bit_map(lift):
    """{(bank, address, reg name, register bit): [ff cells]} from spi_registers ff_level expects (portable anchor source)."""
    by_key = {old_key(n): c for c, n in lift.cell_names.items()}
    out = defaultdict(list)
    for r in lift.spi:
        fields = r["bit_fields"] if isinstance(r["bit_fields"], list) else json.loads(r["bit_fields"] or "[]")
        for f in fields:
            for e in f.get("expect") or []:
                if e.get("kind") != "ff_level":
                    continue
                for b, old in (e.get("ffs") or {}).items():
                    cell = cell_for_old_name(lift, old, by_key)
                    if cell is not None and cell in lift.ffs:
                        out[(r["bank"], int(r["address"]), r["name"], int(b))].append(cell)
    return out


def collect_analyst(lift, rows):
    """-> (proposals, report).  Report rows carry status resolved|ambiguous|orphan (+ note) per annotation."""
    import analyst_anchors as AA
    report = AA.resolve_all(lift, spi_bit_map(lift), rows)
    props = []
    for r in report:
        if r["status"] != "resolved":
            continue
        det = " | ".join(x for x in (r["desc"], r["evidence"]) if x).replace("\t", " ")
        if r["kind"] == "cell":
            props.append(Proposal("cell", r["target"], r["name"], "analyst", det))
            q = lift.ffs[r["target"]]["q"]
            if q and not lift.is_pad_bound(q):
                props.append(Proposal("net", q, r["name"] + "_q", "analyst", det))
        elif lift.is_pad_bound(r["target"]):
            r["note"] = f"net keeps its pad name {lift.net_names[r['target']][0]!r}; description recorded here only"
        else:
            props.append(Proposal("net", r["target"], r["name"], "analyst", det))
    return props, report


def analyst_failures(report):
    return [r for r in report if r["status"] != "resolved"]


def _walk_bufs(lift, net, depth=3):
    """Yield (net, [buf cells]) reached from `net` through single-fanout BUF LUTs."""
    seen = [(net, [])]
    cur = (net, [])
    for _ in range(depth):
        outs = [c for c in lift.luts_by_in.get(cur[0], []) if lift.buf_in(c) == cur[0]]
        if len(outs) != 1 or lift.luts[outs[0]]["z"] is None:
            break
        cur = (lift.luts[outs[0]]["z"], cur[1] + [outs[0]])
        seen.append(cur)
    return seen


def collect_pads(lift):
    """Propagate pad labels: input pad -> BUF LUTs -> capture FFs; output pad <- driver; ODDR D0/D1/RST."""
    props = []
    for p in lift.pads:
        label = p.get("label")
        if not label or label.startswith("pad_"):
            continue
        lb = ident(label)
        net_in, net_out = p.get("net_in"), p.get("net_out")
        if p.get("direction") in ("in", "inout") and net_in:
            for i, (net, bufs) in enumerate(_walk_bufs(lift, net_in)):
                for b in bufs[-1:]:
                    z = lift.luts[b]["z"]
                    props.append(Proposal("net", z, f"{lb}_buf{i}" if i > 1 else f"{lb}_buf", "pads", f"BUF from pad {p['pin']} {label}"))
                ffs = lift.ffs_by_d.get(net, [])
                for j, ff in enumerate(ffs):
                    base = f"{lb}_cap" if len(ffs) == 1 else f"{lb}_cap_{suffix_of(ff)}"
                    props.append(Proposal("cell", ff, base, "pads", f"FF D <- pad {p['pin']} {label}"))
                    if lift.ffs[ff]["q"]:
                        props.append(Proposal("net", lift.ffs[ff]["q"], base + "_q", "pads", f"Q of capture FF of pad {p['pin']} {label}"))
        if p.get("direction") in ("out", "inout") and net_out:
            n, drv, bufs = net_out, lift.ff_by_q.get(net_out), 0
            while not drv and bufs < 3 and n in lift.lut_by_z:
                src = lift.buf_in(lift.lut_by_z[n])
                if not src:
                    break
                n, bufs = src, bufs + 1
                drv = lift.ff_by_q.get(n)
            if drv:
                props.append(Proposal("cell", drv, f"{lb}_drv", "pads", f"FF drives pad {p['pin']} {label}"))
                if bufs:
                    props.append(Proposal("net", n, f"{lb}_drv_q", "pads", f"driver net of pad {p['pin']} {label}"))
    pad_by_pin = {p["pin"]: p for p in lift.pads}
    for h in lift.hard_ip:
        pins = h["pins"] if isinstance(h["pins"], dict) else json.loads(h["pins"] or "{}")
        q = pins.get("Q") or {}
        pp = pad_by_pin.get(q.get("pad_pin"))
        if h["prim"] != "ODDRXE" or not pp or not pp.get("label"):
            continue
        lb = ident(pp["label"])
        for port, sfx in (("D0", "ddr_d0"), ("D1", "ddr_d1"), ("RST", "ddr_rst")):
            net = (pins.get(port) or {}).get("net")
            if net and not RE_CONST.match(net) and not lift.is_board(net):
                props.append(Proposal("net", net, f"{lb}_{sfx}", "pads", f"{h['prim']} {h['name']}.{port} of pad {pp['pin']}"))
    return props


EBR_PIN_ROLE = re.compile(r"^(DO|DI|AD)([AB])(\d+)$")


def collect_structure(lift):
    props = []
    named = lambda net: net and not lift.is_auto(net)   # noqa: E731
    # CDC synchronisers: src FF -> stage1 -> stage2
    for c in lift.cdc:
        s = lift.ffs.get(c["src_ff"], {})
        base = lift.net_names.get(s.get("q"), ("", ""))[0] if named(s.get("q")) else f"cdc_{suffix_of(c['src_ff'])}"
        base = re.sub(r"_q$", "", ident(base))
        for st, cell in (("sync1", c["stage1_ff"]), ("sync2", c["stage2_ff"])):
            if cell in lift.ffs:
                dv = (("net", s.get("q"), st.upper()), ("cell", c["src_ff"], st.upper()))
                props.append(Proposal("cell", cell, f"{base}_{st}", "structure", f"CDC synchroniser stage of {c['src_ff']}", derive=dv))
                if lift.ffs[cell]["q"]:
                    props.append(Proposal("net", lift.ffs[cell]["q"], f"{base}_{st}_q", "structure", f"CDC synchroniser stage of {c['src_ff']}", derive=dv))
    # Shift chains
    for chain in lift.shifts:
        head = chain[0]
        d = lift.ffs.get(head, {}).get("d")
        base = ident(lift.net_names[d][0]) if named(d) else f"shreg_{suffix_of(head)}"
        base = re.sub(r"_q$", "", base)
        for i, cell in enumerate(chain):
            hq = lift.ffs[head]["q"]
            dv = ((("cell", head, f"D{i}"), ("net", hq, f"D{i}")) if i else ()) + (("net", d, f"D{i + 1}"),)
            props.append(Proposal("cell", cell, f"{base}_sr{i}", "structure", f"shift chain len {len(chain)} head {head}", derive=dv))
            if lift.ffs[cell]["q"]:
                props.append(Proposal("net", lift.ffs[cell]["q"], f"{base}_sr{i}_q", "structure", f"shift chain len {len(chain)} head {head}", derive=dv))
    # EBR buses
    # Role from the real pin (ebr_pins), not the routing wire J<letter>: DO* out = read data, DI* = write data, AD* = address.
    roles = {}
    for e in sorted(lift.ebr_pins, key=lambda e: (e["block"], e["pin"])):
        m = EBR_PIN_ROLE.match(e["pin"])
        if not m or not e["net"] or RE_CONST.match(e["net"]):
            continue
        role = {"DO": "read_data", "DI": "write_data", "AD": "addr"}[m.group(1)]
        if (e.get("dir") == "out") != (role == "read_data"):
            continue
        rank = (role != "read_data", e["block"], e["pin"])    # a driven net is read data; else lowest block/pin
        if e["net"] not in roles or rank < roles[e["net"]][0]:
            roles[e["net"]] = (rank, e, role, int(m.group(3)))
    for net, (_, e, role, bit) in sorted(roles.items()):
        props.append(Proposal("net", net, f"ebr_{e['block'].lower()}_{role}_{bit}", "structure", f"EBR {e['block']} {e['pin']} ({role})"))
    props += _counters(lift)
    return props


def _counters(lift):
    """CCU2 carry chains whose sum nets feed FFs that feed the chain back: counters."""
    ccu = {}
    for h in lift.hard_ip:
        if h["prim"] == "CCU2D":
            ccu[h["name"]] = h["pins"] if isinstance(h["pins"], dict) else json.loads(h["pins"] or "{}")
    cout_of = {p["COUT"]["net"]: n for n, p in ccu.items() if (p.get("COUT") or {}).get("net")}
    nxt = {}
    for n, p in ccu.items():
        cin = (p.get("CIN") or {}).get("net")
        if cin in cout_of:
            nxt[cout_of[cin]] = n
    heads = sorted(n for n in ccu if n not in set(nxt.values()))
    ebr_by_net = defaultdict(list)
    for e in lift.ebr_pins:
        if e["net"]:
            ebr_by_net[e["net"]].append(e)
    props = []
    for head in heads:
        chain, n = [], head
        while n and n not in chain:
            chain.append(n)
            n = nxt.get(n)
        bits = []     # FF cells in bit order
        for cn in chain:
            for s in ("S0", "S1"):
                net = (ccu[cn].get(s) or {}).get("net")
                bits.append((lift.ffs_by_d.get(net) or [None])[0] if net else None)
        ffs = [b for b in bits if b]
        qs = {lift.ffs[f]["q"] for f in ffs}
        feedback = sum(1 for cn in chain for pin in ("A0", "A1") if (ccu[cn].get(pin) or {}).get("net") in qs)
        if len(ffs) < 3 or not feedback:
            continue
        base = f"ctr_{head.replace('_CCU2', '')}"
        for f in ffs:
            for e in ebr_by_net.get(lift.ffs[f]["q"], []):
                if e["pin"].startswith(("ADA", "ADB", "ADR", "AD")):
                    base = f"ebr_{e['block'].lower()}_addr_ctr"
        for i, f in enumerate(ffs):
            det = f"CCU2 carry-chain counter, {len(ffs)} bits, head {head}"
            props.append(Proposal("cell", f, f"{base}_{i}", "structure", det))
            props.append(Proposal("net", lift.ffs[f]["q"], f"{base}_{i}_q", "structure", det))
    return props


# ── LLM source ──────────────────────────────────────────────────────────────

def llm_groups(lift, claimed):
    """Unnamed FFs grouped by tile: {tile_key: [ff cells]} (positional register groups)."""
    g = defaultdict(list)
    for c in sorted(lift.ffs):
        if c in claimed:
            continue
        t = tile_of(c)
        if t:
            g[f"r{t[0]}c{t[1]}"].append(c)
    return g


def group_prompt(lift, tile, cells):
    def nm(net):
        if net is None:
            return "none"
        if RE_CONST.match(net):
            return net
        n = lift.net_names.get(net)
        return n[0] if n and not n[1].startswith("auto_spatial") else net

    def ex(net):
        z = lift.lut_by_z.get(net)
        e = lift.exprs.get(z) if z else None
        return re.sub(r"\bn\d+\b", lambda m: nm(m.group(0)), e) if e else nm(net)

    rows = []
    for c in cells:
        f = lift.ffs[c]
        cons = [nm(lift.luts[x]["z"]) for x in lift.luts_by_in.get(f["q"], [])[:3]]
        rows.append(f"  {suffix_of(c)}: D={ex(f['d'])} CE={nm(f['ce'])} CLK={nm(f['clk'])} Q feeds {cons}")
    return ("Name a group of flip-flops in a recovered FPGA netlist of a digital oscilloscope (ADC capture, trigger, "
            "AWG/DAC, SPI-configured registers). Use only what the logic below shows; if it shows nothing specific "
            "use a generic functional name (e.g. state_machine, delay_line, accumulator, gate_ctrl).\n"
            f"Tile {tile}:\n" + "\n".join(rows) +
            '\nReply with JSON only: {"name": "<snake_case, max 24 chars>", "role": "<short phrase>"}.')


def ollama_json(model, prompt, timeout_s):
    body = json.dumps({"model": model, "prompt": prompt, "stream": False, "format": "json", "think": "low",
                       "options": {"temperature": 0, "num_predict": 1500}}).encode()
    req = urllib.request.Request(f"{OLLAMA}/api/generate", body, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout_s) as r:
        return json.loads(json.loads(r.read())["response"])


def read_cache(path):
    rows = {}
    if path and Path(path).exists():
        for ln in Path(path).read_text().splitlines():
            if ln.startswith("#") or not ln.strip():
                continue
            k, name, model, role = (ln.split("\t") + ["", "", ""])[:4]
            rows[k] = (name, model, role)
    return rows


def collect_llm(lift, claimed, cache_path, run_llm, model):
    cache = read_cache(cache_path)
    groups = llm_groups(lift, claimed)
    if run_llm:
        todo = [t for t in sorted(groups) if t not in cache]
        log.info("llm: %d groups, %d cached, %d to ask %s", len(groups), len(cache), len(todo), model)
        Path(cache_path).parent.mkdir(parents=True, exist_ok=True)
        with open(cache_path, "a") as fh:
            if not cache:
                fh.write("# tile\tname\tmodel\trole  (name_cones.py --llm cache; anchors = ff cells of the tile)\n")
            for t in todo:
                t0 = time.time()
                try:
                    r = ollama_json(model, group_prompt(lift, t, groups[t]), LLM_TIMEOUT_S)
                    nm = ident(str(r.get("name", "")))[:24].lower()
                    if nm == "unnamed":
                        continue
                    fh.write(f"{t}\t{nm}\t{model}\t{str(r.get('role', ''))[:80].replace(chr(9), ' ')}\n")
                    fh.flush()
                    cache[t] = (nm, model, str(r.get("role", "")))
                    log.info("llm %s -> %s (%.1fs)", t, nm, time.time() - t0)
                except Exception as e:        # network / bad JSON: skip the group, keep going
                    log.warning("llm %s failed after %.1fs: %s", t, time.time() - t0, e)
    props = []
    for t, cells in sorted(groups.items()):
        if t not in cache:
            continue
        nm, mdl, role = cache[t]
        for i, c in enumerate(cells):
            det = f"{mdl}: {role}"
            props.append(Proposal("cell", c, f"{nm}_{suffix_of(c)}", "llm", det))
            if lift.ffs[c]["q"]:
                props.append(Proposal("net", lift.ffs[c]["q"], f"{nm}_{suffix_of(c)}_q", "llm", det))
    return props


# ── resolution ──────────────────────────────────────────────────────────────

def resolve(lift, props):
    """One proposal per target: analyst > board TSV > spi > pads > structure > llm (PRIORITY; board = rank 95).

    Only analyst outranks a board net name (never a pad name).  Outranked names are kept in Proposal.replaced.
    """
    by_key = defaultdict(list)
    for p in props:
        if p.kind == "net" and lift.is_board(p.target) and (p.source != "analyst" or lift.is_pad_bound(p.target)):
            continue
        by_key[(p.kind, p.target)].append(p)
    best, replaced = {}, {}
    for k, ps in by_key.items():
        best[k] = max(ps, key=lambda q: PRIORITY[q.source])
        rep = [f"{q.source} {q.name}" for q in ps if q is not best[k] and q.source != "llm" and q.name != best[k].name]
        if k[0] == "net" and lift.is_board(k[1]):
            rep.append(f"board {lift.net_names[k[1]][0]}")
        replaced[k] = "; ".join(dict.fromkeys(rep))
    used = {n for t, (n, s) in lift.net_names.items() if s in BOARD_SOURCES and not (("net", t) in best and best[("net", t)].source == "analyst")}
    used |= {ident(p["label"]) for p in lift.pads if p.get("label")}
    out = []
    for k in sorted(best, key=lambda k: (-PRIORITY[best[k].source], k)):
        p = best[k]
        name = ident(p.name)
        if p.source == "analyst" and name in used:
            raise SystemExit(f"analyst name {name!r} ({p.detail}) collides with another name; analyst names are never altered")
        if name in used:
            name = f"{name}_{suffix_of(p.target) if p.kind == 'cell' else ident(anchor_tail(lift, p.target))}"
        if name in used:
            continue
        used.add(name)
        out.append(Proposal(p.kind, p.target, name, p.source, p.detail, replaced=replaced[k], derive=p.derive))
    return derive_names(lift, out)


def derive_names(lift, final):
    """Structure stages whose source has a meaning-bearing final name become `<name>_SYNCk` / `<name>_Dk` (source `derived`).
    Candidates per stage in preference order (shift: head FF name, head Q, then the chain's D input)."""
    meaning = ("analyst", "spi", "pads", "derived")
    nm = {("net", t): n for t, (n, s) in lift.net_names.items() if s in BOARD_SOURCES}
    nm.update({(p.kind, p.target): p.name for p in final if p.source in meaning})
    used = {p.name for p in final} | set(nm.values())
    todo = [p for p in final if p.source == "structure" and any(t for _, t, _ in p.derive)]

    def pick(p):
        return next(((nm[(k, t)], tag) for k, t, tag in p.derive if (k, t) in nm), None)

    while True:
        step = [(p, pick(p)) for p in todo]
        step = [(p, c) for p, c in step if c]
        if not step:
            return final
        for p, _ in step:
            todo.remove(p)
        for p, (base, tag) in step:
            name = f"{re.sub(r'_q$', '', base)}_{tag}" + ("_q" if p.kind == "net" else "")
            if name in used:
                import db
                db.die(f"derived name {name!r} ({p.detail}) collides with an existing name")
            used.discard(p.name)
            used.add(name)
            p.detail = f"{p.detail} | was {p.name}"
            p.name, p.source = name, "derived"
            nm[(p.kind, p.target)] = name


def anchor_tail(lift, net):
    c = lift.ff_by_q.get(net) or lift.lut_by_z.get(net)
    return suffix_of(c) if c else net


def net_anchor_for(lift, net, pin_of_net, wire_of_net):
    if net in lift.ff_by_q:
        return f"{lift.ff_by_q[net]}.Q"
    if net in lift.lut_by_z:
        return f"{lift.lut_by_z[net]}.F"
    if net in pin_of_net:
        return f"pin:{pin_of_net[net]}"
    return wire_of_net.get(net)


# ── DB io ───────────────────────────────────────────────────────────────────

def load_lift(conn, bs):
    from sqlalchemy import text
    q = lambda sql, **kw: conn.execute(text(sql), {"b": bs, **kw}).fetchall()   # noqa: E731
    L = Lift()
    for cell, clk, ce, d, qn in q("select cell,clk,ce,d,q from ffs where bitstream=:b"):
        L.ffs[cell] = {"clk": clk, "ce": ce, "d": d, "q": qn}
    for cell, a, b, c, d, z, fn in q("select cell,a,b,c,d,z,fn from luts where bitstream=:b"):
        L.luts[cell] = {"z": z, "fn": fn, "ins": [a, b, c, d]}
    for cell, h in q("select ff_cell,cone_hash from cone_hashes where bitstream=:b"):
        L.cone_hash[cell] = h
    for cell, ex in q("select lut_cell,expr from lut_symbolic where bitstream=:b"):
        L.exprs[cell] = ex
    for pin, label, dr, ni, no in q("select pin,label,direction,net_in,net_out from pad_map where bitstream=:b"):
        L.pads.append({"pin": pin, "label": label, "direction": dr, "net_in": ni, "net_out": no})
    for net, name, src in q("select net,name,source from net_names where bitstream=:b"):
        L.net_names[net] = (name, src or "")
    for cell, name in q("select cell,name from cell_names where bitstream=:b"):
        L.cell_names[cell] = name
    for (al, tgt) in q("select alias,target from name_anchors where bitstream=:b and kind='cell' and alias is not null"):
        L.aliases[old_key(al)] = tgt
    for bank, addr, name, bf, ex in q("select bank,address,name,bit_fields,expect from spi_registers where bitstream=:b order by bank,address"):
        L.spi.append({"bank": bank, "address": addr, "name": name, "bit_fields": bf, "expect": ex})
    for name, prim, pins in q("select name,prim,pins from hard_ip where bitstream=:b order by name"):
        L.hard_ip.append({"name": name, "prim": prim, "pins": pins})
    for s, s1, s2 in q("select src_ff,stage1_ff,stage2_ff from cdc_synchronisers where bitstream=:b order by src_ff"):
        L.cdc.append({"src_ff": s, "stage1_ff": s1, "stage2_ff": s2})
    chains = defaultdict(list)
    for pid, idx, cell in q("select b.pattern_id,b.bit_index,b.ff_cell from shift_reg_bits b join netlist_patterns p "
                            "on p.id=b.pattern_id where p.bitstream=:b order by b.pattern_id,b.bit_index"):
        chains[pid].append(cell)
    L.shifts = [v for _k, v in sorted(chains.items()) if len(v) >= 3]     # len 2 = CDC pairs, handled above
    for block, pin, dr, net in q("select block,pin,dir,net from ebr_pins where bitstream=:b"):
        L.ebr_pins.append({"block": block, "pin": pin, "dir": dr, "net": net})
    for block, role, idx, port, net in q("select block,bus_role,bit_index,port,net from ebr_buses where bitstream=:b order by block,bus_role,bit_index"):
        L.ebr_buses.append({"block": block, "bus_role": role, "bit_index": idx, "port": port, "net": net})
    for r, c, sw, sn, xw, xn in q("select tile_row,tile_col,sink_wire,sink_net,source_wire,source_net from arcs where bitstream=:b"):
        for w, n in ((sw, sn), (xw, xn)):
            if w and n:
                L.wire_nets.setdefault(f"R{r}C{c}_{w}", set()).add(n)
    return L.index()


def wire_anchors(conn, bs, nets):
    """net -> RrCc_WIRE of its lowest-sorting sink arc, for nets without a cell driver / pad."""
    from sqlalchemy import text
    out = {}
    for r, c, w, n in conn.execute(text("select tile_row,tile_col,sink_wire,sink_net from arcs where bitstream=:b "
                                        "and sink_net is not null order by tile_row,tile_col,sink_wire"), {"b": bs}):
        if n in nets and n not in out and w:
            out[n] = f"R{r}C{c}_{w}"
    return out


def revert_previous(conn, bs):
    """Undo a previous run: restore the net_names/cell_names rows its names replaced."""
    from sqlalchemy import text
    for kind, tgt, prev in conn.execute(text("select kind,target,prev from name_anchors where bitstream=:b"), {"b": bs}).fetchall():
        tbl, key = ("net_names", "net") if kind == "net" else ("cell_names", "cell")
        conn.execute(text(f"delete from {tbl} where bitstream=:b and {key}=:t"), {"b": bs, "t": tgt})
        if prev:
            row = json.loads(prev)
            row.update({"bitstream": bs, key: tgt})
            cols = ",".join(row)
            conn.execute(text(f"insert into {tbl} ({cols}) values ({','.join(':' + c for c in row)})"), row)
    conn.execute(text("delete from name_anchors where bitstream=:b"), {"b": bs})


def check_anchor(lift, anchor, net, pins):
    """Anchor must resolve back to its net through net_anchor (the loader's resolver); wire anchors are checked by arcs."""
    import net_anchor
    a = net_anchor.parse_anchor(anchor)
    if a[0] == "wire":
        return True
    got = net_anchor.resolve_anchor(a, {c: f["q"] for c, f in lift.ffs.items()}, {c: x["z"] for c, x in lift.luts.items()},
                                    {pin: n for n, pin in pins.items()}, lambda *_: None)
    return got == net


def apply_names(conn, bs, lift, final, pins, wires):
    from sqlalchemy import text
    rows = []
    for p in final:
        if p.replaced:
            p.detail = f"{p.detail} | replaced {p.replaced}" if p.detail else f"replaced {p.replaced}"
        tbl, key = ("net_names", "net") if p.kind == "net" else ("cell_names", "cell")
        prev = conn.execute(text(f"select * from {tbl} where bitstream=:b and {key}=:t"), {"b": bs, "t": p.target}).mappings().first()
        prev_d = {k: v for k, v in dict(prev).items() if k not in ("id", "bitstream", key, "updated_at")} if prev else None
        conn.execute(text(f"delete from {tbl} where bitstream=:b and {key}=:t"), {"b": bs, "t": p.target})
        if p.kind == "net":
            conn.execute(text("insert into net_names(bitstream,net,name,description,confidence,source) values(:b,:t,:n,:d,:c,:s)"),
                         {"b": bs, "t": p.target, "n": p.name, "d": p.detail, "c": CONF[p.source], "s": f"name_cones:{p.source}"})
            anchor = net_anchor_for(lift, p.target, pins, wires)
            if anchor and not check_anchor(lift, anchor, p.target, pins):
                raise SystemExit(f"anchor {anchor} does not resolve back to net {p.target}")
            alias = (prev_d or {}).get("name")
        else:
            conn.execute(text("insert into cell_names(bitstream,cell,name,description,confidence) values(:b,:t,:n,:d,:c)"),
                         {"b": bs, "t": p.target, "n": p.name, "d": p.detail, "c": CONF[p.source]})
            anchor = p.target
            alias = (prev_d or {}).get("name")
        if anchor is None:
            log.warning("no stable anchor for %s %s (%s): name applied, not exported", p.kind, p.target, p.name)
            anchor = f"unanchored:{p.target}"
        conn.execute(text("insert into name_anchors(bitstream,kind,anchor,target,name,source,confidence,detail,alias,prev) "
                          "values(:b,:k,:a,:t,:n,:s,:c,:d,:al,:pv)"),
                     {"b": bs, "k": p.kind, "a": anchor, "t": p.target, "n": p.name, "s": p.source, "c": CONF[p.source],
                      "d": p.detail, "al": alias, "pv": json.dumps(prev_d) if prev_d else None})
        p.alias = alias or ""
        rows.append((anchor, p))
    return rows


def write_tsvs(out_dir, label, rows):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = sorted(rows, key=lambda r: (r[1].kind, r[0]))
    with open(out_dir / "names.anchored.tsv", "w") as fh:
        fh.write(f"# {label}: names keyed by stable anchors (name_cones.py).  net anchors: cell.Q | cell.F | pin:N | RrCc_WIRE; "
                 "cell anchors: cell id.\n# anchor\tkind\tname\tsource\tconfidence\tdetail\talias\n")
        for a, p in rows:
            fh.write(f"{a}\t{p.kind}\t{p.name}\t{p.source}\t{CONF[p.source]}\t{p.detail}\t{p.alias}\n")
    with open(out_dir / "nets.anchored.tsv", "w") as fh:
        fh.write(f"# {label}: nets.tsv-format rows (net, name, type, confidence, freq_mhz, hpbx, ff_count, notes), anchored; loader-compatible.\n")
        for a, p in rows:
            if p.kind == "net" and not a.startswith("unanchored:"):
                fh.write(f"{a}\t{p.name}\tdata\t{CONF[p.source]}\t\t\t\t{p.source}: {p.detail}\n")


def annotations_path(board, override):
    if override:
        return Path(override)
    if not board:
        return None
    import tomllib
    bd = Path(board)
    rel = tomllib.loads((bd / "board.toml").read_text()).get("files", {}).get("annotations")
    return (bd / rel).resolve() if rel else None


def write_resolution(out_dir, label, ann, report):
    """Per-lift resolution report: resolved / ambiguous / orphan per annotation (annotations.resolution.json)."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    cnt = defaultdict(int)
    for r in report:
        cnt[r["status"]] += 1
    summ = {s: cnt.get(s, 0) for s in ("resolved", "ambiguous", "orphan")}
    summ["version_local_anchors"] = sum(1 for r in report if r["version_local"])
    (out_dir / "annotations.resolution.json").write_text(json.dumps(
        {"label": label, "file": str(ann), "summary": summ, "annotations": report}, indent=1))
    log.info("analyst annotations %s: %s", ann, summ)


def named_counts(conn, bs):
    from sqlalchemy import text
    g = lambda s: conn.execute(text(s), {"b": bs}).scalar()   # noqa: E731
    return {"nets": g("select count(*) from net_names where bitstream=:b"),
            "nets_total": g("select count(*) from nets where bitstream=:b"),
            "nets_name_cones": g("select count(*) from net_names where bitstream=:b and source like 'name_cones:%'"),
            "cells": g("select count(*) from cell_names where bitstream=:b"),
            "ff_q_non_auto": g("select count(*) from ffs f join net_names n on n.bitstream=f.bitstream and n.net=f.q "
                               "where f.bitstream=:b and n.source not like 'auto%'")}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--bitstream", default="V07")
    ap.add_argument("--out-dir")
    ap.add_argument("--llm", action="store_true", help="ask Ollama for groups missing from the cache")
    ap.add_argument("--no-llm-cache", action="store_true", help="ignore cached LLM names")
    ap.add_argument("--llm-model", default="gpt-oss:20b")
    ap.add_argument("--llm-cache")
    ap.add_argument("--board", help="board dir; its board.toml [files] annotations = analyst annotation TSV (optional)")
    ap.add_argument("--annotations", help="analyst annotation TSV (overrides the board.toml key)")
    a = ap.parse_args()
    (REPO / "tmp/logs").mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                        handlers=[logging.FileHandler(REPO / "tmp/logs/name_cones.log"), logging.StreamHandler(sys.stdout)])
    import dbtools
    dbtools.use_board_db(a.bitstream)
    import db
    import schema
    from sqlalchemy import text
    schema.init()
    cache = a.llm_cache or str(Path(db._main_checkout()) / "databases/names" / f"{a.bitstream}.llm.tsv")
    with db.engine().begin() as conn:
        r = conn.execute(text("select id from bitstreams where label=:l"), {"l": a.bitstream}).fetchone()
        if not r:
            db.die(f"bitstream {a.bitstream!r} not found")
        bs = r[0]
        # keep aliases from the previous run, then undo it
        old_alias = conn.execute(text("select alias,target from name_anchors where bitstream=:b and kind='cell' and alias is not null"), {"b": bs}).fetchall()
        revert_previous(conn, bs)
        before = named_counts(conn, bs)
        lift = load_lift(conn, bs)
        for al, tgt in old_alias:
            lift.aliases[old_key(al)] = tgt
        props = collect_spi(lift) + collect_pads(lift) + collect_structure(lift)
        ann = annotations_path(a.board, a.annotations)
        report = []
        if ann:
            import analyst_anchors as AA
            aprops, report = collect_analyst(lift, AA.read_annotations(ann))
            props += aprops
            write_resolution(a.out_dir or REPO / "tmp" / "stage" / a.bitstream, a.bitstream, ann, report)
            bad = analyst_failures(report)
            if bad:
                raise SystemExit(f"{len(bad)}/{len(report)} analyst annotations do not resolve in {a.bitstream} ({ann}):\n" +
                                 "\n".join(f"  {r['anchor']} -> {r['name']}: {r['status']}: {r['note']}" for r in bad))
        claimed = {p.target for p in props if p.kind == "cell"}
        props += [] if a.no_llm_cache else collect_llm(lift, claimed, cache, a.llm, a.llm_model)
        final = resolve(lift, props)
        pins = {}
        for p in lift.pads:
            n = p["net_in"] or p["net_out"]
            if n:
                pins[n] = p["pin"]
        need = {p.target for p in final if p.kind == "net" and p.target not in lift.ff_by_q and p.target not in lift.lut_by_z and p.target not in pins}
        wires = wire_anchors(conn, bs, need) if need else {}
        rows = apply_names(conn, bs, lift, final, pins, wires)
        after = named_counts(conn, bs)
        # a persistent alias map survives in name_anchors.alias (cell rows)
    by_src = defaultdict(int)
    for _a, p in rows:
        by_src[(p.kind, p.source)] += 1
    log.info("proposals %d -> applied %d; by kind/source %s", len(props), len(final), dict(by_src))
    log.info("before %s", before)
    log.info("after  %s", after)
    if a.out_dir:
        write_tsvs(a.out_dir, a.bitstream, rows)
        log.info("wrote %s/{names,nets}.anchored.tsv", a.out_dir)
    print(json.dumps({"before": before, "after": after, "by_source": {f"{k}:{s}": v for (k, s), v in by_src.items()}}))


if __name__ == "__main__":
    main()
