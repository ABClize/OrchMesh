# Disposable task image. The runner enforces gVisor and task-specific mounts.
FROM node:24.24.0-bookworm-slim@sha256:57701ab7c5e907b8a28c043c4ae5dad66156fc2016bc05602f07d688cf2c0202
RUN apt-get update && apt-get install -y --no-install-recommends \
      python3 python-is-python3 python3-yaml python3-venv python3-pip \
      bash ripgrep git ca-certificates make g++ procps unzip zip \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /workspace /mnt/grants \
    && chmod 1777 /workspace \
    && ln -s /mnt/grants/inputs /inputs \
    && ln -s /mnt/grants/skills /skills \
    && ln -s /mnt/grants/seed /seed
ENV HOME=/tmp/home PYTHONDONTWRITEBYTECODE=1 PIP_DISABLE_PIP_VERSION_CHECK=1
COPY deploy/egress.py /opt/orchmesh/egress.py
WORKDIR /workspace
ENTRYPOINT []
CMD ["/bin/sleep", "infinity"]
