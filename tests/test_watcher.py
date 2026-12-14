from review_watch.state import State
from review_watch.watcher import _unhandled_review

BOT = "devin-ai-integration[bot]"


def _pr(reviews, threads):
    return {"reviews": {"nodes": reviews}, "reviewThreads": {"nodes": threads}}


def _review(rid, state="COMMENTED", author=BOT):
    return {"databaseId": rid, "state": state, "author": {"login": author}}


def _thread(resolved=False):
    comment = {"author": {"login": BOT}, "body": "x <!-- -->"}
    return {"isResolved": resolved, "comments": {"nodes": [comment]}}


def _state(tmp_path):
    return State(tmp_path / "state.json")


def test_ignores_approved_reviews(tmp_path):
    pr = _pr([_review(1, "APPROVED")], [_thread()])
    assert _unhandled_review(pr, BOT, _state(tmp_path), "a/b#1") is None


def test_ignores_other_authors(tmp_path):
    pr = _pr([_review(1, author="someone[bot]")], [_thread()])
    assert _unhandled_review(pr, BOT, _state(tmp_path), "a/b#1") is None


def test_ignores_fully_resolved(tmp_path):
    pr = _pr([_review(1)], [_thread(resolved=True)])
    assert _unhandled_review(pr, BOT, _state(tmp_path), "a/b#1") is None


def test_flags_new_review_with_unresolved(tmp_path):
    pr = _pr([_review(7)], [_thread()])
    hit = _unhandled_review(pr, BOT, _state(tmp_path), "a/b#1")
    assert hit["review"]["databaseId"] == 7


def test_skips_already_handled(tmp_path):
    state = _state(tmp_path)
    state.mark("a/b#1", 7)
    pr = _pr([_review(7)], [_thread()])
    assert _unhandled_review(pr, BOT, state, "a/b#1") is None
