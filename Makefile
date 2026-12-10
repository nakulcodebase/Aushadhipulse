.PHONY: setup lint arch-check typecheck sec-scan test a11y-ci bench simulate seed dev

VENV_BIN := backend/.venv/bin
PYTHON := $(VENV_BIN)/python

setup:
	cd backend && uv venv --python 3.12 .venv && uv pip install -e ".[dev]"
	cd frontend && npm ci

lint:
	$(VENV_BIN)/ruff check backend/app backend/tests backend/scripts
	cd frontend && npm run lint
	@if command -v gitleaks >/dev/null 2>&1; then gitleaks detect --no-git; else echo "gitleaks not installed locally; running regex secret scan"; $(PYTHON) backend/scripts/secret_scan.py; fi

arch-check:
	cd backend && .venv/bin/lint-imports pyproject.toml

typecheck:
	cd backend && .venv/bin/mypy --strict app
	cd frontend && npx tsc --noEmit -p tsconfig.json

sec-scan:
	$(VENV_BIN)/bandit -r backend/app -ll -q
	$(VENV_BIN)/pip-audit --local
	cd frontend && npm audit --audit-level=high
	mkdir -p dist && $(VENV_BIN)/cyclonedx-py environment -o dist/sbom-backend.json

test:
	cd backend && .venv/bin/pytest tests --cov=app/domain --cov-report=term-missing --cov-fail-under=85

a11y-ci:
	$(PYTHON) backend/scripts/contrast.py --check
	cd frontend && npx playwright test --grep @wcag

bench:
	$(PYTHON) backend/scripts/bench.py --facilities 50 --medicines 200 --assert-targets

simulate:
	$(PYTHON) backend/scripts/simulate.py --seeds 10

seed:
	cd backend && .venv/bin/alembic upgrade head && .venv/bin/python scripts/seed.py --fixture operational_multibatch

dev:
	cd backend && .venv/bin/uvicorn main:app --reload --port 8000
