PYTHON ?= python3

.PHONY: test build validate-source icons run demo clean

test:
	PYTHONPATH=src:. $(PYTHON) -m unittest discover -s tests -t . -v

build:
	$(PYTHON) scripts/build_fpk.py

validate-source:
	$(PYTHON) scripts/validate_source.py

icons:
	$(PYTHON) scripts/make_icons.py

run:
	PYTHONPATH=src $(PYTHON) -m netmeter serve

demo:
	PYTHONPATH=src $(PYTHON) -m netmeter --data-dir ./netmeter-data demo --iface eth0

clean:
	rm -rf netmeter-data
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
