"""scripts/replacement_diff.py (#245 track 3): map expansion, register adapter, lag/reaction analysis, and a toy A/C
testbench run that must report equal for an equal C and a divergence for a mutated C."""
import shutil
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import replacement_diff as rd  # noqa: E402

MAP = textwrap.dedent("""
    [[port]]
    kind = "tap"
    c = "clk"
    a = "spec_clk_1"
    [[port]]
    kind = "tb"
    c = "rst_n"
    [[port]]
    kind = "pad"
    dir = "in"
    c = "adc[{i}]"
    a = "ADC_D{i}"
    width = 2
    [[port]]
    kind = "reg"
    c = "mode"
    lead = 0xA8
    addr = 0x02
    expr = "(byte0 >> 6) & 1"
    [[port]]
    kind = "reg"
    c = "inc[15:0]"
    lead = 0xA8
    addr = 0x18
    expr = "le32 >> 8"
    [[port]]
    kind = "pad"
    dir = "out"
    c = "dac[{i}]"
    a = "DAC_D{i}"
    width = 2
""")

TOY_A = """
`timescale 1ns/1ps
module GSR(input GSR); endmodule
module PUR(input PUR); endmodule
module aw2_a (input wire XTAL_IN, input wire FPGA_nCS, input wire FPGA_SN, input wire ADC_D0, input wire ADC_D1,
    output wire DAC_D0, output wire DAC_D1, inout wire spi_sck, inout wire spi_mosi, inout wire spi_miso);
    reg spec_clk_1 = 0; always #2 spec_clk_1 = ~spec_clk_1;
    reg [1:0] q = 0; always @(posedge spec_clk_1) q <= {ADC_D1, ADC_D0};
    assign {DAC_D1, DAC_D0} = q;
    assign spi_miso = 1'b0;
endmodule
"""
TOY_C = """
`timescale 1ns/1ps
module aw2_scope (input wire clk, input wire rst_n, input wire [1:0] adc, input wire mode, input wire [15:0] inc,
    output reg [1:0] dac);
    always @(posedge clk) dac <= adc ^ {1'b0, %s};
endmodule
"""


@pytest.fixture
def ports(tmp_path):
    f = tmp_path / "m.toml"
    f.write_text(MAP)
    return rd.load_map(f)[0]


def test_map_expansion(ports):
    names = [p["c"] for p in ports]
    assert "adc[1]" in names and "dac[0]" in names and "inc[23:0]" not in names
    assert rd.c_roots(ports) == {"clk": 1, "rst_n": 1, "adc": 2, "mode": 1, "inc": 16, "dac": 2}
    assert [p["a"] for p in ports if p["croot"] == "dac"] == ["DAC_D0", "DAC_D1"]


def test_check_map_vs_c(ports):
    rd.check_map(ports, TOY_C % "1'b0", "aw2_scope")
    with pytest.raises(SystemExit, match="only in map"):
        rd.check_map(ports + [dict(ports[0], croot="extra")], TOY_C % "1'b0", "aw2_scope")


def test_module_ports_param_header():
    src = "module m #(parameter integer W = 4)(input wire [W-1:0] a, // c\n output reg b);\nendmodule"
    assert rd.module_ports(src, "m") == {"a": "input", "b": "output"}


def test_adapter_shadow(ports):
    fr = [("a", [0xA8, 0x02, 0x40], 1), ("b", [0xA8, 0x18, 0x00, 0x34, 0x12, 0xAB], 1), ("c", [0xA8, 0x1C, 0x01, 0x02], 1),
          ("d", [0xA8, 0x02, 0x00], 1), ("e", [0xA0, 0x00, 0xA0], 1)]
    ev = rd.adapter_events(fr, ports)
    assert ev[0] == [("mode", 1)]
    assert ev[1] == [("inc", 0x1234)]            # le32 = 0xAB123400 >> 8 = 0xAB1234, masked to the 16-bit port
    assert 2 not in ev and ev[3] == [("mode", 0)] and 4 not in ev


def test_lag_analysis():
    a = [0, 1, 1, 0, 1, 0, 0, 1, 1, 1, 0, 0]
    c = [None, None] + a[:-2]                      # C is A delayed by 2: C[k] = A[k-2]  -> lag -2
    best = rd.best_lag(rd.lag_analysis(a, c, 4))
    assert best["mismatches"] == 0 and best["lag"] == -2


def test_reacts_and_reaction():
    assert not rd.reacts(500.0, 505.0) and rd.reacts(500.0, 0.0) and rd.reacts(0.0, 1.0) and not rd.reacts(0.0, 0.1)
    wins = [{"frame": 0, "t0": 0, "t1": 1000, "tog": [0, 500]}, {"frame": 1, "t0": 1000, "t1": 2000, "tog": [5, 500]}]
    assert rd.reaction(wins, ["A.x", "A.y"], 0, [1]) == {"A.x": (0.0, 5.0)}


def test_register_verdict():
    v = lambda r: {"reacting": {k: (0, 1) for k in r}}  # noqa: E731
    pm = {"C.dac[0]": "A.DAC_D0"}
    assert rd.register_verdict(v([]), pm)[0] == "NOT-OBSERVED"
    assert rd.register_verdict(v(["A.DAC_D0", "C.dac[0]"]), pm)[0] == "EQUAL-OBSERVED"
    assert rd.register_verdict(v(["A.PWM_CH1"]), pm)[0] == "DIVERGES"
    assert rd.register_verdict(v(["A.DAC_D0", "C.dac[0]", "DIV.DAC_D0"]), pm)[0] == "DIVERGES"


def test_bus_report_first_divergence():
    st = [(5000 + 4 * k, k & 3, (k & 3) if k < 6 else 0, 0 if k < 4 else 1) for k in range(10)]
    r = rd.bus_report(st, 2, ["first", "second"])
    assert r["word_first"]["t_ns"] == 5000 + 4 * 6 and r["word_first"]["stimulus"] == "second"
    assert r["bits"][0]["mismatch_samples"] == 2


@pytest.mark.skipif(shutil.which("iverilog") is None, reason="iverilog missing")
@pytest.mark.parametrize("mut,expect_div", [("1'b0", False), ("1'b1", True)])
def test_toy_run(tmp_path, ports, mut, expect_div):
    import v07_equiv as ve
    (tmp_path / "A.v").write_text(TOY_A)
    (tmp_path / "C.v").write_text(TOY_C % mut)
    a_ports = [("input", "XTAL_IN"), ("input", "FPGA_nCS"), ("input", "FPGA_SN"), ("input", "ADC_D0"), ("input", "ADC_D1"),
               ("output", "DAC_D0"), ("output", "DAC_D1"), ("inout", "spi_sck"), ("inout", "spi_mosi"), ("inout", "spi_miso")]
    frames = [("idle", [], 1), ("write mode", [0xA8, 0x02, 0x40], 1), ("idle2", [], 1)]
    tb, meta = rd.build_tb(a_ports, ports, frames, 1, 25.0)
    (tmp_path / "tb.v").write_text(tb)
    rc, out = ve.run(["iverilog", "-g2012", "-o", str(tmp_path / "s.vvp"), "-s", "ac_tb", str(tmp_path / "A.v"),
                      str(tmp_path / "C.v"), str(tmp_path / "tb.v")], "toy iverilog", 60, logfile=tmp_path / "i.out")
    assert rc == 0, out
    rc, out = ve.run(["vvp", str(tmp_path / "s.vvp")], "toy vvp", 60, cwd=str(tmp_path), logfile=tmp_path / "v.out")
    res = rd.parse_out(out)
    assert res["done"] and len(res["windows"]) == 3
    assert meta["pairs"] == [("DAC_D0", "C.dac[0]"), ("DAC_D1", "C.dac[1]")]
    # window rates: ADC pads flip randomly, so DAC_D0 toggles in A
    st = rd.parse_stream(tmp_path / "stream_dac.txt", warmup_ns=0)
    assert st
    ndiv = sum(p["n"] for p in res["pairs"])
    assert (ndiv > 0) == expect_div
