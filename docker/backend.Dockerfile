# syntax=docker/dockerfile:1
# propbt viz backend (FastAPI + the propbt engine). Build from the repo root:
#   docker build -f docker/backend.Dockerfile --build-arg APP_VERSION=0.1.0 --build-arg GIT_SHA=$(git rev-parse HEAD) .
# No market data goes in the image: .dockerignore excludes it and only explicit paths are COPYed below.
# Mount it at runtime instead (docker-compose.yml: PROPBT_HOST_DATA_DIR -> /data, read-only).

# ---- build: resolve the locked dependencies into /opt/venv ----------------------------------------------
FROM python:3.11-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /usr/local/bin/uv
ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON_PREFERENCE=only-system \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy
WORKDIR /src
# Only the dependency manifests first, so this layer is cached until pyproject.toml / uv.lock change.
COPY pyproject.toml uv.lock .python-version ./
# The `viz` extra only (fastapi, uvicorn, anthropic): no dev tools, no research (numba, psutil), no plots (matplotlib).
RUN uv sync --frozen --no-install-project --extra viz
# Drop what only test runs, compilers and type checkers read, plus pyarrow's Flight RPC libraries (about 28 MB; nothing
# here uses Flight, so `import pyarrow.flight` fails in this image). It happens in the build stage, so none of it
# reaches a runtime layer. Kept: *.dist-info (read at runtime for versions and entry points), numpy.testing,
# pandas._testing, every other shared library (pyarrow's core links Substrait, so that one has to stay) and the
# bytecode uv just compiled: without .pyc files each container start compiles its imports in memory, which roughly
# doubled the cold import time.
RUN set -eu; \
    sp=/opt/venv/lib/python3.11/site-packages; \
    find "$sp" -depth -type d -name tests -exec rm -rf {} +; \
    find "$sp" -type f \( -name '*.pyi' -o -name '*.pyx' -o -name '*.pxd' \
        -o -name '*.h' -o -name '*.c' -o -name '*.cpp' -o -name '*.a' \) -delete; \
    rm -f "$sp"/pyarrow/libarrow_flight.so* "$sp"/pyarrow/libarrow_python_flight.so* "$sp"/pyarrow/_flight*.so; \
    rm -rf "$sp/pyarrow/include" "$sp/numpy/_core/include"
# Fail the build, not the running app, if the pruning (today or after a dependency change) took something needed:
# import the runtime packages and round-trip a parquet frame in memory.
# `use_threads=False` on the read is deliberate (issue #35). With pyarrow's CPU thread pool in play, a process that
# exits right after a parquet read intermittently aborts at interpreter shutdown ("terminate called without an active
# exception", exit 134): about 1 run in 8 on a 4-core runner, with or without the Flight libraries removed, on Debian
# 12 and 13 alike. Reading on the calling thread, or OMP_NUM_THREADS=1, or pa.set_cpu_count(1) each took 200 runs to 0
# aborts. The check still reads the file back and compares it.
RUN /opt/venv/bin/python -B -c "import io, anthropic, fastapi, numpy, pyarrow.dataset, typer, uvicorn, yaml; \
import pandas as pd; \
df = pd.DataFrame({'close': [1.5]}, index=pd.DatetimeIndex(['2025-01-02 14:30'], tz='UTC', name='ts_event')); \
buf = io.BytesIO(); df.to_parquet(buf); buf.seek(0); \
pd.testing.assert_frame_equal(pd.read_parquet(buf, use_threads=False), df)"

# ---- runtime ---------------------------------------------------------------------------------------------
FROM python:3.11-slim AS runtime
ARG APP_VERSION=unknown
ARG GIT_SHA=unknown
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONPATH=/app \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOME=/tmp \
    PROPBT_DATA_DIR=/data \
    PROPBT_VERSION=${APP_VERSION} \
    PROPBT_GIT_SHA=${GIT_SHA}

RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin app

COPY --from=build /opt/venv /opt/venv

WORKDIR /app
# Code stays root-owned (read-only to the app user). Explicit paths only: no tests, docs, reports or data.
COPY propbt/ ./propbt/
COPY app/__init__.py ./app/__init__.py
COPY app/backend/ ./app/backend/

# Writable state: created and owned by the app user so a named volume mounted here inherits that.
RUN mkdir -p /app/runs /app/bt_sessions && chown 10001:10001 /app/runs /app/bt_sessions
# /data is the market-data mount point (empty in the image). Owned by the app user so the demo profile's named volume,
# which the one-shot init container fills, inherits that on first use; a bind-mounted host directory is unaffected.
RUN mkdir -p /data && chown 10001:10001 /data

USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)"]
CMD ["uvicorn", "app.backend.main:app", "--host", "0.0.0.0", "--port", "8000"]
