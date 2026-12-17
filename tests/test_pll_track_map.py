"""PLL output -> HPBX track (#252): board.toml [sim.pll_tracks] must equal the track the bitstream's CENTER mux selects."""
import re
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
OUT_IDX = {"CLKOP": 0, "CLKOS": 1, "CLKOS2": 2, "CLKOS3": 3}   # G_JLPLLCLK<n> <-> JCLKO*_PLL (device-db fixed_conn)
CONFIG = ROOT / "tmp" / "v7" / "FPGA_V07.bin.config"           # gitignored third-party bitstream decode


def test_jlpllclk_index_matches_pll_pin():
    txt = (ROOT / "device-db/MachXO2/tiledata/GPLL_L0/bits.db").read_text()
    fc = dict(re.findall(r"^\.fixed_conn G_JLPLLCLK(\d) S1E1_JCLKO(\w+)_PLL$", txt, re.M))
    assert len(fc) == 4
    assert all(OUT_IDX["CLKO" + v] == int(k) for k, v in fc.items())


@pytest.mark.skipif(not CONFIG.exists(), reason="V07 config not present")
def test_board_pll_tracks_match_bitstream():
    arcs = re.findall(r"^arc: G_VPRXCLKI(\d) G_JLPLLCLK(\d)$", CONFIG.read_text(), re.M)
    track_of_idx = {int(n): f"BRANCH_HPBX0{k}00" for k, n in arcs}   # VPRXCLKI<k> -> DCC<k> -> VPRX0<k>00 -> HPBX0<k>00
    cfg = tomllib.loads((ROOT / "boards/aw2-2d82auto/board.toml").read_text())
    for port, trk in cfg["sim"]["pll_tracks"].items():
        assert track_of_idx[OUT_IDX[port]] == trk, port
