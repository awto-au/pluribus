"""EHXPLLJ emission: loop-filter words travel as synthesis attributes (#100; Diamond: pll_oracle.py --loop-filter)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import verilog  # noqa: E402

PARAMS = {"CLKI_DIV": 1, "CLKFB_DIV": 10, "CLKOP_DIV": 2, "CLKOS_DIV": 4, "CLKOS2_DIV": 8,
          "CLKOS3_DIV": 2, "CLKOP_ENABLE": "ENABLED", "CLKOS_ENABLE": "ENABLED",
          "CLKOS2_ENABLE": "ENABLED", "CLKOS3_ENABLE": "ENABLED", "FEEDBK_PATH": "INT_DIVD",
          "ICP_CURRENT": 7, "LPF_RESISTOR": 8}


def emit(params, fin=None):
    data = {"hard_ip": [("R1C4", "EHXPLLJ", params, {"CLKI": {"dir": "in", "net": "clk_in"}}, [])],
            "net_name_map": {}, "const_net_map": {}, "pll_fin": fin}
    return "\n".join(verilog.emit_plls(data))


def test_loop_filter_attrs_without_fin():
    v = emit(PARAMS)
    assert '(* ICP_CURRENT="7", LPF_RESISTOR="8" *)' in v
    assert ".ICP_CURRENT(" not in v and ".LPF_RESISTOR(" not in v    # not #() parameters


def test_loop_filter_attrs_follow_frequencies():
    v = emit(PARAMS, fin=25.0)
    assert 'FREQUENCY_PIN_CLKI="25.000000"' in v
    assert v.index("FREQUENCY_PIN_CLKOS3") < v.index('ICP_CURRENT="7"')


def test_no_attrs_when_words_absent():
    p = {k: v for k, v in PARAMS.items() if k not in ("ICP_CURRENT", "LPF_RESISTOR")}
    assert "(*" not in emit(p)
