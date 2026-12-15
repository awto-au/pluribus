#!/usr/bin/env python3.15t
"""Run one test family (or `all`) under pytest; output also goes to ./tmp/logs/test_<family>.log.

  python3.15t scripts/run_family_tests.py <family|all> [pytest args]    (families: scripts/test_families.py)
"""
import subprocess
import sys

import test_families as TF


def main() -> int:
    fams = sys.argv[1].split(",") if len(sys.argv) > 1 else []
    if not fams or any(f not in (*TF.FAMILIES, "all") for f in fams):
        print(f"usage: run_family_tests.py <{'|'.join((*TF.FAMILIES, 'all'))}>[,family...] [pytest args]", file=sys.stderr)
        return 2
    extra = sys.argv[2:]
    targets = TF.all_paths() if "all" in fams else [p for f in fams for p in TF.paths(f)]
    log = TF.REPO / "tmp" / "logs" / f"test_{'_'.join(fams)}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    argv = [sys.executable, "-m", "pytest", "-q", *extra, *targets]
    with log.open("w", encoding="utf-8") as fh:
        p = subprocess.Popen(argv, cwd=TF.REPO, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        for line in p.stdout:
            sys.stdout.write(line)
            fh.write(line)
        return p.wait()


if __name__ == "__main__":
    sys.exit(main())
