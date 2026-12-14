"""machxo2_bit_lint: inline-config fixtures (pluribus#100)."""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "scripts"))
import machxo2_bit_lint as L  # noqa: E402

OK = ".tile PT5:CFG1\nenum: SYSCONFIG.SLAVE_SPI_PORT ENABLE\n"
# stock V07 carries TSMUX INV on non-SPI pads
STOCK = OK + ".tile PB9:PIC_B0\nenum: IOLOGICB.TSMUX INV\n.tile PR8:PIC_R0\nenum: IOLOGICA.TSMUX INV\n"


def run(text):
    return L.lint(text, "LCMXO2-1200", "TQFP100")


def test_pads_derived():
    got = {(f, pin, t, c) for f, pin, t, c in L.spi_pads("LCMXO2-1200", "TQFP100")}
    assert ("MCLK/CCLK", "31", "PB6:PIC_B0", "C") in got
    assert ("SO/SPISO", "32", "PB6:PIC_B0", "D") in got
    assert ("SI/SISPI", "49", "PB20:PIC_B0", "D") in got


def test_clean():
    assert run(OK) == []


def test_stock_inv_on_other_pads_passes():
    assert run(STOCK) == []


def test_missing_slave_spi():
    assert len(run(".tile PB6:PIC_B0\nenum: PIOC.DRIVE 8\n")) == 1


def test_slave_spi_disable():
    assert len(run(".tile PT5:CFG1\nenum: SYSCONFIG.SLAVE_SPI_PORT DISABLE\n")) == 1


def test_tsmux_inv_on_spi_pad():
    v = run(OK + ".tile PB6:PIC_B0\nenum: IOLOGICC.TSMUX INV\n")
    assert len(v) == 1 and "PB6:PIC_B0" in v[0] and "pin 31" in v[0]


def test_tsmux_inv_on_non_spi_letter_of_same_tile():
    assert run(OK + ".tile PB6:PIC_B0\nenum: IOLOGICA.TSMUX INV\n") == []


def test_tsmux_inv_on_si_pad():
    assert len(run(OK + ".tile PB20:PIC_B0\nenum: IOLOGICD.TSMUX INV\n")) == 1
