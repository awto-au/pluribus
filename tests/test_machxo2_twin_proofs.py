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
