"""Twin-proof gating of the fused ECLKSYNCA/DCC net pair verdict (#216)."""
import json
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


def test_proof_table_rows_well_formed():
    rows = json.load(open(os.path.join(REPO, "tests", "baselines", "machxo2_cell_twin_proofs.json")))["proofs"]
    assert rows
    keys = [(r["set"], r["design"]) for r in rows]
    assert len(set(keys)) == len(keys)
    for r in rows:
        assert r["pairs"] and all(len(p) == 2 for p in r["pairs"]) and r["config_identical"] is True and r["date"]
    assert M.load_twin_proofs() == {(r["set"], r["design"]): frozenset(frozenset(p) for p in r["pairs"]) for r in rows}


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


def test_shape_rows_are_isolated_specimens_with_chains():
    rows = json.load(open(os.path.join(REPO, "tests", "baselines", "machxo2_cell_twin_proofs.json")))["proofs"]
    sh = [r for r in rows if r.get("shape_proof")]
    assert sh and all(r["set"] == "eclkiso" and r["n_cells"] == 1 and len(r["chains"]) == 1 for r in sh)
    assert M.load_shape_proofs() == frozenset((c["eclksync"], c["src"], c["pad"], c["clkdiv"], c["stop"]) for r in sh for c in r["chains"])
