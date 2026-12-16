#!/usr/bin/env python3
"""HAL trial driver (#245): load tmp/hal_trial/V07_gates.v, run DANA word grouping + stats.

Run with the HAL venv python (tmp/tools/hal/venv/bin/python); log: tmp/logs/hal_run.log
"""
import json
import logging
import os
import sys
import time
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
HAL = REPO / "tmp/tools/hal"
OUT = REPO / "tmp/hal_trial"
os.environ["HAL_BASE_PATH"] = str(HAL / "build")
sys.path.insert(0, str(HAL / "build/lib"))
import hal_py  # noqa: E402

log = logging.getLogger("hal_run")


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                        handlers=[logging.FileHandler(REPO / "tmp/logs/hal_run.log", mode="w"), logging.StreamHandler()])
    hal_py.plugin_manager.load_all_plugins()
    t0 = time.monotonic()
    nl = hal_py.NetlistFactory.load_netlist(OUT / "V07_gates.v", OUT / "pluribus_generic.hgl")
    if nl is None:
        raise SystemExit("load failed")
    log.info("loaded in %.1fs: %d gates, %d nets", time.monotonic() - t0, len(nl.get_gates()), len(nl.get_nets()))
    log.info("gate types: %s", dict(Counter(g.type.name for g in nl.get_gates())))
    from hal_plugins import dataflow
    t0 = time.monotonic()
    cfg = (dataflow.Configuration(nl).with_min_group_size(2)
           .with_gate_types({hal_py.GateTypeProperty.ff}, True)
           .with_control_pin_types({hal_py.PinType.clock, hal_py.PinType.enable, hal_py.PinType.reset, hal_py.PinType.set}, True))
    res = dataflow.analyze(cfg)
    log.info("dataflow took %.1fs", time.monotonic() - t0)
    if res is None:
        raise SystemExit("dataflow failed")
    groups = res.get_group_list()
    nff = sum(1 for g in nl.get_gates() if g.type.has_property(hal_py.GateTypeProperty.ff))
    sizes = sorted((len(g) for g in groups), reverse=True)
    words = [g for g in groups if len(g) >= 2]
    log.info("FFs %d; groups %d; groups>=2 bits %d covering %d FFs; size histogram %s", nff, len(sizes), len(words),
             sum(len(g) for g in words), dict(sorted(Counter(sizes).items())))
    dump = [[g.name for g in grp] for grp in groups]
    json.dump(dump, open(OUT / "dana_groups.json", "w"))
    hal_py.plugin_manager.unload_all_plugins()


if __name__ == "__main__":
    main()
