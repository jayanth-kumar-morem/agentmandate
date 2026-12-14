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

.PHONY: help venv test check check-leaky compile graph toolchain-image toolchain-shell target image qemu clean

help:
	@echo "make venv             create .venv and install the mandate CLI (editable)"
	@echo "make test             run the host pytest suite"
	@echo "make check            mandate check \$$(MANIFEST)"
	@echo "make check-leaky      mandate check examples/cell-leaky.yaml (expected: exit 2)"
	@echo "make compile          mandate compile \$$(MANIFEST) -> generated/"
	@echo "make toolchain-image  docker build the linux/amd64 toolchain image"
	@echo "make target           (B2) qcc-build target/ binaries in the container"
	@echo "make image            (B3/B4) mandate build -> out/"
	@echo "make qemu             boot out/ with native qemu (scripts/run_qemu.sh)"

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
	@echo "target/ build lands in B2 (qcc -Vgcc_nto$(ARCH))"; exit 1

image:
	@echo "image build lands in B3/B4 (scripts/build_image.sh)"; exit 1

qemu:
	scripts/run_qemu.sh --arch $(ARCH) out

clean:
	rm -rf generated out logs
