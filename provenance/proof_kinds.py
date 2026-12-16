"""MachXO2 proof-kind registry: evidence rows -> claims(space='oracle-verdict'); the scorer reads claims only (#233).

Every relabel the Diamond-oracle scorer applies (UNDECIDABLE / NOT_IN_BITSTREAM / BIT_IDENTICAL, forced MATCH)
is one claim whose evidence rows are in the family DB. Claims are DERIVED: `rebuild()` regenerates all of them from
evidence (twin-identity, bit-group, corpus-sample) plus RULES below; nothing else holds a proof.

Kind          evidence (result.pair)                        claim subject_key
twin-cell     twin-identity "cell vs twin ..."              net-fuse|<set>/<design> ; eclk-shape|<site>|<src>|<pad>|<clkdiv>|<stop>
twin-tie      twin-identity "tie twin"                      tie|<class>|<a>|<b>
twin-attr     twin-identity "attribute pair"                field|<Class.field>
bank-vccio    twin-identity "bank VCCIO 2.5 vs 3.3"         vccio|<tile prefix>|<io_type>|<dir>
pio-identity  bit-group (raw pad CRAM bits)                 pio|<tile type>|<letter>|<pad bits>|<bank VCCIO bits>  (tier statistical: pad bits only, no whole-bitstream twin)
rule          corpus-sample (scorer-fired designs)          rule|<id>   (no sample = unknown, rule inactive)
lut-default   corpus-sample "lut-init-default" (#243)        lut-init|SLICE.K.INIT|absent  (no INIT word in the decoded config = Diamond INIT 0xFFFF; sample-backed, statistical)
words-override corpus-sample "delaye-s-tile-words" (#244)   words|<tile type>|<word>  (db_overrides `words` bit order == Diamond value on one-hot specimens; delaye1)
rule (pair)   twin-identity "rule pair", result.proves        rule|<id>   (RULES pair != None: only pair evidence makes the claim; no proving pair = unknown, rule inactive)
Tiers: twin proofs and pair-backed rules 'measured' (two Diamond builds, status confirmed); sample-backed rules and pio-identity 'statistical' /
'pattern-predicted', status open (no one-knob pair; the closed tier vocabulary has no 'sampled': that is a coverage name for verified-by-sampling patterns).
Pair rules (#239): pair "identical" = the two builds differ only in the knob and their bits are identical -> verdict NOT_IN_BITSTREAM;
pair "encoded" = the bits differ and our decode reports the knob's value on both builds -> verdict MATCH (the field is encoded and decoded).
scripts/machxo2_rule_pairs.py computes result.proves from the pair; a rule with no pair-evidence has no claim and the scorer emits the plain verdict.
"""
import hashlib
import json
import threading

from sqlalchemy import delete, func, insert, select

import db
import schema as S
from provenance import feedback as F
from provenance import scopes as SC
from provenance import tiers as T

SPACE = "oracle-verdict"
FAMILY, DEVICE = "machxo2", "LCMXO2-1200"
LIVE = ("confirmed", "open", "oracle-verified", "verified-by-sampling")     # statuses the scorer honours (refuted/superseded/suspect are not)
RULE_PAIR = "rule pair"
PAIR = {"twin-cell": "cell vs twin (cells replaced by assign)", "twin-tie": "tie twin",
        "bank-vccio": "bank VCCIO 2.5 vs 3.3"}
ATTR_PAIRS = ("EFB attribute pair", "attribute pair")

# id -> (field, verdict the scorer emits, tier, premise, pair).  Verdict is data the scorer reads, not hardcoded there.
# pair: None = backed by corpus-sample rows (statistical); "identical" / "encoded" = backed only by proving "rule pair" evidence (#239).
RULES = {
    "pio-drive-fixed": ("PIO.DRIVE", "NOT_IN_BITSTREAM", "measured",
                        "Diamond reports a fixed DRIVE (HSTL18_I/SSTL18_I 8, PCI33 24) whatever the LPF DRIVE; LPF DRIVE 4 vs 16 builds are bit-identical", "identical"),
    "pio-drive-input-no-oe": ("PIO.DRIVE", "NOT_IN_BITSTREAM", "statistical",
                              "INPUT_* pad with output enable clear: Diamond BIDIR with tri-state high carries no drive bits", None),
    "pio-opendrain-off": ("PIO.OPENDRAIN", "MATCH", "measured",
                          "output or bidir pad: OPENDRAIN ON vs OFF builds differ in bits and ON decodes ON; OFF is the absence of an ON code", "encoded"),
    "pio-opendrain-input": ("PIO.OPENDRAIN", "NOT_IN_BITSTREAM", "measured",
                            "input pad: OPENDRAIN ON vs OFF builds are bit-identical and Diamond reports OFF either way", "identical"),
    "pio-clamp-output-only": ("PIO.CLAMP", "NOT_IN_BITSTREAM", "statistical",
                              "output-only pad: CLAMP ON/PCI leaves the CLAMP bit clear", None),
    "pio-iotype-failsafe": ("PIO.IO_TYPE", "NOT_IN_BITSTREAM", "statistical",
                            "hard-IP-owned pad (FAILSAFE_RCV only): no standard bits", None),
    "pio-dir-persistent": ("PIO.dir", "NOT_IN_BITSTREAM", "statistical",
                           "sysCONFIG-owned pad (PERSISTENT=ON, no IO_TYPE): no PIO standard bits", None),
    "pio-odmux-persistent": ("PIO.ODMUX", "NOT_IN_BITSTREAM", "statistical",
                             "sysCONFIG-owned pad without standard bits", None),
    "hip-jtag-tie-unrouted": ("HIP.JTAG.tie", "NOT_IN_BITSTREAM", "measured",
                              "JTDO1/2 tied 0 vs open: bit-identical builds; the tie 0 is an unconnected pin, not a bitstream value", "identical"),
    "clkprim-tsall-tied0": ("HIP.TSALL.present", "UNDECIDABLE", "statistical",
                            "TSALL tied 0: TSALL.MODE stays NONE (F5B10 clear), same bits as no cell", None),
    "clkprim-dcc-ce1": ("HIP.DCC.present", "UNDECIDABLE", "statistical",
                        "DCCA CE=1: DCC<n>.MODE stays NONE, same bits as a promoted global clock with no cell", None),
    "clkprim-eclksync-bridge-stop0": ("HIP.ECLKSYNC.present", "UNDECIDABLE", "statistical",
                                      "ECLKSYNCA fed by ECLKBRIDGECS, STOP=0: no MODE bit, no ECLKI mux arc; ecs_sync == eclkbridgecs bit-for-bit", None),
}


def _ev(conn, kind):
    return list(conn.execute(select(S.evidence.c.id, S.evidence.c.name, S.evidence.c.stable, S.evidence.c.result)
                             .where(S.evidence.c.family == FAMILY, S.evidence.c.kind == kind).order_by(S.evidence.c.id)))


def _twin(conn, pairs):
    return [r for r in _ev(conn, "twin-identity") if r.stable and r.result.get("pair") in pairs]


def _key_chain(c):
    return "|".join(str(c[k]) for k in ("eclksync", "src", "pad", "clkdiv", "stop"))


def derive(conn):
    """-> [(proof_kind, subject_key, meaning, tier, [evidence ids])] from evidence rows; unknowns -> [(proof_kind, subject_key, note)]."""
    out, unk = {}, []

    def add(kind, key, meaning, tier, ev):
        if key in out:
            out[key][4].append(ev)
        else:
            out[key] = (kind, key, {"proof_kind": kind, **meaning}, tier, [ev])
    for r in _twin(conn, (PAIR["twin-cell"],)):
        x = r.result
        add("twin-cell", f"net-fuse|{x['set']}/{x['design']}",
            {"verdict": "UNDECIDABLE", "cell": x["cell"], "pairs": sorted(sorted(p) for p in x["pairs"]), "n_cells": x["n_cells"]},
            "measured", r.id)
        for c in x.get("chains", []) if x.get("shape_proof") else []:
            add("twin-cell", f"eclk-shape|{_key_chain(c)}", {"verdict": "UNDECIDABLE", "cell": x["cell"],
                "shape": {k: c[k] for k in ("eclksync", "src", "pad", "clkdiv", "stop")}}, "measured", r.id)
    for r in _twin(conn, (PAIR["twin-tie"],)):
        x = r.result
        a, b = x["build_a"].rsplit("/", 1)[-1], x["build_b"].rsplit("/", 1)[-1]
        add("twin-tie", f"tie|{x['class']}|{a}|{b}",
            {"verdict": "NOT_IN_BITSTREAM", "class": x["class"], "claim": x["claim"],
             "relabel": "tie-fold" if x["claim"].startswith("CS tied 1") else "tie-open"}, "measured", r.id)
    for r in _twin(conn, ATTR_PAIRS):
        for fld in r.result.get("fields", []):
            add("twin-attr", f"field|{fld}", {"verdict": "NOT_IN_BITSTREAM", "field": fld}, "measured", r.id)
    for r in _twin(conn, (PAIR["bank-vccio"],)):
        x = r.result
        pre = "PIC_" + x["edge"]
        add("bank-vccio", f"vccio|{pre}|{x['io_type']}|{x['dir']}",
            {"verdict": "NOT_IN_BITSTREAM", "field": "PIO.BANK_VCCIO", "tile_prefix": pre, "io_type": x["io_type"], "dir": x["dir"],
             "v2_5": x["build_a"].rsplit("/", 1)[-1], "v3_3": x["build_b"].rsplit("/", 1)[-1]}, "measured", r.id)
    for r in _ev(conn, "bit-group"):
        x = r.result
        add("pio-identity", x["subject_key"], {"verdict": "BIT_IDENTICAL", **{k: x[k] for k in (
            "tile_type", "letter", "pad_bits", "vccio_bits", "io_types", "dirs", "specimens")}, "scope": "pad bits only"},
            "statistical", r.id)
    samples, proofs = {}, {}
    for r in _ev(conn, "corpus-sample"):
        samples.setdefault(r.result["rule"], []).append(r.id)
    for r in _ev(conn, "twin-identity"):
        if r.result.get("pair") == RULE_PAIR and r.result.get("proves"):
            proofs.setdefault(r.result["rule"], []).append(r.id)
    for r in _ev(conn, "corpus-sample"):
        x = r.result
        if x.get("proof_kind") == "lut-init-default" and x["n_const1_absent"] and not x["n_const1_other"] and not x["n_const0_absent"]:
            add("lut-default", "lut-init|SLICE.K.INIT|absent",
                {"verdict": "MATCH", "field": "SLICE.K.INIT", "absent_word_value": "0xFFFF", "n_const1_absent": x["n_const1_absent"],
                 "n_const0_explicit": x["n_const0_explicit"], "n_designs": x["n_designs"]}, "statistical", r.id)
    for r in _ev(conn, "corpus-sample"):
        x = r.result
        if x.get("proof_kind") == "words-override" and x["n_ok"] == x["n_slots"]:
            for wk, by_val in x["words"].items():
                tt, fld = wk.split("|")
                add("words-override", f"words|{tt}|{fld}",
                    {"verdict": "MATCH", "tile_type": tt, "field": fld, "word_by_delay": by_val, "n_slots": x["n_slots"]}, "measured", r.id)
    for rid, (fld, verdict, tier, premise, pair) in RULES.items():
        evs = (proofs if pair else samples).get(rid)
        if evs:
            for ev in evs:
                add("rule", f"rule|{rid}", {"verdict": verdict, "rule": rid, "field": fld, "premise": premise}, tier, ev)
        else:
            unk.append(("rule", f"rule|{rid}", f"no {'proving rule-pair' if pair else 'corpus-sample'} evidence: {premise}"))
    return list(out.values()), unk


def rebuild(conn, commit):
    """Delete and re-create every oracle-verdict claim / scope / unknown from evidence (derived tables have no legacy)."""
    ids = [r[0] for r in conn.execute(select(S.claims.c.id).where(S.claims.c.family == FAMILY, S.claims.c.space == SPACE))]
    for t in (S.claim_events, S.claim_evidence):
        conn.execute(delete(t).where(t.c.claim_id.in_(ids)))
    conn.execute(delete(S.claims).where(S.claims.c.id.in_(ids)))
    conn.execute(delete(S.unknowns).where(S.unknowns.c.family == FAMILY, S.unknowns.c.space == SPACE))
    conn.execute(delete(S.scopes).where(S.scopes.c.family == FAMILY, S.scopes.c.space == SPACE))
    if not conn.execute(select(S.address_spaces.c.id).where(S.address_spaces.c.family == FAMILY,
                                                            S.address_spaces.c.space == SPACE)).fetchone():
        conn.execute(insert(S.address_spaces).values(family=FAMILY, space=SPACE, key_grammar=(
            "<proof kind>|<key>: net-fuse|set/design, eclk-shape|..., tie|class|a|b, field|Class.field, "
            "vccio|tile|io|dir, pio|tile|letter|bits, rule|id (provenance/proof_kinds.py)")))
    claims, unknowns = derive(conn)
    by_kind = {}
    for k, key, _m, _t, _e in claims:
        by_kind.setdefault(k, []).append(key)
    scope_of = {}
    for kind, keys in by_kind.items():
        d = {"keys": sorted(keys)}
        scope_of[kind] = conn.execute(insert(S.scopes).values(
            family=FAMILY, device=DEVICE, space=SPACE, kind="keys", definition=d, label=f"proof kind {kind}",
            scope_key=SC.canonical(SPACE, "keys", d), n_objects=len(keys))).inserted_primary_key[0]
    for kind, key, meaning, tier, evs in claims:
        cid = conn.execute(insert(S.claims).values(
            family=FAMILY, device=DEVICE, space=SPACE, subject_key=key, scope_id=scope_of[kind], meaning=meaning,
            tier=T.check(tier, T.TIERS, "tier"), status="confirmed" if tier == "measured" else "open", n_objects=1, confirmations=len(evs),
            confidence_basis=f"{len(evs)} evidence row(s)", created_commit=commit)).inserted_primary_key[0]
        for ev in sorted(set(evs)):
            conn.execute(insert(S.claim_evidence).values(claim_id=cid, evidence_id=ev, role="direct"))
        F.event(conn, "created", commit, claim_id=cid, evidence_id=evs[0])
    if unknowns:
        d = {"keys": sorted(k for _p, k, _n in unknowns)}
        sid = conn.execute(insert(S.scopes).values(
            family=FAMILY, device=DEVICE, space=SPACE, kind="keys", definition=d, label="oracle-verdict rules with no evidence",
            scope_key=SC.canonical(SPACE, "keys", d), n_objects=len(unknowns))).inserted_primary_key[0]
        for _p, key, note in unknowns:
            conn.execute(insert(S.unknowns).values(family=FAMILY, device=DEVICE, space=SPACE, subject_key=key, scope_id=sid,
                                                   reason="unasked", n_objects=1, note=note, created_commit=commit))
    return len(claims), len(unknowns)


class Verdicts:
    """Read-only view of the oracle-verdict claims; every scorer query goes through here."""

    def __init__(self, rows):
        """rows: [(subject_key, meaning dict)] of live claims."""
        self.rows = sorted((k, m) for k, m in rows)
        self.fused, self.shapes, self.ties, self.fields, self.vccio, self.pio, self.rules = {}, set(), set(), set(), [], {}, {}
        for k, m in self.rows:
            pk = m["proof_kind"]
            if pk == "twin-cell":
                if k.startswith("net-fuse|"):
                    s, d = k[len("net-fuse|"):].split("/", 1)
                    self.fused[(s, d)] = frozenset(frozenset(p) for p in m["pairs"])
                else:
                    self.shapes.add(tuple(m["shape"][c] for c in ("eclksync", "src", "pad", "clkdiv", "stop")))
            elif pk == "twin-tie" and m["relabel"] == "tie-fold":
                self.ties.add(m["class"])
            elif pk == "twin-attr":
                self.fields.add(m["field"])
            elif pk == "bank-vccio":
                self.vccio.append(m)
            elif pk == "pio-identity":
                self.pio[k] = m
            elif pk == "rule":
                self.rules[m["rule"]] = m

    def fused_pairs(self, set_name, design):
        return self.fused.get((set_name, design), frozenset())

    def tie_folded(self, cls):
        return cls in self.ties

    def not_in_bitstream(self, field):
        return field in self.fields

    def vccio_proof(self, tile, io_type, direction):
        for m in self.vccio:
            if str(tile).startswith(m["tile_prefix"]) and m["io_type"] == io_type and m["dir"] == direction:
                return m
        return None

    def pio_identity(self, subject_key):
        return self.pio.get(subject_key)

    def rule(self, rule_id):
        """Verdict a live rule claim relabels to, or None when the rule has no claim (inactive)."""
        m = self.rules.get(rule_id)
        return m["verdict"] if m else None

    def rule_reason(self, rule_id):
        return self.rules[rule_id]["premise"]

    def fingerprint(self):
        """Gate-cache key part: hash of the oracle-verdict claim rows (subject_key, meaning)."""
        h = hashlib.sha256()
        for k, m in self.rows:
            h.update(k.encode() + b"\0" + json.dumps(m, sort_keys=True).encode() + b"\n")
        return h.hexdigest()


_V, _LOCK = None, threading.Lock()


def load(path=None):
    """Read the live oracle-verdict claims from the family DB (read-only)."""
    import dbtools
    path = path or dbtools.family_db(FAMILY)
    con = dbtools.open_ro(path)
    try:
        q = ("select subject_key, meaning from claims where family=? and space=? and status in (%s)"
             % ",".join("?" * len(LIVE)))
        return Verdicts([(k, json.loads(m)) for k, m in con.execute(q, (FAMILY, SPACE, *LIVE))])
    finally:
        con.close()


def verdicts():
    """Process-wide Verdicts, loaded once (threads share it)."""
    global _V
    with _LOCK:
        if _V is None:
            _V = load()
            if not _V.rows:
                db.die("no oracle-verdict claims in the machxo2 DB: run scripts/machxo2_proofs.py rebuild")
        return _V


def set_verdicts(v):
    """Tests: install (or clear with None) the process-wide Verdicts."""
    global _V
    with _LOCK:
        _V = v


def counts(conn):
    return dict(conn.execute(select(S.claims.c.tier, func.count()).where(
        S.claims.c.family == FAMILY, S.claims.c.space == SPACE).group_by(S.claims.c.tier)).all())
