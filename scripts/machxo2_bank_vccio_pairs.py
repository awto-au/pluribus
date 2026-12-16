#!/usr/bin/env python3.15t
"""Whole-bitstream diff of the bankvccio Diamond pairs (#218): is bank VCCIO 2.5 V vs 3.3 V in the bitstream per edge?

    python3.15t scripts/machxo2_bank_vccio_pairs.py [--record]

Pairs differ only in BANK n VCCIO (same pads, same IO_TYPE): x_<E>_in25_v{2.5,3.3}, x_<E>_in33_v{2.5,3.3},
<E>_v3.3 vs <E>_nopref_v3.3.  Bytes before the 0xBDB3 preamble are the header (Date stamp) and ignored.
Result: tmp/bank_vccio_pairs.json; --record writes tests/baselines/machxo2_bank_vccio_proofs.json (read by the oracle compare)
and twin-identity evidence (PLURIBUS_SQLITE_PATH; builds registered as bankvccio/<name>), evidence_id on each proof row (#232).
Log: tmp/logs/machxo2_bank_vccio_pairs.log
"""
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import native_config  # noqa: E402
import toolchain  # noqa: E402
import machxo2_twin_common as TC  # noqa: E402

D = Path("/mnt/2tb/git/pluribus") / "corpus/machxo2/bankvccio"   # gitignored builds live in the main checkout
LOG = REPO / "tmp/logs/machxo2_bank_vccio_pairs.log"
PROOFS = REPO / "tests/baselines/machxo2_bank_vccio_proofs.json"
EDGES = {"L": 3, "T": 0, "R": 1, "B": 2}


def log(m):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a") as f:
        f.write(m + "\n")
    print(m, flush=True)


# proof rows: (edge, Diamond IO_TYPE at 3.3 V, pad direction, 2.5 V twin, 3.3 V twin).  The 2.5 V twin uses the
# matching 2.5 V IO_TYPE (LVCMOS25) except LVDS25, which is legal in both banks.
PROOF_SPECS = [(e, "LVCMOS33", d, f"{k}_{e}_25_v2.5", f"{k}_{e}_33_v3.3")
               for e in "LTR" for k, d in (("fbo", "OUT"), ("fbi", "IN"), ("fbb", "BIDIR"))]
PROOF_SPECS.append(("T", "LVDS25", "IN", "ilvds_T_v2.5", "ilvds_T_v3.3"))
EDGE_TILE = {"L": "PIC_L", "T": "PIC_T", "R": "PIC_R"}


def pairs(e):
    p = [(f"x_{e}_in25_v2.5", f"x_{e}_in25_v3.3"), (f"x_{e}_in33_v2.5", f"x_{e}_in33_v3.3"),
         (f"{e}_nopref_v2.5", f"{e}_v2.5"), (f"{e}_nopref_v3.3", f"{e}_v3.3"), (f"{e}_v2.5", f"{e}_v3.3")]
    return p


def cfg(name, root):
    t, _p, _b = native_config.config_from_file(str(D / name / "impl1/fuzz_impl1.bit"), device="LCMXO2-1200", db_root=root)
    return t.splitlines()


def diff(a, b, root):
    ba, bb = (D / n / "impl1/fuzz_impl1.bit" for n in (a, b))
    xa, xb = ba.read_bytes(), bb.read_bytes()
    he = xa.find(b"\xbd\xb3")
    dif = [i for i in range(min(len(xa), len(xb))) if xa[i] != xb[i]]
    ca, cb = cfg(a, root), cfg(b, root)
    return {"a": a, "b": b, "len_a": len(xa), "len_b": len(xb), "header_end": he,
            "n_diff_total": len(dif), "n_diff_after_header": sum(1 for i in dif if i >= he) + abs(len(xa) - len(xb)),
            "config_only_a": sorted(set(ca) - set(cb))[:20], "config_only_b": sorted(set(cb) - set(ca))[:20]}


def main():
    root = toolchain.trellis_dbroot()
    out = {}
    for e in EDGES:
        for a, b in pairs(e):
            if not (D / a / "impl1/fuzz_impl1.bit").exists() or not (D / b / "impl1/fuzz_impl1.bit").exists():
                log(f"{e} {a} vs {b}: missing build")
                continue
            r = diff(a, b, root)
            r["bit_identical"] = r["n_diff_after_header"] == 0
            out[f"{a}|{b}"] = r
            log(f"{e} bank {EDGES[e]}: {a} vs {b}: header_end {r['header_end']} diff_total {r['n_diff_total']} "
                f"after_header {r['n_diff_after_header']} cfg_only_a {len(r['config_only_a'])} cfg_only_b {len(r['config_only_b'])}")
            for ln in r["config_only_a"][:6]:
                log(f"    - {ln}")
            for ln in r["config_only_b"][:6]:
                log(f"    + {ln}")
    rows = []
    conn_cm = TC.engine_conn() if "--record" in sys.argv else None
    conn = conn_cm.__enter__() if conn_cm else None
    for e, io, d, a, b in PROOF_SPECS:
        r = diff(a, b, root)
        ok = r["n_diff_after_header"] == 0 and not r["config_only_a"] and not r["config_only_b"] and r["header_end"] > 0
        log(f"PROOF {e} {io} {d}: {a} vs {b}: after_header {r['n_diff_after_header']} identical={ok}")
        ev = None
        if conn is not None:
            res = TC.identity(D / a / "impl1/fuzz_impl1.bit", D / b / "impl1/fuzz_impl1.bit")
            ev = TC.record_pair(conn, f"{a}|{b}", f"{PROOFS.relative_to(REPO)}:{a}|{b}", "scripts/machxo2_bank_vccio_pairs.py",
                                f"bankvccio/{a}", f"bankvccio/{b}", res, {"pair": "bank VCCIO 2.5 vs 3.3", "edge": e, "io_type": io, "dir": d})
            log(f"  evidence {ev} identical={res['identical']}")
        if ok:
            rows.append({"edge": e, "tile_prefix": EDGE_TILE[e], "io_type": io, "dir": d, "v2_5": a, "v3_3": b,
                         "n_bytes_differ_after_header": 0, "config_identical": True, **({"evidence_id": ev} if ev else {})})
    if conn_cm:
        conn_cm.__exit__(None, None, None)
    (REPO / "tmp").mkdir(exist_ok=True)
    (REPO / "tmp/bank_vccio_pairs.json").write_text(json.dumps(out, indent=1))
    if "--record" in sys.argv:
        PROOFS.parent.mkdir(exist_ok=True)
        PROOFS.write_text(json.dumps({"_doc": "scripts/machxo2_bank_vccio_pairs.py --record; Diamond 3.14 pairs, 2026-12-16 (#218)",
                                      "proofs": rows, "exploratory_pairs": out}, indent=1) + "\n")


if __name__ == "__main__":
    main()
