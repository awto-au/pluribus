"""EBR WRITEMODE comes from EBR0 only; EBR1 F1B3 is shared by A/B (#204). No bitstreams."""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
from lifters import machxo2_ebr  # noqa: E402

RBW = "READBEFOREWRITE"


def _dp(en0, en1):
    return machxo2_ebr.decode_params(en1, {}, {}, en0)[1]


def test_port_b_normal_when_ebr1_shared_bit_set():
    p = _dp({"EBR.DP8KC.WRITEMODE_A": RBW}, {"EBR.DP8KC.WRITEMODE_A": RBW, "EBR.DP8KC.WRITEMODE_B": RBW})
    assert (p["WRITEMODE_A"], p["WRITEMODE_B"]) == (RBW, "NORMAL")


def test_each_port_independent():
    p = _dp({"EBR.DP8KC.WRITEMODE_B": "WRITETHROUGH"}, {"EBR.DP8KC.WRITEMODE_A": RBW})
    assert (p["WRITEMODE_A"], p["WRITEMODE_B"]) == ("NORMAL", "WRITETHROUGH")


def test_ncd_omitted_pdpw_read_width_is_18():
    sys.path.insert(0, os.path.join(REPO, "scripts"))
    import machxo2_oracle_fields as XF
    assert XF._NCD_OMIT["PDPW8KC"]["DATA_WIDTH_R"] == "18"
