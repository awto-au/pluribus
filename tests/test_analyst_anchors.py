"""Analyst annotations (#248): portable anchors resolved per lift, priority, resolution report, RTL naming.  Synthetic lifts."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import analyst_anchors as AA  # noqa: E402
import name_cones as N  # noqa: E402
import rtl_names as RN  # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "analyst_annotations.tsv"


def spi_row():
    e = {"kind": "ff_level", "ffs": {"2": "reg_r5c5_6"}, "value": "bit"}
    return {"bank": "WRITE", "address": 2, "name": "TRIG_MODE", "expect": [],
            "bit_fields": [{"bit": 2, "name": "FORCE", "expect": [e]}]}


def lift(r, c, extra_stage=False):
    """reg bit FF at tile (r,c) -> LUT -> stage FF; position differs per 'version'."""
    reg, stage = f"ff_r{r}c{c}_A0", f"ff_r{r + 1}c{c + 3}_B1"
    L = N.Lift()
    L.ffs = {reg: {"clk": "nclk", "ce": "1'b1", "d": "n1", "q": "n10"},
             stage: {"clk": "nclk", "ce": "1'b1", "d": "n20", "q": "n11"}}
    L.luts = {f"lut_r{r}c{c}_Ak0": {"z": "n20", "fn": "BUF(a)", "ins": ["n10", None, None, None]}}
    L.cell_names = {reg: f"reg_r{r}c{c}[6]"}
    L.pads = [{"pin": 7, "label": "XTAL", "direction": "in", "net_in": "n99", "net_out": None}]
    L.spi = [spi_row()]
    L.aliases = {f"reg_r5c5_6": reg}
    L.cone_hash = {reg: "aa", stage: "bb"}
    return L.index(), reg, stage


def test_read_annotations_and_errors(tmp_path):
    rows = AA.read_annotations(FIX)
    assert [r["name"] for r in rows] == ["FORCE_TRIGGER_REG", "FORCE_TRIGGER_STAGE", "ADC_CLK_IN", "LOCAL_ONLY"]
    bad = tmp_path / "b.tsv"
    bad.write_text("spi:REG02.bit2\t1bad name\td\te\n")
    with pytest.raises(SystemExit):
        AA.read_annotations(bad)
    bad.write_text("a\tX\t\t\nb\tX\t\t\n")
    with pytest.raises(SystemExit):
        AA.read_annotations(bad)


def test_same_file_resolves_on_two_placements():
    rows = AA.read_annotations(FIX)
    for r, c in ((5, 5), (9, 12)):
        L, reg, stage = lift(r, c)
        rep = {x["name"]: x for x in AA.resolve_all(L, N.spi_bit_map(L), rows)}
        assert rep["FORCE_TRIGGER_REG"]["target"] == reg and rep["FORCE_TRIGGER_REG"]["status"] == "resolved"
        assert rep["FORCE_TRIGGER_STAGE"]["target"] == stage
        assert rep["ADC_CLK_IN"]["kind"] == "net" and rep["ADC_CLK_IN"]["target"] == "n99"
        assert not rep["FORCE_TRIGGER_REG"]["version_local"] and rep["LOCAL_ONLY"]["version_local"]
        assert rep["LOCAL_ONLY"]["status"] == ("resolved" if (r, c) == (5, 5) else "orphan")


def test_orphan_and_ambiguous_are_reported_not_dropped():
    L, reg, stage = lift(5, 5)
    L.pads = []
    L.ffs["ff_r1c1_A0"] = {"clk": "nclk", "ce": "1'b1", "d": "n10", "q": "n12"}     # second FF behind the same LUT cone
    L.cone_hash["ff_r1c1_A0"] = "bb"
    L.index()
    rows = [dict(anchor=a, name=n, desc="", evidence="") for a, n in
            (("pin:7", "P"), ("spi:REG02.bit2>fanout_ff[1]", "S"), ("spi:REG09.bit0", "X"), ("spi:REG02.bit2>fanout_ff[1]@bb", "T"),
             ("spi:REG02.bit2>fanout_ff[1]@zz", "U"))]
    st = {r["name"]: (r["status"], r["note"]) for r in AA.resolve_all(L, N.spi_bit_map(L), rows)}
    assert st["P"][0] == "orphan" and st["X"][0] == "orphan" and st["U"][0] == "orphan"
    assert st["S"][0] == "ambiguous" and st["T"][0] == "ambiguous"     # cone hash ties: both candidates 'bb'


def test_cone_hash_breaks_a_tie():
    L, reg, stage = lift(5, 5)
    L.ffs["ff_r1c1_A0"] = {"clk": "nclk", "ce": "1'b1", "d": "n10", "q": "n12"}
    L.cone_hash["ff_r1c1_A0"] = "cc"
    L.index()
    r = AA.resolve_one(L, N.spi_bit_map(L), "spi:REG02.bit2>fanout_ff[1]@cc")
    assert (r["status"], r["target"]) == ("resolved", "ff_r1c1_A0")


def test_analyst_beats_spi_and_collisions_die():
    L, reg, stage = lift(5, 5)
    props = N.collect_spi(L)
    aprops, rep = N.collect_analyst(L, AA.read_annotations(FIX))
    assert not N.analyst_failures(rep)
    final = {(p.kind, p.target): p for p in N.resolve(L, props + aprops)}
    assert final[("cell", reg)].source == "analyst" and final[("cell", reg)].name == "FORCE_TRIGGER_REG"
    clash = props + [N.Proposal("cell", stage, "FORCE_TRIGGER_STAGE", "spi")]
    assert {p.target: p for p in N.resolve(L, clash + aprops)}[stage].name == "FORCE_TRIGGER_STAGE"   # analyst first, auto suffixed
    with pytest.raises(SystemExit):
        N.resolve(L, [N.Proposal("cell", reg, "DUP", "analyst"), N.Proposal("cell", stage, "DUP", "analyst")])


def test_board_named_net_keeps_name_and_is_reported():
    L, reg, stage = lift(5, 5)
    L.net_names["n99"] = ("XTAL_IN", "pins_tsv")
    aprops, rep = N.collect_analyst(L, AA.read_annotations(FIX))
    r = next(x for x in rep if x["name"] == "ADC_CLK_IN")
    assert r["status"] == "resolved" and "pad name" in r["note"]
    assert not any(p.target == "n99" for p in aprops)


RTL = """module aw2 (
    input wire clk
);
    reg FORCE_TRIGGER_REG = 1'b0;  // [analyst] force bit | replaced spi X  clk=n1
    reg [1:0] ctr = 0;  // [structure] counter  2-bit reg  clk=n1
    reg spec_reg_r7c7_0 = 1'b0;  // [llm] guess gpt-oss:20b: x  clk=n1
    reg PAD_CAP = 1'b0;  // [pads] captured pad  clk=n1
    reg spec_reg_r8c8_1 = 1'b0;  // clk=n1
endmodule
"""


def test_rtl_metric_counts_by_declaration_tag():
    m = RN.classify(RTL)
    assert m == dict(total=6, meaning_bearing=2, by_source_analyst=1, by_source_board=0, by_source_spi=0, by_source_pads=1, by_source_derived=0, by_source_clock=0, by_source_prim=0,
                     structure=2, llm=1, positional=1)


def test_analyst_replaces_board_net_name_and_records_it():
    L, reg, stage = lift(5, 5)
    L.net_names["n10"] = ("TRIG_MODE_HF_q", "fpga_nets_tsv")
    L.net_names["n99"] = ("XTAL_IN", "pins_tsv")
    props = [N.Proposal("net", "n10", "TRIG_FORCE_q", "analyst"), N.Proposal("net", "n10", "SPI_NAME", "spi"),
             N.Proposal("net", "n99", "NEW", "analyst"), N.Proposal("net", "n20", "STRUCT", "structure")]
    final = {p.target: p for p in N.resolve(L, props)}
    assert final["n10"].name == "TRIG_FORCE_q" and final["n10"].replaced == "board TRIG_MODE_HF_q"   # spi proposal never ranked above the board name
    assert "n99" not in final and final["n20"].name == "STRUCT"      # pad name never replaced


def test_naming_llm_is_comment_only_and_prefix_rules():
    import naming
    rows = {"net_names": [("n1", "TRIG_FORCE_q", "d | replaced spi A", "inferred", "name_cones:analyst"),
                          ("n2", "guess_q", "x", "speculative", "name_cones:llm"),
                          ("n3", "clk_est", None, "estimate", "auto_spatial"),
                          ("n4", "XTAL", None, "confirmed", "pins_tsv")],
            "name_anchors": [("c1", "analyst"), ("c2", "llm")],
            "cell_names": [("c1", "TRIG_FORCE", "d", "inferred"), ("c2", "guess", "x", "speculative"),
                           ("c3", "reg_r1c1[0]", None, "speculative")]}
    q = lambda sql: next(v for k, v in rows.items() if k in sql.split("FROM")[1])   # noqa: E731
    n = naming.load(q)
    assert n.net_ident == {"n1": "TRIG_FORCE_q", "n3": "spec_clk_est", "n4": "XTAL"}
    assert n.cell_ident == {"c1": "TRIG_FORCE", "c3": "spec_reg_r1c1[0]"}
    assert n.cell_note["c2"].startswith("[llm] guess") and n.net_note["n1"] == "[analyst] d | replaced spi A"
