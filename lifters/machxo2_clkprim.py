"""MachXO2 clock hard-IP primitives with no routed-net footprint (#204, #109).

Records {name, prim, params, pins, not_lifted} for TSALL, START, DCCA, DCMA, ECLKSYNCA,
ECLKBRIDGECS, PLLREFCS, CLKFBBUFA.  "Used" = a decoded config bit/arc only the cell can set.
Cases whose config is bit-identical to the cell's absence are listed by `undecidable()`;
no record is made for them (evidence: docs/lattice/machxo2/machxo2-diamond-oracle.md, "Round 3").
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


def cells(pc, resolve=None, dbroot=None, family="MachXO2", plls=()):
    """All clock-primitive records of the decoded design; `resolve(r, c, wire)` -> net or None."""
    res = []
    arcs = _arcs_by_tile(pc)
    for (r, c), ttype in sorted(pc.tile_type.items()):
        en = pc.enums.get((r, c), {})
        tarcs = arcs.get((r, c), [])
        tenums, fixed = _tile_db(dbroot, family, ttype)
        # TSALL: MODE bit (F5B10) is set only when the pin is not constant 0
        if en.get("TSALL.MODE") == "TSALL":
            src = next((s for d, s in fixed if d.endswith("_TSALL") and "TSALLI" in d), None)
            net = None
            if src:
                dr, dc, w = _loc(src)
                net = _res(resolve, r + dr, c + dc, w)
            v = en.get("TSALL.TSALL", "TSALL")
            res.append({"name": "TSALL", "prim": "TSALL", "params": {},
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
                    pins = {p: {"dir": "in", "net": None} for p in ("CLK0", "CLK1", "SEL")}
                    pins["DCMOUT"] = {"dir": "out", "net": None}
                    nl = ["pin nets not lifted; no specimen sets DCM MODE (db enum only)"]
                res.append({"name": f"DC{m.group(1)}{n}", "prim": v, "params": {}, "pins": pins,
                            "not_lifted": nl})
        # ECLKSYNC: MODE bit (STOP driven) or an ECLK consumer wired to the cell's output
        for ename in sorted(tenums):
            m = re.match(r"^([TB])ECLKSYNC(\d)\.MODE$", ename)
            if not m:
                continue
            side, n = m.groups()
            gw = f"G_{side}ECLK{n}"
            mode = en.get(ename) == "ECLKSYNCA"
            tile = (r, c)
            eisrc = next((s for sk, s in tarcs if sk.endswith(f"ECLKI{n}")), None)
            # a bridge-fed ECLKI mux (JECLKBRG) is routed with or without the cell (ecs_sync == eclkbridgecs)
            if not (mode or (eisrc and "JINECK" in eisrc)):
                continue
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
                                     "CLK1": {"dir": "in", "net": _res(resolve, r, c, r1) if r1 == r0 else None},
                                     "SEL": {"dir": "in", "net": None},
                                     "PLLCSOUT": {"dir": "out", "net": None}},
                            "not_lifted": ["SEL assumed constant 0 (select not encoded in a bit)"]})
        for sk, s in tarcs:
            m = re.search(r"CLKFBBUF(\d)$", s)
            if m and "PLLCLKFB" in sk:
                res.append({"name": f"CLKFBBUF{m.group(1)}", "prim": "CLKFBBUFA", "params": {},
                            "pins": {"A": {"dir": "in", "net": next(
                                         (p["pins"]["CLKOP"]["net"] for p in plls
                                          if p["pins"].get("CLKOP")), None)},
                                     "Z": {"dir": "out", "net": _res(resolve, r, c, sk)}},
                            "not_lifted": []})
    return res


# Oracle config -> why the bitstream cannot show the cell (each case is bit-identical to absence).
def undecidable(comp_type, config, pc, recs):
    """Reason string if an oracle `comp_type` cell with `config` leaves no bitstream footprint, else None."""
    prims = {r["prim"] for r in recs}
    if comp_type == "TSALL" and "TSALL=0" in config:
        return "TSALL tied 0: TSALL.MODE stays NONE (F5B10 clear), same bits as no cell"
    if comp_type == "DCC" and "CE=1" in config:
        return "DCCA CE=1: DCC<n>.MODE stays NONE, same bits as a promoted global clock with no cell"
    if comp_type == "DCM" and "SEL=0" in config:
        return "DCMA SEL=0: DCM<n>.MODE stays NONE, same bits as the CLK0 net alone"
    if comp_type == "ECLKSYNC" and "ECLKSYNCA" not in prims and "STOP=0" in config:
        return "ECLKSYNCA fed by ECLKBRIDGECS, STOP=0: no MODE bit, no ECLKI mux arc; ecs_sync == eclkbridgecs bit-for-bit"
    return None
