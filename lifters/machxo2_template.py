"""Family-generic core of the strip-and-match template recognizer (#188, #203).

Generic = no LE/LAB/slice/harness knowledge.  A family adapter supplies:
  - a LutGraph (LUT4 cells + FFs; carry/wide-mux cells already decomposed into LUTs)
  - a `classify(net) -> kind` callable ("pad" marks harness-stripped leaves)
Contents:
  - truth-table ops: swap_vars / apply_order / canonical_tt (P-equivalence, leaf order)
  - has_cycle (any graph), LutGraph (support, cone_tt, cone_nodes)
  - Library (templates keyed by (n_leaves, hops, canonical tt)), strip_specimen, match_ff, scan
Truth-table convention: leaf j is bit j of the row index; bit r of tt = f(row r).
"""
import itertools
import json
import threading
from concurrent.futures import ThreadPoolExecutor

CONST = {"1'b0": 0, "1'b1": 1}
MAX_ARRANGEMENTS = 5040     # 7!; canonical form gives up (None) above this


# ---- truth-table ops -------------------------------------------------------------------------
_VM, _SM = {}, {}
_LOCK = threading.Lock()


def var_mask(k, i):
    """Bit r set iff leaf i is 1 in row r."""
    key = (k, i)
    m = _VM.get(key)
    if m is None:
        m = 0
        for r in range(1 << k):
            if (r >> i) & 1:
                m |= 1 << r
        with _LOCK:
            _VM[key] = m
    return m


def _swap_masks(k, i, j):
    key = (k, i, j)
    m = _SM.get(key)
    if m is None:
        m10 = m01 = 0
        for r in range(1 << k):
            a, b = (r >> i) & 1, (r >> j) & 1
            if a and not b:
                m10 |= 1 << r
            elif b and not a:
                m01 |= 1 << r
        m = (m10, m01, (1 << j) - (1 << i))
        with _LOCK:
            _SM[key] = m
    return m


def swap_vars(tt, k, i, j):
    if i == j:
        return tt
    if i > j:
        i, j = j, i
    m10, m01, sh = _swap_masks(k, i, j)
    return (tt & ~(m10 | m01)) | ((tt & m10) << sh) | ((tt & m01) >> sh)


def apply_order(tt, k, order):
    """tt' where new leaf p is old leaf order[p]."""
    cur = list(range(k))
    for p in range(k):
        q = cur.index(order[p], p)
        if q != p:
            tt = swap_vars(tt, k, p, q)
            cur[p], cur[q] = cur[q], cur[p]
    return tt


def depends_on(tt, k, i):
    m = var_mask(k, i)
    sh = 1 << i
    return ((tt & m) >> sh) != (tt & ~m & ((1 << (1 << k)) - 1))


def reduce_tt(tt, k):
    """Drop leaves the function does not depend on.  Returns (tt', kept leaf indices)."""
    keep = [i for i in range(k) if depends_on(tt, k, i)]
    if len(keep) == k:
        return tt, keep
    out = 0
    for r in range(1 << len(keep)):
        src = sum(((r >> p) & 1) << keep[p] for p in range(len(keep)))
        out |= ((tt >> src) & 1) << r
    return out, keep


def _arrangements(labels):
    """Distinct orderings of a multiset (list of hashable labels)."""
    return set(itertools.permutations(labels))


def canonical_tt(tt, k):
    """(canonical tt, order) minimal over leaf permutations; order[p] = original leaf at position p.
    None when the tie-breaking space exceeds MAX_ARRANGEMENTS (never guessed)."""
    if k <= 1:
        return tt, list(range(k))
    c1 = [tt & var_mask(k, i) for i in range(k)]
    sig = [(c1[i].bit_count(), tuple(sorted((c1[i] & c1[j]).bit_count() for j in range(k) if j != i)))
           for i in range(k)]
    groups = {}
    for i in range(k):
        groups.setdefault(sig[i], []).append(i)
    per_group = []
    total = 1
    for s in sorted(groups):
        classes = []                         # lists of mutually swap-symmetric leaves
        for v in groups[s]:
            for cl in classes:
                if swap_vars(tt, k, cl[0], v) == tt:
                    cl.append(v)
                    break
            else:
                classes.append([v])
        sizes = [len(cl) for cl in classes]
        n = 1
        for x in range(2, sum(sizes) + 1):
            n *= x
        for sz in sizes:
            for x in range(2, sz + 1):
                n //= x
        total *= n
        if total > MAX_ARRANGEMENTS:
            return None
        labels = [ci for ci, cl in enumerate(classes) for _ in cl]
        per_group.append((classes, _arrangements(labels)))
    best = None
    for combo in itertools.product(*[sorted(a) for _, a in per_group]):
        order = []
        for (classes, _), arr in zip(per_group, combo):
            nxt = [0] * len(classes)
            for lab in arr:
                order.append(classes[lab][nxt[lab]])
                nxt[lab] += 1
        t = apply_order(tt, k, order)
        if best is None or t < best[0]:
            best = (t, order)
    return best


def permutation_tts(tt, k):
    """All truth tables reachable by permuting the k leaves (brute force; used by the Cyclone IV matcher)."""
    out = set()
    for perm in itertools.permutations(range(k)):
        pt = 0
        for i in range(1 << k):
            src_i = 0
            for j, p in enumerate(perm):
                src_i |= ((i >> j) & 1) << p
            if (tt >> src_i) & 1:
                pt |= 1 << i
        out.add(pt)
    return out


def verify_perm(tt_a, tt_b, k, order):
    """Independent row-by-row check that b(y) == a(x) with x[order[p]] = y[p] (no swap_vars)."""
    for y in range(1 << k):
        x = 0
        for p in range(k):
            x |= ((y >> p) & 1) << order[p]
        if ((tt_b >> y) & 1) != ((tt_a >> x) & 1):
            return False
    return True


# ---- graph helpers ---------------------------------------------------------------------------
def has_cycle(children_of, root):
    """Iterative DFS with an on-path set; children_of(node) -> iterable.  A revisit via a second
    non-cyclic path is not a cycle."""
    done, on_path = set(), {root}
    stack = [(root, iter(children_of(root)))]
    while stack:
        s, it = stack[-1]
        nxt = next(it, None)
        if nxt is None:
            on_path.discard(s)
            done.add(s)
            stack.pop()
            continue
        if nxt in done:
            continue
        if nxt in on_path:
            return True
        on_path.add(nxt)
        stack.append((nxt, iter(children_of(nxt))))
    return False


class LutGraph:
    """LUT4 + FF netlist.  luts: dicts {name, init (16-char MSB-first bit string or int), a,b,c,d or pins, z};
    ffs: dicts {cell|name, d, q}.  Pins that the INIT ignores are dropped; None/absent pins are const 0."""

    def __init__(self, luts, ffs, classify=None):
        self.node = {}           # z -> (cell name, pins tuple, tt over those pins)
        for L in luts:
            z = L.get("z")
            if z is None:
                continue
            if z in self.node:
                raise ValueError(f"net {z} driven by two LUTs: {self.node[z][0]} and {L.get('name')}")
            pins = L.get("pins") or [L.get(p) for p in "abcd"]
            pins = [p if p is not None else "1'b0" for p in pins]
            init = L["init"]
            init = int(init, 2) if isinstance(init, str) else init
            tt, keep = reduce_tt(init, 4)
            ps = [pins[i] for i in keep]
            # a pin tied to a constant folds into the function
            tt, ps = self._fold_consts(tt, ps)
            self.node[z] = (L.get("name") or L.get("cell") or z, tuple(ps), tt)
        self.ff = {}
        for F in ffs:
            q = F.get("q")
            if q is not None and F.get("d") is not None:
                self.ff[q] = dict(F, name=F.get("name") or F.get("cell") or q)
        self.classify = classify or (lambda n: "pad")

    @staticmethod
    def _fold_consts(tt, ps):
        k = len(ps)
        while True:
            idx = next((i for i, p in enumerate(ps) if p in CONST), None)
            if idx is None:
                return tt, ps
            v = CONST[ps[idx]]
            out = 0
            n2 = 0
            for r in range(1 << k):
                if ((r >> idx) & 1) != v:
                    continue
                lo = r & ((1 << idx) - 1)
                hi = r >> (idx + 1)
                out |= ((tt >> r) & 1) << (lo | (hi << idx))
                n2 += 1
            ps = ps[:idx] + ps[idx + 1:]
            tt, k = out, k - 1
            tt, keep = reduce_tt(tt, k)
            ps = [ps[i] for i in keep]
            k = len(ps)

    def children(self, net):
        n = self.node.get(net)
        return n[1] if n else ()

    def has_cycle(self, root):
        return has_cycle(self.children, root)

    def kind(self, net):
        if net in CONST:
            return "const"
        if net in self.node:
            return "lut"
        if net in self.ff:
            return "ff"
        return self.classify(net)

    def support(self, root, hops=0):
        """Leaf nets of root's cone, looking through `hops` register stages (acyclic cone assumed)."""
        out, seen, stack = set(), set(), [(root, hops)]
        while stack:
            s, h = stack.pop()
            if (s, h) in seen or s in CONST:
                continue
            seen.add((s, h))
            if s in self.node:
                stack.extend((p, h) for p in self.node[s][1])
            elif h > 0 and s in self.ff:
                stack.append((self.ff[s]["d"], h - 1))
            else:
                out.add(s)
        return out

    def cone_nodes(self, root, hops=0):
        """(LUT cell names, FF cell names) inside the cone of root (FFs only when looked through)."""
        luts, ffs, seen, stack = set(), set(), set(), [(root, hops)]
        while stack:
            s, h = stack.pop()
            if (s, h) in seen or s in CONST:
                continue
            seen.add((s, h))
            if s in self.node:
                luts.add(self.node[s][0])
                stack.extend((p, h) for p in self.node[s][1])
            elif h > 0 and s in self.ff:
                ffs.add(self.ff[s]["name"])
                stack.append((self.ff[s]["d"], h - 1))
        return luts, ffs

    def cone_tt(self, root, leaves, hops=0):
        """Truth table of root over `leaves`; with hops>0 the leaf FFs are looked through."""
        k = len(leaves)
        full = (1 << (1 << k)) - 1
        base = {s: var_mask(k, j) for j, s in enumerate(leaves)}
        memo = {}
        stack = [(root, hops)]
        while stack:
            s, h = stack[-1]
            if (s, h) in memo:
                stack.pop()
                continue
            if s in CONST:
                memo[(s, h)] = full if CONST[s] else 0
            elif s in base and not (h > 0 and s in self.ff and s not in self.node):
                memo[(s, h)] = base[s]
            elif s in self.node:
                _, pins, tt = self.node[s]
                pend = [(p, h) for p in pins if (p, h) not in memo]
                if pend:
                    stack.extend(pend)
                    continue
                v = [memo[(p, h)] for p in pins]
                out = 0
                for row in range(1 << len(pins)):
                    if (tt >> row) & 1:
                        t = full
                        for b in range(len(pins)):
                            t &= v[b] if (row >> b) & 1 else ~v[b] & full
                        out |= t
                memo[(s, h)] = out
            elif h > 0 and s in self.ff:
                key = (self.ff[s]["d"], h - 1)
                if key not in memo:
                    stack.append(key)
                    continue
                memo[(s, h)] = memo[key]
            else:
                raise KeyError(f"net {s} is not a declared leaf")
            stack.pop()
        return memo[(root, hops)]


# ---- library ---------------------------------------------------------------------------------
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
