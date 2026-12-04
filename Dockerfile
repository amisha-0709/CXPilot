# CXPilot all-in-one image: Postgres 16 + pgvector, the API and the Streamlit web app.
# Built for a free Hugging Face Space (Docker SDK, port 7860), and runnable anywhere:
#   docker build -t cxpilot . && docker run -p 7860:7860 cxpilot
# The demo database snapshot is downloaded from DB_DUMP_URL and restored at build time
# (scripts/deploy_space.py publishes it). Changes made in a running container are lost on restart.
FROM ubuntu:24.04

ARG DB_DUMP_URL=""
ENV DEBIAN_FRONTEND=noninteractive \
    PIP_NO_CACHE_DIR=1 \
    PYTHONUNBUFFERED=1 \
    SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt \
    REQUESTS_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt \
    PIP_CERT=/etc/ssl/certs/ca-certificates.crt

# Optional extra CA for builds behind a TLS-inspecting proxy (docker build --secret id=extra_ca,src=...).
RUN --mount=type=secret,id=extra_ca,required=false \
    if [ -s /run/secrets/extra_ca ]; then mkdir -p /usr/local/share/ca-certificates /etc/ssl/certs \
      && cp /run/secrets/extra_ca /usr/local/share/ca-certificates/extra.crt \
      && cat /run/secrets/extra_ca >> /etc/ssl/certs/ca-certificates.crt \
      && sed -i 's#http://#https://#g' /etc/apt/sources.list.d/ubuntu.sources; fi

# Ubuntu 24.04 ships Postgres 16, pgvector and Python 3.12.
RUN apt-get update && apt-get install -y --no-install-recommends \
      postgresql-16 postgresql-16-pgvector python3 python3-venv curl ca-certificates \
 && rm -rf /var/lib/apt/lists/* \
 && (userdel -r ubuntu 2>/dev/null || true)
ENV PATH=/opt/venv/bin:/usr/lib/postgresql/16/bin:$PATH
RUN python3 -m venv /opt/venv

# Hugging Face Spaces run the container as uid 1000.
RUN useradd -m -u 1000 user
WORKDIR /home/user/app

COPY requirements.txt .
RUN pip install torch --index-url https://download.pytorch.org/whl/cpu \
 && pip install -r requirements.txt

ENV HOME=/home/user \
    HF_HOME=/home/user/.cache/huggingface \
    PGDATA=/home/user/pgdata \
    DATABASE_URL="postgresql+psycopg:///cxpilot?host=/tmp&user=user" \
    CXPILOT_API_URL=http://127.0.0.1:8000 \
    CXPILOT_ENV=demo
USER user

# Bake the embedding and reranking models into the image (if the build cannot reach the
# model host, they download on first start instead).
RUN python -c "from sentence_transformers import SentenceTransformer, CrossEncoder; \
SentenceTransformer('sentence-transformers/all-MiniLM-L6-v2'); CrossEncoder('cross-encoder/ms-marco-MiniLM-L-6-v2')" \
 || echo "model download skipped"

COPY --chown=user deploy/ deploy/
RUN bash deploy/build_db.sh "$DB_DUMP_URL" && rm -f deploy/data/cxpilot.dump

COPY --chown=user . .

EXPOSE 7860
CMD ["bash", "deploy/start.sh"]
