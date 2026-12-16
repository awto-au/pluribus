"""Extra Diamond-oracle site-field categories for machxo2_oracle_compare.py (#105 condition 2: field in the comparison).

Each check returns field records {field, verdict, diamond, pluribus, src}; src = "lift" (lifter record /
design cell) or "decode" (pc.enums / pc.words, the lift's input).  The oracle is never the lifted side.
Verdicts: MATCH / LIFT_MISSING / LIFT_ONLY / ORACLE_ONLY / MISMATCH / NOT_IN_BITSTREAM (proven, excluded
from headline totals).  Field = "<CLASS>.<name>".
"""
import json
import os
import re
import threading

import diamond_oracle_parse as P

# class prefix -> gate headline label (machxo2_gate.py)
CLASSES = ("LUT.", "CCU2.", "WMUX.", "EBR.", "PLL.", "IOL.", "IOLP.", "PIO.", "HIP.", "EFB.", "RAM.")
_OFF = "#OFF"
# BASE_TYPE -> DRIVE Diamond reports; re_iostd_* : the pad bits do not vary with LPF DRIVE 4/8/12/16
_FIXED_DRIVE = {"OUTPUT_HSTL18_I": "8", "OUTPUT_SSTL18_I": "8", "OUTPUT_PCI33": "24"}
_IDENTITY_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                              "tests", "baselines", "machxo2_pio_identity.json")
_IDENT = {}
_VCCIO_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "tests", "baselines", "machxo2_bank_vccio_proofs.json")
_VCCIO = {}


def vccio_twin_proof(tile, io_type, direction):
    """Proof row (scripts/machxo2_bank_vccio_pairs.py) that a 3.3 V pad of this edge/IO_TYPE/direction has the
    exact bits of its 2.5 V twin (whole .bit identical bar the header), or None (#218)."""
    if "t" not in _VCCIO:
        rows = json.load(open(_VCCIO_PATH))["proofs"] if os.path.exists(_VCCIO_PATH) else []
        _VCCIO["t"] = {(r["tile_prefix"], r["io_type"], r["dir"]): r for r in rows}
    for (pre, io, d), r in _VCCIO["t"].items():
        if str(tile).startswith(pre) and io == io_type and d == direction:
            return r
    return None


def identity_key(tile, raw, vccio):
    """Pad bits + bank VCCIO; VCCIO only matters where a low-voltage DRIVE code (LV_*) is read against it."""
    if not any(str(v).startswith("LV_") for _k, v in raw):
        vccio = None
    return f"{tile}|{vccio}|" + ";".join(f"{k}={v}" for k, v in sorted(map(tuple, raw)))


def identity_class(tile, raw, vccio):
    """{'io_types': [...], 'dirs': [...]} Diamond settings seen on this exact decoded pad bits, or None."""
    if "t" not in _IDENT:
        _IDENT["t"] = json.load(open(_IDENTITY_PATH)) if os.path.exists(_IDENTITY_PATH) else {}
    return _IDENT["t"].get(identity_key(tile, raw, vccio))

# ------------------------------------------------------- vendor param defaults ---
_VDEF, _VLOCK = {}, threading.Lock()


# NCD omits PDPW8KC DATA_WIDTH_R when 18 (wr1/wr9 targets list it); the model default is 9
_NCD_OMIT = {"PDPW8KC": {"DATA_WIDTH_R": "18"}}


def vendor_defaults(module):
    """{param: default str} from Diamond's machxo2.v synthesis model (parameters the .ncd config omits)."""
    with _VLOCK:
        if not _VDEF:
            import toolchain
            path = os.path.join(toolchain.diamond_root(), "cae_library", "synthesis", "verilog", "machxo2.v")
            cur = None
            with open(path) as fh:
                for ln in fh:
                    m = re.match(r"^module\s+(\w+)", ln)
                    if m:
                        cur = _VDEF.setdefault(m.group(1), {})
                    m = re.match(r'^\s*parameter\s+(\w+)\s*=\s*"?([^";/]*?)"?\s*;', ln)
                    if m and cur is not None:
                        cur[m.group(1)] = m.group(2).strip()
        d = dict(_VDEF.get(module, {}))
        d.update(_NCD_OMIT.get(module, {}))
        return d


def segs(v):
    """'::A=1,B=2:C=0' (value after the first ':') -> (attr dict from seg1, params dict seg2, ties dict seg3)."""
    s = (v or "").split(":")
    s += [""] * (4 - len(s))

    def kv(t):
        return dict(x.partition("=")[::2] for x in t.split(",") if "=" in x)
    return kv(s[1]), kv(s[2]), kv(s[3])


def norm(v):
    """Compare spelling-insensitively: ints (dec/0b/0x) -> int, else the upper-cased string."""
    if v is None:
        return None
    s = str(v).strip()
    try:
        return int(s, 0)
    except ValueError:
        pass
    try:
        return float(s)
    except ValueError:
        return s.upper()


def rec(field, verdict, diamond, ours, src):
    return {"field": field, "verdict": verdict, "diamond": diamond, "pluribus": ours, "src": src}


def cmp_val(field, dval, ours, src, missing=False):
    if missing or ours is None:
        return rec(field, "LIFT_MISSING", dval, None, src)
    return rec(field, "MATCH" if norm(dval) == norm(ours) else "MISMATCH", dval, ours, src)


# EFB attributes proven absent from the bitstream (bitstream pairs differing only in the
# attribute are identical bar the timestamp; #204).  Reported, excluded from headline totals.
NOT_IN_BITSTREAM = ("EFB_UFM", "EFB_WB_CLK_FREQ",
                    *(f"I2C{n}_{a}" for n in (1, 2) for a in ("ADDRESSING", "SLAVE_ADDR", "BUS_PERF")))


# ----------------------------------------------------- tile enum (bits.db) ---
_ENUMS, _ELOCK = {}, threading.Lock()


def tile_enums(dbroot, ttype):
    """tile-type bits.db .config_enum -> {name: (default|None, {option: frozenset(bits)})}."""
    with _ELOCK:
        if ttype in _ENUMS:
            return _ENUMS[ttype]
    out, cur = {}, None
    with open(os.path.join(dbroot, "MachXO2", "tiledata", ttype, "bits.db")) as fh:
        for ln in fh:
            t = ln.split()
            if not t:
                cur = None
            elif t[0] == ".config_enum":
                cur = t[1]
                out[cur] = (t[2] if len(t) > 2 else None, {})
            elif t[0].startswith("."):
                cur = None
            elif cur:
                out[cur][1][t[0]] = frozenset(b for b in t[1:] if b != "-")
    with _ELOCK:
        _ENUMS[ttype] = out
    return out


def enum_rec(dbroot, ttype, tenum, field, ename, dval):
    """Diamond value vs decoded tile enum, bit-pattern aware (options sharing bits are equal)."""
    en = tile_enums(dbroot, ttype)
    if ename not in en:
        return rec(field, "ORACLE_ONLY", dval, f"no enum {ename} in {ttype}", "decode")
    default, opts = en[ename]
    ours = tenum.get(ename, default)
    if dval not in opts:
        return rec(field, "ORACLE_ONLY", dval, ours, "decode")
    if ours is None:
        return rec(field, "LIFT_MISSING", dval, None, "decode")
    return rec(field, "MATCH" if opts[dval] == opts.get(ours) else "MISMATCH", dval, ours, "decode")


def mux_val(v):
    """Diamond mux field 'LSR:::LSR=#INV' -> 'INV'; 'CLK' -> 'CLK'."""
    if v is None or v == _OFF:
        return None
    return "INV" if "=#INV" in v else v.split(":")[0]


# ------------------------------------------------------------- net helpers ---
def net_rec(field, label, dnet, ours, dnet_to_lift):
    """Diamond pin net vs lifted pin net (nets compared through the Diamond-net -> lift-net map)."""
    const = ours is not None and ours.startswith("1'b")
    real = ours if not const else None
    if dnet is None:
        if real:
            return rec(field, "LIFT_ONLY", f"{label}=-", f"{label}={ours}", "lift")
        return None
    if dnet not in dnet_to_lift:
        return rec(field, "ORACLE_ONLY", f"{label}={dnet}", f"{label}={ours}", "lift")
    if real is None:
        return rec(field, "LIFT_MISSING", f"{label}={dnet}", f"{label}={ours}", "lift")
    return rec(field, "MATCH" if dnet_to_lift[dnet] == real else "MISMATCH",
               f"{label}={dnet}", f"{label}={ours}", "lift")


def _depends(init, i):
    return any(((init >> a) & 1) != ((init >> (a ^ (1 << i))) & 1) for a in range(16))


_TIE_PROOFS = {}


def _tie_proven(cls):
    """True when tests/baselines/machxo2_tie_twin_proofs.json holds a byte-identical Diamond pair for cls (#219)."""
    if "t" not in _TIE_PROOFS:
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "tests", "baselines", "machxo2_tie_twin_proofs.json")
        rows = json.load(open(path))["proofs"] if os.path.exists(path) else []
        _TIE_PROOFS["t"] = {r["class"] for r in rows if r["bits_identical"] and r["config_identical"]
                            and r["claim"].startswith("CS tied 1")}
    return cls in _TIE_PROOFS["t"]


def const_rec(field, pin, tie, d):
    """Diamond ties `pin` to constant `tie`; d = lifted pin record {net, const, inv}.  A routed net, an unset
    constant mux or a different constant is a fault (LIFT_MISSING / MISMATCH), never skipped."""
    const = d.get("const")
    ours = f"{pin}={const}" if const is not None else f"{pin}=net:{d.get('net')}"
    if const is None:
        return rec(field, "LIFT_MISSING", f"{pin}={tie}", ours, "lift")
    return rec(field, "MATCH" if str(const) == tie else "MISMATCH", f"{pin}={tie}", ours, "lift")


# ----------------------------------------------------------------- SLICE ---
def wre_pol_rec(dval, pin):
    """RAM.WREPOL: effective polarity of the net at the RAM WRE pin, not the mux enums (#227).
    Diamond WREMUX: 'WRE' straight, 'WRE:::WRE=#INV' inverted, '0' tied 0, '0:::0=1' tied 1.
    Ours = lifted pin record: const net "1'b0"/"1'b1", else net + inv."""
    if dval.startswith("0"):
        want = "const1" if dval.endswith("=1") else "const0"
    else:
        want = "inverted" if "#INV" in dval else "straight"
    net = pin["net"]
    if net in ("1'b0", "1'b1"):
        have = "const" + net[-1]
    elif net is None:
        have = None
    else:
        have = "inverted" if pin.get("inv") else "straight"
    return cmp_val("RAM.WREPOL", want, have, "lift")


def ram_fields(f, r, c, sl, pc, dpr):
    """Distributed-RAM slice fields (RAMW slice C + DPRAM slices A/B = one lifted DPR16X4C, lifters/machxo2_dpram.py).
    WDO#/WADO# are the RAMW slice outputs (exist iff the RAMW mode decoded); WD#MUX/WAD#MUX = 0 iff the write-data /
    write-address input is unrouted; WCKMUX WCK unless CLK2 is inverted; WREMUX 0/WRE share bits (SLICEA.WREMUX)."""
    out = []
    if dpr is None:
        if f.get("MODE") in ("DPRAM", "RAMW"):
            out.append(rec("RAM.cell", "LIFT_MISSING", f"{f['MODE']} slice", None, "lift"))
        return out
    pins = dpr["pins"]
    en = pc.enums.get((r, c), {})
    if sl == "C":
        for i in range(4):
            for lab in ("WDO", "WADO"):
                if f.get(f"{lab}{i}", _OFF) != _OFF:
                    out.append(rec(f"RAM.{lab}", "MATCH", f"{lab}{i}", "RAMW output", "decode"))
            for lab, pin in (("WD", f"DI{i}"), ("WAD", f"WAD{i}")):
                v = f.get(f"{lab}{i}MUX", _OFF)
                if v != _OFF:
                    unrouted = pins[pin]["net"] is None
                    out.append(rec(f"RAM.{lab}MUX", "MATCH" if (v == "0") == unrouted else "MISMATCH", f"{lab}{i}={v}",
                                   f"{pin} " + ("unrouted" if unrouted else pins[pin]["net"]), "lift"))
        return out
    segsv = segs(f.get("DPRAM", ""))
    if f.get("DPRAM", _OFF) != _OFF:
        for k, dv in sorted(segsv[0].items()):      # DO0/DO1: contents of the slice's two LUTs
            init = pc.lut_init.get((r, c, sl, k[2:]))
            out.append(rec("RAM.DO", "MATCH" if init is not None and int(init, 2) == int(dv, 16)
                           else "MISMATCH", f"{k}={dv}", None if init is None else f"0x{int(init, 2):04X}", "decode"))
        for k, dv in sorted(segsv[2].items()):      # RAD#: read address, unrouted reads 0
            n = pins.get(k, {}).get("net")
            out.append(rec("RAM.RAD", "MATCH" if (dv == "0") == (n is None) else "MISMATCH", f"{k}={dv}",
                           "unrouted" if n is None else n, "lift"))
    if f.get("WCKMUX", _OFF) != _OFF:
        have = "INV" if en.get("CLK2.CLKMUX") == "INV" else "WCK"
        out.append(cmp_val("RAM.WCKMUX", f["WCKMUX"], have, "decode"))
    if f.get("WREMUX", _OFF) != _OFF:
        # SLICEA.WREMUX: 0 and WRE share F28B29, 1 and INV share the default (no bits)
        have = pc.slice_enum.get((r, c, "A"), {}).get("WREMUX", "INV")
        cls = lambda v: "straight" if v in ("0", "WRE") else "inverted"      # noqa: E731
        out.append(rec("RAM.WREMUX", "MATCH" if cls(f["WREMUX"]) == cls(have) else "MISMATCH", f["WREMUX"], have, "decode"))
        out.append(wre_pol_rec(f["WREMUX"], pins["WRE"]))
        wre = pins["WRE"]["net"]
        if f["WREMUX"] == "0":      # WRE tied 0 (Diamond ties the pin, no WRE net)
            out.append(rec("RAM.WRE", "MATCH" if wre in (None, "1'b0") else "MISMATCH", "WRE=0", wre, "lift"))
    return out


def slice_extra(comp, f, r, c, sl, design, dnet_to_lift, luts, ccu_by_name, pc=None, dprs=None):
    """LUT pin nets, wide-mux presence/pins, CCU2 primitive cell for one Diamond SLICE."""
    out = []
    if pc is not None and f.get("MODE") in ("DPRAM", "RAMW"):
        out += ram_fields(f, r, c, sl, pc, (dprs or {}).get((r, c)))
    pins = comp["pins"]
    ccu = comp["config"] and f.get("MODE") == "CCU2"
    for k in (0, 1):
        if ccu:
            break
        lt = luts.get(f"lut_r{r}c{c}_{sl}k{k}")
        if lt is None:
            continue
        init = int(lt["init"], 2)
        for pin, key, i in (("A", "a", 0), ("B", "b", 1), ("C", "c", 2), ("D", "d", 3)):
            dnet, ours = pins.get(f"{pin}{k}"), lt[key]
            if dnet is None and not _depends(init, i):
                continue
            x = net_rec("LUT.pin", f"{pin}{k}", dnet, ours, dnet_to_lift)
            if x:
                out.append(x)
        x = net_rec("LUT.pin", f"F{k}", pins.get(f"F{k}"), lt["z"], dnet_to_lift) \
            if f.get(f"F{k}", _OFF) != _OFF else None
        if x:
            out.append(x)
    for k in (0, 1):
        want = f.get(f"OFX{k}", _OFF) != _OFF
        have = luts.get(f"ofx{k}_r{r}c{c}_{sl}")
        if not want and have is None:
            continue
        if want and have is None:
            out.append(rec("WMUX.present", "LIFT_MISSING", f"OFX{k}", None, "lift"))
            continue
        if have is not None and not want:
            out.append(rec("WMUX.present", "LIFT_ONLY", None, f"OFX{k}", "lift"))
            continue
        out.append(rec("WMUX.present", "MATCH", f"OFX{k}", f"OFX{k}", "lift"))
        for lab, dn, key in ((f"M{k}", pins.get(f"M{k}"), "c"), (f"OFX{k}", pins.get(f"OFX{k}"), "z")):
            x = net_rec("WMUX.pin", lab, dn, have[key], dnet_to_lift)
            if x:
                out.append(x)
    if ccu:
        cc = ccu_by_name.get(f"r{r}c{c}_{sl}")
        s0 = re.match(r"^:S0=0x([0-9a-fA-F]+),S1=0x([0-9a-fA-F]+)", f.get("CCU2", ""))
        inj = segs(f.get("CCU2", ""))[1] if f.get("CCU2", "").count(":") >= 2 else {}
        if cc is None:
            out.append(rec("CCU2.cell", "LIFT_MISSING", "CCU2", None, "lift"))
        else:
            out.append(rec("CCU2.cell", "MATCH", "CCU2", "CCU2D", "lift"))
            for k in (0, 1):
                dh = int(s0.group(1 + k), 16)
                out.append(cmp_val("CCU2.INIT", f"0x{dh:04X}", f"0x{int(cc[f'init{k}'], 2):04X}", "lift"))
                out.append(cmp_val("CCU2.INJECT", "YES" if inj.get(f"INJECT1_{k}") == "YES" else "NO",
                                   "YES" if cc[f"inject{k}"] else "NO", "lift"))
                ins = cc[f"ins{k}"]
                for pin in "ABCD":
                    x = net_rec("CCU2.pin", f"{pin}{k}", pins.get(f"{pin}{k}"), ins.get(pin), dnet_to_lift)
                    if x:
                        out.append(x)
            for pin, tv in sorted(segs(f.get("CCU2", ""))[2].items()):
                if re.match(r"^[ABCD][01]$", pin) and tv in ("0", "1"):
                    ours = cc[f"ins{pin[1]}"].get(pin[0])
                    out.append(const_rec("CCU2.tie", pin, tv, {
                        "const": int(ours[-1]) if ours and ours.startswith("1'b") else None, "net": ours}))
            x = net_rec("CCU2.pin", "FCO", pins.get("FCO"), cc["cout"], dnet_to_lift)
            if x:
                out.append(x)
            for k in (0, 1):
                if f.get(f"F{k}", _OFF) == _OFF:
                    continue
                x = net_rec("CCU2.pin", f"F{k}", pins.get(f"F{k}"), cc[f"s{k}"], dnet_to_lift)
                if x:
                    out.append(x)
    return out


# ------------------------------------------------------------------- EBR ---
def fifo_ties(ties, b):
    """FIFO8KB port ties (mapping: lifters/machxo2_ebr.py FIFO_TIE_HW).  CSW/CSR fold into CSDECODE (proof rows
    EBR.CS.FIFO8KB); FULLI/EMPTYI read the CSDECODE bit 2 word."""
    from lifters import machxo2_ebr
    out = []
    for tpin, tv in sorted(ties.items()):
        if tv not in ("0", "1"):
            continue
        if re.fullmatch(r"CS[WR]\d", tpin):
            if _tie_proven("EBR.CS.FIFO8KB"):
                out.append(rec("EBR.tie", "NOT_IN_BITSTREAM", f"{tpin}={tv}", "(folded into CSDECODE)", "decode"))
            else:
                out.append(rec("EBR.tie", "LIFT_MISSING", f"{tpin}={tv}", None, "lift"))
            continue
        hw = (tpin,) if tpin in ("FULLI", "EMPTYI") else machxo2_ebr.fifo_tie_hw(tpin)
        recs = [const_rec("EBR.tie", tpin, tv, b["pins"][h]) if h in b["pins"] else
                rec("EBR.tie", "LIFT_MISSING", f"{tpin}={tv}", f"(no pin {h})", "lift") for h in hw or ()]
        if not recs:
            out.append(rec("EBR.tie", "LIFT_MISSING", f"{tpin}={tv}", "(unmapped FIFO8KB port)", "lift"))
            continue
        out.append(next((x for x in recs if x["verdict"] != "MATCH"), recs[0]))
    return out


def ebr_fields(comp, blocks, dnet_to_lift):
    f = P.config_fields(comp["config"])
    mode = f.get("MODE")
    out = []
    ms = re.match(r"^EBR_R(\d+)C(\d+)$", comp["site"] or "")
    r, c = int(ms.group(1)), int(ms.group(2)) - 1
    # block name = the Diamond site's own row/col (#226); the +-2 window is the fallback only
    blk = [b for b in blocks if b["block"] == f"R{r}C{c + 1}"] or [
        b for b in blocks if b["block"].startswith(f"R{r}C")
        and abs(int(b["block"].split("C")[1]) - c) <= 2]
    if len(blk) != 1:
        return [rec("EBR.present", "LIFT_MISSING", comp["site"], f"{len(blk)} blocks near", "lift")]
    b = blk[0]
    if b["prim"] is None:
        return [rec("EBR.present", "LIFT_MISSING", comp["site"], "; ".join(b["not_lifted"]), "lift")]
    want_prim = {"SP8KC": "DP8KC"}.get(mode, mode)
    out.append(rec("EBR.mode", "MATCH" if want_prim == b["prim"] else "MISMATCH", mode, b["prim"], "lift"))
    _a, params, _t = segs(f.get(mode, ""))
    if b["prim"] == "FIFO8KB":
        return out + fifo_ties(_t, b)
    if want_prim != b["prim"]:
        return out
    dflt = vendor_defaults(mode)
    lp = b["params"]
    rename = {}
    if mode == "SP8KC":
        rename = {"DATA_WIDTH": "DATA_WIDTH_A", "WRITEMODE": "WRITEMODE_A", "REGMODE": "REGMODE_A",
                  "CSDECODE": "CSDECODE_A"}
    keys = [k for k in dflt if not k.startswith("INITVAL") and k != "INIT_DATA"]
    for k in keys:
        dv = params.get(k, dflt[k])
        lk = rename.get(k, k)
        if k == "WID":
            continue
        if lk not in lp:
            if mode == "SP8KC" and k.endswith("_B"):
                continue
            out.append(rec(f"EBR.{k}", "LIFT_MISSING", dv, None, "lift"))
            continue
        out.append(cmp_val(f"EBR.{k}", dv, lp[lk], "lift"))
    if "WID" in params:
        out.append(cmp_val("EBR.WID", params["WID"], b.get("wid"), "lift"))
    for pin, d in b["pins"].items():
        dn = comp["pins"].get(pin)
        x = net_rec("EBR.pin", pin, dn, d["net"], dnet_to_lift) if d["dir"] == "in" or dn else None
        if x:
            out.append(x)
    # ports Diamond ties to a constant (4th config segment): the lifted constant mux, else LIFT_MISSING
    from lifters import machxo2_ebr
    pm = machxo2_ebr.prim_pin_map(mode)     # PDPW8KC / SP8KC tie names -> DP8KC hardware pins (identity for DP8KC)
    for tpin, tv in sorted(_t.items()):
        pin = pm.get(tpin, tpin) if pm else tpin
        d = b["pins"].get(pin)
        if d is None or tv not in ("0", "1"):
            continue
        if re.match(r"^CS[AB]\d$", pin) and _tie_proven("EBR.CS"):
            # tie 1 + CSDECODE p is bit-identical to tie 0 + CSDECODE ~p: the tie is not separable from CSDECODE
            out.append(rec("EBR.tie", "NOT_IN_BITSTREAM", f"{tpin}={tv}", "(folded into CSDECODE)", "decode"))
            continue
        out.append(const_rec("EBR.tie", tpin, tv, d))
    return out


# ------------------------------------------------------------------- PLL ---
def pll_fields(comp, cells, dnet_to_lift):
    f = P.config_fields(comp["config"])
    _a, params, _t = segs(f.get("EHXPLLJ", ""))
    dflt = vendor_defaults("EHXPLLJ")
    side = "L" if (comp["site"] or "").startswith("L") else "R"
    cand = [x for x in cells if x["side"] == side]
    if len(cand) != 1:
        return [rec("PLL.present", "LIFT_MISSING", comp["site"], f"{len(cand)} lifted EHXPLLJ", "lift")]
    cl = cand[0]
    out = [rec("PLL.present", "MATCH", comp["site"], cl["name"], "lift")]
    lp = cl["params"]
    for k in sorted(set(dflt) | set(params)):
        dv = params.get(k, dflt.get(k))
        if k not in lp:
            if dv is not None and norm(dv) != norm(dflt.get(k)):
                out.append(rec(f"PLL.{k}", "LIFT_MISSING", dv, None, "lift"))
            continue
        out.append(cmp_val(f"PLL.{k}", dv, lp[k], "lift"))
    for pin, d in cl["pins"].items():
        dn = comp["pins"].get(pin)
        x = net_rec("PLL.pin", pin, dn, d.get("net"), dnet_to_lift)
        if x:
            out.append(x)
    return out


# --------------------------------------------------------------- IOLOGIC ---
_IOL_ENUMS = (("MODE", "MODE"), ("CLKIMUX", "CLKIMUX"), ("CLKOMUX", "CLKOMUX"), ("LSRMUX", "LSRMUX"),
              ("LSRIMUX", "LSRIMUX"), ("LSROMUX", "LSROMUX"), ("TSMUX", "TSMUX"), ("CEIMUX", "CEIMUX"),
              ("CEOMUX", "CEOMUX"))
_IOL_REG = {"FF": ("FF.INREGMODE", "FF.REGSET"), "OUTREG": ("OUTREG.OUTREGMODE", "OUTREG.REGSET"),
            "TSREG": ("TSREG.OUTREGMODE", "TSREG.REGSET")}


def iol_fields(comp, dbroot, pc, rc, io_cells, dnet_to_lift=None):
    r, c, letter = rc
    f = P.config_fields(comp["config"])
    tt = pc.tile_type.get((r, c))
    tenum = pc.enums.get((r, c), {})
    out = []
    if tt is None or not tt.startswith("PIC_"):
        return [rec("IOL.tile", "MISMATCH", comp["site"], tt, "decode")]
    pre = f"IOLOGIC{letter}."
    for lab, en in _IOL_ENUMS:
        v = mux_val(f.get(lab)) if lab != "MODE" else f.get("MODE")
        if v is None:
            continue
        out.append(enum_rec(dbroot, tt, tenum, f"IOL.{lab}", pre + en, v))
    # GSR sits in the mode param segment of the mode's own field, or as a top-level field
    gsr = f.get("GSR")
    if gsr and gsr != _OFF:
        out.append(enum_rec(dbroot, tt, tenum, "IOL.GSR", pre + "GSR", gsr))
    if f.get("SRMODE", _OFF) != _OFF:      # top-level IOLOGIC SRMODE (ASYNC / LSR_OVER_CE), distinct from the per-register one
        out.append(enum_rec(dbroot, tt, tenum, "IOL.SRMODE", pre + "SRMODE", f["SRMODE"]))
    mname = f.get("MODE")
    if mname in f:
        _a, mp, _t = segs(f[mname])
        if "LVDS71" in mp:
            out.append(enum_rec(dbroot, tt, tenum, "IOL.LVDS71", f"{pre}{mname}.LVDS71", mp["LVDS71"]))
    for reg, (emode, eset) in _IOL_REG.items():
        if f.get(reg, _OFF) == _OFF:
            continue
        _a, rp, _t = segs(f[reg])
        out.append(enum_rec(dbroot, tt, tenum, f"IOL.{reg}.REGSET", pre + eset, rp.get("REGSET", "RESET")))
        out.append(enum_rec(dbroot, tt, tenum, f"IOL.{reg}.REGMODE", pre + emode, rp.get("INREGMODE", "FF")))
        if "SRMODE" in rp:
            out.append(enum_rec(dbroot, tt, tenum, f"IOL.{reg}.SRMODE", pre + "SRMODE", rp["SRMODE"]))
    cells = io_cells.get((r, c, letter)) or []
    cell = cells[0] if cells else None
    if f.get("DELAY", _OFF) != _OFF:      # DEL<k> tie bits are the binary DEL_VALUE (FINE=FDEL<n> repeats it)
        ties = segs(f["DELAY"])[2]
        dv = sum(int(v) << int(k[3:]) for k, v in ties.items() if re.match(r"^DEL\d$", k))
        dl = [x for x in cells if x["prim"] == "DELAYE"]
        out.append(cmp_val("IOL.DELAY.DEL_VALUE", dv, dl[0]["params"].get("DEL_VALUE") if dl else None, "lift"))
    mode = f.get("MODE")
    if cell is None:
        out.append(rec("IOL.cell", "LIFT_MISSING", mode, None, "lift"))
    else:
        ok = cell["prim"] != "UNSUPPORTED"
        out.append(rec("IOL.cell", "MATCH" if ok else "LIFT_MISSING", mode, cell["prim"], "lift"))
    if dnet_to_lift is not None:
        out.extend(iol_pins(comp, cells, dnet_to_lift))
    return out


_IOL_PIN_FIXED = {"DELAYE": {"PADDI": "A", "INDD": "Z", "DI": "Z"},
                  "ODDRXE": {"OPOS": "D0", "ONEG": "D1", "CLK": "SCLK", "LSR": "RST"},
                  "IDDRXE": {"DI": "D", "IP": "Q0", "IN": "Q1", "CLK": "SCLK", "LSR": "RST"}}


def _iol_pin_map(prim):
    """Diamond IOLOGIC pin -> lifted cell pin for the lifted primitive (None = no pin scored)."""
    if prim in _IOL_PIN_FIXED:
        return _IOL_PIN_FIXED[prim]
    if prim and prim[:5] in ("ODDRX", "IDDRX"):
        out = prim.startswith("ODDR")
        m = {"CLK": "SCLK", "ECLK": "ECLK", "LSR": "RST"}
        n = {"ODDRX2E": 4, "IDDRX2E": 4, "ODDRX71A": 7, "IDDRX71A": 7}.get(prim, 8)
        for i in range(n):   # Diamond names IDDR2 lanes RXD<i>, IDDR4/71 lanes RXDA<i>
            m[f"TXD{i}" if out else (f"RXD{i}" if prim == "IDDRX2E" else f"RXDA{i}")] = f"{'D' if out else 'Q'}{i}"
        if not out:
            m["DI"] = "D"
        return m
    if prim and (prim.startswith("IFS1") or prim.startswith("OFS1")):
        ctl = "PD" if (prim[-1] if prim.startswith("IFS1S1") else prim[-2]) in "BJ" else "CD"
        m = {"CLK": "SCLK", "CE": "SP", "LSR": ctl}
        m.update({"DI": "D", "IN": "Q"} if prim.startswith("IFS") else {"OPOS": "D"})
        return m
    return {}


def iol_pins(comp, cells, dnet_to_lift):
    """Per-pin IOLP.pin records: Diamond's IOLOGIC pin nets vs the lifted primitive(s) of the slot (#205).
    A slot with an input and an output register lifts two cells; each Diamond pin is scored against the
    first cell that maps it.  Pad-side nets (IOLDO/IOLTO) are not scored; no cell = a miss per pin."""
    out = []
    cells = [x for x in cells if x["prim"] != "UNSUPPORTED"]
    maps = [(x, _iol_pin_map(x["prim"])) for x in cells]
    for dpin, dnet in sorted(comp["pins"].items()):
        if dpin in ("IOLDO", "IOLTO"):
            continue
        hit = [(x, m[dpin]) for x, m in maps if dpin in m]
        if not cells:
            out.append(rec("IOLP.pin", "LIFT_MISSING", f"{dpin}={dnet}", None, "lift"))
        elif not hit:
            out.append(rec("IOLP.pin", "LIFT_MISSING", f"{dpin}={dnet}", f"(no {cells[0]['prim']} pin)", "lift"))
        else:
            x, lp = hit[0]
            r_ = net_rec("IOLP.pin", dpin, dnet, (x["pins"].get(lp) or {}).get("net"), dnet_to_lift)
            if r_:
                out.append(r_)
    seen = set()
    for x, m in maps:
        for dpin, lp in sorted(m.items()):
            net = (x["pins"].get(lp) or {}).get("net")
            if dpin not in comp["pins"] and dpin not in seen and net and not net.startswith("1'b"):
                seen.add(dpin)
                out.append(rec("IOLP.pin", "LIFT_ONLY", f"{dpin}=-", f"{dpin}={net}", "lift"))
    return out


# -------------------------------------------------------------------- PIO ---
# Input BASE_TYPE options added by db_overrides._add_vccio_input_types: (bank VCCIO the pad bits encode, Diamond-side type)
_PAD_VCCIO = {"INPUT_LVCMOS25R33": "3.3", "INPUT_LVCMOS33R25": "2.5"}
_PAD_VCCIO_STD = {"INPUT_LVCMOS25R33": "INPUT_LVCMOS25", "INPUT_LVCMOS33R25": "INPUT_LVCMOS33"}


def pio_fields(comp, dbroot, pc, rc, ghostfix, ident_ctx=None):
    r, c, letter = rc
    f = P.config_fields(comp["config"])
    tt = pc.tile_type.get((r, c))
    tenum = ghostfix(pc.enums.get((r, c), {}))
    if tt is None or not tt.startswith("PIC_"):
        return [rec("PIO.tile", "MISMATCH", comp["site"], tt, "decode")]
    pre = f"PIO{letter}."
    _a, ib, _t = segs(f.get("IOBUF", ""))
    out = []
    for k in ("PULLMODE", "DRIVE", "SLEWRATE", "OPENDRAIN"):
        if k in ib:
            x = enum_rec(dbroot, tt, tenum, f"PIO.{k}", pre + k, ib[k])
            if (k == "DRIVE" and x["verdict"] in ("LIFT_MISSING", "MISMATCH")
                    and _FIXED_DRIVE.get(tenum.get(pre + "BASE_TYPE")) == ib[k]):
                # Diamond reports a fixed DRIVE for these; the pad bits are identical for LPF DRIVE 4/8/12/16
                x = rec("PIO.DRIVE", "MATCH", ib[k], "(fixed by IO_TYPE)", "decode")
            if k == "DRIVE" and x["verdict"] == "LIFT_MISSING":
                bt = tenum.get(pre + "BASE_TYPE") or ""
                if bt.startswith("INPUT_"):
                    # output enable (F2B36) clear: Diamond BIDIR with tri-state held high, no drive bits (3/3 bb_ts_high)
                    x = rec("PIO.DRIVE", "NOT_IN_BITSTREAM", ib[k], bt, "decode")
                elif ib[k] in ("16", "24") and tenum.get(pre + "OPENDRAIN") == "ON":
                    # DRIVE 16 (LVCMOS12/15/18/33) / 24 (LVCMOS25): Diamond emits OPENDRAIN ON and no drive bits (#204, coverage5 od16_*, lvdrive_*)
                    x = rec("PIO.DRIVE", "NOT_IN_BITSTREAM", ib[k], "(encoded as OPENDRAIN ON)", "decode")
            out.append(x)
        elif k == "OPENDRAIN":
            x = enum_rec(dbroot, tt, tenum, "PIO.OPENDRAIN", pre + k, "OFF")
            # BASE_TYPE/DRIVE/PULLMODE share OFF's bits, so OFF never decodes; ON would
            if x["verdict"] == "LIFT_MISSING":
                x = rec("PIO.OPENDRAIN", "MATCH", "OFF", "(no ON option decoded)", "decode")
            out.append(x)
    if "BANK_VCCIO" in ib and ident_ctx is not None:
        pad_v = _PAD_VCCIO.get(tenum.get(pre + "BASE_TYPE"))   # input standard read against another VCCIO: pad bits carry it (#218)
        x = cmp_val("PIO.BANK_VCCIO", ib["BANK_VCCIO"], pad_v or ident_ctx(pc, r, c), "decode")
        if x["verdict"] == "LIFT_MISSING" and ib["BANK_VCCIO"] == "3.3" and ib.get("IO_TYPE"):
            d_ = "BIDIR" if f.get("PADDI", _OFF) != _OFF and f.get("DATAMUX", _OFF) != _OFF else \
                "IN" if f.get("PADDI", _OFF) != _OFF else "OUT"
            pr = vccio_twin_proof(tt, ib["IO_TYPE"], d_)
            if pr:     # L/T/R bank tiles encode 2.5 == 3.3: the 2.5 V Diamond twin is bit-identical (#218)
                x = rec("PIO.BANK_VCCIO", "NOT_IN_BITSTREAM", "3.3", f"2.5 twin {pr['v2_5']} identical", "decode")
        out.append(x)
    if ib.get("HYSTERESIS", "NA") != "NA":
        out.append(enum_rec(dbroot, tt, tenum, "PIO.HYSTERESIS", pre + "HYSTERESIS", ib["HYSTERESIS"]))
    if "CLAMP" in ib and ib["CLAMP"] in ("ON", "PCI") and f.get("PADDI", _OFF) == _OFF \
            and pre + "CLAMP" not in tenum:
        # output-only pad: 16/16 PCI33 outputs (Diamond CLAMP=ON) have F4B41 clear, no other output carries CLAMP
        out.append(rec("PIO.CLAMP", "NOT_IN_BITSTREAM", ib["CLAMP"], tenum.get(pre + "CLAMP", "OFF"), "decode"))
    elif "CLAMP" in ib:
        out.append(enum_rec(dbroot, tt, tenum, "PIO.CLAMP", pre + "CLAMP",
                                "PCI" if ib["CLAMP"] == "ON" and "ON" not in tile_enums(dbroot, tt)[pre + "CLAMP"][1]
                                else ib["CLAMP"]))
    has_in = f.get("PADDI", _OFF) != _OFF
    has_out = f.get("DATAMUX", _OFF) != _OFF
    ours_bt = tenum.get(pre + "BASE_TYPE")
    ident = None
    if ident_ctx is not None:
        raw = [(k, v) for k, v in pc.enums.get((r, c), {}).items() if k.startswith(pre)]
        ident = identity_class(tt, raw, ident_ctx(pc, r, c))
    if "IO_TYPE" in ib:
        want = ib["IO_TYPE"]
        if ours_bt is None:
            out.append(rec("PIO.IO_TYPE", "LIFT_MISSING", want, None, "decode"))
        elif ours_bt == "FAILSAFE_RCV":
            # hard-IP-owned pad: only F4B39 set, no standard bits (6/6 cfgspi pads, Diamond LVCMOS33 BIDIR)
            out.append(rec("PIO.IO_TYPE", "NOT_IN_BITSTREAM", want, ours_bt, "decode"))
        else:
            opts = tile_enums(dbroot, tt)[pre + "BASE_TYPE"][1]
            full = ours_bt.split("_", 1)[0] + "_" + want      # LVCMOS33 and LVTTL33 share bits
            same = full == ours_bt or (full in opts and opts[full] == opts.get(ours_bt)) or full == _PAD_VCCIO_STD.get(ours_bt)
            v = "MATCH" if same else "MISMATCH"
            if v == "MISMATCH" and ident and want in ident["io_types"]:
                v = "BIT_IDENTICAL"       # another Diamond IO_TYPE and this one share these exact pad bits
            out.append(rec("PIO.IO_TYPE", v, want, ours_bt, "decode"))
    if has_in or has_out:
        want = "BIDIR" if has_in and has_out else "INPUT" if has_in else "OUTPUT"
        if ours_bt is None and ib.get("PERSISTENT") == "ON":
            # sysCONFIG-owned pad (PERSISTENT=ON, no IO_TYPE): no PIO standard bits (syscfg_mstspi_enable pad 27)
            out.append(rec("PIO.dir", "NOT_IN_BITSTREAM", want, None, "decode"))
        elif ours_bt is None:
            out.append(rec("PIO.dir", "LIFT_MISSING", want, None, "decode"))
        else:
            # FAILSAFE_RCV alone = hard-IP-owned pad (output enable F2B36 clear); Diamond: BIDIR in 96/96 (#204)
            have = "BIDIR" if ours_bt == "FAILSAFE_RCV" else ours_bt.split("_", 1)[0]
            v = "MATCH" if have == want else "MISMATCH"
            if v == "MISMATCH" and ident and want in ident["dirs"]:
                v = "BIT_IDENTICAL"
            out.append(rec("PIO.dir", v, want, ours_bt, "decode"))
    if f.get("ODMUX", _OFF) != _OFF:
        # ODMUX TRIMUX = pad driver enabled by the tri-state path; 1 = enable constant-off (F2B36 clear, INPUT_* type)
        if ours_bt is None and ib.get("PERSISTENT") == "ON":
            # sysCONFIG-owned pad without standard bits (same case as PIO.dir below)
            out.append(rec("PIO.ODMUX", "NOT_IN_BITSTREAM", f["ODMUX"], None, "decode"))
        elif ours_bt is None:
            out.append(rec("PIO.ODMUX", "LIFT_MISSING", f["ODMUX"], None, "decode"))
        else:
            out.append(cmp_val("PIO.ODMUX", f["ODMUX"], "1" if ours_bt.startswith("INPUT_") else "TRIMUX", "decode"))
    fn = re.match(r"^SYSCONFIG_PIN_(\w+)$", comp.get("name") or "")
    if ib.get("PERSISTENT") == "ON" or fn:
        # PERSISTENT is a SYSCONFIG port enable (CFG1 SLAVE/MASTER_SPI_PORT), not a pad bit (lifters/machxo2_cfgprims.py)
        from lifters import machxo2_cfgprims
        have = "ON" if fn and fn.group(1) in machxo2_cfgprims.persistent_pads(pc) else "OFF"
        out.append(rec("PIO.PERSISTENT", "MATCH" if have == ib.get("PERSISTENT", "OFF") else "MISMATCH",
                       ib.get("PERSISTENT", "OFF"), have, "decode"))
    for lab, ename, dval, ours in (
            ("DATAMUX", None, f.get("DATAMUX"),
             "IOLDO" if "IOLDO" in (tenum.get(pre + "DATAMUX_ODDR"), tenum.get(pre + "DATAMUX_OREG"))
             or tenum.get(f"IOLOGIC{letter}.MODE") in ("ODDR2", "ODDR4") else "PADDO"),   # no PIO bit in ODDR2/4
            ("TRIMUX", None, (f.get("TRIMUX") or "").split(":")[0] or None,
             "IOLTO" if tenum.get(pre + "TRIMUX_TSREG") == "IOLTO" else "PADDT"),
            ("PGMUX", pre + "PGMUX", f.get("PGMUX"), None)):
        if dval in (None, _OFF):
            continue
        if ename:
            out.append(enum_rec(dbroot, tt, tenum, f"PIO.{lab}", ename, dval))
        else:
            out.append(rec(f"PIO.{lab}", "MATCH" if dval == ours else "MISMATCH", dval, ours, "decode"))
    return out


def pio_pins(comp, rc, lift, design, d2l, io_cells, pc):
    """PIO.pin: the net on each pad pin (PADDI = pad -> fabric, PADDO = fabric -> pad) vs the lift's net at the
    pad's fabric joint node (JQ in / JA out)."""
    r, c, letter = rc
    out = []
    from lifters import machxo2_lift as _ML
    ts_net = _ML.pad_tristate(design, lift, pc, r, c, letter)[0]
    tv = segs(P.config_fields(comp["config"]).get("TRIMUX", ""))[2].get("PADDT")
    if tv in ("0", "1"):         # PADDT tied: an unrouted JPADDT node reads 0
        k = ts_net[-1] if ts_net and ts_net.startswith("1'b") else None
        out.append(const_rec("PIO.tie", "PADDT", tv, {"net": ts_net, "const": 0 if ts_net is None else
                                                      (int(k) if k else None)}))
    if comp["pins"].get("PADDT"):
        out.append(net_rec("PIO.pin", "PADDT", comp["pins"]["PADDT"], ts_net, d2l))
    for pin, direction in (("PADDI", "in"), ("PADDO", "out")):
        dn = comp["pins"].get(pin)
        if not dn:
            continue
        key = lift.pad_fabric_node(r, c, letter, direction)
        ours = design.net_name.get(design.dsu.find(key)) if key is not None and key in design.dsu.p else None
        dl = [x for x in io_cells.get(rc) or [] if x["prim"] == "DELAYE"]
        if dl and direction == "in":
            ours = dl[0]["pins"]["A"]["net"]      # PADDI is the DELAYE input; the JQ node is its delayed output
        elif ours is None and direction == "in":
            ours = d2l.get(dn)           # pad boundary net, named by package pin
        x = net_rec("PIO.pin", pin, dn, ours, d2l)
        if x:
            out.append(x)
    return out


# ------------------------------------------------------- hard IP / config ---
# Diamond comp type -> (enum prefix | None, {Diamond param: decoded enum suffix}, vendor module)
_HIP = {
    "OSC": ("OSCH", {"NOM_FREQ": "NOM_FREQ"}, "OSCH"),
    "SED": ("SED", {"SED_CLK_FREQ": "CLK_FREQ"}, "SEDFA"),
    "PCNTR": ("PCNTR", {"STDBYOPT": "STDBYOPT", "TIMEOUT": "TIMEOUT", "WAKEUP": "WAKEUP", "POROFF": "POROFF"},
              "PCNTR"),
    "JTAG": ("JTAG", {"ER1": "ER1", "ER2": "ER2"}, "JTAGF"),
}


def all_enums(pc, prefix):
    out = {}
    for en in pc.enums.values():
        for k, v in en.items():
            if k.startswith(prefix + "."):
                out[k[len(prefix) + 1:]] = v
    return out


def lifted_cells(pc, dbroot, resolve=None):
    from lifters import machxo2_cfgprims
    return machxo2_cfgprims.cells(pc, dbroot, resolve=resolve)


def hip_fields(comp, pc, dbroot=None, resolve=None, dnet_to_lift=None, pad_net=None, twin_proven=False):
    # dbroot: bits.db defaults for config-block prims; resolve + dnet_to_lift: per-pin net check (#206)
    t = comp["type"]
    f = P.config_fields(comp["config"])
    out = []
    if t == "GSR":
        have = all_enums(pc, "GSR")
        out.append(cmp_val("HIP.GSR.GSRMODE", f.get("GSRMODE"), have.get("GSRMODE"), "decode"))
        if f.get("SYNCMODE"):     # decoded enums list only non-default options: absent = bits.db default
            dflt = tile_enums(dbroot, "CFG0").get("GSR.SYNCMODE", (None,))[0] if dbroot else None
            out.append(cmp_val("HIP.GSR.SYNCMODE", f["SYNCMODE"], have.get("SYNCMODE", dflt), "decode"))
        return out
    if t.endswith("CLKDIV"):
        have = all_enums(pc, comp["site"])
        mode = f.get("MODE", "CLKDIVC")
        _a, p, _t = segs(f.get(mode, ""))
        dv = p.get("DIV", vendor_defaults(mode).get("DIV", "2.0"))
        out.append(cmp_val("HIP.CLKDIV.DIV", dv, have.get("DIV"), "decode"))
        return out
    if t in ("DQSDLL", "DLLDEL"):
        return dll_fields(comp, pc, dbroot, resolve, dnet_to_lift, f, pad_net)
    if t in _HIP:
        pref, pm, mod = _HIP[t]
        mode = f.get("MODE", mod)
        _a, p, _t = segs(f.get(mode, ""))
        dflt = vendor_defaults(mode)
        if t == "JTAG":
            # ncd config string lists a JTAGF flag only when ENABLED (er1 vs er1er2 specimens); omitted = DISABLED
            dflt = {"ER1": "DISABLED", "ER2": "DISABLED"}
        recs = [h for h in lifted_cells(pc, dbroot, resolve) if h["prim"] in (mode, mod)]
        if not recs:
            return [rec(f"HIP.{t}.present", "LIFT_MISSING", t, None, "lift")]
        out.append(rec(f"HIP.{t}.present", "MATCH", t, recs[0]["prim"], "lift"))
        for dk, ek in pm.items():
            if dk not in p and dk not in dflt:
                continue
            dv = p.get(dk, dflt.get(dk))
            out.append(cmp_val(f"HIP.{t}.{dk}", dv, recs[0]["params"].get(dk), "lift"))
        if resolve and dnet_to_lift is not None:
            # every Diamond-connected pin and every lifted routed pin; a Diamond net we lack = LIFT_MISSING
            lp = recs[0]["pins"]
            for pin in sorted(set(comp["pins"]) | {k for k, v in lp.items() if v["net"]}):
                x = net_rec("HIP.pin", f"{t}.{pin}", comp["pins"].get(pin), (lp.get(pin) or {}).get("net"),
                            dnet_to_lift)
                if x:
                    out.append(x)
            if t == "JTAG":
                # JTDO1/2 tied 0: an input pin with no routed fabric net reads 0 (#204)
                for tpin, tv in sorted(_t.items()):
                    d = lp.get(tpin)
                    if d is None or any(n.startswith(f"{tpin}: no fabric wire") for n in recs[0]["not_lifted"]):
                        out.append(rec("HIP.JTAG.tie", "LIFT_MISSING", f"{tpin}={tv}", None, "lift"))
                    else:
                        out.append(const_rec("HIP.JTAG.tie", tpin, tv,
                                             {"net": d["net"], "const": 0 if d["net"] is None else None}))
        return out
    if t in _CLKPRIM:
        return clkprim_fields(comp, pc, f, twin_proven)
    # no lifter record, no decoded enum surfaced by the lift for this primitive
    return [rec(f"HIP.{t}.present", "LIFT_MISSING", f.get("MODE", t), None, "lift")]


# DQSDLLC.FIN is not in the bitstream: coverage6 dll_def (FIN=100) and dll_fin25 (FIN=25) decode identically (#212).
_DLL_NIB = {"DQSDLL": ("FIN",), "DLLDEL": ()}
_DLL_PARAMS = {"DQSDLL": ("GSR", "LOCK_SENSITIVITY", "FORCE_MAX_DELAY"), "DLLDEL": ("DEL_ADJ", "DEL_VAL")}


def dll_fields(comp, pc, dbroot, resolve, dnet_to_lift, f, pad_net=None):
    """DQSDLLC / DLLDELC: cell presence, bitstream params, per-pin nets (lifters/machxo2_dll.py)."""
    from lifters import machxo2_dll as D
    t = comp["type"]
    mode = f.get("MODE", "DQSDLLC" if t == "DQSDLL" else "DLLDELC")
    _a, p, _t = segs(f.get(mode, ""))
    dflt = vendor_defaults(mode)
    recs = [r for r in D.cells(pc, resolve, dbroot, "LCMXO2-1200", "MachXO2", pad_net)
            if r["name"] == comp["site"]]
    if not recs:
        return [rec(f"HIP.{t}.present", "LIFT_MISSING", comp["site"], None, "lift")]
    cell = recs[0]
    out = [rec(f"HIP.{t}.present", "MATCH", comp["site"], cell["name"], "lift")]
    for k in _DLL_NIB[t]:
        if k in p or k in dflt:
            out.append(rec(f"HIP.{t}.{k}", "NOT_IN_BITSTREAM", p.get(k, dflt.get(k)), None, "decode"))
    for k in _DLL_PARAMS[t]:
        out.append(cmp_val(f"HIP.{t}.{k}", p.get(k, dflt.get(k)), cell["params"].get(k), "lift"))
    if resolve and dnet_to_lift is not None:
        for pin in sorted(set(comp["pins"]) | {k for k, v in cell["pins"].items() if v["net"]}):
            x = net_rec("HIP.pin", f"{t}.{pin}", comp["pins"].get(pin), (cell["pins"].get(pin) or {}).get("net"),
                        dnet_to_lift)
            if x:
                out.append(x)
    return out


# Diamond comp type -> vendor prim recorded by lifters/machxo2_clkprim.py
_CLKPRIM = {"TSALL": "TSALL", "START": "START", "DCC": "DCCA", "DCM": "DCMA", "ECLKSYNC": "ECLKSYNCA",
            "ECLKBRIDGECS": "ECLKBRIDGECS", "PLLREFCS": "PLLREFCS", "CLKFBBUF": "CLKFBBUFA"}
_SITE_MATCHED = {"DCC", "DCM", "ECLKSYNC", "ECLKBRIDGECS", "CLKFBBUF"}


def clkprim_fields(comp, pc, f, twin_proven=False):
    from lifters import machxo2_clkprim as K
    t = comp["type"]
    recs = K.cells(pc, None, os.environ["TRELLIS_DBROOT"])
    hit = [r for r in recs if r["prim"] == _CLKPRIM[t]
           and (t not in _SITE_MATCHED or r["name"] == comp["site"])]
    if hit:
        out = [rec(f"HIP.{t}.present", "MATCH", comp["site"], hit[0]["name"], "decode")]
        if t == "TSALL":      # TSALL.TSALL INV <=> pin tied 1 (tsall_const1 vs tsall_const0 decode differently)
            tv = segs(f.get("TSALL", ""))[2].get("TSALL")
            if tv in ("0", "1"):
                out.append(const_rec("HIP.TSALL.tie", "TSALL", tv, hit[0]["pins"]["TSALL"]))
        if t == "ECLKSYNC":
            m = re.search(r"STOP=(\d)", comp["config"])
            stop = m.group(1) if m else ("1" if str(comp.get("pins", {}).get("STOP", "")).startswith("VCC") else "0")
            out.append(cmp_val("HIP.ECLKSYNC.STOP", stop, hit[0]["params"]["STOP"], "decode"))
        return out
    why = K.undecidable(t, comp["config"], pc, recs)
    if t == "ECLKSYNC" and isinstance(twin_proven, dict) and comp["name"] in twin_proven:
        # twin_proven: comp -> proof reason from machxo2_cell_twin_proofs.json (None = chain without a proof row, #216)
        why = twin_proven[comp["name"]] if "STOP=0" in comp["config"] else None
    if why:
        return [rec(f"HIP.{t}.present", "UNDECIDABLE", comp["site"], why, "decode")]
    return [rec(f"HIP.{t}.present", "LIFT_MISSING", comp["site"], None, "decode")]


def efb_fields(comp, pc):
    import efb_decode
    f = P.config_fields(comp["config"])
    _a, p, _t = segs(f.get("EFB", ""))
    dflt = vendor_defaults("EFB")
    rows = [(sel, "", len(pl), pl) for sel, pl in pc.efb_blocks.items()]
    attrs, _unex, _notes = efb_decode.decode(rows)
    out = []
    spi_on = p.get("EFB_SPI") == "ENABLED"
    for k in sorted(set(p) | {"EFB_I2C1", "EFB_I2C2", "EFB_SPI", "EFB_TC", "EFB_UFM", "EFB_WB_CLK_FREQ"}):
        dv = p.get(k, dflt.get(k))
        if k in NOT_IN_BITSTREAM:
            out.append(rec(f"EFB.{k}", "NOT_IN_BITSTREAM", dv, None, "decode"))
            continue
        if k.startswith("SPI_") and not spi_on:
            continue
        out.append(cmp_val(f"EFB.{k}", dv, attrs.get(k), "lift"))
    if spi_on:
        for k in sorted(k for k in attrs if k.startswith("SPI_") and k not in p):
            out.append(cmp_val(f"EFB.{k}", dflt.get(k), attrs[k], "lift"))
    return out
