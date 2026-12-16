#!/usr/bin/env python3.15t
"""Inventory Diamond-oracle (component, attribute) pairs the MachXO2 gate never scores (#105).

Walks every oracle.json of the 12 gate sets, splits each comp's `config` into attributes
(`KEY:value` and `PRIM:::A=v:PIN=tie` forms), and checks each against SCORED, the table of what
machxo2_oracle_compare.py / machxo2_oracle_fields.py read.  Counts designs (not comps).
Output: stdout + tmp/logs/machxo2_unscored_fields.log + tmp/unscored_fields.json.
Usage:  python3.15t scripts/machxo2_unscored_fields.py [--min-designs N]
Keep SCORED in step with the scorers: a field added to a scorer moves here.
"""
import argparse
import glob
import json
import os
import re
import sys
from collections import Counter, defaultdict

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import machxo2_gate as G  # noqa: E402  (dirs)

LOG = os.path.join(REPO, "tmp", "logs", "machxo2_unscored_fields.log")
OFF = "#OFF"
_slice_ff = lambda f: f.get("REGMODE", OFF) != OFF  # noqa: E731


# type -> {attr key: predicate(fields) -> scored here?}.  Key = NAME or NAME.k (kv inside a prim token).
def _always(_f):
    return True


SCORED = {
    "SLICE": {
        "MODE": _always, "K0": _always, "K1": _always, "K0.H0": _always, "K1.H1": _always,
        "CCU2.S0": _always, "CCU2.S1": _always, "CCU2.INJECT1_0": _always, "CCU2.INJECT1_1": _always,
        "F0": _always, "F1": _always, "OFX0": _always, "OFX1": _always,
        "REGMODE": _slice_ff, "GSR": _slice_ff, "CEMUX": _slice_ff, "CLKMUX": _slice_ff,
        "SRMODE": _slice_ff, "LSRONMUX": _slice_ff,
        "LSRMUX": lambda f: _slice_ff(f) and f.get("LSRMUX", OFF) != OFF,
        "REG0": _slice_ff, "REG1": _slice_ff,
        "REG0.SD": _slice_ff, "REG1.SD": _slice_ff, "REG0.REGSET": _slice_ff, "REG1.REGSET": _slice_ff,
        "LSRMUX.LSR": lambda f: _slice_ff(f) and f.get("LSRMUX", OFF) != OFF,   # tie kv of the scored LSRMUX
    },
    "PIO": {k: _always for k in (
        "IOBUF", "IOBUF.PULLMODE", "IOBUF.DRIVE", "IOBUF.SLEWRATE", "IOBUF.OPENDRAIN", "IOBUF.HYSTERESIS",
        "IOBUF.CLAMP", "IOBUF.IO_TYPE", "DATAMUX", "TRIMUX", "PGMUX", "PADDI", "IOBUF.BANK_VCCIO",
        "TRIMUX.PADDT", "ODMUX", "IOBUF.PERSISTENT")},      # PIO.tie / PIO.ODMUX / PIO.PERSISTENT (#204)
    "EBR": {k: _always for k in (
        "MODE", "DP8KC", "SP8KC", "PDPW8KC")},      # prim token itself; params below
    "PLL": {"MODE": _always, "EHXPLLJ": _always},
    "EFB": {"MODE": _always, "EFB": _always},
    "OSC": {"MODE": _always, "OSCH.NOM_FREQ": _always, "OSCH": _always},
    "SED": {"MODE": _always, "SEDFA": _always, "SEDFA.SED_CLK_FREQ": _always},
    "PCNTR": {"MODE": _always, "PCNTR": _always, "PCNTR.TIMEOUT": _always, "PCNTR.POROFF": _always,
              "PCNTR.STDBYOPT": _always, "PCNTR.WAKEUP": _always},
    "JTAG": {"MODE": _always, "JTAGF": _always, "JTAGF.ER1": _always, "JTAGF.ER2": _always},
    "GSR": {"GSRMODE": _always, "SYNCMODE": _always},
    "CLKDIV": {"MODE": _always, "CLKDIVC": _always, "CLKDIVC.DIV": _always},
    "ECLKSYNC": {"MODE": _always, "ECLKSYNCA": _always, "ECLKSYNCA.STOP": _always},
    "DQSDLL": {"MODE": _always, "DQSDLLC": _always, "DQSDLLC.GSR": _always, "DQSDLLC.LOCK_SENSITIVITY": _always,
               "DQSDLLC.FORCE_MAX_DELAY": _always, "DQSDLLC.FIN": _always},
    "DLLDEL": {"MODE": _always, "DLLDELC": _always, "DLLDELC.DEL_ADJ": _always, "DLLDELC.DEL_VAL": _always},
}
# type presence only (HIP.<t>.present): no attribute is compared
for _t, _m in (("TSALL", "TSALL"), ("START", "START"), ("DCC", "DCCA"), ("DCM", "DCMA"),
               ("ECLKBRIDGECS", "ECLKBRIDGECS"), ("PLLREFCS", "PLLREFCS"), ("CLKFBBUF", "CLKFBBUFA")):
    SCORED[_t] = {"MODE": _always, _m: _always}
SCORED["TSALL"]["TSALL.TSALL"] = lambda f: f.get("TSALL.TSALL") == "1"     # HIP.TSALL.tie (tied 0 = UNDECIDABLE, no bits)
# IOLOGIC family: enums read by iol_fields
_IOL = {k: _always for k in (
    "MODE", "CLKIMUX", "CLKOMUX", "LSRMUX", "LSRIMUX", "LSROMUX", "TSMUX", "CEIMUX", "CEOMUX", "GSR",
    "FF", "OUTREG", "TSREG")}
_IOL.update({"SRMODE": _always, "DELAY": _always, "DELAY.FINE": _always})
_IOL.update({f"DELAY.DEL{i}": _always for i in range(5)})
for _k in ("FF", "OUTREG", "TSREG"):
    _IOL.update({f"{_k}.REGSET": _always, f"{_k}.INREGMODE": _always, f"{_k}.SRMODE": _always})
for _t in ("IOLOGIC", "TIOLOGIC", "BIOLOGIC", "TSIOLOGIC", "BSIOLOGIC"):
    SCORED[_t] = dict(_IOL)

# Attribute families whose members are scored by a pattern (EBR/PLL params come from the vendor model).
SCORED_RX = {
    "EBR": [(re.compile(r"^(DP8KC|SP8KC|PDPW8KC|PDPSC|FIFO8KB)\.(DATA_WIDTH(_[ABRW])?|REGMODE(_[ABRW])?|"
                        r"WRITEMODE(_[AB])?|CSDECODE(_[ABRW])?|GSR|RESETMODE|ASYNC_RESET_RELEASE|WID)$"), _always),
            # constant port ties (EBR.tie): scored for pins the lifter exposes; DP8KC/SP8KC/PDPW8KC/FIFO8KB ties are compared
            (re.compile(r"^(DP8KC|SP8KC|PDPW8KC)\.(CE\w*|OCE\w*|CS\w*|RST\w*|WE\w*|DI\w*|AD\w*|BE\d)$"), _always)],
    "SLICE": [(re.compile(r"^CCU2\.[ABCD][01]$"), _always),     # CCU2.tie
              (re.compile(r"^(WDO\d|WADO\d|WD\dMUX|WAD\dMUX|WCKMUX|WREMUX|DPRAM(\.\w+)?)$"), _always)],   # RAM.* (#204)
    "PLL": [(re.compile(r"^EHXPLLJ\.(CLK\w+|FRACN\w+|FEEDBK_PATH|DPHASE_SOURCE|INTFB_WAKE|MRST_ENA|"
                        r"OUTDIVIDER\w+|PLLRST_ENA|PLL_LOCK_MODE|PLL_USE_WB|PREDIVIDER\w+|STDBY_ENABLE|"
                        r"VCO_BYPASS\w+)$"), _always)],
    "EFB": [(re.compile(r"^EFB\.(EFB_\w+|SPI_\w+)$"), _always)],
    "JTAG": [(re.compile(r"^JTAGF\.JTDO\d$"), _always)],     # HIP.JTAG.tie
}
# attributes that are scored for a SUBSET of designs by a hard-coded exemption, listed for the report
NOTES = {
    ("PIO", "IOBUF.HYSTERESIS"): "only when != NA",
    ("PLL", "EHXPLLJ.*"): "params scored only for keys in the vendor model; ports tied in the 4th segment are not",
}
# pins scored per type (family regex); everything else is covered only through net scoring
PIN_SCORED = {
    "SLICE": re.compile(r"^(A|B|C|D)[01]$|^(F|M|OFX)[01]$|^FCO$|^CLK$|^CE$|^LSR$"),
    "EBR": re.compile(r".*"), "PLL": re.compile(r".*"),
    "IOLOGIC": re.compile(r"^(?!IOLDO$|IOLTO$)"), "TIOLOGIC": re.compile(r"^(?!IOLDO$|IOLTO$)"),
    "BIOLOGIC": re.compile(r"^(?!IOLDO$|IOLTO$)"), "BSIOLOGIC": re.compile(r"^(?!IOLDO$|IOLTO$)"),
    "TSIOLOGIC": re.compile(r"^(?!IOLDO$|IOLTO$)"),
    "OSC": re.compile(r".*"), "SED": re.compile(r".*"), "PCNTR": re.compile(r".*"), "JTAG": re.compile(r".*"),
    "DQSDLL": re.compile(r".*"), "DLLDEL": re.compile(r".*"),
}


def parse_config(cfg):
    """config string -> [(key, value, part_index)]; key = NAME or NAME.k.  idx: -1 plain, 0.. = ':'-segment."""
    out = []
    for tok in (cfg or "").split():
        name, _, rest = tok.partition(":")
        if not rest:
            out.append((name, "", -1))
            continue
        parts = rest.split(":")
        if "=" not in rest and len(parts) == 1:
            out.append((name, rest, -1))
            continue
        out.append((name, parts[0] if parts[0] and "=" not in parts[0] else "", -1))
        for i, p in enumerate(parts):
            for kv in p.split(","):
                if "=" in kv:
                    k, _, v = kv.partition("=")
                    out.append((f"{name}.{k}", v, i))
    return out


def is_scored(typ, key, f):
    pred = SCORED.get(typ, {}).get(key)
    if pred is not None:
        return pred(f)
    return any(rx.match(key) and p(f) for rx, p in SCORED_RX.get(typ, []))


def norm_key(k):
    """Fold per-instance numbering so INITVAL_0A / WADO3 / PLLDATI7 family together."""
    return re.sub(r"(?<=[A-Z_])\d+([A-Z]*)$", r"#\1", k) if not k.startswith("EHXPLLJ.CLK") else k


def design_dirs():
    for name, (_a, b) in G.dirs().items():  # noqa: B007
        base = os.path.join(REPO, b)      # oracle.json lives in the out dir (old: corpus/machxo2/diamond-fuzz)
        for p in sorted(glob.glob(os.path.join(base, "*", "oracle.json"))):
            yield name, p


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-designs", type=int, default=1)
    a = ap.parse_args()
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    seen = defaultdict(set)        # (type, key) -> designs (any value != #OFF)
    uns = defaultdict(set)         # (type, key) -> designs where scored predicate false
    vals = defaultdict(Counter)    # (type, key) -> value -> comps
    pins = defaultdict(set)        # (type, pinfam) -> designs
    pins_uns = defaultdict(set)
    ncomp = Counter()
    ndes = Counter()
    sets = defaultdict(set)
    for sname, p in design_dirs():
        try:
            o = json.load(open(p))
        except Exception as e:  # noqa: BLE001
            print(f"bad {p}: {e}", file=sys.stderr)
            continue
        d = f"{sname}/{os.path.basename(os.path.dirname(p))}"
        ndes[sname] += 1
        for c in o["comps"]:
            t = c["type"]
            ncomp[t] += 1
            fp = {}
            for k, v, _i in parse_config(c["config"]):
                fp.setdefault(k, v)
            for k, v, _i in parse_config(c["config"]):
                if v == OFF:
                    continue
                key = (t, norm_key(k))
                seen[key].add(d)
                sets[key].add(sname)
                if len(vals[key]) < 40 or v in vals[key]:
                    vals[key][v] += 1
                if not is_scored(t, k, fp):
                    uns[key].add(d)
            for pn, net in c["pins"].items():
                fam = re.sub(r"\d+", "#", pn)
                pins[(t, fam)].add(d)
                rx = PIN_SCORED.get(t)
                if rx is None or not rx.match(pn):
                    pins_uns[(t, fam)].add(d)
    lines = [f"designs per set: {dict(ndes)}   total {sum(ndes.values())}",
             f"comps by type: {dict(ncomp.most_common())}", "",
             "== UNSCORED attributes (type, key): designs where present non-#OFF and not compared; set count; top values ==",
             f"{'type':14} {'attribute':32} {'designs':>7} {'of_present':>10} {'sets':>4}  values"]
    rows = sorted(((len(v), k) for k, v in uns.items() if len(v) >= a.min_designs), reverse=True)
    for n, k in rows:
        top = ", ".join(f"{v or '(flag)'}x{c}" for v, c in vals[k].most_common(5))
        lines.append(f"{k[0]:14} {k[1]:32} {n:7d} {len(seen[k]):10d} {len(sets[k]):4d}  {top}")
    lines += ["", "== UNSCORED pin families (not read by a pin-level scorer; net scoring may still cover the wire) ==",
              f"{'type':14} {'pin':20} {'designs':>7}"]
    for n, k in sorted(((len(v), k) for k, v in pins_uns.items()), reverse=True):
        lines.append(f"{k[0]:14} {k[1]:20} {n:7d}")
    lines += ["", "== SCORED attributes with design counts (reference) =="]
    for n, k in sorted(((len(v), k) for k, v in seen.items() if k not in uns), reverse=True):
        lines.append(f"{k[0]:14} {k[1]:32} {n:7d}")
    txt = "\n".join(lines)
    print(txt)
    with open(LOG, "w") as fh:
        fh.write(txt + "\n")
    out = os.path.join(REPO, "tmp", "unscored_fields.json")
    json.dump({"unscored": {f"{k[0]}|{k[1]}": {"designs": len(v), "present": len(seen[k]),
                                               "values": vals[k].most_common(40)} for k, v in uns.items()}},
              open(out, "w"), indent=1)


if __name__ == "__main__":
    main()
