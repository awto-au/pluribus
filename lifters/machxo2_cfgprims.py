"""MachXO2 config-block primitives (OSCH, PCNTR, SEDFA/SEDFB, JTAGF) -> hard_ip records (#204).

Their parameters live in the CFG0-3 / PIC_T_DUMMY_OSC tile enums.  The decode (.config) prints an
enum only when it differs from the bits.db default (prjtrellis convention), so an absent enum IS the
default option: every option's bits are unset.  Fields are read as "decoded value, else bits.db default".
Pin nets are not lifted (config-only record).
"""
import re
from pathlib import Path

TILES = ("CFG0", "CFG1", "CFG2", "CFG3", "PIC_T_DUMMY_OSC")
_DEF = {}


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


def cells(pc, dbroot, family="MachXO2"):
    """[{name, prim, params, pins, not_lifted}] one per instantiated primitive found in the decode."""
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
    return res
