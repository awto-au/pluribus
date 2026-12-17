"""MachXO2 clock hard-IP primitives with no routed-net footprint (#204, #109).

Records {name, prim, params, pins, not_lifted} for TSALL, START, DCCA, DCMA, ECLKSYNCA,
ECLKBRIDGECS, PLLREFCS, CLKFBBUFA.  "Used" = a decoded config bit/arc only the cell can set.
DCMA: a routed arc into G_VPRXCLKI<6|7><0|1> (the DCM CLK0/CLK1 input, fixed conn, no other sink) marks it.
Cases whose config is bit-identical to the cell's absence are `undecidable()`, decided by rule claims
(provenance/proof_kinds.py); no record is made for them.
"""
import re
from pathlib import Path

_PIN = re.compile(r"^(?:S(\d+))?(?:E(\d+))?(?:N(\d+))?_?(J?\w+)$")
_cache = {}


def _tile_db(dbroot, family, ttype):
    """(enums {name: default}, [(dst, src)] fixed conns) of one tile type."""
    key = (str(dbroot), family, ttype)
    if key not in _cache:
        enums, fixed = {}, []
        p = Path(dbroot) / family / "tiledata" / ttype / "bits.db"
        for line in p.read_text().splitlines() if p.exists() else []:
            t = line.split()
            if line.startswith(".config_enum "):
                enums[t[1]] = t[2] if len(t) > 2 else ""
            elif line.startswith(".fixed_conn "):
                fixed.append((t[1], t[2]))
        _cache[key] = (enums, fixed)
    return _cache[key]


def _loc(wire):
    """'S1E2_JLSR0' -> (drow, dcol, 'JLSR0'); 'N1_X' -> (-1, 0, 'X'); wire name kept with prefix."""
    m = re.match(r"^(?:([SN])(\d+))?(?:E(\d+))?_?(.*)$", wire)
    dr = int(m.group(2) or 0) * (1 if m.group(1) == "S" else -1)
    return dr, int(m.group(3) or 0), m.group(4)


def _res(resolve, r, c, wire):
    try:
        return resolve(r, c, wire) if resolve else None
    except AssertionError:      # globalise: wire has no position in this tile
        return None


def _arcs_by_tile(pc):
    out = {}
    for (r, c, sink, src) in pc.arcs:
        out.setdefault((r, c), []).append((sink, src))
    return out


def _eclksync_in_tile(en, tenums, tarcs):
    """[(side, n, mode_bit_set, eclki_src)] of the ECLKSYNCA cells evidenced in one tile."""
    out = []
    for ename in sorted(tenums):
        m = re.match(r"^([TB])ECLKSYNC(\d)\.MODE$", ename)
        if not m:
            continue
        side, n = m.groups()
        mode = en.get(ename) == "ECLKSYNCA"
        eisrc = next((s for sk, s in tarcs if sk.endswith(f"ECLKI{n}")), None)
        # a bridge-fed ECLKI mux (JECLKBRG) is routed with or without the cell (ecs_sync == eclkbridgecs)
        if mode or (eisrc and "JINECK" in eisrc):
            out.append((side, n, mode, eisrc))
    return out


def pad_fed_sites(pc, dbroot, family="MachXO2"):
    """{(row, col, n)} of ECLKSYNC sites whose ECLKI mux is pad-fed (JINECK) with no MODE bit: cell or router pass-through."""
    arcs = _arcs_by_tile(pc)
    res = set()
    for (r, c), ttype in pc.tile_type.items():
        tenums, _fixed = _tile_db(dbroot, family, ttype)
        for _side, n, mode, src in _eclksync_in_tile(pc.enums.get((r, c), {}), tenums, arcs.get((r, c), [])):
            if not mode and src and "JINECK" in src:
                res.add((r, c, int(n)))
    return res


def pin_wires(pc, resolve, dbroot=None, family="MachXO2"):
    """{(row, col, wire): net} of Diamond pin wires a fixed conn ties to a decoded cell:
    - JSTOP<n>_ECLKSYNC <- CIB wire, for an ECLKSYNCA with its MODE bit set (STOP=1);
    - CLKI<n>_CLKDIV <- JECLKO<n>_ECLKSYNC, for a CLKDIVC with its DIV field decoded: the ECLK<n> bus net."""
    arcs = _arcs_by_tile(pc)
    out = {}
    for (r, c), ttype in pc.tile_type.items():
        en = pc.enums.get((r, c), {})
        tenums, fixed = _tile_db(dbroot, family, ttype)
        for side, n, mode, _s in _eclksync_in_tile(en, tenums, arcs.get((r, c), [])):
            pair = next(((d, s) for d, s in fixed if d.endswith(f"JSTOP{n}_ECLKSYNC")), None)
            if mode and pair:
                dd, dcc, w = _loc(pair[0])
                sr, sc, sw = _loc(pair[1])
                out[(r + dd, c + dcc, w)] = _res(resolve, r + sr, c + sc, sw)
        for side in "TB":
            for n in "01":
                d = next((d for d, _s in fixed if d.endswith(f"CLKI{n}_CLKDIV")), None)
                if d and en.get(f"{side}CLKDIV{n}.DIV") is not None:
                    dd, dcc, w = _loc(d)
                    out[(r + dd, c + dcc, w)] = _res(resolve, r, c, f"G_{side}ECLK{n}")
    return out


def eclk_bus_users(pc, dbroot, family="MachXO2"):
    """{(side, n)} of the edge-clock buses a gearing IOLOGIC ECLK pin reads (decoded ECLK mux arc, else its default)."""
    from lifters import machxo2_ioddr
    out = set()
    for (r, c), ttype in pc.tile_type.items():
        if not ttype.startswith("PIC_"):
            continue
        en = pc.enums.get((r, c), {})
        for L in "AC":
            if not machxo2_ioddr._gear_prim(en, L, ttype):
                continue
            src = next((s for (rr, cc, sk, s) in pc.arcs if (rr, cc, sk) == (r, c, f"ECLK{L}")),
                       None) or mux_default(dbroot, family, ttype, f"ECLK{L}")
            m = re.match(r"^G_([TB])ECLK(\d)$", src or "")
            if m:
                out.add((m.group(1), int(m.group(2))))
    # a DQSDLLC CLK mux arc also reads the bus: pad-fed CLK takes JCLK0 instead (13 coverage6 specimens, #212).
    # A decoded CLKDIV is no evidence: clkdivc_div2 (no cell) and dll_eclk (ECLKSYNCA) decode identically.
    for (r, c, sk, s_) in pc.arcs:
        m = re.search(r"DQSDLLCLK$", sk) and re.match(r"^G_([TB])ECLK(\d)$", s_)
        if m:
            out.add((m.group(1), int(m.group(2))))
    return out


def eclksync_sites(pc, dbroot, family="MachXO2"):
    """{(row, col, n)} of tiles where an ECLKSYNCA is evidenced strongly enough to cut its ECLKI -> ECLKO
    fixed pass-through: MODE bit set, or its ECLK bus feeds a gearing IOLOGIC.  A pad-fed ECLKI reaching only
    fabric (JQ) is bit-identical to a router pass-through without the cell (dp8kc_vnd_9 vs eclksynca)."""
    arcs = _arcs_by_tile(pc)
    users = eclk_bus_users(pc, dbroot, family)
    res = set()
    for (r, c), ttype in pc.tile_type.items():
        tenums, _fixed = _tile_db(dbroot, family, ttype)
        for side, n, mode, _s in _eclksync_in_tile(pc.enums.get((r, c), {}), tenums, arcs.get((r, c), [])):
            if mode or (side, int(n)) in users:
                res.add((r, c, int(n)))
    return res


_mux_default_cache = {}


def mux_default(dbroot, family, ttype, sink):
    """Bit-less (default) source of `.mux <sink>` in a tile type, or None."""
    key = (str(dbroot), family, ttype)
    if key not in _mux_default_cache:
        d, cur = {}, None
        p = Path(dbroot) / family / "tiledata" / ttype / "bits.db"
        for line in p.read_text().splitlines() if p.exists() else []:
            t = line.split()
            if line.startswith(".mux "):
                cur = t[1]
            elif not t:
                cur = None
            elif cur and len(t) == 2 and t[1] == "-" and cur not in d:
                d[cur] = t[0]
        _mux_default_cache[key] = d
    return _mux_default_cache[key].get(sink)


def cells(pc, resolve=None, dbroot=None, family="MachXO2", plls=()):
    """All clock-primitive records of the decoded design; `resolve(r, c, wire)` -> net or None."""
    res = []
    dcm_seen = {int(k[3]) for en in pc.enums.values() for k, v in en.items()
                if re.fullmatch(r"DCM\d\.MODE", k) and v == "DCMA"}
    arcs = _arcs_by_tile(pc)
    for (r, c), ttype in sorted(pc.tile_type.items()):
        en = pc.enums.get((r, c), {})
        tarcs = arcs.get((r, c), [])
        tenums, fixed = _tile_db(dbroot, family, ttype)
        # TSALL: MODE bit (F5B10) is set only when the pin is not constant 0
        if en.get("TSALL.MODE") == "TSALL":
            dst, src = next(((d, s) for d, s in fixed if d.endswith("_TSALL") and "TSALLI" in d), (None, None))
            net = None
            ploc = None
            if src:
                pdr, pdc, _pw = _loc(dst)
                ploc = (r + pdr, c + pdc)
                dr, dc, w = _loc(src)
                net = _res(resolve, r + dr, c + dc, w)
            v = en.get("TSALL.TSALL", "TSALL")
            res.append({"name": "TSALL", "prim": "TSALL", "params": {}, "pin_loc": ploc,
                        "pins": {"TSALL": {"dir": "in", "net": net,
                                           "const": None if net else (1 if v in ("1", "INV") else 0),
                                           "inv": bool(net) and v == "INV"}},
                        "not_lifted": []})
        # START: the only sink of the START clock pin is the CFG tile's JCLK0 mux
        for d, s in fixed:
            if d.endswith("_START") and "STARTCLK" in d:
                dr, dc, w = _loc(s)
                if dr == 0 and dc == 0 and any(sk == w for sk, _ in tarcs):
                    res.append({"name": "START", "prim": "START", "params": {},
                                "pins": {"STARTCLK": {"dir": "in", "net": _res(resolve, r, c, w)}},
                                "not_lifted": []})
        # DCC / DCM enable bits (CENTER4-type tile)
        for k, v in sorted(en.items()):
            m = re.match(r"^DC([CM])(\d)\.MODE$", k)
            if m and v in ("DCCA", "DCMA"):
                n = int(m.group(2))
                if m.group(1) == "C":
                    pins = {"CLKI": {"dir": "in", "net": _res(resolve, r, c, f"G_HPSX0{n}00")},
                            "CLKO": {"dir": "out", "net": _res(resolve, r, c, f"G_VPTX0{n}00")},
                            "CE": {"dir": "in", "net": None}}
                    nl = ["CE net: the DCC CE pin has no fixed conn in the device DB"]
                else:
                    pins = _dcm_pins(resolve, r, c, n)
                    nl = ["SEL not lifted (no CIB route to the SEL pin)"]
                res.append({"name": f"DC{m.group(1)}{n}", "prim": v, "params": {}, "pins": pins,
                            "not_lifted": nl})
        # DCM: G_VPRXCLKI<6|7><0|1> is fixed-wired to the DCM CLK0/CLK1 pin and feeds nothing else (CENTER_EBR_CIB)
        for sk, _s in tarcs:
            m = re.fullmatch(r"G_VPRXCLKI([67])[01]", sk)
            if m and int(m.group(1)) not in dcm_seen:
                n = int(m.group(1))
                dcm_seen.add(n)
                res.append({"name": f"DCM{n}", "prim": "DCMA", "params": {}, "pins": _dcm_pins(resolve, r, c, n),
                            "not_lifted": ["SEL not lifted (no CIB route to the SEL pin)"]})
        # ECLKSYNC: MODE bit (STOP driven) or an ECLK consumer wired to the cell's output
        for side, n, mode, eisrc in _eclksync_in_tile(en, tenums, tarcs):
            gw = f"G_{side}ECLK{n}"
            tile = (r, c)
            res.append({"name": f"{side}ECLKSYNC{n}", "prim": "ECLKSYNCA",
                        "params": {"STOP": "1" if mode else "0"},
                        "pins": {"ECLKI": {"dir": "in", "net": _res(resolve, *tile, eisrc) if eisrc else None},
                                 "STOP": {"dir": "in", "net": None},
                                 "ECLKO": {"dir": "out", "net": _res(resolve, r, c, gw)}},
                        "not_lifted": ([] if mode else
                                       ["STOP=0 assumed (MODE bit clear); cell implied by the routed ECLKI mux"])})
    res += _central(pc, resolve, arcs)
    res += _pll_side(pc, resolve, arcs, dbroot, family, plls)
    return res


def _dcm_pins(resolve, r, c, n):
    pins = {f"CLK{k}": {"dir": "in", "net": _res(resolve, r, c, f"G_VPRXCLKI{n}{k}")} for k in (0, 1)}
    pins["SEL"] = {"dir": "in", "net": None}
    pins["DCMOUT"] = {"dir": "out", "net": _res(resolve, r, c, f"G_DCMOUT{n}_DCM")}
    return pins


def _central(pc, resolve, arcs):
    """ECLKBRIDGECS: its output wire G_JECSOUT<n>_ECLKBRIDGECS is a source of a routed arc."""
    res = []
    for n in (0, 1):
        out = f"G_JECSOUT{n}_ECLKBRIDGECS"
        hits = [(r, c, sk) for (r, c, sk, s) in pc.arcs if s == out]
        if not hits:
            continue
        r, c, sink = hits[0]
        pins = {}
        for k in (0, 1):
            w = f"G_EBRG{n}CLK{k}"
            src = next((s for (rr, cc, sk, s) in pc.arcs if sk == w), None)
            tile = next(((rr, cc) for (rr, cc, sk, s) in pc.arcs if sk == w), (r, c))
            pins[f"CLK{k}"] = {"dir": "in", "net": _res(resolve, tile[0], tile[1], src) if src else None}
        pins["SEL"] = {"dir": "in", "net": None}
        pins["ECSOUT"] = {"dir": "out", "net": _res(resolve, r, c, sink)}
        res.append({"name": f"ECLKBRIDGECS{n}", "prim": "ECLKBRIDGECS", "params": {}, "pins": pins,
                    "not_lifted": ["SEL assumed constant 0 (no CIB route to the SEL pin)"]})
    return res


def _pll_side(pc, resolve, arcs, dbroot, family, plls):
    """PLLREFCS (REFCLK1 mux routed) and CLKFBBUFA (CLKFBBUF<n> is the source of a PLLCLKFB mux)."""
    res = []
    for (r, c), ttype in sorted(pc.tile_type.items()):
        tarcs = arcs.get((r, c), [])
        if "GPLL" in ttype and pc.enums.get((r, c), {}).get("MODE") == "EHXPLLJ":
            r1 = next((s for sk, s in tarcs if sk.endswith("REFCLK1")), None)
            r0 = next((s for sk, s in tarcs if sk.endswith("REFCLK0")), None)
            if r1 is not None:
                res.append({"name": f"R{r}C{c}_PLLREFCS", "prim": "PLLREFCS", "params": {},
                            "pins": {"CLK0": {"dir": "in", "net": _res(resolve, r, c, r0) if r0 else None},
                                     "CLK1": {"dir": "in", "net": _res(resolve, r, c, r1)},
                                     "SEL": {"dir": "in", "net": None},
                                     "PLLCSOUT": {"dir": "out", "net": next(
                                         ((x["pins"].get("CLKI") or {}).get("net") for x in plls
                                          if x["name"] == f"R{r}C{c}"), None)}},
                            "not_lifted": ["SEL assumed constant 0 (select not encoded in a bit)"]})
        for sk, s in tarcs:
            m = re.search(r"CLKFBBUF(\d)$", s)
            if m and "PLLCLKFB" in sk:
                dr, dc, _w = _loc(s)     # cell pin wires sit where the hop-prefixed source names them
                res.append({"name": f"CLKFBBUF{m.group(1)}", "prim": "CLKFBBUFA", "params": {},
                            "loc": (r + dr, c + dc),
                            "pins": {"A": {"dir": "in", "net": next(
                                         (p["pins"]["CLKOP"]["net"] for p in plls
                                          if p["pins"].get("CLKOP")), None)},
                                     "Z": {"dir": "out", "net": _res(resolve, r, c, sk)}},
                            "not_lifted": []})
    return res


# Oracle config -> why the bitstream cannot show the cell: claims rule|clkprim-* (provenance/proof_kinds.RULES), not code.
def undecidable(comp_type, config, pc, recs):
    """Reason string if an oracle `comp_type` cell with `config` leaves no bitstream footprint and a live rule claim says so, else None."""
    from provenance import proof_kinds
    V = proof_kinds.verdicts()
    prims = {r["prim"] for r in recs}
    rule = None
    if comp_type == "TSALL" and "TSALL=0" in config:
        rule = "clkprim-tsall-tied0"
    elif comp_type == "DCC" and "CE=1" in config:
        rule = "clkprim-dcc-ce1"
    elif comp_type == "ECLKSYNC" and "ECLKSYNCA" not in prims and "STOP=0" in config:
        rule = "clkprim-eclksync-bridge-stop0"
    return V.rule_reason(rule) if rule and V.rule(rule) else None
