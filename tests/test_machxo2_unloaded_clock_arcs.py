"""Clock-tree arcs with no downstream load are not part of the lifted netlist (#109); no Diamond needed.

Fixture = a cut of Diamond specimen globals2/clk1: shared enable bits turn on all four DCC indices
(`F26B30`/`F26B31`) and all four tap arcs (`F9B45`), while Diamond routes spine 0 only.
HSSX: VSRX -> HSSX stub -> VSTX hops are scored as fixed links (docs: oracle doc, "HSSX hop").
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
CFG = os.path.join(ROOT, "tests", "fixtures", "machxo2_unloaded_clock_arcs.config")


@pytest.fixture(scope="module")
def L():
    try:
        import toolchain
        os.environ.setdefault("TRELLIS_DBROOT", toolchain.trellis_dbroot())
        from lifters import machxo2_lift as ML
        return ML.MachXO2Lift("LCMXO2-1200")
    except Exception as exc:
        pytest.skip(f"trellis routing graph unavailable: {exc}")


def _names(arcs):
    return sorted((a[2], a[3]) for a in arcs)


def test_only_the_loaded_branch_survives(L):
    pc = L.parse_config(CFG)
    total = len(pc.arcs)
    L.recover_netlist(pc)
    kept = _names(pc.arcs)
    assert ("G_CLKO0T_DCC", "G_CLKI0T_DCC") in kept
    assert ("BRANCH_HPBX0000", "G_VPTX0000") in kept
    assert ("CLK0", "BRANCH_HPBX0000") in kept
    # 7 of 8 DCC arcs (the B bank feeds a column with no load) and 3 of 4 tap arcs
    assert len(pc.unloaded_arcs) == 10
    assert len(pc.arcs) + len(pc.unloaded_arcs) == total


def test_no_load_prunes_everything_prunable(L):
    pc = L.parse_config(CFG)
    pc.arcs = [a for a in pc.arcs if a[2] != "CLK0"]
    L.recover_netlist(pc)
    assert {a[2] for a in pc.arcs} == set()
    assert len(pc.unloaded_arcs) == 12


def test_kept_arcs_are_unioned_pruned_are_not(L):
    pc = L.parse_config(CFG)
    d = L.recover_netlist(pc)
    for r, c, sink, src in pc.arcs:
        assert d.dsu.find(L.gkey(r, c, sink)) == d.dsu.find(L.gkey(r, c, src)), (sink, src)
    r, c, sink, src = next(a for a in pc.unloaded_arcs if a[2] == "G_CLKO1T_DCC")
    assert d.dsu.find(L.gkey(r, c, sink)) != d.dsu.find(L.gkey(r, c, src))


def test_hssx_hop_pairs(L):
    L.recover_netlist(L.parse_config(CFG))
    crow, ccol = 6, 12
    # Diamond R6C13 VSRX0000 -> R6C8 HSSX0000 -> R3C10 VSTX0200 (graph col = Diamond col - 1)
    vs, hs = (ccol, crow, "G_VSRX0000"), L.gkey(6, 7, "G_HSSX0000")
    assert hs == (7, 6, "G_HSSX0000")
    assert (vs, hs) in L.clock_pairs and (hs, vs) in L.clock_pairs
    assert L.gkey(6, 8, "G_HSSX0000") is None            # not a stub position
    assert L.hssx_serves(6, 7, 3, 9, 0)                  # top-left tap
    assert not L.hssx_serves(6, 7, 8, 9, 0)              # bottom tap: stub of the other row half
    assert not L.hssx_serves(6, 7, 3, 13, 0)             # right half
    assert L.hssx_serves(11, 17, 8, 19, 0)               # bottom-right
