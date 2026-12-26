FROM ghcr.io/astral-sh/uv:0.13.15 AS uv
FROM python:3.12.16-bookworm AS base
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /ri/backend
ENV PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    PATH="/ri/backend/.venv/bin:${PATH}" \
    GRAPHIFY_BACKEND=none GRAPHIFY_ALLOW_LOCAL_PROVIDERS=0 GRAPHIFY_OUT=graphify-out \
    GRAPHIFY_NO_AUTO_REFRESH=1 GRAPHIFY_QUERY_LOG_DISABLE=1 GIT_OPTIONAL_LOCKS=0 \
    RI_DATA_DIR=/ri/backend/runtime/data RI_PROJECTS_DIR=/ri/backend/runtime/projects \
    RI_CODEBASE_PATH=/ri/backend/runtime/corpus RI_IMPORT_ROOTS=/source \
    OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MPLBACKEND=Agg
COPY backend/pyproject.toml backend/uv.lock backend/runtime_identity.py ./
COPY backend/vendor/graphify vendor/graphify
RUN uv sync --frozen --no-python-downloads --no-cache --extra graphify-extended --extra postgres --extra redis \
    && useradd --create-home --uid 10001 ri \
    && install -d -o ri -g ri runtime runtime/data runtime/projects runtime/corpus
COPY backend/ri ri
USER ri
RUN python -c "import sys, runtime_identity as r; from ri.live_pipeline import resolve_graphify_runtime; assert sys.version_info[:3] == r.PYTHON_VERSION; r.verify_graphify(__import__('pathlib').Path(sys.prefix)/'lib/python3.12/site-packages'); print(resolve_graphify_runtime())"

FROM base AS fixtures
COPY containers/check_services.py .
CMD ["python", "check_services.py"]

FROM base AS product
CMD ["python", "-m", "uvicorn", "ri.product:create_product_app", "--factory", "--host", "0.0.0.0", "--port", "8153", "--workers", "1", "--timeout-graceful-shutdown", "45", "--no-proxy-headers"]
