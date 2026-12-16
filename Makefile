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

# ---- deploy to the TV box -------------------------------------------------------------------------
# The host comes from deploy.local (gitignored), e.g. `DEPLOY_HOST=tvbox`, or `make deploy DEPLOY_HOST=...`.
# The box needs only python3 (same minor version as here), mpv and rsync: the Python dependencies are
# built here into build/vendor and shipped. mehd is installed and (re)started as a user service; the
# kiosk UI unit is installed but never started, so the TV stays on whatever it is showing.
-include deploy.local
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
	@test -n "$(DEPLOY_HOST)" || { echo "Set DEPLOY_HOST in deploy.local (gitignored) or on the command line."; exit 1; }
	@here=$$($(PY) -c 'import sys; print(*sys.version_info[:2])'); \
	 there=$$(ssh $(DEPLOY_HOST) "python3 -c 'import sys; print(*sys.version_info[:2])'"); \
	 test "$$here" = "$$there" || { echo "Python $$here here but $$there on the box: vendor won't load."; exit 1; }
	@# nobody using it: nothing playing, and no press for 5 min (or the screensaver up, or the TV off)
	ssh $(DEPLOY_HOST) 'MEH_DEPLOY_NOW=$(NOW) sh -s' < deploy/wait-idle.sh
	ssh $(DEPLOY_HOST) 'mkdir -p ~/meh/frontend ~/.config/systemd/user ~/.config/meh'
	rsync -az --delete --exclude .venv --exclude __pycache__ --exclude .pytest_cache --exclude '*.egg-info' \
	  --exclude tests backend/ $(DEPLOY_HOST):meh/backend/
	rsync -az --delete frontend/dist/ $(DEPLOY_HOST):meh/frontend/dist/
	rsync -az --delete $(VENDOR)/ $(DEPLOY_HOST):meh/vendor/
	rsync -az --delete deploy/ $(DEPLOY_HOST):meh/deploy/
	rsync -az --delete --exclude build shell/ $(DEPLOY_HOST):meh/shell/
	rsync -az build/BUILD $(DEPLOY_HOST):meh/BUILD
	@# builds the native shell (when its packages are there), installs the units, restarts mehd
	ssh $(DEPLOY_HOST) 'sh ~/meh/deploy/finish.sh'
	@echo "mehd is running on $(DEPLOY_HOST). A UI already on the TV reloads itself, where it was, once nobody is using it (not up? systemctl --user start meh-ui)"

# ---- deploy-by-git: install on this machine ------------------------------------------------------
# On the box itself, from a clone (deploy/install.sh makes ~/meh-src, deploy/update.sh pulls and
# runs this): build here, copy into ~/meh, install the units, restart mehd. Copies only: files
# removed from the repo stay in ~/meh until deleted by hand (harmless: nothing imports them).
install: ui vendor buildinfo
	MEH_DEPLOY_NOW=$(NOW) sh deploy/wait-idle.sh
	mkdir -p ~/meh/frontend
	rsync -a --exclude .venv --exclude __pycache__ --exclude .pytest_cache --exclude '*.egg-info' \
	  --exclude tests backend/ ~/meh/backend/
	rsync -a frontend/dist/ ~/meh/frontend/dist/
	rsync -a $(VENDOR)/ ~/meh/vendor/
	rsync -a deploy/ ~/meh/deploy/
	rsync -a --exclude build shell/ ~/meh/shell/
	cp build/BUILD ~/meh/BUILD
	sh ~/meh/deploy/finish.sh
