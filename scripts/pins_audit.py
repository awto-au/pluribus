#!/usr/bin/env python3.15t
"""Pins audit (#250): every package pin, lift (bits + netlist) vs the board annotation, by field and function.

    python3.15t scripts/pins_audit.py --board boards/aw2-2d82auto --label V07 [--out DIR] [--gate-db F] [--loop-dir D]

Writes DIR/pins_audit.tsv + pins_audit.md (default DIR = tmp/stage/<label>/).  MachXO2 boards; board constants only
from board.toml ([board] device/package, [files] pins_tsv).  board_release.py calls audit() and packs both files.
Verdict per field: match | mismatch | annotation-missing | lift-missing | n/a | bits-silent.
  missing = annotation-missing + lift-missing (both are faults); wrong = mismatch; extra = lifted-used pin the
  annotation lacks.  Headline = matched / (matched + missing + extra + wrong) per field class.
  bits-silent = a claim the bitstream cannot hold (board connection): excluded from the headline, listed as needs-probe.
Log: tmp/logs/pins_audit.log
"""
import argparse
import csv
import json
import logging
import re
import sqlite3
import sys
from collections import deque
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))
log = logging.getLogger("pins_audit")

ATTR_FIELDS = ["IO_TYPE", "DRIVE", "PULLMODE", "SLEWRATE", "OPENDRAIN", "HYSTERESIS", "BANK_VCCIO"]
CLASSES = ["presence", "site", "direction"] + ATTR_FIELDS + ["function", "reg_ref", "shared", "clock_ref", "board_conn"]
VERDICTS = ["match", "mismatch", "annotation-missing", "lift-missing", "extra", "n/a", "bits-silent"]
# IO standard -> VCCIO volts it needs (Lattice MachXO2 sysIO table); unknown standards imply nothing.
VCCIO_OF = {"LVTTL33": "3.3", "LVCMOS33": "3.3", "PCI33": "3.3", "LVCMOS25": "2.5", "SSTL25_I": "2.5", "SSTL25_II": "2.5",
            "LVCMOS18": "1.8", "SSTL18_I": "1.8", "SSTL18_II": "1.8", "LVCMOS15": "1.5", "LVCMOS12": "1.2"}
STD_RE = re.compile(r"\b(?:(INPUT|OUTPUT|BIDIR)_)?(LVTTL33|LVCMOS\d\d|SSTL\d\d_I{1,2}|PCI33|HSTL18_I{1,2})\b")
REG_RE = re.compile(r"REG\s*0x([0-9a-fA-F]+)\s*bit\s*(\d+)")
CELL_REG_RE = re.compile(r"REG (?:WRITE|READ) 0x([0-9a-fA-F]+) (\S+) bit (\d+)")
SHARED_RE = re.compile(r"(?:same net as pin|shared with \w+ \(pin) (\d+)")
CLKO_RE = re.compile(r"\b(CLKO(?:P|S3|S2|S))\b")


# ------------------------------------------------------------------------------ annotation ----
def parse_ann(path):
    """aw2-pins.tsv style -> {pin: dict(row col pio dir label function conf chip_ref chip_pin note text)}."""
    out = {}
    for line in Path(path).read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        c = (line.split("\t") + [""] * 14)[:14]
        out[int(c[0])] = dict(row=c[1], col=c[2], pio=c[3], dir=c[4], label=c[5], function=c[6], conf=c[7],
                              chip_ref=c[8], chip_pin=c[9], note=c[13], text=c[6] + " " + c[13])
    return out


def norm_dir(d):
    d = (d or "").strip().lower()
    return {"inout": "bidir", "io": "bidir"}.get(d, d)


def ann_claims(a):
    """Field values the annotation text asserts (no dedicated columns exist for them)."""
    t = a["text"]
    std = STD_RE.search(t)
    drive = re.search(r"drive[- ](\d+)", t)
    pull = re.search(r"pull=(\w+)", t)
    return dict(IO_TYPE=(std.group(0) if std else ""), DRIVE=drive.group(1) if drive else "",
                PULLMODE=pull.group(1) if pull else "", reg=REG_RE.findall(t), shared=SHARED_RE.findall(t),
                clock=CLKO_RE.findall(t))


def std_of(io_type):
    m = STD_RE.search(io_type or "")
    return m.group(2) if m else (io_type or "")


# ------------------------------------------------------------------------------ lifted function ----
class Lift:
    """Netlist view of one label's loop DB: drivers, loads, SPI-register field names."""

    def __init__(self, lc, bs):
        q = lambda s, *a: lc.execute(s, a).fetchall()   # noqa: E731
        self.ffq = {r[1]: r[0] for r in q("select cell, q from ffs where bitstream=?", bs)}
        self.ffd = {r[0]: r[1] for r in q("select cell, d from ffs where bitstream=?", bs)}
        self.lutz = {r[1]: r[0] for r in q("select cell, z from luts where bitstream=?", bs)}
        self.lutin = {r[0]: [x for x in r[1:] if x] for r in q("select cell, a,b,c,d,e,f from luts where bitstream=?", bs)}
        self.names = {r[0]: (r[1], r[2] or "") for r in q("select cell, name, description from cell_names where bitstream=?", bs)}
        kind = {r[0]: r[1] for r in q("select cell, kind from hard_cells where bitstream=?", bs)}
        self.hard = {}
        for cell, port, net in q("select cell, port, net from hard_cell_ports where bitstream=? and direction='out' and net is not null", bs):
            self.hard[net] = (kind.get(cell, "HARD"), cell, port)
        self.fanout = {}
        for net, ct, cell, pin in q("select net, cell_type, cell, pin from net_fanout where bitstream=?", bs):
            self.fanout.setdefault(net, []).append((ct, cell, pin))
        self.oddr, self.pll_out, self.pll_in_pad = {}, {}, {}
        for prim, name, pins in q("select prim, name, pins from hard_ip where bitstream=?", bs):
            p = json.loads(pins)
            if prim == "ODDRXE" and p.get("Q", {}).get("pad_pin"):
                self.oddr[int(p["Q"]["pad_pin"])] = dict(cell=name, **{k: p[k]["net"] for k in ("D0", "D1", "SCLK", "RST")},
                                                         rst_inv=p["RST"].get("inv"))
            elif prim == "EHXPLLJ":
                for port, v in p.items():
                    if v.get("dir") == "out" and v.get("net"):
                        self.pll_out[v["net"]] = port
                    if port == "CLKI" and v.get("pad_pin"):
                        self.pll_in_pad[int(v["pad_pin"])] = name
        self.ts = {r[0]: dict(ts_net=r[1], tsmux=r[2], drv=r[3]) for r in q(
            "select pin, ts_net, tsmux, drv_const from pad_tristate where bitstream=?", bs)}

    def cname(self, cell):
        n = self.names.get(cell)
        return n[0] if n else cell

    def driver(self, net):
        if net in self.ffq:
            return "FF", self.ffq[net]
        if net in self.lutz:
            return "LUT", self.lutz[net]
        if net in self.hard:
            return self.hard[net][0], self.hard[net][1]
        if net in self.pll_out:
            return "PLL", self.pll_out[net]
        return None, None

    def support(self, net, limit=400):
        """Combinational support of a net: FFs / hard cells it ends in, walking back through LUTs only."""
        ffs, hards, seen, todo = [], [], set(), deque([net])
        while todo and len(seen) < limit:
            n = todo.popleft()
            if n in seen:
                continue
            seen.add(n)
            k, cell = self.driver(n)
            if k == "FF":
                ffs.append(cell)
            elif k == "LUT":
                todo.extend(self.lutin.get(cell, []))
            elif k:
                hards.append(f"{k}:{cell}")
        return sorted(set(ffs)), sorted(set(hards))

    def regs_of(self, cells):
        out = set()
        for c in cells:
            m = CELL_REG_RE.search(self.names.get(c, ("", ""))[1])
            if m:
                out.add((m.group(1).lower().lstrip("0") or "0", int(m.group(3)), m.group(2)))
        return out


def regkey(addr, bit):
    return (addr.lower().lstrip("0") or "0", int(bit))


def describe(pin, row, pm, port, L):
    """Lifted function of one used pin -> dict(kind, text, regs, sig, sclk_port, oe_driver, loads)."""
    fn = dict(kind="", text="", regs=set(), sig=None, clk_port="", rst="")
    if pin in L.pll_in_pad:
        fn.update(kind="PLL", text=f"PLL {L.pll_in_pad[pin]} CLKI", sig=("pll", pin))
    elif pin in L.ts:
        t = L.ts[pin]
        k, cell = L.driver(t["ts_net"])
        ffs, hards = L.support(t["ts_net"]) if k else ([], [])
        fn.update(kind="TS", regs=L.regs_of(ffs), sig=("ts", t["ts_net"], t["drv"]),
                  text=f"tri-state pad: drives {t['drv']} when OE ({t['tsmux']} of {L.cname(cell) if cell else t['ts_net']}), else Z"
                       + ("; readback to fabric" if row["direction"] == "bidir" else ""))
    elif pin in L.oddr:
        o = L.oddr[pin]
        port = L.pll_out.get(o["SCLK"], "")
        rk, rcell = L.driver(o["RST"]) if o["RST"] else (None, None)
        fn.update(kind="ODDR", clk_port=port, rst=o["RST"] or "", sig=("oddr", o["SCLK"]), regs=L.regs_of(L.support(o["RST"])[0]) if o["RST"] else set(),
                  text=f"ODDR {o['cell']} D0={o['D0']} D1={o['D1']} SCLK={o['SCLK']}({'PLL ' + port if port else '?'}) "
                       f"RST={'~' if o['rst_inv'] else ''}{L.cname(rcell) if rcell else o['RST']}")
    elif port and re.search(r"EFB (SPI|I2C)", port[2]):
        fn.update(kind="EFB", text=port[2].strip() or "EFB pad", sig=("efb", pin))
    elif pm and row["direction"] in ("out", "bidir"):
        net = pm["net_in"]
        k, cell = L.driver(net)
        if k:
            ffs, hards = L.support(net)
            regs = L.regs_of(ffs)
            fn.update(kind=k, regs=regs, sig=("net", net),
                      text=f"driven by {k} {L.cname(cell)} (net {net}); comb support {len(ffs)} FF"
                           + (f", {len(hards)} hard ({','.join(h.split(':')[0] for h in hards[:3])})" if hards else ""))
        else:
            fn.update(sig=("net", net), text=f"no driver found for net {net}")
    elif pm and row["direction"] == "in":
        loads = L.fanout.get(pm["net_in"], [])
        cnt = {}
        for ct, cell, _p in loads:
            tag = "DPRAM" if cell.startswith("dpram") else "CCU2" if cell.startswith("ccu2") else ct
            cnt[tag] = cnt.get(tag, 0) + 1
        k = "loads" if loads else ""
        fn.update(kind=k, sig=("net", pm["net_in"]),
                  text=("loads: " + ", ".join(f"{n} {t}" for t, n in sorted(cnt.items()))) if loads else f"net {pm['net_in']}: no loads")
    if row["role"] and "sysCONFIG" in row["role"] and not fn["kind"]:
        fn.update(kind="cfg", text=row["role"], sig=("cfg", pin))
    elif row["role"] and "sysCONFIG" in row["role"]:
        fn["text"] += "; " + row["role"]
    return fn


# ------------------------------------------------------------------------------ verdicts ----
def V(lift, ann, verdict, detail=""):
    return dict(lift=lift, ann=ann, verdict=verdict, detail=detail)


def cmp_val(lift, ann):
    if lift in ("", None) and ann in ("", None):
        return "n/a"
    if lift in ("", None):
        return "lift-missing"
    if ann in ("", None):
        return "annotation-missing"
    return "match" if str(lift).upper() == str(ann).upper() else "mismatch"


def audit_pin(pin, d, row, a, fn, claims, ann_sigs, lift_sigs, bank_vccio):
    """-> {class: verdict dict}.  d: device pin; row: pinout row (board_release.build_pinout); a: annotation or None."""
    res = {}
    used = row["status"] == "used"
    site = row["pad_site"]
    res["presence"] = (V("used" if used else row["status"], "annotated" if a else "-", "match") if used == bool(a) else
                       V("used", "-", "extra", "lifted-used pin missing from annotation") if used else
                       V(row["status"], "annotated", "lift-missing", "annotated pin not lifted as used"))
    if not (used or a):
        for c in CLASSES[1:]:
            res[c] = V("", "", "n/a", "unused in lift, not annotated")
        return res
    asite = f"R{a['row']}C{a['col']}:PIO{a['pio']}" if a else ""
    res["site"] = V(site, asite, cmp_val(site, asite))
    ld = row["direction"]
    res["direction"] = V(ld, a["dir"] if a else "", cmp_val(ld, norm_dir(a["dir"]) if a else ""),
                         "lift: tri-state output pad (OE-gated)" if ld == "tristate" else "")
    inp = ld == "in"
    lval = dict(IO_TYPE=row["IO_TYPE"], DRIVE=row["DRIVE"], PULLMODE=row["PULLMODE"], SLEWRATE=row["SLEWRATE"],
                OPENDRAIN=row["OPENDRAIN"], HYSTERESIS=row["HYSTERESIS"], BANK_VCCIO=bank_vccio.get(pin, ""))
    if not inp and ld and not row["OPENDRAIN"]:
        lval["OPENDRAIN"] = "OFF(default)"
    if not inp and ld and not row["SLEWRATE"]:
        lval["SLEWRATE"] = "SLOW(default)"
    for f in ATTR_FIELDS:
        lv, av = lval[f], (claims[f] if a else "") if f in ("IO_TYPE", "DRIVE", "PULLMODE") else ""
        if f == "IO_TYPE" and lv and av:
            v = "match" if (std_of(lv) == std_of(av) and (av == std_of(av) or av.upper() == lv.upper())) else "mismatch"
        elif f in ("DRIVE", "SLEWRATE", "OPENDRAIN") and inp and not lv:
            v = "n/a"
        elif f == "HYSTERESIS" and not lv:
            v = "n/a"
        elif f == "BANK_VCCIO" and not lv:
            v = "lift-missing"
        else:
            lv0 = lv.replace("(default)", "")
            v = cmp_val(lv0, av)
            if f == "OPENDRAIN" and v == "lift-missing":
                v = "n/a"
        res[f] = V(lv, av, v, "" if not (f == "IO_TYPE" and v == "mismatch") else "annotation text vs lifted BASE_TYPE")
    # function: lift finds a driver/loads/role consistent with the annotation direction
    if not a:
        res["function"] = V(fn["text"], "", "annotation-missing")
    elif not fn["kind"]:
        res["function"] = V(fn["text"] or "no lifted function", a["function"][:60], "lift-missing")
    else:
        ok = {"out": fn["kind"] in ("FF", "LUT", "ODDR", "TS", "EBR", "EFB", "CCU2", "PLL", "HARD"),
              "in": fn["kind"] in ("loads", "PLL", "cfg", "EFB"), "bidir": fn["kind"] in ("EFB", "TS", "cfg")}.get(norm_dir(a["dir"]), False)
        res["function"] = V(fn["text"], a["function"][:60], "match" if ok else "mismatch")
    # reg_ref
    if a and claims["reg"]:
        want = {regkey(x, y) for x, y in claims["reg"]}
        have = {(x, y) for x, y, _n in fn["regs"]}
        names = ",".join(f"0x{x}.{n}[{y}]" for x, y, n in sorted(fn["regs"]))
        res["reg_ref"] = V(names, ",".join(f"0x{x}[{y}]" for x, y in sorted(want)),
                           "match" if want & have else "mismatch" if have else "lift-missing")
    else:
        res["reg_ref"] = V("", "", "n/a")
    # shared net with another pin
    if a and claims["shared"]:
        other = int(claims["shared"][0])
        s1, s2 = lift_sigs.get(pin), lift_sigs.get(other)
        res["shared"] = V(f"pin {pin} sig {s1} vs pin {other} sig {s2}", f"shared with pin {other}",
                          "lift-missing" if not (s1 and s2) else "match" if s1 == s2 else "mismatch")
    else:
        res["shared"] = V("", "", "n/a")
    # PLL clock output named in the annotation
    if a and claims["clock"] and ld in ("out", "tristate"):
        want = claims["clock"][0]
        res["clock_ref"] = V(f"{fn['kind']} {fn['clk_port']}".strip(), want,
                             "match" if fn["clk_port"] == want else "mismatch",
                             "" if fn["clk_port"] else "lift: pad is not clocked from a PLL output")
    else:
        res["clock_ref"] = V("", "", "n/a")
    # board connection: bitstream cannot hold it
    if a:
        known = a["chip_ref"] not in ("", "?")
        res["board_conn"] = (V("-", f"{a['chip_ref']}.{a['chip_pin']}", "bits-silent", "board wiring not in the bitstream") if known else
                             V("-", "?", "annotation-missing", "annotation has no board destination"))
    else:
        res["board_conn"] = V("-", "", "annotation-missing")
    return res


def probes(pin, d, row, a, fn, claims, res, bank_v):
    """What the bits cannot settle -> [reason strings]."""
    out = []
    used = row["status"] == "used"
    site = row["pad_site"]
    if site:
        v = "/".join(sorted(bank_v.get(row["bank"], set())))
        out.append(f"bank {row['bank']} VCCIO rail: bits imply {v or '?'} V, rail not provable (L/T/R banks encode 2.5 V == 3.3 V, #218)"
                   if d["side"] != "bottom" else f"bank {row['bank']} VCCIO rail: bits imply {v or '?'} V, measure the pin")
    if row["direction"] in ("tristate", "bidir") and fn["kind"] == "TS":
        out.append("board driver / external pull on a tri-state pad: does it float, what pulls it")
    if fn["kind"] == "EFB" or (row["role"] and "sysCONFIG" in row["role"] and used):
        out.append("sysCONFIG vs user-SPI sharing: level during and after configuration")
    if fn["kind"] == "ODDR" and fn["rst"] and not fn["rst"].startswith("1'b"):
        out.append("clock output held by ODDR reset: scope check with the channel off (#315)")
    if a and re.match(r"U[17]_", a["label"]):
        out.append("register -> 74HC595 Q -> relay/attenuator mapping (#30, #275)")
    if a and a["chip_ref"] in ("", "?"):
        out.append("board destination untraced")
    if a and a["conf"].isdigit() and int(a["conf"]) < 8:
        out.append(f"annotation confidence {a['conf']}/10")
    if not used and site and not a:
        out.append(f"external pull/level of an unused pad (lifted PULLMODE {row['PULLMODE'] or 'default'}, "
                   f"{'buffer configured' if row['IO_TYPE'] else 'buffer disabled'})")
    if used and row["direction"] == "in" and row["PULLMODE"] in ("UP", "DOWN"):
        out.append(f"external pull on an input with internal {row['PULLMODE']}")
    return out


# ------------------------------------------------------------------------------ whole board ----
def bank_vccio_map(dpins, rows, vccio_bits):
    """{pin: implied VCCIO V} from IO_TYPE; fallback to the bank-bit value; per-bank consistency in the md."""
    out = {}
    for pin, r in rows.items():
        v = VCCIO_OF.get(std_of(r["IO_TYPE"]), "") if r["IO_TYPE"] and r["IO_TYPE"] != "FAILSAFE_RCV" else ""
        out[pin] = v or vccio_bits.get(pin, "")
    return out


def audit(dpins, rows, ann, lc, bs, vccio_bits=None):
    """rows: {pin: pinout row (status/direction/...)}; ann: parse_ann(); lc/bs: loop DB.  -> (audit rows, headline)."""
    L = Lift(lc, bs)
    padmap = {r["pin"]: dict(r) for r in lc.execute("select * from pad_map where bitstream=?", (bs,))}
    bv = bank_vccio_map(dpins, rows, vccio_bits or {})
    fns, sigs = {}, {}
    for pin, r in rows.items():
        fns[pin] = describe(pin, r, padmap.get(pin), r.get("_port"), L) if r["status"] == "used" else dict(
            kind="", text="", regs=set(), sig=None, clk_port="", rst="")
        sigs[pin] = fns[pin]["sig"]
    bank_v = {}
    for pin, r in rows.items():
        if r["status"] == "used" and bv.get(pin):
            bank_v.setdefault(r["bank"], set()).add(bv[pin])
    out = []
    for pin in sorted(dpins):
        d, r, a = dpins[pin], rows[pin], ann.get(pin)
        fn = fns[pin]
        claims = ann_claims(a) if a else dict(IO_TYPE="", DRIVE="", PULLMODE="", reg=[], shared=[], clock=[])
        res = audit_pin(pin, d, r, a, fn, claims, ann, sigs, bv)
        pr = probes(pin, d, r, a, fn, claims, res, bank_v)
        if r["status"] != "used" and r["pad_site"]:
            ftxt = ((r["role"] + "; " if r["role"] and r["role"] != "unused" else "") + "unused: lifted state, buffer " + ("configured (" + r["IO_TYPE"] + ") but unrouted"
                    if r["IO_TYPE"] else "not enabled (tri-stated)") + f", PULLMODE {r['PULLMODE'] or 'default'}")
        else:
            ftxt = fn["text"] or r["role"]
        out.append(dict(pin=pin, site=r["pad_site"], bank=r["bank"], status=r["status"], role=r["role"], label_ann=a["label"] if a else "",
                        label_lift=r["label"], function_lift=ftxt, function_ann=a["function"] if a else "", res=res, probe=pr))
    return out, headline(out)


def headline(rows):
    """{class: {verdict: n}} + totals.  matched/(matched+missing+extra+wrong)."""
    per = {c: {v: 0 for v in VERDICTS} for c in CLASSES}
    for r in rows:
        for c, x in r["res"].items():
            per[c][x["verdict"]] += 1
    tot = {v: sum(per[c][v] for c in CLASSES) for v in VERDICTS}
    tot["miss"] = tot["annotation-missing"] + tot["lift-missing"]
    return dict(per=per, total=tot)


def frac(h):
    den = h["match"] + h["annotation-missing"] + h["lift-missing"] + h["extra"] + h["mismatch"]
    return h["match"], den, (100.0 * h["match"] / den if den else float("nan"))


def write_tsv(path, rows):
    cols = ["pin", "site", "bank", "status", "label_ann", "label_lift", "function_lift", "function_ann", "needs_probe"]
    for c in CLASSES:
        cols += [f"{c}_lift", f"{c}_ann", f"{c}_verdict"]
    with open(path, "w", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(cols)
        for r in rows:
            line = [r["pin"], r["site"], r["bank"], r["status"], r["label_ann"], r["label_lift"], r["function_lift"],
                    r["function_ann"], " | ".join(r["probe"])]
            for c in CLASSES:
                x = r["res"][c]
                line += [x["lift"], x["ann"], x["verdict"] + (f" ({x['detail']})" if x["detail"] else "")]
            w.writerow(line)


def write_md(path, rows, h, meta):
    L = [f"# Pins audit {meta['label']} ({meta['device']} {meta['package']})", "",
         f"- annotation: `{meta['ann']}`; {len(rows)} package pins; lift = bits + netlist of the loop DB",
         "- match / (match + annotation-missing + lift-missing + extra + mismatch); bits-silent and n/a excluded", ""]
    m, den, pct = frac(h["total"])
    L += [f"## Headline: {m} / {den} = {pct:.1f}%", "",
          "| class | match | mismatch | annotation-missing | lift-missing | extra | bits-silent | n/a | matched/den |",
          "|---|---|---|---|---|---|---|---|---|"]
    for c in CLASSES:
        p = h["per"][c]
        mm, dd, pp = frac(p)
        L.append(f"| {c} | {p['match']} | {p['mismatch']} | {p['annotation-missing']} | {p['lift-missing']} | {p['extra']} | "
                 f"{p['bits-silent']} | {p['n/a']} | {mm}/{dd}" + (f" = {pp:.0f}%" if dd else "") + " |")
    t = h["total"]
    L += [f"| **all** | {t['match']} | {t['mismatch']} | {t['annotation-missing']} | {t['lift-missing']} | {t['extra']} | "
          f"{t['bits-silent']} | {t['n/a']} | {m}/{den} = {pct:.1f}% |", "",
          "SLEWRATE / OPENDRAIN / HYSTERESIS / BANK_VCCIO have no annotation column: every used pin is annotation-missing.", ""]
    L += ["## Mismatches and lift-missing", "", "| pin | class | lift | annotation | verdict | detail |", "|---|---|---|---|---|---|"]
    for r in rows:
        for c in CLASSES:
            x = r["res"][c]
            if x["verdict"] in ("mismatch", "lift-missing", "extra"):
                L.append(f"| {r['pin']} | {c} | {x['lift']} | {x['ann']} | {x['verdict']} | {x['detail']} |")
    L += ["", "## Bank VCCIO (implied by IO_TYPE of used pins)", "", "| bank | used pins | implied VCCIO |", "|---|---|---|"]
    banks = {}
    for r in rows:
        if r["status"] == "used" and r["bank"] != "":
            banks.setdefault(r["bank"], []).append(r["res"]["BANK_VCCIO"]["lift"] or "?")
    for b, vs in sorted(banks.items(), key=lambda x: str(x[0])):
        L.append(f"| {b} | {len(vs)} | {'/'.join(sorted(set(vs)))} |")
    L += ["", "## Needs probe (bits cannot settle)", "", "| reason | pins |", "|---|---|"]
    groups = {}
    for r in rows:
        for x in r["probe"]:
            if not x.startswith("bank "):
                groups.setdefault(x, []).append(f"{r['pin']}" + (f" {r['label_ann']}" if r["label_ann"] else ""))
    for reason, pins in sorted(groups.items(), key=lambda kv: kv[1][0] and int(kv[1][0].split()[0])):
        L.append(f"| {reason} | {', '.join(pins)} |")
    L += ["", "Bank rails: " + "; ".join(sorted({x for r in rows for x in r["probe"] if x.startswith("bank ")})), "",
          "## Unused pins: lifted state", "", "| pin | site | bank | state |", "|---|---|---|---|"]
    for r in rows:
        if r["status"] != "used" and r["site"]:
            L.append(f"| {r['pin']} | {r['site']} | {r['bank']} | {r['function_lift']} |")
    Path(path).write_text("\n".join(L) + "\n")


def run(ctx, out_dir):
    """ctx from board_release.lift_context().  Writes pins_audit.tsv/.md into out_dir -> (rows, headline)."""
    rows_d = ctx["lifted"]
    for pin, r in rows_d.items():
        r["_port"] = ctx["ports"].get(pin)
    vb = {pin: r["BANK_VCCIO"] for pin, r in rows_d.items() if r["BANK_VCCIO"]}
    ann = parse_ann(ctx["ann_path"])
    rows, h = audit(ctx["dpins"], rows_d, ann, ctx["lc"], ctx["bs"], vb)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    write_tsv(out_dir / "pins_audit.tsv", rows)
    write_md(out_dir / "pins_audit.md", rows, h, dict(label=ctx["label"], device=ctx["device"], package=ctx["package"],
                                                      ann=str(ctx["ann_path"])))
    return rows, h


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--board", required=True)
    ap.add_argument("--label", required=True)
    ap.add_argument("--out")
    ap.add_argument("--loop-dir")
    ap.add_argument("--gate-db")
    a = ap.parse_args()
    (REPO / "tmp" / "logs").mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                        handlers=[logging.FileHandler(REPO / "tmp" / "logs" / "pins_audit.log"), logging.StreamHandler()])
    import board_release as BR
    ctx = BR.lift_context(Path(a.board).resolve(), a.label, a.loop_dir, a.gate_db)
    out = Path(a.out) if a.out else REPO / "tmp" / "stage" / a.label
    rows, h = run(ctx, out)
    m, den, pct = frac(h["total"])
    log.info("pins audit %s -> %s: %d pins, headline %d/%d = %.1f%%, totals %s", a.label, out, len(rows), m, den, pct, h["total"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
