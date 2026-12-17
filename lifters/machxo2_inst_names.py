"""Meaning-bearing primitive instance names for the simplified RTL (#255).

Rule: name = u_<stem of the nets the instance drives>[_suffix]; else the stem of its data inputs; else keep.
The old positional name stays in a trailing `// was <old>` comment; `lookup()` reads it back for testbenches.
"""
import re

MEANING = ("analyst", "board", "spi", "pads", "derived", "clock", "prim")
# prim -> (output pin groups tried in order, input data pin regex, name suffix)
PRIMS = {
    "DPR16X4C": ([r"DO\d+"], r"DI\d+", "_dly"),
    "DP8KC": ([r"DO[AB]\d+"], r"DI[AB]\d+", "_ebr"),
    "PDPW8KC": ([r"DO\d+"], r"DI\d+", "_ebr"),
    "CCU2D": ([r"S\d", r"COUT"], r"[AB]\d", "_ccu2"),
    "ODDRXE": ([r"Q"], r"D\d", "_oddr"),
    "EHXPLLJ": ([], r"(?!)", ""),
}
_HEAD = re.compile(r"^    (\w+)\b\s*(#\s*\()?", re.M)
_NET = re.compile(r"^\s*([A-Za-z_]\w*)\s*(?:\[[^\]]*\])?\s*$")
_DECL = re.compile(r"^\s*(?:wire|reg)\b[^;\n]*?\b(\w+)\s*(?:=[^;\n]*)?;[ \t]*//\s*(?:\[(\w+)\])?([^\n]*)", re.M)
_TOK = re.compile(r"\d+|[^\d]+")


def _balanced(text, i):
    """Index just past the ')' matching the '(' at text[i]; quotes skipped."""
    depth, q = 0, False
    while i < len(text):
        ch = text[i]
        if ch == '"':
            q = not q
        elif not q:
            depth += ch == "("
            depth -= ch == ")"
            if depth == 0:
                return i + 1
        i += 1
    raise ValueError("unbalanced parentheses")


def instances(text):
    """-> [dict(prim, name, name_span, end, pins{pin: expr})] for the PRIMS instances of the module."""
    out = []
    for m in _HEAD.finditer(text):
        if m.group(1) not in PRIMS:
            continue
        i = m.end()
        if m.group(2):
            i = _balanced(text, m.end() - 1)
        n = re.compile(r"\s*(\w+)\s*\(").match(text, i)
        if not n:
            continue
        end = _balanced(text, n.end() - 1)
        pins = {p.group(1): p.group(2).strip()
                for p in re.finditer(r"\.(\w+)\s*\(([^()]*)\)", text[n.end() - 1:end])}
        out.append(dict(prim=m.group(1), name=n.group(1), name_span=n.span(1), end=end, pins=pins))
    return out


def meaning_nets(text):
    """Names declared with a MEANING tag (or a vector `src=` list containing one)."""
    ok = set()
    for m in _DECL.finditer(text):
        src = re.search(r"\bsrc=([\w,-]+)", m.group(3))
        if m.group(2) in MEANING or (src and any(s in MEANING for s in src.group(1).split(","))):
            ok.add(m.group(1))
    return ok


def stem(nets):
    """-> (stem, "lo_hi" of the last varying digit run or ""): equal tokens kept, varying digits dropped, cut at a varying word."""
    nets = sorted(set(nets))
    if not nets:
        return None, ""
    if len(nets) == 1:
        return nets[0], ""
    toks = [_TOK.findall(n) for n in nets]
    res, rng = [], ""
    for i in range(min(map(len, toks))):
        col = {t[i] for t in toks}
        if len(col) == 1:
            res.append(col.pop())
        elif all(c.isdigit() for c in col):
            v = sorted(map(int, col))
            rng = f"{v[0]}_{v[-1]}"
        else:
            break
    s = re.sub(r"_+", "_", "".join(res)).strip("_")
    return (s, rng) if len(re.findall(r"[A-Za-z]", s)) >= 3 else (None, "")


def _nets(pins, rx, good):
    out = []
    for p, e in pins.items():
        m = _NET.match(e)
        if re.fullmatch(rx, p) and m and m.group(1) in good:
            out.append(m.group(1))
    return out


def propose(inst, good):
    """-> (stem, range) from the output nets, else the data-input nets; (None, "") when neither is meaning-bearing."""
    outs, ins, _ = PRIMS[inst["prim"]]
    for grp in outs:
        s = stem(_nets(inst["pins"], grp, good))
        if s[0]:
            return s
    return stem(_nets(inst["pins"], ins, good))


def _compose(prim, s, rng):
    if prim == "ODDRXE":
        return "u_" + re.sub(r"_?oddr_q$", "", s) + "_oddr"
    suf = "" if re.search(r"(dly|delay|ebr|ccu2)$", s, re.I) else PRIMS[prim][2]
    return f"u_{s}" + (f"_{rng}" if rng else "") + suf


def rename_instances(text):
    """-> (new text, {old: new}).  Stems shared by several instances get their digit range; leftovers _2, _3 (sorted by old name)."""
    insts = sorted(instances(text), key=lambda i: i["name"])
    good = meaning_nets(text)
    taken = set(re.findall(r"\b\w+\b", text)) - {i["name"] for i in insts}
    prop = {i["name"]: propose(i, good) for i in insts if i["prim"] != "EHXPLLJ"}
    shared = {}
    for i in insts:
        s, _ = prop.get(i["name"], (None, ""))
        if s:
            shared[(i["prim"], s)] = shared.get((i["prim"], s), 0) + 1
    new = {}
    for inst in insts:
        old, prim = inst["name"], inst["prim"]
        s, rng = prop.get(old, (None, ""))
        if not s:
            continue
        base = _compose(prim, s, rng if shared[(prim, s)] > 1 else "")
        n, k = base, 2
        while n in taken:
            n, k = f"{base}_{k}", k + 1
        taken.add(n)
        new[old] = n
    plls = [i for i in insts if i["prim"] == "EHXPLLJ"]
    for i in plls:
        n = "u_pll" if len(plls) == 1 else "u_pll_" + re.sub(r"^pll_", "", i["name"])
        if n not in taken:
            taken.add(n)
            new[i["name"]] = n
    for inst in sorted(insts, key=lambda i: -i["name_span"][0]):
        old = inst["name"]
        if old not in new:
            continue
        a, b = inst["name_span"]
        semi = re.compile(r"\s*;").match(text, inst["end"])
        e = semi.end() if semi else inst["end"]
        text = text[:a] + new[old] + text[b:e] + f"  // was {old}" + text[e:]
    return text, new



def lookup(text, old):
    """Current name of the instance once called `old` (identity when not renamed)."""
    tag = re.compile(rf"\s*;\s*// was {re.escape(old)}\b")
    return next((i["name"] for i in instances(text) if tag.match(text, i["end"])), old)
