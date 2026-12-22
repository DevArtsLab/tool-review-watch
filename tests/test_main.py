import os

from review_watch import __main__ as main


def _workspace_store(workspace):
    store = workspace / "config" / "projects" / "tool-review-watch" / "config"
    store.mkdir(parents=True)
    (workspace / ".workspace.json").write_text("{}")
    path = store / "review-watch.env"
    path.write_text(
        "REVIEW_WATCH_ORG=store\n"
        "REVIEW_WATCH_POLL_SECONDS=20\n"
        "REVIEW_WATCH_AUTO_CLONE=0\n"
    )
    return path


def test_env_local_layers_over_workspace_store(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    _workspace_store(workspace)
    repo = workspace / "tool-review-watch"
    repo.mkdir()
    (repo / ".env.local").write_text(
        "REVIEW_WATCH_ORG=local\nREVIEW_WATCH_POLL_SECONDS=10\n"
    )
    monkeypatch.setattr(main, "REPO_ROOT", repo)
    keys = (
        "REVIEW_WATCH_CONFIG",
        "REVIEW_WATCH_ORG",
        "REVIEW_WATCH_POLL_SECONDS",
        "REVIEW_WATCH_AUTO_CLONE",
    )
    for key in keys:
        monkeypatch.delenv(key, raising=False)

    main._load_config()

    assert os.environ["REVIEW_WATCH_ORG"] == "local"
    assert os.environ["REVIEW_WATCH_POLL_SECONDS"] == "10"
    assert os.environ["REVIEW_WATCH_AUTO_CLONE"] == "0"


def test_explicit_config_replaces_file_discovery(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    _workspace_store(workspace)
    repo = workspace / "tool-review-watch"
    repo.mkdir()
    (repo / ".env.local").write_text("REVIEW_WATCH_ORG=local\n")
    explicit = tmp_path / "explicit.env"
    explicit.write_text("REVIEW_WATCH_ORG=explicit\n")
    monkeypatch.setattr(main, "REPO_ROOT", repo)
    monkeypatch.setenv("REVIEW_WATCH_CONFIG", str(explicit))
    monkeypatch.delenv("REVIEW_WATCH_ORG", raising=False)

    main._load_config()

    assert os.environ["REVIEW_WATCH_ORG"] == "explicit"
