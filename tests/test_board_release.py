"""board_release generic parts: field provenance, per-pad rules, annotation parse, cross-check."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import board_release as B  # noqa: E402

FP = {f: "proven" for f in B.PROV_FIELDS}
RULES = {"pio-drive-input-no-oe": "statistical", "pio-opendrain-input": "measured", "pio-opendrain-off": "measured",
         "pio-dir-persistent": "statistical", "pio-iotype-failsafe": "statistical", "pio-clamp-output-only": "statistical"}


def test_field_provenance():
    assert B.field_provenance({}) == "unscored"
    assert B.field_provenance({"MATCH": 5}) == "proven"
    assert B.field_provenance({"NOT_IN_BITSTREAM": 3}) == "not-in-bitstream"
    assert B.field_provenance({"MATCH": 5, "MISMATCH": 1}) == "statistical"


def test_pad_rules():
    pp = B.pad_provenance
    assert pp("DRIVE", "in", {"BASE_TYPE": "INPUT_LVTTL33"}, "top", FP, RULES) == ("not-in-bitstream", "pio-drive-input-no-oe")
    assert pp("OPENDRAIN", "out", {"BASE_TYPE": "OUTPUT_LVTTL33"}, "top", FP, RULES)[0] == "proven"
    assert pp("SLEWRATE", "in", {}, "top", FP, RULES)[0] == "unscored"
    assert pp("HYSTERESIS", "out", {"BASE_TYPE": "OUTPUT_LVTTL33"}, "top", FP, RULES)[0] == "unscored"
    assert pp("BANK_VCCIO", "out", {}, "left", FP, RULES)[0] == "not-in-bitstream"
    assert pp("BANK_VCCIO", "out", {}, "bottom", FP, RULES)[0] == "proven"
    assert pp("direction", "in", {"BASE_TYPE": "INPUT_LVTTL33"}, "bottom", FP, RULES, "config")[0] == "not-in-bitstream"
    assert pp("IO_TYPE", "bidir", {"BASE_TYPE": "FAILSAFE_RCV"}, "bottom", FP, RULES)[0] == "not-in-bitstream"
    assert pp("direction", "out", {"BASE_TYPE": "OUTPUT_LVTTL33"}, "top", {}, RULES)[0] == "unscored"


def test_verilog_ports():
    v = "    input  wire A,   // pin 1  net n1\n    inout  wire spi,   // pin 31  EFB SPI pad MCLK\n"
    assert B.verilog_ports(v) == {1: ("input", "A", "net n1"), 31: ("inout", "spi", "EFB SPI pad MCLK")}
