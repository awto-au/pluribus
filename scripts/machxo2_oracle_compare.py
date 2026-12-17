#!/usr/bin/env python3
"""Compare pluribus' MachXO2 decode + lift against the Diamond oracle (#105).

Per target with an oracle.json (scripts/machxo2_diamond_oracle.py): native-decode
impl1/fuzz_impl1.bit, lift with lifters/machxo2_lift.py, compare:
  * sites: LUT INIT, slice enums (bits.db-default aware), lifted FF fields/nets
  * pips:  every Diamond route arc vs decoded config arcs / routing-graph arcs
  * nets:  every Diamond net vs the lift's DSU classes (split / merge)
  * gkey:  each config-arc endpoint a gkey() workaround rewrote, vs Diamond
Verdicts: MATCH / MISMATCH / UNDECIDABLE (twin-proven fused cell pair, #216) / LIFT_MISSING / ORACLE_ONLY (+ LIFT_ONLY for
config arcs no Diamond net uses).  Definitions: docs/lattice/machxo2/machxo2-diamond-oracle.md.

Writes <out>/<target>/compare.json and <out>/_compare_summary.json.
Usage: python3.15t scripts/machxo2_oracle_compare.py [--workers N] [--only T ...]
Log:   tmp/logs/machxo2_oracle_compare.log
"""
import argparse
import json
import os
import queue
import re
import sys
import threading
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone

SCRIPTS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, os.path.dirname(SCRIPTS))
import heavy_guard  # noqa: E402
import gate_cache  # noqa: E402
import toolchain  # noqa: E402
import diamond_oracle_parse as P  # noqa: E402
from db_overrides import mux_corrections  # noqa: E402
import db_overrides  # noqa: E402
import machxo2_oracle_fields as XF  # noqa: E402
import machxo2_eclk_shapes as ES  # noqa: E402
from machxo2_diamond_oracle import REPO, _Log  # noqa: E402
from native_trellis.globalise import chip_prefix  # noqa: E402
import heavy_guard  # noqa: E402

os.environ.setdefault("TRELLIS_DBROOT", toolchain.trellis_dbroot())
from lifters import machxo2_lift as ML  # noqa: E402
import native_config  # noqa: E402

LOG_PATH = os.path.join(REPO, "tmp", "logs", "machxo2_oracle_compare.log")
DEVICE = "LCMXO2-1200"
# Diamond site/wire column -> prjtrellis routing-graph column (devices.json
# col_bias; verified per target: every Diamond slice site must hold a decoded slice).
COL_BIAS = 1
_DEV_PFX = re.compile(r"^(?:256|640|1200|1300|2000|2100|4000|4300D?|6900|7000|9400D?)_")
_log_lock = threading.Lock()


def log(msg):
    now = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    with _log_lock:
        print(f"{now}  {msg}", flush=True)
        with open(LOG_PATH, "a") as fh:
            fh.write(f"{now}  {msg}\n")


# ----------------------------------------------------------- bits.db enums ---
def load_plc_enums(dbroot):
    """PLC .config_enum -> {name: (default, {option: frozenset(bits)})}."""
    path = os.path.join(dbroot, "MachXO2", "tiledata", "PLC", "bits.db")
    out, cur = {}, None
    with open(path) as fh:
        for ln in fh:
            t = ln.split()
            if not t:
                cur = None
                continue
            if t[0] == ".config_enum":
                cur = t[1]
                out[cur] = (t[2], {})
            elif t[0].startswith("."):
                cur = None
            elif cur:
                out[cur][1][t[0]] = frozenset(b for b in t[1:] if b != "-")
    return out


_MUX_CACHE = {}
_MUX_LOCK = threading.Lock()


def load_mux_bits(dbroot, ttype):
    """tiletype bits.db -> ({sink: [(source, bits)]}, [(sink, source)])."""
    with _MUX_LOCK:
        if ttype in _MUX_CACHE:
            return _MUX_CACHE[ttype]
    muxes, fixed, cur = {}, [], None
    with open(os.path.join(dbroot, "MachXO2", "tiledata", ttype, "bits.db")) as fh:
        for ln in fh:
            t = ln.split()
            if not t or t[0].startswith("#"):
                cur = None
            elif t[0] == ".mux":
                cur = t[1]
                muxes.setdefault(cur, [])
            elif t[0] == ".fixed_conn":
                fixed.append((t[1], t[2]))
                cur = None
            elif t[0].startswith("."):
                cur = None
            elif cur is not None:
                muxes[cur].append((t[0], tuple(b for b in t[1:] if b != "-")))
    for sink, srcs in mux_corrections("MachXO2", ttype).items():
        d = {a: b for a, b in muxes.get(sink, [])}
        for src, bits in srcs.items():
            if bits is None:
                d.pop(src, None)
            else:
                d[src] = tuple(bits.split())
        muxes[sink] = list(d.items())
    fixed.extend(p_ for p_ in db_overrides.fixed_corrections("MachXO2", ttype) if p_ not in fixed)
    for sink, src in db_overrides.fixed_from_muxes(muxes):    # pad JDI wiring is fixed (#105)
        del muxes[sink]
        fixed.append((sink, src))
    with _MUX_LOCK:
        _MUX_CACHE[ttype] = (muxes, fixed)
    return muxes, fixed


# -------------------------------------------------------- LUT expressions ---
_TOK = re.compile(r"\s*([ABCD01]|[~*+@^()])")


def lut_eval(expr):
    """Diamond LUT equation ('(B@(A@~D))') -> 16-bit truth table int, bit A+2B+4C+8D.

    Precedence (low->high): + (or), @/^ (xor), * (and), ~ (not)."""
    toks = _TOK.findall(expr)
    if "".join(toks) != expr.replace(" ", ""):
        raise ValueError(f"unparsed LUT equation {expr!r}")
    pos = [0]

    def peek():
        return toks[pos[0]] if pos[0] < len(toks) else None

    def take():
        pos[0] += 1
        return toks[pos[0] - 1]

    def atom():
        t = take()
        if t == "~":
            return 0xFFFF ^ atom()
        if t == "(":
            v = orx()
            if take() != ")":
                raise ValueError(expr)
            return v
        if t in "01":
            return 0xFFFF if t == "1" else 0
        v = 0
        idx = "ABCD".index(t)
        for i in range(16):
            if (i >> idx) & 1:
                v |= 1 << i
        return v

    def andx():
        v = atom()
        while peek() == "*":
            take()
            v &= atom()
        return v

    def xorx():
        v = andx()
        while peek() in ("@", "^"):
            take()
            v ^= andx()
        return v

    def orx():
        v = xorx()
        while peek() == "+":
            take()
            v |= xorx()
        return v

    v = orx()
    if pos[0] != len(toks):
        raise ValueError(f"trailing tokens in {expr!r}")
    return v


LUT_INIT_DEFAULT = 0xFFFF   # PLC bits.db `.config SLICEA.K0.INIT 1111111111111111`


def init_int(s):
    """Decoded 'word: SLICEx.Kk.INIT' bit string (MSB first) -> int."""
    return int(s, 2)


# -------------------------------------------------------------- per worker ---
_GARCS_LOCK = threading.Lock()
_GARCS = {}


def shared_garcs(nat):
    """(src, sink) -> "pip" | "pip_nobits" (mux default, never in a .config) | "fixed";
    rebuilt from bits.db like rgraph._build().  Read-only and identical for every
    worker, so built once per process."""
    with _GARCS_LOCK:
        if "g" in _GARCS:
            return _GARCS["g"]
        dbroot = os.environ["TRELLIS_DBROOT"]
        garcs = {}
        for tname, (row, col) in nat.geom.tile_rc.items():
            muxes, fixed = load_mux_bits(dbroot, nat.geom.tile_type[tname])
            for sink, srcs in muxes.items():
                gk = nat.gl.globalise_net(row, col, sink)
                if gk is None:
                    continue
                for src, bits in srcs:
                    gs = nat.gl.globalise_net(row, col, src)
                    if gs is not None:
                        k = (tuple(gs), tuple(gk))
                        kind = "pip" if bits else "pip_nobits"
                        if garcs.get(k) != "pip":
                            garcs[k] = kind
            for sink, src in fixed:
                gk = nat.gl.globalise_net(row, col, sink)
                gs = nat.gl.globalise_net(row, col, src)
                if gk is not None and gs is not None:
                    garcs.setdefault((tuple(gs), tuple(gk)), "fixed")
        _GARCS["g"] = garcs
        return garcs


class Ctx:
    def __init__(self):
        self.L = ML.MachXO2Lift(DEVICE)
        self.rg = self.L.rg
        self.max_row = self.L.chip.get_max_row()
        self.max_col = self.L.chip.get_max_col()
        self.garcs = shared_garcs(self.L.chip._native)
        self.enums = load_plc_enums(os.environ["TRELLIS_DBROOT"])

    def glob(self, row, col, name):
        g = self.rg.globalise_net(row, col, name)
        return (g.loc.x, g.loc.y, g.id) if g.loc.x >= 0 and g.loc.y >= 0 else None

    def gkey_branch(self, row, col, name):
        """Which gkey() path a tile-local name takes (mirrors its conditions)."""
        L = self.L
        mp = _DEV_PFX.match(name)
        if mp and mp.group(0) != chip_prefix(DEVICE):
            return "plain"      # another device's variant of a shared-bit arc: not an arc of this die
        g = self.rg.globalise_net(row, col, name)
        if g.loc.x >= 0 and g.loc.y >= 0:
            if g.loc.y in (0, self.max_row):
                mv = L._VSPAN.match(self.rg.to_str(g.id))
                if mv and int(mv.group(1)) >= 2:
                    flip = "S" if mv.group(2) == "N" else "N"
                    crow = 1 if g.loc.y == 0 else self.max_row - 1
                    if L.wname_id(g.loc.x, crow, f"V{mv.group(1)}{flip}{mv.group(3)}") \
                            is not None:
                        return "vspan_edge_flip"
            return "plain"
        m = (L._SEG_EAST.match(name) or L._SEG_WEST.match(name)
             or L._SEG_NORTH.match(name) or L._SEG_SOUTH.match(name))
        if not m:
            if re.match(r"^(G|BRANCH|D)_", name):
                return "global_drop"       # chip-global clock net: no fabric key
            return "unresolved_drop"
        hops, d = int(m.group(1)), name[0]
        if (d == "E" and col + hops > self.max_col) or (d == "W" and col - hops < 0):
            mh = re.match(r"^[EW]\d+_H(\d+)([EW])(\d+)$", name)
            if mh:                      # span folds at the edge: mirror column, opposite direction
                p = col + hops if d == "E" else col - hops
                return f"h_fold_{mh.group(1)}_{'R' if p > self.max_col else 'L'}"
            return "walkback_hstub" if d == "E" else "left_stub_drop"
        mvs = re.match(r"^[NS]\d+_V(\d+)([NS])(\d+)$", name)
        if mvs and ((d == "N" and row - hops < 0)
                    or (d == "S" and row + hops > self.max_row)):
            over = (hops - row) if d == "N" else (row + hops - self.max_row)
            if over == 1:
                return "vspan_offdie_flip"
            return f"vspan_offdie_over{over}_walkback"
        return "walkback"


# PIO-internal wires: the lifter's pad node is JQ/JA, so these never enter its DSU.
_GL = re.compile(r"^(HPBX|VPRX|HPSX|VPTX)\d+$")
_PAD_INTERNAL = re.compile(r"^(JPADD[IOT][A-D](_PIO)?|PADD[IOT][A-D]_PIO|JDI[A-D]|JPADDI\d)$")
# IOLOGIC/PIO bel pin wires: Diamond places them in the pad column/row (R9C0_DIB_IOLOGIC)
_PAD_BEL = re.compile(r"^[A-Z0-9]*_[A-Z]*(IOLOGIC|PIO)$")
# bit-less pad clock-mux wire: Diamond names it in the pad column/row (R6C0_JINCK0), prjtrellis in the edge tile
_PAD_CLKMUX = re.compile(r"^JINCK\d$")
# bit-less pad -> clock hops: scored MATCH when the lift joins both ends into one DSU class
_PAD_CLK_HOP = (re.compile(r"^JDI[A-D]$"), re.compile(r"^(JPADDI\d|JREFCLK\d)$")), \
    (re.compile(r"^JPADDI\d$"), re.compile(r"^JINCK\d$")), (re.compile(r"^JINCK\d$"), re.compile(r"^JPCLKT\d\d$"))
_PCNTR_HOP = {("JCIBCLK", "PCNTRCLK"), ("PCNTRCLK", "CLK_PCNTR")}
_tls = threading.local()
_GEAR_PRIMS = {"ODDRX2E", "ODDRX4B", "ODDRX71A", "IDDRX2E", "IDDRX4B", "IDDRX71A"}


_GFAM = {k: re.compile(v) for k, v in {
    "JLPLLCLK": r"^JLPLLCLK\d$", "JTCDIVX": r"^JTCDIVX\d$", "JBCDIVX": r"^JBCDIVX\d$",
    "JTCDIV1": r"^JTCDIV1\d$", "JBCDIV1": r"^JBCDIV1\d$",
    "JPCLKT": r"^JPCLKT\d\d$", "JECSOUT": r"^JECSOUT\d_ECLKBRIDGECS$",
    "EBRG": r"^EBRG\dCLK\d$", "ECLKCIB": r"^J?ECLKCIB[TB]\d$", "TECLK": r"^TECLK\d$", "BECLK": r"^BECLK\d$", "ECLKBRIDGE": r"^CLK\d_\d_ECLKBRIDGECS$",
    "VPRX": r"^VPRX\d\d00$|^VPRXCLKI\d$", "HPSX": r"^HPSX\d\d00$",
    "VPTX": r"^VPTX\d\d00$", "HPBX": r"^HPBX\d\d00$", "DCC": r"^CLK[IO]\d[TB]?_DCC$"}.items()}


CACHE = {"fp": None, "dec_fp": None, "set": None}   # set by main(--cache): fingerprints (full / decode only), set name
PHASES = Counter()      # phase -> summed thread seconds across targets (log only)
_PH_LOCK = threading.Lock()


class _Phases:
    def __init__(self):
        self.t, self.acc = time.monotonic(), Counter()

    def mark(self, name):
        now = time.monotonic()
        self.acc[name] += now - self.t
        self.t = now

    def flush(self):
        with _PH_LOCK:
            PHASES.update(self.acc)


def ctx():
    if not hasattr(_tls, "c"):
        _tls.c = Ctx()
    return _tls.c


_SPAN = re.compile(r"^([VH])(\d\d)([NSEW])(\d\d)(\d\d)$")
_OPP = {"N": "S", "S": "N", "E": "W", "W": "E"}


def span_alias(C, r, c, nm):
    """Diamond span wire named by a non-canonical segment (V02N0400 at R1, where
    prjtrellis only has V02N0401) -> (hop-prefixed local alias, label) or None.
    Segment s -> t is a hop of t-s tiles in the wire's own direction."""
    m = _SPAN.match(nm)
    if not m:
        return None
    vh, span, d, idx, s = m.group(1), m.group(2), m.group(3), m.group(4), int(m.group(5))
    for t in range(0, int(span) + 1):
        k = t - s
        if k == 0:
            continue
        cand = f"{vh}{span}{d}{idx}{t:02d}"
        alias = f"{d if k > 0 else _OPP[d]}{abs(k)}_{cand}"
        g = C.glob(r, c, alias)
        if g and C.L.wname_id(g[0], g[1], g[2]) is not None:
            return alias, f"segment_alias_{vh}{span}{d}_{s:02d}->{t:02d}"
    return None


def span_gkey_alias(C, r, c, nm):
    """Like span_alias for a segment whose tap lies off the die (H06E0206 at the left edge):
    the lift key of the hop-prefixed tap name, or None."""
    m = _SPAN.match(nm)
    if not m:
        return None
    vh, span, d, idx, s = m.group(1), m.group(2), m.group(3), m.group(4), int(m.group(5))
    t = int(span) // 2          # the tap segment prjtrellis names in a tile (H06E0003, H02E0001)
    k = t - s
    if k == 0:
        return None
    alias = f"{d if k > 0 else _OPP[d]}{abs(k)}_{vh}{span}{d}{idx}{t:02d}"
    key = C.L.gkey(r, c, alias)
    return (key, alias) if key is not None else None


def dwire(w):
    """Diamond absolute wire -> (graph row, graph col, name)."""
    r, c, nm = P.split_wire(w)
    return r, c - COL_BIAS, nm


_IODB = {}


def pad_sites(package):
    """package pin -> (row, col, pio letter) from the vendored iodb."""
    if package not in _IODB:
        with open(os.path.join(os.environ["TRELLIS_DBROOT"], "MachXO2", DEVICE, "iodb.json")) as fh:
            _IODB.update({p: {k: (v["row"], v["col"], v["pio"]) for k, v in m.items()}
                          for p, m in json.load(fh)["packages"].items()})
    return _IODB[package]


def _io_cells(O, pc, design, resolve, dbroot, pads):
    """{(row, col, letter): [lifted IOLOGIC primitive records]} for a design with IOLOGIC comps."""
    from lifters import machxo2_ioddr
    io_cells = {}
    if any(c_["type"].endswith("IOLOGIC") for c_ in O["comps"]):
        pin_of = {v: k for k, v in pads.items()}

        def _pad_net(rr, cc, lt, d):
            # an input pad feeding only an IOLOGIC has no JQ arc: load.py gives it the boundary net pad_<pin>
            n = ML.pad_net(design, ctx().L, rr, cc, lt, d)
            return n if n is not None or d != "in" or (rr, cc, lt) not in pin_of else f"pad_{pin_of[(rr, cc, lt)]}"
        for cl in machxo2_ioddr.cells(
                pc, resolve, lambda rr, cc, lt: pin_of.get((rr, cc, lt)), _pad_net, dbroot):
            m = re.match(r"^R(\d+)C(\d+)_IOLOGIC([A-D])(?:_IN|_DELAY)?$", cl["name"])
            io_cells.setdefault((int(m.group(1)), int(m.group(2)), m.group(3)), []).append(cl)
    return io_cells


def extra_site_fields(C, O, pc, design, dnet_to_lift, res, twin_proven=False, bit=None):
    """EBR / PLL / IOLOGIC / PIO / EFB / hard-IP field categories (machxo2_oracle_fields.py)."""
    L, dbroot = C.L, os.environ["TRELLIS_DBROOT"]
    padkey = None
    if bit and os.path.exists(bit):      # raw-CRAM key of a pad (pio-identity claims); the .bit is parsed on first use
        import machxo2_pad_bits
        padkey = machxo2_pad_bits.PadBits(bit, dbroot, L.tile_rc).key

    def resolve(rr, cc, w):
        k = L.gkey(rr, cc, w)
        return design.net_name.get(design.dsu.find(k)) if k is not None and k in design.dsu.p else None

    from lifters import machxo2_ebr, machxo2_pll

    pin_of_pad = {v: k for k, v in pad_sites(O["package"]).items()}

    def pad_net(pr, pcol, letter):
        k = L.pad_fabric_node(pr, pcol, letter, "in")
        n = design.net_name.get(design.dsu.find(k)) if k is not None and k in design.dsu.p else None
        return n or (f"pad_{pin_of_pad[(pr, pcol, letter)]}" if (pr, pcol, letter) in pin_of_pad else None)
    pads = pad_sites(O["package"])
    pio_of = {}          # (diamond tile, letter) -> (row, col, letter)
    for comp in O["comps"]:
        if comp["type"] == "PIO" and comp["site"] in pads:
            pio_of[(comp["tile"], pads[comp["site"]][2])] = pads[comp["site"]]
    types = {c_["type"] for c_ in O["comps"]}
    blocks = machxo2_ebr.blocks(pc, L, resolve, dbroot) if "EBR" in types else []
    plls = []
    if "PLL" in types:
        for cl in machxo2_pll.cells(pc, L, design, resolve, dbroot):
            rr, cc = (int(x) for x in re.match(r"^R(\d+)C(\d+)$", cl["name"]).groups())
            tt = pc.tile_type[(rr, cc)]
            plls.append({**cl, "side": "L" if tt.endswith("L0") or "_L" in tt else "R"})
    io_cells = _io_cells(O, pc, design, resolve, dbroot, pads)
    d2l = dict(dnet_to_lift)     # the boundary net pad_<pin> is the lift's name for a PADDI net it has no node for
    for comp in O["comps"]:
        if comp["type"] == "PIO" and comp["pins"].get("PADDI") and d2l.get(comp["pins"]["PADDI"]) is None:
            d2l[comp["pins"]["PADDI"]] = f"pad_{comp['site']}"
    for comp in O["comps"]:
        t = comp["type"]
        if t == "SLICE":
            continue
        try:
            if t == "EBR":
                fl = XF.ebr_fields(comp, blocks, dnet_to_lift)
            elif t == "PLL":
                fl = XF.pll_fields(comp, plls, dnet_to_lift)
            elif t == "PIO":
                if comp["site"] not in pads:
                    continue
                prc = pads[comp["site"]]
                fl = XF.pio_fields(comp, dbroot, pc, prc, lambda en: ML._correct_pio_iostandard(
                    en, ML.bank_vccio_exact(pc.enums, pc.tile_type, prc[0], prc[1])),
                    lambda pc_, r_, c_: ML.bank_vccio_exact(pc_.enums, pc_.tile_type, r_, c_), padkey)
                fl += XF.pio_pins(comp, prc, L, design, d2l, io_cells, pc)
            elif t.endswith("IOLOGIC"):
                rc = pio_of.get((comp["tile"], comp["site"][-1]))
                if rc is None:
                    fl = [XF.rec("IOL.tile", "ORACLE_ONLY", comp["site"], "no twin PIO", "decode")]
                else:
                    fl = XF.iol_fields(comp, dbroot, pc, rc, io_cells, d2l)
            elif t == "EFB":
                fl = XF.efb_fields(comp, pc)
            else:
                fl = XF.hip_fields(comp, pc, dbroot, resolve, d2l if t in ("DQSDLL", "DLLDEL") else dnet_to_lift, pad_net,
                                  twin_proven)
        except Exception as e:  # noqa: BLE001 -- one bad comp must not hide the rest; recorded as a verdict
            fl = [XF.rec(f"{t}.extract_error", "ORACLE_ONLY", comp["site"], f"{type(e).__name__}: {e}", "lift")]
        res["sites"].append({"comp": comp["name"], "site": comp["site"], "type": t, "fields": fl})


# ------------------------------------------------------------- comparison ---
def cell_pin_index(C, O, pc, design):
    """Hard-IP cell pins the lift records wire through `.fixed_conn` (EBR, PLL): {(row, col, wire): lift net},
    plus the PLL records {(row, col): rec} and PLLREFCS records {(row, col): rec}."""
    L, dbroot = C.L, os.environ["TRELLIS_DBROOT"]

    def resolve(rr, cc, w):
        k = L.gkey(rr, cc, w)
        return design.net_name.get(design.dsu.find(k)) if k is not None and k in design.dsu.p else None

    from lifters import machxo2_ebr, machxo2_pll, machxo2_clkprim
    idx, plls, refcs = {}, {}, {}
    types = {c_["type"] for c_ in O["comps"]}
    if "EBR" in types:
        for b in machxo2_ebr.blocks(pc, L, resolve, dbroot):
            if not b.get("prim"):
                continue
            r, c1 = (int(x) for x in re.match(r"^R(\d+)C(\d+)$", b["block"]).groups())
            for pin, v in b["pins"].items():
                idx[(r, c1 - 1, f"J{pin}_EBR")] = v["net"]
    if "PLL" in types:
        for cl in machxo2_pll.cells(pc, L, design, resolve, dbroot):
            r, c = (int(x) for x in re.match(r"^R(\d+)C(\d+)$", cl["name"]).groups())
            ins, outs = machxo2_pll.pin_table(dbroot, "MachXO2", pc.tile_type[(r, c)])
            for tab in (ins, outs):     # Diamond places the pin wires in the CIB tile the conn names
                for pin, (dr, dc, _w) in tab.items():
                    plls[(r + dr, c + dc)] = cl
                    v = cl["pins"].get(pin)
                    if v is not None and pin not in ("CLKI", "CLKFB", "CLKOP", "CLKOS", "CLKOS2", "CLKOS3"):
                        idx[(r + dr, c + dc, f"J{pin}_PLL")] = v["net"]
        for rec in machxo2_clkprim.cells(pc, resolve, dbroot, plls=list(plls.values())):
            if rec["prim"] == "CLKFBBUFA":      # fixed pips JCLKOP_PLL > JA<n>_CLKFBBUF, Z<n> > CLKFBBUF<n>
                n_, (lr, lc) = rec["name"][-1], rec["loc"]
                idx[(lr, lc, f"JA{n_}_CLKFBBUF")] = rec["pins"]["A"]["net"]
                idx[(lr, lc, f"Z{n_}_CLKFBBUF")] = rec["pins"]["Z"]["net"]
            m = re.match(r"^R(\d+)C(\d+)_PLLREFCS$", rec["name"])
            if m:
                for (pr, pc_), cl in plls.items():
                    if cl["name"] == f"R{m.group(1)}C{m.group(2)}":
                        refcs[(pr, pc_)] = rec
    # config-block prims + EFB: pin wires sit in the CIB_CFG0 tile (J<pin>_<PRIM>; PCNTR/SED also bare <pin>_<PRIM>)
    from lifters import machxo2_cfgprims
    cfg0 = machxo2_cfgprims.tile_loc(pc, "CIB_CFG0")       # decode omits CIB_CFG0 when it has no set bit
    if cfg0 and {"OSC", "PCNTR", "SED", "JTAG"} & types:
        from lifters import machxo2_cfgprims
        for rec in machxo2_cfgprims.cells(pc, dbroot, resolve=resolve):
            suf = machxo2_cfgprims._PINS[rec["prim"]][1]
            for pin, v in rec["pins"].items():
                for w in (f"J{pin}_{suf}", f"{pin}_{suf}"):
                    idx[(*cfg0, w)] = v["net"]
    if cfg0 and "EFB" in types:
        # port nodes are unioned with the fabric wire by the lift; the fixed pip is physical, whether or not
        # the peripheral is enabled
        for port in getattr(design, "efb_resolved", {}):
            root = design.dsu.find(port)
            idx[(*cfg0, f"{port}_EFB")] = design.net_name.get(root)
    # gearing IOLOGIC pins: Diamond's pin wires (JTXD<i><slot>_TIOLOGIC, JRXD<i><slot> / JRXDA<i>_BIOLOGIC, ECLK<slot>_<T|B>IOLOGIC)
    # sit in the pad row/col, one tile off the PIC tile the lift keys the cell on
    if any(t.endswith("IOLOGIC") for t in types):
        pads = pad_sites(O["package"])
        for (r, c, lt), cl_list in _io_cells(O, pc, design, resolve, os.environ["TRELLIS_DBROOT"], pads).items():
            for cl in cl_list:
                if cl["prim"] not in _GEAR_PRIMS:
                    continue
                side = ("T" if pc.tile_type[(r, c)].startswith("PIC_T") else "B") + ("S" if lt == "C" else "")   # slot C: BSIOLOGIC/TSIOLOGIC
                for pin, v in cl["pins"].items():
                    m = re.match(r"^([DQ])(\d)$", pin)
                    if pin == "ECLK":
                        names = [f"ECLK{lt}_{side}IOLOGIC"]
                    elif m and m.group(1) == "D":
                        names = [f"JTXD{m.group(2)}{lt}_{side}IOLOGIC"]
                    elif m:
                        names = [f"JRXD{m.group(2)}{lt}_{side}IOLOGIC", f"JRXDA{m.group(2)}_{side}IOLOGIC"]
                    else:
                        continue
                    for nm in names:
                        for dc in (0, 1, -1):
                            idx.setdefault((r, c + dc, nm), v["net"])
    if {"DQSDLL", "DLLDEL"} & types:     # DQSDEL fixed pair, CLK / control pins, DLLDEL clock pad (#212)
        from lifters import machxo2_dll

        pin_of = {v: k for k, v in pad_sites(O["package"]).items()}

        def pad_net(pr, pcol, letter):
            k = L.pad_fabric_node(pr, pcol, letter, "in")
            n = design.net_name.get(design.dsu.find(k)) if k is not None and k in design.dsu.p else None
            # an input pad feeding only a hard IP has no fabric node: load.py gives it the boundary net pad_<pin>
            return n or (f"pad_{pin_of[(pr, pcol, letter)]}" if (pr, pcol, letter) in pin_of else None)
        pw, clki = machxo2_dll.pin_wires(pc, resolve, dbroot, DEVICE, "MachXO2", pad_net)
        idx.update(pw)
        idx[("clki",)] = clki
    if "ECLKSYNC" in types:       # ECLKI mux output -> the cell's ECLKI pin
        for (r, c, n) in machxo2_clkprim.eclksync_sites(pc, dbroot) | set(getattr(design, "eclk_pad_cells", ())):
            sk, src = next(((sk_, s_) for (rr, cc, sk_, s_) in pc.arcs
                            if (rr, cc) == (r, c) and sk_.endswith(f"ECLKI{n}")), (None, None))
            if sk:      # the pin wire sits where the hop-prefixed ECLKI sink names it
                dr, dc, _w = machxo2_clkprim._loc(sk)
                idx[(r + dr, c + dc, f"ECLKI{n}_ECLKSYNC")] = resolve(r, c, src)
    if "ECLKSYNC" in types or any(t.endswith("CLKDIV") for t in types):
        idx.update(machxo2_clkprim.pin_wires(pc, resolve, dbroot))
    if "GSR" in types and getattr(design, "gsr", None):
        cfg0 = machxo2_cfgprims.tile_loc(pc, "CIB_CFG0")
        if cfg0:
            idx[(*cfg0, "JGSR_GSR")] = design.net_name.get(design.dsu.find("GSR_IN"))
        g = design.gsr
        if g.get("clk_key") is not None and g["clk_key"] in design.dsu.p:
            dr, dc, w = machxo2_clkprim._loc(g["clk_pin"][2])      # SYNC GSR: CLK pin wire in the CFG0 hop tile
            idx[(g["clk_pin"][0] + dr, g["clk_pin"][1] + dc, w)] = design.net_name.get(design.dsu.find(g["clk_key"]))
    if "TSALL" in types:        # fixed pip <fabric wire> -> JTSALLI_TSALL (#206): pin wire sits in the CFG tile
        for rec in machxo2_clkprim.cells(pc, resolve, dbroot):
            if rec["prim"] == "TSALL" and rec["pins"]["TSALL"]["net"]:
                idx[(*rec["pin_loc"], "JTSALLI_TSALL")] = rec["pins"]["TSALL"]["net"]
    if "START" in types and cfg0:
        for rec in machxo2_clkprim.cells(pc, resolve, dbroot):
            if rec["prim"] == "START":
                idx[(*cfg0, "JSTARTCLK_START")] = rec["pins"]["STARTCLK"]["net"]
    if any(t_ == "SLICE" for t_ in types):      # distributed RAM: CLK2 -> WCK0/WCK1, LSR2 -> WRE0/WRE1 (#222)
        from lifters import machxo2_dpram
        for rec in machxo2_dpram.cells(pc, resolve):
            rr, cc = (int(x) for x in re.match(r"^R(\d+)C(\d+)_DPRAM$", rec["name"]).groups())
            for k_ in (0, 1):
                idx[(rr, cc, f"WCK{k_}_SLICE")] = rec["pins"]["WCK"]["net"]
                idx[(rr, cc, f"WRE{k_}_SLICE")] = rec["pins"]["WRE"]["net"]
    return idx, plls, refcs


SET_NAME = ""


def eclk_proofs(oracle, set_name, target, proofs, shapes):
    """ECLKSYNC comp name -> proof reason (None = chain without proof: stays a LIFT_MISSING / MISMATCH fault).
    Proof = the design's own twin row names the comp's net pair, or the chain footprint equals a proven isolated one."""
    rows = proofs.get((set_name, target), frozenset())
    ch = ES.chains(oracle)
    out = {}
    for c in oracle["comps"]:
        if c["type"] != "ECLKSYNC":
            continue
        pair = frozenset([c["pins"].get("ECLKI"), c["pins"].get("ECLKO")])
        if pair in rows:
            out[c["name"]] = "ECLKSYNCA STOP=0 site with no MODE bit: twin build without the cell is bit-identical"
        elif c["name"] in ch:
            out[c["name"]] = ("ECLKSYNCA STOP=0 site with no MODE bit: isolated single-chain twin of this exact "
                              "footprint (site, ECLKI source, pad, CLKDIV) is bit-identical") if ES.key(ch[c["name"]]) in shapes else None
    return out


def twin_proven_verdict(v, set_name, target, net, merged, n_roots, proofs):
    """MISMATCH -> UNDECIDABLE only for the exact fused pair of a design with a proof row (#216); still a fault."""
    if v == "MISMATCH" and n_roots == 1 and frozenset([net, *merged]) in proofs.get((set_name, target), ()):
        return "UNDECIDABLE"
    return v


def atomic_write(path, text):
    """temp + rename in the same dir: a concurrent reader never sees a partial file (#242)."""
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp, "w") as fh:
        fh.write(text)
    os.replace(tmp, path)


def compare_target(target, targets_dir, out_root, result_root=None):
    PH = _Phases()
    C = ctx()
    L = C.L
    PH.mark("ctx")
    od = os.path.join(out_root, target)          # inputs: oracle.json
    rd = os.path.join(result_root or out_root, target)   # outputs: decoded.config, compare.json (private per run for the gate, #242)
    os.makedirs(rd, exist_ok=True)
    bit = os.path.join(targets_dir, target, "impl1", "fuzz_impl1.bit")
    ckey = None
    if CACHE["fp"]:
        ckey = gate_cache.design_key(CACHE["fp"], os.path.join(od, "oracle.json"), bit)
        hit = gate_cache.get(CACHE["set"], target, ckey)
        if hit:
            atomic_write(os.path.join(rd, "decoded.config"), hit["config"])
            with open(os.path.join(rd, "compare.json.tmp"), "w") as fh:
                fh.write(hit["compare"])
            os.replace(os.path.join(rd, "compare.json.tmp"), os.path.join(rd, "compare.json"))
            PH.mark("cache_hit")
            PH.flush()
            return json.loads(hit["compare"])
    with open(os.path.join(od, "oracle.json")) as fh:
        O = json.load(fh)
    dkey = dhit = None
    if CACHE["dec_fp"]:     # decode depends on the bitstream + decoder code + tile db only, not on the lifter
        dkey = gate_cache.design_key(CACHE["dec_fp"], bit)
        dhit = gate_cache.get("_decode", target, dkey)
    if dhit:
        text = dhit["config"]
    else:
        text, _pb, _bram = native_config.config_from_file(
            bit, device=DEVICE, db_root=os.environ["TRELLIS_DBROOT"])
        if dkey:
            gate_cache.put("_decode", target, dkey, {"config": text})
    cfg_path = os.path.join(rd, "decoded.config")
    atomic_write(cfg_path, text)
    PH.mark("decode")
    pc = L.parse_config(cfg_path)
    PH.mark("parse_config")
    design = L.recover_netlist(pc)
    PH.mark("lift")
    dsu = design.dsu

    res = {"target": target, "schema_version": 1, "sites": [], "pips": Counter(),
           "pip_samples": defaultdict(list),
           "pip_detail": defaultdict(Counter), "nets": [], "net_verdicts": Counter(),
           "normalisation": Counter(), "gkey": [], "lift_only_arcs": [],
           "wire_classes_missing": Counter()}
    norm = res["normalisation"]

    # ---- wire mapping ------------------------------------------------------
    wcache = {}

    def wmap(w):
        """Diamond wire -> dict(raw graph key, gkey, dsu key, exists)."""
        if w in wcache:
            return wcache[w]
        r, c, nm = dwire(w)
        info = {"exists": False, "raw": None, "dsu": None}
        ongrid = 0 <= r <= C.max_row and 0 <= c <= C.max_col
        if (_PAD_INTERNAL.match(nm) or _PAD_BEL.match(nm) or _PAD_CLKMUX.match(nm)) and not (ongrid and L.wname_id(c, r, nm) is not None):
            # Diamond puts edge-PIO bel wires in the pad column/row; prjtrellis has them in the edge PIC tile
            for dc in (1, -1):
                if 0 <= c + dc <= C.max_col and L.wname_id(c + dc, r, nm) is not None:
                    c, ongrid = c + dc, True
                    norm["pad_wire_to_edge_tile"] += 1
                    break
        if ongrid and L.wname_id(c, r, nm) is None:
            for pfx in ("G_", "BRANCH_", "D_"):   # prjtrellis global-net prefixes
                if L.wname_id(c, r, pfx + nm) is not None:
                    norm[f"prefix_{pfx}"] += 1
                    nm = pfx + nm
                    break
        if ongrid and L.wname_id(c, r, nm) is None:
            alias = span_alias(C, r, c, nm)
            if alias:
                norm[alias[1]] += 1
                g = C.glob(r, c, alias[0])
                info = {"exists": True, "raw": g, "dsu": L.gkey(r, c, alias[0]),
                        "alias": alias[0]}
                wcache[w] = info
                return info
        if ongrid and L.wname_id(c, r, nm) is None:
            sg = span_gkey_alias(C, r, c, nm)
            if sg:
                norm["span_off_die_gkey"] += 1
                info = {"exists": False, "raw": None, "dsu": sg[0], "alias": sg[1], "edge_span": True}
                wcache[w] = info
                return info
        if ongrid and L.wname_id(c, r, nm) is not None:
            info["exists"] = True
            g = C.glob(r, c, nm)
            info["raw"] = g
            if g != (c, r, nm):
                norm["diamond_name_not_canonical"] += 1
            dn = nm
            if nm.endswith("_SLICE") and L.wname_id(c, r, nm[:-6]) is not None:
                dn = nm[:-6]       # lift remap(): bel pin X_SLICE -> fabric X
                norm["strip_SLICE"] += 1
            info["dsu"] = L.gkey(r, c, dn)
        else:
            # Diamond names a global wire at a tile where prjtrellis has no such wire
            # (VPRX/HPSX/VPTX/HPBX, centre-mux wires): resolve it through gkey() of
            # the prefixed spelling.  dsu only: it is not a graph wire, so pips stay
            # `wire_not_in_graph`.
            if ongrid:
                for pfx in ("G_", "BRANCH_"):
                    try:
                        k = L.gkey(r, c, pfx + nm)
                    except AssertionError:     # BRANCH_ with no carrying column
                        k = None
                    if k is not None:
                        info["dsu"] = k
                        norm[f"gkey_global_{pfx}"] += 1
                        break
            res["wire_classes_missing"][re.sub(r"\d", "#", nm)] += 1
            for dc in (1, -1):
                if 0 <= c + dc <= C.max_col and 0 <= r <= C.max_row \
                        and L.wname_id(c + dc, r, nm) is not None:
                    norm[f"exists_only_at_col_offset_{dc:+d}"] += 1
                    break
        wcache[w] = info
        return info

    # ---- decoded config arcs ----------------------------------------------
    cfg_raw = {}        # (raw src, raw sink) -> (r, c, sink, source)
    sink_srcs = defaultdict(set)
    for (r, c, sink, src) in pc.arcs:
        ks, kd = C.glob(r, c, src), C.glob(r, c, sink)
        if ks and kd:
            cfg_raw[(ks, kd)] = (r, c, sink, src)
            sink_srcs[kd].add(ks)

    def global_alias(a, b, ia, ib):
        """Diamond HPBX>CLK / VPRX>HPSX vs the lift's BRANCH_/L_/R_/G_ spelling; returns
        the cfg_raw key if the tile-anchored lift arc exists and is unused, else None."""
        ra, ca, na = dwire(a)
        rb, cb, nb = dwire(b)
        ma, mb = _GL.match(na), None
        if not ma:
            return None
        if ma.group(1) == "HPBX" and ib["exists"] and ib["raw"] is not None:
            ent = cfg_by_sink.get((rb, cb, nb))
            want = ("BRANCH_" + na,)
        elif ma.group(1) == "VPRX" and (m2 := _GL.match(nb)) and m2.group(1) == "HPSX":
            side = "L_" if cb < ca else "R_"
            ent = cfg_by_sink.get((ra, ca, side + nb))
            want = ("G_" + na,)
        elif ma.group(1) == "VPTX" and (m2 := _GL.match(nb)) and m2.group(1) == "HPBX":
            # Diamond's HPBX sits in the CIB between two PLCs; the lift arc is in either neighbour
            for dc in (-1, 1):
                e2 = cfg_by_sink.get((rb, cb + dc, "BRANCH_" + nb))
                if e2 is not None and e2[0] == "G_" + na and e2[1] not in g_used:
                    g_used.add(e2[1])
                    return e2[1]
            return None
        else:
            return None
        if ent is None or ent[0] not in want or ent[1] in g_used:
            return None
        g_used.add(ent[1])
        return ent[1]

    # Arcs whose wires have no prjtrellis graph key (G_HSBX/VSTX/DCC at a non-centre tile ...) are
    # absent from cfg_raw; key them by gkey() so a Diamond arc and a lift arc of the same chip-unique
    # node pair meet (#109).  Several Diamond tile instances share one lift pair.
    cfg_gk = {}
    for (r, c, sink, src) in pc.arcs:
        try:
            kk = (L.gkey(r, c, src), L.gkey(r, c, sink))
        except AssertionError:
            continue
        if kk[0] is not None and kk[1] is not None and kk[0] != kk[1]:
            rk = (C.glob(r, c, src), C.glob(r, c, sink))
            cfg_gk.setdefault(kk, set()).add(rk if rk[0] and rk[1] else None)
    gk_used = set()
    clock_pairs = getattr(L, "clock_pairs", set())

    _SAME_NODE = re.compile(r"^HSBX\d{4}$")

    def gkey_pair(ia, ib, a, b):
        """Verdict reason if both ends are global DSU nodes joined by a decoded arc or a modelled
        clock link of the lift; None otherwise.  A pad JDI<x> stands in as the pad's fabric node
        (db_overrides.DEVICE_LINKS names that node)."""
        ka, kb = ia["dsu"], ib["dsu"]
        na, nb = P.split_wire(a)[2], P.split_wire(b)[2]
        if re.match(r"^JDI[A-D]$", na):
            # pad JDI<x>: the fabric node is JQ<x> of its tile (the graph tile, not Diamond's pad column)
            ra, ca, _ = dwire(a)
            if ia["raw"] is not None:
                ca, ra = ia["raw"][0], ia["raw"][1]
            kp = L.pad_fabric_node(ra, ca, na[-1], "in")
            if kp is not None and (ka is None or (kp, kb) in clock_pairs):
                ka = kp
        if ka is None or kb is None:
            return None
        if ka == kb:     # the lift folds both names into one node (HSBX tap -> group wire)
            return "global_gkey_same_node" if _SAME_NODE.match(na) and _SAME_NODE.match(nb) else None
        if (ka, kb) in cfg_gk:
            gk_used.add((ka, kb))
            d_arcs.update(rk for rk in cfg_gk[(ka, kb)] if rk)
            return "global_gkey_arc"
        if (ka, kb) in clock_pairs:
            if na.startswith("HSSX") and nb.startswith("VSTX"):    # VSTX folds to the spine node: check the quarter
                (rh, ch, _), (rv, cv, _) = dwire(a), dwire(b)
                if not L.hssx_serves(rh, ch, rv, cv, int(na[5])):
                    return None
            return "global_gkey_fixed"
        if any(x.match(na) and y.match(nb) for x, y in _PAD_CLK_HOP) and ka in dsu.p and kb in dsu.p \
                and dsu.find(ka) == dsu.find(kb):
            return "pad_clock_hop_same_dsu"      # the lift joins pad and clock node end-to-end
        return None

    def edge_turnaround(ia, ib, a, b):
        """Diamond W<>E / N<>S span turnaround pip at a die edge: the lift models it as ONE
        node (gkey fold), so it is matched iff both ends resolve to the same DSU class."""
        ma, mb = _SPAN.match(P.split_wire(a)[2]), _SPAN.match(P.split_wire(b)[2])
        if not (ma and mb) or ma.group(1, 2, 4) != mb.group(1, 2, 4) \
                or _OPP[ma.group(3)] != mb.group(3):
            return None
        ka, kb = ia["dsu"], ib["dsu"]
        if ka is None or kb is None:
            return None if not (ia.get("edge_span") or ib.get("edge_span")) else \
                ("ORACLE_ONLY", "turnaround_wire_unresolved")
        if ka == kb or (ka in dsu.p and kb in dsu.p and dsu.find(ka) == dsu.find(kb)):
            return "MATCH", "turnaround_same_node"
        if ia.get("edge_span") or ib.get("edge_span") or not (ia["exists"] and ib["exists"]):
            return "ORACLE_ONLY", "turnaround_different_node"
        return None

    PH.mark("wire_map+cfg_arcs")
    # ---- pips ---------------------------------------------------------------
    fcomp = getattr(L, "fixed_comp", {})
    cpin, plls, refcs = cell_pin_index(C, O, pc, design)
    _CHAIN = ("REFCLK0>CLK0_PLLREFCS", "CLK0_PLLREFCS>PLLCSOUT_PLLREFCS", "PLLCSOUT_PLLREFCS>CLKI_PLL",
              "REFCLK1>CLK1_PLLREFCS")

    def lnet(i):
        return design.net_name.get(dsu.find(i["dsu"])) if i["dsu"] in dsu.p else None

    def cell_pin_pip(a, b, ia, ib, n):
        """Diamond fixed conn between a hard-IP cell pin and a CIB wire, where the lift holds the cell
        (EBR / EHXPLLJ / PLLREFCS record) and its pin sits on the net of the other end."""
        ra, ca, na = dwire(a)
        rb, cb, nb = dwire(b)
        for pin_k, fi in (((rb, cb, nb), ia), ((ra, ca, na), ib)):
            if pin_k in cpin:
                pn = cpin[pin_k]
                return pn is not None and fi["dsu"] in dsu.p and pn == lnet(fi)
        pll = plls.get((ra, ca))
        if pll is None:
            return False
        pair = f"{na}>{nb}"
        names = {design.net_name.get(dsu.find(wmap(w)["dsu"])) for w in n["wires"] if wmap(w)["dsu"] in dsu.p}
        if pair in _CHAIN:
            rc = refcs.get((ra, ca))
            if na.startswith("REFCLK1") or nb.startswith("CLK1"):
                cl = rc["pins"]["CLK1"]["net"] if rc else None
            elif rc is not None and pair == "REFCLK0>CLK0_PLLREFCS":    # cell in use: CLKI is its own net
                cl = rc["pins"]["CLK0"]["net"]
            else:
                cl = pll["pins"]["CLKI"]["net"]
            return cl is not None and cl in names
        fb = pll["params"].get("FEEDBK_PATH")
        # INT_DIVA/B/C: lifted CLKINTFB net (decoded CLKFB mux arc) must equal the CIB-side wire's net
        ifb = (pll["pins"].get("CLKINTFB") or {}).get("net") if fb in ("INT_DIVA", "INT_DIVB", "INT_DIVC") else None
        if pair == "CLKINTFB_PLL>CLKINTFB":
            if ifb is not None:
                return ib["dsu"] in dsu.p and ifb == lnet(ib)
            return fb == "INT_DIVD"
        if pair == "CLKFB>CLKFB_PLL":
            if ifb is not None:
                return ifb == lnet(ia)
            if fb == "INT_DIVD":
                return True
            want = pll["pins"].get({"CLKOP": "CLKOP", "USERCLOCK": "CLKFB"}.get(fb, ""), {}).get("net")
            return want is not None and want == lnet(ia)
        return False
    def pcntr_hop(a, b, ia, ib, n):
        """PCNTR clock chain JCLK# -> JCIBCLK -> PCNTRCLK -> CLK_PCNTR (bit-less, no graph wire for
        JCIBCLK/PCNTRCLK): MATCH iff the lift's PCNTR cell has a CLK pin net and that net is the one
        on the Diamond net (first hop: the net of the JCLK# wire itself)."""
        ra, ca, na = dwire(a)
        rb, cb, nb = dwire(b)
        pin = cpin.get((rb, cb, "CLK_PCNTR"))
        if pin is None:
            return False
        if (na, nb) in _PCNTR_HOP and (ra, ca) == (rb, cb):
            return any(wmap(w)["dsu"] in dsu.p and design.net_name.get(dsu.find(wmap(w)["dsu"])) == pin
                       for w in n["wires"])
        return bool(re.match(r"^JCLK\d$", na)) and nb == "JCIBCLK" and ia["dsu"] in dsu.p and lnet(ia) == pin
    def dll_clki(a, b):
        """Pad -> DLLDEL clock pin (JDI<x> > JCLKI<n>_DLLDEL): hard-wired, no graph wire.  MATCH iff the lift's
        DLLDEL record names this very pad and the pad carries a lifted net (#212)."""
        ra, ca, na = dwire(a)
        rb, cb, nb = dwire(b)
        hit = cpin.get(("clki",), {}).get((rb, cb, nb))
        m = re.match(r"^JDI([A-D])$", na)
        return bool(hit and m and hit[3] is not None and hit[:3] == (ra, ca, m.group(1)))
    d_arcs = set()
    cfg_by_sink = {(r, c, sink): (src, ks_kd) for (ks_kd, (r, c, sink, src)) in cfg_raw.items()}
    g_used = set()
    for n in O["nets"]:
        for a, b in n["arcs"]:
            ia, ib = wmap(a), wmap(b)
            cls = (re.sub(r"\d", "#", P.split_wire(a)[2]) + ">"
                   + re.sub(r"\d", "#", P.split_wire(b)[2]))
            ga = None if (ia["exists"] and ib["exists"]) else global_alias(a, b, ia, ib)
            if pcntr_hop(a, b, ia, ib, n):
                v, why = "MATCH", "pcntr_clock_chain"
            elif ga is not None:
                d_arcs.add(ga)
                v, why = "MATCH", "global_alias_pair"
            elif edge_turnaround(ia, ib, a, b) is not None:
                v, why = edge_turnaround(ia, ib, a, b)
            elif not (ia["exists"] and ib["exists"]):
                gw = gkey_pair(ia, ib, a, b)
                v, why = ("MATCH", gw) if gw else ("ORACLE_ONLY", "wire_not_in_graph")
                if not gw and dll_clki(a, b):
                    v, why = "MATCH", "dlldel_clki_pad"
            else:
                d_arcs.add((ia["raw"], ib["raw"]))
                kind = C.garcs.get((ia["raw"], ib["raw"]))
                if kind in ("pip", "pip_nobits"):
                    if (ia["raw"], ib["raw"]) in cfg_raw:
                        v, why = "MATCH", "pip_decoded"
                    elif sink_srcs.get(ib["raw"]):
                        v, why = "MISMATCH", "sink_driven_by_other_pip"
                    elif kind == "pip_nobits":
                        # mux default: no bits, so no .config line by design
                        same = (ia["dsu"] in dsu.p and ib["dsu"] in dsu.p
                                and dsu.find(ia["dsu"]) == dsu.find(ib["dsu"]))
                        bn = P.split_wire(b)[2]
                        if same:
                            v, why = "MATCH", "pip_nobits_same_dsu"
                        elif re.match(r"^DI\d$", bn):
                            v, why = "MATCH", "F_to_DI_modelled_by_ff_d_source"
                        elif _PAD_INTERNAL.match(bn) or \
                                _PAD_INTERNAL.match(P.split_wire(a)[2]):
                            v, why = "ORACLE_ONLY", "pad_internal_outside_lift_model"
                        else:
                            v, why = "LIFT_MISSING", "pip_nobits_not_unioned"
                    else:
                        v, why = "LIFT_MISSING", "pip_not_decoded"
                elif kind == "fixed":
                    # hard-IP cell pin: only the cell_pin rule may MATCH (a closure through the HF/JF fixed conns would score a fault away)
                    if dwire(a) in cpin or dwire(b) in cpin:
                        v, why = ("MATCH", "fixed_cell_pin") if cell_pin_pip(a, b, ia, ib, n) else \
                            ("ORACLE_ONLY", "fixed_outside_lift_dsu")
                    elif ia["dsu"] in dsu.p and ib["dsu"] in dsu.p:
                        same = dsu.find(ia["dsu"]) == dsu.find(ib["dsu"])
                        v, why = ("MATCH", "fixed_same_dsu") if same else \
                            ("LIFT_MISSING", "fixed_not_unioned")
                    elif ia["dsu"] is not None and ia["dsu"] == ib["dsu"]:
                        v, why = "MATCH", "fixed_same_key"
                    elif ia["dsu"] is not None and ib["dsu"] is not None and \
                            fcomp.get(ia["dsu"], 0) == fcomp.get(ib["dsu"], 1):
                        v, why = "MATCH", "fixed_same_closure"   # chain through wires no arc names
                    elif cell_pin_pip(a, b, ia, ib, n):
                        v, why = "MATCH", "fixed_cell_pin"
                    else:
                        v, why = "ORACLE_ONLY", "fixed_outside_lift_dsu"
                else:
                    gw = gkey_pair(ia, ib, a, b)
                    if gw:
                        v, why = "MATCH", gw
                    elif (re.match(r"^J(?:AE|AF|EF|FF)_EBR$", P.split_wire(a)[2])
                          or P.split_wire(b)[2] == "JDQSDLLSCLK") and cell_pin_pip(a, b, ia, ib, n):
                        # db lists the fixed conn dst=CIB wire (FIFO flag pin, DQSDLL SCLK), so the graph has no such arc
                        v, why = "MATCH", "fixed_cell_pin_flag"
                    else:
                        v, why = "ORACLE_ONLY", "arc_not_in_graph"
            res["pips"][v] += 1
            res["pip_detail"][f"{v}:{why}"][cls] += 1
            if v != "MATCH":
                smp = res["pip_samples"][f"{v}:{why}"]
                if len(smp) < 3000:
                    smp.append([a, b])
    # PLL bypass arcs sit inside the bel (no Diamond pip); the vendor comp config states the same selection
    pll_refclk = {k for cp in O["comps"] if cp.get("type") == "PLL"
                  for k in re.findall(r"OUTDIVIDER_MUX([ABCD])2=REFCLK", cp.get("config") or "")}
    _byp = {"JCLKOP_PLL": "A", "JCLKOS_PLL": "B", "JCLKOS2_PLL": "C", "JCLKOS3_PLL": "D"}
    for (ks, kd), arc in cfg_raw.items():
        if (ks, kd) not in d_arcs:
            mb = re.match(r"^(?:S\d+)?(?:E\d+)?_?(J?CLKO[PS]\d?_PLL)$", arc[2])
            if mb and re.search(r"CLKI_PLL$", arc[3]) and _byp.get(mb.group(1)) in pll_refclk:
                res["pips"]["MATCH"] += 1
                res["pip_detail"]["MATCH:pll_outdivider_refclk_param"][
                    re.sub(r"\d", "#", arc[3]) + ">" + re.sub(r"\d", "#", arc[2])] += 1
                continue
            res["pips"]["LIFT_ONLY"] += 1
            glb = re.match(r"^(G|BRANCH|L|R)_", arc[3]) or re.match(r"^(G|BRANCH|L|R)_", arc[2])
            res["pip_detail"]["LIFT_ONLY:" + ("global_clock_name" if glb else "fabric")][
                re.sub(r"\d", "#", arc[3]) + ">" + re.sub(r"\d", "#", arc[2])] += 1
            if len(res["lift_only_arcs"]) < 50:
                res["lift_only_arcs"].append(list(arc))

    PH.mark("pips")
    # ---- nets ---------------------------------------------------------------
    root_nets = defaultdict(set)
    VD = XF.V()      # oracle-verdict claims (provenance/proof_kinds.py)
    eclk_proof = eclk_proofs(O, SET_NAME, target, VD.fused, VD.shapes)
    eff_proofs = {(SET_NAME, target): frozenset(frozenset(c["pair"]) for nm, c in ES.chains(O).items() if eclk_proof.get(nm))
                  | VD.fused_pairs(SET_NAME, target)}
    net_roots = {}
    for n in O["nets"]:
        roots = set()
        mapped = 0
        rw = defaultdict(list)
        rw_pad = defaultdict(list)
        for w in n["wires"]:
            i = wmap(w)
            if i["exists"] or i["dsu"] is not None:
                mapped += 1
                if i["dsu"] is not None and i["dsu"] in dsu.p:
                    # pad pins are not fabric nodes: a stray pad-pin DSU class must not split a net
                    (rw_pad if _PAD_INTERNAL.match(P.split_wire(w)[2]) else rw)[dsu.find(i["dsu"])].append(w)
        if not rw:
            rw = rw_pad
        roots = set(rw)
        net_roots[n["name"]] = (roots, mapped, rw)
        for rt in roots:
            root_nets[rt].add(n["name"])
    for n in O["nets"]:
        roots, mapped, rw = net_roots[n["name"]]
        merged = sorted({x for rt in roots for x in root_nets[rt]} - {n["name"]})
        if not n["wires"]:
            v = "ORACLE_ONLY"           # unrouted in Diamond (none in corpus)
        elif mapped == 0:
            v = "ORACLE_ONLY"
        elif not roots:
            v = "LIFT_MISSING"
        elif len(roots) > 1 or merged:
            v = "MISMATCH"
            v = twin_proven_verdict(v, SET_NAME, target, n["name"], merged, len(roots), eff_proofs)
        else:
            v = "MATCH"
        res["net_verdicts"][v] += 1
        rec = {"net": n["name"], "verdict": v, "lift_classes": len(roots),
               "merged_with": merged[:10],
               "lift_nets": sorted({design.net_name.get(rt, "?") for rt in roots})[:10]}
        if len(roots) > 1:   # which Diamond wires fell into which lift class (smallest classes first)
            rec["class_wires"] = [[design.net_name.get(rt, "?"), len(ws), ws[:4]]
                                  for rt, ws in sorted(rw.items(), key=lambda kv: len(kv[1]))[:6]]
        if v != "MATCH":
            rec["unmapped_wires"] = [w for w in n["wires"] if not wmap(w)["exists"]][:20]
        res["nets"].append(rec)
    # nets carrying a global-clock wire: "intact" = lift MATCH AND every global wire is a DSU
    # node.  An unmapped wire is invisible to the MATCH verdict, so this is the strict count.
    vmap = {r_["net"]: r_["verdict"] for r_ in res["nets"]}
    gn = defaultdict(lambda: {"nets": 0, "intact": 0})
    for n in O["nets"]:
        fams_ = set()
        gws = []
        for w in n["wires"]:
            for fk, frx in _GFAM.items():
                if frx.match(P.split_wire(w)[2]):
                    fams_.add(fk)
                    gws.append(w)
        if not gws:
            continue
        ok = vmap[n["name"]] == "MATCH" and all(
            (lambda k: k is not None and k in dsu.p)(wmap(w)["dsu"]) for w in gws)
        for fk in fams_:
            gn[fk]["nets"] += 1
            gn[fk]["intact"] += ok
    res["global_nets"] = dict(gn)
    dnet_to_lift = {}
    for name, (roots, _m, _rw) in net_roots.items():
        if len(roots) == 1:
            dnet_to_lift[name] = design.net_name.get(next(iter(roots)))

    PH.mark("nets")
    # ---- sites --------------------------------------------------------------
    luts = {lt["name"]: lt for lt in design.luts}
    ccu_by_name = {cc["name"]: cc for cc in design.ccu2}
    ffs = {ff["name"]: ff for ff in design.ffs}
    dprs = {}            # (row, col) -> lifted DPR16X4C record (distributed RAM tiles)
    if any(cm["type"] == "SLICE" and re.search(r"MODE:(DPRAM|RAMW)", cm["config"]) for cm in O["comps"]):
        from lifters import machxo2_dpram

        def _ram_res(rr, cc, w):
            k_ = C.L.gkey(rr, cc, w)
            return design.net_name.get(design.dsu.find(k_)) if k_ is not None and k_ in design.dsu.p else None
        for rc_ in machxo2_dpram.cells(pc, _ram_res):
            dprs[tuple(int(x) for x in re.match(r"^R(\d+)C(\d+)_DPRAM$", rc_["name"]).groups())] = rc_
    for comp in O["comps"]:
        if comp["type"] != "SLICE":
            continue
        ms = re.match(r"^R(\d+)C(\d+)([A-D])$", comp["site"] or "")
        r, c, sl = int(ms.group(1)), int(ms.group(2)) - COL_BIAS, ms.group(3)
        si = "ABCD".index(sl)
        f = P.config_fields(comp["config"])
        tenum = pc.enums.get((r, c), {})
        fields = []

        def fld(name, verdict, diamond, ours):
            fields.append({"field": name, "verdict": verdict,
                           "diamond": diamond, "pluribus": ours})

        if pc.tile_type.get((r, c)) != "PLC":
            fld("tile", "MISMATCH", comp["site"], pc.tile_type.get((r, c)))
            res["sites"].append({"comp": comp["name"], "site": comp["site"],
                                 "fields": fields})
            continue

        def enum_cmp(label, ename, dval):
            if ename not in C.enums:
                fld(label, "ORACLE_ONLY", dval, f"no enum {ename}")
                return
            default, opts = C.enums[ename]
            ours = tenum.get(ename, default)
            if dval not in opts:
                fld(label, "ORACLE_ONLY", dval, ours)
            elif opts[dval] == opts.get(ours):
                fld(label, "MATCH", dval, ours)
            else:
                fld(label, "MISMATCH", dval, ours)

        enum_cmp("MODE", f"SLICE{sl}.MODE", f.get("MODE", "LOGIC"))
        has_ff = f.get("REGMODE", "#OFF") != "#OFF"
        if has_ff:
            enum_cmp("REGMODE", f"SLICE{sl}.REGMODE", f["REGMODE"])
            enum_cmp("GSR", f"SLICE{sl}.GSR", f["GSR"])
            enum_cmp("CEMUX", f"SLICE{sl}.CEMUX", XF.mux_val(f["CEMUX"]))
            enum_cmp("CLKMUX", f"CLK{si}.CLKMUX", XF.mux_val(f["CLKMUX"]))
            enum_cmp("SRMODE", f"LSR{si}.SRMODE", f["SRMODE"])
            enum_cmp("LSRONMUX", f"LSR{si}.LSRONMUX", f["LSRONMUX"])
            if f.get("LSRMUX", "#OFF") != "#OFF":
                enum_cmp("LSRMUX", f"LSR{si}.LSRMUX", XF.mux_val(f["LSRMUX"]))
        if f.get("MODE") == "CCU2":
            cc = f.get("CCU2", "")
            inj = dict(kv.split("=") for kv in cc.split(":")[2].split(",") if kv) \
                if cc.count(":") >= 2 else {}
            for k in (0, 1):
                enum_cmp(f"CCU2.INJECT1_{k}", f"SLICE{sl}.CCU2.INJECT1_{k}",
                         inj.get(f"INJECT1_{k}", "NO"))
        # LUTs
        ccu = re.match(r"^:S0=0x([0-9a-fA-F]+),S1=0x([0-9a-fA-F]+)", f.get("CCU2", ""))
        for k in (0, 1):
            dec = pc.lut_init.get((r, c, sl, str(k)))
            if ccu:
                want = int(ccu.group(1 + k), 16)
            elif f.get(f"K{k}", "#OFF").startswith(f":H{k}="):
                want = lut_eval(f[f"K{k}"][len(f":H{k}="):])
            else:
                want = None
            if want is None:
                v = "MATCH" if dec is None or init_int(dec) == 0 else "LIFT_ONLY"
                fld(f"K{k}.INIT", v, "#OFF", dec)
                continue
            # No word in the .config = bits.db default for SLICEx.Kk.INIT (all 1s).
            got = init_int(dec) if dec is not None else LUT_INIT_DEFAULT
            fld(f"K{k}.INIT", "MATCH" if got == want else "MISMATCH",
                f"0x{want:04X}", f"0x{got:04X}" + ("" if dec is not None else " (default)"))
            # lifted cell (constant LUTs are folded, CCU2 emitted differently)
            if not ccu and want not in (0, 0xFFFF):
                lt = luts.get(f"lut_r{r}c{c}_{sl}k{k}")
                fld(f"K{k}.lift", "LIFT_MISSING" if lt is None else
                    ("MATCH" if init_int(lt["init"]) == want else "MISMATCH"),
                    f"0x{want:04X}", None if lt is None else f"0x{init_int(lt['init']):04X}")
        # FFs as lifted
        for j in (0, 1):
            reg = f.get(f"REG{j}", "#OFF")
            if reg == "#OFF":
                continue
            regset = "SET" if "REGSET=SET" in reg else "RESET"
            sd = "0" if "SD=0" in reg else "1"
            enum_cmp(f"REG{j}.REGSET", f"SLICE{sl}.REG{j}.REGSET", regset)
            enum_cmp(f"REG{j}.SD", f"SLICE{sl}.REG{j}.SD", sd)
            ff = ffs.get(f"ff_r{r}c{c}_{sl}{j}")
            if ff is None:
                fld(f"FF{j}.lift", "LIFT_MISSING", "present", None)
                continue
            fld(f"FF{j}.lift.regset", "MATCH" if ff["regset"] == regset else "MISMATCH",
                regset, ff["regset"])
            fld(f"FF{j}.lift.sd", "MATCH" if ff["sd"] == sd else "MISMATCH", sd, ff["sd"])
            fld(f"FF{j}.lift.srmode", "MATCH" if ff["srmode"] == f["SRMODE"] else "MISMATCH",
                f["SRMODE"], ff["srmode"])
            fld(f"FF{j}.lift.gsr", "MATCH" if ff["gsr"] == f["GSR"] else "MISMATCH",
                f["GSR"], ff["gsr"])
            # D: an unresolved D (tied-0 fallback) is a missing connection.  SD=0 has
            # a Diamond M pin to compare; SD=1 (F->DI) has no routed D wire.
            dnet = comp["pins"].get(f"M{j}") if sd == "0" else None
            if ff.get("d_fault"):
                v = "LIFT_MISSING"
            elif sd == "0" and dnet is None:
                # M{j}MUX:0 = vendor-tied constant 0 (no M routing, no bit).
                tied0 = f.get(f"M{j}MUX") == "0"
                v = "MATCH" if tied0 and ff["d"] == "1'b0" else "LIFT_ONLY"
            elif sd == "0" and dnet not in dnet_to_lift:
                v = "ORACLE_ONLY"
            elif sd == "0":
                v = "MATCH" if dnet_to_lift[dnet] == ff["d"] else "MISMATCH"
            else:
                v = "MATCH"
            fld(f"FF{j}.lift.d", v, dnet, ff["d"] + (f" [{ff['d_fault']}]" if ff.get("d_fault") else ""))
            # SD=1 (F->DI): the D verdict above is unconditional; score the DI pin net against the lifted D (#220)
            if sd == "1" and comp["pins"].get(f"DI{j}"):
                dn = comp["pins"][f"DI{j}"]
                fld(f"FF{j}.lift.di", "ORACLE_ONLY" if dn not in dnet_to_lift else
                    ("MATCH" if dnet_to_lift[dn] == ff["d"] else "MISMATCH"), dn, ff["d"])
            # Q output net
            qn = comp["pins"].get(f"Q{j}")
            if qn:
                fld(f"FF{j}.lift.q", "ORACLE_ONLY" if qn not in dnet_to_lift else
                    ("MATCH" if dnet_to_lift[qn] == ff["q"] else "MISMATCH"), qn, ff["q"])
            for pin, key, const in (("CLK", "clk", "1'b0"), ("CE", "ce", "1'b1"),
                                    ("LSR", "lsr", "1'b0")):
                dnet = comp["pins"].get(pin)
                ours = ff[key]
                if dnet is None:
                    v = "MATCH" if ours == const else "LIFT_ONLY"
                elif dnet not in dnet_to_lift:
                    v = "ORACLE_ONLY"
                else:
                    v = "MATCH" if dnet_to_lift[dnet] == ours else "MISMATCH"
                fld(f"FF{j}.lift.{key}", v, dnet, ours)
        fields.extend(XF.slice_extra(comp, f, r, c, sl, design, dnet_to_lift, luts, ccu_by_name, pc, dprs))
        res["sites"].append({"comp": comp["name"], "site": comp["site"],
                             "fields": fields})
    extra_site_fields(C, O, pc, design, dnet_to_lift, res, eclk_proof, bit)

    PH.mark("sites")
    # ---- gkey workarounds ---------------------------------------------------
    split_nets = {n["net"] for n in res["nets"] if n["lift_classes"] > 1}
    dwire_net = {}
    for n in O["nets"]:
        for w in n["wires"]:
            i = wmap(w)
            if i["raw"]:
                dwire_net[i["raw"]] = n["name"]
    # global wires are not graph wires: their Diamond wires meet the lift's keys via dsu
    dsu_net = {}
    for n in O["nets"]:
        for w in n["wires"]:
            k = wmap(w).get("dsu")
            if k:
                dsu_net.setdefault(tuple(k), n["name"])
    for (r, c, sink, src) in pc.arcs:
        for end, nm, other in (("sink", sink, src), ("source", src, sink)):
            br = C.gkey_branch(r, c, nm)
            if br == "plain":
                continue
            raw = C.glob(r, c, nm)
            gk = L.gkey(r, c, nm)
            ok = C.glob(r, c, other)
            ok_k = L.gkey(r, c, other)
            onet = dwire_net.get(ok) or (dsu_net.get(tuple(ok_k)) if ok_k else None)
            raw_net = dwire_net.get(raw)
            gk_net = (dwire_net.get(tuple(gk)) or dsu_net.get(tuple(gk))) if gk else None
            if gk is None:
                v = "DISAGREE" if raw_net or onet else "INCONCLUSIVE"
                why = ("dropped arc is on Diamond net " + str(onet or raw_net)) \
                    if v == "DISAGREE" else "no Diamond net uses this pip"
            elif onet is None:
                v, why = "INCONCLUSIVE", "Diamond does not route the other end"
            elif gk_net == onet:
                v, why = "AGREE", "rewritten wire is on the same Diamond net"
            elif gk_net is None and onet in split_nets:
                v, why = "DISAGREE", (f"rewritten key unused by Diamond; Diamond net "
                                      f"{onet} is split in the lift")
            elif gk_net is None:
                v, why = "INCONCLUSIVE", "rewritten wire not used by Diamond; net intact"
            else:
                v, why = "DISAGREE", f"rewritten wire is on Diamond net {gk_net}"
            res["gkey"].append({"branch": br, "tile": [r, c], "end": end, "name": nm,
                                "other": other, "raw": raw, "gkey": gk,
                                "diamond_net_other": onet,
                                "diamond_net_rewritten": gk_net,
                                "verdict": v, "why": why})

    PH.mark("gkey")
    # ---- global-clock families (#109) ------------------------------------
    fam_nets = defaultdict(set)
    fam = defaultdict(lambda: {"arcs": 0, "nets_touched": 0, "nets_split": 0,
                               "regclk_broken": 0})
    for g in res["gkey"]:
        if g["branch"] != "global_drop":
            continue
        f = fam[re.sub(r"\d", "#", g["name"])]
        f["arcs"] += 1
        for nn in (g["diamond_net_other"], dwire_net.get(g["raw"])):
            if nn:
                fam_nets[re.sub(r"\d", "#", g["name"])].add(nn)
    for k, nets in fam_nets.items():
        fam[k]["nets_touched"] = len(nets)
        fam[k]["nets_split"] = len(nets & split_nets)
    for s_ in res["sites"]:
        for fd in s_["fields"]:
            if fd["field"].endswith(".lift.clk") and fd["verdict"] != "MATCH":
                for k, nets in fam_nets.items():
                    if fd["diamond"] in nets:
                        fam[k]["regclk_broken"] += 1
    res["global_families"] = {k: dict(v) for k, v in fam.items()}

    PH.mark("global_families")
    # ---- roll-up ------------------------------------------------------------
    fc = Counter()
    for s in res["sites"]:
        for fd in s["fields"]:
            nm = fd["field"] if fd["field"].startswith(XF.CLASSES) else \
                fd["field"].replace("0", "#").replace("1", "#")
            fc[f"{nm}:{fd['verdict']}"] += 1
    res["site_field_verdicts"] = dict(fc)
    res["gkey_verdicts"] = dict(Counter(f"{g['branch']}:{g['verdict']}" for g in res["gkey"]))
    res["pips"] = dict(res["pips"])
    res["pip_detail"] = {k: dict(v) for k, v in res["pip_detail"].items()}
    res["net_verdicts"] = dict(res["net_verdicts"])
    res["normalisation"] = dict(norm)
    res["wire_classes_missing"] = dict(res["wire_classes_missing"])
    res["lift"] = {"luts": len(design.luts), "ffs": len(design.ffs),
                   "nets": len(design.all_nets), "config_arcs": len(pc.arcs)}
    PH.mark("rollup")
    tmp = os.path.join(rd, "compare.json.tmp")
    with open(tmp, "w") as fh:
        json.dump(res, fh, indent=1, sort_keys=True, default=list)
    os.replace(tmp, os.path.join(rd, "compare.json"))
    PH.mark("write")
    if ckey:
        with open(os.path.join(rd, "compare.json")) as fh:
            cj = fh.read()
        gate_cache.put(CACHE["set"], target, ckey, {"config": text, "compare": cj})
    PH.mark("cache_put")
    PH.flush()
    return res


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--targets-dir",
                    default=os.path.join(REPO, "diamond-fuzz", "targets"))
    ap.add_argument("--out",
                    default=os.path.join(REPO, "corpus", "machxo2", "diamond-fuzz"))
    ap.add_argument("--result-dir",
                    help="write decoded.config, compare.json and _compare_summary.json here (default: --out); "
                         "the gate gives every run its own dir so concurrent runs never share outputs (#242)")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--cache", action="store_true",
                    help="reuse per-design results whose inputs (design files, code, data) are unchanged (scripts/gate_cache.py)")
    args = ap.parse_args()
    args.out = os.path.abspath(args.out)
    args.result_dir = os.path.abspath(args.result_dir) if args.result_dir else args.out
    os.makedirs(args.result_dir, exist_ok=True)
    global SET_NAME
    SET_NAME = os.path.basename(args.out.rstrip("/"))
    verdict_fp = XF.V().fingerprint()     # dies if the machxo2 DB has no oracle-verdict claims
    os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
    targets = args.only or sorted(
        t for t in os.listdir(args.out)
        if os.path.exists(os.path.join(args.out, t, "oracle.json")))
    if not targets:
        import db
        db.die(f"machxo2_oracle_compare: 0 targets with oracle.json in {args.out} "
               f"(targets-dir {args.targets_dir}); build them first, e.g. "
               f"machxo2_construct_build.py --dir <set dir>")
    class _L:      # heavy_guard wants a logger
        info = staticmethod(lambda fmt, *a: log(fmt % a))
    if args.cache:
        dbr = os.environ["TRELLIS_DBROOT"]
        CACHE["fp"] = gate_cache.code_fingerprint(
            os.path.abspath(__file__),
            data_paths=(os.path.join(dbr, "devices.json"), os.path.join(dbr, "MachXO2"),
                        os.path.join(toolchain.diamond_root(), "cae_library", "synthesis", "verilog", "machxo2.v")),
            env_names=("PLURIBUS_TRELLIS_BACKEND", "PLURIBUS_IMMORTAL", "TRELLIS_DBROOT"), extra=(verdict_fp,))
        CACHE["dec_fp"] = gate_cache.code_fingerprint(
            os.path.join(SCRIPTS, "native_config.py"),
            data_paths=(os.path.join(dbr, "devices.json"), os.path.join(dbr, "MachXO2")),
            env_names=("PLURIBUS_IMMORTAL", "TRELLIS_DBROOT"))
        CACHE["set"] = os.path.basename(args.out.rstrip("/"))
    heavy_guard.wait_available(_L, "oracle compare")   # #111: absolute free-RAM gate
    log(f"[compare] {len(targets)} targets, {args.workers} workers")
    q = queue.Queue()
    for t in targets:
        q.put(t)
    results, lock, stop = [], threading.Lock(), threading.Event()

    def worker():
        while True:
            try:
                t = q.get_nowait()
            except queue.Empty:
                return
            heavy_guard.wait_available(_Log, "compare")
            try:
                r = compare_target(t, args.targets_dir, args.out, args.result_dir)
                r = {"target": t, "status": "ok", **{k: r[k] for k in (
                    "pips", "pip_detail", "net_verdicts", "site_field_verdicts",
                    "gkey_verdicts", "normalisation", "wire_classes_missing",
                    "global_families", "global_nets")}}
            except (Exception, SystemExit) as e:  # noqa: BLE001 -- db.die() exits; recorded per target
                r = {"target": t, "status": "failed", "error": f"{type(e).__name__}: {e}"}
                log(f"[fail] {t}: {r['error']}")
            with lock:
                results.append(r)
                if len(results) % 250 == 0:
                    log(f"[compare] {len(results)}/{len(targets)}")

    t0 = time.monotonic()
    ths = [threading.Thread(target=worker) for _ in range(args.workers)]
    # RAM is not the limit (0.33 GB); CPU is: one compare busies 3.6 cores, so cap concurrent compares (#211)
    with heavy_guard.shared_lock("machxo2_oracle_compare", _Log, heavy_guard.JOB_GB["machxo2_oracle_compare"],
                                 max_same_name=int(os.environ.get("PLURIBUS_COMPARE_MAX", "3"))):
        t_run = time.monotonic()
        for th in ths:
            th.start()
        for th in ths:
            th.join()

    results.sort(key=lambda r: r["target"])   # worker completion order must not reach the summary
    summ = {"targets": len(results),
            "status": dict(Counter(r["status"] for r in results)),
            "failed": sorted((r["target"], r["error"]) for r in results
                             if r["status"] == "failed")}
    for key in ("pips", "net_verdicts", "site_field_verdicts", "gkey_verdicts",
                "normalisation", "wire_classes_missing"):
        acc = Counter()
        for r in results:
            acc.update(r.get(key, {}))
        summ[key] = dict(sorted(acc.items()))
    gf = defaultdict(Counter)
    for r in results:
        for k, v in r.get("global_families", {}).items():
            gf[k].update(v)
    summ["global_families"] = {k: dict(v) for k, v in sorted(gf.items())}
    gnn = defaultdict(Counter)
    for r in results:
        for k, v in r.get("global_nets", {}).items():
            gnn[k].update(v)
    summ["global_nets"] = {k: dict(v) for k, v in sorted(gnn.items())}
    det = defaultdict(Counter)
    for r in results:
        for k, v in r.get("pip_detail", {}).items():
            det[k].update(v)
    summ["pip_detail"] = {k: dict(sorted(v.items(), key=lambda kv: (-kv[1], kv[0]))[:25])
                          for k, v in sorted(det.items())}   # ties broken by name, not arrival order
    # targets per non-MATCH verdict, for follow-up
    by = defaultdict(list)
    for r in results:
        for key in ("net_verdicts", "gkey_verdicts", "site_field_verdicts"):
            for k, v in r.get(key, {}).items():
                if not (k.endswith("MATCH") and not k.endswith("MISMATCH")) \
                        and not k.endswith("AGREE") or k.endswith("DISAGREE"):
                    by[f"{key}/{k}"].append(r["target"])
    summ["example_targets"] = {k: sorted(v)[:15] for k, v in sorted(by.items())}
    atomic_write(os.path.join(args.result_dir, "_compare_summary.json"), json.dumps(summ, indent=1, sort_keys=True))
    log(f"[compare] done in {time.monotonic() - t0:.1f}s (queue wait {t_run - t0:.1f}s, run {time.monotonic() - t_run:.1f}s): {summ['status']}")
    log("[compare] phases (thread-seconds): " + " ".join(f"{k}={v:.1f}" for k, v in PHASES.items()))
    for key in ("pips", "net_verdicts", "gkey_verdicts", "site_field_verdicts"):
        log(f"[compare] {key}: {summ[key]}")
    for k, v in summ["global_nets"].items():
        log(f"[compare] global-wire nets {k}: {v}")
    for k, v in summ["global_families"].items():
        log(f"[compare] global family {k}: {v}")
    # Headline: a missing/extra connection is a fault as bad as a wrong one.
    sf = summ["site_field_verdicts"]
    clk = {k.split(":")[1]: v for k, v in sf.items() if k.startswith("FF#.lift.clk:")}
    summ["headline"] = {}
    ffd = {k.split(":")[1]: v for k, v in sf.items() if k.startswith("FF#.lift.d:")}
    for label, c in (("pips", summ["pips"]), ("nets", summ["net_verdicts"]),
                     ("register clock nets", clk), ("register D nets", ffd)):
        tot, ok = sum(c.values()), c.get("MATCH", 0)
        summ["headline"][label] = {"match": ok, "total": tot, "faults": tot - ok,
                                   "rate_pct": round(100.0 * ok / tot, 1) if tot else None}
        log(f"[compare] HEADLINE {label}: {ok}/{tot} = {f'{100.0 * ok / tot:.1f}%' if tot else 'n/a'}  "
            f"faults (every non-MATCH) = {tot - ok}")
    for cls in XF.CLASSES:
        c = Counter()
        for k, v in sf.items():
            if k.startswith(cls):
                c[k.rsplit(":", 1)[1]] += v
        nib = c.get("NOT_IN_BITSTREAM", 0)   # proven not encoded: not a lift fault (#204)
        tot, ok = sum(c.values()) - nib, c.get("MATCH", 0)
        summ["headline"][cls] = {"match": ok, "total": tot, "faults": tot - ok, "verdicts": dict(c),
                                 "rate_pct": round(100.0 * ok / tot, 1) if tot else None}
        log(f"[compare] HEADLINE {cls}* {ok}/{tot} {dict(c)}")
    atomic_write(os.path.join(args.result_dir, "_compare_summary.json"), json.dumps(summ, indent=1, sort_keys=True))


if __name__ == "__main__":
    main()
