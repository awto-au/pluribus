#!/usr/bin/env python3.15t
"""Group Diamond PIO settings by the raw CRAM bits of the pad (#204, #233).

Per PIO in every corpus target: key = machxo2_pad_bits.PadBits.key (raw bits of the PIO<letter>.* positions of the
pad tile, plus bank VCCIO bits where an LV_* drive is read), value = Diamond IO_TYPE and direction.
A key with >1 IO_TYPE or >1 direction = the pad bits cannot tell them apart: one evidence(kind='bit-group') row.
--record upserts the rows and re-derives the oracle-verdict claims (provenance/proof_kinds.py: pio-identity).
Usage: python3.15t scripts/machxo2_pio_identity.py [--sets S ...] [--data-repo DIR] [--record] [--compare-old FILE]
Log:   tmp/logs/machxo2_pio_identity.log
"""
import argparse
import json
import os
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO))
import toolchain  # noqa: E402
os.environ.setdefault("TRELLIS_DBROOT", toolchain.trellis_dbroot())
import diamond_oracle_parse as P  # noqa: E402
import machxo2_pad_bits as PB  # noqa: E402
import machxo2_twin_common as TC  # noqa: E402
from lifters import machxo2_lift as ML  # noqa: E402
from machxo2_oracle_compare import pad_sites  # noqa: E402
from machxo2_oracle_fields import segs  # noqa: E402

LOG = REPO / "tmp/logs/machxo2_pio_identity.log"
DEFAULT_SETS = ("diamond-fuzz", "coverage5", "coverage7", "bankvccio")   # the specimens the pre-#233 table was built from


def log(m):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a") as f:
        f.write(m + "\n")
    print(m, flush=True)


def one(root, st, t, L, dbroot):
    d = root / "corpus/machxo2" / st / t
    bit = (root / "diamond-fuzz/targets" / t if st == "diamond-fuzz" else d) / "impl1/fuzz_impl1.bit"
    if not (d / "oracle.json").exists() or not bit.exists():
        return []
    O = json.loads((d / "oracle.json").read_text())
    pads, rows, pb = pad_sites(O["package"]), [], PB.PadBits(str(bit), dbroot, L.tile_rc)
    for comp in O["comps"]:
        if comp["type"] != "PIO" or comp["site"] not in pads:
            continue
        r, c, ltr = pads[comp["site"]]
        f = P.config_fields(comp["config"])
        _a, ib, _t = segs(f.get("IOBUF", ""))
        if "IO_TYPE" not in ib:
            continue
        has_in, has_out = f.get("PADDI", "#OFF") != "#OFF", f.get("DATAMUX", "#OFF") != "#OFF"
        key = pb.key(ltr, r, c)
        if key:
            rows.append({"key": key, "design": f"{st}/{t}", "io_type": ib["IO_TYPE"],
                         "dir": "BIDIR" if has_in and has_out else "INPUT" if has_in else "OUTPUT" if has_out else "-"})
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--sets", nargs="+", default=list(DEFAULT_SETS))
    ap.add_argument("--data-repo", default=str(TC.MAIN))
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--record", action="store_true")
    ap.add_argument("--compare-old", help="pre-#233 machxo2_pio_identity.json: report how its groups map onto the raw-bit groups")
    a = ap.parse_args()
    root, dbroot = Path(a.data_repo), os.environ["TRELLIS_DBROOT"]
    L = ML.MachXO2Lift("LCMXO2-1200")
    jobs = [(st, t) for st in a.sets for t in sorted(os.listdir(root / "corpus/machxo2" / st))
            if (root / "corpus/machxo2" / st / t).is_dir()]
    with ThreadPoolExecutor(a.workers) as ex:
        rows = [r for rs in ex.map(lambda j: one(root, j[0], j[1], L, dbroot), jobs) for r in rs]
    g = defaultdict(lambda: {"io_types": defaultdict(list), "dirs": defaultdict(list)})
    for x in rows:
        g[x["key"]]["io_types"][x["io_type"]].append(x["design"])
        g[x["key"]]["dirs"][x["dir"]].append(x["design"])
    groups = {k: v for k, v in g.items() if len(v["io_types"]) > 1 or len(v["dirs"]) > 1}
    for k, v in sorted(groups.items()):
        log(f"{k} {sorted(v['io_types'])} {sorted(v['dirs'])}")
    log(f"{len(groups)} identical-bits keys (>1 Diamond IO_TYPE or dir) of {len(g)}; {len(rows)} PIOs in {len(jobs)} targets")
    if a.compare_old:
        old = json.load(open(a.compare_old))
        sig = lambda io, di: (tuple(sorted(io)), tuple(sorted(di)))   # noqa: E731
        new_sigs = {sig(v["io_types"], v["dirs"]) for v in groups.values()}
        old_sigs = {sig(v["io_types"], v["dirs"]) for v in old.values()}
        log(f"old groups {len(old)} (distinct io/dir signatures {len(old_sigs)}), new {len(groups)} ({len(new_sigs)}); "
            f"signatures only in old: {sorted(old_sigs - new_sigs)}; only in new: {sorted(new_sigs - old_sigs)}")
    if not a.record:
        return
    import schema as S
    from sqlalchemy import select
    from provenance import evidence_io as E
    with TC.engine_conn() as conn:
        build = {r.design: r.id for r in conn.execute(select(S.corpus_builds.c.design, S.corpus_builds.c.id))}
        E.ensure_family(conn, TC.FAMILY)
        conn.execute(S.evidence.delete().where(S.evidence.c.family == TC.FAMILY, S.evidence.c.kind == "bit-group"))
        for k, v in sorted(groups.items()):
            _p, ttype, letter, pad, vccio = k.split("|", 4)
            spec = {t: sorted(ds)[0] for t, ds in sorted(v["io_types"].items())}
            ds = sorted(spec.values())
            res = {"subject_key": k, "tile_type": ttype, "letter": letter, "pad_bits": pad, "vccio_bits": vccio,
                   "io_types": sorted(v["io_types"]), "dirs": sorted(v["dirs"]), "specimens": spec,
                   "n_pads": sum(len(x) for x in v["io_types"].values())}
            conn.execute(S.evidence.insert().values(
                kind="bit-group", family=TC.FAMILY, device=TC.DEVICE, name=k, source_ref="scripts/machxo2_pio_identity.py",
                generator="scripts/machxo2_pio_identity.py", build_base=build.get(ds[0]), build_spec=build.get(ds[-1]),
                tool_version=TC.TOOL, stable=True, result=res, n_objects=res["n_pads"], commit=E.git_head(REPO)))
        from provenance import proof_kinds as PK
        n, u = PK.rebuild(conn, E.git_head(REPO))
        log(f"recorded {len(groups)} bit-group rows; oracle-verdict claims {n}, unknowns {u}")


if __name__ == "__main__":
    main()
