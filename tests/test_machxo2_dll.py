"""DQSDLLC / DLLDELC hard IP recovered from the decode (#212); synthetic configs, no Diamond."""
import os
import sys
from collections import defaultdict
from types import SimpleNamespace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))


@pytest.fixture(scope="module")
def dbroot():
    try:
        import toolchain
        return toolchain.trellis_dbroot()
    except Exception as exc:
        pytest.skip(f"trellis db unavailable: {exc}")


def pc_of(tiles, arcs=(), enums=None, words=None):
    pc = SimpleNamespace(tile_type=dict(tiles), arcs=list(arcs), enums=defaultdict(dict), words=defaultdict(dict))
    for k, v in (enums or {}).items():
        pc.enums[k] = dict(v)
    for k, v in (words or {}).items():
        pc.words[k] = dict(v)
    return pc


def cells(dbroot, pc, resolve=None):
    from lifters import machxo2_dll as D
    return D.cells(pc, resolve, dbroot, "LCMXO2-1200")


def test_unused_tiles_have_no_dll(dbroot):
    pc = pc_of({(12, 1): "DQSDLL_L", (12, 12): "PIC_B_DUMMY_VIQ"})
    assert cells(dbroot, pc) == []


def test_dqsdll_needs_the_mode_bit(dbroot):
    en = {(12, 1): {"BDQSDLL.MODE": "DQSDLLC", "BDQSDLL.GSR": "DISABLED", "BDQSDLL.LOCK_SENSITIVITY": "HIGH"}}
    r = cells(dbroot, pc_of({(12, 1): "DQSDLL_L"}, enums=en))
    assert [(x["name"], x["prim"]) for x in r] == [("BDQSDLL", "DQSDLLC")]
    assert r[0]["params"]["GSR"] == "DISABLED" and r[0]["params"]["LOCK_SENSITIVITY"] == "HIGH"


def test_dlldel_evidence_and_del_val_word(dbroot):
    t = {(12, 12): "PIC_B_DUMMY_VIQ"}
    assert cells(dbroot, pc_of(t, enums={(12, 12): {}})) == []
    r = cells(dbroot, pc_of(t, enums={(12, 12): {"BDLLDEL1.DEL_ADJ": "MINUS"}},
                            words={(12, 12): {"BDLLDEL1.DEL_VAL": "1111000"}}))
    assert [x["name"] for x in r] == ["BDLLDEL1"]
    assert r[0]["params"] == {"DEL_ADJ": "MINUS", "DEL_VAL": "8"}
    r = cells(dbroot, pc_of(t, arcs=[(12, 12, "JINCK1", "DLLDEL1")]))
    assert [x["name"] for x in r] == ["BDLLDEL1"] and r[0]["params"]["DEL_VAL"] is None


def test_pin_wires_follow_fixed_conns(dbroot):
    from lifters import machxo2_dll as D
    en = {(12, 1): {"BDQSDLL.MODE": "DQSDLLC"}}
    pc = pc_of({(12, 1): "DQSDLL_L"}, enums=en)
    pw, _clki = D.pin_wires(pc, lambda r, c, w: f"net_{w}", dbroot)
    assert pw[(11, 1, "CLK_DQSDLL")] == "net_N1_DQSDLLCLK"
    assert pw[(11, 1, "JUDDCNTLN_DQSDLL")] == "net_N1_JA0"
    assert pw[(11, 1, "JLOCK_DQSDLL")] == "net_N1_JF0"
    assert pw[(11, 1, "JDQSDLLSCLK")] == "net_N1_DQSDLLCLK"
