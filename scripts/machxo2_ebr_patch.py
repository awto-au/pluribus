#!/usr/bin/env python3.15t
"""Read / rewrite MachXO2 EBR initial contents in a .bit without resynthesis (#102).

    machxo2_ebr_patch.py list  in.bit
    machxo2_ebr_patch.py dump  in.bit (--site EBR_R6C10 | --tile R6C11 | --wid 3) [--width 9]
    machxo2_ebr_patch.py patch in.bit out.bit (--site|--tile|--wid ...) [--width 9]
                         (--words-file F | --set ADDR=VALUE ...)

Layout (derived from Diamond specimens, scripts/machxo2_ebr_oracle.py):
  * per preloaded EBR: `F6 000000 <wid<<11>` then `B2 10 00 80` + 128 x 9 bytes (1024 physical
    9-bit words, 8 per 9 bytes MSB-first); zero-init EBRs get no section and tile WID 1.
  * the EBR1 tile word EBR.WID is the write index (`wid`), so site -> data is read from the config.
  * physical word k bit i = init bit 9k+i (= vendor model v_MEM); logical word `a` of width w
    starts at bit a*w + a//div, div = 8/4/2 for x1/x2/x4 (parity bit skipped), none for x9/x18.
Log: tmp/logs/machxo2_ebr_patch.log.
"""
import argparse
import logging
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))
import native_bitstream as nb  # noqa: E402

LSC_EBR_ADDRESS = 0xF6
WORDS = 1024
DIV = {1: 8, 2: 4, 4: 2, 9: None, 18: None}
LOG = REPO / "tmp" / "logs" / "machxo2_ebr_patch.log"


def die(msg):
    sys.exit(f"machxo2_ebr_patch: {msg}")


# ---- logical <-> physical word layout ---------------------------------------------------------

def _pos(addr, width):
    if width not in DIV:
        die(f"unsupported width {width} (x1/x2/x4/x9/x18)")
    return addr * width + (addr // DIV[width] if DIV[width] else 0)


def depth(width):
    """Number of logical words at `width`."""
    n = 0
    while _pos(n, width) + width <= WORDS * 9:
        n += 1
    return n


def _bits(words):
    v = 0
    for k, w in enumerate(words):
        v |= (w & 0x1FF) << (9 * k)
    return v


def _unbits(v):
    return [(v >> (9 * k)) & 0x1FF for k in range(WORDS)]


def logical_words(words, width):
    v = _bits(words)
    m = (1 << width) - 1
    return [(v >> _pos(a, width)) & m for a in range(depth(width))]


def set_logical(words, width, addr, value):
    """New physical word list with logical word `addr` = value."""
    if not 0 <= addr < depth(width):
        die(f"address {addr} outside x{width} depth {depth(width)}")
    if not 0 <= value < (1 << width):
        die(f"value {value:#x} does not fit {width} bits")
    p, m = _pos(addr, width), (1 << width) - 1
    return _unbits((_bits(words) & ~(m << p)) | (value << p))


# ---- EBR sections of a parsed bitstream -------------------------------------------------------

def ebr_slots(pb):
    """{wid: [(record, frame, lane)] x 1024} following deserialise_chip (F6 sets block, rollover)."""
    slots, cur, addr = {}, 0, 0
    for kind, r in pb.records:
        if kind == "RAW" and r["raw"] and r["raw"][0] == LSC_EBR_ADDRESS:
            data = int.from_bytes(r["raw"][4:8], "big")
            cur, addr = (data >> 11) & 0x3FF, data & 0x7FF
        elif kind == "EBR_WRITE":
            for f, _w in enumerate(r["words"]):
                if addr >= WORDS:
                    addr, cur = 0, cur + 1
                for k in range(8):
                    slots.setdefault(cur, [None] * WORDS)[addr + k] = (r, f, k)
                addr += 8
    return slots


def read_words(pb, wid):
    s = ebr_slots(pb).get(wid)
    if s is None:
        die(f"write index {wid} has no EBR section (zero-init EBR: tile WID 1, nothing stored)")
    if None in s:
        die(f"write index {wid} section is partial")
    return [r["words"][f][k] for r, f, k in s]


def write_words(pb, wid, words):
    """Replace the 1024 physical words of section `wid` in place (re-encode recomputes CRCs)."""
    s = ebr_slots(pb).get(wid)
    if s is None or None in s:
        die(f"write index {wid} has no complete EBR section to patch")
    if len(words) != WORDS or any(not 0 <= w < 512 for w in words):
        die("need 1024 physical words of 9 bits")
    for (r, f, k), w in zip(s, words):
        t = list(r["words"][f])
        t[k] = w
        r["words"][f] = tuple(t)


# ---- site -> write index ----------------------------------------------------------------------

def tile_wids(bitpath, device="LCMXO2-1200"):
    """{'R6C11': wid} for every EBR1 tile, from the decoded config word EBR.WID (MSB-first)."""
    import native_config
    import toolchain
    text, _pb, _b = native_config.config_from_file(
        str(bitpath), device=device, db_root=toolchain.trellis_dbroot())
    return {m.group(1): int(m.group(2), 2) for m in re.finditer(
        r"\.tile EBR_(R\d+C\d+):EBR1\n(?:.*\n)*?word: EBR\.WID ([01]+)", text)}


def resolve(args, bitpath):
    if args.wid is not None:
        return args.wid
    wids = tile_wids(bitpath)
    if args.site:
        m = re.fullmatch(r"EBR_R(\d+)C(\d+)", args.site)
        if not m:
            die(f"site {args.site!r}: expected Diamond site EBR_R<r>C<c>")
        tile = f"R{m.group(1)}C{int(m.group(2)) + 1}"      # EBR1 tile = site column + 1
    else:
        tile = args.tile
    if tile not in wids:
        die(f"tile {tile} is not an EBR1 tile (have {sorted(wids)})")
    return wids[tile]


# ---- .bit header "Bitstream CRC" ---------------------------------------------------------------

_HDR_CRC = re.compile(rb"(Bitstream CRC: 0x)([0-9A-Fa-f]+)(\x00)")


def _crc_table():
    t = []
    for i in range(256):
        c = i << 8
        for _ in range(8):
            c = ((c << 1) ^ 0x8005) & 0xFFFF if c & 0x8000 else (c << 1) & 0xFFFF
        t.append(c)
    return t


def header_crc(stream):
    """Header field = CRC-16 poly 0x8005 MSB-first, init 0, bit-reversed result, over the whole
    command stream (all bytes after the .bit header, DUMMY/FF bytes included)."""
    t, c = _crc_table(), 0
    for v in stream:
        c = ((c << 8) & 0xFFFF) ^ t[((c >> 8) ^ v) & 0xFF]
    return int(f"{c:016b}"[::-1], 2)


def fix_header_crc(raw):
    """raw .bit with its header CRC field recomputed (unchanged when there is no such field)."""
    m = _HDR_CRC.search(raw[:len(raw) - len(nb.strip_bit_header(raw))])
    if not m:
        return raw
    new = b"%04X" % header_crc(nb.strip_bit_header(raw))
    if len(new) != len(m.group(2)):
        die(f"header CRC field width changes ({m.group(2)!r} -> {new!r})")
    return raw[:m.start(2)] + new + raw[m.end(2):]


# ---- patch + verify ---------------------------------------------------------------------------

def patch_file(src, dst, wid, words):
    """Write dst = src with section `wid` replaced; verified by re-decode.  -> bytes written."""
    pb = nb.parse_file(src)
    raw = open(src, "rb").read()
    if nb.encode(pb) != raw:
        die("unpatched re-encode is not byte-identical to the input; refusing to patch")
    if fix_header_crc(raw) != raw:
        die("input header 'Bitstream CRC' does not match the stream; CRC rule not applicable")
    before = {i: read_words(pb, i) for i in ebr_slots(pb)}
    write_words(pb, wid, words)
    out = fix_header_crc(nb.encode(pb))
    chk = nb.parse(nb.strip_bit_header(out))
    for i, w in before.items():
        want = words if i == wid else w
        if read_words(chk, i) != want:
            die(f"verify: write index {i} differs after re-decode")
    if chk.cram != nb.parse_file(src).cram:
        die("verify: CRAM changed")
    open(dst, "wb").write(out)
    return len(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["list", "dump", "patch"])
    ap.add_argument("bits", nargs="+")
    ap.add_argument("--site")
    ap.add_argument("--tile")
    ap.add_argument("--wid", type=int)
    ap.add_argument("--width", type=int, default=0, help="logical width for dump/--set (default: physical x9 words)")
    ap.add_argument("--words-file", help="hex words, whitespace separated (logical at --width, else physical)")
    ap.add_argument("--set", nargs="*", default=[], metavar="ADDR=VALUE")
    a = ap.parse_args()
    LOG.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=LOG, level=logging.INFO, format="%(asctime)s %(message)s")
    src = a.bits[0]
    if a.cmd == "list":
        pb = nb.parse_file(src)
        wids = tile_wids(src)
        have = ebr_slots(pb)
        for t, w in sorted(wids.items()):
            nz = sum(1 for x in read_words(pb, w) if x) if w in have else 0
            print(f"tile {t} wid {w} {'section' if w in have else 'no-section'} nonzero_words {nz}")
        return
    if not (a.site or a.tile or a.wid is not None):
        die("need --site, --tile or --wid")
    wid = resolve(a, src)
    pb = nb.parse_file(src)
    words = read_words(pb, wid)
    wd = a.width or 9
    if a.cmd == "dump":
        for i, v in enumerate(logical_words(words, wd)):
            print(f"{i:5d} {v:0{(wd + 3) // 4}x}")
        return
    if len(a.bits) != 2:
        die("patch needs in.bit out.bit")
    if a.words_file:
        new = [int(x, 16) for x in Path(a.words_file).read_text().split()]
        if a.width:
            if len(new) != depth(wd):
                die(f"{len(new)} words given, x{wd} depth is {depth(wd)}")
            for i, v in enumerate(new):
                words = set_logical(words, wd, i, v)
        else:
            words = new
    for kv in a.set:
        k, v = kv.split("=")
        words = set_logical(words, wd, int(k, 0), int(v, 0))
    n = patch_file(src, a.bits[1], wid, words)
    logging.info("patched %s wid %d -> %s (%d bytes)", src, wid, a.bits[1], n)
    print(f"wrote {a.bits[1]} ({n} bytes), wid {wid}")


if __name__ == "__main__":
    main()
