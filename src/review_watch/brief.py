"""Compiled conventions brief for spawned-session prompts.

Replaces per-session convention re-reading: global rules, workspace rules,
repo rules, and the installed skill index are compiled once per gate run and
injected into the prompt, instead of every spawned session rediscovering the
same files through tool calls.
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

MAX_RULE_CHARS = 6000
MAX_BRIEF_CHARS = 30_000

SKILL_DIR_CANDIDATES = (
    Path.home() / ".config" / "devin" / "skills",
    Path.home() / ".agents" / "skills",
)

_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---", re.DOTALL)


def _workspace_root(repo: Path) -> Path | None:
    for parent in (repo, *repo.parents):
        if (parent / ".workspace.json").exists():
            return parent
    return None


def _read_rules(path: Path) -> str:
    try:
        text = path.read_text(errors="replace")
    except OSError:
        return ""
    text = re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL).strip()
    return text[:MAX_RULE_CHARS]


def _repo_rule_files(repo: Path) -> list[Path]:
    return [
        p
        for p in (repo / "AGENTS.md", repo / ".agents" / "AGENTS.md")
        if p.is_file()
    ]


def _skill_index(repo: Path, workspace: Path | None) -> list[tuple[str, str]]:
    dirs = list(SKILL_DIR_CANDIDATES)
    if workspace:
        dirs.append(workspace / ".agents" / "skills")
    dirs.append(repo / ".agents" / "skills")
    seen: dict[str, str] = {}
    for d in dirs:
        if not d.is_dir():
            continue
        for child in sorted(d.iterdir()):
            if child.name in seen:
                continue
            skill_md = child / "SKILL.md"
            if not skill_md.is_file():
                continue
            try:
                head = skill_md.read_text(errors="replace")[:2000]
            except OSError:
                continue
            m = _FRONTMATTER_RE.match(head)
            block = m.group(1) if m else ""
            name = child.name
            desc = ""
            for line in block.splitlines():
                if line.startswith("name:"):
                    name = line.split(":", 1)[1].strip() or name
                if line.startswith("description:"):
                    desc = line.split(":", 1)[1].strip()
            if desc:
                seen[name] = desc[:300]
    return sorted(seen.items())


def build_brief(repo: Path, workspace: Path | None = None) -> str:
    repo = repo.resolve()
    workspace = workspace or _workspace_root(repo)
    parts: list[str] = ["# Agent Brief"]

    global_rules = _read_rules(Path.home() / ".config" / "devin" / "AGENTS.md")
    if global_rules:
        parts += ["", "## Global rules", "", global_rules]

    ws_path = (workspace / "AGENTS.md") if workspace else None
    if ws_path and ws_path != repo / "AGENTS.md":
        ws_rules = _read_rules(ws_path)
        if ws_rules:
            parts += ["", "## Workspace rules", "", ws_rules]

    for path in _repo_rule_files(repo):
        rules = _read_rules(path)
        if rules:
            parts += ["", f"## Repo rules ({path.relative_to(repo)})", "", rules]

    skills = _skill_index(repo, workspace)
    if skills:
        parts += ["", "## Installed skills"]
        parts += [""] + [f"- {name}: {desc}" for name, desc in skills]

    return "\n".join(parts)[:MAX_BRIEF_CHARS]


def main() -> int:
    parser = argparse.ArgumentParser(prog="agent-brief")
    parser.add_argument("--repo", default=".", help="repository path (default: cwd)")
    args = parser.parse_args()
    print(build_brief(Path(args.repo)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
