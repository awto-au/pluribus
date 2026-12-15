"""Truth-table ops for the template matcher: leaf j is bit j of the row index; bit r of tt = f(row r).
P-equivalence (leaf permutation) only: canonical form <= 7! tie-break arrangements, brute closure <= 8 leaves."""
import itertools
import threading

MAX_ARRANGEMENTS = 5040     # 7!; canonical form gives up (None) above this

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


