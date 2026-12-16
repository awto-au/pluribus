#!/usr/bin/env python3.15t
"""#243: does an ABSENT SLICEx.Kk.INIT word (no word in the decoded .config) mean Diamond INIT 0xFFFF?

Survey over the Diamond corpus (oracle.json + decoded.config per design): for every plain-LOGIC SLICE LUT
that Diamond programs, count (Diamond INIT const | word present/absent | decoded value).
  python3.15t scripts/machxo2_const1_survey.py [--root corpus/machxo2] [--json tmp/const1_survey.json]
Log: tmp/logs/machxo2_const1_survey.log
"""
import argparse
import glob
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))
import toolchain  # noqa: E402
os.environ.setdefault("TRELLIS_DBROOT", toolchain.trellis_dbroot())
import diamond_oracle_parse as P  # noqa: E402
from machxo2_oracle_compare import lut_eval, COL_BIAS, DEVICE  # noqa: E402
from lifters import machxo2_lift as ML  # noqa: E402

LOG = REPO / "tmp/logs/machxo2_const1_survey.log"


def log(m):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a") as f:
        f.write(m + "\n")
    print(m, flush=True)


def record(cnt, designs, ex):
    import machxo2_twin_common as TC
    import schema as S
    from sqlalchemy import select
    from provenance import evidence_io as E
    from provenance import proof_kinds as PK
    n1a, n1o = cnt[("const1", "absent")], cnt[("const1", "eq")] + cnt[("const1", "differs")]
    n0a, n0e = cnt[("const0", "absent")], cnt[("const0", "eq")]
    result = {"rule": "lut-init-absent-const1", "proof_kind": "lut-init-default", "field": "SLICE.K.INIT",
              "n_const1_absent": n1a, "n_const1_other": n1o, "n_const0_absent": n0a, "n_const0_explicit": n0e,
              "n_other_eq": cnt[("other", "eq")], "n_differs": cnt[("other", "differs")] + cnt[("const0", "differs")],
              "n_designs": len(designs), "designs": designs[:60], "examples": {f"{k[0]}|{k[1]}": v for k, v in ex.items()}}
    src = "corpus/machxo2/*/*/oracle.json+decoded.config"
    with TC.engine_conn() as conn:
        first = conn.execute(select(S.corpus_builds.c.id).where(S.corpus_builds.c.design == designs[0])).scalar()
        where = (S.evidence.c.family == TC.FAMILY, S.evidence.c.device == TC.DEVICE, S.evidence.c.kind == "corpus-sample",
                 S.evidence.c.name == "lut-init-absent-const1", S.evidence.c.source_ref == src)
        vals = dict(generator="scripts/machxo2_const1_survey.py", build_base=first, result=result, n_objects=n1a,
                    commit=E.git_head(REPO), stable=None)
        if conn.execute(select(S.evidence.c.id).where(*where)).fetchone():
            conn.execute(S.evidence.update().where(*where).values(**vals))
        else:
            conn.execute(S.evidence.insert().values(kind="corpus-sample", family=TC.FAMILY, device=TC.DEVICE,
                                                    name="lut-init-absent-const1", source_ref=src, **vals))
        n, u = PK.rebuild(conn, E.git_head(REPO))
        log(f"oracle-verdict claims {n}, unknowns {u}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(REPO / "corpus/machxo2"))
    ap.add_argument("--json")
    ap.add_argument("--record", action="store_true", help="write corpus-sample evidence + rebuild oracle-verdict claims")
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    L = ML.MachXO2Lift(DEVICE)
    cnt = Counter()
    ex = {}
    designs = []
    files = sorted(glob.glob(os.path.join(a.root, "*", "*", "oracle.json")))
    if a.limit:
        files = files[:a.limit]
    for n, of in enumerate(files):
        d = os.path.dirname(of)
        dc = os.path.join(d, "decoded.config")
        if not os.path.exists(dc):
            continue
        O = json.load(open(of))
        if O.get("device") and DEVICE.split("-")[-1] not in str(O["device"]) and "1200" not in str(O["device"]):
            cnt["skip_other_device"] += 1
            continue
        pc = L.parse_config(dc)
        for comp in O["comps"]:
            if comp["type"] != "SLICE":
                continue
            ms = re.match(r"^R(\d+)C(\d+)([A-D])$", comp["site"] or "")
            r, c, sl = int(ms.group(1)), int(ms.group(2)) - COL_BIAS, ms.group(3)
            f = P.config_fields(comp["config"])
            if f.get("MODE") != "LOGIC":
                continue
            for k in (0, 1):
                kv = f.get(f"K{k}", "#OFF")
                if not kv.startswith(f":H{k}="):
                    continue
                want = lut_eval(kv[len(f":H{k}="):])
                dec = pc.lut_init.get((r, c, sl, str(k)))
                got = None if dec is None else int(dec, 2)
                cls = "const1" if want == 0xFFFF else "const0" if want == 0 else "other"
                state = "absent" if got is None else ("eq" if got == want else "differs")
                cnt[(cls, state)] += 1
                if cls == "const1" and (not designs or designs[-1] != os.path.relpath(d, a.root)):
                    designs.append(os.path.relpath(d, a.root))
                if cls != "other" and (cls, state) not in ex:
                    ex[(cls, state)] = f"{os.path.relpath(d, a.root)} R{r}C{c}{sl}.K{k} want=0x{want:04X} dec={dec}"
        if n % 200 == 0:
            log(f"{n}/{len(files)} designs")
    log(f"RESULT {dict(cnt)}")
    for k, v in ex.items():
        log(f"example {k}: {v}")
    if a.record:
        record(cnt, designs, ex)
    if a.json:
        json.dump({"counts": {f"{k[0]}|{k[1]}" if isinstance(k, tuple) else k: v for k, v in cnt.items()},
                   "examples": {f"{k[0]}|{k[1]}": v for k, v in ex.items()}}, open(a.json, "w"), indent=1)


if __name__ == "__main__":
    main()
