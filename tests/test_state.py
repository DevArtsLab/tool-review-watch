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


def test_migrate_merges_into_existing_record(tmp_path):
    state = _state(tmp_path)
    state.mark("a/b#1", 42)
    state.mark("a/b#1@auto", 43)
    state.migrate("auto")
    assert state.handled("a/b#1@auto", 42)
    assert state.handled("a/b#1@auto", 43)
    assert "a/b#1" not in state.data


def test_unknown_legacy_records_do_not_block(tmp_path):
    state = _state(tmp_path)
    state.mark("a/b#1", 42)
    state.migrate(None)
    assert "a/b#1" in state.data
    assert not state.handled("a/b#1@auto", 42)


def test_readonly_migration_keeps_auto_eligible(tmp_path):
    state = _state(tmp_path)
    state.mark("a/b#1", 42)
    state.migrate("readonly")
    assert state.handled("a/b#1@readonly", 42)
    assert not state.handled("a/b#1@auto", 42)


def test_retire_removes_records(tmp_path):
    state = _state(tmp_path)
    state.mark("a/b#1@auto", 1)
    state.mark("a/b#2@auto", 2)
    state.set_session_id("/x", "s")
    state.retire({"a/b#2@auto"})
    assert state.handled("a/b#1@auto", 1)
    assert not state.handled("a/b#2@auto", 2)
    assert state.session_id("/x") == "s"


def test_pr_keys_excludes_sessions(tmp_path):
    state = _state(tmp_path)
    state.mark("a/b#1@auto", 1)
    state.set_session_id("/x", "s")
    assert state.pr_keys() == ["a/b#1@auto"]


def test_migrate_ignores_harvest_state():
    from review_watch.state import State

    st = State.__new__(State)
    st.data = {
        "harvest_since": "2026-12-01",
        "harvest:org/repo#1": {"handled": [1]},
        "org/repo#2": {"handled": [5]},
        "sessions": {},
    }
    st.save = lambda: None
    st.migrate("auto")
    assert st.data["harvest_since"] == "2026-12-01"
    assert st.data["harvest:org/repo#1"] == {"handled": [1]}
    assert "org/repo#2" not in st.data
    assert st.data["org/repo#2@auto"]["handled"] == [5]
