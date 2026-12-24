# The knowledge pod: the past-bugs search and its web API. Build from the repo root.
# It copies all of apps/ and libs/: the CLI starts the server, and libs/ holds the shared code.
FROM python:3.12-slim

# The agent's tools run git against the kernel history, so the image needs git.
# safe.directory: the kernel folder is mounted in, owned by another user.
RUN apt-get update \
 && apt-get install -y --no-install-recommends git ca-certificates \
 && rm -rf /var/lib/apt/lists/* \
 && git config --system safe.directory '*'

COPY --from=ghcr.io/astral-sh/uv:0.13.1 /uv /usr/local/bin/uv

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_NO_DEV=1

# Install the packages first, in their own layer. They change less often than the code,
# so a code change rebuilds in seconds.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-install-project

COPY apps ./apps
COPY libs ./libs
RUN uv sync --locked

ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1

# Run as a normal user, not root.
RUN useradd --uid 10001 --create-home app && mkdir -p data runs && chown app data runs
USER app

# The data (kernel clone, dataset, hunts) and the eval runs are mounted at
# /app/data and /app/runs. Nothing private is baked into the image.
EXPOSE 8002
CMD ["uvicorn", "apps.knowledge.api:app_from_env", "--factory", "--host", "0.0.0.0", "--port", "8002", "--log-level", "warning"]
