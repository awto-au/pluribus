#!/usr/bin/env python3.15t
"""Apply name_cones anchored names to simplified RTL text (#248).  Used by machxo2_simplify.py --names.

  names.anchored.tsv: anchor, kind, name, source, confidence, detail, alias
  FF identifier  : positional `spec_<old_key(alias)>` (the lift-time cell name) -> row name when confidence != speculative.
  LUT/DPRAM net  : `<cell>.F` anchors, identifier = cell id.
  speculative (llm) names go in the declaration comment only.  `// rXcY_N` keeps the positional anchor visible.
Metric (FFs): meaning-bearing = identifier from spi|pads|analyst; structure; llm = comment only; positional = no name.
"""
import re
from collections import Counter
from pathlib import Path

KEYWORDS = {"module", "endmodule", "input", "output", "inout", "wire", "reg", "assign", "always", "begin", "end", "if",
            "else", "case", "endcase", "default", "initial", "posedge", "negedge", "parameter", "localparam", "integer",
            "function", "endfunction", "task", "endtask", "generate", "endgenerate", "for", "while", "or", "and", "not",
            "xor", "nand", "nor", "buf", "supply0", "supply1", "tri", "real", "time", "event", "force", "release"}
MEANING = ("analyst", "spi", "pads")
DECL = re.compile(r"^(?P<ind>[ \t]+)reg (?P<w>\[\d+:\d+\] )?(?P<id>\w+)(?P<init> = [^;]*)?;(?P<cm>[^\n]*)$", re.M)
WIRE = re.compile(r"^[ \t]+wire (?:\[\d+:\d+\] )?(\w+);", re.M)


def old_key(s):
    s = re.sub(r"[^A-Za-z0-9_]+", "_", s or "").strip("_")
    return s[5:] if s.startswith("spec_") else s


def read_rows(path):
    rows = []
    for ln in Path(path).read_text().splitlines():
        if ln.startswith("#") or not ln.strip():
            continue
        c = (ln.split("\t") + [""] * 7)[:7]
        rows.append(dict(anchor=c[0], kind=c[1], name=c[2], source=c[3], conf=c[4], detail=c[5], alias=c[6]))
    return rows


def _valid(name):
    n = re.sub(r"[^A-Za-z0-9_$]+", "_", name).strip("_")
    if not n:
        return None
    return "n_" + n if n[0].isdigit() else n


def module_span(text):
    m = re.search(r"^module aw2\b", text, re.M)
    e = text.find("\nendmodule", m.start()) if m else -1
    return (m.start(), e) if m and e > 0 else (0, len(text))


def build(text, rows):
    """-> (rename {old ident: new ident}, info {old ident: dict(new, source, anchor, detail, conf)}, stats dict)."""
    lo, hi = module_span(text)
    decls = {m.group("id"): m for m in DECL.finditer(text, lo, hi)}
    wires = {m.group(1) for m in WIRE.finditer(text, lo, hi)}
    used = set(re.findall(r"\w+", text))
    rename, info, skipped = {}, {}, Counter()
    for r in sorted(rows, key=lambda r: (r["kind"], r["anchor"])):
        if r["kind"] == "cell":
            cands = [f"spec_{old_key(r['alias'])}"] if r["alias"] else []
            old = next((c for c in cands if c in decls and not decls[c].group("w")), None)
        elif r["anchor"].endswith(".F"):
            old = r["anchor"][:-2] if r["anchor"][:-2] in wires else None
        else:
            continue
        if old is None:
            skipped["no_match_" + r["kind"]] += 1
            continue
        d = dict(source=r["source"], anchor=r["anchor"], detail=r["detail"], conf=r["conf"], name=r["name"], new=None)
        info[old] = d
        if r["conf"] == "speculative":
            continue
        new = _valid(r["name"])
        if new in KEYWORDS or (new in used and new != old):
            sfx = re.sub(r"^\w+?_(r\d+c\d+_\w+)$", r"\1", r["anchor"].split(".")[0])
            new = f"{new}_{sfx}"
        if new is None or new in KEYWORDS or (new in used and new != old):
            skipped["collision"] += 1
            continue
        used.add(new)
        rename[old] = d["new"] = new
    return rename, info, dict(skipped)


def apply(text, rename, info):
    """Rename identifiers everywhere; rewrite FF declaration comments."""
    lo, hi = module_span(text)

    def decl(m):
        old = m.group("id")
        d = info.get(old)
        if not d:
            return m.group(0)
        pos = re.sub(r"^spec_reg_", "", old)
        det = re.sub(r"\s+", " ", d["detail"])[:400 if d["source"] == "analyst" else 150]
        tag = f"[{d['source']}] " + (f"{d['name']}: " if d["new"] is None else "") + det
        new = rename.get(old, old)
        return f"{m.group('ind')}reg {m.group('w') or ''}{new}{m.group('init') or ''};  // {pos} {tag}  | {m.group('cm').strip().lstrip('/').strip()}"

    head, mid, tail = text[:lo], DECL.sub(decl, text[lo:hi]), text[hi:]
    out = head + mid + tail
    return rename_tokens(out, rename)


def rename_tokens(text, rename):
    if not rename:
        return text
    return re.sub(r"\b\w+\b", lambda m: rename.get(m.group(0), m.group(0)), text)


def classify(text, info, rename):
    """-> dict(total, meaning_bearing{analyst,spi,pads,total}, structure, llm, positional)."""
    lo, hi = module_span(text)
    new_to = {v: info[k] for k, v in rename.items()}
    out = Counter()
    for m in DECL.finditer(text, lo, hi):
        w = re.match(r"\[(\d+):(\d+)\]", m.group("w") or "")
        n = abs(int(w.group(1)) - int(w.group(2))) + 1 if w else 1
        ident = m.group("id")
        out["total"] += n
        d = new_to.get(ident) or info.get(ident)
        if d and d["new"] == ident and d["source"] in MEANING:
            out["meaning_bearing"] += n
            out["by_source_" + d["source"]] += n
        elif d and d["new"] == ident and d["source"] == "structure":
            out["structure"] += n
        elif d and d["new"] is None and d["conf"] == "speculative":
            out["llm"] += n
        else:
            out["positional"] += n
    return {k: out.get(k, 0) for k in ("total", "meaning_bearing", "by_source_analyst", "by_source_spi", "by_source_pads",
                                       "structure", "llm", "positional")}
