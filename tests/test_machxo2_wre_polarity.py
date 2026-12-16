"""DPR16X4C WRE polarity from LSR2.LSRMUX + SLICEA.WREMUX, and its gate score (#227)."""
import os
import sys
import types

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.join(REPO, "scripts"))
from lifters import machxo2_dpram  # noqa: E402
import machxo2_oracle_fields as XF  # noqa: E402


def _pc(lsrmux, wremux, lsr_on0=True):
    en = {"LSR2.LSRONMUX": "0"} if lsr_on0 else {}
    if lsrmux:
        en["LSR2.LSRMUX"] = lsrmux
    se = {(1, 1, "A"): {"MODE": "DPRAM"}, (1, 1, "B"): {"MODE": "DPRAM"}, (1, 1, "C"): {"MODE": "RAMW"}}
    if wremux:
        se[(1, 1, "A")]["WREMUX"] = wremux
    return types.SimpleNamespace(slice_enum=se, enums={(1, 1): en}, lut_init={})


def _wre(pc, net="n"):
    return machxo2_dpram.cells(pc, lambda r, c, w: net if w == "LSR2" else None)[0]


def test_straight_pair():     # Diamond: WRE = fabric net
    rec = _wre(_pc("INV", "WRE"))
    assert rec["pins"]["WRE"] == {"dir": "in", "net": "n", "inv": False}
    assert rec["not_lifted"] == []


def test_inverted_pair():     # Diamond: WRE=#INV
    rec = _wre(_pc(None, None))
    assert rec["pins"]["WRE"]["inv"] is True
    assert rec["not_lifted"] == []


def test_unrouted_ties():
    assert _wre(_pc("INV", "WRE"), None)["pins"]["WRE"]["net"] == "1'b0"
    assert _wre(_pc(None, None), None)["pins"]["WRE"]["net"] == "1'b1"


def test_unseen_pairs_flagged():
    for pair in (("INV", None), (None, "WRE")):
        assert any("WRE polarity" in n for n in _wre(_pc(*pair))["not_lifted"])


def test_score_is_net_polarity():
    pin = {"net": "n", "inv": False}
    assert XF.wre_pol_rec("WRE", pin)["verdict"] == "MATCH"
    assert XF.wre_pol_rec("WRE:::WRE=#INV", pin)["verdict"] == "MISMATCH"
    assert XF.wre_pol_rec("WRE:::WRE=#INV", {"net": "n", "inv": True})["verdict"] == "MATCH"
    assert XF.wre_pol_rec("0", {"net": "1'b0"})["verdict"] == "MATCH"
    assert XF.wre_pol_rec("0:::0=1", {"net": "1'b0"})["verdict"] == "MISMATCH"
    assert XF.wre_pol_rec("WRE", {"net": None})["verdict"] == "LIFT_MISSING"
