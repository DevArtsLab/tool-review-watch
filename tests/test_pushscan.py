import subprocess
import sys
from pathlib import Path

import pytest

from review_watch.pushscan import (
    added_lines,
    forbidden_filename,
    load_scan_config,
    scan_diff,
    summarize,
)
from review_watch.reviewfix import Attestation, GateError, inspect_repo, run_gate, write_attestation


def _build_hook() -> Path:
    import tempfile

    out = Path(tempfile.mkdtemp()) / "pre-push"
    build = Path(__file__).parent.parent / "scripts" / "build_hook.py"
    r = subprocess.run([sys.executable, str(build)], check=True, capture_output=True, text=True)
    out.write_text(r.stdout)
    return out


HOOK = _build_hook()


def make_diff(path: str, added: list[str], removed: list[str] | None = None) -> str:
    lines = [f"diff --git a/{path} b/{path}", "--- a/" + path, "+++ b/" + path, "@@ -1 +1 @@"]
    for r in removed or []:
        lines.append("-" + r)
    for a in added:
        lines.append("+" + a)
    return "\n".join(lines) + "\n"


class TestSecretScan:
    def test_github_token_blocked(self):
        findings = scan_diff(make_diff("a.txt", ['token = "ghp_abcdefghijklmnopqrstuvwxyz"']))
        blockers, _ = summarize(findings)
        assert blockers and blockers[0].kind == "secret"

    def test_private_key_blocked(self):
        findings = scan_diff(make_diff("a.txt", ["-----BEGIN OPENSSH PRIVATE KEY-----"]))
        assert any(f.kind == "secret" and f.severity == "blocker" for f in findings)

    def test_removed_secret_not_flagged(self):
        removed = ['token = "ghp_abcdefghijklmnopqrstuvwxyz"']
        diff = make_diff("a.txt", ["clean = 1"], removed=removed)
        findings = scan_diff(diff)
        assert not [f for f in findings if f.kind == "secret"]

    def test_generic_assignment_blocked(self):
        findings = scan_diff(make_diff("a.txt", ['api_key = "realvalue12345"']))
        assert any(f.kind == "secret" for f in findings)

    def test_placeholder_assignment_allowed(self):
        for value in ("<your-key>", "YOUR_API_KEY", "example-key", "..."):
            findings = scan_diff(make_diff("a.txt", [f'api_key = "{value}"']))
            assert not [f for f in findings if f.kind == "secret"], value

    def test_clean_diff_passes(self):
        findings = scan_diff(make_diff("a.txt", ["x = 1", "print(x)"]))
        assert findings == []


class TestFileGate:
    @pytest.mark.parametrize(
        "name", [".env", ".env.local", "cert.pem", "id.key", ".DS_Store", "Thumbs.db"]
    )
    def test_forbidden(self, name):
        assert forbidden_filename(name)

    @pytest.mark.parametrize("name", [".env.example", ".env.sample", "main.py", "pem.txt"])
    def test_allowed(self, name):
        assert not forbidden_filename(name)

    def test_forbidden_file_in_diff_blocked(self):
        findings = scan_diff(make_diff("config/.env", ["x=1"]))
        assert any(f.kind == "forbidden-file" and f.severity == "blocker" for f in findings)


class TestIdentifiers:
    def test_absolute_path_blocks_by_default(self):
        diff = make_diff("a.md", ["see /Users/somebody/projects/x"])
        findings = scan_diff(diff)
        assert any(f.kind == "identifier" and f.severity == "blocker" for f in findings)

    def test_absolute_path_warns_when_explicitly_private(self):
        diff = make_diff("a.md", ["see /Users/somebody/projects/x"])
        findings = scan_diff(diff, {"public": False})
        assert any(f.kind == "identifier" and f.severity == "warning" for f in findings)

    def test_extra_block_pattern(self):
        diff = make_diff("a.md", ["internal.acme.example"])
        findings = scan_diff(diff, {"block_patterns": ["acme"]})
        assert any(f.severity == "blocker" and f.kind == "identifier" for f in findings)

    def test_extra_warn_pattern_escalates_by_default(self):
        diff = make_diff("a.md", ["internal.acme.example"])
        findings = scan_diff(diff, {"warn_patterns": ["acme"]})
        assert any(f.severity == "blocker" and f.kind == "identifier" for f in findings)

    def test_extra_warn_pattern_warns_when_explicitly_private(self):
        diff = make_diff("a.md", ["internal.acme.example"])
        findings = scan_diff(diff, {"warn_patterns": ["acme"], "public": False})
        assert any(f.severity == "warning" and f.kind == "identifier" for f in findings)


class TestHelpers:
    def test_added_lines_skips_headers(self):
        diff = make_diff("a.txt", ["real content"])
        assert added_lines(diff) == [("a.txt", "real content")]

    def test_load_config_missing(self, tmp_path, monkeypatch):
        monkeypatch.setattr(
            "review_watch.pushscan.central_config_path", lambda: tmp_path / "missing.json"
        )
        assert load_scan_config(tmp_path) == {}

    def test_load_config_from_git_dir(self, repo, monkeypatch, tmp_path):
        monkeypatch.setattr(
            "review_watch.pushscan.central_config_path", lambda: tmp_path / "missing.json"
        )
        git_dir = Path(git(repo, "rev-parse", "--git-dir"))
        if not git_dir.is_absolute():
            git_dir = repo / git_dir
        (git_dir / "review-scan.json").write_text('{"public": true, "block_patterns": ["acme"]}')
        config = load_scan_config(repo)
        assert config["public"] is True
        assert config["block_patterns"] == ["acme"]

    def test_central_merges_with_clone_config(self, repo, monkeypatch, tmp_path):
        central = tmp_path / "central.json"
        central.write_text('{"warn_patterns": ["labname"], "public": false}')
        monkeypatch.setattr("review_watch.pushscan.central_config_path", lambda: central)
        git_dir = Path(git(repo, "rev-parse", "--git-dir"))
        if not git_dir.is_absolute():
            git_dir = repo / git_dir
        (git_dir / "review-scan.json").write_text('{"public": true, "block_patterns": ["acme"]}')
        config = load_scan_config(repo)
        assert config["public"] is True
        assert config["block_patterns"] == ["acme"]
        assert config["warn_patterns"] == ["labname"]

    def test_no_worktree_config_clutter(self, repo, monkeypatch, tmp_path):
        monkeypatch.setattr(
            "review_watch.pushscan.central_config_path", lambda: tmp_path / "missing.json"
        )
        (repo / ".review-scan.json").write_text('{"public": true}')
        assert "public" not in load_scan_config(repo)


def git(repo: Path, *args: str) -> str:
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True)
    return r.stdout.strip()


def commit(repo: Path, name: str, content: str, message: str) -> str:
    (repo / name).write_text(content)
    git(repo, "add", name)
    git(repo, "-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-m", message)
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
    return r


class TestWrapperGate:
    def test_secret_in_diff_blocks_before_review(self, repo):
        commit(repo, "leak.txt", 'token = "ghp_abcdefghijklmnopqrstuvwxyz"\n', "leak")
        calls = []
        with pytest.raises(GateError, match="content scan"):
            run_gate(repo, bridge_factory=lambda *a, **k: calls.append(1))
        assert calls == []

    def test_clean_diff_proceeds_to_review(self, repo):
        commit(repo, "ok.txt", "fine\n", "ok")

        class FakeBridge:
            def __init__(self, *a, **k):
                pass

            def new_session(self):
                pass

            def prompt(self, text, timeout=0):
                return '```json\n{"verdict": "clean", "findings": []}\n```'

            def close(self):
                pass

        assert run_gate(repo, bridge_factory=lambda *a, **k: FakeBridge()) == 0


class TestHookScan:
    def push_line(self, repo: Path, branch="feat/work") -> str:
        sha = git(repo, "rev-parse", branch)
        return f"refs/heads/{branch} {sha} refs/heads/{branch} {'0' * 40}\n"

    def run_hook(self, repo: Path, stdin_text: str):
        return subprocess.run(
            [sys.executable, str(HOOK)], input=stdin_text, capture_output=True, text=True, cwd=repo
        )

    def arm(self, repo: Path):
        state = inspect_repo(repo)
        write_attestation(
            state.git_dir,
            Attestation(
                head=state.head, base=state.base, diff_sha256="d", verdict="clean",
                rounds=1, synced=True, valid_for_push=True, timestamp="t", run_dir="r",
            ),
        )

    def test_secret_blocks_even_when_armed(self, repo):
        commit(repo, "leak.txt", 'token = "ghp_abcdefghijklmnopqrstuvwxyz"\n', "leak")
        self.arm(repo)
        r = self.run_hook(repo, self.push_line(repo))
        assert r.returncode == 1
        assert "content scan" in r.stderr

    def test_clean_push_armed_passes_scan(self, repo):
        commit(repo, "ok.txt", "fine\n", "ok")
        self.arm(repo)
        r = self.run_hook(repo, self.push_line(repo))
        assert r.returncode == 0, r.stderr
