#!/usr/bin/env python3.15t
"""FF naming metric on emitted RTL text (#248).  Names are applied once, by verilog.py from the DB (naming.py).

Each `reg` declaration comment starts with `[source]` (analyst|board|spi|pads|structure|llm|auto) when the DB held a name.
Metric (FF bits): meaning-bearing (identifier from spi|pads|analyst|board) / structure / llm (comment only) / positional.
"""
import re
from collections import Counter

MEANING = ("analyst", "board", "spi", "pads", "derived", "clock", "prim")
DECL = re.compile(r"^[ \t]+reg (?P<w>\[\d+:\d+\] )?(?P<id>\w+)\b[^;]*;(?P<cm>[^\n]*)$", re.M)
SRC = re.compile(r"\bsrc=([\w,-]+)")      # per-bit source tags of a simplifier word vector, LSB first
TAG = re.compile(r"^\s*//\s*\[(\w+)\]")


def classify(text):
    """-> dict(total, meaning_bearing, by_source_<s>..., structure, llm, positional) in FF bits."""
    out = Counter()
    m0 = re.search(r"^module \w+", text, re.M)
    e = text.find("\nendmodule", m0.start()) if m0 else -1
    for m in DECL.finditer(text, m0.start() if m0 else 0, e if e > 0 else len(text)):
        w = re.match(r"\[(\d+):(\d+)\]", m.group("w") or "")
        n = abs(int(w.group(1)) - int(w.group(2))) + 1 if w else 1
        t = TAG.match(m.group("cm"))
        vs = SRC.search(m.group("cm"))
        for src in (vs.group(1).split(",") if vs else [t.group(1) if t else None] * n):
            out["total"] += 1
            if src in MEANING:
                out["meaning_bearing"] += 1
                out["by_source_" + src] += 1
            elif src == "structure":
                out["structure"] += 1
            elif src == "llm":
                out["llm"] += 1
            else:
                out["positional"] += 1
    keys = ("total", "meaning_bearing", *(f"by_source_{s}" for s in MEANING), "structure", "llm", "positional")
    return {k: out.get(k, 0) for k in keys}


def summary(c):
    return (f"FF naming: total {c['total']}  meaning-bearing(spi|pads|analyst|board) {c['meaning_bearing']} "
            f"(analyst {c['by_source_analyst']} board {c['by_source_board']} spi {c['by_source_spi']} pads {c['by_source_pads']})  "
            f"structure {c['structure']}  llm(comment only) {c['llm']}  positional {c['positional']}")


def ref_map(text):
    """Bit name -> RTL expression: a scalar reg/wire by its identifier, a word-vector bit (`bits=` tag, index i) as `id[i]`.
    Lets sims and checks probe by the durable analyst names instead of positional identifiers."""
    out = {}
    for m in re.finditer(r"^[ \t]+(?:reg|wire) (?P<w>\[\d+:\d+\] )?(?P<id>\w+)\b[^;]*;(?P<cm>[^\n]*)$", text, re.M):
        b = re.search(r"\bbits=([\w,\[\]]+)", m.group("cm"))
        if m.group("w") and b:
            for i, bn in enumerate(b.group(1).split(",")):
                out.setdefault(bn, f"{m.group('id')}[{i}]")
        out.setdefault(m.group("id"), m.group("id"))
    return out
