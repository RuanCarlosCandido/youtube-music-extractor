SHELL := /bin/bash
PYTHON := python3
VENV := .venv
PY := $(VENV)/bin/python
PIP := $(VENV)/bin/pip
ENV_FILE := .env

.PHONY: help venv install install-deezer deezer-login deezer-run deezer-cdp deezer-publish deezer-backup consolidate consolidate-publish consolidate-backup genres-validate genres-pending genres-review check run youtube-run youtube-backup publish backup retry-drive test clean clean-all
help:
	@echo "make run (YouTube + Deezer + unified + publish) | make youtube-run | make deezer-cdp | make consolidate | make genres-pending | make test"
install-deezer: venv
	$(PIP) install playwright
	$(VENV)/bin/playwright install chromium
deezer-login: install-deezer
	$(PY) export_deezer.py --login
deezer-run: install-deezer
	$(PY) export_deezer.py
deezer-cdp: install-deezer
	$(PY) ensure_deezer_chrome.py
	$(PY) export_deezer.py --cdp http://127.0.0.1:9222
deezer-publish: venv
	set -a; if test -f "$(ENV_FILE)"; then source "$(ENV_FILE)"; fi; set +a; $(PY) publish_backups.py --provider deezer
deezer-backup: deezer-cdp deezer-publish
consolidate: venv
	$(PY) consolidate_music.py
consolidate-publish: venv
	set -a; if test -f "$(ENV_FILE)"; then source "$(ENV_FILE)"; fi; set +a; $(PY) publish_backups.py --provider consolidated
consolidate-backup: consolidate consolidate-publish
genres-validate: venv
	$(PY) genres.py validate
genres-pending: venv
	$(PY) genres.py pending
genres-review: venv
	$(PY) genres.py review
venv:
	@test -d "$(VENV)" || $(PYTHON) -m venv "$(VENV)"
install: venv
	$(PIP) install requests
check:
	@test -f "$(ENV_FILE)" || (echo "Create .env with API_KEY" && exit 1)
	@grep -q '^API_KEY=' "$(ENV_FILE)" || (echo "Missing API_KEY" && exit 1)
youtube-run: install check
	set -a && source $(ENV_FILE) && set +a && $(PY) export_youtube_music.py
publish: install check
	set -a && source $(ENV_FILE) && set +a && $(PY) publish_backups.py
youtube-backup: youtube-run publish
# Run the full pipeline sequentially, regardless of make -j. Fail fast on
# extraction/validation errors, before any publication is attempted.
run:
	$(MAKE) youtube-run
	$(MAKE) deezer-cdp
	$(MAKE) consolidate
	$(MAKE) publish
	$(MAKE) deezer-publish
	$(MAKE) consolidate-publish
backup: run
retry-drive: install
	set -a && test -f "$(ENV_FILE)" && source $(ENV_FILE) && set +a && $(PY) publish_backups.py --drive-only
test: install
	$(PY) -m unittest discover -s tests -v
clean:
	@echo "Snapshots are never deleted automatically"
clean-all:
	rm -rf "$(VENV)"
