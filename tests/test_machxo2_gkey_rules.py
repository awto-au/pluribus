"""gkey() rules derived from Diamond routes (docs/lattice/machxo2/machxo2-diamond-oracle.md).

Each assertion is a fact the vendor oracle confirmed (0 DISAGREE over the corpus):
  * H-span fold at the die edge: wire D seg k at off-die column p == opposite direction, same
    index+segment, at column -1-p (left) / 2*max_col+1-p (right).
  * Secondary network (LCMXO2-1200): VSTX0200/0300 of column g is spine (g+3)%4 (+4); HSBX group
    wires resolve to the HSBX0000/0400 tap at Diamond column A-1.
Needs the trellis database; skips without it.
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


def bare(L, row, col, name):
    g = L.rg.globalise_net(row, col, name)
    return (g.loc.x, g.loc.y, g.id)


@pytest.mark.parametrize("col", [0, 1, 2])
def test_left_fold_h06w_sink_is_the_mirrored_h06e(L, col):
    # W3_H06W{i}03 at col c: wire starts at c and runs off the die; it returns as H06E seg3 at 2-c
    assert L.gkey(5, col, "W3_H06W0003") == L._v02_alias(*bare(L, 5, 2 - col, "H06E0003"))


@pytest.mark.parametrize("col", [0, 1, 2])
def test_left_fold_h06e_source_is_the_mirrored_h06w(L, col):
    assert L.gkey(5, col, "W3_H06E0103") == L._v02_alias(*bare(L, 5, 2 - col, "H06W0103"))


def test_right_fold_matches_left_by_symmetry(L):
    mc = L.chip.get_max_col()
    assert L.gkey(5, mc, "E3_H06E0003") == L._v02_alias(*bare(L, 5, mc - 2, "H06W0003"))
    assert L.gkey(5, mc - 2, "E3_H06W0203") == L._v02_alias(*bare(L, 5, mc, "H06E0203"))


def test_fold_keeps_h02_flip(L):
    assert L.gkey(5, 0, "W1_H02W0401") == L._v02_alias(*bare(L, 5, 0, "H02E0401"))


def test_vstx_is_a_center_spine_by_column(L):
    from native_trellis.geometry import CENTER_MAP
    crow, ccol = CENTER_MAP[(L.chip.get_max_row(), L.chip.get_max_col())]
    for col in range(1, 21):
        assert L.gkey(3, col, "G_VSTX0200") == (ccol, crow, f"G_VSRX0{(col + 3) % 4}00")
        assert L.gkey(3, col, "G_VSTX0300") == (ccol, crow, f"G_VSRX0{(col + 3) % 4 + 4}00")


def test_hsbx_group_wires_resolve_to_their_tap(L):
    # Diamond: R3C10_VSTX0200 -> R3C10_HSBX0000 -> R3C11_HSBX0001 -> CE of C9..C12 (graph 8..11)
    tap = (9, 3, "G_HSBX0000")
    assert L.gkey(3, 9, "G_HSBX0000") == tap
    for col in (8, 9, 10, 11):
        assert L.gkey(3, col, "G_HSBX0001") == tap
    # Diamond: R4C11_HSBX0000 -> R4C12_HSBX0101 -> LSR of C10..C13 (graph 9..12)
    tap = (10, 4, "G_HSBX0000")
    for col in (9, 10, 11, 12):
        assert L.gkey(4, col, "G_HSBX0101") == tap
    # Diamond: R4C12_HSBX0000 -> R4C13_HSBX0201 (the other CE track, anchored 2 columns on)
    assert L.gkey(4, 12, "G_HSBX0201") == (11, 4, "G_HSBX0000")


def test_left_edge_tracks(L):
    # Diamond: R3C1_VSTX0600 -> R3C1_HSBX0100 -> R3C2_HSBX0201 (CE track at C2); VSTX0600 <- HSSX0200
    from native_trellis.geometry import CENTER_MAP
    crow, ccol = CENTER_MAP[(L.chip.get_max_row(), L.chip.get_max_col())]
    assert L.gkey(3, 0, "G_VSTX0600") == (ccol, crow, "G_VSRX0200")
    assert L.gkey(3, 0, "G_VSTX0700") == (ccol, crow, "G_VSRX0600")
    assert L.gkey(3, 1, "G_HSBX0201") == (0, 3, "G_HSBX0100")
    assert L.gkey(3, 1, "G_HSBX0601") == (0, 3, "G_HSBX0500")
    # the ordinary left-edge LSR track still comes from the VSTX0200 tap
    assert L.gkey(3, 1, "G_HSBX0301") == (0, 3, "G_HSBX0000")


def test_right_edge_secondary_taps(L):
    # #238 Diamond iof_R_m1: R6C18_HSSX0500 -> R3C22_VSTX0700 -> R2C22_HSBX0500 -> R2C22_HSBX0501 -> H00L
    from native_trellis.geometry import CENTER_MAP
    crow, ccol = CENTER_MAP[(L.chip.get_max_row(), L.chip.get_max_col())]
    mc = L.chip.get_max_col()
    assert L.gkey(3, mc, "G_VSTX0700") == (ccol, crow, "G_VSRX0500")
    assert L.gkey(3, 0, "G_VSTX0700") == (ccol, crow, "G_VSRX0600")     # left edge unchanged
    assert L.gkey(2, mc, "G_HSBX0501") == L.gkey(2, mc, "G_HSBX0500") == (mc, 2, "G_HSBX0500")


def test_density_prefix_is_stripped_only_for_this_device(L):
    assert L._density_name("1200_S5_JB5") == "S5_JB5"
    assert L._density_name("2000_S6_JB5") is None
    assert L._density_name("W1_JB5") == "W1_JB5"


# ---- die-edge turnaround (#105): each pair is a Diamond turnaround pip between two wire names
# (oracle corpus, coverage2/coverage/constructs); the lift must key both ends to ONE node.
def _same(L, a, b):
    ka, kb = L.gkey(*a), L.gkey(*b)
    assert ka is not None and ka == kb, (a, b, ka, kb)


@pytest.mark.parametrize("a,b", [
    # Diamond R1 V06N0000 -> R3 V06S0003 (tap off-die by 2) and seg 1->4 (by 1), top edge
    ((1, 2, "N3_V06N0003"), (3, 2, "V06S0003")),
    ((1, 2, "N2_V06N0003"), (2, 2, "V06S0003")),
    ((2, 2, "N3_V06N0003"), (2, 2, "V06S0003")),
    # bottom edge: R11 V06S0000 -> R9 V06N0003; R11 V06S0101 -> R9 V06N0104; R10 V06S0201 -> R10 V06N0204
    ((11, 3, "S3_V06S0003"), (9, 3, "V06N0003")),
    ((11, 3, "S2_V06S0003"), (9, 3, "S1_V06N0003")),
    ((10, 3, "S3_V06S0003"), (10, 3, "V06N0003")),
])
def test_v06_turnaround_is_one_node(L, a, b):
    _same(L, a, b)


def test_v06_turnaround_overshoot_one_is_not_the_same_tile_mate(L):
    # Diamond R11 V06S0101 -> R9 V06N0104: N tap row 10, not the S tile's own row 11
    assert L.gkey(11, 3, "S2_V06S0003") != L.gkey(11, 3, "V06N0003")


@pytest.mark.parametrize("a,b", [
    # Diamond R8C3 H06W0203 -> R8C1 H06E0206 (left) and R2C22 H06E0000 -> R2C20 H06W0003 (right)
    ((8, 2, "H06W0203"), (8, 0, "W3_H06E0203")),
    ((2, 21, "E3_H06E0003"), (2, 19, "H06W0003")),
])
def test_h06_turnaround_is_one_node(L, a, b):
    _same(L, a, b)


def test_keep_wires_match_with_hop_prefix(L):
    # closure over fixed conns must not walk through the edge terminations
    for n in ("NORTHKEEP", "E1_WESTKEEP", "N1_NORTHKEEP"):
        assert L._KEEP.match(n)
    assert not L._KEEP.match("N1_V01N0001")


def test_fixed_conn_chain_through_unnamed_wires_joins_live_ends(L):
    # ECLKSYNC bridge: JINCK0 -> ECLKI0 (arc) ... JECLKO0_ECLKSYNC -> JQ4 (Diamond bt_0); the
    # middle wires are in no arc, only the two ends are DSU nodes
    from lifters.machxo2_lift import DSU
    dsu = DSU()
    ends = [L.gkey(11, 12, "ECLKI0"), L.gkey(11, 12, "JQ4")]
    assert None not in ends
    for e in ends:
        dsu.find(e)
    L.apply_clock_fixed_conns(dsu)
    assert dsu.find(ends[0]) == dsu.find(ends[1])


def test_oracle_compare_maps_off_die_span_segments(L):
    # Diamond names segments prjtrellis lacks (H06E0206 at graph col 0, V06S0201 at row 11)
    import types
    import machxo2_oracle_compare as M
    C = types.SimpleNamespace(L=L)
    assert M.span_gkey_alias(C, 8, 0, "H06E0206")[0] == L.gkey(8, 2, "H06W0203")
    assert M.span_gkey_alias(C, 11, 3, "V06S0201")[0] == L.gkey(10, 3, "V06N0203")
