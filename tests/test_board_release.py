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


def test_xcheck(tmp_path):
    t = tmp_path / "p.tsv"
    t.write_text("# c\n1\t2\t0\tC\tin\tA\tf\t10\t\t\t\tn1\t\tx\n"
                 "2\t2\t0\tD\tout\tB\tf BIDIR_LVTTL33\t10\t\t\t\t\tn2\tx\n"
                 "3\t3\t0\tA\tout\tC\tf\t10\t\t\t\t\tn3\tx\n")
    ann = B.parse_annotation(t)
    assert set(ann) == {1, 2, 3}
    base = dict(used=True, pad_site="", IO_TYPE="", lifted_net="", label="", role="", direction="")
    lifted = {1: dict(base, direction="in", pad_site="R2C0:PIOC", lifted_net="n1", label="A"),
              2: dict(base, direction="tristate", pad_site="R2C0:PIOD", IO_TYPE="OUTPUT_LVTTL33", lifted_net="n9", label="B"),
              9: dict(base, direction="in", label="Z")}
    got = {(r["pin"], r["kind"]) for r in B.xcheck(lifted, ann)}
    assert got == {(2, "direction"), (2, "io_type"), (2, "net"), (3, "annotation-only"), (9, "lift-only")}


def test_verilog_ports():
    v = "    input  wire A,   // pin 1  net n1\n    inout  wire spi,   // pin 31  EFB SPI pad MCLK\n"
    assert B.verilog_ports(v) == {1: ("input", "A", "net n1"), 31: ("inout", "spi", "EFB SPI pad MCLK")}
