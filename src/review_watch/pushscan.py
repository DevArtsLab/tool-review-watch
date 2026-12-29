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
ENV_RE = re.compile(r"^\.env(rc|\..+)?$")
ENV_ALLOWED = re.compile(r"^\.env\.(example|sample|template|tpl|dist)$")

ABS_PATH_RE = re.compile("/" + r"(?:Users|home)/[^/\s]+/")
HOME_PROJECTS_RE = re.compile(r"\$HOME/" + "projects/")
PRIVATE_PATH_RE = re.compile(r"\.private(?:\.|/|$)")

DIFF_GIT_RE = re.compile(r'^diff --git ("(?:[^"\\]|\\.)*"|\S+) ("(?:[^"\\]|\\.)*"|\S+)$')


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


def _unquote_path(token: str) -> str:
    if len(token) > 1 and token[0] == '"' and token[-1] == '"':
        inner = token[1:-1]
        try:
            return inner.encode().decode("unicode_escape").encode("latin-1").decode()
        except UnicodeError:
            return inner
    return token


def _diff_target(line: str) -> str:
    if line.startswith(("diff --cc ", "diff --combined ")):
        return _unquote_path(line.split(" ", 2)[2].strip())
    m = DIFF_GIT_RE.match(line)
    if not m:
        return ""
    target = _unquote_path(m.group(2))
    return target[2:] if target.startswith("b/") else target


def _parse_diff(
    diff_text: str,
) -> tuple[list[str], list[tuple[str, str]], list[tuple[str, str]]]:
    paths: list[str] = []
    additions: list[tuple[str, str]] = []
    renames: list[tuple[str, str]] = []
    current = ""
    in_file = False
    deleted = False
    path_recorded = False
    hunk_started = False
    hunk_prefix_width = 1
    for line in diff_text.splitlines():
        if line.startswith(("diff --git ", "diff --cc ", "diff --combined ")):
            if in_file and current and not deleted and not path_recorded:
                paths.append(current)
            current = _diff_target(line)
            in_file = True
            deleted = False
            path_recorded = False
            hunk_started = False
            hunk_prefix_width = 1
            continue
        if not in_file:
            continue
        if line.startswith("deleted file mode"):
            deleted = True
            continue
        if line.startswith(("rename from ", "copy from ")):
            source = _unquote_path(line.split(" ", 2)[2].strip())
            if source:
                renames.append((source, current))
            continue
        if not hunk_started and line.startswith("+++ "):
            target = _unquote_path(line[4:].strip())
            if target == "/dev/null":
                deleted = True
                current = ""
            elif target:
                current = target[2:] if target.startswith("b/") else target
                if current and not path_recorded:
                    paths.append(current)
                    path_recorded = True
            continue
        if line.startswith("@@"):
            hunk_started = True
            marker_count = len(line) - len(line.lstrip("@"))
            hunk_prefix_width = max(1, marker_count - 1)
            continue
        if hunk_started and current and len(line) >= hunk_prefix_width:
            prefix = line[:hunk_prefix_width]
            if "+" in prefix:
                additions.append((current, line[hunk_prefix_width:]))
    if in_file and current and not deleted and not path_recorded:
        paths.append(current)
    return paths, additions, renames


def added_lines(diff_text: str) -> list[tuple[str, str]]:
    return _parse_diff(diff_text)[1]


def diff_file_paths(diff_text: str) -> list[str]:
    return _parse_diff(diff_text)[0]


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

    paths, additions, renames = _parse_diff(diff_text)

    for path in paths:
        if forbidden_filename(path):
            findings.append(
                Finding("forbidden-file", "blocker", path, "file type must not be committed")
            )

    for source, target in renames:
        if forbidden_filename(source):
            findings.append(
                Finding(
                    "forbidden-file",
                    "warning",
                    target or source,
                    f"renamed from forbidden file {source}; content not in diff",
                )
            )

    for path, text in additions:
        if PRIVATE_PATH_RE.search(path):
            continue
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

    r = subprocess.run(
        ["git", "diff", "--no-renames", *args], capture_output=True, text=True, cwd=repo
    )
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
