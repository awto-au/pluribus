#!/usr/bin/env python3.15t
"""M9K control inputs other than write enable (output clear, read enable, address stall, clock enable) vs Quartus post-fit ground truth (#198).

  python3.15t scripts/cycloneiv_clean_m9k_ctl_check.py [--names a,b | --match '*'] [--dump]     log tmp/logs/cycloneiv_clean_m9k_ctl_check.log
Per design, every `cycloneiv_ram_block` of postfit.vo (M9K location).  Categories (matched / missing / extra / wrong):
  <ctl>_cur   what the CURRENT decoder (emit.py / m9k_tdp.py) emits or implies for the pin, class = routed | inv | gnd | vcc  (see CUR_* below)
  <ctl>_rule  the rule read off the gxhb_m9k{clr,re,st,ce} specimens (RULE_* below, raw bit -> class)
  <ctl>_line  routed pins: routing.rcf M4K_LEFT_CONTROL_INPUT / BLK_CLK_BUF index vs the decoded line
ctl = clr (clr0 / clr1), re (portare / portbre), st (portaaddrstall / portbaddrstall), ce (ena0..ena3).
ROM blocks are not scored (counted under scope rom_skipped).  Scoring: equal class = matched; GT routed / inv with decoded const = missing;
GT const with decoded routed / inv = extra; any other pair = wrong.  Decoder gaps are results, not fixed here.
"""
import argparse
import collections
import fnmatch
import json
import logging
import os
import re
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.join(REPO, "scripts"))
log = logging.getLogger("cycloneiv_clean_m9k_ctl_check")
LOG = os.path.join(REPO, "tmp", "logs", "cycloneiv_clean_m9k_ctl_check.log")
OUT = os.path.join(REPO, "tmp", "cycloneiv_clean")
CONST = ("gnd", "vcc")
PINS = {"clr": ("clr0", "clr1"), "re": ("portare", "portbre"), "st": ("portaaddrstall", "portbaddrstall"), "ce": ("ena0", "ena1", "ena2", "ena3")}
RCF_PINS = {"CLR0": "clr0", "CLR1": "clr1", "PORTARE": "portare", "PORTBRE": "portbre", "PORTAADDRSTALL": "portaaddrstall",
            "PORTBADDRSTALL": "portbaddrstall", "ENA0": "ena0", "ENA1": "ena1", "ENA2": "ena2", "ENA3": "ena3"}


def counts():
    return {"matched": 0, "missing": 0, "extra": 0, "wrong": 0}


def classify_gt(expr):
    """postfit.vo port expression -> routed | inv | gnd | vcc."""
    e = expr.strip()
    if e in CONST:
        return e
    return "inv" if e.startswith(("!", "~")) else "routed"


def verdict(gt, dec):
    if gt == dec:
        return "matched"
    if dec is None or (gt not in CONST and dec in CONST):
        return "missing"
    if gt in CONST and dec not in CONST:
        return "extra"
    return "wrong"


def parse_vo(text):
    """[{xy, name, mode, ports {pin: expr}, params {name: value}}] for every M9K ram block.  Port lines may carry a trailing `),` or `));`."""
    out = []
    for m in re.finditer(r"// Location: M9K_X(\d+)_Y(\d+)_N0\ncycloneiv_ram_block (\S+?) ?\((.*?)\);\n", text, re.S):
        ports = {}
        for pm in re.finditer(r"^\s*\.(\w+)\((.*)\),?\s*$", m[4], re.M):
            ports[pm[1]] = pm[2].strip()
        params = {pm[1]: pm[2] for pm in re.finditer(r"defparam %s ?\.(\w+) = \"?([^\";]*)\"?;" % re.escape(m[3]), text)}
        out.append(dict(xy=(int(m[1]), int(m[2])), name=m[3], mode=params.get("operation_mode"), ports=ports, params=params))
    return out


def parse_rcf(text):
    """{(x, y, pin): {'ctl': M4K_LEFT_CONTROL_INPUT index | None, 'li': LOCAL_INTERCONNECT index of the route | None, 'blk': BLK_CLK_BUF index | None}}
    for the CLR / ENA / PORT?RE / PORT?ADDRSTALL pins of routing.rcf (address stall has no control-input element: li only).
    `label = ..., LOCAL_INTERCONNECT:..` lines also carry the LI index."""
    out = {}
    for blk in text.split("signal_name = ")[1:]:
        li, ctl, bk, xy = None, None, None, None
        for ln in blk.split("\n"):
            if "branch_point" not in ln:
                m = re.search(r"LOCAL_INTERCONNECT:X(\d+)Y(\d+)S\d+I(\d+)", ln)
                if m:
                    li, xy = int(m[3]), (int(m[1]), int(m[2]))
            m = re.match(r"\s*M4K_LEFT_CONTROL_INPUT:X(\d+)Y(\d+)S\d+I(\d+)", ln)
            if m:
                ctl, xy = int(m[3]), (int(m[1]), int(m[2]))
            m = re.match(r"\s*BLK_CLK_BUF:X(\d+)Y(\d+)S\d+I(\d+)", ln)
            if m:
                bk, xy = int(m[3]), (int(m[1]), int(m[2]))
            m = re.match(r"\s*dest = \( [^,]*, (\w+) \)", ln)
            if m and m[1] in RCF_PINS and xy:
                out[(xy[0], xy[1], RCF_PINS[m[1]])] = dict(ctl=ctl, li=None if bk is not None else li, blk=bk)
            if re.match(r"\s*dest = ", ln) or "branch_point" in ln:
                ctl, bk, xy = None, None, None
    return out


# ---- rule: read off the gxhb_m9k{clr,re,st,ce} specimens (docs/altera/cycloneIV/cycloneiv-clean-hardblocks.md) -------------------------
def fast_mux_maps(cx):
    """{(group, gi): {code: mux input}} for the 8-bit *_FAST_MUX groups from the asmdb map (input < 12 = PIA gi, 12..17 = block clock line, 18 = none)."""
    from lifters.cycloneiv_clean import ddb, m9kctl
    sys.path.insert(0, ddb.SCRIPTS)
    import cycloneiv_clean_dirt as D
    walk = cx.m9kctl.walk
    gt = D.enum_tables()["arch_group_type"]
    out = {}
    for g in walk.groups():
        nm = gt.get(g["type"])
        if g["btype"] == m9kctl.MEAB and nm in ("RAM_CLEAR_FAST_MUX", "RAM_RE_FAST_MUX", "RAM_WE_FAST_MUX"):
            m = walk.mux(g["paths"][0][0])
            out[(nm, g["gi"])] = {int(c): n for n, c in enumerate(walk.mux(m["map"])["bits"]) if int(c) != 0xFFFFFFFE}
    return out


def stall_calcs(cx):
    """{'A': ffctl.Calc, 'B': ffctl.Calc} of RAM_MS_ADDRESS_STALL_INPUT / _B (not built by m9kctl.M9kCtl)."""
    from lifters.cycloneiv_clean import ddb, ffctl, m9kctl, plane as P
    from lifters.cycloneiv_clean import fields as F
    sys.path.insert(0, ddb.SCRIPTS)
    import cycloneiv_clean_dirt as D
    walk = cx.m9kctl.walk
    gt = D.enum_tables()["arch_group_type"]
    bs, tab = F.bases(walk, m9kctl.MEAB), P.load_tables()
    out = {}
    for g in walk.groups():
        nm = gt.get(g["type"])
        if g["btype"] == m9kctl.MEAB and nm in ("RAM_MS_ADDRESS_STALL_INPUT", "RAM_MS_ADDRESS_STALL_INPUT_B"):
            out["B" if nm.endswith("_B") else "A"] = ffctl.Calc(walk, g, bs, tab)
    return out


def code_of(row):
    return int(sum(int(b) << j for j, b in enumerate(row)))


def source(maps, mk, i, grp, gi):
    """('pia', gi, selection) | ('blk', j, None) | ('none', None, None) | ('unknown', code, None) for one *_FAST_MUX group of instance i."""
    code = code_of(mk["ctl"][(grp, gi)][i])
    inp = maps[(grp, gi)].get(code)
    if inp is None:
        return ("unknown", code, None)
    if inp < 12:
        sel = int(mk["pia_all"][i, inp])
        return ("pia", inp, sel) if sel >= 0 else ("none", None, None)
    return ("blk", inp - 12, None) if inp < 18 else ("none", None, None)


def routed_class(src, inv):
    return ("inv" if inv else "routed") if src[0] in ("pia", "blk") else None


def rule_clr(maps, mk, i, k):
    ctl = mk["ctl"]
    src = source(maps, mk, i, "RAM_CLEAR_FAST_MUX", k)
    inv = bool(ctl[("RAM_CLEAR_INVERT", k)][i, 0])
    used = set()
    if ctl[("RAM_USE_CLR_DATA_OUT", -1)][i, 0]:
        used.add(int(ctl[("RAM_SELECT_CLR_DATA_OUT", -1)][i, 0]))
    if ctl[("RAM_USE_CLR_DATA_OUT_B", -1)][i, 0]:
        used.add(int(ctl[("RAM_SELECT_CLR_DATA_OUT_B", -1)][i, 0]))
    if ctl[("RAM_USE_CLR_READ_ADDRESS_B", -1)][i, 0]:
        used.add(int(ctl[("RAM_SELECT_CLR_READ_ADDRESS_B", -1)][i, 0]))
    return (routed_class(src, inv) or ("vcc" if k in used else "gnd")), src


def rule_re(maps, mk, i, k):
    src = source(maps, mk, i, "RAM_RE_FAST_MUX", k)
    inv = bool(mk["ctl"][("RAM_READ_ENABLE_INVERT", k)][i, 0])
    return (routed_class(src, inv) or ("gnd" if inv else "vcc")), src


def ena_used(ctl, i, k):
    """ENA k is selected by an input / core clock-enable select (A side: ENA0, ENA2; B side: ENA1, ENA3)."""
    nm, pos = {0: ("", 0), 2: ("", 1), 1: ("_B", 0), 3: ("_B", 1)}[k]
    return bool(ctl[("RAM_CE_SELECT_INPUT" + nm, -1)][i, pos] or ctl[("RAM_CE_SELECT_CORE" + nm, -1)][i, pos])


def ena_src(mk, i, k):
    lines = json.load(open(os.path.join(REPO, "lifters", "cycloneiv_clean", "ram_ce_lines.json")))["ce_fast_mux"]
    line = lines[str(k)][int(mk["ctl"][("RAM_CE_FAST_MUX", k)][i, 0])]
    sel = int(mk["pia_all"][i, line])
    return ("pia", line, sel) if sel >= 0 else ("none", None, None)


def rule_ce(mk, i, k):
    if not ena_used(mk["ctl"], i, k):
        return "vcc", ("none", None, None)
    src, inv = ena_src(mk, i, k), bool(mk["ctl"][("RAM_CE_INVERT", k)][i, 0])
    return (routed_class(src, inv) or ("gnd" if inv else "vcc")), src


def rule_st(stalls, bits, i, p):
    sel = int(stalls[p].select(bits)[i])
    return ("inv" if sel >= 0 else "gnd"), ("li", None, sel)      # hardware pin is active-low: a connected pin reads `!net` in the netlist


# ---- cur: what emit.py / m9k_tdp.py emit or imply today (not modelled -> None) ----------------------------------------------------------
def cur_ce(mk, i, k, kind):
    """kind = single | sdp | tdp.  single (emit.py _m9k, ce = mk['ce_in'] / 'ce_line' / 'ce_invert'): ENA0 only, SELECT_INPUT bit 0.
    sdp / tdp (emit.py _m9k_sdp_ctl gate()): ENA k used when selected in INPUT / CORE (A: 0, 2; B: 1, 3).  Expression = pin(sel) with sel < 0 -> 1'b0, '!' prefix on invert."""
    ctl = mk["ctl"]
    if kind == "single":
        if k != 0 or not mk["ce_in"][i]:
            return "vcc"
    elif not ena_used(ctl, i, k):
        return "vcc"
    src, inv = ena_src(mk, i, k), bool(ctl[("RAM_CE_INVERT", k)][i, 0])
    if src[0] == "pia":
        return "inv" if inv else "routed"
    return "vcc" if inv else "gnd"         # `!1'b0` is constant 1


CUR_CONST = {"clr": "gnd", "re": "vcc", "st": "gnd"}      # emit.py / m9k_tdp.py never read these groups: pin implied constant


def line_verdict(gt, src):
    """GT rcf route vs decoded source -> matched | missing | wrong."""
    if src[0] == "pia":
        return "matched" if gt["ctl"] == src[1] and gt["li"] == src[2] else "wrong"
    if src[0] == "blk":
        return "matched" if gt["blk"] == src[1] else "wrong"
    if src[0] == "li":
        return "matched" if gt["li"] == src[2] else ("missing" if src[2] < 0 else "wrong")
    return "missing"


def scored_pins(ctl, mode):
    """[(category, pin, index)] scored for a non-ROM block of this mode."""
    out = []
    if ctl == "clr":
        out = [("clr", "clr0", 0), ("clr", "clr1", 1)]
    elif ctl == "ce":
        out = [("ce", f"ena{k}", k) for k in range(4)]
    elif ctl == "re":
        out = {"single_port": [("re", "portare", 0)], "dual_port": [("re", "portbre", 1)], "bidir_dual_port": [("re", "portare", 0), ("re", "portbre", 1)]}.get(mode, [])
    elif ctl == "st":
        out = {"single_port": [("st", "portaaddrstall", "A")], "dual_port": [("st", "portbaddrstall", "B")],
               "bidir_dual_port": [("st", "portaaddrstall", "A"), ("st", "portbaddrstall", "B")]}.get(mode, [])
    return out


CATS = tuple(f"{c}_{t}" for c in ("clr", "re", "st", "ce") for t in ("cur", "rule", "line"))


def score_design(cx, d, workers, maps, stalls):
    from lifters.cycloneiv_clean import emit, m9k, m9k_tdp
    t0 = time.time()
    out = {c: counts() for c in CATS}
    scope = collections.defaultdict(collections.Counter)
    rows = []
    rams = parse_vo(open(os.path.join(d, "postfit.vo")).read())
    if not rams:
        return None
    rcf = parse_rcf(open(os.path.join(d, "routing.rcf")).read())
    b = emit.Builder(cx, os.path.join(d, "bitstream.rbf"), os.path.basename(d), workers)
    nl = b.run()
    mk = cx.m9kctl.decode(b.bits)
    ms = {(M["x"], M["y"]): M for M in nl.m9k}
    for r in rams:
        x, y = r["xy"]
        M = ms.get((x, y))
        i = m9k.instance(x, y)
        mode = r["mode"]
        scope["blocks"][mode] += 1
        if mode == "rom":
            scope["rom_skipped"]["blocks"] += 1
            continue
        modelled = bool(M and M.get("modelled"))
        kind = "tdp" if mode == "bidir_dual_port" else "sdp" if mode == "dual_port" else "single"
        row = dict(design=os.path.basename(d), xy=(x, y), mode=mode, modelled=modelled, pins={})
        for ctl in ("clr", "re", "st", "ce"):
            active = {p for _c, p, _k in scored_pins(ctl, mode)}
            for pin in PINS[ctl]:
                if pin not in active:
                    scope["inactive_pin"][f"{ctl}:{pin}:{mode}"] += 1
            for _c, pin, k in scored_pins(ctl, mode):
                gx = r["ports"].get(pin)
                if gx is None:
                    scope["no_port"][pin] += 1
                    continue
                g = classify_gt(gx)
                if ctl == "clr":
                    rc, src = rule_clr(maps, mk, i, k)
                elif ctl == "re":
                    rc, src = rule_re(maps, mk, i, k)
                elif ctl == "st":
                    rc, src = rule_st(stalls, b.bits, i, k)
                else:
                    rc, src = rule_ce(mk, i, k)
                if ctl == "ce":
                    cc = cur_ce(mk, i, k, kind) if modelled else None
                else:
                    cc = CUR_CONST[ctl] if modelled else None
                for tag, dc in (("cur", cc), ("rule", rc)):
                    v = verdict(g, dc)
                    out[f"{ctl}_{tag}"][v] += 1
                    if v != "matched":
                        scope[f"{ctl}_{tag}"][f"{v}: {pin} gt={g} dec={dc or 'unmodelled'}"] += 1
                gl = rcf.get((x, y, pin))
                if g in ("routed", "inv") and gl is not None:
                    lv = line_verdict(gl, src)
                    out[f"{ctl}_line"][lv] += 1
                    if lv != "matched":
                        scope[f"{ctl}_line"][f"{lv}: {pin} gt {gl} dec {src}"] += 1
                elif g in ("routed", "inv"):
                    scope["no_rcf_route"][pin] += 1
                row["pins"][pin] = dict(vo=gx, gt=g, rule=rc, cur=cc, src=src, rcf=gl)
        rows.append(row)
    return dict(design=os.path.basename(d), cats=out, scope={k: dict(v) for k, v in scope.items()}, rows=rows, seconds=round(time.time() - t0, 2))


def headline(c):
    t = sum(c.values())
    return 100.0 * c["matched"] / t if t else 100.0


def image_histogram(cx, image, maps, stalls):
    """Distinct values of the control columns over the image's M9K tiles (used = any PIA / data / address selection decoded)."""
    import numpy as np
    import cycloneiv_clean_image as I
    plane = os.path.join(REPO, "tmp", "m9kctl", "image_plane.rbf")
    rbf, _c, _l = I.container(open(image, "rb").read())
    os.makedirs(os.path.dirname(plane), exist_ok=True)
    open(plane, "wb").write(rbf)
    try:
        bits = cx.T.plane_bits(plane)
    finally:
        os.remove(plane)
    mk = cx.m9kctl.decode(bits)
    used = (mk["pia_all"] >= 0).any(1) | (mk["data"] >= 0).any(1) | (mk["waddr"] >= 0).any(1) | (mk["data_b"] >= 0).any(1)
    for g in mk["raddr"].values():
        used |= g >= 0
    st = {p: c.select(bits) for p, c in stalls.items()}
    used |= (st["A"] >= 0) | (st["B"] >= 0)
    hist = {}
    cols = ("RAM_CLEAR_FAST_MUX", "RAM_CLEAR_INVERT", "RAM_RE_FAST_MUX", "RAM_READ_ENABLE_INVERT", "RAM_CE_FAST_MUX", "RAM_CE_INVERT", "RAM_CE_SELECT_INPUT",
            "RAM_CE_SELECT_INPUT_B", "RAM_CE_SELECT_CORE", "RAM_CE_SELECT_CORE_B", "RAM_CE_SELECT_OUTPUT", "RAM_CE_SELECT_OUTPUT_B", "RAM_USE_CLR_DATA_OUT",
            "RAM_USE_CLR_DATA_OUT_B", "RAM_SELECT_CLR_DATA_OUT", "RAM_SELECT_CLR_DATA_OUT_B", "RAM_USE_CLR_READ_ADDRESS", "RAM_USE_CLR_READ_ADDRESS_B")
    for (g, k), c in sorted(mk["ctl"].items()):
        if g in cols:
            hist[f"{g}#{k}"] = dict(collections.Counter("".join(str(int(v)) for v in row) for row in c[used]))
    hist["address_stall_A_connected"] = dict(collections.Counter(bool(v) for v in (st["A"][used] >= 0)))
    hist["address_stall_B_connected"] = dict(collections.Counter(bool(v) for v in (st["B"][used] >= 0)))
    derived = collections.Counter()
    for i in np.flatnonzero(used).tolist():
        for k in (0, 1):
            derived[f"clr{k} {rule_clr(maps, mk, i, k)[0]}"] += 1
            derived[f"re{k} {rule_re(maps, mk, i, k)[0]}"] += 1
        for k in range(4):
            derived[f"ena{k} {rule_ce(mk, i, k)[0]}"] += 1
    return dict(tiles_total=int(len(used)), tiles_used=int(used.sum()), hist=hist, rule_classes=dict(derived))


def summarise(res, image, ndesigns):
    good = [r for r in res if "cats" in r]
    tot = {c: counts() for c in CATS}
    scope = collections.defaultdict(collections.Counter)
    for r in good:
        for c in CATS:
            for k, v in r["cats"][c].items():
                tot[c][k] += v
        for c, dd in r["scope"].items():
            scope[c].update(dd)
    log.info("DESIGNS %d scored / %d with ram_block / %d errors", len(good), ndesigns, len(res) - len(good))
    for c in CATS:
        log.info("HEADLINE %-9s %6.2f%%  %s", c, headline(tot[c]), tot[c])
    for tag in ("cur", "rule", "line"):
        allc = counts()
        for c in CATS:
            if c.endswith(tag):
                for k, v in tot[c].items():
                    allc[k] += v
        log.info("HEADLINE all_%-4s %6.2f%%  %s", tag, headline(allc), allc)
    for c, dd in scope.items():
        log.info("scope %s: %s", c, dict(dd.most_common(25)))
    for r in good:
        bad = [c for c in CATS if r["cats"][c]["missing"] or r["cats"][c]["extra"] or r["cats"][c]["wrong"]]
        if bad:
            log.info("failing %s: %s", r["design"], {c: r["cats"][c] for c in bad})
    for r in res:
        if "error" in r:
            log.info("error %s: %s", r["design"], r["error"])
    if image:
        log.info("IMAGE %s", json.dumps(image))
    json.dump(dict(totals=tot, rows=res, image=image), open(os.path.join(OUT, "m9k_ctl_check.json"), "w"), default=str)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=os.path.join(REPO, "corpus", "cycloneiv"))
    ap.add_argument("--names")
    ap.add_argument("--match", default="*")
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--shard", help="K/N: score every N-th design starting at K, write m9k_ctl_check.shardK.json (shard 0 also histograms the image); --merge summarises")
    ap.add_argument("--merge", action="store_true", help="summarise the shard files")
    ap.add_argument("--image", default=os.environ.get("PLURIBUS_DJI_IMAGE"), help="also histogram the image's M9K control columns")
    a = ap.parse_args()
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    os.makedirs(OUT, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", handlers=[logging.StreamHandler(), logging.FileHandler(LOG)])
    if a.merge:
        res, image, n = [], None, 0
        for f in sorted(fnmatch.filter(os.listdir(OUT), "m9k_ctl_check.shard*.json")):
            j = json.load(open(os.path.join(OUT, f)))
            res += j["rows"]
            image = image or j["image"]
            n += j["ndesigns"]
        for r in res:
            for row in r.get("rows", ()):
                row["xy"] = tuple(row["xy"])
        summarise(res, image, n)
        return
    names = a.names.split(",") if a.names else sorted(n for n in os.listdir(a.root) if fnmatch.fnmatch(n, a.match))
    ds = []
    for n in names:
        p = os.path.join(a.root, n)
        if os.path.exists(os.path.join(p, "postfit.vo")) and os.path.exists(os.path.join(p, "bitstream.rbf")) and "ram_block" in open(os.path.join(p, "postfit.vo")).read():
            ds.append(p)
    k, nsh = (int(v) for v in a.shard.split("/")) if a.shard else (0, 1)
    mine = ds[k::nsh]
    import heavy_guard
    from lifters.cycloneiv_clean import emit
    gb = heavy_guard.JOB_GB["cyc4_clean_gate_base"] + 2 * heavy_guard.JOB_GB["cyc4_clean_gate_worker"]
    res, image = [], None
    with heavy_guard.lease(gb, "cyc4_m9k_ctl_check", log):
        cx = emit.Ctx()
        maps, stalls = fast_mux_maps(cx), stall_calcs(cx)
        for d in mine:
            try:
                r = score_design(cx, d, a.workers, maps, stalls)
            except Exception as e:      # a design that cannot be scored is a result
                import traceback
                log.error("%s: %s\n%s", d, e, traceback.format_exc())
                r = dict(design=os.path.basename(d), error=str(e))
            if r is None:
                continue
            res.append(r)
        if a.image and os.path.isfile(a.image) and k == 0:
            image = image_histogram(cx, a.image, maps, stalls)
    if a.shard:
        json.dump(dict(rows=res, image=image, ndesigns=len(mine)), open(os.path.join(OUT, f"m9k_ctl_check.shard{k}.json"), "w"), default=str)
        log.info("shard %d/%d: %d designs", k, nsh, len(mine))
        return
    summarise(res, image, len(ds))


if __name__ == "__main__":
    main()
