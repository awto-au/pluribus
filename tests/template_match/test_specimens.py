import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from lifters.template_match import specimens as S


def test_all_specimens_unique_and_wellformed():
    specs = S.all_specimens()
    names = [s["name"] for s in specs]
    assert len(names) == len(set(names)) == 107
    assert {s["kind"] for s in specs} == {"logic", "arith", "mux", "prio_enc", "fsm"}
    for s in specs:
        assert s["rtl"].startswith("module top(") and s["rtl"].endswith("endmodule\n")
        assert s["n_inputs"] >= 2


def test_combine_expr_per_op():
    want = {"AND": "(a & b)", "OR": "(a | b)", "XOR": "(a ^ b)",
            "NAND": "(~(a & b))", "NOR": "(~(a | b))", "XNOR": "(~(a ^ b))"}
    for op, v in want.items():
        assert S._combine_expr(op, "a", "b") == v


def test_logic_specimen_port_count_matches_width():
    for s in S.gen_logic_combo_specimens():
        assert len(re.findall(r"input i\d+", s["rtl"])) == s["n_inputs"]
