#!/usr/bin/env python3.15t
"""Generic evaluator for single-bit combinational `assign` lines of an emitted RTL file (ops ~ ! & | ^ ?: and 1-bit literals).
Leaves (regs, ports, undeclared names) take values from `env`; `name[i]` bit-selects are leaf tokens.
"""
import re

TOK = re.compile(r"\s*(\d+'[bdh][0-9a-fA-F_]+|[A-Za-z_][\w$]*(?:\[\d+\])?|[~!&|^?:()])")
ASSIGN = re.compile(r"\s*assign\s+([A-Za-z_][\w$]*)\s*=\s*(.*?);\s*(//.*)?$")


def tokenize(s):
    pos, out = 0, []
    while pos < len(s):
        m = TOK.match(s, pos)
        if not m:
            if not s[pos:].strip():
                break
            raise ValueError(f"cannot tokenize {s[pos:pos + 30]!r}")
        out.append(m.group(1))
        pos = m.end()
    return out


class _Parser:
    """Precedence (high to low): ~ ! , & , ^ , | , ?: ."""

    def __init__(self, toks):
        self.t, self.i = toks, 0

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else None

    def eat(self):
        self.i += 1
        return self.t[self.i - 1]

    def tern(self):
        c = self.bin(0)
        if self.peek() == "?":
            self.eat()
            a = self.tern()
            if self.eat() != ":":
                raise ValueError("expected ':'")
            return ("?", c, a, self.tern())
        return c

    LEVELS = ("|", "^", "&")

    def bin(self, lvl):
        if lvl == len(self.LEVELS):
            return self.un()
        op, left = self.LEVELS[lvl], self.bin(lvl + 1)
        while self.peek() == op:
            self.eat()
            left = (op, left, self.bin(lvl + 1))
        return left

    def un(self):
        t = self.eat()
        if t in ("~", "!"):
            return ("~", self.un())
        if t == "(":
            e = self.tern()
            if self.eat() != ")":
                raise ValueError("expected ')'")
            return e
        m = re.match(r"(\d+)'([bdh])([0-9a-fA-F_]+)$", t)
        if m:
            return ("c", int(m.group(3).replace("_", ""), {"b": 2, "d": 10, "h": 16}[m.group(2)]) & 1)
        return ("v", t)


class Graph:
    def __init__(self, text):
        self.assigns, self._ast = {}, {}
        for line in text.splitlines():
            m = ASSIGN.match(line)
            if m:
                self.assigns[m.group(1)] = m.group(2)

    @classmethod
    def load(cls, path):
        with open(path) as f:
            return cls(f.read())

    def ast(self, name):
        if name not in self._ast:
            p = _Parser(tokenize(self.assigns[name]))
            e = p.tern()
            if p.peek() is not None:
                raise ValueError(f"trailing tokens in assign {name}: {self.assigns[name]}")
            self._ast[name] = e
        return self._ast[name]

    def leaves(self, name, _seen=None, _out=None):
        """Names (incl. bit-selects) reachable from `name` that are not assign targets."""
        seen, out = (set(), set()) if _seen is None else (_seen, _out)
        if name in seen:
            return out
        seen.add(name)
        if name in self.assigns:
            for t in tokenize(self.assigns[name]):
                if re.match(r"[A-Za-z_]", t):
                    self.leaves(t, seen, out)
        else:
            out.add(name)
        return out

    def _ev(self, e, env, memo):
        k = e[0]
        if k == "c":
            return e[1]
        if k == "v":
            n = e[1]
            if n in memo:
                return memo[n]
            if n in env:
                r = env[n]
            elif n in self.assigns:
                r = self._ev(self.ast(n), env, memo)
            else:
                raise KeyError(n)
            memo[n] = r
            return r
        if k == "~":
            return 1 - self._ev(e[1], env, memo)
        if k == "?":
            return self._ev(e[2], env, memo) if self._ev(e[1], env, memo) else self._ev(e[3], env, memo)
        a, b = self._ev(e[1], env, memo), self._ev(e[2], env, memo)
        return a & b if k == "&" else a | b if k == "|" else a ^ b

    def val(self, name, env):
        """Value of `name` under `env` (leaf -> 0/1; an env entry also overrides an assign target)."""
        return self._ev(("v", name), env, {})
