"""nets.tsv anchors: parse, resolve, die on unresolvable, reject/opt-in nNNNN (#210)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import net_anchor as na  # noqa: E402

FF = {"ff_r7c15_A0": "n10"}
LUT = {"lut_r9c13_Ck0": "n20"}
PAD = {61: "n30"}
NETS = {"n10", "n20", "n30", "n40"}


def wire(r, c, w):
    return "n40" if (r, c, w) == (7, 15, "Q0") else None


def run(rows, allow=False):
    def die(m):
        raise SystemExit(m)
    return na.resolve_rows(rows, FF, LUT, PAD, wire, NETS, allow, die)


def row(k):
    return (k, "name_" + k, "data", "inferred", None, None, None, "")


def test_parse():
    assert na.parse_anchor("ff_r7c15_A0.Q") == ("cellpin", "ff_r7c15_A0", "Q")
    assert na.parse_anchor("pin:61") == ("pad", 61)
    assert na.parse_anchor("R7C15_Q0") == ("wire", 7, 15, "Q0")
    assert na.parse_anchor("n2508") == ("netid", "n2508")
    with pytest.raises(ValueError):
        na.parse_anchor("bogus key")


def test_resolve_all_kinds():
    out = run([row("ff_r7c15_A0.Q"), row("lut_r9c13_Ck0.F"), row("pin:61"), row("R7C15_Q0")])
    assert [o[0] for o in out] == ["n10", "n20", "n30", "n40"]
    assert not any(o[1] for o in out)


@pytest.mark.parametrize("key", ["ff_r1c1_A0.Q", "lut_r9c13_Ck0.Q", "pin:99", "R1C1_Q0", "ff_r7c15_A0.F"])
def test_unresolvable_dies(key):
    with pytest.raises(SystemExit):
        run([row(key)])


def test_two_names_one_net_dies():
    with pytest.raises(SystemExit):
        run([("R7C15_Q0", "x", "data", "inferred", None, None, None, ""),
             ("R7C15_Q0", "y", "data", "inferred", None, None, None, "")])


def test_netid_rejected_by_default(capsys):
    out = run([row("n2508"), row("pin:61")])
    assert [o[0] for o in out] == ["n30"]
    assert "REJECTED 1 rows" in capsys.readouterr().out


def test_netid_optin_marks_unverified():
    out = run([row("n2508")], allow=True)
    assert out[0][0] == "n2508" and out[0][1] is True
