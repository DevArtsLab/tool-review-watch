import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from review_watch.reviewfix import (
    Attestation,
    GateError,
    _unhide_session,
    attestation_matches,
    diff_payload,
    inspect_repo,
    parse_verdict,
    read_attestation,
    run_gate,
    sync_default,
    write_attestation,
)


def _build_hook() -> Path:
    import tempfile

    out = Path(tempfile.mkdtemp()) / "pre-push"
    build = Path(__file__).parent.parent / "scripts" / "build_hook.py"
    r = subprocess.run([sys.executable, str(build)], check=True, capture_output=True, text=True)
    out.write_text(r.stdout)
    return out


HOOK = _build_hook()
DUMMY_GHP = "ghp_" + "abcdefghijklmnopqrstuvwxyz"
DUMMY_SECRET_CONTENT = 'token = "' + DUMMY_GHP + '"\n'


def git(repo: Path, *args: str) -> str:
    r = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return r.stdout.strip()


def commit(repo: Path, name: str, content: str, message: str) -> str:
    (repo / name).write_text(content)
    git(repo, "add", name)
    git(
        repo,
        "-c",
        "user.email=t@example.com",
        "-c",
        "user.name=t",
        "commit",
        "-m",
        message,
    )
    return git(repo, "rev-parse", "HEAD")


def configure(r: Path) -> None:
    git(r, "config", "user.email", "t@example.com")
    git(r, "config", "user.name", "t")
    empty_hooks = r / ".empty-hooks"
    empty_hooks.mkdir(exist_ok=True)
    git(r, "config", "core.hooksPath", str(empty_hooks))


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    bare = tmp_path / "origin.git"
    git(tmp_path, "init", "--bare", "-b", "main", str(bare))
    seed = tmp_path / "seed"
    subprocess.run(["git", "clone", str(bare), str(seed)], check=True, capture_output=True)
    configure(seed)
    commit(seed, "base.txt", "base\n", "base")
    git(seed, "push", "origin", "main")
    r = tmp_path / "repo"
    subprocess.run(["git", "clone", str(bare), str(r)], check=True, capture_output=True)
    configure(r)
    git(r, "checkout", "-b", "feat/work")
    commit(r, "feat.txt", "feature\n", "feat")
    return r


def advance_origin_main(repo: Path, tmp_path: Path, name: str, fetch: bool = True) -> None:
    other = tmp_path / name
    origin = git(repo, "remote", "get-url", "origin")
    subprocess.run(["git", "clone", origin, str(other)], check=True, capture_output=True)
    configure(other)
    commit(other, f"{name}.txt", "main move\n", "main move")
    git(other, "push", "origin", "main")
    if fetch:
        git(repo, "fetch", "origin", "main")


class FakeBridge:
    def __init__(self, replies, die=False):
        self.replies = replies
        self.die = die
        self.kwargs = None
        self.session_started = False
        self.session_id = f"fake-{id(self):x}"
        self.alive = True

    def new_session(self):
        self.session_started = True

    def prompt(self, text, timeout=0):
        assert self.replies, "unexpected extra prompt"
        reply = self.replies.pop(0)
        if self.die:
            self.alive = False
        return reply

    def close(self):
        pass


def fake_factory(replies, made, die_agent_types=()):
    def factory(cwd, **kw):
        bridge = FakeBridge(replies, die=kw.get("agent_type") in die_agent_types)
        made.append((kw, bridge))
        return bridge

    return factory


CLEAN = 'reviewed everything\n```json\n{"verdict": "clean", "findings": []}\n```\n'
FINDINGS = (
    'found issues\n```json\n{"verdict": "findings", '
    '"findings": [{"severity": "high", "file": "feat.txt", "summary": "bad"}]}\n```\n'
)
FIXED = 'fixed\n```json\n{"fixed": 1, "skipped": 0, "verification": "ok", "committed": true}\n```\n'


class TestParseVerdict:
    def test_clean(self):
        assert parse_verdict(CLEAN) == {"verdict": "clean", "findings": []}

    def test_findings(self):
        data = parse_verdict(FINDINGS)
        assert data["verdict"] == "findings"
        assert data["findings"][0]["file"] == "feat.txt"

    def test_uses_last_block(self):
        text = '```json\n{"verdict": "findings", "findings": []}\n```\nnoise\n' + CLEAN
        assert parse_verdict(text)["verdict"] == "clean"

    def test_no_block(self):
        with pytest.raises(GateError, match="no fenced json"):
            parse_verdict("no json here")

    def test_invalid_json(self):
        with pytest.raises(GateError, match="not valid json"):
            parse_verdict("```json\n{oops}\n```")

    def test_bad_verdict_value(self):
        with pytest.raises(GateError, match="unexpected verdict"):
            parse_verdict('```json\n{"verdict": "maybe", "findings": []}\n```')

    def test_findings_not_list(self):
        with pytest.raises(GateError, match="not a list"):
            parse_verdict('```json\n{"verdict": "clean", "findings": {}}\n```')


class TestAttestation:
    def att(self, head="h", base="b"):
        return Attestation(
            head=head,
            base=base,
            diff_sha256="d",
            verdict="clean",
            rounds=1,
            synced=True,
            valid_for_push=True,
            timestamp="t",
            run_dir="r",
            sessions={},
        )

    def test_roundtrip(self, tmp_path):
        write_attestation(tmp_path, self.att())
        data = read_attestation(tmp_path)
        assert data["head"] == "h"
        assert data["verdict"] == "clean"

    def test_read_missing(self, tmp_path):
        assert read_attestation(tmp_path) is None

    def test_read_corrupt(self, tmp_path):
        store = tmp_path / "review-fix"
        store.mkdir()
        (store / "attestation.json").write_text("{nope")
        assert read_attestation(tmp_path) is None

    def test_matches_happy(self):
        ok, reason = attestation_matches(self.att().__dict__, "h", "b")
        assert ok and not reason

    def test_matches_none(self):
        ok, reason = attestation_matches(None, "h", "b")
        assert not ok and "no review-fix" in reason

    def test_matches_head_moved(self):
        ok, reason = attestation_matches(self.att().__dict__, "other", "b")
        assert not ok and "commits changed" in reason

    def test_matches_base_moved(self):
        ok, reason = attestation_matches(self.att().__dict__, "h", "moved")
        assert not ok and "default branch moved" in reason

    def test_matches_unclean(self):
        bad = self.att().__dict__ | {"verdict": "findings"}
        ok, reason = attestation_matches(bad, "h", "b")
        assert not ok and "did not finish clean" in reason


class TestGitState:
    def test_inspect(self, repo):
        state = inspect_repo(repo)
        assert state.branch == "feat/work"
        assert state.default == "main"
        assert state.behind == 0
        assert not state.dirty

    def test_dirty_detection(self, repo):
        (repo / "feat.txt").write_text("changed\n")
        assert inspect_repo(repo).dirty

    def test_untracked_is_not_dirty(self, repo):
        (repo / "scratch.txt").write_text("new\n")
        state = inspect_repo(repo)
        assert not state.dirty
        assert state.untracked == 1

    def test_detached_rejected(self, repo):
        git(repo, "checkout", "--detach", "HEAD")
        with pytest.raises(GateError, match="detached"):
            inspect_repo(repo)

    def test_sync_noop_when_up_to_date(self, repo):
        state = sync_default(inspect_repo(repo))
        assert state.synced

    def test_sync_skips_dirty_tree(self, repo, tmp_path):
        advance_origin_main(repo, tmp_path, "other")
        (repo / "feat.txt").write_text("dirty\n")
        state = sync_default(inspect_repo(repo))
        assert state.behind == 1
        assert not state.synced

    def test_sync_merges_when_behind_and_clean(self, repo, tmp_path):
        advance_origin_main(repo, tmp_path, "other")
        state = inspect_repo(repo)
        assert state.behind == 1
        merged = sync_default(state)
        assert merged.synced
        assert merged.behind == 0
        assert (repo / "other.txt").exists()
        assert (repo / "feat.txt").exists()

    def test_sync_fetches_before_measuring_behind(self, repo, tmp_path):
        advance_origin_main(repo, tmp_path, "other", fetch=False)
        state = inspect_repo(repo)
        assert state.behind == 0
        merged = sync_default(state)
        assert merged.synced
        assert merged.behind == 0
        assert (repo / "other.txt").exists()

    def test_diff_payload_committed(self, repo):
        state = inspect_repo(repo)
        payload, digest = diff_payload(state)
        assert "feature" in payload
        assert len(digest) == 64

    def test_diff_payload_includes_working_tree(self, repo):
        (repo / "feat.txt").write_text("uncommitted\n")
        state = inspect_repo(repo)
        payload, _ = diff_payload(state)
        assert "uncommitted" in payload


class TestRunGate:
    @pytest.fixture(autouse=True)
    def _no_unhide(self, monkeypatch):
        monkeypatch.setattr(
            "review_watch.reviewfix._unhide_session", lambda *a, **k: None
        )

    def test_empty_diff_exits_early(self, repo):
        git(repo, "checkout", "main")
        git(repo, "checkout", "-b", "feat/empty")
        assert run_gate(repo) == 0

    def test_clean_first_round(self, repo):
        made = []
        rc = run_gate(repo, bridge_factory=fake_factory([CLEAN], made))
        assert rc == 0
        att = read_attestation(inspect_repo(repo).git_dir)
        assert att["verdict"] == "clean"
        assert att["rounds"] == 1
        assert att["valid_for_push"]
        assert made[0][0]["agent_type"] == "review"
        assert made[0][0]["permission_mode"] == "readonly"

    def test_dirty_tree_is_not_push_valid(self, repo):
        (repo / "feat.txt").write_text("uncommitted\n")
        rc = run_gate(repo, bridge_factory=fake_factory([CLEAN], []))
        assert rc == 0
        att = read_attestation(inspect_repo(repo).git_dir)
        assert att["verdict"] == "clean"
        assert not att["valid_for_push"]

    def test_untracked_tree_stays_push_valid(self, repo):
        (repo / "helper.txt").write_text("untracked\n")
        rc = run_gate(repo, bridge_factory=fake_factory([CLEAN], []))
        assert rc == 0
        att = read_attestation(inspect_repo(repo).git_dir)
        assert att["verdict"] == "clean"
        assert att["valid_for_push"]

    def test_findings_then_clean(self, repo):
        made = []
        replies = [FINDINGS, FIXED, CLEAN]
        rc = run_gate(repo, bridge_factory=fake_factory(replies, made))
        assert rc == 0
        att = read_attestation(inspect_repo(repo).git_dir)
        assert att["rounds"] == 2
        assert made[1][0].get("agent_type") is None
        assert made[1][0]["permission_mode"] == "auto"
        assert not replies

    def test_escalates_at_cap(self, repo):
        made = []
        replies = [FINDINGS, FIXED, FINDINGS, FIXED, FINDINGS]
        rc = run_gate(
            repo,
            max_rounds=3,
            bridge_factory=fake_factory(replies, made),
            escalate=False,
        )
        assert rc == 1
        assert read_attestation(inspect_repo(repo).git_dir) is None

    def test_escalation_round_converges(self, repo):
        made = []
        replies = [FINDINGS, FIXED, FINDINGS, FIXED, FINDINGS, FIXED, CLEAN]
        rc = run_gate(
            repo,
            max_rounds=3,
            bridge_factory=fake_factory(replies, made),
        )
        assert rc == 0
        assert read_attestation(inspect_repo(repo).git_dir) is not None

    def test_escalation_still_fails_when_review_finds_more(self, repo):
        made = []
        replies = [FINDINGS, FIXED, FINDINGS, FIXED, FINDINGS, FIXED, FINDINGS]
        rc = run_gate(
            repo,
            max_rounds=3,
            bridge_factory=fake_factory(replies, made),
        )
        assert rc == 1
        assert read_attestation(inspect_repo(repo).git_dir) is None

    def test_dry_run_spawns_nothing(self, repo):
        made = []
        assert run_gate(repo, dry_run=True, bridge_factory=fake_factory([], made)) == 0
        assert not made

    def test_dry_run_does_not_merge_default(self, repo, tmp_path):
        advance_origin_main(repo, tmp_path, "other")
        assert inspect_repo(repo).behind == 1
        assert run_gate(repo, dry_run=True, bridge_factory=fake_factory([], [])) == 0
        assert inspect_repo(repo).behind == 1
        assert not (repo / "other.txt").exists()

    def test_default_branch_rejected(self, repo):
        git(repo, "checkout", "main")
        with pytest.raises(GateError, match="default branch"):
            run_gate(repo)

    def test_sessions_json_emitted(self, repo):
        made = []
        rc = run_gate(repo, bridge_factory=fake_factory([CLEAN], made))
        assert rc == 0
        att = read_attestation(inspect_repo(repo).git_dir)
        on_disk = json.loads((Path(att["run_dir"]) / "sessions.json").read_text())
        assert on_disk == {"review": [made[0][1].session_id], "fix": []}
        assert att["sessions"] == on_disk

    def test_sessions_recorded_across_rounds(self, repo):
        made = []
        replies = [FINDINGS, FIXED, CLEAN]
        rc = run_gate(repo, bridge_factory=fake_factory(replies, made))
        assert rc == 0
        att = read_attestation(inspect_repo(repo).git_dir)
        assert att["sessions"] == {
            "review": [made[0][1].session_id],
            "fix": [made[1][1].session_id],
        }

    def test_sessions_json_written_when_not_clean(self, repo):
        made = []
        replies = [FINDINGS, FIXED, FINDINGS, FIXED, FINDINGS]
        rc = run_gate(
            repo,
            max_rounds=3,
            bridge_factory=fake_factory(replies, made),
            escalate=False,
        )
        assert rc == 1
        runs = list((inspect_repo(repo).git_dir / "review-fix" / "runs").iterdir())
        assert len(runs) == 1
        on_disk = json.loads((runs[0] / "sessions.json").read_text())
        assert on_disk["review"] == [made[0][1].session_id]
        assert on_disk["fix"] == [made[1][1].session_id]

    def test_stale_hook_artifact_rebuilt(self, repo, tmp_path, monkeypatch):
        monkeypatch.setattr(
            "review_watch.reviewfix._checkout_is_released", lambda *a, **k: True
        )
        (tmp_path / ".workspace.json").write_text("{}")
        artifact = tmp_path / "scripts" / "githooks" / "pre-push"
        artifact.parent.mkdir(parents=True)
        artifact.write_text("stale artifact\n")
        assert run_gate(repo, dry_run=True, bridge_factory=fake_factory([], [])) == 0
        assert artifact.read_text() == HOOK.read_text()

    def test_dead_review_bridge_respawns_next_round(self, repo):
        made = []
        replies = [FINDINGS, FIXED, FINDINGS]
        rc = run_gate(
            repo,
            max_rounds=2,
            bridge_factory=fake_factory(replies, made, die_agent_types=("review",)),
            escalate=False,
        )
        assert rc == 1
        runs = list((inspect_repo(repo).git_dir / "review-fix" / "runs").iterdir())
        on_disk = json.loads((runs[0] / "sessions.json").read_text())
        assert on_disk["review"] == [made[0][1].session_id, made[2][1].session_id]
        assert on_disk["fix"] == [made[1][1].session_id]

    def test_scan_payload_excludes_pushed_commits(self, repo):
        mac_path = "/" + "Users" + "/somebody/x"
        commit(repo, "leak.txt", "see " + mac_path + "\n", "old leak")
        git(repo, "push", "origin", "feat/work")
        commit(repo, "ok.txt", "fine\n", "ok")
        rc = run_gate(repo, bridge_factory=fake_factory([CLEAN], []))
        assert rc == 0


def run_hook(repo: Path, stdin_text: str):
    return subprocess.run(
        [sys.executable, str(HOOK)],
        input=stdin_text,
        capture_output=True,
        text=True,
        cwd=repo,
    )


def arm_at(repo: Path, head: str, base: str) -> None:
    git_dir = Path(git(repo, "rev-parse", "--git-dir"))
    if not git_dir.is_absolute():
        git_dir = repo / git_dir
    write_attestation(
        git_dir,
        Attestation(
            head=head,
            base=base,
            diff_sha256="d",
            verdict="clean",
            rounds=1,
            synced=True,
            valid_for_push=True,
            timestamp="t",
            run_dir="r",
            sessions={},
        ),
    )


@pytest.fixture
def init_fetch_repo(tmp_path: Path) -> Path:
    """git init + remote add + fetch: no refs/remotes/origin/HEAD, default is 'trunk'."""
    bare = tmp_path / "origin.git"
    git(tmp_path, "init", "--bare", "-b", "trunk", str(bare))
    seed = tmp_path / "seed"
    subprocess.run(["git", "clone", str(bare), str(seed)], check=True, capture_output=True)
    configure(seed)
    commit(seed, "base.txt", "base\n", "base")
    git(seed, "push", "origin", "trunk")
    r = tmp_path / "repo"
    git(tmp_path, "init", "-b", "trunk", str(r))
    configure(r)
    git(r, "remote", "add", "origin", str(bare))
    git(r, "fetch", "origin")
    git(r, "checkout", "-b", "feat/work", "origin/trunk")
    commit(r, "feat.txt", "feature\n", "feat")
    return r


class TestPrePushHook:
    def push_line(self, repo: Path, branch="feat/work", sha=None) -> str:
        sha = sha or git(repo, "rev-parse", branch)
        return f"refs/heads/{branch} {sha} refs/heads/{branch} {'0' * 40}\n"

    def arm(self, repo: Path):
        state = inspect_repo(repo)
        write_attestation(
            state.git_dir,
            Attestation(
                head=state.head,
                base=state.base,
                diff_sha256="d",
                verdict="clean",
                rounds=1,
                synced=True,
                valid_for_push=True,
                timestamp="t",
                run_dir="r",
                sessions={},
            ),
        )

    def test_allows_armed_push(self, repo):
        self.arm(repo)
        r = run_hook(repo, self.push_line(repo))
        assert r.returncode == 0, r.stderr

    def test_blocks_missing_attestation(self, repo):
        r = run_hook(repo, self.push_line(repo))
        assert r.returncode == 1
        assert "no review-fix attestation" in r.stderr

    def test_blocks_head_refspec_push(self, repo):
        sha = git(repo, "rev-parse", "feat/work")
        r = run_hook(repo, f"HEAD {sha} refs/heads/feat/work {'0' * 40}\n")
        assert r.returncode == 1
        assert "no review-fix attestation" in r.stderr

    def test_allows_armed_head_refspec_push(self, repo):
        self.arm(repo)
        sha = git(repo, "rev-parse", "feat/work")
        r = run_hook(repo, f"HEAD {sha} refs/heads/feat/work {'0' * 40}\n")
        assert r.returncode == 0, r.stderr

    def test_blocks_new_commits(self, repo):
        self.arm(repo)
        commit(repo, "more.txt", "more\n", "more work")
        r = run_hook(repo, self.push_line(repo))
        assert r.returncode == 1
        assert "commits changed" in r.stderr

    def test_blocks_moved_default(self, repo, tmp_path):
        self.arm(repo)
        advance_origin_main(repo, tmp_path, "other")
        r = run_hook(repo, self.push_line(repo))
        assert r.returncode == 1
        assert "moved since" in r.stderr

    def test_skips_default_branch_push(self, repo):
        sha = git(repo, "rev-parse", "main")
        r = run_hook(repo, f"refs/heads/main {sha} refs/heads/main {'0' * 40}\n")
        assert r.returncode == 0, r.stderr

    def test_skips_deletion(self, repo):
        r = run_hook(repo, f"refs/heads/feat/work {'0' * 40} refs/heads/feat/work abc\n")
        assert r.returncode == 0, r.stderr

    def test_tag_of_merged_commit_skips_gate(self, repo):
        sha = git(repo, "rev-parse", "main")
        r = run_hook(repo, f"refs/tags/v1 {sha} refs/tags/v1 {'0' * 40}\n")
        assert r.returncode == 0, r.stderr

    def test_tag_of_unmerged_commit_needs_attestation(self, repo):
        sha = git(repo, "rev-parse", "feat/work")
        r = run_hook(repo, f"refs/tags/v1 {sha} refs/tags/v1 {'0' * 40}\n")
        assert r.returncode == 1
        assert "attestation" in r.stderr

    def test_tag_of_unmerged_commit_allowed_when_armed(self, repo):
        sha = git(repo, "rev-parse", "feat/work")
        arm_at(repo, sha, git(repo, "rev-parse", "origin/main"))
        r = run_hook(repo, f"refs/tags/v1 {sha} refs/tags/v1 {'0' * 40}\n")
        assert r.returncode == 0, r.stderr

    def test_tag_of_earlier_reviewed_commit_allowed(self, repo):
        older = git(repo, "rev-parse", "feat/work")
        commit(repo, "more.txt", "more\n", "more work")
        self.arm(repo)
        r = run_hook(repo, f"refs/tags/v-old {older} refs/tags/v-old {'0' * 40}\n")
        assert r.returncode == 0, r.stderr

    def test_tag_of_unreviewed_commit_blocked(self, repo):
        self.arm(repo)
        newer = commit(repo, "more.txt", "more\n", "more work")
        r = run_hook(repo, f"refs/tags/v-new {newer} refs/tags/v-new {'0' * 40}\n")
        assert r.returncode == 1
        assert "commits changed" in r.stderr

    def test_remote_head_missing_uses_single_tracked_branch(self, init_fetch_repo):
        repo = init_fetch_repo
        sha = git(repo, "rev-parse", "feat/work")
        base = git(repo, "rev-parse", "origin/trunk")
        arm_at(repo, sha, base)
        r = run_hook(
            repo, f"refs/heads/feat/work {sha} refs/heads/feat/work {'0' * 40}\n"
        )
        assert r.returncode == 0, r.stderr

    def test_sparse_fetch_does_not_anchor_default(self, tmp_path):
        bare = tmp_path / "origin.git"
        git(tmp_path, "init", "--bare", "-b", "main", str(bare))
        seed = tmp_path / "seed"
        subprocess.run(["git", "clone", str(bare), str(seed)], check=True, capture_output=True)
        configure(seed)
        commit(seed, "base.txt", "base\n", "base")
        git(seed, "push", "origin", "main")
        git(seed, "checkout", "-b", "feat/x")
        commit(seed, "feat.txt", "feat\n", "feat")
        git(seed, "push", "origin", "feat/x")

        r = tmp_path / "repo"
        git(tmp_path, "init", str(r))
        configure(r)
        git(r, "remote", "add", "origin", str(bare))
        git(r, "fetch", "origin", "refs/heads/feat/x:refs/remotes/origin/feat/x")
        git(r, "checkout", "-b", "feat/x", "origin/feat/x")
        commit(r, "more.txt", "more\n", "more")
        sha = git(r, "rev-parse", "HEAD")
        res = run_hook(r, f"refs/heads/feat/x {sha} refs/heads/feat/x {'0' * 40}\n")
        assert res.returncode == 1
        assert "default branch" in res.stderr

    def test_local_default_fallback(self, repo):
        git(repo, "update-ref", "-d", "refs/remotes/origin/HEAD")
        git(repo, "update-ref", "-d", "refs/remotes/origin/main")
        sha = git(repo, "rev-parse", "feat/work")
        arm_at(repo, sha, git(repo, "rev-parse", "refs/heads/main"))
        r = run_hook(repo, self.push_line(repo))
        assert r.returncode == 0, r.stderr

    def test_no_default_branch_reports_remediation(self, repo):
        git(repo, "update-ref", "-d", "refs/remotes/origin/HEAD")
        git(repo, "update-ref", "-d", "refs/remotes/origin/main")
        git(repo, "branch", "-D", "main")
        r = run_hook(repo, self.push_line(repo))
        assert r.returncode == 1
        assert "git remote set-head" in r.stderr

    def test_chains_repo_hook(self, repo, tmp_path):
        marker = tmp_path / "chained-ran"
        hook = repo / ".git" / "hooks" / "pre-push"
        hook.write_text(
            "#!/bin/sh\ncat >/dev/null\ntouch " + str(marker) + "\nexit 0\n"
        )
        hook.chmod(0o755)
        self_arm(repo)
        r = run_hook(repo, self.push_line(repo))
        assert r.returncode == 0, r.stderr
        assert marker.exists()

    def test_chained_hook_failure_propagates(self, repo):
        hook = repo / ".git" / "hooks" / "pre-push"
        hook.write_text("#!/bin/sh\ncat >/dev/null\nexit 7\n")
        hook.chmod(0o755)
        self_arm(repo)
        r = run_hook(repo, self.push_line(repo))
        assert r.returncode == 7


class TestVerdictValidation:
    def test_malformed_findings_dropped(self):
        findings = [
            {"severity": "critical", "file": "a", "summary": "x"},
            {"severity": "high", "file": "a.py", "summary": "real"},
            "junk",
            {"severity": "high", "file": "", "summary": "x"},
        ]
        import json as j

        reply = "```json\n" + j.dumps({"verdict": "findings", "findings": findings}) + "\n```"
        result = parse_verdict(reply)
        assert result["findings"] == [{"severity": "high", "file": "a.py", "summary": "real"}]

    def test_findings_capped(self):
        findings = [{"severity": "low", "file": "f", "summary": "s"}] * 100
        import json as j

        reply = "```json\n" + j.dumps({"verdict": "findings", "findings": findings}) + "\n```"
        assert len(parse_verdict(reply)["findings"]) == 50

    def test_fields_truncated(self):
        findings = [{"severity": "low", "file": "f" * 400, "summary": "s" * 600}]
        import json as j

        reply = "```json\n" + j.dumps({"verdict": "findings", "findings": findings}) + "\n```"
        out = parse_verdict(reply)["findings"][0]
        assert len(out["file"]) == 300 and len(out["summary"]) == 500

    def test_extra_keys_stripped(self):
        findings = [{"severity": "low", "file": "f", "summary": "s", "run": "rm -rf /"}]
        import json as j

        reply = "```json\n" + j.dumps({"verdict": "findings", "findings": findings}) + "\n```"
        assert "run" not in parse_verdict(reply)["findings"][0]


class TestHistoryScan:
    def test_commit_then_delete_secret_blocks_wrapper(self, repo):
        commit(repo, "leak.txt", DUMMY_SECRET_CONTENT, "add leak")
        (repo / "leak.txt").unlink()
        git(repo, "rm", "-q", "leak.txt")
        git(
            repo, "-c", "user.email=t@example.com", "-c", "user.name=t",
            "commit", "-m", "remove leak",
        )
        with pytest.raises(GateError, match="content scan"):
            run_gate(repo, bridge_factory=lambda *a, **k: None)

    def test_commit_then_delete_secret_blocks_hook(self, repo):
        commit(repo, "leak.txt", DUMMY_SECRET_CONTENT, "add leak")
        (repo / "leak.txt").unlink()
        git(repo, "rm", "-q", "leak.txt")
        git(
            repo, "-c", "user.email=t@example.com", "-c", "user.name=t",
            "commit", "-m", "remove leak",
        )
        self_arm(repo)
        sha = git(repo, "rev-parse", "feat/work")
        r = run_hook(repo, f"refs/heads/feat/work {sha} refs/heads/feat/work {'0' * 40}\n")
        assert r.returncode == 1
        assert "content scan" in r.stderr

    def test_default_branch_push_scanned(self, repo):
        sha_c = commit(repo, "leak.txt", DUMMY_SECRET_CONTENT, "add leak")
        r = run_hook(repo, f"refs/heads/main {sha_c} refs/heads/main {'0' * 40}\n")
        assert r.returncode == 1
        assert "content scan" in r.stderr

    def test_scan_failure_fails_closed(self, repo):
        dead = "f" * 40
        r = run_hook(repo, f"refs/heads/feat/work {dead} refs/heads/feat/work {'0' * 40}\n")
        assert r.returncode == 1
        assert "not a commit" in r.stderr


class TestUnhideSession:
    def _sessions_db(self, tmp_path: Path) -> Path:
        db = tmp_path / "sessions.db"
        con = sqlite3.connect(db)
        con.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, hidden INTEGER)")
        con.commit()
        con.close()
        return db

    def _hidden(self, db: Path, session_id: str) -> int:
        con = sqlite3.connect(db)
        row = con.execute("SELECT hidden FROM sessions WHERE id=?", (session_id,)).fetchone()
        con.close()
        return row[0]

    def test_unhides_hidden_session(self, tmp_path):
        db = self._sessions_db(tmp_path)
        con = sqlite3.connect(db)
        con.execute("INSERT INTO sessions VALUES ('s1', 1)")
        con.commit()
        con.close()
        _unhide_session("s1", db=db)
        assert self._hidden(db, "s1") == 0

    def test_missing_row_warns_after_retries(self, tmp_path, caplog):
        db = self._sessions_db(tmp_path)
        with caplog.at_level("WARNING", logger="review-fix"):
            _unhide_session("absent", db=db)
        assert "not found" in caplog.text

    def test_unexpected_schema_warns(self, tmp_path, caplog):
        db = tmp_path / "sessions.db"
        con = sqlite3.connect(db)
        con.execute("CREATE TABLE sessions (id TEXT)")
        con.commit()
        con.close()
        with caplog.at_level("WARNING", logger="review-fix"):
            _unhide_session("s1", db=db)
        assert "schema is unexpected" in caplog.text


def self_arm(repo: Path):
    state = inspect_repo(repo)
    write_attestation(
        state.git_dir,
        Attestation(
            head=state.head,
            base=state.base,
            diff_sha256="d",
            verdict="clean",
            rounds=1,
            synced=True,
            valid_for_push=True,
            timestamp="t",
            run_dir="r",
            sessions={},
        ),
    )
