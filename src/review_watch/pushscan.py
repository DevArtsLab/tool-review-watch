"""Deterministic pre-push content scanning: secrets, forbidden files, identifiers.

build_hook.py embeds this source verbatim into the deployed hook artifact:
stdlib only, no package-internal imports.
"""

import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

SECRET_RES = [
    re.compile(p)
    for p in (
        r"ghp_[A-Za-z0-9]{20,}",
        r"gho_[A-Za-z0-9]{20,}",
        r"ghu_[A-Za-z0-9]{20,}",
        r"ghs_[A-Za-z0-9]{20,}",
        r"ghr_[A-Za-z0-9]{20,}",
        r"github_pat_[A-Za-z0-9_]{22,}",
        r"glpat-[A-Za-z0-9_-]{20,}",
        r"AKIA[0-9A-Z]{16}",
        r"xox[baprs]-[A-Za-z0-9-]{10,}",
        r"sk_live_[A-Za-z0-9]{10,}",
        r"rk_live_[A-Za-z0-9]{10,}",
        r"sk_test_[A-Za-z0-9]{10,}",
        r"rk_test_[A-Za-z0-9]{10,}",
        r"sk-ant-[A-Za-z0-9_-]{20,}",
        r"sk-proj-[A-Za-z0-9_-]{20,}",
        r"AIza[0-9A-Za-z_-]{35}",
        r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----",
    )
]

GENERIC_SECRET_RE = re.compile(
    r"""(?ix)
    (?:password|passwd|secret|token|api[_-]?key)
    ["']?\s*[:=]\s*
    ["']([^"'\s]{8,})["']
    """
)

PLACEHOLDER_RE = re.compile(
    r"""(?ix)
    ^(
        \.+ |
        <[^>]*> |
        your[_-].* |
        xxx+ |
        change[_-]?me |
        example.* |
        placeholder.* |
        redacted |
        dummy |
        test |
        \$\{?[^}]*\}? |
        \*+
    )$
    """
)

FORBIDDEN_EXACT = {".ds_store", "thumbs.db", "desktop.ini"}
FORBIDDEN_SUFFIXES = (".pem", ".key", ".p12", ".pfx")
ENV_RE = re.compile(r"^\.env(\..+)?$")
ENV_ALLOWED = re.compile(r"^\.env\.(example|sample|template|tpl|dist)$")

ABS_PATH_RE = re.compile(r"/Users/[^/\s]+/")
HOME_PROJECTS_RE = re.compile(r"\$HOME/projects/")


@dataclass
class Finding:
    kind: str
    severity: str
    file: str
    summary: str

    def line(self) -> str:
        return f"{self.severity}: {self.kind}: {self.file}: {self.summary}"


def forbidden_filename(path: str) -> bool:
    name = path.rsplit("/", 1)[-1].lower()
    if name in FORBIDDEN_EXACT:
        return True
    if name.endswith(FORBIDDEN_SUFFIXES):
        return True
    return bool(ENV_RE.match(name) and not ENV_ALLOWED.match(name))


def added_lines(diff_text: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    current = ""
    for line in diff_text.splitlines():
        if line.startswith("+++"):
            current = line[4:].strip()
            if current.startswith("b/"):
                current = current[2:]
            elif current == "/dev/null":
                current = ""
            continue
        if line.startswith("+") and current:
            out.append((current, line[1:]))
    return out


def diff_file_paths(diff_text: str) -> list[str]:
    paths = []
    for line in diff_text.splitlines():
        if line.startswith("+++"):
            p = line[4:].strip()
            if p.startswith("b/"):
                p = p[2:]
            if p and p != "/dev/null":
                paths.append(p)
    return paths


def _read_config(path: Path) -> dict:
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _merge_config(base: dict, override: dict) -> dict:
    out = dict(base)
    for key in ("block_patterns", "warn_patterns"):
        existing = list(base.get(key, []))
        merged = existing + [x for x in override.get(key, []) if x not in existing]
        if merged:
            out[key] = merged
    if "public" in override:
        out["public"] = override["public"]
    return out


def central_config_path() -> Path:
    return Path.home() / ".config" / "review-scan.json"


def load_scan_config(repo: Path) -> dict:
    import subprocess

    config = _read_config(central_config_path())
    r = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--git-dir"], capture_output=True, text=True
    )
    if r.returncode == 0:
        git_dir = Path(r.stdout.strip())
        if not git_dir.is_absolute():
            git_dir = Path(repo) / git_dir
        config = _merge_config(config, _read_config(git_dir / "review-scan.json"))
    return config


def scan_diff(diff_text: str, config: dict | None = None) -> list[Finding]:
    config = config or {}
    public = bool(config.get("public", True))
    extra_block = [re.compile(p) for p in config.get("block_patterns", [])]
    extra_warn = [re.compile(p) for p in config.get("warn_patterns", [])]
    warn_level = "blocker" if public else "warning"

    findings: list[Finding] = []

    for path in diff_file_paths(diff_text):
        if forbidden_filename(path):
            findings.append(
                Finding("forbidden-file", "blocker", path, "file type must not be committed")
            )

    for path, text in added_lines(diff_text):
        for rx in SECRET_RES:
            m = rx.search(text)
            if m:
                findings.append(
                    Finding("secret", "blocker", path, f"credential shape {m.group(0)[:9]}...")
                )
                break
        else:
            m = GENERIC_SECRET_RE.search(text)
            if m and not PLACEHOLDER_RE.match(m.group(1)):
                findings.append(
                    Finding("secret", "blocker", path, "secret-looking assignment to a literal")
                )
        if ABS_PATH_RE.search(text) or HOME_PROJECTS_RE.search(text):
            findings.append(
                Finding("identifier", warn_level, path, "absolute local path in committed content")
            )
        for rx in extra_block:
            if rx.search(text):
                findings.append(Finding("identifier", "blocker", path, "blocked pattern match"))
        for rx in extra_warn:
            if rx.search(text):
                findings.append(Finding("identifier", warn_level, path, "identifier pattern match"))

    return findings


def summarize(findings: list[Finding]) -> tuple[list[Finding], list[Finding]]:
    blockers = [f for f in findings if f.severity == "blocker"]
    warnings = [f for f in findings if f.severity != "blocker"]
    return blockers, warnings


def _git_diff(repo: Path, *args: str) -> str:
    import subprocess

    r = subprocess.run(["git", "diff", *args], capture_output=True, text=True, cwd=repo)
    return r.stdout if r.returncode == 0 else ""


def main() -> int:
    repo = Path.cwd()
    payload = _git_diff(repo, "--cached") + "\n" + _git_diff(repo, "HEAD")
    for ref in ("origin/HEAD", "@{upstream}"):
        committed = _git_diff(repo, f"{ref}...HEAD")
        if committed:
            payload = committed + "\n" + payload
            break
    findings = scan_diff(payload, load_scan_config(repo))
    blockers, warnings = summarize(findings)
    for f in findings:
        print(f.line())
    print(f"pushscan: {len(blockers)} blockers, {len(warnings)} warnings")
    return 1 if blockers else 0


if __name__ == "__main__":
    sys.exit(main())
