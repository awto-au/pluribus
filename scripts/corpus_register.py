"""Register vendor corpus builds in corpus_builds (the DB index of corpus/<family>/*).

Derived index: every run DELETEs the family's rows and reinserts from a full rescan of
corpus/<family>/*/design.toml + build outputs (always-rebuild rule).  design.toml is the
on-disk source of truth; this table makes it queryable so builds are reused, not regenerated.

  python3.15t scripts/corpus_register.py --family cycloneiv
  PLURIBUS_SQLITE_PATH=databases/machxo2/provenance.db python3.15t scripts/corpus_register.py --family machxo2 [--data-repo /mnt/2tb/git/pluribus]

machxo2: design = "<set>/<dir>" (names collide across sets); upsert by design so ids stay stable (evidence rows FK to them).
Sets = scripts/machxo2_gate.py DIRS inputs (old = diamond-fuzz/targets) + MACHXO2_EXTRA_SETS + corpus/machxo2/twins/<kind>/.

Log: tmp/logs/corpus_register.log
"""
import argparse
import datetime
import hashlib
import logging
import os
import re
import sys
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import db                      # noqa: E402
import schema                  # noqa: E402
from sqlalchemy import delete, insert, select, update  # noqa: E402

log = logging.getLogger("corpus_register")

VERSION_RE = re.compile(r"(Quartus [^\n]*? Version [^\n;]+?)(?:  |\t|$)", re.M)


def toolchain_of(d: Path):
    for rpt in ("fit.rpt", "map.rpt"):
        p = d / rpt
        if p.exists():
            head = p.read_text(errors="replace")[:2000]
            m = VERSION_RE.search(head)
            if m:
                return m.group(1).strip()
    return None


MACHXO2_EXTRA_SETS = ("eclkiso", "eclkiso2", "iologic")
MACHXO2_TWIN_KINDS = ("cell", "tie", "efb")
MACHXO2_DEVICE = "LCMXO2-1200"


def _sha(p: Path):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def machxo2_sets(data_repo: Path):
    """[(set name, dir relative to root, root)]: gate sets, extra specimen sets, twin kinds."""
    sys.path.insert(0, str(REPO / "scripts"))
    import machxo2_gate
    sets = []
    for n, (src, _out) in machxo2_gate.DIRS.items():
        sets.append(("diamond-fuzz" if n == "old" else n, src))
    sets += [(n, f"corpus/machxo2/{n}") for n in MACHXO2_EXTRA_SETS if n not in machxo2_gate.DIRS]
    sets = [(n, d, data_repo) for n, d in sets]
    # twin sources are tracked in THIS checkout (outputs too once built); data_repo has only the outputs until the branch merges
    sets += [(f"twins/{k}", f"corpus/machxo2/twins/{k}", REPO) for k in MACHXO2_TWIN_KINDS]
    return [(n, d, r) for n, d, r in sets if (r / d).is_dir()]


def _machxo2_row(set_name, d: Path, data_repo: Path):
    t = tomllib.loads((d / "design.toml").read_text()) if (d / "design.toml").exists() else {}
    src = {}
    for f in sorted((d / "src").glob("*")) if (d / "src").is_dir() else []:
        src[f.name] = _sha(f)
    for f in ("fuzz.v", "fuzz.lpf", "placement.lpf"):
        if (d / f).exists():
            src[f] = _sha(d / f)
    bit = d / "impl1" / "fuzz_impl1.bit"
    tool = None
    for lg in (d / "diamond.log", d / "impl1" / "automake.log"):
        if lg.exists():
            m = re.search(r"Diamond \(64-bit\) ([\d.]+)", lg.read_text(errors="replace")[:4000])
            if m:
                tool = "Diamond " + m.group(1)
                break
    return dict(
        design=f"{set_name}/{d.name}", family="machxo2", device=t.get("device", MACHXO2_DEVICE), top=t.get("top", "top"),
        toolchain=tool, src_sha256=src, qsf=[], purpose=t.get("purpose"), exercises=[t["profile"]] if "profile" in t else [],
        built_at=datetime.datetime.fromtimestamp(bit.stat().st_mtime, tz=datetime.timezone.utc) if bit.exists() else None,
        out_dir=str(d.relative_to(data_repo)), lift_label=None,
        status="ok" if bit.exists() else "fail:no-bitstream")


def register_machxo2(data_repo=None):
    data_repo = Path(data_repo or REPO)
    rows = []
    for set_name, rel, root in machxo2_sets(data_repo):
        for d in sorted((root / rel).iterdir()):
            if d.is_dir() and ((d / "design.toml").exists() or (d / "fuzz.v").exists() or (d / "src").is_dir()):
                rows.append(_machxo2_row(set_name, d, root))
    schema.init()
    t = schema.corpus_builds.c
    with db.engine().begin() as conn:
        have = {r.design: r.id for r in conn.execute(select(t.design, t.id).where(t.family == "machxo2"))}
        new = [r for r in rows if r["design"] not in have]
        for r in rows:
            if r["design"] in have:
                conn.execute(update(schema.corpus_builds).where(t.id == have[r["design"]]).values(**r))
        for i in range(0, len(new), 500):
            conn.execute(insert(schema.corpus_builds), new[i:i + 500])
        gone = set(have) - {r["design"] for r in rows}
        if gone:
            log.warning("%d registered machxo2 builds no longer on disk (kept; evidence may reference them): e.g. %s",
                        len(gone), sorted(gone)[:3])
    ok = sum(1 for r in rows if r["status"] == "ok")
    log.info("machxo2: %d builds registered (%d new, %d ok, %d with toolchain)", len(rows), len(new), ok,
             sum(1 for r in rows if r["toolchain"]))
    return len(rows)


def register(family: str, root=None):
    """root: alternative corpus tree (a rebuild); its fit.rpt Quartus version wins over design.toml's tool_version."""
    alt = root is not None
    root = Path(root) if alt else REPO / "corpus" / family
    if not root.is_dir():
        db.die(f"no corpus dir {root}")
    rows = []
    for d in sorted(root.iterdir()):
        toml_p = d / "design.toml"
        if not d.is_dir() or not toml_p.exists():
            continue
        t = tomllib.loads(toml_p.read_text())
        src = {}
        for f in sorted((d / "src").glob("*")) if (d / "src").is_dir() else []:
            src[f.name] = hashlib.sha256(f.read_bytes()).hexdigest()
        outs = [f for f in ("bitstream.rbf", "postfit.vo", "routing.rcf") if (d / f).exists()]
        built = None
        if outs:
            built = datetime.datetime.fromtimestamp(
                max((d / f).stat().st_mtime for f in outs), tz=datetime.timezone.utc)
        rows.append(dict(
            design=d.name, family=family,
            device=t.get("device", ""), top=t.get("top", "top"),
            toolchain=(toolchain_of(d) or t.get("tool_version")) if alt else (t.get("tool_version") or toolchain_of(d)),
            src_sha256=src, qsf=t.get("qsf", []),
            purpose=t.get("purpose"), exercises=t.get("exercises", []),
            built_at=built, out_dir=str(d.relative_to(REPO)) if d.is_relative_to(REPO) else str(d),
            status="ok" if "bitstream.rbf" in outs else "fail:no-bitstream",
        ))
    schema.init()
    with db.engine().begin() as conn:
        conn.execute(delete(schema.corpus_builds).where(schema.corpus_builds.c.family == family))
        if rows:
            conn.execute(insert(schema.corpus_builds), rows)
    ok = sum(1 for r in rows if r["status"] == "ok")
    tc = sum(1 for r in rows if r["toolchain"])
    log.info("%s: %d builds registered (%d ok, %d with toolchain)", family, len(rows), ok, tc)
    return len(rows)


def main():
    (REPO / "tmp" / "logs").mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                        handlers=[logging.StreamHandler(),
                                  logging.FileHandler(REPO / "tmp/logs/corpus_register.log")])
    ap = argparse.ArgumentParser()
    ap.add_argument("--family", required=True)
    ap.add_argument("--root", default=None, help="alternative corpus tree (default corpus/<family>)")
    ap.add_argument("--data-repo", default=None, help="machxo2: checkout holding the (gitignored) corpus builds")
    args = ap.parse_args()
    import dbtools                                  # one family->DB resolver (#231)
    os.environ["PLURIBUS_SQLITE_PATH"] = dbtools.family_db(args.family)
    if args.family == "machxo2":
        register_machxo2(args.data_repo)
    else:
        register(args.family, args.root)


if __name__ == "__main__":
    main()
