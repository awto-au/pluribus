"""EFB 0x72 payload -> primitive attributes (efb_decode.py).

Payloads are Diamond-oracle measurements (scripts/efb_oracle.py), one attribute
changed per build against the SPI-slave default.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import efb_decode  # noqa: E402

DEFAULT = [0x00, 0x80, 0x00, 0x00, 0xFF, 0, 0, 0, 0, 0x00]


def with_(**kw):
    p = list(DEFAULT)
    for k, v in kw.items():
        p[int(k[1:])] = v
    return p


CASES = [
    (DEFAULT, {"SPI_MODE": "SLAVE"}),
    (with_(b2=0x01), {"SPI_LSB_FIRST": "ENABLED"}),
    (with_(b2=0x02), {"SPI_PHASE_ADJ": "ENABLED"}),
    (with_(b2=0x04), {"SPI_CLK_INV": "ENABLED"}),
    (with_(b2=0x28), {"SPI_SLAVE_HANDSHAKE": "ENABLED"}),
    (with_(b1=0xC0), {"SPI_WAKEUP": "ENABLED"}),
    (with_(b9=0x02), {"SPI_INTR_RXOVR": "ENABLED"}),
    (with_(b9=0x04), {"SPI_INTR_TXOVR": "ENABLED"}),
    (with_(b9=0x08), {"SPI_INTR_RXRDY": "ENABLED"}),
    (with_(b9=0x10), {"SPI_INTR_TXRDY": "ENABLED"}),
    (with_(b2=0x80), {"SPI_MODE": "MASTER", "SPI_CLK_DIVIDER": "1"}),
    (with_(b2=0x80, b3=0x07), {"SPI_MODE": "MASTER", "SPI_CLK_DIVIDER": "8"}),
]


@pytest.mark.parametrize("payload,expect", CASES)
def test_single_attribute(payload, expect):
    attrs, unexplained = efb_decode.decode_spi(payload)
    assert unexplained == []
    for k, v in expect.items():
        assert attrs[k] == v
    base, _ = efb_decode.decode_spi(DEFAULT)
    changed = {k for k in attrs if attrs[k] != base.get(k)}
    assert changed <= set(expect)       # nothing else moved


def test_unknown_bits_are_reported_not_guessed():
    _, unexplained = efb_decode.decode_spi(with_(b6=0x40))
    assert unexplained == [("SPISR", 6, 0x40)]


def test_block_enables():
    rows = [(0x54, "SPI", 10, DEFAULT)]
    attrs, unexplained, _ = efb_decode.decode(rows)
    assert attrs["EFB_SPI"] == "ENABLED"
    assert attrs["EFB_TC"] == attrs["EFB_I2C1"] == attrs["EFB_I2C2"] == "DISABLED"
    assert unexplained == []


def test_ufm_wbclk_not_in_bitstream_scored_separately(oracle_verdicts):
    # #204: bitstreams differing only in EFB_UFM / EFB_WB_CLK_FREQ are identical bar the timestamp.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
    import machxo2_oracle_fields as XF
    nib = lambda k: oracle_verdicts.not_in_bitstream(f"EFB.{k}")   # noqa: E731  (twin-attr claims)
    assert nib("EFB_UFM") and nib("EFB_WB_CLK_FREQ")
    # #223: I2C addressing / slave address / bus performance: whole-.bit identical bar the date (efb_oracle.py bitdiff)
    assert all(nib(f"I2C{n}_{a}") for n in (1, 2) for a in ("ADDRESSING", "SLAVE_ADDR", "BUS_PERF"))
    attrs, _u, _n = efb_decode.decode([])
    assert "EFB_UFM" not in attrs and "EFB_WB_CLK_FREQ" not in attrs


def _strip_date(b):
    i = b.index(b"Date: ")
    j = b.index(b"\x00", i)
    return b[:i] + b[j:]


@pytest.mark.parametrize("a,b", [("re_efb_00000_S", "re_efb_00001_S")])
def test_ufm_pair_bitstreams_identical(a, b):
    root = Path("/mnt/2tb/git/pluribus/diamond-fuzz/targets")
    pa, pb = (root / n / "impl1" / "fuzz_impl1.bit" for n in (a, b))
    if not (pa.exists() and pb.exists()):
        pytest.skip("Diamond fuzz bitstreams not present")
    assert _strip_date(pa.read_bytes()) == _strip_date(pb.read_bytes())


# #223: sel 0x5e payloads from single-attribute Diamond builds (scripts/efb_oracle.py tc_* variants)
TC_TAIL = [0xff, 0xff, 0xff, 0x7f] + [0] * 12


@pytest.mark.parametrize("b0,b1,expect", [
    (0x88, 0x55, ("ENABLED", "CTCM")),
    (0x88, 0x56, ("ENABLED", "FASTPWM")),
    (0x88, 0x57, ("ENABLED", "PFCPWM")),
    (0x88, 0x54, ("ENABLED", "WATCHDOG")),
    (0x08, 0x55, ("DISABLED", "CTCM")),
    (0x08, 0x56, ("DISABLED", "FASTPWM")),
])
def test_tc_mode_resetn(b0, b1, expect):
    a = efb_decode.decode_tc([b0, b1] + TC_TAIL)
    assert (a["TC_RESETN"], a["TC_MODE"]) == expect
    attrs, _u, _n = efb_decode.decode([(0x5E, "TC", 18, [b0, b1] + TC_TAIL)])
    assert attrs["EFB_TC"] == "ENABLED" and attrs["TC_MODE"] == expect[1]
