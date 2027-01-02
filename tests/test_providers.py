import review_watch.gh as gh
import review_watch.providers as providers
import review_watch.providers.sonar as sonar


def test_sonar_findings_from_annotations(monkeypatch):
    monkeypatch.setattr(
        gh,
        "check_runs",
        lambda repo, sha, name: [
            {"id": 1, "completed_at": "t1", "output": {"annotations_count": 2}},
            {"id": 2, "completed_at": "t0", "output": {"annotations_count": 0}},
        ],
    )
    monkeypatch.setattr(
        gh,
        "check_run_annotations",
        lambda repo, run_id: [
            {"path": "a.py", "start_line": 7, "message": "fix this bug"},
            {"path": "b.py", "start_line": 2, "message": "smell"},
        ],
    )
    assert sonar.findings("o/r", "sha") == ["a.py:7 fix this bug", "b.py:2 smell"]


def test_sonar_message_bounded_and_single_line(monkeypatch):
    monkeypatch.setattr(
        gh,
        "check_runs",
        lambda repo, sha, name: [
            {"id": 1, "completed_at": "t", "output": {"annotations_count": 1}}
        ],
    )
    monkeypatch.setattr(
        gh,
        "check_run_annotations",
        lambda repo, run_id: [
            {"path": "a.py", "start_line": 1, "message": "x\n" + "y" * 400}
        ],
    )
    (finding,) = sonar.findings("o/r", "sha")
    assert finding == "a.py:1 x " + "y" * 298


def test_sonar_no_check_run(monkeypatch):
    monkeypatch.setattr(gh, "check_runs", lambda repo, sha, name: [])
    assert sonar.findings("o/r", "sha") == []


def test_sonar_zero_annotations_skips_api(monkeypatch):
    monkeypatch.setattr(
        gh,
        "check_runs",
        lambda repo, sha, name: [
            {"id": 1, "completed_at": "t", "output": {"annotations_count": 0}}
        ],
    )

    def _boom(repo, run_id):
        raise AssertionError("annotations fetched despite zero count")

    monkeypatch.setattr(gh, "check_run_annotations", _boom)
    assert sonar.findings("o/r", "sha") == []


def test_registry_collects_provider_findings(monkeypatch):
    monkeypatch.setattr(sonar, "findings", lambda repo, sha: ["a.py:1 bug"])
    assert providers.findings("o/r", "sha") == {"sonar": ["a.py:1 bug"]}


def test_registry_swallows_provider_errors(monkeypatch):
    def _boom(repo, sha):
        raise RuntimeError("api down")

    monkeypatch.setattr(sonar, "findings", _boom)
    assert providers.findings("o/r", "sha") == {}
