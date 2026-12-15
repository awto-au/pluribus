"""FF D sourced from the OFX wide mux or the CCU2 chain top (#37).

Fixtures are decoder output of Diamond builds (no Diamond needed to run):
  machxo2_ff_d_ofx_lt_v01_4      FF D <- slice OFX0 via explicit `DI2 OFX2` arc
  machxo2_ff_d_carry_cmp_eq_w8   FF D <- CCU2 half 1 sum (INIT word absent = 0xFFFF,
                                 INJECT1_1 NO) of a == b over 8 bits
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
FIXTURES = os.path.join(ROOT, "tests", "fixtures")


def _recover(name):
    try:
        import toolchain
        os.environ.setdefault("TRELLIS_DBROOT", toolchain.trellis_dbroot())
        from lifters import machxo2_lift as ML
        lift = ML.MachXO2Lift("LCMXO2-1200")
    except Exception as exc:
        pytest.skip(f"trellis routing graph unavailable: {exc}")
    return lift.recover_netlist(lift.parse_config(os.path.join(FIXTURES, name)))


def _driver(design, net):
    return [lut for lut in design.luts if lut["z"] == net]


def test_ff_d_from_ofx_mux():
    d = _recover("machxo2_ff_d_ofx_lt_v01_4.config")
    (ff,) = d.ffs
    assert ff["d_fault"] is None
    drv = _driver(d, ff["d"])
    assert drv and drv[0]["name"].startswith("ofx0_"), (ff["d"], drv)


def test_ff_d_from_ccu2_chain_top():
    d = _recover("machxo2_ff_d_carry_cmp_eq_w8.config")
    (ff,) = d.ffs
    assert ff["d"] not in ("1'b1", "1'b0")
    drv = _driver(d, ff["d"])
    assert drv and "ccu2_" in drv[0]["name"], (ff["d"], drv)
    assert len(d.ccu2) == 3          # every half-slice present, none dropped
