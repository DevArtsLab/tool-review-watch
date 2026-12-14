.PHONY: check test run install-agent

# Uniform verification entry point for lab agents (`make check`).
check: test

test:
	uv run ruff check .
	uv run pytest -q

run:
	uv run python -m review_watch

install-agent:
	scripts/install-agent.sh
