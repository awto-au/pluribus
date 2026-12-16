"""MachXO2 IOLOGIC DDR -> ODDRXE / IDDRXE primitive record (issue #127).

An IOLOGIC<L> with MODE IDDR_ODDR whose PIO<L>.DATAMUX_ODDR is IOLDO drives its pad from the
DDR register: D0 = JOPOS<L> (CIB JA), D1 = JONEG<L> (JB), SCLK = JCLK, RST = JLSR.  Wire names
come from the PIC tile `.fixed_conn` table.

Input DDR (IDDRXE): MODE IDDR_ODDR on a pad whose PIO<L>.BASE_TYPE is INPUT_* and which has no
DATAMUX_ODDR=IOLDO.  Q0 = JIP<L> (CIB JF4..7), Q1 = JIN<L> (JF0..3), D = the pad input node.
Oracle: scripts/iddr_oracle.py (Diamond builds of IDDRXE/ODDRXE, #127).  CLKIMUX/CLKOMUX "INV" is the
encoding of a plain SCLK as well as of ~SCLK (bit-identical builds), so clock polarity is not
decodable and is reported, not applied.

Gearing (ODDR2/ODDR4 on PIC_T, IDDR2/IDDR4 on PIC_B; slot A all modes, slot C ODDR2/IDDR2 only) and IREG_OREG registers (#204):
lane -> CIB wire tables below are read from the Diamond routing report of the diamond-fuzz
targets oddrx2e/oddrx4b/oddrx71a_bank0, iddrx2e/iddrx4b/iddrx71a_bank2, ifs1*/ofs1* (oracle.json
pin->wire arcs; 1 build each, no contradiction).  MODE IREG_OREG, IDDR4 and NONE share zero bits
on PIC_B, so IDDR4 is recognised by its IDDR4.LVDS71 enum (NO = x4b, YES = x71a).
"""
import re
from pathlib import Path

_FC = re.compile(r"^\.fixed_conn (?:[NSEW]1_)?J(OPOS|ONEG|CLK|LSR|CE|TS)([A-D])_\w*IOLOGIC (?:([NSEW])1_)?(J\w+)$")
_FCI = re.compile(r"^\.fixed_conn (?:([NSEW])1_)?(J\w+) (?:[NSEW]1_)?J(IP|IN)([A-D])_\w*IOLOGIC$")   # L/R: JF3 E1_JIND_RIOLOGIC
# ODDR TXDn -> CIB wire; IDDR RXD(A)n -> CIB wire (offset of the slot's CLK wire)
_TX = ["JA0", "JB0", "JA1", "JB1", "JD0", "JD1", "JD2", "JD3"]
_RX2 = ["JF4", "JF0", "JF5", "JF1"]
_RX4 = ["JQ4", "JQ5", "JQ6", "JQ7", "JF4", "JF0", "JF5", "JF1"]
# slot C has ODDR2/IDDR2 only (coverage4 gear_*_C specimens)
_TX_C = ["JD0", "JD1", "JD2", "JD3"]
_RX2_C = ["JQ4", "JQ5", "JQ6", "JQ7"]
GEAR = {  # prim -> (kind, lane count)
    "ODDRX2E": ("out", 4), "ODDRX4B": ("out", 8), "ODDRX71A": ("out", 7),
    "IDDRX2E": ("in", 4), "IDDRX4B": ("in", 8), "IDDRX71A": ("in", 7)}
REG_PRIMS = {f"{k}{v}": () for k in ("IFS1P3", "OFS1P3") for v in ("BX", "DX", "IX", "JX")}
REG_PRIMS.update({f"IFS1S1{v}": () for v in "BDIJ"})
_OFF = {None: (0, 0), "N": (-1, 0), "S": (1, 0), "E": (0, 1), "W": (0, -1)}


def wires(dbroot, family, tiletype):
    """{(letter, role): (drow, dcol, wire)} e.g. ('A', 'OPOS') -> (0, 0, 'JA0'); top edge uses S1_ wires."""
    out = {}
    for line in (Path(dbroot) / family / "tiledata" / tiletype / "bits.db").read_text().splitlines():
        m = _FC.match(line)
        if m:
            out[(m.group(2), m.group(1))] = (*_OFF[m.group(3)], m.group(4))
            continue
        m = _FCI.match(line)
        if m:
            out[(m.group(4), m.group(3))] = (*_OFF[m.group(1)], m.group(2))
    return out


def cells(pc, resolve, pad_pin, pad_net, dbroot, family="MachXO2"):
    """[{name, prim, params, pins, not_lifted}]; pad_pin(row, col, letter) -> package pin or None;
    pad_net(row, col, letter, direction) -> net on the pad's joint node: direction "out" is the fabric
    net driving an output pad (= ODDR D0; the lift keys pad J-wires through the pad node, so D0 is read
    from the pad rather than from the wire), "in" is the net the pad drives (= IDDR D)."""
    res = []
    sinks = {(r, c, sk) for (r, c, sk, _src) in pc.arcs}
    srcs = {(r, c, sc) for (r, c, _sk, sc) in pc.arcs}
    for (r, c), ttype in sorted(pc.tile_type.items()):
        if not ttype.startswith("PIC_"):
            continue
        en = pc.enums.get((r, c), {})
        for L in "ABCD":
            hit = _extra(pc, r, c, ttype, L, en, resolve, pad_pin, pad_net, dbroot, family, sinks, srcs)
            if hit:
                res.extend(hit)
                continue
            if en.get(f"IOLOGIC{L}.MODE") is None:
                continue
            nl = []
            mode = en[f"IOLOGIC{L}.MODE"]
            oddr = mode == "IDDR_ODDR" and en.get(f"PIO{L}.DATAMUX_ODDR") == "IOLDO"
            iddr = (mode == "IDDR_ODDR" and not oddr
                    and str(en.get(f"PIO{L}.BASE_TYPE", "")).startswith("INPUT"))
            if mode != "IDDR_ODDR":
                nl.append(f"IOLOGIC{L}.MODE {mode} (only IDDR_ODDR lifted)")
            elif not (oddr or iddr):
                nl.append(f"IOLOGIC{L} IDDR_ODDR but PIO{L} is neither IOLDO-driven nor an input "
                          "(gearing / bidirectional not lifted)")
            w = wires(dbroot, family, ttype)
            pins = {}

            def wnet(role, as_sink):
                if (L, role) not in w:
                    return None
                dr, dc, wire = w[(L, role)]
                # a J wire no decoded arc drives (or reads) is unrouted
                if (r + dr, c + dc, wire) in (sinks if as_sink else srcs):
                    return resolve(r + dr, c + dc, wire)
                return None
            if iddr:
                dnet = pad_net(r, c, L, "in")
                pins["D"] = {"dir": "in", "net": dnet, "inv": False}
            for role, port in ((("OPOS", "D0"), ("ONEG", "D1")) if oddr else ()) + (("CLK", "SCLK"), ("LSR", "RST")):
                net = None
                if (L, role) in w:
                    dr, dc, wire = w[(L, role)]
                    if (r + dr, c + dc, wire) in sinks:
                        net = pad_net(r, c, L, "out") if role == "OPOS" else resolve(r + dr, c + dc, wire)
                if net is None and role in ("OPOS", "ONEG", "CLK"):
                    nl.append(f"{port} unrouted in the bitstream (tie-off / dedicated clock source not decodable)")
                inv = False
                if role == "LSR":
                    inv = en.get(f"IOLOGIC{L}.LSRMUX") == "INV"
                pins[port] = {"dir": "in", "net": net, "inv": inv}
            if en.get(f"IOLOGIC{L}.CLKIMUX") or en.get(f"IOLOGIC{L}.CLKOMUX"):
                nl.append(f"IOLOGIC{L} SCLK polarity not decodable (CLK*MUX INV is also the plain-clock "
                          "encoding, scripts/iddr_oracle.py); plain SCLK assumed")
            if oddr:
                pins["Q"] = {"dir": "out", "net": None, "pad_pin": pad_pin(r, c, L)}
            elif iddr:
                pins["Q0"] = {"dir": "out", "net": wnet("IP", False)}
                pins["Q1"] = {"dir": "out", "net": wnet("IN", False)}
                pins["Q0"]["pad_pin"] = pad_pin(r, c, L)
            lsro = en.get(f"IOLOGIC{L}.LSROMUX")
            if lsro not in (None, "LSRMUX"):
                nl.append(f"IOLOGIC{L}.LSROMUX {lsro}")
            for k in sorted(en):
                if k.startswith(f"IOLOGIC{L}.") and k.split(".", 1)[1] not in (
                        "MODE", "CLKOMUX", "CLKIMUX", "LSRMUX", "LSROMUX", "LSRIMUX", "GSR", "TSMUX"):
                    nl.append(f"{k}={en[k]} has no parameter mapping")
            res.append({"name": f"R{r}C{c}_IOLOGIC{L}", "prim": "ODDRXE" if oddr else "IDDRXE" if iddr else "UNSUPPORTED",
                        "params": {"GSR": en.get(f"IOLOGIC{L}.GSR", "ENABLED")},
                        "pins": pins, "not_lifted": nl})
    return res


def _gear_prim(en, L, ttype):
    """Gearing primitive of slot L from its MODE / LVDS71 enums, else None."""
    mode = en.get(f"IOLOGIC{L}.MODE")
    if L == "C":
        return {"ODDR2": "ODDRX2E", "IDDR2": "IDDRX2E"}.get(mode)
    if L != "A":
        return None
    if mode == "ODDR2":
        return "ODDRX2E"
    if mode == "ODDR4":
        return "ODDRX71A" if en.get(f"IOLOGIC{L}.ODDR4.LVDS71") == "YES" else "ODDRX4B"
    if mode == "IDDR2":
        return "IDDRX2E"
    lv = en.get(f"IOLOGIC{L}.IDDR4.LVDS71")
    if ttype.startswith("PIC_B") and lv in ("NO", "YES"):
        return "IDDRX71A" if lv == "YES" else "IDDRX4B"
    return None


def _reg_prims(en, L, sinks, srcs, r, c, w):
    """[(prim, 'in'|'out')] of the IREG_OREG registers in slot L (both when the pad is bidirectional
    with an input and an output register).  Needs positive evidence: DATAMUX_OREG=IOLDO (output), or an
    input pad plus FF enums / CEIMUX / LSRIMUX / a routed fabric CE / a consumed JIN wire."""
    if en.get(f"IOLOGIC{L}.MODE") not in (None, "IREG_OREG"):
        return []
    pre = f"IOLOGIC{L}."
    sync = en.get(pre + "SRMODE") == "LSR_OVER_CE"
    res = []
    if en.get(f"PIO{L}.DATAMUX_OREG") == "IOLDO":
        st = en.get(pre + "OUTREG.REGSET", "RESET")
        res.append(("OFS1P3" + {(0, 0): "DX", (0, 1): "IX", (1, 0): "BX", (1, 1): "JX"}[(st == "SET", sync)], "out"))
    bt = str(en.get(f"PIO{L}.BASE_TYPE", ""))
    if not bt.startswith(("INPUT", "BIDIR")):
        return res
    jin = False
    if (L, "IN") in w:
        dr, dc, wire = w[(L, "IN")]
        jin = (r + dr, c + dc, wire) in srcs
    ce_routed = False
    if bt.startswith("INPUT") and (L, "CE") in w:   # JCE is shared with an output register: only unambiguous on an input pad
        dr, dc, wire = w[(L, "CE")]
        ce_routed = (r + dr, c + dc, wire) in sinks
    if not (jin or ce_routed or pre + "FF.REGSET" in en or pre + "FF.INREGMODE" in en or pre + "CEIMUX" in en
            or pre + "LSRIMUX" in en):
        return res
    st = en.get(pre + "FF.REGSET", "RESET") == "SET"
    if en.get(pre + "FF.INREGMODE") == "LATCH":
        res.append(("IFS1S1" + {(0, 0): "D", (0, 1): "I", (1, 0): "B", (1, 1): "J"}[(st, sync)], "in"))
    else:
        res.append(("IFS1P3" + {(0, 0): "DX", (0, 1): "IX", (1, 0): "BX", (1, 1): "JX"}[(st, sync)], "in"))
    return res


def _extra(pc, r, c, ttype, L, en, resolve, pad_pin, pad_net, dbroot, family, sinks, srcs):
    """[cell dict] for a gearing or IREG_OREG slot (two cells: output + input register), [] when slot L is neither."""
    if not ttype.startswith("PIC_"):
        return []
    w = wires(dbroot, family, ttype)
    gp = _gear_prim(en, L, ttype)
    rps = [] if gp else _reg_prims(en, L, sinks, srcs, r, c, w)
    dl = _delay_cell(pc, r, c, L, srcs, pad_pin, pad_net)
    if dl and not gp:
        # a delay-only slot sets LSRIMUX too; without a stronger input-register sign that is not an IFS (#212)
        rps = [x for x in rps if x[1] == "out" or _strong_in(en, L, sinks, srcs, r, c, w)]
    if gp is None and not rps:
        return [dl] if dl else []
    if dl:
        return _extra_cells(pc, r, c, ttype, L, en, resolve, pad_pin, pad_net, dbroot, family, sinks, srcs, w, gp, rps) + [dl]
    return _extra_cells(pc, r, c, ttype, L, en, resolve, pad_pin, pad_net, dbroot, family, sinks, srcs, w, gp, rps)


def _strong_in(en, L, sinks, srcs, r, c, w):
    """Input-register evidence other than LSRIMUX: consumed JIN wire, routed CE, FF / CEIMUX enums."""
    pre = f"IOLOGIC{L}."
    jin = ce = False
    if (L, "IN") in w:
        dr, dc, wire = w[(L, "IN")]
        jin = (r + dr, c + dc, wire) in srcs
    if (L, "CE") in w:
        dr, dc, wire = w[(L, "CE")]
        ce = (r + dr, c + dc, wire) in sinks
    return jin or ce or pre + "FF.REGSET" in en or pre + "FF.INREGMODE" in en or pre + "CEIMUX" in en


_INDD = re.compile(r"^(?:[NSEW]1_)?INDD([A-D])_[BTLR]?S?IOLOGIC$")


def _delay_cell(pc, r, c, L, srcs, pad_pin, pad_net):
    """DELAYE record of slot L: its INDD<L> output is a routed arc source (the only bit-visible sign)."""
    if not any(rr == r and cc == c and (m := _INDD.match(sc)) and m.group(1) == L for (rr, cc, sc) in srcs):
        return None
    pin = pad_pin(r, c, L)
    word = pc.words.get((r, c), {}).get(f"IOLOGIC{L}.DELAY.DEL_VALUE")    # absent word = bits.db default 0
    return {"name": f"R{r}C{c}_IOLOGIC{L}_DELAY", "prim": "DELAYE",
            "params": {"DEL_VALUE": int(word, 2) if word else 0},
            "pins": {"A": {"dir": "in", "net": f"pad_{pin}" if pin else None},
                     "Z": {"dir": "out", "net": pad_net(r, c, L, "in")}},
            "not_lifted": ["DEL_MODE not decoded"]}


def _extra_cells(pc, r, c, ttype, L, en, resolve, pad_pin, pad_net, dbroot, family, sinks, srcs, w, gp, rps):
    if not gp:
        # output register keeps the slot name; the input register of a bidirectional slot gets "_IN"
        return [_cell(r, c, L, en, w, resolve, pad_pin, pad_net, sinks, srcs, None, rp,
                      "" if (rp[1] == "out" or len(rps) == 1) else "_IN") for rp in sorted(rps, key=lambda x: x[1] != "out")]
    return [_cell(r, c, L, en, w, resolve, pad_pin, pad_net, sinks, srcs, gp, None, "", ttype, dbroot, family)]


def _eclk_default(resolve, r, c, ttype, L, dbroot, family):
    """Net of the edge-clock bus an ECLK pin takes when its mux holds the bit-less default (no arc)."""
    from lifters import machxo2_clkprim
    src = machxo2_clkprim.mux_default(dbroot, family, ttype, f"ECLK{L}")
    return resolve(r, c, src) if src else None


def _cell(r, c, L, en, w, resolve, pad_pin, pad_net, sinks, srcs, gp, rp, suffix, ttype=None, dbroot=None, family="MachXO2"):
    pre = f"IOLOGIC{L}."
    nl = []

    def net_at(role, as_sink, wire=None, off=None):
        if off is None:
            if (L, role) not in w:
                return None
            dr, dc, wn = w[(L, role)]
        else:
            (dr, dc), wn = off, wire
        return resolve(r + dr, c + dc, wn) if (r + dr, c + dc, wn) in (sinks if as_sink else srcs) else None

    def const_tie(pin_net):
        return {"dir": "in", "net": pin_net, "inv": False}

    clk_off = w.get((L, "CLK"), (0, 0, None))[:2]
    pins = {}
    lsr_inv = en.get(pre + "LSRMUX") == "INV"
    if gp:
        kind, n = GEAR[gp]
        pins["SCLK"] = const_tie(net_at("CLK", True))
        pins["ECLK"] = const_tie(net_at(None, True, f"ECLK{L}", (0, 0)) or _eclk_default(resolve, r, c, ttype, L, dbroot, family))
        pins["RST"] = {"dir": "in", "net": net_at("LSR", True), "inv": lsr_inv}
        for k in ("SCLK", "ECLK"):
            if pins[k]["net"] is None:
                nl.append(f"{k} unrouted in the bitstream (tie-off / dedicated clock source not decodable)")
        if kind == "out":
            for i in range(n):
                wn = (_TX_C if L == "C" else _TX)[i]
                net = pad_net(r, c, L, "out") if wn == "JA0" and L == "A" else net_at(None, True, wn, clk_off)
                pins[f"D{i}"] = const_tie(net)
                if net is None:
                    nl.append(f"D{i} unrouted in the bitstream")
            pins["Q"] = {"dir": "out", "net": None, "pad_pin": pad_pin(r, c, L)}
        else:
            pins["D"] = const_tie(pad_net(r, c, L, "in"))
            pins["ALIGNWD"] = const_tie(None)
            nl.append("ALIGNWD tied low (CLKDIV alignment source not decoded)")
            lanes = (_RX2_C if L == "C" else _RX2) if gp == "IDDRX2E" else _RX4
            for i in range(n):
                pins[f"Q{i}"] = {"dir": "out", "net": net_at(None, False, lanes[i], clk_off)}
            pins["Q0"]["pad_pin"] = pad_pin(r, c, L)
        prim = gp
        params = {"GSR": en.get(pre + "GSR", "ENABLED")}
    else:
        prim, d = rp
        is_in = d == "in"
        pins["SCLK"] = const_tie(net_at("CLK", True))
        if pins["SCLK"]["net"] is None:
            nl.append("SCLK unrouted in the bitstream (tie-off / dedicated clock source not decodable)")
        if not prim.startswith("IFS1S1"):
            ce = en.get(pre + ("CEIMUX" if is_in else "CEOMUX"))
            pins["SP"] = {"dir": "in", "net": None if ce == "1" else net_at("CE", True), "const": 1 if ce == "1" else None}
            if ce != "1" and pins["SP"]["net"] is None:
                nl.append("SP (CE) unrouted in the bitstream; tied high")
                pins["SP"]["const"] = 1
        lsr_on = en.get(pre + ("LSRIMUX" if is_in else "LSROMUX")) == "LSRMUX"
        ctl = "PD" if (prim[-1] if prim.startswith("IFS1S1") else prim[-2]) in "BJ" else "CD"
        pins[ctl] = {"dir": "in", "net": net_at("LSR", True) if lsr_on else None, "inv": lsr_inv and lsr_on}
        if is_in:
            pins["D"] = const_tie(pad_net(r, c, L, "in"))
            pins["Q"] = {"dir": "out", "net": net_at("IN", False), "pad_pin": pad_pin(r, c, L)}
        else:
            pins["D"] = const_tie(pad_net(r, c, L, "out"))
            if pins["D"]["net"] is None:
                nl.append("D unrouted in the bitstream")
            pins["Q"] = {"dir": "out", "net": None, "pad_pin": pad_pin(r, c, L)}
        if en.get(pre + "OUTREG.OUTREGMODE") == "LATCH":
            nl.append("OUTREG.OUTREGMODE LATCH has no OFS primitive")
        params = {"GSR": en.get(pre + "GSR", "ENABLED")}
    nl.append(f"IOLOGIC{L} SCLK polarity not decodable (CLK*MUX INV is also the plain-clock "
              "encoding, scripts/iddr_oracle.py); plain SCLK assumed")
    return {"name": f"R{r}C{c}_IOLOGIC{L}{suffix}", "prim": prim, "params": params, "pins": pins, "not_lifted": nl}
