"""name_cones.derive_names: CDC / shift-chain stages take names from the signal they copy.  Synthetic lift, no DB."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import name_cones as N  # noqa: E402


def mk(src_name=("SRC", "pins_tsv"), shifts=True):
    L = N.Lift()
    f = lambda d, q: {"clk": "c", "ce": "1'b1", "d": d, "q": q}   # noqa: E731
    L.ffs = {"ff_r1c1_A0": f("x", "n0"), "ff_r1c2_A0": f("n0", "n1"), "ff_r1c2_B0": f("n1", "n2"),
             "ff_r3c1_A0": f("y", "m0"), "ff_r3c1_A1": f("m0", "m1")}
    L.net_names = {"n0": src_name} if src_name else {}
    L.cdc = [{"src_ff": "ff_r1c1_A0", "stage1_ff": "ff_r1c2_A0", "stage2_ff": "ff_r1c2_B0"}]
    L.shifts = [["ff_r3c1_A0", "ff_r3c1_A1"]] if shifts else []
    L.net_names["y"] = ("DATA_IN", "pins_tsv")
    return L.index()


def run(L, extra=()):
    return {(p.kind, p.target): p for p in N.resolve(L, N.collect_structure(L) + list(extra))}


def test_sync_and_shift_derived():
    r = run(mk())
    assert r[("cell", "ff_r1c2_A0")].name == "SRC_SYNC1" and r[("cell", "ff_r1c2_A0")].source == "derived"
    assert r[("net", "n2")].name == "SRC_SYNC2_q"
    assert r[("cell", "ff_r3c1_A0")].name == "DATA_IN_D1"
    assert r[("cell", "ff_r3c1_A1")].name == "DATA_IN_D2" and r[("net", "m1")].name == "DATA_IN_D2_q"


def test_unnamed_head_stays_structure():
    r = run(mk(src_name=None))
    assert r[("cell", "ff_r1c2_A0")].source == "structure"


def test_analyst_on_stage_wins():
    a = N.Proposal("cell", "ff_r1c2_A0", "MY_STAGE", "analyst")
    r = run(mk(), [a])
    assert (r[("cell", "ff_r1c2_A0")].name, r[("cell", "ff_r1c2_A0")].source) == ("MY_STAGE", "analyst")
    assert r[("cell", "ff_r1c2_B0")].name == "SRC_SYNC2"


def test_chain_through_derived_stage():
    L = mk()
    L.cdc.append({"src_ff": "ff_r1c2_B0", "stage1_ff": "ff_r3c1_A0", "stage2_ff": "ff_r3c1_A1"})
    L.shifts = []
    r = run(L)
    assert r[("cell", "ff_r3c1_A1")].name == "SRC_SYNC2_SYNC2"


def test_collision_dies():
    clash = N.Proposal("cell", "ff_r1c1_A0", "SRC_SYNC1", "analyst")
    with pytest.raises(SystemExit):
        run(mk(), [clash])


def test_shift_stages_follow_named_head():
    a = N.Proposal("cell", "ff_r3c1_A0", "HEAD", "analyst")
    r = run(mk(), [a])
    assert r[("cell", "ff_r3c1_A0")].name == "HEAD"
    assert r[("cell", "ff_r3c1_A1")].name == "HEAD_D1" and r[("net", "m1")].name == "HEAD_D1_q"
