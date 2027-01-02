"""GitHub reads via the gh CLI's GraphQL passthrough."""

import json
import subprocess


def _graphql(query: str, **variables) -> dict:
    args = ["gh", "api", "graphql", "-f", f"query={query}"]
    for key, value in variables.items():
        if value is None:
            continue
        flag = "-F" if isinstance(value, int) else "-f"
        args += [flag, f"{key}={value}"]
    out = subprocess.run(args, capture_output=True, text=True, check=True).stdout
    payload = json.loads(out)
    if payload.get("errors"):
        raise RuntimeError(payload["errors"][0].get("message", "graphql error"))
    return payload["data"]


_OPEN_PRS = """
query($q: String!, $cursor: String) {
  search(query: $q, type: ISSUE, first: 100, after: $cursor) {
    nodes {
      ... on PullRequest {
        number
        headRefName
        repository { nameWithOwner }
      }
    }
    pageInfo { hasNextPage endCursor }
  }
}
"""


def open_prs(org: str) -> list[dict]:
    prs: list[dict] = []
    cursor = None
    while True:
        data = _graphql(_OPEN_PRS, q=f"org:{org} is:pr is:open", cursor=cursor or "")
        search = data["search"]
        prs.extend(n for n in search["nodes"] if n)
        if not search["pageInfo"]["hasNextPage"]:
            return prs
        cursor = search["pageInfo"]["endCursor"]


_PR_REVIEW = """
query($owner: String!, $name: String!, $pr: Int!, $cursor: String) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $pr) {
      headRefName
      reviewThreads(first: 100, after: $cursor) {
        nodes {
          id
          isResolved
          comments(last: 3) {
            nodes { databaseId author { login } authorAssociation body }
            pageInfo { hasPreviousPage startCursor }
          }
        }
        pageInfo { hasNextPage endCursor }
      }
    }
  }
}
"""


def pr_review_state(repo: str, number: int) -> dict:
    owner, name = repo.split("/", 1)
    pr: dict = {}
    threads: list[dict] = []
    cursor = None
    while True:
        pr = _graphql(_PR_REVIEW, owner=owner, name=name, pr=number, cursor=cursor or "")[
            "repository"
        ]["pullRequest"]
        conn = pr["reviewThreads"]
        threads.extend(conn["nodes"])
        if not conn["pageInfo"]["hasNextPage"]:
            break
        cursor = conn["pageInfo"]["endCursor"]
    pr["reviewThreads"] = {"nodes": threads}
    return pr


_THREAD_COMMENTS = """
query($thread: ID!, $cursor: String) {
  node(id: $thread) {
    ... on PullRequestReviewThread {
      comments(last: 100, before: $cursor) {
        nodes { databaseId author { login } authorAssociation body }
        pageInfo { hasPreviousPage startCursor }
      }
    }
  }
}
"""


def thread_comments(thread_id: str, before: str | None) -> dict:
    return _graphql(_THREAD_COMMENTS, thread=thread_id, cursor=before)["node"]["comments"]


_PR_QUEUE_STATE = """
query($owner: String!, $name: String!, $pr: Int!, $cursor: String) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $pr) {
      state
      number
      createdAt
      isDraft
      isCrossRepository
      headRefName
      headRefOid
      baseRefName
      mergeStateStatus
      reviewDecision
      reviewThreads(first: 100, after: $cursor) {
        nodes { isResolved }
        pageInfo { hasNextPage endCursor }
      }
      commits(last: 1) {
        nodes {
          commit {
            statusCheckRollup {
              state
              contexts(first: 100) {
                nodes {
                  __typename
                  ... on CheckRun { name status conclusion }
                  ... on StatusContext { context state }
                }
              }
            }
          }
        }
      }
    }
  }
}
"""


def pr_queue_state(repo: str, number: int) -> dict:
    owner, name = repo.split("/", 1)
    pr: dict = {}
    threads: list[dict] = []
    cursor = None
    while True:
        pr = _graphql(_PR_QUEUE_STATE, owner=owner, name=name, pr=number, cursor=cursor or "")[
            "repository"
        ]["pullRequest"]
        conn = pr["reviewThreads"]
        threads.extend(conn["nodes"])
        if not conn["pageInfo"]["hasNextPage"]:
            break
        cursor = conn["pageInfo"]["endCursor"]
    pr["reviewThreads"] = {"nodes": threads}
    return pr


_PR_STATE = """
query($owner: String!, $name: String!, $pr: Int!) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $pr) { state }
  }
}
"""


def pr_state(repo: str, number: int) -> str:
    owner, name = repo.split("/", 1)
    return _graphql(_PR_STATE, owner=owner, name=name, pr=number)["repository"]["pullRequest"][
        "state"
    ]


def clone_repo(repo: str, dest: str) -> None:
    subprocess.run(["gh", "repo", "clone", repo, dest], check=True)


def _rest(path: str) -> dict:
    out = subprocess.run(
        ["gh", "api", path], capture_output=True, text=True, check=True
    ).stdout
    return json.loads(out)


def check_runs(repo: str, sha: str, check_name: str) -> list[dict]:
    from urllib.parse import quote

    name = quote(check_name)
    runs: list[dict] = []
    page = 1
    while True:
        data = _rest(
            f"repos/{repo}/commits/{sha}/check-runs"
            f"?check_name={name}&per_page=100&page={page}"
        )
        batch = data.get("check_runs") or []
        runs.extend(batch)
        if len(batch) < 100:
            return runs
        page += 1


def check_run_annotations(repo: str, run_id: int) -> list[dict]:
    # API caps at 50 per page; one page feeds one fix round.
    return _rest(f"repos/{repo}/check-runs/{run_id}/annotations") or []


_MERGED_PRS = """
query($q: String!, $cursor: String) {
  search(query: $q, type: ISSUE, first: 50, after: $cursor) {
    nodes {
      ... on PullRequest {
        number
        title
        url
        mergedAt
        headRefName
        headRefOid
        repository { nameWithOwner }
      }
    }
    pageInfo { hasNextPage endCursor }
  }
}
"""


def merged_prs(org: str, since: str) -> list[dict]:
    prs: list[dict] = []
    cursor = None
    q = f"org:{org} is:pr is:merged merged:>={since}"
    while True:
        data = _graphql(_MERGED_PRS, q=q, cursor=cursor or "")
        search = data["search"]
        prs.extend(n for n in search["nodes"] if n)
        if not search["pageInfo"]["hasNextPage"]:
            return prs
        cursor = search["pageInfo"]["endCursor"]


_PR_ACTIVITY = """
query($owner: String!, $name: String!, $pr: Int!) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $pr) {
      reviewThreads { totalCount }
      reviews { totalCount }
      comments { totalCount }
    }
  }
}
"""


def pr_review_activity(repo: str, number: int) -> int:
    owner, name = repo.split("/", 1)
    pr = _graphql(_PR_ACTIVITY, owner=owner, name=name, pr=number)["repository"]["pullRequest"]
    return (
        pr["reviewThreads"]["totalCount"]
        + pr["reviews"]["totalCount"]
        + pr["comments"]["totalCount"]
    )
