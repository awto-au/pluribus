#!/usr/bin/env python3.15t
"""List the non-MATCH PIO field records per target, with tile, bank VCCIO and lifted BASE_TYPE (#204).
Usage: python3.15t scripts/machxo2_pio_faults.py --corpus DIR [--json OUT]
Log:   tmp/logs/machxo2_pio_faults.log
"""
import argparse, json, os, sys
from collections import Counter
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.dirname(HERE))
import toolchain  # noqa: E402
os.environ.setdefault("TRELLIS_DBROOT", toolchain.trellis_dbroot())
from lifters import machxo2_lift as ML  # noqa: E402
from machxo2_oracle_compare import pad_sites  # noqa: E402
import machxo2_oracle_fields as XF  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", nargs="+", required=True)
    ap.add_argument("--json")
    ap.add_argument("--fields", nargs="*", default=["PIO.IO_TYPE", "PIO.dir", "PIO.CLAMP", "PIO.DRIVE"])
    a = ap.parse_args()
    L = ML.MachXO2Lift("LCMXO2-1200")
    out = []
    for corpus in a.corpus:
        for t in sorted(os.listdir(corpus)):
            op, cp = (os.path.join(corpus, t, n) for n in ("oracle.json", "decoded.config"))
            if not (os.path.exists(op) and os.path.exists(cp)):
                continue
            O = json.load(open(op))
            pc = L.parse_config(cp)
            pads = pad_sites(O["package"])
            for comp in O["comps"]:
                if comp["type"] != "PIO" or comp["site"] not in pads:
                    continue
                prc = pads[comp["site"]]
                for r in XF.pio_fields(comp, os.environ["TRELLIS_DBROOT"], pc, prc,
                                       lambda en: ML._correct_pio_iostandard(en, ML.bank_vccio_exact(pc.enums, pc.tile_type, prc[0], prc[1])),
                                       lambda pc_, r_, c_: ML.bank_vccio_exact(pc_.enums, pc_.tile_type, r_, c_)):
                    if r["field"] in a.fields and r["verdict"] != "MATCH":
                        out.append({"target": t, "site": comp["site"], "tile": pc.tile_type.get(prc[:2]),
                                    "vccio": ML.bank_vccio_exact(pc.enums, pc.tile_type, prc[0], prc[1]), **r})
    if a.json:
        json.dump(out, open(a.json, "w"), indent=1)
    c = Counter((x["field"], x["verdict"], x["diamond"], x["pluribus"], x["tile"], x["vccio"]) for x in out)
    for k, n in sorted(c.items(), key=lambda kv: (kv[0][:2], -kv[1])):
        print(n, *k)
    print(len(out), "records")


if __name__ == "__main__":
    main()
