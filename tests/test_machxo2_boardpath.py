"""boardpath.resolve_board_path: out-of-tree paths resolve to the main checkout from a worktree."""
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from boardpath import resolve_board_path  # noqa: E402


def _git(cwd, *a):
    subprocess.run(["git", "-C", str(cwd), "-c", "user.email=t@t", "-c", "user.name=t", *a],
                   check=True, capture_output=True)


def test_worktree_out_of_tree_and_in_tree(tmp_path):
    main = tmp_path / "git" / "pluribus"
    (main / "boards" / "b").mkdir(parents=True)
    (main / "boards" / "b" / "board.toml").write_text("")
    _git(main, "init", "-q")
    _git(main, "add", "-A")
    _git(main, "commit", "-qm", "x")
    wt = main / ".claude" / "worktrees" / "w"
    _git(main, "worktree", "add", "-q", str(wt))
    out_rel, in_rel = "../../../other/x.bin", "../../tmp/v/x.config"
    want_out = (tmp_path / "git" / "other" / "x.bin").resolve()
    for root in (main, wt):
        bd = root / "boards" / "b"
        assert resolve_board_path(bd, out_rel) == want_out
        assert resolve_board_path(bd, in_rel) == (root / "tmp" / "v" / "x.config").resolve()


def test_not_a_git_dir(tmp_path):
    (tmp_path / "b").mkdir()
    assert resolve_board_path(tmp_path / "b", "../x") == (tmp_path / "x").resolve()
