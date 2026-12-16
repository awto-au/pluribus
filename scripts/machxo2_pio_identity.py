#!/usr/bin/env python3.15t
"""Group Diamond PIO settings by the raw decoded pad bits (#204).

Per PIO in every corpus target: key = raw decoded PIO<letter>.* enums + bank VCCIO,
value = Diamond (IO_TYPE, PULLMODE, DRIVE, OPENDRAIN, CLAMP, dir).  A key with >1
Diamond IO_TYPE = bitstream-identical: the decode cannot tell them apart.
Usage: python3.15t scripts/machxo2_pio_identity.py [--corpus DIR...] [--table OUT]
The table feeds the BIT_IDENTICAL verdict in machxo2_oracle_fields.pio_fields; regenerate after any decode change.
Log:   tmp/logs/machxo2_pio_identity.log
"""
import argparse, json, os, sys
from collections import defaultdict
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.dirname(HERE))
import toolchain  # noqa: E402
os.environ.setdefault("TRELLIS_DBROOT", toolchain.trellis_dbroot())
import diamond_oracle_parse as P  # noqa: E402
from lifters import machxo2_lift as ML  # noqa: E402
from machxo2_oracle_compare import pad_sites  # noqa: E402
from machxo2_oracle_fields import segs, identity_key  # noqa: E402


def _decode(bits_dir, t, cp):
    """Re-decode impl1/fuzz_impl1.bit with the current DB + overrides into cp."""
    import native_config
    bit = os.path.join(bits_dir, t, "impl1", "fuzz_impl1.bit")
    text, _pb, _bram = native_config.config_from_file(bit, device="LCMXO2-1200", db_root=os.environ["TRELLIS_DBROOT"])
    with open(cp, "w") as fh:
        fh.write(text)


def collect(corpus, only=None, bits_dir=None):
    L = ML.MachXO2Lift("LCMXO2-1200")
    rows = []
    for t in sorted(only or os.listdir(corpus)):
        op, cp = (os.path.join(corpus, t, n) for n in ("oracle.json", "decoded.config"))
        if not os.path.exists(op):
            continue
        if bits_dir:
            _decode(bits_dir, t, cp)
        if not os.path.exists(cp):
            continue
        O = json.load(open(op))
        pc = L.parse_config(cp)
        pads = pad_sites(O["package"])
        for comp in O["comps"]:
            if comp["type"] != "PIO" or comp["site"] not in pads:
                continue
            r, c, ltr = pads[comp["site"]]
            f = P.config_fields(comp["config"])
            _a, ib, _t = segs(f.get("IOBUF", ""))
            if "IO_TYPE" not in ib:
                continue
            has_in, has_out = f.get("PADDI", "#OFF") != "#OFF", f.get("DATAMUX", "#OFF") != "#OFF"
            d = "BIDIR" if has_in and has_out else "INPUT" if has_in else "OUTPUT" if has_out else "-"
            en = pc.enums.get((r, c), {})
            raw = tuple(sorted((k, v) for k, v in en.items() if k.startswith(f"PIO{ltr}.")))
            vccio = ML.bank_vccio(pc.enums, pc.tile_type, r, c)
            rows.append({"target": t, "site": comp["site"], "tile": pc.tile_type.get((r, c)),
                         "raw": [list(x) for x in raw], "vccio": vccio,
                         "dia": {k: ib.get(k) for k in ("IO_TYPE", "PULLMODE", "DRIVE", "OPENDRAIN", "CLAMP")} | {"dir": d}})
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", nargs="+", default=[os.path.join(os.path.dirname(HERE), "corpus", "machxo2", n)
                                                    for n in ("diamond-fuzz", "coverage5", "coverage7", "bankvccio")])
    ap.add_argument("--bits-dir", help="targets dir with impl1/fuzz_impl1.bit: re-decode each target first (rewrites decoded.config)")
    ap.add_argument("--json")
    ap.add_argument("--table", help="write the identity table (tests/baselines/machxo2_pio_identity.json)")
    ap.add_argument("--only", nargs="*")
    a = ap.parse_args()
    rows = [r for c in a.corpus for r in collect(c, a.only, a.bits_dir)]
    if a.json:
        json.dump(rows, open(a.json, "w"))
    g = defaultdict(lambda: {"io_types": defaultdict(list), "dirs": defaultdict(list)})
    for x in rows:
        k = identity_key(x["tile"], x["raw"], x["vccio"])
        g[k]["io_types"][x["dia"]["IO_TYPE"]].append(x["target"])
        g[k]["dirs"][x["dia"]["dir"]].append(x["target"])
    table = {k: {"io_types": sorted(v["io_types"]), "dirs": sorted(v["dirs"]),
                 "specimens": {t: ts[0] for t, ts in v["io_types"].items()}}
             for k, v in g.items() if len(v["io_types"]) > 1 or len(v["dirs"]) > 1}
    for k, v in sorted(table.items()):
        print(k, v["io_types"], v["dirs"])
    print(f"{len(table)} identical-bits keys (>1 Diamond IO_TYPE or dir) of {len(g)}; {len(rows)} PIOs")
    if a.table:
        with open(a.table, "w") as fh:
            json.dump(table, fh, indent=1, sort_keys=True)


if __name__ == "__main__":
    main()
