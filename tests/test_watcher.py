from review_watch.state import State
from review_watch.watcher import _unhandled_review


def _pr(threads):
    return {"reviewThreads": {"nodes": threads}}


def _thread(resolved=False, comment_ids=(1,)):
    comments = [
        {"databaseId": cid, "author": {"login": "anyone"}, "body": "x <!-- -->"}
        for cid in comment_ids
    ]
    return {"isResolved": resolved, "comments": {"nodes": comments}}


def _state(tmp_path):
    return State(tmp_path / "state.json")


def test_ignores_fully_resolved(tmp_path):
    pr = _pr([_thread(resolved=True)])
    assert _unhandled_review(pr, _state(tmp_path), "a/b#1") is None


def test_flags_unresolved_any_author(tmp_path):
    pr = _pr([_thread(comment_ids=(7,))])
    hit = _unhandled_review(pr, _state(tmp_path), "a/b#1")
    assert hit["marker"] == 7


def test_skips_already_handled(tmp_path):
    state = _state(tmp_path)
    state.mark("a/b#1", 7)
    pr = _pr([_thread(comment_ids=(7,))])
    assert _unhandled_review(pr, state, "a/b#1") is None


def test_retriggers_on_new_comment(tmp_path):
    state = _state(tmp_path)
    state.mark("a/b#1", 7)
    pr = _pr([_thread(comment_ids=(7, 8))])
    hit = _unhandled_review(pr, state, "a/b#1")
    assert hit["marker"] == 8
