PYTHON ?= python3

.PHONY: test test-netmeter test-dailycost test-js test-all \
	validate-source build build-netmeter build-dailycost build-all \
	icons icons-dailycost run run-dailycost demo demo-dailycost clean

# 两个应用都跑；NetMeter 的区间测试固定用 UTC，避免本地零点跨日造成误报
test: test-netmeter test-dailycost

test-netmeter:
	TZ=UTC PYTHONPATH=src:. $(PYTHON) -m unittest discover -s tests -t . -v

test-dailycost:
	$(MAKE) -C dev test

test-js:
	$(MAKE) -C dev test-js

test-all: test test-js

validate-source:
	$(PYTHON) scripts/validate_source.py

# 兼容旧命令：make build 仍只构建 NetMeter；构建日摊用 build-dailycost
build: build-netmeter

build-netmeter:
	$(PYTHON) scripts/build_fpk.py

build-dailycost:
	$(MAKE) -C dev build

build-all: build-netmeter build-dailycost

icons:
	$(PYTHON) scripts/make_icons.py

icons-dailycost:
	$(MAKE) -C dev icons

run:
	PYTHONPATH=src $(PYTHON) -m netmeter serve

run-dailycost:
	$(MAKE) -C dev run

demo:
	PYTHONPATH=src $(PYTHON) -m netmeter --data-dir ./netmeter-data demo --iface eth0

demo-dailycost:
	$(MAKE) -C dev demo

clean:
	rm -rf netmeter-data
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
	$(MAKE) -C dev clean
