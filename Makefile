# MEH dev tasks. Builds and tests stay within a 4-core budget on shared machines.
SHELL := /bin/bash
VENV := backend/.venv
PY := $(VENV)/bin/python

.PHONY: setup backend-setup ui-setup dev daemon ui test test-backend test-ui build clean vendor deploy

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
	trap 'kill 0' EXIT; $(PY) -m mehd & (cd frontend && pnpm dev) & wait

daemon:
	$(PY) -m mehd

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

deploy: ui vendor
	@test -n "$(DEPLOY_HOST)" || { echo "Set DEPLOY_HOST in deploy.local (gitignored) or on the command line."; exit 1; }
	@here=$$($(PY) -c 'import sys; print(*sys.version_info[:2])'); \
	 there=$$(ssh $(DEPLOY_HOST) "python3 -c 'import sys; print(*sys.version_info[:2])'"); \
	 test "$$here" = "$$there" || { echo "Python $$here here but $$there on the box: vendor won't load."; exit 1; }
	ssh $(DEPLOY_HOST) 'mkdir -p ~/meh/frontend ~/.config/systemd/user ~/.config/meh'
	rsync -az --delete --exclude .venv --exclude __pycache__ --exclude .pytest_cache --exclude '*.egg-info' \
	  --exclude tests backend/ $(DEPLOY_HOST):meh/backend/
	rsync -az --delete frontend/dist/ $(DEPLOY_HOST):meh/frontend/dist/
	rsync -az --delete $(VENDOR)/ $(DEPLOY_HOST):meh/vendor/
	rsync -az --delete deploy/ $(DEPLOY_HOST):meh/deploy/
	rsync -az --delete --exclude build shell/ $(DEPLOY_HOST):meh/shell/
	@# the native shell builds on the box, when its packages are there (docs/PLAN.md, Phase 2)
	ssh $(DEPLOY_HOST) 'set -e; cd ~/meh/shell; \
	  if command -v cmake >/dev/null && pkg-config --exists mpv && [ -e /usr/lib/x86_64-linux-gnu/cmake/Qt6WebEngineQuick ]; then \
	    cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release >/dev/null && ninja -C build >/dev/null && echo "meh-shell built"; \
	  else echo "meh-shell: not built (needs the Qt 6 WebEngine and libmpv packages; see docs/PLAN.md)"; fi'
	ssh $(DEPLOY_HOST) 'set -e; \
	  install -m 644 ~/meh/deploy/mehd.service ~/meh/deploy/meh-ui.service ~/.config/systemd/user/; \
	  systemctl --user daemon-reload; \
	  systemctl --user enable -q mehd; \
	  systemctl --user restart mehd; \
	  for i in $$(seq 20); do curl -fsS 127.0.0.1:8765/api/health >/dev/null 2>&1 && break; sleep 1; done; \
	  systemctl --user is-active mehd; curl -fsS 127.0.0.1:8765/api/health; echo'
	@echo "mehd is running on $(DEPLOY_HOST). The UI is not on the TV; to show it: systemctl --user start meh-ui"
