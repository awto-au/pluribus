"""MachXO2 config-block primitives (OSCH, PCNTR, SEDFA/SEDFB, JTAGF) -> hard_ip records (#204).

Their parameters live in the CFG0-3 / PIC_T_DUMMY_OSC tile enums.  The decode (.config) prints an
enum only when it differs from the bits.db default (prjtrellis convention), so an absent enum IS the
default option: every option's bits are unset.  Fields are read as "decoded value, else bits.db default".
Pin nets come from the config tile's `.fixed_conn` lines (primitive pin <-> fabric wire, hop-prefixed
relative to the tile), resolved to the net on that fabric wire; no routing arc names these pins (#206).
Dedicated pads (JTAG TCK/TMS/TDI/TDO), EFB-internal (PCNTR CFGWAKE/CFGSTDBY) and OSCH->SED STDBY wiring
have no fabric wire and are reported in `not_lifted`.
"""
import json
import os
import re
from pathlib import Path

TILES = ("CFG0", "CFG1", "CFG2", "CFG3", "PIC_T_DUMMY_OSC")
_DEF = {}
_FIX = {}
# prim -> (tile type holding its fixed_conns, bits.db suffix, (in pins), (out pins)); ports = Diamond fuzz instances
_PINS = {
    "OSCH": ("CIB_CFG0", "OSC", ("STDBY",), ("OSC", "SEDSTDBY")),
    "PCNTR": ("CIB_CFG0", "PCNTR", ("CLK", "USERTIMEOUT", "USERSTDBY", "CLRFLAG", "CFGWAKE", "CFGSTDBY"),
              ("STDBY", "STOP", "SFLAG")),
    "SEDFA": ("CFG3", "SED", ("SEDSTDBY", "SEDENABLE", "SEDSTART", "SEDFRCERR"),
              ("SEDERR", "SEDDONE", "SEDINPROG", "SEDCLKOUT")),
    "SEDFB": ("CFG3", "SED", (), ("SEDERR", "SEDDONE", "SEDINPROG", "SEDCLKOUT")),
    "JTAGF": ("CFG0", "JTAG", ("TCK", "TMS", "TDI", "JTDO1", "JTDO2"),
              ("TDO", "JTCK", "JTDI", "JSHIFT", "JUPDATE", "JRSTN", "JCE1", "JCE2", "JRTI1", "JRTI2")),
}
_HOP = re.compile(r"^(?:G_|(?:[NSEW]\d+)+_)?")
# Routes Diamond uses that the tile DB lacks: PCNTR.CLK <- PCNTRCLK <- JCIBCLK <- CFG3 JCLK1 (JCIBCLK has no
# routing-graph wire).  Oracle: pcntr_* ncd nets, 37/37 specimens carry exactly R1C7_JCLK1 + R1C4_{JCIBCLK,PCNTRCLK} (#206).
_EXTRA = {("PCNTR", "CLK"): "E3_JCLK1"}
_INTERNAL_END = ("_EFB", "_OSC", "_SED", "_PCNTR", "_JTAG")


def enum_defaults(dbroot, family="MachXO2"):
    """{'OSCH.NOM_FREQ': '2.08', ...} bits.db default option of every config-block enum (blank default dropped)."""
    key = (str(dbroot), family)
    if key not in _DEF:
        out = {}
        for t in TILES:
            p = Path(dbroot) / family / "tiledata" / t / "bits.db"
            if not p.exists():
                continue
            for ln in p.read_text().splitlines():
                m = re.match(r"^\.config_enum (\S+)(?: (\S+))?$", ln)
                if m and m.group(2):
                    out.setdefault(m.group(1), m.group(2))
        _DEF[key] = out
    return _DEF[key]


def decoded_enums(pc):
    """{'PCNTR.TIMEOUT': 'BYPASS', ...} all decoded enums of the config-block primitives, any tile."""
    out = {}
    for en in pc.enums.values():
        for k, v in en.items():
            if k.split(".", 1)[0] in ("OSCH", "PCNTR", "SED", "JTAG"):
                out[k] = v
    return out


def value(have, dflt, key):
    return have.get(key, dflt.get(key))


def fixed_pins(dbroot, ttype, suffix, family="MachXO2"):
    """{pin: [(dir, fabric wire)]} from `.fixed_conn dst src` lines of one tile type touching `*_<suffix>`.

    dir is the primitive pin's direction (primitive = src column -> "out").  Wires with a device-size
    prefix (pads) or ending in another primitive's suffix (internal wiring) are dropped.
    """
    key = (str(dbroot), family, ttype, suffix)
    if key in _FIX:
        return _FIX[key]
    out = {}
    p = Path(dbroot) / family / "tiledata" / ttype / "bits.db"
    for ln in p.read_text().splitlines() if p.exists() else []:
        t = ln.split()
        if len(t) != 3 or t[0] != ".fixed_conn":
            continue
        dst, src = t[1], t[2]
        for prim_end, other, d in ((src, dst, "out"), (dst, src, "in")):
            if not prim_end.endswith("_" + suffix) or other.endswith(_INTERNAL_END) or re.match(r"^\d+_", other):
                continue
            pin = _HOP.sub("", prim_end[: -len(suffix) - 1], count=1)
            pin = pin[1:] if pin.startswith("J") else pin      # bits.db J-prefix = joint node
            out.setdefault(pin, []).append((d, other))
    _FIX[key] = out
    return out


def tile_loc(pc, ttype):
    """(row, col) of a CFG0-3 / CIB_CFG0-3 tile.  The decode lists only tiles with set bits, so an unlisted
    one is placed from any listed sibling: CFG<n> at (0, k+n), CIB_CFG<n> at (1, k+n)."""
    for (r, c), t in pc.tile_type.items():
        m = re.fullmatch(r"(CIB_)?CFG(\d)", t)
        if m:
            k = c - int(m.group(2))
            want = re.fullmatch(r"(CIB_)?CFG(\d)", ttype)
            return (1 if want.group(1) else 0, k + int(want.group(2)))
    return None


def _pin_nets(prim, pc, resolve, dbroot, family):
    """({pin: {dir, net}}, [not_lifted]) for one primitive."""
    ttype, suffix, ins, outs = _PINS[prim]
    loc = tile_loc(pc, ttype)
    fx = fixed_pins(dbroot, ttype, suffix, family)
    pins, nl = {}, []
    for port, d in [(p, "in") for p in ins] + [(p, "out") for p in outs]:
        cand = [_EXTRA[(prim, port)]] if (prim, port) in _EXTRA else [w for dd, w in fx.get(port, []) if dd == d]
        net = None
        if loc and resolve:
            seen = []
            for w in cand:
                try:
                    n = resolve(loc[0], loc[1], w)
                except AssertionError:      # wire has no position in this tile
                    n = None
                if n and n not in seen:
                    seen.append(n)
            net = seen[0] if seen else None
            if len(seen) > 1:
                nl.append(f"{port}: fabric wires resolve to {len(seen)} distinct nets, first kept")
        if not cand:
            nl.append(f"{port}: no fabric wire (dedicated pad / EFB- or SED-internal)")
        pins[port] = {"dir": d, "net": net}
    return pins, nl


# SYSCONFIG port enable -> sysCONFIG pad functions Diamond marks PERSISTENT=ON (oracle: 32 designs, SLAVE 31/32/48/49,
# MASTER 27/31/32/49 = MCLK SO SN SI / CSSPIN); the I2C port marks none in the oracle.
_PORT_PADS = {"SLAVE_SPI_PORT": {"MCLK", "SO", "SI", "SN"}, "MASTER_SPI_PORT": {"MCLK", "SO", "SI", "CSSPIN"}}


def persistent_pads(pc):
    """Pad functions (SYSCONFIG_PIN_<f>) kept by an enabled SYSCONFIG port: PERSISTENT=ON in Diamond."""
    out = set()
    for en in pc.enums.values():
        for port, pads in _PORT_PADS.items():
            if en.get(f"SYSCONFIG.{port}") == "ENABLE":
                out |= pads
    return out


_IODB_FN = {}


def pad_function(dbroot, device, r, c, letter):
    """sysCONFIG pad function ('MCLK', 'SO', 'SI', 'SN', 'CSSPIN') of the pad at (row, col, letter), else None (iodb pio_metadata)."""
    if (dbroot, device) not in _IODB_FN:
        with open(os.path.join(dbroot, "MachXO2", device, "iodb.json")) as fh:
            md = json.load(fh)["pio_metadata"]
        _IODB_FN[dbroot, device] = {(m["row"], m["col"], m["pio"]): m["function"].split("/")[0]
                                    for m in md if m.get("function")}
    return _IODB_FN[dbroot, device].get((r, c, letter))


def config_pad_dir(pc, dbroot, device, rc, base_type):
    """Direction of a pad owned by an enabled sysCONFIG port, else None (#241).

    Bits: BASE_TYPE FAILSAFE_RCV (F4B39/F5B39 alone, no standard bits) + the CFG1 SPI port enable on that pad's function.
    The port drives the pad both ways, which Diamond names BIDIR.
    """
    if base_type != "FAILSAFE_RCV":
        return None
    return "BIDIR" if pad_function(dbroot, device, *rc) in persistent_pads(pc) else None


def cells(pc, dbroot, family="MachXO2", resolve=None):
    """[{name, prim, params, pins, not_lifted}] one per instantiated primitive found in the decode.

    `resolve(r, c, wire)` -> net lifts the pin nets; without it (or a pc lacking tile_type) pins stay empty.
    """
    have, dflt = decoded_enums(pc), enum_defaults(dbroot, family)
    v = lambda k: value(have, dflt, k)
    res = []
    if v("OSCH.MODE") == "OSCH":
        res.append({"name": "OSCH_INST", "prim": "OSCH", "params": {"NOM_FREQ": v("OSCH.NOM_FREQ")},
                    "pins": {}, "not_lifted": []})
    if any(k.startswith("PCNTR.") for k in have):
        res.append({"name": "PCNTR_INST", "prim": "PCNTR",
                    "params": {p: v(f"PCNTR.{p}") for p in ("STDBYOPT", "TIMEOUT", "WAKEUP", "POROFF", "BGOFF")
                               if v(f"PCNTR.{p}") is not None},
                    "pins": {}, "not_lifted": []})
    sed = v("SED.MODE")
    if sed == "SEDFA":
        res.append({"name": "SED_INST", "prim": "SEDFA",
                    "params": {"SED_CLK_FREQ": v("SED.CLK_FREQ"), "CHECKALWAYS": v("SED.CHECKALWAYS")},
                    "pins": {}, "not_lifted": []})
    elif sed == "SEDFB":
        res.append({"name": "SED_INST", "prim": "SEDFB", "params": {}, "pins": {}, "not_lifted": []})
    # a JTAGF with ER1 and ER2 both DISABLED leaves no bit: not detectable
    if "JTAG.ER1" in have or "JTAG.ER2" in have:
        res.append({"name": "JTAG_INST", "prim": "JTAGF",
                    "params": {"ER1": v("JTAG.ER1"), "ER2": v("JTAG.ER2")}, "pins": {}, "not_lifted": []})
    if resolve and getattr(pc, "tile_type", None):
        for r_ in res:
            r_["pins"], r_["not_lifted"] = _pin_nets(r_["prim"], pc, resolve, dbroot, family)
    return res
