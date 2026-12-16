"""Stable net anchors for board nets.tsv rows (#210).

Net IDs (nNNNN) are lift-internal and change across lifts; an anchor names the net
by what drives it.  Grammar of the nets.tsv `net` column:
  ff_r7c15_A0.Q   FF output (ffs.q)        lut_r9c13_Ck0.F   LUT-table cell output (luts.z; also dpram_*)
  pin:61          pad net (pad_map.net_in, else net_out)
  R7C15_Q0        tile wire, resolved through the lift's routing
  n2508           legacy lift-internal ID; only with the explicit opt-in
"""
import re

_CELLPIN = re.compile(r"^([a-z][a-z0-9]*_\w+)\.(Q|F|Z)$")   # ff_*, lut_*, dpram_*, ...: luts.cell ids
_PAD = re.compile(r"^pin:(\d+)$")
_WIRE = re.compile(r"^R(\d+)C(\d+)_(\w+)$")
_NETID = re.compile(r"^n\d+$")


def parse_anchor(s):
    """-> ('cellpin', cell, pin) | ('pad', pin) | ('wire', r, c, wire) | ('netid', s); ValueError otherwise."""
    s = s.strip()
    if m := _CELLPIN.match(s):
        return ("cellpin", m.group(1), m.group(2))
    if m := _PAD.match(s):
        return ("pad", int(m.group(1)))
    if m := _WIRE.match(s):
        return ("wire", int(m.group(1)), int(m.group(2)), m.group(3))
    if _NETID.match(s):
        return ("netid", s)
    raise ValueError(f"unrecognised net anchor {s!r}")


def resolve_anchor(anchor, ff_q, lut_z, pad_nets, wire_fn):
    """Net name for a parsed anchor, or None when it does not resolve.

    ff_q/lut_z: cell -> output net; pad_nets: pin -> net; wire_fn(r, c, wire) -> net|None.
    """
    kind = anchor[0]
    if kind == "cellpin":
        _, cell, pin = anchor
        if cell.startswith("ff_"):
            return ff_q.get(cell) if pin == "Q" else None
        return lut_z.get(cell) if pin in ("F", "Z") else None
    if kind == "pad":
        return pad_nets.get(anchor[1])
    if kind == "wire":
        return wire_fn(anchor[1], anchor[2], anchor[3])
    return None


def resolve_rows(rows, ff_q, lut_z, pad_nets, wire_fn, nets, allow_net_ids, die):
    """rows: (key, ...) tuples.  Return [(net, unverified, row)]; die() on an anchor that does not resolve.

    Without allow_net_ids every nNNNN row is rejected and counted; with it the row is
    kept as-is and marked unverified.  Two rows resolving to one net also die.
    """
    out, seen, legacy = [], {}, []
    for row in rows:
        key = row[0]
        try:
            a = parse_anchor(key)
        except ValueError as e:
            die(f"nets.tsv: {e}")
        if a[0] == "netid":
            if not allow_net_ids:
                legacy.append(key)
                continue
            out.append((key, True, row))
            continue
        net = resolve_anchor(a, ff_q, lut_z, pad_nets, wire_fn)
        if net is None or net not in nets:
            die(f"nets.tsv: anchor {key!r} (name {row[1]!r}) does not resolve to a net in this lift")
        if net in seen and seen[net] != row[1]:
            die(f"nets.tsv: anchors {seen[net]!r} and {row[1]!r} both resolve to net {net}")
        seen[net] = row[1]
        out.append((net, False, row))
    if legacy:
        print(f"  nets.tsv: REJECTED {len(legacy)} rows keyed by lift-internal net IDs (e.g. {legacy[0]}); "
              f"re-key with scripts/nets_tsv_rekey.py or pass --allow-unverified-net-ids")
    return out
