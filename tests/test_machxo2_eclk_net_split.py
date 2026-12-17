"""Clock hard-IP net boundaries and the edge-clock default mux (#205, #109); Diamond-free.

Fixtures are decoder output of the Diamond builds named in each case (corpus/machxo2).
Evidence: docs/lattice/machxo2/machxo2-diamond-oracle.md (ECLKSYNC, PLLREFCS, EFB pad ports).
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
FIX = os.path.join(ROOT, "tests", "fixtures")


@pytest.fixture(scope="module")
def lift():
    try:
        import toolchain
        os.environ.setdefault("TRELLIS_DBROOT", toolchain.trellis_dbroot())
        from lifters import machxo2_lift as ML
        return ML.MachXO2Lift("LCMXO2-1200")
    except Exception as exc:
        pytest.skip(f"trellis routing graph unavailable: {exc}")


def build(lift, name):
    pc = lift.parse_config(os.path.join(FIX, f"machxo2_eclk_{name}.config"))
    return pc, lift.recover_netlist(pc)


def arc(pc, sink_suffix):
    return next(a for a in pc.arcs if a[2].endswith(sink_suffix))


def same(lift, d, a, b):
    ka, kb = lift.gkey(*a), lift.gkey(*b)
    return d.dsu.find(ka) == d.dsu.find(kb)


def test_eclksync_feeding_gearing_splits_input_and_output(lift):
    # oddrx2e_bank0: ECLKSYNCA output drives the TECLK1 bus read by ODDRX2E; the cell separates ECLKI from it
    pc, d = build(lift, "oddrx2e_bank0")
    r, c, sink, _src = arc(pc, "ECLKI1")
    assert not same(lift, d, (r, c, sink), (r, c, "G_TECLK1"))


def test_pad_fed_eclki_reaching_a_clock_pin_is_cut(lift):
    # eclksynca: pad -> ECLKI -> JQ5 -> slice CLK0; the router never takes this route without the cell (#216)
    pc, d = build(lift, "eclksynca")
    r, c, sink, _src = arc(pc, "ECLKI1")
    assert not same(lift, d, (r, c, sink), (r, c, "G_TECLK1"))
    assert (r, c, 1) in d.eclk_pad_cells


def test_gearing_eclk_default_mux_is_the_edge_clock_bus(lift):
    # iddrx2e_bank2: ECLKA mux left at its bit-less default (G_BECLK0), no arc in the .config
    pc, d = build(lift, "iddrx2e_bank2")
    r, c = next(rc for rc, e in pc.enums.items() if e.get("IOLOGICA.MODE") == "IDDR2")
    assert not any(a[:3] == (r, c, "ECLKA") for a in pc.arcs)
    assert same(lift, d, (r, c, "ECLKA"), (r, c, "G_BECLK0"))
    assert d.net_name.get(d.dsu.find(lift.gkey(r, c, "ECLKA")))


def test_unused_efb_pad_ports_do_not_join_pads(lift):
    # both_B: pad C output (JA2) and tri-state (JC2) are unrelated nets; JSPIMCSN0_EFB must not hub them
    pc, d = build(lift, "both_B")
    r, c = next(rc for rc, e in pc.enums.items() if e.get("PIOC.BASE_TYPE", "").startswith("BIDIR"))
    assert not pc.efb_blocks
    assert not same(lift, d, (r - 1, c, "JA2"), (r - 1, c, "JC2"))


def test_pll_refclk_bypass_arc_does_not_join_clki_to_clkop(lift):
    pc, d = build(lift, "pll_outdivider_muxa2_refclk")
    r, c, sink, src = arc(pc, "JCLKOP_PLL")
    assert not same(lift, d, (r, c, sink), (r, c, src))


def test_pllrefcs_cell_output_is_its_own_net(lift):
    pc, d = build(lift, "pllrefcs")
    r, c, ref0, _s = arc(pc, "REFCLK0")
    pfx = ref0[:-len("REFCLK0")]
    ref1, clki, cso = (pfx + "REFCLK1", pfx + "CLKI_PLL", pfx + "PLLCSOUT_PLLREFCS")
    assert same(lift, d, (r, c, cso), (r, c, clki))
    assert not same(lift, d, (r, c, ref0), (r, c, ref1))
    assert not same(lift, d, (r, c, ref0), (r, c, clki))
    assert not same(lift, d, (r, c, ref1), (r, c, clki))
