"""Pad-side IOLOGIC wiring of MachXO2 edge PIC tiles is fixed, not bit-gated (#105).

Diamond routes JDIx>JQ# and JDIx>DIx_*IOLOGIC with the `JDIx <- INDDx` select bit clear
(0 of 296 corpus designs set it), so the DB entries that hang them on that bit are fixed
wiring.  No Diamond / bitstream needed: DB parse + synthetic CRAM + committed ddr_in
decoder fixtures (coverage2/ddr_in_{L,R,T,B}, Diamond 3.14 builds).
"""
import os
import re
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

FIXTURES = os.path.join(ROOT, "tests", "fixtures")
DEVICE = "LCMXO2-1200"
EDGE_TYPES = ["PIC_L0", "PIC_R0", "PIC_T0", "PIC_B0", "PIC_LS0", "PIC_RS0"]


def _dbroot():
    try:
        import toolchain
        return toolchain.trellis_dbroot()
    except Exception as exc:
        pytest.skip(f"trellis database unavailable: {exc}")


def _raw_muxes(db_root, ttype):
    from native_trellis import tiledb
    return tiledb.load_tiletype(db_root, "MachXO2", ttype)[0]


@pytest.mark.parametrize("ttype", EDGE_TYPES)
def test_fixed_from_muxes_finds_jq_and_di(ttype):
    from db_overrides import fixed_from_muxes
    fixed = fixed_from_muxes(_raw_muxes(_dbroot(), ttype))
    sinks = {s for s, _ in fixed}
    jq = {s for s in sinks if re.match(r"^(?:[EWNS]1_)?JQ\d$", s)}
    di = {s for s in sinks if re.match(r"^(?:[EWNS]1_)?DI[A-D]_[A-Z]*IOLOGIC$", s)}
    assert jq, f"{ttype}: no JQ# sink recognised as fixed"
    if ttype not in ("PIC_LS0", "PIC_RS0"):         # S tiles have only pads A/B
        assert len(jq) == 4 and len(di) == 4, (ttype, sorted(sinks))
    assert all(re.match(r"^(?:[EWNS]1_)?JDI[A-D]$", src) for _, src in fixed)


@pytest.mark.parametrize("ttype", EDGE_TYPES)
def test_decoder_no_longer_gates_jdi_on_the_indd_bit(ttype):
    """Tile decode drops the JDI-fed muxes; the real JDIx <- INDDx select stays."""
    import native_tile_decode as NT
    tt = NT.get_tile_type(ttype, _dbroot())
    for sink, srcs in tt.muxes.items():
        assert not (len(srcs) == 1 and re.search(r"(?:^|_)JDI[A-D]$", srcs[0][0])), sink
    jdi = [s for s in tt.muxes if re.search(r"(?:^|_)JDI[A-D]$", s)]
    assert jdi, f"{ttype}: JDIx <- INDDx mux lost"
    for s in jdi:
        assert any("INDD" in src for src, _ in tt.muxes[s])


def test_indd_bit_set_decodes_only_the_select():
    """CRAM with just the JDIB<-INDDB select bit set: one arc (the select), no JQ1/DIB arc."""
    import native_tile_decode as NT
    db = _dbroot()
    tt = NT.get_tile_type("PIC_L0", db)
    bits = dict(tt.muxes["W1_JDIB"])["W1_INDDB_IOLOGIC"]
    cram = [[0] * 64 for _ in range(32)]
    for f, b, inv in bits:
        cram[f][b] = 0 if inv else 1
    arcs = NT.decode_tile(tt, cram, 0, 0)["arcs"]
    assert ("W1_JDIB", "W1_INDDB_IOLOGIC") in arcs
    assert not [a for a in arcs if a[0] in ("JQ1", "W1_DIB_IOLOGIC")], arcs


@pytest.fixture(scope="module")
def lift():
    try:
        import toolchain
        os.environ.setdefault("TRELLIS_DBROOT", toolchain.trellis_dbroot())
        from lifters import machxo2_lift as ML
        return ML.MachXO2Lift(DEVICE)
    except Exception as exc:
        pytest.skip(f"trellis routing graph unavailable: {exc}")


@pytest.mark.parametrize("edge", ["L", "R", "T", "B"])
def test_ddr_in_pad_pairs_share_a_net(lift, edge):
    """Every pad-wiring pair of a configured INPUT/OUTPUT pad (JPADDIx>JDIx, JDIx>JQ#,
    JDIx>DIx_IOLOGIC, JA#>JPADDOx>PADDOx_PIO, IOLDOx ...) is one DSU class."""
    L = lift
    pc = L.parse_config(os.path.join(FIXTURES, f"machxo2_ddr_in_{edge}.config"))
    dsu = L.recover_netlist(pc).dsu
    n = {"INPUT": 0, "OUTPUT": 0}
    for (r, c), en in pc.enums.items():
        pairs = L._pad_tile_pairs(pc.tile_type[(r, c)])
        for x in "ABCD":
            bt = en.get(f"PIO{x}.BASE_TYPE", "")
            kind = next((k for k in n if bt.startswith(k)), None)
            if kind is None:
                continue
            mine = [(s, d) for s, d, ltr, _g in pairs if ltr == x]
            assert mine, (edge, r, c, x)
            n[kind] += 1
            for sink, src in mine:
                ks, kd = L.gkey(r, c, sink), L.gkey(r, c, src)
                if ks is None or kd is None:
                    continue
                assert ks in dsu.p and kd in dsu.p, (edge, r, c, sink, src)
                assert dsu.find(ks) == dsu.find(kd), (edge, r, c, sink, src)
    assert n["INPUT"] >= 1 and n["OUTPUT"] >= 1, (edge, n)


def test_left_pad_d_chain_explicit(lift):
    """ddr_in_L pad PL10/D: JPADDID_PIO, JDID, DID_IOLOGIC and JQ3 are one class."""
    L = lift
    pc = L.parse_config(os.path.join(FIXTURES, "machxo2_ddr_in_L.config"))
    dsu = L.recover_netlist(pc).dsu
    names = ["W1_JPADDID_PIO", "W1_JDID", "W1_DID_IOLOGIC", "JQ3"]
    keys = [L.gkey(10, 0, n) for n in names]
    assert all(k is not None and k in dsu.p for k in keys), keys
    assert len({dsu.find(k) for k in keys}) == 1
