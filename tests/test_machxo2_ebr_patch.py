"""machxo2_ebr_patch: synthetic-data tests (#102); no bitstreams needed."""
import os
import random
import sys

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "scripts"))
sys.path.insert(0, REPO)
import machxo2_ebr_patch as P  # noqa: E402
import native_bitstream as nb  # noqa: E402
from lifters import machxo2_ebr  # noqa: E402


def rand_words(seed=1):
    r = random.Random(seed)
    return [r.randrange(512) for _ in range(1024)]


class FakePB:
    def __init__(self, sections):
        """sections: {wid: 1024 physical words}; records as the parser would produce them."""
        self.records = []
        for wid, words in sorted(sections.items()):
            self.records.append(("DUMMY", {"count": 4}))
            self.records.append(("RAW", {"raw": bytes([0xF6, 0, 0, 0]) + (wid << 11).to_bytes(4, "big")}))
            frames = [tuple(words[i:i + 8]) for i in range(0, 1024, 8)]
            self.records.append(("EBR_WRITE", {"params": b"\x10\x00\x80", "check_crc": False, "words": frames}))


def test_depth():
    assert [P.depth(w) for w in (1, 2, 4, 9, 18)] == [8192, 4096, 2048, 1024, 512]


@pytest.mark.parametrize("width", [1, 2, 4, 9, 18])
def test_logical_roundtrip_and_isolation(width):
    words = rand_words()
    lw = P.logical_words(words, width)
    new = P.set_logical(words, width, 3, (1 << width) - 1 - lw[3])
    nl = P.logical_words(new, width)
    assert nl[3] != lw[3]
    assert nl[:3] + nl[4:] == lw[:3] + lw[4:]


def test_x9_and_x18_layout():
    words = [0] * 1024
    words[5] = 0x1A5
    assert P.logical_words(words, 9)[5] == 0x1A5
    words = [0] * 1024
    words[6], words[7] = 0x0F0, 0x101            # x18 word 3 = physical 6 (low) | 7 (high) << 9
    assert P.logical_words(words, 18)[3] == 0x0F0 | (0x101 << 9)


def test_parity_bit_skipped_x1_x2_x4():
    words = [0] * 1024
    for width, last in ((1, 7), (2, 3), (4, 1)):
        w = P.set_logical(words, width, last, (1 << width) - 1)
        assert P.logical_words(w, width)[last] == (1 << width) - 1
        assert w[0] >> 8 == 0                                 # bit 8 of physical word 0 stays untouched
        assert P.logical_words(w, width)[last + 1] == 0       # next logical word starts in physical word 1
    assert P.set_logical(words, 1, 8, 1)[1] == 1              # x1 word 8 = physical word 1 bit 0


def test_initvals_agree_with_physical_layout():
    """INITVAL bit stream (vendor model) vs physical words: bit 9k+i of memory = init bit 20*(..)."""
    words = rand_words(2)
    iv = machxo2_ebr.initvals(words)
    init = 0
    for n in range(32):
        init |= int(iv[f"INITVAL_{n:02X}"], 16) << (320 * n)
    for k in (0, 1, 2, 511, 1023):
        j, off = divmod(9 * k, 18)
        bits = (init >> (20 * j + off)) & 0x1FF if off + 9 <= 18 else None
        if bits is not None:
            assert bits == words[k]


def test_slots_read_write_and_isolation():
    a, b = rand_words(3), rand_words(4)
    pb = FakePB({3: a, 4: b})
    assert P.read_words(pb, 3) == a and P.read_words(pb, 4) == b
    new = P.set_logical(a, 9, 100, 0x1FF ^ a[100])
    P.write_words(pb, 3, new)
    assert P.read_words(pb, 3) == new and P.read_words(pb, 4) == b


def test_rollover_one_record_two_blocks():
    a, b = rand_words(5), rand_words(6)
    one = FakePB({3: a + b})                  # 2048 words in one write: rolls into wid 4
    one.records[1] = ("RAW", {"raw": bytes([0xF6, 0, 0, 0]) + (3 << 11).to_bytes(4, "big")})
    one.records[2][1]["words"] = [tuple((a + b)[i:i + 8]) for i in range(0, 2048, 8)]
    assert P.read_words(one, 3) == a and P.read_words(one, 4) == b


def test_missing_section_dies():
    with pytest.raises(SystemExit):
        P.read_words(FakePB({3: rand_words()}), 1)


def test_bad_values_die():
    with pytest.raises(SystemExit):
        P.set_logical([0] * 1024, 9, 0, 512)
    with pytest.raises(SystemExit):
        P.set_logical([0] * 1024, 9, 1024, 0)
    with pytest.raises(SystemExit):
        P.write_words(FakePB({3: rand_words()}), 3, [0] * 10)


def test_ebr_frame_pack_roundtrip():
    r = random.Random(7)
    w = tuple(r.randrange(512) for _ in range(8))
    fr = nb._repack_ebr_words(w)
    got = ((fr[0] << 1) | (fr[1] >> 7), ((fr[1] & 0x7F) << 2) | (fr[2] >> 6),
           ((fr[2] & 0x3F) << 3) | (fr[3] >> 5), ((fr[3] & 0x1F) << 4) | (fr[4] >> 4),
           ((fr[4] & 0x0F) << 5) | (fr[5] >> 3), ((fr[5] & 0x07) << 6) | (fr[6] >> 2),
           ((fr[6] & 0x03) << 7) | (fr[7] >> 1), ((fr[7] & 0x01) << 8) | fr[8])
    assert got == w


def test_header_crc_rewrite():
    hdr = b"\xff\x00Lattice Semiconductor Corporation Bitstream\x00Bitstream CRC: 0x0000\x00\xff"
    body = b"\xff\xff\xbd\xb3\xe2\x00\x00\x00\x01\x2b\xa0\x43" + bytes(range(50))
    raw = hdr + body
    assert nb.strip_bit_header(raw) == body                    # header ends at the FF FF BD B3 preamble
    fixed = P.fix_header_crc(raw)
    assert fixed.endswith(body) and b"0x%04X" % P.header_crc(body) in fixed
    assert P.fix_header_crc(fixed) == fixed
    assert P.fix_header_crc(body) == body                      # .bin without header: unchanged


def test_header_crc_bitwise_reference():
    data = bytes(random.Random(9).randrange(256) for _ in range(300))
    c = 0
    for v in data:
        for k in range(7, -1, -1):
            fb = (c >> 15) ^ ((v >> k) & 1)
            c = (c << 1) & 0xFFFF
            if fb:
                c ^= 0x8005
    assert P.header_crc(data) == int(f"{c:016b}"[::-1], 2)
