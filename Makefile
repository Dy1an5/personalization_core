.PHONY: check fix test-matrix build release-check

fix: 
	uv run ruff format src tests
	uv run ruff check --fix src tests


check:
	uv run ruff format --check src tests
	uv run ruff check src tests
	uv run pyright
	uv run pytest -m unit


test-matrix:
	uv run pytest -m "unit or contract or integration or e2e"


build:
	uv build


release-check: check test-matrix build
	uv run python scripts/release_smoke.py
