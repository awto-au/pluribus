#!/usr/bin/env python3.15t
"""#244: DELAYE DEL_VALUE words of PIC_RS0 / PIC_LS0 (db_overrides `words`) vs Diamond, on the delaye1 one-hot specimens.

Per design (edge R|L, DELAY v in 0,1,2,4,8,16) and slot A/B: Diamond's value (oracle.json DELAY config, DELn=1 tokens) must equal
the decoded word (decoded.config, compare run's result dir). Any mismatch exits 1.
  python3.15t scripts/machxo2_delaye_words.py --result-dir DIR [--root corpus root] [--record]
--result-dir: oracle_compare --result-dir output for the delaye1 set. --record: corpus-sample evidence + oracle-verdict claim rebuild.
Log: tmp/logs/machxo2_delaye_words.log
"""
import argparse
import json
import os
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))
LOG = REPO / "tmp/logs/machxo2_delaye_words.log"
TILE = {"R": ("PR3", "PIC_RS0"), "L": ("PL9", "PIC_LS0")}


def log(m):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a") as f:
        f.write(m + "\n")
    print(m, flush=True)


def oracle_value(cfg):
    ks = [int(k) for k in re.findall(r"DEL(\d)=1", cfg)]
    return sum(1 << k for k in ks)


def decoded_words(path, tile):
    """{IOLOGICx: word string} for a tile of decoded.config (absent word = all-zero, not listed)."""
    out, cur = {}, None
    for ln in open(path):
        if ln.startswith(".tile "):
            cur = ln.split()[1].split(":")[0]
        m = re.match(r"word: (IOLOGIC[A-D])\.DELAY\.DEL_VALUE (\d+)", ln)
        if m and cur == tile:
            out[m.group(1)] = m.group(2)
    return out


def check(root, rdir):
    rows, bad = [], []
    for edge, (tile, ttype) in TILE.items():
        for v in (0, 1, 2, 4, 8, 16):
            name = f"dlye_{edge}_{v}"
            o = json.load(open(os.path.join(root, "corpus/machxo2/delaye1", name, "oracle.json")))
            dec = decoded_words(os.path.join(rdir, name, "decoded.config"), tile)
            for c in o["comps"]:
                if c["type"] != "IOLOGIC":
                    continue
                slot = c["site"][-1]
                want = oracle_value(c["config"])
                word = dec.get(f"IOLOGIC{slot}")
                got = int(word, 2) if word else 0
                rows.append({"design": f"delaye1/{name}", "tile": tile, "tile_type": ttype, "slot": slot, "delay": v,
                             "diamond": want, "decoded_word": word or "absent", "ok": want == got == v})
                if not rows[-1]["ok"]:
                    bad.append(rows[-1])
    return rows, bad


def record(rows):
    import machxo2_twin_common as TC
    import schema as S
    from sqlalchemy import select
    from provenance import evidence_io as E
    from provenance import proof_kinds as PK
    words = {}
    for r in rows:
        k = f"{r['tile_type']}|IOLOGIC{r['slot']}.DELAY.DEL_VALUE"
        words.setdefault(k, {})[str(r["delay"])] = r["decoded_word"]
    result = {"rule": "delaye-s-tile-words", "proof_kind": "words-override", "words": words,
              "n_designs": len({r["design"] for r in rows}), "n_slots": len(rows), "n_ok": sum(r["ok"] for r in rows), "rows": rows}
    src = "corpus/machxo2/delaye1/*/oracle.json+decoded.config"
    with TC.engine_conn() as conn:
        first = conn.execute(select(S.corpus_builds.c.id).where(S.corpus_builds.c.design == rows[0]["design"])).scalar()
        where = (S.evidence.c.family == TC.FAMILY, S.evidence.c.device == TC.DEVICE, S.evidence.c.kind == "corpus-sample",
                 S.evidence.c.name == "delaye-s-tile-words", S.evidence.c.source_ref == src)
        vals = dict(generator="scripts/machxo2_delaye_words.py", build_base=first, result=result, n_objects=len(rows),
                    commit=E.git_head(REPO), stable=None)
        if conn.execute(select(S.evidence.c.id).where(*where)).fetchone():
            conn.execute(S.evidence.update().where(*where).values(**vals))
        else:
            conn.execute(S.evidence.insert().values(kind="corpus-sample", family=TC.FAMILY, device=TC.DEVICE,
                                                    name="delaye-s-tile-words", source_ref=src, **vals))
        n, u = PK.rebuild(conn, E.git_head(REPO))
        log(f"oracle-verdict claims {n}, unknowns {u}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--result-dir", required=True)
    ap.add_argument("--root", default="/mnt/2tb/git/pluribus", help="main checkout holding the built corpus")
    ap.add_argument("--record", action="store_true")
    a = ap.parse_args()
    rows, bad = check(a.root, a.result_dir)
    for r in rows:
        log(f"{r['design']:20s} {r['tile']} slot {r['slot']} DELAY{r['delay']:<2d} diamond={r['diamond']:2d} word={r['decoded_word']} {'OK' if r['ok'] else 'FAIL'}")
    log(f"{len(rows) - len(bad)}/{len(rows)} slots match")
    if bad:
        sys.exit(1)
    if a.record:
        record(rows)


if __name__ == "__main__":
    main()
