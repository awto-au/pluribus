#!/usr/bin/env python3.15t
"""Naming worklist + coverage gate: every FF bit of the emitted RTL without a meaning-bearing name (rtl_names.MEANING).

    python3.15t scripts/naming_gaps.py [--rtl tmp/stage/V07/V07_rtl.v] [--names tmp/stage/V07/names.anchored.tsv] [--out DIR]

- One row per FF bit: cell anchor (for analyst annotations), RTL identifier, current name/source, clock, name detail, kind.
- kind: `sync` (CDC stage) / `stage` (shift-chain stage) / `ff`; sync and stage names can derive from their head.
- Writes <out>/naming_gaps.tsv and per-clock worklists; exit 1 while any gap remains (the 100 % naming gate).
Log: tmp/logs/naming_gaps.log
"""
import argparse
import logging
import re
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import ff_names  # noqa: E402
import rtl_names  # noqa: E402

LOG = REPO / "tmp" / "logs" / "naming_gaps.log"
ALWAYS = re.compile(r"always @\(posedge (\w+)\) begin(.*?)\n    end\n", re.S)
BITS = re.compile(r"\bbits=([\w,\[\]]+)")


def clocks(text):
    """reg identifier -> clock of the always block that assigns it."""
    out = {}
    for m in ALWAYS.finditer(text):
        for lhs in re.findall(r"(\w+)(?:\[\d+\])?\s*<=", m.group(2)):
            out.setdefault(lhs, m.group(1))
    return out


def load_names(path):
    """name -> (cell anchor, source, detail) for cell rows of names.anchored.tsv; plus anchor -> same."""
    by_name, by_cell = {}, {}
    for ln in open(path):
        if ln.startswith("#"):
            continue
        f = ln.rstrip("\n").split("\t")
        if len(f) < 6 or f[1] != "cell":
            continue
        rec = (f[0], f[3], f[5])
        by_name.setdefault(f[2], rec)
        by_cell[f[0]] = rec
    return by_name, by_cell


def ident_to_cell(by_cell, label, rtl):
    """emitted identifier (scalar or vec[i]) -> FF cell id, via ff_names (the resolver the sim scripts use)."""
    res = ff_names.load(label, report=Path(rtl).with_name(f"{label}_rtl_report.json"))
    out = {}
    for cell in by_cell:
        k = ff_names.key_of_cell(cell)
        ident = res(k) if k else None
        if ident:
            out[ident] = cell
    return out


def gaps(text, by_name, by_cell, i2c):
    clk = clocks(text)
    m0 = re.search(r"^module \w+", text, re.M)
    end = text.find("\nendmodule", m0.start())
    rows = []
    for m in rtl_names.DECL.finditer(text, m0.start(), end):
        w = re.match(r"\[(\d+):(\d+)\]", m.group("w") or "")
        n = abs(int(w.group(1)) - int(w.group(2))) + 1 if w else 1
        cm = m.group("cm")
        t = rtl_names.TAG.match(cm)
        vs = rtl_names.SRC.search(cm)
        srcs = vs.group(1).split(",") if vs else [t.group(1) if t else None] * n
        bits = BITS.search(cm)
        bitnames = bits.group(1).split(",") if bits else [m.group("id")] * n
        for i, src in enumerate(srcs):
            if src in rtl_names.MEANING:
                continue
            ident = f"{m.group('id')}[{i}]" if w else m.group("id")
            bn = bitnames[i] if i < len(bitnames) else m.group("id")
            pk = re.match(r"^(?:spec_)?reg_r(\d+)c(\d+)_(\d)$", bn)  # positional key -> cell (ff_names.key_of_cell inverse)
            c = i2c.get(ident) or (bn if bn in by_cell or bn.startswith("ff_") else None) or \
                (f"ff_r{pk[1]}c{pk[2]}_{chr(65 + int(pk[3]) // 2)}{int(pk[3]) % 2}" if pk else None)
            cell, nsrc, detail = by_cell.get(c) or (c or "?", src or "positional", "")
            kind = "sync" if re.search(r"CDC synchroniser stage|_sync\d", detail + bn) else \
                   "stage" if re.search(r"shift chain len \d+ head", detail) and not detail.endswith(f"head {cell}") else "ff"
            rows.append(dict(cell=cell, ident=ident, name=bn, source=src or "positional", clk=clk.get(m.group("id"), "?"),
                             kind=kind, detail=detail.replace("\t", " ")[:200]))
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rtl", default=str(REPO / "tmp/stage/V07/V07_rtl.v"))
    ap.add_argument("--names", default=str(REPO / "tmp/stage/V07/names.anchored.tsv"))
    ap.add_argument("--out", default=str(REPO / "tmp/naming"))
    ap.add_argument("--label", default="V07")
    a = ap.parse_args()
    LOG.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                        handlers=[logging.FileHandler(LOG, mode="w"), logging.StreamHandler()])
    log = logging.getLogger("naming_gaps")
    text = Path(a.rtl).read_text()
    by_name, by_cell = load_names(a.names)
    rows = gaps(text, by_name, by_cell, ident_to_cell(by_cell, a.label, a.rtl))
    total = rtl_names.classify(text)["total"]
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    cols = ("cell", "ident", "name", "source", "clk", "kind", "detail")
    def write(p, rs):
        p.write_text("\t".join(cols) + "\n" + "".join("\t".join(str(r[c]) for c in cols) + "\n" for r in rs))
    write(out / "naming_gaps.tsv", rows)
    for c in sorted({r["clk"] for r in rows}):
        write(out / f"naming_gaps_{c}.tsv", [r for r in rows if r["clk"] == c])
    log.info("FF bits %d, without a meaning-bearing name %d (%.1f %% named)", total, len(rows), 100.0 * (total - len(rows)) / max(total, 1))
    log.info("by clock/kind: %s", dict(Counter((r["clk"], r["kind"]) for r in rows)))
    log.info("unresolved cell anchors: %d", sum(r["cell"] == "?" for r in rows))
    log.info("RESULT %s", "PASS: 100 % named" if not rows else f"FAIL: {len(rows)} FF bits unnamed -> {out}/naming_gaps.tsv")
    sys.exit(1 if rows else 0)


if __name__ == "__main__":
    main()
