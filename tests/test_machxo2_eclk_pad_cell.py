"""Pad-fed ECLKSYNCA with a clock-pin consumer is a cell: ECLKI/ECLKO stay distinct nets (#216)."""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
from lifters.machxo2_lift import MachXO2Lift  # noqa: E402


def test_clock_sink_names():
    rx = MachXO2Lift._CLK_SINK
    for n in ("CLK0", "CLK1", "JCLK0", "G_BDQSDLLCLK", "DQSDLLCLK"):
        assert rx.search(n), n
    for n in ("ADB11", "M0", "JQ5", "V01S0100", "LSR0", "CE0"):
        assert not rx.search(n), n
