"""Twin-proof gating of the fused ECLKSYNCA/DCC net pair verdict (#216)."""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "scripts"))
import machxo2_oracle_compare as M  # noqa: E402

PROOFS = {("coverage8", "d1"): frozenset([frozenset(["e0", "ec_c"])]),
          ("coverage10", "two"): frozenset([frozenset(["e0", "ec0"]), frozenset(["e1", "ec1"])])}


def v(set_name="coverage8", target="d1", net="e0", merged=("ec_c",), roots=1, verdict="MISMATCH"):
    return M.twin_proven_verdict(verdict, set_name, target, net, list(merged), roots, PROOFS)


def test_proven_pair_is_undecidable():
    assert v() == "UNDECIDABLE"
    assert v(net="ec_c", merged=("e0",)) == "UNDECIDABLE"


def test_two_cell_design_pairs_are_independent():
    assert v("coverage10", "two", "e1", ("ec1",)) == "UNDECIDABLE"
    assert v("coverage10", "two", "e0", ("ec1",)) == "MISMATCH"
    assert v("coverage10", "two", "e0", ("ec0", "e1")) == "MISMATCH"


def test_no_proof_row_stays_mismatch():
    assert v(target="d2") == "MISMATCH"
    assert v(set_name="coverage6") == "MISMATCH"


def test_extra_or_split_stays_mismatch():
    assert v(merged=("ec_c", "x")) == "MISMATCH"
    assert v(roots=2) == "MISMATCH"
    assert v(net="other") == "MISMATCH"


def test_other_verdicts_untouched():
    assert v(verdict="MATCH") == "MATCH"
    assert v(verdict="LIFT_MISSING") == "LIFT_MISSING"


def test_net_fuse_claims_well_formed(oracle_verdicts):
    assert oracle_verdicts.fused
    for (st, design), pairs in oracle_verdicts.fused.items():
        assert pairs and all(len(p) == 2 for p in pairs), (st, design)
    assert ("coverage10", "clkm_13_osch_pad_cdiv_pll") in oracle_verdicts.fused


def _oracle(site="TECLKSYNC1", src="JECLKCIB1", pad="12", cd="TCLKDIV1", stop="STOP=0", ni="ec0_c", no="eo0"):
    return {"comps": [
        {"type": "PIO", "name": "ec0", "site": pad, "pins": {"PADDI": ni}, "config": ""},
        {"type": "ECLKSYNC", "name": "ue0", "site": site, "pins": {"ECLKI": ni, "ECLKO": no}, "config": f"MODE:ECLKSYNCA ECLKSYNCA::::{stop}"},
        {"type": "CLKDIV", "name": "uc0", "site": cd, "pins": {"CLKI": no}, "config": ""}],
        "nets": [{"name": ni, "arcs": [["R1C13_" + src, "R1C13_ECLKI1"]]}, {"name": no, "arcs": []}]}


SHAPES = frozenset([("TECLKSYNC1", "JECLKCIB1", "12", "TCLKDIV1", 0)])


def test_shape_proof_needs_exact_footprint():
    assert M.eclk_proofs(_oracle(), "s", "d", {}, SHAPES)["ue0"]
    for kw in ({"site": "TECLKSYNC0"}, {"src": "JECLKCIB0"}, {"pad": "20"}, {"cd": "TCLKDIV0"}):
        assert M.eclk_proofs(_oracle(**kw), "s", "d", {}, SHAPES)["ue0"] is None, kw


def test_shape_proof_stop1_or_non_pad_source_is_not_a_chain():
    assert "ue0" not in M.eclk_proofs(_oracle(stop="STOP=1"), "s", "d", {}, SHAPES)
    o = _oracle()
    o["comps"][0]["pins"] = {"PADDI": "other"}
    assert "ue0" not in M.eclk_proofs(o, "s", "d", {}, SHAPES)


def test_design_row_proves_its_pair_without_shape():
    rows = {("s", "d"): frozenset([frozenset(["ec0_c", "eo0"])])}
    assert M.eclk_proofs(_oracle(), "s", "d", rows, frozenset())["ue0"]
    assert M.eclk_proofs(_oracle(), "s", "other", rows, frozenset())["ue0"] is None


def test_shape_claims_are_isolated_chains(oracle_verdicts):
    assert oracle_verdicts.shapes and all(len(k) == 5 and k[4] == 0 for k in oracle_verdicts.shapes)


def test_pcx_te1_pad63_shape_is_proven(oracle_verdicts):
    """coverage11 pcx_30_3/pcx_36_3 chain 1: isolated eclkiso_TE1_pad63 twin proves the footprint (#216)."""
    assert ("TECLKSYNC1", "JECLKCIB1", "63", "TCLKDIV1", 0) in oracle_verdicts.shapes
