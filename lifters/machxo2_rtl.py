"""MachXO2 RTL raising: structural lift (V07.v style) -> readable RTL (#245 track 2, plan step B.3).

Input is the structural Verilog the lifter emits (LUT assigns, `always` FF blocks, CCU2D instances,
hard-IP instances).  Output is the same module with:
  - LUT4 INITs folded into minimised boolean / ?: expressions, single-fanout cones inlined
  - Q-output aliases collapsed
  - CCU2D chains recognised as adders / subtractors / incrementers / comparators
  - FF groups with enable / sync reset, counters (`cnt <= cnt + 1`) and shift registers as vectors
  - EBR / EFB / PLL / IO / DPRAM / ODDR instances copied verbatim
Register and pad names are never changed, so a yosys name-matched equivalence check against the raw
netlist is possible (scripts/machxo2_simplify.py).  No board constants.
"""
import re
from dataclasses import dataclass, field
from itertools import product

# Identifier ownership comes from the `// [source]` tag on a declaration (naming.py), never from the spelling.
RANK = {"analyst": 5, "board": 4, "spi": 3, "pads": 2, "derived": 1.5, "clock": 1.5, "prim": 1.5, "structure": 1}   # tagged = carries a name worth keeping
MAXK = 6          # max leaves of an inlined expression (truth table 64 bits)
MAXLIT = 14       # max literal count of an inlined expression


# ----------------------------------------------------------------------------------------------
# truth tables: int over k vars, bit index = sum(v_i << i)

def tt_eval(tt, assign):
    return (tt >> assign) & 1


def tt_cofactor(tt, k, i, val):
    """Cofactor of tt (k vars) wrt var i = val; result has k-1 vars (var i removed)."""
    out, n = 0, 0
    for a in range(1 << k):
        if (a >> i) & 1 == val:
            lo = a & ((1 << i) - 1)
            hi = a >> (i + 1)
            out |= ((tt >> a) & 1) << (lo | (hi << i))
            n += 1
    return out


def tt_depends(tt, k, i):
    return tt_cofactor(tt, k, i, 0) != tt_cofactor(tt, k, i, 1)


def tt_reduce(tt, leaves):
    """Drop leaves the function does not depend on (and merge duplicate leaves)."""
    leaves = list(leaves)
    # merge duplicates
    i = 0
    while i < len(leaves):
        j = i + 1
        while j < len(leaves):
            if leaves[j] == leaves[i]:
                k = len(leaves)
                new = 0
                for a in range(1 << (k - 1)):
                    b = a
                    # expand: insert var j with value of var i
                    lo = b & ((1 << j) - 1)
                    hi = b >> j
                    vi = (b >> i) & 1
                    full = lo | (vi << j) | (hi << (j + 1))
                    new |= ((tt >> full) & 1) << a
                tt = new
                del leaves[j]
            else:
                j += 1
        i += 1
    i = 0
    while i < len(leaves):
        if not tt_depends(tt, len(leaves), i):
            tt = tt_cofactor(tt, len(leaves), i, 0)
            del leaves[i]
        else:
            i += 1
    return tt, leaves


# ----------------------------------------------------------------------------------------------
# minimal-expression rendering (SOP / POS via Quine-McCluskey, Shannon mux, XOR split)

def _qm(minterms, k):
    """Prime implicants (value, mask) of the on-set, then greedy cover; returns list of (value, mask)."""
    if not minterms:
        return []
    cur = {(m, 0) for m in minterms}
    primes = set()
    while cur:
        nxt, used = set(), set()
        cl = sorted(cur)
        for a in range(len(cl)):
            for b in range(a + 1, len(cl)):
                (v1, m1), (v2, m2) = cl[a], cl[b]
                if m1 == m2:
                    d = v1 ^ v2
                    if d and d & (d - 1) == 0:
                        nxt.add((v1 & ~d, m1 | d))
                        used.add(cl[a])
                        used.add(cl[b])
        primes |= cur - used
        cur = nxt
    primes = sorted(primes)
    cover = []
    left = set(minterms)
    cov = {p: {m for m in left if (m & ~p[1]) == p[0]} for p in primes}
    # essential
    for m in sorted(left):
        ps = [p for p in primes if m in cov[p]]
        if len(ps) == 1 and ps[0] not in cover:
            cover.append(ps[0])
    for p in cover:
        left -= cov[p]
    while left:
        p = max(primes, key=lambda q: (len(cov[q] & left), -bin(q[1]).count("1")))
        cover.append(p)
        left -= cov[p]
    return cover


@dataclass(frozen=True)
class Ex:
    s: str          # text
    cost: int       # literal count
    prec: int       # 0 atom, 1 unary/prefix atom, 2 &, 3 ^, 4 |, 5 ?:

    def wrap(self, limit):
        return self.s if self.prec <= limit else f"({self.s})"


def _lit(name, neg):
    return Ex(("~" if neg else "") + name, 1, 1 if neg else 0)


def _join(parts, op, prec):
    if len(parts) == 1:
        return parts[0]
    lim = prec - 1
    return Ex(f" {op} ".join(p.wrap(lim if op != "^" else prec) for p in parts),
              sum(p.cost for p in parts), prec)


def _sop(tt, k, names, neg_out=False):
    mins = [a for a in range(1 << k) if (tt >> a) & 1]
    cover = _qm(mins, k)
    terms = []
    for v, mask in cover:
        lits = [_lit(names[i], not (v >> i) & 1) for i in range(k) if not (mask >> i) & 1]
        terms.append(_join(lits, "&", 2) if lits else Ex("1'b1", 0, 0))
    return _join(terms, "|", 4)


def _neg(e):
    if e.s.startswith("~") and e.prec <= 1 and not e.s.startswith("~("):
        return Ex(e.s[1:], e.cost, 0)
    if e.prec <= 1:
        return Ex("~" + e.s, e.cost, 1)
    return Ex("~(" + e.s + ")", e.cost, 1)


def render(tt, names):
    """Smallest expression found for the function tt over `names` (list of strings or Ex)."""
    names = [n.s if isinstance(n, Ex) else n for n in names]
    pre = {}
    memo = {}

    def best(tt, k, idx):
        key = (tt, idx)
        if key in memo:
            return memo[key]
        nm = [names[i] for i in idx]
        if tt == 0:
            r = Ex("1'b0", 0, 0)
        elif tt == (1 << (1 << k)) - 1:
            r = Ex("1'b1", 0, 0)
        elif k == 1:
            r = _lit(nm[0], tt == 1)
        else:
            cands = [_sop(tt, k, nm)]
            full = (1 << (1 << k)) - 1
            cands.append(_neg(_sop(full ^ tt, k, nm)))      # POS
            for i in range(k):
                f0 = tt_cofactor(tt, k, i, 0)
                f1 = tt_cofactor(tt, k, i, 1)
                rest = idx[:i] + idx[i + 1:]
                if f0 == f1:
                    continue
                # XOR split
                if f1 == ((1 << (1 << (k - 1))) - 1) ^ f0:
                    g = best(f0, k - 1, rest)
                    x = _lit(nm[i], False)
                    cands.append(Ex(f"{x.s} ^ {g.wrap(2)}", 1 + g.cost, 3))
                    continue
                # mux
                g1 = best(f1, k - 1, rest)
                g0 = best(f0, k - 1, rest)
                if g0.cost + g1.cost + 1 <= 8:
                    cands.append(Ex(f"{nm[i]} ? {g1.wrap(4)} : {g0.wrap(4)}", 1 + g0.cost + g1.cost, 5))
            r = min(cands, key=lambda e: (e.cost, e.prec == 5, len(e.s)))
        memo[key] = r
        return r

    k = len(names)
    return best(tt, k, tuple(range(k)))


# ----------------------------------------------------------------------------------------------
# expression parser for the lift's assign RHS

TOK = re.compile(r"\s*(1'b[01]|[A-Za-z_]\w*|[~!&|^?:()\[\]{},])")


def _tokens(s):
    pos, out = 0, []
    s = s.strip()
    while pos < len(s):
        m = TOK.match(s, pos)
        if not m:
            raise ValueError(f"bad token at {s[pos:pos + 12]!r} in {s!r}")
        out.append(m.group(1))
        pos = m.end()
        while pos < len(s) and s[pos].isspace():
            pos += 1
    return out


class _P:
    def __init__(self, toks, luts):
        self.t, self.i, self.luts = toks, 0, luts

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else None

    def eat(self, x=None):
        v = self.peek()
        if x is not None and v != x:
            raise ValueError(f"expected {x} got {v}")
        self.i += 1
        return v

    def expr(self):
        c = self.orx()
        if self.peek() == "?":
            self.eat()
            a = self.expr()
            self.eat(":")
            b = self.expr()
            return ("mux", c, a, b)
        return c

    def orx(self):
        a = self.xorx()
        while self.peek() == "|":
            self.eat()
            a = ("or", a, self.xorx())
        return a

    def xorx(self):
        a = self.andx()
        while self.peek() == "^":
            self.eat()
            a = ("xor", a, self.andx())
        return a

    def andx(self):
        a = self.un()
        while self.peek() == "&":
            self.eat()
            a = ("and", a, self.un())
        return a

    def un(self):
        v = self.peek()
        if v in ("~", "!"):
            self.eat()
            return ("not", self.un())
        if v == "(":
            self.eat()
            e = self.expr()
            self.eat(")")
            return e
        if v and v.startswith("1'b"):
            self.eat()
            return ("c", int(v[3]))
        if v and (v[0].isalpha() or v[0] == "_"):
            self.eat()
            if self.peek() == "[":
                self.eat()
                self.eat("{")
                idx = [self.expr()]
                while self.peek() == ",":
                    self.eat()
                    idx.append(self.expr())
                self.eat("}")
                self.eat("]")
                if v not in self.luts:
                    raise ValueError(f"unknown lut param {v}")
                return ("lut", self.luts[v], idx)
            return ("v", v)
        raise ValueError(f"unexpected {v}")


def _ev(n, env):
    t = n[0]
    if t == "c":
        return n[1]
    if t == "v":
        return env[n[1]]
    if t == "not":
        return 1 ^ _ev(n[1], env)
    if t == "and":
        return _ev(n[1], env) & _ev(n[2], env)
    if t == "or":
        return _ev(n[1], env) | _ev(n[2], env)
    if t == "xor":
        return _ev(n[1], env) ^ _ev(n[2], env)
    if t == "mux":
        return _ev(n[2], env) if _ev(n[1], env) else _ev(n[3], env)
    if t == "lut":
        idx = 0
        for e in n[2]:
            idx = (idx << 1) | _ev(e, env)
        return (n[1] >> idx) & 1
    raise ValueError(t)


def _vars(n, out):
    if n[0] == "v":
        if n[1] not in out:
            out.append(n[1])
    elif n[0] == "lut":
        for e in n[2]:
            _vars(e, out)
    elif n[0] != "c":
        for c in n[1:]:
            _vars(c, out)


def parse_expr(rhs, luts, consts):
    """-> (leaves, tt) with constants folded; raises ValueError if not a plain 1-bit expression."""
    p = _P(_tokens(rhs), luts)
    ast = p.expr()
    if p.i != len(p.t):
        raise ValueError("trailing tokens")
    vs = []
    _vars(ast, vs)
    leaves = [v for v in vs if v not in consts]
    if len(leaves) > 10:
        raise ValueError("too many leaves")
    tt = 0
    for a in range(1 << len(leaves)):
        env = dict(consts)
        for i, v in enumerate(leaves):
            env[v] = (a >> i) & 1
        tt |= _ev(ast, env) << a
    tt, leaves = tt_reduce(tt, leaves)
    return leaves, tt


# ----------------------------------------------------------------------------------------------
# netlist model

IDENT = re.compile(r"\b[A-Za-z_]\w*\b")
PRIMS = ("CCU2D", "DPR16X4C", "DP8KC", "PDPW8KC", "EHXPLLJ", "EFB", "ODDRXE", "BB", "DPR16X4", "IDDRXE",
         "ODDRX", "IDDRX", "DELAYE")


def strip_comment(line):
    i = line.find("//")
    return line if i < 0 else line[:i]


@dataclass
class Node:                   # combinational function of leaf nets
    leaves: list
    tt: int


@dataclass
class FF:
    q: str
    clk: str
    d: str
    ce: str = None
    lsr: str = None
    lsrval: int = None
    order: int = 0


@dataclass
class CCU:
    name: str
    init0: int
    init1: int
    inj0: str
    inj1: str
    pins: dict
    line_no: int


@dataclass
class Design:
    lines: list
    ports: set = field(default_factory=set)
    consts: dict = field(default_factory=dict)
    luts: dict = field(default_factory=dict)
    comb: dict = field(default_factory=dict)       # net -> Node
    comb_order: list = field(default_factory=list)
    ffs: list = field(default_factory=list)
    ccus: list = field(default_factory=list)
    regs: set = field(default_factory=set)
    reg_idx: list = field(default_factory=list)
    drop_idx: set = field(default_factory=set)
    unparsed_assigns: int = 0
    unparsed_always: int = 0
    first_comb: int = None
    first_ff: int = None
    first_ccu: int = None
    hdr_end: int = 0
    tags: dict = field(default_factory=dict)   # identifier -> declaration source tag


RE_DECL_TAG = re.compile(r"^\s+(?:wire|reg)\s+(?:\[[^\]]*\]\s+)?(\w+)\b[^;]*;\s*//\s*\[(\w+)\]")
RE_PORT = re.compile(r"^\s+(?:input|output|inout)\s+wire\s+(\w+)")
RE_CONST = re.compile(r"^    wire (\w+) = 1'b([01]);")
RE_LUTP = re.compile(r"^    localparam \[15:0\] (\w+) = 16'b([01]{16});")
RE_ASSIGN = re.compile(r"^    assign (\w+) = (.*?);\s*(//.*)?$")
RE_REG = re.compile(r"^    reg (\w+)\s*=\s*1'b[01];")
RE_ALWAYS = re.compile(r"^    always @\(posedge (\w+)\) begin\s*$")
RE_CCU = re.compile(r"^    CCU2D #\(\.INIT0\(16'b([01]{16})\), \.INIT1\(16'b([01]{16})\), "
                    r"\.INJECT1_0\(\"(\w+)\"\), \.INJECT1_1\(\"(\w+)\"\)\) (\w+) \((.*)\);\s*$")
RE_PIN = re.compile(r"\.(\w+)\(([^()]*)\)")
RE_IF = re.compile(r"^\s+if \((\w+)\)\s+(\w+) <= (1'b[01]|\w+);\s*(//.*)?$")
RE_ELIF = re.compile(r"^\s+else(?: if \((\w+)\))?\s+(\w+) <= (1'b[01]|\w+);\s*(//.*)?$")
RE_STMT = re.compile(r"^\s+(\w+) <= (1'b[01]|\w+);\s*(//.*)?$")


def parse(text):
    lines = text.split("\n")
    d = Design(lines=lines)
    start = next(i for i, l in enumerate(lines) if l.startswith("module aw2 ("))
    end = next(i for i in range(start, len(lines)) if lines[i].startswith("endmodule"))
    ifndef = False
    i = start
    while i < end:
        l = lines[i]
        m = RE_PORT.match(l)
        if m:
            d.ports.add(m.group(1))
        m = RE_DECL_TAG.match(l)
        if m:
            d.tags[m.group(1)] = m.group(2)
        m = RE_CONST.match(l)
        if m:
            d.consts[m.group(1)] = int(m.group(2))
        m = RE_LUTP.match(l)
        if m:
            d.luts[m.group(1)] = int(m.group(2), 2)
            d.drop_idx.add(i)
            d.first_comb = i if d.first_comb is None else d.first_comb
        if l.startswith("`"):
            ifndef = l.startswith("`ifndef") or (ifndef and not l.startswith("`endif"))
        m = RE_REG.match(l)
        if m:
            d.regs.add(m.group(1))
            d.reg_idx.append(i)
            d.drop_idx.add(i)
        m = RE_CCU.match(l)
        if m:
            pins = dict(RE_PIN.findall(m.group(6)))
            d.ccus.append(CCU(m.group(5), int(m.group(1), 2), int(m.group(2), 2), m.group(3), m.group(4),
                              {k: v.strip() for k, v in pins.items()}, i))
            d.drop_idx.add(i)
            d.first_ccu = i if d.first_ccu is None else d.first_ccu
        m = RE_ASSIGN.match(l)
        if m and not ifndef:
            net, rhs = m.group(1), m.group(2)
            if "1'bz" in rhs:
                pass
            else:
                try:
                    leaves, tt = parse_expr(rhs, d.luts, d.consts)
                    if net in d.comb:
                        raise ValueError("multiple drivers")
                    d.comb[net] = Node(leaves, tt)
                    d.comb_order.append(net)
                    d.drop_idx.add(i)
                    d.first_comb = i if d.first_comb is None else d.first_comb
                except (ValueError, KeyError):
                    d.unparsed_assigns += 1
        m = RE_ALWAYS.match(l)
        if m:
            j, ok, body = i + 1, True, []
            while not lines[j].startswith("    end"):
                body.append(j)
                j += 1
            ffs = _parse_always(lines, body, m.group(1), len(d.ffs))
            if ffs is None:
                d.unparsed_always += 1
            else:
                d.ffs += ffs
                for x in range(i, j + 1):
                    d.drop_idx.add(x)
                # drop preceding header comment lines "// N FFs — ..."
                x = i - 1
                while x > start and lines[x].startswith("    // ") and "FFs" in lines[x]:
                    d.drop_idx.add(x)
                    x -= 1
                d.first_ff = i if d.first_ff is None else d.first_ff
                i = j
        i += 1
    d.start, d.end = start, end
    d.hdr_end = next(i for i in range(start, end) if lines[i].startswith(");"))
    return d


def duplicate_ffs(text):
    """FF groups with identical D, clock, CE, reset (+ value) and power-on value (buffer aliases looked through).

    -> [dict(clk, d, ce, lsr, lsrval, init, ffs=[q, ...])], report only; the RTL keeps every FF."""
    d = parse(text)
    init = {m.group(1): int(m.group(2)) for m in re.finditer(r"^    reg (\w+)\s*=\s*1'b([01]);", text, re.M)}

    def canon(n):
        seen = set()
        while n in d.comb and n not in seen:
            seen.add(n)
            nd = d.comb[n]
            if nd.tt == 0b10 and len(nd.leaves) == 1:
                n = nd.leaves[0]
            else:
                break
        return n

    groups = {}
    for f in d.ffs:
        key = (f.clk, canon(f.d), canon(f.ce) if f.ce else None, canon(f.lsr) if f.lsr else None, f.lsrval, init.get(f.q))
        groups.setdefault(key, []).append(f.q)
    return [dict(clk=k[0], d=k[1], ce=k[2], lsr=k[3], lsrval=k[4], init=k[5], ffs=qs)
            for k, qs in groups.items() if len(qs) > 1 and not k[1].startswith("1'b")]


def _parse_always(lines, body, clk, order0):
    ffs, k, n = [], 0, 0
    body = [b for b in body if lines[b].strip()]
    while k < len(body):
        l = lines[body[k]]
        m = RE_IF.match(l)
        if m:
            cond, q, v = m.group(1), m.group(2), m.group(3)
            nxt = lines[body[k + 1]] if k + 1 < len(body) else ""
            m2 = RE_ELIF.match(nxt)
            if v.startswith("1'b") and m2 and m2.group(2) == q:
                ffs.append(FF(q, clk, m2.group(3), ce=m2.group(1), lsr=cond, lsrval=int(v[3]), order=order0 + n))
                k += 2
            elif m2 is None:
                ffs.append(FF(q, clk, v, ce=cond, order=order0 + n))
                k += 1
            else:
                return None
            n += 1
            continue
        m = RE_STMT.match(l)
        if m:
            ffs.append(FF(m.group(1), clk, m.group(2), order=order0 + n))
            n += 1
            k += 1
            continue
        return None
    return ffs


# ----------------------------------------------------------------------------------------------
# CCU2D recognition

def classify_half(init, inj, pins, sfx):
    """Any CCU2D half (INJECT NO) is a full-adder bit: S = x ^ y ^ cin, COUT = maj(x, y, cin), with
    x = gen(A,B) = ~INIT[{1,1,B,A}] and y = prop(A,B,C,D) ^ x  (prop = INIT[{D,C,B,A}], vendor CCU2D model).
    Returns (x, y) signals: ("c", v) | ("n", net, inverted) | ("e", text, 0, leaves)."""
    if inj != "NO":
        return None
    pn = [pins.get(p + sfx) for p in "ABCD"]
    if any(v is None for v in pn):
        return None
    leaves = []
    for v in pn:
        if not v.startswith("1'b") and v not in leaves:
            leaves.append(v)

    def val(v, a):
        return int(v[3]) if v.startswith("1'b") else (a >> leaves.index(v)) & 1
    xtt = ytt = 0
    for a in range(1 << len(leaves)):
        A, B, C, D = (val(v, a) for v in pn)
        prop = (init >> (A | B << 1 | C << 2 | D << 3)) & 1
        gen = 1 ^ ((init >> (12 | A | B << 1)) & 1)
        xtt |= gen << a
        ytt |= (prop ^ gen) << a
    return _tt_signal(xtt, leaves), _tt_signal(ytt, leaves)


def _tt_signal(tt, leaves):
    tt, lv = tt_reduce(tt, leaves)
    if not lv:
        return ("c", tt & 1)
    if len(lv) == 1:
        return ("n", lv[0], 0 if tt == 0b10 else 1)
    return ("e", render(tt, lv).s, 0, tuple(lv))


def sig_nets(sg):
    return [sg[1]] if sg[0] == "n" else (list(sg[3]) if sg[0] == "e" else [])


@dataclass
class Chain:
    idx: int
    ccus: list
    bits: list = field(default_factory=list)     # each: dict(x=sig, y=sig, s=net or None)
    cin: tuple = None                             # ("c",v) or ("n",net)
    cout: str = None
    kind: str = "add"
    expr: str = None
    xs: list = None
    ys: list = None
    width: int = 0
    wire: str = None
    tag: str = None                               # declaration tag of the wire name when taken from a sum net
    flags: dict = field(default_factory=dict)


def _name_chain(ch, tags, taken):
    """Carry-chain wire takes its name from the LSB sum net (compare: carry-out) when that net has a meaning-bearing tag."""
    if ch.kind == "const" or not ch.wire:
        return
    s = ch.cout if ch.kind == "compare" else next((b["s"] for b in ch.bits if b["s"]), None)
    tag = tags.get(s)
    if tag not in RANK or tag == "structure":
        return
    base = re.sub(r"_?\d+$", "", s)
    name = base if base and base != s else f"{s}_vec"
    if name in taken or (ch.kind == "sub" and f"{name}_ge" in taken):
        return
    taken.add(name)
    ch.wire, ch.tag = name, tag


def build_chains(d, readers):
    """Group CCU2D into carry chains; returns (chains, leftover ccus that stay raw)."""
    by_cin = {}
    for c in d.ccus:
        by_cin.setdefault(c.pins.get("CIN"), []).append(c)
    cout_of = {c.pins.get("COUT"): c for c in d.ccus if c.pins.get("COUT")}
    chains, used = [], set()
    starts = []
    for c in d.ccus:
        cin = c.pins.get("CIN")
        prev = cout_of.get(cin)
        # chain continues only if the carry net has exactly this one reader
        if prev is None or readers.get(cin, 0) != 1 or len(by_cin.get(cin, [])) != 1:
            starts.append(c)
    leftover = []
    for s in starts:
        seq, cur = [s], s
        while True:
            co = cur.pins.get("COUT")
            nxts = by_cin.get(co, [])
            if co and readers.get(co, 0) == 1 and len(nxts) == 1 and nxts[0] not in seq:
                cur = nxts[0]
                seq.append(cur)
            else:
                break
        halves, ok = [], True
        for c in seq:
            for sfx, init, inj in (("0", c.init0, c.inj0), ("1", c.init1, c.inj1)):
                cl = classify_half(init, inj, c.pins, sfx)
                if cl is None:
                    ok = False
                    break
                halves.append(dict(x=cl[0], y=cl[1], s=c.pins.get("S" + sfx)))
            if not ok:
                break
        if not ok:
            leftover += seq
            continue
        cin = s.pins.get("CIN", "1'b0")
        cinsig = ("c", int(cin[3])) if cin in ("1'b0", "1'b1") else ("n", cin, 0)
        ch = Chain(len(chains), seq, halves, cinsig, seq[-1].pins.get("COUT"))
        chains.append(ch)
    return chains, leftover


def _canon_bit(b):
    """Order (x,y) per bit: positive net first, then const, then inverted net."""
    def rank(s):
        return 1 if s[0] == "c" else (2 if s[2] else 0)
    x, y = b["x"], b["y"]
    if rank(y) < rank(x):
        x, y = y, x
    return x, y


def _sig_str(s, flip=False):
    if s[0] == "c":
        return f"1'b{s[1] ^ int(flip)}"
    if s[0] == "e":
        return f"~({s[1]})" if flip else s[1]
    inv = s[2] ^ int(flip)
    return ("~" if inv else "") + s[1]


def _num(bits):
    v = 0
    for i, b in enumerate(bits):
        v |= b << i
    return v


def _vec(sigs, flip=False):
    """Concat text (MSB first) of signals given LSB first; number if all const; bare name for one positive net."""
    if all(x[0] == "c" for x in sigs):
        v = _num([x[1] ^ int(flip) for x in sigs])
        return f"{len(sigs)}'h{v:x}"
    if len(sigs) == 1 and sigs[0][0] == "n" and not (sigs[0][2] ^ int(flip)):
        return sigs[0][1]
    return "{" + ", ".join(_sig_str(x, flip) for x in reversed(sigs)) + "}"


def finish_chain(ch, used_s, cout_used):
    """Fold leading constant bits, choose add/sub/compare form, produce expression text."""
    bits = [dict(b) for b in ch.bits]
    cin = ch.cin
    while bits and cin[0] == "c":
        x, y = _canon_bit(bits[0])
        if x[0] == "c" and y[0] == "c" and not used_s(bits[0]["s"]):
            cin = ("c", 1 if x[1] + y[1] + cin[1] >= 2 else 0)
            bits.pop(0)
        else:
            break
    while bits and not cout_used and not used_s(bits[-1]["s"]):
        bits.pop()                                   # high bits nobody reads cannot affect the low sum bits
    if not bits:
        ch.kind, ch.width, ch.cin = "const", 0, cin
        return ch
    xy = [_canon_bit(b) for b in bits]
    n = len(bits)
    ch.width, ch.bits, ch.cin = n, bits, cin
    ch.xs, ch.ys = [p[0] for p in xy], [p[1] for p in xy]
    xs, ys = ch.xs, ch.ys
    s_read = [used_s(b["s"]) for b in bits]
    allx_pos = all(s[0] in "ce" or not s[2] for s in xs)
    ally_neg = all(s[0] == "c" or (s[0] == "n" and s[2]) for s in ys)
    ally_c = all(s[0] == "c" for s in ys)
    only_cout = not any(s_read) and cout_used
    if allx_pos and ally_neg and cin[0] == "c" and (only_cout or (cin[1] == 1 and not ally_c)):
        X, B = _vec(xs), _vec(ys, flip=True)
        if only_cout:
            ch.kind, ch.wire = "compare", f"cmp_{ch.idx}"
            ch.expr = f"{X} >= {B}" if cin[1] == 1 else f"{X} > {B}"
        else:
            ch.kind, ch.wire = "sub", f"sub_{ch.idx}"
            ch.expr = f"{{1'b0, {X}}} - {{1'b0, {B}}}"
        return ch
    ch.wire = f"add_{ch.idx}"
    X = _vec(xs)
    if allx_pos and ally_c and cin[0] == "c":
        yv = _num([s[1] for s in ys])
        if yv == 0 and cin == ("c", 0):
            ch.kind, ch.expr = "copy", X
        elif yv == 0 and cin == ("c", 1):
            ch.kind, ch.expr = "incr", f"{X} + 1"
        else:
            cs = " + 1" if cin == ("c", 1) else ""
            ch.kind, ch.expr = "addc", f"{X} + {n}'d{yv}{cs}"
        return ch
    cs = "" if cin == ("c", 0) else f" + {_sig_str(cin)}"
    ch.kind, ch.expr = "add", f"{X} + {_vec(ys)}{cs}"
    return ch


# ----------------------------------------------------------------------------------------------
# main transform

def is_auto(name, tags):
    """True when the identifier carries no name worth keeping (untagged, or llm = comment only)."""
    return tags.get(name) not in RANK


def _raw_readers(d):
    """identifier -> count over lines that stay verbatim (comments stripped, declarations skipped)."""
    cnt = {}
    for i, l in enumerate(d.lines[d.start + 1:d.end], d.start + 1):
        if i in d.drop_idx:
            continue
        t = strip_comment(l)
        if re.match(r"\s*(wire|reg)\b", t):
            continue
        for w in IDENT.findall(t):
            cnt[w] = cnt.get(w, 0) + 1
    return cnt


def _ccu_inputs(c):
    return [v for p, v in c.pins.items() if re.fullmatch(r"[ABCD][01]|CIN", p)]


def transform(text, do_inline=True, do_ccu=True, do_alias=True):
    d = parse(text)
    stats = dict(raw_lines=len(d.lines), raw_assigns=len(d.comb), raw_ffs=len(d.ffs), raw_ccu2d=len(d.ccus),
                 raw_localparams=len(d.luts), unparsed_assigns=d.unparsed_assigns,
                 unparsed_always=d.unparsed_always)
    comb = {k: Node(list(v.leaves), v.tt) for k, v in d.comb.items()}
    ffs = [FF(**vars(f)) for f in d.ffs]
    rawr = _raw_readers(d)
    # ---------------------------------------------------------------- readers (pre-transform)
    readers = {}

    def bump(n, k=1):
        readers[n] = readers.get(n, 0) + k
    for nd in comb.values():
        for lf in nd.leaves:
            bump(lf)
    for f in ffs:
        for x in (f.d, f.ce, f.lsr, f.clk):
            if x and not x.startswith("1'b"):
                bump(x)
    for c in d.ccus:
        for v in _ccu_inputs(c):
            bump(v)
    for w, k in rawr.items():
        bump(w, k)
    # ---------------------------------------------------------------- aliases (Q outputs, pass-throughs)
    alias = {}
    if do_alias:
        for net, nd in comb.items():
            if (len(nd.leaves) == 1 and nd.tt == 0b10 and net not in d.ports and (is_auto(net, d.tags) or nd.leaves[0] in d.regs)
                    and net not in d.regs):
                alias[net] = nd.leaves[0]
    def res(n):
        k = 0
        while n in alias and k < 10000:
            n, k = alias[n], k + 1
        return n
    for net in alias:
        comb.pop(net)
    for nd in comb.values():
        nd.leaves = [res(l) for l in nd.leaves]
        nd.tt, nd.leaves = tt_reduce(nd.tt, nd.leaves)
    for f in ffs:
        f.d, f.clk = res(f.d), res(f.clk)
        f.ce = res(f.ce) if f.ce else f.ce
        f.lsr = res(f.lsr) if f.lsr else f.lsr
    stats["aliases_collapsed"] = len(alias)
    # ---------------------------------------------------------------- CCU2 chains
    chains, leftover, s_sub = [], list(d.ccus), {}
    if do_ccu and d.ccus:
        saved = [(c, dict(c.pins)) for c in d.ccus]
        for c in d.ccus:
            c.pins = {p: (res(v) if re.fullmatch(r"[ABCD][01]|CIN", p) else v) for p, v in c.pins.items()}
        chains0, leftover = build_chains(d, readers)
        for c, pins in saved:
            if c in leftover:
                c.pins = pins
        taken_ids = set(re.findall(r"\w+", "\n".join(d.lines)))
        for ch in chains0:
            def used_s(net):
                return bool(net) and readers.get(net, 0) > 0
            cout_used = bool(ch.cout) and readers.get(ch.cout, 0) > 0
            finish_chain(ch, used_s, cout_used)
            _name_chain(ch, d.tags, taken_ids)
            if ch.kind == "const":
                if ch.cout:
                    s_sub[ch.cout] = _sig_str(ch.cin)
                continue
            chains.append(ch)
            n = ch.width
            ch.has_cout = bool(ch.cout) and cout_used
            for i, b in enumerate(ch.bits):
                if b["s"]:
                    s_sub[b["s"]] = f"{ch.wire}[{i}]"
            if ch.cout:
                s_sub[ch.cout] = ch.wire if ch.kind == "compare" else (f"{ch.wire}_ge" if ch.kind == "sub"
                                                                     else f"{ch.wire}[{n}]")
        stats["chains"] = len(chains)
        for k, v in list(s_sub.items()):
            pass
    for nd in comb.values():
        nd.leaves = [s_sub.get(l, l) for l in nd.leaves]
    for f in ffs:
        f.d, f.clk = s_sub.get(f.d, f.d), s_sub.get(f.clk, f.clk)
        f.ce = s_sub.get(f.ce, f.ce) if f.ce else f.ce
        f.lsr = s_sub.get(f.lsr, f.lsr) if f.lsr else f.lsr
    # ---------------------------------------------------------------- FF D / CE / LSR sink nodes
    sinks = {}
    for f in ffs:
        sinks[("d", f.q)] = Node([f.d], 0b10) if not f.d.startswith("1'b") else Node([], int(f.d[3]))
        if f.ce:
            sinks[("ce", f.q)] = Node([f.ce], 0b10)
        if f.lsr:
            sinks[("lsr", f.q)] = Node([f.lsr], 0b10)
    # ---------------------------------------------------------------- fanout over the final structure
    fan, blocked = {}, set(d.ports)

    def fbump(n, block=False):
        fan[n] = fan.get(n, 0) + 1
        if block:
            blocked.add(n)
    for nd in comb.values():
        for lf in nd.leaves:
            fbump(lf)
    for nd in sinks.values():
        for lf in nd.leaves:
            fbump(lf)
    for f in ffs:
        fbump(f.clk, True)
    for c in leftover:
        for v in _ccu_inputs(c):
            fbump(v, True)
    for ch in chains:
        for sg in ch.xs + ch.ys + [ch.cin]:
            for nn in sig_nets(sg):
                fbump(nn, True)
    for w, k in rawr.items():
        for _ in range(k):
            fbump(w, True)
    # ---------------------------------------------------------------- inline single-fanout cones
    inlined = set()
    if do_inline:
        def absorb(nd):
            changed = True
            while changed:
                changed = False
                for lf in nd.leaves:
                    if not (lf in comb and lf not in blocked and fan.get(lf, 0) == 1 and is_auto(lf, d.tags)
                            and lf not in d.regs and lf not in inlined):
                        continue
                    ch = comb[lf]
                    new_leaves = [x for x in nd.leaves if x != lf]
                    for x in ch.leaves:
                        if x not in new_leaves:
                            new_leaves.append(x)
                    if len(new_leaves) > MAXK:
                        continue
                    tt, nl = tt_reduce(_compose(nd, lf, ch, new_leaves), new_leaves)
                    if render(tt, nl).cost > MAXLIT:
                        continue
                    nd.tt, nd.leaves = tt, nl
                    inlined.add(lf)
                    changed = True
                    break
        for net in _topo(comb):
            absorb(comb[net])
        for nd in sinks.values():
            absorb(nd)
        for net in inlined:
            comb.pop(net, None)
    stats["inlined_nets"] = len(inlined)
    # ---------------------------------------------------------------- dead logic
    dead, changed = set(), True
    while changed:
        changed = False
        rd = set()
        for nd in list(comb.values()) + list(sinks.values()):
            rd.update(nd.leaves)
        for ch in chains:
            for sg in ch.xs + ch.ys + [ch.cin]:
                rd.update(sig_nets(sg))
        for net in list(comb):
            if net not in rd and net not in blocked and is_auto(net, d.tags):
                comb.pop(net)
                dead.add(net)
                changed = True
    stats["dead_removed"] = len(dead)
    return d, comb, sinks, ffs, chains, leftover, s_sub, alias, stats, blocked, rawr


def _topo(comb):
    order, seen, tmp = [], set(), set()

    def visit(n):
        if n in seen or n not in comb:
            return
        if n in tmp:
            raise ValueError(f"combinational loop at {n}")
        tmp.add(n)
        for lf in comb[n].leaves:
            visit(lf)
        tmp.discard(n)
        seen.add(n)
        order.append(n)
    for n in list(comb):
        visit(n)
    return order


def _compose(parent, leaf, child, new_leaves):
    pos = {n: i for i, n in enumerate(new_leaves)}
    tt = 0
    for a in range(1 << len(new_leaves)):
        cv = 0
        for i, n in enumerate(child.leaves):
            cv |= ((a >> pos[n]) & 1) << i
        cbit = (child.tt >> cv) & 1
        pv = 0
        for i, n in enumerate(parent.leaves):
            b = cbit if n == leaf else (a >> pos[n]) & 1
            pv |= b << i
        tt |= ((parent.tt >> pv) & 1) << a
    return tt


# ----------------------------------------------------------------------------------------------
# emission

def _expr_of(nd):
    if not nd.leaves:
        return f"1'b{nd.tt & 1}"
    if nd.tt == 0b10 and len(nd.leaves) == 1:
        return nd.leaves[0]
    return render(nd.tt, nd.leaves).s


WRAP = 110


def wrap_line(line):
    """Break an over-long emitted line after ', ' (whitespace only, semantics unchanged)."""
    if len(line) <= WRAP:
        return [line]
    code, sep, cmt = line.partition("  //")
    ind = len(code) - len(code.lstrip()) + 8
    out, cur = [], ""
    for part in re.split(r"(?<=, )", code):
        if cur and len(cur) + len(part) > WRAP:
            out.append(cur.rstrip())
            cur = " " * ind + part
        else:
            cur += part
    out.append(cur + (sep + cmt if sep else ""))
    return out


def word_feedback(text, words):
    """Self-feeding word groups: [(word id, bits, feedback bits)] where a bit's D cone reaches a Q of the same word.

    words: {reg name: (id, size)}.  Cones are followed through combinational nets; aliases (Q nets) resolved.
    These are state-register / counter / shift candidates; FSM extraction itself is not attempted."""
    d = parse(text)
    drv = {n: nd.leaves for n, nd in d.comb.items()}
    fan = {}
    for f in d.ffs:
        fan[f.q] = [x for x in (f.d, f.ce, f.lsr) if x and not x.startswith("1'b")]
    by_word = {}
    for q, (wid, size) in words.items():
        by_word.setdefault(wid, []).append(q)
    out = []
    for wid, qs in by_word.items():
        if len(qs) < 2:
            continue
        qset = set(qs)
        hit = set()
        for q in qs:
            seen, stack = set(), list(fan.get(q, []))
            while stack:
                n = stack.pop()
                if n in seen:
                    continue
                seen.add(n)
                if n in qset:
                    hit.add(n)
                    continue
                if n in d.regs:
                    continue
                stack.extend(drv.get(n, []))
            # also Q aliases: net driven by identity of a reg in the word
        if hit:
            out.append((wid, len(qs), len(hit)))
    return out


RE_QALIAS = re.compile(r"^    assign (\w+) = (\w+);")
RE_WIRE1 = re.compile(r"^    wire (\w+);\s*(//.*)?$")


def prefer_net_names(text):
    """Q-output nets that outrank their register's name hand it over: `assign NET = REG;` -> REG renamed NET.

    Rank = RANK of the declaration tag (analyst > board > spi > pads > structure > untagged/llm); ties keep the
    register name.  Textual rename of the module body.  -> (text, {old reg: new name})."""
    lines = text.split("\n")
    start = next(i for i, l in enumerate(lines) if l.startswith("module aw2 ("))
    end = next(i for i in range(start, len(lines)) if lines[i].startswith("endmodule"))
    tags, regs, ports, wire_ln = {}, {}, set(), {}
    for i in range(start, end):
        l = lines[i]
        m = RE_PORT.match(l)
        if m:
            ports.add(m.group(1))
        m = RE_DECL_TAG.match(l)
        if m:
            tags[m.group(1)] = m.group(2)
        m = RE_REG.match(l)
        if m:
            regs[m.group(1)] = i
        m = RE_WIRE1.match(l)
        if m:
            wire_ln[m.group(1)] = i
    best = {}                                  # reg -> best-ranked Q net
    for l in lines[start:end]:
        m = RE_QALIAS.match(l)
        if m and m.group(2) in regs and m.group(1) not in ports and m.group(1) in wire_ln:
            net, reg = m.groups()
            if RANK.get(tags.get(net), 0) > RANK.get(tags.get(reg), 0) and (
                    reg not in best or (RANK.get(tags.get(net), 0), net) > (RANK.get(tags.get(best[reg]), 0), best[reg])):
                best[reg] = net
    ren = {}
    taken = set(best.values())
    for reg, net in sorted(best.items()):
        if net in taken:
            ren[reg] = net
    if not ren:
        return text, {}
    for reg, net in ren.items():
        clk = re.search(r"\s+clk=.*$", lines[regs[reg]])
        net_cm = (lines[wire_ln[net]].partition("//")[2]).strip()
        lines[regs[reg]] = (f"    reg {net} = {RE_REG.match(lines[regs[reg]]).group(0).split('=')[1].strip()}"
                            f"  // {net_cm}" + (clk.group(0) if clk else ""))
        lines[wire_ln[net]] = None
    pat = re.compile(r"\b(" + "|".join(map(re.escape, sorted(ren, key=len, reverse=True))) + r")\b")
    out = []
    for i, l in enumerate(lines):
        if l is None:
            continue
        if start < i < end and not RE_REG_INIT.match(l):
            code, sep, cmt = l.partition("//")
            l = pat.sub(lambda m: ren[m.group(1)], code) + sep + cmt
        m = RE_QALIAS.match(l)
        if m and m.group(1) == m.group(2):
            continue                           # assign NET = NET after the rename
        out.append(l)
    return "\n".join(out), ren


def emit(text, words=None, lanes=None, vectors=True, demote=(), **kw):
    text, ren = prefer_net_names(text)
    if ren:
        lanes = [(n, [ren.get(q, q) for q in qs]) for n, qs in lanes or []]
        words = {ren.get(q, q): v for q, v in words.items()} if words else words
    (d, comb, sinks, ffs, chains, leftover, s_sub, alias_map, stats, blocked, rawr) = transform(text, **kw)
    lines = d.lines
    sub = dict(alias_map)
    sub.update(s_sub)
    sub_re = (re.compile(r"\b(" + "|".join(re.escape(k) for k in sorted(sub, key=len, reverse=True)) + r")\b")
              if sub else None)
    decl = re.compile(r"\s*(wire|reg|input|output|inout)\b")

    def subst(l):
        if not sub_re or decl.match(l):
            return l
        code, sep, cmt = l.partition("//")
        return sub_re.sub(lambda m: sub[m.group(1)], code) + sep + cmt
    for ch in chains:
        ch.expr = subst(ch.expr)
        ch.cin_s = subst(_sig_str(ch.cin))
    # ---- which chain wires are fully consumed by a vector FF assignment (counter / vector add)
    refs = {}
    cw = [w for ch in chains for w in (ch.wire, f"{ch.wire}_ge")]
    cw_re = re.compile(r"\b(" + "|".join(map(re.escape, sorted(cw, key=len, reverse=True))) + r")\b" if cw else r"(?!)")
    texts = [_expr_of(nd) for nd in comb.values()] + [_expr_of(nd) for nd in sinks.values()]
    texts += [subst(l) for i, l in enumerate(lines[d.start + 1:d.end], d.start + 1) if i not in d.drop_idx]
    texts += [ch.expr for ch in chains]
    for t in texts:
        for m in cw_re.finditer(strip_comment(t)):
            refs[m.group(1)] = refs.get(m.group(1), 0) + 1
    init = {}
    for j in d.reg_idx:
        mi = RE_REG_INIT.match(lines[j])
        if mi:
            init[mi.group(1)] = int(mi.group(2))
    ff_text, ff_stats, vecs = _emit_ffs(ffs, sinks, chains, refs, words, lanes, comb, init, vectors, d.tags,
                                       demote)
    vm = _VecMap(vecs, d.tags)
    stats.update(ff_stats)
    stats["vectors"] = [dict(name=v["name"], kind=v["kind"], bits=v["bits"], order=vec_order(v, vecs), src=v.get("src"),
                             off=v.get("off")) for v in vecs if v["kind"] != "fsm"]
    stats["vector_bits"] = sum(len(v["bits"]) for v in vecs if v["kind"] != "fsm")
    out_comb, wires = [], []
    for ch in chains:
        if ch.flags.get("absorbed"):
            continue
        w = ch.width
        if ch.kind == "compare":
            wires.append(f"    wire {ch.wire};" + (f"  // [{ch.tag}] carry-out of the comparator chain" if ch.tag else ""))
            out_comb.append(f"    assign {ch.wire} = {ch.expr};  // carry-chain comparator, {w} bits")
        else:
            wires.append(f"    wire [{w}:0] {ch.wire};" + (f"  // [{ch.tag}] sums of the carry chain, named from its LSB sum net" if ch.tag else ""))
            out_comb.append(f"    assign {ch.wire} = {ch.expr};  // carry chain: {ch.kind}, {w} bits")
            if ch.kind == "sub" and refs.get(f"{ch.wire}_ge"):
                wires.append(f"    wire {ch.wire}_ge;" + (f"  // [derived] carry-out (no borrow) of {ch.wire}" if ch.tag else ""))
                out_comb.append(f"    assign {ch.wire}_ge = ~{ch.wire}[{w}];")
    muxes = 0
    for net in sorted(comb):
        e = _expr_of(comb[net])
        muxes += "?" in e
        out_comb.append(f"    assign {net} = {e};")
    stats["muxes"] = muxes
    stats["assign_lines"] = len(out_comb)
    out_comb = [w for l in out_comb for w in wrap_line(vm.line(l))]
    ccu_text = [vm.line(subst(lines[c.line_no])) for c in leftover]
    res, placed = [], set()
    for i, l in enumerate(lines):
        if i in d.drop_idx:
            if i == d.first_ccu and "u" not in placed:
                res += ccu_text
                placed.add("u")
            continue
        if i == d.hdr_end and "c" not in placed:
            # registers and chain wires declared right after the port list: every later use follows them
            res.append(l)
            res += [lines[j] for j in d.reg_idx if not vm.has(lines[j])] + vm.decls(init) + wires
            placed.add("c")
            continue
        if i == d.end:
            # all logic last: every wire / reg / hard-IP output net it reads is declared above (iverilog, #245)
            res += ["    // ── Combinational logic (simplified, equivalence-checked against the raw lift) ──"]
            res += out_comb + [""] + ff_text
            placed.add("f")
        res.append(vm.line(subst(l)) if d.start < i < d.end else l)
    if "c" not in placed or "f" not in placed:
        raise ValueError("no combinational anchor in input")
    body = _drop_unreferenced_decls("\n".join(res))
    stats["out_lines"] = body.count("\n") + 1
    stats["ccu_left_raw"] = len(leftover)
    stats["ff_renames"] = ren
    return body, stats, chains


RE_REG_INIT = re.compile(r"^    reg (\w+)\s*=\s*1'b([01]);")
RE_DECL1 = re.compile(r"^    wire (\w+)\s*(?:=\s*[^;]*)?;\s*(//.*)?$")


def _drop_unreferenced_decls(body):
    lines = body.split("\n")
    start = next(i for i, l in enumerate(lines) if l.startswith("module aw2 ("))
    end = next(i for i in range(start, len(lines)) if lines[i].startswith("endmodule"))
    cnt = {}
    for i in range(start, end):
        if RE_DECL1.match(lines[i]):
            continue
        for w in IDENT.findall(strip_comment(lines[i])):
            cnt[w] = cnt.get(w, 0) + 1
    keep = []
    for i, l in enumerate(lines):
        if start < i < end:
            m = RE_DECL1.match(l)
            if m and cnt.get(m.group(1), 0) == 0:
                continue
        keep.append(l)
    return "\n".join(keep)


class _VecMap:
    """Scalar FF names -> bit-indexed uses of the word vectors that own them."""
    RE_BR = re.compile(r"\{([^{}]*)\}")
    RE_BIT = re.compile(r"^(\w+)\[(\d+)(?::(\d+))?\]$")

    def __init__(self, vecs, tags=None):
        self.vecs = vecs
        self.tags = tags or {}
        self.at = {q: (v["name"], i) for v in vecs for i, q in enumerate(v["bits"])}
        self.width = {v["name"]: len(v["bits"]) for v in vecs}
        self.re = (re.compile(r"\b(" + "|".join(re.escape(k) for k in sorted(self.at, key=len, reverse=True)) + r")\b")
                   if self.at else None)

    def has(self, reg_line):
        m = RE_REG_INIT.match(reg_line)
        return bool(m and m.group(1) in self.at)

    def decls(self, init):
        out = []
        for v in self.vecs:
            n = len(v["bits"])
            bits = "".join(str(init.get(q, 0)) for q in reversed(v["bits"]))
            src = ",".join(self.tags.get(q, "-") for q in v["bits"])
            out.append(f"    reg [{n - 1}:0] {v['name']} = {n}'b{bits};  // {v['kind']}, {n} bits  order={vec_order(v, self.vecs)}{' (stage order, not a numeric word)' if v['kind'] == 'shift' else ''}"
                       f"  src={src}  bits={','.join(v['bits'])}")
        return out

    def line(self, l):
        if not self.re:
            return l
        code, sep, cmt = l.partition("//")
        code = self.re.sub(lambda m: f"{self.at[m.group(1)][0]}[{self.at[m.group(1)][1]}]", code)
        return self.RE_BR.sub(self._cat, code) + sep + cmt

    def _cat(self, m):
        items = [x.strip() for x in m.group(1).split(",")]
        if len(items) < 2:
            return m.group(0)
        runs = []
        for it in items:
            b = self.RE_BIT.match(it)
            if not b:
                runs.append([it, None, None])
                continue
            hi = int(b.group(2))
            lo = int(b.group(3)) if b.group(3) else hi
            if runs and runs[-1][1] is not None and runs[-1][0] == b.group(1) and runs[-1][2] == hi + 1:
                runs[-1][2] = lo
            else:
                runs.append([b.group(1), hi, lo])
        if len(runs) == len(items):
            return m.group(0)
        parts = []
        for nm, hi, lo in runs:
            if hi is None:
                parts.append(nm)
            elif lo == 0 and hi == self.width.get(nm, -1) - 1:
                parts.append(nm)
            else:
                parts.append(f"{nm}[{hi}]" if hi == lo else f"{nm}[{hi}:{lo}]")
        return parts[0] if len(parts) == 1 else "{" + ", ".join(parts) + "}"


ORDER_EVIDENCE = {"cnt": "formal-arith", "sum": "formal-arith", "spi": "sim-spi", "shift": "stage"}


def vec_order(v, vecs):
    """Evidence string for the bit order of vector v (see _plan_vectors); copies inherit from their source."""
    if v["kind"] == "copy":
        src = next((u for u in vecs if u["name"] == v.get("src")), None)
        return f"copy-of:{v.get('src')}+{v.get('off', 0)}({vec_order(src, vecs) if src else '?'})"
    if v["kind"] == "shift":
        return "stage"
    return ORDER_EVIDENCE.get(v["kind"], "none")


def _short(q):
    return re.sub(r"^(spec_)?(reg_)?", "", q)


class _Cof:
    """Cofactoring / evaluation of next-state cones over the combinational DAG with a set S of state nets."""

    def __init__(self, comb, S):
        self.comb, self.S, self._dep = comb, set(S), {}

    def dep(self, n):
        if n in self.S:
            return True
        if n not in self.comb:
            return False
        r = self._dep.get(n)
        if r is None:
            self._dep[n] = False
            r = any(self.dep(l) for l in self.comb[n].leaves)
            self._dep[n] = r
        return r

    def state_deps(self, nd, seen=None):
        """Members of S that node nd's cone reads."""
        seen = set() if seen is None else seen
        out = set()
        for l in nd.leaves:
            if l in seen:
                continue
            seen.add(l)
            if l in self.S:
                out.add(l)
            elif l in self.comb:
                out |= self.state_deps(self.comb[l], seen)
        return out

    def dep_node(self, nd):
        return any(self.dep(l) for l in nd.leaves)

    def conds(self, nd, out, seen):
        for l in nd.leaves:
            if l in self.S or l.startswith("1'b") or l in seen:
                continue
            seen.add(l)
            if self.dep(l):
                self.conds(self.comb[l], out, seen)
            else:
                out.add(l)

    def ev(self, nd, env, memo):
        a = 0
        for i, l in enumerate(nd.leaves):
            if l in env:
                v = env[l]
            elif l.startswith("1'b"):
                v = int(l[3])
            else:
                v = memo.get(l)
                if v is None:
                    v = memo[l] = self.ev(self.comb[l], env, memo)
            a |= v << i
        return (nd.tt >> a) & 1

    @staticmethod
    def _wrap(t):
        return t if re.fullmatch(r"~?[\w\[\]:]+", t) else f"({t})"

    def fold(self, tt, kids):
        """kids: [('k', 0|1) | ('e', text)] -> same form."""
        kids = list(kids)
        for i in range(len(kids) - 1, -1, -1):
            if kids[i][0] == "k":
                tt = tt_cofactor(tt, len(kids), i, kids[i][1])
                del kids[i]
        leaves = [k[1] for k in kids]
        tt, leaves = tt_reduce(tt, leaves)
        if not leaves:
            return ("k", tt & 1)
        if tt == 0b10 and len(leaves) == 1:
            return ("e", leaves[0])
        return ("e", render(tt, [self._wrap(x) for x in leaves]).s.replace("~~", ""))

    def cof(self, nd, s_env, memo):
        return self.fold(nd.tt, [self.cof_net(l, s_env, memo) for l in nd.leaves])

    def cof_net(self, l, s_env, memo):
        if l in s_env:
            return ("k", s_env[l])
        if l.startswith("1'b"):
            return ("k", int(l[3]))
        if not self.dep(l):
            return ("e", l)
        if l not in memo:
            memo[l] = self.cof(self.comb[l], s_env, memo)
        return memo[l]


def _txt(k):
    return f"1'b{k[1]}" if k[0] == "k" else k[1]


FSM_MAX_BITS = 4          # 2**4 case arms; wider groups stay as scalar always blocks
FSM_EVAL_BUDGET = 1 << 17  # states x condition assignments enumerated for the reachable-state table


def _sccs(nodes, succ):
    """Strongly connected components of a small digraph (Tarjan, iterative-safe sizes <= a DANA word)."""
    idx, low, st, on, out, c = {}, {}, [], set(), [], [0]

    def go(v):
        idx[v] = low[v] = c[0]
        c[0] += 1
        st.append(v)
        on.add(v)
        for w in succ.get(v, ()):
            if w not in idx:
                go(w)
                low[v] = min(low[v], low[w])
            elif w in on:
                low[v] = min(low[v], idx[w])
        if low[v] == idx[v]:
            comp = []
            while True:
                w = st.pop()
                on.discard(w)
                comp.append(w)
                if w == v:
                    break
            out.append(comp)

    for v in nodes:
        if v not in idx:
            go(v)
    return out


def _fsm_candidates(qs, fby, sinks, comb):
    """Split a DANA word into groups whose bits' next-state cones read each other (strongly connected, size >= 2)."""
    cf = _Cof(comb, qs)
    succ = {q: set().union(*(cf.state_deps(nd) for nd in (sinks.get((t, q)) for t in ("d", "ce", "lsr")) if nd is not None)) - {q}
            for q in qs}
    comps = [c for c in _sccs(qs, succ) if len(c) >= 2]
    return [sorted(c, key=lambda q: fby[q].order) for c in sorted(comps, key=lambda c: min(fby[q].order for q in c))]


def _plan_fsms(per_group, fby, sinks, comb, words, init, taken, used, tags=None):
    """Small self-feeding FF groups (DANA word, one clock) -> case-style next-state block.

    The block is the exact per-state cofactor of every bit's next-state cone (all 2**n states), so it is
    equivalent for any input.  The state-register packing (bit i = i-th FF) is a label only, not a recovered
    encoding.  Reachability treats the state-independent condition nets as free inputs (over-approximation)."""
    if not words:
        return [], set()
    byw = {}
    for q, (wid, _) in words.items():
        if q in fby and q not in taken:
            byw.setdefault(wid, []).append(q)
    fsms, grabbed = [], set()
    cands = []
    for wid, wq in sorted(byw.items()):
        wq.sort(key=lambda q: fby[q].order)
        cands += [(wid, c) for c in _fsm_candidates(wq, fby, sinks, comb)]
    for wid, qs in cands:
        n = len(qs)
        if not (2 <= n <= FSM_MAX_BITS) or len({fby[q].clk for q in qs}) != 1 or any(q in grabbed for q in qs):
            continue
        cf = _Cof(comb, qs)
        nodes = {q: [sinks.get((t, q)) for t in ("d", "ce", "lsr")] for q in qs}
        if not all(any(nd is not None and cf.dep_node(nd) for nd in nodes[q]) for q in qs):
            continue
        stem = stem_of(qs, tags or {})
        name = f"fsm_{stem}" if stem else f"fsm_{_short(qs[0])}"
        if name in used:
            continue
        conds, seen = set(), set()
        for q in qs:
            for nd in nodes[q]:
                if nd is not None:
                    cf.conds(nd, conds, seen)
        conds = sorted(conds)
        fs = dict(kind="fsm", name=name, bits=qs, clk=fby[qs[0]].clk, wid=wid, n_conditions=len(conds))
        # ---- exact next state per state value: cofactor expressions
        arms = {}
        for s in range(1 << n):
            s_env = {q: (s >> i) & 1 for i, q in enumerate(qs)}
            memo, row = {}, []
            for i, q in enumerate(qs):
                f = fby[q]
                dn, cen, ln = nodes[q]
                kd = cf.cof(dn, s_env, memo)
                kce = cf.cof(cen, s_env, memo) if cen is not None else ("k", 1)
                kl = cf.cof(ln, s_env, memo) if ln is not None else ("k", 0)
                lv = f.lsrval if f.lsrval is not None else 0
                # next = lsr ? lsrval : (ce ? d : q)   over [lsr, ce, d, q]
                tt = 0
                for a in range(16):
                    l_, c_, d_, q_ = a & 1, a >> 1 & 1, a >> 2 & 1, a >> 3 & 1
                    tt |= (lv if l_ else (d_ if c_ else q_)) << a
                nx = cf.fold(tt, [kl, kce, kd, ("k", s_env[q])])
                row.append(nx)
            arms[s] = row
        fs["arms"] = arms
        # ---- reachable-state table (conditions free)
        s0 = sum(init.get(q, 0) << i for i, q in enumerate(qs))
        fs["init_state"] = s0
        if (1 << n) * (1 << len(conds)) <= FSM_EVAL_BUDGET:
            trans = {s: set() for s in range(1 << n)}
            for s in range(1 << n):
                for ca in range(1 << len(conds)):
                    env = {q: (s >> i) & 1 for i, q in enumerate(qs)}
                    env.update({c: (ca >> j) & 1 for j, c in enumerate(conds)})
                    memo, t = {}, 0
                    for i, q in enumerate(qs):
                        dn, cen, ln = nodes[q]
                        if ln is not None and cf.ev(ln, env, memo):
                            v = fby[q].lsrval or 0
                        elif cen is None or cf.ev(cen, env, memo):
                            v = cf.ev(dn, env, memo)
                        else:
                            v = env[q]
                        t |= v << i
                    trans[s].add(t)
            reach, todo = {s0}, [s0]
            while todo:
                for t in trans[todo.pop()]:
                    if t not in reach:
                        reach.add(t)
                        todo.append(t)
            fs["reachable"] = sorted(reach)
            fs["transitions"] = {s: sorted(trans[s]) for s in sorted(reach)}
        else:
            fs["reachable"] = None
        fsms.append(fs)
        grabbed.update(qs)
        used.add(name)
    return fsms, grabbed


def _fsm_lines(fs):
    n, nm, qs = len(fs["bits"]), fs["name"], fs["bits"]
    reach = fs["reachable"]
    lab = {}
    out = []
    if reach is not None:
        for s in reach:
            lab[s] = f"{nm}_S{s}"
        out.append("    localparam [%d:0] " % (n - 1) + ", ".join(f"{lab[s]} = {n}'d{s}" for s in reach) + ";")
    out += [f"    always @(posedge {fs['clk']}) begin", f"        case ({nm})"]
    for s in range(1 << n):
        tag = lab.get(s, f"{n}'d{s}")
        cm = ""
        if reach is not None:
            cm = ("  // initial" if s == fs["init_state"] else "") if s in lab else "  // unreachable from the initial state"
        row = [(i, e) for i, e in enumerate(fs["arms"][s]) if e != ("k", (s >> i) & 1)]
        if not row:
            out.append(f"            {tag}: ;{cm}  // holds")
            continue
        out.append(f"            {tag}: begin{cm}")
        for i, e in row:
            out.append(f"                {qs[i]} <= {_txt(e)};")
        out.append("            end")
    out += ["        endcase", "    end", ""]
    return out


MEANING_TAGS = ("analyst", "board", "spi", "pads", "derived", "clock", "prim")


def stem_of(bits, tags):
    """Common stem of the bit identifiers (trailing `_<n>` stripped) when every bit has a meaning-bearing DB name, else None."""
    stems = set()
    for q in bits:
        m = re.match(r"^(.+?)_?\d+$", q)
        if tags.get(q) not in MEANING_TAGS or not m:
            return None
        stems.add(m.group(1))
    return stems.pop() if len(stems) == 1 else None


def _plan_vectors(per_group, lanes, used, tags=None, demote=()):
    """Word vectors, only where the bit order is checked (evidence: ORDER_EVIDENCE; the checks live in machxo2_simplify).  -> (vecs, at {q: (name, idx)}).

    kinds: cnt/sum (CCU2 chain bit position), shift (shift position), spi (spi_registers bit_fields), copy (bit j of
    a vector loaded into bit i of a same-control-set group, so bit order carries over).
    demote: vector names that stay scalar (failed their order check)."""
    vecs, at = [], {}

    def add(kind, name, bits, **extra):
        if len(bits) < 2 or len(set(bits)) != len(bits) or any(q in at for q in bits):
            return False
        stem = stem_of(bits, tags or {})
        if stem and stem not in used:
            name = stem
        if name in used or name in demote:
            return False
        used.add(name)
        vecs.append(dict(kind=kind, name=name, bits=list(bits), **extra))
        for i, q in enumerate(bits):
            at[q] = (name, i)
        return True

    nm = {"cnt": "cnt", "vec": "sum", "shift": "shift"}
    for _, fl, stmts in per_group:
        for kind, qs, dd, lv in stmts:
            if kind in nm:
                add("cnt" if kind == "cnt" else ("shift" if kind == "shift" else "sum"), f"{nm[kind]}_{_short(qs[0])}", qs)
    for name, qs in lanes or []:
        add("spi", name, qs)
    changed = True
    while changed:
        changed = False
        for _, fl, stmts in per_group:
            by_u = {}
            for kind, qs, dd, lv in stmts:
                if kind == "ff" and qs[0] not in at and dd in at:
                    u, j = at[dd]
                    by_u.setdefault(u, []).append((j, qs[0]))
            for u, items in by_u.items():
                items.sort()
                js = [j for j, _ in items]
                if len(set(js)) != len(js):
                    continue
                run = [items[0]]
                for it in items[1:] + [None]:
                    if it is not None and it[0] == run[-1][0] + 1:
                        run.append(it)
                        continue
                    if len(run) >= 2 and add("copy", f"w_{_short(run[0][1])}", [q for _, q in run], src=u, off=run[0][0]):
                        changed = True
                    run = [it] if it is not None else []
    return vecs, at


def _merge_copies(stmts, at):
    """Single-bit FF statements writing consecutive bits of one vector from consecutive bits of another -> one vector statement."""
    cand = {}
    for k, (kind, qs, dd, lv) in enumerate(stmts):
        if kind == "ff" and qs[0] in at and dd in at:
            cand[k] = (at[qs[0]], at[dd], lv)
    used_k, merged = set(), {}
    order = sorted(cand, key=lambda k: (cand[k][0][0], cand[k][1][0], cand[k][0][1]))
    run = []

    def flush():
        if len(run) >= 2:
            ks = [k for k in run]
            merged[min(ks)] = ("copy", [stmts[k][1][0] for k in ks],
                               "{" + ", ".join(stmts[k][2] for k in reversed(ks)) + "}", stmts[ks[0]][3])
            used_k.update(ks)
    for k in order:
        if run:
            (v0, i0), (u0, j0), l0 = cand[run[-1]]
            (v1, i1), (u1, j1), l1 = cand[k]
            if v1 == v0 and u1 == u0 and i1 == i0 + 1 and j1 == j0 + 1 and l1 == l0:
                run.append(k)
                continue
            flush()
        run = [k]
    flush()
    out = []
    for k, t in enumerate(stmts):
        if k in merged:
            out.append(merged[k])
        elif k not in used_k:
            out.append(t)
    return out


def _emit_ffs(ffs, sinks, chains, refs, words=None, lanes=None, comb=None, init=None, vectors=True, tags=None,
              demote=()):
    st = dict(ff_groups=0, shift_regs=0, counters=0, vector_assigns=0)
    chain_by_wire = {ch.wire: ch for ch in chains}
    groups = {}
    for f in ffs:
        dn, cen, ln = sinks[("d", f.q)], sinks.get(("ce", f.q)), sinks.get(("lsr", f.q))
        f.dx = _expr_of(dn)
        f.cex = _expr_of(cen) if cen else None
        f.lx = _expr_of(ln) if ln else None
        groups.setdefault((f.clk, f.cex, f.lx), []).append(f)
    per_group = []
    for key, fl in sorted(groups.items(), key=lambda kv: min(f.order for f in kv[1])):
        per_group.append((key, fl, _vectorise(fl, chain_by_wire, refs, st)))
    used = {f.q for f in ffs} | set(comb or ())
    vecs, at = _plan_vectors(per_group, lanes, used, tags, demote) if vectors else ([], {})
    fby = {f.q: f for f in ffs}
    fsms, grabbed = (_plan_fsms(per_group, fby, sinks, comb or {}, words, init or {}, set(at), used, tags)
                     if vectors else ([], set()))
    for fs in fsms:
        vecs.append(dict(kind="fsm", name=fs["name"], bits=fs["bits"]))
    st["vector_count"] = sum(1 for v in vecs if v["kind"] != "fsm")
    st["fsms"] = [dict(name=fs["name"], bits=fs["bits"], clk=fs["clk"], n_conditions=fs["n_conditions"],
                       init_state=fs["init_state"], reachable=fs["reachable"], transitions=fs.get("transitions"))
                  for fs in fsms]
    vm = _VecMap(vecs)
    out = []
    for (clk, cex, lx), fl, stmts in per_group:
        stmts = [t for t in stmts if t[1][0] not in grabbed]
        stmts = _merge_copies(stmts, at)
        if not stmts:
            continue
        hdr = f"    // {len(fl)} FF" + ("s" if len(fl) > 1 else "") + f", clk={clk}"
        if cex:
            hdr += f", CE={cex}"
        if lx:
            hdr += f", sync reset/set={lx}"
        out += [hdr, f"    always @(posedge {clk}) begin"]
        if words:
            # keep FFs of one structural word (DANA group) adjacent, label each run; statement order is free
            stmts.sort(key=lambda t: (words.get(t[1][0], (1 << 30, 0))[0], min(f.order for f in fl if f.q in t[1])))
        last_w = None
        for kind, qs, dd, lv in stmts:
            if words:
                w = words.get(qs[0])
                if w and w[0] != last_w:
                    out.append(f"        // word group W{w[0]} ({w[1]} bits, structural grouping)")
                last_w = w[0] if w else None
            q = qs[0] if len(qs) == 1 else "{" + ", ".join(reversed(qs)) + "}"
            cmt = {"cnt": "  // counter", "vec": "  // carry-chain arithmetic", "shift": "  // shift register",
                   "copy": "  // vector copy"}.get(kind, "")
            cond = f"if ({cex}) " if cex else ""
            if lx:
                val = f"1'b{lv}" if len(qs) == 1 else f"{len(qs)}'d{0 if lv == 0 else (1 << len(qs)) - 1}"
                out.append(f"        if ({lx}) {q} <= {val};")
                out.append(f"        else {cond}{q} <= {dd};{cmt}")
            elif cex:
                out.append(f"        if ({cex}) {q} <= {dd};{cmt}")
            else:
                out.append(f"        {q} <= {dd};{cmt}")
        out += ["    end", ""]
        st["ff_groups"] += 1
    for fs in fsms:
        out += [f"    // FSM {fs['name']}: {len(fs['bits'])} state bits, clk={fs['clk']}"
                + (f", {len(fs['reachable'])} of {1 << len(fs['bits'])} states reachable (conditions free)"
                   if fs["reachable"] is not None else "")]
        out += _fsm_lines(fs)
    return [w for l in out for w in wrap_line(vm.line(l))], st, vecs


def _vectorise(fl, chain_by_wire, refs, st):
    """[(kind, [q LSB first], d text, lsrval)] covering fl, original order."""
    fl = sorted(fl, key=lambda f: f.order)
    taken, stmts = set(), []
    byq = {f.q: f for f in fl}
    pat = re.compile(r"^(\w+)\[(\d+)\]$")
    by_chain = {}
    for f in fl:
        m = pat.match(f.dx)
        if m and m.group(1) in chain_by_wire and chain_by_wire[m.group(1)].kind in ("add", "addc"):
            by_chain.setdefault(m.group(1), []).append((int(m.group(2)), f))
    for w, items in by_chain.items():
        items.sort(key=lambda t: t[0])
        ch = chain_by_wire[w]
        idxs = [i for i, _ in items]
        # all W bits written exactly once, wire referenced nowhere else (no carry-out read)
        if (len(items) >= 2 and idxs == list(range(ch.width)) and refs.get(w, 0) == ch.width
                and len(set(f.lsrval for _, f in items)) == 1):
            qs = [f.q for _, f in items]
            selfb = sum(1 for x, q in zip(ch.xs, qs) if x[0] == "n" and not x[2] and x[1] == q)
            is_cnt = selfb >= max(2, ch.width - 1)
            stmts.append(("cnt" if is_cnt else "vec", qs, ch.expr, items[0][1].lsrval))
            ch.flags["absorbed"] = True
            st["counters" if is_cnt else "vector_assigns"] += 1
            taken.update(qs)
    nxt = {}
    for f in fl:
        if f.q not in taken and f.dx in byq and f.dx != f.q and f.dx not in taken:
            nxt.setdefault(f.dx, []).append(f)
    for s in fl:
        if s.q in taken or (s.dx in byq and s.dx != s.q and s.dx not in taken):
            continue
        seq = [s]
        while len(nxt.get(seq[-1].q, [])) == 1:
            n = nxt[seq[-1].q][0]
            if n.q in [x.q for x in seq] or n.lsrval != s.lsrval:
                break
            seq.append(n)
        if len(seq) >= 3:
            qs = [f.q for f in seq]
            stmts.append(("shift", qs, "{" + ", ".join(reversed([s.dx] + qs[:-1])) + "}", s.lsrval))
            st["shift_regs"] += 1
            taken.update(qs)
    for f in fl:
        if f.q not in taken:
            stmts.append(("ff", [f.q], f.dx, f.lsrval))
    order = {f.q: f.order for f in fl}
    stmts.sort(key=lambda t: min(order[q] for q in t[1]))
    return stmts
