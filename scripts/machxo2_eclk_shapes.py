"""ECLKSYNCA chain shapes read from a Diamond oracle.json (#216).

A chain = PIO PADDI -> ECLKSYNCA (STOP=0) -> one CLKDIVC.  Its shape is the physical footprint a bit-identity proof
covers: ECLKSYNC site, the wire feeding the ECLKI mux, the pad pin, the CLKDIV site.  CLKDIVC DIV is not in the
shape (not an ECLKSYNC bit).  Anything else (PLL / OSCH / ECLKBRIDGECS / DLLDELC source, other sink) has no shape.
"""
import re


def chains(oracle):
    """{ECLKSYNC comp name: {"eclksync", "src", "pad", "clkdiv", "stop", "pair": [ECLKI net, ECLKO net]}}."""
    comps = oracle["comps"]
    nets = {n["name"]: n for n in oracle["nets"]}
    pio = {c["pins"].get("PADDI"): c for c in comps if c["type"] == "PIO" and c.get("pins", {}).get("PADDI")}
    out = {}
    for c in comps:
        if c["type"] != "ECLKSYNC":
            continue
        ni, no = c["pins"].get("ECLKI"), c["pins"].get("ECLKO")
        n = nets.get(ni)
        sinks = [x for x in comps if x["type"] == "CLKDIV" and x["pins"].get("CLKI") == no]
        users = [x for x in comps if x is not c and no in x.get("pins", {}).values()]
        if n is None or ni not in pio or len(sinks) != 1 or len(users) != 1 or "STOP=0" not in c["config"]:
            continue
        mux = [a for a in n["arcs"] if re.search(r"_ECLKI\d$", a[1])]
        if len(mux) != 1:
            continue
        out[c["name"]] = {"eclksync": c["site"], "src": mux[0][0].split("_", 1)[1], "pad": pio[ni]["site"],
                          "clkdiv": sinks[0]["site"], "stop": 0, "pair": [ni, no]}
    return out


def key(ch):
    return (ch["eclksync"], ch["src"], ch["pad"], ch["clkdiv"], ch["stop"])
