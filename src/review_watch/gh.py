"""GitHub reads via the gh CLI's GraphQL passthrough."""

import json
import subprocess


def _graphql(query: str, **variables) -> dict:
    args = ["gh", "api", "graphql", "-f", f"query={query}"]
    for key, value in variables.items():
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
query($owner: String!, $name: String!, $pr: Int!) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $pr) {
      headRefName
      reviews(last: 20) {
        nodes { databaseId state author { login } }
      }
      reviewThreads(first: 100) {
        nodes {
          isResolved
          comments(first: 3) {
            nodes { author { login } body }
          }
        }
      }
    }
  }
}
"""


def pr_review_state(repo: str, number: int) -> dict:
    owner, name = repo.split("/", 1)
    return _graphql(_PR_REVIEW, owner=owner, name=name, pr=number)["repository"]["pullRequest"]


def clone_repo(repo: str, dest: str) -> None:
    subprocess.run(["gh", "repo", "clone", repo, dest], check=True)
