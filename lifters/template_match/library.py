"""Template library + strip/match/scan/coverage over any graph satisfying the protocol in graph.py.
Templates keyed by (n_leaves, hops, canonical tt); tt/canon stored as hex (no int-to-str limit)."""
import json
from concurrent.futures import ThreadPoolExecutor

from .truthtable import canonical_tt, reduce_tt, verify_perm


class Library:
    """Templates keyed by (n_leaves, hops, canonical tt).  tt/canon stored as hex (no int-to-str limit)."""

    def __init__(self, templates=None, meta=None):
        self.templates = templates or []
        self.meta = meta or {}
        self.index = {}
        for t in self.templates:
            self.index[(t["n_leaves"], t["hops"], t["canon_hex"])] = t

    @classmethod
    def from_raw(cls, raw, meta=None):
        """raw: dicts {source, kind, ff, n_leaves, hops, tt}; dedup on canonical tt, keep every source."""
        by = {}
        skipped = []
        for r in raw:
            c = canonical_tt(r["tt"], r["n_leaves"])
            if c is None:
                skipped.append(r["source"])
                continue
            key = (r["n_leaves"], r["hops"], f"{c[0]:x}")
            t = by.setdefault(key, dict(n_leaves=r["n_leaves"], hops=r["hops"], canon_hex=key[2],
                                        tt_hex=f"{r['tt']:x}", sources=[]))
            t["sources"].append(dict(source=r["source"], kind=r["kind"], ff=r["ff"]))
        out = sorted(by.values(), key=lambda t: (t["hops"], t["n_leaves"], int(t["canon_hex"], 16)))
        return cls(out, dict(meta or {}, uncanonicalisable=skipped))

    def save(self, path):
        json.dump(dict(self.meta, n_templates=len(self.templates), templates=self.templates),
                  open(path, "w"), indent=1)

    @classmethod
    def load(cls, path):
        d = json.load(open(path))
        for t in d["templates"]:
            t.setdefault("hops", 0)
        return cls(d["templates"], {k: v for k, v in d.items() if k != "templates"})

    @property
    def max_hops(self):
        return max((t["hops"] for t in self.templates), default=0)


def strip_specimen(g, name, kind, max_hops=4, min_leaves=2, max_leaves=8):
    """Templates of one specimen: per FF, the shallowest hop depth whose cone leaves are all 'pad'.
    Returns (raw templates, skip) with skip = {counts..., detail: {ff cell: reason}}."""
    out = []
    skip = dict(no_all_pad=0, trivial=0, cyclic=0, const=0, too_wide=0, detail={})

    def rej(F, why):
        skip[why] += 1
        skip["detail"][F["name"]] = why

    for q, F in g.ff.items():
        d = F["d"]
        if g.has_cycle(d):
            rej(F, "cyclic")
            continue
        for hops in range(max_hops + 1):
            leaves = sorted(g.support(d, hops))
            if all(g.kind(s) == "pad" for s in leaves):
                break
        else:
            rej(F, "no_all_pad")
            continue
        if not leaves:
            rej(F, "const")
            continue
        if len(leaves) > max_leaves:
            rej(F, "too_wide")
            continue
        tt, keep = reduce_tt(g.cone_tt(d, leaves, hops), len(leaves))
        if len(keep) < min_leaves:
            rej(F, "trivial")
            continue
        out.append(dict(source=name, kind=kind, ff=F["name"], n_leaves=len(keep), hops=hops, tt=tt))
    return out, skip


# ---- matching --------------------------------------------------------------------------------
def match_ff(g, lib, ff_q, max_leaves=8, min_leaves=2):
    """Match one FF's D-cone.  Returns a result dict; status in matched / unmatched / too_wide /
    trivial / cyclic / const.  Each hit is verified row-by-row against the template."""
    F = g.ff[ff_q]
    d = F["d"]
    res = dict(ff=F["name"], q=ff_q)
    if g.has_cycle(d):
        return dict(res, status="cyclic")
    if not g.support(d, 0):
        return dict(res, status="const")
    hits, widest = [], 0
    for hops in range(lib.max_hops + 1):
        leaves = sorted(g.support(d, hops))
        widest = max(widest, len(leaves))
        if len(leaves) > max_leaves:
            continue
        tt = g.cone_tt(d, leaves, hops)
        tt, keep = reduce_tt(tt, len(leaves))
        leaves = [leaves[i] for i in keep]
        k = len(leaves)
        if k < min_leaves:
            continue
        c = canonical_tt(tt, k)
        if c is None:
            res["uncanonicalisable"] = True
            continue
        t = lib.index.get((k, hops, f"{c[0]:x}"))
        if t is None:
            continue
        # cone leaf c_order[p] and template leaf t_order[p] share canonical position p
        t_tt = int(t["tt_hex"], 16)
        t_c = canonical_tt(t_tt, k)
        order = [0] * k
        for p in range(k):
            order[c[1][p]] = t_c[1][p]
        ok = verify_perm(t_tt, tt, k, order)
        hits.append(dict(t=t, hops=hops, leaves=leaves, k=k, verified=ok))
    if not hits:
        if widest > max_leaves:
            return dict(res, status="too_wide", n_leaves=widest)
        if widest < min_leaves:
            return dict(res, status="trivial", n_leaves=widest)
        return dict(res, status="unmatched", n_leaves=widest)
    best = max(hits, key=lambda h: (h["k"], -h["hops"]))
    luts, ffs = g.cone_nodes(d, best["hops"])
    return dict(res, status="matched", n_leaves=best["k"], hops=best["hops"], template=best["t"]["canon_hex"],
                sources=[s["source"] for s in best["t"]["sources"]], kinds=sorted({s["kind"] for s in best["t"]["sources"]}),
                verified=best["verified"], n_hits=len(hits), luts=sorted(luts), ffs=sorted(ffs | {F["name"]}))


def scan(g, lib, workers=8, max_leaves=8, only=None):
    """match_ff over every FF (threads; the graph is read-only)."""
    qs = [q for q in g.ff if only is None or q in only]
    with ThreadPoolExecutor(workers) as ex:
        return list(ex.map(lambda q: match_ff(g, lib, q, max_leaves), qs))


def coverage(results):
    """LUT/FF coverage; each cell is attributed to the widest match that claims it."""
    claimed_l, claimed_f = {}, {}
    ms = sorted((r for r in results if r["status"] == "matched"), key=lambda r: -r["n_leaves"])
    for r in ms:
        for n in r["luts"]:
            claimed_l.setdefault(n, r["template"])
        for n in r["ffs"]:
            claimed_f.setdefault(n, r["template"])
    by = {}
    for n, t in claimed_l.items():
        by.setdefault(t, dict(luts=0, ffs=0))["luts"] += 1
    for n, t in claimed_f.items():
        by.setdefault(t, dict(luts=0, ffs=0))["ffs"] += 1
    return claimed_l, claimed_f, by
