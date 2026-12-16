#!/usr/bin/env python3.15t
"""Full-bitstream diff of Diamond builds differing only in IO_TYPE (#204).

Targets share a signature = hash(fuzz.v + LPF with IO_TYPE=<x> removed). Within a
signature, targets with different IO_TYPE strings are compared byte-wise on the .bit
(whole device, so bank/edge/VREF tiles included).  0 differing bits = the IO_TYPE is
provably not in the bitstream.
Usage: python3.15t scripts/machxo2_pio_bank_diff.py [--out tmp/pio_bank_diff.json]
Log:   tmp/logs/machxo2_pio_bank_diff.log
"""
import argparse, hashlib, json, os, re, sys
from collections import defaultdict
REPO = os.environ.get("PLURIBUS_REPO") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
import dbtools  # noqa: E402
MAIN = dbtools.MAIN
ROOTS = [os.path.join(MAIN, "diamond-fuzz", "targets"), os.path.join(MAIN, "corpus", "machxo2", "coverage5")]


def read(p):
    try:
        return open(p, "rb").read()
    except OSError:
        return None


def sig(d):
    lpf = read(os.path.join(d, "fuzz.lpf")) or read(os.path.join(d, "impl1", "fuzz_impl1.lpf"))
    v = read(os.path.join(d, "fuzz.v")) or b""
    if lpf is None:
        return None, None
    txt = lpf.decode(errors="replace")
    ios = tuple(sorted(re.findall(r'IOBUF PORT "(\w+)"[^;]*?IO_TYPE=(\w+)', txt)))
    rest = re.sub(r"IO_TYPE=\w+", "", txt)
    return hashlib.sha1(v + rest.encode()).hexdigest(), ios


_ENV = {}


def _env():
    if not _ENV:
        sys.path.insert(0, os.path.join(REPO, "scripts"))
        import toolchain
        root = toolchain.trellis_dbroot()
        os.environ.setdefault("TRELLIS_DBROOT", root)
        import native_bitstream as NB, native_config as NC, native_tile_decode as NT
        _ENV.update(NB=NB, geom=NB.geometry_for("LCMXO2-1200", root),
                    tg=NT.load_tilegrid("LCMXO2-1200", root, NC.FAMILY))
    return _ENV


def cram(path):
    e = _env()
    return e["NB"].parse_file(path, geom=e["geom"]).cram


def bitdiff(a, b):
    """-> (n_bits, {tile: n}) over the CRAM of two .bit files."""
    e = _env()
    ca, cb = cram(a), cram(b)
    d = [(f, j) for f in range(len(ca)) if ca[f] != cb[f] for j in range(len(ca[f])) if ca[f][j] != cb[f][j]]
    tiles = defaultdict(int)
    for f, j in d:
        for nm, m in e["tg"].items():
            if m["start_frame"] <= f < m["start_frame"] + m["cols"] and m["start_bit"] <= j < m["start_bit"] + m["rows"]:
                tiles[f"{nm}:{m['type']}"] += 1
                break
        else:
            tiles["<no tile>"] += 1
    return len(d), dict(tiles)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(REPO, "tmp", "pio_bank_diff.json"))
    a = ap.parse_args()
    g = defaultdict(list)
    for root in ROOTS:
        if not os.path.isdir(root):
            continue
        for t in sorted(os.listdir(root)):
            d = os.path.join(root, t)
            bit = os.path.join(d, "impl1", "fuzz_impl1.bit")
            if not os.path.exists(bit):
                continue
            s, ios = sig(d)
            if s:
                g[s].append((t, ios, bit))
    out = []
    for s, members in g.items():
        by = defaultdict(list)
        for t, ios, bit in members:
            by[ios].append((t, bit))
        if len(by) < 2:
            continue
        keys = list(by)
        for i in range(1):
            for j in range(1, len(keys)):
                ta, ba = by[keys[i]][0]
                tb, bb = by[keys[j]][0]
                r = bitdiff(ba, bb)
                out.append({"a": ta, "b": tb, "io_a": keys[i], "io_b": keys[j],
                            "bits": r[0], "tiles": r[1]})
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    json.dump(out, open(a.out, "w"), indent=1)
    z = [x for x in out if x["bits"] == 0]
    print(f"{len(out)} IO_TYPE-differing pairs; bit-identical {len(z)}; differing {len(out)-len(z)}")
    for x in out:
        print(x["bits"], sorted(x["tiles"]), x["a"], x["io_a"], "|", x["b"], x["io_b"])


if __name__ == "__main__":
    main()
