"""Graph side of the template matcher: cycle check + LUT4/FF graph (carry/wide-mux cells already LUTs).
Graph protocol used by library.py: ff{q: {d,name}}, kind(net), support(root,hops), cone_tt(root,leaves,hops),
cone_nodes(root,hops), has_cycle(root)."""
from .truthtable import reduce_tt, var_mask

CONST = {"1'b0": 0, "1'b1": 1}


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

