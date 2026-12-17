#!/usr/bin/env python3.15t
"""Naming worklist + coverage gate: every FF bit and every combinational wire of the emitted RTL without a meaning-bearing name (rtl_names.MEANING).

    python3.15t scripts/naming_gaps.py [--ffs|--wires] [--rtl tmp/stage/V07/V07_rtl.v] [--names tmp/stage/V07/names.anchored.tsv] [--out DIR]

- Default = both gates; --ffs / --wires selects one.  Exit 1 while any gap remains.
- Wires: <out>/wire_gaps.tsv, one row per wire (arith vector = one row, anchor of its LSB sum net): ident, kind, net, anchor,
  expr (assign RHS / primitive pin, 200 chars), readers.  kind lut|net|ofx|arith|spec|other.  Net ids are not stable: anchors never use them.

- One row per FF bit: cell anchor (for analyst annotations), RTL identifier, current name/source, clock, name detail, kind.
- kind: `sync` (CDC stage) / `stage` (shift-chain stage) / `ff`; sync and stage names can derive from their head.
- Writes <out>/naming_gaps.tsv and per-clock worklists; exit 1 while any gap remains (the 100 % naming gate).
Log: tmp/logs/naming_gaps.log
"""
import argparse
import json
import logging
import re
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO))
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


WIRE = re.compile(r"^[ \t]+wire (?P<w>\[\d+:\d+\] )?(?P<ids>\w+(?:, \w+)*);(?P<cm>[^\n]*)$", re.M)
KINDS = ((r"lut_r\d+c\d+_\w+$", "lut"), (r"ofx\d_r\d+c\d+_\w+$", "ofx"), (r"(?:add|sub|cmp)_\d+(?:_ge)?$", "arith"),
         (r"spec_\w+$", "spec"), (r"n\d+$", "net"))
COLS_W = ("ident", "kind", "net", "anchor", "expr", "readers")


def wire_kind(ident):
    return next((k for rx, k in KINDS if re.match(rx, ident)), "other")


def wire_gaps(text, resolve, chain_sums=None):
    """Combinational wires without a meaning-bearing tag -> rows.  resolve(ident, kind, sums) -> (net, anchor).
    chain_sums: {vector wire: [sum net of bit i]} from the simplifier report."""
    m0 = re.search(r"^module \w+", text, re.M)
    end = text.find("\nendmodule", m0.start())
    body = text[m0.start():end]
    code = "\n".join(ln.partition("//")[0] for ln in body.split("\n"))
    named = set(re.findall(r"^\s+(?:input|output|inout)\s+wire\s+(?:\[\d+:\d+\]\s+)?(\w+)", body, re.M))
    named |= {d for d, tg in re.findall(r"^\s+(?:reg|wire)\s+(?:\[\d+:\d+\]\s+)?(\w+)\b[^;\n]*;\s*//\s*\[(\w+)\]", body, re.M)
              if tg in rtl_names.MEANING}
    rows = []
    for m in WIRE.finditer(text, m0.start(), end):
        t = rtl_names.TAG.match(m.group("cm"))
        if t and t.group(1) in rtl_names.MEANING:
            continue
        for ident in m.group("ids").split(", "):
            inv = re.search(rf"^\s*assign {ident} = ~(\w+);", body, re.M) if ident.endswith("__inv") else None
            if inv and inv.group(1) in named:   # FF control inverter of a named net (verilog.py, #258)
                continue
            kind = wire_kind(ident)
            sums = (chain_sums or {}).get(ident)
            net, anchor = resolve(ident, kind, sums)
            if kind == "arith" and ident.endswith("_ge"):
                anchor = f"(follows vector {ident[:-3]})"
            a = re.search(rf"^\s*assign {ident}(?:\[\d+\])? = (.*?);", body, re.M | re.S)
            pin = re.search(rf"\.(\w+)\(\s*{ident}\s*\)", code)
            if pin and not a:
                st = code[code.rfind(";", 0, pin.start()) + 1:pin.start()]
                insts = re.findall(r"(\w+)\s*\(\s*\.", st + ".")
                expr = f"{st.split()[0]}.{pin.group(1)} of {insts[-1] if insts else '?'}" if st.split() else ""
            else:
                expr = a.group(1) if a else ""
            lhs = len(re.findall(rf"^\s*assign {ident}\b", code, re.M))
            rd = len(re.findall(rf"\b{ident}\b", code)) - 1 - lhs
            vec = " (vector name applies)" if kind == "arith" and not ident.endswith("_ge") else ""
            rows.append(dict(ident=ident, kind=kind + vec, net=net or "?", anchor=anchor or "?",
                             expr=" ".join(expr.split())[:200], readers=max(rd, 0)))
    return rows


def net_lookup(ident, luts, by_name, nets_all):
    """RTL identifier -> DB net id: LUT cell .F, stored net name (unconfirmed names carry a `spec_` marker), or a raw net id."""
    if ident in luts:
        return luts[ident]["z"]
    if ident in by_name:
        return by_name[ident]
    if ident.startswith("spec_") and ident[5:] in by_name:
        return by_name[ident[5:]]
    return ident if ident in nets_all or re.fullmatch(r"n\d+", ident) else None


def db_resolver(label, report):
    """ident -> (net id, anchor) from the DB lift: lut/ofx cell -> .F; nN raw ids; names via net_names; arith via LSB sum."""
    import dbtools
    dbtools.use_board_db(label)
    import db
    import name_cones as NC
    from sqlalchemy import text as sql
    with db.engine().connect() as conn:
        bs = conn.execute(sql("select id from bitstreams where label=:l"), {"l": label}).scalar()
        lift = NC.load_lift(conn, bs)
        by_name = {n: net for net, (n, _s) in lift.net_names.items()}
        pin_of = {(p["net_in"] or p["net_out"]): p["pin"] for p in lift.pads if p["net_in"] or p["net_out"]}
        nets = {n for rs in (lift.wire_nets,) for ns in rs.values() for n in ns}
        wires = NC.wire_anchors(conn, bs, nets)
    nets_all = set(nets)

    def net_of(ident):
        return net_lookup(ident, lift.luts, by_name, nets_all)

    def resolve(ident, kind, sums):
        if kind == "arith" and sums is not None:
            net = next((net_of(s) or s for s in sums if s), None)
        else:
            net = net_of(ident)
        a = NC.net_anchor_for(lift, net, pin_of, wires) if net else None
        return net, (f"wire:{a}" if a and re.match(r"^R\d+C\d+_", a) else a)   # analyst grammar needs the wire: base
    return resolve


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rtl", default=str(REPO / "tmp/stage/V07/V07_rtl.v"))
    ap.add_argument("--names", default=str(REPO / "tmp/stage/V07/names.anchored.tsv"))
    ap.add_argument("--out", default=str(REPO / "tmp/naming"))
    ap.add_argument("--label", default="V07")
    ap.add_argument("--ffs", action="store_true", help="FF gate only")
    ap.add_argument("--wires", action="store_true", help="wire gate only")
    a = ap.parse_args()
    do_ff, do_wire = a.ffs or not a.wires, a.wires or not a.ffs
    LOG.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                        handlers=[logging.FileHandler(LOG, mode="w"), logging.StreamHandler()])
    log = logging.getLogger("naming_gaps")
    text = Path(a.rtl).read_text()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    fail = 0
    if do_ff:
        by_name, by_cell = load_names(a.names)
        rows = gaps(text, by_name, by_cell, ident_to_cell(by_cell, a.label, a.rtl))
        total = rtl_names.classify(text)["total"]
        cols = ("cell", "ident", "name", "source", "clk", "kind", "detail")

        def write(p, rs):
            p.write_text("\t".join(cols) + "\n" + "".join("\t".join(str(r[c]) for c in cols) + "\n" for r in rs))
        write(out / "naming_gaps.tsv", rows)
        for c in sorted({r["clk"] for r in rows}):
            write(out / f"naming_gaps_{c}.tsv", [r for r in rows if r["clk"] == c])
        log.info("FF bits %d, without a meaning-bearing name %d (%.1f %% named)", total, len(rows), 100.0 * (total - len(rows)) / max(total, 1))
        log.info("by clock/kind: %s", dict(Counter((r["clk"], r["kind"]) for r in rows)))
        log.info("unresolved cell anchors: %d", sum(r["cell"] == "?" for r in rows))
        log.info("RESULT FF %s", "PASS: 100 % named" if not rows else f"FAIL: {len(rows)} FF bits unnamed -> {out}/naming_gaps.tsv")
        fail += bool(rows)
    if do_wire:
        rep = json.loads(Path(a.rtl).with_name(f"{a.label}_rtl_report.json").read_text())
        sums = {c["wire"]: c["sums"] for c in rep.get("chains", []) if c.get("wire")}
        wrows = wire_gaps(text, db_resolver(a.label, rep), sums)
        (out / "wire_gaps.tsv").write_text("\t".join(COLS_W) + "\n" + "".join("\t".join(str(r[c]) for c in COLS_W) + "\n" for r in wrows))
        log.info("wires without a meaning-bearing name %d; by kind %s", len(wrows), dict(Counter(r["kind"].split(" ")[0] for r in wrows)))
        log.info("wire rows without anchor: %d", sum(r["anchor"] == "?" for r in wrows))
        log.info("RESULT WIRE %s", "PASS: every wire named" if not wrows else f"FAIL: {len(wrows)} wires unnamed -> {out}/wire_gaps.tsv")
        fail += bool(wrows)
    sys.exit(1 if fail else 0)


if __name__ == "__main__":
    main()
