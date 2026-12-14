"""MachXO2 IOLOGIC DDR -> ODDRXE / IDDRXE primitive record (issue #127).

An IOLOGIC<L> with MODE IDDR_ODDR whose PIO<L>.DATAMUX_ODDR is IOLDO drives its pad from the
DDR register: D0 = JOPOS<L> (CIB JA), D1 = JONEG<L> (JB), SCLK = JCLK, RST = JLSR.  Wire names
come from the PIC tile `.fixed_conn` table.

Input DDR (IDDRXE): MODE IDDR_ODDR on a pad whose PIO<L>.BASE_TYPE is INPUT_* and which has no
DATAMUX_ODDR=IOLDO.  Q0 = JIP<L> (CIB JF4..7), Q1 = JIN<L> (JF0..3), D = the pad input node.
Oracle: scripts/iddr_oracle.py (Diamond builds of IDDRXE/ODDRXE, #127).  CLKIMUX/CLKOMUX "INV" is the
encoding of a plain SCLK as well as of ~SCLK (bit-identical builds), so clock polarity is not
decodable and is reported, not applied.  The x2/x4/x7 gearing modes are not lifted.
"""
import re
from pathlib import Path

_FC = re.compile(r"^\.fixed_conn (?:[NSEW]1_)?J(OPOS|ONEG|CLK|LSR|CE|TS)([A-D])_\w*IOLOGIC (?:([NSEW])1_)?(J\w+)$")
_FCI = re.compile(r"^\.fixed_conn (?:([NSEW])1_)?(J\w+) J(IP|IN)([A-D])_\w*IOLOGIC$")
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
