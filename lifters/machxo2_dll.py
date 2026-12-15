"""MachXO2 DQSDLLC / DLLDELC hard IP (#212).

Records {name, prim, params, pins, not_lifted}; name = Diamond site (BDQSDLL, TDQSDLL, BDLLDEL1, ...).
- DQSDLLC "used" = `<S>DQSDLL.MODE` DQSDLLC.  GSR / LOCK_SENSITIVITY / FORCE_MAX_DELAY are enums.
- DLLDELC "used" = DEL_ADJ MINUS, a non-zero DEL_VAL word, or its DLLDEL<n> clock wire is a routed arc source.
- Fixed conns come from the tile bits.db: DQSDEL joins `JDQSDEL<n>_DLLDEL` to `JDQSDEL_DQSDLL` (device-prefixed names).
Coordinates are graph (pc) coordinates.  Not in the bitstream: FIN, and the DEL_VAL / DEL_ADJ / GSR source
parameters (Diamond's ncd carries DEL_VAL=8 DEL_ADJ=MINUS GSR=DISABLED for every source value; #212).
"""
import re

from lifters import machxo2_clkprim as K

# DEL_VAL word -> Diamond DEL_VAL: only the one value Diamond ever emits (15/15 coverage6 specimens)
DEL_VAL_WORDS = {"1111000": "8"}
_DEL_ADJ = re.compile(r"^([BTL])DLLDEL(\d)\.DEL_ADJ$")
_DLL = re.compile(r"^([BTL])DQSDLL\.MODE$")
_DQ_IN = (("RST", r"_JRST_DQSDLL$"), ("UDDCNTLN", r"_JUDDCNTLN_DQSDLL$"),
         ("FREEZE", r"_JFREEZE_DQSDLL$"), ("CLK", r"_CLK_DQSDLL$"))


def _prefix_ok(src, device):
    """Fixed-conn names carry a device-size prefix ('1200_N1W11_...') for size-specific hops."""
    m = re.match(r"^(\d+)_", src)
    return m is None or m.group(1) == device.rsplit("-", 1)[-1]


def _lifted_dqsdll(pc, dbroot, family):
    """[(r, c, side, enums, fixed)] of used DQSDLLC cells."""
    out = []
    for (r, c), tt in sorted(pc.tile_type.items()):
        if "DQSDLL" not in tt:
            continue
        en = pc.enums.get((r, c), {})
        for k, v in en.items():
            m = _DLL.match(k)
            if m and v == "DQSDLLC":
                out.append((r, c, m.group(1), en, K._tile_db(dbroot, family, tt)[1]))
    return out


def _lifted_dlldel(pc, dbroot, family):
    """[(r, c, side, n, enums, fixed)] of used DLLDELC cells."""
    out = []
    for (r, c), tt in sorted(pc.tile_type.items()):
        tenums, fixed = K._tile_db(dbroot, family, tt)
        en = pc.enums.get((r, c), {})
        for name in tenums:
            m = _DEL_ADJ.match(name)
            if not m:
                continue
            side, n = m.group(1), m.group(2)
            word = pc.words.get((r, c), {}).get(f"{side}DLLDEL{n}.DEL_VAL", "0000000")
            routed = any(re.search(rf"(?:^|_)DLLDEL{n}$", s) for (rr, cc, _k, s) in pc.arcs if (rr, cc) == (r, c))
            if en.get(name) == "MINUS" or set(word) != {"0"} or routed:
                out.append((r, c, side, n, en, fixed))
    return out


def _dqsdel_src(fixed, n, device):
    return next((s for d, s in fixed if re.search(rf"(?:^|_)JDQSDEL{n}_DLLDEL$", d)
                 and s.endswith("JDQSDEL_DQSDLL") and _prefix_ok(s, device)), None)


def apply(lift, dsu, pc, dbroot, family="MachXO2"):
    """Union each used DLLDEL's DQSDEL pin with the used DQSDLL it is hard-wired to; returns the DQSDEL keys
    (the caller names them: a DQSDEL net with no logic consumer is otherwise anonymous)."""
    dq = set()
    for (r, c, _side, _en, fixed) in _lifted_dqsdll(pc, dbroot, family):
        dw = next((s for d, s in fixed if s.endswith("JDQSDEL_DQSDLL") and _prefix_ok(d, lift.device)), None)
        k = lift.gkey(r, c, dw) if dw else None
        if k is not None:
            dq.add(k)
    keys = []
    for (r, c, _side, n, _en, fixed) in _lifted_dlldel(pc, dbroot, family):
        pair = next(((d, s) for d, s in fixed if re.search(rf"(?:^|_)JDQSDEL{n}_DLLDEL$", d)
                     and s.endswith("JDQSDEL_DQSDLL") and _prefix_ok(s, lift.device)), None)
        if pair is None:
            continue
        kd, ks = lift.gkey(r, c, pair[0]), lift.gkey(r, c, pair[1])
        if kd is not None and ks is not None and ks in dq:
            dsu.union(kd, ks)
            keys.append(kd)
    return keys


def _src(fixed, dst_re):
    return next((s for d, s in fixed if re.search(dst_re, d)), None)


def _dst(fixed, src_re):
    return next((d for d, s in fixed if re.search(src_re, s)), None)


def _hop(wire):
    """'1200_N1W11_JX' / 'W1_JX' / 'N1_JX' -> (drow, dcol, 'JX'): graph offsets of the tile the wire sits in."""
    m = re.match(r"^(?:\d+_)?(?:([NS])(\d+))?(?:([EW])(\d+))?_?(.*)$", wire)
    dr = int(m.group(2) or 0) * (1 if m.group(1) == "S" else -1)
    dc = int(m.group(4) or 0) * (1 if m.group(3) == "E" else -1)
    return dr, dc, m.group(5)


def cells(pc, resolve, dbroot, device="LCMXO2-1200", family="MachXO2", pad_net=None):
    """All DQSDLLC / DLLDELC records; `resolve(r, c, wire)` -> net or None; `pad_net(r, c, letter)` -> net."""
    import db_overrides
    res = []
    for (r, c, side, en, fixed) in _lifted_dqsdll(pc, dbroot, family):
        pre = f"{side}DQSDLL."
        pins = {}
        for pin, rx in _DQ_IN:
            w = _src(fixed, rx)
            pins[pin] = {"dir": "in", "net": K._res(resolve, r, c, w) if w else None, "wire": w}
        lw = _dst(fixed, r"_JLOCK_DQSDLL$")
        pins["LOCK"] = {"dir": "out", "net": K._res(resolve, r, c, lw) if lw else None, "wire": lw}
        dw = next((s for d, s in fixed if s.endswith("JDQSDEL_DQSDLL") and _prefix_ok(d, device)), None)
        pins["DQSDEL"] = {"dir": "out", "net": K._res(resolve, r, c, dw) if dw else None, "wire": dw}
        res.append({"name": f"{side}DQSDLL", "prim": "DQSDLLC",
                    "params": {"GSR": en.get(pre + "GSR"), "LOCK_SENSITIVITY": en.get(pre + "LOCK_SENSITIVITY", "LOW"),
                               "FORCE_MAX_DELAY": en.get(pre + "FORCE_MAX_DELAY")},
                    "pins": pins, "loc": (r, c), "fixed": fixed,
                    "not_lifted": ["FIN, DEL_VAL, DEL_ADJ: not in the bitstream"]})
    pads = db_overrides.DLLDEL_CLKI_PADS.get(device, {})
    for (r, c, side, n, en, fixed) in _lifted_dlldel(pc, dbroot, family):
        word = pc.words.get((r, c), {}).get(f"{side}DLLDEL{n}.DEL_VAL", "0000000")
        pad = pads.get((r, c, int(n)))
        ddst = next((d for d, s in fixed if re.search(rf"(?:^|_)JDQSDEL{n}_DLLDEL$", d)
                     and s.endswith("JDQSDEL_DQSDLL") and _prefix_ok(s, device)), None)
        cdst = _dst(fixed, rf"(?:^|_)CLKO{n}_DLLDEL$")
        res.append({"name": f"{side}DLLDEL{n}", "prim": "DLLDELC",
                    "params": {"DEL_ADJ": en.get(f"{side}DLLDEL{n}.DEL_ADJ", "PLUS"),
                               "DEL_VAL": DEL_VAL_WORDS.get(word)},
                    "pins": {"CLKI": {"dir": "in", "net": pad_net(*pad) if pad and pad_net else None, "pad": pad},
                             "DQSDEL": {"dir": "in", "net": K._res(resolve, r, c, ddst) if ddst else None},
                             "CLKO": {"dir": "out", "net": K._res(resolve, r, c, cdst) if cdst else None}},
                    "loc": (r, c), "n": int(n), "fixed": fixed,
                    "not_lifted": ([] if pad else ["CLKI pad unknown for this DLLDEL site (db_overrides.DLLDEL_CLKI_PADS)"])
                    + ([] if word in DEL_VAL_WORDS else [f"DEL_VAL word {word}: no Diamond value known"])})
    return res


def pin_wires(pc, resolve, dbroot, device="LCMXO2-1200", family="MachXO2", pad_net=None):
    """{(r, c, wire): net} of Diamond pin wires the fixed conns tie to a lifted cell, plus
    {(r, c, 'JCLKI<n>_DLLDEL'): (pad row, col, letter, net)} for the hard-wired DLLDEL clock pads (key 'clki')."""
    out, clki = {}, {}
    for rec in cells(pc, resolve, dbroot, device, family, pad_net):
        r, c = rec["loc"]
        fixed = rec["fixed"]
        if rec["prim"] == "DQSDLLC":
            for pin, rx in _DQ_IN:
                for d, s in fixed:
                    if re.search(rx, d):
                        dr, dc, w = _hop(d)
                        out[(r + dr, c + dc, w)] = rec["pins"][pin]["net"]
            for d, s in fixed:
                if re.search(r"_JLOCK_DQSDLL$", s):
                    dr, dc, w = _hop(s)
                    out[(r + dr, c + dc, w)] = rec["pins"]["LOCK"]["net"]
            # db lists JCLK0 <- JDQSDLLSCLK (fixed conn dst=JCLK0): SCLK pin carries the CLK net
            for d, s in fixed:
                if s.endswith("JDQSDLLSCLK"):
                    dr, dc, w = _hop(s)
                    out[(r + dr, c + dc, w)] = rec["pins"]["CLK"]["net"]
        else:
            n = rec["n"]
            for d, s in fixed:
                if re.search(rf"(?:^|_)CLKO{n}_DLLDEL$", s):
                    dr, dc, w = _hop(s)
                    out[(r + dr, c + dc, w)] = rec["pins"]["CLKO"]["net"]
            out[(r, c, f"JDQSDEL{n}_DLLDEL")] = rec["pins"]["DQSDEL"]["net"]
            pad = rec["pins"]["CLKI"]["pad"]
            if pad:
                clki[(r, c, f"JCLKI{n}_DLLDEL")] = (*pad, rec["pins"]["CLKI"]["net"])
    return out, clki
