"""SonarCloud: reads the check-run annotations its GitHub app posts on the PR head."""

from .. import gh

NAME = "sonar"
CHECK_NAME = "SonarCloud Code Analysis"
_MAX_FINDINGS = 50
_MAX_MESSAGE = 300


def _message(annotation: dict) -> str:
    return " ".join(str(annotation.get("message") or "").split())[:_MAX_MESSAGE]


def findings(repo: str, head_sha: str) -> list[str]:
    if not head_sha:
        return []
    runs = gh.check_runs(repo, head_sha, CHECK_NAME)
    if not runs:
        return []
    run = max(runs, key=lambda r: r.get("completed_at") or "")
    if (run.get("output") or {}).get("annotations_count", 0) <= 0:
        return []
    annotations = gh.check_run_annotations(repo, run["id"])
    return [
        f"{a.get('path')}:{a.get('start_line')} {_message(a)}"
        for a in annotations[:_MAX_FINDINGS]
    ]
