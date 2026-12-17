#!/usr/bin/env python3.15t
"""MachXO2 simplification pass (#245 track 2, plan step B.3): structural lift -> readable RTL, proven equal.

    python3.15t scripts/machxo2_simplify.py --board boards/aw2-2d82auto --label V07 [--raw path/to/V07.v]
        [--no-formal] [--survey path/to/gates.v] [--control]

  in   tmp/board_loop/<label>/<label>.v   (raw named lift, scalar regs; main checkout is searched if absent here)
  out  tmp/stage/<label>/<label>_rtl.v  (regenerable) + <label>_rtl_report.json
  engine lifters/machxo2_rtl.py  (LUT4 -> minimised expressions, alias collapse, CCU2 -> add/sub/compare/counter,
         FF groups, shift registers; EBR/EFB/PLL/IO/DPRAM/ODDR stay instantiated)
  proof  both netlists go through v07_equiv.cut (hard IP cut to ports, CCU2D/DPR/ODDR modelled), then a yosys
         name-matched equivalence (equiv_make + equiv_simple + equiv_induct).  Registers keep their names, so each
         register D-cone, output pad and hard-IP input pin is one $equiv cell: proven / undecided.
         Output is emitted only if every cell is proven; else transforms are disabled one class at a time and
         the failing cell names are reported.
  names  applied once by verilog.py from the DB (naming.py); the report key `naming` holds the FF metric of the emitted
         simplified RTL (scripts/rtl_names.py): meaning-bearing / structure / llm (comment only) / positional.
  --control  mutates one LUT INIT in the simplified netlist; the checker must flag it.
  --survey   stock yosys passes (extract_fa, alumacc, extract_counter, fsm_detect, abc, ...) on raw vs simplified
         cut netlists; what each pass recognises goes to the report.
Log tmp/logs/machxo2_simplify.log.  Work dir tmp/machxo2_simplify/<label>.
"""
import argparse
import json
import logging
import os
import re
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))
import ff_names  # noqa: E402
from lifters import machxo2_rtl as rtl  # noqa: E402

LOG = REPO / "tmp" / "logs" / "machxo2_simplify.log"
log = logging.getLogger("machxo2_simplify")
YOSYS_STALL_S = 60          # no output for 60 s = hung (shared-box rule)
YOSYS_OVERALL_S = 900       # backstop, ~3x measured cold run


def spi_lanes(label, regs, idents=None):
    """[(vector name, [reg LSB first])] for every complete 8-bit byte lane of spi_registers.bit_fields ff_level evidence.

    Bit order = the register bit number from the table; lanes sharing the same FFs (REG 0x00/0x01 staging) collapse."""
    import db
    from sqlalchemy import text
    with db.engine().connect() as c:
        rows = c.execute(text("SELECT r.name, r.bit_fields FROM spi_registers r JOIN bitstreams b ON b.id=r.bitstream "
                              "WHERE b.label=:l ORDER BY r.address"), dict(l=label)).fetchall()
    lanes, seen = [], set()
    for name, bf in rows:
        bf = json.loads(bf) if isinstance(bf, str) else bf
        by_byte = {}
        for fld in bf or []:
            for ex in fld.get("expect", []):
                if ex.get("kind") == "ff_level":
                    for bit, ff in ex["ffs"].items():
                        by_byte.setdefault(fld.get("byte", 0), {})[int(bit)] = ff
        for byte, m in sorted(by_byte.items()):
            qs = [ff_ident(m[b], regs, idents) for b in range(8) if b in m]
            if len(qs) != 8 or any(q not in regs for q in qs) or tuple(qs) in seen:
                continue
            seen.add(tuple(qs))
            fld = next((f["name"] for f in bf if f.get("byte", 0) == byte and "name" in f), "") if len(by_byte) > 1 else ""
            lanes.append(("spi_" + re.sub(r"\W+", "_", f"{name}_{fld}".strip("_")).lower(), qs))
    return lanes


def spi_evidence(label, lanes, regs, idents=None):
    """Keep only spi lanes whose every bit k has a spi_reg_check ff_level PASS at host bit index k on the same FF.

    -> (kept lanes, demoted [dict(name, missing bits)], report path or None).  Report: tmp/spi_reg_check/<label>/report.json
    (this checkout, else the main checkout).  No report -> every lane is demoted."""
    path = next((c for b in (REPO, *[p for p in REPO.parents if (p / "schema.py").exists()])
                 if (c := b / "tmp" / "spi_reg_check" / label / "report.json").exists()), None)
    if path is None:
        return [], [dict(name=n, missing="no spi_reg_check report") for n, _ in lanes], None
    res = json.loads(path.read_text())["results"]
    passed = set()
    for r in res:
        m = re.match(r"(\S+) follows bit", r.get("detail", ""))
        if r.get("kind") == "ff_level" and r.get("status") == "PASS" and m and isinstance(r.get("bit"), int):
            passed.add((ff_ident(m.group(1), regs, idents), r["bit"]))
    kept, dem = [], []
    for n, qs in lanes:
        miss = [k for k, q in enumerate(qs) if (q, k) not in passed]
        (dem if miss else kept).append(dict(name=n, missing=miss) if miss else (n, qs))
    return kept, dem, str(path)


def ff_ident(name, regs, idents=None):
    """Raw register identifier of a positional FF name (evidence `reg_r5c5_7`, DANA `spec_reg_r5c5_7_reg`); else the name."""
    k = ff_names.key_of(name)
    for c in ((idents or {}).get(k), "spec_" + k, k):
        if c in regs:
            return c
    return name


def find_raw(label, raw):
    if raw:
        return Path(raw)
    for base in (REPO, *[p for p in REPO.parents if (p / "schema.py").exists()]):
        c = base / "tmp" / "board_loop" / label / f"{label}.v"
        if c.exists():
            return c
    sys.exit(f"raw lift tmp/board_loop/{label}/{label}.v not found; pass --raw")


def run_yosys(script, what, work, stall_s=YOSYS_STALL_S, overall_s=YOSYS_OVERALL_S):
    ys = work / f"{what}.ys"
    ys.write_text(script)
    out = work / f"{what}.out"
    t0 = time.monotonic()
    with open(out, "wb") as fh:
        p = subprocess.Popen(["yosys", "-l", str(work / f"{what}.log"), str(ys)], stdout=fh, stderr=subprocess.STDOUT)
        last, last_t = -1, t0
        while p.poll() is None:
            time.sleep(1)
            sz = out.stat().st_size
            now = time.monotonic()
            if sz != last:
                last, last_t = sz, now
            elif now - last_t > stall_s or now - t0 > overall_s:
                p.kill()
                log.error("%s: killed (silence %.0f s, elapsed %.0f s); last line: %s", what, now - last_t, now - t0,
                          out.read_text(errors="replace").strip().splitlines()[-1:])
                return 124, out.read_text(errors="replace")
    log.info("%s: rc=%d in %.1f s", what, p.returncode, time.monotonic() - t0)
    return p.returncode, out.read_text(errors="replace")


EQUIV_YS = """
read_verilog -sv {gold}
hierarchy -top aw2
proc; flatten; opt_clean; memory_map; dffunmap; async2sync; opt_clean
rename aw2 gold
design -stash gold_d
read_verilog -sv {gate}
hierarchy -top aw2
proc; flatten; opt_clean; memory_map; dffunmap; async2sync; opt_clean
rename aw2 gate
design -stash gate_d
design -reset
design -copy-from gold_d -as gold gold
design -copy-from gate_d -as gate gate
equiv_make gold gate eq
hierarchy -top eq
equiv_simple
equiv_induct
equiv_status
"""


def vec_list(st):
    """Word vectors + FSM state vectors of an emit() stats dict, for the gold-side name wrappers."""
    return list(st["vectors"]) + [dict(name=f["name"], bits=f["bits"]) for f in st["fsms"]]


def gold_vectors(a, vecs):
    """Gold-side read-only wrappers `wire [n:0] v = {bits}` so each vector of the output is name-matched against the
    scalar registers it was built from (the output file itself is proven as written)."""
    if not vecs:
        return a
    i = a.index("endmodule", a.index("module aw2"))
    w = "".join(f"  wire [{len(v['bits']) - 1}:0] {v['name']} = {{{', '.join(reversed(v['bits']))}}};\n" for v in vecs)
    return a[:i] + w + a[i:]


def cut_pair(raw_text, simp_text, work, vecs=None):
    import v07_equiv as ve
    a, _ = ve.cut(raw_text, "raw")
    b, _ = ve.cut(simp_text, "simplified")
    a, b = (t.replace("module aw2 (\n,\n", "module aw2 (\n", 1) for t in (a, b))   # design without hard IP
    a = gold_vectors(a, vecs)
    (work / "raw_cut.v").write_text(a)
    (work / "simp_cut.v").write_text(b)
    return work / "raw_cut.v", work / "simp_cut.v"


def check_equiv(raw_text, simp_text, work, tag="equiv", vecs=None):
    """-> dict(total, proven, unproven[list of names]) from yosys equiv_status."""
    ga, gb = cut_pair(raw_text, simp_text, work, vecs)
    rc, out = run_yosys(EQUIV_YS.format(gold=ga, gate=gb, work=work), tag, work)
    m = re.search(r"Found (\d+) \$equiv cells in eq:\s*\n\s*Of those cells (\d+) are proven and (\d+) are unproven", out) \
        or re.search(r"Found (\d+) \$equiv cells.*?(\d+) are proven.*?(\d+) are unproven", out, re.S)
    ok_all = "Equivalence successfully proven" in out
    unproven = re.findall(r"Unproven \$equiv \S+: (\S+) (\S+)", out)
    res = dict(rc=rc, all_proven=ok_all, unproven=[re.sub(r"_gold$", "", u[0].lstrip("\\")) for u in unproven])
    if m:
        res.update(total=int(m.group(1)), proven=int(m.group(2)), n_unproven=int(m.group(3)))
    elif ok_all:
        mt = re.search(r"Found (\d+) \$equiv cells", out)
        res.update(total=int(mt.group(1)) if mt else None, proven=int(mt.group(1)) if mt else None, n_unproven=0)
    else:
        res.update(total=None, proven=None, n_unproven=None)
    return res


def is_arith(body, name):
    """True when some `name <= expr` of the whole vector has a top-level + or - in expr (reset/load branches excluded by `any`)."""
    for m in re.finditer(r"\b" + re.escape(name) + r"\s*<=\s*([^;]*);", body):
        rhs, depth, top = m.group(1), 0, []
        for ch in rhs:
            depth += ch in "([{"
            depth -= ch in ")]}"
            top.append(ch if depth == 0 else " ")
        if re.search(r"\s[+-]\s", "".join(top)):
            return True
    return False


def order_checks(raw, body, work, st):
    """Order evidence for the emitted vectors.  -> (demote set, controls {name: dict}).

    cnt/sum: the output must assign the whole vector through + / - (`v <= v + 1`, `v <= a + b`: the equiv proves the
    property on the vector as declared); negative control = same output against a gold wrapper with that vector
    bit-reversed, which must FAIL.  A `sum` whose statement has no arithmetic is a plain copy = order-blind -> demoted.
    copy: reversed gold wrapper against the unchanged output must FAIL (dst[i] <= src[i+off] is order-bound); the source
    vector must itself survive.  spi lanes are filtered beforehand (spi_evidence); shift is `stage`, no numeric claim."""
    from concurrent.futures import ThreadPoolExecutor
    vecs = st["vectors"]
    fs = [dict(name=f["name"], bits=f["bits"]) for f in st["fsms"]]

    def one(v):
        if v["kind"] not in ("cnt", "sum", "copy"):
            return v["name"], None
        r = dict(kind=v["kind"], arith=is_arith(body, v["name"]))
        if v["kind"] != "copy" and not r["arith"]:
            r["reversed_fails"] = None
            return v["name"], r
        w = work / f"ctl_{v['name']}"
        w.mkdir(exist_ok=True)
        rv = [dict(name=u["name"], bits=(u["bits"][::-1] if u["name"] == v["name"] else u["bits"])) for u in vecs] + fs
        eq = check_equiv(raw, body, w, "rev", vecs=rv)
        r.update(reversed_fails=not eq["all_proven"], unproven=len(eq["unproven"]))
        return v["name"], r
    ctl, demote = {}, set()
    with ThreadPoolExecutor(max_workers=4) as ex:
        for name, r in ex.map(one, vecs):
            if r is None:
                continue
            ctl[name] = r
            if not r["reversed_fails"]:
                demote.add(name)
    changed = True
    while changed:
        changed = False
        for v in vecs:
            if v["kind"] == "copy" and v["name"] not in demote and v.get("src") in demote:
                demote.add(v["name"])
                ctl[v["name"]]["source_demoted"] = v["src"]
                changed = True
    return demote, ctl


def categorize(names, ports):
    cats = {"output_pad": 0, "hard_ip_input": 0, "register": 0, "other": 0}
    for n in names:
        n = n.lstrip("\\")
        if n.startswith("bb_") or n.startswith("oe_"):
            cats["hard_ip_input"] += 1
        elif n in ports:
            cats["output_pad"] += 1
        elif n.startswith(("spec_reg", "reg_")) or "$" not in n:
            cats["register"] += 1
        else:
            cats["other"] += 1
    return cats


def metrics(text):
    body = text.split("\n")
    in_mod = False
    a = inst = alw = 0
    for l in body:
        if l.startswith("module aw2"):
            in_mod = True
        if l.startswith("endmodule"):
            in_mod = False
        if not in_mod:
            continue
        if re.match(r"\s+assign ", l):
            a += 1
        elif re.match(r"\s+(CCU2D|DPR16X4C|DP8KC|PDPW8KC|EHXPLLJ|EFB|ODDRXE|BB)\b", l):
            inst += 1
        if re.match(r"\s+always\b", l):
            alw += 1
    code = [l for l in body if l.strip() and not l.strip().startswith("//")]
    n = text.count("\n") + 1
    regs = [(m.group(1), m.group(2)) for m in re.finditer(r"^\s+reg (\[(\d+):0\] )?\w+", text, re.M)]
    vec_regs = [int(w) + 1 for _, w in regs if w]
    return dict(lines=n, code_lines=len(code), assigns=a, primitive_instances=inst, always_blocks=alw,
                localparam_luts=sum(1 for l in body if "localparam [15:0]" in l),
                scalar_regs=len(regs) - len(vec_regs), vector_regs=len(vec_regs), vector_reg_bits=sum(vec_regs),
                case_blocks=sum(1 for l in body if re.match(r"\s+case \(", l)))


SURVEY = [
    # (name, pre-pass script after read/proc/flatten, what to look at)
    ("word-level baseline", "opt_clean"),
    ("opt -full", "opt -full"),
    ("opt_dff", "opt_dff"),
    ("wreduce", "wreduce"),
    ("opt_share", "opt_share"),
    ("share", "share"),
    ("peepopt", "peepopt"),
    ("alumacc", "alumacc"),
    ("alumacc+extract_counter", "alumacc; opt_clean; extract_counter -maxwidth 64"),
    ("fsm_detect+fsm_extract", "fsm_detect; fsm_extract"),
    ("memory_collect", "memory_collect"),
    ("techmap+extract_fa", "techmap; opt -fast; extract_fa -fa"),
    ("techmap+extract_reduce", "techmap; opt -fast; extract_reduce"),
    ("muxcover", "techmap; opt -fast; muxcover -mux4"),
    ("pmuxtree", "pmuxtree"),
    ("techmap+abc -g AND,OR,XOR,MUX", "techmap; opt -fast; abc -g AND,OR,XOR,MUX; opt_clean"),
]


def _stat(p):
    """{cell type: count} from a yosys `stat` file (rows after the 'N cells' line)."""
    out, on = {}, False
    if not p.exists():
        return out
    for l in p.read_text().splitlines():
        if re.match(r"\s+\d+ cells\s*$", l):
            on = True
            continue
        m = re.match(r"\s+(\d+)\s+(\S+)\s*$", l)
        if on and m:
            out[m.group(2)] = out.get(m.group(2), 0) + int(m.group(1))
        elif on and not l.strip():
            on = False
    return out


KEY = ("$fa", "$alu", "$macc", "$add", "$sub", "$lt", "$le", "$gt", "$ge", "$eq", "$ne", "$mux", "$pmux",
       "$fsm", "$reduce_and", "$reduce_or", "$reduce_xor", "$_MUX_", "$_MUX4_", "$_AND_", "$_OR_", "$_XOR_",
       "$_NOT_", "$_DFF_P_", "$_DFFE_PP_", "$dff", "$memrd", "$mem_v2")


def survey(netlists, work):
    """Stock yosys passes on {tag: verilog (hard IP cut, models in-line)}.  Returns {tag: {pass: {key cells}}}."""
    res = {}
    for tag, v in netlists.items():
        res[tag] = {}
        for name, cmd in SURVEY:
            slug = re.sub(r"\W+", "_", f"{tag}_{name}")
            script = (f"read_verilog -sv {v}\nhierarchy -top aw2\nproc; flatten; opt_clean; memory_map\n{cmd}\n"
                      f"tee -o {work}/{slug}.stat stat\n")
            rc, out = run_yosys(script, slug, work)
            st = _stat(work / f"{slug}.stat")
            res[tag][name] = dict(rc=rc, total=sum(st.values()), **{k: st[k] for k in KEY if st.get(k)})
            log.info("survey %-8s %-32s rc=%d total=%d %s", tag, name, rc, sum(st.values()),
                     {k: st[k] for k in KEY if st.get(k)})
    return res


def mutate(text):
    """Flip one INIT bit of the first localparam LUT (negative control)."""
    m = re.search(r"(localparam \[15:0\] _\w+ = 16'b)([01]{16})", text)
    if not m:
        m2 = re.search(r"(assign (\w+) = )(\w+) & (\w+);", text)
        return text.replace(m2.group(0), f"assign {m2.group(2)} = {m2.group(3)} | {m2.group(4)};", 1)
    bits = list(m.group(2))
    bits[5] = "1" if bits[5] == "0" else "0"
    return text[:m.start(2)] + "".join(bits) + text[m.end(2):]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--board", help="board dir (informational; the raw lift is board-independent)")
    ap.add_argument("--label", required=True)
    ap.add_argument("--raw", help="raw structural Verilog (default tmp/board_loop/<label>/<label>.v)")
    ap.add_argument("--no-formal", action="store_true")
    ap.add_argument("--control", action="store_true", help="also prove a mutated copy is rejected")
    ap.add_argument("--survey", action="store_true", help="stock-yosys pass survey on raw and simplified (cut) netlists")
    ap.add_argument("--no-lanes", action="store_true", help="skip spi_registers bit-order lanes (no DB)")
    ap.add_argument("--no-inline", action="store_true")
    ap.add_argument("--words", help="json list of FF word groups (HAL DANA, names with a _reg suffix); "
                    "default databases/machxo2/board_<label>.dana_groups.json when present (FSM extraction needs it)")
    ap.add_argument("--no-words", action="store_true")
    a = ap.parse_args()
    if not a.no_lanes:
        import dbtools
        dbtools.use_board_db(a.label)
    work = REPO / "tmp" / "machxo2_simplify" / a.label
    work.mkdir(parents=True, exist_ok=True)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                        handlers=[logging.StreamHandler(), logging.FileHandler(LOG)])
    raw_path = find_raw(a.label, a.raw)
    raw = raw_path.read_text()
    rep = dict(label=a.label, raw=str(raw_path), raw_metrics=metrics(raw))
    rep["duplicate_ffs"] = rtl.duplicate_ffs(raw)     # report only; the RTL keeps every FF (#256)
    for g in rep["duplicate_ffs"]:
        log.info("duplicate FFs (same D/clk/CE/reset/init %s): %s", g["d"], ", ".join(g["ffs"]))
    log.info("duplicate FF groups %d (%d FFs redundant)", len(rep["duplicate_ffs"]), sum(len(g["ffs"]) - 1 for g in rep["duplicate_ffs"]))
    if not a.words and not a.no_words:
        import dbtools
        w = dbtools.board_words(a.label)
        a.words = w if os.path.exists(w) else None
        if not a.words:
            log.warning("no DANA words file %s (run scripts/board_regen.py dana stage); FSM extraction needs it", w)
    words = None
    regs = set(re.findall(r"^    reg (\w+)", raw, re.M))
    regs0, idents = regs, ff_names.raw_idents(raw_path)
    if a.words:
        wl = json.loads(Path(a.words).read_text())
        words = {}
        for i, g in enumerate(g for g in wl if len(g) >= 2):
            for n in g:
                words[ff_ident(n, regs0, idents)] = (i, len(g))
        rep["word_groups"] = len(set(v[0] for v in words.values()))
        rep["word_feedback_candidates"] = [dict(word=w, bits=b, self_feeding_bits=h) for w, b, h in rtl.word_feedback(raw, words)]
        log.info("word groups %d; self-feeding (state/counter/shift candidates) %d", rep["word_groups"], len(rep["word_feedback_candidates"]))
    lanes = [] if a.no_lanes else spi_lanes(a.label, regs, idents)
    lanes, spi_dem, spi_rep = spi_evidence(a.label, lanes, regs, idents)
    rep["spi_lanes"] = [dict(name=n, bits=q) for n, q in lanes]
    rep["spi_lanes_demoted"] = dict(reason="no ff_level PASS at host bit index k for every bit k", report=spi_rep, lanes=spi_dem)
    log.info("spi lanes %d", len(lanes))
    # try progressively fewer transforms until the proof is complete
    ladder = [dict(), dict(vectors=False), dict(vectors=False, do_inline=False), dict(do_inline=False, do_ccu=False), dict(do_inline=False, do_ccu=False, do_alias=False)]
    if a.no_inline:
        ladder = ladder[1:]
    chosen = None
    controls, order_demoted = {}, {}
    for opts in ladder:
        t0 = time.monotonic()
        body, st, chains = rtl.emit(raw, words=words, lanes=lanes, **opts)
        log.info("emit %s: %d lines in %.1f s; %s", opts or "all transforms", st["out_lines"], time.monotonic() - t0, st)
        if a.no_formal:
            chosen = (opts, body, st, chains, None)
            break
        eq = check_equiv(raw, body, work, vecs=vec_list(st))
        log.info("equiv %s: %s", opts or "all", {k: v for k, v in eq.items() if k != "unproven"})
        if eq["all_proven"] and opts.get("vectors", True):
            demoted_all = {}
            for it in range(4):       # demotion can rename/merge later vectors; iterate to a fixed point
                demote, ctl = order_checks(raw, body, work, st)
                demoted_all.update({n: ctl[n] for n in demote})
                controls.update(ctl)
                if not demote:
                    break
                opts = dict(opts, demote=set(opts.get("demote", ())) | demote)
                body, st, chains = rtl.emit(raw, words=words, lanes=lanes, **opts)
                eq = check_equiv(raw, body, work, "equiv", vecs=vec_list(st))
                log.info("order demotion %d: %s -> equiv %s", it, sorted(demote), eq["all_proven"])
                if not eq["all_proven"]:
                    break
            controls = {k: v for k, v in controls.items() if k in {u["name"] for u in st["vectors"]} or k in demoted_all}
            order_demoted.update(demoted_all)
        if eq["all_proven"]:
            chosen = (opts, body, st, chains, eq)
            break
        rep.setdefault("rejected", []).append(dict(opts=opts, equiv=eq))
        (work / f"rejected_{len(rep['rejected'])}.v").write_text(body)
    if chosen is None:
        rep["verdict"] = "no variant proven; nothing emitted"
        (work / "report.json").write_text(json.dumps(rep, indent=1))
        log.error(rep["verdict"])
        return 1
    opts, body, st, chains, eq = chosen
    outd = REPO / "tmp" / "stage" / a.label
    outd.mkdir(parents=True, exist_ok=True)
    outp = outd / f"{a.label}_rtl.v"
    import rtl_names
    from lifters import machxo2_inst_names
    body, inst_names = machxo2_inst_names.rename_instances(body)   # after the equivalence proof; names only
    rep["instance_names"] = inst_names
    naming = dict(before=rtl_names.classify(raw), after=rtl_names.classify(body))
    log.info("%s", rtl_names.summary(naming["after"]))
    print(rtl_names.summary(naming["after"]))
    outp.write_text(body)
    if naming:
        rep["naming"] = naming
    rep.update(transforms=opts or "all", emit_stats=st, out_metrics=metrics(body), equiv=eq,
               chains=[dict(kind=c.kind, bits=c.width, wire=c.wire, sums=[b["s"] for b in c.bits]) for c in chains])
    rep["word_vectors"] = dict(vectors=len(st["vectors"]), bits=st["vector_bits"],
                               by_kind={k: sum(1 for v in st["vectors"] if v["kind"] == k)
                                        for k in sorted({v["kind"] for v in st["vectors"]})})
    rep["fsms"] = st["fsms"]
    ev = {}
    for v in st["vectors"]:
        cls = v["order"].split(":")[0].split("(")[0] if v["kind"] != "copy" else "copy"
        e = ev.setdefault(cls, dict(vectors=0, bits=0))
        e["vectors"] += 1
        e["bits"] += len(v["bits"])
    rep["order_evidence"] = dict(
        classes=ev, vectors=[dict(name=v["name"], kind=v["kind"], bits=len(v["bits"]), order=v["order"]) for v in st["vectors"]],
        negative_controls=controls,
        demoted_to_scalar=[dict(name=n, reason=(f"copy source {c['source_demoted']} demoted" if "source_demoted" in c
                                       else "no arithmetic on the whole vector (order-blind copy)" if c.get("reversed_fails") is None
                                       else "reversed wrapper still equivalent"), kind=c["kind"]) for n, c in order_demoted.items()],
        spi_lanes_demoted=spi_dem)
    log.info("order evidence: %s; demoted %s", ev, sorted(order_demoted))
    if eq:
        rep["per_output"] = {"proven": eq["proven"], "undecided": eq["n_unproven"], "diverges": 0,
                             "total": eq["total"]}
    if a.control and not a.no_formal:
        bad = mutate(body)
        ctl = check_equiv(raw, bad, work, "control", vecs=vec_list(st))
        rep["negative_control"] = dict(detected=not ctl["all_proven"], unproven=ctl["unproven"][:5])
        log.info("negative control detected: %s", rep["negative_control"])
    if a.survey:
        rep["yosys_survey"] = survey({"raw": work / "raw_cut.v", "simplified": work / "simp_cut.v"}, work)
    (outd / f"{a.label}_rtl_report.json").write_text(json.dumps(rep, indent=1, default=str))
    log.info("wrote %s", outp)
    log.info("metrics raw %s -> simplified %s", rep["raw_metrics"], rep["out_metrics"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
