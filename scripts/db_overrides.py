#!/usr/bin/env python3
"""Pluribus-owned MachXO2 tile-DB corrections (issue #29).

The external prjtrellis MachXO2 tile database has a handful of decoder gaps.
Rather than hand-edit that database — which is outside pluribus's scope and
would be lost on any re-clone/rebuild — pluribus carries the corrections here
and the native decoder (`native_tile_decode.get_tile_type`) applies them on top
of the freshly-parsed base tiledata. Each correction is backed by corpus
evidence gathered across the diamond-fuzz set; see issue #29.

Format:
    {family: {tiletype: {"enum_options": {enum_name: {option: "F1B33 F1B34"}}}}}

An option's bit string (space-separated `[!]F<frame>B<bit>` tokens, same syntax
as bits.db) REPLACES that option's bit group when the option already exists, or
ADDS the option when it does not. Only the named options are touched; every
other option, word, and mux in the tile is left exactly as the base DB has it.
"""

import re

# family -> tiletype -> {"enum_options": {enum: {option: bit-token string}}}
OVERRIDES = {
    "MachXO2": {
        # PLL CLKFB mux: code 011 is CLKINTFB, not G_TECLK1 (#109): Diamond
        # routes CLKINTFB -> CLKFB in all 1,074 FEEDBK_PATH=INT_DIVA targets.
        "GPLL_L0": {"muxes": {"S1E1_CLKFB": {
            "G_TECLK1": None, "S1E1_CLKINTFB": "F2B26 F2B27"}}},
        "GPLL_R0": {"muxes": {"S1W1_CLKFB": {
            "G_TECLK1": None, "S1W1_CLKINTFB": "F2B15 F2B16"}}},
        # EBR1 mode + position (corrects #29 gap 1 and #62 gap 2).
        # MODE = F0B13 F1B8 F1B20 F1B21 F1B22 (set in every active EBR1 tile);
        # FIFO8KB adds F1B0.  DP8KC and PDPW8KC encode identically, so the
        # decoder cannot tell them apart.
        # F1B32..F1B35 is a 4-bit position code (EBR 3..9 left to right on
        # LCMXO2-1200), not a mode field: the earlier F1B33+F1B34 / F1B32 rules
        # held only for the two sites the fuzz corpus used (V07 bitstream:
        # 5 of 7 blocks left MODE undecoded).  Carries no configuration.
        "EBR1": {"enum_options": {
            "EBR.MODE": {
                "DP8KC":   "F0B13 F1B8 F1B20 F1B21 F1B22",
                "FIFO8KB": "F0B13 F1B0 F1B8 F1B20 F1B21 F1B22",
                "PDPW8KC": "F0B13 F1B8 F1B20 F1B21 F1B22",
            },
            "EBR.SITE_ID": {
                str(v): " ".join(("" if v >> i & 1 else "!") + f"F1B{32 + i}" for i in range(4))
                for v in range(1, 16)
            },
        }},
        # Item 5 — CIB_CFG2 F3B0: EFB_ENABLE flag (issue #62).
        # F3B0 is set whenever any EFB peripheral (I2C, SPI, TC, UFM) is
        # instantiated; clear in designs with no EFB.  Confirmed across all
        # three corpus bitstreams (V02/V4/V07 all have EFB/SPI) and all 31
        # EFB fuzz targets.  Not set by SYSCONFIG LPF preferences — those
        # live in the CTRL0 register outside the tile CRAM.
        # Not in CIB_CFG2/bits.db — genuinely uncatalogued.
        "CIB_CFG2": {"enum_options": {
            "EFB.ENABLE": {"ENABLED": "F3B0"},
        }},
        # Gap 4 — PIC_B0 FAILSAFE_RCV. A standalone failsafe-receiver bit set
        # alone (no BASE_TYPE companion) in 31 corpus targets (EFB/syscfg/cfgspi)
        # was dropped. It is PIOC=F4B39 / PIOD=F5B39 (not PIOA/PIOB as #29 first
        # supposed). Modeled as a BASE_TYPE option so the most-bits tie-break
        # keeps real multi-bit standards winning where both are present.
        "PIC_B0": {"enum_options": {
            "PIOC.BASE_TYPE": {"FAILSAFE_RCV": "F4B39"},
            "PIOD.BASE_TYPE": {"FAILSAFE_RCV": "F5B39"},
        }},
        # PIC_RS0 / PIC_LS0 lack the DELAYE DEL_VALUE words although every other IOLOGIC bit of slots A/B is
        # bit-identical to PIC_R0 / PIC_L0.  Bits copied from those tiles; the oracle (coverage11 dly_e_R, PR3 A =
        # DELAY31) left exactly PIC_R0's slot-A bits unknown.  LS0 inferred from the same layout identity (#205).
        "PIC_RS0": {"words": {
            "IOLOGICA.DELAY.DEL_VALUE": "F2B53 F2B54 F1B48 F0B53 F0B54",
            "IOLOGICB.DELAY.DEL_VALUE": "F8B48 F8B49 F8B50 F7B49 F7B50",
        }},
        "PIC_LS0": {"words": {
            "IOLOGICA.DELAY.DEL_VALUE": "F2B5 F2B4 F1B10 F0B5 F0B4",
            "IOLOGICB.DELAY.DEL_VALUE": "F8B10 F8B9 F8B8 F7B9 F7B8",
        }},
    },
}


# CIB_EBR0/1/2 lack the fast-connect (HF) wires every other CIB tile carries (#237): 16 mux sources and
# 14 `.fixed_conn HF.. JF..`.  Mirrors CIB_PIC_B0 (same CIB silicon, identical bits); an EBR DO fed back
# to an EBR input routes JF -> HF0W0000 -> JB5 (coverage11 ebl_*: bits F17B22 F19B20 left unknown at JB5).
_HF_MUX = {"JA0": ("HF7E0001", "F21B8 F23B11"), "JA2": ("HF6E0001", "F21B27 F23B24"),
           "JA3": ("HF7E0001", "F21B23 F23B25"), "JA7": ("E1_HF0W0000", "F17B23 F19B25"),
           "JB0": ("HF6E0001", "F21B18 F23B21"), "JB1": ("HF7E0001", "F21B22 F23B20"),
           "JB2": ("HF7E0001", "F17B17 F19B14"), "JB5": ("E1_HF0W0000", "F17B22 F19B20"),
           "JB6": ("E1_HF0W0000", "F21B17 F23B14"), "JB7": ("E1_HF1W0000", "F21B13 F23B15"),
           "JC0": ("HF4E0001", "F11B11 F9B8"), "JC1": ("HF5E0001", "F11B10 F9B12"),
           "JD0": ("HF5E0001", "F11B21 F9B18"), "JD1": ("HF6E0001", "F11B20 F9B22"),
           "JD6": ("E1_HF1W0000", "F11B14 F9B17"), "JD7": ("E1_HF2W0000", "F11B15 F9B13")}
_HF_FIXED = [("E1_HF0W0000", "E1_JF0"), ("E1_HF1W0000", "E1_JF1"), ("E1_HF2W0000", "E1_JF2"),
             ("E1_HF4E0001", "JF4"), ("E1_HF5E0001", "JF5"), ("E1_HF6E0001", "JF6"), ("E1_HF7E0001", "JF7"),
             ("HF0W0000", "JF0"), ("HF1W0000", "JF1"), ("HF2W0000", "JF2"),
             ("HF4E0001", "W1_JF4"), ("HF5E0001", "W1_JF5"), ("HF6E0001", "W1_JF6"), ("HF7E0001", "W1_JF7")]
for _t in ("CIB_EBR0", "CIB_EBR1", "CIB_EBR2"):
    OVERRIDES["MachXO2"][_t] = {"muxes": {k: {src: bits} for k, (src, bits) in _HF_MUX.items()},
                                "fixed": list(_HF_FIXED)}


def fixed_corrections(family, tiletype):
    """[(sink, source)] `.fixed_conn` pairs the base DB lacks for this tile type."""
    return OVERRIDES.get(family, {}).get(tiletype, {}).get("fixed", [])


# Low-voltage (1.2/1.5/1.8 V) output drive codes the base DRIVE enum lacks (#204): the pad's 7 DRIVE
# bits, as indices into the sorted DRIVE bit list.  Meaning depends on bank VCCIO (lifters.machxo2_lift).
_LV_DRIVE_CODES = {"LV_B": {3, 6}, "LV_C": {0, 4, 6}, "LV_D": {0, 2, 4, 6}, "LV_E": {0, 3, 4, 5, 6},
                   "LV_F": {0, 1, 2, 5, 6}, "LV_G": {0, 1, 2, 4, 6},
                   # OPENDRAIN=ON DRIVE=16 (2.5 V code) / LVCMOS25 DRIVE=24 (3.3 V code): Diamond folds them into OD (#204, coverage5 od16_*, lvdrive_LVCMOS25_d24)
                   "LV_H": {0, 1, 2, 4}, "LV_I": {2, 4}}
_DRIVE_ENUM = re.compile(r"^PIO[A-D]\.DRIVE$")


def _add_lv_drive_codes(tt, bitgroup):
    for name, (defval, options) in list(tt.enums.items()):
        if not _DRIVE_ENUM.match(name) or "12" not in options:
            continue
        coords = sorted((f, b) for f, b, _inv in options["12"])
        if len(coords) != 7 or any(len(o) != 7 for o in options.values()):
            continue
        pos = {c: i for i, c in enumerate(coords)}
        if {pos[(f, b)] for f, b, inv in options["4"] if not inv} != {0, 1, 3, 4}:
            continue            # coordinate order differs from the PIC_B0 PIOC layout the codes were read from
        new = dict(options)
        for code, on in _LV_DRIVE_CODES.items():
            new[code] = bitgroup([("" if i in on else "!") + f"F{f}B{b}" for i, (f, b) in enumerate(coords)])
        tt.enums[name] = (defval, new)


def _add_vccio_input_types(tt, bitgroup):
    """Input standard against a bank VCCIO it does not match (#218; bankvccio fbi_*_25_v3.3 / fbi_*_33_v2.5, every PIC tile).

    Diamond sets one extra pad bit for LVCMOS25 @ 3.3 V (INPUT_LVCMOS25 bits + flag1 -> INPUT_LVCMOS25R33) and
    replaces INPUT_LVCMOS33's third bit by flag2 for LVCMOS33 @ 2.5 V (-> INPUT_LVCMOS33R25).  Flags sit a fixed
    offset below INPUT_LVCMOS25's first bit: 4 / 2 frames (bits share a column) or 8 / 4 bits (bits share a frame).
    The DB's own INPUT_LVCMOS25R33 (F1 F3 F6 F10) never decodes in 13,655 corpus pads and is replaced.
    """
    for name, (defval, options) in list(tt.enums.items()):
        if not name.endswith(".BASE_TYPE") or "INPUT_LVCMOS25" not in options:
            continue
        anchor = sorted((f, b) for f, b, inv in options["INPUT_LVCMOS25"] if not inv)
        if len(anchor) != 3:
            continue
        if len({b for _f, b in anchor}) == 1:
            flags = [(anchor[0][0] - d, anchor[0][1]) for d in (4, 2)]
        elif len({f for f, _b in anchor}) == 1:
            flags = [(anchor[0][0], anchor[0][1] - d) for d in (8, 4)]
        else:
            continue
        tok = lambda fb: f"F{fb[0]}B{fb[1]}"  # noqa: E731
        tt.enums[name] = (defval, {**options,
                                   "INPUT_LVCMOS25R33": bitgroup([tok(x) for x in anchor + [flags[0]]]),
                                   "INPUT_LVCMOS33R25": bitgroup([tok(x) for x in anchor[:2] + [flags[1]]])})


def _guard_input_base_types(tt, bitgroup):
    """INPUT_* BASE_TYPE options require the output-enable bit clear (#204).

    Their 2-3 bits are a subset of DRIVE 4 / LV_G, which out-ranks the 1-bit OUTPUT_LVTTL33 in the
    most-bits tie-break, so an output at DRIVE 4 decoded as INPUT_PCI33 (F2B36 left unknown).
    """
    for name, (defval, options) in list(tt.enums.items()):
        if not name.endswith(".BASE_TYPE") or "OUTPUT_LVTTL33" not in options:
            continue
        oe = {(f, b, False) for f, b, inv in options["OUTPUT_LVTTL33"] if not inv}
        if len(oe) != 1:
            continue
        guard = {(f, b, True) for f, b, _ in oe}
        tt.enums[name] = (defval, {o: (bits | guard if o.startswith("INPUT_") else bits)
                                   for o, bits in options.items()})


def _guard_opendrain_on(tt, bitgroup):
    """OPENDRAIN ON requires DRIVE 16's remaining bits clear (#204).

    ON = {F4B15, F4B21, F4B25}; DRIVE 16 plus PULLMODE NONE/UP sets all three, so every DRIVE 16 output
    decoded OPENDRAIN=ON (40 specimens, Diamond OFF).  The guard bits are DRIVE 16's bits that neither
    ON nor the low-voltage ON codes (LV_D, LV_G) use.
    """
    for name, (defval, options) in list(tt.enums.items()):
        if not name.endswith(".OPENDRAIN") or "ON" not in options:
            continue
        drive = tt.enums.get(name[:-len("OPENDRAIN")] + "DRIVE")
        if drive is None or not {"16", "LV_D", "LV_G"} <= set(drive[1]):
            continue
        pos = lambda o: {(f, b) for f, b, inv in drive[1][o] if not inv}  # noqa: E731
        guard = pos("16") - {(f, b) for f, b, inv in options["ON"] if not inv} - pos("LV_D") - pos("LV_G")
        tt.enums[name] = (defval, {**options, "ON": options["ON"] | {(f, b, True) for f, b in guard}})


def _add_bidir_od_codes(tt, bitgroup):
    """OPENDRAIN ON on a bidir pad (#240; twins/pio od_bi_{on,off}_*, LVCMOS33 d4/8/12/16 + LVCMOS18 d8).

    Diamond ON vs OFF: sets DRIVE bit idx4 (F4B21), clears idx3 / idx5 (F4B19 / F4B23) and the PCI clamp (F4B41);
    the other DRIVE bits still code the drive.  Guarded by OE + failsafe-RCV (bidir) so inputs / outputs never match.
    Needs the FAILSAFE_RCV option, so runs after the enum_options overrides.  Same bits as LV_C / LV_H on outputs.
    """
    for name, (defval, options) in list(tt.enums.items()):
        if not name.endswith(".OPENDRAIN") or "ON" not in options:
            continue
        pio = name[:-len("OPENDRAIN")]
        drive, clamp, bt = (tt.enums.get(pio + k) for k in ("DRIVE", "CLAMP", "BASE_TYPE"))
        if not (drive and clamp and bt and "PCI" in clamp[1] and {"OUTPUT_LVTTL33", "FAILSAFE_RCV"} <= set(bt[1])
                and {"4", "8", "12", "16"} <= set(drive[1])):
            continue
        coords = sorted((f, b) for f, b, _inv in drive[1]["12"])
        pos = {c: i for i, c in enumerate(coords)}
        if len(coords) != 7 or {pos[(f, b)] for f, b, inv in drive[1]["4"] if not inv} != {0, 1, 3, 4}:
            continue
        one = lambda o: {(f, b) for f, b, inv in bt[1][o] if not inv}  # noqa: E731
        oe, rcv, pci = one("OUTPUT_LVTTL33"), one("FAILSAFE_RCV"), {(f, b) for f, b, inv in clamp[1]["PCI"] if not inv}
        if len(oe) != 1 or len(rcv) != 1 or len(pci) != 1:
            continue
        tok = lambda fb, on: ("" if on else "!") + f"F{fb[0]}B{fb[1]}"  # noqa: E731
        guard = [tok(x, True) for x in oe | rcv] + [tok(x, False) for x in pci]
        od = {3: False, 4: True, 5: False}
        tt.enums[name] = (defval, {**options, "ON_BIDIR": bitgroup(guard + [tok(coords[i], v) for i, v in od.items()])})
        codes = {"OD8": set(), "OD12": {0}, "OD4": {0, 1}, "OD16": {0, 1, 2}}
        tt.enums[pio + "DRIVE"] = (drive[0], {**drive[1], **{
            code: bitgroup(guard + [tok(coords[i], v) for i, v in od.items()]
                           + [tok(coords[i], i in on) for i in (0, 1, 2, 6)]) for code, on in codes.items()}})


def mux_corrections(family, tiletype):
    """{sink: {src: bits-string | None}}; None removes the source."""
    return OVERRIDES.get(family, {}).get(tiletype, {}).get("muxes", {})


# Single-source muxes fed by a pad-input JDI wire (JQ#, DIx_*IOLOGIC, pad->PLL feedback):
# the DB hangs them on the `JDIx <- INDDx` select bit, but Diamond routes JDIx>JQ# and
# JDIx>DIx_*IOLOGIC with that bit clear (0 of 296 corpus designs set it): fixed wiring (#105).
_JDI_SRC = re.compile(r"^(?:[EWNS]1_)?JDI[A-D]$")


def fixed_from_muxes(muxes):
    """{sink: [source|(source, bits)]} -> [(sink, source)] of the single-source JDI muxes."""
    out = []
    for sink, srcs in muxes.items():
        if len(srcs) == 1:
            src = srcs[0][0] if isinstance(srcs[0], tuple) else srcs[0]
            if _JDI_SRC.match(src):
                out.append((sink, src))
    return out


def apply_overrides(tt, family, tiletype, bitgroup):
    """Mutate a freshly-parsed TileType in place with the #29 corrections.

    `bitgroup` is `native_tile_decode._bitgroup` (a token list -> frozenset of
    cbits), passed in to reuse the exact base parser and avoid a circular import.
    A no-op for any tile type without an override.
    """
    if family == "MachXO2":
        for sink, _src in fixed_from_muxes(tt.muxes):
            del tt.muxes[sink]
    if family == "MachXO2" and tiletype.startswith("PIC_"):
        _add_lv_drive_codes(tt, bitgroup)
        _add_vccio_input_types(tt, bitgroup)
        _guard_input_base_types(tt, bitgroup)
        _guard_opendrain_on(tt, bitgroup)
    ov = OVERRIDES.get(family, {}).get(tiletype)
    if ov:
        _apply_ov(tt, ov, bitgroup)
    if family == "MachXO2" and tiletype.startswith("PIC_"):
        _add_bidir_od_codes(tt, bitgroup)


def _apply_ov(tt, ov, bitgroup):
    for sink, srcs in ov.get("muxes", {}).items():
        arcs = {a: b for a, b in tt.muxes.get(sink, [])}
        for src, bits in srcs.items():
            if bits is None:
                arcs.pop(src, None)
            else:
                arcs[src] = bitgroup(bits.split())
        tt.muxes[sink] = sorted(arcs.items(), key=lambda a: a[0])
    for name, bits in ov.get("words", {}).items():
        if name not in tt.words:         # one-bit-per-line token list, like a `.config NAME` block
            groups = [bitgroup([b]) for b in bits.split()]
            tt.words[name] = (tuple(False for _ in groups), groups)
    for enum_name, opts in ov.get("enum_options", {}).items():
        entry = tt.enums.get(enum_name)
        if entry is None:
            defval, options = None, {}
        else:
            defval, options = entry[0], dict(entry[1])
        for opt, bits in opts.items():
            options[opt] = bitgroup(bits.split())
        tt.enums[enum_name] = (defval, options)


# Dedicated pad -> PLL reference feeds the tile DB lacks: {device: [((col,row,wire), (col,row,wire))]}.
# Pad A of col 11 reaches PLL JREFCLK5 (Diamond: R0C12_JDIA -> R1C2_JREFCLK5, 1,083 designs, #109).
# JQ0 (the pad's only source, mux S1_JQ0 <- JDIA) stands in for JDIA, which is no DSU node.
# Pad C of row 2 col 0 (L_GPLLT_IN) reaches PLL JREFCLK3 (Diamond: R2C0_JDIC -> R1C2_JREFCLK3, coverage9 sec_*, #221).
DEVICE_LINKS = {
    "LCMXO2-1200": [((11, 1, "JQ0"), (1, 1, "JREFCLK5")), ((0, 2, "JQ2"), (1, 1, "JREFCLK3"))],
}

# Hard-wired DLLDEL CLKI pad, absent from the tile DB for bottom/top DLLDELs (#212).
# {device: {(DLLDEL tile row, col, n): (pad row, col, letter)}}, graph coordinates.
# Source: Diamond routes JDI<x> -> JCLKI<n>_DLLDEL in coverage6 dll_* (15 designs); only the 3 sites it chose are known.
DLLDEL_CLKI_PADS = {
    "LCMXO2-1200": {(12, 12, 1): (12, 10, "A"), (12, 12, 0): (12, 8, "A"), (0, 12, 0): (0, 11, "C")},
}
