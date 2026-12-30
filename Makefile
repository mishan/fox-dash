.PHONY: check fast format hooks simulator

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

# The kit's own firmware, in TRMNL's simulator (Linux, x86-64)
simulator:
	FOX_DASH_SIMULATOR="$$(scripts/fetch-simulator)" uv run --locked pytest -n 4 -m simulator
