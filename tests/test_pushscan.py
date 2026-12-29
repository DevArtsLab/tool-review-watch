import os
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
        findings = scan_diff(make_diff("a.txt", [TOKEN_LINE]))
        blockers, _ = summarize(findings)
        assert blockers and blockers[0].kind == "secret"

    def test_private_key_blocked(self):
        findings = scan_diff(make_diff("a.txt", [PRIVKEY_LINE]))
        assert any(f.kind == "secret" and f.severity == "blocker" for f in findings)

    def test_removed_secret_not_flagged(self):
        removed = [TOKEN_LINE]
        diff = make_diff("a.txt", ["clean = 1"], removed=removed)
        findings = scan_diff(diff)
        assert not [f for f in findings if f.kind == "secret"]

    def test_generic_assignment_blocked(self):
        findings = scan_diff(make_diff("a.txt", [API_KEY_LINE]))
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
        "name",
        [
            ".env", ".envrc", ".env.local", ".env.production",
            "cert.pem", "id.key", ".DS_Store", "Thumbs.db",
        ],
    )
    def test_forbidden(self, name):
        assert forbidden_filename(name)

    @pytest.mark.parametrize("name", [".env.example", ".env.sample", "main.py", "pem.txt"])
    def test_allowed(self, name):
        assert not forbidden_filename(name)

    def test_forbidden_file_in_diff_blocked(self):
        findings = scan_diff(make_diff("config/.env", ["x=1"]))
        assert any(f.kind == "forbidden-file" and f.severity == "blocker" for f in findings)


MAC_USER_PATH = "/" + "Users" + "/somebody/projects/x"
LINUX_USER_PATH = "/" + "home" + "/somebody/projects/x"
GH_TOKEN = "ghp_" + "a" * 26
TOKEN_LINE = "token " + '= "' + GH_TOKEN + '"'
API_KEY_LINE = "api_key " + '= "realvalue12345"'
PRIVKEY_LINE = "-----BEGIN OPENSSH " + "PRIVATE KEY-----"


class TestIdentifiers:
    def test_absolute_path_blocks_by_default(self):
        diff = make_diff("a.md", ["see " + MAC_USER_PATH])
        findings = scan_diff(diff)
        assert any(f.kind == "identifier" and f.severity == "blocker" for f in findings)

    def test_linux_home_path_blocks(self):
        diff = make_diff("a.md", ["see " + LINUX_USER_PATH])
        findings = scan_diff(diff)
        assert any(f.kind == "identifier" and f.severity == "blocker" for f in findings)

    def test_absolute_path_warns_when_explicitly_private(self):
        diff = make_diff("a.md", ["see " + MAC_USER_PATH])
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

    def test_private_marked_files_skip_content_scan(self):
        diff = make_diff("tool.private", ["see " + MAC_USER_PATH])
        diff += make_diff("dir/tool.private.sh", [TOKEN_LINE])
        diff += make_diff("ok.md", ["see " + MAC_USER_PATH])
        findings = scan_diff(diff)
        assert [f.file for f in findings] == ["ok.md"]


class TestDiffParser:
    def test_combined_cc_hunk_scans_additions(self):
        diff = (
            "diff --cc merged.txt\n"
            "index 0000,1111..2222\n"
            "--- a/merged.txt\n"
            "+++ b/merged.txt\n"
            "@@@ -1,2 -1,2 +1,3 @@@\n"
            "  line1\n"
            f"++{TOKEN_LINE}\n"
            "  line2\n"
        )
        findings = scan_diff(diff)
        assert any(
            f.kind == "secret" and f.severity == "blocker" and f.file == "merged.txt"
            for f in findings
        )

    def test_combined_keyword_hunk_scans_additions(self):
        diff = (
            "diff --combined merged.txt\n"
            "index 0000,1111..2222\n"
            "--- a/merged.txt\n"
            "+++ b/merged.txt\n"
            "@@@ -1,2 -1,2 +1,3 @@@\n"
            "  line1\n"
            f"++{API_KEY_LINE}\n"
            "  line2\n"
        )
        findings = scan_diff(diff)
        assert any(f.kind == "secret" for f in findings)

    def test_quoted_paths_parsed(self):
        diff = (
            'diff --git "a/dir with space/config.env" "b/dir with space/config.env"\n'
            '--- "a/dir with space/config.env"\n'
            '+++ "b/dir with space/config.env"\n'
            "@@ -1 +1 @@\n"
            "+x = 1\n"
        )
        findings = scan_diff(diff)
        assert not findings
        assert added_lines(diff) == [("dir with space/config.env", "x = 1")]

    def test_quoted_forbidden_path_blocked(self):
        diff = (
            'diff --git "a/dir with space/.env" "b/dir with space/.env"\n'
            '--- "a/dir with space/.env"\n'
            '+++ "b/dir with space/.env"\n'
            "@@ -1 +1 @@\n"
            "+x = 1\n"
        )
        findings = scan_diff(diff)
        assert any(f.kind == "forbidden-file" for f in findings)

    def test_deleted_file_not_flagged(self):
        diff = (
            "diff --git a/config/.env b/config/.env\n"
            "deleted file mode 100644\n"
            "index 111..000\n"
            "--- a/config/.env\n"
            "+++ /dev/null\n"
            "@@ -1 +0,0 @@\n"
            "-SECRET=1\n"
        )
        findings = scan_diff(diff)
        assert not findings

    def test_binary_file_path_recorded(self):
        diff = (
            "diff --git a/cert.pem b/cert.pem\n"
            "index 000..111 100644\n"
            "Binary files a/cert.pem and b/cert.pem differ\n"
        )
        findings = scan_diff(diff)
        assert any(f.kind == "forbidden-file" and f.file == "cert.pem" for f in findings)

    def test_mode_only_change_path_recorded(self):
        diff = (
            "diff --git a/config/.env b/config/.env\n"
            "old mode 100644\n"
            "new mode 100755\n"
        )
        findings = scan_diff(diff)
        assert any(f.kind == "forbidden-file" and f.file == "config/.env" for f in findings)

    def test_rename_to_forbidden_name_blocked(self):
        diff = (
            "diff --git a/ok.txt b/config/.env\n"
            "similarity index 100%\n"
            "rename from ok.txt\n"
            "rename to config/.env\n"
        )
        findings = scan_diff(diff)
        assert any(
            f.kind == "forbidden-file" and f.severity == "blocker" for f in findings
        )

    def test_rename_away_from_forbidden_name_warns(self):
        diff = (
            "diff --git a/config/.env b/config/ok.txt\n"
            "similarity index 100%\n"
            "rename from config/.env\n"
            "rename to config/ok.txt\n"
        )
        findings = scan_diff(diff)
        blockers, warnings = summarize(findings)
        assert not blockers
        assert any(
            f.kind == "forbidden-file" and f.file == "config/ok.txt" for f in warnings
        )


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
        commit(repo, "leak.txt", f"{TOKEN_LINE}\n", "leak")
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
    def push_line(self, repo: Path, branch="feat/work", remote_sha=None) -> str:
        sha = git(repo, "rev-parse", branch)
        return f"refs/heads/{branch} {sha} refs/heads/{branch} {remote_sha or '0' * 40}\n"

    def run_hook(self, repo: Path, stdin_text: str, env=None):
        return subprocess.run(
            [sys.executable, str(HOOK)], input=stdin_text, capture_output=True, text=True,
            cwd=repo, env=env,
        )

    def arm(self, repo: Path):
        state = inspect_repo(repo)
        write_attestation(
            state.git_dir,
            Attestation(
                head=state.head, base=state.base, diff_sha256="d", verdict="clean",
                rounds=1, synced=True, valid_for_push=True, timestamp="t", run_dir="r",
                sessions={},
            ),
        )

    def test_secret_blocks_even_when_armed(self, repo):
        commit(repo, "leak.txt", f"{TOKEN_LINE}\n", "leak")
        self.arm(repo)
        r = self.run_hook(repo, self.push_line(repo))
        assert r.returncode == 1
        assert "content scan" in r.stderr

    def test_clean_push_armed_passes_scan(self, repo):
        commit(repo, "ok.txt", "fine\n", "ok")
        self.arm(repo)
        r = self.run_hook(repo, self.push_line(repo))
        assert r.returncode == 0, r.stderr

    def test_acp_bridge_push_skips_attestation(self, repo):
        commit(repo, "ok.txt", "fine\n", "ok")
        env = {**os.environ, "DEVIN_ACP_BRIDGE": "1"}
        r = self.run_hook(repo, self.push_line(repo), env=env)
        assert r.returncode == 0, r.stderr

    def test_acp_bridge_push_still_scans(self, repo):
        commit(repo, "leak.txt", f"{TOKEN_LINE}\n", "leak")
        env = {**os.environ, "DEVIN_ACP_BRIDGE": "1"}
        r = self.run_hook(repo, self.push_line(repo), env=env)
        assert r.returncode == 1
        assert "content scan" in r.stderr

    def test_already_pushed_content_out_of_scan_range(self, repo):
        leak_sha = commit(repo, "leak.txt", "see " + MAC_USER_PATH + "\n", "old leak")
        commit(repo, "ok.txt", "fine\n", "ok")
        self.arm(repo)
        r = self.run_hook(repo, self.push_line(repo, remote_sha=leak_sha))
        assert r.returncode == 0, r.stderr

    def test_agent_unlocked_skips_gate(self, repo, tmp_path):
        home = tmp_path / "home"
        (home / ".config" / repo.name / "agent-unlocked").mkdir(parents=True)
        commit(repo, "leak.txt", f"{TOKEN_LINE}\n", "leak")
        env = {**os.environ, "HOME": str(home)}
        r = self.run_hook(repo, self.push_line(repo), env=env)
        assert r.returncode == 0
        assert "agent-unlocked" in r.stderr

    def test_agent_gate_enforced_ignores_sentinel(self, repo, tmp_path):
        home = tmp_path / "home"
        (home / ".config" / repo.name / "agent-unlocked").mkdir(parents=True)
        commit(repo, "leak.txt", f"{TOKEN_LINE}\n", "leak")
        env = {**os.environ, "HOME": str(home), "AGENT_GATE_ENFORCED": "1"}
        r = self.run_hook(repo, self.push_line(repo), env=env)
        assert r.returncode == 1
        assert "content scan" in r.stderr

    def test_unencrypted_private_file_blocks(self, repo):
        commit(repo, "secrets.private", "plain\n", "private")
        self.arm(repo)
        r = self.run_hook(repo, self.push_line(repo))
        assert r.returncode == 1
        assert "*.private* file is not git-crypt encrypted" in r.stderr

    def test_unencrypted_private_file_mid_name_blocks(self, repo):
        (repo / "dir").mkdir()
        commit(repo, "dir/api.private.json", "plain\n", "private")
        self.arm(repo)
        r = self.run_hook(repo, self.push_line(repo))
        assert r.returncode == 1
        assert "dir/api.private.json" in r.stderr

    def test_unencrypted_private_file_quoted_path_blocks(self, repo):
        git(repo, "config", "core.quotepath", "true")
        (repo / "dïr").mkdir()
        commit(repo, "dïr/x.private", "plain\n", "private")
        self.arm(repo)
        r = self.run_hook(repo, self.push_line(repo))
        assert r.returncode == 1
        assert "*.private* file is not git-crypt encrypted" in r.stderr

    def test_encrypted_private_file_passes(self, repo):
        (repo / "keys.private.txt").write_bytes(b"\x00GITCRYPT\x00ciphertext")
        git(repo, "add", "keys.private.txt")
        git(
            repo, "-c", "user.email=t@example.com", "-c", "user.name=t",
            "commit", "-m", "enc",
        )
        self.arm(repo)
        r = self.run_hook(repo, self.push_line(repo))
        assert r.returncode == 0, r.stderr

    def test_private_file_already_on_remote_not_flagged(self, repo):
        priv_sha = commit(repo, "a.private.txt", "plain\n", "priv")
        commit(repo, "ok.txt", "fine\n", "ok")
        self.arm(repo)
        r = self.run_hook(repo, self.push_line(repo, remote_sha=priv_sha))
        assert r.returncode == 0, r.stderr

    def test_private_file_deleted_mid_range_still_blocks(self, repo):
        commit(repo, "tmp.private", "plain\n", "add priv")
        git(repo, "rm", "tmp.private")
        git(
            repo, "-c", "user.email=t@example.com", "-c", "user.name=t",
            "commit", "-m", "rm priv",
        )
        self.arm(repo)
        r = self.run_hook(repo, self.push_line(repo))
        assert r.returncode == 1
        assert "tmp.private" in r.stderr

    def test_private_file_encrypted_mid_range_still_blocks(self, repo):
        commit(repo, "late.private", "plain\n", "plain priv")
        (repo / "late.private").write_bytes(b"\x00GITCRYPT\x00cipher")
        git(repo, "add", "late.private")
        git(
            repo, "-c", "user.email=t@example.com", "-c", "user.name=t",
            "commit", "-m", "encrypt",
        )
        self.arm(repo)
        r = self.run_hook(repo, self.push_line(repo))
        assert r.returncode == 1
        assert "late.private" in r.stderr

    def test_private_blob_renamed_mid_range_still_blocks(self, repo):
        commit(repo, "gone.private", "plain\n", "priv")
        git(repo, "mv", "gone.private", "gone.txt")
        git(
            repo, "-c", "user.email=t@example.com", "-c", "user.name=t",
            "commit", "-m", "rename",
        )
        self.arm(repo)
        r = self.run_hook(repo, self.push_line(repo))
        assert r.returncode == 1
        assert "gone.private" in r.stderr

    def test_private_blob_also_at_plain_name_blocks(self, repo):
        commit(repo, "z.private", "plain\n", "priv")
        (repo / "a.copy.txt").write_text("plain\n")
        git(repo, "add", "a.copy.txt")
        git(
            repo, "-c", "user.email=t@example.com", "-c", "user.name=t",
            "commit", "-m", "dup",
        )
        self.arm(repo)
        r = self.run_hook(repo, self.push_line(repo))
        assert r.returncode == 1
        assert "z.private" in r.stderr

    def test_agent_unlocked_uses_lab_conf_name(self, repo, tmp_path):
        (repo / "scripts").mkdir()
        (repo / "scripts" / "lab.conf").write_text('LAB_NAME = "acme"\n')
        home = tmp_path / "home"
        (home / ".config" / "acme" / "agent-unlocked").mkdir(parents=True)
        commit(repo, "leak.txt", f"{TOKEN_LINE}\n", "leak")
        env = {**os.environ, "HOME": str(home)}
        r = self.run_hook(repo, self.push_line(repo), env=env)
        assert r.returncode == 0
        assert "agent-unlocked" in r.stderr

    def test_private_file_deleted_only_not_flagged(self, repo):
        priv_sha = commit(repo, "gone.private", "plain\n", "priv")
        git(repo, "rm", "gone.private")
        git(
            repo, "-c", "user.email=t@example.com", "-c", "user.name=t",
            "commit", "-m", "rm",
        )
        self.arm(repo)
        r = self.run_hook(repo, self.push_line(repo, remote_sha=priv_sha))
        assert r.returncode == 0, r.stderr

    def test_private_gitlink_replaced_by_plaintext_blocks(self, repo):
        head = git(repo, "rev-parse", "HEAD")
        git(repo, "update-index", "--add", "--cacheinfo", f"160000,{head},x.private")
        git(
            repo, "-c", "user.email=t@example.com", "-c", "user.name=t",
            "commit", "-m", "gitlink",
        )
        git(repo, "update-index", "--force-remove", "x.private")
        (repo / "x.private").write_text("plain\n")
        git(repo, "add", "x.private")
        git(
            repo, "-c", "user.email=t@example.com", "-c", "user.name=t",
            "commit", "-m", "replace",
        )
        self.arm(repo)
        r = self.run_hook(repo, self.push_line(repo))
        assert r.returncode == 1
        assert "x.private" in r.stderr
