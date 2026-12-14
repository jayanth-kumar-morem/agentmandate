# AgentMandate top-level Makefile (skeleton; target/ and image/ rules land in B2-B4).
# Host side needs Python 3.11+; target side needs the QNX SDP 8.0 in the amd64
# toolchain container (scripts/toolchain/).

PY        ?= python3
VENV      ?= .venv
VPY       := $(VENV)/bin/python
MANDATE   := $(VENV)/bin/mandate
MANIFEST  ?= examples/cell.yaml
ARCH      ?= x86_64
IMAGE     ?= agentmandate-toolchain:dev

.PHONY: help venv test check check-leaky compile graph toolchain-image toolchain-shell target target-stubcheck target-host-test image image-stage preflight qemu demo clean distclean

help:
	@echo "make venv             create .venv and install the mandate CLI (editable)"
	@echo "make test             run the host pytest suite"
	@echo "make check            mandate check \$$(MANIFEST)"
	@echo "make check-leaky      mandate check examples/cell-leaky.yaml (expected: exit 2)"
	@echo "make compile          mandate compile \$$(MANIFEST) -> generated/"
	@echo "make toolchain-image  docker build the linux/amd64 toolchain image"
	@echo "make target           qcc-build target/ binaries in the container (needs SDP 8.0, T1)"
	@echo "make target-stubcheck clang -fsyntax-only target C against local stub headers (no SDP)"
	@echo "make target-host-test run the portable table/sha256 C test against generated/"
	@echo "make image            mandate build MANIFEST: check, compile, qcc + mkqnximage -> out/ARCH (exit 3: no SDP)"
	@echo "make image-stage      same, but stop after rendering image templates (no SDP; NOT an image)"
	@echo "make preflight        which T1 prerequisites are present (installer, secrets, licence, SDP, docker, qemu)"
	@echo "make qemu             boot out/ARCH with native qemu (scripts/run_qemu.sh; refuses if no image)"
	@echo "make demo             host half of the video demo, step by step (scripts/demo_record.sh; DEMO.md)"
	@echo "make clean            remove generated/, out/, target/build (keeps logs/)"
	@echo "make distclean        clean + remove logs/"

$(VPY):
	$(PY) -m venv $(VENV)
	$(VPY) -m pip install -q --upgrade pip
	$(VPY) -m pip install -q -e '.[test]'

venv: $(VPY)

test: $(VPY)
	$(VPY) -m pytest -q host/tests

check: $(VPY)
	$(MANDATE) check $(MANIFEST)

check-leaky: $(VPY)
	-$(MANDATE) check examples/cell-leaky.yaml

compile: $(VPY)
	$(MANDATE) compile $(MANIFEST)

graph: $(VPY)
	$(MANDATE) graph $(MANIFEST)

toolchain-image:
	docker build --platform linux/amd64 -t $(IMAGE) scripts/toolchain

toolchain-shell:
	scripts/toolchain/env.sh bash

target:
	scripts/toolchain/env.sh make -C target ARCH=$(ARCH)

target-stubcheck:
	$(MAKE) -C target stubcheck

target-host-test: compile
	$(MAKE) -C target host-test

image: $(VPY)
	$(MANDATE) build $(MANIFEST) --arch $(ARCH)

image-stage: $(VPY)
	$(MANDATE) build $(MANIFEST) --arch $(ARCH) --stage-only

preflight:
	scripts/toolchain/preflight.sh

QEMU_ARCH := $(if $(filter aarch64le,$(ARCH)),aarch64,$(ARCH))
qemu:
	scripts/run_qemu.sh --arch $(QEMU_ARCH)

demo: $(VPY)
	scripts/demo_record.sh --arch $(ARCH)

# clean keeps logs/ (QEMU console evidence); distclean removes it too
clean:
	rm -rf generated out
	$(MAKE) -C target clean

distclean: clean
	rm -rf logs
