# TraceLab - one command for each thing you want to do.
#
#   make dev          start the stack (API + worker + dashboard) on SQLite
#   make example      send a trace to the running stack
#   make up           the same stack in Docker, on Postgres
#   make check        everything CI runs, locally

PY := backend/.venv/bin/python
PIP := backend/.venv/bin/pip
WEB := npm run dev --workspace @tracelab/web

.DEFAULT_GOAL := help
.PHONY: help install dev api worker web migrate example example-fail demo-agent quickstart-timed up down logs test test-sqlite test-postgres parity migrations lint fmt check

help: ## show this help
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

install: ## create the venv and install both Python packages + npm workspaces
	python3 -m venv backend/.venv
	$(PIP) install --upgrade pip
	$(PIP) install -e ./shared -e ./backend -e ./sdk/python
	npm install

dev: ## start Postgres-or-SQLite + API + worker + dashboard
	./scripts/dev.sh

api: ## run only the API on :8787
	TRACELAB_PORT=8787 $(PY) -c "from tracelab_server.cli import api; api()"

worker: ## run only the worker
	$(PY) -c "from tracelab_server.cli import worker; worker()"

web: ## run only the dashboard on :3000
	$(WEB)

migrate: ## apply migrations and print a fresh API key
	backend/.venv/bin/tracelab-db upgrade
	backend/.venv/bin/tracelab-db bootstrap --project $${TRACELAB_PROJECT_ID:-default}

example: ## send a healthy trace to a running stack
	@set -a; . ./.local/dev.env 2>/dev/null || { echo "start the stack first: make dev"; exit 1; }; set +a; \
	$(PY) examples/python-agent/agent.py

example-fail: ## send a trace whose tool call fails
	@set -a; . ./.local/dev.env 2>/dev/null || { echo "start the stack first: make dev"; exit 1; }; set +a; \
	$(PY) examples/python-agent/agent.py --fail

demo-agent: ## run the demo agent on :8099 (no key, no install)
	$(PY) examples/demo-agent/serve.py

quickstart-timed: ## clone -> finished run on the demo agent, with a ten-minute budget
	./scripts/timed_quickstart.sh

up: ## docker compose up (Postgres + API + worker + dashboard)
	docker compose up --build

down: ## stop the Docker stack and drop its data
	docker compose down -v

logs: ## follow the Docker stack logs
	docker compose logs -f

test: ## pytest against SQLite
	cd backend && .venv/bin/pytest tests -q

test-postgres: ## pytest against PostgreSQL (set TRACELAB_TEST_DATABASE_URL)
	cd backend && .venv/bin/pytest tests -q

migrations: ## upgrade -> compare with the models -> downgrade -> upgrade
	$(PY) backend/scripts/check_migrations.py

parity: ## replay the shared fixture against the Python API
	$(PY) tools/parity/run.py --start-python

parity-full: ## replay it against the TypeScript reference and the Python API
	$(PY) tools/parity/run.py --start-typescript --start-python

lint: ## ruff format check + ruff + mypy (backend and sdk)
	backend/.venv/bin/ruff format --check backend sdk/python shared
	backend/.venv/bin/ruff check backend sdk/python shared
	cd backend && .venv/bin/mypy src

fmt: ## apply ruff formatting and fixes
	backend/.venv/bin/ruff format backend sdk/python shared
	backend/.venv/bin/ruff check --fix backend sdk/python shared

check: lint migrations test ## what CI runs, minus Postgres and parity
	cd sdk/python && ../../backend/.venv/bin/pytest tests -q
