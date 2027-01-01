FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim

ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1 DATA_DIR=/data
WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev

ENV PATH="/app/.venv/bin:$PATH"
RUN useradd --uid 10001 --create-home app && install -d -o app -g app /data

COPY config.py dataset.py ./
COPY api ./api
COPY etl/*.py ./etl/
COPY scripts ./scripts

USER app
# Extensão usada pelo ETL para ler arquivos em CP1252.
RUN python -c "import duckdb; duckdb.execute('INSTALL encodings')"

EXPOSE 8000
# Um único processo: o limite por IP é mantido em memória.
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-server-header"]
