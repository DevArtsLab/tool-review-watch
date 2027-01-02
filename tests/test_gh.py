import review_watch.gh as gh


def _page(threads, has_next=False, cursor=None):
    return {
        "repository": {
            "pullRequest": {
                "headRefName": "feat/x",
                "reviewThreads": {
                    "nodes": threads,
                    "pageInfo": {"hasNextPage": has_next, "endCursor": cursor},
                },
            }
        }
    }


def test_pr_review_state_aggregates_pages(monkeypatch):
    resolved = {"isResolved": True, "comments": {"nodes": []}}
    unresolved = {"isResolved": False, "comments": {"nodes": []}}
    pages = iter([_page([resolved], has_next=True, cursor="c1"), _page([unresolved])])
    cursors = []

    def fake_graphql(query, **variables):
        cursors.append(variables["cursor"])
        return next(pages)

    monkeypatch.setattr(gh, "_graphql", fake_graphql)
    pr = gh.pr_review_state("a/b", 1)
    assert pr["reviewThreads"]["nodes"] == [resolved, unresolved]
    assert cursors == ["", "c1"]


def test_check_runs_paginates(monkeypatch):
    pages = iter(
        [
            {"check_runs": [{"id": i} for i in range(100)]},
            {"check_runs": [{"id": 100}]},
        ]
    )
    paths = []

    def fake_rest(path):
        paths.append(path)
        return next(pages)

    monkeypatch.setattr(gh, "_rest", fake_rest)
    runs = gh.check_runs("a/b", "sha", "SonarCloud Code Analysis")
    assert len(runs) == 101
    assert "per_page=100&page=1" in paths[0]
    assert "per_page=100&page=2" in paths[1]
