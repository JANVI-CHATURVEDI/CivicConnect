PYTHON ?= python
MANAGE = $(PYTHON) manage.py

.PHONY: install migrate run seed test lint check migrations-check collectstatic

install:
	$(PYTHON) -m pip install -r requirements-dev.txt

migrate:
	$(MANAGE) migrate --noinput

run:
	$(MANAGE) runserver

seed:
	$(MANAGE) seed_demo_data --count 250

test:
	$(MANAGE) test reports --noinput -v 1

lint:
	$(PYTHON) -m ruff check .

check:
	$(MANAGE) check

migrations-check:
	$(MANAGE) makemigrations --check --dry-run

collectstatic:
	$(MANAGE) collectstatic --noinput

ci: lint check migrations-check test
