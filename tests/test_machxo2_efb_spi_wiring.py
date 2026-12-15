"""EFB WBCLKI / SPISCSN wiring (#109, #100): Diamond `wb_in` specimen, decoded config kept as a fixture.

Oracle (ncdread, 2026-12-15): pad clk -> JPCLKT01 -> VPRXCLKI0 -> DCC -> VPTX/HPBX -> CFG2 JCLK1 -> WBCLKI;
pad csn -> ordinary routing -> CFG3 JCE0 -> SPISCSN.  Needs the trellis database, no Diamond.
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
CFG = os.path.join(ROOT, "tests", "fixtures", "machxo2_efb_wb_in.config")


@pytest.fixture(scope="module")
def lifted():
    try:
        import toolchain
        os.environ.setdefault("TRELLIS_DBROOT", toolchain.trellis_dbroot())
        from lifters import machxo2_lift as ML
        lift = ML.MachXO2Lift("LCMXO2-1200")
    except Exception as exc:
        pytest.skip(f"trellis routing graph unavailable: {exc}")
    return ML, lift, lift.recover_netlist(lift.parse_config(CFG))


def _same_class(lift, design, port, key):
    return design.dsu.find(port) == design.dsu.find(key)


def test_wbclki_joins_clock_pad(lifted):
    ML, lift, d = lifted
    assert _same_class(lift, d, "JWBCLKI", lift.pad_fabric_node(0, 11, "A", "in"))
    assert d.net_name.get(d.dsu.find("JWBCLKI")) is not None


def test_spiscsn_joins_chip_select_pad(lifted):
    ML, lift, d = lifted
    assert _same_class(lift, d, "JSPISCSN", lift.pad_fabric_node(0, 11, "D", "in"))


def test_clock_pad_without_arc_is_discovered(lifted):
    # no .config arc names the clock pad's JQ0 (default JPADDI>JINCK mux), load.py's arc scan misses it
    ML, lift, d = lifted
    got = ML.pad_nets_without_arcs(d, lift, [(0, 11, "A", "in"), (0, 11, "B", "in")])
    assert set(got) == {(0, 11, "A", "in")}
    assert got[(0, 11, "A", "in")] == d.net_name[d.dsu.find("JWBCLKI")]
