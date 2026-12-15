"""EHXPLLJ lift fields: FRACN_DIV word, default enums, shared TRIM_DELAY bit, FEEDBK_PATH (#204)."""
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import verilog  # noqa: E402
from lifters import machxo2_pll as mp  # noqa: E402

DB = Path(__file__).resolve().parent.parent / "device-db"


def lift(words=None, enums=None, arcs=()):
    pc = SimpleNamespace(tile_type={(1, 1): "GPLL_L0"}, arcs=list(arcs),
                         enums={(1, 1): {"MODE": "EHXPLLJ", **(enums or {})}}, words={(1, 1): words or {}})
    seen = {w for a in arcs for w in a[2:]}  # real resolve_net: None for a wire no arc touched
    res = lambda r, c, w: f"n_{w}" if w in seen else None  # noqa: E731
    return mp.cells(pc, SimpleNamespace(tile_rc={}), None, res, DB)[0]


def test_fracn_div_word_lifted_and_emitted():
    c = lift({"FRACN_DIV": format(832, "016b")})
    assert c["params"]["FRACN_DIV"] == 832
    data = {"hard_ip": [("P", "EHXPLLJ", c["params"], c["pins"], [])], "net_name_map": {}, "const_net_map": {}}
    assert ".FRACN_DIV(832)" in "\n".join(verilog.emit_plls(data))


def test_omitted_enums_take_bits_db_default():
    p = lift()["params"]
    assert p["CLKOP_TRIM_POL"] == "FALLING" and p["STDBY_ENABLE"] == "DISABLED"
    assert lift(enums={"MRST_ENA": "ENABLED"})["params"]["MRST_ENA"] == "ENABLED"


def test_trim_delay_shared_bit():
    p = lift(enums={"CLKOP_TRIM_DELAY": "1", "CLKOS_TRIM_DELAY": "_NONE_"})["params"]
    assert (p["CLKOP_TRIM_DELAY"], p["CLKOS_TRIM_DELAY"]) == (1, 0)


def test_feedbk_path_from_clkfb_net():
    assert lift(enums={"FEEDBK_PATH": "INT_DIVA"})["params"]["FEEDBK_PATH"] == "INT_DIVA"
    arc = (1, 1, "S1E1_CLKFB", "S1E1_JCLKFB1")
    c = lift(arcs=[arc])      # CLKOP unloaded: loopback, bit-identical to a tie-off
    assert c["params"]["FEEDBK_PATH"] == "CLKOP"
    loaded = (1, 1, "G_JLPLLCLK0_SINK", "G_JLPLLCLK0")
    c = lift(arcs=[arc, loaded])
    assert c["params"]["FEEDBK_PATH"] == "USERCLOCK" and c["pins"]["CLKFB"]["net"] == "n_S1E1_JCLKFB1"
