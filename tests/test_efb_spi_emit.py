"""EFB SPI pad wiring in the emitted Verilog (#100): BB per hard-wired pad, T = EN directly."""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import verilog  # noqa: E402

SPI_CFG = [(0x54, "SPI", 10, "[0,128,0,0,255,0,0,0,0,0]")]


def data(cfg=SPI_CFG):
    return {"device": "LCMXO2-1200", "package": "TQFP100", "efb_config": cfg,
            "efb_ports": [("JWBCLKI", "n1", "in"), ("JSPISCKO", "n2", "out"), ("JWBACKO", "n3", "out")],
            "pads": [(31, "FPGA_CCLK", "bidir", None, None), (32, "FPGA_MISO", "bidir", None, None),
                     (49, "FPGA_MOSI", "bidir", None, None)],
            "net_name_map": {}, "const_net_map": {}, "hard_ip": []}


def test_bb_per_pad_no_inverter():
    txt = "\n".join(verilog.emit_efb_comment(data()))
    bbs = re.findall(r"BB (\w+) \((.*?)\);\s+// EFB SPI pad pin (\d+)", txt)
    assert sorted(p for _n, _c, p in bbs) == ["31", "32", "49"]
    for n, conn, _pin in bbs:
        assert re.search(r"\.T\((efb_spi\w+_en)\)", conn)           # straight from EN
        assert "~" not in conn and "!" not in conn
    assert ".B(FPGA_CCLK)" in txt and ".B(FPGA_MOSI)" in txt
    for port in ("SPIMISOEN", "SPIMOSIEN", "SPISCKEN", "SPISCKI", "SPIMOSII", "SPIMISOI"):
        assert re.search(rf"\.{port}\(efb_spi\w+\)", txt)
    assert len(re.findall(r"\.SPISCKO\(", txt)) == 1               # lifted floating row replaced


def test_ports_and_module_declared():
    d = data()
    assert any("inout  wire FPGA_MISO" in l for l in verilog.emit_ports(d, "top"))
    mod = "\n".join(verilog.emit_efb_module(d))
    assert "input  wire SPIMISOI" in mod and "output wire SPIMISOEN" in mod


def test_no_spi_block_no_pads():
    assert verilog._efb_spi_pads(data(cfg=[])) == []


def test_wbrsti_spiirqo_explicit():
    d = data()
    txt = "\n".join(verilog.emit_efb_comment(d))
    assert ".WBRSTI(1'b0)" in txt and ".SPIIRQO(efb_spiirqo)" in txt and "wire efb_spiirqo;" in txt
    mod = "\n".join(verilog.emit_efb_module(d))
    assert "input  wire WBRSTI" in mod and "output wire SPIIRQO" in mod
    assert verilog._efb_extra_conns(data(cfg=[])) == []


def test_pll_wb_wires_declared_before_efb_instance():
    d = data()
    d["hard_ip"] = [("PLL0", "EHXPLLJ", {"PLL_USE_WB": "ENABLED"}, {})]
    txt = "\n".join(verilog.emit_efb_comment(d))
    assert txt.index("wire pll_wb_pllclko") < txt.index("EFB #(") < txt.index(".PLLCLKO(pll_wb_pllclko)")
