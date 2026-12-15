"""Tristate pad emission (#208): TSMUX polarity -> drive condition; RTL assign vs --prim OBZ/BB."""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import verilog as V  # noqa: E402


def _data(tsmux, ts_net="n7", prim=False, read_input=False, drv_const=None):
    pads = [(5, "IO", "out", "n3", "pad_5")]
    return {
        "pads": pads, "net_name_map": {"n7": "oe", "n3": "d"}, "const_net_map": {},
        "net_stats_map": {"n3": {"fanin": 1}}, "pad_ts": {5: (ts_net, tsmux, drv_const)},
        "prim": prim, "hard_in_nets": {"pad_5"} if read_input else set(),
    }


def _body(d):
    return "\n".join(V.emit_output_drives(d))


def test_tsmux_inv_drives_when_ts_high():
    assert "assign IO = oe ? d : 1'bz;" in _body(_data("INV"))


def test_tsmux_ts_drives_when_ts_low():
    assert "assign IO = !oe ? d : 1'bz;" in _body(_data("TS"))


def test_constant_ts_folds():
    assert "assign IO = d;" in _body(_data("INV", ts_net="1'b1"))
    assert "assign IO = 1'bz;" in _body(_data("INV", ts_net="1'b0"))


def test_constant_data_input_is_kept_for_ts_pad():
    assert "assign IO = oe ? 1'b0 : 1'bz;" in _body(_data("INV", drv_const="1'b0"))


def test_prim_obz_and_bb():
    assert "OBZ obz_IO (.I(d), .T(!oe), .O(IO));" in _body(_data("INV", prim=True))
    bb = _body(_data("INV", prim=True, read_input=True))
    assert "BB bb_IO (.I(d), .T(!oe), .O(pad_5), .B(IO));" in bb


def test_no_ts_pad_unchanged():
    d = _data("INV")
    d["pad_ts"] = {}
    assert "assign IO = d;" in _body(d)
