# AgentMandate toolchain image: x86_64 Ubuntu 24.04 that hosts the QNX SDP 8.0
# host tools (qcc, mkifs, mkqnximage). The SDP itself is NOT baked into the image:
# it is installed by install_sdp.sh into a bind-mounted ~/qnx800 so the licence
# and the (large) SDP stay outside the image and outside the repo.
#
# Build:  docker build --platform linux/amd64 -t agentmandate-toolchain:dev scripts/toolchain
#
# The package list is our best guess at what the QNX Software Center (Linux
# installer + qnxsoftwarecenter_clt, which ship a bundled JRE) and mkqnximage need.
# UNVERIFIED against QNX docs: extend it if install_sdp.sh reports a missing lib.
FROM --platform=linux/amd64 ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive \
    LANG=C.UTF-8 \
    LC_ALL=C.UTF-8

RUN apt-get update && apt-get install -y --no-install-recommends \
        bash ca-certificates curl wget file less procps \
        make python3 python3-yaml \
        unzip zip xz-utils bzip2 cpio \
        libc6 libstdc++6 libgcc-s1 zlib1g \
        libxtst6 libxrender1 libxi6 libxext6 libfreetype6 fontconfig \
        libgtk-3-0t64 libnss3 \
        dosfstools mtools genisoimage \
        openssh-client netcat-openbsd \
    && rm -rf /var/lib/apt/lists/*

# Mount points used by env.sh / install_sdp.sh
#   /root/qnx800        <- ~/qnx800 (SDP install target, persisted on the Mac)
#   /root/.qnx          <- ~/.qnx   (myQNX licence store; never committed)
#   /work               <- the repo
#   /installers         <- directory holding the QSC Linux installer (read-only)
#   /secrets            <- ~/qnx-secrets (read-only, optional)
RUN mkdir -p /root/qnx800 /root/.qnx /work /installers /secrets
WORKDIR /work

CMD ["/bin/bash"]
