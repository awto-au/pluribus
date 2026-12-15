"""Resolve board.toml paths identically in the main checkout and any git worktree.

- Path inside the checkout (tmp/, boards/): resolved against the board dir as-is (per-worktree).
- Path escaping the checkout (out-of-tree RE project): resolved against the MAIN
  checkout's copy of the board dir, so `../../../awto-2000/...` works from a worktree.
"""
import os
import subprocess
from pathlib import Path


def _roots(board_dir):
    """(worktree toplevel, main checkout root) for board_dir, or None outside git."""
    try:
        out = subprocess.run(
            ["git", "-C", str(board_dir), "rev-parse", "--show-toplevel", "--git-common-dir"],
            capture_output=True, text=True, timeout=10, check=True).stdout.split("\n")
    except (OSError, subprocess.SubprocessError):
        return None
    top = Path(out[0]).resolve()
    common = Path(out[1])
    common = (common if common.is_absolute() else Path(board_dir) / common).resolve()
    return top, common.parent


def resolve_board_path(board_dir, rel):
    """Absolute path for `rel` (a board.toml value) relative to board_dir; worktree-safe."""
    board_dir = Path(board_dir).resolve()
    p = Path(os.path.normpath(board_dir / rel))
    roots = _roots(board_dir)
    if roots is None:
        return p
    top, main = roots
    if top == main or p.is_relative_to(top):
        return p
    return Path(os.path.normpath(main / board_dir.relative_to(top) / rel))
