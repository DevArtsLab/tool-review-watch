import json
import subprocess

import pytest

from review_watch.lessons import LESSONS_DIR, LessonsPublisher
from review_watch.state import State


@pytest.fixture(autouse=True)
def _no_shared_hooks(tmp_path, monkeypatch):
    hooks = tmp_path / "no-hooks"
    hooks.mkdir()
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "core.hooksPath")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", str(hooks))


def git(cwd, *args, check=True):
    return subprocess.run(
        ["git", "-C", str(cwd), *args], capture_output=True, text=True, check=check
    )


def out(cwd, *args):
    return git(cwd, *args).stdout.strip()


@pytest.fixture
def lessons_remote(tmp_path):
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", str(remote)], check=True, capture_output=True)
    seed = tmp_path / "seed"
    subprocess.run(["git", "init", "-b", "main", str(seed)], check=True, capture_output=True)
    git(seed, "config", "user.email", "t@t.t")
    git(seed, "config", "user.name", "t")
    (seed / LESSONS_DIR).mkdir(parents=True)
    (seed / LESSONS_DIR / "shell-git.md").write_text("# Shell\n")
    git(seed, "add", ".")
    git(seed, "commit", "-m", "init")
    git(seed, "remote", "add", "origin", str(remote))
    git(seed, "push", "-u", "origin", "main")
    git(remote, "symbolic-ref", "HEAD", "refs/heads/main")
    source = tmp_path / "agent-skills"
    subprocess.run(["git", "clone", str(remote), str(source)], check=True, capture_output=True)
    git(source, "config", "user.email", "t@t.t")
    git(source, "config", "user.name", "t")
    return remote, seed, source


def make_publisher(tmp_path, source, gate=None, retry_seconds=900):
    state = State(tmp_path / "data" / "state.json")
    return LessonsPublisher(
        source,
        tmp_path / "data",
        state,
        gate=gate or (lambda repo, model=None: 0),
        retry_seconds=retry_seconds,
    )


def write_attestation(repo):
    head = out(repo, "rev-parse", "HEAD")
    base = out(repo, "rev-parse", "origin/main")
    store = repo / ".git" / "review-fix"
    store.mkdir(parents=True, exist_ok=True)
    (store / "attestation.json").write_text(
        json.dumps(
            {
                "verdict": "clean",
                "valid_for_push": True,
                "head": head,
                "base": base,
            }
        )
    )


def passing_gate(repo, model=None):
    write_attestation(repo)
    return 0


def test_workspace_uses_dedicated_clone_and_rolling_branch(tmp_path, lessons_remote):
    _, _, source = lessons_remote
    publisher = make_publisher(tmp_path, source)
    cwd = publisher.workspace()
    assert cwd == publisher.clone
    assert cwd != source
    assert out(cwd, "branch", "--show-current") == "devin/review-lessons"
    assert out(source, "branch", "--show-current") == "main"


def test_commit_harvest_accepts_only_lessons_paths(tmp_path, lessons_remote):
    _, _, source = lessons_remote
    publisher = make_publisher(tmp_path, source)
    clone = publisher.workspace()
    lesson = clone / LESSONS_DIR / "shell-git.md"
    lesson.write_text("# Shell\n\n- rule. (o/r#9)\n")
    assert publisher.commit_harvest("o/r", 9)
    assert out(clone, "log", "-1", "--format=%s") == "docs: harvest review lessons (o/r#9)"

    (clone / "outside.txt").write_text("x")
    assert not publisher.commit_harvest("o/r", 10)
    assert not (clone / "outside.txt").exists()


def test_commit_harvest_discards_strays_and_commits_lessons(tmp_path, lessons_remote):
    _, _, source = lessons_remote
    publisher = make_publisher(tmp_path, source)
    clone = publisher.workspace()
    lesson = clone / LESSONS_DIR / "shell-git.md"
    lesson.write_text("# Shell\n\n- rule. (o/r#9)\n")
    (clone / "outside.txt").write_text("x")
    (clone / "skills").mkdir(exist_ok=True)
    (clone / "skills" / "stray.md").write_text("stray\n")
    assert publisher.commit_harvest("o/r", 9)
    assert not (clone / "outside.txt").exists()
    assert not (clone / "skills" / "stray.md").exists()
    assert out(clone, "diff", "--name-only", "HEAD~1", "HEAD") == (
        f"{LESSONS_DIR}/shell-git.md"
    )


def test_publish_commits_gates_and_pushes(tmp_path, lessons_remote):
    remote, _, source = lessons_remote
    publisher = make_publisher(tmp_path, source, gate=passing_gate)
    clone = publisher.workspace()
    lesson = clone / LESSONS_DIR / "shell-git.md"
    lesson.write_text("# Shell\n\n- rule. (o/r#9)\n")
    assert publisher.commit_harvest("o/r", 9)
    assert publisher.publish_pending(force=True)
    local = out(clone, "rev-parse", "HEAD")
    upstream = out(clone, "rev-parse", "refs/remotes/origin/devin/review-lessons")
    remote_tip = out(remote, "rev-parse", "refs/heads/devin/review-lessons")
    assert local == upstream == remote_tip


def test_publish_failure_backs_off(tmp_path, lessons_remote):
    _, _, source = lessons_remote
    calls = []

    def failing_gate(repo, model=None):
        calls.append(repo)
        return 1

    publisher = make_publisher(tmp_path, source, gate=failing_gate, retry_seconds=900)
    clone = publisher.workspace()
    lesson = clone / LESSONS_DIR / "shell-git.md"
    lesson.write_text("# Shell\n\n- rule. (o/r#9)\n")
    assert publisher.commit_harvest("o/r", 9)
    assert not publisher.publish_pending(force=True)
    assert not publisher.publish_pending()
    assert len(calls) == 1
    assert publisher.state.lessons_publish()["last_error"]


def test_publish_pending_noop_leaves_state_untouched(tmp_path, lessons_remote):
    _, _, source = lessons_remote
    publisher = make_publisher(tmp_path, source)
    publisher.workspace()
    state_file = tmp_path / "data" / "state.json"
    before = state_file.read_bytes() if state_file.exists() else b""
    assert not publisher.publish_pending(force=True)
    after = state_file.read_bytes() if state_file.exists() else b""
    assert before == after


def test_merged_squash_branch_is_recreated_from_main(tmp_path, lessons_remote):
    remote, seed, source = lessons_remote
    publisher = make_publisher(tmp_path, source, gate=passing_gate)
    clone = publisher.workspace()
    lesson = clone / LESSONS_DIR / "shell-git.md"
    content = "# Shell\n\n- rule. (o/r#9)\n"
    lesson.write_text(content)
    assert publisher.commit_harvest("o/r", 9)
    assert publisher.publish_pending(force=True)

    git(seed, "fetch", "origin", "main")
    git(seed, "checkout", "main")
    (seed / LESSONS_DIR / "shell-git.md").write_text(content)
    git(seed, "add", LESSONS_DIR + "/shell-git.md")
    git(seed, "commit", "-m", "squashed lessons")
    git(seed, "push", "origin", "main")
    git(seed, "push", "origin", "--delete", "devin/review-lessons")

    publisher.prepare()
    assert out(clone, "branch", "--show-current") == "devin/review-lessons"
    assert out(clone, "rev-parse", "HEAD") == out(clone, "rev-parse", "origin/main")
    assert not publisher._pending()
