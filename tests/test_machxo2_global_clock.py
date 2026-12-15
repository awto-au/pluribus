"""Global clock network rules confirmed by the Diamond oracle (#109); no Diamond needed.

  * G_VPTX0n00 in a tile whose column does not carry spine n is the carrying column's
    spine vertical (tap group col-2..col+1, same search as BRANCH_HPBX).
  * ECLKSYNC ECLKIn -> JQ(4+n) is bridged only when ECLKIn is fed from the ECLKBRIDGECS.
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
            carrier = [c for c in (col - 2, col - 1, col, col + 1) if 0 <= c < len(ud) and n in ud[c]]
            own = [col] if n in ud[col] else carrier
            assert L.gkey(5, own[0], name) == key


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


def _eclk_keys(L, n=0):
    pt = next(t for t, (r, c) in L.chip._native.geom.tile_rc.items()
              if L.chip._native.geom.tile_type[t] == "PIC_T_DUMMY_VIQ")
    r, c = L.chip._native.geom.tile_rc[pt]
    return [L.gkey(r, c, f"S1_{w}") for w in (f"ECLKI{n}", f"JECLKBRG{n}", f"JINECK{n}", f"JQ{4 + n}")]


def test_eclksync_bridged_only_from_eclkbridgecs(L):
    nat = L.chip._native
    ki, kb, kp, kq = _eclk_keys(L, 0)
    fed = _dsu(L, [ki, kb, kq], [(ki, kb)])
    L.apply_clock_bridges(fed, nat)
    assert fed.find(ki) == fed.find(kq)
    pad = _dsu(L, [ki, kp, kq], [(ki, kp)])
    L.apply_clock_bridges(pad, nat)
    assert pad.find(ki) != pad.find(kq)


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
    (a, b), = db_overrides.DEVICE_LINKS["LCMXO2-1200"]
    d = _dsu(L, [a, b])
    L.apply_clock_bridges(d, L.chip._native)
    assert d.find(a) == d.find(b)
