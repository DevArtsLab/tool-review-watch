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


def test_shared_devin_env_loads_model(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    _workspace_store(workspace)
    shared = workspace / "config" / "_shared" / "env"
    shared.mkdir(parents=True)
    (shared / "models.env").write_text("DEVIN_MODEL=shared-model\n")
    repo = workspace / "tool-review-watch"
    repo.mkdir()
    monkeypatch.setattr(main, "REPO_ROOT", repo)
    monkeypatch.delenv("DEVIN_MODEL", raising=False)

    main._load_config()

    assert os.environ["DEVIN_MODEL"] == "shared-model"
    monkeypatch.delenv("DEVIN_MODEL", raising=False)


def test_project_store_overrides_shared_devin_env(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    project = _workspace_store(workspace)
    project.write_text("DEVIN_MODEL=project-model\n")
    shared = workspace / "config" / "_shared" / "env"
    shared.mkdir(parents=True)
    (shared / "models.env").write_text("DEVIN_MODEL=shared-model\n")
    repo = workspace / "tool-review-watch"
    repo.mkdir()
    monkeypatch.setattr(main, "REPO_ROOT", repo)
    monkeypatch.delenv("DEVIN_MODEL", raising=False)

    main._load_config()

    assert os.environ["DEVIN_MODEL"] == "project-model"
    monkeypatch.delenv("DEVIN_MODEL", raising=False)


def test_identity_org_reads_manifest(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / ".workspace.json").write_text("{}")
    identity = workspace / "config" / "identity"
    identity.mkdir(parents=True)
    (identity / "devartslab.json").write_text('{"github": {"org": "DevArtsLab"}}')
    (identity / "identity.schema.json").write_text("{}")
    repo = workspace / "tool-review-watch"
    repo.mkdir()
    monkeypatch.setattr(main, "REPO_ROOT", repo)

    assert main._identity_org() == "DevArtsLab"


def test_identity_org_prefers_lab_conf_name(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / ".workspace.json").write_text("{}")
    (workspace / "scripts").mkdir()
    (workspace / "scripts" / "lab.conf").write_text("LAB_NAME=acme\n")
    identity = workspace / "config" / "identity"
    identity.mkdir(parents=True)
    (identity / "acme.json").write_text('{"github": {"org": "AcmeOrg"}}')
    (identity / "other.json").write_text('{"github": {"org": "OtherOrg"}}')
    repo = workspace / "tool-review-watch"
    repo.mkdir()
    monkeypatch.setattr(main, "REPO_ROOT", repo)

    assert main._identity_org() == "AcmeOrg"


def test_identity_org_empty_without_workspace(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    monkeypatch.setattr(main, "REPO_ROOT", repo)
    monkeypatch.chdir(repo)
    monkeypatch.delenv("REVIEW_WATCH_WORKSPACE", raising=False)

    assert main._identity_org() == ""


def test_workspace_env_var_wins(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / ".workspace.json").write_text("{}")
    monkeypatch.setenv("REVIEW_WATCH_WORKSPACE", str(workspace))

    assert main._workspace_root() == workspace.resolve()


def test_data_dir_prefers_checkout(tmp_path, monkeypatch):
    repo = tmp_path / "tool-review-watch"
    repo.mkdir()
    (repo / "pyproject.toml").write_text("")
    monkeypatch.setattr(main, "REPO_ROOT", repo)
    monkeypatch.delenv("REVIEW_WATCH_DATA_DIR", raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))

    assert main._data_dir() == repo / "data"


def test_data_dir_falls_back_to_xdg(tmp_path, monkeypatch):
    outside = tmp_path / "installed" / "pkg"
    outside.mkdir(parents=True)
    monkeypatch.setattr(main, "REPO_ROOT", outside)
    monkeypatch.delenv("REVIEW_WATCH_DATA_DIR", raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))

    assert main._data_dir() == tmp_path / "xdg" / "review-watch"


def test_data_dir_env_var_wins(tmp_path, monkeypatch):
    target = tmp_path / "state"
    target.mkdir()
    monkeypatch.setenv("REVIEW_WATCH_DATA_DIR", str(target))

    assert main._data_dir() == target.resolve()


def test_identity_org_via_cwd_when_package_outside_workspace(
    tmp_path, monkeypatch
):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / ".workspace.json").write_text("{}")
    identity = workspace / "config" / "identity"
    identity.mkdir(parents=True)
    (identity / "devartslab.json").write_text('{"github": {"org": "DevArtsLab"}}')
    outside = tmp_path / "installed" / "pkg"
    outside.mkdir(parents=True)
    repo = workspace / "some-repo" / "subdir"
    repo.mkdir(parents=True)
    monkeypatch.setattr(main, "REPO_ROOT", outside)
    monkeypatch.chdir(repo)

    assert main._identity_org() == "DevArtsLab"
