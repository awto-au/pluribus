"""MachXO2 sysCLOCK PLL -> EHXPLLJ primitive record (issue #104, #127).

Parameters come from the decoded GPLL tile; pin wiring from the tile's `.fixed_conn` table
(`S<n>E<m>_` = tile n rows south / m columns east of the PLL tile).  Settings that are
tool-derived or off-chip are reported in `not_lifted`, never guessed.
"""
import json
import re
from pathlib import Path

# EHXPLLJ parameters accepted by LSE (cae_library/synthesis/verilog/machxo2.v) that the tile encodes.
# INT_LOCK_STICKY and FIN exist only in the simulation model, so they are not emitted.
_DIV = ("CLKI_DIV", "CLKFB_DIV", "CLKOP_DIV", "CLKOS_DIV", "CLKOS2_DIV", "CLKOS3_DIV")
_WORD_PARAMS = ("CLKOP_CPHASE", "CLKOS_CPHASE", "CLKOS2_CPHASE", "CLKOS3_CPHASE",
                "CLKOP_FPHASE", "CLKOS_FPHASE", "CLKOS2_FPHASE", "CLKOS3_FPHASE",
                "PREDIVIDER_MUXA1", "PREDIVIDER_MUXB1", "PREDIVIDER_MUXC1", "PREDIVIDER_MUXD1",
                "PLL_LOCK_MODE", "FRACN_DIV")
_ENUM_PARAMS = ("CLKOP_ENABLE", "CLKOS_ENABLE", "CLKOS2_ENABLE", "CLKOS3_ENABLE", "FEEDBK_PATH",
                "PLL_USE_WB", "CLKOP_TRIM_POL", "CLKOS_TRIM_POL", "CLKOP_TRIM_DELAY",
                "CLKOS_TRIM_DELAY", "VCO_BYPASS_A0", "VCO_BYPASS_B0", "VCO_BYPASS_C0",
                "VCO_BYPASS_D0", "FRACN_ENABLE", "DPHASE_SOURCE",
                "OUTDIVIDER_MUXA2", "OUTDIVIDER_MUXB2", "OUTDIVIDER_MUXC2", "OUTDIVIDER_MUXD2",
                "STDBY_ENABLE", "MRST_ENA", "PLLRST_ENA", "INTFB_WAKE")
# Loop-filter words Diamond takes as synthesis attributes, not #() parameters; left out, the
# rebuild gets 0 and LOCK never asserts (#100: an attributed build's tile matched the source's).
SYNTH_ATTRS = ("ICP_CURRENT", "LPF_RESISTOR")
# Words the tool derives from the frequency plan (not HDL parameters).
TOOL_DERIVED = {"GMC_TEST", "LPF_CAPACITOR", "KVCO", "GMC_GAIN",
                "FREQ_LOCK_ACCURACY", "MFG_ENABLE_FILTEROPAMP", "MFG_GMCREF_SEL",
                "MFG1_TEST", "MFG2_TEST", "MFG_EN_UP", "MFG_FLOAT_ICP", "MFG_FORCE_VFILTER",
                "MFG_GMC_PRESET", "MFG_GMC_RESET", "MFG_ICP_TEST", "MFG_LF_PRESET",
                "MFG_LF_RESET", "MFG_LF_RESGRND", "CLOCK_ENABLE_PORTS", "MODE",
                "FRACN_ORDER"}
OUT_PINS = {"CLKOP": 0, "CLKOS": 1, "CLKOS2": 2, "CLKOS3": 3}   # -> G_J<L|R>PLLCLK<n>
_PIN = re.compile(r"^(?:S(\d+))?(?:E(\d+))?_?(J\w+)$")
_cache = {}
_def_cache = {}


def enum_defaults(dbroot, family, tiletype):
    """{enum: default value} from the `.config_enum NAME DEFAULT` headers; the decode omits defaults."""
    key = (str(dbroot), family, tiletype)
    if key not in _def_cache:
        txt = (Path(dbroot) / family / "tiledata" / tiletype / "bits.db").read_text()
        _def_cache[key] = {m[0]: m[1] for m in re.findall(r"^\.config_enum (\S+) (\S+)$", txt, re.M)}
    return _def_cache[key]


def pin_table(dbroot, family, tiletype):
    """({pin: (drow, dcol, wire)} inputs, {pin: (drow, dcol, wire)} outputs) from bits.db."""
    key = (str(dbroot), family, tiletype)
    if key in _cache:
        return _cache[key]
    ins, outs = {}, {}
    for line in (Path(dbroot) / family / "tiledata" / tiletype / "bits.db").read_text().splitlines():
        if not line.startswith(".fixed_conn "):
            continue
        dst, src = line.split()[1:3]
        md, ms = _PIN.match(dst), _PIN.match(src)
        if dst.endswith("_PLL") and md and ms and not src.endswith("_PLL") and "EFB" not in src:
            pin = md.group(3)[1:-4]
            ins[pin] = (int(ms.group(1) or 0), int(ms.group(2) or 0), ms.group(3))
        elif src.endswith("_PLL") and md and ms and not dst.endswith("_PLL"):
            pin = ms.group(3)[1:-4]
            outs[pin] = (int(md.group(1) or 0), int(md.group(2) or 0), md.group(3))
    _cache[key] = (ins, outs)
    return ins, outs


def dedicated_clki_pin(dbroot, family, device, package, side):
    """Package pin of the PLL's dedicated reference input (iodb function <side>_GPLLT_IN), or None."""
    iodb = json.loads((Path(dbroot) / family / device / "iodb.json").read_text())
    want = f"{side}_GPLLT_IN"
    for m in iodb["pio_metadata"]:
        if m.get("function") == want:
            for pin, loc in iodb["packages"].get(package, {}).items():
                if (loc["row"], loc["col"], loc["pio"]) == (m["row"], m["col"], m["pio"]):
                    return int(pin)
    return None


def route_through_tiles(pc):
    """GPLL tiles that carry a clock through the REFCLK bypass without a PLL cell (#221).
    Diamond routes a USE SECONDARY NET fabric-pad clock pad -> REFCLK0 -> CLKI_PLL -> JCLKOP_PLL ->
    G_JLPLLCLK -> VPRXCLKI; the tile then holds only MODE/CLKOP_ENABLE/OUTDIVIDER_MUXA2=REFCLK and
    no CLKFB arc.  Every EHXPLLJ cell routes its feedback (CLKFB arc).  Those tiles are wire, not a bel."""
    # internal feedback (FEEDBK_PATH INT_*) has no CLKFB arc either: V07's PLL is INT_DIVD
    return {rc for rc, tt in pc.tile_type.items()
            if "GPLL" in tt and (en := pc.enums.get(rc, {})).get("MODE") == "EHXPLLJ"
            and any(en.get(f"OUTDIVIDER_MUX{x}2") == "REFCLK" for x in "ABCD")
            and not str(en.get("FEEDBK_PATH", "")).startswith("INT_")
            and not any((r, c) == rc and sink.endswith("CLKFB") for (r, c, sink, _s) in pc.arcs)}


def cells(pc, lift, design, resolve, dbroot, family="MachXO2", device=None, package=None):
    """[{name, prim, params, pins, not_lifted}] for each GPLL tile of the design."""
    rc_to_name = {rc: n for n, rc in lift.tile_rc.items()}
    res = []
    route_thru = route_through_tiles(pc)
    for (r, c), ttype in sorted(pc.tile_type.items()):
        if "GPLL" not in ttype or (r, c) in route_thru:
            continue
        en, wd = pc.enums.get((r, c), {}), pc.words.get((r, c), {})
        if en.get("MODE") != "EHXPLLJ":
            continue
        nl = []
        # a word absent from the decode is all-zero: DIV word 0 -> divide by 1
        params = {k: (int(wd[k], 2) if k in wd else 0) + 1 for k in _DIV}
        for k in (*_WORD_PARAMS, *SYNTH_ATTRS):
            params[k] = int(wd[k], 2) if k in wd else 0
        dflt = enum_defaults(dbroot, family, ttype)
        for k in _ENUM_PARAMS:
            v = en.get(k, None if k == "FEEDBK_PATH" else dflt.get(k))
            if v is not None:
                params[k] = int(v) if v.isdigit() else v
        # CLKOP/CLKOS_TRIM_DELAY share bit F2B15: one side's nonzero delay makes the other decode _NONE_
        for a, b in (("CLKOS", "CLKOP"), ("CLKOP", "CLKOS")):
            if params.get(f"{a}_TRIM_DELAY") == "_NONE_" and isinstance(params.get(f"{b}_TRIM_DELAY"), int) \
                    and params[f"{b}_TRIM_DELAY"] > 0:
                params[f"{a}_TRIM_DELAY"] = 0
        pins = {}
        side = "L" if ttype.endswith("L0") or "_L" in ttype else "R"
        ins, outs = pin_table(dbroot, family, ttype)
        # outputs: the global-clock wire G_J<side>PLLCLK<n> is the PLL output root
        for out, n in OUT_PINS.items():
            net = None
            for (ar, ac, sink, src) in pc.arcs:
                if src == f"G_J{side}PLLCLK{n}":
                    net = resolve(ar, ac, sink)
                    if net:
                        break
            if net is None and out in outs:
                # unrouted global: the PLL output reaches fabric through its JF<n> fixed conn (#204)
                dr, dc, wire = outs[out]
                net = resolve(r + dr, c + dc, wire)
            pins[out] = {"dir": "out", "net": net}
        # reference clock: mux S1E1_REFCLK0 source
        refsrc = next((s for (ar, ac, sk, s) in pc.arcs if (ar, ac) == (r, c) and sk.endswith("REFCLK0")), None)
        if refsrc is None:
            pins["CLKI"] = {"dir": "in", "net": None}
            nl.append("reference clock mux not routed (internal oscillator or unrouted)")
        else:
            pins["CLKI"] = {"dir": "in", "net": resolve(r, c, refsrc)}
            # REFCLK1 routed = a PLLREFCS cell sits between the mux pair and CLKI_PLL (own net)
            ref1 = next((sk for (ar, ac, sk, _s) in pc.arcs if (ar, ac) == (r, c) and sk.endswith("REFCLK1")), None)
            if ref1 is not None:
                pins["CLKI"]["net"] = resolve(r, c, ref1[:-len("REFCLK1")] + "CLKI_PLL")
            # JREFCLK3 selects the dedicated <side>_GPLLT_IN pad: CLKI has to sit on that package pin
            if refsrc.endswith("JREFCLK3") and device and package:
                pins["CLKI"]["pad_pin"] = dedicated_clki_pin(dbroot, family, device, package, side)
        if "FEEDBK_PATH" not in params:
            # no INT_DIV bits: the path is the net on the CLKFB pin (own output, else user logic)
            fsrc = next((s for (ar, ac, sk, s) in pc.arcs if (ar, ac) == (r, c) and sk.endswith("CLKFB")), None)
            fnet = resolve(r, c, fsrc) if fsrc else None
            # CLKOP unloaded: CLKOP loopback and a tied-off USERCLOCK have identical bits; CLKOP rebuilds the same
            params["FEEDBK_PATH"] = next((o for o in OUT_PINS if fnet and pins[o]["net"] == fnet),
                                         "CLKOP" if pins["CLKOP"]["net"] is None else "USERCLOCK")
            if params["FEEDBK_PATH"] == "USERCLOCK":
                pins["CLKFB"] = {"dir": "in", "net": fnet}
        fb = params["FEEDBK_PATH"]
        if fb in ("INT_DIVA", "INT_DIVB", "INT_DIVC"):
            # internal divider -> CLKFB: decoded CLKFB mux selects CLKINTFB; that net is the feedback (#204)
            isrc = next((s for (ar, ac, sk, s) in pc.arcs
                         if (ar, ac) == (r, c) and sk.endswith("CLKFB") and s.endswith("CLKINTFB")), None)
            if isrc:
                pins["CLKINTFB"] = {"dir": "out", "net": resolve(r, c, isrc)}
        if fb not in ("INT_DIVD", "CLKOP", "USERCLOCK") and not (pins.get("CLKINTFB") or {}).get("net"):
            nl.append(f"FEEDBK_PATH {fb}: feedback wiring not lifted")
        for pin, (dr, dc, wire) in ins.items():
            nm = {"ENCLKOP": "ENCLKOP", "ENCLKOS": "ENCLKOS", "ENCLKOS2": "ENCLKOS2",
                  "ENCLKOS3": "ENCLKOS3", "LOADREG": "LOADREG", "PHASEDIR": "PHASEDIR",
                  "PHASESEL0": "PHASESEL0", "PHASESEL1": "PHASESEL1", "PHASESTEP": "PHASESTEP",
                  "PLLWAKESYNC": "PLLWAKESYNC", "RESETC": "RESETC", "RESETD": "RESETD",
                  "RESETM": "RESETM", "RST": "RST", "STDBY": "STDBY"}.get(pin)
            if nm:
                pins[nm] = {"dir": "in", "net": resolve(r + dr, c + dc, wire)}
        for pin, (dr, dc, wire) in outs.items():
            nm = {"LOCK": "LOCK", "INTLOCK": "INTLOCK", "REFCLK": "REFCLK", "DPHSRC": "DPHSRC"}.get(pin)
            if nm:
                pins[nm] = {"dir": "out", "net": resolve(r + dr, c + dc, wire)}
        for k in sorted(set(wd) | set(en)):
            if k in TOOL_DERIVED:
                continue
            if k not in params and k not in (*_DIV, *_WORD_PARAMS, *_ENUM_PARAMS):
                nl.append(f"setting {k}={wd.get(k) or en.get(k)} has no parameter mapping")
        nl.append("FIN / frequency plan is off-chip (not in the bitstream); tool-derived words "
                  + ",".join(sorted(k for k in wd if k in TOOL_DERIVED)) + " follow from it")
        res.append({"name": f"R{r}C{c}", "prim": "EHXPLLJ", "params": params, "pins": pins,
                    "not_lifted": nl})
    return res
