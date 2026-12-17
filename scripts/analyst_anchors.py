#!/usr/bin/env python3.15t
"""Analyst annotations keyed by portable anchors, resolved per lift (#248).  No board constants.

TSV (board.toml [files] annotations): anchor<TAB>name<TAB>desc<TAB>evidence; `#` lines and a header row skipped.

Anchor grammar:  <base>[><step>]...[@<cone-hash prefix>]
  base (portable, re-resolved on every lift):
    spi:[BANK:]REGhh.bitN | spi:NAME.bitN | spi:0xNN.bitN   the FF behind that register bit (spi_registers ff_level)
    pin:N                                                    the net of pad N
    wire:RrCc_WIRE                                           the net on that routing wire (arc sink or source side)
  base (version-local: placement differs between bitstreams):
    ff_r5c6_A0 | lut_r1c1_Ak0 | dpram_...  a cell id;  <cell>.Q | <cell>.F  its output net
  step:
    fanout_ff[n]   n-th (1-based) FF reached forward from the current net (D / CE pins, through LUTs; stops at FFs)
    fanin_ff[n]    n-th FF reached backward (through LUTs; stops at FFs, pads and consts)
    order = (LUT hops, cone_hash); [n] omitted = exactly one candidate required; a tie at the chosen position = ambiguous.
  @hex  keeps only final candidates whose cone_hash starts with hex (tie-breaker).
Status per annotation: resolved | ambiguous | orphan.  Anything but resolved is a failure (caller dies), never dropped.
"""
import re
from collections import deque

NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
RE_STEP = re.compile(r"^(fanout_ff|fanin_ff)(?:\[(\d+)\])?$")
RE_SPI = re.compile(r"^spi:(?:(\w+):)?(\w+)\.bit(\d+)$")
RE_WIRE = re.compile(r"^wire:(R\d+C\d+_\w+)$")
RE_CONST = re.compile(r"^\d+'b[01]$")


def read_annotations(path):
    """-> list of dict(anchor, name, desc, evidence, line).  Raises SystemExit on a malformed row."""
    rows, seen = [], {}
    for i, ln in enumerate(open(path).read().splitlines(), 1):
        if not ln.strip() or ln.startswith("#"):
            continue
        c = (ln.split("\t") + ["", "", "", ""])[:4]
        if c[0] == "anchor":
            continue
        a, name, desc, ev = (x.strip() for x in c)
        if not a or not NAME_RE.match(name):
            raise SystemExit(f"{path}:{i}: bad annotation row (anchor {a!r}, name {name!r}; name must be a Verilog identifier)")
        if name in seen:
            raise SystemExit(f"{path}:{i}: name {name!r} already used at line {seen[name]}")
        seen[name] = i
        rows.append(dict(anchor=a, name=name, desc=desc, evidence=ev, line=i))
    return rows


def version_local(anchor):
    return not (anchor.startswith("spi:") or anchor.startswith("pin:"))   # wire: is placement-local


def _net_of_cell(lift, cell):
    if cell in lift.ffs:
        return lift.ffs[cell]["q"]
    if cell in lift.luts:
        return lift.luts[cell]["z"]
    return None


def _order(lift, cands):
    """cands: {ff cell: hops} -> list sorted by (hops, cone_hash, cell)."""
    return sorted(cands, key=lambda c: (cands[c], lift.cone_hash.get(c, ""), c))


def _fanout(lift, net):
    seen, out, q = {net}, {}, deque([(net, 0)])
    while q:
        n, d = q.popleft()
        for ff in lift.ffs_by_d.get(n, []) + lift.ffs_by_ce.get(n, []):
            out.setdefault(ff, d)
        for lut in lift.luts_by_in.get(n, []):
            z = lift.luts[lut]["z"]
            if z and z not in seen:
                seen.add(z)
                q.append((z, d + 1))
    return out


def _fanin(lift, net):
    seen, out, q = {net}, {}, deque([(net, 0)])
    while q:
        n, d = q.popleft()
        if n != net and n in lift.ff_by_q:
            out.setdefault(lift.ff_by_q[n], d)
            continue
        lut = lift.lut_by_z.get(n)
        for x in (lift.luts[lut]["ins"] if lut else []):
            if x and x not in seen and not RE_CONST.match(x):
                seen.add(x)
                q.append((x, d + 1))
    return out


def _spi_cell(lift, spi_bits, m):
    bank, reg, bit = m.group(1), m.group(2), int(m.group(3))
    hits = set()
    for (b, addr, name, bt), cells in spi_bits.items():
        if bt != bit or (bank and b.upper() != bank.upper()):
            continue
        if reg.upper() == f"REG{addr:02X}" or reg == name or reg.lower() == f"0x{addr:02x}":
            hits.update(cells)
    return sorted(hits)


def resolve_one(lift, spi_bits, anchor):
    """-> dict(status, kind, target, note).  kind: cell (FF) | net."""
    base, *rest = anchor.split(">")
    hexf = None
    last = rest[-1] if rest else base
    if "@" in last:
        last, hexf = last.rsplit("@", 1)
        if rest:
            rest[-1] = last
        else:
            base = last
    r = dict(status="orphan", kind=None, target=None, note="")
    kind, cur = None, None
    m = RE_SPI.match(base)
    if m:
        cells = _spi_cell(lift, spi_bits, m)
        if not cells:
            r["note"] = "no ff_level FF behind that SPI register bit in this lift"
            return r
        if len(cells) > 1:
            return dict(r, status="ambiguous", note=f"{len(cells)} FFs: {cells[:4]}")
        kind, cur = "cell", cells[0]
    elif base.startswith("pin:"):
        p = next((p for p in lift.pads if str(p["pin"]) == base[4:]), None)
        net = p and (p.get("net_in") or p.get("net_out"))
        if not net:
            r["note"] = f"pad {base[4:]} not in this lift"
            return r
        kind, cur = "net", net
    elif base.startswith("wire:"):
        wm = RE_WIRE.match(base)
        nets = sorted(getattr(lift, "wire_nets", {}).get(wm.group(1), ())) if wm else []
        if not nets:
            r["note"] = f"no net on routing wire {base[5:]!r} in this lift"
            return r
        if len(nets) > 1:
            return dict(r, status="ambiguous", note=f"wire {base[5:]} carries {len(nets)} nets {nets[:4]}")
        kind, cur = "net", nets[0]
    elif re.match(r"^\w+\.[QF]$", base):
        cell = base[:-2]
        net = _net_of_cell(lift, cell) if (cell in lift.ffs or cell in lift.luts) else None
        if not net:
            r["note"] = f"cell {cell} not in this lift"
            return r
        kind, cur = "net", net
    elif base in lift.ffs:
        kind, cur = "cell", base
    elif base in lift.luts:
        kind, cur = "net", lift.luts[base]["z"]
    else:
        r["note"] = f"base {base!r} not found in this lift"
        return r
    for st in rest:
        sm = RE_STEP.match(st)
        if not sm:
            return dict(r, note=f"bad step {st!r}")
        net = lift.ffs[cur]["q"] if kind == "cell" else cur
        cands = (_fanout if sm.group(1) == "fanout_ff" else _fanin)(lift, net) if net else {}
        cands.pop(cur, None)
        if hexf is not None and st is rest[-1]:
            cands = {c: d for c, d in cands.items() if lift.cone_hash.get(c, "").startswith(hexf)}
        order = _order(lift, cands)
        n = int(sm.group(2) or 1)
        if len(order) < n:
            return dict(r, note=f"{st}: {len(order)} candidates, need {n}")
        key = lambda c: (cands[c], lift.cone_hash.get(c, ""))   # noqa: E731
        tied = [c for c in order if key(c) == key(order[n - 1])]
        if len(tied) > 1 or (not sm.group(2) and len(order) > 1):
            who = tied if len(tied) > 1 else order
            return dict(r, status="ambiguous", note=f"{st}: {len(who)} candidates {who[:4]}")
        kind, cur = "cell", order[n - 1]
    return dict(r, status="resolved", kind=kind, target=cur)


def resolve_all(lift, spi_bits, rows):
    """-> list of report dicts (anchor, name, status, kind, target, version_local, note, desc, evidence)."""
    out = []
    for a in rows:
        r = resolve_one(lift, spi_bits, a["anchor"])
        out.append(dict(anchor=a["anchor"], name=a["name"], version_local=version_local(a["anchor"]), desc=a["desc"],
                        evidence=a["evidence"], **r))
    dup = {}
    for r in out:
        if r["status"] == "resolved":
            dup.setdefault((r["kind"], r["target"]), []).append(r)
    for rs in dup.values():
        if len(rs) > 1:
            for r in rs:
                r["status"], r["note"] = "ambiguous", f"anchors {[x['anchor'] for x in rs]} resolve to the same target"
    return out
