"""Diamond fixed conns between a hard-IP cell pin and a CIB wire (EBR, EHXPLLJ, PLLREFCS) score
MATCH:fixed_cell_pin only when the lift holds the cell and its pin sits on the other end's net.
Needs the vendored Diamond corpus (gitignored; no Diamond run); skips without it. Issue #204."""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
TARGETS = os.environ.get("PLURIBUS_FUZZ_TARGETS", os.path.join(ROOT, "diamond-fuzz", "targets"))
OUT = os.path.join(ROOT, "corpus", "machxo2", "diamond-fuzz")


def _run(target):
    if not (os.path.exists(os.path.join(OUT, target, "oracle.json"))
            and os.path.exists(os.path.join(TARGETS, target, "impl1", "fuzz_impl1.bit"))):
        pytest.skip(f"{target}: oracle corpus unavailable")
    import machxo2_oracle_compare as M
    return M, M.compare_target(target, TARGETS, OUT)


def _detail(res, key):
    return {k: sum(v.values()) for k, v in res["pip_detail"].items() if k.startswith(key)}


def test_ebr_pins_match_with_lift_cell():
    _M, r = _run("dp8kc_x1")
    d = _detail(r, "MATCH:fixed_cell_pin")
    assert d["MATCH:fixed_cell_pin"] == 3        # JCLKA, JCLKB, JDOA0 -> JF0
    assert "ORACLE_ONLY:fixed_outside_lift_dsu" not in r["pip_detail"]


def test_ebr_pin_without_lift_net_stays_a_fault(monkeypatch):
    M, _ = _run("dp8kc_x1")
    real = M.cell_pin_index

    def no_nets(*a):
        idx, plls, refcs = real(*a)
        return {k: None for k in idx}, plls, refcs
    monkeypatch.setattr(M, "cell_pin_index", no_nets)
    r = M.compare_target("dp8kc_x1", TARGETS, OUT)
    assert sum(r["pip_detail"].get("ORACLE_ONLY:fixed_outside_lift_dsu", {}).values()) == 3
    assert "MATCH:fixed_cell_pin" not in r["pip_detail"]


def test_pll_pins_and_refcs_chain_match():
    _M, r = _run("ehxpllj_basic")                # CLKOP feedback, REFCLK0 chain
    assert "ORACLE_ONLY:fixed_outside_lift_dsu" not in r["pip_detail"]
    assert sum(r["pip_detail"]["MATCH:fixed_cell_pin"].values()) >= 6


def test_pll_internal_divider_feedback_matches_lifted_clkintfb_net():
    _M, r = _run("pll_clkop_trim_falling_d0")    # FEEDBK_PATH INT_DIVA, lifted CLKINTFB -> CLKFB net
    assert "ORACLE_ONLY:fixed_outside_lift_dsu" not in r["pip_detail"]
    assert {"CLKFB>CLKFB_PLL", "CLKINTFB_PLL>CLKINTFB"} <= set(r["pip_detail"]["MATCH:fixed_cell_pin"])


def test_pll_internal_divider_feedback_without_lifted_net_stays_a_fault(monkeypatch):
    M, _ = _run("pll_clkop_trim_falling_d0")
    real = M.cell_pin_index

    def no_fb(*a):
        idx, plls, refcs = real(*a)
        for p in plls.values():
            p["pins"].pop("CLKINTFB", None)
        return idx, plls, refcs
    monkeypatch.setattr(M, "cell_pin_index", no_fb)
    r = M.compare_target("pll_clkop_trim_falling_d0", TARGETS, OUT)
    assert set(r["pip_detail"]["ORACLE_ONLY:fixed_outside_lift_dsu"]) == {"CLKFB>CLKFB_PLL", "CLKINTFB_PLL>CLKINTFB"}
