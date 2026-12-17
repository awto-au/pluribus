"""Resolved names for the emitters (#248): the one reader of net_names / cell_names / name_anchors.

Priority is applied once, at write time, by scripts/name_cones.py resolve():
  analyst > board TSV (pins/nets) > spi > pads > derived > structure > auto.   llm (speculative) = comment only.
This module only maps the stored row to (identifier | None, source tag, comment); no ranking here.
"""
from dataclasses import dataclass, field

MEANING = ("analyst", "board", "spi", "pads", "derived", "clock", "prim")      # identifier carries domain meaning
PREFIXED = ("auto", "board", "clock")                       # unconfirmed names of these keep the legacy `spec_` marker


def source_tag(net_source):
    """net_names.source -> analyst | board | spi | pads | derived | clock | structure | llm | auto."""
    s = net_source or ""
    if s.startswith("name_cones:"):
        return s.split(":", 1)[1]
    if s in ("pins_tsv", "fpga_nets_tsv"):
        return "board"
    if s == "auto_clock":      # name assigned by the clock pass (reach4)
        return "clock"
    return "auto"


def ident_for(name, source, conf):
    """Identifier for a stored name, or None when the name may only appear in a comment."""
    if source == "llm":
        return None
    return f"spec_{name}" if source in PREFIXED and conf != "confirmed" else name


def note_for(name, source, desc):
    """Declaration comment: source tag, llm name (comment only), description incl. any `replaced ...` tail."""
    head = f"[{source}]"
    if source == "llm":
        head += f" {name}"
    return f"{head} {desc}".strip() if desc else head


@dataclass
class Names:
    net_ident: dict = field(default_factory=dict)    # net  -> identifier
    net_note: dict = field(default_factory=dict)     # net  -> comment (named nets only)
    cell_ident: dict = field(default_factory=dict)
    cell_note: dict = field(default_factory=dict)
    net_source: dict = field(default_factory=dict)
    cell_source: dict = field(default_factory=dict)


def load(q):
    """q(sql) -> rows with :bs_id bound (verilog.py's query helper)."""
    n = Names()
    for net, name, desc, conf, src in q("SELECT net, name, description, confidence, source FROM net_names WHERE bitstream=:bs_id"):
        tag = source_tag(src)
        n.net_source[net] = tag
        ident = ident_for(name, tag, conf)
        if ident:
            n.net_ident[net] = ident
        if tag != "auto":
            n.net_note[net] = note_for(name, tag, desc)
        elif desc:
            n.net_note[net] = desc
    cell_src = dict(q("SELECT target, source FROM name_anchors WHERE bitstream=:bs_id AND kind='cell'"))
    for cell, name, desc, conf in q("SELECT cell, name, description, confidence FROM cell_names WHERE bitstream=:bs_id"):
        tag = cell_src.get(cell, "auto")
        n.cell_source[cell] = tag
        ident = ident_for(name, tag, conf)
        if ident:
            n.cell_ident[cell] = ident
        if tag != "auto":
            n.cell_note[cell] = note_for(name, tag, desc)
    return n
