FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8420 \
    WEB_CONCURRENCY=4

WORKDIR /app

# Install git for in-datacenter incremental declaration indexing on Fly.io /data volume
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates && rm -rf /var/lib/apt/lists/*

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

# Pre-build SQLite FTS5 file/paper index at image build time (declarations live on persistent /data/gigalean_decls.db)
RUN python3 -c 'from pathlib import Path; from gigalean.indexer import build_sqlite_fts; build_sqlite_fts(Path("."), force=True)'

EXPOSE 8420

CMD ["sh", "-c", "python3 scripts/finalize_serving_wal.py && uvicorn gigalean.asgi_app:app --host 0.0.0.0 --port ${PORT:-8420} --workers ${WEB_CONCURRENCY:-4} --http httptools --loop uvloop --proxy-headers --forwarded-allow-ips='*'"]
