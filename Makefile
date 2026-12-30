.PHONY: check fast format hooks

# What CI runs
check: fast
	uv run --locked pytest -n 4

fast:
	uv run --locked ruff format --check
	uv run --locked ruff check
	uv run --locked mypy

format:
	uv run --locked ruff format
	uv run --locked ruff check --fix

hooks:
	git config core.hooksPath .githooks
