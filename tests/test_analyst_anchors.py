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
    assert r["status"] == "resolved" and "board name" in r["note"]
    assert not any(p.target == "n99" for p in aprops)


RTL = """module aw2 (
    input wire clk
);
    reg spec_reg_r5c5_6 = 1'b0;  // spec_reg_r5c5[6]  clk=n1
    reg spec_reg_r6c8_7 = 1'b0;  // spec_reg_r6c8[7]  clk=n1
    reg spec_reg_r7c7_0 = 1'b0;  // spec_reg_r7c7[0]  clk=n1
    reg spec_reg_r8c8_1 = 1'b0;  // spec_reg_r8c8[1]  clk=n1
    wire lut_r5c5_Ak0;
    assign lut_r5c5_Ak0 = ~spec_reg_r5c5_6;
    always @(posedge clk) begin
        spec_reg_r6c8_7 <= lut_r5c5_Ak0;
    end
endmodule
"""


def test_rtl_names_rename_comment_metric():
    rows = [dict(anchor="ff_r5c5_A0", kind="cell", name="FORCE_TRIGGER_REG", source="analyst", conf="inferred",
                 detail="force bit | #248", alias="reg_r5c5[6]"),
            dict(anchor="ff_r6c8_B1", kind="cell", name="ctr_0", source="structure", conf="inferred", detail="", alias="reg_r6c8[7]"),
            dict(anchor="ff_r7c7_A0", kind="cell", name="guess", source="llm", conf="speculative", detail="llm: x", alias="reg_r7c7[0]"),
            dict(anchor="lut_r5c5_Ak0.F", kind="net", name="force_n", source="spi", conf="inferred", detail="", alias="")]
    rename, info, skipped = RN.build(RTL, rows)
    assert rename == {"spec_reg_r5c5_6": "FORCE_TRIGGER_REG", "spec_reg_r6c8_7": "ctr_0", "lut_r5c5_Ak0": "force_n"}
    out = RN.apply(RTL, rename, info)
    assert "assign force_n = ~FORCE_TRIGGER_REG;" in out and "ctr_0 <= force_n;" in out
    assert "// r5c5_6 [analyst] force bit | #248" in out                      # anchor comment + analyst desc
    assert "reg spec_reg_r7c7_0 = 1'b0;  // r7c7_0 [llm] guess: llm: x" in out   # llm: comment only
    m = RN.classify(out, info, rename)
    assert m == dict(total=4, meaning_bearing=1, by_source_analyst=1, by_source_spi=0, by_source_pads=0,
                     structure=1, llm=1, positional=1)


def test_rtl_names_avoid_collisions_and_keywords():
    rows = [dict(anchor="ff_r5c5_A0", kind="cell", name="clk", source="spi", conf="inferred", detail="", alias="reg_r5c5[6]"),
            dict(anchor="ff_r6c8_B1", kind="cell", name="begin", source="spi", conf="inferred", detail="", alias="reg_r6c8[7]")]
    rename, _info, _ = RN.build(RTL, rows)
    assert rename["spec_reg_r5c5_6"] == "clk_r5c5_A0" and rename["spec_reg_r6c8_7"] == "begin_r6c8_B1"
