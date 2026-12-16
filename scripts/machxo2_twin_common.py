"""Shared by the MachXO2 twin/pair scripts (cell twins, tie twins, bank VCCIO pairs, EFB bitdiff): where twin builds live,
the identity check, and the twin-identity evidence write (#232).

Twin builds live in corpus/machxo2/twins/<kind>/<name>/ (kind = cell | tie | efb); sources tracked, outputs gitignored,
registered in corpus_builds as "twins/<kind>/<name>" by scripts/corpus_register.py --family machxo2.
Identity = equal length, byte-identical payload after the 0xBDB3 preamble (the header holds the Date stamp), identical decode.
"""
import hashlib
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))
import dbtools  # noqa: E402
MAIN = Path(dbtools.MAIN)      # main checkout (git common dir): holds the gitignored corpus builds
TWINS = MAIN / "corpus" / "machxo2" / "twins"   # builds live in the main checkout (worktree builds are refused)
FAMILY, DEVICE = "machxo2", "LCMXO2-1200"
TOOL = "Diamond 3.14"
PREAMBLE = b"\xbd\xb3"


def twin_dir(kind, name):
    return TWINS / kind / name


def write_design_toml(d, purpose):
    (d / "design.toml").write_text(f'top = "top"\npurpose = "{purpose}"\nprofile = "twin"\n')


def decode(bit):
    import native_config
    import toolchain
    text, _pb, _bram = native_config.config_from_file(str(bit), device=DEVICE, db_root=os.environ.get("TRELLIS_DBROOT") or toolchain.trellis_dbroot())
    return text


def identity(bit_a, bit_b):
    """Compare two .bit files: payload bytes and decoded config."""
    a, b = Path(bit_a).read_bytes(), Path(bit_b).read_bytes()
    end = a.find(PREAMBLE)
    diff = [i for i in range(min(len(a), len(b))) if a[i] != b[i]]
    payload_diff = sum(1 for i in diff if i >= end) + abs(len(a) - len(b))
    cfg = decode(bit_a) == decode(bit_b)
    ident = end > 0 and payload_diff == 0 and cfg
    return {"identical": ident, "config_identical": cfg, "header_end": end, "len_a": len(a), "len_b": len(b),
            "n_diff": len(diff), "n_payload_diff": payload_diff, "differing_bytes": diff[:40],
            "sha256_a": hashlib.sha256(a).hexdigest(), "sha256_b": hashlib.sha256(b).hexdigest(),
            "payload_sha256": hashlib.sha256(a[end:]).hexdigest() if end > 0 else None}


def engine_conn():
    import dbtools
    os.environ.setdefault("PLURIBUS_SQLITE_PATH", dbtools.family_db(FAMILY))
    import db
    return db.engine().begin()


def build_ids(conn, keys):
    """{design key: corpus_builds.id}; dies when a key is not registered."""
    import db
    import schema as S
    from sqlalchemy import select
    got = {r.design: r.id for r in conn.execute(select(S.corpus_builds.c.design, S.corpus_builds.c.id)
                                                .where(S.corpus_builds.c.design.in_(list(keys))))}
    miss = [k for k in keys if k not in got]
    if miss:
        db.die(f"builds not registered in corpus_builds (run scripts/corpus_register.py --family machxo2 --data-repo {MAIN}): {miss}")
    return got


def record_pair(conn, name, source_ref, generator, key_a, key_b, res, meta):
    """twin-identity evidence row for one pair; returns the evidence id."""
    from provenance import evidence_io as E
    E.ensure_family(conn, FAMILY)
    ids = build_ids(conn, [key_a, key_b])
    return E.record_twin_identity(
        conn, FAMILY, DEVICE, name, source_ref, generator, E.git_head(REPO), ids[key_a], ids[key_b], res["identical"],
        {**meta, "build_a": key_a, "build_b": key_b, **{k: v for k, v in res.items() if k not in ("sha256_a", "sha256_b")},
         "sha256_a": res["sha256_a"], "sha256_b": res["sha256_b"]},
        sha256=res["payload_sha256"], tool_version=TOOL)


def rebuild_claims(log=print):
    """Re-derive every oracle-verdict claim from evidence (provenance/proof_kinds.py); the proof scripts call this after --record."""
    from provenance import evidence_io as E
    from provenance import proof_kinds as PK
    with engine_conn() as conn:
        n, u = PK.rebuild(conn, E.git_head(REPO))
    log(f"oracle-verdict claims {n}, unknowns {u}")
