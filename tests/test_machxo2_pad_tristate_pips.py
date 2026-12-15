"""Pad tristate chain JC# > JPADDT# > PADDT#_PIO (Diamond names it in the pad column) scores
MATCH:fixed_same_dsu once the scorer maps JPADDT/PADDT to the edge tile. Issue #205.
Needs the vendored Diamond corpus (gitignored); skips without it."""
import os
import re
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
OUT = os.path.join(ROOT, "corpus", "machxo2", "coverage4")


def test_pad_internal_regex_covers_tristate():
    import machxo2_oracle_compare as M
    for w in ("JPADDTA", "JPADDTD_PIO", "PADDTC_PIO", "JPADDOB", "PADDOA_PIO", "JPADDIC_PIO"):
        assert M._PAD_INTERNAL.match(w), w


@pytest.mark.parametrize("target", ["both_L", "both_R"])
def test_tristate_pips_match(target):
    if not (os.path.exists(os.path.join(OUT, target, "oracle.json"))
            and os.path.exists(os.path.join(OUT, target, "impl1", "fuzz_impl1.bit"))):
        pytest.skip(f"{target}: oracle corpus unavailable")
    import machxo2_oracle_compare as M
    r = M.compare_target(target, OUT, OUT)
    d = {k: sum(v.values()) for k, v in r["pip_detail"].items()
         if any(re.search("PADDT", c) for c in v)}
    assert d and all(k.startswith("MATCH") for k in d), d
