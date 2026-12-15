#!/usr/bin/env python3.15t
"""Convert an nNNNN-keyed nets.tsv to stable anchors (#210).

  nets_tsv_rekey.py --tsv OLD.tsv --out NEW.tsv [--old-db DB --label L | --old-verilog V.v] [--new-db DB --label L]

Old lift source (what maps nNNNN -> driver):
  --old-db       pluribus DB of the lift the names were written against: exact (ffs.q / luts.z / pad_map).
  --old-verilog  recovered Verilog of that lift (verilog.py output): FF aliases, positionally named LUTs,
                 pad port comments; LUTs renamed after their net fall back to a cell id quoted in the notes.
  neither        nothing can be mapped: every row is flagged unanchored.
Rows that cannot be anchored are written as '#UNANCHORED<TAB>reason<TAB>original row' (loader skips comments).
--new-db: also checks each anchor resolves in the current lift.  Log: tmp/logs/nets_tsv_rekey.log.
"""
import argparse
import re
import sqlite3
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
POS = r"r\d+c\d+_[A-D]k\d"


def read_rows(path):
    head, rows = [], []
    for ln in Path(path).read_text().splitlines():
        if not ln.strip() or ln.startswith("#"):
            head.append(ln)
            continue
        rows.append(ln.split("\t"))
    return head, rows


def db_map(path, label):
    """old net id -> anchor from an old lift DB."""
    c = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    bs = c.execute("select id from bitstreams where label=?", (label,)).fetchone()
    if not bs:
        sys.exit(f"{path}: label {label} not found")
    m = {}
    for cell, q in c.execute("select cell,q from ffs where bitstream=? and q is not null", bs):
        m.setdefault(q, (f"{cell}.Q", "old-db"))
    for cell, z in c.execute("select cell,z from luts where bitstream=? and z is not null", bs):
        m.setdefault(z, (f"{cell}.F", "old-db"))
    for pin, ni, no in c.execute("select pin,net_in,net_out from pad_map where bitstream=?", bs):
        m.setdefault(ni or no, (f"pin:{pin}", "old-db"))
    return lambda row: m.get(row[0])


def verilog_map(path):
    """row -> anchor from recovered Verilog text."""
    asg = {}
    pad = {}
    for ln in Path(path).read_text().splitlines():
        s = ln.strip()
        if m := re.match(r"assign\s+(\w+)\s*=\s*(.*?);\s*//\s*(.*)$", s):
            asg.setdefault(m.group(1), []).append((m.group(2).strip(), m.group(3).strip()))
        if m := re.search(r"//\s*pin\s+(\d+)\s+net\s+(\w+)", s):
            pad[m.group(2)] = int(m.group(1))

    def drv(ident, depth=0):
        """(anchor, how, positional) for the single driver of ident, or None."""
        e = asg.get(ident, [])
        if len(e) != 1 or depth > 4:
            return None
        expr, cm = e[0]
        if m := re.fullmatch(r"clk_\d+__(r\d+c\d+_[A-D]\d)", expr):
            return f"ff_{m.group(1)}.Q", "verilog-ff", True
        if cm.startswith("Q output") and re.fullmatch(r"\w+", expr):
            return drv(expr, depth + 1)
        if m := re.match(r"lut_(" + POS + r")\s+init", cm):
            return f"lut_{m.group(1)}.F", "verilog-lut", True
        return None

    def f(row):
        key, name, notes = row[0], row[1], row[7] if len(row) > 7 else ""
        for ident in (name, key):
            d = drv(ident)
            if d:
                return d[0], d[1]
            if ident in asg and any(c.startswith("lut_") and "init" in c for _, c in asg[ident]):
                hit = set(re.findall(r"(?:Driver\s*=\s*|Driven by LUT\s*)(?:lut_)?(" + POS + ")", notes))
                if len(hit) == 1:
                    return f"lut_{hit.pop()}.F", "notes-lut"
                return None
        if key in pad:
            return f"pin:{pad[key]}", "verilog-pad"
        return None
    return f


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tsv", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--old-db")
    ap.add_argument("--old-verilog")
    ap.add_argument("--new-db")
    ap.add_argument("--label", default="V07")
    a = ap.parse_args()

    log = open(REPO / "tmp/logs/nets_tsv_rekey.log", "w")

    def say(m):
        print(m)
        log.write(m + "\n")

    if a.old_db:
        mapper = db_map(a.old_db, a.label)
    elif a.old_verilog:
        mapper = verilog_map(a.old_verilog)
    else:
        say("no old lift source: rows can only be flagged, none can be anchored")
        mapper = lambda row: None  # noqa: E731
    new_ff = new_lut = new_pad = None
    if a.new_db:
        c = sqlite3.connect(f"file:{a.new_db}?mode=ro", uri=True)
        bs = c.execute("select id from bitstreams where label=?", (a.label,)).fetchone()
        new_ff = {r[0] for r in c.execute("select cell from ffs where bitstream=?", bs)}
        new_lut = {r[0] for r in c.execute("select cell from luts where bitstream=?", bs)}
        new_pad = {r[0] for r in c.execute("select pin from pad_map where bitstream=?", bs)}

    head, rows = read_rows(a.tsv)
    out, stat, seen = list(head), Counter(), {}
    for row in rows:
        if not re.fullmatch(r"n\d+", row[0]):
            out.append("\t".join(row))
            stat["already-anchored"] += 1
            continue
        r = mapper(row)
        reason = "no driver recovered from old lift" if r is None else None
        if r:
            anchor, how = r
            if new_ff is not None:
                cell = anchor.split(".")[0]
                ok = (int(anchor[4:]) in new_pad if anchor.startswith("pin:")
                      else cell in (new_ff if cell.startswith("ff_") else new_lut))
                if not ok:
                    reason = f"anchor {anchor} not present in new lift"
            if reason is None and anchor in seen:
                reason = f"anchor {anchor} already used by {seen[anchor]}"
        if reason:
            out.append(f"#UNANCHORED\t{reason}\t" + "\t".join(row))
            stat["unanchored: " + reason.split(" ")[0] + " " + reason.split(" ")[1]] += 1
            continue
        seen[anchor] = row[1]
        stat["anchored " + how] += 1
        out.append("\t".join([anchor] + row[1:]))
    Path(a.out).write_text("\n".join(out) + "\n")
    say(f"{len(rows)} rows -> {a.out}")
    for k, v in sorted(stat.items()):
        say(f"  {k}: {v}")
    say(f"  anchored total: {sum(v for k, v in stat.items() if k.startswith('anchored'))}")


if __name__ == "__main__":
    main()
