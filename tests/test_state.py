from review_watch.state import State


def _state(tmp_path):
    return State(tmp_path / "state.json")


def test_migrates_legacy_keys_to_mode(tmp_path):
    state = _state(tmp_path)
    state.mark("a/b#1", 42)
    state.set_session_id("/x", "s")
    state.migrate("auto")
    assert state.handled("a/b#1@auto", 42)
    assert "a/b#1" not in state.data
    assert state.session_id("/x") == "s"


def test_readonly_migration_keeps_auto_eligible(tmp_path):
    state = _state(tmp_path)
    state.mark("a/b#1", 42)
    state.migrate("readonly")
    assert state.handled("a/b#1@readonly", 42)
    assert not state.handled("a/b#1@auto", 42)


def test_prune_retires_closed_pr_records(tmp_path):
    state = _state(tmp_path)
    state.mark("a/b#1@auto", 1)
    state.mark("a/b#2@auto", 2)
    state.set_session_id("/x", "s")
    state.prune({"a/b#1"})
    assert state.handled("a/b#1@auto", 1)
    assert not state.handled("a/b#2@auto", 2)
    assert state.session_id("/x") == "s"
