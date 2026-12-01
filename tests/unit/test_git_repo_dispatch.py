"""Unit tests for GitRepo.dispatch().

Uses a mocked ComputeNode (no real git process) following the pattern from
tests/unit/test_git_diff.py.
"""
from unittest.mock import MagicMock

import pytest

from flow_sdk.builtin.faas.git_repo import GitRepo
from flow_sdk.flowpad_types.compute_types import CLICommand

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def make_cmd(stdout: str, exit_code: int = 0, stderr: str = "") -> CLICommand:
    """Create a mock CLICommand with predefined stdout/stderr and exit code."""
    cmd = MagicMock(spec=CLICommand)
    cmd.all_stdout = stdout
    cmd.all_stderr = stderr
    cmd.exit_code = exit_code

    async def wait(timeout=None):
        return True

    cmd.wait = wait
    return cmd


def make_repo(responses: list) -> GitRepo:
    """Create a GitRepo backed by a mock node that returns responses in order."""
    mock_node = MagicMock()
    idx = {"i": 0}

    async def run_command(cmd, **kwargs):
        r = responses[idx["i"]]
        idx["i"] += 1
        return r

    mock_node.run_command = run_command
    return GitRepo("/repo", mock_node)


# ---------------------------------------------------------------------------
# dispatch("status")
# ---------------------------------------------------------------------------


async def test_dispatch_status_clean_repo():
    """Clean repo returns branch info and empty files list."""
    # combined status --porcelain=v1 --branch → ls-remote --get-url (no line counts by default)
    responses = [
        make_cmd("## main...origin/main [ahead 1, behind 0]"),  # status --branch header, no files
        make_cmd("", exit_code=1),  # ls-remote --get-url → no remote
    ]
    result = await make_repo(responses).dispatch("status")
    assert result.status == "SUCCESS"
    assert result.data["branch"] == "main"
    assert result.data["ahead"] == 1
    assert result.data["files"] == []


def test_remote_web_url_forms():
    assert GitRepo._remote_web_url("git@github.com:org/repo.git") == "https://github.com/org/repo"
    assert GitRepo._remote_web_url("ssh://git@gitlab.com:22/g/sub/repo.git") == "https://gitlab.com/g/sub/repo"
    assert GitRepo._remote_web_url("https://github.com/org/repo") == "https://github.com/org/repo"
    assert GitRepo._remote_web_url("/srv/git/repo.git") is None
    assert GitRepo._remote_web_url("C:/repos/repo") is None


async def test_dispatch_status_staged_flag():
    """Porcelain X column drives GitStatusFile.staged (backend-computed)."""
    responses = [
        make_cmd("## main\nM  staged.txt\n M unstaged.txt\n?? new.txt"),
        make_cmd("", exit_code=1),  # ls-remote --get-url → no remote
    ]
    result = await make_repo(responses).dispatch("status")
    assert result.status == "SUCCESS"
    staged_by_path = {f["path"]: f["staged"] for f in result.data["files"]}
    assert staged_by_path == {"staged.txt": True, "unstaged.txt": False, "new.txt": False}


async def test_dispatch_status_line_counts_opt_in():
    """``lineCounts`` (query string "true"/"1" or JSON true) adds the numstat pass;
    without it every count is None. Either way the status is ONE invocation: the
    script's sections carry the remote and the tracked counts."""
    status_out = "## main\n M a.txt"
    plain = await make_repo([make_cmd(status_out)]).dispatch("status")
    assert [(f["insertions"], f["deletions"]) for f in plain.data["files"]] == [(None, None)]

    for flag in ("true", "1", True):
        responses = [
            make_cmd(
                status_out
                + "\n@@flowpad-git:remote@@\n\n@@flowpad-git:remote-rc=1@@\n"  # ls-remote --get-url: no remote
                + "\n@@flowpad-git:numstat@@\n3\t1\ta.txt\n\n@@flowpad-git:numstat-rc=0@@\n"  # diff --numstat HEAD
            ),  # nothing untracked in the status: no second invocation, no throwaway index
        ]
        result = await make_repo(responses).dispatch("status", {"lineCounts": flag})
        assert [(f["insertions"], f["deletions"]) for f in result.data["files"]] == [(3, 1)], flag


async def test_dispatch_status_not_a_repo():
    """Non-git directory returns an error field."""
    responses = [make_cmd("", exit_code=128)]  # rev-parse fails → is_init=False
    result = await make_repo(responses).dispatch("status")
    assert result.status == "SUCCESS"
    assert result.data["error"] == "not a git repository"


# ---------------------------------------------------------------------------
# One read, one answer field. `isInit` / `isLinkedWorktree` / `hasCommit` are camelCase via alias_generator.
# ---------------------------------------------------------------------------

_NOT_A_REPO = dict(stdout="", exit_code=128)

ANSWERS = [
    pytest.param("branch", dict(stdout="feat/my-feature"), "branch", "feat/my-feature", id="branch"),
    pytest.param("branch", dict(stdout=""), "branch", None, id="branch-detached"),
    pytest.param("is-init", dict(stdout="true"), "isInit", True, id="is-init"),
    pytest.param("is-init", _NOT_A_REPO, "isInit", False, id="is-init-not-a-repo"),
    pytest.param(
        "is-linked-worktree", dict(stdout=".git/worktrees/feat-branch"), "isLinkedWorktree", True, id="linked-worktree"
    ),
    pytest.param("is-linked-worktree", dict(stdout=".git"), "isLinkedWorktree", False, id="main-worktree"),
    pytest.param("has-commit", dict(stdout="abc1234"), "hasCommit", True, id="has-commit"),
    pytest.param("has-commit", _NOT_A_REPO, "hasCommit", False, id="has-commit-empty-or-not-a-repo"),
    # Names from `diff --name-only @{u}..HEAD` come back as the files list.
    pytest.param(
        "unpushed-files", dict(stdout="a.txt\nsub/b.txt"), "files", ["a.txt", "sub/b.txt"], id="unpushed-files"
    ),
    # No upstream (`@{u}` unresolvable) is 'nothing unpushed', not an error.
    pytest.param("unpushed-files", _NOT_A_REPO, "files", [], id="unpushed-files-no-upstream"),
    pytest.param("unpushed-commits", _NOT_A_REPO, "commits", [], id="unpushed-commits-no-upstream"),
]


@pytest.mark.parametrize("sub, answer, key, expected", ANSWERS)
async def test_dispatch_answers(sub, answer, key, expected):
    result = await make_repo([make_cmd(**answer)]).dispatch(sub)
    assert result.status == "SUCCESS"
    value = result.data[key]
    assert value == expected and type(value) is type(expected)


# ---------------------------------------------------------------------------
# dispatch("discard-file") / "stage-file" / "unstage-file" / "init" — writes (POST only)
# ---------------------------------------------------------------------------

WRITES = [
    # Modified file → git restore --staged --worktree.
    pytest.param("discard-file", {"file": "a.txt", "status": "M"}, id="discard-modified"),
    # Untracked file (status ?) → git clean.
    pytest.param("discard-file", {"file": "new.txt", "status": "?"}, id="discard-untracked"),
    pytest.param("stage-file", {"file": "a.txt"}, id="stage"),
    pytest.param("unstage-file", {"file": "a.txt"}, id="unstage"),
]


@pytest.mark.parametrize("sub, params", WRITES)
async def test_dispatch_write_succeeds(sub, params):
    result = await make_repo([make_cmd("")]).dispatch(sub, params, method="POST")
    assert result.status == "SUCCESS"
    assert result.data["ok"] is True


FAILED_WRITES = [
    pytest.param(
        "discard-file",
        {"file": "a.txt", "status": "M"},
        [dict(stdout="", exit_code=1, stderr="fatal: bad path")],
        "fatal: bad path",
        id="discard",
    ),
    pytest.param(
        "init",
        None,
        [_NOT_A_REPO, dict(stdout="", exit_code=1, stderr="fatal: cannot init")],
        "fatal: cannot init",
        id="init",
    ),
]


@pytest.mark.parametrize("sub, params, answers, stderr", FAILED_WRITES)
async def test_dispatch_write_failure_surfaces_stderr(sub, params, answers, stderr):
    """Non-zero rc → ok=False with the git stderr in the message."""
    result = await make_repo([make_cmd(**a) for a in answers]).dispatch(sub, params, method="POST")
    assert result.status == "SUCCESS"
    assert result.data["ok"] is False
    assert stderr in result.data["message"]


async def test_dispatch_discard_all_reverts_then_cleans(tmp_path):
    """Real git: tracked edits, a deletion, a staged new file and an untracked folder all go; ignored stays."""
    import subprocess

    from tests.unit.conftest import LocalNode

    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.email", "t@local.test")
    git("config", "user.name", "t")
    (tmp_path / "kept.txt").write_text("v1")
    (tmp_path / "gone.txt").write_text("v1")
    (tmp_path / ".gitignore").write_text("ignored.txt\n")
    git("add", "-A")
    git("commit", "-qm", "init")
    (tmp_path / "kept.txt").write_text("v2")
    (tmp_path / "gone.txt").unlink()
    (tmp_path / "staged.txt").write_text("new")
    git("add", "staged.txt")
    (tmp_path / "new_dir").mkdir()
    (tmp_path / "new_dir" / "a.txt").write_text("new")
    (tmp_path / "ignored.txt").write_text("mine")

    repo = GitRepo(str(tmp_path), LocalNode())
    result = await repo.dispatch("discard-all", {}, method="POST")

    assert result.data["ok"] is True, result.data
    assert (tmp_path / "kept.txt").read_text() == "v1"
    assert (tmp_path / "gone.txt").read_text() == "v1"
    assert not (tmp_path / "staged.txt").exists()
    assert not (tmp_path / "new_dir").exists()
    assert (tmp_path / "ignored.txt").read_text() == "mine"


REFUSED = [
    pytest.param("discard-file", {"file": "a.txt", "status": "M"}, "GET", 405, id="discard-requires-post"),
    pytest.param("discard-file", {"status": "M"}, "POST", 400, id="discard-missing-file"),
    pytest.param("discard-all", {}, "GET", 405, id="discard-all-requires-post"),
    pytest.param("stage-file", {"file": "a.txt"}, "GET", 405, id="stage-requires-post"),
    pytest.param("init", None, "GET", 405, id="init-requires-post"),
]


@pytest.mark.parametrize("sub, params, method, status_code", REFUSED)
async def test_dispatch_refuses(sub, params, method, status_code):
    result = await make_repo([]).dispatch(sub, params, method=method)
    assert result.status == "FAIL"
    assert result.status_code == status_code


# ---------------------------------------------------------------------------
# dispatch("unpushed-commits")
# ---------------------------------------------------------------------------


async def test_dispatch_unpushed_commits():
    """`log @{u}..HEAD` lines come back as commits, newest first, one-liner as message."""
    responses = [
        make_cmd(
            "aaa\x1fAda\x1f2026-09-28T10:00:00+00:00\x1fSecond change\n"
            "bbb\x1fAda\x1f2026-09-27T10:00:00+00:00\x1fFirst change"
        )
    ]
    result = await make_repo(responses).dispatch("unpushed-commits")
    assert result.status == "SUCCESS"
    assert [(c["hash"], c["message"]) for c in result.data["commits"]] == [
        ("aaa", "Second change"),
        ("bbb", "First change"),
    ]


# ---------------------------------------------------------------------------
# dispatch(unknown)
# ---------------------------------------------------------------------------


async def test_dispatch_unknown_sub():
    result = await make_repo([]).dispatch("nonexistent")
    assert result.status == "FAIL"
    assert "nonexistent" in result.message
