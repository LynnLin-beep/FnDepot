PYTHON ?= python3

.PHONY: test test-js test-all validate icons build run demo clean

test:
	PYTHONPATH=src $(PYTHON) -m unittest discover -s tests -t . -v

test-js:
	node tests/js_calc.test.mjs

test-all: test test-js

validate:
	$(PYTHON) scripts/validate_source.py

icons:
	$(PYTHON) scripts/make_icons.py

build: icons
	$(PYTHON) scripts/build_fpk.py

run:
	PYTHONPATH=src $(PYTHON) -m dailycost serve --data-dir ./dailycost-data

demo:
	PYTHONPATH=src $(PYTHON) -m dailycost demo --data-dir ./dailycost-data

clean:
	rm -rf dailycost-data screenshots .pytest_cache
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
