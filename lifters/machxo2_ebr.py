"""MachXO2 EBR -> vendor primitive record (DP8KC / PDPW8KC), issue #127.

Pin wiring comes from the device DB (`.fixed_conn` of the EBR0 tile: primitive pin <-> CIB
J-wire, `E1_`/`E2_` prefixes = the EBR1/EBR2 tile one/two columns right); parameters from the
decoded EBR1/EBR2 tile config.  Anything the decode cannot place is returned in `not_lifted`,
never guessed.
"""
import re
from pathlib import Path

_FLAG_PINS = {"AE", "AF", "EF", "FF"}      # FIFO8KB flag outputs (pins only; FIFO params not lifted)
_OFF = {"": 0, "E1_": 1, "E2_": 2}
_WIRE = re.compile(r"^(E1_|E2_)?(J\w+)$")
_INV_MUX = {"RSTA": "EBR.RSTAMUX", "RSTB": "EBR.RSTBMUX", "WEA": "EBR.WEAMUX", "WEB": "EBR.WEBMUX"}
_CONST_MUX = {"ADA0": "EBR.ADA0MUX", "ADA1": "EBR.ADA1MUX", "ADB0": "EBR.ADB0MUX"}
# CE pins: <pin>MUX lives in the CIB tile that carries the pin's wire; an unrouted wire reads 1, INV makes it 0
_CE_PINS = {"CEA", "CEB", "OCEA", "OCEB"}
# RST/WE: <pin>MUX in the EBR1 tile; an unrouted wire reads 0, INV makes it 1.  CS pins: tie is folded into
# CSDECODE (not separable); DI/AD (no mux): unrouted = 0.  Pair proofs: tests/baselines/machxo2_tie_twin_proofs.json
_ZERO_PINS = re.compile(r"^(DI[AB]\d+|AD[AB]\d+|RST[AB]|WE[AB])$")

_cache = {}


def pdpw_pin(pin):
    """DP8KC hardware pin (A = write, B = read) -> PDPW8KC port name, or None if fixed in the wrapper."""
    m = re.fullmatch(r"(DI|AD)([AB])(\d+)", pin)
    if m:
        kind, side, i = m.group(1), m.group(2), int(m.group(3))
        if kind == "DI":
            return f"DI{i + (0 if side == 'A' else 9)}"
        if side == "A":
            return {0: "BE0", 1: "BE1"}.get(i) or (f"ADW{i - 4}" if i >= 4 else None)
        return f"ADR{i}"
    m = re.fullmatch(r"DO([AB])(\d+)", pin)
    if m:
        return f"DO{int(m.group(2)) + (9 if m.group(1) == 'A' else 0)}"
    return {"CEA": "CEW", "CLKA": "CLKW", "CSA0": "CSW0", "CSA1": "CSW1", "CSA2": "CSW2",
            "CEB": "CER", "OCEB": "OCER", "CLKB": "CLKR", "CSB0": "CSR0", "CSB1": "CSR1",
            "CSB2": "CSR2", "RSTB": "RST"}.get(pin)


def sp_pin(pin):
    """DP8KC hardware pin -> SP8KC port name (single port = the A side), None for B-side pins."""
    m = re.fullmatch(r"(DI|AD|DO|CS)A(\d+)", pin)
    if m:
        return f"{m.group(1)}{m.group(2)}"
    m = re.fullmatch(r"(CE|OCE|WE|RST|CLK)A", pin)
    return m.group(1) if m else None


def prim_pin_map(mode):
    """{vendor primitive pin: DP8KC hardware pin} for a Diamond EBR MODE (DP8KC identity); FIFO8KB unmapped."""
    names = {"PDPW8KC": pdpw_pin, "SP8KC": sp_pin}.get(mode)
    if names is None:
        return {}
    hw = [f"{k}{s}{i}" for k in ("DI", "AD", "DO") for s in "AB" for i in range(13)]
    hw += [f"{k}{s}{i}" for k in ("CS",) for s in "AB" for i in range(3)]
    hw += [f"{k}{s}" for k in ("CE", "OCE", "WE", "RST", "CLK") for s in "AB"]
    return {names(h): h for h in hw if names(h)}


def pin_table(dbroot, family, tiletype):
    """({input pin: (col offset, wire)}, {output pin: (col offset, wire)}) from bits.db."""
    key = (str(dbroot), family, tiletype)
    if key in _cache:
        return _cache[key]
    ins, outs = {}, {}
    p = Path(dbroot) / family / "tiledata" / tiletype / "bits.db"
    for line in p.read_text().splitlines():
        if not line.startswith(".fixed_conn "):
            continue
        dst, src = line.split()[1:3]
        if dst.endswith("_EBR"):                       # primitive input pin <- CIB wire
            pin = dst[1:-4]
            m = _WIRE.match(src)
            if pin in _FLAG_PINS:       # db lists flag outputs as dst=pin: the CIB wire is still the sink
                outs[pin] = (_OFF[m.group(1) or ""], m.group(2))
                continue
            ins[pin] = (_OFF[m.group(1) or ""], m.group(2))
        elif src.endswith("_EBR"):                     # CIB wire <- primitive output pin
            pin = src[1:-4]
            m = _WIRE.match(dst)
            outs[pin] = (_OFF[m.group(1) or ""], m.group(2))
    _cache[key] = (ins, outs)
    return ins, outs


def _en(tiles, name, default):
    for t in tiles:
        if name in t:
            return t[name]
    return default


def decode_params(en1, en2, wd1, en0):
    """Primitive parameters from the three tiles of one EBR.  -> (kind, params, not_lifted)."""
    nl = []
    if en1.get("EBR.MODE") == "FIFO8KB":
        return "FIFO8KB", {}, ["EBR.MODE FIFO8KB (FIFO mode is not lifted)"]
    wr = int(en1.get("EBR.PDPW8KC.DATA_WIDTH_R", "9"))
    wb = int(en1.get("EBR.DP8KC.DATA_WIDTH_B", "9"))
    wa = 18 if en1.get("EBR.FIFO8KB.DATA_WIDTH_W") == "18" else int(en2.get("EBR.DP8KC.DATA_WIDTH_A", "9"))
    pdpw = wa == 18 or wr == 18
    if pdpw and wa not in (18, 1, 2, 4, 9):
        nl.append(f"write width {wa}")
    # decoded word is bit-reversed vs the Diamond string (corpus: "0b100" -> word 001)
    cs = lambda k: "0b" + wd1.get(f"EBR.CSDECODE_{k}", "111")[::-1]
    regs = (en1.get("EBR.REGMODE_A", "NOREG"), en1.get("EBR.REGMODE_B", "NOREG"))
    common = {
        "GSR": en1.get("EBR.GSR", "ENABLED"),
        "RESETMODE": en1.get("EBR.RESETMODE", "SYNC"),
        "ASYNC_RESET_RELEASE": en1.get("EBR.ASYNC_RESET_RELEASE", "SYNC"),
    }
    if pdpw:
        if regs[0] != regs[1]:
            nl.append(f"PDPW8KC has one REGMODE but A={regs[0]} B={regs[1]}")
        p = {"DATA_WIDTH_W": wa, "DATA_WIDTH_R": wr, "REGMODE": regs[1],
             "CSDECODE_W": cs("A"), "CSDECODE_R": cs("B"), **common}
        return "PDPW8KC", p, nl
    # EBR0 holds the per-port WRITEMODE; EBR1 F1B3 is shared by A/B, not a WRITEMODE source
    wm = lambda k: en0.get(f"EBR.DP8KC.WRITEMODE_{k}", "NORMAL")
    p = {"DATA_WIDTH_A": wa, "DATA_WIDTH_B": wb, "REGMODE_A": regs[0], "REGMODE_B": regs[1],
         "CSDECODE_A": cs("A"), "CSDECODE_B": cs("B"),
         "WRITEMODE_A": wm("A"), "WRITEMODE_B": wm("B"), **common}
    return "DP8KC", p, nl


def initvals(words):
    """INITVAL_00..1F hex strings from the 1024 physical 9-bit words.

    Layout from the vendor model DP8KC.v: v_MEM[9*k+i] = bit i of word k;
    v_MEM[18*j+i'] = init_value[20*j+i'] (i' < 18, j < 512); INITVAL_n = init_value[320n +: 320].
    """
    bits = 0
    for k, w in enumerate(words):
        bits |= (w & 0x1FF) << (9 * k)
    init = 0
    for j in range(512):
        init |= ((bits >> (18 * j)) & 0x3FFFF) << (20 * j)
    return {f"INITVAL_{n:02X}": "0x%080X" % ((init >> (320 * n)) & ((1 << 320) - 1))
            for n in range(32)}


def blocks(pc, lift, resolve, dbroot, family="MachXO2"):
    """One record per EBR1 tile: {block, wid, prim, params, not_lifted, pins}.

    pins: {primitive pin: {"dir": "in"|"out", "net": name|None, "inv": bool, "const": 0|1|None}}
    `resolve(row, col, wire)` -> net name or None.
    """
    rc_to_name = {rc: name for name, rc in lift.tile_rc.items()}
    out = []
    for (r, c1), ttype in sorted(pc.tile_type.items()):
        if not ttype.startswith("EBR1"):
            continue
        c0 = c1 - 1
        n0 = rc_to_name.get((r, c0), "")
        t0 = n0.split(":")[-1]
        if not t0.startswith("EBR0"):
            out.append({"block": f"R{r}C{c1}", "prim": None, "params": {}, "pins": {},
                        "not_lifted": [f"no EBR0 tile at R{r}C{c0} ({t0!r})"]})
            continue
        ins, outs = pin_table(dbroot, family, t0)
        en0, en1, en2 = (pc.enums.get((r, c1 + d), {}) for d in (-1, 0, 1))
        wd1 = pc.words.get((r, c1), {})
        kind, params, nl = decode_params(en1, en2, wd1, en0)
        pins = {}
        for pin, (off, wire) in {**ins}.items():
            net = resolve(r, c0 + off, wire)
            inv = en1.get(_INV_MUX.get(pin, ""), "") == "INV"
            const = None
            mux = _CONST_MUX.get(pin)
            if mux:
                v = en1.get(mux, f"{pin}")
                if v in ("0", "1"):
                    const, net = int(v), None
                elif v == "INV":
                    inv = True
            elif pin in _CE_PINS:
                # FIFO8KB: ORE feeds OCEA and OCEB through one wire, both muxes sit in OCEB's CIB tile (f_ore1 twin)
                moff = ins["OCEB"][0] if kind == "FIFO8KB" and pin in ("OCEA", "OCEB") and "OCEB" in ins else off
                inv = pc.enums.get((r, c0 + moff), {}).get(f"EBR.{pin}MUX", pin) == "INV"
                if net is None:
                    const, inv = int(not inv), False
            if const is None and net is None and _ZERO_PINS.match(pin):
                if not inv:
                    const = 0               # unrouted reads 0
                elif pin.startswith(("RST", "WE")):
                    const, inv = 1, False   # INV on an unrouted RST/WE reads 1
            pins[pin] = {"dir": "in", "net": net, "inv": inv, "const": const}
        for pin, (off, wire) in outs.items():
            if pin in _FLAG_PINS and kind != "FIFO8KB":     # flags exist only in FIFO mode
                continue
            pins[pin] = {"dir": "out", "net": resolve(r, c0 + off, wire), "inv": False, "const": None}
        if kind == "FIFO8KB":       # FULLI / EMPTYI = CSDECODE_A / _B bit 2 (no decode parameter: the word is the tie)
            for pin, w in (("FULLI", "A"), ("EMPTYI", "B")):
                pins[pin] = {"dir": "in", "net": None, "inv": False,
                             "const": int(wd1.get(f"EBR.CSDECODE_{w}", "111")[2])}
        wid_s = wd1.get("EBR.WID")
        out.append({"block": f"R{r}C{c1}", "wid": int(wid_s, 2) if wid_s else 0, "prim": kind,
                    "params": params, "pins": pins, "not_lifted": nl})
    return out


# FIFO8KB port -> DP8KC hardware pins, from the Diamond tie twins (scripts/machxo2_tie_twins.py f_*, #204): WE tied 1 clears
# CEAMUX INV, RE CEBMUX, ORE both OCEA/OCEBMUX, RST RSTAMUX, RPRST RSTBMUX; CSW/CSR set CSDECODE_A/B bits 0/1;
# FULLI / EMPTYI are CSDECODE_A / CSDECODE_B bit 2 (FULLIMUX shares the bit); DI0-8 -> DIA0-8, DI9-17 -> DIB0-8.
FIFO_TIE_HW = {"WE": ("CEA",), "RE": ("CEB",), "ORE": ("OCEA", "OCEB"), "RST": ("RSTA",), "RPRST": ("RSTB",)}


def fifo_tie_hw(name):
    """Hardware pins carrying FIFO8KB port `name` tie, or None (CS / FULLI / EMPTYI are handled by the caller)."""
    m = re.fullmatch(r"DI(\d+)", name)
    if m:
        i = int(m.group(1))
        return (f"DIA{i}",) if i < 9 else (f"DIB{i - 9}",)
    return FIFO_TIE_HW.get(name)
