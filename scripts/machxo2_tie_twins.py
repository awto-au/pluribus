#!/usr/bin/env python3.15t
"""EBR / CCU2 constant-tie twin builds (MachXO2): which port ties are visible in the bitstream? (#219)

    python3.15t scripts/machxo2_tie_twins.py [--only NAME ...] [--rebuild] [--record]

Each variant is a base corpus design with ONLY the listed port connections changed (0 / 1 / open / routed).
Per variant: Diamond build, oracle.json tie fields, native-decoded tile enums, byte/config diff vs the base.
Work dir corpus/machxo2/twins/tie/<name>/ (sources tracked, outputs gitignored); log tmp/logs/machxo2_tie_twins.log; result tmp/ties/result.json.
--record also writes twin-identity evidence (PLURIBUS_SQLITE_PATH) and adds evidence_id to each proof row (#232).
--record writes tests/baselines/machxo2_tie_twin_proofs.json (read by machxo2_oracle_compare.py).
"""
import argparse
import json
import os
import re
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import efb_oracle  # noqa: E402
import native_config  # noqa: E402
import toolchain  # noqa: E402
import machxo2_diamond_oracle as DO  # noqa: E402
import machxo2_oracle_fields as XF  # noqa: E402
import diamond_oracle_parse as P  # noqa: E402
import machxo2_twin_common as TC  # noqa: E402

os.environ.setdefault("TRELLIS_DBROOT", toolchain.trellis_dbroot())
LOG = REPO / "tmp" / "logs" / "machxo2_tie_twins.log"
MAIN = Path("/mnt/2tb/git/pluribus")
PROOFS = REPO / "tests" / "baselines" / "machxo2_tie_twin_proofs.json"
EBR_BASE = MAIN / "corpus/machxo2/constructs/dp8kc_vnd_1"
CCU_BASE = MAIN / "corpus/machxo2/constructs/adder_vnd_1"
FIFO_BASE = MAIN / "diamond-fuzz/targets/fifo8kb_x18"      # fuzz.v only: wrapped as a constructs-style project
CE = ["CEA", "OCEA", "CEB", "OCEB"]
CS = ["CSA0", "CSA1", "CSA2", "CSB0", "CSB1", "CSB2"]
RST = ["RSTA", "RSTB"]
DI = [f"DIA{i}" for i in range(1, 9)] + [f"DIB{i}" for i in range(9)]
AD = [f"ADA{i}" for i in range(5, 13)] + [f"ADB{i}" for i in range(5, 13)]
AD0 = ["ADA0", "ADA1", "ADB0", "ADB1"]
# name: (base dir, {pin: replacement connection text | None = drop the port})
VARIANTS = {
    "e_base": (EBR_BASE, {}),
    "e_ce0": (EBR_BASE, {p: "1'b0" for p in CE}),
    "e_ceopen": (EBR_BASE, {p: None for p in CE}),
    "e_cs1": (EBR_BASE, {p: "1'b1" for p in CS}),
    "e_csopen": (EBR_BASE, {p: None for p in CS}),
    "e_rst1": (EBR_BASE, {p: "1'b1" for p in RST}),
    "e_rstopen": (EBR_BASE, {p: None for p in RST}),
    "e_web1": (EBR_BASE, {"WEB": "1'b1"}),
    "e_wea1": (EBR_BASE, {"WEA": "1'b1"}),
    "e_wea0": (EBR_BASE, {"WEA": "1'b0"}),
    # CS tie 1 + CSDECODE 000 vs CS open (tie 0) + CSDECODE 111: same effective decode
    "e_cs0_dec111": (EBR_BASE, {**{p: None for p in CS}, "#CSDECODE_A": "0b111", "#CSDECODE_B": "0b111"}),
    "e_webopen": (EBR_BASE, {"WEB": None}),
    "e_di1": (EBR_BASE, {p: "1'b1" for p in DI}),
    "e_diopen": (EBR_BASE, {p: None for p in DI}),
    "e_ad1": (EBR_BASE, {p: "1'b1" for p in AD}),
    "e_ad0": (EBR_BASE, {p: "1'b0" for p in AD}),
    "e_adopen": (EBR_BASE, {p: None for p in AD}),
    "e_ad0_1": (EBR_BASE, {p: "1'b1" for p in AD0}),
    "e_ad0_0": (EBR_BASE, {p: "1'b0" for p in AD0}),
    "e_ad0_open": (EBR_BASE, {p: None for p in AD0}),
    # FIFO8KB port -> DP8KC hardware pin: each control tied 1 vs the all-0 base (#204)
    "f_base": (FIFO_BASE, {}),
    **{f"f_{p.lower()}1": (FIFO_BASE, {p: "1'b1"}) for p in
       ("WE", "RE", "ORE", "RST", "RPRST", "FULLI", "EMPTYI", "CSW0", "CSW1", "CSR0", "CSR1", "DI0", "DI9")},
    # CSW0 tied 1 + CSDECODE_W 00 vs CSW0 tied 0 + CSDECODE_W 10/01: same effective decode?
    "f_csw0_dec10": (FIFO_BASE, {"#CSDECODE_W": "0b10"}),
    "f_csw0_dec01": (FIFO_BASE, {"#CSDECODE_W": "0b01"}),
    "f_csr0_dec01": (FIFO_BASE, {"#CSDECODE_R": "0b01"}),
    "f_csr1_dec10": (FIFO_BASE, {"#CSDECODE_R": "0b10"}),
    "c_base": (CCU_BASE, {}),
    "c_c0_1": (CCU_BASE, {"C0": "1'b1"}),
    "c_d0_1": (CCU_BASE, {"D0": "1'b1"}),
    "c_a1_1": (CCU_BASE, {"A1": "1'b1", "B1": "1'b1"}),
    "c_c1d1_1": (CCU_BASE, {"C1": "1'b1", "D1": "1'b1"}),
    "c_c0d0_open": (CCU_BASE, {"C0": None, "D0": None}),
    "c_a1b1_open": (CCU_BASE, {"A1": None, "B1": None}),
    "c_c1d1_open": (CCU_BASE, {"C1": None, "D1": None}),
}
# (a, b, class, claim): a and b differ only in the stated tie/param; --record keeps the row when the
# .bit payloads (after the ASCII header) are byte-identical
PAIRS = [
    ("e_cs1", "e_cs0_dec111", "EBR.CS", "CS tied 1 + CSDECODE 0b000 == CS open (tie 0) + CSDECODE 0b111: the tie is folded into CSDECODE"),
    ("e_ce0", "e_ceopen", "EBR.CE", "CE/OCE tied 0 == CE/OCE open (both CEMUX/OCEMUX INV)"),
    ("e_rst1", "e_base", "EBR.RST", "RST tied 1 differs from RST tied 0 only in RSTMUX INV (expected: NOT identical)"),
    ("e_wea1", "e_wea0", "EBR.WE", "WEA tied 1 differs from WEA tied 0 only in WEAMUX INV (expected: NOT identical)"),
    ("f_csw11", "f_csw0_dec10", "EBR.CS.FIFO8KB", "CS tied 1 + CSDECODE_W 0b00 == CS tied 0 + CSDECODE_W 0b10 (FIFO8KB CSW1)"),
    ("f_csw01", "f_csw0_dec01", "EBR.CS.FIFO8KB", "CS tied 1 + CSDECODE_W 0b00 == CS tied 0 + CSDECODE_W 0b01 (FIFO8KB CSW0, other bit order)"),
    ("f_csr01", "f_csr0_dec01", "EBR.CS.FIFO8KB", "CS tied 1 + CSDECODE_R 0b00 == CS tied 0 + CSDECODE_R 0b01 (FIFO8KB CSR0)"),
    ("f_csr11", "f_csr1_dec10", "EBR.CS.FIFO8KB", "CS tied 1 + CSDECODE_R 0b00 == CS tied 0 + CSDECODE_R 0b10 (FIFO8KB CSR1)"),
    ("e_csopen", "e_base", "EBR.CS", "CS open == CS tied 0"),
    ("e_rstopen", "e_base", "EBR.RST", "RST open == RST tied 0"),
    ("e_webopen", "e_base", "EBR.WE", "WEB open == WEB tied 0"),
    ("e_ad0", "e_adopen", "EBR.AD", "ADA/ADB 5..12 tied 0 == open"),
    ("e_di1", "e_diopen", "EBR.DI", "DI tied 1 (routed from VCC_net) vs open (NOT identical expected)"),
    ("c_c0d0_open", "c_base", "CCU2", "CCU2 C0/D0 open == tied 0"),
    ("c_c1d1_open", "c_base", "CCU2", "CCU2 C1/D1 open == tied 0"),
    ("c_a1b1_open", "c_base", "CCU2", "CCU2 A1/B1 open == tied 0"),
]
BASE_OF = {n: n[0] + "_base" for n in VARIANTS}


def log(msg):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a") as fh:
        fh.write(msg + "\n")
    print(msg, flush=True)


class _L:   # heavy_guard logger shim
    info = staticmethod(lambda fmt, *a: log(fmt % a))


def rewrite(txt, edits):
    for pin, new in edits.items():
        if pin.startswith("#"):        # parameter override
            txt, n = re.subn(r'\.%s\("[^"]*"\)' % pin[1:], '.%s("%s")' % (pin[1:], new), txt)
            if n != 1:
                sys.exit(f"parameter {pin[1:]} not in design")
            continue
        pat = re.compile(r"\s*\.%s\(([^()]*)\)\s*(,?)" % re.escape(pin))
        m = pat.search(txt)
        if not m:
            sys.exit(f"port {pin} not in design")
        if new is None:
            rep = "," if m.group(2) else ""
            if not m.group(2):     # last port: drop the preceding comma instead
                txt = txt[:m.start()].rstrip().rstrip(",") + txt[m.end():]
                continue
            txt = txt[:m.start()] + txt[m.end():].lstrip().join(["", ""]) if False else txt[:m.start()] + " " + txt[m.end():]
            continue
        txt = txt[:m.start()] + f" .{pin}({new})" + m.group(2) + txt[m.end():]
    return txt


def build(name, rebuild):
    src, edits = VARIANTS[name]
    w = TC.twin_dir("tie", name)
    if w.exists() and rebuild:
        shutil.rmtree(w)
    if not w.exists():
        (w / "src").mkdir(parents=True)
        top = src / "src" / "top.v"
        if top.exists():
            files = ("fuzz.ldf", "fuzz.lpf", "fuzz1.sty", "run.tcl")
        else:       # a bare target (fuzz.v + lpf): borrow the constructs project scripts
            top, files = src / "fuzz.v", ()
            for f in ("fuzz1.sty", "run.tcl"):
                shutil.copy(EBR_BASE / f, w / f)
            shutil.copy(src / "fuzz.lpf", w / "fuzz.lpf")
        for f in files:
            if (src / f).exists():
                shutil.copy(src / f, w / f)
        (w / "src" / "top.v").write_text(rewrite(top.read_text(), edits))
        TC.write_design_toml(w, f"tie twin {name}: {src.name} with only port ties/params changed (#219, #232)")
    bit = w / "impl1" / "fuzz_impl1.bit"
    if not bit.exists():
        ok, el, detail = efb_oracle.run_diamond(w, _L)
        log(f"{name}: build ok={ok} {el:.0f}s {detail}")
        if not ok:
            return None
    env_dir, env = DO.diamond_env()
    r = DO.process(name, str(w.parent), str(w.parent), env, os.path.join(env_dir, "ispfpga", "bin", "lin64"), False)
    if r["status"] not in ("ok", "skipped"):
        log(f"{name}: oracle {r}")
        return None
    O = json.loads((w / "oracle.json").read_text())
    text, _pb, _bram = native_config.config_from_file(str(bit), device="LCMXO2-1200", db_root=os.environ["TRELLIS_DBROOT"])
    (w / "decoded.config").write_text(text)
    ties = {}
    for c in O["comps"]:
        cfg = c["config"]
        if c["site"] and c["site"].startswith("EBR"):
            f = P.config_fields(cfg)
            ties["pins:" + c["site"]] = sorted(c["pins"])
            mode = f.get("MODE")
            if mode and mode != "#OFF":
                ties.update({p: v for p, v in XF.segs(f.get(mode, ""))[2].items()})
                ties.update({"routed:" + p: n for p, n in c["pins"].items() if p in
                             CE + CS + RST + DI + AD + AD0 + ["WEB"]})
        elif "CCU2:" in cfg and "CCU2::" in cfg:
            ties.update({c["site"] + ":" + p: v for p, v in XF.segs(P.config_fields(cfg).get("CCU2", ""))[2].items()})
            ties.update({"routed:" + c["site"] + ":" + p: n for p, n in c["pins"].items() if re.match(r"^[ABCD][01]$", p)})
    return {"bit": str(bit.relative_to(REPO)), "path": bit, "ties": ties, "config": text, "bytes": bit.read_bytes()}


def tile_cfg(text):
    """{tile: sorted config lines} (arc/enum/word/etc.), so two decodes are compared exactly."""
    d, cur = {}, None
    for ln in text.splitlines():
        if ln.startswith(".tile "):
            cur = d.setdefault(ln.split()[1], [])
        elif ln.strip() and cur is not None:
            cur.append(ln)
    return {k: sorted(v) for k, v in d.items()}


def compare(base, var):
    a, b = base["bytes"], var["bytes"]
    end = a.find(b"\xbd\xb3")
    nd = [i for i in range(min(len(a), len(b))) if a[i] != b[i] and i > end]
    ta, tb = tile_cfg(base["config"]), tile_cfg(var["config"])
    diff = {}
    for t in sorted(set(ta) | set(tb)):
        if ta.get(t) != tb.get(t):
            sa, sb = set(ta.get(t, [])), set(tb.get(t, []))
            diff[t] = {"base_only": sorted(sa - sb)[:40], "var_only": sorted(sb - sa)[:40]}
    return {"payload_bytes_differ": len(nd), "len_equal": len(a) == len(b), "config_identical": ta == tb,
            "tiles_differ": diff}


def pair_identity(x, y):
    """Byte-identical payload (after the header's 0xBDB3 preamble) and identical decoded config."""
    a, b = x["bytes"], y["bytes"]
    end = a.find(b"\xbd\xb3")
    return {"bits_identical": len(a) == len(b) and a[end:] == b[end:] and end > 0,
            "config_identical": tile_cfg(x["config"]) == tile_cfg(y["config"]), "ident": TC.identity(x["path"], y["path"])}


def record(pairs):
    with TC.engine_conn() as conn:
        for p in pairs:
            ok = p["bits_identical"] and p["config_identical"]
            p["evidence_id"] = TC.record_pair(
                conn, f"{p['a']}|{p['b']}|{p['class']}", f"{PROOFS.relative_to(REPO)}:{p['a']}|{p['b']}|{p['class']}",
                "scripts/machxo2_tie_twins.py", f"twins/tie/{p['a']}", f"twins/tie/{p['b']}", {**p["ident"], "identical": ok},
                {"pair": "tie twin", "class": p["class"], "claim": p["claim"]})
            log(f"evidence {p['evidence_id']}: {p['a']} vs {p['b']} [{p['class']}] identical={ok}")
    rows = [{k: v for k, v in p.items() if k != "ident"} for p in pairs if p["bits_identical"] and p["config_identical"]]
    old = json.loads(PROOFS.read_text())["proofs"] if PROOFS.exists() else []
    keep = [r for r in old if (r["a"], r["b"], r["class"]) not in {(p["a"], p["b"], p["class"]) for p in rows}]
    rows = keep + [{**p, "date": "2026-12-16"} for p in rows]
    PROOFS.parent.mkdir(exist_ok=True)
    PROOFS.write_text(json.dumps({"_doc": "scripts/machxo2_tie_twins.py --record; a row = two Diamond builds, "
                                  "byte-identical .bit payload; read by machxo2_oracle_fields.py (#219)",
                                  "proofs": rows}, indent=1) + "\n")
    log(f"recorded {len(rows)} proof rows -> {PROOFS}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--rebuild", action="store_true")
    ap.add_argument("--pairs", action="store_true", help="only the variants named in PAIRS (the proof pairs)")
    ap.add_argument("--record", action="store_true")
    a = ap.parse_args()
    names = a.only or sorted({v for x, y, _c, _d in PAIRS for v in (x, y)}) if a.pairs else a.only or list(VARIANTS)
    need = sorted(set(names) | {BASE_OF[n] for n in names})
    B = {n: build(n, a.rebuild) for n in need}
    out = {}
    for n in names:
        if B[n] is None or B[BASE_OF[n]] is None:
            out[n] = None
            log(f"{n}: BUILD FAILED")
            continue
        r = {"ties": B[n]["ties"]}
        if n != BASE_OF[n]:
            r.update(compare(B[BASE_OF[n]], B[n]))
        out[n] = r
        log(f"{n}: {json.dumps(r)[:3000]}")
    pairs = []
    for x, y, cls, claim in PAIRS:
        if a.only and not (x in names or y in names):
            continue
        if x in B and y in B and B[x] and B[y]:
            pairs.append({"a": x, "b": y, "class": cls, "claim": claim, **pair_identity(B[x], B[y])})
            log(f"pair {x} vs {y} [{cls}]: bits_identical={pairs[-1]['bits_identical']} config_identical={pairs[-1]['config_identical']}")
    (REPO / "tmp" / "ties").mkdir(parents=True, exist_ok=True)
    (REPO / "tmp" / "ties" / "result.json").write_text(json.dumps({"variants": out, "pairs": pairs}, indent=1))
    if a.record:
        record(pairs)


if __name__ == "__main__":
    main()
