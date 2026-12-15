"""CCU2 FCO net exists only if routed away or feeding a CCU2 FCI (#204, #37).

Fixtures: decoder output of Diamond builds (no Diamond needed).
  adder_vnd_1   single CCU2, COUT unused: Diamond names no FCO net
  machxo2_ff_d_carry_cmp_eq_w8 (existing fixture): 3-slice chain, lower FCOs feed the next FCI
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


def test_unused_fco_has_no_net():
    d = _recover("machxo2_ccu2_fco_unused_adder_vnd_1.config")
    assert d.ccu2
    assert all(c["cout"] is None for c in d.ccu2)
    assert not [lut for lut in d.luts if lut["name"].endswith("k1_fco")]


def test_chained_fco_kept():
    d = _recover("machxo2_ff_d_carry_cmp_eq_w8.config")
    assert len(d.ccu2) == 3
    assert any(c["cout"] is not None for c in d.ccu2)
    assert any(c["cout"] is None for c in d.ccu2)   # chain top, unused
