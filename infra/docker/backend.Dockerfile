# Development image for the API, worker and one-shot bootstrap. Build context: repo root.
FROM astral/uv:0.13.10-python3.12-trixie-slim

ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HF_HOME=/home/apuris/.cache/huggingface

# backend/pyproject.toml refers to the ML package as ../ml, so it lives at /ml.
WORKDIR /app

# Dependencies first for layer caching; the virtualenv lives outside /app so the
# source bind mount used for hot reload does not hide it. apuris_ml is installed
# editable from /ml, which compose also bind-mounts.
COPY backend/pyproject.toml backend/uv.lock ./
COPY ml/pyproject.toml ml/README.md /ml/
COPY ml/apuris_ml /ml/apuris_ml
COPY ml/relay_ml /ml/relay_ml
RUN uv sync --frozen --no-install-project

COPY backend/ .
COPY ml/ /ml/

RUN useradd --create-home --uid 1000 apuris \
    && mkdir -p /home/apuris/.cache/huggingface \
    && chown -R apuris /app /ml /home/apuris/.cache
USER apuris

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
