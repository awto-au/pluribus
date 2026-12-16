"""MachXO2 PIO.BANK_VCCIO NOT_IN_BITSTREAM proofs (#218): committed Diamond pair table drives the scorer.  No Diamond."""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import machxo2_oracle_fields as XF  # noqa: E402

PROOFS = os.path.join(ROOT, "tests", "baselines", "machxo2_bank_vccio_proofs.json")


def test_every_proof_row_is_a_whole_bitstream_identity():
    rows = json.load(open(PROOFS))["proofs"]
    assert {(r["edge"], r["dir"]) for r in rows if r["io_type"] == "LVCMOS33"} == {(e, d) for e in "LTR" for d in ("IN", "OUT", "BIDIR")}
    assert all(r["n_bytes_differ_after_header"] == 0 and r["config_identical"] for r in rows)


def test_scorer_lookup_by_edge_type_direction():
    assert XF.vccio_twin_proof("PIC_L0_VREF3", "LVCMOS33", "IN")["edge"] == "L"
    assert XF.vccio_twin_proof("PIC_T0", "LVDS25", "IN")["edge"] == "T"
    assert XF.vccio_twin_proof("PIC_R0", "LVCMOS33", "BIDIR")["edge"] == "R"
    assert XF.vccio_twin_proof("PIC_B0", "LVCMOS33", "IN") is None      # bottom bank tile encodes 2.5 vs 3.3
    assert XF.vccio_twin_proof("PIC_L0", "LVCMOS25", "IN") is None       # mismatched type: pad bits differ (F2B0)
    assert XF.vccio_twin_proof("PIC_L0", "PCI33", "OUT") is None         # no twin built
