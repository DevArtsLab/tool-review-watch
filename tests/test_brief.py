from pathlib import Path

from review_watch import brief


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def test_build_brief_collects_repo_and_workspace_rules(tmp_path, monkeypatch):
    repo = tmp_path / "ws" / "repo"
    _write(repo / "AGENTS.md", "repo rules")
    _write(tmp_path / "ws" / "AGENTS.md", "workspace rules")
    _write(tmp_path / "ws" / ".workspace.json", "{}")
    monkeypatch.setattr(brief, "SKILL_DIR_CANDIDATES", ())
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    _write(tmp_path / "home" / ".config" / "devin" / "AGENTS.md", "global rules")

    out = brief.build_brief(repo)
    assert "## Global rules" in out and "global rules" in out
    assert "## Workspace rules" in out and "workspace rules" in out
    assert "Repo rules (AGENTS.md)" in out and "repo rules" in out


def test_build_brief_workspace_equals_repo_no_dup(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    _write(repo / "AGENTS.md", "repo rules")
    _write(repo / ".workspace.json", "{}")
    monkeypatch.setattr(brief, "SKILL_DIR_CANDIDATES", ())
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))

    out = brief.build_brief(repo)
    assert out.count("repo rules") == 1
    assert "## Workspace rules" not in out


def test_build_brief_skill_index(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    skills = tmp_path / "home" / ".agents" / "skills" / "my-skill"
    _write(
        skills / "SKILL.md",
        "---\nname: my-skill\ndescription: does the thing\n---\nbody",
    )
    monkeypatch.setattr(
        brief, "SKILL_DIR_CANDIDATES", (tmp_path / "home" / ".agents" / "skills",)
    )
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))

    out = brief.build_brief(repo)
    assert "## Installed skills" in out
    assert "- my-skill: does the thing" in out


def test_build_brief_no_files_still_returns_header(tmp_path, monkeypatch):
    repo = tmp_path / "empty"
    repo.mkdir()
    monkeypatch.setattr(brief, "SKILL_DIR_CANDIDATES", ())
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    out = brief.build_brief(repo)
    assert out.startswith("# Agent Brief")


def test_build_brief_caps_length(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    _write(repo / "AGENTS.md", "x" * (brief.MAX_BRIEF_CHARS + 5000))
    monkeypatch.setattr(brief, "SKILL_DIR_CANDIDATES", ())
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    assert len(brief.build_brief(repo)) <= brief.MAX_BRIEF_CHARS


def test_prompt_helpers_inject_brief():
    from review_watch.reviewfix import GitState, fix_prompt, review_prompt

    state = GitState(
        repo=Path("/r"),
        git_dir=Path("/r/.git"),
        branch="b",
        default="main",
        default_ref="origin/main",
        head="h",
        base="m",
        behind=0,
        dirty=False,
        untracked=0,
    )
    rp = review_prompt(state, "diff", brief="BRIEF-BODY")
    assert "<conventions>" in rp and "BRIEF-BODY" in rp
    fp = fix_prompt([{"file": "f", "finding": "x"}], 1, brief="BRIEF-BODY")
    assert "BRIEF-BODY" in fp
    # without brief, fallback preamble keeps the read-rules instruction
    assert "read AGENTS.md" in fix_prompt([], 1)
