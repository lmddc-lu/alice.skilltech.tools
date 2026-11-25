.PHONY: help install lint format typecheck test test-cov mutmut check clean

help:
	@echo "Available targets:"
	@echo "  install    - Install dependencies (prod + dev) via uv"
	@echo "  lint       - Run ruff check + format check"
	@echo "  format     - Auto-fix lint issues and format code"
	@echo "  typecheck  - Run mypy only"
	@echo "  test       - Run pytest"
	@echo "  test-cov   - Run pytest with coverage report"
	@echo "  mutmut     - Run mutation testing on [tool.mutmut] only_mutate, list survivors"
	@echo "  check      - Run lint + test (CI equivalent)"
	@echo "  clean      - Remove caches and build artifacts"

install:
	uv sync --frozen

lint:
	uv run ruff check app
	uv run ruff format app --check

format:
	uv run ruff check app scripts --fix
	uv run ruff format app scripts

typecheck:
	uv run mypy app

test:
	uv run pytest

test-cov:
	uv run coverage run --source=app -m pytest
	uv run coverage report --show-missing

mutmut:
	uv run mutmut run
	uv run mutmut results

check: lint test

clean:
	rm -rf .pytest_cache .mypy_cache .ruff_cache htmlcov .coverage
	find . -type d -name __pycache__ -exec rm -rf {} +
