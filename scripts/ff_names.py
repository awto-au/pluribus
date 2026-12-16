"""Positional FF name -> identifier in the emitted RTL (#248): one resolver for the scripts that probe FFs by position.

Positional keys: `reg_r5c5_7` (= spec_reg_r5c5_7 = reg_r5c5[7]) = tile r5c5, slice A..D x 2 + k.
Chain: key -> cell (rule) -> raw identifier (<raw>.ffs.tsv written by verilog.py) -> final identifier
(report emit_stats.ff_renames), then `vec[i]` when the simplifier packed the FF into a word vector/FSM.
Without a sidecar the raw is positional and the key is its own identifier.
"""
import json
import re
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def key_of(name):
    """spec_reg_r5c6_5 / reg_r5c6[5] / spec_reg_r5c6_5_reg -> reg_r5c6_5."""
    s = re.sub(r"[^A-Za-z0-9_]+", "_", name or "").strip("_")
    s = s[5:] if s.startswith("spec_") else s
    return s[:-4] if s.endswith("_reg") else s


def key_of_cell(cell):
    m = re.match(r"^ff_r(\d+)c(\d+)_([A-D])([01])$", cell)
    return f"reg_r{m[1]}c{m[2]}_{(ord(m[3]) - 65) * 2 + int(m[4])}" if m else None


def raw_idents(raw):
    """{positional key: register identifier in the raw lift}; {} for a positional raw (no sidecar)."""
    out = {}
    side = Path(raw).with_suffix(".ffs.tsv")
    if side.exists():
        for l in side.read_text().splitlines():
            cell, ident = l.split("\t")
            k = key_of_cell(cell)
            if k:
                out[k] = ident
    return out


def load(label, raw=None, report=None):
    """-> resolve(name) -> identifier usable in the simplified RTL (None when the FF is unknown)."""
    raw = Path(raw) if raw else _first(REPO, f"tmp/board_loop/{label}/{label}.v")
    report = Path(report) if report else REPO / f"tmp/stage/{label}/{label}_rtl_report.json"
    key_raw = raw_idents(raw)
    ren, at = {}, {}
    if report.exists():
        st = json.loads(report.read_text())["emit_stats"]
        ren = st.get("ff_renames", {})
        for v in list(st.get("vectors", [])) + list(st.get("fsms", [])):
            for i, q in enumerate(v["bits"]):
                at[q] = f"{v['name']}[{i}]"

    def resolve(name):
        k = key_of(name)
        ident = key_raw.get(k) if key_raw else "spec_" + k
        if ident is None:
            return None
        ident = ren.get(ident, ident)
        return at.get(ident, ident)
    return resolve


def _first(repo, rel):
    for base in (repo, *[p for p in repo.parents if (p / "schema.py").exists()]):
        if (base / rel).exists():
            return base / rel
    return repo / rel
