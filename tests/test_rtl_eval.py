"""scripts/rtl_eval.py: parse and evaluate 1-bit combinational assigns."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import rtl_eval  # noqa: E402

SRC = """
    assign a = x & ~y | z;
    assign b = a ? bus[1] : 1'b0;
    assign c = ~(x ^ y) & !z;  // trailing comment
    reg q;
"""


def test_precedence_and_leaves():
    g = rtl_eval.Graph(SRC)
    assert g.leaves("b") == {"x", "y", "z", "bus[1]"}
    for x in (0, 1):
        for y in (0, 1):
            for z in (0, 1):
                assert g.val("a", {"x": x, "y": y, "z": z}) == ((x & (1 - y)) | z)
                assert g.val("c", {"x": x, "y": y, "z": z}) == ((1 - (x ^ y)) & (1 - z))


def test_ternary_and_const():
    g = rtl_eval.Graph(SRC)
    assert g.val("b", {"x": 1, "y": 0, "z": 0, "bus[1]": 1}) == 1
    assert g.val("b", {"x": 0, "y": 0, "z": 0, "bus[1]": 1}) == 0


def test_env_overrides_assign_and_missing_leaf_raises():
    g = rtl_eval.Graph(SRC)
    assert g.val("b", {"a": 1, "bus[1]": 1}) == 1
    try:
        g.val("a", {"x": 1})
    except KeyError:
        return
    raise AssertionError("missing leaf must raise KeyError")
