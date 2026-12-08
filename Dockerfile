FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8420 \
    WEB_CONCURRENCY=4

WORKDIR /app

# Install high-performance ASGI runtime (uvicorn + uvloop + httptools)
COPY requirements-api.txt ./
RUN pip install --no-cache-dir -r requirements-api.txt

# Copy GigaLean runtime, pre-indexed shards, APIs, skills, and web assets
COPY gigalean ./gigalean
COPY scripts ./scripts
COPY config ./config
COPY api ./api
COPY index ./index
COPY docs ./docs
COPY skills ./skills
COPY paper/gigalean_paper.pdf ./paper/gigalean_paper.pdf
COPY llms.txt AGENTS.md ./

# Pre-build SQLite FTS5 indexes (modules + 527k declarations) at image build time for instant cold start
RUN python3 scripts/gigalean.py build-db --json >/dev/null \
    && python3 -c "from pathlib import Path; from gigalean.loogle_engine import build_decls_sqlite_fts; build_decls_sqlite_fts(Path('.'), Path('.cache/gigalean_decls.db'), force=True)"

EXPOSE 8420

CMD ["sh", "-c", "uvicorn gigalean.asgi_app:app --host 0.0.0.0 --port ${PORT:-8420} --workers ${WEB_CONCURRENCY:-4} --http httptools --loop uvloop --proxy-headers --forwarded-allow-ips='*'"]
