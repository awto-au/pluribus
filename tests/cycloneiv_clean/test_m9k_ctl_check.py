"""scripts/cycloneiv_clean_m9k_ctl_check.py parsers, rules and verdicts on synthetic snippets / decode dicts (no Quartus / corpus / bitstream needed)."""
import os
import sys

import numpy as np

from conftest import REPO

sys.path.insert(0, os.path.join(REPO, "scripts"))
import cycloneiv_clean_m9k_ctl_check as C  # noqa: E402

VO = """// Location: M9K_X23_Y40_N0
cycloneiv_ram_block \\ram|auto_generated|ram_block1a0 (
\t.portawe(\\wea~input_o ),
\t.portare(!\\rea~input_o ),
\t.portaaddrstall(!\\sta~_wirecell_combout ),
\t.clk0(\\clk~inputclkctrl_outclk ),
\t.ena0(\\ce0~input_o ),
\t.ena1(vcc),
\t.clr0(\\ac0~inputclkctrl_outclk ),
\t.clr1(gnd),
\t.portadataout(\\bus ));
// synopsys translate_off
defparam \\ram|auto_generated|ram_block1a0 .operation_mode = "single_port";
defparam \\ram|auto_generated|ram_block1a0 .port_a_data_out_clear = "clear0";
// Location: M9K_X65_Y7_N0
cycloneiv_ram_block ram(
\t.portare(vcc),
\t.clr0(gnd),
\t.portadataout(bus));
defparam ram.operation_mode = "rom";
"""

RCF = """signal_name = ac0~inputclkctrl {
\tBLK_CLK_BUF:X23Y40S0I5;
\tdest = ( altsyncram:ram|altsyncram_cup2:auto_generated|q_a[0], CLR0 );
}
signal_name = ce0~input {
\tLOCAL_INTERCONNECT:X23Y40S0I19;
\tM4K_LEFT_CONTROL_INPUT:X23Y40S0I2;
\tdest = ( altsyncram:ram|altsyncram_cup2:auto_generated|q_a[0], ENA0 );
}
signal_name = sta~_wirecell {
\tC4:X23Y44S0I18;
\tLOCAL_INTERCONNECT:X23Y40S0I9;
\tdest = ( altsyncram:ram|altsyncram_cup2:auto_generated|q_a[0], PORTAADDRSTALL );
}
signal_name = rea~input {
\tlabel = Label_LOCAL_INTERCONNECT:X23Y40S0I51, LOCAL_INTERCONNECT:X23Y40S0I51;
\tM4K_LEFT_CONTROL_INPUT:X23Y40S0I10;
\tdest = ( altsyncram:ram|altsyncram_cup2:auto_generated|q_a[0], PORTARE );
}
"""


def test_parse_vo_ports_and_params():
    r = C.parse_vo(VO)
    assert [(x["xy"], x["mode"]) for x in r] == [((23, 40), "single_port"), ((65, 7), "rom")]
    p = r[0]["ports"]
    assert p["clr0"] == "\\ac0~inputclkctrl_outclk" and p["clr1"] == "gnd" and p["portare"] == "!\\rea~input_o"
    assert p["portaaddrstall"] == "!\\sta~_wirecell_combout" and p["ena1"] == "vcc"
    assert p["portadataout"] == "\\bus"                  # last port line has no trailing comma
    assert r[0]["params"]["port_a_data_out_clear"] == "clear0"
    assert r[1]["ports"]["portare"] == "vcc" and r[1]["params"]["operation_mode"] == "rom"      # `defparam ram.operation_mode` without a space


def test_parse_rcf_pins():
    assert C.parse_rcf(RCF) == {
        (23, 40, "clr0"): dict(ctl=None, li=None, blk=5),
        (23, 40, "ena0"): dict(ctl=2, li=19, blk=None),
        (23, 40, "portaaddrstall"): dict(ctl=None, li=9, blk=None),
        (23, 40, "portare"): dict(ctl=10, li=51, blk=None)}      # LI index read from the `label = ..., LOCAL_INTERCONNECT:..` line


def test_classes_and_verdicts():
    assert [C.classify_gt(e) for e in ("gnd", "vcc", "!\\a~input_o", "~x", "stim0[1]")] == ["gnd", "vcc", "inv", "inv", "routed"]
    assert C.verdict("inv", "inv") == "matched"
    assert C.verdict("routed", "gnd") == "missing"
    assert C.verdict("inv", None) == "missing"
    assert C.verdict("gnd", "routed") == "extra"
    assert C.verdict("gnd", "vcc") == "wrong"
    assert C.verdict("routed", "inv") == "wrong"


def test_scored_pins_by_mode():
    assert [p for _c, p, _k in C.scored_pins("re", "single_port")] == ["portare"]
    assert [p for _c, p, _k in C.scored_pins("re", "dual_port")] == ["portbre"]
    assert [p for _c, p, _k in C.scored_pins("st", "bidir_dual_port")] == ["portaaddrstall", "portbaddrstall"]
    assert [p for _c, p, _k in C.scored_pins("clr", "rom")] == ["clr0", "clr1"] and C.scored_pins("re", "rom") == []
    assert len(C.scored_pins("ce", "single_port")) == 4


def test_code_of_and_source():
    assert C.code_of(np.array([0, 1, 0, 0, 0, 0, 0, 1])) == 130
    maps = {("RAM_CLEAR_FAST_MUX", 0): {0: 6, 1: 7, 2: 18, 130: 17}}
    pia = np.full((1, 12), -1)
    pia[0, 7] = 51
    mk = dict(ctl={("RAM_CLEAR_FAST_MUX", 0): np.array([[1, 0, 0, 0, 0, 0, 0, 0]])}, pia_all=pia)
    assert C.source(maps, mk, 0, "RAM_CLEAR_FAST_MUX", 0) == ("pia", 7, 51)
    mk["ctl"][("RAM_CLEAR_FAST_MUX", 0)] = np.array([[0, 1, 0, 0, 0, 0, 0, 1]])
    assert C.source(maps, mk, 0, "RAM_CLEAR_FAST_MUX", 0) == ("blk", 5, None)
    mk["ctl"][("RAM_CLEAR_FAST_MUX", 0)] = np.array([[0, 1, 0, 0, 0, 0, 0, 0]])
    assert C.source(maps, mk, 0, "RAM_CLEAR_FAST_MUX", 0) == ("none", None, None)
    mk["ctl"][("RAM_CLEAR_FAST_MUX", 0)] = np.array([[1, 1, 1, 1, 1, 1, 1, 1]])
    assert C.source(maps, mk, 0, "RAM_CLEAR_FAST_MUX", 0)[0] == "unknown"      # a code outside the asmdb map is not guessed


def _mk(**kw):
    ctl = {}
    for g, gi in (("RAM_CLEAR_FAST_MUX", 0), ("RAM_CLEAR_FAST_MUX", 1), ("RAM_RE_FAST_MUX", 0), ("RAM_RE_FAST_MUX", 1)):
        ctl[(g, gi)] = np.array([[0, 1, 0, 0, 0, 0, 0, 0]])
    for g, gi in (("RAM_CLEAR_INVERT", 0), ("RAM_CLEAR_INVERT", 1), ("RAM_READ_ENABLE_INVERT", 0), ("RAM_READ_ENABLE_INVERT", 1), ("RAM_CE_INVERT", 0),
                  ("RAM_CE_FAST_MUX", 0), ("RAM_USE_CLR_DATA_OUT", -1), ("RAM_USE_CLR_DATA_OUT_B", -1), ("RAM_USE_CLR_READ_ADDRESS_B", -1),
                  ("RAM_SELECT_CLR_DATA_OUT", -1), ("RAM_SELECT_CLR_DATA_OUT_B", -1), ("RAM_SELECT_CLR_READ_ADDRESS_B", -1)):
        ctl[(g, gi)] = np.array([[0]])
    for g in ("RAM_CE_SELECT_INPUT", "RAM_CE_SELECT_CORE", "RAM_CE_SELECT_INPUT_B", "RAM_CE_SELECT_CORE_B"):
        ctl[(g, -1)] = np.array([[0, 0]])
    ctl.update(kw)
    return dict(ctl=ctl, pia_all=np.full((1, 12), -1), ce_in=np.array([False]))


MAPS = {("RAM_CLEAR_FAST_MUX", 0): {0: 6, 1: 7, 2: 18}, ("RAM_CLEAR_FAST_MUX", 1): {0: 7, 1: 6, 2: 18},
        ("RAM_RE_FAST_MUX", 0): {0: 10, 1: 8, 2: 18}, ("RAM_RE_FAST_MUX", 1): {0: 8, 1: 10, 2: 18}}


def test_rule_clr_constants_follow_usage():
    mk = _mk()
    assert C.rule_clr(MAPS, mk, 0, 0)[0] == "gnd"                  # unused line, nothing selected
    mk["ctl"][("RAM_USE_CLR_DATA_OUT", -1)] = np.array([[1]])     # output uses line 0 but the mux selects no source
    assert C.rule_clr(MAPS, mk, 0, 0)[0] == "vcc" and C.rule_clr(MAPS, mk, 0, 1)[0] == "gnd"
    mk["ctl"][("RAM_USE_CLR_DATA_OUT", -1)] = np.array([[0]])
    mk["ctl"][("RAM_USE_CLR_READ_ADDRESS_B", -1)] = np.array([[1]])
    mk["ctl"][("RAM_SELECT_CLR_READ_ADDRESS_B", -1)] = np.array([[1]])
    assert C.rule_clr(MAPS, mk, 0, 1)[0] == "vcc"                  # address clear selects line 1


def test_rule_clr_routed_and_inverted():
    mk = _mk()
    mk["pia_all"][0, 7] = 51
    mk["ctl"][("RAM_CLEAR_FAST_MUX", 0)] = np.array([[1, 0, 0, 0, 0, 0, 0, 0]])
    assert C.rule_clr(MAPS, mk, 0, 0) == ("routed", ("pia", 7, 51))
    mk["ctl"][("RAM_CLEAR_INVERT", 0)] = np.array([[1]])
    assert C.rule_clr(MAPS, mk, 0, 0)[0] == "inv"


def test_rule_re_constant_is_gnd_iff_invert():
    mk = _mk()
    assert C.rule_re(MAPS, mk, 0, 0)[0] == "vcc"
    mk["ctl"][("RAM_READ_ENABLE_INVERT", 0)] = np.array([[1]])
    assert C.rule_re(MAPS, mk, 0, 0)[0] == "gnd"
    mk["pia_all"][0, 10] = 53
    mk["ctl"][("RAM_RE_FAST_MUX", 0)] = np.array([[0, 0, 0, 0, 0, 0, 0, 0]])
    assert C.rule_re(MAPS, mk, 0, 0) == ("inv", ("pia", 10, 53))


def test_ce_rule_and_cur_differ_only_on_unrouted_selected_enable():
    mk = _mk()
    assert C.ena_used(mk["ctl"], 0, 0) is False and C.rule_ce(mk, 0, 0)[0] == "vcc"
    mk["ctl"][("RAM_CE_SELECT_INPUT", -1)] = np.array([[1, 0]])
    mk["ctl"][("RAM_CE_INVERT", 0)] = np.array([[1]])
    mk["ce_in"] = np.array([True])
    assert C.rule_ce(mk, 0, 0)[0] == "gnd"                         # specimen ena0 = 1'b0: selected, no line, invert 1
    assert C.cur_ce(mk, 0, 0, "single") == "vcc"                   # emit.py: `!1'b0`, always enabled
    mk["ctl"][("RAM_CE_INVERT", 0)] = np.array([[0]])
    assert C.rule_ce(mk, 0, 0)[0] == "vcc" and C.cur_ce(mk, 0, 0, "single") == "gnd"
    mk["ctl"][("RAM_CE_SELECT_INPUT_B", -1)] = np.array([[0, 1]])
    assert C.ena_used(mk["ctl"], 0, 3) and not C.ena_used(mk["ctl"], 0, 1) and not C.ena_used(mk["ctl"], 0, 2)
    assert C.cur_ce(mk, 0, 3, "single") == "vcc"                   # single-port path only reads ENA0


def test_line_verdict():
    assert C.line_verdict(dict(ctl=10, li=51, blk=None), ("pia", 10, 51)) == "matched"
    assert C.line_verdict(dict(ctl=8, li=51, blk=None), ("pia", 10, 51)) == "wrong"
    assert C.line_verdict(dict(ctl=None, li=None, blk=5), ("blk", 5, None)) == "matched"
    assert C.line_verdict(dict(ctl=None, li=None, blk=5), ("pia", 7, 51)) == "wrong"
    assert C.line_verdict(dict(ctl=None, li=9, blk=None), ("li", None, 9)) == "matched"
    assert C.line_verdict(dict(ctl=None, li=9, blk=None), ("li", None, -1)) == "missing"
    assert C.line_verdict(dict(ctl=7, li=51, blk=None), ("none", None, None)) == "missing"
