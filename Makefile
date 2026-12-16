# Marquee dev tasks. Builds and tests stay within a 4-core budget on shared machines.
SHELL := /bin/bash
VENV := backend/.venv
PY := $(VENV)/bin/python

.PHONY: setup backend-setup ui-setup dev daemon ui test test-backend test-ui build clean

setup: backend-setup ui-setup

backend-setup:
	python3 -m venv $(VENV)
	$(VENV)/bin/pip install -q --upgrade pip
	$(VENV)/bin/pip install -q -e 'backend[dev]'

ui-setup:
	cd frontend && pnpm install --frozen-lockfile

# The daemon on :8765 and the Vite dev server on :5173 (proxying /api). Open http://127.0.0.1:5173
# (add ?demo=1 to work on layout without Plex).
dev:
	trap 'kill 0' EXIT; $(PY) -m marqueed & (cd frontend && pnpm dev) & wait

daemon:
	$(PY) -m marqueed

ui:
	cd frontend && pnpm build

build: ui

test: test-backend test-ui

test-backend:
	cd backend && .venv/bin/python -m pytest -q

test-ui:
	cd frontend && pnpm typecheck

clean:
	rm -rf frontend/dist backend/.pytest_cache
