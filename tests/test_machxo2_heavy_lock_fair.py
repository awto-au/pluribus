"""heavy_lock is FIFO (a re-taker queues behind waiters) and the short lane jumps queued long batches (#211)."""
import os
import subprocess
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HELPER = """
import sys, time
sys.path.insert(0, {scripts!r})
import heavy_guard
name, short, hold, again, order = sys.argv[1], sys.argv[2] == "1", float(sys.argv[3]), sys.argv[4] == "1", sys.argv[5]
class L:
    info = staticmethod(lambda *a: None)
for rnd in range(2 if again else 1):
    with heavy_guard.heavy_lock(name, L, short=short):
        open(order, "a").write(name + "\\n")
        time.sleep(hold)
"""


def _spawn(tmp, name, short, hold, again, order):
    env = dict(os.environ, PLURIBUS_HEAVY_LOCK=str(tmp / "lock"), PLURIBUS_NO_ISOLATE="1")
    env.pop("PLURIBUS_HEAVY_HELD", None)
    code = HELPER.format(scripts=os.path.join(REPO, "scripts"))
    return subprocess.Popen([sys.executable, "-c", code, name, "1" if short else "0", str(hold),
                             "1" if again else "0", str(order)], env=env)


def _run(tmp, plan):
    order = tmp / "order"
    ps = []
    for name, short, hold, again, delay in plan:
        ps.append(_spawn(tmp, name, short, hold, again, order))
        time.sleep(delay)
    for p in ps:
        assert p.wait(timeout=60) == 0
    return order.read_text().split()


def test_retaker_queues_behind_waiter(tmp_path):
    # H holds 1.5 s then re-takes at once; A queued meanwhile must run between H's two turns
    got = _run(tmp_path, [("H", False, 1.5, True, 0.7), ("A", False, 0.1, False, 0.0)])
    assert got == ["H", "A", "H"]


def test_fifo_among_long(tmp_path):
    got = _run(tmp_path, [("H", False, 1.5, False, 0.5), ("A", False, 0.1, False, 0.3),
                          ("B", False, 0.1, False, 0.3), ("C", False, 0.1, False, 0.0)])
    assert got == ["H", "A", "B", "C"]


def test_short_lane_jumps_queued_long(tmp_path):
    got = _run(tmp_path, [("H", False, 1.5, False, 0.5), ("A", False, 0.1, False, 0.3),
                          ("B", False, 0.1, False, 0.3), ("S", True, 0.1, False, 0.0)])
    assert got == ["H", "S", "A", "B"]


SHARED = """
import sys, time
sys.path.insert(0, {scripts!r})
import heavy_guard
heavy_guard.LEASE_PATH = sys.argv[5]
name, hold, order = sys.argv[1], float(sys.argv[2]), sys.argv[3]
kind = sys.argv[4]
class L:
    info = staticmethod(lambda *a: None)
heavy_guard.available_gb = lambda: 1000.0
cm = heavy_guard.heavy_lock(name, L) if kind == "ex" else heavy_guard.shared_lock("job", L, 0.5, max_same_name=2)
with cm:
    t0 = time.time()
    open(order, "a").write(f"{{name}} start {{t0:.2f}}\\n")
    time.sleep(hold)
    open(order, "a").write(f"{{name}} end {{time.time():.2f}}\\n")
"""


def _spawn_shared(tmp, name, kind, hold, order):
    env = dict(os.environ, PLURIBUS_HEAVY_LOCK=str(tmp / "lock"), PLURIBUS_NO_ISOLATE="1")
    env.pop("PLURIBUS_HEAVY_HELD", None)
    return subprocess.Popen([sys.executable, "-c", SHARED.format(scripts=os.path.join(REPO, "scripts")), name,
                             str(hold), str(order), kind, str(tmp / "leases")], env=env)


def _events(order):
    ev = {}
    for ln in order.read_text().splitlines():
        n, what, t = ln.split()
        ev[(n, what)] = float(t)
    return ev


def test_shared_jobs_overlap_but_respect_cap_and_exclusive(tmp_path):
    order = tmp_path / "order"
    ps = [_spawn_shared(tmp_path, "s1", "sh", 1.5, order)]
    time.sleep(0.4)
    ps.append(_spawn_shared(tmp_path, "s2", "sh", 1.5, order))
    time.sleep(0.4)
    ps.append(_spawn_shared(tmp_path, "s3", "sh", 0.2, order))      # cap 2: waits for s1 or s2
    time.sleep(0.4)
    ps.append(_spawn_shared(tmp_path, "X", "ex", 0.2, order))       # exclusive: after s1, s2 (and s3 if running)
    time.sleep(0.4)
    ps.append(_spawn_shared(tmp_path, "s4", "sh", 0.2, order))      # queued exclusive blocks new shared takers
    for p in ps:
        assert p.wait(timeout=60) == 0
    e = _events(order)
    iv = {n: (e[(n, "start")], e[(n, "end")]) for n in ("s1", "s2", "s3", "s4", "X")}
    shared = [iv[n] for n in ("s1", "s2", "s3", "s4")]
    peak = max(sum(1 for a, b in shared if a <= t < b) for t, _ in shared)
    assert peak == 2                                                  # shared jobs overlap, capped at 2
    assert all(b <= iv["X"][0] or a >= iv["X"][1] for a, b in shared)  # exclusive runs alone
    assert iv["s4"][0] >= iv["X"][1] - 0.05                           # queued exclusive blocks new shared takers
