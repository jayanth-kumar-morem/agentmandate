# AgentMandate target binaries for QNX 8.0, built with qcc inside the amd64
# toolchain container (qnxsdp-env.sh sourced):
#
#   scripts/toolchain/env.sh make -C target ARCH=x86_64
#   scripts/toolchain/env.sh make -C target ARCH=aarch64le
#
# Output: target/build/<arch>/{armsim,armgate,planner,tooluser,logger,am_selftest}
# (the default --bin-dir of `mandate compile` is target/build/x86_64).
#
# Verified with SDP 8.0 qcc (B3): the variants gcc_ntox86_64 / gcc_ntoaarch64le, and armgate
# links slog2 with -lslog2. x86_64 builds with no warnings; aarch64le not built in B3.
#
# Host-only targets (no SDP needed, never shipped):
#   make -C target host-test     build + run the portable table/sha256 test with cc
#   make -C target stubcheck     clang -fsyntax-only every .c against .stubcheck/include

ARCH    ?= x86_64
QCC     ?= qcc
OUT     := build/$(ARCH)

ifeq ($(ARCH),x86_64)
QCCV    := gcc_ntox86_64
else ifeq ($(ARCH),aarch64le)
QCCV    := gcc_ntoaarch64le
else
$(error ARCH must be x86_64 or aarch64le)
endif

CFLAGS  ?= -O2 -g
CFLAGS  += -V$(QCCV) -std=gnu11 -Wall -Wextra -Wno-unused-parameter -Icommon
LDLIBS_GATE := -lslog2

COMMON_SRC := common/am_table.c common/am_sha256.c
COMMON_HDR := $(wildcard common/*.h)

BINS := armsim armgate planner tooluser logger am_selftest

.PHONY: all clean host-test stubcheck
all: $(addprefix $(OUT)/,$(BINS))

$(OUT):
	mkdir -p $@

$(OUT)/armsim: armsim/armsim.c $(COMMON_HDR) | $(OUT)
	$(QCC) $(CFLAGS) -o $@ $<

$(OUT)/armgate: armgate/armgate.c $(COMMON_SRC) $(COMMON_HDR) | $(OUT)
	$(QCC) $(CFLAGS) -o $@ $< $(COMMON_SRC) $(LDLIBS_GATE)

$(OUT)/planner: agents/planner.c $(COMMON_HDR) | $(OUT)
	$(QCC) $(CFLAGS) -o $@ $<

$(OUT)/tooluser: agents/tooluser.c $(COMMON_HDR) | $(OUT)
	$(QCC) $(CFLAGS) -o $@ $<

$(OUT)/logger: agents/logger.c $(COMMON_SRC) $(COMMON_HDR) | $(OUT)
	$(QCC) $(CFLAGS) -o $@ $< $(COMMON_SRC)

$(OUT)/am_selftest: selftest/am_selftest.c $(COMMON_SRC) $(COMMON_HDR) | $(OUT)
	$(QCC) $(CFLAGS) -o $@ $< $(COMMON_SRC)

clean:
	rm -rf build .hostbuild

# ---------------------------------------------------------------- host only
HOSTCC ?= cc
HOSTCFLAGS := -std=gnu11 -Wall -Wextra -Werror -O1 -g -Icommon

.hostbuild/table_host_test: tests/table_host_test.c $(COMMON_SRC) $(COMMON_HDR)
	mkdir -p .hostbuild
	$(HOSTCC) $(HOSTCFLAGS) -o $@ tests/table_host_test.c $(COMMON_SRC)

GEN ?= ../generated
host-test: .hostbuild/table_host_test
	.hostbuild/table_host_test $(GEN)/allow.tbl $(GEN)/accepts_from.tbl $(GEN)/allow.sha256

# Syntax-only check of every target .c against tiny stub QNX headers. The stubs
# encode OUR assumptions about the QNX API; passing this proves the code is
# self-consistent C, not that the QNX API matches (T1 checks the real headers).
STUBCC ?= clang
STUB_FLAGS := -fsyntax-only -std=gnu11 -Wall -Wextra -Wno-unused-parameter -Werror \
              -D__QNXNTO__ -I.stubcheck/include -Icommon
stubcheck:
	@for f in common/am_table.c common/am_sha256.c armsim/armsim.c armgate/armgate.c \
	          agents/planner.c agents/tooluser.c agents/logger.c selftest/am_selftest.c; do \
	  $(STUBCC) $(STUB_FLAGS) $$f && echo "syntax ok: $$f" || exit 1; \
	done
