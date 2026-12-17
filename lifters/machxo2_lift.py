#!/usr/bin/env python3
"""Device-generic MachXO2 / Project-Trellis bitstream lifter.

This is the reusable engine behind the MachXO2 recovery pipeline. Nothing here
is board-specific: it takes a Trellis `.config` (the CRC-verified unpack of a
MachXO2 `.bin`) plus a device string, and produces electrical nets, a structural
LUT4 + flip-flop netlist, and per-pad fabric connectivity. Board wrapper scripts
just supply paths, the device, and the package.

Scope: MachXO2 (LCMXO2). The compressed-bitstream forced-deserialise and the
PIO/slice node conventions are family-specific; ECP5/MachXO3 would need their
own unpack path. Validated against one real bitstream so far -- use the
round-trip self-test (synthesise a known design -> lift -> compare) to extend
confidence to other images.

The three painful bridges, in ONE place so copies can't drift:
  * pad data rides fabric joint nodes, not the PIO bel pins: input pad -> JQ{idx}
    (config-arc SOURCE), output pad -> JA{idx} (config-arc SINK), idx=A0/B1/C2/D3.
  * slice bel pins live on internal "*_SLICE" nodes bridged to the switchbox by
    FIXED pips not present in .config -> strip a trailing "_SLICE".
  * globalise_net returns an INVALID (-1,-1) location for chip-global clock/spine
    names -> such arc endpoints are dropped so they cannot fuse unrelated nets.
"""

import json
import os
import re
import sys
from collections import defaultdict

# scripts/ (db_overrides, toolchain) must import for any caller, not only after trellis_dbroot() runs
_SCRIPTS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

_PLC_ENUM_DEFAULTS = {}


def plc_enum_defaults(dbroot):
    """PLC/bits.db `.config_enum` defaults: {enum_name: value}.

    A decoded .config omits an enum at its default, so a missing key means the default.
    """
    d = _PLC_ENUM_DEFAULTS.get(dbroot)
    if d is None:
        d = {}
        path = os.path.join(dbroot, "MachXO2", "tiledata", "PLC", "bits.db")
        with open(path) as fh:
            for ln in fh:
                t = ln.split()
                if len(t) >= 3 and t[0] == ".config_enum":
                    d[t[1]] = t[2]
        if not d:
            from db import die
            die(f"no .config_enum entries in {path}")
        _PLC_ENUM_DEFAULTS[dbroot] = d
    return d


DEF_BUILD_DIR = os.environ.get("TRELLIS_BUILD",
                               "tmp/prjtrellis/libtrellis/build")


def _default_dbroot():
    """Resolve the trellis database through the single toolchain resolver (#90).

    The old fallback was the literal path a since-removed in-tree prjtrellis
    checkout used to occupy, so any caller that did not export TRELLIS_DBROOT
    died on a missing devices.json instead of finding the installed database.
    """
    import sys
    _scripts = os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "scripts")
    if _scripts not in sys.path:
        sys.path.insert(0, _scripts)
    import toolchain
    return toolchain.trellis_dbroot()


DEF_DBROOT = os.environ.get("TRELLIS_DBROOT") or _default_dbroot()

# EFB fixed connections are hard-wired routes between the EFB hard IP and the
# switchbox.  They are never emitted as `.config` arcs, so they are invisible
# to the normal routing-arc union-find; load_efb_fixed_conns() reads them out
# of CIB_CFG0/bits.db and apply_efb_fixed_conns() unions them in.
#
# There is deliberately no hand-written wire → port table here.  One used to
# exist (_EFB_FIXED_DRIVER_WIRES, listing E2_JF0 → JWBDATO0 and friends) but
# was dead code: bits.db is the only source, and a second hand-maintained copy
# of it could only ever drift.

# Regex matching the fabric-side wire for SPI/Timer fixed connections, which
# are device-size-prefixed (e.g. "1200_E3_JQ0", "2000_S14E4_JPADDIB_PIO").
# Group 1 is the device-size token, group 2 the local wire name for gkey().
#
# The token MATTERS: CIB_CFG0/bits.db carries the prefixed connections for
# every MachXO2 size at once, and for the pad-side ports they name different
# wires per size (JSPIMISOI is S11E2_JPADDID_PIO on the 1200 but
# S14E4_JPADDIB_PIO on the 2000).  Stripping the prefix without checking it
# unions this chip's EFB against three other devices' pads.
_EFB_PREFIXED_WIRE_RE = re.compile(r'^(\d+)_(\S+)$')

# Device-size token of an "LCMXO2-<size>[HC|HE|ZE]" part name.
_DEVICE_SIZE_RE = re.compile(r'-(\d+)')

TILE_RE = re.compile(r"^\.tile\s+(\S+):(\S+)")
ARC_RE = re.compile(r"^arc:\s+(\S+)\s+(\S+)")
LUT_RE = re.compile(r"^word:\s+SLICE([A-D])\.K([01])\.INIT\s+([01]+)")
SENUM_RE = re.compile(r"^enum:\s+SLICE([A-D])\.(\S+)\s+(\S+)")
ENUM_RE = re.compile(r"^enum:\s+(\S+)\s+(\S+)")
WORD_RE = re.compile(r"^word:\s+(\S+)\s+(\S+)")

# Additive sections emitted by scripts/native_config.py AFTER the tile blocks
# (the config pytrellis silently dropped at bitstream command 0x72):
#   .bram_init <index>  -- recovered EBR block-RAM contents.  <index> is the
#     sequential EBR *write index* from LSC_EBR_ADDRESS (native_config
#     build_bram_data), NOT a tile.  1024 whitespace-separated 9-bit hex words.
#   .efb_block sel <hex> flags <hex> len <n>  then  data: <hex bytes>
#     -- the 0x72 EFB peripheral config-register preloads (docs/cmd-0x72.md).
BRAM_INIT_RE = re.compile(r"^\.bram_init\s+(\d+)")
EFB_BLOCK_RE = re.compile(r"^\.efb_block\s+sel\s+(\S+)\s+flags\s+(\S+)\s+len\s+(\d+)")
EFB_DATA_RE = re.compile(r"^data:\s*(.*)$")

# Known buggy BASE_TYPE values that are actually PULLMODE=NONE artefacts.
# The prjtrellis MachXO2 database assigns overlapping bit patterns to PULLMODE=NONE
# and to OUTPUT_MIPI / SSTL25_I in the BASE_TYPE enum.  The result: any LVTTL33
# output with PULLMODE=NONE decodes as one of these spurious standards.
# See issue #11 (private) and handover-2026-06-23.md.
_PULLMODE_NONE_GHOST_IOSTDS = frozenset(
    ("OUTPUT_MIPI", "SSTL25_I", "OUTPUT_SSTL25_I")
)


# Low-voltage output drive: the pad's DRIVE code means a different current per bank VCCIO, and
# LVCMOS12/15/18 are not told apart by pad bits at all (#204; specimens re_iostd_LVCMOS{12,15,18}_*).
# {vccio: {decoded DRIVE value: Diamond DRIVE}}; "2" is the base-DB name of code A.
_LV_DRIVE = {"1.8": {"2": "4", "LV_E": "8", "LV_F": "12", "LV_G": "12"},
             "1.5": {"LV_B": "4", "LV_F": "8", "LV_G": "12"},
             "1.2": {"LV_C": "4", "LV_D": "8", "LV_G": "12"}}


def bank_vccio(enums, tile_type, row, col):
    """BANK.VCCIO ('1.8' ...) of the bank on the edge a pad tile (row,col) sits on, else None.

    LCMXO2-1200 has one bank (one VCCIO tile) per edge; None if the pad is not on an edge or the
    edge's VCCIO tile has no decoded value.
    """
    rs = [r for r, _c in tile_type]
    cs = [c for _r, c in tile_type]
    edges = (("T", row == min(rs)), ("B", row == max(rs)), ("L", col == min(cs)), ("R", col == max(cs)))
    mine = {e for e, on in edges if on}
    for (r, c), en in enums.items():
        v = en.get("BANK.VCCIO")
        if v is not None and mine & {e for e, on in (("T", r == min(rs)), ("B", r == max(rs)),
                                                      ("L", c == min(cs)), ("R", c == max(cs))) if on}:
            return v
    return None


# LCMXO2-1200 bottom edge: the bank tile (PIC_B_DUMMY_VREF) tells 2.5 V from 3.3 V (F5B14). Left/top/right
# tile types encode 2.5 == 3.3 == NONE, so there "no VCCIO decoded" is not evidence of 3.3 V (#204).
# A 3.3 V bank sets no bits, so its tile is absent from the decoded config: test the pad's own tile type.
def bank_vccio_exact(enums, tile_type, row, col):
    """bank_vccio(), but "3.3" for a bottom-edge (PIC_B*) pad whose bank sets no VCCIO bits."""
    v = bank_vccio(enums, tile_type, row, col)
    if v is None and str(tile_type.get((row, col), "")).startswith("PIC_B"):
        return "3.3"
    return v


def _resolve_33_diff(corrected, vccio):
    """3.3 V bank: OUTPUT_MLVDS25E at DRIVE 16 is DRIVE 16's bits on the LVCMOS33D pattern (#204)."""
    if vccio != "3.3":
        return
    for key in [k for k in corrected if k == "BASE_TYPE" or k.endswith(".BASE_TYPE")]:
        pio = key[:-len("BASE_TYPE")]
        if corrected[key].endswith("_MLVDS25E") and corrected.get(pio + "DRIVE") == "16":
            corrected[key] = corrected[key][:-len("MLVDS25E")] + "LVCMOS33D"


# OPENDRAIN=ON pads: Diamond encodes DRIVE 16 as bank 2.5 V + code LV_H, LVCMOS25 DRIVE 24 as bank 3.3 V + code LV_I
# (14/14 and 1/1 specimens; OD at DRIVE 4/8/12 sits in the 1.2/1.8 V bank codes, bits differ per drive).
_OD_DRIVE = {"2.5": {"LV_H": "16"}, "3.3": {"LV_I": "24"}}


def _resolve_od_drive(corrected, vccio):
    table = _OD_DRIVE.get(vccio)
    for key in [k for k in corrected if table and (k == "DRIVE" or k.endswith(".DRIVE"))]:
        od = corrected.get(key[:-len("DRIVE")] + "OPENDRAIN")
        if od == "ON" and corrected[key] in table:
            corrected[key] = table[corrected[key]]


def _resolve_bidir_od(corrected):
    """db_overrides._add_bidir_od_codes names: OPENDRAIN ON_BIDIR -> ON, DRIVE OD<n> -> <n> (#240)."""
    for key in [k for k in corrected if k == "OPENDRAIN" or k.endswith(".OPENDRAIN")]:
        if corrected[key] == "ON_BIDIR":
            corrected[key] = "ON"
    for key in [k for k in corrected if k == "DRIVE" or k.endswith(".DRIVE")]:
        if str(corrected[key]).startswith("OD"):
            corrected[key] = corrected[key][2:]


def _resolve_lv_drive(corrected, vccio):
    """Rewrite low-voltage drive codes to (BASE_TYPE=OUTPUT_LVCMOS1x, DRIVE=n) for each PIO in the dict."""
    table = _LV_DRIVE.get(vccio)
    if not table:
        return
    for key in [k for k in corrected if k == "DRIVE" or k.endswith(".DRIVE")]:
        if corrected[key] in table:
            pio = key[:-len("DRIVE")]
            if vccio == "1.8" and corrected[key] == "LV_G":     # LVCMOS12/15 DRIVE=12 land in a 1.8 V bank: type ambiguous
                corrected[key] = "12"
                continue
            old = corrected.get(pio + "BASE_TYPE", "")
            d = old.split("_", 1)[0]
            keep = d in ("OUTPUT", "BIDIR") and (old.split("_", 1)[1].startswith("LVCMOS1")
                                                  or old in _PULLMODE_NONE_GHOST_IOSTDS)
            corrected[pio + "BASE_TYPE"] = (d if keep else "OUTPUT") + "_LVCMOS" + vccio.replace(".", "")
            if vccio == "1.2":
                corrected[pio + "OPENDRAIN"] = "ON"     # Diamond: LVCMOS12 is OPENDRAIN=ON, PULLMODE=NONE (8/8 re_iostd specimens at 1.2 V)
            corrected[key] = table[corrected[key]]


def _resolve_lv12_default(corrected, vccio):
    """1.2 V bank, LVCMOS12 at its default DRIVE 6: DRIVE 6's bits (F5) on SSTL18_I's output bits (#218).

    fbo_*_12_v1.2 vs fbo_*_S18_v1.8 (all pads, 4 edges): LVCMOS12 sets one more pad bit (the DRIVE 6 one);
    SSTL18_I/HSTL18_I outputs never decode a DRIVE (13,655 corpus pads).
    """
    if vccio != "1.2":
        return
    for key in [k for k in corrected if k == "DRIVE" or k.endswith(".DRIVE")]:
        pio = key[:-len("DRIVE")]
        if corrected[key] == "6" and corrected.get(pio + "BASE_TYPE") in ("OUTPUT_SSTL18_I", "OUTPUT_HSTL18_I"):
            corrected[pio + "BASE_TYPE"] = "OUTPUT_LVCMOS12"


def _is_ghost(pm, bt):
    """PULLMODE bits (F4B25 for NONE and UP) alias the SSTL25_I BASE_TYPE; MIPI needs NONE (#204)."""
    return bt in _PULLMODE_NONE_GHOST_IOSTDS and (pm == 'NONE' or (pm == 'UP' and bt.endswith('SSTL25_I')))


def _correct_pio_iostandard(pio_enums: "dict[str, str]", vccio=None) -> "dict[str, str]":
    """Correct prjtrellis PULLMODE/BASE_TYPE overlap bug for MachXO2.

    When PULLMODE=NONE, the NONE bits (all zeros) overlap with the OUTPUT_MIPI
    encoding in the BASE_TYPE enum, causing LVTTL33 outputs to decode as
    OUTPUT_MIPI or SSTL25_I.  The correct IO standard is LVTTL33 in this case.

    Takes a dict whose keys are PIO-qualified property names
    (e.g. ``{"PIOA.BASE_TYPE": "OUTPUT_MIPI", "PIOA.PULLMODE": "NONE", ...}``)
    or plain property names for a single PIO slice
    (e.g. ``{"BASE_TYPE": "OUTPUT_MIPI", "PULLMODE": "NONE"}``).

    Returns a corrected copy; the original is not mutated.

    NOTE: apply this only at the point of reporting.  The raw pc.enums /
    sites dicts are kept unmodified so the original decoded values remain
    available for diagnostics.
    """
    corrected = dict(pio_enums)
    _resolve_bidir_od(corrected)
    if vccio:
        _resolve_lv_drive(corrected, vccio)
        _resolve_lv12_default(corrected, vccio)
        _resolve_33_diff(corrected, vccio)
        _resolve_od_drive(corrected, vccio)
    # Handle both "PIOA.PULLMODE" (full-key form from pc.enums) and
    # plain "PULLMODE" (per-PIO-slice form from fpga_iomap parse_config).
    found_full_key_form = False
    for pio in ('A', 'B', 'C', 'D'):
        qualified_pm  = f'PIO{pio}.PULLMODE'
        qualified_bt  = f'PIO{pio}.BASE_TYPE'
        if qualified_pm in corrected:
            # Full-key form: dict is indexed as "PIOA.PULLMODE" etc.
            found_full_key_form = True
            pm = corrected.get(qualified_pm)
            bt = corrected.get(qualified_bt)
            if _is_ghost(pm, bt):
                corrected[qualified_bt] = 'OUTPUT_LVTTL33'
        elif qualified_bt in corrected and corrected[qualified_bt] in _PULLMODE_NONE_GHOST_IOSTDS:
            # BASE_TYPE looks like a ghost (PULLMODE=NONE artefact) but the
            # corresponding PULLMODE key is absent.  In all real textcfg
            # output, PULLMODE=NONE and the ghost BASE_TYPE appear together —
            # seeing one without the other is a decoder inconsistency.
            # This is a hard error per project fail-fast policy (#81).
            from db import die
            die(
                f"PIO{pio}.BASE_TYPE={corrected[qualified_bt]!r} looks like a "
                f"PULLMODE=NONE ghost but PIO{pio}.PULLMODE is absent — "
                f"decoder inconsistency (both must appear together or neither). "
                f"Full dict: {dict(pio_enums)!r}"
            )

    if not found_full_key_form:
        # Plain-key form: single-PIO dict with "PULLMODE" / "BASE_TYPE".
        # This is used by fpga_iomap for per-PIO-slice dicts.
        pm = corrected.get('PULLMODE')
        bt = corrected.get('BASE_TYPE')
        if 'PULLMODE' in corrected or 'BASE_TYPE' in corrected:
            if _is_ghost(pm, bt):
                corrected['BASE_TYPE'] = 'OUTPUT_LVTTL33'
            elif bt in _PULLMODE_NONE_GHOST_IOSTDS and 'PULLMODE' not in corrected:
                # Ghost BASE_TYPE without PULLMODE — same decoder inconsistency as
                # the full-key case above.  Hard error per fail-fast policy (#81).
                from db import die
                die(
                    f"BASE_TYPE={bt!r} looks like a PULLMODE=NONE ghost but "
                    f"PULLMODE is absent from the PIO dict — decoder inconsistency. "
                    f"Full dict: {dict(pio_enums)!r}"
                )
        # If neither PULLMODE nor BASE_TYPE is present, the dict is a non-PIO
        # config dict (generic tile config, or truly empty) — pass through unchanged.

    return corrected


def ff_d_source(slice_enums, j):
    """Which slice wire feeds REG{j}'s D input: 'F' or 'M'.

    Trellis PLC bits.db defines REG{j}.SD with value 1 as the zero-state
    (bit clear, enum OMITTED from the textcfg), meaning DI — the FF is
    packed with its slice LUT and D comes through the internal F→DI
    path (nextpnr machxo2 pack.cc sets SD=1 when pairing FF+COMB).
    An explicit "SD 0" (bit set) means D comes from the fabric-routed
    M wire (nextpnr renames the port DI→M in that case).

    Getting this wrong is catastrophic and quiet: with the polarity
    inverted every FF resolves DI (which never appears in config arcs)
    and the whole netlist recovers d=1'b0 — a real bitstream came back
    with 1081 of its 1090 FFs constant-D before this was fixed, while
    every cell count, net name and LUT INIT still looked correct.
    scripts/ffd_stats.py is the regression guard.
    """
    return "F" if slice_enums.get(f"REG{j}.SD", "1") == "1" else "M"


class DSU:
    """Union-find over arbitrary hashable node keys."""

    def __init__(self):
        self.p = {}

    def find(self, x):
        self.p.setdefault(x, x)
        root = x
        while self.p[root] != root:
            root = self.p[root]
        while self.p[x] != root:
            self.p[x], x = root, self.p[x]
        return root

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[ra] = rb


class ParsedConfig:
    """Raw, tile-resolved contents of a Trellis `.config`.

    enums[(row,col)] stores the raw decoded values from the bitstream --
    including any prjtrellis decode artefacts.  Use _correct_pio_iostandard()
    at the point of reporting PIO IO standards; do NOT mutate this dict.
    """

    def __init__(self):
        self.arcs = []                       # (row, col, sink, source)
        self.unloaded_arcs = []              # clock-tree arcs with no downstream load (prune_unloaded_clock_arcs)
        self.lut_init = {}                   # (row,col,slice,k) -> init16
        self.slice_enum = defaultdict(dict)  # (row,col,slice) -> {prop:val}
        self.tile_type = {}                  # (row,col) -> type (last tile at that position wins)
        self.arc_tile_type = {}              # arc tuple -> type of the tile that printed it (positions overlap, #215)
        self.enums = defaultdict(dict)       # (row,col) -> {enum_key:val}
        self.words = defaultdict(dict)       # (row,col) -> {word_key:bits}
        # Additive 0x72 sections (native_config).  bram_init keys are EBR
        # write indices (map to physical EBR1 tiles via that tile's EBR.WID
        # word — see load.py); efb_blocks keys are the 0x72 `sel` selector.
        self.bram_init = {}                  # ebr_write_index -> [1024 ints] (9-bit words)
        self.efb_blocks = {}                 # sel(int) -> [payload bytes]
        self.toolchain = None                # vendor tool version if known (e.g. Diamond "3.14.0.201")


class Design:
    """Recovered structural netlist (nets + LUT4s + flip-flops)."""

    def __init__(self):
        self.luts = []
        self.ffs = []
        self.ccu2 = []          # one record per CCU2 slice (primitive view, issue #127)
        self.net_name = {}      # dsu-root -> "n<k>"
        self.all_nets = []
        self.dsu = None
        self.gsr = None         # {"key","mode"}: GSR hard-IP input, None if unused
        self.used_roots = set()
        self.n_arcs = 0
        self.skipped_arcs = 0


class MachXO2Lift:
    """Routing-graph-backed lifter for one MachXO2 device."""

    def __init__(self, device, build_dir=DEF_BUILD_DIR, dbroot=DEF_DBROOT):
        import sys
        # Backend: pure-Python native routing graph (default, no .so) or the
        # legacy pytrellis .so (PLURIBUS_TRELLIS_BACKEND=so) for A/B parity.
        if os.environ.get("PLURIBUS_TRELLIS_BACKEND", "native") == "so":
            if build_dir not in sys.path:
                sys.path.insert(0, build_dir)
            import pytrellis
        else:
            _repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            if _repo not in sys.path:
                sys.path.insert(0, _repo)
            from native_trellis import pytrellis_compat as pytrellis
        self._pt = pytrellis
        self.dbroot = dbroot
        pytrellis.load_database(dbroot)
        self.device = device
        self.chip = pytrellis.Chip(device)
        self.rg = self.chip.get_routing_graph(True, True)

        # tile FULL "name:type" -> (row, col)
        self.tile_rc = {}
        for r in range(self.chip.get_max_row() + 1):
            for c in range(self.chip.get_max_col() + 1):
                try:
                    for t in self.chip.get_tiles_by_position(r, c):
                        self.tile_rc[t.info.name] = (r, c)
                except Exception:
                    pass

        self._wn_index = {}
        self._bel_cache = {}

    # ---- node-key helpers --------------------------------------------------
    def wname_id(self, col, row, name):
        key = (col, row)
        idx = self._wn_index.get(key)
        if idx is None:
            idx = {}
            try:
                t = self.rg.tiles[self._pt.Location(col, row)]
                for wid in t.wires.keys():
                    idx[self.rg.to_str(wid)] = wid
            except Exception:
                pass
            self._wn_index[key] = idx
        return idx.get(name)

    def remap(self, wire):
        """A bel pin's RoutingId -> the canonical fabric-node key the config
        arcs reference. Strips a trailing '_SLICE' to cross the fixed pip."""
        nm = self.rg.to_str(wire.id)
        col, row = wire.loc.x, wire.loc.y
        if nm.endswith("_SLICE"):
            fid = self.wname_id(col, row, nm[:-6])
            if fid is not None:
                return (col, row, fid)
        return (col, row, wire.id)

    # Segment longline prefixes: N-hop wires (N=1,3,6) whose canonical endpoint
    # can fall off the chip boundary when the wire origin is within N tiles of
    # the edge.  globalise_net() returns (-1,-1) in that case even though the
    # wire is real and has a well-defined canonical position.  Recovery: walk the
    # origin toward the interior by 1..N tiles — the canonical key is identical
    # at every valid origin, so the first success is authoritative.
    _SEG_EAST  = re.compile(r'^E(\d)_')   # eastward N-hop → walk west (col-1)
    _SEG_WEST  = re.compile(r'^W(\d)_')   # westward N-hop → walk east (col+1)
    _SEG_NORTH = re.compile(r'^N(\d)_')   # northward N-hop → walk south (row+1)
    _SEG_SOUTH = re.compile(r'^S(\d)_')   # southward N-hop → walk north (row-1)

    # Vertical span longline base name (V<span><N|S><idx>).  At the top edge
    # (globalised row 0) a V##N/V##S span wire (span >= 2) is a truncated end of
    # a vertical longline whose continuation lands one row into the interior as
    # the opposite-direction wire of the same span/index.  See gkey().
    _VSPAN = re.compile(r'^V(\d+)([NS])(\d+)$')

    def _v02_alias(self, x, y, wire_id):
        """Identity.  Kept as the single normalisation point for gkey's exits.

        This used to remap V02S0601/0701 onto their V02N mates (issue #65), on
        the theory that the S copies were dead-end aliases while the N copies
        carried the routed net.  They are NOT aliases: they are distinct spans,
        and a real full-chip design uses both at once -- a slice's F output
        driving the N span while the S span feeds one of that same slice's own
        LUT inputs.  Declaring them one wire fused an output with its own input
        and produced combinational loops that no fuzz target could expose.

        Deleting the remap costs nothing, because the inconsistency was always
        the real defect: the two references that motivated it agree WITHOUT any
        remap (both globalise to V02S0701), and only disagreed because the
        bare-name rewrite rewrote one of them and not the other.  Removing both
        halves makes every reference to a span canonicalise the same way.
        """
        return (x, y, wire_id)

    # Chip-global clock families upstream never keys (RoutingGraph.cpp:509,
    # get_global_type_from_name: regexes commented out).  Name is unique per chip
    # -> one node at the CENTER mux tile.  Evidence: docs/lattice/machxo2/machxo2-diamond-oracle.md.
    _CENTER_FAMILIES = {
        "JLPLLCLK": re.compile(r"G_JLPLLCLK\d"),
        "JTCDIVX": re.compile(r"G_JTCDIVX\d"),
        "JBCDIVX": re.compile(r"G_JBCDIVX\d"),
        "JTCDIV1": re.compile(r"G_JTCDIV1\d"),
        "JBCDIV1": re.compile(r"G_JBCDIV1\d"),
        "JPCLKT": re.compile(r"G_JPCLKT\d\d"),
        "JECSOUT": re.compile(r"G_JECSOUT\d_ECLKBRIDGECS"),
        "EBRG": re.compile(r"G_EBRG\dCLK\d"),
        "ECLKCIB": re.compile(r"G_J?ECLKCIB[TB]\d"),
        "ECLKBRIDGE": re.compile(r"G_CLK\d_\d_ECLKBRIDGECS"),
        "TECLK": re.compile(r"G_TECLK\d"),
        "BECLK": re.compile(r"G_BECLK\d"),
        # secondary (control / high-fanout) network spines + their CIB feeds: one node each
        "VSRX": re.compile(r"G_VSRX0[0-7]00"),
        "SNETCIB": re.compile(r"G_JSNETCIB(?:MID[0-7]|[BLRT][01])"),
    }

    # Secondary network below the spine (LCMXO2-1200 only; docs/lattice/machxo2/machxo2-diamond-oracle.md,
    # "Secondary network").  Diamond routes spine VSRX0k00 -> HSSX -> VSTX0200 (k<4) /
    # VSTX0300 (k>=4) -> HSBX0000 / HSBX0400 -> a 4-column group wire (HSBX0001/0201/0401/0601
    # on Diamond-odd columns, HSBX0101/0301/0501/0701 on Diamond-even) -> CE / LSR / fabric.
    _VSTX = re.compile(r"G_VSTX0([23])00(?:_B2T)?")
    # The left-edge column also has VSTX0600 (spine 2) / VSTX0700 (spine 6) feeding taps HSBX0100 /
    # HSBX0500, which drive the 0201 / 0601 group wires anchored at Diamond column 2.
    # VSTX1000 (spine 1) / VSTX1100 (spine 5) feed taps HSBX0200 / HSBX0600 -> 0101 / 0501 (Diamond column 1).
    _VSTX_EDGE = {"G_VSTX0600": 2, "G_VSTX0700": 6, "G_VSTX1000": 1, "G_VSTX1100": 5}
    _HSB_EDGE_TAP = {"0000": "0100", "0400": "0500"}
    _HSB_EDGE_TAP0 = {"0000": "0200", "0400": "0600"}
    # track -> (driving tap wire, anchor residue mod 4 in Diamond columns).  A tile at Diamond
    # column C sees ONE wire of each track, anchored at A = 4*((C - a + 2)//4) + a (it covers
    # columns A-2..A+1) and driven by the HSBX0000/0400 tap at Diamond column A-1.
    _HSB_TRACK = {"0001": ("0000", 3), "0201": ("0000", 1), "0101": ("0000", 0), "0301": ("0000", 2),
                  "0401": ("0400", 3), "0601": ("0400", 1), "0501": ("0400", 0), "0701": ("0400", 2)}
    _HSB = re.compile(r"G_HSBX(\d{4})")
    _KEEP = re.compile(r"^(?:[NSEW]\d_)?(?:NORTH|SOUTH|EAST|WEST)KEEP$")
    _PAD_WIRE = re.compile(r"JPADD[IO][A-D]_PIO$")
    _PLL_BYPASS = re.compile(r"J?CLKO[PS]\d?_PLL$")
    _PLLCS_PASS = re.compile(r"^(.*)PLLCSOUT_PLLREFCS$")
    _EFB_PAD_WIRE = re.compile(r"(?:^|_)JPADD[IOT][A-D](?:_PIO)?$")

    # HSSX: horizontal secondary stub between a VSRX spine and the VSTX taps of one chip quarter
    # (LCMXO2-1200; Diamond-only wire, absent from the DB). One stub per (spine, side, row half):
    # Diamond column per spine (left, right), row = centre row (top) / max_row-1 (bottom).
    # Evidence: 32 stubs / 8 VSRX->HSSX hops in the corpus oracle, docs "HSSX hop".
    _HSSX = re.compile(r"G_HSSX0([0-7])00")
    _HSSX_COLS = {0: (8, 18), 1: (7, 18), 2: (7, 17), 3: (7, 17),
                  4: (8, 18), 5: (7, 18), 6: (7, 17), 7: (7, 17)}

    def _hssx_stubs(self, k):
        """Graph (row, col) of the four stubs of spine k; empty off the 1200."""
        if self.device != "LCMXO2-1200":
            return []
        from native_trellis.geometry import CENTER_MAP
        crow, _ = CENTER_MAP[(self.chip.get_max_row(), self.chip.get_max_col())]
        return [(r, c - 1) for r in (crow, self.chip.get_max_row() - 1) for c in self._HSSX_COLS[k]]

    def hssx_serves(self, hrow, hcol, vrow, vcol, k):
        """True if the spine-k stub at graph (hrow, hcol) feeds the VSTX tap at (vrow, vcol):
        same chip quarter (left = col <= centre col, top = row < centre row)."""
        from native_trellis.geometry import CENTER_MAP
        crow, ccol = CENTER_MAP[(self.chip.get_max_row(), self.chip.get_max_col())]
        left, top = vcol <= ccol, vrow < crow
        want = (crow if top else self.chip.get_max_row() - 1,
                self._HSSX_COLS[k][0 if left else 1] - 1)
        return (hrow, hcol) == want

    _VPTX = re.compile(r"G_VPTX0([0-7])00")
    _UD_VPTX = re.compile(r"[UD]_VPTX0([0-7])00")
    _BRANCH_HPBX = re.compile(r"BRANCH_HPBX0([0-7])00")

    def _ud_conns(self):
        if getattr(self, "_ud_cache", None) is None:
            from native_trellis.globalise import generate_global_info
            self._ud_cache = generate_global_info(self.chip.get_max_row(), self.chip.get_max_col())["ud_conns"]
        return self._ud_cache

    def _tap_carrier(self, col, n):
        """Column carrying spine n for a tile at `col` (carrier k serves tiles k-1..k+2, i.e.
        k in col-2..col+1); the edge column 0 carries six spines, so an interior carrier wins."""
        ud = self._ud_conns()
        cands = [cc for cc in (col - 2, col - 1, col, col + 1) if 0 <= cc < len(ud) and n in ud[cc]]
        interior = [cc for cc in cands if cc > 0]
        return (interior or cands or [None])[0]

    def _vptx_tap_key(self, row, col, name):
        """G_VPTX0n00 in a tile whose column does not carry spine n: the spine vertical of
        the carrying column in the tap group (Diamond HPBX at C+1 <- VPTX at C, #109)."""
        mv = self._VPTX.fullmatch(name)
        if mv is None:
            return None
        cc = self._tap_carrier(col, int(mv.group(1)))
        if cc is None:
            return None
        g = self.rg.globalise_net(row, cc, name)
        return (g.loc.x, g.loc.y, g.id) if g.loc.x >= 0 and g.loc.y >= 0 else None

    def arc_gkey(self, row, col, name):
        """gkey for a decoded arc end. U_/D_VPTX at the spine row in a column not carrying spine n
        is the carrier's vertical (same tap rule as G_VPTX); fixed links keep plain gkey (#109)."""
        k = self.gkey(row, col, name)
        if k is None:
            m = self._UD_VPTX.fullmatch(name)
            if m:
                cc = self._tap_carrier(col, int(m.group(1)))
                if cc is not None:
                    g = self.rg.globalise_net(row, cc, name)
                    if g.loc.x >= 0 and g.loc.y >= 0:
                        return (g.loc.x, g.loc.y, g.id)
        return k

    def _global_family_key(self, row, col, name):
        if not name.startswith("G_"):
            return None
        tk = self._vptx_tap_key(row, col, name)
        if tk is not None:
            return tk
        from native_trellis.geometry import CENTER_MAP
        crow, ccol = CENTER_MAP[(self.chip.get_max_row(), self.chip.get_max_col())]
        for rx in self._CENTER_FAMILIES.values():
            if rx.fullmatch(name):
                return (ccol, crow, name)
        if self.device != "LCMXO2-1200":
            return None
        base = name[:-4] if name.endswith("_B2T") else name
        if base == "G_VSTX0700" and col >= self.chip.get_max_col():
            return (ccol, crow, "G_VSRX0500")        # right edge: HSSX0500 -> VSTX0700 (#238)
        if base in self._VSTX_EDGE:
            return (ccol, crow, f"G_VSRX0{self._VSTX_EDGE[base]}00")
        mv = self._VSTX.fullmatch(name)
        if mv:   # the column's VSTX wire is spine (col+3)%4 (+4 on VSTX0300)
            return (ccol, crow, f"G_VSRX0{(col + 3) % 4 + (4 if mv.group(1) == '3' else 0)}00")
        mx = self._HSSX.fullmatch(name)
        if mx:
            return (col, row, name) if (row, col) in self._hssx_stubs(int(mx.group(1))) else None
        mh = self._HSB.fullmatch(name)
        if mh:
            t = mh.group(1)
            if t in ("0000", "0400", "0100", "0500", "0200", "0600"):
                return (col, row, name)
            tr = self._HSB_TRACK.get(t)
            if tr is None:
                return None
            base, res = tr
            c_d = col + 1                                    # Diamond column
            anchor = 4 * ((c_d - res + 2) // 4) + res
            dc = anchor - 2                                  # tap column, graph numbering
            if dc < 0 and res == 1:                          # 0201 / 0601 at the left edge
                return (0, row, f"G_HSBX{self._HSB_EDGE_TAP[base]}")
            if dc < 0 and res == 0:                          # 0101 / 0501 at the left edge
                return (0, row, f"G_HSBX{self._HSB_EDGE_TAP0[base]}")
            if dc > self.chip.get_max_col() and res == 0 and base == "0400":
                return (self.chip.get_max_col(), row, "G_HSBX0500")   # right-edge tap -> 0501 (#238)
            return (dc, row, f"G_HSBX{base}") if 0 <= dc <= self.chip.get_max_col() else None
        return None

    def gkey(self, row, col, name):
        """Canonical node key, or None if the name globalises to an invalid
        (-1,-1) location (chip-global clock/spine longlines).

        For segment longlines (E3/W3/N3/S3 etc.) that fail at chip-edge tiles
        because their canonical endpoint would fall off the grid, we walk the
        origin back into the interior — the canonical key is the same for every
        valid origin of the same wire.

        Horizontal-span edge handling is limited to rules Diamond's own routes
        confirm (docs/lattice/machxo2/machxo2-diamond-oracle.md, #119)."""
        # NOTE: a bare-name rewrite of V02S0601/0701 -> V02N used to live here.
        # It rewrote only the UNPREFIXED spelling, so a hop-prefixed reference to
        # the same wire canonicalised differently and the net split.  Both halves
        # are gone; see _v02_alias() for why the spans are not aliases at all.

        g = self.rg.globalise_net(row, col, name)
        if g.loc.x >= 0 and g.loc.y >= 0:
            # Top/bottom-edge vertical-span canonicalization (net_merge_gap
            # defect).  When a name globalises to row 0 (top) or the max row
            # (bottom) and is a V##N/V##S span wire (span >= 2) it is a truncated
            # end of a vertical longline: the two ends land as V##N@(col,edge)
            # (driver/injection side) and V##S@(col,edge) (load/source side),
            # while the wire's load-bearing continuation lands one row into the
            # interior as the opposite-direction wire of the same span/index
            # (V##S resp. V##N).  globalise_net hands the two ends distinct keys,
            # so a signal driven onto the edge wire and consumed on its
            # continuation never unions -- leaving the recovered output/clock net
            # dangling.  Remap the truncated end onto its interior continuation
            # (one row inward) so they fuse into one net.  Keys off the
            # globalised RESULT row (not the input row) so hop-prefixed
            # references (e.g. a "N1_V<span>N<idx>" vertical longline) -- which
            # resolve to the edge from an interior tile -- are caught too.
            max_row = self.chip.get_max_row()
            if g.loc.y in (0, max_row):
                mv = self._VSPAN.match(self.rg.to_str(g.id))
                if mv and int(mv.group(1)) >= 2:
                    flip = "S" if mv.group(2) == "N" else "N"
                    cname = f"V{mv.group(1)}{flip}{mv.group(3)}"
                    crow = 1 if g.loc.y == 0 else max_row - 1
                    if self.wname_id(g.loc.x, crow, cname) is not None:
                        gc = self.rg.globalise_net(crow, g.loc.x, cname)
                        if gc.loc.x >= 0 and gc.loc.y >= 0:
                            # Normalise like every other exit, do NOT return
                            # raw.  This branch flips N->S; the bare-name
                            # rewrite at the top of gkey flips S->N.  Returning
                            # early let the two meet at one location holding
                            # opposite letters -- one physical wire, two keys.
                            # That is what stranded top-edge pads 85 and 86.
                            return self._v02_alias(gc.loc.x, gc.loc.y, gc.id)
            # The port takes the first carrier in col-2..col+1, which is the edge column 0
            # (all spines) for cols 1-2; Diamond serves them from the interior carrier (#109).
            mb = self._BRANCH_HPBX.fullmatch(name)
            if mb and g.loc.x == 0:
                cc = self._tap_carrier(col, int(mb.group(1)))
                if cc:
                    return (cc, g.loc.y, g.id)
            # Main return
            return self._v02_alias(g.loc.x, g.loc.y, g.id)

        gf = self._global_family_key(row, col, name)
        if gf is not None:
            return gf

        # Walk-back recovery for segment longlines near chip boundaries.
        m = (self._SEG_EAST.match(name)  or self._SEG_WEST.match(name) or
             self._SEG_NORTH.match(name) or self._SEG_SOUTH.match(name))
        if m:
            hops = int(m.group(1))
            wire = m.string
            is_east  = wire[0] == 'E'
            is_north = wire[0] == 'N'
            max_col  = self.chip.get_max_col()
            max_row  = self.chip.get_max_row()

            # Horizontal span whose hop leaves the die.  A span folds at the edge:
            # the wire named D, segment k at off-die position p is the SAME wire as the
            # opposite-direction one (same index+segment) at the mirror column
            # q = -1 - p (left) or 2*max_col + 1 - p (right).  Diamond's turnaround arcs
            # (H06W0000@C1 -> H06E0003@C3, H06E0001 -> H06W0004, ...) fit this for every
            # off-die distance, H02 and H06 (docs/lattice/machxo2/machxo2-diamond-oracle.md, #119).
            mh = re.match(r'^[EW]\d+_H(\d+)([EW])(\d+)$', name)
            if mh and ((is_east and col + hops > max_col) or (wire[0] == 'W' and col - hops < 0)):
                p = col + hops if is_east else col - hops
                q = 2 * max_col + 1 - p if p > max_col else -1 - p
                if 0 <= q <= max_col:
                    flip = "W" if mh.group(2) == "E" else "E"
                    gc = self.rg.globalise_net(row, q, f"H{mh.group(1)}{flip}{mh.group(3)}")
                    if gc.loc.x >= 0 and gc.loc.y >= 0:
                        return self._v02_alias(gc.loc.x, gc.loc.y, gc.id)
            if wire[0] == 'W' and col - hops < 0:
                return None

            # Vertical span whose hop runs off the top/bottom edge: reflects at the edge
            # into the opposite-letter span (rule below).  Generic walk-back would return
            # a neighbouring wire with the wrong letter, so this runs first.
            mvs = re.match(r'^[NS]\d+_V(\d+)([NS])(\d+)$', name)
            if mvs and ((is_north and row - hops < 0)
                        or (not is_north and wire[0] == 'S'
                            and row + hops > max_row)):
                # Overshoot 1 or 2 only (corpus: nothing else occurs); more would seize an
                # unrelated wire (an EFB data-out once fused with an address-in).
                overshoot = (hops - row) if is_north else (row + hops - max_row)
                flip = "S" if mvs.group(2) == "N" else "N"
                bare = f"V{mvs.group(1)}{flip}{mvs.group(3)}"
                if overshoot in (1, 2):
                    # Diamond turnaround (docs/lattice/machxo2/machxo2-diamond-oracle.md, #105):
                    # tap row T mirrors to 1-T (top) / 2*max_row-1-T (bottom), opposite letter.
                    tap = row - hops if is_north else row + hops
                    mrow = 1 - tap if is_north else 2 * max_row - 1 - tap
                    gp = self.rg.globalise_net(mrow, col, bare)
                    if gp.loc.x >= 0 and gp.loc.y >= 0:
                        return self._v02_alias(gp.loc.x, gp.loc.y, gp.id)

            for delta in range(1, hops + 1):
                if is_east or wire[0] == 'W':
                    probe_col = col - delta if is_east else col + delta
                    probe_row = row
                else:
                    probe_col = col
                    probe_row = row + delta if is_north else row - delta
                if not (0 <= probe_col <= max_col and 0 <= probe_row <= max_row):
                    continue
                g2 = self.rg.globalise_net(probe_row, probe_col, name)
                if g2.loc.x >= 0 and g2.loc.y >= 0:
                    return (g2.loc.x, g2.loc.y, g2.id)

        return None

    def bels_of(self, row, col):
        rc = (row, col)
        if rc in self._bel_cache:
            return self._bel_cache[rc]
        try:
            t = self.rg.tiles[self._pt.Location(col, row)]
        except Exception:
            self._bel_cache[rc] = {}
            return {}
        res = {}
        for bk, bel in t.bels.items():
            bname = self.rg.to_str(bk)
            pins = {}
            for pid, (wire, _pdir) in bel.pins.items():
                pins[self.rg.to_str(pid)] = self.remap(wire)
            res[bname] = pins
        self._bel_cache[rc] = res
        return res

    # ---- parsing -----------------------------------------------------------
    def parse_config(self, path):
        pc = ParsedConfig()
        cur_rc = None
        # Additive-section state.  The `.bram_init` / `.efb_block` sections are
        # emitted AFTER every `.tile` block; `mode` switches the parser out of
        # tile mode so their body lines are captured instead of silently
        # dropped by the tile-mode dispatch below.
        mode = "tile"          # "tile" | "bram" | "efb"
        cur_bram = None        # list currently being filled (points into pc.bram_init)
        cur_efb_sel = None     # sel of the .efb_block being filled
        with open(path) as fh:
            for line in fh:
                s = line.strip()
                # -- additive section headers (may follow the last tile) -------
                mb = BRAM_INIT_RE.match(s)
                if mb:
                    mode, cur_rc = "bram", None
                    cur_bram = []
                    pc.bram_init[int(mb.group(1))] = cur_bram
                    continue
                mf = EFB_BLOCK_RE.match(s)
                if mf:
                    mode, cur_rc = "efb", None
                    cur_efb_sel = int(mf.group(1), 0)   # group(1)=sel, (2)=flags, (3)=len
                    continue
                m = TILE_RE.match(s)
                if m:
                    mode = "tile"
                    # tile_rc is AUTHORITATIVE and the textual R/C in a tile
                    # name is not.  Trellis tile names number columns from 1
                    # ("R2C12:PLC") while routing-graph positions number them
                    # from 0 (that tile is at col 11) -- a naming convention,
                    # not a database error.  Reading coordinates out of the
                    # name shifts every R<r>C<c> tile (all PLC/EBR) one column
                    # right while prefixed tiles (CIB_*, PT*, PB*, PL*, PR*)
                    # stay put, which desynchronises PLC internals from the
                    # surrounding CIB routing chip-wide: FF/LUT outputs stop
                    # merging with the pad nets they drive.  Doing that cost
                    # 438 of 454 corpus targets their equivalence proof (#46).
                    cur_rc = self.tile_rc.get(f"{m.group(1)}:{m.group(2)}")
                    cur_tt = m.group(2)
                    if cur_rc:
                        pc.tile_type[cur_rc] = m.group(2)
                    continue
                # -- additive section bodies -----------------------------------
                if mode == "bram":
                    if s:  # whitespace-separated 9-bit hex words, 8 per line
                        cur_bram.extend(int(tok, 16) for tok in s.split())
                    continue
                if mode == "efb":
                    md = EFB_DATA_RE.match(s)
                    if md:
                        pc.efb_blocks[cur_efb_sel] = [
                            int(tok, 16) for tok in md.group(1).split()
                        ]
                    continue
                if cur_rc is None:
                    continue
                r, c = cur_rc
                # generic enum/word capture (hard IP: PLL, sysCONFIG, EBR) --
                # additive; the specific SLICE/LUT captures below are unchanged.
                me = ENUM_RE.match(s)
                if me:
                    pc.enums[(r, c)][me.group(1)] = me.group(2)
                else:
                    mw = WORD_RE.match(s)
                    if mw:
                        pc.words[(r, c)][mw.group(1)] = mw.group(2)
                m = ARC_RE.match(s)
                if m:
                    pc.arcs.append((r, c, m.group(1), m.group(2)))
                    pc.arc_tile_type[pc.arcs[-1]] = cur_tt
                    continue
                m = LUT_RE.match(s)
                if m:
                    pc.lut_init[(r, c, m.group(1), m.group(2))] = m.group(3)
                    continue
                m = SENUM_RE.match(s)
                if m:
                    pc.slice_enum[(r, c, m.group(1))][m.group(2)] = m.group(3)
        return pc

    # ---- unloaded clock-tree arcs (#109) -----------------------------------
    # Tap/DCC enable bits are shared across spine indices (F26B30: CLKO[0-3]T_DCC; PLC F9B45:
    # BRANCH_HPBX0n00 <- VPTX0n00), so every index decodes as on while Diamond routes only the
    # used ones. An arc into such a wire whose downstream reaches no load is not part of the netlist.
    _TREE = re.compile(r"^(?:G_|BRANCH_|L_|R_|U_|D_)?(?:CLK[IO]\d[TB]?_DCC|VPRX\d+|HPSX\d+|VPTX\d+|HPBX\d+)$")
    _PRUNABLE = re.compile(r"^(?:G_|BRANCH_|L_|R_|U_|D_)?(?:CLKO\d[TB]?_DCC|VPTX\d+|HPBX\d+)$")

    def _clock_links(self):
        """Directed (source key, sink key) fixed clock links (DB global conns + DCC buffer), cached."""
        if getattr(self, "_clock_links_cache", None) is None:
            saved = (self.clock_pairs, getattr(self, "fixed_comp", None))
            try:
                self.apply_clock_fixed_conns(DSU())
                self._clock_links_cache = set(self.clock_pairs)
            finally:
                self.clock_pairs, self.fixed_comp = saved[0], saved[1]
                if saved[1] is None:
                    del self.fixed_comp
        return self._clock_links_cache

    def prune_unloaded_clock_arcs(self, pc):
        """Move decoded arcs into a clock-tree wire (DCC out, VPTX, HPBX) whose downstream
        reaches no load from pc.arcs to pc.unloaded_arcs. Load = an arc into any wire outside the
        tree families, reached through decoded arcs and fixed clock links."""
        out = defaultdict(set)      # key -> successor keys
        load = set()                # keys with a non-tree consumer arc
        keyed = []
        for arc in pc.arcs:
            r, c, sink, src = arc
            ks, kd = self.arc_gkey(r, c, sink), self.arc_gkey(r, c, src)
            keyed.append((arc, ks, kd))
            if ks is None or kd is None:
                if kd is not None and ks is None:
                    load.add(kd)    # consumer the key map cannot resolve: assume load
                continue
            out[kd].add(ks)
            if not self._TREE.match(sink):
                load.add(kd)
        for kd, ks in self._clock_links():
            out[kd].add(ks)
        live = {}

        def reaches(k):
            seen, stack = {k}, [k]
            while stack:
                x = stack.pop()
                if x in load:
                    return True
                for y in out.get(x, ()):
                    if y not in seen:
                        seen.add(y)
                        stack.append(y)
            return False

        kept, dead = [], []
        for arc, ks, kd in keyed:
            if ks is not None and kd is not None and self._PRUNABLE.match(arc[2]):
                if ks not in live:
                    live[ks] = reaches(ks)
                if not live[ks]:
                    dead.append(arc)
                    continue
            kept.append(arc)
        pc.arcs = kept
        pc.unloaded_arcs = dead
        return len(dead)

    # ---- netlist recovery --------------------------------------------------
    def recover_netlist(self, pc):
        """Build nets + LUT4/FF cells from a ParsedConfig. Net naming order is
        preserved (n1, n2, ... in first-reference order) for stable output."""
        d = Design()
        dsu = d.dsu = DSU()
        src_keys = set()
        skipped = 0
        # JQ{idx} = pad input joint node; JA{idx} = pad output joint node.
        # At right/top/bottom-edge tiles, globalise_net() on the pad-side wire
        # name can return (-1,-1) (invalid) while the routing-side wire resolves
        # correctly. Detect this case: if sink OR source is a JQ/JA name, use
        # pad_fabric_node() as the authoritative canonical key for that side and
        # union it with the resolved routing-side key.
        import re as _re
        _JQ_RE = _re.compile(r'^JQ(\d)$')
        _JA_RE = _re.compile(r'^JA(\d)$')
        def _pad_key_for(r, c, name):
            m = _JQ_RE.match(name)
            if m:
                return self.pad_fabric_node(r, c, chr(ord('A') + int(m.group(1))), 'in')
            m = _JA_RE.match(name)
            if m:
                return self.pad_fabric_node(r, c, chr(ord('A') + int(m.group(1))), 'out')
            return None

        self.resolve_pclk_ties(pc)
        self.prune_unloaded_clock_arcs(pc)
        from lifters.machxo2_pll import route_through_tiles
        route_thru = route_through_tiles(pc)
        for (r, c, sink, source) in pc.arcs:
            if self._PLL_BYPASS.search(sink) and source.endswith("_PLL") and (r, c) not in route_thru:
                continue    # OUTDIVIDER_MUXA2=REFCLK: CLKI_PLL -> JCLKOP_PLL is inside the PLL bel (input and output are two nets)
            ks = self.arc_gkey(r, c, sink)
            kd = self.arc_gkey(r, c, source)
            # If either side failed to globalise, try pad_fabric_node fallback
            if ks is None:
                ks = _pad_key_for(r, c, sink)
            if kd is None:
                kd = _pad_key_for(r, c, source)
            if ks is None and kd is None:
                skipped += 1
                continue
            if ks is None or kd is None:
                # One side failed to globalise (common for routing wires at
                # right/top/bottom-edge tiles). Add the resolved side as a
                # singleton so it gets a net name even without a union partner.
                k = ks if ks is not None else kd
                dsu.union(k, k)
                skipped += 1
                continue
            dsu.union(ks, kd)
            src_keys.add(kd)
        d.n_arcs = len(pc.arcs)
        d.skipped_arcs = skipped

        # Union EFB output fixed connections.  These are hard-wired EFB→fabric
        # routes not present in the .config arcs.  Reading them from bits.db
        # and unioning them here lets any FF whose D-input wire traces back to
        # an EFB output get a real net name instead of "1'b0".
        # CIB_CFG0 tile location varies by device — look it up from the parsed
        # config rather than hardcoding, so LCMXO2-1200 (col=3) vs other sizes
        # (col=4 or larger) all resolve correctly.
        # the decode omits CIB_CFG0 when it has no set bit: place it from a sibling CFG tile (#223)
        from lifters import machxo2_cfgprims
        cfg0_loc = machxo2_cfgprims.tile_loc(pc, "CIB_CFG0") or (1, 4)
        efb_conns = self.load_efb_fixed_conns()
        if not pc.efb_blocks:   # no 0x72 block (UFM-only EFB leaves none): input pads only, JQ unrouted or EFB inputs routed (#223, #228)
            efb_used = any(k is not None and k in dsu.p for k in (
                self.gkey(cfg0_loc[0], cfg0_loc[1], w) for w, _p, dr in efb_conns
                if not self._EFB_PAD_WIRE.search(w)))   # an EFB input driven or an EFB output read: EFB present
            efb_conns = [x for x in efb_conns if not self._EFB_PAD_WIRE.search(x[0])
                         or self._pad_feeds_only_hard_ip(dsu, pc, x[0], cfg0_loc, efb_used)]
        d.efb_resolved = self.apply_efb_fixed_conns(
            dsu, efb_conns, cfg_row=cfg0_loc[0], cfg_col=cfg0_loc[1]
        )

        # GSR hard-IP input: always-on CFG fixed conn from a CIB pin (bits.db).
        d.gsr = self.apply_gsr_input(dsu, pc)
        from lifters import machxo2_dll
        d.dll_keys = machxo2_dll.apply(self, dsu, pc, self.dbroot)

        # Union PLC slice-output fast connections (F0..F7 -> adjacent-tile
        # HFxW/HFxE wires).  These always-on direct routes are absent from the
        # .config; without them a slice output that leaves the tile on a
        # fast-connect wire lands on an undriven fabric net, orphaning every cone
        # that reads it (the SPI-readback / miso path, issue #65).
        plc_conns = self.load_plc_fixed_conns()
        plc_tiles = [rc for rc, t in pc.tile_type.items() if t == "PLC"]
        d.plc_fc_applied = self.apply_plc_fixed_conns(dsu, plc_conns, plc_tiles)
        # EBR-row CIB fast-connect JF -> HF (db_overrides, #237): an EBR DO fed back to an EBR input.
        from db_overrides import fixed_corrections
        for rc, t in pc.tile_type.items():
            for snk, src in fixed_corrections("MachXO2", t):
                ka, kb = self.gkey(rc[0], rc[1], snk), self.gkey(rc[0], rc[1], src)
                if ka is not None and kb is not None:
                    dsu.union(ka, kb)

        # Carry chain, at CCU2 tiles ONLY.  A carry chain exists only through
        # CCU2 slices, so restricting the unions to those tiles wires up every
        # real chain without merging the dedicated carry wires of the whole
        # device into one net.
        ccu2_tiles = [(r, c) for (r, c, _sl), e in pc.slice_enum.items()
                      if e.get("MODE") == "CCU2"]
        d.plc_carry_applied = self.apply_plc_fixed_conns(
            dsu, self.load_plc_carry_conns(), sorted(set(ccu2_tiles)))
        # Across a tile boundary the chain runs slice D's FCO -> E1_HFIE0000 -> next tile's FCI
        # (slice A).  Both slices must be CCU2: a lone chain end must not weld to whatever sits
        # next to it (the 77-tile fusion in `_load_plc_conns`).  Diamond routes exactly this
        # (R5C18_FCO -> R5C19_HFIE0000 -> R5C19_FCI, constructs adder/counter/sub/lt/eq).
        ccu2 = {(r, c, sl) for (r, c, sl), e in pc.slice_enum.items() if e.get("MODE") == "CCU2"}
        for (r, c, sl) in sorted(ccu2):
            if sl == "D" and (r, c + 1, "A") in ccu2:
                ko, ki = self.gkey(r, c, "FCO"), self.gkey(r, c, "E1_HFIE0000")
                if ko is not None and ki is not None:
                    dsu.union(ko, ki)
                    d.plc_carry_applied += 1

        # Wide-mux tree.  Unlike the carry chain there is no config bit saying
        # a slice uses its muxes, so this must go in at every PLC tile; the
        # wiring is hardwired in silicon regardless, and a mux nothing drives
        # or reads simply leaves an inert net behind.
        d.plc_ofx_applied = self.apply_plc_fixed_conns(
            dsu, self.load_plc_ofx_conns(), plc_tiles)

        # RAMW -> DPRAM write wiring is hardwired; only at tiles holding a RAMW slice.
        ramw_tiles = sorted({(r, c) for (r, c, _sl), e in pc.slice_enum.items()
                             if e.get("MODE") == "RAMW"})
        self.apply_plc_fixed_conns(dsu, self.load_plc_ramw_conns(), ramw_tiles)

        d.clock_fc_applied = self.apply_clock_fixed_conns(dsu, pc)
        d.eclk_pad_cells = self.eclk_pad_cells
        d.pclk_pad_applied = self.apply_pclk_pad_conns(dsu, pc)
        d.pad_fc_applied = self.apply_pad_fixed_conns(dsu, pc)
        self.apply_device_links(dsu)

        d.used_roots = {dsu.find(k) for k in src_keys}

        net_name = d.net_name
        counter = [0]

        def net_of(key):
            root = dsu.find(key)
            if root not in net_name:
                counter[0] += 1
                net_name[root] = f"n{counter[0]}"
            return net_name[root]

        def connected(key):
            return key in dsu.p

        for k in d.dll_keys:
            net_of(k)
        # an ECLKSYNC output bus read only by a CLKDIV / DQSDLL has no logic consumer to name it (#212)
        from lifters import machxo2_clkprim
        for (er, ec, en_) in machxo2_clkprim.eclksync_sites(pc, self.dbroot):
            for side in "TB":
                k = self.gkey(er, ec, f"G_{side}ECLK{en_}")
                if k is not None and k in dsu.p:
                    net_of(k)

        # ---- degenerate (constant) LUTs ----
        # A LUT whose INIT is all-0 / all-1 computes a constant regardless of its
        # inputs.  Such cells are not emitted as logic, but their fabric output
        # net must resolve to the constant: without this a downstream FF/LUT that
        # reads an all-1 LUT falls through to the "1'b0" default and a constant 1
        # is silently recovered as 0.  Map the DSU root of each constant LUT's F
        # output to the literal here (after all arc/EFB unions, before any net is
        # named) so both LUT-input and FF-input resolution see it.
        const_by_root = {}
        for (r, c, sl, k), init in pc.lut_init.items():
            s = set(init)
            if s not in ({"0"}, {"1"}):
                continue
            # In CCU2 mode F is `LUT4(INIT) XOR carry-in`, so even an all-0 INIT
            # does NOT make F constant -- it makes F track FCI.  Leave these to
            # the CCU2 pass below.
            if pc.slice_enum.get((r, c, sl), {}).get("MODE") == "CCU2":
                continue
            pins = self.bels_of(r, c).get(f"SLICE{sl}.K{k}")
            if not pins:
                continue
            fkey = pins.get("F")
            if fkey is None:
                continue
            # DPRAM / RAMW: the INIT word is RAM contents (all-0 = empty RAM), not
            # a LUT function; F is the RAM read port, not a constant (#113).  Root
            # F (it is a real net) but leave it unmapped to a literal.
            if pc.slice_enum.get((r, c, sl), {}).get("MODE") in ("DPRAM", "RAMW"):
                dsu.union(fkey, fkey)
                continue
            dsu.union(fkey, fkey)          # ensure the root exists in the DSU
            const_by_root[dsu.find(fkey)] = "1'b1" if s == {"1"} else "1'b0"

        # Kept out of resolve(): folding them into LUT/CCU2 inputs makes the vendor tool constant-fold
        # INITs (V07 prim LUT INIT 98.74% -> 95.52%).  Used for ODDR D inputs only (load.py).
        absent_const = {}
        # A routed F output whose INIT word is absent holds the bits.db default 0xFFFF
        # (constant 1) in plain LUT mode: read from the bits, not inferred (#208).
        for (r, c, sl) in sorted((r, c, sl) for (r, c), t in pc.tile_type.items()
                                 if t == "PLC" for sl in "ABCD"):
            if pc.slice_enum.get((r, c, sl), {}).get("MODE") in ("CCU2", "DPRAM", "RAMW"):
                continue
            for k in ("0", "1"):
                if (r, c, sl, k) in pc.lut_init:
                    continue
                pins = self.bels_of(r, c).get(f"SLICE{sl}.K{k}")
                fkey = pins.get("F") if pins else None
                if fkey is None or fkey not in dsu.p or dsu.find(fkey) not in d.used_roots:
                    continue
                absent_const[dsu.find(fkey)] = "1'b1"

        d.const_by_root = {**const_by_root, **absent_const}
        d.absent_const_by_root = absent_const

        def resolve(key, default):
            """Net name for key, a constant literal if the key resolves to a
            degenerate (constant) LUT output, or `default` if unconnected."""
            if key is None or not connected(key):
                return default
            root = dsu.find(key)
            if root in const_by_root:
                return const_by_root[root]
            return net_of(key)

        # ---- LUT4s ----
        for (r, c, sl, k), init in pc.lut_init.items():
            if set(init) in ({"0"}, {"1"}):
                continue
            # A CCU2 (carry) slice's F output is NOT the bare LUT4 -- it is
            # `LUT4(INIT) XOR carry-in`.  Emitting it here as a plain LUT4 does
            # not under-connect, it MIS-connects: the recovered logic silently
            # drops the carry term.  The CCU2 pass below models it properly.
            if pc.slice_enum.get((r, c, sl), {}).get("MODE") == "CCU2":
                continue
            pins = self.bels_of(r, c).get(f"SLICE{sl}.K{k}")
            if not pins:
                continue

            def innet(pn):
                return resolve(pins.get(pn), None)

            fkey = pins.get("F")
            z = net_of(fkey) if fkey is not None else None
            d.luts.append({
                "name": f"lut_r{r}c{c}_{sl}k{k}",
                "init": init,
                "a": innet("A"), "b": innet("B"),
                "c": innet("C"), "d": innet("D"),
                "z": z,
                "z_used": fkey is not None and dsu.find(fkey) in d.used_roots,
            })

        plc_tiles = {(r, c) for (r, c, _sl) in pc.slice_enum}
        plc_tiles |= {(r, c) for (r, c, _sl, _k) in pc.lut_init}

        # ---- wide muxes (PFUMX -> OFX0, L6MUX21 -> OFX1) and CCU2 carry ----
        #
        # Runs BEFORE the flip-flop pass, exactly as the plain-LUT pass does:
        # a register fed straight off its paired LUT reads that LUT's F key out
        # of the DSU, and only emitting the cell puts the key there.  Run this
        # after the FF pass instead and every CCU2 sum feeding a register
        # silently resolves to the 1'b0 default.
        #
        # Both are pure SLICE STRUCTURE: no config bit enables them, so their
        # presence is decided entirely by the routing graph (is the OFX output
        # net consumed? is MODE=CCU2?).  Neither was modelled before, which is
        # why a 64:1 constant mux ("read back an ident over SPI") recovered with
        # its output net undriven, and why every counter recovered without its
        # carry term (#46).
        #
        # Semantics are the vendor's, from Lattice's own simulation model
        # (yosys lattice/common_sim.vh, module TRELLIS_COMB):
        #     PFUMX    lut5_mux (.ALUT(F1), .BLUT(F),   .C0(M), .Z(OFX));  -> OFX0 = M ? F1  : F
        #     L6MUX21  lutx_mux (.D0(FXA),  .D1(FXB),   .SD(M), .Z(OFX));  -> OFX1 = M ? FXB : FXA
        #     CCU2:  F   = LUT4(INIT)(A,B,C,D) ^ (INJECT1 ? 0 : FCI)
        #            FCO = (~l4o & (INJECT1 ? 0 : LUT2(INIT[3:0])(A,B))) | (l4o & FCI)
        # and the ALUT/BLUT sense is corroborated by nextpnr's ECP5 packer,
        # which moves PFUMX.ALUT onto the LUT's F1 pin (ecp5/pack.cc).
        #
        # Emitted as pseudo-LUT4 cells -- the same device the distributed-RAM
        # pass above uses -- so no new cell type reaches the schema, load.py,
        # verilog.py or the reachability passes.  A 2:1 mux `Z = C ? B : A` is
        # INIT=0xCACA; `Z = A ^ B` is INIT=0x6666.
        MUX2_INIT = "1100101011001010"   # 0xCACA: Z = C ? B : A
        XOR2_INIT = "0110011001100110"   # 0x6666: Z = A ^ B
        carry_driven = set()             # FCO roots we have emitted a driver for
        # FCI roots of every CCU2-mode slice: an FCO is a real net only if it
        # is routed away or feeds one of these (Diamond names no FCO net else).
        ccu2_fci_roots = set()
        for (r0, c0, sl0), e0 in pc.slice_enum.items():
            if e0.get("MODE") == "CCU2":
                for k0 in (0, 1):
                    k0p = self.bels_of(r0, c0).get(f"SLICE{sl0}.K{k0}") or {}
                    if k0p.get("FCI") is not None:
                        # FCI is read by the sum (F or Q used) or by FCO when the LUT4 can be 1 with
                        # its unrouted inputs low; a chain-start half (INIT 0xF000, nothing used)
                        # ignores the wired-in FCO of the previous tile's chain end (#225).
                        i0 = pc.lut_init.get((r0, c0, sl0, str(k0)), "1" * 16)
                        routed = [k0p.get(pn) is not None and connected(k0p[pn]) for pn in "ABCD"]
                        live = any(i0[15 - m] == "1" for m in range(16)
                                   if all(routed[bit] or not (m >> bit) & 1 for bit in range(4)))
                        f0k, q0k = k0p.get("F"), (self.bels_of(r0, c0).get(f"SLICE{sl0}.FF{k0}") or {}).get("Q")
                        if ff_d_source(e0, k0) != "F":      # D fed from M: Q does not read the sum
                            q0k = None
                        sum_used = any(x is not None and x in dsu.p and dsu.find(x) in d.used_roots
                                       for x in (f0k, q0k))
                        if k0 == 1 or live or sum_used:
                            ccu2_fci_roots.add(dsu.find(k0p["FCI"]))
        enum_def = plc_enum_defaults(self.dbroot)   # missing enum key = bits.db default

        def internal_net(tag):
            """Name a net internal to a slice (no fabric wire, hence no DSU
            root).  Keyed off the DSU-root namespace with a marker tuple that
            no (row, col, wire) key can collide with, so it still lands in
            all_nets and keeps the n<k> numbering contiguous."""
            counter[0] += 1
            name = f"n{counter[0]}"
            net_name[("slice_internal", tag)] = name
            return name

        for (r, c) in sorted(plc_tiles):
            bels = self.bels_of(r, c)

            # -- wide muxes --
            # Every slice HAS both muxes, so emitting them unconditionally would
            # add 8 dead cells per PLC tile chip-wide.  A mux is in this design
            # if its OFX output is consumed, and there are two ways to consume
            # it: the switchbox routes it away (an arc source, hence a used
            # root), or -- for OFX0 only -- it feeds an OFX1 mux over the
            # hardwired FXA/FXB tree, which is a fixed_conn and never an arc.
            # Miss the second and a LUT6 recovers with its top mux driven by
            # nothing, which is exactly how the 64:1 ident mux lost `miso`.
            def _ofx_key(sl, k):
                pins = bels.get(f"SLICE{sl}.K{k}")
                ofx = pins.get("OFX") if pins else None
                return pins, ofx

            wanted = set()
            for sl in "ABCD":
                pins, ofx = _ofx_key(sl, 1)
                if ofx is None or dsu.find(ofx) not in d.used_roots:
                    continue
                wanted.add((sl, 1))
                for p in ("FXA", "FXB"):      # what this LUT6's halves need
                    k_in = pins.get(p)
                    if k_in is not None:
                        wanted.add(dsu.find(k_in))
            for sl in "ABCD":
                _pins, ofx = _ofx_key(sl, 0)
                if ofx is not None and (dsu.find(ofx) in d.used_roots
                                        or dsu.find(ofx) in wanted):
                    wanted.add((sl, 0))

            for sl in "ABCD":
                for k, (a_pin, b_pin) in ((0, ("F", "F1")), (1, ("FXA", "FXB"))):
                    if (sl, k) not in wanted:
                        continue
                    pins, ofx = _ofx_key(sl, k)
                    d.luts.append({
                        "name": f"ofx{k}_r{r}c{c}_{sl}",
                        "init": MUX2_INIT,
                        "a": resolve(pins.get(a_pin), "1'b0"),
                        "b": resolve(pins.get(b_pin), "1'b0"),
                        "c": resolve(pins.get("M"), "1'b0"),
                        "d": None,
                        "z": net_of(ofx),
                        "z_used": True,
                    })

            for sl in "ABCD":
                senum = pc.slice_enum.get((r, c, sl), {})

                # -- CCU2 carry --
                if senum.get("MODE") != "CCU2":
                    continue
                cc = {}
                for k in (0, 1):
                    init = pc.lut_init.get((r, c, sl, str(k)))
                    pins = bels.get(f"SLICE{sl}.K{k}")
                    if not pins:
                        continue
                    fkey = pins.get("F")
                    if fkey is None:
                        continue
                    if init is None:
                        # Absent INIT word = bits.db default 0xFFFF (a real half
                        # with constant-1 LUT, e.g. a chain-top carry capture).
                        # Emit only if something reads the half.
                        ffq = (bels.get(f"SLICE{sl}.FF{k}") or {}).get("Q")
                        fco_k = pins.get("FCO")
                        if not (dsu.find(fkey) in d.used_roots
                                or (ffq is not None and dsu.find(ffq) in d.used_roots)
                                or (fco_k is not None and dsu.find(fco_k) in d.used_roots)
                                or (k == 0 and pc.lut_init.get((r, c, sl, "1")) is not None)):
                            continue
                        init = "1" * 16
                    # Absent enum = bits.db default (INJECT1_x defaults to YES).
                    inject = senum.get(f"CCU2.INJECT1_{k}",
                                       enum_def[f"SLICE{sl}.CCU2.INJECT1_{k}"]) == "YES"
                    # The carry-in only exists if something drives it: the
                    # chain head's FCI is unioned to the tile's routing-side
                    # node by a fixed_conn, so it always resolves to SOME net
                    # even when the chain starts here.  Accept it only when an
                    # arc really sources it, or when we emitted the FCO that
                    # feeds it; otherwise the head would read a floating net.
                    fci_key = pins.get("FCI")
                    fci = "1'b0"
                    if fci_key is not None:
                        fr = dsu.find(fci_key)
                        if fr in d.used_roots or fr in carry_driven:
                            fci = resolve(fci_key, "1'b0")
                    # INJECT1 gates the carry out of the SUM only.
                    fci_sum = "1'b0" if inject else fci
                    ins = {p: resolve(pins.get(p), None) for p in "ABCD"}
                    base = f"r{r}c{c}_{sl}k{k}"
                    cc[k] = {"init": init, "inject": inject, "ins": ins, "fci": fci, "fkey": fkey,
                             "fcokey": None, "fci_key": fci_key}

                    if fci_sum == "1'b0":
                        l4o = net_of(fkey)          # F == l4o, emit straight out
                    else:
                        l4o = internal_net(f"{base}_l4o")
                    d.luts.append({
                        "name": f"ccu2_{base}_l4",
                        "init": init,
                        "a": ins["A"], "b": ins["B"], "c": ins["C"], "d": ins["D"],
                        "z": l4o,
                        "z_used": True,
                    })
                    if fci_sum != "1'b0":
                        d.luts.append({
                            "name": f"ccu2_{base}_sum",
                            "init": XOR2_INIT,
                            "a": l4o, "b": fci_sum, "c": None, "d": None,
                            "z": net_of(fkey),
                            "z_used": dsu.find(fkey) in d.used_roots,
                        })

                    fcokey = pins.get("FCO")
                    if fcokey is None:
                        continue
                    fco_root = dsu.find(fcokey)
                    if fco_root not in d.used_roots and fco_root not in ccu2_fci_roots:
                        continue
                    cc[k]["fcokey"] = fcokey
                    # COUT = (~prop & gen) | (prop & CIN), i.e. prop ? CIN : gen
                    # -- the same 2:1 mux, selected by prop (== l4o).
                    #
                    # `gen` is the part worth stating precisely, because the
                    # generic Lattice COMB model in yosys's lattice/common_sim.vh
                    # states it differently and following that gives a carry
                    # chain that is silently always 0.  Lattice's OWN MachXO2
                    # CCU2D model (Diamond ispfpga/verilog/data/machxo2/CCU2D.v)
                    # is the authority here:
                    #     y3  = INIT[12 + {B,A}]        <- the HIGH nibble
                    #     gen = INJECT1 ? 1'b1 : ~y3    <- negated, and 1 (not 0)
                    #                                      when INJECT1 is set
                    # Checked against the real counter: INIT=0x0555 with A=cnt[0]
                    # gives sum=~A and cout=A, which is exactly what +1 needs.
                    gen = "1'b1"
                    if not inject:
                        gen = internal_net(f"{base}_gen")
                        # High nibble, inverted; replicated so the LUT4 ignores
                        # C/D.  The init string is MSB-first, so INIT[15:12] is
                        # its first four characters and the nibble repeats.
                        hi = "".join("1" if ch == "0" else "0" for ch in init[:4])
                        d.luts.append({
                            "name": f"ccu2_{base}_gen",
                            "init": hi * 4,
                            "a": ins["A"], "b": ins["B"], "c": None, "d": None,
                            "z": gen,
                            "z_used": True,
                        })
                    carry_driven.add(dsu.find(fcokey))
                    d.luts.append({
                        "name": f"ccu2_{base}_fco",
                        "init": MUX2_INIT,       # Z = C ? B : A
                        "a": gen, "b": fci, "c": l4o, "d": None,
                        "z": net_of(fcokey),
                        "z_used": True,
                    })

                if len(cc) == 2:
                    # Primitive view: CCU2D(INIT0, INIT1, CIN, A0..D1) -> S0, S1, COUT.  Every net
                    # name below was already allocated by the pseudo-LUT pass above.
                    d.ccu2.append({
                        "name": f"r{r}c{c}_{sl}",
                        "init0": cc[0]["init"], "init1": cc[1]["init"],
                        "inject0": cc[0]["inject"], "inject1": cc[1]["inject"],
                        "cin": cc[0]["fci"],
                        # unrouted LUT input = constant 0: Diamond folds a tied 1 into INIT, never a pin bit (#219)
                        "ins0": {p: v or "1'b0" for p, v in cc[0]["ins"].items()},
                        "ins1": {p: v or "1'b0" for p, v in cc[1]["ins"].items()},
                        "s0": net_name.get(dsu.find(cc[0]["fkey"])),
                        "s1": net_name.get(dsu.find(cc[1]["fkey"])),
                        "cout": (net_name.get(dsu.find(cc[1]["fcokey"]))
                                 if cc[1]["fcokey"] is not None else None),
                        "cin_driven": cc[0]["fci"] != "1'b0",
                    })

        # ---- flip-flops ----
        di_arc_sinks = {(r, c, sk) for (r, c, sk, _s) in pc.arcs if sk.startswith("DI")}
        for (r, c) in sorted(plc_tiles):
            tenum = pc.enums.get((r, c), {})
            bels = self.bels_of(r, c)
            for sl in "ABCD":
                senum = pc.slice_enum.get((r, c, sl), {})
                for j in (0, 1):
                    pins = bels.get(f"SLICE{sl}.FF{j}")
                    if not pins:
                        continue
                    qkey = pins.get("Q")
                    if qkey is None or dsu.find(qkey) not in d.used_roots:
                        continue
                    # See ff_d_source() for the REG{j}.SD semantics.  The
                    # DI wire never appears in config arcs (F→DI is an
                    # internal fixed path), so the DI case resolves
                    # straight to the paired LUT's F output key.
                    sd = senum.get(f"REG{j}.SD", "1")
                    d_default = "1'b0"
                    di_const_z = None
                    if ff_d_source(senum, j) == "F":
                        dkey = bels.get(f"SLICE{sl}.K{j}", {}).get("F")
                        # An explicit DI<-OFX arc moves D off the F->DI default.
                        di_key = pins.get("DI")
                        di_arc = (di_key is not None
                                  and (r, c, f"DI{2 * 'ABCD'.index(sl) + j}") in di_arc_sinks)
                        if di_arc:
                            dkey = di_key
                        # A used register whose paired LUT slot carries no INIT
                        # word has had that LUT optimized to a constant and
                        # removed; its DI has no logic source and floats to the
                        # slice VCC, so the register loads a constant 1.  (A
                        # constant-0 register is dropped entirely by the vendor
                        # tool, so a materialized register with a bare paired
                        # slot is always the const-1 case.)  Without this the D
                        # falls through to the 1'b0 default and a registered
                        # constant 1 is silently recovered as 0.
                        #
                        # The absent INIT word is the WHOLE signal.  No INIT
                        # word means no LUT, which means nothing drives F --
                        # whether or not the F wire itself shows up in the DSU,
                        # which it often does because some arc names it.  An
                        # earlier `not connected(dkey)` clause required it to be
                        # absent too, so every one of these registers instead
                        # resolved its D to a real but undriven net and read as
                        # 0.  That is what made lut4_all1 / nand4 / notbit08..15
                        # (all constant-1 once D is tied low) fail LEC (#46).
                        # Memory modes are excluded: there the DPRAM pass
                        # synthesises a driver onto F with no INIT word present.
                        # CCU2 halves are excluded too: an absent INIT is 0xFFFF
                        # there, but F is still sum/carry logic.
                        if ((r, c, sl, str(j)) not in pc.lut_init
                                and not di_arc
                                and senum.get("MODE") not in ("DPRAM", "RAMW", "CCU2")):
                            dkey, d_default = None, "1'b1"
                            fk = bels.get(f"SLICE{sl}.K{j}", {}).get("F")
                            if fk is None or dsu.find(fk) not in d.const_by_root:
                                # bits.db default INIT 0xFFFF is still a LUT cell with an output net (#220)
                                di_const_z = (net_of(fk) if fk is not None and connected(fk)
                                              else internal_net(("di_const", r, c, sl, j)))
                    else:
                        dkey = pins.get("M")

                    # net_or == resolve(): a degenerate-constant D/CLK/CE/LSR
                    # source yields its constant literal (e.g. a const-1 LUT
                    # feeding D gives 1'b1, not the 1'b0 fall-through default).
                    net_or = resolve

                    # Unresolved D = a missing connection (a fault); d_fault names
                    # the cause so it is counted, not hidden (#113).
                    d_fault = None
                    m_tied0 = False
                    if d_default == "1'b0" and (dkey is None or not connected(dkey)):
                        if ff_d_source(senum, j) == "F":
                            d_fault = "F-unconnected"
                        else:
                            # Unrouted M = vendor M{j}MUX:0, constant 0 (16/16 in corpus, #113)
                            m_tied0 = True
                    q_net = net_of(qkey)    # net numbering follows creation order
                    if d_fault in ("F-unconnected", "M-unconnected"):
                        # No source resolved: D is an explicit undriven net, never a
                        # constant literal posing as recovered logic (#113).
                        d_net = internal_net(("unresolved_d", r, c, sl, j))
                    elif di_const_z is not None:
                        d_net = di_const_z
                        d.luts.append({
                            "name": f"lut_r{r}c{c}_{sl}k{j}", "init": "1" * 16,
                            "a": None, "b": None, "c": None, "d": None,
                            "z": di_const_z, "z_used": True,
                        })
                    else:
                        d_net = net_or(dkey, d_default)
                        # Explicit all-0 INIT LUT on the F->DI path: the vendor kept the
                        # register, so keep the LUT as a cell with an output net (#224).
                        if (d_net == "1'b0" and d_default == "1'b0" and dkey is not None
                                and ff_d_source(senum, j) == "F"
                                and (r, c, f"DI{2 * 'ABCD'.index(sl) + j}") not in di_arc_sinks
                                and (r, c, sl, str(j)) in pc.lut_init
                                and set(pc.lut_init[(r, c, sl, str(j))]) == {"0"}
                                and senum.get("MODE") not in ("DPRAM", "RAMW", "CCU2")
                                and senum.get(f"REG{j}.REGSET", enum_def[f"SLICE{sl}.REG{j}.REGSET"]) == "RESET"):
                            d_net = net_of(dkey)
                            d.luts.append({
                                "name": f"lut_r{r}c{c}_{sl}k{j}", "init": "0" * 16,
                                "a": None, "b": None, "c": None, "d": None,
                                "z": d_net, "z_used": True,
                            })
                    # RESET register with D = constant 0 never changes; the vendor
                    # tool drops it, so a materialised one is a lost connection.
                    if (d_net == "1'b0" and d_fault is None and not m_tied0 and senum.get(
                            f"REG{j}.REGSET", enum_def[f"SLICE{sl}.REG{j}.REGSET"]) == "RESET"):
                        d_fault = "const-0"
                    gsr_en = senum.get("GSR", enum_def[f"SLICE{sl}.GSR"]) == "ENABLED"
                    gsr_net = resolve(d.gsr["key"], None) if (d.gsr and gsr_en) else None
                    d.ffs.append({
                        "name": f"ff_r{r}c{c}_{sl}{j}",
                        "q": q_net,
                        "d": d_net,
                        "d_fault": d_fault,
                        "clk": net_or(pins.get("CLK"), "1'b0"),
                        "ce": net_or(pins.get("CE"), "1'b1"),
                        "lsr": net_or(pins.get("LSR"), "1'b0"),
                        "regset": senum.get(f"REG{j}.REGSET", enum_def[f"SLICE{sl}.REG{j}.REGSET"]),
                        "sd": sd,
                        "gsr": senum.get("GSR", enum_def[f"SLICE{sl}.GSR"]),   # absent = bits.db default (ENABLED)
                        "gsr_net": gsr_net,
                        "gsr_mode": d.gsr["mode"] if d.gsr else "NONE",
                        # input inverters: tile enums CLKn.CLKMUX / LSRn.LSRMUX, slice CEMUX
                        "clk_inv": tenum.get(f"CLK{'ABCD'.index(sl)}.CLKMUX") == "INV",
                        "ce_inv": senum.get("CEMUX") == "INV",
                        "lsr_inv": tenum.get(f"LSR{'ABCD'.index(sl)}.LSRMUX") == "INV",
                        # tile enum LSR{slice}.SRMODE: ASYNC | LSR_OVER_CE
                        "srmode": pc.enums.get((r, c), {}).get(
                            f"LSR{'ABCD'.index(sl)}.SRMODE",
                            enum_def[f"LSR{'ABCD'.index(sl)}.SRMODE"]),
                    })
                    # ffs.dtype: REGSET value (default SET = reset-to-1), ';ASYNC' when LSR is async
                    _ff = d.ffs[-1]
                    _ff["dtype"] = _ff["regset"] + (
                        ";ASYNC" if _ff["srmode"] == "ASYNC" and _ff["lsr"] != "1'b0" else "")
                    # input inverters of used controls (#258): readers apply them (verilog.py)
                    for _k, _pin in (("lsr_inv", "lsr"), ("ce_inv", "ce"), ("clk_inv", "clk")):
                        if _ff[_k] and _ff[_pin] not in ("1'b0", "1'b1"):
                            _ff["dtype"] += f";{_pin}inv=1"

        # Force net names for all arc endpoints, including pad nodes that only
        # connect to hard IP (EBR write ports, SPI config port) or drive
        # external pins. Without this, their DSU roots exist but net_name has
        # no entry, so pad_net() returns None even though the arc is present.
        for (r, c, sink, source) in pc.arcs:
            for name in (sink, source):
                k = self.gkey(r, c, name)
                if k is not None and k in dsu.p:
                    net_of(k)
        for port in d.efb_resolved:     # pad->EFB hard-wired pip: no arc names it, so the pad net is otherwise unnamed (#223)
            if port in EFB_PAD_INPUT_BLOCK and port in dsu.p:
                net_of(port)
        for k in (*getattr(self, "eclk_default_keys", ()), *getattr(self, "pllcs_keys", ())):
            net_of(k)    # gearing ECLK pins on the default mux state; PLLREFCS output nets

        # ---- distributed RAM (DPRAM read + RAMW write) ----
        # MachXO2 distributed RAM uses three adjacent slices at one tile:
        #   SLICEC (MODE=RAMW): write port — D0/D1 are the two write-data bits
        #   SLICEA (MODE=DPRAM): read port for bit 0 — K0.F/K1.F are async read outputs
        #   SLICEB (MODE=DPRAM): read port for bit 1 — K0.F/K1.F are async read outputs
        #
        # The write→read data flow goes through the LUT SRAM cells and is not captured
        # by any config arc or fixed_conn.  We model each RAMW/DPRAM site as a pair of
        # pseudo-LUT entries (INIT=0xAAAA, single-input pass-through) so that
        # reachability correctly flows from RAMW write data through to the DPRAM read
        # outputs consumed by downstream fabric FFs.
        #
        # RAMW.D0 → SLICEA K0.F and K1.F (bit 0 of the stored value)
        # RAMW.D1 → SLICEB K0.F and K1.F (bit 1 of the stored value)
        #
        # This pass runs AFTER net_of() has assigned all canonical net names so that
        # the net numbering is identical to a run without distributed RAM (stable names).
        for (r, c, sl) in pc.slice_enum:
            if pc.slice_enum[(r, c, sl)].get("MODE") != "RAMW":
                continue
            bels_here = self.bels_of(r, c)
            ramw_pins = bels_here.get("SLICEC.RAMW", {})
            # Hardware mapping from the Diamond oracle (scripts/dpram_oracle.py, DPR16X4C):
            #   DI0..DI3 = RAMW LUT1 inputs A1..D1 (wires A5..D5), WD<n> -> DPRAM slice K input
            #   DO0 = SLICEA K0.F, DO1 = SLICEA K1.F, DO2 = SLICEB K0.F, DO3 = SLICEB K1.F
            # (one F output per bit; the earlier B1/D1/C1/A1 -> both K0 and K1 table was wrong).
            for bit, dpram_sl, k, ramw_pin in (
                (0, "A", 0, "A1"), (1, "A", 1, "B1"), (2, "B", 0, "C1"), (3, "B", 1, "D1")
            ):
                d_key = ramw_pins.get(ramw_pin)
                # Unrouted write data = vendor-tied constant 0 (cf. M{j}MUX:0).
                tied0 = d_key is None or not connected(d_key)
                d_net = "1'b0" if tied0 else net_of(d_key)
                f_key = bels_here.get(f"SLICE{dpram_sl}.K{k}", {}).get("F")
                if f_key is None:
                    continue
                if not connected(f_key):
                    dsu.union(f_key, f_key)
                f_net = net_of(f_key)
                d.luts.append({
                    "name": f"dpram_r{r}c{c}_d{bit}k{k}",
                    "init": "1010101010101010",  # INIT=0xAAAA: F=A (pass-through)
                    "a": d_net, "b": None, "c": None, "d": None,
                    "z": f_net,
                    "z_used": dsu.find(f_key) in d.used_roots,
                })

        d.all_nets = sorted(set(net_name.values()), key=lambda s: int(s[1:]))

        # Issue #78: Guard against the specific gkey collision that silently fuses
        # a pad-input net with an FF Q net.  The routing graph has many wires that
        # legitimately share a canonical key (hop-prefix aliases, N/S direction-flip
        # pairs at edges, clock-spine variants) — those are NOT bugs.  The actual
        # bug is when a JQ pad-input wire and an FF Q output wire end up with the
        # same canonical key, causing the DSU to fuse pad-side and fabric-side nets.
        # That is directly detectable post-recovery: the fused net appears in both
        # design.ffs (as a Q net) and as the fabric-side of a JQ arc.
        _JQ_collision_re = re.compile(r'^JQ(\d)$')
        ff_q_nets = {ff["q"] for ff in d.ffs if ff.get("q")}
        pad_q_fusions = []
        for (r, c, sink, src) in pc.arcs:
            m_jq = _JQ_collision_re.match(sink)
            if not m_jq:
                continue
            k_src = self.gkey(r, c, src)
            if k_src is None:
                continue
            root = dsu.find(k_src)
            net = net_name.get(root)
            if net and net in ff_q_nets:
                pio = chr(ord('A') + int(m_jq.group(1)))
                pad_q_fusions.append(
                    f"R{r}C{c}:PIO{pio} pad-input fused with FF Q net {net!r}"
                )
        if pad_q_fusions:
            from db import die
            die(
                "gkey canonicalization collision — pad input fused with FF output "
                "(#78):\n" + "\n".join(f"  {msg}" for msg in pad_q_fusions)
            )

        return d

    # ---- pad connectivity --------------------------------------------------
    def arc_endpoint_sets(self, pc):
        """Nodes appearing as a config-arc source / sink. An endpoint counts if
        IT globalises validly even when the other end is a skipped global-spine
        name, so clock/hard-IP pads are not misreported as dangling."""
        sinks, sources = set(), set()
        for (r, c, sink, source) in pc.arcs:
            ks = self.gkey(r, c, sink)
            kd = self.gkey(r, c, source)
            if ks is not None:
                sinks.add(ks)
            if kd is not None:
                sources.add(kd)
        return sources, sinks

    def load_efb_fixed_conns(self, dbroot=None):
        """Parse CIB_CFG0/bits.db and return (local_wire, efb_port, direction)
        triples for every EFB fixed connection in that tile, BOTH directions.

        prjtrellis writes these lines sink-first --- `BitDatabase.cpp`:

            out << ".fixed_conn " << es.sink << " " << es.source << endl;

        so the COLUMN the `_EFB` port sits in is what states its direction:

            .fixed_conn E2_JF0       JWBDATO0_EFB   EFB is the source -> "out"
            .fixed_conn JWBDATI0_EFB E2_JA0         EFB is the sink   -> "in"

        This function used to read `parts[1]` as the fabric wire and `parts[2]`
        as the EFB port unconditionally, so it could only ever see the first
        form.  Every input-side line has its columns the other way round, which
        is why the recovered EFB interface came out as 17 ports all marked
        "out" and not one input (issue #100).  The old docstring claimed the
        sink ports were "already captured by routing arcs"; they are not ---
        matching JF_RE against the arc sink in CIB_CFG2 yields zero rows,
        because the input side is not routed as arcs at all.  It is here.

        The direction is therefore read off the file's own sink/source
        convention, never inferred from the port's name.  (The names do agree:
        every source-column port is O-suffixed and every sink-column port is
        I-suffixed, which is corroboration, not the rule being applied.)
        """
        db_root = dbroot or DEF_DBROOT
        bits_path = os.path.join(db_root, "MachXO2", "tiledata",
                                 "CIB_CFG0", "bits.db")
        m = _DEVICE_SIZE_RE.search(self.device or "")
        want_size = m.group(1) if m else None

        def _local(wire):
            """Strip the device-size prefix, or None if it is another device's."""
            pm = _EFB_PREFIXED_WIRE_RE.match(wire)
            if not pm:
                return wire
            return pm.group(2) if pm.group(1) == want_size else None

        conns = []
        try:
            with open(bits_path) as fh:
                for line in fh:
                    line = line.strip()
                    if not line.startswith(".fixed_conn "):
                        continue
                    parts = line.split()
                    if len(parts) != 3:
                        continue
                    sink, source = parts[1], parts[2]
                    if source.endswith("_EFB"):
                        efb_port, fabric_wire, direction = source, sink, "out"
                    elif sink.endswith("_EFB"):
                        efb_port, fabric_wire, direction = sink, source, "in"
                    else:
                        continue            # not an EFB connection at all
                    fabric_wire = _local(fabric_wire)
                    if fabric_wire is None:
                        continue            # belongs to a different device size
                    conns.append((fabric_wire, efb_port[:-4], direction))
        except OSError:
            pass
        return conns

    _PAD_IN_WIRE = re.compile(r"JPADDI([A-D])(?:_PIO)?$")

    def _pad_feeds_only_hard_ip(self, dsu, pc, wire, cfg0_loc, efb_used=False):
        """True for an input-configured pad whose fabric JQ joint is unrouted (its only load is hard IP),
        or, when a CFG arc drives an EFB input or reads an EFB output (EFB present), any input-configured pad (#228)."""
        m = self._PAD_IN_WIRE.search(wire)
        k = self.gkey(cfg0_loc[0], cfg0_loc[1], wire) if m else None
        if k is None:
            return False
        col, row, pio = k[0], k[1], m.group(1)
        if not pc.tile_type.get((row, col), "").startswith("PIC"):
            return False
        if not str(pc.enums.get((row, col), {}).get(f"PIO{pio}.BASE_TYPE", "")).startswith("INPUT"):
            return False
        if efb_used:
            return True
        jq = self.pad_fabric_node(row, col, pio, "in")
        return jq is None or jq not in dsu.p

    def apply_efb_fixed_conns(self, dsu, efb_conns, cfg_row=1, cfg_col=4):
        """Union EFB fixed connections into the DSU.

        For each (fabric_wire, efb_port, direction) triple from
        load_efb_fixed_conns:
          1. Resolve fabric_wire to a canonical key via gkey(cfg_row, cfg_col, wire).
          2. Use the string efb_port as a synthetic DSU node (it will never
             collide with a real (int,int,RoutingId) tuple key).
          3. Union them so that any fabric net already connected to fabric_wire
             inherits the EFB port label, and vice versa.

        The union itself is direction-agnostic --- it fuses two names for one
        physical node --- so inputs need no separate mechanism, only to stop
        being discarded at parse time.  The direction is carried through so the
        caller can record it.

        Returns {efb_port: direction} for the ports whose fabric-side wire
        globalised to a valid key.
        """
        resolved = {}
        for fabric_wire, efb_port, direction in efb_conns:
            k = self.gkey(cfg_row, cfg_col, fabric_wire)
            if k is not None:
                dsu.union(k, efb_port)
                resolved[efb_port] = direction
        return resolved

    def apply_gsr_input(self, dsu, pc, dbroot=None):
        """Union the GSR primitive input with the CIB pin that feeds it.

        CFG0/bits.db carries `.fixed_conn <hop>_JGSR_GSR <hop>_<pin>`; the pin is
        reached by a normal arc in the CIB_CFG tile.  Returns {"key", "mode"}
        or None when GSR.GSRMODE is absent/NONE (hard IP unused).
        """
        db_root = dbroot or DEF_DBROOT
        for (r, c), t in pc.tile_type.items():
            mode = pc.enums.get((r, c), {}).get("GSR.GSRMODE")
            if t != "CFG0" or mode not in ("ACTIVE_HIGH", "ACTIVE_LOW"):
                continue
            path = os.path.join(db_root, "MachXO2", "tiledata", t, "bits.db")
            with open(path) as fh:
                lines = [ln.split() for ln in fh]
            conns = [p for p in lines if len(p) == 3 and p[0] == ".fixed_conn"]
            for parts in conns:
                if parts[1].endswith("JGSR_GSR"):
                    k = self.gkey(r, c, parts[2])
                    if k is None:
                        return None
                    dsu.union(k, "GSR_IN")
                    rec = {"key": k, "mode": mode}
                    # SYNC mode: CLK pin = fixed conn JCLK_GSR <- CIB JCLK0 (pin only, no DSU union)
                    if pc.enums.get((r, c), {}).get("GSR.SYNCMODE") == "SYNC":
                        for p in conns:
                            if p[1].endswith("JCLK_GSR"):
                                rec["clk_key"] = self.gkey(r, c, p[2])
                                rec["clk_pin"] = (r, c, p[1])
                    return rec
        return None

    def load_plc_fixed_conns(self, dbroot=None):
        """Parse PLC/bits.db and return the list of (fabric_wire, slice_out)
        `.fixed_conn` pairs that carry a slice output (F0..F7) onto an adjacent
        tile's fast-connect wire (HF0W/HF1W/HF2W and E1_HF4E..E1_HF7E, etc.).

        These direct connections are ALWAYS present (no config bit) and are how a
        slice LUT/FF output reaches a neighbouring tile without a routed pip.
        The .config never lists them, so a signal that leaves a slice on one of
        these fast wires lands on a fabric net with NO recovered driver (fanin=0)
        — orphaning the whole cone that reads it (e.g. the SPI-readback / miso
        path in the MachXO2 round-trip, issue #65).  Unioning them in
        apply_plc_fixed_conns() gives those nets their real slice-output driver.

        Only slice-output sources (F0..F7) are returned; the fixed_conn's other
        endpoint is the fast-connect fabric wire.
        """
        db_root = dbroot or DEF_DBROOT
        bits_path = os.path.join(db_root, "MachXO2", "tiledata", "PLC", "bits.db")
        _F_RE = re.compile(r"^F[0-7]$")
        conns = []
        try:
            with open(bits_path) as fh:
                for line in fh:
                    line = line.strip()
                    if not line.startswith(".fixed_conn "):
                        continue
                    parts = line.split()
                    if len(parts) != 3:
                        continue
                    fabric_wire, endpoint = parts[1], parts[2]
                    if _F_RE.match(endpoint):
                        conns.append((fabric_wire, endpoint))
        except OSError:
            pass
        return conns

    # The CCU2 carry chain is fixed wiring too, and equally absent from
    # `.config`: FCOA_SLICE -> FCIB_SLICE within a tile, FCO -> HFIE -> FCI
    # between tiles.  Without these unions each slice's carry-in defaults to 0
    # and every multi-slice counter recovers with a broken chain (#46).
    _CARRY_RE = re.compile(r"^(?:[EWNS]\d+_)?(?:FCI|FCO|HFIE)")

    # Wide-mux (PFUMX / L6MUX21) wiring.  A slice's OFX0/OFX1 bel pins are
    # F5x_SLICE / FXx_SLICE, but the switchbox knows them as OFX0..OFX7, and the
    # L6MUX21 data inputs FXA/FXB are hardwired to neighbouring slices' OFX0.
    # None of it appears in `.config`, so without these unions a routed wire
    # taken from "OFX1" never reaches the mux bel that drives it -- the mux
    # looks unused and its output net has no driver.
    _OFX_RE = re.compile(
        r"^(?:[EWNS]\d+_)?"
        r"(?:OFX\d+|F5[A-D]?(?:_SLICE)?|FX[AB]?[A-D](?:_SLICE)?"
        r"|HL7W\d+|HF5E\d+)$")

    # A direction hop prefix (E1_, W1_, N1_, S1_) means the endpoint lives in a
    # NEIGHBOURING tile.
    _HOP_PREFIXED = re.compile(r"^[EWNS]\d+_")

    def _load_plc_conns(self, pattern, dbroot=None):
        """Same-tile `.fixed_conn` pairs of PLC/bits.db whose endpoints match.

        Cross-tile pairs are deliberately EXCLUDED.  A carry chain or a LUT7 mux
        tree only spans tiles where the design actually built one, but a
        fixed_conn is a property of the silicon and is present at every tile.
        Unioning the cross-tile links everywhere welds independent chains that
        merely happen to be adjacent into a single net: on a real full-chip
        design that fused the carry nets of 77 CCU2 tiles into one, which yosys
        then reported as 20 combinational loops and 7 conflicting drivers.
        Within a tile there is no such ambiguity -- SLICEA's FCO feeds SLICEB's
        FCI and nothing else -- so the same-tile links are always safe.

        (The older F0..F7 fast-connect loader above intentionally keeps its
        hop-prefixed wires: there the neighbour's fast-connect wire IS the far
        endpoint of one physical route, not a chain-membership question.)
        """
        db_root = dbroot or DEF_DBROOT
        bits_path = os.path.join(db_root, "MachXO2", "tiledata", "PLC", "bits.db")
        conns = []
        try:
            with open(bits_path) as fh:
                for line in fh:
                    line = line.strip()
                    if not line.startswith(".fixed_conn "):
                        continue
                    parts = line.split()
                    if len(parts) != 3:
                        continue
                    sink, source = parts[1], parts[2]
                    if (self._HOP_PREFIXED.match(sink)
                            or self._HOP_PREFIXED.match(source)):
                        continue
                    if pattern.match(sink) and pattern.match(source):
                        conns.append((sink, source))
        except OSError:
            pass
        return conns

    def load_plc_carry_conns(self, dbroot=None):
        """`.fixed_conn` pairs of PLC/bits.db that form the CCU2 carry chain."""
        return self._load_plc_conns(self._CARRY_RE, dbroot)

    _RAMW_RE = re.compile(r"^W(?:AD|D)O?\d[A-D]?(?:_SLICE)?$")

    def load_plc_ramw_conns(self, dbroot=None):
        """`.fixed_conn` pairs wiring RAMW write data/address to the DPRAM slices."""
        return self._load_plc_conns(self._RAMW_RE, dbroot)

    def load_plc_ofx_conns(self, dbroot=None):
        """`.fixed_conn` pairs of PLC/bits.db that wire the wide-mux tree."""
        return self._load_plc_conns(self._OFX_RE, dbroot)

    _OSC = re.compile(r"^G_J?OSC")
    _GLOBAL_NAME = re.compile(r"^(G|L|R|U|D|BRANCH)_")
    _DCC_IN = re.compile(r"^G_CLKI(\d)_DCC$")

    def _density_name(self, n):
        """DB fixed conns can carry a `<density>_` prefix (`1200_S5_JB5`): keep it for this
        device, None for another density."""
        m = re.match(r"^(\d+)_(.*)$", n)
        if not m:
            return n
        return m.group(2) if self.device.endswith("-" + m.group(1)) else None

    _ECLKSYNC_PASS = re.compile(r"^(?:[NSEW]\d_)?J?ECLK[IO](\d)_ECLKSYNC$")

    def apply_clock_fixed_conns(self, dsu, pc=None):
        """Union the device-DB `.fixed_conn`s of the clock tree (#109):
        - every conn naming a G_/L_/R_/U_/D_/BRANCH_ global, except the oscillator
          (its fixed fan-out to the PLL ref pins fused unrelated nets, pllrefcs);
        - other non-PLC conns (PLL out -> fabric, pad INCK -> INECK) only when both
          ends are already DSU nodes, so no new nodes are created for them;
        - DCC buffer CLKIn -> CLKOn (not in the DB; Diamond routes it).
        Returns the number of unions applied."""
        nat = getattr(self.chip, "_native", None)
        if nat is None:
            return 0
        from native_trellis import tiledb
        applied = 0
        local, dcc = [], []
        self.clock_pairs = set()    # directed (source key, sink key) of modelled clock links, for the oracle scorer
        ecs, gear = set(), []
        self.eclk_default_keys = []
        if pc is not None:
            from lifters import machxo2_clkprim, machxo2_ioddr
            ecs = machxo2_clkprim.eclksync_sites(pc, nat.db_root, nat.family)
            self.eclk_pad_cells = self._pad_eclk_clock_cells(dsu, pc, nat, ecs)
            ecs |= self.eclk_pad_cells
            gear = [(r, c, L, tt, machxo2_clkprim.mux_default(nat.db_root, nat.family, tt, f"ECLK{L}"))
                    for (r, c), tt in pc.tile_type.items() if tt.startswith("PIC_")
                    for L in "AC" if machxo2_ioddr._gear_prim(pc.enums.get((r, c), {}), L, tt)]
        sinks = {(r, c, sk) for (r, c, sk, _s) in pc.arcs} if pc is not None else set()
        dcca = {int(m.group(1)) for en in (pc.enums.values() if pc is not None else ())
                for k, v in en.items() if v == "DCCA" and (m := re.fullmatch(r"DCC(\d)\.MODE", k))}
        for r, c, L, _tt, dflt in gear:   # ECLK mux left at its bit-less default: a fixed link, no arc
            if dflt and (r, c, f"ECLK{L}") not in sinks:
                ks, kd = self.gkey(r, c, f"ECLK{L}"), self.gkey(r, c, dflt)
                if ks is not None and kd is not None:
                    dsu.union(ks, kd)
                    self.clock_pairs.add((kd, ks))
                    self.eclk_default_keys.append(ks)
                    applied += 1
        for tname, (row, col) in nat.geom.tile_rc.items():
            ttype = nat.geom.tile_type[tname]
            _muxes, fixed = tiledb.load_tiletype(nat.db_root, nat.family, ttype)
            for sink, src in fixed:
                if self._OSC.match(sink) or self._OSC.match(src):
                    continue
                if sink in _muxes and (row, col, sink) in sinks:
                    continue    # fixed conn = the mux's default input; a decoded arc overrides it
                mp = self._PLLCS_PASS.match(sink)
                if mp and src.endswith("CLK0_PLLREFCS") and (row, col, mp.group(1) + "REFCLK1") in sinks:
                    continue    # PLLREFCS cell in use (CLK1 routed): its output is a net of its own
                if self._HSB.match(sink) or self._HSB.match(src):
                    continue    # group wires are keyed in _global_family_key
                if self._KEEP.match(sink) or self._KEEP.match(src):
                    continue    # edge dummy terminations: they tie unrelated spines together
                raw = (sink, src)
                sink, src = self._density_name(sink), self._density_name(src)
                if sink is None or src is None:
                    continue
                if (sink.endswith("_EFB") and self._EFB_PAD_WIRE.search(src)) or \
                        (src.endswith("_EFB") and self._EFB_PAD_WIRE.search(sink)):
                    continue    # pad <-> EFB port hub: would fuse every pad on one EFB port (apply_efb_fixed_conns owns it)
                mo, mi = self._ECLKSYNC_PASS.match(sink), self._ECLKSYNC_PASS.match(src)
                if mo and mi and (row, col, int(mo.group(1))) in ecs:
                    continue    # the cell is the pass-through: ECLKI and ECLKO are distinct nets
                isg = self._GLOBAL_NAME.match(sink) or self._GLOBAL_NAME.match(src)
                if (sink, src) != raw and (self._PAD_WIRE.search(sink) or self._PAD_WIRE.search(src)):
                    continue    # EFB <- pad wiring: would make every pad-used design carry a stray pad node
                if not isg and ttype == "PLC":
                    continue
                ks, kd = self.gkey(row, col, sink), self.gkey(row, col, src)
                if ks is None or kd is None:
                    continue
                if not isg:
                    local.append((ks, kd))
                    continue
                dsu.union(ks, kd)
                self.clock_pairs.add((kd, ks))
                applied += 1
                for nm, k in ((src, kd), (sink, ks)):
                    m = self._DCC_IN.match(nm)
                    if m and int(m.group(1)) not in dcca:   # MODE=DCCA: the cell is the pass-through, CLKI/CLKO distinct nets
                        dcc.append((k, self.gkey(row, col, f"G_CLKO{m.group(1)}_DCC")))
        applied += self._osc_route_through(dsu, nat, pc, sinks)
        for ki, ko in dcc:
            if ko is not None:
                dsu.union(ki, ko)
                self.clock_pairs.add((ki, ko))
                applied += 1
        # Chains (ECLKI0 -> ECLKI0_ECLKSYNC -> JECLKO0_ECLKSYNC -> JQ4) pass through
        # wires no arc touches: close the conns over a scratch graph, then union
        # only the members that already are DSU nodes (no new nodes).
        adj = defaultdict(set)
        for ks, kd in local:
            adj[ks].add(kd)
            adj[kd].add(ks)
        seen = set()
        self.fixed_comp = {}        # key -> component id, for oracle pip scoring
        for start in adj:
            if start in seen:
                continue
            comp, stack = [], [start]
            seen.add(start)
            while stack:
                k = stack.pop()
                comp.append(k)
                for nb in adj[k]:
                    if nb not in seen:
                        seen.add(nb)
                        stack.append(nb)
            live = [k for k in comp if k in dsu.p]
            if len(live) > 1:       # the chain joined >= 2 modelled nodes
                self.fixed_comp.update((k, start) for k in comp)
            for k in live[1:]:
                dsu.union(live[0], k)
                applied += 1
        return applied + self.apply_clock_bridges(dsu, nat)

    _CLK_SINK = re.compile(r"(?:^|_)(?:CLK[0-3]|J?CLK[0-3]|\w*DQSDLLCLK)$")

    def _pad_eclk_clock_cells(self, dsu, pc, nat, known):
        """Pad-fed ECLKSYNC (no MODE bit) whose JQ output net reaches a slice/DQSDLL clock pin (#216).
        A router pass-through without the cell never takes ECLKI -> JQ -> CLK from a pad (dp8kc: data sinks only)."""
        from lifters import machxo2_clkprim
        out = set()
        for (r, c, n) in machxo2_clkprim.pad_fed_sites(pc, nat.db_root, nat.family) - known:
            k = self.gkey(r, c, f"S1_JQ{4 + n}") if (r, c) in pc.tile_type else None
            if k is None or k not in dsu.p:
                continue
            root = dsu.find(k)
            names = [m[-1] for m in list(dsu.p) if dsu.find(m) == root]
            if any(self._CLK_SINK.search(str(x)) for x in names):
                out.add((r, c, n))
        return out

    def _osc_route_through(self, dsu, nat, pc, sinks):
        """OSCH -> GPLL REFCLK0 -> CLKI_PLL of a route-through PLL tile (no PLL cell, #206).
        Only the tile's bit-less REFCLK0 default (JREFCLK0 <- G_JOSC_OSC) reaches CLKI_PLL; a tile with a
        PLL cell keeps CLKI as its own input net, so the unconditional OSC fan-out stays unioned nowhere else."""
        if pc is None or not any(en.get("OSCH.MODE") == "OSCH" for en in pc.enums.values()):
            return 0
        from native_trellis import tiledb
        from lifters.machxo2_pll import route_through_tiles
        n = 0
        for rc in route_through_tiles(pc):
            ttype = pc.tile_type[rc]
            _m, fixed = tiledb.load_tiletype(nat.db_root, nat.family, ttype)
            osc = next((d for d, s_ in fixed if self._OSC.match(s_) and d.endswith("JREFCLK0")), None)
            if osc is None or any((*rc, k) in sinks for k in (osc[:-len("JREFCLK0")] + "REFCLK0",
                                                              osc[:-len("JREFCLK0")] + "REFCLK1")):
                continue
            pfx = osc[:-len("JREFCLK0")]
            keys = [self.gkey(*rc, "G_JOSC_OSC"), self.gkey(*rc, osc), self.gkey(*rc, pfx + "REFCLK0"),
                    self.gkey(*rc, pfx + "CLKI_PLL")]
            if keys[3] not in dsu.p or None in keys:
                continue
            for k in keys[1:]:
                dsu.union(keys[0], k)
                self.clock_pairs.add((keys[0], k))
            n += 3
        return n

    eclk_pad_cells = frozenset()
    clock_pairs = frozenset()   # replaced per apply_clock_fixed_conns call

    def apply_device_links(self, dsu):
        """db_overrides.DEVICE_LINKS whose two ends are both live DSU nodes.  Run again after the pad
        fixed conns: a pad that only feeds a PLL joins the DSU there (#109)."""
        import db_overrides
        if not isinstance(self.clock_pairs, set):
            self.clock_pairs = set()
        n = 0
        for a, b in db_overrides.DEVICE_LINKS.get(self.device, []):
            if tuple(a) in dsu.p and tuple(b) in dsu.p:
                dsu.union(tuple(a), tuple(b))
                self.clock_pairs.add((tuple(a), tuple(b)))
                n += 1
        return n

    _PLLREFCS_FC = re.compile(r"^(.*)CLK0_PLLREFCS$")

    def apply_clock_bridges(self, dsu, nat):
        """Clock-path links that are not DB arcs or DSU-node fixed conns (#109).
        - dedicated pad -> PLL ref feeds missing from the tile DB (db_overrides.DEVICE_LINKS);
        - PLLREFCS REFCLK0 -> CLKI_PLL (fixed-conn chain, middle wires not nodes) only while
          REFCLK1 is unused: an instantiated cell routes CLK1 and splits the nets in Diamond's netlist.
        Not bridged: ECLKSYNC ECLKI -> JQ; a ECLKSYNCA cell and the router's pass-through decode
        bit-identically (globals2/ecs_sync vs eclkbridgecs), so either choice fuses or splits one of them."""
        from native_trellis import tiledb
        self.pllcs_keys = []
        if not isinstance(self.clock_pairs, set):
            self.clock_pairs = set()
        if self.device == "LCMXO2-1200":
            # VSRX -> HSSX stub -> VSTX tap: fixed wiring, scored as pairs only (not unioned:
            # the stub has no consumer of its own and VSTX already folds into the VSRX node)
            from native_trellis.geometry import CENTER_MAP
            crow, ccol = CENTER_MAP[(self.chip.get_max_row(), self.chip.get_max_col())]
            for k in range(8):
                vs = (ccol, crow, f"G_VSRX0{k}00")
                for (r, c) in self._hssx_stubs(k):
                    hk = (c, r, f"G_HSSX0{k}00")
                    self.clock_pairs.add((vs, hk))
                    self.clock_pairs.add((hk, vs))
        n = self.apply_device_links(dsu)
        for tname, (row, col) in nat.geom.tile_rc.items():
            if nat.geom.tile_type[tname] not in ("GPLL_L0", "GPLL_R0"):
                continue
            _m, fixed = tiledb.load_tiletype(nat.db_root, nat.family, nat.geom.tile_type[tname])
            for nm in {x for pair in fixed for x in pair}:
                mp = self._PLLREFCS_FC.match(nm)
                if mp:
                    pfx = mp.group(1)
                    k0, k1 = self.gkey(row, col, f"{pfx}REFCLK0"), self.gkey(row, col, f"{pfx}REFCLK1")
                    kc = self.gkey(row, col, f"{pfx}CLKI_PLL")
                    if k0 in dsu.p and kc in dsu.p and k1 not in dsu.p:
                        dsu.union(k0, kc)
                        self.clock_pairs.add((k0, kc))
                        n += 1
                    elif k1 in dsu.p and kc is not None:   # cell in use: PLLCSOUT is the PLL's CLKI net
                        ko = self.gkey(row, col, f"{pfx}PLLCSOUT_PLLREFCS")
                        if ko is not None:
                            dsu.union(ko, kc)
                            self.clock_pairs.add((ko, kc))
                            self.pllcs_keys.append(ko)
                            n += 1
        return n

    _PCLK_FN = re.compile(r"^(?:\w+/)?PCLKT(\d)_(\d)$")   # pad C of col 11 is SCL/PCLKT0_0

    _PCLK_TIE_SRC = re.compile(r"^G_JPCLKT(\d)(\d)$")
    _PCLK_TIE_SINK = re.compile(r"G_VPRXCLKI\d+")   # CENTER5 names its mux VPRXCLKI61 (#215)

    def resolve_pclk_ties(self, pc):
        """VSRX/VPRX mux sources sharing identical option bits (e.g. G_VSRX0100: JPCLKT31 and
        JPCLKT40 both F25B0) decode to the last alphabetical one.  Pick the alias whose PCLKT pad
        exists on the device (iodb PCLKT<side>_<k> pad table: LCMXO2-1200 has no PCLKT4x/5x pads, #215),
        else the one whose pad is configured (PIO<x>.BASE_TYPE in the pad tile); unchanged when
        zero or several qualify."""
        from native_tile_decode import get_tile_type
        try:
            iodb = load_iodb(self.device)
        except OSError:
            return 0
        pad = {}
        for m in iodb.get("pio_metadata", []):
            f = self._PCLK_FN.match(m.get("function") or "")
            if f:
                pad[f"G_JPCLKT{f.group(1)}{f.group(2)}"] = (m["row"], m["col"], m["pio"])
        nat = self.chip._native
        swapped = 0
        for i, arc in enumerate(pc.arcs):
            r, c, sink, src = arc
            if not self._PCLK_TIE_SRC.match(src) or not (self._CENTER_FAMILIES["VSRX"].fullmatch(sink) or self._PCLK_TIE_SINK.fullmatch(sink)):
                continue
            opts = dict(get_tile_type(pc.arc_tile_type.get(arc, pc.tile_type[(r, c)]), nat.db_root, nat.family).muxes.get(sink, ()))
            bits = opts.get(src)
            if bits is None:
                continue
            tied = [o for o, b in opts.items() if b == bits]
            used = [o for o in tied if o in pad
                    and f"PIO{pad[o][2]}.BASE_TYPE" in pc.enums.get((pad[o][0], pad[o][1]), {})]
            real = [o for o in tied if o in pad]
            pick = real if len(real) == 1 else used
            if len(tied) > 1 and len(pick) == 1 and pick[0] != src:
                pc.arcs[i] = (r, c, sink, pick[0])
                pc.arc_tile_type[pc.arcs[i]] = pc.arc_tile_type.get(arc)
                swapped += 1
        return swapped


    def apply_pclk_pad_conns(self, dsu, pc):
        """Union each PCLKT pad's fabric input node with its G_JPCLKT<side><k> node.
        Pad -> JPADDI<k> -> JINCK<k> is the default (bit-less) mux state on off-grid
        IO-ring wires, so no .config arc reaches the pad; the center fixed conns
        already tie JPCLKT<side><k> to JINCK<k>.  Skipped where a JINCK mux takes a
        non-pad source.  The tile's JPADDI<k>/JINCK<k> nodes join the same class (#109).
        Returns unions applied (one per pad)."""
        try:
            iodb = load_iodb(self.device)
        except OSError:
            return 0
        blocked = set()
        for (r, c, sink, source) in pc.arcs:
            if sink.startswith("JINCK") and not source.startswith("JPADDI"):
                k = self.gkey(r, c, sink)
                if k is not None:
                    blocked.add(dsu.find(k))
        applied = 0
        for m in iodb.get("pio_metadata", []):
            f = self._PCLK_FN.match(m.get("function") or "")
            if not f:
                continue
            kc = self._global_family_key(0, 0, f"G_JPCLKT{f.group(1)}{f.group(2)}")
            kp = self.pad_fabric_node(m["row"], m["col"], m["pio"], "in")
            if kc is None or kp is None or dsu.find(kc) in blocked:
                continue
            dsu.union(kc, kp)
            applied += 1
            for kw in self._pclk_mux_keys(int(f.group(1)), int(f.group(2))):
                dsu.union(kc, kw)       # JPADDI<k> / JINCK<k>: bit-less hops of the same connection
        return applied

    def _pclk_mux_keys(self, side, k):
        """Keys of JPADDI<k> and JINCK<k> in the clock-mux tile of PCLK side 0 top / 1 right /
        2 bottom / 3 left (the one edge tile carrying both wires)."""
        mr, mc = self.chip.get_max_row(), self.chip.get_max_col()
        for r, c in {0: [(0, c) for c in range(mc + 1)], 1: [(r, mc) for r in range(mr + 1)],
                     2: [(mr, c) for c in range(mc + 1)], 3: [(r, 0) for r in range(mr + 1)]}[side]:
            if self.wname_id(c, r, f"JPADDI{k}") is not None and self.wname_id(c, r, f"JINCK{k}") is not None:
                return [self.gkey(r, c, f"JPADDI{k}"), self.gkey(r, c, f"JINCK{k}")]
        return []

    # Pad <-> IOLOGIC wiring inside an edge PIC tile (#105).  Names carry the DB's hop prefix.
    _PADFAM = re.compile(
        r"(?:^|_)(?:JPADD[IOT][A-D](?:_PIO)?|PADD[IOT][A-D]_(?:PIO|[A-Z]*IOLOGIC)|JDI[A-D]"
        r"|DI[A-D]_[A-Z]*IOLOGIC|IOLD[OT][A-D]_(?:PIO|[A-Z]*IOLOGIC)"
        r"|J(?:CLK|CE|LSR|ONEG|OPOS|TS|IN|IP)[A-D]_[A-Z]*IOLOGIC)$")
    _PADIN_LETTER = re.compile(
        r"(?:JPADD[IOT]|PADD[IOT]|JDI|DI|IOLD[OT]|J(?:CLK|CE|LSR|ONEG|OPOS|TS|IN|IP))([A-D])(?:_|$)")
    _PADIN_SINK = re.compile(r"^(?:[EWNS]1_)?(?:JQ\d|DI[A-D]_[A-Z]*IOLOGIC)$")
    _JPADDI_SRC = re.compile(r"JPADDI[A-D]_PIO$")

    def _pad_tile_pairs(self, ttype):
        """[(sink, src, PIO letter|None, gated)] pad wiring of one tile type: DB fixed conns on pad
        wires, the single-source JDI muxes (fixed, db_overrides), and the JPADDI>JDI default
        mux (gated: off when INDD drives JDI)."""
        from native_trellis import tiledb
        from db_overrides import fixed_from_muxes
        nat = self.chip._native
        muxes, fixed = tiledb.load_tiletype(nat.db_root, nat.family, ttype)
        out = []
        for sink, src in fixed:
            if sink.endswith("_EFB") or src.endswith("_EFB"):
                continue    # pad <-> EFB port: apply_efb_fixed_conns owns it (a shared port would hub unrelated pads)
            if self._PADFAM.search(sink) or self._PADFAM.search(src):
                m = self._PADIN_LETTER.search(sink) or self._PADIN_LETTER.search(src)
                out.append((sink, src, m.group(1) if m else None, False))
        for sink, src in fixed_from_muxes(muxes):
            if self._PADIN_SINK.match(sink):
                out.append((sink, src, self._PADIN_LETTER.search(src).group(1), False))
        for sink, srcs in muxes.items():
            if re.search(r"(?:^|_)JDI[A-D]$", sink):
                for src in srcs:
                    if self._JPADDI_SRC.search(src):
                        out.append((sink, src, self._PADIN_LETTER.search(sink).group(1), True))
        return out

    def apply_pad_fixed_conns(self, dsu, pc):
        """Union the pad <-> IOLOGIC fixed wiring of edge PIC tiles into the DSU (#105):
        JPADDIx>JDIx>{JQ#, DIx_IOLOGIC}, JA#>JPADDOx>PADDOx, JCLK#>JCLKx_IOLOGIC ...
        Pairs of a pad whose PIOx.BASE_TYPE is INPUT/OUTPUT/BIDIR are seeded outright (an
        IOLOGIC-fed pad touches no other DSU node); every other pair joins only when
        one end is already a DSU node, so no unused pad leaves a net.  Returns unions."""
        nat = getattr(self.chip, "_native", None)
        if nat is None:
            return 0
        indd = {(r, c, sink) for (r, c, sink, src) in pc.arcs if "INDD" in src}
        cache, pend, applied = {}, [], 0
        for tname, (row, col) in nat.geom.tile_rc.items():
            ttype = nat.geom.tile_type[tname]
            if ttype not in cache:
                cache[ttype] = self._pad_tile_pairs(ttype)
            if not cache[ttype]:
                continue
            en = pc.enums.get((row, col), {})
            inp = {x for x in "ABCD"
                   if en.get(f"PIO{x}.BASE_TYPE", "").startswith(("INPUT", "OUTPUT", "BIDIR"))}
            for sink, src, letter, gated in cache[ttype]:
                if gated and (row, col, sink) in indd:
                    continue
                ks, kd = self.gkey(row, col, sink), self.gkey(row, col, src)
                if ks is None or kd is None:
                    continue
                if letter in inp:
                    dsu.union(ks, kd)
                    applied += 1
                else:
                    pend.append((ks, kd))
        while pend:
            rest = []
            for ks, kd in pend:
                if ks in dsu.p or kd in dsu.p:
                    dsu.union(ks, kd)
                    applied += 1
                else:
                    rest.append((ks, kd))
            if len(rest) == len(pend):
                break
            pend = rest
        return applied

    def apply_plc_fixed_conns(self, dsu, plc_conns, plc_tiles):
        """Union the PLC slice-output fast connections into the DSU.

        For every PLC tile (row, col) and every (fabric_wire, slice_out) pair
        from load_plc_fixed_conns, resolve BOTH endpoints to canonical keys via
        gkey() at that tile and union them.  gkey() globalises the directional
        wire name (e.g. E1_HF6E0001 -> the HF6E0001 node in the east neighbour)
        and the slice-output wire (F6), so the union fuses the neighbour's
        fast-connect net onto the slice output's net.  Both endpoints must
        globalise to a valid location; edge tiles whose neighbour falls off-chip
        simply resolve to None and are skipped.

        Returns the number of unions actually applied.
        """
        applied = 0
        for (r, c) in plc_tiles:
            for fabric_wire, slice_out in plc_conns:
                kw = self.gkey(r, c, fabric_wire)
                kf = self.gkey(r, c, slice_out)
                if kw is not None and kf is not None:
                    dsu.union(kw, kf)
                    applied += 1
        return applied

    def pad_fabric_node(self, row, col, pio, direction):
        """Fabric joint node for a PIO pad: input -> JQ{idx}, output -> JA{idx},
        idx = A:0 B:1 C:2 D:3. `direction` in {'in','out'}.

        Right-edge PIOs (PIC_R0) store JA/JQ in the PIO tile itself.
        Bottom-edge PIOs (PIC_B0) store them in the CIB tile one row above.
        Top-edge PIOs (PIC_T0) store them in the CIB tile one row below.
        We detect the edge by comparing row to the chip boundary and try
        the CIB-adjacent row when the PIO is on the top or bottom edge.
        """
        idx = ord(pio) - ord("A")
        name = f"JQ{idx}" if direction == "in" else f"JA{idx}"
        max_row = self.chip.get_max_row()
        # For bottom-edge PIOs the JA/JQ arc lives in the CIB one row above;
        # for top-edge PIOs it lives one row below.
        if row == max_row:
            probe_row = row - 1
        elif row == 0:
            probe_row = row + 1
        else:
            probe_row = row
        return self.gkey(probe_row, col, name)


# ---- Verilog emission (board-agnostic) -------------------------------------
# Recovered-logic primitive wrappers.  These use NON-colliding names with local
# behavioural definitions so a vendor synthesiser (Diamond LSE) compiles the
# recovered logic instead of shadowing it with a library cell of the same name:
#   * "LUT4" already ships in LSE with a different interface (no INIT) -> collides;
#   * "MACHXO2_FF" is not a real Lattice cell at all -> undefined.
# RLUT4 infers a LUT from its INIT truth table; RFF infers a fabric register.
# The LUT INIT is indexed {D,C,B,A} == A + 2B + 4C + 8D, matching the raw
# `.config` A-LSB word convention (so int(init, 2) is used verbatim, NOT
# reversed).
_RECOVERED_PRIM_LIB = (
    "module RLUT4 #(parameter [15:0] INIT = 16'h0000)\n"
    "             (input A, B, C, D, output Z);\n"
    "  assign Z = INIT[{D, C, B, A}];\n"
    "endmodule\n\n"
    "module RFF #(parameter REGSET = \"RESET\", parameter SD = \"0\",\n"
    "             parameter GSR = \"DISABLED\",\n"
    "             parameter SRMODE = \"LSR_OVER_CE\",\n"
    "             parameter GSRMODE = \"NONE\",\n"
    "             parameter CLKINV = 0, parameter CEINV = 0, parameter LSRINV = 0)\n"
    "            (input CLK, CE, LSR, D, GSRP, output reg Q);\n"
    "  localparam RINIT = (REGSET == \"SET\") ? 1'b1 : 1'b0;\n"
    "  wire clk_i = CLK ^ (CLKINV != 0), ce_i = CE ^ (CEINV != 0), lsr_i = LSR ^ (LSRINV != 0);\n"
    "  wire gsr_i = (GSR == \"ENABLED\") &&\n"
    "               (GSRMODE == \"ACTIVE_HIGH\" ? GSRP : GSRMODE == \"ACTIVE_LOW\" ? !GSRP : 1'b0);\n"
    "  initial Q = RINIT;\n"
    "  generate if (SRMODE == \"ASYNC\") begin : g_async\n"
    "    wire arst = lsr_i | gsr_i;\n"
    "    always @(posedge clk_i or posedge arst)\n"
    "      if (arst) Q <= RINIT; else if (ce_i) Q <= D;\n"
    "  end else begin : g_sync\n"
    "    always @(posedge clk_i or posedge gsr_i)\n"
    "      if (gsr_i) Q <= RINIT; else if (lsr_i) Q <= RINIT; else if (ce_i) Q <= D;\n"
    "  end endgenerate\n"
    "endmodule\n\n"
)


def write_netlist_verilog(design, out_path, target, source,
                          module_name="recovered_netlist", ports=None):
    """Emit the recovered netlist as synthesisable Verilog.

    `ports`: optional list of {name, direction in {input,output,inout}, net}
    promoting used pads to top-level module ports wired to their fabric net.
    Without ports every net is internal, giving the design no I/O boundary --
    the vendor tool then prunes the whole thing.  Pass the used-pad ports (see
    used_pad_ports()) so pads are observable and the design survives synthesis.
    """
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    n_lut, n_ff = len(design.luts), len(design.ffs)
    ports = [p for p in (ports or []) if p.get("net")]
    net_set = set(design.all_nets)
    with open(out_path, "w") as fh:
        fh.write("// Recovered STRUCTURAL netlist (pass 2: LUT4 + FF) for the\n")
        fh.write(f"// {target}.\n")
        fh.write(f"// Source: {source}\n")
        fh.write("// Nets recovered by union-find over %d routing arcs;\n"
                 % design.n_arcs)
        fh.write("// slice bel pins remapped across fixed '_SLICE' pips.\n")
        fh.write("// NOTE: functionally-equivalent primitives, not vendor "
                 "RTL.\n\n")

        fh.write(_RECOVERED_PRIM_LIB)

        if ports:
            fh.write("module %s(\n" % module_name)
            fh.write(",\n".join("  %s %s" % (p.get("direction", "input"),
                                             p["name"]) for p in ports))
            fh.write("\n);\n\n")
        else:
            fh.write("module %s;\n\n" % module_name)

        fh.write("  // %d recovered nets\n" % len(design.all_nets))
        for n in design.all_nets:
            fh.write("  wire %s;\n" % n)

        if ports:
            fh.write("\n  // top-level pad ports wired to recovered fabric nets\n")
            for p in ports:
                net = p["net"]
                if net not in net_set:
                    fh.write("  wire %s;\n" % net)
                    net_set.add(net)
                if p.get("direction") == "output":
                    fh.write("  assign %s = %s;\n" % (p["name"], net))
                else:                       # input / inout drive the fabric net
                    fh.write("  assign %s = %s;\n" % (net, p["name"]))

        fh.write("\n  // %d used LUT4s\n" % n_lut)
        for lt in design.luts:
            a = lt["a"] or "1'b0"
            b = lt["b"] or "1'b0"
            cc = lt["c"] or "1'b0"
            dd = lt["d"] or "1'b0"
            z = lt["z"] or ("%s_z" % lt["name"])
            if not lt["z"]:
                fh.write("  wire %s;\n" % z)
            # A-LSB truth-table order (matches the raw .config INIT word).
            init_hex = format(int(lt["init"], 2), "04x")
            fh.write(
                "  RLUT4 #(.INIT(16'h%s)) %s (.A(%s), .B(%s), .C(%s), "
                ".D(%s), .Z(%s));\n" % (init_hex, lt["name"], a, b, cc, dd, z))

        fh.write("\n  // %d flip-flops\n" % n_ff)
        for ff in design.ffs:
            fh.write(
                "  RFF #(.REGSET(\"%s\"), .SD(\"%s\"), .GSR(\"%s\"), "
                ".SRMODE(\"%s\"), .GSRMODE(\"%s\"), .CLKINV(%d), .CEINV(%d), "
                ".LSRINV(%d)) %s "
                "(.CLK(%s), .CE(%s), .LSR(%s), .D(%s), .GSRP(%s), .Q(%s));\n"
                % (ff["regset"], ff["sd"], ff["gsr"], ff.get("srmode", "LSR_OVER_CE"),
                   ff.get("gsr_mode", "NONE"), ff.get("clk_inv", 0), ff.get("ce_inv", 0),
                   ff.get("lsr_inv", 0), ff["name"],
                   ff["clk"], ff["ce"], ff["lsr"], ff["d"], ff.get("gsr_net") or "1'b0", ff["q"]))

        fh.write("\nendmodule\n")


def write_netlist_json(design, out_path, module_name="recovered_netlist",
                       creator="machxo2_lift", ports=None):
    """Emit the recovered design as a Yosys JSON netlist (RTLIL schema) -- the
    de-facto standard, queryable, round-trippable form. Load it back with
    `yosys -p 'read_json ...; stat'` to treat the recovery as a first-class
    design (formal equivalence, hierarchy, re-synthesis). Net ids are integers
    >=2; "0"/"1" are constant bits; unconnected LUT inputs are tied to 0 to
    match the Verilog emitter, and a LUT with no fabric output gets a private
    net so the cell is never dropped.

    `ports`: optional list of {name, direction in {input,output,inout}, net,
    attributes} promoting used pads to top-level module ports, wired to their
    fabric net. This keeps the file valid Yosys JSON while making it a complete
    boundary design."""
    netid = {}
    nxt = [2]

    def new_id():
        i = nxt[0]
        nxt[0] += 1
        return i

    for n in design.all_nets:
        netid[n] = new_id()

    def bit(sig, unconnected="x"):
        if sig is None:
            return unconnected
        if sig == "1'b0":
            return "0"
        if sig == "1'b1":
            return "1"
        if sig not in netid:               # private/implicit net
            netid[sig] = new_id()
        return netid[sig]

    cells = {}
    for lt in design.luts:
        z = lt["z"] if lt["z"] is not None else f"{lt['name']}_z"
        # A-LSB truth-table order (matches the raw .config INIT word); MSB-first
        # bit string as Yosys expects.  NOT reversed -- reversing inverts the
        # truth table vs the {D,C,B,A}-indexed convention.
        init = format(int(lt["init"], 2), "016b")
        cells[lt["name"]] = {
            "hide_name": 0,
            "type": "LUT4",
            "parameters": {"INIT": init},
            "port_directions": {"A": "input", "B": "input", "C": "input",
                                "D": "input", "Z": "output"},
            "connections": {
                "A": [bit(lt["a"], "0")], "B": [bit(lt["b"], "0")],
                "C": [bit(lt["c"], "0")], "D": [bit(lt["d"], "0")],
                "Z": [bit(z)],
            },
        }
    for ff in design.ffs:
        cells[ff["name"]] = {
            "hide_name": 0,
            "type": "MACHXO2_FF",
            "parameters": {"REGSET": ff["regset"], "SD": ff["sd"],
                           "GSR": ff["gsr"], "SRMODE": ff.get("srmode", "LSR_OVER_CE"),
                           "GSRMODE": ff.get("gsr_mode", "NONE"),
                           "CLKINV": int(bool(ff.get("clk_inv"))),
                           "CEINV": int(bool(ff.get("ce_inv"))),
                           "LSRINV": int(bool(ff.get("lsr_inv")))},
            "port_directions": {"CLK": "input", "CE": "input", "LSR": "input",
                                "D": "input", "GSRP": "input", "Q": "output"},
            "connections": {
                "CLK": [bit(ff["clk"])], "CE": [bit(ff["ce"])],
                "LSR": [bit(ff["lsr"])], "D": [bit(ff["d"])],
                "GSRP": [bit(ff.get("gsr_net") or "1'b0")],
                "Q": [bit(ff["q"])],
            },
        }

    netnames = {}
    for n in design.all_nets:
        netnames[n] = {"hide_name": 0, "bits": [netid[n]], "attributes": {}}

    mod_ports = {}
    for p in (ports or []):
        b = bit(p.get("net"))
        mod_ports[p["name"]] = {
            "direction": p.get("direction", "input"),
            "bits": [b],
        }
        # also surface the port as a named net so queries can see it
        nm = p["name"]
        if nm not in netnames:
            netnames[nm] = {"hide_name": 0, "bits": [b],
                            "attributes": p.get("attributes", {})}

    doc = {
        "creator": creator,
        "modules": {
            module_name: {
                "attributes": {"top": "00000000000000000000000000000001"},
                "ports": mod_ports,
                "cells": cells,
                "netnames": netnames,
            }
        },
    }
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w") as fh:
        json.dump(doc, fh, indent=2)
        fh.write("\n")
    return doc


def pad_net(design, lift, row, col, pio, direction):
    """Net name carrying a pad's fabric signal, or None if the pad node was not
    unioned into a named net (e.g. it only routes to unmodelled hard IP)."""
    key = lift.pad_fabric_node(row, col, pio, direction)
    if key is None or key not in design.dsu.p:
        return None
    return design.net_name.get(design.dsu.find(key))


# Pad-hardwired EFB inputs -> the 0x72 block of the peripheral that owns them.  The pad node exists with
# the peripheral off, so a design using that pin for something else would show it as an EFB connection (#100).
EFB_PAD_INPUT_BLOCK = {"JI2C1SCLI": 0x40, "JI2C1SDAI": 0x40,
                       "JSPISCKI": 0x54, "JSPIMISOI": 0x54, "JSPIMOSII": 0x54,
                       "JUFMSN": None}      # UFM emits no 0x72 block: its pad pin is never reported as a port


def efb_port_owned(port, efb_blocks):
    """False for a pad-hardwired EFB input whose peripheral has no 0x72 config block (disabled).
    The pad net is still named (the pip is physical); only the reported port table is gated."""
    if port not in EFB_PAD_INPUT_BLOCK:
        return True
    need = EFB_PAD_INPUT_BLOCK[port]
    return need is not None and need in efb_blocks


def pad_tristate(design, lift, pc, row, col, pio):
    """(ts_net, tsmux, drv_const) for a PIO pad, read from bits (#208).

    ts_net  = net (or constant literal) on the pad's JPADDT<x> node, None when TS is not routed.
    tsmux   = IOLOGIC<x>.TSMUX enum, "INV" or "TS" (bits.db default).  The PIO T pin is tristate-high:
              TSMUX INV -> pad drives when ts_net = 1; TSMUX TS -> pad drives when ts_net = 0.
    drv_const = literal when the pad's JA<x> data input is a constant LUT output, else None.
    """
    tsmux = pc.enums.get((row, col), {}).get(f"IOLOGIC{pio}.TSMUX", "TS")
    cmap = getattr(design, "const_by_root", {})

    def _at(key):
        if key is None or key not in design.dsu.p:
            return None, None
        root = design.dsu.find(key)
        return cmap.get(root), design.net_name.get(root)

    c, n = _at(lift.gkey(row, col, f"JPADDT{pio}"))
    drv_const, _n = _at(lift.pad_fabric_node(row, col, pio, "out"))
    return c or n, tsmux, drv_const


def pad_nets_without_arcs(design, lift, pads):
    """{(row, col, pio, dir): net} for configured pads that no .config arc names but whose JQ/JA
    joint node is a named DSU net: global-clock pads reach the fabric through the bit-less
    JPADDI > JINCK default mux, so the arc scan in load.py never sees them (#109).
    `pads` = [(row, col, pio, iomap_dir)]; iomap_dir in/out/bidir."""
    out = {}
    for row, col, pio, d in pads:
        for direction in (("in", "out") if d == "bidir" else (d,)):
            if direction not in ("in", "out"):
                continue
            net = pad_net(design, lift, row, col, pio, direction)
            if net:
                out[(row, col, pio, direction)] = net
    return out


def used_pad_ports(design, lift, device, dbroot=DEF_DBROOT):
    """Top-level module ports for every PIO pad that carries a named fabric net.

    Returns a list of {name, direction, net} suitable for write_netlist_verilog
    / write_netlist_json.  Package-independent: enumerates PIO sites from the
    device iodb and keeps those whose input (JQ) or output (JA) joint node
    unioned into a named net.  A pad is emitted as an output when its net is
    driven inside the fabric (a LUT Z or FF Q) and as an input otherwise, so an
    input port never fights an internal driver.  Nets are de-duplicated so a net
    surfacing at several sites yields one port."""
    try:
        iodb = load_iodb(device, dbroot=dbroot)
    except Exception:
        return []
    driven = {lt["z"] for lt in design.luts if lt["z"]}
    driven |= {ff["q"] for ff in design.ffs if ff["q"]}
    ports, seen = [], set()
    for m in iodb.get("pio_metadata", []):
        r, c, pio = m.get("row"), m.get("col"), m.get("pio")
        if r is None or c is None or pio is None:
            continue
        onet = pad_net(design, lift, r, c, pio, "out")
        inet = pad_net(design, lift, r, c, pio, "in")
        base = f"pad_r{r}c{c}{pio}"
        if onet and onet in driven and onet not in seen:
            seen.add(onet)
            ports.append({"name": base + "_o", "direction": "output",
                          "net": onet})
        elif inet and inet not in driven and inet not in seen:
            seen.add(inet)
            ports.append({"name": base + "_i", "direction": "input",
                          "net": inet})
    return ports


def scan_unknown_bits(config_path, tile_rc=None):
    """Tally `unknown:` lines per tile type straight from a .config. Returns
    {"total": N, "by_tiletype": {type: count}, "lines": [...] }. These are bits
    set in the bitstream that Trellis cannot name -- the explicit edges of what
    the recovery actually knows."""
    by_type = defaultdict(int)
    total = 0
    samples = []
    cur_type = None
    with open(config_path) as fh:
        for line in fh:
            m = TILE_RE.match(line.strip())
            if m:
                cur_type = m.group(2)
                continue
            if line.startswith("unknown:"):
                total += 1
                by_type[cur_type or "?"] += 1
                if len(samples) < 40:
                    samples.append({"tile_type": cur_type,
                                    "line": line.strip()})
    return {"total": total, "by_tiletype": dict(by_type), "lines": samples}


def write_facts_json(out_path, provenance, resources, hardip, pads, unknowns):
    """Sidecar 'known facts' file for everything that is NOT a netlist object:
    provenance, resource totals, hard IP (PLL ratios / EBR / sysCONFIG), the
    full pad table, and the unknown-bit accounting that marks where the recovery
    is still guessing. JSON so it stays diffable and queryable."""
    doc = {
        "provenance": provenance,
        "resources": resources,
        "hard_ip": hardip,
        "pads": pads,
        "unknown_bits": unknowns,
    }
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w") as fh:
        json.dump(doc, fh, indent=2)
        fh.write("\n")
    return doc


def lift_netlist(config_path, out_path, device, target, source,
                 module_name="recovered_netlist", build_dir=DEF_BUILD_DIR,
                 dbroot=DEF_DBROOT):
    """Convenience: parse a config and write the structural netlist Verilog.
    Returns (lift, parsed_config, design) for further analysis."""
    lift = MachXO2Lift(device, build_dir, dbroot)
    pc = lift.parse_config(config_path)
    design = lift.recover_netlist(pc)
    # Promote used pads to top-level ports so the emitted module has an I/O
    # boundary (a port-less module gets pruned by the vendor tool).
    ports = used_pad_ports(design, lift, device, dbroot=dbroot)
    write_netlist_verilog(design, out_path, target, source, module_name,
                          ports=ports)
    return lift, pc, design


# ---- package pinout (device/package-generic, from Trellis iodb.json) --------
def load_iodb(device, family="MachXO2", dbroot=DEF_DBROOT):
    """Load the Trellis IO database for a device. `packages` maps physical
    pin/ball -> site {row,col,pio}; `pio_metadata` maps a site -> {bank,
    function, ...}. Nothing board-specific lives here."""
    with open(os.path.join(dbroot, family, device, "iodb.json")) as fh:
        return json.load(fh)


def pinout(iodb, package):
    """Full physical pinout for one package: list of dicts
    {pin, row, col, pio, bank, function} for every mapped pad."""
    meta_by_site = {(m["row"], m["col"], m["pio"]): m
                    for m in iodb.get("pio_metadata", [])}
    rows = []
    for pin, site in iodb["packages"][package].items():
        r, c, pio = site["row"], site["col"], site["pio"]
        meta = meta_by_site.get((r, c, pio), {})
        rows.append({
            "pin": pin, "row": r, "col": c, "pio": pio,
            "bank": meta.get("bank"),
            "function": meta.get("function", ""),
        })
    return rows


def classify_pin(function, in_conn, out_conn):
    """Bucket a pad by what it is ACTUALLY connected to. fabric = wired to a
    config arc (hard fact); the rest are inferred from the dedicated function
    name (the hard-IP target the pad routes to via a dedicated path)."""
    if in_conn or out_conn:
        return "fabric"
    f = (function or "").upper()
    if "GPLL" in f:
        return "pll"            # PLL reference / feedback
    if f in ("CSSPIN", "SN"):
        return "spi_cfg"        # sysCONFIG slave-SPI
    if "PCLK" in f or "SDA" in f or "SCL" in f:
        return "clock"          # primary-clock pad / I2C, dedicated route
    return "unused"             # no fabric arc, no dedicated function


# ---- basic resource usage (device-generic) ---------------------------------
# Fabric capacity per device (LUT4s and registers). Each MachXO2 PFU slice
# carries 2 LUT4 + 2 registers, so #LUT4 == #registers for the array. `ebr` is
# the number of 9-kbit EBR blocks, `pll` the number of sysCLOCK PLLs.
DEVICE_CAPACITY = {
    "LCMXO2-256":  {"lut4": 256,  "ff": 256,  "ebr": 0,  "pll": 0},
    "LCMXO2-640":  {"lut4": 640,  "ff": 640,  "ebr": 2,  "pll": 1},
    "LCMXO2-1200": {"lut4": 1280, "ff": 1280, "ebr": 7,  "pll": 1},
    "LCMXO2-2000": {"lut4": 2112, "ff": 2112, "ebr": 8,  "pll": 1},
    "LCMXO2-4000": {"lut4": 4320, "ff": 4320, "ebr": 10, "pll": 2},
    "LCMXO2-7000": {"lut4": 6864, "ff": 6864, "ebr": 26, "pll": 2},
}


def resource_summary(design, device=None):
    """Basic 'what is used' counts from a recovered Design. Liveness/cone
    pruning is a separate, later pass -- these are raw used-resource totals."""
    luts, ffs = design.luts, design.ffs
    cap = DEVICE_CAPACITY.get(device) if device else None
    return {
        "device": device,
        "lut4_used": len(luts),
        "lut4_driving_fabric": sum(1 for lt in luts if lt["z_used"]),
        "ff_used": len(ffs),
        "nets": len(design.all_nets),
        "lut4_capacity": cap["lut4"] if cap else None,
        "ff_capacity": cap["ff"] if cap else None,
        "ebr_capacity": cap["ebr"] if cap else None,
        "pll_capacity": cap["pll"] if cap else None,
    }


# ---- liveness / cone-of-influence (device-generic) -------------------------
# Covers LUT4 (16-char init: a,b,c,d) and Cyclone V's LUT5 (32-char init:
# a,b,c,d,e) through one weight table — width is derived from the init
# string's own length, never assumed. _LUT_INPUT_NAMES order matches the
# a=1,b=2,c=4,d=8,e=16 bit-weight convention every lifter already uses.
_LUT_INPUT_NAMES = ("a", "b", "c", "d", "e")


def lut_dependence(init_str):
    """Which named inputs a LUT truth table FUNCTIONALLY depends on. A routed
    input the INIT ignores is vacuous (the cell would compute the same logic
    without it). init bits are MSB-first; value bit p = f(p), p = a+2b+4c+8d(+16e).

    Width is derived from len(init_str): 16 chars -> 4 inputs (a-d, every
    Lattice/Gowin/Anlogic family), 32 chars -> 5 inputs (a-e, Cyclone V
    ALM-half LUT5). Any other length is a caller bug, not a silent guess.
    """
    n = len(init_str)
    nbits = n.bit_length() - 1
    if n != (1 << nbits):
        raise ValueError(f"lut_dependence: init string length {n} is not a power of 2")
    v = int(init_str, 2)   # MSB-first string -> bit p = f(p); no reversal (#63)
    dep = set()
    for i in range(nbits):
        w = 1 << i
        name = _LUT_INPUT_NAMES[i]
        for p in range(n):
            if (p & w) == 0 and ((v >> p) & 1) != ((v >> (p ^ w)) & 1):
                dep.add(name)
                break
    return dep


def _is_const(net):
    return isinstance(net, str) and net.startswith("1'b")


def analyze_liveness(design, primary_in=None, primary_out=None):
    """Forward controllability + backward observability over the LUT/FF graph,
    cutting at registers. Answers 'does this logic actually do something'
    rather than merely 'is it routed'. primary_in/out are net-name sets for the
    package boundary (pad nets). Caveat: nets that only feed UNMODELLED hard IP
    (EBR/PLL) have no observability sink here, so logic feeding them alone may
    read as unobservable -- flagged, not asserted."""
    primary_in = set(primary_in or [])
    primary_out = set(primary_out or [])
    luts, ffs = design.luts, design.ffs

    dep = {}
    vacuous = 0
    net_fanout = defaultdict(int)
    for lt in luts:
        d = lut_dependence(lt["init"])
        dep[lt["name"]] = d
        for k in ("a", "b", "c", "d"):
            net = lt[k]
            if net is None:
                continue
            if k in d:
                net_fanout[net] += 1
            else:
                vacuous += 1
    for ff in ffs:
        if not _is_const(ff["d"]):
            net_fanout[ff["d"]] += 1

    # observability: backward from primary outputs AND every register input
    # (cutting at FFs makes each FF input a genuine observation endpoint -- a
    # value that gets stored is observed, even if its Q is later unused).
    observable = set(primary_out)
    for ff in ffs:
        for key in ("d", "clk", "ce", "lsr"):
            net = ff[key]
            if net and not _is_const(net):
                observable.add(net)
    changed = True
    while changed:
        changed = False
        for lt in luts:
            if lt["z"] in observable:
                for k in dep[lt["name"]]:
                    net = lt[k]
                    if net and net not in observable:
                        observable.add(net)
                        changed = True
        for ff in ffs:
            if ff["q"] in observable:
                for key in ("d", "clk", "ce", "lsr"):
                    net = ff[key]
                    if net and not _is_const(net) and net not in observable:
                        observable.add(net)
                        changed = True

    # controllability: forward from primary inputs + FF outputs (+ constants).
    controllable = set(primary_in)
    controllable.update(ff["q"] for ff in ffs)
    changed = True
    while changed:
        changed = False
        for lt in luts:
            z = lt["z"]
            if not z or z in controllable:
                continue
            ok = True
            for k in dep[lt["name"]]:
                net = lt[k]
                if net is None or _is_const(net):
                    continue
                if net not in controllable:
                    ok = False
                    break
            if ok:
                controllable.add(z)
                changed = True

    live_lut = sum(1 for lt in luts if lt["z"] in observable)
    live_ff = sum(1 for ff in ffs if ff["q"] in observable)
    return {
        "dependence": dep,
        "vacuous_lut_inputs": vacuous,
        "observable": observable,
        "controllable": controllable,
        "net_fanout": dict(net_fanout),
        "lut_live": live_lut,
        "lut_dead": len(luts) - live_lut,
        "ff_live": live_ff,
        "ff_dead": len(ffs) - live_ff,
    }


def net_liveness(live, net):
    """Per-net verdict from an analyze_liveness result: (fanout, is_live).
    is_live = reachable from a primary input AND observable at a primary
    output (i.e. on a real input->output path through functional logic)."""
    if net is None:
        return 0, False
    fan = live["net_fanout"].get(net, 0)
    is_live = net in live["observable"] and net in live["controllable"]
    return fan, is_live


# ---- internal hard-IP usage (device-generic) -------------------------------
_PLL_OUTPUTS = ("CLKOP", "CLKOS", "CLKOS2", "CLKOS3")


def hardip_summary(pc):
    """Enumerate configured internal hard IP from a ParsedConfig: sysCLOCK
    PLLs, sysCONFIG (slave-SPI / GSR), and EBR9K block-RAM instances. These
    have no fabric pad of their own; they are read straight from the tile
    enum/word config. MachXO2-generic (keys off tile-type names)."""
    plls, ebr, sysconfig = [], [], {}
    for (r, c), ttype in sorted(pc.tile_type.items()):
        en = pc.enums.get((r, c), {})
        if "GPLL" in ttype:
            wd = pc.words.get((r, c), {})
            plls.append({
                "loc": f"R{r}C{c}", "tile": ttype,
                "mode": en.get("MODE", "?"),
                "wishbone": en.get("PLL_USE_WB", "DISABLED") == "ENABLED",
                "outputs": [o for o in _PLL_OUTPUTS
                            if en.get(f"{o}_ENABLE") == "ENABLED"],
                # divider/phase words: output:input frequency RATIOS are known;
                # absolute Hz is NOT (the input crystal is off-chip, not in the
                # bitstream). Bits are MSB-first; value = int(bits, 2).
                "dividers": {k: int(v, 2) for k, v in wd.items()
                             if "DIV" in k or "CPHASE" in k},
            })
        elif ttype.startswith("CFG"):
            for k, v in en.items():
                if "SLAVE_SPI_PORT" in k:
                    sysconfig["slave_spi"] = v
                elif "GSR" in k:
                    sysconfig["gsr"] = v
        elif ttype == "EBR1" and any(k.startswith("EBR") for k in en):
            widths = [int(v) for k, v in en.items()
                      if "DATA_WIDTH" in k and v.isdigit()]
            mode = en.get("EBR.MODE")
            if not mode:                      # tool omits MODE at its default
                mode = "DP8KC?"
            ebr.append({
                "loc": f"R{r}C{c}", "mode": mode,
                "width": max(widths) if widths else None,
                "regmode": en.get("EBR.REGMODE_A", "NOREG"),
            })
    return {"plls": plls, "sysconfig": sysconfig, "ebr": ebr}
