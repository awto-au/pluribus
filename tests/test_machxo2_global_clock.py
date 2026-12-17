"""Global clock network rules confirmed by the Diamond oracle (#109); no Diamond needed.

  * G_VPTX0n00 in a tile whose column does not carry spine n is the carrying column's
    spine vertical (tap group col-2..col+1, same search as BRANCH_HPBX).
  * PLLREFCS REFCLK0 -> CLKI_PLL is bridged only while REFCLK1 is unused.
  * Dedicated pad -> PLL reference feed comes from db_overrides.DEVICE_LINKS.
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))


@pytest.fixture(scope="module")
def L():
    try:
        import toolchain
        os.environ.setdefault("TRELLIS_DBROOT", toolchain.trellis_dbroot())
        from lifters import machxo2_lift as ML
        return ML.MachXO2Lift("LCMXO2-1200")
    except Exception as exc:
        pytest.skip(f"trellis routing graph unavailable: {exc}")


def test_vptx_resolves_in_every_tap_column(L):
    from native_trellis.globalise import generate_global_info
    ud = generate_global_info(L.chip.get_max_row(), L.chip.get_max_col())["ud_conns"]
    for n in range(8):
        name = f"G_VPTX0{n}00"
        for col in range(1, L.chip.get_max_col()):
            key = L.gkey(5, col, name)
            assert key is not None, (name, col)
            assert n in ud[key[0]] and col - 2 <= key[0] <= col + 1, (name, col, key)


def test_vptx_diamond_case_spine0_tile_col7(L):
    # Diamond: R4C6_VPTX0000 (graph col 5) -> R5C7_HPBX0000; the lift arc sits in graph col 7
    assert L.gkey(5, 7, "G_VPTX0000") == L.gkey(5, 5, "G_VPTX0000")


def _dsu(L, keys, pairs=()):
    d = __import__("lifters.machxo2_lift", fromlist=["DSU"]).DSU()
    for k in keys:
        d.find(k)
    for a, b in pairs:
        d.union(a, b)
    return d


def test_pllrefcs_bridge_needs_refclk1_unused(L):
    nat = L.chip._native
    t = next(t for t in nat.geom.tile_rc if nat.geom.tile_type[t] == "GPLL_L0")
    r, c = nat.geom.tile_rc[t]
    k0, k1, kc = (L.gkey(r, c, f"S1E1_{w}") for w in ("REFCLK0", "REFCLK1", "CLKI_PLL"))
    route = _dsu(L, [k0, kc])
    L.apply_clock_bridges(route, nat)
    assert route.find(k0) == route.find(kc)
    cell = _dsu(L, [k0, k1, kc])
    L.apply_clock_bridges(cell, nat)
    assert cell.find(k0) != cell.find(kc)


def test_pad_to_pll_ref_link_comes_from_overrides(L):
    import db_overrides
    for a, b in db_overrides.DEVICE_LINKS["LCMXO2-1200"]:
        d = _dsu(L, [a, b])
        L.apply_clock_bridges(d, L.chip._native)
        assert d.find(a) == d.find(b)


def test_branch_hpbx_cols_1_to_4_share_the_interior_carrier(L):
    # Diamond: R4C3_VPTX0100 (graph col 2) -> HPBX0100 at C4 -> CLK of graph cols 1..4 (pll3dom
    # R1C2_JCLK1, clk5 R4C4/R4C5); the port's col-2 search keys cols 1-2 on the edge column 0
    keys = {L.gkey(4, c, "BRANCH_HPBX0100") for c in (1, 2, 3, 4)}
    assert keys == {(2, 4, "BRANCH_HPBX0100")}


def test_clock_pairs_record_dcc_buffer_and_dcc_outputs(L):
    # oracle scorer matches Diamond clock pips against these directed (source, sink) links (#109)
    d = _dsu(L, [])
    L.apply_clock_fixed_conns(d)
    ki, ko = L.gkey(6, 12, "G_CLKI0_DCC"), L.gkey(6, 12, "G_CLKO0_DCC")
    assert (ki, ko) in L.clock_pairs
    assert any(a[2].startswith("G_CLKO") and b[2].startswith(("D_VPTX", "U_VPTX"))
               for a, b in L.clock_pairs)


def test_hsbx_tap_and_group_wire_share_one_node(L):
    # Diamond R3C14_HSBX0000 -> R3C15_HSBX0001 is one lift node (scored global_gkey_same_node)
    assert L.gkey(3, 13, "G_HSBX0000") == L.gkey(3, 14, "G_HSBX0001")


def test_uvptx_spine_row_resolves_in_every_tap_column(L):
    # U_/D_VPTX at the spine row, column not carrying spine n -> carrier column's key (#109)
    from native_trellis.globalise import generate_global_info
    ud = generate_global_info(L.chip.get_max_row(), L.chip.get_max_col())["ud_conns"]
    srow = 6
    for pre in "UD":
        for n in range(8):
            for col in range(1, L.chip.get_max_col()):
                key = L.arc_gkey(srow, col, f"{pre}_VPTX0{n}00")
                assert key is not None, (pre, n, col)
                assert n in ud[key[0]] and col - 2 <= key[0] <= col + 1, (pre, n, col, key)


def test_uvptx_diamond_case_col1(L):
    # config arc BRANCH_HPBX0100 <- U_VPTX0100 at (6,1): spine 1 is carried by column 2
    assert L.arc_gkey(6, 1, "U_VPTX0100") == L.arc_gkey(6, 2, "U_VPTX0100")
    # fixed DB links (plain gkey) must not invent a wire in a column that lacks the spine
    assert L.gkey(6, 1, "U_VPTX0100") is None


def test_uvptx_is_clock_tree_for_unloaded_prune(L):
    # U_/D_VPTX sinks must not count as a load, or unused DCC arcs survive pruning (#109)
    for n in ("U_VPTX0100", "D_VPTX0200"):
        assert L._TREE.match(n) and L._PRUNABLE.match(n)
