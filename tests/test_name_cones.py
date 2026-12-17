"""Generic parts of scripts/name_cones.py (#245): collectors, resolution, anchors, aliases.  Synthetic lift, no DB."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import name_cones as N  # noqa: E402
import net_anchor  # noqa: E402


def ff(cell, d, q, ce="1'b1", clk="nclk"):
    return cell, {"clk": clk, "ce": ce, "d": d, "q": q}


def lift(**kw):
    L = N.Lift()
    L.ffs = dict([ff("ff_r5c6_A0", "n1", "n10"), ff("ff_r5c6_A1", "n2", "n11"), ff("ff_r2c2_B0", "n3", "n12")])
    L.luts = {"lut_r1c1_Ak0": {"z": "n20", "fn": "BUF(a)", "ins": ["n50", None, None, None]},
              "lut_r9c9_Bk0": {"z": "n21", "fn": "AND(a,b)", "ins": ["n10", "n11", None, None]}}
    L.cell_names = {"ff_r5c6_A0": "reg_r5c6[0]", "ff_r5c6_A1": "reg_r5c6[1]", "ff_r2c2_B0": "reg_r2c2[0]"}
    L.net_names = {"n50": ("ADC_D0", "pins_tsv"), "n10": ("reg_r5c6_q[0]", "auto_spatial")}
    for k, v in kw.items():
        setattr(L, k, v)
    return L.index()


def spi_row(ffs, ce=None):
    e = {"kind": "ff_level", "ffs": ffs, "value": "bit"}
    if ce:
        e["ce"] = ce
    return {"bank": "WRITE", "address": 2, "name": "CTRL", "expect": [],
            "bit_fields": [{"bit": 0, "name": "MODE", "expect": [e]}]}


def test_old_key_and_ident():
    assert N.old_key("reg_r5c6[5]") == "reg_r5c6_5"
    assert N.old_key("spec_reg_r5c6_5") == "reg_r5c6_5"
    assert N.ident("a b[3]") == "a_b_3"


def test_spi_names_ffs_and_ce_lut():
    L = lift(spi=[spi_row({"0": "reg_r5c6_0", "1": "reg_r5c6_1"}, ce="lut_r9c9_Bk0")])
    got = {(p.kind, p.target): p.name for p in N.collect_spi(L)}
    assert got[("cell", "ff_r5c6_A0")] == "CTRL_MODE_0"
    assert got[("net", "n11")] == "CTRL_MODE_1_q"
    assert got[("net", "n21")] == "CTRL_WR_EN"


def test_spi_single_ff_drops_bit_suffix_and_unknown_ff_skipped():
    L = lift(spi=[spi_row({"0": "reg_r2c2_0"}), spi_row({"0": "reg_nosuch_0"})])
    assert [p.name for p in N.collect_spi(L) if p.kind == "cell"] == ["CTRL_MODE"]


def test_spi_resolves_through_previous_alias():
    L = lift(spi=[spi_row({"0": "reg_r9c9_3"})], aliases={"reg_r9c9_3": "ff_r5c6_A1"})
    assert [p.target for p in N.collect_spi(L) if p.kind == "cell"] == ["ff_r5c6_A1"]


def test_pads_propagate_through_buf_to_capture_ff():
    L = lift(pads=[{"pin": 7, "label": "ADC_D0", "direction": "in", "net_in": "n50", "net_out": None}],
             ffs=dict([ff("ff_r3c3_A0", "n20", "n30")]))
    got = {(p.kind, p.target): p.name for p in N.collect_pads(L)}
    assert got[("net", "n20")] == "ADC_D0_buf"
    assert got[("cell", "ff_r3c3_A0")] == "ADC_D0_cap"
    assert got[("net", "n30")] == "ADC_D0_cap_q"


def test_pads_output_driver_and_oddr():
    pins = {"D0": {"net": "n77"}, "D1": {"net": "1'b0"}, "RST": {"net": "n78"}, "Q": {"pad_pin": 9}}
    L = lift(pads=[{"pin": 9, "label": "ADC_ENC", "direction": "out", "net_in": None, "net_out": "n10"}],
             hard_ip=[{"name": "R0C8_IOLOGICB", "prim": "ODDRXE", "pins": json.dumps(pins)}])
    got = {(p.kind, p.target): p.name for p in N.collect_pads(L)}
    assert got[("cell", "ff_r5c6_A0")] == "ADC_ENC_drv"
    assert got[("net", "n77")] == "ADC_ENC_ddr_d0" and got[("net", "n78")] == "ADC_ENC_ddr_rst"
    assert ("net", "1'b0") not in got


def test_structure_cdc_and_counter():
    ccu = {"CIN": {"net": None}, "A0": {"net": "n10"}, "A1": {"net": "n11"}, "S0": {"net": "n1"}, "S1": {"net": "n2"},
           "COUT": {"net": "nc"}}
    ccu2 = {"CIN": {"net": "nc"}, "A0": {"net": "n12"}, "A1": {"net": None}, "S0": {"net": "n3"}, "S1": {"net": None},
            "COUT": {"net": None}}
    L = lift(hard_ip=[{"name": "r4c4_A_CCU2", "prim": "CCU2D", "pins": ccu},
                      {"name": "r4c4_B_CCU2", "prim": "CCU2D", "pins": ccu2}],
             cdc=[{"src_ff": "ff_r2c2_B0", "stage1_ff": "ff_r5c6_A0", "stage2_ff": "ff_r5c6_A1"}])
    got = {(p.kind, p.target): p.name for p in N.collect_structure(L)}
    assert got[("cell", "ff_r5c6_A0")].startswith("ctr_r4c4_A_")       # counter name wins over CDC later by priority tie
    assert any(n.endswith("_sync2") for (k, t), n in got.items() if t == "ff_r5c6_A1") or got[("cell", "ff_r5c6_A1")].startswith("ctr_")
    assert sum(1 for (k, t) in got if k == "cell" and got[(k, t)].startswith("ctr_")) == 3


def test_resolve_priority_board_never_replaced_and_unique():
    L = lift()
    props = [N.Proposal("net", "n50", "X", "spi"),                 # board-named net: skipped
             N.Proposal("cell", "ff_r5c6_A0", "same", "llm"),
             N.Proposal("cell", "ff_r5c6_A0", "winner", "spi"),    # higher priority replaces
             N.Proposal("cell", "ff_r5c6_A1", "winner", "pads")]   # name taken: suffixed with the cell tail
    out = {(p.kind, p.target): p.name for p in N.resolve(L, props)}
    assert ("net", "n50") not in out
    assert out[("cell", "ff_r5c6_A0")] == "winner"
    assert out[("cell", "ff_r5c6_A1")] == "winner_r5c6_A1"


def test_anchors_round_trip_through_loader_resolver():
    L = lift(pads=[{"pin": 7, "label": "P", "direction": "in", "net_in": "n50", "net_out": None}])
    pins = {"n50": 7}
    assert N.net_anchor_for(L, "n10", pins, {}) == "ff_r5c6_A0.Q"
    assert N.net_anchor_for(L, "n21", pins, {}) == "lut_r9c9_Bk0.F"
    assert N.net_anchor_for(L, "n50", pins, {}) == "pin:7"
    for net in ("n10", "n21", "n50"):
        assert N.check_anchor(L, N.net_anchor_for(L, net, pins, {}), net, pins)
    assert net_anchor.parse_anchor("dpram_r2c11_d2k0.F") == ("cellpin", "dpram_r2c11_d2k0", "F")


def test_llm_cache_read_and_group_names(tmp_path):
    cache = tmp_path / "c.tsv"
    cache.write_text("# hdr\nr5c6\tshift_a\tmodelx\tsome role\n")
    L = lift()
    props = N.collect_llm(L, claimed=set(), cache_path=str(cache), run_llm=False, model="m")
    names = {p.target: p.name for p in props if p.kind == "cell"}
    assert names == {"ff_r5c6_A0": "shift_a_r5c6_A0", "ff_r5c6_A1": "shift_a_r5c6_A1"}
    assert all(p.source == "llm" for p in props)


def test_spi_reg_check_alias_lookup():
    import spi_reg_check as c
    c.ALIASES.clear()
    c.ALIASES["reg_r5c6_5"] = [("CTRL_MODE_5", "ff_r5c6_C1")]
    rtl = "    reg spec_CTRL_MODE_5 = 1'b0;\n"
    assert c.resolve_ff("reg_r5c6_5", rtl) == "spec_CTRL_MODE_5"
    assert c.resolve_ff("reg_r5c6_4", rtl) is None
    c.ALIASES.clear()


def test_ebr_names_follow_pin_role_not_routing_wire():
    pins = [dict(block="R6C1", pin="ADA3", dir="in", net="n_addr"), dict(block="R6C1", pin="DIA2", dir="in", net="n_wd"),
            dict(block="R6C1", pin="DOA4", dir="out", net="n_rd"), dict(block="R6C1", pin="CEA", dir="in", net="n_ce"),
            dict(block="R6C4", pin="ADA3", dir="in", net="n_rd")]       # read data also fed on as an address elsewhere
    L = lift(ebr_pins=pins, ebr_buses=[dict(block="R6C1", bus_role="read_data", bit_index=3, port="JB3", net="n_addr")])
    got = {p.target: p.name for p in N.collect_structure(L) if p.name.startswith("ebr_")}
    assert got == {"n_addr": "ebr_r6c1_addr_3", "n_wd": "ebr_r6c1_write_data_2", "n_rd": "ebr_r6c1_read_data_4"}
