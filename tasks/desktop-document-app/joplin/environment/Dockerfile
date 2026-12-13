FROM ubuntu:24.04@sha256:68ee22004a9109b44973313b02ff7b1de250f1de0f5ecb628d73f579aaff33ac AS base

ARG DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 python3-venv python3-pip python3-gi python3-gi-cairo python3-pil \
    gir1.2-gtk-3.0 python3-pyatspi gir1.2-atspi-2.0 at-spi2-core dbus-x11 \
    xvfb openbox xdotool xclip x11-utils wmctrl imagemagick xdg-desktop-portal xdg-desktop-portal-gtk \
    libgtk-3-0t64 libnotify4 libnss3 libxss1 libxtst6 xdg-utils libatspi2.0-0t64 \
    libuuid1 libsecret-1-0 libasound2t64 libgbm1 sqlite3 \
    git curl ca-certificates tini gettext fonts-dejavu fonts-liberation fonts-noto-cjk librsvg2-common \
    nodejs npm python3-tk ripgrep build-essential libglib2.0-bin poppler-utils && \
    rm -rf /var/lib/apt/lists/*
# Pinned upstream libfaketime fixes absolute monotonic sleeps in Python 3.12
# while keeping accessibility processes on the real monotonic clock.
COPY libfaketime-0.9.13.tar.gz /tmp/libfaketime.tar.gz
RUN echo '8e56deeb805682b025107e095f1d94a6ea677472f05824cd475f5c5e6e1a5ddf  /tmp/libfaketime.tar.gz' | sha256sum -c - && \
    mkdir /tmp/libfaketime && tar -xzf /tmp/libfaketime.tar.gz -C /tmp/libfaketime --strip-components=1 && \
    make -C /tmp/libfaketime -j4 && make -C /tmp/libfaketime install && \
    mkdir -p /usr/local/share/doc/libfaketime && \
    cp /tmp/libfaketime/COPYING /usr/local/share/doc/libfaketime/ && \
    rm -rf /tmp/libfaketime /tmp/libfaketime.tar.gz
RUN python3 -m venv --system-site-packages /opt/venv && \
    /opt/venv/bin/pip install --no-cache-dir requests==2.32.5 beautifulsoup4==4.14.2 \
      markdown-it-py==4.0.0 pypdf==6.1.1 PyYAML==6.0.2
ENV PATH="/opt/venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin" \
    PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 GTK_MODULES=gail:atk-bridge NO_AT_BRIDGE=0 GTK_A11Y=always
RUN useradd -m -u 1001 -s /bin/bash agent && \
    mkdir -p /app/solution /blackbox && chown agent:agent /app/solution /blackbox
WORKDIR /app/solution
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["sleep", "infinity"]

FROM ubuntu:24.04@sha256:68ee22004a9109b44973313b02ff7b1de250f1de0f5ecb628d73f579aaff33ac AS command-tools
ARG DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl && \
    rm -rf /var/lib/apt/lists/*
RUN curl -fsSL --retry 5 --retry-delay 3 --retry-all-errors --connect-timeout 30 --speed-limit 1024 --speed-time 60 --max-time 900 \
      -o /tmp/codex.tgz 'https://registry.npmjs.org/@openai/codex/-/codex-0.162.1-linux-x64.tgz' && \
    echo '7417711678b464eee70664126e39e88bb3c84c2928da0e71f14b56e04ff5c09f  /tmp/codex.tgz' | sha256sum -c - && \
    mkdir -p /command-tools && \
    tar -xzf /tmp/codex.tgz -C /command-tools --strip-components=4 package/vendor/x86_64-unknown-linux-musl/bin/codex package/vendor/x86_64-unknown-linux-musl/bin/codex-code-mode-host && \
    rm /tmp/codex.tgz
# Checksum: https://downloads.claude.ai/claude-code-releases/2.1.296/manifest.json, platforms.linux-x64.checksum.
RUN curl -fsSL --retry 5 --retry-delay 3 --retry-all-errors --connect-timeout 30 --speed-limit 1024 --speed-time 60 --max-time 900 \
      -o /command-tools/claude 'https://downloads.claude.ai/claude-code-releases/2.1.296/linux-x64/claude' && \
    echo '24972e3bc859fab2b46ed4c1e51f7d6130f06d3bd550811a114640de3370d0de  /command-tools/claude' | sha256sum -c - && \
    chmod 755 /command-tools/claude && \
    test "$(/command-tools/claude --version)" = '2.1.296 (Claude Code)' && \
    test "$(/command-tools/codex --version)" = 'codex-cli 0.162.1'

FROM base AS agent
COPY --from=command-tools /command-tools/codex /command-tools/codex-code-mode-host /command-tools/claude /usr/local/bin/
RUN test "$(claude --version)" = '2.1.296 (Claude Code)' && \
    test "$(codex --version)" = 'codex-cli 0.162.1'
# The black-box runtime, the same files as the reference and verifier images: blackbox --target self runs it on the
# model's own /app/solution (with a private desktop of its own), and its desktop module also runs the model's
# development desktop (1280x900, one virtual desktop, ordinary windows maximized) for user agent on display :99.
ENV DISPLAY=:99 \
    XDG_RUNTIME_DIR=/tmp/pbp-desktop/runtime \
    DBUS_SESSION_BUS_ADDRESS=unix:path=/tmp/pbp-desktop/session.sock \
    AT_SPI_BUS_ADDRESS=unix:path=/tmp/pbp-desktop/runtime/at-spi/bus_99
COPY runtime/ /opt/blackbox/runtime/
RUN chmod -R u=rwX,go=rX /opt/blackbox/runtime && \
    install -m 755 /opt/blackbox/runtime/blackbox_client.py /usr/local/bin/blackbox && \
    install -m 755 /opt/blackbox/runtime/blackbox_health.py /usr/local/bin/blackbox-health && \
    chmod 1777 /blackbox
ENTRYPOINT ["/usr/bin/tini", "--", "python3", "-I", "-B", "/opt/blackbox-agent/entrypoint.py", "python3", "-I", "-B", "/opt/blackbox/runtime/blackbox_desktop.py", "session", \
            "--display", ":99", "--root", "/tmp/pbp-desktop", "--screen", "1280x900", "--user", "agent", "--"]
CMD ["sleep", "infinity"]

# The reference product keeps its private root-only socket. Only this image
# exposes a fixed-target relay to the solving user and checks health as agent.
COPY agent_runtime/ /opt/blackbox-agent/
RUN chmod -R u=rwX,go=rX /opt/blackbox-agent && \
    install -m 755 /opt/blackbox-agent/health.py /usr/local/bin/blackbox-health
ENV BLACKBOX_SOCKET=/run/pbp-reference/reference.sock
