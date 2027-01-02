"""Merge-gate providers: each adapter turns one external check into findings.

A provider module exposes NAME plus findings(repo, head_sha) -> list[str];
removing a provider means deleting its module and its entry in PROVIDERS.
"""

import logging

from . import sonar

log = logging.getLogger("review-watch.providers")

PROVIDERS = (sonar,)


def findings(repo: str, head_sha: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for provider in PROVIDERS:
        try:
            found = provider.findings(repo, head_sha)
        except Exception as e:
            log.warning("provider %s findings failed for %s: %s", provider.NAME, repo, e)
            continue
        if found:
            out[provider.NAME] = found
    return out
