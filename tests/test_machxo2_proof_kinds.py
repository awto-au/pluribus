"""Proof-kind registry (#233): evidence rows derive the oracle-verdict claims the scorer reads.  In-memory DB, no Diamond."""
import os
import sys

import pytest
from sqlalchemy import create_engine, insert, select

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import schema as S  # noqa: E402
from provenance import proof_kinds as PK  # noqa: E402
from provenance import tiers  # noqa: E402


def _ev(conn, kind, name, result, stable=True):
    return conn.execute(insert(S.evidence).values(
        kind=kind, family=PK.FAMILY, device=PK.DEVICE, name=name, source_ref="t:" + name, result=result,
        stable=stable, n_objects=0, commit="c")).inserted_primary_key[0]


@pytest.fixture
def conn():
    e = create_engine("sqlite://")
    S.metadata.create_all(e)
    with e.begin() as c:
        c.execute(insert(S.families).values(id=PK.FAMILY, **tiers.FAMILIES[PK.FAMILY]))
        yield c


def test_twin_rows_become_claims_and_unstable_rows_do_not(conn):
    cell = _ev(conn, "twin-identity", "a", {"pair": PK.PAIR["twin-cell"], "set": "s", "design": "d", "cell": "ECLKSYNCA",
                                            "pairs": [["n1", "n0"]], "n_cells": 1})
    _ev(conn, "twin-identity", "b", {"pair": PK.PAIR["twin-cell"], "set": "s", "design": "bad", "cell": "DCCA",
                                     "pairs": [["x", "y"]], "n_cells": 1}, stable=False)
    _ev(conn, "twin-identity", "t", {"pair": PK.PAIR["twin-tie"], "class": "EBR.CS", "claim": "CS tied 1 + CSDECODE 0b000",
                                     "build_a": "twins/tie/a", "build_b": "twins/tie/b"})
    _ev(conn, "twin-identity", "o", {"pair": PK.PAIR["twin-tie"], "class": "EBR.CE", "claim": "CE tied 0 == open",
                                     "build_a": "twins/tie/c", "build_b": "twins/tie/d"})
    _ev(conn, "twin-identity", "f", {"pair": "EFB attribute pair", "fields": ["EFB.EFB_UFM"]})
    n, u = PK.rebuild(conn, "c")
    assert u == len(PK.RULES)             # no corpus-sample rows: every rule is an unknown, none a claim
    rows = [(r.subject_key, r.meaning, r.tier, r.status) for r in conn.execute(select(S.claims))]
    assert n == len(rows) == 4
    v = PK.Verdicts([(k, m) for k, m, _t, _s in rows])
    assert v.fused_pairs("s", "d") == {frozenset(["n0", "n1"])} and v.fused_pairs("s", "bad") == frozenset()
    assert v.tie_folded("EBR.CS") and not v.tie_folded("EBR.CE")
    assert v.not_in_bitstream("EFB.EFB_UFM") and not v.not_in_bitstream("EFB.EFB_SPI")
    assert all(t == "measured" and s == "confirmed" for _k, _m, t, s in rows)
    assert conn.execute(select(S.claim_evidence.c.evidence_id)).scalar() is not None
    assert cell in {r[0] for r in conn.execute(select(S.claim_evidence.c.evidence_id))}


def test_rule_needs_sample_evidence_else_unknown_and_inactive(conn):
    _ev(conn, "corpus-sample", "pio-clamp-output-only", {"rule": "pio-clamp-output-only"})
    n, u = PK.rebuild(conn, "c")
    assert n == 1 and u == len(PK.RULES) - 1
    t, s, m = conn.execute(select(S.claims.c.tier, S.claims.c.status, S.claims.c.meaning)).one()
    assert (t, s) == ("statistical", "open")
    v = PK.Verdicts([("rule|pio-clamp-output-only", m)])
    assert v.rule("pio-clamp-output-only") == "NOT_IN_BITSTREAM" and v.rule("pio-drive-fixed") is None


def test_pair_rule_needs_proving_pair_evidence(conn):
    # pair rules (#239): a sample row alone is no claim; a rule-pair row counts only when result.proves
    _ev(conn, "corpus-sample", "pio-drive-fixed", {"rule": "pio-drive-fixed"})
    _ev(conn, "twin-identity", "p1", {"pair": PK.RULE_PAIR, "rule": "pio-drive-fixed", "proves": False})
    n, _u = PK.rebuild(conn, "c")
    assert n == 0
    _ev(conn, "twin-identity", "p2", {"pair": PK.RULE_PAIR, "rule": "pio-drive-fixed", "proves": True})
    n, _u = PK.rebuild(conn, "c")
    t, s, m = conn.execute(select(S.claims.c.tier, S.claims.c.status, S.claims.c.meaning)).one()
    assert n == 1 and (t, s) == ("measured", "confirmed")
    assert PK.Verdicts([("rule|pio-drive-fixed", m)]).rule("pio-drive-fixed") == "NOT_IN_BITSTREAM"


def test_rebuild_is_idempotent_and_fingerprint_tracks_rows(conn):
    _ev(conn, "twin-identity", "f", {"pair": "attribute pair", "fields": ["HIP.DQSDLL.FIN"]})
    PK.rebuild(conn, "c")
    first = sorted(tuple(r) for r in conn.execute(select(S.claims.c.subject_key, S.claims.c.tier)))
    PK.rebuild(conn, "c")
    assert first == sorted(tuple(r) for r in conn.execute(select(S.claims.c.subject_key, S.claims.c.tier)))
    a = PK.Verdicts([("field|X", {"proof_kind": "twin-attr", "field": "X"})]).fingerprint()
    b = PK.Verdicts([("field|Y", {"proof_kind": "twin-attr", "field": "Y"})]).fingerprint()
    assert a != b and a == PK.Verdicts([("field|X", {"proof_kind": "twin-attr", "field": "X"})]).fingerprint()


def test_closed_vocabulary_holds():
    assert {r[2] for r in PK.RULES.values()} <= set(tiers.TIERS)
    assert PK.SPACE in tiers.SPACES
