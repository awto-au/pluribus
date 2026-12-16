#!/usr/bin/env python3
"""Score WordRev words and HAL DANA groups against the SPI register byte lanes, and compare the two (#245).

    python3 scripts/wordrev_compare.py [tmp/wordrev_trial/words_<tag>.txt]

Inputs: tmp/wordrev_trial/{V07.bench,V07.map.json,V07.truth.json}, tmp/hal_trial/dana_groups.json.
Per reference word (FF set, de-duplicated): full = a group equals it exactly; best = largest overlap with one
group; frag = number of groups it touches; purity = best group's overlap / that group's size.
Out: tmp/wordrev_trial/compare.json; log tmp/logs/wordrev_compare.log
"""
import json
import logging
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
WORK = REPO / "tmp/wordrev_trial"
log = logging.getLogger("wordrev_compare")


def parse_words(path, d2q, q2net):
    """WordRev output: nested braces, members = bench signals (FF D inputs or Q). -> list of FF Q-net sets."""
    groups = []
    for line in Path(path).read_text().splitlines():
        if line.startswith("\t{"):
            ffs = set()
            for s in re.findall(r"(\w+),", line):
                for q in d2q.get(s, ()) or ([s] if s in q2net else ()):
                    ffs.add(q2net[q])
            if ffs:
                groups.append(frozenset(ffs))
    return groups


def score(groups, truth):
    of = defaultdict(list)
    for i, g in enumerate(groups):
        for n in g:
            of[n].append(i)
    rows = []
    for name, w in truth.items():
        touched = Counter(i for n in w for i in of.get(n, ()))
        best_i, best = touched.most_common(1)[0] if touched else (None, 0)
        rows.append({"word": name, "bits": len(w), "full": best_i is not None and groups[best_i] == w,
                     "best": best, "frag": len(touched), "best_group_size": len(groups[best_i]) if touched else 0,
                     "missing": sum(1 for n in w if n not in of)})
    return rows


def summarize(label, rows, groups):
    n = len(rows)
    full = sum(r["full"] for r in rows)
    cover = sum(r["best"] for r in rows) / sum(r["bits"] for r in rows)
    log.info("%s: %d groups (%d >=2 bits); ref words %d: full %d, best-group coverage %.1f%%, mean frag %.2f, "
             "words with bits in no group %d", label, len(groups), sum(len(g) >= 2 for g in groups), n, full,
             100 * cover, sum(r["frag"] for r in rows) / n, sum(r["missing"] > 0 for r in rows))
    for r in rows:
        log.info("  %-34s bits %d full %-5s best %d/%d frag %d group_size %d", r["word"], r["bits"], r["full"],
                 r["best"], r["bits"], r["frag"], r["best_group_size"])


def agreement(a, b, la, lb):
    """Fraction of a's >=2-bit groups wholly inside one b group."""
    home = {}
    for i, g in enumerate(b):
        for n in g:
            home[n] = i
    ok = sum(1 for g in a if len(g) >= 2 and len({home.get(n, -1 - hash(n)) for n in g}) == 1)
    tot = sum(1 for g in a if len(g) >= 2)
    log.info("%s multi-bit groups wholly inside one %s group: %d / %d", la, lb, ok, tot)
    return ok, tot


def main():
    stem = "V07_noen" if "--drop-enable" in sys.argv else "V07"
    sys.argv = [a for a in sys.argv if a != "--drop-enable"]
    logging.basicConfig(level=logging.INFO, format="%(message)s",
                        handlers=[logging.FileHandler(REPO / "tmp/logs/wordrev_compare.log", mode="w"),
                                  logging.StreamHandler()])
    m = json.load(open(WORK / f"{stem}.map.json"))
    sig, ffname = m["sig"], m["ff"]
    q2net = {q: sig[q] for q in ffname}
    d2q = defaultdict(list)
    for line in (WORK / f"{stem}.bench").read_text().splitlines():
        mm = re.match(r"(\w+) = DFF\((\w+)\)", line)
        if mm:
            d2q[mm.group(2)].append(mm.group(1))
    truth_raw = json.load(open(WORK / f"{stem}.truth.json"))
    truth = {}
    for k, v in truth_raw.items():
        truth.setdefault(frozenset(v), k)
    truth = {k: set(v) for k, v in ((n, s) for s, n in truth.items())}
    truth = {n: frozenset(s) for n, s in truth.items()}
    wr_path = sys.argv[1] if len(sys.argv) > 1 else str(WORK / "words_POSSH_dNone_cNone.txt")
    wr = parse_words(wr_path, d2q, q2net)
    dana = [frozenset(n[:-4] if n.endswith("_reg") else n for n in g)
            for g in json.load(open(REPO / "tmp/hal_trial/dana_groups.json"))]
    dana = [g & set(q2net.values()) for g in dana]
    dana = [g for g in dana if g]
    log.info("distinct reference words: %d", len(truth))
    res = {}
    for label, groups in (("WordRev", wr), ("DANA", dana)):
        rows = score(groups, truth)
        summarize(label, rows, groups)
        res[label] = {"sizes": dict(sorted(Counter(len(g) for g in groups).items())), "rows": rows}
        log.info("%s size histogram: %s", label, res[label]["sizes"])
    agreement(wr, dana, "WordRev", "DANA")
    agreement(dana, wr, "DANA", "WordRev")
    json.dump(res, open(WORK / f"compare_{stem}.json", "w"), indent=1)


if __name__ == "__main__":
    main()
