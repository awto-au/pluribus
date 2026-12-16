"""Content-addressed cache of per-design oracle-compare results (a derived artifact: delete = regenerate).

Key = SHA-256 over: oracle.json bytes, .bit bytes, the static import closure of the compare script
(every repo-local module it can import, in-function imports included), the data trees it reads
(device-db, reference), and the interpreter version.  Any input change = new key = recompute.
"""
import ast
import hashlib
import json
import os
import sys
import threading

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE_ROOT = os.path.join(REPO, "tmp", "gatecache")
_SEARCH = (os.path.join(REPO, "scripts"), REPO)
_file_hash = {}


def _sha_file(path):
    st = os.stat(path)
    k = (path, st.st_mtime_ns, st.st_size)
    if k not in _file_hash:
        with open(path, "rb") as fh:
            _file_hash[k] = hashlib.sha256(fh.read()).hexdigest()
    return _file_hash[k]


def _find(parts, base_dirs):
    """Module file for dotted parts under base_dirs, plus the __init__.py of each package on the way."""
    for b in base_dirs:
        cur, files = b, []
        for i, p in enumerate(parts):
            pkg = os.path.join(cur, p)
            if os.path.isdir(pkg) and os.path.isfile(os.path.join(pkg, "__init__.py")):
                files.append(os.path.join(pkg, "__init__.py"))
                cur = pkg
            elif os.path.isfile(os.path.join(cur, p + ".py")) and i == len(parts) - 1:
                files.append(os.path.join(cur, p + ".py"))
                return files
            else:
                break
        else:
            return files
    return []


def import_closure(entry):
    """Sorted repo-local .py files reachable from entry by import statements (any nesting depth)."""
    seen, todo = set(), [os.path.abspath(entry)]
    while todo:
        f = todo.pop()
        if f in seen:
            continue
        seen.add(f)
        with open(f) as fh:
            tree = ast.parse(fh.read(), f)
        here = os.path.dirname(f)
        for n in ast.walk(tree):
            cands = []
            if isinstance(n, ast.Import):
                cands = [a.name.split(".") for a in n.names]
            elif isinstance(n, ast.ImportFrom):
                base = n.module.split(".") if n.module else []
                if n.level:
                    d = here
                    for _ in range(n.level - 1):
                        d = os.path.dirname(d)
                    dirs = (d,)
                else:
                    dirs = _SEARCH
                cands = [base] + [base + [a.name] for a in n.names if a.name != "*"]
                for c in cands:
                    todo.extend(_find(c, dirs) if c else [])
                continue
            for c in cands:
                todo.extend(_find(c, _SEARCH))
    return sorted(seen)


def _files(path):
    if os.path.isfile(path):
        return [path]
    return sorted(os.path.join(d, n) for d, _, ns in os.walk(path) for n in ns)


def code_fingerprint(entry, data_paths=(), env_names=(), extra=()):
    """Hash of the import closure, the data files/trees it reads (abs or repo-relative), env knobs, interpreter,
    and `extra` strings (e.g. the hash of DB rows the code reads)."""
    h = hashlib.sha256()
    h.update(sys.version.encode())
    for x in extra:
        h.update(b"\0extra:" + str(x).encode())
    for e in sorted(env_names):
        h.update(f"\0env:{e}={os.environ.get(e, '')}".encode())
    for f in import_closure(entry):
        h.update(os.path.relpath(f, REPO).encode() + b"\0" + _sha_file(f).encode())
    for root in data_paths:
        root = root if os.path.isabs(root) else os.path.join(REPO, root)
        if not os.path.exists(root):
            h.update(b"\0missing:" + root.encode())
        for f in _files(root):
            h.update(b"\0" + os.path.relpath(f, root).encode() + b"\0" + _sha_file(f).encode())
    return h.hexdigest()


def design_key(code_fp, *input_files):
    h = hashlib.sha256(code_fp.encode())
    for f in input_files:
        h.update(b"\0" + _sha_file(f).encode())
    return h.hexdigest()


def path_for(set_name, target, key):
    return os.path.join(CACHE_ROOT, set_name, target, f"{key}.json")


def get(set_name, target, key):
    try:
        with open(path_for(set_name, target, key)) as fh:
            d = json.load(fh)
        return d if d.get("key") == key else None
    except (OSError, ValueError):
        return None


def put(set_name, target, key, payload):
    p = path_for(set_name, target, key)
    d = os.path.dirname(p)
    os.makedirs(d, exist_ok=True)
    for old in os.listdir(d):     # one live entry per design
        if old != os.path.basename(p):
            os.unlink(os.path.join(d, old))
    tmp = p + f".{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp, "w") as fh:
        json.dump({"key": key, **payload}, fh)
    os.replace(tmp, p)
