#!/usr/bin/env python3.15t
"""Raw CRAM bits of one MachXO2 pad: the key of a BIT_IDENTICAL (pio-identity) claim (#233).

Key = tile type | PIO letter | set bits among every bit position of the PIO<letter>.* enums in that tile type
| bank VCCIO tile bits (only where the vendor-DB decode reads an LV_* DRIVE against the bank, as before).
Positions come from the tile-type bits.db (+ db_overrides); values straight from the .bit CRAM, never our decoder's enum strings.
"""
import os
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import native_bitstream as NB  # noqa: E402
import native_tile_decode as NT  # noqa: E402

DEVICE = "LCMXO2-1200"
_ENV, _LOCK = {}, threading.Lock()


def _env(dbroot):
    with _LOCK:
        if not _ENV:
            _ENV.update(geom=NB.geometry_for(DEVICE, dbroot), tg=NT.load_tilegrid(DEVICE, dbroot, NT.FAMILY))
        return _ENV


def _positions(tt, prefix):
    """Sorted tile-local (frame, bit) of every option bit of the enums whose name starts with prefix."""
    return sorted({(f, b) for n, (_d, opts) in tt.enums.items() if n.startswith(prefix) for bg in opts.values() for f, b, _i in bg})


class PadBits:
    """Lazy per-design view: parses the .bit CRAM on first key() call (only needed when a pad verdict would be a fault)."""

    def __init__(self, bit_path, dbroot, tile_rc):
        self.bit, self.dbroot = bit_path, dbroot
        self.rc_name = {rc: n for n, rc in tile_rc.items()}
        self.rcs = list(tile_rc.values())
        self._cram = None
        self._lock = threading.Lock()

    def cram(self):
        with self._lock:
            if self._cram is None:
                self._cram = NB.parse_file(self.bit, geom=_env(self.dbroot)["geom"]).cram
            return self._cram

    def _tile(self, rc):
        name = self.rc_name.get(rc)
        m = _env(self.dbroot)["tg"].get(name) if name else None
        return (name, m) if m else (None, None)

    def key(self, letter, r, c):
        """pio|<tile type>|<letter>|<set pad bits>|<bank VCCIO bits>, or None if the pad tile is not in the tilegrid."""
        name, m = self._tile((r, c))
        if m is None:
            return None
        cram, tt = self.cram(), NT.get_tile_type(m["type"], self.dbroot)
        fo, bo = m["start_frame"], m["start_bit"]
        pos = _positions(tt, f"PIO{letter}.")
        pad = ",".join(f"F{f}B{b}" for f, b in pos if cram[fo + f][bo + b])
        drive = dict(NT.decode_tile(tt, cram, fo, bo)["enums"]).get(f"PIO{letter}.DRIVE", "")
        vccio = ""
        if str(drive).startswith("LV_"):
            rs, cs = [x[0] for x in self.rcs], [x[1] for x in self.rcs]
            mine = {e for e, on in (("T", r == min(rs)), ("B", r == max(rs)), ("L", c == min(cs)), ("R", c == max(cs))) if on}
            parts = []
            for rc, bn in sorted(self.rc_name.items()):
                bm = _env(self.dbroot)["tg"].get(bn)
                if bm is None or rc == (r, c):
                    continue
                btt = NT.get_tile_type(bm["type"], self.dbroot)
                if "BANK.VCCIO" not in btt.enums:
                    continue
                on = {e for e, ok in (("T", rc[0] == min(rs)), ("B", rc[0] == max(rs)), ("L", rc[1] == min(cs)), ("R", rc[1] == max(cs))) if ok}
                if mine & on:
                    bits = ",".join(f"F{f}B{b}" for f, b in _positions(btt, "BANK.VCCIO")
                                    if cram[bm["start_frame"] + f][bm["start_bit"] + b])
                    parts.append(f"{bn}={bits}")
            vccio = ";".join(parts)
        return f"pio|{m['type']}|{letter}|{pad}|{vccio}"
