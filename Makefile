# MEH dev tasks. Builds and tests stay within a 4-core budget on shared machines.
SHELL := /bin/bash
VENV := backend/.venv
PY := $(VENV)/bin/python

.PHONY: setup backend-setup ui-setup dev daemon ui test test-backend test-ui build clean vendor deploy install buildinfo
# pnpm if it's installed; on a fresh box (deploy/install.sh), the same major version through npx
PNPM := $(shell command -v pnpm >/dev/null 2>&1 && echo pnpm || echo "npx --yes pnpm@10")

setup: backend-setup ui-setup

backend-setup:
	python3 -m venv $(VENV)
	$(VENV)/bin/pip install -q --upgrade pip
	$(VENV)/bin/pip install -q -e 'backend[dev]'

ui-setup:
	cd frontend && $(PNPM) install --frozen-lockfile

# The daemon on :8765 and the Vite dev server on :5173 (proxying /api). Open http://127.0.0.1:5173
# (add ?demo=1 to work on layout without Plex).
dev:
	trap 'kill 0' EXIT; $(PY) -m mehd & (cd frontend && pnpm dev) & wait

daemon:
	$(PY) -m mehd

ui:
	cd frontend && $(PNPM) build

build: ui

test: test-backend test-ui

test-backend:
	cd backend && .venv/bin/python -m pytest -q

test-ui:
	cd frontend && pnpm typecheck

clean:
	rm -rf frontend/dist backend/.pytest_cache

# ---- deploy to the boxes --------------------------------------------------------------------------
# The hosts come from deploy.local (gitignored), e.g. `DEPLOY_HOSTS=tvbox local` ("local" is this
# machine), or `make deploy DEPLOY_HOSTS=...`. Every box gets the same build at once (deploy/push.sh):
# all are waited on until nobody is using them, then all are updated. A box needs only python3 (same
# minor version as here), mpv and rsync: the Python dependencies are built here into build/vendor and
# shipped. mehd is installed and (re)started as a user service; the kiosk UI unit is installed but
# never started, so the TV stays on whatever it is showing.
-include deploy.local
DEPLOY_HOSTS ?= $(DEPLOY_HOST)
VENDOR := build/vendor

vendor:
	mkdir -p build
	$(PY) -c 'import tomllib; print("\n".join(tomllib.load(open("backend/pyproject.toml", "rb"))["project"]["dependencies"]))' > build/requirements.txt
	$(PY) -m pip install -q --upgrade --target $(VENDOR) --only-binary=:all: --no-compile -r build/requirements.txt

# which commit this is: Settings > System shows it
buildinfo:
	mkdir -p build
	printf '%s %s\n' "$$(git rev-parse --short HEAD 2>/dev/null || echo unknown)$$(git diff --quiet HEAD 2>/dev/null || echo +)" "$$(date -u +%Y-%m-%dT%H:%MZ)" > build/BUILD

deploy: ui vendor buildinfo
	@test -n "$(DEPLOY_HOSTS)" || { echo "Set DEPLOY_HOSTS in deploy.local (gitignored) or on the command line."; exit 1; }
	PY=$(PY) MEH_DEPLOY_NOW=$(NOW) sh deploy/push.sh $(DEPLOY_HOSTS)

# ---- deploy-by-git: install on this machine ------------------------------------------------------
# On the box itself, from a clone (deploy/install.sh makes ~/meh-src, deploy/update.sh pulls and
# runs this): build here, then the same steps as a deploy, onto this machine (deploy/push.sh local).
install: ui vendor buildinfo
	PY=$(PY) MEH_DEPLOY_NOW=$(NOW) sh deploy/push.sh local
