"""PCLKT pad -> G_JPCLKT<side><k> link (#37): left/top/bottom clock pads were never joined to the
clock net (default JPADDI->JINCK mux state has no .config arc).  Needs the trellis database."""
import os
import sys
import types

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

# (pad row, col, pio, function) on LCMXO2-1200: left, top, bottom
PADS = [(9, 0, "A", "3_0"), (0, 11, "A", "0_1"), (12, 10, "A", "2_1")]


@pytest.fixture(scope="module")
def L():
    try:
        import toolchain
        os.environ.setdefault("TRELLIS_DBROOT", toolchain.trellis_dbroot())
        from lifters import machxo2_lift as ML
        return ML, ML.MachXO2Lift("LCMXO2-1200")
    except Exception as exc:
        pytest.skip(f"trellis routing graph unavailable: {exc}")


@pytest.mark.parametrize("row,col,pio,fn", PADS)
def test_pclk_pad_joins_its_clock_global(L, row, col, pio, fn):
    ML, lift = L
    dsu = ML.DSU()
    kc = lift._global_family_key(0, 0, f"G_JPCLKT{fn.replace('_', '')}")
    assert kc is not None
    n = lift.apply_pclk_pad_conns(dsu, types.SimpleNamespace(arcs=[]))
    assert n >= 1
    assert dsu.find(kc) == dsu.find(lift.pad_fabric_node(row, col, pio, "in"))


def test_pclk_pad_skipped_when_jinck_takes_other_source(L):
    ML, lift = L
    dsu = ML.DSU()
    lift.apply_clock_fixed_conns(dsu)
    # top clock tile (row 0, col 12): JINCK1 fed from the ECLK bridge, not the pad
    pc = types.SimpleNamespace(arcs=[(0, 12, "JINCK1", "JINECK1")])
    lift.apply_pclk_pad_conns(dsu, pc)
    kc = lift._global_family_key(0, 0, "G_JPCLKT01")
    assert dsu.find(kc) != dsu.find(lift.pad_fabric_node(0, 11, "A", "in"))
